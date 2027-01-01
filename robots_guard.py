"""Robôs: quem pode entrar, quem fica de fora e quanto cada um baixa do site.

- robots.txt pede aos robôs que coletam textos para treinar IA que não entrem. Buscadores (Google, Bing, DuckDuckGo)
  e os robôs que só buscam uma página quando alguém pergunta algo a um assistente continuam liberados.
- Quem ignora o pedido e se identifica como um desses robôs recebe 403 com corpo mínimo, então quase não gasta banda.
- Telas de entrada e cadastro são só para pessoas: robôs que se declaram robôs levam 403 ali (buscadores e prévias de link
  continuam vendo a página), e um mesmo IP que abre essas telas mais de 100 vezes em 10 minutos espera alguns minutos.
- Quem chega a essas telas sem sessão passa antes por uma conferência: uma página mínima que grava o cookie da sessão e
  recarrega sozinha. Num navegador de verdade é um piscar; um robô que troca de IP e não guarda cookies para ali.
- Redes de servidores alugados de onde só chega robô com nome de navegador (BLOCKED_NETS) recebem 403 no site todo.
- A cada 10 minutos sai uma linha no registro do servidor com os pedidos e os bytes de cada tipo de visitante,
  para saber quem consome a banda. Nada vai para o banco e nenhum IP inteiro é gravado.
"""
import ipaddress
import logging
import os
import threading
import time

# Robôs que coletam textos para treinar modelos de IA. O nome é o que aparece no robots.txt e no User-Agent.
# Google-Extended e Applebot-Extended são só nomes de robots.txt: Google e Apple usam para saber se podem treinar IA,
# sem mudar a busca. Por isso valem no robots.txt e não no bloqueio por User-Agent.
AI_TRAINING_BOTS = (
    "GPTBot", "ClaudeBot", "anthropic-ai", "Claude-Web", "CCBot", "Google-Extended", "Applebot-Extended",
    "Bytespider", "meta-externalagent", "FacebookBot", "Amazonbot", "cohere-ai", "cohere-training-data-crawler",
    "Diffbot", "ImagesiftBot", "Omgilibot", "omgili", "PetalBot", "AI2Bot", "Timpibot", "PanguBot", "YouBot",
    "Kangaroo Bot", "Webzio-Extended", "TikTokSpider",
)
ROBOTS_TXT_ONLY = {"Google-Extended", "Applebot-Extended", "Webzio-Extended"}
BLOCKED_AGENTS = tuple(name.lower() for name in AI_TRAINING_BOTS if name not in ROBOTS_TXT_ONLY)

# Nomes conhecidos que aparecem no resumo com o próprio nome (os de IA acima também aparecem).
KNOWN_AGENTS = AI_TRAINING_BOTS + (
    "Googlebot", "Google-InspectionTool", "GoogleOther", "AdsBot-Google", "Storebot-Google", "bingbot", "BingPreview",
    "DuckDuckBot", "YandexBot", "Baiduspider", "Applebot", "OAI-SearchBot", "ChatGPT-User", "PerplexityBot",
    "Perplexity-User", "Claude-User", "Claude-SearchBot", "facebookexternalhit", "WhatsApp", "Twitterbot",
    "LinkedInBot", "TelegramBot", "Slackbot", "Discordbot", "AhrefsBot", "SemrushBot", "MJ12bot", "DotBot",
    "DataForSeoBot", "BLEXBot", "Barkrowler", "SeekportBot", "serpstatbot", "SeznamBot", "Qwantbot",
    "UptimeRobot", "python-requests", "python-httpx", "aiohttp", "curl", "Wget", "Go-http-client",
    "okhttp", "axios", "node-fetch", "Scrapy", "HeadlessChrome",
)
_KNOWN_LOWER = tuple((name.lower(), name) for name in KNOWN_AGENTS)
_GENERIC_BOT_WORDS = ("bot", "crawl", "spider", "scrap", "fetch", "http", "headless", "python", "java/")

# Endereços que só redirecionam ou pedem login: para um robô são milhares de links novos que não levam a nada.
EXTRA_DISALLOW = ("/biblia/versiculo/", "/entrar", "/cadastro", "/presente", "/leitor/")
# Variações do gerador de cartões (/cartao/<id>?estilo=...&letra=...): cada combinação de fundo, formato, letra,
# tamanho, cor e destaque é um endereço novo. Em 23/12/2026 o Googlebot abria mais de mil delas a cada 10 minutos, quase
# todas de um só versículo, e a banda do site foi de ~0,3 GB para ~1,7 GB por dia. A página limpa /cartao/<id> (a do
# mapa do site, com canônico) continua aberta, e as imagens /cartao/<id>.png?... também (são as do sitemap de imagens e
# das prévias). Google e Bing usam a regra mais longa que casa, então o Allow das imagens vence o Disallow com "?".
PATTERN_RULES = ("Disallow: /cartao/*?", "Allow: /cartao/*.png?", "Allow: /cartao/*.jpg?")

