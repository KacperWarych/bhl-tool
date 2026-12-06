"""Pulpit koordynatora: strona główna panelu w kolorach Lilit.

Jedna strona z tym, co koordynator musi widzieć od razu: pilne sprawy do przekazania
służbom, kolejka zadań, rejestr potrzeb, zapisy z apki Lilit do dokończenia i stan
lokalnego modelu. Tylko odczyt: każda decyzja zapada na swojej stronie i zostaje
w dzienniku zdarzeń. Strona nie łączy się z siecią i nie pyta modelu.
"""
from __future__ import annotations

import os
from datetime import datetime
from html import escape

from .catalog import CATALOG

# Kolory i układ Lilit (te same co w apce, ios/WolontariuszApp/Motyw.swift).
# Tylko na ekran: wydruki z ticketu 14 zostają czarno-białe.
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

STATUS = {'open': 'czeka', 'proposed': 'propozycja czeka na zgodę', 'assigned': 'przydzielone',
          'in_progress': 'w terenie', 'done': 'zrobione', 'not_done': 'niezrobione', 'withdrawn': 'wycofane'}
KATEGORIE = {'welfare_check': 'sprawdzenie, czy wszystko w porządku', 'water': 'woda', 'food': 'jedzenie',
             'warmth': 'ciepło', 'transport': 'transport', 'care_support': 'opieka'}
ZDROWIE = {'none': 'bez szczególnych potrzeb', 'vulnerable': 'wrażliwa', 'dependent': 'zależna od pomocy'}


def _e(value) -> str:
    return escape("" if value is None else str(value))


def _godzina(iso) -> str:
    if not iso:
        return "nigdy"
    try:
        return datetime.fromisoformat(str(iso)).strftime("%d.%m %H:%M")
    except ValueError:
        return str(iso)


# Waga problemu z rejestru scenariusza (spec.md, kolumna Problem): K > W > S > N.
POZIOMY = {'K': 'K, krytyczna', 'W': 'W, wysoka', 'S': 'S, średnia', 'N': 'N, niska'}
POWODY = {'unchecked >24h': 'bez wizyty od ponad 24 h', 'unknown check history': 'nie wiadomo, kiedy ktoś był',
          'pair_broken': 'para wolontariuszy rozbita', 'pair_broken; near 24h unchecked': 'para rozbita, blisko 24 h bez wizyty',
          'pair_broken; unknown route history': 'para rozbita, nieznana trasa'}


def _dlaczego(task, prio) -> str:
    """Uzasadnienie kolejności po polsku (priority.py daje angielski opis do dziennika)."""
    termin = task['deadline'] if 'deadline' in task.keys() else None
    czesci = []
    if prio.get('urgent'):
        czesci.append(f"termin w ciągu godziny ({_godzina(termin)})")
    czesci.append('waga: ' + POZIOMY.get(prio.get('severity'), str(prio.get('severity'))))
    if termin and not prio.get('urgent'):
        czesci.append('termin ' + _godzina(termin))
    return '; '.join(czesci)


def stan_modelu() -> dict:
    """Co jest ustawione, bez łączenia się z modelem (strona ma być szybka i offline)."""
    if os.environ.get('BHL_LLM', 'off').lower() != 'on':
        return {'wlaczony': False, 'opis': 'Wyłączony. Kandydatów układają same reguły.',
                'jak': 'Włączenie: BHL_LLM=on i Ollama z modelem qwen3.5:4b na tym laptopie.'}
    if os.environ.get('BHL_LLM_RUNTIME', '').lower() == 'llama.cpp' or (
            os.environ.get('BHL_LLM_MODEL') and not os.environ.get('BHL_LLM_RUNTIME')):
        nazwa = os.path.basename(os.environ.get('BHL_LLM_MODEL', '')) or 'plik GGUF'
        return {'wlaczony': True, 'opis': f'Włączony: {nazwa} (llama.cpp).',
                'jak': 'Model tylko zmienia kolejność i uzasadnia. Reguły bezpieczeństwa zawsze sprawdza kod.'}
    nazwa = os.environ.get('BHL_OLLAMA_MODEL') or 'qwen3.5:4b'
    return {'wlaczony': True, 'opis': f'Włączony: {nazwa} przez Ollamę na tym laptopie.',
            'jak': 'Model tylko zmienia kolejność i uzasadnia. Gdy nie odpowie, wracają same reguły.'}


