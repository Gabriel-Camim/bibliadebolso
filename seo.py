"""robots.txt, sitemap.xml (e a saúde do mapa), chave do IndexNow, service worker e página offline."""
import html
import re
import time
from urllib.parse import urlsplit

from markupsafe import escape
from flask import g, Blueprint, Response, abort, current_app, render_template, request, url_for

from accounts import admin_required

bp = Blueprint("seo", __name__)
# /biblia não entra: ele só redireciona para Gênesis 1, e o mapa deve listar endereços finais.
PUBLIC_PAGES = ("reader", "journey.hoje", "journey.practice", "reading_plans.index", "shop.home",
                "donations.about", "donations.donate", "bible_search.index", "prayer.room", "journey.moods",
                "helpme.home", "shop.wholesale", "shop.policy")
INFORMATION_PAGES = ("/sobre", "/privacidade", "/termos")


def _origin():
    return (current_app.config.get("PUBLIC_BASE_URL") or "").rstrip("/")


@bp.get("/robots.txt")
def robots():
    if current_app.config.get("HOMOLOGACAO"):
        return Response("User-agent: *\nDisallow: /\n", mimetype="text/plain")
    import robots_guard
    base = ("/ademir", "/conta", "/estudo", "/api/", "/loja/pedido", "/loja/carrinho", "/loja/finalizar", "/n/", "/p/",
            "/presente/acompanhar/")
    lines = robots_guard.robots_lines(base, f"{_origin()}/sitemap.xml")
    return Response("\n".join(lines) + "\n", mimetype="text/plain",
                    headers={"Cache-Control": "public, max-age=3600"})


def _main_pages():
    """Páginas principais do site, as primeiras do mapa (e as que a saúde do mapa confere toda semana)."""
    paths = []
    for endpoint in PUBLIC_PAGES:
        try:
            paths.append(url_for(endpoint))
        except Exception:   # um endereço ainda inexistente não deve derrubar o mapa
            continue
    paths.extend(INFORMATION_PAGES)
    return paths


def _version(*parts):
    """Impressão curta do conteúdo de uma página, para o aviso ao IndexNow saber quando ela mudou."""
    import hashlib
    return hashlib.sha256(repr(parts).encode()).hexdigest()[:16]


def sitemap_entries():
    """[(caminho, versão)] de tudo o que vai no sitemap, na ordem dele e sem repetição. A versão muda quando o
    conteúdo da página muda (trilhas, temas, humores); onde ela seria cara de calcular fica vazia."""
    from reading_plans import PLANS
    entries = [(path, "") for path in _main_pages()]
    from reading_plans import _by_book
    by_book = _by_book()
    entries.append((url_for("reading_plans.books_index"), _version(tuple(by_book))))
    for slug, plan in PLANS.items():
        entries.append((url_for("reading_plans.detail", slug=slug), _version(plan)))
        # Cada lição tem endereço permanente e fica aberta sem cadastro.
        entries.extend((url_for("reading_plans.detail", slug=slug, day=day), _version(plan.title, reading))
                       for day, reading in enumerate(plan.readings, 1))
    for book, lessons in by_book.items():
        entries.append((url_for("reading_plans.book_page", book=book),
                        _version(tuple((p.slug, day, reading.key) for p, day, reading in lessons))))
    from journey_content import MOODS
    for mood in MOODS:
        entries.append((url_for("journey.mood", slug=mood[0]), _version(mood)))
    from journey_content import THEMES
    import datas_cristas
    # Páginas de datas cristãs só entram no mapa quando abrem (30 dias antes da data) e não saem mais.
    live = [theme for theme in THEMES if datas_cristas.published(theme[0])]
    entries.append((url_for("journey.themes"), _version(tuple(theme[:3] for theme in live))))
    entries.extend((url_for("journey.theme", slug=theme[0]), _version(theme)) for theme in live)
    # Cartões prontos: as coleções das datas abertas e o gerador dos versículos da lista do versículo do dia (as imagens
    # vão em sitemap_images, para o Google Imagens).
    import verse_card
    entries.append((url_for("cartao.collections"), _version(verse_card.VERSAO, tuple(theme[0] for theme in live))))
    entries.extend((url_for("cartao.collection_page", slug=theme[0]), _version(verse_card.VERSAO, theme))
                   for theme in live)
    entries.extend((url_for("cartao.page", verse_id=verse_id), "") for verse_id in _card_verse_ids())
    # Os capítulos são o maior conteúdo público do site: cada um tem endereço próprio.
    # Um capítulo longo ocupa várias aberturas de livro; cada abertura tem o seu endereço canônico (o mesmo que a
    # página declara), senão só os primeiros versículos de cada capítulo chegam ao Google.
    from bible_browser import _contents, _leaf_url, _spread_anchor
    by_book, _, leaves = _contents()
    for book_code, chapters in by_book.items():
        for chapter in chapters:
            entries.append((url_for("bible.chapter", book_code=book_code, chapter=chapter), ""))
    entries.extend((_leaf_url(leaf), "") for leaf in leaves if leaf.local > 1 and _spread_anchor(leaves, leaf) == leaf)
    import community
    from core import get_db
    entries.extend((path, "") for path in community.sitemap_paths(get_db()))
    first = {}
    for path, version in entries:
        first.setdefault(path, version)
    return list(first.items())


