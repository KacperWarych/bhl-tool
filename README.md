# Lilit: koordynator wolontariuszy na blackout (BHL 2026)

Offline’owy agent AI koordynujący wolontariuszy w punkcie pomocy w czasie długiego blackoutu.
Lokalny model Qwen 3.5 4B (Ollama, bez internetu) układa i uzasadnia propozycje przydziałów, czyta
umiejętności z zapisów i sam wybiera narzędzia agenta (tool calling); twarde reguły bezpieczeństwa
pilnuje kod, a koordynator zatwierdza każdy przydział. Działa na zwykłym laptopie, bez internetu, z agentem ACP
dla JetBrains AI Chat. Do tego apka Lilit na iPhone’a do zapisu wolontariuszy i karty z kodem QR.

## 1. Najszybciej: wersja w przeglądarce (bez instalacji)

**Online: https://kacperwarych.github.io/bhl-tool/** (GitHub Pages), albo **pobierz i otwórz plik
[`Lilit-dashboard.html`](Lilit-dashboard.html)** (na GitHubie: przycisk
„Download raw file”, potem dwuklik). Otwiera się w każdej przeglądarce na Windowsie, Macu i Linuksie,
bez Pythona, serwera i internetu.

To zdjęcie działającego panelu na fikcyjnych danych: zakładki (pulpit, kolejka, zadania, rejestr potrzeb,
check-in Lilit, agent, procedury, paliwo, wydruki, dziennik) działają, formularze są wyłączone.
To na razie najszybszy sposób, żeby zobaczyć projekt. Pełne działanie jest w aplikacji na komputer (punkt 2).

## 2. Pełna aplikacja na komputer (koordynator punktu)

Wszystko działa w niej naprawdę: przyjmowanie zapisów z Lilit, check-in z kodu QR, propozycje
i zatwierdzanie przydziałów, rejestr potrzeb z eskalacjami, procedury z cytatami, dziennik zdarzeń.
Potrzebny tylko Python 3.9+, bez instalowania pakietów i bez internetu.

**Dwuklik:**
- **Windows:** `Uruchom pulpit (Windows).bat`
- **Mac:** `Uruchom pulpit (Mac).command` (jeśli macOS zablokuje plik: prawy przycisk → Otwórz → Otwórz)

Skrypt sam szuka Pythona. Jeśli go nie ma, mówi, skąd go pobrać (python.org; na Windowsie zaznacz
„Add python.exe to PATH”), i otwiera wersję w przeglądarce. Okno terminala zostaw otwarte, dopóki
korzystasz z panelu.

**Albo z terminala:**

```bash
git clone https://github.com/KacperWarych/bhl-tool.git
cd bhl-tool
python3 start.py
```

Na Windowsie zamiast `python3` wpisz `py`. Bez gita: na GitHubie Code → Download ZIP, rozpakuj i w tym
folderze uruchom `py start.py` (Windows) albo `python3 start.py` (Mac/Linux).

`start.py` tworzy bazę pokazową `data/pokaz.sqlite` z fikcyjnymi danymi (4 wolontariuszy, 5 zadań,
5 osób w rejestrze potrzeb, w tym jedna bez wizyty od ponad 24 h, i jeden zapis z apki Lilit),
uruchamia panel na `http://127.0.0.1:8765/` i otwiera przeglądarkę. Panel słucha tylko na tym komputerze.

- `--zostaw`: nie twórz bazy od nowa; `--telefony`: przyjmuj zapisy z apki Lilit (port 8000 w sieci punktu);
  `--port 9000`: inny port (zajęty port skrypt i tak omija sam).
- Lokalny model jest **domyślnie włączony** (instrukcja niżej). Bez Ollamy panel rusza awaryjnie na regułach
  i wypisuje, co doinstalować. `--bez-modelu` wyłącza AI.
- Agent dla JetBrains AI Chat (ACP po stdio, `~/.jetbrains/acp.json`): sekcja „ACP agent (JetBrains AI Chat)” niżej.
- Odświeżenie wersji w przeglądarce po zmianach w panelu: `python3 scripts/zbuduj_podglad.py`.

### Lokalny model (Ollama + Qwen 3.5 4B): serce projektu

Model nie jest w repozytorium: waży około 3,4 GB, a Ollama to osobny program. Pobiera się je raz,
z internetem, a potem działają bez sieci. Wystarczy laptop z 8 GB RAM, karta graficzna nie jest potrzebna.

1. Zainstaluj Ollamę: https://ollama.com/download
   - **Windows:** instalator `OllamaSetup.exe`, Ollama startuje sama w tle (ikona przy zegarze).
   - **Mac:** aplikacja Ollama, przeciągnij do Aplikacji i uruchom.
   - **Linux:** `curl -fsSL https://ollama.com/install.sh | sh`
2. Pobierz model (raz, około 3,4 GB):

   ```bash
   ollama pull qwen3.5:4b
   ```

3. Uruchom panel (model włącza się sam):

   ```bash
   python3 start.py
   ```

   (Windows: `py start.py`, albo dwuklik na `Uruchom pulpit (Windows).bat`.) Skrypt sprawdza, czy Ollama odpowiada na tym komputerze
   (`127.0.0.1:11434`) i czy model jest pobrany. Jeśli czegoś brakuje, mówi, co wpisać, i uruchamia panel
   na samych regułach. Na pulpicie, w karcie „Model status”, widać **AI ON** albo czerwone **AI OFF · FALLBACK**.

Co robi model: układa kolejność kandydatów, którzy przeszli twarde reguły, i uzasadnia wybór; przy zapisach
z Lilit rozpoznaje umiejętności, których nie zna słownik; w agencie ACP (JetBrains AI Chat) sam wybiera
narzędzia i odpowiada z podaniem źródeł (ticket 17). Bezpieczeństwa (kwalifikacje, zmęczenie, para
po zmroku) zawsze pilnuje kod, a przydział zatwierdza człowiek. Gdy model nie odpowie, przejmują reguły.
Inny model (np. Bielik): `BHL_OLLAMA_MODEL=SpeakLeash/bielik-11b-v3.1-instruct:Q4_K_M` (potrzebne 16 GB RAM).

## 3. Apka Lilit na iPhone’a (dla wolontariuszy)

Zapis przed kryzysem, karta z kodem QR do check-inu w punkcie i mapa offline (punkty pomocy, 7501 schronień
PSP, szpitale). Kod i instrukcja: [`praca Bartek L/ios/README.md`](praca%20Bartek%20L/ios/README.md).
Kompiluje się automatycznie w GitHub Actions na macOS. Do zbudowania na telefonie potrzebny jest Mac z Xcode;
do obejrzenia projektu apka nie jest potrzebna.

## Zbiory danych

Wszystko działa na danych zapisanych lokalnie w repozytorium. Nic nie jest pobierane w trakcie działania.

| Dane | Skąd | Licencja | Gdzie |
|---|---|---|---|
| Katalog 35 zadań dla wolontariuszy i rejestr problemów (K/W/S/N) | *Scenariusz długotrwałego blackoutu w Polsce*, sekcje G, H, I (opis w `spec.md`) | materiał zadania | `coordinator/catalog.py`, `spec.md` |
| Punkty schronienia (7501) | Komenda Główna PSP, „Punkty schronienia w Polsce”, dane.gov.pl/pl/dataset/28058, pobrane 5.12.2026 | CC BY 4.0 | `praca Bartek L/shared/mapa/schrony_warszawa.json` |
| Szpitale w Warszawie (45) | OpenStreetMap (amenity=hospital), © współtwórcy OpenStreetMap, pobrane 5.12.2026 | ODbL 1.0 | `praca Bartek L/shared/mapa/szpitale_warszawa.json` |
| Słownik umiejętności (26 pozycji, synonimy PL/EN/UA) | opracowanie własne zespołu | jak repozytorium | `praca Bartek L/shared/skills_catalog.json`, `coordinator/skills_catalog_pl.json` |
| Procedury punktu (z cytowaniem fragmentów) | ćwiczeniowe, napisane na podstawie scenariusza | jak repozytorium | `fixtures/procedures/` |
| Wolontariusze, zadania, osoby potrzebujące pomocy | **fikcyjne**, do pokazu i testów | jak repozytorium | `fixtures/demo_point.json`, `start.py` |
| Benchmark modeli (25 fraz, 3 CV, 6 scenariuszy przydziału) | opracowanie własne, wyniki z 5.12.2026 | jak repozytorium | `praca Bartek L/benchmark/` |
| Model językowy qwen3.5:4b | Ollama (Alibaba Qwen) | Apache 2.0 | pobierany raz: `ollama pull qwen3.5:4b` |

Żadne prawdziwe dane osobowe nie są w repozytorium. Rejestr osób potrzebujących pomocy istnieje
tylko w bazie SQLite na laptopie koordynatora (`data/`, poza gitem).

## Coordinator: technical details

Offline volunteer coordinator for one blackout aid point (see `spec.md`).
The coordinator **proposes** volunteers for a task; a named staff member
**accepts**. Every proposal and acceptance is written to an append-only
event log in the point's own SQLite file.

