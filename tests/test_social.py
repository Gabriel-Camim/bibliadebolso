import io
import unittest

from PIL import Image

from app import create_app
from community import _flag
from core import get_db


def png(color=(200, 30, 30), size=(900, 700)):
    out = io.BytesIO()
    Image.new("RGB", size, color).save(out, "PNG")
    out.seek(0)
    return out


class SocialTest(unittest.TestCase):
    def setUp(self):
        import tempfile, pathlib
        self.dir = pathlib.Path(tempfile.mkdtemp())
        self.app = create_app({"TESTING": True, "SECRET_KEY": "x" * 40, "DATABASE": self.dir / "t.sqlite3", "APP_DATA_DIR": str(self.dir), "OWNER_GOOGLE_SUB": "dono"})
        with self.app.app_context():
            db = get_db()
            with db:
                for i, sub in enumerate(("dono", "ana", "beto"), start=1):
                    db.execute("INSERT INTO users(google_sub,email,name,phone_e164) VALUES(?,?,?,?)", (sub, f"{sub}@example.invalid", sub.title() + " Silva", f"+551198765432{i}"))
                    db.execute("INSERT INTO social_prefs(user_id,birthdate) VALUES(?,'1990-01-01')", (i,))
                db.execute("INSERT INTO community_settings(key,value) VALUES('enabled','1')")
        _flag[0] = 0.0
        self.owner, self.ana, self.beto, self.guest = (self.client(i) for i in (1, 2, 3, None))

    def client(self, uid):
        c = self.app.test_client()
        with c.session_transaction() as s:
            s["_csrf"] = "tok"
            if uid:
                s["user_id"] = uid
        return c

    def post(self, c, url, **data):
        return c.post(url, data={"csrf_token": "tok", **data})

    def test_post_like_comment_follow_flow(self):
        r = self.post(self.ana, "/comunidade/publicar", body="Deus é fiel!", verse="1", audience="publico")
        self.assertEqual(r.status_code, 303)
        page = self.guest.get("/comunidade").get_data(as_text=True)
        self.assertIn("Deus é fiel!", page)
        self.assertIn("Amém", page)
        self.assertEqual(self.guest.post("/comunidade/p/1/amem", data={"csrf_token": "tok"}).status_code, 302)       # visitante vai entrar
        j = self.beto.post("/comunidade/p/1/amem", data={"csrf_token": "tok"}, headers={"Accept": "application/json"}).json
        self.assertEqual(j, {"liked": True, "count": 1})
        self.assertEqual(self.beto.post("/comunidade/p/1/amem", data={"csrf_token": "tok"}, headers={"Accept": "application/json"}).json["count"], 0)
        self.post(self.beto, "/comunidade/p/1/comentar", body="Amém, irmã!")
        self.assertIn("Amém, irmã!", self.guest.get("/comunidade/p/1").get_data(as_text=True))
        with self.app.app_context():
            handle = get_db().execute("SELECT handle FROM user_profiles WHERE user_id=2").fetchone()["handle"]
        self.assertEqual(self.post(self.beto, f"/comunidade/u/{handle}/seguir").status_code, 403)     # seguir só com permissão
        self.post(self.ana, "/comunidade/perfil", handle=handle, name="Ana Silva", allow_followers="1")
        self.post(self.beto, f"/comunidade/u/{handle}/seguir")
        self.assertIn("Deus é fiel!", self.beto.get("/comunidade?aba=seguindo").get_data(as_text=True))
        self.assertNotIn("Deus é fiel!", self.owner.get("/comunidade?aba=seguindo").get_data(as_text=True))
        self.assertIn("1 seguidor", self.guest.get(f"/comunidade/u/{handle}").get_data(as_text=True).replace("<b>1</b> ", "1 "))

    def test_photos_are_reencoded_and_video_links_validated(self):
        r = self.ana.post("/comunidade/publicar", data={"csrf_token": "tok", "body": "Retiro!", "fotos": [(png(), "a.png"), (png((10, 90, 30), (3000, 2000)), "b.png")]},
                          content_type="multipart/form-data")
        self.assertEqual(r.status_code, 303)
        with self.app.app_context():
            rows = get_db().execute("SELECT id, mime, w, h, length(data) AS n, substr(data,1,4) AS magic FROM media ORDER BY created").fetchall()
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["mime"], "image/webp")
        self.assertEqual(bytes(rows[0]["magic"]), b"RIFF")
        self.assertLessEqual(max(rows[1]["w"], rows[1]["h"]), 1600)
        img = self.guest.get(f"/m/{rows[0]['id']}")
        self.assertEqual((img.status_code, img.mimetype), (200, "image/webp"))
        self.assertIn("immutable", img.headers["Cache-Control"])
        self.assertEqual(self.guest.get(f"/m/{rows[0]['id']}/mini").status_code, 200)
        feed = self.ana.get("/comunidade").get_data(as_text=True)          # a página aponta para endereços que existem
        self.assertIn(f"/m/{rows[0]['id']}/mini", feed)
        self.assertNotIn("/mini/mini", feed)
        js = self.ana.post("/comunidade/publicar", data={"csrf_token": "tok", "body": "texto que não pode sumir", "fotos": [(io.BytesIO(b"nao sou imagem"), "a.png")]},
                           content_type="multipart/form-data", headers={"X-Requested-With": "fetch"})
        self.assertEqual(js.status_code, 400)
        self.assertIn("JPG, PNG", js.get_json()["message"])
        ok = self.ana.post("/comunidade/publicar", data={"csrf_token": "tok", "body": "com foto", "fotos": [(png(), "c.png")]},
                           content_type="multipart/form-data", headers={"X-Requested-With": "fetch"})
        self.assertTrue(ok.get_json()["ok"])
        self.assertIn("Publicado.", self.ana.get(ok.get_json()["go"]).get_data(as_text=True))
        bad = self.ana.post("/comunidade/publicar", data={"csrf_token": "tok", "body": "x", "fotos": [(io.BytesIO(b"nao sou imagem"), "a.png")]}, content_type="multipart/form-data")
        self.assertEqual(bad.status_code, 303)
        self.assertIn("JPG, PNG", self.ana.get("/comunidade").get_data(as_text=True))
        self.post(self.ana, "/comunidade/publicar", body="Culto de hoje", video="https://youtu.be/dQw4w9WgXcQ", audience="publico")
        self.assertIn("youtube-nocookie.com/embed/dQw4w9WgXcQ", self.guest.get("/comunidade").get_data(as_text=True))
        self.post(self.ana, "/comunidade/publicar", body="x", video="https://exemplo.com/pagina")
        self.assertIn("Use um link do YouTube", self.ana.get("/comunidade").get_data(as_text=True))

    def test_communities_and_pages(self):
        self.post(self.ana, "/comunidade/grupos/novo", kind="comunidade", name="Jovens da Esperança", about="Célula de jovens")
        self.post(self.ana, "/comunidade/grupos/novo", kind="pagina", name="Igreja Esperança", about="Página oficial")
        self.assertIn("Jovens da Esperança", self.guest.get("/comunidade/grupos").get_data(as_text=True))
        # comunidade: quem entra publica; fora dela não
        self.assertIn("Você não pode publicar", self.beto.get(self.post(self.beto, "/comunidade/publicar", body="oi", group="jovens-da-esperanca", voltar="/comunidade").headers["Location"]).get_data(as_text=True))
        self.post(self.beto, "/comunidade/g/jovens-da-esperanca/entrar")
        self.post(self.beto, "/comunidade/publicar", body="Olá, jovens!", group="jovens-da-esperanca")
        self.assertIn("Olá, jovens!", self.guest.get("/comunidade/g/jovens-da-esperanca").get_data(as_text=True))
        # página: seguidor não publica, a equipe sim e o post sai em nome da página
        self.post(self.beto, "/comunidade/g/igreja-esperanca/entrar")
        self.post(self.beto, "/comunidade/publicar", body="Não devia sair", group="igreja-esperanca")
        self.assertNotIn("Não devia sair", self.guest.get("/comunidade/g/igreja-esperanca").get_data(as_text=True))
        self.post(self.ana, "/comunidade/publicar", body="Culto domingo às 18h", group="igreja-esperanca")
        page = self.guest.get("/comunidade/g/igreja-esperanca").get_data(as_text=True)
        self.assertIn("Culto domingo às 18h", page)
        self.assertIn("Igreja Esperança", page)
        # o dono promove o Beto a moderador e ele passa a publicar
        with self.app.app_context():
            handle = get_db().execute("SELECT handle FROM user_profiles WHERE user_id=3").fetchone()["handle"]
        self.post(self.ana, "/comunidade/g/igreja-esperanca/equipe", handle=handle, acao="promover")
        self.post(self.beto, "/comunidade/publicar", body="Aviso da equipe", group="igreja-esperanca")
        self.assertIn("Aviso da equipe", self.guest.get("/comunidade/g/igreja-esperanca").get_data(as_text=True))

    def test_moderation_and_privacy(self):
        self.post(self.ana, "/comunidade/publicar", body="Conteúdo ruim")
        self.assertEqual(self.post(self.beto, "/comunidade/p/1/apagar").status_code, 403)          # outro usuário não apaga
        self.post(self.beto, "/comunidade/post/1/denunciar", reason="spam")
        admin = self.owner.get("/ademir/comunidade").get_data(as_text=True)
        self.assertIn("Conteúdo ruim", admin)
        self.post(self.owner, "/ademir/comunidade", action="hide_post", target="1")
        self.assertNotIn("Conteúdo ruim", self.guest.get("/comunidade").get_data(as_text=True))
        self.assertEqual(self.guest.get("/comunidade/p/1").status_code, 404)
        self.post(self.ana, "/comunidade/publicar", body="Meu texto")
        self.assertEqual(self.post(self.ana, "/comunidade/p/2/apagar").status_code, 303)           # autor apaga o seu
        page = self.guest.get("/comunidade").get_data(as_text=True)
        self.assertNotIn("ana@example", page)
        self.assertNotIn("+5511", page)

    def test_closed_when_disabled(self):
        with self.app.app_context():
            with get_db() as db:
                db.execute("UPDATE community_settings SET value='0'")
        _flag[0] = 0.0
        self.assertEqual(self.guest.get("/comunidade").status_code, 404)
        self.assertEqual(self.owner.get("/comunidade").status_code, 200)
        self.assertEqual(self.guest.get("/m/abc").status_code, 404)


