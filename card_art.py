"""Acervo de fundos dos cartões: artes prontas e liberadas para uso comercial, aprovadas uma a uma pelo dono.

Nada é gerado: o painel (/ademir/cartoes/fundos) busca em acervos abertos, só aceita licenças que permitem uso
comercial sem pagar e sem obrigação de crédito ou de compartilhar igual (domínio público, CC0 e a licença do Pixabay),
guarda a ficha de cada arte (origem, autor, licença) e deixa a arte pendente até o dono aprovar. Só as aprovadas
aparecem no gerador (estilo "arte-<id>").

Fontes:
  met       The Metropolitan Museum of Art, Open Access (isPublicDomain: CC0). Sem chave.
  aic       Art Institute of Chicago, API pública (is_public_domain: CC0). Sem chave.
  commons   Wikimedia Commons, só arquivos marcados CC0 ou domínio público. Sem chave.
  pixabay   Pixabay (licença própria, uso comercial livre, inclui artes feitas com IA). Precisa de PIXABAY_API_KEY.

As artes vão para o bucket R2 dos áudios (object_store.py), porque a Render apaga o disco a cada deploy.
"""
import hashlib
import html
import os
import re
import threading
import time
from io import BytesIO
from pathlib import Path

import requests
from flask import abort, current_app, flash, redirect, render_template, request, Response, url_for

from accounts import admin_required
from core import get_db
import object_store
from verse_card import bp

FONTES = {
    "met": "The Met (domínio público)",
    "aic": "Art Institute of Chicago (domínio público)",
    "commons": "Wikimedia Commons (CC0 ou domínio público)",
    "pixabay": "Pixabay (licença Pixabay)",
}
# Fontes no painel. The Met e Pixabay ficam guardadas no código, mas fora do painel por decisão do dono (22/12):
# o The Met recusou a busca vinda do servidor e o Pixabay precisa de chave. Para voltar, inclua aqui.
ATIVAS = ("aic", "commons")
LICENCAS = {
    "met": ("Domínio público (CC0)", "https://www.metmuseum.org/policies/image-resources"),
    "aic": ("Domínio público (CC0)", "https://www.artic.edu/open-access/open-access-images"),
    "commons_cc0": ("CC0", "https://creativecommons.org/publicdomain/zero/1.0/"),
    "commons_pd": ("Domínio público", "https://commons.wikimedia.org/wiki/Commons:Licensing"),
    "pixabay": ("Licença Pixabay", "https://pixabay.com/service/license-summary/"),
}
ESTADOS = ("pendente", "aprovada", "recusada")
MAX_LADO = 2400               # guardamos até 2400 px no lado maior: cobre o papel de parede (2340) sem pesar
MIN_LADO = 1000               # menor que isso fica borrado no cartão de 1080 px
MAX_BYTES = 30 * 1024 * 1024  # imagem original maior que isso nem é baixada
POR_BUSCA = 6                 # artes importadas por clique (cada uma é baixada e reduzida)
POR_PAGINA = 60               # artes por página no painel
AGENT = "BibliaDeBolso/1.0 (acervo de fundos de cartoes; https://bibliadebolso.com)"
_approved = {"at": 0.0, "rows": None}


