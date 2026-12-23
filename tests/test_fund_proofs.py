"""Arrecadação, etapa 14: a prestação de contas.

Stripe sempre simulada (billing._stripe trocado); webhooks assinados de verdade; e-mail simulado. Ana é a responsável pela
página (tem tesouraria); Beto é da equipe com arrecadação e tesouraria; Caio tem conta e não é da equipe (nos testes em que
vira "só arrecadação", ganha o papel com essa única permissão); o dono do site é o usuário 1; o visitante não tem conta.
"""
import csv
import io
import re
import time
from datetime import datetime, time as dtime, timedelta
from unittest.mock import patch

from PIL import Image
from werkzeug.datastructures import MultiDict

import fund_campaigns as fcamp
import fund_notices as fn
import fund_proofs as fpr
import fund_states as fst
import fundraising as fr
from core import get_db
from test_fund_campaigns import picture
from test_fund_panel import HANDLER, PanelBase

PDF = b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n"


class ProofBase(PanelBase):
    def setUp(self):
        super().setUp()
        self.n_sent = 0

    # ── atalhos
    def person(self, name, birth="1990-01-01"):
        """Uma conta com nome e data de nascimento."""
        self.n_sent += 1
        sub = f"q{self.n_sent}"
        with self.app.app_context():
            db = get_db()
            with db:
                uid = db.execute("INSERT INTO users(google_sub,email,name,phone_e164) VALUES(?,?,?,?)",
                                 (sub, f"{sub}@example.invalid", name, f"+5521911{self.n_sent:06d}")).lastrowid
                db.execute("INSERT INTO user_profiles(user_id,handle,display_name) VALUES(?,?,?)", (uid, sub, name))
                db.execute("INSERT INTO social_prefs(user_id,birthdate) VALUES(?,?)", (uid, birth))
        return uid

    def pform(self, **over):
        data = {"csrf_token": "tok", "acao": "publicar", "kind": "nota", "amount": "5,00", "paid_on": fcamp.today().isoformat(),
                "bucket": "", "supplier": "Cerâmica Paulista Ltda", "doc": "11.222.333/0001-81", "description": "Telhas, primeiro lote",
                "public": "1", "no_personal": "1", "nonce": ""}
        data.update(over)
        return data

    def items(self, cid):
        return [r["id"] for r in self.query("SELECT id FROM fund_plan_items WHERE campaign_id=? ORDER BY position", (cid,))]

    def send_proof(self, cid, client=None, raw=None, name="nota.pdf", expect=303, **over):
        """Publica um comprovante pela tela da tesouraria. Devolve a resposta."""
        data = self.pform(**over)
        if not data["bucket"]:
            data["bucket"] = str(self.items(cid)[0])
        pairs = MultiDict([(k, v) for k, v in data.items() if v is not None])
        pairs.add("file", (io.BytesIO(PDF if raw is None else raw), name))
        r = (client or self.ana).post(f"/campanhas/{cid}/comprovantes", data=pairs, content_type="multipart/form-data")
        self.assertEqual(r.status_code, expect, r.get_data(as_text=True)[-2500:])
        return r

    def expenses(self, cid):
        return [dict(r) for r in self.query("SELECT * FROM fund_expenses WHERE campaign_id=? ORDER BY id", (cid,))]

    def summary(self, cid, today=None):
        with self.app.test_request_context():
            db = get_db()
            return fpr.summary(db, fcamp.campaign(db, cid), today=today)

    def contas(self, cid, client=None, expect=200, query=""):
        path = self.page_url(cid) + "/contas" + query
        r = (client or self.visitor).get(path)
        self.assertEqual(r.status_code, expect, r.get_data(as_text=True)[-2000:])
        return r.get_data(as_text=True) if expect == 200 else r

    def ended(self, cid, valor="5000", n=1):
        """Campanha que recebeu e encerrou (o encerramento chega na etapa 17: aqui, direto no banco)."""
        for _ in range(n):
            self.paid(cid, valor=valor)
        self.run_sql("UPDATE fund_campaigns SET status='encerrada', status_at=? WHERE id=?", (int(time.time()), cid))

    def deadline(self, cid):
        with self.app.app_context():
            db = get_db()
            return fpr.rules(db, fcamp.campaign(db, cid))["deadline"]

    def at(self, day, hour=12):
        return int(datetime.combine(day, dtime(hour, 0), fr.BRT).timestamp())

    def tick(self, now):
        with self.app.test_request_context():
            return fpr.tick(get_db(), now=now)

    def bells(self, kind, cid=None):
        sql, args = "SELECT * FROM notifications WHERE kind=?", [kind]
        if cid:
            sql += " AND ref=?"
            args.append(cid)
        return [dict(r) for r in self.query(sql + " ORDER BY id", args)]


