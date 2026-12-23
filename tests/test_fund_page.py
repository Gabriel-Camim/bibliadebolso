"""Arrecadação, etapa 7: a página pública da campanha e o compartilhamento.

Ana é a responsável pela página; Beto, da equipe com arrecadação e tesouraria; Caio tem conta e não é da equipe; o dono do
site é o usuário 1. Visitante é um cliente sem conta. Stripe e e-mail simulados.
"""
import io
import json
import re
from datetime import timedelta
from unittest.mock import patch

from PIL import Image

import community
import fund_campaigns as fcamp
import fund_page as fp
import fundraising as fr
from core import get_db
from test_fund_campaigns import picture
from test_fund_states import CPF, StatesBase

LD = re.compile(r'<script type="application/ld\+json" nonce="[^"]+">(.*?)</script>', re.S)


class PageBase(StatesBase):
    def setUp(self):
        super().setUp()
        self.visitor = self.client(None)

    def opened(self):
        """Campanha aberta: sem análise, assinada pelos dois."""
        self.policy(review="nenhuma")
        cid = self.sent()
        self.sign_both(cid)
        self.assertEqual(self.camp(cid)["status"], "aberta")
        return cid

    def page_url(self, cid):
        return fp.path_of(dict(self.camp(cid)))

    def get(self, client, path, **kw):
        r = client.get(path, **kw)
        return r, r.get_data(as_text=True)

    def close_community(self):
        self.run_sql("UPDATE community_settings SET value='0' WHERE key='enabled'")
        community._flag[0] = 0
        self.addCleanup(community._flag.__setitem__, 0, 0)      # a chave fica 20 s na memória: o próximo teste lê de novo

    def status(self, cid, status, **cols):
        sets = ", ".join(["status=?"] + [f"{k}=?" for k in cols])
        self.run_sql(f"UPDATE fund_campaigns SET {sets} WHERE id=?", (status, *cols.values(), cid))

    def visits(self, cid):
        return {r["source"]: r["views"] for r in self.query("SELECT source, views FROM fund_source_daily WHERE campaign_id=?", (cid,))}

    def assert_noindex(self, r, html):
        self.assertIn('<meta name="robots" content="noindex">', html)
        self.assertEqual(r.headers.get("X-Robots-Tag"), "noindex")


