# 13: Sync between aid points

**What to build:** A point exports its event log diff to an encrypted container on a USB stick (passphrase held per point). Another point or HQ imports and merges it. Conflict rule: for each field, the newest write wins, except that safety statuses ("not answering", "unwell") beat "checked" until a newer check clears them (worked example 5). HQ receives everyone's data and can only read it; cross-point requests must be accepted by the receiving point.

**Blocked by:** 02, 07

**Status:** ready-for-agent

- [ ] Export/import works between two separate stores with no network
- [ ] Importing the same diff twice changes nothing
- [ ] Worked example 5 ends in the escalation queue
- [ ] A lost USB stick exposes no readable data
