"""Testes do webhook: validação, filtro, deduplicação e limite por hora."""

from dataclasses import replace

import pytest
from starlette.testclient import TestClient

from erina_agent import alerts
from erina_agent.config import Settings
from erina_agent.service import Gate, build_app


def payload(*items):
    return {"version": "4", "status": "firing", "alerts": list(items)}


def alert(fp="aa01", status="firing", namespace="demo", **labels):
    return {
        "status": status,
        "fingerprint": fp,
        "labels": {"alertname": "DemoHighErrorRate", "namespace": namespace, **labels},
        "annotations": {"summary": "payments com erro"},
        "startsAt": "2026-12-30T10:00:00Z",
    }


class IdleInvestigator:
    """Nunca roda: os testes olham só a fila."""

    async def investigate(self, alert):  # pragma: no cover
        raise AssertionError("not expected")


@pytest.fixture
def app():
    # Worker fora do ar: sem lifespan, a fila só acumula.
    return build_app(replace(Settings(), queue_size=2), IdleInvestigator())


def test_firing_alert_in_allowed_namespace_is_queued(app):
    r = TestClient(app).post("/alerts", json=payload(alert()))
    assert r.status_code == 202 and r.json() == {"queued": 1}
    assert app.state.queue.get_nowait().labels["alertname"] == "DemoHighErrorRate"


def test_resolved_and_foreign_alerts_are_ignored(app):
    r = TestClient(app).post(
        "/alerts",
        json=payload(alert("aa01", status="resolved"), alert("aa02", namespace="kube-system")),
    )
    assert r.json() == {"ignored": 2} and app.state.queue.empty()


def test_duplicate_alert_is_not_investigated_twice(app):
    client = TestClient(app)
    client.post("/alerts", json=payload(alert("aa01")))
    r = client.post("/alerts", json=payload(alert("aa01")))
    assert r.json() == {"duplicate": 1} and app.state.queue.qsize() == 1


def test_queue_full(app):
    r = TestClient(app).post("/alerts", json=payload(alert("a1"), alert("a2"), alert("a3")))
    assert r.json() == {"queued": 2, "queue_full": 1}


@pytest.mark.parametrize(
    "body",
    [b"not json", b"[]", b'{"alerts": "x"}', b'{"version": "3", "alerts": []}'],
)
def test_bad_payload_is_rejected(app, body):
    r = TestClient(app).post("/alerts", content=body)
    assert r.status_code == 400


def test_oversized_payload_is_rejected():
    app = build_app(replace(Settings(), max_body_bytes=100), IdleInvestigator())
    r = TestClient(app).post("/alerts", json=payload(alert(), alert("bb02")))
    assert r.status_code == 413


def test_rate_limit_per_hour():
    now = [0.0]
    gate = Gate(replace(Settings(), max_investigations_per_hour=2), clock=lambda: now[0])
    a = [alerts.Alert("firing", f"f{i}") for i in range(4)]
    assert [gate.admit(x) for x in a[:3]] == [None, None, "rate_limited"]
    now[0] = 3601
    assert gate.admit(a[3]) is None


def test_cooldown_expires():
    now = [0.0]
    gate = Gate(replace(Settings(), alert_cooldown_seconds=60), clock=lambda: now[0])
    a = alerts.Alert("firing", "f1")
    assert gate.admit(a) is None and gate.admit(a) == "duplicate"
    now[0] = 61
    assert gate.admit(a) is None


def test_alert_text_is_sanitized_and_marked_as_data():
    [a] = alerts.parse(
        payload(alert(summary_x="ok\u202eevil\x1b[31m", pod="p" * 900)), max_alerts=5
    )
    assert a.labels["summary_x"] == "okevil[31m"
    assert len(a.labels["pod"]) == alerts.MAX_FIELD_CHARS
    text = alerts.render(a)
    assert text.count("<alert>") == 1 and text.rstrip().endswith("</alert>")


def test_invalid_fingerprint_is_dropped():
    assert alerts.parse(payload(alert(fp="../etc")), max_alerts=5) == []


def test_healthz(app):
    assert TestClient(app).get("/healthz").json()["status"] == "ok"
