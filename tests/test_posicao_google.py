"""Posição no Google: seção semanal do relatório com dados do Search Console (Google simulado, nunca chamado de verdade)."""
import base64
import json
import os
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa

import search_console as sc

KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
PEM = KEY.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()).decode()
CREDS = {"type": "service_account", "project_id": "teste", "private_key_id": "abc123", "private_key": PEM,
         "client_email": "relatorio@teste.iam.gserviceaccount.com", "token_uri": "https://oauth2.googleapis.com/token"}
MONDAY = datetime(2026, 12, 21, 9, 30, tzinfo=sc.BRT)        # semana atual: 12/12 a 18/12; anterior: 05/12 a 11/12
TUESDAY = datetime(2026, 12, 22, 9, 30, tzinfo=sc.BRT)


class Reply:
    def __init__(self, status=200, body=None):
        self.status_code, self._body = status, body if body is not None else {}

    def json(self):
        if isinstance(self._body, Exception):
            raise self._body
        return self._body


def day_rows(start_day, clicks, impressions, position, days=7, month=12):
    return [{"keys": [f"2026-{month:02d}-{start_day + i:02d}"], "clicks": clicks, "impressions": impressions, "position": position}
            for i in range(days)]


class FakeGoogle:
    """Responde ao token e às três consultas pelo formato do pedido."""
    def __init__(self, token_status=200, query_status=200):
        self.calls, self.token_calls = [], 0
        self.token_status, self.query_status = token_status, query_status
        self.watch_rows = [
            # salmo 91: semana anterior 8,5 com 30 cliques; esta semana 7,3 com 40 (subiu)
            {"keys": ["salmo 91", "2026-12-08"], "clicks": 30, "impressions": 300, "position": 8.5},
            {"keys": ["salmo 91", "2026-12-15"], "clicks": 40, "impressions": 400, "position": 7.3},
            # versículo do dia: com e sem acento contam juntos; piorou de 12,0 para 15,0
            {"keys": ["versículo do dia", "2026-12-09"], "clicks": 5, "impressions": 100, "position": 12.0},
            {"keys": ["versiculo do dia", "2026-12-14"], "clicks": 2, "impressions": 100, "position": 14.0},
            {"keys": ["versículo do dia", "2026-12-16"], "clicks": 1, "impressions": 100, "position": 16.0},
            # bíblia online: só nesta semana
            {"keys": ["bíblia online", "2026-12-13"], "clicks": 3, "impressions": 50, "position": 22.04},
            # salmo 23: só na anterior; os outros dois nunca aparecem
            {"keys": ["salmo 23", "2026-12-06"], "clicks": 4, "impressions": 80, "position": 12.4},
            # fora das duas semanas: ignorado
            {"keys": ["salmo 91", "2026-11-01"], "clicks": 999, "impressions": 999, "position": 1.0},
        ]

    def __call__(self, url, data=None, json=None, headers=None, timeout=None, allow_redirects=None):
        assert timeout and max(timeout) <= 10
        if url == sc.TOKEN_URL:
            self.token_calls += 1
            self.token_request = data
            if self.token_status != 200:
                return Reply(self.token_status, {"error": "invalid_grant"})
            return Reply(200, {"access_token": "tok-123", "expires_in": 3599, "token_type": "Bearer"})
        assert url == "https://www.googleapis.com/webmasters/v3/sites/sc-domain%3Abibliadebolso.com/searchAnalytics/query", url
        assert headers["Authorization"] == "Bearer tok-123"
        self.calls.append(json)
        if self.query_status != 200:
            return Reply(self.query_status, {"error": {"code": self.query_status, "message": "User does not have sufficient permission"}})
        if json["dimensions"] == ["date"]:
            return Reply(200, {"rows": day_rows(5, 10, 200, 20.0) + day_rows(12, 15, 250, 18.0)})
        if json["dimensions"] == ["query"]:
            return Reply(200, {"rows": [
                {"keys": ["salmo 91"], "clicks": 40, "impressions": 400, "position": 7.3},
                {"keys": ["oração da noite"], "clicks": 12, "impressions": 90, "position": 5.0},
                {"keys": ["salmo 121"], "clicks": 12, "impressions": 300, "position": 9.0},
                {"keys": ["pouco"], "clicks": 1, "impressions": 3, "position": 40.0}]})
        if json["dimensions"] == ["query", "date"]:
            return Reply(200, {"rows": self.watch_rows})
        raise AssertionError(json)


