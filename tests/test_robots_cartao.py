"""robots.txt: buscadores não abrem as variações do gerador de cartões, mas seguem abrindo a página limpa e as imagens."""
import os
import re
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from app import create_app

PSALM_23_1 = 18022001


def allowed(rules, url):
    """Como o Google lê o robots.txt: a regra mais longa que casa vence; empate fica com Allow; '*' é qualquer coisa
    e '$' marca o fim. Sem regra que case, está liberado."""
    best = None
    for kind, pattern in rules:
        regex = "^" + re.escape(pattern).replace(r"\*", ".*").replace(r"\$", "$")
        if pattern and re.match(regex, url):
            rank = (len(pattern), kind == "allow")
            if best is None or rank > best[0]:
                best = (rank, kind)
    return best is None or best[1] == "allow"


class RobotsCardVariants(TestCase):
    def setUp(self):
        folder = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, {"CRON_TOKEN": "segredo-de-teste"}))
        self.app = create_app(dict(TESTING=True, SECRET_KEY="somente-no-teste", DATABASE=folder / "robots.db",
                                   APP_DATA_DIR=str(folder), PUBLIC_BASE_URL="https://bibliadebolso.com"))
        self.client = self.app.test_client()
        text = self.client.get("/robots.txt").get_data(as_text=True)
        group = text.split("User-agent: *", 1)[1]
        self.rules = [(line.split(":", 1)[0].lower(), line.split(":", 1)[1].strip()) for line in group.splitlines()
                      if line.startswith(("Allow:", "Disallow:"))]

    def test_variants_closed_clean_page_and_images_open(self):
        page = f"/cartao/{PSALM_23_1}"
        html = self.client.get(page).get_data(as_text=True)
        variants = set(re.findall(r'href="(/cartao/%d\?[^"]+)"' % PSALM_23_1, html))
        self.assertGreater(len(variants), 5)                     # a página leva a várias combinações
        for href in variants:
            self.assertFalse(allowed(self.rules, href.replace("&amp;", "&")), href)
        self.assertTrue(allowed(self.rules, page))
        images = re.findall(r'(/cartao/%d\.(?:png|jpg)\?[^"\s]+)' % PSALM_23_1, html)
        self.assertTrue(images)
        for src in images:
            self.assertTrue(allowed(self.rules, src.replace("&amp;", "&")), src)

    def test_sitemap_pages_and_images_stay_open(self):
        sitemap = self.client.get("/sitemap.xml").get_data(as_text=True)
        cards = [loc.removeprefix("https://bibliadebolso.com") for loc in re.findall(r"<loc>([^<]+)</loc>", sitemap)
                 if "/cartao" in loc]
        self.assertTrue(cards)
        for path in cards:
            self.assertTrue(allowed(self.rules, path.replace("&amp;", "&")), path)
        images = re.findall(r"<image:loc>([^<]+)</image:loc>", sitemap)
        self.assertTrue(any("/cartao/" in loc for loc in images))      # imagens dos cartões no próprio sitemap
        for loc in images:
            path = loc.removeprefix("https://bibliadebolso.com").replace("&amp;", "&")
            self.assertTrue(allowed(self.rules, path), path)

    def test_other_pages_with_query_are_not_affected(self):
        for url in ("/buscar?q=amor", "/biblia/PSA/23", "/cartoes", "/humor/ansioso", "/cartao"):
            self.assertTrue(allowed(self.rules, url), url)
        self.assertFalse(allowed(self.rules, "/biblia/versiculo/18022001"))     # regra antiga continua
