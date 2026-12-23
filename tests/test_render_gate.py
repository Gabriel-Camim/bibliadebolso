"""Memória do servidor (22/12/2026): poucos desenhos ao mesmo tempo e limite de páginas do gerador por rede."""
import threading
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import render_gate
import verse_card
from app import create_app

PSALM_23_1 = 18022001


class RenderGateTest(TestCase):
    def test_at_most_the_slots_run_together_and_nesting_does_not_wait(self):
        running, peak, lock = [0], [0], threading.Lock()

        def work():
            with render_gate.heavy():
                with render_gate.heavy():          # um desenho dentro do outro não pede a vez de novo
                    with lock:
                        running[0] += 1
                        peak[0] = max(peak[0], running[0])
                    time.sleep(.05)
                    with lock:
                        running[0] -= 1
        threads = [threading.Thread(target=work) for _ in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(5)
        self.assertEqual(peak[0], render_gate.RENDER_SLOTS)

    def test_full_queue_answers_503_instead_of_holding_memory(self):
        folder = Path(self.enterContext(TemporaryDirectory()))
        app = create_app(dict(TESTING=True, SECRET_KEY="x", DATABASE=folder / "g.db", APP_DATA_DIR=str(folder)))
        held = [render_gate._slots.acquire() for _ in range(render_gate.RENDER_SLOTS)]
        try:
            with patch("render_gate.WAIT_SECONDS", .05):
                response = app.test_client().get(f"/cartao/{PSALM_23_1}.png?estilo=noite&formato=quadrado")
        finally:
            for _ in held:
                render_gate._slots.release()
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.headers["Retry-After"], "10")
        self.assertEqual(app.test_client().get(f"/cartao/{PSALM_23_1}.png?estilo=noite&formato=quadrado").status_code, 200)


class CardPageThrottleTest(TestCase):
    BROWSER = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131"}

    def setUp(self):
        verse_card._page_throttle = None
        self.folder = Path(self.enterContext(TemporaryDirectory()))
        self.app = create_app(dict(TESTING=True, SECRET_KEY="x", DATABASE=self.folder / "t.db", APP_DATA_DIR=str(self.folder)))
        self.enterContext(patch("verse_card.PAGINAS_POR_REDE", 5))
        self.enterContext(patch("verse_card.legible_colors", return_value=[]))     # sem desenhar: só o limite importa

    def get(self, client, ip, query=""):
        return client.get(f"/cartao/{PSALM_23_1}{query}", headers=self.BROWSER, environ_base={"REMOTE_ADDR": ip})

    def test_one_network_opening_many_variations_waits(self):
        client = self.app.test_client()
        codes = [self.get(client, f"57.141.18.{i}", f"?estilo=cor-{i}").status_code for i in range(7)]
        self.assertEqual(codes[:5], [200] * 5)
        self.assertEqual(codes[5:], [429, 429])               # mesma rede /24, IPs diferentes
        self.assertEqual(self.get(client, "200.10.20.30").status_code, 200)    # outra rede segue normal

    def test_search_engines_that_say_who_they_are_read_every_card_page(self):
        client = self.app.test_client()
        google = {"User-Agent": "Mozilla/5.0 (compatible; Googlebot/2.1; +http://www.google.com/bot.html)"}
        codes = {client.get(f"/cartao/{PSALM_23_1}?estilo=cor-{i}", headers=google,
                            environ_base={"REMOTE_ADDR": "66.249.66.1"}).status_code for i in range(8)}
        self.assertEqual(codes, {200})

    def test_signed_in_people_are_not_limited(self):
        with self.app.app_context():
            from core import get_db
            db = get_db()
            with db:
                db.execute("INSERT INTO users(google_sub,email,name,phone_e164) VALUES('a','a@example.test','Ana','+5511987654321')")
        client = self.app.test_client()
        with client.session_transaction() as saved:
            saved["user_id"] = 1
        self.assertTrue(all(self.get(client, "57.141.18.9", f"?estilo=cor-{i}").status_code == 200 for i in range(8)))

    def test_the_plain_page_from_the_sitemap_is_not_counted(self):
        client = self.app.test_client()
        self.assertTrue(all(self.get(client, "57.141.18.9").status_code == 200 for _ in range(8)))


class FinishedCardsInR2Test(TestCase):
    """Cartões prontos no R2 (22/12/2026): o disco some a cada deploy, o R2 não."""

    def setUp(self):
        self.folder = Path(self.enterContext(TemporaryDirectory()))
        self.app = create_app(dict(TESTING=True, SECRET_KEY="x", DATABASE=self.folder / "r.db", APP_DATA_DIR=str(self.folder)))
        self.bucket = {}
        self.enterContext(patch("object_store.enabled", return_value=True))
        self.enterContext(patch("object_store.get", side_effect=lambda name, prefix: self.bucket.get(prefix + name)))
        self.enterContext(patch("object_store.put_later",
                                side_effect=lambda name, data, kind, prefix: self.bucket.__setitem__(prefix + name, data)))
        verse_card._r2_sent.update(day=None, count=0)

    def url(self):
        return f"/cartao/{PSALM_23_1}.png?estilo=noite&formato=quadrado"

    def test_a_card_drawn_once_comes_back_from_r2_after_the_disk_is_wiped(self):
        first = self.app.test_client().get(self.url())
        self.assertEqual(first.status_code, 200)
        self.assertEqual(len(self.bucket), 1)
        name, = self.bucket
        self.assertTrue(name.startswith("cartoes/prontos/") and name.endswith("-v" + verse_card.VERSAO + ".png"))
        for card in Path(self.folder).rglob("*.png"):        # o deploy apaga o disco
            card.unlink()
        with patch("verse_card.render", side_effect=AssertionError("desenhou de novo")):
            again = self.app.test_client().get(self.url())
        self.assertEqual(again.data, first.data)

    def test_daily_limit_keeps_robots_from_filling_the_bucket(self):
        with patch("verse_card.R2_POR_DIA", 2):
            client = self.app.test_client()
            for estilo in ("noite", "sepia", "floresta"):
                self.assertEqual(client.get(f"/cartao/{PSALM_23_1}.png?estilo={estilo}&formato=quadrado").status_code, 200)
        self.assertEqual(len(self.bucket), 2)

    def test_a_refused_art_is_not_served_from_storage(self):
        with self.app.app_context(), patch("card_backgrounds.kind", return_value=None):
            with self.assertRaises(ValueError):
                verse_card.png_for(verse_card.card_verse(PSALM_23_1), "arte-4")