class PublicPageTest(PageBase):
    def test_opens_without_account_and_with_the_community_closed(self):
        cid = self.opened()
        self.close_community()
        r = self.visitor.get(f"/campanhas/{cid}")
        self.assertEqual(r.status_code, 301)
        self.assertEqual(r.headers["Location"], f"/campanhas/{cid}-telhado-novo-do-templo")
        self.assertEqual(self.visitor.get(f"/campanhas/{cid}-outro-nome?de=whatsapp").headers["Location"],
                         f"/campanhas/{cid}-telhado-novo-do-templo?de=whatsapp")
        r, html = self.get(self.visitor, self.page_url(cid))
        self.assertEqual(r.status_code, 200)
        for piece in ("<h1 id=\"cp-t\">Telhado novo do templo</h1>", "Igreja Batista Esperança", "Batista · Campinas (SP)",
                      "<strong class=\"num\">R$ 0</strong><span>de R$ 42.000</span>", 'role="progressbar"',
                      "1. Telhas e estrutura de madeira", "2. Mão de obra", "Faltam 30 dias, até", "Nenhuma contribuição",
                      "Para onde vai o dinheiro", "R$ 24.000", "R$ 12.500", "R$ 5.500", "Se sobrar dinheiro:", "Pintura do salão de entrada",
                      "Se não alcançarmos a meta:", "Telhas e estrutura de madeira primeiro.", "A história", "O templo da Rua das Palmeiras",
                      "Novidades", "A igreja ainda não publicou novidades.", "Quem organiza", "Igreja Evangélica Esperança de Campinas",
                      "CNPJ 11.222.333/0001-81", "Ana Souza, presidente", "Beto Lima, presidente", "Assinado pelos dois em",
                      "/assinaturas/verificar?codigo=BB-ASS-", "A Bíblia de Bolso não guarda o dinheiro. Ele vai direto para a conta da igreja na Stripe.",
                      "Denunciar a campanha", "entre na sua conta", "Como pagar", "Continuar"):
            self.assertIn(piece, html)
        # etapa 8: aberta e com a conta da igreja pronta, a folha de contribuição substitui o botão desabilitado
        self.assertNotRegex(html, r'<button class="fp-btn block" type="button" disabled[^>]*>.*?Contribuir</button>')
        self.assertIn(f'action="/campanhas/{cid}/contribuir"', html)
        self.assertLess(html.index("Ana Souza, presidente"), html.index("Beto Lima, presidente"))     # o responsável primeiro
        code = re.search(r"codigo=(BB-ASS-[A-Z0-9-]+)", html).group(1)
        self.assertEqual(self.one("SELECT verify_code FROM fund_signatures ORDER BY n DESC LIMIT 1")["verify_code"], code)
        # a foto da capa e o cartão dos links abrem sem conta e com a comunidade fechada
        photo = re.search(r'src="(/campanhas/\d+/fotos/[^"?]+)"', html).group(1)
        r = self.visitor.get(photo)
        self.assertEqual((r.status_code, r.headers["Cache-Control"]), (200, "public, max-age=86400"))
        self.assertEqual(self.visitor.get(photo + "?v=mini").status_code, 200)

    def test_seo_title_canonical_card_and_json_ld(self):
        cid = self.opened()
        r, html = self.get(self.visitor, self.page_url(cid) + "?de=whatsapp")
        self.assertIn("<title>Telhado novo do templo · Igreja Batista Esperança</title>", html)
        self.assertIn('<meta name="description" content="A chuva de outubro abriu goteiras sobre a nave. Vamos trocar as telhas.">', html)
        self.assertIn(f'<link rel="canonical" href="https://bibliadebolso.com/campanhas/{cid}-telhado-novo-do-templo">', html)
        self.assertIn(f'<meta property="og:image" content="https://bibliadebolso.com/campanhas/{cid}/imagem.jpg">', html)
        self.assertIn('<meta property="og:image:width" content="1200">', html)
        self.assertNotIn("noindex", html)
        self.assertIsNone(r.headers.get("X-Robots-Tag"))
        data = json.loads(LD.search(html).group(1))
        self.assertEqual((data["@context"], data["@type"]), ("https://schema.org", "DonateAction"))
        self.assertEqual(data["name"], "Telhado novo do templo")
        self.assertEqual(data["url"], f"https://bibliadebolso.com/campanhas/{cid}-telhado-novo-do-templo")
        self.assertEqual(data["recipient"]["@type"], "Organization")
        self.assertEqual(data["recipient"]["name"], "Igreja Batista Esperança")
        self.assertEqual(data["recipient"]["address"]["addressLocality"], "Campinas")
        self.assertNotIn("11.222.333", json.dumps(data))                    # o CNPJ não vai no JSON-LD
        self.assertNotIn("11222333", json.dumps(data))
        self.assertEqual(data["image"], f"https://bibliadebolso.com/campanhas/{cid}/imagem.jpg")

    def test_card_image_is_1200_by_630_and_made_once(self):
        cid = self.opened()
        r = self.visitor.get(f"/campanhas/{cid}/imagem.jpg")
        self.assertEqual((r.status_code, r.mimetype), (200, "image/jpeg"))
        self.assertEqual(Image.open(io.BytesIO(r.data)).size, (1200, 630))
        first = self.one("SELECT created, data FROM fund_og_images WHERE campaign_id=?", (cid,))
        with patch("PIL.Image.open", side_effect=AssertionError("refez o cartão")):
            self.assertTrue(self.visitor.get(f"/campanhas/{cid}/imagem.jpg").data == bytes(first["data"]))
        self.assertEqual(self.one("SELECT count(*) AS n FROM fund_og_images")["n"], 1)
        # trocar o enquadramento refaz o cartão
        self.run_sql("UPDATE fund_photos SET fy=0.05 WHERE campaign_id=? AND role='capa'", (cid,))
        self.assertTrue(self.visitor.get(f"/campanhas/{cid}/imagem.jpg").data != bytes(first["data"]))
        self.assertEqual(self.one("SELECT focus FROM fund_og_images WHERE campaign_id=?", (cid,))["focus"], "0.500,0.050")

    def test_gallery_photos_and_thumbs(self):
        cid = self.opened()
        with self.app.test_request_context():
            db = get_db()
            camp = fcamp.campaign(db, cid)
            with db:
                for seed in (71, 72):
                    fcamp.store_photo(db, camp, {"id": 2}, picture(seed=seed), "galeria")
                db.execute("UPDATE fund_photos SET alt_text='Vigas com cupim no forro da nave, vistas de baixo.' WHERE role='galeria'")
        html = self.get(self.visitor, self.page_url(cid))[1]
        self.assertIn("Foto 1 de 3", html)
        self.assertEqual(html.count("data-fp-thumb"), 3)
        self.assertIn('aria-label="Foto 1, capa: Fachada do templo', html)
        for src in re.findall(r'href="(/campanhas/\d+/fotos/[^"?]+)" data-fp-thumb', html):
            self.assertEqual(self.visitor.get(src).status_code, 200)

    def test_treasurer_without_editing_sees_the_preview_photos(self):
        """Quem só tem tesouraria assina pela prévia: as fotos de antes de abrir abrem para ela, mas não o orçamento."""
        cid = self.sent()
        self.sign(cid, self.ana, "Ana Maria Souza", CPF)
        self.assertEqual(self.camp(cid)["status"], "aguarda_tesouraria")
        self.run_sql("UPDATE staff_roles SET perms='tesouraria' WHERE id=(SELECT role_id FROM staff_members WHERE user_id=3 AND group_id=?)",
                     (self.gid,))
        html = self.get(self.beto, self.page_url(cid))[1]
        srcs = re.findall(r'(/campanhas/\d+/fotos/[^"?&]+)', html)
        self.assertTrue(srcs, html[:4000])
        for src in set(srcs):
            r = self.beto.get(src)
            self.assertEqual(r.status_code, 200, src)
            self.assertNotIn("public", r.headers.get("Cache-Control", ""))
            self.assertEqual(self.caio.get(src).status_code, 404)
            self.assertEqual(self.visitor.get(src).status_code, 404)
        # ver a prévia não dá direito de editar
        self.assertNotEqual(self.beto.get(f"/campanhas/{cid}/criar/1").status_code, 200)

    def test_one_trip_to_the_database_per_block(self):
        cid = self.opened()
        with self.app.test_request_context(self.page_url(cid)):
            db = get_db()
            calls = []

            class Spy:
                def execute(self, statement, args=()):
                    calls.append(" ".join(statement.split())[:60])
                    return db.execute(statement, args)

            camp = fp.load(Spy(), cid)
            ctx = fp.context(Spy(), camp, False, None)
        self.assertEqual(len(ctx["items"]), 3)
        # campanha com igreja, conta e o que entrou (etapa 8), itens, fotos, assinaturas
        self.assertTrue(calls[0].startswith("SELECT c.*"), calls)
        self.assertFalse([c for c in calls if "fund_donations" in c], calls)       # o total vem junto da campanha
        self.assertTrue(ctx["give"]["can"])
        # a folha de contribuição (etapa 8) só pergunta, sem gravar: política, "Parar tudo", a versão congelada da
        # campanha, a liberação da igreja (fund_connect.receiver) e os meios ativos na conta
        sheet = calls[4:]
        self.assertLessEqual(len(sheet), 9, sheet)
        self.assertTrue(all(c.startswith("SELECT") for c in calls), calls)
        self.assertEqual(len(set(calls)), len(calls))

    def test_no_inline_handlers(self):
        cid = self.opened()
        draft = self.new_draft()
        self.fill_all(draft)
        pages = [(self.visitor, self.page_url(cid)), (self.visitor, f"/campanhas/{cid}/cartaz"), (self.visitor, f"/campanhas/{cid}/cartaz?formato=telao"),
                 (self.caio, self.page_url(cid)), (self.ana, self.page_url(cid)), (self.ana, self.page_url(draft))]
        for client, path in pages:
            with self.subTest(path=path):
                r, html = self.get(client, path)
                self.assertEqual(r.status_code, 200)
                self.assertIsNone(re.search(r"<[a-zA-Z][^<>]*\son[a-z]+\s*=", html), path)
                for script in re.findall(r"<script(?![^>]*\bsrc=)[^>]*>", html):
                    self.assertIn("nonce=", script)

    def test_module_off_is_404_for_the_public(self):
        cid = self.opened()
        with self.app.app_context():
            db = get_db()
            with db:
                fr.save_version(db, {"id": 1}, dict(fr.policy(db), enabled=False), "Desliga para o teste")
        self.assertEqual(self.visitor.get(self.page_url(cid)).status_code, 404)
        self.assertEqual(self.ana.get(self.page_url(cid)).status_code, 404)
        self.assertEqual(self.visitor.get(f"/campanhas/{cid}/cartaz").status_code, 404)
        self.assertEqual(self.owner.get(self.page_url(cid)).status_code, 200)

    def test_hidden_church_is_404(self):
        cid = self.opened()
        self.run_sql("UPDATE groups SET hidden=1 WHERE id=?", (self.gid,))
        self.assertEqual(self.visitor.get(self.page_url(cid)).status_code, 404)
        self.assertEqual(self.ana.get(self.page_url(cid)).status_code, 404)
        self.assertEqual(self.visitor.get(f"/campanhas/{cid}/fotos/x").status_code, 404)


