"""Confere a busca contra as passagens reais da edição, inclusive a paginação."""
import re
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from app import create_app


class BibleSearch(TestCase):
    @classmethod
    def setUpClass(cls):
        folder = cls.enterClassContext(TemporaryDirectory())
        cls.client = create_app(dict(TESTING=True, SECRET_KEY="teste",
                                     DATABASE=Path(folder) / "busca.db")).test_client()

    def search(self, **options):
        return self.client.get("/buscar", query_string=options)

    def test_real_words_highlight_accents_and_preserve_book_scope(self):
        html = self.search(q="fe", livro="HEB").get_data(as_text=True)
        self.assertIn("<mark>fé</mark>", html.lower())
        titles = re.findall(r'<h3><a[^>]+>(.*?)</a>', html)
        self.assertTrue(titles and all(ref.startswith("Hebreus ") for ref in titles))
        # Cada passagem atende a ambas as palavras, conservando o texto original.
        results = self.search(q="bom pastor").get_data(as_text=True).lower()
        self.assertIn("<mark>bom</mark>", results)
        self.assertIn("<mark>pastor</mark>", results)

    def test_exact_reference_and_invalid_reference(self):
        self.assertEqual(self.search(q="Jo 3:16").location, "/biblia/JHN/3?versiculo=16#v16")
        self.assertIn("Confira o capítulo", self.search(q="João 999").get_data(as_text=True))

    def test_paging_separates_hits_and_does_not_advance_past_the_end(self):
        def ids(page):
            return set(re.findall(r'/estudar/(\d+)', self.search(q="paz", pagina=page).get_data(as_text=True)))
        first, second = ids(1), ids(2)
        self.assertEqual((len(first), len(second)), (10, 10))
        self.assertFalse(first & second)
        self.assertEqual(self.search(q="paz", pagina=9000).status_code, 404)
        self.assertEqual(self.search(q="paz", livro="ZZ").status_code, 404)

    def test_no_results_or_only_stopwords(self):
        self.assertIn("Nenhuma passagem", self.search(q="oliveira xxyzq").get_data(as_text=True))
        self.assertIn("Inclua uma palavra", self.search(q="de e para").get_data(as_text=True))
