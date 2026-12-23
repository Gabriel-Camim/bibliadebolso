"""Arrecadação, etapa 8: a contribuição.

Stripe sempre simulada (billing._stripe trocado); os webhooks (Connect e plataforma) são assinados de verdade, com HMAC.
E-mail simulado (fund_sign._send_mail). Ana é a responsável pela página; Beto, da equipe com arrecadação e tesouraria;
Caio tem conta e não é da equipe (sem data de nascimento); o dono do site é o usuário 1. Visitante é um cliente sem conta.
Os testes de dinheiro do PR 75 estão aqui adaptados para a cobrança direta na conta conectada.
"""
import hashlib
import hmac
import json
import re
import sqlite3
import threading
import time
from datetime import datetime
from unittest.mock import patch

import billing
import fund_give as fg
import fundraising as fr
from core import get_db
from test_fund_connect import ACCT, SECRET_NEW
from test_fund_page import PageBase

PLATFORM_SECRET = "whsec_plataforma"


class GiveBase(PageBase):
    def setUp(self):
        super().setUp()
        self.app.config.update(STRIPE_WEBHOOK_SECRET=PLATFORM_SECRET)
        self.enterContext(patch("billing._stripe", side_effect=self.stripe))     # nada sai para a Stripe de verdade
        fg._hits.clear()
        self.api_calls = []
        self.n_sessions = 0
        self.stripe_sessions = {}          # sessão que a Stripe devolve na consulta (id → objeto)
        self.n_platform = 0

    # ── Stripe simulada
    def stripe(self, path, fields=None, idem=None, account=None, **kw):
        self.api_calls.append({"path": path, "fields": fields, "idem": idem, "account": account})
        if path == "checkout/sessions":
            self.n_sessions += 1
            sid = f"cs_test{self.n_sessions:04d}"
            return {"id": sid, "url": f"https://checkout.stripe.test/c/{sid}", "expires_at": int(time.time()) + 1860}
        m = re.fullmatch(r"checkout/sessions/(cs_\w+)/expire", path)
        if m:
            return dict(self.stripe_sessions.get(m.group(1)) or {"id": m.group(1), "metadata": {"fund_donation": self.donation_of(m.group(1))}},
                        status="expired", payment_status="unpaid")
        m = re.fullmatch(r"checkout/sessions/(cs_\w+)\?expand\[\]=payment_intent", path)
        if m:
            return self.stripe_sessions.get(m.group(1)) or {"id": m.group(1), "status": "open", "payment_status": "unpaid",
                                                   "metadata": {"fund_donation": self.donation_of(m.group(1))}}
        return {}

    def scalls(self, start="checkout/sessions"):
        return [c for c in self.api_calls if c["path"].startswith(start)]

    def donation_of(self, sid):
        row = self.one("SELECT id FROM fund_donations WHERE session_id=?", (sid,))
        return row["id"] if row else ""

    def row(self, token):
        return dict(self.one("SELECT * FROM fund_donations WHERE id=?", (token,)))

    def gform(self, **over):
        data = {"csrf_token": "tok", "valor": "5000", "outro": "", "meio": "pix", "mostrar": "anonimo", "nome": "",
                "email": "marta@example.invalid", "maior": "1", "consinto": "1"}
        data.update(over)
        return {k: v for k, v in data.items() if v is not None}

    def give(self, cid, client=None, expect=303, **over):
        """Começa uma contribuição. Devolve o código da contribuição (ou a resposta, se não for 303)."""
        before = self.n_sessions
        with patch("billing._stripe", side_effect=self.stripe):
            r = (client or self.visitor).post(f"/campanhas/{cid}/contribuir", data=self.gform(**over))
        self.assertEqual(r.status_code, expect, r.get_data(as_text=True)[-2500:])
        if expect != 303:
            return r
        self.assertEqual(self.n_sessions, before + 1)
        self.assertTrue(r.headers["Location"].startswith("https://checkout.stripe.test/c/cs_test"))
        return self.scalls()[-1]["fields"]["metadata[fund_donation]"]

    def refused(self, cid, client=None, expect=None, **over):
        """A contribuição é recusada antes de criar a sessão: nada chega à Stripe e nada é gravado."""
        n = self.one("SELECT count(*) AS n FROM fund_donations")["n"]
        with patch("billing._stripe", side_effect=self.stripe) as api:
            r = (client or self.visitor).post(f"/campanhas/{cid}/contribuir", data=self.gform(**over))
        api.assert_not_called()
        self.assertEqual(self.one("SELECT count(*) AS n FROM fund_donations")["n"], n)
        if expect:
            self.assertEqual(r.status_code, expect, over)
        return r

    def session(self, token, paid=True, status=None, amount=None, **extra):
        row = self.row(token)
        out = {"id": row["session_id"], "object": "checkout.session", "status": status or ("complete" if paid else "open"),
               "payment_status": "paid" if paid else "unpaid", "amount_total": row["total_cents"] if amount is None else amount,
               "currency": "brl", "payment_intent": "pi_" + row["session_id"][3:], "metadata": {"fund_donation": token},
               "customer_details": {"email": "quemdeu@example.invalid"}}
        out.update(extra)
        return out

    def cx(self, kind, obj, account=ACCT, **kw):
        return self.hook(kind, obj, account=account, **kw)

    def platform(self, kind, obj, livemode=False):
        self.n_platform += 1
        stamp = str(int(time.time()))
        body = json.dumps({"id": f"evt_plat{self.n_platform:05d}", "type": kind, "created": int(stamp), "livemode": livemode,
                           "data": {"object": obj}}).encode()
        sig = hmac.new(PLATFORM_SECRET.encode(), stamp.encode() + b"." + body, hashlib.sha256).hexdigest()
        return self.app.test_client().post("/webhooks/stripe", data=body, content_type="application/json",
                                           headers={"Stripe-Signature": f"t={stamp},v1={sig}"}).status_code

    def paid(self, cid, **over):
        token = self.give(cid, **over)
        self.assertEqual(self.cx("checkout.session.completed", self.session(token)), 204)
        self.assertEqual(self.row(token)["status"], "paid")
        return token

    def receipts(self):
        return [m for m in self.mails if m[1].startswith("Recibo da sua contribuição")]

    def totals(self, cid):
        with self.app.test_request_context():
            return fg.totals(get_db(), cid)


