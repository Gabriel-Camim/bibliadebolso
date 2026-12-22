"""Arrecadação das igrejas: o caminho do dinheiro, de ponta a ponta, com a Stripe simulada e o webhook assinado de verdade."""
import csv
import hashlib
import hmac
import io
import json
import os
import re
import time
from datetime import datetime
from unittest.mock import patch

import fundraising
import staff
from core import get_db
from test_staff_permissions import StaffBase

CNPJ = "11.222.333/0001-81"
STORY = "O telhado do salão tem trinta anos e chove dentro da sala das crianças. O dinheiro paga a madeira, as telhas e a mão de obra."
PEOPLE = ("dono", "ana", "beto", "clara", "davi", "eva")
SESSION = {"id": "cs_1", "url": "https://checkout.stripe.test/c/1"}


class FundBase(StaffBase):
    """Ana é responsável pela igreja. O módulo começa como nasce: fechado e sem taxa."""

    def setUp(self):
        self.enterContext(patch.dict(os.environ))
        for key in ("STAGING", "HOMOLOGACAO", "RESEND_API_KEY"):
            os.environ.pop(key, None)
        super().setUp()
        self.app.config.update(STRIPE_SECRET_KEY="sk_test_x", STRIPE_WEBHOOK_SECRET="seg-local", PUBLIC_BASE_URL="https://exemplo.invalid")
        fundraising._hits.clear()
        self.sent = 0

    # ── atalhos
    def configure(self, **changes):
        form = {"acao": "salvar", "fee_percent": "5", "fee_fixed": "0", "cost_percent": "3,99", "cost_fixed": "0,39", "min": "5", "max": "5000", "enabled": "1"}
        return self.post("dono", "/ademir/arrecadacao", **{**form, **changes})

    def settings(self):
        with self.app.app_context():
            return fundraising.settings(get_db())

    def ask(self, who="ana", **changes):
        form = {"legal_name": "Igreja Batista Esperança", "cnpj": CNPJ, "contact_name": "Ana Silva", "contact_email": "ana@example.invalid", "declaro": "1"}
        return self.post(who, self.url + "/arrecadacao/recebimento", **{**form, **changes})

    def decide(self, action, **extra):
        return self.post("dono", "/ademir/arrecadacao", acao=action, group=str(self.gid), **extra)

    def approved(self):
        """Taxa definida e igreja pronta para receber, com conta na Stripe do ambiente de teste."""
        self.configure()
        self.ask()
        self.decide("conta_aprovar")
        self.sql("UPDATE fund_accounts SET stripe_account='acct_igreja', livemode=0, details_ok=1, can_charge=1 WHERE group_id=?", (self.gid,))

    def draft(self, **changes):
        self.assertEqual(self.post("ana", self.url + "/arrecadacao/nova", **{"title": "Um telhado novo", "story": STORY, "goal": "1000", **changes}).status_code, 303)
        return self.one("SELECT max(id) AS id FROM fund_campaigns")["id"]

    def edit(self, cid, action, who="ana", **changes):
        form = {"title": "Um telhado novo", "story": STORY, "goal": "1000", **changes} if action in ("salvar", "publicar") else changes
        return self.post(who, f"/comunidade/campanha/{cid}/editar", acao=action, **form)

    def publish(self, cid, **changes):
        cfg = self.settings()
        return self.edit(cid, "publicar", **{"taxa_ok": "1", "taxa_vista": f"{cfg['fee_bps']}-{cfg['fee_fixed']}", **changes})

    def open_campaign(self, **changes):
        self.approved()
        cid = self.draft(**changes)
        self.assertEqual(self.publish(cid, **changes).status_code, 303)
        self.assertEqual(self.status(cid), "aberta")
        return cid

    def status(self, cid):
        return self.one("SELECT status FROM fund_campaigns WHERE id=?", (cid,))["status"]

    def give_money(self, cid, client=None, session="cs_1", **form):
        """Começa uma contribuição. Devolve (id, campos enviados à Stripe)."""
        with patch("billing._stripe", return_value=dict(SESSION, id=session)) as api:
            response = (client or self.guest).post(f"/comunidade/campanha/{cid}/contribuir", data={"csrf_token": "tok", "valor": "10000", **form})
        self.assertEqual((response.status_code, response.location), (303, SESSION["url"]))
        fields = api.call_args.args[1]
        return fields["metadata[fund_donation]"], fields

    def refuse_money(self, cid, client=None, **form):
        with patch("billing._stripe") as api:
            response = (client or self.guest).post(f"/comunidade/campanha/{cid}/contribuir", data={"csrf_token": "tok", "valor": "10000", **form})
        api.assert_not_called()
        self.assertEqual(self.one("SELECT count(*) AS n FROM fund_donations")["n"], 0)
        return response.status_code

    def webhook(self, kind, obj, secret="seg-local", livemode=False, created=None):
        self.sent += 1
        stamp = str(int(time.time()))
        body = json.dumps({"id": f"evt_{self.sent}", "type": kind, "created": created or int(stamp), "livemode": livemode, "data": {"object": obj}}).encode()
        sig = hmac.new(secret.encode(), stamp.encode() + b"." + body, hashlib.sha256).hexdigest()
        return self.guest.post("/webhooks/stripe", data=body, content_type="application/json", headers={"Stripe-Signature": f"t={stamp},v1={sig}"}).status_code

    def paid_session(self, donation, session="cs_1", amount=10000, **extra):
        return {"id": session, "payment_status": "paid", "amount_total": amount, "currency": "brl", "payment_intent": "pi_" + session,
                "metadata": {"fund_donation": donation}, "customer_details": {"email": "quemdeu@example.invalid"}, **extra}

    def paid(self, cid, session="cs_1", amount=10000, **form):
        donation, _ = self.give_money(cid, session=session, valor=str(amount), **form)
        self.assertEqual(self.webhook("checkout.session.completed", self.paid_session(donation, session, amount)), 204)
        self.assertEqual(self.row(donation)["status"], "paid")
        return donation

    def refund(self, key, amount, status="succeeded", kind="refund.updated", created=None, intent="pi_cs_1"):
        return self.webhook(kind, {"id": key, "amount": amount, "currency": "brl", "status": status, "charge": "ch_1", "payment_intent": intent}, created=created)

    def dispute(self, kind, created=None, amount=10000, moves=()):
        return self.webhook("charge.dispute.funds_" + kind, {"id": "dp_1", "amount": amount, "currency": "brl", "status": "x", "charge": "ch_1",
                                                             "payment_intent": "pi_cs_1", "balance_transactions": [{"amount": m, "currency": "brl"} for m in moves]}, created=created)

    def row(self, donation):
        return dict(self.one("SELECT * FROM fund_donations WHERE id=?", (donation,)))

    def view(self, cid):
        with self.app.test_request_context():
            db = get_db()
            return fundraising._campaign(db, cid, db.execute("SELECT * FROM users WHERE id=2").fetchone())


