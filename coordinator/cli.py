"""Command-line entry point: python3 -m coordinator --db PATH <command> ..."""
from __future__ import annotations

import argparse
import json
import os
import sys
import sqlite3
import getpass
from pathlib import Path
from typing import List, Optional

from .catalog import CATALOG
from .needs import CATEGORIES, HEALTH_LEVELS, VISIT_RESULTS
from .safety import ExcludedTaskError
from .service import Coordinator, CoordinatorError, init_point

DEFAULT_DB = os.environ.get("BHL_DB", os.path.join("data", "point.sqlite"))
FIXTURE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                       "fixtures", "demo_point.json")


def _csv(value: Optional[str]) -> List[str]:
    if value is None:
        return []
    return [] if value.strip().lower() == "none" else [s.strip() for s in value.split(",") if s.strip()]


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="python3 -m coordinator",
                                description="Offline volunteer coordinator for one aid point.")
    p.add_argument("--db", default=DEFAULT_DB, help=f"SQLite file for this point (default {DEFAULT_DB}; env BHL_DB)")
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("init", help="create the point database")
    s.add_argument("--point-id", required=True)
    s.add_argument("--point-name", required=True)

    s.add_argument('--hq', action='store_true', help='fresh read-only HQ aggregator')

    for command in ('sync-export', 'sync-import'):
        s = sub.add_parser(command, help='encrypted offline runner exchange')
        s.add_argument('file', help='encrypted USB container path')
        s.add_argument('--as', dest='actor', required=True)
        s.add_argument('--passphrase-file', help='local protected UTF-8 file; otherwise prompt securely')
        if command == 'sync-export':
            s.add_argument('--since', type=int, default=0, help='cursor from previous successful export from this store')
            s.add_argument('--limit', type=int, default=5000, help='maximum changes in this container (1–50000)')
    s = sub.add_parser('sync-view', help='read-only merged point data')
    s.add_argument('--table')
    s = sub.add_parser('point-request')
    s.add_argument('recipient')
    s.add_argument('text')
    s.add_argument('--as', dest='actor', required=True)
    s = sub.add_parser('accept-point-request')
    s.add_argument('request_id')
    s.add_argument('--as', dest='actor', required=True)

    s = sub.add_parser('revise-need', help='audited shared registry field correction')
    s.add_argument('need_id')
    s.add_argument('--as', dest='actor', required=True)
    for field in ('name', 'address', 'category', 'health', 'age', 'floor', 'living-alone', 'check-type'):
        s.add_argument('--' + field)

    sub.add_parser("catalog", help="list task types")

    s = sub.add_parser("register-volunteer", help="register a volunteer (6 required fields)")
    s.add_argument("--as", dest="actor", required=True, help="staff member entering the data")
    s.add_argument("--name", required=True)
    s.add_argument("--contact", required=True)
    s.add_argument("--home-street", required=True, help="home location: street (required)")
    s.add_argument("--home-building", default="")
    s.add_argument("--home-stairwell", default="")
    s.add_argument("--skills", required=True, help="comma list, or 'none'")
    s.add_argument("--verified-skills", default="", help="comma list of skills checked against a document")
    s.add_argument("--can-carry-20kg", required=True, choices=["yes", "no"])
    s.add_argument("--can-climb-10-floors", required=True, choices=["yes", "no"])
    s.add_argument("--cold-tolerance-hours", required=True, type=float)
    s.add_argument("--availability", required=True, help="comma list of daily windows, e.g. 08:00-12:00,18:00-22:00")
    s.add_argument("--vetting", default="none")
    s.add_argument("--languages", default="")
    s.add_argument("--experience", default="")
    s.add_argument("--car", action="store_true")
    s.add_argument("--torch", action="store_true")
    s.add_argument("--charged-phone", action="store_true")
    s.add_argument("--fuel-litres", type=float)
    s.add_argument("--constraints", default="")

    sub.add_parser('fuel', help='show local holdings, reservations and HQ relay request history')
    s = sub.add_parser('record-fuel', help='record measured holdings; never procure or send messages')
    s.add_argument('--litres', required=True)
    s.add_argument('--volunteer', help='omit for shared pool')
    s.add_argument('--as', dest='actor', required=True)
    s = sub.add_parser('route-fuel', help='estimate full trip consumption plus reserve')
    s.add_argument('task_id')
    s.add_argument('--route-litres', required=True)
    s.add_argument('--reserve-litres', default='2')
    s.add_argument('--as', dest='actor', required=True)
    s = sub.add_parser('ingest-procedures', help='index a local UTF-8 Markdown procedure document')
    s.add_argument('document_id')
    s.add_argument('path')
    s.add_argument('--as', dest='actor', required=True)
    s = sub.add_parser('ask-procedures', help='retrieve exact source sections offline')
    s.add_argument('question')
    s.add_argument('--as', dest='actor', required=True)
    sub.add_parser('procedures', help='list current indexed document revisions')
    s = sub.add_parser('ask', help='offline coordinator chat; tool results only, no assignment authority')
    s.add_argument('question')
    s.add_argument('--as', dest='actor', required=True)
    s = sub.add_parser('acp', help='Agent Client Protocol over stdio (JetBrains AI Chat); acceptances need permission')
    s.add_argument('--as', dest='actor', required=True, help='staff name recorded for every action')
    s = sub.add_parser('plan-day', help='morning plan: rules filter, local model chooses; assigns nobody (approve in ACP: "plan dnia")')
    s.add_argument('--as', dest='actor', required=True)
    s = sub.add_parser('voice-intake', help='prepare a Polish voice draft; confirm separately in the web form')
    s.add_argument('--as', dest='actor', required=True)
    source = s.add_mutually_exclusive_group(required=True)
    source.add_argument('--audio', help='mono 16 kHz PCM16 WAV file')
    source.add_argument('--transcript-file', help='manual UTF-8 transcript fallback, not STT')
    s = sub.add_parser('announce', help='generate offline announcement WAV; play separately')
    s.add_argument('--as', dest='actor', required=True)
    s.add_argument('--text', required=True)
    s.add_argument('--output', required=True)
    s.add_argument('--confirm', action='store_true', help='staff reviewed and approved this exact text')
    sub.add_parser("volunteers", help="list volunteers")

    s = sub.add_parser("check-in", help="record energy self-report at shift check-in")
    s.add_argument("volunteer_id")
    s.add_argument("--fuel-litres", help="measured current holdings at check-in")
    s.add_argument("--energy", required=True, type=int, choices=range(1, 6))
    s.add_argument("--as", dest="actor", required=True)

    s = sub.add_parser("rest", help="record completed rest at a heating point")
    s.add_argument("volunteer_id")
    s.add_argument("--start", required=True)
    s.add_argument("--end", required=True)
    s.add_argument("--site", required=True)
    s.add_argument("--hot-meal", required=True, choices=["yes", "no"])
    s.add_argument("--as", dest="actor", required=True)

    s = sub.add_parser("fatigue", help="show derived hours and energy")
    s.add_argument("volunteer_id")
    sub.add_parser("alerts", help="check overdue volunteers and show active local relay alerts")


    s = sub.add_parser("create-task", help="open a task instance from the catalog")
    s.add_argument("type_id")
    s.add_argument("--as", dest="actor", required=True)
    s.add_argument("--start", required=True, help="e.g. 2026-12-05T14:00")
    s.add_argument("--end", help="end of the time block (rounds and point tasks)")
    s.add_argument("--route-fuel-litres", help="full trip consumption in litres; required for driver eligibility")
    s.add_argument("--reserve-fuel-litres", default="2")
    s.add_argument("--deadline", help="explicit local deadline; within 1 h triggers an immediate proposal")
    s.add_argument("--duration-minutes", type=int, help="trip duration (transport)")
    for f in ("description", "street", "building", "stairwell", "site", "origin", "destination"):
        s.add_argument("--" + f, default="")

    for command in ('break-pair', 'address-done', 'add-address', 'confirm-return', 'light'):
        s = sub.add_parser(command)
        s.add_argument('entity_id', help='task id, or volunteer id for return/light')
        s.add_argument('--as', dest='actor', required=True)
        if command == 'break-pair':
            s.add_argument('--returned', required=True, help='partner already returned; other must stop and return')
        elif command == 'address-done':
            s.add_argument('--address-id', required=True, type=int)
        elif command == 'add-address':
            s.add_argument('--address', required=True)
            s.add_argument('--priority', type=int, default=0)
            s.add_argument('--last-checked')
        elif command == 'light':
            s.add_argument('--torch', required=True, choices=['yes', 'no'])
            s.add_argument('--charged-phone', required=True, choices=['yes', 'no'])
    s = sub.add_parser('register-need', help='register a person with logistical vulnerability levels, never diagnoses')
    s.add_argument('--as', dest='actor', required=True)
    for key in ('name', 'address'):
        s.add_argument('--' + key, required=True)
    s.add_argument('--category', choices=CATEGORIES, required=True)
    s.add_argument('--health', choices=HEALTH_LEVELS, required=True)
    s.add_argument('--age', type=int, required=True)
    s.add_argument('--floor', type=int, required=True)
    s.add_argument('--living-alone', choices=['yes', 'no'], required=True)
    s.add_argument('--check-type', choices=['SEN-1', 'SEN-2'], default='SEN-1')
    s.add_argument('--last-checked')
    sub.add_parser('needs', help='staff registry with explained priority')
    sub.add_parser('volunteer-needs', help='address, name and category only')
    s = sub.add_parser('visit', help='record a registry visit; unsafe results escalate')
    s.add_argument('need_id')
    s.add_argument('--as', dest='actor', required=True)
    s.add_argument('--result', choices=VISIT_RESULTS, required=True)
    s = sub.add_parser('link-need', help='add a registry person to a matching round')
    s.add_argument('task_id')
    s.add_argument('need_id')
    s.add_argument('--as', dest='actor', required=True)
    s = sub.add_parser('resolve-escalation', help='staff confirm services handling; never assigns work')
    s.add_argument('escalation_id', type=int)
    s.add_argument('--as', dest='actor', required=True)
    s.add_argument('--confirmation', required=True)
    sub.add_parser('escalations', help='check and list local emergency relay instructions')
    sub.add_parser("tasks", help="list task instances")

    s = sub.add_parser("check", help="show eligibility without recording anything")
    s.add_argument("task_id")

    s = sub.add_parser("propose", help="run the eligibility check and record the candidate list")
    s.add_argument("task_id")
    s.add_argument("--as", dest="actor", required=True)

    s = sub.add_parser("accept", help="a human accepts one proposed candidate")
    s.add_argument("task_id")
    s.add_argument("volunteer_id")
    s.add_argument("--as", dest="actor", required=True)

    s = sub.add_parser("assign-by-hand", help="assign an OTHER task to a volunteer")
    s.add_argument("task_id")
    s.add_argument("volunteer_id")
    s.add_argument("--as", dest="actor", required=True)

    s = sub.add_parser("start", help="check-out: the assigned volunteer starts the task")
    s.add_argument("--expected-return", help="defaults to planned end or actual start plus duration")
    s.add_argument("task_id")
    s.add_argument("--as", dest="actor", required=True)

    s = sub.add_parser("done", help="confirm a started task as done")
    s.add_argument("--fuel-used-litres", help="actual consumption; defaults to route estimate")
    s.add_argument("task_id")
    s.add_argument("--as", dest="actor", required=True)

    s = sub.add_parser("not-done", help="confirm a started task as not done; it goes back to the queue")
    s.add_argument("--fuel-used-litres", help="actual consumption, including unsuccessful trips")
    s.add_argument("task_id")
    s.add_argument("--reason", required=True, help="why it was not done, e.g. 'no answer at the door'")
    s.add_argument("--as", dest="actor", required=True)

    s = sub.add_parser("reenter", help="re-enter a confirmation from paper with the times on the sheet")
    s.add_argument("task_id")
    s.add_argument("outcome", choices=["done", "not_done"])
    s.add_argument("--returned-at", required=True, help="return time written on the sheet")
    s.add_argument("--checked-out-at", help="check-out time from the sheet (required if not started live)")
    s.add_argument("--expected-return", help="defaults as for a live check-out")
    s.add_argument("--reason", default="", help="required for not_done")
    s.add_argument("--fuel-used-litres")
    s.add_argument("--paper-ref", default="", help="sheet number or reference")
    s.add_argument("--as", dest="actor", required=True)

    s = sub.add_parser("refuse", help="record that a proposed or assigned volunteer declines (no reliability penalty)")
    s.add_argument("task_id")
    s.add_argument("volunteer_id")
    s.add_argument("--reason", default="")
    s.add_argument("--as", dest="actor", required=True)

    s = sub.add_parser("withdraw", help="withdraw an unassigned task, e.g. a round whose time block passed")
    s.add_argument("task_id")
    s.add_argument("--reason", required=True)
    s.add_argument("--as", dest="actor", required=True)

    s = sub.add_parser("scale-report", help="recommend what to drop or stretch (changes nothing)")
    s.add_argument("--json", action="store_true")
    s = sub.add_parser("adopt-check-policy", help="a named staff decision: SEN-1 check intervals by priority tier")
    group = s.add_mutually_exclusive_group(required=True)
    group.add_argument("--tiers", help="name:min_priority:hours,... e.g. top:16:24,middle:10:48,low:0:72")
    group.add_argument("--from-report", action="store_true", help="adopt the scale report's recommendation")
    s.add_argument("--drop", default="", help="task types to pause in batch planning: ORD-3,HEAT-4")
    s.add_argument("--note", default="")
    s.add_argument("--as", dest="actor", required=True)
    sub.add_parser("check-policy", help="show the check intervals in force")

    s = sub.add_parser("simulate", help="tabletop: synthetic city run with the model off and on (ticket 15)")
    s.add_argument("--volunteers", type=int, default=500)
    s.add_argument("--needs", type=int, default=5000)
    s.add_argument("--hours", type=int, default=72)
    s.add_argument("--seed", type=int, default=15)
    s.add_argument("--modes", default="off,stand-in", help="off, stand-in (no inference) and/or local")
    s.add_argument("--out", default=os.path.join("data", "tabletop"), help="directory for the point files")
    s.add_argument("--no-policy", action="store_true", help="do not adopt the scale report's policy")
    s.add_argument("--json", action="store_true")

    sub.add_parser("queue", help="explained deadline, severity and age order")
    sub.add_parser("batch", help="run due hourly and immediate proposal batches; human acceptance still required")

    s = sub.add_parser("audit", help="print the append-only event log")
    s.add_argument("--entity", help="only events for this task or volunteer id")

    s = sub.add_parser("seed-demo", help="load synthetic demo volunteers and tasks")
    s.add_argument("--fixture", default=FIXTURE)

    s = sub.add_parser("serve", help="run the local web UI")
    s.add_argument("--host", default="127.0.0.1")
    s.add_argument("--port", type=int, default=8765)
    s.add_argument("--phone-api", action="store_true",
                   help="also accept Lilit phone sign-ups on the point's Wi-Fi (ticket 16)")
    s.add_argument("--phone-host", default="0.0.0.0")
    s.add_argument("--phone-port", type=int, default=8000)
    s.add_argument("--no-skill-model", action="store_true",
                   help="dictionary only: do not ask the local Ollama model about unrecognised skills")
    return p


