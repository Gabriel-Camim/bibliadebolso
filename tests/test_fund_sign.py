"""Arrecadação, etapa 3: termos versionados e assinatura com registro de evidências.

E-mail sempre simulado (fund_sign._send_mail). Nada aqui fala com a Stripe.
"""
import json
import re
import sqlite3
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from werkzeug.datastructures import MultiDict

import fund_sign as fs
import fundraising as fr
from app import create_app
from core import get_db

CPF = "529.982.247-25"          # CPF de exemplo com dígitos válidos
CPF_DIGITS = "52998224725"


class SignBase(TestCase):
    def setUp(self):
        directory = Path(self.enterContext(TemporaryDirectory()))
        self.app = create_app(dict(TESTING=True, SECRET_KEY="somente-no-teste-" + "x" * 30, DATABASE=directory / "t.sqlite3",
                                   APP_DATA_DIR=str(directory), OWNER_GOOGLE_SUB="dono", PUBLIC_BASE_URL="https://bibliadebolso.com"))
        with self.app.app_context():
            db = get_db()
            with db:
                for i, (sub, name) in enumerate((("dono", "Gabriel Dono"), ("ana", "Ana Maria Souza"), ("beto", "Beto Lima")), start=1):
                    db.execute("INSERT INTO users(google_sub,email,name,phone_e164) VALUES(?,?,?,?)", (sub, f"{sub}@example.invalid", name, f"+55119876543{i:02d}"))
                    db.execute("INSERT INTO user_profiles(user_id,handle,display_name) VALUES(?,?,?)", (i, sub, name))
                    db.execute("INSERT INTO social_prefs(user_id,birthdate) VALUES(?,'1990-01-01')", (i,))
                db.execute("INSERT INTO community_settings(key,value) VALUES('enabled','1')")
        self.mails = []
        self.enterContext(patch("fund_sign._send_mail", side_effect=lambda to, subject, text: self.mails.append((to, subject, text)) or True))
        self.owner, self.ana, self.beto = self.client(1), self.client(2), self.client(3)
        pairs = [("csrf_token", "tok"), ("name", "Igreja Batista Esperança"), ("city", "Campinas"), ("uf", "SP"), ("denomination", "Batista"),
                 ("svc_day", "6"), ("svc_time", "18:00"), ("svc_kind", "culto"), ("svc_label", "Culto da família"),
                 ("address", "Rua A, 100"), ("lat", "-22.9"), ("lng", "-47.06")]
        self.assertEqual(self.ana.post("/comunidade/igrejas/nova", data=MultiDict(pairs)).status_code, 303)
        row = self.one("SELECT id, slug FROM groups ORDER BY id DESC")
        self.gid, self.slug = row["id"], row["slug"]
        self.url = f"/comunidade/g/{self.slug}/arrecadacao/adesao"

    def client(self, uid, auth_age=60, via="google"):
        c = self.app.test_client()
        with c.session_transaction() as s:
            s["_csrf"] = "tok"
            if uid:
                s["user_id"] = uid
                if auth_age is not None:
                    s["auth_at"] = int(time.time()) - auth_age
                    s["auth_via"] = via
        return c

    def one(self, sql, args=()):
        with self.app.app_context():
            return get_db().execute(sql, args).fetchone()

    def run_sql(self, sql, args=()):
        with self.app.app_context():
            db = get_db()
            with db:
                db.execute(sql, args)

    def open_module(self, fee=250):
        with self.app.app_context():
            db = get_db()
            draft = dict(fr.policy(db), enabled=True, fee_bps=fee)
            with db:
                fr.save_version(db, {"id": 1}, draft, "Liga para o teste")

    def publish_adhesion(self, number="1.0", body=None, reviewer="sem revisão", reaccept=False):
        with self.app.app_context():
            db = get_db()
            vid, errors = fs.save_draft(db, {"id": 1}, "adesao", number, body or fs.DEFAULT_BODY["adesao"], fs.DEFAULT_COMMITMENTS["adesao"], "")
            self.assertEqual(errors, {})
            self.assertEqual(fs.publish(db, {"id": 1}, vid, reviewer, "2026-12-01", reaccept, True), {})
            return vid

    def hidden(self, html):
        return {k: re.search(rf'name="{k}" value="([^"]*)"', html).group(1) for k in ("version_id", "doc_sha", "snap_sha")}

    def form(self, html, **over):
        data = dict(self.hidden(html), csrf_token="tok", full_name="Ana Maria Souza", cpf=CPF, role="presidente", role_other="",
                    representation="estatuto", concordo="1", typed_name="ana maria souza", code="")
        data.update(over)
        pairs = MultiDict([(k, v) for k, v in data.items() if v is not None])
        if "agreed" not in over:
            for i in range(4):
                pairs.add("agreed", str(i))
        return pairs

    def last_code(self):
        return re.search(r"\b(\d{6})\b", self.mails[-1][2]).group(1)

    def sign_flow(self, client=None):
        client = client or self.ana
        html = client.get(self.url).get_data(as_text=True)
        self.assertEqual(client.post(self.url, data=self.form(html, acao="codigo")).status_code, 303)
        r = client.post(self.url, data=self.form(html, acao="assinar", code=self.last_code()))
        self.assertEqual(r.status_code, 303, r.get_data(as_text=True)[-3000:])
        return r.headers["Location"]