Implemented so far (tickets in `.scratch/volunteer-coordinator/issues/`):
- 01: first end-to-end assignment
- 02: task lifecycle and confirmations
- 03: rule-based fallback ranking
- 04: fatigue, warm rests, energy and overdue volunteer alerts
- 05: shift pairs, night lighting and interrupted rounds
- 06: explained task priority, hourly proposal batches and specialist reserves
- 07: needs registry, minimal volunteer sheets and automatic emergency relay cases
- 08: fuel holdings, priority-aware driver reservations, settlement and local HQ requests
- 09: optional local LLM ranking, safety rechecks and audited human decisions
- 10: offline procedure ingestion, exact cited excerpts and audited searches
- 11: offline coordinator chat with allowlisted, audited tools and separate human acceptance
- 12: editable Polish voice intake drafts and approved announcement WAV generation with optional local runtimes
- 13: encrypted offline runner diffs, field merges, shared safety visits and read-only HQ
- 14: black-and-white printable rosters, route sheets and pending checks; paper re-entry with flagged limit breaches
- 15: tabletop simulation (synthetic city, model off and on a battery budget), metrics, worked examples 1–6 as tests, scale report and staff-adopted check intervals
- 16: Lilit phone sign-ups and QR check-in, Ollama as the default local model, ACP agent for JetBrains AI Chat


## Requirements

- Python 3.9 or newer, standard library only. You don't need to install packages, have network access or create a cloud account.
- SQLite with JSON functions (bundled with Python's `sqlite3` on macOS and
  current Linux distributions).

The rule engine runs by default. Local LLM ranking is optional (ticket 09);
no model or voice runtime is bundled. Missing or failed inference returns to
the rule ranker automatically. The application never downloads a model.

## Start the app

```sh
# 1. Create this point's database (one SQLite file per aid point)
python3 -m coordinator --db data/point-a.sqlite init --point-id PA --point-name "Aid point A"

# 2. Optional: load synthetic demo volunteers and tasks
python3 -m coordinator --db data/point-a.sqlite seed-demo

# 3. Web UI for staff, bound to this laptop only
python3 -m coordinator --db data/point-a.sqlite serve        # http://127.0.0.1:8765/
```

Instead of `--db` you can set `BHL_DB=data/point-a.sqlite`. The default is
`data/point.sqlite`.

The same flow from the command line:

```sh
DB="--db data/point-a.sqlite"
python3 -m coordinator $DB catalog
python3 -m coordinator $DB register-volunteer --as ewa --name "Jan" --contact 600-000-010 \
  --home-street Wrzosowa --skills kitchen --can-carry-20kg yes --can-climb-10-floors no \
  --cold-tolerance-hours 2 --availability 08:00-16:00
python3 -m coordinator $DB create-task FOOD-3 --as ewa --start 2026-12-06T10:00 --end 2026-12-06T13:00
python3 -m coordinator $DB propose PA-T0006 --as ewa        # records candidates, assigns nobody
python3 -m coordinator $DB accept PA-T0006 PA-V0005 --as ewa   # a human accepts one candidate
python3 -m coordinator $DB start PA-T0006 --as ewa          # check-out: assigned -> in_progress
python3 -m coordinator $DB done PA-T0006 --as ewa           # or: not-done PA-T0006 --reason "no answer" --as ewa
python3 -m coordinator $DB refuse PA-T0002 PA-V0001 --as ewa --reason "night shift"  # volunteer declines
python3 -m coordinator $DB queue                            # waiting tasks in priority order, with not-done reasons
python3 -m coordinator $DB volunteers                       # includes reliability
python3 -m coordinator $DB audit
```

In the web UI, the task page has the same actions: accept or record a
refusal for each candidate, start, and confirm done or not done (a reason
is required). `/queue` lists the waiting tasks.

`sh scripts/demo.sh` runs a scripted end-to-end demo on a fresh
`data/demo.sqlite`, including refused cases.

## Run the tests

```sh
python3 -m unittest discover -s tests -t .
```

`tests/test_offline.py` runs the CLI flow in a subprocess where every socket,
DNS lookup and connection raises an error, which shows the app needs no network.

## What ticket 01 enforces

- **Registration:** name, contact, home location (street, optional building
  and stairwell), skills (an explicit "none" is allowed), self-declared
  physical capacity and daily availability windows are required. Vetting,
  languages, experience, own resources and constraints are optional.
- **Task instances** come only from the fixed catalog (spec §3) plus `OTHER`.
  - Rounds: street + building + stairwell + time block.
  - Transport: one trip, with origin, destination and departure. The duration defaults per type.
  - Point tasks: a site + time block.
  - `OTHER` is never proposed automatically. It is assigned by hand.
- **Hard exclusions (spec §2.3)** are never catalog types. The `task_types`
  table and a foreign key make sure of this. Every free-text field is screened
  in English and Polish when a task is created, and again at proposal,
  acceptance and hand assignment. Excluded work is refused (CLI exit code 3,
  HTTP 422).
- **Eligibility** (spec §5.1 subset):
  - Required skill, where medical, care, patient-handling, radio and teacher skills count only once verified (Q-V2).
  - Vetting level, e.g. LOG-3 needs `background_checked` (worked example 3).
  - Own car for driver tasks.
  - Self-declared capacity for heavy tasks.
  - Availability window.
  - Conflict: a volunteer already assigned to an overlapping task is not
    proposed, and cannot be double-booked by hand either.
  - Excluded volunteers are listed together with the rules that excluded them.
- **Human approval:** proposing changes the task status to `proposed` and doesn't assign anyone. `accept`:
  - requires a named staff member;
  - only accepts a candidate from the latest proposal;
  - re-checks eligibility;
  - succeeds once: if two staff members accept the same task at the same
    moment, the second is refused and nothing extra is logged.

  The `events` and `assignments` tables reject UPDATE and DELETE through
  triggers.

## What ticket 02 enforces

- **Lifecycle** (spec §6): `open → proposed → assigned → in_progress → done | not_done(reason) → open (requeued)`.
  Only these other transitions are allowed:
  - `proposed → open`: a re-check found no candidates.
  - `open → assigned`: an OTHER task assigned by hand.
  - `assigned → open`: the volunteer refused after acceptance.

  `done` is final. The edges are listed once, in `coordinator/db.py`
  (`TASK_TRANSITIONS`). A SQLite trigger enforces them on every write, so
  even a manual SQL edit can't skip a state. Every transition is a
  conditional update and writes one event in the same transaction. The
  events are `task.proposed`, `task.assigned`, `task.started`, `task.done`,
  `task.not_done`, `task.requeued` and `task.refused`, all with the staff
  member's name.
- **Confirmations:** a task closes only from `in_progress`. `not_done`
  requires a reason. The outcome goes into the append-only `task_outcomes`
  table, with at most one outcome per assignment.
- **Requeue:** a `not_done` task is the same instance back in the
  queue. Its type, place, time block and `created_at` don't change, so it
  keeps its priority and its original queue age. `queue` shows the
  instance with its last not-done reason and how many times it came back.
  Ticket 06 orders the queue by deadline urgency, catalog severity, deadline
  and original age, with an explanation for every row.
- **Reliability** (spec §4.3) = done ÷ closed assignments. It is derived,
  never typed in, and recomputed when a task closes (the closing event
  records the new value). Tasks still assigned or in progress are not
  counted. It shows as `-` until the first close.
- **Refusals** (Q-F5) go into the separate append-only `refusals` table and
  never count as `not_done`, so reliability doesn't change. A refusal can
  come from a proposed candidate, or from the assigned volunteer before
  starting, in which case the task returns to `open`. A volunteer who
  refused a task is not proposed for it again.
- Point files created before ticket 02 are upgraded in place on first open:
  the new tables and triggers are added and existing rows are kept.

## What ticket 03 enforces

- **Ordered rule list, no weights** (spec §5.3, Q-M3), in `coordinator/ranking.py`.
  Eligible candidates are sorted by these rules, in this fixed order. A later
  rule only counts when every earlier one ties:
  1. **Skill fit:** the preferred profile beats the minimum, e.g. a
     same-stairwell resident for WAT-1, fit for FOOD-2, fuel declared for
     MED-2/LOG-1, a verified paramedic or nurse for MED-5, OSP for SEN-3.
  2. **Energy fit:** strong volunteers (self-declared: carries 20 kg and climbs
     10 floors) are the fallback when no energy check-in exists. With a check-in,
     estimated energy ranks volunteers for heavy work; lower energy is preferred
     for seated/light work. Energy limits always filter candidates first.
  3. **Continuity** (SEN-1 and SEN-2 only, Q-M6): the number of `done`
     SEN-1/2 visits to the same street, building and stairwell.
  4. **Proximity:** same stairwell > same building > same street > elsewhere
     (districts are not recorded).
  5. **Experience:** experience tags that mention the task id or category,
     e.g. "SEN-1 rounds" or "water 2025".
  6. **Fairness** (heavy tasks and ORD-2 only): fewer unpleasant assignments
     that start in the 24 h before this task. Assignments refused after
     acceptance don't count.

  A full tie goes to the lower volunteer id. The ranker reads no clock and no
  model, so the same point file always gives the same ranking.
