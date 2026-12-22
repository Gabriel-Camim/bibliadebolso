"""Arrecadação, etapa 9: reembolso e contestação.

Stripe sempre simulada (billing._stripe trocado); os webhooks (Connect e plataforma) são assinados de verdade, com HMAC.
E-mail simulado. Ana é a responsável pela página (tesouraria), Beto é da equipe com arrecadação e tesouraria, Caio tem conta
e não é da equipe; o dono do site é o usuário 1; o visitante não tem conta. Os testes de reembolso e contestação do PR 75 estão
aqui adaptados para a conta conectada (cobrança direta, cabeçalho Stripe-Account) e para o modo com destino.
"""
import re
import time
from unittest.mock import patch

import billing
import fund_refunds as frf
from core import get_db
from test_fund_connect import ACCT
from test_fund_give import GiveBase

OTHER_ACCT = "acct_outraigreja"


class RefundBase(GiveBase):
    def setUp(self):
        super().setUp()
        self.n_refunds = 0
        self.refund_status = "succeeded"
        self.refund_lists = {}            # cobrança → reembolsos que a Stripe devolve na consulta
        self.intents = {}                 # PaymentIntent → contribuição (consulta de um aviso que chegou antes da confirmação)

    def stripe(self, path, fields=None, idem=None, account=None, **kw):
        if path == "refunds":
            self.api_calls.append({"path": path, "fields": fields, "idem": idem, "account": account})
            self.n_refunds += 1
            return {"id": f"re_site{self.n_refunds:04d}", "amount": int(fields["amount"]), "status": self.refund_status,
                    "created": int(time.time()), "metadata": {k[9:-1]: v for k, v in fields.items() if k.startswith("metadata[")}}
        if path.startswith("refunds?charge="):
            self.api_calls.append({"path": path, "fields": fields, "idem": idem, "account": account})
            return {"data": self.refund_lists.get(path.split("=")[1].split("&")[0], [])}
        if path.startswith("payment_intents/"):
            self.api_calls.append({"path": path, "fields": fields, "idem": idem, "account": account})
            return {"id": path.split("/")[1], "metadata": {"fund_donation": self.intents.get(path.split("/")[1], "")}, "latest_charge": "ch_ultima"}
        if path.startswith("charges/"):
            self.api_calls.append({"path": path, "fields": fields, "idem": idem, "account": account})
            return {"id": path.split("/")[1], "application_fee": "fee_taxa1"}
        if path.startswith("application_fees/"):
            self.api_calls.append({"path": path, "fields": fields, "idem": idem, "account": account})
            return {"id": "fr_taxa" + str(len(self.api_calls)), "amount": int(fields["amount"])}
        return super().stripe(path, fields, idem, account, **kw)

    # ── atalhos
    def intent(self, token):
        return self.row(token)["payment_intent"]

    def refund_obj(self, token, key, amount, status="succeeded", **extra):
        return {"id": key, "object": "refund", "amount": amount, "currency": "brl", "status": status, "charge": "ch_1",
                "payment_intent": self.intent(token), "metadata": {}, **extra}

    def refund_hook(self, token, key, amount, status="succeeded", kind="refund.updated", created=None, account=ACCT, **extra):
        return self.cx(kind, self.refund_obj(token, key, amount, status, **extra), account=account, created=created)

    def dispute_obj(self, token, status="needs_response", amount=None, moves=(), key="dp_1", **extra):
        return {"id": key, "object": "dispute", "amount": self.row(token)["total_cents"] if amount is None else amount, "currency": "brl",
                "status": status, "charge": "ch_1", "payment_intent": self.intent(token), "reason": "fraudulent",
                "evidence_details": {"due_by": 1_798_000_000}, "balance_transactions": [{"amount": m, "currency": "brl"} for m in moves], **extra}

    def dispute(self, token, kind="charge.dispute.created", created=None, **kw):
        return self.cx(kind, self.dispute_obj(token, **kw), created=created)

    def church_refund(self, cid, token, client=None, valor="", motivo="Contribuição repetida por engano", expect=303):
        receipt = self.row(token)["receipt_no"]                              # a tesouraria age pelo número do recibo
        r = (client or self.beto).post(f"/campanhas/{cid}/reembolsar/{receipt}", data={"csrf_token": "tok", "valor": valor, "motivo": motivo})
        self.assertEqual(r.status_code, expect)
        return r

    def refund_calls(self):
        return [c for c in self.api_calls if c["path"] == "refunds"]

    def treasury(self, cid, client=None):
        r = (client or self.beto).get(f"/campanhas/{cid}/contribuicoes")
        return r, r.get_data(as_text=True)

    def flashes(self, client):
        with client.session_transaction() as s:
            return [m for _, m in s.get("_flashes", [])]

    def ask_refund(self, token, motivo="Contribuí duas vezes por engano, no mesmo minuto.", client=None):
        return (client or self.visitor).post(f"/contribuicao/{token}/reembolso", data={"csrf_token": "tok", "motivo": motivo})

    def request_row(self, token):
        row = self.one("SELECT * FROM fund_refund_requests WHERE donation_id=? ORDER BY id DESC LIMIT 1", (token,))
        return dict(row) if row else None

    def notes(self, uid):
        return [r["kind"] for r in self.query("SELECT kind FROM notifications WHERE user_id=? ORDER BY id", (uid,))]

    def flush(self):
        with self.app.test_request_context():
            return frf.flush(get_db())

    def tick(self, now=None):
        with self.app.test_request_context():
            return frf.tick(get_db(), now=now)

    def adj(self, key):
        return dict(self.one("SELECT * FROM fund_adjustments WHERE id=?", (key,)))


