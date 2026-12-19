"""Mensagens diretas: só entre amigos 12+, leitura privada, não lidas no menu, enviar publicação e versículo, bloqueio e denúncia."""
import unittest
from datetime import date

import test_friends
from core import get_db


class ChatTest(unittest.TestCase):
    setUp, client, post, befriend, page, set_birth = (test_friends.FriendsTest.setUp, test_friends.FriendsTest.client,
                                                     test_friends.FriendsTest.post, test_friends.FriendsTest.befriend,
                                                     test_friends.FriendsTest.page, test_friends.FriendsTest.set_birth)

    def db(self, sql, args=()):
        with self.app.app_context():
            return get_db().execute(sql, args).fetchall()

    def send(self, who, to, **data):
        return self.post(who, f"/comunidade/mensagens/{to}", **data)

    def test_friends_talk_and_others_cannot_read(self):
        self.assertEqual(self.c["ana"].get("/comunidade/mensagens/beto").status_code, 404)    # sem amizade, não há conversa
        self.assertEqual(self.send("ana", "beto", body="oi").status_code, 303)
        self.assertEqual(self.db("SELECT count(*) n FROM dm_messages")[0]["n"], 0)
        self.befriend("ana", "beto")
        self.send("ana", "beto", body="Bom dia, Beto! Vai no culto hoje?")
        inbox = self.page("beto", "/comunidade/mensagens")
        self.assertIn("Vai no culto hoje?", inbox)
        self.assertIn('conversa com mensagem nova', inbox)                                     # aviso no menu
        self.assertIn("Vai no culto hoje?", self.page("beto", "/comunidade/mensagens/ana"))
        self.assertNotIn('conversa com mensagem nova', self.page("beto", "/comunidade/mensagens"))   # leu, sumiu o aviso
        self.assertNotIn("Vai no culto hoje?", self.page("clara", "/comunidade/mensagens"))
        self.assertEqual(self.c["clara"].get("/comunidade/mensagens/ana").status_code, 404)
        # resposta por fetch volta só o que é novo; a enquete traz o que chegou depois
        last = self.db("SELECT max(id) m FROM dm_messages")[0]["m"]
        r = self.c["beto"].post("/comunidade/mensagens/ana", data={"csrf_token": "tok", "body": "Vou sim!", "depois": last},
                                headers={"X-Requested-With": "fetch"})
        self.assertTrue(r.get_json()["ok"])
        self.assertIn("Vou sim!", r.get_json()["html"])
        self.assertNotIn("Vai no culto", r.get_json()["html"])
        poll = self.c["ana"].get(f"/comunidade/mensagens/beto/novas?depois={last}").get_json()
        self.assertIn("Vou sim!", poll["html"])

    def test_delete_mute_clear_and_report(self):
        self.befriend("ana", "beto")
        self.send("ana", "beto", body="mensagem errada")
        self.send("beto", "ana", body="conteúdo ruim")
        mine, theirs = [r["id"] for r in self.db("SELECT id FROM dm_messages ORDER BY id")]
        self.post("beto", "/comunidade/mensagens/ana/acao", acao="apagar", mensagem=mine)      # não apaga a dos outros
        self.assertIn("mensagem errada", self.page("ana", "/comunidade/mensagens/beto"))
        self.post("ana", "/comunidade/mensagens/beto/acao", acao="apagar", mensagem=mine)
        self.assertNotIn("mensagem errada", self.page("beto", "/comunidade/mensagens/ana"))
        self.post("ana", "/comunidade/mensagens/beto/acao", acao="denunciar", mensagem=theirs, reason="ofensivo")
        report = self.db("SELECT kind, target_id, note FROM community_reports")[0]
        self.assertEqual((report["kind"], report["target_id"]), ("mensagem", theirs))
        self.assertIn("conteúdo ruim", report["note"])
        self.assertIn("Mensagem privada", self.page("dono", "/ademir/comunidade"))
        self.post("dono", "/ademir/comunidade", action="hide_mensagem", target=theirs)
        self.assertNotIn("conteúdo ruim", self.page("ana", "/comunidade/mensagens/beto"))
        self.send("beto", "ana", body="terceira mensagem")
        self.post("ana", "/comunidade/mensagens/beto/acao", acao="silenciar")
        self.assertNotIn('conversa com mensagem nova', self.page("ana", "/comunidade/amigos"))
        self.post("ana", "/comunidade/mensagens/beto/acao", acao="limpar")
        self.assertNotIn("terceira mensagem", self.page("ana", "/comunidade/mensagens/beto"))
        self.assertIn("terceira mensagem", self.page("beto", "/comunidade/mensagens/ana"))                 # o outro lado continua vendo

    def test_send_post_and_verse_to_a_friend(self):
        self.befriend("ana", "beto")
        self.post("ana", "/comunidade/publicar", body="Pedido pela minha avó", kind="oracao", audience="amigos")
        pid = self.db("SELECT id FROM posts")[0]["id"]
        picker = self.page("beto", f"/comunidade/mensagens?post={pid}")
        self.assertIn(f"/comunidade/mensagens/ana?post={pid}", picker)
        self.assertIn("Enviando a publicação", self.page("beto", f"/comunidade/mensagens/ana?post={pid}"))
        self.send("beto", "ana", post=pid)
        self.assertIn("Pedido de oração de", self.page("ana", "/comunidade/mensagens/beto"))
        self.send("beto", "ana", versiculo=1, body="Lembrei de você")
        page = self.page("ana", "/comunidade/mensagens/beto")
        self.assertIn("Gênesis 1:1", page)
        self.assertIn("Lembrei de você", page)
        # publicação que a outra pessoa não vê não pode ser enviada
        self.post("davi", "/comunidade/publicar", body="só para amigos do davi", audience="amigos")
        hidden = self.db("SELECT id FROM posts WHERE body='só para amigos do davi'")[0]["id"]
        self.send("beto", "ana", post=hidden)
        self.assertEqual(self.db("SELECT count(*) n FROM dm_messages WHERE ref=?", (hidden,))[0]["n"], 0)

    def test_block_or_unfriend_closes_conversation_and_minors_are_out(self):
        self.befriend("ana", "beto")
        self.send("ana", "beto", body="antes")
        self.post("ana", "/comunidade/u/beto/amizade", acao="desfazer")
        page = self.page("beto", "/comunidade/mensagens/ana")
        self.assertIn("antes", page)
        self.assertIn("só para leitura", page)
        self.assertEqual(self.send("beto", "ana", body="depois").status_code, 303)
        self.assertEqual(self.db("SELECT count(*) n FROM dm_messages")[0]["n"], 1)
        self.befriend("ana", "beto")
        self.post("ana", "/comunidade/u/beto/bloquear")
        self.assertEqual(self.c["beto"].get("/comunidade/mensagens/ana").status_code, 404)
        # menor de 12 não entra nas mensagens
        self.befriend("clara", "davi")
        young = date.today().replace(year=date.today().year - 11, day=1).isoformat()
        self.set_birth(5, young)
        self.assertEqual(self.c["davi"].get("/comunidade/mensagens").status_code, 403)
        self.assertEqual(self.send("davi", "clara", body="oi").status_code, 403)
        self.assertEqual(self.db("SELECT count(*) n FROM dm_messages WHERE sender_id=5")[0]["n"], 0)


if __name__ == "__main__":
    unittest.main()
