"""Local web UI for staff at the aid point. Stdlib WSGI only, no assets fetched.

Every page is plain HTML so it can be printed (Q-S3). All writes go through
coordinator.service, so the web UI enforces exactly the same rules as the CLI.
"""
from __future__ import annotations

import json
import sqlite3
import base64
import binascii
from pathlib import Path
from datetime import datetime
from html import escape
from http.cookies import SimpleCookie
from typing import Callable, Dict, List
from urllib.parse import parse_qs, quote, unquote

from . import db
from .catalog import CATALOG, SKILLS, VETTING_LEVELS
from .safety import ExcludedTaskError
from .pairs import needs_pair
from .needs import CATEGORIES, HEALTH_LEVELS, VISIT_RESULTS
from .service import Coordinator, CoordinatorError
from .pulpit import SCREEN_STYLE, SIMPLE_STYLE, dashboard_page, simplify

STYLE = """body{font-family:system-ui,sans-serif;max-width:1000px;margin:1em auto;padding:0 1em}
table{border-collapse:collapse;width:100%}td,th{border:1px solid #999;padding:4px;text-align:left;vertical-align:top}
.err{background:#fdd;border:2px solid #a00;padding:.5em}.ok{background:#dfd;padding:.5em}
fieldset{margin:.5em 0}label{display:inline-block;margin:2px 8px 2px 0}nav a{margin-right:1em}
.write{min-width:6em;height:1.6em}.box{border:1px solid #999;padding:.5em;margin:.5em 0}
@media print{nav,form,button,.noprint{display:none!important}
*{color:#000!important;background:#fff!important;box-shadow:none!important}
body{max-width:none;margin:0;padding:0;font:11pt/1.35 Georgia,'Times New Roman',serif}
td,th{border:1px solid #000}th{font-weight:bold;border-bottom:2px solid #000}
.err{border:2px solid #000;font-weight:bold}.ok,.box{border:1px solid #000}a{text-decoration:none}
tr,.box{page-break-inside:avoid}h1,h2{page-break-after:avoid}.write{height:2.2em}}"""
# Lilit colours on screen only (coordinator/pulpit.py); print rules below stay untouched.
STYLE = STYLE.replace('@media print', SCREEN_STYLE + SIMPLE_STYLE + '\n@media print', 1)
# Ticket 14: every page prints in black and white. Nothing relies on colour alone:
# alerts carry a heavy border and bold text, and write-in cells stay empty and tall.


class Response:
    def __init__(self, body: str = "", status: str = "200 OK", headers=None):
        self.body, self.status, self.headers = body, status, list(headers or [])


def _e(value) -> str:
    return escape("" if value is None else str(value))


def page(title: str, body: str, c: Coordinator = None, error: str = "") -> str:
    point = f"{_e(c.point_name)} ({_e(c.point_id)})" if c else ""
    alerts = c.active_alerts() if c else []
    alert_html = "".join(f"<p class='err' role='alert'>Overdue: {_e(a['volunteer_id'])} "
                         f"{_e(a['task_id'])} — {_e(a['recipient'])}. "
                         "Staff must relay by radio or phone.</p>" for a in alerts)
    err = f'<p class="err" role="alert">{_e(error)}</p>' if error else ""
    return (f"<!doctype html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'><title>{_e(title)}</title>"
            f"<style>{STYLE}</style></head><body><nav><strong>Lilit · coordinator</strong> {point} "
            "<a href='/'>Dashboard</a><a href='/tasks'>Tasks</a><a href='/queue'>Queue</a><a href='/volunteers'>Volunteers</a><a href='/lilit'>Lilit check-in</a><a href='/needs'>Needs registry</a><a href='/agent'>Coordinator chat</a><a href='/procedures'>Procedures</a><a href='/fuel'>Fuel ledger</a><a href='/voice'>Voice and announcements</a><a href='/sync'>Point sync</a><a href='/paper'>Paper fallback</a><a href='/audit'>Audit log</a>"
            f"</nav><h1>{_e(title)}</h1>{err}{alert_html}{simplify(title, body)}</body></html>")


def staff_field(staff: str) -> str:
    if staff:  # name already given on this laptop: keep it for the audit log, do not ask again on every row
        return f"<input type='hidden' name='actor' value='{_e(staff)}'>"
    return (f"<p><label>Your name (staff, recorded in the audit log) "
            f"<input name='actor' required value='{_e(staff)}'></label></p>")


def redirect(location: str, staff: str = "") -> Response:
    headers = [("Location", location)]
    if staff:
        headers.append(("Set-Cookie", f"staff={quote(staff)}; Path=/; SameSite=Strict"))
    return Response("", "303 See Other", headers)


# -- volunteers ---------------------------------------------------------------
def fatigue_controls(c: Coordinator, vid: str, staff: str) -> str:
    f = c.fatigue_status(vid)
    energy = f["energy"] if f["energy"] is not None else "unknown; check in"
    status = (f"Energy: {_e(energy)}; worked in last 24 h: {f['hours_worked_24h']:g} h; "
              f"cold today: {f['hours_in_cold_today']:g} h; heavy tasks today: {f['heavy_tasks_today']}. "
              f"Last warm rest: {_e(f['last_warm_rest_at'] or 'none recorded')}.")
    pending = c.pending_return(vid)
    safety = (f"<p class='err'>Pair broken: stop round and return to point.</p>"
              f"<form method='post' action='/volunteers/{_e(vid)}/return'>{staff_field(staff)}"
              "<button>Confirm volunteer returned</button></form>") if pending else ''
    return (safety + f"<form method='post' action='/volunteers/{_e(vid)}/light'>{staff_field(staff)}"
            "<label>Torch <select name='torch'><option>no</option><option>yes</option></select></label>"
            "<label>Charged phone <select name='charged_phone'><option>no</option><option>yes</option></select></label>"
            "<button>Record current light resources</button></form>"
            f"<p>{status}</p><form method='post' action='/volunteers/{_e(vid)}/check-in'>"
            f"{staff_field(staff)}<label>Energy self-report (1–5) "
            "<input name='energy' type='number' min='1' max='5' required></label>"
            "<label>Fuel now (litres, optional) <input name='fuel_litres' type='number' min='0' step='0.001'></label>"
            "<button>Check in</button></form>"
            f"<form method='post' action='/volunteers/{_e(vid)}/rest'>{staff_field(staff)}"
            "<label>Rest start <input type='datetime-local' name='started_at' required></label>"
            "<label>Rest end <input type='datetime-local' name='ended_at' required></label>"
            "<label>Heating point <input name='site' required></label>"
            "<label>Hot meal <select name='hot_meal'><option>yes</option><option>no</option></select></label>"
            "<button>Record completed rest</button></form>")


def registration_fields(form: Dict[str, List[str]], suggested=()) -> str:
    """The registration fieldsets, shared by /volunteers and Lilit completion (ticket 16)."""
    val = lambda k: _e((form.get(k) or [""])[0])
    skill_boxes = "".join(
        f"<label><input type='checkbox' name='skills' value='{s}'"
        f"{' checked' if s in form.get('skills', []) else ''}> {s}"
        f"{' <mark>model suggestion</mark>' if s in suggested else ''}</label>" for s in SKILLS)
    verified_boxes = "".join(
        f"<label><input type='checkbox' name='verified_skills' value='{s}'"
        f"{' checked' if s in form.get('verified_skills', []) else ''}> {s}</label>" for s in SKILLS)
    yn = lambda k: "".join(
        f"<label><input type='radio' name='{k}' value='{o}' required"
        f"{' checked' if (form.get(k) or [''])[0] == o else ''}> {o}</label>" for o in ("yes", "no"))
    vetting = "".join(f"<option{' selected' if (form.get('vetting') or ['none'])[0] == l else ''}>{l}</option>"
                      for l in VETTING_LEVELS)
    return f"""<fieldset><legend>Required</legend>
<p><label>Name <input name="name" required value="{val('name')}"></label>
<label>Contact <input name="contact" required value="{val('contact')}"></label></p>
<p>Home location: <label>street <input name="home_street" required value="{val('home_street')}"></label>
<label>building <input name="home_building" size="5" value="{val('home_building')}"></label>
<label>stairwell <input name="home_stairwell" size="3" value="{val('home_stairwell')}"></label></p>
<p>Skills: {skill_boxes}<br><label><input type="checkbox" name="no_skills" value="1"
{' checked' if form.get('no_skills') else ''}> none of these</label></p>
<p>Physical capacity (self-declared): can carry 20 kg {yn('can_carry_20kg')}
can climb 10 floors {yn('can_climb_10_floors')}
<label>hours in the cold <input name="cold_tolerance_hours" type="number" step="0.5" min="0" required
value="{val('cold_tolerance_hours')}"></label></p>
<p><label>Availability (daily windows, comma separated) <input name="availability" required
placeholder="08:00-12:00, 18:00-22:00" value="{val('availability')}"></label></p></fieldset>
<fieldset><legend>Optional</legend>
<p>Verified against a document: {verified_boxes}</p>
<p><label>Vetting <select name="vetting">{vetting}</select></label>
<label>Languages <input name="languages" value="{val('languages')}"></label>
<label>Experience tags <input name="experience" value="{val('experience')}"></label></p>
<p><label><input type="checkbox" name="car" value="1"{' checked' if form.get('car') else ''}> has a car</label>
<label><input type="checkbox" name="bike" value="1"{' checked' if form.get('bike') else ''}> has a bike</label>
<label>fuel litres <input name="fuel_litres" type="number" step="0.5" min="0" value="{val('fuel_litres')}"></label>
<label>Constraints <input name="constraints" value="{val('constraints')}"></label></p></fieldset>
"""


