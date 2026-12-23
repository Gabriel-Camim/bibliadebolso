"""Arrecadação, etapa 6: estados da campanha, as duas assinaturas e a fila do site.

Os testes da tabela percorrem fund_states.TRANSITIONS: cada transição permitida funciona e cada uma fora do estado, da
pessoa ou da etapa é recusada. Ana é a responsável pela página (1ª assinatura); Beto é da equipe com arrecadação e tesouraria
(2ª assinatura); Caio não é da equipe; o dono do site é o usuário 1. E-mail e Stripe sempre simulados.
"""
import json
import re
import sqlite3
import time
from html.parser import HTMLParser
from datetime import datetime, timedelta

from werkzeug.datastructures import MultiDict

import fund_campaigns as fcamp
import fund_sign as fs
import fund_states as fst
import fundraising as fr
from core import get_db
from test_fund_campaigns import STORY, WizardBase
from test_fund_sign import CPF

CPF_BETO = "111.444.777-35"


class StatesBase(WizardBase):
    def setUp(self):
        super().setUp()
        with self.app.app_context():
            db = get_db()
            with db:
                db.execute("INSERT INTO users(google_sub,email,name,phone_e164) VALUES('caio','caio@example.invalid','Caio Reis','+5511987654304')")
                db.execute("INSERT INTO user_profiles(user_id,handle,display_name) VALUES(4,'caio','Caio Reis')")
        self.caio = self.client(4)

    # ── atalhos
    def policy(self, **changes):
        with self.app.app_context():
            db = get_db()
            with db:
                fr.save_version(db, {"id": 1}, dict(fr.policy(db), **changes), "Mudança do teste")

    def sent(self, start=None):
        """Igreja pronta, campanha válida e enviada para assinatura."""
        self.ready_church()
        cid = self.new_draft()
        self.fill_all(cid)
        if start:
            end = (fcamp.today() + timedelta(days=40)).isoformat()
            self.assertEqual(self.post(cid, 6, {"start_mode": "data", "starts_on": start.isoformat(), "ends_on": end, "on_goal": "continuar",
                                                "place_mode": "igreja", "talk_on": "1", "announce": "1"}).status_code, 303)
        r = self.send(cid)
        self.assertEqual(r.status_code, 303, r.get_data(as_text=True)[-1500:])
        self.assertEqual(self.camp(cid)["status"], "aguarda_responsavel")
        return cid

    def sign_url(self, cid):
        return f"/campanhas/{cid}/assinar"

    def sign_form(self, html, name, cpf, **over):
        data = {k: re.search(rf'name="{k}" value="([^"]*)"', html).group(1) for k in ("version_id", "doc_sha", "snap_sha", "revisao")}
        data.update(csrf_token="tok", full_name=name, cpf=cpf, role="presidente", role_other="", representation="estatuto", concordo="1",
                    typed_name=name.lower(), code="")
        data.update(over)
        pairs = MultiDict([(k, v) for k, v in data.items() if v is not None])
        for i in range(4):
            pairs.add("agreed", str(i))
        return pairs

    def sign(self, cid, client, name, cpf, expect=303):
        html = client.get(self.sign_url(cid)).get_data(as_text=True)
        self.assertEqual(client.post(self.sign_url(cid), data=self.sign_form(html, name, cpf, acao="codigo")).status_code, 303)
        r = client.post(self.sign_url(cid), data=self.sign_form(html, name, cpf, acao="assinar", code=self.last_code()))
        self.assertEqual(r.status_code, expect, r.get_data(as_text=True)[-3000:])
        return r

    def sign_both(self, cid):
        self.sign(cid, self.ana, "Ana Maria Souza", CPF)
        self.assertEqual(self.camp(cid)["status"], "aguarda_tesouraria")
        self.sign(cid, self.beto, "Beto Lima", CPF_BETO)

    def frozen(self, cid, n=None):
        n = n or self.camp(cid)["revision"]
        return self.one("SELECT * FROM fund_revisions WHERE campaign_id=? AND revision=?", (cid, n))

    def judge(self, cid, action, reason="", visto=None, client=None):
        """A decisão do dono do site na fila."""
        data = {"csrf_token": "tok", "acao": action, "visto": str(visto if visto is not None else self.camp(cid)["revision"]), "reason": reason}
        return (client or self.owner).post(f"/ademir/arrecadacao/fila/{cid}", data=data)

    def user(self, uid):
        return dict(self.one("SELECT * FROM users WHERE id=?", (uid,)))

    def apply(self, cid, action, uid, **info):
        with self.app.test_request_context():
            return fst.apply(get_db(), cid, action, self.user(uid) if uid else None, **info)

    def tick(self, now=None):
        with self.app.test_request_context():
            return fst.tick(get_db(), now=now)

    def subjects(self):
        return [(to, subject) for to, subject, _ in self.mails]


# Quem pode fazer cada papel da tabela, e quem não pode.
ACTOR = {"equipe": 2, "responsavel": 2, "tesouraria": 3, "assina": 2, "dono_site": 1, "sistema": None}
OUTSIDER = {"equipe": 4, "responsavel": 3, "tesouraria": 2, "assina": 4, "dono_site": 2, "sistema": 2}


