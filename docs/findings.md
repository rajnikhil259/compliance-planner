# Findings
## Wrong claim with a real quote (first live run)
The planner said an unregistered fintech cannot act as an algo provider. SEBI says
algo providers are not regulated by SEBI; they need exchange empanelment. The quote
existed, so a quote check alone passed it.
Change: added a second model check for support, and a prompt rule about parties.

## Checker too lenient (second live run)
oss-20b as checker passed a broker duty applied to the algo provider, and an
unsupported alternative. Added a rule; measure checker models in the evaluation.

## Missed exception (broker scenario)
The planner forbade tech-savvy clients from hosting their own strategies. The
12 Nov 2026 circular requires them to. The quote was real and passed the checker:
it stated the general rule without the exception.
Change: retrieve the exception, add a note on the older documents, and tell the
planner to look for exceptions. Added a regression test.
After the change the exception appears, but one plan step still states the
general broker-server rule without it. Partly fixed; track in the evaluation.

## Parallel load bug (found by test)
Requests queued for a full model until their deadline passed, so an idle
fallback got 0 of 35 calls. Fix: each model's queue wait now leaves time for
the models after it.

## Cost caps
Worst-case cost is reserved before each call, so parallel requests cannot
overspend. This can reject a request that would have fitted. The total budget
is held in memory and resets when the server restarts.

## Baseline evaluation (22 scenarios, before tuning)
accuracy 0.678, hallucination 0.127, quality 0.592, $0.00143 per answer,
p50 4.69 s, p95 5.84 s. Judge: qwen-27b.

## Retrieval fix
Replaying saved replies showed the model's general queries pushed out pages that
the scenario text alone found. Reserving places for the scenario's own hits raised
expected pages retrieved from 20/30 to 25/30. These settings were tuned on the
evaluation set, so the new score may be optimistic for unseen scenarios.

## Provider limit we did not model
Groq limits qwen to 1,000 output tokens per minute. Requests asking for more were
rejected with HTTP 429. Added an optional output-token limit per model that also
caps max_tokens. The judge model is now excluded from optimizer candidates.