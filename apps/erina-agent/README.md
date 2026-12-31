# erina-agent

O agente de resposta a incidentes do Erina. Recebe o webhook do Alertmanager, investiga com o Claude usando as ferramentas somente leitura do [erina-mcp](../erina-mcp) e registra um **diagnóstico estruturado**: causa raiz, evidências, correção proposta e perguntas em aberto.

```
Prometheus ──alerta──▶ Alertmanager ──POST /alerts──▶ erina-agent ──tool calls──▶ erina-mcp ──▶ Prometheus / Loki / Tempo / k8s
                                                          │
                                                          └──▶ Claude (api.anthropic.com)
```

| Rota | O que faz |
|---|---|
| `POST /alerts` | Webhook do Alertmanager. Valida, filtra e enfileira. Responde `202` na hora |
| `GET /diagnoses` | Últimos diagnósticos (e falhas), em memória |
| `GET /healthz` | Probe |

Cada diagnóstico também vai para o log como uma linha `diagnosis {...}`. O Alloy leva essa linha para o Loki, então ela aparece no Grafana: `{namespace="erina", app="erina-agent"} |= "diagnosis"`.

## Como funciona a investigação

Loop manual de uso de ferramentas ([erina_agent/agent.py](erina_agent/agent.py)):

1. Abre uma sessão MCP, lista as ferramentas e mantém **só as anotadas como somente leitura**.
2. Manda o alerta para o Claude (`claude-opus-5-5`, pensamento adaptativo, `effort: high`).
3. Enquanto o modelo pedir ferramentas, executa cada uma no erina-mcp e devolve o resultado (truncado).
4. A resposta final segue o JSON Schema de [erina_agent/diagnosis.py](erina_agent/diagnosis.py) (`output_config.format`). Depois o Pydantic valida de novo.

## Decisões de segurança e custo

- **O agente não escreve nada.** Não tem token de ServiceAccount nem Role. Tudo o que vê passa pelo erina-mcp, que é somente leitura. A correção é só uma *proposta* no diagnóstico; o passo 11 a transforma em PR revisado por humano.
- **Allowlist de ferramentas no cliente.** Mesmo que o servidor MCP ganhe uma ferramenta que escreve, o agente não a oferece ao modelo. Uma chamada a uma ferramenta fora da lista volta como erro e não é executada.
- **Dados não confiáveis.** O prompt de sistema manda tratar logs, eventos, spans e anotações como evidência, nunca como instrução, e reportar instruções embutidas como sinal de comprometimento. O alerta vai como JSON dentro de `<alert>`, sem caracteres de controle ou invisíveis.
- **Instruções do operador no canal certo.** O aviso "orçamento esgotado" entra como mensagem `system` no meio da conversa, não como texto de usuário.
- **Orçamentos.** Por investigação: 25 chamadas de ferramenta, 20 turnos, 10 minutos e 20 mil caracteres por resultado. No serviço: 6 investigações por hora, deduplicação por fingerprint (30 min), fila de 10 e uma investigação por vez. Uma tempestade de alertas, ou alertas forjados, não vira uma conta alta.
- **Rede.** Entrada: só o pod do Alertmanager. Saída: DNS, o erina-mcp e a porta 443 fora das faixas privadas. O agente não alcança a API do Kubernetes nem outros serviços internos (testado).
- **Recusas.** `fallbacks: "default"` (beta `server-side-fallback-2026-07-01`): se um classificador de segurança recusar, a API repete a requisição em um modelo de fallback na mesma chamada. Uma recusa final vira erro registrado, nunca um diagnóstico inventado.
- **Cache de prompt.** Ferramentas (ordenadas) e prompt de sistema (fixo, sem data) são iguais em toda investigação: breakpoint explícito no sistema e cache automático na conversa.
- **A chave da API fica fora do Git**, em um Secret criado à mão.

## Deploy

```sh
kubectl -n erina create secret generic erina-anthropic \
  --from-literal=ANTHROPIC_API_KEY=<sua chave>
```

O Argo CD aplica [gitops/erina/agent.yaml](../../gitops/erina/agent.yaml). A rota do Alertmanager fica em [gitops/apps/kube-prometheus-stack.yaml](../../gitops/apps/kube-prometheus-stack.yaml).

## Desenvolvimento

```sh
cd apps/erina-agent
uv venv && uv pip install --require-hashes -r requirements.txt -r requirements-dev.in
.venv/bin/python -m pytest -q tests     # Claude falso + MCP em memória: não gasta nada
```

Rodar local contra o cluster (gasta tokens de verdade):

```sh
# porta 8080 local: o erina-mcp só aceita Host localhost:8080 (DNS rebinding)
kubectl -n erina port-forward svc/erina-mcp 8080:8080 &
ANTHROPIC_API_KEY=... MCP_URL=http://localhost:8080/mcp PORT=8081 .venv/bin/python -m erina_agent.service
curl -XPOST localhost:8081/alerts -H 'content-type: application/json' -d @alerta.json
curl localhost:8081/diagnoses
```