class TableTest(StatesBase):
    def test_table_is_complete(self):
        for t in fst.TRANSITIONS:
            for s in t.sources:
                self.assertIn(s, fst.STATES, t.action)
            self.assertTrue(t.to == "*" or t.to in fst.STATES, t.action)
            for who in t.who:
                self.assertIn(who, ACTOR, t.action)
            if t.stage in fst.READY_STAGES:
                self.assertIn(t.action, fst.EFFECTS, t.action)
            else:
                self.assertGreater(t.stage, fst.NOW_STAGE)
        for state in ("suspensa", "retirada", "cancelada", "concluida", "encerrada", "pausada", "agendada", "em_analise"):
            self.assertIn(state, fst.STATES)

    def test_every_transition_refused_outside_its_states(self):
        cid = self.sent()
        for t in fst.TRANSITIONS:
            if t.stage not in fst.READY_STAGES:
                continue
            for state in fst.STATES:
                if state in t.sources:
                    continue
                with self.subTest(action=t.action, state=state):
                    self.run_sql("UPDATE fund_campaigns SET status=? WHERE id=?", (state, cid))
                    with self.assertRaises(fst.Refused) as ctx:
                        self.apply(cid, t.action, ACTOR[t.who[0]])
                    self.assertEqual(ctx.exception.code, "estado")
                    self.assertEqual(self.camp(cid)["status"], state)

    def test_every_transition_refused_for_the_wrong_person(self):
        cid = self.sent()
        for t in fst.TRANSITIONS:
            if t.stage not in fst.READY_STAGES:
                continue
            outsiders = {OUTSIDER[w] for w in t.who} - {ACTOR[w] for w in t.who}
            for uid in outsiders:
                with self.subTest(action=t.action, user=uid):
                    self.run_sql("UPDATE fund_campaigns SET status=? WHERE id=?", (t.sources[0], cid))
                    with self.assertRaises(fst.Refused) as ctx:
                        self.apply(cid, t.action, uid)
                    self.assertEqual(ctx.exception.code, "quem")
                    self.assertEqual(self.camp(cid)["status"], t.sources[0])
        # O dono do site não age como equipe da igreja, nem o sistema faz o que é de pessoa
        self.run_sql("UPDATE fund_campaigns SET status='aguarda_responsavel' WHERE id=?", (cid,))
        with self.assertRaises(fst.Refused):
            self.apply(cid, "cancelar", 1)
        with self.assertRaises(fst.Refused):
            self.apply(cid, "cancelar", None)

    def test_future_transitions_are_listed_but_refused(self):
        cid = self.sent()
        future = [t for t in fst.TRANSITIONS if t.stage not in fst.READY_STAGES]
        self.assertEqual({t.action for t in future}, set())       # a etapa 17 ligou o encerramento: nenhuma ação fica para depois
        self.assertIn(17, fst.READY_STAGES)
        for t in future:
            self.run_sql("UPDATE fund_campaigns SET status=? WHERE id=?", (t.sources[0], cid))
            with self.assertRaises(fst.Refused) as ctx:
                self.apply(cid, t.action, ACTOR[t.who[0]])
            self.assertEqual(ctx.exception.code, "futura")
            self.assertIn(f"etapa {t.stage}", ctx.exception.text)

    def test_every_allowed_transition_works(self):
        """O caminho inteiro pela tabela: enviar, assinar, confirmar, aprovar, abrir, pausar, retomar."""
        cid = self.sent()
        self.sign(cid, self.ana, "Ana Maria Souza", CPF)
        self.assertEqual(self.camp(cid)["status"], "aguarda_tesouraria")
        self.sign(cid, self.beto, "Beto Lima", CPF_BETO)
        self.assertEqual(self.camp(cid)["status"], "em_analise")
        self.assertEqual(self.judge(cid, "aprovar").status_code, 303)
        row = self.camp(cid)
        self.assertEqual(row["status"], "aberta")                  # começa "assim que aprovada": agendada e aberta na hora
        self.assertIsNotNone(row["published_at"])
        r = self.ana.post(f"/campanhas/{cid}/estado", data={"csrf_token": "tok", "acao": "pausar", "reason": "Conferindo os orçamentos"})
        self.assertEqual(r.status_code, 303)
        self.assertEqual((self.camp(cid)["status"], self.camp(cid)["pause_reason"]), ("pausada", "Conferindo os orçamentos"))
        self.assertEqual(self.ana.post(f"/campanhas/{cid}/estado", data={"csrf_token": "tok", "acao": "retomar"}).status_code, 303)
        self.assertEqual(self.camp(cid)["status"], "aberta")
        actions = [r["action"] for r in self.query("SELECT action FROM fund_audit WHERE campaign_id=? AND action LIKE 'campanha_%' ORDER BY id", (cid,))]
        for a in ("campanha_enviar", "campanha_assinar_responsavel", "campanha_assinar_tesouraria", "campanha_aprovar", "campanha_abrir",
                  "campanha_pausar", "campanha_retomar"):
            self.assertIn(a, actions)
        detail = json.loads(self.one("SELECT detail_json FROM fund_audit WHERE campaign_id=? AND action='campanha_aprovar'", (cid,))["detail_json"])
        self.assertEqual((detail["de"], detail["para"]), ("em_analise", "agendada"))

    def test_back_to_draft_and_cancel_work(self):
        cid = self.sent()
        self.assertEqual(self.beto.post(f"/campanhas/{cid}/estado", data={"csrf_token": "tok", "acao": "voltar_rascunho"}).status_code, 303)
        self.assertEqual(self.camp(cid)["status"], "rascunho")
        self.assertEqual(self.frozen(cid)["status"], "invalidada")
        self.assertEqual(self.send(cid).status_code, 303)
        self.assertEqual(self.camp(cid)["revision"], 2)
        self.assertEqual(self.ana.post(f"/campanhas/{cid}/estado", data={"csrf_token": "tok", "acao": "cancelar"}).status_code, 303)
        self.assertEqual(self.camp(cid)["status"], "cancelada")
        self.assertEqual(self.frozen(cid)["status"], "cancelada")
        # Cancelada não volta, e o rascunho cancelado não se apaga
        self.assertEqual(self.ana.post(f"/campanhas/{cid}/estado", data={"csrf_token": "tok", "acao": "cancelar"}).status_code, 303)
        self.assertEqual(self.ana.post(f"/campanhas/{cid}/apagar", data={"csrf_token": "tok"}).status_code, 409)
        self.assertEqual(self.post(cid, 2, {"title": "De novo"}).status_code, 409)

    def test_two_sends_at_once_only_one_passes(self):
        self.ready_church()
        cid = self.new_draft()
        self.fill_all(cid)
        rev = self.rev(cid)
        first = self.ana.post(f"/campanhas/{cid}/enviar", data={"csrf_token": "tok", "rev": rev})
        second = self.beto.post(f"/campanhas/{cid}/enviar", data={"csrf_token": "tok", "rev": rev})
        self.assertEqual(first.status_code, 303)
        self.assertEqual(second.status_code, 409)
        self.assertEqual(len(self.query("SELECT 1 FROM fund_revisions WHERE campaign_id=?", (cid,))), 1)


