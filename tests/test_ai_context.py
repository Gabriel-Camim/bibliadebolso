"""Contexto por versículo, voz (TTS/STT) e regras do modo de voz do chat."""
import io
import sqlite3
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import ai_context
import corpus
import study
from app import create_app
from core import get_db


class FakeResponse:
    def __init__(self, status=200, content=b"ID3audio", body=None):
        self.status_code, self.content, self._body = status, content, body or {}

    def json(self):
        return self._body


class AiContextTest(TestCase):
    def setUp(self):
        directory = Path(self.enterContext(TemporaryDirectory()))
        context_file = directory / "contexto.sqlite3"
        db = sqlite3.connect(context_file)
        db.execute("CREATE TABLE contexto(verse_id INTEGER PRIMARY KEY,titulo TEXT,contexto TEXT,significado TEXT,aplicacao TEXT,reflexao TEXT,model TEXT,created INTEGER)")
        db.execute("INSERT INTO contexto VALUES(1,'O começo','Contexto A.','Significado B.','Aplicação C.','Reflexão D?','t',0)")
        db.commit(); db.close()
        self.enterContext(patch.object(ai_context, "CONTEXT_FILE", context_file))
        self.app = create_app(dict(TESTING=True, SECRET_KEY="somente-no-teste", DATABASE=directory / "t.sqlite3",
                                   APP_DATA_DIR=str(directory), OPENAI_API_KEY="sk-teste",
                                   ELEVENLABS_API_KEY="xi-teste", OWNER_GOOGLE_SUB="a"))
        with self.app.app_context():
            database = get_db()
            with database:
                database.execute("INSERT INTO users(google_sub,email,name,phone_e164) VALUES('a','a@example.invalid','A','+5511987654321')")
        self.client = self.app.test_client()
        with self.client.session_transaction() as s:
            s["user_id"] = 1
            s["_csrf"] = "tok"
        self.guest = self.app.test_client()
        with self.guest.session_transaction() as s:
            s["_csrf"] = "gtok"
        ai_context._hits.clear()

    def test_stored_context_and_fallback(self):
        data = self.guest.get("/api/contexto/1").get_json()
        self.assertTrue(data["ai"])
        self.assertEqual(data["titulo"], "O começo")
        other = self.guest.get("/api/contexto/2").get_json()
        self.assertFalse(other["ai"])
        self.assertIn("Gênesis", other["contexto"])
        self.assertEqual(self.guest.get("/api/contexto/999999999").status_code, 404)

    def test_every_book_has_intro(self):
        self.assertEqual([c for c in corpus.BOOKS if c not in ai_context.BOOK_INTRO], [])

    def test_speak_caches_audio_and_hides_key(self):
        with patch("ai_context.requests.post", return_value=FakeResponse()) as post:
            first = self.client.post("/api/voz/falar", json={"verse_id": 1}, headers={"X-CSRF-Token": "tok"})
            second = self.client.post("/api/voz/falar", json={"verse_id": 1}, headers={"X-CSRF-Token": "tok"})
        self.assertEqual(first.status_code, 200)
        self.assertEqual(first.mimetype, "audio/mpeg")
        self.assertEqual(second.headers["X-Voice-Cache"], "hit")
        self.assertEqual(post.call_count, 1)
        sent = post.call_args.kwargs["json"]
        self.assertIn("Contexto A.", sent["text"])        # texto montado no servidor
        self.assertEqual(sent["model_id"], "eleven_v4_turbo")
        self.assertIn("api.elevenlabs.io", post.call_args.args[0])
        self.assertNotIn("xi-teste", first.get_data(as_text=True))

    def test_visitor_hears_only_recorded_verse_audio(self):
        with patch("ai_context.requests.post", side_effect=AssertionError("visitante não gera voz")):
            denied = self.guest.post("/api/voz/falar", json={"verse_id": 1}, headers={"X-CSRF-Token": "gtok"})
            streamed = self.guest.get("/api/voz/fluxo?verse=1")
        self.assertEqual((denied.status_code, streamed.status_code), (401, 401))
        self.assertIn("Entre na sua conta", denied.get_json()["message"])
        with patch("ai_context.requests.post", return_value=FakeResponse()):
            self.assertEqual(self.client.post("/api/voz/falar", json={"verse_id": 1}, headers={"X-CSRF-Token": "tok"}).status_code, 200)
        with patch("ai_context.requests.post", side_effect=AssertionError("visitante não gera voz")):
            recorded = self.guest.post("/api/voz/falar", json={"verse_id": 1}, headers={"X-CSRF-Token": "gtok"})
        self.assertEqual((recorded.status_code, recorded.headers["X-Voice-Cache"]), (200, "hit"))

    def test_free_account_hears_only_recorded_audio(self):
        with self.app.app_context():
            database = get_db()
            with database:
                database.execute("INSERT INTO users(google_sub,email,name,phone_e164) VALUES('b','b@example.invalid','B','+5511987654322')")
        free = self.app.test_client()
        with free.session_transaction() as s:
            s["user_id"] = 2
            s["_csrf"] = "ftok"
        with patch("ai_context.requests.post", side_effect=AssertionError("conta grátis não gera voz")):
            denied = free.post("/api/voz/falar", json={"verse_id": 1}, headers={"X-CSRF-Token": "ftok"})
            streamed = free.get("/api/voz/fluxo?verse=1")
        self.assertEqual((denied.status_code, streamed.status_code), (402, 402))
        self.assertIn("plano", denied.get_json()["message"])
        with patch("ai_context.requests.post", return_value=FakeResponse()):
            self.assertEqual(self.client.post("/api/voz/falar", json={"verse_id": 1}, headers={"X-CSRF-Token": "tok"}).status_code, 200)
        with patch("ai_context.requests.post", side_effect=AssertionError("conta grátis não gera voz")):
            recorded = free.post("/api/voz/falar", json={"verse_id": 1}, headers={"X-CSRF-Token": "ftok"})
        self.assertEqual((recorded.status_code, recorded.headers["X-Voice-Cache"]), (200, "hit"))

    def test_speak_needs_csrf_and_known_verse_and_degrades(self):
        self.assertEqual(self.guest.post("/api/voz/falar", json={"verse_id": 1}).status_code, 400)
        self.assertEqual(self.guest.post("/api/voz/falar", json={"verse_id": 5**20}, headers={"X-CSRF-Token": "gtok"}).status_code, 404)
        with patch("ai_context.requests.post", return_value=FakeResponse(status=500)):
            self.assertEqual(self.client.post("/api/voz/falar", json={"verse_id": 2}, headers={"X-CSRF-Token": "tok"}).status_code, 503)

    def test_speak_rate_limit(self):
        with patch("ai_context.requests.post", return_value=FakeResponse()):
            codes = [self.client.post("/api/voz/falar", json={"verse_id": i}, headers={"X-CSRF-Token": "tok"}).status_code for i in range(1, 15)]
        self.assertIn(429, codes)
        self.assertEqual(codes[0], 200)

    def test_transcribe_requires_login_and_consent(self):
        data = {"audio": (io.BytesIO(b"x" * 100), "fala.webm")}
        self.assertIn(self.guest.post("/api/voz/transcrever", data=data, headers={"X-CSRF-Token": "gtok"}).status_code, (302, 401))
        denied = self.client.post("/api/voz/transcrever", data={"audio": (io.BytesIO(b"x" * 100), "fala.webm")}, headers={"X-CSRF-Token": "tok"})
        self.assertEqual(denied.status_code, 403)
        with self.app.app_context():
            database = get_db()
            with database:
                database.execute("INSERT INTO study_consents(user_id,version) VALUES(1,?)", (study.CONSENT_VERSION,))
        reply = FakeResponse(body={"text": "  O que significa João 3:16?  "})
        with patch("ai_context.requests.post", return_value=reply) as post:
            ok = self.client.post("/api/voz/transcrever", data={"audio": (io.BytesIO(b"x" * 100), "fala.webm", "audio/webm")},
                                  headers={"X-CSRF-Token": "tok"})
        self.assertEqual(ok.get_json(), {"text": "O que significa João 3:16?"})
        self.assertEqual(post.call_args.kwargs["data"]["language"], "pt")

    def test_voice_mode_prompt_and_stored_default(self):
        self.assertIn("MODO VOZ", study.VOICE_RULES)
        self.assertIn("188", study.GROUNDING)
        with self.app.app_context():
            row = get_db().execute("SELECT system_message FROM study_config WHERE id=1").fetchone()
            self.assertEqual(row[0], study.DEFAULT_PROMPT)

    def test_clean_markdown_for_speech(self):
        text = ai_context.clean_markdown("## Título\n**Importante** (João 3:16) e `código`")
        self.assertNotIn("#", text)
        self.assertNotIn("*", text)
        self.assertIn("João 3:16", text)


