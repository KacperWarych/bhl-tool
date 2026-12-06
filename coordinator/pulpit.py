"""Coordinator dashboard: the panel's home page in Lilit colours.

One screen with what the coordinator needs at a glance: cases to relay to the
services, the task queue, the needs registry, Lilit sign-ups waiting for check-in
and the local model state. Read-only: every decision is made on its own page and
lands in the event log. The page makes no network calls and does not ask the model.
"""
from __future__ import annotations

import os
from datetime import datetime
from html import escape

from .catalog import CATALOG

# Lilit colours and layout (same as the app, ios/WolontariuszApp/Motyw.swift).
# Screen only: ticket 14 printouts stay black and white.
SCREEN_STYLE = """@media screen{
:root{--tlo:#0A0A0A;--panel:#0C0A09;--karta:#14100D;--braz:#3C2B20;--pomarancz:#EB670F;--pomarancz-jasny:#FF9D6B;
--zielony:#22C55E;--czerwony:#F0614D;--krem:#FFF8F3;--cieply:#FFE8D9;--tekst:#A3948B;--wyciszony:#8A7D74;
--linia:rgba(255,240,230,.09);--linia-mocna:rgba(255,240,230,.16)}
html{background:#0A0A0A}
body{max-width:1240px;margin:0 auto;padding:0 28px 64px;color:var(--cieply);
background:radial-gradient(900px 420px at 50% -120px,rgba(235,103,15,.28),rgba(235,103,15,.06) 55%,transparent 75%) no-repeat,#0A0A0A;
font:15px/1.5 -apple-system,BlinkMacSystemFont,'Segoe UI',Inter,system-ui,sans-serif;min-height:100vh}
a{color:var(--pomarancz-jasny)}a:hover{color:var(--krem)}
nav{display:flex;flex-wrap:wrap;align-items:center;gap:6px;padding:18px 0 16px;border-bottom:1px solid var(--linia);margin-bottom:28px}
nav strong{color:var(--krem);font-weight:600;margin-right:14px;letter-spacing:-.2px}
nav a{margin:0;padding:6px 12px;border-radius:999px;color:var(--tekst);text-decoration:none;font-size:13px;border:1px solid transparent}
nav a:hover{color:var(--cieply);background:var(--panel);border-color:var(--linia-mocna)}
nav a.tu{color:var(--cieply);background:var(--braz);border-color:rgba(255,157,107,.45)}
h1{font-weight:300;font-size:40px;letter-spacing:-1px;line-height:1.1;margin:8px 0 18px;color:var(--krem)}
h2{font-weight:400;font-size:22px;letter-spacing:-.3px;color:var(--krem);margin:28px 0 12px}
h3{font-weight:500;color:var(--krem)}
p{color:var(--cieply)}
table{border-collapse:separate;border-spacing:0;width:100%;background:var(--karta);border:1px solid var(--linia);border-radius:14px;overflow:hidden}
td,th{border:0;border-bottom:1px solid var(--linia);padding:10px 12px;color:var(--cieply)}
th{color:var(--pomarancz-jasny);font-weight:500;font-size:12px;letter-spacing:.6px;text-transform:uppercase;background:var(--panel)}
tr:last-child td{border-bottom:0}
input,select,textarea{background:var(--panel);color:var(--krem);border:1px solid var(--linia-mocna);border-radius:10px;padding:7px 10px;font:inherit}
input:focus,select:focus,textarea:focus{outline:2px solid rgba(235,103,15,.6);outline-offset:1px}
input[type=checkbox],input[type=radio]{accent-color:var(--pomarancz)}
button,input[type=submit]{background:linear-gradient(#6B3214,#3C2016);color:var(--krem);border:1px solid rgba(255,157,107,.6);
border-radius:999px;padding:8px 18px;font:inherit;font-weight:600;cursor:pointer;box-shadow:0 4px 14px rgba(235,103,15,.25)}
button:hover,input[type=submit]:hover{border-color:var(--pomarancz-jasny)}
fieldset,.box{background:var(--karta);border:1px solid var(--linia);border-radius:14px;padding:14px 16px}
legend{color:var(--pomarancz-jasny);padding:0 6px}
.err{background:#2A0F0B;border:1px solid #7A2C22;color:#FFD9D2;border-radius:12px;padding:10px 14px}
.ok{background:#0F2A18;border:1px solid #1D6B3A;color:#D6FBE3;border-radius:12px;padding:10px 14px}
.pulpit-naglowek{display:flex;justify-content:space-between;align-items:flex-end;gap:24px;flex-wrap:wrap}
.chip{display:inline-block;font:500 12px/1 ui-monospace,'SF Mono',Menlo,monospace;letter-spacing:1px;color:var(--pomarancz-jasny);
background:var(--braz);border:1px solid rgba(255,157,107,.25);border-radius:999px;padding:7px 12px}
.chip.zielony{color:var(--zielony);background:#0F2A18;border-color:rgba(34,197,94,.3)}
.chip.czerwony{color:var(--czerwony);background:#2A0F0B;border-color:rgba(240,97,77,.35)}
.podtytul{color:var(--tekst);margin:0}
.kafle{display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:14px;margin:24px 0 8px}
.kafel{display:block;text-decoration:none;background:linear-gradient(135deg,#14100D 45%,#2A160A);border:1px solid var(--linia);border-radius:16px;padding:16px 18px}
.kafel:hover{border-color:rgba(255,157,107,.45)}
.kafel .liczba{display:block;font-weight:300;font-size:38px;letter-spacing:-1px;line-height:1.1;color:var(--pomarancz-jasny)}
.kafel .opis{display:block;color:var(--cieply);font-size:14px}
.kafel .male{display:block;color:var(--wyciszony);font-size:12px;margin-top:2px}
.siatka{display:grid;grid-template-columns:1.25fr 1fr;gap:20px}
@media (max-width:900px){.siatka{grid-template-columns:1fr}}
.karta{background:linear-gradient(135deg,#14100D 45%,#2A160A);border:1px solid var(--linia);border-radius:16px;padding:18px 20px;margin-bottom:20px}
.karta h2{margin:0 0 12px}
.karta table{background:transparent;border:0;border-radius:0}
.karta th{background:transparent}
.etykieta{font:500 11px/1 ui-monospace,'SF Mono',Menlo,monospace;letter-spacing:1.4px;color:var(--pomarancz-jasny);text-transform:uppercase}
.pilne{background:#2A0F0B;border:1px solid #7A2C22;border-radius:16px;padding:14px 18px;margin:20px 0}
.pilne h2{color:#FFD9D2;margin:0 0 8px;font-size:18px}
.pilne li{color:#FFD9D2}
.cicho{color:var(--wyciszony)}
.punkty{white-space:nowrap;font-variant-numeric:tabular-nums;color:var(--krem);font-weight:600}
.skroty{display:flex;flex-wrap:wrap;gap:8px}
.skroty a{display:inline-block;padding:9px 14px;border-radius:999px;background:var(--panel);border:1px solid var(--linia-mocna);color:var(--cieply);text-decoration:none}
.skroty a:hover{border-color:rgba(255,157,107,.6)}
}"""