class ChurchRefundTest(RefundBase):
    def test_partial_then_total_on_the_connected_account(self):
        cid = self.opened()
        token = self.paid(cid)                                                # R$ 50 por Pix, taxa de R$ 1,25
        self.church_refund(cid, token, valor="20,00")
        call = self.refund_calls()[-1]
        self.assertEqual(call["account"], ACCT)                                # cobrança direta: na conta da igreja
        self.assertEqual(call["fields"]["payment_intent"], self.intent(token))
        self.assertEqual((call["fields"]["amount"], call["fields"]["refund_application_fee"]), ("2000", "true"))
        self.assertNotIn("reverse_transfer", call["fields"])
        self.assertEqual(call["fields"]["metadata[fund_donation]"], token)
        self.assertEqual(call["idem"], f"fund-refund-{token}-0-2000")
        row = self.row(token)
        self.assertEqual((row["refunded_cents"], row["status"]), (2000, "paid"))
        self.assertEqual(self.totals(cid), {"cents": 3000, "count": 1})
        # o aviso da Stripe do mesmo reembolso não conta duas vezes
        self.assertEqual(self.refund_hook(token, "re_site0001", 2000), 204)
        self.assertEqual(self.row(token)["refunded_cents"], 2000)
        # sem valor, o reembolso é do que sobrou
        self.church_refund(cid, token)
        self.assertEqual(self.refund_calls()[-1]["fields"]["amount"], "3000")
        self.assertEqual(self.refund_calls()[-1]["idem"], f"fund-refund-{token}-1-3000")
        row = self.row(token)
        self.assertEqual((row["refunded_cents"], row["status"]), (5000, "refunded"))
        self.assertEqual(self.totals(cid), {"cents": 0, "count": 0})
        n = len(self.refund_calls())
        self.church_refund(cid, token)
        self.assertEqual(len(self.refund_calls()), n)                          # nada sobrou: nem chega à Stripe
        # a taxa do site volta na proporção (a Stripe devolve: refund_application_fee); a soma é a taxa inteira
        fees = [r["fee_back_cents"] for r in self.query("SELECT fee_back_cents FROM fund_adjustments WHERE donation_id=? ORDER BY created, id", (token,))]
        self.assertEqual((fees, self.adj("re_site0001")["fee_back_state"]), ([50, 75], "auto"))
        audit = [r["action"] for r in self.query("SELECT action FROM fund_audit WHERE campaign_id=? ORDER BY id", (cid,))]
        self.assertEqual(audit.count("reembolso"), 2)
        self.assertIn("arrecadacao_reembolso", [r["action"] for r in self.query("SELECT action FROM staff_log")])

    def test_never_more_than_what_is_left(self):
        cid = self.opened()
        token = self.paid(cid)
        for valor, motivo in (("60,00", "Contribuição repetida"), ("0", "Contribuição repetida"), ("abc", "Contribuição repetida"),
                              ("10,00", "curto")):
            with self.subTest(valor=valor):
                self.church_refund(cid, token, valor=valor, motivo=motivo)
        self.assertEqual(self.refund_calls(), [])
        self.refund_status = "pending"                                        # a Stripe ainda não confirmou: o valor fica reservado
        self.church_refund(cid, token, valor="40,00")
        self.assertEqual(self.row(token)["refunded_cents"], 0)
        self.church_refund(cid, token, valor="20,00")                         # passaria de R$ 50 com o pendente
        self.assertEqual(len(self.refund_calls()), 1)
        self.church_refund(cid, token, valor="10,00")
        self.assertEqual(len(self.refund_calls()), 2)
        self.church_refund(cid, token, valor="0,01")
        self.assertEqual(len(self.refund_calls()), 2)
        self.assertIn("O reembolso já foi pedido. O valor sai do total quando a Stripe confirmar.", self.flashes(self.beto))

    def test_only_the_treasury(self):
        cid = self.opened()
        token = self.paid(cid)
        for client in (self.visitor, self.caio, self.owner):
            with self.subTest(client=client):
                self.assertEqual(self.treasury(cid, client)[0].status_code, 404)
                self.assertEqual(client.post(f"/campanhas/{cid}/reembolsar/{self.row(token)['receipt_no']}", data={"csrf_token": "tok", "motivo": "Contribuição repetida"}).status_code, 404)
        self.run_sql("INSERT INTO staff_roles(group_id,name,perms,created) VALUES(?,?,?,0)", (self.gid, "Só arrecadação", "arrecadacao"))
        self.run_sql("""INSERT INTO staff_members(group_id,user_id,role_id,status,invited_by,created)
                        SELECT ?,4,id,'ativo',2,0 FROM staff_roles WHERE group_id=? AND name='Só arrecadação'""", (self.gid, self.gid))
        # arrecadação sem tesouraria não vê valores
        self.assertEqual(self.treasury(cid, self.caio)[0].status_code, 404)
        self.assertEqual(self.refund_calls(), [])
        other = self.new_draft()
        self.assertEqual(self.beto.post(f"/campanhas/{other}/reembolsar/{self.row(token)['receipt_no']}", data={"csrf_token": "tok", "motivo": "Contribuição repetida"}).status_code, 404)
        r, html = self.treasury(cid, self.ana)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.headers["X-Robots-Tag"], "noindex")
        self.assertIn("R$ 50,00", html)
        self.assertIn("Anônimo", html)
        self.assertNotIn("marta@example.invalid", html)
        self.assertNotIn("quemdeu@example.invalid", html)
        self.assertIsNone(re.search(r"<[^>]+\son[a-z]+=", html))

    def test_name_only_when_the_person_allowed(self):
        cid = self.opened()
        self.paid(cid, mostrar="igreja", nome="Marta Lima")
        self.paid(cid, mostrar="anonimo", nome="Pedro Souza")
        html = self.treasury(cid)[1]
        self.assertIn("Marta Lima", html)
        self.assertNotIn("Pedro Souza", html)

    def test_fee_policy_frozen_in_the_campaign(self):
        self.policy(fee_refund=False)
        cid = self.opened()
        self.policy(fee_refund=True)                                          # mudar depois não mexe na campanha enviada
        token = self.paid(cid)
        self.assertIn("A taxa da Bíblia de Bolso não volta", self.treasury(cid)[1])
        self.church_refund(cid, token, valor="10,00")
        self.assertEqual(self.refund_calls()[-1]["fields"]["refund_application_fee"], "false")
        self.assertEqual(self.adj("re_site0001")["fee_back_state"], "kept")

    def test_big_refund_tells_the_page_owner(self):
        cid = self.opened()
        token = self.paid(cid, client=self.caio, valor="outro", outro="600,00", meio="card")
        self.mails.clear()
        self.church_refund(cid, token, valor="550,00")
        self.assertIn(("ana@example.invalid", "Reembolso de R$ 550,00 na campanha " + self.row(token)["campaign_title"][:60]),
                      [(m[0], m[1]) for m in self.mails])
        self.mails.clear()
        self.church_refund(cid, token, client=self.ana, valor="10,00")       # a própria responsável: nada a avisar
        self.assertEqual([m for m in self.mails if m[0] == "ana@example.invalid" and m[1].startswith("Reembolso de")], [])

    def test_donor_gets_one_mail_when_the_refund_goes_out(self):
        cid = self.opened()
        token = self.paid(cid, client=self.caio)
        self.mails.clear()
        self.refund_status = "pending"
        self.church_refund(cid, token, valor="50,00")
        self.flush()
        self.assertEqual([m for m in self.mails if m[1].startswith("Reembolso da sua")], [])   # só quando a Stripe confirma
        self.assertEqual(self.refund_hook(token, "re_site0001", 5000, created=int(time.time()) + 5), 204)
        self.refund_hook(token, "re_site0001", 5000, created=int(time.time()) + 6)
        self.flush()
        mails = [m for m in self.mails if m[1].startswith("Reembolso da sua")]
        self.assertEqual(len(mails), 1)
        self.assertEqual(mails[0][0], "marta@example.invalid")
        self.assertIn("devolveu R$ 50,00", mails[0][2])
        self.assertIn("contribuição foi toda devolvida", mails[0][2])
        self.assertEqual(self.notes(4).count("campanha_reembolso"), 1)       # quem tem conta também vê no sino
        html = self.visitor.get(f"/contribuicao/{token}/recibo").get_data(as_text=True)
        self.assertIn("Devolvido", html)
        self.assertIn("a contribuição inteira", html)
        self.assertIn("Contribuição devolvida", self.visitor.get(f"/contribuicao/{token}").get_data(as_text=True))

    def test_open_dispute_blocks_the_refund(self):
        cid = self.opened()
        token = self.paid(cid, meio="card")
        self.assertEqual(self.dispute(token), 204)
        self.church_refund(cid, token, valor="10,00")
        self.assertEqual(self.refund_calls(), [])
        self.assertIn("Com a contestação aberta, a Stripe não aceita reembolso.", self.treasury(cid)[1])

    def test_stripe_down_refunds_nothing(self):
        cid = self.opened()
        token = self.paid(cid)
        with patch("billing._stripe", side_effect=billing.StripeUnavailable):
            self.church_refund(cid, token, valor="10,00")
        self.assertEqual((self.row(token)["refunded_cents"], self.one("SELECT count(*) AS n FROM fund_adjustments")["n"]), (0, 0))
        self.assertIn("A Stripe não aceitou o reembolso agora. Nada foi devolvido.", self.flashes(self.beto)[-1])

    def test_no_transaction_is_open_while_waiting_for_stripe(self):
        cid = self.opened()
        token = self.paid(cid)
        states = []

        def api(path, *args, **kwargs):
            states.append(get_db().in_transaction)
            return self.stripe(path, *args, **kwargs)
        with patch("billing._stripe", side_effect=api):
            self.church_refund(cid, token, valor="10,00")
        self.assertEqual(states, [False])


