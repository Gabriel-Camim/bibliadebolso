"""Títulos no jeito que as pessoas buscam no Google e páginas de versículos por tema."""
import re
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from flask import url_for

import datas_cristas
from app import create_app
from journey_content import MOOD_SEARCH_TITLES, MOODS, THEMES

ORIGIN = "https://biblia.example"


def title(page):
    return re.search(r"<title>(.*?)</title>", page, re.S).group(1).strip()


class SearchTitles(TestCase):
    def setUp(self):
        folder = Path(self.enterContext(TemporaryDirectory()))
        self.app = create_app({"TESTING": True, "SECRET_KEY": "somente-teste", "DATABASE": folder / "t.db",
                               "APP_DATA_DIR": str(folder), "PUBLIC_BASE_URL": ORIGIN})
        self.client = self.app.test_client()

    def url(self, endpoint, **values):
        with self.app.test_request_context():
            return url_for(endpoint, **values)

    def test_psalm_uses_the_singular_people_search_for(self):
        page = self.client.get(self.url("bible.chapter", book_code="PSA", chapter=91)).get_data(as_text=True)
        self.assertEqual(title(page), "Salmo 91 completo: leia o capítulo inteiro · bibliadebolso.com")
        self.assertIn("Leia Salmo 91 completo na Bíblia de Bolso.", page)

    def test_other_books_keep_their_name(self):
        page = self.client.get(self.url("bible.chapter", book_code="JHN", chapter=3)).get_data(as_text=True)
        self.assertTrue(title(page).startswith("João 3 completo"), title(page))

    def test_every_mood_has_a_search_title_in_title_and_heading(self):
        self.assertEqual(set(MOOD_SEARCH_TITLES), {m[0] for m in MOODS})
        for mood in MOODS:
            page = self.client.get(f"/humor/{mood[0]}").get_data(as_text=True)
            wanted = MOOD_SEARCH_TITLES[mood[0]]
            self.assertEqual(title(page), f"{wanted} · bibliadebolso.com")
            self.assertIn(f"<h1>{wanted}</h1>", page)

    def test_theme_pages_show_every_verse_and_are_in_the_sitemap(self):
        sitemap = self.client.get("/sitemap.xml").get_data(as_text=True)
        self.assertIn(f"<loc>{ORIGIN}/versiculos-sobre</loc>", sitemap)
        for theme in THEMES:
            path = f"/versiculos-sobre/{theme[0]}"
            if not datas_cristas.published(theme[0]):     # datas cristãs abrem 30 dias antes (test_datas_cristas)
                self.assertEqual(self.client.get(path).status_code, 404, path)
                self.assertNotIn(f"<loc>{ORIGIN}{path}</loc>", sitemap)
                continue
            response = self.client.get(path)
            self.assertEqual(response.status_code, 200, path)
            page = response.get_data(as_text=True)
            self.assertEqual(title(page), f"{theme[1]} · bibliadebolso.com")
            self.assertEqual(page.count('class="card verse-card"'), len(theme[4]), path)
            self.assertIn(f"<loc>{ORIGIN}{path}</loc>", sitemap)
        self.assertEqual(self.client.get("/versiculos-sobre/inexistente").status_code, 404)

    def test_theme_index_links_themes_and_feelings(self):
        page = self.client.get("/versiculos-sobre").get_data(as_text=True)
        self.assertIn('href="/versiculos-sobre/ano-novo"', page)
        self.assertIn("Versículos sobre ansiedade", page)
        self.assertIn('href="/humor/ansioso"', page)
