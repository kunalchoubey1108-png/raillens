import asyncio
from contextlib import asynccontextmanager

import httpx

from .logic import DEFAULT_FLAGS, clamp_flags


class FlagsClient:
    """Polls the control service for chaos flags. Falls back to healthy defaults."""

    def __init__(self, url: str):
        self.url = url.rstrip("/")
        self.current = dict(DEFAULT_FLAGS)
        # Deliberately not instrumented: a poll every second would bury real traces.
        self._client = httpx.AsyncClient(timeout=0.5)

    async def poll_once(self) -> None:
        try:
            r = await self._client.get(f"{self.url}/flags")
            r.raise_for_status()
            self.current = {**DEFAULT_FLAGS, **clamp_flags(r.json())}
        except (httpx.HTTPError, ValueError):
            self.current = dict(DEFAULT_FLAGS)

    async def run(self) -> None:
        while True:
            await self.poll_once()
            await asyncio.sleep(1)

    @asynccontextmanager
    async def lifespan(self, app):
        task = asyncio.create_task(self.run())
        yield
        task.cancel()
