# 10: Procedures search (RAG)

**What to build:** Procedure documents loaded before the crisis (the blackout scenario, its procedures, and the volunteer task guidance) are indexed for fully offline search. Staff ask questions in natural language and get answers that quote the exact source section. When nothing relevant is found, the answer says so instead of guessing.

**Blocked by:** None (can start immediately)

**Status:** ready-for-agent

- [ ] Ingestion and search run with no network access on a 16 GB laptop
- [ ] Every answer cites its source document and section
- [ ] Questions with no relevant source get an explicit "not in the procedures"