class StatesPageTest(PageBase):
    def test_draft_is_only_for_the_team_with_noindex(self):
        cid = self.new_draft()
        self.fill_all(cid)
        path = self.page_url(cid)
        for client in (self.visitor, self.caio):
            self.assertEqual(client.get(path).status_code, 404)
            self.assertEqual(client.get(f"/campanhas/{cid}/cartaz").status_code, 404)
            self.assertEqual(client.get(f"/campanhas/{cid}/imagem.jpg").status_code, 404)
        pid = self.photo_ids(cid)[0]
        self.assertEqual(self.visitor.get(f"/campanhas/{cid}/fotos/{pid}").status_code, 404)
        r, html = self.get(self.ana, path)
        self.assertEqual(r.status_code, 200)
        self.assert_noindex(r, html)
        self.assertIn("Prévia: só a equipe vê.", html)
        self.assertIn("Situação: rascunho.", html)
        self.assertIn("Abrir o assistente", html)
        self.assertIn("Ainda não assinado.", html)
        self.assertIsNone(LD.search(html))
        self.assertIn("no-store", r.headers["Cache-Control"])
        self.assertEqual(self.visits(cid), {})                            # a equipe não conta como visita
        r, html = self.get(self.owner, path)                               # o dono do site vê, sem o assistente
        self.assertEqual(r.status_code, 200)
        self.assertNotIn("Abrir o assistente", html)

    def test_scheduled_shows_when_it_opens_without_photos(self):
        start = fcamp.today() + timedelta(days=3)
        self.policy(review="nenhuma")
        cid = self.sent(start=start)
        self.sign_both(cid)
        self.assertEqual(self.camp(cid)["status"], "agendada")
        r, html = self.get(self.visitor, self.page_url(cid))
        self.assertEqual(r.status_code, 200)
        self.assert_noindex(r, html)
        self.assertIn(f"Abre em {start:%d/%m/%Y} às 00:00.", html)
        self.assertNotIn("/fotos/", html)
        self.assertNotIn("/imagem.jpg", html)
        self.assertNotIn('role="progressbar"', html)
        self.assertIn("As contribuições começam quando a campanha abrir.", html)
        self.assertIn("Para onde vai o dinheiro", html)
        self.assertEqual(self.visitor.get(f"/campanhas/{cid}/imagem.jpg").status_code, 404)
        r, html = self.get(self.ana, self.page_url(cid))
        self.assertIn("Prévia: só a equipe vê.", html)
        self.assertIn("/fotos/", html)

    def test_suspended_shows_only_the_notice_to_the_public(self):
        cid = self.opened()
        self.status(cid, "suspensa")
        r, html = self.get(self.visitor, self.page_url(cid))
        self.assertEqual(r.status_code, 200)
        self.assert_noindex(r, html)
        self.assertIn("Campanha suspensa pela Bíblia de Bolso enquanto analisamos. Nada é cobrado enquanto isso.", html)
        for hidden in ("A história", "O templo da Rua das Palmeiras", "Para onde vai o dinheiro", "/fotos/", "data-share-sheet", "Contribuir</h2>"):
            self.assertNotIn(hidden, html)
        self.assertIn("Quem organiza", html)
        self.assertIsNone(LD.search(html))
        self.assertEqual(self.visitor.get(f"/campanhas/{cid}/cartaz").status_code, 404)
        self.assertEqual(self.visitor.get(f"/campanhas/{cid}/imagem.jpg").status_code, 404)
        r, html = self.get(self.ana, self.page_url(cid))
        self.assert_noindex(r, html)
        self.assertIn("A história", html)
        self.assertIn("Só a equipe vê a página inteira. O público vê só o aviso.", html)

    def test_withdrawn_is_404_for_the_public(self):
        cid = self.opened()
        self.status(cid, "retirada")
        for client in (self.visitor, self.caio):
            self.assertEqual(client.get(self.page_url(cid)).status_code, 404)
            self.assertEqual(client.get(f"/campanhas/{cid}/cartaz").status_code, 404)
        r, html = self.get(self.ana, self.page_url(cid))
        self.assertEqual(r.status_code, 200)
        self.assert_noindex(r, html)
        self.assertIn("Situação: retirada do ar.", html)
        self.assertEqual(self.owner.get(self.page_url(cid)).status_code, 200)

    def test_paused_closed_and_concluded_texts(self):
        cid = self.opened()
        self.status(cid, "pausada", pause_reason="Esperando o novo orçamento das calhas.")
        html = self.get(self.visitor, self.page_url(cid))[1]
        self.assertIn("Contribuições pausadas pela igreja: “Esperando o novo orçamento das calhas.” As novidades continuam aqui.", html)
        self.assertIn('role="progressbar"', html)
        self.assertNotIn("noindex", html)
        self.status(cid, "encerrada", status_at=1_799_000_000)        # 2027-01-03 em Brasília
        html = self.get(self.visitor, self.page_url(cid))[1]
        self.assertRegex(html, r"Encerrada em 03/01/2027, sem contribuições\. A igreja tem até \d\d/\d\d/\d{4} para apresentar os comprovantes\.")
        self.assertIn("A campanha terminou e não recebe mais contribuições.", html)
        self.assertNotIn("Faltam 30 dias", html)
        self.status(cid, "concluida", status_at=1_799_000_000)
        html = self.get(self.visitor, self.page_url(cid))[1]
        self.assertIn("Contas apresentadas em 03/01/2027.", html)
        self.assertIn("/fotos/", html)
        self.assertNotIn("noindex", html)