class DestinationTest(RefundBase):
    def test_destination_mode_reverses_the_transfer_and_reads_the_platform_webhook(self):
        cid = self.opened()
        self.run_sql("UPDATE fund_campaigns SET charge_mode='destino' WHERE id=?", (cid,))
        token = self.give(cid)
        self.assertEqual(self.platform("checkout.session.completed", self.session(token)), 204)
        self.assertEqual(self.row(token)["status"], "paid")
        self.church_refund(cid, token, valor="20,00")
        call = self.refund_calls()[-1]
        self.assertIsNone(call["account"])                                     # na conta do site
        self.assertEqual((call["fields"]["reverse_transfer"], call["fields"]["refund_application_fee"]), ("true", "true"))
        refund = self.refund_obj(token, "re_site0001", 2000)
        self.assertEqual(self.platform("refund.updated", refund), 204)
        self.assertEqual(self.row(token)["refunded_cents"], 2000)
        self.assertEqual(self.platform("charge.dispute.created", self.dispute_obj(token, amount=3000)), 204)
        self.assertEqual((self.row(token)["disputed_cents"], self.totals(cid)["cents"]), (3000, 0))
        # o webhook Connect não vale para contribuição com destino
        self.assertEqual(self.cx("charge.dispute.closed", self.dispute_obj(token, status="won", amount=3000)), 204)
        self.assertEqual(self.row(token)["disputed_cents"], 3000)

    def test_platform_webhook_ignores_direct_charges(self):
        cid = self.opened()
        token = self.paid(cid)
        self.assertEqual(self.platform("refund.updated", self.refund_obj(token, "re_x1", 5000)), 204)
        self.assertEqual(self.row(token)["refunded_cents"], 0)


