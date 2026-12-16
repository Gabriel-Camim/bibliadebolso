"""Jornada: sequência, pontos, quiz, humores, memorização e conquistas."""
from datetime import date, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import journey
from app import create_app
from core import get_db
from journey_content import MOODS


class JourneyTest(TestCase):
    def setUp(self):
        directory = self.enterContext(TemporaryDirectory())
        self.app = create_app(dict(TESTING=True, SECRET_KEY="somente-no-teste",
                                   DATABASE=Path(directory) / "test.sqlite3"))
        with self.app.app_context():
            db = get_db()
            with db:
                db.execute("INSERT INTO users(google_sub,email,name,phone_e164) VALUES('a','a@example.invalid','Ana','+5511987654321')")
        self.user = self.client_for(1)
        self.visitor = self.client_for(None)
        self.day = date(2026, 3, 10)
        self.enterContext(patch("journey.today", side_effect=lambda: self.day))

    def client_for(self, user_id):
        client = self.app.test_client()
        with client.session_transaction() as session:
            if user_id is not None:
                session["user_id"] = user_id
            session["_csrf"] = f"csrf-{user_id}"
        return client

    def post_json(self, client, path, payload):
        with client.session_transaction() as session:
            token = session["_csrf"]
        return client.post(path, json=payload, headers={"X-CSRF-Token": token})

    def post_form(self, client, path, **fields):
        with client.session_transaction() as session:
            fields["csrf_token"] = session["_csrf"]
        return client.post(path, data=fields)

    def events(self):
        with self.app.app_context():
            return [tuple(r) for r in get_db().execute("SELECT day,kind,ref,xp FROM journey_events ORDER BY day,kind,ref")]

    def test_visitor_on_today_is_offered_signup_and_login_that_come_back(self):
        html = self.visitor.get("/hoje").get_data(as_text=True)
        self.assertIn("Criar conta para contar minha sequência", html)
        self.assertNotIn("Entrar para contar minha sequência", html)     # o botão dizia "Entrar" e abria o cadastro
        self.assertIn('href="/cadastro?next=/hoje"', html)
        self.assertIn('href="/entrar?next=/hoje"', html)

    def test_public_pages_open_for_visitors(self):
        for path in ("/hoje", "/praticar", "/humor", "/quiz", "/memorizar"):
            self.assertEqual(self.visitor.get(path).status_code, 200, path)
        self.assertEqual(self.visitor.get("/jornada").status_code, 302)
        self.assertEqual(self.visitor.get("/afiliados").status_code, 302)

    def test_games_page_has_enough_verses_and_scores_once_per_mode_per_day(self):
        page = self.visitor.get("/memorizar/jogo")
        self.assertEqual(page.status_code, 200)
        import json, re
        data = json.loads(re.search(r'id="game-data">(.*?)</script>', page.get_data(as_text=True), re.S).group(1))
        self.assertGreaterEqual(len(data["pool"]), 12)
        self.assertTrue(all(30 <= len(v["text"]) <= 240 for v in data["pool"]))
        self.assertEqual(self.post_json(self.visitor, "/memorizar/jogo/fim", {"mode": "monte", "score": 5}).status_code, 302)
        for bad in ({"mode": "x", "score": 3}, {"mode": "monte", "score": -1}, {"mode": "monte", "score": 999}, {"mode": "monte"}):
            self.assertEqual(self.post_json(self.user, "/memorizar/jogo/fim", bad).status_code, 400, bad)
        low = self.post_json(self.user, "/memorizar/jogo/fim", {"mode": "relampago", "score": 2}).get_json()
        self.assertEqual(low["xp"], 0)
        first = self.post_json(self.user, "/memorizar/jogo/fim", {"mode": "relampago", "score": 9}).get_json()
        again = self.post_json(self.user, "/memorizar/jogo/fim", {"mode": "relampago", "score": 12}).get_json()
        self.assertEqual((first["xp"], again["xp"]), (5, 0))
        self.assertIn(("2026-03-10", "memo_game", "relampago", 5), self.events())

    def test_every_mood_resolves_all_its_verses(self):
        for mood in MOODS:
            response = self.visitor.get(f"/humor/{mood[0]}")
            self.assertEqual(response.status_code, 200, mood[0])
            self.assertEqual(response.get_data(as_text=True).count('class="card verse-card"'), len(mood[6]), mood[0])
        self.assertEqual(self.visitor.get("/humor/inexistente").status_code, 404)

    def test_daily_content_is_deterministic_and_changes_daily(self):
        self.assertEqual(journey.daily_verse(self.day)["id"], journey.daily_verse(self.day)["id"])
        week = {journey.daily_verse(self.day + timedelta(d))["id"] for d in range(7)}
        self.assertEqual(len(week), 7)
        quiz = journey.daily_quiz(self.day)
        self.assertEqual(len(quiz), 5)
        for question in quiz:
            self.assertIn(question["answer"], question["options"])
            self.assertEqual(len(set(question["options"])), 4)

    def test_quiz_grades_on_server_and_scores_once(self):
        # A página nunca expõe a resposta certa.
        page = self.user.get("/quiz").get_data(as_text=True)
        self.assertNotIn('"answer"', page)
        answers = [q["answer"] for q in journey.daily_quiz(self.day)]
        first = self.post_json(self.user, "/quiz/responder", {"answers": answers}).get_json()
        self.assertEqual((first["score"], first["xp"], first["counted"]), (5, 35, True))
        again = self.post_json(self.user, "/quiz/responder", {"answers": answers}).get_json()
        self.assertFalse(again["counted"])
        self.assertEqual([e for e in self.events() if e[1] == "quiz"], [("2026-03-10", "quiz", "", 35)])
        self.assertEqual(self.post_json(self.user, "/quiz/responder", {"answers": ["x"]}).status_code, 400)
        # Visitante recebe a correção, mas nada é gravado.
        before = len(self.events())
        wrong = self.post_json(self.visitor, "/quiz/responder", {"answers": ["x"] * 5}).get_json()
        self.assertEqual(wrong["score"], 0)
        self.assertEqual(len(self.events()), before)

    def test_streak_counts_consecutive_days_and_resets_after_gap(self):
        for offset in (0, 1, 2):
            self.day = date(2026, 3, 10) + timedelta(offset)
            self.assertEqual(self.post_json(self.user, "/hoje/li", {}).status_code, 200)
        with self.app.test_request_context():
            pass
        self.assertEqual(self._summary()["streak"], 3)
        self.day = date(2026, 3, 14)  # pulou um dia, mas a semana ainda tem o dia de graça: a sequência segue
        self.assertEqual(self._summary()["streak"], 3)
        self.day = date(2026, 3, 15)  # pulou dois dias seguidos: a sequência recomeça
        self.assertEqual(self._summary()["streak"], 0)
        self.assertEqual(self._summary()["best"], 3)

    def test_streak_grace_day_is_one_per_week(self):
        def streak(days, today_):
            self.day = today_
            return journey._streaks([d.isoformat() for d in days])
        mon = date(2026, 3, 9)                          # segunda-feira
        # Segunda, quarta (pulou terça) e sexta (pulou quinta): o segundo pulo na mesma semana quebra.
        self.assertEqual(streak([mon, mon + timedelta(2)], mon + timedelta(2)), (2, 2))
        self.assertEqual(streak([mon, mon + timedelta(2), mon + timedelta(4)], mon + timedelta(4)), (1, 2))
        # Semanas diferentes têm um dia de graça cada: sexta -> domingo(pulou sábado) é da mesma semana; segunda -> quarta, de outra.
        days = [mon, mon + timedelta(2), mon + timedelta(7), mon + timedelta(9)]
        self.assertEqual(streak(days, mon + timedelta(9)), (2, 2))

    def _summary(self):
        with self.app.test_request_context():
            from flask import g
            g.user = {"id": 1, "disabled": 0}
            return journey.summary()

    def test_marking_read_twice_gives_points_once(self):
        first = self.post_json(self.user, "/hoje/li", {}).get_json()
        second = self.post_json(self.user, "/hoje/li", {}).get_json()
        self.assertEqual((first["gained"], second["gained"]), (10, 0))
        self.assertEqual(self.post_json(self.visitor, "/hoje/li", {}).status_code, 302)

    def test_three_quests_grant_one_bonus(self):
        verse = journey.daily_verse(self.day)
        self.post_json(self.user, "/hoje/li", {})
        self.post_json(self.user, "/quiz/responder", {"answers": [q["answer"] for q in journey.daily_quiz(self.day)]})
        self.post_form(self.user, "/memorizar/adicionar", verse_id=verse["id"])
        self.assertEqual([e for e in self.events() if e[1] == "quests"], [("2026-03-10", "quests", "", 15)])
        self.post_form(self.user, "/memorizar/adicionar", verse_id=verse["id"])
        self.assertEqual(len([e for e in self.events() if e[1] == "quests"]), 1)

    def test_memorization_schedules_reviews(self):
        verse = journey.daily_verse(self.day)
        self.post_form(self.user, "/memorizar/adicionar", verse_id=verse["id"])
        self.assertIn(f'"id": {verse["id"]}', self.user.get("/memorizar").get_data(as_text=True))
        result = self.post_json(self.user, "/memorizar/avaliar", {"verse_id": verse["id"], "grade": "good"}).get_json()
        self.assertEqual((result["box"], result["next"]), (1, "2026-03-12"))
        self.assertNotIn(f'"id": {verse["id"]}', self.user.get("/memorizar").get_data(as_text=True))
        self.day = date(2026, 3, 12)
        self.assertIn(f'"id": {verse["id"]}', self.user.get("/memorizar").get_data(as_text=True))
        failed = self.post_json(self.user, "/memorizar/avaliar", {"verse_id": verse["id"], "grade": "again"}).get_json()
        self.assertEqual((failed["box"], failed["next"]), (0, "2026-03-13"))
        self.assertEqual(self.post_json(self.user, "/memorizar/avaliar", {"verse_id": verse["id"], "grade": "x"}).status_code, 400)
        self.assertEqual(self.post_json(self.user, "/memorizar/avaliar", {"verse_id": 999999, "grade": "good"}).status_code, 404)
        self.post_form(self.user, "/memorizar/remover", verse_id=verse["id"])
        self.assertEqual(self.post_form(self.user, "/memorizar/adicionar", verse_id=0).status_code, 404)

    def test_plan_day_awards_points_and_badges_unlock(self):
        from reading_plans import PLANS
        slug = next(iter(PLANS))
        self.post_form(self.user, f"/trilhas/{slug}/dia/1/progresso", state="read")
        self.assertTrue(any(e[1] == "plan_day" for e in self.events()))
        page = self.user.get("/jornada").get_data(as_text=True)
        self.assertIn("Primeiro passo", page)
        self.assertIn("Conquistas", page)

    def test_header_shows_streak_only_for_members(self):
        self.assertNotIn("streak-chip", self.visitor.get("/").get_data(as_text=True))
        self.post_json(self.user, "/hoje/li", {})
        self.assertIn("streak-chip is-lit", self.user.get("/").get_data(as_text=True))
