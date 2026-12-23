"""Arrecadação, etapa 13: o painel da campanha e as métricas.

Stripe sempre simulada (billing._stripe trocado); webhooks assinados de verdade. Ana é a responsável pela página (tem
tesouraria); Beto é da equipe com arrecadação e tesouraria; Caio tem conta e não é da equipe (nos testes em que vira "só
arrecadação", ganha o papel com essa única permissão); o dono do site é o usuário 1; o visitante não tem conta.
"""
import csv
import io
import re
import time
from unittest.mock import patch

import fund_give as fg
import fund_panel as fpn
import fund_refunds as frf
from core import get_db
from test_fund_connect import ACCT
from test_fund_refunds import RefundBase

HANDLER = re.compile(r"<[a-zA-Z][^<>]*\son[a-z]+\s*=", re.I)


class PanelBase(RefundBase):
    def panel(self, cid, client=None, expect=200):
        r = (client or self.beto).get(f"/campanhas/{cid}/painel")
        self.assertEqual(r.status_code, expect, r.get_data(as_text=True)[-2000:])
        return r.get_data(as_text=True)

    def only_fundraising(self, uid=4):
        """Caio passa a ser da equipe só com a permissão de arrecadação."""
        self.run_sql("INSERT INTO staff_roles(group_id,name,perms,created) VALUES(?,?,?,0)", (self.gid, "Só arrecadação", "arrecadacao"))
        self.run_sql("""INSERT INTO staff_members(group_id,user_id,role_id,status,invited_by,created)
                        SELECT ?,?,id,'ativo',2,0 FROM staff_roles WHERE group_id=? AND name='Só arrecadação'""", (self.gid, uid, self.gid))

    def csv_rows(self, cid, client=None):
        r = (client or self.beto).get(f"/campanhas/{cid}/painel/contribuicoes.csv")
        self.assertEqual(r.status_code, 200)
        text = r.get_data(as_text=True)
        self.assertTrue(text.startswith("\ufeff"))
        return r, list(csv.reader(io.StringIO(text[1:])))

    def context(self, cid, uid=3):
        with self.app.test_request_context():
            db = get_db()
            user = dict(db.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone())
            camp = fpn.fund_page.load(db, cid)
            return fpn.context(db, camp, user, fpn.viewer(db, camp, user))


class AccessTest(PanelBase):
    def test_team_treasury_and_site_owner_open_it_and_the_others_get_404(self):
        cid = self.opened()
        for client in (self.ana, self.beto, self.owner):
            with self.subTest(client=client):
                r = client.get(f"/campanhas/{cid}/painel")
                self.assertEqual(r.status_code, 200)
                self.assertEqual(r.headers["X-Robots-Tag"], "noindex")
                self.assertEqual(r.headers["Cache-Control"], "private, no-store")
        for client in (self.visitor, self.caio):
            with self.subTest(client=client):
                self.assertEqual(client.get(f"/campanhas/{cid}/painel").status_code, 404)
                self.assertEqual(client.get(f"/campanhas/{cid}/painel/contribuicoes.csv").status_code, 404)
        self.assertEqual(self.beto.get("/campanhas/9999/painel").status_code, 404)
        self.only_fundraising()
        self.assertEqual(self.caio.get(f"/campanhas/{cid}/painel").status_code, 200)
        # a planilha é só da tesouraria: nem arrecadação, nem o dono do site (que age pelo /ademir)
        for client in (self.caio, self.owner):
            self.assertEqual(client.get(f"/campanhas/{cid}/painel/contribuicoes.csv").status_code, 404)
        self.assertEqual(self.ana.get(f"/campanhas/{cid}/painel/contribuicoes.csv").status_code, 200)

    def test_module_off_hides_it_unless_the_campaign_has_money(self):
        cid = self.opened()
        self.policy(enabled=False)
        self.panel(cid, self.beto, expect=404)
        self.panel(cid, self.owner)
        self.policy(enabled=True)
        self.paid(cid)
        self.policy(enabled=False)
        self.assertIn("Recebido", self.panel(cid, self.beto))

    def test_no_inline_handlers_for_any_role(self):
        cid = self.opened()
        token = self.paid(cid, meio="card")
        self.ask_refund(token)
        self.dispute(token)
        self.only_fundraising()
        for client in (self.ana, self.beto, self.caio, self.owner):
            with self.subTest(client=client):
                html = self.panel(cid, client)
                self.assertIsNone(HANDLER.search(html))
                self.assertNotIn('d=""', html)                   # nenhum ícone vazio