class StripeEventsTest(RefundBase):
    def test_partial_then_total_refund_from_the_stripe_dashboard(self):
        cid = self.opened()
        token = self.paid(cid)
        self.refund_hook(token, "re_1", 3000)
        self.refund_hook(token, "re_1", 3000)                                  # repetido
        row = self.row(token)
        self.assertEqual((row["refunded_cents"], row["status"], self.totals(cid)["cents"]), (3000, "paid", 2000))
        self.refund_hook(token, "re_2", 2000)
        row = self.row(token)
        self.assertEqual((row["refunded_cents"], row["status"], self.totals(cid)), (5000, "refunded", {"cents": 0, "count": 0}))
        self.cx("checkout.session.completed", self.session(token))             # confirmação atrasada não desfaz o reembolso
        self.assertEqual(self.row(token)["status"], "refunded")

    def test_pending_refund_counts_only_when_it_succeeds(self):
        cid = self.opened()
        token, now = self.paid(cid), int(time.time())
        self.refund_hook(token, "re_1", 5000, "pending", "refund.created", now)
        self.assertEqual(self.row(token)["refunded_cents"], 0)
        self.refund_hook(token, "re_1", 5000, "succeeded", created=now + 10)
        self.refund_hook(token, "re_1", 5000, "pending", "refund.created", now)  # fora de ordem
        self.assertEqual(self.row(token)["status"], "refunded")
        self.refund_hook(token, "re_1", 5000, "failed", "refund.failed", now + 20)  # o banco devolveu: o dinheiro continua com a igreja
        self.refund_hook(token, "re_1", 5000, "succeeded", created=now + 10)
        self.assertEqual((self.row(token)["status"], self.totals(cid)["cents"]), ("paid", 5000))

    def test_refund_before_the_confirmation_is_asked_again(self):
        cid = self.opened()
        token = self.give(cid)
        self.intents["pi_cedo1"] = token
        obj = {"id": "re_1", "amount": 5000, "currency": "brl", "status": "succeeded", "charge": "ch_1", "payment_intent": "pi_cedo1"}
        self.assertEqual(self.cx("refund.updated", obj), 503)
        self.assertEqual(self.one("SELECT count(*) AS n FROM fund_events WHERE type='refund.updated'")["n"], 0)
        self.assertEqual(self.cx("checkout.session.completed", self.session(token, payment_intent="pi_cedo1")), 204)
        self.assertEqual(self.cx("refund.updated", obj), 204)
        self.assertEqual(self.row(token)["status"], "refunded")

    def test_charge_refunded_reads_the_list_and_returns_the_fee(self):
        cid = self.opened()
        token = self.paid(cid)
        self.refund_lists["ch_9"] = [{"id": "re_painel", "amount": 1000, "currency": "brl", "status": "succeeded", "metadata": {}}]
        charge = {"id": "ch_9", "object": "charge", "payment_intent": self.intent(token), "amount": 5000, "amount_refunded": 1000,
                  "currency": "brl", "application_fee": "fee_taxa9", "refunds": {"object": "list", "data": [], "has_more": True}}
        self.assertEqual(self.cx("charge.refunded", charge), 204)
        self.assertEqual([c["account"] for c in self.api_calls if c["path"].startswith("refunds?")], [ACCT])
        self.assertEqual(self.row(token)["refunded_cents"], 1000)
        # reembolso feito no painel da Stripe: o site devolve a taxa na proporção (R$ 1,25 × 10/50), pela conta do site
        fee = [c for c in self.api_calls if c["path"].startswith("application_fees/")]
        self.assertEqual([(c["path"], c["fields"]["amount"], c["account"], c["idem"]) for c in fee],
                         [("application_fees/fee_taxa9/refunds", "25", None, "fund-feeback-re_painel")])
        self.assertEqual(self.adj("re_painel")["fee_back_state"], "done")
        self.cx("charge.refunded", charge)                                       # outro aviso igual: nada de novo
        self.flush()
        self.assertEqual(len([c for c in self.api_calls if c["path"].startswith("application_fees/")]), 1)

    def test_charge_refunded_with_stripe_down_is_asked_again(self):
        cid = self.opened()
        token = self.paid(cid)
        charge = {"id": "ch_9", "object": "charge", "payment_intent": self.intent(token), "currency": "brl"}
        with patch("billing._stripe", side_effect=billing.StripeUnavailable):
            self.assertEqual(self.cx("charge.refunded", charge), 503)
        self.assertEqual(self.one("SELECT count(*) AS n FROM fund_events WHERE type='charge.refunded'")["n"], 0)

    def test_dashboard_refund_keeps_the_fee_when_the_policy_says(self):
        self.policy(fee_refund=False)
        cid = self.opened()
        token = self.paid(cid)
        self.refund_hook(token, "re_1", 5000)
        self.flush()
        self.assertEqual((self.adj("re_1")["fee_back_state"], [c for c in self.api_calls if c["path"].startswith("application_fees/")]),
                         ("kept", []))

    def test_dispute_lost_and_won_in_any_order(self):
        cid = self.opened()
        token, now = self.paid(cid, meio="card"), int(time.time())
        self.dispute(token, "charge.dispute.funds_withdrawn", now, moves=(-5000,))
        self.assertEqual((self.row(token)["disputed_cents"], self.totals(cid)["cents"]), (5000, 0))
        self.dispute(token, "charge.dispute.closed", now + 5, status="won")
        self.dispute(token, "charge.dispute.funds_withdrawn", now, moves=(-5000,))        # atrasado
        self.dispute(token, "charge.dispute.updated", now + 5, status="under_review")     # no mesmo segundo, não volta de "ganha"
        row = self.row(token)
        self.assertEqual((row["disputed_cents"], row["status"], self.totals(cid)["cents"]), (0, "paid", 5000))

    def test_dispute_returned_in_part_keeps_the_rest_out(self):
        cid = self.opened()
        token, now = self.paid(cid, meio="card"), int(time.time())
        self.dispute(token, "charge.dispute.funds_withdrawn", now, moves=(-5000,))
        self.dispute(token, "charge.dispute.funds_reinstated", now + 5, status="under_review", moves=(-5000, 2000))
        row = self.row(token)
        self.assertEqual((row["disputed_cents"], row["status"], self.totals(cid)["cents"]), (3000, "paid", 2000))
        self.dispute(token, "charge.dispute.funds_withdrawn", now, moves=(-5000,))        # atrasado
        self.assertEqual(self.row(token)["disputed_cents"], 3000)
        self.dispute(token, "charge.dispute.funds_reinstated", now + 9, status="won", moves=(-5000, 2000, 3000))
        self.assertEqual((self.row(token)["disputed_cents"], self.totals(cid)["cents"]), (0, 5000))

    def test_refund_plus_dispute_never_passes_the_gift(self):
        cid = self.opened()
        token = self.paid(cid, meio="card")
        self.refund_hook(token, "re_1", 2000)
        self.dispute(token)
        row = self.row(token)
        self.assertEqual((row["refunded_cents"], row["disputed_cents"], row["status"], self.totals(cid)["cents"]), (2000, 3000, "refunded", 0))
        self.refund_hook(token, "re_2", 5000)                                    # mesmo que a Stripe mande mais
        row = self.row(token)
        self.assertLessEqual(row["refunded_cents"] + row["disputed_cents"], row["total_cents"])
        self.assertEqual(self.totals(cid)["cents"], 0)

    def test_inquiry_moves_no_money(self):
        cid = self.opened()
        token = self.paid(cid, meio="card")
        self.dispute(token, status="warning_needs_response")
        self.assertEqual(self.row(token)["disputed_cents"], 0)
        self.assertNotIn("campanha_contestacao", self.notes(3))
        self.dispute(token, "charge.dispute.updated", int(time.time()) + 5, status="needs_response")   # virou contestação
        self.assertEqual(self.row(token)["disputed_cents"], 5000)
        self.assertEqual(self.notes(3).count("campanha_contestacao"), 1)

    def test_dispute_tells_the_treasury_without_value_or_email(self):
        cid = self.opened()
        token = self.paid(cid, meio="card")
        self.mails.clear()
        self.assertEqual(self.dispute(token), 204)
        self.dispute(token, "charge.dispute.updated", int(time.time()) + 5, status="under_review")
        for uid in (2, 3):
            self.assertEqual(self.notes(uid).count("campanha_contestacao"), 1)
        mails = [m for m in self.mails if m[1].startswith("Contestação de cartão")]
        self.assertEqual(sorted(m[0] for m in mails), ["ana@example.invalid", "beto@example.invalid"])
        for m in mails:
            self.assertNotIn("R$", m[2])
            self.assertNotIn("@example.invalid", m[2].replace(m[0], ""))
            self.assertIn("/contribuicoes", m[2])
        html = self.treasury(cid)[1]
        self.assertIn("Contestação de R$ 50,00", html)
        self.assertIn("https://dashboard.stripe.com/test/disputes/dp_1", html)
        sino = self.beto.get("/comunidade/avisos").get_data(as_text=True)
        self.assertIn("Uma contribuição com cartão foi contestada na campanha", sino)
        self.assertNotIn("R$", sino)
        panel = self.beto.get("/comunidade/avisos/painel").get_data(as_text=True)
        self.assertIn(f'href="/campanhas/{cid}/contribuicoes"', panel)
        self.assertIn("foi contestada na campanha <b>", panel)

    def test_lost_dispute_returns_the_site_fee_when_the_policy_says(self):
        cid = self.opened()
        token = self.paid(cid, meio="card")
        self.dispute(token)
        self.dispute(token, "charge.dispute.closed", int(time.time()) + 5, status="lost")
        self.assertEqual(self.row(token)["disputed_cents"], 5000)
        fee = [c for c in self.api_calls if c["path"].startswith("application_fees/")]
        self.assertEqual([(c["path"], c["fields"]["amount"]) for c in fee], [("application_fees/fee_taxa1/refunds", "125")])
        self.assertEqual([(c["path"], c["account"]) for c in self.api_calls if c["path"].startswith(("payment_intents/", "charges/"))],
                         [("charges/ch_1", ACCT)])            # a taxa é lida na cobrança da conta da igreja

    def test_lost_dispute_keeps_the_fee_when_the_policy_says(self):
        self.policy(fee_dispute_lost=False)
        cid = self.opened()
        token = self.paid(cid, meio="card")
        self.dispute(token, "charge.dispute.closed", status="lost")
        self.assertEqual((self.adj("dp_1")["fee_back_state"], [c for c in self.api_calls if c["path"].startswith("application_fees/")]),
                         ("kept", []))

    def test_fee_back_that_failed_is_tried_again_by_the_scheduler(self):
        cid = self.opened()
        token = self.paid(cid)
        with patch.object(frf, "settle_fees", return_value=0):
            self.refund_hook(token, "re_1", 5000)
        self.assertEqual(self.adj("re_1")["fee_back_state"], "due")
        out = self.tick()
        self.assertEqual((out["taxas"], self.adj("re_1")["fee_back_state"], self.adj("re_1")["fee_back_cents"]), (1, "done", 125))

    def test_event_from_another_account_is_refused(self):
        cid = self.opened()
        token = self.paid(cid)
        self.run_sql("""INSERT INTO fund_stripe_accounts(id,group_id,livemode,charges_enabled,created) VALUES(?,999,0,1,0)""", (OTHER_ACCT,))
        self.assertEqual(self.refund_hook(token, "re_1", 5000, account=OTHER_ACCT), 204)
        self.assertEqual(self.dispute_obj(token)["payment_intent"], self.intent(token))
        self.cx("charge.dispute.created", self.dispute_obj(token), account=OTHER_ACCT)
        row = self.row(token)
        self.assertEqual((row["refunded_cents"], row["disputed_cents"], row["status"]), (0, 0, "paid"))
        notes = [r["note"] for r in self.query("SELECT note FROM fund_events WHERE account=?", (OTHER_ACCT,))]
        self.assertEqual(notes, ["recusado: conta diferente da campanha"] * 2)
        self.assertEqual(self.one("SELECT count(*) AS n FROM fund_adjustments")["n"], 0)

    def test_repeated_event_is_applied_once(self):
        cid = self.opened()
        token = self.paid(cid)
        obj = self.refund_obj(token, "re_1", 1000)
        self.assertEqual(self.cx("refund.updated", obj, evt="evt_reembolso00001"), 204)
        self.run_sql("UPDATE fund_adjustments SET amount=0 WHERE id='re_1'")    # se reaplicasse, voltaria a 1000
        self.assertEqual(self.cx("refund.updated", obj, evt="evt_reembolso00001"), 204)
        self.assertEqual(self.adj("re_1")["amount"], 0)

    def test_unknown_payment_is_ignored(self):
        self.opened()
        obj = {"id": "re_1", "amount": 100, "currency": "brl", "status": "succeeded", "charge": "ch_x", "payment_intent": "pi_desconhecido"}
        self.assertEqual(self.cx("refund.updated", obj), 204)
        self.assertEqual(self.one("SELECT note FROM fund_events WHERE type='refund.updated'")["note"], "contribuição desconhecida")

    def test_adjustments_are_never_deleted(self):
        cid = self.opened()
        token = self.paid(cid)
        self.refund_hook(token, "re_1", 1000)
        with self.assertRaises(Exception):
            self.run_sql("DELETE FROM fund_adjustments")


