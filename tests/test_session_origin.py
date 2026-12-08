"""O estado OAuth e o login do checkout pertencem ao domínio que criou o cookie."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from app import create_app, render_origin
from billing import _checkout_fields


class SessionOriginTest(TestCase):
    primary = "https://biblia.example"
    assigned = "https://biblia-teste.onrender.com"

    def setUp(self):
        folder = self.enterContext(TemporaryDirectory())
        with patch.dict(os.environ, RENDER="true", RENDER_EXTERNAL_URL=self.assigned):
            self.app = create_app(dict(TESTING=True, SECRET_KEY="teste", DATABASE=Path(folder)/"contas.db",
                                       PUBLIC_BASE_URL=self.primary, GOOGLE_CLIENT_ID="teste",
                                       GOOGLE_CLIENT_SECRET="teste", FACEBOOK_APP_ID="teste",
                                       FACEBOOK_APP_SECRET="teste"))

    def test_oauth_binds_to_the_cookie_host_and_ignores_forwarded_hosts(self):
        google = self.app.extensions["accounts_google"].google
        metadata = {"authorization_endpoint": "https://accounts.google.com/o/oauth2/v2/auth"}
        unknown = "https://outro.onrender.com"
        for origin in (self.primary, self.assigned, unknown):
            with self.subTest(origin=origin), patch.object(google, "load_server_metadata", return_value=metadata):
                client = self.app.test_client()
                # O proxy pode mandar cabeçalhos auxiliares, mas eles não escolhem o callback.
                headers = {"X-Forwarded-Host": urlsplit(self.assigned if origin != self.assigned else unknown).netloc}
                client.get("/entrar", base_url=origin)
                with client.session_transaction(base_url=origin) as saved:
                    token = saved["_csrf"]
                expected = self.assigned if origin == self.assigned else self.primary
                for route, callback in (("/entrar","/auth/google/callback"), ("/auth/facebook/entrar","/auth/facebook/callback")):
                    start = client.post(route, base_url=origin, data={"csrf_token": token}, headers=headers)
                    params = parse_qs(urlsplit(start.location).query)
                    self.assertEqual(params["redirect_uri"], [expected + callback])
                    if expected == origin:
                        # Um cancelamento do provedor verifica o state sem trocar o
                        # código por credenciais reais. Um cookie ausente daria 400.
                        response = client.get(callback, base_url=origin,
                                              query_string={"state": params["state"][0], "error": "access_denied"})
                        self.assertEqual(response.status_code, 302)

    def test_stripe_generates_returns_for_the_original_session(self):
        plan = dict(title="Plano", description="Teste", price_cents=5999, note="")
        for origin, expected in ((self.primary, self.primary), (self.assigned, self.assigned),
                                 ("https://outro.onrender.com", self.primary)):
            with self.subTest(origin=origin), self.app.test_request_context(base_url=origin):
                fields = _checkout_fields(plan, "pedido-local", 0)
                for name in ("success_url", "cancel_url"):
                    self.assertEqual(urlsplit(fields[name]).netloc, urlsplit(expected).netloc)
                    self.assertEqual(urlsplit(fields[name]).scheme, "https")

    def test_only_the_official_https_address_is_available_as_an_alias(self):
        with patch.dict(os.environ, RENDER_EXTERNAL_URL=self.assigned):
            self.assertEqual(render_origin(False), "")
        for origin in ("http://biblia-teste.onrender.com", "https://example.test",
                       self.assigned + "/caminho", self.assigned + ":8443"):
            with self.subTest(origin=origin), patch.dict(os.environ, RENDER_EXTERNAL_URL=origin):
                self.assertEqual(render_origin(True), "")
