"""Melhor Envio: cotação no checkout, etiqueta, rastreio e webhook, tudo com a API simulada."""
import hashlib
import hmac
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import melhor_envio
from app import create_app
from core import get_db

ADDRESS = dict(name="Joana Silva", email="joana@example.invalid", phone="11999990000", cep="01001-000", uf="SP",
               street="Praça da Sé", street_no="1", district="Sé", city="São Paulo", method="pix")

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
        self.assertLess(first["total_pix"], first["total"])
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
        self.post(self.guest, "/loja/carrinho/adicionar", slug="biblia-nfc", qty=1)
        self.fail = 500
        response = self.guest.get("/loja/frete/opcoes?cep=01001000")
        self.assertEqual(response.status_code, 503)
        self.assertTrue(response.get_json()["fallback"])
        # o checkout segue com a tabela por estado
        response = self.post(self.guest, "/loja/finalizar", **ADDRESS)
        self.assertEqual(response.status_code, 303)
        self.assertEqual(self.query("SELECT me_service,carrier FROM shop_orders")[0], (0, ""))

    def test_checkout_requires_and_trusts_server_price(self):
        self.post(self.guest, "/loja/carrinho/adicionar", slug="biblia-nfc", qty=1)
        response = self.post(self.guest, "/loja/finalizar", **ADDRESS)       # sem escolher
        self.assertEqual(response.status_code, 303)
        self.assertIn("/loja/finalizar", response.headers["Location"])
        self.assertEqual(self.query("SELECT count(*) FROM shop_orders")[0][0], 0)
        response = self.post(self.guest, "/loja/finalizar", me_service="999", **ADDRESS)
        self.assertEqual(self.query("SELECT count(*) FROM shop_orders")[0][0], 0)
        response = self.post(self.guest, "/loja/finalizar", me_service="1", **ADDRESS)
        self.assertEqual(self.query("SELECT count(*) FROM shop_orders")[0][0], 1)
        shipping, service, carrier = self.query("SELECT shipping,me_service,carrier FROM shop_orders")[0]
        self.assertEqual((shipping, service), (2150, 1))
        self.assertEqual(carrier, "Correios PAC")

    def test_label_flow_and_tracking(self):
        self.post(self.guest, "/loja/carrinho/adicionar", slug="biblia-nfc", qty=1)
        self.post(self.guest, "/loja/finalizar", me_service="1", **ADDRESS)
        order_id = self.query("SELECT id FROM shop_orders")[0][0]
        path = f"/ademir/loja/pedidos/{order_id}"
        self.post(self.owner, path, action="pago")
        # sem documento do destinatário a compra não acontece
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
        self.post(self.guest, "/loja/carrinho/adicionar", slug="biblia-nfc", qty=1)
        self.post(self.guest, "/loja/finalizar", me_service="1", **ADDRESS)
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
        import base64
        self.post(self.guest, "/loja/carrinho/adicionar", slug="biblia-nfc", qty=1)
        self.post(self.guest, "/loja/finalizar", me_service="1", **ADDRESS)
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
        self.post(self.guest, "/loja/carrinho/adicionar", slug="biblia-nfc", qty=1)
        self.post(self.guest, "/loja/finalizar", me_service="1", **ADDRESS)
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