class AmountTest(GiveBase):
    def test_value_and_fee_come_only_from_the_server(self):
        cid = self.opened()
        token = self.give(cid, client=self.caio, valor="outro", outro="123,45", meio="card", fee_cents="0", application_fee_amount="0",
                          fee="0", destination="acct_golpe", account="acct_golpe", total_cents="1", campaign_id="999", livemode="1")
        call = self.scalls()[-1]
        sent = call["fields"]
        self.assertEqual(call["account"], ACCT)                     # cobrança direta: cabeçalho Stripe-Account da igreja
        self.assertEqual(call["idem"], f"fund-{token}")
        # 2,5% de 123,45 = 3,08625, arredondado para 3,09
        self.assertEqual(sent["payment_intent_data[application_fee_amount]"], "309")
        self.assertEqual(sent["line_items[0][price_data][unit_amount]"], "12345")
        self.assertEqual(sent["line_items[0][price_data][currency]"], "brl")
        self.assertEqual(sent["payment_method_types[0]"], "card")
        self.assertEqual((sent["mode"], sent["submit_type"], sent["locale"]), ("payment", "donate", "pt-BR"))
        self.assertEqual(sent["payment_intent_data[metadata][fund_donation]"], token)
        self.assertNotIn("payment_intent_data[on_behalf_of]", sent)
        self.assertNotIn("payment_intent_data[transfer_data][destination]", sent)
        self.assertEqual(sent["success_url"], f"https://bibliadebolso.com/contribuicao/{token}")
        self.assertEqual(sent["cancel_url"], f"https://bibliadebolso.com/contribuicao/{token}?cancelou=1")
        self.assertGreaterEqual(int(sent["expires_at"]) - int(time.time()), 30 * 60)
        self.assertEqual(len(token), 32)                            # 24 bytes aleatórios
        row = self.row(token)
        self.assertEqual((row["amount_cents"], row["cover_cents"], row["total_cents"], row["fee_cents"], row["user_id"], row["status"],
                          row["stripe_account"], row["charge_mode"], row["livemode"], row["receipt_no"]),
                         (12345, 0, 12345, 309, 4, "pending", ACCT, "direta", 0, None))
        self.assertEqual(row["consent_version"], fg.CONSENT_VERSION)

    def test_pix_code_lasts_thirty_minutes(self):
        cid = self.opened()
        self.give(cid)
        sent = self.scalls()[-1]["fields"]
        self.assertEqual((sent["payment_method_types[0]"], sent["payment_method_options[pix][expires_after_seconds]"]), ("pix", "1800"))
        self.assertEqual(sent["payment_intent_data[application_fee_amount]"], "125")

    def test_cover_the_fees_is_computed_by_the_server(self):
        cid = self.opened()
        token = self.give(cid, cobrir="1")
        row = self.row(token)
        self.assertEqual((row["amount_cents"], row["cover_cents"], row["total_cents"]), (5000, 128, 5128))
        self.assertEqual(row["total_cents"] - row["fee_cents"], 5000)          # a igreja recebe os R$ 50 sem a taxa do site
        self.assertEqual(self.scalls()[-1]["fields"]["line_items[0][price_data][unit_amount]"], "5128")
        with self.app.test_request_context():       # no cartão a estimativa da tarifa também entra
            camp = dict(self.camp(cid))
            pol = fr.policy(get_db())
            q = fg.quote(camp, pol, 5000, "card", True)
        self.assertGreaterEqual(q["total"] - q["fee"] - q["cost"], 5000)
        self.assertLess(q["total"] - q["fee"] - q["cost"], 5010)

    def test_bad_amounts_never_reach_stripe(self):
        cid = self.opened()
        for over in ({"valor": "499"}, {"valor": "500001"}, {"valor": "-10000"}, {"valor": "1e5"}, {"valor": "10000.5"}, {"valor": ""},
                     {"valor": "outro", "outro": "abc"}, {"valor": "outro", "outro": "4,99"}, {"valor": "outro", "outro": "nan"},
                     {"valor": "outro", "outro": "inf"}, {"valor": "outro", "outro": "5.000,01"}, {"meio": "boleto"}, {"meio": ""}):
            with self.subTest(over=over):
                self.refused(cid, expect=422, **over)

    def test_step_two_page_and_live_quote(self):
        cid = self.opened()
        r = self.visitor.get(f"/campanhas/{cid}/contribuir?valor=10000&meio=pix")
        html = r.get_data(as_text=True)
        self.assertEqual(r.status_code, 200)
        for piece in ("Como você quer aparecer", "R$ 100,00 por Pix", "Não mostrar meu nome", "Só a tesouraria da igreja vê meu nome",
                      "Mostrar meu nome na campanha", "E-mail para o recibo", "A igreja nunca vê o seu e-mail.", "Tenho 18 anos ou mais.",
                      fg.CONSENT_TEXT, "Continuar para o pagamento", "Vai para a Igreja Batista Esperança", "R$ 97,50"):
            self.assertIn(piece, html)
        self.assertNotIn('name="mensagem"', html)                     # a política nasce sem mensagem
        self.assertEqual(r.headers.get("X-Robots-Tag"), "noindex")
        self.assertIsNone(re.search(r"<[^>]+\son[a-z]+=", html))           # CSP: nenhum on...= no HTML
        out = self.visitor.get(f"/campanhas/{cid}/contribuir/conta?valor=outro&outro=80&meio=card&cobrir=1").get_json()
        self.assertTrue(out["ok"])
        self.assertTrue(out["summary"].endswith("por Cartão"))
        self.assertIn("Taxa da Bíblia de Bolso (2,50%), já incluída", [l["label"] for l in out["lines"]])
        bad = self.visitor.get(f"/campanhas/{cid}/contribuir/conta?valor=outro&outro=6000&meio=pix").get_json()
        self.assertEqual((bad["ok"], bad["error"]), (False, "O máximo por contribuição é R$ 5.000."))
        r = self.visitor.get(f"/campanhas/{cid}/contribuir?valor=outro&outro=6000&meio=pix")
        self.assertEqual(r.status_code, 422)
        self.assertIn("Para valores maiores, fale com a igreja", r.get_data(as_text=True))

    def test_message_only_when_the_policy_allows(self):
        cid = self.opened()
        self.policy(gift_message=True)
        # a campanha guardou a versão da política de quando foi enviada: a mensagem não aparece nela
        self.assertNotIn('name="mensagem"', self.visitor.get(f"/campanhas/{cid}/contribuir?valor=5000&meio=pix").get_data(as_text=True))
        self.run_sql("UPDATE fund_campaigns SET policy_version_id=(SELECT max(id) FROM fund_policy_versions) WHERE id=?", (cid,))
        self.assertIn('name="mensagem"', self.visitor.get(f"/campanhas/{cid}/contribuir?valor=5000&meio=pix").get_data(as_text=True))
        self.refused(cid, expect=422, mensagem="Veja em https://golpe.example")
        token = self.give(cid, mensagem="Que Deus abençoe a obra.")
        self.assertEqual(self.row(token)["message"], "Que Deus abençoe a obra.")


