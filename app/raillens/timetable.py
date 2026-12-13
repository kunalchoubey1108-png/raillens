"""Simulated trains and the Mumbai rush-hour clock. No I/O, so it can be unit tested.

Each service shuttles a fixed set of rakes between two termini: out, turn around, back.
shortcut: standard gaps between trains, the same all day, not the published timetable;
swap in a GTFS feed if one with Mumbai suburban coverage turns up.
"""
import math
from bisect import bisect_right
from collections import deque
from datetime import datetime, timedelta, timezone
from itertools import count

from .logic import STATION_INFO

IST = timezone(timedelta(hours=5, minutes=30))  # India has no daylight saving
SPEED_KMH = 32  # a slow local's average with stops, over straight-line distance
TURNAROUND_MIN = 4

_COORD = {(line, s["name"]): (s["lat"], s["lon"]) for line, ss in STATION_INFO.items() for s in ss}
_ADJ = {(line, s["name"]): s["adjacent"] for line, ss in STATION_INFO.items() for s in ss}


def path(line: str, src: str, dst: str) -> list[str]:
    """Fewest-stops route between two stations of one line."""
    if (line, src) not in _ADJ or (line, dst) not in _ADJ:
        raise ValueError(f"{src} -> {dst} is not on the {line} line")
    prev, queue = {src: None}, deque([src])
    while queue:
        station = queue.popleft()
        for nxt in _ADJ[(line, station)]:
            if nxt not in prev:
                prev[nxt] = station
                queue.append(nxt)
    if dst not in prev:
        raise ValueError(f"no {line} line route from {src} to {dst}")
    route = [dst]
    while route[-1] != src:
        route.append(prev[route[-1]])
    return route[::-1]


def _km(a: tuple, b: tuple) -> float:
    lat1, lon1, lat2, lon2 = map(math.radians, (*a, *b))
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 6371 * 2 * math.asin(math.sqrt(h))


class Service:
    def __init__(self, line: str, origin: str, terminus: str, gap_min: float):
        self.line, self.name = line, f"{origin}–{terminus}"
        self.points = [_COORD[(line, s)] for s in path(line, origin, terminus)]
        self.cum = [0.0]
        for a, b in zip(self.points, self.points[1:]):
            self.cum.append(self.cum[-1] + _km(a, b))
        self.run_min = self.cum[-1] / SPEED_KMH * 60
        self.cycle_min = 2 * (self.run_min + TURNAROUND_MIN)
        self.rakes = max(1, round(self.cycle_min / gap_min))

    def where(self, frac: float) -> tuple:
        """The point a fraction of the way from origin (0) to terminus (1)."""
        if frac <= 0:
            return self.points[0]
        if frac >= 1:
            return self.points[-1]
        d = frac * self.cum[-1]
        i = min(bisect_right(self.cum, d) - 1, len(self.cum) - 2)
        f = (d - self.cum[i]) / ((self.cum[i + 1] - self.cum[i]) or 1)
        (lat1, lon1), (lat2, lon2) = self.points[i], self.points[i + 1]
        return lat1 + f * (lat2 - lat1), lon1 + f * (lon2 - lon1)

    def position(self, k: int, t_min: float) -> tuple:
        """Where rake k of this service is at t_min, with rakes spaced one gap apart."""
        s = (t_min - k * self.cycle_min / self.rakes) % self.cycle_min
        run = self.run_min
        if s < run:
            return self.where(s / run)
        if s < run + TURNAROUND_MIN:
            return self.where(1)
        if s < 2 * run + TURNAROUND_MIN:
            return self.where(1 - (s - run - TURNAROUND_MIN) / run)
        return self.where(0)


SERVICES = [Service(*s) for s in [
    # (line, origin, terminus, minutes between trains)
    ("Western", "Churchgate", "Virar", 6),
    ("Western", "Churchgate", "Borivali", 6),
    ("Western", "Virar", "Dahanu Road", 40),
    ("Central", "CSMT", "Kalyan", 6),
    ("Central", "CSMT", "Thane", 8),
    ("Central", "CSMT", "Kasara", 30),
    ("Central", "CSMT", "Karjat", 30),
    ("Central", "Karjat", "Khopoli", 60),
    ("Harbour", "CSMT", "Panvel", 10),
    ("Harbour", "CSMT", "Goregaon", 15),
]]

# Fixed rake ids (W001, C001, H001...) keep the number of metric series constant.
_numbers = {line: count(1) for line in STATION_INFO}
RAKES = [(f"{svc.line[0]}{next(_numbers[svc.line]):03d}", svc, k) for svc in SERVICES for k in range(svc.rakes)]


def positions(now_s: float, delays: dict | None = None) -> list[dict]:
    """Every rake's position. A rake with a live delay is placed where the timetable had it that many minutes ago."""
    delays = delays or {}
    t_min = now_s / 60
    out = []
    for rake, svc, k in RAKES:
        late = delays.get(rake)
        lat, lon = svc.position(k, t_min - (late or 0))
        out.append({"rake": rake, "line": svc.line, "service": svc.name, "lat": round(lat, 5), "lon": round(lon, 5),
                    "live": int(late is not None)})
    return out


# Commuter demand by IST hour. Never below 1, so a demo outside rush hour behaves as before.
_RUSH = [(0, 1.0), (7.5, 1.0), (8.5, 2.0), (10.5, 2.0), (11.5, 1.0),
         (17, 1.0), (18, 1.6), (20.5, 1.6), (21.5, 1.0), (24, 1.0)]


def rush_factor(now_s: float) -> float:
    t = datetime.fromtimestamp(now_s, IST)
    hour = t.hour + t.minute / 60 + t.second / 3600
    for (h0, f0), (h1, f1) in zip(_RUSH, _RUSH[1:]):
        if h0 <= hour < h1:
            return f0 + (f1 - f0) * (hour - h0) / (h1 - h0)
    return 1.0
