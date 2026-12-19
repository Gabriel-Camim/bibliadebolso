"""Chat de voz (Realtime): sessão com chave temporária, minutos por mês, busca bíblica e cobrança pelo tempo do servidor."""
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import telemetry
from app import create_app
from core import get_db


class Reply:
    def __init__(self, status=200, body=None):
        self.status_code, self._body = status, body or {}

    def json(self):
        return self._body


class RealtimeTest(TestCase):
    def setUp(self):
        directory = Path(self.enterContext(TemporaryDirectory()))
        self.app = create_app(dict(TESTING=True, SECRET_KEY="somente-no-teste", DATABASE=directory / "t.sqlite3", APP_DATA_DIR=str(directory),
                                   OWNER_GOOGLE_SUB="dono", OPENAI_API_KEY="sk-teste-nao-vaza"))
        with self.app.app_context():
            db = get_db()
            with db:
                db.execute("INSERT INTO users(google_sub,email,name,phone_e164) VALUES('dono','d@example.invalid','Dono','+5511987654321')")
                db.execute("INSERT INTO users(google_sub,email,name,phone_e164) VALUES('x','x@example.invalid','Maria','+5511987654322')")
        self.owner, self.maria = self.client(1), self.client(2)

    def client(self, user_id):
        c = self.app.test_client()
        with c.session_transaction() as s:
            s["user_id"], s["_csrf"] = user_id, "tok"
        return c

    def start(self, client, **payload):
        return client.post("/api/realtime/sessao", json={"verse_id": 1, **payload}, headers={"X-CSRF-Token": "tok"})

    def test_session_needs_consent_then_mints_temporary_key(self):
        with patch("realtime.requests.post", return_value=Reply(body={"value": "ek_temporaria"})) as post:
            refused = self.start(self.owner)
            ok = self.start(self.owner, consent=True)
        self.assertEqual((refused.status_code, refused.get_json()["code"]), (403, "consent"))
        data = ok.get_json()
        self.assertEqual((ok.status_code, data["secret"], data["model"]), (200, "ek_temporaria", "gpt-realtime-2.1"))
        self.assertNotIn("sk-teste-nao-vaza", ok.get_data(as_text=True))       # a chave real nunca vai ao navegador
        sent = post.call_args.kwargs
        self.assertEqual(sent["headers"]["Authorization"], "Bearer sk-teste-nao-vaza")
        session = sent["json"]["session"]
        self.assertEqual(session["audio"]["output"]["voice"], "cedar")                 # masculina por padrão
        self.assertIn("pastor", session["instructions"])                             # tom calmo e acolhedor
        self.assertEqual(session["tools"][0]["name"], "buscar_passagens")
        self.assertIn("Gênesis 1:1", session["instructions"])                  # contexto do versículo aberto
        self.assertLessEqual(data["max_seconds"], 600)

    def test_free_users_have_no_minutes_by_default_and_see_the_plan_link(self):
        self.start(self.maria, consent=True)                                   # grava o consentimento, mas...
        with patch("realtime.requests.post", return_value=Reply(body={"value": "ek"})) as post:
            blocked = self.start(self.maria, consent=True)
        self.assertEqual(blocked.status_code, 402)
        self.assertEqual(post.call_count, 0)
        self.assertIn("/", blocked.get_json()["url"])
        with self.app.app_context():
            telemetry.save_setting(get_db(), "realtime_minutes_free", 5)
        with patch("realtime.requests.post", return_value=Reply(body={"value": "ek"})):
            self.assertEqual(self.start(self.maria, consent=True).status_code, 200)

    def test_time_is_billed_by_server_clock_and_quota_runs_out(self):
        with patch("realtime.requests.post", return_value=Reply(body={"value": "ek"})):
            session = self.start(self.owner, consent=True).get_json()
        with self.app.app_context():
            db = get_db()
            with db:
                db.execute("UPDATE ai_usage SET ts=ts-125 WHERE id=?", (session["id"],))       # a conversa durou ~2 min
        done = self.owner.post("/api/realtime/fim", json={"id": session["id"], "seconds": 1}, headers={"X-CSRF-Token": "tok"}).get_json()
        self.assertGreaterEqual(done["seconds"], 125)                         # o "seconds" do navegador é ignorado
        self.assertTrue(self.owner.post("/api/realtime/fim", json={"id": session["id"]}, headers={"X-CSRF-Token": "tok"}).get_json()["ok"])
        with self.app.app_context():
            row = get_db().execute("SELECT seconds, cost_usd, status FROM ai_usage WHERE id=?", (session["id"],)).fetchone()
            self.assertEqual(row["status"], "ok")
            self.assertAlmostEqual(row["cost_usd"], row["seconds"] / 60 * 0.06, places=6)
            telemetry.save_setting(get_db(), "realtime_minutes_paid", 2)
        with patch("realtime.requests.post", return_value=Reply(body={"value": "ek"})):
            self.assertEqual(self.start(self.owner).status_code, 402)           # 2 min liberados, 2 min usados

    def test_each_plan_has_its_own_voice_minutes(self):
        import realtime
        form = dict(csrf_token="tok", section="realtime", realtime_enabled="1", realtime_model="gpt-realtime-2.1", realtime_voice="marin",
                    realtime_minutes_paid="60", realtime_minutes_free="0", realtime_max_session_min="10",
                    rtmin_essencial="30", rtmin_plus="120", rtmin_pro="")
        self.assertIn(self.owner.post("/ademir/ia", data=form).status_code, (302, 303))
        with self.app.app_context():
            self.assertEqual(telemetry.settings(fresh=True)["realtime_minutes_by_plan"], {"essencial": 30, "plus": 120})
            self.assertEqual((realtime.plan_minutes("essencial"), realtime.plan_minutes("plus"), realtime.plan_minutes("pro")), (30, 120, 60))
            user = {"id": 2, "email": "x@example.test", "disabled": 0, "google_sub": "x", "auth_provider": "google"}                      # assinante de um plano; o "pro" cai no padrão de quem assina
            for code, minutes in (("essencial", 30), ("plus", 120), ("pro", 60)):
                with patch("realtime.plans.active_order", return_value={"plan": code}):
                    self.assertEqual(realtime.allowance_seconds(get_db(), user), (minutes * 60, True))
            with patch("realtime.plans.active_order", return_value=None), patch("realtime.billing.has_study_license", return_value=True):
                self.assertEqual(realtime.allowance_seconds(get_db(), user)[0], 30 * 60)      # licença manual = plano base
            with patch("realtime.plans.active_order", return_value=None):
                self.assertEqual(realtime.allowance_seconds(get_db(), user), (0, False))      # sem plano: franquia grátis (0)
        bad = self.owner.post("/ademir/ia", data={**form, "rtmin_plus": "5000"})
        with self.app.app_context():
            self.assertEqual(telemetry.settings(fresh=True)["realtime_minutes_by_plan"]["plus"], 120)   # valor fora do limite não salva
        page = self.owner.get("/ademir/ia").get_data(as_text=True)
        self.assertIn('name="rtmin_plus"', page)
        self.assertIn('value="120"', page)
        self.assertIn('<option value="cedar">cedar · masculina', page)              # o painel diz quais vozes são masculinas

    def test_other_people_cannot_close_my_session_and_search_is_grounded(self):
        with patch("realtime.requests.post", return_value=Reply(body={"value": "ek"})):
            session = self.start(self.owner, consent=True).get_json()
        self.maria.post("/api/realtime/fim", json={"id": session["id"]}, headers={"X-CSRF-Token": "tok"})
        with self.app.app_context():
            self.assertEqual(get_db().execute("SELECT status FROM ai_usage WHERE id=?", (session["id"],)).fetchone()[0], "open")
        found = self.owner.post("/api/realtime/buscar", json={"consulta": "No princípio Deus criou", "verse_id": 1},
                                headers={"X-CSRF-Token": "tok"}).get_json()
        self.assertTrue(found["passagens"])
        self.assertIn("Gênesis", found["passagens"][0]["referencia"])
        self.assertEqual(self.client(0).post("/api/realtime/buscar", json={"consulta": "x"}, headers={"X-CSRF-Token": "tok"}).status_code, 302)

    def test_falls_back_to_lean_session_and_reports_provider_errors(self):
        with patch("realtime.requests.post", side_effect=[Reply(status=400), Reply(body={"value": "ek"})]) as post:
            ok = self.start(self.owner, consent=True)
        self.assertEqual(ok.status_code, 200)
        self.assertNotIn("transcription", post.call_args.kwargs["json"]["session"]["audio"].get("input", {}))
        with patch("realtime.requests.post", return_value=Reply(status=500)):
            self.assertEqual(self.start(self.owner).status_code, 502)

    def test_chat_page_shows_card_and_admin_saves_settings(self):
        page = self.owner.get("/estudar/1").get_data(as_text=True)
        self.assertIn("data-call", page)
        self.assertIn("realtime.js", page)
        form = dict(csrf_token="tok", section="realtime", realtime_enabled="1", realtime_model="gpt-realtime-2.1-mini", realtime_voice="cedar",
                    realtime_minutes_paid="30", realtime_minutes_free="3", realtime_max_session_min="5")
        self.owner.post("/ademir/ia", data=form)
        with self.app.app_context():
            cfg = telemetry.settings(fresh=True)
        self.assertEqual((cfg["realtime_model"], cfg["realtime_voice"], cfg["realtime_minutes_paid"], cfg["realtime_max_session_min"]),
                         ("gpt-realtime-2.1-mini", "cedar", 30, 5))
        self.owner.post("/ademir/ia", data={**form, "realtime_model": "gpt-4"})
        with self.app.app_context():
            self.assertEqual(telemetry.settings(fresh=True)["realtime_model"], "gpt-realtime-2.1-mini")
        self.assertIn("Chat de voz (Realtime)", self.owner.get("/ademir/ia").get_data(as_text=True))
        with self.app.app_context():
            telemetry.save_setting(get_db(), "realtime_enabled", 0)
        self.assertNotIn("data-call", self.owner.get("/estudar/1").get_data(as_text=True))

    def test_elevenlabs_provider_returns_signed_url_and_overrides_never_the_api_key(self):
        form = dict(csrf_token="tok", section="realtime", realtime_enabled="1", realtime_model="gpt-realtime-2.1", realtime_voice="marin",
                    realtime_minutes_paid="60", realtime_minutes_free="0", realtime_max_session_min="10",
                    live_provider="elevenlabs", eleven_agent_id="agent_abc123", eleven_live_voice_id="")
        self.assertEqual(self.owner.post("/ademir/ia", data={**form, "eleven_agent_id": ""}).status_code, 302)   # sem agente: não salva
        with self.app.app_context():
            self.assertEqual(telemetry.settings(fresh=True)["live_provider"], "openai")
        self.owner.post("/ademir/ia", data=form)
        with self.app.app_context():
            self.assertEqual(telemetry.settings(fresh=True)["live_provider"], "elevenlabs")
        # Sem a chave da ElevenLabs, cai na OpenAI em vez de quebrar.
        with patch("realtime.requests.post", return_value=Reply(body={"value": "ek"})):
            self.assertEqual(self.start(self.owner, consent=True).get_json()["provider"], "openai")
        self.app.config["ELEVENLABS_API_KEY"] = "xi-chave-secreta"
        with patch("realtime.requests.get", return_value=Reply(body={"signed_url": "wss://api.elevenlabs.io/v1/convai/conversation?x=1"})) as get:
            ok = self.start(self.owner, consent=True)
        data = ok.get_json()
        self.assertEqual((ok.status_code, data["provider"], data["model"]), (200, "elevenlabs", "elevenlabs-agent"))
        self.assertTrue(data["signed_url"].startswith("wss://"))
        self.assertIn("Gênesis 1:1", data["overrides"]["prompt"])
        self.assertEqual(data["overrides"]["language"], "pt")
        self.assertNotIn("xi-chave-secreta", ok.get_data(as_text=True))
        self.assertEqual(get.call_args.kwargs["params"], {"agent_id": "agent_abc123"})
        self.assertEqual(get.call_args.kwargs["headers"], {"xi-api-key": "xi-chave-secreta"})
        # A sessão é cobrada pelo tempo do servidor, com o preço do agente.
        with self.app.app_context():
            get_db().execute("UPDATE ai_usage SET ts=ts-120 WHERE id=?", (data["id"],)); get_db().commit()
        done = self.owner.post("/api/realtime/fim", json={"id": data["id"]}, headers={"X-CSRF-Token": "tok"}).get_json()
        self.assertGreaterEqual(done["seconds"], 120)
        with self.app.app_context():
            cost = get_db().execute("SELECT cost_usd FROM ai_usage WHERE id=?", (data["id"],)).fetchone()[0]
        self.assertAlmostEqual(cost, 0.10 * done["seconds"] / 60, places=4)
        with patch("realtime.requests.get", return_value=Reply(status=401)):
            self.assertEqual(self.start(self.owner).status_code, 502)
        page = self.owner.get("/estudar/1").get_data(as_text=True)
        self.assertIn("ElevenLabs", page)


class LiveMinutesOnceTest(TestCase):
    def test_saved_60_becomes_35_once_and_later_choice_is_kept(self):
        import sqlite3
        db = sqlite3.connect(":memory:")
        telemetry.init_telemetry(db)
        db.execute("DELETE FROM ai_settings")
        db.execute("INSERT INTO ai_settings(key,value) VALUES('realtime_minutes_paid','60')")
        telemetry.init_telemetry(db)
        self.assertEqual(db.execute("SELECT value FROM ai_settings WHERE key='realtime_minutes_paid'").fetchone()[0], "35")
        db.execute("UPDATE ai_settings SET value='60' WHERE key='realtime_minutes_paid'")   # o dono volta a escolher 60
        telemetry.init_telemetry(db)
        self.assertEqual(db.execute("SELECT value FROM ai_settings WHERE key='realtime_minutes_paid'").fetchone()[0], "60")
        self.assertEqual(telemetry.DEFAULT_SETTINGS["realtime_minutes_paid"], 35)
