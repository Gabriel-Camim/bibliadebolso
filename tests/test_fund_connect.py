"""Arrecadação, etapa 4: liberação da igreja, conta conectada da Stripe e webhook Connect.

Stripe sempre simulada (billing._stripe trocado nos testes); o webhook é assinado de verdade, com HMAC. E-mail simulado.
Ana é a responsável pela página; Beto é da equipe com arrecadação e tesouraria; o dono do site é o usuário 1.
"""
import hashlib
import hmac
import json
import os
import sqlite3
import time
from unittest.mock import patch

import billing
import fund_connect as fc
from core import get_db
from test_fund_sign import SignBase

CNPJ = "11.222.333/0001-81"
CNPJ_ALNUM = "12.ABC.345/01DE-35"
ACCT = "acct_igreja1"
SECRET_OLD, SECRET_NEW = "whsec_antigo", "whsec_novo"


class ConnectBase(SignBase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ))
        for key in ("STAGING", "HOMOLOGACAO", "RESEND_API_KEY"):
            os.environ.pop(key, None)
        super().setUp()
        self.app.config.update(STRIPE_SECRET_KEY="sk_test_x", STRIPE_CONNECT_WEBHOOK_SECRET=f"{SECRET_OLD}, {SECRET_NEW}")
        self.home = f"/comunidade/g/{self.slug}/arrecadacao"
        self.n_events = 0
        self.calls = []

    # ── atalhos
    def age_church(self, days=40):
        self.run_sql("UPDATE groups SET created=created-? WHERE id=?", (days * 86400, self.gid))

    def ready_to_ask(self):
        self.open_module()
        self.publish_adhesion()
        self.age_church()
        self.sign_flow()

    def ask(self, client=None, **changes):
        form = {"csrf_token": "tok", "legal_name": "Igreja Evangélica Esperança de Campinas", "cnpj": CNPJ, "contact_name": "Ana Maria Souza",
                "contact_email": "ana@example.invalid", "declaro": "1", **changes}
        return (client or self.ana).post(self.home + "/liberar", data=form)

    def acc(self):
        return self.one("SELECT * FROM fund_accounts WHERE group_id=?", (self.gid,))

    def decide(self, action, **extra):
        acc = self.acc()
        data = {"csrf_token": "tok", "acao": action, "group": str(self.gid), "visto": str(acc["requested"]) if acc else "", **extra}
        return self.owner.post("/ademir/arrecadacao/igrejas", data=data)

    def approved(self):
        self.ready_to_ask()
        self.assertEqual(self.ask().status_code, 303)
        self.decide("aprovar")
        self.assertEqual(self.acc()["status"], "aprovada")

    def api(self, where, fields=None, idem=None, **kw):
        self.calls.append((where, fields, idem))
        if where == "accounts":
            return {"id": getattr(self, "next_acct", ACCT)}
        if where == "account_links":
            return {"url": "https://connect.stripe.test/setup/" + fields["account"]}
        if where.startswith("accounts/") and where.count("/") == 1:
            return getattr(self, "remote", {"id": where.split("/")[1]})
        return {}

    def connect(self, client=None):
        with patch("billing._stripe", side_effect=self.api):
            return (client or self.ana).post(self.home + "/stripe", data={"csrf_token": "tok"})

    def hook(self, kind, obj, account=ACCT, evt=None, created=None, livemode=False, secret=SECRET_NEW, stamp=None, raw=None):
        self.n_events += 1
        stamp = str(stamp or int(time.time()))
        body = raw or json.dumps({"id": evt or f"evt_teste{self.n_events:06d}", "type": kind, "created": created or int(time.time()),
                                  "livemode": livemode, "account": account, "data": {"object": obj}}).encode()
        sig = hmac.new(secret.encode(), stamp.encode() + b"." + body, hashlib.sha256).hexdigest()
        return self.app.test_client().post("/stripe/connect/webhook", data=body, content_type="application/json",
                                           headers={"Stripe-Signature": f"t={stamp},v1={sig}"}).status_code

    def account_obj(self, charges=True, payouts=True, account=ACCT, due=(), past=(), caps=None, submitted=True, **extra):
        return {"id": account, "object": "account", "charges_enabled": charges, "payouts_enabled": payouts, "details_submitted": submitted,
                "capabilities": caps or {"card_payments": "active", "transfers": "active", "pix_payments": "active"},
                "requirements": {"currently_due": list(due), "past_due": list(past), "eventually_due": [], "pending_verification": [],
                                 "disabled_reason": None if charges else "requirements.past_due"}, **extra}

    def ready_account(self):
        """Igreja liberada com a conta de teste pronta (pelo webhook)."""
        self.approved()
        self.assertEqual(self.connect().status_code, 303)
        self.assertEqual(self.hook("account.updated", self.account_obj()), 204)

    def receiver(self):
        with self.app.test_request_context():
            return fc.receiver(get_db(), self.gid)

    def audit(self):
        with self.app.app_context():
            return [r["action"] for r in get_db().execute("SELECT action FROM fund_audit WHERE group_id=? ORDER BY id", (self.gid,))]

    def staff(self, uid, perms=("arrecadacao", "tesouraria")):
        with self.app.app_context():
            db = get_db()
            with db:
                db.execute("INSERT INTO staff_roles(group_id,name,perms,created) VALUES(?,?,?,0)", (self.gid, "Tesouraria teste", ",".join(perms)))
                rid = db.execute("SELECT id FROM staff_roles WHERE group_id=? AND name='Tesouraria teste'", (self.gid,)).fetchone()["id"]
                db.execute("INSERT INTO staff_members(group_id,user_id,role_id,status,invited_by,created) VALUES(?,?,?,'ativo',2,0)", (self.gid, uid, rid))


