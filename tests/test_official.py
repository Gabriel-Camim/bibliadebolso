"""Conta oficial @bibliadebolso: criação pelo painel, selo, dica diária, publicação do dono e o que a conta não faz."""
import unittest
from datetime import datetime

import official
import telemetry
import test_friends
from core import get_db


def at(day, hour):
    """Instante em Brasília (dezembro de 2026) para a rotina agendada."""
    return int(datetime(2026, 12, day, hour, 0, tzinfo=telemetry.BRT).timestamp())


class OfficialTest(unittest.TestCase):
    client, post, page = test_friends.FriendsTest.client, test_friends.FriendsTest.post, test_friends.FriendsTest.page

    def setUp(self):
        test_friends.FriendsTest.setUp(self)

    def assertIn(self, member, container, msg=None):           # sem despejar a página inteira na falha
        if member not in container:
            self.fail(msg or f"{member!r} não está na página")

    def assertNotIn(self, member, container, msg=None):
        if member in container:
            self.fail(msg or f"{member!r} não devia estar na página")

    def one(self, sql, args=()):
        with self.app.app_context():
            return get_db().execute(sql, args).fetchone()

    def create(self):
        r = self.post("dono", "/ademir/comunidade", action="oficial_criar")
        self.assertEqual(r.status_code, 303)
        return self.one("SELECT id FROM users WHERE google_sub=?", (official.SUB,))["id"]

    def test_not_created_until_owner_asks(self):
        self.assertIsNone(self.one("SELECT id FROM users WHERE google_sub=?", (official.SUB,)))
        self.assertIn("Criar a conta oficial", self.page("dono", "/ademir/comunidade"))
        self.assertEqual(self.post("ana", "/ademir/comunidade", action="oficial_criar").status_code, 403)
        self.assertIsNone(self.one("SELECT id FROM users WHERE google_sub=?", (official.SUB,)))

    def test_create_welcome_pinned_badge_and_profile(self):
        uid = self.create()
        self.create()                                         # repetir não duplica nada
        self.assertEqual(self.one("SELECT count(*) AS n FROM users WHERE google_sub=?", (official.SUB,))["n"], 1)
        self.assertEqual(self.one("SELECT count(*) AS n FROM posts WHERE user_id=?", (uid,))["n"], 1)
        welcome = self.one("SELECT id, audience, share_url FROM posts WHERE user_id=?", (uid,))
        self.assertEqual((welcome["audience"], welcome["share_url"]), ("publico", "/hoje"))
        self.assertIsNotNone(self.one("SELECT 1 FROM post_pins WHERE post_id=? AND scope='feed'", (welcome["id"],)))
        feed = self.page("beto", "/comunidade")
        self.assertIn("conta oficial do <strong>Bíblia de Bolso</strong>", feed)
        self.assertIn('class="tl-official"', feed)
        self.assertIn("Fixado", feed)
        prof = self.page("beto", "/comunidade/u/bibliadebolso")
        self.assertIn("Conta oficial", prof)
        self.assertNotIn("Adicionar amigo", prof)
        self.assertIn(">Seguir</button>", prof)
        self.assertIn("Entrar para seguir", self.page(None, "/comunidade/u/bibliadebolso"))
        self.assertEqual(self.c["beto"].get(f"/comunidade/foto/{uid}").status_code, 200)       # rosto público
        # ninguém mais tem selo
        self.assertEqual(self.page("beto", "/comunidade/u/ana").count('class="tl-official"'), 0)

    def test_follow_yes_friend_request_no(self):
        uid = self.create()
        self.post("beto", "/comunidade/u/bibliadebolso/seguir")
        self.assertIsNotNone(self.one("SELECT 1 FROM follows WHERE follower_id=3 AND target_id=?", (uid,)))
        self.assertIn("conta oficial do", self.page("beto", "/comunidade?aba=seguindo"))
        self.post("beto", "/comunidade/u/bibliadebolso/amizade", acao="pedir")
        self.assertIsNone(self.one("SELECT 1 FROM friendships WHERE a=? OR b=?", (uid, uid)))

    def test_cannot_log_in_and_gets_no_email(self):
        uid = self.create()
        row = self.one("SELECT auth_provider, email FROM users WHERE id=?", (uid,))
        self.assertEqual(row["auth_provider"], "sistema")
        self.assertTrue(row["email"].endswith(".invalid"))
        self.assertEqual(self.one("SELECT mode FROM social_mail_prefs WHERE user_id=?", (uid,))["mode"], "nunca")

    def test_daily_tip_once_a_day_after_nine(self):
        with self.app.app_context():
            self.assertEqual(official.flush(now=at(21, 10)), 0)          # sem conta, nada
        uid = self.create()
        with self.app.test_request_context():
            self.assertEqual(official.flush(now=at(21, 8)), 0)           # antes das 9 h
            self.assertEqual(official.flush(now=at(21, 9)), 1)
            self.assertEqual(official.flush(now=at(21, 18)), 0)          # já saiu hoje
            self.assertEqual(official.flush(now=at(22, 9)), 1)
            keys = list(official.published(get_db()))
        self.assertEqual(keys, ["boas-vindas", "hoje", "retrospectiva"])
        self.assertEqual(self.one("SELECT count(*) AS n FROM posts WHERE user_id=?", (uid,))["n"], 3)
        # desligada no painel: para de publicar
        self.post("dono", "/ademir/comunidade", action="oficial_auto")
        with self.app.test_request_context():
            self.assertEqual(official.flush(now=at(24, 10)), 0)

    def test_same_tip_claimed_once(self):
        """Dois pedidos ao mesmo tempo (rotina e painel) não publicam a mesma dica duas vezes."""
        uid = self.create()
        with self.app.test_request_context():
            db = get_db()
            self.assertTrue(official.publish(db, "hoje"))
            self.assertIsNone(official.publish(db, "hoje"))
            # a reserva do dia vence mesmo se outro pedido já leu a data antiga
            with db:
                db.execute("UPDATE community_settings SET value=? WHERE key='oficial_ultima'", (str(at(23, 10)),))
            self.assertEqual(official.flush(now=at(23, 11)), 0)
        self.assertEqual(self.one("SELECT count(*) AS n FROM posts WHERE user_id=? AND share_url='/hoje'", (uid,))["n"], 2)   # boas-vindas + dica

    def test_seasonal_tip_skipped_out_of_season(self):
        self.create()
        june = int(datetime(2027, 6, 2, 10, tzinfo=telemetry.BRT).timestamp())
        with self.app.test_request_context():
            official.flush(now=june)
            official.flush(now=june + 86400)
            self.assertNotIn("retrospectiva", official.published(get_db()))

    def test_publish_now_from_panel(self):
        uid = self.create()
        self.post("dono", "/ademir/comunidade", action="oficial_publicar", key="stories")
        self.post("dono", "/ademir/comunidade", action="oficial_publicar", key="stories")        # não repete
        self.assertEqual(self.one("SELECT count(*) AS n FROM posts WHERE user_id=? AND share_url='/comunidade/stories/novo'", (uid,))["n"], 1)
        panel = self.page("dono", "/ademir/comunidade")
        self.assertIn("Compartilhe um versículo nos stories.", panel)
        self.assertIn("Publicada", panel)

    def test_owner_posts_as_official_from_composer(self):
        self.assertIn('name="como" value="oficial"', self.page("dono", "/comunidade"))
        self.assertNotIn('name="como"', self.page("ana", "/comunidade"))
        r = self.post("dono", "/comunidade/publicar", body="Novidade: busca nova!", como="oficial", audience="amigos")
        self.assertEqual(r.status_code, 303)
        uid = self.one("SELECT id FROM users WHERE google_sub=?", (official.SUB,))["id"]      # nasce na primeira publicação
        post = self.one("SELECT user_id, audience FROM posts WHERE body='Novidade: busca nova!'")
        self.assertEqual((post["user_id"], post["audience"]), (uid, "publico"))
        # quem não é dono não consegue
        self.post("ana", "/comunidade/publicar", body="Tentativa", como="oficial", audience="publico")
        self.assertEqual(self.one("SELECT user_id FROM posts WHERE body='Tentativa'")["user_id"], 2)

    def test_tips_link_to_real_pages(self):
        """Cada cartão leva a uma rota que existe (nenhuma dica aponta para um endereço inventado)."""
        uid = self.create()
        adapter = self.app.url_map.bind("localhost")
        for tip in (official.WELCOME, *official.DICAS):
            path = tip["url"].split("?")[0]
            endpoint, _ = adapter.match(path, method="GET")
            self.assertTrue(endpoint, tip["key"])
        self.assertEqual(len({t["key"] for t in official.DICAS}), len(official.DICAS))
        self.assertTrue(uid)


if __name__ == "__main__":
    unittest.main()
