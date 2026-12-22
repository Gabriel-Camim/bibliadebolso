"""Páginas de datas cristãs: abrem 30 dias antes da data, ficam no ar depois e destacam a data mais próxima."""
import os
import re
from datetime import date, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import datas_cristas
from app import create_app
from journey import verse_by_reference
from journey_content import THEME_BY_SLUG, THEMES

ORIGIN = "https://biblia.example"


class Calendar(TestCase):
    def test_easter_known_years(self):
        for year, day in ((2024, date(2024, 3, 31)), (2025, date(2025, 4, 20)), (2026, date(2026, 4, 5)),
                          (2027, date(2027, 3, 28)), (2028, date(2028, 4, 16)), (2038, date(2038, 4, 25))):
            self.assertEqual(datas_cristas.easter(year), day, year)

    def test_dates_around_easter_2027(self):
        occ = datas_cristas.occurrence
        self.assertEqual(occ("quaresma", 2027), date(2027, 2, 10))
        self.assertEqual(occ("sexta-feira-santa", 2027), date(2027, 3, 26))
        self.assertEqual(occ("pentecostes", 2027), date(2027, 5, 16))
        self.assertEqual(occ("corpus-christi", 2027), date(2027, 5, 27))
        self.assertEqual(occ("quaresma", 2027).weekday(), 2)          # quarta-feira
        self.assertEqual(occ("corpus-christi", 2027).weekday(), 3)    # quinta-feira

    def test_brazilian_mothers_fathers_and_pastors_day(self):
        occ = datas_cristas.occurrence
        self.assertEqual(occ("dia-das-maes", 2026), date(2026, 5, 10))
        self.assertEqual(occ("dia-das-maes", 2027), date(2027, 5, 9))
        self.assertEqual(occ("dia-dos-pais", 2026), date(2026, 8, 9))
        self.assertEqual(occ("dia-dos-pais", 2027), date(2027, 8, 8))
        self.assertEqual(occ("dia-do-pastor", 2027), date(2027, 6, 13))
        self.assertEqual(occ("dia-das-maes", 2030), date(2030, 5, 12))   # 1º de maio num domingo não conta

    def test_go_live_is_30_days_before_the_first_date_after_launch(self):
        self.assertEqual(datas_cristas.live_from("natal"), date(2026, 11, 25))
        self.assertEqual(datas_cristas.live_from("ano-novo"), date(2026, 12, 2))
        self.assertEqual(datas_cristas.live_from("pascoa"), date(2027, 2, 26))
        self.assertTrue(datas_cristas.published("natal", datas_cristas.LAUNCH_DATE))
        self.assertFalse(datas_cristas.published("pascoa", datas_cristas.LAUNCH_DATE))

    def test_date_line_in_portuguese(self):
        line = datas_cristas.date_line
        self.assertEqual(line("pascoa", date(2027, 1, 5)), "Páscoa de 2027: domingo, 28 de março")
        self.assertEqual(line("ano-novo", date(2026, 12, 22)), "Ano Novo de 2027: sexta-feira, 1º de janeiro")
        self.assertEqual(line("quaresma", date(2027, 1, 5)), "Quarta-feira de Cinzas de 2027: 10 de fevereiro")
        self.assertEqual(line("pascoa", date(2027, 3, 28)), "Páscoa de 2027: domingo, 28 de março")
        self.assertEqual(line("pascoa", date(2027, 3, 29)), "Páscoa de 2028: domingo, 16 de abril")

    def test_every_theme_is_seasonal_and_every_reference_is_a_verse(self):
        self.assertLessEqual(set(datas_cristas.SEASONS), set(THEME_BY_SLUG))
        for slug, title, short, intro, refs in THEMES:
            self.assertTrue(10 <= len(refs) <= 15, slug)
            self.assertEqual(len(set(refs)), len(refs), slug)
            ids = []
            for ref in refs:
                verse = verse_by_reference(*ref)
                self.assertIsNotNone(verse, (slug, ref))
                ids.append(verse["id"])
            self.assertEqual(len(set(ids)), len(ids), slug)
            self.assertTrue(title.startswith("Versículos para "), title)
            self.assertEqual(intro.count(". "), 1, slug)