class RequestTest(ConnectBase):
    def test_only_the_page_owner_asks(self):
        self.ready_to_ask()
        self.staff(3)
        self.assertEqual(self.beto.get(self.home + "/liberar").status_code, 403)       # da equipe, mas não é o responsável
        self.assertEqual(self.ask(self.beto).status_code, 403)
        self.assertEqual(self.owner.get(self.home + "/liberar").status_code, 403)      # nem o dono do site pede pela igreja
        self.assertEqual(self.ask(self.owner).status_code, 403)
        outsider = self.client(None)
        self.assertEqual(outsider.get(self.home + "/liberar").status_code, 302)        # sem conta: entrar
        self.assertIsNone(self.acc())
        self.assertEqual(self.ask().status_code, 303)
        acc = self.acc()
        self.assertEqual((acc["status"], acc["cnpj"], acc["requested_by"]), ("pendente", "11222333000181", 2))
        self.assertEqual(acc["adhesion_signature_id"], self.one("SELECT id FROM fund_signatures WHERE kind='adesao'")["id"])
        self.assertIn("liberacao_pedido", self.audit())

    def test_only_the_page_owner_creates_the_stripe_account(self):
        self.approved()
        self.staff(3)
        self.assertEqual(self.connect(self.beto).status_code, 403)
        self.assertEqual(self.connect(self.owner).status_code, 403)
        self.assertEqual(self.calls, [])
        self.assertIsNone(self.one("SELECT 1 FROM fund_stripe_accounts"))

    def test_invalid_cnpj_is_refused(self):
        self.assertEqual(fc.clean_cnpj(CNPJ), "11222333000181")
        self.assertEqual(fc.clean_cnpj(CNPJ_ALNUM), "12ABC34501DE35")
        for bad in ("11.222.333/0001-82", "11111111111111", "1122233300018", "", "12.ABC.345/01DE-36"):
            self.assertIsNone(fc.clean_cnpj(bad), bad)
        self.ready_to_ask()
        r = self.ask(cnpj="11.222.333/0001-82")
        self.assertEqual(r.status_code, 422)
        page = r.get_data(as_text=True)
        self.assertIn("Confira o CNPJ", page)
        self.assertIn('aria-describedby="h-cnpj e-cnpj" aria-invalid="true"', page)
        self.assertIsNone(self.acc())
        for field, value in (("legal_name", "Ig"), ("contact_email", "sem-arroba"), ("declaro", ""), ("contact_name", "A")):
            self.assertEqual(self.ask(**{field: value}).status_code, 422, field)
        self.assertIsNone(self.acc())
        self.assertEqual(self.ask(cnpj=CNPJ_ALNUM).status_code, 303)
        self.assertEqual(self.acc()["cnpj"], "12ABC34501DE35")

    def test_no_adhesion_no_request(self):
        self.open_module()
        self.age_church()
        page = self.ana.get(self.home + "/liberar").get_data(as_text=True)
        self.assertIn("ainda não publicou o termo de adesão", page)
        self.assertEqual(self.ask().status_code, 409)
        self.publish_adhesion()
        self.assertIn("Ler e assinar o termo", self.ana.get(self.home + "/liberar").get_data(as_text=True))
        self.assertEqual(self.ask().status_code, 409)
        self.assertIsNone(self.acc())
        self.sign_flow()
        self.assertEqual(self.ask().status_code, 303)
        # Uma versão nova que pede nova assinatura trava a liberação até a igreja assinar de novo.
        self.publish_adhesion("2.0", reaccept=True)
        r = self.decide("aprovar")
        self.assertIn("A igreja precisa assinar o termo de adesão em vigor", self.owner.get(r.headers["Location"]).get_data(as_text=True))
        self.assertEqual(self.acc()["status"], "pendente")
        self.assertIn("Aprovar fica travado", self.owner.get("/ademir/arrecadacao/igrejas").get_data(as_text=True))

    def test_new_page_waits_the_minimum_age(self):
        self.open_module()
        self.publish_adhesion()
        self.sign_flow()
        page = self.ana.get(self.home + "/liberar").get_data(as_text=True)
        self.assertIn("pelo menos 30 dias", page)
        self.assertEqual(self.ask().status_code, 409)
        self.age_church()
        self.assertEqual(self.ask().status_code, 303)

    def test_module_off_hides_the_church_screens(self):
        self.publish_adhesion()
        self.age_church()
        for path in ("", "/liberar"):
            self.assertEqual(self.ana.get(self.home + path).status_code, 404)
        self.assertEqual(self.owner.get(self.home).status_code, 200)

    def test_checklist_says_who_solves_each_thing(self):
        self.open_module()
        self.publish_adhesion()
        self.age_church()
        page = self.ana.get(self.home).get_data(as_text=True)
        self.assertIn("Antes de começar", page)
        self.assertIn("0 de 4", page)
        self.assertIn("Quem resolve: você, responsável pela página", page)
        self.assertIn("Quem resolve: a Bíblia de Bolso", page)
        self.assertNotIn("onclick", page)
        # Da equipe, Beto vê o que falta e pode lembrar Ana por e-mail, uma vez por dia. Quem não é da equipe não vê.
        self.staff(3)
        page = self.beto.get(self.home).get_data(as_text=True)
        self.assertIn("Só Ana, responsável pela página, pode resolver", page)
        self.assertNotIn("Ler e assinar o termo", page)
        self.mails.clear()
        self.assertEqual(self.beto.post(self.home + "/avisar", data={"csrf_token": "tok"}).status_code, 303)
        self.assertEqual(len(self.mails), 1)
        self.assertEqual(self.mails[0][0], "ana@example.invalid")
        self.assertIn("termo de adesão assinado", self.mails[0][2])
        self.beto.post(self.home + "/avisar", data={"csrf_token": "tok"})
        self.assertEqual(len(self.mails), 1)
        self.assertIn("já foi lembrado", self.beto.get(self.home).get_data(as_text=True))
        self.run_sql("INSERT INTO users(google_sub,email,name,phone_e164) VALUES('eva','eva@example.invalid','Eva','+5511987654304')")
        self.run_sql("INSERT INTO user_profiles(user_id,handle,display_name) VALUES(4,'eva','Eva')")
        self.run_sql("INSERT INTO social_prefs(user_id,birthdate) VALUES(4,'1990-01-01')")
        eva = self.client(4)
        self.assertEqual(eva.get(self.home).status_code, 404)
        self.assertEqual(eva.post(self.home + "/avisar", data={"csrf_token": "tok"}).status_code, 404)


