"""Arrecadação, etapa 16: moderação e suspensão.

Ana é a responsável pela página (tesouraria), Beto é da equipe com arrecadação e tesouraria, Caio tem conta (nova) e não é
da equipe; o dono do site é o usuário 1. As contas que denunciam (Dora, Elias, Fábio, Gil) são criadas com 30 dias, cada uma
numa rede. Stripe, e-mail e WhatsApp simulados.
"""
import json
import re
import time
from datetime import timedelta
from unittest.mock import patch

import fund_campaigns as fcamp
import fund_moderation as fm
import fund_notices as fn
import fund_states as fst
from core import get_db
from test_fund_connect import ACCT
from test_fund_refunds import RefundBase

NETS = ("200.10.1.5", "189.20.2.7", "177.30.3.9", "2804:14c:1::1")


class ModBase(RefundBase):
    def setUp(self):
        super().setUp()
        self.notified = []
        self.enterContext(patch("notify.queue", side_effect=lambda db, kind, text: self.notified.append((kind, text)) or True))
        self.people = []
        with self.app.app_context():
            db = get_db()
            with db:
                for n, name in enumerate(("Dora Melo", "Elias Prado", "Fábio Reis", "Gil Torres")):
                    handle = name.split()[0].lower().replace("á", "a")
                    uid = db.execute("""INSERT INTO users(google_sub,email,name,phone_e164,created_at)
                                        VALUES(?,?,?,?,datetime('now','-30 days'))""",
                                     (handle, f"{handle}@example.invalid", name, f"+55119876543{10 + n}")).lastrowid
                    db.execute("INSERT INTO user_profiles(user_id,handle,display_name) VALUES(?,?,?)", (uid, handle, name))
                    self.people.append(uid)

    def report(self, cid, uid, reason="fraude", ip=None, note="", expect=303):
        r = self.client(uid).post(f"/campanhas/{cid}/denunciar", data={"csrf_token": "tok", "reason": reason, "note": note},
                                  headers={"CF-Connecting-IP": ip or NETS[(uid - self.people[0]) % len(NETS)]})
        self.assertEqual(r.status_code, expect)
        return r

    def three(self, cid):
        for uid in self.people[:3]:
            self.report(cid, uid)

    def mod(self, cid, action, client=None, **form):
        return (client or self.owner).post(f"/ademir/arrecadacao/denuncias/{cid}", data={"csrf_token": "tok", "acao": action, **form})

    def bells(self, kind, uid=None):
        sql, args = "SELECT * FROM notifications WHERE kind=?", [kind]
        if uid:
            sql += " AND user_id=?"
            args.append(uid)
        return self.query(sql, tuple(args))

    def bell(self, client):
        r = client.get("/comunidade/avisos/painel")
        self.assertEqual(r.status_code, 200)
        return r.get_data(as_text=True)

    def expired(self, token):
        return self.row(token)["status"] == "expired"


