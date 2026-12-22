"""Saúde do mapa do site: às segundas o relatório do dono lista as páginas do sitemap que falham, redirecionam,
demoram ou não têm título, descrição ou canônico próprio. As páginas são abertas por dentro (sem rede) e não contam
como visita."""
import os
import re
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from flask import redirect, request

import notify
import seo
from app import create_app
from core import get_db

ORIGIN = "https://biblia.example"
MAIN = ["/sobre", "/privacidade", "/termos"]
BIBLE = [f"/biblia/GEN/{n}" for n in range(1, 41)]


class FakeClock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now


def page(title="Título", description="Descrição da página.", canonical="own"):
    if canonical == "own":                   # como o base.html: canônico para o próprio endereço
        canonical = request.path
    head = f"<title>{title}</title>"
    if description is not None:
        head += f'<meta name="description" content="{description}">'
    if canonical:
        head += f'<link rel="canonical" href="{ORIGIN}{canonical}">'
    return f"<!doctype html><html><head>{head}</head><body><h1>x</h1></body></html>"


class SitemapHealth(TestCase):
    def setUp(self):
        folder = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, {"CRON_TOKEN": "segredo-de-teste"}))
        self.app = create_app({"TESTING": True, "SECRET_KEY": "somente-teste", "DATABASE": folder / "t.db",
                               "APP_DATA_DIR": str(folder), "PUBLIC_BASE_URL": ORIGIN})
        self.clock = FakeClock()
        self.enterContext(patch.object(seo, "_clock", self.clock))
        self.step = 0.0                      # segundos que cada página "leva" no relógio de mentira
        self.opened = []                     # páginas abertas pela conferência

        @self.app.before_request
        def advance():
            if request.environ.get("biblia.health_check"):
                self.opened.append(request.full_path.rstrip("?"))
                self.clock.now += self.step

        def broken():
            raise ZeroDivisionError

        def slow():
            self.clock.now += 3.2
            return page()

        self.app.add_url_rule("/teste/quebrada", "t_broken", broken)
        self.app.add_url_rule("/teste/redireciona", "t_redirect", lambda: redirect("/sobre"))
        self.app.add_url_rule("/teste/lenta", "t_slow", slow)
        self.app.add_url_rule("/teste/sem-descricao", "t_nodesc", lambda: page(description=""))
        self.app.add_url_rule("/teste/sem-titulo", "t_notitle", lambda: page(title="  ", description=None))
        self.app.add_url_rule("/teste/canonico", "t_canon", lambda: page(canonical="/outra"))
        self.app.add_url_rule("/teste/certa", "t_ok", lambda: page(canonical="/teste/certa"))
        self.app.add_url_rule("/teste/sem-canonico", "t_nocanon", lambda: page(canonical=None))
        self.client = self.app.test_client()

    def use_paths(self, paths):
        self.enterContext(patch.object(seo, "sitemap_paths", lambda: list(paths)))

    def check(self, **kwargs):
        with self.app.test_request_context("/loja/tarefas"):
            return seo.check_sitemap(**kwargs)

    # ── o que a conferência encontra ──

    def test_finds_errors_redirects_slow_pages_and_missing_tags(self):
        self.use_paths(MAIN + ["/teste/quebrada", "/teste/redireciona", "/teste/lenta", "/teste/sem-descricao",
                               "/teste/sem-titulo", "/teste/canonico", "/teste/certa", "/teste/sem-canonico",
                               "/nao-existe"])
        health = self.check()
        found = dict(health["problems"])
        self.assertEqual(found["/teste/quebrada"], ["erro 500 (ZeroDivisionError)"])
        self.assertEqual(found["/teste/redireciona"], ["redireciona para /sobre"])
        self.assertEqual(found["/teste/lenta"], ["lenta (3,2 s)"])
        self.assertEqual(found["/teste/sem-descricao"], ["sem descrição"])
        self.assertEqual(found["/teste/sem-titulo"], ["sem título", "sem descrição"])
        self.assertEqual(found["/teste/canonico"], ["canônico aponta para /outra"])
        self.assertEqual(found["/teste/sem-canonico"], ["sem canônico"])
        self.assertEqual(found["/nao-existe"], ["erro 404"])
        for fine in MAIN + ["/teste/certa"]:
            self.assertNotIn(fine, found)
        self.assertEqual(health["checked"], 12)
        self.assertFalse(health["stopped"])

    def test_a_real_500_answer_is_reported_too(self):
        self.app.config["PROPAGATE_EXCEPTIONS"] = False         # como na publicação: a página responde 500
        self.use_paths(MAIN + ["/teste/quebrada"])
        self.assertEqual(dict(self.check()["problems"]), {"/teste/quebrada": ["erro 500"]})

    def test_real_public_pages_have_no_false_alarm(self):
        with self.app.test_request_context("/"):
            main = seo._main_pages()
        self.use_paths(main + ["/trilhas/paz-para-a-mente", "/humor/ansioso", "/biblia/GEN/1", "/biblia/PSA/119?folha=2"])
        health = self.check()
        self.assertEqual(health["problems"], [])
        self.assertEqual(health["checked"], len(main) + 4)

    # ── tempo e rodízio ──

    def test_time_budget_stops_early(self):
        self.step = 1.0
        self.use_paths(MAIN + [f"/teste/certa?x={n}" for n in range(30)] + BIBLE)
        health = self.check(budget=20)
        self.assertTrue(health["stopped"])
        self.assertEqual(health["checked"], 20)                  # uma página por segundo, 20 s de orçamento
        self.assertEqual(health["total"], 3 + 30 + 40)
        # 3 s nas principais; das 17 s que sobram, metade fora da Bíblia (9 páginas) e o resto na Bíblia (8)
        self.assertEqual(health["bible_checked"], 8)

    def test_bible_rotates_and_the_whole_map_is_covered_over_the_weeks(self):
        self.step = 1.0
        self.use_paths(MAIN + BIBLE)
        weeks = []
        for _ in range(6):
            self.opened.clear()
            self.check(budget=10)
            weeks.append([p for p in self.opened if p.startswith("/biblia/")])
        self.assertEqual(weeks[0], BIBLE[:7])                   # 3 principais e 7 capítulos por rodada
        self.assertEqual(weeks[1], BIBLE[7:14])                 # a semana seguinte continua de onde parou
        self.assertTrue(set(weeks[0]).isdisjoint(weeks[1]))
        self.assertEqual(set().union(*weeks), set(BIBLE))       # 6 rodadas cobrem os 40 capítulos
        self.assertEqual(weeks[5][-2:], BIBLE[:2])              # e o rodízio recomeça do início
        for opened in weeks:
            self.assertTrue(opened)

    def test_main_pages_are_checked_every_run(self):
        self.step = 1.0
        self.use_paths(MAIN + [f"/teste/certa?x={n}" for n in range(30)])
        for _ in range(2):
            self.opened.clear()
            self.check(budget=8)
            self.assertEqual(self.opened[:3], MAIN)
            self.assertEqual(len(self.opened), 6)               # 3 principais + 3 (metade dos 5 s que sobram)

    def test_slow_main_pages_never_stall_the_other_groups(self):
        """Principais lentas não podem comer a parte das outras páginas: cada grupo anda pelo menos uma por rodada."""
        self.step = 4.0
        self.use_paths(MAIN + [f"/teste/certa?x={n}" for n in range(30)] + BIBLE)
        seen = set()
        for _ in range(3):
            self.opened.clear()
            health = self.check(budget=10)
            others = [p for p in self.opened if p.startswith("/teste/")]
            self.assertTrue(others)
            self.assertGreaterEqual(health["bible_checked"], 1)
            seen.update(others)
        self.assertEqual(len(seen), 3)                          # o rodízio das outras páginas também avança

    # ── nada do visitante é contado ──

    def test_nothing_is_written_to_site_events_or_reading_counters(self):
        with self.app.app_context():
            db = get_db()
            self.client.get("/sobre", headers={"User-Agent": "Mozilla/5.0 Firefox"})     # visita de verdade conta
            events = db.execute("SELECT count(*) FROM site_events").fetchone()[0]
            self.assertGreater(events, 0)
            metrics = list(map(tuple, db.execute("SELECT * FROM daily_metrics")))
        with self.app.test_request_context("/"):
            main = seo._main_pages()
        self.use_paths(main + ["/biblia/GEN/1"])
        self.assertIn("/", main)                                 # o início soma leituras para quem abre de verdade
        self.check()
        with self.app.app_context():
            db = get_db()
            self.assertEqual(db.execute("SELECT count(*) FROM site_events").fetchone()[0], events)
            self.assertEqual(list(map(tuple, db.execute("SELECT * FROM daily_metrics"))), metrics)

    # ── o sitemap continua o mesmo ──

    def test_sitemap_lists_exactly_the_shared_paths(self):
        xml = self.client.get("/sitemap.xml").get_data(as_text=True)
        listed = [p.replace("&amp;", "&") for p in re.findall(rf"<loc>{re.escape(ORIGIN)}(/[^<]*)</loc>", xml)]
        with self.app.test_request_context("/sitemap.xml"):
            paths = seo.sitemap_paths()
            main = seo._main_pages()
        self.assertEqual(listed, paths)
        self.assertEqual(paths[:len(main)], main)
        self.assertEqual(len(paths), len(set(paths)))
        self.assertTrue(xml.startswith('<?xml version="1.0" encoding="UTF-8"?><urlset '))
        self.assertGreater(sum(p.startswith("/biblia/") for p in paths), 4000)

    # ── relatório ──

    def cron(self, day):
        import shop
        when = datetime(2026, 12, day, 9, 30, tzinfo=shop.BRASILIA)
        sent = []
        with patch("shop._brt_today", return_value=when), patch("notify.configured", return_value=True), \
                patch("notify.send_now", side_effect=lambda text: (sent.append(text) or True, "")):
            answer = self.client.get("/loja/tarefas?relatorio=auto", headers={"X-Cron-Token": "segredo-de-teste"})
        self.assertEqual(answer.status_code, 200)
        return answer.json, sent

    def test_section_only_on_monday(self):
        self.use_paths(MAIN + ["/teste/quebrada", "/teste/lenta"])
        result, sent = self.cron(21)                             # segunda-feira
        self.assertEqual(len(sent), 1)
        self.assertIn("🩺 Mapa do site: 5 páginas conferidas, 2 com problema", sent[0])
        self.assertIn("· /teste/quebrada: erro 500 (ZeroDivisionError)", sent[0])
        self.assertIn("· /teste/lenta: lenta (3,2 s)", sent[0])
        self.assertEqual(result["mapa_do_site"], {"conferidas": 5, "problemas": 2, "segundos": 3.2})
        self.assertNotIn("/teste", str(result))                  # a resposta vai ao log público do GitHub: só números
        result, sent = self.cron(22)                             # terça
        self.assertEqual(len(sent), 1)
        self.assertNotIn("Mapa do site", sent[0])
        self.assertNotIn("mapa_do_site", result)

    def test_admin_button_report_has_no_section(self):
        with self.app.app_context():
            self.assertNotIn("Mapa do site", notify.report(get_db(), False))

    def test_a_failed_check_never_blocks_the_report(self):
        with patch("seo.check_sitemap", side_effect=RuntimeError("quebrou")), self.assertLogs(level="WARNING"):
            result, sent = self.cron(21)
        self.assertTrue(result["relatorio"])
        self.assertIn("🩺 Mapa do site: a conferência falhou (RuntimeError)", sent[0])

    def test_check_runs_once_per_monday_even_if_the_send_is_retried(self):
        import shop
        self.use_paths(MAIN)
        when = datetime(2026, 12, 21, 9, 30, tzinfo=shop.BRASILIA)
        with patch("shop._brt_today", return_value=when), patch("notify.configured", return_value=True), \
                patch("notify.send_now", return_value=(False, "fora do ar")), \
                patch("seo.check_sitemap", wraps=seo.check_sitemap) as check, self.assertLogs(level="WARNING"):
            for _ in range(2):
                self.client.get("/loja/tarefas?relatorio=auto", headers={"X-Cron-Token": "segredo-de-teste"})
        self.assertEqual(check.call_count, 1)

    def test_no_check_without_whatsapp(self):
        import shop
        when = datetime(2026, 12, 21, 9, 30, tzinfo=shop.BRASILIA)
        with patch("shop._brt_today", return_value=when), patch("seo.check_sitemap") as check:
            self.client.get("/loja/tarefas?relatorio=auto", headers={"X-Cron-Token": "segredo-de-teste"})
        check.assert_not_called()

    def test_lines_are_short(self):
        self.assertEqual(notify.sitemap_health_lines(None), [])
        ok = notify.sitemap_health_lines({"checked": 812, "problems": []})
        self.assertEqual(ok, ["🩺 Mapa do site: 812 páginas conferidas, todas ok"])
        many = [(f"/biblia/XYZ/{n}" + "/longo" * 20, ["erro 500", "sem descrição", "lenta (3,2 s)"]) for n in range(9)]
        lines = notify.sitemap_health_lines({"checked": 1234, "problems": many})
        self.assertEqual(lines[0], "🩺 Mapa do site: 1.234 páginas conferidas, 9 com problema")
        self.assertEqual(len(lines), 7)
        self.assertEqual(lines[-1], "· e mais 4")
        self.assertTrue(all(len(line) <= 110 for line in lines))
        with self.app.app_context():
            text = notify.report(get_db(), False, sitemap_health={"checked": 1234, "problems": many})
        self.assertLess(len(text), 900)

    def test_main_pages_cut_by_the_budget_still_come_through_the_rotation(self):
        """Se o tempo acaba no meio das principais, as que faltaram aparecem pelo rodízio nas semanas seguintes."""
        self.step = 4.0
        self.use_paths(MAIN + [f"/teste/certa?x={n}" for n in range(5)])
        seen = set()
        for _ in range(6):
            self.opened.clear()
            self.check(budget=6)                                 # só dá tempo de 2 das 3 principais
            seen.update(self.opened)
        self.assertTrue(set(MAIN) <= seen)

