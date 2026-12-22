"""A miniatura de uma foto não traz a foto grande do banco remoto.

As grades de fotos (perfil, galeria, álbuns, igrejas, cursos) pedem dezenas de miniaturas de ~60 KB. Antes cada
uma lia também a foto grande (~800 KB) do Turso, só para descartá-la.
"""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import requests

from test_turso_db import LocalPipeline


class MiniatureBytes(TestCase):
    def setUp(self):
        import accounts
        import core
        from app import create_app
        from community import _flag
        folder = self.enterContext(TemporaryDirectory())
        self.transport = LocalPipeline(Path(folder) / "site.db")
        self.addCleanup(self.transport.close)
        self.received = []

        def post(url, **options):
            response = self.transport.post(url, **options)
            self.received.append(len(json.dumps(response.json())))
            return response
        self.enterContext(patch.object(requests.Session, "post", side_effect=post))
        accounts._user_cache.clear()
        core._read_plans.clear()
        self.addCleanup(core._read_plans.clear)
        self.addCleanup(core._flusher.update, app=None)
        self.app = create_app(dict(SECRET_KEY="x" * 40, DATABASE_BACKEND="turso", TURSO_DATABASE_URL="libsql://leitor.turso.io",
                                   TURSO_AUTH_TOKEN="token-de-ensaio", PUBLIC_BASE_URL="http://localhost", PTAX_AUTO=False,
                                   APP_DATA_DIR=folder, TESTING=True))
        self.big, self.small = b"G" * 600_000, b"m" * 20_000
        with self.app.app_context():
            db = core.get_db()
            with db:
                db.execute("INSERT INTO users(google_sub,email,name,phone_e164) VALUES('ana','ana@example.invalid','Ana','+5511987654321')")
                db.execute("INSERT INTO community_settings(key,value) VALUES('enabled','1')")
                db.execute("INSERT INTO media(id,user_id,mime,w,h,data,thumb,created) VALUES('foto1',1,'image/webp',1600,1200,?,?,0)",
                           (self.big, self.small))
        _flag[0] = 0.0
        self.client = self.app.test_client()

    def fetch(self, path):
        self.received.clear()
        response = self.client.get(path)
        self.assertEqual(response.status_code, 200)
        return response.get_data(), sum(self.received)

    def test_the_miniature_reads_only_the_miniature(self):
        body, pulled = self.fetch("/m/foto1/mini")
        self.assertEqual(body, self.small)
        self.assertLess(pulled, len(self.big) // 4, f"a miniatura puxou {pulled} bytes do banco")

    def test_the_full_photo_still_comes_whole(self):
        body, pulled = self.fetch("/m/foto1")
        self.assertEqual(body, self.big)
        self.assertLess(pulled, len(self.big) * 4 // 3 + len(self.small), "a foto grande não deve trazer a miniatura junto")
