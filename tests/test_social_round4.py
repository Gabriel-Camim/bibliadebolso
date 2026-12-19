"""Rodada 4 da comunidade: fotos grandes nos grupos, regras e detalhes, fixados, salvos, filtros, cursos e e-mails."""
import io
import os
import time

from PIL import Image

import unittest
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from core import get_db
import test_friends


class Base(unittest.TestCase):
    """Mesmo banco e clientes de FriendsTest, sem repetir os testes dele."""
    setUp, client, post, befriend, page = (test_friends.FriendsTest.setUp, test_friends.FriendsTest.client, test_friends.FriendsTest.post,
                                          test_friends.FriendsTest.befriend, test_friends.FriendsTest.page)


def next_morning():
    """Próximas 10h de Brasília com pelo menos 30 min de folga (o resumo diário só sai de manhã)."""
    brt = ZoneInfo("America/Sao_Paulo")
    at = datetime.now(brt).replace(hour=10, minute=0, second=0, microsecond=0)
    while at.timestamp() < time.time() + 1800:
        at += timedelta(days=1)
    return int(at.timestamp())


def big_jpeg(width=3000, height=1200):
    buf = io.BytesIO()
    Image.frombytes("RGB", (width, height), os.urandom(width * height * 3)).save(buf, "JPEG", quality=95)
    buf.seek(0)
    return buf


