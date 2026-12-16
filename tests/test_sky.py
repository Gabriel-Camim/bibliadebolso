"""Céu do cartão: fases do dia em Brasília, nascer e pôr do sol de São Paulo e Lua."""
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import sky
from app import create_app


def at(month, day, hour, minute=0):
    return datetime(2026, month, day, hour, minute, tzinfo=sky.TZ)


class SkyTest(TestCase):
    def test_sun_times_for_sao_paulo(self):
        rise, set_ = sky.sun_times(at(12, 16, 12).date())
        self.assertTrue(at(12, 16, 5, 5) <= rise <= at(12, 16, 5, 35), rise)
        self.assertTrue(at(12, 16, 18, 35) <= set_ <= at(12, 16, 19, 10), set_)
        rise, set_ = sky.sun_times(at(6, 21, 12).date())          # dia mais curto: nasce tarde, põe cedo
        self.assertTrue(at(6, 21, 6, 35) <= rise <= at(6, 21, 7, 0), rise)
        self.assertTrue(at(6, 21, 17, 15) <= set_ <= at(6, 21, 17, 45), set_)

    def test_phase_names_through_the_day(self):
        expected = {2: "madrugada", 5: "nascer", 9: "manha", 14: "tarde", 18: "por", 22: "noite"}
        for hour, name in expected.items():
            self.assertEqual(sky.phase(at(12, 16, hour, 40 if hour == 18 else 15))["name"], name, hour)

    def test_dark_phases_and_celestial_body(self):
        day, night = sky.phase(at(12, 16, 13)), sky.phase(at(12, 16, 23))
        self.assertEqual((day["body"], day["dark"], day["stars"]), ("sol", False, False))
        self.assertEqual((night["body"], night["dark"], night["stars"]), ("lua", True, True))
        self.assertTrue(0 <= day["p"] <= 1 and 0 <= night["p"] <= 1)
        self.assertGreater(day["y"], 0)

    def test_sun_is_highest_at_midday_and_low_at_the_edges(self):
        self.assertLess(sky.phase(at(12, 16, 12, 10))["y"], sky.phase(at(12, 16, 6, 0))["y"])
        self.assertLess(sky.phase(at(12, 16, 12, 10))["y"], sky.phase(at(12, 16, 18, 20))["y"])

    def test_moon_has_eight_phases_over_a_lunar_month(self):
        start = sky.NEW_MOON
        seen = []
        for step in range(0, 30):
            seen.append(sky.moon(start + timedelta(days=step))["index"])
        self.assertEqual(set(seen), set(range(8)))
        self.assertEqual(sky.moon(start + timedelta(hours=1))["slug"], "nova")
        full = sky.moon(start + timedelta(days=sky.SYNODIC / 2))
        self.assertEqual((full["slug"], full["waxing"]), ("cheia", False))
        self.assertGreater(full["lit"], .98)
        self.assertTrue(sky.moon(start + timedelta(days=4))["waxing"])
        self.assertFalse(sky.moon(start + timedelta(days=20))["waxing"])

    def test_page_and_endpoint_carry_the_sky(self):
        with TemporaryDirectory() as directory:
            app = create_app(dict(TESTING=True, SECRET_KEY="somente-no-teste", DATABASE=Path(directory) / "t.sqlite3"))
            client = app.test_client()
            html = client.get("/").get_data(as_text=True)
            self.assertIn('data-sky="', html)
            self.assertIn('class="moon"', html)
            data = client.get("/api/ceu").get_json()
            self.assertIn(data["name"], ("madrugada", "nascer", "manha", "tarde", "por", "noite"))
            self.assertEqual(client.get("/api/ceu").headers["Cache-Control"], "no-store")
