# erina-mcp

Servidor MCP **somente leitura** com as ferramentas que o agente do Erina usa para investigar incidentes. Transporte Streamable HTTP em `:8080/mcp` (stateless, respostas JSON).

| Ferramenta | Fonte | Entrada |
|---|---|---|
| `list_alerts` | Prometheus | — |
| `query_metrics` / `query_metrics_range` | Prometheus | PromQL livre (até 2000 caracteres), janela e passo limitados |
| `search_logs` | Loki | `namespace`, `app`, `pod`, `contains`, `level`: **estruturados**; o servidor monta o LogQL |
| `search_traces` | Tempo | `namespace`, `service`, `errors_only`, `min_duration_ms`: o servidor monta o TraceQL |
| `get_trace` | Tempo | `trace_id` (hex) |
| `get_pods` / `get_events` | Kubernetes | `namespace` |

## Decisões de segurança

- **Nada escreve.** O código só faz GET em endpoints de consulta. A ServiceAccount só lê `pods` e `events` no namespace `demo`, via Role (não ClusterRole). Corrigir é papel de um PR revisado por humano.
- **Lista de namespaces permitidos** (`ALLOWED_NAMESPACES`), checada antes de qualquer consulta. Em logs e traces, o filtro de namespace faz parte da consulta montada pelo servidor, e o agente não consegue removê-lo. O `get_trace` recusa traces com spans de namespaces fora da lista.
- **Sem linguagem de consulta livre para logs e traces.** Um agente manipulado não consegue escrever `{namespace="argocd"}`: só existem parâmetros validados e escapados (testes em `tests/test_safety.py`).
- **Saída não confiável marcada.** Linhas de log, mensagens de evento e status de spans voltam dentro de um objeto com um aviso `UNTRUSTED DATA`, sem caracteres de controle ou invisíveis (zero-width, bidi, ANSI) e com tamanho limitado.
- **Limites** de séries, linhas, spans, janela de tempo e timeout HTTP: protegem os backends e o contexto do modelo.
- **DNS rebinding:** só os hosts de `ALLOWED_HOSTS` são aceitos (`421` para os demais).
- **Rede:** só pods do namespace `erina` alcançam o servidor. Ele, por sua vez, só alcança as portas de consulta de Prometheus, Loki e Tempo.

A PromQL é livre porque a API do Prometheus é só de leitura e as métricas não carregam texto de terceiros. O custo: ela não é filtrada por namespace.

## Desenvolvimento

```sh
cd apps/erina-mcp
uv venv && uv pip install --require-hashes -r requirements.txt -r requirements-dev.in
.venv/bin/python -m pytest -q tests

# Local, contra o cluster (port-forwards + kubectl proxy):
PROMETHEUS_URL=http://127.0.0.1:19090 LOKI_URL=http://127.0.0.1:13100 \
TEMPO_URL=http://127.0.0.1:13200 KUBERNETES_API_URL=http://127.0.0.1:18001 \
.venv/bin/python -m erina_mcp.server
```