class RulesTest(FundBase):
    def test_cnpj_numeric_and_alphanumeric(self):
        for text, clean in ((CNPJ, "11222333000181"), ("11222333000181", "11222333000181"), ("12.ABC.345/01DE-35", "12ABC34501DE35"), ("12abc34501de35", "12ABC34501DE35")):
            self.assertEqual(fundraising.clean_cnpj(text), clean)
        for text in ("", None, "11.222.333/0001-82", "12.ABC.345/01DE-36", "00000000000000", "1122233300018", "12ABC34501DEA5"):
            self.assertIsNone(fundraising.clean_cnpj(text), text)
        self.assertEqual(fundraising.show_cnpj("12ABC34501DE35"), "12.ABC.345/01DE-35")

    def test_percent_and_fee_rounding(self):
        for text, bps in (("5", 500), ("4,99", 499), ("4.9 %", 490), ("0", 0), ("30", 3000), ("30,01", None), ("100", None), ("-1", None), ("5,999", None), ("abc", None), ("", None)):
            self.assertEqual(fundraising._bps(text), bps, text)
        self.assertEqual([fundraising.fee_of(*args) for args in ((10000, 500, 0), (1010, 499, 0), (1000, 499, 50), (30, 0, 50), (10000, None, None))], [500, 50, 100, 30, 0])
        self.assertEqual([fundraising.fee_text(*args) for args in ((None,), (500,), (499, 50), (0, 50), (0,))], ["a definir", "5%", "4,99% + R$ 0,50", "R$ 0,50", "0%"])

    def test_deadline_is_the_end_of_the_day_in_brasilia(self):
        cid = self.draft(ends="2027-01-31")
        ends = self.one("SELECT ends_at FROM fund_campaigns WHERE id=?", (cid,))["ends_at"]
        self.assertEqual(datetime.fromtimestamp(ends, fundraising.BRT).strftime("%Y-%m-%d %H:%M:%S"), "2027-01-31 23:59:59")
        for bad in ("2099-01-01", "31/01/2027", "2027-02-30"):
            self.assertEqual(self.post("ana", self.url + "/arrecadacao/nova", title="Outra campanha", goal="1000", ends=bad).status_code, 400)

    def test_goal_reads_brazilian_numbers(self):
        for text, cents in (("25.000", 2500000), ("R$ 1.500,50", 150050), ("300", 30000)):
            self.assertEqual(self.one("SELECT goal_cents FROM fund_campaigns WHERE id=?", (self.draft(goal=text),))["goal_cents"], cents)
        for bad in ("", "0", "99", "-500", "nan", "inf", "99999999999"):
            self.assertEqual(self.post("ana", self.url + "/arrecadacao/nova", title="Outra campanha", goal=bad).status_code, 400, bad)


