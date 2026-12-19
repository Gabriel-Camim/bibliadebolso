"""Caderno: páginas com marcações, passagens, respostas das trilhas e texto; ordem dos blocos; link de leitura; feed e chat."""
import json
import unittest

import test_friends
from core import get_db


class NotebookTest(unittest.TestCase):
    setUp, client, post, befriend, page = (test_friends.FriendsTest.setUp, test_friends.FriendsTest.client,
                                          test_friends.FriendsTest.post, test_friends.FriendsTest.befriend, test_friends.FriendsTest.page)

    def db(self, sql, args=()):
        with self.app.app_context():
            return get_db().execute(sql, args).fetchall()

    def mark(self, who="ana", **extra):
        data = {"book": "JHN", "chapter": 3, "start_verse": 16, "end_verse": 16, "color": "gold", "title": "Amor", "body": "Deus amou primeiro."}
        data.update(extra)
        r = self.c[who].post("/biblia/marcacoes", data=json.dumps(data), content_type="application/json",
                             headers={"X-CSRF-Token": "tok", "Accept": "application/json"})
        self.assertIn(r.status_code, (200, 201), r.get_data(as_text=True))
        return r.get_json()["note"]["id"]

    def new_page(self, who="ana", title="Estudo de João"):
        r = self.post(who, "/caderno/nova", title=title)
        self.assertEqual(r.status_code, 303)
        return int(r.headers["Location"].rstrip("/").split("/")[-1])

    def save(self, pid, content, title="Estudo de João", revision=None, who="ana"):
        if revision is None:
            revision = self.db("SELECT revision FROM notebook_pages WHERE id=?", (pid,))[0]["revision"]
        return self.c[who].post(f"/caderno/p/{pid}/texto", data=json.dumps({"content": content, "title": title, "revision": revision}),
                                content_type="application/json", headers={"X-CSRF-Token": "tok", "Accept": "application/json"})

    def test_text_editor_saves_clean_html_with_embeds(self):
        pid = self.new_page()
        nid = self.mark()
        embed = self.c["ana"].get(f"/caderno/p/{pid}/embutir?tipo=passagem&valor=João 3:16-17").get_json()
        self.assertTrue(embed["ok"])
        self.assertIn("Porque Deus amou o mundo", embed["html"])
        self.assertIn('data-ref="JHN.3.16.17"', embed["html"])
        self.assertFalse(self.c["ana"].get(f"/caderno/p/{pid}/embutir?tipo=passagem&valor=Livro 99:1").get_json()["ok"])
        self.assertEqual(self.c["beto"].get(f"/caderno/p/{pid}/embutir?tipo=marcacao&valor={nid}").status_code, 404)
        dirty = ('<h1 style="color:red" onclick="x()">Romanos</h1><p>Texto <b>forte</b> e <i>leve</i><script>alert(1)</script></p>'
                 f'<figure data-embed="marcacao" data-ref="{nid}" contenteditable="false"><figcaption>lixo</figcaption></figure>'
                 '<p><a href="javascript:alert(1)">ruim</a> <a href="https://exemplo.org">bom</a> <mark data-tone="rose">grifo</mark></p>'
                 '<figure data-embed="passagem" data-ref="JHN.3.16.17"><blockquote>texto antigo</blockquote></figure><img src=x onerror=alert(1)>')
        r = self.save(pid, dirty, title="Romanos e João")
        self.assertEqual(r.status_code, 200, r.get_data(as_text=True))
        stored = self.db("SELECT content, title FROM notebook_pages WHERE id=?", (pid,))[0]
        self.assertEqual(stored["title"], "Romanos e João")
        for bad in ("script", "onclick", "style=", "javascript:", "onerror", "<img", "lixo", "texto antigo"):
            self.assertNotIn(bad, stored["content"])
        for good in ("<h2>Romanos</h2>", "<strong>forte</strong>", "<em>leve</em>", 'href="https://exemplo.org"', '<mark data-tone="rose">grifo</mark>',
                     f'<figure data-embed="marcacao" data-ref="{nid}"></figure>'):
            self.assertIn(good, stored["content"])
        html = self.page("ana", f"/caderno/p/{pid}")
        self.assertIn("Deus amou primeiro.", html)              # a marcação aparece montada
        self.assertIn("Porque Deus amou o mundo", html)
        # a outra aba com revisão velha não sobrescreve
        self.assertEqual(self.save(pid, "<p>velho</p>", revision=0).status_code, 409)
        # editar a marcação no leitor muda a página; apagar deixa a cópia
        self.c["ana"].post(f"/biblia/marcacoes/{nid}/excluir", data=json.dumps({"revision": 1}), content_type="application/json",
                           headers={"X-CSRF-Token": "tok", "Accept": "application/json"})
        page = self.page("ana", f"/caderno/p/{pid}")
        self.assertIn("Cópia guardada", page)
        self.assertIn("Deus amou primeiro.", page)
        # páginas são de cada um
        self.assertEqual(self.c["beto"].get(f"/caderno/p/{pid}").status_code, 404)
        self.assertEqual(self.save(pid, "<p>x</p>", who="beto", revision=0).status_code, 404)
        self.assertEqual(self.post("beto", f"/caderno/p/{pid}/blocos", kind="texto", body="x").status_code, 404)

    def test_put_on_page_appends_and_old_block_pages_are_converted(self):
        pid = self.new_page()
        nid = self.mark()
        self.post("ana", f"/caderno/p/{pid}/blocos", kind="marcacao", note_id=nid)
        self.post("ana", f"/caderno/p/{pid}/blocos", kind="passagem", ref="Salmos 23:1")
        content = self.db("SELECT content FROM notebook_pages WHERE id=?", (pid,))[0]["content"]
        self.assertLess(content.index('data-embed="marcacao"'), content.index('data-embed="passagem"'))
        other = self.new_page("beto", "Do Beto")
        self.post("beto", f"/caderno/p/{other}/blocos", kind="marcacao", note_id=nid)       # marcação de outra pessoa não entra
        self.assertEqual(self.db("SELECT content FROM notebook_pages WHERE id=?", (other,))[0]["content"], "")
        # página da primeira versão (em blocos) vira texto
        with self.app.app_context():
            db = get_db()
            with db:
                old = db.execute("INSERT INTO notebook_pages(user_id,title,created,updated) VALUES(2,'Antiga',0,0)").lastrowid
                db.execute("INSERT INTO notebook_blocks(page_id,pos,kind,body,created,updated) VALUES(?,1,'texto','Primeiro parágrafo',0,0)", (old,))
                db.execute("INSERT INTO notebook_blocks(page_id,pos,kind,book,chapter,start_verse,end_verse,created,updated) VALUES(?,2,'passagem','JHN',3,16,16,0,0)", (old,))
        page = self.page("ana", f"/caderno/p/{old}")
        self.assertIn("Primeiro parágrafo", page)
        self.assertIn("Porque Deus amou o mundo", page)
        self.assertIn('data-ref="JHN.3.16.16"', self.db("SELECT content FROM notebook_pages WHERE id=?", (old,))[0]["content"])

    def test_trails_become_pages_and_answers_can_move(self):
        import reading_plans
        plan = next(iter(reading_plans.PLANS.values()))
        self.post("ana", f"/trilhas/{plan.slug}/dia/1/caderno", body="Minha resposta do primeiro dia")
        index = self.page("ana", "/caderno")
        self.assertIn(plan.title, index)
        trail = self.page("ana", f"/caderno/trilha/{plan.slug}")
        self.assertIn("Minha resposta do primeiro dia", trail)
        r = self.post("ana", "/caderno/nova", title="Respostas favoritas", kind="trilha", plan=plan.slug, key=plan.readings[0].key)
        pid = int(r.headers["Location"].split("/")[-1])
        self.assertIn("Minha resposta do primeiro dia", self.page("ana", f"/caderno/p/{pid}"))
        self.assertIn("dia 1", self.page("ana", f"/caderno/p/{pid}"))

    def test_share_link_feed_and_chat(self):
        pid = self.new_page()
        self.save(pid, "<p>Notas do culto de domingo</p>")
        self.assertEqual(self.db("SELECT share_token FROM notebook_pages")[0]["share_token"], None)
        self.post("ana", f"/caderno/p/{pid}", acao="link")
        token = self.db("SELECT share_token FROM notebook_pages")[0]["share_token"]
        shared = self.guest.get(f"/caderno/ver/{token}")
        self.assertEqual(shared.status_code, 200)
        self.assertIn("Notas do culto de domingo", shared.get_data(as_text=True))
        self.assertNotIn("contenteditable", shared.get_data(as_text=True))
        self.post("ana", f"/caderno/p/{pid}", acao="novo_link")
        self.assertEqual(self.guest.get(f"/caderno/ver/{token}").status_code, 404)
        self.post("ana", f"/caderno/p/{pid}", acao="sem_link")
        # publicar no feed liga o link e mostra o cartão
        self.befriend("ana", "beto")
        r = self.post("ana", f"/comunidade/caderno/{pid}/publicar", body="Olhem minhas notas", audience="amigos")
        self.assertEqual(r.status_code, 303)
        feed = self.page("beto", "/comunidade")
        self.assertIn("Página do caderno", feed)
        self.assertIn("Estudo de João", feed)
        self.assertIsNotNone(self.db("SELECT share_token FROM notebook_pages")[0]["share_token"])
        self.assertEqual(self.post("beto", f"/comunidade/caderno/{pid}/publicar").status_code, 404)
        # pelo chat
        self.assertIn("Enviando a página do caderno", self.page("ana", f"/comunidade/mensagens/beto?caderno={pid}"))
        self.post("ana", "/comunidade/mensagens/beto", caderno=pid, body="Para você")
        conv = self.page("beto", "/comunidade/mensagens/ana")
        self.assertIn("Página do caderno de", conv)
        self.assertIn("Estudo de João", conv)
        self.post("beto", "/comunidade/mensagens/ana", caderno=pid)               # não é dele: não envia
        self.assertEqual(self.db("SELECT count(*) n FROM dm_messages WHERE kind='caderno'")[0]["n"], 1)


if __name__ == "__main__":
    unittest.main()