class TermsTest(SignBase):
    def test_hash_changes_with_one_letter(self):
        a = fs.sha256_text("A igreja recebe o dinheiro.")
        self.assertNotEqual(a, fs.sha256_text("A igreja recebe o dinheiro!"))
        self.assertNotEqual(a, fs.sha256_text("A igreja recebe o dinheirO."))
        # O que não é conteúdo não muda o hash: quebras do Windows, espaço no fim da linha e Unicode composto ou não.
        self.assertEqual(fs.sha256_text("Linha\nOutra"), fs.sha256_text("Linha  \r\nOutra\n"))
        self.assertEqual(fs.sha256_text("Esperança"), fs.sha256_text("Esperanc\u0327a"))
        values = {k: "x" for k, _ in fs.FIELDS["adesao"]}
        t1, _ = fs.render(fs.DEFAULT_BODY["adesao"], dict(values, **{"igreja.nome": "Igreja Esperança"}))
        t2, _ = fs.render(fs.DEFAULT_BODY["adesao"], dict(values, **{"igreja.nome": "Igreja Esperanca"}))
        self.assertNotEqual(fs.sha256_text(t1), fs.sha256_text(t2))

    def test_skipped_reacceptance_still_required_after_a_newer_minor_version(self):
        self.open_module()
        self.publish_adhesion("1.0")
        self.sign_flow()
        self.publish_adhesion("2.0", body=fs.DEFAULT_BODY["adesao"] + "\nCláusula nova.", reaccept=True)
        self.publish_adhesion("2.1", body=fs.DEFAULT_BODY["adesao"] + "\nCláusula nova, revista.", reaccept=False)
        with self.app.app_context():
            self.assertTrue(fs.adhesion_status(get_db(), self.gid)["needs"])

    def test_deleting_the_publisher_account_keeps_the_version(self):
        with self.app.app_context():
            db = get_db()
            vid, errors = fs.save_draft(db, {"id": 3}, "adesao", "1.0", fs.DEFAULT_BODY["adesao"], fs.DEFAULT_COMMITMENTS["adesao"], "")
            self.assertEqual(fs.publish(db, {"id": 3}, vid, "sem revisão", "2026-12-01", False, True), {})
        self.run_sql("DELETE FROM users WHERE id=3")
        row = self.one("SELECT published_by, sha256, status FROM fund_contract_versions WHERE id=?", (vid,))
        self.assertIsNone(row["published_by"])
        self.assertEqual(row["status"], "vigente")
        with self.assertRaises(Exception):
            self.run_sql("UPDATE fund_contract_versions SET published_by=1 WHERE id=?", (vid,))

    def test_default_text_is_marked_provisional(self):
        for kind in fs.KINDS:
            self.assertTrue(fs.DEFAULT_BODY[kind].startswith("TEXTO PROVISÓRIO"))
            self.assertEqual(fs.unknown_fields(kind, fs.DEFAULT_BODY[kind]), [])
        vid = self.publish_adhesion()
        with self.app.app_context():
            self.assertTrue(fs.provisional(fs.version(get_db(), vid)))

    def test_published_version_never_changes(self):
        vid = self.publish_adhesion()
        with self.assertRaises(sqlite3.IntegrityError):
            self.run_sql("UPDATE fund_contract_versions SET body=body||' ' WHERE id=?", (vid,))
        with self.assertRaises(sqlite3.IntegrityError):
            self.run_sql("UPDATE fund_contract_versions SET legal_reviewed_by='Outro' WHERE id=?", (vid,))
        with self.assertRaises(sqlite3.IntegrityError):
            self.run_sql("DELETE FROM fund_contract_versions WHERE id=?", (vid,))
        # Publicar a seguinte aposenta a anterior (a única mudança permitida) e não volta mais.
        vid2 = self.publish_adhesion("1.1")
        self.assertEqual(self.one("SELECT status FROM fund_contract_versions WHERE id=?", (vid,))["status"], "aposentada")
        self.assertEqual(self.one("SELECT status FROM fund_contract_versions WHERE id=?", (vid2,))["status"], "vigente")
        with self.assertRaises(sqlite3.IntegrityError):
            self.run_sql("UPDATE fund_contract_versions SET status='vigente' WHERE id=?", (vid,))

    def test_admin_screen_saves_and_publishes_with_legal_review(self):
        url = "/ademir/arrecadacao/termos?tipo=adesao"
        page = self.owner.get(url).get_data(as_text=True)
        self.assertIn("TEXTO PROVISÓRIO", page)
        self.assertIn("Nenhuma versão publicada", page)
        self.assertEqual(self.ana.get(url).status_code, 403)
        body = fs.DEFAULT_BODY["adesao"]
        bad = self.owner.post(url, data={"csrf_token": "tok", "acao": "salvar", "number": "1.0", "body": body + "\n{igreja.cnpj}",
                                         "commitments": "Um\nDois"})
        self.assertEqual(bad.status_code, 422)
        self.assertIn("{igreja.cnpj}", bad.get_data(as_text=True))
        ok = self.owner.post(url, data={"csrf_token": "tok", "acao": "salvar", "number": "1.0", "body": body, "commitments": "Um\nDois"})
        self.assertEqual(ok.status_code, 303)
        r = self.owner.post(url, data={"csrf_token": "tok", "acao": "publicar", "legal_by": "", "confirm": "1"})
        self.assertEqual(r.status_code, 422)
        self.assertIn("quem revisou", r.get_data(as_text=True))
        r = self.owner.post(url, data={"csrf_token": "tok", "acao": "publicar", "legal_by": "Dra. Joana Lima", "legal_at": "", "confirm": "1"})
        self.assertIn("data da revisão", r.get_data(as_text=True))
        r = self.owner.post(url, data={"csrf_token": "tok", "acao": "publicar", "legal_by": "sem revisão", "confirm": "1"})
        self.assertEqual(r.status_code, 303)
        v = self.one("SELECT * FROM fund_contract_versions WHERE kind='adesao'")
        self.assertEqual((v["status"], v["number"], v["sha256"]), ("vigente", "1.0", fs.sha256_text(body)))
        self.assertIn("Sem revisão jurídica registrada", self.owner.get(url).get_data(as_text=True))
        # A versão seguinte precisa de número maior.
        r = self.owner.post(url, data={"csrf_token": "tok", "acao": "salvar", "number": "0.9", "body": body, "commitments": "Um"})
        self.assertIn("número maior", r.get_data(as_text=True))
        with self.app.app_context():
            now = fs.terms_now(get_db())
        self.assertTrue(now["adesao"].startswith("Versão 1.0, de"))
        self.assertEqual(now["campanha"], "Nenhum publicado")
        self.assertIn("Nenhum publicado", self.owner.get("/ademir/arrecadacao/politicas").get_data(as_text=True))


