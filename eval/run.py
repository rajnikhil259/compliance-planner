"""Score the planner on eval/scenarios.jsonl:  python -m eval.run

accuracy      expected points a judge model finds in the right section, minus forbidden
              statements, divided by the number of expected points
hallucination claims whose quote is not on the page, or that the judge says the quote
              does not support, divided by all claims in the final answers
cost          model tokens x configured prices per answer (the judge is not counted)
latency       time spent inside model calls per answer (rate-limit queueing excluded)
quality       accuracy x (1 - hallucination rate)
"""
import argparse
import asyncio
import csv
import json
import math
import time
from pathlib import Path

import httpx

from app.llm.budget import Budget, BudgetExceeded
from app.llm.gateway import Gateway
from app.pipeline import verify
from app.pipeline.run import Planner
from eval.cache import CachedGateway

SCENARIOS = "eval/scenarios.jsonl"


def load_scenarios(path: str = SCENARIOS) -> list[dict]:
    with open(path, encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def percentile(values: list[float], share: float) -> float:
    ordered = sorted(values)
    return ordered[max(math.ceil(share * len(ordered)) - 1, 0)] if ordered else 0.0


def coverage_input(scenario: dict, answer: dict) -> str:
    compact = {
        "plan": [f"{i['step']} ({i['why']})" for i in answer["plan"]],
        "not_allowed": [f"{i['what']} Instead: {i['alternative']}" for i in answer["not_allowed"]],
        "open_questions": [f"{i['question']} ({i['why_unclear']})"
                           for i in answer["open_questions"]],
    }
    points = "\n".join(f"{n}. [section: {p['section']}] {p['point']}"
                       for n, p in enumerate(scenario["must_include"]))
    forbidden = "\n".join(f"{n}. {s}" for n, s in enumerate(scenario["must_not_include"]))
    return (f"Answer:\n{json.dumps(compact, indent=1)}\n\nExpected points:\n{points}\n\n"
            f"Forbidden statements:\n{forbidden or 'none'}")


async def score(planner: Planner, http, scenario: dict, answer: dict, budget) -> dict:
    usage = {"cost_usd": 0.0, "input_tokens": 0, "output_tokens": 0, "models": []}
    judge = lambda step, text: planner.call(http, step, text, usage,
                                            time.monotonic() + planner.timeout_s, budget)
    graded = await judge("judge_coverage", coverage_input(scenario, answer))
    points = scenario["must_include"]
    covered = {int(n) for n in graded.get("covered", []) if 0 <= int(n) < len(points)}
    violations = len(set(graded.get("violations", []))) if scenario["must_not_include"] else 0

    claims = [(s, n, item) for s in verify.SECTIONS for n, item in enumerate(answer[s])]
    hallucinated = 0
    if claims:
        verdicts = await judge("judge_support", verify.judge_input(answer, planner.pages))
        supported = {str(v.get("id")) for v in verdicts.get("verdicts", [])
                     if v.get("supported") is True}
        for section, number, item in claims:
            quoted = all(verify.locate(dict(c), planner.pages) for c in item["citations"])
            hallucinated += not (quoted and f"{section}-{number}" in supported)

    expected = {c["document"] for p in points for c in p["citations"]}
    cited = {c["document"] for _, _, item in claims for c in item["citations"]}
    return {
        "accuracy": round(max(len(covered) - violations, 0) / len(points), 3),
        "claims": len(claims),
        "hallucinated": hallucinated,
        "citation_recall": round(len(expected & cited) / len(expected), 3) if expected else "",
        "missed": "; ".join(p["point"] for n, p in enumerate(points) if n not in covered),
    }


async def evaluate(planner: Planner, scenarios: list[dict], combo: dict, judge: str,
                   judge_budget: Budget, answers_path: str | None = None):
    """Run one choice of models over the scenarios. Returns (rows, summary)."""
    planner.chosen = combo | {"judge_coverage": judge, "judge_support": judge}
    rows, failures_in_a_row, out_of_money = [], 0, False
    async with httpx.AsyncClient() as http:
        for scenario in scenarios:
            row = {"id": scenario["id"], "error": ""}
            try:
                planner.gateway.seconds = 0.0
                answer = await planner.plan(scenario["scenario"])
                row["seconds"] = round(planner.gateway.seconds, 2)
                row["cost_usd"] = answer["usage"]["cost_usd"]
                row |= await score(planner, http, scenario, answer,
                                   judge_budget.request(judge_budget.total))
                failures_in_a_row = 0
                if answers_path:
                    with open(answers_path, "a", encoding="utf-8") as out:
                        out.write(json.dumps({"id": scenario["id"], "answer": answer}) + "\n")
            except BudgetExceeded as error:
                print(f"Stopping: {error}")
                out_of_money = True
                break
            except Exception as error:  # one failed scenario must not end the run
                row["error"] = str(error)[:200]
                failures_in_a_row += 1
            rows.append(row)
            print(f"{row['id']}: " + (row["error"] or f"accuracy={row['accuracy']} "
                  f"hallucinated={row['hallucinated']}/{row['claims']}"), flush=True)
            if failures_in_a_row == 3:
                print("Stopping after 3 failures in a row (daily limit?). Rerun to resume.")
                break
    return rows, summarise(rows, len(scenarios)) | {"budget_exhausted": out_of_money}


def summarise(rows: list[dict], total: int) -> dict:
    done = [r for r in rows if not r["error"]]
    mean = lambda key: sum(r[key] for r in done) / len(done) if done else 0.0
    claims = sum(r["claims"] for r in done)
    hallucination = sum(r["hallucinated"] for r in done) / claims if claims else 0.0
    accuracy = mean("accuracy")
    return {
        "scenarios": f"{len(done)}/{total}",
        "complete": len(done) == total,
        "accuracy": round(accuracy, 3),
        "hallucination_rate": round(hallucination, 3),
        "quality": round(accuracy * (1 - hallucination), 3),
        "cost_per_answer_usd": round(mean("cost_usd"), 6),
        "p50_s": percentile([r["seconds"] for r in done], 0.50),
        "p95_s": percentile([r["seconds"] for r in done], 0.95),
    }


def build_planner(budget_usd: float) -> Planner:
    planner = Planner(budget=Budget(total=budget_usd, per_request=budget_usd))
    gateway = Gateway(planner.models, fallback=False)  # measure the chosen model only
    gateway.max_backoff = 90.0
    planner.gateway = CachedGateway(gateway)
    planner.timeout_s = 900.0
    return planner


async def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--eval", default=SCENARIOS)
    parser.add_argument("--limit", type=int, help="only the first N scenarios")
    parser.add_argument("--budget-usd", type=float, default=2.0)
    args = parser.parse_args()

    planner = build_planner(args.budget_usd)
    judge = planner.settings["judge"]
    if judge not in planner.models:
        judge = next(iter(planner.models))
    Path("reports").mkdir(exist_ok=True)
    Path("reports/answers.jsonl").unlink(missing_ok=True)
    rows, summary = await evaluate(planner, load_scenarios(args.eval)[:args.limit],
                                   dict(planner.chosen), judge,
                                   Budget(total=args.budget_usd), "reports/answers.jsonl")
    fields = ["id", "accuracy", "claims", "hallucinated", "citation_recall",
              "cost_usd", "seconds", "missed", "error"]
    with open("reports/eval.csv", "w", newline="", encoding="utf-8") as out:
        writer = csv.DictWriter(out, fields)
        writer.writeheader()
        writer.writerows(rows)
    Path("reports/eval_summary.json").write_text(
        json.dumps(summary | {"judge": judge}, indent=2), encoding="utf-8")
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    asyncio.run(main())