def _card_verse_ids():
    """Versículos da lista curada do versículo do dia (os mais procurados), que ganham página de cartão no mapa."""
    import daily_verses
    import journey
    ids = []
    for ref in daily_verses.daily_refs():
        verse = journey.verse_by_reference(*ref)
        if verse:
            ids.append(verse["id"])
    return ids


def sitemap_images():
    """{caminho: [endereços absolutos das imagens]} para o <image:image> do sitemap."""
    import datas_cristas
    import verse_card
    from journey_content import THEMES
    base = _origin()
    images = {}
    for theme in THEMES:
        if datas_cristas.published(theme[0]):
            images[url_for("cartao.collection_page", slug=theme[0])] = verse_card.collection_images(theme[0])
    for verse_id in _card_verse_ids():
        images[url_for("cartao.page", verse_id=verse_id)] = [base + verse_card.image_url(verse_id)]
    return images


def sitemap_paths():
    """Endereços do sitemap.xml, na ordem do mapa e sem repetição."""
    return [path for path, _ in sitemap_entries()]


@bp.get("/sitemap.xml")
def sitemap():
    images = sitemap_images()

    def url(path):
        pictures = "".join(f"<image:image><image:loc>{escape(src)}</image:loc></image:image>" for src in images.get(path, ())[:1000])
        return f"<url><loc>{_origin()}{escape(path)}</loc>{pictures}</url>"
    body = "".join(url(path) for path, _ in sitemap_entries())
    xml = ('<?xml version="1.0" encoding="UTF-8"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9" '
           f'xmlns:image="http://www.google.com/schemas/sitemap-image/1.1">{body}</urlset>')
    return Response(xml, mimetype="application/xml", headers={"Cache-Control": "public, max-age=3600"})


# ───────────────────────── Saúde do mapa do site ─────────────────────────
# Uma vez por semana (segunda, no relatório do dono) o servidor abre as páginas do sitemap por dentro, com o cliente de
# testes do Flask: nada sai pela rede, não gasta banda da hospedagem e não passa pelo Google. Cada página é aberta como um
# visitante sem conta, com DNT (a telemetria não conta como visita) e uma marca no pedido.
HEALTH_BUDGET = 20.0          # segundos por rodada: a chamada do agendador tem 90 s no total (curl --max-time 90)
HEALTH_SLOW = 2.0             # acima disso a página entra como lenta
HEALTH_OTHER_SHARE = 0.5      # metade do tempo para as páginas fora da Bíblia; o resto (e o que sobrar) para a Bíblia
HEALTH_CURSOR_KEY = "sitemap_health_cursor"     # onde a última rodada parou ("fora,bíblia"), em shop_settings
HEALTH_AGENT = "SaudeDoMapa/1.0 (verificador interno do proprio site; fetch)"
_clock = time.monotonic

