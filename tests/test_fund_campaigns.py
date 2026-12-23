"""Arrecadação, etapa 5: o assistente de criação da campanha.

Cada etapa é um formulário comum (sem JavaScript) que grava o rascunho no servidor. Ana é a responsável pela página;
Beto entra na equipe com a permissão arrecadação; o dono do site é o usuário 1. Stripe sempre simulada.
"""
import io
import random
import re
from unittest.mock import patch

from PIL import Image
from werkzeug.datastructures import MultiDict

import fund_campaigns as fcamp
import fund_sign as fs
import fundraising as fr
from core import get_db
from test_fund_connect import ConnectBase

STORY = ("O templo da Rua das Palmeiras foi construído em 1987 pelos próprios membros. O madeiramento do telhado nunca foi trocado. "
         "Na chuva de 14 de outubro, cinco goteiras molharam os bancos e a fiação do som, e o culto das crianças passou para a cozinha. "
         "Com a meta alcançada, trocamos telhas, vigas e calhas antes das chuvas de março, e a nave volta a receber os cultos de domingo.")


def picture(w=1600, h=900, seed=1, fmt="JPEG", exif_gps=False):
    """Foto de teste com um desenho próprio por semente (fotos de sementes diferentes não parecem iguais)."""
    rnd = random.Random(seed)
    img = Image.new("RGB", (16, 9))
    img.putdata([(rnd.randrange(256), rnd.randrange(256), rnd.randrange(256)) for _ in range(16 * 9)])
    img = img.resize((w, h), Image.BILINEAR)
    out = io.BytesIO()
    kwargs = {}
    if exif_gps:
        exif = Image.Exif()
        exif[0x010F] = "MarcaDoCelular"
        exif[0x8825] = {1: "S", 2: (22.0, 54.0, 0.0)}
        kwargs["exif"] = exif
    img.save(out, fmt, **kwargs)
    return out.getvalue()


class WizardBase(ConnectBase):
    def setUp(self):
        super().setUp()
        self.open_module()
        with self.app.app_context():        # a meta de exemplo (R$ 42.000) cabe no teto da primeira campanha
            db = get_db()
            with db:
                fr.save_version(db, {"id": 1}, dict(fr.policy(db), first_goal_max_cents=5_000_000), "Teto do teste")

    # ── atalhos
    def publish_campaign_terms(self):
        with self.app.app_context():
            db = get_db()
            vid, errors = fs.save_draft(db, {"id": 1}, "campanha", "1.0", fs.DEFAULT_BODY["campanha"], fs.DEFAULT_COMMITMENTS["campanha"], "")
            self.assertEqual(errors, {})
            self.assertEqual(fs.publish(db, {"id": 1}, vid, "sem revisão", "2026-12-01", False, True), {})

    def new_draft(self, client=None):
        r = (client or self.ana).post(self.home + "/nova", data={"csrf_token": "tok"})
        self.assertEqual(r.status_code, 303, r.get_data(as_text=True)[-2000:])
        m = re.search(r"/campanhas/(\d+)/criar/1$", r.headers["Location"])
        self.assertTrue(m, r.headers["Location"])
        return int(m.group(1))

    def camp(self, cid):
        return self.one("SELECT * FROM fund_campaigns WHERE id=?", (cid,))

    def surl(self, cid, step):
        return f"/campanhas/{cid}/criar/{step}"

    def rev(self, cid):
        return str(self.camp(cid)["edit_rev"])

    def post(self, cid, step, data=None, client=None, files=None, rev=None, acao="continuar"):
        pairs = MultiDict([("csrf_token", "tok"), ("rev", rev if rev is not None else self.rev(cid)), ("acao", acao)])
        for k, v in (data or {}).items():
            if isinstance(v, (list, tuple)):
                for x in v:
                    pairs.add(k, x)
            else:
                pairs.add(k, v)
        for k, v in (files or {}).items():
            for name, raw in (v if isinstance(v, list) else [v]):
                pairs.add(k, (io.BytesIO(raw), name))
        return (client or self.ana).post(self.surl(cid, step), data=pairs, content_type="multipart/form-data")

    def html(self, cid, step, client=None):
        r = (client or self.ana).get(self.surl(cid, step))
        self.assertEqual(r.status_code, 200)
        return r.get_data(as_text=True)

    def plan(self, items=(("Telhas e estrutura de madeira", "24.000,00"), ("Mão de obra", "12.500,00"), ("Calhas, rufos e forro", "5.500,00")),
             goal="42.000,00", reserve="", surplus="Pintura do salão de entrada", shortfall="ordem", other=""):
        data = {"n_items": str(len(items)), "goal": goal, "reserve": reserve, "surplus_plan": surplus, "shortfall_mode": shortfall,
                "shortfall_plan": other}
        for i, (label, value) in enumerate(items):
            data.update({f"it{i}_id": "", f"it{i}_label": label, f"it{i}_value": value, f"it{i}_detail": "", f"it{i}_supplier": ""})
        return data

    def photo_ids(self, cid):
        return [r["id"] for r in self.query("SELECT id FROM fund_photos WHERE campaign_id=? ORDER BY role, position", (cid,))]

    def query(self, sql, args=()):
        with self.app.app_context():
            return get_db().execute(sql, args).fetchall()

    def fill_all(self, cid, client=None):
        """Preenche as seis etapas com uma campanha válida."""
        c = client or self.ana
        self.assertEqual(self.post(cid, 1, client=c).status_code, 303)
        self.assertEqual(self.post(cid, 2, {"title": "Telhado novo do templo", "category": "obra",
                                            "summary": "A chuva de outubro abriu goteiras sobre a nave. Vamos trocar as telhas."}, client=c).status_code, 303)
        self.assertEqual(self.post(cid, 3, {"has_minors": "nao"}, client=c, files={"capa": [("capa.jpg", picture(seed=cid * 10))]},
                                   acao="enviar_fotos").status_code, 303)
        pid = self.photo_ids(cid)[0]
        self.assertEqual(self.post(cid, 3, {f"alt_{pid}": "Fachada do templo com o telhado velho e um andaime na lateral.",
                                            "has_minors": "nao", f"fx_{pid}": "50", f"fy_{pid}": "50"}, client=c).status_code, 303)
        self.assertEqual(self.post(cid, 4, {"story": STORY}, client=c).status_code, 303)
        self.assertEqual(self.post(cid, 5, self.plan(), client=c).status_code, 303)
        end = (fcamp.today() + fcamp.timedelta(days=30)).isoformat()
        self.assertEqual(self.post(cid, 6, {"start_mode": "aprovada", "ends_on": end, "on_goal": "continuar", "place_mode": "igreja",
                                            "talk_on": "1", "announce": "1"}, client=c).status_code, 303)

    def ready_church(self):
        self.ready_account()
        self.publish_campaign_terms()
        self.staff(3)     # Beto: tesouraria e arrecadação, a segunda assinatura
        self.run_sql("UPDATE users SET created_at=datetime('now','-60 days')")     # a segunda chave pede conta com 30 dias

    def send(self, cid, client=None):
        return (client or self.ana).post(f"/campanhas/{cid}/enviar", data={"csrf_token": "tok", "rev": self.rev(cid)})


