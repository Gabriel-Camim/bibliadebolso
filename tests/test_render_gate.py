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

    def test_signed_in_people_are_not_limited(self):
        with self.app.app_context():
            from core import get_db
            db = get_db()
            with db:
                db.execute("INSERT INTO users(google_sub,email,name,phone_e164) VALUES('a','a@example.test','Ana','+5511987654321')")
        client = self.app.test_client()
        with client.session_transaction() as saved:
            saved["user_id"] = 1
        self.assertTrue(all(self.get(client, "57.141.18.9").status_code == 200 for _ in range(8)))
