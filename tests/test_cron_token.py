"""O agendador manda o token no cabeçalho, fora dos registros de acesso."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from app import create_app


class CronToken(TestCase):
    def setUp(self):
        folder = self.enterContext(TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, {"CRON_TOKEN": "segredo-de-teste"}))
        self.client = create_app(dict(TESTING=True, SECRET_KEY="teste",
                                      DATABASE=Path(folder) / "cron.db")).test_client()

    def test_header_token_runs_the_tasks(self):
        result = self.client.get("/loja/tarefas", headers={"X-Cron-Token": "segredo-de-teste"})
        self.assertEqual(result.status_code, 200)
        self.assertLessEqual({"emails", "reminders"}, set(result.json))

    def test_old_query_token_still_works(self):
        self.assertEqual(self.client.get("/loja/tarefas?token=segredo-de-teste").status_code, 200)

    def test_wrong_or_missing_token_is_not_found(self):
        self.assertEqual(self.client.get("/loja/tarefas").status_code, 404)
        self.assertEqual(self.client.get("/loja/tarefas", headers={"X-Cron-Token": "outro"}).status_code, 404)
        self.assertEqual(self.client.get("/loja/tarefas", headers={"X-Cron-Token": "ção"}).status_code, 404)

    def test_community_route_takes_the_header_too(self):
        self.assertEqual(self.client.get("/comunidade/tarefas", headers={"X-Cron-Token": "segredo-de-teste"}).status_code, 200)
        self.assertEqual(self.client.get("/comunidade/tarefas?token=segredo-de-teste").status_code, 200)
        self.assertEqual(self.client.get("/comunidade/tarefas", headers={"X-Cron-Token": "outro"}).status_code, 404)

    def test_without_cron_token_configured_nothing_runs(self):
        with patch.dict(os.environ, {"CRON_TOKEN": ""}):
            self.assertEqual(self.client.get("/loja/tarefas", headers={"X-Cron-Token": ""}).status_code, 404)


class DailyReportOnce(TestCase):
    """Com ?relatorio=auto, o relatório sai uma vez por dia, na primeira rotina a partir das 8h de Brasília."""
    def setUp(self):
        folder = self.enterContext(TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, {"CRON_TOKEN": "segredo-de-teste"}))
        self.client = create_app(dict(TESTING=True, SECRET_KEY="teste",
                                      DATABASE=Path(folder) / "cron.db")).test_client()
        self.sent = []
        self.enterContext(patch("notify.send_now", side_effect=lambda text: (self.sent.append(text) or True, "")))

    def call(self, hour, day=22, wanted="auto"):
        from datetime import datetime

        import shop
        when = datetime(2026, 12, day, hour, 30, tzinfo=shop.BRASILIA)
        with patch("shop._brt_today", return_value=when):
            return self.client.get(f"/loja/tarefas?relatorio={wanted}", headers={"X-Cron-Token": "segredo-de-teste"})

    def test_before_eight_no_report(self):
        self.assertNotIn("relatorio", self.call(7).json)
        self.assertEqual(self.sent, [])

    def test_first_run_after_eight_sends_once(self):
        self.assertTrue(self.call(9).json["relatorio"])
        self.assertNotIn("relatorio", self.call(14).json)
        self.assertEqual(len(self.sent), 1)

    def test_next_day_sends_again(self):
        self.call(8)
        self.call(10, day=23)
        self.assertEqual(len(self.sent), 2)

    def test_failed_send_tries_again_later(self):
        with patch("notify.send_now", return_value=(False, "fora do ar")):
            with self.assertLogs(level="WARNING") as logs:
                result = self.call(9).json
            self.assertFalse(result["relatorio"])
            self.assertNotIn("relatorio_erro", result)
            self.assertIn("fora do ar", "\n".join(logs.output))
        self.assertTrue(self.call(10).json["relatorio"])

    def test_forced_report_still_works(self):
        self.call(9)
        self.assertTrue(self.call(15, wanted="1").json["relatorio"])
        self.assertEqual(len(self.sent), 2)