class ReportTest(ModBase):
    def test_three_different_accounts_pause_and_page_stays_up(self):
        cid = self.opened()
        token = self.give(cid)
        self.report(cid, self.people[0])
        self.report(cid, self.people[1], reason="uso")
        self.assertEqual(self.camp(cid)["status"], "aberta")
        self.report(cid, self.people[2], reason="enganoso", note="  Fotos  de outra igreja ")
        row = self.camp(cid)
        self.assertEqual((row["status"], row["pause_kind"]), ("pausada", "denuncias"))
        self.assertTrue(self.expired(token))                                    # a sessão aberta expira na Stripe
        # a página continua no ar, com a frase sem detalhes, e a folha fechada
        html = self.visitor.get(self.page_url(cid)).get_data(as_text=True)
        self.assertIn("Contribuições pausadas enquanto a Bíblia de Bolso confere a campanha.", html)
        self.assertNotIn("pausadas pela igreja", html)
        self.refused(cid, expect=409)
        # aviso à equipe (sino e e-mail) e WhatsApp ao dono do site
        for uid in (2, 3):
            self.assertEqual(len(self.bells("campanha_pausa_auto", uid)), 1)
        self.assertEqual(self.bells("campanha_pausa_auto", 2)[0]["ref2"], fm.PAUSE_CODE["denuncias"])
        self.assertIn("denúncias em análise", self.bell(self.ana))
        self.assertTrue(any(s.startswith("Contribuições pausadas: Telhado") for _, s, _ in self.mails))
        self.assertEqual(len([n for n in self.notified if n[0] == "campanha_pausa_auto"]), 1)
        # a equipe não retoma: o botão some e a ação é recusada
        r = self.ana.post(f"/campanhas/{cid}/estado", data={"csrf_token": "tok", "acao": "retomar"})
        self.assertEqual(r.status_code, 303)
        self.assertEqual(self.camp(cid)["status"], "pausada")
        # o painel da equipe diz o motivo
        panel = self.ana.get(f"/campanhas/{cid}/painel").get_data(as_text=True)
        self.assertIn("foram pausadas sozinhas", panel)
        self.assertIn("Só a Bíblia de Bolso retoma", panel)
        # a fila do dono do site
        fila = self.owner.get("/ademir/arrecadacao/denuncias").get_data(as_text=True)
        self.assertIn("Contribuições pausadas sozinhas.", fila)
        self.assertIn("Fraude ou golpe (1)", fila)
        self.assertIn("Contam para a pausa: 3 de 3", fila)
        detail = self.owner.get(f"/ademir/arrecadacao/denuncias/{cid}").get_data(as_text=True)
        self.assertIn("“Fotos de outra igreja”", detail)
        self.assertNotIn("Dora", detail)                                         # quem denunciou não aparece
        self.assertNotIn("onclick", detail + fila)
        self.assertNotRegex(detail + fila, r"\son[a-z]+=")

    def test_new_accounts_and_same_network_do_not_count(self):
        cid = self.opened()
        self.run_sql("UPDATE users SET created_at=datetime('now','-6 days') WHERE id=4")
        self.report(cid, self.people[0])
        self.report(cid, 4)                                   # Caio: conta de 6 dias, a denúncia fica, mas não conta
        self.report(cid, self.people[1], ip="200.10.1.99")    # mesma rede (/24) que a primeira
        self.assertEqual(self.camp(cid)["status"], "aberta")
        with self.app.test_request_context():
            t = fm.tally(get_db(), cid)
        self.assertEqual((t["n"], t["eligible"], t["nets"]), (3, 2, 1))
        detail = json.loads(self.one("SELECT detail_json FROM fund_audit WHERE action='campanha_denuncia' AND actor_id=4")["detail_json"])
        self.assertFalse(detail["conta"])
        self.assertIn("não conta para a pausa", self.owner.get(f"/ademir/arrecadacao/denuncias/{cid}").get_data(as_text=True))
        self.report(cid, self.people[2])
        self.assertEqual(self.camp(cid)["status"], "aberta")      # 2 redes
        self.report(cid, self.people[3])
        self.assertEqual(self.camp(cid)["status"], "pausada")     # 3 redes
        # o IP não fica guardado
        nets = [r["net"] for r in self.query("SELECT net FROM community_reports WHERE kind='campanha'")]
        self.assertTrue(all(n and "." not in n and ":" not in n for n in nets))

    def test_one_report_per_account_and_team_does_not_report(self):
        cid = self.opened()
        for reason in ("fraude", "outro"):
            r = self.report(cid, self.people[0], reason=reason)
            self.assertEqual(r.headers["Location"], self.page_url(cid) + "#denunciar")
        self.assertEqual(len(self.query("SELECT 1 FROM community_reports WHERE kind='campanha'")), 1)
        self.assertEqual(len(self.query("SELECT 1 FROM fund_audit WHERE action='campanha_denuncia'")), 1)
        self.report(cid, 2)                                    # Ana, a responsável
        self.assertEqual(len(self.query("SELECT 1 FROM community_reports WHERE kind='campanha'")), 1)
        self.report(cid, self.people[1], reason="inventado")
        self.assertEqual(len(self.query("SELECT 1 FROM community_reports WHERE kind='campanha'")), 1)
        # a página mostra os motivos novos
        html = self.client(self.people[1]).get(self.page_url(cid)).get_data(as_text=True)
        for _, text in fm.REASONS:
            self.assertIn(text, html)

    def test_report_goes_to_the_community_queue_too(self):
        cid = self.opened()
        self.report(cid, self.people[0], note="Golpe")
        page = self.owner.get("/ademir/comunidade").get_data(as_text=True)
        self.assertIn("Campanha de arrecadação", page)
        self.assertIn(f'href="/ademir/arrecadacao/denuncias/{cid}"', page)
        self.assertIn("Fraude ou golpe", page)
        # "manter" pela fila da comunidade não fecha a denúncia da campanha
        self.owner.post("/ademir/comunidade", data={"csrf_token": "tok", "action": "manter", "kind": "campanha", "target": str(cid)})
        self.assertEqual(self.one("SELECT resolved FROM community_reports WHERE kind='campanha'")["resolved"], 0)