class FreezeTest(StatesBase):
    def test_send_freezes_policy_fee_snapshot_and_terms(self):
        cid = self.sent()
        row, rev = self.camp(cid), self.frozen(cid)
        pol_v = self.one("SELECT max(id) AS n FROM fund_policy_versions")["n"]
        self.assertEqual((row["revision"], row["fee_bps"], row["policy_version_id"]), (1, 250, pol_v))
        self.assertEqual((rev["fee_bps"], rev["cosigner"], rev["review"], rev["status"]), (250, 1, 1, "enviada"))
        snap = json.loads(rev["snapshot_json"])
        self.assertEqual(snap["campanha"]["meta_centavos"], 4_200_000)
        self.assertEqual([i["valor_centavos"] for i in snap["campanha"]["itens"]], [2_400_000, 1_250_000, 550_000])
        self.assertEqual(snap["campanha"]["sobra"], "Pintura do salão de entrada")
        self.assertEqual(snap["politica"]["taxa_bps"], 250)
        self.assertTrue(snap["regras"]["segunda_assinatura"] and snap["regras"]["analise"])
        self.assertEqual(rev["snapshot_sha256"], fs.sha256_json(snap))
        for piece in ("Igreja Evangélica Esperança de Campinas, CNPJ 11.222.333/0001-81", "Telhado novo do templo", "R$ 42.000,00",
                      "1) Telhas e estrutura de madeira, R$ 24.000,00", "pintura do salão de entrada", "2,50%", "Versão 1.0"):
            self.assertIn(piece, rev["doc_text"])
        self.assertEqual(rev["doc_sha256"], fs.sha256_text(rev["doc_text"]))
        # A tela de assinatura mostra o resumo como na maquete
        page = self.ana.get(self.sign_url(cid)).get_data(as_text=True)
        self.assertIn("Você assina em nome da Igreja Evangélica Esperança de Campinas, que recebe o dinheiro na conta dela na Stripe.", page)
        self.assertIn("A meta é R$ 42.000 em 3 itens: telhas e estrutura de madeira (R$ 24.000), mão de obra (R$ 12.500), calhas, rufos e forro (R$ 5.500).", page)
        self.assertIn("Se sobrar, o dinheiro vai para pintura do salão de entrada. Se faltar, vai para os itens na ordem, telhas e estrutura de madeira primeiro.", page)
        self.assertIn("A taxa do site fica em 2,50% até o fim da campanha.", page)

    def test_frozen_snapshot_and_fee_do_not_follow_a_new_policy_or_term(self):
        cid = self.sent()
        before = self.frozen(cid)
        self.policy(fee_bps=400, cosigner="acima", cosigner_above_cents=10_000_000, review="nenhuma")
        with self.app.app_context():        # termo novo publicado no meio da assinatura
            db = get_db()
            vid, _ = fs.save_draft(db, {"id": 1}, "campanha", "1.1", fs.DEFAULT_BODY["campanha"] + "\nCláusula nova.", fs.DEFAULT_COMMITMENTS["campanha"], "")
            self.assertEqual(fs.publish(db, {"id": 1}, vid, "sem revisão", "2026-12-20", False, True), {})
        page = self.beto.get(self.sign_url(cid)).get_data(as_text=True)
        self.assertIn("2,50%", page)
        self.sign(cid, self.ana, "Ana Maria Souza", CPF)
        page = self.beto.get(self.sign_url(cid)).get_data(as_text=True)
        self.assertIn("Como Ana assinou a 1.0, você confirma a 1.0", page)
        self.sign(cid, self.beto, "Beto Lima", CPF_BETO)
        after, row = self.frozen(cid), self.camp(cid)
        for col in ("snapshot_json", "doc_text", "fee_bps", "policy_version_id", "contract_version_id", "cosigner", "review"):
            self.assertEqual(after[col], before[col], col)
        self.assertEqual((row["fee_bps"], row["status"]), (250, "em_analise"))       # a política antiga pedia 2ª assinatura e análise
        sigs = self.query("SELECT * FROM fund_signatures WHERE kind='campanha' AND campaign_id=?", (cid,))
        self.assertEqual({s["doc_sha256"] for s in sigs}, {before["doc_sha256"]})
        self.assertEqual({s["contract_number"] for s in sigs}, {"1.0"})
        # A revisão congelada não muda nem some, nem direto no banco
        with self.assertRaises(sqlite3.DatabaseError):
            self.run_sql("UPDATE fund_revisions SET fee_bps=100 WHERE campaign_id=?", (cid,))
        with self.assertRaises(sqlite3.DatabaseError):
            self.run_sql("DELETE FROM fund_revisions WHERE campaign_id=?", (cid,))

    def test_category_fee_is_the_one_frozen(self):
        self.policy(categories=dict(fr.defaults()["categories"], obra={"on": True, "fee_bps": 180}))
        cid = self.sent()
        self.assertEqual((self.camp(cid)["fee_bps"], self.frozen(cid)["fee_bps"]), (180, 180))
        self.assertIn("1,80%", self.frozen(cid)["doc_text"])

    def test_review_and_cosigner_follow_the_policy(self):
        # Segunda assinatura só acima de R$ 50.000 e análise só da primeira campanha (esta é a primeira)
        self.policy(cosigner="acima", cosigner_above_cents=5_000_000, review="casos", review_first=True)
        cid = self.sent()
        self.assertEqual((self.frozen(cid)["cosigner"], self.frozen(cid)["review"]), (0, 1))
        self.assertEqual(json.loads(self.frozen(cid)["review_reasons"]), ["É a primeira campanha da igreja."])
        self.sign(cid, self.ana, "Ana Maria Souza", CPF)
        self.assertEqual(self.camp(cid)["status"], "em_analise")

    def test_no_review_goes_straight_to_scheduled_and_opens(self):
        self.policy(review="nenhuma")
        cid = self.sent()
        self.sign_both(cid)
        row = self.camp(cid)
        self.assertEqual(row["status"], "aberta")
        self.assertIn(("ana@example.invalid", "A campanha Telhado novo do templo abriu"), self.subjects())


    # ── corrida entre a conferência e o congelamento (outra pessoa grava o rascunho no mesmo instante)
    def _racing_guard(self, action, write):
        """Troca a conferência de `action` por uma que, logo depois de conferir, tenta gravar por outra conexão."""
        real, seen = fst.GUARDS[action], []

        def racing(db, camp, g, actor, info):
            out = real(db, camp, g, actor, info)
            if not seen:
                con = sqlite3.connect(self.app.config["DATABASE"], timeout=0)
                try:
                    with con:
                        write(con)
                    seen.append("gravou")
                except sqlite3.OperationalError:
                    seen.append("esperou a trava")
                finally:
                    con.close()
            return out
        return racing, seen

    def test_save_racing_the_send_cannot_slip_between_check_and_freeze(self):
        """A gravação concorrente espera a trava do envio: o que é congelado é exatamente o que está no banco."""
        from unittest.mock import patch
        self.ready_church()
        cid = self.new_draft()
        self.fill_all(cid)
        end = (fcamp.today() + timedelta(days=90)).isoformat()
        racing, seen = self._racing_guard("enviar", lambda con: con.execute(
            "UPDATE fund_campaigns SET goal_cents=5000000, ends_on=?, edit_rev=edit_rev+1 WHERE id=? AND status='rascunho'", (end, cid)))
        with patch.dict(fst.GUARDS, {"enviar": racing}):
            self.assertEqual(self.send(cid).status_code, 303)
        self.assertEqual(seen, ["esperou a trava"])
        row = self.camp(cid)
        snap = json.loads(self.frozen(cid)["snapshot_json"])["campanha"]
        self.assertEqual(row["status"], "aguarda_responsavel")
        self.assertEqual((snap["meta_centavos"], snap["fim"]), (row["goal_cents"], row["ends_on"]))
        self.assertEqual(row["goal_cents"], 4_200_000)
        with self.app.app_context():
            db = get_db()
            camp = fcamp.campaign(db, cid)
            self.assertFalse(fst.changed(db, camp, fst.current_revision(db, camp)))

    def test_write_that_slips_past_the_check_refuses_the_send(self):
        """Se uma gravação chegasse entre a conferência e a troca de estado, a troca exige o edit_rev lido e recusa o envio."""
        from unittest.mock import patch
        self.ready_church()
        cid = self.new_draft()
        self.fill_all(cid)
        before = self.camp(cid)
        real = fst.GUARDS["enviar"]

        def slipped(db, camp, g, actor, info):     # a mesma conexão grava: nenhuma trava a separa da conferência
            out = real(db, camp, g, actor, info)
            db.execute("UPDATE fund_campaigns SET goal_cents=5000000, edit_rev=edit_rev+1 WHERE id=?", (cid,))
            return out

        with patch.dict(fst.GUARDS, {"enviar": slipped}):
            r = self.send(cid)
        self.assertEqual(r.status_code, 303)
        self.assertIn("Outra pessoa mudou a campanha no mesmo instante", self.html(cid, 7))
        row = self.camp(cid)
        self.assertEqual((row["status"], row["revision"], row["edit_rev"], row["goal_cents"]), ("rascunho", 0, before["edit_rev"], 4_200_000))
        self.assertIsNone(self.one("SELECT * FROM fund_revisions WHERE campaign_id=?", (cid,)))

    def test_signature_racing_a_content_change_does_not_count(self):
        """O conteúdo muda (fora do assistente) entre a conferência da tela e a assinatura: sob a trava, a assinatura não vale."""
        from unittest.mock import patch
        cid = self.sent()
        real = fs.sign

        def late(db, *a, **kw):
            row = real(db, *a, **kw)
            con = sqlite3.connect(self.app.config["DATABASE"], timeout=0)
            with con:
                con.execute("UPDATE fund_campaigns SET summary=? WHERE id=?", ("Outro resumo, que ninguém assinou, para a campanha.", cid))
            con.close()
            return row

        with patch.object(fs, "sign", late):
            r = self.sign(cid, self.ana, "Ana Maria Souza", CPF)
        self.assertIn("/assinaturas/", r.headers["Location"])
        self.assertEqual(self.camp(cid)["status"], "aguarda_responsavel")
        self.assertIsNone(self.frozen(cid)["sig1_id"])

    def test_approval_refuses_content_that_is_not_the_signed_one(self):
        cid = self.sent()
        self.sign_both(cid)
        self.assertEqual(self.camp(cid)["status"], "em_analise")
        self.run_sql("UPDATE fund_campaigns SET summary=? WHERE id=?", ("Outro resumo, que ninguém assinou, para a campanha.", cid))
        with self.assertRaises(fst.Refused) as no:
            self.apply(cid, "aprovar", 1, revision=self.camp(cid)["revision"])
        self.assertIn("não é mais o que foi assinado", no.exception.text)
        self.assertEqual(self.camp(cid)["status"], "em_analise")


