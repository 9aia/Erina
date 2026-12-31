"""Serviço de pagamentos: o elo que falha nos cenários de incidente."""

import random
import uuid

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel

from erina_demo import faults, logs

log = logs.setup("payments")
app = FastAPI(title="payments")


class Payment(BaseModel):
    order_id: str
    amount_cents: int


@app.get("/healthz")
async def healthz() -> dict:
    return {"status": "ok", "faults": faults.describe()}


@app.post("/pay")
async def pay(payment: Payment) -> dict:
    try:
        await faults.apply()
    except faults.InjectedFault as exc:
        log.error(
            "payment failed order_id=%s amount_cents=%s error=%s",
            payment.order_id,
            payment.amount_cents,
            exc,
        )
        raise HTTPException(status_code=500, detail="payment provider error") from exc

    if payment.amount_cents <= 0:
        raise HTTPException(status_code=422, detail="amount must be positive")

    transaction_id = uuid.uuid4().hex[:12]
    log.info(
        "payment authorized order_id=%s amount_cents=%s transaction_id=%s",
        payment.order_id,
        payment.amount_cents,
        transaction_id,
    )
    return {"transaction_id": transaction_id, "approved": random.random() > 0.01}
