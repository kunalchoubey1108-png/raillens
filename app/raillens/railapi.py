"""Live train feed: a third-party railway API, used only as an optional, monitored dependency.

The feed says how late each train is. RailLens shifts its timetable trains by those delays while
the data is fresh, and falls back to the plain timetable when it goes stale. Calls stay inside
the provider's daily quota, and a circuit breaker stops calling a provider that keeps failing.
"""
import httpx

BREAKER_AFTER = 3  # consecutive failures before we stop calling
BREAKER_OPEN_S = 60


class LiveFeed:
    def __init__(self, url: str, client: httpx.AsyncClient, daily_budget: float = 300, stale_s: float = 90):
        self.url = url.rstrip("/")
        self.client = client
        self.interval_s = 86400 / daily_budget
        self.stale_s = max(stale_s, 2 * self.interval_s)  # one normal gap between polls is not stale
        self.delays: dict[str, float] = {}
        self.last_ok: float | None = None
        self.failures = 0
        self.open_until = 0.0

    def fresh(self, now: float) -> bool:
        return self.last_ok is not None and now - self.last_ok < self.stale_s

    def age(self, now: float) -> float | None:
        return None if self.last_ok is None else now - self.last_ok

    async def poll_once(self, now: float) -> str:
        """One call to the provider. Returns the outcome: ok, error, timeout or breaker_open."""
        if now < self.open_until:
            return "breaker_open"
        try:
            # shortcut: speaks the stand-in provider's format; a real provider needs its auth and a mapping here.
            r = await self.client.get(f"{self.url}/v1/trains/live")
            r.raise_for_status()
            delays = {str(t["rake"]): float(t["delay_min"]) for t in r.json()["trains"]}
        except httpx.TimeoutException:
            return self._failed(now, "timeout")
        except (httpx.HTTPError, ValueError, KeyError, TypeError):
            return self._failed(now, "error")
        self.delays, self.last_ok, self.failures = delays, now, 0
        return "ok"

    def _failed(self, now: float, outcome: str) -> str:
        self.failures += 1
        if self.failures >= BREAKER_AFTER:
            self.open_until = now + BREAKER_OPEN_S
        return outcome