class WhoSendsTest(ProofBase):
    def test_only_the_treasury_sends(self):
        cid = self.opened()
        self.paid(cid)
        for client in (self.ana, self.beto):
            with self.subTest(client=client):
                self.assertEqual(client.get(f"/campanhas/{cid}/comprovantes").status_code, 200)
        self.send_proof(cid, self.beto)
        # quem não é da equipe, quem tem só arrecadação e o dono do site (que age pelo /ademir) não enviam nem abrem a tela
        self.only_fundraising()
        for client in (self.caio, self.owner):
            with self.subTest(client=client):
                self.assertEqual(client.get(f"/campanhas/{cid}/comprovantes").status_code, 404)
                self.send_proof(cid, client, expect=404)
        r = self.visitor.post(f"/campanhas/{cid}/comprovantes", data={"csrf_token": "tok"})
        self.assertEqual(r.status_code, 302)
        self.assertIn("/entrar", r.headers["Location"])
        self.assertEqual(len(self.expenses(cid)), 1)
        # e não antes de a campanha abrir
        draft = self.new_draft()
        self.assertEqual(self.ana.get(f"/campanhas/{draft}/comprovantes").status_code, 404)

    def test_form_checks_and_files(self):
        cid = self.opened()
        self.paid(cid)
        before = self.one("SELECT count(*) AS n FROM fund_files")["n"]
        bad = (({"amount": ""}, "Escreva o valor pago"), ({"paid_on": (fcamp.today() + timedelta(days=2)).isoformat()}, "depois de hoje"),
               ({"bucket": "999999"}, "Escolha o item do plano"), ({"supplier": ""}, "Escreva quem recebeu"),
               ({"doc": "11.222.333/0001-00"}, "Confira o CNPJ"), ({"no_personal": None}, "Confira o arquivo e marque esta caixa"),
               ({"kind": "foto", "amount": "10,00"}, "não soma no comprovado"))
        for over, text in bad:
            with self.subTest(over=over):
                html = self.send_proof(cid, expect=400, **over).get_data(as_text=True)
                self.assertIn(text, html)
                self.assertIn('aria-invalid="true"', html)
                self.assertIn("Escolha o arquivo de novo", html)
        html = self.send_proof(cid, raw=b"isto nao e um arquivo", name="nota.txt", expect=400).get_data(as_text=True)
        self.assertIn("Envie o comprovante em PDF, JPG, PNG ou WEBP.", html)
        with patch.object(fpr, "PDF_MAX", 10):
            self.assertIn("O PDF passa de", self.send_proof(cid, expect=400).get_data(as_text=True))
        self.assertEqual(self.expenses(cid), [])
        self.assertEqual(self.one("SELECT count(*) AS n FROM fund_files")["n"], before)
        # foto com localização: gravada de novo, sem EXIF; foto da obra sem valor
        self.send_proof(cid, raw=picture(1200, 900, exif_gps=True), name="obra.jpg", kind="foto", amount="", supplier="")
        e = self.expenses(cid)[-1]
        f = self.one("SELECT mime, data FROM fund_files WHERE id=?", (e["file_id"],))
        self.assertEqual(f["mime"], "image/webp")
        self.assertFalse(Image.open(io.BytesIO(f["data"])).getexif())
        self.assertEqual(e["amount_cents"], 0)
        # CPF de pessoa física não é guardado
        self.send_proof(cid, kind="recibo", doc="123.456.789-09", supplier="Montador autônomo")
        self.assertEqual(self.expenses(cid)[-1]["supplier_doc"], "pf")
        self.assertNotIn("123.456.789-09", self.contas(cid))
        self.assertIn("Pessoa física, documento não exibido", self.contas(cid))
        # o mesmo envio duas vezes (toque duplo) grava uma vez
        n = len(self.expenses(cid))
        self.send_proof(cid, nonce="envio-1")
        self.send_proof(cid, nonce="envio-1")
        self.assertEqual(len(self.expenses(cid)), n + 1)

    def test_files_past_the_general_ceiling_reach_the_form(self):
        """O teto geral do site é 1 MB; a tela dos comprovantes aceita o que read_file aceita (PDF até 5 MB, foto até 15 MB)."""
        cid = self.opened()
        self.paid(cid)
        big = PDF + b"0" * (3 * 1024 * 1024)                       # ~3 MB: passa do teto geral e chega ao formulário
        self.send_proof(cid, raw=big, name="nota-grande.pdf")
        e = self.expenses(cid)[-1]
        self.assertEqual(self.one("SELECT length(data) AS n FROM fund_files WHERE id=?", (e["file_id"],))["n"], len(big))
        # PDF de 6 MB: quem recusa é a regra do comprovante, com a frase dela, não o servidor
        html = self.send_proof(cid, raw=PDF + b"0" * (6 * 1024 * 1024), name="nota.pdf", expect=400).get_data(as_text=True)
        self.assertIn("O PDF passa de 5 MB", html)
        # acima do teto da rota (15 MB e a folga do formulário): recusado antes de ler
        self.send_proof(cid, raw=PDF + b"0" * (fpr.IMAGE_MAX + 128 * 1024), name="nota.pdf", expect=413)
        self.assertEqual(len(self.expenses(cid)), 1)

    def test_step_five_cleanup_keeps_the_proof_files(self):
        cid = self.opened()
        self.paid(cid)
        self.send_proof(cid)
        fid = self.expenses(cid)[0]["file_id"]
        with self.app.test_request_context():
            db = get_db()
            camp = fcamp.campaign(db, cid)
            with db:      # a limpeza dos orçamentos que saíram do plano (etapa 5) roda com a lista vazia
                db.execute("""DELETE FROM fund_files WHERE campaign_id=? AND id NOT IN ('')
                              AND id NOT IN (SELECT file_id FROM fund_expenses WHERE campaign_id=?)""", (cid, cid))
        self.assertIsNotNone(self.one("SELECT id FROM fund_files WHERE id=?", (fid,)))