class ReviewTest(ConnectBase):
    def test_refuse_resend_approve_suspend_and_reactivate_with_audit(self):
        self.ready_to_ask()
        self.ask()
        self.assertEqual(self.ana.get("/ademir/arrecadacao/igrejas").status_code, 403)
        page = self.owner.get("/ademir/arrecadacao/igrejas").get_data(as_text=True)
        self.assertIn("Igreja Evangélica Esperança de Campinas", page)
        self.assertIn("11.222.333/0001-81", page)
        self.assertIn('<span class="n">1<span class="vh"> esperando análise</span></span>', page)
        self.decide("recusar", reason="curto")                                    # motivo curto não recusa
        self.assertEqual(self.acc()["status"], "pendente")
        self.decide("recusar", reason="O CNPJ é de outra igreja da cidade.")
        acc = self.acc()
        self.assertEqual((acc["status"], acc["reason"], acc["decided_by"]), ("recusada", "O CNPJ é de outra igreja da cidade.", 1))
        self.assertIn("O CNPJ é de outra igreja da cidade.", self.ana.get(self.home).get_data(as_text=True))
        self.assertEqual(self.ask(cnpj=CNPJ_ALNUM).status_code, 303)
        self.assertEqual(self.acc()["status"], "pendente")
        # A aprovação só vale para os dados que o dono viu.
        seen = self.acc()["requested"]
        self.assertEqual(self.ask(legal_name="Igreja Esperança Outra").status_code, 303)
        self.owner.post("/ademir/arrecadacao/igrejas", data={"csrf_token": "tok", "acao": "aprovar", "group": str(self.gid), "visto": str(seen)})
        self.assertEqual(self.acc()["status"], "pendente")
        self.decide("aprovar")
        self.assertEqual(self.acc()["status"], "aprovada")
        self.assertEqual(self.ask().status_code, 409)                             # liberada: o CNPJ não muda mais pela igreja
        self.decide("suspender", reason="")
        self.assertEqual(self.acc()["status"], "aprovada")
        self.decide("suspender", reason="Denúncia de uso do dinheiro em análise.")
        self.assertEqual(self.acc()["status"], "suspensa")
        self.decide("aprovar")                                                    # de suspensa só sai reativando
        self.assertEqual(self.acc()["status"], "suspensa")
        self.decide("reativar")
        self.assertEqual(self.acc()["status"], "aprovada")
        self.assertEqual(self.audit(), ["assinatura", "liberacao_pedido", "liberacao_recusada", "liberacao_pedido", "liberacao_pedido",
                                        "liberacao_aprovada", "liberacao_suspensa", "liberacao_reativada"])
        detail = json.loads(self.one("SELECT detail_json FROM fund_audit WHERE action='liberacao_suspensa'")["detail_json"])
        self.assertEqual(detail["reason"], "Denúncia de uso do dinheiro em análise.")
        subjects = [m[1] for m in self.mails if m[0] == "ana@example.invalid"]
        for subject in ("O pedido de liberação não foi aprovado", "A igreja foi liberada para arrecadar",
                        "A arrecadação da igreja foi suspensa", "A arrecadação da igreja voltou"):
            self.assertIn(subject, subjects)

    def test_approval_does_not_pass_to_a_request_resent_during_the_review(self):
        self.ready_to_ask()
        self.ask()
        seen = self.acc()["requested"]
        real = fc.adhesion_ok

        def resend_in_the_window(db, gid):
            # A igreja reenvia o pedido depois de o dono ler e antes do UPDATE da aprovação.
            with db:
                db.execute("UPDATE fund_accounts SET legal_name='Outra Igreja', requested=requested+1 WHERE group_id=?", (gid,))
            return real(db, gid)

        with patch("fund_connect.adhesion_ok", side_effect=resend_in_the_window):
            page = self.owner.post("/ademir/arrecadacao/igrejas", follow_redirects=True,
                                   data={"csrf_token": "tok", "acao": "aprovar", "group": str(self.gid), "visto": str(seen)})
        acc = self.acc()
        self.assertEqual((acc["status"], acc["legal_name"]), ("pendente", "Outra Igreja"))
        self.assertIn("A igreja mudou o pedido enquanto você analisava. Confira os dados de novo.", page.get_data(as_text=True))
        self.assertNotIn("liberacao_aprovada", self.audit())
        self.decide("aprovar")                                                    # vendo o pedido novo, aprova
        self.assertEqual(self.acc()["status"], "aprovada")

    def test_suspension_by_the_site_owner_stops_the_money(self):
        self.ready_account()
        self.assertEqual(self.receiver()["account"], ACCT)
        self.decide("suspender", reason="Suspeita de fraude com cartões.")
        self.assertIsNone(self.receiver())
        self.assertEqual(self.connect().status_code, 409)                         # suspensa: nem abre o cadastro na Stripe
        page = self.ana.get(self.home).get_data(as_text=True)
        self.assertIn("Suspeita de fraude com cartões.", page)
        self.assertIn("As contribuições não chegam enquanto durar a suspensão", page)
        self.decide("reativar", reason="Análise concluída.")
        self.assertEqual(self.receiver()["account"], ACCT)

    def test_charge_mode_is_kept_per_church(self):
        self.ready_account()
        self.assertEqual(self.receiver()["mode"], "direta")
        self.decide("modo", charge_mode="destino")
        self.assertEqual(self.acc()["charge_mode"], "destino")
        self.assertIn("cobranca_modo", self.audit())
        self.assertEqual(self.receiver()["mode"], "destino")
        # Com destino, a conta precisa do repasse ativo.
        self.hook("account.updated", self.account_obj(caps={"card_payments": "active", "transfers": "pending"}))
        self.assertIsNone(self.receiver())
        with self.app.test_request_context():
            db = get_db()
            self.assertEqual(fc.receiver(db, self.gid, campaign={"charge_mode": "direta"})["mode"], "direta")    # a campanha pode sobrepor
        self.decide("modo", charge_mode="qualquer")
        self.assertEqual(self.acc()["charge_mode"], "destino")