class CpfTest(SignBase):
    def test_cpf_digits_checked(self):
        self.assertTrue(fs.cpf_valid(CPF))
        self.assertTrue(fs.cpf_valid(CPF_DIGITS))
        for bad in ("529.982.247-24", "111.111.111-11", "123", "", "5299822472a"):
            self.assertFalse(fs.cpf_valid(bad), bad)

    def test_cpf_cipher_roundtrip_and_tamper(self):
        with self.app.app_context():
            a, b = fs.cpf_encrypt(CPF), fs.cpf_encrypt(CPF)
            self.assertNotEqual(a, b)                     # nonce novo a cada vez
            self.assertNotIn(CPF_DIGITS, a)
            self.assertEqual(fs.cpf_decrypt(a), CPF_DIGITS)
            i = len(a) - 20                               # no meio dos dados: um caractere perto do fim pode cair em bits de enchimento
            flipped = a[:i] + ("A" if a[i] != "A" else "B") + a[i + 1:]
            self.assertIsNone(fs.cpf_decrypt(flipped))
            self.assertEqual(fs.cpf_lookup(CPF), fs.cpf_lookup(CPF_DIGITS))
        self.assertEqual(fs.cpf_masked("725"), "•••.•••.••7-25")

    def test_invalid_cpf_refused_on_screen(self):
        self.open_module()
        self.publish_adhesion()
        html = self.ana.get(self.url).get_data(as_text=True)
        self.ana.post(self.url, data=self.form(html, acao="codigo"))
        r = self.ana.post(self.url, data=self.form(html, acao="assinar", cpf="529.982.247-24", code=self.last_code()))
        self.assertEqual(r.status_code, 422)
        self.assertIn("Este CPF não existe", r.get_data(as_text=True))
        self.assertIsNone(self.one("SELECT 1 FROM fund_signatures"))
        # O código não foi gasto com o erro do CPF: com o CPF certo, assina.
        r = self.ana.post(self.url, data=self.form(html, acao="assinar", code=self.last_code()))
        self.assertEqual(r.status_code, 303)


