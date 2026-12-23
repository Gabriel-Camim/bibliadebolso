"""Arrecadação, etapa 15: conciliação e repasses.

Stripe sempre simulada (billing._stripe trocado): o extrato (balance_transactions, paginado como a Stripe pagina, do mais novo
para o mais antigo), os saques e os movimentos de cada saque saem de listas montadas em cada teste. Os webhooks de Connect são
assinados de verdade. WhatsApp simulado (notify.queue). Ana é a responsável pela página (tesouraria), Beto é da equipe com
arrecadação e tesouraria; o dono do site é o usuário 1.
"""
import time
from unittest.mock import patch
from urllib.parse import parse_qsl

import billing
import fund_recon as frc
from core import get_db
from test_fund_connect import ACCT
from test_fund_panel import HANDLER, PanelBase

OTHER_ACCT = "acct_outraigreja"


class ReconBase(PanelBase):
    def setUp(self):
        super().setUp()
        self.statements = {}       # conta (None = a plataforma) → movimentos do extrato
        self.payout_objs = {}      # conta → saques
        self.in_payout = {}        # saque → ids dos movimentos que entraram nele
        self.fail_at = set()       # números das chamadas ao extrato (contadas a partir de 1) que falham
        self.recon_calls = []
        self.charges = {}          # cobranças da conta do site (modo com destino), lidas por GET charges/<id>
        self.expand_nested = True  # a lista do extrato expande data.source.source_transaction quando pedido
        self.n_txn = 0
        self.notified = []
        self.enterContext(patch("notify.queue", side_effect=lambda db, kind, text: self.notified.append((kind, text)) or True))

    # ── Stripe simulada: o extrato e os saques
    def stripe(self, path, fields=None, idem=None, account=None, **kw):
        base, _, qs = path.partition("?")
        if fields is None and account is None and base.startswith("charges/"):
            self.recon_calls.append({"path": "charges", "q": {"id": base[8:]}, "account": account})
            if len(self.recon_calls) in self.fail_at:
                raise billing.StripeUnavailable
            return dict(self.charges[base[8:]])
        if fields is None and base in ("balance_transactions", "payouts"):
            q = dict(parse_qsl(qs))
            expands = [v for k, v in parse_qsl(qs) if k == "expand[]"]
            self.recon_calls.append({"path": base, "q": q, "expand": expands, "account": account})
            if len(self.recon_calls) in self.fail_at:
                raise billing.StripeUnavailable
            if base == "payouts":
                items = list(self.payout_objs.get(account, []))
            elif "payout" in q:
                items = [t for t in self.statements.get(account, []) if t["id"] in self.in_payout.get(q["payout"], [])]
            else:
                items = [t for t in self.statements.get(account, []) if "type" not in q or t["type"] == q["type"]]
            if "created[gte]" in q:
                items = [t for t in items if t["created"] >= int(q["created[gte]"])]
            items.sort(key=lambda t: (-t["created"], t["id"]))
            if q.get("starting_after"):
                ids = [t["id"] for t in items]
                items = items[ids.index(q["starting_after"]) + 1:]
            limit = int(q.get("limit", 10))
            data = items[:limit]
            if base == "balance_transactions" and self.expand_nested and "data.source.source_transaction" in expands:
                data = [self.expanded(t) for t in data]
            return {"object": "list", "data": data, "has_more": len(items) > limit}
        return super().stripe(path, fields, idem, account, **kw)

    def expanded(self, t):
        """Como a Stripe devolve com expand[]=data.source.source_transaction: a cobrança de origem como objeto."""
        src = t.get("source")
        if isinstance(src, dict) and isinstance(src.get("source_transaction"), str) and src["source_transaction"] in self.charges:
            return dict(t, source=dict(src, source_transaction=dict(self.charges[src["source_transaction"]])))
        return t

    def txn(self, kind, amount, source, account=ACCT, stripe_fee=0, app_fee=0, created=None):
        self.n_txn += 1
        t = {"id": f"txn_{self.n_txn:05d}", "object": "balance_transaction", "type": kind, "amount": amount, "fee": stripe_fee + app_fee,
             "net": amount - stripe_fee - app_fee, "currency": "brl", "status": "available",
             "fee_details": ([{"type": "stripe_fee", "amount": stripe_fee}] if stripe_fee else []) +
                            ([{"type": "application_fee", "amount": app_fee}] if app_fee else []),
             "available_on": int(time.time()) + 2 * 86400, "created": created or int(time.time()) - 1000 + self.n_txn, "source": source}
        self.statements.setdefault(account, []).append(t)
        return t

    def charge_txn(self, token, stripe_fee=99, amount=None, app_fee=None, account=ACCT, meta=True, **kw):
        """O movimento da cobrança direta na conta da igreja: valor, tarifa da Stripe e taxa do site."""
        row = self.row(token)
        charge = {"id": f"ch_{self.n_txn + 1:05d}x", "object": "charge", "payment_intent": row["payment_intent"],
                  "application_fee": f"fee_{self.n_txn + 1:05d}x", "metadata": {"fund_donation": token} if meta else {}}
        return self.txn("charge", row["total_cents"] if amount is None else amount, charge, account=account, stripe_fee=stripe_fee,
                        app_fee=row["fee_cents"] if app_fee is None else app_fee, **kw)

    def payout(self, pid, txns, status="paid", account=ACCT, arrival=None, **extra):
        amount = sum(t["net"] for t in txns)
        obj = {"id": pid, "object": "payout", "amount": amount, "currency": "brl", "status": status, "automatic": True,
               "arrival_date": arrival or int(time.time()) + 86400, "created": int(time.time()) - 500, "failure_code": None, **extra}
        self.payout_objs.setdefault(account, []).append(obj)
        self.in_payout[pid] = [t["id"] for t in txns]
        self.txn("payout", -amount, {"id": pid, "object": "payout"}, account=account)
        return obj

    def recon(self, now=None):
        with self.app.test_request_context():
            return frc.tick(get_db(), now=now or int(time.time()))

    def ledger_rows(self):
        return [dict(r) for r in self.query("SELECT * FROM fund_ledger ORDER BY id")]

    def issues(self, open_only=True):
        sql = "SELECT * FROM fund_recon_issues" + (" WHERE resolved_at IS NULL" if open_only else "") + " ORDER BY id"
        return [dict(r) for r in self.query(sql)]

    def bell(self, client):
        r = client.get("/comunidade/avisos/painel")
        self.assertEqual(r.status_code, 200)
        return r.get_data(as_text=True)

    def admin(self):
        r = self.owner.get("/ademir/arrecadacao/repasses")
        self.assertEqual(r.status_code, 200)
        return r.get_data(as_text=True)

    def payout_obj(self, pid, status, amount=584020, **extra):
        return {"id": pid, "object": "payout", "amount": amount, "currency": "brl", "status": status, "automatic": True,
                "arrival_date": int(time.time()) + 86400, "created": int(time.time()) - 100, **extra}


