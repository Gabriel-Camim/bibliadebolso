"""Testes do caminho real do chaveiro ao estudo. Usam uma sessão e um banco descartáveis."""
import hashlib
import os
import sqlite3
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from app import create_app, serve_site


class ReaderFlow(TestCase):
    def setUp(self):
        # Usamos o mesmo acervo bíblico da instalação. Apenas o banco de usuários,
        # preferências e métricas é substituído, para que os testes sejam isolados.
        folder = self.enterContext(TemporaryDirectory())
        self.database = Path(folder) / "site.db"
        self.app = create_app(dict(TESTING=True, SECRET_KEY="chave-do-teste", DATABASE=self.database))
        self.client = self.app.test_client()

    def test_render_without_database_credentials_stops_before_creating_private_files(self):
        # Um deploy com variável faltando precisa falhar visivelmente. Aceitar o
        # primeiro cadastro no disco temporário faria o leitor perdê-lo ao reiniciar.
        private = self.database.parent / "sem-disco"
        with patch.dict(os.environ, {"RENDER":"true", "APP_DATA_DIR":str(private),
                                    "SECRET_KEY":"teste", "DATABASE_BACKEND":"",
                                    "TURSO_DATABASE_URL":"", "TURSO_AUTH_TOKEN":""}):
            with self.assertRaisesRegex(RuntimeError, "TURSO_DATABASE_URL"):
                create_app()
        self.assertFalse(private.exists())

    def test_health_probe_keeps_visit_metrics_and_cookie_untouched(self):
        response = self.client.get("/saude")
        self.assertEqual((response.status_code, response.get_data(as_text=True)), (200, "ok"))
        self.assertNotIn("Set-Cookie", response.headers)
        with closing(sqlite3.connect(self.database)) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM daily_metrics").fetchone()[0], 0)

    def test_render_replaces_development_origins_and_preserves_the_domain(self):
        assigned = "https://leitor-de-teste.onrender.com"
        with patch.dict(os.environ, {"RENDER":"true", "RENDER_EXTERNAL_URL":assigned}):
            for source in ("http://127.0.0.1:5050", "http://localhost", "http://[::1]:8000",
                           "https://bibliadebolso.com"):
                with self.subTest(source=source):
                    app = create_app(dict(TESTING=True, SECRET_KEY="teste", DATABASE=self.database,
                                          PUBLIC_BASE_URL=source))
                    expected = source if source == "https://bibliadebolso.com" else assigned
                    self.assertEqual(app.config["PUBLIC_BASE_URL"], expected)
                    self.assertTrue(app.config["SESSION_COOKIE_SECURE"])

    def test_render_refuses_sqlite_on_ephemeral_disk_before_writing(self):
        empty = self.database.parent / "temporario"
        with patch.dict(os.environ, {"RENDER":"true", "DATABASE_BACKEND":"sqlite", "APP_DATA_DIR":str(empty)}):
            with self.assertRaisesRegex(RuntimeError, "DATABASE_BACKEND=turso"):
                create_app()
        self.assertFalse(empty.exists())

    def test_waitress_receives_the_render_port_and_the_correct_local_default(self):
        # Substituímos apenas o servidor para conferir os argumentos reais
        # da entrada python app.py sem abrir portas nos testes.
        with patch("app.create_app", return_value=self.app), patch("app.warm_up"), patch("waitress.serve") as serve, patch("builtins.print"):
            with patch.dict(os.environ, {"RENDER":"true", "PORT":"12000", "BIND_HOST":"127.0.0.1"}):
                serve_site()
                serve.assert_called_with(self.app, host="0.0.0.0", port=12000, threads=16, connection_limit=200,
                                         channel_timeout=60, cleanup_interval=10)
            with patch.dict(os.environ, {"RENDER":"", "PORT":"", "BIND_HOST":""}):
                serve_site()
                serve.assert_called_with(self.app, host="127.0.0.1", port=5050, threads=16, connection_limit=200,
                                         channel_timeout=60, cleanup_interval=10)

    def test_refresh_button_and_study_keep_the_current_reference(self):
        first = self.client.get("/")
        self.assertEqual(first.status_code, 200)
        self.assertIn("bibliadebolso.com", first.get_data(as_text=True))
        with self.client.session_transaction() as saved:
            initial = saved["last_verse"]
        self.client.get("/")
        with self.client.session_transaction() as saved:
            second = saved["last_verse"]
            token = saved["_csrf"]
        self.assertNotEqual(initial, second)
        # O servidor sorteia somente após receber um token correspondente à sessão.
        self.assertEqual(self.client.post("/leitor/novo").status_code, 400)
        generated = self.client.post("/leitor/novo", headers={"X-CSRF-Token":token})
        self.assertEqual(generated.status_code, 200)
        with self.client.session_transaction() as saved:
            third = saved["last_verse"]
        self.assertNotEqual(second, third)
        self.assertEqual(generated.json["study_url"], f"/estudar/{third}")
        # O "Criar cartão" da página inicial acompanha o versículo sorteado.
        self.assertEqual(generated.json["card_url"], f"/cartao/{third}")
        landing = self.client.get(generated.json["study_url"], follow_redirects=True)
        self.assertEqual(landing.status_code, 200)
        self.assertEqual(landing.request.path, "/entrar")
        self.assertEqual(landing.request.args["next"], f"/estudar/{third}")
        db = sqlite3.connect(self.database)
        try:
            self.assertEqual(db.execute("SELECT sum(visits), sum(verses) FROM daily_metrics").fetchone(), (2, 3))
        finally:
            db.close()

    def test_cookie_choice_can_be_changed_without_login(self):
        self.client.get("/")
        with self.client.session_transaction() as saved:
            token = saved["_csrf"]
        for choice in ("preferences", "essential"):
            reply = self.client.post("/cookies", data={"choice":choice, "csrf_token":token},
                                     headers={"Accept":"application/json"})
            self.assertEqual(reply.json, {"choice":choice})
        self.assertEqual(self.client.get("/privacidade").status_code, 200)

    def test_cookie_choice_is_remembered_after_the_browser_closes(self):
        self.client.get("/")
        with self.client.session_transaction() as saved:
            token = saved["_csrf"]
        reply = self.client.post("/cookies", data={"choice": "essential", "csrf_token": token, "back": "/ler?x=1"})
        self.assertEqual(reply.status_code, 302)
        self.assertTrue(reply.headers["Location"].endswith("/ler?x=1"))
        cookie = self.client.get_cookie("biblia_cookies")
        self.assertEqual(cookie.value, "essential")
        # Outro endereço nunca vira destino.
        outside = self.client.post("/cookies", data={"choice": "essential", "csrf_token": token, "back": "//exemplo.invalid"})
        self.assertFalse(outside.headers["Location"].startswith("//"))
        # Navegador reaberto: a sessão some, a escolha fica e o aviso não volta.
        later = self.app.test_client()
        later.set_cookie("biblia_cookies", "essential")
        page = later.get("/").get_data(as_text=True)
        self.assertRegex(page, r'id="cookie-box"[^>]*hidden')

    def test_published_assets_can_be_cached_while_readings_remain_fresh(self):
        with patch.dict(os.environ, {"RENDER_GIT_COMMIT": "aa1234567890123456789"}):
            app = create_app(dict(TESTING=True, DATABASE=self.database, SECRET_KEY="teste"))
        client = app.test_client()
        page = client.get("/")
        static = Path(app.static_folder)
        # A impressão é a do CSS como ele é servido: com o endereço completo das fontes e imagens que cita.
        self.assertTrue((static / "core.css").is_file())
        stamp = hashlib.sha256(client.get("/static/core.css").get_data()).hexdigest()[:12]
        # Cada arquivo leva a impressão do próprio conteúdo, não a da publicação: o que não mudou continua no cache.
        self.assertIn(f"core.css?v={stamp}", page.get_data(as_text=True))
        self.assertNotIn("core.css?v=aa1234567890", page.get_data(as_text=True))
        self.assertEqual(page.headers["Cache-Control"], "private, no-cache")
        with client.get(f"/static/core.css?v={stamp}") as css:
            self.assertIn("immutable", css.headers["Cache-Control"])
            self.assertNotIn("Set-Cookie", css.headers)
        # Um endereço com outra versão (página antiga) não fica guardado para sempre.
        with client.get("/static/core.css?v=aa1234567890") as css:
            self.assertNotIn("immutable", css.headers.get("Cache-Control", ""))
        # Outra publicação com os mesmos arquivos mantém os mesmos endereços.
        with patch.dict(os.environ, {"RENDER_GIT_COMMIT": "bb9876543210987654321"}):
            again = create_app(dict(TESTING=True, DATABASE=self.database, SECRET_KEY="teste"))
        self.assertIn(f"core.css?v={stamp}", again.test_client().get("/").get_data(as_text=True))
        # Um caminho que sai de static/ não é lido para calcular a versão.
        with app.test_request_context():
            from flask import url_for
            self.assertIn("v=aa1234567890", url_for("static", filename="../app.py"))

    def test_public_draw_has_navigation_but_no_favorite(self):
        """A página pública e o botão de novo sorteio obedecem à mesma regra."""
        self.assertEqual(self.client.head("/").status_code, 200)
        html = self.client.get("/").get_data(as_text=True)
        self.assertIn("Ler no capítulo", html)
        self.assertNotIn("Favoritar", html)
        self.assertNotIn("favorite-receipt", html)
        with self.client.session_transaction() as saved:
            csrf = saved["_csrf"]
        drawn = self.client.post("/leitor/novo", headers={"X-CSRF-Token": csrf}).json
        self.assertIsNone(drawn["draw_token"])
        chapter = self.client.get(drawn["bible_url"], follow_redirects=True)
        self.assertIn(drawn["reference"], chapter.get_data(as_text=True))
        with closing(sqlite3.connect(self.database)) as db:
            self.assertEqual(db.execute("SELECT sum(visits),sum(verses) FROM daily_metrics").fetchone(), (1, 2))


class CardLinkOnReader(TestCase):
    """A página inicial oferece o criador de cartões para o versículo à vista, como a aba Hoje."""

    def setUp(self):
        folder = self.enterContext(TemporaryDirectory())
        self.app = create_app(dict(TESTING=True, SECRET_KEY="chave-do-teste", DATABASE=Path(folder) / "site.db"))
        self.client = self.app.test_client()

    def test_home_links_the_card_maker_for_the_verse_shown(self):
        page = self.client.get("/").get_data(as_text=True)
        with self.client.session_transaction() as saved:
            verse_id = saved["last_verse"]
        self.assertIn(f'id="card-link" href="/cartao/{verse_id}"', page)
        self.assertIn("Criar cartão", page)
        self.assertEqual(self.client.get(f"/cartao/{verse_id}").status_code, 200)

    def test_draw_script_updates_the_card_link(self):
        script = Path(self.app.root_path, "static", "site.js").read_text(encoding="utf-8")
        self.assertIn('querySelector("#card-link")', script)
        self.assertIn("verse.card_url", script)
