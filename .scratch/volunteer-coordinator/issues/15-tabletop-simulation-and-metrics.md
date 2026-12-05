# 15: Tabletop simulation and metrics

**What to build:** A synthetic city (500 volunteers, 5,000 people in need) and a scenario run with the LLM on and with it off, on battery only. The 6 worked examples in spec §7 are acceptance tests. Reported metrics: % of high-priority needs served within their window, volunteer hours over the limits (target 0), time from task opening to acceptance, and % of proposals the human accepted unchanged. A scale report (worked example 6) recommends what to drop or stretch: daily checks for top priority, 48–72 h for lower priorities, ORD-3 and HEAT-4 dropped first.

**Blocked by:** 05, 08, 09

**Status:** ready-for-agent

- [ ] All 6 worked examples pass with one unambiguous result
- [ ] Metrics are reported for both LLM-on and LLM-off runs
- [ ] Zero volunteer hours over the limits in either mode
