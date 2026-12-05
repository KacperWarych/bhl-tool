# 11: Coordinator agent with tools

**What to build:** A chat agent for the point's human coordinator. It answers requests like "who can go to Wrzosowa 12 now?" or "what's overdue?" by calling the system's existing functions as tools: eligibility check, candidate proposals and ranking, task status, fuel ledger, escalation queue, and procedures search. The agent can only *propose*; accepting an assignment is always a separate human action. Every tool call is logged.

**Blocked by:** 09, 10

**Status:** ready-for-agent

- [ ] The agent can answer the 6 worked-example scenarios using only tool results
- [ ] The agent cannot create an assignment without human acceptance
- [ ] Tool calls are recorded in the audit log
- [ ] The rest of the system keeps working when the agent is unavailable