class WhoTest(GiveBase):
    def test_minors_never_reach_stripe(self):
        cid = self.opened()
        self.run_sql("INSERT INTO social_prefs(user_id,birthdate) VALUES(4,?)", (f"{datetime.now().year - 15}-01-01",))
        r = self.refused(cid, client=self.caio, expect=403)
        self.assertIn("Contribuições a partir de 18 anos.", r.get_data(as_text=True))
        html = self.caio.get(self.page_url(cid)).get_data(as_text=True)
        self.assertIn("Contribuições a partir de 18 anos. Você pode orar e compartilhar a campanha.", html)
        self.assertNotIn(f'action="/campanhas/{cid}/contribuir"', html)
        # sem conta, a caixa dos 18 anos é obrigatória
        self.refused(cid, expect=422, maior=None)
        # com conta e data de nascimento de adulto, a caixa não aparece nem é pedida
        self.assertNotIn('name="maior"', self.ana.get(f"/campanhas/{cid}/contribuir?valor=5000&meio=pix").get_data(as_text=True))
        self.give(cid, client=self.ana, maior=None)

    def test_consent_email_and_name_are_checked(self):
        cid = self.opened()
        self.refused(cid, expect=422, consinto=None)
        self.refused(cid, expect=422, email="sem-arroba")
        self.refused(cid, expect=422, mostrar="publico", nome="")
        token = self.give(cid, mostrar="publico", nome="  Marta   Lima ")
        self.assertEqual((self.row(token)["name"], self.row(token)["name_mode"]), ("Marta Lima", "publico"))
        token = self.give(cid, mostrar="anonimo", nome="Marta Lima")
        self.assertEqual((self.row(token)["name"], self.row(token)["name_mode"]), ("", "anonimo"))
        token = self.give(cid, mostrar="inventado", nome="Marta")
        self.assertEqual(self.row(token)["name_mode"], "anonimo")

    def test_big_gifts_need_an_account_and_the_day_limit_counts(self):
        cid = self.opened()
        self.refused(cid, expect=422, valor="outro", outro="3.500,00")      # acima de R$ 3.000 sem conta
        self.give(cid, client=self.caio, valor="outro", outro="3.500,00", meio="card")
        self.policy(daily_per_person_cents=500_000)
        self.run_sql("UPDATE fund_campaigns SET policy_version_id=(SELECT max(id) FROM fund_policy_versions) WHERE id=?", (cid,))
        self.refused(cid, client=self.caio, expect=422, valor="outro", outro="2.000,00", meio="card")

    def test_two_gifts_at_once_do_not_pass_the_day_limit(self):
        """Duas de R$ 60 da mesma pessoa ao mesmo tempo, num limite de R$ 100: a segunda entra entre a leitura do total e a
        gravação da primeira. Com a soma e a gravação na mesma trava de escrita, ela espera, lê R$ 60 e é recusada."""
        cid = self.opened()
        self.policy(daily_per_person_cents=10_000)
        self.run_sql("UPDATE fund_campaigns SET policy_version_id=(SELECT max(id) FROM fund_policy_versions) WHERE id=?", (cid,))
        real, second_done, results = fg.day_total, threading.Event(), {}
        first = threading.get_ident()

        def second():
            try:
                results["second"] = self.client(None).post(f"/campanhas/{cid}/contribuir",
                                                           data=self.gform(valor="outro", outro="60,00", meio="card"))
            finally:
                second_done.set()
        other = threading.Thread(target=second)

        def slow_total(*args):
            total = real(*args)
            if threading.get_ident() == first:     # a primeira já leu o total e ainda não gravou: a segunda entra agora
                other.start()
                second_done.wait(1.5)              # sem a trava, a segunda termina aqui dentro; com ela, espera a primeira
            return total
        with patch.object(fg, "day_total", side_effect=slow_total):
            results["first"] = self.client(None).post(f"/campanhas/{cid}/contribuir",
                                                      data=self.gform(valor="outro", outro="60,00", meio="card"))
            other.join(20)
        self.assertEqual(results["first"].status_code, 303)
        self.assertEqual(results["second"].status_code, 422)
        self.assertIn("Este valor passa do limite de R$ 100 por pessoa em 24 horas", results["second"].get_data(as_text=True))
        self.assertEqual(self.one("SELECT count(*) AS n FROM fund_donations")["n"], 1)
        self.assertEqual(self.n_sessions, 1)

    def test_too_many_tries_from_one_address(self):
        cid = self.opened()
        fg._hits.clear()
        with patch.object(fg, "HITS_PER_IP", 2):
            self.give(cid)
            self.give(cid)
            self.refused(cid, expect=429)


