"""Formato do diagnóstico.

O mesmo formato existe duas vezes, de propósito:
- SCHEMA (JSON Schema) vai na requisição como `output_config.format`, e a API
  garante que a resposta final do modelo segue esse formato;
- Diagnosis (Pydantic) valida de novo do nosso lado antes de usar.
O teste test_schema_matches_model garante que os dois não divergem.
"""

from typing import Literal

from pydantic import BaseModel, ConfigDict

Source = Literal["metrics", "logs", "traces", "kubernetes"]
Confidence = Literal["low", "medium", "high"]
Action = Literal[
    "change_config",
    "rollback",
    "adjust_resources",
    "scale",
    "restart",
    "investigate_further",
    "none",
]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Evidence(_Strict):
    source: Source
    finding: str
    reference: str


class ProposedFix(_Strict):
    action: Action
    target: str
    change: str
    rationale: str
    risk: str


class Diagnosis(_Strict):
    summary: str
    root_cause: str
    confidence: Confidence
    affected_services: list[str]
    evidence: list[Evidence]
    proposed_fix: ProposedFix
    open_questions: list[str]


def _obj(properties: dict) -> dict:
    return {
        "type": "object",
        "properties": properties,
        "required": list(properties),
        "additionalProperties": False,
    }


_STR = {"type": "string"}
_STR_LIST = {"type": "array", "items": _STR}

SCHEMA = _obj(
    {
        "summary": {**_STR, "description": "One or two sentences: what is broken and why."},
        "root_cause": {**_STR, "description": "The most likely root cause, as specific as the evidence allows."},
        "confidence": {"type": "string", "enum": list(Confidence.__args__)},
        "affected_services": _STR_LIST,
        "evidence": {
            "type": "array",
            "items": _obj(
                {
                    "source": {"type": "string", "enum": list(Source.__args__)},
                    "finding": _STR,
                    "reference": {
                        **_STR,
                        "description": "The query, trace id or object that shows it.",
                    },
                }
            ),
        },
        "proposed_fix": _obj(
            {
                "action": {"type": "string", "enum": list(Action.__args__)},
                "target": {**_STR, "description": "Kubernetes object, e.g. deployment/payments in namespace demo."},
                "change": {**_STR, "description": "The exact change to the manifest, or empty when action is none."},
                "rationale": _STR,
                "risk": _STR,
            }
        ),
        "open_questions": _STR_LIST,
    }
)