class TotalsTest(PanelBase):
    def test_received_is_the_sum_minus_refunds_minus_disputes(self):
        cid = self.opened()
        a = self.paid(cid, valor="5000")
        b = self.paid(cid, valor="outro", outro="80,00", meio="card")
        c = self.paid(cid, valor="outro", outro="30,00")
        self.church_refund(cid, a, valor="20,00")
        now = int(time.time())
        self.dispute(b, "charge.dispute.funds_withdrawn", now, moves=(-8000,))
        led = self.context(cid)["led"]
        gross = sum(self.row(t)["total_cents"] for t in (a, b, c))
        self.assertEqual((led["n"], led["gross"], led["refunded"], led["disputed"]), (3, gross, 2000, 8000))
        self.assertEqual(led["kept"], gross - 2000 - 8000)
        self.assertEqual(led["kept"], self.totals(cid)["cents"])                       # o mesmo número da barra da página
        with self.app.test_request_context():
            self.assertEqual(led["kept"], frf.ledger(get_db(), cid)["kept"])           # e da tela da tesouraria
        fees = sum(self.row(t)["fee_cents"] for t in (a, b, c))
        back = self.one("SELECT COALESCE(SUM(fee_back_cents),0) AS n FROM fund_adjustments")["n"]
        self.assertGreater(back, 0)                                                     # o reembolso devolveu parte da taxa
        self.assertEqual(led["fee_kept"], fees - back)
        self.assertEqual(led["after_fee"], led["kept"] - led["fee_kept"])
        html = self.panel(cid)
        for piece in (fg.money(gross), "− R$ 20,00", "− R$ 80,00", fg.money(led["kept"]), fg.money(led["after_fee"]),
                      "Recebido pela campanha (2)", "Pagamentos confirmados (3)", "Taxa da Bíblia de Bolso (2,50%)"):
            self.assertIn(piece, html)
        # o que depende da conciliação (etapa 15) não ganha número
        self.assertEqual(html.count("Aparece depois da primeira conciliação"), 3)
        for label in ("Tarifas da Stripe", "Na conta da igreja", "Em trânsito para o banco"):
            self.assertRegex(html, label + r"</span><span class=\"pn-later\">")

    def test_plan_fills_in_the_order_of_the_items(self):
        items = [{"label": "Telhas", "planned_cents": 2_400_000}, {"label": "Mão de obra", "planned_cents": 1_250_000},
                 {"label": "Calhas", "planned_cents": 550_000}]
        out = fpn.plan(items, 0, 2_500_000)
        self.assertEqual([i["got"] for i in out["rows"]], [2_400_000, 100_000, 0])
        self.assertTrue(out["rows"][0]["full"])
        self.assertEqual((out["planned"], out["got"], out["extra"]), (4_200_000, 2_500_000, 0))
        over = fpn.plan(items, 100_000, 4_400_000)
        self.assertEqual([i["got"] for i in over["rows"]], [2_400_000, 1_250_000, 550_000, 100_000])
        self.assertEqual(over["extra"], 100_000)
        cid = self.opened()
        self.paid(cid)
        html = self.panel(cid)
        self.assertIn("Telhas e estrutura de madeira</td><td class=\"r num\">R$ 24.000</td><td class=\"r num\">R$ 50</td>", html)
        self.assertIn("Mão de obra</td><td class=\"r num\">R$ 12.500</td><td class=\"r num\">R$ 0</td>", html)

    def test_no_contributions_state(self):
        cid = self.opened()
        html = self.panel(cid)
        self.assertIn("Ainda não houve contribuições. Compartilhe o cartaz no próximo culto.", html)
        self.assertIn("Baixar o cartaz", html)
        self.assertIn(f'href="/campanhas/{cid}/cartaz"', html)
        self.assertIn("Tudo em dia. Nenhuma contestação, pedido ou prazo perto.", html)
        self.assertNotIn("<svg viewBox=\"0 0 560", html)                                  # sem gráfico vazio

    def test_test_data_stays_out_of_the_numbers(self):
        cid = self.opened()
        self.paid(cid)
        self.assertIn("Ambiente de teste: estes números são de contribuições de teste.", self.panel(cid))
        with patch("fund_connect.live", return_value=1):       # em produção, a contribuição de teste fica fora
            html = self.panel(cid)
        self.assertIn("Contribuições de teste não entram nestes números.", html)
        self.assertIn("Pagamentos confirmados (0)</span><span class=\"num\">R$ 0,00", html)


