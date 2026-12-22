"""Correções da auditoria de dezembro: cabeçalhos, SEO, limites e textos."""
import io
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import donations
import panel
from app import create_app
from core import get_db


class AuditFixesTest(TestCase):
    def setUp(self):
        directory = self.enterContext(TemporaryDirectory())
        self.app = create_app(dict(TESTING=True, SECRET_KEY="somente-no-teste",
                                   DATABASE=Path(directory) / "test.sqlite3"))
        with self.app.app_context():
            db = get_db()
            with db:
                for n in (1, 2):
                    db.execute("INSERT INTO users(google_sub,email,name,phone_e164) VALUES(?,?,?,'+5511987654321')",
                               (f"s{n}", f"u{n}@example.invalid", f"Ana {n}"))
        self.visitor = self.app.test_client()

    def client_for(self, user_id):
        client = self.app.test_client()
        with client.session_transaction() as session:
            session["user_id"] = user_id
            session["_csrf"] = f"csrf-{user_id}"
        return client

    def test_security_headers(self):
        self.assertNotIn("Strict-Transport-Security", self.visitor.get("/").headers)        # local, sem https
        self.app.config["SESSION_COOKIE_SECURE"] = True                                      # como na produção
        response = self.visitor.get("/")
        self.assertIn("microphone=(self)", response.headers["Permissions-Policy"])
        self.assertIn("max-age=", response.headers["Strict-Transport-Security"])

    def test_sitemap_has_no_page_that_redirects_to_login(self):
        self.assertNotIn("/afiliados", self.visitor.get("/sitemap.xml").get_data(as_text=True))

    def test_error_pages_have_their_own_title(self):
        html = self.visitor.get("/nao-existe-mesmo").get_data(as_text=True)
        self.assertIn("<title>Página não encontrada", html)
        self.assertNotIn("Atendimento", html)

    def test_product_page_has_one_meta_description(self):
        self.assertEqual(self.visitor.get("/loja/biblia-nfc").get_data(as_text=True).count('name="description"'), 1)

    def test_privacy_text_says_we_respect_do_not_track(self):
        html = self.visitor.get("/privacidade").get_data(as_text=True)
        self.assertIn("Respeitamos o sinal", html)
        self.assertNotIn("Não respeitamos", html)

    def test_offline_page_never_shows_the_account_of_whoever_installed_the_worker(self):
        html = self.client_for(1).get("/offline").get_data(as_text=True)
        self.assertNotIn("Sair da conta", html)
        self.assertNotIn("streak-chip", html)

    def test_cents_survives_infinity(self):
        self.assertIsNone(donations._cents("inf"))
        self.assertIsNone(donations._cents("1e999"))
        self.assertEqual(donations._cents("25,50"), 2550)

    def test_huge_avatar_is_refused_before_decoding(self):
        from PIL import Image
        buf = io.BytesIO()
        Image.new("1", (5000, 5000)).save(buf, "PNG")               # 25 Mpx
        with self.assertRaises(ValueError):
            panel._process_image(buf.getvalue())

    def test_unknown_prayer_invites_are_rate_limited(self):
        client = self.client_for(1)
        with client.session_transaction() as session:
            token = session["_csrf"]
        codes = []
        for attempt in range(20):
            codes.append(client.post("/oracao/grupos/entrar", data={"code": f"{attempt:08x}", "csrf_token": token}).status_code)
        self.assertEqual(codes[0], 303)
        self.assertEqual(codes[-1], 429)

    def test_non_ascii_cron_token_is_not_a_server_error(self):
        self.app.config["TESTING"] = True
        self.assertIn(self.visitor.get("/loja/tarefas?token=çãõ").status_code, (404,))

    def test_risk_triage_catches_plain_wording_and_ignores_idioms(self):
        import helpme
        for text in ("tenho vontade de morrer", "vou tirar minha própria vida", "cansei de viver", "não quero mais existir"):
            self.assertEqual(helpme.risk_kind(text), "crisis", text)
        for text in ("meu marido me espanca", "ele me agride"):
            self.assertEqual(helpme.risk_kind(text), "abuse", text)
        for text in ("vou morrer de rir", "estou morrendo de saudade", "ansioso com a prova"):
            self.assertIsNone(helpme.risk_kind(text), text)

    def test_parallel_voice_sessions_are_closed_with_their_real_duration(self):
        import time
        import realtime
        now = int(time.time())
        with self.app.app_context():
            db = get_db()
            with db:
                for started in (now - 300, now - 100000):
                    db.execute("INSERT INTO ai_usage(ts,day,user_id,kind,model,status,is_paid,voice) VALUES(?,?,?,?,?,?,?,1)",
                               (started, "2026-12-15", 1, "realtime", "gpt-realtime", "open", 0))
            realtime._close_open_sessions(db, 1, now)
            rows = db.execute("SELECT seconds,status FROM ai_usage WHERE kind='realtime' ORDER BY ts").fetchall()
        self.assertEqual([r["status"] for r in rows], ["ok", "ok"])
        self.assertEqual(rows[1]["seconds"], 300)                      # a recente conta o tempo real
        self.assertLessEqual(rows[0]["seconds"], 11 * 60)              # a esquecida conta no máximo o teto

    def test_gigantic_ids_are_a_404_not_a_500(self):
        for path in ("/biblia/versiculo/99999999999999999999999", "/avatar/99999999999999999999999", "/estudar/99999999999999999999999"):
            self.assertEqual(self.visitor.get(path).status_code, 404, path)

    def test_policy_page_identifies_the_seller_and_keeps_the_seven_days(self):
        with self.app.app_context():
            db = get_db()
            with db:          # o documento vem do painel, nunca do código
                db.execute("INSERT INTO shop_settings(key,value) VALUES('seller_doc','CPF 000.000.001-91')")
        html = self.visitor.get("/loja/trocas-e-garantia").get_data(as_text=True)
        self.assertIn("CPF 000.000.001-91", html)
        self.assertIn("lobbyprint3d@gmail.com", html)
        self.assertIn("7 dias", html)
        self.assertIn("30 dias de garantia", html)
        self.assertIn("/loja/trocas-e-garantia", self.visitor.get("/").get_data(as_text=True))

    def test_checkout_names_the_seller(self):
        buyer = self.client_for(2)
        buyer.post("/loja/carrinho/adicionar", data={"slug": "biblia-nfc", "qty": 1, "csrf_token": "x"})
        with buyer.session_transaction() as session:
            session["_csrf"] = "t"
        buyer.post("/loja/carrinho/adicionar", data={"slug": "biblia-nfc", "qty": 1, "csrf_token": "t"})
        html = buyer.get("/loja/finalizar").get_data(as_text=True)
        self.assertIn("Vendido por", html)

    def test_client_ip_comes_from_cloudflare_not_from_forwarded_for(self):
        from core import client_ip
        with self.app.test_request_context("/", headers={"X-Forwarded-For": "6.6.6.6", "CF-Connecting-IP": "187.1.2.3"}):
            self.assertEqual(client_ip(), "187.1.2.3")
        with self.app.test_request_context("/", headers={"X-Forwarded-For": "6.6.6.6"}, environ_base={"REMOTE_ADDR": "10.0.0.5"}):
            self.assertEqual(client_ip(), "10.0.0.5")


class SellerDocumentTest(TestCase):
    def test_no_personal_document_is_written_in_the_code(self):
        import re
        import shop
        self.assertEqual(shop.DEFAULT_SETTINGS["seller_doc"], "")
        source = (Path(__file__).resolve().parent.parent / "shop.py").read_text(encoding="utf-8")
        self.assertIsNone(re.search(r"\d{3}\.\d{3}\.\d{3}-\d{2}", source))