- **Output** (spec §5.5): `check`, `propose` and the task page show the top 3,
  each with a one-line reason that names the deciding rule (e.g.
  `continuity decided over PA-V0002: has visited these seniors before (1 done visit)`).
  They also list the other eligible volunteers, so staff can pick another or
  leave the task unassigned. **Strong candidates excluded** lists the
  excluded volunteers who would have reached the top 3 and have at least one
  rule in their favour, together with the rules that excluded them.
- **Auditability:** the full ranking is stored with the proposal
  (`proposals.ranking`) and in the `task.proposed` event. The candidate list
  is in ranked order. Ranking assigns nobody: a named staff member still
  accepts one candidate.
- Point files from ticket 02 (schema v2) gain the `proposals.ranking` column
  on first open.

## What ticket 04 enforces

- Hard limits at proposal, acceptance, manual assignment and check-out: 4 h cold
  between qualifying warm rests (or a lower personal tolerance), 8 h cold per
  local calendar day, 10 h worked in any rolling 24 h, and a rest day after
  three consecutive working days. Future accepted work counts toward caps.
- After 4 h cold, the next outdoor task requires a recorded rest of at least
  1 h at a heating point with a hot meal. An unrecorded gap or a new energy
  report cannot clear this requirement. After two heavy tasks, the next task
  must be light or follow a qualifying rest.
- Staff record energy 1–5 at shift check-in. Estimated energy drops by 0/1/2
  for light/moderate/heavy work per started 2 h block, down to 1. Energy ≤2
  blocks heavy work; energy 1 permits only seated tasks or rest. Each check-in
  resets the estimate, while hours and mandatory rest rules remain enforced.
  Existing volunteers without a check-in keep the capacity ranking fallback;
  their energy is displayed as unknown. Record their self-report at shift start.
- Actual check-out and confirmed return determine worked hours. Unfinished work
  reserves time through the later of expected return and now; pending accepted
  tasks reserve their planned time. Refused assignments count as no work;
  unsuccessful started attempts still count. Check-out validates its actual
  time window, including any staff-supplied expected return.
- Catalog classification is conservative: rounds/trips count as cold; point
  tasks are indoors except WAT-2, MED-4, INFO-3, ORD-1 and OTHER. The seated
  types are INFO-2, HEAT-1, LOG-4, INFO-4, INFO-5 and LOG-2.
- Check-ins, rests, check-outs and alerts are append-only and audited. Opening
  an older point file adds the safety tables without deleting existing data.

The Volunteers page has energy check-in, completed-rest forms and derived
hours. The task page has expected return at check-out. Confirming done or
not done records the volunteer's return and clears active alerts.

```sh
python3 -m coordinator --db data/point-a.sqlite check-in PA-V0001 --energy 4 --as ewa
python3 -m coordinator --db data/point-a.sqlite fatigue PA-V0001
# Record only after this rest has actually happened:
python3 -m coordinator --db data/point-a.sqlite rest PA-V0001 --as ewa \
  --start 2026-12-06T12:00 --end 2026-12-06T13:00 --site "Heating point A" --hot-meal yes
python3 -m coordinator --db data/point-a.sqlite start PA-T0001 --as ewa --expected-return 2026-12-06T15:00
python3 -m coordinator --db data/point-a.sqlite alerts
python3 -m unittest tests.test_fatigue tests.test_offline
```

While `serve` is running, the local watcher checks overdue returns about every
second, including when no browser is open. It records the point-lead alert at
expected return +30 min. If the volunteer is still out, the local escalation
queue adds an emergency-services alert at +60 min (a local default: 30 min
between the two levels). Every web request also checks overdue returns, and
active alerts appear on every page. Reload a page to see newly raised alerts.
`alerts` performs the same check in CLI-only operation; run it regularly when
not serving the web app. Each level is raised once; after a restart, missed
deadlines are caught up in order.

**Alerts are local relay instructions, not delivered messages.** Staff must
contact the point lead, then emergency services by radio or phone. There is
no external messaging integration. A powered-off laptop cannot raise alerts;
use the point's human check-out roster while it is off.

## What ticket 05 enforces

- Catalog pair tasks and outdoor tasks after dark are proposed as **two named
  volunteers**. The existing candidate ID identifies the first member; the
  proposal's `ranking.partners` records the other. The CLI and web UI show both
  before approval. Accepting either option assigns both atomically. No eligible
  partner means no proposal. Every partner passes the full skill, verification,
  vetting, capacity, availability, conflict, fatigue and lighting checks again
  at acceptance and actual check-out.
- A new pair prefers one person with experience tags and one without; ties use
  volunteer ID. A human accepts the pair. Membership persists for a four-hour
  shift starting at the first task's planned start (through that task's end if
  longer). Within that interval, both take subsequent tasks together, including
  otherwise solo tasks. If either is ineligible, both wait. This membership
  window never overrides individual fatigue limits or a qualifying-rest rule.
- **Local night policy:** outdoor work outside 09:00–15:00 local laptop time,
  or crossing that window, requires a pair and a torch or charged phone for
  **each** member. This deliberately treats winter dawn and dusk as night without a sunset
  service or location lookup. The laptop must use the point’s correct local
  time.
  Record current light resources on the Volunteers page or with `light` below;
  absence of a record means no light. Both partners' resources are rechecked
  before leaving.
- Both members have immutable assignment, check-out and outcome records; both
  accrue hours, energy use, reliability and overdue alerts. Either can refuse
  before departure, releasing both without a reliability penalty.
- Add individual round addresses before assignment and confirm them as visited
  from the task page. Address priority is a staff-entered integer (higher first),
  retained on requeue. This is a route list for ticket 05, not ticket 07's needs
  registry or calculated priority model.
- **Pair breaks:** staff identify the partner who has already returned. The
  round stops, the pair dissolves and all unfinished addresses become
  `not_done(pair_broken)`. Completed addresses stay done. The same task returns
  to the queue with its original place, time, type and queue age; remaining
  addresses retain their priorities. Later accepted tasks for that pair return
  to the queue too. Both closed attempts count as not done.
- The remaining volunteer receives a **stop and return to point** instruction
  and cannot be reassigned until staff confirm return. Their hours and overdue
  watcher continue until that actual return, including across restart. They can
  then join another pair through a fresh human-approved proposal.
- Remaining SEN-1 addresses last checked **23 h or more ago** (local definition
  of “close to 24 h”), or with unknown history, enter the local emergency relay
  queue immediately. A round with no recorded addresses is escalated as an
  unknown route. `/queue` and `escalations` show these instructions; staff relay
  by radio or phone. No message is sent. Broader escalation and resolution are
  ticket 07.
- Schema v4 point files upgrade to v5 on opening, preserving existing records.
  Pair membership/end facts, assignment groups, address facts/outcomes,
  escalations and returns are append-only and changes carry named-staff events.

```sh
python3 -m coordinator --db data/point-a.sqlite light PA-V0001 --as ewa --torch yes --charged-phone no
python3 -m coordinator --db data/point-a.sqlite add-address PA-T0001 --as ewa \
  --address "Synthetic flat 1" --priority 8 --last-checked 2026-12-05T10:00
# Propose and accept as above: the displayed pair is assigned together.
python3 -m coordinator --db data/point-a.sqlite address-done PA-T0001 --address-id 1 --as ewa
python3 -m coordinator --db data/point-a.sqlite break-pair PA-T0001 --returned PA-V0001 --as ewa
python3 -m coordinator --db data/point-a.sqlite escalations
# Only after the remaining volunteer has actually arrived at the point:
python3 -m coordinator --db data/point-a.sqlite confirm-return PA-V0002 --as ewa
python3 -m unittest tests.test_pairs tests.test_offline
```

## What ticket 06 enforces

- Severity comes from the highest catalog problem prefix: K > W > S > N.
  For example, ORD-3 serves N8 and K15, so it is K. Staff cannot enter a
  severity override. OTHER has no catalog problems and is treated as N;
  it still needs manual assignment.
- `deadline` is an optional date and time in the point's local laptop time,
  entered on the task form or with `create-task --deadline`. A deadline
  within 1 h, including exactly 1 h or already overdue, moves the instance
  ahead of ordinary work. These urgent tasks sort by earliest deadline,
  severity, original queue age and ID. Ordinary work sorts by severity,
  earliest deadline (none last), original queue age and ID. Thus an urgent
  W task can precede a K task without changing either severity. Deadlines
  and original queue age survive not-done requeue. A deadline is a staff
  priority input; it does not bypass safety or guarantee completion on time.
- `serve` checks the scheduler approximately every second alongside overdue
  alerts. At startup it catches up the current local hour, then plans once
  per hour, persisting its last hour across restarts. It does not replay
  missed historical hours. Queue order drives batch planning. Newly created
  tasks due within 1 h receive an immediate individual proposal, even between
  batches; the watcher also detects deadlines entering that window and retries
  unmet urgent work when recorded facts change. A powered-off laptop cannot
  schedule. In CLI-only operation, run `batch` regularly; the Queue page also
  has a **Run due proposal batch** button.
