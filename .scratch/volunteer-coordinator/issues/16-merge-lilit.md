# 16: Merge Lilit (Bartek's iOS app + server) into the coordinator

Decided in a grilling session on 2026-12-06. Hackathon deadline: 2026-12-06 12:00.

## Decisions

1. One codebase, one database: everything lives in `coordinator/`; the coordinator's SQLite file
   is the only record. Bartek's FastAPI server (`praca Bartek L/agent/serwer.py`) is deleted.
2. One process, two listeners:
   - staff UI on `127.0.0.1:8765` (unchanged);
   - phone API on `0.0.0.0:8000`, only with `serve --phone-api`. It keeps Lilit's existing Polish
     paths and JSON (`POST /wolontariusze`, `GET /katalog`), so the iOS app needs no change.
     No password (Lilit can't send one); size limits, a simple rate limit, sign-up and catalog only.
3. Skills: the coordinator's English `SKILLS` enum is canonical. A fixed table maps Bartek's Polish
   IDs (`shared/skills_catalog.json`) to it; unmapped IDs go to `experience` as free text.
   `normalizacja.py` and the catalog move into `coordinator/`, renamed to English.
4. Phone sign-ups arrive *incomplete*: actor `lilit-app`, vetting `none`, every skill unverified.
   LLM-suggested skills (method `llm`, `llm_cv`) are suggestions until staff accept them.
   An incomplete volunteer is never proposed for a task.
5. Check-in is staff-only: a check-in page in the staff UI takes the QR text (a scanner types it
   in), staff pick energy 1–5 and confirm. An unknown QR creates an incomplete volunteer from the
   QR data. Staff complete the missing fields (`home_street`, `cold_tolerance_hours`,
   `availability`) there. Lilit fields prefill: `moze_dzwigac`→`can_carry_20kg`,
   `moze_po_schodach`→`can_climb_10_floors`, `dzielnica`→`home_street` (to correct),
   `transport=samochod`→`own_resources.car`, `max_godzin` kept for fatigue.
6. IDs: coordinator IDs (`PA-V0005`) stay primary; the Lilit UUID is stored as an external ID,
   used for QR lookup and to dedupe across points in sync (ticket 13).
7. LLM: Ollama with `qwen3.5:4b` by default, for normalization and ranking; llama.cpp stays as
   an option chosen by environment variable; the rule engine is the fallback.
8. ACP: `python3 -m coordinator acp` over stdio, exposing the `agent.py` tools; accepting a
   candidate goes through `session/request_permission`.
9. Out of scope: carbon-monoxide detection. The needs registry (ticket 07) stands in for the
   vulnerable-people registry.

## Process

- Tell Bartek before touching his folder. Delete only `agent/serwer.py` and
  `agent/requirements.txt`; `ios/`, `benchmark/`, map data and his CI stay. Update his README and
  `CLAUDE.md` to point to the new server.
- Branch `merge-lilit`, small commits, full test suite before each, new tests for the mapping and
  the phone API. Pull request into `main`; the user merges it.

## Order of work

1. Skill mapping + normalizer moved into `coordinator/`.
2. Volunteer completeness status + Lilit UUID column; incomplete volunteers excluded from proposals.
3. Phone API listener (`--phone-api`).
4. Staff check-in page (QR text, energy, completion form).
5. Ollama backend in `local_llm.py`.
6. ACP over stdio.
7. Remove Bartek's server; update docs.

## Added after the session (2026-12-06)

10. Ollama access (Q16): only `coordinator/ollama.py` may use `urllib.request`, and it refuses any
    host other than loopback (`127.0.0.1`, `localhost`, `::1`). The offline test allows that one
    file; `tests/test_ollama_loopback.py` enforces the loopback rule. The guarantee is now
    "nothing ever leaves this laptop" rather than "no network code".
11. Spec (Q17): `spec.md` Q-A4 and the out-of-scope list are amended: staff entry stays the
    baseline; Lilit is optional; check-in stays staff-only.
