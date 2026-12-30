# erina-demo

Aplicação de demonstração que o Erina observa: dois serviços HTTP e um gerador de carga.

```
loadgen ──► shop ──► payments
             │          │
             └── traces OTLP ──► Alloy ──► Tempo
             └── logs (stdout, logfmt com trace_id) ──► Alloy ──► Loki
```

- **shop** (`POST /checkout`): cria um pedido e chama o payments.
- **payments** (`POST /pay`): autoriza o pagamento. É onde os cenários injetam falhas.
- **loadgen**: chama `/checkout` continuamente (`LOADGEN_RPS`, padrão 2/s).

A instrumentação é automática (`opentelemetry-instrument`): FastAPI e httpx geram os spans, e o header `traceparent` liga o span do shop ao do payments. Os logs saem em logfmt com o `trace_id` do span atual.

## Falhas injetáveis

As falhas são configuradas por variáveis de ambiente nos Deployments em `gitops/demo/`. Não existe endpoint de "chaos": provocar um incidente é um PR, e a correção é outro PR. É o mesmo caminho que o agente usa para propor correções.

| Variável | Efeito | Alerta esperado |
|---|---|---|
| `FAULT_ERROR_RATE` | Fração das requisições que falha com 500 (`0.3` = 30%) | `DemoHighErrorRate` em cerca de 2 a 4 min |
| `FAULT_LATENCY_MS` | Atraso extra por requisição (`1500` = 1,5 s) | `DemoHighLatency` em cerca de 3 a 5 min |
| `FAULT_LEAK_MB_PER_REQ` | Memória retida por requisição. Com o limite de 192 Mi, o container acaba em OOMKilled. | `DemoPodRestarting` |

Exemplo de cenário: em `gitops/demo/payments.yaml`, mude `FAULT_ERROR_RATE` para `"0.3"`, abra o PR e faça o merge. Para corrigir, volte para `"0"`.

## Desenvolvimento

```sh
docker build -t erina-demo:dev apps/demo
uv pip compile apps/demo/requirements.in --python-version 3.13 --generate-hashes -o apps/demo/requirements.txt
```

A imagem é publicada pelo workflow `demo-image` em `ghcr.io/9aia/erina-demo:<VERSION>`. Ao mudar o código, suba `apps/demo/VERSION` e a tag nos manifestos em `gitops/demo/` no mesmo PR.
