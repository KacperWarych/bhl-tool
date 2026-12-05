# 09: LLM ranks candidates

**What to build:** A local quantized LLM (3–8B, offline) reorders the candidates that passed the eligibility check and writes a short reason for each. The eligibility check runs again on the LLM's output, so an ineligible or excluded proposal can never get through. When the LLM is off (battery sessions), the system falls back to the rule-based ranker (ticket 03) without interruption. The audit log records the LLM's ranking, its reasons, and the human's decision. Note: this departs from section H ("the LLM does not match"), per decision Q-S4.

**Blocked by:** 03

**Status:** ready-for-agent

- [ ] The LLM only sees candidates that passed the eligibility check
- [ ] Any LLM output that names an ineligible volunteer is dropped
- [ ] Turning off the LLM switches to the rule-based ranker with no lost tasks
- [ ] The audit log stores the LLM ranking and the human's decision