class SmallCountTest(PanelBase):
    def test_small_counts_say_less_than_five(self):
        self.assertEqual([fpn.small(n) for n in (0, 1, 4, 5, 1234)], ["0", "menos de 5", "menos de 5", "5", "1.234"])
        cid = self.opened()
        self.paid(cid, de="whatsapp")
        self.paid(cid, de="whatsapp", meio="card")
        html = self.panel(cid)
        origins = html[html.index('id="or-h"'):html.index('id="pm-h"')]
        self.assertIn("WhatsApp</span>", origins)
        self.assertIn('<span class="v">menos de 5</span>', origins)
        self.assertNotIn("%</small>", origins)
        methods = html[html.index('id="pm-h"'):html.index('id="fu-h"')]
        self.assertIn("Pix · menos de 5", methods)
        self.assertIn("Cartão: menos de 5", methods)
        self.assertNotIn("R$ 50", methods)                                     # valor de um grupo pequeno não aparece
        funnel = html[html.index('id="fu-h"'):html.index('id="pl-h"')]
        self.assertIn("<b>menos de 5</b>", funnel)
        self.assertNotIn("% de quem", funnel)

    def test_five_or_more_show_the_count_and_the_share(self):
        cid = self.opened()
        for _ in range(5):
            self.paid(cid, de="cartaz")
        self.paid(cid, de="feed", meio="card")
        html = self.panel(cid)
        origins = html[html.index('id="or-h"'):html.index('id="pm-h"')]
        self.assertIn('QR do cartaz</span><span class="t" aria-hidden="true"><b style="width:100.0%"></b></span><span class="v">5 <small>83%</small>', origins)
        self.assertIn('Feed da comunidade</span><span class="t" aria-hidden="true"><b style="width:4%"></b></span><span class="v">menos de 5</span>', origins)
        methods = html[html.index('id="pm-h"'):html.index('id="fu-h"')]
        self.assertNotIn("R$", methods)                       # o valor do Pix revelaria o do cartão (total − Pix)
        self.assertIn("Cartão: menos de 5", methods)
        self.assertIn("Pix: 5", methods)
        self.assertIn("os valores por meio não aparecem", methods)
        for _ in range(5):
            self.paid(cid, meio="card", valor="outro", outro="20,00")
        methods = self.panel(cid)
        methods = methods[methods.index('id="pm-h"'):methods.index('id="fu-h"')]
        self.assertIn("Pix: R$ 250,00", methods)
        self.assertIn("Cartão: R$ 150,00", methods)
        typical = self.context(cid)["typical"]
        self.assertEqual(typical["median"], 5000)