class AccessTest(WizardBase):
    def test_only_the_responsible_and_the_team_with_permission_edit(self):
        cid = self.new_draft()
        self.assertEqual(self.ana.get(self.surl(cid, 1)).status_code, 200)
        # Beto sem equipe, o dono do site e quem não entrou não abrem nem gravam
        self.assertEqual(self.beto.get(self.surl(cid, 2)).status_code, 404)
        self.assertEqual(self.post(cid, 2, {"title": "Invasão"}, client=self.beto).status_code, 404)
        self.assertEqual(self.owner.get(self.surl(cid, 2)).status_code, 404)
        self.assertEqual(self.post(cid, 2, {"title": "Invasão"}, client=self.owner).status_code, 404)
        self.assertEqual(self.client(None).get(self.surl(cid, 2)).status_code, 302)
        self.assertEqual(self.camp(cid)["title"], "")
        # Só tesouraria não basta: criar e editar é da permissão arrecadação
        self.staff(3, perms=("tesouraria",))
        self.assertEqual(self.beto.get(self.surl(cid, 2)).status_code, 404)
        self.assertEqual(self.beto.post(self.home + "/nova", data={"csrf_token": "tok"}).status_code, 404)
        self.run_sql("UPDATE staff_roles SET perms='arrecadacao' WHERE group_id=?", (self.gid,))
        self.assertEqual(self.beto.get(self.surl(cid, 2)).status_code, 200)
        self.assertEqual(self.post(cid, 2, {"title": "Telhado novo do templo"}, client=self.beto).status_code, 303)
        self.assertEqual(self.camp(cid)["title"], "Telhado novo do templo")
        self.assertEqual(self.new_draft(self.beto) > cid, True)

    def test_photo_and_quote_only_for_who_edits(self):
        cid = self.new_draft()
        self.post(cid, 3, {"has_minors": "nao"}, files={"capa": [("capa.jpg", picture())]}, acao="enviar_fotos")
        pid = self.photo_ids(cid)[0]
        url = f"/campanhas/{cid}/fotos/{pid}"
        self.assertEqual(self.ana.get(url).status_code, 200)
        self.assertEqual(self.ana.get(url + "?v=wide").status_code, 200)
        self.assertEqual(self.beto.get(url).status_code, 404)
        self.assertEqual(self.owner.get(url).status_code, 404)

    def test_module_off_is_404_for_the_church(self):
        cid = self.new_draft()
        with self.app.app_context():
            db = get_db()
            with db:
                fr.save_version(db, {"id": 1}, dict(fr.policy(db), enabled=False), "Desliga para o teste")
        self.assertEqual(self.ana.get(self.surl(cid, 1)).status_code, 404)
        self.assertEqual(self.ana.post(self.home + "/nova", data={"csrf_token": "tok"}).status_code, 404)
        self.assertEqual(self.post(cid, 2, {"title": "Telhado"}).status_code, 404)
        self.assertEqual(self.client(None).get(self.surl(cid, 1)).status_code, 302)

    def test_draft_allowed_before_release_but_not_when_suspended(self):
        # Sem liberação: o rascunho abre, e a etapa 1 diz o que falta e quem resolve
        cid = self.new_draft()
        page = self.html(cid, 1)
        self.assertIn("Etapa 1 de 7: Antes de começar", page)
        self.assertIn("Termo de adesão assinado", page)
        self.assertIn("Quem resolve:", page)
        self.assertIn("Pode seguir com o rascunho", page)
        self.approved()
        self.decide("suspender", reason="Documentos com problema na análise")
        r = self.ana.post(self.home + "/nova", data={"csrf_token": "tok"})
        self.assertEqual(r.status_code, 303)
        self.assertTrue(r.headers["Location"].endswith(self.home))
        self.assertEqual(len(self.query("SELECT id FROM fund_campaigns")), 1)

    def test_draft_limit(self):
        for _ in range(fcamp.DRAFTS_MAX):
            self.new_draft()
        r = self.ana.post(self.home + "/nova", data={"csrf_token": "tok"})
        self.assertEqual(r.status_code, 303)
        self.assertEqual(len(self.query("SELECT id FROM fund_campaigns")), fcamp.DRAFTS_MAX)