class SignTest(StatesBase):
    def test_signers_and_mails(self):
        cid = self.sent()
        self.assertIn(("ana@example.invalid", "Assine o termo da campanha Telhado novo do templo"), self.subjects())
        # Antes da vez dele, Beto só lê; Caio nem abre
        page = self.beto.get(self.sign_url(cid)).get_data(as_text=True)
        self.assertIn("Aguardando a assinatura do responsável", page)
        self.assertNotIn('name="typed_name"', page)
        self.assertEqual(self.caio.get(self.sign_url(cid)).status_code, 404)
        self.assertEqual(self.beto.post(self.sign_url(cid), data={"csrf_token": "tok", "acao": "codigo"}).status_code, 403)
        self.sign(cid, self.ana, "Ana Maria Souza", CPF)
        self.assertIn(("beto@example.invalid", "Confirme o termo da campanha Telhado novo do templo"), self.subjects())
        page = self.beto.get(self.sign_url(cid)).get_data(as_text=True)
        self.assertIn("Ana Maria Souza</b> assinou em", page)
        self.assertIn("Confirmar e assinar como tesouraria", page)
        self.sign(cid, self.beto, "Beto Lima", CPF_BETO)
        rev = self.frozen(cid)
        sigs = self.query("SELECT * FROM fund_signatures WHERE kind='campanha' AND campaign_id=? ORDER BY n", (cid,))
        self.assertEqual([s["user_id"] for s in sigs], [2, 3])
        self.assertEqual((rev["sig1_id"], rev["sig2_id"], rev["status"]), (sigs[0]["id"], sigs[1]["id"], "assinada"))
        self.assertTrue(all(s["revision"] == 1 and s["snapshot_sha256"] == rev["snapshot_sha256"] for s in sigs))
        with self.app.app_context():
            self.assertTrue(fs.verify_chain(get_db())["ok"])
            summary = fs.public_summary(get_db(), sigs[1]["verify_code"])
        self.assertEqual(summary["title"], "Termo da campanha Telhado novo do templo")
        self.assertIn("Ana S., presidente", summary["people_text"])
        self.assertIn("Beto L., presidente", summary["people_text"])
        self.assertIn(("beto@example.invalid", "Comprovante: Termo da campanha Telhado novo do templo"), self.subjects())

    def test_same_person_cannot_sign_both(self):
        cid = self.sent()
        self.sign(cid, self.ana, "Ana Maria Souza", CPF)
        page = self.ana.get(self.sign_url(cid)).get_data(as_text=True)
        self.assertIn("Mesma pessoa nas duas assinaturas", page)
        self.assertNotIn('name="typed_name"', page)
        self.assertEqual(self.ana.post(self.sign_url(cid), data={"csrf_token": "tok", "acao": "codigo"}).status_code, 403)
        # Nem pela regra (a Ana é responsável, não segunda chave), nem pelo serviço de assinatura (forbid_users)
        sig = dict(self.one("SELECT * FROM fund_signatures WHERE kind='campanha' AND campaign_id=?", (cid,)))
        with self.assertRaises(fst.Refused) as ctx:
            self.apply(cid, "assinar_tesouraria", 2, signature=sig)
        self.assertEqual(ctx.exception.code, "quem")
        # Ana também com Tesouraria na equipe não vira segunda chave: a dona da página nunca confirma
        rid = self.one("SELECT id FROM staff_roles WHERE group_id=? AND name='Tesouraria teste'", (self.gid,))["id"]
        self.run_sql("INSERT INTO staff_members(group_id,user_id,role_id,status,invited_by,created) VALUES(?,2,?,'ativo',2,0)", (self.gid, rid))
        with self.app.test_request_context():
            g = get_db().execute("SELECT * FROM groups WHERE id=?", (self.gid,)).fetchone()
            self.assertFalse(fst.is_cosigner(get_db(), g, self.user(2)))
            with self.assertRaises(fs.SignError) as err:
                rev = fst.current_revision(get_db(), fcamp.campaign(get_db(), cid))
                fs.sign(get_db(), self.user(2), kind="campanha", version_row=fs.version(get_db(), rev["contract_version_id"]), doc_text=rev["doc_text"],
                        snapshot=rev["snapshot"], target=f"campanha:{cid}:1", signer={}, code="000000", shown={}, auth={"at": int(time.time()), "via": "google"},
                        concordo_text="", forbid_users=[2])
            self.assertEqual(err.exception.code, "mesma_pessoa")
        self.assertEqual(self.camp(cid)["status"], "aguarda_tesouraria")

    def test_cosigner_needs_an_older_account(self):
        self.ready_church()
        self.run_sql("UPDATE users SET created_at=datetime('now','-5 days') WHERE id=3")
        cid = self.new_draft()
        self.fill_all(cid)
        self.send(cid)
        self.assertEqual(self.camp(cid)["status"], "rascunho")
        self.assertIn("Ninguém da equipe pode fazer a segunda assinatura", self.html(cid, 7))
        self.run_sql("UPDATE users SET created_at=datetime('now','-31 days') WHERE id=3")
        self.send(cid)
        self.assertEqual(self.camp(cid)["status"], "aguarda_responsavel")

    def test_change_after_first_signature_invalidates_the_send(self):
        cid = self.sent()
        self.sign(cid, self.ana, "Ana Maria Souza", CPF)
        html = self.beto.get(self.sign_url(cid)).get_data(as_text=True)          # Beto abriu a tela para confirmar
        page = self.html(cid, 5, client=self.beto)
        self.assertIn("Mudar meta, plano, prazo, textos ou fotos desfaz o envio", page)
        self.mails.clear()
        r = self.post(cid, 5, self.plan(items=(("Telhas e estrutura de madeira", "25.000,00"), ("Mão de obra", "11.500,00"),
                                                ("Calhas, rufos e forro", "5.500,00"))), client=self.beto)
        self.assertEqual(r.status_code, 303)
        row, rev = self.camp(cid), self.frozen(cid, 1)
        self.assertEqual(row["status"], "rascunho")
        self.assertEqual(rev["status"], "invalidada")
        self.assertIn("Beto Lima alterou a etapa plano de uso e meta", rev["close_reason"])
        # A assinatura da Ana fica no registro, mas não vale mais
        self.assertEqual(len(self.query("SELECT 1 FROM fund_signatures WHERE kind='campanha' AND campaign_id=?", (cid,))), 1)
        self.assertIn(("ana@example.invalid", "A campanha Telhado novo do templo mudou depois da sua assinatura"), self.subjects())
        # A confirmação na tela antiga não vale
        r = self.beto.post(self.sign_url(cid), data=self.sign_form(html, "Beto Lima", CPF_BETO, acao="assinar", code="123456"))
        self.assertEqual(r.status_code, 409)
        self.assertIn("O termo mudou enquanto você lia", r.get_data(as_text=True))
        self.assertEqual(len(self.query("SELECT 1 FROM fund_signatures WHERE kind='campanha' AND campaign_id=?", (cid,))), 1)
        # Enviada de novo, a revisão 2 pede as duas assinaturas outra vez
        self.assertIn("O envio foi desfeito em", self.html(cid, 7))
        self.assertEqual(self.send(cid).status_code, 303)
        self.assertEqual((self.camp(cid)["status"], self.camp(cid)["revision"]), ("aguarda_responsavel", 2))
        self.assertIsNone(self.frozen(cid, 2)["sig1_id"])
        self.sign_both(cid)
        self.assertEqual(self.camp(cid)["status"], "em_analise")
        with self.app.app_context():
            self.assertTrue(fs.verify_chain(get_db())["ok"])

    def test_saving_without_changes_keeps_the_send(self):
        cid = self.sent()
        self.assertEqual(self.post(cid, 2, {"title": "Telhado novo do templo", "category": "obra",
                                            "summary": "A chuva de outubro abriu goteiras sobre a nave. Vamos trocar as telhas."}).status_code, 303)
        self.assertEqual(self.camp(cid)["status"], "aguarda_responsavel")
        self.post(cid, 4, {"story": STORY + " Obrigado."})
        self.assertEqual(self.camp(cid)["status"], "rascunho")

    def test_change_outside_the_wizard_is_caught_when_signing(self):
        cid = self.sent()
        html = self.ana.get(self.sign_url(cid)).get_data(as_text=True)
        self.run_sql("UPDATE fund_campaigns SET goal_cents=5000000 WHERE id=?", (cid,))
        self.assertEqual(self.ana.post(self.sign_url(cid), data=self.sign_form(html, "Ana Maria Souza", CPF, acao="codigo")).status_code, 303)
        r = self.ana.post(self.sign_url(cid), data=self.sign_form(html, "Ana Maria Souza", CPF, acao="assinar", code=self.last_code()))
        self.assertEqual(r.status_code, 409)
        self.assertEqual(self.camp(cid)["status"], "rascunho")
        self.assertIsNone(self.one("SELECT 1 FROM fund_signatures WHERE kind='campanha'"))

    def test_after_signatures_the_wizard_only_shows(self):
        cid = self.sent()
        self.sign_both(cid)
        page = self.html(cid, 5)
        self.assertIn("só mudam por aditivo", page)
        self.assertIn('class="fw-lock" disabled', page)
        self.assertEqual(self.post(cid, 5, self.plan(goal="50.000,00")).status_code, 409)
        self.assertEqual(self.camp(cid)["goal_cents"], 4_200_000)

    def test_last_signature_during_an_edit_refuses_the_edit(self):
        """A edição leu a campanha aguardando a tesouraria; a confirmação termina antes de a etapa gravar: nada é gravado."""
        from unittest.mock import patch
        cid = self.sent()
        self.sign(cid, self.ana, "Ana Maria Souza", CPF)
        before = self.camp(cid)
        real = fcamp.save_step

        def late(*args, **kw):          # a confirmação do Beto chega entre a leitura da campanha e a gravação
            self.sign(cid, self.beto, "Beto Lima", CPF_BETO)
            return real(*args, **kw)

        with patch.object(fcamp, "save_step", late):
            r = self.post(cid, 5, self.plan(goal="50.000,00", items=(("Telhas e estrutura de madeira", "32.000,00"), ("Mão de obra", "12.500,00"),
                                                                     ("Calhas, rufos e forro", "5.500,00"))), client=self.ana)
        self.assertEqual(r.status_code, 303)
        self.assertTrue(r.headers["Location"].endswith(f"/campanhas/{cid}/criar/7#estado"))
        row = self.camp(cid)
        self.assertEqual(row["status"], "em_analise")
        self.assertEqual((row["goal_cents"], row["edit_rev"]), (4_200_000, before["edit_rev"]))
        self.assertEqual([r["planned_cents"] for r in self.query("SELECT planned_cents FROM fund_plan_items WHERE campaign_id=? ORDER BY position", (cid,))],
                         [2_400_000, 1_250_000, 550_000])
        self.assertEqual(self.frozen(cid, 1)["status"], "assinada")
        with self.app.app_context():
            db = get_db()
            camp = fcamp.campaign(db, cid)
            self.assertFalse(fst.changed(db, camp, fst.current_revision(db, camp)))
        self.assertIn("As assinaturas terminaram enquanto você editava", self.html(cid, 7))

    def test_edit_and_undo_of_the_send_are_one_write(self):
        """O envio desfeito vai na mesma transação do conteúdo: se a troca de estado falha, o conteúdo também não grava."""
        from unittest.mock import patch
        cid = self.sent()
        real = fst._transition

        def broken(db, camp, g, action, *a, **kw):
            if action == "voltar_rascunho":
                raise RuntimeError("falhou no meio")
            return real(db, camp, g, action, *a, **kw)

        with patch.object(fst, "_transition", broken), self.assertRaises(RuntimeError):
            self.post(cid, 4, {"story": STORY + " Obrigado."})
        row = self.camp(cid)
        self.assertEqual(row["status"], "aguarda_responsavel")
        self.assertEqual(row["story"], STORY)
        self.assertEqual(self.post(cid, 4, {"story": STORY + " Obrigado."}).status_code, 303)
        self.assertEqual((self.camp(cid)["status"], self.camp(cid)["story"]), ("rascunho", STORY + " Obrigado."))

    def test_signing_pages_have_no_inline_handlers(self):
        cid = self.sent()
        for client, url in ((self.ana, self.sign_url(cid)), (self.ana, f"/campanhas/{cid}/criar/7"), (self.owner, "/ademir/arrecadacao/fila")):
            html = client.get(url).get_data(as_text=True)
            self.assertIsNone(re.search(r"\son[a-z]+=", html), url)