class ShareTest(PageBase):
    def test_de_counts_by_day_and_source_and_keeps_the_canonical(self):
        cid = self.opened()
        path = self.page_url(cid)
        for de in ("whatsapp", "whatsapp", "cartaz", "", "invente", "live"):
            r, html = self.get(self.visitor, path + (f"?de={de}" if de else ""))
            self.assertEqual(r.status_code, 200)
            self.assertIn(f'<link rel="canonical" href="https://bibliadebolso.com{path}">', html)
        self.assertEqual(self.visits(cid), {"whatsapp": 2, "cartaz": 1, "direto": 2, "live": 1})
        days = {r["day"] for r in self.query("SELECT day FROM fund_source_daily")}
        self.assertEqual(days, {fcamp.today().isoformat()})
        # não contam: a equipe, quem pede para não ser acompanhado, robôs
        self.ana.get(path + "?de=feed")
        self.visitor.get(path + "?de=feed", headers={"DNT": "1"})
        self.visitor.get(path + "?de=feed", headers={"Sec-GPC": "1"})
        self.visitor.get(path + "?de=feed", headers={"User-Agent": "Googlebot/2.1"})
        self.assertNotIn("feed", self.visits(cid))
        self.caio.get(path + "?de=feed")                                    # conta de fora da equipe conta
        self.assertEqual(self.visits(cid)["feed"], 1)
        cols = {r[1] for r in self.query("PRAGMA table_info(fund_source_daily)")}
        self.assertEqual(cols, {"campaign_id", "day", "source", "views", "sheet_opens"})   # nenhuma pessoa, nenhum IP (sheet_opens: etapa 13)
        with self.app.app_context():
            self.assertEqual(fp.source_counts(get_db(), cid)["whatsapp"], 2)

    def test_share_button_uses_the_site_sheet_with_the_source(self):
        cid = self.opened()
        html = self.get(self.visitor, self.page_url(cid))[1]
        button = re.search(r"<button[^>]*data-share-sheet[^>]*>", html).group(0)
        for attr in ("data-tag-source", f'data-url="/campanhas/{cid}-telhado-novo-do-templo"', 'data-kind="Campanha"',
                     'data-title="Ajude a Igreja Batista Esperança: Telhado novo do templo."', 'data-text="Meta de R$ 42.000"'):
            self.assertIn(attr, button)
        self.assertIn(f'href="/campanhas/{cid}/cartaz"', html)
        self.assertIn(f'href="/campanhas/{cid}/cartaz?formato=telao"', html)
        core = self.app.test_client().get("/static/core.js").get_data(as_text=True)
        self.assertIn('"tagSource" in d', core)
        self.assertIn('tagged(item, "whatsapp")', core)

    def test_each_update_has_its_own_share(self):
        cid = self.opened()
        news = [{"id": 7, "title": "As telhas chegaram", "body": "Compramos as 4.200 telhas.", "created": 1_799_000_000, "photo": None}]
        with patch("fund_page.updates", return_value=news):
            html = self.get(self.visitor, self.page_url(cid))[1]
        self.assertIn('id="novidade-7"', html)
        self.assertIn("As telhas chegaram", html)
        self.assertIn(f'data-url="/campanhas/{cid}-telhado-novo-do-templo#novidade-7"', html)
        self.assertIn("Compartilhar esta novidade", html)

    def test_poster_prints_with_a_qr_to_the_page(self):
        cid = self.opened()
        r, html = self.get(self.visitor, f"/campanhas/{cid}/cartaz")
        self.assertEqual((r.status_code, r.mimetype), (200, "text/html"))
        self.assert_noindex(r, html)
        target = f"https://bibliadebolso.com/campanhas/{cid}-telhado-novo-do-templo?de=cartaz"
        with self.app.app_context():
            qr = fp.qr_svg(target, "QR code da página da campanha")
        self.assertIn(qr, html)
        self.assertTrue(qr.startswith("<svg") and "viewBox=" in qr)
        for piece in ("pp-a4", "Telhado novo do templo", "Meta: R$ 42.000", "Aponte a câmera do celular",
                      f"bibliadebolso.com/campanhas/{cid}-telhado-novo-do-templo", "data-fp-print", "/static/fund_poster.css"):
            self.assertIn(piece, html)
        css = self.app.test_client().get("/static/fund_poster.css").get_data(as_text=True)
        self.assertIn("@page {size:A4 portrait", css)
        self.assertIn("@media print", css)
        r, html = self.get(self.visitor, f"/campanhas/{cid}/cartaz?formato=telao")
        self.assertIn("pp-wide", html)
        self.assertIn(qr, html)

    def test_report_needs_an_account_and_counts_once(self):
        cid = self.opened()
        path = self.page_url(cid)
        r = self.visitor.post(f"/campanhas/{cid}/denunciar", data={"csrf_token": "tok", "reason": "fraude"})
        self.assertEqual(r.status_code, 303)
        self.assertIn("/entrar", r.headers["Location"])
        html = self.get(self.caio, path)[1]
        self.assertIn(f'action="/campanhas/{cid}/denunciar"', html)
        self.assertIn("O dinheiro não está sendo usado como no plano", html)         # os motivos da etapa 16
        r = self.caio.post(f"/campanhas/{cid}/denunciar", data={"csrf_token": "tok", "reason": "inventado"})
        self.assertEqual(r.status_code, 303)
        self.assertIsNone(self.one("SELECT 1 FROM fund_audit WHERE action='campanha_denuncia'"))
        for _ in range(2):
            r = self.caio.post(f"/campanhas/{cid}/denunciar", data={"csrf_token": "tok", "reason": "fraude", "note": "  Conta   estranha  "})
            self.assertEqual(r.headers["Location"], path + "#denunciar")
        rows = self.query("SELECT * FROM fund_audit WHERE action='campanha_denuncia'")
        self.assertEqual(len(rows), 1)
        self.assertEqual((rows[0]["actor_id"], rows[0]["campaign_id"], rows[0]["group_id"]), (4, cid, self.gid))
        self.assertEqual(json.loads(rows[0]["detail_json"]), {"reason": "fraude", "note": "Conta estranha", "status": "aberta", "conta": True})
        self.assertEqual(len(self.query("SELECT 1 FROM community_reports WHERE kind='campanha'")), 1)


