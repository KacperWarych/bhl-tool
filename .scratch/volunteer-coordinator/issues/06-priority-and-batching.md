# 06: Priority and batching

**What to build:** Task instances are filled in this order: severity of the problem served (K > W > S > N, taking the highest when an instance serves several), then the `deadline` field (time-criticality can outrank severity, but severity is never overridden directly), then time in the queue. Assignment runs in hourly batches. Instances due within 1 h are assigned immediately on their own. Each point keeps 1 medic and 1 driver with fuel in reserve, used only for K-level tasks or tasks with a deadline.

**Blocked by:** 02

**Status:** ready-for-agent

- [ ] Queue order is reproducible and explainable
- [ ] A W instance with a close deadline can come before a K instance without one
- [ ] Batching does not waste scarce skills (a nurse is not put on water duty while SEN-2 is open)
- [ ] Reserved volunteers are released only for K-level or deadline tasks
