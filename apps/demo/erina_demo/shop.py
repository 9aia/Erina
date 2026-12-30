"""Loja: recebe pedidos e chama o serviço de pagamentos.

Cada /checkout gera um trace com dois serviços (shop -> payments). O
contexto do trace atravessa a chamada HTTP no header `traceparent`, que a
instrumentação do httpx injeta e a do FastAPI lê do outro lado.
"""

import os
import random
import uuid

import httpx
from fastapi import FastAPI, HTTPException

from erina_demo import faults, logs

log = logs.setup("shop")
app = FastAPI(title="shop")

PAYMENTS_URL = os.environ.get("PAYMENTS_URL", "http://payments:8080")
client = httpx.AsyncClient(base_url=PAYMENTS_URL, timeout=5.0)


@app.get("/healthz")
async def healthz() -> dict:
    return {"status": "ok", "faults": faults.describe()}


@app.post("/checkout")
async def checkout() -> dict:
    await faults.apply()
    order_id = uuid.uuid4().hex[:8]
    amount_cents = random.randint(500, 50_000)
    log.info("checkout started order_id=%s amount_cents=%s", order_id, amount_cents)

    try:
        response = await client.post(
            "/pay", json={"order_id": order_id, "amount_cents": amount_cents}
        )
        response.raise_for_status()
    except httpx.HTTPError as exc:
        log.error("checkout failed order_id=%s error=%r", order_id, exc)
        raise HTTPException(status_code=502, detail="payment failed") from exc

    log.info("checkout completed order_id=%s", order_id)
    return {"order_id": order_id, **response.json()}
