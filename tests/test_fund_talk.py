"""Arrecadação, etapa 11: orações e comentários da campanha.

Linha 11 da seção 14: 12+, beta e suspensão valem; um "Orei hoje" por dia; link recusado; ocultar pela equipe. E ainda:
limite de 10 por hora, oração "só a igreja vê" invisível ao público, o aviso agrupado uma vez por dia, comentários pelo post
âncora (desligados e com aprovação), a denúncia pelo fluxo da comunidade e nenhum on...= no HTML. Ana é a responsável pela
página; Beto, da equipe com arrecadação e tesouraria; Caio tem conta sem data de nascimento; o dono do site é o usuário 1.
"""
import re
import time
from unittest.mock import patch

import community
import fund_states as fst
import fund_talk as ft
from core import get_db
from test_fund_notices import NoticeBase


class TalkBase(NoticeBase):
    def setUp(self):
        super().setUp()
        self.cid = self.opened()
        self.path = self.page_url(self.cid)
        self.marta = self.person("Marta Silva")
        self.mc = self.client(self.marta)

    def page(self, client, query=""):
        r = client.get(self.path + query)
        self.assertEqual(r.status_code, 200)
        return r.get_data(as_text=True)

    def pray(self, client, body=None, vis="publica", share=False, **headers):
        data = {"csrf_token": "tok", "acao": "hoje"} if body is None else {"csrf_token": "tok", "acao": "escrever", "body": body, "vis": vis}
        if share:
            data["compartilhar"] = "1"
        return client.post(f"/campanhas/{self.cid}/orar", data=data, headers=headers)

    def comment(self, client, body, **headers):
        return client.post(f"/campanhas/{self.cid}/comentar", data={"csrf_token": "tok", "body": body}, headers=headers)

    def prayers(self):
        return [dict(r) for r in self.query("SELECT * FROM fund_prayers WHERE campaign_id=? ORDER BY id", (self.cid,))]

    def days(self):
        return [dict(r) for r in self.query("SELECT * FROM fund_prayer_days WHERE campaign_id=? ORDER BY day, user_id", (self.cid,))]

    def anchor(self):
        return self.one("SELECT anchor_post_id FROM fund_talk WHERE campaign_id=?", (self.cid,))["anchor_post_id"]

    def set_mode(self, client, mode):
        return client.post(f"/campanhas/{self.cid}/conversa", data={"csrf_token": "tok", "comentarios": mode})

    def section(self, html):
        start = html.find('id="oracoes"')
        self.assertNotEqual(start, -1, "a seção de orações não está na página")
        return html[start:html.find("</section>", start)]


class TabsTest(TalkBase):
    def test_two_tabs_prayers_first_and_without_script(self):
        html = self.page(self.visitor)
        part = self.section(html)
        self.assertIn("Orações e comentários", part)
        self.assertRegex(part, r'id="ft-aba-or"[^>]*checked')
        self.assertNotRegex(part, r'id="ft-aba-cm"[^>]*checked')
        self.assertIn("Seja a primeira pessoa a orar por esta campanha.", part)      # estado vazio
        self.assertIn("Nenhum comentário ainda.", part)
        self.assertIn("Entre na sua conta", part)
        self.assertRegex(self.section(self.page(self.visitor, "?aba=comentarios")), r'id="ft-aba-cm"[^>]*checked')
        self.assertIn("fund_talk.js", html)
        # a ordem da tela: novidades, orações e comentários, quem organiza
        self.assertLess(html.find('id="novidades"'), html.find('id="oracoes"'))
        self.assertLess(html.find('id="oracoes"'), html.find('id="organiza"'))

    def test_no_section_when_the_wizard_turned_talk_off(self):
        self.run_sql("UPDATE fund_campaigns SET talk_on=0 WHERE id=?", (self.cid,))
        html = self.page(self.visitor)
        self.assertNotIn('id="oracoes"', html)
        self.assertEqual(self.pray(self.mc).status_code, 404)

    def test_no_section_before_it_opens(self):
        draft = self.new_draft()
        self.fill_all(draft)
        r = self.ana.get(self.page_url(draft))
        self.assertEqual(r.status_code, 200)
        self.assertNotIn('id="oracoes"', r.get_data(as_text=True))

    def test_no_inline_handlers(self):
        self.assertEqual(self.pray(self.mc, "Que a obra termine antes das chuvas.").status_code, 303)
        self.assertEqual(self.comment(self.mc, "Vocês aceitam ajuda com mão de obra? @ana").status_code, 303)
        pid = self.prayers()[0]["id"]
        fragment = self.mc.get(f"/campanhas/{self.cid}/oracoes?antes={pid + 1}").get_json()["html"]
        for client in (self.visitor, self.mc, self.ana, self.owner, self.caio):
            for query in ("", "?aba=comentarios"):
                html = self.page(client, query)
                self.assertIsNone(re.search(r"<[a-zA-Z][^<>]*\son[a-z]+\s*=", html), query)
                for script in re.findall(r"<script(?![^>]*\bsrc=)[^>]*>", html):
                    self.assertIn("nonce=", script)
        self.assertIsNone(re.search(r"<[a-zA-Z][^<>]*\son[a-z]+\s*=", fragment))
        self.assertIn("Que a obra termine antes das chuvas.", fragment)