class ThreeNumbersTest(ReconBase):
    def test_the_three_numbers_match_a_simulated_statement(self):
        cid = self.opened()
        a = self.paid(cid)                                                   # R$ 50 por Pix, taxa do site R$ 1,25
        b = self.paid(cid, valor="outro", outro="200,00", meio="card")       # R$ 200 no cartão, taxa R$ 5,00
        c = self.paid(cid, valor="outro", outro="80,00")                     # R$ 80 por Pix, taxa R$ 2,00
        self.church_refund(cid, b, valor="20,00")                            # reembolso de R$ 20 (re_site0001)
        ta = self.charge_txn(a, stripe_fee=60)
        tb = self.charge_txn(b, stripe_fee=837)
        tc = self.charge_txn(c, stripe_fee=96)
        rb = self.txn("refund", -2000, {"id": "re_site0001", "object": "refund", "charge": tb["source"]["id"],
                                        "payment_intent": self.row(b)["payment_intent"]})
        # a taxa do site que voltou com o reembolso (refund_application_fee): R$ 0,50 de volta para a igreja
        fb = self.txn("application_fee_refund", 50, {"id": "fr_volta1", "object": "fee_refund", "fee": tb["source"]["application_fee"]})
        # uma venda da própria igreja na Stripe, sem a taxa do site: não é da conciliação do site
        self.txn("charge", 9900, {"id": "ch_daigreja", "object": "charge", "metadata": {}}, stripe_fee=300)
        self.payout("po_pago1", [ta, tb, rb, fb], status="paid")
        self.payout("po_caminho", [tc], status="in_transit", arrival=int(time.time()) + 2 * 86400)

        out = self.recon()
        self.assertEqual(out["ok"], 1)
        rows = {r["id"]: r for r in self.ledger_rows()}
        self.assertNotIn("ch_daigreja", [r["source"] for r in rows.values()])      # a venda da igreja não é guardada
        self.assertEqual({rows[t["id"]]["donation_id"] for t in (ta, tb, tc)}, {a, b, c})
        self.assertEqual(rows[rb["id"]]["adjustment_id"], "re_site0001")
        self.assertEqual((rows[fb["id"]]["kind"], rows[fb["id"]]["donation_id"]), ("taxa_devolvida", b))
        self.assertEqual((rows[ta["id"]]["kind"], rows[ta["id"]]["stripe_fee_cents"], rows[ta["id"]]["app_fee_cents"], rows[ta["id"]]["net_cents"]),
                         ("contribuicao", 60, 125, 5000 - 60 - 125))
        self.assertEqual(rows[ta["id"]]["payout_id"], "po_pago1")
        self.assertEqual(rows[tc["id"]]["payout_id"], "po_caminho")
        da, db_, dc = self.row(a), self.row(b), self.row(c)
        self.assertEqual((da["stripe_fee_cents"], da["net_cents"], da["banked_cents"], da["payout_id"]), (60, 4815, 4815, "po_pago1"))
        self.assertEqual((db_["net_cents"], db_["banked_cents"]), (20000 - 837 - 500 - 2000 + 50, 20000 - 837 - 500 - 2000 + 50))
        self.assertEqual((dc["banked_cents"], dc["payout_id"]), (0, "po_caminho"))
        self.assertEqual(self.row(b)["charge_id"], tb["source"]["id"])
        self.assertEqual(self.issues(), [])

        # 1) o que o site registrou, 2) o que a Stripe diz, 3) o que chegou na conta: batem
        kept = 5000 + 20000 + 8000 - 2000
        fee = 125 + 500 + 200 - 50                                            # a taxa do reembolso volta na proporção (R$ 0,50)
        fees = 60 + 837 + 96
        arrived = kept - fee - fees
        banked = (5000 - 60 - 125) + (20000 - 837 - 500 - 2000 + 50)
        with self.app.test_request_context():
            nums = frc.church_numbers(get_db(), self.gid)
            led = self.context(cid)["led"]
        self.assertEqual((nums["site"]["kept"], nums["stripe"]["kept"], nums["stripe"]["fees"]), (kept, kept, fees))
        self.assertTrue(nums["match"])
        self.assertEqual((nums["bank"]["banked"], nums["bank"]["transit"]), (banked, 8000 - 96 - 200))
        self.assertEqual((led["stripe_fee"], led["after_fee"]), (fees, arrived))
        self.assertEqual(nums["stripe"]["net"], arrived)                     # o líquido do extrato é o "chegou à igreja"
        self.assertEqual(arrived, banked + 8000 - 96 - 200)                  # = na conta + em trânsito
        html = self.panel(cid)
        self.assertNotIn("Aparece depois da primeira conciliação", html)
        now = frc.hour(self.one("SELECT last_ok FROM fund_recon WHERE scope=?", (ACCT,))["last_ok"])
        for piece in ("Chegou à igreja", f"− {frc.money(fees)}", frc.money(arrived), "Já na conta bancária (1 saque)", frc.money(banked),
                      "Em trânsito: saque previsto para", frc.money(arrived - banked), f"Última conciliação: hoje às {now}",
                      f"Conciliado hoje às {now} com o extrato", "Saques para o banco da igreja", "A caminho", "Pago"):
            self.assertIn(piece, html)
        self.assertIsNone(HANDLER.search(html))
        page = self.admin()
        for piece in ("Conciliação e repasses", "Igreja Batista Esperança", "O site e o extrato batem.", "Nenhuma divergência aberta",
                      frc.money(kept), frc.money(banked), "Conciliar agora"):
            self.assertIn(piece, page)
        self.assertIsNone(HANDLER.search(page))
        # a prestação de contas (etapa 14) passa a medir contra o líquido real
        import fund_proofs
        with self.app.test_request_context():
            s = fund_proofs.summary(get_db(), dict(self.camp(cid)))
        self.assertEqual(s["net"], arrived)
        # a planilha da tesouraria traz a tarifa, o líquido e o saque
        _, rows_csv = self.csv_rows(cid)
        line = {r[0]: dict(zip(rows_csv[0], r)) for r in rows_csv[1:]}[self.row(a)["receipt_no"]]
        self.assertEqual((line["tarifa_stripe_brl"], line["liquido_extrato_brl"], line["saque"]), ("0.60", "48.15", "po_pago1"))

    def test_before_the_first_reconciliation_the_numbers_wait(self):
        cid = self.opened()
        self.paid(cid)
        html = self.panel(cid)
        self.assertEqual(html.count("Aparece depois da primeira conciliação"), 3)
        self.assertIn("Ainda não houve conciliação com o extrato da Stripe", html)
        self.assertIn("Ainda não houve conciliação.", self.admin())

    def test_contribution_not_yet_in_the_statement_enters_without_fee(self):
        cid = self.opened()
        a = self.paid(cid)
        self.recon()                                                         # o extrato ainda não tem o pagamento
        html = self.panel(cid)
        self.assertIn("1 contribuição ainda não apareceu no extrato", html)
        self.assertEqual(self.issues(), [])                                  # dentro do prazo: ainda não é divergência
        self.assertEqual(self.row(a)["stripe_fee_cents"], None)


