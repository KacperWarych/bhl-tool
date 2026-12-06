"""Lilit phone sign-ups and QR check-in data (ticket 16).

A sign-up from the phone, or a QR card scanned by staff, becomes a row in
`lilit_intakes`. It is *incomplete*: not a volunteer, never proposed. A staff
member completes it with the fields the app does not collect
(`home_street`, `cold_tolerance_hours`, `availability`), which registers a
normal volunteer through `register_volunteer` and links the two.

Only the fields the coordinator uses are stored. CV text and LinkedIn links
are read for skills and then dropped (minimal data, spec F).
"""
from __future__ import annotations

import json
import re
from typing import Optional

from .skill_intake import PhraseCatalog, is_suggestion, normalise_profile, to_coordinator_skills

APP_ACTOR = "lilit-app"
TRANSPORTS = ("pieszo", "rower", "samochod", "komunikacja")
LILIT_ID = re.compile(r"^[A-Za-z0-9-]{8,64}$")
MAX_TEXT = 200
MAX_TYPED_SKILLS = 2000
MAX_CV = 20000
MAX_LIST = 60


def _text(raw: dict, key: str, field: str, required: bool = False, limit: int = MAX_TEXT) -> str:
    from .service import CoordinatorError
    value = raw.get(key, "")
    if value is None:
        value = ""
    if not isinstance(value, str):
        raise CoordinatorError(f"{field} must be text")
    value = " ".join(value.split())
    if required and not value:
        raise CoordinatorError(f"{field} is required")
    if len(value) > limit:
        raise CoordinatorError(f"{field} is too long (max {limit} characters)")
    return value


def _flag(raw: dict, key: str, field: str, default: bool) -> bool:
    from .service import CoordinatorError
    value = raw.get(key, default)
    if not isinstance(value, bool):
        raise CoordinatorError(f"{field} must be true or false")
    return value


def _lilit_id(value) -> str:
    from .service import CoordinatorError
    if not isinstance(value, str) or not LILIT_ID.match(value.strip()):
        raise CoordinatorError("Lilit id must be 8-64 letters, digits or dashes")
    return value.strip()


def clean_signup(raw: dict, catalog: PhraseCatalog, reader=None) -> dict:
    """Validate a sign-up as Lilit sends it (Polish snake_case keys) and return
    the minimal profile kept by the coordinator. Skills are recomputed here from
    the typed text and CV; the phone's own list is not trusted."""
    from .service import CoordinatorError
    if not isinstance(raw, dict):
        raise CoordinatorError("sign-up must be a JSON object")
    if raw.get("zgoda_rodo") is not True:
        raise CoordinatorError("consent to data processing (zgoda_rodo) is required")
    lilit_id = _lilit_id(raw.get("id"))
    first = _text(raw, "imie", "first name", required=True)
    last = _text(raw, "nazwisko", "last name", required=True)
    phone = _text(raw, "telefon", "phone", required=True, limit=40)
    transport = raw.get("transport", "pieszo")
    if transport not in TRANSPORTS:
        raise CoordinatorError(f"transport must be one of {', '.join(TRANSPORTS)}")
    hours = raw.get("max_godzin_dziennie", 6)
    if isinstance(hours, bool) or not isinstance(hours, int) or not 1 <= hours <= 24:
        raise CoordinatorError("max hours per day must be a whole number from 1 to 24")
    typed = _text(raw, "umiejetnosci_wpisane", "typed skills", limit=MAX_TYPED_SKILLS)
    cv = raw.get("cv_tekst") or ""
    if not isinstance(cv, str) or len(cv) > MAX_CV:
        raise CoordinatorError(f"CV text must be text up to {MAX_CV} characters")
    found = normalise_profile(catalog, typed, cv or None, reader)
    return {
        "lilit_id": lilit_id,
        "name": f"{first} {last}",
        "phone": phone,
        "district": _text(raw, "dzielnica", "district"),
        "transport": transport,
        "max_hours_per_day": hours,
        "can_carry": _flag(raw, "moze_dzwigac", "can carry", True),
        "can_climb_stairs": _flag(raw, "moze_chodzic_po_schodach", "can climb stairs", True),
        "skills": [{"id": s["id"], "method": s["metoda"], "source": s["zrodlo"][:MAX_TEXT]}
                   for s in found["umiejetnosci"]][:MAX_LIST],
        "unrecognised": [p[:MAX_TEXT] for p in found["nierozpoznane"]][:MAX_LIST],
    }


