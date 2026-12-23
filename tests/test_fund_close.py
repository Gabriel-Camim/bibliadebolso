"""Arrecadação, etapa 17: encerramento, sobra e falta, aditivos e mudanças depois das assinaturas.

Stripe sempre simulada (billing._stripe trocado); webhooks assinados de verdade; e-mail simulado. Ana é a responsável pela
página (1ª assinatura e tesouraria); Beto é da equipe com arrecadação e tesouraria (2ª assinatura); Caio tem conta e não é da
equipe; o dono do site é o usuário 1; o visitante não tem conta.
"""
import json
import re
import time
from datetime import timedelta

from werkzeug.datastructures import MultiDict

import fund_amend as fam
import fund_campaigns as fcamp
import fund_close as fcl
import fund_notices as fn
import fund_proofs as fpr
import fund_states as fst
from core import get_db
from test_fund_proofs import ProofBase
from test_fund_sign import CPF
from test_fund_states import CPF_BETO

INLINE = re.compile(r"<[^>]+\son[a-z]+\s*=", re.I)


class CloseBase(ProofBase):
    def opened_with(self, on_goal="continuar", plan=None, review="nenhuma"):
        """Campanha aberta, assinada pelos dois, com a escolha de "quando bater a meta"."""
        self.policy(review=review)
        if not getattr(self, "church_ready", False):     # a igreja fica pronta uma vez; as campanhas seguintes usam a mesma
            self.ready_church()
            self.church_ready = True
        cid = self.new_draft()
        self.fill_all(cid)
        if plan:
            self.assertEqual(self.post(cid, 5, plan).status_code, 303)
        end = (fcamp.today() + timedelta(days=30)).isoformat()
        self.assertEqual(self.post(cid, 6, {"start_mode": "aprovada", "ends_on": end, "on_goal": on_goal, "place_mode": "igreja",
                                            "talk_on": "1", "announce": "1"}).status_code, 303)
        self.assertEqual(self.send(cid).status_code, 303)
        self.sign_both(cid)
        if review == "nenhuma":
            self.assertEqual(self.camp(cid)["status"], "aberta")
        return cid

    def small(self):
        return self.plan(items=(("Telhas e estrutura de madeira", "100,00"), ("Mão de obra", "50,00")), goal="150,00")

    def close_tick(self, now=None):
        with self.app.test_request_context():
            return fcl.tick(get_db(), now=now)

    def past_deadline(self, cid, days=1):
        self.run_sql("UPDATE fund_campaigns SET ends_on=? WHERE id=?", ((fcamp.today() - timedelta(days=days)).isoformat(), cid))

    def follow(self, cid, uid):
        r = self.client(uid).post(f"/campanhas/{cid}/acompanhar", data={"csrf_token": "tok"})
        self.assertEqual(r.status_code, 303)

    def close_early(self, cid, client=None, reason="O telhado foi pago com uma doação da associação do bairro.", expect=303):
        r = (client or self.ana).post(f"/campanhas/{cid}/estado", data={"csrf_token": "tok", "acao": "encerrar", "reason": reason})
        self.assertEqual(r.status_code, expect)
        return r

    def paid_by(self, cid, uid, valor="5000"):
        token = self.give(cid, client=self.client(uid), valor=valor)
        self.assertEqual(self.cx("checkout.session.completed", self.session(token)), 204)
        return token

    # ── aditivo
    def amend_data(self, cid, items=None, goal=None, reserve="", reason="O orçamento das calhas subiu e incluímos a pintura.",
                   acao="salvar", **over):
        camp = self.camp(cid)
        if items is None:
            items = [(str(r["id"]), r["label"], fcamp.money_input(r["planned_cents"]))
                     for r in self.query("SELECT * FROM fund_plan_items WHERE campaign_id=? ORDER BY position", (cid,))]
        data = {"csrf_token": "tok", "acao": acao, "n_items": str(len(items)), "goal": goal or fcamp.money_input(camp["goal_cents"]),
                "reserve": reserve, "surplus_plan": camp["surplus_plan"], "shortfall_mode": camp["shortfall_mode"],
                "shortfall_plan": camp["shortfall_plan"], "ends_on": camp["ends_on"], "on_goal": camp["on_goal"], "reason": reason}
        for i, (iid, label, value) in enumerate(items):
            data.update({f"it{i}_id": iid, f"it{i}_label": label, f"it{i}_value": value, f"it{i}_detail": ""})
        data.update(over)
        amend = self.open_amend(cid)
        if amend:
            data["edit_rev"] = str(amend["edit_rev"])
        return MultiDict([(k, v) for k, v in data.items() if v is not None])

    def amend_post(self, cid, client=None, expect=303, **kw):
        r = (client or self.ana).post(f"/campanhas/{cid}/aditivo", data=self.amend_data(cid, **kw))
        self.assertEqual(r.status_code, expect, r.get_data(as_text=True)[-2500:])
        return r

    def open_amend(self, cid):
        row = self.one(f"SELECT * FROM fund_amendments WHERE campaign_id=? AND status IN ({','.join('?' * len(fam.OPEN))})", (cid, *fam.OPEN))
        return dict(row) if row else None

    def amend_sign(self, cid, client, name, cpf, expect=303):
        url = f"/campanhas/{cid}/aditivo/assinar"
        html = client.get(url).get_data(as_text=True)
        self.assertEqual(client.post(url, data=self.sign_form(html, name, cpf, acao="codigo")).status_code, 303)
        r = client.post(url, data=self.sign_form(html, name, cpf, acao="assinar", code=self.last_code()))
        self.assertEqual(r.status_code, expect, r.get_data(as_text=True)[-3000:])
        return r

    def plan_rows(self, cid):
        return [(r["label"], r["planned_cents"]) for r in self.query("SELECT * FROM fund_plan_items WHERE campaign_id=? ORDER BY position", (cid,))]

    def grow(self, cid):
        """Um aditivo comum: meta de 42.000 para 45.000, com um item novo de 3.000."""
        items = [(str(i), label, fcamp.money_input(v)) for i, (label, v) in zip(self.items(cid), self.plan_rows(cid))]
        items.append(("", "Pintura do salão de entrada", "3.000,00"))
        return dict(items=items, goal="45.000,00")


