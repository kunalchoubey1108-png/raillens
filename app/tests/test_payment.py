import asyncio
import os

os.environ.setdefault("OTEL_SDK_DISABLED", "true")  # no collector in unit tests

import httpx

from raillens import payment
from raillens.logic import PaymentLedger


def test_request_still_queued_when_the_caller_gives_up_is_dropped_without_a_charge(monkeypatch):
    monkeypatch.setattr(payment, "ledger", PaymentLedger())
    monkeypatch.setattr(payment, "QUEUE_WAIT_S", 0.05, raising=False)

    async def pay():
        monkeypatch.setattr(payment, "gateway", asyncio.Semaphore(0))  # every UPI slot is busy
        transport = httpx.ASGITransport(app=payment.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://payment") as client:
            req = client.post("/pay", json={"booking_id": "MUM-AAAAAA", "amount": 20, "upi_app": "GPay"})
            return await asyncio.wait_for(req, 2)  # before the fix it queued forever

    r = asyncio.run(pay())
    assert r.status_code == 503
    assert payment.ledger.paid_at() == {}
