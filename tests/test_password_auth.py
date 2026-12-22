"""Exercita as rotas públicas de autenticação com sessões e banco descartáveis."""
from pathlib import Path
from concurrent.futures import Future, ThreadPoolExecutor
from threading import Barrier
import os
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlsplit

from werkzeug.security import check_password_hash

import accounts
import password_auth
from app import create_app
from core import get_db


class PasswordAccess(TestCase):
    def setUp(self):
        folder = self.enterContext(TemporaryDirectory())
        self.app = create_app(dict(TESTING=True, SECRET_KEY="apenas-teste",
                                   OWNER_GOOGLE_SUB="subject-google-dono",
                                   DATABASE=Path(folder) / "acesso.sqlite3"))
        self.client = self.app.test_client()
        self.password = "uma frase longa com 🌿"
        self.data = dict(username="leitor.local", email="Leitor+Site@Example.test",
                         phone="(11) 98765-4321",
                         password=self.password, accept_policies="yes", next="/biblioteca")

    def post(self, endpoint, values=None, client=None):
        client = client or self.client
        # O token da sessão anterior é descartado ao trocar de identidade.
        # Cada envio simula um novo formulário emitido pela mesma sessão.
        with client.session_transaction() as cookie:
            csrf = cookie.setdefault("_csrf", "csrf-formulario-local")
        return client.post(endpoint, data={**(values or {}), "csrf_token":csrf})

    def signup(self, **changes):
        return self.post("/auth/senha/cadastro", {**self.data, **changes})

    def login(self, client=None, **changes):
        values = dict(login="leitor.local", password=self.password, next="/biblioteca")
        return self.post("/auth/senha/entrar", {**values, **changes}, client)

    def test_guest_cart_survives_signup_and_login_without_creating_an_order(self):
        self.post("/loja/carrinho/adicionar", dict(slug="biblia-nfc", qty=2))
        cart = self.client.get("/loja/carrinho")
        self.assertIn("Entrar ou criar conta para finalizar", cart.get_data(as_text=True))
        with patch("billing._stripe") as stripe:
            for path, method, destination in (
                ("/loja/finalizar", "get", "/loja/finalizar"),
                ("/loja/finalizar", "post", "/loja/finalizar"),
                ("/checkout", "post", "/assinatura"),
                ("/loja/pedido/antigo/pagar", "post", "/loja/pedido/antigo"),
            ):
                response = self.client.get(path) if method == "get" else self.post(path)
                redirect_url = urlsplit(response.location)
                self.assertEqual(redirect_url.path, "/entrar")
                self.assertEqual(parse_qs(redirect_url.query)["next"], [destination])
            stripe.assert_not_called()
        with self.app.app_context():
            self.assertEqual(get_db().execute("SELECT count(*) FROM shop_orders").fetchone()[0], 0)
        dest = "/loja/finalizar"
        self.assertEqual(self.signup(next=dest).location, dest)
        self.assertEqual(self.client.get(dest).status_code, 200)
        with self.client.session_transaction() as s:
            self.assertEqual(s["cart"]["biblia-nfc"], 2)
        self.post("/sair")
        with self.client.session_transaction() as s:
            self.assertNotIn("cart", s)
        self.post("/loja/carrinho/adicionar", dict(slug="biblia-nfc", qty=1))
        self.assertEqual(self.login(next=dest).location, dest)
        self.assertEqual(self.client.get(dest).status_code, 200)
        with self.client.session_transaction() as s:
            self.assertEqual(s["cart"]["biblia-nfc"], 1)

    def test_referral_link_survives_login_like_the_cart(self):
        self.post("/loja/carrinho/adicionar", dict(slug="biblia-nfc", qty=1))
        with self.client.session_transaction() as s:
            s["ref"] = "amigo"
        self.signup(next="/loja/finalizar")
        with self.client.session_transaction() as s:
            self.assertEqual(s.get("ref"), "amigo")
            self.assertEqual(s["cart"]["biblia-nfc"], 1)

    def test_signup_and_login_by_both_identifiers(self):
        with self.client.session_transaction() as s:
            s["cookie_choice"] = "essential"
            s["last_verse"] = 7
        result = self.signup()
        self.assertEqual(result.location, "/biblioteca")
        with self.app.app_context():
            db = get_db()
            user = db.execute("SELECT * FROM users").fetchone()
            credential = db.execute("SELECT * FROM password_credentials").fetchone()
            self.assertEqual(user["auth_provider"], "password")
            self.assertEqual(user["phone_e164"], "+5511987654321")
            self.assertEqual(user["id"], credential["user_id"])
            self.assertEqual(credential["email_key"], "leitor+site@example.test")
            self.assertTrue(check_password_hash(credential["password_hash"], self.password))
            self.assertIn("scrypt:", credential["password_hash"])
            self.assertNotIn(self.password, credential["password_hash"])
            self.assertEqual(db.execute("SELECT version FROM account_consents").fetchone()[0],
                             accounts.POLICY_VERSION)
        for login in ("LEITOR.LOCAL", "LEITOR+SITE@example.test"):
            self.post("/sair")
            self.assertEqual(self.login(login=login).location, "/biblioteca")
            self.assertEqual(self.client.get("/ademir").status_code, 403)
            with self.client.session_transaction() as s:
                self.assertEqual(s["user_id"], user["id"])
                self.assertEqual(s["last_verse"], 7)
                self.assertEqual(s["cookie_choice"], "essential")
                self.assertNotEqual(s.get("_csrf"), "csrf-formulario-local")

    def test_signup_and_uniqueness_are_atomic(self):
        # Recusar um cadastro inválido ou repetido não cria registros pessoais
        # nem altera o contador histórico. Dois aliases locais são exclusivos.
        self.assertEqual(self.client.post("/auth/senha/cadastro", data=self.data).status_code, 400)
        for changes in (dict(accept_policies=""), dict(username="a"), dict(email="inválido"), dict(password="curta"),
                        dict(phone=""), dict(phone="11 3333-4444"), dict(phone="banana")):
            self.assertEqual(self.signup(**changes).status_code, 422)
        self.signup()
        self.post("/sair")
        self.signup(username="LEITOR.LOCAL", email="outra@example.test", password="uma senha diferente")
        self.signup(username="outra_pessoa", email="leitor+site@EXAMPLE.test")
        with self.app.app_context():
            db = get_db()
            self.assertEqual(db.execute("SELECT COUNT(*) FROM users").fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT created FROM account_totals").fetchone()[0], 1)
        with self.client.session_transaction() as s:
            self.assertNotIn("user_id", s)

    def test_mobile_names_copied_phone_and_old_login(self):
        # Copiar dos contatos pode trazer espaço inseparável e traço Unicode.
        self.assertEqual(self.signup(username="João da Silva", phone="(11)\u00a098765–4321").location,
                         "/biblioteca")
        self.post("/sair")
        self.assertEqual(self.login(login="JOA\u0303O DA SILVA").location, "/biblioteca")
        self.post("/sair")
        self.assertEqual(self.login(login=self.data["email"]).location, "/biblioteca")
        self.assertEqual(self.signup(username="JOÃO DA SILVA", email="outro@example.test").status_code, 409)
        with self.app.app_context():
            db = get_db()
            self.assertEqual(db.execute("SELECT name FROM users").fetchone()[0], "João da Silva")
            self.assertEqual(db.execute("SELECT count(*) FROM password_credentials").fetchone()[0], 1)

    def test_signup_shows_field_errors_without_replaying_password(self):
        response = self.signup(username="Leitor QA", phone="123", password="segredo")
        html = response.get_data(as_text=True)
        self.assertEqual(response.status_code, 422)
        for visible in ("Confira os campos", 'id="phone-error"', 'id="password-error"',
                        'value="Leitor QA"', 'value="123"', self.data["email"], 'checked', 'autofocus'):
            self.assertIn(visible, html)
        self.assertNotIn("segredo", html)
        with self.app.app_context():
            self.assertEqual(get_db().execute("SELECT count(*) FROM password_limits").fetchone()[0], 0)
        self.assertEqual(self.signup(username="Leitor QA").location, "/biblioteca")
        self.post("/sair")
        duplicate = self.signup(username="Leitor QA", email="nova@example.test")
        self.assertEqual(duplicate.status_code, 409)
        self.assertIn("recupere a senha", duplicate.get_data(as_text=True))
        self.assertNotIn(self.password, duplicate.get_data(as_text=True))

    def test_signup_reports_unconfirmed_database_write_without_losing_form(self):
        import sqlite3
        # O banco indisponível precisa produzir uma mensagem acionável; falhas
        # de transporte podem chegar inclusive depois de um commit remoto.
        with patch("password_auth._consume", side_effect=sqlite3.OperationalError("indisponível")):
            failed = self.signup(username="Leitora QA")
        self.assertEqual(failed.status_code, 503)
        self.assertIn("Tentar entrar", failed.get_data(as_text=True))
        self.assertIn('value="Leitora QA"', failed.get_data(as_text=True))

    def test_legacy_social_profile_is_not_claimed_by_its_email(self):
        with self.app.app_context():
            db = get_db()
            with db:
                db.execute("INSERT INTO users(google_sub,email,name) VALUES(?,?,?)",
                           ("subject-google-dono", self.data["email"], "Dono original"))
        self.signup()
        with self.app.app_context():
            rows = get_db().execute("SELECT id,name,auth_provider FROM users ORDER BY id").fetchall()
            self.assertEqual(len(rows), 2)
            self.assertEqual(rows[0]["name"], "Dono original")
            self.assertEqual(rows[0]["auth_provider"], "google")
        with self.client.session_transaction() as s:
            self.assertEqual(s["user_id"], rows[1]["id"])
        self.assertEqual(self.client.get("/ademir").status_code, 403)

    def test_old_account_keeps_its_library_destination_and_can_correct_phone(self):
        self.signup()
        destination = "/biblioteca?aba=historico"
        with self.app.app_context():
            db = get_db()
            with db:
                db.execute("UPDATE users SET phone_e164=NULL")
                db.execute("DELETE FROM account_consents")
        # Inclusive o cookie emitido antes da migração passa pela tela de
        # conclusão, sem perder os parâmetros da página que tentou abrir.
        before = urlsplit(self.client.get(destination).location)
        self.assertEqual(before.path, "/conta/celular")
        self.assertEqual(parse_qs(before.query)["next"], [destination])
        self.assertEqual(self.client.get("/privacidade").status_code, 200)
        self.post("/sair")
        via_login = self.login(next=destination)
        self.assertEqual(via_login.location, before.geturl())
        self.assertIn('type="tel"', self.client.get(via_login.location).get_data(as_text=True))
        form = dict(next=destination, phone="+1 202 555 0123")
        self.assertEqual(self.post("/conta/celular", form).status_code, 400)
        self.assertEqual(self.post("/conta/celular", {**form, "phone":"444", "accept_policies":"yes"}).status_code, 400)
        with self.app.app_context():
            self.assertIsNone(get_db().execute("SELECT phone_e164 FROM users").fetchone()[0])
        self.assertEqual(self.post("/conta/celular", {**form, "accept_policies":"yes"}).location, destination)
        self.assertEqual(self.client.get(destination).status_code, 200)
        self.assertIn("+12025550123", self.client.get("/conta").get_data(as_text=True))
        corrected = self.post("/conta/celular", dict(phone=self.data["phone"], next="//fora.invalid"))
        self.assertEqual(corrected.location, "/conta")
        self.assertIn("+5511987654321", self.client.get("/conta").get_data(as_text=True))

    def test_only_owner_sees_contact_details_of_other_profiles(self):
        self.signup()
        owner_client = self.app.test_client()
        with self.app.app_context():
            db = get_db()
            with db:
                owner_id = db.execute("""INSERT INTO users(google_sub,email,name,phone_e164)
                    VALUES('subject-google-dono','dono@example.test','Responsável','+12025550123')""").lastrowid
        with owner_client.session_transaction() as cookie:
            cookie["user_id"] = owner_id
        admin = owner_client.get("/ademir")
        self.assertEqual(admin.status_code, 200)
        for detail in ("leitor.local", self.data["email"], "+5511987654321", "Licença de estudo"):
            self.assertIn(detail, admin.get_data(as_text=True))
        self.assertEqual(self.client.get("/ademir").status_code, 403)
        self.assertNotIn("+12025550123", self.client.get("/conta").get_data(as_text=True))

    def test_public_stylesheet_skips_account_lookup_even_while_logged_in(self):
        self.signup()
        with patch("accounts.get_db", side_effect=AssertionError("CSS consultou o cadastro")):
            with self.client.get("/static/site.css") as stylesheet:
                self.assertEqual(stylesheet.status_code, 200)
                self.assertNotIn("Cookie", stylesheet.vary)

    def test_limit_survives_switch_of_identifier_and_expires(self):
        self.signup()
        self.post("/sair")
        with patch.object(password_auth, "LOGIN_BY_ACCOUNT", 2), patch.object(password_auth, "time") as clock:
            clock.return_value = 100_000
            for name in (self.data["username"], self.data["email"]):
                self.assertEqual(urlsplit(self.login(login=name, password="senha errada").location).path, "/entrar")
            blocked = self.login()
            self.assertEqual(blocked.status_code, 429)
            self.assertEqual(blocked.headers["Retry-After"], str(password_auth.WINDOW))
            clock.return_value += password_auth.WINDOW + 1
            self.assertEqual(self.login().location, "/biblioteca")

    def test_local_session_refreshes_policy_without_creating_new_account(self):
        self.signup()
        self.post("/sair")
        with patch.object(accounts, "POLICY_VERSION", "revisao-seguinte"):
            renew = self.login()
            self.assertEqual(parse_qs(urlsplit(renew.location).query)["aceite"], ["1"])
            with self.client.session_transaction() as s:
                self.assertNotIn("user_id", s)
            self.assertEqual(self.login(accept_policies="yes").location, "/biblioteca")
        with self.app.app_context():
            self.assertEqual(get_db().execute("SELECT COUNT(*) FROM account_consents").fetchone()[0], 2)
            self.assertEqual(get_db().execute("SELECT created FROM account_totals").fetchone()[0], 1)

    def test_render_ingress_separates_browsers_and_persists_only_opaque_keys(self):
        with (patch.dict(os.environ, {"RENDER":"true"}), patch.object(password_auth, "SIGNUP_BY_ADDRESS", 1),
              patch.dict(password_auth.RENDER_BURST, {"signup":2})):
            for index in range(3):
                client = self.app.test_client()
                with client.session_transaction() as s:
                    s["_csrf"] = f"sessao-{index}"
                data = {**self.data, "username":f"leitor{index}", "email":f"leitor{index}@example.test",
                        "csrf_token":f"sessao-{index}"}
                reply = client.post("/auth/senha/cadastro", data=data,
                                    environ_overrides={"REMOTE_ADDR":"10.0.0.7"})
                if index < 2:
                    self.assertEqual(reply.location, "/biblioteca")
                else:
                    self.assertEqual(reply.status_code, 429)
        with self.app.app_context():
            rows = get_db().execute("SELECT bucket FROM password_limits").fetchall()
            self.assertEqual(len(rows), 3)
            for row in rows:
                self.assertRegex(row["bucket"], r"^[0-9a-f]{64}$")

    def test_render_limits_each_cloudflare_address_even_with_new_sessions(self):
        """Um robô que troca de sessão não esgota sozinho o teto geral de cadastros."""
        with (patch.dict(os.environ, {"RENDER":"true"}), patch.object(password_auth, "SIGNUP_BY_ADDRESS", 1),
              patch.dict(password_auth.RENDER_BURST, {"signup":5})):
            replies = []
            for index, address in enumerate(("203.0.113.9", "203.0.113.9", "198.51.100.4")):
                client = self.app.test_client()
                with client.session_transaction() as s:
                    s["_csrf"] = f"robo-{index}"
                data = {**self.data, "username":f"robo{index}", "email":f"robo{index}@example.test",
                        "csrf_token":f"robo-{index}"}
                replies.append(client.post("/auth/senha/cadastro", data=data,
                                           headers={"CF-Connecting-IP":address},
                                           environ_overrides={"REMOTE_ADDR":"10.0.0.7"}))
        self.assertEqual(replies[0].location, "/biblioteca")
        self.assertEqual(replies[1].status_code, 429)
        self.assertEqual(replies[2].location, "/biblioteca")

    def test_trap_field_refuses_signup_without_spending_the_limit(self):
        with patch.object(password_auth, "_hash_password") as hashing:
            reply = self.signup(endereco_do_site="http://spam.example")
        self.assertEqual(reply.status_code, 422)
        hashing.assert_not_called()
        with self.app.app_context():
            db = get_db()
            self.assertEqual(db.execute("SELECT COUNT(*) FROM users").fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM password_limits").fetchone()[0], 0)
        self.assertIn(b'name="endereco_do_site"', self.client.get("/cadastro").data)
        self.assertEqual(self.signup().location, "/biblioteca")

    def test_busy_hash_slots_answer_try_again_instead_of_waiting_forever(self):
        self.signup()
        with (patch.object(password_auth, "HASH_WAIT", 0.01),
              patch.object(password_auth.HASH_SLOTS, "acquire", return_value=False)):
            reply = self.login(client=self.app.test_client())
        self.assertEqual(reply.status_code, 503)
        self.assertEqual(self.login(client=self.app.test_client()).location, "/biblioteca")

    def test_changing_password_revokes_other_browsers(self):
        self.signup()
        other = self.app.test_client()
        self.login(client=other)
        new = "nova frase bem comprida 🌿"
        self.post("/conta/senha", dict(current_password="incorreta", new_password=new))
        self.assertEqual(other.get("/biblioteca").status_code, 200)
        self.post("/conta/senha", dict(current_password=self.password, new_password=new))
        self.assertEqual(self.client.get("/biblioteca").status_code, 200)
        self.assertEqual(urlsplit(other.get("/biblioteca").location).path, "/entrar")
        self.assertEqual(urlsplit(self.login(client=other).location).path, "/entrar")
        self.assertEqual(self.login(client=other, password=new, next="//fora.invalid").location, "/conta")
        self.post("/conta/excluir", dict(confirmation="EXCLUIR"))
        with self.app.app_context():
            self.assertIsNone(get_db().execute("SELECT * FROM password_credentials").fetchone())

    def recovery_mailbox(self):
        """Usa a rota e o formato real da API. Só o transporte externo é simulado."""
        mailbox = []
        self.app.config.update(RESEND_API_KEY="re_teste", PASSWORD_EMAIL_FROM="contas@example.test",
                               PUBLIC_BASE_URL="https://biblia.example.test")

        def send(url, *, headers, json, timeout, allow_redirects):
            self.assertEqual(url, "https://api.resend.com/emails")
            self.assertFalse(allow_redirects)
            mailbox.append(json)
            return Mock(status_code=200, json=lambda: {"id":"entrega-simulada"})

        def run_now(func, *args):
            # Em produção uma thread envia. Executá-la aqui já deixa o e-mail
            # disponível para o teste, sem depender de esperas artificiais.
            done = Future()
            done.set_result(func(*args))
            return done

        self.enterContext(patch("password_auth.requests.post", side_effect=send))
        self.enterContext(patch.object(password_auth.MAIL_POOL, "submit", side_effect=run_now))
        return mailbox

    def request_reset(self, mailbox):
        result = self.post("/esqueci-a-senha", {"email": self.data["email"]})
        self.assertEqual(result.status_code, 303)
        email = mailbox[-1]
        self.assertEqual(email["to"], ["Leitor+Site@example.test"])
        link = next(line for line in email["text"].splitlines() if line.startswith("https://"))
        parts = urlsplit(link)
        self.assertEqual(parts.netloc, "biblia.example.test")
        self.assertEqual(parts.path, "/redefinir-senha")
        self.assertEqual(parts.query, "")
        return parts.fragment

    def reset_form(self, token, password="nova frase segura de teste"):
        return {"token": token, "new_password": password, "repeat_password": password}

    def test_reset_delivered_once_persists_and_revokes_sessions(self):
        self.signup()
        mailbox = self.recovery_mailbox()
        old_session = self.app.test_client()
        self.login(client=old_session)
        code = self.request_reset(mailbox)
        another_code = self.request_reset(mailbox)
        form = self.reset_form(code)
        self.assertEqual(self.client.post("/redefinir-senha", data=form).status_code, 400)  # sem CSRF
        self.assertEqual(self.post("/redefinir-senha", {**form, "repeat_password":"diferente"}).status_code, 400)
        self.assertEqual(self.post("/redefinir-senha", self.reset_form(code, self.password)).status_code, 400)
        self.assertEqual(self.post("/redefinir-senha", form).location, "/entrar")
        self.assertEqual(self.post("/redefinir-senha", form).status_code, 400)
        self.assertEqual(self.post("/redefinir-senha", self.reset_form(another_code)).status_code, 400)
        self.assertEqual(urlsplit(old_session.get("/conta").location).path, "/entrar")
        self.assertEqual(urlsplit(self.login().location).path, "/entrar")
        self.assertEqual(self.login(password=form["new_password"]).location, "/biblioteca")
        with self.app.app_context():
            credential = get_db().execute("SELECT version,password_hash FROM password_credentials").fetchone()
            self.assertEqual(credential["version"], 2)
            self.assertTrue(check_password_hash(credential["password_hash"], form["new_password"]))

    def test_expiration_tampering_change_and_deletion(self):
        self.signup()
        mailbox = self.recovery_mailbox()
        # Avançar o relógio do Flask invalidaria também os cookies desse
        # navegador. Emitimos apenas o token de teste com data antiga.
        with self.app.app_context(), patch("itsdangerous.timed.TimestampSigner.get_timestamp", return_value=100):
            old = password_auth._reset_signer().dumps([1, 1, "aleatorio"])
        self.assertEqual(self.post("/redefinir-senha", self.reset_form(old)).status_code, 400)
        valid = self.request_reset(mailbox)
        self.assertEqual(self.post("/redefinir-senha", self.reset_form(valid+"abc")).status_code, 400)
        self.post("/conta/senha", {"current_password": self.password, "new_password":"outra senha segura local"})
        self.assertEqual(self.post("/redefinir-senha", self.reset_form(valid)).status_code, 400)
        before_deletion = self.request_reset(mailbox)
        self.post("/conta/excluir", {"confirmation":"ERRADO"})
        self.assertEqual(self.client.get("/conta").status_code, 200)
        self.post("/conta/excluir", {"confirmation":"EXCLUIR"})
        self.assertEqual(self.post("/redefinir-senha", self.reset_form(before_deletion)).status_code, 400)
        with self.app.app_context():
            self.assertIsNone(get_db().execute("SELECT id FROM users").fetchone())
            self.assertEqual(get_db().execute("SELECT created FROM account_totals").fetchone()[0], 1)

    def test_delivery_unconfigured_failure_and_unknown_identity(self):
        self.signup()
        self.app.config.update(RESEND_API_KEY="", PASSWORD_EMAIL_FROM="")
        unavailable = self.client.get("/esqueci-a-senha")
        self.assertEqual(unavailable.status_code, 503)
        self.assertIn("/privacidade#contato", unavailable.get_data(as_text=True))
        self.assertEqual(self.post("/esqueci-a-senha", {"email": self.data["email"]}).status_code, 503)
        mailbox = self.recovery_mailbox()
        with self.app.app_context():
            db = get_db()
            with db:
                db.execute("INSERT INTO users(google_sub,email,name) VALUES('abc','social@example.test','Social')")
        with self.assertLogs(self.app.logger, level="WARNING") as logs:
            for email in ("Social@Example.test", "sem-conta@example.test"):
                self.assertEqual(self.post("/esqueci-a-senha", {"email": email}).status_code, 303)
        # A conta Google recebe o caminho de volta, sem link de senha. O
        # endereço sem conta não recebe nada, e o log não traz nenhum dos dois.
        self.assertEqual(len(mailbox), 1)
        self.assertEqual(mailbox[0]["to"], ["social@example.test"])
        self.assertIn("você entra com o Google", mailbox[0]["text"])
        self.assertIn("https://biblia.example.test/entrar", mailbox[0]["text"])
        self.assertNotIn("redefinir-senha", mailbox[0]["text"])
        self.assertIn("conta google", logs.output[0])
        self.assertIn("sem conta", logs.output[1])
        self.assertNotIn("social@", " ".join(logs.output).lower())
        mailbox.clear()
        with (self.assertLogs(self.app.logger, level="WARNING") as logs,
              patch("password_auth.requests.post", return_value=Mock(status_code=403))):
            self.assertEqual(self.post("/esqueci-a-senha", {"email": self.data["email"]}).status_code, 303)
        self.assertIn("HTTP 403", logs.output[0])
        self.assertNotIn("leitor", logs.output[0].lower())
        self.assertEqual(mailbox, [])
        self.assertNotIn("re_teste", logs.output[0])
        self.assertEqual(self.post("/esqueci-a-senha", {"email":"invalido"}).status_code, 400)

    def test_reset_quota_and_delete_with_subscription(self):
        self.signup()
        mailbox = self.recovery_mailbox()
        for _ in range(4):
            self.assertEqual(self.post("/esqueci-a-senha", {"email": self.data["email"]}).status_code, 303)
        self.assertEqual(len(mailbox), 3)
        self.app.config["STRIPE_SECRET_KEY"] = "sk_test_exemplo"
        with self.app.app_context():
            db = get_db()
            with db:
                db.execute("""INSERT INTO billing_orders
                    (id,user_id,created,offer_revision,payload,state,customer,subscription,sub_status)
                    VALUES('pedido',1,0,1,'{}','complete','cliente','assinatura','active')""")
        self.post("/conta/excluir", {"confirmation":"EXCLUIR"})
        self.assertEqual(self.client.get("/conta").status_code, 200)
        with self.app.app_context():
            db = get_db()
            with db:
                db.execute("UPDATE billing_orders SET sub_status='canceled'")
        self.post("/conta/excluir", {"confirmation":"EXCLUIR"})
        with self.app.app_context():
            self.assertIsNone(get_db().execute("SELECT * FROM password_credentials").fetchone())
            self.assertIsNone(get_db().execute("SELECT user_id FROM billing_orders").fetchone()[0])

    def test_two_browsers_cannot_consume_the_same_reset(self):
        self.signup()
        token = self.request_reset(self.recovery_mailbox())
        gate = Barrier(2, timeout=5)
        real_hash = password_auth.generate_password_hash
        def together(secret, *, method):
            # Ambos os POSTs já verificaram token e versão. Depois dessa
            # barreira eles competem para confirmar no mesmo arquivo de banco.
            gate.wait()
            return real_hash(secret, method=method)
        def submit(secret):
            browser = self.app.test_client()
            return self.post("/redefinir-senha", self.reset_form(token, secret), browser).status_code
        with patch("password_auth.generate_password_hash", side_effect=together), ThreadPoolExecutor(2) as pool:
            results = list(pool.map(submit, ["senha segura do navegador A", "senha segura do navegador B"]))
        self.assertEqual(sorted(results), [303, 400])
        with self.app.app_context():
            self.assertEqual(get_db().execute("SELECT version FROM password_credentials").fetchone()[0], 2)