class SumTest(ProofBase):
    def test_sum_per_item_and_the_three_numbers(self):
        cid = self.opened()
        self.paid(cid, valor="5000")
        self.paid(cid, valor="outro", outro="80,00")
        one, two, three = self.items(cid)
        self.send_proof(cid, amount="30,00", bucket=str(one))
        self.send_proof(cid, amount="12,50", bucket=str(one), supplier="Madeireira Taquaral Ltda", description="Vigas")
        self.send_proof(cid, amount="7,00", bucket=str(two), kind="recibo", doc="", supplier="Pedreiro")
        self.send_proof(cid, raw=picture(1200, 900), name="obra.jpg", kind="foto", amount="", supplier="", bucket=str(two), description="Obra")
        self.send_proof(cid, amount="20,00", bucket="sobra", description="Pintura")
        gone = self.send_proof(cid, amount="99,00", bucket=str(three))
        e = self.expenses(cid)[-1]
        self.ana.post(f"/campanhas/{cid}/comprovantes", data={"csrf_token": "tok", "acao": "retirar", "id": e["id"], "motivo": "Nota da campanha errada"})
        self.assertEqual(self.expenses(cid)[-1]["status"], "retirado")
        s = self.summary(cid)
        self.assertEqual([i["proven"] for i in s["items"]], [4250, 700, 0])        # foto e retirado fora da soma
        self.assertEqual(s["surplus"]["proven"], 2000)
        self.assertEqual(s["proven"], 4250 + 700 + 2000)
        self.assertEqual(s["n_docs"], 4)
        self.assertEqual(s["n_photos"], 1)
        led = s["led"]
        self.assertEqual(s["net"], led["kept"] - led["fee_kept"])               # comprovado contra o que chegou à igreja
        self.assertEqual(s["missing"], s["net"] - s["proven"])
        self.assertEqual(s["items"][0]["got"], led["kept"])                      # recebido na ordem do plano
        html = self.contas(cid)
        for piece in ("Para onde foi o dinheiro", "A conta inteira", "Item por item", fr.money(led["kept"]), fr.money(s["net"]),
                      fr.money(s["proven"]), "R$ 30,00", "R$ 12,50", "Madeireira Taquaral Ltda", "CNPJ 11.222.333/0001-81", "sem valor",
                      "Contas parciais. A campanha está aberta", "Comprovado</span>", "Recebido</span>", "Planejado</span>"):
            self.assertIn(piece, html)
        self.assertNotIn("R$ 99,00", html)
        self.assertIsNone(HANDLER.search(html))
        # o painel: comprovado por item e comprovantes a enviar
        panel = self.panel(cid)
        self.assertIn('<th scope="col" class="r">Comprovado</th>', panel)
        self.assertIn("Telhas e estrutura de madeira</td><td class=\"r num\">R$ 24.000</td><td class=\"r num\">R$ 130</td><td class=\"r num\">R$ 42,50</td>", panel)
        self.assertIn("ainda sem comprovante.", panel)
        self.assertIn(f'href="/campanhas/{cid}/comprovantes#adicionar"', panel)
        self.assertIn("Prestação de contas", panel)
        # a planilha aberta, com fórmula escapada
        self.send_proof(cid, amount="1,00", supplier="=HYPERLINK(1)", description="Teste")
        r = self.visitor.get(self.page_url(cid) + "/contas?formato=csv")
        rows = list(csv.reader(io.StringIO(r.get_data(as_text=True)[1:])))
        self.assertEqual(rows[0], list(fpr.CSV_HEAD))
        self.assertIn("'=HYPERLINK(1)", [x[3] for x in rows])
        self.assertEqual(len(rows) - 1, 6)