# Telas que só uma pessoa usa. Robôs que se declaram robôs e não estão na lista abaixo recebem 403 nelas.
AUTH_PATHS = ("/entrar", "/cadastro")
AUTH_PREFIXES = ("/auth/",)
# Buscadores obedecem ao robots.txt e prévias de link (WhatsApp, Facebook...) mostram o convite para criar conta.
AUTH_ALLOWED = {
    "Googlebot", "Google-InspectionTool", "GoogleOther", "AdsBot-Google", "Storebot-Google", "bingbot", "BingPreview",
    "DuckDuckBot", "YandexBot", "Baiduspider", "Applebot", "facebookexternalhit", "WhatsApp", "Twitterbot", "LinkedInBot",
    "TelegramBot", "Slackbot", "Discordbot", "OAI-SearchBot", "ChatGPT-User", "PerplexityBot", "Perplexity-User",
    "Claude-User", "Claude-SearchBot", "navegador",
}
# Quantas vezes um mesmo IP pode abrir /entrar e /cadastro por janela. Uma pessoa abre poucas vezes; um grupo inteiro
# de igreja no mesmo Wi-Fi criando conta junto ainda cabe com folga.
AUTH_VIEWS_PER_IP = 100
AUTH_MAX_IPS = 5000     # memória: acima disso a janela recomeça

# Em 26/12/2026 um robô abriu /entrar e /cadastro cerca de 32 mil vezes em 20 horas, quase sempre de um IP diferente e com o
# agente de um navegador comum, então nem o nome nem o limite por IP o seguravam. O que ele não faz é guardar cookies.
# GATE_KEY marca na sessão (o mesmo cookie do site, nenhum novo) que o navegador já passou pela conferência.
# AUTH_GATE=0 desliga a conferência sem publicar de novo (saída de emergência).
GATE_KEY = "porta"

# Redes de servidores alugados (nuvem) de onde só chega robô com nome de navegador comum. Não são de provedor de
# internet, então gente de casa ou de celular não sai por elas; quem usa uma VPN hospedada ali lê o aviso curto.
# 47.79.192.0/18 (Alibaba Cloud): desde 29/12/2026, 13h, um robô guarda cookies, passa pela conferência de entrada e
# faz uns 1.600 pedidos por hora ao site, em ondas de 40 minutos, espalhados por 47.79.200 a 47.79.207.
# Outras redes entram sem publicar de novo pela variável BLOCKED_NETS da Render (separadas por vírgula).
BLOCKED_NETS = ("47.79.192.0/18",)
BLOCKED_NET_TEXT = ("Esta rede está bloqueada por causa de acessos automáticos. "
                    "Se você usa uma VPN, desligue-a e abra a página de novo.")
GATE_PAGE = """<!doctype html>
<html lang="pt-BR"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="robots" content="noindex"><meta name="color-scheme" content="light dark"><title>Bíblia de Bolso</title>
<style>body{margin:0;min-height:90vh;display:grid;place-content:center;padding:1.5rem;text-align:center;font:1.05rem/1.5 system-ui,sans-serif}
main{max-width:24rem;animation:aparece .2s 1.5s both}main.agora{animation:none}@keyframes aparece{from{opacity:0}}
a{display:inline-block;padding:.7rem 1.4rem;border-radius:.7rem;background:#234a3a;color:#fff;text-decoration:none}</style></head>
<body><main><p id="aviso">Abrindo a página de entrada.</p><p><a href="">Continuar</a></p></main>
<script nonce="%s">
(function () {
  var last = 0;
  try { last = +sessionStorage.getItem("porta") || 0; sessionStorage.setItem("porta", Date.now()); } catch (e) { last = Date.now(); }
  if (navigator.cookieEnabled && Date.now() - last > 15000) { location.reload(); return; }
  document.querySelector("main").className = "agora";
  document.getElementById("aviso").textContent = "Toque em Continuar. Se esta tela voltar, libere os cookies deste site: é um cookie que mantém você na conta.";
})();
</script></body></html>"""

