# compliance-client

    pip install ./client

```python
from compliance_client import PlannerClient, BudgetExceededError

with PlannerClient("http://localhost:8000") as client:
    try:
        result = client.plan("A broker wants to offer an API to retail clients.",
                             max_cost_usd=0.05)
    except BudgetExceededError as error:
        print(error)
    else:
        for item in result.plan:
            print(item.step, item.citations[0].document, item.citations[0].page)
```

Async: `AsyncPlannerClient` has the same methods, used with `await` and `async with`.

| Exception | When |
|---|---|
| `InvalidRequestError` | Bad input (422) |
| `BudgetExceededError` | A cost cap would be crossed (402) |
| `RateLimitedError` | Provider limit (429) |
| `PlannerTimeoutError` | Provider or client timeout |
| `ServerError` | Any other server failure |
| `PlannerConnectionError` | The service cannot be reached |

All inherit from `PlannerError`.

Retried with backoff: 429, 502, 503 and failed connections. Timeouts are not retried,
because the first request may still be running and spending money.
