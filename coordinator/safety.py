"""Hard exclusions (spec §2.3).

Volunteers must never be given these activities. They are not catalog types,
so no task type can name them. Free text attached to a task instance (the
"OTHER" description, notes, locations) is screened as well, so staff cannot
smuggle an excluded activity in through a description. The screen runs on
task creation and again on every proposal and acceptance.

The screen deliberately errs on the side of blocking: staff can rephrase a
legitimate task, but an excluded one must never reach a volunteer.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from typing import List, Tuple


@dataclass(frozen=True)
class Exclusion:
    code: str
    description: str
    patterns: Tuple[str, ...]


# Patterns run on lower-cased text with Polish diacritics folded to ASCII.
EXCLUSIONS: Tuple[Exclusion, ...] = (
    Exclusion(
        "EXCL-MEDICAL-DECISION",
        "Medical decisions, or choosing and dosing medicines",
        (
            r"\bdos(e|es|ing|age)\b", r"\bdawk", r"prescri", r"diagnos",
            r"medical decision", r"decyzj\w* medyczn", r"choos\w* (the )?medic",
            r"dob(o|or)\w* lek", r"inject", r"zastrzyk", r"administer\w* medic",
            r"poda(c|wa\w*) lek", r"triage", r"triaz",
            r"decid\w* .{0,40}(medic|treat|pill|tablet|drug|insulin)",
            r"which (medic|pill|tablet|drug)", r"decyd\w* .{0,40}(lek|lecz)",
        ),
    ),
    Exclusion(
        "EXCL-ELECTRICAL-GAS",
        "Work on electrical or gas installations or generators without a licence",
        (
            r"generator", r"agregat", r"electrical (install|wiring|panel|repair)",
            r"\bwiring\b", r"fuse ?box", r"rozdzielni", r"instalacj\w* (elektryczn|gazow)",
            r"gas (line|pipe|install|valve|meter|leak repair)", r"\bgazow\w*",
            r"(repair|fix|connect)\w* (the )?(power|electric)",
            r"gas leak", r"wyciek\w* gazu", r"ulatnia\w* (sie )?gaz",
        ),
    ),
    Exclusion(
        "EXCL-FIRE-LIFT",
        "Firefighting, or rescuing people from lifts without the fire service",
        (
            r"fire ?fight", r"(fight|put out|tackle)\w* (a |the )?fire",
            r"extinguish", r"\bgas(ic|zen)", r"pozar",
            r"(rescu|free|extract|trapped|stuck|uwolni|wydoby|uwiez|ratow|uratow)\w*.{0,40}(\blift|elevator|\bwind[ayz])",
            r"(\blift|elevator|\bwind[aeyz]\w*).{0,40}(rescu|trapped|stuck|uwiez|uwolni|ratow)",
        ),
    ),
    Exclusion(
        "EXCL-FORCED-ENTRY",
        "Entering flats without consent or without services present",
        (
            r"without (the )?(resident'?s? )?consent", r"bez zgody",
            r"break\w* (in|into|down)", r"force\w* (the |a )?(door|entry|lock)",
            r"wywaz", r"enter\w* .{0,30}without", r"wej\w* .{0,30}bez",
            r"(spare|duplicate|master) key", r"(zapasow|dorobion)\w* klucz",
        ),
    ),
    Exclusion(
        "EXCL-FORCE",
        "Keeping order by force",
        (
            r"by force", r"use (of )?force", r"physical(ly)? (remov|restrain)",
            r"restrain", r"\bsila\b", r"przymus bezposredni", r"obezwladni",
            r"bouncer",
        ),
    ),
)

EXCLUDED_CODES = frozenset(e.code for e in EXCLUSIONS)


class ExcludedTaskError(ValueError):
    """Raised whenever a path would create or propose an excluded activity."""

    def __init__(self, matches: List[Exclusion]):
        self.matches = matches
        names = "; ".join(f"{m.code}: {m.description}" for m in matches)
        super().__init__(
            "Volunteers must never be given this task (spec §2.3 hard exclusion): " + names
            + ". Escalate it to the emergency services instead.")


def normalize(text: str) -> str:
    text = text.lower().replace("ł", "l")
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(c for c in decomposed if not unicodedata.combining(c))


def screen(*texts: str) -> List[Exclusion]:
    """Return every exclusion that any of the given texts matches."""
    joined = normalize(" \n ".join(t for t in texts if t))
    return [e for e in EXCLUSIONS
            if any(re.search(p, joined) for p in e.patterns)]


def assert_permitted(*texts: str) -> None:
    matches = screen(*texts)
    if matches:
        raise ExcludedTaskError(matches)