class DecisionTest(ModBase):
    def test_archive_resumes_and_new_reports_count_again(self):
        cid = self.opened()
        self.three(cid)
        self.assertEqual(self.camp(cid)["status"], "pausada")
        self.assertEqual(self.mod(cid, "arquivar").status_code, 303)
        row = self.camp(cid)
        self.assertEqual((row["status"], row["pause_kind"]), ("aberta", ""))
        self.assertEqual(self.one("SELECT count(*) AS n FROM community_reports WHERE resolved=0")["n"], 0)
        self.assertEqual(self.bells("denuncia_ok"), [])            # arquivar não avisa quem denunciou
        self.assertTrue(any(s.startswith("Contribuições retomadas") for _, s, _ in self.mails))
        self.report(cid, self.people[3])
        self.assertEqual(self.camp(cid)["status"], "aberta")
        history = self.owner.get(f"/ademir/arrecadacao/denuncias/{cid}").get_data(as_text=True)
        self.assertIn("Denúncias arquivadas", history)
        self.assertIn("Pausa automática", history)

    def test_ask_for_a_fix_with_a_deadline(self):
        cid = self.opened()
        self.three(cid)
        r = self.mod(cid, "corrigir", reason="curto", dias="7")
        self.assertEqual(r.status_code, 422)
        self.assertEqual(self.camp(cid)["status"], "pausada")
        self.assertEqual(self.mod(cid, "corrigir", reason="Troque a foto da capa, que é de outra igreja.", dias="7").status_code, 303)
        row = self.camp(cid)
        self.assertEqual((row["status"], row["fix_until"]), ("aberta", (fcamp.today() + timedelta(days=7)).isoformat()))
        panel = self.ana.get(f"/campanhas/{cid}/painel").get_data(as_text=True)
        self.assertIn("pediu uma correção até", panel)
        self.assertTrue(any(s.startswith("Correção pedida na campanha") for _, s, _ in self.mails))
        # prazo vencido: WhatsApp ao dono do site, uma vez
        self.run_sql("UPDATE fund_campaigns SET fix_until=? WHERE id=?", ((fcamp.today() - timedelta(days=1)).isoformat(), cid))
        for _ in range(2):
            self.mtick()
        self.assertEqual(len([n for n in self.notified if n[0] == "campanha_correcao"]), 1)

    def mtick(self):
        with patch("billing._stripe", side_effect=self.stripe), self.app.test_request_context():
            return fm.tick(get_db())

    def test_suspend_expires_sessions_and_shows_only_the_notice(self):
        cid = self.opened()
        token = self.give(cid)
        self.report(cid, self.people[0])
        self.assertEqual(self.mod(cid, "suspender", reason="curto").status_code, 422)
        with patch("billing._stripe", side_effect=self.stripe):
            self.assertEqual(self.mod(cid, "suspender", reason="Fotos copiadas de outra campanha").status_code, 303)
        row = self.camp(cid)
        self.assertEqual((row["status"], row["prev_status"], row["mod_kind"]), ("suspensa", "aberta", "campanha"))
        self.assertTrue(self.expired(token))
        html = self.visitor.get(self.page_url(cid)).get_data(as_text=True)
        self.assertIn("Campanha suspensa pela Bíblia de Bolso", html)
        self.assertNotIn("Fotos copiadas", html)                   # o motivo é da equipe
        self.assertEqual(len(self.bells("campanha_suspensa", 2)), 1)
        self.assertIn("suspendeu a campanha", self.bell(self.ana))
        self.assertEqual(len(self.bells("denuncia_ok", self.people[0])), 1)
        self.assertIn("Motivo: Fotos copiadas de outra campanha.", self.ana.get(f"/campanhas/{cid}/painel").get_data(as_text=True))
        self.assertTrue(any("Motivo: Fotos copiadas" in body for _, s, body in self.mails if s.startswith("Campanha suspensa")))
        self.refused(cid, expect=409)
        # liberar volta ao estado anterior
        self.assertEqual(self.mod(cid, "liberar").status_code, 303)
        self.assertEqual((self.camp(cid)["status"], self.camp(cid)["mod_kind"]), ("aberta", ""))
        self.give(cid)

    def test_withdraw_with_forced_refund_of_every_contribution(self):
        cid = self.opened()
        a, b = self.paid(cid), self.paid(cid, valor="10000")
        self.church_refund(cid, b, valor="30,00")              # a igreja já devolveu uma parte de b
        before = len(self.refund_calls())
        r = self.mod(cid, "retirar", reason="Igreja falsa, confirmada pela Stripe", reembolsar="1", confirmar="")
        self.assertEqual(r.status_code, 422)                    # sem digitar REEMBOLSAR nada muda
        self.assertEqual(self.camp(cid)["status"], "aberta")
        r = self.mod(cid, "retirar", reason="Igreja falsa, confirmada pela Stripe", reembolsar="1", confirmar="reembolsar")
        self.assertEqual(r.status_code, 303)
        row = self.camp(cid)
        self.assertEqual((row["status"], row["mod_kind"]), ("retirada", "retirada"))
        calls = self.refund_calls()[before:]
        self.assertEqual(sorted(int(c["fields"]["amount"]) for c in calls), [5000, 7000])
        self.assertTrue(all(c["account"] == ACCT for c in calls))         # cobrança direta: pela conta da igreja
        adjs = self.query("SELECT * FROM fund_adjustments WHERE kind='refund' AND forced=1")
        self.assertEqual({(x["source"], x["forced"]) for x in adjs}, {("dono", 1)})
        self.assertEqual({self.row(a)["status"], self.row(b)["status"]}, {"refunded"})
        self.assertEqual(self.totals(cid), {"cents": 0, "count": 0})
        # quem contribuiu recebe o aviso; a página some para o público; o recibo continua
        mails = [m for m in self.mails if m[1].startswith("Reembolso da sua contribuição")]
        self.assertTrue(mails)
        self.assertIn("A Bíblia de Bolso retirou do ar a campanha", mails[-1][2])
        self.assertEqual(self.visitor.get(self.page_url(cid)).status_code, 404)
        self.assertEqual(self.visitor.get(f"/contribuicao/{a}/recibo").status_code, 200)
        self.assertEqual(len(self.bells("campanha_retirada", 2)), 1)
        self.assertIn("retirou do ar a campanha", self.bell(self.ana))
        # o agendador não reembolsa de novo
        n = len(self.refund_calls())
        with patch("billing._stripe", side_effect=self.stripe), self.app.test_request_context():
            self.assertEqual(fm.tick(get_db())["reembolsos"], 0)
        self.assertEqual(len(self.refund_calls()), n)

    def test_withdraw_without_refund_and_the_scheduler_finishes_the_rest(self):
        cid = self.opened()
        self.paid(cid)
        self.assertEqual(self.mod(cid, "retirar", reason="Uso político-partidário da campanha").status_code, 303)
        self.assertEqual(self.camp(cid)["status"], "retirada")
        self.assertIsNone(self.camp(cid)["refund_all_at"])
        self.assertEqual(self.refund_calls(), [])
        # outra campanha retirada com reembolso, com o limite da hora em 1: o agendador leva o resto
        cid2 = self.second_open()
        self.paid(cid2), self.paid(cid2)
        with patch.object(fm, "REFUND_NOW", 1):
            self.assertEqual(self.mod(cid2, "retirar", reason="Golpe confirmado pela Stripe", reembolsar="1", confirmar="REEMBOLSAR").status_code, 303)
        self.assertEqual(len(self.refund_calls()), 1)
        with patch("billing._stripe", side_effect=self.stripe), self.app.test_request_context():
            self.assertEqual(fm.tick(get_db())["reembolsos"], 1)
        self.assertEqual(len(self.refund_calls()), 2)

    def second_open(self):
        cid = self.new_draft()
        self.fill_all(cid)
        self.assertEqual(self.send(cid).status_code, 303)
        self.sign_both(cid)
        self.assertEqual(self.camp(cid)["status"], "aberta")
        return cid

    def test_only_the_site_owner_decides(self):
        cid = self.opened()
        self.three(cid)
        for client in (self.ana, self.beto, self.caio):
            self.assertIn(client.get(f"/ademir/arrecadacao/denuncias/{cid}").status_code, (302, 303, 403, 404))
            self.mod(cid, "suspender", client=client, reason="Tentativa de quem não é dono")
        self.assertEqual(self.camp(cid)["status"], "pausada")


