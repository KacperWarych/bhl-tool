# 07: Escalation and needs registry

**What to build:** A needs registry of people and addresses, each with a priority score (health, age, floor, living alone). Only the address, name and needs category are shown to volunteers, never diagnoses. A SEN-1 address unchecked for more than 24 h, or a visit result of "no answer" or "person unwell", goes straight to the emergency-services queue. Anything beyond what a volunteer can handle is escalated, never turned into a volunteer task.

**Blocked by:** 02

**Status:** ready-for-agent

- [ ] Priority score is calculated from the registry fields
- [ ] Volunteer-facing views show no diagnoses
- [ ] The 24 h rule and the "no answer"/"unwell" rule create escalations automatically
