"""Aviso de páginas novas ao IndexNow (Bing e outros). Nenhum pedido sai de verdade: requests.post é simulado."""
import json
import os
import re
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import MagicMock, patch

from app import create_app

ORIGIN = "https://bibliadebolso.example"
CRON = {"X-Cron-Token": "segredo-de-teste"}


def reply(status):
    response = MagicMock()
    response.status_code = status
    return response


class IndexNowBase(TestCase):
    extra = {}

    def setUp(self):
        folder = Path(self.enterContext(TemporaryDirectory()))
        env = {"CRON_TOKEN": "segredo-de-teste", "INDEXNOW_KEY": "", "HOMOLOGACAO": "", "STAGING": "", "IS_PULL_REQUEST": ""}
        self.enterContext(patch.dict(os.environ, env))
        config = {"TESTING": True, "SECRET_KEY": "somente-teste", "DATABASE": folder / "t.db", "APP_DATA_DIR": str(folder),
                  "PUBLIC_BASE_URL": ORIGIN, "INDEXNOW_TEST": True}
        config.update(self.extra)
        self.app = create_app(config)
        self.client = self.app.test_client()
        self.post = self.enterContext(patch("indexnow.requests.post", return_value=reply(200)))
        self.day = "2026-12-22"
        self.enterContext(patch("indexnow._today", side_effect=lambda: self.day))

    def key(self):
        import indexnow
        with self.app.app_context():
            return indexnow.key()

    def run_tasks(self):
        response = self.client.get("/loja/tarefas", headers=CRON)
        self.assertEqual(response.status_code, 200)
        return response.json["indexnow"]

    def sitemap_paths(self):
        xml = self.client.get("/sitemap.xml").get_data(as_text=True)
        return [p.replace("&amp;", "&") for p in re.findall(rf"<loc>{re.escape(ORIGIN)}(/[^<]*)</loc>", xml)]

    def sent_urls(self, call=-1):
        return self.post.call_args_list[call].kwargs["json"]["urlList"]


class KeyFile(IndexNowBase):
    def test_key_is_stable_hex_derived_from_secret(self):
        key = self.key()
        self.assertRegex(key, r"^[0-9a-f]{32}$")
        self.assertEqual(key, self.key())

    def test_key_file_is_served_as_plain_text(self):
        key = self.key()
        response = self.client.get(f"/{key}.txt")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.mimetype, "text/plain")
        self.assertEqual(response.get_data(as_text=True), key)

    def test_other_txt_files_are_not_found(self):
        key = self.key()
        for path in ("/outro.txt", f"/{key[:-1]}.txt", f"/{key}x.txt", "/ads.txt", "/humans.txt"):
            self.assertEqual(self.client.get(path).status_code, 404, path)

    def test_robots_sitemap_and_other_root_files_unaffected(self):
        robots = self.client.get("/robots.txt")
        self.assertEqual(robots.status_code, 200)
        self.assertIn("Sitemap:", robots.get_data(as_text=True))
        self.assertEqual(self.client.get("/sitemap.xml").mimetype, "application/xml")
        self.assertEqual(self.client.get("/sw.js").status_code, 200)
        self.assertEqual(self.client.get("/atalhos.json").status_code, 200)

    def test_env_key_takes_precedence(self):
        with patch.dict(os.environ, {"INDEXNOW_KEY": "minha-chave-1234"}):
            self.assertEqual(self.client.get("/minha-chave-1234.txt").get_data(as_text=True), "minha-chave-1234")
            self.assertEqual(self.client.get(f"/{self.key_from_secret()}.txt").status_code, 404)

    def key_from_secret(self):
        import hashlib
        import hmac
        import indexnow
        return hmac.new(b"somente-teste", indexnow._KEY_LABEL, hashlib.sha256).hexdigest()[:32]

    def test_entries_match_sitemap(self):
        import seo
        with self.app.test_request_context("/"):
            entries = seo.sitemap_entries()
        self.assertEqual([path for path, _ in entries], self.sitemap_paths())


