"""Booking: the commuter-facing API. Owns the booking ID and the business metrics."""
import os
import time

import httpx
from fastapi import FastAPI, HTTPException
from fastapi.responses import JSONResponse
from opentelemetry import trace
from opentelemetry.trace import Status, StatusCode
from pydantic import BaseModel

from . import telemetry
from .flags import FlagsClient
from .logic import fare, new_booking_id, on_line
from .telemetry import bid

tracer, meter, log = telemetry.setup("booking")
PAYMENT_URL = os.getenv("PAYMENT_URL", "http://localhost:8001")
TICKET_URL = os.getenv("TICKET_URL", "http://localhost:8002")
PAYMENT_TIMEOUT_S = 2.0
PAYMENT_ATTEMPTS = 3

bookings = meter.create_counter("raillens_bookings", description="Bookings by final status")
payments = meter.create_counter("raillens_payments", description="Payment outcome as the commuter sees it")
time_to_ticket = meter.create_histogram("raillens_time_to_ticket", unit="s", description="Tap to QR ticket")

flags = FlagsClient(os.getenv("CONTROL_URL", "http://localhost:8080"))
client = telemetry.traced_client(timeout=httpx.Timeout(PAYMENT_TIMEOUT_S))
app = FastAPI(title="RailLens booking", lifespan=flags.lifespan)
telemetry.instrument(app)


class BookReq(BaseModel):
    line: str = "Western"
    src: str
    dst: str
    klass: str = "second"
    upi_app: str = "GPay"


def _fail(span, booking_id: str, status: str, message: str, amount: int, where: dict) -> JSONResponse:
    bookings.add(1, {"status": status, **where})
    span.set_status(Status(StatusCode.ERROR, message))
    log.error(f"{message} booking_id={booking_id}", extra=bid(booking_id))
    return JSONResponse(status_code=502, content={"booking_id": booking_id, "status": status, "fare": amount})


async def _pay(span, booking_id: str, amount: int, upi_app: str) -> str | None:
    for attempt in range(1, PAYMENT_ATTEMPTS + 1):
        try:
            r = await client.post(f"{PAYMENT_URL}/pay",
                                  json={"booking_id": booking_id, "amount": amount, "upi_app": upi_app})
            r.raise_for_status()
            return r.json()["payment_id"]
        except httpx.TimeoutException:
            reason = f"timed out after {PAYMENT_TIMEOUT_S:.0f}s"
        except httpx.HTTPError as e:
            reason = type(e).__name__
        span.add_event("payment.retry", {"attempt": attempt, "reason": reason})
        log.warning(f"payment attempt {attempt}/{PAYMENT_ATTEMPTS} {reason} booking_id={booking_id}",
                    extra=bid(booking_id))
    return None


@app.post("/book")
async def book(req: BookReq):
    if not (on_line(req.line, req.src) and on_line(req.line, req.dst)) or req.src == req.dst:
        raise HTTPException(status_code=422, detail=f"{req.src} -> {req.dst} is not a journey on the {req.line} line")
    start = time.perf_counter()
    booking_id = new_booking_id()
    amount = fare(req.line, req.src, req.dst, req.klass)
    where = {"line": req.line, "src_station": req.src}
    span = trace.get_current_span()
    span.set_attributes({"booking.id": booking_id, "line": req.line, "route": f"{req.src}->{req.dst}",
                         "ticket.class": req.klass, "upi.app": req.upi_app, "fare.inr": amount})
    log.info(f"booking created booking_id={booking_id} {req.line} {req.src}->{req.dst} {req.klass} fare=₹{amount}",
             extra=bid(booking_id))

    payment_id = await _pay(span, booking_id, amount, req.upi_app)
    if payment_id is None:
        payments.add(1, {"status": "failed"})
        return _fail(span, booking_id, "payment_failed", "payment failed after retries", amount, where)
    payments.add(1, {"status": "success"})
    span.set_attribute("payment.id", payment_id)

    try:
        r = await client.post(f"{TICKET_URL}/issue", json={
            "booking_id": booking_id, "line": req.line, "src": req.src, "dst": req.dst, "klass": req.klass})
        r.raise_for_status()
    except httpx.HTTPError:
        return _fail(span, booking_id, "paid_no_ticket", f"paid but no ticket issued payment_id={payment_id}",
                     amount, where)

    elapsed = time.perf_counter() - start
    time_to_ticket.record(elapsed, {"ticket_class": req.klass})  # exemplar carries this trace
    bookings.add(1, {"status": "confirmed", **where})
    log.info(f"ticket confirmed booking_id={booking_id} in {elapsed:.2f}s", extra=bid(booking_id))
    return {"booking_id": booking_id, "status": "confirmed", "fare": amount, "qr": r.json()["qr"]}


@app.get("/healthz")
async def healthz():
    return {"ok": True}
