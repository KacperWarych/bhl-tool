# 05: Pairs

**What to build:** Tasks marked as needing a pair (spec §3), plus any outdoor task after dark (INFO-1, HEAT-2, SEN-4), are proposed only to pairs. Pairs stay together for the shift and preferably combine one experienced and one new volunteer. If no eligible partner exists, neither volunteer is eligible. If a pair breaks up mid-round (worked example 4), the remaining volunteer stops the round and returns or joins another pair. The remaining addresses go back into the queue as `not_done(pair_broken)` with their priority kept, and SEN-1 addresses close to 24 h unchecked are escalated.

**Blocked by:** 04

**Status:** ready-for-agent

- [ ] A task that needs a pair is never proposed to one person alone
- [ ] Both partners must pass every eligibility rule
- [ ] The pair-break flow matches worked example 4
- [ ] Night outdoor tasks require a pair, and each partner needs a torch or charged phone
