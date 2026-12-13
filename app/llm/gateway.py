"""The only way the pipeline calls a model: rate limit, budget, retry, then fall back."""
import asyncio
import logging
import os
import random
import time

from app.llm.budget import RequestBudget
from app.llm.client import LLMError, LLMResponse, complete
from app.llm.config import ModelConfig
from app.llm.limiter import RateLimiter

log = logging.getLogger("gateway")
MAX_ATTEMPTS = int(os.getenv("LLM_MAX_ATTEMPTS", "3"))
MAX_BACKOFF_S = 10.0  # a longer wait than this is not worth it: use another model


def estimate_tokens(system: str, user: str, max_tokens: int) -> int:
    return (len(system) + len(user)) // 4 + max_tokens


class Gateway:
    def __init__(self, models: dict[str, ModelConfig], ask=complete,
                 sleep=asyncio.sleep, fallback: bool = True):
        self.models, self.ask, self.sleep, self.fallback = models, ask, sleep, fallback
        self.max_backoff = MAX_BACKOFF_S  # offline evaluation waits longer
        # One limiter per model, shared by every request the service is handling.
        self.limiters = {m.id: RateLimiter(m.limits.requests_per_minute,
                                           m.limits.tokens_per_minute)
                         for m in models.values()}
        self.output_limiters = {
            m.id: RateLimiter(m.limits.requests_per_minute, m.limits.output_tokens_per_minute)
            for m in models.values() if m.limits.output_tokens_per_minute}

    def chain(self, preferred: str | None) -> list[ModelConfig]:
        """The chosen model first, then every other model from cheapest up."""
        price = lambda m: m.price_per_million_tokens.input + m.price_per_million_tokens.output
        others = sorted((m for m in self.models.values() if m.id != preferred), key=price)
        first = [self.models[preferred]] if preferred in self.models else []
        return (first + others) if self.fallback else (first or others)[:1]

    async def complete(self, http, preferred: str | None, system: str, user: str,
                       max_tokens: int, deadline: float,
                       budget: RequestBudget | None = None) -> tuple[LLMResponse, ModelConfig]:
        last_error = LLMError("No time left for a model call", retryable=True, status=429)
        chain = self.chain(preferred)
        for position, model in enumerate(chain):
            limiter = self.limiters[model.id]
            output_limiter = self.output_limiters.get(model.id)
            cap = model.limits.output_tokens_per_minute
            # A single request may never ask for more output than a minute allows.
            tokens_out = min(max_tokens, int(cap * 0.9)) if cap else max_tokens
            estimate = estimate_tokens(system, user, tokens_out)
            for attempt in range(MAX_ATTEMPTS):
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise last_error
                # Keep time in hand for the models after this one, so we never
                # spend the whole deadline queueing while another model is free.
                left = len(chain) - position
                max_wait = remaining if left == 1 else min(remaining / left, self.max_backoff)
                try:
                    event = await limiter.acquire(estimate, max_wait)
                    out_event = (await output_limiter.acquire(tokens_out, max_wait)
                                 if output_limiter else None)
                except TimeoutError:
                    last_error = LLMError(f"{model.id} is at its rate limit",
                                          retryable=True, status=429)
                    break  # try the next model
                # Worst case: a token is never shorter than one byte of text.
                worst = model.cost(len((system + user).encode()) + 20, tokens_out)
                if budget:
                    budget.reserve(worst)  # raises before any money is spent
                charge = worst  # if we never learn the outcome, assume we paid
                try:
                    reply = await self.ask(http, model, system, user, tokens_out)
                    charge = model.cost(reply.input_tokens, reply.output_tokens)
                except LLMError as error:
                    if error.status is not None:
                        charge = 0.0  # the provider answered with an error: not billed
                    if budget:
                        budget.settle(worst, charge)
                    last_error = error
                    log.warning("%s attempt %d failed: %s", model.id, attempt + 1, error)
                    delay = error.retry_after or 2 ** attempt + random.random()
                    if (not error.retryable or attempt == MAX_ATTEMPTS - 1
                            or delay > min(self.max_backoff, deadline - time.monotonic())):
                        break
                    await self.sleep(delay)
                    continue
                except BaseException:  # cancelled or unexpected: assume we paid
                    if budget:
                        budget.settle(worst, charge)
                    raise
                if budget:
                    budget.settle(worst, charge)
                limiter.settle(event, reply.input_tokens + reply.output_tokens)
                if out_event:
                    output_limiter.settle(out_event, reply.output_tokens)
                return reply, model
        raise last_error