class PrayTodayTest(TalkBase):
    def test_one_pray_today_per_person_per_day_and_the_public_count(self):
        self.assertEqual(self.pray(self.mc).status_code, 303)
        self.assertEqual(self.pray(self.mc).status_code, 303)             # de novo no mesmo dia: nada muda
        self.assertEqual(len(self.days()), 1)
        html = self.section(self.page(self.mc))
        self.assertIn("<b>1 pessoa</b> orou por esta campanha.", html)
        self.assertRegex(html, r'aria-pressed="true" disabled>.*Você orou hoje')
        joao = self.person("João Pedro")
        r = self.pray(self.client(joao), **{"X-Requested-With": "fetch"})
        self.assertEqual(r.get_json()["people"], 2)
        self.assertEqual(r.get_json()["people_count"], "2 pessoas")
        self.assertIn("<b>2 pessoas</b> oraram por esta campanha.", self.page(self.visitor))
        # no dia seguinte a Marta marca de novo; a contagem é de pessoas diferentes
        with patch("fund_talk._now", return_value=int(time.time()) + 86400):
            self.assertEqual(self.pray(self.mc).status_code, 303)
        self.assertEqual(len(self.days()), 3)
        self.assertIn("<b>2 pessoas</b> oraram", self.page(self.visitor))
        # quem ora passa a acompanhar
        self.assertEqual(self.one("SELECT source FROM fund_follows WHERE campaign_id=? AND user_id=?", (self.cid, self.marta))["source"], "orou")

    def test_who_stopped_following_is_not_followed_again_by_praying(self):
        self.assertEqual(self.mc.post(f"/campanhas/{self.cid}/acompanhar", data={"csrf_token": "tok", "acao": "deixar"}).status_code, 303)
        self.pray(self.mc)
        self.pray(self.mc, "Senhor, guarda quem vai subir no telhado.")
        self.assertEqual(self.one('SELECT "on" FROM fund_follows WHERE campaign_id=? AND user_id=?', (self.cid, self.marta))[0], 0)

    def test_count_is_not_a_money_count(self):
        """Contagem de orações não é dinheiro: 3 pessoas aparecem como 3, sem "menos de 5"."""
        for name in ("A Um", "B Dois", "C Três"):
            self.pray(self.client(self.person(name)))
        html = self.page(self.visitor)
        self.assertIn("<b>3 pessoas</b> oraram", html)


class RulesTest(TalkBase):
    def test_account_needed(self):
        r = self.pray(self.visitor)
        self.assertEqual(r.status_code, 303)
        self.assertIn("/entrar?next=", r.headers["Location"])
        self.assertEqual(self.days(), [])

    def test_twelve_or_more(self):
        r = self.pray(self.caio)                        # sem data de nascimento: a pergunta da comunidade
        self.assertEqual(r.status_code, 303)
        self.assertIn("/comunidade/idade", r.headers["Location"])
        kid = self.client(self.person("Lucas Criança", birth="2016-05-01"))
        self.assertEqual(self.pray(kid).status_code, 303)
        self.assertEqual(self.pray(kid, "Uma oração").status_code, 303)
        self.assertEqual(self.comment(kid, "Oi").status_code, 303)
        self.assertEqual(self.days(), [])
        self.assertEqual(self.prayers(), [])
        html = self.section(self.page(kid))
        self.assertIn("são para quem tem 12 anos ou mais", html)
        self.assertNotIn('name="body"', html)
        teen = self.client(self.person("Pedro Ramos", birth="2012-01-01"))     # 14 anos: pode orar
        self.assertEqual(self.pray(teen, "Orando para que a madeira chegue no prazo.").status_code, 303)
        self.assertEqual(len(self.prayers()), 1)

    def test_suspension(self):
        self.run_sql("INSERT INTO community_bans(user_id,until,reason,by_id,created) VALUES(?,0,'teste',1,0)", (self.marta,))
        self.assertEqual(self.pray(self.mc).status_code, 303)
        self.assertEqual(self.pray(self.mc, "Uma oração").status_code, 303)
        self.assertEqual(self.comment(self.mc, "Um comentário").status_code, 303)
        r = self.pray(self.mc, **{"X-Requested-With": "fetch"})
        self.assertEqual(r.status_code, 403)
        self.assertIn("suspensa", r.get_json()["message"])
        self.assertEqual(self.days(), [])
        self.assertEqual(self.prayers(), [])
        html = self.section(self.page(self.mc))
        self.assertIn("Sua participação na comunidade está suspensa", html)
        self.assertNotIn('name="body"', html)

    def test_closed_beta(self):
        self.close_community()
        self.run_sql("INSERT OR REPLACE INTO community_settings(key,value) VALUES('beta','1')")
        community._beta[0] = 0
        self.addCleanup(community._beta.__setitem__, 0, 0)
        # a página da campanha continua abrindo; quem não está no beta vê a contagem e o motivo, sem lista e sem formulário
        html = self.section(self.page(self.mc))
        self.assertIn("abrem junto com a comunidade", html)
        self.assertNotIn('name="body"', html)
        self.assertEqual(self.pray(self.mc).status_code, 404)
        self.assertEqual(self.comment(self.mc, "Oi").status_code, 404)
        self.assertEqual(self.mc.get(f"/campanhas/{self.cid}/oracoes").status_code, 404)
        # quem está no beta participa
        self.run_sql("INSERT INTO community_beta(user_id,created,via) VALUES(?,0,'painel')", (self.marta,))
        self.assertEqual(self.pray(self.mc, "Que a obra termine antes das chuvas.").status_code, 303)
        self.assertEqual(len(self.prayers()), 1)
        self.assertIn("Que a obra termine antes das chuvas.", self.page(self.mc))
        self.assertNotIn("Que a obra termine antes das chuvas.", self.page(self.visitor))

    def test_closed_campaign_reads_but_does_not_take_prayers(self):
        self.pray(self.mc, "Senhor, guarda quem vai subir no telhado.")
        self.status(self.cid, "concluida")
        html = self.section(self.page(self.visitor))
        self.assertIn("Senhor, guarda quem vai subir no telhado.", html)
        self.assertEqual(self.pray(self.mc).status_code, 303)
        self.assertEqual(len(self.days()), 1)          # só a da oração escrita
        self.assertNotIn('name="body"', self.section(self.page(self.mc)))


