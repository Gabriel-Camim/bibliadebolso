"""O CSS do painel do proprietário só vai para as telas do painel, não para todo visitante."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from app import create_app
from core import get_db

LINK = "admin_panels.css"


class AdminCssTest(TestCase):
    def setUp(self):
        directory = Path(self.enterContext(TemporaryDirectory()))
        self.app = create_app(dict(TESTING=True, SECRET_KEY="somente-no-teste", DATABASE=directory / "t.sqlite3",
                                   APP_DATA_DIR=str(directory), OWNER_GOOGLE_SUB="dono"))
        with self.app.app_context():
            database = get_db()
            with database:
                database.execute("INSERT INTO users(google_sub,email,name,phone_e164) VALUES('dono','d@example.invalid','Dono','+5511987654321')")
        self.owner = self.app.test_client()
        with self.owner.session_transaction() as s:
            s["user_id"], s["_csrf"] = 1, "tok"
        self.guest = self.app.test_client()

    def test_visitor_bundle_has_no_admin_rules(self):
        bundle = (Path(self.app.static_folder) / "core.css").read_text(encoding="utf-8")
        self.assertNotIn(".admin-nav", bundle)
        self.assertNotIn(".hbars", bundle)
        for path in ("/", "/hoje", "/loja", "/praticar"):
            self.assertNotIn(LINK, self.guest.get(path).get_data(as_text=True), path)

    def test_every_admin_screen_loads_its_css(self):
        screens = 0
        for rule in self.app.url_map.iter_rules():
            if not rule.rule.startswith("/ademir") or rule.arguments or "GET" not in rule.methods:
                continue
            response = self.owner.get(rule.rule)
            page = response.get_data(as_text=True)
            if response.status_code == 200 and 'class="admin-nav' in page:
                screens += 1
                self.assertIn(LINK, page, rule.rule)
        self.assertGreater(screens, 10)