- Batches **propose only**. Each records a recommended volunteer or pair,
  the priority explanation, batch hour, mode and exclusions in the proposal
  and immutable audit events. The task page displays the recommendation and
  all eligible alternatives. A named human must accept; staff may also leave
  work unassigned or request a new individual proposal.
- Planning holds prevent recommending the same person for overlapping work.
  Pair holds cover the four-hour shift. Holds belong to the latest proposal,
  expire at the next local hour and are rebuilt in queue order. A more urgent
  deadline may preempt a lower-priority unaccepted hold. Accepting any option
  rechecks current holds, eligibility, pairs and safety; stale proposals can
  fail and require a new proposal. No hold creates an assignment or work hours.
- General work preserves verified specialists for overlapping waiting tasks
  that require their skills: a nurse is kept for SEN-2 while general volunteers
  do water duty. This is a conservative deterministic planning rule; if
  specialist work cannot yet form a safe pair, the specialist waits.
- For each time block, the point retains one available verified nurse or
  paramedic, and one available driver with a car and positive declared fuel.
  Lowest volunteer ID chooses each reserve reproducibly. Busy volunteers,
  pending returns and batch holds do not count as free reserves. One person
  may cover both qualifications. These reserves can only be used for K work
  or work with an explicit deadline. They remain protected for W/S/N work
  without a deadline, including OTHER manual assignment. Normal eligibility
  and fatigue rules still apply. The reserve uses declared local fuel; route
  fuel accounting and the shared fuel ledger are ticket 08.
- Existing schema v5 databases gain a nullable deadline column on opening,
  preserving existing tasks and audit records.

```sh
python3 -m coordinator --db data/point-a.sqlite create-task FOOD-4 --as ewa \
  --start 2026-12-06T10:00 --end 2026-12-06T11:00 --deadline 2026-12-06T10:30
python3 -m coordinator --db data/point-a.sqlite batch
python3 -m coordinator --db data/point-a.sqlite queue
# Review the task page, then use accept as above with the human staff name.
python3 -m unittest tests.test_priority tests.test_offline
python3 -m unittest discover -s tests -t .
```

The tests exercise the real WSGI application in process, without binding a
socket, and run CLI scheduling with sockets and DNS disabled. This verifies
request behavior and offline operation independently of server-listening
permissions in the execution environment.

Not yet implemented (later tickets): fuel ledger (08), sync between points (13).

## What ticket 07 enforces

The **Needs registry** page (`/needs`) records a person's name, address, broad
needs category, age, floor, living-alone flag, and a health vulnerability level
(`none`, `vulnerable`, `dependent`). There is no diagnosis field. These levels
are entered by staff; the app makes no medical assessment.

The local logistical priority score is health level ×4 (0/4/8), age 65–79 +1
or 80+ +2, floor +1 per floor capped at 10, and living alone +3. Higher scores
come first, with ID breaking ties. Staff see each contribution. This is a
local ordering policy, not clinical triage. The registry person can be linked
to a matching SEN-1/2 round from the registry page; the route inherits the
calculated priority. Confirming a linked address or completing its round
records a checked visit and refreshes the person's check history.

Volunteer output is an explicit projection of **address, name and needs
category only**: `/volunteer-needs`, `/tasks/TASK-ID/route`, and the
`volunteer-needs` CLI command. Print these standalone sheets for volunteers;
the normal app screens, database and audit log are staff-only. The app is a
local staff workstation without separate user accounts or authentication.
Do not give volunteers workstation or database access.

SEN-1 checks become emergency relay instructions when the last confirmed check
is **more than** 24 hours ago (exactly 24 hours is not overdue). Unknown registry
history is escalated immediately as a conservative local policy. Existing
round-address lists with known check times also receive the 24-hour check;
unknown legacy route history retains ticket 05's pair-break handling.
`no_answer`, `person_unwell`, and `beyond_competence` visit results escalate
immediately for either check type. Task-level not-done reasons also recognize
English and Polish equivalents such as “no answer”, “person unwell”,
“brak odpowiedzi” and “źle się czuje”. Address visit forms use explicit results
so staff need not rely on free-text recognition.

Escalated work stays in the emergency relay queue (`/queue`, `escalations`),
with the address and named audit actor. Linked rounds cannot be proposed,
accepted or started while an emergency case remains unresolved. A requeued
unsafe task retains its original age and reason but cannot be reassigned.
An unsafe address result cannot silently become done by completing the round.
A newer checked visit does not silently clear an emergency case: a named staff
member must record confirmation that services handled it. That confirmation
never assigns volunteers; a fresh human-approved proposal is still required.
Each visit, escalation and services confirmation is immutable and audited.

The serving loop checks needs every second and every web request checks too.
`escalations` checks in CLI-only operation; run it regularly. Restart catches
missed deadlines and repeated checks do not duplicate the same deadline case.
These are **local relay instructions, not messages sent to emergency services**.
Staff must contact services by radio or phone. No cloud or model is involved.
Schema v6 files upgrade to v7 on opening, preserving existing records.

```sh
# Synthetic example; use the actual last confirmed check time in operation.
python3 -m coordinator --db data/point-a.sqlite register-need --as ewa \
  --name "Synthetic Person A" --address "Synthetic Street 12, flat 3" \
  --category welfare_check --health vulnerable --age 82 --floor 8 \
  --living-alone yes --last-checked 2026-12-01T10:00
python3 -m coordinator --db data/point-a.sqlite needs
python3 -m coordinator --db data/point-a.sqlite volunteer-needs
python3 -m coordinator --db data/point-a.sqlite visit PA-N0001 --as ewa --result no_answer
python3 -m coordinator --db data/point-a.sqlite escalations
# Only after services confirm handling; use the ID shown in the relay queue:
python3 -m coordinator --db data/point-a.sqlite resolve-escalation 1 --as ewa \
  --confirmation "Synthetic exercise: services confirmed safe follow-up"
python3 -m unittest tests.test_needs tests.test_offline
python3 -m unittest discover -s tests -t .
```


## What ticket 08 enforces

- `/fuel` and `fuel` show measured fuel held by each volunteer, the separate
  shared pool, active reservations and HQ request history. Registration fuel
  initializes a holder once; check-in fuel is a **current measurement**, never
  an additional credit. Do not include volunteer-held fuel again in the shared
  measurement. Personal fuel stays with its holder; staff must record any
  physical transfer as changed measurements for both holders.
- All car tasks (MED-2, LOG-1, FOOD-5) require a positive **full trip** fuel
  estimate, including the return leg where applicable. The local default reserve
  is **2 litres per trip**, adjustable to another positive staff estimate.
  Quantities use integer millilitres; invalid, negative and nonfinite values
  are refused. No map service or fuel-consumption inference is used.
- Waiting tasks use ticket 06's explained priority order. Higher-priority demand
  protects fuel even before acceptance; for planning, choose the eligible driver
  requiring least shared fuel, breaking ties by volunteer ID. These intentions
  reserve nothing in the ledger. Human acceptance rechecks the balances under
  SQLite's write lock, then reserves personal fuel first and shared fuel for the
  difference. Accepted reservations persist across restart and cover future
  trips too. Newly arriving work cannot revoke an already accepted reservation.
- Checkout requires a full reservation and all existing safety checks. A pair
  travels in one car and reserves fuel once for that trip, under its approved
  lead driver. Refusal before departure releases all fuel without consumption.
- Closing done **or not done** settles the trip. Staff may enter actual litres
  consumed, including zero; empty uses the recorded route estimate. Consumption
  must fit within the reservation. Personal fuel is consumed first, then shared
  fuel; the unused amount, including the reserve, becomes available again.
  A not-done retry must be funded anew. Below-reservation holdings measurements
  are rejected until staff settle the trip. A pair break conservatively settles
  the route estimate through the same close path.
- An unfunded proposal stays unassigned and creates an append-only **local HQ
  fuel request** with its shortage. Identical task-attempt/shortage snapshots are
  deduplicated. `/fuel` lists historical requests, not delivery confirmations;
  staff relay them to HQ by radio or phone. No adapter claims to send messages,
  obtain fuel, or connect to a real service.
- Schema v7 files upgrade in place. Valid legacy registration fuel is imported
  once and audited. Old trips with no route estimate stay ineligible until staff
  enter one. Previously accepted legacy trips without reservations cannot check
  out: record refusal, enter the estimate, propose again and obtain approval.
  Holdings entries, reservations, settlements and requests reject updates/deletes.

```sh
python3 -m coordinator --db data/point-a.sqlite record-fuel --as ewa --litres 20
python3 -m coordinator --db data/point-a.sqlite check-in PA-V0002 --as ewa --energy 4 --fuel-litres 10
python3 -m coordinator --db data/point-a.sqlite route-fuel PA-T0004 --as ewa --route-litres 3 --reserve-litres 2
python3 -m coordinator --db data/point-a.sqlite fuel
# New trips accept --route-fuel-litres and --reserve-fuel-litres on create-task.
# Once accepted and started, done / not-done accept --fuel-used-litres.
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest tests.test_fuel tests.test_offline
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -t .
```