# ───────── encerramento
class CloseTest(CloseBase):
    def test_payment_after_close_counts(self):
        """Linha 17 da seção 14: pagamento que chega depois do encerramento conta."""
        cid = self.opened_with()
        late = self.give(cid)                                # a pessoa abriu o pagamento antes do encerramento
        self.close_early(cid)
        self.assertEqual(self.camp(cid)["status"], "encerrada")
        self.assertTrue(any(c["path"].endswith("/expire") for c in self.api_calls))        # a sessão aberta foi expirada
        before = self.totals(cid)["cents"]
        self.assertEqual(self.cx("checkout.session.completed", self.session(late)), 204)    # mas o aviso do pagamento chega
        self.assertEqual(self.row(late)["status"], "paid")
        self.assertEqual(self.totals(cid)["cents"], before + 5000)
        html = self.get(self.visitor, self.page_url(cid))[1]
        self.assertIn("Encerrada em", html)
        self.assertIn("R$ 50 de menos de 5 contribuições", html)

    def test_deadline_closes_once_by_the_scheduler_and_on_access(self):
        cid = self.opened_with()
        marta = self.person("Marta Silva")
        self.follow(cid, marta)
        self.paid(cid)
        open_session = self.give(cid)
        self.assertEqual(self.close_tick(), {"prazo": 0, "meta": 0})          # prazo ainda correndo
        self.past_deadline(cid)
        self.assertEqual(self.close_tick(), {"prazo": 1, "meta": 0})
        self.assertEqual(self.close_tick(), {"prazo": 0, "meta": 0})          # uma vez só
        row = self.camp(cid)
        self.assertEqual((row["status"], row["close_kind"]), ("encerrada", "prazo"))
        end = fcamp.parse_date(row["ends_on"])
        self.assertEqual(row["proof_due"], (end + timedelta(days=90)).isoformat())     # o prazo das contas conta do último dia
        self.assertEqual(self.deadline(cid), end + timedelta(days=90))
        self.assertEqual(len(self.query("SELECT 1 FROM fund_audit WHERE campaign_id=? AND action='campanha_encerrar'", (cid,))), 1)
        bells = self.bells("campanha_encerrada", cid)
        self.assertEqual(sorted(b["user_id"] for b in bells), sorted({marta, 2, 3}))    # quem acompanha e a equipe, uma vez cada
        self.assertEqual(self.row(open_session)["status"], "expired")          # a sessão aberta foi expirada ao encerrar
        # O texto do aviso tem o valor do encerramento
        page = self.client(marta).get("/comunidade/avisos").get_data(as_text=True)
        self.assertIn("foi encerrada com", page)
        self.assertIn("R$ 50,00", page)
        # Conferência na hora do acesso: outra campanha com o prazo vencido encerra quando alguém abre a página
        other = self.opened_with()
        self.past_deadline(other)
        self.get(self.visitor, self.page_url(other))
        self.assertEqual(self.camp(other)["status"], "encerrada")
        self.assertEqual(self.close_tick(), {"prazo": 0, "meta": 0})

    def test_goal_closes_once_when_the_campaign_chose_to(self):
        cid = self.opened_with(on_goal="encerrar", plan=self.small())
        marta = self.person("Marta Silva")
        self.follow(cid, marta)
        waiting = self.give(cid, valor="2000")                # começou antes da meta
        self.paid(cid, valor="10000")
        self.assertEqual(self.camp(cid)["status"], "aberta")
        self.paid(cid, valor="5000")                           # passa da meta: encerra na mesma confirmação
        row = self.camp(cid)
        self.assertEqual((row["status"], row["close_kind"]), ("encerrada", "meta"))
        self.assertEqual(len(self.bells("campanha_meta", cid)), 3)
        self.assertEqual(len(self.bells("campanha_encerrada", cid)), 3)
        self.assertEqual(self.close_tick(), {"prazo": 0, "meta": 0})
        self.assertEqual(self.cx("checkout.session.completed", self.session(waiting)), 204)     # quem já tinha começado ainda paga
        self.assertEqual(self.row(waiting)["status"], "paid")
        self.assertEqual(len(self.bells("campanha_encerrada", cid)), 3)       # e não encerra de novo
        self.assertIn("Encerrada em", self.get(self.visitor, self.page_url(cid))[1])
        self.assertIn("ao alcançar a meta", self.get(self.visitor, self.page_url(cid))[1])
        # Quem escolheu continuar segue aberto depois da meta
        other = self.opened_with(on_goal="continuar", plan=self.small())
        self.paid(other, valor="10000")
        self.paid(other, valor="5000")
        self.assertEqual(self.camp(other)["status"], "aberta")
        self.assertEqual(self.close_tick(), {"prazo": 0, "meta": 0})
        self.assertIn("A meta foi alcançada. O que entrar a mais vai para pintura do salão de entrada", self.get(self.visitor, self.page_url(other))[1])

    def test_scheduler_closes_a_goal_the_payment_did_not(self):
        cid = self.opened_with(on_goal="encerrar", plan=self.small())
        self.paid(cid, valor="10000")
        self.paid(cid, valor="5000")
        self.assertEqual(self.camp(cid)["status"], "encerrada")
        other = self.opened_with(on_goal="continuar", plan=self.small())
        self.paid(other, valor="10000")
        self.paid(other, valor="5000")
        self.run_sql("UPDATE fund_campaigns SET on_goal='encerrar' WHERE id=?", (other,))     # como se um aditivo mudasse a escolha
        self.assertEqual(self.close_tick(), {"prazo": 0, "meta": 1})
        self.assertEqual(self.camp(other)["close_kind"], "meta")

    def test_team_closes_early_with_a_reason_and_the_owner_hears(self):
        cid = self.opened_with()
        self.paid(cid)
        self.close_early(cid, client=self.beto, reason="curto")
        self.assertEqual(self.camp(cid)["status"], "aberta")
        self.close_early(cid, client=self.caio, expect=404)           # quem não é da equipe não encerra
        self.assertEqual(self.camp(cid)["status"], "aberta")
        self.mails.clear()
        self.close_early(cid, client=self.beto)
        row = self.camp(cid)
        self.assertEqual((row["status"], row["close_kind"], row["closed_by"]), ("encerrada", "equipe", 3))
        self.assertEqual(row["proof_due"], (fcamp.today() + timedelta(days=90)).isoformat())   # conta do dia do encerramento
        owner_mail = [m for m in self.mails if m[0] == "ana@example.invalid"]
        self.assertEqual(len(owner_mail), 1)
        self.assertIn("antes do prazo", owner_mail[0][1])
        self.assertIn("associação do bairro", owner_mail[0][2])
        html = self.get(self.visitor, self.page_url(cid))[1]
        self.assertIn("antes do prazo pela igreja", html)
        self.assertIn("Motivo: “O telhado foi pago com uma doação da associação do bairro.”", html)
        self.assertIn("A campanha terminou e não recebe mais contribuições.", html)
        self.assertIn(f'href="{self.page_url(cid)}/contas">Ver as contas</a>', html)          # o estado e o link para as contas
        step7 = self.html(cid, 7)
        self.assertIn("Encerrada em", step7)
        self.assertNotIn('value="encerrar"', step7)                     # encerrada não encerra de novo

    def test_surplus_and_shortfall_follow_the_term(self):
        cid = self.opened_with(plan=self.small())
        self.paid(cid, valor="10000")
        self.paid(cid, valor="10000")
        self.close_early(cid)
        html = self.get(self.visitor, self.page_url(cid))[1]
        text = "Passou da meta em R$ 50. Como está no termo, a sobra vai para pintura do salão de entrada."
        self.assertIn(text, html)
        self.assertIn(text, self.contas(cid))
        short = self.opened_with(plan=self.small())
        self.paid(short, valor="6000")
        self.close_early(short)
        text = "Faltaram R$ 90 para a meta. Como está no termo, o que entrou vai para os itens do plano, na ordem, telhas e estrutura de madeira primeiro."
        self.assertIn(text, self.get(self.visitor, self.page_url(short))[1])
        self.assertIn(text, self.contas(short))
        # Com outro destino declarado para a falta, é ele que aparece
        other = self.opened_with(plan=dict(self.small(), shortfall_mode="outro", shortfall_plan="Fundo de manutenção do templo"))
        self.paid(other, valor="6000")
        self.close_early(other)
        self.assertIn("o que entrou vai para fundo de manutenção do templo.", self.get(self.visitor, self.page_url(other))[1])

    def test_close_starts_the_accounts_deadline_and_late_accounts_use_it(self):
        cid = self.opened_with()
        self.paid(cid)
        self.close_early(cid)
        due = fcamp.today() + timedelta(days=90)
        self.assertEqual(self.deadline(cid), due)
        self.assertIn(f"até {due:%d/%m/%Y}", self.contas(cid))
        with self.app.test_request_context():
            db = get_db()
            s = fpr.summary(db, fcamp.campaign(db, cid), today=due + timedelta(days=1))
        self.assertEqual(s["state"], "atrasada")


