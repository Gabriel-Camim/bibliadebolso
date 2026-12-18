"""Igrejas (segunda parte): membros publicam na página, cada culto com detalhes próprios, galeria de fotos."""
import io
import unittest

from PIL import Image
from werkzeug.datastructures import MultiDict

import test_churches
from core import get_db


def jpeg(color=(200, 120, 40)):
    buf = io.BytesIO()
    Image.new("RGB", (640, 480), color).save(buf, "JPEG")
    buf.seek(0)
    return buf


class ChurchMoreTest(unittest.TestCase):
    setUp, client, post, befriend, page = (test_churches.ChurchTest.setUp, test_churches.ChurchTest.client, test_churches.ChurchTest.post,
                                          test_churches.ChurchTest.befriend, test_churches.ChurchTest.page)
    create, slug = test_churches.ChurchTest.create, test_churches.ChurchTest.slug

    def church_with_member(self):
        self.create()
        slug = self.slug()
        self.post("beto", f"/comunidade/g/{slug}/igreja/entrar", consentimento="1")
        with self.app.app_context():
            db = get_db()
            with db:
                db.execute("UPDATE church_members SET status='ativo' WHERE user_id=3")
        return slug

    def db(self, sql, args=()):
        with self.app.app_context():
            return get_db().execute(sql, args).fetchall()

    def test_church_members_publish_with_their_own_name(self):
        slug = self.church_with_member()
        self.assertIn("Os membros confirmados", self.page("clara", f"/comunidade/g/{slug}"))
        self.assertIn('name="group"', self.page("beto", f"/comunidade/g/{slug}"))
        self.assertEqual(self.post("beto", "/comunidade/publicar", body="Obrigado pelo culto de domingo!", group=slug).status_code, 303)
        self.assertEqual(self.post("clara", "/comunidade/publicar", body="não sou membro", group=slug).status_code, 303)
        rows = self.db("SELECT user_id, as_page, body FROM posts ORDER BY id")
        self.assertEqual([(r["user_id"], r["as_page"]) for r in rows], [(3, 0)])          # Clara não publicou; Beto publicou como Beto
        self.post("ana", "/comunidade/publicar", body="Aviso da igreja", group=slug)
        self.assertEqual(self.db("SELECT as_page FROM posts WHERE body='Aviso da igreja'")[0]["as_page"], 1)
        # a igreja escolhe "só a equipe"
        self.post("ana", f"/comunidade/g/{slug}/igreja/editar", post_mode="equipe", svc_day="6", svc_time="18:00", svc_kind="culto", join_policy="aprovacao")
        self.post("beto", "/comunidade/publicar", body="de novo", group=slug)
        self.assertFalse(self.db("SELECT 1 FROM posts WHERE body='de novo'"))

    def test_each_service_has_details_page_and_members_only_meetings(self):
        slug = self.church_with_member()
        sid = self.db("SELECT id FROM church_services WHERE weekday=6")[0]["id"]
        form = MultiDict([("csrf_token", "tok"), ("join_policy", "aprovacao"),
                          ("svc_id", str(sid)), ("svc_day", "6"), ("svc_time", "18:00"), ("svc_kind", "culto"), ("svc_label", "Culto da família"),
                          ("svc_description", "Louvor e palavra."), ("svc_leader", "Pra. Ana"), ("svc_ministry", ""), ("svc_ministry_group", ""),
                          ("svc_audience", "familias"), ("svc_place", ""), ("svc_stream_url", "youtube.com/@esperanca"), ("svc_access", "aberto"),
                          ("svc_id", ""), ("svc_day", "0"), ("svc_time", "20:00"), ("svc_kind", "lideres"), ("svc_label", ""),
                          ("svc_description", "Planejamento do mês."), ("svc_leader", ""), ("svc_ministry", ""), ("svc_ministry_group", ""),
                          ("svc_audience", "lideres"), ("svc_place", "Sala pastoral"), ("svc_stream_url", ""), ("svc_access", "membros")])
        self.assertEqual(self.c["ana"].post(f"/comunidade/g/{slug}/igreja/editar", data=form).status_code, 303)
        self.assertEqual(self.db("SELECT id FROM church_services WHERE weekday=6")[0]["id"], sid)      # o endereço do culto não muda ao editar
        self.assertEqual(len(self.db("SELECT 1 FROM church_services")), 2)                               # o horário que saiu do formulário foi apagado
        page = self.page(None, f"/comunidade/g/{slug}/igreja/culto/{sid}")
        for text in ("Louvor e palavra.", "Pra. Ana", "Famílias", "https://youtube.com/@esperanca", "Pôr na minha agenda"):
            self.assertIn(text, page)
        ics = self.c["clara"].get(f"/comunidade/g/{slug}/igreja/culto/{sid}.ics")
        self.assertEqual(ics.mimetype, "text/calendar")
        self.assertIn("RRULE:FREQ=WEEKLY;BYDAY=SU", ics.get_data(as_text=True))
        internal = self.db("SELECT id FROM church_services WHERE access='membros'")[0]["id"]
        self.assertNotIn("Reunião de líderes", self.page("clara", f"/comunidade/g/{slug}"))
        self.assertEqual(self.c["clara"].get(f"/comunidade/g/{slug}/igreja/culto/{internal}").status_code, 404)
        self.assertIn("Reunião de líderes", self.page("beto", f"/comunidade/g/{slug}"))
        self.assertIn("Sala pastoral", self.page("beto", f"/comunidade/g/{slug}/igreja/culto/{internal}"))
        bad = form.copy()
        bad.setlist("svc_stream_url", ["isto não é link", ""])
        self.assertEqual(self.c["ana"].post(f"/comunidade/g/{slug}/igreja/editar", data=bad).status_code, 303)
        self.assertEqual(self.db("SELECT stream_url FROM church_services WHERE id=?", (sid,))[0]["stream_url"], "https://youtube.com/@esperanca")

    def test_gallery_albums_for_church_profile_and_event(self):
        slug = self.church_with_member()
        r = self.c["ana"].post(f"/comunidade/fotos/grupo/{slug}/album", data={"csrf_token": "tok", "title": "Batismo de dezembro",
                                                                                "fotos": [(jpeg(), "a.jpg"), (jpeg((10, 90, 200)), "b.jpg")]},
                               content_type="multipart/form-data")
        self.assertEqual(r.status_code, 303)
        album = self.db("SELECT id FROM albums")[0]["id"]
        self.assertEqual(len(self.db("SELECT 1 FROM album_photos WHERE album_id=?", (album,))), 2)
        # membro confirmado acrescenta; quem não é membro não acrescenta nem cria
        self.assertEqual(self.c["beto"].post(f"/comunidade/album/{album}/fotos", data={"csrf_token": "tok", "fotos": [(jpeg(), "c.jpg")]},
                                             content_type="multipart/form-data").status_code, 303)
        self.assertEqual(self.c["clara"].post(f"/comunidade/album/{album}/fotos", data={"csrf_token": "tok", "fotos": [(jpeg(), "d.jpg")]},
                                              content_type="multipart/form-data").status_code, 403)
        self.assertEqual(self.post("beto", f"/comunidade/fotos/grupo/{slug}/album", title="x").status_code, 403)
        self.assertIn("Batismo de dezembro", self.page(None, f"/comunidade/fotos/grupo/{slug}"))
        photos = self.db("SELECT media_id, added_by FROM album_photos WHERE album_id=? ORDER BY created", (album,))
        beto_photo = next(p["media_id"] for p in photos if p["added_by"] == 3)
        self.assertIn("Enviada por", self.page("clara", f"/comunidade/album/{album}/foto/{beto_photo}"))
        # Beto tira a própria foto; a dona da igreja (moderadora) apaga o álbum
        self.post("beto", f"/comunidade/album/{album}/foto/{beto_photo}", acao="tirar")
        self.assertFalse(self.db("SELECT 1 FROM media WHERE id=?", (beto_photo,)))
        self.assertEqual(self.post("beto", f"/comunidade/album/{album}/editar", acao="apagar").status_code, 403)
        self.post("ana", f"/comunidade/album/{album}/editar", acao="apagar")
        self.assertFalse(self.db("SELECT 1 FROM albums"))
        self.assertFalse(self.db("SELECT 1 FROM album_photos"))
        # perfil: só a pessoa cria
        self.assertEqual(self.c["clara"].post("/comunidade/fotos/perfil/clara/album", data={"csrf_token": "tok", "title": "Viagem", "fotos": [(jpeg(), "e.jpg")]},
                                              content_type="multipart/form-data").status_code, 303)
        self.assertEqual(self.post("beto", "/comunidade/fotos/perfil/clara/album", title="intruso").status_code, 403)
        self.assertIn("Viagem", self.page("clara", "/comunidade/u/clara?aba=fotos"))

    def test_private_group_gallery_is_hidden(self):
        with self.app.app_context():
            db = get_db()
            with db:
                db.execute("INSERT INTO groups(kind,slug,name,about,owner_id,created,privacy) VALUES('comunidade','celula','Célula','',2,0,'fechada')")
                gid = db.execute("SELECT id FROM groups WHERE slug='celula'").fetchone()["id"]
                db.execute("INSERT INTO group_members(group_id,user_id,role,created) VALUES(?,2,'dono',0)", (gid,))
        self.post("ana", "/comunidade/fotos/grupo/celula/album", title="Retiro")
        album = self.db("SELECT id FROM albums")[0]["id"]
        self.assertEqual(self.c["beto"].get("/comunidade/fotos/grupo/celula").status_code, 404)
        self.assertEqual(self.c["beto"].get(f"/comunidade/album/{album}").status_code, 404)
        self.assertEqual(self.c["ana"].get(f"/comunidade/album/{album}").status_code, 200)


if __name__ == "__main__":
    unittest.main()
