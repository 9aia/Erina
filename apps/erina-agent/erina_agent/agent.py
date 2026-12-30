"""O loop de investigação: Claude decide quais ferramentas chamar, nós executamos.

Loop manual (e não o tool runner do SDK) porque cada passo precisa de uma
regra nossa: só ferramentas somente leitura, orçamento de chamadas e de
turnos, resultados truncados, recusa tratada e diagnóstico validado.
"""

import asyncio
import json
import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import anthropic
from pydantic import ValidationError

from erina_agent import prompts
from erina_agent.alerts import Alert, render
from erina_agent.config import Settings
from erina_agent.diagnosis import SCHEMA, Diagnosis

log = logging.getLogger("erina_agent.agent")

# Em uma recusa dos classificadores de segurança, a API repete a mesma
# requisição em um modelo de fallback escolhido por ela, dentro da mesma chamada.
FALLBACK_BETA = "server-side-fallback-2026-07-01"


class InvestigationError(RuntimeError):
    """A investigação terminou sem diagnóstico."""


@dataclass
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_input_tokens: int = 0
    cache_creation_input_tokens: int = 0

    def add(self, usage: Any) -> None:
        for name in vars(self):
            setattr(self, name, getattr(self, name) + (getattr(usage, name, 0) or 0))


@dataclass
class Investigation:
    alert: Alert
    diagnosis: Diagnosis
    turns: int
    tool_calls: list[str] = field(default_factory=list)
    usage: Usage = field(default_factory=Usage)


def read_only_tools(mcp_tools: list[Any]) -> list[dict]:
    """Converte as ferramentas MCP para o formato da API, só as somente leitura.

    O servidor MCP já só expõe leitura; esta é a segunda barreira: se um dia
    alguém adicionar uma ferramenta que escreve, o agente não a recebe.
    Ordenadas por nome para a lista ser sempre igual (cache de prompt).
    """
    tools = []
    for tool in sorted(mcp_tools, key=lambda t: t.name):
        ann = tool.annotations
        if ann is None or ann.read_only_hint is not True or ann.destructive_hint is True:
            log.warning("skipping MCP tool %s: not annotated read-only", tool.name)
            continue
        tools.append(
            {
                "name": tool.name,
                "description": tool.description or "",
                "input_schema": tool.input_schema,
            }
        )
    return tools


def _leaf(exc: BaseException) -> BaseException:
    """A primeira exceção de verdade dentro de ExceptionGroups aninhados."""
    while isinstance(exc, BaseExceptionGroup) and exc.exceptions:
        exc = exc.exceptions[0]
    return exc


def _result_text(result: Any, limit: int) -> str:
    text = "\n".join(b.text for b in result.content if getattr(b, "type", "") == "text")
    if len(text) > limit:
        text = text[:limit] + f"\n[truncated: result exceeded {limit} characters]"
    return text or "(empty result)"