**Worked example 2, reproducible assumptions:** two rested, available drivers
with cars; 20 litres in the shared pool, no personal fuel; daytime MED-2 needs
12 litres plus 2 reserve, LOG-1 needs 8 plus 2 reserve, neither has a deadline.
MED-2 is K-level and precedes LOG-1 (W-level). Even if LOG-1 is proposed first,
only MED-2 can be approved: it reserves 14 litres, leaving 6; LOG-1 stays open
with a 4-litre HQ request. Proposals assign nobody. The automated test
`tests.test_fuel.FuelTest.test_worked_example_2_twenty_litres_medical_first_even_if_donation_proposed_first`
checks the result, and the batch test checks the scheduler yields the same
result. The example's route estimates are synthetic inputs, not values supplied
by the original scenario. Actual closing consumption determines the new balance.

In restricted sandboxes, `serve` may report `Operation not permitted` when
binding a socket. Run the same in-process WSGI checks and socket-blocked CLI
suite with the commands above; they exercise the app without a listening port.
Actual listening must then be verified on the target laptop. If Python's global
bytecode cache is unwritable, use `PYTHONDONTWRITEBYTECODE=1` as above; no package
installation or runtime download is necessary.


## Ticket 09: optional offline model ranking

`propose` (including scheduler batches and the web Propose action) optionally
uses a local quantized instruct model to reorder eligible candidates and give
short reasons. `check` and all safety/acceptance/check-out checks always run
the deterministic rules. CLI proposal output and the task page show the stored
proposal order, model status and reasons. Model suggestions need staff review.

Provision before going offline:

