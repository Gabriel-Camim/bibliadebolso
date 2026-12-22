"""Cartão de versículo em imagem (1080×1350, o formato de retrato do Instagram e do WhatsApp).

O servidor desenha o cartão com Pillow: texto do versículo (quebrado em linhas, com a letra diminuindo quando o
trecho é longo), a referência e "bibliadebolso.com" no rodapé, sobre um dos fundos de ESTILOS. Cada cartão é
desenhado uma vez e fica no disco (APP_DATA_DIR/cartoes), com nome feito de versículo + estilo + VERSAO.
Mudou o desenho? Suba VERSAO: os endereços mudam (?v=) e os arquivos antigos deixam de ser usados.

Fontes: as mesmas do site (static/fonts, woff2). O FreeType do Pillow lê woff2 quando foi compilado com brotli
(é o caso das rodas oficiais do PyPI). Se não ler, cai para uma TTF do sistema (DejaVu, Liberation) e, por fim,
para a fonte embutida do Pillow, para o cartão nunca deixar de sair.

Rotas: /cartao/<id>.png (a imagem), /cartao/<id> (a página que "gera" o cartão na frente da pessoa) e
/cartao/evento (o que a pessoa fez na página: trocou o fundo, baixou, compartilhou; vira o funil do /ademir/metricas).
A rotina diária (shop.scheduled_tasks) chama prerender_daily() para o cartão do versículo do dia já estar pronto.
"""
import hashlib
import os
import random
import threading
from functools import lru_cache
from io import BytesIO
from pathlib import Path

from flask import Blueprint, Response, abort, current_app, g, render_template, request, url_for

import corpus
import verse_quality

ROOT = Path(__file__).resolve().parent
FONTS = ROOT / "static" / "fonts"
bp = Blueprint("cartao", __name__)

VERSAO = "1"
WIDTH, HEIGHT = 1080, 1350
SITE = "bibliadebolso.com"
MAX_FILES = 6000          # cartões guardados no disco; acima disso os mais antigos saem (refazer custa só CPU)

# Cores tiradas das variáveis de static/site.css (dia, sépia e noite) e do verde do cabeçalho.
# top/bottom: degradê vertical; glow: brilho suave no alto; ink: texto; accent: referência, aspas e moldura.
ESTILOS = {
    "pergaminho": {"nome": "Pergaminho", "top": (251, 247, 236), "bottom": (238, 230, 208), "glow": (255, 252, 242),
                   "ink": (31, 42, 34), "muted": (93, 100, 85), "accent": (168, 116, 42)},
    "sepia": {"nome": "Sépia", "top": (240, 228, 200), "bottom": (224, 208, 169), "glow": (248, 238, 214),
              "ink": (51, 38, 26), "muted": (102, 86, 63), "accent": (143, 93, 26)},
    "floresta": {"nome": "Floresta", "top": (43, 74, 60), "bottom": (22, 44, 35), "glow": (62, 98, 78),
                 "ink": (251, 243, 220), "muted": (227, 215, 180), "accent": (217, 180, 106)},
    "noite": {"nome": "Noite", "top": (21, 31, 26), "bottom": (9, 14, 12), "glow": (30, 50, 40),
              "ink": (236, 228, 207), "muted": (164, 169, 148), "accent": (220, 184, 111), "estrelas": True},
}
PADRAO = "pergaminho"

SERIF = (FONTS / "Baskervville.woff2", "/usr/share/fonts/truetype/dejavu/DejaVuSerif.ttf",
         "/usr/share/fonts/truetype/liberation/LiberationSerif-Regular.ttf")
SANS = (FONTS / "DM-Sans.woff2", "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf")

_lock = threading.Lock()


def style_or_default(value):
    value = (value or "").strip().lower()
    return value if value in ESTILOS else PADRAO


# ───────────────────────── Fontes ─────────────────────────