class OpeningTest(FundBase):
    def test_module_is_born_closed_and_without_a_fee(self):
        cfg = self.settings()
        self.assertEqual((cfg["enabled"], cfg["fee_bps"], cfg["fee_defined"]), (False, None, False))
        self.configure(fee_percent="")                                       # abrir sem taxa não vale
        self.assertFalse(self.settings()["enabled"])
        self.assertEqual(self.guest.get("/comunidade/campanhas").status_code, 200)
        self.assertEqual(self.c["ana"].get(self.url + "/arrecadacao").status_code, 200)
        self.configure()
        self.assertEqual((self.settings()["enabled"], self.settings()["fee_bps"]), (True, 500))

    def test_settings_refuse_values_that_would_take_the_whole_gift(self):
        self.configure()
        for bad in ({"fee_percent": "31"}, {"fee_fixed": "abc"}, {"fee_fixed": "10,01"}, {"fee_fixed": "6", "min": "5"}, {"fee_percent": "30", "fee_fixed": "10", "min": "11"},
                    {"min": "0,50"}, {"min": "100", "max": "50"}, {"max": "60000"}, {"cost_percent": ""}):
            with self.subTest(bad):
                before = self.settings()
                self.assertEqual(self.configure(**bad).status_code, 303)
                self.assertEqual(self.settings(), before)

    def test_only_the_site_owner_opens_the_panel(self):
        for who in ("ana", "davi", "eva"):
            self.assertIn(self.c[who].get("/ademir/arrecadacao").status_code, (302, 303, 403, 404))
            self.assertNotEqual(self.post(who, "/ademir/arrecadacao", acao="salvar", fee_percent="0", enabled="1").status_code, 200)
        self.assertFalse(self.settings()["enabled"])
        self.assertEqual(self.c["dono"].get("/ademir/arrecadacao").status_code, 200)

    def test_request_is_checked_then_refused_and_sent_again_then_approved(self):
        for bad in ({"cnpj": "11.222.333/0001-82"}, {"declaro": ""}, {"contact_email": "sem-arroba"}, {"legal_name": "Ig"}):
            self.assertEqual(self.ask(**bad).status_code, 400)
        self.assertIsNone(self.one("SELECT 1 FROM fund_accounts"))
        self.assertEqual(self.ask().status_code, 303)
        self.assertEqual(tuple(self.one("SELECT status, cnpj FROM fund_accounts")), ("pendente", "11222333000181"))
        self.decide("conta_recusar")                                         # sem motivo não recusa
        self.assertEqual(self.one("SELECT status FROM fund_accounts")["status"], "pendente")
        self.decide("conta_recusar", reason="O CNPJ é de outra igreja.")
        self.assertEqual(tuple(self.one("SELECT status, reason FROM fund_accounts")), ("recusada", "O CNPJ é de outra igreja."))
        self.ask(cnpj="12.ABC.345/01DE-35")
        self.decide("conta_aprovar")
        self.assertEqual(tuple(self.one("SELECT status, cnpj, reason FROM fund_accounts")), ("aprovada", "12ABC34501DE35", ""))
        self.assertEqual(self.ask().status_code, 409)                        # aprovada: o CNPJ não troca mais pela igreja
        self.assertEqual([r["kind"] for r in self.many("SELECT kind FROM notifications WHERE user_id=2 AND kind LIKE 'arrecada%' ORDER BY id")], ["arrecadacao_nao", "arrecadacao_ok"])

    def many(self, statement, args=()):
        with self.app.app_context():
            return get_db().execute(statement, args).fetchall()

    def test_approval_does_not_apply_to_data_changed_after_the_owner_looked(self):
        self.ask()
        seen = self.one("SELECT created FROM fund_accounts")["created"]
        self.sql("UPDATE fund_accounts SET created=created+60")              # a igreja reenviou o pedido
        self.decide("conta_aprovar", visto=str(seen))
        self.assertEqual(self.one("SELECT status FROM fund_accounts")["status"], "pendente")
        self.decide("conta_aprovar", visto=str(seen + 60))
        self.assertEqual(self.one("SELECT status FROM fund_accounts")["status"], "aprovada")

    def test_only_the_responsible_handles_receiving_data(self):
        self.give(3, ["arrecadacao"], "Tesouraria")
        for who, code in (("beto", 403), ("davi", 403), ("eva", 403)):
            self.assertEqual(self.c[who].get(self.url + "/arrecadacao/recebimento").status_code, code)
            self.assertEqual(self.ask(who).status_code, code)
            self.assertEqual(self.post(who, self.url + "/arrecadacao/recebimento/stripe").status_code, code)
        self.assertIsNone(self.one("SELECT 1 FROM fund_accounts"))

    def test_stripe_onboarding_creates_one_account_and_reads_its_state(self):
        path = self.url + "/arrecadacao/recebimento"
        self.assertEqual(self.post("ana", path + "/stripe").status_code, 409)               # antes da aprovação, não
        self.ask()
        self.decide("conta_aprovar")
        calls = []

        def api(where, fields=None, idem=None):
            calls.append((where, fields, idem))
            return {"id": "acct_nova"} if where == "accounts" else {"url": "https://connect.stripe.test/x"}
        with patch("billing._stripe", side_effect=api):
            self.assertEqual(self.post("ana", path + "/stripe").location, "https://connect.stripe.test/x")
            self.post("ana", path + "/stripe")
        self.assertEqual([c[0] for c in calls], ["accounts", "accounts/acct_nova/capabilities/pix_payments", "account_links", "account_links"])
        self.assertEqual((calls[0][1]["type"], calls[0][1]["country"], calls[0][2]), ("express", "BR", f"fund-account-0-{self.gid}"))
        self.assertEqual(tuple(self.one("SELECT stripe_account, livemode, can_charge FROM fund_accounts")), ("acct_nova", 0, 0))
        half = {"charges_enabled": True, "details_submitted": True, "capabilities": {"transfers": "pending", "card_payments": "active"}}
        for remote, can in ((half, 0), ({**half, "capabilities": {"transfers": "active", "card_payments": "active"}}, 1), ({"charges_enabled": False}, 0)):
            with patch("billing._stripe", return_value=remote):
                self.assertEqual(self.c["ana"].get(path).status_code, 200)
            self.assertEqual(self.one("SELECT can_charge FROM fund_accounts")["can_charge"], can)

    def test_test_account_never_receives_in_production(self):
        cid = self.open_campaign()
        self.app.config["STRIPE_SECRET_KEY"] = "sk_live_x"
        self.refuse_money(cid)
        with patch("billing._stripe", side_effect=lambda where, *a, **k: {"id": "acct_real"} if where == "accounts" else {"url": "https://x.test"}):
            self.post("ana", self.url + "/arrecadacao/recebimento/stripe")
        self.assertEqual(tuple(self.one("SELECT stripe_account, livemode, can_charge FROM fund_accounts")), ("acct_real", 1, 0))