_TITLE = re.compile(r"<title\b[^>]*>(.*?)</title>", re.I | re.S)
_DESCRIPTION = re.compile(r"""<meta\s+name=["']description["']\s+content=["']([^"']*)["']""", re.I)
_CANONICAL = re.compile(r"""<link\s+rel=["']canonical["']\s+href=["']([^"']*)["']""", re.I)


def _seconds(value):
    return f"{value:.1f}".replace(".", ",") + " s"


def _page_problems(path, response, elapsed):
    """Lista curta do que está errado numa página do mapa (vazia se está tudo certo)."""
    problems = []
    status = response.status_code
    if 300 <= status < 400:
        target = urlsplit(response.headers.get("Location", ""))
        where = (target.path or "") + (f"?{target.query}" if target.query else "")
        problems.append(f"redireciona para {where}" if where else f"redireciona ({status})")
    elif status != 200:
        problems.append(f"erro {status}")
    elif response.mimetype == "text/html":
        page = response.get_data(as_text=True)
        title = _TITLE.search(page)
        if not title or not html.unescape(title.group(1)).strip():
            problems.append("sem título")
        description = _DESCRIPTION.search(page)
        if not description or not html.unescape(description.group(1)).strip():
            problems.append("sem descrição")
        canonical = _CANONICAL.search(page)
        if not canonical and _origin():            # sem PUBLIC_BASE_URL o site não escreve canônico em página nenhuma
            problems.append("sem canônico")
        elif canonical:
            href = html.unescape(canonical.group(1)).strip()
            origin = _origin()
            own = href.removeprefix(origin) if origin and href.startswith(origin) else href
            if own != path:
                problems.append(f"canônico aponta para {own or 'vazio'}")
    if elapsed > HEALTH_SLOW:
        problems.append(f"lenta ({_seconds(elapsed)})")
    return problems


def _check_page(client, path):
    """(problemas, segundos) de uma página aberta por dentro, como visitante sem conta."""
    # Contexto próprio para cada página: sem ele o pedido de dentro herdaria o `g` (conta, banco, instantâneos) do
    # pedido do agendador, e o fechamento do banco ao fim da página não aconteceria.
    with current_app.app_context():
        started = _clock()
        try:
            response = client.get(path, headers={"User-Agent": HEALTH_AGENT, "DNT": "1", "Sec-GPC": "1"},
                                  environ_overrides={"biblia.health_check": True})
        except Exception as error:          # nos testes o Flask repassa a exceção em vez de responder 500
            return [f"erro 500 ({type(error).__name__})"], _clock() - started
        elapsed = _clock() - started
        try:
            return _page_problems(path, response, elapsed), elapsed
        finally:
            response.close()


def _read_cursor(db):
    row = db.execute("SELECT value FROM shop_settings WHERE key=?", (HEALTH_CURSOR_KEY,)).fetchone()
    try:
        other, bible = (int(part) for part in (row["value"] if row else "0,0").split(","))
    except ValueError:
        other, bible = 0, 0
    return max(other, 0), max(bible, 0)


