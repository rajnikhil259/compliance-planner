"""Scenario -> understand (LLM) -> search (code) -> plan (LLM)
-> verify (code + LLM) -> cited answer."""
import asyncio
import json
import os
import sys
import time
from functools import lru_cache
from pathlib import Path

import httpx
import yaml
from dotenv import load_dotenv

from app.llm.budget import Budget, RequestBudget
from app.llm.client import complete
from app.llm.config import load_models
from app.llm.gateway import Gateway
from app.pipeline import verify
from app.search import SearchIndex

PROMPTS = Path(__file__).parent / "prompts"
REQUEST_TIMEOUT_S = float(os.getenv("REQUEST_TIMEOUT_S", "90"))


class PipelineError(Exception):
    pass


def read_yaml(path: str) -> dict:
    return yaml.safe_load(Path(path).read_text(encoding="utf-8"))


def parse_json(text: str) -> dict:
    """Models sometimes wrap JSON in code fences or add a sentence around it."""
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end < start:
        raise ValueError("no JSON object in reply")
    return json.loads(text[start:end + 1])


@lru_cache(maxsize=1)
def default_index() -> SearchIndex:
    return SearchIndex()


def format_sources(chunks: list[dict]) -> str:
    blocks = []
    for number, c in enumerate(chunks, start=1):
        head = (f"[S{number}] {c['issuer']} {c['type']}, dated {c['date']}, "
                f"file {c['document']}, page {c['page']}")
        note = f"\nNOTE: {c['note']}" if c["note"] else ""
        blocks.append(f"{head}{note}\n{c['text']}")
    return "\n\n".join(blocks)


def attach_citations(draft: dict, chunks: list[dict]) -> dict:
    """The model only names a source ID. Document and page come from our own data,
    so they cannot be invented."""
    by_id = {f"S{n}": c for n, c in enumerate(chunks, start=1)}
    answer = {"plan": [], "not_allowed": [], "open_questions": []}
    for q in draft.get("open_questions", []):
        answer["open_questions"].append({"question": str(q.get("question", "")),
                                         "why_unclear": str(q.get("why_unclear", ""))})
    for section, fields in (("plan", ("step", "why")), ("not_allowed", ("what", "alternative"))):
        for item in draft.get(section, []):
            citations = []
            for citation in item.get("citations", []):
                chunk = by_id.get(str(citation.get("source", "")).strip("[] "))
                if chunk and citation.get("quote"):
                    citations.append({"document": chunk["document"], "page": chunk["page"],
                                      "quote": citation["quote"]})
            clean = {name: str(item.get(name, "")) for name in fields}
            if citations:
                answer[section].append(clean | {"citations": citations})
            else:  # never show an unsupported claim as a rule
                answer["open_questions"].append({
                    "question": clean[fields[0]],
                    "why_unclear": "No supporting source was cited for this point."})
    return answer


class Planner:
    def __init__(self, index: SearchIndex | None = None, models=None, ask=complete, pages=None,
                 budget: Budget | None = None):
        self.index = index or default_index()
        self.budget = budget or Budget()
        self.pages = verify.load_pages() if pages is None else pages
        self.models = models or load_models()
        self.settings = read_yaml("config/pipeline.yaml")
        self.chosen = read_yaml("config/selected.yaml")["steps"]
        self.gateway = Gateway(self.models, ask)  # tests pass a fake ask
        self.timeout_s = REQUEST_TIMEOUT_S

    async def call(self, http, step: str, user: str, usage: dict, deadline: float,
                   budget: RequestBudget) -> dict:
        system = (PROMPTS / f"{step}.txt").read_text(encoding="utf-8")
        for _ in range(2):  # one more try if the reply is not valid JSON
            reply, model = await self.gateway.complete(
                http, self.chosen.get(step), system, user,
                self.settings["max_tokens"][step], deadline, budget)
            usage["input_tokens"] += reply.input_tokens
            usage["output_tokens"] += reply.output_tokens
            try:
                result = parse_json(reply.text)
            except ValueError:
                continue
            usage["models"].append({"step": step, "model": model.id})
            return result
        raise PipelineError(f"Step '{step}' did not return valid JSON")

    def retrieve(self, queries: list[str]) -> list[dict]:
        """Reserved places: the best two chunks for each always_search query, then the
        best hits for the scenario text itself (queries[0]), so that the model's more
        general queries cannot push them out. All queries together fill the rest."""
        top_k, per_document = self.settings["top_k"], self.settings["per_document"]
        chunks = []
        for query in self.settings["always_search"]:
            chunks += [c for c in self.index.search([query], 2, per_document) if c not in chunks]
        chunks += [c for c in self.index.search(queries[:1], self.settings["scenario_hits"],
                                                per_document) if c not in chunks]
        chunks += [c for c in self.index.search(queries, top_k, per_document) if c not in chunks]
        return chunks[:top_k]

    async def plan(self, scenario: str, max_cost_usd: float | None = None) -> dict:
        budget = self.budget.request(max_cost_usd)
        started = time.monotonic()
        deadline = started + self.timeout_s
        usage = {"cost_usd": 0.0, "input_tokens": 0, "output_tokens": 0,
                 "latency_ms": 0, "models": []}
        async with httpx.AsyncClient() as http:
            understood = await self.call(http, "understand", f"Scenario:\n{scenario}",
                                         usage, deadline, budget)
            queries = [scenario] + [str(q) for q in understood.get("queries", [])][:6]
            chunks = self.retrieve(queries)
            user = f"Sources:\n{format_sources(chunks)}\n\nScenario:\n{scenario}"
            draft = await self.call(http, "plan", user, usage, deadline, budget)

            answer = verify.check_quotes(attach_citations(draft, chunks), self.pages)
            if answer["plan"] or answer["not_allowed"]:
                checked = await self.call(http, "verify",
                                          verify.judge_input(answer, self.pages),
                                          usage, deadline, budget)
                answer = verify.apply_verdicts(answer, checked.get("verdicts", []))
        usage["latency_ms"] = int((time.monotonic() - started) * 1000)
        usage["cost_usd"] = round(budget.spent, 6)
        return answer | {"usage": usage}


async def main():
    load_dotenv()
    print(json.dumps(await Planner().plan(" ".join(sys.argv[1:])), indent=2))


if __name__ == "__main__":
    asyncio.run(main())