class CampaignTest(FundBase):
    def test_publishing_waits_for_everything(self):
        cid = self.draft()
        self.assertEqual(self.publish(cid).status_code, 400)                 # sem taxa e sem liberação
        self.configure()
        self.assertEqual(self.publish(cid).status_code, 400)                 # sem liberação
        self.ask()
        self.decide("conta_aprovar")
        self.assertEqual(self.publish(cid).status_code, 400)                 # sem conta na Stripe
        self.sql("UPDATE fund_accounts SET stripe_account='acct_igreja', can_charge=1")
        self.assertEqual(self.publish(cid, taxa_ok="").status_code, 400)     # sem o aceite da taxa
        self.assertEqual(self.publish(cid, taxa_vista="300-0").status_code, 400)     # aceite de uma taxa que já mudou
        self.assertEqual(self.publish(cid, story="curta").status_code, 400)
        self.assertEqual(self.publish(cid, ends="2020-01-01").status_code, 400)
        self.assertEqual(self.status(cid), "rascunho")
        self.assertEqual(self.publish(cid).status_code, 303)
        self.assertEqual(tuple(self.one("SELECT status, fee_bps, fee_fixed FROM fund_campaigns WHERE id=?", (cid,))), ("aberta", 500, 0))
        self.assertEqual(self.one("SELECT group_id, as_page FROM posts WHERE campaign_id=?", (cid,))["as_page"], 1)

    def test_fee_is_frozen_on_the_campaign(self):
        cid = self.open_campaign()
        self.configure(fee_percent="10", fee_fixed="1")
        self.assertEqual(self.give_money(cid)[1]["payment_intent_data[application_fee_amount]"], "500")
        self.edit(cid, "pausar")
        self.edit(cid, "retomar")
        self.assertEqual(self.one("SELECT fee_bps FROM fund_campaigns WHERE id=?", (cid,))["fee_bps"], 500)
        new = self.draft()
        self.publish(new)
        self.assertEqual(self.give_money(new, session="cs_2")[1]["payment_intent_data[application_fee_amount]"], "1100")

    def test_gift_that_would_be_all_fee_is_refused(self):
        cid = self.open_campaign()
        self.sql("UPDATE fund_campaigns SET fee_fixed=900 WHERE id=?", (cid,))       # publicada quando o mínimo era maior
        self.refuse_money(cid, valor="500")
        self.assertEqual(self.give_money(cid, valor="2000")[1]["payment_intent_data[application_fee_amount]"], "1000")

    def test_drafts_and_blocked_campaigns_are_invisible(self):
        self.approved()
        cid = self.draft()
        path = f"/comunidade/campanha/{cid}"

        def seen():
            codes = {who: (self.guest if who is None else self.c[who]).get(path).status_code for who in (None, "eva", "davi", "ana")}
            return [codes[who] for who in (None, "eva", "davi", "ana")]
        self.assertEqual(seen(), [404, 404, 404, 200])
        self.assertEqual(self.refuse_money(cid), 404)
        self.publish(cid)
        self.assertEqual(seen(), [200, 200, 200, 200])
        self.post("dono", "/ademir/arrecadacao", acao="campanha_bloquear", campaign=str(cid), reason="Foto de outra igreja.")
        self.assertEqual(seen(), [404, 404, 404, 200])
        self.assertEqual(self.refuse_money(cid), 404)
        self.refuse_money(cid, client=self.c["ana"])
        self.post("dono", "/ademir/arrecadacao", acao="campanha_liberar", campaign=str(cid))
        self.assertEqual(seen(), [200, 200, 200, 200])
        for change, undo in (("UPDATE groups SET hidden=1", "UPDATE groups SET hidden=0"),
                             ("UPDATE church_profiles SET status='suspensa'", "UPDATE church_profiles SET status='nao_verificada'")):
            self.sql(change)
            self.assertEqual(seen(), [404, 404, 404, 200])
            self.assertEqual(self.refuse_money(cid), 404)
            self.sql(undo)

    def test_money_stops_when_paused_ended_suspended_or_closed(self):
        cid = self.open_campaign()
        for change, undo in (("UPDATE fund_campaigns SET status='pausada'", "UPDATE fund_campaigns SET status='aberta'"),
                             ("UPDATE fund_campaigns SET ends_at=1", "UPDATE fund_campaigns SET ends_at=NULL"),
                             ("UPDATE fund_accounts SET status='suspensa'", "UPDATE fund_accounts SET status='aprovada'"),
                             ("UPDATE fund_accounts SET can_charge=0", "UPDATE fund_accounts SET can_charge=1"),
                             ("UPDATE fund_settings SET value='0' WHERE key='enabled'", "UPDATE fund_settings SET value='1' WHERE key='enabled'")):
            with self.subTest(change):
                self.sql(change)
                self.assertEqual(self.refuse_money(cid), 303)
                self.assertEqual(self.guest.get(f"/comunidade/campanha/{cid}").status_code, 200)
                self.sql(undo)
        self.give_money(cid)

    def test_after_the_first_gift_the_purpose_does_not_change(self):
        cid = self.open_campaign()
        self.paid(cid)
        self.edit(cid, "salvar", title="Carro para o pastor", category="outro", goal="2000")
        self.assertEqual(tuple(self.one("SELECT title, goal_cents FROM fund_campaigns WHERE id=?", (cid,))), ("Um telhado novo", 200000))
        self.assertEqual(self.edit(cid, "salvar", story="").status_code, 400)               # nem dá para apagar a história
        self.assertEqual(self.edit(cid, "apagar").status_code, 409)
        self.edit(cid, "encerrar")
        self.assertEqual(self.status(cid), "encerrada")
        self.assertEqual(self.edit(cid, "salvar").status_code, 409)
        self.edit(cid, "retomar")
        self.assertEqual(self.status(cid), "encerrada")
        self.post("ana", f"/comunidade/campanha/{cid}/novidade", body="O telhado ficou pronto.")
        self.assertIsNotNone(self.one("SELECT 1 FROM fund_updates WHERE campaign_id=?", (cid,)))

    def test_open_campaign_limit(self):
        self.approved()
        ids = [self.draft() for _ in range(fundraising.MAX_OPEN + 1)]
        self.assertEqual([self.publish(cid).status_code for cid in ids], [303] * fundraising.MAX_OPEN + [400])

    def test_another_church_cannot_touch_it(self):
        """Clara responde por outra igreja: nada desta igreja abre para ela, nem trocando o número no endereço."""
        cid = self.open_campaign()
        other = self.sql("INSERT INTO groups(kind,slug,name,about,owner_id,created) VALUES('pagina','outra','Outra igreja','',4,0)")
        self.sql("INSERT INTO group_members(group_id,user_id,role,created) VALUES(?,4,'dono',0)", (other,))
        self.sql("INSERT INTO church_profiles(group_id,name_key,city,city_key,uf,created_by,created) VALUES(?,'outra','Joinville','joinville','SC',4,0)", (other,))
        mine = self.sql("INSERT INTO fund_campaigns(group_id,title,goal_cents,status,created,updated) VALUES(?,'Da Clara',10000,'aberta',0,0)", (other,))
        news = self.sql("INSERT INTO fund_updates(campaign_id,body,created) VALUES(?,'Novidade da Ana',0)", (cid,))
        for path in ("editar", "contribuicoes", "contribuicoes?formato=csv"):
            self.assertEqual(self.c["clara"].get(f"/comunidade/campanha/{cid}/{path}").status_code, 404)
        self.assertEqual(self.edit(cid, "encerrar", who="clara").status_code, 404)
        self.assertEqual(self.post("clara", f"/comunidade/campanha/{cid}/novidade", body="Texto de outra igreja").status_code, 404)
        self.post("clara", f"/comunidade/campanha/{mine}/novidade", apagar=str(news))
        self.assertIsNotNone(self.one("SELECT 1 FROM fund_updates WHERE id=?", (news,)))
        self.assertEqual(self.c["clara"].get(self.url + "/arrecadacao").status_code, 403)
        self.assertEqual(self.c["clara"].get("/comunidade/g/outra/arrecadacao").status_code, 200)

    def test_old_mod_and_holders(self):
        self.give(3, ["arrecadacao"], "Tesouraria")
        self.assertNotIn("arrecadacao", staff.LEGACY_MOD)
        with self.app.app_context():
            self.assertEqual(staff.holders(get_db(), self.gid, "arrecadacao"), {2, 3})