class WrittenPrayerTest(TalkBase):
    def test_links_are_refused_and_the_text_comes_back(self):
        for body in ("Ore comigo: https://exemplo.com/oracao", "Visite www.golpe.com.br", "Fale comigo em wa.me/5511999999999",
                     "Veja bit.ly/abc", "No site igrejaesperanca.org.br tem mais"):
            with self.subTest(body=body):
                r = self.pray(self.mc, body)
                self.assertEqual(r.status_code, 422)
                html = r.get_data(as_text=True)
                self.assertIn("Orações não aceitam links. Tire o endereço e publique de novo.", html)
                self.assertIn('aria-invalid="true"', html)
                self.assertIn(body.replace("/", "/").split()[0], html)
        self.assertEqual(self.prayers(), [])
        for body in ("Que Deus abençoe o pastor Jorge e a obra.", "Salmo 127.1: se o Senhor não edificar a casa", "Orando às 7.30 todos os dias"):
            self.assertEqual(self.pray(self.mc, body).status_code, 303, body)
        self.assertEqual(len(self.prayers()), 3)

    def test_up_to_500_letters_and_not_empty(self):
        r = self.pray(self.mc, "a" * 501)
        self.assertEqual(r.status_code, 422)
        self.assertIn("passou de 500 letras", r.get_data(as_text=True))
        self.assertEqual(self.pray(self.mc, "   ").status_code, 422)
        self.assertEqual(self.pray(self.mc, "a" * 500).status_code, 303)
        self.assertEqual(len(self.prayers()[0]["body"]), 500)

    def test_ten_per_hour_per_person(self):
        for n in range(10):
            self.assertEqual(self.pray(self.mc, f"Oração número {n}").status_code, 303)
        r = self.pray(self.mc, "A décima primeira")
        self.assertEqual(r.status_code, 422)
        self.assertIn("10 orações na última hora", r.get_data(as_text=True))
        self.assertEqual(len(self.prayers()), 10)
        self.assertEqual(self.pray(self.client(self.person("Outra Pessoa")), "Outra pessoa ora").status_code, 303)
        with patch("fund_talk._now", return_value=int(time.time()) + 3601):
            self.assertEqual(self.pray(self.mc, "Uma hora depois").status_code, 303)

    def test_list_with_name_and_photo_and_writing_counts_as_praying_today(self):
        self.run_sql("UPDATE user_profiles SET avatar_version=3 WHERE user_id=?", (self.marta,))
        r = self.pray(self.mc, "Senhor, guarda quem vai subir no telhado.")
        pid = self.prayers()[0]["id"]
        self.assertTrue(r.headers["Location"].endswith(f"#oracao-{pid}"))
        html = self.section(self.page(self.visitor))
        self.assertIn(f'id="oracao-{pid}"', html)
        self.assertIn("Marta Silva", html)
        self.assertIn(f"/comunidade/foto/{self.marta}?v=3", html)
        self.assertIn("Orações · 1", html)
        self.assertIn("<b>1 pessoa</b> orou", html)
        self.assertEqual(len(self.days()), 1)

    def test_church_only_prayer_is_invisible_to_the_public(self):
        secret = "Pela saúde da minha mãe, que está internada."
        self.assertEqual(self.pray(self.mc, secret, vis="igreja", share=True).status_code, 303)
        row = self.prayers()[0]
        self.assertEqual((row["visibility"], row["share_ok"]), ("igreja", 0))      # "só a igreja" não se compartilha
        other = self.client(self.person("Outra Pessoa"))
        for client in (self.visitor, other, self.caio):
            html = self.page(client)
            self.assertNotIn(secret, html)
            self.assertNotIn("Orações · 1", html)
        frag = other.get(f"/campanhas/{self.cid}/oracoes?antes={row['id'] + 1}").get_json()["html"]
        self.assertNotIn(secret, frag)
        mine = self.section(self.page(self.mc))
        self.assertIn(secret, mine)
        self.assertIn("Só a igreja vê", mine)
        for client in (self.ana, self.beto):
            self.assertIn(secret, self.page(client))
        self.assertEqual(other.post(f"/campanhas/{self.cid}/oracoes/{row['id']}/orei", data={"csrf_token": "tok"}).status_code, 404)
        # e não dá aviso de oração pública
        self.assertEqual(self.notices("campanha_oracao"), [])

    def test_share_only_by_the_author_or_when_allowed(self):
        self.pray(self.mc, "Que a madeira chegue no prazo.")
        self.pray(self.client(self.person("João Pedro")), "Que ninguém se machuque.", share=True)
        marta_id, joao_id = (p["id"] for p in self.prayers())
        visitor = self.section(self.page(self.visitor))
        self.assertIn(f'data-url="{self.path}?oracao={joao_id}#oracao-{joao_id}"', visitor)
        self.assertNotIn(f'data-url="{self.path}?oracao={marta_id}#oracao-{marta_id}"', visitor)
        self.assertIn(f'data-url="{self.path}?oracao={marta_id}#oracao-{marta_id}"', self.section(self.page(self.mc)))

    def test_orei_on_a_prayer_and_delete_own(self):
        self.pray(self.mc, "Que a obra termine antes das chuvas.")
        pid = self.prayers()[0]["id"]
        joao = self.client(self.person("João Pedro"))
        fetch = {"X-Requested-With": "fetch"}
        self.assertEqual(joao.post(f"/campanhas/{self.cid}/oracoes/{pid}/orei", data={"csrf_token": "tok"}, headers=fetch).get_json(),
                         {"ok": True, "message": "", "on": True, "count": 1})
        self.assertIn("Orei · 1", self.page(self.visitor))
        self.assertEqual(joao.post(f"/campanhas/{self.cid}/oracoes/{pid}/orei", data={"csrf_token": "tok"}, headers=fetch).get_json()["count"], 0)
        self.assertEqual(joao.post(f"/campanhas/{self.cid}/oracoes/{pid}/apagar", data={"csrf_token": "tok"}).status_code, 403)
        self.assertEqual(self.mc.post(f"/campanhas/{self.cid}/oracoes/{pid}/apagar", data={"csrf_token": "tok"}).status_code, 303)
        self.assertEqual(self.prayers(), [])

    def test_see_more_with_and_without_script(self):
        people = [self.person(f"Pessoa {n}") for n in range(12)]
        for n, uid in enumerate(people):
            self.pray(self.client(uid), f"Oração da pessoa {n}.")
        html = self.section(self.page(self.visitor))
        self.assertEqual(html.count('class="ft-msg'), 10)
        self.assertIn("Ver mais 2 orações", html)
        self.assertIn("?oracoes=todas#oracoes", html)
        self.assertEqual(self.section(self.page(self.visitor, "?oracoes=todas")).count('class="ft-msg'), 12)
        last = self.prayers()[2]["id"]          # a décima da lista (da mais nova para a mais antiga)
        answer = self.visitor.get(f"/campanhas/{self.cid}/oracoes?antes={last}").get_json()
        self.assertEqual(answer["html"].count('class="ft-msg'), 2)
        self.assertFalse(answer["more"])
        self.assertIn("Oração da pessoa 0.", answer["html"])