def volunteers_page(c: Coordinator, staff: str, error: str = "", form: Dict[str, List[str]] = None) -> str:
    form = form or {}
    val = lambda k: _e((form.get(k) or [""])[0])
    rows = "".join(
        f"<tr><td>{_e(v.id)}</td><td>{_e(v.name)}</td><td>{_e(v.contact)}</td>"
        f"<td>{_e(' '.join(filter(None, [v.home_street, v.home_building, v.home_stairwell])))}</td>"
        f"<td>{_e(', '.join(s + (' (verified)' if ok else '') for s, ok in sorted(v.skills.items())) or '-')}</td>"
        f"<td>{_e(v.vetting)}</td><td>{_e(', '.join(v.availability))}</td>"
        f"<td>{_e(reliability_text(c.reliability(v.id)))}</td>"
        f"<td>{fatigue_controls(c, v.id, staff)}</td></tr>"
        for v in c.list_volunteers())
    body = f"""
<table><tr><th>ID</th><th>Name</th><th>Contact</th><th>Home</th><th>Skills</th><th>Vetting</th><th>Availability</th><th>Reliability (done ÷ closed)</th><th>Fatigue and safety</th></tr>{rows}</table>
<h2>Register a volunteer</h2>
<form method="post" action="/volunteers">{staff_field(staff)}
{registration_fields(form)}<button>Register</button></form>"""
    if form.get('voice_intake_id'):
        draft_id = val('voice_intake_id')
        body = body.replace('<button>Register</button>',
            f"<input type='hidden' name='voice_intake_id' value='{draft_id}'>"
            "<p><label><input type='checkbox' name='voice_confirmed' value='yes' required>"
            "I checked every field with the volunteer and confirm saving.</label></p>"
            "<button>Confirm and register</button>")
        try:
            draft = c.get_voice_draft((form['voice_intake_id'])[0])
        except CoordinatorError:
            return page('Voice intake error', "<a href='/voice'>Start a new intake</a>", c, error)
        body = ("<p>Review and correct the draft below. Nothing has been registered. "
                "Spoken qualifications are self-declared; verify documents separately.</p>"
                f"<p>Source: {_e(draft['backend'])}; recording {draft['audio_seconds']:g} s; "
                f"processing {draft['processing_seconds']:g} s.</p>"
                f"<details open><summary>Transcript</summary><p>{_e(draft['transcript'])}</p></details>" + body)
    return page("Volunteers", body, c, error)


def reliability_text(r: dict) -> str:
    refusals = f"; {r['refusals']} refusal(s), not counted"
    if r["reliability"] is None:
        return "no closed tasks" + refusals
    return f"{r['reliability']:.0%} ({r['done']}/{r['closed']}){refusals}"


def register_volunteer(c: Coordinator, form: Dict[str, List[str]]) -> str:
    one = lambda k: (form.get(k) or [""])[0]
    return c.register_volunteer(
        one("actor"), voice_intake_id=one("voice_intake_id"),
        voice_confirmed=one("voice_confirmed") == "yes", **registration_kwargs(form))


def registration_kwargs(form: Dict[str, List[str]]) -> dict:
    one = lambda k: (form.get(k) or [""])[0]
    csv = lambda k: [s.strip() for s in one(k).split(",") if s.strip()]
    skills = form.get("skills", [])
    if not skills and not form.get("no_skills"):
        raise CoordinatorError("skills are required: tick the skills, or 'none of these'")
    resources = {}
    for key in ("car", "bike"):
        if form.get(key):
            resources[key] = True
    if one("fuel_litres"):
        try:
            resources["fuel_litres"] = float(one("fuel_litres"))
        except ValueError:
            raise CoordinatorError("fuel litres must be a number")
    return dict(
        name=one("name"), contact=one("contact"), home_street=one("home_street"),
        home_building=one("home_building"), home_stairwell=one("home_stairwell"), skills=skills,
        verified_skills=form.get("verified_skills", []), can_carry_20kg=one("can_carry_20kg") or None,
        can_climb_10_floors=one("can_climb_10_floors") or None,
        cold_tolerance_hours=one("cold_tolerance_hours"), availability=csv("availability"),
        vetting=one("vetting") or "none", languages=csv("languages"), experience=csv("experience"),
        own_resources=resources, constraints=one("constraints"))


# -- tasks --------------------------------------------------------------------
def _where(t) -> str:
    if t["origin"]:
        return f"{t['origin']} → {t['destination']}"
    if t["street"]:
        return f"{t['street']} {t['building']}, stairwell {t['stairwell']}"
    return t["site"]


def tasks_page(c: Coordinator, staff: str, error: str = "", form: Dict[str, List[str]] = None) -> str:
    form = form or {}
    val = lambda k: _e((form.get(k) or [""])[0])
    rows = "".join(
        f"<tr><td><a href='/tasks/{_e(t['id'])}'>{_e(t['id'])}</a></td><td>{_e(t['type_id'])} "
        f"{_e(CATALOG[t['type_id']].name)}</td><td>{_e(_where(t))}</td><td>{_e(t['starts_at'])} – "
        f"{_e(t['ends_at'])}</td><td>{_e(t['status'])}</td><td>{_e(t['assigned_volunteer_id'] or '')}</td></tr>"
        for t in c.list_tasks())
    options = "".join(
        f"<option value='{t.id}'{' selected' if (form.get('type_id') or [''])[0] == t.id else ''}>"
        f"{t.id} — {_e(t.name)} ({t.unit})</option>" for t in CATALOG.values())
    body = f"""
<table><tr><th>ID</th><th>Type</th><th>Where</th><th>When</th><th>Status</th><th>Assigned</th></tr>{rows}</table>
<h2>Open a task instance</h2>
<p>Rounds need street + building + stairwell and a time block. Transport is one trip: origin,
destination and departure. Point tasks take a site (defaults to this point) and a time block.
Excluded activities (medical decisions, electrical/gas/generator work, firefighting or lift rescue,
entering flats without consent, keeping order by force) are refused.</p>
<form method="post" action="/tasks">{staff_field(staff)}
<p><label>Type <select name="type_id" required>{options}</select></label></p>
<p><label>Start <input type="datetime-local" name="starts_at" required value="{val('starts_at')}"></label>
<label>End <input type="datetime-local" name="ends_at" value="{val('ends_at')}"></label>
<label>or trip minutes <input type="number" name="duration_minutes" min="1" value="{val('duration_minutes')}"></label></p>
<p>Round: <label>street <input name="street" value="{val('street')}"></label>
<label>building <input name="building" size="5" value="{val('building')}"></label>
<label>stairwell <input name="stairwell" size="3" value="{val('stairwell')}"></label></p>
<p>Trip: <label>from <input name="origin" value="{val('origin')}"></label>
<label>to <input name="destination" value="{val('destination')}"></label></p>
<p><label>Deadline (optional, local time) <input name="deadline" type="datetime-local" value="{val('deadline')}"></label></p>
<p>Driver fuel: <label>Full trip litres <input name="route_fuel_litres" type="number" min="0.001" step="0.001" value="{val('route_fuel_litres')}"></label>
<label>Reserve litres <input name="reserve_fuel_litres" type="number" min="0.001" step="0.001" value="{val('reserve_fuel_litres') or '2'}"></label></p>
<p>Point: <label>site <input name="site" value="{val('site')}"></label></p>
<p><label>Description / notes (required for OTHER) <input name="description" size="60"
value="{val('description')}"></label></p>
<button>Open task</button></form>"""
    return page("Tasks", body, c, error)


def create_task(c: Coordinator, form: Dict[str, List[str]]) -> str:
    one = lambda k: (form.get(k) or [""])[0]
    minutes = one("duration_minutes")
    return c.create_task(
        one("actor"), one("type_id"), starts_at=one("starts_at"), ends_at=one("ends_at") or None,
        duration_minutes=int(minutes) if minutes.isdigit() else None, description=one("description"),
        deadline=one("deadline"), route_fuel_litres=one("route_fuel_litres"),
        reserve_fuel_litres=one("reserve_fuel_litres") or 2,
        street=one("street"), building=one("building"), stairwell=one("stairwell"),
        site=one("site"), origin=one("origin"), destination=one("destination"))


