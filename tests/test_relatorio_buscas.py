"""Relatório semanal das visitas que chegam pela busca do Google (só às segundas, no relatório do WhatsApp)."""
import os
from datetime import date, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import metrics
import notify
from app import create_app
from core import get_db

MONDAY = datetime(2026, 12, 21, 9, 30, tzinfo=notify.BRT)       # segunda-feira
TUESDAY = datetime(2026, 12, 22, 9, 30, tzinfo=notify.BRT)


class GoogleWeekReport(TestCase):
    def setUp(self):
        folder = self.enterContext(TemporaryDirectory())
        self.app = create_app(dict(TESTING=True, SECRET_KEY="somente-teste", DATABASE=Path(folder) / "t.db",
                                   APP_DATA_DIR=folder, OWNER_GOOGLE_SUB="dono"))
        self.next_ts = 1_700_000_000

    def add(self, day, visitor, path, source="google", medium="busca", kind="view"):
        self.next_ts += 1
        with self.app.app_context():
            db = get_db()
            with db:
                db.execute("""INSERT INTO site_events(ts,day,hour,visitor,kind,path,source,medium)
                              VALUES(?,?,?,?,?,?,?,?)""", (self.next_ts, day.isoformat(), 10, visitor, kind, path, source, medium))

    def report(self, when):
        with self.app.app_context():
            return notify.report(get_db(), 0, now=when)

    def seed(self):
        monday = MONDAY.date()
        week = [monday - timedelta(days=i) for i in range(1, 8)]          # 14/12 (seg) a 20/12 (dom)
        before = [monday - timedelta(days=i) for i in range(8, 15)]       # 07/12 a 13/12
        # Semana passada: 6 visitas do Google.
        self.add(week[0], "a", "/biblia/PSA/91")
        self.add(week[0], "a", "/biblia/PSA/91")                          # recarregou: não conta de novo
        self.add(week[0], "a", "/humor/ansioso")                           # navegou depois de entrar: não é entrada
        self.add(week[1], "a", "/biblia/PSA/91")                           # outro dia, outro identificador do dia: conta
        self.add(week[2], "b", "/versiculos-sobre/ano-novo")
        self.add(week[3], "c", "/versiculos-sobre/ano-novo")
        self.add(week[4], "d", "/humor/ansioso")
        self.add(week[6], "e", "/")
        # Não contam: outras origens, anúncio com UTM, outro tipo de evento, o próprio dia do relatório.
        self.add(week[2], "f", "/biblia/JHN/3", source="facebook", medium="social")
        self.add(week[2], "g", "/biblia/JHN/3", source="direto", medium="")
        self.add(week[2], "h", "/loja", source="google", medium="cpc")
        self.add(week[2], "i", "/loja", kind="clique")
        self.add(monday, "j", "/biblia/JHN/3")
        # Semana anterior: 2 visitas do Google.
        self.add(before[0], "k", "/sobre")
        self.add(before[6], "l", "/biblia/JHN/3")
        self.add(before[6], "m", "/biblia/JHN/3", source="bing")

    def test_monday_report_has_the_google_week(self):
        self.seed()
        text = self.report(MONDAY)
        self.assertIn("🔎 Google, últimos 7 dias: 6 visitas (2 na semana anterior)", text)
        self.assertIn("Capítulos (/biblia): 2", text)
        self.assertIn("Temas (/versiculos-sobre): 2", text)
        self.assertIn("Sentimentos (/humor): 1", text)
        self.assertIn("Início (/): 1", text)
        self.assertNotIn("Outras", text)
        self.assertIn("· Salmo 91: 2", text)
        self.assertIn("· Versículos para o Ano Novo: 2", text)
        self.assertIn("· Versículos sobre ansiedade: 1", text)
        self.assertIn("· Início: 1", text)
        self.assertNotIn("João 3", text)
        # Grupos do maior para o menor; empate segue a ordem fixa (temas antes de capítulos).
        self.assertLess(text.index("Temas (/versiculos-sobre)"), text.index("Capítulos (/biblia)"))
        self.assertLess(text.index("Capítulos (/biblia)"), text.index("Sentimentos (/humor)"))
        self.assertLess(len(text), 900)       # o modelo do WhatsApp corta em 900 caracteres

    def test_tuesday_report_has_no_google_section(self):
        self.seed()
        text = self.report(TUESDAY)
        self.assertNotIn("Google", text)
        self.assertIn("Pedidos pagos hoje", text)

    def test_report_without_data(self):
        text = self.report(MONDAY)
        self.assertIn("🔎 Google, últimos 7 dias: 0 visitas (0 na semana anterior)", text)
        self.assertNotIn("Páginas que mais receberam gente", text)
        self.assertIn("Novas contas hoje: 0", text)
        self.assertNotIn("Google", self.report(TUESDAY))

    def test_unknown_pages_and_other_group(self):
        day = MONDAY.date() - timedelta(days=2)
        self.add(day, "x", "/sobre")
        self.add(day, "y", "/biblia/indice/GEN/1")
        with self.app.app_context():
            data = metrics.search_arrivals(get_db(), MONDAY.date())
        self.assertEqual(data["start"], date(2026, 12, 14))
        self.assertEqual(data["end"], date(2026, 12, 20))
        self.assertEqual([(g["label"], g["visits"]) for g in data["groups"]], [("Capítulos (/biblia)", 1), ("Outras", 1)])
        self.assertEqual({p["name"] for p in data["pages"]}, {"/sobre", "/biblia/indice/GEN/1"})

    def test_failure_in_the_count_keeps_the_report(self):
        with patch("metrics.search_arrivals", side_effect=RuntimeError("banco fora")):
            text = self.report(MONDAY)
        self.assertIn("Pedidos pagos hoje", text)
        self.assertNotIn("🔎 Google", text)

    def test_source_comes_from_the_session_first_touch(self):
        """A página de entrada leva a origem do Google, e as seguintes da mesma sessão também (sem Referer)."""
        client = self.app.test_client()
        self.assertEqual(client.get("/versiculos-sobre/ano-novo", headers={"Referer": "https://www.google.com/"}).status_code, 200)
        self.assertEqual(client.get("/humor/ansioso").status_code, 200)
        with self.app.app_context():
            db = get_db()
            rows = [tuple(r) for r in db.execute("SELECT path, source, medium FROM site_events WHERE kind='view' ORDER BY id")]
            self.assertEqual(rows, [("/versiculos-sobre/ano-novo", "google", "busca"), ("/humor/ansioso", "google", "busca")])
            data = metrics.search_arrivals(db, metrics.today() + timedelta(days=1))
        self.assertEqual(data["visits"], 1)
        self.assertEqual(data["pages"], [dict(path="/versiculos-sobre/ano-novo", name="Versículos para o Ano Novo", visits=1)])

    def test_scheduled_report_on_monday_brings_the_section(self):
        self.seed()
        sent = []
        client = self.app.test_client()
        with patch.dict(os.environ, {"CRON_TOKEN": "segredo-de-teste"}), \
                patch("notify.send_now", side_effect=lambda text: (sent.append(text) or True, "")), \
                patch("shop._brt_today", return_value=MONDAY):
            reply = client.get("/loja/tarefas?relatorio=auto", headers={"X-Cron-Token": "segredo-de-teste"})
        self.assertTrue(reply.json["relatorio"])
        self.assertIn("6 visitas (2 na semana anterior)", sent[0])

    def test_admin_metrics_page_shows_the_google_week(self):
        with self.app.app_context():
            db = get_db()
            with db:
                db.execute("INSERT INTO users(google_sub,email,name,phone_e164) VALUES('dono','dono@example.invalid','Dono','+5511987654321')")
        self.add(metrics.today() - timedelta(days=1), "a", "/biblia/PSA/23")
        self.add(metrics.today() - timedelta(days=1), "a", "", kind="human")      # o painel conta só gente
        owner = self.app.test_client()
        with owner.session_transaction() as saved:
            saved["user_id"] = 1
        html = owner.get("/ademir/metricas").get_data(as_text=True)
        self.assertIn("Chegadas pela busca do Google", html)
        self.assertIn("Salmo 23", html)
        self.assertIn("Capítulos (/biblia)", html)