class _Forms(HTMLParser):
    """Formulários da página: aninhamento, se ficam dentro de fieldset desabilitado e os botões e campos de cada um."""
    def __init__(self):
        super().__init__()
        self.stack, self.forms, self.nested = [], [], False

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "form":
            if any(t == "form" for t, _ in self.stack):
                self.nested = True
            info = {"attrs": a, "in_disabled": any(t == "fieldset" and "disabled" in x for t, x in self.stack), "buttons": [], "inputs": {}}
            self.forms.append(info)
            self.stack.append(("form", info))
        elif tag == "fieldset":
            self.stack.append(("fieldset", a))
        elif tag in ("button", "input"):
            owner = next((x for t, x in reversed(self.stack) if t == "form"), None)
            disabled = any(t == "fieldset" and "disabled" in x for t, x in self.stack)
            if owner is not None and tag == "button":
                owner["buttons"].append((a.get("name"), a.get("value"), a.get("formaction"), disabled))
            elif owner is not None and a.get("type") in ("hidden", "text"):
                owner["inputs"][a.get("name")] = a.get("value") or ""

    def handle_endtag(self, tag):
        if tag in ("form", "fieldset"):
            for i in range(len(self.stack) - 1, -1, -1):
                if self.stack[i][0] == tag:
                    del self.stack[i:]
                    break


