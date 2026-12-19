"""Compartilhar: a folha leva qualquer parte do site para o meu feed e para o chat; citar no chat procura no acervo;
o estudo com IA ganha um link de leitura só quando o dono pede."""
import json
import unittest

import test_friends
from core import get_db


class ShareTest(unittest.TestCase):
    setUp, client, post, befriend, page = (test_friends.FriendsTest.setUp, test_friends.FriendsTest.client,
                                           test_friends.FriendsTest.post, test_friends.FriendsTest.befriend, test_friends.FriendsTest.page)

    def db(self, sql, args=()):
        with self.app.app_context():
            db = get_db()
            with db:
                return db.execute(sql, args).fetchall()

    def send(self, who, to, **data):
        return self.c[who].post(f"/comunidade/mensagens/{to}", data={"csrf_token": "tok", **data})

    def fetch(self, who, path, **data):
        return self.c[who].post(path, data={"csrf_token": "tok", **data}, headers={"X-Requested-With": "fetch"})

    def test_share_any_page_to_my_feed(self):
        r = self.fetch("ana", "/comunidade/compartilhar", url="/quiz", titulo="Acertei 4 de 5 no Quiz do dia", texto="🟩🟩🟩🟩🟥",
                       tipo="Quiz do dia", body="Bora tentar?", audience="publico")
        self.assertTrue(r.get_json()["ok"])
        row = self.db("SELECT body, share_url, share_title, share_kind, audience FROM posts")[0]
        self.assertEqual((row["share_url"], row["share_kind"], row["audience"]), ("/quiz", "Quiz do dia", "publico"))
        feed = self.page("beto", "/comunidade")
        self.assertIn("Acertei 4 de 5 no Quiz do dia", feed)
        self.assertIn('href="/quiz"', feed)
        # link de fora do site não vira cartão
        for bad in ("https://golpe.example/x", "//golpe.example", "javascript:alert(1)", "/ok\nSet-Cookie: x"):
            r = self.fetch("ana", "/comunidade/compartilhar", url=bad, titulo="x")
            self.assertEqual(r.status_code, 400, bad)
        # versículo vai como versículo de verdade
        self.fetch("ana", "/comunidade/compartilhar", versiculo=1, body="Do Hoje")
        self.assertIn("Gênesis 1:1", self.page("ana", "/comunidade"))

    def test_send_link_card_and_cite_by_message(self):
        self.befriend("ana", "beto")
        picker = self.page("ana", "/comunidade/mensagens?url=/trilhas&titulo=Trilhas&tipo=Do+site")
        self.assertIn("url=/trilhas&amp;titulo=Trilhas", picker)
        self.assertIn("Enviando", self.page("ana", "/comunidade/mensagens/beto?url=/trilhas&titulo=Trilhas&tipo=Do+site"))
        self.send("ana", "beto", url="/memorizar/jogo", titulo="Relâmpago: 12 acertos", tipo="Jogo", img="/m/abcdefghij/mini")
        card = json.loads(self.db("SELECT card FROM dm_messages")[0]["card"])
        self.assertEqual((card["url"], card["img"]), ("/memorizar/jogo", "/m/abcdefghij/mini"))
        page = self.page("beto", "/comunidade/mensagens/ana")
        self.assertIn("Relâmpago: 12 acertos", page)
        self.assertIn('href="/memorizar/jogo"', page)
        self.send("ana", "beto", url="https://fora.example", titulo="x")
        self.assertEqual(len(self.db("SELECT id FROM dm_messages")), 1)
        self.send("ana", "beto", url="/hoje", titulo="Hoje", img="https://fora.example/a.png")
        self.assertEqual(json.loads(self.db("SELECT card FROM dm_messages ORDER BY id DESC")[0]["card"])["img"], "")
        # citar: versículo pela referência, trilhas, páginas do site, publicações que a pessoa vê
        found = self.c["ana"].get("/comunidade/mensagens/citar.json?q=Gênesis 1:1").get_json()["items"]
        self.assertEqual(found[0]["kind"], "versiculos")
        self.assertEqual(found[0]["verse"], 1)
        self.post("beto", "/comunidade/publicar", body="Testemunho da cura", audience="amigos")
        self.post("clara", "/comunidade/publicar", body="Testemunho escondido", audience="eu")
        posts = self.c["ana"].get("/comunidade/mensagens/citar.json?q=Testemunho&tipo=publicacoes").get_json()["items"]
        self.assertEqual([p["title"] for p in posts], ["Testemunho da cura"])
        pages = self.c["ana"].get("/comunidade/mensagens/citar.json?q=quiz&tipo=paginas").get_json()["items"]
        self.assertEqual(pages[0]["url"], "/quiz")
        self.assertTrue(self.c["ana"].get("/comunidade/mensagens/citar.json?tipo=trilhas").get_json()["items"])

    def test_share_study_session_only_when_owner_asks(self):
        uid = 2                                                                                     # ana
        cid = self.db("INSERT INTO study_chats(user_id, verse_id, reference, first_token) VALUES(?,?,?,?) RETURNING id", (uid, 1, "Gênesis 1:1", "t1"))[0]["id"]
        self.db("INSERT INTO study_turns(chat_id, token, question, answer, sources) VALUES(?,?,?,?,?)", (cid, "a", "O que é o princípio?", "**Resposta** do guia.", "[]"))
        self.assertEqual(self.fetch("beto", f"/estudo/{cid}/compartilhar").status_code, 404)        # só o dono liga o link
        data = self.fetch("ana", f"/estudo/{cid}/compartilhar").get_json()
        self.assertTrue(data["url"].startswith("/estudo/ver/"))
        shared = self.c["beto"].get(data["url"])
        self.assertEqual(shared.status_code, 200)
        self.assertIn("noindex", shared.headers.get("X-Robots-Tag", ""))
        html = shared.get_data(as_text=True)
        self.assertIn("O que é o princípio?", html)
        self.assertIn("<strong>Resposta</strong>", html)
        self.assertEqual(self.fetch("ana", f"/estudo/{cid}/compartilhar").get_json()["url"], data["url"])   # mesmo link
        self.post("ana", f"/estudo/{cid}/compartilhar", acao="desligar")
        self.assertEqual(self.c["beto"].get(data["url"]).status_code, 404)

    def test_cite_in_study_question(self):
        found = self.c["ana"].get("/estudo/citar.json?q=Gênesis 1:1").get_json()
        self.assertEqual(found["items"][0]["verse"], 1)
        kinds = {k for k, _ in found["types"]}
        self.assertIn("trilhas", kinds)
        self.assertIn("publicacoes", kinds)                                   # ana tem 12+: vê a comunidade também
        self.db("UPDATE social_prefs SET birthdate=NULL WHERE user_id=2")
        kinds = {k for k, _ in self.c["ana"].get("/estudo/citar.json").get_json()["types"]}
        self.assertNotIn("publicacoes", kinds)                                # sem idade informada: só o que é dela e do site
        self.assertEqual(self.guest.get("/estudo/citar.json?q=x").status_code, 302)


if __name__ == "__main__":
    unittest.main()