class DivergenceTest(ReconBase):
    def test_divergences_show_within_48_hours_and_whatsapp_once(self):
        cid = self.opened()
        missing = self.paid(cid)                                            # paga, mas não aparece no extrato
        wrong = self.paid(cid, valor="outro", outro="100,00")
        self.charge_txn(wrong, amount=9000)                                  # o extrato diz R$ 90, o site registrou R$ 100
        stray = self.txn("charge", 3000, {"id": "ch_semdono", "object": "charge", "metadata": {}}, app_fee=75, stripe_fee=40)
        t0 = int(time.time())
        self.recon(now=t0)
        kinds = sorted(i["kind"] for i in self.issues())
        self.assertEqual(kinds, ["sem_contribuicao", "valor"])               # a paga sem extrato ainda está no prazo
        self.assertEqual(len([n for n in self.notified if n[0] == "arrecadacao_divergencia"]), 1)
        # no dia seguinte, a conciliação diária mostra a contribuição sem extrato (menos de 48 h depois do pagamento)
        t1 = t0 + 25 * 3600
        self.recon(now=t1)
        open_ = {i["kind"]: i for i in self.issues()}
        self.assertEqual(set(open_), {"sem_extrato", "sem_contribuicao", "valor"})
        self.assertEqual(open_["sem_extrato"]["donation_id"], missing)
        self.assertLess(open_["sem_extrato"]["first_seen"] - self.row(missing)["paid_at"], 48 * 3600)
        self.assertEqual(open_["sem_contribuicao"]["txn_id"], stray["id"])
        self.assertEqual((open_["valor"]["expected"], open_["valor"]["found"], open_["valor"]["field"]), (10000, 9000, "valor"))
        divs = [n for n in self.notified if n[0] == "arrecadacao_divergencia"]
        self.assertEqual(len(divs), 2)                                       # só a nova avisou; as outras, uma vez só
        self.assertIn("1 divergência nova", divs[-1][1])
        page = self.admin()
        for piece in ("Contribuição paga sem movimento no extrato da Stripe", self.row(missing)["receipt_no"],
                      "Cobrança do site no extrato sem contribuição registrada", stray["id"], "Valor diferente entre o site e o extrato",
                      "o site registrou R$ 100,00, o extrato tem R$ 90,00", "Arquivar com nota"):
            self.assertIn(piece, page)
        self.assertIn('<span class="n">3<span class="vh"> esperando</span></span>', page)
        # mais um dia, nada novo: nenhum WhatsApp a mais
        self.recon(now=t1 + 24 * 3600)
        self.assertEqual(len([n for n in self.notified if n[0] == "arrecadacao_divergencia"]), 2)
        # o pagamento aparece no extrato: a divergência some sozinha
        self.charge_txn(missing)
        self.recon(now=t1 + 48 * 3600)
        self.assertEqual({i["kind"] for i in self.issues()}, {"sem_contribuicao", "valor"})
        # o dono do site arquiva uma com nota; arquivada, não volta
        iid = next(i["id"] for i in self.issues() if i["kind"] == "sem_contribuicao")
        self.assertEqual(self.owner.post("/ademir/arrecadacao/repasses", data={"csrf_token": "tok", "acao": "arquivar", "divergencia": iid,
                                                                               "nota": "curta"}).status_code, 303)
        self.assertEqual(len(self.issues()), 2)                              # nota curta não arquiva
        self.owner.post("/ademir/arrecadacao/repasses", data={"csrf_token": "tok", "acao": "arquivar", "divergencia": iid,
                                                             "nota": "Cobrança de teste feita no painel da Stripe pela igreja."})
        self.recon(now=t1 + 72 * 3600)
        self.assertEqual([i["kind"] for i in self.issues()], ["valor"])
        self.assertIn("divergencia_arquivada", [r["action"] for r in self.query("SELECT action FROM fund_audit")])
        self.assertEqual(self.ana.get("/ademir/arrecadacao/repasses").status_code, 403)

    def test_a_statement_line_never_links_to_another_churchs_contribution(self):
        cid = self.opened()
        token = self.paid(cid)
        self.run_sql("""INSERT INTO fund_stripe_accounts(id,group_id,livemode,charges_enabled,capabilities_json,created)
                        VALUES(?,?,0,1,'{"card_payments":"active"}',?)""", (OTHER_ACCT, 999, int(time.time())))
        foreign = self.charge_txn(token, account=OTHER_ACCT)                 # o mesmo pagamento no extrato de outra conta
        self.charge_txn(token)
        self.recon()
        rows = {r["id"]: r for r in self.ledger_rows()}
        self.assertIsNone(rows[foreign["id"]]["donation_id"])
        self.assertEqual(rows[foreign["id"]]["scope"], OTHER_ACCT)
        self.assertEqual(sum(1 for r in rows.values() if r["donation_id"] == token), 1)