class StepsTest(WizardBase):
    def test_every_step_works_without_javascript(self):
        """Cada etapa abre como página comum, com fieldset/legend, rótulos, a barra 'Etapa N de 7', Voltar e Continuar."""
        cid = self.new_draft()
        names = dict(fcamp.STEPS)
        for n in range(1, 8):
            page = self.html(cid, n)
            self.assertIn(f"Etapa {n} de 7: {names[n]}", page)
            self.assertIn('<form class="fw-form" id="fw-form" method="post"', page)
            self.assertNotRegex(page, r"\son[a-z]+=")                 # CSP: nenhum on...=
            if n > 1:
                self.assertIn(f'value="voltar"', page)
            if n < 7:
                self.assertIn(f"Continuar: {names[n + 1].lower()}", page)
                self.assertIn('value="sair"', page)                   # Salvar e sair
        # Continuar grava e vai para a próxima; Voltar grava e volta; Salvar e sair volta para a igreja
        r = self.post(cid, 2, {"title": "Telhado novo do templo", "category": "obra", "summary": "Frase curta demais"})
        self.assertTrue(r.headers["Location"].endswith(self.surl(cid, 3)))
        r = self.post(cid, 4, {"story": "Começo da história"}, acao="voltar")
        self.assertTrue(r.headers["Location"].endswith(self.surl(cid, 3)))
        self.assertEqual(self.camp(cid)["story"], "Começo da história")
        r = self.post(cid, 4, {"story": "Começo da história, com mais um pedaço"}, acao="sair")
        self.assertIn(self.home, r.headers["Location"])
        self.assertEqual(self.camp(cid)["story"], "Começo da história, com mais um pedaço")
        # O rascunho aparece na página da arrecadação, com quem gravou
        home = self.ana.get(self.home).get_data(as_text=True)
        self.assertIn("Telhado novo do templo", home)
        self.assertIn("por você", home)
        # Erro de regra aparece depois de gravar, mas não segura a pessoa
        page = self.html(cid, 2)
        self.assertIn("Escreva o resumo em uma frase", page)
        self.assertIn('aria-invalid="true"', page)

    def test_saved_by_who_and_when(self):
        cid = self.new_draft()
        self.staff(3)
        self.post(cid, 2, {"title": "Telhado novo do templo"}, client=self.beto)
        page = self.html(cid, 2)
        self.assertRegex(page, r"Rascunho salvo às \d\d:\d\d por Beto Lima")
        self.assertRegex(self.html(cid, 2, self.beto), r"Rascunho salvo às \d\d:\d\d por você")

    def test_title_limits_and_category_from_policy(self):
        cid = self.new_draft()
        self.post(cid, 2, {"title": "Oi", "category": "mensal", "summary": "x" * 200})
        row = self.camp(cid)
        self.assertEqual(len(row["summary"]), 140)                  # o servidor corta no limite
        page = self.html(cid, 2)
        self.assertIn("Escreva um título com pelo menos 5 letras.", page)
        self.assertIn("Escolha uma categoria.", page)                # mensal está desligada na política
        self.assertNotIn('value="mensal"', page)
        self.assertIn("Como aparece no WhatsApp", page)
        self.post(cid, 2, {"title": "T" * 90, "category": "obra", "summary": "Resumo com tamanho suficiente para passar."})
        self.assertEqual(len(self.camp(cid)["title"]), 70)
        self.assertNotIn("Escolha uma categoria.", self.html(cid, 2))

    def test_prohibited_promise_is_warned(self):
        cid = self.new_draft()
        self.post(cid, 4, {"story": STORY + " Quem contribuir recebe a bênção em dobro."})
        page = self.html(cid, 4)
        self.assertIn("Pela política do site, a campanha não pode prometer bênção, cura ou prosperidade em troca de contribuição.", page)
        self.assertIn("Tire o trecho “Quem contribuir recebe a bênção em dobro.” para continuar.", page)
        # Sorteio no resumo, promessa no item e no valor sugerido também
        self.post(cid, 2, {"title": "Telhado novo", "category": "obra", "summary": "Rifa de uma moto para ajudar a pagar o telhado novo."})
        self.assertIn("não pode ter sorteio, rifa ou prêmio", self.html(cid, 2))
        data = self.plan()
        data["preset_5000"] = "quem der recebe em dobro"
        self.post(cid, 5, data)
        self.assertIn("Tire o trecho “quem der recebe em dobro”", self.html(cid, 5))
        # Texto comum passa
        self.post(cid, 4, {"story": STORY})
        self.assertNotIn("Pela política do site", self.html(cid, 4))
        # A regra vem da política: sem a linha da bênção, nada é avisado
        with self.app.app_context():
            db = get_db()
            with db:
                fr.save_version(db, {"id": 1}, dict(fr.policy(db), prohibited="Fins político-partidários.\nNada de “corrente da sorte”."), "Muda a lista")
        self.post(cid, 4, {"story": STORY + " Quem contribuir recebe a bênção em dobro. Mande para dez: é uma corrente da sorte."})
        page = self.html(cid, 4)
        self.assertNotIn("prometer bênção", page)
        self.assertIn("isto não é permitido nas campanhas: Nada de “corrente da sorte”", page)

    def test_story_minimum_from_policy(self):
        cid = self.new_draft()
        self.post(cid, 4, {"story": "Curta demais."})
        self.assertIn("A história tem 12 letras. Escreva pelo menos 300.", self.html(cid, 4))
        with self.app.app_context():
            db = get_db()
            with db:
                fr.save_version(db, {"id": 1}, dict(fr.policy(db), story_min=80), "História menor")
        self.assertIn("Escreva pelo menos 80.", self.html(cid, 4))