class TeamTest(TalkBase):
    def test_team_hides_and_shows_again(self):
        text = "Senhor, guarda quem vai subir no telhado."
        self.pray(self.mc, text)
        pid = self.prayers()[0]["id"]
        url = f"/campanhas/{self.cid}/oracoes/{pid}/ocultar"
        for client in (self.mc, self.caio, self.client(self.person("Outra Pessoa")), self.visitor):
            self.assertIn(client.post(url, data={"csrf_token": "tok", "acao": "ocultar"}).status_code, (403,))
        self.assertIn("Ocultar", self.section(self.page(self.ana)))
        self.assertNotIn(f"/oracoes/{pid}/ocultar", self.section(self.page(self.mc)))
        self.assertEqual(self.beto.post(url, data={"csrf_token": "tok", "acao": "ocultar"}).status_code, 303)
        self.assertEqual(self.prayers()[0]["hidden"], 1)
        self.assertNotIn(text, self.page(self.visitor))
        self.assertNotIn(text, self.page(self.mc))
        team = self.section(self.page(self.ana))
        self.assertIn(text, team)
        self.assertIn("Oculta: só a equipe vê", team)
        self.assertIn("Reexibir", team)
        self.assertEqual(self.ana.post(url, data={"csrf_token": "tok", "acao": "reexibir"}).status_code, 303)
        self.assertIn(text, self.page(self.visitor))
        log = [r["action"] for r in self.query("SELECT action FROM staff_log WHERE group_id=? ORDER BY id", (self.gid,))]
        self.assertIn("oracao_oculta", log)
        self.assertIn("oracao_reexibida", log)
        # quem tem "moderar" na página também oculta
        mod = self.person("Mônica Moderadora")
        with self.app.app_context():
            db = get_db()
            with db:
                role = db.execute("INSERT INTO staff_roles(group_id,name,perms,created) VALUES(?,?,?,0)", (self.gid, "Moderação", "moderar")).lastrowid
                db.execute("INSERT INTO staff_members(group_id,user_id,role_id,status,created) VALUES(?,?,?,'ativo',0)", (self.gid, mod, role))
        self.assertEqual(self.client(mod).post(url, data={"csrf_token": "tok", "acao": "ocultar"}).status_code, 303)

    def test_report_uses_the_community_flow_and_hides_at_three(self):
        self.pray(self.mc, "Mande um pix para mim que eu oro por você.")
        pid = self.prayers()[0]["id"]
        page = self.section(self.page(self.client(self.person("Alguém Que Lê"))))
        self.assertIn(f'/comunidade/oracao_campanha/{pid}/denunciar', page)
        self.assertIn("Denunciar a oração de Marta Silva", page)
        for n in range(3):
            c = self.client(self.person(f"Denunciante {n}"))
            r = c.post(f"/comunidade/oracao_campanha/{pid}/denunciar", data={"csrf_token": "tok", "reason": "falso", "voltar": f"{self.path}#oracao-{pid}"})
            self.assertEqual(r.status_code, 303)
            self.assertTrue(r.headers["Location"].endswith(f"#oracao-{pid}"))
        self.assertEqual(self.prayers()[0]["hidden"], 1)               # 3 pessoas diferentes: some até a decisão
        rows = self.query("SELECT group_id FROM community_reports WHERE kind='oracao_campanha' AND target_id=?", (pid,))
        self.assertEqual({r["group_id"] for r in rows}, {self.gid})
        church = self.ana.get(f"/comunidade/g/{self.slug}").get_data(as_text=True)
        self.assertIn("Oração numa campanha", church)
        self.assertIn(f"{self.path}?oracao={pid}#oracao-{pid}", church)
        admin = self.owner.get("/ademir/comunidade").get_data(as_text=True)
        self.assertIn("Oração numa campanha", admin)
        # a equipe decide pela fila da página: manter reexibe e fecha as denúncias
        r = self.ana.post(f"/comunidade/g/{self.slug}/denuncias", data={"csrf_token": "tok", "kind": "oracao_campanha", "target": pid, "acao": "manter"})
        self.assertEqual(r.status_code, 303)
        self.assertEqual(self.prayers()[0]["hidden"], 0)
        self.assertEqual(self.query("SELECT 1 FROM community_reports WHERE kind='oracao_campanha' AND resolved=0"), [])