class Round4Test(Base):
    def form(self, who, url, pairs, files=None):
        from werkzeug.datastructures import MultiDict
        data = MultiDict([("csrf_token", "tok"), *pairs])
        for key, value in (files or {}).items():
            data.add(key, value)
        return self.c[who].post(url, data=data, content_type="multipart/form-data")

    def db(self):
        return get_db()

    # imagens
    def test_page_with_large_cover_is_created(self):
        cover = big_jpeg()
        self.assertGreater(cover.getbuffer().nbytes, 2 * 1024 * 1024)
        r = self.form("ana", "/comunidade/grupos/novo", [("kind", "pagina"), ("category", "musica"), ("name", "Banda Luz")],
                      {"capa": (cover, "capa.jpg"), "icone": (big_jpeg(900, 900), "icone.jpg")})
        self.assertEqual(r.status_code, 303, r.get_data(as_text=True)[:300])
        self.assertIn("/comunidade/g/banda-luz", r.headers["Location"])
        with self.app.app_context():
            row = get_db().execute("SELECT m.w, m.h FROM group_details d JOIN media m ON m.id=d.cover_media").fetchone()
        self.assertEqual((row["w"], row["h"]), (2400, 960))

    def test_form_shows_image_limits_and_reopens_on_failed_step(self):
        html = self.page("ana", "/comunidade/grupos/novo")
        self.assertIn("1920 × 720 px", html)
        self.assertIn("até 15 MB", html)
        r = self.form("ana", "/comunidade/grupos/novo", [("kind", "pagina"), ("name", "Banda Luz"), ("youtube", "vimeo.com/123")])
        self.assertEqual(r.status_code, 400)
        body = r.get_data(as_text=True)
        self.assertIn("precisa ser do youtube.com", body)
        self.assertIn('data-errors="{&#34;youtube&#34;', body)
        self.assertIn('value="Banda Luz"', body)          # o que foi digitado volta preenchido
        self.assertIn('value="vimeo.com/123"', body)

    def test_each_step_is_checked_before_the_last(self):
        """Conferência por passo: o servidor aponta todos os campos com problema sem gravar nada."""
        r = self.form("ana", "/comunidade/grupos/validar", [("kind", "pagina"), ("name", "B"), ("email", "sem-arroba"), ("founded", "99"),
                                                            ("whatsapp", "123"), ("site", "javascript:alert(1)")])
        self.assertEqual(r.status_code, 200)
        errors = r.json["errors"]
        self.assertEqual(set(errors), {"name", "email", "founded", "whatsapp", "site"})
        ok = self.form("ana", "/comunidade/grupos/validar", [("kind", "comunidade"), ("name", "Célula Norte")])
        self.assertEqual(ok.json["errors"], {})
        self.assertEqual(self.form("ana", "/comunidade/grupos/novo", [("kind", "comunidade"), ("name", "C"), ("city", "Joinville"),
                                                                     ("welcome", "Oi, gente")]).status_code, 400)
        body = self.form("ana", "/comunidade/grupos/novo", [("kind", "comunidade"), ("name", "C"), ("city", "Joinville"), ("welcome", "Oi, gente")]).get_data(as_text=True)
        self.assertIn('value="Joinville"', body)
        self.assertIn("Oi, gente", body)

    # regras e detalhes
    def test_community_rules_and_details(self):
        pairs = [("kind", "comunidade"), ("name", "Célula Centro"), ("privacy", "fechada"), ("rules", "fotos"), ("rules", "criancas"),
                 ("custom_rule", "Fotos só com autorização"), ("custom_rule", "Chegue 10 min antes"), ("custom_rule", "Traga a Bíblia"),
                 ("audience", "jovens"), ("city", "Joinville"), ("tags", "oração, #jovens, louvor"), ("welcome", "Que bom ter você!"),
                 ("meet_day", "3"), ("meet_mode", "online"), ("meet_link", "meet.google.com/abc-defg-hij")]
        r = self.form("ana", "/comunidade/grupos/novo", pairs)
        self.assertEqual(r.status_code, 303)
        html = self.page("ana", "/comunidade/g/celula-centro?aba=sobre")
        for text in ("Não publique fotos de outras pessoas", "Traga a Bíblia", "Jovens · Joinville", "#louvor", "Que bom ter você!", "entrar na chamada"):
            self.assertIn(text, html)
        self.assertNotIn("entrar na chamada", self.page("beto", "/comunidade/g/celula-centro"))

    def test_page_contact_details_are_validated(self):
        base = [("kind", "pagina"), ("name", "Projeto Pão")]
        self.assertEqual(self.form("ana", "/comunidade/grupos/novo", base + [("whatsapp", "123")]).status_code, 400)
        self.assertEqual(self.form("ana", "/comunidade/grupos/novo", base + [("email", "sem-arroba")]).status_code, 400)
        self.assertEqual(self.form("ana", "/comunidade/grupos/novo", base + [("founded", "98")]).status_code, 400)
        ok = self.form("ana", "/comunidade/grupos/novo", base + [("whatsapp", "(47) 99999-0000"), ("email", "oi@pao.org"), ("founded", "2009"),
                                                                ("tagline", "Pão e Palavra"), ("spotify", "open.spotify.com/show/x")])
        self.assertEqual(ok.status_code, 303)
        html = self.page(None, "/comunidade/g/projeto-pao")
        self.assertIn("https://wa.me/5547999990000", html)
        self.assertIn("desde 2009", html)

    # fixados, salvos, filtros
    def test_pins_saves_and_filters(self):
        self.post("ana", "/comunidade/grupos/novo", kind="comunidade", name="Estudo Romanos", privacy="publica")
        self.post("beto", "/comunidade/g/estudo-romanos/entrar")
        for i in range(3):
            self.post("beto", "/comunidade/publicar", body=f"post-{i}", group="estudo-romanos")
        with self.app.app_context():
            db = get_db()
            ids = [r["id"] for r in db.execute("SELECT id FROM posts WHERE body LIKE 'post-%' ORDER BY id")]
            with db:
                db.execute("UPDATE posts SET created=? WHERE id=?", (int(time.time()) - 40 * 86400, ids[0]))
        self.assertEqual(self.post("beto", f"/comunidade/p/{ids[1]}/fixar").status_code, 403)     # membro comum não fixa
        self.post("ana", f"/comunidade/p/{ids[0]}/fixar")
        html = self.page("beto", "/comunidade/g/estudo-romanos")
        self.assertLess(html.index("post-0"), html.index("post-2"))
        self.assertIn("Fixado", html)
        self.assertIn("post-0", self.page("beto", "/comunidade/g/estudo-romanos?aba=fixados"))
        self.assertNotIn("post-1", self.page("beto", "/comunidade/g/estudo-romanos?aba=fixados"))
        self.assertNotIn("post-0", self.page("beto", "/comunidade/g/estudo-romanos?periodo=mes"))
        self.post("clara", f"/comunidade/p/{ids[2]}/amem")
        top = self.page("beto", "/comunidade/g/estudo-romanos?ordem=relevantes&periodo=tudo")
        self.assertLess(top.index("post-2"), top.index("post-1"))
        self.post("clara", f"/comunidade/p/{ids[1]}/salvar")
        saved = self.page("clara", "/comunidade?aba=salvos")
        self.assertIn("post-1", saved)
        self.assertNotIn("post-2", saved)
        self.assertNotIn("post-1", self.page("ana", "/comunidade?aba=salvos"))

    def test_profile_pin_and_limit(self):
        for i in range(6):
            self.post("ana", "/comunidade/publicar", body=f"meu-{i}", audience="publico")
        with self.app.app_context():
            ids = [r["id"] for r in get_db().execute("SELECT id FROM posts ORDER BY id")]
        for pid in ids[:5]:
            self.post("ana", f"/comunidade/p/{pid}/fixar")
        r = self.post("ana", f"/comunidade/p/{ids[5]}/fixar")
        with self.app.app_context():
            self.assertEqual(get_db().execute("SELECT count(*) FROM post_pins").fetchone()[0], 5)
        self.assertEqual(self.post("beto", f"/comunidade/p/{ids[0]}/fixar").status_code, 403)

    # cursos
    def test_course_flow(self):
        self.post("ana", "/comunidade/grupos/novo", kind="pagina", name="Seminario Luz")
        self.assertEqual(self.post("beto", "/comunidade/g/seminario-luz/cursos/novo", title="X curso").status_code, 403)
        r = self.post("ana", "/comunidade/g/seminario-luz/cursos/novo", title="Parábolas do Reino", summary="Seis parábolas", level="iniciante")
        self.assertEqual(r.status_code, 303)
        cid = int(r.headers["Location"].split("/curso/")[1].split("/")[0])
        edit, new = f"/comunidade/curso/{cid}/editar", f"/comunidade/curso/{cid}/aulas/nova"      # painel do curso e tela da aula (uma por vez)
        self.assertEqual(self.c["beto"].get(f"/comunidade/curso/{cid}").status_code, 404)      # rascunho
        self.assertEqual(self.post("ana", new, acao="publicar", title="O semeador", passage="Livro Inexistente 3").status_code, 400)
        self.post("ana", new, acao="publicar", title="O semeador", passage="Mateus 13:1-9", body="Texto", question="Que solo?", minutes="12")
        self.post("ana", new, acao="publicar", title="O joio", passage="Mateus 13:24-30", body="Texto 2")
        self.post("ana", edit, acao="publicar", anunciar="1", anuncio="Curso novo!")
        self.assertIn("Parábolas do Reino", self.page("ana", "/comunidade/g/seminario-luz"))   # anúncio com o cartão do curso
        page = self.page("beto", f"/comunidade/curso/{cid}")
        self.assertIn("Fazer o curso", page)
        r = self.post("beto", f"/comunidade/curso/{cid}/inscrever")
        lesson = r.headers["Location"]
        html = self.page("beto", lesson)
        self.assertIn("Que solo?", html)
        self.assertIn("<sup>", html)                     # texto da passagem dentro da aula
        with self.app.app_context():
            lids = [x["id"] for x in get_db().execute("SELECT id FROM course_lessons WHERE course_id=? ORDER BY pos", (cid,))]
        self.post("beto", f"/comunidade/curso/{cid}/aula/{lids[0]}/concluir", nota="pedregoso")
        done = self.post("beto", f"/comunidade/curso/{cid}/aula/{lids[1]}/concluir")
        self.assertIn("concluido=1", done.headers["Location"])
        self.assertIn("Contar no feed?", self.page("beto", done.headers["Location"]))
        self.assertIn("concluiu o seu curso", self.page("ana", "/comunidade/avisos"))
        shared = self.post("beto", f"/comunidade/curso/{cid}/compartilhar", audience="publico")
        self.assertIn("Parábolas do Reino", self.page(None, shared.headers["Location"]))
        with self.app.app_context():
            self.assertEqual(get_db().execute("SELECT note FROM course_progress WHERE lesson_id=?", (lids[0],)).fetchone()["note"], "pedregoso")

    # e-mail
    def test_email_digest_and_unsubscribe(self):
        import social_mail
        self.post("ana", "/comunidade/u/beto/amizade", acao="pedir")
        sent = []
        with self.app.test_request_context():
            later = next_morning()
            self.assertEqual(social_mail.flush(send=lambda *a: sent.append(a) or True, now=later), 1)
            self.assertEqual(social_mail.flush(send=lambda *a: sent.append(a) or True, now=later + 86400), 0)    # os mesmos avisos não repetem
            to, subject, text, link = sent[0]
            self.assertEqual(to, "beto@example.invalid")
            self.assertIn("Ana quer ser seu amigo", subject)
            token = link.rsplit("/", 1)[1]
        self.assertEqual(self.guest.post(f"/comunidade/email/sair/{token}", data={"List-Unsubscribe": "One-Click"}).status_code, 204)
        with self.app.app_context():
            self.assertEqual(get_db().execute("SELECT mode FROM social_mail_prefs WHERE token=?", (token,)).fetchone()["mode"], "nunca")
        self.assertEqual(self.guest.get("/comunidade/email/sair/naoexiste1234567890").status_code, 404)

    def test_email_preferences_on_profile(self):
        html = self.page("ana", "/comunidade/perfil")
        self.assertIn("Avisos por e-mail", html)
        self.post("ana", "/comunidade/perfil", handle="ana", name="Ana Silva", email_mode="semanal", email_topics="oracao")
        with self.app.app_context():
            row = get_db().execute("SELECT mode, topics FROM social_mail_prefs WHERE user_id=2").fetchone()
        self.assertEqual((row["mode"], row["topics"]), ("semanal", "oracao"))

    def test_verse_share_button_on_home(self):
        html = self.page("ana", "/")
        self.assertIn("Na comunidade", html)
