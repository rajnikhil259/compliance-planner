"""Cost caps. Money is reserved BEFORE a call and settled after it.

reserve() and settle() contain no await, so on the single event loop no other request
can run between the check and the update."""
import os


class BudgetExceeded(Exception):
    pass


class Budget:
    """The total for this server process, shared by all requests."""

    def __init__(self, total: float | None = None, per_request: float | None = None):
        self.total = float(os.getenv("TOTAL_BUDGET_USD", "5")) if total is None else total
        self.per_request = (float(os.getenv("PER_REQUEST_CAP_USD", "0.05"))
                            if per_request is None else per_request)
        self.spent = 0.0
        self.reserved = 0.0

    def request(self, max_cost: float | None = None) -> "RequestBudget":
        cap = self.per_request if max_cost is None else min(max_cost, self.per_request)
        return RequestBudget(self, cap)


class RequestBudget:
    def __init__(self, total: Budget, cap: float):
        self.total, self.cap = total, cap
        self.spent = 0.0
        self.reserved = 0.0

    def reserve(self, amount: float) -> None:
        if self.spent + self.reserved + amount > self.cap:
            raise BudgetExceeded(f"This request's cap of ${self.cap:g} would be exceeded.")
        if self.total.spent + self.total.reserved + amount > self.total.total:
            raise BudgetExceeded("The service's total budget would be exceeded.")
        self.reserved += amount
        self.total.reserved += amount

    def settle(self, reserved: float, actual: float) -> None:
        self.reserved -= reserved
        self.total.reserved -= reserved
        self.spent += actual
        self.total.spent += actual
