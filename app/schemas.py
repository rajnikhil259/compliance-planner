"""Request and response shapes for POST /v1/plan."""
from pydantic import BaseModel, ConfigDict, Field


class PlanRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    scenario: str = Field(min_length=10, max_length=5000)
    max_cost_usd: float | None = Field(default=None, gt=0)


class Citation(BaseModel):
    document: str
    page: int | None  # null for Word files, which have no fixed pages
    quote: str


class PlanItem(BaseModel):
    step: str
    why: str
    citations: list[Citation]


class NotAllowed(BaseModel):
    what: str
    alternative: str
    citations: list[Citation]


class OpenQuestion(BaseModel):
    question: str
    why_unclear: str


class ModelUse(BaseModel):
    step: str
    model: str


class ErrorDetail(BaseModel):
    type: str
    message: str


class ErrorBody(BaseModel):
    error: ErrorDetail


class Usage(BaseModel):
    cost_usd: float
    input_tokens: int
    output_tokens: int
    latency_ms: int
    models: list[ModelUse]


class PlanResponse(BaseModel):
    plan: list[PlanItem]
    not_allowed: list[NotAllowed]
    open_questions: list[OpenQuestion]
    usage: Usage