WINDOW_SECONDS = 600
MAX_KEYS = 400          # limite de linhas guardadas por janela, para a memória não crescer com caminhos ou agentes estranhos


def robots_lines(base_disallow, sitemap_url):
    """Monta o robots.txt: primeiro um bloco que fecha o site aos robôs de treino de IA, depois a regra geral."""
    lines = [f"User-agent: {name}" for name in AI_TRAINING_BOTS]
    lines += ["Disallow: /", ""]
    lines.append("User-agent: *")
    lines += [f"Disallow: {path}" for path in tuple(base_disallow) + EXTRA_DISALLOW]
    lines += list(PATTERN_RULES)
    lines.append(f"Sitemap: {sitemap_url}")
    return lines


def classify(agent):
    """Devolve (nome do visitante, é robô de treino bloqueado?). Navegadores comuns viram 'navegador'."""
    agent = (agent or "").strip()
    if not agent:
        return "sem agente", False
    low = agent.lower()
    blocked = any(name in low for name in BLOCKED_AGENTS)
    for name_low, name in _KNOWN_LOWER:
        if name_low in low:
            return name, blocked
    if any(word in low for word in _GENERIC_BOT_WORDS):
        return "outro robô: " + agent[:80], blocked
    return "navegador", blocked


def parse_nets(values):
    """Lê as redes escritas em texto. Uma escrita errada é ignorada com aviso, para nunca derrubar o site."""
    nets = []
    for value in values:
        value = value.strip()
        if not value:
            continue
        try:
            net = ipaddress.ip_network(value, strict=False)
        except ValueError:
            logging.getLogger(__name__).warning("Rede ignorada em BLOCKED_NETS: %s", value[:50])
            continue
        # Uma rede larga demais (0.0.0.0/0 por engano) fecharia o site para todo mundo.
        if net.prefixlen < (12 if net.version == 4 else 24):
            logging.getLogger(__name__).warning("Rede larga demais ignorada em BLOCKED_NETS: %s", value[:50])
            continue
        nets.append(net)
    return tuple(nets)


def blocked_net(ip, nets):
    """A rede barrada a que o IP pertence, em texto, ou ''."""
    try:
        addr = ipaddress.ip_address((ip or "").strip())
    except ValueError:
        return ""
    return next((str(net) for net in nets if addr.version == net.version and addr in net), "")


def is_auth_path(path):
    path = path or "/"
    return path.rstrip("/") in AUTH_PATHS or path.startswith(AUTH_PREFIXES)


def auth_refused(name):
    """Robô que se declara robô (ou nem manda agente) e não é buscador nem prévia de link."""
    return name not in AUTH_ALLOWED


class AuthThrottle:
    """Conta, só na memória e por janela, quantas vezes cada IP abriu as telas de entrada e cadastro."""

    def __init__(self, limit=AUTH_VIEWS_PER_IP, window=WINDOW_SECONDS, clock=time.monotonic):
        self.limit, self.window, self.clock = limit, window, clock
        self.lock = threading.Lock()
        self.started, self.seen = clock(), {}

    def hit(self, ip):
        """Soma uma abertura. Devolve os segundos de espera quando passou do limite, ou 0."""
        with self.lock:
            now = self.clock()
            if now - self.started >= self.window or len(self.seen) >= AUTH_MAX_IPS:
                self.started, self.seen = now, {}
            count = self.seen[ip] = self.seen.get(ip, 0) + 1
            if count <= self.limit:
                return 0
            return max(1, int(self.window - (now - self.started)))


def path_group(path):
    """Agrupa o caminho pelos dois primeiros pedaços (/biblia/gen/1 -> /biblia/gen) para o resumo não explodir."""
    parts = [p for p in (path or "/").split("/") if p][:2]
    if parts and parts[0] == "static":
        return "/static"
    return "/" + "/".join(parts)


def ip_block(ip):
    """Só a rede (/24 no IPv4, /48 no IPv6), nunca o IP inteiro."""
    try:
        addr = ipaddress.ip_address((ip or "").strip())
    except ValueError:
        return "?"
    prefix = 24 if addr.version == 4 else 48
    return str(ipaddress.ip_network(f"{addr}/{prefix}", strict=False))


def _human(n):
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} GB"