# ───────── a tabela
class TableTest(CloseBase):
    def test_close_is_in_the_table_and_runs(self):
        t = fst.BY_ACTION["encerrar"]
        self.assertEqual((t.sources, t.to, t.stage), (fst.LIVE, "encerrada", 17))
        self.assertIn(17, fst.READY_STAGES)
        self.assertIn("encerrar", fst.EFFECTS)
        self.assertIn("encerrar", fst.GUARDS)
        self.assertIn("encerrar", fst.TEAM_ACTIONS)
        cid = self.opened_with()
        for why, text in (("prazo", "ainda não terminou"), ("meta", "continuar até o prazo"), ("outro", "desconhecido")):
            with self.assertRaises(fst.Refused) as ctx:
                self.apply(cid, "encerrar", None, motivo=why)
            self.assertEqual(ctx.exception.code, "condicao")
            self.assertIn(text, ctx.exception.text)
        with self.assertRaises(fst.Refused) as ctx:
            self.apply(cid, "encerrar", 2, reason="curto")
        self.assertIn("pelo menos 10 letras", ctx.exception.text)
        self.assertEqual(self.apply(cid, "encerrar", 2, reason="Tudo comprado antes do prazo."), "encerrada")
        with self.assertRaises(fst.Refused) as ctx:
            self.apply(cid, "encerrar", 2, reason="Tudo comprado antes do prazo.")
        self.assertEqual(ctx.exception.code, "estado")

    def test_amendment_table_is_complete(self):
        roles = {"equipe", "responsavel", "tesouraria", "assina", "dono_site", "sistema"}
        for t in fam.AMEND_TRANSITIONS:
            for s in t.sources:
                self.assertIn(s, fam.STATES, t.action)
            self.assertTrue(t.to == "*" or t.to in fam.STATES, t.action)
            self.assertLessEqual(set(t.who), roles, t.action)
        self.assertEqual(set(fam.OPEN) | {"vigente", "desistido", "devolvido", "invalidado"}, set(fam.STATES))

    def test_amendment_steps_refused_outside_their_states(self):
        cid = self.opened_with()
        self.amend_post(cid, **self.grow(cid))
        aid = self.open_amend(cid)["id"]
        for t in fam.AMEND_TRANSITIONS:
            for state in fam.STATES:
                if state in t.sources:
                    continue
                with self.subTest(action=t.action, state=state):
                    self.run_sql("UPDATE fund_amendments SET status=? WHERE id=?", (state, aid))
                    with self.assertRaises(fam.Refused) as ctx:
                        with self.app.test_request_context():
                            fam.apply(get_db(), aid, t.action, self.user(2))
                    self.assertEqual(ctx.exception.code, "estado")


