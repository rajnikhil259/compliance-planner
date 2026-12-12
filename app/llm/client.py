"""One function, complete(), for both supported API styles."""
import time
from dataclasses import dataclass

import httpx

from app.llm.config import ModelConfig


@dataclass
class LLMResponse:
    text: str
    input_tokens: int
    output_tokens: int
    truncated: bool  # the model hit max_tokens
    seconds: float = 0.0  # time the provider took, without our queueing


class LLMError(Exception):
    def __init__(self, message: str, *, retryable: bool,
                 status: int | None = None, retry_after: float | None = None):
        super().__init__(message)
        self.retryable = retryable
        self.status = status
        self.retry_after = retry_after


def build_request(model: ModelConfig, system: str, user: str, max_tokens: int):
    base = model.base_url.rstrip("/")
    if model.api == "openai":
        url = f"{base}/chat/completions"
        headers = {"Authorization": f"Bearer {model.api_key()}"}
        body = {"messages": [{"role": "system", "content": system},
                             {"role": "user", "content": user}]}
    else:  # anthropic: the system prompt is a separate field
        url = f"{base.removesuffix('/v1')}/v1/messages"
        headers = {"x-api-key": model.api_key(), "anthropic-version": "2023-06-01"}
        body = {"system": system, "messages": [{"role": "user", "content": user}]}
    body |= {"model": model.model, "temperature": 0, model.max_tokens_param: max_tokens}
    body |= model.extra_body
    # Setting a value to null in extra_body removes that field.
    return url, headers, {k: v for k, v in body.items() if v is not None}


def parse_response(api: str, data: dict) -> LLMResponse:
    usage = data["usage"]
    if api == "openai":
        choice = data["choices"][0]
        return LLMResponse(choice["message"].get("content") or "",
                           usage["prompt_tokens"], usage["completion_tokens"],
                           choice.get("finish_reason") == "length")
    text = "".join(b["text"] for b in data["content"] if b["type"] == "text")
    return LLMResponse(text, usage["input_tokens"], usage["output_tokens"],
                       data.get("stop_reason") == "max_tokens")


def _seconds(value: str | None) -> float | None:
    try:
        return float(value) if value else None
    except ValueError:
        return None


async def complete(http: httpx.AsyncClient, model: ModelConfig, system: str, user: str,
                   max_tokens: int = 1000) -> LLMResponse:
    url, headers, body = build_request(model, system, user, max_tokens)
    started = time.monotonic()
    try:
        response = await http.post(url, headers=headers, json=body, timeout=model.timeout_s)
    except httpx.TimeoutException as error:
        raise LLMError(f"{model.id} timed out", retryable=True) from error
    except httpx.TransportError as error:
        raise LLMError(f"{model.id} unreachable", retryable=True) from error
    if response.status_code != 200:
        status = response.status_code
        raise LLMError(f"{model.id} returned HTTP {status}: {response.text[:300]}",
                       retryable=status in (408, 409, 429) or status >= 500,
                       status=status,
                       retry_after=_seconds(response.headers.get("retry-after")))
    try:
        reply = parse_response(model.api, response.json())
        reply.seconds = time.monotonic() - started
        return reply
    except (KeyError, IndexError, TypeError, ValueError) as error:
        raise LLMError(f"{model.id} sent an unexpected response", retryable=True) from error
