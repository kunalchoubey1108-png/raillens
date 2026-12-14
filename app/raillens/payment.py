"""Payment: mock UPI gateway with limited capacity, so it saturates first at peak."""
import asyncio
import os
import random
import time

from fastapi import FastAPI, HTTPException
from opentelemetry import trace
from pydantic import BaseModel

from . import telemetry
from .flags import FlagsClient
from .logic import PAYMENT_TIMEOUT_S, PaymentLedger
from .telemetry import bid

tracer, meter, log = telemetry.setup("payment")
GATEWAY_SLOTS = int(os.getenv("GATEWAY_SLOTS", "4"))
SLOW_UPI_S = 3.0
# Give up queueing while a normal UPI call (<= 0.4 s) can still finish before booking times out.
# Serving requests booking has already abandoned is what kept the queue full after a peak.
QUEUE_WAIT_S = PAYMENT_TIMEOUT_S - 0.5

duplicates = meter.create_counter("raillens_duplicate_charges", description="Extra charges for an already-paid booking")
flags = FlagsClient(os.getenv("CONTROL_URL", "http://localhost:8080"))
ledger = PaymentLedger()
gateway = asyncio.Semaphore(GATEWAY_SLOTS)
app = FastAPI(title="RailLens payment", lifespan=flags.lifespan)
telemetry.instrument(app)


class PayReq(BaseModel):
    booking_id: str
    amount: int
    upi_app: str


@app.post("/pay")
async def pay(req: PayReq):
    span = trace.get_current_span()
    span.set_attributes({"booking.id": req.booking_id, "upi.app": req.upi_app})
    idempotent = flags.current["idempotency"]

    if idempotent and ledger.has(req.booking_id):
        payment_id, _ = ledger.charge(req.booking_id, req.amount, True, time.time())
        span.set_attribute("payment.idempotent_replay", True)
        log.info(f"retry deduplicated, no new charge booking_id={req.booking_id} payment_id={payment_id}",
                 extra=bid(req.booking_id))
        return {"payment_id": payment_id}

    with tracer.start_as_current_span("upi.gateway.queue"):
        try:
            await asyncio.wait_for(gateway.acquire(), QUEUE_WAIT_S)
        except TimeoutError:
            log.warning(f"UPI gateway busy for {QUEUE_WAIT_S:.1f}s, rejected without charging "
                        f"booking_id={req.booking_id}", extra=bid(req.booking_id))
            raise HTTPException(status_code=503, detail="UPI gateway busy") from None
    try:
        # Charge only once a gateway slot is ours, so a rejected request costs the commuter nothing.
        payment_id, duplicate = ledger.charge(req.booking_id, req.amount, idempotent, time.time())
        ledger.prune(time.time())
        if duplicate:
            duplicates.add(1, {"upi_app": req.upi_app})
            span.set_attribute("payment.duplicate", True)
            log.warning(f"DUPLICATE CHARGE booking_id={req.booking_id} payment_id={payment_id} amount=₹{req.amount}",
                        extra=bid(req.booking_id))

        with tracer.start_as_current_span("upi.gateway.call") as call:
            slow = random.random() < flags.current["upi_slow_rate"]
            call.set_attributes({"upi.app": req.upi_app, "upi.slow": slow, "booking.id": req.booking_id})
            await asyncio.sleep(SLOW_UPI_S if slow else random.uniform(0.15, 0.4))
    finally:
        gateway.release()

    log.info(f"payment captured booking_id={req.booking_id} payment_id={payment_id} amount=₹{req.amount} "
             f"via {req.upi_app}", extra=bid(req.booking_id))
    return {"payment_id": payment_id}


@app.get("/ledger")
async def get_ledger():
    ledger.prune(time.time())
    return ledger.paid_at()


@app.post("/ledger/reset")
async def reset_ledger():
    global ledger
    ledger = PaymentLedger()
    return {"ok": True}


@app.get("/healthz")
async def healthz():
    return {"ok": True}