# ───────── aditivo
class AmendTest(CloseBase):
    def test_amendment_does_not_change_the_campaign_until_both_signatures(self):
        """Linha 17 da seção 14: o aditivo não muda a campanha até as duas assinaturas."""
        cid = self.opened_with()
        before = (dict(self.camp(cid)), self.plan_rows(cid))
        self.amend_post(cid, **self.grow(cid))
        self.amend_post(cid, acao="enviar", **self.grow(cid))
        amend = self.open_amend(cid)
        self.assertEqual(amend["status"], "aguarda_responsavel")
        rev = self.frozen(cid, amend["revision"])
        self.assertEqual(rev["kind"], "aditivo")
        self.assertEqual(json.loads(rev["snapshot_json"])["campanha"]["meta_centavos"], 4_500_000)
        self.assertEqual(self.camp(cid)["goal_cents"], 4_200_000)
        self.assertEqual(self.plan_rows(cid), before[1])
        self.assertEqual(self.camp(cid)["revision"], before[0]["revision"])
        self.amend_sign(cid, self.ana, "Ana Maria Souza", CPF)
        self.assertEqual(self.open_amend(cid)["status"], "aguarda_tesouraria")
        camp = self.camp(cid)
        self.assertEqual((camp["goal_cents"], camp["revision"]), (4_200_000, before[0]["revision"]))      # uma assinatura não basta
        self.assertEqual(self.plan_rows(cid), before[1])
        self.assertIn("R$ 42.000", self.get(self.visitor, self.page_url(cid))[1])
        # A mesma pessoa não assina as duas
        html = self.ana.get(f"/campanhas/{cid}/aditivo/assinar").get_data(as_text=True)
        self.assertIn("Mesma pessoa nas duas assinaturas", html)
        self.amend_sign(cid, self.beto, "Beto Lima", CPF_BETO)
        self.assertIsNone(self.open_amend(cid))
        row = self.one("SELECT * FROM fund_amendments WHERE campaign_id=?", (cid,))
        self.assertEqual((row["status"], row["seq"]), ("vigente", 1))
        camp = self.camp(cid)
        self.assertEqual((camp["goal_cents"], camp["revision"]), (4_500_000, amend["revision"]))
        self.assertEqual(self.plan_rows(cid)[-1], ("Pintura do salão de entrada", 300_000))
        self.assertEqual(len(self.plan_rows(cid)), 4)
        kinds = {r["kind"] for r in self.query("SELECT kind FROM fund_signatures WHERE campaign_id=? AND revision=?", (cid, amend["revision"]))}
        self.assertEqual(kinds, {"aditivo"})
        self.assertEqual(len(self.query("SELECT 1 FROM fund_changes WHERE campaign_id=? AND kind='aditivo'", (cid,))), 1)
        self.assertIn("R$ 45.000", self.get(self.visitor, self.page_url(cid))[1])

    def test_goal_below_what_came_in_is_refused(self):
        self.policy(account_above_cents=600_000, daily_per_person_cents=10_000_000)
        cid = self.opened_with()
        for _ in range(4):
            self.paid(cid, valor="500000")                       # R$ 20.000 já entraram (o teto da política foi ampliado acima)
        items = [(str(i), label, v) for i, (label, v) in zip(self.items(cid), (("Telhas e estrutura de madeira", "10.000,00"),
                                                                               ("Mão de obra", "5.000,00"), ("Calhas, rufos e forro", "4.000,00")))]
        r = self.amend_post(cid, items=items, goal="19.000,00", acao="enviar", expect=422)
        self.assertIn("A meta não pode ficar abaixo do que já entrou na campanha: R$ 20.000,00.", r.get_data(as_text=True))
        self.assertEqual(self.open_amend(cid)["status"], "rascunho")
        self.assertEqual(self.camp(cid)["goal_cents"], 4_200_000)
        # Entrou mais durante as assinaturas: a última assinatura não põe em vigor uma meta abaixo do que entrou
        items = [(str(i), label, v) for i, (label, v) in zip(self.items(cid), (("Telhas e estrutura de madeira", "12.000,00"),
                                                                               ("Mão de obra", "5.000,00"), ("Calhas, rufos e forro", "4.000,00")))]
        self.amend_post(cid, items=items, goal="21.000,00", acao="enviar")
        self.amend_sign(cid, self.ana, "Ana Maria Souza", CPF)
        self.paid(cid, valor="500000")                           # R$ 25.000
        url = f"/campanhas/{cid}/aditivo/assinar"
        html = self.beto.get(url).get_data(as_text=True)
        self.assertEqual(self.beto.post(url, data=self.sign_form(html, "Beto Lima", CPF_BETO, acao="codigo")).status_code, 303)
        r = self.beto.post(url, data=self.sign_form(html, "Beto Lima", CPF_BETO, acao="assinar", code=self.last_code()))
        self.assertEqual(r.status_code, 303)
        self.assertTrue(r.headers["Location"].endswith(f"/campanhas/{cid}/aditivo"))
        self.assertEqual(self.open_amend(cid)["status"], "aguarda_tesouraria")
        self.assertEqual(self.camp(cid)["goal_cents"], 4_200_000)

    def test_item_with_proofs_is_never_removed_only_renamed(self):
        cid = self.opened_with()
        self.paid(cid)
        self.send_proof(cid, amount="100,00")                    # comprovante de R$ 100 no item 1
        ids = self.items(cid)
        rows = self.plan_rows(cid)
        page = self.ana.get(f"/campanhas/{cid}/aditivo").get_data(as_text=True)
        self.assertNotIn('value="rm:1"', page)                  # nem o botão de tirar aparece no item comprovado
        self.assertIn('value="rm:2"', page)
        without_first = [(str(i), label, fcamp.money_input(v)) for i, (label, v) in zip(ids[1:], rows[1:])]
        without_first.append(("", "Telhas novas", "24.000,00"))
        r = self.amend_post(cid, items=without_first, acao="enviar", expect=422)
        self.assertIn("já tem comprovantes e não pode sair do plano", r.get_data(as_text=True))
        self.assertIsNone(self.one("SELECT 1 FROM fund_revisions WHERE campaign_id=? AND kind='aditivo'", (cid,)))
        # Renomear o item comprovado vale, e ele continua com o mesmo número (o comprovante segue ligado)
        renamed = [(str(i), label, fcamp.money_input(v)) for i, (label, v) in zip(ids, rows)]
        renamed[0] = (str(ids[0]), "Telhas, vigas e caibros", renamed[0][2])
        self.amend_post(cid, items=renamed, acao="enviar")
        self.amend_sign(cid, self.ana, "Ana Maria Souza", CPF)
        self.amend_sign(cid, self.beto, "Beto Lima", CPF_BETO)
        self.assertEqual(self.items(cid), ids)
        self.assertEqual(self.plan_rows(cid)[0][0], "Telhas, vigas e caibros")
        self.assertEqual(self.one("SELECT plan_item_id FROM fund_expenses WHERE campaign_id=?", (cid,))["plan_item_id"], ids[0])
        # O valor do item comprovado não fica abaixo do comprovado
        lower = [(str(i), label, fcamp.money_input(v)) for i, (label, v) in zip(ids, self.plan_rows(cid))]
        lower[0] = (str(ids[0]), lower[0][1], "60,00")
        r = self.amend_post(cid, items=lower, acao="enviar", expect=422)
        self.assertIn("Este item já tem R$ 100 comprovados. O valor não pode ficar abaixo disso.", r.get_data(as_text=True))

    def test_side_by_side_comparison(self):
        cid = self.opened_with()
        ids, rows = self.items(cid), self.plan_rows(cid)
        items = [(str(ids[0]), "Telhas, vigas e caibros", "24.000,00"), (str(ids[1]), rows[1][0], "15.500,00"),
                 ("", "Pintura do salão de entrada", "2.500,00")]
        self.amend_post(cid, items=items, goal="42.000,00", ends_on=(fcamp.today() + timedelta(days=60)).isoformat(), on_goal="encerrar")
        with self.app.test_request_context():
            db = get_db()
            camp = fcamp.campaign(db, cid)
            cmp = fam.compare(fam.current_plan(db, camp), fam.open_amendment(db, cid)["proposal"])
        changed = {r["label"]: (r["before"], r["after"]) for r in cmp["rows"] if r["changed"]}
        self.assertEqual(set(changed), {"Termina em", "Quando bater a meta"})
        self.assertEqual(changed["Quando bater a meta"], ("Continuar até o prazo", "Encerrar na hora"))
        by = {i["change"] for i in cmp["items"]}
        self.assertEqual(by, {"nome", "valor", "novo", "tirado"})
        self.assertIn("O item “Telhas e estrutura de madeira” passou a se chamar “Telhas, vigas e caibros”.", cmp["lines"])
        self.assertIn("Item tirado do plano: Calhas, rufos e forro (R$ 5.500).", cmp["lines"])
        page = self.ana.get(f"/campanhas/{cid}/aditivo").get_data(as_text=True)
        for text in ("O que muda, lado a lado", "Em vigor", "Com o aditivo", "Telhas, vigas e caibros", "sai do plano", "Encerrar na hora"):
            self.assertIn(text, page)
        self.amend_post(cid, items=items, goal="42.000,00", ends_on=(fcamp.today() + timedelta(days=60)).isoformat(), on_goal="encerrar",
                        acao="enviar")
        sign = self.ana.get(f"/campanhas/{cid}/aditivo/assinar").get_data(as_text=True)
        for text in ("Aditivo ao termo da campanha", "O que o aditivo muda", "Com o aditivo", "Telhas, vigas e caibros",
                     "Assinar o aditivo em nome"):
            self.assertIn(text, sign)
        self.assertEqual(self.client(4).get(f"/campanhas/{cid}/aditivo").status_code, 404)          # quem não é da equipe
        self.assertEqual(self.visitor.get(f"/campanhas/{cid}/aditivo/assinar").status_code, 302)

    def test_contributors_hear_with_a_link_to_what_changed(self):
        cid = self.opened_with()
        marta = self.person("Marta Silva")
        self.paid_by(cid, marta)
        self.run_sql('UPDATE fund_follows SET "on"=0 WHERE campaign_id=? AND user_id=?', (cid, marta))      # deixou de acompanhar
        self.paid(cid)                                            # e uma pessoa sem conta, com o e-mail do recibo
        self.amend_post(cid, acao="enviar", **self.grow(cid))
        self.amend_sign(cid, self.ana, "Ana Maria Souza", CPF)
        self.assertEqual(self.bells("campanha_aditivo", cid), [])
        self.mails.clear()
        self.amend_sign(cid, self.beto, "Beto Lima", CPF_BETO)
        bells = self.bells("campanha_aditivo", cid)
        self.assertEqual([b["user_id"] for b in bells], [marta])             # quem contribuiu, não a equipe
        log = self.one("SELECT * FROM fund_notice_log WHERE id=?", (bells[0]["ref2"],))
        self.assertEqual(log["key"], "aditivo:1")
        page = self.client(marta).get("/comunidade/avisos").get_data(as_text=True)
        self.assertIn("alterou o plano de uso da campanha", page)
        self.assertIn(f'href="/campanhas/{cid}/mudancas#aditivo-1"', page)
        to_contributors = [m for m in self.mails if m[1].startswith("Mudança no plano da campanha")]
        self.assertEqual([m[0] for m in to_contributors], ["marta@example.invalid"])          # o e-mail do recibo, uma vez por endereço
        self.assertIn("Meta: de R$ 42.000 para R$ 45.000.", to_contributors[0][2])
        self.assertIn("/mudancas#aditivo-1", to_contributors[0][2])
        self.assertTrue(any(m[0] == "ana@example.invalid" and "Aditivo em vigor" in m[1] for m in self.mails))     # o dono da página
        # O que mudou: público, com o motivo, quem assinou e a comparação
        r = self.visitor.get(f"/campanhas/{cid}/mudancas#aditivo-1")
        self.assertEqual(r.status_code, 301)
        html = self.visitor.get(r.headers["Location"]).get_data(as_text=True)
        for text in ('id="aditivo-1"', "Aditivo 1: o plano mudou", "O orçamento das calhas subiu e incluímos a pintura.",
                     "Assinado por Ana Souza", "Beto Lima", "Meta: de R$ 42.000 para R$ 45.000.", "Pintura do salão de entrada"):
            self.assertIn(text, html)
        self.assertIn("Histórico de mudanças</a> (1 aditivo ao plano)", self.get(self.visitor, self.page_url(cid))[1])

    def test_site_review_when_the_frozen_policy_asks(self):
        cid = self.opened_with(review="todas")
        self.assertEqual(self.judge(cid, "aprovar").status_code, 303)
        self.assertEqual(self.camp(cid)["status"], "aberta")
        self.amend_post(cid, acao="enviar", **self.grow(cid))
        self.amend_sign(cid, self.ana, "Ana Maria Souza", CPF)
        self.amend_sign(cid, self.beto, "Beto Lima", CPF_BETO)
        amend = self.open_amend(cid)
        self.assertEqual(amend["status"], "em_analise")
        self.assertEqual(self.camp(cid)["goal_cents"], 4_200_000)
        queue = self.owner.get("/ademir/arrecadacao/fila").get_data(as_text=True)
        self.assertIn("Aditivos para analisar", queue)
        url = f"/ademir/arrecadacao/aditivos/{amend['id']}"
        self.assertNotEqual(self.ana.get(url).status_code, 200)                 # só o dono do site
        r = self.owner.post(url, data={"csrf_token": "tok", "acao": "devolver", "visto": str(amend["revision"]), "reason": "curto"})
        self.assertEqual(r.status_code, 422)
        r = self.owner.post(url, data={"csrf_token": "tok", "acao": "aprovar", "visto": str(amend["revision"])})
        self.assertEqual(r.status_code, 303)
        self.assertEqual(self.camp(cid)["goal_cents"], 4_500_000)
        self.assertEqual(self.one("SELECT status FROM fund_amendments WHERE id=?", (amend["id"],))["status"], "vigente")

    def test_closing_or_withdrawing_drops_the_open_amendment(self):
        cid = self.opened_with()
        self.amend_post(cid, acao="enviar", **self.grow(cid))
        self.close_early(cid)
        self.assertIsNone(self.open_amend(cid))
        self.assertEqual(self.one("SELECT status FROM fund_amendments WHERE campaign_id=?", (cid,))["status"], "invalidado")
        self.assertEqual(self.camp(cid)["goal_cents"], 4_200_000)
        self.assertEqual(self.ana.post(f"/campanhas/{cid}/aditivo", data=self.amend_data(cid, **self.grow(cid))).status_code, 409)

    def test_withdraw_and_back_to_draft(self):
        cid = self.opened_with()
        self.amend_post(cid, acao="enviar", **self.grow(cid))
        self.amend_sign(cid, self.ana, "Ana Maria Souza", CPF)
        r = self.beto.post(f"/campanhas/{cid}/aditivo", data={"csrf_token": "tok", "acao": "voltar_rascunho"})
        self.assertEqual(r.status_code, 303)
        amend = self.open_amend(cid)
        self.assertEqual((amend["status"], amend["revision"]), ("rascunho", None))
        self.assertEqual(self.one("SELECT status FROM fund_revisions WHERE campaign_id=? AND kind='aditivo'", (cid,))["status"], "invalidada")
        self.amend_post(cid, acao="desistir")
        self.assertIsNone(self.open_amend(cid))
        self.assertEqual(self.camp(cid)["goal_cents"], 4_200_000)


