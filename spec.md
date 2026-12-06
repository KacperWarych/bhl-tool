# spec.md — Grilling session: Volunteer Task Coordinator

Source: *Scenariusz długotrwałego blackoutu w Polsce*, section I (Zadania dla wolontariuszy), with constraints from section H (offline AI agent) and the problem register in section G.

---

## 0. How to run this session

This is a **grilling session**: an interviewer (Claude) questions the designer (Kacper) until every open decision about the coordinator has an answer that will hold up. Rules:

1. **One question at a time.** Wait for the answer before asking the next one.
2. **Every question comes with a recommended answer** and a one-line reason. The designer accepts it, changes it, or rejects it.
3. **Walk the decision tree depth-first.** Settle a branch before starting the next one. If an answer opens a new sub-question, ask that next.
4. **If the source document answers a question, don't ask it.** State the fact, cite the section, and move on.
5. **Push back on vague answers.** "It depends" has to become a rule, a threshold, or an explicit "the human coordinator decides".
6. **Log every decision** in the Decision Log (§9) as: ID, question, decision, rationale, open risks.
7. **The session ends** when every question in §8 is resolved or explicitly deferred, and the worked examples in §7 give an unambiguous assignment under the agreed rules.

**Deliverable of the session:** this file, updated so that §3–§6 contain final decisions instead of proposals, plus a filled Decision Log.

---

## 1. Problem statement

During a multi-day winter blackout, a municipality runs volunteer operations from aid points (punkty pomocy), heating points, OSP stations and large housing estates. Section I lists about 35 volunteer tasks in 8 categories. Together they ease 37 of the 75 registered problems, including 13 of the 16 critical ones.

The bottleneck is **matching**: getting the right person to the right task at the right time, without burning anyone out or leaving any address unserved. Section I's own estimate: daily checks on 10,000 people need about **1,000 volunteers a day** for checks alone.

**The coordinator** is the tool that proposes volunteer-to-task assignments. It uses each volunteer's skills, prior experience, physical capacity, current energy, location and resources, together with each task's urgency, requirements and risks.

**Principle (from section H): the agent proposes, the human decides.** The coordinator never assigns anyone on its own authority.

---

## 2. Fixed constraints (from the document — not up for debate)

### 2.1 Operating environment (section H)
- Runs **offline** on an ordinary laptop with 16 GB RAM. No internet, ever.
- **Deterministic code does the matching and arithmetic. The LLM does not.** A small local LLM (3–8B, quantized) may only phrase output, take spoken intake (STT) and read announcements aloud (TTS).
- Power: a 50–70 Wh battery gives 1–2 h of continuous LLM use. The system runs in **sessions**, recharges from car 12 V, a power station or PV, and must keep working when the LLM is off.
- Sync between laptops at one point goes over local Wi-Fi with no internet. Between points, data travels by **runner on a USB stick** or is relayed by radio.
- Fully isolated from grid and water-utility control systems.
- Data and documents must be **loaded before the crisis**: registries, procedures, offline maps.
- A legal basis is needed for processing health data and data on vulnerable people (RODO/GDPR).

### 2.2 Coordinator duties (section I, "Co musi robić koordynator")
1. **Volunteer registry:** name, contact, address, skills (driver, licence, medical, languages, radio), availability.
2. **Needs registry:** people and addresses with a priority score (health, age, floor, living alone).
3. **Matching:** task to person by skill and distance. Prefer volunteers from the **same stairwell or street**.
4. **Scheduling:** shifts of **at most 4 h in frost**, work in **pairs**.
5. **Volunteer safety:** check-out and check-in, hot meals, rest.
6. **Confirmations:** every task closes as *done* or *not done*. *Not done* goes back to the queue.
7. **Escalation:** anything beyond volunteer competence goes to the emergency services.

