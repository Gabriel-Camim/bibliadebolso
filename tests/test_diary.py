import sqlite3
from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import diary
from app import create_app
from core import get_db


class DiaryTests(TestCase):
    def setUp(self):
        folder = self.enterContext(TemporaryDirectory())
        self.app = create_app(dict(TESTING=True, SECRET_KEY="teste", DATABASE=Path(folder) / "d.db"))
        with self.app.app_context():
            db = get_db()
            with db:
                db.execute("INSERT INTO users(google_sub,email,name,phone_e164) VALUES('a','a@x.test','Ana','+5511987654321')")
                db.execute("INSERT INTO users(google_sub,email,name,phone_e164) VALUES('b','b@x.test','Beto','+5511987654322')")
        self.client = self.app.test_client()
        self.login(1)

    def login(self, uid):
        with self.client.session_transaction() as s:
            s["user_id"] = uid
            s["_csrf"] = "t"

    def post(self, path, **data):
        return self.client.post(path, data={"csrf_token": "t", **data})

    def test_requires_login(self):
        anon = self.app.test_client()
        r = anon.get("/diario")
        self.assertEqual(r.status_code, 302)
        self.assertIn("/entrar", r.location)
        self.assertEqual(anon.post("/diario", data={"body": "x"}).status_code in (400, 401, 403), True)

    def test_create_free_entry_with_mood_tags_and_prayer(self):
        r = self.post("/diario", body="Hoje fui grato", mood="grato", tags="Família, #fé fé", is_prayer="1", prompt=diary.todays_prompt())
        self.assertEqual(r.status_code, 303)
        html = self.client.get("/diario").get_data(as_text=True)
        self.assertIn("Hoje fui grato", html)
        self.assertIn("#família", html)
        self.assertIn("#fé", html)
        self.assertIn("Grato", html)
        self.assertIn("Você já respondeu hoje", html)
        self.assertNotIn("noindex-fail", html)

    def test_bible_notes_appear_without_being_copied_or_lost(self):
        self.client.post("/biblia/marcacoes", json={"book": "JHN", "chapter": 3, "start_verse": 16, "end_verse": 16, "color": "gold",
                                                "title": "Amor", "body": "Para sempre"}, headers={"X-CSRF-Token": "t"})
        html = self.client.get("/diario").get_data(as_text=True)
        self.assertIn("João 3:16", html)
        self.assertIn("Para sempre", html)
        with self.app.app_context():
            self.assertEqual(get_db().execute("SELECT COUNT(*) FROM bible_notes").fetchone()[0], 1)
            self.assertEqual(get_db().execute("SELECT COUNT(*) FROM diary_entries").fetchone()[0], 0)

    def test_entries_are_private_per_user(self):
        self.post("/diario", body="segredo da Ana")
        self.login(2)
        self.assertNotIn("segredo da Ana", self.client.get("/diario").get_data(as_text=True))
        self.assertEqual(self.post("/diario/1/excluir").status_code, 404)
        self.assertEqual(self.post("/diario/1", body="roubado").status_code, 404)
        self.login(1)
        self.assertIn("segredo da Ana", self.client.get("/diario").get_data(as_text=True))

    def test_search_is_accent_insensitive_and_filters_tags_and_answered(self):
        self.post("/diario", body="Orei pela minha avó", tags="oração", is_prayer="1")
        self.post("/diario", body="Passeio no parque", tags="lazer")
        html = self.client.get("/diario?q=avo").get_data(as_text=True)
        self.assertIn("Orei pela minha avó", html)
        self.assertNotIn("Passeio no parque", html)
        self.assertNotIn("Passeio no parque", self.client.get("/diario?marcador=oração").get_data(as_text=True))
        self.assertIn("Nada encontrado", self.client.get("/diario?tipo=respondidas").get_data(as_text=True))
        self.assertEqual(self.post("/diario/2/respondida").status_code, 422)       # não é pedido de oração
        self.assertEqual(self.post("/diario/1/respondida").status_code, 303)
        self.assertIn("Orei pela minha avó", self.client.get("/diario?tipo=respondidas").get_data(as_text=True))

    def test_edit_and_delete(self):
        self.post("/diario", body="antes")
        self.post("/diario/1", body="depois", mood="paz")
        self.assertIn("depois", self.client.get("/diario").get_data(as_text=True))
        self.post("/diario/1/excluir")
        self.assertIn("ainda está vazio", self.client.get("/diario").get_data(as_text=True))

    def test_validation(self):
        self.assertEqual(self.post("/diario", body="   ").status_code, 422)
        self.assertEqual(self.post("/diario", body="x" * 4001).status_code, 422)
        self.assertEqual(self.post("/diario", body="ok", mood="inventado").status_code, 422)

    def test_year_ago_and_week_helpers(self):
        today = diary._today()
        old = {"day": today.replace(year=today.year - 1) if not (today.month == 2 and today.day == 29) else today.replace(year=today.year - 1, day=28),
               "body": "um ano atrás", "title": ""}
        recent = {"day": today - timedelta(days=2), "body": "semana", "title": ""}
        far = {"day": today - timedelta(days=30), "body": "antigo", "title": ""}
        self.assertEqual(diary.year_ago([old, recent, far], today), [old])
        self.assertEqual(diary.week_entries([old, recent, far], today), [recent])

    def test_weekly_summary_needs_consent_and_only_prepares_a_draft(self):
        self.post("/diario", body="Semana difícil mas grata")
        self.assertEqual(self.post("/diario/resumo").status_code, 422)
        r = self.post("/diario/resumo", aceite="1")
        self.assertEqual(r.status_code, 303)
        self.assertIn("/estudar/", r.location)
        with self.client.session_transaction() as s:
            self.assertIn("Semana difícil mas grata", s["diary_draft"])
        with self.app.app_context():                   # nada foi consumido da cota nem enviado
            self.assertEqual(get_db().execute("SELECT COUNT(*) FROM study_turns").fetchone()[0], 0)

    def test_export_page_lists_everything_in_order(self):
        self.post("/diario", body="primeira")
        self.post("/diario", body="segunda")
        html = self.client.get("/diario/exportar").get_data(as_text=True)
        self.assertIn("window.print()", html)
        self.assertLess(html.index("primeira"), html.index("segunda"))

    def test_nav_and_robots(self):
        html = self.client.get("/").get_data(as_text=True)
        self.assertIn('href="/diario"', html)
        self.assertIn("Disallow: /diario", self.client.get("/robots.txt").get_data(as_text=True))