class ClosedTest(GiveBase):
    def assert_closed(self, cid, text):
        self.refused(cid, expect=409)
        html = self.visitor.get(self.page_url(cid)).get_data(as_text=True)
        self.assertIn(text, html)
        self.assertRegex(html, r'<button class="fp-btn block" type="button" disabled[^>]*>.*?Contribuir</button>')
        self.assertEqual(self.visitor.get(f"/campanhas/{cid}/contribuir?valor=5000&meio=pix").status_code, 409)

    def test_paused_campaign(self):
        cid = self.opened()
        self.apply(cid, "pausar", 2, reason="Conferindo os orçamentos")
        self.assert_closed(cid, "Contribuições pausadas pela igreja.")

    def test_module_off_and_stop_everything(self):
        cid = self.opened()
        with self.app.app_context():
            db = get_db()
            with db:
                db.execute("INSERT INTO fund_settings(key,value) VALUES('stop', ?)", (json.dumps({"at": 1, "by": 1, "reason": "teste geral"}),))
        self.assert_closed(cid, "As contribuições estão suspensas em todo o site por enquanto.")
        self.run_sql("DELETE FROM fund_settings WHERE key='stop'")
        self.policy(enabled=False)
        self.refused(cid)            # módulo desligado: a página some (404) para o público
        self.assertEqual(self.visitor.get(self.page_url(cid)).status_code, 404)

    def test_church_account_without_release(self):
        cid = self.opened()
        self.assertEqual(self.hook("account.updated", self.account_obj(charges=False, past=["external_account"])), 204)
        self.assert_closed(cid, "Contribuições pausadas enquanto a igreja resolve um cadastro na Stripe.")
        self.assertEqual(self.hook("account.updated", self.account_obj()), 204)
        self.give(cid)
        self.decide("suspender", reason="Documentos em análise")
        # etapa 16: a suspensão da igreja suspende as campanhas dela
        self.assertEqual(self.camp(cid)["status"], "suspensa")
        self.refused(cid, expect=409)
        self.assertIn("Campanha suspensa pela Bíblia de Bolso", self.visitor.get(self.page_url(cid)).get_data(as_text=True))

    def test_scheduled_and_ended_campaigns(self):
        cid = self.opened()
        for status, text in (("encerrada", "A campanha terminou e não recebe mais contribuições."),
                             ("concluida", "A campanha terminou e as contas foram apresentadas.")):
            self.status(cid, status, status_at=1_799_000_000)
            self.assert_closed(cid, text)

    def test_stripe_down_charges_nothing(self):
        cid = self.opened()
        with patch("billing._stripe", side_effect=billing.StripeUnavailable):
            r = self.visitor.post(f"/campanhas/{cid}/contribuir", data=self.gform())
        self.assertEqual(r.status_code, 503)
        self.assertIn("Nada foi cobrado.", r.get_data(as_text=True))
        self.assertEqual(self.one("SELECT status FROM fund_donations")["status"], "cancelled")
        self.assertEqual(self.totals(cid), {"cents": 0, "count": 0})

    def test_no_transaction_is_open_while_waiting_for_stripe(self):
        cid = self.opened()
        states = []

        def api(path, *args, **kwargs):
            states.append(get_db().in_transaction)
            return self.stripe(path, *args, **kwargs)
        with patch("billing._stripe", side_effect=api):
            self.visitor.post(f"/campanhas/{cid}/contribuir", data=self.gform())
            token = self.one("SELECT id FROM fund_donations")["id"]
            self.visitor.get(f"/contribuicao/{token}")
            self.apply(cid, "pausar", 2)
        self.assertEqual(states, [False, False, False])