def dashboard_page(c, staff: str, page) -> str:
    """Strona główna. `page` to szablon z web.py (nawigacja, alerty, styl)."""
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

    # Pilne: sprawy z rejestru potrzeb do przekazania służbom (alerty o spóźnionych
    # wolontariuszach pokazuje już szablon strony, na górze każdego ekranu).
    pilne = ""
    if eskalacje:
        wiersze = "".join(
            f"<li><b>{_e(e.get('name') or e.get('need_id') or e.get('task_id') or '')}</b>"
            f"{', ' + _e(e.get('address')) if e.get('address') else ''}: {_e(POWODY.get(e.get('reason', ''), e.get('reason', '')))}</li>"
            for e in eskalacje[:6])
        pilne = (f"<section class='pilne' role='alert'><h2>Do przekazania służbom: {len(eskalacje)}</h2>"
                 f"<ul>{wiersze}</ul><p class='cicho'>Przekaż przez radio albo telefon, potem potwierdź w "
                 f"<a href='/queue'>kolejce</a>. Aplikacja sama nic nie wysyła.</p></section>")

    kafle = [
        (len(kolejka), 'zadań czeka', 'otwarte i z propozycją', '/queue'),
        (liczniki.get('proposed', 0), 'propozycji do zgody', 'zatwierdza człowiek', '/tasks'),
        (liczniki.get('in_progress', 0), 'w terenie', 'wolontariusze poza punktem', '/tasks'),
        (len(wolontariusze), 'wolontariuszy', 'w rejestrze punktu', '/volunteers'),
        (len(zapisy), 'zapisów z Lilit', 'do dokończenia przy check-inie', '/lilit'),
        (len(potrzeby), 'osób w rejestrze', 'potrzebujących pomocy', '/needs'),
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
        kolejka_html = (f"<table><tr><th>Zadanie</th><th>Co i dlaczego teraz</th><th>Stan</th><th>Czeka</th></tr>"
                        f"{wiersze}</table>")
    else:
        kolejka_html = "<p class='cicho'>Nic nie czeka. Nowe zadanie dodasz w <a href='/tasks'>Zadaniach</a>.</p>"

    if potrzeby:
        wiersze = "".join(
            f"<tr><td class='punkty'>{n['priority']}</td><td>{_e(n['name'])}<br>"
            f"<span class='cicho'>{_e(n['address'])}</span></td>"
            f"<td>{_e(KATEGORIE.get(n['category'], n['category']))}<br>"
            f"<span class='cicho'>{_e(ZDROWIE.get(n['health'], n['health']))}, {_e(n['age'])} l., "
            f"piętro {_e(n['floor'])}{', mieszka sam(a)' if n['living_alone'] else ''}</span></td>"
            f"<td>{_e(_godzina(n['last_checked_at']))}</td></tr>"
            for n in potrzeby[:6])
        potrzeby_html = (f"<table><tr><th>Punkty</th><th>Kto</th><th>Potrzeba</th><th>Ostatnia wizyta</th></tr>"
                         f"{wiersze}</table><p class='cicho'>Punkty: zdrowie ×4, wiek 65–79 +1, 80+ +2, "
                         f"piętro +1 (do 10), mieszka sam +3. To kolejność logistyczna, nie ocena medyczna.</p>")
    else:
        potrzeby_html = "<p class='cicho'>Rejestr jest pusty. Osoby dopisuje się w <a href='/needs'>Rejestrze potrzeb</a>.</p>"

    if zapisy:
        wiersze = "".join(
            f"<tr><td><a href='/lilit/{_e(z['lilit_id'])}'>{_e(z['profile'].get('name', z['lilit_id']))}</a>"
            f"<br><span class='cicho'>{_e(z['profile'].get('district') or '')}</span></td>"
            f"<td>{len(z['profile'].get('skills', []))} rozpoznanych"
            f"{', ' + str(len(z['profile'].get('unrecognised', []))) + ' do sprawdzenia' if z['profile'].get('unrecognised') else ''}</td></tr>"
            for z in zapisy[:5])
        zapisy_html = (f"<table><tr><th>Z apki Lilit</th><th>Umiejętności</th></tr>{wiersze}</table>"
                       f"<p class='cicho'>Zapis to jeszcze nie wolontariusz: dane uzupełnia obsługa przy check-inie, "
                       f"a każda umiejętność czeka na sprawdzenie dokumentu.</p>")
    else:
        zapisy_html = "<p class='cicho'>Brak nowych zapisów z telefonów.</p>"

    model_html = (f"<span class='chip {'zielony' if model['wlaczony'] else ''}'>"
                  f"{'MODEL WŁĄCZONY' if model['wlaczony'] else 'SAME REGUŁY'}</span>"
                  f"<p>{_e(model['opis'])}</p><p class='cicho'>{_e(model['jak'])}</p>")

    teraz = c.clock().strftime("%d.%m.%Y, %H:%M")
    body = f"""
<div class='pulpit-naglowek'>
  <div><span class='chip'>PUNKT POMOCY · BEZ INTERNETU</span>
  <p class='podtytul' style='margin-top:10px'>{_e(c.point_name)} · {_e(teraz)}</p></div>
  <div class='skroty'><a href='/lilit'>Check-in z karty QR</a><a href='/agent'>Zapytaj agenta</a>
  <a href='/procedures'>Procedury</a><a href='/paper'>Wydruki na brak prądu</a></div>
</div>
{pilne}
<div class='kafle'>{kafle_html}</div>
<div class='siatka'>
  <div>
    <section class='karta'><span class='etykieta'>Kolejka</span><h2>Co zrobić najpierw</h2>{kolejka_html}</section>
    <section class='karta'><span class='etykieta'>Rejestr potrzeb</span><h2>Kto potrzebuje pomocy najbardziej</h2>{potrzeby_html}</section>
  </div>
  <div>
    <section class='karta'><span class='etykieta'>Lokalny model</span><h2>Stan modelu</h2>{model_html}</section>
    <section class='karta'><span class='etykieta'>Apka Lilit</span><h2>Zapisy do dokończenia</h2>{zapisy_html}</section>
    <section class='karta'><span class='etykieta'>Zasada</span><h2>Agent proponuje, człowiek decyduje</h2>
    <p class='cicho'>Kod odrzuca osoby bez sprawdzonych kwalifikacji, zajęte, zmęczone albo bez pary po zmroku.
    Z reszty reguły (i opcjonalnie model) układają kolejkę. Przydział zapisuje się dopiero po zgodzie
    koordynatora, z jego imieniem w dzienniku.</p></section>
  </div>
</div>"""
    return page("Pulpit koordynatora", body, c)
