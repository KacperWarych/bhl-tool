# 02: Task lifecycle and confirmations

**What to build:** Task instances move through `open → proposed → assigned → in_progress → done | not_done(reason)`. A `not_done` task goes back into the queue, keeping its priority and its time in the queue. The coordinator calculates each volunteer's reliability (done ÷ assigned, closed tasks only). A volunteer refusing a proposal is recorded separately and does not lower their reliability.

**Blocked by:** 01

**Status:** ready-for-agent

- [ ] Only valid state transitions are allowed; each transition is logged as an event
- [ ] A `not_done` task reappears in the queue with its reason and original queue age
- [ ] Reliability updates when a task closes
- [ ] A refusal does not change reliability
