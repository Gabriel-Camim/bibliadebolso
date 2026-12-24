"""Conta de serviço como proprietária do domínio pela verificação por DNS (Google simulado, nunca chamado de verdade)."""
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import search_console as sc
from tests.test_posicao_google import CREDS

TXT = "google-site-verification=abc123DEF"


class Reply:
    def __init__(self, status=200, body=None):
        self.status_code, self._body = status, body if body is not None else {}
        self.content = b"{}" if body is not None else b""

    def json(self):
        return self._body


class FakeGoogle:
    def __init__(self, verify_status=200):
        self.calls = []
        self.verify_status = verify_status

    def token(self, url, data=None, timeout=None, allow_redirects=None):
        claims = json.loads(sc.base64.urlsafe_b64decode(data["assertion"].split(".")[1] + "=="))
        self.calls.append(("token", claims["scope"]))
        return Reply(200, {"access_token": "tok-" + claims["scope"].rsplit("/", 1)[1], "expires_in": 3600})

    def request(self, method, url, json=None, timeout=None, allow_redirects=None, headers=None):
        self.calls.append((method, url, json, headers["Authorization"]))
        if url == sc.VERIFY_TOKEN_URL:
            return Reply(200, {"method": "DNS_TXT", "token": TXT})
        if url.startswith(sc.VERIFY_RESOURCE_URL):
            if self.verify_status != 200:
                return Reply(self.verify_status, {"error": {"message": "The necessary verification token could not be found on your site."}})
            return Reply(200, {"id": "dns%3A%2F%2Fbibliadebolso.com", "owners": [CREDS["client_email"]]})
        return Reply(204)


class Base(TestCase):
    def setUp(self):
        sc.reset()
        self.addCleanup(sc.reset)
        self.enterContext(patch.dict(os.environ, {"GSC_SERVICE_ACCOUNT_JSON": json.dumps(CREDS), "GSC_SITE": ""}))
        self.google = FakeGoogle()
        self.enterContext(patch("search_console.requests.post", side_effect=self.google.token))
        self.enterContext(patch("search_console.requests.request", side_effect=self.google.request))


class Owner(Base):
    def test_domain_from_site(self):
        self.assertEqual(sc.domain(), "bibliadebolso.com")
        with patch.dict(os.environ, {"GSC_SITE": "https://bibliadebolso.com/"}):
            self.assertEqual(sc.domain(), "bibliadebolso.com")

    def test_owner_txt_asks_for_dns_txt_of_the_domain(self):
        self.assertEqual(sc.owner_txt(), TXT)
        self.assertEqual(self.google.calls[0], ("token", sc.VERIFY_SCOPE))
        method, url, body, auth = self.google.calls[1]
        self.assertEqual((method, url), ("POST", sc.VERIFY_TOKEN_URL))
        self.assertEqual(body, {"site": {"type": "INET_DOMAIN", "identifier": "bibliadebolso.com"}, "verificationMethod": "DNS_TXT"})
        self.assertEqual(auth, "Bearer tok-siteverification")

    def test_verify_owner_inserts_resource_and_adds_site(self):
        self.assertEqual(sc.verify_owner(), CREDS["client_email"])
        requests_made = [c for c in self.google.calls if c[0] != "token"]
        self.assertEqual(requests_made[0][:3], ("POST", sc.VERIFY_RESOURCE_URL + "?verificationMethod=DNS_TXT",
                                                {"site": {"type": "INET_DOMAIN", "identifier": "bibliadebolso.com"}}))
        self.assertEqual(requests_made[1][:2], ("PUT", "https://www.googleapis.com/webmasters/v3/sites/sc-domain%3Abibliadebolso.com"))
        self.assertEqual(requests_made[1][3], "Bearer tok-webmasters")

    def test_verify_refused_names_the_reason(self):
        self.google.verify_status = 400
        with self.assertRaises(sc.Failure) as caught:
            sc.verify_owner()
        self.assertIn("HTTP 400", str(caught.exception))
        self.assertIn("verification token could not be found", str(caught.exception))
        self.assertFalse([c for c in self.google.calls if c[0] == "PUT"])

    def test_key_never_appears_in_failures(self):
        self.google.verify_status = 403
        with self.assertRaises(sc.Failure) as caught:
            sc.verify_owner()
        self.assertNotIn("PRIVATE KEY", str(caught.exception))


class Panel(Base):
    def setUp(self):
        super().setUp()
        from app import create_app
        folder = self.enterContext(TemporaryDirectory())
        self.app = create_app(dict(TESTING=True, SECRET_KEY="teste", DATABASE=Path(folder) / "site.db", APP_DATA_DIR=folder,
                                   OWNER_GOOGLE_SUB="dono"))
        from core import get_db
        with self.app.app_context():
            db = get_db()
            with db:
                db.execute("INSERT INTO users(google_sub,email,name,phone_e164) VALUES('dono','dono@example.invalid','Dono','+5511987654321')")
                self.user_id = db.execute("SELECT id FROM users WHERE google_sub='dono'").fetchone()[0]
        self.client = self.app.test_client()
        with self.client.session_transaction() as session:
            session["user_id"] = self.user_id
            session["_csrf"] = "csrf-teste"

    def post(self, step):
        return self.client.post(f"/ademir/metricas/search-console/{step}", data={"csrf_token": "csrf-teste"}, follow_redirects=True)

    def test_button_shows_the_txt(self):
        page = self.post("codigo").get_data(as_text=True)
        self.assertIn(TXT, page)

    def test_verify_button_reports_success(self):
        page = self.post("verificar").get_data(as_text=True)
        self.assertIn("agora é proprietária de bibliadebolso.com", page)

    def test_verify_button_reports_refusal(self):
        self.google.verify_status = 400
        page = self.post("verificar").get_data(as_text=True)
        self.assertIn("O Google recusou", page)

    def test_panel_offers_the_dns_route_when_reading_fails(self):
        with patch("search_console.summary", return_value=dict(ok=False, missing=False, reason="HTTP 403")):
            page = self.client.get("/ademir/metricas").get_data(as_text=True)
        self.assertIn("Liberar pelo DNS", page)

    def test_not_for_visitors(self):
        visitor = self.app.test_client()
        with visitor.session_transaction() as session:
            session["_csrf"] = "csrf-teste"
        reply = visitor.post("/ademir/metricas/search-console/codigo", data={"csrf_token": "csrf-teste"})
        self.assertNotEqual(reply.status_code, 200)
        self.assertFalse([c for c in self.google.calls if c[0] != "token"])