def init(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS card_art(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            source TEXT NOT NULL,
            source_id TEXT NOT NULL,
            title TEXT NOT NULL DEFAULT '',
            author TEXT NOT NULL DEFAULT '',
            date_text TEXT NOT NULL DEFAULT '',
            license TEXT NOT NULL,
            license_url TEXT NOT NULL,
            page_url TEXT NOT NULL,
            width INTEGER NOT NULL,
            height INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'pendente' CHECK(status IN ('pendente','aprovada','recusada')),
            search TEXT NOT NULL DEFAULT '',
            created INTEGER NOT NULL,
            decided INTEGER,
            UNIQUE(source, source_id)
        );
        CREATE INDEX IF NOT EXISTS card_art_status ON card_art(status, id);
    """)


# ───────────────────────── Fontes ─────────────────────────

def _get(url, **params):
    response = requests.get(url, params=params or None, headers={"User-Agent": AGENT}, timeout=(4, 15))
    response.raise_for_status()
    return response.json()


def _clean(value, size=200):
    text = re.sub(r"<[^>]+>", " ", html.unescape(str(value or "")))
    return re.sub(r"\s+", " ", text).strip()[:size]


def search_met(term, limit):
    found = _get("https://collectionapi.metmuseum.org/public/collection/v1/search",
                 q=term, hasImages="true", isPublicDomain="true")
    out = []
    for object_id in (found.get("objectIDs") or [])[:limit * 4]:
        if len(out) >= limit:
            break
        try:
            item = _get(f"https://collectionapi.metmuseum.org/public/collection/v1/objects/{int(object_id)}")
        except requests.RequestException:          # uma obra que não abre não derruba a busca inteira
            continue
        if not item.get("isPublicDomain") or not item.get("primaryImage"):
            continue
        license, url = LICENCAS["met"]
        out.append({"source": "met", "source_id": str(item.get("objectID") or object_id),
                    "title": _clean(item.get("title")), "author": _clean(item.get("artistDisplayName")),
                    "date_text": _clean(item.get("objectDate"), 60), "license": license, "license_url": url,
                    "page_url": item.get("objectURL") or f"https://www.metmuseum.org/art/collection/search/{object_id}",
                    "image_url": item["primaryImage"]})
    return out


def search_aic(term, limit):
    found = _get("https://api.artic.edu/api/v1/artworks/search", q=term, limit=limit * 3,
                 fields="id,title,artist_display,date_display,image_id,is_public_domain",
                 **{"query[term][is_public_domain]": "true"})
    iiif = (found.get("config") or {}).get("iiif_url") or "https://www.artic.edu/iiif/2"
    out = []
    for item in found.get("data") or []:
        if len(out) >= limit:
            break
        if not item.get("is_public_domain") or not item.get("image_id"):
            continue
        license, url = LICENCAS["aic"]
        out.append({"source": "aic", "source_id": str(item["id"]), "title": _clean(item.get("title")),
                    "author": _clean((item.get("artist_display") or "").split("\n")[0]),
                    "date_text": _clean(item.get("date_display"), 60), "license": license, "license_url": url,
                    "page_url": f"https://www.artic.edu/artworks/{int(item['id'])}",
                    "image_url": f"{iiif}/{item['image_id']}/full/1686,/0/default.jpg"})
    return out


def _commons_license(meta):
    """CC0 ou domínio público; qualquer outra coisa (CC BY, CC BY-SA, não comercial, sem licença) fica de fora."""
    short = _clean((meta.get("LicenseShortName") or {}).get("value"), 80).lower()
    code = _clean((meta.get("License") or {}).get("value"), 40).lower()
    if code == "cc0" or short.startswith("cc0"):
        return LICENCAS["commons_cc0"]
    if code in ("pd", "public domain") or short.startswith("public domain"):
        return LICENCAS["commons_pd"]
    return None


def search_commons(term, limit):
    found = _get("https://commons.wikimedia.org/w/api.php", action="query", format="json", generator="search",
                 gsrsearch=f"{term} filetype:bitmap", gsrnamespace=6, gsrlimit=limit * 5, prop="imageinfo",
                 iiprop="url|size|mime|extmetadata", iiurlwidth=MAX_LADO)
    out = []
    pages = sorted(((found.get("query") or {}).get("pages") or {}).values(), key=lambda p: p.get("index", 0))
    for page in pages:
        if len(out) >= limit:
            break
        info = (page.get("imageinfo") or [{}])[0]
        meta = info.get("extmetadata") or {}
        licensed = _commons_license(meta)
        if not licensed or info.get("mime") not in ("image/jpeg", "image/png"):
            continue
        if min(info.get("width") or 0, info.get("height") or 0) < MIN_LADO:
            continue
        title = _clean((meta.get("ObjectName") or {}).get("value")) or re.sub(r"^File:|\.\w+$", "", page.get("title", ""))
        out.append({"source": "commons", "source_id": str(page.get("pageid")), "title": _clean(title),
                    "author": _clean((meta.get("Artist") or {}).get("value")),
                    "date_text": _clean((meta.get("DateTimeOriginal") or {}).get("value"), 60),
                    "license": licensed[0], "license_url": licensed[1],
                    "page_url": info.get("descriptionurl") or "", "image_url": info.get("thumburl") or info.get("url")})
    return out


def pixabay_key():
    return (os.environ.get("PIXABAY_API_KEY") or "").strip()


def search_pixabay(term, limit):
    key = pixabay_key()
    if not key:
        return []
    found = _get("https://pixabay.com/api/", key=key, q=term[:100], lang="pt", safesearch="true",
                 per_page=max(3, min(limit * 3, 200)), min_width=MIN_LADO, min_height=MIN_LADO)
    out = []
    for item in found.get("hits") or []:
        if len(out) >= limit:
            break
        license, url = LICENCAS["pixabay"]
        out.append({"source": "pixabay", "source_id": str(item["id"]), "title": _clean(item.get("tags")),
                    "author": _clean(item.get("user")), "date_text": "", "license": license, "license_url": url,
                    "page_url": item.get("pageURL") or "", "image_url": item.get("largeImageURL") or item.get("webformatURL")})
    return out


BUSCAS = {"met": search_met, "aic": search_aic, "commons": search_commons, "pixabay": search_pixabay}


# ───────────────────────── Arquivo ─────────────────────────

def _local(art_id):
    base = Path(current_app.config.get("APP_DATA_DIR") or os.getenv("APP_DATA_DIR") or "instance") / "fundos"
    base.mkdir(parents=True, exist_ok=True)
    return base / f"{int(art_id)}.jpg"


def _download(url):
    if not str(url or "").startswith("https://"):
        raise ValueError("endereço da imagem sem https")
    with requests.get(url, headers={"User-Agent": AGENT}, timeout=(4, 20), stream=True) as response:
        response.raise_for_status()
        if int(response.headers.get("Content-Length") or 0) > MAX_BYTES:
            raise ValueError("imagem grande demais")
        data = bytearray()
        for chunk in response.iter_content(256 * 1024):
            data.extend(chunk)
            if len(data) > MAX_BYTES:
                raise ValueError("imagem grande demais")
    return bytes(data)


def prepare(data):
    """Reduz a arte para até MAX_LADO px em JPEG. Devolve (bytes, largura, altura) ou levanta ValueError."""
    import render_gate
    with render_gate.heavy():
        return _prepare(data)


def _prepare(data):
    from PIL import Image
    Image.MAX_IMAGE_PIXELS = 120_000_000
    image = Image.open(BytesIO(data))
    image.draft("RGB", (MAX_LADO, MAX_LADO))      # decodifica o JPEG já reduzido: cabe nos 512 MB do servidor
    image = image.convert("RGB")
    image.thumbnail((MAX_LADO, MAX_LADO))
    if min(image.size) < MIN_LADO:
        raise ValueError("imagem pequena demais para o cartão")
    out = BytesIO()
    image.save(out, "JPEG", quality=86, optimize=True, progressive=True)
    return out.getvalue(), image.size[0], image.size[1]


def image_bytes(art_id):
    """A arte guardada (disco local, senão o R2, que volta a preencher o disco). None se não existe."""
    path = _local(art_id)
    if path.exists():
        return path.read_bytes()
    data = object_store.get(f"{int(art_id)}.jpg")
    if data:
        tmp = path.with_suffix(f".{threading.get_ident()}.part")
        tmp.write_bytes(data)
        tmp.replace(path)
    return data


def import_candidates(source, term, limit=POR_BUSCA, fetch=None, download=None):
    """Busca numa fonte e guarda até `limit` artes novas como pendentes. Devolve (novas, puladas, erro ou None)."""
    fetch = fetch or BUSCAS[source]
    download = download or _download
    try:
        candidates = fetch(term, limit * 2)
    except (requests.RequestException, ValueError, KeyError) as error:
        status = getattr(getattr(error, "response", None), "status_code", None)
        current_app.logger.warning("Acervo dos cartões: busca em %s falhou (%s%s)", source, type(error).__name__,
                                   f", HTTP {status}" if status else "")
        reason = f"o site respondeu HTTP {status}" if status else type(error).__name__
        hint = " (esse acervo recusou o pedido do nosso servidor; tente outra fonte)" if status in (401, 403, 429) else ""
        return 0, 0, f"a busca em {FONTES[source]} falhou: {reason}{hint}"
    db, made, skipped, failed = get_db(), 0, 0, 0
    for item in candidates:
        if made >= limit:
            break
        if db.execute("SELECT 1 FROM card_art WHERE source=? AND source_id=?", (item["source"], item["source_id"])).fetchone():
            skipped += 1
            continue
        try:
            data, width, height = prepare(download(item["image_url"]))
        except Exception:               # imagem que não abre, grande ou pequena demais: segue para a próxima
            skipped += 1
            continue
        with db:
            art_id = db.execute("""INSERT INTO card_art(source,source_id,title,author,date_text,license,license_url,page_url,
                                                         width,height,search,created) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
                                (item["source"], item["source_id"], item["title"], item["author"], item["date_text"],
                                 item["license"], item["license_url"], item["page_url"], width, height, term[:80],
                                 int(time.time()))).lastrowid
        if object_store.enabled() and not object_store.put(f"{art_id}.jpg", data):
            # Sem a cópia no R2 a arte sumiria no próximo deploy: desfaz, e a mesma busca tenta de novo depois.
            with db:
                db.execute("DELETE FROM card_art WHERE id=?", (art_id,))
            failed += 1
            continue
        tmp = _local(art_id).with_suffix(f".{threading.get_ident()}.part")
        tmp.write_bytes(data)
        tmp.replace(_local(art_id))
        made += 1
    if failed and not made:
        return 0, skipped, "não consegui guardar as artes no armazenamento (R2); tente de novo daqui a pouco"
    return made, skipped + failed, None