def task_page(c: Coordinator, tid: str, staff: str, error: str = "") -> str:
    r = c.check_eligibility(tid)
    t, tt = r.task, r.ttype
    gates = ", ".join(filter(None, [
        "one of: " + ", ".join(tt.skills_any) if tt.skills_any else "",
        f"vetting ≥ {tt.vetting_min}" if tt.vetting_min != "none" else "",
        "own car" if tt.needs_car else "", "heavy: can carry 20 kg" if tt.effort == "heavy" else "",
        "can climb 10 floors" if tt.needs_climb else ""])) or "anyone"
    body = (f"<p><strong>{_e(tt.id)} — {_e(tt.name)}</strong> ({_e(tt.unit)}, {_e(tt.effort)}"
            f"{', needs a pair' if needs_pair(t, tt) else ''})<br>Where: {_e(_where(t))}<br>"
            f"When: {_e(t['starts_at'])} – {_e(t['ends_at'])}<br>Status: <strong>{_e(t['status'])}</strong>"
            f"{' — assigned to ' + _e(t['assigned_volunteer_id']) if t['assigned_volunteer_id'] else ''}<br>"
            f"Deadline: {_e(t['deadline'] or 'none')}<br>Eligibility rules: {_e(gates)}<br>Notes: {_e(t['description'])}</p>")
    if tt.needs_car:
        body += (f"<p>Fuel route: {_e(t['route_fuel_ml']/1000 if t['route_fuel_ml'] else 'unknown')} l; "
                 f"reserve: {t['reserve_fuel_ml']/1000:g} l. <a href='/fuel'>Fuel ledger and HQ requests</a></p>")
        if t['status'] in ('open', 'proposed'):
            body += (f"<form method='post' action='/tasks/{_e(tid)}/route-fuel'>{staff_field(staff)}"
                     "<label>Full trip litres <input name='route_litres' type='number' min='0.001' step='0.001' required></label>"
                     "<label>Reserve litres <input name='reserve_litres' type='number' min='0.001' step='0.001' value='2' required></label>"
                     "<button>Record route estimate</button></form>")
    names = {v.id: v.name for v in c.list_volunteers()}
    if tt.manual_only:
        if t["status"] == "open":
            partners = r.ranking.get('partners', {})
            opts = ''.join(f"<option value='{_e(v)}'>{_e(v)} {_e(n)}"
                           + (f" + {_e(partners[v])} {_e(names.get(partners[v], ''))} (assign both)" if v in partners else '')
                           + '</option>' for v, n in names.items() if v in {p.id for p in r.eligible})
            body += (f"<h2>Assign by hand</h2><p>OTHER tasks are never proposed automatically.</p>"
                     f"<form method='post' action='/tasks/{_e(tid)}/assign'>{staff_field(staff)}"
                     f"<select name='volunteer_id' required>{opts}</select> <button>Assign</button></form>")
    else:
        proposal = c.latest_proposal(tid)
        if t["status"] in ("open", "proposed"):
            body += (f"<form method='post' action='/tasks/{_e(tid)}/propose'>{staff_field(staff)}"
                     "<button>Run eligibility check and propose candidates</button></form>")
            body += (f"<form method='post' action='/tasks/{_e(tid)}/withdraw'>{staff_field(staff)}"
                     "<label>reason <input name='reason' required></label>"
                     " <button>Withdraw (nobody took it; plan the work again)</button></form>")
        if proposal and t["status"] == "proposed":
            proposed = json.loads(proposal["candidates"])
            ranking = json.loads(proposal["ranking"] or "{}")
            reasons = {cd["volunteer_id"]: cd for cd in ranking.get("candidates", [])}
            top_n = ranking.get("top_n", len(proposed))
            refused = c.refused_by(tid)
            partners = ranking.get('partners', {})
            row = lambda v: (
                (f"<tr><td colspan='5'>Pair: {_e(v)} {_e(names.get(v, ''))} + "
                 f"{_e(partners[v])} {_e(names.get(partners[v], ''))}. Accept assigns both.</td></tr>"
                 if v in partners else '') +
                f"<tr><td>{_e(reasons[v]['rank']) if v in reasons else ''}</td><td>{_e(v)}</td>"
                f"<td>{_e(names.get(v, ''))}</td><td>{_e(reasons[v]['reason']) if v in reasons else ''}</td><td>"
                + ("refused" if v in refused else
                   f"<form method='post' action='/tasks/{_e(tid)}/accept'>{staff_field(staff)}"
                   f"<input type='hidden' name='volunteer_id' value='{_e(v)}'><button>Accept</button></form>"
                   + refuse_form(tid, v, staff))
                + "</td></tr>")
            head = "<tr><th>Rank</th><th>ID</th><th>Name</th><th>Why (deciding rule)</th><th></th></tr>"
            body += (f"<h2>Proposal {_e(proposal['id'])}</h2><p>Proposed by {_e(proposal['generator'])} "
                     f"at {_e(proposal['created_at'])}, requested by {_e(proposal['requested_by'])}. "
                     "Nobody is assigned until a staff member accepts one candidate.</p>")
            if ranking.get('model'):
                model = ranking['model']
                body += f"<p>Local model: {_e(model['status'])}; {_e(model.get('model', ''))}. Reasons are model suggestions requiring staff review. {_e(model.get('failure') or '')}</p>"
            if ranking.get('batch'):
                body += f"<p>Batch recommendation (pending human approval): {_e(', '.join(ranking['batch']['members']) or 'none')}; {_e(ranking['batch']['mode'])}.</p>"
            if ranking.get("rules"):
                body += f"<p>Rule order: {_e(' > '.join(ranking['rules']))}</p>"
            body += (f"<h3>Top {_e(top_n)} candidates</h3><table>{head}"
                     + "".join(row(v) for v in proposed[:top_n]) + "</table>")
            if proposed[top_n:]:
                body += (f"<h3>Pick another eligible volunteer</h3><table>{head}"
                         + "".join(row(v) for v in proposed[top_n:]) + "</table>")
            strong = ranking.get("strong_excluded", [])
            if strong:
                body += ("<h3>Strong candidates excluded</h3><table><tr><th>Would rank</th><th>ID</th>"
                         "<th>Name</th><th>Strengths</th><th>Rules that excluded</th></tr>" + "".join(
                             f"<tr><td>{_e(s['would_rank'])}</td><td>{_e(s['volunteer_id'])}</td>"
                             f"<td>{_e(names.get(s['volunteer_id'], ''))}</td>"
                             f"<td>{_e('; '.join(s['strengths']) or '-')}</td>"
                             f"<td>{_e('; '.join(s['excluded_by']))}</td></tr>" for s in strong)
                         + "</table>")
            body += "<p>Leave unassigned: do nothing; the task stays in the queue.</p>"
        elif proposal and t["status"] == "open":
            body += "<p class='err'>The last check found no eligible candidates.</p>"
        excl = "".join(f"<tr><td>{_e(v)}</td><td>{_e(names.get(v, ''))}</td><td>{_e('; '.join(rs))}</td></tr>"
                       for v, rs in r.excluded.items())
        body += ("<h2>Not eligible now</h2><table><tr><th>ID</th><th>Name</th><th>Rules that excluded</th></tr>"
                 f"{excl}</table>")
    body += round_section(c, t, staff)
    if t['assigned_volunteer_id']:
        body += '<p>Assigned members: ' + _e(', '.join(a['volunteer_id'] for a in c.current_assignments(tid))) + '</p>'
    body += lifecycle_section(c, t, names, staff)
    events = "".join(f"<tr><td>{_e(e['occurred_at'])}</td><td>{_e(e['actor'])}</td><td>{_e(e['type'])}</td>"
                     f"<td>{_e(json.dumps(e['payload'], ensure_ascii=False))}</td></tr>"
                     for e in c.audit_log(tid))
    body += f"<h2>Audit</h2><table><tr><th>When</th><th>Who</th><th>What</th><th>Details</th></tr>{events}</table>"
    return page(f"Task {tid}", body, c, error)


def round_section(c, t, staff):
    tid = t['id']
    html = f"<h2>Round addresses</h2><p><a href='/tasks/{_e(tid)}/route'>Volunteer route sheet</a></p>" if CATALOG[t['type_id']].unit == 'round' else ''
    for a in c.addresses(tid):
        html += (f"<p>{_e(a['address'])}; priority {a['priority']}; last checked: "
                 f"{_e(a['last_checked_at'] or 'unknown')}; {_e(a['outcome'])}</p>")
        if t['status'] == 'in_progress' and a['outcome'] != 'done':
            html += (f"<form method='post' action='/tasks/{_e(tid)}/address-done'>{staff_field(staff)}"
                     f"<input type='hidden' name='address_id' value='{a['id']}'>"
                     + _select('result', VISIT_RESULTS) + "<button>Record address visit</button></form>")
    if CATALOG[t['type_id']].unit == 'round' and t['status'] in ('open', 'proposed'):
        html += (f"<form method='post' action='/tasks/{_e(tid)}/add-address'>{staff_field(staff)}"
                 "<label>Address <input name='address' required></label>"
                 "<label>Priority (higher first) <input name='priority' type='number' value='0'></label>"
                 "<label>Last checked (unknown if empty) <input name='last_checked' type='datetime-local'></label>"
                 "<button>Add round address</button></form>")
    return html


def refuse_form(tid: str, vid: str, staff: str) -> str:
    return (f"<form method='post' action='/tasks/{_e(tid)}/refuse'>{staff_field(staff)}"
            f"<input type='hidden' name='volunteer_id' value='{_e(vid)}'>"
            "<label>reason (optional) <input name='reason'></label> <button>Record refusal</button></form>")


def fuel_used_field(task):
    if not CATALOG[task['type_id']].needs_car:
        return ''
    return ("<label>Actual fuel used (litres; empty uses route estimate) "
            "<input name='fuel_used_litres' type='number' min='0' step='0.001'></label>")