class PayoutTest(ReconBase):
    def test_failed_payout_warns_the_treasury_and_the_site_owner(self):
        cid = self.opened()
        self.paid(cid)
        t = int(time.time())
        self.assertEqual(self.cx("payout.created", self.payout_obj("po_falhou", "pending"), created=t - 50), 204)
        sent = len(self.mails)
        with patch("fund_sign._send_mail", return_value=False):              # o e-mail não sai na primeira vez
            self.assertEqual(self.cx("payout.failed", self.payout_obj("po_falhou", "failed", failure_code="account_closed"), created=t,
                                     evt="evt_saquefalhou1"), 204)
        p = dict(self.one("SELECT * FROM fund_payouts WHERE id='po_falhou'"))
        self.assertEqual((p["status"], p["failure_code"], p["group_id"]), ("failed", "account_closed", self.gid))
        for uid in (2, 3):                                                   # Ana (responsável) e Beto, da tesouraria
            self.assertEqual(self.notes(uid).count("arrecadacao_saque"), 1)
        self.assertNotIn("arrecadacao_saque", self.notes(4))
        queued = self.query("SELECT email, sent_at FROM fund_mail_out WHERE key='saque-po_falhou'")
        self.assertEqual(sorted(r["email"] for r in queued), ["ana@example.invalid", "beto@example.invalid"])
        self.assertTrue(all(r["sent_at"] is None for r in queued))
        self.assertEqual(len(self.mails), sent)
        whats = [n for n in self.notified if n[0] == "arrecadacao_saque"]
        self.assertEqual(len(whats), 1)
        self.assertIn("R$ 5.840,20", whats[0][1])
        # o mesmo evento de novo, e outro aviso do mesmo saque com falha: nada é avisado duas vezes
        self.assertEqual(self.cx("payout.failed", self.payout_obj("po_falhou", "failed"), created=t, evt="evt_saquefalhou1"), 204)
        self.assertEqual(self.cx("payout.updated", self.payout_obj("po_falhou", "failed"), created=t + 1), 204)
        self.assertEqual(self.notes(2).count("arrecadacao_saque"), 1)
        self.assertEqual(len([n for n in self.notified if n[0] == "arrecadacao_saque"]), 1)
        # um aviso atrasado (mais antigo) não volta o estado
        self.assertEqual(self.cx("payout.updated", self.payout_obj("po_falhou", "in_transit"), created=t - 10), 204)
        self.assertEqual(self.one("SELECT status FROM fund_payouts WHERE id='po_falhou'")["status"], "failed")
        # o agendador manda de novo o e-mail que não saiu
        self.tick()
        self.assertEqual(sorted(m[0] for m in self.mails[sent:] if m[1] == "O saque da igreja para o banco falhou"),
                         ["ana@example.invalid", "beto@example.invalid"])
        body = next(m[2] for m in self.mails[sent:] if m[1] == "O saque da igreja para o banco falhou")
        self.assertIn("O saque de R$ 5.840,20 da conta da igreja na Stripe para a conta bancária falhou. Confira os dados bancários na Stripe.", body)
        self.tick()
        self.assertEqual(len([m for m in self.mails if m[1] == "O saque da igreja para o banco falhou"]), 2)
        # as telas: o painel (o que precisa de você), a página da arrecadação da igreja, o sino e o /ademir
        html = self.panel(cid)
        self.assertIn("O saque de R$ 5.840,20 para a conta bancária falhou.", html)
        self.assertIn("https://dashboard.stripe.com/test/payouts/po_falhou", html)
        home = self.ana.get(self.home).get_data(as_text=True)
        self.assertIn("O saque de R$ 5.840,20 para a conta bancária falhou. Confira os dados bancários na Stripe.", home)
        self.assertIsNone(HANDLER.search(home))
        self.assertIn("para a conta bancária falhou. Confira os dados bancários na Stripe.", self.bell(self.ana))
        self.assertIn("falhou em", self.admin())
        # um saque pago depois tira o aviso
        self.assertEqual(self.cx("payout.paid", dict(self.payout_obj("po_novo", "paid"), created=t + 100), created=t + 200), 204)
        self.assertNotIn("para a conta bancária falhou", self.panel(cid))

    def test_payout_of_another_account_is_refused(self):
        self.opened()
        self.assertEqual(self.cx("payout.paid", self.payout_obj("po_x", "paid"), account="acct_desconhecida"), 400)
        self.assertIsNone(self.one("SELECT * FROM fund_payouts WHERE id='po_x'"))
        self.run_sql("""INSERT INTO fund_stripe_accounts(id,group_id,livemode,charges_enabled,capabilities_json,created)
                        VALUES(?,?,0,1,'{"card_payments":"active"}',?)""", (OTHER_ACCT, 999, int(time.time())))
        self.assertEqual(self.cx("payout.created", self.payout_obj("po_x", "pending")), 204)
        # o mesmo saque num evento de outra conta (conhecida) não muda nada
        self.assertEqual(self.cx("payout.failed", self.payout_obj("po_x", "failed"), account=OTHER_ACCT, created=int(time.time()) + 5), 204)
        p = self.one("SELECT * FROM fund_payouts WHERE id='po_x'")
        self.assertEqual((p["account"], p["status"], p["told"]), (ACCT, "pending", None))
        self.assertEqual(self.one("SELECT note FROM fund_events ORDER BY received DESC, rowid DESC LIMIT 1")["note"], "saque de outra conta")
        self.assertNotIn("arrecadacao_saque", self.notes(2))

    def test_lost_webhook_is_caught_by_the_daily_reconciliation(self):
        cid = self.opened()
        a = self.paid(cid)
        ta = self.charge_txn(a)
        self.payout("po_semaviso", [ta], status="failed", failure_code="no_account")
        self.recon()
        self.assertEqual(self.one("SELECT status FROM fund_payouts WHERE id='po_semaviso'")["status"], "failed")
        self.assertEqual(self.notes(2).count("arrecadacao_saque"), 1)
        self.assertEqual(self.row(a)["banked_cents"], 0)                      # saque com falha: nada chegou ao banco