### 2.3 Tasks volunteers must never be assigned (section I)
- Medical decisions, or choosing and dosing medicines.
- Work on electrical or gas installations or generators without a licence.
- Firefighting, or rescuing people from lifts without the fire service.
- Entering flats without consent or without services present.
- Keeping order by force.

These are **hard exclusions**. The coordinator must not be able to produce them even as a suggestion.

---

## 3. Task catalog (input, from section I)

Each task carries: `id`, `category`, `problems[]` (register IDs), `start_from` (time from T), `suited_for` (eligibility text from the document), `coordinator_action`, `risks`. The fields marked *proposed* are what the session has to settle.

| ID | Task | Problems | From | Eligibility (doc) | Effort *(proposed)* | Pair? *(proposed)* |
|---|---|---|---|---|---|---|
| WAT-1 | Carry water to upper floors | K4, K7 | Day 1 | Fit adults, ideally same-stairwell residents | Heavy | Yes |
| WAT-2 | Run water points and tanker queues | K4, W14 | Day 1 | Anyone | Moderate | No |
| WAT-3 | Hand out containers, purification tablets, boiling instructions | W14, W18 | Day 2 | Anyone | Light | No |
| FOOD-1 | Hand out food parcels at points | W7, W8, W23 | Day 3 | Anyone | Moderate | No |
| FOOD-2 | Deliver food to housebound people | K7, W7 | Day 2 | Fit, ideally in pairs | Moderate | Yes |
| FOOD-3 | Communal hot-meal cooking | K1, W7, S15 | Day 2 | Kitchen experience | Moderate | No |
| FOOD-4 | Infant milk and food | W15 | Day 1 | Anyone | Light | No |
| FOOD-5 | Collect and distribute donations | W8 | Day 2 | Has a car | Moderate | No |
| MED-1 | Deliver medicines from the emergency pharmacy | W9, K16 | Day 2 | Trusted, pharmacist-supervised | Moderate | Yes |
| MED-2 | Transport to dialysis or hospital | K11, K6, W6 | Day 1 | Driver with fuel | Moderate | No |
| MED-3 | Support staff in hospitals and care homes | K5, K10 | Day 1 | Care training | Heavy | No |
| MED-4 | Help evacuate care homes | K10 | Day 2 | Strong, trained in moving patients | Heavy | Yes |
| MED-5 | First aid at aid points | K16 | Day 1 | Paramedics, nurses, people with a first-aid course | Moderate | No |
| SEN-1 | Door-to-door checks on seniors living alone | K7, K1, S20 | Day 1 | Pairs | Moderate | **Yes (doc)** |
| SEN-2 | Check on oxygen and ventilator patients | K6 | First hours | Trained | Moderate | Yes |
| SEN-3 | Carry people down from high floors | K7, K1 | Day 2 | Strong, OSP, evacuation chairs | Heavy | Yes |
| SEN-4 | Bring blankets, sleeping bags, hot-water bottles | K1 | Night 1 | Anyone | Light | No |
| SEN-5 | Homeless outreach and referral to shelters | W19 | Night 1 | Street-outreach experience | Moderate | Yes |
| HEAT-1 | Run heating and overnight points | K1, W19 | Day 1 | Anyone | Light | No |
| HEAT-2 | CO and candle warnings during rounds | K8, K9 | Evening 1 | Anyone after a short briefing | Light | No |
| HEAT-3 | Help managers drain building pipes | K15 | ~Day 5 | Plumbing skills | Heavy | Yes |
| HEAT-4 | Animal care in temporary shelters | S17 | Day 2 | Anyone | Light | No |
| INFO-1 | Runners between points, hospitals and HQ | K3, W10, W16 | Day 1 | Cyclists, runners | Heavy | No |
| INFO-2 | Take help requests at points (substitute for 112) | K3 | Hour 2 | Calm people after a briefing | Light | No |
| INFO-3 | Post announcements and read them by megaphone | W3, S16 | Hour 2 | Anyone | Light | No |
| INFO-4 | Translation; help for deaf and blind people | W20 | Day 1 | Languages, sign language | Light | No |
| INFO-5 | Ham radio as backup comms | K3, W10 | Day 1 | Licensed radio amateurs | Light | No |
| INFO-6 | Family-reunification boards | W3, S2 | Day 1 | Anyone | Light | No |
| LOG-1 | Drivers with own cars | W6, W24 | Day 1 | Driver with fuel | Moderate | No |
| LOG-2 | Sign-ups for evacuation convoys | W24 | Day 2 | Anyone | Light | No |
| LOG-3 | Pick up children; childcare for service workers' children | S2, S8 | Day 1 | Teachers, vetted carers | Moderate | Yes |
| LOG-4 | Phone and torch charging points | S6 | Day 1 | Anyone | Light | No |
| ORD-1 | Queue management at points | W23 | Day 3 | Calm, backed by police or city guard | Moderate | Yes |
| ORD-2 | Hand out bags for substitute toilets; waste collection | K14, S10, S11 | Day 3 | Anyone | Moderate | No |
| ORD-3 | Post-crisis inventory of losses and needs | N8, K15 | Recovery | Anyone | Light | No |