def fuel_page(c, staff):
    rows = ''.join(f"<tr><td>{_e(b['account'])}</td><td>{b['held_litres']:g}</td>"
                   f"<td>{b['reserved_litres']:g}</td><td>{b['available_litres']:g}</td></tr>"
                   for b in [c.fuel_balance()] + [c.fuel_balance(v.id) for v in c.list_volunteers()])
    requests = ''.join(f"<li>{_e(r['at'])}: {_e(r['task_id'])}, shortage {r['shortage_ml']/1000:g} l — HQ relay required</li>"
                       for r in c.fuel_requests())
    options = "<option value=''>Shared pool</option>" + ''.join(
        f"<option value='{_e(v.id)}'>{_e(v.id)} {_e(v.name)}</option>" for v in c.list_volunteers())
    return page('Fuel ledger', "<p>Track fuel already held locally. Staff must relay requests to HQ by radio or phone. "
        "No message is delivered and no fuel is procured. Requests below are historical shortage snapshots.</p>"
        "<table><tr><th>Holder</th><th>Held litres</th><th>Reserved litres</th><th>Available litres</th></tr>" + rows + '</table>'
        f"<form method='post' action='/fuel'>{staff_field(staff)}<label>Holder <select name='volunteer_id'>{options}</select></label>"
        "<label>Measured current litres <input name='litres' type='number' min='0' step='0.001' required></label>"
        "<button>Record holdings</button></form><h2>HQ fuel request history</h2><ul>" + requests + '</ul>', c)


def lifecycle_section(c: Coordinator, t, names: Dict[str, str], staff: str) -> str:
    """Ticket 02: check-out, confirmation (done / not done) and refusals."""
    tid, vid, html = t["id"], t["assigned_volunteer_id"], ""
    who = f"{_e(vid)} {_e(names.get(vid, ''))}" if vid else ""
    if t["status"] == "assigned":
        html += (f"<h2>Assigned to {who}</h2>"
                 f"<form method='post' action='/tasks/{_e(tid)}/start'>{staff_field(staff)}"
                 "<label>Expected return (optional) <input name='expected_return' type='datetime-local'></label>"
                 "<button>Volunteer checked out: start task</button></form>"
                 "<p>If the volunteer declines, record a refusal. It does not lower their reliability"
                 " and the task goes back to the queue.</p>" + refuse_form(tid, vid, staff))
    elif t["status"] == "in_progress":
        co = c.checkout(tid)
        html += (f"<p>Expected return: {_e(co['expected_return_at']) if co else 'not recorded'}</p>")
        html += (f"<h2>In progress: {who}</h2>"
                 f"<form method='post' action='/tasks/{_e(tid)}/done'>{staff_field(staff)}"
                 + fuel_used_field(t) + "<button>Confirm done</button></form>"
                 f"<form method='post' action='/tasks/{_e(tid)}/not_done'>{staff_field(staff)}"
                 "<label>Reason (required) <input name='reason' required size='40'></label> "
                 + fuel_used_field(t) + "<button>Confirm not done (back to the queue)</button></form>")
    if t['status'] in ('assigned', 'in_progress'):
        members = c.current_assignments(tid)
        if len(members) == 2:
            if t['status'] == 'assigned':
                html += refuse_form(tid, members[1]['volunteer_id'], staff)
            else:
                options = ''.join(f"<option>{_e(a['volunteer_id'])}</option>" for a in members)
                html += (f"<form method='post' action='/tasks/{_e(tid)}/break-pair'>{staff_field(staff)}"
                         f"<label>Partner already returned <select name='returned'>{options}</select></label>"
                         "<button>Break pair: stop round and requeue remaining addresses</button></form>"
                         "<p>The remaining volunteer must stop and return to the point; staff then confirm return.</p>")
    rows = "".join(f"<tr><td>{_e(o['closed_at'])}</td><td>{_e(o['volunteer_id'])}</td>"
                   f"<td>{_e(o['outcome'])}</td><td>{_e(o['reason'])}</td><td>{_e(o['closed_by'])}</td></tr>"
                   for o in c.outcomes(tid))
    if rows:
        html += ("<h2>Confirmations</h2><table><tr><th>When</th><th>Volunteer</th><th>Result</th>"
                 f"<th>Reason</th><th>Confirmed by</th></tr>{rows}</table>")
    return html


def _returned(q: dict) -> str:
    if not q["times_not_done"]:
        return ""
    return f"not done x{q['times_not_done']}: {q['last_not_done_reason']}"


def queue_page(c: Coordinator) -> str:
    rows = "".join(
        f"<tr><td><a href='/tasks/{_e(q['task']['id'])}'>{_e(q['task']['id'])}</a></td>"
        f"<td>{_e(q['task']['type_id'])} {_e(CATALOG[q['task']['type_id']].name)}</td>"
        f"<td>{_e(_where(q['task']))}</td><td>{_e(q['task']['status'])}</td>"
        f"<td>{_e(q['priority']['reason'])}</td><td>{_e(q['queued_since'])} ({q['age_minutes']} min)</td><td>{_e(_returned(q))}</td></tr>"
        for q in c.queue())
    escalations = ''.join(f"<li>{_e(r['source'])} #{_e(r['id'])}: {_e(r.get('need_id') or r.get('task_id'))} "
                          f"{_e(r.get('address', ''))} {_e(r.get('name', ''))} address #{_e(r.get('address_id') or 'registry')}: {_e(r['reason'])}"
                          + (f"<form method='post' action='/escalations/{r['id']}/resolve'>"
                             f"{staff_field('')}<label>Services handling confirmation <input name='confirmation' required></label>"
                             "<button>Confirm services handling</button></form>" if r['source'] == 'needs' else '')
                          + '</li>' for r in c.escalations())
    relay = ('<h2>Emergency services relay queue</h2><p>Staff must relay by radio or phone. '
             'These are local instructions, not delivered messages. No volunteer assignment is authorized.</p><ul>' + escalations + '</ul>') if escalations else ''
    return page("Queue", relay + "<p>Deadline within 1 h (including overdue) first, then K &gt; W &gt; S &gt; N, deadline and queue age. "
                "A not-done task keeps its original age. Batches propose only; human acceptance is required.</p>"
                "<form method='post' action='/batch'><button>Run due proposal batch</button></form>"
                "<table><tr><th>ID</th><th>Type</th>"
                "<th>Where</th><th>Status</th><th>Priority reason</th><th>Waiting since</th><th>Returned</th></tr>" + rows + "</table>", c)


def _select(name, choices):
    return f"<label>{_e(name)} <select name='{_e(name)}'>" + ''.join(
        f"<option value='{_e(v)}'>{_e(v)}</option>" for v in choices) + '</select></label>'


def needs_page(c, staff):
    rows = ''
    for n in c.list_needs():
        rows += (f"<tr><td>{_e(n['id'])}</td><td>{_e(n['name'])}</td><td>{_e(n['address'])}</td>"
                 f"<td>{_e(n['category'])}</td><td>{n['priority']} ({_e(n['priority_parts'])})</td>"
                 f"<td>{_e(n['last_checked_at'] or 'unknown')} — {_e(n['status'])}</td><td>"
                 f"<form method='post' action='/needs/{_e(n['id'])}/visit'>{staff_field(staff)}"
                 + _select('result', VISIT_RESULTS) + '<button>Record visit</button></form>'
                 f"<form method='post' action='/needs/{_e(n['id'])}/link'>{staff_field(staff)}"
                 "<label>Round task ID <input name='task_id' required></label><button>Add to round</button></form></td></tr>")
    fields = ''.join(f"<label>{key} <input name='{key}' required></label>" for key in ('name', 'address'))
    fields += ''.join(f"<label>{key} <input name='{key}' type='number' min='0' max='{maximum}' required></label>"
                      for key, maximum in (('age', 130), ('floor', 100)))
    fields += _select('category', CATEGORIES) + _select('health', HEALTH_LEVELS)
    fields += _select('living_alone', ('yes', 'no')) + _select('check_type', ('SEN-1', 'SEN-2'))
    policy = c.check_policy()
    intervals = ("<p>Check intervals: every SEN-1 person within 24 h (no check policy adopted). "
                 "Run <code>scale-report</code> for a recommendation.</p>" if not policy else
                 "<p>Check policy adopted by " + _e(policy['adopted_by']) + " at " + _e(policy['adopted_at']) + ": "
                 + "; ".join(f"{_e(t['name'])} (priority ≥{t['min_priority']}) every {t['hours']} h" for t in policy['tiers'])
                 + ". SEN-2 stays at 24 h." + (" Paused in batch planning: " + _e(", ".join(policy['dropped_types']))
                                                if policy['dropped_types'] else "") + "</p>")
    return page('Needs registry (staff)',
        "<p>Record logistical vulnerability levels only. Do not enter diagnoses. Priority is a local logistics score, not medical triage.</p>"
        + intervals +
        "<p><a href='/volunteer-needs'>Volunteer sheet: address, name and category only</a></p>"
        f"<form method='post' action='/needs'>{staff_field(staff)}{fields}"
        "<label>Last checked <input name='last_checked_at' type='datetime-local'></label><button>Register need</button></form>"
        "<table><tr><th>ID</th><th>Name</th><th>Address</th><th>Category</th><th>Priority contributions</th><th>Last checked</th><th>Actions</th></tr>"
        + rows + '</table>', c)


