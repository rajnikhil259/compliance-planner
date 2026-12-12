import httpx
import pytest
from fastapi.testclient import TestClient

from app.api import app, get_planner
from app.llm.client import LLMError

ANSWER = {"plan": [], "not_allowed": [], "open_questions": [],
          "usage": {"cost_usd": 0.001, "input_tokens": 1, "output_tokens": 2,
                    "latency_ms": 3, "models": [{"step": "plan", "model": "m"}]}}
BODY = {"scenario": "A broker wants to offer an API to clients."}


class FakePlanner:
    def __init__(self, error=None):
        self.error = error

    async def plan(self, scenario, max_cost_usd=None):
        if self.error:
            raise self.error
        return ANSWER


def client(error=None):
    app.dependency_overrides[get_planner] = lambda: FakePlanner(error)
    return TestClient(app, raise_server_exceptions=False)


@pytest.fixture(autouse=True)
def reset():
    yield
    app.dependency_overrides.clear()


def test_success_has_the_required_shape():
    response = client().post("/v1/plan", json=BODY | {"max_cost_usd": 0.05})
    assert response.status_code == 200 and response.json() == ANSWER


@pytest.mark.parametrize("body", [{}, {"scenario": "short"}, BODY | {"max_cost_usd": 0}])
def test_bad_input(body):
    response = client().post("/v1/plan", json=body)
    assert response.status_code == 422
    assert response.json()["error"]["type"] == "invalid_request"


def timeout_error():
    error = LLMError("t", retryable=True)
    error.__cause__ = httpx.ReadTimeout("slow")
    return error


@pytest.mark.parametrize("error, status, kind", [
    (LLMError("secret detail", retryable=True, status=429), 429, "rate_limited"),
    (LLMError("secret detail", retryable=True, status=500), 502, "upstream_error"),
    (timeout_error(), 504, "upstream_timeout"),
    (RuntimeError("no key"), 503, "service_unavailable"),
    (ValueError("bug"), 500, "internal_error"),
])
def test_errors_use_one_format_and_hide_details(error, status, kind):
    response = client(error).post("/v1/plan", json=BODY)
    assert response.status_code == status
    assert response.json()["error"]["type"] == kind
    assert "secret" not in response.text


def test_unknown_route():
    assert client().get("/nope").json()["error"]["type"] == "not_found"