> Note for the session: a task in this catalog is a *task type*. The coordinator schedules **task instances**: "WAT-1, block Wrzosowa 12, stairwell B, 6 flats, 14:00–18:00".

---

## 4. Volunteer profile (input) — *proposed*

Grouped by how often a field changes. Every field must be justified during the session. The default answer to any extra field is to drop it, because of data minimisation and the effort of intake.

### 4.1 Static (taken once at registration)
| Field | Type | Why |
|---|---|---|
| `id`, `name`, `contact` | text | Duty 1 |
| `home_location` | building/stairwell or street | Same-stairwell matching (duty 3) |
| `skills[]` | enum list: `driver`, `medical_paramedic`, `medical_nurse`, `first_aid_course`, `care_training`, `patient_handling`, `kitchen`, `plumbing`, `radio_licensed`, `streetwork`, `teacher`, `languages[]`, `sign_language`, `cyclist`, `runner`, `osp_member` | Eligibility gates in §3 |
| `experience[]` | free text + tags (e.g. "Ukraine 2022 refugee point", "flood 2024") | Soft scoring; prior crisis work raises trust and lead potential |
| `vetting` | enum: `none`, `id_checked`, `vouched_by_org` (parish, OSP, OPS, NGO), `background_checked` | Gate for MED-1, LOG-3, entry to vulnerable people's homes |
| `physical_capacity` | self-declared: `can_carry_20kg`, `can_climb_10_floors`, `cold_tolerance_hours` | Gate for heavy tasks — self-declared only, no medical data |
| `own_resources` | car (y/n), fuel litres, bike, radio, power station, gas cooker | Gate for driver tasks; fuel enters the fuel ledger |
| `constraints` | own dependents at home, must be home by HH:MM, mobility limits | Availability and safety |

### 4.2 Per check-in (each shift start)
| Field | Type | Why |
|---|---|---|
| `energy` | 1–5 self-report | Fatigue model (§5.3) |
| `available_until` | time | Scheduling |
| `current_location` | aid point | Distance |
| `fuel_now` | litres | Driver tasks |
| `phone_battery` / has torch | y/n | Night tasks |

### 4.3 Derived (computed by the coordinator, never typed in)
- `hours_worked_24h`, `hours_in_cold_today`, `heavy_tasks_today`
- `reliability` = done ÷ assigned (closed tasks only)
- `last_rest_at`, `last_hot_meal_at`
- `familiar_addresses[]`: addresses this volunteer has visited before (supports continuity)

---

## 5. Matching logic — *proposed draft to be grilled*

