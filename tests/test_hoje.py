"""Aba Hoje: painel pessoal do dia, só com dados reais."""
from datetime import date, timedelta
from pathlib import Path
import time
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import journey
import reading_plans
from app import create_app
from core import get_db


class HojeTest(TestCase):
    def setUp(self):
        directory = self.enterContext(TemporaryDirectory())
        self.app = create_app(dict(TESTING=True, SECRET_KEY="somente-no-teste",
                                   DATABASE=Path(directory) / "hoje.sqlite3"))
        with self.app.app_context():
            db = get_db()
            with db:
                db.execute("INSERT INTO users(google_sub,email,name,phone_e164) VALUES('a','a@example.invalid','Ana Souza','+5511987654321')")
                db.execute("INSERT INTO users(google_sub,email,name,phone_e164) VALUES('b','b@example.invalid','Bruno Lima','+5511987654322')")
        self.day = date(2026, 3, 10)        # terça-feira
        self.enterContext(patch("journey.today", side_effect=lambda: self.day))
        self.ana = self.client_for(1)
        self.visitor = self.client_for(None)

    def client_for(self, user_id):
        client = self.app.test_client()
        with client.session_transaction() as session:
            if user_id is not None:
                session["user_id"] = user_id
            session["_csrf"] = f"csrf-{user_id}"
        return client

    def sql(self, statement, params=()):
        with self.app.app_context():
            db = get_db()
            with db:
                db.execute(statement, params)

    def event(self, day, kind, ref="", xp=10, user_id=1):
        self.sql("INSERT INTO journey_events(user_id,day,kind,ref,xp) VALUES(?,?,?,?,?)",
                 (user_id, (self.day - timedelta(days=day)).isoformat(), kind, ref, xp))

    def page(self, client=None):
        return (client or self.ana).get("/hoje").get_data(as_text=True)

    def test_zero_state_does_not_brag_about_zero(self):
        html = self.page()
        main = html.split('<main id="conteudo"', 1)[1]                  # o chip do cabeçalho é de outra frente
        self.assertNotIn("0 dias", main)
        self.assertNotIn("0 pts", main)
        self.assertIn("Sua jornada", html)
        self.assertIn("Cada missão feita marca o dia aqui.", html)
        self.assertEqual(html.count('class="is-none'), 7)
        self.assertIn('class="card daily"', html)                      # o versículo continua protagonista
        self.assertIn('id="daily-text"', html)
        self.assertIn("data-mark-read", html)

    def test_week_strip_follows_real_events(self):
        for kind in ("verse_read", "quiz", "memo_add", "quests"):
            self.event(1, kind)                                         # ontem: três missões
        self.event(2, "verse_read")                                     # anteontem: uma missão
        self.event(3, "mood", "paz", 5)                                 # atividade fora das missões
        html = self.page()
        self.assertIn("3 dias seguidos", html)
        self.assertIn('class="is-full"', html)
        self.assertIn('class="is-part" style="--p:33"', html)
        self.assertIn('class="is-active"', html)
        self.assertIn('class="is-none is-today"', html)
        self.assertIn("segunda, 09/03: 3 de 3 missões", html)
        self.assertIn("55 pts", html)

    def test_broken_streak_invites_to_restart_with_best(self):
        for back in (10, 11):
            self.event(back, "verse_read")
        html = self.page()
        self.assertIn("Sua melhor sequência foi de 2 dias", html)
        self.assertIn("Sua jornada · 20 pts", html)

    def test_week_strip_helper_marks_rest_days(self):
        days = {(self.day - timedelta(days=n)).isoformat() for n in range(2, 10)}   # 8 dias seguidos, folga ontem
        strip = journey.week_strip([(d, "verse_read") for d in days], days, self.day)
        self.assertEqual([d["state"] for d in strip][-2:], ["rest", "none"])
        self.assertEqual(strip[-1]["label"], "ter")

    def test_trail_in_progress_replaces_generic_card(self):
        self.assertIn("Trilhas de estudo", self.page())
        plan = next(iter(reading_plans.PLANS.values()))
        self.sql("INSERT INTO reading_plan_days(user_id,plan_slug,reading_key) VALUES(1,?,?)", (plan.slug, plan.readings[0].key))
        self.event(1, "plan_day", f"{plan.slug}:{plan.readings[0].key}", 15)
        html = self.page()
        self.assertNotIn("Trilhas de estudo", html)
        self.assertIn(plan.title, html)
        self.assertIn(f"/trilhas/{plan.slug}/dia/2", html)
        self.assertIn(f"1 de {len(plan.readings)} dias lidos", html)
        self.assertIn("Continuar a trilha", html)
        # depois de ler um dia hoje, o próximo fica para amanhã
        self.sql("INSERT INTO reading_plan_days(user_id,plan_slug,reading_key) VALUES(1,?,?)", (plan.slug, plan.readings[1].key))
        self.event(0, "plan_day", f"{plan.slug}:{plan.readings[1].key}", 15)
        html = self.page()
        self.assertIn("Você já caminhou hoje", html)
        self.assertIn(f"/trilhas/{plan.slug}/dia/3", html)

    def test_since_yesterday_uses_real_verse_notebook_and_group_requests(self):
        yesterday = journey.daily_verse(self.day - timedelta(days=1))
        html = self.page()
        self.assertIn(yesterday["reference"], html)
        self.assertNotIn("você leu", html)                            # sem cobrança: só o fato, quando houve
        self.assertNotIn("No seu caderno", html)
        now = int(time.time())
        self.sql("INSERT INTO notebook_pages(user_id,title,created,updated) VALUES(1,'Salmos de lamento',?,?)", (now, now))
        self.sql("INSERT INTO notebook_pages(user_id,title,created,updated) VALUES(2,'Caderno do Bruno',?,?)", (now, now))
        self.sql("INSERT INTO prayer_groups(id,code,name,owner_id,created_at) VALUES(1,'abc','Célula da quinta',2,?)", (now,))
        for uid in (1, 2):
            self.sql("INSERT INTO prayer_members(group_id,user_id,joined_at) VALUES(1,?,?)", (uid, now))
        self.sql("INSERT INTO prayer_requests(id,group_id,user_id,body,created_at) VALUES(1,1,2,'Pela cirurgia da minha mãe',?)", (now,))
        self.sql("INSERT INTO prayer_requests(id,group_id,user_id,body,created_at) VALUES(2,1,1,'Meu próprio pedido',?)", (now,))
        self.sql("INSERT INTO prayer_requests(id,group_id,user_id,body,created_at) VALUES(3,1,2,'Pedido já respondido',?)", (now,))
        self.sql("UPDATE prayer_requests SET answered_at=? WHERE id=3", (now,))
        self.event(1, "verse_read")
        html = self.page()
        self.assertIn("você leu", html)
        self.assertIn("Salmos de lamento", html)
        self.assertNotIn("Caderno do Bruno", html)
        self.assertIn("Bruno pediu oração · Célula da quinta", html)
        self.assertIn("Pela cirurgia da minha mãe", html)
        self.assertNotIn("Meu próprio pedido", html)
        self.assertNotIn("Pedido já respondido", html)
        # depois de orar, o pedido sai do painel
        self.sql("INSERT INTO prayer_prayed(request_id,user_id,at) VALUES(1,1,?)", (now,))
        self.assertNotIn("Pela cirurgia da minha mãe", self.page())

    def test_visitor_keeps_signup_invite_and_sees_no_personal_panel(self):
        html = self.page(self.visitor)
        self.assertIn("Crie uma conta para guardar a sequência", html)
        self.assertNotIn("Seus últimos 7 dias", html)
        self.assertNotIn("Sua jornada", html)
        self.assertIn("Versículo de ontem", html)
        self.assertIn("Trilhas de estudo", html)
        self.assertIn('href="/loja"', html)
        self.assertNotIn("Ambiente de oração</h2>", html)              # o card genérico virou um link na oração
        self.assertIn("ambiente de oração", html)
