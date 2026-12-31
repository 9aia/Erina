"""Gerador de carga: chama /checkout continuamente.

Sem tráfego não há métricas, traces nem alertas. O gerador mantém um fluxo
constante para que uma falha injetada apareça como incidente.
"""

import asyncio
import os

import httpx

from erina_demo import logs

log = logs.setup("loadgen")

SHOP_URL = os.environ.get("SHOP_URL", "http://shop:8080")
RPS = float(os.environ.get("LOADGEN_RPS", "2"))


async def main() -> None:
    interval = 1 / RPS if RPS > 0 else 1.0
    log.info("loadgen started url=%s rps=%s", SHOP_URL, RPS)
    async with httpx.AsyncClient(base_url=SHOP_URL, timeout=10.0) as client:
        while True:
            try:
                response = await client.post("/checkout")
                if response.status_code >= 500:
                    log.warning("checkout status=%s", response.status_code)
            except httpx.HTTPError as exc:
                log.warning("checkout error=%r", exc)
            await asyncio.sleep(interval)


if __name__ == "__main__":
    asyncio.run(main())
