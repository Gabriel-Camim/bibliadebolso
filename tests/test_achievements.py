"""Conquistas, níveis, mascotes, foguinho com descanso, caderno das trilhas e marcos na comunidade."""
import pathlib
import tempfile
from datetime import date, timedelta
from unittest import TestCase
from unittest.mock import patch

import achievements
import journey
from app import create_app
from community import _flag
from core import get_db
from reading_plans import PLANS


class AchievementsTest(TestCase):
    def setUp(self):
        self.dir = pathlib.Path(tempfile.mkdtemp())
        self.app = create_app({"TESTING": True, "SECRET_KEY": "x" * 40, "DATABASE": self.dir / "t.sqlite3",
                               "APP_DATA_DIR": str(self.dir), "OWNER_GOOGLE_SUB": "dono"})
        with self.app.app_context():
            db = get_db()
            with db:
                for i, sub in enumerate(("ana", "beto", "clara"), start=1):
                    db.execute("INSERT INTO users(google_sub,email,name,phone_e164) VALUES(?,?,?,?)",
                               (sub, f"{sub}@example.invalid", sub.title(), f"+55119876543{i}0"))
                    db.execute("INSERT INTO user_profiles(user_id,handle,display_name) VALUES(?,?,?)", (i, sub, sub.title()))
                db.execute("INSERT INTO social_prefs(user_id,birthdate) VALUES(1,'1990-01-01'),(2,'1990-01-01')")
                db.execute("INSERT INTO community_settings(key,value) VALUES('enabled','1')")
        _flag[0] = 0.0
        self.c = {name: self.client(i) for i, name in enumerate(("ana", "beto", "clara"), start=1)}
        self.day = date(2026, 3, 10)
        self.enterContext(patch("journey.today", side_effect=lambda: self.day))

    def client(self, uid):
        c = self.app.test_client()
        with c.session_transaction() as s:
            s["_csrf"] = "tok"
            s["user_id"] = uid
        return c

    def post(self, who, url, **data):
        return self.c[who].post(url, data={"csrf_token": "tok", **data})

    def read(self, who):
        return self.c[who].post("/hoje/li", headers={"X-CSRF-Token": "tok"})

    def rows(self, sql, *args):
        with self.app.app_context():
            return [tuple(r) for r in get_db().execute(sql, args)]

    def test_rest_days_bridge_one_missed_day_after_a_week(self):
        week = [date(2026, 3, 1) + timedelta(i) for i in range(7)]
        detail = journey.streak_detail(week + [date(2026, 3, 9)], until=date(2026, 3, 9))
        self.assertEqual((detail["current"], detail["best"]), (8, 8))
        self.assertIn(date(2026, 3, 8), detail["rest_days"])
        # sem a semana inteira não há descanso guardado: a sequência recomeça
        self.assertEqual(journey.streak_detail(week[:5] + [date(2026, 3, 7)], until=date(2026, 3, 7))["current"], 1)
        # dois dias perdidos com um só descanso também recomeçam
        self.assertEqual(journey.streak_detail(week + [date(2026, 3, 10)], until=date(2026, 3, 10))["current"], 1)

    def test_unlock_is_stored_once_with_its_day_and_announced(self):
        self.read("ana")
        self.assertEqual(self.rows("SELECT slug, unlocked_at, source FROM user_achievements WHERE user_id=1"),
                         [("primeiro-passo", "2026-03-10", "ao_vivo")])
        page = self.c["ana"].get("/jornada/conquistas").get_data(as_text=True)
        self.assertIn("Conquista desbloqueada: Primeiro passo", page)
        self.read("ana")
        self.assertEqual(len(self.rows("SELECT 1 FROM user_achievements WHERE user_id=1")), 1)

    def test_existing_history_is_backfilled_with_real_dates_and_no_toast(self):
        with self.app.app_context():
            db = get_db()
            with db:
                for i in range(3):
                    db.execute("INSERT INTO journey_events(user_id,day,kind,ref,xp) VALUES(1,?,'verse_read',?,10)",
                               ((date(2026, 2, 1) + timedelta(i)).isoformat(), str(i)))
        html = self.c["ana"].get("/jornada").get_data(as_text=True)
        got = dict((s, d) for s, d, _ in self.rows("SELECT slug, unlocked_at, source FROM user_achievements WHERE user_id=1"))
        self.assertEqual(got, {"primeiro-passo": "2026-02-01", "tres-dias": "2026-02-03"})
        self.assertEqual({s for (s,) in self.rows("SELECT DISTINCT source FROM user_achievements")}, {"retroativo"})
        self.assertNotIn("Conquista desbloqueada", html)

    def test_level_comes_from_achievement_points_and_unlocks_mascot_choice(self):
        self.assertEqual(achievements.level_for_points(0)["mascot"], "cordeiro")
        self.assertEqual(achievements.level_for_points(80)["title"], "Peregrino")
        self.read("ana")
        # o leão é do nível 10: escolher antes de liberar é recusado
        self.assertEqual(self.post("ana", "/jornada/vitrine", titulo="1", mascote="leao", visibilidade="amigos").status_code, 403)
        self.assertEqual(self.post("ana", "/jornada/vitrine", titulo="1", mascote="cordeiro", visibilidade="eu").status_code, 303)
        self.assertEqual(self.rows("SELECT mascot, visibility FROM journey_prefs WHERE user_id=1"), [("cordeiro", "eu")])

    def test_trail_notebook_is_private_and_exported(self):
        plan = next(iter(PLANS.values()))
        self.post("ana", f"/trilhas/{plan.slug}/dia/1/caderno", body="Minha resposta")
        self.assertIn("Minha resposta", self.c["ana"].get(f"/trilhas/{plan.slug}/dia/1").get_data(as_text=True))
        self.assertNotIn("Minha resposta", self.c["beto"].get(f"/trilhas/{plan.slug}/dia/1").get_data(as_text=True))
        self.assertIn("caderno-aberto", {s for (s,) in self.rows("SELECT slug FROM user_achievements WHERE user_id=1")})
        exported = self.c["ana"].get("/conta/dados/exportar").get_data(as_text=True)
        self.assertIn("Minha resposta", exported)
        self.assertIn("caderno-aberto", exported)

    def test_finishing_a_trail_leads_to_the_arrival_page(self):
        plan = min(PLANS.values(), key=lambda p: len(p.readings))
        for day in range(1, len(plan.readings) + 1):
            response = self.post("ana", f"/trilhas/{plan.slug}/dia/{day}/progresso", state="read")
        self.assertTrue(response.headers["Location"].endswith(f"/trilhas/{plan.slug}/concluida"))
        page = self.c["ana"].get(f"/trilhas/{plan.slug}/concluida").get_data(as_text=True)
        self.assertIn("Releia seu caminho", page)
        self.assertIn("Próxima trilha sugerida", page)
        self.assertEqual(self.c["beto"].get(f"/trilhas/{plan.slug}/concluida").status_code, 302)

    def test_sharing_a_milestone_is_opt_in_limited_and_respects_audience(self):
        plan = min(PLANS.values(), key=lambda p: len(p.readings))
        for day in range(1, len(plan.readings) + 1):
            self.post("ana", f"/trilhas/{plan.slug}/dia/{day}/progresso", state="read")
        self.assertEqual(self.rows("SELECT count(*) FROM posts WHERE kind='marco'"), [(0,)])   # nada sai sozinho
        self.assertEqual(self.post("ana", "/jornada/compartilhar", ref="c:primeiro-passo").status_code, 400)  # comum não vira post
        self.assertEqual(self.post("ana", "/jornada/compartilhar", ref="t:aprender-a-orar").status_code, 400)  # trilha não concluída
        self.post("ana", "/jornada/compartilhar", ref=f"t:{plan.slug}", body="Que caminho!")
        self.assertEqual(self.rows("SELECT audience, body FROM posts WHERE kind='marco'"), [("amigos", "Que caminho!")])
        self.post("ana", "/jornada/compartilhar", ref="c:trilheiro")                       # um por dia
        self.assertEqual(self.rows("SELECT count(*) FROM posts WHERE kind='marco'"), [(1,)])
        self.assertNotIn("Concluiu a trilha", self.c["beto"].get("/comunidade/u/ana").get_data(as_text=True))
        self.post("ana", "/comunidade/u/beto/amizade", acao="pedir")
        self.post("beto", "/comunidade/u/ana/amizade", acao="aceitar")
        self.assertIn(f"Concluiu a trilha {plan.title}", self.c["beto"].get("/comunidade").get_data(as_text=True))

    def test_sharing_requires_birthdate(self):
        plan = min(PLANS.values(), key=lambda p: len(p.readings))
        for day in range(1, len(plan.readings) + 1):
            self.post("clara", f"/trilhas/{plan.slug}/dia/{day}/progresso", state="read")
        response = self.post("clara", "/jornada/compartilhar", ref=f"t:{plan.slug}")
        self.assertIn("/comunidade/idade", response.headers["Location"])
        self.assertEqual(self.rows("SELECT count(*) FROM posts WHERE kind='marco'"), [(0,)])

    def test_profile_shows_journey_only_to_allowed_viewers(self):
        self.read("ana")
        self.c["ana"].get("/jornada")
        self.assertNotIn("pf-journey", self.c["beto"].get("/comunidade/u/ana").get_data(as_text=True))  # padrão: amigos
        self.post("ana", "/jornada/vitrine", titulo="1", mascote="cordeiro", visibilidade="todos")
        with self.app.app_context():
            get_db().execute("UPDATE user_profiles SET visibility='members' WHERE user_id=1")
            get_db().commit()
        self.assertIn("pf-journey", self.c["beto"].get("/comunidade/u/ana").get_data(as_text=True))
        self.assertIn("Ouvinte", self.c["beto"].get("/comunidade/u/ana?aba=conquistas").get_data(as_text=True))

    def test_account_deletion_clears_new_tables(self):
        self.read("ana")
        self.post("ana", f"/trilhas/{next(iter(PLANS))}/dia/1/caderno", body="x")
        with self.app.app_context():
            db = get_db()
            with db:
                db.execute("DELETE FROM users WHERE id=1")
        for table in ("user_achievements", "journey_prefs", "trail_notes"):
            self.assertEqual(self.rows(f"SELECT count(*) FROM {table} WHERE user_id=1"), [(0,)])