class ReviewPanelTest(StatesBase):
    """Etapa 7: o painel de estado tem formulário próprio, fora do formulário do assistente e do fieldset travado."""
    def forms(self, cid):
        parser = _Forms()
        parser.feed(self.html(cid, 7))
        return parser

    def state_form(self, parser, cid):
        """O formulário das ações do estado. Encerrar antes do prazo (etapa 17) tem formulário próprio, com o motivo."""
        found = [f for f in parser.forms if f["attrs"].get("action") == f"/campanhas/{cid}/estado"
                 and "encerrar" not in [v for n, v, _, d in f["buttons"] if n == "acao"]]
        self.assertEqual(len(found), 1)
        return found[0]

    def test_open_campaign_pauses_and_resumes_from_the_review_step(self):
        self.policy(review="nenhuma")
        cid = self.sent()
        self.sign_both(cid)
        self.assertEqual(self.camp(cid)["status"], "aberta")
        parser = self.forms(cid)
        self.assertFalse(parser.nested)
        wizard = [f for f in parser.forms if f["attrs"].get("id") == "fw-form"]
        self.assertEqual(len(wizard), 1)
        form = self.state_form(parser, cid)
        self.assertFalse(form["in_disabled"])
        acts = {value: disabled for name, value, _, disabled in form["buttons"] if name == "acao"}
        self.assertIn("pausar", acts)
        self.assertFalse(any(acts.values()))
        # A pausa sai do formulário que a tela gera
        data = dict(form["inputs"], acao="pausar", reason="Conferindo os orçamentos")
        r = self.ana.post(form["attrs"]["action"], data=data)
        self.assertEqual(r.status_code, 303)
        row = self.camp(cid)
        self.assertEqual((row["status"], row["pause_reason"]), ("pausada", "Conferindo os orçamentos"))
        parser = self.forms(cid)
        self.assertFalse(parser.nested)
        form = self.state_form(parser, cid)
        self.assertFalse(form["in_disabled"])
        self.assertIn(("acao", "retomar"), [(n, v) for n, v, _, d in form["buttons"] if not d])
        r = self.ana.post(form["attrs"]["action"], data=dict(form["inputs"], acao="retomar"))
        self.assertEqual(r.status_code, 303)
        self.assertEqual(self.camp(cid)["status"], "aberta")

    def test_waiting_campaign_keeps_the_resend_button_in_the_wizard_form(self):
        cid = self.sent()
        parser = self.forms(cid)
        self.assertFalse(parser.nested)
        form = self.state_form(parser, cid)
        self.assertIn("voltar_rascunho", [v for n, v, _, d in form["buttons"] if n == "acao" and not d])
        # Voltou ao rascunho: "Enviar de novo" e "Voltar" continuam no formulário do assistente
        self.assertEqual(self.ana.post(form["attrs"]["action"], data=dict(form["inputs"], acao="voltar_rascunho")).status_code, 303)
        self.assertEqual(self.camp(cid)["status"], "rascunho")
        parser = self.forms(cid)
        self.assertFalse(parser.nested)
        wizard = next(f for f in parser.forms if f["attrs"].get("id") == "fw-form")
        self.assertIn(f"/campanhas/{cid}/enviar", [fa for _, _, fa, _ in wizard["buttons"]])
        self.assertIn(("acao", "voltar"), [(n, v) for n, v, _, _ in wizard["buttons"]])
        self.assertEqual(self.send(cid).status_code, 303)
        self.assertEqual(self.camp(cid)["status"], "aguarda_responsavel")


