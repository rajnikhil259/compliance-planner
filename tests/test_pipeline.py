import asyncio
import json

from app.llm.client import LLMResponse
from app.pipeline.run import Planner, attach_citations, parse_json

CHUNK = {"document": "05_x.pdf", "page": 7, "text": "Open APIs are not permitted.",
         "issuer": "NSE", "type": "circular", "date": "2025-07-22", "note": ""}


class FakeIndex:
    def search(self, queries, top_k, per_document):
        return [CHUNK]


def test_parse_json_ignores_code_fences():
    assert parse_json('```json\n{"a": 1}\n```') == {"a": 1}


def test_document_and_page_come_from_our_data():
    draft = {"plan": [
        {"step": "Use unique keys", "why": "x", "citations": [{"source": "S1", "quote": "q"}]},
        {"step": "Invented", "why": "x", "citations": [{"source": "S9", "quote": "q"}]},
    ]}
    answer = attach_citations(draft, [CHUNK])
    assert answer["plan"][0]["citations"] == [{"document": "05_x.pdf", "page": 7, "quote": "q"}]
    assert len(answer["plan"]) == 1
    assert answer["open_questions"][0]["question"] == "Invented"


def test_full_pipeline_with_a_fake_model():
    replies = iter([
        "not json",  # forces the one retry
        json.dumps({"queries": ["open API"]}),
        json.dumps({"plan": [], "not_allowed": [], "open_questions": []}),
    ])

    async def fake(http, model, system, user, max_tokens):
        return LLMResponse(next(replies), 10, 5, False)

    answer = asyncio.run(Planner(index=FakeIndex(), ask=fake, pages={}).plan("scenario"))
    assert answer["usage"]["input_tokens"] == 30  # the failed try is counted too
    assert [m["step"] for m in answer["usage"]["models"]] == ["understand", "plan"]