class PaymentTest(FundBase):
    def test_checkout_fields_are_built_by_the_server(self):
        cid = self.open_campaign()
        donation, sent = self.give_money(cid, client=self.c["eva"], valor="outro", outro="123,45", fee_cents="0", application_fee_amount="0",
                                         destination="acct_golpe", campaign_id="999", livemode="1")
        # 5% de 123,45 = 6,1725, arredondado para 6,17
        self.assertEqual({k: v for k, v in sent.items() if k.startswith("payment_intent_data") or "unit_amount" in k or "currency" in k or k == "mode"}, {
            "mode": "payment", "line_items[0][price_data][currency]": "brl", "line_items[0][price_data][unit_amount]": "12345",
            "payment_intent_data[application_fee_amount]": "617", "payment_intent_data[on_behalf_of]": "acct_igreja",
            "payment_intent_data[transfer_data][destination]": "acct_igreja", "payment_intent_data[metadata][fund_donation]": donation,
            "payment_intent_data[description]": "Contribuição: Um telhado novo"})
        self.assertEqual(sent["success_url"], f"https://exemplo.invalid/comunidade/contribuicao/{donation}")
        self.assertEqual(sent["customer_email"], "eva@example.invalid")
        row = self.row(donation)
        self.assertEqual((row["amount_cents"], row["fee_cents"], row["user_id"], row["status"], row["session_id"], row["livemode"], row["simulated"]),
                         (12345, 617, 6, "pending", "cs_1", 0, 0))

    def test_zero_fee_sends_no_fee(self):
        self.approved()
        self.configure(fee_percent="0")
        cid = self.draft()
        self.publish(cid)
        self.assertNotIn("payment_intent_data[application_fee_amount]", self.give_money(cid)[1])

    def test_bad_amounts_and_minors_never_reach_stripe(self):
        cid = self.open_campaign()
        for form in ({"valor": "499"}, {"valor": "500001"}, {"valor": "-10000"}, {"valor": "1e5"}, {"valor": "10000.5"}, {"valor": ""}, {"valor": "outro", "outro": "abc"},
                     {"valor": "outro", "outro": "4,99"}, {"valor": "outro", "outro": "nan"}, {"valor": "outro", "outro": "inf"}):
            self.assertEqual(self.refuse_money(cid, **form), 303, form)
        self.sql("UPDATE social_prefs SET birthdate=? WHERE user_id=6", (f"{datetime.now().year - 15}-01-01",))
        self.assertEqual(self.refuse_money(cid, client=self.c["eva"]), 303)

    def test_stripe_down_charges_nothing(self):
        from billing import StripeUnavailable
        cid = self.open_campaign()
        with patch("billing._stripe", side_effect=StripeUnavailable):
            self.assertEqual(self.guest.post(f"/comunidade/campanha/{cid}/contribuir", data={"csrf_token": "tok", "valor": "10000"}).status_code, 303)
        self.assertEqual(self.view(cid)["raised"], 0)

    def test_no_transaction_is_open_while_waiting_for_stripe(self):
        cid = self.open_campaign()
        states = []

        def api(*args, **kwargs):
            states.append(get_db().in_transaction)
            return dict(SESSION, payment_status="unpaid", capabilities={}, status="succeeded", amount=10000)
        with patch("billing._stripe", side_effect=api):
            self.guest.post(f"/comunidade/campanha/{cid}/contribuir", data={"csrf_token": "tok", "valor": "10000"})
            donation = self.one("SELECT id FROM fund_donations")["id"]
            self.guest.get(f"/comunidade/contribuicao/{donation}")
            self.c["ana"].get(self.url + "/arrecadacao/recebimento")
            self.sql("UPDATE fund_donations SET status='paid', payment_intent='pi_1'")
            self.post("dono", "/ademir/arrecadacao", acao="reembolsar", donation=donation)
        self.assertEqual(states, [False] * 4)

    def test_confirmation_is_idempotent_from_both_sides(self):
        cid = self.open_campaign(goal="100")
        donation, _ = self.give_money(cid)
        sess = self.paid_session(donation)
        with patch("shop._send_mail", return_value=True) as mail:
            with patch("billing._stripe", return_value=sess):
                self.assertEqual(self.guest.get(f"/comunidade/contribuicao/{donation}").status_code, 200)
            for kind in ("checkout.session.completed", "checkout.session.completed", "checkout.session.async_payment_succeeded", "checkout.session.expired"):
                self.assertEqual(self.webhook(kind, sess), 204)
        mail.assert_called_once()
        row, c = self.row(donation), self.view(cid)
        self.assertEqual((row["status"], row["payment_intent"], row["email"], row["mailed"]), ("paid", "pi_cs_1", "quemdeu@example.invalid", 1))
        self.assertEqual((c["raised"], c["supporters"], c["reached"], c["goal_told"]), (10000, 1, True, 1))
        self.assertEqual(self.one("SELECT count(*) AS n FROM notifications WHERE kind='campanha_meta'")["n"], 1)

    def test_receipt_that_failed_is_tried_again(self):
        cid = self.open_campaign()
        with patch("shop._send_mail", return_value=False):
            donation = self.paid(cid)
        self.assertEqual(self.row(donation)["mailed"], 0)
        with patch("shop._send_mail", return_value=True) as mail:
            self.webhook("customer.created", {"id": "cus_1"})
        self.assertEqual(mail.call_args.args[0], "quemdeu@example.invalid")

    def test_session_that_does_not_match_is_refused(self):
        cid = self.open_campaign()
        donation, _ = self.give_money(cid)
        for change in ({"amount_total": 100}, {"amount_total": 1000000}, {"amount_total": None}, {"currency": "usd"}, {"id": "cs_outra"}, {"payment_status": "unpaid"},
                       {"metadata": {"fund_donation": "inventada"}}):
            self.assertEqual(self.webhook("checkout.session.completed", {**self.paid_session(donation), **change}), 204)
            self.assertEqual(self.row(donation)["status"], "pending", change)

    def test_forged_or_foreign_environment_events_are_refused(self):
        cid = self.open_campaign()
        donation, _ = self.give_money(cid)
        self.assertEqual(self.webhook("checkout.session.completed", self.paid_session(donation), secret="errado"), 400)
        self.assertEqual(self.webhook("checkout.session.completed", self.paid_session(donation), livemode=True), 400)
        self.app.config["STRIPE_SECRET_KEY"] = "sk_live_x"                   # um registro de teste não vira pagamento de produção
        self.assertEqual(self.webhook("checkout.session.completed", self.paid_session(donation), livemode=True), 204)
        self.assertEqual(self.row(donation)["status"], "pending")

    def test_production_totals_ignore_test_gifts(self):
        cid = self.open_campaign()
        self.paid(cid)
        self.assertEqual(self.view(cid)["raised"], 10000)
        self.app.config["STRIPE_SECRET_KEY"] = "sk_live_x"
        self.assertEqual(self.view(cid)["raised"], 0)

    def test_expired_session_cancels_but_late_payment_still_counts(self):
        cid = self.open_campaign()
        donation, _ = self.give_money(cid)
        self.webhook("checkout.session.expired", {"id": "cs_1", "metadata": {"fund_donation": donation}})
        self.assertEqual(self.row(donation)["status"], "cancelled")
        self.webhook("checkout.session.async_payment_succeeded", self.paid_session(donation))
        self.assertEqual(self.row(donation)["status"], "paid")

    def test_payment_that_lands_after_closing_is_still_recorded(self):
        cid = self.open_campaign()
        donation, _ = self.give_money(cid)
        self.edit(cid, "encerrar")
        self.webhook("checkout.session.completed", self.paid_session(donation))
        self.assertEqual(self.view(cid)["raised"], 10000)