STATUS = {'open': 'waiting', 'proposed': 'proposal awaits approval', 'assigned': 'assigned',
          'in_progress': 'in the field', 'done': 'done', 'not_done': 'not done', 'withdrawn': 'withdrawn'}
KATEGORIE = {'welfare_check': 'welfare check', 'water': 'water', 'food': 'food',
             'warmth': 'warmth', 'transport': 'transport', 'care_support': 'care support'}
ZDROWIE = {'none': 'no special needs', 'vulnerable': 'vulnerable', 'dependent': 'dependent on help'}


def _e(value) -> str:
    return escape("" if value is None else str(value))


def _godzina(iso) -> str:
    if not iso:
        return "never"
    try:
        return datetime.fromisoformat(str(iso)).strftime("%d.%m %H:%M")
    except ValueError:
        return str(iso)


# Problem severity from the scenario register (spec.md, Problem column): K > W > S > N.
POZIOMY = {'K': 'K, critical', 'W': 'W, high', 'S': 'S, medium', 'N': 'N, low'}
POWODY = {'unchecked >24h': 'not checked for over 24 h', 'unknown check history': 'no record of the last check',
          'pair_broken': 'volunteer pair broken', 'pair_broken; near 24h unchecked': 'pair broken, close to 24 h unchecked',
          'pair_broken; unknown route history': 'pair broken, route history unknown'}