def volunteer_sheet(c, tid=None):
    # Standalone output: no staff navigation, audit payloads, priority or risk fields.
    header = paper = ""
    if tid:
        t = c.get_task(tid)
        needs = [c.get_need(a['need_id']) if a['need_id'] else
                 dict(address=a['address'], name='', category='welfare_check') for a in c.addresses(tid)]
        members = c.current_assignments(tid) if t['assigned_volunteer_id'] else []
        crew = ' + '.join(f"{m['volunteer_id']} {c.get_volunteer(m['volunteer_id']).name}" for m in members)
        header = (f"<p class='box'><strong>Route sheet {_e(tid)}</strong>: {_e(t['type_id'])} "
                  f"{_e(CATALOG[t['type_id']].name)}<br>Where: {_e(_where(t))}<br>"
                  f"When: {_e(t['starts_at'])} to {_e(t['ends_at'])}<br>Crew: {_e(crew or 'not yet assigned')}</p>")
        paper = ("<div class='box'><p><strong>Write on this sheet:</strong> checked out at ______ "
                 "returned at ______ result: DONE / NOT DONE ______ reason ________________________ "
                 "fuel used (l) ______ staff initials ______</p>"
                 "<p>Not answering, unwell or beyond your competence: stop and tell the point at once; staff "
                 "relay it to the emergency services. Never enter a flat without consent.</p></div>")
    else:
        needs = c.volunteer_needs()
    cols = "<th>Visit result (checked / no answer / unwell / beyond competence)</th><th>Time</th>" if tid else ""
    blank = "<td class='write'></td><td class='write'></td>" if tid else ""
    rows = ''.join(f"<tr><td>{_e(n['address'])}</td><td>{_e(n['name'])}</td><td>{_e(n['category'])}</td>{blank}</tr>"
                   for n in needs)
    return (f"<!doctype html><html><head><meta charset='utf-8'><title>Volunteer needs sheet</title>"
            f"<style>{STYLE}</style></head><body><h1>Volunteer needs sheet</h1>{header}"
            f"<table><tr><th>Address</th><th>Name</th><th>Needs category</th>{cols}</tr>"
            + rows + '</table>' + paper + '</body></html>')


# -- paper fallback (ticket 14) ---------------------------------------------------
def print_roster_page(c: Coordinator) -> str:
    rows = ""
    for r in c.paper_roster():
        t, tt = r['task'], r['ttype']
        crew = "<br>".join(f"{_e(v.id)} {_e(v.name)} ({_e(v.contact)})" for v in r['members'])
        if len(r['members']) == 2:
            crew = "PAIR: " + crew
        fuel = f"{r['fuel_reserved_litres']:g} l max" if r['fuel_reserved_litres'] else ""
        rows += (f"<tr><td>{_e(t['id'])}</td><td>{_e(tt.id)} {_e(tt.name)} ({_e(tt.effort)})</td>"
                 f"<td>{_e(_where(t))}</td><td>{_e(t['starts_at'])} to {_e(t['ends_at'])}</td><td>{crew}</td>"
                 f"<td>{_e(r['checked_out_at'] or '')}</td><td>{_e(r['expected_return_at'] or '')}</td><td>{_e(fuel)}</td>"
                 + "<td class='write'></td>" * 5 + "</tr>")
    limits = "".join(
        f"<tr><td>{_e(v.id)}</td><td>{_e(v.name)}</td><td>{_e(f['energy'] if f['energy'] is not None else 'no check-in')}</td>"
        f"<td>{f['hours_worked_24h']:g}</td><td>{f['hours_in_cold_today']:g}</td><td>{f['heavy_tasks_today']}</td>"
        f"<td>{_e(f['last_warm_rest_at'] or 'none')}</td><td>{min(4.0, v.cold_tolerance_hours):g}</td></tr>"
        for v in c.list_volunteers() for f in [c.fatigue_status(v.id)])
    pairs = "".join(f"<tr><td>{p['id']}</td><td>{_e(p['first_id'])} + {_e(p['second_id'])}</td>"
                    f"<td>{_e(p['starts_at'])} to {_e(p['ends_at'])}</td></tr>" for p in c.conn.execute(
                        "SELECT p.* FROM shift_pairs p LEFT JOIN pair_ends e ON e.pair_id=p.id"
                        " WHERE e.pair_id IS NULL ORDER BY p.starts_at, p.id"))
    body = (f"<p>Printed {_e(c.clock().isoformat(timespec='minutes'))}. Use this sheet while the laptop is off, "
            "then re-enter each line on the Paper fallback page.</p>"
            "<table><tr><th>Task</th><th>Type</th><th>Where</th><th>Planned</th><th>Crew (contact)</th>"
            "<th>Out at</th><th>Expected back</th><th>Fuel</th><th>Out at (paper)</th><th>Back at</th>"
            "<th>Done / not done</th><th>Reason</th><th>Staff initials</th></tr>" + rows + "</table>"
            "<h2>Shift pairs</h2><p>Pairs stay together for the whole shift. If one partner returns, the other "
            "stops the round and returns too.</p><table><tr><th>Pair</th><th>Members</th><th>Shift</th></tr>"
            + pairs + "</table>"
            "<h2>Limits to keep on paper</h2><p>Hard limits: at most 4 h in the cold per shift (or the "
            "volunteer's own lower tolerance), then at least 1 h warm rest with a hot meal; 8 h cold per day; "
            "10 h worked in 24 h; after 2 heavy tasks the next is light; energy 2 or less: no heavy tasks; "
            "energy 1: seated tasks only. Not back 30 min after the expected return: tell the point lead; "
            "30 min later: the emergency services.</p>"
            "<table><tr><th>ID</th><th>Name</th><th>Energy (est.)</th><th>Worked last 24 h</th>"
            "<th>Cold today (h)</th><th>Heavy today</th><th>Last warm rest</th><th>Cold cap (h)</th></tr>"
            + limits + "</table>")
    return page("Shift roster (print)", body, c)


def print_pending_page(c: Coordinator) -> str:
    rows = "".join(f"<tr><td>{_e(p['due_by'])}</td><td>{_e(p['type_id'])}</td><td>{_e(p['address'])}</td>"
                   f"<td>{_e(p['name'])}</td><td>{_e(p['category'])}</td><td>{_e(p['last_checked_at'] or 'unknown')}</td>"
                   f"<td>{_e(p['source'])}</td><td class='write'></td><td class='write'></td></tr>"
                   for p in c.pending_checks())
    relay = "".join(f"<li>{_e(r.get('address', ''))} {_e(r.get('name', ''))}: {_e(r['reason'])}</li>"
                    for r in c.escalations())
    body = (f"<p>Printed {_e(c.clock().isoformat(timespec='minutes'))}. Oldest check first. A SEN-1 person "
            "not checked by the due time goes to the emergency services relay.</p>"
            "<table><tr><th>Due by</th><th>Check</th><th>Address</th><th>Name</th><th>Category</th>"
            "<th>Last checked</th><th>Round / registry</th><th>Result</th><th>Time</th></tr>" + rows + "</table>"
            "<h2>Emergency services relay (open)</h2><ul>" + (relay or "<li>None open.</li>") + "</ul>")
    return page("Pending checks (print)", body, c)