class PublicFileTest(ProofBase):
    def test_file_not_public_stays_out_of_the_public_page(self):
        cid = self.opened()
        self.paid(cid)
        self.send_proof(cid, amount="3,00", public=None, no_personal=None, supplier="Loja Privada")
        e = self.expenses(cid)[0]
        url = f"/campanhas/{cid}/contas/{e['id']}/arquivo"
        html = self.contas(cid)
        self.assertNotIn(url, html)
        self.assertIn("A igreja não publicou o arquivo. O valor entra na conta.", html)
        self.assertIn("R$ 3,00", html)
        for client in (self.visitor, self.caio):
            self.assertEqual(client.get(url).status_code, 404)
        for client in (self.ana, self.beto, self.owner):
            self.assertEqual(client.get(url).status_code, 200)
        rows = list(csv.reader(io.StringIO(self.visitor.get(self.page_url(cid) + "/contas?formato=csv").get_data(as_text=True)[1:])))
        self.assertEqual(rows[1][-1], "")
        # o público, com o arquivo publicado
        self.send_proof(cid, amount="4,00")
        pub = self.expenses(cid)[-1]
        r = self.visitor.get(f"/campanhas/{cid}/contas/{pub['id']}/arquivo")
        self.assertEqual((r.status_code, r.mimetype), (200, "application/pdf"))
        self.assertIn("attachment", r.headers["Content-Disposition"])
        self.assertEqual(r.headers["X-Content-Type-Options"], "nosniff")
        self.assertIn("sandbox", r.headers["Content-Security-Policy"])

    def test_reported_file_goes_off_the_air(self):
        cid = self.opened()
        self.paid(cid)
        self.send_proof(cid, amount="3,00")
        e = self.expenses(cid)[0]
        url = f"/campanhas/{cid}/contas/{e['id']}/arquivo"
        self.assertIn(url, self.contas(cid, self.caio))
        # outro motivo: uma denúncia não tira do ar
        r = self.caio.post(f"/campanhas/{cid}/contas/{e['id']}/denunciar", data={"csrf_token": "tok", "reason": "outro"})
        self.assertEqual(r.status_code, 303)
        self.assertEqual(self.visitor.get(url).status_code, 200)
        self.assertIn("Você denunciou este arquivo.", self.contas(cid, self.caio))
        # dados pessoais: sai do ar na hora, o valor continua na conta
        marta = self.person("Marta Silva")
        r = self.client(marta).post(f"/campanhas/{cid}/contas/{e['id']}/denunciar", data={"csrf_token": "tok", "reason": "dados_pessoais"})
        self.assertEqual(r.status_code, 303)
        self.assertEqual(self.visitor.get(url).status_code, 404)
        html = self.contas(cid)
        self.assertNotIn(url, html)
        self.assertIn("Este arquivo saiu do ar depois de uma denúncia.", html)
        self.assertEqual(self.summary(cid)["proven"], 300)
        self.assertEqual(self.ana.get(url).status_code, 200)            # a equipe ainda vê o próprio arquivo
        self.assertIn("Arquivo fora do ar por denúncia.", self.ana.get(f"/campanhas/{cid}/comprovantes").get_data(as_text=True))
        # na fila do dono do site, pelo fluxo de denúncias da comunidade
        admin = self.owner.get("/ademir/comunidade").get_data(as_text=True)
        self.assertIn("Dados pessoais à mostra", admin)
        self.assertIn(url, admin)
        self.assertIn(url, self.owner.get("/ademir/arrecadacao/contas").get_data(as_text=True))
        # o dono do site mantém: volta ao ar e as denúncias fecham
        r = self.owner.post("/ademir/comunidade", data={"csrf_token": "tok", "action": "manter", "kind": fpr.REPORT_KIND, "target": e["id"]})
        self.assertEqual(r.status_code, 303)
        self.assertEqual(self.visitor.get(url).status_code, 200)
        self.assertEqual(self.one("SELECT count(*) AS n FROM community_reports WHERE kind=? AND resolved=0", (fpr.REPORT_KIND,))["n"], 0)
        # e retira: sai do ar e quem denunciou recebe o aviso
        joana = self.person("Joana Lima")
        self.client(joana).post(f"/campanhas/{cid}/contas/{e['id']}/denunciar", data={"csrf_token": "tok", "reason": "falso"})
        self.owner.post("/ademir/comunidade", data={"csrf_token": "tok", "action": "retirar", "kind": fpr.REPORT_KIND, "target": e["id"]})
        self.assertEqual(self.visitor.get(url).status_code, 404)
        self.assertTrue(self.bells("denuncia_ok"))
        # sem conta, a denúncia pede para entrar
        r = self.visitor.post(f"/campanhas/{cid}/contas/{e['id']}/denunciar", data={"csrf_token": "tok", "reason": "outro"})
        self.assertEqual(r.status_code, 303)
        self.assertIn("/entrar", r.headers["Location"])


