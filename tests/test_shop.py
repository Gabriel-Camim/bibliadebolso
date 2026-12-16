"""Loja da Bíblia NFC: preço, frete, checkout, pagamento, pedido, NFC e comissão."""
import hashlib
import hmac
import json
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import billing
from app import create_app
from core import get_db

ADDRESS = dict(name="Joana Silva", email="joana@example.invalid", phone="11999990000", cep="01001-000", uf="SP",
               street="Praça da Sé", street_no="1", district="Sé", city="São Paulo")


class ShopTest(TestCase):
    def setUp(self):
        directory = self.enterContext(TemporaryDirectory())
        self.app = create_app(dict(TESTING=True, SECRET_KEY="somente-no-teste", DATABASE=Path(directory) / "t.sqlite3",
                                   STRIPE_SECRET_KEY="sk_test_exemplo", STRIPE_WEBHOOK_SECRET="seg-local",
                                   PUBLIC_BASE_URL="http://127.0.0.1:5050", OWNER_GOOGLE_SUB="dono"))
        with self.app.app_context():
            db = get_db()
            with db:
                for sub, name in (("dono", "Dono"), ("af", "Maria Souza"), ("cli", "Cliente")):
                    db.execute("INSERT INTO users(google_sub,email,name,phone_e164) VALUES(?,?,?,'+5511987654321')",
                               (sub, sub + "@example.invalid", name))
        self.owner = self.client_for(1)
        self.partner = self.client_for(2)
        self.guest = self.app.test_client()
        self.stripe_calls = []

        def fake_stripe(path, fields=None, **kwargs):
            self.stripe_calls.append((path, fields))
            if path == "checkout/sessions":
                return {"id": "cs_test_1", "url": "https://checkout.stripe.test/cs_test_1", "status": "open"}
            return {"id": "cs_test_1", "status": "open", "url": "https://checkout.stripe.test/cs_test_1", "payment_status": "unpaid"}
        self.stripe = self.enterContext(patch("billing._stripe", side_effect=fake_stripe))

    def client_for(self, user_id):
        client = self.app.test_client()
        with client.session_transaction() as s:
            s["user_id"] = user_id
            s["_csrf"] = f"csrf-{user_id}"
        return client

    def csrf(self, client):
        with client.session_transaction() as s:
            s.setdefault("_csrf", "csrf-guest")
            return s["_csrf"]

    def post(self, client, path, **fields):
        fields["csrf_token"] = self.csrf(client)
        return client.post(path, data=fields)

    def query(self, sql, *args):
        with self.app.app_context():
            return [tuple(r) for r in get_db().execute(sql, args)]

    def add(self, client, qty):
        return self.post(client, "/loja/carrinho/adicionar", slug="biblia-nfc", qty=qty)

    def checkout(self, client, **extra):
        data = {**ADDRESS, **extra}
        return self.post(client, "/loja/finalizar", **data)

    def webhook(self, event_id, kind, obj):
        stamp = str(int(time.time()))
        body = json.dumps({"id": event_id, "type": kind, "created": int(stamp), "livemode": False,
                           "data": {"object": obj}}).encode()
        sig = hmac.new(b"seg-local", stamp.encode() + b"." + body, hashlib.sha256).hexdigest()
        return self.guest.post("/webhooks/stripe", data=body, content_type="application/json",
                               headers={"Stripe-Signature": f"t={stamp},v1={sig}"}).status_code

    def test_catalog_and_product_page(self):
        page = self.guest.get("/loja").get_data(as_text=True) if self.guest.get("/loja").status_code == 200 else ""
        response = self.guest.get("/loja", follow_redirects=True)
        self.assertEqual(response.status_code, 200)
        html = response.get_data(as_text=True)
        self.assertIn("Bíblia NFC", html)
        self.assertIn("49,90", html)
        self.assertIn("Calcule frete", html)
        self.assertEqual(self.guest.get("/loja/nao-existe").status_code, 404)

    def test_bundle_discount_and_free_shipping(self):
        self.add(self.guest, 1)
        one = self.guest.get("/loja/carrinho").get_data(as_text=True)
        self.assertIn("49,90", one)
        self.assertIn("ganhe <strong>10% de desconto</strong>", one)
        self.add(self.guest, 1)
        two = self.guest.get("/loja/carrinho").get_data(as_text=True)
        self.assertIn("Desconto por quantidade (10%)", two)
        self.assertIn("89,82", two)            # 99,80 − 10%
        # Frete grátis a partir de R$ 99, já com desconto: 89,82 ainda cobra frete.
        self.guest.get("/loja/frete?uf=SP&qty=2&slug=biblia-nfc")
        self.assertIn("14,90", self.guest.get("/loja/carrinho").get_data(as_text=True))
        self.add(self.guest, 1)
        three = self.guest.get("/loja/carrinho").get_data(as_text=True)
        self.assertIn("127,24", three)         # 149,70 − 15%
        self.assertIn("grátis", three)

    def test_shipping_quote(self):
        data = self.guest.get("/loja/frete?uf=PA&qty=1&slug=biblia-nfc").get_json()
        self.assertEqual((data["price"], data["min"], data["max"]), (2690, 8, 14))
        self.assertEqual(self.guest.get("/loja/frete?uf=XX").status_code, 400)

    def test_server_recomputes_totals_and_validates_address(self):
        self.add(self.guest, 1)
        bad = self.checkout(self.guest, cep="123")
        self.assertEqual(bad.status_code, 303)
        self.assertEqual(self.query("SELECT count(*) FROM shop_orders"), [(0,)])
        # Um preço enviado pelo navegador é ignorado.
        response = self.checkout(self.guest, total="1", price="1")
        self.assertEqual(response.status_code, 303)
        self.assertTrue(response.headers["Location"].startswith("https://checkout.stripe.test/"))
        order = self.query("SELECT subtotal,shipping,total,status FROM shop_orders")[0]
        self.assertEqual(order, (4990, 1490, 6480, "pending"))
        path, fields = self.stripe_calls[-1]
        self.assertEqual(path, "checkout/sessions")
        self.assertEqual(fields["mode"], "payment")
        self.assertEqual(fields["line_items[0][price_data][unit_amount]"], "4990")
        self.assertEqual(fields["line_items[1][price_data][unit_amount]"], "1490")
        self.assertTrue(fields["metadata[shop_order]"])

    def test_stripe_payment_marks_paid_creates_nfc_and_reduces_stock(self):
        self.add(self.guest, 2)
        self.checkout(self.guest)
        order_id = self.query("SELECT id FROM shop_orders")[0][0]
        obj = {"id": "cs_test_1", "payment_status": "paid", "metadata": {"shop_order": order_id}}
        self.assertEqual(self.webhook("evt_1", "checkout.session.completed", obj), 204)
        self.assertEqual(self.webhook("evt_1b", "checkout.session.completed", obj), 204)   # repetição
        self.assertEqual(self.query("SELECT status FROM shop_orders"), [("paid",)])
        self.assertEqual(self.query("SELECT stock FROM shop_products"), [(23,)])
        self.assertEqual(self.query("SELECT count(*) FROM shop_nfc"), [(2,)])

    def test_payment_is_only_stripe_and_the_owner_still_runs_the_order(self):
        self.add(self.guest, 1)
        checkout = self.guest.get("/loja/finalizar").get_data(as_text=True)
        self.assertNotIn("PIX manual", checkout)
        self.assertNotIn("pela Stripe", checkout)
        self.assertIn("Cartão ou PIX", checkout)
        response = self.checkout(self.guest, method="pix")        # um pedido antigo de PIX manual no formulário não vale mais
        self.assertEqual(response.status_code, 303)
        self.assertTrue(response.headers["Location"].startswith("https://checkout.stripe.test/"))
        order = self.query("SELECT id,pix_discount,total,status FROM shop_orders")[0]
        self.assertEqual(order[1:], (0, 4990 + 1490, "pending"))
        # Só o dono mexe no pedido.
        self.assertEqual(self.post(self.guest, f"/ademir/loja/pedidos/{order[0]}", action="pago").status_code in (302, 303, 403, 404), True)
        self.assertEqual(self.query("SELECT status FROM shop_orders"), [("pending",)])
        self.post(self.owner, f"/ademir/loja/pedidos/{order[0]}", action="pago")
        self.assertEqual(self.query("SELECT status FROM shop_orders"), [("paid",)])
        self.post(self.owner, f"/ademir/loja/pedidos/{order[0]}", action="enviar", carrier="Correios", tracking="ab123456789br")
        row = self.query("SELECT status,tracking FROM shop_orders")[0]
        self.assertEqual(row, ("shipped", "AB123456789BR"))
        page = self.guest.get(f"/loja/pedido/{order[0]}").get_data(as_text=True)
        self.assertIn("rastreamento.correios.com.br", page)

    def test_quantity_stepper_cart_button_and_more_than_three_units(self):
        page = self.guest.get("/loja/biblia-nfc").get_data(as_text=True)
        self.assertIn('id="qty"', page)
        self.assertIn("lote", page.lower())                      # caminho para compra em quantidade
        self.add(self.guest, 6)
        cart = self.guest.get("/loja/carrinho").get_data(as_text=True)
        self.assertIn('name="qty_biblia-nfc" value="6"', cart)
        self.assertIn("cart-fab", self.guest.get("/loja").get_data(as_text=True))       # botão fixo do carrinho
        self.assertNotIn("cart-fab", cart)                                              # e some na própria página do carrinho
        removed = self.post(self.guest, "/loja/carrinho/atualizar", remove="biblia-nfc")
        self.assertIn(removed.status_code, (302, 303))
        self.assertNotIn('name="qty_biblia-nfc"', self.guest.get("/loja/carrinho").get_data(as_text=True))

    def test_admin_menu_has_a_shop_tab_and_keeps_the_menu_everywhere(self):
        for path in ("/ademir/cupons", "/ademir/afiliados", "/ademir/loja/configuracao", "/ademir/loja/avaliacoes"):
            html = self.owner.get(path).get_data(as_text=True)
            self.assertIn('aria-label="Administração"', html, path)
            self.assertIn('href="/ademir/loja"', html, path)                # aba "Loja" no menu de cima
            self.assertIn('href="/ademir/cupons"', html, path)
            self.assertIn('href="/ademir/afiliados"', html, path)
        shop_pages = [self.owner.get(p).get_data(as_text=True) for p in ("/ademir/loja/configuracao", "/ademir/loja/avaliacoes")]
        for html in shop_pages:
            self.assertIn('aria-label="Loja"', html)                          # submenu: Pedidos, Catálogo, Frete e regras, Avaliações
            self.assertIn("/ademir/loja/configuracao", html)

    def test_owner_adds_a_video_next_to_the_photos(self):
        form = dict(name="Bíblia NFC · Chaveiro", price="49,90", compare="", stock="50", active="on", nfc="on", kind="varejo",
                    video_url="https://www.youtube.com/watch?v=dQw4w9WgXcQ")
        self.assertIn(self.post(self.owner, "/ademir/loja/produtos/1", **form).status_code, (302, 303))
        images = self.query("SELECT images FROM shop_products WHERE id=1")[0][0]
        self.assertIn("video:yt:dQw4w9WgXcQ", images)
        page = self.guest.get("/loja/biblia-nfc").get_data(as_text=True)
        self.assertIn('data-kind="youtube"', page)
        self.assertIn("youtube-nocookie.com/embed/dQw4w9WgXcQ", page)
        self.assertNotIn("<iframe", page)                                   # só carrega depois do toque
        admin = self.owner.get("/ademir/loja/produtos/1").get_data(as_text=True)
        self.assertIn("YouTube", admin)
        form["video_url"] = "https://exemplo.com/pagina"
        self.post(self.owner, "/ademir/loja/produtos/1", **form)
        self.assertEqual(self.query("SELECT images FROM shop_products WHERE id=1")[0][0], images)    # link inválido não entra

    def test_nfc_tap_counts_and_awards_xp(self):
        self.add(self.partner, 1)
        self.checkout(self.partner, method="pix")
        order_id = self.query("SELECT id FROM shop_orders")[0][0]
        self.post(self.owner, f"/ademir/loja/pedidos/{order_id}", action="pago")
        code = self.query("SELECT code FROM shop_nfc")[0][0]
        response = self.partner.get(f"/n/{code.lower()}")
        self.assertEqual(response.status_code, 302)
        self.assertIn("/hoje", response.headers["Location"])
        self.partner.get(f"/n/{code}")
        self.assertEqual(self.query("SELECT taps,user_id FROM shop_nfc"), [(2, 2)])
        self.assertEqual(self.query("SELECT kind,xp FROM journey_events WHERE kind='nfc'"), [("nfc", 5)])   # uma vez por dia
        self.assertEqual(self.guest.get("/n/NAOEXISTE").status_code, 302)

    def test_review_requires_shipped_order_and_owner_approval(self):
        self.add(self.guest, 1)
        self.checkout(self.guest, method="pix")
        order_id = self.query("SELECT id FROM shop_orders")[0][0]
        self.assertEqual(self.post(self.guest, f"/loja/pedido/{order_id}/avaliar", rating=5, body="Muito bonito!!").status_code, 404)
        self.post(self.owner, f"/ademir/loja/pedidos/{order_id}", action="pago")
        self.post(self.owner, f"/ademir/loja/pedidos/{order_id}", action="enviar", carrier="Correios", tracking="AA1")
        self.post(self.guest, f"/loja/pedido/{order_id}/avaliar", rating=5, body="Muito bonito, chegou rápido!")
        self.assertNotIn("compra verificada", self.guest.get("/loja/biblia-nfc").get_data(as_text=True))
        review_id = self.query("SELECT id FROM shop_reviews")[0][0]
        self.post(self.owner, "/ademir/loja/avaliacoes", id=review_id, action="aprovar")
        self.assertIn("compra verificada", self.guest.get("/loja/biblia-nfc").get_data(as_text=True))

    def test_shop_coupon_and_affiliate_commission(self):
        self.post(self.partner, "/afiliados", accept="on")
        code = self.query("SELECT code FROM affiliates")[0][0]
        self.guest.get(f"/r/{code}")
        self.add(self.guest, 1)
        self.post(self.guest, "/loja/carrinho/cupom", code=code)
        self.checkout(self.guest, method="pix")
        order = self.query("SELECT id,discount,coupon,affiliate_id FROM shop_orders")[0]
        self.assertEqual(order[1:], (499, code, 1))
        self.post(self.owner, f"/ademir/loja/pedidos/{order[0]}", action="pago")
        # 10% de (49,90 − 10% cupom) = comissão sobre os produtos
        base = 4990 - 499
        self.assertEqual(self.query("SELECT amount_cents FROM affiliate_commissions"), [(round(base * 10 / 100),)])
        self.assertEqual(self.query("SELECT uses FROM coupons WHERE code=?", code), [(1,)])
        self.post(self.owner, f"/ademir/loja/pedidos/{order[0]}", action="reembolsar")
        self.assertEqual(self.query("SELECT sum(amount_cents) FROM affiliate_commissions"), [(0,)])
        self.assertEqual(self.query("SELECT stock FROM shop_products"), [(25,)])

    def test_admin_pages_are_owner_only(self):
        for path in ("/ademir/loja", "/ademir/loja/configuracao", "/ademir/loja/nfc.csv", "/ademir/loja/avaliacoes"):
            self.assertIn(self.guest.get(path).status_code, (302, 303, 403, 404), path)
            self.assertEqual(self.owner.get(path).status_code, 200, path)

    def test_stock_limit(self):
        with self.app.app_context():
            with get_db() as db:
                db.execute("UPDATE shop_products SET stock=1")
        self.add(self.guest, 2)
        self.assertIn("1", self.guest.get("/loja/carrinho").get_data(as_text=True))
        self.assertEqual(self.query("SELECT stock FROM shop_products"), [(1,)])

    def test_cart_panel_is_a_bare_page_that_can_sit_in_our_own_frame(self):
        self.add(self.guest, 2)
        full = self.guest.get("/loja/carrinho")
        self.assertEqual(full.headers["X-Frame-Options"], "SAMEORIGIN")
        self.assertIn("site-foot", full.get_data(as_text=True))
        panel = self.guest.get("/loja/carrinho?painel=1")
        html = panel.get_data(as_text=True)
        self.assertEqual(panel.headers["X-Frame-Options"], "SAMEORIGIN")
        self.assertNotIn("site-foot", html)                       # sem rodapé, menu, cookies
        self.assertNotIn("cookie-box", html)
        self.assertNotIn("__bibliaAudio", html)                   # sem música dentro do painel
        self.assertIn('name="qty_biblia-nfc" value="2"', html)    # mesmo carrinho, mesmos cálculos
        self.assertIn('id="go-checkout"', html)
        self.assertIn('data-embed="1"', html)
        via_header = self.guest.get("/loja/carrinho", headers={"Sec-Fetch-Dest": "iframe"}).get_data(as_text=True)
        self.assertIn('data-embed="1"', via_header)
        self.assertEqual(self.guest.get("/loja").headers["X-Frame-Options"], "DENY")   # o resto continua sem quadro

    def test_add_for_the_panel_answers_json_with_the_new_count(self):
        reply = self.guest.post("/loja/carrinho/adicionar", data={"csrf_token": self.csrf(self.guest), "slug": "biblia-nfc", "qty": 2},
                                headers={"X-Cart-Panel": "1"})
        self.assertEqual(reply.status_code, 200)
        self.assertEqual(reply.get_json(), {"ok": True, "count": 2})
        self.assertIn("cart_drawer.js", self.guest.get("/loja").get_data(as_text=True))
        self.assertNotIn("cart_drawer.js", self.guest.get("/loja/carrinho").get_data(as_text=True))
