"""Lembrete de leitura por e-mail: só para quem ligou, um por pausa, no máximo um por semana, com o ponto em que parou."""
import os
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, mock

from app import create_app
from core import get_db
from events import BRT

NOW = datetime(2027, 1, 10, 10, 0, tzinfo=BRT)
CONSENT = int(datetime(2027, 1, 1, 12, 0, tzinfo=BRT).timestamp())


class ReadingReminderTest(TestCase):
    def setUp(self):
        import community
        community._flag[0] = 0.0
        directory = Path(self.enterContext(TemporaryDirectory()))
        self.app = create_app(dict(TESTING=True, SECRET_KEY="somente-no-teste", DATABASE=directory / "t.sqlite3", APP_DATA_DIR=str(directory),
                                   PUBLIC_BASE_URL="https://exemplo.invalid"))
        with self.app.app_context():
            db = get_db()
            with db:
                db.execute("INSERT INTO users(google_sub,email,name,phone_e164) VALUES('x','x@example.invalid','Maria Silva','+5511987654322')")
                db.execute("INSERT INTO users(google_sub,email,name,phone_e164) VALUES('y','y@example.invalid','Joao','+5511987654323')")
        self.maria, self.joao = self.client(1), self.client(2)
        self.anon = self.app.test_client()
        self.sent = []

    def client(self, user_id):
        c = self.app.test_client()
        with c.session_transaction() as s:
            s["user_id"], s["_csrf"] = user_id, "tok"
        return c

    def send(self, *args):
        self.sent.append(args)
        return True

    def opt_in(self, client=None, user_id=1):
        response = (client or self.maria).post("/conta/lembrete-de-leitura", data={"csrf_token": "tok", "lembrete": "1"})
        self.assertEqual(response.status_code, 303)
        self.sql("UPDATE reading_reminders SET consented_at=? WHERE user_id=?", (CONSENT, user_id))

    def sql(self, statement, args=()):
        with self.app.app_context():
            db = get_db()
            with db:
                return db.execute(statement, args).fetchall()

    def read_on(self, day, user_id=1, kind="verse_read", ref="1"):
        self.sql("INSERT INTO journey_events(user_id,day,kind,ref,xp) VALUES(?,?,?,?,0)", (user_id, day, kind, ref))

    def flush(self, when=NOW, send=None):
        import reading_reminder
        with self.app.test_request_context():
            return reading_reminder.flush(send or self.send, when)

    def test_off_by_default_for_everyone(self):
        page = self.maria.get("/conta/privacidade").get_data(as_text=True)
        self.assertIn('id="lembrete-leitura"', page)
        self.assertIn("Me lembrar por e-mail quando eu passar 3 dias sem ler", page)
        self.assertNotIn('name="lembrete" value="1" checked', page)
        self.read_on("2026-12-01")
        self.read_on("2026-12-01", user_id=2)
        self.assertEqual(self.sql("SELECT count(*) FROM reading_reminders")[0][0], 0)
        self.assertEqual(self.flush(), 0)
        self.assertEqual(self.sent, [])

    def test_opt_in_saves_consent_time_and_can_be_turned_off(self):
        before = int(datetime.now().timestamp())
        self.maria.post("/conta/lembrete-de-leitura", data={"csrf_token": "tok", "lembrete": "1"})
        row = self.sql("SELECT consented_at, token, last_sent FROM reading_reminders WHERE user_id=1")[0]
        self.assertGreaterEqual(row["consented_at"], before)
        self.assertTrue(row["token"])
        self.assertEqual(row["last_sent"], 0)
        page = self.maria.get("/conta/privacidade").get_data(as_text=True)
        self.assertIn('name="lembrete" value="1" checked', page)
        self.assertIn("ligado em", page)
        self.sql("UPDATE reading_reminders SET consented_at=1 WHERE user_id=1")
        self.maria.post("/conta/lembrete-de-leitura", data={"csrf_token": "tok", "lembrete": "1"})     # salvar de novo mantém o aceite
        self.assertEqual(self.sql("SELECT consented_at FROM reading_reminders WHERE user_id=1")[0][0], 1)
        self.assertEqual(self.sql("SELECT count(*) FROM reading_reminders WHERE user_id=2")[0][0], 0)  # só de quem marcou
        self.maria.post("/conta/lembrete-de-leitura", data={"csrf_token": "tok"})
        self.assertEqual(self.sql("SELECT count(*) FROM reading_reminders")[0][0], 0)
        self.assertEqual(self.maria.post("/conta/lembrete-de-leitura", data={"lembrete": "1"}).status_code, 400)   # sem CSRF

    def test_sent_once_after_three_idle_days_and_not_again_within_seven(self):
        self.opt_in()
        self.read_on("2027-01-06")          # 7, 8 e 9 de janeiro inteiros sem ler
        self.assertEqual(self.flush(datetime(2027, 1, 9, 10, 0, tzinfo=BRT)), 0)     # 9/jan ainda não terminou
        self.assertEqual(self.flush(), 1)
        to, subject, text, unsubscribe = self.sent[0]
        self.assertEqual(to, "x@example.invalid")
        self.assertIn("Maria, passando para lembrar", text)
        self.assertIn("https://exemplo.invalid/hoje", text)
        self.assertIn("porque pediu, em Privacidade", text)
        token = self.sql("SELECT token FROM reading_reminders WHERE user_id=1")[0][0]
        self.assertEqual(unsubscribe, f"https://exemplo.invalid/lembrete-de-leitura/sair/{token}")
        self.assertIn(unsubscribe, text)
        self.assertEqual(self.flush(datetime(2027, 1, 10, 15, 0, tzinfo=BRT)), 0)    # mesma rodada do dia
        self.assertEqual(self.flush(datetime(2027, 1, 16, 10, 0, tzinfo=BRT)), 0)    # 6 dias depois
        self.assertEqual(self.flush(datetime(2027, 1, 20, 10, 0, tzinfo=BRT)), 0)    # mesma pausa: um lembrete só
        self.read_on("2027-01-12")                                                    # voltou a ler e parou de novo
        self.assertEqual(self.flush(datetime(2027, 1, 16, 10, 0, tzinfo=BRT)), 0)    # dias sem ler, mas menos de 7 desde o último
        self.assertEqual(self.flush(datetime(2027, 1, 17, 11, 0, tzinfo=BRT)), 1)
        self.assertEqual(len(self.sent), 2)

    def test_not_sent_when_recently_active(self):
        self.opt_in()
        self.read_on("2026-12-20")
        self.read_on("2027-01-07", kind="plan_day", ref="paz-para-a-mente:x")       # 8 e 9 sem ler: ainda não são 3 dias
        self.assertEqual(self.flush(), 0)
        self.sql("DELETE FROM journey_events WHERE day='2027-01-07'")
        recent = int(datetime(2027, 1, 8, 21, 0, tzinfo=BRT).timestamp())
        self.sql("INSERT INTO library_history(user_id,verse_id,kind,occurred_at) VALUES(1,1,'browse',?)", (recent,))
        self.assertEqual(self.flush(), 0)          # abriu a Bíblia (histórico ligado) dois dias atrás
        self.assertEqual(self.sent, [])

    def test_never_read_since_opting_in_gets_one_reminder_counted_from_consent(self):
        self.opt_in()
        self.sql("UPDATE reading_reminders SET consented_at=? WHERE user_id=1",
                 (int(datetime(2027, 1, 8, 9, 0, tzinfo=BRT).timestamp()),))
        self.assertEqual(self.flush(), 0)          # ligou há dois dias
        self.sql("UPDATE reading_reminders SET consented_at=? WHERE user_id=1", (CONSENT,))
        self.assertEqual(self.flush(), 1)
        self.assertEqual(self.flush(datetime(2027, 2, 10, 10, 0, tzinfo=BRT)), 0)    # sem ler desde então: não insiste

    def test_not_sent_when_opted_out_disabled_or_at_night(self):
        self.read_on("2027-01-01")
        self.assertEqual(self.flush(), 0)
        self.opt_in()
        self.assertEqual(self.flush(datetime(2027, 1, 10, 3, 0, tzinfo=BRT)), 0)     # madrugada
        self.sql("UPDATE users SET disabled=1 WHERE id=1")
        self.assertEqual(self.flush(), 0)
        self.sql("UPDATE users SET disabled=0 WHERE id=1")
        self.maria.post("/conta/lembrete-de-leitura", data={"csrf_token": "tok"})
        self.assertEqual(self.flush(), 0)
        self.assertEqual(self.sent, [])

    def test_unsubscribe_link_works_without_a_session(self):
        self.opt_in()
        token = self.sql("SELECT token FROM reading_reminders WHERE user_id=1")[0][0]
        page = self.anon.get(f"/lembrete-de-leitura/sair/{token}")
        self.assertEqual(page.status_code, 200)
        self.assertIn("Parar de receber", page.get_data(as_text=True))
        self.assertEqual(self.sql("SELECT count(*) FROM reading_reminders")[0][0], 1)   # GET só pergunta
        self.assertEqual(self.anon.post(f"/lembrete-de-leitura/sair/{token}").status_code, 200)
        self.assertEqual(self.sql("SELECT count(*) FROM reading_reminders")[0][0], 0)
        self.assertEqual(self.anon.get(f"/lembrete-de-leitura/sair/{token}").status_code, 404)
        self.assertEqual(self.anon.post("/lembrete-de-leitura/sair/outro").status_code, 404)

    def test_reservation_prevents_double_send(self):
        self.opt_in()
        self.read_on("2027-01-01")
        inner = []

        def send_and_race(*args):
            inner.append(self.flush(send=self.send))      # outra rodada no meio do envio
            return self.send(*args)

        self.assertEqual(self.flush(send=send_and_race), 1)
        self.assertEqual(inner, [0])
        self.assertEqual(len(self.sent), 1)
        # A reserva só vale se ninguém trocou a marca entre a leitura e o envio.
        stamp = int(NOW.timestamp())
        with self.app.test_request_context():
            db = get_db()
            self.assertEqual(db.execute("UPDATE reading_reminders SET last_sent=? WHERE user_id=1 AND last_sent=0", (stamp,)).rowcount, 0)

    def test_failed_send_returns_the_reservation_and_stops(self):
        self.opt_in()
        self.opt_in(self.joao, user_id=2)
        self.read_on("2027-01-01")
        self.read_on("2027-01-01", user_id=2)
        calls = []
        self.assertEqual(self.flush(send=lambda *a: calls.append(a) and False), 0)
        self.assertEqual(len(calls), 1)                                               # para no primeiro erro
        self.assertEqual(self.sql("SELECT count(*) FROM reading_reminders WHERE last_sent<>0")[0][0], 0)
        self.assertEqual(self.flush(), 2)                                             # tenta de novo na próxima rodada

    def test_link_points_to_the_unfinished_trail(self):
        import reading_plans
        plan = reading_plans.PLANS["paz-para-a-mente"]
        self.opt_in()
        for day, reading in ((1, plan.readings[0]), (2, plan.readings[1])):
            self.sql("INSERT INTO reading_plan_days(user_id,plan_slug,reading_key) VALUES(1,?,?)", (plan.slug, reading.key))
            self.read_on(f"2027-01-0{day + 2}", kind="plan_day", ref=f"{plan.slug}:{reading.key}")
        self.sql("INSERT INTO library_history(user_id,verse_id,kind,occurred_at) VALUES(1,1,'browse',?)", (CONSENT,))
        self.assertEqual(self.flush(), 1)
        _, subject, text, _ = self.sent[0]
        self.assertIn(plan.title, subject)
        self.assertIn(f"https://exemplo.invalid/trilhas/{plan.slug}/dia/3", text)
        self.assertIn(f"dia 3 de {len(plan.readings)}", text)
        self.assertIn(plan.readings[2].reference, text)
        self.assertEqual(self.maria.get(f"/trilhas/{plan.slug}/dia/3").status_code, 200)

    def test_link_falls_back_to_the_last_chapter_opened(self):
        self.opt_in()
        self.sql("INSERT INTO library_history(user_id,verse_id,kind,occurred_at) VALUES(1,1,'browse',?)", (CONSENT + 3600,))
        self.assertEqual(self.flush(), 1)
        _, subject, text, _ = self.sent[0]
        self.assertIn("Gênesis 1", subject)
        self.assertIn("https://exemplo.invalid/biblia/GEN/1?versiculo=1#v1", text)
        self.assertEqual(self.maria.get("/biblia/GEN/1?versiculo=1").status_code, 200)

    def test_scheduler_reports_the_reminder(self):
        with mock.patch.dict(os.environ, {"CRON_TOKEN": "segredo-de-teste"}):
            result = self.anon.get("/loja/tarefas", headers={"X-Cron-Token": "segredo-de-teste"})
        self.assertEqual(result.status_code, 200)
        self.assertIn("lembrete_leitura", result.json)

    def test_export_includes_the_reminder(self):
        self.opt_in()
        data = self.maria.get("/conta/dados/exportar").get_json()
        self.assertEqual(data["lembrete_de_leitura"], [{"consented_at": CONSENT, "last_sent": 0}])

    def test_reopening_a_chapter_counts_as_reading_even_without_history(self):
        """O histórico junta aberturas seguidas iguais e só existe para quem o ligou: a abertura de capítulo conta à parte."""
        self.opt_in()
        recent = int(datetime(2027, 1, 9, 8, 0, tzinfo=BRT).timestamp())
        with mock.patch("time.time", return_value=recent):
            self.assertEqual(self.maria.get("/biblia/PSA/91").status_code, 200)
        self.assertEqual(self.sql("SELECT last_read FROM reading_reminders WHERE user_id=1")[0][0], recent)
        self.assertEqual(self.flush(), 0)
        self.assertEqual(self.sent, [])

    def test_chapter_opens_write_nothing_for_people_without_the_reminder(self):
        self.assertEqual(self.joao.get("/biblia/PSA/91").status_code, 200)
        self.assertEqual(self.sql("SELECT count(*) FROM reading_reminders")[0][0], 0)

    def test_touch_writes_at_most_once_an_hour(self):
        import reading_reminder
        self.opt_in()
        with self.app.app_context():
            reading_reminder.touch(get_db(), 1, now=10_000)
            reading_reminder.touch(get_db(), 1, now=10_000 + 1800)
            self.assertEqual(get_db().execute("SELECT last_read FROM reading_reminders").fetchone()[0], 10_000)
            reading_reminder.touch(get_db(), 1, now=10_000 + 3601)
            self.assertEqual(get_db().execute("SELECT last_read FROM reading_reminders").fetchone()[0], 13_601)