class PrivacyTest(PanelBase):
    def test_fundraising_only_never_sees_who_gave_nor_single_values(self):
        cid = self.opened()
        token = self.paid(cid, mostrar="igreja", nome="Marta Lima", valor="outro", outro="123,45", meio="card")
        self.ask_refund(token)
        self.dispute(token)
        self.only_fundraising()
        receipt = self.row(token)["receipt_no"]
        html = self.panel(cid, self.caio)
        for secret in ("Marta Lima", receipt, token, "marta@example.invalid", "quemdeu@example.invalid",
                       "contribuicoes.csv", "Últimas contribuições", "Responder na Stripe", "Reembolsar R$",
                       f"/campanhas/{cid}/contribuicoes"):
            self.assertNotIn(secret, html, secret)
        # os números são somas (o mesmo total da página pública); o valor de uma contestação ou de um pedido não aparece
        todo = html[html.index('id="todo-h"'):html.index('id="ritmo-h"')]
        self.assertNotIn("R$", todo)
        self.assertNotIn("Contribuí duas vezes", todo)                                     # o motivo do pedido fica com a tesouraria
        self.assertNotIn("Pagamentos confirmados (", html)                                 # sem contagem exata abaixo de 5
        self.assertIn("A tesouraria tem 1 contestação e 1 pedido de reembolso para responder.", html)
        self.assertIn("Dias com menos de 5 contribuições têm a mesma barra baixa.", html)  # o gráfico conta, não soma
        self.assertIn("sem quem contribuiu e sem valores individuais", html)
        # a tesouraria vê o nome que a pessoa deixou, o valor e o número do recibo; nunca o código nem o e-mail
        html = self.panel(cid, self.beto)
        for piece in ("Marta Lima", receipt, "R$ 123,45", "Responder na Stripe", "Recusar com motivo", "Últimas contribuições",
                      f'href="/campanhas/{cid}/painel/contribuicoes.csv"'):
            self.assertIn(piece, html)
        for secret in (token, "marta@example.invalid", "quemdeu@example.invalid"):
            self.assertNotIn(secret, html)

    def test_anonymous_stays_anonymous_for_the_treasury(self):
        cid = self.opened()
        self.paid(cid, mostrar="anonimo", nome="Pedro Souza")
        html = self.panel(cid, self.beto)
        self.assertNotIn("Pedro Souza", html)
        self.assertIn("<b>Anônimo</b>", html)


class CsvTest(PanelBase):
    def test_csv_has_the_receipt_number_and_never_the_code_or_the_email(self):
        cid = self.opened()
        named = self.paid(cid, mostrar="igreja", nome="Marta Lima")
        anon = self.paid(cid, mostrar="anonimo", nome="Pedro Souza", meio="card", de="cartaz")
        self.church_refund(cid, anon, valor="10,00")
        self.run_sql("UPDATE fund_donations SET name='=HYPERLINK(1)' WHERE id=?", (named,))
        r, rows = self.csv_rows(cid)
        self.assertEqual(r.headers["Content-Disposition"], f"attachment; filename=campanha-{cid}-contribuicoes.csv")
        self.assertEqual(r.headers["Cache-Control"], "private, no-store")
        self.assertEqual(tuple(rows[0]), fpn.CSV_HEAD)
        body = {row[0]: dict(zip(rows[0], row)) for row in rows[1:]}
        self.assertEqual(set(body), {self.row(named)["receipt_no"], self.row(anon)["receipt_no"]})
        first, second = body[self.row(named)["receipt_no"]], body[self.row(anon)["receipt_no"]]
        self.assertEqual(first["nome"], "'=HYPERLINK(1)")                          # sem fórmula na planilha
        self.assertEqual((second["nome"], second["meio"], second["origem"]), ("Anônimo", "Cartão", "QR do cartaz"))
        self.assertEqual((second["valor_pago_brl"], second["reembolsado_brl"], second["recebido_brl"]), ("50.00", "10.00", "40.00"))
        self.assertEqual(first["taxa_do_site_brl"], "1.25")
        text = "\n".join(",".join(row) for row in rows)
        for secret in (named, anon, "marta@example.invalid", "quemdeu@example.invalid", "Pedro Souza"):
            self.assertNotIn(secret, text)
        self.assertIn("arrecadacao_planilha", [r["action"] for r in self.query("SELECT action FROM staff_log WHERE group_id=?", (self.gid,))])