class AdjustmentTest(FundBase):
    def setUp(self):
        super().setUp()
        self.cid = self.open_campaign()

    def test_partial_then_total_refund(self):
        donation = self.paid(self.cid)
        self.refund("re_1", 3000)
        self.refund("re_1", 3000)                                            # repetido
        row = self.row(donation)
        self.assertEqual((row["refunded_cents"], row["status"], self.view(self.cid)["raised"]), (3000, "paid", 7000))
        self.refund("re_2", 7000)
        row, c = self.row(donation), self.view(self.cid)
        self.assertEqual((row["refunded_cents"], row["status"], c["raised"], c["supporters"]), (10000, "refunded", 0, 0))
        self.webhook("checkout.session.completed", self.paid_session(donation))             # confirmação atrasada não desfaz o reembolso
        self.assertEqual(self.row(donation)["status"], "refunded")

    def test_pending_refund_counts_only_when_it_succeeds(self):
        donation, now = self.paid(self.cid), int(time.time())
        self.refund("re_1", 10000, "pending", "refund.created", now)
        self.assertEqual(self.row(donation)["refunded_cents"], 0)
        self.refund("re_1", 10000, "succeeded", created=now + 10)
        self.refund("re_1", 10000, "pending", "refund.created", now)         # fora de ordem
        self.assertEqual(self.row(donation)["status"], "refunded")
        self.refund("re_1", 10000, "failed", "refund.failed", now + 20)      # o banco devolveu: o dinheiro continua com a igreja
        self.refund("re_1", 10000, "succeeded", created=now + 10)
        self.assertEqual((self.row(donation)["status"], self.view(self.cid)["raised"]), ("paid", 10000))

    def test_refund_before_the_confirmation_is_asked_again(self):
        donation, _ = self.give_money(self.cid)
        with patch("billing._stripe", return_value={"metadata": {"fund_donation": donation}}):
            self.assertEqual(self.refund("re_1", 10000), 503)
        self.webhook("checkout.session.completed", self.paid_session(donation))
        self.assertEqual(self.refund("re_1", 10000), 204)
        self.assertEqual(self.row(donation)["status"], "refunded")

    def test_dispute_lost_and_won_in_any_order(self):
        donation, now = self.paid(self.cid), int(time.time())
        self.dispute("withdrawn", now)
        self.assertEqual((self.row(donation)["disputed_cents"], self.view(self.cid)["raised"]), (10000, 0))
        self.dispute("reinstated", now + 5)
        self.dispute("withdrawn", now)                                       # atrasado
        self.dispute("withdrawn", now + 5)                                   # no mesmo segundo
        self.assertEqual((self.row(donation)["disputed_cents"], self.row(donation)["status"], self.view(self.cid)["raised"]), (0, "paid", 10000))

    def test_dispute_returned_in_part_keeps_the_rest_out(self):
        donation, now = self.paid(self.cid), int(time.time())
        self.dispute("withdrawn", now, moves=(-10000,))
        self.assertEqual((self.row(donation)["disputed_cents"], self.view(self.cid)["raised"]), (10000, 0))
        self.dispute("reinstated", now + 5, moves=(-10000, 4000))
        self.assertEqual((self.row(donation)["disputed_cents"], self.row(donation)["status"], self.view(self.cid)["raised"]), (6000, "paid", 4000))
        self.dispute("withdrawn", now, moves=(-10000,))                      # atrasado
        self.assertEqual(self.row(donation)["disputed_cents"], 6000)
        self.dispute("reinstated", now + 9, moves=(-10000, 4000, 6000))
        self.assertEqual((self.row(donation)["disputed_cents"], self.view(self.cid)["raised"]), (0, 10000))

    def test_refund_plus_dispute_never_passes_the_gift(self):
        donation = self.paid(self.cid)
        self.refund("re_1", 4000)
        self.dispute("withdrawn")
        row = self.row(donation)
        self.assertEqual((row["refunded_cents"], row["disputed_cents"], row["status"], self.view(self.cid)["raised"]), (4000, 6000, "refunded", 0))

    def ask_refund(self, donation, **result):
        answer = {"id": "re_1", "amount": 10000, "status": "succeeded", "created": int(time.time()), **result}
        with patch("billing._stripe", return_value=answer) as api:
            self.assertEqual(self.post("dono", "/ademir/arrecadacao", acao="reembolsar", donation=donation).status_code, 303)
        return api

    def test_owner_refund_takes_back_transfer_and_fee(self):
        donation = self.paid(self.cid)
        self.assertNotEqual(self.post("ana", "/ademir/arrecadacao", acao="reembolsar", donation=donation).status_code, 200)
        self.assertEqual(self.row(donation)["status"], "paid")
        api = self.ask_refund(donation)
        self.assertEqual(api.call_args.args, ("refunds", {"payment_intent": "pi_cs_1", "reverse_transfer": "true", "refund_application_fee": "true",
                                                          "metadata[fund_donation]": donation}))
        self.refund("re_1", 10000)                                           # o aviso da Stripe do mesmo reembolso
        self.assertEqual((self.row(donation)["refunded_cents"], self.row(donation)["status"]), (10000, "refunded"))
        self.ask_refund(donation).assert_not_called()

    def test_owner_refund_that_failed_can_be_asked_again_with_a_new_key(self):
        donation = self.paid(self.cid)
        first = self.ask_refund(donation, status="pending").call_args.kwargs["idem"]
        self.ask_refund(donation).assert_not_called()                        # já está em andamento
        self.refund("re_1", 10000, "failed", "refund.failed", int(time.time()) + 5)
        second = self.ask_refund(donation, id="re_2")
        self.assertNotEqual(second.call_args.kwargs["idem"], first)
        self.assertEqual(self.row(donation)["status"], "refunded")

    def test_church_and_site_totals_after_a_partial_refund(self):
        self.paid(self.cid)
        self.refund("re_1", 5000)
        rows = list(csv.reader(io.StringIO(self.page("ana", f"/comunidade/campanha/{self.cid}/contribuicoes?formato=csv").lstrip("\ufeff")), delimiter=";"))
        self.assertEqual(rows[1][2:], ["100,00", "50,00", "0,00", "2,50", "47,50"])
        self.assertEqual(self.c["dono"].get("/ademir/arrecadacao").status_code, 200)