@lru_cache(maxsize=64)
def _font(family, size, weight=400):
    """Primeira fonte da lista que o Pillow consegue abrir, já no peso pedido (fontes variáveis)."""
    from PIL import ImageFont
    for path in (SERIF if family == "serif" else SANS):
        try:
            font = ImageFont.truetype(str(path), size)
        except OSError:
            continue
        try:
            axes = font.get_variation_axes()
            values = []
            for axis in axes:
                name = axis.get("name", b"")
                name = name.decode() if isinstance(name, bytes) else str(name)
                if name.lower().startswith("weight"):
                    values.append(max(axis["minimum"], min(axis["maximum"], weight)))
                elif name.lower().startswith("optical"):
                    values.append(max(axis["minimum"], min(axis["maximum"], size * 0.75)))
                else:
                    values.append(axis["default"])
            font.set_variation_by_axes(values)
        except (OSError, AttributeError, KeyError, TypeError):
            pass                                   # fonte sem eixos (TTF comum): fica como está
        return font
    return ImageFont.load_default(size)


def font_in_use():
    """Nome da fonte do texto, para o diagnóstico e os testes."""
    font = _font("serif", 40)
    try:
        return " ".join(font.getname())
    except AttributeError:
        return "padrão do Pillow"


# ───────────────────────── Texto ─────────────────────────

def _wrap(text, font, width):
    lines, line = [], ""
    for word in text.split():
        trial = f"{line} {word}".strip()
        if not line or font.getlength(trial) <= width:
            line = trial
        else:
            lines.append(line)
            line = word
    if line:
        lines.append(line)
    return lines


def _balance(text, font, width, lines):
    """Mesmo número de linhas, na menor largura possível: evita uma palavra sozinha na última linha."""
    if len(lines) < 2:
        return lines
    low, high, best = int(width * .55), width, lines
    while high - low > 8:
        middle = (low + high) // 2
        trial = _wrap(text, font, middle)
        if len(trial) <= len(lines) and all(font.getlength(line) <= middle for line in trial):
            best, high = trial, middle
        else:
            low = middle
    return best