class Submissions(IndexNowBase):
    def test_first_run_sends_non_bible_and_capped_bible(self):
        import indexnow
        result = self.run_tasks()
        paths = self.sitemap_paths()
        bible = [p for p in paths if p.startswith("/biblia/")]
        others = [p for p in paths if not p.startswith("/biblia/")]
        self.assertGreater(len(bible), indexnow.BIBLE_PER_DAY)       # o teste só vale com Bíblia maior que o teto
        self.assertEqual(self.post.call_count, 1)
        call = self.post.call_args
        self.assertEqual(call.args[0], "https://api.indexnow.org/indexnow")
        payload = call.kwargs["json"]
        key = self.key()
        self.assertEqual(payload["host"], "bibliadebolso.example")
        self.assertEqual(payload["key"], key)
        self.assertEqual(payload["keyLocation"], f"{ORIGIN}/{key}.txt")
        sent = [u.removeprefix(ORIGIN) for u in payload["urlList"]]
        self.assertTrue(all(u.startswith(ORIGIN + "/") for u in payload["urlList"]))
        self.assertEqual(set(sent) & set(others), set(others))
        self.assertEqual(len([p for p in sent if p.startswith("/biblia/")]), indexnow.BIBLE_PER_DAY)
        self.assertEqual(sent[len(others):], bible[:indexnow.BIBLE_PER_DAY])
        self.assertEqual(result, {"enviadas": len(others) + indexnow.BIBLE_PER_DAY,
                                  "pendentes": len(bible) - indexnow.BIBLE_PER_DAY})

    def test_second_run_same_day_does_nothing(self):
        self.run_tasks()
        self.assertEqual(self.run_tasks(), {"pulado": "já avisou hoje"})
        self.assertEqual(self.post.call_count, 1)

    def test_next_days_send_only_new_pages_and_the_rest_of_the_bible(self):
        import indexnow
        import journey_content
        self.run_tasks()
        first = set(self.sent_urls())
        theme = ("pascoa-teste", "Versículos para a Páscoa", "Ele ressuscitou.", "Texto de teste.", (("JHN", 11, 25),))
        self.enterContext(patch.object(journey_content, "THEMES", journey_content.THEMES + (theme,)))
        self.day = "2026-12-23"
        result = self.run_tasks()
        second = self.sent_urls()
        others = [u for u in second if "/biblia/" not in u]
        # Só o tema novo, a coleção de cartões dele e as duas listas (que mudaram); o resto que não é da Bíblia já tinha ido.
        self.assertEqual(sorted(others), [f"{ORIGIN}/cartoes", f"{ORIGIN}/cartoes/pascoa-teste",
                                          f"{ORIGIN}/versiculos-sobre", f"{ORIGIN}/versiculos-sobre/pascoa-teste"])
        self.assertEqual(first & set(second), {f"{ORIGIN}/cartoes", f"{ORIGIN}/versiculos-sobre"})   # mudaram, vão de novo
        self.assertEqual(len(second) - len(others), indexnow.BIBLE_PER_DAY)
        self.assertGreater(result["pendentes"], 0)
        # Terceiro dia: o resto da Bíblia.
        self.day = "2026-12-24"
        result = self.run_tasks()
        third = self.sent_urls()
        self.assertTrue(all("/biblia/" in u for u in third))
        self.assertFalse((first | set(second)) & set(third))
        self.assertEqual(result, {"enviadas": len(third), "pendentes": 0})
        self.assertEqual(first | set(second) | set(third), {ORIGIN + p for p in self.sitemap_paths()})
        # Quarto dia: tudo avisado, nenhum pedido.
        self.day = "2026-12-25"
        calls = self.post.call_count
        self.assertEqual(self.run_tasks(), {"enviadas": 0, "pendentes": 0})
        self.assertEqual(self.post.call_count, calls)

    def test_changed_content_is_sent_again(self):
        self.run_tasks()
        import journey_content
        self.day = "2026-12-23"
        changed = list(journey_content.MOODS)
        changed[0] = changed[0][:3] + ("Frase nova de teste.",) + changed[0][4:]
        with patch.object(journey_content, "MOODS", tuple(changed)):
            self.run_tasks()
        others = [u for u in self.sent_urls() if "/biblia/" not in u]
        self.assertEqual(others, [f"{ORIGIN}/humor/{changed[0][0]}"])

    def test_failures_keep_pages_pending(self):
        import indexnow
        for failure in (reply(500), reply(403), reply(429), requests_error()):
            with self.subTest(failure=failure):
                self.post.reset_mock(side_effect=True, return_value=True)
                if isinstance(failure, Exception):
                    self.post.side_effect = failure
                else:
                    self.post.return_value = failure
                with self.app.app_context():
                    from core import get_db
                    get_db().execute("DELETE FROM community_settings WHERE key LIKE 'indexnow%'")
                    get_db().commit()
                result = self.run_tasks()
                self.assertEqual(result["enviadas"], 0)
                self.assertIn("erro", result)
                self.assertGreater(result["pendentes"], indexnow.BIBLE_PER_DAY)
                # Pouco depois: espera antes de tentar de novo, sem pedido novo.
                calls = self.post.call_count
                self.assertEqual(self.run_tasks(), {"pulado": "aguardando nova tentativa"})
                self.assertEqual(self.post.call_count, calls)
        # Horas depois a rede volta: sai a mesma primeira leva.
        self.post.reset_mock(side_effect=True, return_value=True)
        self.post.return_value = reply(202)
        with self.app.app_context():
            from core import get_db
            get_db().execute("UPDATE community_settings SET value=? WHERE key='indexnow_falha'",
                             (str(int(__import__("time").time()) - 7 * 3600),))
            get_db().commit()
        result = self.run_tasks()
        self.assertGreater(result["enviadas"], indexnow.BIBLE_PER_DAY)
        self.assertNotIn("erro", result)

    def test_never_raises_into_the_scheduler(self):
        with patch("seo.sitemap_entries", side_effect=RuntimeError("quebrou")):
            self.assertEqual(self.run_tasks(), {"pulado": "erro interno"})
        self.assertFalse(self.post.called)