def paper_page(c: Coordinator, staff: str, error: str = "", result=None) -> str:
    forms = ""
    for t in c.awaiting_confirmation():
        members = ", ".join(a['volunteer_id'] for a in c.current_assignments(t['id']))
        started = t['status'] == 'in_progress'
        co = c.checkout(t['id']) if started else None
        out = (f"Checked out live at {_e(co['checked_out_at'])}" if started else
               "<label>Checked out at (paper) <input type='datetime-local' name='checked_out_at' required></label>"
               "<label>Expected return (optional) <input type='datetime-local' name='expected_return'></label>")
        forms += (f"<form method='post' action='/paper/{_e(t['id'])}/reenter' class='box'>"
                  f"<p><strong>{_e(t['id'])}</strong> {_e(t['type_id'])} {_e(_where(t))}; {_e(t['status'])}; "
                  f"crew {_e(members)}</p>{staff_field(staff)}<p>{out}"
                  "<label>Returned at (paper) <input type='datetime-local' name='returned_at' required></label></p>"
                  "<p><label>Result <select name='outcome'><option value='done'>done</option>"
                  "<option value='not_done'>not done</option></select></label>"
                  "<label>Reason (required for not done) <input name='reason' size='30'></label>"
                  + fuel_used_field(t) +
                  "<label>Paper sheet reference <input name='paper_ref' size='12'></label>"
                  "<button>Re-enter confirmation</button></p></form>")
    breaches = "".join(f"<tr><td>{_e(b['task_id'])}</td><td>{_e(b['volunteer_id'])}</td><td>{_e(b['rule'])}</td>"
                       f"<td>{_e(b['detail'])}</td><td>{_e(b['returned_at'])}</td><td>{_e(b['entered_by'])}</td></tr>"
                       for b in c.paper_breaches())
    done = "".join(f"<tr><td>{_e(r['task_id'])}</td><td>{_e(r['outcome'])}</td><td>{_e(r['reason'])}</td>"
                   f"<td>{_e(r['checked_out_at'])}</td><td>{_e(r['returned_at'])}</td><td>{_e(r['paper_ref'])}</td>"
                   f"<td>{_e(r['entered_by'])} at {_e(r['entered_at'])}</td></tr>" for r in c.paper_reentries())
    note = ""
    if result:
        note = (f"<p class='{'err' if result['breaches'] else 'ok'}' role='status'>Re-entered. "
                f"{len(result['breaches'])} limit breach(es) flagged.</p>")
    body = (note + "<h2>Print before the laptop goes off</h2><ul>"
            "<li><a href='/print/roster'>Shift roster with pairs, limits and write-in columns</a></li>"
            "<li><a href='/print/pending'>Pending checks and the open relay list</a></li>"
            "<li>Route sheets: open a round task and choose Volunteer route sheet.</li></ul>"
            "<h2>Re-enter confirmations from paper</h2><p>Enter the times written on the sheet. The result "
            "is recorded as if entered live then: fatigue, fuel, overdue alerts and escalations follow the same "
            "rules. Limits the paper work broke cannot be refused afterwards; they are flagged below. A volunteer "
            "who never left: record a refusal on the task page instead.</p>" + (forms or "<p>Nothing awaiting confirmation.</p>")
            + "<h2>Flagged limit breaches found on re-entry</h2><table><tr><th>Task</th><th>Volunteer</th>"
            "<th>Rule</th><th>Detail</th><th>Paper return</th><th>Entered by</th></tr>" + breaches + "</table>"
            "<h2>Re-entered confirmations</h2><table><tr><th>Task</th><th>Result</th><th>Reason</th><th>Out</th>"
            "<th>Back</th><th>Sheet</th><th>Entered</th></tr>" + done + "</table>")
    return page("Paper fallback", body, c, error)


def audit_page(c: Coordinator) -> str:
    rows = "".join(f"<tr><td>{e['seq']}</td><td>{_e(e['occurred_at'])}</td><td>{_e(e['actor'])}</td>"
                   f"<td>{_e(e['type'])}</td><td>{_e(e['entity_id'])}</td>"
                   f"<td>{_e(json.dumps(e['payload'], ensure_ascii=False))}</td></tr>" for e in c.audit_log())
    return page("Audit log", "<p>Append-only. Who proposed, who accepted, and when.</p><table><tr><th>#</th>"
                "<th>When</th><th>Who</th><th>Event</th><th>Entity</th><th>Details</th></tr>" + rows + "</table>", c)


# -- WSGI ---------------------------------------------------------------------
def procedures_page(c, staff, result=None):
    documents = ''.join(f"<li>{_e(d['document_id'])}: {_e(d['title'])} (revision {d['id']}, SHA-256 {_e(d['sha256'])})</li>"
                        for d in c.procedure_documents())
    body = ("<p>Offline exact excerpts. Staff review required; search never assigns work. "
            "Load local Markdown documents with the ingest-procedures CLI before a crisis.</p>"
            f"<h2>Indexed documents</h2><ul>{documents}</ul>"
            f"<form method='post' action='/procedures'>{staff_field(staff)}"
            "<label>Question <input name='question' maxlength='1000' required></label>"
            "<button>Search procedures</button></form>")
    if result:
        body += f"<p>{_e(result['answer'])}</p>"
        for citation in result['citations']:
            body += (f"<article><h2>{_e(citation['title'])} — {_e(citation['section'])}</h2>"
                     f"<p>{_e(citation['document_id'])}, revision {citation['revision']}, SHA-256 {_e(citation['sha256'])}</p>"
                     f"<blockquote style='white-space:pre-wrap'>{_e(citation['quote'])}</blockquote></article>")
    return page('Procedures', body, c)


def agent_result(value):
    """Render exact tool data as readable, escaped fields rather than protocol JSON."""
    if isinstance(value, dict):
        return '<dl>' + ''.join('<dt><strong>' + _e(key.replace('_', ' ').capitalize()) +
            '</strong></dt><dd>' + agent_result(item) + '</dd>' for key, item in value.items()) + '</dl>'
    if isinstance(value, list):
        return ('<ul>' + ''.join('<li>' + agent_result(item) + '</li>' for item in value) + '</ul>') if value else '<p>None recorded.</p>'
    if isinstance(value, bool):
        return 'Yes' if value else 'No'
    return _e(value) if value is not None else 'Unknown'


def agent_page(c, staff, result=None):
    body = ("<p>Offline tool-based coordinator. Each question uses current local records. "
            "Use task IDs or catalog types for precision. No assignment is accepted in chat.</p>"
            "<form method='post' action='/agent'>" + staff_field(staff) +
            "<label>Question <input name='question' required maxlength='1000' size='70'></label>"
            "<button>Ask</button></form>")
    if result:
        body += '<p>' + _e(result['answer']) + '</p>'
        titles = {'task_status': 'Tasks and queue', 'eligibility': 'Eligibility and ranking',
                  'propose_candidates': 'Recorded proposal', 'fuel_ledger': 'Fuel ledger',
                  'escalation_queue': 'Overdue returns and emergency relay',
                  'procedures_search': 'Procedure excerpts', 'capacity': 'Local capacity',
                  'assignment_denied': 'Separate human acceptance required'}
        for call in result['tool_calls']:
            body += '<section><h2>' + _e(titles.get(call['tool'], call['tool'])) + '</h2>'
            body += agent_result(call['result']) + '</section>'
        tids = {call['arguments']['task_id'] for call in result['tool_calls'] if 'task_id' in call['arguments']}
        body += ''.join(f"<p><a href='/tasks/{quote(tid)}'>Review {_e(tid)} and accept separately</a></p>" for tid in sorted(tids))
    return page('Coordinator chat', body, c)


def voice_page(c, staff, error='', text=''):
    from .voice import PROMPT
    body = ("<p>Offline Polish intake: record labelled answers in order (aim for 60 seconds), then review and confirm. "
            "No volunteer is saved by transcription. Missing runtimes leave manual registration available.</p>"
            f"<p>Example (synthetic): {_e(PROMPT)}</p>"
            "<form id='audio-form' method='post' action='/voice/intake'>" + staff_field(staff) +
            "<input type='hidden' id='audio-data' name='audio'>"
            "<button type='button' id='record-start'>Start local recording</button>"
            "<button type='button' id='record-stop' disabled>Stop and transcribe</button>"
            "<label>Or upload PCM16 mono 16 kHz WAV <input id='upload' type='file' accept='.wav,audio/wav'></label>"
            "<p id='record-status' role='status'></p></form>"
            "<script src='/voice/record.js' defer></script>"
            "<p><a href='/volunteers'>Manual registration fallback</a></p>"
            "<details><summary>Manual transcript fallback (not speech recognition)</summary>"
            "<form method='post' action='/voice/intake'>" + staff_field(staff) +
            "<label>Labelled Polish answers <textarea name='transcript' required maxlength='8000' rows='6' cols='70'></textarea></label>"
            "<button>Prepare editable draft</button></form></details>"
            "<h2>INFO-3 announcements</h2><p>Review the exact text. Generate offline audio, then press Play "
            "to read it aloud through the laptop or connected megaphone. No automatic broadcast or verified delivery.</p>"
            "<form method='post' action='/voice/announcement'>" + staff_field(staff) +
            f"<label>Announcement in Polish <textarea name='text' required maxlength='2000' rows='5' cols='70'>{_e(text)}</textarea></label>"
            "<label><input type='checkbox' name='confirmed' value='yes' required>I approve this exact announcement.</label>"
            "<button>Generate offline audio</button></form>"
            "<p>If synthesis is unavailable, read the approved text aloud yourself.</p>")
    return page('Voice intake and announcements', body, c, error)


def sync_page(c, staff, message=''):
    records = c.sync_records()
    body = '<p>Encrypted runner exchange. Remote operations are read-only. Staff relay emergencies by radio or phone.</p>'
    if c.is_hq:
        body += '<p>HQ is read-only. Import and export are the only permitted writes.</p>'
    body += '<p>' + _e(message) + '</p>'
    for action in ('export', 'import'):
        body += (f"<form method='post' action='/sync/{action}'>{staff_field(staff)}"
                 "<label>Source point passphrase <input type='password' name='passphrase' minlength='12' required autocomplete='off'></label>")
        if action == 'export':
            body += "<label>Since cursor <input name='since' type='number' min='0' value='0'></label><label>Maximum changes <input name='limit' type='number' min='1' max='50000' value='1000'></label>"
        else:
            body += "<label>Encrypted container (base64) <textarea name='container' required></textarea></label>"
        body += f'<button>{action.title()} encrypted diff</button></form>'
    if not c.is_hq:
        body += (f"<form method='post' action='/sync/request'>{staff_field(staff)}"
                 "<label>Receiving point <input name='recipient' required></label>"
                 "<label>Request <input name='text' required></label><button>Send with next export</button></form>")
        for record in c.sync_records('sync_requests'):
            r = record['fields']
            if r.get('recipient') == c.point_id:
                body += (f"<p>{_e(r['sender'])}: {_e(r['text'])}</p>"
                         f"<form method='post' action='/sync/accept'>{staff_field(staff)}"
                         f"<input type='hidden' name='request_id' value='{_e(r['id'])}'>"
                         "<button>Accept request only</button></form>")
    body += '<h2>Merged point data (staff only)</h2><pre>' + _e(json.dumps(records, ensure_ascii=False, indent=2)) + '</pre>'
    return page('Point sync', body, c)


