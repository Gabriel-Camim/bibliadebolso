"""Todo versículo da Bíblia precisa estar numa página que o Google guarda (canônica e no sitemap).

Antes, todas as folhas de um capítulo declaravam como canônico o começo do capítulo, que só traz a primeira
abertura (uns dez versículos). João 3:16 ficava fora de tudo o que o Google indexa.
"""
import re
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from app import create_app

ORIGIN = "https://biblia.example"


def canonical(page):
    return re.search(r'<link rel="canonical" href="([^"]+)"', page).group(1).removeprefix(ORIGIN)


def own_verses(page):
    """Números dos versículos do capítulo pedido (os de outro capítulo na mesma abertura têm outro id)."""
    return {int(n) for n in re.findall(r'<li id="v(\d+)"', page)}


class ChapterSpreadsAreIndexable(TestCase):
    def setUp(self):
        folder = Path(self.enterContext(TemporaryDirectory()))
        self.app = create_app({"TESTING": True, "SECRET_KEY": "somente-teste", "DATABASE": folder / "t.db",
                               "APP_DATA_DIR": str(folder), "PUBLIC_BASE_URL": ORIGIN})
        self.client = self.app.test_client()
        sitemap = self.client.get("/sitemap.xml").get_data(as_text=True)
        self.sitemap = [p.replace("&amp;", "&") for p in re.findall(rf"<loc>{re.escape(ORIGIN)}(/[^<]*)</loc>", sitemap)]

    def test_famous_verse_points_to_a_page_that_shows_it(self):
        page = self.client.get("/biblia/JHN/3?versiculo=16").get_data(as_text=True)
        target = canonical(page)
        self.assertNotEqual(target, "/biblia/JHN/3")                 # o começo do capítulo não traz o versículo 16
        self.assertIn(target, self.sitemap)
        shown = self.client.get(target).get_data(as_text=True)
        self.assertEqual(canonical(shown), target)                     # a página aponta para si mesma
        self.assertIn(16, own_verses(shown))
        self.assertIn("Porque Deus amou o mundo", shown)
        title = re.search(r"<title>([^<]+)</title>", shown).group(1)
        self.assertRegex(title, r"^João 3:\d+-\d+ ")                   # o título diz quais versículos a página traz
        self.assertNotIn("Leia João 3 na Bíblia de Bolso.\"", shown)   # a descrição traz o texto, não só a referência

    def test_both_leaves_of_a_spread_share_one_address(self):
        target = canonical(self.client.get("/biblia/JHN/3?versiculo=16").get_data(as_text=True))
        number = int(target.rsplit("=", 1)[1])
        pair = {canonical(self.client.get(f"/biblia/JHN/3?folha={n}").get_data(as_text=True)) for n in (number, number + 1)}
        self.assertEqual(pair, {target})
        self.assertNotIn(f"/biblia/JHN/3?folha={number + 1}", self.sitemap)
        self.assertEqual(len(self.sitemap), len(set(self.sitemap)))

    def test_every_verse_of_long_chapters_is_on_a_listed_page(self):
        for chapter, total in (("JHN/3", 36), ("PSA/119", 176)):
            listed = [p for p in self.sitemap if p == f"/biblia/{chapter}" or p.startswith(f"/biblia/{chapter}?")]
            seen = set()
            for path in listed:
                page = self.client.get(path).get_data(as_text=True)
                self.assertEqual(canonical(page), path)
                seen |= own_verses(page)
            self.assertEqual(seen, set(range(1, total + 1)), chapter)
