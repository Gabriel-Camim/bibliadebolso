"""Narração da Bíblia: texto, pedaços, tempos e o gerador (com uma ElevenLabs de mentira)."""
import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import bible_narration as bn

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import gerar_biblia_audio as gen  # noqa: E402


class Fake(BaseHTTPRequestHandler):
    log = []
    behave = {"throttle": 1, "reject_context": False}

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        Fake.log.append((self.path, body, self.headers.get("xi-api-key")))
        if Fake.behave["throttle"] > 0:
            Fake.behave["throttle"] -= 1
            self.send_response(429); self.send_header("retry-after", "0"); self.end_headers()
            self.wfile.write(b'{"detail":"too_many"}')
            return
        if Fake.behave["reject_context"] and "previous_text" in body:
            self.send_response(400); self.end_headers()
            self.wfile.write(b'{"detail":"previous_text is not supported"}')
            return
        text = body["text"]
        audio = b"\x00" * (len(text) * 40)            # 40 bytes por caractere = 0,01 s a 32 kbps
        alignment = {"characters": list(text), "character_start_times_seconds": [i * 0.01 for i in range(len(text))],
                     "character_end_times_seconds": [(i + 1) * 0.01 for i in range(len(text))]}
        import base64
        payload = json.dumps({"audio_base64": base64.b64encode(audio).decode(), "alignment": alignment}).encode()
        self.send_response(200); self.send_header("Content-Type", "application/json"); self.end_headers()
        self.wfile.write(payload)

    def log_message(self, *a):
        pass


class NarrationTest(TestCase):
    def test_headings_are_spoken(self):
        self.assertEqual(bn.heading("PSA", 23), "Salmo 23.")
        self.assertEqual(bn.heading("1CO", 13), "Primeira Coríntios, capítulo 13.")
        self.assertEqual(bn.heading("JUD", 1), "Judas.")
        self.assertEqual(bn.heading("GEN", 1), "Gênesis, capítulo 1.")

    def test_chunks_respect_limit_and_verse_boundaries(self):
        verses = bn.chapter_verses("PSA", 119)
        chunks = bn.build_chunks("PSA", 119, verses, 1500)
        self.assertGreater(len(chunks), 3)
        seen = []
        for c in chunks:
            self.assertLessEqual(len(c["text"]), 1500)
            for number, pos in c["marks"]:
                if number:
                    self.assertTrue(c["text"][pos:].startswith(dict(verses)[number][:15]))
                seen.append(number)
        self.assertEqual([n for n in seen if n], [n for n, _ in verses])

    def test_whole_bible_counts(self):
        chapters = bn.all_chapters()
        self.assertEqual(len(chapters), 1402)
        self.assertEqual(len(bn.all_chapters(bn.CANON)), 1189)

    def test_timings(self):
        alignment = {"characters": list("Judas. Eu"), "character_start_times_seconds": [i * 0.5 for i in range(9)]}
        out = bn.timings_from_alignment([(0, 0), (1, 7)], alignment, offset=10)
        self.assertEqual(out, [[0, 10.0], [1, 13.5]])
        self.assertEqual(bn.timings_estimated([(0, 0), (1, 50)], "x" * 100, 20), [[0, 0.0], [1, 10.0]])

    def run_gen(self, folder, *extra):
        server = HTTPServer(("127.0.0.1", 0), Fake)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.shutdown)
        argv = ["x", "--saida", folder, "--voice-id", "voz1", "--model", "eleven_v3", "--workers", "1", *extra]
        with patch.object(gen, "API", f"http://127.0.0.1:{server.server_port}"), patch.object(sys, "argv", argv), \
                patch.dict("os.environ", {"ELEVENLABS_API_KEY": "chave-de-teste"}):
            gen.state.update(chars=0, stop=False, context_ok=True, timestamps_ok=True)
            gen.main()

    def test_generator_resumes_and_writes_timings(self):
        Fake.log.clear(); Fake.behave.update(throttle=1, reject_context=False)
        with TemporaryDirectory() as folder:
            self.run_gen(folder, "--livros", "JUD,PS2")
            meta = json.loads((Path(folder) / "JUD" / "001.json").read_text())
            starts = [t for _, t in meta["v"]]
            self.assertEqual(starts, sorted(starts))
            self.assertEqual(meta["v"][0], [0, 0.0])
            self.assertEqual([v for v, _ in meta["v"]][1:], [n for n, _ in bn.chapter_verses("JUD", 1)])
            self.assertAlmostEqual(meta["d"], len("".join(c["text"] for c in bn.build_chunks("JUD", 1, bn.chapter_verses("JUD", 1)))) * 0.01, delta=0.02)
            self.assertTrue((Path(folder) / "index.json").exists())
            self.assertEqual(json.loads((Path(folder) / "index.json").read_text())["JUD"]["1"], meta["d"])
            self.assertTrue(all(key == "chave-de-teste" for _, _, key in Fake.log))
            self.assertTrue(all("/with-timestamps" in p for p, _, _ in Fake.log))
            calls = len(Fake.log)
            self.run_gen(folder, "--livros", "JUD,PS2")                  # tudo pronto: não chama nada
            self.assertEqual(len(Fake.log), calls)

    def test_voice_change_is_refused(self):
        Fake.behave.update(throttle=0, reject_context=False)
        with TemporaryDirectory() as folder:
            self.run_gen(folder, "--livros", "JUD")
            with self.assertRaises(SystemExit) as caught:
                server = HTTPServer(("127.0.0.1", 0), Fake)
                with patch.object(sys, "argv", ["x", "--saida", folder, "--voice-id", "outra", "--model", "eleven_v3", "--livros", "OBA"]), \
                        patch.dict("os.environ", {"ELEVENLABS_API_KEY": "k"}):
                    gen.main()
            self.assertIn("mudaram", str(caught.exception))

    def test_context_rejection_falls_back(self):
        Fake.log.clear(); Fake.behave.update(throttle=0, reject_context=True)
        with TemporaryDirectory() as folder:
            self.run_gen(folder, "--livros", "PSA", "--max-chunk", "900")
            self.assertTrue((Path(folder) / "PSA" / "119.mp3").exists())
        Fake.behave.update(reject_context=False)

    def test_spend_cap_stops(self):
        Fake.log.clear(); Fake.behave.update(throttle=0, reject_context=False)
        with TemporaryDirectory() as folder:
            self.run_gen(folder, "--livros", "JHN", "--teto", "0.01")
            done = len(list(Path(folder).glob("JHN/*.mp3")))
            self.assertTrue(0 < done < 21)