def make_app(db_path: str, clock: Callable[[], datetime] = datetime.now):
    def app(environ, start_response):
        method = environ.get("REQUEST_METHOD", "GET")
        path = environ.get("PATH_INFO", "/") or "/"
        cookie = SimpleCookie(environ.get("HTTP_COOKIE", ""))
        staff = unquote(cookie["staff"].value) if "staff" in cookie else ""
        form: Dict[str, List[str]] = {}
        if method == "POST":
            length = int(environ.get("CONTENT_LENGTH") or 0)
            if length < 0 or length > 5_500_000:
                start_response('413 Payload Too Large', [('Content-Type', 'text/plain; charset=utf-8')])
                return [b'Request too large. Use a recording under 110 seconds.']
            form = parse_qs(environ["wsgi.input"].read(length).decode("utf-8"), keep_blank_values=True)
            staff = (form.get("actor") or [staff])[0].strip()
        conn = db.connect(db_path)
        try:
            c = Coordinator(conn, clock)
            c.check_overdue()
            c.check_needs()
            resp = route(c, method, path, form, staff)
        except CoordinatorError as e:
            resp = Response(page("Error", "", None, str(e)), "400 Bad Request")
        finally:
            conn.close()
        headers = resp.headers[:]
        if not any(k.lower() == 'content-type' for k, _ in headers):
            headers.append(('Content-Type', 'text/html; charset=utf-8'))
        if path.startswith(('/voice', '/sync')):
            headers.append(('Cache-Control', 'no-store'))
        start_response(resp.status, headers)
        return [resp.body if isinstance(resp.body, bytes) else resp.body.encode("utf-8")]
    return app


def route(c: Coordinator, method: str, path: str, form, staff: str) -> Response:
    parts = [p for p in path.split("/") if p]
    try:
        if method == "GET":
            if parts == ['lilit']:
                return Response(lilit_page(c, staff))
            if len(parts) == 2 and parts[0] == 'lilit':
                return Response(lilit_intake_page(c, parts[1], staff))
            if parts == ['sync']:
                return Response(sync_page(c, staff))
            if parts == ['voice']:
                return Response(voice_page(c, staff))
            if parts == ['voice', 'record.js']:
                return Response(Path(__file__).with_name('voice_record.js').read_text(),
                                headers=[('Content-Type', 'text/javascript; charset=utf-8')])
            if len(parts) == 3 and parts[:2] == ['voice', 'intake']:
                draft = c.get_voice_draft(parts[2])
                return Response(volunteers_page(c, staff, form=dict(draft['fields'],
                                voice_intake_id=[draft['id']])))
            if not parts:
                if c.is_hq:
                    return redirect("/sync")
                return Response(dashboard_page(c, staff, page))
            if parts == ['agent']:
                return Response(agent_page(c, staff))
            if parts == ['procedures']:
                return Response(procedures_page(c, staff))
            if parts == ['fuel']:
                return Response(fuel_page(c, staff))
            if parts == ['needs']:
                return Response(needs_page(c, staff))
            if parts == ['paper']:
                return Response(paper_page(c, staff))
            if parts == ['print', 'roster']:
                return Response(print_roster_page(c))
            if parts == ['print', 'pending']:
                return Response(print_pending_page(c))
            if parts == ['volunteer-needs']:
                return Response(volunteer_sheet(c))
            if len(parts) == 3 and parts[0] == 'tasks' and parts[2] == 'route':
                c.get_task(parts[1])
                return Response(volunteer_sheet(c, parts[1]))
            if parts == ["volunteers"]:
                return Response(volunteers_page(c, staff))
            if parts == ["tasks"]:
                return Response(tasks_page(c, staff))
            if len(parts) == 2 and parts[0] == "tasks":
                return Response(task_page(c, parts[1], staff))
            if parts == ["audit"]:
                return Response(audit_page(c))
            if parts == ["queue"]:
                return Response(queue_page(c))
        elif method == "POST":
            value = lambda key: (form.get(key) or [''])[0]
            if c.is_hq and parts not in (['sync', 'import'], ['sync', 'export']):
                raise CoordinatorError('HQ is read-only; only encrypted import/export is allowed.')
            if parts == ['sync', 'export']:
                data, cursor = c.export_sync(staff, value('passphrase'), value('since') or 0, value('limit') or 1000)
                return Response(page('Encrypted diff', f'<p>Cursor: {cursor}. Save this value after delivery. Import this encrypted base64 at the receiving point.</p><textarea rows="12" cols="90">' + base64.b64encode(data).decode('ascii') + '</textarea>', c))
            if parts == ['sync', 'import']:
                try:
                    data = base64.b64decode(value('container'), validate=True)
                except (ValueError, binascii.Error):
                    raise CoordinatorError('Invalid base64 encrypted container.')
                result = c.import_sync(staff, data, value('passphrase'))
                return Response(sync_page(c, staff, f"Imported {result['imported']} changes."))
            if parts == ['sync', 'request']:
                c.request_point(staff, value('recipient'), value('text'))
                return redirect('/sync', staff)
            if parts == ['sync', 'accept']:
                c.accept_point_request(value('request_id'), staff)
                return redirect('/sync', staff)
            if parts == ['voice', 'intake']:
                try:
                    audio = base64.b64decode(value('audio'), validate=True) if value('audio') else None
                except (ValueError, binascii.Error):
                    raise CoordinatorError('Invalid audio encoding. Upload a WAV or use manual intake.')
                draft = c.voice_draft(staff, audio=audio, transcript=value('transcript'))
                return redirect('/voice/intake/' + draft['id'], staff)
            if parts == ['voice', 'announcement']:
                audio = c.announcement(staff, value('text'), value('confirmed') == 'yes')
                encoded = base64.b64encode(audio).decode('ascii')
                return Response(page('Reviewed announcement audio',
                    '<p>' + _e(value('text')) + '</p><audio controls src="data:audio/wav;base64,' + encoded +
                    '"></audio><p>Press Play to read aloud; delivery is not verified.</p><a href="/voice">Back</a>', c))
            if parts == ['agent']:
                return Response(agent_page(c, staff, c.ask_agent(staff, value('question'))))
            if parts == ['procedures']:
                return Response(procedures_page(c, staff, c.search_procedures(staff, value('question'))))
            if parts == ['fuel']:
                c.record_fuel(staff, value('litres'), value('volunteer_id') or None)
                return redirect('/fuel', staff)
            if parts == ['needs']:
                c.register_need(staff, **{key: value(key) for key in
                    ('name', 'address', 'category', 'health', 'age', 'floor', 'living_alone', 'last_checked_at', 'check_type')})
                return redirect('/needs', staff)
            if len(parts) == 3 and parts[0] == 'needs':
                if parts[2] == 'visit':
                    c.record_visit(parts[1], staff, value('result'))
                elif parts[2] == 'link':
                    c.link_need(value('task_id'), parts[1], staff)
                else:
                    return Response(page('Not found', '', c), '404 Not Found')
                return redirect('/needs', staff)
            if len(parts) == 3 and parts[0] == 'escalations' and parts[2] == 'resolve':
                c.resolve_escalation(parts[1], staff, value('confirmation'))
                return redirect('/queue', staff)
            if len(parts) == 3 and parts[0] == 'paper' and parts[2] == 'reenter':
                result = c.reenter_confirmation(
                    parts[1], staff, value('outcome'), returned_at=value('returned_at'), reason=value('reason'),
                    checked_out_at=value('checked_out_at'), expected_return=value('expected_return'),
                    fuel_used_litres=value('fuel_used_litres'), paper_ref=value('paper_ref'))
                return Response(paper_page(c, staff, result=result))
            if parts == ['lilit', 'scan']:
                intake = c.scan_lilit_card(staff, (form.get('qr') or [''])[0])
                return redirect(f"/lilit/{quote(intake['lilit_id'])}", staff)
            if len(parts) == 3 and parts[0] == 'lilit' and parts[2] in ('complete', 'check-in'):
                energy = _energy(form)
                vid = c.volunteer_for_lilit_id(parts[1])
                if parts[2] == 'complete':
                    vid = c.complete_lilit_intake(parts[1], staff, **registration_kwargs(form))
                elif vid is None:
                    raise CoordinatorError("complete this sign-up before checking in")
                c.check_in(vid, staff, energy)
                return redirect("/volunteers", staff)
            if parts == ['batch']:
                c.run_batches()
                return redirect('/queue', staff)
            if len(parts) == 3 and parts[0] == "volunteers":
                value = lambda key: (form.get(key) or [""])[0]
                if parts[2] == 'return':
                    c.confirm_return(parts[1], staff)
                elif parts[2] == 'light':
                    c.record_light(parts[1], staff, value('torch'), value('charged_phone'))
                elif parts[2] == "check-in":
                    c.check_in(parts[1], staff, value("energy"), value("fuel_litres"))
                elif parts[2] == "rest":
                    c.record_rest(parts[1], staff, started_at=value("started_at"),
                                  ended_at=value("ended_at"), site=value("site"), hot_meal=value("hot_meal"))
                else:
                    return Response(page("Not found", "", c), "404 Not Found")
                return redirect("/volunteers", staff)
            if parts == ["volunteers"]:
                register_volunteer(c, form)
                return redirect("/volunteers", staff)
            if parts == ["tasks"]:
                return redirect(f"/tasks/{quote(create_task(c, form))}", staff)
            if len(parts) == 3 and parts[0] == "tasks":
                tid, action = parts[1], parts[2]
                vid = (form.get("volunteer_id") or [""])[0]
                value = lambda key: (form.get(key) or [''])[0]
                if action == 'route-fuel':
                    c.set_route_fuel(tid, staff, value('route_litres'), value('reserve_litres') or 2)
                elif action == 'break-pair':
                    c.break_pair(tid, value('returned'), staff)
                elif action == 'add-address':
                    c.add_address(tid, staff, value('address'), value('priority'), value('last_checked'))
                elif action == 'address-done':
                    c.confirm_address(tid, value('address_id'), staff, value('result') or 'checked')
                elif action == "propose":
                    c.propose(tid, staff)
                elif action == "accept":
                    c.accept(tid, vid, staff)
                elif action == "assign":
                    c.assign_by_hand(tid, vid, staff)
                elif action == "start":
                    c.start(tid, staff, (form.get("expected_return") or [""])[0])
                elif action == "done":
                    c.complete(tid, staff, value('fuel_used_litres'))
                elif action == "not_done":
                    c.mark_not_done(tid, staff, (form.get("reason") or [""])[0], value("fuel_used_litres"))
                elif action == "refuse":
                    c.refuse(tid, vid, staff, (form.get("reason") or [""])[0])
                elif action == "withdraw":
                    c.withdraw(tid, staff, value("reason"))
                else:
                    return Response(page("Not found", "", c), "404 Not Found")
                return redirect(f"/tasks/{quote(tid)}", staff)
    except ExcludedTaskError as e:
        return _form_error(c, parts, form, staff, "REFUSED: " + str(e), "422 Unprocessable Entity")
    except (CoordinatorError, sqlite3.DatabaseError) as e:
        return _form_error(c, parts, form, staff, str(e), "400 Bad Request")
    return Response(page("Not found", "", c), "404 Not Found")