def _dlaczego(task, prio) -> str:
    """Short queue explanation (priority.py keeps the full one for the log)."""
    termin = task['deadline'] if 'deadline' in task.keys() else None
    czesci = []
    if prio.get('urgent'):
        czesci.append(f"deadline within 1 h ({_godzina(termin)})")
    czesci.append('severity: ' + POZIOMY.get(prio.get('severity'), str(prio.get('severity'))))
    if termin and not prio.get('urgent'):
        czesci.append('deadline ' + _godzina(termin))
    return '; '.join(czesci)


def stan_modelu() -> dict:
    """What is configured, without contacting the model (the page stays fast and offline)."""
    if os.environ.get('BHL_LLM', 'off').lower() != 'on':
        return {'wlaczony': False, 'opis': 'AI is off. Fallback: candidates are ranked by rules only.',
                'jak': 'Install Ollama, run: ollama pull qwen3.5:4b, then restart python3 start.py.'}
    if os.environ.get('BHL_LLM_RUNTIME', '').lower() == 'llama.cpp' or (
            os.environ.get('BHL_LLM_MODEL') and not os.environ.get('BHL_LLM_RUNTIME')):
        nazwa = os.path.basename(os.environ.get('BHL_LLM_MODEL', '')) or 'GGUF file'
        return {'wlaczony': True, 'opis': f'On: {nazwa} (llama.cpp).',
                'jak': 'The model only reorders and explains. Safety rules are always checked in code.'}
    nazwa = os.environ.get('BHL_OLLAMA_MODEL') or 'qwen3.5:4b'
    return {'wlaczony': True, 'opis': f'On: {nazwa} via Ollama on this laptop.',
            'jak': 'The model only reorders and explains. If it does not answer, rules take over.'}


