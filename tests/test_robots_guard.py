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


DISFARCADO = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/150.0 Safari/537.36 (compatible; SiteCrawler/2.0; +https://exemplo.net/bot)"


class TelasDeEntrada(TestCase):
    """/entrar e /cadastro são só para pessoas: robôs que se declaram robôs ficam de fora e um mesmo IP tem limite."""

    def build(self):
        from app import create_app
        folder = self.enterContext(TemporaryDirectory())
        with patch.dict(os.environ, {"HOMOLOGACAO": ""}):
            return create_app(dict(TESTING=True, SECRET_KEY="teste", DATABASE=Path(folder) / "site.db"))

    def test_declared_robots_get_403_on_login_and_signup_only(self):
        client = self.build().test_client()
        for path in ("/entrar", "/cadastro", "/cadastro/", "/entrar?next=/conta"):
            page = client.get(path, headers={"User-Agent": DISFARCADO})
            self.assertEqual(page.status_code, 403, path)
            self.assertEqual(page.get_data(), b"")
        self.assertEqual(client.post("/cadastro", headers={"User-Agent": DISFARCADO}).status_code, 403)
        self.assertEqual(client.get("/entrar", headers={"User-Agent": ""}).status_code, 403)
        self.assertEqual(client.get("/entrar", headers={"User-Agent": "python-requests/2.32"}).status_code, 403)
        # O resto do site continua aberto para o mesmo robô.
        self.assertEqual(client.get("/", headers={"User-Agent": DISFARCADO}).status_code, 200)

    def test_people_search_engines_and_link_previews_still_see_the_pages(self):
        client = self.build().test_client()
        for agent in (CHROME, GOOGLEBOT, "WhatsApp/2.24.1 A", "facebookexternalhit/1.1 (+http://www.facebook.com/externalhit_uatext.php)"):
            for path in ("/entrar", "/cadastro"):
                self.assertEqual(client.get(path, headers={"User-Agent": agent}).status_code, 200, (agent, path))

    def test_same_ip_waits_after_too_many_views(self):
        app = self.build()
        app.extensions["auth_throttle"].limit = 3
        client = app.test_client()
        for _ in range(3):
            self.assertEqual(client.get("/cadastro", headers={"User-Agent": CHROME}).status_code, 200)
        page = client.get("/entrar", headers={"User-Agent": CHROME})
        self.assertEqual(page.status_code, 429)
        self.assertTrue(int(page.headers["Retry-After"]) > 0)
        self.assertIn("alguns minutos", page.get_data(as_text=True))
        # Outro IP (atrás da Cloudflare) continua entrando, e o resto do site segue aberto para o primeiro.
        other = client.get("/entrar", headers={"User-Agent": CHROME, "CF-Connecting-IP": "198.51.100.7"})
        self.assertEqual(other.status_code, 200)
        self.assertEqual(client.get("/", headers={"User-Agent": CHROME}).status_code, 200)

    def test_throttle_window_resets(self):
        now = [0.0]
        throttle = robots_guard.AuthThrottle(limit=2, window=600, clock=lambda: now[0])
        self.assertEqual([throttle.hit("a"), throttle.hit("a"), throttle.hit("b")], [0, 0, 0])
        self.assertEqual(throttle.hit("a"), 600)
        now[0] = 450
        self.assertEqual(throttle.hit("a"), 150)
        now[0] = 601
        self.assertEqual(throttle.hit("a"), 0)

    def test_robots_txt_asks_to_skip_signup(self):
        lines = robots_guard.robots_lines((), "https://exemplo.com/sitemap.xml")
        star = lines.index("User-agent: *")
        self.assertIn("Disallow: /cadastro", lines[star:])

    def test_unnamed_robot_networks_show_in_summary(self):
        now = [0.0]
        counter = robots_guard.TrafficCounter(window=600, clock=lambda: now[0])
        name, _ = robots_guard.classify(DISFARCADO)
        for _ in range(120):
            counter.add(name, "/cadastro", 10, blocked=True, ip="203.0.113.50")
        now[0] = 700
        line = counter.add("navegador", "/", 10)
        self.assertIn("120 bloqueados", line)
        self.assertIn("redes sem nome conhecido com muitos pedidos: 203.0.113.0/24 120", line)


class ConferenciaDeEntrada(TestCase):
    """Um navegador sem sessão recebe antes uma página que grava o cookie e recarrega; robô sem cookies não passa dela."""

    def build(self, **config):
        from app import create_app
        folder = self.enterContext(TemporaryDirectory())
        with patch.dict(os.environ, {"HOMOLOGACAO": ""}):
            return create_app(dict(TESTING=True, SECRET_KEY="teste", DATABASE=Path(folder) / "site.db", AUTH_GATE=True, **config))

    def test_robot_without_cookies_never_sees_the_forms(self):
        app = self.build()
        for number, path in enumerate(("/entrar?next=/biblia/PSA/23", "/cadastro", "/entrar", "/cadastro/")):
            client = app.test_client(use_cookies=False)       # cada abertura vem de um IP novo e sem cookie, como o robô
            page = client.get(path, headers={"User-Agent": CHROME, "CF-Connecting-IP": f"198.51.100.{number + 1}"})
            self.assertEqual(page.status_code, 403, path)
            text = page.get_data(as_text=True)
            self.assertNotIn("<form", text)
            self.assertNotIn("/cadastro", text)               # nenhum link novo para seguir
            self.assertLess(len(text), 2500)
            self.assertEqual(page.headers["Cache-Control"], "no-store")

    def test_browser_passes_on_the_reload_and_stays_in(self):
        client = self.build().test_client()
        first = client.get("/entrar?next=/biblia/PSA/23", headers={"User-Agent": CHROME})
        self.assertEqual(first.status_code, 403)
        nonce = first.get_data(as_text=True).split('nonce="', 1)[1].split('"', 1)[0]
        self.assertIn(f"'nonce-{nonce}'", first.headers["Content-Security-Policy"])      # o script pode rodar
        second = client.get("/entrar?next=/biblia/PSA/23", headers={"User-Agent": CHROME})
        self.assertEqual(second.status_code, 200)
        self.assertIn('value="/biblia/PSA/23"', second.get_data(as_text=True))           # o destino continua lá
        self.assertEqual(client.get("/cadastro", headers={"User-Agent": CHROME}).status_code, 200)

    def test_existing_session_goes_straight_in(self):
        client = self.build().test_client()
        with client.session_transaction() as current:
            current["cart"] = {"1": 1}
        self.assertEqual(client.get("/cadastro", headers={"User-Agent": CHROME}).status_code, 200)

    def test_search_engines_previews_and_other_pages_are_not_checked(self):
        app = self.build()
        for agent in (GOOGLEBOT, "WhatsApp/2.24.1 A", "facebookexternalhit/1.1 (+http://www.facebook.com/externalhit_uatext.php)"):
            page = app.test_client(use_cookies=False).get("/entrar", headers={"User-Agent": agent})
            self.assertEqual(page.status_code, 200, agent)
        for path in ("/", "/biblia/PSA/23", "/loja"):
            page = app.test_client(use_cookies=False).get(path, headers={"User-Agent": CHROME})
            self.assertEqual(page.status_code, 200, path)

    def test_stopped_openings_are_not_counted_as_visits(self):
        app = self.build()
        app.test_client(use_cookies=False).get("/entrar", headers={"User-Agent": CHROME})
        with app.app_context():
            from core import get_db
            total = get_db().execute("SELECT count(*) FROM site_events WHERE path='/entrar'").fetchone()[0]
        self.assertEqual(total, 0)

    def test_can_be_turned_off(self):
        app = self.build()
        app.config["AUTH_GATE"] = False
        self.assertEqual(app.test_client(use_cookies=False).get("/entrar", headers={"User-Agent": CHROME}).status_code, 200)

    def test_summary_shows_the_gate(self):
        now = [0.0]
        counter = robots_guard.TrafficCounter(window=600, clock=lambda: now[0])
        for _ in range(5):
            counter.add("navegador", "/entrar", 900, blocked=True, gate="parada")
        counter.add("navegador", "/entrar", 7000, gate="aberta")
        now[0] = 700
        self.assertIn("conferência de entrada: 5 paradas, 1 abertas", counter.add("navegador", "/", 10))


class RedesBarradas(TestCase):
    """Redes de servidores alugados levam 403 no site todo; gente, buscadores e quem já entrou na conta seguem passando."""

    ROBO = {"User-Agent": CHROME, "CF-Connecting-IP": "47.79.201.25"}

    def build(self, env="", **config):
        from app import create_app
        folder = self.enterContext(TemporaryDirectory())
        with patch.dict(os.environ, {"HOMOLOGACAO": "", "BLOCKED_NETS": env}):
            return create_app(dict(TESTING=True, SECRET_KEY="teste", DATABASE=Path(folder) / "site.db", AUTH_GATE=True, **config))

    def test_robot_with_cookies_is_refused_everywhere(self):
        client = self.build().test_client()
        for path in ("/", "/entrar", "/cadastro", "/biblia/PSA/23", "/entrar"):
            page = client.get(path, headers=self.ROBO)
            self.assertEqual(page.status_code, 403, path)
            self.assertLess(len(page.get_data()), 200)
            self.assertIn("VPN", page.get_data(as_text=True))
            self.assertEqual(page.headers["Cache-Control"], "no-store")
        self.assertEqual(client.get("/robots.txt", headers=self.ROBO).status_code, 200)

    def test_every_network_seen_is_covered_and_neighbours_are_not(self):
        nets = robots_guard.parse_nets(robots_guard.BLOCKED_NETS)
        for third in (200, 201, 206, 207):
            self.assertTrue(robots_guard.blocked_net(f"47.79.{third}.9", nets), third)
        for ip in ("47.79.191.255", "47.80.0.1", "177.45.10.2", "191.36.8.1", "2804:14c::1", "?", ""):
            self.assertEqual(robots_guard.blocked_net(ip, nets), "", ip)

    def test_people_and_search_engines_pass(self):
        client = self.build().test_client()
        self.assertEqual(client.get("/", headers={"User-Agent": CHROME, "CF-Connecting-IP": "177.45.10.2"}).status_code, 200)
        for agent in (GOOGLEBOT, "WhatsApp/2.24.1 A", "facebookexternalhit/1.1"):
            self.assertEqual(client.get("/", headers={"User-Agent": agent, "CF-Connecting-IP": "47.79.201.25"}).status_code, 200, agent)

    def test_signed_in_person_is_not_refused(self):
        client = self.build().test_client()
        with client.session_transaction() as current:
            current["user_id"] = 999
        self.assertNotEqual(client.get("/", headers=self.ROBO).status_code, 403)

    def test_more_networks_by_environment(self):
        client = self.build(env="203.0.113.0/24, isto-nao-e-rede, 0.0.0.0/0").test_client()
        self.assertEqual(client.get("/", headers={"User-Agent": CHROME, "CF-Connecting-IP": "203.0.113.9"}).status_code, 403)
        self.assertEqual(client.get("/", headers=self.ROBO).status_code, 403)
        self.assertEqual(client.get("/", headers={"User-Agent": CHROME, "CF-Connecting-IP": "177.45.10.2"}).status_code, 200)

    def test_summary_shows_refused_networks(self):
        now = [0.0]
        counter = robots_guard.TrafficCounter(window=600, clock=lambda: now[0])
        for _ in range(7):
            counter.add("navegador", "/", 120, blocked=True, refused="47.79.192.0/18")
        now[0] = 700
        self.assertIn("redes barradas: 47.79.192.0/18 7", counter.add("navegador", "/", 10))

    def test_summary_shows_where_the_openings_come_from(self):
        now = [0.0]
        counter = robots_guard.TrafficCounter(window=600, clock=lambda: now[0])
        for last in range(6):
            counter.add("navegador", "/entrar", 7000, ip=f"198.51.100.{last}", gate="aberta")
        counter.add("navegador", "/entrar", 7000, ip="177.45.10.2", gate="aberta")
        now[0] = 700
        line = counter.add("navegador", "/", 10)
        self.assertIn("redes que abriram: 198.51.100.0/24 6", line)
        self.assertNotIn("177.45.10", line)