class TrafficCounter:
    """Soma pedidos e bytes por visitante numa janela de tempo e devolve a linha de resumo quando ela fecha."""

    def __init__(self, window=WINDOW_SECONDS, clock=time.monotonic):
        self.window = window
        self.clock = clock
        self.lock = threading.Lock()
        self._reset(clock())

    def _reset(self, now):
        self.started = now
        self.total = [0, 0]
        self.agents = {}         # nome -> [pedidos, bytes, bloqueados]
        self.paths = {}          # (nome, grupo de caminho) -> pedidos
        self.gate = [0, 0]       # telas de entrada e cadastro: [paradas na conferência, abertas depois dela]
        self.opened_nets = {}    # rede -> telas de entrada e cadastro abertas depois da conferência
        self.refused_nets = {}   # rede barrada -> pedidos recusados
        self.browser_nets = {}   # rede -> pedidos, para 'navegador' e 'outro robô' (robôs sem nome conhecido)

    def add(self, name, path, size, blocked=False, ip="", gate="", refused=""):
        """Conta um pedido. Devolve a linha de resumo se a janela anterior acabou de fechar, ou None."""
        line = None
        with self.lock:
            now = self.clock()
            if now - self.started >= self.window:
                line = self._summary(now)
                self._reset(now)
            self.total[0] += 1
            self.total[1] += size
            if gate:
                self.gate[0 if gate == "parada" else 1] += 1
            if refused:
                self.refused_nets[refused] = self.refused_nets.get(refused, 0) + 1
            entry = self.agents.get(name)
            if entry is None and len(self.agents) < MAX_KEYS:
                entry = self.agents[name] = [0, 0, 0]
            if entry is not None:
                entry[0] += 1
                entry[1] += size
                entry[2] += int(blocked)
            key = (name, path_group(path))
            if key in self.paths or len(self.paths) < MAX_KEYS:
                self.paths[key] = self.paths.get(key, 0) + 1
            if ip and (name == "navegador" or name.startswith("outro robô")):
                net = ip_block(ip)
                if gate == "aberta" and (net in self.opened_nets or len(self.opened_nets) < MAX_KEYS):
                    self.opened_nets[net] = self.opened_nets.get(net, 0) + 1
                if net in self.browser_nets or len(self.browser_nets) < MAX_KEYS:
                    self.browser_nets[net] = self.browser_nets.get(net, 0) + 1
        return line

    def _summary(self, now):
        minutes = max(1, round((now - self.started) / 60))
        if not self.total[0]:
            return None
        parts = [f"Tráfego {minutes} min: {self.total[0]} pedidos, {_human(self.total[1])}"]
        ranked = sorted(self.agents.items(), key=lambda item: item[1][1], reverse=True)[:8]
        for name, (count, size, blocked) in ranked:
            top = sorted(((g, c) for (n, g), c in self.paths.items() if n == name), key=lambda item: item[1], reverse=True)[:3]
            where = ", ".join(f"{g} {c}" for g, c in top)
            extra = f", {blocked} bloqueados" if blocked else ""
            parts.append(f"{name}: {count} pedidos, {_human(size)}{extra} ({where})")
        if any(self.gate):
            parts.append(f"conferência de entrada: {self.gate[0]} paradas, {self.gate[1]} abertas")
        # Só as redes que repetem: diz de onde vem o robô que passa, sem registrar a visita de uma pessoa.
        opened = sorted(((n, c) for n, c in self.opened_nets.items() if c >= 5), key=lambda item: item[1], reverse=True)[:6]
        if opened:
            parts.append("redes que abriram: " + ", ".join(f"{n} {c}" for n, c in opened))
        if self.refused_nets:
            parts.append("redes barradas: " + ", ".join(f"{n} {c}" for n, c in sorted(self.refused_nets.items())))
        busy = sorted(((n, c) for n, c in self.browser_nets.items() if c >= 50), key=lambda item: item[1], reverse=True)[:8]
        if busy:
            parts.append("redes sem nome conhecido com muitos pedidos: " + ", ".join(f"{n} {c}" for n, c in busy))
        return " | ".join(parts)


counter = TrafficCounter()


class _CountedBody:
    """Envolve uma resposta em fluxo (áudio, resposta da IA aos poucos) sem tamanho conhecido:
    soma os bytes conforme saem e avisa ao fechar, sem segurar o fluxo nem esquecer de fechar o gerador."""

    def __init__(self, body, done):
        self.body, self.done, self.size = body, done, 0

    def __iter__(self):
        for chunk in self.body:
            self.size += len(chunk) if isinstance(chunk, (bytes, bytearray, memoryview)) else len(str(chunk).encode())
            yield chunk

    def close(self):
        try:
            close = getattr(self.body, "close", None)
            if close:
                close()
        finally:
            self.done(self.size)