class LateTest(ProofBase):
    def test_late_accounts_block_a_new_campaign(self):
        cid = self.opened()
        self.ended(cid, valor="5000", n=2)
        late_day = self.deadline(cid) + timedelta(days=1)
        new = self.new_draft()
        self.fill_all(new)
        with patch("fund_proofs._today", return_value=late_day):
            self.assertEqual(self.summary(cid, today=late_day)["state"], "atrasada")
            r = self.send(new)
            self.assertEqual(r.status_code, 303)
            self.assertEqual(self.camp(new)["status"], "rascunho")
            html = self.html(new, 1)
            self.assertIn("Prestação de contas atrasada", html)
            self.assertIn(f'href="/campanhas/{cid}/comprovantes"', html)
            # a página da campanha mostra o atraso como fato, com as datas; o painel e o /ademir também
            page = self.get(self.visitor, self.page_url(cid))[1]
            self.assertIn("A igreja ainda não apresentou comprovantes de", page)
            self.assertIn(f"O prazo era {self.deadline(cid):%d/%m/%Y}.", page)
            self.assertIn("A igreja ainda não apresentou comprovantes de", self.contas(cid))
            self.assertIn("Contas atrasadas:", self.panel(cid))
            admin = self.owner.get("/ademir/arrecadacao/contas").get_data(as_text=True)
            self.assertIn("atrasada há 1 dia", admin)
            self.assertIn('<span class="n">1<span class="vh"> esperando</span></span>', admin)
            self.assertIsNone(HANDLER.search(admin))
            # com os comprovantes do mínimo, a campanha conclui e a igreja volta a enviar
            s = self.summary(cid, today=late_day)
            self.send_proof(cid, amount=fr.money_input(s["need"]))
            self.assertEqual(self.camp(cid)["status"], "concluida")
            r = self.send(new)
            self.assertEqual(r.status_code, 303)
            self.assertEqual(self.camp(new)["status"], "aguarda_responsavel")