class PlanTest(WizardBase):
    def test_sum_must_match_goal_with_two_one_tap_fixes(self):
        cid = self.new_draft()
        items = (("Telhas e estrutura", "24.000,00"), ("Mão de obra", "12.500,00"), ("Calhas", "3.000,00"))
        self.post(cid, 5, self.plan(items=items))
        page = self.html(cid, 5)
        self.assertIn("Faltam R$ 2.500,00 para o plano bater com a meta.", page)
        self.assertIn("Mudar a meta para R$ 39.500", page)
        self.assertIn("Somar R$ 2.500 ao item 3", page)
        # Conserto 1: a meta vira a soma (sem script: é um botão do formulário)
        r = self.post(cid, 5, self.plan(items=items), acao="fixgoal")
        self.assertTrue(r.headers["Location"].endswith(self.surl(cid, 5) + "#b-meta"))
        self.assertEqual(self.camp(cid)["goal_cents"], 3_950_000)
        self.assertNotIn("para o plano bater com a meta", self.html(cid, 5))
        # Conserto 2: o último item recebe a diferença
        self.post(cid, 5, self.plan(items=items), acao="fixitem")
        rows = self.query("SELECT planned_cents FROM fund_plan_items WHERE campaign_id=? ORDER BY position", (cid,))
        self.assertEqual([r["planned_cents"] for r in rows], [2_400_000, 1_250_000, 550_000])
        self.assertEqual(self.camp(cid)["goal_cents"], 4_200_000)
        # Plano que passa da meta
        self.post(cid, 5, self.plan(goal="40.000,00"))
        self.assertIn("O plano passa da meta em R$ 2.000,00.", self.html(cid, 5))

    def test_items_move_add_and_remove_without_javascript(self):
        cid = self.new_draft()
        self.post(cid, 5, self.plan(), acao="down:1")
        labels = [r["label"] for r in self.query("SELECT label FROM fund_plan_items WHERE campaign_id=? ORDER BY position", (cid,))]
        self.assertEqual(labels, ["Mão de obra", "Telhas e estrutura de madeira", "Calhas, rufos e forro"])
        data = self.plan(items=[("Mão de obra", "12.500,00"), ("Telhas e estrutura de madeira", "24.000,00"), ("Calhas, rufos e forro", "5.500,00")])
        self.post(cid, 5, data, acao="up:3")
        labels = [r["label"] for r in self.query("SELECT label FROM fund_plan_items WHERE campaign_id=? ORDER BY position", (cid,))]
        self.assertEqual(labels, ["Mão de obra", "Calhas, rufos e forro", "Telhas e estrutura de madeira"])
        self.post(cid, 5, self.plan(), acao="add")
        self.assertEqual(len(self.query("SELECT id FROM fund_plan_items WHERE campaign_id=?", (cid,))), 4)
        self.post(cid, 5, self.plan(), acao="rm:2")
        labels = [r["label"] for r in self.query("SELECT label FROM fund_plan_items WHERE campaign_id=? ORDER BY position", (cid,))]
        self.assertEqual(labels, ["Telhas e estrutura de madeira", "Calhas, rufos e forro"])

    def test_policy_limits_goal_item_and_reserve(self):
        cid = self.new_draft()
        # Primeira campanha: teto menor (R$ 50.000 neste teste)
        self.post(cid, 5, self.plan(items=(("Telhas", "60.000,00"),), goal="60.000,00"))
        page = self.html(cid, 5)
        self.assertIn("Pela política do site, a primeira campanha pode ir até R$ 50.000.", page)
        self.assertIn("É a primeira campanha da igreja.", page)
        # Depois de uma campanha concluída, vale a meta máxima geral
        self.run_sql("INSERT INTO fund_campaigns(group_id,status,created,updated) VALUES(?, 'concluida', 0, 0)", (self.gid,))
        page = self.html(cid, 5)
        self.assertNotIn("a primeira campanha pode ir", page)
        self.assertIn("É a 2ª campanha da igreja.", page)
        # Item abaixo do mínimo, reserva acima de 10%, meta abaixo do mínimo da política
        self.post(cid, 5, self.plan(items=(("Pregos", "20,00"), ("Telhas", "1.000,00")), goal="1.170,00", reserve="150,00"))
        page = self.html(cid, 5)
        self.assertIn("Cada item precisa ser de pelo menos R$ 50.", page)
        self.assertIn("A reserva pode ser de até 10% da soma dos itens: R$ 102,00.", page)
        self.post(cid, 5, self.plan(items=(("Telhas", "60,00"),), goal="60,00"))
        self.assertIn("A meta precisa ser de pelo menos R$ 100.", self.html(cid, 5))
        # O teto muda com a política
        with self.app.app_context():
            db = get_db()
            with db:
                fr.save_version(db, {"id": 1}, dict(fr.policy(db), goal_max_cents=4_000_000), "Teto menor")
        self.post(cid, 5, self.plan())
        self.assertIn("Pela política do site, a meta pode ir até R$ 40.000.", self.html(cid, 5))
        self.post(cid, 5, self.plan(items=(("Telhas", "30.000,00"),), goal="30.000,00"))
        self.assertNotIn("Pela política do site, a meta pode ir até", self.html(cid, 5))

    def test_reserve_counts_in_the_sum(self):
        cid = self.new_draft()
        self.post(cid, 5, self.plan(items=(("Telhas", "20.000,00"), ("Mão de obra", "18.000,00")), reserve="2.000,00", goal="40.000,00"))
        page = self.html(cid, 5)
        self.assertNotIn("para o plano bater com a meta", page)
        self.assertIn("O plano bate com a meta", page)
        self.assertIn("Reserva para imprevistos", page)

    def test_unreadable_value_keeps_what_was_typed(self):
        cid = self.new_draft()
        r = self.post(cid, 5, self.plan(goal="quarenta mil"))
        self.assertEqual(r.status_code, 422)
        page = r.get_data(as_text=True)
        self.assertIn("Escreva a meta só com números", page)
        self.assertIn('value="quarenta mil"', page)
        self.assertIn('value="Telhas e estrutura de madeira"', page)       # o resto do que foi digitado continua
        self.assertEqual(len(self.query("SELECT id FROM fund_plan_items WHERE campaign_id=?", (cid,))), 3)

    def test_quote_attachment(self):
        cid = self.new_draft()
        data = self.plan()
        files = {"it0_quote": [("Orçamento madeireira.pdf", b"%PDF-1.4\n% orcamento\n")]}
        self.assertEqual(self.post(cid, 5, data, files=files).status_code, 303)
        item = self.one("SELECT * FROM fund_plan_items WHERE campaign_id=? AND position=1", (cid,))
        self.assertIsNotNone(item["quote_id"])
        f = self.one("SELECT * FROM fund_files WHERE id=?", (item["quote_id"],))
        self.assertEqual((f["mime"], f["name"]), ("application/pdf", "Orcamento madeireira.pdf"))
        r = self.ana.get(f"/campanhas/{cid}/orcamentos/{f['id']}")
        self.assertEqual(r.status_code, 200)
        self.assertIn("attachment", r.headers["Content-Disposition"])
        # O anexo continua quando o item muda de lugar, e sai quando tirado
        data["it0_id"] = str(item["id"])
        self.post(cid, 5, data, acao="down:1")
        moved = self.one("SELECT quote_id FROM fund_plan_items WHERE campaign_id=? AND position=2", (cid,))
        self.assertEqual(moved["quote_id"], f["id"])
        # Arquivo que não é orçamento
        r = self.post(cid, 5, self.plan(), files={"it1_quote": [("virus.exe", b"MZ\x90\x00")]})
        self.assertEqual(r.status_code, 422)
        self.assertIn("Envie o orçamento em PDF, JPG, PNG ou WEBP.", r.get_data(as_text=True))