class CascadeTest(ModBase):
    def test_church_suspension_cascades_and_reactivation_frees(self):
        cid = self.opened()
        token = self.give(cid)
        with patch("billing._stripe", side_effect=self.stripe):
            self.decide("suspender", reason="Documentos da igreja em análise")
        row = self.camp(cid)
        self.assertEqual((row["status"], row["mod_kind"], row["prev_status"]), ("suspensa", "igreja", "aberta"))
        self.assertTrue(self.expired(token))
        self.assertIn("Documentos da igreja em análise", row["mod_reason"])
        self.assertEqual(len(self.bells("campanha_suspensa", 2)), 1)
        # suspensa pela igreja não se libera sozinha pela fila
        self.assertEqual(self.mod(cid, "liberar").status_code, 422)
        self.decide("reativar")
        self.assertEqual((self.camp(cid)["status"], self.camp(cid)["mod_kind"]), ("aberta", ""))
        self.give(cid)

    def test_campaign_suspended_on_its_own_stays_when_the_church_returns(self):
        cid = self.opened()
        self.assertEqual(self.mod(cid, "suspender", reason="Denúncia grave em análise").status_code, 303)
        self.decide("suspender", reason="Documentos da igreja em análise")
        self.decide("reativar")
        self.assertEqual((self.camp(cid)["status"], self.camp(cid)["mod_kind"]), ("suspensa", "campanha"))