class SearchConsoleBase(TestCase):
    def setUp(self):
        sc.reset()
        self.addCleanup(sc.reset)
        self.enterContext(patch.dict(os.environ, {"GSC_SERVICE_ACCOUNT_JSON": json.dumps(CREDS), "GSC_SITE": ""}))
        self.google = FakeGoogle()
        self.post = self.enterContext(patch("search_console.requests.post", side_effect=self.google))


class Section(SearchConsoleBase):
    def test_monday_section_with_arrows(self):
        lines = sc.search_console_lines(MONDAY)
        text = "\n".join(lines)
        self.assertEqual(lines[0], "📈 Posição no Google 12/12–18/12 (↑ melhorou vs 7 dias antes)")
        self.assertEqual(lines[1], "Cliques 105 ↑35 · impr. 1.750 ↑350 · pos. 18,0 ↑2,0")
        self.assertEqual(lines[2], "Top: salmo 91 (40), salmo 121 (12), oração da noite (12)")
        self.assertIn("salmo 91: 7,3 ↑1,2 · 40 cl. ↑10", lines)
        self.assertIn("versículo do dia: 15,0 ↓3,0 · 3 cl. ↓2", lines)      # 14 e 16 com o mesmo peso; com e sem acento
        self.assertIn("bíblia online: 22,0 novo · 3 cl.", lines)
        self.assertIn("salmo 23: sem aparições (antes 12,4)", lines)
        self.assertIn("versículos sobre ansiedade: sem aparições", lines)
        self.assertIn("versículos para o ano novo: sem aparições", lines)
        self.assertNotIn("999", text)

    def test_requests_follow_the_documented_shape(self):
        sc.search_console_lines(MONDAY)
        by_dims = {tuple(c["dimensions"]): c for c in self.google.calls}
        self.assertEqual(len(self.google.calls), 3)
        self.assertEqual((by_dims[("date",)]["startDate"], by_dims[("date",)]["endDate"]), ("2026-12-05", "2026-12-18"))
        self.assertEqual((by_dims[("query",)]["startDate"], by_dims[("query",)]["endDate"]), ("2026-12-12", "2026-12-18"))
        watch = by_dims[("query", "date")]["dimensionFilterGroups"][0]["filters"][0]
        self.assertEqual((watch["dimension"], watch["operator"]), ("query", "includingRegex"))
        self.assertLess(len(watch["expression"]), 4096)
        self.assertEqual(self.google.token_request["grant_type"], "urn:ietf:params:oauth:grant-type:jwt-bearer")

    def test_watch_regex_matches_accents_but_not_longer_queries(self):
        import re
        pattern = re.compile(sc.watch_regex())          # RE2 e o re do Python concordam nesta forma
        for query in ("salmo 91", "Salmo 91", "versiculo do dia", "versículo do dia", "biblia online", "versiculos para o ano novo"):
            self.assertTrue(pattern.search(query), query)
        for query in ("salmo 91 explicação", "salmo 9", "salmo 231", "bíblia online grátis"):
            self.assertFalse(pattern.search(query), query)

    def test_jwt_is_rs256_signed_with_the_service_account(self):
        token = sc.signed_jwt(CREDS, now=1_700_000_000)
        head, body, sig = token.split(".")
        pad = lambda s: s + "=" * (-len(s) % 4)
        header = json.loads(base64.urlsafe_b64decode(pad(head)))
        claims = json.loads(base64.urlsafe_b64decode(pad(body)))
        self.assertEqual(header, {"alg": "RS256", "typ": "JWT", "kid": "abc123"})
        self.assertEqual(claims, {"iss": CREDS["client_email"], "scope": "https://www.googleapis.com/auth/webmasters.readonly",
                                  "aud": "https://oauth2.googleapis.com/token", "iat": 1_700_000_000, "exp": 1_700_003_600})
        KEY.public_key().verify(base64.urlsafe_b64decode(pad(sig)), f"{head}.{body}".encode(), padding.PKCS1v15(), hashes.SHA256())

    def test_token_is_cached(self):
        sc.fetch(MONDAY)
        sc.fetch(MONDAY)
        self.assertEqual(self.google.token_calls, 1)
        self.assertEqual(len(self.google.calls), 6)

    def test_expired_token_is_renewed(self):
        sc.fetch(MONDAY)
        sc._token["expires"] = 0
        sc.fetch(MONDAY)
        self.assertEqual(self.google.token_calls, 2)

    def test_summary_is_cached(self):
        sc.summary(MONDAY)
        sc.summary(MONDAY)
        self.assertEqual(len(self.google.calls), 3)

    def test_base64_json_is_accepted(self):
        for packed in (base64.b64encode(json.dumps(CREDS).encode()).decode(),
                       base64.urlsafe_b64encode(json.dumps(CREDS).encode()).decode().rstrip("=")):
            sc.reset()
            with patch.dict(os.environ, {"GSC_SERVICE_ACCOUNT_JSON": packed}):
                self.assertTrue(sc.summary(MONDAY)["ok"])
                self.assertTrue(sc.search_console_lines(MONDAY)[0].startswith("📈 Posição no Google 12/12"))

    def test_not_on_tuesday(self):
        self.assertEqual(sc.search_console_lines(TUESDAY), [])
        self.assertEqual(self.post.call_count, 0)

    def test_monday_in_utc_is_converted_to_brasilia(self):
        from datetime import timezone
        # 02:00 UTC de terça = 23:00 de segunda em Brasília
        self.assertNotEqual(sc.search_console_lines(datetime(2026, 12, 22, 2, 0, tzinfo=timezone.utc)), [])
        self.assertEqual(sc.search_console_lines(datetime(2026, 12, 21, 2, 0, tzinfo=timezone.utc)), [])