class PhotosTest(WizardBase):
    def test_cover_upload_crops_alt_and_exif(self):
        cid = self.new_draft()
        r = self.post(cid, 3, {}, files={"capa": [("capa.jpg", picture(exif_gps=True))]}, acao="enviar_fotos")
        self.assertEqual(r.status_code, 303)
        row = self.one("SELECT * FROM fund_photos WHERE campaign_id=?", (cid,))
        self.assertEqual((row["role"], row["src_w"], row["src_h"]), ("capa", 1600, 900))
        img = Image.open(io.BytesIO(row["data"]))
        self.assertEqual(img.format, "WEBP")
        self.assertFalse(dict(img.getexif()))                      # localização e dados do celular tirados
        self.assertEqual(Image.open(io.BytesIO(row["wide"])).size, (1200, 675))
        self.assertEqual(Image.open(io.BytesIO(row["thumb"])).size, (480, 360))
        page = self.html(cid, 3)
        self.assertIn("Descreva a capa para quem não enxerga a tela", page)
        self.assertIn("No celular, 4:3", page)
        self.assertIn("No computador e ao compartilhar, 16:9", page)
        self.assertIn("Localização e dados do celular tirados da foto", page)
        # Enquadramento: o ponto muda os dois recortes
        pid = row["id"]
        self.post(cid, 3, {f"fx_{pid}": "0", f"fy_{pid}": "100", f"alt_{pid}": "Fachada do templo com andaime na lateral"})
        moved = self.one("SELECT fx, fy, thumb FROM fund_photos WHERE id=?", (pid,))
        self.assertEqual((moved["fx"], moved["fy"]), (0.0, 1.0))
        self.assertNotEqual(bytes(moved["thumb"]), bytes(row["thumb"]))     # o 4:3 anda para a esquerda; o 16:9 é a foto inteira
        self.assertIn("object-position:0% 50%", self.html(cid, 3))

    def test_photo_errors(self):
        cid = self.new_draft()
        r = self.post(cid, 3, {}, files={"capa": [("p.jpg", picture(800, 600))]}, acao="enviar_fotos")
        self.assertEqual(r.status_code, 422)
        self.assertIn("A foto tem 800 × 600. Envie uma com pelo menos 1200 × 675.", r.get_data(as_text=True))
        r = self.post(cid, 3, {}, files={"capa": [("p.gif", picture(fmt="GIF"))]}, acao="enviar_fotos")
        self.assertIn("Este arquivo não é uma foto. Envie JPG, PNG ou WEBP.", r.get_data(as_text=True))
        r = self.post(cid, 3, {}, files={"capa": [("p.txt", b"isto nao e uma foto")]}, acao="enviar_fotos")
        self.assertIn("Este arquivo não é uma foto.", r.get_data(as_text=True))
        with patch("fund_campaigns.PHOTO_MAX_BYTES", 1000):
            r = self.post(cid, 3, {}, files={"capa": [("p.jpg", picture())]}, acao="enviar_fotos")
        self.assertRegex(r.get_data(as_text=True), r"A foto tem \d+ MB\. O limite é")
        self.assertEqual(self.photo_ids(cid), [])

    def test_alt_text_required_for_every_photo(self):
        cid = self.new_draft()
        self.post(cid, 3, {"has_minors": "nao"}, files={"capa": [("c.jpg", picture(seed=1))], "galeria": [("g1.jpg", picture(seed=2)), ("g2.jpg", picture(seed=3))]},
                  acao="enviar_fotos")
        ids = self.photo_ids(cid)
        self.assertEqual(len(ids), 3)
        page = self.html(cid, 3)
        self.assertIn("Descreva a capa para quem não enxerga a tela.", page)
        self.assertEqual(page.count("Falta descrever esta foto"), 2)
        self.assertIn("Faltam 3 coisas", page)
        # Remover a foto da galeria sem script
        gal = [r["id"] for r in self.query("SELECT id FROM fund_photos WHERE campaign_id=? AND role='galeria' ORDER BY position", (cid,))]
        self.post(cid, 3, {}, acao=f"tirar:{gal[0]}")
        self.assertEqual(len(self.photo_ids(cid)), 2)

    def test_children_need_authorization(self):
        cid = self.new_draft()
        self.post(cid, 3, {"has_minors": "sim"}, files={"capa": [("c.jpg", picture())]}, acao="enviar_fotos")
        self.assertIn("Marque a autorização ou tire as fotos com crianças.", self.html(cid, 3))
        self.post(cid, 3, {"has_minors": "sim", "minors_ok": "1"})
        self.assertNotIn("Marque a autorização", self.html(cid, 3))
        self.assertEqual(self.camp(cid)["minors_ok"], 1)

    def test_repeated_photo_from_another_campaign_is_flagged(self):
        a = self.new_draft()
        self.post(a, 3, {}, files={"capa": [("c.jpg", picture(seed=7))]}, acao="enviar_fotos")
        b = self.new_draft()
        # A mesma foto, menor e em PNG: a impressão perceptual acha igual
        r = self.post(b, 3, {}, files={"capa": [("c.png", picture(1400, 788, seed=7, fmt="PNG"))]}, acao="enviar_fotos")
        self.assertEqual(r.status_code, 303)
        row = self.one("SELECT dup_campaign_id FROM fund_photos WHERE campaign_id=?", (b,))
        self.assertEqual(row["dup_campaign_id"], a)
        self.assertIn("Esta foto já aparece em outra campanha do site.", self.html(b, 3))
        # Foto diferente não alerta
        c = self.new_draft()
        self.post(c, 3, {}, files={"capa": [("c.jpg", picture(seed=99))]}, acao="enviar_fotos")
        self.assertIsNone(self.one("SELECT dup_campaign_id FROM fund_photos WHERE campaign_id=?", (c,))["dup_campaign_id"])
        self.assertIn("Foto nova: não aparece em outra campanha do site", self.html(c, 3))

    def test_gallery_limit(self):
        cid = self.new_draft()
        with patch("fundraising.GALLERY_MAX", 2):
            r = self.post(cid, 3, {}, files={"galeria": [(f"g{i}.jpg", picture(seed=20 + i)) for i in range(3)]}, acao="enviar_fotos")
        self.assertEqual(r.status_code, 422)
        self.assertIn("A galeria já tem 2 fotos, o máximo.", r.get_data(as_text=True))
        self.assertEqual(len(self.photo_ids(cid)), 2)