class StripeAndProofsPauseTest(ModBase):
    def test_stripe_pending_pauses_and_comes_back_by_itself(self):
        cid = self.opened()
        token = self.give(cid)
        t = int(time.time())
        with patch("billing._stripe", side_effect=self.stripe):
            self.assertEqual(self.hook("account.updated", self.account_obj(charges=False, past=["external_account"]), created=t + 5), 204)
        row = self.camp(cid)
        self.assertEqual((row["status"], row["pause_kind"]), ("pausada", "stripe"))
        self.assertTrue(self.expired(token))
        self.assertIn("Contribuições pausadas enquanto a igreja resolve um cadastro na Stripe",
                      self.visitor.get(self.page_url(cid)).get_data(as_text=True))
        self.assertEqual(self.bells("campanha_pausa_auto", 2)[0]["ref2"], fm.PAUSE_CODE["stripe"])
        self.assertIn("cadastro da igreja na Stripe", self.bell(self.ana))
        # a equipe não retoma
        self.ana.post(f"/campanhas/{cid}/estado", data={"csrf_token": "tok", "acao": "retomar"})
        self.assertEqual(self.camp(cid)["status"], "pausada")
        self.assertEqual(self.hook("account.updated", self.account_obj(), created=t + 10), 204)
        self.assertEqual((self.camp(cid)["status"], self.camp(cid)["pause_kind"]), ("aberta", ""))

    def test_team_pause_is_not_undone_by_stripe(self):
        cid = self.opened()
        t = int(time.time())
        self.ana.post(f"/campanhas/{cid}/estado", data={"csrf_token": "tok", "acao": "pausar", "reason": "Conferindo"})
        self.hook("account.updated", self.account_obj(charges=False), created=t + 5)
        self.hook("account.updated", self.account_obj(), created=t + 10)
        self.assertEqual((self.camp(cid)["status"], self.camp(cid)["pause_kind"]), ("pausada", ""))

    def test_late_accounts_past_grace_pause_open_campaign(self):
        cid = self.opened()
        with patch("fund_proofs.late_for_group", return_value=[({}, {"past_grace": True})]):
            out = self.mtick()
        self.assertEqual(out["contas"], 1)
        self.assertEqual((self.camp(cid)["status"], self.camp(cid)["pause_kind"]), ("pausada", "contas"))
        self.assertEqual(self.bells("campanha_pausa_auto", 2)[0]["ref2"], fm.PAUSE_CODE["contas"])
        with patch("fund_proofs.late_for_group", return_value=[]):
            self.mtick()
        self.assertEqual((self.camp(cid)["status"], self.camp(cid)["pause_kind"]), ("aberta", ""))

    def mtick(self):
        with patch("billing._stripe", side_effect=self.stripe), self.app.test_request_context():
            return fm.tick(get_db())


