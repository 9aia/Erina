"""Testes do loop com um Claude falso e um servidor MCP em memória (sem custo)."""

import asyncio
import json
from dataclasses import replace
from types import SimpleNamespace as NS

import pytest
from mcp.client.client import Client
from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

from erina_agent import alerts, prompts
from erina_agent.agent import InvestigationError, Investigator, read_only_tools
from erina_agent.config import Settings
from erina_agent.diagnosis import SCHEMA, Diagnosis

RO = ToolAnnotations(read_only_hint=True, destructive_hint=False)
server = MCPServer(name="fake")
executed: list[str] = []


@server.tool(annotations=RO)
def get_pods(namespace: str) -> dict:
    """Pods."""
    executed.append("get_pods")
    return {"pods": [{"name": "payments-1", "restarts": 0}], "note": "x" * 50}


@server.tool()  # sem anotação de somente leitura
def delete_pod(namespace: str, name: str) -> str:
    """Apaga um pod."""
    executed.append("delete_pod")
    return "deleted"


DIAG = {
    "summary": "payments falha",
    "root_cause": "taxa de erro injetada",
    "confidence": "high",
    "affected_services": ["payments", "shop"],
    "evidence": [{"source": "kubernetes", "finding": "pod ok", "reference": "get_pods demo"}],
    "proposed_fix": {
        "action": "change_config",
        "target": "deployment/payments in namespace demo",
        "change": "FAULT_ERROR_RATE=0",
        "rationale": "remove a falha",
        "risk": "baixo",
    },
    "open_questions": [],
}

ALERT = alerts.Alert(
    status="firing",
    fingerprint="abc123",
    labels={"alertname": "DemoHighErrorRate", "namespace": "demo", "service": "payments"},
)


def tool_use(name, args, id_="t1"):
    return NS(type="tool_use", id=id_, name=name, input=args)


def message(stop, *blocks):
    usage = NS(input_tokens=10, output_tokens=5, cache_read_input_tokens=3, cache_creation_input_tokens=None)
    return NS(stop_reason=stop, content=list(blocks), usage=usage, stop_details=None)


class FakeClaude:
    """Devolve respostas roteirizadas e guarda o que recebeu."""

    def __init__(self, *responses):
        self.responses = list(responses)
        self.requests = []
        self.beta = NS(messages=NS(create=self.create))

    async def create(self, **kwargs):
        # Cópia rasa: o loop continua mexendo na mesma lista depois.
        self.requests.append({**kwargs, "messages": list(kwargs["messages"])})
        return self.responses.pop(0)


def investigator(claude, **overrides):
    cfg = replace(Settings(), **overrides)
    return Investigator(cfg, claude, lambda: Client(server))


def run(coro):
    return asyncio.run(coro)


def setup_function():
    executed.clear()


def test_only_read_only_tools_are_offered():
    async def tools():
        async with Client(server) as c:
            return read_only_tools((await c.list_tools()).tools)

    assert [t["name"] for t in run(tools())] == ["get_pods"]


def test_investigation_produces_diagnosis():
    claude = FakeClaude(
        message("tool_use", tool_use("get_pods", {"namespace": "demo"})),
        message("end_turn", NS(type="text", text=json.dumps(DIAG))),
    )
    inv = run(investigator(claude).investigate(ALERT))

    assert inv.diagnosis == Diagnosis.model_validate(DIAG)
    assert inv.tool_calls == ["get_pods"] and executed == ["get_pods"]
    assert inv.turns == 2
    assert inv.usage.input_tokens == 20 and inv.usage.cache_read_input_tokens == 6

    first, second = claude.requests
    assert first["model"] == "claude-opus-5-5"
    assert first["output_config"]["format"]["schema"] == SCHEMA
    assert first["output_config"]["effort"] == "high"
    assert first["fallbacks"] == "default"
    assert first["system"][0]["cache_control"] == {"type": "ephemeral"}
    assert [t["name"] for t in first["tools"]] == ["get_pods"]
    # O resultado da ferramenta volta ligado ao id da chamada.
    result = second["messages"][-1]["content"][0]
    assert result["tool_use_id"] == "t1" and "payments-1" in result["content"]