class ConfirmTest(GiveBase):
    def test_card_paid_by_the_connect_webhook(self):
        cid = self.opened()
        token = self.give(cid, meio="card")
        self.assertEqual(self.cx("checkout.session.completed", self.session(token)), 204)
        row = self.row(token)
        self.assertEqual((row["status"], row["payment_intent"], row["email"], row["receipt_seq"]), ("paid", "pi_" + row["session_id"][3:],
                                                                                                 "marta@example.invalid", 1))
        self.assertEqual(row["receipt_no"], f"BB-TESTE-{self.gid}-{datetime.fromtimestamp(row['paid_at'], fr.BRT).year}-000001")
        self.assertEqual(self.totals(cid), {"cents": 5000, "count": 1})
        self.assertEqual(self.one("SELECT note FROM fund_events ORDER BY received DESC, rowid DESC LIMIT 1")["note"], "paga")

    def test_pix_confirms_with_async_payment_succeeded(self):
        cid = self.opened()
        token = self.give(cid)
        pending = self.session(token, paid=False, status="complete")
        self.assertEqual(self.cx("checkout.session.completed", pending), 204)
        self.assertEqual(self.row(token)["status"], "awaiting")
        self.assertEqual(self.totals(cid)["count"], 0)
        self.assertEqual(self.receipts(), [])
        self.assertEqual(self.cx("checkout.session.async_payment_succeeded", self.session(token)), 204)
        self.assertEqual(self.row(token)["status"], "paid")
        self.assertEqual(self.totals(cid), {"cents": 5000, "count": 1})
        self.assertEqual(len(self.receipts()), 1)
        # um completed atrasado (sem pagamento) não desfaz o pago
        self.assertEqual(self.cx("checkout.session.completed", pending), 204)
        self.assertEqual(self.row(token)["status"], "paid")

    def test_pix_that_fails_or_expires(self):
        cid = self.opened()
        token = self.give(cid)
        self.cx("checkout.session.completed", self.session(token, paid=False, status="complete"))
        self.assertEqual(self.cx("checkout.session.async_payment_failed", self.session(token, paid=False, status="complete")), 204)
        self.assertEqual(self.row(token)["status"], "failed")
        other = self.give(cid)
        self.assertEqual(self.cx("checkout.session.expired", self.session(other, paid=False, status="expired")), 204)
        self.assertEqual(self.row(other)["status"], "expired")
        self.assertEqual(self.totals(cid), {"cents": 0, "count": 0})
        self.assertIsNone(self.row(other)["receipt_no"])

    def test_confirmation_is_idempotent_from_both_sides(self):
        cid = self.opened()
        token = self.give(cid)
        sess = self.session(token)
        self.stripe_sessions[sess["id"]] = sess
        with patch("billing._stripe", side_effect=self.stripe):
            r = self.visitor.get(f"/contribuicao/{token}")             # a volta chega antes do aviso da Stripe
        self.assertEqual(r.status_code, 200)
        self.assertIn("Recebido. Obrigado.", r.get_data(as_text=True))
        number = self.row(token)["receipt_no"]
        for kind in ("checkout.session.completed", "checkout.session.completed", "checkout.session.async_payment_succeeded",
                     "checkout.session.expired"):
            self.assertEqual(self.cx(kind, sess), 204)
        evt = "evt_repetido00001"
        self.assertEqual(self.cx("checkout.session.completed", sess, evt=evt), 204)
        self.assertEqual(self.cx("checkout.session.completed", sess, evt=evt), 204)         # o mesmo evento: fund_events
        self.assertEqual(self.one("SELECT count(*) AS n FROM fund_events WHERE id=?", (evt,))["n"], 1)
        with patch("billing._stripe", side_effect=self.stripe):
            self.visitor.get(f"/contribuicao/{token}")
        row = self.row(token)
        self.assertEqual((row["status"], row["receipt_no"], row["mailed"]), ("paid", number, 1))
        self.assertEqual(len(self.receipts()), 1)
        self.assertEqual(self.totals(cid), {"cents": 5000, "count": 1})
        self.assertEqual(self.one("SELECT last FROM fund_receipt_seq")["last"], 1)

    def test_event_from_another_account_is_refused(self):
        cid = self.opened()
        token = self.give(cid)
        self.run_sql("""INSERT INTO fund_stripe_accounts(id,group_id,livemode,charges_enabled,capabilities_json,created)
                        VALUES('acct_outraigreja',999,0,1,'{}',0)""")
        self.assertEqual(self.cx("checkout.session.completed", self.session(token), account="acct_outraigreja"), 204)
        self.assertEqual(self.row(token)["status"], "pending")
        self.assertEqual(self.one("SELECT note FROM fund_events WHERE account='acct_outraigreja'")["note"],
                         "recusado: conta diferente da campanha")
        self.assertEqual(self.cx("checkout.session.completed", self.session(token), account="acct_desconhecida"), 400)
        self.assertEqual(self.row(token)["status"], "pending")

    def test_session_that_does_not_match_is_refused(self):
        cid = self.opened()
        token = self.give(cid)
        for change in ({"amount": 100}, {"amount": 1_000_000}, {"currency": "usd"}, {"id": "cs_outra"},
                       {"metadata": {"fund_donation": "inventada"}}, {"metadata": {}}):
            with self.subTest(change=change):
                amount = change.pop("amount", None)
                self.assertEqual(self.cx("checkout.session.completed", self.session(token, amount=amount, **change)), 204)
                self.assertEqual(self.row(token)["status"], "pending")
        self.assertEqual(self.hook("checkout.session.completed", self.session(token), secret="errado"), 400)
        self.assertEqual(self.hook("checkout.session.completed", self.session(token), livemode=True), 400)
        self.assertEqual(self.row(token)["status"], "pending")

    def test_return_page_states(self):
        cid = self.opened()
        token = self.give(cid)
        sid = self.row(token)["session_id"]
        # Pix esperando o banco: QR e o código copia e cola, vindos do PaymentIntent
        self.stripe_sessions[sid] = self.session(token, paid=False, status="complete", payment_intent={
            "id": "pi_x", "next_action": {"type": "pix_display_qr_code", "pix_display_qr_code": {
                "data": "00020101021226870014br.gov.bcb.pix2565pix.example/qr/teste", "expires_at": int(time.time()) + 1700}}})
        with patch("billing._stripe", side_effect=self.stripe):
            r = self.visitor.get(f"/contribuicao/{token}")
        html = r.get_data(as_text=True)
        self.assertEqual((r.status_code, r.headers["Cache-Control"], r.headers["X-Robots-Tag"]), (200, "private, no-store", "noindex, nofollow"))
        self.assertIn('<meta name="referrer" content="no-referrer">', html)        # o código do endereço não vaza para outro site
        for piece in ("Estamos esperando o Pix", "Pague <b>R$ 50,00</b> no app do seu banco.", "Copiar o código Pix",
                      "00020101021226870014br.gov.bcb.pix", "Já paguei, conferir", "O código vale por 30 minutos, até", "<svg",
                      f'data-give-poll="/contribuicao/{token}/estado"'):
            self.assertIn(piece, html)
        self.assertEqual(self.row(token)["status"], "awaiting")
        self.assertEqual(self.visitor.get(f"/contribuicao/{token}/estado").get_json(), {"key": "pix"})
        self.assertEqual(self.visitor.get(f"/contribuicao/{token}/recibo").status_code, 303)     # recibo só depois de pago
        # pago
        self.assertEqual(self.cx("checkout.session.async_payment_succeeded", self.session(token)), 204)
        html = self.visitor.get(f"/contribuicao/{token}").get_data(as_text=True)
        self.assertIn("Recebido. Obrigado.", html)
        self.assertIn(f"O recibo {self.row(token)['receipt_no']} foi para marta@example.invalid.", html)
        self.assertIn("Contar que contribuí", html)
        r = self.visitor.get(f"/contribuicao/{token}/recibo")
        html = r.get_data(as_text=True)
        for piece in ("Recibo de contribuição", self.row(token)["receipt_no"], "R$ 50,00", "Igreja Evangélica Esperança de Campinas",
                      "CNPJ 11.222.333/0001-81", "Pix", "R$ 1,25, incluída no valor", fg.TAX_NOTE, "data-print"):
            self.assertIn(piece, html)
        self.assertEqual(self.visitor.get("/contribuicao/inventado-mas-com-tamanho-ok-123").status_code, 404)
        self.assertEqual(self.visitor.get("/contribuicao/x").status_code, 404)

    def test_cancel_return_expires_the_session(self):
        cid = self.opened()
        token = self.give(cid, meio="card")
        with patch("billing._stripe", side_effect=self.stripe):
            html = self.visitor.get(f"/contribuicao/{token}?cancelou=1").get_data(as_text=True)
        self.assertIn("Pagamento não concluído", html)
        self.assertIn("Você saiu da página da Stripe antes de pagar. Nada foi cobrado.", html)
        expire = self.scalls(f"checkout/sessions/{self.row(token)['session_id']}/expire")
        self.assertEqual(len(expire), 1)
        self.assertEqual(expire[0]["account"], ACCT)
        self.assertEqual(self.row(token)["status"], "cancelled")
        self.assertIn("valor=outro&amp;outro=50%2C00&amp;meio=card#contribuir", html)        # "Tentar de novo" volta com o valor
        # se mesmo assim o pagamento chegar, conta
        self.assertEqual(self.cx("checkout.session.completed", self.session(token)), 204)
        self.assertEqual(self.row(token)["status"], "paid")

    def stripe_expire_fails(self, path, *args, **kwargs):
        """A Stripe não confirma a expiração: tempo esgotado ou recusa (a sessão acabou de ser paga). O resto responde."""
        if path.endswith("/expire"):
            self.api_calls.append({"path": path, "fields": None, "idem": None, "account": kwargs.get("account")})
            raise billing.StripeUnavailable
        return self.stripe(path, *args, **kwargs)

    def assert_unconfirmed(self, html, token):
        """A volta diz que o resultado não está confirmado, sem dizer que nada foi cobrado e sem oferecer pagar de novo."""
        self.assertIn("Conferindo o pagamento", html)
        self.assertIn("Pedimos à Stripe para fechar a página de pagamento de <b>R$ 50,00</b>, mas ela ainda não confirmou.", html)
        self.assertIn("Não pague de novo enquanto isso.", html)
        self.assertIn(f'data-give-poll="/contribuicao/{token}/estado" data-give-key="confirmando"', html)
        for piece in ("Nada foi cobrado", "Tentar de novo", "Voltar para o pagamento", "valor=outro"):
            self.assertNotIn(piece, html)
        row = self.row(token)
        self.assertEqual(row["status"], "pending")
        self.assertIsNotNone(row["cancel_asked"])
        self.assertEqual(self.visitor.get(f"/contribuicao/{token}/estado").get_json(), {"key": "confirmando"})

    def test_cancel_with_network_error_stays_open_until_the_webhook_confirms(self):
        cid = self.opened()
        token = self.give(cid, meio="card")
        sid = self.row(token)["session_id"]
        with patch("billing._stripe", side_effect=self.stripe_expire_fails):
            html = self.visitor.get(f"/contribuicao/{token}?cancelou=1").get_data(as_text=True)
        self.assertEqual(len(self.scalls(f"checkout/sessions/{sid}/expire")), 1)
        self.assert_unconfirmed(html, token)
        with self.app.test_request_context():     # o agendador tenta de novo; a Stripe continua sem responder
            with patch("billing._stripe", side_effect=self.stripe_expire_fails):
                self.assertEqual(fg.tick(get_db())["expiradas"], 0)
        self.assertEqual(len(self.scalls(f"checkout/sessions/{sid}/expire")), 2)
        self.assertEqual(self.row(token)["status"], "pending")
        # a pessoa tinha pagado: o webhook confirma, o recibo sai uma vez
        self.assertEqual(self.cx("checkout.session.completed", self.session(token)), 204)
        self.assertEqual(self.row(token)["status"], "paid")
        self.assertEqual(self.cx("checkout.session.completed", self.session(token)), 204)
        self.stripe_sessions[sid] = self.session(token)
        html = self.visitor.get(f"/contribuicao/{token}?cancelou=1").get_data(as_text=True)
        self.assertIn("Recebido. Obrigado.", html)
        with self.app.test_request_context():
            fg.tick(get_db())
        self.assertEqual(self.row(token)["status"], "paid")
        self.assertEqual([m[0] for m in self.receipts()], ["marta@example.invalid"])
        self.assertEqual(self.totals(cid), {"cents": 5000, "count": 1})

    def test_cancel_refused_because_just_paid_is_confirmed_by_refresh(self):
        cid = self.opened()
        token = self.give(cid, meio="card")
        sid = self.row(token)["session_id"]
        # A Stripe recusa a expiração (a sessão terminou logo antes) e a consulta ainda mostra a sessão aberta.
        with patch("billing._stripe", side_effect=self.stripe_expire_fails):
            html = self.visitor.get(f"/contribuicao/{token}?cancelou=1").get_data(as_text=True)
        self.assert_unconfirmed(html, token)
        self.assertEqual(self.receipts(), [])
        self.assertEqual(self.totals(cid), {"cents": 0, "count": 0})
        # o acompanhamento consulta de novo e vê o pagamento: paga, com recibo, uma vez
        self.stripe_sessions[sid] = self.session(token)
        self.run_sql("UPDATE fund_donations SET checked=checked-60 WHERE id=?", (token,))
        self.assertEqual(self.visitor.get(f"/contribuicao/{token}/estado").get_json(), {"key": "recebido"})
        row = self.row(token)
        self.assertEqual((row["status"], row["payment_intent"]), ("paid", "pi_" + sid[3:]))
        self.assertIn("Recebido. Obrigado.", self.visitor.get(f"/contribuicao/{token}").get_data(as_text=True))
        self.assertEqual(self.cx("checkout.session.completed", self.session(token)), 204)     # o webhook atrasado não repete
        self.assertEqual(self.row(token)["receipt_no"], row["receipt_no"])
        self.assertEqual(len(self.receipts()), 1)
        self.assertEqual(self.totals(cid), {"cents": 5000, "count": 1})

    def test_cancel_refused_then_refresh_sees_the_payment_at_once(self):
        cid = self.opened()
        token = self.give(cid, meio="card")
        sid = self.row(token)["session_id"]
        reads = []

        def api(path, *args, **kwargs):      # a primeira consulta vê a sessão aberta; depois da recusa, ela já está paga
            if "?expand" in path:
                reads.append(path)
                if len(reads) > 1:
                    self.stripe_sessions[sid] = self.session(token)
            return self.stripe_expire_fails(path, *args, **kwargs)
        with patch("billing._stripe", side_effect=api):
            html = self.visitor.get(f"/contribuicao/{token}?cancelou=1").get_data(as_text=True)
        self.assertEqual(len(reads), 2)
        self.assertIn("Recebido. Obrigado.", html)
        self.assertEqual(self.row(token)["status"], "paid")
        self.assertEqual(len(self.receipts()), 1)

    def test_unconfirmed_cancel_ends_cancelled_when_stripe_confirms(self):
        cid = self.opened()
        token = self.give(cid, meio="card")
        with patch("billing._stripe", side_effect=self.stripe_expire_fails):
            self.visitor.get(f"/contribuicao/{token}?cancelou=1")
        self.assertEqual(self.row(token)["status"], "pending")
        with self.app.test_request_context():     # o agendador tenta de novo e agora a Stripe confirma a expiração
            self.assertEqual(fg.tick(get_db())["expiradas"], 1)
        self.assertEqual(self.row(token)["status"], "cancelled")
        html = self.visitor.get(f"/contribuicao/{token}").get_data(as_text=True)
        self.assertIn("Você saiu da página da Stripe antes de pagar. Nada foi cobrado.", html)
        # o aviso de sessão vencida que chega depois não muda nada
        self.assertEqual(self.cx("checkout.session.expired", self.session(token, paid=False, status="expired")), 204)
        self.assertEqual(self.row(token)["status"], "cancelled")
        self.assertEqual(self.receipts(), [])