class NoticeTest(TalkBase):
    def test_grouped_notice_once_a_day_for_the_team(self):
        self.pray(self.mc, "Que a obra termine antes das chuvas.")
        for uid in (2, 3):
            self.assertEqual(len(self.notices("campanha_oracao", uid)), 1, uid)
        self.assertEqual(self.notices("campanha_oracao", self.marta), [])
        self.assertIn("<b>Marta Silva</b> orou pela campanha <b>Telhado novo do templo</b>.", self.bell(self.ana))
        self.pray(self.mc, "Mais uma da Marta.")
        others = [self.person(f"Pessoa {n}") for n in range(4)]
        for uid in others:
            self.pray(self.client(uid), "Orando pela obra.")
        self.pray(self.client(self.person("Só Orei")))                                 # "Orei hoje" não avisa
        self.pray(self.client(self.person("Discreta")), "Pela minha família.", vis="igreja")      # "só a igreja" também não
        for uid in (2, 3):
            self.assertEqual(len(self.notices("campanha_oracao", uid)), 1, uid)        # uma linha por campanha por dia
        bell = self.bell(self.ana)
        self.assertIn("<b>Marta Silva</b> e mais 4 pessoas oraram pela campanha <b>Telhado novo do templo</b>.", bell)
        page = self.ana.get("/comunidade/avisos").get_data(as_text=True)
        self.assertIn("Marta Silva", page)
        self.assertIn("e mais 4 pessoas oraram pela campanha", page)
        self.assertIn(f'href="{self.link("fund_page.page", cid=self.cid)}#oracoes"', page)
        # no dia seguinte, outra linha
        with patch("fund_talk._now", return_value=int(time.time()) + 86400), patch("fund_notices._now", return_value=int(time.time()) + 86400):
            self.pray(self.client(others[0]), "Mais um dia de oração.")
        for uid in (2, 3):
            self.assertEqual(len(self.notices("campanha_oracao", uid)), 2, uid)

    def test_text_with_two_people_and_without_a_name(self):
        import fund_notices as fn
        n = {"kind": "campanha_oracao", "campaign_title": "Telhado", "campaign_church": "Igreja Esperança", "name": "Ana", "digest_people": 2}
        self.assertEqual(fn.sentence(n), "Ana e mais 1 pessoa oraram pela campanha Telhado.")
        self.assertEqual(fn.sentence(dict(n, name=None)), "2 pessoas oraram pela campanha Telhado.")
        self.assertEqual(fn.sentence(dict(n, name=None, digest_people=1)), "Uma pessoa orou pela campanha Telhado.")
        self.assertEqual(fn.sentence(dict(n, kind="campanha_comentario")), "Ana comentou na campanha Telhado.")
        self.assertEqual(fn.sentence(dict(n, kind="campanha_comentario", name=None)), "Há um comentário novo na campanha Telhado.")
        self.assertNotIn("campanha_oracao", fn.PENDING)
        self.assertNotIn("campanha_comentario", fn.PENDING)