# ───────── mudança livre
    def test_save_racing_the_send_cannot_slip_between_check_and_freeze(self):
        """Uma pessoa envia enquanto outra grava o rascunho: a gravação não entra entre a conferência e o congelamento, e o
        que vale depois das assinaturas é o que foi congelado."""
        import sqlite3
        from unittest import mock
        cid = self.opened_with()
        self.amend_post(cid, **self.grow(cid))
        aid = self.open_amend(cid)["id"]
        other = json.loads(self.one("SELECT proposal_json FROM fund_amendments WHERE id=?", (aid,))["proposal_json"])
        other["items"][-1]["planned_cents"], other["goal_cents"] = 350_000, 4_550_000       # o plano que ninguém assinou
        real, seen = fam._guard, []

        def racing(db, camp, g, amend, action, actor, info):     # a outra pessoa grava o rascunho logo depois da conferência
            out = real(db, camp, g, amend, action, actor, info)
            amend_id = amend["id"]
            if action == "enviar" and not seen:
                con = sqlite3.connect(self.app.config["DATABASE"], timeout=0)
                try:
                    with con:
                        con.execute("UPDATE fund_amendments SET proposal_json=?, edit_rev=edit_rev+1 WHERE id=? AND status='rascunho'",
                                    (json.dumps(other), amend_id))
                    seen.append("gravou")
                except sqlite3.OperationalError:
                    seen.append("esperou a trava")
                finally:
                    con.close()
            return out

        with mock.patch.object(fam, "_guard", racing):
            self.amend_post(cid, acao="enviar", **self.grow(cid))
        self.assertEqual(seen, ["esperou a trava"])
        amend = self.open_amend(cid)
        frozen = json.loads(self.frozen(cid, amend["revision"])["snapshot_json"])["aditivo"]["proposta"]
        self.assertEqual(frozen, json.loads(amend["proposal_json"]))
        self.assertEqual(frozen["goal_cents"], 4_500_000)
        self.amend_sign(cid, self.ana, "Ana Maria Souza", CPF)
        self.amend_sign(cid, self.beto, "Beto Lima", CPF_BETO)
        self.assertEqual(self.camp(cid)["goal_cents"], 4_500_000)
        self.assertEqual(self.plan_rows(cid)[-1], ("Pintura do salão de entrada", 300_000))

    def test_only_the_frozen_proposal_enters_into_force(self):
        """Se a linha do aditivo não bate com a revisão congelada, ninguém assina e nada entra em vigor."""
        cid = self.opened_with()
        before = (self.camp(cid)["goal_cents"], self.plan_rows(cid))
        self.amend_post(cid, **self.grow(cid))
        self.amend_post(cid, acao="enviar", **self.grow(cid))
        amend = self.open_amend(cid)
        other = json.loads(amend["proposal_json"])
        other["items"][-1]["planned_cents"], other["goal_cents"] = 350_000, 4_550_000
        self.run_sql("UPDATE fund_amendments SET proposal_json=? WHERE id=?", (json.dumps(other), amend["id"]))
        self.amend_sign(cid, self.ana, "Ana Maria Souza", CPF)
        self.assertIsNone(self.frozen(cid, amend["revision"])["sig1_id"])
        self.assertEqual(self.open_amend(cid)["status"], "aguarda_responsavel")
        with self.app.test_request_context():
            db = get_db()
            with self.assertRaises(fam.Refused) as ctx:
                fam._enter_force(db, fcamp.campaign(db, cid), fam.amendment(db, amend["id"]), self.user(2), int(time.time()))
            db.rollback()
        self.assertEqual(ctx.exception.text, fam.NOT_SIGNED)
        self.assertEqual((self.camp(cid)["goal_cents"], self.plan_rows(cid)), before)

    def test_same_item_twice_is_refused(self):
        """O mesmo item do plano em duas linhas: não grava, não envia (a meta somaria o item duas vezes)."""
        cid = self.opened_with()
        rows = self.query("SELECT * FROM fund_plan_items WHERE campaign_id=? ORDER BY position", (cid,))
        items = [(str(r["id"]), r["label"], fcamp.money_input(r["planned_cents"])) for r in rows]
        items.append((str(rows[0]["id"]), rows[0]["label"], "3.000,00"))
        r = self.amend_post(cid, items=items, goal="45.000,00", expect=422)
        self.assertIn(fam.REPEATED_ITEM, r.get_data(as_text=True))
        self.assertIsNone(self.open_amend(cid))
        # Um rascunho gravado com o item repetido (formulário mexido) também não segue para assinatura
        self.amend_post(cid, **self.grow(cid))
        amend = self.open_amend(cid)
        prop = json.loads(amend["proposal_json"])
        prop["items"][-1]["id"] = prop["items"][0]["id"]
        self.run_sql("UPDATE fund_amendments SET proposal_json=? WHERE id=?", (json.dumps(prop), amend["id"]))
        with self.app.test_request_context():
            with self.assertRaises(fam.Refused) as ctx:
                fam.apply(get_db(), amend["id"], "enviar", self.user(2), edit_rev=amend["edit_rev"])
        self.assertEqual(ctx.exception.errors.get("items"), fam.REPEATED_ITEM)
        self.assertEqual(self.open_amend(cid)["status"], "rascunho")
        self.assertEqual(self.camp(cid)["goal_cents"], 4_200_000)