def _save_cursor(db, other, bible):
    with db:
        db.execute("INSERT INTO shop_settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                   (HEALTH_CURSOR_KEY, f"{other},{bible}"))


def _rotated(items, start):
    start = start % len(items) if items else 0
    return items[start:] + items[:start]


def check_sitemap(budget=HEALTH_BUDGET):
    """Abre as páginas do sitemap e devolve o que achou. Chamar dentro de um pedido (o agendador).

    Toda rodada confere as páginas principais. O resto do mapa vai de onde a rodada anterior parou: primeiro as
    páginas fora da Bíblia (até metade do tempo que sobrou), depois os capítulos e aberturas da Bíblia até acabar o
    tempo, com pelo menos uma página de cada grupo por rodada.
    Assim o mapa inteiro é coberto em algumas semanas, qualquer que seja a velocidade do servidor, e nenhuma rodada
    passa de `budget` segundos (mais a última página, que já tinha começado, e a página garantida de cada grupo)."""
    from core import get_db
    db = get_db()
    paths = sitemap_paths()
    listed = set(paths)
    main = [p for p in _main_pages() if p in listed]
    # As principais também ficam no rodízio das páginas fora da Bíblia: se o tempo acabar antes de todas as
    # principais, as que faltaram ainda chegam pelo rodízio nas semanas seguintes.
    other = [p for p in paths if not p.startswith("/biblia/")]
    bible = [p for p in paths if p.startswith("/biblia/")]
    other_at, bible_at = _read_cursor(db)
    client = current_app.test_client()
    started = _clock()
    problems, checked, other_done, bible_done = [], 0, 0, 0

    seen = set()

    def run(path):
        nonlocal checked
        seen.add(path)
        found, _elapsed = _check_page(client, path)
        checked += 1
        if found:
            problems.append((path, found))

    for path in main:
        if _clock() - started >= budget:
            break
        run(path)
    # A parte das páginas fora da Bíblia vem do tempo que sobrou depois das principais (se as principais forem
    # lentas, as outras não ficam paradas para sempre), e cada grupo anda pelo menos uma página por rodada.
    after_main = _clock()
    other_until = after_main + max(0.0, budget - (after_main - started)) * HEALTH_OTHER_SHARE
    other_run = 0
    for path in _rotated(other, other_at):
        if path in seen:                         # principal já conferida nesta rodada: só avança o rodízio
            other_done += 1
            continue
        if other_run and _clock() >= other_until:
            break
        run(path)
        other_done += 1
        other_run += 1
    for path in _rotated(bible, bible_at):
        if bible_done and _clock() - started >= budget:
            break
        run(path)
        bible_done += 1
    if other_done or bible_done:
        _save_cursor(db, (other_at + other_done) % len(other) if other else 0,
                     (bible_at + bible_done) % len(bible) if bible else 0)
    return {"checked": checked, "total": len(paths), "problems": problems, "seconds": round(_clock() - started, 1),
            "stopped": checked < len(paths), "bible_checked": bible_done, "bible_total": len(bible),
            "bible_from": bible_at % len(bible) if bible else 0}


@bp.get("/<string:name>.txt")
def indexnow_key(name):
    """Arquivo de verificação do IndexNow: só a chave do site existe; qualquer outro .txt continua 404.
    /robots.txt tem regra própria e vence esta (regras sem variável têm prioridade)."""
    import indexnow
    body = indexnow.key_file(name)
    if body is None:
        abort(404)
    return Response(body, mimetype="text/plain", headers={"Cache-Control": "public, max-age=86400"})


@bp.get("/sw.js")
def service_worker():
    """Na raiz para controlar o site todo. Só guarda arquivos estáticos e a página offline."""
    response = Response(render_template("sw.js"), mimetype="text/javascript")
    response.headers["Cache-Control"] = "no-cache"
    response.headers["Service-Worker-Allowed"] = "/"
    return response


@bp.get("/offline")
def offline():
    g.user = None            # o service worker guarda esta página para todos: nada da conta de quem a instalou
    return render_template("offline.html")


@bp.get("/ademir/ip")
@admin_required
def client_ip_diagnostic():
    """Mostra só os cabeçalhos que dizem de onde você veio, para decidir qual deles o limite por IP pode confiar."""
    names = ("X-Forwarded-For", "X-Real-Ip", "CF-Connecting-IP", "True-Client-IP", "Fly-Client-IP", "Forwarded", "X-Forwarded-Proto")
    seen = {name: request.headers.get(name) for name in names if request.headers.get(name)}
    seen["remote_addr (o que o servidor enxerga)"] = request.remote_addr
    seen["access_route"] = ", ".join(request.access_route)
    body = "\n".join(f"{key}: {value}" for key, value in seen.items())
    return Response(body + "\n", mimetype="text/plain", headers={"Cache-Control": "no-store"})