class CommentTest(TalkBase):
    def test_anchor_post_on_open_out_of_every_list(self):
        anchor = self.anchor()
        post = self.one("SELECT * FROM posts WHERE id=?", (anchor,))
        self.assertEqual((post["kind"], post["group_id"], post["as_page"], post["hidden"]), ("campanha", self.gid, 1, ft.ANCHOR_HIDDEN))
        self.comment(self.mc, "Vocês aceitam ajuda em mão de obra?")
        for path in (f"/comunidade/g/{self.slug}", "/comunidade"):
            self.assertNotIn("Vocês aceitam ajuda em mão de obra?", self.ana.get(path).get_data(as_text=True))
        self.assertEqual(self.ana.get(f"/comunidade/p/{anchor}").status_code, 404)
        # a campanha aberta antes desta etapa ganha o post âncora no primeiro comentário
        self.run_sql("DELETE FROM fund_talk WHERE campaign_id=?", (self.cid,))
        self.assertEqual(self.comment(self.mc, "Outro comentário").status_code, 303)
        self.assertNotEqual(self.anchor(), anchor)

    def test_comments_with_mentions_amen_reply_delete_and_report(self):
        r = self.comment(self.mc, "Meu marido é eletricista, @ana. Posso ajudar?")
        self.assertEqual(r.status_code, 303)
        row = self.one("SELECT * FROM post_comments WHERE post_id=?", (self.anchor(),))
        self.assertIn(f"?aba=comentarios&comentario={row['id']}#comentario-{row['id']}", r.headers["Location"])
        html = self.section(self.page(self.visitor, "?aba=comentarios"))
        self.assertIn("Comentários · 1", html)
        self.assertIn('<a class="sp-tok" href="/comunidade/u/ana">@ana</a>', html)
        # avisos: a equipe e quem foi mencionado
        self.assertEqual(len(self.notices("campanha_comentario", 3)), 1)
        self.assertEqual(len(self.notices("campanha_mencao", 2)), 1)
        bell = self.bell(self.ana)
        self.assertIn("<b>Marta Silva</b> mencionou você num comentário da campanha", bell)
        page = self.ana.get("/comunidade/avisos").get_data(as_text=True)
        self.assertIn(f'href="{self.link("fund_page.page", cid=self.cid, aba="comentarios")}#comentarios"', page)
        # Amém e Responder
        joao = self.client(self.person("João Pedro"))
        answer = joao.post(f"/campanhas/{self.cid}/comentarios/{row['id']}/amem", data={"csrf_token": "tok"}, headers={"X-Requested-With": "fetch"}).get_json()
        self.assertEqual((answer["on"], answer["count"]), (True, 1))
        self.assertIn("Amém · 1", self.page(self.visitor, "?aba=comentarios"))
        reply = self.section(self.page(joao, "?aba=comentarios&responder=p1"))
        self.assertIn("@p1 </textarea>", reply)
        # denúncia pela rota da comunidade, de volta à campanha
        self.assertIn(f"/comunidade/comment/{row['id']}/denunciar", reply)
        r = joao.post(f"/comunidade/comment/{row['id']}/denunciar", data={"csrf_token": "tok", "reason": "spam", "voltar": f"{self.path}?aba=comentarios#comentario-{row['id']}"})
        self.assertEqual(r.status_code, 303)
        self.assertIn(self.path, r.headers["Location"])
        self.assertEqual(self.one("SELECT group_id FROM community_reports WHERE kind='comment'")["group_id"], self.gid)
        church = self.ana.get(f"/comunidade/g/{self.slug}").get_data(as_text=True)
        self.assertIn(f"{self.path}?aba=comentarios&amp;comentario={row['id']}#comentario-{row['id']}", church)
        # apagar: quem escreveu ou a equipe; outra pessoa não
        url = f"/campanhas/{self.cid}/comentarios/{row['id']}/apagar"
        self.assertEqual(joao.post(url, data={"csrf_token": "tok"}).status_code, 403)
        self.assertEqual(self.beto.post(url, data={"csrf_token": "tok"}).status_code, 303)
        self.assertIsNone(self.one("SELECT 1 FROM post_comments WHERE id=?", (row["id"],)))

    def test_comments_turned_off_by_the_team(self):
        self.comment(self.mc, "Um comentário de antes.")
        self.assertEqual(self.set_mode(self.mc, "desligados").status_code, 403)
        self.assertEqual(self.set_mode(self.ana, "desligados").status_code, 303)
        html = self.section(self.page(self.mc, "?aba=comentarios"))
        self.assertIn("A igreja desligou os comentários desta campanha. As orações continuam abertas.", html)
        self.assertNotIn("Um comentário de antes.", html)
        self.assertNotIn('action="/campanhas/%d/comentar"' % self.cid, html)
        self.assertIn('name="body"', html)                                      # a oração continua aberta
        r = self.comment(self.mc, "Outro", **{"X-Requested-With": "fetch"})
        self.assertEqual(r.status_code, 409)
        self.assertEqual(self.pray(self.mc, "A oração continua.").status_code, 303)
        team = self.section(self.page(self.ana, "?aba=comentarios"))
        self.assertIn("Um comentário de antes.", team)
        self.assertIn("Só a equipe vê os comentários que já existiam.", team)
        # é moderação, não muda o termo assinado
        with self.app.test_request_context():
            db = get_db()
            camp = dict(db.execute("SELECT * FROM fund_campaigns WHERE id=?", (self.cid,)).fetchone())
            import fund_campaigns as fcamp
            camp = fcamp.campaign(db, self.cid)
            self.assertFalse(fst.changed(db, camp, fst.current_revision(db, camp)))
        self.assertEqual(self.set_mode(self.ana, "abertos").status_code, 303)
        self.assertIn("Um comentário de antes.", self.page(self.visitor, "?aba=comentarios"))

    def test_comments_waiting_for_approval(self):
        self.assertEqual(self.set_mode(self.ana, "aprovacao").status_code, 303)
        r = self.comment(self.mc, "Quando começa a obra? @beto")
        self.assertEqual(r.status_code, 303)
        row = self.one("SELECT * FROM post_comments WHERE post_id=?", (self.anchor(),))
        self.assertEqual(row["hidden"], ft.WAITING)
        self.assertNotIn("Quando começa a obra?", self.page(self.visitor, "?aba=comentarios"))
        mine = self.section(self.page(self.mc, "?aba=comentarios"))
        self.assertIn("Quando começa a obra?", mine)
        self.assertIn("Esperando a aprovação da igreja", mine)
        self.assertEqual(len(self.notices("campanha_comentario_aprovar", 2)), 1)
        self.assertEqual(self.notices("campanha_mencao"), [])                  # a menção espera a aprovação
        team = self.section(self.page(self.ana, "?aba=comentarios"))
        self.assertIn("1 espera aprovação", team)
        url = f"/campanhas/{self.cid}/comentarios/{row['id']}/aprovar"
        self.assertEqual(self.mc.post(url, data={"csrf_token": "tok", "acao": "aprovar"}).status_code, 403)
        self.assertEqual(self.ana.post(url, data={"csrf_token": "tok", "acao": "aprovar"}).status_code, 303)
        self.assertIn("Quando começa a obra?", self.page(self.visitor, "?aba=comentarios"))
        self.assertEqual(len(self.notices("campanha_mencao", 3)), 1)
        # recusar apaga
        self.comment(self.mc, "Outro comentário")
        other = self.query("SELECT id FROM post_comments WHERE hidden=? ", (ft.WAITING,))[0]["id"]
        self.assertEqual(self.ana.post(f"/campanhas/{self.cid}/comentarios/{other}/aprovar", data={"csrf_token": "tok", "acao": "recusar"}).status_code, 303)
        self.assertIsNone(self.one("SELECT 1 FROM post_comments WHERE id=?", (other,)))
        # a equipe comenta sem esperar
        self.comment(self.ana, "Começa em janeiro.")
        self.assertIn("Começa em janeiro.", self.page(self.visitor, "?aba=comentarios"))

    def test_review_from_the_wizard_is_the_starting_mode(self):
        self.run_sql("DELETE FROM fund_talk WHERE campaign_id=?", (self.cid,))
        self.run_sql("UPDATE fund_campaigns SET comments_review=1 WHERE id=?", (self.cid,))
        self.comment(self.mc, "Uma pergunta")
        self.assertEqual(self.one("SELECT hidden FROM post_comments ORDER BY id DESC")["hidden"], ft.WAITING)
        self.assertEqual(self.one("SELECT comments FROM fund_talk WHERE campaign_id=?", (self.cid,))["comments"], "aprovacao")

    def test_ten_comments_per_hour(self):
        for n in range(10):
            self.assertEqual(self.comment(self.mc, f"Comentário {n}").status_code, 303)
        r = self.comment(self.mc, "O décimo primeiro")
        self.assertEqual(r.status_code, 422)
        self.assertIn("10 vezes na última hora", r.get_data(as_text=True))
        self.assertIn("O décimo primeiro", r.get_data(as_text=True))

    def test_rules_for_comments(self):
        self.assertIn("/comunidade/idade", self.comment(self.caio, "Oi").headers["Location"])
        self.assertEqual(self.query("SELECT 1 FROM post_comments"), [])


class UnitTest(TalkBase):
    def test_link_detector(self):
        for text in ("http://a.b", "https://exemplo.com", "www.site.com", "site.com.br", "wa.me/55", "bit.ly/x", "exemplo.xyz/abc", "t.me/canal"):
            self.assertTrue(ft.has_link(text), text)
        for text in ("Salmo 23.1", "Às 7.30", "Sr. Jorge", "Atos 2.38-40", "Fé.Esperança.Amor", "e-mail da secretaria"):
            self.assertFalse(ft.has_link(text), text)


