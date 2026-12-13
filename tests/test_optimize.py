import asyncio

from optimize.search import OutOfBudget, screening_set, search

MODELS = ["cheap", "mid", "dear", "xl", "xxl"]
PRICE = {name: n + 1 for n, name in enumerate(MODELS)}
START = dict.fromkeys(("plan", "understand", "verify"), "cheap")


def fake(bar_needs="dear", limit=10**6):
    """Quality passes only if the plan step uses bar_needs or better."""
    calls = []

    async def run(combo, stage):
        if len(calls) >= limit:
            raise OutOfBudget
        calls.append((tuple(combo.values()), stage))
        good = MODELS.index(combo["plan"]) >= MODELS.index(bar_needs)
        return {"quality": 0.9 if good else 0.5,
                "cost_per_answer_usd": sum(PRICE[m] for m in combo.values())}
    return run, calls


def test_finds_the_cheapest_passing_mix_without_trying_everything():
    run, calls = fake()
    combo, result = asyncio.run(search(MODELS, START, run, 0.8))
    assert combo == {"plan": "dear", "understand": "cheap", "verify": "cheap"}
    assert result["quality"] == 0.9
    assert len(calls) < 25  # out of 125 possible combinations


def test_stops_at_the_budget_and_keeps_the_best_so_far():
    run, calls = fake(limit=5)
    combo, result = asyncio.run(search(MODELS, START, run, 0.8))
    assert len(calls) == 5 and result["quality"] == 0.9


def test_screening_set_covers_every_category():
    scenarios = [{"category": c, "n": n} for c in "abcd" for n in range(5)]
    assert {s["category"] for s in screening_set(scenarios, 4)} == set("abcd")