class SeasonalPages(TestCase):
    def setUp(self):
        folder = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, {"CRON_TOKEN": "segredo-de-teste"}))
        self.app = create_app({"TESTING": True, "SECRET_KEY": "somente-teste", "DATABASE": folder / "t.db",
                               "APP_DATA_DIR": str(folder), "PUBLIC_BASE_URL": ORIGIN})
        self.client = self.app.test_client()
        self.day = date(2026, 12, 22)
        self.enterContext(patch("journey.today", side_effect=lambda: self.day))

    def status(self, slug):
        return self.client.get(f"/versiculos-sobre/{slug}").status_code

    def test_publish_window(self):
        easter = date(2027, 3, 28)
        self.day = easter - timedelta(days=31)
        self.assertEqual(self.status("pascoa"), 404)
        self.assertNotIn("/versiculos-sobre/pascoa", self.client.get("/versiculos-sobre").get_data(as_text=True))
        self.day = easter - timedelta(days=30)
        self.assertEqual(self.status("pascoa"), 200)
        self.day = easter
        page = self.client.get("/versiculos-sobre/pascoa").get_data(as_text=True)
        self.assertIn("Páscoa de 2027: domingo, 28 de março", page)
        self.day = easter + timedelta(days=200)
        self.assertEqual(self.status("pascoa"), 200)
        self.day = date(2029, 1, 1)
        self.assertEqual(self.status("pascoa"), 200)

    def test_sitemap_has_only_published_themes(self):
        sitemap = self.client.get("/sitemap.xml").get_data(as_text=True)
        self.assertIn(f"<loc>{ORIGIN}/versiculos-sobre/natal</loc>", sitemap)
        self.assertIn(f"<loc>{ORIGIN}/versiculos-sobre/ano-novo</loc>", sitemap)
        for slug in ("pascoa", "quaresma", "dia-das-maes", "dia-dos-pais", "dia-do-pastor", "pentecostes"):
            self.assertNotIn(f"/versiculos-sobre/{slug}<", sitemap)
            self.assertEqual(self.status(slug), 404)
        self.day = date(2027, 9, 1)
        sitemap = self.client.get("/sitemap.xml").get_data(as_text=True)
        for slug in datas_cristas.SEASONS:
            self.assertIn(f"<loc>{ORIGIN}/versiculos-sobre/{slug}</loc>", sitemap)

    def test_published_pages_show_every_verse(self):
        self.day = date(2027, 9, 1)
        for slug, title, *_rest, refs in THEMES:
            page = self.client.get(f"/versiculos-sobre/{slug}").get_data(as_text=True)
            self.assertIn(f"<h1>{title}</h1>", page)
            self.assertEqual(page.count('class="card verse-card"'), len(refs), slug)

    def test_highlight_shows_the_nearest_upcoming_date_first(self):
        page = self.client.get("/versiculos-sobre").get_data(as_text=True)
        items = re.findall(r'<li( class="theme-soon")?><a href="/versiculos-sobre/([a-z-]+)">(?:<small>(.*?)</small>)?',
                           page)
        self.assertEqual(items[0], (' class="theme-soon"', "natal", "Em breve: Natal, sexta-feira, 25 de dezembro"))
        self.assertEqual(page.count('class="theme-soon"'), 1)
        self.day = date(2026, 12, 25)
        humor = self.client.get("/humor").get_data(as_text=True)
        self.assertIn("<small>Hoje é Natal</small>Versículos para o Natal", humor)
        self.day = date(2026, 12, 26)
        page = self.client.get("/humor/ansioso").get_data(as_text=True)
        self.assertIn("<small>Em breve: Ano Novo, sexta-feira, 1º de janeiro</small>", page)
        self.day = date(2027, 3, 25)        # sexta-feira santa antes da Páscoa
        page = self.client.get("/versiculos-sobre").get_data(as_text=True)
        self.assertIn('<li class="theme-soon"><a href="/versiculos-sobre/sexta-feira-santa">'
                      "<small>Em breve: Sexta-feira Santa, 26 de março</small>", page)
        self.day = date(2027, 9, 1)         # nenhuma data nos próximos 30 dias: nada destacado
        self.assertNotIn("theme-soon", self.client.get("/versiculos-sobre").get_data(as_text=True))

    def test_ano_novo_keeps_its_address(self):
        response = self.client.get("/versiculos-sobre/ano-novo")
        self.assertEqual(response.status_code, 200)
        page = response.get_data(as_text=True)
        self.assertIn("<h1>Versículos para o Ano Novo</h1>", page)
        self.assertIn("Ano Novo de 2027: sexta-feira, 1º de janeiro", page)

    def test_scheduler_lists_pages_that_opened_today(self):
        headers = {"X-Cron-Token": "segredo-de-teste"}
        result = self.client.get("/loja/tarefas", headers=headers).json
        self.assertEqual(result["datas_cristas"], [])
        self.day = date(2027, 2, 26)
        result = self.client.get("/loja/tarefas", headers=headers).json
        self.assertEqual(result["datas_cristas"], ["/versiculos-sobre/pascoa"])
        self.day = date(2028, 3, 17)        # no ano seguinte a página já estava no ar: não abre de novo
        self.assertEqual(self.client.get("/loja/tarefas", headers=headers).json["datas_cristas"], [])
