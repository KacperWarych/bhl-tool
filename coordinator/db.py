"""SQLite store for one aid point, with an append-only event log (Q-S1)."""
from __future__ import annotations

import json
import sqlite3
import uuid
from datetime import datetime
from typing import Optional

from .catalog import CATALOG

SCHEMA_VERSION = 14  # 2: task outcomes, refusals, lifecycle trigger (ticket 02)
#                     3: proposals.ranking, the recorded fallback ranking (ticket 03)
#                     4: check-ins, warm rests, check-outs, overdue alerts (ticket 04)
#                     5: shift pairs and address outcomes (ticket 05)
#                     6: task deadlines (ticket 06)
#                    12: paper re-entries and flagged limit breaches (ticket 14)
#                    13: staff-adopted check-interval policies (ticket 15)
#                    14: Lilit phone sign-ups waiting for staff completion (ticket 16)

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

-- Seeded only from coordinator.catalog. There is no code path that adds a
-- type, so excluded activities (spec §2.3) can never become a task type.
CREATE TABLE IF NOT EXISTS task_types (
    id          TEXT PRIMARY KEY,
    category    TEXT NOT NULL,
    name        TEXT NOT NULL,
    unit        TEXT NOT NULL,
    manual_only INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS volunteers (
    id                   TEXT PRIMARY KEY,
    name                 TEXT NOT NULL CHECK (length(trim(name)) > 0),
    contact              TEXT NOT NULL CHECK (length(trim(contact)) > 0),
    home_street          TEXT NOT NULL CHECK (length(trim(home_street)) > 0),
    home_building        TEXT NOT NULL DEFAULT '',
    home_stairwell       TEXT NOT NULL DEFAULT '',
    can_carry_20kg       INTEGER NOT NULL CHECK (can_carry_20kg IN (0, 1)),
    can_climb_10_floors  INTEGER NOT NULL CHECK (can_climb_10_floors IN (0, 1)),
    cold_tolerance_hours REAL NOT NULL CHECK (cold_tolerance_hours >= 0),
    availability         TEXT NOT NULL CHECK (json_array_length(availability) > 0),
    vetting              TEXT NOT NULL DEFAULT 'none'
        CHECK (vetting IN ('none', 'id_checked', 'vouched_by_org', 'background_checked')),
    languages            TEXT NOT NULL DEFAULT '[]',
    experience           TEXT NOT NULL DEFAULT '[]',
    own_resources        TEXT NOT NULL DEFAULT '{}',
    constraints          TEXT NOT NULL DEFAULT '',
    registered_at        TEXT NOT NULL,
    registered_by        TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS volunteer_skills (
    volunteer_id TEXT NOT NULL REFERENCES volunteers(id),
    skill        TEXT NOT NULL,
    verified     INTEGER NOT NULL DEFAULT 0 CHECK (verified IN (0, 1)),
    PRIMARY KEY (volunteer_id, skill)
);

CREATE TABLE IF NOT EXISTS task_instances (
    id                    TEXT PRIMARY KEY,
    type_id               TEXT NOT NULL REFERENCES task_types(id),
    status                TEXT NOT NULL,
    description           TEXT NOT NULL DEFAULT '',
    street                TEXT NOT NULL DEFAULT '',
    building              TEXT NOT NULL DEFAULT '',
    stairwell             TEXT NOT NULL DEFAULT '',
    site                  TEXT NOT NULL DEFAULT '',
    origin                TEXT NOT NULL DEFAULT '',
    destination           TEXT NOT NULL DEFAULT '',
    starts_at             TEXT NOT NULL,
    ends_at               TEXT NOT NULL,
    deadline              TEXT,
    assigned_volunteer_id TEXT REFERENCES volunteers(id),
    created_at            TEXT NOT NULL,
    created_by            TEXT NOT NULL,
    CHECK (ends_at > starts_at)
);

CREATE TABLE IF NOT EXISTS proposals (
    id           TEXT PRIMARY KEY,
    task_id      TEXT NOT NULL REFERENCES task_instances(id),
    generator    TEXT NOT NULL,
    requested_by TEXT NOT NULL,
    created_at   TEXT NOT NULL,
    candidates   TEXT NOT NULL,  -- JSON list of eligible volunteer ids, in rank order
    excluded     TEXT NOT NULL,  -- JSON {volunteer_id: [reasons]}
    ranking      TEXT NOT NULL DEFAULT '{}'  -- JSON from coordinator.ranking.rank (ticket 03)
);

CREATE TABLE IF NOT EXISTS assignments (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id      TEXT NOT NULL REFERENCES task_instances(id),
    volunteer_id TEXT NOT NULL REFERENCES volunteers(id),
    proposal_id  TEXT REFERENCES proposals(id),
    proposed_by  TEXT NOT NULL,
    accepted_by  TEXT NOT NULL CHECK (length(trim(accepted_by)) > 0),
    accepted_at  TEXT NOT NULL
);

-- Append-only event log: the audit trail and the unit of sync between points.
CREATE TABLE IF NOT EXISTS events (
    seq         INTEGER PRIMARY KEY AUTOINCREMENT,
    event_id    TEXT NOT NULL UNIQUE,
    point_id    TEXT NOT NULL,
    occurred_at TEXT NOT NULL,
    actor       TEXT NOT NULL CHECK (length(trim(actor)) > 0),
    type        TEXT NOT NULL,
    entity_type TEXT NOT NULL,
    entity_id   TEXT NOT NULL,
    payload     TEXT NOT NULL
);

CREATE TRIGGER IF NOT EXISTS events_no_update BEFORE UPDATE ON events
BEGIN SELECT RAISE(ABORT, 'events are append-only'); END;
CREATE TRIGGER IF NOT EXISTS events_no_delete BEFORE DELETE ON events
BEGIN SELECT RAISE(ABORT, 'events are append-only'); END;
CREATE TRIGGER IF NOT EXISTS assignments_no_update BEFORE UPDATE ON assignments
BEGIN SELECT RAISE(ABORT, 'assignments are append-only'); END;
CREATE TRIGGER IF NOT EXISTS assignments_no_delete BEFORE DELETE ON assignments
BEGIN SELECT RAISE(ABORT, 'assignments are append-only'); END;

-- Ticket 02: how each assignment closed. One row per assignment at most;
-- reliability = done / (done + not_done) over these rows (spec §4.3).
CREATE TABLE IF NOT EXISTS task_outcomes (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id       TEXT NOT NULL REFERENCES task_instances(id),
    assignment_id INTEGER NOT NULL UNIQUE REFERENCES assignments(id),
    volunteer_id  TEXT NOT NULL REFERENCES volunteers(id),
    outcome       TEXT NOT NULL CHECK (outcome IN ('done', 'not_done')),
    reason        TEXT NOT NULL DEFAULT '',
    closed_by     TEXT NOT NULL CHECK (length(trim(closed_by)) > 0),
    closed_at     TEXT NOT NULL,
    CHECK (outcome = 'done' OR length(trim(reason)) > 0)
);

-- Q-F5: a refusal is recorded separately and is never a 'not_done' result.
CREATE TABLE IF NOT EXISTS refusals (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id       TEXT NOT NULL REFERENCES task_instances(id),
    volunteer_id  TEXT NOT NULL REFERENCES volunteers(id),
    stage         TEXT NOT NULL CHECK (stage IN ('proposal', 'assignment')),
    proposal_id   TEXT REFERENCES proposals(id),
    assignment_id INTEGER REFERENCES assignments(id),
    reason        TEXT NOT NULL DEFAULT '',
    recorded_by   TEXT NOT NULL CHECK (length(trim(recorded_by)) > 0),
    recorded_at   TEXT NOT NULL
);

CREATE TRIGGER IF NOT EXISTS task_outcomes_no_update BEFORE UPDATE ON task_outcomes
BEGIN SELECT RAISE(ABORT, 'task outcomes are append-only'); END;
CREATE TRIGGER IF NOT EXISTS task_outcomes_no_delete BEFORE DELETE ON task_outcomes
BEGIN SELECT RAISE(ABORT, 'task outcomes are append-only'); END;
CREATE TRIGGER IF NOT EXISTS refusals_no_update BEFORE UPDATE ON refusals
BEGIN SELECT RAISE(ABORT, 'refusals are append-only'); END;
CREATE TRIGGER IF NOT EXISTS refusals_no_delete BEFORE DELETE ON refusals
BEGIN SELECT RAISE(ABORT, 'refusals are append-only'); END;

-- Ticket 04: fatigue and safety. All four tables are append-only facts.
-- Shift check-in: the volunteer's 1-5 energy self-report (spec §4.2, §5.4).
CREATE TABLE IF NOT EXISTS checkins (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    volunteer_id  TEXT NOT NULL REFERENCES volunteers(id),
    checked_in_at TEXT NOT NULL,
    energy        INTEGER NOT NULL CHECK (energy BETWEEN 1 AND 5),
    recorded_by   TEXT NOT NULL CHECK (length(trim(recorded_by)) > 0)
);

-- Warm rest at a heating point (Q-F2). It ends a cold shift only when it
-- lasted at least 1 h and included a hot meal.
CREATE TABLE IF NOT EXISTS rests (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    volunteer_id TEXT NOT NULL REFERENCES volunteers(id),
    started_at   TEXT NOT NULL,
    ended_at     TEXT NOT NULL,
    site         TEXT NOT NULL CHECK (length(trim(site)) > 0),
    hot_meal     INTEGER NOT NULL CHECK (hot_meal IN (0, 1)),
    recorded_by  TEXT NOT NULL CHECK (length(trim(recorded_by)) > 0),
    recorded_at  TEXT NOT NULL,
    CHECK (ended_at > started_at)
);

-- Check-out for a task (the volunteer leaves) with the expected return.
-- The return is the task's confirmation (task_outcomes.closed_at).
CREATE TABLE IF NOT EXISTS checkouts (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    assignment_id      INTEGER NOT NULL UNIQUE REFERENCES assignments(id),
    task_id            TEXT NOT NULL REFERENCES task_instances(id),
    volunteer_id       TEXT NOT NULL REFERENCES volunteers(id),
    checked_out_at     TEXT NOT NULL,
    expected_return_at TEXT NOT NULL,
    recorded_by        TEXT NOT NULL CHECK (length(trim(recorded_by)) > 0),
    CHECK (expected_return_at > checked_out_at)
);

-- Overdue volunteer alerts (Q-F4): point lead first, then emergency services.
CREATE TABLE IF NOT EXISTS alerts (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    assignment_id INTEGER NOT NULL REFERENCES assignments(id),
    task_id       TEXT NOT NULL REFERENCES task_instances(id),
    volunteer_id  TEXT NOT NULL REFERENCES volunteers(id),
    level         TEXT NOT NULL CHECK (level IN ('point_lead', 'emergency_services')),
    due_at        TEXT NOT NULL,
    raised_at     TEXT NOT NULL,
    UNIQUE (assignment_id, level)
);

CREATE TRIGGER IF NOT EXISTS checkins_no_update BEFORE UPDATE ON checkins
BEGIN SELECT RAISE(ABORT, 'check-ins are append-only'); END;
CREATE TRIGGER IF NOT EXISTS checkins_no_delete BEFORE DELETE ON checkins
BEGIN SELECT RAISE(ABORT, 'check-ins are append-only'); END;
CREATE TRIGGER IF NOT EXISTS rests_no_update BEFORE UPDATE ON rests
BEGIN SELECT RAISE(ABORT, 'rests are append-only'); END;
CREATE TRIGGER IF NOT EXISTS rests_no_delete BEFORE DELETE ON rests
BEGIN SELECT RAISE(ABORT, 'rests are append-only'); END;
CREATE TRIGGER IF NOT EXISTS checkouts_no_update BEFORE UPDATE ON checkouts
BEGIN SELECT RAISE(ABORT, 'check-outs are append-only'); END;
CREATE TRIGGER IF NOT EXISTS checkouts_no_delete BEFORE DELETE ON checkouts
BEGIN SELECT RAISE(ABORT, 'check-outs are append-only'); END;
CREATE TRIGGER IF NOT EXISTS alerts_no_update BEFORE UPDATE ON alerts
BEGIN SELECT RAISE(ABORT, 'alerts are append-only'); END;
CREATE TRIGGER IF NOT EXISTS alerts_no_delete BEFORE DELETE ON alerts
BEGIN SELECT RAISE(ABORT, 'alerts are append-only'); END;

-- Lifecycle guard (spec §6): new tasks start open, and status only moves
-- along TASK_TRANSITIONS below, whatever writes the row.
CREATE TRIGGER IF NOT EXISTS task_status_initial BEFORE INSERT ON task_instances
WHEN NEW.status != 'open'
BEGIN SELECT RAISE(ABORT, 'a new task must start open'); END;
CREATE TRIGGER IF NOT EXISTS task_status_transition BEFORE UPDATE OF status ON task_instances
WHEN NEW.status != OLD.status AND (OLD.status || '>' || NEW.status) NOT IN (__TRANSITIONS__)
BEGIN SELECT RAISE(ABORT, 'invalid task status transition'); END;
"""

# Ticket 05: immutable shift membership and assignment groups.
SCHEMA += """
CREATE TABLE IF NOT EXISTS shift_pairs (
 id INTEGER PRIMARY KEY, first_id TEXT NOT NULL REFERENCES volunteers(id),
 second_id TEXT NOT NULL REFERENCES volunteers(id), starts_at TEXT NOT NULL,
 ends_at TEXT NOT NULL, actor TEXT NOT NULL,
 CHECK(first_id != second_id), CHECK(ends_at > starts_at));
CREATE TABLE IF NOT EXISTS pair_ends (
 pair_id INTEGER PRIMARY KEY REFERENCES shift_pairs(id), at TEXT NOT NULL, actor TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS assignment_pairs (
 lead_id INTEGER PRIMARY KEY REFERENCES assignments(id),
 partner_id INTEGER UNIQUE NOT NULL REFERENCES assignments(id),
 pair_id INTEGER NOT NULL REFERENCES shift_pairs(id));
CREATE TABLE IF NOT EXISTS volunteer_returns (
 assignment_id INTEGER PRIMARY KEY REFERENCES assignments(id), at TEXT NOT NULL, actor TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS round_addresses (
 id INTEGER PRIMARY KEY, task_id TEXT NOT NULL REFERENCES task_instances(id),
 address TEXT NOT NULL, priority INTEGER NOT NULL, last_checked_at TEXT);
CREATE TABLE IF NOT EXISTS address_outcomes (
 id INTEGER PRIMARY KEY, address_id INTEGER NOT NULL REFERENCES round_addresses(id),
 outcome TEXT NOT NULL CHECK(outcome IN ('done','not_done')), reason TEXT NOT NULL,
 at TEXT NOT NULL, actor TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS pair_escalations (
 id INTEGER PRIMARY KEY, task_id TEXT NOT NULL REFERENCES task_instances(id),
 address_id INTEGER REFERENCES round_addresses(id), at TEXT NOT NULL, actor TEXT NOT NULL);
"""
for _table in ('shift_pairs', 'pair_ends', 'assignment_pairs', 'volunteer_returns',
               'round_addresses', 'address_outcomes', 'pair_escalations'):
    for _operation in ('UPDATE', 'DELETE'):
        SCHEMA += (f"CREATE TRIGGER IF NOT EXISTS {_table}_no_{_operation.lower()} "
                   f"BEFORE {_operation} ON {_table} BEGIN "
                   f"SELECT RAISE(ABORT, '{_table} is append-only'); END;\n")

# Ticket 07: minimal registry, immutable visits and emergency relay decisions.
SCHEMA += """
CREATE TABLE IF NOT EXISTS needs (
 id TEXT PRIMARY KEY, name TEXT NOT NULL, address TEXT NOT NULL,
 category TEXT NOT NULL CHECK(category IN ('welfare_check','water','food','warmth','transport','care_support')),
 health TEXT NOT NULL CHECK(health IN ('none','vulnerable','dependent')),
 age INTEGER NOT NULL CHECK(age BETWEEN 0 AND 130),
 floor INTEGER NOT NULL CHECK(floor BETWEEN 0 AND 100),
 living_alone INTEGER NOT NULL CHECK(living_alone IN (0,1)),
 check_type TEXT NOT NULL CHECK(check_type IN ('SEN-1','SEN-2')),
 last_checked_at TEXT, created_at TEXT NOT NULL, actor TEXT NOT NULL,
 priority INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS need_visits (
 id INTEGER PRIMARY KEY, need_id TEXT NOT NULL REFERENCES needs(id),
 result TEXT NOT NULL CHECK(result IN ('checked','no_answer','person_unwell','beyond_competence')),
 at TEXT NOT NULL, actor TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS needs_escalations (
 id INTEGER PRIMARY KEY, need_id TEXT REFERENCES needs(id),
 task_id TEXT REFERENCES task_instances(id), address_id INTEGER REFERENCES round_addresses(id),
 reason TEXT NOT NULL, at TEXT NOT NULL, actor TEXT NOT NULL, dedupe_key TEXT NOT NULL UNIQUE,
 CHECK(need_id IS NOT NULL OR task_id IS NOT NULL));
CREATE TABLE IF NOT EXISTS escalation_resolutions (
 escalation_id INTEGER PRIMARY KEY REFERENCES needs_escalations(id),
 at TEXT NOT NULL, actor TEXT NOT NULL, confirmation TEXT NOT NULL CHECK(length(trim(confirmation))>0));
CREATE INDEX IF NOT EXISTS need_visits_need ON need_visits(need_id,id);
"""
for _table in ('needs', 'need_visits', 'needs_escalations', 'escalation_resolutions'):
    for _operation in ('UPDATE', 'DELETE'):
        SCHEMA += (f"CREATE TRIGGER IF NOT EXISTS {_table}_no_{_operation.lower()} "
                   f"BEFORE {_operation} ON {_table} BEGIN "
                   f"SELECT RAISE(ABORT, '{_table} is append-only'); END;\n")

# Ticket 08: signed holdings, immutable reservations, consumption and HQ relay requests.
SCHEMA += """
CREATE TABLE IF NOT EXISTS fuel_entries (
 id INTEGER PRIMARY KEY, account TEXT NOT NULL, delta_ml INTEGER NOT NULL,
 at TEXT NOT NULL, actor TEXT NOT NULL CHECK(length(trim(actor))>0), reason TEXT NOT NULL);
CREATE UNIQUE INDEX IF NOT EXISTS fuel_intake_once ON fuel_entries(account) WHERE reason='intake';
CREATE TABLE IF NOT EXISTS fuel_reservations (
 id INTEGER PRIMARY KEY, assignment_id INTEGER NOT NULL REFERENCES assignments(id),
 account TEXT NOT NULL, amount_ml INTEGER NOT NULL CHECK(amount_ml>0), UNIQUE(assignment_id,account));
CREATE TABLE IF NOT EXISTS fuel_settlements (
 reservation_id INTEGER PRIMARY KEY REFERENCES fuel_reservations(id),
 used_ml INTEGER NOT NULL CHECK(used_ml>=0), at TEXT NOT NULL, actor TEXT NOT NULL,
 task_id TEXT NOT NULL REFERENCES task_instances(id));
CREATE TABLE IF NOT EXISTS fuel_requests (
 id INTEGER PRIMARY KEY, task_id TEXT NOT NULL REFERENCES task_instances(id),
 shortage_ml INTEGER NOT NULL CHECK(shortage_ml>0), at TEXT NOT NULL, actor TEXT NOT NULL,
 dedupe_key TEXT NOT NULL UNIQUE);
"""
for _table in ('fuel_entries', 'fuel_reservations', 'fuel_settlements', 'fuel_requests'):
    for _operation in ('UPDATE', 'DELETE'):
        SCHEMA += (f"CREATE TRIGGER IF NOT EXISTS {_table}_no_{_operation.lower()} "
                   f"BEFORE {_operation} ON {_table} BEGIN "
                   f"SELECT RAISE(ABORT, '{_table} is append-only'); END;\n")

# Ticket 10: immutable source revisions, exact sections and a local inverted index.
SCHEMA += """
CREATE TABLE IF NOT EXISTS procedure_documents (
 id INTEGER PRIMARY KEY, document_id TEXT NOT NULL, title TEXT NOT NULL,
 sha256 TEXT NOT NULL, actor TEXT NOT NULL, at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS procedure_sections (
 id INTEGER PRIMARY KEY, revision_id INTEGER NOT NULL REFERENCES procedure_documents(id),
 section TEXT NOT NULL, quote TEXT NOT NULL, UNIQUE(revision_id,section));
CREATE TABLE IF NOT EXISTS procedure_terms (
 term TEXT NOT NULL, section_id INTEGER NOT NULL REFERENCES procedure_sections(id),
 PRIMARY KEY(term,section_id));
"""
for _table in ('procedure_documents', 'procedure_sections', 'procedure_terms'):
    for _operation in ('UPDATE', 'DELETE'):
        SCHEMA += (f"CREATE TRIGGER IF NOT EXISTS {_table}_no_{_operation.lower()} "
                   f"BEFORE {_operation} ON {_table} BEGIN "
                   f"SELECT RAISE(ABORT, '{_table} is append-only'); END;\n")

# Allowed status changes (spec §6: open → proposed → assigned → in_progress →
# done | not_done(reason) → requeued). The extra edges are:
#   proposed → open      a re-check found no eligible candidate
#   open → assigned      an OTHER task assigned by hand (Q-T1)
#   assigned → open      the volunteer refused after acceptance (Q-F5)
#   not_done → open      the task is requeued, keeping its queue age
#   open/proposed → withdrawn   nobody took it before its time block started; staff
#                        withdraw it with a reason and plan the work again (ticket 15)
# done and withdrawn are final.
TASK_TRANSITIONS = (
    ("open", "proposed"), ("open", "assigned"),
    ("proposed", "open"), ("proposed", "assigned"),
    ("assigned", "in_progress"), ("assigned", "open"),
    ("in_progress", "done"), ("in_progress", "not_done"),
    ("not_done", "open"),
    ("open", "withdrawn"), ("proposed", "withdrawn"),
)
TASK_STATUSES = ("open", "proposed", "assigned", "in_progress", "done", "not_done", "withdrawn")
SCHEMA = SCHEMA.replace("__TRANSITIONS__", ", ".join(f"'{a}>{b}'" for a, b in TASK_TRANSITIONS))


# Ticket 12: immutable voice drafts and one human confirmation per intake.
SCHEMA += """
CREATE TABLE IF NOT EXISTS voice_intakes (
    id TEXT PRIMARY KEY, actor TEXT NOT NULL, created_at TEXT NOT NULL,
    transcript TEXT NOT NULL, fields TEXT NOT NULL, backend TEXT NOT NULL,
    audio_seconds REAL NOT NULL, processing_seconds REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS voice_confirmations (
    intake_id TEXT PRIMARY KEY REFERENCES voice_intakes(id),
    volunteer_id TEXT NOT NULL UNIQUE REFERENCES volunteers(id),
    actor TEXT NOT NULL, confirmed_at TEXT NOT NULL
);
"""
for _table in ('voice_intakes', 'voice_confirmations'):
    for _operation in ('UPDATE', 'DELETE'):
        SCHEMA += (f"CREATE TRIGGER IF NOT EXISTS {_table}_no_{_operation.lower()} "
                   f"BEFORE {_operation} ON {_table} BEGIN "
                   f"SELECT RAISE(ABORT, '{_table} is append-only'); END;\n")


# Ticket 14: confirmations re-entered from paper, and the limit breaches they reveal.
SCHEMA += """
CREATE TABLE IF NOT EXISTS paper_reentries (
    id INTEGER PRIMARY KEY, task_id TEXT NOT NULL REFERENCES task_instances(id),
    assignment_id INTEGER NOT NULL UNIQUE REFERENCES assignments(id),
    outcome TEXT NOT NULL CHECK (outcome IN ('done', 'not_done')), reason TEXT NOT NULL,
    checked_out_at TEXT NOT NULL, returned_at TEXT NOT NULL, paper_ref TEXT NOT NULL,
    entered_by TEXT NOT NULL CHECK (length(trim(entered_by)) > 0), entered_at TEXT NOT NULL,
    CHECK (returned_at > checked_out_at)
);
CREATE TABLE IF NOT EXISTS paper_breaches (
    id INTEGER PRIMARY KEY, reentry_id INTEGER NOT NULL REFERENCES paper_reentries(id),
    task_id TEXT NOT NULL REFERENCES task_instances(id), volunteer_id TEXT REFERENCES volunteers(id),
    rule TEXT NOT NULL, detail TEXT NOT NULL
);
"""
for _table in ('paper_reentries', 'paper_breaches'):
    for _operation in ('UPDATE', 'DELETE'):
        SCHEMA += (f"CREATE TRIGGER IF NOT EXISTS {_table}_no_{_operation.lower()} "
                   f"BEFORE {_operation} ON {_table} BEGIN "
                   f"SELECT RAISE(ABORT, '{_table} is append-only'); END;\n")

# Ticket 15: check intervals a named staff member adopted from the scale report.
SCHEMA += """
CREATE TABLE IF NOT EXISTS check_policies (
    id INTEGER PRIMARY KEY, tiers TEXT NOT NULL, dropped_types TEXT NOT NULL, note TEXT NOT NULL,
    adopted_by TEXT NOT NULL CHECK (length(trim(adopted_by)) > 0), adopted_at TEXT NOT NULL
);
"""
for _operation in ('UPDATE', 'DELETE'):
    SCHEMA += (f"CREATE TRIGGER IF NOT EXISTS check_policies_no_{_operation.lower()} "
               f"BEFORE {_operation} ON check_policies BEGIN "
               f"SELECT RAISE(ABORT, 'check_policies is append-only'); END;\n")


# Ticket 16: Lilit phone sign-ups and QR scans. A row without volunteer_id is
# an incomplete sign-up: it is not a volunteer and can never be proposed.
# lilit_id is the app's global UUID, so sync merges one person across points.
SCHEMA += """
CREATE TABLE IF NOT EXISTS lilit_intakes (
    lilit_id     TEXT PRIMARY KEY CHECK (length(lilit_id) BETWEEN 8 AND 64),
    source       TEXT NOT NULL CHECK (source IN ('app', 'qr')),
    profile      TEXT NOT NULL,
    received_at  TEXT NOT NULL,
    updated_at   TEXT NOT NULL,
    volunteer_id TEXT UNIQUE REFERENCES volunteers(id),
    completed_by TEXT,
    completed_at TEXT
);
"""

def connect(path: str) -> sqlite3.Connection:
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.create_function("bhl_capture", 0, lambda: 1)
    conn.create_function("bhl_now", 0, lambda: datetime.now().isoformat(timespec="seconds"))
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL" if path != ":memory:" else "PRAGMA journal_mode = MEMORY")
    return conn


def init_schema(conn: sqlite3.Connection, point_id: str, point_name: str) -> None:
    with conn:
        conn.executescript(SCHEMA)
        existing = get_meta(conn, "point_id")
        if existing and existing != point_id:
            raise ValueError(f"database belongs to point {existing}, not {point_id}")
        conn.execute("INSERT OR IGNORE INTO meta VALUES ('point_id', ?)", (point_id,))
        conn.execute("INSERT OR IGNORE INTO meta VALUES ('point_name', ?)", (point_name,))
        _upgrade_columns(conn)
        from .sync import install
        install(conn)
        conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
        conn.executemany(
            "INSERT OR REPLACE INTO task_types VALUES (?, ?, ?, ?, ?)",
            [(t.id, t.category, t.name, t.unit, int(t.manual_only)) for t in CATALOG.values()])


def upgrade(conn: sqlite3.Connection) -> None:
    """Bring a point file created by an older version up to SCHEMA_VERSION.

    Every statement in SCHEMA is IF NOT EXISTS, so re-running it only adds
    what is missing and never touches existing rows.
    """
    if conn.execute("PRAGMA user_version").fetchone()[0] >= SCHEMA_VERSION:
        return
    with conn:
        # The lifecycle trigger is CREATE IF NOT EXISTS; replace it so older files
        # gain new edges (ticket 15: withdrawn).
        conn.execute("DROP TRIGGER IF EXISTS task_status_transition")
        conn.executescript(SCHEMA)
        _upgrade_columns(conn)
        from .sync import install
        install(conn)
        conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")


def _upgrade_columns(conn: sqlite3.Connection) -> None:
    cols = {r[1] for r in conn.execute("PRAGMA table_info(task_instances)")}
    if 'route_fuel_ml' not in cols:
        conn.execute("ALTER TABLE task_instances ADD COLUMN route_fuel_ml INTEGER CHECK(route_fuel_ml>0)")
        conn.execute("ALTER TABLE task_instances ADD COLUMN reserve_fuel_ml INTEGER NOT NULL DEFAULT 2000 CHECK(reserve_fuel_ml>0)")
    # Import old intake declarations once, preserving reservations on every reopen.
    for row in conn.execute("SELECT id, own_resources, registered_at, registered_by FROM volunteers").fetchall():
        value = json.loads(row['own_resources']).get('fuel_litres')
        if isinstance(value, (int, float)) and not isinstance(value, bool) and 0 <= value <= 1000000:
            cur = conn.execute("INSERT OR IGNORE INTO fuel_entries(account,delta_ml,at,actor,reason) VALUES (?,?,?,?,'intake')",
                               (row['id'], round(value*1000), row['registered_at'], row['registered_by']))
            if cur.rowcount:
                append_event(conn, point_id=get_meta(conn, 'point_id'), at=row['registered_at'],
                             actor=row['registered_by'], type='fuel.imported', entity_type='fuel', entity_id=row['id'],
                             payload={'intake_ml': round(value*1000), 'source': 'legacy registration'})
    cols = {r[1] for r in conn.execute("PRAGMA table_info(round_addresses)")}
    if "need_id" not in cols:
        conn.execute("ALTER TABLE round_addresses ADD COLUMN need_id TEXT REFERENCES needs(id)")
    # CREATE TABLE IF NOT EXISTS leaves old tables untouched. This also runs
    # on init, so re-initialising an existing point cannot stamp it upgraded
    # while leaving its columns missing.
    cols = {r[1] for r in conn.execute("PRAGMA table_info(proposals)")}
    if "ranking" not in cols:
        conn.execute("ALTER TABLE proposals ADD COLUMN ranking TEXT NOT NULL DEFAULT '{}'")
    cols = {r[1] for r in conn.execute("PRAGMA table_info(task_instances)")}
    if "deadline" not in cols:
        conn.execute("ALTER TABLE task_instances ADD COLUMN deadline TEXT")


def is_initialized(conn: sqlite3.Connection) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='meta'").fetchone()
    return bool(row) and get_meta(conn, "point_id") is not None


def get_meta(conn: sqlite3.Connection, key: str) -> Optional[str]:
    row = conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else None


def append_event(conn: sqlite3.Connection, *, point_id: str, at: str, actor: str,
                 type: str, entity_type: str, entity_id: str, payload: dict) -> str:
    event_id = str(uuid.uuid4())
    conn.execute(
        "INSERT INTO events (event_id, point_id, occurred_at, actor, type, entity_type,"
        " entity_id, payload) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (event_id, point_id, at, actor, type, entity_type, entity_id,
         json.dumps(payload, sort_keys=True, ensure_ascii=False)))
    return event_id


def next_id(conn: sqlite3.Connection, table: str, prefix: str) -> str:
    """Readable ids, unique across points because they carry the point id."""
    point_id = get_meta(conn, "point_id")
    stem = f"{point_id}-{prefix}"
    n = conn.execute(f"SELECT COUNT(*) FROM {table} WHERE id LIKE ?", (stem + "%",)).fetchone()[0]
    return f"{stem}{n + 1:04d}"
