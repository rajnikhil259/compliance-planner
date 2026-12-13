import asyncio
import time

import pytest

from app.llm.client import LLMError, LLMResponse
from app.llm.config import ModelConfig
from app.llm.gateway import Gateway
from app.llm.limiter import RateLimiter

OK = LLMResponse("ok", 10, 5, False)


def model(name, price=1.0, rpm=1000, tpm=10**7):
    return ModelConfig(id=name, api="openai", base_url="x", api_key_env="K", model=name,
                       price_per_million_tokens={"input": price, "output": price},
                       limits={"requests_per_minute": rpm, "tokens_per_minute": tpm})


class FakeTime:
    now = 0.0

    def clock(self):
        return self.now

    async def sleep(self, seconds):
        self.now += seconds
        await asyncio.sleep(0)


def run(gateway, preferred="a", seconds=30):
    async def go():
        return await gateway.complete(None, preferred, "s", "u", 10, time.monotonic() + seconds)
    return asyncio.run(go())


def provider(script):
    """script maps a model id to a list of results: an error or a reply."""
    calls = []

    async def ask(http, m, system, user, max_tokens):
        calls.append(m.id)
        result = script[m.id].pop(0)
        if isinstance(result, Exception):
            raise result
        return result
    return ask, calls


async def no_sleep(_):
    pass


@pytest.mark.parametrize("rpm, tpm", [(10, 10**7), (1000, 500)])
def test_no_60_second_window_exceeds_the_limit(rpm, tpm):
    fake = FakeTime()
    limiter = RateLimiter(rpm, tpm, fake.clock, fake.sleep)

    async def go():
        return await asyncio.gather(*[limiter.acquire(100, 10_000) for _ in range(40)])
    events = asyncio.run(go())
    for start, _ in events:
        window = [tokens for t, tokens in events if start <= t < start + 60]
        assert len(window) <= rpm and sum(window) <= tpm


def test_retries_then_succeeds():
    busy = LLMError("busy", retryable=True, status=429, retry_after=1)
    ask, calls = provider({"a": [busy, busy, OK]})
    _, used = run(Gateway({"a": model("a")}, ask, no_sleep))
    assert used.id == "a" and calls == ["a", "a", "a"]


@pytest.mark.parametrize("error", [
    LLMError("bad key", retryable=False, status=401),
    LLMError("slow down", retryable=True, status=429, retry_after=600),
])
def test_falls_back_without_pointless_retries(error):
    ask, calls = provider({"a": [error], "b": [OK]})
    _, used = run(Gateway({"a": model("a"), "b": model("b")}, ask, no_sleep))
    assert used.id == "b" and calls == ["a", "b"]


def test_all_models_failing_raises():
    error = LLMError("down", retryable=False, status=500)
    ask, _ = provider({"a": [error], "b": [error]})
    with pytest.raises(LLMError):
        run(Gateway({"a": model("a"), "b": model("b")}, ask, no_sleep))


def test_unknown_chosen_model_uses_the_cheapest():
    gateway = Gateway({"dear": model("dear", 5), "cheap": model("cheap", 1)})
    assert [m.id for m in gateway.chain("removed")] == ["cheap", "dear"]


def test_25_parallel_requests_stay_within_limits():
    calls = []

    async def ask(http, m, system, user, max_tokens):
        calls.append(m.id)
        await asyncio.sleep(0.01)
        return OK
    gateway = Gateway({"a": model("a", rpm=10), "b": model("b", rpm=20)}, ask)

    async def go():
        deadline = time.monotonic() + 0.5
        return await asyncio.gather(
            *[gateway.complete(None, "a", "s", "u", 10, deadline) for _ in range(35)],
            return_exceptions=True)
    results = asyncio.run(go())
    assert calls.count("a") == 10 and calls.count("b") == 20
    failed = [r for r in results if isinstance(r, Exception)]
    assert len(failed) == 5 and all(r.status == 429 for r in failed)


def test_output_token_limit_caps_the_request():
    asked = []

    async def ask(http, m, system, user, max_tokens):
        asked.append(max_tokens)
        return OK
    limited = model("a")
    limited.limits.output_tokens_per_minute = 1000

    async def go():
        return await Gateway({"a": limited}, ask).complete(
            None, "a", "s", "u", 2500, time.monotonic() + 5)
    asyncio.run(go())
    assert asked == [900]