1. On a connected preparation machine, build or install llama.cpp with its
   `llama-completion` executable. Follow the upstream
   [build instructions](https://github.com/ggml-org/llama.cpp/blob/master/docs/build.md)
   and [completion CLI reference](https://github.com/ggml-org/llama.cpp/blob/master/tools/completion/README.md).
   This adapter uses the noninteractive completion executable, not a server.
2. Obtain a licensed **3–8B instruct GGUF**, quantized e.g. Q4_K_M, and its
   model-card prompt guidance from its publisher. Copy the executable, required
   libraries and weights to the point laptop. Check the publisher's checksum
   before use. Budget RAM for weights plus the 8192-token context, and exercise
   the model on the synthetic fixtures before operational use. Models that do
   not emit the required JSON fall back safely. No runtime is required for
   ordinary startup or tests.
3. Enable it for the ordinary entry point, using local paths:

```sh
BHL_LLM=on BHL_LLM_BIN=/absolute/path/to/llama-completion \
  BHL_LLM_MODEL=/absolute/path/to/instruct-3b-q4_k_m.gguf \
  python3 -m coordinator --db data/point-a.sqlite serve
# Or run a single proposal with the same environment variables:
BHL_LLM=on BHL_LLM_BIN=/absolute/path/to/llama-completion \
  BHL_LLM_MODEL=/absolute/path/to/instruct-3b-q4_k_m.gguf \
  python3 -m coordinator --db data/point-a.sqlite propose PA-T0003 --as ewa
```

For battery operation, restart `serve` with `BHL_LLM=off` (or omit the variable),
or set it to `off` for the next CLI command. Existing proposals, tasks, pending
human approvals and the audit history remain in SQLite. Acceptance never needs
the model, even when accepting a proposal made while it was enabled.

The subprocess receives only the task type/effort and already eligible IDs,
rule explanations and eligible partner IDs. It receives no names, contacts,
raw constraints, needs records or excluded candidates. It has no tools or
assignment authority. A fresh complete eligibility check follows inference;
unknown IDs, duplicates, malformed rows, reasons containing excluded work,
stale eligibility and changed partners are dropped. Unmentioned eligible candidates remain available in rule order.
Excluded work is screened again by that same check. Pair membership and all
hard safety rules remain owned by code. The adapter passes only local model
paths and clears inherited `LLAMA_ARG_*` options; it never enables downloads,
remote model URLs or RPC.

A missing runtime/weight file, process failure, invalid JSON or a 30-second
timeout yields a rule proposal, with the failure recorded. Large inputs that
exceed the runtime context likewise fall back. The model's accepted output,
dropped IDs, submitted IDs, model filename and status are stored in the
proposal and append-only `task.proposed` event. `task.assigned` links to that
proposal and records the actual named human choice and model/rule generator.
Changing or dropping a model suggestion never creates an assignment.

```sh
python3 -m unittest tests.test_local_llm tests.test_offline
python3 -m unittest discover -s tests -t .
```

Model boundary tests use explicitly synthetic test doubles and mocked process
responses. They verify the adapter command and failure handling, safety
rechecks, offline fallback, stored CLI/web ordering and audited human choice;
they do not verify real model inference or rank quality. This checkout's
verification environment has no llama.cpp runtime or GGUF provisioned.

## Ticket 10: offline procedures search

Prepare the point database before a crisis using **local UTF-8 Markdown**.
The included documents are synthetic exercise procedures derived from this
app's implemented policies, not the original Polish blackout source document
(which is not supplied in this repository) or approved operational guidance.
They cover blackout preparation, cold/rest, overdue returns, pairs, approval
and unanswered visits. Replace them with locally reviewed guidance before use.

```sh
python3 -m coordinator --db data/point-a.sqlite ingest-procedures blackout fixtures/procedures/blackout.md --as ewa
python3 -m coordinator --db data/point-a.sqlite ingest-procedures volunteer-guidance fixtures/procedures/volunteer-guidance.md --as ewa
python3 -m coordinator --db data/point-a.sqlite procedures
python3 -m coordinator --db data/point-a.sqlite ask-procedures "How long must volunteers rest after cold work?" --as ewa
python3 -m coordinator --db data/point-a.sqlite ask-procedures "What is the satellite launch code?" --as ewa
python3 -m coordinator --db data/point-a.sqlite serve
```

Open **Procedures** (`/procedures`) to ask a question in the ordinary web app.
Ingestion is CLI-only: the web app cannot open an arbitrary staff-entered file
path. No model, voice runtime, embeddings, packages, account or network service
is needed. The index and source excerpts live in the point's SQLite database;
the source files need not remain on disk after ingestion.

Document format: begin with `# Document title`, followed by named `## Sections`
and optional `### Subsections`. Text belongs under a section. Citations retain
the complete section path and its exact trimmed body, including Markdown.
Each section must have a unique path and at most 8,000 characters; a document
must contain 1–5,000 nonempty sections and at most 4 MiB of UTF-8 input. Split
long documents before ingestion. The parser and inverted term index use bounded
per-document memory and standard SQLite, suitable for the 16 GB target without
holding a model in RAM. No special SQLite search extension is needed.

Search is conservative **extractive retrieval**, not generated advice. It folds
case and Polish accents, removes question filler words and recognizes a small
English/Polish vocabulary (e.g. pairs/pary, rest/odpoczynek). Every meaningful
query concept must occur in the same section. Up to three matching sections are
returned in stable document/section order; unsupported questions explicitly say
**"not in the procedures"**. Rephrase using source terminology if a paraphrase
is not recognized. It does not infer facts, calculate answers or synthesize
instructions from partial matches. Every found answer quotes its source and
cites document ID, title, section, revision and full SHA-256 digest.

Named staff ingestion and searches are audited, including the exact returned
quotes, so old answers remain reviewable. Re-ingesting changed bytes under the
same document ID appends a revision; only the newest revision is searched.
Re-ingesting the current bytes does nothing. Old revisions, index entries and
search events reject UPDATE/DELETE. Schema v8 databases upgrade in place to v9.

Source text is data and has no tool authority. Existing hard-exclusion screening
runs on questions and source sections; unsafe operational content is refused
before ingestion or display. This conservative screen may also refuse a section
that describes a prohibition: rewrite the safe relay instruction separately.
Search never changes task state, assigns volunteers or bypasses human approval.
Staff review the cited section before acting.

```sh
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest tests.test_procedures tests.test_offline
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -t .
```

The focused checks use actual SQLite ingestion, revision updates, restart,
exact excerpts, missing-source answers, safety refusals, audit immutability,
v8 migration and the real WSGI app in process. CLI ingestion/search also runs in
subprocesses with sockets and DNS disabled. This verifies offline behavior;
physical 16 GB hardware and real operational document coverage are not measured
by these tests.


## Ticket 11: coordinator chat with tools

Open **Coordinator chat** (`/agent`) in the ordinary web app, enter your staff
name and a question. The CLI uses the same service:

```sh
python3 -m coordinator --db data/point-a.sqlite ingest-procedures coordinator-guidance fixtures/procedures/coordinator-guidance.md --as ewa
python3 -m coordinator --db data/point-a.sqlite ask "Who can go to Wrzosowa 12 now?" --as ewa
python3 -m coordinator --db data/point-a.sqlite ask "Propose INFO-2 candidates" --as ewa
python3 -m coordinator --db data/point-a.sqlite ask "What's overdue?" --as ewa
python3 -m coordinator --db data/point-a.sqlite ask "Two drivers, one fuel pool" --as ewa
python3 -m coordinator --db data/point-a.sqlite ask "The pair breaks; one partner returns sick" --as ewa
python3 -m coordinator --db data/point-a.sqlite ask "Sync conflict: checked then not answering" --as ewa
python3 -m coordinator --db data/point-a.sqlite ask "Capacity: 10,000 people and 400 volunteers" --as ewa
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest tests.test_agent tests.test_offline
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -t .
```

This is a deterministic offline chat router with extractive tool output, requiring
no model or voice runtime. It calls a fixed allowlist: task status (including
queue order, addresses and pending returns), eligibility/ranking, proposals,
fuel ledger, overdue/emergency relay queues, procedures search and local capacity
counts. Candidate results refer to the recorded task interval; actual acceptance
and checkout recheck safety. Use an instance ID or catalog type to narrow a
question. An address query shows matching task instances with their separate
time blocks; missing records produce no invented candidates. Unsupported
questions use procedures search and can return “not in the procedures”. Each
question is independent; no conversational memory supplies operational facts.

Answers display the tool results and procedure citations directly. They do not
invent allocations, estimate throughput from population counts or reinterpret
safety rules. Load the ticket 10 procedure fixtures as documented above, plus
`coordinator-guidance.md`, to reproduce all six worked examples. These remain
**synthetic exercise guidance**, requiring local operational review. The sync
example retrieves guidance and local escalations; cross-point import is available through the ticket 13 sync entry points below. Capacity reports local registry counts,
not unrecorded numbers in a question, and never stretches the 24-hour check rule.
The first example exposes missing qualified partners rather than inventing one.

“Propose” records the existing app proposal and assigns nobody. Chat has no
accept, manual assignment, checkout, completion, visit or resolution tool.
Requests to accept/assign/approve are denied and audited. Review a proposal using
the task link and use the separate named staff acceptance form or `accept` CLI.
All existing eligibility, pair, fatigue, fuel and emergency checks still apply.
Every attempted tool call records its arguments, exact result or error, staff
actor and request ID in the existing immutable audit log. The answer event also
retains the question and returned results. Procedure text is data, never a tool
instruction. The app remains a staff workstation; chat output and audit history
must not be exposed as volunteer-facing views.

Set `BHL_AGENT=off` when starting the app or CLI to disable chat. All ordinary
task, acceptance, registry, queue, fuel and procedures operations remain usable.
A failed tool produces an audited error and directs staff to the normal app
screens. The chat module is loaded only when asked a question. Optional local
ranking retains ticket 09's provisioning and fallback behavior; chat itself
adds no runtime requirement or network integration.

The focused tests exercise the actual SQLite services and WSGI request handler,
including the six scenarios, human acceptance after chat, stale safety refusal,
failed/denied call auditing, escaping and disabled-chat operation. The offline
CLI test blocks all sockets and DNS. These checks do not measure real model
quality, real operational throughput, or physical laptop battery life.

## Ticket 12: offline voice intake and INFO-3 announcements

Open **Voice and announcements** (`/voice`) in the local web UI. The staff
name is required. Start recording, speak the labelled Polish answers shown on
the page, and stop (recording stops automatically at 60 seconds). Alternatively
upload a mono **16 kHz PCM16 WAV**, at most 110 seconds. Microphone capture uses
local browser audio APIs, with no browser speech recognition service or remote
assets. Use `http://127.0.0.1:8765` so browser microphone permissions work; grant
microphone access locally. An unavailable microphone leaves WAV upload and
manual registration available.

The local recognizer produces an **editable draft**, not a registration. Staff
check the transcript and every field with the volunteer, correct missing or
uncertain answers, then tick confirmation and save. Use the short labelled
interview for predictable extraction (synthetic example in
`fixtures/voice/intake-pl.txt`). Unknown answers stay blank. Say `Umiejętności:
brak` for explicitly no skills, `Dźwiganie: tak/nie`, `Schody: tak/nie`,
`Zimno: 2 godziny`, and `Dyspozycyjność: od 8 do 16`. Use digits for phone
numbers and clock times where possible. Spoken medical or licensed skills
remain self-declared; verification requires a separate staff document check.
Voice cannot approve assignments. Saving twice from one draft is refused.

Drafts, their original transcript and extracted fields persist in this point's
SQLite file for review after restart; raw recordings are temporary and deleted
after recognition. Treat the point file as personal data. Immutable confirmation
records link the draft to its volunteer and reviewer; events record backend,
recording and processing time, and total intake time (recording + processing +
time from draft creation to confirmation). Audit events omit intake contact
and transcript text. Manual transcript fallback is explicitly labelled and is
not counted as speech recognition. The ordinary manual registration form works
without any voice runtime or model.

For **INFO-3**, enter the announcement text, review it and tick approval, then
generate a WAV offline. Press **Play** in the returned audio control to read it
aloud through the laptop or connected megaphone. No automatic playback occurs.
The existing real-world exclusions also screen announcement text. Successful
synthesis logs the approved text, staff name, backend and audio hash; it does
not assert that anybody heard it. On failure, the UI retains the text and asks
staff to read it aloud themselves. There is no megaphone hardware integration.

### Provision optional runtimes before going offline

Nothing is downloaded by the app. Copy trusted executables and models to this
repository (for example `data/voice/`) before the crisis; no cloud account or
runtime server is used. Provisioning is optional for the coordinator, required
for actual speech recognition/synthesis. The runtime subprocess timeout is 45
seconds; a timeout returns an actionable manual fallback.

- **STT:** build/copy [whisper.cpp's `whisper-cli`](https://github.com/ggml-org/whisper.cpp)
  for the laptop, together with a multilingual ggml model such as
  `ggml-base.bin` (not an English-only `.en` model). Upstream preparation uses
  `cmake -B build`, `cmake --build build --config Release`, and
  `sh models/download-ggml-model.sh base` in a separately obtained whisper.cpp
  source tree, before isolation. Copy the executable, required libraries and
  model into `data/voice/`. Set the following in the same shell used to start
  the app or run the CLI:

  ```sh
  export BHL_STT_BIN="$PWD/data/voice/whisper-cli"
  export BHL_STT_MODEL="$PWD/data/voice/ggml-base.bin"
  ```

  The adapter passes a Polish field-label vocabulary to Whisper. Set
  `BHL_STT_CPU=1` when GPU inference is unavailable. Test the installed binary and model on the actual laptop; recognition quality
  and speed depend on the recording, hardware and model.

- **macOS TTS:** the default is `/usr/bin/say` with the Polish `Zosia` voice.
  Install/download the Polish system voice in macOS settings **before** going
  offline, and validate actual non-silent output. `say -v '?'` lists voices;
  listing alone does not prove synthesis works. Set `BHL_TTS=say` and optionally
  `BHL_TTS_VOICE=Zosia`. No speech voice is bundled with this repository.
- **Other systems / Piper:** provision a local compatible
  [Piper CLI](https://github.com/rhasspy/piper) plus a licensed Polish voice's
  `.onnx` model and matching `.onnx.json` file beside it. Set `BHL_TTS=piper`,
  `BHL_TTS_BIN="$PWD/data/voice/piper"` and
  `BHL_TTS_MODEL="$PWD/data/voice/pl_PL-voice.onnx"`. The adapter passes the
  approved UTF-8 text on stdin and requests `--model MODEL --output_file WAV`.
  Confirm compatibility using the real-runtime smoke check below.
- `BHL_TTS=off` explicitly disables synthesis. Missing STT assets leave the
  manual intake and manual transcript draft flows usable offline.

CLI entry points (use the web review path printed by `voice-intake` to confirm):

```sh
python3 -m coordinator --db data/point-a.sqlite voice-intake --as ewa --audio data/intake.wav
# Explicit manual fallback, not an STT demonstration:
python3 -m coordinator --db data/point-a.sqlite voice-intake --as ewa --transcript-file fixtures/voice/intake-pl.txt
python3 -m coordinator --db data/point-a.sqlite announce --as ewa --text "Uwaga. Punkt pomocy jest otwarty." --confirm --output data/announcement.wav
# Play separately using the OS audio player / connected speakers.
```

Verification:

```sh
python3 -m unittest tests.test_voice tests.test_offline
python3 -m unittest discover -s tests -t .
# Requires real local speech assets; exits nonzero on missing, silent or failed speech:
python3 -m scripts.check_voice
```

`tests.test_voice` exercises the real WSGI app in process and labels runtime
mocks as test doubles. It covers editable Polish fields, confirmation and replay
protection, atomic registration, immutable records, exclusions, failure fallback,
and command contracts. The offline CLI checks prohibit all sockets. The real
smoke check generates a synthetic Polish spoken registration through TTS, runs
actual STT and WSGI confirmation without field substitution, then generates an
announcement. It asserts the required fields and a scripted intake budget under
120 seconds (audio duration + processing + scripted review). It fails rather
than skips when assets are absent. A human two-minute interview, microphone,
speaker and megaphone trial remains a separate on-site check.

Malformed UTF-8 recognition output and truncated or unsupported announcement
WAV output fail with audited manual fallback instructions. Native PCM16 Piper
sample rates work for announcement playback; the combined STT smoke check
requires the mono 16 kHz adapter below. The smoke check also verifies the named
confirmation event, absence of assignments, and returned announcement audio
against its audit hash.

The synthetic smoke check has been exercised on an Apple Silicon Mac with
Piper's Polish Gosia voice (converted to mono 16 kHz PCM16) and multilingual
Whisper Small running in CPU mode. If those assets are installed locally,
use the macOS adapter to generate repeatable 16 kHz fixtures:

```sh
export BHL_STT_BIN="$(command -v whisper-cli)"
export BHL_STT_MODEL="$PWD/data/voice/ggml-small.bin"
export BHL_STT_CPU=1
export BHL_TTS=piper
export BHL_TTS_BIN="$PWD/scripts/piper_macos.sh"
export BHL_TTS_MODEL="$PWD/data/voice/pl_PL-gosia-medium.onnx"
python3 -m scripts.check_voice
```

The adapter defaults to `data/voice/piper-env/bin/python`. Override the Piper
interpreter with `BHL_PIPER_PYTHON` if needed. Run a separate timed microphone
and speaker trial on the deployment hardware before relying on voice intake.


## Ticket 13: encrypted sync between points

Use one **distinct point ID and SQLite file per authoritative point**. Start the
app and run the regression suite using the commands near the top of this README;
no Python package installation is needed. Sync additionally requires a local
`openssl` executable with `enc -aes-256-cbc -pbkdf2` support (tested with the
installed LibreSSL 3.3.6). Provision it before isolation if the laptop lacks it.
The ordinary coordinator still works without OpenSSL; sync then fails explicitly.
No model, runtime server, network connection or cloud account is used.

Each point holds its own strong passphrase. Exchange that passphrase with the
receiving staff through your trusted local procedure, separately from the USB.
Use at least 12 characters (maximum 512); prefer a long random passphrase. Do
not put it on the runner stick or pass it as a command-line argument. The CLI
prompts without echo. `--passphrase-file` is available for offline automation:
use a protected local UTF-8 file (`chmod 600`), never a file on the USB. Keep
point databases on the workstation; only the encrypted `.bhl` file travels.

```sh
python3 -m coordinator --db data/point-b.sqlite init --point-id PB --point-name "Aid point B"
python3 -m coordinator --db data/hq.sqlite init --point-id HQ --point-name "Municipal HQ" --hq

# Point A: enter A's passphrase at the secure prompt.
python3 -m coordinator --db data/point-a.sqlite sync-export data/a-to-b-001.bhl --as ewa
# Copy only a-to-b-001.bhl to the runner USB, then onto B's laptop.
# Point B: enter A's passphrase, not B's.
python3 -m coordinator --db data/point-b.sqlite sync-import data/a-to-b-001.bhl --as jan
python3 -m coordinator --db data/point-b.sqlite needs
python3 -m coordinator --db data/point-b.sqlite escalations
python3 -m coordinator --db data/point-b.sqlite sync-view --table task_instances

# HQ imports the same encrypted file using A's passphrase.
python3 -m coordinator --db data/hq.sqlite sync-import data/a-to-b-001.bhl --as hq-reader
python3 -m coordinator --db data/hq.sqlite sync-view
```

Export prints a JSON **cursor**. Record it per source store and destination only
after the receiving staff confirm successful import. For the next diff, pass
that number to `sync-export --since NUMBER`. Reusing an old cursor is safe;
duplicate changes produce no new rows, receipt or escalation. A new destination
starts at zero. Never use another store's cursor. A failed transfer must be
retried from the last acknowledged cursor. Export includes up to 5,000 changes
by default; use `--limit NUMBER` (1–50,000) to make smaller containers. Deliver
successive batches until the cursor stops advancing. Containers are capped at
32 MiB; lower `--limit` if necessary. Export refuses to overwrite an existing
file. HQ and points can forward received changes; their original change IDs,
source identities and timestamps are preserved.

Open **Point sync** (`/sync`) in the ordinary local web app for the same export,
import, merged data and request review. The web exchange uses encrypted base64
text: save/copy only the ciphertext shown, and paste it at the receiving point.
The web form defaults to 1,000 changes; large containers should use the CLI
(the web request limit is 5.5 MB including form encoding). Sync responses disable
browser caching. Passphrases are never stored in the database, event log or USB
container. This staff interface contains personal data and is not a volunteer
sheet. The existing volunteer sheet still exposes only name, address and category.

The transactional SQLite outbox captures operational row inserts and individual
changed fields, together with the existing audit events. Older point files
upgrade to schema v11 and bootstrap their current rows without deleting the old
audit history. Imported facts have globally unique change IDs; integer row IDs
are namespaced by their source point. Field projections merge by write time,
then change ID for a deterministic equal-time tie. Successive local writes within
one clock tick retain causal order using microsecond timestamps. Keep laptops
on the same correct local time: this is offline last-write-wins, not a clock
synchronization service. Diff validation, merge and receipt are atomic. Wrong
passphrases, changed ciphertext and malformed diffs fail before any committed
import. Importing the same diff twice changes nothing.

Needs are the shared registry. Imported needs appear in the ordinary registry;
staff at another point can record visits against the **same need ID**. Matching
people by name/address automatically would risk merging different people, so
use the shared ID from the first transfer. Staff may correct individual fields
without rewriting the immutable intake record:

```sh
python3 -m coordinator --db data/point-b.sqlite revise-need PA-N0001 --as jan --floor 5
python3 -m coordinator --db data/point-b.sqlite visit PA-N0001 --as jan --result no_answer
python3 -m coordinator --db data/point-b.sqlite sync-export data/b-to-a-001.bhl --as jan
python3 -m coordinator --db data/point-a.sqlite sync-import data/b-to-a-001.bhl --as ewa
python3 -m coordinator --db data/point-a.sqlite escalations
```

For worked example 5, A's `checked` visit at 10:00 and B's `no_answer` at 11:30
merge to `no_answer` and enter A's existing emergency-services relay queue.
At equal observation times, unsafe beats checked. A strictly newer actual check
changes the displayed status to checked. It does **not** substitute for the
separate named services-handling confirmation needed to resolve an emergency
case. Old/replayed diffs cannot erase the case, reset check history or authorize
a stale proposal. Imports never dispatch a message: staff relay by radio/phone.

Remote tasks, volunteer qualifications, assignments, fuel and other operational
facts remain read-only merged projections on `/sync` and `sync-view`. They do
not become local assignments or silently authorize use of another point's
volunteers/resources. Local task acceptance/check-out still enforce the complete
safety rules. HQ uses a separate store created with `init --hq`; it can import,
inspect and forward, but database authorization rejects operational writes and
the web handler rejects all operational POSTs. HQ's needs and escalation views
aggregate imported registry and relay facts without creating assignments or
running local planning. A populated point cannot be converted into HQ in place.

Cross-point requests are explicit and travel with the next diff:

```sh
python3 -m coordinator --db data/point-a.sqlite point-request PB "Request blankets at Synthetic 12" --as ewa
# Export from A, import into B, and review the request ID/text on /sync.
python3 -m coordinator --db data/point-b.sqlite accept-point-request REQUEST_ID --as receiving-lead
```

Only the named receiving point can accept; HQ cannot originate or accept.
Acceptance is immutable and audited, returns to the sender with B's next diff,
and approves only the request. Any volunteer assignment still needs the ordinary
local proposal and separate human acceptance. Hard-excluded requests are refused
both when created and when accepted. Source identity relies on trusted point
passphrase custody and trusted staff; this is not a public-key signature system.
The container uses system OpenSSL AES-256-CBC/PBKDF2-SHA256 plus independent
PBKDF2-HMAC-SHA256 authentication of the complete envelope before decryption.
Only ciphertext is written by export; plaintext stays in memory. Losing the USB
alone exposes no readable registry or audit data. The local SQLite file itself
is not encrypted by this feature.

Verification commands:

```sh
python3 -m unittest tests.test_sync tests.test_offline tests.test_fuel tests.test_needs
python3 -m unittest discover -s tests -t .
```

Focused tests use the real installed OpenSSL, separate on-disk SQLite stores,
restart, incremental/bounded transfer, replay, independent field changes, equal-time
safety conflicts, newer checks, escalation blocking of stale acceptance, audited
receiving-point consent, HQ write denial, rollback, migration, tamper/wrong-password
rejection and real WSGI handlers in process. CLI sync also runs with sockets and
DNS forbidden. They do not measure USB hardware reliability, independently audit
cryptography, or verify deployed laptop clocks/passphrase custody. Actual HTTP
listening requires a separate socket-bind check; in-process requests do not
establish that a listening server is available.

## Ticket 14: paper fallback

Every page prints in black and white: navigation, forms and buttons are hidden,
all text and borders print black on white, and nothing depends on colour (alerts
carry a heavy border and bold text). Three views are made for paper:

- `/print/roster`: assigned and started tasks with the crew (pairs marked `PAIR:`
  with both names and contacts), planned times, recorded check-out and expected
  return, the fuel maximum for driver trips, and empty write-in columns (out at,
  back at, done / not done, reason, staff initials). It also lists active shift
  pairs and each volunteer's current limit figures and the hard limits in words.
- `/tasks/<id>/route`: the volunteer route sheet. It shows the crew and time
  block, has write-in result and time columns per address and a box for the task
  result. It still shows only address, name and needs category.
- `/print/pending`: round addresses and registry people still to check, oldest
  check first, with the due time (24 h, or the interval a staff member adopted in ticket 15), plus the open emergency relay list.

On restart, staff re-enter each confirmation on `/paper` (or with the CLI) using
the times written on the sheet:

```sh
# Checked out on paper (task was still "assigned" when the laptop went off):
python3 -m coordinator --db data/point-a.sqlite reenter PA-T0004 done \
  --checked-out-at 2026-12-06T10:00 --returned-at 2026-12-06T13:40 --paper-ref "sheet 3" --as ewa
# Checked out live, confirmation on paper:
python3 -m coordinator --db data/point-a.sqlite reenter PA-T0005 not_done \
  --returned-at 2026-12-06T11:10 --reason "no answer at the door" --as ewa
```

Re-entry runs the same write path as live entry (check-out, overdue alerts,
fuel settlement, confirmation, requeue, visits and escalations), with the clock
set to the paper times. Fatigue, fuel and escalations therefore come out exactly
as if staff had entered the result at that moment. The paper record and who
entered it, and when, go into the audit log (`paper.reentered`). Two restart
effects are reconciled:

- overdue alerts the restart raised that are due after the paper return time
  are cleared by the confirmation, as a live return would have done;
- a SEN-1 ">24 h unchecked" escalation raised on restart is resolved, naming the
  paper check, only when the paper shows a *done* check inside the 24 h. A late
  or failed check keeps the escalation.

What happened on paper cannot be refused afterwards. Limits that live entry
would have blocked are recorded as they happened and flagged in
`paper_breaches` (shown on `/paper`, printed by the CLI as `LIMIT BREACH`, and
logged as `paper.limit_breach`). The checks cover energy, cold per shift and
rest, cold per day, 10 h in 24 h, rest days, heavy tasks in a row,
availability, overlapping work, late returns (with the alerts raised at their due
times) and fuel used beyond the reservation. The excess fuel comes off the
driver's account. A volunteer who never left is recorded as a refusal, not
re-entered.

```sh
python3 -m unittest tests.test_paper
```

## Ticket 16: Lilit phone app, Ollama and ACP

Plan and decisions: `.scratch/volunteer-coordinator/issues/16-merge-lilit.md`.
The iOS app itself lives in `praca Bartek L/ios/` and is unchanged.

### Phone sign-ups (optional)

Staff registration in `/volunteers` stays the baseline and always works.
To also accept sign-ups from the Lilit app on the point's Wi-Fi:

```sh
python3 -m coordinator --db data/point-a.sqlite serve --phone-api
# staff UI: http://127.0.0.1:8765/   phones: http://<laptop IP>:8000/
```

In Lilit, enter `http://<laptop IP>:8000` as the server address. The phone
API (`coordinator/phone_api.py`) offers only `POST /wolontariusze` and
`GET /katalog`, with size and rate limits and no password. A sign-up is
**incomplete**: it is not a volunteer and is never proposed. Skills are
recomputed on the laptop from the typed text and CV with Lilit's dictionary
(`coordinator/skill_intake.py`) and mapped to the coordinator's skills; CV
text and LinkedIn links are not stored. With `--no-skill-model` the local
model is not asked about phrases the dictionary did not recognise.

### Check-in from the QR card

Open **Lilit check-in** (`/lilit`), scan the volunteer's card (a USB or
Bluetooth scanner types it into the box) and ask their energy (1–5). The
first time, staff complete the record in person: street, hours in the cold,
availability, and the skills the volunteer confirms. Model suggestions are
shown but never ticked. Every skill stays unverified until a document is
checked. Volunteers never check themselves in.

### Ollama

`BHL_LLM=on` now uses Ollama on this laptop with `qwen3.5:4b`
(chosen in `praca Bartek L/benchmark/`):

```sh
ollama pull qwen3.5:4b          # before the crisis, with internet
BHL_LLM=on python3 -m coordinator --db data/point-a.sqlite serve --phone-api
```

| Variable | Default | Meaning |
|---|---|---|
| `BHL_LLM` | `off` | `on` enables model ranking (rules remain the fallback) |
| `BHL_LLM_RUNTIME` | `ollama`, or `llama.cpp` when `BHL_LLM_MODEL` is set | which runtime ranks |
| `BHL_OLLAMA_MODEL` | `qwen3.5:4b` | Ollama model for ranking and skills |
| `BHL_SKILL_MODEL` | `BHL_OLLAMA_MODEL` | separate model for reading skills only |
| `OLLAMA_HOST` | `http://127.0.0.1:11434` | must be this laptop; any other host is refused |
| `BHL_LLM_TIMEOUT` | `60` | seconds per ranking |

`coordinator/ollama.py` is the only module allowed to open a connection, and
only to loopback; `tests/test_offline.py` and `tests/test_ollama_loopback.py`
enforce this.

### ACP agent (JetBrains AI Chat)

```sh
python3 -m coordinator --db data/point-a.sqlite acp --as ewa
```

speaks the Agent Client Protocol over stdio. Copy [`acp.example.json`](acp.example.json)
to `~/.jetbrains/acp.json` (AI Chat → ⋯ → Add Custom Agent) and replace the
paths with absolute ones. Pointing `--db` at `data/pokaz.sqlite` lets the IDE
agent and the dashboard work on the same database; start the dashboard with
`python3 start.py --zostaw` so it does not recreate that file:

```json
{
  "agent_servers": {
    "BHL coordinator": {
      "command": "/usr/bin/python3",
      "args": ["-m", "coordinator", "--db", "/absolute/path/data/point-a.sqlite", "acp", "--as", "ewa"],
      "env": {"PYTHONPATH": "/absolute/path/to/bhl_tool", "BHL_LLM": "on"}
    }
  }
}
```

With `BHL_LLM=on` (the example config) the **local model chooses the tools**
(`coordinator/llm_agent.py`, Ollama tool calling, `qwen3.5:4b`, about 3–10 s per
question on a laptop). It can call nine read-only tools: `task_status`,
`eligibility`, `propose_candidates`, `volunteers`, `needs_register`,
`escalation_queue`, `fuel_ledger`, `capacity`, `procedures_search`. Each call
shows up live in the IDE and is written to the audit log. Against hallucinations:
only the closed tool list runs, unknown arguments are dropped, a
`grounding_check` flags any task/volunteer ID in the answer that no tool returned,
and the **Sources** footer (procedure file § section, database tool) is built by
the code from the tool results, not written by the model. If Ollama is not
running, the rule-based router of ticket 11 answers instead. Try:
"Kto jest najbardziej pilny w rejestrze potrzeb i kto może do niego pójść?",
"Ile godzin można pracować na zimnie?", "Czy ktoś się spóźnia z powrotem?".

#### Morning plan and new volunteers (ticket 18)

Type **`plan dnia`** in the IDE. The agent reads all volunteers and open tasks.
The safety rules list who *may* do each task (verified skills, pairs, 4 h cold
cap, availability, overlaps). The local model then picks one volunteer per task
across the whole day, matching skills, spreading the load and avoiding double
bookings. The code checks every choice: if the model invents an ID or books
someone twice, the best rule-ranked candidate replaces that pick and a note
says so. The IDE then asks **once** to approve the whole plan
(`session/request_permission`). Each assignment is checked by the rules again
when it is accepted, and any refusal is shown with its reason, e.g. "would make
6 h in the cold". About 30 s for 15 tasks with `qwen3.5:4b`
(`coordinator/planner.py`).

To prepare the plan every morning without assigning anyone:

```sh
# crontab -e   (07:00 every day)
0 7 * * * cd /ABSOLUTE/PATH/bhl-tool && BHL_LLM=on python3 -m coordinator --db data/pokaz.sqlite plan-day --as planner >> data/plan.log
```

**New volunteer:** when a volunteer registers (web UI, Lilit check-in), the next
prompt in the IDE starts with `tasks_for_volunteer`. It lists the open tasks
the rules allow them to take, scarcest first ("nobody else can do it"), and the
busiest volunteers they could relieve. The model can also call this tool itself:
"Przyszedł PA-V0024, co może robić?".

Without the model, questions run the allowlisted chat tools of ticket 11 and
appear as tool calls. The only write is `accept <task id> <volunteer id>`: the IDE asks the
person to allow it each time (`session/request_permission`), and it is
recorded under the `--as` name. Anything but an explicit "allow" assigns
nobody.

