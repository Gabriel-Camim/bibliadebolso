"""Entrada pública, retomada de planos e privacidade do progresso, passando pelo Flask."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from markupsafe import escape
from app import create_app
from core import get_db
from reading_plans import PLANS


class ReadingPlans(TestCase):
    def setUp(self):
        directory = self.enterContext(TemporaryDirectory())
        self.app = create_app({"DATABASE": Path(directory) / "planos.sqlite3",
                               "TESTING": True, "SECRET_KEY": "apenas-teste"})
        with self.app.app_context(), get_db() as db:
            db.executemany("""
                INSERT INTO users(google_sub, email, name, phone_e164)
                VALUES(?, ?, ?, '+5511987654321')
            """, [("A", "a@teste.invalid", "A"), ("B", "b@teste.invalid", "B")])
        self.visitor = self.session_for(None)
        self.first = self.session_for(1)
        self.second = self.session_for(2)
        self.plan = "/trilhas/a-mesa-com-jesus"
        self.mark = self.plan + "/dia/1/progresso"

    def session_for(self, user_id):
        client = self.app.test_client()
        with client.session_transaction() as session:
            session["_csrf"] = "csrf-teste"
            if user_id:
                session["user_id"] = user_id
        return client

    def set_day(self, client, day=1, state="read"):
        return client.post(f"{self.plan}/dia/{day}/progresso",
                           data={"csrf_token": "csrf-teste", "state": state})

    def test_public_catalog_and_all_passages_use_the_actual_corpus(self):
        catalog = self.visitor.get("/trilhas").get_data(as_text=True)
        for plan in PLANS.values():
            self.assertIn(plan.title, catalog)
            for day, reading in enumerate(plan.readings, 1):
                with self.subTest(plan=plan.slug, day=day):
                    page = self.visitor.get(f"/trilhas/{plan.slug}/dia/{day}")
                    self.assertEqual(page.status_code, 200)
                    html = page.get_data(as_text=True)
                    self.assertIn(f'<sup>{reading.first}</sup>', html)
                    self.assertIn(f'<sup>{reading.last}</sup>', html)
                    self.assertIn(str(escape(reading.question)), html)
                    self.assertIn(f"/biblia/{reading.book}/{reading.chapter}?versiculo={reading.first}", html)
                    self.assertIn("/estudar/", html)
                    self.assertIn("Entrar para salvar meu progresso", html)
        self.assertEqual(self.visitor.get("/trilhas/desconhecido").status_code, 404)
        self.assertEqual(self.first.get(self.plan + "/dia/0").status_code, 404)
        self.assertEqual(self.first.get(self.plan + "/dia/4").status_code, 404)

    def test_saved_state_is_explicit_idempotent_private_and_reversible(self):
        self.assertEqual(self.set_day(self.visitor).status_code, 302)
        self.assertEqual(self.first.post(self.mark, data={"state": "read"}).status_code, 400)
        self.assertEqual(self.set_day(self.first, state="inválido").status_code, 400)
        self.assertEqual(self.set_day(self.first, day=4).status_code, 404)
        for _ in range(2):
            self.assertEqual(self.set_day(self.first).status_code, 303)
        # A mesma conta em outro navegador retoma o primeiro dia em aberto.
        same_profile = self.session_for(1)
        self.assertIn(', dia 2 · bibliadebolso.com', same_profile.get(self.plan).get_data(as_text=True))
        self.assertIn("1 de 3 lidos", same_profile.get("/trilhas").get_data(as_text=True))
        for other in (self.second, self.visitor):
            html = other.get(self.plan).get_data(as_text=True)
            self.assertIn(', dia 1 · bibliadebolso.com', html)
            self.assertNotIn("Desmarcar leitura", html)
            self.assertNotIn("1 de 3 lidos", other.get("/trilhas").get_data(as_text=True))
        self.set_day(self.first, day=2)
        self.set_day(self.first, day=3)
        self.assertIn("Trilha concluída", self.first.get("/trilhas").get_data(as_text=True))
        self.set_day(self.first, day=2, state="unread")
        self.assertIn(', dia 2 · bibliadebolso.com', same_profile.get(self.plan).get_data(as_text=True))
        self.assertIn("2 de 3 lidos", self.first.get("/trilhas").get_data(as_text=True))

    def test_suspended_reader_can_remove_marks_and_account_deletion_cascades(self):
        self.set_day(self.first)
        self.set_day(self.second)
        with self.app.app_context(), get_db() as db:
            db.execute("UPDATE users SET disabled=1 WHERE id=2")
        self.assertEqual(self.set_day(self.second, day=2).status_code, 403)
        self.assertEqual(self.set_day(self.second, state="unread").status_code, 303)
        self.first.post("/conta/excluir", data={"csrf_token": "csrf-teste", "confirmation": "EXCLUIR"})
        with self.app.app_context():
            self.assertEqual(get_db().execute("SELECT count(*) FROM reading_plan_days").fetchone()[0], 0)


class TrailsExtras(ReadingPlans):
    def test_every_trail_day_resolves_to_real_text(self):
        for plan in PLANS.values():
            self.assertTrue(plan.need and plan.description and plan.category)
            for day, reading in enumerate(plan.readings, 1):
                with self.subTest(trail=plan.slug, day=day):
                    self.assertTrue(reading.context and reading.question and reading.practice)
                    html = self.visitor.get(f"/trilhas/{plan.slug}/dia/{day}").get_data(as_text=True)
                    self.assertIn("<sup>", html)

    def test_old_plan_addresses_redirect_and_keep_post(self):
        reply = self.visitor.get("/planos/a-mesa-com-jesus/dia/2")
        self.assertEqual((reply.status_code, reply.headers["Location"]), (308, "/trilhas/a-mesa-com-jesus/dia/2"))
        self.assertEqual(self.visitor.get("/planos").headers["Location"], "/trilhas")

    def test_finishing_a_trail_awards_once(self):
        for day in range(1, len(PLANS["a-mesa-com-jesus"].readings) + 1):
            self.set_day(self.first, day=day)
        self.set_day(self.first, day=1, state="unread")
        self.set_day(self.first, day=1)
        import journey
        with self.app.app_context():
            from core import get_db
            rows = get_db().execute("SELECT count(*) FROM journey_events WHERE kind='trail_done'").fetchone()[0]
        self.assertEqual(rows, 1)

    def test_theme_filter(self):
        page = self.visitor.get("/trilhas?tema=dor").get_data(as_text=True)
        self.assertIn("Quando a dor chega", page)
        self.assertNotIn("Aprender a orar", page)
