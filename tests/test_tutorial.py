"""Verifica a abertura voluntária e a preferência de cada leitor."""
import sqlite3
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from app import create_app
from core import get_db
from tutorial import SEEN_COOKIE


class ReadingTutorial(TestCase):
    def setUp(self):
        directory = self.enterContext(TemporaryDirectory())
        self.database = Path(directory) / "perfil.sqlite3"
        # Versão anterior do cadastro. A migração precisa reconhecer esses
        # leitores mesmo quando chegarem sem um único cookie do navegador.
        with closing(sqlite3.connect(self.database)) as db:
            db.executescript("""CREATE TABLE users (
                id INTEGER PRIMARY KEY, google_sub TEXT NOT NULL UNIQUE,
                name TEXT NOT NULL, email TEXT NOT NULL, phone_e164 TEXT,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                disabled INTEGER NOT NULL DEFAULT 0, auth_provider TEXT NOT NULL DEFAULT 'google');
                INSERT INTO users(google_sub,name,email,phone_e164)
                    VALUES('antigo','Leitor','old@example.test','+12025550127');""")
        self.app = create_app(dict(TESTING=True, SECRET_KEY="teste-de-guia", DATABASE=self.database))
        self.client = self.app.test_client()

    def post(self, client, url, **data):
        with client.session_transaction() as state:
            token = state["_csrf"]
        return client.post(url, data={**data, "csrf_token": token}, headers={"Accept":"application/json"})

    def test_dismiss_and_replay_leave_verse_and_personal_data_untouched(self):
        page = self.client.get("/")
        self.assertNotIn(b'data-first=', page.data)
        self.assertIn(b'aria-label="Abrir tutorial"', page.data)
        with self.client.session_transaction() as state:
            verse = state["last_verse"]
            self.assertNotIn("tutorial_seen", state)
        self.assertEqual(self.client.post("/tutorial/visto").status_code, 400)
        self.assertTrue(self.post(self.client, "/tutorial/visto").json["ok"])
        self.assertIsNone(self.client.get_cookie(SEEN_COOKIE))
        with self.client.session_transaction() as state:
            self.assertEqual(state["last_verse"], verse)
        page = self.client.get("/biblia/GEN/1?versiculo=3")
        self.assertNotIn(b'data-first=', page.data)
        self.assertIn(b'data-replay-tutorial', page.data)
        self.assertIn(b'aria-current="location"', page.data)
        with self.app.app_context():
            self.assertEqual(get_db().execute("SELECT count(*) FROM study_turns").fetchone()[0], 0)

    def test_persistent_guest_choice_requires_optional_cookie_permission(self):
        self.client.get("/")
        self.post(self.client, "/cookies", choice="preferences")
        self.post(self.client, "/tutorial/visto")
        self.assertEqual(self.client.get_cookie(SEEN_COOKIE).value, "1")
        self.client.delete_cookie("session")
        self.assertNotIn(b'data-first=', self.client.get("/").data)
        self.post(self.client, "/cookies", choice="essential")
        self.assertIsNone(self.client.get_cookie(SEEN_COOKIE))

    def test_known_guest_and_payment_screen_do_not_trigger_first_tour(self):
        self.assertNotIn(b'data-first=', self.client.get("/assinatura").data)
        with self.client.session_transaction() as state:
            state["last_verse"] = 12
        self.assertNotIn(b'data-first=', self.client.get("/").data)

    def test_signed_profile_remembers_across_devices_after_first_tour(self):
        with self.client.session_transaction() as state:
            state["user_id"] = 1
        self.assertNotIn(b'data-first=', self.client.get("/").data)
        with self.app.app_context():
            db = get_db()
            with db:
                db.execute("""INSERT INTO users(google_sub,name,email,phone_e164)
                    VALUES('novo','Leitor','new@example.test','+12025550128')""")
        new_browser = self.app.test_client()
        with new_browser.session_transaction() as state:
            state["user_id"] = 2
        self.assertIn(b'aria-label="Abrir tutorial"', new_browser.get("/biblia/GEN/1").data)
        self.post(new_browser, "/tutorial/visto")
        other_device = self.app.test_client()
        with other_device.session_transaction() as state:
            state["user_id"] = 2
        seen = other_device.get("/").data
        self.assertNotIn(b'aria-label="Abrir tutorial"', seen)     # depois de visto, o "?" sai do topo
        self.assertIn(b'Rever tutorial</button>', seen)            # e o tutorial continua no menu


class TourBundle(TestCase):
    def setUp(self):
        directory = self.enterContext(TemporaryDirectory())
        self.app = create_app(dict(TESTING=True, SECRET_KEY="teste-de-guia", DATABASE=Path(directory) / "t.sqlite3", APP_DATA_DIR=directory))
        self.client = self.app.test_client()

    def test_page_ships_only_an_empty_dialog_and_lazy_loads_the_tour(self):
        html = self.client.get("/").get_data(as_text=True)
        self.assertIn('id="welcome-tour"', html)
        self.assertIn("data-script=", html)
        self.assertNotIn("tour.js\"></script>", html)               # o pacote só baixa quando abrem o tutorial
        self.assertIn("data-replay-tutorial", html)
        self.assertIn('class="mobile-tour"', html)                   # no celular pequeno o botão do topo some: o menu o substitui
        for name in ("tour.js", "tour.css"):
            self.assertEqual(self.client.get("/static/" + name).status_code, 200)

    def test_every_chapter_has_a_demo_and_the_dialog_keeps_its_endpoints(self):
        script = (Path(__file__).parent.parent / "static" / "tour.js").read_text(encoding="utf-8")
        self.assertEqual(script.count("mount(demo, c)"), 9)          # 8 etapas (com Trilhas e Oração) e a despedida
        self.assertEqual(script.count("kicker:"), 9)
        self.assertIn("const LAST = CHAPTERS.length - 1", script)   # nada mais depende de um número fixo de etapas
        for slug in ("paz-para-a-mente", "aprender-a-perdoar", "coragem-para-seguir"):   # trilhas reais, com capa
            self.assertIn(slug, script)
            self.assertTrue((Path(__file__).parent.parent / "static" / "capas" / f"{slug}.webp").is_file())
        self.assertIn("window.BibliaTour", script)
        self.assertIn('data-seen-url', self.client.get("/").get_data(as_text=True))