class RequestTest(RefundBase):
    def test_donor_asks_on_the_receipt_and_the_church_accepts(self):
        cid = self.opened()
        token = self.paid(cid)
        html = self.visitor.get(f"/contribuicao/{token}/recibo").get_data(as_text=True)
        self.assertIn("Precisa de reembolso?", html)
        self.assertIn(f'action="/contribuicao/{token}/reembolso"', html)
        self.assertIsNone(re.search(r"<[^>]+\son[a-z]+=", html))
        self.mails.clear()
        self.assertEqual(self.ask_refund(token, motivo="curto").status_code, 303)
        self.assertIsNone(self.request_row(token))
        self.assertEqual(self.ask_refund(token).status_code, 303)
        req = self.request_row(token)
        self.assertEqual((req["status"], req["due_at"] - req["created"]), ("aberto", 7 * 86400))
        self.ask_refund(token, motivo="Mais um pedido igual, repetido.")
        self.assertEqual(self.one("SELECT count(*) AS n FROM fund_refund_requests")["n"], 1)
        for uid in (2, 3):
            self.assertEqual(self.notes(uid).count("campanha_reembolso_pedido"), 1)
        mails = [m for m in self.mails if m[1].startswith("Pedido de reembolso")]
        self.assertEqual(sorted(m[0] for m in mails), ["ana@example.invalid", "beto@example.invalid"])
        for m in mails:
            self.assertNotIn("R$", m[2])
            self.assertNotIn("marta@example.invalid", m[2])
        self.assertIn("Pedido enviado em", self.visitor.get(f"/contribuicao/{token}/recibo").get_data(as_text=True))
        html = self.treasury(cid)[1]
        self.assertIn("Pedido de reembolso de R$ 50,00:", html)
        self.assertIn("Contribuí duas vezes por engano, no mesmo minuto.", html)
        self.assertNotIn("marta@example.invalid", html)
        r = self.beto.post(f"/campanhas/{cid}/pedidos/{req['id']}", data={"csrf_token": "tok", "acao": "aceitar"})
        self.assertEqual(r.status_code, 303)
        call = self.refund_calls()[-1]
        self.assertEqual((call["fields"]["amount"], call["fields"]["metadata[fund_source]"]), ("5000", "pedido"))
        req = self.request_row(token)
        self.assertEqual((req["status"], req["decided_by"], req["decided_as"], req["adjustment_id"]), ("aceito", 3, "igreja", "re_site0001"))
        self.assertEqual(self.row(token)["status"], "refunded")
        self.assertEqual(len([m for m in self.mails if m[0] == "marta@example.invalid" and m[1].startswith("Reembolso da sua")]), 1)
        self.beto.post(f"/campanhas/{cid}/pedidos/{req['id']}", data={"csrf_token": "tok", "acao": "aceitar"})
        self.assertEqual(len(self.refund_calls()), 1)

    def test_church_refuses_with_a_reason_the_donor_reads(self):
        cid = self.opened()
        token = self.paid(cid)
        self.ask_refund(token)
        req = self.request_row(token)
        self.beto.post(f"/campanhas/{cid}/pedidos/{req['id']}", data={"csrf_token": "tok", "acao": "recusar", "motivo": "curto"})
        self.assertEqual(self.request_row(token)["status"], "aberto")
        self.mails.clear()
        self.beto.post(f"/campanhas/{cid}/pedidos/{req['id']}", data={"csrf_token": "tok", "acao": "recusar",
                                                                      "motivo": "A contribuição já foi usada na compra das telhas."})
        self.assertEqual(self.request_row(token)["status"], "recusado")
        mail = [m for m in self.mails if m[0] == "marta@example.invalid"]
        self.assertEqual(len(mail), 1)
        self.assertIn("A contribuição já foi usada na compra das telhas.", mail[0][2])
        html = self.visitor.get(f"/contribuicao/{token}/recibo").get_data(as_text=True)
        self.assertIn("foi recusado pela igreja: “A contribuição já foi usada na compra das telhas.”", html)
        self.assertEqual(self.refund_calls(), [])
        self.assertEqual(self.caio.post(f"/campanhas/{cid}/pedidos/{req['id']}", data={"csrf_token": "tok", "acao": "aceitar"}).status_code, 404)

    def test_unanswered_request_goes_to_the_site_owner(self):
        cid = self.opened()
        token = self.paid(cid)
        self.ask_refund(token)
        req = self.request_row(token)
        self.assertEqual(self.tick(now=req["due_at"] - 60)["pedidos_atrasados"], 0)
        self.assertEqual(self.tick(now=req["due_at"] + 1)["pedidos_atrasados"], 1)
        self.assertEqual(self.tick(now=req["due_at"] + 2)["pedidos_atrasados"], 0)       # uma vez só
        self.run_sql("UPDATE fund_refund_requests SET due_at=? WHERE id=?", (int(time.time()) - 10, req["id"]))
        self.assertNotEqual(self.beto.get("/ademir/arrecadacao/reembolsos").status_code, 200)
        page = self.owner.get("/ademir/arrecadacao/reembolsos").get_data(as_text=True)
        self.assertIn("Sem resposta da igreja desde", page)
        self.assertIn("Contribuí duas vezes por engano", page)
        self.assertIn('Reembolsos <span class="n">1', page)
        self.assertIn("o pedido já está com a Bíblia de Bolso", self.treasury(cid)[1])
        self.mails.clear()
        self.owner.post("/ademir/arrecadacao/reembolsos", data={"csrf_token": "tok", "pedido": req["id"], "acao": "lembrar"})
        self.assertEqual(sorted(m[0] for m in self.mails), ["ana@example.invalid", "beto@example.invalid"])
        self.owner.post("/ademir/arrecadacao/reembolsos", data={"csrf_token": "tok", "pedido": req["id"], "acao": "reembolsar",
                                                                "motivo": "Igreja não respondeu e a contribuição foi duplicada."})
        call = self.refund_calls()[-1]
        self.assertEqual((call["account"], call["fields"]["metadata[fund_source]"]), (ACCT, "dono"))
        adj = self.adj("re_site0001")
        self.assertEqual((adj["forced"], adj["source"], adj["actor_id"]), (1, "dono", 1))
        self.assertEqual((self.request_row(token)["status"], self.request_row(token)["decided_as"]), ("aceito", "dono"))
        self.assertIn("reembolso_forcado", [r["action"] for r in self.query("SELECT action FROM fund_audit")])

    def test_site_owner_can_close_a_late_request(self):
        cid = self.opened()
        token = self.paid(cid)
        self.ask_refund(token)
        req = self.request_row(token)
        self.run_sql("UPDATE fund_refund_requests SET due_at=? WHERE id=?", (int(time.time()) - 10, req["id"]))
        self.mails.clear()
        self.owner.post("/ademir/arrecadacao/reembolsos", data={"csrf_token": "tok", "pedido": req["id"], "acao": "encerrar",
                                                                "motivo": "A igreja mostrou que a contribuição já foi usada."})
        self.assertEqual((self.request_row(token)["status"], self.request_row(token)["decided_as"]), ("recusado", "dono"))
        self.assertIn("A Bíblia de Bolso analisou", [m for m in self.mails if m[0] == "marta@example.invalid"][0][2])
        self.assertEqual(self.refund_calls(), [])

    def test_window_and_who_can_ask(self):
        cid = self.opened()
        token = self.paid(cid)
        self.assertEqual(self.visitor.post("/contribuicao/codigo-que-nao-existe-de-verdade/reembolso",
                                           data={"csrf_token": "tok", "motivo": "Contribuí duas vezes por engano."}).status_code, 404)
        self.run_sql("UPDATE fund_donations SET paid_at=paid_at-? WHERE id=?", ((frf.REQUEST_DAYS + 1) * 86400, token))
        html = self.visitor.get(f"/contribuicao/{token}/recibo").get_data(as_text=True)
        self.assertNotIn(f'action="/contribuicao/{token}/reembolso"', html)
        self.assertIn("O prazo para pedir reembolso por aqui", html)
        self.ask_refund(token)
        self.assertIsNone(self.request_row(token))

    def test_receipt_mail_has_the_refund_link(self):
        cid = self.opened()
        token = self.paid(cid)
        mail = self.receipts()[-1]
        self.assertIn(f"/contribuicao/{token}/recibo#reembolso", mail[2])

    def test_treasury_link_on_the_church_page(self):
        cid = self.opened()
        html = self.beto.get(f"/comunidade/g/{self.slug}/arrecadacao").get_data(as_text=True)
        self.assertIn(f'href="/campanhas/{cid}/contribuicoes"', html)