def dashboard_page(c, staff: str, page) -> str:
    """Home page. `page` is the web.py template (nav, alerts, style)."""
    zadania = c.list_tasks()
    liczniki = {}
    for t in zadania:
        liczniki[t['status']] = liczniki.get(t['status'], 0) + 1
    kolejka = c.queue()
    potrzeby = c.list_needs()
    zapisy = c.pending_lilit_intakes()
    wolontariusze = c.list_volunteers()
    eskalacje = c.escalations()
    model = stan_modelu()

    # Urgent: needs-registry cases to relay to the services (overdue-volunteer alerts
    # are already shown by the page template at the top of every screen).
    pilne = ""
    if eskalacje:
        wiersze = "".join(
            f"<li><b>{_e(e.get('name') or e.get('need_id') or e.get('task_id') or '')}</b>"
            f"{', ' + _e(e.get('address')) if e.get('address') else ''}: {_e(POWODY.get(e.get('reason', ''), e.get('reason', '')))}</li>"
            for e in eskalacje[:6])
        pilne = (f"<section class='pilne' role='alert'><h2>Relay to emergency services: {len(eskalacje)}</h2>"
                 f"<ul>{wiersze}</ul><p class='cicho'>Relay by radio or phone. The app sends nothing itself.</p></section>")

    kafle = [
        (len(kolejka), 'tasks waiting', 'open or proposed', '/queue'),
        (liczniki.get('proposed', 0), 'proposals to approve', 'a person accepts', '/tasks'),
        (liczniki.get('in_progress', 0), 'in the field', 'volunteers out of the point', '/tasks'),
        (len(wolontariusze), 'volunteers', 'registered at this point', '/volunteers'),
        (len(zapisy), 'Lilit sign-ups', 'to complete at check-in', '/lilit'),
        (len(potrzeby), 'people in registry', 'who need help', '/needs'),
    ]
    kafle_html = "".join(
        f"<a class='kafel' href='{href}'><span class='liczba'>{n}</span><span class='opis'>{_e(opis)}</span>"
        f"<span class='male'>{_e(male)}</span></a>" for n, opis, male, href in kafle)

    if kolejka:
        wiersze = "".join(
            f"<tr><td class='punkty'><a href='/tasks/{_e(q['task']['id'])}'>{_e(q['task']['id'])}</a></td>"
            f"<td>{_e(CATALOG[q['task']['type_id']].name if q['task']['type_id'] in CATALOG else q['task']['type_id'])}"
            f"<br><span class='cicho'>{_e(_dlaczego(q['task'], q['priority']))}</span></td>"
            f"<td>{_e(STATUS.get(q['task']['status'], q['task']['status']))}</td>"
            f"<td class='punkty'>{q['age_minutes']} min</td></tr>"
            for q in kolejka[:7])
        kolejka_html = (f"<table><tr><th>Task</th><th>What and why now</th><th>Status</th><th>Waiting</th></tr>"
                        f"{wiersze}</table>")
    else:
        kolejka_html = "<p class='cicho'>Nothing is waiting. Add a task under <a href='/tasks'>Tasks</a>.</p>"

    if potrzeby:
        wiersze = "".join(
            f"<tr><td class='punkty'>{n['priority']}</td><td>{_e(n['name'])}<br>"
            f"<span class='cicho'>{_e(n['address'])}</span></td>"
            f"<td>{_e(KATEGORIE.get(n['category'], n['category']))}<br>"
            f"<span class='cicho'>{_e(ZDROWIE.get(n['health'], n['health']))}, age {_e(n['age'])}, "
            f"floor {_e(n['floor'])}{', lives alone' if n['living_alone'] else ''}</span></td>"
            f"<td>{_e(_godzina(n['last_checked_at']))}</td></tr>"
            for n in potrzeby[:6])
        potrzeby_html = (f"<table><tr><th title='health ×4, age 65–79 +1, 80+ +2, floor +1 (up to 10), lives alone +3. Logistics order, not a medical assessment.'>Score</th><th>Who</th><th>Need</th><th>Last check</th></tr>"
                         f"{wiersze}</table>")
    else:
        potrzeby_html = "<p class='cicho'>The registry is empty. Add people under <a href='/needs'>Needs registry</a>.</p>"

    if zapisy:
        wiersze = "".join(
            f"<tr><td><a href='/lilit/{_e(z['lilit_id'])}'>{_e(z['profile'].get('name', z['lilit_id']))}</a>"
            f"<br><span class='cicho'>{_e(z['profile'].get('district') or '')}</span></td>"
            f"<td>{len(z['profile'].get('skills', []))} recognised"
            f"{', ' + str(len(z['profile'].get('unrecognised', []))) + ' to review' if z['profile'].get('unrecognised') else ''}</td></tr>"
            for z in zapisy[:5])
        zapisy_html = (f"<table><tr><th>From the Lilit app</th><th>Skills</th></tr>{wiersze}</table>")
    else:
        zapisy_html = "<p class='cicho'>No new sign-ups from phones.</p>"

    model_html = (f"<span class='chip {'zielony' if model['wlaczony'] else 'czerwony'}'>"
                  f"{'AI ON' if model['wlaczony'] else 'AI OFF · FALLBACK'}</span>"
                  f"<p>{_e(model['opis'])}</p><p class='cicho'>{_e(model['jak'])}</p>")

    teraz = c.clock().strftime("%Y-%m-%d %H:%M")
    body = f"""
<div class='pulpit-naglowek'>
  <div><span class='chip'>AID POINT · OFFLINE</span>
  <p class='podtytul' style='margin-top:10px'>{_e(c.point_name)} · {_e(teraz)}</p></div>
  <div class='skroty'><a href='/lilit'>QR card check-in</a><a href='/agent'>Ask the agent</a>
  <a href='/procedures'>Procedures</a><a href='/paper'>Paper fallback</a></div>
</div>
{pilne}
<div class='kafle'>{kafle_html}</div>
<div class='siatka'>
  <div>
    <section class='karta'><span class='etykieta'>Queue</span><h2>What to do first</h2>{kolejka_html}</section>
    <section class='karta'><span class='etykieta'>Needs registry</span><h2>Who needs help most</h2>{potrzeby_html}</section>
  </div>
  <div>
    <section class='karta'><span class='etykieta'>Local model</span><h2>Model status</h2>{model_html}</section>
    <section class='karta'><span class='etykieta'>Lilit app</span><h2>Sign-ups to complete</h2>{zapisy_html}</section>
    <section class='karta'><span class='etykieta'>Principle</span><h2>The agent proposes, a person decides</h2>
    <p class='cicho'>Code filters, the local model ranks, the coordinator accepts.</p></section>
  </div>
</div>"""
    return page("Coordinator dashboard", body, c)