class PrivacyTest(FundBase):
    def test_name_follows_the_choice_and_email_never_leaves(self):
        cid = self.open_campaign()
        gifts = {mode: self.paid(cid, session="cs_" + mode, nome=f"Nome {mode}", mostrar=mode) for mode in fundraising.NAME_MODES}
        self.paid(cid, session="cs_x", nome="Nome inventado", mostrar="qualquer")
        self.assertEqual(self.row(gifts["anonimo"])["name"], "")             # quem não quis mostrar nem fica gravado
        public = self.page(None, f"/comunidade/campanha/{cid}")
        church = self.page("ana", f"/comunidade/campanha/{cid}/contribuicoes")
        sheet = self.page("ana", f"/comunidade/campanha/{cid}/contribuicoes?formato=csv")
        self.assertIn("Nome publico", public)
        self.assertNotIn("Nome igreja", public)
        for page in (church, sheet):
            self.assertIn("Nome publico", page)
            self.assertIn("Nome igreja", page)
        for page in (public, church, sheet, self.page("ana", self.url + "/arrecadacao")):
            for secret in ("Nome anonimo", "Nome inventado", "quemdeu@example.invalid", *gifts.values()):
                self.assertNotIn(secret, page)

    def test_spreadsheet_never_runs_a_name(self):
        cid = self.open_campaign()
        for i, name in enumerate(("=1+1", "+55", "-2", "@SOMA(A1)")):
            self.paid(cid, session=f"cs_{i}", nome=name, mostrar="igreja")
        rows = list(csv.reader(io.StringIO(self.page("ana", f"/comunidade/campanha/{cid}/contribuicoes?formato=csv").lstrip("\ufeff")), delimiter=";"))
        self.assertEqual({r[1] for r in rows[1:]}, {"'=1+1", "'+55", "'-2", "'@SOMA(A1)"})

    def test_unknown_code_shows_nothing(self):
        self.assertEqual(self.guest.get("/comunidade/contribuicao/codigo-inventado").status_code, 404)

    def test_deleting_the_donor_keeps_the_money_and_drops_the_person(self):
        cid = self.open_campaign()
        donation, _ = self.give_money(cid, client=self.c["eva"], nome="Eva Silva", mostrar="publico")
        self.webhook("checkout.session.completed", self.paid_session(donation))
        self.assertIn("Eva Silva", self.page(None, f"/comunidade/campanha/{cid}"))
        self.assertEqual(self.post("eva", "/conta/excluir", confirmation="EXCLUIR").status_code, 302)
        self.assertIsNone(self.one("SELECT 1 FROM users WHERE id=6"))
        row = self.row(donation)
        self.assertEqual((row["user_id"], row["name"], row["name_mode"], row["email"], row["status"]), (None, "", "anonimo", "", "paid"))
        self.assertNotIn("Eva Silva", self.page(None, f"/comunidade/campanha/{cid}"))
        self.assertEqual(self.view(cid)["raised"], 10000)

    def test_responsible_closes_campaigns_before_leaving_and_the_record_stays(self):
        cid = self.open_campaign()
        donation = self.paid(cid)
        self.post("ana", "/conta/excluir", confirmation="EXCLUIR")
        self.assertIsNotNone(self.one("SELECT 1 FROM users WHERE id=2"))
        self.post("ana", self.url + "/encerrar", confirmar=self.slug)        # encerrar a igreja encerra as campanhas dela
        self.assertEqual(self.status(cid), "encerrada")
        self.post("ana", "/conta/excluir", confirmation="EXCLUIR")
        self.assertIsNone(self.one("SELECT 1 FROM users WHERE id=2"))
        self.assertIsNone(self.one("SELECT 1 FROM fund_campaigns"))
        self.assertEqual((self.row(donation)["status"], self.row(donation)["campaign_title"]), ("paid", "Um telhado novo"))
        self.assertEqual(self.refund("re_1", 10000), 204)                    # o reembolso ainda encontra o registro
        self.assertEqual(self.row(donation)["status"], "refunded")
        self.assertEqual(self.guest.get(f"/comunidade/contribuicao/{donation}").status_code, 200)


