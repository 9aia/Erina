"""Falhas injetáveis, lidas de variáveis de ambiente.

As falhas vêm da configuração do Deployment (Git), não de um endpoint de
"chaos": quebrar e consertar o serviço é sempre um PR. É o mesmo caminho
que o agente vai usar para propor a correção.

  FAULT_ERROR_RATE     fração de requisições que falham com 500 (0.0 a 1.0)
  FAULT_LATENCY_MS     atraso extra em cada requisição, em milissegundos
  FAULT_LEAK_MB_PER_REQ memória retida a cada requisição (vazamento), em MB
"""

import asyncio
import logging
import os
import random

log = logging.getLogger("erina_demo.faults")


def _float(name: str, default: float = 0.0) -> float:
    try:
        return float(os.environ.get(name, default))
    except ValueError:
        log.warning("invalid value for %s, using %s", name, default)
        return default


ERROR_RATE = min(max(_float("FAULT_ERROR_RATE"), 0.0), 1.0)
LATENCY_MS = max(_float("FAULT_LATENCY_MS"), 0.0)
LEAK_MB_PER_REQ = max(_float("FAULT_LEAK_MB_PER_REQ"), 0.0)

_leaked: list[bytearray] = []


class InjectedFault(Exception):
    """Erro produzido de propósito pela configuração de falhas."""


async def apply() -> None:
    if LATENCY_MS:
        await asyncio.sleep(LATENCY_MS / 1000)
    if LEAK_MB_PER_REQ:
        _leaked.append(bytearray(int(LEAK_MB_PER_REQ * 1024 * 1024)))
    if ERROR_RATE and random.random() < ERROR_RATE:
        raise InjectedFault("injected failure (FAULT_ERROR_RATE)")


def describe() -> dict:
    return {
        "error_rate": ERROR_RATE,
        "latency_ms": LATENCY_MS,
        "leak_mb_per_req": LEAK_MB_PER_REQ,
    }