class TotalsTest(RefundBase):
    def test_page_and_bar_discount_refunds_and_lost_disputes(self):
        cid = self.opened()
        a = self.paid(cid)
        b = self.paid(cid, meio="card")
        self.paid(cid)
        self.refund_hook(a, "re_1", 2000)
        self.dispute(b)
        self.assertEqual(self.totals(cid), {"cents": 3000 + 0 + 5000, "count": 2})
        html = self.visitor.get(self.page_url(cid)).get_data(as_text=True)
        self.assertIn("R$ 80", html)
        self.dispute(b, "charge.dispute.closed", int(time.time()) + 5, status="won")
        self.assertEqual(self.totals(cid)["cents"], 13000)
        ledger = self.treasury(cid)[1]
        self.assertIn("Pagamentos confirmados (3)", ledger)
        self.assertIn("Reembolsado (1)", ledger)


class CodeStaysWithTheDonorTest(RefundBase):
    """O código da contribuição abre o recibo sem conta (com o e-mail e o primeiro nome de quem contribuiu). Ele nunca vai para a
    tesouraria, para o /ademir nem para os avisos da equipe: lá a contribuição é o número do recibo, dentro da campanha."""

    def team_mails(self):
        return [m for m in self.mails if m[0] != "marta@example.invalid"]

    def test_treasury_admin_and_team_notices_never_show_the_code(self):
        cid = self.opened()
        asked = self.paid(cid)
        disputed = self.paid(cid, meio="card")
        refunded = self.paid(cid, client=self.caio, valor="outro", outro="600,00", meio="card")
        tokens = (asked, disputed, refunded)
        self.mails.clear()
        self.ask_refund(asked)
        self.run_sql("UPDATE fund_refund_requests SET due_at=? WHERE donation_id=?", (int(time.time()) - 10, asked))
        self.dispute(disputed)
        self.church_refund(cid, refunded, valor="550,00")                     # reembolso grande: avisa a responsável
        self.tick()
        r, html = self.treasury(cid)
        admin = self.owner.get("/ademir/arrecadacao/reembolsos").get_data(as_text=True)
        self.assertIn("Pedido de reembolso de R$ 50,00:", html)
        self.assertIn("Contestação de R$ 50,00", html)
        self.assertIn(self.row(refunded)["receipt_no"], html)
        self.assertIn("Sem resposta da igreja desde", admin)
        self.assertIn(self.row(asked)["receipt_no"], admin)
        team = self.team_mails()
        self.assertTrue(any(m[1].startswith("Pedido de reembolso") for m in team))
        self.assertTrue(any(m[1].startswith("Contestação de cartão") for m in team))
        self.assertTrue(any(m[1].startswith("Reembolso de R$ 550,00") for m in team))
        notices = " ".join(r["text"] for r in self.query("SELECT text FROM notify_outbox"))
        audit = " ".join(r["detail_json"] for r in self.query("SELECT detail_json FROM fund_audit"))
        bell = " ".join(str(r["ref"]) for r in self.query("SELECT ref FROM notifications WHERE user_id IN (1,2,3)"))
        for token in tokens:
            for where, text in (("tesouraria", html), ("ademir", admin), ("aviso", notices), ("registro", audit), ("sino", bell),
                                *((f"e-mail {m[0]}", m[2]) for m in team)):
                with self.subTest(token=token[:4], where=where):
                    self.assertNotIn(token[:8], text)

    def test_refund_by_receipt_number_inside_the_campaign(self):
        cid = self.opened()
        token = self.paid(cid)
        theirs = self.paid(cid)
        other = self.new_draft()                                              # outra campanha da mesma igreja
        self.run_sql("UPDATE fund_donations SET campaign_id=? WHERE id=?", (other, theirs))
        receipt = self.row(token)["receipt_no"]
        # o código não serve mais de identificador para a tesouraria
        self.assertEqual(self.beto.post(f"/campanhas/{cid}/reembolsar/{token}", data={"csrf_token": "tok", "valor": "10,00",
                                                                                        "motivo": "Contribuição repetida"}).status_code, 404)
        # recibo de outra campanha (mesma igreja), pela tela desta: 404 e nada na Stripe
        self.assertEqual(self.beto.post(f"/campanhas/{cid}/reembolsar/{self.row(theirs)['receipt_no']}",
                                        data={"csrf_token": "tok", "valor": "10,00", "motivo": "Contribuição repetida"}).status_code, 404)
        self.assertEqual(self.beto.post(f"/campanhas/{cid}/reembolsar/BB-TESTE-0-2026-999999",
                                        data={"csrf_token": "tok", "valor": "10,00", "motivo": "Contribuição repetida"}).status_code, 404)
        self.assertEqual(self.refund_calls(), [])
        r = self.church_refund(cid, token, valor="10,00")
        self.assertTrue(r.headers["Location"].endswith(f"/campanhas/{cid}/contribuicoes#d-{receipt}"))
        self.assertEqual(self.refund_calls()[-1]["fields"]["amount"], "1000")
        self.assertEqual(self.row(token)["refunded_cents"], 1000)
        self.assertEqual(self.row(theirs)["refunded_cents"], 0)
        html = self.treasury(cid)[1]
        self.assertIn(f'action="/campanhas/{cid}/reembolsar/{receipt}"', html)
        self.assertIn(f'id="d-{receipt}"', html)


