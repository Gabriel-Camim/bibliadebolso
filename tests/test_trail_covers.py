import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

import reading_plans
from app import create_app


class TrailCoverTest(unittest.TestCase):
    def test_every_trail_has_an_illustrated_cover(self):
        missing = sorted(set(reading_plans.PLANS) - reading_plans.ILLUSTRATED_COVERS)
        self.assertEqual(missing, [])

    def test_trails_page_uses_the_illustrations(self):
        directory = self.enterContext(TemporaryDirectory())
        app = create_app({"DATABASE": Path(directory) / "capas.sqlite3", "TESTING": True, "SECRET_KEY": "apenas-teste"})
        html = app.test_client().get("/trilhas").get_data(as_text=True)
        self.assertIn('class="cv cv-img"', html)
        self.assertIn("/static/capas/jonas-o-profeta-que-fugiu.webp", html)


if __name__ == "__main__":
    unittest.main()
