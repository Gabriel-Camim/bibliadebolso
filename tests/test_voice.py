"""Voz: texto falado, ElevenLabs como única voz do servidor, texto assinado e tela de teste do painel."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import ai_context
import telemetry
import voice
from app import create_app
from core import get_db


class Reply:
    def __init__(self, status=200, content=b"ID3audio", body=None):
        self.status_code, self.content, self._body = status, content, body or {}

    def json(self):
        return self._body


class SpeakableTest(TestCase):
    def test_references_are_spoken_not_spelled(self):
        self.assertEqual(voice.speakable("Gênesis 1:1"), "Gênesis capítulo 1, versículo 1")
        self.assertEqual(voice.speakable("1 Coríntios 13:4-7"), "Primeira Coríntios capítulo 13, versículos 4 a 7")
        self.assertEqual(voice.speakable("2 Reis 13:15"), "Segundo Reis capítulo 13, versículo 15")
        self.assertEqual(voice.speakable("Ele disse — vá."), "Ele disse, vá.")


class StreamReply(Reply):
    def __init__(self, parts, status=200):
        super().__init__(status=status, content=b"".join(parts))
        self.parts = parts

    def iter_content(self, chunk_size=1):
        yield from self.parts

    def close(self):
        pass


class VoiceTest(TestCase):
    def build(self, **config):
        directory = Path(self.enterContext(TemporaryDirectory()))
        app = create_app(dict(TESTING=True, SECRET_KEY="somente-no-teste", DATABASE=directory / "t.sqlite3",
                              APP_DATA_DIR=str(directory), OWNER_GOOGLE_SUB="dono", **config))
        with app.app_context():
            db = get_db()
            with db:
                db.execute("INSERT INTO users(google_sub,email,name,phone_e164) VALUES('dono','dono@example.invalid','Dono','+5511987654321')")
        return app

    def member(self, app):
        """Cliente com conta (o dono, id 1): só quem tem conta gera voz nova."""
        client = app.test_client()
        with client.session_transaction() as s:
            s["user_id"] = 1
            s["_csrf"] = "gtok"
        return client

    def setUp(self):
        for var in ("ELEVENLABS_API_KEY", "OPENAI_API_KEY", "R2_ACCOUNT_ID", "R2_TTS_BUCKET", "R2_BUCKET"):
            self.enterContext(patch.dict("os.environ", {var: ""}))

    def test_elevenlabs_is_primary_when_keyed_and_cached(self):
        app = self.build(OPENAI_API_KEY="sk-a", ELEVENLABS_API_KEY="xi-b")
        with app.app_context(), patch("voice.requests.post", return_value=Reply()) as post:
            audio, cached, model = voice.synthesize("Salmos 23:1")
            again = voice.synthesize("Salmos 23:1")
        self.assertEqual((audio, cached, model), (b"ID3audio", False, "eleven_v4_turbo"))
        self.assertTrue(again[1])
        self.assertEqual(post.call_count, 1)
        url = post.call_args.args[0]
        self.assertIn("api.elevenlabs.io/v1/text-to-speech/", url)
        self.assertEqual(post.call_args.kwargs["headers"]["xi-api-key"], "xi-b")
        self.assertIn("capítulo 23", post.call_args.kwargs["json"]["text"])
        self.assertIn("speed", post.call_args.kwargs["json"]["voice_settings"])

    def test_model_falls_back_and_openai_is_never_used(self):
        app = self.build(OPENAI_API_KEY="sk-a", ELEVENLABS_API_KEY="xi-b")
        with app.app_context(), patch("voice.requests.post", side_effect=[Reply(status=422), Reply()]) as post:
            _, _, model = voice.synthesize("Olá")
        self.assertEqual(model, "eleven_flash_v2_5")
        self.assertEqual(post.call_count, 2)
        with app.app_context(), patch("voice.requests.post", side_effect=[Reply(status=401), Reply()]) as post, \
                self.assertRaises(RuntimeError):
            voice.synthesize("Outro texto")
        self.assertEqual(post.call_count, 1)                # chave recusada: desiste, sem cair na OpenAI
        self.assertIn("api.elevenlabs.io", post.call_args.args[0])

    def test_openai_key_alone_gives_no_voice(self):
        app = self.build(OPENAI_API_KEY="sk-a")         # a OpenAI desliga a leitura em voz alta em 6/jan/2027
        with app.app_context(), patch("voice.requests.post", return_value=Reply()) as post, self.assertRaises(RuntimeError):
            voice.synthesize("Texto")
        self.assertEqual(post.call_count, 0)
        with app.app_context():
            self.assertFalse(voice.available())
        app = self.build()
        with app.app_context(), self.assertRaises(RuntimeError):
            voice.synthesize("Texto")

    def test_signed_text_endpoint(self):
        app = self.build(ELEVENLABS_API_KEY="xi-b")
        guest = self.member(app)
        with app.test_request_context():
            token = voice.speech_token("Pelo texto assinado.")
        with patch("voice.requests.post", return_value=Reply()) as post:
            ok = guest.post("/api/voz/texto", json={"token": token}, headers={"X-CSRF-Token": "gtok"})
            forged = guest.post("/api/voz/texto", json={"token": token + "x"}, headers={"X-CSRF-Token": "gtok"})
            free = guest.post("/api/voz/texto", json={"token": "texto livre"}, headers={"X-CSRF-Token": "gtok"})
        self.assertEqual((ok.status_code, ok.mimetype), (200, "audio/mpeg"))
        self.assertEqual((forged.status_code, free.status_code), (400, 400))
        self.assertEqual(post.call_count, 1)

    def test_visitor_only_hears_audio_already_recorded(self):
        app = self.build(ELEVENLABS_API_KEY="xi-b")
        visitor = app.test_client()
        with visitor.session_transaction() as s:
            s["_csrf"] = "gtok"
        with app.test_request_context():
            token = voice.speech_token("Ainda não gravado.")
        with patch("voice.requests.post", side_effect=AssertionError("visitante não gera voz")):
            streamed = visitor.get("/api/voz/fluxo", query_string={"t": token})
            whole = visitor.post("/api/voz/texto", json={"token": token}, headers={"X-CSRF-Token": "gtok"})
        self.assertEqual((streamed.status_code, whole.status_code), (401, 401))
        self.assertTrue(streamed.get_json()["login"])
        # Depois que alguém com conta ouviu, o áudio está gravado e o visitante ouve de graça.
        with patch("voice.requests.post", return_value=StreamReply([b"ID3", b"gravado"])):
            self.member(app).get("/api/voz/fluxo", query_string={"t": token}).get_data()
        with patch("voice.requests.post", side_effect=AssertionError("visitante não gera voz")):
            again = visitor.get("/api/voz/fluxo", query_string={"t": token})
            again_whole = visitor.post("/api/voz/texto", json={"token": token}, headers={"X-CSRF-Token": "gtok"})
        self.assertEqual((again.status_code, again.headers["X-Voice-Cache"]), (200, "hit"))
        self.assertEqual(again.get_data(), b"ID3gravado")
        self.assertEqual((again_whole.status_code, again_whole.get_data()), (200, b"ID3gravado"))

    def test_split_for_stream_starts_short_and_keeps_sentences(self):
        text = "Primeira frase curta. " + "Outra frase um pouco maior para encher a fatia. " * 12
        chunks = voice.split_for_stream(text)
        self.assertLessEqual(len(chunks[0]), voice.FIRST_CHUNK + 60)
        self.assertGreater(len(chunks), 1)
        self.assertEqual(" ".join(chunks).split(), text.split())
        self.assertEqual(voice.split_for_stream("Curto."), ["Curto."])

    def test_stream_endpoint_sends_first_bytes_caches_and_logs_after(self):
        app = self.build(OPENAI_API_KEY="sk-a", ELEVENLABS_API_KEY="xi-b")
        guest = self.member(app)
        with app.test_request_context():
            token = voice.speech_token("Primeira frase. " + "Mais uma frase de bom tamanho para dividir o áudio em fatias. " * 8)
        calls = []

        def fake_post(url, **kwargs):
            calls.append(kwargs["json"]["text"])
            return StreamReply([b"ID3", b"-" + str(len(calls)).encode()])
        with patch("voice.requests.post", side_effect=fake_post), patch("voice.SPLIT_STREAM", True):
            first = guest.get("/api/voz/fluxo", query_string={"t": token})
            body = first.get_data()
            again = guest.get("/api/voz/fluxo", query_string={"t": token})
            bad = guest.get("/api/voz/fluxo", query_string={"t": token + "x"})
        self.assertEqual((first.status_code, first.mimetype, first.headers["X-Voice-Cache"]), (200, "audio/mpeg", "miss"))
        self.assertTrue(body.startswith(b"ID3"))
        self.assertGreater(len(calls), 1)                 # primeira fatia + as demais em paralelo
        self.assertEqual(again.headers["X-Voice-Cache"], "hit")
        self.assertEqual(again.get_data(), body)
        self.assertEqual(bad.status_code, 400)
        with app.app_context():
            rows = get_db().execute("SELECT status, cache_hit FROM ai_usage WHERE kind='tts' ORDER BY id").fetchall()
        self.assertEqual([(r[0], r[1]) for r in rows], [("ok", 0), ("ok", 1)])

    def test_stream_is_one_continuous_request_by_default(self):
        app = self.build(OPENAI_API_KEY="sk-a", ELEVENLABS_API_KEY="xi-b")
        with app.test_request_context():
            token = voice.speech_token("Primeira frase. " + "Mais uma frase de bom tamanho para o áudio. " * 20)
        calls = []

        def fake_post(url, **kwargs):
            calls.append(url)
            return StreamReply([b"ID3", b"audio"])
        with patch("voice.requests.post", side_effect=fake_post):
            response = self.member(app).get("/api/voz/fluxo", query_string={"t": token})
            response.get_data()
        self.assertEqual(len(calls), 1)            # sem emendas entre arquivos, logo sem pausa no meio

    def test_stream_endpoint_degrades_without_voice(self):
        app = self.build()
        with app.test_request_context():
            token = voice.speech_token("Sem chave.")
        self.assertEqual(app.test_client().get("/api/voz/fluxo", query_string={"t": token}).status_code, 503)

    def test_pages_carry_signed_tokens(self):
        app = self.build(OPENAI_API_KEY="sk-a")
        page = app.test_client().get("/hoje").get_data(as_text=True)
        self.assertIn("data-speak-token=", page)

    def test_admin_voice_panel_save_and_test(self):
        app = self.build(OPENAI_API_KEY="sk-a", ELEVENLABS_API_KEY="xi-b")
        owner = app.test_client()
        with owner.session_transaction() as s:
            s["user_id"] = 1
            s["_csrf"] = "tok"
        listing = Reply(body={"voices": [{"voice_id": "abcDEF1234567890", "name": "Camila", "labels": {"language": "pt", "accent": "brasileiro"}}]})
        with patch("voice.requests.get", return_value=listing):
            page = owner.get("/ademir/ia").get_data(as_text=True)
        self.assertIn("Camila", page)
        self.assertIn("Ouvir na ElevenLabs", page)
        self.assertIn("6 de janeiro de 2027", page)
        self.assertNotIn("Ouvir na OpenAI", page)
        form = dict(csrf_token="tok", section="voice",
                    eleven_model="eleven_v3", eleven_voice_id="abcDEF1234567890", eleven_stability="0,5", eleven_style="0.1", eleven_speed="1.0")
        owner.post("/ademir/ia", data=form)
        with app.app_context():
            cfg = telemetry.settings(fresh=True)
        self.assertEqual((cfg["eleven_model"], cfg["eleven_voice_id"], cfg["eleven_stability"]),
                         ("eleven_v3", "abcDEF1234567890", 0.5))
        owner.post("/ademir/ia", data={**form, "eleven_voice_id": "../etc", "eleven_model": "eleven_v4"})
        with app.app_context():
            self.assertEqual(telemetry.settings(fresh=True)["eleven_model"], "eleven_v3")     # entrada inválida não grava nada
        with patch("voice.requests.post", return_value=Reply()) as post:
            ok = owner.post("/ademir/ia/voz-teste", data={"provider": "elevenlabs", "text": "Teste"}, headers={"X-CSRF-Token": "tok"})
            old = owner.post("/ademir/ia/voz-teste", data={"provider": "openai", "text": "Teste"}, headers={"X-CSRF-Token": "tok"})
        self.assertEqual((ok.status_code, ok.headers["X-Voice-Model"], old.status_code), (200, "eleven_v3", 400))
        self.assertEqual(post.call_count, 1)
        self.assertIn("api.elevenlabs.io", post.call_args.args[0])

    def test_elevenlabs_failure_is_shown_not_hidden_behind_openai_and_basic_settings_are_retried(self):
        app = self.build(OPENAI_API_KEY="sk-a", ELEVENLABS_API_KEY="xi-b")
        owner = app.test_client()
        with owner.session_transaction() as s:
            s.update(user_id=1, _csrf="tok")
        sent = []

        def refuse(url, **kwargs):
            sent.append((url, kwargs["json"].get("model_id"), sorted(kwargs["json"]["voice_settings"])))
            return Reply(status=400, body={"detail": {"status": "invalid_voice_settings", "message": "speed not supported"}})
        with patch("voice.requests.post", side_effect=refuse):
            bad = owner.post("/ademir/ia/voz-teste", data={"provider": "elevenlabs", "text": "Teste"}, headers={"X-CSRF-Token": "tok"})
        self.assertEqual(bad.status_code, 502)
        self.assertIn("invalid_voice_settings: speed not supported", bad.get_json()["message"])
        self.assertTrue(all("elevenlabs" in url for url, *_ in sent))          # nada foi para a OpenAI
        self.assertEqual(len(sent), 3)
        self.assertEqual(sent[-1][2], ["similarity_boost", "stability"])          # última tentativa: só ajustes básicos

        def basic_only(url, **kwargs):
            return Reply() if "style" not in kwargs["json"]["voice_settings"] else Reply(status=400)
        with patch("voice.requests.post", side_effect=basic_only):
            ok = owner.post("/ademir/ia/voz-teste", data={"provider": "elevenlabs", "text": "Outro texto"}, headers={"X-CSRF-Token": "tok"})
        self.assertEqual(ok.status_code, 200)

    def test_voice_list_reports_why_it_is_empty(self):
        app = self.build(ELEVENLABS_API_KEY="xi-b")
        owner = app.test_client()
        with owner.session_transaction() as s:
            s.update(user_id=1, _csrf="tok")
        voice._voices_memo.update(at=0.0, rows=[])
        denied = Reply(status=401, body={"detail": {"status": "missing_permissions", "message": "needs voices_read"}})
        with patch("voice.requests.get", return_value=denied):
            page = owner.get("/ademir/ia").get_data(as_text=True)
        self.assertIn("Não consegui listar as vozes", page)
        self.assertIn("missing_permissions", page)
        voice._voices_memo.update(at=0.0, rows=[])
        good = Reply(body={"voices": [{"voice_id": "v1", "name": "Ana", "labels": {"language": "pt"}}]})
        with patch("voice.requests.get", return_value=good):
            page = owner.get("/ademir/ia").get_data(as_text=True)
        self.assertIn("Ana · pt", page)
        voice._voices_memo.update(at=0.0, rows=[])

    def test_voice_test_is_owner_only_and_elevenlabs_costs_per_character(self):
        app = self.build(OPENAI_API_KEY="sk-a")
        guest = app.test_client()
        with guest.session_transaction() as s:
            s["_csrf"] = "gtok"
        self.assertIn(guest.post("/ademir/ia/voz-teste", data={"provider": "openai", "text": "x"}, headers={"X-CSRF-Token": "gtok"}).status_code, (302, 401, 403))
        with app.app_context():
            telemetry.record_ai(get_db(), "tts", user_id=1, model="eleven_v4", chars=2000, seconds=120)
            row = get_db().execute("SELECT cost_usd FROM ai_usage WHERE model='eleven_v4'").fetchone()
        self.assertAlmostEqual(row["cost_usd"], 0.16, places=6)       # 2 mil caracteres × US$ 0,08 por mil


class CheapVoiceTest(TestCase):
    def test_spoken_answers_and_their_backup_use_the_half_price_models(self):
        import telemetry
        prices = telemetry.DEFAULT_PRICES
        main = telemetry.DEFAULT_SETTINGS["eleven_model"]
        self.assertIn(main, voice.ELEVEN_MODELS)
        self.assertIn(voice.ELEVEN_FALLBACK_MODEL, voice.ELEVEN_MODELS)
        self.assertNotEqual(main, voice.ELEVEN_FALLBACK_MODEL)          # a reserva é outro modelo de verdade
        for model in (main, voice.ELEVEN_FALLBACK_MODEL):
            self.assertLessEqual(prices[model]["per_1k_chars"], prices["eleven_v4"]["per_1k_chars"] / 2, model)


class R2CopyTest(TestCase):
    """Com o R2 configurado, o áudio pago sobrevive ao deploy: volta do bucket em vez de ir de novo à ElevenLabs."""
    build, setUp = VoiceTest.build, VoiceTest.setUp
    R2 = {"R2_ACCOUNT_ID": "conta", "R2_ACCESS_KEY_ID": "id", "R2_SECRET_ACCESS_KEY": "segredo", "R2_TTS_BUCKET": "audios"}

    def test_audio_lost_on_deploy_comes_back_from_r2_without_charging_again(self):
        self.enterContext(patch.dict("os.environ", self.R2))
        app = self.build(ELEVENLABS_API_KEY="xi-b")
        bucket = {}

        def r2(method, url, headers=None, data=None, timeout=None):
            self.assertTrue(url.startswith("https://conta.r2.cloudflarestorage.com/audios/tts/"))
            self.assertIn("Credential=id/", headers["authorization"])
            if method == "PUT":
                bucket[url] = data
                return Reply(status=200, content=b"")
            return Reply(status=200, content=bucket[url]) if url in bucket else Reply(status=404, content=b"")

        with app.app_context(), patch("audio_store.requests.request", side_effect=r2), \
                patch("audio_store.threading.Thread") as thread, patch("voice.requests.post", return_value=Reply()) as post:
            thread.side_effect = lambda target, args, daemon: type("T", (), {"start": lambda self: target(*args)})()
            audio, cached, _ = voice.synthesize("Salmos 23:1")
            self.assertEqual((audio, cached), (b"ID3audio", False))
            self.assertEqual(len(bucket), 1)
            for f in voice._audio_dir().glob("*.mp3"):   # o deploy apaga o disco
                f.unlink()
            again = voice.synthesize("Salmos 23:1", cache_only=True)
            restored = len(list(voice._audio_dir().glob("*.mp3")))   # e volta para o disco local
        self.assertEqual(again[:2], (b"ID3audio", True))
        self.assertEqual(post.call_count, 1)
        self.assertEqual(restored, 1)

    def test_r2_down_never_breaks_the_voice(self):
        self.enterContext(patch.dict("os.environ", self.R2))
        app = self.build(ELEVENLABS_API_KEY="xi-b")
        import requests as real
        with app.app_context(), patch("audio_store.requests.request", side_effect=real.ConnectionError), \
                patch("audio_store.threading.Thread") as thread, patch("voice.requests.post", return_value=Reply()):
            thread.side_effect = lambda target, args, daemon: type("T", (), {"start": lambda self: target(*args)})()
            self.assertEqual(voice.synthesize("Salmos 23:1")[:2], (b"ID3audio", False))
            self.assertEqual(voice.synthesize("Salmos 23:1")[:2], (b"ID3audio", True))

    def test_without_r2_nothing_is_sent(self):
        app = self.build(ELEVENLABS_API_KEY="xi-b")
        with app.app_context(), patch("audio_store.requests.request") as r2, patch("voice.requests.post", return_value=Reply()):
            voice.synthesize("Salmos 23:1")
        r2.assert_not_called()
