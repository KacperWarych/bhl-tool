"""Ticket 03: rule-based fallback ranking."""
import io
import json
import os
import random
import sqlite3
from contextlib import redirect_stdout

from coordinator import db
from coordinator.catalog import CATALOG
from coordinator.cli import run
from coordinator.ranking import RULE_LABELS, RankingContext, TaskPlace, rank
from coordinator.service import Coordinator
from tests.helpers import FIXED_NOW, PointTestCase

HOME = dict(home_street="Wrzosowa", home_building="12", home_stairwell="B")


class RankingTest(PointTestCase):
    def round_task(self, type_id, day="06", **kw):
        kw.setdefault("street", "Wrzosowa")
        kw.setdefault("building", "12")
        kw.setdefault("stairwell", "B")
        return self.c.create_task("staff-ewa", type_id, starts_at=f"2026-12-{day}T10:00",
                                  ends_at=f"2026-12-{day}T12:00", **kw)

    def ranking(self, tid):
        return self.c.check_eligibility(tid).ranking

    def order(self, tid):
        return [cd["volunteer_id"] for cd in self.ranking(tid)["candidates"]]

    def by_id(self, tid):
        return {cd["volunteer_id"]: cd for cd in self.ranking(tid)["candidates"]}

    def complete(self, tid, vid):
        self.c.propose(tid, "staff-ewa")
        self.c.accept(tid, vid, "lead-jan")
        self.c.start(tid, "staff-ewa")
        self.c.complete(tid, "staff-ewa")

    # -- acceptance: same inputs, same ranking ------------------------------
    def test_same_inputs_always_produce_the_same_ranking(self):
        for i in range(6):
            self.volunteer(name=f"V{i}", home_street=["Wrzosowa", "Lipowa"][i % 2],
                           home_building=str(10 + i % 3), home_stairwell="AB"[i % 2],
                           experience=["WAT-1 2025"] if i == 4 else [])
        tid = self.round_task("WAT-1")
        first = self.ranking(tid)
        for _ in range(3):
            self.assertEqual(self.ranking(tid), first)
        p1, p2 = self.c.propose(tid, "staff-ewa"), self.c.propose(tid, "staff-ewa")
        rows = [self.c.conn.execute("SELECT candidates, ranking FROM proposals WHERE id = ?",
                                    (p,)).fetchone() for p in (p1, p2)]
        self.assertEqual(tuple(rows[0]), tuple(rows[1]))
        self.assertEqual(json.loads(rows[0]["ranking"]), first)

        # The ranker itself ignores input order.
        r = self.c.check_eligibility(tid)
        ctx = self.c.ranking_context(r.task, r.ttype)
        vols = list(r.eligible)
        for seed in range(5):
            random.Random(seed).shuffle(vols)
            self.assertEqual(rank(r.ttype, vols, {}, ctx)["candidates"], first["candidates"])

    def test_identical_point_files_rank_identically(self):
        results = []
        for _ in range(2):
            path = os.path.join(self._tmp.name, f"copy{len(results)}.sqlite")
            from coordinator.service import init_point
            init_point(path, "PT", "Test point")
            c = Coordinator.open(path, clock=lambda: FIXED_NOW)
            for i in range(4):
                c.register_volunteer("staff-ewa", name=f"V{i}", contact="1", home_street="Wrzosowa",
                                     home_building="12", home_stairwell="AB"[i % 2], skills=[],
                                     can_carry_20kg=True, can_climb_10_floors=i != 1,
                                     cold_tolerance_hours=4, availability=["00:00-24:00"])
            tid = c.create_task("staff-ewa", "WAT-1", starts_at="2026-12-06T10:00",
                                ends_at="2026-12-06T12:00", street="Wrzosowa", building="12", stairwell="B")
            results.append(c.check_eligibility(tid).ranking)
            c.conn.close()
        self.assertEqual(results[0], results[1])

    # -- acceptance: one-line reason naming the deciding rule ---------------
    def test_each_candidate_gets_a_one_line_reason_naming_the_rule(self):
        self.volunteer(name="Elsewhere", home_street="Lipowa")
        self.volunteer(name="Same street", home_street="Wrzosowa", home_building="3")
        self.volunteer(name="Same stairwell", **HOME)
        tid = self.round_task("SEN-4")
        cands = self.ranking(tid)["candidates"]
        self.assertEqual([cd["rank"] for cd in cands], [1, 2, 3])
        self.assertEqual([cd["volunteer_id"] for cd in cands], ["PT-V0003", "PT-V0002", "PT-V0001"])
        for cd in cands:
            self.assertNotIn("\n", cd["reason"])
            self.assertIn(cd["rule"], RULE_LABELS)
            self.assertIn(RULE_LABELS[cd["rule"]], cd["reason"])
        self.assertEqual(cands[0]["reason"],
                         "proximity decided over PT-V0002: lives in the same stairwell")
        self.assertEqual(cands[2]["reason"],
                         "proximity put PT-V0002 ahead (lives on the same street); here: lives on another street")

    def test_full_tie_is_broken_by_registration_order_and_says_so(self):
        a, b = self.volunteer(), self.volunteer()
        tid = self.point_task("INFO-2")
        cands = self.ranking(tid)["candidates"]
        self.assertEqual([cd["volunteer_id"] for cd in cands], [a, b])
        self.assertTrue(cands[0]["reason"].startswith("tie-break"), cands[0]["reason"])
        self.assertEqual(cands[0]["rule"], "tie_break")

    def test_only_candidate(self):
        vid = self.volunteer()
        tid = self.point_task("INFO-2")
        self.assertEqual(self.by_id(tid)[vid]["reason"], "only eligible candidate")

    # -- the rules and their fixed order ------------------------------------
    def test_skill_fit_prefers_same_stairwell_resident_for_wat1(self):
        street = self.volunteer(name="Same street", home_street="Wrzosowa", home_building="3")
        resident = self.volunteer(name="Resident", **HOME)
        tid = self.round_task("WAT-1")
        self.assertEqual(self.order(tid), [resident, street])
        self.assertEqual(self.by_id(tid)[resident]["rule"], "skill_fit")
        self.assertIn("same-stairwell resident", self.by_id(tid)[resident]["reason"])

    def test_skill_fit_comes_before_proximity(self):
        # FOOD-2 prefers "fit": a fit volunteer from another street beats a
        # neighbour who cannot carry 20 kg.
        neighbour = self.volunteer(name="Neighbour", can_carry_20kg=False, **HOME)
        fit = self.volunteer(name="Fit", home_street="Lipowa")
        tid = self.round_task("FOOD-2")
        self.assertEqual(self.order(tid), [fit, neighbour])
        self.assertEqual(self.by_id(tid)[fit]["rule"], "skill_fit")

    def test_energy_fit_keeps_strong_volunteers_off_light_tasks_while_heavy_ones_wait(self):
        strong = self.volunteer(name="Strong")
        light = self.volunteer(name="Not strong", can_carry_20kg=False, can_climb_10_floors=False)
        info = self.point_task("INFO-2", starts_at="2026-12-06T10:00", ends_at="2026-12-06T12:00")
        self.assertEqual(self.order(info), [strong, light])     # no heavy task waiting: tie-break
        heavy = self.round_task("WAT-1")                        # overlapping heavy task waits
        self.assertEqual(self.order(info), [light, strong])
        self.assertEqual(self.by_id(info)[light]["rule"], "energy_fit")
        self.assertIn(heavy, self.by_id(info)[light]["reason"])
        # ...and on the heavy task itself, the strong volunteer is first.
        # No eligible partner: capacity still excludes the other volunteer,
        # and the strong volunteer cannot take this pair task alone.
        self.assertEqual(self.order(heavy), [])
        self.assertIn('pair:', str(self.c.check_eligibility(heavy).excluded[strong]))

    def test_energy_fit_prefers_strong_on_heavy_tasks(self):
        # HEAT-3 is heavy (carry 20 kg required) but does not require climbing;
        # the volunteer who also climbs 10 floors counts as strong.
        weak = self.volunteer(name="Carries, no climb", skills=["plumbing"], can_climb_10_floors=False)
        strong = self.volunteer(name="Strong", skills=["plumbing"])
        tid = self.round_task("HEAT-3", street="Lipowa", building="1", stairwell="A")
        self.assertEqual(self.order(tid), [strong, weak])
        self.assertEqual(self.by_id(tid)[strong]["rule"], "energy_fit")

    def test_experience_tags_break_a_proximity_tie(self):
        plain = self.volunteer(name="Plain")
        veteran = self.volunteer(name="Veteran", experience=["heating point 2024", "flood 2024"])
        tid = self.point_task("HEAT-1")
        self.assertEqual(self.order(tid), [veteran, plain])
        self.assertEqual(self.by_id(tid)[veteran]["rule"], "experience")
        self.assertIn("heating point 2024", self.by_id(tid)[veteran]["reason"])
        self.assertNotIn("flood", self.by_id(tid)[veteran]["reason"])

    def test_fairness_spreads_unpleasant_tasks(self):
        a, b = self.volunteer(name="A"), self.volunteer(name="B")
        earlier = self.round_task("ORD-2", day="05", street="Lipowa", building="1", stairwell="A")
        self.complete(earlier, a)
        tid = self.round_task("WAT-1", street="Lipowa", building="1", stairwell="A")
        self.assertEqual(self.order(tid), [b, a])
        self.assertEqual(self.by_id(tid)[b]["rule"], "fairness")
        self.assertIn("0 unpleasant tasks in the last 24 h", self.by_id(tid)[b]["reason"])
        # Fairness only applies to unpleasant tasks: a light task is a plain tie.
        self.assertEqual(self.order(self.point_task("INFO-2")), [a, b])

    def test_refused_assignment_does_not_count_against_fairness(self):
        a, b = self.volunteer(name="A"), self.volunteer(name="B")
        earlier = self.round_task("WAT-1", day="05", street="Lipowa", building="1", stairwell="A")
        self.c.propose(earlier, "staff-ewa")
        self.c.accept(earlier, a, "lead-jan")
        self.c.refuse(earlier, a, "staff-ewa", "sick")
        tid = self.round_task("WAT-1", street="Lipowa", building="1", stairwell="A")
        self.assertEqual(self.order(tid), [a, b])

    # -- acceptance: continuity outranks proximity for SEN-1 / SEN-2 --------
    def _continuity_case(self, type_id, **skill):
        regular = self.volunteer(name="Regular visitor", home_street="Lipowa", vetting="id_checked", **skill)
        # A previous pair visited together; the new neighbour has no visit history.
        partner = self.volunteer(name='Previous partner', home_street='Lipowa', vetting='id_checked', **skill)
        visit = self.round_task(type_id, day="05")
        self.c.propose(visit, "staff-ewa")
        self.c.accept(visit, regular, "lead-jan")
        self.c.start(visit, "staff-ewa")
        self.c.complete(visit, "staff-ewa")
        neighbour = self.volunteer(name="Neighbour", vetting="id_checked", **HOME, **skill)
        with self.c.conn:
            self.c.conn.execute("UPDATE volunteers SET availability='[\"18:00-20:00\"]' WHERE id=?", (partner,))
        tid = self.round_task(type_id)
        self.assertEqual(self.order(tid), [regular, neighbour])
        top = self.by_id(tid)[regular]
        self.assertEqual(top["rule"], "continuity")
        self.assertIn("has visited these seniors before (1 done visit)", top["reason"])
        self.assertEqual(self.by_id(tid)[neighbour]["reason"],
                         f"continuity put {regular} ahead (has visited these seniors before (1 done visit));"
                         " here: nothing on this rule; also lives in the same stairwell")
        return regular, neighbour

    def test_continuity_outranks_proximity_for_sen1(self):
        self._continuity_case("SEN-1")

    def test_continuity_outranks_proximity_for_sen2(self):
        self._continuity_case("SEN-2", skills=["care_training"], verified_skills=["care_training"])

    def test_continuity_only_counts_done_visits_to_the_same_stairwell(self):
        regular = self.volunteer(name="Regular", home_street="Lipowa", vetting="id_checked")
        neighbour = self.volunteer(name="Neighbour", vetting="id_checked", **HOME)
        other_stairwell = self.round_task("SEN-1", day="05", stairwell="A")
        self.complete(other_stairwell, regular)
        missed = self.round_task("SEN-1", day="04")
        self.c.propose(missed, "staff-ewa")
        self.c.accept(missed, regular, "lead-jan")
        self.c.start(missed, "staff-ewa")
        self.c.mark_not_done(missed, "staff-ewa", "no answer")
        tid = self.round_task("SEN-1")
        self.assertEqual(self.order(tid), [neighbour, regular])
        self.assertEqual(self.by_id(tid)[neighbour]["rule"], "proximity")

    def test_continuity_is_not_used_outside_sen1_sen2(self):
        regular = self.volunteer(name="Regular", home_street="Lipowa")
        neighbour = self.volunteer(name="Neighbour", **HOME)
        self.complete(self.round_task("SEN-4", day="05"), regular)
        self.assertEqual(self.order(self.round_task("SEN-4")), [neighbour, regular])

    # -- acceptance: rules that excluded strong candidates -------------------
    def test_shows_rules_that_excluded_strong_candidates(self):
        resident = self.volunteer(name="Resident, busy", availability=["18:00-22:00"], **HOME)
        neighbour = self.volunteer(name="Same building, off shift", availability=["18:00-22:00"],
                                   home_street="Wrzosowa", home_building="12", home_stairwell="A")
        no_climb = self.volunteer(name="Same building, no climb", can_climb_10_floors=False,
                                  home_street="Wrzosowa", home_building="12", home_stairwell="A")
        others = [self.volunteer(name=f"Other {i}", home_street="Lipowa") for i in range(3)]
        far_excluded = self.volunteer(name="Far, cannot climb", home_street="Lipowa",
                                      can_climb_10_floors=False)
        tid = self.round_task("WAT-1")
        r = self.ranking(tid)
        self.assertEqual([cd["volunteer_id"] for cd in r["candidates"]], others)
        strong = {s["volunteer_id"]: s for s in r["strong_excluded"]}
        # Resident and neighbour would beat the top 3. The no-climb neighbour would
        # lose energy fit on a heavy task anyway, so is not a strong candidate.
        self.assertEqual(set(strong), {resident, neighbour})
        self.assertNotIn(far_excluded, strong)
        self.assertEqual(strong[neighbour]["would_rank"], 2)
        self.assertEqual(strong[resident]["would_rank"], 1)
        self.assertIn("preferred profile (same-stairwell resident)", strong[resident]["strengths"])
        self.assertEqual(strong[resident]["excluded_by"], ["availability: time block outside 18:00-22:00"])
        self.assertEqual(strong[neighbour]["strengths"],
                         ["strong (carries 20 kg, climbs 10 floors) for a heavy task", "lives in the same building"])
        self.assertIn(no_climb, self.c.check_eligibility(tid).excluded)

        # Recorded with the proposal and in the audit event.
        self.c.propose(tid, "staff-ewa")
        event = self.c.audit_log(tid)[-1]
        self.assertEqual(event["type"], "task.proposed")
        self.assertEqual(event["payload"]["ranking"], r)
        self.assertEqual(event["payload"]["candidates"], others)

    def test_strong_excluded_when_nobody_is_eligible(self):
        busy = self.volunteer(name="Off shift", availability=["18:00-20:00"], **HOME)
        tid = self.round_task("SEN-4")
        r = self.ranking(tid)
        self.assertEqual(r["candidates"], [])
        self.assertEqual(r["strong_excluded"][0]["volunteer_id"], busy)
        self.assertIn("lives in the same stairwell", r["strong_excluded"][0]["strengths"])

    def test_excluded_volunteer_with_no_rule_in_their_favour_is_not_strong(self):
        nurse = self.volunteer(name="Nurse", skills=["medical_nurse"], verified_skills=["medical_nurse"])
        driver = self.volunteer(name="Driver only", skills=["driver"])
        tid = self.point_task("MED-5")
        r = self.ranking(tid)
        self.assertEqual([cd["volunteer_id"] for cd in r["candidates"]], [nurse])
        self.assertEqual(r["strong_excluded"], [])
        self.assertIn(driver, self.c.check_eligibility(tid).excluded)

    # -- human approval is unchanged ----------------------------------------
    def test_ranking_assigns_nobody_and_any_candidate_can_be_accepted(self):
        vids = [self.volunteer(name=f"V{i}") for i in range(5)]
        tid = self.point_task("INFO-2")
        self.c.propose(tid, "staff-ewa")
        self.assertIsNone(self.c.get_task(tid)["assigned_volunteer_id"])
        self.c.accept(tid, vids[4], "lead-jan")   # pick another: rank 5
        self.assertEqual(self.c.get_task(tid)["assigned_volunteer_id"], vids[4])

    # -- CLI -----------------------------------------------------------------
    def test_cli_shows_top_three_reasons_and_strong_exclusions(self):
        self.volunteer(name="Resident, busy", availability=["18:00-22:00"], **HOME)
        for i in range(4):
            self.volunteer(name=f"Other {i}", home_street="Lipowa")
        tid = self.round_task("WAT-1")
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(run(["--db", self.db_path, "propose", tid, "--as", "staff-ewa"]), 0)
        text = out.getvalue()
        self.assertIn("Rule order: skill fit > energy fit > continuity > proximity > experience > fairness", text)
        self.assertIn("Top 3 candidates:", text)
        self.assertIn("#1 PT-V0002", text)
        self.assertIn("#3 PT-V0004", text)
        self.assertNotIn("#4 PT-V0005  ", text)
        self.assertIn("Other eligible (staff may pick another): #4 PT-V0005", text)
        self.assertIn("strong candidate excluded PT-V0001 Resident, busy (would rank #1): "
                      "availability: time block outside 18:00-22:00", text)


