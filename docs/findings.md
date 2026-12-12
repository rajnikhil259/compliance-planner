# Findings
## Wrong claim with a real quote (first live run)
The planner said an unregistered fintech cannot act as an algo provider. SEBI says
algo providers are not regulated by SEBI; they need exchange empanelment. The quote
existed, so a quote check alone passed it.
Change: added a second model check for support, and a prompt rule about parties.

## Checker too lenient (second live run)
oss-20b as checker passed a broker duty applied to the algo provider, and an
unsupported alternative. Added a rule; measure checker models in the evaluation.