class FreeEditTest(CloseBase):
    def test_title_story_and_place_change_right_away_and_stay_in_the_history(self):
        cid = self.opened_with()
        r = self.post(cid, 2, {"title": "Telhado e calhas do templo", "category": "social",
                                "summary": "A chuva de outubro abriu goteiras sobre a nave. Vamos trocar as telhas."}, acao="salvar")
        self.assertEqual(r.status_code, 303)
        camp = self.camp(cid)
        self.assertEqual((camp["title"], camp["category"]), ("Telhado e calhas do templo", "obra"))     # a categoria fica
        hist = self.query("SELECT * FROM fund_changes WHERE campaign_id=? AND kind='livre'", (cid,))
        self.assertEqual(len(hist), 1)
        self.assertEqual(json.loads(hist[0]["lines_json"]), [{"campo": "Título", "antes": "Telhado novo do templo", "depois": "Telhado e calhas do templo"}])
        self.assertIn("Telhado e calhas do templo", self.get(self.visitor, self.page_url(cid))[1])
        # Regra quebrada não entra: a campanha está no ar
        r = self.post(cid, 4, {"story": "Curta demais."}, acao="salvar")
        self.assertEqual(r.status_code, 422)
        self.assertNotEqual(self.camp(cid)["story"], "Curta demais.")
        r = self.post(cid, 2, {"title": "Oi", "summary": "A chuva de outubro abriu goteiras sobre a nave. Vamos trocar as telhas."}, acao="salvar")
        self.assertEqual(r.status_code, 422)
        self.assertEqual(self.camp(cid)["title"], "Telhado e calhas do templo")
        # O prazo e a meta não mudam pelo assistente
        end = self.camp(cid)["ends_on"]
        r = self.post(cid, 6, {"start_mode": "aprovada", "ends_on": "2030-01-01", "on_goal": "encerrar", "place_mode": "oculto",
                                "talk_on": "1"}, acao="salvar")
        self.assertEqual(r.status_code, 303)
        camp = self.camp(cid)
        self.assertEqual((camp["ends_on"], camp["on_goal"], camp["place_mode"]), (end, "continuar", "oculto"))
        self.assertEqual(self.post(cid, 5, self.plan(goal="50.000,00")).status_code, 409)
        self.assertEqual(self.camp(cid)["goal_cents"], 4_200_000)
        html = self.html(cid, 5)
        self.assertIn("Propor um aditivo", html)
        changes = self.visitor.get(f"/campanhas/{cid}/mudancas", follow_redirects=True).get_data(as_text=True)
        self.assertIn("Propósito: mudança na hora", changes)
        self.assertIn("de “Telhado novo do templo” para “Telhado e calhas do templo”", changes)
        self.assertIn("Local no mapa", changes)

    def test_new_gallery_photo_without_description_stays_off_the_page(self):
        from test_fund_campaigns import picture
        cid = self.opened_with()
        r = self.post(cid, 3, {"has_minors": "nao"}, files={"galeria": [("g.jpg", picture(seed=77))]}, acao="enviar_fotos")
        self.assertEqual(r.status_code, 303)
        pid = self.query("SELECT id FROM fund_photos WHERE campaign_id=? AND role='galeria'", (cid,))[0]["id"]
        self.assertNotIn(pid, self.get(self.visitor, self.page_url(cid))[1])
        r = self.post(cid, 3, {f"alt_{pid}": "Goteira sobre os bancos da nave, vista de baixo.", "has_minors": "nao"}, acao="salvar")
        self.assertEqual(r.status_code, 303)
        self.assertIn(pid, self.get(self.visitor, self.page_url(cid))[1])
        lines = [json.loads(h["lines_json"]) for h in self.query("SELECT lines_json FROM fund_changes WHERE campaign_id=? ORDER BY id", (cid,))]
        self.assertEqual(lines[0][0]["depois"], "1 foto nova")
        self.assertEqual(lines[1][0]["campo"], "Descrição das fotos")


    def test_cover_swap_on_an_open_campaign_needs_its_description(self):
        """A capa troca na hora com a descrição da foto nova; sem ela, a capa no ar fica como está."""
        from test_fund_campaigns import picture
        cid = self.opened_with()
        old = dict(self.one("SELECT id, alt_text FROM fund_photos WHERE campaign_id=? AND role='capa'", (cid,)))
        self.assertIn('name="alt_nova_capa"', self.html(cid, 3))
        base = {f"alt_{old['id']}": old["alt_text"], "has_minors": "nao"}
        r = self.post(cid, 3, base, files={"capa": [("c.jpg", picture(seed=91))]}, acao="enviar_fotos")
        self.assertEqual(r.status_code, 422)
        self.assertIn("Descreva a foto nova", r.get_data(as_text=True))
        now = self.query("SELECT id, alt_text FROM fund_photos WHERE campaign_id=? AND role='capa'", (cid,))
        self.assertEqual([dict(x) for x in now], [old])
        r = self.post(cid, 3, dict(base, alt_nova_capa="Telhado"), files={"capa": [("c.jpg", picture(seed=91))]}, acao="enviar_fotos")
        self.assertEqual(r.status_code, 422)          # curta demais: o erro aparece no campo da foto nova
        self.assertIn('id="e-alt_nova_capa"', r.get_data(as_text=True))
        self.assertEqual(self.one("SELECT id FROM fund_photos WHERE campaign_id=? AND role='capa'", (cid,))["id"], old["id"])
        new_alt = "Telhado novo visto da rua, com as calhas já instaladas."
        r = self.post(cid, 3, dict(base, alt_nova_capa=new_alt), files={"capa": [("c.jpg", picture(seed=91))]}, acao="enviar_fotos")
        self.assertEqual(r.status_code, 303, r.get_data(as_text=True)[-2500:])
        cover = self.one("SELECT id, alt_text FROM fund_photos WHERE campaign_id=? AND role='capa'", (cid,))
        self.assertNotEqual(cover["id"], old["id"])
        self.assertEqual(cover["alt_text"], new_alt)
        page = self.get(self.visitor, self.page_url(cid))[1]
        self.assertIn(cover["id"], page)
        self.assertNotIn(old["id"], page)
        lines = json.loads(self.query("SELECT lines_json FROM fund_changes WHERE campaign_id=? AND kind='livre' ORDER BY id DESC", (cid,))[0]["lines_json"])
        self.assertIn({"campo": "Foto de capa", "antes": "", "depois": "Trocada"}, lines)