class LinkAndPagesTest(TalkBase):
    """O link de uma oração ou de um comentário traz o item mesmo se for antigo; os comentários mostram os mais novos e
    alcançam os de antes; os que esperam aprovação sempre aparecem para quem pode vê-los."""

    def add_prayers(self, n, start=0):
        with self.app.app_context():
            db = get_db()
            with db:
                for k in range(start, start + n):
                    db.execute("INSERT INTO fund_prayers(campaign_id,user_id,body,created) VALUES(?,?,?,?)", (self.cid, self.marta, f"Oração número {k}.", 1000 + k))

    def add_comments(self, n, hidden=0, user=None, label="Comentário"):
        anchor = self.anchor()
        with self.app.app_context():
            db = get_db()
            with db:
                for k in range(n):
                    db.execute("INSERT INTO post_comments(post_id,user_id,body,created,hidden) VALUES(?,?,?,?,?)",
                               (anchor, user or self.marta, f"{label} número {k}.", 1000 + k, hidden))
        return [r["id"] for r in self.query("SELECT id FROM post_comments WHERE post_id=? ORDER BY id", (anchor,))]

    def test_link_to_an_old_prayer_shows_it(self):
        self.pray(self.mc, "A oração antiga do link.", share=True)
        old = self.prayers()[0]["id"]
        self.add_prayers(15)
        plain = self.section(self.page(self.visitor))
        self.assertNotIn(f'id="oracao-{old}"', plain)                       # fora das 10 primeiras
        self.assertIn(f'data-url="{self.path}?oracao={old}#oracao-{old}"',
                      self.section(self.page(self.visitor, "?oracoes=todas")))   # o link compartilhado leva o ?oracao=
        linked = self.section(self.page(self.visitor, f"?oracao={old}"))
        self.assertIn(f'id="oracao-{old}"', linked)
        self.assertIn("A oração antiga do link.", linked)
        self.assertIn("Oração do link", linked)
        self.assertRegex(linked, r'id="ft-aba-or"[^>]*checked')
        self.assertEqual(linked.count(f'id="oracao-{old}"'), 1)
        self.assertIn("Ver mais 5 orações", linked)                         # 16 - 10 na lista - 1 no alto
        # uma das primeiras: só rola, sem repetir no alto
        recent = self.prayers()[-1]["id"]
        top = self.section(self.page(self.visitor, f"?oracao={recent}"))
        self.assertNotIn("Oração do link", top)
        self.assertEqual(top.count(f'id="oracao-{recent}"'), 1)
        # lixo no endereço não quebra a página
        for junk in ("abc", "-3", "99999999999999999999999"):
            self.assertNotIn("Oração do link", self.section(self.page(self.visitor, f"?oracao={junk}")))
        # o link da denúncia também leva o ?oracao= e a volta depois de "Orei" também
        with self.app.test_request_context():
            self.assertTrue(ft.report_link(get_db(), ft.REPORT_KIND, old).endswith(f"?oracao={old}#oracao-{old}"))
        r = self.client(self.person("João Pedro")).post(f"/campanhas/{self.cid}/oracoes/{old}/orei", data={"csrf_token": "tok"})
        self.assertTrue(r.headers["Location"].endswith(f"?oracao={old}#oracao-{old}"))

    def test_church_only_or_hidden_prayer_by_link_is_not_shown_to_the_public(self):
        secret = "Pela saúde do meu pai, só a igreja."
        self.pray(self.mc, secret, vis="igreja")
        pid = self.prayers()[0]["id"]
        self.add_prayers(15)
        for client in (self.visitor, self.client(self.person("Outra Pessoa")), self.caio):
            html = self.page(client, f"?oracao={pid}")
            self.assertNotIn(secret, html)
            self.assertNotIn(f'id="oracao-{pid}"', html)
        for client in (self.mc, self.ana, self.beto):
            self.assertIn(secret, self.section(self.page(client, f"?oracao={pid}")))
        # oculta pela equipe: some do link para o público, a equipe continua vendo
        self.pray(self.mc, "Uma oração que a equipe ocultou.")
        hidden = self.prayers()[-1]["id"]
        self.add_prayers(12, start=100)
        self.assertEqual(self.ana.post(f"/campanhas/{self.cid}/oracoes/{hidden}/ocultar", data={"csrf_token": "tok", "acao": "ocultar"}).status_code, 303)
        self.assertNotIn("Uma oração que a equipe ocultou.", self.page(self.visitor, f"?oracao={hidden}"))
        team = self.section(self.page(self.ana, f"?oracao={hidden}"))
        self.assertIn("Uma oração que a equipe ocultou.", team)
        self.assertIn("Oculta: só a equipe vê", team)

    def test_newest_comments_with_older_pages_with_and_without_script(self):
        ids = self.add_comments(101)
        html = self.section(self.page(self.visitor, "?aba=comentarios"))
        self.assertEqual(html.count('id="comentario-'), ft.COMMENT_PAGE)
        self.assertIn("Comentário número 100.", html)                      # o mais novo aparece
        self.assertNotIn("Comentário número 0.", html)
        self.assertLess(html.find("Comentário número 71."), html.find("Comentário número 100."))   # do mais antigo para o mais novo
        first = ids[-ft.COMMENT_PAGE]
        self.assertIn(f"?aba=comentarios&amp;comentarios_antes={first}#comentarios", html)
        self.assertIn("Ver comentários anteriores", html)
        # sem script: a página anterior pelo endereço, até chegar ao primeiro
        seen, before, pages = set(), first, 0
        while before:
            part = self.section(self.page(self.visitor, f"?comentarios_antes={before}"))
            self.assertRegex(part, r'id="ft-aba-cm"[^>]*checked')
            self.assertIn("Ver os comentários mais recentes", part)
            found = [int(n) for n in re.findall(r'id="comentario-(\d+)"', part)]
            self.assertTrue(found and max(found) < before)
            seen.update(found)
            m = re.search(r"comentarios_antes=(\d+)", part)
            before = int(m.group(1)) if m else None
            pages += 1
        self.assertEqual(seen, set(ids[:-ft.COMMENT_PAGE]))
        self.assertEqual(pages, 3)
        # com script: só os itens, antes de ?antes=
        answer = self.visitor.get(f"/campanhas/{self.cid}/comentarios?antes={first}").get_json()
        self.assertEqual(answer["html"].count('id="comentario-'), ft.COMMENT_PAGE)
        self.assertTrue(answer["more"])
        self.assertEqual(answer["first"], ids[-2 * ft.COMMENT_PAGE])
        last = self.visitor.get(f"/campanhas/{self.cid}/comentarios?antes={ids[11]}").get_json()
        self.assertEqual(last["html"].count('id="comentario-'), 11)
        self.assertFalse(last["more"])
        self.assertIn("Comentário número 0.", last["html"])
        # um comentário novo, depois de 101, aparece na página e na volta do formulário
        r = self.comment(self.client(self.person("João Pedro")), "O comentário mais novo de todos.")
        self.assertEqual(r.status_code, 303)
        self.assertIn("O comentário mais novo de todos.", self.section(self.page(self.visitor, "?aba=comentarios")))

    def test_comments_turned_off_hide_the_older_pages_from_the_public(self):
        ids = self.add_comments(40)
        self.assertEqual(self.set_mode(self.ana, "desligados").status_code, 303)
        self.assertEqual(self.visitor.get(f"/campanhas/{self.cid}/comentarios?antes={ids[-1]}").status_code, 404)
        self.assertTrue(self.ana.get(f"/campanhas/{self.cid}/comentarios?antes={ids[-1]}").get_json()["ok"])

    def test_waiting_comments_always_show_for_the_team_and_the_author(self):
        self.add_comments(3, hidden=ft.WAITING, label="Antigo esperando")
        self.add_comments(101)
        self.assertEqual(self.set_mode(self.ana, "aprovacao").status_code, 303)
        self.assertEqual(self.comment(self.mc, "Pendente depois de 104.").status_code, 303)
        waiting = self.query("SELECT id FROM post_comments WHERE hidden=? ORDER BY id", (ft.WAITING,))
        self.assertEqual(len(waiting), 4)
        team = self.section(self.page(self.ana, "?aba=comentarios"))
        self.assertIn("4 esperam aprovação", team)
        self.assertIn("Esperam a aprovação da igreja", team)
        for w in waiting:
            self.assertIn(f'id="comentario-{w["id"]}"', team)
            self.assertIn(f"/comentarios/{w['id']}/aprovar", team)
        self.assertIn("Comentário número 100.", team)
        mine = self.section(self.page(self.mc, "?aba=comentarios"))
        self.assertIn("Pendente depois de 104.", mine)                     # quem escreveu vê os seus
        self.assertIn("Antigo esperando número 0.", mine)                  # (Marta escreveu os antigos também)
        other = self.section(self.page(self.client(self.person("Outra Pessoa")), "?aba=comentarios"))
        self.assertNotIn("Antigo esperando", other)
        self.assertNotIn("Pendente depois de 104.", other)
        self.assertNotIn("Pendente depois de 104.", self.page(self.visitor, "?aba=comentarios"))
        # aprovado, um antigo volta pelo link com ?comentario=
        old = waiting[0]["id"]
        r = self.ana.post(f"/campanhas/{self.cid}/comentarios/{old}/aprovar", data={"csrf_token": "tok", "acao": "aprovar"})
        self.assertTrue(r.headers["Location"].endswith(f"comentario={old}#comentario-{old}"))
        linked = self.section(self.page(self.visitor, f"?comentario={old}"))
        self.assertIn("Comentário do link", linked)
        self.assertIn("Antigo esperando número 0.", linked)
        self.assertRegex(linked, r'id="ft-aba-cm"[^>]*checked')

    def test_link_to_an_old_comment_and_who_sees_it(self):
        ids = self.add_comments(60)
        old = ids[0]
        with self.app.test_request_context():
            link = ft.report_link(get_db(), "comment", old)
        self.assertTrue(link.endswith(f"?aba=comentarios&comentario={old}#comentario-{old}"))
        html = self.section(self.page(self.visitor, link.split(self.path, 1)[1].split("#")[0]))
        self.assertIn("Comentário do link", html)
        self.assertIn(f'id="comentario-{old}"', html)
        self.assertEqual(html.count(f'id="comentario-{old}"'), 1)
        # o botão de denúncia volta com o ?comentario=
        self.assertIn(f'value="{self.path}?aba=comentarios&amp;comentario={old}#comentario-{old}"', self.section(self.page(self.client(self.person("Leitora")), f"?comentario={old}")))
        # escondido pelas denúncias: só a equipe vê pelo link
        self.run_sql("UPDATE post_comments SET hidden=1 WHERE id=?", (old,))
        self.assertNotIn(f'id="comentario-{old}"', self.page(self.visitor, f"?comentario={old}"))
        self.assertNotIn(f'id="comentario-{old}"', self.page(self.mc, f"?comentario={old}"))
        team = self.section(self.page(self.ana, f"?comentario={old}"))
        self.assertIn(f'id="comentario-{old}"', team)
        self.assertIn("Escondido pelas denúncias: só a equipe vê", team)
        self.assertNotIn(f"/comentarios/{old}/amem", team)
        # quem espera aprovação, pelo link, não aparece para outra pessoa
        self.run_sql("UPDATE post_comments SET hidden=? WHERE id=?", (ft.WAITING, ids[1]))
        self.assertNotIn(f'id="comentario-{ids[1]}"', self.page(self.client(self.person("Outra Pessoa")), f"?comentario={ids[1]}"))

    def test_still_no_inline_handlers(self):
        self.add_comments(40)
        self.add_prayers(15)
        old = self.query("SELECT id FROM post_comments ORDER BY id LIMIT 1")[0]["id"]
        pid = self.prayers()[0]["id"]
        for query in ("?aba=comentarios", f"?comentarios_antes={old + 5}", f"?comentario={old}", f"?oracao={pid}"):
            for client in (self.visitor, self.ana, self.mc):
                self.assertIsNone(re.search(r"<[a-zA-Z][^<>]*\son[a-z]+\s*=", self.page(client, query)), query)
        frag = self.visitor.get(f"/campanhas/{self.cid}/comentarios?antes={old + 20}").get_json()["html"]
        self.assertIsNone(re.search(r"<[a-zA-Z][^<>]*\son[a-z]+\s*=", frag))