class ProgressTest(PageBase):
    def test_bar_marks_the_plan_items_and_the_next_stage(self):
        items = [{"label": "Telhas e estrutura", "planned_cents": 2_400_000}, {"label": "Mão de obra", "planned_cents": 1_250_000},
                 {"label": "Calhas", "planned_cents": 550_000}]
        p = fp.progress(items, 4_200_000, 0, 1_843_000, 126)
        self.assertEqual([x["fill"] for x in p["parts"]], [76.8, 0, 0])
        self.assertEqual(p["pct"], 43)
        self.assertEqual(p["next"], "Faltam R$ 5.570 para completar o item 1, telhas e estrutura.")
        self.assertEqual(p["aria"], "R$ 18.430 de R$ 42.000, 43 por cento. Item 1, telhas e estrutura, com 76 por cento.")
        self.assertEqual(p["count_text"], "126 contribuições")
        p = fp.progress(items, 4_200_000, 300_000, 4_300_000, 3)
        self.assertEqual([x["full"] for x in p["parts"]], [True, True, True, False])
        self.assertEqual(p["parts"][-1]["label"], "Reserva para imprevistos")
        self.assertEqual(p["next"], "")                                   # a reserva não é item do plano
        self.assertEqual(p["count_text"], "menos de 5 contribuições")
        p = fp.progress(items, 4_200_000, 0, 0, 0)
        self.assertEqual((p["pct"], p["next"], p["count_text"]), (0, "", "nenhuma contribuição"))
        self.assertEqual(fp.count_text(1234), "1.234 contribuições")

    def test_days_left(self):
        today = fcamp.today()
        self.assertEqual(fp.days_left((today + timedelta(days=19)).isoformat(), today)[0], "Faltam 19 dias")
        self.assertEqual(fp.days_left((today + timedelta(days=1)).isoformat(), today)[0], "Falta 1 dia")
        self.assertEqual(fp.days_left(today.isoformat(), today), ("Termina hoje", None))
        self.assertEqual(fp.days_left("", today), (None, None))

    def test_story_breaks_between_paragraphs(self):
        lead, rest = fp.story_parts("a" * 300 + "\n\n" + "b" * 200 + "\n" + "c" * 100)
        self.assertEqual((len(lead), len(rest)), (2, 1))
        self.assertEqual(fp.story_parts("só um parágrafo"), (["só um parágrafo"], []))