def parse_qr(text: str, catalog: PhraseCatalog) -> dict:
    """Read a Lilit card: {"v":1,"id":"UUID","n":"Name","t":"phone","d":"district","s":[ids]}."""
    from .service import CoordinatorError
    if not isinstance(text, str) or not text.strip() or len(text) > 4000:
        raise CoordinatorError("scan a Lilit QR card (empty or too long)")
    try:
        data = json.loads(text.strip())
    except json.JSONDecodeError:
        raise CoordinatorError("this QR code is not a Lilit card")
    if not isinstance(data, dict) or data.get("v") != 1:
        raise CoordinatorError("this QR code is not a Lilit card (version 1)")
    ids = data.get("s", [])
    if not isinstance(ids, list):
        raise CoordinatorError("QR skills must be a list")
    return {
        "lilit_id": _lilit_id(data.get("id")),
        "name": _text(data, "n", "name", required=True),
        "phone": _text(data, "t", "phone", limit=40),
        "district": _text(data, "d", "district"),
        "skills": [{"id": s, "method": "qr", "source": "QR"}
                   for s in dict.fromkeys(ids) if isinstance(s, str) and s in catalog.by_id][:MAX_LIST],
        "unrecognised": [],
    }


class LilitOperations:
    _lilit_catalog: Optional[PhraseCatalog] = None

    def lilit_catalog(self) -> PhraseCatalog:
        if LilitOperations._lilit_catalog is None:
            LilitOperations._lilit_catalog = PhraseCatalog.from_file()
        return LilitOperations._lilit_catalog

    def receive_lilit_signup(self, raw: dict, reader=None) -> dict:
        """Store a sign-up sent by the phone app. Returns what the app shows back."""
        profile = clean_signup(raw, self.lilit_catalog(), reader)
        lilit_id = profile.pop("lilit_id")
        with self.conn:
            row = self.conn.execute("SELECT volunteer_id FROM lilit_intakes WHERE lilit_id=?",
                                    (lilit_id,)).fetchone()
            if row and row["volunteer_id"]:
                # Already a volunteer: staff keep the record; the phone cannot overwrite it.
                return {"ok": True, "id": lilit_id, "status": "registered"}
            now = self._now()
            if row:
                self.conn.execute("UPDATE lilit_intakes SET source='app', profile=?, updated_at=? WHERE lilit_id=?",
                                  (json.dumps(profile, ensure_ascii=False), now, lilit_id))
            else:
                self.conn.execute("INSERT INTO lilit_intakes (lilit_id, source, profile, received_at, updated_at)"
                                  " VALUES (?, 'app', ?, ?, ?)", (lilit_id, json.dumps(profile, ensure_ascii=False), now, now))
            # Skill ids only: no name, phone or free text in the audit log.
            self._event(APP_ACTOR, "lilit.signup", "lilit_intake", lilit_id,
                        {"skills": [s["id"] for s in profile["skills"]], "updated": bool(row)})
        return {"ok": True, "id": lilit_id, "status": "incomplete",
                "umiejetnosci": [{"id": s["id"], "metoda": s["method"]} for s in profile["skills"]],
                "nierozpoznane": profile["unrecognised"]}

    def refine_lilit_signup(self, lilit_id: str, typed: str, cv: str, reader) -> list:
        """Background model pass (phone API): add skills the model found in the
        unrecognised phrases or CV. They are stored as suggestions (method llm/llm_cv)
        and only for a sign-up that is still incomplete. Returns the added ids."""
        intake = self.lilit_intake(lilit_id)
        if intake["complete"]:
            return []
        found = normalise_profile(self.lilit_catalog(), typed or "", cv or None, reader)
        with self.conn:
            row = self.conn.execute("SELECT profile, volunteer_id FROM lilit_intakes WHERE lilit_id=?",
                                    (lilit_id,)).fetchone()
            if row["volunteer_id"]:
                return []
            profile = json.loads(row["profile"])
            have = {s["id"] for s in profile["skills"]}
            added = [{"id": s["id"], "method": s["metoda"], "source": s["zrodlo"][:MAX_TEXT]}
                     for s in found["umiejetnosci"] if is_suggestion(s["metoda"]) and s["id"] not in have]
            if not added and profile["unrecognised"] == found["nierozpoznane"][:MAX_LIST]:
                return []
            profile["skills"] = (profile["skills"] + added)[:MAX_LIST]
            profile["unrecognised"] = [p[:MAX_TEXT] for p in found["nierozpoznane"]][:MAX_LIST]
            self.conn.execute("UPDATE lilit_intakes SET profile=?, updated_at=? WHERE lilit_id=?",
                              (json.dumps(profile, ensure_ascii=False), self._now(), lilit_id))
            self._event(APP_ACTOR, "lilit.model_suggested", "lilit_intake", lilit_id,
                        {"suggested": [s["id"] for s in added], "model": getattr(reader, "model", "")})
        return [s["id"] for s in added]

    def scan_lilit_card(self, actor: str, qr_text: str) -> dict:
        """Staff scanned a Lilit card. Returns the intake, creating it from the
        card when the phone's sign-up never arrived."""
        from .service import _required_text
        actor = _required_text(actor, "staff name")
        card = parse_qr(qr_text, self.lilit_catalog())
        lilit_id = card.pop("lilit_id")
        with self.conn:
            if not self.conn.execute("SELECT 1 FROM lilit_intakes WHERE lilit_id=?", (lilit_id,)).fetchone():
                now = self._now()
                self.conn.execute("INSERT INTO lilit_intakes (lilit_id, source, profile, received_at, updated_at)"
                                  " VALUES (?, 'qr', ?, ?, ?)", (lilit_id, json.dumps(card, ensure_ascii=False), now, now))
                self._event(actor, "lilit.card_scanned", "lilit_intake", lilit_id,
                            {"skills": [s["id"] for s in card["skills"]], "created": True})
        return self.lilit_intake(lilit_id)

    def lilit_intake(self, lilit_id: str) -> dict:
        from .service import CoordinatorError
        row = self.conn.execute("SELECT * FROM lilit_intakes WHERE lilit_id=?", (lilit_id,)).fetchone()
        if row is None:
            raise CoordinatorError(f"unknown Lilit sign-up {lilit_id}")
        out = dict(row)
        out["profile"] = json.loads(out["profile"])
        out["complete"] = out["volunteer_id"] is not None
        return out

    def pending_lilit_intakes(self) -> list:
        rows = self.conn.execute("SELECT lilit_id FROM lilit_intakes WHERE volunteer_id IS NULL"
                                 " ORDER BY received_at, lilit_id").fetchall()
        return [self.lilit_intake(r["lilit_id"]) for r in rows]

    def volunteer_for_lilit_id(self, lilit_id: str) -> Optional[str]:
        row = self.conn.execute("SELECT volunteer_id FROM lilit_intakes WHERE lilit_id=?", (lilit_id,)).fetchone()
        return row["volunteer_id"] if row else None

    def lilit_prefill(self, lilit_id: str) -> dict:
        """Registration fields filled from the sign-up, for staff to check and
        complete. Model-suggested skills are listed apart, never pre-selected."""
        p = self.lilit_intake(lilit_id)["profile"]
        catalog = self.lilit_catalog()
        sure = [s["id"] for s in p["skills"] if not is_suggestion(s["method"])]
        guessed = [s["id"] for s in p["skills"] if is_suggestion(s["method"])]
        skills, languages, experience = to_coordinator_skills(sure, catalog)
        g_skills, g_languages, _ = to_coordinator_skills(guessed, catalog)
        resources = {}
        if p.get("transport") == "samochod":
            resources["car"] = True
        if p.get("transport") == "rower":
            resources["bike"] = True
        constraints = []
        if p.get("max_hours_per_day"):
            constraints.append(f"max {p['max_hours_per_day']} h per day (Lilit sign-up)")
        return {
            "fields": {
                "name": p["name"], "contact": p.get("phone", ""),
                "home_street": p.get("district", ""),  # district only: staff correct to the street
                "skills": skills, "languages": languages, "experience": experience,
                "can_carry_20kg": p.get("can_carry"), "can_climb_10_floors": p.get("can_climb_stairs"),
                "own_resources": resources, "constraints": "; ".join(constraints),
            },
            "suggested_skills": [s for s in g_skills if s not in skills],
            "suggested_languages": [l for l in g_languages if l not in languages],
            "missing": ["home_street (street, not district)", "cold_tolerance_hours", "availability"]
                       + ([] if isinstance(p.get("can_carry"), bool) else ["can_carry_20kg"])
                       + ([] if isinstance(p.get("can_climb_stairs"), bool) else ["can_climb_10_floors"]),
            "unrecognised": p.get("unrecognised", []),
        }

    def complete_lilit_intake(self, lilit_id: str, actor: str, **fields) -> str:
        """A staff member completes a sign-up: registers the volunteer and links it."""
        from .service import CoordinatorError, _required_text
        actor = _required_text(actor, "staff name")
        if "voice_intake_id" in fields or "voice_confirmed" in fields:
            raise CoordinatorError("a Lilit sign-up is not a voice intake")
        for missing in ("cold_tolerance_hours", "availability", "home_street"):
            fields.setdefault(missing, None)  # register_volunteer names what is missing
        if self.lilit_intake(lilit_id)["complete"]:
            raise CoordinatorError(f"Lilit sign-up {lilit_id} is already a volunteer")
        with self.conn:
            # Start the transaction now so the registration and the link commit together.
            self.conn.execute("UPDATE meta SET value=value WHERE key='point_id'")
            vid = self.register_volunteer(actor, **fields)
            cur = self.conn.execute("UPDATE lilit_intakes SET volunteer_id=?, completed_by=?, completed_at=?"
                                    " WHERE lilit_id=? AND volunteer_id IS NULL", (vid, actor, self._now(), lilit_id))
            if cur.rowcount != 1:
                raise CoordinatorError(f"Lilit sign-up {lilit_id} was completed by someone else")
            self._event(actor, "lilit.completed", "volunteer", vid, {"lilit_id": lilit_id})
        return vid