class QueueTest(StatesBase):
    def in_queue(self):
        cid = self.sent()
        self.sign_both(cid)
        self.assertEqual(self.camp(cid)["status"], "em_analise")
        return cid

    def test_queue_is_only_for_the_site_owner(self):
        cid = self.in_queue()
        for client in (self.ana, self.beto, self.caio):
            self.assertEqual(client.get("/ademir/arrecadacao/fila").status_code, 403)
            self.assertEqual(client.get(f"/ademir/arrecadacao/fila/{cid}").status_code, 403)
            self.assertEqual(self.judge(cid, "aprovar", client=client).status_code, 403)
        self.assertEqual(self.camp(cid)["status"], "em_analise")
        self.assertEqual(self.client(None).get("/ademir/arrecadacao/fila").status_code, 302)

    def test_queue_shows_the_page_risks_and_signatures(self):
        cid = self.in_queue()
        page = self.owner.get("/ademir/arrecadacao/fila").get_data(as_text=True)
        self.assertIn("Telhado novo do templo", page)
        self.assertIn("É a primeira campanha da igreja.", page)
        self.assertIn('<span class="n">1<span class="vh"> esperando</span>', page)
        page = self.owner.get(f"/ademir/arrecadacao/fila/{cid}").get_data(as_text=True)
        for piece in ("Como a página vai ficar", "Sinais para olhar", "A igreja não tem membros confirmados.", "Quem assinou",
                      "Ana Maria Souza, presidente", "Beto Lima, presidente", "O termo assinado", "Aprovar a campanha", "Devolver para ajuste"):
            self.assertIn(piece, page)
        photo = re.search(r'src="(/campanhas/\d+/fotos/[^"?]+)', page).group(1)
        self.assertEqual(self.owner.get(photo).status_code, 200)           # o dono vê a foto da campanha na fila

    def test_return_needs_a_reason_and_goes_back_to_draft(self):
        cid = self.in_queue()
        r = self.judge(cid, "devolver", reason="curto")
        self.assertEqual(r.status_code, 422)
        self.assertIn("pelo menos 10 letras", r.get_data(as_text=True))
        self.assertEqual(self.camp(cid)["status"], "em_analise")
        self.mails.clear()
        self.assertEqual(self.judge(cid, "devolver", reason="A foto da capa é de outra igreja. Envie uma foto do templo.").status_code, 303)
        self.assertEqual(self.camp(cid)["status"], "rascunho")
        self.assertEqual((self.frozen(cid)["status"], self.frozen(cid)["closed_by"]), ("devolvida", 1))
        mail = [m for m in self.mails if m[0] == "ana@example.invalid"][0]
        self.assertEqual(mail[1], "A campanha Telhado novo do templo precisa de ajuste")
        self.assertIn("Motivo: A foto da capa é de outra igreja.", mail[2])
        self.assertIn("A Bíblia de Bolso devolveu a campanha", self.html(cid, 7))
        audit = self.one("SELECT * FROM fund_audit WHERE campaign_id=? AND action='campanha_devolver'", (cid,))
        self.assertEqual((audit["actor_id"], json.loads(audit["detail_json"])["motivo"]), (1, "A foto da capa é de outra igreja. Envie uma foto do templo."))
        # Na volta: envio, as duas assinaturas de novo, aprovação
        self.send(cid)
        self.sign_both(cid)
        self.assertEqual(self.judge(cid, "aprovar").status_code, 303)
        self.assertEqual(self.camp(cid)["status"], "aberta")
        self.assertIn(("beto@example.invalid", "A campanha Telhado novo do templo foi aprovada"), self.subjects())

    def test_decision_on_a_stale_view_is_refused(self):
        cid = self.in_queue()
        r = self.judge(cid, "aprovar", visto=0)
        self.assertEqual(r.status_code, 422)
        self.assertIn("A campanha mudou depois que você abriu", r.get_data(as_text=True))
        self.assertEqual(self.camp(cid)["status"], "em_analise")