class RulesStepTest(WizardBase):
    def test_deadline_inside_policy_and_place(self):
        cid = self.new_draft()
        far = (fcamp.today() + fcamp.timedelta(days=400)).isoformat()
        self.post(cid, 6, {"start_mode": "aprovada", "ends_on": far, "place_mode": "outro", "talk_on": "1"})
        page = self.html(cid, 6)
        self.assertIn("A campanha pode durar até 365 dias", page)
        self.assertIn("Marque o local no mapa.", page)
        self.assertIn('data-events-map data-mode="pick"', page)          # o mesmo seletor de mapa dos eventos
        near = (fcamp.today() + fcamp.timedelta(days=3)).isoformat()
        self.post(cid, 6, {"start_mode": "aprovada", "ends_on": near, "place_mode": "outro", "place_label": "Jardim Itatinga, Campinas",
                           "lat": "-22.95", "lng": "-47.10", "place_approx": "1"})
        page = self.html(cid, 6)
        self.assertIn("A campanha precisa durar pelo menos 7 dias", page)
        self.assertNotIn("Marque o local no mapa.", page)
        row = self.camp(cid)
        self.assertEqual((row["lat"], row["lng"], row["place_approx"], row["talk_on"]), (-22.95, -47.1, 1, 0))
        # Começo numa data: o prazo conta a partir dela
        start = fcamp.today() + fcamp.timedelta(days=60)
        self.post(cid, 6, {"start_mode": "data", "starts_on": start.strftime("%d/%m/%Y"), "ends_on": (start + fcamp.timedelta(days=360)).isoformat(),
                           "place_mode": "oculto"})
        self.assertNotIn("A campanha pode durar até", self.html(cid, 6))
        self.assertEqual(self.camp(cid)["starts_on"], start.isoformat())

    def test_followers_count_is_real(self):
        cid = self.new_draft()
        self.assertIn("Hoje ninguém receberia o aviso", self.html(cid, 6))
        # Beto segue a página, Gabriel segue a Ana (quem criou); Ana não conta a si mesma
        self.run_sql("INSERT INTO group_members(group_id,user_id,role,created) VALUES(?,3,'membro',0)", (self.gid,))
        self.run_sql("INSERT INTO follows(follower_id,target_id,created) VALUES(1,2,0)")
        self.run_sql("INSERT INTO follows(follower_id,target_id,created) VALUES(3,2,0)")       # Beto de novo: conta uma vez
        page = self.html(cid, 6)
        self.assertIn("2 pessoas recebem um aviso no sino", page)
        self.assertIn("Cada pessoa recebe um aviso só.", page)
        self.assertIn("a cada 14 dias", page)


class ConflictTest(WizardBase):
    def test_two_people_on_the_same_step(self):
        cid = self.new_draft()
        self.staff(3, perms=("arrecadacao",))
        old_rev = self.rev(cid)                                      # as duas telas abriram nesta revisão
        self.assertEqual(self.post(cid, 4, {"story": "Versão do Beto"}, client=self.beto, rev=old_rev).status_code, 303)
        r = self.post(cid, 4, {"story": "Versão da Ana"}, rev=old_rev)
        self.assertEqual(r.status_code, 409)
        page = r.get_data(as_text=True)
        self.assertRegex(page, r"Beto Lima alterou esta etapa às \d\d:\d\d")
        self.assertIn("Ver a versão de Beto", page)
        self.assertIn("Versão da Ana", page)                         # nada do que ela digitou se perdeu
        self.assertEqual(self.camp(cid)["story"], "Versão do Beto")  # e não sobrescreveu
        # A tela devolvida já leva a revisão nova: gravar de novo é a decisão dela
        new_rev = re.search(r'name="rev" value="(\d+)"', page).group(1)
        self.assertEqual(self.post(cid, 4, {"story": "Versão da Ana"}, rev=new_rev).status_code, 303)
        self.assertEqual(self.camp(cid)["story"], "Versão da Ana")

    def test_other_step_changed_is_not_a_conflict(self):
        cid = self.new_draft()
        self.staff(3, perms=("arrecadacao",))
        old_rev = self.rev(cid)
        self.post(cid, 2, {"title": "Título do Beto"}, client=self.beto, rev=old_rev)
        self.assertEqual(self.post(cid, 4, {"story": "História da Ana"}, rev=old_rev).status_code, 303)
        row = self.camp(cid)
        self.assertEqual((row["title"], row["story"]), ("Título do Beto", "História da Ana"))


