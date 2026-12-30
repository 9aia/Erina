# Imagem da aplicação de demonstração (shop, payments, loadgen).
FROM docker.io/library/python:3.13.18-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

# --require-hashes: cada pacote é conferido contra o hash do requirements.txt.
# Um pacote adulterado no PyPI faz o build falhar.
COPY requirements.txt .
RUN pip install --require-hashes -r requirements.txt

COPY erina_demo ./erina_demo

# Usuário sem privilégios, com UID numérico para o runAsNonRoot do Kubernetes
# conseguir verificar.
RUN useradd --uid 10001 --no-create-home --shell /usr/sbin/nologin app
USER 10001

EXPOSE 8080

# opentelemetry-instrument liga a instrumentação automática (FastAPI, httpx,
# logging) sem alterar o código. O serviço é escolhido pelo argumento.
ENTRYPOINT ["opentelemetry-instrument"]
CMD ["uvicorn", "erina_demo.shop:app", "--host", "0.0.0.0", "--port", "8080"]
