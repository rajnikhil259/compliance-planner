"""Find the cheapest model per step that reaches the quality bar, without trying them all.

python -m optimize --eval eval/scenarios.jsonl --min-quality 0.8 --budget-usd 5

1. Screen on a few scenarios: the current choice, then each model used for every step.
2. From the best of those, change one step at a time and keep a change if it is better.
   With 3 steps and N models that is at most 1 + N + 3(N-1) combinations, not N^3.
3. Confirm the best --finalists (default 3) on the full set; stop at the first that passes.

"Better" means: passing beats failing; among passing, cheaper wins; among failing,
higher quality wins. --budget-usd caps the money the search itself spends.
"""
import argparse
import asyncio
import csv
import sys
from datetime import datetime, timezone
from pathlib import Path

import yaml

from app.llm.budget import Budget
from eval.run import SCENARIOS, build_planner, evaluate, load_scenarios

STEPS = ("plan", "understand", "verify")  # the step that matters most is searched first
FIELDS = ["understand", "plan", "verify", "stage", "scenarios", "quality", "accuracy",
          "hallucination_rate", "cost_per_answer_usd", "p50_s", "p95_s", "passed",
          "search_spend_usd"]


class OutOfBudget(Exception):
    pass


def rank(result: dict, bar: float) -> tuple:
    cost = result["cost_per_answer_usd"]
    if result["quality"] >= bar:
        return (1, -cost, result["quality"])
    return (0, result["quality"], -cost)


def screening_set(scenarios: list[dict], size: int) -> list[dict]:
    """Take from each category in turn, so a small sample still covers all of them."""
    groups = {}
    for scenario in scenarios:
        groups.setdefault(scenario["category"], []).append(scenario)
    mixed = []
    while any(groups.values()):
        mixed += [group.pop(0) for group in groups.values() if group]
    return mixed[:size]


async def search(model_ids: list[str], start: dict, run, bar: float, finalists: int = 3):
    """run(combo, stage) returns a result. Returns (combo, result) of the winner."""
    screened, confirmed = {}, {}

    async def screen(combo):
        key = tuple(combo[step] for step in STEPS)
        if key not in screened:
            screened[key] = (combo, await run(combo, "screen"))
        return screened[key][1]

    def ordered(results):
        return sorted(results.values(), key=lambda pair: rank(pair[1], bar), reverse=True)

    try:
        for combo in [start] + [dict.fromkeys(STEPS, m) for m in model_ids]:
            await screen(combo)
        best = ordered(screened)[0][0]
        for step in STEPS:
            for model in model_ids:
                candidate = best | {step: model}
                if rank(await screen(candidate), bar) > rank(await screen(best), bar):
                    best = candidate
        for combo, _ in ordered(screened)[:finalists]:
            result = await run(combo, "full")
            confirmed[tuple(combo[step] for step in STEPS)] = (combo, result)
            if result["quality"] >= bar:
                return combo, result
    except OutOfBudget:
        print("Search budget used up: keeping the best result so far.")
    results = confirmed or screened
    if not results:
        raise SystemExit("The budget was too small to evaluate any combination.")
    return ordered(results)[0]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--eval", default=SCENARIOS)
    parser.add_argument("--min-quality", type=float, default=0.8)
    parser.add_argument("--budget-usd", type=float, default=5.0)
    parser.add_argument("--screen", type=int, default=8, help="scenarios used to screen")
    parser.add_argument("--finalists", type=int, default=3, help="confirmed on the full set")
    args = parser.parse_args()
    asyncio.run(optimize(args))


async def optimize(args):
    scenarios = load_scenarios(args.eval)
    planner = build_planner(args.budget_usd)
    budget: Budget = planner.budget  # planner and judge spend from the same cap
    blended = lambda m: 3 * m.price_per_million_tokens.input + m.price_per_million_tokens.output
    model_ids = [m.id for m in sorted(planner.models.values(), key=blended)]
    judge = planner.settings["judge"]
    judge = judge if judge in planner.models else model_ids[-1]
    # Keep the judge out of the candidates, so no model grades its own answers.
    if len(model_ids) >= 3:
        model_ids = [m for m in model_ids if m != judge]
    start = {step: planner.chosen.get(step) for step in STEPS}
    start = {s: m if m in model_ids else model_ids[0] for s, m in start.items()}

    Path("reports").mkdir(exist_ok=True)
    report = open("reports/optimize.csv", "w", newline="", encoding="utf-8")
    writer = csv.DictWriter(report, FIELDS, extrasaction="ignore")
    writer.writeheader()

    async def run(combo, stage):
        chosen = scenarios if stage == "full" else screening_set(scenarios, args.screen)
        print(f"\n== {stage}: {combo}", flush=True)
        rows, result = await evaluate(planner, chosen, combo, judge, budget)
        if result["budget_exhausted"]:
            raise OutOfBudget
        # A provider limit says nothing about quality: stop instead of scoring it.
        if any("rate limit" in r["error"] or "HTTP 429" in r["error"] for r in rows):
            raise SystemExit("Stopped by a provider rate limit. Run the same command "
                             "later; saved replies are reused.")
        # A scenario that failed scores zero, so an unreliable model cannot win.
        done = sum(not r["error"] for r in rows)
        result["quality"] = round(result["quality"] * done / len(chosen), 3)
        writer.writerow(combo | result | {
            "stage": stage, "passed": result["quality"] >= args.min_quality,
            "search_spend_usd": round(budget.spent, 6)})
        report.flush()
        return result

    combo, result = await search(model_ids, start, run, args.min_quality,
                                 args.finalists)
    report.close()
    passed = result["quality"] >= args.min_quality
    selected = {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "min_quality": args.min_quality,
        "met_quality_bar": passed,
        "judge": judge,
        "steps": {step: combo[step] for step in ("understand", "plan", "verify")},
        "metrics": {k: result[k] for k in ("scenarios", "quality", "hallucination_rate",
                                           "cost_per_answer_usd", "p50_s", "p95_s")},
    }
    Path("config/selected.yaml").write_text(yaml.safe_dump(selected, sort_keys=False),
                                            encoding="utf-8")
    print(f"\nSelected {selected['steps']} quality={result['quality']}")
    if not passed:
        print(f"WARNING: no combination reached {args.min_quality}. "
              "selected.yaml holds the best one found.", file=sys.stderr)
