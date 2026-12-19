"""Rodada de endurecimento: política de conteúdo, confirmações sem código embutido, arquivos do CSS com impressão,
erros curtos para scripts, retrospectiva do ano e busca rápida."""
import re
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from app import create_app
from core import get_db

ROOT = Path(__file__).resolve().parent.parent


class Base(TestCase):
    def setUp(self):
        directory = Path(self.enterContext(TemporaryDirectory()))
        self.app = create_app(dict(TESTING=True, SECRET_KEY="somente-no-teste", DATABASE=directory / "t.sqlite3",
                                   APP_DATA_DIR=str(directory)))
        with self.app.app_context():
            db = get_db()
            with db:
                db.execute("INSERT INTO users(google_sub,email,name,phone_e164) "
                           "VALUES('leitor','l@example.invalid','Lia Prado','+5511987654321')")
        self.guest = self.app.test_client()
        self.member = self.app.test_client()
        with self.member.session_transaction() as s:
            s["user_id"], s["_csrf"] = 1, "tok"


class ContentPolicyTest(Base):
    def test_pages_send_a_policy_whose_nonce_matches_every_inline_script(self):
        response = self.guest.get("/")
        policy = response.headers["Content-Security-Policy"]
        nonce = re.search(r"'nonce-([^']+)'", policy)[1]
        html = response.get_data(as_text=True)
        inline = re.findall(r"<script(?![^>]*\bsrc=)(?![^>]*application/(?:ld\+)?json)([^>]*)>", html)
        self.assertTrue(inline)
        for attributes in inline:
            self.assertIn(f'nonce="{nonce}"', attributes)
        for needed in ("object-src 'none'", "base-uri 'self'", "frame-ancestors 'none'", "script-src 'self'"):
            self.assertIn(needed, policy)
        self.assertNotIn("'unsafe-inline'", policy.split("script-src")[1].split(";")[0])
        self.assertNotIn("unsafe-eval", policy)

    def test_each_page_gets_its_own_nonce(self):
        first = self.guest.get("/sobre").headers["Content-Security-Policy"]
        second = self.guest.get("/sobre").headers["Content-Security-Policy"]
        self.assertNotEqual(first, second)

    def test_policy_can_be_report_only_or_off(self):
        directory = Path(self.enterContext(TemporaryDirectory()))
        for mode, header in (("report", "Content-Security-Policy-Report-Only"), ("off", None)):
            app = create_app(dict(TESTING=True, SECRET_KEY="x", DATABASE=directory / f"{mode}.sqlite3",
                                  APP_DATA_DIR=str(directory), CSP_MODE=mode))
            headers = app.test_client().get("/sobre").headers
            self.assertNotIn("Content-Security-Policy", headers)
            if header:
                self.assertIn(header, headers)

    def test_no_template_carries_inline_event_handlers(self):
        # Um nome de pessoa dentro de onclick="confirm('...')" virava código: o HTML desfaz o escape antes do JS ler.
        handler = re.compile(r"""<[a-zA-Z][^<>]*\son[a-z]+\s*=\s*["']""")
        for template in sorted((ROOT / "templates").glob("*.html")):
            text = re.sub(r"\{#.*?#\}", "", template.read_text(encoding="utf-8"), flags=re.S)
            self.assertIsNone(handler.search(text), template.name)

    def test_inline_scripts_in_templates_all_ask_for_the_nonce(self):
        for template in sorted((ROOT / "templates").glob("*.html")):
            for tag in re.findall(r"<script\b[^>]*>", template.read_text(encoding="utf-8")):
                if "src=" in tag or "application/json" in tag or "ld+json" in tag:
                    continue
                self.assertIn("csp_nonce()", tag, template.name)

    def test_confirmation_text_is_plain_data(self):
        core = (ROOT / "static" / "core.js").read_text(encoding="utf-8")
        self.assertIn("dataset.confirm", core)
        self.assertIn("data-confirm=", (ROOT / "templates" / "social_profile.html").read_text(encoding="utf-8"))