def _print_eligibility(c: Coordinator, tid: str, stored=False) -> None:
    r = c.check_eligibility(tid)
    print(f"{tid} {r.ttype.id} {r.ttype.name} [{r.task['status']}]")
    if r.ttype.manual_only:
        print("  OTHER task: never proposed automatically, assign by hand.")
        return
    names = {v.id: v.name for v in c.list_volunteers()}
    rk = json.loads(c.latest_proposal(tid)["ranking"]) if stored else r.ranking
    if rk.get("model"):
        print("Local model: " + rk["model"]["status"] + ("; " + rk["model"]["failure"] if rk["model"].get("failure") else ""))
    print("Rule order: " + " > ".join(rk["rules"]))
    cands = rk["candidates"]
    print(f"Top {rk['top_n']} candidates:" if cands else "No eligible candidates.")
    for cd in cands[:rk["top_n"]]:
        print(f"  #{cd['rank']} {cd['volunteer_id']}  {names[cd['volunteer_id']]}: {cd['reason']}" + (f"; pair with {rk['partners'][cd['volunteer_id']]}" if cd['volunteer_id'] in rk.get('partners', {}) else ''))
    if len(cands) > rk["top_n"]:
        print("Other eligible (staff may pick another): "
              + ", ".join(f"#{cd['rank']} {cd['volunteer_id']}" + (f" + {rk['partners'][cd['volunteer_id']]}" if cd['volunteer_id'] in rk.get('partners', {}) else '') for cd in cands[rk["top_n"]:]))
    for s in rk["strong_excluded"]:
        print(f"  strong candidate excluded {s['volunteer_id']} {names[s['volunteer_id']]}"
              f" (would rank #{s['would_rank']}): {'; '.join(s['excluded_by'])}")
    for vid, reasons in r.excluded.items():
        print(f"  not eligible {vid}: {'; '.join(reasons)}")