class SchedulerCursorTest(ModBase):
    """O agendador chega a todas as campanhas, por mais que haja: o lote continua de onde a rodada anterior parou."""

    def mtick(self):
        with patch("billing._stripe", side_effect=self.stripe), self.app.test_request_context():
            return fm.tick(get_db())

    def pauses(self, cid, action):
        return len(self.query("SELECT 1 FROM fund_audit WHERE campaign_id=? AND action=?", (cid, action)))

    def test_late_accounts_reach_campaigns_past_the_batch(self):
        a, b = self.opened(), DecisionTest.second_open(self)
        self.enterContext(patch.object(fm, "SWEEP_BATCH", 1))
        with patch("fund_proofs.late_for_group", return_value=[({}, {"past_grace": True})]):
            self.assertEqual(self.mtick()["contas"], 1)
            self.assertEqual((self.camp(a)["status"], self.camp(b)["status"]), ("pausada", "aberta"))
            self.assertEqual(self.mtick()["contas"], 1)                  # a pausada continua na seleção, mas b chega
            self.assertEqual(self.camp(b)["pause_kind"], "contas")
            self.assertEqual(self.mtick()["contas"], 0)                  # nada se repete
        for cid in (a, b):
            self.assertEqual(self.pauses(cid, "campanha_pausa_automatica"), 1)
        with patch("fund_proofs.late_for_group", return_value=[]):
            self.assertEqual([self.mtick()["contas"] for _ in range(3)], [1, 1, 0])
        for cid in (a, b):
            self.assertEqual((self.camp(cid)["status"], self.pauses(cid, "campanha_retomada_automatica")), ("aberta", 1))

    def test_forced_refunds_reach_every_withdrawn_campaign(self):
        a = self.opened()
        a1, a2 = self.paid(a), self.paid(a)
        late = self.give(a)                                               # Pix gerado antes da retirada, pago depois
        self.assertEqual(self.cx("checkout.session.completed", self.session(late, paid=False, status="complete")), 204)
        b = DecisionTest.second_open(self)
        b1 = self.paid(b)
        with patch.object(fm, "REFUND_NOW", 0), patch("billing._stripe", side_effect=self.stripe):
            for cid in (a, b):
                self.assertEqual(self.mod(cid, "retirar", reason="Golpe confirmado pela Stripe", reembolsar="1",
                                          confirmar="REEMBOLSAR").status_code, 303)
        self.assertEqual(self.refund_calls(), [])
        self.enterContext(patch.object(fm, "REFUND_CAMPAIGNS", 1))
        self.enterContext(patch.object(fm, "REFUND_BATCH", 1))
        self.assertEqual(self.mtick()["reembolsos"], 1)                   # a, a primeira
        self.assertEqual(self.mtick()["reembolsos"], 1)                   # b, embora a ainda tenha o que reembolsar
        self.assertEqual(self.row(b1)["status"], "refunded")
        self.assertEqual(self.mtick()["reembolsos"], 1)                   # a, a segunda
        self.assertEqual({self.row(t)["status"] for t in (a1, a2)}, {"refunded"})
        n = len(self.refund_calls())
        self.assertEqual(self.mtick()["reembolsos"], 0)                   # terminadas: nada se repete
        self.assertEqual(len(self.refund_calls()), n)
        with self.app.test_request_context():
            self.assertEqual(fm.refund_due(get_db()), [])                 # e não ocupam lugar na seleção
        # o Pix que chega depois da retirada entra de novo na seleção e sai na rodada seguinte
        self.assertEqual(self.cx("checkout.session.async_payment_succeeded", self.session(late)), 204)
        self.assertEqual(self.row(late)["status"], "paid")
        self.assertEqual(self.mtick()["reembolsos"], 1)
        self.assertEqual(self.row(late)["status"], "refunded")
        self.assertEqual(self.mtick()["reembolsos"], 0)
        self.assertEqual(len(self.refund_calls()), n + 1)


