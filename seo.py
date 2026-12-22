"""robots.txt, sitemap.xml, service worker e página offline."""
from markupsafe import escape
from flask import g, Blueprint, Response, current_app, render_template, request, url_for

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


@bp.get("/sitemap.xml")
def sitemap():
    from reading_plans import PLANS
    paths = []
    for endpoint in PUBLIC_PAGES:
        try:
            paths.append(url_for(endpoint))
        except Exception:   # um endereço ainda inexistente não deve derrubar o mapa
            continue
    paths.extend(INFORMATION_PAGES)
    from reading_plans import _by_book
    paths.append(url_for("reading_plans.books_index"))
    for slug, plan in PLANS.items():
        paths.append(url_for("reading_plans.detail", slug=slug))
        # Cada lição tem endereço permanente e fica aberta sem cadastro.
        paths.extend(url_for("reading_plans.detail", slug=slug, day=day) for day in range(1, len(plan.readings) + 1))
    for book in _by_book():
        paths.append(url_for("reading_plans.book_page", book=book))
    from journey_content import MOODS
    for mood in MOODS:
        paths.append(url_for("journey.mood", slug=mood[0]))
    from journey_content import THEMES
    import datas_cristas
    paths.append(url_for("journey.themes"))
    # Páginas de datas cristãs só entram no mapa quando abrem (30 dias antes da data) e não saem mais.
    paths.extend(url_for("journey.theme", slug=theme[0]) for theme in THEMES if datas_cristas.published(theme[0]))
    # Os capítulos são o maior conteúdo público do site: cada um tem endereço próprio.
    # Um capítulo longo ocupa várias aberturas de livro; cada abertura tem o seu endereço canônico (o mesmo que a
    # página declara), senão só os primeiros versículos de cada capítulo chegam ao Google.
    from bible_browser import _contents, _leaf_url, _spread_anchor
    by_book, _, leaves = _contents()
    for book_code, chapters in by_book.items():
        for chapter in chapters:
            paths.append(url_for("bible.chapter", book_code=book_code, chapter=chapter))
    paths.extend(_leaf_url(leaf) for leaf in leaves if leaf.local > 1 and _spread_anchor(leaves, leaf) == leaf)
    import community
    from core import get_db
    paths.extend(community.sitemap_paths(get_db()))
    body = "".join(f"<url><loc>{_origin()}{escape(path)}</loc></url>" for path in dict.fromkeys(paths))
    xml = f'<?xml version="1.0" encoding="UTF-8"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{body}</urlset>'
    return Response(xml, mimetype="application/xml", headers={"Cache-Control": "public, max-age=3600"})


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