class ReadTest(ReconBase):
    def test_statement_is_read_page_by_page_since_the_last_reconciliation(self):
        cid = self.opened()
        tokens = [self.paid(cid) for _ in range(5)]
        txns = [self.charge_txn(t) for t in tokens]
        with patch("fund_recon.PAGE", 2):
            self.recon()
        reads = [c for c in self.recon_calls if c["path"] == "balance_transactions" and "payout" not in c["q"]]
        self.assertEqual(len(reads), 3)                                     # 5 movimentos, 2 por página
        self.assertNotIn("starting_after", reads[0]["q"])
        self.assertEqual(reads[1]["q"]["starting_after"], sorted(txns, key=lambda t: -t["created"])[1]["id"])
        self.assertEqual(reads[0]["q"]["expand[]"], "data.source")
        self.assertTrue(all(c["account"] == ACCT for c in reads))
        self.assertEqual(len(self.ledger_rows()), 5)
        # a rodada do dia seguinte lê só desde a última (com uma hora de folga), e o que já foi lido não se repete
        cursor = self.one("SELECT cursor FROM fund_recon WHERE scope=?", (ACCT,))["cursor"]
        self.assertEqual(cursor, max(t["created"] for t in txns))
        self.recon_calls.clear()
        self.recon(now=int(time.time()) + 25 * 3600)
        first = next(c for c in self.recon_calls if c["path"] == "balance_transactions")
        self.assertEqual(int(first["q"]["created[gte]"]), cursor - frc.OVERLAP)
        self.assertEqual(len(self.ledger_rows()), 5)

    def test_runs_once_a_day_from_six_and_idempotent(self):
        cid = self.opened()
        a = self.paid(cid)
        ta = self.charge_txn(a)
        self.payout("po_1", [ta])
        t = int(time.time())
        self.recon(now=t)
        before = (self.ledger_rows(), self.row(a))
        self.recon_calls.clear()
        self.recon(now=t + 60)                                               # mesma janela do dia: não roda de novo
        self.assertEqual(self.recon_calls, [])
        r = self.owner.post("/ademir/arrecadacao/repasses", data={"csrf_token": "tok", "acao": "conciliar", "igreja": self.gid})
        self.assertEqual(r.status_code, 303)
        self.assertTrue(self.recon_calls)                                    # "Conciliar agora" roda na hora
        after = (self.ledger_rows(), self.row(a))
        self.assertEqual([(x["id"], x["donation_id"], x["net_cents"], x["payout_id"]) for x in before[0]],
                         [(x["id"], x["donation_id"], x["net_cents"], x["payout_id"]) for x in after[0]])
        self.assertEqual((before[1]["net_cents"], before[1]["banked_cents"]), (after[1]["net_cents"], after[1]["banked_cents"]))
        self.assertIn("conciliacao_manual", [x["action"] for x in self.query("SELECT action FROM fund_audit")])
        # a janela diária começa às 06:00 de Brasília
        from datetime import datetime
        six = datetime.fromtimestamp(t, frc.BRT).replace(hour=6, minute=0, second=0, microsecond=0)
        self.assertEqual(frc.window(int(six.timestamp()) + 1), int(six.timestamp()))
        self.assertEqual(frc.window(int(six.timestamp()) - 1), int(six.timestamp()) - 86400)

    def test_stripe_failure_keeps_the_point_where_it_stopped(self):
        cid = self.opened()
        tokens = [self.paid(cid) for _ in range(5)]
        for token in tokens:
            self.charge_txn(token)
        self.fail_at = {2}                                                   # a segunda página falha
        t = int(time.time())
        with patch("fund_recon.PAGE", 2):
            self.assertEqual(self.recon(now=t)["falhou"], 1)
        rec = dict(self.one("SELECT * FROM fund_recon WHERE scope=?", (ACCT,)))
        stored = [r["id"] for r in self.ledger_rows()]
        self.assertEqual(len(stored), 2)                                    # a primeira página ficou guardada
        self.assertEqual(rec["run_after"], min(stored))
        self.assertEqual((rec["last_ok"], rec["last_error"], rec["next_try"]), (None, "stripe", t + frc.RETRY))
        html = self.panel(cid)
        self.assertIn(f"A última conciliação falhou às {frc.hour(t)}. Tentamos de novo às {frc.hour(t + frc.RETRY)}.", html)
        # antes da hora marcada não tenta; na hora, continua da página seguinte
        self.recon_calls.clear()
        self.fail_at = set()
        with patch("fund_recon.PAGE", 2):
            self.recon(now=t + 60)
            self.assertEqual(self.recon_calls, [])
            self.assertEqual(self.recon(now=t + frc.RETRY)["ok"], 1)
        self.assertEqual(self.recon_calls[0]["q"]["starting_after"], rec["run_after"])
        self.assertEqual(len(self.ledger_rows()), 5)
        rec = dict(self.one("SELECT * FROM fund_recon WHERE scope=?", (ACCT,)))
        self.assertEqual((rec["last_ok"], rec["last_error"], rec["run_started"]), (t + frc.RETRY, "", None))
        self.assertNotIn("A última conciliação falhou", self.panel(cid))
        # falha depois de uma conciliação boa: os números ficam os da última
        self.fail_at = {len(self.recon_calls) + 1}
        self.recon(now=t + 26 * 3600)
        html = self.panel(cid)
        self.assertIn("A última conciliação falhou às", html)
        self.assertIn("Os números abaixo são da conciliação de", html)

    def test_the_site_scheduler_runs_the_reconciliation(self):
        import os
        cid = self.opened()
        self.charge_txn(self.paid(cid))
        with patch.dict(os.environ, {"CRON_TOKEN": "segredo-de-teste"}):
            result = self.visitor.get("/loja/tarefas", headers={"X-Cron-Token": "segredo-de-teste"}).json
        self.assertEqual(result["conciliacao"]["ok"], 1)
        self.assertEqual(len(self.ledger_rows()), 1)

    def test_without_the_stripe_key_nothing_runs(self):
        self.opened()
        self.app.config["STRIPE_SECRET_KEY"] = ""
        self.assertEqual(self.recon(), {"pulado": "sem chave da Stripe"})
        self.assertEqual(self.recon_calls, [])


