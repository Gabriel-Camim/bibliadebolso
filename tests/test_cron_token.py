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