class StripeAccountTest(ConnectBase):
    def test_one_account_per_church_and_environment(self):
        self.approved()
        self.assertEqual(self.connect().headers["Location"], "https://connect.stripe.test/setup/" + ACCT)
        self.assertEqual(self.connect().status_code, 303)
        creates = [c for c in self.calls if c[0] == "accounts"]
        self.assertEqual(len(creates), 1)
        fields, idem = creates[0][1], creates[0][2]
        self.assertEqual(idem, f"fund-account-0-{self.gid}-0")
        self.assertEqual((fields["country"], fields["default_currency"], fields["business_profile[mcc]"], fields["company[tax_id]"]),
                         ("BR", "brl", "8661", "11222333000181"))
        self.assertEqual((fields["controller[stripe_dashboard][type]"], fields["controller[fees][payer]"]), ("full", "account"))
        self.assertEqual([c[0] for c in self.calls].count("account_links"), 2)
        link = [c for c in self.calls if c[0] == "account_links"][0][1]
        self.assertTrue(link["return_url"].endswith(self.home + "/stripe/volta"))
        self.assertTrue(link["refresh_url"].endswith(self.home + "/stripe/renovar"))
        self.assertIn(f"accounts/{ACCT}/capabilities/pix_payments", [c[0] for c in self.calls])
        self.assertEqual(self.one("SELECT count(*) AS n FROM fund_stripe_accounts")["n"], 1)
        with self.assertRaises(sqlite3.IntegrityError):         # o banco também recusa uma segunda conta em uso no mesmo ambiente
            self.run_sql("INSERT INTO fund_stripe_accounts(id,group_id,livemode,created) VALUES('acct_outra22',?,0,0)", (self.gid,))
        # Em produção, a igreja ganha a conta de produção; a de teste continua guardada e separada.
        self.app.config["STRIPE_SECRET_KEY"] = "sk_live_x"
        self.next_acct = "acct_producao1"
        self.connect()
        rows = {r["livemode"]: r["id"] for r in self.app_rows()}
        self.assertEqual(rows, {0: ACCT, 1: "acct_producao1"})
        self.assertEqual([c[2] for c in self.calls if c[0] == "accounts"][-1], f"fund-account-1-{self.gid}-0")

    def app_rows(self):
        with self.app.app_context():
            return get_db().execute("SELECT * FROM fund_stripe_accounts").fetchall()

    def test_stripe_waits_for_the_approval_unless_the_mode_is_open(self):
        self.ready_to_ask()
        self.ask()
        self.assertEqual(self.connect().status_code, 409)
        with self.app.app_context():
            db = get_db()
            import fundraising
            with db:
                fundraising.save_version(db, {"id": 1}, dict(fundraising.policy(db), mode="aberto"), "Modo aberto no teste")
        self.assertEqual(self.connect().status_code, 303)
        self.hook("account.updated", self.account_obj())
        self.assertIsNone(self.receiver())                       # cadastrou na Stripe, mas só recebe depois de liberada
        self.decide("aprovar")
        self.assertEqual(self.receiver()["account"], ACCT)

    def test_stripe_down_changes_nothing(self):
        self.approved()
        with patch("billing._stripe", side_effect=billing.StripeUnavailable):
            r = self.ana.post(self.home + "/stripe", data={"csrf_token": "tok"})
        self.assertEqual(r.headers["Location"], self.home + "#stripe")
        self.assertIsNone(self.one("SELECT 1 FROM fund_stripe_accounts"))

    def test_test_account_never_receives_in_production(self):
        self.ready_account()
        self.assertEqual(self.receiver(), {"account": ACCT, "mode": "direta", "livemode": 0, "simulated": False})
        self.app.config["STRIPE_SECRET_KEY"] = "sk_live_x"
        self.assertIsNone(self.receiver())
        self.assertEqual(self.hook("account.updated", self.account_obj()), 400)              # evento de teste no servidor de produção
        self.assertEqual(self.hook("account.updated", self.account_obj(), livemode=True), 400)  # a conta guardada é de teste
        self.assertIn("Cadastrar na Stripe", self.ana.get(self.home).get_data(as_text=True))     # a conta de teste não conta em produção
        # Conta simulada (homologação) também nunca recebe fora da homologação.
        self.app.config["STRIPE_SECRET_KEY"] = "sk_test_x"
        self.run_sql("UPDATE fund_stripe_accounts SET simulated=1")
        self.assertIsNone(self.receiver())
        os.environ["STAGING"] = "1"
        self.assertEqual(self.receiver()["simulated"], True)

    def test_staging_creates_a_simulated_account(self):
        self.approved()
        os.environ["STAGING"] = "1"
        with patch("billing._stripe") as api:
            self.assertEqual(self.ana.post(self.home + "/stripe", data={"csrf_token": "tok"}).status_code, 303)
        api.assert_not_called()
        self.assertTrue(self.receiver()["simulated"])
        self.assertIn("Conta simulada da homologação", self.ana.get(self.home).get_data(as_text=True))

    def test_return_from_stripe_reads_the_state_and_explains_what_is_missing(self):
        self.approved()
        self.connect()
        self.remote = self.account_obj(charges=False, payouts=False, submitted=True, due=["external_account", "representative.id_number"],
                                       past=["company.verification.document"])
        self.remote["requirements"]["current_deadline"] = int(time.time()) + 5 * 86400
        with patch("billing._stripe", side_effect=self.api):
            r = self.ana.get(self.home + "/stripe/volta")
        self.assertEqual(r.headers["Location"], self.home + "#stripe")
        page = self.ana.get(self.home).get_data(as_text=True)
        self.assertIn("Cadastrar a conta bancária da igreja.", page)
        self.assertIn("Enviar um documento da igreja, como o cartão do CNPJ ou o estatuto.", page)
        self.assertIn("Informar os dados de quem representa a igreja", page)
        self.assertIn("Continuar na Stripe", page)
        self.assertIn("prazo:", page)
        with patch("billing._stripe", side_effect=self.api):
            self.assertEqual(self.ana.get(self.home + "/stripe/renovar").headers["Location"], "https://connect.stripe.test/setup/" + ACCT)
        self.assertIsNone(self.receiver())

    def test_requirement_codes_become_sentences(self):
        self.assertEqual(fc.requirement_text("external_account"), "cadastrar a conta bancária da igreja")
        self.assertEqual(fc.requirement_text("person_1ABC.verification.document"), "completar os dados de uma pessoa da diretoria")
        self.assertEqual(fc.requirement_text("company.address.city"), "informar o endereço da igreja")
        self.assertEqual(fc.requirement_text("algo.novo"), "enviar uma informação que a Stripe pediu")

    def test_direct_charges_send_the_stripe_account_header(self):
        seen = {}

        class Answer:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def read(self):
                return b'{"ok": true}'

        def fake(request, timeout=None):
            seen.update({k.lower(): v for k, v in request.header_items()})
            return Answer()
        with self.app.app_context(), patch("billing.urlopen", side_effect=fake):
            self.assertEqual(billing._stripe("checkout/sessions", {"mode": "payment"}, account=ACCT), {"ok": True})
            self.assertEqual(seen["stripe-account"], ACCT)
            seen.clear()
            billing._stripe("balance")
            self.assertNotIn("stripe-account", seen)
            with self.assertRaises(billing.StripeUnavailable):
                billing._stripe("balance", account="acct_x\nX-Outro: 1")


