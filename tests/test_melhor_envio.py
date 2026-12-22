"""Melhor Envio: cotação no checkout, etiqueta, rastreio e webhook, tudo com a API simulada."""
import hashlib
import hmac
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import melhor_envio
import shop
from app import create_app
from core import get_db

ADDRESS = dict(name="Joana Silva", email="joana@example.invalid", phone="11999990000", cep="01001-000", uf="SP",
               street="Praça da Sé", street_no="1", district="Sé", city="São Paulo", method="pix",
               document="529.982.247-25")

QUOTE = [
    {"id": 2, "name": "SEDEX", "price": "35.90", "custom_price": "35.90", "custom_delivery_range": {"min": 1, "max": 2},
     "company": {"name": "Correios"}},
    {"id": 1, "name": "PAC", "price": "21.50", "custom_price": "21.50", "custom_delivery_range": {"min": 4, "max": 6},
     "company": {"name": "Correios"}},
    {"id": 3, "name": ".Package", "price": "18.00", "custom_price": "18.00", "custom_delivery_time": 5,
     "company": {"name": "Jadlog"}},
    {"id": 9, "name": "Quebrado", "error": "Serviço indisponível", "company": {"name": "X"}},
]


class Response:
    def __init__(self, data, status=200):
        self.data, self.status_code = data, status

    def json(self):
        return self.data