class ConcludeTest(ProofBase):
    def test_concluded_only_with_the_minimum(self):
        cid = self.opened()
        self.ended(cid, valor="5000", n=2)
        s = self.summary(cid)
        self.assertEqual(s["min_pct"], 80)
        self.assertEqual(s["need"], -(-s["net"] * 80 // 100))
        with self.app.test_request_context():
            with self.assertRaises(fst.Refused) as ctx:
                fst.apply(get_db(), cid, "concluir", None)
        self.assertEqual(ctx.exception.code, "condicao")
        self.assertIn("Faltam", ctx.exception.text)
        # um centavo abaixo do mínimo não conclui, nem pelo agendador
        self.send_proof(cid, amount=fr.money_input(s["need"] - 1))
        self.assertEqual(self.camp(cid)["status"], "encerrada")
        self.tick(int(time.time()))
        self.assertEqual(self.camp(cid)["status"], "encerrada")
        # a foto da obra não ajuda
        self.send_proof(cid, raw=picture(1200, 900), name="obra.jpg", kind="foto", amount="", supplier="")
        self.assertEqual(self.camp(cid)["status"], "encerrada")
        # com o centavo que faltava, conclui na hora
        self.send_proof(cid, amount="0,01", description="Troco da nota")
        self.assertEqual(self.camp(cid)["status"], "concluida")
        self.assertEqual(self.one("SELECT count(*) AS n FROM fund_audit WHERE action='campanha_concluir' AND campaign_id=?", (cid,))["n"], 1)
        html = self.contas(cid)
        self.assertRegex(html, r"Contas apresentadas em \d\d/\d\d/\d{4}: 2 comprovantes cobrem (79|80)% do que chegou à igreja\.")
        # concluída: tirar o comprovante que segura o mínimo é recusado
        e = self.expenses(cid)[0]
        self.ana.post(f"/campanhas/{cid}/comprovantes", data={"csrf_token": "tok", "acao": "retirar", "id": e["id"], "motivo": "Nota errada da loja"})
        self.assertEqual(self.expenses(cid)[0]["status"], "publicado")

    def test_open_campaign_never_concludes_and_surplus_needs_the_note(self):
        cid = self.opened()
        self.paid(cid, valor="5000")
        s = self.summary(cid)
        self.send_proof(cid, amount=fr.money_input(s["net"]))
        self.assertEqual(self.camp(cid)["status"], "aberta")                # só encerrada conclui
        self.run_sql("UPDATE fund_campaigns SET goal_cents=1000, status='encerrada' WHERE id=?", (cid,))    # entrou mais que a meta
        self.tick(int(time.time()))
        self.assertEqual(self.camp(cid)["status"], "encerrada")
        html = self.ana.get(f"/campanhas/{cid}/comprovantes").get_data(as_text=True)
        self.assertIn("Escreva o que foi feito com a sobra antes de concluir.", html)
        r = self.ana.post(f"/campanhas/{cid}/comprovantes", data={"csrf_token": "tok", "acao": "sobra",
                                                                  "surplus_note": "Pintamos o salão de entrada com o que sobrou."})
        self.assertEqual(r.status_code, 303)
        self.assertEqual(self.camp(cid)["status"], "concluida")
        self.assertIn("Pintamos o salão de entrada com o que sobrou.", self.contas(cid))

    def test_concluded_over_the_goal_keeps_the_surplus_note(self):
        cid = self.opened()
        self.paid(cid, valor="5000")
        s = self.summary(cid)
        self.send_proof(cid, amount=fr.money_input(s["net"]))
        self.run_sql("UPDATE fund_campaigns SET goal_cents=1000, status='encerrada' WHERE id=?", (cid,))
        note = "Pintamos o salão de entrada com o que sobrou."
        self.ana.post(f"/campanhas/{cid}/comprovantes", data={"csrf_token": "tok", "acao": "sobra", "surplus_note": note})
        self.assertEqual(self.camp(cid)["status"], "concluida")
        html = self.ana.get(f"/campanhas/{cid}/comprovantes").get_data(as_text=True)
        self.assertRegex(html, r'<textarea id="f-surplus"[^>]* required>')
        # apagar o texto (ou deixar só espaços) é recusado: as contas concluídas não perdem a explicação da sobra
        for empty in ("", "   \n  "):
            r = self.ana.post(f"/campanhas/{cid}/comprovantes", data={"csrf_token": "tok", "acao": "sobra", "surplus_note": empty})
            self.assertEqual(r.status_code, 303)
            self.assertIn("não o apague", " ".join(self.flashes(self.ana)))
            self.assertEqual(self.camp(cid)["surplus_note"], note)
        self.assertIn(note, self.contas(cid))
        self.assertEqual(self.one("SELECT count(*) AS n FROM fund_audit WHERE action='contas_sobra' AND campaign_id=?", (cid,))["n"], 1)
        # corrigir o texto continua valendo
        self.ana.post(f"/campanhas/{cid}/comprovantes", data={"csrf_token": "tok", "acao": "sobra",
                                                              "surplus_note": "Pintamos o salão e trocamos a porta da entrada."})
        self.assertEqual(self.camp(cid)["surplus_note"], "Pintamos o salão e trocamos a porta da entrada.")
        self.assertEqual(self.camp(cid)["status"], "concluida")

    def test_late_past_grace_concludes_after_a_refund(self):
        """Depois do aviso da tolerância, a campanha continua no agendador: o reembolso que baixa o que chegou conclui."""
        cid = self.opened()
        tokens = [self.paid(cid, valor="5000") for _ in range(2)]
        self.run_sql("UPDATE fund_campaigns SET status='encerrada', status_at=? WHERE id=?", (int(time.time()), cid))
        end = self.deadline(cid)
        s = self.summary(cid)
        self.send_proof(cid, amount="60,00")
        self.assertLess(6000, s["need"])
        grace = s["grace"]
        self.tick(self.at(end + timedelta(days=grace + 1)))
        self.assertEqual(self.one("SELECT count(*) AS n FROM fund_notice_log WHERE campaign_id=? AND key='contas_tolerancia'", (cid,))["n"], 1)
        self.assertEqual(self.camp(cid)["status"], "encerrada")
        with patch("fund_refunds.conclude_later"):              # sem o atalho do reembolso: o agendador conclui
            self.church_refund(cid, tokens[0], valor="30,00")
        self.assertTrue(self.summary(cid)["enough"])
        self.assertEqual(self.camp(cid)["status"], "encerrada")
        out = self.tick(self.at(end + timedelta(days=grace + 2)))
        self.assertEqual(out["concluidas"], 1)
        self.assertEqual(self.camp(cid)["status"], "concluida")
        self.assertEqual(self.one("SELECT count(*) AS n FROM fund_notice_log WHERE campaign_id=? AND key='contas_tolerancia'", (cid,))["n"], 1)

    def test_refund_concludes_right_away(self):
        cid = self.opened()
        tokens = [self.paid(cid, valor="5000") for _ in range(2)]
        self.run_sql("UPDATE fund_campaigns SET status='encerrada', status_at=? WHERE id=?", (int(time.time()), cid))
        self.send_proof(cid, amount="60,00")
        self.assertEqual(self.camp(cid)["status"], "encerrada")
        self.church_refund(cid, tokens[0], valor="30,00")              # reembolso confirmado na hora (Stripe simulada)
        self.assertEqual(self.camp(cid)["status"], "concluida")

    def test_lost_dispute_concludes(self):
        cid = self.opened()
        tokens = [self.paid(cid, valor="5000") for _ in range(2)]
        self.run_sql("UPDATE fund_campaigns SET status='encerrada', status_at=? WHERE id=?", (int(time.time()), cid))
        self.send_proof(cid, amount="60,00")
        with patch("fund_refunds.conclude_later") as later:            # contestação aberta não conclui pelo atalho
            self.dispute(tokens[0], moves=(-5000,))
        later.assert_not_called()
        self.dispute(tokens[0], kind="charge.dispute.closed", status="lost", moves=(-5000,))
        self.assertEqual(self.camp(cid)["status"], "concluida")


class NoticeTest(ProofBase):
    def test_deadline_notices_once_each(self):
        cid = self.opened()
        self.ended(cid)
        end = self.deadline(cid)
        steps = ((end - timedelta(days=15), "contas15", "Faltam 15 dias para apresentar os comprovantes"),
                 (end - timedelta(days=3), "contas3", "Faltam 3 dias para apresentar os comprovantes"),
                 (end, "contas0", "Hoje é o último dia para apresentar os comprovantes"),
                 (end + timedelta(days=1), "contas_atrasada", "estão atrasadas"))
        self.assertEqual(self.tick(self.at(end - timedelta(days=16)))["avisos"], 0)
        for day, key, text in steps:
            with self.subTest(key=key):
                self.assertEqual(self.tick(self.at(day))["avisos"], 1)
                self.assertEqual(self.tick(self.at(day, 18))["avisos"], 0)         # de novo no mesmo dia: nada
                self.assertEqual(self.one("SELECT count(*) AS n FROM fund_notice_log WHERE campaign_id=? AND key=?", (cid, key))["n"], 1)
        told = self.bells("campanha_contas_prazo", cid)
        self.assertEqual(sorted({b["user_id"] for b in told}), [2, 3])            # a tesouraria (a responsável tem)
        self.assertEqual(len(told), 8)
        html = self.ana.get("/comunidade/avisos").get_data(as_text=True)
        for _, _, text in steps:
            self.assertIn(text, html)
        self.assertIn("sem comprovante", html)
        self.assertIn(f'href="/campanhas/{cid}/comprovantes"', html)
        for hole in ("{camp", "{amount", "None"):
            self.assertNotIn(hole, html)
        mails = self.query("SELECT key FROM fund_mail_out WHERE key LIKE 'contas%' ORDER BY id")
        self.assertEqual(len(mails), 8)
        # passada a tolerância, o aviso ao dono do site, uma vez
        grace = self.summary(cid)["grace"]
        self.tick(self.at(end + timedelta(days=grace + 1)))
        self.tick(self.at(end + timedelta(days=grace + 2)))
        self.assertEqual(self.one("SELECT count(*) AS n FROM fund_notice_log WHERE campaign_id=? AND key='contas_tolerancia'", (cid,))["n"], 1)

    def test_scheduler_that_missed_days_sends_only_the_latest(self):
        cid = self.opened()
        self.ended(cid)
        end = self.deadline(cid)
        self.tick(self.at(end - timedelta(days=2)))
        keys = [r["key"] for r in self.query("SELECT key FROM fund_notice_log WHERE campaign_id=? AND key LIKE 'contas%' ORDER BY key", (cid,))]
        self.assertEqual(keys, ["contas15", "contas3"])
        self.assertEqual(len(self.bells("campanha_contas_prazo", cid)), 2)          # contas3 para as duas pessoas, nada do 15

    def test_scheduler_reaches_campaigns_past_the_batch(self):
        """As campanhas sem nada a fazer não seguram o lote: a rodada seguinte continua de onde a anterior parou."""
        quiet = [self.opened()]
        for _ in range(2):
            new = self.new_draft()
            self.fill_all(new)
            self.assertEqual(self.send(new).status_code, 303)
            self.sign_both(new)
            quiet.append(new)
        for one in quiet:                                           # encerradas sem dinheiro: o agendador só passa por elas
            self.run_sql("UPDATE fund_campaigns SET status='encerrada', status_at=? WHERE id=?", (int(time.time()), one))
        cid = self.new_draft()
        self.fill_all(cid)
        self.assertEqual(self.send(cid).status_code, 303)
        self.sign_both(cid)
        self.assertEqual(self.camp(cid)["status"], "aberta")
        self.ended(cid)
        self.assertGreater(cid, max(quiet))
        day = self.deadline(cid) - timedelta(days=15)
        with patch("fund_proofs.BATCH", 2):
            self.assertEqual(self.tick(self.at(day))["avisos"], 0)                 # as duas primeiras
            self.assertEqual(self.tick(self.at(day, 13))["avisos"], 1)             # a terceira e a que precisa do aviso
            self.assertEqual(self.one("SELECT count(*) AS n FROM fund_notice_log WHERE campaign_id=? AND key='contas15'", (cid,))["n"], 1)
            for hour in (14, 15, 16):                                              # voltas seguintes: nada repetido
                self.assertEqual(self.tick(self.at(day, hour))["avisos"], 0)
        self.assertEqual(len(self.bells("campanha_contas_prazo", cid)), 2)
        self.assertEqual(self.one("SELECT value FROM fund_settings WHERE key=?", (fpr.CURSOR_KEY,))["value"].isdigit(), True)

    def test_published_proofs_tell_who_gave_once_a_day(self):
        cid = self.opened()
        marta = self.person("Marta Silva")
        caio_token = self.paid(cid, client=self.client(marta))
        self.paid(cid)                                                              # sem conta: ninguém para avisar
        self.assertEqual(self.row(caio_token)["user_id"], marta)
        self.send_proof(cid)
        self.send_proof(cid, amount="1,00")
        told = self.bells("campanha_contas", cid)
        self.assertEqual([b["user_id"] for b in told], [marta])
        html = self.client(marta).get("/comunidade/avisos").get_data(as_text=True)
        self.assertIn("publicou comprovantes da campanha", html)
        self.assertIn(f'href="/campanhas/{cid}/contas"', html)
        self.assertNotIn("Alguém", html)
        # quem deixou de acompanhar não recebe
        self.run_sql('UPDATE fund_follows SET "on"=0 WHERE user_id=?', (marta,))
        self.run_sql("DELETE FROM fund_notice_log WHERE key LIKE 'contas:%'")
        self.send_proof(cid, amount="2,00")
        self.assertEqual(len(self.bells("campanha_contas", cid)), 1)

    def test_kinds_left_pending(self):
        self.assertNotIn("campanha_contas", fn.PENDING)
        self.assertNotIn("campanha_contas_prazo", fn.PENDING)
        self.assertIn("campanha_contas", fn.TEXT)
        self.assertIn("campanha_contas_prazo", fn.TEXT)


class LinksTest(ProofBase):
    def test_links_to_the_accounts(self):
        cid = self.opened()
        self.paid(cid)
        url = self.page_url(cid) + "/contas"
        page = self.get(self.visitor, self.page_url(cid))[1]
        self.assertIn(f'href="{url}"', page)
        self.send_proof(cid, amount="2,00")
        page = self.get(self.visitor, self.page_url(cid))[1]
        self.assertIn("R$ 2 já comprovados com 1 comprovante.", page)
        self.assertIn("R$ 2 comprovados em 1 comprovante.", page)
        self.assertIn(f'href="{url}"', self.panel(cid))
        self.assertIn("Comprovantes", self.panel(cid))
        # /campanhas/<id>/contas e o slug errado levam ao endereço certo
        r = self.visitor.get(f"/campanhas/{cid}/contas")
        self.assertEqual((r.status_code, r.headers["Location"]), (301, url))
        # página da igreja: as encerradas com "Ver as contas"
        self.run_sql("UPDATE fund_campaigns SET status='encerrada', status_at=? WHERE id=?", (int(time.time()), cid))
        slug = self.slug
        html = self.visitor.get(f"/comunidade/g/{slug}/campanhas").get_data(as_text=True)
        self.assertIn(f'href="{url}"', html)
        self.assertIn("1 comprovante", html)
        self.assertIsNone(HANDLER.search(html))

    def test_who_sees_the_accounts_page(self):
        cid = self.opened()
        draft = self.new_draft()
        self.contas(cid)
        self.close_community()
        self.contas(cid)                                                            # abre com a comunidade fechada
        self.policy(enabled=False)
        self.contas(cid, expect=404)                                                # nasce desligado
        self.contas(cid, self.owner)
        self.policy(enabled=True)
        for client in (self.visitor, self.ana):                                     # rascunho: nada a mostrar, nem para a equipe
            self.assertEqual(client.get(f"/campanhas/{draft}/contas").status_code, 404)

    def test_no_inline_handlers(self):
        cid = self.opened()
        self.paid(cid)
        self.send_proof(cid)
        for client in (self.visitor, self.caio, self.ana):
            self.assertIsNone(HANDLER.search(self.contas(cid, client)))
        for html in (self.ana.get(f"/campanhas/{cid}/comprovantes").get_data(as_text=True),
                     self.send_proof(cid, expect=400, amount="").get_data(as_text=True),
                     self.owner.get("/ademir/arrecadacao/contas").get_data(as_text=True)):
            self.assertIsNone(HANDLER.search(html))
            self.assertNotIn('d=""', html)