class UpgradeTest(PointTestCase):
    def test_version_2_point_file_gains_the_ranking_column(self):
        path = os.path.join(self._tmp.name, "v2.sqlite")
        conn = sqlite3.connect(path)
        conn.executescript(db.SCHEMA.replace(
            "excluded     TEXT NOT NULL,  -- JSON {volunteer_id: [reasons]}\n"
            "    ranking      TEXT NOT NULL DEFAULT '{}'  -- JSON from coordinator.ranking.rank (ticket 03)",
            "excluded TEXT NOT NULL"))
        conn.execute("INSERT INTO meta VALUES ('point_id', 'PT'), ('point_name', 'Old')")
        conn.executemany("INSERT INTO task_types VALUES (?, ?, ?, ?, ?)",
                         [(t.id, t.category, t.name, t.unit, int(t.manual_only)) for t in CATALOG.values()])
        conn.execute("PRAGMA user_version = 2")
        conn.commit()
        self.assertNotIn("ranking", {r[1] for r in conn.execute("PRAGMA table_info(proposals)")})
        conn.close()
        c = Coordinator.open(path, clock=lambda: FIXED_NOW)
        try:
            self.assertIn("ranking", {r[1] for r in c.conn.execute("PRAGMA table_info(proposals)")})
            self.assertEqual(c.conn.execute("PRAGMA user_version").fetchone()[0], db.SCHEMA_VERSION)
            vid = c.register_volunteer("staff-ewa", name="A", contact="1", home_street="X", skills=[],
                                       can_carry_20kg=True, can_climb_10_floors=True,
                                       cold_tolerance_hours=4, availability=["00:00-24:00"])
            tid = c.create_task("staff-ewa", "INFO-2", starts_at="2026-12-06T10:00", ends_at="2026-12-06T12:00")
            pid = c.propose(tid, "staff-ewa")
            stored = json.loads(c.conn.execute("SELECT ranking FROM proposals WHERE id = ?", (pid,)).fetchone()[0])
            self.assertEqual(stored["candidates"][0]["volunteer_id"], vid)
        finally:
            c.conn.close()


class PureRankerTest(PointTestCase):
    def test_rank_reads_no_database_or_clock(self):
        vids = [self.volunteer(name=f"V{i}") for i in range(2)]
        vols = [self.c.get_volunteer(v) for v in vids]
        out = rank(CATALOG["INFO-2"], vols, {}, RankingContext(TaskPlace()))
        self.assertEqual([cd["volunteer_id"] for cd in out["candidates"]], vids)
