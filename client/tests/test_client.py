import asyncio

import httpx
import pytest

from compliance_client import (AsyncPlannerClient, BudgetExceededError, InvalidRequestError,
                               PlannerClient, PlannerConnectionError, PlannerTimeoutError,
                               RateLimitedError, ServerError)

ANSWER = {"plan": [], "not_allowed": [], "open_questions": [],
          "usage": {"cost_usd": 0.001, "input_tokens": 1, "output_tokens": 2,
                    "latency_ms": 3, "models": [{"step": "plan", "model": "m"}]}}
SCENARIO = "A broker wants to offer an API."


def error(status, kind):
    return httpx.Response(status, json={"error": {"type": kind, "message": "why"}})


def scripted(*results):
    """A fake server that gives these results in order, and counts the calls."""
    calls, queue = [], list(results)

    def handler(request):
        calls.append(request)
        result = queue.pop(0)
        if isinstance(result, Exception):
            raise result
        return result
    return httpx.MockTransport(handler), calls


def client(*results):
    transport, calls = scripted(*results)
    planner = PlannerClient(transport=transport)
    planner._sleep = lambda seconds: None
    return planner, calls


def test_typed_response():
    planner, calls = client(httpx.Response(200, json=ANSWER))
    assert planner.plan(SCENARIO, max_cost_usd=0.05).usage.output_tokens == 2
    assert b"max_cost_usd" in calls[0].content


@pytest.mark.parametrize("status, kind, expected", [
    (402, "budget_exceeded", BudgetExceededError),
    (422, "invalid_request", InvalidRequestError),
    (504, "upstream_timeout", PlannerTimeoutError),
    (500, "internal_error", ServerError),
])
def test_typed_errors_without_retry(status, kind, expected):
    planner, calls = client(error(status, kind))
    with pytest.raises(expected) as caught:
        planner.plan(SCENARIO)
    assert caught.value.status == status and len(calls) == 1


def test_retries_rate_limit_then_succeeds():
    planner, calls = client(error(429, "rate_limited"), httpx.Response(200, json=ANSWER))
    planner.plan(SCENARIO)
    assert len(calls) == 2


def test_gives_up_after_max_retries():
    planner, calls = client(*[error(429, "rate_limited")] * 3)
    with pytest.raises(RateLimitedError):
        planner.plan(SCENARIO)
    assert len(calls) == 3


def test_connection_errors_are_retried_but_read_timeouts_are_not():
    planner, calls = client(*[httpx.ConnectError("down")] * 3)
    with pytest.raises(PlannerConnectionError):
        planner.plan(SCENARIO)
    assert len(calls) == 3
    planner, calls = client(httpx.ReadTimeout("slow"))
    with pytest.raises(PlannerTimeoutError):
        planner.plan(SCENARIO)
    assert len(calls) == 1


def test_bad_input_never_reaches_the_server():
    planner, calls = client()
    with pytest.raises(InvalidRequestError):
        planner.plan("short")
    assert calls == []


def test_async_client():
    async def go():
        transport, calls = scripted(error(503, "service_unavailable"),
                                    httpx.Response(200, json=ANSWER))

        async def no_wait(seconds):
            pass
        async with AsyncPlannerClient(transport=transport) as planner:
            planner._sleep = no_wait
            result = await planner.plan(SCENARIO)
        return result, calls
    result, calls = asyncio.run(go())
    assert result.usage.cost_usd == 0.001 and len(calls) == 2
