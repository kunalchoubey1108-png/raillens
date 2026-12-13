"""Notification: mock SMS sender."""
import asyncio
import random

from fastapi import FastAPI
from opentelemetry import trace
from pydantic import BaseModel

from . import telemetry
from .telemetry import bid

tracer, meter, log = telemetry.setup("notification")
app = FastAPI(title="RailLens notification")
telemetry.instrument(app)


class SmsReq(BaseModel):
    booking_id: str
    qr: str


@app.post("/sms")
async def sms(req: SmsReq):
    trace.get_current_span().set_attribute("booking.id", req.booking_id)
    await asyncio.sleep(random.uniform(0.02, 0.06))
    log.info(f"SMS sent with QR ticket booking_id={req.booking_id}", extra=bid(req.booking_id))
    return {"sent": True}


@app.get("/healthz")
async def healthz():
    return {"ok": True}
