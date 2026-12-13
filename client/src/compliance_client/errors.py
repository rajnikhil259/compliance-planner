class PlannerError(Exception):
    def __init__(self, message: str, status: int | None = None, retry_after: float | None = None):
        super().__init__(message)
        self.status = status
        self.retry_after = retry_after


class InvalidRequestError(PlannerError):
    pass


class BudgetExceededError(PlannerError):
    pass


class RateLimitedError(PlannerError):
    pass


class PlannerTimeoutError(PlannerError):
    pass


class ServerError(PlannerError):
    pass


class PlannerConnectionError(PlannerError):
    pass


BY_TYPE = {
    "invalid_request": InvalidRequestError,
    "budget_exceeded": BudgetExceededError,
    "rate_limited": RateLimitedError,
    "upstream_timeout": PlannerTimeoutError,
}
