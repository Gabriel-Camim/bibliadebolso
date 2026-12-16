"""Calculadora de custos: preços conferidos, preços salvos no painel e cotação PTAX do Banco Central."""
import json
import time
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from app import create_app
from core import get_db
import telemetry


class FakeResponse:
    def __init__(self, status, payload):
        self.status_code, self._payload = status, payload

    def json(self):
        return self._payload


class CustosTest(unittest.TestCase):
    def setUp(self):
        directory = Path(self.enterContext(TemporaryDirectory()))
        self.app = create_app(dict(TESTING=True, SECRET_KEY="somente-no-teste-1234567890", DATABASE=directory / "t.sqlite3",
                                   APP_DATA_DIR=str(directory), OWNER_GOOGLE_SUB="dono"))
        self.ctx = self.app.app_context()
        self.ctx.push()
        self.addCleanup(self.ctx.pop)
        self.db = get_db()

    def save_raw(self, key, value):
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO ai_settings(key,value) VALUES(?,?)", (key, json.dumps(value)))
        telemetry._cache["values"] = None

    def test_elevenlabs_prices_follow_the_api_table_and_v4_turbo_exists(self):
        prices = telemetry.settings(self.db, fresh=True)["prices"]
        self.assertEqual(prices["eleven_v4"]["per_1k_chars"], 0.08)
        self.assertEqual(prices["eleven_v4_turbo"]["per_1k_chars"], 0.04)
        self.assertEqual(prices["eleven_flash_v2_5"]["per_1k_chars"], 0.04)
        import voice
        self.assertIn("eleven_v4_turbo", voice.ELEVEN_MODELS)

    def test_saved_copy_of_old_defaults_gives_way_to_new_prices_but_real_edits_stay(self):
        self.save_raw("prices", {"eleven_v4": {"per_1k_chars": 0.10}, "gpt-4.1-mini": {"in": 0.40, "out": 2.5}})
        cfg = telemetry.settings(self.db, fresh=True)
        self.assertEqual(cfg["prices"]["eleven_v4"]["per_1k_chars"], 0.08)      # 0,10 era só o padrão antigo
        self.assertEqual(cfg["prices"]["gpt-4.1-mini"]["out"], 2.5)              # mudança de verdade continua valendo
        self.assertEqual(cfg["prices_saved"], ["gpt-4.1-mini"])
        self.save_raw("prices_version", 2)        # tabela salva já no formato novo: 0,10 agora é escolha do dono
        cfg = telemetry.settings(self.db, fresh=True)
        self.assertEqual(cfg["prices"]["eleven_v4"]["per_1k_chars"], 0.10)
        self.assertEqual(cfg["prices_saved"], ["eleven_v4", "gpt-4.1-mini"])

    def test_text_chat_uses_gpt_6_luna_and_retired_models_fall_back_to_it(self):
        cfg = telemetry.settings(self.db, fresh=True)
        self.assertEqual(cfg["model"], "gpt-6-luna")
        self.assertEqual(cfg["prices"]["gpt-6-luna"], {"in": 0.10, "cached": 0.01, "out": 0.50})
        for retired in ("gpt-4.1-mini", "gpt-4.1", "gpt-4o-mini", "gpt-5-mini"):
            self.save_raw("model", retired)
            self.assertEqual(telemetry.settings(self.db, fresh=True)["model"], "gpt-6-luna", retired)

    def test_reasoning_model_gets_reasoning_effort_instead_of_temperature(self):
        self.assertEqual(telemetry.sampling("gpt-6-luna", 0.7), {"reasoning_effort": "none"})
        self.assertEqual(telemetry.sampling("modelo-antigo", 0.7), {"temperature": 0.7})

    def test_ptax_replaces_manual_rate_only_while_recent(self):
        today = datetime.now(telemetry.BRT).date()
        self.save_raw("usd_brl_ptax", {"rate": 5.4321, "date": (today - timedelta(days=1)).isoformat(), "fetched_at": int(time.time())})
        cfg = telemetry.settings(self.db, fresh=True)
        self.assertEqual((cfg["usd_brl"], cfg["usd_brl_source"], cfg["usd_brl_manual"]), (5.4321, "ptax", 5.50))
        self.save_raw("usd_brl_ptax", {"rate": 5.4321, "date": (today - timedelta(days=30)).isoformat(), "fetched_at": 1})
        self.assertEqual(telemetry.settings(self.db, fresh=True)["usd_brl"], 5.50)      # velha demais: volta a manual
        self.save_raw("usd_brl_ptax", {"rate": 5.4321, "date": today.isoformat(), "fetched_at": 1})
        self.save_raw("usd_brl_auto", 0)
        self.assertEqual(telemetry.settings(self.db, fresh=True)["usd_brl"], 5.50)      # PTAX desligada no painel

    def test_fetch_ptax_takes_last_selling_rate_and_survives_failures(self):
        payload = {"value": [{"cotacaoVenda": 5.40, "dataHoraCotacao": "2026-12-14 13:05:10.1"},
                             {"cotacaoVenda": 5.45, "dataHoraCotacao": "2026-12-15 13:04:00.9"}]}
        with mock.patch("requests.get", return_value=FakeResponse(200, payload)) as get:
            self.assertEqual(telemetry.fetch_ptax(), {"rate": 5.45, "date": "2026-12-15"})
        params = get.call_args.kwargs["params"]
        self.assertTrue(params["@dataInicial"].startswith("'") and params["$format"] == "json")
        with mock.patch("requests.get", return_value=FakeResponse(500, {})):
            self.assertIsNone(telemetry.fetch_ptax())
        with mock.patch("requests.get", return_value=FakeResponse(200, {"value": []})):
            self.assertIsNone(telemetry.fetch_ptax())
        with mock.patch("requests.get", return_value=FakeResponse(200, {"value": [{"cotacaoVenda": 500, "dataHoraCotacao": "2026-12-15"}]})):
            self.assertIsNone(telemetry.fetch_ptax())                              # valor absurdo é descartado

    def test_refresh_keeps_last_good_rate_when_bank_is_down(self):
        with mock.patch("requests.get", return_value=FakeResponse(200, {"value": [{"cotacaoVenda": 5.45, "dataHoraCotacao": "2026-12-15 13:04"}]})):
            telemetry.refresh_ptax(self.db)
        with mock.patch("requests.get", side_effect=__import__("requests").ConnectionError):
            telemetry.refresh_ptax(self.db)
        stored = telemetry.settings(self.db, fresh=True)["usd_brl_ptax"]
        self.assertEqual((stored["rate"], stored["date"]), (5.45, "2026-12-15"))


if __name__ == "__main__":
    unittest.main()
