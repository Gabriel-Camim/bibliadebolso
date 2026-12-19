"""Hoje compartilhado (quem leu, reflexão do dia, Amém, bloco do grupo) e moderação (denúncias para a equipe certa,
ocultar sozinho com 3 denúncias, suspensão, silenciar, aviso para quem denunciou)."""
import time
import unittest

import test_friends
from core import get_db


class HojeModeracaoTest(unittest.TestCase):
    setUp, client, post, befriend, page = (test_friends.FriendsTest.setUp, test_friends.FriendsTest.client,
                                           test_friends.FriendsTest.post, test_friends.FriendsTest.befriend, test_friends.FriendsTest.page)

    def db(self, sql, args=()):
        with self.app.app_context():
            db = get_db()
            with db:
                return db.execute(sql, args).fetchall()

    def group(self, slug="celula", owner=2, members=(3,)):
        now = int(time.time())
        gid = None
        with self.app.app_context():
            db = get_db()
            with db:
                gid = db.execute("INSERT INTO groups(kind,slug,name,owner_id,created) VALUES('comunidade',?,?,?,?)",
                                 (slug, "Célula Centro", owner, now)).lastrowid
                db.execute("INSERT INTO group_members(group_id,user_id,role,created) VALUES(?,?,'dono',?)", (gid, owner, now))
                for uid in members:
                    db.execute("INSERT INTO group_members(group_id,user_id,role,created) VALUES(?,?,'membro',?)", (gid, uid, now))
        return gid

    def read_verse(self, who):
        self.c[who].post("/hoje/li", data={"csrf_token": "tok"})

    # ───────── Hoje compartilhado
    def test_friends_see_who_read_and_reflections(self):
        self.befriend("ana", "beto")
        self.read_verse("beto")
        part = self.page("ana", "/comunidade/hoje/parte")
        self.assertIn("Hoje com os amigos", part)
        self.assertIn("<strong>Beto</strong> leu o versículo hoje", part)
        self.assertNotIn("Beto", self.page("clara", "/comunidade/hoje/parte"))        # não é amiga
        # beto deixa de mostrar
        self.post("beto", "/comunidade/hoje/privacidade", mostrar="0")
        self.assertNotIn("leu o versículo hoje", self.page("ana", "/comunidade/hoje/parte"))
        # reflexão: amigos veem, outros não
        self.post("beto", "/comunidade/hoje/reflexao", body="Deus cuida de mim hoje.")
        self.assertIn("Deus cuida de mim hoje.", self.page("ana", "/comunidade/hoje/parte"))
        self.assertNotIn("Deus cuida de mim hoje.", self.page("clara", "/comunidade/hoje/parte"))
        self.assertIn("Sua reflexão de hoje", self.page("beto", "/comunidade/hoje/parte"))
        # uma por dia: a segunda substitui
        self.post("beto", "/comunidade/hoje/reflexao", body="Mudei de ideia.")
        self.assertEqual([r["body"] for r in self.db("SELECT body FROM daily_reflections")], ["Mudei de ideia."])
        # Amém liga/desliga e avisa uma vez
        rid = self.db("SELECT id FROM daily_reflections")[0]["id"]
        on = self.c["ana"].post(f"/comunidade/hoje/reflexao/{rid}/amem", data={"csrf_token": "tok"}, headers={"X-Requested-With": "fetch"}).get_json()
        self.assertEqual((on["on"], on["count"]), (True, 1))
        off = self.c["ana"].post(f"/comunidade/hoje/reflexao/{rid}/amem", data={"csrf_token": "tok"}, headers={"X-Requested-With": "fetch"}).get_json()
        self.assertEqual((off["on"], off["count"]), (False, 0))
        self.c["ana"].post(f"/comunidade/hoje/reflexao/{rid}/amem", data={"csrf_token": "tok"}, headers={"X-Requested-With": "fetch"})
        self.assertEqual(len(self.db("SELECT 1 FROM notifications WHERE kind='hoje_amem'")), 1)
        self.assertIn("disse Amém à sua reflexão", self.page("beto", "/comunidade/avisos"))
        # quem não vê não diz Amém
        self.assertEqual(self.c["clara"].post(f"/comunidade/hoje/reflexao/{rid}/amem", data={"csrf_token": "tok"}).status_code, 404)
        # a página Hoje só ganha o espaço do cartão (que chega por fetch)
        hoje = self.page("ana", "/hoje")
        self.assertIn('data-hoje-social="/comunidade/hoje/parte"', hoje)
        self.assertIn("Versículo do dia", hoje)
        self.assertNotIn("data-hoje-social", self.page(None, "/hoje"))
        # apagar
        self.post("beto", "/comunidade/hoje/reflexao", acao="apagar")
        self.assertEqual(self.db("SELECT count(*) AS n FROM daily_reflections")[0]["n"], 0)

    def test_reflection_shared_with_group(self):
        self.group(members=(3, 4))
        self.post("beto", "/comunidade/hoje/reflexao", body="Para a célula: perseverança.", grupo="celula")
        self.read_verse("beto")
        clara_part = self.page("clara", "/comunidade/hoje/parte")      # não é amiga, mas é do grupo
        self.assertIn("Para a célula: perseverança.", clara_part)
        group_page = self.page("clara", "/comunidade/g/celula")
        self.assertIn("Hoje no grupo", group_page)
        self.assertIn("1 membro leu o versículo hoje", group_page)
        self.assertIn("Para a célula: perseverança.", group_page)
        self.assertNotIn("Hoje no grupo", self.page("davi", "/comunidade/g/celula"))   # só membros
        # grupo de que não participa não serve
        self.group(slug="outro", owner=5, members=())
        self.assertEqual(self.post("beto", "/comunidade/hoje/reflexao", body="x", grupo="outro").status_code, 403)

    def test_under_12_and_without_birthdate(self):
        self.db("UPDATE social_prefs SET birthdate=NULL WHERE user_id=2")
        self.assertIn("Confirmar idade", self.page("ana", "/comunidade/hoje/parte"))
        from datetime import date
        self.db("UPDATE social_prefs SET birthdate=? WHERE user_id=2", (date.today().replace(year=date.today().year - 10, day=1).isoformat(),))
        self.assertEqual(self.c["ana"].get("/comunidade/hoje/parte").status_code, 204)
        self.assertEqual(self.post("ana", "/comunidade/hoje/reflexao", body="oi").status_code, 403)

    # ───────── moderação
    def test_group_staff_sees_reports_and_reporter_is_told(self):
        self.group(members=(3, 4))
        self.post("beto", "/comunidade/publicar", body="Compre meu curso milagroso", group="celula")
        pid = self.db("SELECT id FROM posts")[0]["id"]
        self.post("clara", f"/comunidade/post/{pid}/denunciar", reason="spam")
        self.assertEqual(self.db("SELECT group_id FROM community_reports")[0]["group_id"], 1)
        staff = self.page("ana", "/comunidade/g/celula")
        self.assertIn("Denúncias (1)", staff)
        self.assertIn("Compre meu curso milagroso", staff)
        self.assertNotIn("Denúncias (", self.page("clara", "/comunidade/g/celula"))
        self.assertEqual(self.post("clara", "/comunidade/g/celula/denuncias", kind="post", target=pid, acao="retirar").status_code, 403)
        self.post("ana", "/comunidade/g/celula/denuncias", kind="post", target=pid, acao="retirar")
        self.assertEqual(self.db("SELECT hidden FROM posts")[0]["hidden"], 1)
        self.assertIn("retirou o conteúdo", self.page("clara", "/comunidade/avisos"))
        # o dono do site também vê a fila
        self.post("davi", "/comunidade/u/beto/denunciar", reason="falso")
        admin = self.page("dono", "/ademir/comunidade")
        self.assertIn("Perfil", admin)
        self.assertIn("Suspender autor", admin)

    def test_three_reports_hide_until_decision(self):
        self.post("beto", "/comunidade/publicar", body="Texto ofensivo", audience="publico")
        pid = self.db("SELECT id FROM posts")[0]["id"]
        for who in ("ana", "clara"):
            self.post(who, f"/comunidade/post/{pid}/denunciar", reason="ofensivo")
        self.assertEqual(self.db("SELECT hidden FROM posts")[0]["hidden"], 0)
        self.post("davi", f"/comunidade/post/{pid}/denunciar", reason="ofensivo")
        self.assertEqual(self.db("SELECT hidden FROM posts")[0]["hidden"], 1)
        self.assertIn("oculto até decidir", self.page("dono", "/ademir/comunidade"))
        # o dono devolve
        self.post("dono", "/ademir/comunidade", action="manter", kind="post", target=pid)
        self.assertEqual(self.db("SELECT hidden FROM posts")[0]["hidden"], 0)
        self.assertEqual(self.db("SELECT count(*) AS n FROM community_reports WHERE resolved=0")[0]["n"], 0)

    def test_suspension_blocks_writing_not_reading(self):
        self.befriend("ana", "beto")
        self.post("ana", "/comunidade/publicar", body="Antes da suspensão", audience="publico")
        self.post("dono", "/ademir/comunidade", action="suspender", user=2, dias="7")
        self.assertIn("suspensa", self.page("ana", "/comunidade/avisos"))
        self.post("ana", "/comunidade/publicar", body="Depois da suspensão", audience="publico")
        self.assertEqual([r["body"] for r in self.db("SELECT body FROM posts")], ["Antes da suspensão"])
        self.assertEqual(self.c["ana"].get("/comunidade").status_code, 200)               # ler continua
        self.assertEqual(self.c["ana"].post("/comunidade/hoje/reflexao", data={"csrf_token": "tok", "body": "x"},
                                             headers={"X-Requested-With": "fetch"}).status_code, 403)
        # denunciar e bloquear continuam liberados
        self.post("ana", "/comunidade/u/clara/denunciar", reason="spam")
        self.assertEqual(len(self.db("SELECT 1 FROM community_reports WHERE kind='perfil'")), 1)
        self.post("dono", "/ademir/comunidade", action="liberar", user=2)
        self.post("ana", "/comunidade/publicar", body="Liberada", audience="publico")
        self.assertEqual(len(self.db("SELECT 1 FROM posts")), 2)

    def test_mute_hides_from_feed_only(self):
        self.befriend("ana", "beto")
        self.post("beto", "/comunidade/publicar", body="Bom dia, família", audience="amigos")
        self.assertIn("Bom dia, família", self.page("ana", "/comunidade"))
        self.post("ana", "/comunidade/u/beto/silenciar")
        self.assertNotIn("Bom dia, família", self.page("ana", "/comunidade"))
        profile = self.page("ana", "/comunidade/u/beto")
        self.assertIn("Bom dia, família", profile)
        self.assertIn("Deixar de silenciar", profile)
        self.assertEqual(len(self.db("SELECT 1 FROM notifications WHERE user_id=3 AND kind NOT IN ('pedido','aceite')")), 0)
        self.post("ana", "/comunidade/u/beto/silenciar")
        self.assertIn("Bom dia, família", self.page("ana", "/comunidade"))

    def test_comment_report_button(self):
        self.post("beto", "/comunidade/publicar", body="Publicação", audience="publico")
        pid = self.db("SELECT id FROM posts")[0]["id"]
        self.post("clara", f"/comunidade/p/{pid}/comentar", body="comentário ruim")
        page = self.page("ana", f"/comunidade/p/{pid}")
        self.assertIn("Denunciar comentário", page)


if __name__ == "__main__":
    unittest.main()
