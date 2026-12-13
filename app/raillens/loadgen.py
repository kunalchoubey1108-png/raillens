"""Commuter traffic: Poisson arrivals at BASE_RPS × Mumbai rush hour × the chaos traffic multiplier."""
import asyncio
import os
import random
import time

import httpx

from . import telemetry
from .flags import FlagsClient
from .logic import STATIONS, UPI_APPS, station_weight
from .timetable import rush_factor

tracer, meter, log = telemetry.setup("commuter-app")
BOOKING_URL = os.getenv("BOOKING_URL", "http://localhost:8000")
BASE_RPS = float(os.getenv("BASE_RPS", "4"))

flags = FlagsClient(os.getenv("CONTROL_URL", "http://localhost:8080"))
client = telemetry.traced_client(timeout=30.0)
in_flight: set[asyncio.Task] = set()


async def one_commuter() -> None:
    line = random.choice(list(STATIONS))
    stations = STATIONS[line]
    src, dst = random.choices(stations, weights=[station_weight(s) for s in stations], k=2)
    while dst == src:
        dst = random.choice(stations)
    klass = "first" if random.random() < 0.15 else "second"
    with tracer.start_as_current_span("tap: book ticket", attributes={"line": line, "route": f"{src}->{dst}"}):
        try:
            await client.post(f"{BOOKING_URL}/book", json={
                "line": line, "src": src, "dst": dst, "klass": klass, "upi_app": random.choice(UPI_APPS)})
        except httpx.HTTPError as e:
            log.warning(f"booking request failed: {type(e).__name__}")


async def main() -> None:
    asyncio.create_task(flags.run())
    log.info(f"commuter traffic started at {BASE_RPS} bookings/s")
    while True:
        task = asyncio.create_task(one_commuter())
        in_flight.add(task)
        task.add_done_callback(in_flight.discard)
        rate = BASE_RPS * rush_factor(time.time()) * flags.current["traffic_multiplier"]
        await asyncio.sleep(random.expovariate(rate))


if __name__ == "__main__":
    asyncio.run(main())
