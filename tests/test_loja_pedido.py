"""Loja: prazo de entrega guardado no pedido (dias úteis), FAQ do painel, política de trocas e ajuda no pedido."""
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import shop
from app import create_app
from core import get_db

ADDRESS = dict(name="Joana Silva", email="joana@example.invalid", phone="11999990000", cep="01001-000", uf="SP",
               street="Praça da Sé", street_no="1", district="Sé", city="São Paulo")


def stamp(year, month, day, hour=12):
    return int(datetime(year, month, day, hour, tzinfo=shop.BRASILIA).timestamp())


class LojaPedidoTest(TestCase):
    def setUp(self):
        directory = self.enterContext(TemporaryDirectory())
        self.app = create_app(dict(TESTING=True, SECRET_KEY="somente-no-teste", DATABASE=Path(directory) / "t.sqlite3",
                                   STRIPE_SECRET_KEY="sk_test_exemplo", STRIPE_WEBHOOK_SECRET="seg-local",
                                   PUBLIC_BASE_URL="http://127.0.0.1:5050", OWNER_GOOGLE_SUB="dono"))
        with self.app.app_context():
            db = get_db()
            with db:
                db.execute("INSERT INTO users(google_sub,email,name,phone_e164) VALUES('dono','dono@example.invalid','Dono','+5511987654321')")
        self.owner = self.app.test_client()
        with self.owner.session_transaction() as s:
            s["user_id"], s["_csrf"] = 1, "csrf-1"
        self.guest = self.app.test_client()
        self.enterContext(patch("billing._stripe", return_value={"id": "cs_test_1", "url": "https://checkout.stripe.test/x", "status": "open"}))
        shop._track_hits.clear()
        self.addCleanup(shop._track_hits.clear)

    def post(self, client, path, **fields):
        with client.session_transaction() as s:
            fields["csrf_token"] = s.setdefault("_csrf", "csrf-guest")
        return client.post(path, data=fields)

    def query(self, sql, *args):
        with self.app.app_context():
            return [tuple(r) for r in get_db().execute(sql, args)]

    def set(self, **values):
        with self.app.app_context():
            db = get_db()
            with db:
                for key, value in values.items():
                    db.execute("INSERT INTO shop_settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, str(value)))

    def place_order(self):
        buyer = self.owner
        self.post(buyer, "/loja/carrinho/adicionar", slug="biblia-nfc", qty=1)
        self.post(buyer, "/loja/finalizar", **ADDRESS)
        return self.query("SELECT id FROM shop_orders ORDER BY created DESC")[0][0]

    # ── prazo ──
    def test_checkout_keeps_the_delivery_window_the_buyer_saw(self):
        self.set(handling_days=3)
        self.place_order()
        table = self.query("SELECT days_min,days_max FROM shop_shipping WHERE uf='SP'")[0]
        self.assertEqual(self.query("SELECT eta_prep,eta_min,eta_max FROM shop_orders"), [(3, *table)])

    def test_estimate_counts_business_days_and_skips_the_weekend(self):
        order = {"status": "paid", "delivery": "envio", "paid_at": stamp(2026, 12, 18), "shipped_at": None,   # sexta
                 "eta_prep": 1, "eta_min": 1, "eta_max": 3, "uf": "SP", "items": "[]"}
        with self.app.app_context():
            # posta na segunda (21); chega entre terça (22) e quinta (24)
            self.assertEqual(shop.estimate(order), "22/12 a 24/12")
            shipped = {**order, "shipped_at": stamp(2026, 12, 24)}       # quinta: +1 útil = sexta, +3 úteis = terça
            self.assertEqual(shop.estimate(shipped), "25/12 a 29/12")

    def test_old_orders_fall_back_to_the_state_table(self):
        with self.app.app_context():
            db = get_db()
            with db:
                db.execute("UPDATE shop_shipping SET days_min=2,days_max=4 WHERE uf='SP'")
        self.set(handling_days=0)
        order = {"status": "preparing", "delivery": "envio", "paid_at": stamp(2026, 12, 14), "shipped_at": None,   # segunda
                 "eta_prep": 0, "eta_min": 0, "eta_max": 0, "uf": "SP", "items": "[]"}
        with self.app.app_context():
            self.assertEqual(shop.estimate(order), "16/12 a 18/12")

    def test_pickup_orders_have_no_window(self):
        buyer = self.owner
        self.set(pickup_enabled=1)
        self.post(buyer, "/loja/carrinho/adicionar", slug="biblia-nfc", qty=1)
        self.post(buyer, "/loja/finalizar", **{**ADDRESS, "delivery": "retirada"})
        self.assertEqual(self.query("SELECT eta_prep,eta_min,eta_max FROM shop_orders"), [(0, 0, 0)])

    # ── FAQ e política ──
    def test_faq_follows_the_panel(self):
        self.set(handling_days=4, warranty_days=60, free_shipping_cents=12900)
        page = self.guest.get("/loja/biblia-nfc").get_data(as_text=True)
        self.assertIn("Postamos em até 4 dias úteis", page)
        self.assertIn("60 dias de garantia", page)
        self.assertIn("90 dias", page)
        self.assertIn("R$ 129,00", page)
        self.assertNotIn("Postamos em até 2 dias úteis", page)

    def test_faq_does_not_promise_free_shipping_on_fixed_shipping_products(self):
        self.set(free_shipping_cents=9900)
        with self.app.app_context():
            db = get_db()
            with db:
                db.execute("UPDATE shop_products SET ship_mode='fixo', ship_flat_cents=1500 WHERE slug='biblia-nfc'")
        page = self.guest.get("/loja/biblia-nfc").get_data(as_text=True)
        self.assertIn("frete fixo de R$ 15,00 por unidade", page)
        self.assertNotIn("o frete é grátis", page)

    def test_policy_states_legal_warranty_and_return_freight(self):
        self.set(warranty_days=30)
        page = self.guest.get("/loja/trocas-e-garantia").get_data(as_text=True)
        self.assertIn("90 dias", page)
        self.assertIn("mais 30 dias", page)
        self.assertIn("frete de volta fica por nossa conta", page)
        self.assertIn("/acompanhar", page)

    def test_manual_pix_is_gone_from_panel_and_privacy(self):
        config = self.owner.get("/ademir/loja/configuracao").get_data(as_text=True)
        self.assertNotIn("PIX manual", config)
        self.assertNotIn('name="pix_key"', config)
        self.assertNotIn("PIX manual", self.guest.get("/privacidade").get_data(as_text=True))

    def test_saving_the_panel_keeps_old_pix_settings(self):
        self.set(pix_key="chave-antiga")
        self.post(self.owner, "/ademir/loja/configuracao", handling_days="2", whatsapp="5511900000000")
        self.assertEqual(self.query("SELECT value FROM shop_settings WHERE key='pix_key'"), [("chave-antiga",)])

    # ── acompanhar e ajuda ──
    def test_tracking_is_limited_by_ip_even_with_a_new_cookie(self):
        for _ in range(shop.TRACK_TRIES_IP):
            fresh = self.app.test_client()
            self.assertEqual(self.post(fresh, "/acompanhar", number="1", email="x@example.invalid").status_code, 200)
        fresh = self.app.test_client()
        self.assertEqual(self.post(fresh, "/acompanhar", number="1", email="x@example.invalid").status_code, 429)

    def test_footer_email_and_order_page_point_to_help(self):
        self.set(whatsapp="5511900000000", seller_email="loja@example.invalid")
        self.assertIn('href="/acompanhar"', self.guest.get("/").get_data(as_text=True))
        order_id = self.place_order()
        page = self.guest.get(f"/loja/pedido/{order_id}").get_data(as_text=True)
        self.assertIn("Precisa de ajuda?", page)
        self.assertIn("wa.me/5511900000000", page)
        self.assertIn("mailto:loja@example.invalid", page)
        with self.app.test_request_context():
            self.assertIn("https://x.test/acompanhar", shop._support_line("https://x.test"))
