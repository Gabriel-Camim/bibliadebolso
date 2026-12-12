"""Seleção de versículos: o sorteio e o versículo do dia devem ser trechos inteiros e legíveis."""
import datetime
from unittest import TestCase

import daily_verses
import journey
import verse_quality as q


class VerseQuality(TestCase):
    def test_heading_and_stray_quotes_are_removed(self):
        self.assertEqual(q.clean("Um Salmo de Davi. O SENHOR é o meu pastor; nada me faltará."), "O SENHOR é o meu pastor; nada me faltará.")
        self.assertEqual(q.clean("Para o mestre de música. Um Salmo de Davi. Os céus declaram a glória de Deus."), "Os céus declaram a glória de Deus.")
        self.assertEqual(q.clean("O SENHOR lutará por vocês, e vocês ficarão quietos.”"), "O SENHOR lutará por vocês, e vocês ficarão quietos.")
        self.assertEqual(q.clean("deu o seu Filho unigênito , para que"), "deu o seu Filho unigênito, para que")

    def test_filters_reject_context_dependent_and_lists(self):
        self.assertFalse(q.good("Ele disse a eles que fossem embora daquele lugar e não voltassem mais."))
        self.assertFalse(q.good("Filhos de Judá: Er, Onã, Selá, Perez e Zera, que nasceram de Tamar em Canaã."))
        self.assertFalse(q.good("E o sacerdote oferecerá o holocausto sobre o altar do SENHOR na tenda."))
        self.assertTrue(q.good("Confie no SENHOR de todo o seu coração, e não se apoie no seu próprio entendimento."))

    def test_daily_list_is_clean_and_large_enough(self):
        refs = daily_verses.daily_refs()
        self.assertGreater(len(refs), 250)
        for ref in refs[::7]:
            with self.subTest(ref=ref):
                text = q.clean(journey.verse_by_reference(*ref)["text"])
                self.assertTrue(q.presentable(text))
                self.assertFalse(text.lower().startswith(("um salmo", "para o mestre")))

    def test_daily_verse_is_stable_per_day_and_varies(self):
        day = datetime.date(2026, 12, 11)
        self.assertEqual(journey.daily_verse(day)["id"], journey.daily_verse(day)["id"])
        ids = {journey.daily_verse(day + datetime.timedelta(days=n))["id"] for n in range(30)}
        self.assertGreater(len(ids), 25)

    def test_random_draw_is_presentable_and_avoids_repeat(self):
        last = None
        for _ in range(30):
            verse = q.random_presentable(last)
            self.assertNotEqual(verse["id"], last)
            self.assertTrue(q.presentable(verse["text"]) or q.good(verse["text"]), verse["reference"])
            last = verse["id"]
