import asyncio

import httpx
import pytest

from app.llm.client import LLMError, complete
from app.llm.config import ModelConfig, load_models


def make_model(api="openai", **extra):
    return ModelConfig(id="m", api=api, base_url="https://x.test/v1", api_key_env="TEST_KEY",
                       model="name", price_per_million_tokens={"input": 1, "output": 2},
                       limits={"requests_per_minute": 1, "tokens_per_minute": 1}, **extra)


def call(model, handler):
    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
            return await complete(http, model, "system", "user", 50)
    return asyncio.run(run())


@pytest.fixture(autouse=True)
def key(monkeypatch):
    monkeypatch.setenv("TEST_KEY", "secret")


def test_openai_style():
    def handler(request):
        assert request.url.path == "/v1/chat/completions"
        assert request.headers["authorization"] == "Bearer secret"
        return httpx.Response(200, json={
            "choices": [{"message": {"content": "hi"}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 3, "completion_tokens": 4}})
    reply = call(make_model(), handler)
    assert (reply.text, reply.input_tokens, reply.output_tokens) == ("hi", 3, 4)


def test_anthropic_style():
    def handler(request):
        assert request.url.path == "/v1/messages"
        assert request.headers["x-api-key"] == "secret"
        return httpx.Response(200, json={
            "content": [{"type": "text", "text": "hi"}], "stop_reason": "max_tokens",
            "usage": {"input_tokens": 3, "output_tokens": 4}})
    reply = call(make_model("anthropic"), handler)
    assert reply.text == "hi" and reply.truncated


@pytest.mark.parametrize("status, retryable", [(429, True), (500, True), (401, False)])
def test_errors_say_whether_to_retry(status, retryable):
    with pytest.raises(LLMError) as caught:
        call(make_model(), lambda request: httpx.Response(status, headers={"retry-after": "2"}))
    assert caught.value.retryable is retryable
    assert caught.value.retry_after == 2


def test_cost():
    assert make_model().cost(1_000_000, 500_000) == 2.0


def test_shipped_config_is_valid():
    assert len(load_models()) >= 2
