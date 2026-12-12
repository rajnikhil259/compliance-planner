"""HTTP service. Every error is returned as {"error": {"type": ..., "message": ...}}."""
import logging
from functools import lru_cache

import httpx
from fastapi import Depends, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException

from app.llm.budget import BudgetExceeded
from app.llm.client import LLMError
from app.pipeline.run import PipelineError, Planner
from app.schemas import ErrorBody, PlanRequest, PlanResponse

log = logging.getLogger("api")
app = FastAPI(title="Compliance Planner")
# So that /docs shows our real error format.
ERRORS = {code: {"model": ErrorBody} for code in (402, 422, 429, 500, 502, 503, 504)}


@lru_cache(maxsize=1)
def get_planner() -> Planner:
    """Built on the first request, so /health works even before setup is complete."""
    return Planner()


def error_response(status: int, kind: str, message: str) -> JSONResponse:
    return JSONResponse(status_code=status,
                        content={"error": {"type": kind, "message": message}})


@app.get("/health")
async def health():
    return {"status": "ok"}


@app.post("/v1/plan", response_model=PlanResponse, responses=ERRORS)
async def plan(request: PlanRequest, planner: Planner = Depends(get_planner)):
    return await planner.plan(request.scenario, request.max_cost_usd)


@app.exception_handler(RequestValidationError)
async def invalid_request(_: Request, error: RequestValidationError):
    problems = "; ".join(f"{'.'.join(map(str, e['loc'][1:]))}: {e['msg']}"
                         for e in error.errors())
    return error_response(422, "invalid_request", problems)


@app.exception_handler(HTTPException)
async def http_error(_: Request, error: HTTPException):
    kind = "not_found" if error.status_code == 404 else "invalid_request"
    return error_response(error.status_code, kind, str(error.detail))


@app.exception_handler(BudgetExceeded)
async def over_budget(_: Request, error: BudgetExceeded):
    return error_response(402, "budget_exceeded", str(error))


@app.exception_handler(LLMError)
async def provider_error(_: Request, error: LLMError):
    log.warning("Model call failed: %s", error)  # details stay in the server log
    if error.status == 429:
        return error_response(429, "rate_limited", "The model provider is rate limiting.")
    if isinstance(error.__cause__, httpx.TimeoutException):
        return error_response(504, "upstream_timeout", "The model provider timed out.")
    return error_response(502, "upstream_error", "The model provider request failed.")


@app.exception_handler(PipelineError)
async def pipeline_error(_: Request, error: PipelineError):
    return error_response(502, "upstream_error", str(error))


@app.exception_handler(Exception)
async def unexpected(_: Request, error: Exception):
    log.exception("Unexpected error")
    if isinstance(error, (FileNotFoundError, RuntimeError)):
        return error_response(503, "service_unavailable",
                              "The service is not set up. Check the index and model keys.")
    return error_response(500, "internal_error", "Unexpected server error.")