class SignFlowTest(SignBase):
    def test_hidden_while_module_off(self):
        self.publish_adhesion()
        self.assertEqual(self.ana.get(self.url).status_code, 404)
        self.assertEqual(self.ana.get("/assinaturas/verificar").status_code, 404)
        page = self.owner.get(self.url)
        self.assertEqual(page.status_code, 200)
        self.assertIn("Só o responsável pela página assina", page.get_data(as_text=True))
        self.assertIn("disabled", page.get_data(as_text=True))
        self.assertEqual(self.owner.post(self.url, data={"csrf_token": "tok", "acao": "codigo"}).status_code, 403)
        self.open_module()
        self.assertEqual(self.ana.get(self.url).status_code, 200)
        self.assertEqual(self.beto.get(self.url).status_code, 404)          # quem não é o responsável não vê
        self.assertEqual(self.client(None).get(self.url).status_code, 302)  # sem conta vai para a entrada

    def test_full_flow_receipt_email_and_public_check(self):
        self.open_module()
        self.publish_adhesion()
        html = self.ana.get(self.url).get_data(as_text=True)
        self.assertIn("Texto provisório: aguarda revisão de advogado", html)
        self.assertIn("2,50%", html)
        self.assertIn("Enviar o código", html)
        where = self.sign_flow()
        self.assertEqual(self.mails[0][0], "ana@example.invalid")
        sig = self.one("SELECT * FROM fund_signatures")
        self.assertEqual((sig["kind"], sig["group_id"], sig["user_id"], sig["cpf_last3"]), ("adesao", self.gid, 2, "725"))
        self.assertNotIn(CPF_DIGITS, sig["cpf_enc"])
        self.assertEqual(sig["prev_hash"], fs.GENESIS)
        self.assertEqual(sig["auth_method"], "google")
        self.assertEqual(sig["otp_to_masked"], "a•••@example.invalid")
        self.assertRegex(sig["verify_code"], fs.VERIFY_RE)
        self.assertTrue(sig["signed_local"].endswith("-03:00"))
        self.assertEqual(fs.sha256_text(sig["doc_text"]), sig["doc_sha256"])
        self.assertIn("Igreja Batista Esperança", sig["doc_text"])
        accepted = json.loads(sig["accepted_json"])
        self.assertEqual(len(accepted), 5)
        self.assertIn("em nome da Igreja Batista Esperança", accepted[-1])
        # Comprovante na tela e por e-mail.
        receipt = self.ana.get(where).get_data(as_text=True)
        for piece in ("Você assinou o termo", "•••.•••.••7-25", "horário de Brasília", "UTC", sig["verify_code"], fs.hash_blocks(sig["doc_sha256"])):
            self.assertIn(piece, receipt)
        self.assertNotIn(CPF_DIGITS, receipt)
        self.assertNotIn(CPF, receipt)
        mail = self.mails[-1]
        self.assertIn("Comprovante", mail[1])
        self.assertIn(sig["verify_code"], mail[2])
        self.assertIn(sig["doc_sha256"], mail[2])
        self.assertEqual(self.beto.get(where).status_code, 404)             # comprovante não é público
        # A tela agora diz que já assinou e não mostra o formulário.
        again = self.ana.get(self.url).get_data(as_text=True)
        self.assertIn("A igreja já assinou o termo de adesão", again)
        self.assertNotIn('name="typed_name"', again)
        # Verificação pública: confere, sem CPF, IP, e-mail ou nome completo.
        guest = self.client(None)
        page = guest.get("/assinaturas/verificar?codigo=" + sig["verify_code"].lower().replace("-", " ")).get_data(as_text=True)
        self.assertIn("Confere.", page)
        self.assertIn("Ana S., presidente", page)
        for private in (CPF_DIGITS, CPF, "7-25", sig["ip"], "ana@example", "Ana Maria Souza", "a•••@"):
            self.assertNotIn(private, page, private)
        self.assertIn("Não achamos este código", guest.get("/assinaturas/verificar?codigo=BB-ASS-2222-2222").get_data(as_text=True))

    def test_signatures_are_append_only(self):
        self.open_module()
        self.publish_adhesion()
        self.sign_flow()
        with self.assertRaises(sqlite3.IntegrityError):
            self.run_sql("UPDATE fund_signatures SET full_name='Outra Pessoa'")
        with self.assertRaises(sqlite3.IntegrityError):
            self.run_sql("UPDATE fund_signatures SET ip=ip")
        with self.assertRaises(sqlite3.IntegrityError):
            self.run_sql("DELETE FROM fund_signatures")
        self.assertEqual(self.one("SELECT count(*) AS n FROM fund_signatures")["n"], 1)

    def test_chain_detects_change_made_in_the_database(self):
        self.open_module()
        self.publish_adhesion()
        self.sign_flow()
        self.publish_adhesion("2.0", reaccept=True)           # nova versão pede nova assinatura: segunda linha da corrente
        self.run_sql("UPDATE fund_sign_codes SET sent_at=sent_at-61")
        self.sign_flow()
        rows = [dict(r) for r in get_rows(self)]
        self.assertEqual(rows[1]["prev_hash"], rows[0]["row_hash"])
        with self.app.app_context():
            self.assertEqual(fs.verify_chain(get_db()), {"ok": True, "count": 2, "bad": None})
        # Quem tem acesso ao banco tira o gatilho e troca o nome na primeira assinatura.
        self.run_sql("DROP TRIGGER fund_signatures_no_update")
        self.run_sql("UPDATE fund_signatures SET full_name='Outra Pessoa' WHERE n=?", (rows[0]["n"],))
        with self.app.app_context():
            chain = fs.verify_chain(get_db())
        self.assertFalse(chain["ok"])
        self.assertEqual(chain["bad"]["n"], rows[0]["n"])
        guest = self.client(None)
        self.assertIn("Não confere", guest.get("/assinaturas/verificar?codigo=" + rows[0]["verify_code"]).get_data(as_text=True))
        self.assertIn("Não confere", guest.get("/assinaturas/verificar?codigo=" + rows[1]["verify_code"]).get_data(as_text=True))
        self.assertIn("A corrente quebrou", self.owner.get("/ademir/arrecadacao/assinaturas").get_data(as_text=True))
        # Recalcular o hash da linha alterada não basta: a seguinte aponta para o hash antigo.
        with self.app.app_context():
            fixed = fs.row_hash(dict(self.one("SELECT * FROM fund_signatures WHERE n=?", (rows[0]["n"],))))
        self.run_sql("UPDATE fund_signatures SET row_hash=? WHERE n=?", (fixed, rows[0]["n"]))
        with self.app.app_context():
            chain = fs.verify_chain(get_db())
        self.assertFalse(chain["ok"])
        self.assertEqual(chain["bad"]["n"], rows[1]["n"])

    def test_code_expires_and_allows_five_tries(self):
        self.open_module()
        self.publish_adhesion()
        html = self.ana.get(self.url).get_data(as_text=True)
        self.ana.post(self.url, data=self.form(html, acao="codigo"))
        right = self.last_code()
        wrong = "000000" if right != "000000" else "111111"
        for left in (4, 3, 2, 1):
            page = self.ana.post(self.url, data=self.form(html, acao="assinar", code=wrong)).get_data(as_text=True)
            self.assertIn(f"Falta{'m' if left != 1 else ''} {left} tentativa", page)
        page = self.ana.post(self.url, data=self.form(html, acao="assinar", code=wrong)).get_data(as_text=True)
        self.assertIn("Você errou o código 5 vezes", page)
        page = self.ana.post(self.url, data=self.form(html, acao="assinar", code=right)).get_data(as_text=True)
        self.assertIn("Você errou o código 5 vezes", page)           # nem o certo vale depois de 5 erros
        self.assertIsNone(self.one("SELECT 1 FROM fund_signatures"))
        # Outro código só depois de 60 s.
        page = self.ana.post(self.url, data=self.form(html, acao="codigo")).get_data(as_text=True)
        self.assertIn("Você pode pedir outro código em", page)
        self.run_sql("UPDATE fund_sign_codes SET sent_at=sent_at-61")
        self.assertEqual(self.ana.post(self.url, data=self.form(html, acao="codigo")).status_code, 303)
        fresh = self.last_code()
        # Vencido depois de 10 minutos.
        later = time.time() + fs.CODE_TTL + 1
        with patch("fund_sign._now", return_value=int(later)):
            client = self.client(2, auth_age=-(fs.CODE_TTL + 1) + 30)      # entrada ainda recente nesse "depois"
            page = client.post(self.url, data=self.form(html, acao="assinar", code=fresh)).get_data(as_text=True)
        self.assertIn("Este código venceu às", page)
        self.assertIsNone(self.one("SELECT 1 FROM fund_signatures"))
        r = self.ana.post(self.url, data=self.form(html, acao="assinar", code=fresh))
        self.assertEqual(r.status_code, 303)

    def test_old_login_asks_to_sign_in_again_and_keeps_the_form(self):
        self.open_module()
        self.publish_adhesion()
        old = self.client(2, auth_age=11 * 60)
        html = old.get(self.url).get_data(as_text=True)
        self.assertIn("Entre de novo para assinar", html)
        self.assertNotIn("Enviar o código", html)
        page = old.post(self.url, data=self.form(html, acao="codigo"))
        self.assertEqual(page.status_code, 422)
        self.assertIn("Sua última entrada foi há mais de 10 minutos", page.get_data(as_text=True))
        self.assertEqual(self.mails, [])
        r = old.post(self.url, data=self.form(html, acao="reentrar"))
        self.assertEqual(r.status_code, 303)
        self.assertIn("/entrar?next=", r.headers["Location"])
        # Sessão antiga, sem a hora da entrada, também conta como antiga.
        self.assertIn("Entre de novo para assinar", self.client(2, auth_age=None).get(self.url).get_data(as_text=True))
        # Depois de entrar de novo, a tela volta preenchida (o CPF também, decifrado só para a própria pessoa).
        fresh = self.client(2).get(self.url).get_data(as_text=True)
        self.assertIn(f'value="{CPF}"', fresh)
        self.assertIn('value="estatuto" checked', fresh)
        # A entrada pode vencer entre o código e a assinatura.
        self.client(2).post(self.url, data=self.form(html, acao="codigo"))
        r = old.post(self.url, data=self.form(html, acao="assinar", code=self.last_code()))
        self.assertEqual(r.status_code, 422)
        self.assertIn("Entrada antiga", r.get_data(as_text=True))
        self.assertIsNone(self.one("SELECT 1 FROM fund_signatures"))

    def test_content_or_version_changed_while_reading(self):
        self.open_module()
        self.publish_adhesion()
        html = self.ana.get(self.url).get_data(as_text=True)
        self.ana.post(self.url, data=self.form(html, acao="codigo"))
        code = self.last_code()
        self.open_module(fee=300)                                    # a taxa mudou depois que a página abriu
        r = self.ana.post(self.url, data=self.form(html, acao="assinar", code=code))
        self.assertEqual(r.status_code, 422)
        self.assertIn("O termo mudou enquanto você lia", r.get_data(as_text=True))
        self.assertIn("3,00%", r.get_data(as_text=True))
        self.publish_adhesion("1.1")
        r = self.ana.post(self.url, data=self.form(r.get_data(as_text=True), acao="assinar", code=code))
        self.assertIn("Versão do termo trocada", r.get_data(as_text=True))
        self.assertIsNone(self.one("SELECT 1 FROM fund_signatures"))
        fresh = self.ana.get(self.url).get_data(as_text=True)
        self.assertEqual(self.ana.post(self.url, data=self.form(fresh, acao="assinar", code=code)).status_code, 303)

    def test_same_person_and_missing_fields(self):
        self.open_module()
        vid = self.publish_adhesion()
        with self.app.test_request_context():
            db = get_db()
            user = db.execute("SELECT * FROM users WHERE id=2").fetchone()
            v = fs.version(db, vid)
            text, snap = "Texto da segunda chave. " * 20, {"campanha": {"id": 9}}
            shown = {"version_id": str(vid), "doc_sha": fs.sha256_text(text), "snapshot_sha": fs.sha256_json(snap)}
            signer = {"full_name": "Ana Maria Souza", "cpf": CPF, "role": "tesoureiro", "representation": "ata", "agreed": ["0", "1", "2", "3"],
                      "concordo": "1", "typed_name": "Ana Maria Souza"}
            auth = {"at": int(time.time()), "via": "google"}
            common = dict(kind="campanha", version_row=v, doc_text=text, snapshot=snap, target="campanha:9:2", code="123456", shown=shown,
                          auth=auth, concordo_text="Li", campaign_id=9, revision=2)
            with self.assertRaises(fs.SignError) as e:
                fs.sign(db, user, signer=signer, forbid_users=[2], forbid_text="Você já assinou como responsável.", **common)
            self.assertEqual(e.exception.code, "mesma_pessoa")
            self.assertIn("Você já assinou como responsável", fs.error_view(e.exception)["text"])
            with self.assertRaises(fs.SignError) as e:
                fs.sign(db, user, signer=dict(signer, agreed=["0"], typed_name="Outra Pessoa"), **common)
            self.assertEqual(e.exception.code, "dados")
            self.assertEqual(set(e.exception.info["errors"]), {"agreed", "typed_name"})
            with self.assertRaises(fs.SignError) as e:
                fs.sign(db, user, signer=signer, **common)
            self.assertEqual(e.exception.code, "sem_codigo")

    def test_mail_failure_signs_nothing(self):
        self.open_module()
        self.publish_adhesion()
        html = self.ana.get(self.url).get_data(as_text=True)
        with patch("fund_sign._send_mail", return_value=False):
            r = self.ana.post(self.url, data=self.form(html, acao="codigo"))
        self.assertEqual(r.status_code, 422)
        self.assertIn("O envio do e-mail falhou", r.get_data(as_text=True))
        self.assertEqual(self.one("SELECT status FROM fund_sign_codes")["status"], "falhou")
        r = self.ana.post(self.url, data=self.form(html, acao="assinar", code="123456"))
        self.assertIn("Peça o código de 6 números", r.get_data(as_text=True))

    def test_pages_have_no_inline_handlers(self):
        self.open_module()
        self.publish_adhesion()
        pages = [self.ana.get(self.url), self.owner.get("/ademir/arrecadacao/termos"), self.owner.get("/ademir/arrecadacao/assinaturas"),
                 self.client(None).get("/assinaturas/verificar")]
        where = self.sign_flow()
        pages.append(self.ana.get(where))
        for page in pages:
            self.assertEqual(page.status_code, 200)
            self.assertIsNone(re.search(r"\son[a-z]+=", page.get_data(as_text=True)))
        txt = self.ana.get(self.url + "/termo.txt")
        self.assertEqual(txt.status_code, 200)
        self.assertIn("attachment", txt.headers["Content-Disposition"])
        self.assertIn("SHA-256", txt.get_data(as_text=True))


def get_rows(test):
    with test.app.app_context():
        return get_db().execute("SELECT * FROM fund_signatures ORDER BY n").fetchall()