class ReceiptTest(GiveBase):
    def test_numbers_have_no_gaps_and_no_repeats(self):
        cid = self.opened()
        tokens = [self.give(cid) for _ in range(6)]
        order = [2, 0, 4, 0, 2, 3]                 # repetidos não gastam número
        self.cx("checkout.session.expired", self.session(tokens[1], paid=False, status="expired"))   # vencida: sem número
        self.cx("checkout.session.async_payment_failed", self.session(tokens[5], paid=False, status="complete"))
        for i in order:
            self.assertEqual(self.cx("checkout.session.completed", self.session(tokens[i])), 204)
        seqs = {i: self.row(tokens[i])["receipt_seq"] for i in range(6)}
        self.assertEqual([seqs[i] for i in (2, 0, 4, 3)], [1, 2, 3, 4])
        self.assertEqual((seqs[1], seqs[5]), (None, None))
        numbers = [r["receipt_no"] for r in self.query("SELECT receipt_no FROM fund_donations WHERE receipt_no IS NOT NULL")]
        self.assertEqual(len(numbers), len(set(numbers)))
        # pagamento que chega depois de vencer recebe o próximo número, sem buraco
        self.cx("checkout.session.completed", self.session(tokens[1]))
        self.assertEqual(self.row(tokens[1])["receipt_seq"], 5)
        # o número não muda e o registro não se apaga
        with self.assertRaises(sqlite3.IntegrityError):
            self.run_sql("UPDATE fund_donations SET receipt_no='BB-X' WHERE id=?", (tokens[0],))
        with self.assertRaises(sqlite3.IntegrityError):
            self.run_sql("DELETE FROM fund_donations WHERE id=?", (tokens[0],))
        with self.assertRaises(sqlite3.IntegrityError):
            self.run_sql("UPDATE fund_donations SET receipt_no=NULL, receipt_seq=NULL WHERE id=?", (tokens[0],))

    def test_numbers_are_per_church(self):
        cid = self.opened()
        token = self.paid(cid)
        self.run_sql("INSERT INTO fund_receipt_seq(group_id, year, livemode, last) VALUES(999, ?, 0, 41)",
                     (datetime.fromtimestamp(time.time(), fr.BRT).year,))
        other = self.paid(cid)
        self.assertEqual((self.row(token)["receipt_seq"], self.row(other)["receipt_seq"]), (1, 2))

    def test_receipt_email_goes_only_to_who_gave(self):
        cid = self.opened()
        token = self.paid(cid, mostrar="publico", nome="Marta Lima", cobrir="1")
        (to, subject, text), = self.receipts()
        row = self.row(token)
        self.assertEqual(to, "marta@example.invalid")
        self.assertEqual(subject, "Recibo da sua contribuição: Telhado novo do templo")
        for piece in ("Olá, Marta.", "Recebemos a sua contribuição de R$ 51,28 para a campanha “Telhado novo do templo”",
                      "Igreja Evangélica Esperança de Campinas, CNPJ 11.222.333/0001-81", "por Pix", f"Recibo {row['receipt_no']}.",
                      "R$ 1,28 você somou para cobrir as taxas", "A taxa da Bíblia de Bolso incluída neste valor é de R$ 1,28.",
                      "A tarifa do meio de pagamento é descontada da igreja.", f"/campanhas/{cid}-telhado-novo-do-templo",
                      f"/contribuicao/{token}/recibo", fg.TAX_NOTE):
            self.assertIn(piece, text)
        # a igreja não recebe valor individual nem o e-mail de quem deu
        for to, subject, text in self.mails:
            if to != "marta@example.invalid":
                self.assertNotIn("marta@example.invalid", text)
                self.assertNotIn("51,28", text)

    def test_receipt_that_failed_is_tried_again(self):
        cid = self.opened()
        with patch("fund_sign._send_mail", return_value=False):
            token = self.paid(cid)
        self.assertEqual(self.row(token)["mailed"], 0)
        with self.app.test_request_context():
            self.assertEqual(fg.tick(get_db())["recibos"], 1)
        self.assertEqual(self.row(token)["mailed"], 1)
        self.assertEqual(len(self.receipts()), 1)