class DestinationTest(ReconBase):
    def test_destination_mode_reads_the_platform_side(self):
        cid = self.opened()
        self.owner.post(f"/ademir/arrecadacao/fila/{cid}", data={"csrf_token": "tok", "acao": "cobranca", "charge_mode": "destino"})
        token = self.give(cid)
        self.assertEqual(self.platform("checkout.session.completed", self.session(token)), 204)
        row = self.row(token)
        self.assertEqual((row["status"], row["charge_mode"]), ("paid", "destino"))
        charge = {"id": "ch_plataforma1", "object": "charge", "payment_intent": row["payment_intent"]}
        # lado da plataforma: a transferência para a igreja e a taxa do site (a tarifa da Stripe é do site neste modo)
        self.txn("transfer", -5000, {"id": "tr_igreja1", "object": "transfer", "destination": ACCT, "source_transaction": charge,
                                     "destination_payment": "py_igreja1"}, account=None)
        self.txn("application_fee", 125, {"id": "fee_igreja1", "object": "application_fee", "account": ACCT, "charge": "py_igreja1"},
                 account=None)
        self.txn("transfer", -999, {"id": "tr_afiliado", "object": "transfer", "destination": "acct_afiliado9"}, account=None)
        # lado da igreja: o pagamento que chegou pela transferência, sem a tarifa da Stripe
        pay = self.txn("payment", 5000, {"id": "py_igreja1", "object": "charge", "source_transfer": "tr_igreja1"}, app_fee=125)
        self.payout("po_dest", [pay])
        self.assertEqual(self.recon()["ok"], 3)
        platform = [c for c in self.recon_calls if c["account"] is None]
        self.assertEqual(sorted(c["q"]["type"] for c in platform), ["application_fee", "transfer"])
        row = self.row(token)
        self.assertEqual((row["charge_id"], row["transfer_id"], row["dest_payment"], row["app_fee_id"]),
                         ("ch_plataforma1", "tr_igreja1", "py_igreja1", "fee_igreja1"))
        self.assertEqual((row["stripe_fee_cents"], row["net_cents"], row["banked_cents"]), (0, 4875, 4875))
        kinds = {r["kind"]: r for r in self.ledger_rows() if r["scope"] == "plataforma"}
        self.assertEqual(set(kinds), {"repasse", "taxa_site"})                # a transferência do afiliado não é desta conciliação
        self.assertTrue(all(r["donation_id"] == token for r in kinds.values()))
        self.assertEqual(self.issues(), [])
        with self.app.test_request_context():
            self.assertTrue(frc.church_numbers(get_db(), self.gid)["match"])
        # a taxa do site cobrada a mais no lado da plataforma é divergência
        other = self.give(cid)
        self.assertEqual(self.platform("checkout.session.completed", self.session(other)), 204)
        charge = {"id": "ch_plataforma2", "object": "charge", "payment_intent": self.row(other)["payment_intent"]}
        self.txn("transfer", -5000, {"id": "tr_igreja2", "object": "transfer", "destination": ACCT, "source_transaction": charge,
                                     "destination_payment": "py_igreja2"}, account=None)
        self.txn("application_fee", 200, {"id": "fee_igreja2", "object": "application_fee", "account": ACCT, "charge": "py_igreja2"},
                 account=None)
        self.txn("payment", 5000, {"id": "py_igreja2", "object": "charge", "source_transfer": "tr_igreja2"}, app_fee=125)
        self.recon(now=int(time.time()) + 25 * 3600)
        self.assertEqual([(i["kind"], i["field"], i["expected"], i["found"]) for i in self.issues()], [("valor", "taxa_plataforma", 125, 200)])


    def destination_paid(self, cid, n):
        """Uma contribuição com destino paga, e o extrato como a Stripe o mostra: a transferência na conta do site (objeto
        transfer, com source_transaction = id da cobrança), a taxa do site e o pagamento na conta da igreja."""
        token = self.give(cid)
        self.assertEqual(self.platform("checkout.session.completed", self.session(token)), 204)
        row = self.row(token)
        self.assertEqual((row["charge_mode"], row["charge_id"], row["transfer_id"]), ("destino", None, None))
        self.charges[f"ch_dest{n}"] = {"id": f"ch_dest{n}", "object": "charge", "amount": 5000, "payment_intent": row["payment_intent"],
                                       "transfer": f"tr_dest{n}", "transfer_data": {"destination": ACCT}}
        self.txn("transfer", -5000, {"id": f"tr_dest{n}", "object": "transfer", "amount": 5000, "currency": "brl", "destination": ACCT,
                                     "destination_payment": f"py_dest{n}", "source_transaction": f"ch_dest{n}",
                                     "source_type": "card", "transfer_group": f"group_ch_dest{n}", "reversed": False}, account=None)
        self.txn("application_fee", 125, {"id": f"fee_dest{n}", "object": "application_fee", "account": ACCT,
                                          "charge": f"py_dest{n}", "amount": 125}, account=None)
        self.txn("payment", 5000, {"id": f"py_dest{n}", "object": "charge", "source_transfer": f"tr_dest{n}"}, app_fee=125)
        return token

    def assert_destination_linked(self, token, n):
        row = self.row(token)
        self.assertEqual((row["charge_id"], row["transfer_id"], row["dest_payment"], row["app_fee_id"]),
                         (f"ch_dest{n}", f"tr_dest{n}", f"py_dest{n}", f"fee_dest{n}"))
        self.assertEqual((row["stripe_fee_cents"], row["net_cents"]), (0, 4875))
        self.assertEqual({r["kind"] for r in self.ledger_rows() if r["donation_id"] == token}, {"repasse", "taxa_site", "contribuicao"})
        self.assertEqual(self.issues(), [])

    def test_transfer_object_links_through_the_expanded_source_charge(self):
        cid = self.opened()
        self.owner.post(f"/ademir/arrecadacao/fila/{cid}", data={"csrf_token": "tok", "acao": "cobranca", "charge_mode": "destino"})
        token = self.destination_paid(cid, 1)
        self.assertEqual(self.recon()["ok"], 3)
        transfers = [c for c in self.recon_calls if c["account"] is None and c["q"].get("type") == "transfer"]
        self.assertEqual(transfers[0]["expand"], ["data.source", "data.source.source_transaction"])
        fees = [c for c in self.recon_calls if c["account"] is None and c["q"].get("type") == "application_fee"]
        self.assertEqual(fees[0]["expand"], ["data.source"])
        self.assertEqual([c for c in self.recon_calls if c["path"] == "charges"], [])     # veio expandida: nenhuma leitura a mais
        self.assert_destination_linked(token, 1)

    def test_transfer_with_only_the_charge_id_reads_the_charge(self):
        cid = self.opened()
        self.owner.post(f"/ademir/arrecadacao/fila/{cid}", data={"csrf_token": "tok", "acao": "cobranca", "charge_mode": "destino"})
        token = self.destination_paid(cid, 1)
        self.expand_nested = False                                          # a Stripe devolve só o id da cobrança
        self.fail_at = {2}                                                  # e a leitura da cobrança falha na primeira vez
        t = int(time.time())
        self.assertEqual(self.recon(now=t)["falhou"], 1)
        self.assertEqual(self.recon_calls[1], {"path": "charges", "q": {"id": "ch_dest1"}, "account": None})
        self.assertEqual([r for r in self.ledger_rows() if r["kind"] == "repasse"], [])   # a página não ficou pela metade
        self.fail_at = set()
        self.recon(now=t + frc.RETRY)
        self.assert_destination_linked(token, 1)
        # a próxima leitura (com folga de uma hora) já acha pela cobrança gravada, sem ler a cobrança de novo
        self.recon_calls.clear()
        self.recon(now=t + 26 * 3600)
        self.assertEqual([c for c in self.recon_calls if c["path"] == "charges"], [])
        self.assert_destination_linked(token, 1)


