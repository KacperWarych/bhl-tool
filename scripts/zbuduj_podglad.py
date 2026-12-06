#!/usr/bin/env python3
"""Buduje wersję panelu do otwarcia w każdej przeglądarce, bez Pythona i serwera.

  python3 scripts/zbuduj_podglad.py [plik.html]

Uruchamia prawdziwy panel w pamięci na danych pokazowych z start.py, zapisuje
najważniejsze ekrany (pulpit, kolejka, zadania, rejestr potrzeb, Lilit, agent,
procedury...) i skleja je w jeden plik HTML z działającymi zakładkami. Formularze
są wyłączone: to zdjęcie stanu punktu, nie działający system.
"""
from __future__ import annotations

import importlib.util
import io
import os
import re
import sys
import tempfile
from urllib.parse import urlencode
from wsgiref.util import setup_testing_defaults

KATALOG = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, KATALOG)
DOMYSLNY = os.path.join(KATALOG, "Lilit-dashboard.html")

STRONY = ["/", "/queue", "/tasks", "/volunteers", "/lilit", "/needs", "/agent", "/procedures",
          "/fuel", "/paper", "/sync", "/voice", "/audit"]
PYTANIA = {  # przykładowe zapytania, żeby agent i procedury miały wynik do pokazania
    "/agent": "who can go to PA-T0002? propose",
    "/procedures": "printed rosters",
}