class NarrationRoutesTest(TestCase):
    def setUp(self):
        from app import create_app
        self.folder = self.enterContext(TemporaryDirectory())
        root = Path(self.folder)
        (root / "JHN").mkdir()
        (root / "JHN" / "001.mp3").write_bytes(b"\x00" * 4000)
        (root / "JHN" / "001.json").write_text('{"d":1,"v":[[0,0]]}')
        (root / "index.json").write_text('{"JHN":{"1":1}}')
        self.app = create_app(dict(TESTING=True, SECRET_KEY="somente-no-teste", DATABASE=root / "t.sqlite3",
                                   BIBLE_AUDIO_DIR=str(root)))
        self.client = self.app.test_client()

    def test_reader_shows_narrator_only_when_audio_exists(self):
        html = self.client.get("/biblia/JHN/1").get_data(as_text=True)
        self.assertIn('data-narration="/biblia/audio"', html)
        self.assertIn("data-narrate-toggle", html)
        self.app.config["BIBLE_AUDIO_DIR"] = str(Path(self.folder) / "vazio")
        self.assertNotIn("data-narrate-toggle", self.client.get("/biblia/JHN/1").get_data(as_text=True))

    def test_remote_base_url_wins(self):
        self.app.config["BIBLE_AUDIO_BASE_URL"] = "https://audio.exemplo.invalid/"
        self.assertIn('data-narration="https://audio.exemplo.invalid"', self.client.get("/biblia/JHN/1").get_data(as_text=True))
        self.app.config["BIBLE_AUDIO_BASE_URL"] = "http://inseguro.invalid"          # só https (ou localhost de teste)
        self.assertIn('data-narration="/biblia/audio"', self.client.get("/biblia/JHN/1").get_data(as_text=True))

    def test_files_support_range_and_reject_bad_names(self):
        self.assertEqual(self.client.get("/biblia/audio/index.json").get_json(), {"JHN": {"1": 1}})
        full = self.client.get("/biblia/audio/JHN/001.mp3")
        self.assertEqual((full.status_code, full.mimetype, len(full.data)), (200, "audio/mpeg", 4000))
        part = self.client.get("/biblia/audio/JHN/001.mp3", headers={"Range": "bytes=100-199"})
        self.assertEqual((part.status_code, len(part.data)), (206, 100))
        self.assertEqual(self.client.get("/biblia/audio/JHN/002.mp3").status_code, 404)
        self.assertEqual(self.client.get("/biblia/audio/JHN/../index.json").status_code, 404)
        self.assertEqual(self.client.get("/biblia/audio/XXX/001.mp3").status_code, 404)
        self.assertEqual(self.client.get("/biblia/audio/JHN/001.txt").status_code, 404)

    def test_verse_listen_finds_its_clip_in_the_chapter_narration(self):
        from journey import verse_by_reference
        with self.app.app_context():
            john = verse_by_reference("JHN", 1, 1)["id"]
            genesis = verse_by_reference("GEN", 1, 1)["id"]
        clip = self.client.get(f"/biblia/narracao/versiculo/{john}")
        self.assertEqual(clip.get_json(), {"audio": "/biblia/audio/JHN/001.mp3", "timings": "/biblia/audio/JHN/001.json", "verse": 1})
        self.assertEqual(self.client.get(clip.get_json()["timings"]).status_code, 200)
        # Capítulo ainda sem narração: 404, e o botão Ouvir segue com a voz gerada.
        self.assertEqual(self.client.get(f"/biblia/narracao/versiculo/{genesis}").status_code, 404)
        self.assertEqual(self.client.get("/biblia/narracao/versiculo/999999999").status_code, 404)
        self.app.config["BIBLE_AUDIO_DIR"] = str(Path(self.folder) / "vazio")
        self.assertEqual(self.client.get(f"/biblia/narracao/versiculo/{john}").status_code, 404)

    def test_verse_clip_points_to_the_remote_narration(self):
        from journey import verse_by_reference
        self.app.config["BIBLE_AUDIO_BASE_URL"] = "https://audio.exemplo.invalid/"
        with self.app.app_context():
            genesis = verse_by_reference("GEN", 1, 3)["id"]
        self.assertEqual(self.client.get(f"/biblia/narracao/versiculo/{genesis}").get_json(),
                         {"audio": "https://audio.exemplo.invalid/GEN/001.mp3",
                          "timings": "https://audio.exemplo.invalid/GEN/001.json", "verse": 3})

    def test_verse_buttons_ask_for_the_recorded_voice(self):
        from journey import verse_by_reference
        with self.app.app_context():
            john = verse_by_reference("JHN", 1, 1)["id"]
        self.assertIn('data-speak-verse="', self.client.get("/hoje").get_data(as_text=True))
        core = (Path(__file__).resolve().parent.parent / "static" / "core.js").read_text(encoding="utf-8")
        self.assertIn("window.verseNarration", core)
        self.assertIn("/biblia/narracao/versiculo/", core)

    def test_fragment_carries_leaf_ranges(self):
        html = self.client.get("/biblia/JHN/1", headers={"X-Bible-Chapter": "JHN/1"}).get_data(as_text=True)
        self.assertIn("data-chapter-leaves=", html)


class NarratorTurnsHiddenLeaf(TestCase):
    """No celular só a folha atual aparece, mas a outra folha da dupla também está na página.
    Quando a voz chega a um versículo da folha escondida, o narrador vira a página até ele."""

    def run_player(self, layout):
        import shutil
        import subprocess
        node = shutil.which("node")
        if not node:
            self.skipTest("node não instalado")
        root = Path(__file__).resolve().parent
        return json.loads(subprocess.run([node, str(root / "js" / "narrador_vira_folha.js"),
                                          str(root.parent / "static" / "narrator.js"), layout],
                                         capture_output=True, text=True, check=True, timeout=30).stdout)

    def test_phone_turns_to_the_hidden_leaf(self):
        out = self.run_player("mobile")
        self.assertEqual(out["v5"], {"destacado": "v5", "viradas": 0})
        self.assertFalse(out["v20"]["folha2Destacada"])
        self.assertEqual(out["v20"]["viradas"], [["/biblia/GEN/1?folha=2", "next"]])

    def test_computer_keeps_both_pages_without_turning(self):
        out = self.run_player("desktop")
        self.assertTrue(out["v20"]["folha2Destacada"])
        self.assertEqual(out["v20"]["viradas"], [])