class SendTest(WizardBase):
    def test_cannot_send_without_photo_alt_plan_and_destinations(self):
        self.ready_church()
        cid = self.new_draft()
        self.fill_all(cid)
        # Sem foto
        self.run_sql("UPDATE fund_photos SET campaign_id=-1 WHERE campaign_id=?", (cid,))
        self.send(cid)
        self.assertEqual(self.camp(cid)["status"], "rascunho")
        self.assertIn("Envie a foto de capa", self.html(cid, 7))
        self.run_sql("UPDATE fund_photos SET campaign_id=? WHERE campaign_id=-1", (cid,))
        # Sem descrição
        self.run_sql("UPDATE fund_photos SET alt_text='' WHERE campaign_id=?", (cid,))
        self.send(cid)
        self.assertEqual(self.camp(cid)["status"], "rascunho")
        self.run_sql("UPDATE fund_photos SET alt_text='Fachada do templo com o telhado velho' WHERE campaign_id=?", (cid,))
        # Plano que não bate com a meta
        self.post(cid, 5, self.plan(goal="45.000,00"))
        self.send(cid)
        self.assertEqual(self.camp(cid)["status"], "rascunho")
        page = self.html(cid, 7)
        self.assertIn("Faltam R$ 3.000,00 para o plano bater com a meta", page)
        self.assertIn('aria-disabled="true"', page)
        # Sem sobra e sem falta
        self.post(cid, 5, self.plan(surplus="", shortfall="outro", other=""))
        self.send(cid)
        self.assertEqual(self.camp(cid)["status"], "rascunho")
        page = self.html(cid, 7)
        self.assertIn("Diga para onde vai o dinheiro que sobrar.", page)
        self.assertIn("Escreva para onde vai o valor se a meta não for alcançada.", page)
        # Tudo certo: pronto
        self.post(cid, 5, self.plan())
        r = self.send(cid)
        self.assertEqual(r.status_code, 303)
        row = self.camp(cid)
        self.assertEqual((row["status"], row["revision"]), ("aguarda_responsavel", 1))     # os estados são da etapa 6 (fund_states)
        self.assertIn("Aguardando a assinatura do responsável", self.html(cid, 7))
        # Mudar uma etapa desfaz o envio
        self.post(cid, 4, {"story": STORY + " Obrigado."})
        self.assertEqual(self.camp(cid)["status"], "rascunho")
        self.assertIn("Enviar de novo para assinatura", self.html(cid, 7))

    def test_cannot_send_before_release(self):
        cid = self.new_draft()
        self.fill_all(cid)
        self.send(cid)
        self.assertEqual(self.camp(cid)["status"], "rascunho")
        page = self.html(cid, 7)
        self.assertIn("Antes de começar", page)
        self.assertIn("Termo de adesão assinado", page)

    def test_review_shows_page_terms_and_signers(self):
        self.ready_church()
        cid = self.new_draft()
        self.fill_all(cid)
        page = self.html(cid, 7)
        self.assertIn("Tudo pronto", page)
        self.assertIn("A meta é R$ 42.000 em 3 itens.", page)
        self.assertIn("Se sobrar, vai para pintura do salão de entrada.", page)
        self.assertIn("Ana Maria Souza, responsável pela página, e depois Beto Lima, da tesouraria.", page)
        self.assertIn("Como a página vai ficar", page)
        self.assertIn("Telhado novo do templo", page)
        r = self.ana.get(f"/campanhas/{cid}/previa")
        self.assertEqual(r.status_code, 200)
        self.assertIn("Prévia: só a equipe vê.", r.get_data(as_text=True))
        self.assertIn("noindex", r.headers["X-Robots-Tag"])
        self.assertEqual(self.beto.get(f"/campanhas/{cid}/previa").status_code, 200)     # Beto tem arrecadação
        self.assertEqual(self.owner.get(f"/campanhas/{cid}/previa").status_code, 404)

    def test_stale_review_does_not_send(self):
        self.ready_church()
        cid = self.new_draft()
        self.fill_all(cid)
        old = self.rev(cid)
        self.post(cid, 4, {"story": STORY + " Mais um detalhe."}, client=self.beto)
        r = self.ana.post(f"/campanhas/{cid}/enviar", data={"csrf_token": "tok", "rev": old})
        self.assertEqual(r.status_code, 303)
        self.assertEqual(self.camp(cid)["status"], "rascunho")

    def test_delete_draft(self):
        cid = self.new_draft()
        self.post(cid, 3, {}, files={"capa": [("c.jpg", picture())]}, acao="enviar_fotos")
        r = self.ana.post(f"/campanhas/{cid}/apagar", data={"csrf_token": "tok", "rev": self.rev(cid)})
        self.assertEqual(r.status_code, 303)
        self.assertIsNone(self.camp(cid))
        self.assertEqual(self.query("SELECT id FROM fund_photos WHERE campaign_id=?", (cid,)), [])


class UnitTest(WizardBase):
    def test_crop_box_and_object_position_agree(self):
        self.assertEqual(fcamp.crop_box(1600, 900, 16 / 9, .5, .5), (0, 0, 1600, 900))
        self.assertEqual(fcamp.crop_box(1600, 900, 4 / 3, .5, .5), (200, 0, 1200, 900))
        self.assertEqual(fcamp.crop_box(1600, 900, 4 / 3, 0, .5)[0], 0)
        self.assertEqual(fcamp.object_position(1600, 900, 4 / 3, 1, .5), "100% 50%")
        self.assertEqual(fcamp.object_position(1600, 900, 16 / 9, .2, .9), "50% 50%")

    def test_prohibited_patterns(self):
        rules = fcamp.prohibited_rules(fr.defaults())
        for text in ("Quem contribuir recebe a bênção em dobro.", "Todo aquele que ofertar terá prosperidade.",
                     "Sua semente volta multiplicada cem vezes.", "Vamos fazer uma rifa de uma bicicleta.",
                     "Vote em nosso candidato a vereador.", "Ajude a quitar a dívida pessoal do irmão Carlos."):
            self.assertIsNotNone(fcamp.prohibited(text, rules), text)
        for text in (STORY, "Quem contribuir recebe um recibo por e-mail.", "Oramos pela cura dos enfermos toda quarta.",
                     "A bênção de Deus está sobre esta casa."):
            self.assertIsNone(fcamp.prohibited(text, rules), text)