def _reliability(r: dict) -> str:
    if r["reliability"] is None:
        return f"- (no closed tasks, {r['refusals']} refusals)"
    return f"{r['reliability']:.0%} ({r['done']}/{r['closed']} closed, {r['refusals']} refusals)"


def seed_demo(c: Coordinator, path: str) -> None:
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    actor = data["staff"]
    for v in data["volunteers"]:
        print(c.register_volunteer(actor, **v), v["name"])
    for t in data["tasks"]:
        t = dict(t)
        print(c.create_task(actor, t.pop("type_id"), **t))


def run(argv: Optional[List[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.cmd == "init":
            if os.path.dirname(args.db):
                os.makedirs(os.path.dirname(args.db), exist_ok=True)
            init_point(args.db, args.point_id, args.point_name, hq=args.hq)
            print(f"initialised {args.db} for point {args.point_id}")
            return 0
        if args.cmd == "simulate":
            from .simulation import ScenarioConfig, format_tabletop, run_tabletop
            os.makedirs(args.out, exist_ok=True)
            cfg = ScenarioConfig(volunteers=args.volunteers, needs=args.needs, hours=args.hours,
                                 seed=args.seed, adopt_policy=not args.no_policy)
            result = run_tabletop(args.out, cfg, modes=[m.strip() for m in args.modes.split(",") if m.strip()])
            print(json.dumps(result, default=str, ensure_ascii=False) if args.json else format_tabletop(result))
            return 0
        if args.cmd == "catalog":
            for t in CATALOG.values():
                gates = ", ".join(filter(None, [
                    "skill: " + "/".join(t.skills_any) if t.skills_any else "",
                    f"vetting>={t.vetting_min}" if t.vetting_min != "none" else "",
                    "car" if t.needs_car else "", "hand-assigned" if t.manual_only else ""]))
                print(f"{t.id:7} {t.unit:6} {t.effort:8} {t.name}" + (f"  [{gates}]" if gates else ""))
            return 0

        c = Coordinator.open(args.db)
        if args.cmd in ('sync-export', 'sync-import'):
            from .sync import MAX_CONTAINER
            password = Path(args.passphrase_file).read_text(encoding='utf-8').rstrip('\r\n') if args.passphrase_file else getpass.getpass('Source point passphrase: ')
            if args.cmd == 'sync-export':
                data, cursor = c.export_sync(args.actor, password, args.since, args.limit)
                # Refuse overwrite; a failed write never advances a peer cursor.
                with open(args.file, 'xb') as target:
                    target.write(data)
                print(json.dumps({'cursor': cursor, 'bytes': len(data)}))
            else:
                with open(args.file, 'rb') as source:
                    data = source.read(MAX_CONTAINER + 1)
                print(json.dumps(c.import_sync(args.actor, data, password)))
        elif args.cmd == 'sync-view':
            print(json.dumps(c.sync_records(args.table), ensure_ascii=False, indent=2))
        elif args.cmd == 'revise-need':
            fields = {k: getattr(args, k) for k in ('name', 'address', 'category', 'health', 'age', 'floor', 'living_alone', 'check_type') if getattr(args, k) is not None}
            c.revise_need(args.need_id, args.actor, **fields)
            print('Registry correction recorded.')
        elif args.cmd == 'point-request':
            print(c.request_point(args.actor, args.recipient, args.text))
        elif args.cmd == 'accept-point-request':
            c.accept_point_request(args.request_id, args.actor)
            print('Receiving point accepted; assignments still require separate local human approval.')
        elif args.cmd == 'voice-intake':
            from .voice import MAX_AUDIO
            try:
                if args.audio:
                    with open(args.audio, 'rb') as source:
                        draft = c.voice_draft(args.actor, audio=source.read(MAX_AUDIO + 1))
                else:
                    with open(args.transcript_file, encoding='utf-8') as source:
                        draft = c.voice_draft(args.actor, transcript=source.read(8001))
            except (OSError, UnicodeError) as exc:
                raise CoordinatorError('Cannot read local intake file: ' + str(exc))
            draft['review_path'] = '/voice/intake/' + draft['id']
            print(json.dumps(draft, ensure_ascii=False))
        elif args.cmd == 'announce':
            audio = c.announcement(args.actor, args.text, args.confirm)
            try:
                with open(args.output, 'xb') as destination:
                    destination.write(audio)
            except OSError as exc:
                raise CoordinatorError('Cannot save announcement (existing files are preserved): ' + str(exc))
            print('Generated offline WAV; staff must play it separately: ' + args.output)
        elif args.cmd == 'ask':
            print(json.dumps(c.ask_agent(args.actor, args.question), ensure_ascii=False))
        elif args.cmd == 'ingest-procedures':
            print(c.ingest_procedures(args.actor, args.document_id, args.path))
        elif args.cmd == 'ask-procedures':
            print(json.dumps(c.search_procedures(args.actor, args.question), ensure_ascii=False))
        elif args.cmd == 'procedures':
            print(json.dumps(c.procedure_documents(), ensure_ascii=False))
        elif args.cmd == 'fuel':
            print(json.dumps({'balances': [c.fuel_balance()] + [c.fuel_balance(v.id) for v in c.list_volunteers()],
                             'requests': c.fuel_requests(), 'delivery': 'Local HQ relay history; staff must contact HQ by radio or phone.'}))
        elif args.cmd == 'record-fuel':
            c.record_fuel(args.actor, args.litres, args.volunteer)
        elif args.cmd == 'route-fuel':
            c.set_route_fuel(args.task_id, args.actor, args.route_litres, args.reserve_litres)
        elif args.cmd == 'register-need':
            print(c.register_need(args.actor, name=args.name, address=args.address, category=args.category,
                health=args.health, age=args.age, floor=args.floor, living_alone=args.living_alone,
                last_checked_at=args.last_checked, check_type=args.check_type))
        elif args.cmd == 'needs':
            print(json.dumps(c.list_needs(), ensure_ascii=False))
        elif args.cmd == 'volunteer-needs':
            print(json.dumps(c.volunteer_needs(), ensure_ascii=False))
        elif args.cmd == 'visit':
            c.record_visit(args.need_id, args.actor, args.result)
        elif args.cmd == 'link-need':
            print(c.link_need(args.task_id, args.need_id, args.actor))
        elif args.cmd == 'resolve-escalation':
            c.resolve_escalation(args.escalation_id, args.actor, args.confirmation)
        elif args.cmd == 'break-pair':
            c.break_pair(args.entity_id, args.returned, args.actor)
            print('Pair broken; unfinished addresses queued. Remaining volunteer must stop and return.')
        elif args.cmd == 'add-address':
            print(c.add_address(args.entity_id, args.actor, args.address, args.priority, args.last_checked))
        elif args.cmd == 'address-done':
            c.confirm_address(args.entity_id, args.address_id, args.actor)
        elif args.cmd == 'confirm-return':
            c.confirm_return(args.entity_id, args.actor)
        elif args.cmd == 'light':
            c.record_light(args.entity_id, args.actor, args.torch, args.charged_phone)
        elif args.cmd == 'escalations':
            print('Local relay queue: staff must contact emergency services by radio or phone.')
            print(json.dumps(c.escalations(), ensure_ascii=False))
        elif args.cmd == "register-volunteer":
            resources = {'torch': args.torch, 'charged_phone': args.charged_phone}
            if args.car:
                resources["car"] = True
            if args.fuel_litres is not None:
                resources["fuel_litres"] = args.fuel_litres
            vid = c.register_volunteer(
                args.actor, name=args.name, contact=args.contact, home_street=args.home_street,
                home_building=args.home_building, home_stairwell=args.home_stairwell,
                skills=_csv(args.skills), verified_skills=_csv(args.verified_skills),
                can_carry_20kg=args.can_carry_20kg, can_climb_10_floors=args.can_climb_10_floors,
                cold_tolerance_hours=args.cold_tolerance_hours,
                availability=_csv(args.availability), vetting=args.vetting,
                languages=_csv(args.languages), experience=_csv(args.experience),
                own_resources=resources, constraints=args.constraints)
            print(vid)
        elif args.cmd == "check-in":
            c.check_in(args.volunteer_id, args.actor, args.energy, args.fuel_litres)
            print("check-in recorded")
        elif args.cmd == "rest":
            c.record_rest(args.volunteer_id, args.actor, started_at=args.start, ended_at=args.end,
                          site=args.site, hot_meal=args.hot_meal)
            print("rest recorded")
        elif args.cmd == "fatigue":
            c.get_volunteer(args.volunteer_id)
            print(json.dumps(c.fatigue_status(args.volunteer_id), sort_keys=True))
        elif args.cmd == "alerts":
            c.check_overdue()
            print(json.dumps(c.active_alerts(), ensure_ascii=False))
        elif args.cmd == "volunteers":
            for v in c.list_volunteers():
                skills = ",".join(s + ("*" if ok else "") for s, ok in sorted(v.skills.items())) or "-"
                print(f"{v.id}  {v.name}  skills={skills}  vetting={v.vetting}  avail={','.join(v.availability)}"
                      f"  reliability={_reliability(c.reliability(v.id))}")
        elif args.cmd == "create-task":
            print(c.create_task(
                args.actor, args.type_id, starts_at=args.start, ends_at=args.end,
                duration_minutes=args.duration_minutes, description=args.description,
                street=args.street, building=args.building, stairwell=args.stairwell,
                site=args.site, origin=args.origin, destination=args.destination, deadline=args.deadline,
                route_fuel_litres=args.route_fuel_litres, reserve_fuel_litres=args.reserve_fuel_litres))
        elif args.cmd == "tasks":
            for t in c.list_tasks():
                print(f"{t['id']}  {t['type_id']:7} {t['status']:9} {t['starts_at']}..{t['ends_at']}"
                      f"  {t['assigned_volunteer_id'] or ''}")
        elif args.cmd == "check":
            _print_eligibility(c, args.task_id)
        elif args.cmd == "propose":
            pid = c.propose(args.task_id, args.actor)
            print(f"proposal {pid} recorded (nobody is assigned until a human accepts)")
            _print_eligibility(c, args.task_id, stored=True)
        elif args.cmd == "accept":
            c.accept(args.task_id, args.volunteer_id, args.actor)
            print(f"{args.task_id} assigned to " + ", ".join(a["volunteer_id"] for a in c.current_assignments(args.task_id)) + f", accepted by {args.actor}")
        elif args.cmd == "assign-by-hand":
            c.assign_by_hand(args.task_id, args.volunteer_id, args.actor)
            print(f"{args.task_id} assigned by hand to " + ", ".join(a["volunteer_id"] for a in c.current_assignments(args.task_id)) + f" by {args.actor}")
        elif args.cmd == "start":
            c.start(args.task_id, args.actor, args.expected_return)
            print(f"{args.task_id} in progress (started, recorded by {args.actor})")
        elif args.cmd == "done":
            c.complete(args.task_id, args.actor, args.fuel_used_litres)
            vid = c.outcomes(args.task_id)[-1]["volunteer_id"]
            print(f"{args.task_id} done; {vid} reliability {_reliability(c.reliability(vid))}")
        elif args.cmd == "not-done":
            vid = c.current_assignment(args.task_id)["volunteer_id"]
            c.mark_not_done(args.task_id, args.actor, args.reason, args.fuel_used_litres)
            print(f"{args.task_id} not done ({args.reason}); back in the queue. "
                  f"{vid} reliability {_reliability(c.reliability(vid))}")
        elif args.cmd == "reenter":
            r = c.reenter_confirmation(args.task_id, args.actor, args.outcome, returned_at=args.returned_at,
                                       reason=args.reason, checked_out_at=args.checked_out_at,
                                       expected_return=args.expected_return,
                                       fuel_used_litres=args.fuel_used_litres, paper_ref=args.paper_ref)
            print(f"{args.task_id} re-entered from paper as {args.outcome}; now {c.get_task(args.task_id)['status']}")
            for b in r["breaches"]:
                print(f"LIMIT BREACH {b['volunteer_id']}: {b['detail']}")
        elif args.cmd == "refuse":
            c.refuse(args.task_id, args.volunteer_id, args.actor, args.reason)
            t = c.get_task(args.task_id)
            print(f"refusal by {args.volunteer_id} recorded; {args.task_id} is {t['status']}"
                  " (reliability unchanged)")
        elif args.cmd == "withdraw":
            c.withdraw(args.task_id, args.actor, args.reason)
            print(f"{args.task_id} withdrawn ({args.reason}); plan the work again in a new task")
        elif args.cmd == "scale-report":
            from .scale import format_scale_report
            report = c.point_scale_report()
            print(json.dumps(report, ensure_ascii=False) if args.json else format_scale_report(report))
        elif args.cmd == "adopt-check-policy":
            if args.from_report:
                rec = c.point_scale_report()["recommendation"]["policy"]
                tiers, dropped = rec["tiers"], rec["dropped_types"]
            else:
                parts = [t.split(":") for t in _csv(args.tiers)]
                if any(len(p) != 3 for p in parts):
                    raise CoordinatorError("tiers look like top:16:24,middle:10:48,low:0:72")
                tiers = [dict(zip(("name", "min_priority", "hours"), p)) for p in parts]
                dropped = _csv(args.drop)
            pid = c.adopt_check_policy(args.actor, tiers, dropped, args.note)
            print(f"check policy {pid} adopted by {args.actor}: " + json.dumps(c.check_policy()["tiers"]))
        elif args.cmd == "check-policy":
            policy = c.check_policy()
            print(json.dumps(policy, ensure_ascii=False) if policy else
                  "No check policy adopted: every SEN-1 person is checked within 24 h.")
        elif args.cmd == "batch":
            print(json.dumps({"proposals": c.run_batches(), "note": "Human acceptance required"}))
        elif args.cmd == "queue":
            for q in c.queue():
                t = q["task"]
                again = (f"  NOT DONE x{q['times_not_done']}: {q['last_not_done_reason']}"
                         if q["times_not_done"] else "")
                print(f"{t['id']}  {t['type_id']:7} {t['status']:9} waiting {q['age_minutes']} min"
                      f" (since {q['queued_since']}){again}; {q['priority']['reason']}")
        elif args.cmd == "audit":
            for e in c.audit_log(args.entity):
                print(f"{e['seq']:>4} {e['occurred_at']} {e['actor']:<12} {e['type']:<20} "
                      f"{e['entity_id']} {json.dumps(e['payload'], ensure_ascii=False)}")
        elif args.cmd == "seed-demo":
            seed_demo(c, args.fixture)
        elif args.cmd == "plan-day":
            from .planner import plan_day
            r = plan_day(c, args.actor)
            print(f"Plan for {r['tasks']} open task(s), made by {r['model'] or 'the rules'}; nobody assigned yet.")
            for p in r["plan"]:
                print(f"  {p['task_id']} -> {p['volunteer_id']}  [{p['source']}] {p['reason']}")
            for u in r["unstaffed"]:
                print(f"  {u['task_id']} {u['name']}: nobody free/eligible")
            for n in r["notes"]:
                print(f"  note: {n}")
            print('Approve in the IDE: type "plan dnia", or accept items one by one.')
        elif args.cmd == "acp":
            from .acp import serve_stdio
            c.conn.close()
            serve_stdio(args.db, args.actor)
        elif args.cmd == "serve":
            from .web import serve
            c.conn.close()
            serve(args.db, args.host, args.port, args.phone_api, args.phone_host, args.phone_port,
                  not args.no_skill_model)
        return 0
    except ExcludedTaskError as e:
        print(f"REFUSED: {e}", file=sys.stderr)
        return 3
    except (CoordinatorError, OSError, sqlite3.DatabaseError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2


def main() -> None:
    sys.exit(run())