# -- Lilit sign-ups and QR check-in (ticket 16) --------------------------------
def lilit_page(c: Coordinator, staff: str, error: str = "", qr: str = "") -> str:
    rows = "".join(
        f"<tr><td><a href='/lilit/{_e(i['lilit_id'])}'>{_e(i['profile']['name'])}</a></td>"
        f"<td>{_e(i['profile'].get('district', ''))}</td><td>{_e(i['source'])}</td>"
        f"<td>{_e(i['received_at'])}</td></tr>" for i in c.pending_lilit_intakes())
    table = (f"<table><tr><th>Name</th><th>District</th><th>From</th><th>Received</th></tr>{rows}</table>"
             if rows else "<p>No sign-ups are waiting.</p>")
    body = f"""<p>Scan the volunteer's Lilit card (tab "Moja karta"). A scanner types the code into the box;
you can also paste it. Volunteers never check themselves in.</p>
<form method="post" action="/lilit/scan">{staff_field(staff)}
<p><label>QR code <textarea name="qr" rows="3" cols="70" required autofocus>{_e(qr)}</textarea></label></p>
<button>Find volunteer</button></form>
<h2>Sign-ups waiting for completion</h2>
<p>These people signed up on their phones. They are not volunteers yet and are never proposed for tasks
until a staff member completes their record in person.</p>{table}"""
    return page("Lilit check-in", body, c, error)


def _lilit_form(prefill: dict) -> Dict[str, List[str]]:
    f = prefill["fields"]
    yn = lambda v: ["yes" if v else "no"] if isinstance(v, bool) else []
    form = {"name": [f["name"]], "contact": [f["contact"]], "home_street": [f["home_street"]],
            "skills": list(f["skills"]), "languages": [", ".join(f["languages"])],
            "experience": [", ".join(f["experience"])], "constraints": [f["constraints"]],
            "can_carry_20kg": yn(f["can_carry_20kg"]), "can_climb_10_floors": yn(f["can_climb_10_floors"])}
    for key in ("car", "bike"):
        if f["own_resources"].get(key):
            form[key] = ["1"]
    return form


ENERGY_FIELD = ("<p><label>Energy now, asked of the volunteer (1 exhausted – 5 fresh) "
                "<input name='energy' type='number' min='1' max='5' required></label></p>")


def lilit_intake_page(c: Coordinator, lilit_id: str, staff: str, error: str = "", form=None) -> str:
    intake = c.lilit_intake(lilit_id)
    name = intake["profile"]["name"]
    if intake["complete"]:
        vid = intake["volunteer_id"]
        body = (f"<p class='ok'>{_e(name)} is volunteer <a href='/volunteers'>{_e(vid)}</a>.</p>"
                f"<form method='post' action='/lilit/{_e(lilit_id)}/check-in'>{staff_field(staff)}{ENERGY_FIELD}"
                "<button>Check in</button></form><p><a href='/lilit'>Scan the next card</a></p>")
        return page(f"Check in {name}", body, c, error)
    pre = c.lilit_prefill(lilit_id)
    form = form or _lilit_form(pre)
    suggested = pre["suggested_skills"]
    notes = "".join(f"<li>{_e(m)}</li>" for m in pre["missing"])
    extra = ""
    if suggested or pre["suggested_languages"]:
        extra += ("<p>The local model suggested: <mark>" + _e(", ".join(suggested + pre["suggested_languages"]))
                  + "</mark>. They are not ticked: ask the volunteer, and tick only what they confirm.</p>")
    if pre["unrecognised"]:
        extra += "<p>Not recognised from the sign-up: " + _e("; ".join(pre["unrecognised"])) + "</p>"
    body = f"""<p>{_e(name)} signed up {'on the Lilit app' if intake['source'] == 'app' else 'from a scanned card only'}.
Check every field with the volunteer in person. All skills stay unverified until you tick
"verified against a document".</p>
<div class="err"><p>Still needed:</p><ul>{notes}</ul></div>{extra}
<form method="post" action="/lilit/{_e(lilit_id)}/complete">{staff_field(staff)}
{registration_fields(form, suggested)}{ENERGY_FIELD}<button>Register and check in</button></form>"""
    return page(f"Complete sign-up: {name}", body, c, error)


def _energy(form) -> str:
    value = (form.get("energy") or [""])[0].strip()
    if value not in ("1", "2", "3", "4", "5"):
        raise CoordinatorError("energy is required: a self-report from 1 (exhausted) to 5")
    return value


def _form_error(c, parts, form, staff, message, status) -> Response:
    if parts == ['lilit', 'scan']:
        return Response(lilit_page(c, staff, message, (form.get('qr') or [''])[0]), status)
    if len(parts) == 3 and parts[0] == 'lilit':
        try:
            return Response(lilit_intake_page(c, parts[1], staff, message,
                                              form if parts[2] == 'complete' else None), status)
        except CoordinatorError:
            pass
    if parts and parts[0] == 'voice':
        return Response(voice_page(c, staff, message, (form.get('text') or [''])[0]), status)
    if parts == ["volunteers"]:
        return Response(volunteers_page(c, staff, message, form), status)
    if parts and parts[0] == 'paper':
        return Response(paper_page(c, staff, message), status)
    if parts == ["tasks"]:
        return Response(tasks_page(c, staff, message, form), status)
    if len(parts) >= 2 and parts[0] == "tasks":
        try:
            return Response(task_page(c, parts[1], staff, message), status)
        except (CoordinatorError, ExcludedTaskError):
            pass
    return Response(page("Error", "", c, message), status)


def serve(db_path: str, host: str = "127.0.0.1", port: int = 8765, phone_api: bool = False,
          phone_host: str = "0.0.0.0", phone_port: int = 8000, skill_model: bool = True) -> None:
    from wsgiref.simple_server import make_server
    Coordinator(db.connect(db_path)).conn.close()  # fail fast if not initialised
    try:
        httpd = make_server(host, port, make_app(db_path))
    except OSError as e:
        raise CoordinatorError(f"cannot listen on {host}:{port}: {e}")
    phone = None
    if phone_api:  # ticket 16: separate listener, sign-ups and catalog only
        from .phone_api import start_phone_server
        phone = start_phone_server(db_path, phone_host, phone_port, skill_model)
        print(f"Lilit phone API on http://{phone_host}:{phone_port}/ (sign-ups only"
              f"{', skill model on' if skill_model else ''})")
    with httpd:
        print(f"BHL coordinator on http://{host}:{port}/ (offline, Ctrl+C to stop)")
        httpd.timeout = 1
        monitor = Coordinator.open(db_path)
        try:
            while True:
                monitor.check_overdue()
                monitor.check_needs()
                monitor.run_batches()
                httpd.handle_request()
        finally:
            monitor.conn.close()
            if phone:
                phone.shutdown()
