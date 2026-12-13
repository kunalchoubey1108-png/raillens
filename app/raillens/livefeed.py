"""Stand-in for a third-party live train API, so the live overlay works offline and without a key.

Like a crowdsourced feed, it reports about 70% of trains, each a few minutes late, with delays
that drift every 10 minutes. The chaos flag live_feed_down makes it fail with 503.
Deliberately not instrumented: to RailLens it is someone else's service.
"""
import hashlib
import os
import time

from fastapi import FastAPI, HTTPException

from .flags import FlagsClient
from .timetable import RAKES

flags = FlagsClient(os.getenv("CONTROL_URL", "http://localhost:8080"))
app = FastAPI(title="Live train feed (stand-in)", lifespan=flags.lifespan)


def _roll(*parts) -> int:
    return int(hashlib.sha256("|".join(map(str, parts)).encode()).hexdigest()[:8], 16)


@app.get("/v1/trains/live")
async def live_trains():
    if flags.current["live_feed_down"]:
        raise HTTPException(status_code=503, detail="upstream feed unavailable")
    now = time.time()
    trains = []
    for rake, _svc, _k in RAKES:
        if _roll(rake) % 10 >= 7:
            continue  # nobody on this train is sharing their location
        window = int((now + _roll(rake) % 600) // 600)  # each train's delay changes at its own moment
        trains.append({"rake": rake, "delay_min": _roll(rake) % 4 + _roll(rake, window) % 3})
    return {"updated_at": now, "trains": trains}
