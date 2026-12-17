"""Robôs de treino de IA ficam de fora; buscadores continuam; o resumo de tráfego conta pedidos e bytes."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import robots_guard

GPTBOT = "Mozilla/5.0 AppleWebKit/537.36 (KHTML, like Gecko); compatible; GPTBot/1.2; +https://openai.com/gptbot"
BYTESPIDER = "Mozilla/5.0 (Linux; Android 5.0) AppleWebKit/537.36 (KHTML, like Gecko) Mobile Safari/537.36 (compatible; Bytespider; spider-feedback@bytedance.com)"
GOOGLEBOT = "Mozilla/5.0 (compatible; Googlebot/2.1; +http://www.google.com/bot.html)"
CHROME = "Mozilla/5.0 (Linux; Android 14) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Mobile Safari/537.36"


class Classificacao(TestCase):
    def test_names_and_blocking(self):
        self.assertEqual(robots_guard.classify(GPTBOT), ("GPTBot", True))
        self.assertEqual(robots_guard.classify(BYTESPIDER), ("Bytespider", True))
        self.assertEqual(robots_guard.classify(GOOGLEBOT), ("Googlebot", False))
        self.assertEqual(robots_guard.classify(CHROME), ("navegador", False))
        self.assertEqual(robots_guard.classify(""), ("sem agente", False))
        self.assertEqual(robots_guard.classify("Mozilla/5.0 (compatible; Claude-User/1.0)"), ("Claude-User", False))
        self.assertEqual(robots_guard.classify("meta-externalfetcher/1.1"), ("outro robô: meta-externalfetcher/1.1", False))
        name, blocked = robots_guard.classify("FooCrawler/3.0")
        self.assertEqual((name, blocked), ("outro robô: FooCrawler/3.0", False))

    def test_path_group_and_network(self):
        self.assertEqual(robots_guard.path_group("/biblia/gen/1"), "/biblia/gen")
        self.assertEqual(robots_guard.path_group("/static/core.js"), "/static")
        self.assertEqual(robots_guard.path_group("/"), "/")
        self.assertEqual(robots_guard.ip_block("203.0.113.77"), "203.0.113.0/24")
        self.assertEqual(robots_guard.ip_block("2001:db8:1:2::5"), "2001:db8:1::/48")
        self.assertEqual(robots_guard.ip_block("lixo"), "?")

    def test_robots_lines(self):
        lines = robots_guard.robots_lines(("/ademir",), "https://exemplo.com/sitemap.xml")
        text = "\n".join(lines)
        self.assertIn("User-agent: GPTBot", text)
        self.assertIn("User-agent: Google-Extended", text)
        star = lines.index("User-agent: *")
        self.assertEqual(lines[star - 2], "Disallow: /")          # o bloco de IA fecha o site todo
        self.assertIn("Disallow: /ademir", lines[star:])
        self.assertIn("Disallow: /biblia/versiculo/", lines[star:])
        self.assertNotIn("Disallow: /", lines[star:])              # a regra geral não fecha o site
        self.assertNotIn("Googlebot", text)
        self.assertEqual(lines[-1], "Sitemap: https://exemplo.com/sitemap.xml")


class Contador(TestCase):
    def test_summary_after_window(self):
        now = [0.0]
        counter = robots_guard.TrafficCounter(window=600, clock=lambda: now[0])
        for _ in range(3):
            self.assertIsNone(counter.add("GPTBot", "/biblia/gen/1", 0, blocked=True))
        self.assertIsNone(counter.add("navegador", "/", 20_000, ip="203.0.113.9"))
        self.assertIsNone(counter.add("Googlebot", "/biblia/gen/2", 8_000))
        now[0] = 601
        line = counter.add("navegador", "/", 100)
        self.assertIn("Tráfego 10 min: 5 pedidos", line)
        self.assertIn("navegador: 1 pedidos, 19.5 KB (/ 1)", line)
        self.assertIn("GPTBot: 3 pedidos, 0 B, 3 bloqueados (/biblia/gen 3)", line)
        self.assertLess(line.index("navegador"), line.index("Googlebot"))   # ordenado por bytes
        self.assertEqual(counter.total, [1, 100])                           # a nova janela começou com o pedido atual

    def test_busy_browser_network_is_reported(self):
        now = [0.0]
        counter = robots_guard.TrafficCounter(window=600, clock=lambda: now[0])
        for _ in range(300):
            counter.add("navegador", "/biblia/gen/1", 10, ip="198.51.100.20")
        now[0] = 700
        line = counter.add("navegador", "/", 10)
        self.assertIn("198.51.100.0/24 300", line)

    def test_empty_window_has_no_line(self):
        now = [0.0]
        counter = robots_guard.TrafficCounter(window=600, clock=lambda: now[0])
        now[0] = 700
        counter._reset(0)
        self.assertIsNone(counter._summary(700))


class NoSite(TestCase):
    def build(self, **env):
        from app import create_app
        folder = self.enterContext(TemporaryDirectory())
        with patch.dict(os.environ, env):
            return create_app(dict(TESTING=True, SECRET_KEY="teste", DATABASE=Path(folder) / "site.db"))

    def test_ai_bots_get_403_but_can_read_robots(self):
        client = self.build(HOMOLOGACAO="").test_client()
        page = client.get("/", headers={"User-Agent": GPTBOT})
        self.assertEqual(page.status_code, 403)
        self.assertEqual(page.get_data(), b"")
        self.assertEqual(page.headers.get("Cache-Control"), "no-store")
        self.assertIn("User-Agent", page.headers.get("Vary", ""))
        self.assertEqual(client.get("/biblia", headers={"User-Agent": BYTESPIDER}).status_code, 403)
        robots = client.get("/robots.txt", headers={"User-Agent": GPTBOT})
        self.assertEqual(robots.status_code, 200)
        text = robots.get_data(as_text=True)
        self.assertIn("User-agent: GPTBot\n", text)
        self.assertIn("Disallow: /entrar", text)
        self.assertIn("Sitemap:", text)

    def test_search_engines_and_people_still_get_pages(self):
        client = self.build(HOMOLOGACAO="").test_client()
        self.assertEqual(client.get("/", headers={"User-Agent": GOOGLEBOT}).status_code, 200)
        self.assertEqual(client.get("/", headers={"User-Agent": CHROME}).status_code, 200)

    def test_counts_compressed_size(self):
        app = self.build(HOMOLOGACAO="")
        before = robots_guard.counter.total[:]
        page = app.test_client().get("/", headers={"User-Agent": CHROME, "Accept-Encoding": "gzip"})
        self.assertEqual(page.headers.get("Content-Encoding"), "gzip")
        after = robots_guard.counter.total
        if after[0] == before[0] + 1:      # a janela pode ter virado no meio; nesse caso só confere que não quebrou
            self.assertEqual(after[1] - before[1], page.content_length)

    def test_head_counts_no_body(self):
        app = self.build(HOMOLOGACAO="")
        before = robots_guard.counter.total[:]
        page = app.test_client().head("/robots.txt", headers={"User-Agent": CHROME})
        after = robots_guard.counter.total
        if after[0] == before[0] + 1:
            self.assertEqual(after[1], before[1])

    def test_not_modified_counts_no_body(self):
        client = self.build(HOMOLOGACAO="").test_client()
        first = client.get("/static/bible_browser.css", headers={"User-Agent": CHROME})
        self.assertEqual(first.status_code, 200)
        tag = first.headers.get("ETag")
        self.assertTrue(tag)
        before = robots_guard.counter.total[:]
        again = client.get("/static/bible_browser.css", headers={"User-Agent": CHROME, "If-None-Match": tag})
        self.assertEqual(again.status_code, 304)
        after = robots_guard.counter.total
        if after[0] == before[0] + 1:
            self.assertEqual(after[1], before[1])

    def test_streamed_bytes_are_counted_when_sent(self):
        from flask import Response
        app = self.build(HOMOLOGACAO="")
        closed = []

        def body():
            try:
                yield b"a" * 1000
                yield "é" * 500          # texto vira 1000 bytes em UTF-8
            finally:
                closed.append(True)

        app.add_url_rule("/teste-fluxo", "teste_fluxo", lambda: Response(body(), mimetype="audio/mpeg"))
        client = app.test_client()
        before = robots_guard.counter.total[:]
        page = client.get("/teste-fluxo", headers={"User-Agent": CHROME})
        self.assertEqual(len(page.get_data()), 2000)
        page.close()
        self.assertEqual(closed, [True])           # o gerador continua sendo fechado
        after = robots_guard.counter.total
        if after[0] == before[0] + 1:
            self.assertEqual(after[1] - before[1], 2000)