def main() -> int:
    wyjscie = sys.argv[1] if len(sys.argv) > 1 else DOMYSLNY
    spec = importlib.util.spec_from_file_location("start_pokaz", os.path.join(KATALOG, "start.py"))
    start = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(start)
    start.BAZA = os.path.join(tempfile.mkdtemp(), "pokaz.sqlite")
    start.przygotuj_baze(zostaw=False)

    from coordinator.web import STYLE, make_app
    app = make_app(start.BAZA)

    def pobierz(metoda, sciezka, form=None):
        body = urlencode(form or {}).encode()
        env = {}
        setup_testing_defaults(env)
        env.update(REQUEST_METHOD=metoda, PATH_INFO=sciezka, CONTENT_LENGTH=str(len(body)),
                   CONTENT_TYPE="application/x-www-form-urlencoded", HTTP_COOKIE="staff=pokaz")
        env["wsgi.input"] = io.BytesIO(body)
        stan = {}
        html = b"".join(app(env, lambda s, h: stan.update(s=s))).decode()
        return stan["s"], html

    strony = {}
    for sciezka in STRONY:
        if sciezka in PYTANIA:
            status, html = pobierz("POST", sciezka, {"actor": "pokaz", "question": PYTANIA[sciezka]})
        else:
            status, html = pobierz("GET", sciezka)
        if status.startswith("200"):
            strony[sciezka] = html
    # Szczegóły zadań i zapisów z Lilit, do których linkuje pulpit.
    for link in sorted(set(re.findall(r"href='(/(?:tasks|lilit)/[\w-]+)'", strony["/"]))):
        status, html = pobierz("GET", link)
        if status.startswith("200"):
            strony[link] = html

    def zwin_formularze(html):
        """Mniej tekstu: formularze zwinięte pod jednym przyciskiem, bez powtarzanego pola z imieniem."""
        html = re.sub(r"<p><label>Your name \(staff, recorded in the audit log\) <input name='actor'[^>]*></label></p>",
                      "", html)

        def komorka(m):
            return (m.group(1) + "<details class='akcje'><summary>Actions</summary>" + m.group(2) + "</details></td>"
                    if "<form" in m.group(2) else m.group(0))
        html = re.sub(r"(<td[^>]*>)(.*?)</td>", komorka, html, flags=re.S)

        def formularz(m):
            przycisk = re.findall(r"<button[^>]*>(.*?)</button>", m.group(0), re.S)
            napis = re.sub(r"<[^>]+>", "", przycisk[-1]).strip() if przycisk else "Form"
            return f"<details class='formularz'><summary>{napis}</summary>{m.group(0)}</details>"
        czesci = re.split(r"(<details class='akcje'>.*?</details>)", html, flags=re.S)
        return "".join(c if c.startswith("<details") else re.sub(r"<form .*?</form>", formularz, c, flags=re.S)
                       for c in czesci)

    def tresc(html, sciezka=""):
        body = html.split("<body>", 1)[1].rsplit("</body>", 1)[0]
        body = re.sub(r"<nav>.*?</nav>", "", body, count=1, flags=re.S)
        if sciezka == "/agent":  # wyniki narzędzi zwinięte, ostatni (propozycja) otwarty
            sekcje = body.count("<section><h2>")
            for i in range(sekcje):
                otwarte = " open" if i == sekcje - 1 else ""
                body = body.replace("<section><h2>", f"<details class='narzedzie'{otwarte}><summary>", 1)
            body = re.sub(r"(<details class='narzedzie'[^>]*><summary>)(.*?)</h2>", r"\1\2</summary>", body, flags=re.S)
            body = body.replace("</section>", "</details>")
            return body
        if sciezka in PYTANIA:
            return body
        return zwin_formularze(body)

    nav = re.search(r"<nav>.*?</nav>", strony["/"], re.S).group(0)
    sekcje = "".join(f"<section class='strona' data-p='{p}' hidden>{tresc(h, p)}</section>" for p, h in strony.items())
    calosc = nav + sekcje

    def link(m):
        cel = m.group(1)
        return f"href='#{cel}'" if cel in strony else "data-brak='1'"
    calosc = re.sub(r"href='(/[^']*)'", link, calosc)
    calosc = re.sub(r'href="(/[^"]*)"', lambda m: link(m).replace("'", '"'), calosc)
    calosc = calosc.replace("<form ", "<form data-pokaz='1' ")
    calosc = re.sub(r"<script[^>]*src=[^>]*></script>", "", calosc)  # nagrywanie głosu tylko w pełnym panelu
    for sciezka, pytanie in PYTANIA.items():  # pokaż, o co zapytano
        sekcja = f"data-p='{sciezka}'"
        i = calosc.find(sekcja)
        j = calosc.find("<input name='question'", i)
        if i >= 0 and j >= 0:
            calosc = calosc[:j] + f"<input value='{pytanie}' name='question'" + calosc[j + len("<input name='question'"):]

    baner = ("<p class='baner'>Snapshot on synthetic data · forms are off · full app: "
             "<code>python3 start.py</code></p>")
    skrypt = """<script>
function pokaz(){var p=(location.hash||'#/').slice(1);var jest=false;
document.querySelectorAll('.strona').forEach(function(s){var t=s.getAttribute('data-p')===p;s.hidden=!t;if(t)jest=true;});
if(!jest){document.querySelector(".strona[data-p='/']").hidden=false;}
document.querySelectorAll('nav a').forEach(function(a){a.classList.toggle('tu',a.getAttribute('href')==='#'+p);});
window.scrollTo(0,0);}
window.addEventListener('hashchange',pokaz);pokaz();
document.querySelectorAll('form[data-pokaz]').forEach(function(f){f.addEventListener('submit',function(e){e.preventDefault();
alert('View-only version. Forms work in the full panel: python3 start.py');});});
document.querySelectorAll('[data-brak]').forEach(function(a){a.style.opacity='.55';a.title='Available in the full panel';});
</script>"""
    css = STYLE + "\n.baner{margin:0 0 18px;padding:10px 16px;border-radius:12px;background:#1F140C;" \
                  "border:1px solid rgba(255,157,107,.3);color:#FFE8D9;font-size:13px}" \
                  "\n@media screen{details>summary{cursor:pointer;list-style:none;display:inline-block;padding:6px 14px;" \
                  "border-radius:999px;border:1px solid rgba(255,240,230,.16);background:#0C0A09;color:#FFE8D9;font-size:13px}" \
                  "details>summary::-webkit-details-marker{display:none}details[open]>summary{border-color:rgba(255,157,107,.6);margin-bottom:10px}" \
                  "details.formularz{margin:8px 0 16px}details.narzedzie{margin:10px 0;background:#14100D;" \
                  "border:1px solid rgba(255,240,230,.09);border-radius:14px;padding:10px 14px}" \
                  "details.narzedzie>summary{border:0;background:none;padding:2px 0;font-size:16px;color:#FFF8F3}" \
                  "td details.akcje>summary{padding:4px 12px}" \
                  ".strona dl{display:grid;grid-template-columns:max-content 1fr;gap:2px 14px;margin:6px 0}" \
                  ".strona dt{color:#A3948B;font-weight:400}.strona dd{margin:0;color:#FFE8D9}" \
                  ".strona ul{padding-left:18px}.strona li{margin:4px 0}}"
    strona = (f"<!DOCTYPE html><html lang='en'><head><meta charset='utf-8'>"
              f"<meta name='viewport' content='width=device-width,initial-scale=1'>"
              f"<title>Lilit · coordinator dashboard (browser version)</title><style>{css}</style></head>"
              f"<body>{baner}{calosc}{skrypt}</body></html>")
    with open(wyjscie, "w", encoding="utf-8") as f:
        f.write(strona)
    print(f"Zapisano {wyjscie}: {len(strony)} ekranów, {len(strona) // 1024} KB")
    if len(sys.argv) <= 1:  # ta sama strona dla GitHub Pages (index.html w katalogu głównym)
        with open(os.path.join(KATALOG, "index.html"), "w", encoding="utf-8") as f:
            f.write(strona)
    return 0


if __name__ == "__main__":
    sys.exit(main())
