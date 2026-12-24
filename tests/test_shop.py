"""Loja da Bíblia NFC: preço, frete, checkout, pagamento, pedido, NFC e comissão."""
import hashlib
import hmac
import json
import re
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

    def test_payment_retry_preserves_legacy_lookup_and_requires_account(self):
        buyer = self.client_for(3)
        self.add(buyer, 1)
        self.checkout(buyer)
        [(order_id, uid)] = self.query("SELECT id,user_id FROM shop_orders")
        self.assertEqual(uid, 3)
        path = f"/loja/pedido/{order_id}"
        self.stripe_calls.clear()
        self.assertIn("Todos os seus pedidos ficam em", buyer.get(path).get_data(as_text=True))
        self.assertIn("Acompanhar pedido", self.partner.get(path).get_data(as_text=True))
        self.assertEqual(self.post(self.partner, path + "/pagar").status_code, 404)
        with self.app.app_context():
            db = get_db()
            with db:
                db.execute("UPDATE shop_orders SET user_id=NULL WHERE id=?", (order_id,))
        self.assertEqual(self.guest.get(path).status_code, 200)
        legacy = buyer.get(path).get_data(as_text=True)
        self.assertIn("Acompanhar pedido", legacy)
        self.assertNotIn("Todos os seus pedidos ficam em", legacy)
        self.assertEqual(self.post(self.guest, path + "/pagar").status_code, 302)
        self.assertEqual(self.stripe_calls, [])
        self.assertEqual(self.post(buyer, path + "/pagar").status_code, 303)
        self.assertEqual(len(self.stripe_calls), 1)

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
        buyer = self.client_for(3)
        self.add(buyer, 1)
        bad = self.checkout(buyer, cep="123")
        # O erro volta na mesma página, com o que a pessoa digitou e o campo marcado.
        self.assertEqual(bad.status_code, 422)
        page = bad.get_data(as_text=True)
        self.assertIn("checkout-errors", page)
        self.assertIn('value="Joana Silva"', page)
        self.assertIn('aria-invalid="true"', page)
        self.assertEqual(self.query("SELECT count(*) FROM shop_orders"), [(0,)])
        # Um preço enviado pelo navegador é ignorado.
        response = self.checkout(buyer, total="1", price="1")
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
        buyer = self.client_for(3)
        self.add(buyer, 2)
        self.checkout(buyer)
        order_id = self.query("SELECT id FROM shop_orders")[0][0]
        obj = {"id": "cs_test_1", "payment_status": "paid", "metadata": {"shop_order": order_id}}
        self.assertEqual(self.webhook("evt_1", "checkout.session.completed", obj), 204)
        self.assertEqual(self.webhook("evt_1b", "checkout.session.completed", obj), 204)   # repetição
        self.assertEqual(self.query("SELECT status FROM shop_orders"), [("paid",)])
        self.assertEqual(self.query("SELECT stock FROM shop_products"), [(23,)])
        self.assertEqual(self.query("SELECT count(*) FROM shop_nfc"), [(2,)])

    def test_payment_is_only_stripe_and_the_owner_still_runs_the_order(self):
        buyer = self.client_for(3)
        self.add(buyer, 1)
        checkout = buyer.get("/loja/finalizar").get_data(as_text=True)
        self.assertNotIn("PIX manual", checkout)
        self.assertNotIn("pela Stripe", checkout)
        self.assertIn("Cartão ou PIX", checkout)
        response = self.checkout(buyer, method="pix")        # um pedido antigo de PIX manual no formulário não vale mais
        self.assertEqual(response.status_code, 303)
        self.assertTrue(response.headers["Location"].startswith("https://checkout.stripe.test/"))
        order = self.query("SELECT id,pix_discount,total,status FROM shop_orders")[0]
        self.assertEqual(order[1:], (0, 4990 + 1490, "pending"))
        # Só o dono mexe no pedido.
        self.assertEqual(self.post(buyer, f"/ademir/loja/pedidos/{order[0]}", action="pago").status_code in (302, 303, 403, 404), True)
        self.assertEqual(self.query("SELECT status FROM shop_orders"), [("pending",)])
        self.post(self.owner, f"/ademir/loja/pedidos/{order[0]}", action="pago")
        self.assertEqual(self.query("SELECT status FROM shop_orders"), [("paid",)])
        self.post(self.owner, f"/ademir/loja/pedidos/{order[0]}", action="enviar", carrier="Correios", tracking="ab123456789br")
        row = self.query("SELECT status,tracking FROM shop_orders")[0]
        self.assertEqual(row, ("shipped", "AB123456789BR"))
        page = buyer.get(f"/loja/pedido/{order[0]}").get_data(as_text=True)
        self.assertIn("rastreamento.correios.com.br", page)

    def test_quantity_stepper_shows_keyboard_focus(self):
        """O campo de quantidade tirava a borda e a sombra de foco, e a regra geral dos campos usa outline:none:
        com o teclado não se via qual quantidade estava selecionada. O contorno precisa ficar por dentro,
        porque o .stepper corta o que passa da borda."""
        import pathlib
        css = re.sub(r"/\*.*?\*/", "", (pathlib.Path(__file__).resolve().parent.parent / "static" / "shop.css").read_text(encoding="utf-8"), flags=re.S)
        rules = [(m.group(1).strip(), m.group(2)) for m in re.finditer(r"([^{}]+)\{([^{}]*)\}", css)]
        self.assertIn("overflow:hidden", next(body for sel, body in rules if sel == ".stepper"))
        for target in ('.stepper > input:not([type="checkbox"]):not([type="radio"]):focus-visible', ".stepper > .step:focus-visible"):
            with self.subTest(seletor=target):
                body = next(body for sel, body in rules if target in [x.strip() for x in sel.split(",")])
                self.assertRegex(body, r"outline\s*:\s*3px solid var\(--focus\)")
                self.assertRegex(body, r"outline-offset\s*:\s*-")

    def test_quantity_stepper_cart_button_and_more_than_three_units(self):
        page = self.guest.get("/loja/biblia-nfc").get_data(as_text=True)
        self.assertIn('id="qty"', page)
        self.assertIn("lote", page.lower())                      # caminho para compra em quantidade
        self.add(self.guest, 6)
        cart = self.guest.get("/loja/carrinho").get_data(as_text=True)
        self.assertIn('name="qty_biblia-nfc" value="6"', cart)
        self.assertIn("cart-fab", self.guest.get("/loja").get_data(as_text=True))       # botão fixo do carrinho
        self.assertNotIn("cart-fab", cart)                                              # e some na própria página do carrinho
        home = self.guest.get("/").get_data(as_text=True)
        self.assertIn('class="theme-toggle cart-launch"', home)                        # fora da loja, a sacola fica no cabeçalho
        self.assertIn('<span class="cart-badge">6</span>', home)
        self.assertNotIn("cart-fab", home)                                              # sem botão flutuante por cima do versículo
        removed = self.post(self.guest, "/loja/carrinho/atualizar", remove="biblia-nfc")
        self.assertIn(removed.status_code, (302, 303))
        self.assertNotIn('name="qty_biblia-nfc"', self.guest.get("/loja/carrinho").get_data(as_text=True))
        self.assertNotIn("cart-launch", self.guest.get("/").get_data(as_text=True))     # carrinho vazio: nada no cabeçalho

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
        buyer = self.client_for(3)
        self.add(buyer, 1)
        self.checkout(buyer, method="pix")
        order_id = self.query("SELECT id FROM shop_orders")[0][0]
        self.assertEqual(self.post(buyer, f"/loja/pedido/{order_id}/avaliar", rating=5, body="Muito bonito!!").status_code, 404)
        self.post(self.owner, f"/ademir/loja/pedidos/{order_id}", action="pago")
        self.post(self.owner, f"/ademir/loja/pedidos/{order_id}", action="enviar", carrier="Correios", tracking="AA1")
        self.post(buyer, f"/loja/pedido/{order_id}/avaliar", rating=5, body="Muito bonito, chegou rápido!")
        self.assertNotIn("compra verificada", buyer.get("/loja/biblia-nfc").get_data(as_text=True))
        review_id = self.query("SELECT id FROM shop_reviews")[0][0]
        self.post(self.owner, "/ademir/loja/avaliacoes", id=review_id, action="aprovar")
        self.assertIn("compra verificada", buyer.get("/loja/biblia-nfc").get_data(as_text=True))


    def product_ld(self):
        import re
        page = self.guest.get("/loja/biblia-nfc").get_data(as_text=True)
        tag = re.search(r'<script type="application/ld\+json"([^>]*)>(.*?)</script>', page, re.S)
        self.assertIn('nonce="', tag.group(1))
        return json.loads(tag.group(2))

    def test_product_data_for_google_has_photo_address_and_real_reviews_only(self):
        # Sem foto o Google não mostra o produto nas listas de compras; sem endereço ele não liga a oferta à página.
        data = self.product_ld()
        self.assertEqual(data["@type"], "Product")
        self.assertTrue(data["image"] and all(src.startswith("http://127.0.0.1:5050/") for src in data["image"]), data["image"])
        self.assertEqual(data["url"], "http://127.0.0.1:5050/loja/biblia-nfc")
        self.assertEqual(data["offers"]["url"], data["url"])
        self.assertEqual(data["offers"]["price"], "49.90")
        self.assertNotIn("aggregateRating", data)                      # nenhuma avaliação aprovada: nenhuma estrela
        buyer = self.client_for(3)                                     # comprar exige conta
        self.add(buyer, 1)
        self.checkout(buyer, method="pix")
        order_id = self.query("SELECT id FROM shop_orders")[0][0]
        self.post(self.owner, f"/ademir/loja/pedidos/{order_id}", action="pago")
        self.post(self.owner, f"/ademir/loja/pedidos/{order_id}", action="enviar", carrier="Correios", tracking="AA1")
        self.post(buyer, f"/loja/pedido/{order_id}/avaliar", rating=4, body="Bonito </script><b>e útil</b>")
        self.assertNotIn("aggregateRating", self.product_ld())          # pendente de aprovação não conta
        review_id = self.query("SELECT id FROM shop_reviews")[0][0]
        self.post(self.owner, "/ademir/loja/avaliacoes", id=review_id, action="aprovar")
        data = self.product_ld()
        self.assertEqual(data["aggregateRating"]["ratingValue"], 4)
        self.assertEqual(data["aggregateRating"]["reviewCount"], 1)
        self.assertEqual(data["review"][0]["reviewRating"]["ratingValue"], 4)
        self.assertEqual(data["review"][0]["reviewBody"], "Bonito </script><b>e útil</b>")   # texto escapado, não fecha o script

    def test_review_of_a_product_removed_from_the_shop_is_explained(self):
        buyer = self.client_for(3)
        self.add(buyer, 1)
        self.checkout(buyer, method="pix")
        order_id = self.query("SELECT id FROM shop_orders")[0][0]
        self.post(self.owner, f"/ademir/loja/pedidos/{order_id}", action="pago")
        self.post(self.owner, f"/ademir/loja/pedidos/{order_id}", action="enviar", carrier="Correios", tracking="AA1")
        with self.app.app_context():
            with get_db() as db:
                db.execute("DELETE FROM shop_products")
        response = self.post(buyer, f"/loja/pedido/{order_id}/avaliar", rating=5, body="Muito bonito, chegou rápido!")
        self.assertEqual(response.status_code, 303)
        self.assertEqual(self.query("SELECT count(*) FROM shop_reviews"), [(0,)])

    def test_cep_cache_stays_bounded(self):
        import shop
        reply = type("R", (), {"status_code": 200, "json": lambda self: {"logradouro": "Rua", "bairro": "B", "localidade": "C", "uf": "SP"}})()
        saved = dict(shop._cep_cache)
        try:
            shop._cep_cache.clear()
            shop._cep_cache.update({f"{n:08d}": (time.time(), {}) for n in range(5000)})
            with patch("shop.requests.get", return_value=reply):
                self.assertEqual(shop.lookup_cep("99999-999")["city"], "C")
            self.assertLessEqual(len(shop._cep_cache), 5000)
            self.assertIn("99999999", shop._cep_cache)
        finally:
            shop._cep_cache.clear()
            shop._cep_cache.update(saved)

    def test_shop_coupon_and_affiliate_commission(self):
        buyer = self.client_for(3)
        self.post(self.partner, "/afiliados", accept="on")
        code = self.query("SELECT code FROM affiliates")[0][0]
        buyer.get(f"/r/{code}")
        self.add(buyer, 1)
        self.post(buyer, "/loja/carrinho/cupom", code=code)
        self.checkout(buyer, method="pix")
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

    ENV = {"WHATSAPP_TOKEN": "tok-secreto", "WHATSAPP_PHONE_ID": "1234567890", "WHATSAPP_TO": "5511999990000"}

    def test_alerts_go_to_every_administrator_listed(self):
        import notify
        class Reply:
            status_code = 200
            def json(self): return {}
        many = dict(self.ENV, WHATSAPP_TO="5511999990000, 5521988887777,5511999990000")
        with patch.dict("os.environ", many), patch("notify.requests.post", return_value=Reply()) as post:
            self.assertEqual(notify.recipients(), ["5511999990000", "5521988887777"])      # sem repetir
            self.assertEqual(notify.send_now("oi"), (True, ""))
            self.assertEqual([c.kwargs["json"]["to"] for c in post.call_args_list], ["5511999990000", "5521988887777"])
        with patch.dict("os.environ", dict(self.ENV, WHATSAPP_TO="5511999990000,abc")):
            self.assertFalse(notify.configured())                                             # número errado: o painel acusa

    def test_nothing_is_queued_or_sent_when_whatsapp_is_not_configured(self):
        import notify
        with patch.dict("os.environ", {k: "" for k in self.ENV}):
            self.assertFalse(notify.configured())
            self.add(self.guest, 1)
            with self.app.app_context():
                self.assertFalse(notify.queue(get_db(), "x", "y"))
                self.assertEqual(notify.flush(get_db()), 0)
            self.assertEqual(self.owner.get("/ademir/notificacoes").status_code, 200)
            self.assertIn("Ainda não configurado", self.owner.get("/ademir/notificacoes").get_data(as_text=True))

    def test_paid_order_is_queued_with_the_payment_and_flushed_to_the_cloud_api(self):
        import notify, shop
        class Reply:
            status_code = 200
            def json(self): return {}
        with patch.dict("os.environ", self.ENV), patch("notify.requests.post", return_value=Reply()) as post:
            with self.app.app_context():
                db = get_db()
                with db:
                    db.execute("""INSERT INTO shop_orders(id,number,email,name,items,subtotal,total,status,created,city,uf,livemode)
                                  VALUES('o1',101,'a@b.c','Ana','[{"slug":"biblia-nfc","name":"Bíblia NFC","qty":1,"unit":2990,"pack":1}]',2990,2990,'pending',1,'São Paulo','SP',0)""")
                    shop.mark_paid(db, "o1", 5)
                rows = db.execute("SELECT kind,text,sent_at FROM notify_outbox").fetchall()
                self.assertEqual([r["kind"] for r in rows], ["pedido_pago"])
                self.assertIn("#101", rows[0]["text"])
                self.assertIn("R$ 29,90", rows[0]["text"])
                self.assertEqual(notify.flush(db), 1)
                self.assertIsNotNone(db.execute("SELECT sent_at FROM notify_outbox").fetchone()[0])
                self.assertEqual(notify.flush(db), 0)                      # cada aviso sai uma vez só
        url = post.call_args.args[0]
        self.assertTrue(url.endswith("/1234567890/messages"))
        self.assertEqual(post.call_args.kwargs["json"]["to"], "5511999990000")
        self.assertEqual(post.call_args.kwargs["json"]["type"], "text")
        self.assertEqual(post.call_args.kwargs["headers"]["Authorization"], "Bearer tok-secreto")

    def test_failure_keeps_the_message_and_never_leaks_the_token(self):
        import notify
        class Bad:
            status_code = 401
            def json(self): return {"error": {"message": "Invalid OAuth access token"}}
        with patch.dict("os.environ", self.ENV), patch("notify.requests.post", return_value=Bad()):
            with self.app.app_context():
                db = get_db()
                with db:
                    notify.queue(db, "teste", "oi")
                self.assertEqual(notify.flush(db), 0)
                row = db.execute("SELECT sent_at,tries,last_error FROM notify_outbox").fetchone()
                self.assertEqual((row["sent_at"], row["tries"]), (None, 1))
                self.assertNotIn("tok-secreto", row["last_error"])
            page = self.owner.get("/ademir/notificacoes").get_data(as_text=True)
            self.assertNotIn("tok-secreto", page)
            self.assertIn("na fila", page)

    def test_admin_test_report_and_template_mode(self):
        import notify
        class Ok:
            status_code = 200
            def json(self): return {}
        env = {**self.ENV, "WHATSAPP_TEMPLATE": "aviso_site"}
        with patch.dict("os.environ", env), patch("notify.requests.post", return_value=Ok()) as post:
            self.assertIn(self.post(self.owner, "/ademir/notificacoes", action="relatorio").status_code, (302, 303))
        body = post.call_args.kwargs["json"]
        self.assertEqual(body["type"], "template")
        self.assertEqual(body["template"]["name"], "aviso_site")
        self.assertIn("Pedidos pagos hoje", body["template"]["components"][0]["parameters"][0]["text"])
        self.assertNotEqual(self.post(self.guest, "/ademir/notificacoes", action="teste").status_code, 200)   # só o dono entra
        self.assertNotEqual(self.guest.get("/ademir/notificacoes").status_code, 200)

    # ── Checkout com CPF, reembolso e contestação vindos da Stripe e lembrete de carrinho ──

    def pay(self, qty=2):
        buyer = self.client_for(3)
        self.add(buyer, qty)
        self.checkout(buyer)
        order_id = self.query("SELECT id FROM shop_orders ORDER BY created DESC LIMIT 1")[0][0]
        obj = {"id": "cs_test_1", "payment_status": "paid", "metadata": {"shop_order": order_id}}
        self.assertEqual(self.webhook("evt_pago_" + order_id, "checkout.session.completed", obj), 204)
        return order_id

    def test_document_check_digits(self):
        import shop
        self.assertTrue(shop.valid_document("52998224725"))
        self.assertFalse(shop.valid_document("52998224724"))
        self.assertTrue(shop.valid_document("11222333000181"))
        self.assertFalse(shop.valid_document("11222333000182"))
        self.assertFalse(shop.valid_document("11111111111"))
        self.assertFalse(shop.valid_document("123"))
        # CNPJ alfanumérico, exemplo publicado pela Receita Federal.
        self.assertTrue(shop.valid_document("12.ABC.345/01DE-35"))
        self.assertFalse(shop.valid_document("12.ABC.345/01DE-36"))

    def test_wrong_document_keeps_the_form_and_saves_digits_only(self):
        buyer = self.client_for(3)
        self.add(buyer, 1)
        bad = self.checkout(buyer, document="529.982.247-24")
        self.assertEqual(bad.status_code, 422)
        self.assertIn("err-document", bad.get_data(as_text=True))
        self.assertEqual(self.query("SELECT count(*) FROM shop_orders"), [(0,)])
        self.assertEqual(self.checkout(buyer, document="529.982.247-25").status_code, 303)
        self.assertEqual(self.query("SELECT document FROM shop_orders"), [("52998224725",)])

    def test_refund_and_dispute_made_in_stripe_reach_the_order(self):
        order_id = self.pay(2)
        total = self.query("SELECT total FROM shop_orders")[0][0]
        self.assertEqual(self.query("SELECT stock FROM shop_products"), [(23,)])

        refunded = {"cents": 0}

        def stripe_with_intent(path, fields=None, **kwargs):
            if path == "payment_intents/pi_loja":
                return {"id": "pi_loja", "metadata": {"shop_order": order_id}}
            if path == "charges/ch_loja":
                return {"id": "ch_loja", "amount_refunded": refunded["cents"]}
            raise AssertionError("consulta inesperada: " + path)
        self.stripe.side_effect = stripe_with_intent
        dispute = {"id": "dp_1", "amount": total, "currency": "brl", "charge": "ch_loja", "payment_intent": "pi_loja",
                   "status": "needs_response", "balance_transactions": []}
        self.assertEqual(self.webhook("evt_disputa", "charge.dispute.funds_withdrawn", dispute), 204)
        self.assertIn("Contestação aberta", self.query("SELECT notes FROM shop_orders")[0][0])
        # Um reembolso parcial avisa, mas o pedido continua valendo.
        partial = {"id": "re_1", "amount": 1000, "currency": "brl", "status": "succeeded",
                   "charge": "ch_loja", "payment_intent": "pi_loja"}
        refunded["cents"] = 1000
        self.assertEqual(self.webhook("evt_parcial", "refund.created", partial), 204)
        self.assertEqual(self.query("SELECT status FROM shop_orders"), [("paid",)])
        # Um reembolso integral feito no painel da Stripe chega ao pedido e devolve o estoque.
        pending = {"id": "re_2", "amount": total, "currency": "brl", "status": "pending",
                   "charge": "ch_loja", "payment_intent": "pi_loja"}
        self.assertEqual(self.webhook("evt_pendente", "refund.created", pending), 204)
        self.assertEqual(self.query("SELECT status FROM shop_orders"), [("paid",)])
        refunded["cents"] = 1000 + total
        self.assertEqual(self.webhook("evt_integral", "refund.updated", dict(pending, status="succeeded")), 204)
        self.assertEqual(self.query("SELECT status FROM shop_orders"), [("refunded",)])
        self.assertEqual(self.query("SELECT stock FROM shop_products"), [(25,)])
        # A repetição não devolve o estoque duas vezes.
        self.assertEqual(self.webhook("evt_integral_2", "refund.updated", dict(pending, status="succeeded")), 204)
        self.assertEqual(self.query("SELECT stock FROM shop_products"), [(25,)])

    def test_partial_refunds_that_add_up_to_the_total_refund_the_order(self):
        order_id = self.pay(1)
        total = self.query("SELECT total FROM shop_orders")[0][0]
        refunded = {"cents": 0}

        def stripe_with_intent(path, fields=None, **kwargs):
            if path == "payment_intents/pi_loja":
                return {"id": "pi_loja", "metadata": {"shop_order": order_id}}
            if path == "charges/ch_loja":
                return {"id": "ch_loja", "amount_refunded": refunded["cents"]}
            raise AssertionError("consulta inesperada: " + path)
        self.stripe.side_effect = stripe_with_intent
        first, second = 2000, total - 2000
        for event_id, refund_id, value in (("evt_a", "re_a", first), ("evt_b", "re_b", second)):
            refunded["cents"] += value
            self.assertEqual(self.webhook(event_id, "refund.created", {
                "id": refund_id, "amount": value, "currency": "brl", "status": "succeeded",
                "charge": "ch_loja", "payment_intent": "pi_loja"}), 204)
        self.assertEqual(self.query("SELECT status FROM shop_orders"), [("refunded",)])
        self.assertEqual(self.query("SELECT stock FROM shop_products"), [(25,)])

    def test_partial_refund_is_told_to_the_owner_once_even_when_stripe_updates_it(self):
        order_id = self.pay(1)

        def stripe_with_intent(path, fields=None, **kwargs):
            if path == "payment_intents/pi_loja":
                return {"id": "pi_loja", "metadata": {"shop_order": order_id}}
            if path == "charges/ch_loja":
                return {"id": "ch_loja", "amount_refunded": 1000}
            raise AssertionError("consulta inesperada: " + path)
        self.stripe.side_effect = stripe_with_intent
        refund = {"id": "re_parcial", "amount": 1000, "currency": "brl", "status": "succeeded",
                  "charge": "ch_loja", "payment_intent": "pi_loja"}
        with patch.dict("os.environ", self.ENV), patch("notify.requests.post", return_value=type("Reply", (), {"status_code": 200, "json": lambda self: {}})()):
            self.assertEqual(self.webhook("evt_p1", "refund.created", refund), 204)
            # A Stripe acrescenta o número do estorno e manda refund.updated do mesmo reembolso.
            self.assertEqual(self.webhook("evt_p2", "refund.updated", dict(refund, destination_details={"card": {"reference": "123"}})), 204)
            other = dict(refund, id="re_parcial_2", amount=500)
            self.assertEqual(self.webhook("evt_p3", "refund.created", other), 204)
        notices = self.query("SELECT text FROM notify_outbox WHERE kind='pedido_reembolsado'")
        self.assertEqual(len(notices), 2)
        self.assertIn("R$ 10,00", notices[0][0])
        self.assertIn("R$ 5,00", notices[1][0])
        self.assertNotEqual(self.query("SELECT status FROM shop_orders"), [("refunded",)])

    def test_refund_that_arrives_before_the_payment_is_redelivered(self):
        buyer = self.client_for(3)
        self.add(buyer, 1)
        self.checkout(buyer)
        order_id = self.query("SELECT id FROM shop_orders")[0][0]
        total = self.query("SELECT total FROM shop_orders")[0][0]

        def stripe_with_intent(path, fields=None, **kwargs):
            if path == "payment_intents/pi_loja":
                return {"id": "pi_loja", "metadata": {"shop_order": order_id}}
            if path == "charges/ch_loja":
                return {"id": "ch_loja", "amount_refunded": total}
            raise AssertionError("consulta inesperada: " + path)
        self.stripe.side_effect = stripe_with_intent
        refund = {"id": "re_cedo", "amount": total, "currency": "brl", "status": "succeeded",
                  "charge": "ch_loja", "payment_intent": "pi_loja"}
        # Antes da confirmação, a Stripe recebe 503 e reenvia depois.
        self.assertEqual(self.webhook("evt_cedo", "refund.created", refund), 503)
        self.assertEqual(self.query("SELECT status FROM shop_orders"), [("pending",)])
        paid = {"id": "cs_test_1", "payment_status": "paid", "metadata": {"shop_order": order_id}}
        self.assertEqual(self.webhook("evt_pago", "checkout.session.completed", paid), 204)
        self.assertEqual(self.webhook("evt_cedo", "refund.created", refund), 204)
        self.assertEqual(self.query("SELECT status FROM shop_orders"), [("refunded",)])
        self.assertEqual(self.query("SELECT stock FROM shop_products"), [(25,)])

    def test_reminder_reaches_checkouts_that_stripe_expired_and_brings_the_cart_back(self):
        buyer = self.client_for(3)
        import shop
        self.add(buyer, 1)
        self.checkout(buyer)
        order_id = self.query("SELECT id FROM shop_orders")[0][0]
        expired = {"id": "cs_test_1", "payment_status": "unpaid", "metadata": {"shop_order": order_id}}
        self.assertEqual(self.webhook("evt_expirou", "checkout.session.expired", expired), 204)
        self.assertEqual(self.query("SELECT status FROM shop_orders"), [("cancelled",)])
        with self.app.app_context():
            db = get_db()
            with db:
                db.execute("UPDATE shop_orders SET created=created-7200")
        mails = []
        with patch("shop._send_mail", side_effect=lambda to, subject, text: mails.append((to, subject, text)) or True):
            with self.app.test_request_context():
                self.assertEqual(shop.remind_abandoned(), 1)
                self.assertEqual(shop.remind_abandoned(), 0)        # um lembrete só
        self.assertIn("ficou no carrinho", mails[0][1])
        self.assertIn(f"/loja/pedido/{order_id}/retomar", mails[0][2])
        fresh = self.app.test_client()
        back = fresh.get(f"/loja/pedido/{order_id}/retomar")
        self.assertEqual(back.status_code, 303)
        self.assertTrue(back.headers["Location"].endswith("/loja/carrinho"))
        with fresh.session_transaction() as saved:
            self.assertEqual(saved["cart"], {"biblia-nfc": 1})

    def test_owner_cancellation_gets_no_reminder(self):
        buyer = self.client_for(3)
        import shop
        self.add(buyer, 1)
        self.checkout(buyer)
        order_id = self.query("SELECT id FROM shop_orders")[0][0]
        self.post(self.owner, f"/ademir/loja/pedidos/{order_id}", action="cancelar")
        with self.app.app_context():
            db = get_db()
            with db:
                db.execute("UPDATE shop_orders SET created=created-7200")
        with patch("shop._send_mail", return_value=True) as mail:
            with self.app.test_request_context():
                self.assertEqual(shop.remind_abandoned(), 0)
        mail.assert_not_called()

    # ── Reserva de estoque e cupom no "Pagar agora" e no pagamento atrasado ──
    def make_coupon(self, code="UMAVEZ", max_uses=1):
        with self.app.app_context():
            db = get_db()
            with db:
                db.execute("""INSERT INTO coupons(code,percent_off,duration,max_uses,created_day,scope)
                              VALUES(?,10,'once',?,'2026-12-01','loja')""", (code, max_uses))
        return code

    def age_orders(self, seconds=3600):
        with self.app.app_context():
            db = get_db()
            with db:
                db.execute("UPDATE shop_orders SET created=created-?", (seconds,))

    def test_pay_again_after_the_hold_expired_checks_stock_first(self):
        buyer = self.client_for(3)
        self.add(buyer, 2)
        self.checkout(buyer)
        order_id = self.query("SELECT id FROM shop_orders")[0][0]
        self.age_orders()                                  # a reserva de 35 minutos venceu
        with self.app.app_context():
            db = get_db()
            with db:
                db.execute("UPDATE shop_products SET stock=1")
        self.stripe_calls.clear()
        reply = self.post(buyer, f"/loja/pedido/{order_id}/pagar")
        self.assertTrue(reply.headers["Location"].endswith(f"/loja/pedido/{order_id}"))
        self.assertNotIn("checkout/sessions", [path for path, _ in self.stripe_calls])
        page = buyer.get(f"/loja/pedido/{order_id}").get_data(as_text=True)
        self.assertIn("Não deu para pagar este pedido agora", page)
        with self.app.app_context():
            db = get_db()
            with db:
                db.execute("UPDATE shop_products SET stock=25")
        reply = self.post(buyer, f"/loja/pedido/{order_id}/pagar")
        self.assertEqual(reply.headers["Location"], "https://checkout.stripe.test/cs_test_1")
        self.assertIsNotNone(self.query("SELECT reserved_at FROM shop_orders")[0][0])   # a reserva foi renovada

    def test_late_payment_without_stock_warns_the_owner(self):
        buyer = self.client_for(3)
        self.add(buyer, 2)
        self.checkout(buyer)
        order_id = self.query("SELECT id FROM shop_orders")[0][0]
        with self.app.app_context():
            db = get_db()
            with db:
                db.execute("UPDATE shop_products SET stock=1")
        obj = {"id": "cs_test_1", "payment_status": "paid", "metadata": {"shop_order": order_id}}
        self.assertEqual(self.webhook("evt_tarde", "checkout.session.completed", obj), 204)
        self.assertEqual(self.query("SELECT status FROM shop_orders"), [("paid",)])     # o dinheiro entrou: o pedido vale
        self.assertEqual(self.query("SELECT stock FROM shop_products"), [(0,)])
        self.assertIn("Estoque insuficiente", self.query("SELECT internal_note FROM shop_orders")[0][0])

    def test_single_use_coupon_cannot_be_held_twice_by_the_same_email(self):
        buyer = self.client_for(3)
        code = self.make_coupon()
        self.add(buyer, 1)
        self.post(buyer, "/loja/carrinho/cupom", code=code)
        self.checkout(buyer)
        with self.app.app_context():                        # pedido antigo de PIX manual: segura o cupom e não é cancelado sozinho
            db = get_db()
            with db:
                db.execute("UPDATE shop_orders SET status='awaiting_pix', method='pix'")
        self.add(buyer, 1)
        self.post(buyer, "/loja/carrinho/cupom", code=code)
        page = self.checkout(buyer).get_data(as_text=True)
        self.assertIn("reservado num pedido em aberto com este e-mail", page)
        self.assertEqual(self.query("SELECT count(*) FROM shop_orders"), [(1,)])

    def test_redoing_the_order_with_a_single_use_coupon_releases_the_old_one(self):
        buyer = self.client_for(3)
        code = self.make_coupon()
        self.add(buyer, 1)
        self.post(buyer, "/loja/carrinho/cupom", code=code)
        self.checkout(buyer)
        first = self.query("SELECT id FROM shop_orders")[0][0]
        self.stripe_calls.clear()
        self.checkout(buyer)                           # voltou do pagamento e finalizou de novo
        rows = dict(self.query("SELECT id,status FROM shop_orders"))
        self.assertEqual(rows.pop(first), "cancelled")
        self.assertEqual(list(rows.values()), ["pending"])
        self.assertIn("checkout/sessions/cs_test_1/expire", [path for path, _ in self.stripe_calls])
        # A sessão antiga ainda foi paga: o pedido volta a valer, mas o dono fica sabendo do cupom usado a mais.
        new = next(iter(rows))
        for event, order_id in (("evt_a", first), ("evt_b", new)):
            obj = {"id": "cs_test_1", "payment_status": "paid", "metadata": {"shop_order": order_id}}
            self.assertEqual(self.webhook(event, "checkout.session.completed", obj), 204)
        notes = [note for (note,) in self.query("SELECT internal_note FROM shop_orders ORDER BY created")]
        self.assertTrue(any("usado além do limite" in note for note in notes))

    def test_another_browser_with_the_same_email_cannot_cancel_a_pending_order(self):
        buyer = self.client_for(3)
        code = self.make_coupon()
        self.add(buyer, 1)
        self.post(buyer, "/loja/carrinho/cupom", code=code)
        self.checkout(buyer)
        first = self.query("SELECT id FROM shop_orders")[0][0]
        stranger = self.client_for(1)            # outra pessoa que só sabe o e-mail e o cupom
        self.add(stranger, 1)
        self.post(stranger, "/loja/carrinho/cupom", code=code)
        self.stripe_calls.clear()
        page = self.checkout(stranger).get_data(as_text=True)
        self.assertEqual(self.query("SELECT id,status FROM shop_orders"), [(first, "pending")])
        self.assertNotIn("checkout/sessions/cs_test_1/expire", [path for path, _ in self.stripe_calls])
        self.assertIn("reservado num pedido em aberto", page)

    def test_limited_coupon_is_once_per_email(self):
        buyer = self.client_for(3)
        code = self.make_coupon(max_uses=5)
        self.add(buyer, 1)
        self.post(buyer, "/loja/carrinho/cupom", code=code)
        self.checkout(buyer)
        order_id = self.query("SELECT id FROM shop_orders")[0][0]
        obj = {"id": "cs_test_1", "payment_status": "paid", "metadata": {"shop_order": order_id}}
        self.webhook("evt_c", "checkout.session.completed", obj)
        other = self.client_for(1)
        self.add(other, 1)
        self.post(other, "/loja/carrinho/cupom", code=code)
        page = self.checkout(other).get_data(as_text=True)    # outro aparelho, mesmo e-mail
        self.assertIn("vale uma vez por pessoa", page)
        self.add(other, 1)
        self.checkout(other, email="outra@example.invalid")
        self.assertEqual(self.query("SELECT count(*) FROM shop_orders WHERE lower(email)='outra@example.invalid'"), [(1,)])