class PayoutPagesTest(ReconBase):
    def test_long_payout_is_linked_only_after_its_last_page(self):
        cid = self.opened()
        t = int(time.time())
        tokens = [self.paid(cid) for _ in range(6)]
        txns = [self.charge_txn(token, created=t - 20 * 3600 + i * 7200) for i, token in enumerate(tokens)]
        self.recon(now=t)                                                   # o extrato do dia, ainda sem saque
        self.payout("po_longo", txns)                                       # 6 movimentos: 3 páginas de 2
        with patch("fund_recon.PAGE", 2), patch("fund_recon.MAX_PAGES", 2):
            self.recon(now=t + 25 * 3600)
            p = dict(self.one("SELECT * FROM fund_payouts WHERE id='po_longo'"))
            self.assertIsNone(p["linked"])                                  # faltou uma página: não está ligado
            self.assertIsNotNone(p["link_after"])
            banked = [self.row(x)["banked_cents"] for x in tokens]
            self.assertEqual(sum(1 for b in banked if b), 4)
            self.recon_calls.clear()
            self.recon(now=t + 50 * 3600)                                   # a rodada seguinte continua do ponto onde parou
        reads = [c for c in self.recon_calls if c["q"].get("payout") == "po_longo"]
        self.assertEqual(len(reads), 1)
        self.assertEqual(reads[0]["q"]["starting_after"], p["link_after"])
        p = dict(self.one("SELECT * FROM fund_payouts WHERE id='po_longo'"))
        self.assertIsNotNone(p["linked"])
        self.assertIsNone(p["link_after"])
        self.assertEqual(self.one("SELECT COUNT(*) AS n FROM fund_ledger WHERE payout_id='po_longo'")["n"], 6)
        for token, txn in zip(tokens, txns):
            row = self.row(token)
            self.assertEqual((row["payout_id"], row["banked_cents"]), ("po_longo", txn["net"]))
        # ligado: não é lido de novo
        self.recon_calls.clear()
        self.recon(now=t + 75 * 3600)
        self.assertEqual([c for c in self.recon_calls if c["q"].get("payout") == "po_longo"], [])


class TextTest(ReconBase):
    def test_no_inline_handlers_and_bell_text(self):
        cid = self.opened()
        self.cx("payout.failed", self.payout_obj("po_f", "failed"))
        for client, path in ((self.owner, "/ademir/arrecadacao/repasses"), (self.beto, f"/campanhas/{cid}/painel"), (self.ana, self.home)):
            with self.subTest(path=path):
                html = client.get(path).get_data(as_text=True)
                self.assertIsNone(HANDLER.search(html))
        page = self.ana.get("/comunidade/avisos").get_data(as_text=True)
        self.assertIn("para a conta bancária falhou", page)
        self.assertIn(f'href="/comunidade/g/{self.slug}/arrecadacao"', page)
