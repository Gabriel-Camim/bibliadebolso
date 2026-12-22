"""Verifica os atalhos com os textos e as páginas da edição instalada."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from app import create_app
from bible_browser import _contents


class BibleJump(TestCase):
    def setUp(self):
        folder = self.enterContext(TemporaryDirectory())
        self.client = create_app(dict(TESTING=True, SECRET_KEY="teste",
                                      DATABASE=Path(folder) / "jump.db")).test_client()

    def test_reference_names_and_accented_abbreviations(self):
        cases = {"João 3:16": "/biblia/JHN/3?versiculo=16#v16",
                 "Jo 3,16": "/biblia/JHN/3?versiculo=16#v16",
                 "Jó 3:16": "/biblia/JOB/3?versiculo=16#v16",
                 "1 Co 13:4": "/biblia/1CO/13?versiculo=4#v4",
                 "Salmo 151": "/biblia/PS2/1", "Salmo 151 1": "/biblia/PS2/1", "Salmos": "/biblia/PSA/1",
                 "Êxodo 2": "/biblia/EXO/2"}
        for query, url in cases.items():
            with self.subTest(query=query):
                result = self.client.get("/biblia/localizar", query_string={"q":query})
                self.assertEqual(result.location, url)

    def test_reference_written_with_dot_space_or_range(self):
        """"Jo 3.16" (o jeito mais comum no Brasil), "Jo 3 16" e trechos como "Mt 5:3-12" abrem a passagem,
        no índice da Bíblia e em /buscar, em vez de virar uma busca pela palavra "jo"."""
        cases = {"Jo 3.16": "/biblia/JHN/3?versiculo=16#v16",
                 "jo 3 16": "/biblia/JHN/3?versiculo=16#v16",
                 "1Co 13.4": "/biblia/1CO/13?versiculo=4#v4",
                 "1 Co 13 4": "/biblia/1CO/13?versiculo=4#v4",
                 "1 Jo 4 8": "/biblia/1JN/4?versiculo=8#v8",
                 "Jó 3 16": "/biblia/JOB/3?versiculo=16#v16",
                 "Mt 5:3-12": "/biblia/MAT/5?versiculo=3#v3",
                 "Jo 3:16–18": "/biblia/JHN/3?versiculo=16#v16",
                 "Rm 8.28 a 30": "/biblia/ROM/8?versiculo=28#v28",
                 "Apocalipse 22.21": "/biblia/REV/22?versiculo=21#v21"}
        for query, url in cases.items():
            with self.subTest(query=query):
                index = self.client.get("/biblia/localizar", query_string={"q":query}, headers={"Accept":"application/json"})
                self.assertEqual(index.json.get("url"), url)
                self.assertEqual(self.client.get("/buscar", query_string={"q":query}).location, url)
        # Números depois de uma palavra comum continuam sendo busca por palavra.
        words = self.client.get("/biblia/localizar", query_string={"q":"amor 1"}, headers={"Accept":"application/json"})
        self.assertEqual(words.json["words"], ["amor"])

    def test_pages_and_invalid_references(self):
        last = _contents()[2][-1]
        total = f"{last.number:,}".replace(",", ".")
        headers = {"Accept":"application/json"}
        result = self.client.get("/biblia/localizar", query_string={"q":"Página " + total}, headers=headers)
        self.assertEqual(result.json["url"], f"/biblia/{last.book}/{last.chapter}?folha={last.local}")
        for query in ("Página 0", str(last.number+1), "João 3:170", "João 99", "de", "Jo 3.170", "Ap 22 22"):
            with self.subTest(query=query):
                error = self.client.get("/biblia/localizar", query_string={"q":query}, headers=headers)
                self.assertEqual(error.status_code, 422)
                self.assertTrue(error.json["message"])


class WordsInIndex(TestCase):
    """Uma palavra no índice mostra os primeiros versículos sem sair da página."""
    def setUp(self):
        folder = self.enterContext(TemporaryDirectory())
        self.client = create_app(dict(TESTING=True, SECRET_KEY="teste",
                                      DATABASE=Path(folder) / "words.db")).test_client()

    def test_word_returns_first_verses_as_json(self):
        result = self.client.get("/biblia/localizar", query_string={"q":"Oliveira"},
                                 headers={"Accept":"application/json"})
        self.assertEqual(result.status_code, 200)
        data = result.json
        self.assertEqual(data["words"], ["oliveira"])
        self.assertTrue(1 <= len(data["results"]) <= 5)
        self.assertGreaterEqual(data["total"], len(data["results"]))
        self.assertEqual(data["more"], "/buscar?q=Oliveira")
        first = data["results"][0]
        self.assertTrue(first["url"].startswith("/biblia/versiculo/"))
        self.assertIn("oliveira", first["text"].lower())
        self.assertRegex(first["reference"], r"\d+:\d+$")

    def test_word_without_javascript_goes_to_full_search(self):
        result = self.client.get("/biblia/localizar", query_string={"q":"bom pastor"})
        self.assertEqual(result.status_code, 302)
        self.assertEqual(result.location, "/buscar?q=bom+pastor")

    def test_word_with_no_match_returns_empty_list(self):
        result = self.client.get("/biblia/localizar", query_string={"q":"xyzwq"},
                                 headers={"Accept":"application/json"})
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.json["results"], [])

    def test_references_still_open_the_passage(self):
        result = self.client.get("/biblia/localizar", query_string={"q":"João 3:16"},
                                 headers={"Accept":"application/json"})
        self.assertEqual(result.json["url"], "/biblia/JHN/3?versiculo=16#v16")
        self.assertNotIn("results", result.json)

    def test_index_form_mentions_words(self):
        page = self.client.get("/biblia/GEN/1").get_data(as_text=True)
        self.assertIn("Buscar passagem, página ou palavra", page)
        self.assertIn("data-jump-results", page)