class Investigator:
    def __init__(
        self,
        settings: Settings,
        client: Any,
        mcp_factory: Callable[[], Any],
    ) -> None:
        self.settings = settings
        self.client = client
        self.mcp_factory = mcp_factory
        # Bloco de sistema com breakpoint de cache explícito: ferramentas +
        # sistema são iguais em toda investigação.
        self.system = [
            {
                "type": "text",
                "text": prompts.system_prompt(settings.language, settings.allowed_namespaces),
                "cache_control": {"type": "ephemeral"},
            }
        ]

    async def investigate(self, alert: Alert) -> Investigation:
        failure: Exception | None = None
        try:
            async with asyncio.timeout(self.settings.investigation_timeout_seconds):
                async with self.mcp_factory() as mcp:
                    try:
                        tools = read_only_tools((await mcp.list_tools()).tools)
                        if not tools:
                            raise InvestigationError("the MCP server exposed no read-only tools")
                        return await self._loop(alert, mcp, tools)
                    except Exception as exc:
                        # Relançado fora da sessão MCP: dentro dela, o task
                        # group do cliente embrulharia o erro em um ExceptionGroup.
                        failure = exc
        except TimeoutError:
            raise
        except Exception as exc:
            if failure is None:  # falhou ao abrir ou fechar a sessão MCP
                raise InvestigationError(f"MCP session failed: {_leaf(exc)!r}") from exc
        raise failure

    async def _create(self, messages: list, tools: list, final: bool) -> Any:
        return await self.client.beta.messages.create(
            model=self.settings.model,
            max_tokens=self.settings.max_tokens,
            system=self.system,
            tools=tools,
            # No último turno nenhuma ferramenta pode ser chamada.
            tool_choice={"type": "none"} if final else {"type": "auto"},
            messages=messages,
            thinking={"type": "adaptive"},
            output_config={
                "effort": self.settings.effort,
                # A resposta final (sem ferramentas) sai neste formato.
                "format": {"type": "json_schema", "schema": SCHEMA},
            },
            # Cache automático da conversa que cresce a cada turno.
            cache_control={"type": "ephemeral"},
            betas=[FALLBACK_BETA],
            fallbacks="default",
        )

    async def _loop(self, alert: Alert, mcp: Any, tools: list[dict]) -> Investigation:
        allowed = {t["name"] for t in tools}
        messages: list[dict] = [{"role": "user", "content": render(alert)}]
        calls: list[str] = []
        usage = Usage()
        final = False

        for turn in range(1, self.settings.max_turns + 1):
            final = final or turn == self.settings.max_turns
            response = await self._create(messages, tools, final)
            usage.add(response.usage)
            log.info(
                "turn %d: stop=%s request_id=%s", turn, response.stop_reason,
                getattr(response, "_request_id", None),
            )

            if response.stop_reason == "refusal":
                details = getattr(response, "stop_details", None)
                raise InvestigationError(
                    f"model refused (category={getattr(details, 'category', None)})"
                )
            if response.stop_reason == "max_tokens":
                raise InvestigationError("response hit max_tokens before finishing")

            # A resposta inteira volta para o histórico (inclusive blocos de
            # pensamento): o histórico só cresce, nunca é editado.
            messages.append({"role": "assistant", "content": response.content})

            if response.stop_reason == "pause_turn":
                continue

            if response.stop_reason == "tool_use":
                results = []
                for block in response.content:
                    if block.type != "tool_use":
                        continue
                    results.append(await self._run_tool(mcp, block, allowed, calls))
                messages.append({"role": "user", "content": results})
                if len(calls) >= self.settings.max_tool_calls and not final:
                    final = True
                    # Instrução do operador no meio da conversa: mensagem de
                    # sistema, não texto de usuário.
                    messages.append({"role": "system", "content": prompts.BUDGET_EXHAUSTED})
                continue

            text = next((b.text for b in reversed(response.content) if b.type == "text"), None)
            if text is None:
                raise InvestigationError(f"no diagnosis in final response ({response.stop_reason})")
            try:
                diagnosis = Diagnosis.model_validate_json(text)
            except ValidationError as exc:
                raise InvestigationError(f"diagnosis did not match the schema: {exc}") from exc
            return Investigation(alert, diagnosis, turn, calls, usage)

        raise InvestigationError(f"no diagnosis after {self.settings.max_turns} turns")

    async def _run_tool(self, mcp: Any, block: Any, allowed: set[str], calls: list[str]) -> dict:
        def result(content: str, error: bool = False) -> dict:
            out = {"type": "tool_result", "tool_use_id": block.id, "content": content}
            if error:
                out["is_error"] = True
            return out

        if block.name not in allowed:
            return result(f"Unknown tool {block.name!r}.", error=True)
        if len(calls) >= self.settings.max_tool_calls:
            return result("Tool budget exhausted; this call was not executed.", error=True)

        calls.append(block.name)
        log.info("tool call %d: %s %s", len(calls), block.name, json.dumps(block.input)[:300])
        try:
            res = await mcp.call_tool(block.name, block.input)
        except Exception as exc:  # falha de transporte: o modelo vê o erro e segue
            log.warning("tool %s failed: %s", block.name, exc)
            return result(f"Tool call failed: {type(exc).__name__}", error=True)
        return result(_result_text(res, self.settings.max_tool_result_chars), error=res.is_error)


def default_client() -> anthropic.AsyncAnthropic:
    # A chave vem de ANTHROPIC_API_KEY (Secret no cluster). O SDK já repete
    # erros transitórios (429, 5xx, conexão).
    return anthropic.AsyncAnthropic(max_retries=3, timeout=300.0)
