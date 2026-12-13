"""Ticket: issues the QR ticket, then asks notification to SMS it."""
import asyncio
import os
import random
import time

import httpx
from fastapi import FastAPI, HTTPException
from opentelemetry import trace
from pydantic import BaseModel

from . import telemetry
from .flags import FlagsClient
from .logic import TicketLedger
from .telemetry import bid

tracer, meter, log = telemetry.setup("ticket")
NOTIFY_URL = os.getenv("NOTIFY_URL", "http://localhost:8003")

flags = FlagsClient(os.getenv("CONTROL_URL", "http://localhost:8080"))
client = telemetry.traced_client(timeout=2.0)
tickets = TicketLedger()
app = FastAPI(title="RailLens ticket", lifespan=flags.lifespan)
telemetry.instrument(app)


class IssueReq(BaseModel):
    booking_id: str
    line: str = ""
    src: str
    dst: str
    klass: str


@app.post("/issue")
async def issue(req: IssueReq):
    trace.get_current_span().set_attribute("booking.id", req.booking_id)
    with tracer.start_as_current_span("ticket.generate_qr", attributes={"booking.id": req.booking_id}):
        await asyncio.sleep(random.uniform(0.03, 0.12))
        failing_line = flags.current["ticket_failure_line"]
        if failing_line in ("all", req.line) and random.random() < flags.current["ticket_failure_rate"]:
            log.error(f"ticket issue failed: QR service unavailable on {req.line} line booking_id={req.booking_id}",
                      extra=bid(req.booking_id))
            raise HTTPException(status_code=503, detail="QR service unavailable")
        qr = tickets.issue(req.booking_id, time.time())
    log.info(f"QR ticket issued booking_id={req.booking_id} {req.src}->{req.dst}", extra=bid(req.booking_id))

    try:
        await client.post(f"{NOTIFY_URL}/sms", json={"booking_id": req.booking_id, "qr": qr})
    except httpx.HTTPError:
        # The ticket exists; a missed SMS must not fail the booking.
        log.warning(f"SMS not sent booking_id={req.booking_id}", extra=bid(req.booking_id))
    return {"qr": qr}


@app.get("/ledger")
async def get_ledger():
    tickets.prune(time.time())
    return sorted(tickets.ids())


@app.post("/ledger/reset")
async def reset_ledger():
    global tickets
    tickets = TicketLedger()
    return {"ok": True}


@app.get("/healthz")
async def healthz():
    return {"ok": True}
