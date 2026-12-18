"""Caminho de Belém: calendário, janelas, acender e convite."""
import unittest
from datetime import date
from unittest import mock

from tests.test_fable_round import Base


class NatalTest(Base):
    def on(self, day):
        patcher = mock.patch("journey.today", return_value=day)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_every_window_has_a_real_verse(self):
        import natal
        with self.app.app_context():
            for day in range(1, 26):
                item = natal.window(day)
                self.assertTrue(item["text"], day)
                self.assertTrue(item["reference"][0].isalnum(), day)
                self.assertIn(item["reference"].split(":")[0].rsplit(" ", 1)[0], item["passage"], day)   # o destaque está na passagem

    def test_december_opens_one_window_a_day(self):
        self.on(date(2026, 12, 18))
        html = self.guest.get("/natal").get_data(as_text=True)
        self.assertIn("Abrir a janela de hoje", html)
        self.assertIn("Faltam 7 dias para o Natal", html)
        self.assertIn('href="/natal/18"', html)
        self.assertNotIn('href="/natal/19"', html)
        self.assertEqual(html.count("nt-w locked"), 7)
        closed = self.guest.get("/natal/19").get_data(as_text=True)
        self.assertIn("ainda está fechada", closed)
        self.assertIn('content="noindex"', closed)
        self.assertNotIn("O amanhecer do alto", closed)            # o conteúdo da janela fechada não vaza
        self.assertEqual(self.guest.get("/natal/26").status_code, 404)
        self.assertEqual(self.guest.get("/natal/0").status_code, 404)

    def test_out_of_season_everything_reads_but_nothing_lights(self):
        self.on(date(2027, 3, 10))
        html = self.guest.get("/natal").get_data(as_text=True)
        self.assertNotIn("nt-w locked", html)
        self.assertIn("voltam a acender em 1º de dezembro", html)
        door = self.member.get("/natal/25").get_data(as_text=True)
        self.assertIn("O Verbo se fez carne", door)
        self.assertNotIn("Acender esta janela", door)
        self.assertEqual(self.member.post("/natal/25", data={"csrf_token": "tok"}).status_code, 403)

    def test_lighting_counts_in_the_journey_once(self):
        import natal
        from core import get_db
        self.on(date(2026, 12, 18))
        token = "tok"
        response = self.member.post("/natal/18", data={"csrf_token": token})
        self.assertEqual(response.status_code, 303)
        self.assertIn("/natal?acesa=18#j18", response.headers["Location"])
        self.member.post("/natal/18", data={"csrf_token": token})            # repetir não pontua de novo
        self.member.post("/natal/3", data={"csrf_token": token})             # janela atrasada: vale, mas pouco
        self.assertEqual(self.member.post("/natal/19", data={"csrf_token": token}).status_code, 403)   # fechada
        with self.app.app_context():
            rows = get_db().execute("SELECT ref, xp, day FROM journey_events WHERE kind='natal' ORDER BY ref").fetchall()
        self.assertEqual([tuple(r) for r in rows], [("2026-18", 10, "2026-12-18"), ("2026-3", natal.CATCH_UP_XP, "2026-12-18")])
        html = self.member.get("/natal").get_data(as_text=True)
        self.assertEqual(html.count('class="nt-w lit'), 2)
        self.assertIn("<strong data-natal-count>2</strong> de 25 janelas acesas", html)
        self.assertIn("Janela acesa", self.member.get("/natal/18").get_data(as_text=True))

    def test_visitor_is_sent_to_sign_in_instead_of_losing_the_click(self):
        self.on(date(2026, 12, 18))
        page = self.guest.get("/natal/18").get_data(as_text=True)
        self.assertIn('data-natal-light="18"', page)                         # sem conta: acende no aparelho
        with self.guest.session_transaction() as s:
            s["_csrf"] = "tok"
        token = "tok"
        response = self.guest.post("/natal/18", data={"csrf_token": token})
        self.assertEqual(response.status_code, 302)
        self.assertIn("/entrar", response.headers["Location"])

    def test_invitation_only_in_december(self):
        self.on(date(2026, 12, 18))
        self.assertIn("A janela de hoje está esperando", self.member.get("/hoje").get_data(as_text=True))
        self.assertIn("natal-invite", self.guest.get("/").get_data(as_text=True))
        self.member.post("/natal/18", data={"csrf_token": "tok"})
        self.assertIn("Janela de hoje acesa", self.member.get("/hoje").get_data(as_text=True))

    def test_no_invitation_the_rest_of_the_year(self):
        self.on(date(2026, 6, 2))
        self.assertNotIn("natal-invite", self.member.get("/hoje").get_data(as_text=True))
        self.assertNotIn("natal-invite", self.guest.get("/").get_data(as_text=True))

    def test_after_christmas_the_late_windows_can_still_be_lit(self):
        self.on(date(2026, 12, 28))
        html = self.member.get("/natal").get_data(as_text=True)
        self.assertNotIn("nt-w locked", html)
        self.assertIn("Até o dia 31", html)
        self.assertEqual(self.member.post("/natal/25", data={"csrf_token": "tok"}).status_code, 303)

    def test_listed_in_sitemap_and_quick_search(self):
        self.assertIn("/natal/25</loc>", self.guest.get("/sitemap.xml").get_data(as_text=True))
        self.assertIn("/natal", [p["u"] for p in self.guest.get("/atalhos.json").get_json()["pages"]])


if __name__ == "__main__":
    unittest.main()