class MelhorEnvioTest(TestCase):
    def setUp(self):
        self.enterContext(patch("shop._stripe_ready", return_value=True))        # o pagamento é só Stripe: nos testes ela é simulada
        self.enterContext(patch("shop._start_stripe", side_effect=lambda order_id: __import__("flask").redirect(f"/loja/pedido/{order_id}", code=303)))
        melhor_envio.clear_cache()
        directory = self.enterContext(TemporaryDirectory())
        self.app = create_app(dict(TESTING=True, SECRET_KEY="somente-no-teste", DATABASE=Path(directory) / "t.sqlite3",
                                   STRIPE_SECRET_KEY="sk_test_exemplo", PUBLIC_BASE_URL="http://127.0.0.1:5050",
                                   OWNER_GOOGLE_SUB="dono", MELHOR_ENVIO_TOKEN="token-de-teste",
                                   MELHOR_ENVIO_WEBHOOK_SECRET="segredo-me"))
        with self.app.app_context():
            db = get_db()
            with db:
                db.execute("INSERT INTO users(google_sub,email,name,phone_e164) VALUES('dono','dono@example.invalid','Dono','+5511987654321')")
                db.execute("INSERT INTO users(google_sub,email,name,phone_e164) VALUES('comprador','c@example.invalid','Cliente','+5511987654321')")
        self.owner = self.client_for(1)
        self.guest = self.app.test_client()
        self.calls = []
        self.fail = None

        def fake_request(method, url, json=None, headers=None, timeout=None):
            self.calls.append((method, url, json, headers))
            if self.fail:
                return Response({"message": "ruim"}, self.fail)
            if url.endswith("/shipment/calculate"):
                return Response(QUOTE)
            if url.endswith("/me/cart"):
                return Response({"id": "9a0f-etiqueta", "price": 19.4})
            if url.endswith("/shipment/checkout") or url.endswith("/shipment/generate"):
                return Response({"ok": True})
            if url.endswith("/shipment/print"):
                return Response({"url": "https://sandbox.melhorenvio.com.br/imprimir/abc"})
            if url.endswith("/shipment/tracking"):
                return Response({"9a0f-etiqueta": {"status": "posted", "tracking": "ab123456789br"}})
            return Response({}, 404)
        self.enterContext(patch("melhor_envio.requests.request", side_effect=fake_request))
        self.setup_shop()

    def setup_shop(self):
        form = dict(me_enabled="on", me_insure="on", me_origin_cep="01310-100", me_extra_cents="0", me_services="",
                    me_width_cm="11", me_height_cm="3", me_length_cm="16", me_weight_g="120",
                    me_from_name="Loja Teste", me_from_document="123.456.789-09", me_from_phone="(11) 99999-0000",
                    me_from_email="loja@example.invalid", me_from_street="Rua A", me_from_number="10",
                    me_from_district="Centro", me_from_city="São Paulo", me_from_uf="SP", free_shipping_cents="0")
        response = self.post(self.owner, "/ademir/loja/configuracao", **form)
        self.assertEqual(response.status_code, 303)

    def client_for(self, user_id):
        client = self.app.test_client()
        with client.session_transaction() as s:
            s["user_id"] = user_id
            s["_csrf"] = f"csrf-{user_id}"
        return client

    def post(self, client, path, **fields):
        with client.session_transaction() as s:
            s.setdefault("_csrf", "csrf-guest")
            fields["csrf_token"] = s["_csrf"]
        return client.post(path, data=fields)

    def query(self, sql, *args):
        with self.app.app_context():
            return [tuple(r) for r in get_db().execute(sql, args)]

    def test_options_sorted_with_totals(self):
        self.post(self.guest, "/loja/carrinho/adicionar", slug="biblia-nfc", qty=1)
        data = self.guest.get("/loja/frete/opcoes?cep=01001-000").get_json()
        self.assertTrue(data["enabled"])
        self.assertEqual([o["service"] for o in data["options"]], [3, 1, 2])   # a opção com erro some
        first = data["options"][0]
        self.assertEqual(first["ship"], 1800)
        self.assertEqual(first["total"], 4990 + 1800)
        method, url, body, headers = self.calls[0]
        self.assertTrue(url.startswith("https://sandbox.melhorenvio.com.br"))
        self.assertEqual(headers["Authorization"], "Bearer token-de-teste")
        self.assertIn("bibliadebolso", headers["User-Agent"])
        self.assertEqual(body["from"]["postal_code"], "01310100")
        self.assertEqual(body["to"]["postal_code"], "01001000")
        self.assertEqual(body["products"][0]["weight"], 0.12)

    def test_quote_is_cached(self):
        self.post(self.guest, "/loja/carrinho/adicionar", slug="biblia-nfc", qty=1)
        self.guest.get("/loja/frete/opcoes?cep=01001000")
        self.guest.get("/loja/frete/opcoes?cep=01001000")
        self.assertEqual(len([c for c in self.calls if c[1].endswith("/calculate")]), 1)

    def test_api_down_falls_back(self):
        buyer = self.client_for(2)
        self.post(buyer, "/loja/carrinho/adicionar", slug="biblia-nfc", qty=1)
        self.fail = 500
        response = buyer.get("/loja/frete/opcoes?cep=01001000")
        self.assertEqual(response.status_code, 503)
        self.assertTrue(response.get_json()["fallback"])
        # o checkout segue com a tabela por estado
        response = self.post(buyer, "/loja/finalizar", **ADDRESS)
        self.assertEqual(response.status_code, 303)
        self.assertEqual(self.query("SELECT me_service,carrier FROM shop_orders")[0], (0, ""))

    def test_checkout_requires_and_trusts_server_price(self):
        buyer = self.client_for(2)
        self.post(buyer, "/loja/carrinho/adicionar", slug="biblia-nfc", qty=1)
        response = self.post(buyer, "/loja/finalizar", **ADDRESS)       # sem escolher
        self.assertEqual(response.status_code, 422)
        self.assertIn("err-me_service", response.get_data(as_text=True))
        self.assertEqual(self.query("SELECT count(*) FROM shop_orders")[0][0], 0)
        response = self.post(buyer, "/loja/finalizar", me_service="999", **ADDRESS)
        self.assertEqual(self.query("SELECT count(*) FROM shop_orders")[0][0], 0)
        response = self.post(buyer, "/loja/finalizar", me_service="1", **ADDRESS)
        self.assertEqual(self.query("SELECT count(*) FROM shop_orders")[0][0], 1)
        shipping, service, carrier = self.query("SELECT shipping,me_service,carrier FROM shop_orders")[0]
        self.assertEqual((shipping, service), (2150, 1))
        self.assertEqual(carrier, "Correios PAC")

    def test_label_flow_and_tracking(self):
        buyer = self.client_for(2)
        self.post(buyer, "/loja/carrinho/adicionar", slug="biblia-nfc", qty=1)
        self.post(buyer, "/loja/finalizar", me_service="1", **ADDRESS)
        order_id = self.query("SELECT id FROM shop_orders")[0][0]
        path = f"/ademir/loja/pedidos/{order_id}"
        self.post(self.owner, path, action="pago")
        # Pedidos antigos, de antes do CPF no checkout, podem não ter documento:
        # sem ele a compra da etiqueta não acontece e o dono informa no painel.
        with self.app.app_context():
            db = get_db()
            with db:
                db.execute("UPDATE shop_orders SET document=''")
        self.post(self.owner, path, action="me_comprar")
        self.assertEqual(self.query("SELECT me_label_id FROM shop_orders")[0][0], "")
        self.post(self.owner, path, action="me_comprar", document="529.982.247-25")
        label, cost = self.query("SELECT me_label_id,me_cost_cents FROM shop_orders")[0]
        self.assertEqual((label, cost), ("9a0f-etiqueta", 1940))
        cart = next(c for c in self.calls if c[1].endswith("/me/cart"))[2]
        self.assertEqual(cart["service"], 1)
        self.assertEqual(cart["to"]["document"], "52998224725")
        self.assertEqual(cart["from"]["document"], "12345678909")
        self.assertEqual(cart["options"]["insurance_value"], 49.9)
        self.assertEqual(cart["volumes"][0]["weight"], 0.12)
        page = self.owner.get(path)
        self.assertIn("Imprimir etiqueta", page.get_data(as_text=True))
        printed = self.post(self.owner, path, action="me_etiqueta")
        self.assertTrue(printed.headers["Location"].startswith("https://sandbox.melhorenvio.com.br/imprimir"))
        self.post(self.owner, path, action="me_rastrear")
        status, tracking = self.query("SELECT status,tracking FROM shop_orders")[0]
        self.assertEqual((status, tracking), ("shipped", "AB123456789BR"))
        self.assertIn("melhorrastreio.com.br/rastreio/AB123456789BR", self.owner.get(path).get_data(as_text=True))

    def test_webhook_signature_and_delivery(self):
        buyer = self.client_for(2)
        self.post(buyer, "/loja/carrinho/adicionar", slug="biblia-nfc", qty=1)
        self.post(buyer, "/loja/finalizar", me_service="1", **ADDRESS)
        order_id = self.query("SELECT id FROM shop_orders")[0][0]
        self.post(self.owner, f"/ademir/loja/pedidos/{order_id}", action="pago")
        with self.app.app_context():
            db = get_db()
            with db:
                db.execute("UPDATE shop_orders SET me_label_id='9a0f-etiqueta'")
        body = json.dumps({"event": "order.posted", "data": {"id": "9a0f-etiqueta", "tracking": "xx111yy"}}).encode()
        bad = self.guest.post("/loja/webhook/melhorenvio", data=body, headers={"X-ME-Signature": "errada"})
        self.assertEqual(bad.status_code, 401)
        sig = hmac.new(b"segredo-me", body, hashlib.sha256).hexdigest()
        ok = self.guest.post("/loja/webhook/melhorenvio", data=body, headers={"X-ME-Signature": sig},
                             content_type="application/json")
        self.assertEqual(ok.status_code, 200)
        self.assertEqual(self.query("SELECT status,tracking FROM shop_orders")[0], ("shipped", "XX111YY"))
        body = json.dumps({"event": "order.delivered", "data": {"id": "9a0f-etiqueta"}}).encode()
        sig = hmac.new(b"segredo-me", body, hashlib.sha256).hexdigest()
        self.guest.post("/loja/webhook/melhorenvio", data=body, headers={"X-ME-Signature": sig}, content_type="application/json")
        self.assertEqual(self.query("SELECT status FROM shop_orders")[0][0], "delivered")

    def test_webhook_accepts_base64_signature_and_the_app_secret(self):
        buyer = self.client_for(2)
        import base64
        self.post(buyer, "/loja/carrinho/adicionar", slug="biblia-nfc", qty=1)
        self.post(buyer, "/loja/finalizar", me_service="1", **ADDRESS)
        order_id = self.query("SELECT id FROM shop_orders")[0][0]
        self.post(self.owner, f"/ademir/loja/pedidos/{order_id}", action="pago")
        with self.app.app_context():
            db = get_db()
            with db:
                db.execute("UPDATE shop_orders SET me_label_id='b64-etiqueta'")
        body = json.dumps({"event": "order.posted", "data": {"id": "b64-etiqueta", "tracking": "zz9"}}).encode()
        sig = base64.b64encode(hmac.new(b"segredo-me", body, hashlib.sha256).digest()).decode()
        ok = self.guest.post("/loja/webhook/melhorenvio", data=body, headers={"X-ME-Signature": sig}, content_type="application/json")
        self.assertEqual(ok.status_code, 200)
        self.assertEqual(self.query("SELECT tracking FROM shop_orders")[0][0], "ZZ9")
        # também vale o segredo do aplicativo (client secret), sem variável extra
        self.app.config["MELHOR_ENVIO_CLIENT_SECRET"] = "segredo-do-app"
        with patch.dict("os.environ", {"MELHOR_ENVIO_WEBHOOK_SECRET": ""}):
            sig2 = base64.b64encode(hmac.new(b"segredo-do-app", body, hashlib.sha256).digest()).decode()
            with self.app.app_context():
                self.assertTrue(melhor_envio.valid_signature(body, sig2))
                self.assertFalse(melhor_envio.valid_signature(body, ""))

    def test_registration_ping_gets_200_but_unsigned_news_about_an_order_is_refused(self):
        buyer = self.client_for(2)
        self.post(buyer, "/loja/carrinho/adicionar", slug="biblia-nfc", qty=1)
        self.post(buyer, "/loja/finalizar", me_service="1", **ADDRESS)
        order_id = self.query("SELECT id FROM shop_orders")[0][0]
        self.post(self.owner, f"/ademir/loja/pedidos/{order_id}", action="pago")
        with self.app.app_context():
            db = get_db()
            with db:
                db.execute("UPDATE shop_orders SET me_label_id='real-1'")
        for body in (b"", b"{}", json.dumps({"event": "test", "data": {"id": "nao-existe"}}).encode()):
            ping = self.guest.post("/loja/webhook/melhorenvio", data=body, content_type="application/json")
            self.assertEqual(ping.status_code, 200)
        forged = json.dumps({"event": "order.delivered", "data": {"id": "real-1"}}).encode()
        self.assertEqual(self.guest.post("/loja/webhook/melhorenvio", data=forged, content_type="application/json").status_code, 401)
        self.assertEqual(self.query("SELECT status FROM shop_orders")[0][0], "paid")

    def test_with_zip_quote_on_there_is_no_state_picker(self):
        self.post(self.guest, "/loja/carrinho/adicionar", slug="biblia-nfc", qty=1)
        product = self.guest.get("/loja/biblia-nfc").get_data(as_text=True)
        self.assertIn('id="me-cep"', product)
        self.assertNotIn('id="ship-uf"', product)
        cart = self.guest.get("/loja/carrinho").get_data(as_text=True)
        self.assertNotIn('id="cart-uf"', cart)
        self.assertIn('id="cart-ship"', cart)
        # desligada, volta o seletor por estado
        self.post(self.owner, "/ademir/loja/configuracao", me_origin_cep="01310-100", free_shipping_cents="0")
        self.assertIn('id="ship-uf"', self.guest.get("/loja/biblia-nfc").get_data(as_text=True))

    def test_shipping_picked_on_the_product_page_arrives_in_the_cart(self):
        first = self.guest.get("/loja/frete/opcoes?cep=01001000&slug=biblia-nfc&qty=1").get_json()["options"][1]
        self.post(self.guest, "/loja/carrinho/adicionar", slug="biblia-nfc", qty=1, ship_cep="01001-000", ship_service=first["service"])
        with self.guest.session_transaction() as sess:
            self.assertEqual(sess["ship"], {"cep": "01001000", "service": first["service"]})
        cart = self.guest.get("/loja/carrinho").get_data(as_text=True)
        self.assertIn(f'data-service="{first["service"]}"', cart)

    def test_cep_lookup_fills_the_address_and_is_cached(self):
        import shop
        shop._cep_cache.clear()
        calls = []

        def fake_get(url, timeout=None, headers=None):
            calls.append(url)
            if "viacep" in url and "99999999" in url:
                return Response({"erro": True})
            if "viacep" in url:
                return Response({"logradouro": "Praça da Sé", "bairro": "Sé", "localidade": "São Paulo", "uf": "SP"})
            return Response({}, 404)
        with patch("shop.requests.get", side_effect=fake_get):
            found = self.guest.get("/loja/cep/01001-000")
            self.assertEqual(found.get_json(), {"street": "Praça da Sé", "district": "Sé", "city": "São Paulo", "uf": "SP"})
            self.guest.get("/loja/cep/01001000")
            self.assertEqual(len([c for c in calls if "01001000" in c]), 1)        # a segunda vem do cache
            self.assertEqual(self.guest.get("/loja/cep/99999999").status_code, 404)
            self.assertEqual(self.guest.get("/loja/cep/123").status_code, 400)

    def test_checkout_keeps_apartment_reference_and_notes_and_saves_them_to_the_profile(self):
        self.post(self.owner, "/loja/carrinho/adicionar", slug="biblia-nfc", qty=1)
        fields = dict(ADDRESS, name="Dono", me_service="1", street_no="45", apt="12 B", complement="fundos",
                      reference="perto da padaria", buyer_notes="tocar o interfone", save_address="on", delivery="envio")
        self.assertEqual(self.post(self.owner, "/loja/finalizar", **fields).status_code, 303)
        row = self.query("SELECT complement,reference,buyer_notes,street_no FROM shop_orders")[0]
        self.assertEqual(row, ("Apto/bloco 12 B · fundos", "perto da padaria", "tocar o interfone", "45"))
        saved = self.query("SELECT cep,apt,complement,reference,notes,uf FROM shop_addresses WHERE user_id=1")[0]
        self.assertEqual(saved, ("01001000", "12 B", "fundos", "perto da padaria", "tocar o interfone", "SP"))
        page = self.owner.get("/loja/finalizar").get_data(as_text=True)
        for text in ("perto da padaria", "tocar o interfone", "12 B", "01001000", "Apagar o endereço salvo"):
            self.assertIn(text, page)
        self.post(self.owner, "/loja/endereco/apagar")
        self.assertEqual(self.query("SELECT count(*) FROM shop_addresses")[0][0], 0)

    def test_guest_checkout_saves_nothing_and_unchecked_box_saves_nothing(self):
        self.post(self.guest, "/loja/carrinho/adicionar", slug="biblia-nfc", qty=1)
        self.post(self.guest, "/loja/finalizar", me_service="1", save_address="on", **ADDRESS)
        self.assertEqual(self.query("SELECT count(*) FROM shop_addresses")[0][0], 0)
        self.post(self.owner, "/loja/carrinho/adicionar", slug="biblia-nfc", qty=1)
        self.post(self.owner, "/loja/finalizar", me_service="1", **dict(ADDRESS, name="Dono"))
        self.assertEqual(self.query("SELECT count(*) FROM shop_addresses")[0][0], 0)

    def test_box_accepts_decimals_with_comma_or_dot(self):
        box = melhor_envio.package(4, 0, {"me_width_cm": "11,5", "me_length_cm": "16.5", "me_height_cm": "2,4", "me_weight_g": "130"})
        self.assertEqual((box["width"], box["length"], box["height"], box["weight"]), (11.5, 16.5, 4.8, 0.52))
        junk = melhor_envio.package(1, 0, {"me_width_cm": "abc", "me_length_cm": "0", "me_height_cm": "", "me_weight_g": "x"})
        self.assertEqual((junk["width"], junk["length"], junk["height"]), (11, 16, 3))

    def test_box_never_goes_below_the_carrier_minimums(self):
        box = melhor_envio.package(1, 0, {"me_width_cm": "10", "me_length_cm": "5", "me_height_cm": "1", "me_weight_g": "50"})
        self.assertEqual((box["width"], box["length"], box["height"], box["weight"]), (11, 16, 2, 0.1))

    def test_admin_test_quote_shows_the_result_inside_the_block(self):
        page = self.post(self.owner, "/ademir/loja/melhorenvio/testar", cep="03461-050")
        self.assertEqual(page.status_code, 303)
        self.assertTrue(page.headers["Location"].endswith("#me-test-result"))
        text = self.owner.get("/ademir/loja/configuracao").get_data(as_text=True)
        self.assertIn('id="me-test-result"', text)
        self.assertIn("Teste para o CEP 03461050", text)
        self.assertIn("Jadlog .Package", text)
        self.assertIn("Recusados: X Quebrado: Serviço indisponível", text)
        self.assertIn("11 × 16 × 3 cm", text)
        again = self.owner.get("/ademir/loja/configuracao").get_data(as_text=True)
        self.assertNotIn("Teste para o CEP", again)                      # aparece uma vez só
        # sem CEP usa um padrão; destino igual à origem é avisado; resposta vazia mostra o texto bruto
        self.post(self.owner, "/ademir/loja/melhorenvio/testar", cep="")
        self.assertIn("Teste para o CEP 01001000", self.owner.get("/ademir/loja/configuracao").get_data(as_text=True))
        self.post(self.owner, "/ademir/loja/melhorenvio/testar", cep="01310100")
        self.assertIn("igual ao CEP de origem", self.owner.get("/ademir/loja/configuracao").get_data(as_text=True))
        with patch("melhor_envio.requests.request", return_value=Response([])):
            self.post(self.owner, "/ademir/loja/melhorenvio/testar", cep="01001000")
        empty = self.owner.get("/ademir/loja/configuracao").get_data(as_text=True)
        self.assertIn("Nenhuma opção", empty)
        self.assertIn("Resposta bruta: []", empty)

    def test_an_empty_quote_is_not_kept_in_the_cache(self):
        self.post(self.guest, "/loja/carrinho/adicionar", slug="biblia-nfc", qty=1)
        with patch("melhor_envio.requests.request", return_value=Response([])):
            self.assertEqual(self.guest.get("/loja/frete/opcoes?cep=01001000").status_code, 404)
        self.assertTrue(self.guest.get("/loja/frete/opcoes?cep=01001000").get_json()["enabled"])

    def test_checkout_refuses_a_cep_that_no_carrier_serves(self):
        buyer = self.client_for(2)
        """Sem transportadora para o CEP, o pedido não segue com a tabela por estado nem com o endereço do CEP antigo."""
        self.post(buyer, "/loja/carrinho/adicionar", slug="biblia-nfc", qty=1)
        with patch("melhor_envio.requests.request", return_value=Response([])):
            response = self.post(buyer, "/loja/finalizar", me_service="1", **{**ADDRESS, "cep": "00000-000"})
        # O aviso volta na mesma página, ao lado da escolha do frete.
        self.assertEqual(response.status_code, 422)
        self.assertEqual(self.query("SELECT count(*) FROM shop_orders")[0][0], 0)
        self.assertIn("Nenhuma transportadora atende esse CEP", response.get_data(as_text=True))

    def test_product_and_cart_use_the_same_posting_days(self):
        """A vitrine somava 0 dia de postagem e o carrinho 2: a mesma cotação mostrava datas diferentes."""
        self.post(self.guest, "/loja/carrinho/adicionar", slug="biblia-nfc", qty=1)
        product = self.guest.get("/loja/biblia-nfc").get_data(as_text=True)
        cart = self.guest.get("/loja/carrinho").get_data(as_text=True)
        import re
        grab = lambda html, marker: re.search(marker + r'[^>]*data-handling="(\d+)"', html) or re.search(r'data-handling="(\d+)"[^>]*' + marker, html)
        self.assertEqual(grab(product, "data-me-quote").group(1), grab(cart, 'id="cart-ship"').group(1))

    def test_summary_has_a_neutral_total_for_when_the_quote_is_lost(self):
        buyer = self.client_for(2)
        self.post(buyer, "/loja/carrinho/adicionar", slug="biblia-nfc", qty=1)
        self.assertIn('data-neutral="R$ 49,90"', buyer.get("/loja/finalizar").get_data(as_text=True))
        self.assertIn('data-neutral="R$ 49,90"', buyer.get("/loja/carrinho").get_data(as_text=True))

    def test_a_payment_that_arrives_after_cancellation_revives_the_order(self):
        buyer = self.client_for(2)
        self.post(buyer, "/loja/carrinho/adicionar", slug="biblia-nfc", qty=1)
        self.post(buyer, "/loja/finalizar", me_service="1", **ADDRESS)
        order_id = self.query("SELECT id FROM shop_orders")[0][0]
        self.post(self.owner, f"/ademir/loja/pedidos/{order_id}", action="cancelar")
        self.assertEqual(self.query("SELECT status FROM shop_orders")[0][0], "cancelled")
        with self.app.test_request_context("/"):
            db = shop.get_db()
            with db:
                shop.on_session(db, {"metadata": {"shop_order": order_id}, "payment_status": "paid"}, "checkout.session.completed")
        self.assertEqual(self.query("SELECT status FROM shop_orders")[0][0], "paid")

    def test_open_orders_hold_stock_so_the_last_unit_is_not_sold_twice(self):
        buyer = self.client_for(2)
        with self.app.app_context():
            db = get_db()
            with db:
                db.execute("UPDATE shop_products SET stock=1 WHERE slug='biblia-nfc'")
        other = self.client_for(1)
        with other.session_transaction() as session:
            session["_csrf"] = "csrf-other"
        self.post(buyer, "/loja/carrinho/adicionar", slug="biblia-nfc", qty=1)
        self.post(other, "/loja/carrinho/adicionar", slug="biblia-nfc", qty=1)
        self.post(buyer, "/loja/finalizar", me_service="1", **ADDRESS)
        self.assertEqual(self.query("SELECT count(*) FROM shop_orders")[0][0], 1)
        self.post(other, "/loja/finalizar", me_service="1", **{**ADDRESS, "email": "outra@example.invalid"})
        self.assertEqual(self.query("SELECT count(*) FROM shop_orders")[0][0], 1)       # o segundo não passa
        self.post(buyer, "/loja/finalizar", me_service="1", **ADDRESS)              # quem refaz o seu não disputa consigo
        self.assertEqual(self.query("SELECT count(*) FROM shop_orders")[0][0], 2)

    def test_refund_button_returns_the_money_on_stripe_and_only_then_marks_the_order(self):
        buyer = self.client_for(2)
        import billing
        self.post(buyer, "/loja/carrinho/adicionar", slug="biblia-nfc", qty=1)
        self.post(buyer, "/loja/finalizar", me_service="1", **ADDRESS)
        order_id = self.query("SELECT id FROM shop_orders")[0][0]
        path = f"/ademir/loja/pedidos/{order_id}"
        self.post(self.owner, path, action="pago")
        with self.app.app_context():
            db = get_db()
            with db:
                db.execute("UPDATE shop_orders SET method='stripe', session_id='cs_1' WHERE id=?", (order_id,))
        calls = []

        def fake(route, fields=None, **kw):
            calls.append((route, fields))
            if route.startswith("checkout/sessions/"):
                return {"payment_intent": "pi_1"}
            return {"id": "re_1"}

        with patch("billing._stripe", side_effect=billing.StripeUnavailable):
            self.post(self.owner, path, action="reembolsar_stripe")
        self.assertEqual(self.query("SELECT status FROM shop_orders")[0][0], "paid")          # Stripe fora: nada muda
        with patch("billing._stripe", side_effect=fake):
            self.post(self.owner, path, action="reembolsar_stripe")
        self.assertEqual(self.query("SELECT status FROM shop_orders")[0][0], "refunded")
        refund = next(c for c in calls if c[0] == "refunds")[1]
        self.assertEqual(refund["payment_intent"], "pi_1")

    def test_product_page_has_a_calculate_button(self):
        self.assertIn('class="button secondary me-go"', self.guest.get("/loja/biblia-nfc").get_data(as_text=True))

    def test_a_single_service_object_or_wrapped_list_is_understood(self):
        one = {"id": 34, "name": "Loggi Ponto", "price": "9.72", "custom_price": "9.72", "custom_delivery_range": {"min": 3, "max": 6},
               "company": {"name": "Loggi"}}
        for data in (one, {"data": [one]}, {"0": one}, [one]):
            options = melhor_envio.parse_quote(data, {})
            self.assertEqual([(o["service"], o["price"], o["min"], o["max"]) for o in options], [(34, 972, 3, 6)])
        self.assertEqual(melhor_envio.refusals({"id": 5, "name": "X", "error": "indisponível"}), ["X: indisponível"])

    def test_disabled_without_token(self):
        with patch.dict("os.environ", {}, clear=False):
            self.app.config["MELHOR_ENVIO_TOKEN"] = ""
            self.post(self.guest, "/loja/carrinho/adicionar", slug="biblia-nfc", qty=1)
            self.assertFalse(self.guest.get("/loja/frete/opcoes?cep=01001000").get_json()["enabled"])

    def test_parse_uses_custom_fields_and_extra(self):
        out = melhor_envio.parse_quote(QUOTE, {"me_services": "1, 3", "me_extra_cents": "100"})
        self.assertEqual([(o["service"], o["price"]) for o in out], [(3, 1900), (1, 2250)])
        self.assertEqual(out[0]["label"], "Jadlog .Package")
        self.assertEqual((out[0]["min"], out[0]["max"]), (5, 5))

    def test_package_grows_with_units(self):
        box = melhor_envio.package(4, 0, {})
        self.assertEqual((box["width"], box["height"], box["length"], box["weight"]), (11, 6, 16, 0.48))


class PartyDocumentTest(TestCase):
    def test_alphanumeric_cnpj_keeps_its_letters_and_goes_as_company_document(self):
        party = melhor_envio._party("Loja", "12.ABC.345/01DE-35", "Rua", "1", "", "Centro", "Cidade", "SP",
                                    "01001-000", "11999990000", "a@example.invalid")
        self.assertEqual(party["company_document"], "12ABC34501DE35")
        self.assertNotIn("document", party)
        person = melhor_envio._party("Ana", "529.982.247-25", "Rua", "1", "", "Centro", "Cidade", "SP",
                                     "01001-000", "11999990000", "a@example.invalid")
        self.assertEqual(person["document"], "52998224725")
