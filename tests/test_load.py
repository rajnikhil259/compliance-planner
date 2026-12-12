"""50 parallel requests through the real API and pipeline, with a fake provider."""
import asyncio
import json

import httpx
import pytest

from app.api import app, get_planner
from app.llm.budget import Budget
from app.llm.client import LLMError, LLMResponse
from app.llm.config import ModelConfig
from app.pipeline.run import Planner

QUOTE = "Open APIs are not permitted."
CHUNK = {"document": "d.pdf", "page": 1, "text": QUOTE, "issuer": "NSE",
         "type": "circular", "date": "2025-07-22", "note": ""}
REPLIES = {
    "You prepare": {"queries": ["api"]},
    "You are a compliance": {"plan": [{"step": "Use keys", "why": "w", "citations": [
        {"source": "S1", "quote": QUOTE}]}], "not_allowed": [], "open_questions": []},
    "You are a strict": {"verdicts": [{"id": "plan-0", "supported": True}]},
}


class FakeIndex:
    def search(self, queries, top_k, per_document):
        return [CHUNK]


def model(name, price):
    return ModelConfig(id=name, api="openai", base_url="x", api_key_env="K", model=name,
                       price_per_million_tokens={"input": price, "output": price},
                       limits={"requests_per_minute": 1000, "tokens_per_minute": 10**7})


async def ask(http, m, system, user, max_tokens):
    await asyncio.sleep(0.01)
    if m.id == "broken":
        raise LLMError("down", retryable=False, status=500)
    reply = next(v for start, v in REPLIES.items() if system.startswith(start))
    return LLMResponse(json.dumps(reply), 1000, 100, False)


def send(budget, count=50):
    planner = Planner(index=FakeIndex(), ask=ask, pages={("d.pdf", 1): QUOTE}, budget=budget,
                      models={"broken": model("broken", 0.5), "good": model("good", 1.0)})
    app.dependency_overrides[get_planner] = lambda: planner

    async def go():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://t") as client:
            body = {"scenario": "A broker wants to offer an API."}
            return await asyncio.gather(*[client.post("/v1/plan", json=body)
                                          for _ in range(count)])
    try:
        return asyncio.run(go())
    finally:
        app.dependency_overrides.clear()


def test_totals_are_exact_when_a_provider_is_down():
    budget = Budget(total=100, per_request=1)
    responses = send(budget)
    assert [r.status_code for r in responses] == [200] * 50
    usage = [r.json()["usage"] for r in responses]
    assert sum(u["cost_usd"] for u in usage) == pytest.approx(budget.spent)
    assert sum(u["input_tokens"] for u in usage) == 50 * 3 * 1000
    assert budget.reserved == pytest.approx(0)


def test_total_budget_is_never_exceeded():
    budget = Budget(total=0.06, per_request=1)
    codes = [r.status_code for r in send(budget)]
    assert budget.spent <= 0.06 and budget.reserved == pytest.approx(0)
    assert 200 in codes and 402 in codes and set(codes) <= {200, 402}


def test_request_cap_fails_before_spending():
    budget = Budget(total=100, per_request=0.000001)
    response = send(budget, count=1)[0]
    assert response.status_code == 402
    assert response.json()["error"]["type"] == "budget_exceeded"
    assert budget.spent == 0