class AssetLinksTest(Base):
    def test_css_points_to_fingerprinted_fonts_and_images(self):
        css = self.guest.get("/static/core.css").get_data(as_text=True)
        self.assertRegex(css, r"url\(fonts/DM-Sans\.woff2\?v=[0-9a-f]{12}\)")
        self.assertRegex(css, r"url\(papel\.png\?v=[0-9a-f]{12}\)")
        self.assertNotRegex(css, r"url\(fonts/[A-Za-z-]+\.woff2\)")
        self.assertIn("url(\"data:image/svg+xml", css)          # dados embutidos ficam como estão

    def test_preloaded_font_is_the_same_address_the_css_asks_for(self):
        html = self.guest.get("/sobre").get_data(as_text=True)
        preload = re.search(r'href="/static/(fonts/DM-Sans\.woff2\?v=[0-9a-f]+)"', html)[1]
        sheet = re.search(r'href="(/static/core\.css\?v=[0-9a-f]+)"', html)[1]
        self.assertIn(f"url({preload})", self.guest.get(sheet).get_data(as_text=True))

    def test_gzip_still_applies_to_the_rewritten_css(self):
        response = self.guest.get("/static/core.css", headers={"Accept-Encoding": "gzip"})
        self.assertEqual(response.headers.get("Content-Encoding"), "gzip")


class ScriptErrorsTest(Base):
    def test_a_script_gets_a_short_json_error(self):
        response = self.guest.get("/nao-existe", headers={"Sec-Fetch-Dest": "empty", "Accept": "*/*"})
        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.get_json()["ok"], False)
        self.assertLess(len(response.get_data()), 300)

    def test_a_person_still_gets_the_page(self):
        response = self.guest.get("/nao-existe", headers={"Sec-Fetch-Dest": "document", "Accept": "text/html"})
        self.assertEqual(response.status_code, 404)
        self.assertIn("Página não encontrada", response.get_data(as_text=True))

    def test_expired_form_token_tells_the_script_why(self):
        response = self.member.post("/hoje/li", headers={"Sec-Fetch-Dest": "empty", "Accept": "application/json"})
        self.assertEqual(response.status_code, 400)
        self.assertIn("expirou", response.get_json()["message"])

    def test_page_only_asks_for_verse_clips_when_narration_exists(self):
        self.assertNotIn("data-verse-clips", self.guest.get("/").get_data(as_text=True))
        self.assertIn("data-verse-clips", (ROOT / "static" / "core.js").read_text(encoding="utf-8"))


