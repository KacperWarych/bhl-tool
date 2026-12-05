# 04: Fatigue and safety rules

**What to build:** The coordinator calculates hours worked and hours spent in the cold, and enforces these limits during the eligibility check: ≤4 h in the cold per shift, ≤8 h in the cold per day, ≤10 h per 24 h, and one rest day after 3 consecutive days. After 4 h in the cold, a volunteer must rest ≥1 h at a heating point with a hot meal. After 2 heavy tasks in a row, the next one must be light or a rest. Energy is a 1–5 self-report taken at check-in. The estimate drops after each task (light −0, moderate −1, heavy −2 per 2 h); at energy 1, the volunteer is offered only rest or a seated task. These limits always override what the volunteer reports. Check-out and check-in: if a volunteer is not back 30 minutes after their expected return, an alert goes to the point lead, then to the emergency services.

**Blocked by:** 02

**Status:** ready-for-agent

- [ ] A shift that would break any limit is never proposed
- [ ] Energy ≤2 blocks heavy tasks
- [ ] The rest requirement is enforced before the next outdoor task
- [ ] The overdue alert fires 30 minutes after the expected return and is escalated as described
