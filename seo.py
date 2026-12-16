"""robots.txt, sitemap.xml, service worker e página offline."""
from flask import g, Blueprint, Response, current_app, render_template, request, url_for

from accounts import admin_required

bp = Blueprint("seo", __name__)
PUBLIC_PAGES = ("reader", "bible.index", "journey.hoje", "journey.practice", "reading_plans.index", "shop.home",
                "donations.about", "donations.donate")


def _origin():
    return (current_app.config.get("PUBLIC_BASE_URL") or "").rstrip("/")


@bp.get("/robots.txt")
def robots():
    if current_app.config.get("HOMOLOGACAO"):
        return Response("User-agent: *\nDisallow: /\n", mimetype="text/plain")
    lines = ["User-agent: *", "Disallow: /ademir", "Disallow: /conta", "Disallow: /estudo", "Disallow: /api/",
             "Disallow: /loja/pedido", "Disallow: /loja/carrinho", "Disallow: /loja/finalizar", "Disallow: /n/", "Disallow: /p/", "Disallow: /presente/acompanhar/",
             f"Sitemap: {_origin()}/sitemap.xml"]
    return Response("\n".join(lines) + "\n", mimetype="text/plain")


@bp.get("/sitemap.xml")
def sitemap():
    from reading_plans import PLANS
    paths = []
    for endpoint in PUBLIC_PAGES:
        try:
            paths.append(url_for(endpoint))
        except Exception:   # um endereço ainda inexistente não deve derrubar o mapa
            continue
    for slug, plan in PLANS.items():
        paths.append(url_for("reading_plans.detail", slug=slug))
    body = "".join(f"<url><loc>{_origin()}{path}</loc></url>" for path in paths)
    xml = f'<?xml version="1.0" encoding="UTF-8"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{body}</urlset>'
    return Response(xml, mimetype="application/xml")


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
