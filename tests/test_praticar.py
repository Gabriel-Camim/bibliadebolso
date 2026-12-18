"""Aba Praticar: o treino do dia e o progresso vêm só de dados reais."""
import json
import re
from datetime import date, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import journey
import praticar
from app import create_app
from core import get_db


class PraticarTest(TestCase):
    def setUp(self):
        directory = self.enterContext(TemporaryDirectory())
        self.app = create_app(dict(TESTING=True, SECRET_KEY="somente-no-teste",
                                   DATABASE=Path(directory) / "test.sqlite3"))
        with self.app.app_context():
            db = get_db()
            with db:
                db.execute("INSERT INTO users(google_sub,email,name,phone_e164) "
                           "VALUES('a','a@example.invalid','Ana','+5511987654321')")
        self.day = date(2026, 3, 10)   # uma terça-feira
        self.enterContext(patch("journey.today", side_effect=lambda: self.day))
        self.user = self.client_for(1)
        self.visitor = self.client_for(None)
        self.john = journey.verse_by_reference("JHN", 3, 16)
        self.psalm = journey.verse_by_reference("PSA", 23, 1)

    def client_for(self, user_id):
        client = self.app.test_client()
        with client.session_transaction() as session:
            if user_id is not None:
                session["user_id"] = user_id
            session["_csrf"] = f"csrf-{user_id}"
        return client

    def write(self, sql, params=()):
        with self.app.app_context():
            db = get_db()
            with db:
                db.execute(sql, params)

    def event(self, day, kind, ref="", xp=0, detail=""):
        self.write("INSERT INTO journey_events(user_id,day,kind,ref,xp,detail) VALUES(1,?,?,?,?,?)",
                   (day.isoformat(), kind, ref, xp, detail))

    def card(self, verse_id, box=0, due=None):
        due = due or self.day
        self.write("INSERT INTO memo_cards(user_id,verse_id,box,due_day,added_day) VALUES(1,?,?,?,?)",
                   (verse_id, box, due.isoformat(), self.day.isoformat()))

    def page(self, client=None):
        response = (client or self.user).get("/praticar")
        self.assertEqual(response.status_code, 200)
        return response.get_data(as_text=True)

    def test_visitor_can_play_todays_quiz_inline_and_is_invited_to_keep_results(self):
        html = self.page(self.visitor)
        self.assertIn('data-focus="visitante"', html)
        self.assertIn('id="quiz-root"', html)
        self.assertIn('data-url="/quiz/responder"', html)
        questions = json.loads(re.search(r'id="quiz-data">(.*?)</script>', html, re.S).group(1))
        self.assertEqual(len(questions), 5)
        self.assertTrue(all("answer" not in q for q in questions))   # as respostas ficam no servidor
        self.assertIn('href="/cadastro?next=/praticar"', html)
        self.assertNotIn("Seu progresso", html)
        for path in ("/memorizar", "/memorizar/jogo", "/quiz", "/trilhas", "/oracao/grupos", "/momento", "/estudo"):
            self.assertIn(f'href="{path}"', html, path)

    def test_new_user_starts_with_the_quiz(self):
        html = self.page()
        self.assertIn('data-focus="quiz"', html)
        self.assertIn('id="quiz-root"', html)
        self.assertIn("Ainda não respondido hoje.", html)
        self.assertIn("Nenhum versículo guardado ainda.", html)
        self.assertIn("Nenhuma partida registrada ainda.", html)
        self.assertIn("<strong>0 de 7 dias</strong>", html)

    def test_after_the_quiz_an_empty_deck_offers_real_starter_verses(self):
        self.event(self.day, "quiz", xp=20, detail="🟩🟩🟥🟩🟩")
        html = self.page()
        self.assertIn('data-focus="comecar"', html)
        self.assertNotIn('id="quiz-root"', html)
        self.assertIn("🟩🟩🟥🟩🟩", html)
        self.assertIn("<strong>4/5</strong> hoje", html)
        self.assertEqual(html.count("data-memo-add"), 3)
        self.assertIn(f'name="verse_id" value="{self.john["id"]}"', html)
        self.assertNotIn("Um Salmo de Davi", html)   # título do salmo fora do cartão

    def test_due_cards_become_an_inline_quick_review_that_saves_through_memorize(self):
        self.event(self.day, "quiz", detail="🟩🟩🟩🟩🟩")
        self.card(self.john["id"], box=0)
        self.card(self.psalm["id"], box=3, due=self.day - timedelta(days=2))
        self.card(self.john["id"] + 1, box=5, due=self.day + timedelta(days=9))
        html = self.page()
        self.assertIn('data-focus="revisar"', html)
        self.assertIn('data-due="2"', html)
        self.assertIn('data-rate-url="/memorizar/avaliar"', html)
        cards = json.loads(re.search(r'id="pr-review-data">(.*?)</script>', html, re.S).group(1))
        self.assertEqual([c["id"] for c in cards], [self.psalm["id"], self.john["id"]])   # o mais atrasado primeiro
        self.assertIn("<strong>3</strong> versículos em memorização", html)
        self.assertRegex(html, r"Novos <strong>1</strong>.*Firmando <strong>1</strong>.*Guardados <strong>1</strong>")
        # A avaliação usa a rota de sempre e tira o cartão da fila.
        response = self.user.post("/memorizar/avaliar", json={"verse_id": self.psalm["id"], "grade": "good"},
                                  headers={"X-CSRF-Token": "csrf-1"})
        self.assertEqual(response.status_code, 200)
        self.assertIn('data-due="1"', self.page())

    def test_everything_done_suggests_the_trail_in_progress_and_lists_real_games(self):
        from reading_plans import PLANS
        plan = PLANS["paz-para-a-mente"]
        self.event(self.day, "quiz", detail="🟩🟥🟥🟩🟩")
        self.event(self.day - timedelta(days=1), "quiz", detail="🟩🟩🟩🟩🟩")
        self.event(self.day, "memo_game", "relampago", 5, "9")
        self.card(self.john["id"], box=2, due=self.day + timedelta(days=1))
        for reading in plan.readings[:2]:
            self.write("INSERT INTO reading_plan_days(user_id,plan_slug,reading_key) VALUES(1,?,?)",
                       ("paz-para-a-mente", reading.key))
        html = self.page()
        self.assertIn('data-focus="feito"', html)
        self.assertIn("A próxima revisão é amanhã.", html)
        self.assertIn(f'href="/trilhas/paz-para-a-mente/dia/3"', html)
        self.assertIn(f"Dia 3 de {len(plan.readings)}", html)
        self.assertIn("Relâmpago", html)
        self.assertIn("9 pontos", html)
        self.assertIn("Jogou hoje", html)
        self.assertNotIn("Jogar uma rodada", html)   # já jogou hoje
        self.assertIn("2 quizzes feitos, 1 com 5/5.", html)
        self.assertIn("ontem", html)

    def test_week_counts_practice_days_only(self):
        self.event(self.day, "quiz", detail="🟩🟩🟩🟩🟩")
        self.event(self.day - timedelta(days=2), "memo_review", "1")
        self.event(self.day - timedelta(days=3), "verse_read", "1")   # ler não é treino
        self.event(self.day - timedelta(days=9), "quiz", detail="🟩🟩🟩🟩🟩")   # fora da semana
        html = self.page()
        self.assertIn("<strong>2 de 7 dias</strong>", html)
        week = praticar.week([(self.day.isoformat(), "quiz"), ((self.day - timedelta(days=3)).isoformat(), "verse_read")],
                             self.day)
        self.assertEqual([d["on"] for d in week["days"]], [False] * 6 + [True])
        self.assertEqual(week["days"][-1]["letter"], "T")

    def test_deck_stages_and_short_days(self):
        stages = praticar.deck_stages([(0, 2), (1, 1), (2, 1), (6, 4)])
        self.assertEqual(stages["total"], 8)
        self.assertEqual([s["count"] for s in stages["stages"]], [2, 2, 0, 4])
        self.assertEqual(praticar.short_day("2026-03-10", self.day), "hoje")
        self.assertEqual(praticar.short_day("2026-03-09", self.day), "ontem")
        self.assertEqual(praticar.short_day("2026-03-01", self.day), "01/03")

    def test_logged_page_reads_the_database_in_one_batch(self):
        self.event(self.day, "quiz", detail="🟩🟩🟩🟩🟩")
        calls = []
        real = praticar.query_many

        def counting(db, statements):
            statements = list(statements)
            calls.append(len(statements))
            return real(db, statements)

        with patch("praticar.query_many", side_effect=counting):
            self.page()
        self.assertEqual(calls, [4])
