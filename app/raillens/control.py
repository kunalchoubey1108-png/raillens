"""Control: chaos flags for the live demo, plus the payment-vs-ticket reconciler."""
import asyncio
import os
import time
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import FileResponse
from opentelemetry.metrics import Observation

from . import telemetry
from .logic import DEFAULT_FLAGS, STATION_INFO, clamp_flags, reconcile
from .telemetry import bid
from .timetable import positions

tracer, meter, log = telemetry.setup("control")
PAYMENT_URL = os.getenv("PAYMENT_URL", "http://localhost:8001")
TICKET_URL = os.getenv("TICKET_URL", "http://localhost:8002")
GRAFANA_URL = os.getenv("GRAFANA_PUBLIC_URL", "http://localhost:3300")
RECONCILE_EVERY_S = 5

state = {"flags": dict(DEFAULT_FLAGS), "missing": [], "reported": set()}
client = httpx.AsyncClient(timeout=2.0)  # not instrumented: background polling, not user traffic

meter.create_observable_gauge(
    "raillens_paid_without_ticket",
    callbacks=[lambda _options: [Observation(len(state["missing"]))]],
    description="Bookings paid more than 5 s ago with no ticket issued (last 5 min)")

# Info metric: one constant series per station, so Grafana can join coordinates onto booking metrics.
_STATION_LABELS = [{"line": line, "station": s["name"], "lat": str(s["lat"]), "lon": str(s["lon"])}
                   for line, stations in STATION_INFO.items() for s in stations]
meter.create_observable_gauge(
    "raillens_station_info",
    callbacks=[lambda _options: [Observation(1, labels) for labels in _STATION_LABELS]],
    description="Station coordinates per line (value is always 1)")

_trains = {"at": None, "list": []}


def _train_axis(axis: str):
    def observe(_options):
        now = int(time.time())
        if _trains["at"] != now:  # lat and lon come from the same moment
            _trains.update(at=now, list=positions(now))
        return [Observation(t[axis], {"rake": t["rake"], "line": t["line"], "service": t["service"]})
                for t in _trains["list"]]
    return observe


meter.create_observable_gauge("raillens_train_lat", callbacks=[_train_axis("lat")],
                              description="Simulated train position: latitude per rake")
meter.create_observable_gauge("raillens_train_lon", callbacks=[_train_axis("lon")],
                              description="Simulated train position: longitude per rake")


async def reconcile_once() -> None:
    paid = (await client.get(f"{PAYMENT_URL}/ledger")).json()
    ticketed = set((await client.get(f"{TICKET_URL}/ledger")).json())
    state["missing"] = reconcile(paid, ticketed, time.time())
    for booking_id in state["missing"]:
        if booking_id not in state["reported"]:
            log.warning(f"RECONCILIATION paid but no ticket booking_id={booking_id}", extra=bid(booking_id))
    state["reported"] = set(state["missing"])


async def reconcile_loop() -> None:
    while True:
        try:
            await reconcile_once()
        except (httpx.HTTPError, ValueError) as e:
            log.warning(f"reconciliation skipped: {type(e).__name__}")
        await asyncio.sleep(RECONCILE_EVERY_S)


@asynccontextmanager
async def lifespan(_app):
    task = asyncio.create_task(reconcile_loop())
    yield
    task.cancel()


app = FastAPI(title="RailLens control", lifespan=lifespan)
telemetry.instrument(app)


@app.get("/")
async def chaos_page():
    return FileResponse(Path(__file__).parent / "static" / "chaos.html")


@app.get("/flags")
async def get_flags():
    return state["flags"]


@app.post("/flags")
async def set_flags(request: Request):
    changes = clamp_flags(await request.json())
    state["flags"].update(changes)
    log.info(f"chaos flags changed {changes}")
    return state["flags"]


@app.get("/status")
async def status():
    return {"flags": state["flags"], "paid_without_ticket": len(state["missing"]),
            "missing": state["missing"][-15:], "grafana": GRAFANA_URL}


@app.post("/reset")
async def reset():
    state["flags"] = dict(DEFAULT_FLAGS)
    state["missing"], state["reported"] = [], set()
    for url in (PAYMENT_URL, TICKET_URL):
        try:
            await client.post(f"{url}/ledger/reset")
        except httpx.HTTPError:
            log.warning(f"could not reset ledger at {url}")
    log.info("chaos flags changed: all clear, ledgers reset")
    return state["flags"]
