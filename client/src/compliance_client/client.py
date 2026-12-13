"""Sync and async clients. Both share the rules for errors and retries below."""
import asyncio
import random
import time

import httpx
from pydantic import ValidationError

from compliance_client.errors import (BY_TYPE, InvalidRequestError, PlannerConnectionError,
                                      PlannerError, PlannerTimeoutError, ServerError)
from compliance_client.models import PlanRequest, PlanResponse

RETRY_STATUS = {429, 502, 503}
MAX_WAIT_S = 30.0
DEFAULT_URL = "http://localhost:8000"


def _body(scenario: str, max_cost_usd: float | None) -> dict:
    try:
        request = PlanRequest(scenario=scenario, max_cost_usd=max_cost_usd)
    except ValidationError as error:
        raise InvalidRequestError(str(error)) from error
    return request.model_dump(exclude_none=True)


def _transport_error(error: httpx.HTTPError) -> PlannerError:
    if isinstance(error, httpx.ConnectError):
        return PlannerConnectionError(f"Cannot reach the service: {error}")
    if isinstance(error, httpx.TimeoutException):
        return PlannerTimeoutError("The service did not answer in time.")
    return PlannerConnectionError(f"Connection failed: {error}")


def _read(response: httpx.Response) -> PlanResponse:
    """Return the typed result, or raise the matching exception."""
    if response.status_code == 200:
        try:
            return PlanResponse.model_validate_json(response.content)
        except ValidationError as error:
            raise ServerError("The service sent an unexpected response.", 200) from error
    try:
        detail = response.json()["error"]
        kind, message = detail["type"], detail["message"]
    except (ValueError, KeyError, TypeError):
        kind, message = "unknown", f"HTTP {response.status_code}"
    try:
        retry_after = float(response.headers["retry-after"])
    except (KeyError, ValueError):
        retry_after = None
    raise BY_TYPE.get(kind, ServerError)(message, response.status_code, retry_after)


def _delay(error: PlannerError, attempt: int, max_retries: int) -> float | None:
    """Seconds to wait before retrying, or None if we should give up."""
    # Only retry when the request never started, or the server says "not now".
    retryable = (error.status in RETRY_STATUS
                 or isinstance(error.__cause__, httpx.ConnectError))
    if not retryable or attempt >= max_retries:
        return None
    delay = error.retry_after or 2 ** attempt + random.random()
    return delay if delay <= MAX_WAIT_S else None


class PlannerClient:
    def __init__(self, base_url: str = DEFAULT_URL, timeout: float = 120.0,
                 max_retries: int = 2, transport: httpx.BaseTransport | None = None):
        self.max_retries = max_retries
        self._http = httpx.Client(base_url=base_url, timeout=timeout, transport=transport)
        self._sleep = time.sleep

    def plan(self, scenario: str, max_cost_usd: float | None = None) -> PlanResponse:
        body = _body(scenario, max_cost_usd)
        attempt = 0
        while True:
            try:
                try:
                    response = self._http.post("/v1/plan", json=body)
                except httpx.HTTPError as error:
                    raise _transport_error(error) from error
                return _read(response)
            except PlannerError as error:
                delay = _delay(error, attempt, self.max_retries)
                if delay is None:
                    raise
                self._sleep(delay)
                attempt += 1

    def close(self) -> None:
        self._http.close()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()


class AsyncPlannerClient:
    def __init__(self, base_url: str = DEFAULT_URL, timeout: float = 120.0,
                 max_retries: int = 2, transport: httpx.AsyncBaseTransport | None = None):
        self.max_retries = max_retries
        self._http = httpx.AsyncClient(base_url=base_url, timeout=timeout, transport=transport)
        self._sleep = asyncio.sleep

    async def plan(self, scenario: str, max_cost_usd: float | None = None) -> PlanResponse:
        body = _body(scenario, max_cost_usd)
        attempt = 0
        while True:
            try:
                try:
                    response = await self._http.post("/v1/plan", json=body)
                except httpx.HTTPError as error:
                    raise _transport_error(error) from error
                return _read(response)
            except PlannerError as error:
                delay = _delay(error, attempt, self.max_retries)
                if delay is None:
                    raise
                await self._sleep(delay)
                attempt += 1

    async def close(self) -> None:
        await self._http.aclose()

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        await self.close()