class TableTest(ModBase):
    """As transições novas da tabela, como as outras: o caminho certo, quem não pode e o estado errado."""

    def act(self, cid, action, uid, **info):
        with patch("billing._stripe", side_effect=self.stripe):
            return self.apply(cid, action, uid, **info)

    def test_new_transitions_work_and_are_audited(self):
        cid = self.opened()
        self.assertEqual(self.act(cid, "pausa_automatica", None, motivo="stripe", reason="Stripe"), "pausada")
        with self.assertRaises(fst.Refused):                        # a mesma pausa duas vezes
            self.act(cid, "pausa_automatica", None, motivo="stripe")
        self.assertEqual(self.act(cid, "pausa_automatica", None, motivo="denuncias"), "pausada")      # denúncias vencem a pausa da Stripe
        with self.assertRaises(fst.Refused):                        # pausa por denúncias não volta sozinha
            self.act(cid, "retomada_automatica", None, motivo="stripe")
        self.assertEqual(self.act(cid, "retomar_site", 1), "aberta")
        self.assertEqual(self.act(cid, "pausa_automatica", None, motivo="contas"), "pausada")
        self.assertEqual(self.act(cid, "retomada_automatica", None, motivo="contas"), "aberta")
        with self.assertRaises(fst.Refused) as ctx:
            self.act(cid, "suspender", 1, reason="curto")
        self.assertEqual(ctx.exception.code, "condicao")
        self.assertEqual(self.act(cid, "suspender", 1, reason="Motivo longo o bastante"), "suspensa")
        self.assertEqual(self.act(cid, "liberar", 1), "aberta")
        self.assertEqual(self.act(cid, "retirar", 1, reason="Motivo longo o bastante"), "retirada")
        actions = [r["action"] for r in self.query("SELECT action FROM fund_audit WHERE campaign_id=? ORDER BY id", (cid,))]
        for a in ("campanha_pausa_automatica", "campanha_retomada_automatica", "campanha_retomar_site", "campanha_suspender",
                  "campanha_liberar", "campanha_retirar"):
            self.assertIn(a, actions)
        for kind in ("campanha_pausa_auto", "campanha_suspensa", "campanha_retirada"):
            self.assertTrue(self.bells(kind, 2), kind)

    def test_liberar_goes_back_to_where_it_was(self):
        cid = self.opened()
        for before in ("pausada", "encerrada", "agendada", "concluida"):
            with self.subTest(before=before):
                self.run_sql("UPDATE fund_campaigns SET status=?, opens_at=? WHERE id=?", (before, int(time.time()) + 86400, cid))
                self.act(cid, "suspender", 1, reason="Motivo longo o bastante")
                self.assertEqual(self.act(cid, "liberar", 1), before)

    def test_every_new_transition_in_the_table(self):
        new = {"pausa_automatica", "retomada_automatica", "retomar_site", "suspender", "liberar", "retirar"}
        stage16 = {t.action for t in fst.TRANSITIONS if t.stage == 16}
        self.assertEqual(stage16, new)
        for t in fst.TRANSITIONS:
            if t.action in new:
                self.assertIn(t.action, fst.EFFECTS)
                self.assertIn(t.action, fst.GUARDS)
        self.assertEqual(fst.BY_ACTION["retomada_automatica"].who, ("sistema",))
        self.assertEqual(fst.BY_ACTION["retomar_site"].who, ("dono_site",))
        self.assertNotIn("retirada", fst.BY_ACTION["retirar"].sources)


class NoticeTest(ModBase):
    def test_moderation_kinds_left_pending_and_render(self):
        for kind in ("campanha_pausa_auto", "campanha_suspensa", "campanha_retirada"):
            self.assertNotIn(kind, fn.PENDING)
            self.assertIn(kind, fn.TEXT)
        cid = self.opened()
        with self.app.app_context():
            db = get_db()
            with db:
                for code in (None, 1, 2, 3):
                    db.execute("INSERT INTO notifications(user_id,kind,actor_id,ref,ref2,created) VALUES(2,'campanha_pausa_auto',NULL,?,?,1)", (cid, code))
        page = self.ana.get("/comunidade/avisos").get_data(as_text=True)
        for text in ("foram pausadas. O motivo está no painel.", "pausadas: cadastro da igreja na Stripe", "pausadas: denúncias em análise",
                     "pausadas: contas atrasadas"):
            self.assertIn(text, page)
        self.assertIn(f'href="/campanhas/{cid}/painel"', page)
        self.assertNotRegex(page, r"\son[a-z]+=")
