from __future__ import annotations

import os
import tempfile
import unittest
from datetime import datetime

from coordinator.service import Coordinator, init_point

FIXED_NOW = datetime(2026, 12, 6, 9, 30, 0)


def volunteer_fields(**overrides) -> dict:
    """The six required fields, synthetic values."""
    fields = dict(
        name="Test Volunteer", contact="600-000-999", home_street="Wrzosowa",
        skills=[], can_carry_20kg=True, can_climb_10_floors=True,
        cold_tolerance_hours=4, availability=["00:00-24:00"],
    )
    fields.update(overrides)
    return fields


class PointTestCase(unittest.TestCase):
    """Fresh on-disk SQLite point database per test."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self._tmp.name, "point.sqlite")
        init_point(self.db_path, "PT", "Test point")
        self.c = Coordinator.open(self.db_path, clock=lambda: FIXED_NOW)

    def tearDown(self):
        self.c.conn.close()
        self._tmp.cleanup()

    def volunteer(self, **overrides) -> str:
        return self.c.register_volunteer("staff-ewa", **volunteer_fields(**overrides))

    def point_task(self, type_id="INFO-2", **kw) -> str:
        kw.setdefault("starts_at", "2026-12-06T10:00")
        kw.setdefault("ends_at", "2026-12-06T12:00")
        return self.c.create_task("staff-ewa", type_id, **kw)