def install(app):
    """Liga o bloqueio dos robôs de treino de IA e o resumo de tráfego. Registre antes da compressão,
    porque o Flask roda os after_request de trás para frente e o tamanho contado deve ser o já comprimido."""
    from flask import Response, request, session

    import core

    # Nos testes a conferência fica desligada, para cada um abrir /entrar direto; quem a testa liga com AUTH_GATE=True.
    app.config.setdefault("AUTH_GATE", not app.config.get("TESTING") and os.getenv("AUTH_GATE", "1") != "0")
    nets = app.config.setdefault("BLOCKED_NETS", parse_nets(BLOCKED_NETS + tuple(os.getenv("BLOCKED_NETS", "").split(","))))
    throttle = app.extensions["auth_throttle"] = AuthThrottle()

    @app.before_request
    def refuse_ai_training_bots():
        name, blocked = classify(request.headers.get("User-Agent"))
        request.environ["biblia.agent"] = (name, blocked)
        if blocked and request.path != "/robots.txt":
            # Sem cache compartilhado: a mesma URL continua aberta para navegadores e buscadores.
            return Response("", status=403, headers={"Cache-Control": "no-store", "Vary": "User-Agent"})
        # Buscadores e prévias de link têm nome próprio e quem já entrou na conta tem a sessão: nenhum dos dois é conferido.
        unnamed = name in ("navegador", "sem agente") or name.startswith("outro robô")
        if nets and unnamed and request.path != "/robots.txt":
            net = blocked_net(core.client_ip(), nets)
            if net and not session.get("user_id"):
                request.environ["biblia.refused"] = net
                request.environ["biblia.agent"] = (name, True)
                return Response(BLOCKED_NET_TEXT, status=403, mimetype="text/plain", headers={"Cache-Control": "no-store"})
        if is_auth_path(request.path):
            if auth_refused(name):
                request.environ["biblia.agent"] = (name, True)
                return Response("", status=403, headers={"Cache-Control": "no-store", "Vary": "User-Agent"})
            if request.method in ("GET", "HEAD") and request.path.rstrip("/") in AUTH_PATHS:
                wait = throttle.hit(core.client_ip())
                if wait:
                    request.environ["biblia.agent"] = (name, True)
                    body = "Muitas aberturas desta tela a partir da sua rede. Tente de novo em alguns minutos."
                    return Response(body, status=429, mimetype="text/plain",
                                    headers={"Retry-After": str(wait), "Cache-Control": "no-store"})
                # Buscadores e prévias de link têm nome próprio e não passam por aqui.
                if name == "navegador" and app.config["AUTH_GATE"]:
                    if session:      # qualquer coisa na sessão prova que este navegador devolve o cookie do site
                        request.environ["biblia.gate"] = "aberta"
                    else:
                        session[GATE_KEY] = 1
                        request.environ["biblia.gate"] = "parada"
                        request.environ["biblia.agent"] = (name, True)
                        body = GATE_PAGE % app.jinja_env.globals["csp_nonce"]()
                        return Response(body, status=403, mimetype="text/html", headers={"Cache-Control": "no-store"})

    @app.after_request
    def count_traffic(response):
        try:
            name, blocked = request.environ.get("biblia.agent") or classify(request.headers.get("User-Agent"))
            # HEAD, 304 e 204 só mandam cabeçalhos: o Content-Length ainda fala do arquivo, não do que saiu.
            no_body = request.method == "HEAD" or response.status_code in (204, 304) or response.status_code < 200
            gate, refused = request.environ.get("biblia.gate", ""), request.environ.get("biblia.refused", "")
            unnamed = name == "navegador" or name.startswith("outro robô")
            path, ip = request.path, core.client_ip() if unnamed and not refused else ""
            denied = blocked and response.status_code in (403, 429)

            def record(size):
                try:
                    line = counter.add(name, path, size, blocked=denied, ip=ip, gate=gate, refused=refused)
                    if line:
                        print(line, flush=True)
                except Exception as error:     # o resumo nunca pode derrubar uma página
                    app.logger.warning("Falha no resumo de tráfego: %s", type(error).__name__)

            if not no_body and response.content_length is None and response.is_streamed:
                # Fluxo sem tamanho: conta o que de fato sair, quando a resposta for fechada.
                response.response = _CountedBody(response.response, record)
            else:
                record(0 if no_body else (response.content_length or 0))
        except Exception as error:     # o resumo nunca pode derrubar uma página
            app.logger.warning("Falha no resumo de tráfego: %s", type(error).__name__)
        return response
