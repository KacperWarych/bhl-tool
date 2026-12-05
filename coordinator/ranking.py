"""Rule-based fallback ranking (ticket 03, spec §5.3 and Q-M3).

Eligible candidates are ordered by an ordered rule list instead of numeric
weights. The rules are applied in this fixed order, and a later rule only
matters when every earlier rule ties:

  1. skill fit:   meets the task's preferred profile, not just the minimum
  2. energy fit:  strong people on heavy tasks; keep them off light tasks
                  while heavy ones wait
  3. continuity:  the same volunteer returns to the same seniors (SEN-1/2 only)
  4. proximity:   same stairwell > same building > same street > elsewhere
  5. experience:  experience tags that match the task
  6. fairness:    fewer recent unpleasant tasks first (unpleasant tasks only)

Ties after all six rules go to the lower volunteer id (earlier registration),
so the same inputs always produce the same ranking. This module is pure: it
reads no clock, database or model. The service collects the history it needs
(`RankingContext`). This ranker is the one that runs whenever the LLM is off.

Energy uses the latest check-in estimate when present. Volunteers without a
check-in retain the capacity proxy used by existing point files.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Sequence, Tuple

from .catalog import HEAVY, LIGHT, VERIFICATION_REQUIRED, TaskType
from .eligibility import Volunteer

TOP_N = 3
SEN_CONTINUITY = frozenset({"SEN-1", "SEN-2"})          # Q-M6
# Heavy tasks plus waste collection: the work fairness spreads around.
UNPLEASANT_EXTRA = frozenset({"ORD-2"})
FAIRNESS_WINDOW_HOURS = 24


def is_unpleasant(ttype: TaskType) -> bool:
    return ttype.effort == HEAVY or ttype.id in UNPLEASANT_EXTRA


@dataclass(frozen=True)
class TaskPlace:
    street: str = ""
    building: str = ""
    stairwell: str = ""


@dataclass
class RankingContext:
    """History the ranker needs, gathered by the service from the point file."""
    place: TaskPlace
    energy: Dict[str, int] = field(default_factory=dict)
    heavy_waiting: List[str] = field(default_factory=list)       # overlapping heavy task ids
    familiar_visits: Dict[str, int] = field(default_factory=dict)  # vid -> done SEN visits here
    unpleasant_recent: Dict[str, int] = field(default_factory=dict)  # vid -> count in window


@dataclass
class RuleValue:
    score: int        # higher is better
    detail: str       # human text; "" when the rule says nothing about this volunteer


@dataclass
class Ranked:
    volunteer: Volunteer
    values: Dict[str, RuleValue]

    def key(self) -> Tuple:
        return tuple(-self.values[name].score for name, _, _ in RULES) + (self.volunteer.id,)

    def rule_key(self) -> Tuple:
        return self.key()[:-1]


def _norm(s: str) -> str:
    return " ".join((s or "").lower().split())


def _verified(v: Volunteer, skill: str) -> bool:
    return v.skills.get(skill, False) or (skill in v.skills and skill not in VERIFICATION_REQUIRED)


def is_strong(v: Volunteer) -> bool:
    return v.can_carry_20kg and v.can_climb_10_floors


def _same_stairwell(v: Volunteer, p: TaskPlace) -> bool:
    return bool(p.stairwell) and (_norm(v.home_street), _norm(v.home_building),
                                  _norm(v.home_stairwell)) == (_norm(p.street), _norm(p.building),
                                                               _norm(p.stairwell))


# -- preferred profiles (skill fit) -------------------------------------------
# The "Eligibility (doc)" column often names an ideal beyond the minimum gate.
# Each entry: (description, predicate). Types without an entry tie on skill fit.
PreferFn = Callable[[Volunteer, "RankingContext"], bool]
PREFERRED: Dict[str, Tuple[str, PreferFn]] = {
    "WAT-1": ("same-stairwell resident", lambda v, c: _same_stairwell(v, c.place)),
    "FOOD-2": ("fit: can carry 20 kg", lambda v, c: v.can_carry_20kg),
    "MED-2": ("driver with fuel declared", lambda v, c: float(v.own_resources.get("fuel_litres") or 0) > 0),
    "LOG-1": ("driver with fuel declared", lambda v, c: float(v.own_resources.get("fuel_litres") or 0) > 0),
    "MED-3": ("verified care training", lambda v, c: _verified(v, "care_training")),
    "MED-5": ("verified paramedic or nurse",
              lambda v, c: _verified(v, "medical_paramedic") or _verified(v, "medical_nurse")),
    "SEN-3": ("OSP member", lambda v, c: "osp_member" in v.skills),
    "INFO-4": ("languages and sign language", lambda v, c: bool(v.languages) and "sign_language" in v.skills),
}


def skill_fit(v: Volunteer, t: TaskType, c: RankingContext) -> RuleValue:
    pref = PREFERRED.get(t.id)
    if pref is None:
        return RuleValue(0, "")
    label, ok = pref
    return RuleValue(1, f"preferred profile ({label})") if ok(v, c) else \
        RuleValue(0, f"meets the minimum only (preferred: {label})")


def energy_fit(v: Volunteer, t: TaskType, c: RankingContext) -> RuleValue:
    energy = c.energy.get(v.id)
    if energy is not None:
        if t.effort == HEAVY:
            return RuleValue(energy, f"estimated energy {energy} for a heavy task")
        if t.seated or (t.effort == LIGHT and c.heavy_waiting):
            return RuleValue(6 - energy, f"estimated energy {energy}; lower energy suits seated/light work")
    strong = is_strong(v)
    if t.effort == HEAVY:
        return RuleValue(1, "strong (carries 20 kg, climbs 10 floors) for a heavy task") if strong \
            else RuleValue(0, "not declared strong for a heavy task")
    if t.effort == LIGHT and c.heavy_waiting:
        waiting = ", ".join(c.heavy_waiting)
        return RuleValue(0, f"strong, kept free for waiting heavy task(s) {waiting}") if strong \
            else RuleValue(1, f"light task suits them; strong volunteers kept for {waiting}")
    return RuleValue(0, "")


def continuity(v: Volunteer, t: TaskType, c: RankingContext) -> RuleValue:
    if t.id not in SEN_CONTINUITY:
        return RuleValue(0, "")
    n = c.familiar_visits.get(v.id, 0)
    return RuleValue(n, f"has visited these seniors before ({n} done visit{'s' if n != 1 else ''})") \
        if n else RuleValue(0, "")


def proximity(v: Volunteer, t: TaskType, c: RankingContext) -> RuleValue:
    p = c.place
    if not p.street:
        return RuleValue(0, "")
    if _norm(v.home_street) != _norm(p.street):
        return RuleValue(0, "lives on another street")
    if p.building and _norm(v.home_building) == _norm(p.building):
        if _same_stairwell(v, p):
            return RuleValue(3, "lives in the same stairwell")
        return RuleValue(2, "lives in the same building")
    return RuleValue(1, "lives on the same street")


def experience(v: Volunteer, t: TaskType, c: RankingContext) -> RuleValue:
    words = (_norm(t.id), _norm(t.category))
    tags = sorted(tag for tag in v.experience if any(w and w in _norm(tag) for w in words))
    return RuleValue(len(tags), "experience: " + ", ".join(tags)) if tags else RuleValue(0, "")


def fairness(v: Volunteer, t: TaskType, c: RankingContext) -> RuleValue:
    if not is_unpleasant(t):
        return RuleValue(0, "")
    n = c.unpleasant_recent.get(v.id, 0)
    return RuleValue(-n, f"{n} unpleasant task{'s' if n != 1 else ''} in the last "
                         f"{FAIRNESS_WINDOW_HOURS} h")


RULES: Sequence[Tuple[str, str, Callable[[Volunteer, TaskType, RankingContext], RuleValue]]] = (
    ("skill_fit", "skill fit", skill_fit),
    ("energy_fit", "energy fit", energy_fit),
    ("continuity", "continuity", continuity),
    ("proximity", "proximity", proximity),
    ("experience", "experience", experience),
    ("fairness", "fairness", fairness),
)
RULE_LABELS = {name: label for name, label, _ in RULES}


def evaluate(v: Volunteer, t: TaskType, c: RankingContext) -> Ranked:
    return Ranked(v, {name: fn(v, t, c) for name, _, fn in RULES})


def _deciding_rule(a: Ranked, b: Ranked) -> Optional[str]:
    for name, _, _ in RULES:
        if a.values[name].score != b.values[name].score:
            return name
    return None


def _reason(i: int, ranked: List[Ranked]) -> Tuple[str, str]:
    """(deciding rule, one-line reason) for the candidate at position i."""
    me = ranked[i]
    if len(ranked) == 1:
        rule, head = "only_candidate", "only eligible candidate"
    elif i + 1 < len(ranked):
        other = ranked[i + 1]
        rule = _deciding_rule(me, other) or "tie_break"
        head = (f"{RULE_LABELS[rule]} decided over {other.volunteer.id}: {me.values[rule].detail}"
                if rule != "tie_break" else
                f"tie-break: tied with {other.volunteer.id} on every rule, earlier registration")
    else:
        other = ranked[i - 1]
        rule = _deciding_rule(other, me) or "tie_break"
        head = (f"{RULE_LABELS[rule]} put {other.volunteer.id} ahead "
                f"({other.values[rule].detail}); here: {me.values[rule].detail or 'nothing on this rule'}"
                if rule != "tie_break" else
                f"tie-break: tied with {other.volunteer.id} on every rule, later registration")
    extras = [me.values[n].detail for n, _, _ in RULES
              if n != rule and me.values[n].score > 0 and me.values[n].detail]
    return rule, head + ("; also " + "; ".join(extras) if extras else "")


def rank(ttype: TaskType, eligible: Sequence[Volunteer], excluded: Dict[str, Tuple[Volunteer, List[str]]],
         ctx: RankingContext, top_n: int = TOP_N) -> dict:
    """Rank eligible volunteers and name the strong candidates the hard filter excluded.

    Returns a JSON-ready dict:
      candidates: every eligible volunteer in rank order, each with
                  rank, volunteer_id, deciding rule and a one-line reason
      strong_excluded: excluded volunteers who would have reached the top
                  `top_n` by these rules, with the rules that excluded them
    """
    ranked = sorted((evaluate(v, ttype, ctx) for v in eligible), key=Ranked.key)
    candidates = []
    for i, r in enumerate(ranked):
        rule, reason = _reason(i, ranked)
        candidates.append({"rank": i + 1, "volunteer_id": r.volunteer.id, "rule": rule,
                           "reason": reason})

    # Strong excluded: rank everyone together. An excluded volunteer is strong
    # when they would land in the top N of that combined list and at least one
    # ranking rule favours them (so an empty slot alone does not make anyone
    # "strong").
    blocked = {vid: evaluate(v, ttype, ctx) for vid, (v, _) in excluded.items()}
    combined = sorted(list(ranked) + list(blocked.values()), key=Ranked.key)
    strong = []
    for pos, r in enumerate(combined[:top_n]):
        vid = r.volunteer.id
        merits = [r.values[n].detail for n, _, _ in RULES
                  if r.values[n].score > 0 and r.values[n].detail]
        if vid in blocked and merits:
            strong.append({"volunteer_id": vid, "would_rank": pos + 1,
                           "strengths": merits, "excluded_by": list(excluded[vid][1])})
    return {"rules": [label for _, label, _ in RULES], "top_n": top_n,
            "candidates": candidates, "strong_excluded": strong}
