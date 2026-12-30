"""Serviço HTTP: recebe o webhook do Alertmanager e investiga em segundo plano.

POST /alerts      webhook do Alertmanager (responde 202 na hora)
GET  /diagnoses   últimos diagnósticos (memória do processo)
GET  /healthz     probe

O Alertmanager espera resposta rápida e reenvia em caso de erro, então o
webhook só valida e enfileira; um worker único faz as investigações, uma
por vez (controle de custo).
"""

import asyncio
import contextlib
import json
import logging
import os
import time
from collections import deque
from collections.abc import Callable
from typing import Any

import uvicorn
from mcp.client.client import Client
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from erina_agent import alerts
from erina_agent.agent import Investigation, InvestigationError, Investigator, default_client
from erina_agent.config import Settings, settings as default_settings

log = logging.getLogger("erina_agent")


class Gate:
    """Decide se um alerta vira investigação: deduplicação e limite por hora."""

    def __init__(self, cfg: Settings, clock: Callable[[], float] = time.monotonic) -> None:
        self.cfg = cfg
        self.clock = clock
        self.last_seen: dict[str, float] = {}
        self.started: deque[float] = deque()

    def admit(self, alert: alerts.Alert) -> str | None:
        """None se pode investigar; senão, o motivo da recusa."""
        now = self.clock()
        last = self.last_seen.get(alert.fingerprint)
        if last is not None and now - last < self.cfg.alert_cooldown_seconds:
            return "duplicate"
        while self.started and now - self.started[0] >= 3600:
            self.started.popleft()
        if len(self.started) >= self.cfg.max_investigations_per_hour:
            return "rate_limited"
        self.last_seen[alert.fingerprint] = now
        self.started.append(now)
        return None


def _record(inv: Investigation) -> dict:
    return {
        "alertname": inv.alert.name,
        "fingerprint": inv.alert.fingerprint,
        "labels": inv.alert.labels,
        "turns": inv.turns,
        "tool_calls": inv.tool_calls,
        "usage": vars(inv.usage),
        "diagnosis": inv.diagnosis.model_dump(),
    }


def build_app(
    cfg: Settings = default_settings,
    investigator: Investigator | None = None,
) -> Starlette:
    queue: asyncio.Queue[alerts.Alert] = asyncio.Queue(maxsize=cfg.queue_size)
    gate = Gate(cfg)
    recent: deque[dict] = deque(maxlen=cfg.keep_diagnoses)

    def make_investigator() -> Investigator:
        return investigator or Investigator(cfg, default_client(), lambda: Client(cfg.mcp_url))

    async def worker(inv_engine: Investigator) -> None:
        while True:
            alert = await queue.get()
            try:
                log.info("investigating %s (%s)", alert.name, alert.fingerprint)
                inv = await inv_engine.investigate(alert)
                record = _record(inv)
                recent.appendleft(record)
                # Uma linha JSON por diagnóstico: o Alloy leva para o Loki, e
                # o diagnóstico aparece no Grafana ao lado dos logs da app.
                log.info("diagnosis %s", json.dumps(record, ensure_ascii=False))
            except (InvestigationError, TimeoutError) as exc:
                log.error("investigation of %s failed: %s", alert.name, exc)
                recent.appendleft(
                    {"alertname": alert.name, "fingerprint": alert.fingerprint, "error": str(exc)}
                )
            except Exception:
                log.exception("investigation of %s crashed", alert.name)
            finally:
                queue.task_done()

    async def receive(request: Request) -> JSONResponse:
        body = await request.body()
        if len(body) > cfg.max_body_bytes:
            return JSONResponse({"error": "payload too large"}, status_code=413)
        try:
            parsed = alerts.parse(json.loads(body), cfg.max_alerts_per_request)
        except (ValueError, alerts.PayloadError) as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)

        outcome: dict[str, int] = {}
        for alert in parsed:
            if not alerts.actionable(alert, cfg.allowed_namespaces):
                status = "ignored"
            elif (reason := gate.admit(alert)) is not None:
                status = reason
            else:
                try:
                    queue.put_nowait(alert)
                    status = "queued"
                except asyncio.QueueFull:
                    status = "queue_full"
            outcome[status] = outcome.get(status, 0) + 1
            if status != "ignored":
                log.info("alert %s (%s): %s", alert.name, alert.fingerprint, status)
        # 202 mesmo quando nada foi enfileirado: reenviar não mudaria a decisão.
        return JSONResponse(outcome, status_code=202)

    async def diagnoses(_: Request) -> JSONResponse:
        return JSONResponse(list(recent))

    async def healthz(_: Request) -> JSONResponse:
        return JSONResponse({"status": "ok", "queued": queue.qsize()})

    @contextlib.asynccontextmanager
    async def lifespan(_: Starlette) -> Any:
        # Criado aqui para uma configuração errada derrubar o pod na subida.
        task = asyncio.create_task(worker(make_investigator()))
        try:
            yield
        finally:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task

    app = Starlette(
        routes=[
            Route("/alerts", receive, methods=["POST"]),
            Route("/diagnoses", diagnoses, methods=["GET"]),
            Route("/healthz", healthz, methods=["GET"]),
        ],
        lifespan=lifespan,
    )
    app.state.queue = queue
    app.state.recent = recent
    return app


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="level=%(levelname)s logger=%(name)s msg=%(message)s")
    uvicorn.run(build_app(), host="0.0.0.0", port=int(os.environ.get("PORT", "8080")), log_level="info")


if __name__ == "__main__":
    main()