class ChurchHomeTest(WizardBase):
    def test_home_lists_drafts_and_starts_one(self):
        home = self.ana.get(self.home).get_data(as_text=True)
        self.assertIn("Começar uma campanha", home)
        self.assertIn("Nenhuma campanha ainda.", home)
        cid = self.new_draft()
        self.post(cid, 2, {"title": "Telhado novo do templo"})
        home = self.ana.get(self.home).get_data(as_text=True)
        self.assertIn("Telhado novo do templo", home)
        self.assertIn("Rascunho · 1 de 7 etapas", home)
        # Quem só tem tesouraria vê a arrecadação, mas não a lista de rascunhos
        self.staff(3, perms=("tesouraria",))
        self.assertNotIn("Começar uma campanha", self.beto.get(self.home).get_data(as_text=True))

    def test_fund_screens_keep_the_signed_in_header_and_show_the_church(self):
        """A igreja ia para o modelo com o nome g e escondia o g do Flask: o topo mostrava "Entrar" para quem já
        tinha entrado, e o nome da igreja sumia da prévia e do cartão de compartilhamento."""
        name = self.one("SELECT name FROM groups WHERE id=?", (self.gid,))["name"]
        cid = self.new_draft()
        self.post(cid, 2, {"title": "Telhado novo do templo"})
        for path in (self.home, self.home + "/adesao", self.surl(cid, 1), self.surl(cid, 2), f"/campanhas/{cid}/previa"):
            html = self.ana.get(path).get_data(as_text=True)
            self.assertIn('aria-label="Minha conta, Ana"', html, path)
            self.assertNotIn(">Entrar</", html, path)
        self.assertIn(f"{name} · ", self.ana.get(self.surl(cid, 2)).get_data(as_text=True))
        self.assertIn(name, self.ana.get(f"/campanhas/{cid}/previa").get_data(as_text=True).split("fw-share")[-1])

    def test_team_reminds_the_responsible_from_step_one(self):
        self.publish_adhesion()
        cid = self.new_draft()
        self.staff(3, perms=("arrecadacao",))
        page = self.html(cid, 1, self.beto)
        self.assertIn("Avisar Ana", page)
        self.assertIn("Só Ana Maria Souza, responsável pela página, pode resolver.", page)
        r = self.beto.post(self.home + "/avisar", data={"csrf_token": "tok", "rev": self.rev(cid), "volta": self.surl(cid, 1)})
        self.assertEqual(r.status_code, 303)
        self.assertTrue(r.headers["Location"].endswith(self.surl(cid, 1)))
        self.assertEqual(self.mails[-1][0], "ana@example.invalid")
        # Endereço de volta de fora do assistente é ignorado
        r = self.beto.post(self.home + "/avisar", data={"csrf_token": "tok", "volta": "https://exemplo.invalid/"})
        self.assertTrue(r.headers["Location"].endswith(self.home))


class ConflictPlanTest(WizardBase):
    def test_conflict_on_the_plan_keeps_the_typed_items(self):
        cid = self.new_draft()
        self.staff(3, perms=("arrecadacao",))
        old = self.rev(cid)
        self.post(cid, 5, self.plan(), client=self.beto, rev=old)
        r = self.post(cid, 5, self.plan(items=(("Piso novo", "8.000,00"),), goal="8.000,00"), rev=old)
        self.assertEqual(r.status_code, 409)
        page = r.get_data(as_text=True)
        self.assertIn('value="Piso novo"', page)
        self.assertIn('value="8.000,00"', page)
        labels = [x["label"] for x in self.query("SELECT label FROM fund_plan_items WHERE campaign_id=? ORDER BY position", (cid,))]
        self.assertEqual(labels[0], "Telhas e estrutura de madeira")

    def test_two_editors_keep_the_quote_nobody_removed(self):
        """Ana e Beto abrem o plano com um orçamento anexado. Beto grava primeiro; Ana recebe o conflito e grava de novo.
        O anexo continua, porque ninguém tirou: os itens mantêm o número entre gravações."""
        cid = self.new_draft()
        self.staff(3, perms=("arrecadacao",))
        files = {"it0_quote": [("Orçamento madeireira.pdf", b"%PDF-1.4\n% orcamento\n")]}
        self.assertEqual(self.post(cid, 5, self.plan(), files=files).status_code, 303)
        rows = self.query("SELECT id, quote_id FROM fund_plan_items WHERE campaign_id=? ORDER BY position", (cid,))
        quote = rows[0]["quote_id"]
        self.assertIsNotNone(quote)
        data = self.plan()                                         # as duas telas trazem os números dos itens
        for i, r in enumerate(rows):
            data[f"it{i}_id"] = str(r["id"])
        old = self.rev(cid)
        beto = dict(data, it1_value="12.000,00", it2_value="6.000,00")
        self.assertEqual(self.post(cid, 5, beto, client=self.beto, rev=old).status_code, 303)
        after = self.query("SELECT id, quote_id FROM fund_plan_items WHERE campaign_id=? ORDER BY position", (cid,))
        self.assertEqual([r["id"] for r in after], [r["id"] for r in rows])     # gravar não troca o número dos itens
        self.assertEqual(after[0]["quote_id"], quote)
        ana = dict(data, it0_label="Telhas, madeira e pregos")
        r = self.post(cid, 5, ana, rev=old)
        self.assertEqual(r.status_code, 409)
        page = r.get_data(as_text=True)
        self.assertIn("Orcamento madeireira.pdf", page)            # a tela de conflito mostra o anexo que está gravado
        new_rev = re.search(r'name="rev" value="(\d+)"', page).group(1)
        self.assertEqual(self.post(cid, 5, ana, rev=new_rev).status_code, 303)
        final = self.query("SELECT id, label, quote_id FROM fund_plan_items WHERE campaign_id=? ORDER BY position", (cid,))
        self.assertEqual(final[0]["label"], "Telhas, madeira e pregos")
        self.assertEqual(final[0]["quote_id"], quote)
        self.assertIsNotNone(self.one("SELECT id FROM fund_files WHERE id=?", (quote,)))
        # Tirar um item continua apagando só ele e o anexo dele
        self.post(cid, 5, ana, acao="rm:1")
        left = self.query("SELECT id, quote_id FROM fund_plan_items WHERE campaign_id=? ORDER BY position", (cid,))
        self.assertEqual([r["id"] for r in left], [r["id"] for r in rows[1:]])
        self.assertIsNone(self.one("SELECT id FROM fund_files WHERE id=?", (quote,)))
