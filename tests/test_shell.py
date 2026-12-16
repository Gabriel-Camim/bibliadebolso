"""Navegação nova (barra lateral, gaveta, abas) e página inicial em cartões."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from app import create_app
from reading_plans import PLANS

STATIC = Path(__file__).resolve().parent.parent / "static"


class ShellAndHome(TestCase):
    def setUp(self):
        folder = self.enterContext(TemporaryDirectory())
        self.app = create_app({"TESTING": True, "SECRET_KEY": "isolado", "DATABASE": Path(folder) / "t.db"})
        self.client = self.app.test_client()

    def test_menu_has_every_main_area_in_rail_and_drawer(self):
        html = self.client.get("/").get_data(as_text=True)
        for label in ("Início", "Bíblia", "Trilhas", "Estudo com IA", "Meu dia", "Praticar", "Oração", "Loja", "Sobre nós", "Ajude-nos"):
            self.assertGreaterEqual(html.count(f"<span>{label}</span>"), 2, label)   # barra lateral e gaveta
        self.assertIn('class="tabbar"', html)
        self.assertIn('class="a-search', html)
        self.assertNotIn("Biblioteca</span>", html)     # só para quem entrou

    def test_signed_in_menu_adds_library_and_logout(self):
        with self.app.app_context():
            from core import get_db
            db = get_db()
            with db:
                db.execute("INSERT INTO users(google_sub,email,name,phone_e164) VALUES('x','x@example.test','X','+5511987654321')")
            uid = db.execute("SELECT id FROM users WHERE google_sub='x'").fetchone()[0]
        with self.client.session_transaction() as session:
            session["user_id"] = uid
        html = self.client.get("/").get_data(as_text=True)
        self.assertIn("<span>Biblioteca</span>", html)
        self.assertIn("<span>Conquistas</span>", html)
        self.assertIn("<span>Sair da conta</span>", html)

    def test_home_keeps_the_shepherd_and_the_verse_tools(self):
        html = self.client.get("/").get_data(as_text=True)
        for needle in ('id="shepherd"', 'id="verse-text"', 'id="verse-reference"', 'id="draw"', 'id="study-link"',
                       'id="gift-link"', 'id="options-panel"', "Para hoje", "Trilhas de estudo"):
            self.assertIn(needle, html, needle)

    def test_every_trail_has_a_cover_image(self):
        for plan in PLANS.values():
            self.assertTrue((STATIC / plan.cover).is_file(), plan.slug)

    def test_preview_banner_only_when_enabled(self):
        self.assertNotIn("preview-bar", self.client.get("/").get_data(as_text=True))
        self.assertNotIn("X-Robots-Tag", self.client.get("/").headers)
        with TemporaryDirectory() as folder:
            app = create_app({"TESTING": True, "SECRET_KEY": "isolado", "DATABASE": Path(folder) / "p.db", "PREVIEW": True})
            reply = app.test_client().get("/")
            self.assertIn("preview-bar", reply.get_data(as_text=True))
            self.assertIn("noindex", reply.headers["X-Robots-Tag"])
            self.assertIn("Disallow: /\n", app.test_client().get("/robots.txt").get_data(as_text=True))

    def test_preview_mode_uses_a_throwaway_sqlite_with_the_store_catalog_and_no_customers(self):
        import os
        from unittest.mock import patch
        env = {"PREVIEW": "1", "DATABASE_BACKEND": "turso", "TURSO_DATABASE_URL": "libsql://producao.invalid",
               "TURSO_AUTH_TOKEN": "segredo-que-nao-deve-ser-usado", "SECRET_KEY": "isolado", "STRIPE_SECRET_KEY": "sk_live_nao_usar"}
        with patch.dict(os.environ, env):
            app = create_app({"TESTING": True})
            self.assertEqual(app.config["DATABASE_BACKEND"], "sqlite")        # nunca o banco de produção
            self.assertEqual(app.config["TURSO_DATABASE_URL"], "")
            self.assertIn("biblia-previa-", app.config["DATABASE"])             # pasta temporária própria
            client = app.test_client()
            with app.app_context():
                from core import get_db
                db = get_db()
                self.assertEqual(db.execute("SELECT COUNT(*) FROM users").fetchone()[0], 0)        # sem dados de clientes
                self.assertEqual(db.execute("SELECT COUNT(*) FROM shop_orders").fetchone()[0], 0)
                self.assertGreaterEqual(db.execute("SELECT COUNT(*) FROM shop_products WHERE active=1").fetchone()[0], 1)
                import billing
                self.assertEqual(billing._config("STRIPE_SECRET_KEY"), "")         # só pagamento de teste
            html = client.get("/loja").get_data(as_text=True)
            self.assertIn("preview-bar", html)
            self.assertIn("Bíblia NFC", html)                                      # mesmo catálogo da loja
            self.assertIn("noindex", client.get("/loja").headers["X-Robots-Tag"])

    def test_home_resumes_the_trail_where_the_reader_stopped(self):
        with self.app.app_context():
            from core import get_db
            db = get_db()
            with db:
                db.execute("INSERT INTO users(google_sub,email,name,phone_e164) VALUES('y','y@example.test','Y','+5511987654321')")
                uid = db.execute("SELECT id FROM users WHERE google_sub='y'").fetchone()[0]
                plan = PLANS["amar-de-verdade"]
                db.execute("INSERT INTO reading_plan_days(user_id,plan_slug,reading_key) VALUES(?,?,?)", (uid, plan.slug, plan.readings[0].key))
        with self.client.session_transaction() as session:
            session["user_id"] = uid
        html = self.client.get("/").get_data(as_text=True)
        self.assertIn("Continuar de onde parou", html)
        self.assertIn(f"{PLANS['amar-de-verdade'].title}", html)
        self.assertIn("Dia 2 de", html)
        self.assertIn("/dia/2", html.replace("?dia=2", "/dia/2")) if "dia=2" in html else self.assertIn("Dia 2", html)

    def test_visitor_gets_the_hidden_reading_shortcut_that_the_script_fills(self):
        html = self.client.get("/").get_data(as_text=True)
        self.assertIn("data-continue-read hidden", html)
        self.assertNotIn("Dia 2 de", html)

    def test_listen_button_knows_where_the_prerecorded_narration_lives(self):
        self.assertIn('data-narration=""', self.client.get("/").get_data(as_text=True))
        self.app.config["BIBLE_AUDIO_BASE_URL"] = "https://audio.exemplo.invalid/"
        html = self.client.get("/").get_data(as_text=True)
        self.assertIn('data-narration="https://audio.exemplo.invalid"', html)
        self.assertRegex(html, r'id="verse-text" data-book="[A-Z0-9]+" data-chapter="\d+" data-start="\d+"')

    def test_cookie_window_is_fixed_has_no_close_button_and_offers_customizing(self):
        html = self.client.get("/").get_data(as_text=True)
        box = html[html.index('id="cookie-box"'):html.index("</aside>", html.index('id="cookie-box"'))]
        self.assertIn('role="dialog"', box)
        for label in ("Só essenciais", "Aceitar preferências", "Personalizar", "Salvar escolha"):
            self.assertIn(label, box)
        self.assertNotIn("Fechar", box)
        self.assertNotIn("close", box.lower().replace("cookie-custom", ""))
        css = (STATIC / "shell.css").read_text(encoding="utf-8")
        self.assertIn(".cookie-box:not([hidden]) {position:fixed", css)

    def test_cookie_window_disappears_once_a_choice_is_made(self):
        with self.client.session_transaction() as session:
            session["_csrf"] = "t"
        self.client.post("/cookies", data={"choice": "essential", "csrf_token": "t"})
        html = self.client.get("/").get_data(as_text=True)
        self.assertRegex(html, r'id="cookie-box"[^>]*hidden')

    def test_background_pause_script_and_option(self):
        js = (STATIC / "sound.js").read_text(encoding="utf-8")
        self.assertIn('visibilityState === "hidden"', js)
        self.assertIn("toBackground", js)
        self.assertIn("Continuar tocando em segundo plano", js)
        self.assertIn("background: false", js)
        tools = (STATIC / "reader_tools.js").read_text(encoding="utf-8")
        self.assertIn('"biblia:background"', tools)

    def test_bible_focus_mode_button_and_styles(self):
        html = self.client.get("/biblia/JHN/3").get_data(as_text=True)
        self.assertIn("data-focus-toggle", html)
        self.assertIn('aria-pressed="false"', html)
        css = (STATIC / "shell.css").read_text(encoding="utf-8")
        self.assertIn("html.focus-reading", css)
        self.assertIn("prefers-reduced-motion", css)
        js = (STATIC / "bible_browser.js").read_text(encoding="utf-8")
        self.assertIn('event.key === "Escape"', js)
        self.assertIn("requestFullscreen", js)

    def test_bible_selection_bar_for_guests_and_verse_ids(self):
        html = self.client.get("/biblia/JHN/3?versiculo=16").get_data(as_text=True)
        self.assertIn("data-sel-bar", html)
        self.assertIn('data-logged="false"', html)
        for action in ("highlight", "note", "study", "listen", "image", "favorite"):
            self.assertIn(f'data-sel="{action}"', html)
        self.assertRegex(html, r'data-select-passage data-verse-id="\d+"')
        self.assertIn("selection_bar.js", html)
        js = (STATIC / "selection_bar.js").read_text(encoding="utf-8")
        self.assertIn("needLogin", js)
        self.assertTrue((STATIC / "verse_card.js").exists())
