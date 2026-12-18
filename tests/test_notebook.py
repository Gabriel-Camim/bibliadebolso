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

    def test_page_with_blocks_in_any_order(self):
        pid = self.new_page()
        nid = self.mark()
        self.post("ana", f"/caderno/p/{pid}/blocos", kind="texto", body="Começo do estudo")
        self.post("ana", f"/caderno/p/{pid}/blocos", kind="marcacao", note_id=nid)
        self.post("ana", f"/caderno/p/{pid}/blocos", kind="passagem", ref="João 3:16-17")
        first = self.db("SELECT id FROM notebook_blocks WHERE kind='texto'")[0]["id"]
        self.post("ana", f"/caderno/p/{pid}/blocos", kind="texto", body="Entre o começo e a marcação", depois=first)
        self.post("ana", f"/caderno/p/{pid}/blocos", kind="texto", body="No topo", depois=0)
        html = self.page("ana", f"/caderno/p/{pid}")
        order = [html.index(t) for t in ("No topo", "Começo do estudo", "Entre o começo e a marcação", "Deus amou primeiro.", "João 3:16–17")]
        self.assertEqual(order, sorted(order))
        self.assertIn("Porque Deus amou o mundo", html)
        bad = self.post("ana", f"/caderno/p/{pid}/blocos", kind="passagem", ref="Livro 99:1")
        self.assertEqual(bad.status_code, 303)
        self.assertEqual(self.db("SELECT count(*) n FROM notebook_blocks")[0]["n"], 5)
        # subir e tirar
        last = self.db("SELECT id FROM notebook_blocks WHERE kind='passagem'")[0]["id"]
        self.post("ana", f"/caderno/p/{pid}/bloco/{last}", acao="subir")
        html = self.page("ana", f"/caderno/p/{pid}")
        self.assertLess(html.index("João 3:16–17"), html.index("Deus amou primeiro."))
        self.post("ana", f"/caderno/p/{pid}/bloco/{last}", acao="tirar")
        self.assertNotIn("João 3:16–17", self.page("ana", f"/caderno/p/{pid}"))
        # a marcação editada no leitor muda na página; apagada, fica a cópia
        self.c["ana"].post(f"/biblia/marcacoes/{nid}/excluir", data=json.dumps({"revision": 1}), content_type="application/json",
                           headers={"X-CSRF-Token": "tok", "Accept": "application/json"})
        self.assertIn("cópia guardada", self.page("ana", f"/caderno/p/{pid}"))
        # páginas são de cada um
        self.assertEqual(self.c["beto"].get(f"/caderno/p/{pid}").status_code, 404)
        self.assertEqual(self.post("beto", f"/caderno/p/{pid}/blocos", kind="texto", body="x").status_code, 404)
        self.assertEqual(self.post("beto", f"/caderno/p/{pid}/blocos", kind="marcacao", note_id=nid).status_code, 404)
        other = self.new_page("beto", "Do Beto")
        self.post("beto", f"/caderno/p/{other}/blocos", kind="marcacao", note_id=self.mark("ana", start_verse=17, end_verse=17))
        self.assertEqual(self.db("SELECT count(*) n FROM notebook_blocks WHERE page_id=?", (other,))[0]["n"], 0)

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
        self.post("ana", f"/caderno/p/{pid}/blocos", kind="texto", body="Notas do culto de domingo")
        self.assertEqual(self.db("SELECT share_token FROM notebook_pages")[0]["share_token"], None)
        self.post("ana", f"/caderno/p/{pid}", acao="link")
        token = self.db("SELECT share_token FROM notebook_pages")[0]["share_token"]
        shared = self.guest.get(f"/caderno/ver/{token}")
        self.assertEqual(shared.status_code, 200)
        self.assertIn("Notas do culto de domingo", shared.get_data(as_text=True))
        self.assertNotIn("Pôr na página", shared.get_data(as_text=True))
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
