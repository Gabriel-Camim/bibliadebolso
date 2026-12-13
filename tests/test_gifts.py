"""Cartão de versículo: criação, segurança do recado, abertura e acompanhamento."""
import re
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import gifts
from app import create_app
from core import get_db

PHONE = {"User-Agent": "Mozilla/5.0 (Linux; Android 14) Chrome/120 Mobile Safari/537.36"}


class GiftTest(TestCase):
    def setUp(self):
        directory = self.enterContext(TemporaryDirectory())
        self.app = create_app(dict(TESTING=True, SECRET_KEY="teste-gifts", DATABASE=Path(directory) / "t.sqlite3",
                                   PUBLIC_BASE_URL="https://biblia.example"))
        gifts._hits.clear()

    def client(self):
        client = self.app.test_client()
        with client.session_transaction() as session:
            session["_csrf"] = "tok"
        return client

    def create(self, client, **fields):
        data = {"csrf_token": "tok", "reference": "João 3:16", "from_name": "Maria", "to_name": "Ana", "message": "Pensei em você."}
        data.update(fields)
        return client.post("/presente", data=data, headers=PHONE)

    def row(self):
        with self.app.app_context():
            return dict(get_db().execute("SELECT * FROM gift_cards").fetchone())

    def test_form_opens_with_a_verse_and_a_choice_of_moods(self):
        page = self.client().get("/presente").get_data(as_text=True)
        self.assertIn('name="reference"', page)
        self.assertGreaterEqual(page.count('class="chip"'), 6)

    def test_creates_a_card_from_a_reference_and_shows_manage_page_with_whatsapp_link(self):
        client = self.client()
        response = self.create(client)
        self.assertEqual(response.status_code, 303)
        row = self.row()
        self.assertTrue(response.headers["Location"].endswith(row["manage_token"]))
        page = client.get(response.headers["Location"]).get_data(as_text=True)
        self.assertIn(f"https://biblia.example/p/{row['code']}", page)
        self.assertIn("https://wa.me/?text=", page)
        self.assertIn("Ainda não", page)
        self.assertEqual(row["from_name"], "Maria")

    def test_a_typed_reference_wins_over_the_prefilled_verse(self):
        client = self.client()
        self.create(client, verse_id="1", reference="Salmos 23:1")
        with self.app.app_context():
            verse_id = get_db().execute("SELECT verse_id FROM gift_cards").fetchone()[0]
        import corpus
        self.assertEqual(corpus.verse_by_id(verse_id)["reference"], "Salmos 23:1")
        self.client().post("/presente", data={"csrf_token": "tok"})   # sem token válido na sessão
        self.assertEqual(self.create(client, verse_id="1", reference="").status_code, 303)

    def test_rejects_bad_reference_links_and_missing_verse(self):
        client = self.client()
        self.assertEqual(self.create(client, reference="Marcos 99:99").status_code, 400)
        self.assertEqual(self.create(client, reference="").status_code, 400)
        for text in ("veja https://golpe.example", "acesse www.golpe.com", "fale em golpe.com.br", "me chame em fulano@x.com"):
            self.assertEqual(self.create(client, message=text).status_code, 400, text)
        self.assertEqual(self.create(client, from_name="site.com").status_code, 400)
        with self.app.app_context():
            self.assertEqual(get_db().execute("SELECT COUNT(*) FROM gift_cards").fetchone()[0], 0)

    def test_card_page_escapes_text_is_private_and_uses_the_site_verse(self):
        client = self.client()
        self.create(client, message="<script>alert(1)</script> Deus te abençoe", to_name="<b>Ana</b>")
        row = self.row()
        response = self.client().get(f"/p/{row['code']}", headers=PHONE)
        page = response.get_data(as_text=True)
        self.assertNotIn("<script>alert(1)", page)
        self.assertIn("&lt;script&gt;", page)
        self.assertIn("noindex", response.headers["X-Robots-Tag"])
        self.assertIn("Porque Deus amou", page)
        self.assertEqual(self.client().get("/p/naoexiste").status_code, 404)
        self.assertEqual(self.client().get("/presente/acompanhar/naoexiste").status_code, 404)

    def test_open_counts_once_per_person_and_ignores_previews_prefetch_and_the_sender(self):
        sender = self.client()
        response = self.create(sender)
        code = self.row()["code"]
        manage = response.headers["Location"]
        for agent in ("WhatsApp/2.24 A", "facebookexternalhit/1.1", "Googlebot/2.1", "Mozilla/5.0 Telegram"):
            self.client().get(f"/p/{code}", headers={"User-Agent": agent})
        self.client().get(f"/p/{code}", headers={**PHONE, "Sec-Purpose": "prefetch"})
        sender.get(f"/p/{code}", headers=PHONE)                          # quem criou não conta
        self.assertEqual(self.row()["opens"], 0)
        friend = self.client()
        friend.get(f"/p/{code}", headers=PHONE)
        friend.get(f"/p/{code}", headers=PHONE)                          # a mesma pessoa abrindo de novo
        self.assertEqual(self.row()["opens"], 1)
        self.client().get(f"/p/{code}", headers=PHONE)
        self.assertEqual(self.row()["opens"], 2)
        page = sender.get(manage).get_data(as_text=True)
        self.assertIn("Aberto 2 vezes", page)
        self.assertIn("noindex", sender.get(manage).headers["X-Robots-Tag"])

    def test_creation_is_rate_limited(self):
        client = self.client()
        codes = [self.create(client).status_code for _ in range(12)]
        self.assertEqual(codes[:10], [303] * 10)
        self.assertEqual(codes[10:], [400, 400])

    def test_private_paths_are_not_logged_or_indexed(self):
        robots = self.client().get("/robots.txt").get_data(as_text=True)
        self.assertIn("Disallow: /p/", robots)
        self.assertIn("Disallow: /presente/acompanhar/", robots)
        import telemetry
        self.assertTrue("/p/abc".startswith(telemetry.SKIP_PREFIXES))
        self.assertTrue("/presente/acompanhar/x".startswith(telemetry.SKIP_PREFIXES))

    def test_reader_offers_the_gift_button_for_the_verse(self):
        page = self.client().get("/").get_data(as_text=True)
        self.assertRegex(page, r'href="/presente\?v=\d+"')