### 5.1 Stage 1: hard filter (eligibility)
A volunteer is **ineligible** for a task instance if any of these holds:
- The task falls under the §2.3 exclusions. These are not in the catalog and cannot be created.
- A required skill or vetting level from the task's `suited_for` is missing.
- `effort = Heavy` and the self-declared capacity is insufficient, or `energy ≤ 2`.
- The shift would push `hours_in_cold_today` above 4 h, or `hours_worked_24h` above the cap (cap TBD, §8 Q-F3).
- The volunteer has a conflict (`available_until` comes before the task ends).
- The task needs a pair and no eligible partner exists. Both sides become ineligible together.
- A driver task where `fuel_now` is less than the route need plus a reserve.

### 5.2 Stage 2: priority of task instances
Fill instances in this order:
1. **Severity of the problem served:** K > W > S > N. For an instance serving several problems, take the highest.
2. **Time-criticality:** examples are a ventilator battery running out (SEN-2) and a senior unchecked for more than 24 h (SEN-1 escalation).
3. **Age in queue** of the instance, including *not done* tasks returned to the queue.

### 5.3 Stage 3: scoring eligible volunteers for an instance
`score = w1·skill_fit + w2·proximity + w3·energy_fit + w4·continuity + w5·experience + w6·fairness`
- `skill_fit`: does the volunteer meet the task's *preferred* profile (e.g. same-stairwell resident for WAT-1) or only the minimum?
- `proximity`: walking distance. Same stairwell > same street > same district.
- `energy_fit`: put high-energy volunteers on heavy tasks and low-energy volunteers on light, seated ones (INFO-2, HEAT-1, LOG-4). Avoid "wasting" a strong volunteer on a light task while a heavy one waits.
- `continuity`: the same volunteer returns to the same seniors (trust, and they notice changes in a person's state).
- `experience`: tag match between prior experience and the task.
- `fairness`: penalise piling hard or unpleasant tasks on the same people.

**Weights are an open question (§8 Q-M3).** The draft's honest default is a ranked rule list instead of numeric weights, because it is easier to explain to the human coordinator.

### 5.4 Fatigue and energy model
- Energy is a **self-report at check-in**. The coordinator does not infer it from behaviour.
- Each completed task lowers the *estimated* energy by its effort class: Light −0, Moderate −1, Heavy −2 per 2 h. This estimate is reset at every check-in.
- Hard rest rules: after 4 h in the cold, at least 1 h warm rest with a hot meal before the next outdoor task. After 2 consecutive Heavy tasks, the next one must be Light or a rest.
- A volunteer whose estimated energy reaches 1 is offered only rest or a seated task.

### 5.5 Output to the human coordinator
For each instance: the **top 3 candidates**, each with a one-line reason ("same stairwell, has done this building before, energy 4"), the rules that excluded other strong candidates, and buttons for accept, pick another, or leave unassigned. Nothing is assigned until a person accepts it.

---

## 6. Other functional requirements — *proposed*

- **Intake:** paper form → manual entry, or voice intake through local STT. Under 2 minutes per volunteer.
- **Task lifecycle:** `open → proposed → assigned → in_progress → done | not_done(reason) → (requeued)`.
- **Check-out and check-in safety:** a volunteer not back within the expected time + 30 min raises an alert.
- **Escalation:** a SEN-1 address not reached for more than 24 h, or a not-done result with reasons like "no answer" or "person unwell", goes straight to the services queue.
- **Sync:** each point has its own authoritative registry, and runners carry diffs. Conflict rule TBD (§8 Q-S2).
- **Paper fallback:** printable shift rosters and route lists for when the laptop is off. The system must recover from paper by re-entering confirmations.
- **Audit log:** who proposed, who accepted, and when — for accountability and post-crisis review.

---

## 7. Worked examples (used to test the agreed rules)

The session ends only when the agreed rules give one clear answer for each of these.

1. **Day 2, 18:00, −10°C.** Open: SEN-2 (ventilator patient, battery estimate 3 h, 2 km away), WAT-1 (block B, 9th floor, 6 flats), INFO-2 (aid point desk). Available: Anna (nurse, energy 2, 3 h in the cold today), Marek (OSP, energy 5, has a car with 10 l), Zofia (retired teacher, energy 3, limited mobility). Who goes where?
2. **Two drivers, one fuel pool.** MED-2 dialysis transport and LOG-1 donation pickup both need a driver. 20 l of fuel are left in total. How does the fuel ledger interact with assignment?
3. **A trusted volunteer, but unvetted for children.** Piotr has done 3 days of reliable SEN-1 rounds, but `vetting = id_checked`. LOG-3 child pickup is urgent. Can the coordinator propose him?
4. **The pair breaks.** Halfway through a SEN-1 round, one partner returns sick. What happens to the remaining addresses and to the remaining volunteer?
5. **Sync conflict.** Point A marks Mrs. K. "checked 10:00"; point B's runner arrives with "Mrs. K. not answering, 11:30". Which status wins?
6. **Scale.** 10,000 people need checks, 400 volunteers have registered. What does the coordinator recommend dropping or stretching (e.g. checks every 48 h for lower-priority people)?

---

## 8. Open questions — the grilling agenda

Each question has a **recommended answer** (→). Ask them in this order. Skip ahead only if an earlier answer settles a later question.

### A. Scope and users
- **Q-A1** Who operates the coordinator: one municipal HQ, or one per aid point?
  → One instance per aid point, with HQ aggregating. Comms are by runner, so a central-only design stalls.
- **Q-A2** Does it plan only volunteers, or also municipal staff and OSP?
  → Volunteers only in v1, with OSP as an external resource it can *request*. Fewer roles and permissions.
- **Q-A3** Does it run before the crisis (pre-registration in peacetime) or only during it?
  → Both. Pre-registration is where vetting and skills get verified. Section H says the data must exist beforehand.
- **Q-A4** Are volunteers ever users themselves, e.g. self check-in, or are they only ever entered by staff?
  → Staff-entered only. No devices or network can be assumed for volunteers.
  → *Amended 2026-12-06 (ticket 16):* Staff-entered registration remains the baseline and must always work. The Lilit phone app is optional: sign-ups arrive as incomplete records, and check-in is done by staff from the QR code, which works with no network.

### B. Volunteer model
- **Q-V1** Which §4 fields are mandatory at intake, and which are optional?
  → Mandatory: name, contact, home location, skills, capacity, availability. Everything else optional.
- **Q-V2** How are skills verified: self-declared, a document shown, or vouched for by an organisation?
  → Self-declared by default. Verification required only for medical skills, radio licence and anything gating MED-* or LOG-3.
- **Q-V3** How is "energy" measured, and what stops people overstating it?
  → A 1–5 self-report plus the derived hours-worked caps. Caps override self-report.
- **Q-V4** Is prior crisis experience a scoring input, or also a reason to make someone a team or shift lead?
  → Both. Add a `lead_candidate` flag.
- **Q-V5** How is volunteers' own vulnerability handled, e.g. an older volunteer or someone with infants at home?
  → Through the `constraints` field only. No health data is stored.

### C. Task model
- **Q-T1** Is the catalog in §3 fixed, or can coordinators add task types on the spot?
  → Fixed types plus one "other" type that always needs manual assignment.
- **Q-T2** Are the effort classes and pair rules in §3 right? Go through every row marked Heavy and every pair "Yes".
  → Start from the proposals in the table.
- **Q-T3** What is the unit of a task instance: an address, a stairwell, or a time block?
  → A stairwell plus a time block for rounds; a single trip for transport.
- **Q-T4** How long do instances take? Who estimates, and how is the estimate corrected?
  → Default durations per type, corrected from completed tasks over a moving window.

### D. Matching
- **Q-M1** Is the §5.1 hard-filter list complete? Anything missing, or too strict?
- **Q-M2** Severity-first priority (K > W > S > N): can a W task ever beat a K task, e.g. W15 infants over K15 pipes?
  → Yes, when time-criticality says so. Encode it as a "deadline" field, not as a severity override.
- **Q-M3** Numeric weights, or an ordered rule list?
  → An ordered rule list for v1, because it is explainable to a stressed human coordinator.
- **Q-M4** Greedy per task, or batch optimisation per shift?
  → Batch per shift start (e.g. each hour). Greedy wastes scarce skills, such as nurses ending up on water duty.
- **Q-M5** Should the coordinator keep scarce skills in reserve, e.g. hold one medic idle for emergencies?
  → Yes. Set a reserve quota per point for `medical_*` and `driver` with fuel.
- **Q-M6** Continuity vs fairness: should the same volunteer always visit the same seniors?
  → Yes for SEN-1 and SEN-2, with fairness applied across task *types* instead.
- **Q-M7** How are pairs formed: fixed for the day, or per task?
  → Fixed for the shift. Prefer one experienced and one new volunteer.

### E. Fatigue and safety
- **Q-F1** Is the 4 h cold cap per shift or per day?
  → The document says per shift. Recommend also a daily cap of 8 h total.
- **Q-F2** Mandatory rest durations, and what counts as "warm"?
  → At least 1 h at a heating point, including a hot meal.
- **Q-F3** Is there a 24 h cap, and a rule for working consecutive days?
  → 10 h per 24 h, and one rest day after 3 consecutive days.
- **Q-F4** What is the overdue-volunteer alert threshold, and who responds?
  → Expected return + 30 min, then the pair's point lead, then the services.
- **Q-F5** Can a volunteer refuse a task without penalty to their reliability score?
  → Yes. Refusal is not a "not done" result.

### F. Data, privacy, law
- **Q-P1** What is the legal basis for the volunteer registry and the needs registry (RODO)?
  → Flag it for a lawyer. Draft basis: consent for volunteers; vital interest or a public task for the needs registry.
- **Q-P2** What can a volunteer see about the people they visit?
  → Address, name, and needs category only. No diagnoses.
- **Q-P3** What happens to the data after the crisis?
  → Deleted or anonymised N days after stand-down. N to be decided.
- **Q-P4** How are USB sticks secured if a runner loses one?
  → Encrypted containers, with a passphrase held per point.

### G. Offline and sync
- **Q-S1** Data store?
  → SQLite file per point, plus an append-only event log for sync.
- **Q-S2** Conflict resolution between points?
  → Last-write-wins per field, *except* safety statuses: "not answering" or "unwell" beats "checked" until a newer check clears it.
- **Q-S3** What happens when the laptop is off?
  → Printed rosters and route sheets, re-entered on restart. Every screen must be printable.
- **Q-S4** What is the LLM used for?
  → Only phrasing the reasons, voice intake, and reading announcements. The coordinator must run fully without it.

### H. Success criteria
- **Q-K1** How do we know it works?
  → Proposed metrics: % of high-priority needs served in their window; volunteer hours over the cap (target 0); time from task opening to acceptance; % of proposals the human accepted unchanged.
- **Q-K2** How is it tested before a crisis?
  → A tabletop exercise with a synthetic city of 500 volunteers and 5,000 needs, run on battery only.

---

## 9. Decision Log (filled during the session)

| ID | Question | Decision | Rationale | Open risks |
|---|---|---|---|---|
| | | | | |

---

## 10. Out of scope for v1
- Any link to grid, water or telecom control systems (section H forbids it).
- Automatic assignment without human acceptance.
- Volunteer-facing apps beyond the optional Lilit sign-up and QR card (ticket 16); volunteers never check themselves in or accept tasks.
- Medical triage logic. Only routing to people with the right qualifications.
- Fuel procurement. The coordinator only *tracks* volunteer-held fuel and requests more from HQ.