# ───────────────────────── Aprovadas ─────────────────────────

def approved(refresh=False):
    """Artes aprovadas, da mais antiga para a mais nova (cache de 60 s por processo)."""
    if refresh or _approved["rows"] is None or time.time() - _approved["at"] > 60:
        try:
            rows = [dict(r) for r in get_db().execute("SELECT * FROM card_art WHERE status='aprovada' ORDER BY id")]
        except Exception:                 # sem banco (fora de uma requisição): nenhuma arte
            return []
        _approved.update(at=time.time(), rows=rows)
    return _approved["rows"]


def approved_by_id(art_id):
    return next((row for row in approved() if row["id"] == int(art_id)), None)


def rotation(verse_id, n=None):
    """Artes aprovadas na ordem do versículo: cada versículo começa por uma arte diferente (o rodízio)."""
    rows = approved()
    if not rows:
        return []
    start = int(hashlib.sha256(f"arte|{int(verse_id)}".encode()).hexdigest()[:8], 16) % len(rows)
    ordered = rows[start:] + rows[:start]
    return ordered[:n] if n else ordered


def credit(row):
    """Crédito em uma linha: título, autor e data, fonte e licença."""
    who = ", ".join(part for part in (row["author"], row["date_text"]) if part)
    return " · ".join(part for part in (row["title"] or "Sem título", who, FONTES[row["source"]].split(" (")[0], row["license"]) if part)


