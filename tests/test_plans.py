"""Planos por crédito: saldo do período, bloqueio ao esgotar, níveis, checkout por plano e upgrade (Stripe simulado)."""
import json
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import billing
import plans
import telemetry
from app import create_app
from core import get_db


class PlansTest(TestCase):
    def setUp(self):
        directory = Path(self.enterContext(TemporaryDirectory()))
        self.app = create_app(dict(TESTING=True, SECRET_KEY="somente-no-teste", DATABASE=directory / "t.sqlite3", APP_DATA_DIR=str(directory),
                                   OWNER_GOOGLE_SUB="dono", OPENAI_API_KEY="sk-teste", STRIPE_SECRET_KEY="sk_test_x", STRIPE_WEBHOOK_SECRET="whsec_x",
                                   PUBLIC_BASE_URL="https://exemplo.invalid"))
        self.now = int(time.time())
        with self.app.app_context():
            db = get_db()
            with db:
                db.execute("INSERT INTO users(google_sub,email,name,phone_e164) VALUES('dono','d@example.invalid','Dono','+5511987654321')")
                db.execute("INSERT INTO users(google_sub,email,name,phone_e164) VALUES('x','x@example.invalid','Maria','+5511987654322')")
                db.execute("INSERT INTO users(google_sub,email,name,phone_e164) VALUES('y','y@example.invalid','Joao','+5511987654323')")
                db.execute("UPDATE billing_offer SET published=1, price_cents=2999, revision=revision+1 WHERE id=1")
                db.execute("UPDATE billing_tiers SET published=1 WHERE livemode=0 AND code='plus'")
        self.maria, self.joao, self.owner = self.client(2), self.client(3), self.client(1)

    def client(self, user_id):
        c = self.app.test_client()
        with c.session_transaction() as s:
            s["user_id"], s["_csrf"] = user_id, "tok"
        return c

    def subscribe(self, user_id, plan="essencial", end=None):
        with self.app.app_context():
            db = get_db()
            with db:
                db.execute("""INSERT INTO billing_orders(id,user_id,created,offer_revision,payload,livemode,state,customer,subscription,sub_status,plan)
                              VALUES(?,?,?,?,?,0,'complete','cus_1','sub_1','active',?)""", (f"o{user_id}", user_id, self.now - 100, 1, "{}", plan))
                db.execute("INSERT INTO billing_invoices(invoice,order_id,charge,amount,period_end) VALUES(?,?,?,?,?)",
                           (f"in_{user_id}", f"o{user_id}", f"ch_{user_id}", 2999, end or self.now + 20 * 86400))

    def spend(self, user_id, cost_usd, kind="chat", ts=None, voice=0, status="ok"):
        with self.app.app_context():
            db = get_db()
            with db:
                db.execute("INSERT INTO ai_usage(ts,day,user_id,kind,model,cost_usd,status,voice) VALUES(?,?,?,?,?,?,?,?)",
                           (ts or self.now, "2026-12-12", user_id, kind, "m", cost_usd, status, voice))

    def usage(self, user_id):
        with self.app.app_context():
            db = get_db()
            return plans.usage(db, user_id, db.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone())

    def test_free_user_has_no_wallet_and_base_plan_defaults(self):
        self.assertIsNone(self.usage(2))
        with self.app.app_context():
            catalog = plans.catalog(get_db())
        self.assertEqual([(p["code"], p["price_cents"]) for p in catalog], [("essencial", 2999), ("plus", 5999), ("pro", 11999)])
        self.assertEqual(catalog[0]["credits"], 1200)

    def test_wallet_counts_only_this_period_and_billable_kinds(self):
        self.subscribe(2)
        with self.app.app_context():
            rate = float(telemetry.conf("usd_brl"))
        usd = lambda reais: reais / rate
        self.spend(2, usd(2.00))                                   # resposta do guia: 200 créditos
        self.spend(2, usd(1.00), kind="stt")                       # transcrição: 100
        self.spend(2, usd(0.50), kind="tts", voice=1)              # resposta lida em voz: 50
        self.spend(2, usd(9.00), kind="tts", voice=0)              # áudio público de versículo: não conta
        self.spend(2, usd(9.00), status="error")                   # erro: não conta
        self.spend(2, usd(9.00), ts=self.now - 60 * 86400)         # período antigo: não conta
        info = self.usage(2)
        self.assertEqual((info["allowance"], info["used"], info["left"], info["exhausted"]), (1200, 350, 850, False))

    def test_exhausted_wallet_blocks_ai_until_renewal_but_not_reading(self):
        self.subscribe(2)
        with self.app.app_context():
            rate = float(telemetry.conf("usd_brl"))
        self.spend(2, 12.0 / rate + 0.01)            # R$ 12,00 = 1.200 créditos
        self.assertTrue(self.usage(2)["exhausted"])
        with self.app.app_context():
            import study
            db = get_db()
            with db:
                db.execute("INSERT INTO study_consents(user_id,version,accepted_at) VALUES(2,?,'2026-01-01')", (study.CONSENT_VERSION,))
        blocked = self.maria.post("/api/voz/transcrever", data={}, headers={"X-CSRF-Token": "tok"})
        self.assertEqual(blocked.status_code, 402)
        body = blocked.get_json()
        self.assertEqual(body["code"], "credits_exhausted")
        self.assertTrue(body["can_upgrade"])
        self.assertEqual(self.maria.get("/").status_code, 200)                   # leitura segue livre
        # renovação: o fim do período avança um mês e o saldo volta
        with self.app.app_context():
            db = get_db()
            with db:
                db.execute("UPDATE billing_invoices SET period_end=? WHERE order_id='o2'", (self.now + 33 * 86400,))
        self.assertFalse(self.usage(2)["exhausted"])

    def test_owner_is_unlimited_and_open_realtime_counts_by_elapsed_time(self):
        self.spend(1, 999.0)
        self.assertTrue(self.usage(1)["unlimited"])
        self.assertFalse(self.usage(1)["exhausted"])
        self.subscribe(3)
        with self.app.app_context():
            db = get_db()
            with db:
                db.execute("INSERT INTO ai_usage(ts,day,user_id,kind,model,status) VALUES(?,?,?,?,?,'open')", (self.now - 300, "d", 3, "realtime", "gpt-realtime-2.1"))
        self.assertGreater(self.usage(3)["used"], 0)

    def test_checkout_uses_plan_price_and_rejects_stale_revision(self):
        sent = {}

        def fake(path, fields=None, idem=None, version="2024-06-20"):
            sent.update(fields or {})
            return {"id": "cs_" + str(len(sent)) + str(time.time_ns()), "url": "https://checkout.stripe.invalid/x", "status": "open"}
        with self.app.app_context():
            revision = get_db().execute("SELECT revision FROM billing_tiers WHERE code='plus' AND livemode=0").fetchone()[0]
        form = {"csrf_token": "tok", "plan": "plus", "revision": revision, "offer_mode": "test"}
        with patch("billing._stripe", side_effect=fake):
            stale = self.joao.post("/checkout", data={**form, "revision": revision + 5})
            ok = self.joao.post("/checkout", data=form)
        self.assertFalse(stale.headers.get("Location", "").startswith("https://checkout.stripe"))
        self.assertIn(ok.status_code, (302, 303))
        self.assertEqual(str(sent["line_items[0][price_data][unit_amount]"]), "5999")
        with self.app.app_context():
            self.assertEqual(get_db().execute("SELECT plan FROM billing_orders WHERE user_id=3").fetchone()[0], "plus")
        # voltar atrás e escolher o plano base cria outra tentativa e expira a anterior
        with self.app.app_context():
            base_revision = get_db().execute("SELECT revision FROM billing_offer WHERE id=1").fetchone()[0]
        with patch("billing._stripe", side_effect=fake) as stripe:
            self.joao.post("/checkout", data={"csrf_token": "tok", "plan": "essencial", "revision": base_revision, "offer_mode": "test"})
        self.assertEqual(str(sent["line_items[0][price_data][unit_amount]"]), "2999")
        self.assertTrue(any("/expire" in str(call.args[0]) for call in stripe.call_args_list))
        with self.app.app_context():
            rows = get_db().execute("SELECT plan,state FROM billing_orders WHERE user_id=3 ORDER BY created, rowid").fetchall()
            self.assertEqual({(r["plan"], r["state"]) for r in rows}, {("plus", "expired"), ("essencial", "pending")})

    def test_upgrade_creates_price_updates_subscription_with_proration(self):
        self.subscribe(2)
        calls = []

        def fake(path, fields=None, idem=None, version="2024-06-20"):
            calls.append((path, dict(fields or {}), idem))
            if path == "subscriptions/sub_1" and fields is None:
                return {"items": {"data": [{"id": "si_1"}]}}
            if path == "prices":
                return {"id": "price_plus"}
            return {"id": "sub_1"}
        with self.app.app_context():
            revision = get_db().execute("SELECT revision FROM billing_tiers WHERE code='plus' AND livemode=0").fetchone()[0]
        with patch("billing._stripe", side_effect=fake):
            done = self.maria.post("/conta/plano/upgrade", data={"csrf_token": "tok", "plan": "plus", "revision": revision})
            self.assertEqual(done.status_code, 303)
        update = next(c for c in calls if c[0] == "subscriptions/sub_1" and c[1])
        self.assertEqual(update[1]["items[0][price]"], "price_plus")
        self.assertEqual(update[1]["proration_behavior"], "create_prorations")
        self.assertEqual(update[1]["payment_behavior"], "error_if_incomplete")
        price = next(c for c in calls if c[0] == "prices")
        self.assertEqual(price[1]["unit_amount"], 5999)
        self.assertTrue(price[2].startswith("preco-test-plus-5999"))
        info = self.usage(2)
        self.assertEqual((info["code"], info["allowance"]), ("plus", 2600))

    def test_upgrade_refuses_downgrade_stale_revision_and_free_users(self):
        self.subscribe(2, plan="plus")
        with patch("billing._stripe") as stripe:
            self.maria.post("/conta/plano/upgrade", data={"csrf_token": "tok", "plan": "essencial", "revision": 1})
            self.joao.post("/conta/plano/upgrade", data={"csrf_token": "tok", "plan": "plus", "revision": 1})
        stripe.assert_not_called()

    def test_plan_page_and_admin_page_render_with_margin(self):
        self.subscribe(2)
        page = self.maria.get("/conta/plano").get_data(as_text=True)
        self.assertIn("1.200", page)
        self.assertIn("Subir de plano", page)
        admin = self.owner.get("/ademir/planos")
        self.assertEqual(admin.status_code, 200)
        self.assertIn("Margem por plano", admin.get_data(as_text=True))
        self.assertEqual(self.maria.get("/ademir/planos").status_code, 403)
        offer = self.joao.get("/assinatura").get_data(as_text=True)
        self.assertIn("Plus", offer)
        self.assertIn("1.200", offer)

    def test_admin_can_edit_tier_and_margin_math_is_sane(self):
        with self.app.app_context():
            revision = get_db().execute("SELECT revision FROM billing_tiers WHERE code='plus' AND livemode=0").fetchone()[0]
        self.owner.post("/ademir/planos", data={"csrf_token": "tok", "offer_mode": "test", "section": "tier", "code": "plus", "revision": revision,
                                              "name": "Plus", "price": "69,90", "credits": "3000", "sort": "10", "description": "x", "published": "on"})
        with self.app.app_context():
            db = get_db()
            plus = plans.get_plan(db, "plus")
            self.assertEqual((plus["price_cents"], plus["credits"]), (6990, 3000))
            margin = plans.margin(db, plus)
        self.assertGreater(margin["worst"], 0)                    # no pior caso o plano ainda não dá prejuízo
        with self.app.app_context():
            base = plans.margin(get_db(), plans.get_plan(get_db(), "essencial"))
        self.assertGreater(base["worst_pct"], 25)                 # base: margem mínima saudável mesmo gastando tudo

    def test_study_send_stops_when_wallet_is_empty_and_never_calls_the_model(self):
        import study
        self.subscribe(2)
        with self.app.app_context():
            rate = float(telemetry.conf("usd_brl"))
            db = get_db()
            with db:
                db.execute("INSERT INTO study_consents(user_id,version,accepted_at) VALUES(2,?,'2026-01-01')", (study.CONSENT_VERSION,))
        self.spend(2, 13.0 / rate)
        form = {"csrf_token": "tok", "verse_id": 1, "question": "O que significa este versículo?", "token": "a" * 32}
        with patch("study.requests.post") as model:
            stream = self.maria.post("/estudo/enviar", data=form, headers={"Accept": "application/x-ndjson"})
            page = self.maria.post("/estudo/enviar", data={**form, "token": "b" * 32})
        model.assert_not_called()
        self.assertEqual(stream.status_code, 402)
        self.assertEqual(stream.get_json()["code"], "credits_exhausted")
        self.assertEqual(page.status_code, 402)
        self.assertIn("saldo", page.get_data(as_text=True).lower())
        with self.app.app_context():                                   # nenhuma conversa vazia ficou para trás
            self.assertEqual(get_db().execute("SELECT count(*) FROM study_chats WHERE user_id=2").fetchone()[0], 0)
