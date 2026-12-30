"""Clientes HTTP somente leitura para Prometheus, Loki, Tempo e Kubernetes.

Só métodos GET, só endpoints de consulta. Nenhuma função aqui escreve em
lugar nenhum.
"""

import time
from pathlib import Path
from typing import Any

import httpx

from erina_mcp import safety
from erina_mcp.config import settings


class BackendError(RuntimeError):
    """Falha ao consultar um backend (rede, timeout ou resposta de erro)."""


async def _get(base: str, path: str, params: dict | None = None, **kwargs) -> Any:
    try:
        async with httpx.AsyncClient(
            base_url=base, timeout=settings.http_timeout_seconds, **kwargs
        ) as client:
            response = await client.get(path, params=params)
    except httpx.HTTPError as exc:
        raise BackendError(f"{base}{path}: {exc.__class__.__name__}") from exc
    if response.status_code >= 400:
        raise BackendError(
            f"{base}{path}: HTTP {response.status_code}: "
            + safety.clean_text(response.text, 300)
        )
    return response.json()


# --- Prometheus ---------------------------------------------------------------

def _series(result: list[dict]) -> dict:
    total = len(result)
    return {
        "series_total": total,
        "series_returned": min(total, settings.max_series),
        "series": result[: settings.max_series],
    }


async def prometheus_query(query: str) -> dict:
    data = await _get(settings.prometheus_url, "/api/v1/query", {"query": query})
    out = data["data"]
    return {"result_type": out["resultType"], **_series(out["result"])}


async def prometheus_query_range(query: str, minutes: int, step_seconds: int) -> dict:
    end = time.time()
    data = await _get(
        settings.prometheus_url,
        "/api/v1/query_range",
        {"query": query, "start": end - minutes * 60, "end": end, "step": step_seconds},
    )
    return _series(data["data"]["result"])


async def prometheus_alerts() -> list[dict]:
    data = await _get(settings.prometheus_url, "/api/v1/alerts")
    return [
        {
            "name": a["labels"].get("alertname"),
            "state": a["state"],
            "active_since": a.get("activeAt"),
            "labels": a["labels"],
            "annotations": a.get("annotations", {}),
            "value": a.get("value"),
        }
        for a in data["data"]["alerts"]
    ]


# --- Loki ---------------------------------------------------------------------

async def loki_query_range(logql: str, minutes: int, limit: int) -> list[dict]:
    end_ns = time.time_ns()
    data = await _get(
        settings.loki_url,
        "/loki/api/v1/query_range",
        {
            "query": logql,
            "start": end_ns - minutes * 60 * 1_000_000_000,
            "end": end_ns,
            "limit": limit,
            "direction": "backward",
        },
    )
    lines = []
    for stream in data["data"]["result"]:
        labels = stream["stream"]
        for ts, line in stream["values"]:
            lines.append(
                {
                    "ts_ns": int(ts),
                    "pod": labels.get("pod"),
                    "container": labels.get("container"),
                    "line": safety.clean_text(line),
                }
            )
    lines.sort(key=lambda x: x["ts_ns"], reverse=True)
    return lines[:limit]


# --- Tempo --------------------------------------------------------------------

async def tempo_search(traceql: str, minutes: int, limit: int) -> list[dict]:
    end = int(time.time())
    data = await _get(
        settings.tempo_url,
        "/api/search",
        {"q": traceql, "start": end - minutes * 60, "end": end, "limit": limit},
    )
    return [
        {
            "trace_id": t["traceID"].zfill(32),
            "root_service": t.get("rootServiceName"),
            "root_name": t.get("rootTraceName"),
            "start_unix_ns": t.get("startTimeUnixNano"),
            "duration_ms": t.get("durationMs"),
        }
        for t in data.get("traces", [])
    ]


def _attr_value(value: dict) -> Any:
    for key in ("stringValue", "intValue", "doubleValue", "boolValue"):
        if key in value:
            return value[key]
    return None