class SimulationTest(FundBase):
    def test_fake_payment_exists_only_in_the_demo(self):
        cid = self.open_campaign()
        donation, _ = self.give_money(cid)
        path = f"/comunidade/contribuicao/{donation}/simular"
        self.assertEqual(self.guest.post(path, data={"csrf_token": "tok", "acao": "pagar"}).status_code, 404)
        self.app.config["HOMOLOGACAO"] = True                                # homologação com Stripe de teste também não simula
        self.assertEqual(self.guest.post(path, data={"csrf_token": "tok", "acao": "pagar"}).status_code, 404)
        os.environ["STAGING"] = "1"                                          # nem na demonstração vale para um pagamento de verdade
        self.assertEqual(self.guest.post(path, data={"csrf_token": "tok", "acao": "pagar"}).status_code, 404)
        self.assertEqual(self.row(donation)["status"], "pending")

    def test_demo_pays_cancels_and_refunds_without_stripe(self):
        cid = self.open_campaign()
        os.environ["STAGING"] = "1"
        with patch("billing._stripe") as api, patch("shop._send_mail") as mail:
            tokens = []
            for action in ("pagar", "cancelar"):
                response = self.guest.post(f"/comunidade/campanha/{cid}/contribuir", data={"csrf_token": "tok", "valor": "10000"})
                tokens.append(response.location.rsplit("/", 1)[1])
                self.assertEqual(self.guest.get(response.location).status_code, 200)
                self.guest.post(response.location + "/simular", data={"csrf_token": "tok", "acao": action})
            self.assertEqual([self.row(t)["status"] for t in tokens], ["paid", "cancelled"])
            self.assertEqual(self.view(cid)["raised"], 10000)
            self.post("dono", "/ademir/arrecadacao", acao="reembolsar", donation=tokens[0])
        api.assert_not_called()
        mail.assert_not_called()
        self.assertEqual((self.row(tokens[0])["status"], self.view(cid)["raised"]), ("refunded", 0))


class SpeedTest(FundBase):
    def queries(self, action):
        found = []
        with self.app.test_request_context():
            db = get_db()
            db.set_trace_callback(lambda sql: found.append(sql) if re.search(r"\bfund_", sql) else None)
            action(db)
            db.set_trace_callback(None)
        return len(found)

    def test_feed_reads_all_campaign_cards_at_once(self):
        self.approved()
        ids = [self.draft() for _ in range(3)]
        for cid in ids:
            self.publish(cid)
        self.assertEqual(self.queries(lambda db: self.assertEqual(set(fundraising.cards(db, set(ids))), set(ids))), 1)
        self.assertEqual(self.queries(lambda db: fundraising.cards(db, set())), 0)
        self.assertEqual(self.guest.get("/comunidade").status_code, 200)