class Failures(SearchConsoleBase):
    def test_env_missing(self):
        with patch.dict(os.environ, {"GSC_SERVICE_ACCOUNT_JSON": ""}):
            self.assertEqual(sc.search_console_lines(MONDAY), ["📈 Posição no Google: falta ligar o Search Console"])
        self.assertEqual(self.post.call_count, 0)

    def test_http_error(self):
        self.google.query_status = 403
        lines = sc.search_console_lines(MONDAY)
        self.assertEqual(len(lines), 1)
        self.assertTrue(lines[0].startswith("📈 Posição no Google: não consegui ler o Search Console (HTTP 403"), lines[0])
        self.assertNotIn("tok-123", lines[0])
        self.assertLessEqual(len(lines[0]), 160)

    def test_token_refused(self):
        self.google.token_status = 400
        lines = sc.search_console_lines(MONDAY)
        self.assertEqual(lines, ["📈 Posição no Google: não consegui ler o Search Console (login recusado (HTTP 400 invalid_grant))"])
        self.assertEqual(self.google.calls, [])

    def test_network_error(self):
        import requests
        with patch("search_console.requests.post", side_effect=requests.ConnectTimeout("lento")):
            lines = sc.search_console_lines(MONDAY)
        self.assertEqual(lines, ["📈 Posição no Google: não consegui ler o Search Console (sem resposta do Google (ConnectTimeout))"])

    def test_bad_json_key(self):
        with patch.dict(os.environ, {"GSC_SERVICE_ACCOUNT_JSON": "{isto não é json"}):
            self.assertEqual(sc.search_console_lines(MONDAY),
                             ["📈 Posição no Google: não consegui ler o Search Console (chave JSON inválida)"])

    def test_unexpected_error_never_raises(self):
        with patch("search_console.fetch", side_effect=KeyError("x")):
            lines = sc.search_console_lines(MONDAY)
        self.assertIn("erro inesperado", lines[0])

    def test_failure_is_retried_after_short_cache(self):
        self.google.query_status = 500
        sc.summary(MONDAY)
        self.google.query_status = 200
        self.assertFalse(sc.summary(MONDAY)["ok"])         # ainda no cache curto
        key = next(iter(sc._cache))
        stored, ttl, result = sc._cache[key]
        sc._cache[key] = (stored - ttl - 1, ttl, result)
        self.assertTrue(sc.summary(MONDAY)["ok"])


