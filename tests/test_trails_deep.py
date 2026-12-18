"""Trilhas profundas: conteúdo conferido contra a Bíblia do site, páginas da lição e eventos de cursos."""
import copy
import json
import pathlib
import tempfile
from datetime import date
from unittest import TestCase
from unittest.mock import patch

import achievements
import trails_deep
from app import create_app
from core import get_db
from reading_plans import FAMILY_NAMES, PLANS


class DeepContentTest(TestCase):
    def test_every_deep_trail_passes_the_checker(self):
        files = sorted(trails_deep.DIR.glob("*.json"))
        self.assertTrue(files)
        for path in files:
            data = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(trails_deep.check(data), [], path.stem)
            self.assertIn(data["slug"], PLANS)
            self.assertIn(data["family"], FAMILY_NAMES)

    def test_checker_catches_invented_reference_and_misquote(self):
        data = json.loads((trails_deep.DIR / "perdidos-e-achados.json").read_text(encoding="utf-8"))
        broken = copy.deepcopy(data)
        broken["lessons"][0]["conexoes"][0]["ref"] = ["MAT", 99, 1, 2]
        self.assertTrue(any("MAT" in p or "99" in p for p in trails_deep.check(broken)))
        broken = copy.deepcopy(data)
        broken["lessons"][2]["ensinamento"][0] += ' Jesus disse: "quem não trabalha não come aos domingos".'
        self.assertTrue(trails_deep.check(broken))
        broken = copy.deepcopy(data)
        broken["lessons"][1]["curiosidade"]["tag"] = "certeza"
        self.assertTrue(trails_deep.check(broken))


class DeepPagesTest(TestCase):
    def setUp(self):
        self.dir = pathlib.Path(tempfile.mkdtemp())
        self.app = create_app({"TESTING": True, "SECRET_KEY": "x" * 40, "DATABASE": self.dir / "t.sqlite3",
                               "APP_DATA_DIR": str(self.dir), "OWNER_GOOGLE_SUB": "dono"})
        with self.app.app_context():
            db = get_db()
            with db:
                db.execute("INSERT INTO users(google_sub,email,name,phone_e164) VALUES('ana','ana@example.invalid','Ana','+5511987654310')")
        self.c = self.app.test_client()
        self.day = date(2026, 3, 10)
        self.enterContext(patch("journey.today", side_effect=lambda: self.day))

    def test_lesson_page_shows_the_rich_parts_and_verse_text(self):
        html = self.c.get("/trilhas/perdidos-e-achados/dia/3").get_data(as_text=True)
        for part in ("O que a passagem ensina", "Conexões na Bíblia", "Curiosidade", "Consenso entre estudiosos",
                     "Para conversar em grupo", "Oração", "Como este conteúdo foi feito", "splanchnízomai"):
            self.assertIn(part, html)
        self.assertIn("Certamente terei misericórdia dele", html)     # Jeremias 31:20, vindo da Bíblia do site
        self.assertIn("categoria=conteudo", html)

    def test_index_filters_by_family(self):
        html = self.c.get("/trilhas?familia=parabolas").get_data(as_text=True)
        self.assertIn("Perdidos", html)
        self.assertNotIn("Quando a cabeça", html)
        self.assertIn("Estudo profundo", self.c.get("/trilhas").get_data(as_text=True))

    def test_course_events_count_for_the_day_and_unlock_achievements(self):
        c = self.c
        with c.session_transaction() as s:
            s["_csrf"], s["user_id"] = "tok", 1
        with self.app.test_request_context():
            from flask import g
            db = get_db()
            g.user = db.execute("SELECT * FROM users WHERE id=1").fetchone()
            achievements.emit(db, 1, "aula_concluida", {"course_id": 7, "lesson_id": 1})
            achievements.emit(db, 1, "aula_concluida", {"course_id": 7, "lesson_id": 1})      # repetido não conta de novo
            achievements.emit(db, 1, "curso_concluido", {"course_id": 7, "group_id": 3, "lessons": 1})
            rows = db.execute("SELECT kind, ref FROM journey_events WHERE user_id=1 ORDER BY kind").fetchall()
            self.assertEqual([tuple(r) for r in rows], [("aula", "7:1"), ("curso_done", "7")])
            have = {r[0] for r in db.execute("SELECT slug FROM user_achievements WHERE user_id=1")}
        self.assertTrue({"primeira-aula", "curso-concluido"} <= have)


class BatchToolTest(TestCase):
    def test_requests_carry_real_verse_text_and_refuse_bad_references(self):
        import sys
        sys.path.insert(0, "tools")
        import trilhas_lote as lote
        pilot = json.loads(lote.PILOT.read_text(encoding="utf-8"))
        outline = {"slug": "teste", "title": "Teste", "family": "parabolas",
                   "licoes": [{"titulo": "A ovelha", "passagem": ["LUK", 15, 1, 7], "apoio": [], "foco": "x"}]}
        request = lote._lesson_request(outline, 0, outline["licoes"][0])
        self.assertEqual(request["params"]["model"], "claude-sonnet-5-5")
        self.assertIn("Qual de vocês", request["params"]["messages"][0]["content"])
        review = lote._review_request("teste", 0, pilot["lessons"][0])
        self.assertEqual(review["params"]["model"], "claude-haiku-5-5")
        with self.assertRaises(ValueError):
            lote._text_of("LUK", 99, 1, 2)
