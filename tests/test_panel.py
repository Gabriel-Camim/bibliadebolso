"""Painel do usuário: perfil, foto, visibilidade, exportação de dados, suporte e exclusão da conta."""
import io
import os
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from PIL import Image

from app import create_app
from core import get_db


def png(size=(600, 300), color=(30, 90, 60)):
    out = io.BytesIO()
    Image.new("RGB", size, color).save(out, "PNG")
    return out.getvalue()


class PanelTest(TestCase):
    def setUp(self):
        import community
        community._flag[0] = 0.0          # a leitura "comunidade ligada" fica 20 s em memória; outro teste pode tê-la deixado ligada
        directory = Path(self.enterContext(TemporaryDirectory()))
        self.app = create_app(dict(TESTING=True, SECRET_KEY="somente-no-teste", DATABASE=directory / "t.sqlite3", APP_DATA_DIR=str(directory),
                                   OWNER_GOOGLE_SUB="dono"))
        with self.app.app_context():
            db = get_db()
            with db:
                db.execute("INSERT INTO users(google_sub,email,name,phone_e164) VALUES('dono','d@example.invalid','Dono','+5511987654321')")
                db.execute("INSERT INTO users(google_sub,email,name,phone_e164) VALUES('x','x@example.invalid','Maria Silva','+5511987654322')")
                db.execute("INSERT INTO users(google_sub,email,name,phone_e164) VALUES('y','y@example.invalid','Joao','+5511987654323')")
        self.owner, self.maria, self.joao = self.client(1), self.client(2), self.client(3)
        self.anon = self.app.test_client()

    def client(self, user_id):
        c = self.app.test_client()
        with c.session_transaction() as s:
            s["user_id"], s["_csrf"] = user_id, "tok"
        return c

    def save_profile(self, client, **extra):
        data = {"csrf_token": "tok", "display_name": "Maria S.", "handle": "maria_s", "bio": "Lendo Salmos", "church": "Igreja Central",
                "denomination": "", "city": "Campinas", "uf": "sp", "favorite_verse": "Salmo 23:1", "visibility": "private"}
        data.update(extra)
        return client.post("/conta/perfil", data=data)

    def test_overview_keeps_phone_and_has_no_admin_shortcut(self):
        page = self.maria.get("/conta").get_data(as_text=True)
        self.assertIn("+5511987654322", page)
        self.assertNotIn("Abrir administração", self.owner.get("/conta").get_data(as_text=True))
        self.assertNotIn('class="admin-shortcut"', self.owner.get("/").get_data(as_text=True))

    def test_profile_saves_and_validates_handle(self):
        self.assertEqual(self.save_profile(self.maria).status_code, 303)
        self.assertIn("@maria_s", self.maria.get("/conta/perfil").get_data(as_text=True))
        for bad in ("ab", "Admin", "ademir", "com espaço", "x" * 30):
            page = self.save_profile(self.maria, handle=bad, follow_redirects=True) if False else self.save_profile(self.maria, handle=bad)
            self.assertEqual(page.status_code, 200, bad)               # volta ao formulário com o erro
        taken = self.save_profile(self.joao, handle="MARIA_S")
        self.assertEqual(taken.status_code, 200)
        self.assertIn("já está em uso", taken.get_data(as_text=True))
        self.assertEqual(self.save_profile(self.joao, handle="joao_1", visibility="public", uf="SPP").status_code, 200)   # UF inválida

    def test_profile_is_private_by_default_and_visibility_is_enforced(self):
        self.save_profile(self.maria)
        self.assertEqual(self.anon.get("/u/maria_s").status_code, 404)
        self.assertEqual(self.joao.get("/u/maria_s").status_code, 404)
        self.assertEqual(self.maria.get("/u/maria_s").status_code, 200)             # a própria pessoa sempre vê
        self.save_profile(self.maria, visibility="members")
        self.assertEqual(self.anon.get("/u/maria_s").status_code, 404)
        self.assertEqual(self.joao.get("/u/maria_s").status_code, 200)
        self.save_profile(self.maria, visibility="public")
        page = self.anon.get("/u/maria_s")
        self.assertEqual(page.status_code, 200)
        body = page.get_data(as_text=True)
        self.assertIn("Maria S.", body)
        self.assertNotIn("x@example.invalid", body)                                # e-mail e celular nunca aparecem
        self.assertNotIn("987654322", body)
        self.assertIn("noindex", body)

    def test_cannot_go_visible_without_handle(self):
        response = self.save_profile(self.maria, handle="", visibility="public")
        self.assertEqual(response.status_code, 200)
        with self.app.app_context():
            self.assertEqual(get_db().execute("SELECT visibility FROM user_profiles WHERE user_id=2").fetchone()[0], "private")

    def test_avatar_is_resized_served_by_visibility_and_removable(self):
        self.save_profile(self.maria)
        up = self.maria.post("/conta/foto", data={"csrf_token": "tok", "photo": (io.BytesIO(png()), "foto.png")}, content_type="multipart/form-data")
        self.assertEqual(up.status_code, 303)
        mine = self.maria.get("/avatar/2")
        self.assertEqual((mine.status_code, mine.mimetype), (200, "image/webp"))
        self.assertEqual(Image.open(io.BytesIO(mine.data)).size, (384, 384))        # recortada em quadrado
        self.assertEqual(self.anon.get("/avatar/2").status_code, 404)               # privado: ninguém mais vê
        self.assertEqual(self.joao.get("/avatar/2").status_code, 404)
        self.save_profile(self.maria, visibility="public")
        self.assertEqual(self.anon.get("/avatar/2").status_code, 200)
        self.assertIn("nosniff", mine.headers["X-Content-Type-Options"])
        self.maria.post("/conta/foto/remover", data={"csrf_token": "tok"})
        self.assertEqual(self.maria.get("/avatar/2").status_code, 404)

    def test_avatar_rejects_non_images_and_disguised_files(self):
        self.save_profile(self.maria)
        for name, blob in (("a.png", b"<html><script>alert(1)</script></html>"), ("b.png", b"MZ" + b"\0" * 500), ("c.png", b"\x89PNG" + b"lixo" * 20)):
            r = self.maria.post("/conta/foto", data={"csrf_token": "tok", "photo": (io.BytesIO(blob), name)}, content_type="multipart/form-data", follow_redirects=True)
            self.assertEqual(r.status_code, 200)
        with self.app.app_context():
            self.assertEqual(get_db().execute("SELECT count(*) FROM user_avatars").fetchone()[0], 0)

    def test_avatar_accepts_the_promised_4_mb_and_explains_bigger(self):
        self.save_profile(self.maria)
        buf = io.BytesIO()
        Image.frombytes("RGB", (900, 900), os.urandom(900 * 900 * 3)).save(buf, "PNG")   # ruído: ~2,4 MB
        self.assertGreater(len(buf.getvalue()), 2 * 1024 * 1024)
        up = self.maria.post("/conta/foto", data={"csrf_token": "tok", "photo": (io.BytesIO(buf.getvalue()), "grande.png")}, content_type="multipart/form-data")
        self.assertEqual(up.status_code, 303)
        self.assertEqual(self.maria.get("/avatar/2").status_code, 200)
        huge = self.maria.post("/conta/foto", data={"csrf_token": "tok", "photo": (io.BytesIO(b"x" * (5 * 1024 * 1024)), "enorme.png")},
                               content_type="multipart/form-data", follow_redirects=True)
        self.assertEqual(huge.status_code, 200)
        self.assertIn("passa de 4 MB", huge.get_data(as_text=True))
        other = self.maria.post("/conta/perfil", data={"csrf_token": "tok", "bio": "x" * (2 * 1024 * 1024)})
        self.assertEqual(other.status_code, 413)                              # o teto geral continua nas outras rotas

    def test_csrf_is_required_for_panel_posts(self):
        self.assertEqual(self.maria.post("/conta/perfil", data={"handle": "abc"}).status_code, 400)
        self.assertEqual(self.maria.post("/conta/suporte", data={"subject": "x"}).status_code, 400)

    def test_export_has_own_data_only_and_no_secrets(self):
        self.save_profile(self.maria)
        with self.app.app_context():
            db = get_db()
            with db:
                db.execute("INSERT INTO library_favorites(user_id,verse_id,saved_at) VALUES(2,1,'2026-01-01')")
                db.execute("INSERT INTO library_favorites(user_id,verse_id,saved_at) VALUES(3,2,'2026-01-01')")
        response = self.maria.get("/conta/dados/exportar")
        self.assertIn("attachment", response.headers["Content-Disposition"])
        data = json.loads(response.data)
        self.assertEqual([f["verse_id"] for f in data["favoritos"]], [1])
        self.assertEqual(data["perfil"][0]["handle"], "maria_s")
        raw = response.get_data(as_text=True)
        for forbidden in ("password_hash", "google_sub", "customer", "sk_", "payload"):
            self.assertNotIn(forbidden, raw)

    def test_support_ticket_flow_and_admin_reply(self):
        made = self.maria.post("/conta/suporte", data={"csrf_token": "tok", "category": "cobranca", "subject": "Cobrança duplicada", "body": "Fui cobrada duas vezes."})
        self.assertEqual(made.status_code, 303)
        ticket = made.headers["Location"]
        self.assertIn("Cobrança duplicada", self.maria.get(ticket).get_data(as_text=True))
        self.assertEqual(self.joao.get(ticket).status_code, 404)                    # chamado é privado
        listing = self.owner.get("/ademir/suporte")
        self.assertIn("Cobrança duplicada", listing.get_data(as_text=True))
        self.assertEqual(self.maria.get("/ademir/suporte").status_code, 403)
        number = ticket.rsplit("/", 1)[1]
        self.owner.post(f"/ademir/suporte/{number}", data={"csrf_token": "tok", "action": "reply", "body": "Já estornamos."})
        self.assertIn("Já estornamos.", self.maria.get(ticket).get_data(as_text=True))
        self.assertIn("1 resposta", self.maria.get("/conta").get_data(as_text=True))
        self.maria.post(f"{ticket}/encerrar", data={"csrf_token": "tok"})
        self.assertIn("Encerrado", self.maria.get("/conta/suporte").get_data(as_text=True))

    def test_support_rejects_empty_and_rate_limits(self):
        self.assertEqual(self.maria.post("/conta/suporte", data={"csrf_token": "tok", "category": "outro", "subject": "oi", "body": "x"}).status_code, 200)
        for i in range(6):
            self.maria.post("/conta/suporte", data={"csrf_token": "tok", "category": "outro", "subject": f"Assunto {i}", "body": "Descrição suficiente."})
        with self.app.app_context():
            self.assertEqual(get_db().execute("SELECT count(*) FROM support_tickets").fetchone()[0], 5)

    def test_every_panel_page_renders_and_requires_login(self):
        for path in ("/conta", "/conta/perfil", "/conta/dados", "/conta/plano", "/conta/faturas", "/conta/privacidade", "/conta/suporte"):
            self.assertEqual(self.maria.get(path).status_code, 200, path)
            self.assertEqual(self.anon.get(path).status_code, 302, path)

    def test_verse_of_the_day_email_hour_sends_once_and_unsubscribes(self):
        import verse_mail
        from datetime import datetime
        from events import BRT
        self.assertEqual(self.maria.post("/conta/versiculo-por-email", data={"csrf_token": "tok", "hora": "7"}).status_code, 303)
        self.assertIn('id="versiculo-email"', self.maria.get("/conta/privacidade").get_data(as_text=True))
        sent = []
        send = lambda *a: sent.append(a) or True
        with self.app.test_request_context():
            self.assertEqual(verse_mail.flush(send, datetime(2026, 12, 19, 6, 0, tzinfo=BRT)), 0)
            self.assertEqual(verse_mail.flush(send, datetime(2026, 12, 19, 7, 5, tzinfo=BRT)), 1)
            self.assertEqual(verse_mail.flush(send, datetime(2026, 12, 19, 9, 5, tzinfo=BRT)), 0)
            token = get_db().execute("SELECT token FROM verse_mail WHERE user_id=2").fetchone()["token"]
        to, subject, text, unsubscribe = sent[0]
        self.assertEqual(to, "x@example.invalid")
        self.assertTrue(subject.startswith("Versículo do dia"))
        self.assertIn("/hoje", text)
        self.assertIn(token, unsubscribe)
        self.assertEqual(self.anon.get(f"/versiculo-do-dia/email/sair/{token}").status_code, 200)
        self.anon.post(f"/versiculo-do-dia/email/sair/{token}")
        with self.app.app_context():
            self.assertIsNone(get_db().execute("SELECT 1 FROM verse_mail WHERE user_id=2").fetchone())
        self.maria.post("/conta/versiculo-por-email", data={"csrf_token": "tok", "hora": ""})

    def test_privacy_preferences_save_and_account_deletion_removes_everything(self):
        self.save_profile(self.maria)
        self.maria.post("/conta/foto", data={"csrf_token": "tok", "photo": (io.BytesIO(png()), "f.png")}, content_type="multipart/form-data")
        self.maria.post("/conta/suporte", data={"csrf_token": "tok", "category": "outro", "subject": "Dúvida geral", "body": "Preciso de ajuda aqui."})
        self.maria.post("/conta/privacidade", data={"csrf_token": "tok", "notify_study": "on", "visibility": "public"})
        with self.app.app_context():
            row = get_db().execute("SELECT notify_account,notify_study,notify_news,visibility FROM user_profiles WHERE user_id=2").fetchone()
        self.assertEqual(tuple(row), (1, 0, 0, "public"))   # caixas de e-mail sem efeito saíram; o padrão fica
        self.maria.post("/conta/excluir", data={"csrf_token": "tok", "confirmation": "EXCLUIR"})
        with self.app.app_context():
            db = get_db()
            for table in ("user_profiles", "user_avatars", "support_tickets"):
                self.assertEqual(db.execute(f"SELECT count(*) FROM {table} WHERE user_id=2").fetchone()[0], 0, table)
