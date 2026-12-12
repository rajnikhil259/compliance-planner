"""Per-model limit on requests and tokens in any 60-second window.

A sliding log is used instead of a token bucket: a full bucket plus its refill can let
through almost twice the limit inside one minute."""
import asyncio
import time
from collections import deque

WINDOW_S = 60.0


class RateLimiter:
    def __init__(self, requests_per_minute: int, tokens_per_minute: int,
                 clock=time.monotonic, sleep=asyncio.sleep):
        self.rpm, self.tpm = requests_per_minute, tokens_per_minute
        self.clock, self.sleep = clock, sleep
        self.events: deque[list[float]] = deque()  # [time, tokens]
        self.lock = asyncio.Lock()  # waiters are served in arrival order

    async def acquire(self, tokens: int, max_wait: float) -> list[float]:
        """Wait for room. Raises TimeoutError if it takes longer than max_wait."""
        tokens = min(tokens, self.tpm)  # a huge request waits for an empty window
        give_up_at = self.clock() + max_wait
        async with asyncio.timeout(max_wait):
            async with self.lock:
                while True:
                    now = self.clock()
                    while self.events and self.events[0][0] <= now - WINDOW_S:
                        self.events.popleft()
                    used = sum(event[1] for event in self.events)
                    if len(self.events) < self.rpm and used + tokens <= self.tpm:
                        event = [now, tokens]
                        self.events.append(event)
                        return event
                    if now >= give_up_at:
                        raise TimeoutError
                    wait = self.events[0][0] + WINDOW_S - now
                    await self.sleep(min(max(wait, 0.01), 1.0))

    @staticmethod
    def settle(event: list[float], actual_tokens: int) -> None:
        """Replace the estimate with what the call really used."""
        event[1] = actual_tokens
