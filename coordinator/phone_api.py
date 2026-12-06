"""Phone API for the Lilit app (ticket 16, Q4/Q12).

A second, separate WSGI app that phones on the aid point's Wi-Fi may reach.
It can do exactly two things: accept a sign-up (`POST /wolontariusze`) and
return the skills dictionary (`GET /katalog`). Paths and JSON keys are the
ones Lilit already uses, so the iOS app needs no change.

There is no password (Lilit cannot send one). Instead: small bodies, a per-
address and a global rate limit, and every sign-up arrives incomplete and
unverified, so nothing a phone sends can reach a task without staff.
Check-in is staff-only and is not offered here.

When enabled, a background thread asks the local model (Ollama) about
phrases the dictionary did not recognise and about the CV. The CV text is
held in memory only until that thread has read it.
"""
from __future__ import annotations

import json
import queue
import sys
import threading
import time
from collections import deque
from datetime import datetime
from typing import Callable, Optional

from . import db
from .service import Coordinator, CoordinatorError
from .skill_intake import DEFAULT_CATALOG, OllamaSkillReader, PhraseCatalog

MAX_BODY = 256 * 1024
TEXT = ("Content-Type", "text/plain; charset=utf-8")
JSON = ("Content-Type", "application/json; charset=utf-8")


class RateLimiter:
    """Sliding-window limits per client address and for the whole API."""

    def __init__(self, per_client: int = 10, overall: int = 300, window_seconds: float = 600,
                 clock: Callable[[], float] = time.monotonic):
        self.per_client, self.overall, self.window, self.clock = per_client, overall, window_seconds, clock
        self.hits: dict = {}
        self.all: deque = deque()
        self.lock = threading.Lock()

    def allow(self, client: str) -> bool:
        now = self.clock()
        with self.lock:
            while self.all and now - self.all[0] > self.window:
                self.all.popleft()
            mine = self.hits.setdefault(client, deque())
            while mine and now - mine[0] > self.window:
                mine.popleft()
            if len(mine) >= self.per_client or len(self.all) >= self.overall:
                return False
            mine.append(now)
            self.all.append(now)
            if len(self.hits) > 10_000:  # forget idle addresses
                self.hits = {k: v for k, v in self.hits.items() if v}
            return True


class SkillRefiner:
    """Background model pass over a sign-up's unrecognised phrases and CV."""

    def __init__(self, db_path: str, reader: OllamaSkillReader, clock: Callable[[], datetime] = datetime.now):
        self.db_path, self.reader, self.clock = db_path, reader, clock
        self.jobs: queue.Queue = queue.Queue(maxsize=100)
        threading.Thread(target=self._run, name="lilit-skill-refiner", daemon=True).start()

    def submit(self, lilit_id: str, typed: str, cv: str) -> bool:
        try:
            self.jobs.put_nowait((lilit_id, typed, cv))
            return True
        except queue.Full:  # the dictionary result stands
            return False

    def _run(self):
        while True:
            lilit_id, typed, cv = self.jobs.get()
            try:
                c = Coordinator(db.connect(self.db_path), self.clock)
                try:
                    c.refine_lilit_signup(lilit_id, typed, cv, self.reader)
                finally:
                    c.conn.close()
            except Exception as e:  # never let one sign-up stop the thread
                print(f"[phone_api] skill refinement failed for {lilit_id}: {e}", file=sys.stderr)
            finally:
                cv = None
                self.jobs.task_done()


def make_phone_app(db_path: str, clock: Callable[[], datetime] = datetime.now,
                   limiter: Optional[RateLimiter] = None, refiner: Optional[SkillRefiner] = None):
    limiter = limiter or RateLimiter()
    catalog_body = json.dumps(json.loads(DEFAULT_CATALOG.read_text(encoding="utf-8"))["umiejetnosci"],
                              ensure_ascii=False).encode("utf-8")

    def reply(start_response, status, body, header=TEXT):
        data = body if isinstance(body, bytes) else body.encode("utf-8")
        start_response(status, [header, ("Cache-Control", "no-store"), ("Content-Length", str(len(data)))])
        return [data]

    def app(environ, start_response):
        method = environ.get("REQUEST_METHOD", "GET")
        path = (environ.get("PATH_INFO") or "/").rstrip("/") or "/"
        if path == "/katalog" and method == "GET":
            return reply(start_response, "200 OK", catalog_body, JSON)
        if path == "/checkin":
            return reply(start_response, "403 Forbidden",
                         "Check-in robi obsługa punktu: pokaż kod QR z zakładki Moja karta.")
        if path != "/wolontariusze":
            return reply(start_response, "404 Not Found", "Nie ma takiego adresu.")
        if method != "POST":
            return reply(start_response, "405 Method Not Allowed", "Tylko wysyłka zgłoszenia (POST).")
        if not limiter.allow(environ.get("REMOTE_ADDR", "?")):
            return reply(start_response, "429 Too Many Requests", "Za dużo zgłoszeń. Spróbuj za kilka minut.")
        try:
            length = int(environ.get("CONTENT_LENGTH") or 0)
        except ValueError:
            length = -1
        if length <= 0 or length > MAX_BODY:
            return reply(start_response, "413 Payload Too Large", "Zgłoszenie jest puste albo za duże.")
        if not environ.get("CONTENT_TYPE", "").startswith("application/json"):
            return reply(start_response, "415 Unsupported Media Type", "Oczekiwano JSON.")
        try:
            raw = json.loads(environ["wsgi.input"].read(length).decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return reply(start_response, "400 Bad Request", "Nieczytelne zgłoszenie (to nie jest JSON).")
        conn = db.connect(db_path)
        try:
            result = Coordinator(conn, clock).receive_lilit_signup(raw)
        except CoordinatorError as e:
            return reply(start_response, "400 Bad Request", f"Błąd w zgłoszeniu: {e}")
        finally:
            conn.close()
        cv = raw.get("cv_tekst") or ""
        if refiner and result["status"] == "incomplete" and (result["nierozpoznane"] or cv):
            refiner.submit(result["id"], raw.get("umiejetnosci_wpisane") or "", cv)
        return reply(start_response, "200 OK", json.dumps(result, ensure_ascii=False), JSON)

    return app


def start_phone_server(db_path: str, host: str = "0.0.0.0", port: int = 8000, use_model: bool = True):
    """Serve the phone API on its own thread. Returns the server (call shutdown() to stop)."""
    from wsgiref.simple_server import WSGIRequestHandler, make_server

    class Handler(WSGIRequestHandler):
        timeout = 15  # a slow or stuck phone cannot hold the API

        def log_message(self, *args):  # no client addresses or paths in the console
            pass

    refiner = None
    if use_model:
        reader = OllamaSkillReader(PhraseCatalog.from_file())
        refiner = SkillRefiner(db_path, reader)
    try:
        server = make_server(host, port, make_phone_app(db_path, refiner=refiner), handler_class=Handler)
    except OSError as e:
        raise CoordinatorError(f"cannot listen on {host}:{port}: {e}")
    threading.Thread(target=server.serve_forever, name="lilit-phone-api", daemon=True).start()
    return server