class ExpireTest(GiveBase):
    def test_pausing_expires_open_sessions_and_late_payment_counts(self):
        cid = self.opened()
        token, done = self.give(cid), self.paid(cid)
        waiting = self.give(cid)
        self.cx("checkout.session.completed", self.session(waiting, paid=False, status="complete"))    # Pix esperando o banco
        with patch("billing._stripe", side_effect=self.stripe):
            r = self.ana.post(f"/campanhas/{cid}/estado", data={"csrf_token": "tok", "acao": "pausar", "reason": "Conferindo"})
        self.assertEqual(r.status_code, 303)
        expired = [c for c in self.api_calls if c["path"].endswith("/expire")]
        self.assertEqual([c["path"] for c in expired], [f"checkout/sessions/{self.row(token)['session_id']}/expire"])
        self.assertEqual(expired[0]["account"], ACCT)
        self.assertEqual((self.row(token)["status"], self.row(done)["status"], self.row(waiting)["status"]), ("expired", "paid", "awaiting"))
        # o Pix que já estava esperando chega depois da pausa e conta
        self.assertEqual(self.cx("checkout.session.async_payment_succeeded", self.session(waiting)), 204)
        self.assertEqual(self.totals(cid), {"cents": 10000, "count": 2})

    def test_suspending_the_church_and_stop_everything_expire(self):
        cid = self.opened()
        token = self.give(cid)
        with patch("billing._stripe", side_effect=self.stripe):
            self.decide("suspender", reason="Documentos em análise")
        self.assertEqual(self.row(token)["status"], "expired")
        self.decide("reativar")
        token = self.give(cid)
        with patch("billing._stripe", side_effect=self.stripe):
            r = self.owner.post("/ademir/arrecadacao/politicas", data={"csrf_token": "tok", "acao": "parar",
                                                                       "reason": "Fraude em análise no site", "confirm": "SUSPENDER"})
        self.assertEqual(r.status_code, 303)
        self.assertEqual(self.row(token)["status"], "expired")

    def test_ended_or_suspended_by_other_routes_are_swept_and_late_payment_counts(self):
        cid = self.opened()
        token = self.give(cid)
        self.status(cid, "encerrada", status_at=int(time.time()))      # encerrar e suspender chegam em etapas seguintes
        with patch("billing._stripe", side_effect=self.stripe), self.app.test_request_context():
            self.assertEqual(fg.tick(get_db())["expiradas"], 1)
        self.assertEqual(self.row(token)["status"], "expired")
        # a pessoa pagou no último instante: o aviso chega depois do encerramento e conta
        self.assertEqual(self.cx("checkout.session.completed", self.session(token)), 204)
        self.assertEqual(self.row(token)["status"], "paid")
        self.assertEqual(self.totals(cid), {"cents": 5000, "count": 1})
        self.assertIn("Encerrada em", self.visitor.get(self.page_url(cid)).get_data(as_text=True))
        # aberta, nada é varrido
        cid2 = cid
        self.status(cid2, "aberta")
        self.give(cid2)
        with patch("billing._stripe", side_effect=self.stripe), self.app.test_request_context():
            self.assertEqual(fg.tick(get_db())["expiradas"], 0)

    def test_state_machine_hook_expires_on_any_way_out_of_open(self):
        cid = self.opened()
        token = self.give(cid)
        with patch("billing._stripe", side_effect=self.stripe):
            self.apply(cid, "pausar", 2)
        self.assertEqual(self.row(token)["status"], "expired")


