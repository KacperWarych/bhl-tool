"""Pulpit koordynatora: strona główna panelu i jednopoleceniowy pokaz (start.py)."""
import importlib.util
import os
import tempfile
import unittest
from pathlib import Path

from coordinator.service import Coordinator
from coordinator.web import STYLE
from tests.helpers import PointTestCase
from tests import test_web

ROOT = Path(__file__).resolve().parents[1]


class PulpitTest(PointTestCase):
    request = test_web.WebFlowTest.request

    def setUp(self):
        super().setUp()
        from coordinator.web import make_app
        from tests.helpers import FIXED_NOW
        self.app = make_app(self.db_path, clock=lambda: FIXED_NOW)

    def test_root_is_the_dashboard(self):
        self.c.register_need('staff', name='Pani <b>H</b>', address='Brzozowa 7', category='welfare_check',
                             health='dependent', age=82, floor=8, living_alone=True)
        self.c.create_task('staff', 'SEN-2', starts_at='2026-12-06T18:00', ends_at='2026-12-06T19:30',
                           street='Brzozowa', building='7', stairwell='C')
        status, _, html = self.request('GET', '/')
        self.assertTrue(status.startswith('200'), status)
        self.assertIn('Coordinator dashboard', html)
        self.assertIn('The agent proposes, a person decides', html)
        self.assertIn('Pani &lt;b&gt;H&lt;/b&gt;', html)  # escaped
        self.assertNotIn('<b>H</b>', html)
        self.assertIn("<a href='/'>Dashboard</a>", html)
        self.assertIn('severity:', html)  # queue row explained in Polish

    def test_lilit_colours_are_screen_only(self):
        screen, _, printed = STYLE.partition('@media print')
        self.assertIn('@media screen', screen)
        self.assertNotIn('#EB670F'.lower(), printed.lower())


class StartScriptTest(unittest.TestCase):
    def test_demo_database_is_seeded_offline(self):
        spec = importlib.util.spec_from_file_location('start_demo', ROOT / 'start.py')
        start = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(start)
        with tempfile.TemporaryDirectory() as d:
            start.BAZA = os.path.join(d, 'pokaz.sqlite')
            start.przygotuj_baze(zostaw=False)
            c = Coordinator.open(start.BAZA)
            try:
                self.assertEqual(len(c.list_needs()), len(start.POTRZEBUJACY) + len(start.WIECEJ_POTRZEB))
                self.assertTrue(c.escalations())  # one person unchecked for over 24 h
                self.assertEqual(len(c.pending_lilit_intakes()), 1 + len(start.ZAPISY_LILIT))
                self.assertTrue(c.list_volunteers())
            finally:
                c.conn.close()


if __name__ == '__main__':
    unittest.main()
