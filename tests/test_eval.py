import asyncio
import json

from app.llm.budget import Budget
from app.llm.client import LLMResponse
from app.llm.gateway import Gateway
from app.pipeline.run import Planner
from app.pipeline.verify import load_pages, locate
from eval.cache import CachedGateway
from eval.run import evaluate, load_scenarios, percentile


def test_scenarios_cover_the_required_categories():
    scenarios = load_scenarios()
    count = lambda name: sum(s["category"] == name for s in scenarios)
    assert len(scenarios) >= 20
    assert count("not_allowed") >= 3 and count("unsettled") >= 3 and count("amended") >= 2


def test_every_expected_quote_is_on_its_page():
    pages = load_pages()
    for scenario in load_scenarios():
        for point in scenario["must_include"]:
            for citation in point["citations"]:
                found = locate(dict(citation), pages)
                assert found and found[0]["page"] == citation["page"], (scenario["id"], citation)


def test_percentile():
    assert percentile([4, 1, 3, 2], 0.5) == 2 and percentile([1, 2], 0.95) == 2


def test_scoring_and_cache(tmp_path):
    chunk = {"document": "d.pdf", "page": 1, "text": "Open APIs are not permitted.",
             "issuer": "NSE", "type": "circular", "date": "2025-01-01", "note": ""}
    replies = {
        "You prepare": {"queries": []},
        "You are a compliance": {"plan": [{"step": "s", "why": "w", "citations": [
            {"source": "S1", "quote": chunk["text"]}]}]},
        "You are a strict": {"verdicts": [{"id": "plan-0", "supported": True}]},
        "You grade": {"covered": [0], "violations": []},
    }
    calls = []

    async def ask(http, model, system, user, max_tokens):
        calls.append(1)
        reply = next(v for start, v in replies.items() if system.startswith(start))
        return LLMResponse(json.dumps(reply), 100, 10, False, 1.5)

    class Index:
        def search(self, *args):
            return [chunk]

    scenario = {"id": "T", "scenario": "x", "must_not_include": [], "must_include": [
        {"point": "a", "section": "plan", "citations": []},
        {"point": "b", "section": "plan", "citations": []}]}

    def run():
        planner = Planner(index=Index(), pages={("d.pdf", 1): chunk["text"]},
                          budget=Budget(10, 10))
        planner.gateway = CachedGateway(Gateway(planner.models, ask, fallback=False),
                                        tmp_path / "cache.jsonl")
        combo = {step: "oss-20b" for step in ("understand", "plan", "verify")}
        return asyncio.run(evaluate(planner, [scenario], combo, "qwen-27b", Budget(1)))[1]

    first, spent_calls = run(), len(calls)
    second = run()
    assert first["accuracy"] == 0.5 and first["hallucination_rate"] == 0
    assert first["cost_per_answer_usd"] > 0 and first["p50_s"] == 4.5
    assert second == first and len(calls) == spent_calls  # all served from the cache


def test_a_model_id_that_no_longer_exists_does_not_crash(tmp_path):
    async def ask(http, model, system, user, max_tokens):
        return LLMResponse("{}", 1, 1, False)

    planner = Planner(index=object(), pages={})
    cached = CachedGateway(Gateway(planner.models, ask, fallback=False), tmp_path / "c.jsonl")
    _, used = asyncio.run(cached.complete(None, "removed-model", "s", "u", 10, 1e12))
    assert used.id in planner.models