def _fit(text, width, height, sizes=(86, 80, 74, 68, 60, 56, 52, 48, 45, 42, 39, 36, 34)):
    """Maior letra em que o texto cabe na caixa. Se nem a menor couber, corta no fim com reticências."""
    for size in sizes:
        font = _font("serif", size)
        lines = _wrap(text, font, width)
        step = round(size * 1.34)
        if len(lines) * step <= height and all(font.getlength(line) <= width for line in lines):
            return font, _balance(text, font, width, lines), step
    size = sizes[-1]
    font, step = _font("serif", size), round(size * 1.34)
    lines = _wrap(text, font, width)[:max(1, height // step)]
    last = lines[-1].rstrip(" ,;:.")
    while last and font.getlength(last + "…") > width:
        last = last.rsplit(" ", 1)[0] if " " in last else last[:-1]
    lines[-1] = last + "…"
    return font, lines, step


# ───────────────────────── Desenho ─────────────────────────

def _background(style, seed):
    from PIL import Image, ImageDraw, ImageFilter
    top = Image.new("RGB", (WIDTH, HEIGHT), style["top"])
    bottom = Image.new("RGB", (WIDTH, HEIGHT), style["bottom"])
    mask = Image.linear_gradient("L").resize((WIDTH, HEIGHT))
    image = Image.composite(bottom, top, mask)
    # Brilho suave no alto, como a luz do cabeçalho do site.
    glow = Image.radial_gradient("L").resize((WIDTH * 2, HEIGHT * 2))
    glow = glow.crop((WIDTH // 2 - 260, HEIGHT // 2 + 120, WIDTH // 2 - 260 + WIDTH, HEIGHT // 2 + 120 + HEIGHT))
    glow = glow.point(lambda v: int(max(0, 255 - v * 2) * 0.55))
    image = Image.composite(Image.new("RGB", (WIDTH, HEIGHT), style["glow"]), image, glow)
    if style.get("estrelas"):
        rng = random.Random(f"estrelas-{seed}")
        layer = Image.new("L", (WIDTH, HEIGHT), 0)
        draw = ImageDraw.Draw(layer)
        for _ in range(80):
            x, y, r = rng.randrange(WIDTH), rng.randrange(int(HEIGHT * .62)), rng.choice((1, 1, 1, 2, 2, 3))
            bright = rng.randrange(60, 190)
            if 110 < x < WIDTH - 110 and 230 < y < HEIGHT - 330:
                bright //= 3                        # atrás do texto as estrelas quase somem, para não disputar a leitura
            draw.ellipse((x - r, y - r, x + r, y + r), fill=bright)
        layer = layer.filter(ImageFilter.GaussianBlur(.6))
        image = Image.composite(Image.new("RGB", (WIDTH, HEIGHT), (236, 228, 207)), image, layer)
    return image


def render(verse, estilo=PADRAO):
    """PNG (bytes) do cartão de um versículo já limpo (verse_quality.present)."""
    from PIL import ImageDraw
    style = ESTILOS[style_or_default(estilo)]
    image = _background(style, verse["id"])
    draw = ImageDraw.Draw(image)
    accent, ink, muted = style["accent"], style["ink"], style["muted"]

    # Moldura fina, a 44 px da borda.
    draw.rounded_rectangle((44, 44, WIDTH - 45, HEIGHT - 45), radius=28, outline=_mix(accent, style["bottom"], .45), width=2)

    # Topo: ramo pequeno (linha, losango, linha) com o nome do site discreto.
    cx, top_y = WIDTH // 2, 150
    draw.line((cx - 120, top_y, cx - 18, top_y), fill=accent, width=2)
    draw.line((cx + 18, top_y, cx + 120, top_y), fill=accent, width=2)
    draw.polygon(((cx, top_y - 9), (cx + 9, top_y), (cx, top_y + 9), (cx - 9, top_y)), fill=accent)

    # Caixa do texto: entre o ornamento e a referência.
    margin = 128
    box_top, box_bottom = 240, HEIGHT - 340
    font, lines, step = _fit(verse["text"], WIDTH - 2 * margin, box_bottom - box_top)
    block = len(lines) * step
    y = box_top + (box_bottom - box_top - block) // 2

    # Aspas grandes e claras atrás do começo do texto.
    quote = _font("serif", 260)
    draw.text((margin - 40, max(70, y - 150)), "“", font=quote, fill=_mix(accent, style["top"], .55))

    for line in lines:
        draw.text((cx, y + step // 2), line, font=font, fill=ink, anchor="mm")
        y += step

    # Referência e assinatura.
    ref_font = _font("sans", 40, 600)
    ref_y = HEIGHT - 262
    draw.line((cx - 40, ref_y - 52, cx + 40, ref_y - 52), fill=accent, width=2)
    draw.text((cx, ref_y), verse["reference"], font=ref_font, fill=accent, anchor="mm")
    site_font = _font("sans", 30, 500)
    draw.text((cx, HEIGHT - 118), SITE, font=site_font, fill=muted, anchor="mm")

    out = BytesIO()
    image.save(out, "PNG", optimize=False, compress_level=7)
    return out.getvalue()


def _mix(a, b, amount):
    return tuple(round(x * (1 - amount) + y * amount) for x, y in zip(a, b))


# ───────────────────────── Disco ─────────────────────────

def _dir():
    base = Path(current_app.config.get("APP_DATA_DIR") or os.getenv("APP_DATA_DIR") or ROOT / "instance")
    path = base / "cartoes"
    path.mkdir(parents=True, exist_ok=True)
    return path


def cache_path(verse_id, estilo):
    return _dir() / f"{int(verse_id)}-{style_or_default(estilo)}-v{VERSAO}.png"


def card_verse(verse_id):
    """Versículo pronto para o cartão (título de salmo removido), ou None."""
    verse = corpus.verse_by_id(verse_id)
    if verse is None or not (verse.get("text") or "").strip():
        return None
    return verse_quality.present(verse)


def png_for(verse, estilo):
    """Bytes do cartão: do disco, se já foi desenhado; senão desenha e guarda."""
    path = cache_path(verse["id"], estilo)
    try:
        return path.read_bytes()
    except OSError:
        pass
    data = render(verse, estilo)
    try:
        tmp = path.with_suffix(f".{threading.get_ident()}.part")
        tmp.write_bytes(data)
        tmp.replace(path)
        _prune(path.parent)
    except OSError:
        current_app.logger.warning("Não consegui guardar o cartão %s no disco.", path.name)
    return data


def _prune(folder):
    """Mantém no máximo MAX_FILES cartões. Checa de vez em quando, para não listar a pasta a cada cartão."""
    if random.random() > .05:
        return
    with _lock:
        files = sorted(folder.glob("*.png"), key=lambda p: p.stat().st_mtime)
        for old in files[:max(0, len(files) - MAX_FILES)]:
            try:
                old.unlink()
            except OSError:
                pass


def prerender_daily(day=None):
    """Rotina diária: deixa prontos os cartões do versículo do dia em todos os estilos. Não envia nada a ninguém."""
    import journey
    verse = journey.daily_verse(day)
    if verse is None:
        return {"ok": False}
    made = 0
    for estilo in ESTILOS:
        if not cache_path(verse["id"], estilo).exists():
            png_for(verse, estilo)
            made += 1
    return {"ok": True, "versiculo": verse["reference"], "id": verse["id"], "novos": made}


# ───────────────────────── Rotas ─────────────────────────

def image_url(verse_id, estilo=PADRAO, external=False):
    path = url_for("cartao.image", verse_id=verse_id, estilo=style_or_default(estilo), v=VERSAO)
    if external:
        return (current_app.config.get("PUBLIC_BASE_URL") or "").rstrip("/") + path
    return path


@bp.get("/cartao/<int:verse_id>.png")
def image(verse_id):
    verse = card_verse(verse_id)
    if verse is None:
        abort(404)
    estilo = style_or_default(request.args.get("estilo"))
    try:
        data = png_for(verse, estilo)
    except ImportError:                          # sem Pillow no servidor
        abort(503)
    response = Response(data, mimetype="image/png")
    # O endereço com ?v= da versão atual nunca muda de conteúdo; sem ele, um dia de cache basta.
    if request.args.get("v") == VERSAO:
        response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
    else:
        response.headers["Cache-Control"] = "public, max-age=86400"
    response.set_etag(hashlib.sha256(f"{verse_id}|{estilo}|{VERSAO}".encode()).hexdigest()[:16])
    return response.make_conditional(request)


@bp.get("/cartao/<int:verse_id>")
def page(verse_id):
    verse = card_verse(verse_id)
    if verse is None:
        abort(404)
    estilo = style_or_default(request.args.get("estilo"))
    styles = [{"slug": slug, "nome": s["nome"], "url": image_url(verse_id, slug),
               "swatch": "#%02x%02x%02x" % s["top"], "swatch2": "#%02x%02x%02x" % s["accent"]}
              for slug, s in ESTILOS.items()]
    filename = f"cartao-{verse['book_code'].lower()}-{verse['chapter']}-{verse['verse']}.png".replace(" ", "")
    return render_template("cartao.html", verse=verse, estilo=estilo, styles=styles, filename=filename,
                           image=image_url(verse_id, estilo), og_image=image_url(verse_id, estilo, external=True),
                           canonical_path=url_for("cartao.page", verse_id=verse_id))


# ───────────────────────── Funil ─────────────────────────
# O que a pessoa faz na página do cartão vira um evento em site_events (sem texto pessoal, sem IP), com as mesmas
# regras das visitas: não conta robô nem quem pede "Não rastrear". Abrir a página já é contado como visita (kind=view).
EVENTOS = {"fundo": "card_edit", "baixar": "card_download", "compartilhar": "card_share"}
CANAIS = ("arquivo", "folha", "copiar")


@bp.post("/cartao/evento")
def event():
    import telemetry
    data = request.get_json(silent=True) or {}
    kind = EVENTOS.get(str(data.get("tipo") or ""))
    try:
        verse_id = int(data.get("verso"))
    except (TypeError, ValueError):
        verse_id = 0
    if kind is None or corpus.verse_by_id(verse_id) is None:
        abort(400)
    detail = str(data.get("detalhe") or "")
    if kind == "card_edit":
        detail = style_or_default(detail)
    elif kind == "card_share":
        detail = detail if detail in CANAIS else "folha"
    else:
        detail = ""
    user = getattr(g, "user", None)
    telemetry.record_event(kind, f"/cartao/{verse_id}", detail, user_id=user["id"] if user else None)
    return "", 204