# ───────────────────────── Painel ─────────────────────────

@bp.get("/ademir/cartoes/fundos")
@admin_required
def admin_art():
    status = request.args.get("estado") if request.args.get("estado") in ESTADOS else "pendente"
    db = get_db()
    counts = {row["status"]: row["n"] for row in db.execute("SELECT status, count(*) n FROM card_art GROUP BY status")}
    pages = max(1, -(-counts.get(status, 0) // POR_PAGINA))
    try:
        page = min(max(1, int(request.args.get("pagina") or 1)), pages)
    except ValueError:
        page = 1
    rows = [dict(r) for r in db.execute("SELECT * FROM card_art WHERE status=? ORDER BY id DESC LIMIT ? OFFSET ?",
                                        (status, POR_PAGINA, (page - 1) * POR_PAGINA))]
    for row in rows:
        row["credito"] = credit(row)
    return render_template("admin_card_art.html", rows=rows, status=status, counts=counts, page=page, pages=pages,
                           fontes={key: FONTES[key] for key in ATIVAS},
                           pixabay=bool(pixabay_key()), r2=object_store.enabled(), por_busca=POR_BUSCA)


@bp.post("/ademir/cartoes/fundos/buscar")
@admin_required
def admin_art_search():
    source = request.form.get("fonte")
    term = _clean(request.form.get("termo"), 80)
    if source not in ATIVAS or not term:
        flash("Escolha a fonte e escreva o que procurar.")
        return redirect(url_for("cartao.admin_art"))
    if source == "pixabay" and not pixabay_key():
        flash("O Pixabay precisa da chave PIXABAY_API_KEY na Render (conta grátis em pixabay.com).")
        return redirect(url_for("cartao.admin_art"))
    made, skipped, error = import_candidates(source, term)
    if error:
        flash(f"Não consegui buscar: {error}.")
    else:
        flash(f"{made} arte(s) nova(s) para você ver" + (f"; {skipped} pulada(s) (repetida ou fora do tamanho)." if skipped else "."))
    return redirect(url_for("cartao.admin_art"))


@bp.post("/ademir/cartoes/fundos/<int:art_id>/<any(aprovar, recusar, voltar):action>")
@admin_required
def admin_art_decide(art_id, action):
    status = {"aprovar": "aprovada", "recusar": "recusada", "voltar": "pendente"}[action]
    db = get_db()
    with db:
        found = db.execute("UPDATE card_art SET status=?, decided=? WHERE id=?", (status, int(time.time()), art_id)).rowcount
    if not found:
        abort(404)
    approved(refresh=True)
    back = request.form.get("estado") if request.form.get("estado") in ESTADOS else "pendente"
    page = request.form.get("pagina") if (request.form.get("pagina") or "").isdigit() else None
    return redirect(url_for("cartao.admin_art", estado=back, pagina=page) + f"#arte-{art_id}")


@bp.get("/ademir/cartoes/fundos/<int:art_id>.jpg")
@admin_required
def admin_art_image(art_id):
    data = image_bytes(art_id)
    if not data:
        abort(404)
    return Response(_mini(art_id, data), mimetype="image/jpeg", headers={"Cache-Control": "private, max-age=3600"})


@bp.get("/cartao/arte/<int:art_id>.jpg")
def art_thumb(art_id):
    """Miniatura pública de uma arte aprovada (a amostra no gerador)."""
    if approved_by_id(art_id) is None:
        abort(404)
    data = image_bytes(art_id)
    if not data:
        abort(404)
    return Response(_mini(art_id, data, 240), mimetype="image/jpeg", headers={"Cache-Control": "public, max-age=86400"})


def _mini(art_id, data, width=480):
    """Miniatura da arte, desenhada uma vez e guardada no disco ao lado da arte."""
    import render_gate
    path = _local(art_id).with_name(f"{int(art_id)}-mini{int(width)}.jpg")
    try:
        return path.read_bytes()
    except OSError:
        pass
    from PIL import Image
    with render_gate.heavy():
        image = Image.open(BytesIO(data))
        image.draft("RGB", (width, width * 2))
        image.thumbnail((width, width * 2))
        out = BytesIO()
        image.convert("RGB").save(out, "JPEG", quality=80)
    tmp = path.with_suffix(f".{threading.get_ident()}.part")     # nunca deixa um arquivo pela metade à vista
    tmp.write_bytes(out.getvalue())
    tmp.replace(path)
    return out.getvalue()


@bp.get("/cartoes/creditos")
def art_credits():
    """Ficha pública de cada arte aprovada: título, autor, fonte, licença e a página de origem."""
    rows = [dict(row, credito=credit(row)) for row in approved()]
    return render_template("cartoes_creditos.html", rows=rows, fontes=FONTES)
