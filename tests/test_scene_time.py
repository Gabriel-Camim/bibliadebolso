"""A paisagem do versículo do dia segue a hora de Brasília."""
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from app import create_app
import scene_time


class ScenePeriod(TestCase):
    def test_hours_in_brasilia(self):
        # 2026-12-17 em UTC; Brasília fica 3 horas atrás.
        cases = {8: "amanhecer", 10: "amanhecer", 11: "dia", 18: "dia", 19: "entardecer",
                 21: "entardecer", 22: "noite", 3: "noite", 7: "noite"}
        for utc_hour, expected in cases.items():
            with self.subTest(utc_hour=utc_hour):
                now = datetime(2026, 12, 17, utc_hour, 30, tzinfo=timezone.utc)
                self.assertEqual(scene_time.period(now), expected)

    def test_every_period_has_a_label(self):
        for hour in range(24):
            now = datetime(2026, 12, 17, hour, tzinfo=scene_time.BRT)
            self.assertIn(scene_time.period(now), scene_time.LABELS)

    def test_browser_uses_the_same_limits(self):
        source = (Path(__file__).resolve().parent.parent / "static" / "site.js").read_text(encoding="utf-8")
        self.assertIn('timeZone:"America/Sao_Paulo"', source)
        for limit in ("hour >= 5 && hour < 8", "hour >= 8 && hour < 16", "hour >= 16 && hour < 19"):
            self.assertIn(limit, source)


class ReaderScene(TestCase):
    def setUp(self):
        folder = self.enterContext(TemporaryDirectory())
        self.client = create_app(dict(TESTING=True, SECRET_KEY="teste",
                                      DATABASE=Path(folder) / "scene.db")).test_client()

    def test_home_marks_the_period_and_describes_it(self):
        with patch("scene_time.period", return_value="noite"):
            page = self.client.get("/").get_data(as_text=True)
        figure = re.search(r'<figure class="illustration"[^>]*>', page)[0]
        self.assertIn('data-period="noite"', figure)
        self.assertIn('aria-label="Jesus com ovelhas nas colinas à noite"', figure)
        labels = re.search(r'data-period-labels="([^"]*)"', figure)[1]
        decoded = json.loads(labels.replace("&#34;", '"').replace("&quot;", '"'))
        self.assertEqual(set(decoded), set(scene_time.LABELS))
