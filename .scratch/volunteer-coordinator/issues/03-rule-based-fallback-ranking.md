# 03: Rule-based fallback ranking

**What to build:** For each task instance, rank eligible candidates using rules applied in a fixed order: skill fit (preferred profile over minimum, e.g. same-stairwell resident for WAT-1) → energy fit (don't put strong people on light tasks while heavy ones wait) → continuity (same volunteer returns to the same seniors for SEN-1/2) → proximity (same stairwell > street > district) → experience tag match → fairness (spread unpleasant tasks). Show the top 3 candidates, each with a one-line reason, plus the rules that excluded other strong candidates. This ranker is what runs whenever the LLM is off.

**Blocked by:** 01

**Status:** ready-for-agent

- [ ] Same inputs always produce the same ranking
- [ ] Each candidate gets a one-line reason that names the rule that decided it
- [ ] Shows the rules that excluded strong candidates
- [ ] Continuity outranks proximity for SEN-1/SEN-2
