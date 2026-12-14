# Compliance Planner

Turns a business scenario into a compliance plan, using only 16 SEBI and NSE documents:
steps with citations, what is not allowed (with an alternative) and open questions.
This is an engineering exercise, not legal advice.

## Quick start

    cp .env.example .env          # Windows: copy .env.example .env
    # put your model keys in .env
    docker compose up --build

The first build reads the documents (with OCR) and takes several minutes.

    curl -X POST http://localhost:8000/v1/plan -H "Content-Type: application/json" \
      -d '{"scenario": "A broker wants retail clients to run their own Python strategies through its API.", "max_cost_usd": 0.05}'

On Windows, use the interactive page at http://localhost:8000/docs instead.

## Models and keys

Edit `config/models.yaml`. No code change is needed.

```yaml
models:
  - id: small-fast                  # your name for it
    api: openai                     # openai | anthropic
    base_url: https://.../v1
    api_key_env: SMALL_FAST_KEY     # put SMALL_FAST_KEY=... in .env
    model: provider-model-name
    price_per_million_tokens: {input: 0.15, output: 0.60}
    limits: {requests_per_minute: 60, tokens_per_minute: 100000}
```

Optional: `limits.output_tokens_per_minute`, `timeout_s`, `max_tokens_param`, `extra_body`.
Every configured model needs its key, because any of them may be used as a fallback.

- `config/selected.yaml` names the model for each step (written by `optimize`). If it
  names a model that no longer exists, the cheapest model is used.
- `config/pipeline.yaml` holds retrieval settings, token limits and the judge model.

## Settings (`.env`)

| Variable | Default | Meaning |
|---|---|---|
| `TOTAL_BUDGET_USD` | 5 | Total for one server process |
| `PER_REQUEST_CAP_USD` | 0.05 | Cap for one request |
| `REQUEST_TIMEOUT_S` | 90 | Deadline for one request |
| `LLM_MAX_ATTEMPTS` | 3 | Attempts per model before fallback |
| `AS_OF_DATE` | today | Answer with the rules in force on this date |

Before each call the **worst case** cost is reserved (one token per input byte plus all of
`max_tokens`). With expensive models, raise `PER_REQUEST_CAP_USD`, or requests will be
refused even though their real cost would fit.

## Optimize, evaluate, test

    docker compose run --rm planner optimize --eval eval/scenarios.jsonl --min-quality 0.8 --budget-usd 5
    docker compose run --rm planner python -m eval.run
    docker compose run --rm planner pytest
    docker compose run --rm planner pytest client/tests

`optimize` writes `config/selected.yaml` and `reports/optimize.csv`. Model replies are
cached in `reports/cache.jsonl`, so a run stopped by a provider limit resumes when repeated.

The client library is in `client/` (`pip install ./client`); see `client/README.md`.

## How it works

1. **Ingest** (at build): page text, OCR for lines stored as images, struck-out text
   removed, clause-sized chunks.
2. **Understand** (model): scenario to search queries.
3. **Retrieve** (code): BM25 over documents in force, using `data/supersession.yaml`.
4. **Plan** (model): answer from those chunks only. Document and page come from our data.
5. **Verify** (code, then model): each quote must be on the page and support the claim.

Every model call goes through one gateway: rate limit, cost reservation, retry, fallback.

## Errors

`{"error": {"type": "...", "message": "..."}}`

| Status | type |
|---|---|
| 422 | `invalid_request` |
| 402 | `budget_exceeded` |
| 429 | `rate_limited` |
| 502 | `upstream_error` |
| 503 | `service_unavailable` |
| 504 | `upstream_timeout` |
| 500 | `internal_error` |

## Results (22 scenarios, Groq models, judge: qwen3.8-27b)

| | Accuracy | Hallucination | Quality | Cost/answer | p50 | p95 |
|---|---|---|---|---|---|---|
| First run | 0.678 | 0.127 | 0.592 | $0.00143 | 4.7 s | 5.8 s |
| After fixes | 0.788 | 0.106 | 0.704 | $0.00135 | 4.2 s | 5.8 s |

- **Accuracy:** expected points the judge finds in the right section, minus forbidden
  statements, divided by the expected points.
- **Hallucination rate:** claims whose quote is not on the page or does not support them,
  divided by all claims.
- **Quality:** accuracy x (1 - hallucination rate).
- **Cost:** tokens x configured prices, judge excluded.
- **Latency:** time inside model calls, without rate-limit queueing.

## Limitations

- **The 0.8 quality bar was not reached.** `selected.yaml` says `met_quality_bar: false`.
- Fixes were tuned on the evaluation set, so scores on new scenarios may be lower.
- The judge is a model and can be wrong.
- Rate limits and budgets are held in memory: run one server process. The total budget
  resets on restart.
- Word documents have no fixed pages, so their citations have `"page": null`.
