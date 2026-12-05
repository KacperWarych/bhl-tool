# 01: First end-to-end assignment

**What to build:** Staff at an aid point register a volunteer (required fields: name, contact, home location, skills, physical capacity, availability) and open a task instance from the fixed catalog (spec §3, plus an "other" type that is always assigned by hand). The coordinator runs the rule-based eligibility check (spec §5.1: required skill, vetting level, excluded tasks) and shows a list of eligible candidates. A human accepts one, and the audit log records who proposed, who accepted, and when. All data lives in a local SQLite store per aid point, with an append-only event log. Everything works fully offline.

**Blocked by:** None (can start immediately)

**Status:** ready-for-agent

- [ ] A volunteer can be registered with the 6 required fields; the other fields are optional
- [ ] A task instance can be created from a catalog type (rounds: stairwell + time block; transport: one trip)
- [ ] The excluded tasks in spec §2.3 cannot be created or proposed by any path
- [ ] Volunteers without a required skill or vetting level are not proposed
- [ ] Nothing is assigned until a human accepts; each acceptance writes an audit entry
- [ ] Runs with no network access