class WebhookTest(ConnectBase):
    def test_signature_with_either_secret_and_unknown_account_refused(self):
        self.approved()
        self.connect()
        self.assertEqual(self.hook("account.updated", self.account_obj(), secret=SECRET_OLD), 204)       # os dois segredos valem
        self.assertEqual(self.hook("account.updated", self.account_obj(), secret="whsec_falso"), 400)
        self.assertEqual(self.hook("account.updated", self.account_obj(), stamp=int(time.time()) - 600), 400)   # velho demais
        before = self.one("SELECT count(*) AS n FROM fund_events")["n"]
        self.assertEqual(self.hook("account.updated", self.account_obj(account="acct_outra123"), account="acct_outra123"), 400)
        self.assertEqual(self.hook("account.updated", self.account_obj(), account=""), 400)                   # sem conta
        self.assertEqual(self.one("SELECT count(*) AS n FROM fund_events")["n"], before)
        self.app.config["STRIPE_CONNECT_WEBHOOK_SECRET"] = ""
        self.assertEqual(self.hook("account.updated", self.account_obj()), 503)

    def test_event_of_another_account_inside_does_not_apply(self):
        self.approved()
        self.connect()
        self.hook("account.updated", self.account_obj(account="acct_outra123"))      # assinado e da conta certa, mas o objeto é de outra
        self.assertEqual(self.one("SELECT charges_enabled FROM fund_stripe_accounts")["charges_enabled"], 0)
        self.assertEqual(self.one("SELECT note FROM fund_events")["note"], "objeto de outra conta")

    def test_repeated_event_is_not_applied_again(self):
        self.approved()
        self.connect()
        t = int(time.time())
        on = self.account_obj()
        self.assertEqual(self.hook("account.updated", on, evt="evt_ligada0001", created=t - 30), 204)
        self.assertTrue(self.receiver())
        self.assertEqual(self.hook("account.updated", self.account_obj(charges=False, past=["external_account"]), evt="evt_parada0002", created=t - 10), 204)
        self.assertIsNone(self.receiver())
        self.mails.clear()
        self.assertEqual(self.hook("account.updated", on, evt="evt_ligada0001", created=t - 30), 204)     # a Stripe repetiu o primeiro
        self.assertIsNone(self.receiver())
        self.assertEqual(self.one("SELECT count(*) AS n FROM fund_events")["n"], 2)
        # Um evento novo, mas mais antigo que o estado guardado, também não volta o relógio.
        self.assertEqual(self.hook("account.updated", on, evt="evt_atrasado003", created=t - 20), 204)
        self.assertIsNone(self.receiver())
        self.assertEqual(self.one("SELECT note FROM fund_events WHERE id='evt_atrasado003'")["note"], "mais antigo que o estado guardado")
        self.assertEqual(self.mails, [])

    def test_charges_stopped_warns_the_church_once(self):
        self.ready_account()
        self.mails.clear()
        self.hook("account.updated", self.account_obj(charges=False, past=["external_account"]), created=int(time.time()) + 1)
        self.assertEqual([m[1] for m in self.mails], ["A Stripe pede dados da igreja para continuar recebendo"])
        self.hook("account.updated", self.account_obj(charges=False, past=["external_account"]), created=int(time.time()) + 2)
        self.assertEqual(len(self.mails), 1)

    def test_capability_update_and_deauthorization(self):
        self.ready_account()
        self.hook("capability.updated", {"id": "pix_payments", "object": "capability", "account": ACCT, "status": "pending"},
                  created=int(time.time()) + 1)
        caps = json.loads(self.one("SELECT capabilities_json FROM fund_stripe_accounts")["capabilities_json"])
        self.assertEqual(caps["pix_payments"], "pending")
        self.assertTrue(self.receiver())                                         # sem Pix, ainda recebe por cartão
        self.assertEqual(self.hook("account.application.deauthorized", {"id": "ca_x", "object": "application"}), 204)
        self.assertIsNone(self.receiver())
        self.assertIn("stripe_desautorizada", self.audit())
        page = self.ana.get(self.home).get_data(as_text=True)
        self.assertIn("A igreja tirou a autorização da Bíblia de Bolso na Stripe", page)
        self.assertIn("Cadastrar a conta de novo", page)
        self.next_acct = "acct_segunda1"
        self.connect()
        self.assertEqual([c[2] for c in self.calls if c[0] == "accounts"][-1], f"fund-account-0-{self.gid}-1")
        self.assertEqual(self.one("SELECT count(*) AS n FROM fund_stripe_accounts WHERE retired IS NULL")["n"], 1)
        self.assertEqual(self.hook("account.updated", self.account_obj()), 204)  # eventos da conta antiga são recebidos e ignorados
        self.assertIsNone(self.receiver())

    def test_late_capability_event_does_not_undo_a_newer_one(self):
        self.approved()
        self.connect()
        t = int(time.time())
        self.assertEqual(self.hook("account.updated", self.account_obj(), created=t - 100), 204)
        self.assertTrue(self.receiver())
        card = {"id": "card_payments", "object": "capability", "account": ACCT}
        self.hook("capability.updated", dict(card, status="inactive"), created=t + 300)
        self.assertIsNone(self.receiver())
        self.hook("capability.updated", dict(card, status="active"), created=t + 200)       # atrasado: chegou depois do mais novo
        self.assertIsNone(self.receiver())
        self.assertEqual(self.one("SELECT note FROM fund_events ORDER BY rowid DESC LIMIT 1")["note"], "mais antigo que o estado guardado")
        # Um retrato completo mais antigo que o evento da capacidade não a sobrescreve; o resto do retrato vale.
        self.hook("account.updated", self.account_obj(payouts=False), created=t + 250)
        row = self.one("SELECT capabilities_json, payouts_enabled FROM fund_stripe_accounts")
        self.assertEqual(json.loads(row["capabilities_json"])["card_payments"], "inactive")
        self.assertEqual(row["payouts_enabled"], 0)
        self.assertIsNone(self.receiver())
        # Um retrato mais novo que o evento vale para tudo.
        self.hook("account.updated", self.account_obj(), created=t + 400)
        self.assertTrue(self.receiver())
        self.hook("capability.updated", dict(card, status="inactive"), created=t + 350)     # mais antigo que o retrato
        self.assertTrue(self.receiver())

    def test_fund_screens_draw_their_own_icons(self):
        """O base.html importa o ícone do site com o mesmo nome; as telas da arrecadação usam o próprio (sem caminho vazio)."""
        self.approved()
        pages = [(self.ana, self.home), (self.ana, self.home + "/liberar"), (self.ana, self.home + "/adesao"),
                 (self.owner, "/ademir/arrecadacao/igrejas?ver=todas"), (self.owner, "/ademir/arrecadacao/politicas"),
                 (self.owner, "/ademir/arrecadacao/termos"), (self.owner, "/ademir/arrecadacao/assinaturas")]
        for client, url in pages:
            page = client.get(url).get_data(as_text=True)
            self.assertNotIn('d=""', page, url)
            self.assertNotIn("onclick", page, url)

    def test_same_cnpj_on_another_page_is_flagged(self):
        self.ready_to_ask()
        self.ask()
        self.run_sql("""INSERT INTO groups(kind,slug,name,owner_id,created) VALUES('pagina','outra-igreja','Outra Igreja do Centro',3,0)""")
        other = self.one("SELECT id FROM groups WHERE slug='outra-igreja'")["id"]
        self.run_sql("""INSERT INTO fund_accounts(group_id,legal_name,cnpj,contact_name,contact_email,requested,first_requested,updated)
                        VALUES(?,'Outra','11222333000181','Beto','b@example.invalid',1,1,1)""", (other,))
        page = self.owner.get("/ademir/arrecadacao/igrejas").get_data(as_text=True)
        self.assertIn("O mesmo CNPJ está no pedido de: Outra Igreja do Centro", page)

    def test_admin_checks_the_account_on_stripe(self):
        self.approved()
        self.connect()
        self.remote = self.account_obj()
        with patch("billing._stripe", side_effect=self.api):
            self.decide("conferir")
        self.assertTrue(self.receiver())
        self.assertIn("stripe_conferida", self.audit())
        page = self.owner.get("/ademir/arrecadacao/igrejas?ver=aprovada").get_data(as_text=True)
        self.assertIn(ACCT, page)
        self.assertIn("Pronta para receber", page)