def requests_error():
    import requests
    return requests.ConnectionError("sem rede")


class SkippedOutsideProduction(IndexNowBase):
    def test_homologation_is_skipped(self):
        self.app.config["HOMOLOGACAO"] = True
        self.assertEqual(self.run_tasks(), {"pulado": "homologação"})
        self.app.config["HOMOLOGACAO"] = False
        with patch.dict(os.environ, {"STAGING": "1"}):
            self.assertEqual(self.run_tasks(), {"pulado": "homologação"})
        with patch.dict(os.environ, {"IS_PULL_REQUEST": "true"}):
            self.assertEqual(self.run_tasks(), {"pulado": "prévia"})
        self.assertFalse(self.post.called)

    def test_without_https_or_own_domain_is_skipped(self):
        for base, reason in (("http://bibliadebolso.example", "sem PUBLIC_BASE_URL https"),
                             ("", "sem PUBLIC_BASE_URL https"),
                             ("https://127.0.0.1:5050", "endereço local"),
                             ("https://localhost", "endereço local"),
                             ("https://bibliadebolso.onrender.com", "sem domínio próprio")):
            self.app.config["PUBLIC_BASE_URL"] = base
            self.assertEqual(self.run_tasks(), {"pulado": reason}, base)
        self.assertFalse(self.post.called)

    def test_tests_without_flag_never_send(self):
        self.app.config["INDEXNOW_TEST"] = False
        self.assertEqual(self.run_tasks(), {"pulado": "testes"})
        self.assertFalse(self.post.called)


class StateIsCompact(IndexNowBase):
    def test_state_lives_in_the_database_and_is_small(self):
        self.run_tasks()
        with self.app.app_context():
            from core import get_db
            raw = get_db().execute("SELECT value FROM community_settings WHERE key='indexnow_estado'").fetchone()[0]
        data = json.loads(raw)
        self.assertEqual(data["v"], 1)
        self.assertEqual(len(data["enviados"]), self.post.call_args.kwargs["json"]["urlList"].__len__())
        self.assertLess(len(raw), 100_000)
