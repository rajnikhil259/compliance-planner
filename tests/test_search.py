from datetime import date

import pytest

from app.pipeline.run import Planner
from app.search import CHUNKS, SearchIndex

pytestmark = pytest.mark.skipif(not CHUNKS.exists(), reason="run the ingest steps first")


def documents(results):
    return {r["document"][:2] for r in results}


def test_replaced_documents_are_never_returned():
    index = SearchIndex(as_of=date(2026, 12, 12))
    assert not {"10", "13"} & documents(index.chunks)


def test_as_of_date_uses_the_rules_of_that_day():
    index = SearchIndex(as_of=date(2026, 1, 1))
    found = documents(index.chunks)
    assert "10" in found and "13" in found
    assert "11" not in found and "12" not in found


@pytest.mark.parametrize("query, expected", [
    ("open APIs not permitted unique vendor client specific API key", {"01", "03", "05"}),
    ("static IP only for tech savvy retail investors undertaking", {"12"}),
    ("threshold orders per second registration not required", {"03"}),
    ("black box algo provider register as research analyst", {"01", "05", "09"}),
])
def test_finds_the_key_rule(query, expected):
    results = SearchIndex(as_of=date(2026, 12, 12)).search([query], top_k=5)
    assert expected & documents(results)


def test_hosting_exception_reaches_the_model():
    """Regression: the model once forbade tech-savvy clients from hosting their own algos."""
    chunks = Planner().retrieve(["clients run their own Python strategies through the API"])
    text = " ".join(" ".join(c["text"].split()) for c in chunks)
    assert "Tech Savvy client is required to host" in text