def test_tool_not_offered_is_never_executed():
    claude = FakeClaude(
        message("tool_use", tool_use("delete_pod", {"namespace": "demo", "name": "x"})),
        message("end_turn", NS(type="text", text=json.dumps(DIAG))),
    )
    inv = run(investigator(claude).investigate(ALERT))

    assert executed == [] and inv.tool_calls == []
    result = claude.requests[1]["messages"][-1]["content"][0]
    assert result["is_error"] is True


def test_tool_results_are_truncated():
    claude = FakeClaude(
        message("tool_use", tool_use("get_pods", {"namespace": "demo"})),
        message("end_turn", NS(type="text", text=json.dumps(DIAG))),
    )
    run(investigator(claude, max_tool_result_chars=20).investigate(ALERT))
    content = claude.requests[1]["messages"][-1]["content"][0]["content"]
    assert content.startswith(content[:20]) and "[truncated" in content


def test_budget_exhausted_forces_final_answer():
    claude = FakeClaude(
        message(
            "tool_use",
            tool_use("get_pods", {"namespace": "demo"}, "t1"),
            tool_use("get_pods", {"namespace": "demo"}, "t2"),
        ),
        message("end_turn", NS(type="text", text=json.dumps(DIAG))),
    )
    inv = run(investigator(claude, max_tool_calls=1).investigate(ALERT))

    assert inv.tool_calls == ["get_pods"]
    msgs = claude.requests[1]["messages"]
    results = msgs[-2]["content"]
    assert "is_error" not in results[0] and results[1]["is_error"] is True
    # Instrução do operador como mensagem de sistema, e ferramentas desligadas.
    assert msgs[-1] == {"role": "system", "content": prompts.BUDGET_EXHAUSTED}
    assert claude.requests[1]["tool_choice"] == {"type": "none"}


def test_last_turn_disables_tools():
    claude = FakeClaude(
        message("tool_use", tool_use("get_pods", {"namespace": "demo"})),
        message("end_turn", NS(type="text", text=json.dumps(DIAG))),
    )
    run(investigator(claude, max_turns=2).investigate(ALERT))
    assert [r["tool_choice"]["type"] for r in claude.requests] == ["auto", "none"]


def test_refusal_is_an_error():
    claude = FakeClaude(message("refusal"))
    with pytest.raises(InvestigationError, match="refused"):
        run(investigator(claude).investigate(ALERT))


def test_invalid_diagnosis_is_an_error():
    claude = FakeClaude(message("end_turn", NS(type="text", text='{"summary": "x"}')))
    with pytest.raises(InvestigationError, match="schema"):
        run(investigator(claude).investigate(ALERT))


def test_runaway_loop_stops_at_max_turns():
    claude = FakeClaude(*[message("tool_use", tool_use("get_pods", {"namespace": "demo"}))] * 3)
    with pytest.raises(InvestigationError, match="after 3 turns"):
        run(investigator(claude, max_turns=3).investigate(ALERT))


def test_system_prompt_is_stable():
    a = investigator(FakeClaude()).system
    b = investigator(FakeClaude()).system
    assert a == b  # nada variável (data, id) que quebre o cache


def test_schema_matches_model():
    def walk(schema, model):
        props = schema["properties"]
        assert set(props) == set(model.model_fields) == set(schema["required"])
        assert schema["additionalProperties"] is False
        for name, info in model.model_fields.items():
            sub = props[name]
            inner = getattr(info.annotation, "__args__", [None])[0]
            if sub.get("type") == "object":
                walk(sub, info.annotation)
            elif sub.get("type") == "array" and sub["items"].get("type") == "object":
                walk(sub["items"], inner)
            elif "enum" in sub:
                assert tuple(sub["enum"]) == info.annotation.__args__

    walk(SCHEMA, Diagnosis)


def test_mcp_unavailable_is_an_investigation_error():
    cfg = Settings()
    inv = Investigator(cfg, FakeClaude(), lambda: Client("http://127.0.0.1:9/mcp"))
    with pytest.raises(InvestigationError, match="MCP session failed"):
        run(inv.investigate(ALERT))
