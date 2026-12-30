"""Logs em logfmt com o trace_id do span atual.

Cada linha leva trace_id e span_id. No Grafana, isso liga um log ao trace
que o produziu (e o Tempo já liga o trace aos logs do pod). Para o agente,
é o que permite ir de "esta linha de erro" para "esta requisição inteira".

A configuração é explícita, em vez de depender do OTEL_PYTHON_LOG_CORRELATION,
porque o uvicorn reconfigura o logging depois da instrumentação e apaga o
handler que ela instala.
"""

import logging
import sys

from opentelemetry import trace

FORMAT = (
    "ts=%(asctime)s level=%(levelname)s logger=%(name)s "
    "trace_id=%(trace_id)s span_id=%(span_id)s msg=%(message)r"
)


class TraceContextFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        ctx = trace.get_current_span().get_span_context()
        record.trace_id = format(ctx.trace_id, "032x") if ctx.is_valid else "-"
        record.span_id = format(ctx.span_id, "016x") if ctx.is_valid else "-"
        return True


def setup(name: str) -> logging.Logger:
    handler = logging.StreamHandler(sys.stdout)
    handler.addFilter(TraceContextFilter())
    handler.setFormatter(logging.Formatter(FORMAT, datefmt="%Y-%m-%dT%H:%M:%S"))
    for logger_name in (name, "erina_demo"):
        logger = logging.getLogger(logger_name)
        logger.handlers = [handler]
        logger.setLevel(logging.INFO)
        logger.propagate = False
    return logging.getLogger(name)