class FunnelTest(PanelBase):
    def test_sheet_opens_are_counted_by_day_and_source_without_the_team(self):
        cid = self.opened()
        page = self.page_url(cid)
        self.visitor.get(page + "?de=whatsapp")
        self.visitor.get(f"/campanhas/{cid}/contribuir?valor=5000&meio=pix&de=whatsapp")               # passo 2 sem script
        self.visitor.get(f"/campanhas/{cid}/contribuir/conta?valor=5000&meio=pix&de=whatsapp&abrir=1")   # "Continuar" com script
        self.visitor.get(f"/campanhas/{cid}/contribuir/conta?valor=5000&meio=pix&de=whatsapp")           # só o resumo: não conta
        self.visitor.get(f"/campanhas/{cid}/contribuir/conta?valor=1&meio=pix&abrir=1")                 # valor recusado: não conta
        self.ana.get(f"/campanhas/{cid}/contribuir?valor=5000&meio=pix&de=whatsapp")                    # equipe: não conta
        self.visitor.get(f"/campanhas/{cid}/contribuir?valor=5000&meio=pix", headers={"DNT": "1"})       # não acompanhar
        self.visitor.get(f"/campanhas/{cid}/contribuir?valor=5000&meio=pix", headers={"User-Agent": "Googlebot/2.1"})
        rows = {r["source"]: (r["views"], r["sheet_opens"]) for r in self.query("SELECT * FROM fund_source_daily WHERE campaign_id=?", (cid,))}
        self.assertEqual(rows, {"whatsapp": (1, 2)})
        self.paid(cid, de="whatsapp")
        self.give(cid)                                                          # foi ao pagamento e não pagou (ainda)
        steps = self.context(cid)["funnel"]["steps"]
        self.assertEqual([s["label"] for s in steps], ["Visitas à página", "Abriram a folha de contribuição",
                                                       "Foram para a página de pagamento", "Pagaram"])
        self.assertEqual([s["count"] for s in steps], ["menos de 5"] * 4)

    def test_denominators_are_written(self):
        cid = self.opened()
        self.run_sql("INSERT INTO fund_source_daily(campaign_id,day,source,views,sheet_opens) VALUES(?,?,?,?,?)", (cid, "2026-12-20", "whatsapp", 200, 40))
        for _ in range(6):
            self.paid(cid)
        for _ in range(4):
            token = self.give(cid)
            self.run_sql("UPDATE fund_donations SET status='expired' WHERE id=?", (token,))
        html = self.panel(cid)
        funnel = html[html.index('id="fu-h"'):html.index('id="pl-h"')]
        for piece in ("<b>200</b>", "<b>40</b>", "20% das visitas", "<b>10</b>", "25% de quem abriu a folha", "<b>6</b>",
                      "60% de quem foi ao pagamento", "menos de 5 não concluíram: menos de 5 Pix venceram ou não foram pagos."):
            self.assertIn(piece, funnel, piece)

    def test_counting_start_is_said_when_the_campaign_is_older(self):
        cid = self.opened()
        self.run_sql("UPDATE fund_settings SET value='2099-01-01' WHERE key='sheet_opens_since'")
        self.assertIn("Quem abriu a folha é contado desde 01/01/2099", self.panel(cid))