# ───────── avisos e telas
class NoticeAndPageTest(CloseBase):
    def test_kinds_left_pending(self):
        self.assertNotIn("campanha_encerrada", fn.PENDING)
        self.assertNotIn("campanha_aditivo", fn.PENDING)
        self.assertLessEqual(set(fn.PENDING), {"campanha_novidade"})       # só o que nenhuma das 17 etapas entregou
        for kind in ("campanha_encerrada", "campanha_aditivo"):
            self.assertIn(kind, fn.TEXT)

    def test_mail_digest_has_the_closing_value(self):
        import social_mail
        cid = self.opened_with()
        marta = self.person("Marta Silva")
        self.follow(cid, marta)
        self.paid(cid)
        self.close_early(cid)
        with self.app.test_request_context():
            db = get_db()
            p = social_mail.prefs(db, marta)
            p["topic_set"] = p["topic_set"] | {"campanhas"}
            items = social_mail.pending_for(db, marta, p, int(time.time()) + 3600)
            self.assertEqual([i["kind"] for i in items], ["campanha_encerrada"])
            self.assertEqual(fn.sentence(items[0]), "A campanha Telhado novo do templo foi encerrada com R$ 50,00.")

    def test_no_inline_handlers(self):
        cid = self.opened_with()
        pages = [self.html(cid, 7), self.html(cid, 2), self.html(cid, 6)]
        self.assertIn('id="encerrar"', pages[0])
        self.amend_post(cid, **self.grow(cid))
        pages.append(self.ana.get(f"/campanhas/{cid}/aditivo").get_data(as_text=True))
        self.amend_post(cid, acao="enviar", **self.grow(cid))
        pages.append(self.ana.get(f"/campanhas/{cid}/aditivo/assinar").get_data(as_text=True))
        self.amend_sign(cid, self.ana, "Ana Maria Souza", CPF)
        self.amend_sign(cid, self.beto, "Beto Lima", CPF_BETO)
        pages.append(self.visitor.get(f"/campanhas/{cid}/mudancas", follow_redirects=True).get_data(as_text=True))
        self.close_early(cid)
        pages.append(self.get(self.visitor, self.page_url(cid))[1])
        pages.append(self.contas(cid))
        pages.append(self.panel(cid))
        for html in pages:
            self.assertIsNone(INLINE.search(html), INLINE.search(html) and INLINE.search(html).group(0))
            self.assertNotIn('<path d="">', html)
