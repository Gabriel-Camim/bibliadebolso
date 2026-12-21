"""Telemetria, painéis de administração, atacado, CRM, afiliados cadastrados pelo admin e acompanhamento do pedido."""
import json
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import telemetry
from app import create_app
from core import get_db
from tests.test_shop import ADDRESS


class OpsTest(TestCase):
    def setUp(self):
        directory = self.enterContext(TemporaryDirectory())
        self.app = create_app(dict(TESTING=True, SECRET_KEY="somente-no-teste", DATABASE=Path(directory) / "t.sqlite3",
                                   APP_DATA_DIR=directory, STRIPE_SECRET_KEY="sk_test_exemplo", STRIPE_WEBHOOK_SECRET="seg-local",
                                   PUBLIC_BASE_URL="http://127.0.0.1:5050", OWNER_GOOGLE_SUB="dono", OPENAI_API_KEY="k"))
        with self.app.app_context():
            db = get_db()
            with db:
                for sub, name, phone in (("dono", "Dono", "+5511987654321"), ("cli", "Cliente", "+5521987654321")):
                    db.execute("INSERT INTO users(google_sub,email,name,phone_e164) VALUES(?,?,?,?)", (sub, sub + "@example.invalid", name, phone))
        self.owner = self.client_for(1)
        self.guest = self.app.test_client()
        self.enterContext(patch("billing._stripe", return_value={"id": "cs_1", "url": "https://checkout.stripe.test/cs_1", "status": "open"}))

    def client_for(self, user_id):
        client = self.app.test_client()
        with client.session_transaction() as s:
            s["user_id"] = user_id
            s["_csrf"] = f"csrf-{user_id}"
        return client

    def post(self, client, path, **fields):
        with client.session_transaction() as s:
            token = s.setdefault("_csrf", "csrf-guest")
        fields["csrf_token"] = token
        return client.post(path, data=fields)

    def query(self, sql, *args):
        with self.app.app_context():
            return [tuple(r) for r in get_db().execute(sql, args)]

    # ── telemetria ──
    def test_admin_pages_open_and_require_admin(self):
        for path in ("/ademir/metricas", "/ademir/usuarios", "/ademir/usuarios.csv", "/ademir/ia", "/ademir/crm", "/ademir/crm/clientes",
                     "/ademir/crm/leads", "/ademir/crm/estoque", "/ademir/campanhas", "/ademir/loja/catalogo", "/ademir/afiliados"):
            self.assertEqual(self.owner.get(path).status_code, 200, path)
            self.assertIn(self.guest.get(path).status_code, (302, 303, 401, 403), path)
            self.assertIn(self.client_for(2).get(path).status_code, (302, 403, 404), path)

    def test_page_views_use_daily_anonymous_id_and_respect_dnt(self):
        self.guest.get("/", headers={"User-Agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0) Safari", "Referer": "https://www.google.com/"})
        self.guest.get("/?utm_source=instagram&utm_campaign=natal", headers={"User-Agent": "Mozilla/5.0 Chrome"})
        self.guest.get("/", headers={"DNT": "1"})
        rows = self.query("SELECT kind, device, visitor FROM site_events")
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0][1], "mobile")
        self.assertNotIn("127.0.0.1", rows[0][2])
        self.assertEqual(len(rows[0][2]), 16)

    def test_source_and_acquisition_are_recorded_for_the_account(self):
        client = self.app.test_client()
        client.get("/?utm_source=instagram&utm_medium=social&utm_campaign=natal")
        with client.session_transaction() as s:
            s["user_id"] = 2
            s["_csrf"] = "x"
        client.get("/")
        self.assertEqual(self.query("SELECT source, medium, campaign FROM user_acquisition WHERE user_id=2"), [("instagram", "social", "natal")])

    def test_ai_cost_calculation_and_dashboard(self):
        with self.app.app_context():
            db = get_db()
            telemetry.record_ai(db, "chat", user_id=2, model="gpt-4.1-mini", input_tokens=1000, cached_tokens=500, output_tokens=200)
            telemetry.record_ai(db, "tts", user_id=2, model="gpt-4o-mini-tts", seconds=60)
            telemetry.record_ai(db, "tts", user_id=2, model="gpt-4o-mini-tts", seconds=60, cache_hit=True)
        rows = dict(self.query("SELECT kind, round(sum(cost_usd),6) FROM ai_usage GROUP BY kind"))
        # (500×0,40 + 500×0,10 + 200×1,60) ÷ 1e6
        self.assertAlmostEqual(rows["chat"], 0.00057, places=6)
        self.assertAlmostEqual(rows["tts"], 0.015, places=6)          # o áudio em cache não custa nada
        html = self.owner.get("/ademir/metricas").get_data(as_text=True)
        self.assertIn("Custo da IA", html)
        self.assertIn("Respostas do agente", html)

    def test_panel_warns_when_saved_model_is_retired_and_saving_records_the_swap(self):
        with self.app.app_context():
            db = get_db()
            with db:
                db.execute("INSERT OR REPLACE INTO ai_settings(key,value) VALUES('model','\"gpt-4.1-mini\"')")
            cfg = telemetry.settings(fresh=True)
        self.assertEqual((cfg["model"], cfg["model_saved"]), ("gpt-6-luna", "gpt-4.1-mini"))
        html = self.owner.get("/ademir/ia").get_data(as_text=True)
        self.assertIn("O painel tinha o <code>gpt-4.1-mini</code> salvo", html)
        self.assertIn('raciocínio "none"', html)
        self.post(self.owner, "/ademir/ia", section="config", model="gpt-6-luna", max_output_tokens="900", max_output_tokens_voice="450",
                  free_prompts="5", context_pairs="12", context_chars="32000", tts_enabled="1", stt_enabled="1")
        with self.app.app_context():
            self.assertEqual(telemetry.settings(fresh=True)["model_saved"], "gpt-6-luna")
        self.assertNotIn("O painel tinha o", self.owner.get("/ademir/ia").get_data(as_text=True))

    def test_ai_settings_validate_and_apply(self):
        ok = self.post(self.owner, "/ademir/ia", section="config", model="gpt-6-luna", max_output_tokens="700", max_output_tokens_voice="300",
                       free_prompts="3", context_pairs="6", context_chars="9000", tts_enabled="1", stt_enabled="1")
        self.assertEqual(ok.status_code, 302)
        with self.app.app_context():
            cfg = telemetry.settings(fresh=True)
        self.assertEqual((cfg["free_prompts"], cfg["context_pairs"], cfg["tts_enabled"]), (3, 6, 1))
        for invalid in ("gpt-9", "gpt-4.1-mini"):     # o gpt-4.1-mini sai do ar e não pode mais ser escolhido
            self.post(self.owner, "/ademir/ia", section="config", model=invalid, max_output_tokens="700", max_output_tokens_voice="300",
                      free_prompts="3", context_pairs="6", context_chars="9000")
            with self.app.app_context():
                self.assertEqual(telemetry.settings(fresh=True)["model"], "gpt-6-luna")
        self.post(self.owner, "/ademir/ia", section="money", usd_brl="6,10", budget_brl_month="100",
                  **{"price|gpt-4.1-mini|in": "0,5", "price|eleven_v4|per_1k_chars": "0,08"})
        with self.app.app_context():
            cfg = telemetry.settings(fresh=True)
            stored = json.loads(get_db().execute("SELECT value FROM ai_settings WHERE key='prices'").fetchone()[0])
        self.assertEqual(cfg["usd_brl"], 6.1)
        self.assertEqual(cfg["usd_brl_source"], "manual")       # PTAX desligada: o formulário não marcou a opção
        self.assertEqual(cfg["prices"]["gpt-4.1-mini"]["in"], 0.5)
        self.assertEqual(cfg["prices"]["gpt-4.1-mini"]["out"], 1.6)
        self.assertEqual(stored, {"gpt-4.1-mini": {"in": 0.5}})  # só o que mudou fica salvo; o resto segue o código
        self.post(self.owner, "/ademir/ia", section="money", usd_brl="6,10", budget_brl_month="100",
                  **{"price|eleven_v4|per_1k_chars": "0,10"})     # igual ao padrão antigo, mas escolhido agora
        with self.app.app_context():
            self.assertEqual(telemetry.settings(fresh=True)["prices"]["eleven_v4"]["per_1k_chars"], 0.10)
        html = self.owner.get("/ademir/ia").get_data(as_text=True)
        self.assertIn("valor salvo no painel", html)
        self.assertIn("conferido em 16/12/2026", html)
        self.assertIn("sai do ar em 14/01/2027", html)

    def test_uf_from_phone(self):
        self.assertEqual(telemetry.uf_from_phone("+5521987654321"), "RJ")
        self.assertEqual(telemetry.uf_from_phone("11999990000"), "SP")
        self.assertEqual(telemetry.uf_from_phone(""), "")

    # ── catálogo, lote e atacado ──
    def make_lot(self):
        self.post(self.owner, "/ademir/loja/catalogo/novo", name="Lote de Bíblias NFC", kind="lote")
        pid = self.query("SELECT id FROM shop_products WHERE kind='lote'")[0][0]
        form = dict(name="Lote 10 Bíblias NFC", price="450,00", compare="", stock="0", kind="lote", sku="L10", pack_qty="10",
                    base_slug="biblia-nfc", min_qty="1", max_qty="20", tiers="1 = 450,00\n5 = 400,00", cost="200,00", weight_g="600",
                    ship_mode="fixo", ship_flat="30,00", lead_days="3", active="on", nfc="on", tagline="", description="")
        response = self.post(self.owner, f"/ademir/loja/produtos/{pid}", **form)
        self.assertEqual(response.status_code, 303)
        return pid

    def test_wholesale_tiers_stock_and_shipping(self):
        self.make_lot()
        page = self.guest.get("/loja/atacado").get_data(as_text=True)
        self.assertIn("Lote 10 Bíblias NFC", page)
        self.assertIn("400,00", page)
        slug = self.query("SELECT slug FROM shop_products WHERE kind='lote'")[0][0]
        self.post(self.guest, "/loja/carrinho/adicionar", slug=slug, qty=5)
        with self.guest.session_transaction() as s:
            self.assertEqual(s["cart"][slug], 2)       # 25 unidades no estoque ÷ 10 por lote = 2
        self.post(self.guest, "/loja/carrinho/atualizar", **{"qty_" + slug: "2", "uf": "SP"})
        cart = self.guest.get("/loja/carrinho").get_data(as_text=True)
        self.assertIn("450,00", cart)                  # 2 lotes: ainda na faixa de 1
        self.assertIn("960,00", cart)                  # 2 × 450 + frete fixo de 2 × 30
        self.assertEqual(self.guest.get("/loja/" + slug).status_code, 302)

    def test_lot_order_consumes_base_stock_and_creates_codes(self):
        buyer = self.client_for(2)
        self.make_lot()
        slug = self.query("SELECT slug FROM shop_products WHERE kind='lote'")[0][0]
        self.post(buyer, "/loja/carrinho/adicionar", slug=slug, qty=1)
        self.post(buyer, "/loja/carrinho/atualizar", **{"qty_" + slug: "1", "uf": "SP"})
        response = self.post(buyer, "/loja/finalizar", **ADDRESS, document="123.456.789-09", company="Igreja Central")
        self.assertEqual(response.status_code, 303)
        order_id = self.query("SELECT id FROM shop_orders")[0][0]
        self.assertEqual(self.query("SELECT channel, company, cost_cents FROM shop_orders"), [("atacado", "Igreja Central", 20000)])
        with self.app.app_context():
            import shop
            db = get_db()
            with db:
                db.execute("BEGIN IMMEDIATE") if not db.in_transaction else None
                shop.mark_paid(db, order_id, int(time.time()))
        self.assertEqual(self.query("SELECT stock FROM shop_products WHERE slug='biblia-nfc'"), [(15,)])
        self.assertEqual(self.query("SELECT count(*) FROM shop_nfc"), [(10,)])

    def test_quote_request_becomes_lead(self):
        r = self.post(self.guest, "/loja/atacado/orcamento", name="Pedro Alves", email="pedro@example.invalid", qty="200", company="Igreja Nova")
        self.assertEqual(r.status_code, 303)
        self.assertEqual(self.query("SELECT name, qty, stage FROM crm_leads"), [("Pedro Alves", 200, "novo")])
        self.post(self.guest, "/loja/atacado/orcamento", name="Robô", email="r@example.invalid", qty="5", website="http://spam")
        self.assertEqual(self.query("SELECT count(*) FROM crm_leads"), [(1,)])
        lead_id = self.query("SELECT id FROM crm_leads")[0][0]
        self.post(self.owner, "/ademir/crm/leads", action="atualizar", id=str(lead_id), stage="negociacao", value="9000,00", next_action="ligar", next_day="2026-12-15", note="Pediu desconto")
        self.assertEqual(self.query("SELECT stage, value_cents FROM crm_leads"), [("negociacao", 900000)])
        self.assertIn("Pediu desconto", self.owner.get("/ademir/crm/leads").get_data(as_text=True))

    def test_quote_request_reaches_the_seller_without_a_contact_email(self):
        import os
        import shop
        sent = []
        env = {"WHATSAPP_TOKEN": "t", "WHATSAPP_PHONE_ID": "1", "WHATSAPP_TO": "5511999990000", "HOMOLOGACAO": ""}
        with patch.dict(os.environ, env), \
             patch("shop._send_mail", side_effect=lambda to, subject, text: sent.append((to, subject, text)) or True):
            self.post(self.guest, "/loja/atacado/orcamento", name="Pedro Alves", email="pedro@example.invalid", qty="200", company="Igreja Nova")
            with self.app.app_context():
                seller = shop._support_email()
        self.assertEqual(len(sent), 1)
        self.assertEqual(sent[0][0], seller)
        self.assertIn("Igreja Nova", sent[0][2])
        outbox = self.query("SELECT kind, text FROM notify_outbox")
        self.assertEqual(len(outbox), 1)
        self.assertEqual(outbox[0][0], "orcamento_atacado")
        self.assertIn("200 unidades", outbox[0][1])

    # ── CRM: nota, rastreio, e-mail ──
    def paid_order(self):
        buyer = self.client_for(2)
        self.post(buyer, "/loja/carrinho/adicionar", slug="biblia-nfc", qty=1)
        self.post(buyer, "/loja/carrinho/atualizar", **{"qty_biblia-nfc": "1", "uf": "SP"})
        self.post(buyer, "/loja/finalizar", **ADDRESS)
        order_id = self.query("SELECT id FROM shop_orders")[0][0]
        with self.app.app_context():
            import shop
            db = get_db()
            with db:
                shop.mark_paid(db, order_id, int(time.time()))
        return order_id

    def test_dispatch_records_invoice_tracking_and_emails_customer(self):
        order_id = self.paid_order()
        sent = []
        with patch("shop._send_mail", side_effect=lambda to, subject, text: sent.append((to, subject, text)) or True):
            r = self.post(self.owner, f"/ademir/crm/pedidos/{order_id}/despachar", ship="1", tracking="aa123456789br", carrier="Correios",
                          invoice_number="123", invoice_key="1" * 44, invoice_date="2026-12-12", invoice_url="https://nota.example/123")
        self.assertEqual(r.status_code, 303)
        self.assertEqual(self.query("SELECT status, tracking, invoice_number, mail_shipped FROM shop_orders"), [("shipped", "AA123456789BR", "123", 1)])
        subjects = [s[1] for s in sent]
        self.assertTrue(any("Compra confirmada" in s for s in subjects))
        tracking_mail = [s for s in sent if "código de rastreio" in s[1]][0]
        self.assertIn("AA123456789BR", tracking_mail[2])
        self.assertEqual(tracking_mail[0], ADDRESS["email"])

    def test_shipping_requires_tracking_code(self):
        order_id = self.paid_order()
        self.post(self.owner, f"/ademir/crm/pedidos/{order_id}/despachar", ship="1", tracking="")
        self.assertEqual(self.query("SELECT status FROM shop_orders"), [("paid",)])

    def test_customer_page_notes_and_csv_formula_guard(self):
        self.paid_order()
        email = ADDRESS["email"]
        self.assertIn("Joana Silva", self.owner.get("/ademir/crm/clientes").get_data(as_text=True))
        self.post(self.owner, "/ademir/crm/cliente", email=email, action="nota", body="Quer lote para o grupo")
        self.post(self.owner, "/ademir/crm/cliente", email=email, action="tags", tags="igreja, VIP")
        page = self.owner.get(f"/ademir/crm/cliente?email={email}").get_data(as_text=True)
        self.assertIn("Quer lote para o grupo", page)
        self.assertIn("igreja, vip", page)
        with self.app.app_context():
            db = get_db()
            with db:
                db.execute("UPDATE shop_orders SET name='=HYPERLINK(\"x\")'")
        self.assertIn("'=HYPERLINK", self.owner.get("/ademir/crm/clientes.csv").get_data(as_text=True))

    def test_stock_movements(self):
        self.post(self.owner, "/ademir/crm/estoque", slug="biblia-nfc", reason="producao", qty="30", unit_cost="12,50")
        self.post(self.owner, "/ademir/crm/estoque", slug="biblia-nfc", reason="perda", qty="5")
        self.assertEqual(self.query("SELECT stock, cost_cents FROM shop_products WHERE slug='biblia-nfc'"), [(50, 1250)])

    # ── público: acompanhar ──
    def test_public_tracking_lookup(self):
        self.paid_order()
        number = self.query("SELECT number FROM shop_orders")[0][0]
        wrong = self.post(self.guest, "/acompanhar", number=str(number), email="outra@example.invalid")
        self.assertEqual(wrong.status_code, 200)
        self.assertIn("Não encontramos", wrong.get_data(as_text=True))
        right = self.post(self.guest, "/acompanhar", number=str(number), email=ADDRESS["email"].upper())
        self.assertEqual(right.status_code, 303)
        page = self.guest.get(right.headers["Location"]).get_data(as_text=True)
        self.assertIn("Em preparação", page)
        for _ in range(10):
            last = self.post(self.guest, "/acompanhar", number="1", email="x@example.invalid")
        self.assertEqual(last.status_code, 429)

    # ── afiliados ──
    def test_admin_registers_affiliate_with_partner_coupon(self):
        r = self.post(self.owner, "/ademir/afiliados/novo", name="Ana Lima", email="ana@example.invalid", handle="@analima", platform="Instagram",
                      followers="12000", code="ANALIMA", percent="50", months="3", rate="20", commission_months="0")
        self.assertEqual(r.status_code, 303)
        self.assertEqual(self.query("SELECT user_id, code, rate_percent, name, followers FROM affiliates"), [(None, "ANALIMA", 20, "Ana Lima", 12000)])
        self.assertEqual(self.query("SELECT percent_off, duration, months, scope FROM coupons WHERE code='ANALIMA'"), [(50, "repeating", 3, "assinatura")])
        self.assertEqual(self.post(self.owner, "/ademir/afiliados/novo", name="Outra", code="ANALIMA").status_code, 303)
        self.assertEqual(self.query("SELECT count(*) FROM affiliates"), [(1,)])
        self.assertIn("Ana Lima", self.owner.get("/ademir/afiliados").get_data(as_text=True))
        link = self.app.test_client().get("/r/analima")
        self.assertEqual(link.status_code, 303)

    def test_partner_commission_is_20_percent_of_what_was_paid_and_can_be_capped(self):
        import affiliates
        with self.app.app_context():
            db = get_db()
            aid, code = affiliates.create_partner(db, name="Bia", code="BIA", commission_months=2)
            with db:
                db.execute("INSERT INTO billing_orders(id,user_id,offer_revision,created,payload,session_id,state) VALUES('o1',2,1,?, '{}','s1','paid')", (int(time.time()),))
                db.execute("INSERT INTO coupon_redemptions(order_id,code,user_id,affiliate_id,redeemed) VALUES('o1','BIA',2,?,1)", (aid,))
                for n in range(4):
                    affiliates.on_invoice_paid(db, "o1", f"in_{n}", 1000, int(time.time()))
            rows = db.execute("SELECT amount_cents FROM affiliate_commissions").fetchall()
        self.assertEqual([r[0] for r in rows], [200, 200])   # 20% de R$ 10,00, limitado a 2 cobranças

    def test_campaign_results_use_real_data(self):
        import affiliates
        with self.app.app_context():
            db = get_db()
            aid, code = affiliates.create_partner(db, name="Caio", code="CAIO")
            with db:
                db.execute("INSERT INTO billing_orders(id,user_id,offer_revision,created,payload,session_id,state,livemode) VALUES('o2',2,1,?, '{}','s2','paid',0)", (int(time.time()),))
                db.execute("INSERT INTO coupon_redemptions(order_id,code,user_id,affiliate_id,redeemed) VALUES('o2','CAIO',2,?,1)", (aid,))
                db.execute("INSERT INTO billing_invoices(invoice,order_id,amount,period_end) VALUES('i1','o2',2500,?)", (int(time.time()) + 86400,))
                affiliates.on_invoice_paid(db, "o2", "i1", 2500, int(time.time()))
        r = self.post(self.owner, "/ademir/campanhas", name="Natal com Caio", affiliate_id=str(aid), cost="100,00", platform="Instagram")
        self.assertEqual(r.status_code, 303)
        cid = self.query("SELECT id FROM campaigns")[0][0]
        self.post(self.owner, f"/ademir/campanhas/{cid}", name="Natal com Caio", status="ativa", platform="Instagram", cost="100,00", gift_cost="0",
                  reach="50000", posts="3", reels="2", stories="10", likes="900")
        page = self.owner.get(f"/ademir/campanhas/{cid}").get_data(as_text=True)
        self.assertIn("R$ 25,00", page)        # receita de assinatura atribuída
        with self.app.app_context():
            import crm
            result = crm.campaign_results(get_db(), get_db().execute("SELECT * FROM campaigns").fetchone())
        self.assertEqual((result["revenue"], result["commission"], result["spend"], result["subscribers"]), (2500, 500, 10500, 1))


    def test_panel_lives_under_ademir_and_old_path_is_gone(self):
        self.assertEqual(self.owner.get("/ademir").status_code, 200)
        self.assertEqual(self.owner.get("/admin").status_code, 404)
        self.assertEqual(self.owner.get("/admin/metricas").status_code, 404)
        self.assertIn(self.guest.get("/ademir").status_code, (302, 303, 401, 403))
        self.assertIn("/ademir/metricas", self.owner.get("/ademir").get_data(as_text=True))
        self.assertIn("Disallow: /ademir", self.guest.get("/robots.txt").get_data(as_text=True))