class SeoTest(AiContextTest):
    def test_robots_sitemap_and_offline(self):
        robots = self.guest.get("/robots.txt").get_data(as_text=True)
        self.assertIn("Disallow: /ademir", robots)
        self.assertIn("Sitemap:", robots)
        sitemap = self.guest.get("/sitemap.xml").get_data(as_text=True)
        self.assertIn("/trilhas/paz-para-a-mente", sitemap)
        self.assertIn("/loja", sitemap)
        self.assertNotIn("/ademir", sitemap)
        worker = self.guest.get("/sw.js")
        self.assertIn(worker.headers["Cache-Control"], ("no-cache", "no-store"))
        self.assertIn("/offline", worker.get_data(as_text=True))
        self.assertEqual(self.guest.get("/offline").status_code, 200)

    def test_sitemap_lists_every_chapter_and_only_final_addresses(self):
        import re
        sitemap = self.guest.get("/sitemap.xml").get_data(as_text=True)
        paths = re.findall(r"<loc>https?://[^/<]+(/[^<]*)</loc>", sitemap)
        self.assertIn("/biblia/GEN/1", paths)
        self.assertIn("/biblia/REV/22", paths)
        self.assertIn("/humor/ansioso", paths)
        self.assertNotIn("/biblia", paths)          # só redireciona para Gênesis 1
        self.assertEqual(len(paths), len(set(paths)))
        for path in [p for p in paths if not p.startswith("/biblia/")] + ["/biblia/GEN/1", "/biblia/PSA/23"]:
            self.assertEqual(self.guest.get(path).status_code, 200, path)

    def test_each_chapter_has_its_own_description(self):
        import re
        def description(path):
            page = self.guest.get(path).get_data(as_text=True)
            return re.search(r'name="description" content="([^"]*)"', page).group(1)
        genesis, psalm = description("/biblia/GEN/1"), description("/biblia/PSA/23")
        self.assertIn("Gênesis 1", genesis)
        self.assertIn("No princípio", genesis)
        self.assertIn("Salmos 23", psalm)
        self.assertNotEqual(genesis, psalm)
        self.assertLess(len(genesis), 200)
        self.assertIn("João 3:16", description("/biblia/JHN/3?versiculo=16"))

    def test_each_public_page_has_its_own_description(self):
        import re
        sitemap = self.guest.get("/sitemap.xml").get_data(as_text=True)
        paths = [p for p in re.findall(r"<loc>https?://[^/<]+(/[^<]*)</loc>", sitemap)
                 if not p.startswith("/biblia/")]
        owners = {}
        for path in paths:
            page = self.guest.get(path).get_data(as_text=True)
            text = re.search(r'name="description" content="([^"]*)"', page).group(1)
            self.assertLess(len(text), 200, path)
            self.assertNotIn(text, owners, f"{path} repete a descrição de {owners.get(text)}")
            owners[text] = path

    def test_pages_have_a_main_title_and_working_aria_references(self):
        import re
        sitemap = self.guest.get("/sitemap.xml").get_data(as_text=True)
        paths = [p for p in re.findall(r"<loc>https?://[^/<]+(/[^<]*)</loc>", sitemap)
                 if not p.startswith("/biblia/")] + ["/biblia/GEN/1"]
        pages = [(self.guest, p) for p in paths] + [(self.client, p) for p in ("/hoje", "/jornada", "/biblia/GEN/1")]
        for client, path in pages:
            page = client.get(path).get_data(as_text=True)
            self.assertEqual(len(re.findall(r"<h1\b", page)), 1, path)
            ids = set(re.findall(r'\bid="([^"]+)"', page))
            for refs in re.findall(r'aria-(?:labelledby|describedby|controls)="([^"]+)"', page):
                for ref in refs.split():
                    self.assertIn(ref, ids, f"{path} aponta para #{ref}, que não existe")

    def test_study_note_is_announced_once_when_ready(self):
        page = self.guest.get("/hoje").get_data(as_text=True)
        self.assertIn('aria-live="polite" aria-busy="true"', page)
        script = self.guest.get("/static/ai_context.js").get_data(as_text=True)
        self.assertEqual(script.count('setAttribute("aria-busy", "false")'), 3)
        self.assertNotIn('data-aic-thinking role="status"', script)