# Simpler screens: forms collapse behind one button, so long pages show the data first.
# Applied by web.page() to every screen (print views do not use page()); the logic and
# the form fields stay exactly the same.
SIMPLE_STYLE = """@media screen{
details>summary{cursor:pointer;list-style:none;display:inline-block;padding:6px 14px;border-radius:999px;
border:1px solid var(--linia-mocna);background:var(--panel);color:var(--cieply);font-size:13px}
details>summary::-webkit-details-marker{display:none}
details[open]>summary{border-color:rgba(255,157,107,.6);margin-bottom:10px}
details.formularz{margin:8px 0 16px}
td details.akcje>summary{padding:4px 12px}
details.narzedzie{margin:10px 0;background:var(--karta);border:1px solid var(--linia);border-radius:14px;padding:10px 14px}
details.narzedzie>summary{border:0;background:none;padding:2px 0;font-size:16px;color:var(--krem)}
dl{display:grid;grid-template-columns:max-content 1fr;gap:2px 14px;margin:6px 0}
dt{color:var(--tekst);font-weight:400}dd{margin:0;color:var(--cieply)}
}"""

# Pages whose form is the point of the page stay open.
OPEN_FORMS = {"Coordinator chat", "Procedures", "Lilit check-in", "Voice and announcements", "Point sync"}


def simplify(title: str, body: str) -> str:
    import re

    def cell(m):
        if "<form" not in m.group(2):
            return m.group(0)
        return m.group(1) + "<details class='akcje'><summary>Actions</summary>" + m.group(2) + "</details></td>"
    body = re.sub(r"(<td[^>]*>)(.*?)</td>", cell, body, flags=re.S)
    if title == "Coordinator chat":  # tool results collapsed; the last one (usually the proposal) stays open
        count = body.count("<section><h2>")
        for i in range(count):
            body = body.replace("<section><h2>", "<details class='narzedzie'%s><summary>" % (" open" if i == count - 1 else ""), 1)
        body = re.sub(r"(<details class='narzedzie'[^>]*><summary>)(.*?)</h2>", r"\1\2</summary>", body, flags=re.S)
        body = body.replace("</section>", "</details>")
    if title in OPEN_FORMS:
        return body

    def form(m):
        buttons = re.findall(r"<button[^>]*>(.*?)</button>", m.group(0), re.S)
        label = re.sub(r"<[^>]+>", "", buttons[-1]).strip() if buttons else "Form"
        return f"<details class='formularz'><summary>{label}</summary>{m.group(0)}</details>"
    parts = re.split(r"(<details class='akcje'>.*?</details>)", body, flags=re.S)
    return "".join(p if p.startswith("<details") else re.sub(r"<form .*?</form>", form, p, flags=re.S)
                   for p in parts)
