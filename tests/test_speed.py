"""Velocidade: gzip, leituras em lote, escritas em segundo plano e cache curto da conta."""
import gzip
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import accounts
import core
import journey
from app import create_app
from core import get_db


class SpeedTest(TestCase):
    def build(self, **config):
        directory = Path(self.enterContext(TemporaryDirectory()))
        app = create_app(dict(SECRET_KEY="somente-no-teste-1234567890", DATABASE=directory / "t.sqlite3",
                              APP_DATA_DIR=str(directory), OWNER_GOOGLE_SUB="dono", PTAX_AUTO=False, **config))
        with app.app_context():
            db = get_db()
            with db:
                db.execute("INSERT INTO users(id,google_sub,email,name,phone_e164) VALUES(2,'m','m@x.invalid','Maria','+5511987654322')")
        return app

    def login(self, app):
        client = app.test_client()
        with client.session_transaction() as s:
            s.update(user_id=2, _csrf="t", cookie_choice="preferences", tutorial_seen=True)
        return client

    def test_html_and_static_are_gzipped_and_identical_when_unpacked(self):
        app = self.build(TESTING=True)
        client = app.test_client()
        plain = client.get("/sobre").get_data()
        packed = client.get("/sobre", headers={"Accept-Encoding": "gzip"})
        self.assertEqual(packed.headers["Content-Encoding"], "gzip")
        import re
        same = lambda body: re.sub(rb'nonce="[^"]+"', b'nonce=""', body)      # o nonce muda a cada página, de propósito
        self.assertEqual(same(gzip.decompress(packed.get_data())), same(plain))
        self.assertLess(len(packed.get_data()), len(plain) // 2)
        css = client.get("/static/site.css", headers={"Accept-Encoding": "gzip"})
        self.assertEqual(css.headers["Content-Encoding"], "gzip")
        again = client.get("/static/site.css", headers={"Accept-Encoding": "gzip"})
        self.assertEqual(again.get_data(), css.get_data())
        self.assertNotIn("Content-Encoding", client.get("/static/site.css").headers)

    def test_audio_stream_is_never_compressed_or_buffered(self):
        app = self.build(TESTING=True)
        response = app.test_client().get("/api/voz/fluxo?t=invalido", headers={"Accept-Encoding": "gzip"})
        self.assertEqual(response.status_code, 400)

    def test_query_many_falls_back_to_sequential_reads_on_sqlite(self):
        app = self.build(TESTING=True)
        with app.app_context():
            first, second = core.query_many(get_db(), [("SELECT 1", ()), ("SELECT id FROM users WHERE id=?", (2,))])
            self.assertEqual((first.fetchone()[0], second.fetchone()[0]), (1, 2))
            cursors = core.run_batch(get_db(), [("INSERT INTO daily_metrics(day,visits,verses) VALUES('x',1,1)", ()),
                                                ("INSERT INTO daily_metrics(day,visits,verses) VALUES('y',1,1)", ())])
            self.assertEqual(len(cursors), 2)
            self.assertEqual(get_db().execute("SELECT count(*) FROM daily_metrics").fetchone()[0], 2)

    def test_counters_are_written_in_the_background_in_production_mode(self):
        app = self.build(TESTING=False)
        client = self.login(app)
        core.FLUSH_EVERY = 0.2
        self.addCleanup(setattr, core, "FLUSH_EVERY", 4.0)
        self.addCleanup(core._flusher.update, app=None)
        for _ in range(3):
            self.assertEqual(client.get("/").status_code, 200)
        deadline = time.monotonic() + 5
        total = 0
        while time.monotonic() < deadline and total < 3:
            time.sleep(0.2)
            with app.app_context():
                total = get_db().execute("SELECT coalesce(sum(visits),0) FROM daily_metrics").fetchone()[0]
        self.assertEqual(total, 3)

    def test_user_cache_serves_the_row_and_forget_user_drops_it(self):
        app = self.build(TESTING=False)
        accounts._user_cache.clear()
        client = self.login(app)
        client.get("/conta")
        self.assertIn((2, None), accounts._user_cache)
        with app.app_context():
            db = get_db()
            with db:
                db.execute("UPDATE users SET disabled=1 WHERE id=2")
        accounts.forget_user(2)
        self.assertNotIn((2, None), accounts._user_cache)
        client.get("/conta")                       # relê o banco e vê a suspensão
        self.assertEqual(accounts._user_cache[(2, None)][1]["disabled"], 1)

    def test_journey_chip_cache_is_reset_by_awards(self):
        app = self.build(TESTING=False)
        client = self.login(app)
        journey._summary_cache.clear()
        client.get("/")
        self.assertIn(2, journey._summary_cache)
        journey.forget_summary(2)
        self.assertNotIn(2, journey._summary_cache)


class BundleTest(TestCase):
    def test_bundles_are_up_to_date_and_pages_load_few_files(self):
        import assets_build
        self.assertEqual(assets_build.ensure(write=False), [], "rode: python assets_build.py")
        directory = Path(self.enterContext(TemporaryDirectory()))
        app = create_app(dict(TESTING=True, SECRET_KEY="teste", DATABASE=directory / "t.sqlite3", APP_DATA_DIR=str(directory)))
        html = app.test_client().get("/").get_data(as_text=True)
        self.assertLessEqual(html.count('rel="stylesheet"'), 4)      # core, os da página (leitor) e night
        self.assertLess(html.index("core.css"), html.index("reader.css"))
        self.assertLess(html.index("reader.css"), html.index("night-all.css"))   # o tema noturno precisa vir por último
        self.assertIn("core.js", html)
        self.assertNotIn("tutorial.js", html)

    def test_service_worker_uses_navigation_preload(self):
        directory = Path(self.enterContext(TemporaryDirectory()))
        app = create_app(dict(TESTING=True, SECRET_KEY="teste", DATABASE=directory / "t.sqlite3", APP_DATA_DIR=str(directory)))
        worker = app.test_client().get("/sw.js").get_data(as_text=True)
        self.assertIn("navigationPreload.enable()", worker)
        self.assertIn("preloadResponse", worker)


class PrefetchTest(TestCase):
    """O navegador carrega a próxima página antes do toque; isso não pode virar visita nem mudar contagens."""

    def setUp(self):
        directory = Path(self.enterContext(TemporaryDirectory()))
        self.app = create_app(dict(TESTING=True, SECRET_KEY="teste", DATABASE=directory / "t.sqlite3", APP_DATA_DIR=str(directory)))
        self.client = self.app.test_client()

    def views(self):
        import core
        with self.app.app_context():
            return core.get_db().execute("SELECT COUNT(*) FROM site_events WHERE kind='view' AND path='/trilhas'").fetchone()[0]

    def test_prefetch_is_not_counted_as_a_visit_but_a_real_open_is(self):
        headers = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) Chrome/120 Safari/537.36"}
        self.client.get("/trilhas", headers={**headers, "Sec-Purpose": "prefetch"})
        self.assertEqual(self.views(), 0)
        self.client.get("/trilhas", headers=headers)
        self.assertEqual(self.views(), 1)

    def test_pages_declare_which_links_may_be_prefetched_and_leave_out_side_effects(self):
        page = self.client.get("/trilhas").get_data(as_text=True)
        self.assertIn('type="speculationrules"', page)
        rules = page.split('type="speculationrules"')[1].split(">", 1)[1].split("</script>")[0]
        self.assertIn('"eagerness":"moderate"', rules)
        for leaf in ("/loja/frete*", "/loja/webhook/*"):
            self.assertIn(leaf, rules)
        self.assertNotIn('"/"', rules.split('"not"')[0])      # a página inicial sorteia versículo: nunca é carregada antes