class ScheduleTest(StatesBase):
    def approved_for(self, start):
        cid = self.sent(start=start)
        self.sign_both(cid)
        self.assertEqual(self.judge(cid, "aprovar").status_code, 303)
        row = self.camp(cid)
        self.assertEqual(row["status"], "agendada")
        return cid, row

    def test_scheduled_campaign_opens_on_its_day(self):
        start = fcamp.today() + timedelta(days=3)
        cid, row = self.approved_for(start)
        midnight = int(datetime(start.year, start.month, start.day, tzinfo=fst.BRT).timestamp())
        self.assertEqual(row["opens_at"], midnight)
        self.assertIn(f"Ela abre em {start:%d/%m/%Y} às 00:00", "".join(m[2] for m in self.mails if "aprovada" in m[1]))
        self.assertEqual(self.tick(now=midnight - 60), {"abertas": 0, "esperando": 0})
        self.assertEqual(self.camp(cid)["status"], "agendada")
        self.assertEqual(self.tick(now=midnight), {"abertas": 1, "esperando": 0})
        row = self.camp(cid)
        self.assertEqual((row["status"], row["published_at"]), ("aberta", midnight))
        self.assertIn(("ana@example.invalid", "A campanha Telhado novo do templo abriu"), self.subjects())

    def test_scheduled_campaign_opens_when_the_team_looks(self):
        cid, _ = self.approved_for(fcamp.today() + timedelta(days=3))
        self.run_sql("UPDATE fund_campaigns SET opens_at=? WHERE id=?", (int(time.time()) - 5, cid))
        self.assertIn("Aberta", self.html(cid, 7))
        self.assertEqual(self.camp(cid)["status"], "aberta")

    def test_stop_all_and_suspended_church_keep_it_closed(self):
        cid, _ = self.approved_for(fcamp.today() + timedelta(days=3))
        self.run_sql("UPDATE fund_campaigns SET opens_at=? WHERE id=?", (int(time.time()) - 5, cid))
        r = self.owner.post("/ademir/arrecadacao/politicas", data={"csrf_token": "tok", "acao": "parar", "reason": "Fraude com cartões em análise",
                                                                    "confirm": "SUSPENDER"})
        self.assertEqual(r.status_code, 303)
        self.assertEqual(self.tick(), {"abertas": 0, "esperando": 1})
        page = self.html(cid, 7)
        self.assertEqual(self.camp(cid)["status"], "agendada")
        self.assertIn("Ainda não abriu.", page)
        self.assertIn("A Bíblia de Bolso suspendeu todas as contribuições do site.", page)
        self.owner.post("/ademir/arrecadacao/politicas", data={"csrf_token": "tok", "acao": "retomar"})
        self.decide("suspender", reason="Documentos com problema na análise")
        # etapa 16: a suspensão da igreja suspende a campanha agendada; a reativação devolve ao estado anterior
        self.assertEqual(self.camp(cid)["status"], "suspensa")
        self.assertEqual(self.tick(), {"abertas": 0, "esperando": 0})
        self.assertIn("A suspensão é da arrecadação da igreja inteira.", self.html(cid, 7))
        self.decide("reativar")
        self.assertEqual(self.camp(cid)["status"], "agendada")
        self.assertEqual(self.tick(), {"abertas": 1, "esperando": 0})
        self.assertEqual(self.camp(cid)["status"], "aberta")

    def test_resume_is_refused_while_stopped(self):
        self.policy(review="nenhuma")
        cid = self.sent()
        self.sign_both(cid)
        self.ana.post(f"/campanhas/{cid}/estado", data={"csrf_token": "tok", "acao": "pausar"})
        with self.app.app_context():
            db = get_db()
            with db:
                fr._set(db, "stop", json.dumps({"at": 1, "by": 1, "reason": "Teste"}))
        r = self.ana.post(f"/campanhas/{cid}/estado", data={"csrf_token": "tok", "acao": "retomar"}, follow_redirects=True)
        self.assertIn("suspendeu todas as contribuições", r.get_data(as_text=True))
        self.assertEqual(self.camp(cid)["status"], "pausada")

    def test_cron_route_runs_the_scheduler(self):
        cid, _ = self.approved_for(fcamp.today() + timedelta(days=3))
        self.run_sql("UPDATE fund_campaigns SET opens_at=? WHERE id=?", (int(time.time()) - 5, cid))
        import os
        from unittest.mock import patch
        import billing
        # nada sai para a Stripe de verdade (a conciliação da etapa 15 roda no mesmo agendador e lê o extrato da conta)
        with patch.dict(os.environ, {"CRON_TOKEN": "segredo"}), patch("billing._stripe", side_effect=billing.StripeUnavailable):
            r = self.app.test_client().get("/loja/tarefas", headers={"X-Cron-Token": "segredo"})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.get_json()["campanhas"], {"abertas": 1, "esperando": 0})
        self.assertEqual(self.camp(cid)["status"], "aberta")