class PasswordToggle(TestCase):
    def test_script_and_styles_for_the_password_eye_ship_in_the_bundles(self):
        from pathlib import Path
        static = Path(__file__).resolve().parent.parent / "static"
        script = (static / "core.js").read_text(encoding="utf-8")
        self.assertIn('input[type="password"]', script)
        self.assertIn("Mostrar a senha", script)
        self.assertIn(".pw-toggle", (static / "core.css").read_text(encoding="utf-8"))
        self.assertIn(".pw-toggle", (static / "night-all.css").read_text(encoding="utf-8"))


class SoundAssets(TestCase):
    def test_every_track_listed_in_the_player_exists_and_the_menu_has_the_button(self):
        import re
        static = Path(__file__).resolve().parent.parent / "static"
        script = (static / "sound.js").read_text(encoding="utf-8")
        ids = re.findall(r'\{ id: "([a-z-]+)", name:', script)
        self.assertEqual(len(ids), 4)
        for track in ids:
            file = static / "audio" / f"{track}.m4a"
            self.assertTrue(file.is_file(), track)
            self.assertLess(file.stat().st_size, 1_200_000, "faixa pesada demais para baixar sob demanda")
        with TemporaryDirectory() as folder:
            app = create_app({"TESTING": True, "SECRET_KEY": "x" * 40, "DATABASE": Path(folder) / "s.sqlite3", "APP_DATA_DIR": folder})
            page = app.test_client().get("/entrar").get_data(as_text=True)
            self.assertEqual(page.count("data-sound-open"), 1)      # o botão de sons fica no menu (Ajustes)
            self.assertIn("sound.js", page)
            self.assertNotIn("amanhecer.m4a", page)     # nenhuma trilha é pedida antes de a pessoa ligar a música (o script do head só pede se já estiver ligada)
            self.assertIn("/static/audio/", script)


class AudioControl(TestCase):
    """Controle único das vozes: a música segue, os sons de botão tocam por cima, a voz abaixa a música."""
    static = Path(__file__).resolve().parent.parent / "static"

    def test_every_voice_player_joins_the_single_controller(self):
        for name, uses in {"reader_tools.js": 1, "ai_context.js": 2, "study_voice.js": 2, "narrator.js": 1, "journey.js": 2}.items():
            script = (self.static / name).read_text(encoding="utf-8")
            self.assertGreaterEqual(script.count("window.BibliaVoice("), uses, name)
        for name in ("reader_tools.js", "ai_context.js", "journey.js"):      # a voz do aparelho também cala as outras
            self.assertIn("window.BibliaVoice.hush()", (self.static / name).read_text(encoding="utf-8"), name)
        core = (self.static / "core.js").read_text(encoding="utf-8")
        self.assertIn("window.BibliaVoice = register", core)
        self.assertIn("return window.BibliaVoice(audio, onEnd)", core)

    def test_music_ducks_for_voices_and_has_the_screen_off_option(self):
        sound = (self.static / "sound.js").read_text(encoding="utf-8")
        self.assertIn('window.addEventListener("biblia:voice"', sound)
        self.assertNotIn('document.addEventListener("play"', sound)   # só via o controle: áudio fora da página não avisava
        self.assertIn('data-sw="background"', sound)
        self.assertIn("Continuar com a tela apagada", sound)
        self.assertIn("Continuar", (self.static / "narrator.js").read_text(encoding="utf-8"))

    def test_controller_behaviour_in_a_fake_browser(self):
        import json
        import shutil
        import subprocess
        node = shutil.which("node")
        if not node:
            self.skipTest("node não instalado")
        harness = Path(__file__).resolve().parent / "js" / "controle_de_audio.js"
        out = json.loads(subprocess.run([node, str(harness), str(self.static / "site.js")],
                                        capture_output=True, text=True, check=True, timeout=30).stdout)
        self.assertEqual(out["primeira"], {"falando": 1, "cancelouAparelho": 1})
        self.assertEqual(out["segunda"], {"ouvirParou": True, "parados": ["ouvir"], "falando": 1})
        self.assertEqual(out["fim"], {"falando": 0})
        self.assertEqual(out["abaEscondida"], {"narracaoPausada": True, "falando": 0})
        self.assertEqual(out["telaApagada"], {"narracaoSegue": True})
        self.assertEqual(out["comecouEscondida"], {"parou": True, "avisou": True, "falando": 0})
        self.assertEqual(out["registro"], 1)              # só a narração, que é reaproveitada
        self.assertNotIn(0, out["volumes"][:3])        # trocar de voz não devolve a música ao volume cheio no meio