class PageTest(GiveBase):
    def test_bar_count_and_button_follow_what_was_confirmed(self):
        cid = self.opened()
        for _ in range(3):
            self.paid(cid)
        pending = self.give(cid)          # não pago: não entra
        html = self.visitor.get(self.page_url(cid)).get_data(as_text=True)
        self.assertIn('<strong class="num">R$ 150</strong><span>de R$ 42.000</span>', html)
        self.assertIn("Menos de 5 contribuições", html)
        self.assertIn('aria-valuenow="150"', html)
        self.assertNotIn("R$ 50,00 · ", html)
        for _ in range(2):
            self.paid(cid)
        html = self.visitor.get(self.page_url(cid)).get_data(as_text=True)
        self.assertIn('<strong class="num">R$ 250</strong>', html)
        self.assertIn("5 contribuições", html)
        self.assertNotIn("Menos de 5", html)
        self.assertEqual(self.row(pending)["status"], "pending")
        # o botão Contribuir funciona: a folha leva ao passo 2
        self.assertIn(f'action="/campanhas/{cid}/contribuir" style="--gap:1rem" data-give-step2', html)
        self.assertIn('class="fp-dock"', html)
        self.assertNotIn(" onclick=", html)

    def test_test_payments_never_count_in_production(self):
        cid = self.opened()
        self.paid(cid)
        self.assertEqual(self.totals(cid)["cents"], 5000)
        self.app.config["STRIPE_SECRET_KEY"] = "sk_live_x"
        self.assertEqual(self.totals(cid)["cents"], 0)


class DestinationTest(GiveBase):
    def test_destination_charge_as_the_campaign_alternative(self):
        cid = self.opened()
        r = self.owner.post(f"/ademir/arrecadacao/fila/{cid}", data={"csrf_token": "tok", "acao": "cobranca", "charge_mode": "destino"})
        self.assertEqual(r.status_code, 303)
        self.assertEqual(self.camp(cid)["charge_mode"], "destino")
        self.assertIn("campanha_cobranca", self.audit())
        token = self.give(cid)
        call = self.scalls()[-1]
        self.assertIsNone(call["account"])                        # na conta do site
        self.assertEqual((call["fields"]["payment_intent_data[on_behalf_of]"], call["fields"]["payment_intent_data[transfer_data][destination]"],
                          call["fields"]["payment_intent_data[application_fee_amount]"]), (ACCT, ACCT, "125"))
        self.assertEqual(self.row(token)["charge_mode"], "destino")
        # o webhook Connect não confirma uma contribuição do modo com destino; o da plataforma confirma
        self.assertEqual(self.cx("checkout.session.completed", self.session(token)), 204)
        self.assertEqual(self.row(token)["status"], "pending")
        self.assertEqual(self.platform("checkout.session.completed", self.session(token)), 204)
        self.assertEqual(self.row(token)["status"], "paid")
        self.assertEqual(self.platform("checkout.session.completed", self.session(token)), 204)
        self.assertEqual(self.row(token)["receipt_seq"], 1)
        # e uma contribuição de cobrança direta não é confirmada pelo webhook da plataforma
        self.owner.post(f"/ademir/arrecadacao/fila/{cid}", data={"csrf_token": "tok", "acao": "cobranca", "charge_mode": ""})
        direct = self.give(cid)
        self.assertEqual(self.platform("checkout.session.completed", self.session(direct)), 204)
        self.assertEqual(self.row(direct)["status"], "pending")
        self.assertEqual(self.scalls()[-1]["account"], ACCT)