class RetrospectiveTest(Base):
    def seed(self, year=None):
        year = year or date.today().year
        with self.app.app_context():
            db = get_db()
            with db:
                for day in range(1, 6):
                    db.execute("INSERT INTO journey_events(user_id,day,kind,ref,xp,detail) VALUES(1,?,?,?,?,?)",
                               (f"{year}-01-{day:02d}", "verse_read", str(day), 10, ""))
                db.execute("INSERT INTO journey_events(user_id,day,kind,ref,xp,detail) VALUES(1,?,'quiz','',20,'🟩🟩🟩🟩🟥')", (f"{year}-01-02",))
                db.execute("INSERT INTO journey_events(user_id,day,kind,ref,xp,detail) VALUES(1,?,'plan_day','paz-para-a-mente:PSA-131-1',15,'')", (f"{year}-01-03",))
                db.execute("INSERT INTO journey_events(user_id,day,kind,ref,xp,detail) VALUES(1,?,'mood','grato',5,'')", (f"{year}-01-03",))
        return year

    def test_guest_is_sent_to_sign_in(self):
        self.assertIn(self.guest.get("/retrospectiva").status_code, (302, 303))

    def test_numbers_come_from_the_persons_own_history(self):
        year = self.seed()
        self.assertTrue(self.member.get("/retrospectiva").headers["Location"].endswith(f"/retrospectiva/{year}"))
        html = self.member.get(f"/retrospectiva/{year}").get_data(as_text=True)
        self.assertIn(f"Seu <em>{year}</em> na Bíblia", html)
        self.assertIn("dias com a Palavra", html)
        self.assertIn("80", html)                                   # 4 de 5 no quiz
        self.assertIn("Aquietem-se", html)                          # a trilha em que estudou
        self.assertIn("dias seguidos na sua melhor sequência", html)
        self.assertNotIn("ambiente de oração", html)                # nada de oração registrado: o quadro não existe

    def test_build_counts(self):
        import journey
        import retrospective
        year = self.seed()
        with self.app.test_request_context():
            rows = get_db().execute("SELECT day, kind, ref, xp, detail FROM journey_events WHERE user_id=1").fetchall()
            data = retrospective.build(1, year, rows, journey.today())
        self.assertEqual((data["days"], data["best_streak"], data["verses"], data["lessons"]), (5, 5, 5, 1))
        self.assertEqual((data["quiz_hits"], data["quiz_asked"], data["quiz_rate"]), (4, 5, 80))
        self.assertEqual(data["months"][0]["days"], 5)
        self.assertEqual(data["card"][0], {"value": "5", "label": "dias com a Palavra"})

    def test_answered_prayer_counts_in_the_year_it_was_answered(self):
        import journey
        import retrospective
        from datetime import datetime
        year = self.seed()
        asked = int(datetime(year - 1, 12, 31, 12, tzinfo=retrospective.BRT).timestamp())
        answered = int(datetime(year, 1, 2, 12, tzinfo=retrospective.BRT).timestamp())
        with self.app.test_request_context():
            db = get_db()
            db.execute("INSERT INTO prayer_journal(user_id,kind,person,body,created,answered_at) VALUES(1,'pedido','','Pela cirurgia',?,?)", (asked, answered))
            db.commit()
            rows = db.execute("SELECT day, kind, ref, xp, detail FROM journey_events WHERE user_id=1").fetchall()
            now = retrospective.build(1, year, rows, journey.today())
            before = retrospective.build(1, year - 1, rows, journey.today())
        self.assertEqual((now["prayer"]["entries"], now["prayer"]["answered"], now["has_prayer"]), (0, 1, True))
        self.assertEqual((before["prayer"]["entries"], before["prayer"]["answered"]), (1, 0))
        self.assertIn("pedido respondido", self.member.get(f"/retrospectiva/{year}").get_data(as_text=True))

    def test_a_year_without_history_invites_instead_of_inventing(self):
        html = self.member.get(f"/retrospectiva/{date.today().year}").get_data(as_text=True)
        self.assertIn("Começar por hoje", html)
        self.assertNotIn("rt-card", html)

    def test_years_outside_the_range_do_not_exist(self):
        self.assertEqual(self.member.get("/retrospectiva/1999").status_code, 404)
        self.assertEqual(self.member.get(f"/retrospectiva/{date.today().year + 1}").status_code, 404)

    def test_invitation_only_in_season_and_with_history(self):
        import retrospective
        events = [(f"2026-03-{d:02d}", "verse_read", "", 10, "") for d in range(1, 5)]
        with self.app.test_request_context():
            self.assertIsNone(retrospective.invitation({"events": events}, date(2026, 6, 1)))
            self.assertEqual(retrospective.invitation({"events": events}, date(2026, 12, 20))["year"], 2026)
            self.assertEqual(retrospective.invitation({"events": events}, date(2027, 1, 10))["year"], 2026)
            self.assertIsNone(retrospective.invitation({"events": events[:2]}, date(2026, 12, 20)))


class QuickSearchTest(Base):
    def test_shortcuts_feed_lists_pages_and_trails(self):
        response = self.guest.get("/atalhos.json")
        data = response.get_json()
        self.assertIn("public", response.headers["Cache-Control"])
        self.assertIn("/hoje", [page["u"] for page in data["pages"]])
        self.assertGreater(len(data["trails"]), 10)
        for page in data["pages"]:
            self.assertTrue(page["u"].startswith("/"))

    def test_every_shortcut_opens_or_asks_to_sign_in(self):
        for page in self.guest.get("/atalhos.json").get_json()["pages"]:
            self.assertIn(self.guest.get(page["u"]).status_code, (200, 302, 303), page["u"])

    def test_header_offers_the_quick_search_and_still_links_to_the_search_page(self):
        html = self.guest.get("/sobre").get_data(as_text=True)
        self.assertRegex(html, r'href="/buscar"[^>]*data-quick-open')
        self.assertIn("data-quick-src=", html)
