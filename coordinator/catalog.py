"""Fixed task catalog (spec §3) plus the hand-assigned "OTHER" type.

A catalog entry is a task *type*. Staff create task *instances* from it
(spec §3 note, Q-T3): rounds are a stairwell plus a time block, transport is
one trip, and point tasks are a site plus a time block.

Eligibility gates are derived from the "Eligibility (doc)" column. Only
deterministic data lives here; nothing in this module is model-generated.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, Optional, Tuple

# Units of a task instance (Q-T3).
ROUND = "round"          # stairwell (street + building + stairwell) + time block
TRIP = "trip"            # one trip: origin -> destination, departure + duration
POINT = "point"          # site (aid point, shelter...) + time block

LIGHT, MODERATE, HEAVY = "light", "moderate", "heavy"

# Skill enum (spec §4.1). "languages" is satisfied by a non-empty languages list.
SKILLS = (
    "driver", "medical_paramedic", "medical_nurse", "first_aid_course",
    "care_training", "patient_handling", "kitchen", "plumbing",
    "radio_licensed", "streetwork", "teacher", "languages", "sign_language",
    "cyclist", "runner", "osp_member",
)

# Q-V2: skills are self-declared by default; these only count once verified,
# because they gate MED-*, LOG-3 or need a licence.
VERIFICATION_REQUIRED = frozenset({
    "medical_paramedic", "medical_nurse", "first_aid_course", "care_training",
    "patient_handling", "radio_licensed", "teacher",
})

# Ordered vetting levels (spec §4.1); higher index = stronger vetting.
VETTING_LEVELS = ("none", "id_checked", "vouched_by_org", "background_checked")


def vetting_rank(level: str) -> int:
    return VETTING_LEVELS.index(level)


@dataclass(frozen=True)
class TaskType:
    id: str
    category: str
    name: str
    problems: Tuple[str, ...]
    start_from: str
    suited_for: str
    effort: str
    pair: bool
    unit: str
    default_minutes: int
    skills_any: Tuple[str, ...] = ()     # needs at least one of these
    vetting_min: str = "none"
    needs_car: bool = False
    needs_climb: bool = False            # self-declared can_climb_10_floors
    manual_only: bool = False            # never auto-proposed; a human picks
    cold: bool = True                    # ticket 04: counts as time in the cold (outdoors)
    seated: bool = False                 # ticket 04: allowed at energy 1 (spec §5.3 seated tasks)


# Ticket 04: which work is "in the cold". Rounds and trips are outdoors or in
# unheated stairwells and cars, so they count. Point tasks run inside the aid
# or heating point, except these, which run outside (queues, tanker points,
# announcements, moving patients out). OTHER is unknown, so it counts as cold.
OUTDOOR_POINT_TASKS = frozenset({"WAT-2", "MED-4", "INFO-3", "ORD-1", "OTHER"})
# Seated tasks a volunteer at energy 1 may still be offered (spec §5.3 names
# INFO-2, HEAT-1 and LOG-4; desk work at the point is added).
SEATED_TASKS = frozenset({"INFO-2", "HEAT-1", "LOG-4", "INFO-4", "INFO-5", "LOG-2"})


def _t(id, category, name, problems, start_from, suited_for, effort, pair,
       unit, minutes=240, **kw) -> TaskType:
    kw.setdefault("cold", unit != POINT or id in OUTDOOR_POINT_TASKS)
    kw.setdefault("seated", id in SEATED_TASKS)
    return TaskType(id, category, name, tuple(problems), start_from,
                    suited_for, effort, pair, unit, minutes, **kw)


_TYPES = (
    _t("WAT-1", "water", "Carry water to upper floors", ["K4", "K7"], "Day 1",
       "Fit adults, ideally same-stairwell residents", HEAVY, True, ROUND,
       needs_climb=True),
    _t("WAT-2", "water", "Run water points and tanker queues", ["K4", "W14"],
       "Day 1", "Anyone", MODERATE, False, POINT),
    _t("WAT-3", "water", "Hand out containers, purification tablets, boiling instructions",
       ["W14", "W18"], "Day 2", "Anyone", LIGHT, False, POINT),
    _t("FOOD-1", "food", "Hand out food parcels at points", ["W7", "W8", "W23"],
       "Day 3", "Anyone", MODERATE, False, POINT),
    _t("FOOD-2", "food", "Deliver food to housebound people", ["K7", "W7"],
       "Day 2", "Fit, ideally in pairs", MODERATE, True, ROUND),
    _t("FOOD-3", "food", "Communal hot-meal cooking", ["K1", "W7", "S15"],
       "Day 2", "Kitchen experience", MODERATE, False, POINT,
       skills_any=("kitchen",)),
    _t("FOOD-4", "food", "Infant milk and food", ["W15"], "Day 1", "Anyone",
       LIGHT, False, POINT),
    _t("FOOD-5", "food", "Collect and distribute donations", ["W8"], "Day 2",
       "Has a car", MODERATE, False, TRIP, 90,
       skills_any=("driver",), needs_car=True),
    _t("MED-1", "medical", "Deliver medicines from the emergency pharmacy",
       ["W9", "K16"], "Day 2", "Trusted, pharmacist-supervised", MODERATE,
       True, TRIP, 60, vetting_min="vouched_by_org"),
    _t("MED-2", "medical", "Transport to dialysis or hospital",
       ["K11", "K6", "W6"], "Day 1", "Driver with fuel", MODERATE, False,
       TRIP, 90, skills_any=("driver",), needs_car=True),
    _t("MED-3", "medical", "Support staff in hospitals and care homes",
       ["K5", "K10"], "Day 1", "Care training", HEAVY, False, POINT,
       skills_any=("care_training", "medical_nurse", "medical_paramedic"),
       vetting_min="id_checked"),
    _t("MED-4", "medical", "Help evacuate care homes", ["K10"], "Day 2",
       "Strong, trained in moving patients", HEAVY, True, POINT,
       skills_any=("patient_handling",), vetting_min="id_checked"),
    _t("MED-5", "medical", "First aid at aid points", ["K16"], "Day 1",
       "Paramedics, nurses, people with a first-aid course", MODERATE, False,
       POINT, skills_any=("medical_paramedic", "medical_nurse", "first_aid_course")),
    _t("SEN-1", "seniors", "Door-to-door checks on seniors living alone",
       ["K7", "K1", "S20"], "Day 1", "Pairs", MODERATE, True, ROUND,
       vetting_min="id_checked"),
    _t("SEN-2", "seniors", "Check on oxygen and ventilator patients", ["K6"],
       "First hours", "Trained", MODERATE, True, ROUND,
       skills_any=("medical_paramedic", "medical_nurse", "care_training"),
       vetting_min="id_checked"),
    _t("SEN-3", "seniors", "Carry people down from high floors", ["K7", "K1"],
       "Day 2", "Strong, OSP, evacuation chairs", HEAVY, True, ROUND,
       skills_any=("osp_member", "patient_handling"), needs_climb=True),
    _t("SEN-4", "seniors", "Bring blankets, sleeping bags, hot-water bottles",
       ["K1"], "Night 1", "Anyone", LIGHT, False, ROUND),
    _t("SEN-5", "seniors", "Homeless outreach and referral to shelters",
       ["W19"], "Night 1", "Street-outreach experience", MODERATE, True,
       ROUND, skills_any=("streetwork",)),
    _t("HEAT-1", "heating", "Run heating and overnight points", ["K1", "W19"],
       "Day 1", "Anyone", LIGHT, False, POINT),
    _t("HEAT-2", "heating", "CO and candle warnings during rounds",
       ["K8", "K9"], "Evening 1", "Anyone after a short briefing", LIGHT,
       False, ROUND),
    _t("HEAT-3", "heating", "Help managers drain building pipes", ["K15"],
       "~Day 5", "Plumbing skills", HEAVY, True, ROUND,
       skills_any=("plumbing",)),
    _t("HEAT-4", "heating", "Animal care in temporary shelters", ["S17"],
       "Day 2", "Anyone", LIGHT, False, POINT),
    _t("INFO-1", "information", "Runners between points, hospitals and HQ",
       ["K3", "W10", "W16"], "Day 1", "Cyclists, runners", HEAVY, False,
       TRIP, 60, skills_any=("cyclist", "runner")),
    _t("INFO-2", "information", "Take help requests at points (substitute for 112)",
       ["K3"], "Hour 2", "Calm people after a briefing", LIGHT, False, POINT),
    _t("INFO-3", "information", "Post announcements and read them by megaphone",
       ["W3", "S16"], "Hour 2", "Anyone", LIGHT, False, POINT),
    _t("INFO-4", "information", "Translation; help for deaf and blind people",
       ["W20"], "Day 1", "Languages, sign language", LIGHT, False, POINT,
       skills_any=("languages", "sign_language")),
    _t("INFO-5", "information", "Ham radio as backup comms", ["K3", "W10"],
       "Day 1", "Licensed radio amateurs", LIGHT, False, POINT,
       skills_any=("radio_licensed",)),
    _t("INFO-6", "information", "Family-reunification boards", ["W3", "S2"],
       "Day 1", "Anyone", LIGHT, False, POINT),
    _t("LOG-1", "logistics", "Drivers with own cars", ["W6", "W24"], "Day 1",
       "Driver with fuel", MODERATE, False, TRIP, 90,
       skills_any=("driver",), needs_car=True),
    _t("LOG-2", "logistics", "Sign-ups for evacuation convoys", ["W24"],
       "Day 2", "Anyone", LIGHT, False, POINT),
    _t("LOG-3", "logistics", "Pick up children; childcare for service workers' children",
       ["S2", "S8"], "Day 1", "Teachers, vetted carers", MODERATE, True, TRIP,
       60, skills_any=("teacher",), vetting_min="background_checked"),
    _t("LOG-4", "logistics", "Phone and torch charging points", ["S6"],
       "Day 1", "Anyone", LIGHT, False, POINT),
    _t("ORD-1", "order", "Queue management at points", ["W23"], "Day 3",
       "Calm, backed by police or city guard", MODERATE, True, POINT),
    _t("ORD-2", "order", "Hand out bags for substitute toilets; waste collection",
       ["K14", "S10", "S11"], "Day 3", "Anyone", MODERATE, False, ROUND),
    _t("ORD-3", "order", "Post-crisis inventory of losses and needs",
       ["N8", "K15"], "Recovery", "Anyone", LIGHT, False, ROUND),
    # Q-T1: one "other" type for on-the-spot needs, always assigned by hand.
    _t("OTHER", "other", "Other task (described by staff, assigned by hand)",
       [], "Any time", "Chosen by the human coordinator", MODERATE, False,
       POINT, manual_only=True),
)

CATALOG: Dict[str, TaskType] = {t.id: t for t in _TYPES}


def get_type(type_id: str) -> Optional[TaskType]:
    return CATALOG.get(type_id)