class TodoTest(PanelBase):
    def test_refund_request_and_dispute_lead_to_the_action(self):
        cid = self.opened()
        token = self.paid(cid, meio="card")
        self.ask_refund(token)
        req = self.request_row(token)
        html = self.panel(cid)
        self.assertIn("Pedido de reembolso de R$ 50,00:", html)
        self.assertIn(f'action="/campanhas/{cid}/pedidos/{req["id"]}"', html)
        self.assertIn(f'href="/campanhas/{cid}/contribuicoes#pedido-{req["id"]}"', html)
        self.assertIn("Responda até", html)
        self.dispute(token)
        html = self.panel(cid)
        self.assertIn("Contestação de R$ 50,00</b> num pagamento com cartão", html)
        self.assertIn('href="https://dashboard.stripe.com/test/disputes/dp_1"', html)
        self.assertLess(html.index("Contestação de R$ 50,00"), html.index("Pedido de reembolso"))
        self.assertLess(html.index('id="todo-h"'), html.index('id="mo-h"'))       # começa pelo que precisa de você
        # aceitar pelo painel reembolsa o que sobrou (a mesma rota da tesouraria)

    def test_comments_waiting_and_reported_prayers(self):
        cid = self.opened()
        anchor = self.one("SELECT anchor_post_id FROM fund_talk WHERE campaign_id=?", (cid,))["anchor_post_id"]
        for body in ("Primeiro", "Segundo"):
            self.run_sql("INSERT INTO post_comments(post_id,user_id,body,created,hidden) VALUES(?,4,?,?,2)", (anchor, body, int(time.time())))
        self.run_sql("INSERT INTO fund_prayers(campaign_id,user_id,body,created) VALUES(?,4,'Senhor, abençoe esta obra.',?)", (cid, int(time.time())))
        pid = self.one("SELECT id FROM fund_prayers")["id"]
        self.run_sql("INSERT INTO community_reports(kind,target_id,reporter_id,reason,created,group_id) VALUES('oracao_campanha',?,2,'spam',?,?)",
                     (pid, int(time.time()), self.gid))
        html = self.panel(cid, self.ana)
        self.assertIn("2 comentários esperando aprovação.", html)
        self.assertIn("?aba=comentarios#comentarios", html)
        self.assertIn("1 oração denunciada.", html)
        self.assertIn(f"?oracao={pid}#oracao-{pid}", html)
        self.assertIn('<span aria-hidden="true">2</span>', html)                  # a contagem na aba
        # a página da igreja: a faixa da equipe com os comentários e o painel
        church = self.ana.get(f"/comunidade/g/{self.slug}").get_data(as_text=True)
        self.assertIn("Você é da equipe de arrecadação.", church)
        self.assertIn("tem 2 comentários esperando aprovação", church)
        self.assertIn(f'href="/campanhas/{cid}/painel"', church)

    def test_stripe_pending_and_all_clear(self):
        cid = self.opened()
        html = self.panel(cid)
        self.assertIn("Tudo em dia.", html)
        self.assertEqual(self.hook("account.updated", self.account_obj(charges=False, due=("external_account",))), 204)
        html = self.panel(cid)
        self.assertIn("A Stripe pede: cadastrar a conta bancária da igreja.", html)
        self.assertIn("As contribuições estão pausadas até isso ser resolvido.", html)
        self.assertIn(f'href="/comunidade/g/{self.slug}/arrecadacao#stripe"', html)
        self.assertNotIn("Tudo em dia.", html)

    def test_signature_waiting(self):
        cid = self.sent()
        html = self.panel(cid, self.ana)
        self.assertIn("Aguardando a assinatura do responsável.", html)
        self.assertIn("Ler e assinar o termo", html)
        self.assertIn("Ver o termo", self.panel(cid, self.beto))


class LinksTest(PanelBase):
    def test_panel_link_for_the_team_on_the_campaign_page_church_page_and_wizard(self):
        cid = self.opened()
        link = f'href="/campanhas/{cid}/painel"'
        for client in (self.ana, self.beto):
            self.assertIn(link, client.get(self.page_url(cid)).get_data(as_text=True))
        for client in (self.visitor, self.caio):
            page = client.get(self.page_url(cid)).get_data(as_text=True)
            self.assertNotIn(link, page)
            self.assertNotIn("/painel", client.get(f"/comunidade/g/{self.slug}").get_data(as_text=True))
        self.assertIn(link, self.ana.get(f"/comunidade/g/{self.slug}").get_data(as_text=True))
        self.assertIn(link, self.ana.get(f"/campanhas/{cid}/criar/7").get_data(as_text=True))
        self.assertIn(link, self.ana.get(f"/comunidade/g/{self.slug}/arrecadacao").get_data(as_text=True))


class TripsTest(PanelBase):
    def test_trips_to_the_database_do_not_grow_with_the_contributions(self):
        cid = self.opened()
        self.paid(cid)

        def count():
            with self.app.test_request_context():
                db = get_db()
                user = dict(db.execute("SELECT * FROM users WHERE id=3").fetchone())
                camp = fpn.fund_page.load(db, cid)
                role = fpn.viewer(db, camp, user)
                statements = []
                db.set_trace_callback(statements.append)
                try:
                    fpn.context(db, camp, user, role)
                finally:
                    db.set_trace_callback(None)
                return statements

        few = count()
        for _ in range(7):
            self.paid(cid, meio="card")
        many = count()
        self.assertEqual(len(few), len(many), many)
        self.assertLessEqual(len(many), 16, many)