class MailRetryTest(RefundBase):
    """O sino é gravado com o aviso; o e-mail que não saiu fica na fila e sai depois, uma vez só."""

    def failing(self, who=None):
        """_send_mail que falha (para todos ou só para `who`) e guarda o que saiu."""
        def send(to, subject, text):
            if who is None or to == who:
                return False
            self.mails.append((to, subject, text))
            return True
        return patch("fund_sign._send_mail", side_effect=send)

    def of(self, start):
        return sorted(m[0] for m in self.mails if m[1].startswith(start))

    def test_dispute_mail_that_failed_goes_out_with_the_scheduler_once(self):
        cid = self.opened()
        token = self.paid(cid, meio="card")
        self.mails.clear()
        with self.failing():
            self.assertEqual(self.dispute(token), 204)
            self.tick()
        for uid in (2, 3):
            self.assertEqual(self.notes(uid).count("campanha_contestacao"), 1)
        self.assertEqual(self.adj("dp_1")["told"], 1)
        self.assertEqual(self.of("Contestação de cartão"), [])
        self.assertEqual(self.tick()["fila"], 2)                              # o agendador manda o que falhou
        self.assertEqual(self.of("Contestação de cartão"), ["ana@example.invalid", "beto@example.invalid"])
        self.tick()
        self.dispute(token, "charge.dispute.updated", int(time.time()) + 5, status="under_review")
        self.flush()
        self.assertEqual(self.of("Contestação de cartão"), ["ana@example.invalid", "beto@example.invalid"])
        for uid in (2, 3):
            self.assertEqual(self.notes(uid).count("campanha_contestacao"), 1)

    def test_only_the_person_whose_mail_failed_gets_it_again(self):
        cid = self.opened()
        token = self.paid(cid, meio="card")
        self.mails.clear()
        with self.failing("beto@example.invalid"):
            self.dispute(token)
        self.assertEqual(self.of("Contestação de cartão"), ["ana@example.invalid"])
        self.tick()
        self.tick()
        self.assertEqual(self.of("Contestação de cartão"), ["ana@example.invalid", "beto@example.invalid"])

    def test_request_refusal_and_big_refund_mails_are_tried_again(self):
        cid = self.opened()
        token = self.paid(cid, client=self.caio, valor="outro", outro="600,00", meio="card")
        self.mails.clear()
        with self.failing():
            self.assertEqual(self.ask_refund(token, client=self.caio).status_code, 303)
            req = self.request_row(token)
            self.beto.post(f"/campanhas/{cid}/pedidos/{req['id']}", data={"csrf_token": "tok", "acao": "recusar",
                                                                          "motivo": "A contribuição já foi usada na compra das telhas."})
            self.church_refund(cid, token, valor="550,00")
        self.assertEqual(self.request_row(token)["status"], "recusado")
        self.assertEqual(self.mails, [])
        self.tick()
        self.tick()
        self.assertEqual(self.of("Pedido de reembolso"), ["ana@example.invalid", "beto@example.invalid"])
        self.assertEqual(self.of("Resposta ao seu pedido"), ["marta@example.invalid"])
        self.assertEqual(self.of("Reembolso de R$ 550,00"), ["ana@example.invalid"])

    def test_mail_that_never_goes_out_stops_after_the_window(self):
        cid = self.opened()
        token = self.paid(cid, meio="card")
        with self.failing():
            self.dispute(token)
        self.run_sql("UPDATE fund_mail_out SET created=created-?", ((frf.MAIL_DAYS + 1) * 86400,))
        self.mails.clear()
        self.assertEqual(self.tick()["fila"], 0)
        self.assertEqual(self.mails, [])

    def test_two_senders_at_once_send_once(self):
        cid = self.opened()
        token = self.paid(cid, meio="card")
        with self.failing():
            self.dispute(token)
        self.mails.clear()
        inner = []

        def send(to, subject, text):
            if not inner:                                       # enquanto o primeiro manda, outro agendador roda
                inner.append(1)
                self.tick()
            self.mails.append((to, subject, text))
            return True
        with patch("fund_sign._send_mail", side_effect=send):
            self.tick()
        self.assertEqual(self.of("Contestação de cartão"), ["ana@example.invalid", "beto@example.invalid"])