if __name__ == "__main__":
    unittest.main()

    def test_uses_account_profile_and_respects_privacy(self):
        self.post(self.ana, "/comunidade/publicar", body="Bom dia, irmãos", audience="publico")
        with self.app.app_context():
            db = get_db()
            row = db.execute("SELECT handle, display_name, visibility FROM user_profiles WHERE user_id=2").fetchone()
            self.assertTrue(row["handle"])
            self.assertEqual(row["display_name"], "Ana Silva")
            self.assertEqual(row["visibility"], "private")          # ganhar um @ não torna o perfil da conta público
            with db:
                db.execute("UPDATE user_profiles SET bio='Bio secreta', city='Cidade secreta' WHERE user_id=2")
            handle = row["handle"]
        page = self.guest.get(f"/comunidade/u/{handle}").get_data(as_text=True)
        self.assertIn("Bom dia, irmãos", page)
        self.assertNotIn("Bio secreta", page)
        self.assertNotIn("Cidade secreta", page)
        self.assertIn("Bio secreta", self.ana.get(f"/comunidade/u/{handle}").get_data(as_text=True))
        with self.app.app_context():
            db = get_db()
            with db:
                db.execute("UPDATE user_profiles SET visibility='public' WHERE user_id=2")
        self.assertIn("Bio secreta", self.guest.get(f"/comunidade/u/{handle}").get_data(as_text=True))

    def test_staging_demo_refuses_real_database(self):
        import os
        from unittest.mock import patch
        with patch.dict(os.environ, {"STAGING": "1"}):
            with self.assertRaises(RuntimeError):
                create_app({"TESTING": True, "SECRET_KEY": "x" * 40, "DATABASE_BACKEND": "turso"})
