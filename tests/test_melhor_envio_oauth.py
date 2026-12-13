"""Melhor Envio: login oficial (OAuth), renovação automática e troca de ambiente, com a API simulada."""
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from urllib.parse import parse_qs, urlparse

import melhor_envio
from app import create_app
from core import get_db


class Reply:
    def __init__(self, data, status=200):
        self.data, self.status_code = data, status

    def json(self):
        return self.data


class OauthTest(TestCase):
    def build(self, **config):
        directory = self.enterContext(TemporaryDirectory())
        settings = dict(TESTING=True, SECRET_KEY="somente-no-teste", DATABASE=Path(directory) / "t.sqlite3",
                        PUBLIC_BASE_URL="https://loja.example", OWNER_GOOGLE_SUB="dono",
                        MELHOR_ENVIO_CLIENT_ID="cid-123", MELHOR_ENVIO_CLIENT_SECRET="segredo-app")
        settings.update(config)
        self.app = create_app(settings)
        melhor_envio.clear_cache()
        with self.app.app_context():
            db = get_db()
            with db:
                db.execute("INSERT INTO users(google_sub,email,name,phone_e164) VALUES('dono','dono@example.invalid','Dono','+5511987654321')")
                db.execute("INSERT INTO users(google_sub,email,name,phone_e164) VALUES('outro','o@example.invalid','Outro','+5511987654322')")
        self.owner = self.client_for(1)
        self.token_calls, self.api_calls, self.api_status = [], [], {}
        self.enterContext(patch("melhor_envio.requests.post", side_effect=self.fake_token))
        self.enterContext(patch("melhor_envio.requests.request", side_effect=self.fake_api))

    def client_for(self, user_id):
        client = self.app.test_client()
        with client.session_transaction() as session:
            session["user_id"] = user_id
            session["_csrf"] = "tok"
        return client

    def fake_token(self, url, json=None, headers=None, timeout=None):
        self.token_calls.append((url, json))
        n = len(self.token_calls)
        if json["grant_type"] == "refresh_token" and json["refresh_token"] == "refresh-ruim":
            return Reply({"error": "invalid_grant"}, 401)
        return Reply({"token_type": "Bearer", "expires_in": 2592000, "access_token": f"acesso-{n}", "refresh_token": f"renova-{n}"})

    def fake_api(self, method, url, json=None, headers=None, timeout=None):
        bearer = headers["Authorization"]
        self.api_calls.append((url, bearer))
        status = self.api_status.get(bearer, 200)
        return Reply([] if status == 200 else {"message": "Unauthenticated."}, status)

    def connect(self):
        response = self.owner.get("/ademir/loja/melhorenvio/conectar")
        self.assertEqual(response.status_code, 302)
        query = parse_qs(urlparse(response.headers["Location"]).query)
        callback = self.owner.get("/ademir/loja/melhorenvio/retorno", query_string={"code": "codigo-1", "state": query["state"][0]})
        self.assertEqual(callback.status_code, 302)
        return response.headers["Location"]

    def row(self):
        with self.app.app_context():
            row = get_db().execute("SELECT * FROM me_oauth").fetchone()
            return dict(row) if row else None

    def test_connect_sends_the_right_authorization_request_and_stores_the_tokens(self):
        self.build()
        url = self.connect()
        parsed = urlparse(url)
        self.assertEqual(parsed.netloc, "sandbox.melhorenvio.com.br")
        self.assertEqual(parsed.path, "/oauth/authorize")
        query = parse_qs(parsed.query)
        self.assertEqual(query["client_id"], ["cid-123"])
        self.assertEqual(query["response_type"], ["code"])
        self.assertEqual(query["redirect_uri"], ["https://loja.example/ademir/loja/melhorenvio/retorno"])
        self.assertIn("shipping-calculate", query["scope"][0])
        self.assertIn("shipping-checkout", query["scope"][0])
        url, payload = self.token_calls[0]
        self.assertEqual(url, "https://sandbox.melhorenvio.com.br/oauth/token")
        self.assertEqual(payload["grant_type"], "authorization_code")
        self.assertEqual(payload["code"], "codigo-1")
        row = self.row()
        self.assertEqual((row["access_token"], row["refresh_token"], row["env"]), ("acesso-1", "renova-1", "sandbox"))
        with self.app.app_context():
            self.assertTrue(melhor_envio.configured())
            self.assertEqual(melhor_envio.connection()["mode"], "oauth")

    def test_connecting_turns_the_zip_quote_on_and_the_admin_says_so(self):
        self.build()
        with self.app.app_context():
            from shop import setting
            self.assertEqual(setting("me_enabled"), "0")
        self.connect()
        with self.app.app_context():
            from shop import setting
            self.assertEqual(setting("me_enabled"), "1")
        page = self.owner.get("/ademir/loja/configuracao").get_data(as_text=True)
        self.assertIn("calculadora por CEP", page)
        self.assertIn("falta o <strong>CEP de origem</strong>", page)

    def test_return_with_wrong_state_or_error_stores_nothing(self):
        self.build()
        self.owner.get("/ademir/loja/melhorenvio/conectar")
        self.owner.get("/ademir/loja/melhorenvio/retorno", query_string={"code": "x", "state": "falso"})
        self.assertIsNone(self.row())
        self.owner.get("/ademir/loja/melhorenvio/conectar")
        state = parse_qs(urlparse(self.owner.get("/ademir/loja/melhorenvio/conectar").headers["Location"]).query)["state"][0]
        self.owner.get("/ademir/loja/melhorenvio/retorno", query_string={"error": "access_denied", "state": state})
        self.assertIsNone(self.row())
        self.assertEqual(self.token_calls, [])
        # sem pedido anterior, o retorno é recusado
        self.owner.get("/ademir/loja/melhorenvio/retorno", query_string={"code": "x", "state": ""})
        self.assertEqual(self.token_calls, [])

    def test_only_the_owner_reaches_connection_routes(self):
        self.build()
        stranger, visitor = self.client_for(2), self.app.test_client()
        for client in (stranger, visitor):
            self.assertIn(client.get("/ademir/loja/melhorenvio/conectar").status_code, (302, 403))
            self.assertNotIn("melhorenvio.com.br/oauth", client.get("/ademir/loja/melhorenvio/conectar").headers.get("Location", ""))
            self.assertIn(client.post("/ademir/loja/melhorenvio/desconectar", data={"csrf_token": "tok"}).status_code, (302, 400, 403))
        self.assertEqual(self.token_calls, [])

    def test_connect_is_blocked_without_app_credentials(self):
        self.build(MELHOR_ENVIO_CLIENT_ID="", MELHOR_ENVIO_CLIENT_SECRET="")
        response = self.owner.get("/ademir/loja/melhorenvio/conectar")
        self.assertIn("/ademir/loja/configuracao", response.headers["Location"])

    def test_near_expiry_refreshes_before_use_and_saves_the_new_tokens(self):
        self.build()
        self.connect()
        with self.app.app_context():
            db = get_db()
            with db:
                db.execute("UPDATE me_oauth SET expires_at=?", (int(time.time()) + 60,))
            melhor_envio._oauth.update(loaded=False)
            melhor_envio._request("GET", "/api/v2/me")
        self.assertEqual(self.token_calls[-1][1]["grant_type"], "refresh_token")
        self.assertEqual(self.token_calls[-1][1]["refresh_token"], "renova-1")
        self.assertEqual(self.api_calls[-1][1], "Bearer acesso-2")
        self.assertEqual(self.row()["refresh_token"], "renova-2")
        self.assertGreater(self.row()["expires_at"], time.time() + 86400)

    def test_a_refused_token_is_refreshed_once_and_the_request_is_retried(self):
        self.build()
        self.connect()
        self.api_status["Bearer acesso-1"] = 401
        with self.app.app_context():
            melhor_envio._request("GET", "/api/v2/me")
        self.assertEqual([call[1] for call in self.api_calls], ["Bearer acesso-1", "Bearer acesso-2"])
        self.assertEqual(len([c for c in self.token_calls if c[1]["grant_type"] == "refresh_token"]), 1)

    def test_if_refresh_also_fails_the_admin_gets_a_clear_error_and_no_loop(self):
        self.build()
        self.connect()
        with self.app.app_context():
            db = get_db()
            with db:
                db.execute("UPDATE me_oauth SET refresh_token='refresh-ruim'")
            melhor_envio._oauth.update(loaded=False)
        self.api_status["Bearer acesso-1"] = 401
        with self.app.app_context():
            with self.assertRaises(melhor_envio.MelhorEnvioError) as caught:
                melhor_envio._request("GET", "/api/v2/me")
        self.assertTrue(caught.exception.auth)
        self.assertEqual(len(self.api_calls), 1)

    def test_a_waiting_request_reuses_a_refresh_done_by_another(self):
        self.build()
        self.connect()
        with self.app.app_context():
            melhor_envio.refresh("acesso-1")                  # a primeira renova
            before = len(self.token_calls)
            melhor_envio.refresh("acesso-1")                  # a segunda vê que o acesso já mudou e não renova de novo
        self.assertEqual(len(self.token_calls), before)

    def test_connection_belongs_to_one_environment_and_falls_back_to_the_fixed_token(self):
        self.build()
        self.connect()
        with self.app.app_context():
            self.assertEqual(melhor_envio.token(), "acesso-1")
        self.app.config["MELHOR_ENVIO_ENV"] = "production"
        with self.app.app_context():
            self.assertFalse(melhor_envio.configured())          # conectado só no sandbox
            self.assertEqual(melhor_envio.connection()["mode"], "none")
        self.app.config["MELHOR_ENVIO_TOKEN"] = "token-fixo"
        with self.app.app_context():
            self.assertEqual(melhor_envio.token(), "token-fixo")
            self.assertEqual(melhor_envio.connection()["mode"], "token")

    def test_disconnect_removes_the_stored_access(self):
        self.build()
        self.connect()
        self.owner.post("/ademir/loja/melhorenvio/desconectar", data={"csrf_token": "tok"})
        self.assertIsNone(self.row())
        with self.app.app_context():
            self.assertFalse(melhor_envio.configured())

    def test_admin_page_shows_the_state_and_the_return_address_and_never_the_secrets(self):
        self.build()
        page = self.owner.get("/ademir/loja/configuracao").get_data(as_text=True)
        self.assertIn("Ainda não conectado", page)
        self.assertIn("https://loja.example/ademir/loja/melhorenvio/retorno", page)
        self.connect()
        page = self.owner.get("/ademir/loja/configuracao").get_data(as_text=True)
        self.assertIn("Conectado", page)
        for secret in ("segredo-app", "acesso-1", "renova-1"):
            self.assertNotIn(secret, page)