class Report(SearchConsoleBase):
    def setUp(self):
        super().setUp()
        from app import create_app
        folder = self.enterContext(TemporaryDirectory())
        self.app = create_app(dict(TESTING=True, SECRET_KEY="teste", DATABASE=Path(folder) / "site.db", APP_DATA_DIR=folder,
                                   OWNER_GOOGLE_SUB="dono"))

    def report(self, now):
        import notify
        from core import get_db
        with self.app.app_context():
            db = get_db()
            with db:                # pior caso: três produtos de nome comprido e avaliações pendentes
                for i in range(3):
                    db.execute("INSERT INTO shop_products(slug,name,price_cents,active,stock,sort) VALUES(?,?,100,1,5,?)",
                               (f"produto-{i}", "Bíblia de Bolso NFC Edição Especial Capa Couro " + str(i), -10 + i))
            return notify.report(db, False, now=now)

    def test_monday_report_has_the_section_and_stays_short(self):
        self.google.watch_rows = []          # todas "sem aparições": linhas mais compridas
        text = self.report(MONDAY)
        self.assertIn("Pedidos pagos hoje", text)
        self.assertIn("📈 Posição no Google 12/12–18/12", text)
        self.assertIn("salmo 91: sem aparições", text)
        self.assertLess(len(text), 900, text)

    def test_monday_report_with_full_data_stays_short(self):
        text = self.report(MONDAY)
        self.assertIn("salmo 91: 7,3 ↑1,2", text)
        self.assertLess(len(text), 900, text)

    def test_tuesday_report_has_no_section(self):
        text = self.report(TUESDAY)
        self.assertNotIn("Google", text)
        self.assertEqual(self.post.call_count, 0)

    def test_report_survives_a_broken_section(self):
        with patch("search_console.search_console_lines", side_effect=RuntimeError("quebrou")):
            self.assertIn("Pedidos pagos hoje", self.report(MONDAY))

    def test_admin_metrics_page_shows_the_card(self):
        with patch("search_console.datetime") as clock:
            clock.now.return_value = MONDAY
            page = self._admin_page()
        self.assertIn("Posição no Google", page)
        self.assertIn("sem aparições", page)
        self.assertIn("salmo 91", page)

    def test_admin_metrics_page_without_key(self):
        with patch.dict(os.environ, {"GSC_SERVICE_ACCOUNT_JSON": ""}):
            page = self._admin_page()
        self.assertIn("Falta ligar o Search Console", page)

    def _admin_page(self):
        from core import get_db
        with self.app.app_context():
            db = get_db()
            with db:
                db.execute("INSERT INTO users(google_sub,email,name,phone_e164) VALUES('dono','dono@example.invalid','Dono','+5511987654321')")
                user_id = db.execute("SELECT id FROM users WHERE google_sub='dono'").fetchone()[0]
        client = self.app.test_client()
        with client.session_transaction() as session:
            session["user_id"] = user_id
        reply = client.get("/ademir/metricas")
        self.assertEqual(reply.status_code, 200, reply.get_data(as_text=True)[:500])
        return reply.get_data(as_text=True)


class LongReportSplits(TestCase):
    """O relatório de segunda pode passar de 900 caracteres (limite do modelo do WhatsApp): sai em mais de uma mensagem."""

    def test_long_text_goes_in_parts_between_lines(self):
        import notify
        text = "\n".join(f"linha {i:03d} " + "x" * 60 for i in range(40))
        parts = notify._parts(text)
        self.assertGreater(len(parts), 1)
        self.assertTrue(all(len(p.replace("\n", " · ")) <= notify.MESSAGE_LIMIT for p in parts))
        self.assertTrue(parts[1].startswith(f"(2/{len(parts)}) "))
        rejoined = [line for p in parts for line in p.split("\n")]
        self.assertEqual([line.split(") ", 1)[-1] if line.startswith("(") else line for line in rejoined], text.split("\n"))
        self.assertEqual(notify._parts("curto\ntexto"), ["curto\ntexto"])

    def test_send_now_posts_every_part(self):
        import notify
        sent = []
        text = "\n".join("y" * 80 for _ in range(30))
        with patch("notify.configured", return_value=True), \
                patch("notify._post", side_effect=lambda t: (sent.append(t) or True, "")):
            self.assertEqual(notify.send_now(text), (True, ""))
        self.assertEqual(sent, notify._parts(text))
        with patch("notify.configured", return_value=True), \
                patch("notify._post", side_effect=[(True, ""), (False, "HTTP 400"), (True, ""), (True, "")]):
            ok, error = notify.send_now(text)
        self.assertTrue(ok)
        self.assertIn("parte 2: HTTP 400", error)