async def tempo_trace(trace_id: str) -> dict:
    data = await _get(settings.tempo_url, f"/api/traces/{trace_id}")
    spans, namespaces = [], set()
    for batch in data.get("batches", []):
        resource = {
            a["key"]: _attr_value(a["value"]) for a in batch["resource"]["attributes"]
        }
        namespaces.add(resource.get("k8s.namespace.name"))
        for scope in batch.get("scopeSpans", []):
            for span in scope.get("spans", []):
                attrs = {
                    a["key"]: _attr_value(a["value"]) for a in span.get("attributes", [])
                }
                start, end = int(span["startTimeUnixNano"]), int(span["endTimeUnixNano"])
                spans.append(
                    {
                        "service": resource.get("service.name"),
                        "pod": resource.get("k8s.pod.name"),
                        "name": span.get("name"),
                        "kind": span.get("kind"),
                        "status": span.get("status", {}).get("code", "STATUS_CODE_UNSET"),
                        "status_message": safety.clean_text(
                            span.get("status", {}).get("message", ""), 300
                        ),
                        "start_unix_ns": start,
                        "duration_ms": round((end - start) / 1e6, 2),
                        "span_id": span.get("spanId"),
                        "parent_span_id": span.get("parentSpanId"),
                        "http": {
                            k: v for k, v in attrs.items()
                            if k.startswith(("http.", "url.", "server."))
                        },
                    }
                )
    spans.sort(key=lambda s: s["start_unix_ns"])
    return {"namespaces": sorted(n for n in namespaces if n), "spans": spans}


# --- Kubernetes ---------------------------------------------------------------

def _k8s_auth() -> dict:
    sa = Path(settings.service_account_dir)
    token = sa / "token"
    if settings.kubernetes_api_url.startswith("https://") and token.exists():
        return {
            "headers": {"Authorization": f"Bearer {token.read_text().strip()}"},
            "verify": str(sa / "ca.crt"),
        }
    return {}


async def k8s_pods(namespace: str) -> list[dict]:
    data = await _get(
        settings.kubernetes_api_url, f"/api/v1/namespaces/{namespace}/pods", **_k8s_auth()
    )
    pods = []
    for pod in data["items"]:
        statuses = pod["status"].get("containerStatuses", [])
        pods.append(
            {
                "name": pod["metadata"]["name"],
                "phase": pod["status"].get("phase"),
                "node": pod["spec"].get("nodeName"),
                "started_at": pod["status"].get("startTime"),
                "containers": [
                    {
                        "name": c["name"],
                        "image": c.get("image"),
                        "ready": c.get("ready"),
                        "restarts": c.get("restartCount", 0),
                        "state": next(iter(c.get("state", {})), None),
                        "waiting_reason": c.get("state", {}).get("waiting", {}).get("reason"),
                        "last_termination": {
                            k: c["lastState"]["terminated"].get(k)
                            for k in ("reason", "exitCode", "finishedAt")
                        }
                        if "terminated" in c.get("lastState", {})
                        else None,
                    }
                    for c in statuses
                ],
            }
        )
    return pods


async def k8s_events(namespace: str, minutes: int) -> list[dict]:
    data = await _get(
        settings.kubernetes_api_url, f"/api/v1/namespaces/{namespace}/events", **_k8s_auth()
    )
    cutoff = time.time() - minutes * 60
    events = []
    for ev in data["items"]:
        when = ev.get("lastTimestamp") or ev.get("eventTime") or ev["metadata"].get(
            "creationTimestamp"
        )
        try:
            ts = time.mktime(time.strptime(when[:19], "%Y-%m-%dT%H:%M:%S")) - time.timezone
        except (TypeError, ValueError):
            ts = time.time()
        if ts < cutoff:
            continue
        events.append(
            {
                "time": when,
                "type": ev.get("type"),
                "reason": ev.get("reason"),
                "object": f'{ev["involvedObject"].get("kind")}/{ev["involvedObject"].get("name")}',
                "count": ev.get("count"),
                "message": safety.clean_text(ev.get("message", ""), 500),
            }
        )
    events.sort(key=lambda e: e["time"] or "", reverse=True)
    return events[: settings.max_log_lines]
