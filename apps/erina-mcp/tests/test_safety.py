"""Testes da validação de entrada e do tratamento de texto não confiável.

Cada teste de recusa representa uma tentativa que um agente manipulado
poderia fazer: sair do namespace permitido, injetar sintaxe na consulta,
esconder instruções com caracteres invisíveis.
"""

import pytest

from erina_mcp import queries, safety


def test_logql_always_has_namespace_filter():
    assert queries.logql("demo") == '{namespace="demo"}'


def test_logql_full():
    q = queries.logql("demo", app="payments", contains="failed", level="ERROR")
    assert q == '{namespace="demo", app="payments"} |= "failed" | logfmt | level="ERROR"'


@pytest.mark.parametrize("ns", ["argocd", "monitoring", "kube-system", "demo\"}", ""])
def test_namespace_outside_allowlist_is_refused(ns):
    with pytest.raises(safety.ValidationError):
        queries.logql(ns)


def test_contains_cannot_break_out_of_the_string():
    # Tentativa de fechar a string e acrescentar outro seletor.
    q = queries.logql("demo", contains='x"} or {namespace="argocd')
    assert q == '{namespace="demo"} |= "x\\"} or {namespace=\\"argocd"'
    assert q.count('{namespace="demo"}') == 1


@pytest.mark.parametrize("app", ["Payments", "pay ments", 'x",namespace="argocd', "-x"])
def test_invalid_app_is_refused(app):
    with pytest.raises(safety.ValidationError):
        queries.logql("demo", app=app)


def test_invalid_level_is_refused():
    with pytest.raises(safety.ValidationError):
        queries.logql("demo", level="DEBUG")


def test_traceql_always_has_namespace_filter():
    q = queries.traceql("demo", service="payments", errors_only=True, min_duration_ms=500)
    assert q == (
        '{ resource.k8s.namespace.name = "demo" && resource.service.name = "payments"'
        " && status = error && duration > 500ms }"
    )


@pytest.mark.parametrize("service", ['payments" || true', "a" * 64, "pay ments"])
def test_invalid_service_is_refused(service):
    with pytest.raises(safety.ValidationError):
        queries.traceql("demo", service=service)


@pytest.mark.parametrize(
    "value", ["../../etc", "1067F53577A88E4DB9F73F29BA5016E9X", "a" * 33, "z" * 32, ""]
)
def test_invalid_trace_id_is_refused(value):
    with pytest.raises(safety.ValidationError):
        safety.trace_id(value)


def test_trace_id_without_leading_zeros_is_padded():
    # Formato real devolvido pela busca do Tempo (31 dígitos).
    assert safety.trace_id("35a0d605eb1c6e238fc2d04071e4b41") == "035a0d605eb1c6e238fc2d04071e4b41"


def test_trace_id_is_normalized():
    assert safety.trace_id(" 1067F53577A88E4DB9F73F29BA5016E9 ") == "1067f53577a88e4db9f73f29ba5016e9"


@pytest.mark.parametrize("m", [0, -5, 100_000])
def test_time_window_is_bounded(m):
    with pytest.raises(safety.ValidationError):
        safety.minutes(m)


def test_clean_text_removes_invisible_characters():
    # Zero-width space, bidi override e escape ANSI: usados para esconder
    # conteúdo do olho humano sem escondê-lo do modelo.
    text = "ok\u200b\u202edone\x1b[31m red"
    assert safety.clean_text(text) == "okdone[31m red"


def test_clean_text_truncates():
    out = safety.clean_text("a" * 50, limit=10)
    assert out.startswith("a" * 10) and "truncated 40 chars" in out


def test_untrusted_wrapper_carries_notice():
    out = safety.untrusted(["x"], query="q")
    assert out["notice"].startswith("UNTRUSTED DATA")
    assert out["items"] == ["x"] and out["query"] == "q"
