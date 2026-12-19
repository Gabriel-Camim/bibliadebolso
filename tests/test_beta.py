"""Beta fechado: só convidados enxergam a comunidade fechada; convite por link com vagas; opinião chega ao painel;
busca do Google só vê eventos públicos."""
import time
import unittest

import community
import test_friends
from core import get_db


class BetaTest(unittest.TestCase):
    setUp, client, post, page = (test_friends.FriendsTest.setUp, test_friends.FriendsTest.client,
                                 test_friends.FriendsTest.post, test_friends.FriendsTest.page)

    def db(self, sql, args=()):
        with self.app.app_context():
            db = get_db()
            with db:
                return db.execute(sql, args).fetchall()

    def close_with_beta(self):
        self.db("UPDATE community_settings SET value='0' WHERE key='enabled'")
        self.db("INSERT INTO community_settings(key,value) VALUES('beta','1') ON CONFLICT(key) DO UPDATE SET value='1'")
        community._flag[0] = community._beta[0] = 0.0

    def test_invite_link_lets_only_invited_in(self):
        self.close_with_beta()
        self.assertEqual(self.c["ana"].get("/comunidade").status_code, 404)
        self.post("dono", "/ademir/comunidade", action="beta_invite", note="célula", max_uses="1")
        code = self.db("SELECT code FROM community_beta_invites")[0]["code"]
        self.assertIn(f"/comunidade/beta/{code}", self.page("dono", "/ademir/comunidade"))
        self.assertIn("Entrar no beta", self.page("ana", f"/comunidade/beta/{code}"))
        self.post("ana", f"/comunidade/beta/{code}")
        self.assertEqual(self.c["ana"].get("/comunidade").status_code, 200)
        self.assertIn("Beta fechado", self.page("ana", "/comunidade"))
        # vagas esgotadas
        self.assertIn("já foi usado por todo mundo", self.page("beto", f"/comunidade/beta/{code}"))
        self.post("beto", f"/comunidade/beta/{code}")
        self.assertEqual(self.c["beto"].get("/comunidade").status_code, 404)
        self.assertEqual(self.c["beto"].get("/comunidade/beta/nao-existe").status_code, 404)
        # adicionar pelo e-mail e tirar
        self.post("dono", "/ademir/comunidade", action="beta_add", email="beto@example.invalid")
        self.assertEqual(self.c["beto"].get("/comunidade").status_code, 200)
        self.post("dono", "/ademir/comunidade", action="beta_remove", user="3")
        self.assertEqual(self.c["beto"].get("/comunidade").status_code, 404)
        # beta desligado: fecha para todos menos o dono
        self.db("UPDATE community_settings SET value='0' WHERE key='beta'")
        community._beta[0] = 0.0
        self.assertEqual(self.c["ana"].get("/comunidade").status_code, 404)
        self.assertEqual(self.c["dono"].get("/comunidade").status_code, 200)

    def test_feedback_and_leave(self):
        self.close_with_beta()
        self.db("INSERT INTO community_beta(user_id,created) VALUES(2,0)")
        self.post("ana", "/comunidade/opiniao", body="O botão de Amém ficou ótimo, mas o mapa demorou.", page="/eventos")
        admin = self.page("dono", "/ademir/comunidade")
        self.assertIn("o mapa demorou", admin)
        self.assertEqual(self.post("beto", "/comunidade/opiniao", body="x").status_code, 404)    # fora do beta
        self.post("ana", "/comunidade/beta/sair")
        self.assertEqual(self.c["ana"].get("/comunidade").status_code, 404)
        # aberta ao público: o aviso do beta some
        self.db("UPDATE community_settings SET value='1' WHERE key='enabled'")
        community._flag[0] = 0.0
        self.db("INSERT INTO community_beta(user_id,created) VALUES(2,0)")
        self.assertNotIn("Beta fechado", self.page("ana", "/comunidade"))

    def test_only_public_events_are_indexed(self):
        self.assertEqual(self.c["ana"].get("/comunidade").headers.get("X-Robots-Tag"), "noindex, nofollow")
        self.assertIn("noindex", self.c["ana"].get("/comunidade/u/beto").headers.get("X-Robots-Tag"))
        now = int(time.time())
        self.db("""INSERT INTO events(user_id,title,description,category,starts_at,place,address,lat,lng,exact,created)
                   VALUES(2,'Culto de Natal','Venha','culto',?,'Centro, Joinville','Rua A, 1',-26.3,-48.8,1,?)""", (now + 86400, now))
        r = self.guest.get("/eventos/1")
        self.assertIsNone(r.headers.get("X-Robots-Tag"))
        html = r.get_data(as_text=True)
        self.assertIn('"@type": "Event"', html.replace('":"', '": "'))
        self.assertIn("Rua A, 1", html)
        self.assertIn("/eventos/1", self.guest.get("/sitemap.xml").get_data(as_text=True))
        self.db("UPDATE events SET cancelled=1")
        self.assertEqual(self.guest.get("/eventos/1").headers.get("X-Robots-Tag"), "noindex")
        self.assertNotIn("/eventos/1", self.guest.get("/sitemap.xml").get_data(as_text=True))
        # comunidade só no beta: nada de evento no Google
        self.db("UPDATE events SET cancelled=0")
        self.close_with_beta()
        self.assertNotIn("/eventos", self.guest.get("/sitemap.xml").get_data(as_text=True))


if __name__ == "__main__":
    unittest.main()
