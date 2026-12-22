"""Cartão de versículo em imagem, em três formatos (FORMATOS): conversa (1080×1350, retrato), status (1080×1920,
o 9:16 do status do WhatsApp, com o texto longe das faixas que o aplicativo cobre) e quadrado (1080×1080).

O servidor desenha o cartão com Pillow: texto do versículo (quebrado em linhas, com a letra diminuindo quando o
trecho é longo), a referência e "bibliadebolso.com" no rodapé, sobre um dos fundos de ESTILOS. Versículo que não
cabe nem na menor letra vira 2 (ou mais) cartões, "1 de 2" e "2 de 2", em vez de ser cortado com reticências.
Cada cartão é desenhado uma vez e fica no disco (APP_DATA_DIR/cartoes), com nome feito de versículo + estilo +
formato + parte + VERSAO.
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

VERSAO = "2"              # 2: formatos, referência com contraste de leitura (4,5:1) e versículo longo em partes
WIDTH, HEIGHT = 1080, 1350          # formato padrão (conversa)
SITE = "bibliadebolso.com"
MAX_FILES = 6000          # cartões guardados no disco; acima disso os mais antigos saem (refazer custa só CPU)

# Cores tiradas das variáveis de static/site.css (dia, sépia e noite) e do verde do cabeçalho.
# top/bottom: degradê vertical; glow: brilho suave no alto; ink: texto; accent: aspas, ornamento e moldura;
# ref: referência (nos fundos claros é o --gold-ink do site, porque o dourado claro ficava abaixo de 4,5:1).
ESTILOS = {
    "pergaminho": {"nome": "Pergaminho", "top": (251, 247, 236), "bottom": (238, 230, 208), "glow": (255, 252, 242),
                   "ink": (31, 42, 34), "muted": (93, 100, 85), "accent": (168, 116, 42), "ref": (123, 84, 25)},
    "sepia": {"nome": "Sépia", "top": (240, 228, 200), "bottom": (224, 208, 169), "glow": (248, 238, 214),
              "ink": (51, 38, 26), "muted": (90, 74, 52), "accent": (143, 93, 26), "ref": (107, 67, 16)},
    "floresta": {"nome": "Floresta", "top": (43, 74, 60), "bottom": (22, 44, 35), "glow": (62, 98, 78),
                 "ink": (251, 243, 220), "muted": (227, 215, 180), "accent": (217, 180, 106), "ref": (217, 180, 106)},
    "noite": {"nome": "Noite", "top": (21, 31, 26), "bottom": (9, 14, 12), "glow": (30, 50, 40),
              "ink": (236, 228, 207), "muted": (164, 169, 148), "accent": (220, 184, 111), "ref": (220, 184, 111),
              "estrelas": True},
}
PADRAO = "pergaminho"

# Medidas de cada formato, em pixels. ornament: linha do enfeite do topo; box: onde o versículo pode ir;
# ref: centro da referência; site: centro do "bibliadebolso.com"; sizes: letras tentadas, da maior para a menor.
# Status: o WhatsApp cobre uns 250 px no alto (barra e nome) e uns 280 px embaixo (responder); nada importante ali.
FORMATOS = {
    "retrato": {"nome": "Conversa", "dica": "4:5, para conversas e o feed", "size": (1080, 1350),
                "ornament": 150, "box": (240, 1010), "ref": 1088, "site": 1232, "quote": 260},
    "status": {"nome": "Status", "dica": "9:16, tela cheia do status", "size": (1080, 1920),
               "ornament": 330, "box": (420, 1300), "ref": 1400, "site": 1530, "quote": 280, "bigger": (100, 92)},
    "quadrado": {"nome": "Quadrado", "dica": "1:1, para grupos e o feed", "size": (1080, 1080),
                 "ornament": 118, "box": (190, 790), "ref": 862, "site": 985, "quote": 220},
}
FORMATO_PADRAO = "retrato"
SIZES = (86, 80, 74, 68, 60, 56, 52, 48, 45, 42, 39, 36, 34)
MARGIN = 128
MAX_PARTES = 8
PART_MIN = 42             # ao dividir, cada parte precisa caber em letra de leitura confortável (não na menor)

SERIF = (FONTS / "Baskervville.woff2", "/usr/share/fonts/truetype/dejavu/DejaVuSerif.ttf",
         "/usr/share/fonts/truetype/liberation/LiberationSerif-Regular.ttf")
SANS = (FONTS / "DM-Sans.woff2", "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf")

_lock = threading.Lock()


def style_or_default(value):
    value = (value or "").strip().lower()
    return value if value in ESTILOS else PADRAO


def format_or_default(value):
    value = (value or "").strip().lower()
    return value if value in FORMATOS else FORMATO_PADRAO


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


def _try(text, size, width, height):
    """Linhas do texto na letra pedida, ou None se não couber na caixa."""
    font = _font("serif", size)
    lines = _wrap(text, font, width)
    step = round(size * 1.34)
    if len(lines) * step <= height and all(font.getlength(line) <= width for line in lines):
        return font, _balance(text, font, width, lines), step
    return None


def _fit(text, width, height, sizes=SIZES):
    """Maior letra em que o texto cabe na caixa. Se nem a menor couber, corta no fim com reticências
    (só acontece com um trecho já dividido em MAX_PARTES que ainda assim não cabe)."""
    for size in sizes:
        found = _try(text, size, width, height)
        if found:
            return found
    size = sizes[-1]
    font, step = _font("serif", size), round(size * 1.34)
    lines = _wrap(text, font, width)[:max(1, height // step)]
    last = lines[-1].rstrip(" ,;:.")
    while last and font.getlength(last + "…") > width:
        last = last.rsplit(" ", 1)[0] if " " in last else last[:-1]
    lines[-1] = last + "…"
    return font, lines, step


def _sizes(spec):
    """Letras tentadas no formato: o status, mais alto, começa com letras maiores para não parecer vazio."""
    return tuple(spec.get("bigger", ())) + SIZES


def _fits(text, width, height, smallest=SIZES[-1]):
    return _try(text, smallest, width, height) is not None


# Pausas boas para dividir um versículo, da melhor para a pior: fim de frase, ponto e vírgula, dois-pontos, vírgula.
_PAUSES = ((".", "!", "?"), (";",), (":",), (","))


def _split(words, n):
    """Divide a lista de palavras em n pedaços de tamanho parecido, cortando de preferência depois de uma pausa."""
    parts, start = [], 0
    for k in range(1, n):
        ideal = round(len(words) * k / n)
        window = max(2, len(words) // (n * 4))
        low, high = max(start + 1, ideal - window), min(len(words) - (n - k), ideal + window)
        cut = None
        for marks in _PAUSES:
            candidates = [i for i in range(low, high + 1) if words[i - 1].rstrip("”’\"')»").endswith(marks)]
            if candidates:
                cut = min(candidates, key=lambda i: abs(i - ideal))
                break
        cut = cut or max(start + 1, min(ideal, len(words) - (n - k)))
        parts.append(" ".join(words[start:cut]))
        start = cut
    parts.append(" ".join(words[start:]))
    return parts


def split_text(text, formato=FORMATO_PADRAO):
    """O versículo em pedaços que cabem inteiros no formato: [texto] quando cabe num cartão só."""
    spec = FORMATOS[format_or_default(formato)]
    width, height = spec["size"][0] - 2 * MARGIN, spec["box"][1] - spec["box"][0]
    if _fits(text, width, height):
        return [text]
    words = text.split()
    parts = [text]
    for n in range(2, MAX_PARTES + 1):
        parts = _split(words, n)
        if all(_fits(part, width, height, PART_MIN) for part in parts):
            return parts
    return parts


def _shared_size(parts, width, height, sizes=SIZES):
    """Mesma letra em todas as partes: a maior em que todas cabem."""
    for size in sizes:
        if all(_try(part, size, width, height) for part in parts):
            return (size,)
    return sizes


# ───────────────────────── Desenho ─────────────────────────

def _background(style, seed, spec=None):
    from PIL import Image, ImageDraw, ImageFilter
    spec = spec or FORMATOS[FORMATO_PADRAO]
    w, h = spec["size"]
    top = Image.new("RGB", (w, h), style["top"])
    bottom = Image.new("RGB", (w, h), style["bottom"])
    mask = Image.linear_gradient("L").resize((w, h))
    image = Image.composite(bottom, top, mask)
    # Brilho suave no alto, como a luz do cabeçalho do site.
    glow = Image.radial_gradient("L").resize((w * 2, h * 2))
    glow = glow.crop((w // 2 - 260, h // 2 + 120, w // 2 - 260 + w, h // 2 + 120 + h))
    glow = glow.point(lambda v: int(max(0, 255 - v * 2) * 0.55))
    image = Image.composite(Image.new("RGB", (w, h), style["glow"]), image, glow)
    if style.get("estrelas"):
        rng = random.Random(f"estrelas-{seed}")
        layer = Image.new("L", (w, h), 0)
        draw = ImageDraw.Draw(layer)
        box_top, box_bottom = spec["box"]
        for _ in range(round(80 * h / HEIGHT)):
            x, y, r = rng.randrange(w), rng.randrange(int(h * .62)), rng.choice((1, 1, 1, 2, 2, 3))
            bright = rng.randrange(60, 190)
            if 110 < x < w - 110 and box_top - 10 < y < box_bottom + 10:
                bright //= 3                        # atrás do texto as estrelas quase somem, para não disputar a leitura
            draw.ellipse((x - r, y - r, x + r, y + r), fill=bright)
        layer = layer.filter(ImageFilter.GaussianBlur(.6))
        image = Image.composite(Image.new("RGB", (w, h), (236, 228, 207)), image, layer)
    return image


def render(verse, estilo=PADRAO, formato=FORMATO_PADRAO, parte=1):
    """PNG (bytes) do cartão de um versículo já limpo (verse_quality.present). parte conta de 1."""
    from PIL import ImageDraw
    style = ESTILOS[style_or_default(estilo)]
    spec = FORMATOS[format_or_default(formato)]
    w, h = spec["size"]
    parts = split_text(verse["text"], formato)
    parte = min(max(1, int(parte)), len(parts))
    image = _background(style, verse["id"], spec)
    draw = ImageDraw.Draw(image)
    accent, ink, muted = style["accent"], style["ink"], style["muted"]

    # Moldura fina, a 44 px da borda.
    draw.rounded_rectangle((44, 44, w - 45, h - 45), radius=28, outline=_mix(accent, style["bottom"], .45), width=2)

    # Topo: ramo pequeno (linha, losango, linha).
    cx, top_y = w // 2, spec["ornament"]
    draw.line((cx - 120, top_y, cx - 18, top_y), fill=accent, width=2)
    draw.line((cx + 18, top_y, cx + 120, top_y), fill=accent, width=2)
    draw.polygon(((cx, top_y - 9), (cx + 9, top_y), (cx, top_y + 9), (cx - 9, top_y)), fill=accent)

    # Caixa do texto: entre o ornamento e a referência. Partes do mesmo versículo usam a mesma letra.
    box_top, box_bottom = spec["box"]
    width, height = w - 2 * MARGIN, box_bottom - box_top
    sizes = _sizes(spec)
    sizes = _shared_size(parts, width, height, sizes) if len(parts) > 1 else sizes
    font, lines, step = _fit(parts[parte - 1], width, height, sizes)
    block = len(lines) * step
    y = box_top + (height - block) // 2

    # Aspas grandes e claras atrás do começo do texto: só na primeira parte e quando a letra é grande (com letra
    # miúda o texto ocupa a largura toda e as aspas encostariam na primeira linha).
    if parte == 1 and getattr(font, "size", 0) >= 56:
        quote = _font("serif", spec["quote"])
        draw.text((MARGIN - 40, max(70, y - 150)), "“", font=quote, fill=_mix(accent, style["top"], .55))

    for line in lines:
        draw.text((cx, y + step // 2), line, font=font, fill=ink, anchor="mm")
        y += step

    # Referência (com "1 de 2" quando o versículo foi dividido) e assinatura.
    reference = verse["reference"] + (f" · {parte} de {len(parts)}" if len(parts) > 1 else "")
    ref_font = _font("sans", 40, 600)
    ref_y = spec["ref"]
    draw.line((cx - 40, ref_y - 52, cx + 40, ref_y - 52), fill=accent, width=2)
    draw.text((cx, ref_y), reference, font=ref_font, fill=style.get("ref", accent), anchor="mm")
    site_font = _font("sans", 30, 500)
    draw.text((cx, spec["site"]), SITE, font=site_font, fill=muted, anchor="mm")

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


def cache_path(verse_id, estilo, formato=FORMATO_PADRAO, parte=1):
    return _dir() / f"{int(verse_id)}-{style_or_default(estilo)}-{format_or_default(formato)}-{int(parte)}-v{VERSAO}.png"


def card_verse(verse_id):
    """Versículo pronto para o cartão (título de salmo removido), ou None."""
    verse = corpus.verse_by_id(verse_id)
    if verse is None or not (verse.get("text") or "").strip():
        return None
    return verse_quality.present(verse)


def png_for(verse, estilo, formato=FORMATO_PADRAO, parte=1):
    """Bytes do cartão: do disco, se já foi desenhado; senão desenha e guarda."""
    path = cache_path(verse["id"], estilo, formato, parte)
    try:
        return path.read_bytes()
    except OSError:
        pass
    data = render(verse, estilo, formato, parte)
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
    """Rotina diária: deixa prontos os cartões do versículo do dia em todos os estilos, no formato de conversa e no de
    status (os mais usados). Não envia nada a ninguém."""
    import journey
    verse = journey.daily_verse(day)
    if verse is None:
        return {"ok": False}
    made = 0
    for formato in ("retrato", "status"):
        for parte in range(1, len(split_text(verse["text"], formato)) + 1):
            for estilo in ESTILOS:
                if not cache_path(verse["id"], estilo, formato, parte).exists():
                    png_for(verse, estilo, formato, parte)
                    made += 1
    return {"ok": True, "versiculo": verse["reference"], "id": verse["id"], "novos": made}


# ───────────────────────── Rotas ─────────────────────────

def image_url(verse_id, estilo=PADRAO, external=False, formato=FORMATO_PADRAO, parte=1):
    # Sempre na mesma ordem (estilo, formato, parte, v): o cartao.js monta o mesmo endereço e a Cloudflare guarda um só.
    path = url_for("cartao.image", verse_id=verse_id) + (
        f"?estilo={style_or_default(estilo)}&formato={format_or_default(formato)}&parte={int(parte)}&v={VERSAO}")
    if external:
        return (current_app.config.get("PUBLIC_BASE_URL") or "").rstrip("/") + path
    return path


@bp.get("/cartao/<int:verse_id>.png")
def image(verse_id):
    verse = card_verse(verse_id)
    if verse is None:
        abort(404)
    estilo = style_or_default(request.args.get("estilo"))
    formato = format_or_default(request.args.get("formato"))
    try:
        parte = int(request.args.get("parte") or 1)
        if not 1 <= parte <= MAX_PARTES:
            abort(404)
        if parte > len(split_text(verse["text"], formato)):
            abort(404)
        data = png_for(verse, estilo, formato, parte)
    except ValueError:
        abort(404)
    except ImportError:                          # sem Pillow no servidor
        abort(503)
    response = Response(data, mimetype="image/png")
    # O endereço com ?v= da versão atual nunca muda de conteúdo; sem ele, um dia de cache basta.
    if request.args.get("v") == VERSAO:
        response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
    else:
        response.headers["Cache-Control"] = "public, max-age=86400"
    response.set_etag(hashlib.sha256(f"{verse_id}|{estilo}|{formato}|{parte}|{VERSAO}".encode()).hexdigest()[:16])
    return response.make_conditional(request)


@bp.get("/cartao/<int:verse_id>")
def page(verse_id):
    verse = card_verse(verse_id)
    if verse is None:
        abort(404)
    estilo = style_or_default(request.args.get("estilo"))
    formato = format_or_default(request.args.get("formato"))
    styles = [{"slug": slug, "nome": s["nome"],
               "swatch": "#%02x%02x%02x" % s["top"], "swatch2": "#%02x%02x%02x" % s["accent"]}
              for slug, s in ESTILOS.items()]
    parts = {slug: len(split_text(verse["text"], slug)) for slug in FORMATOS}
    formats = [{"slug": slug, "nome": f["nome"], "dica": f["dica"], "w": f["size"][0], "h": f["size"][1], "partes": parts[slug]}
               for slug, f in FORMATOS.items()]
    base = f"cartao-{verse['book_code'].lower()}-{verse['chapter']}-{verse['verse']}".replace(" ", "")
    size = FORMATOS[formato]["size"]
    return render_template("cartao.html", verse=verse, estilo=estilo, formato=formato, styles=styles, formats=formats,
                           partes=parts[formato], size=size, base_name=base, versao=VERSAO,
                           image_base=url_for("cartao.image", verse_id=verse_id),
                           filename=f"{base}{'' if formato == FORMATO_PADRAO else '-' + formato}.png",
                           images=[image_url(verse_id, estilo, formato=formato, parte=i) for i in range(1, parts[formato] + 1)],
                           og_image=image_url(verse_id, estilo, external=True),
                           canonical_path=url_for("cartao.page", verse_id=verse_id))


# ───────────────────────── Funil ─────────────────────────
# O que a pessoa faz na página do cartão vira um evento em site_events (sem texto pessoal, sem IP), com as mesmas
# regras das visitas: não conta robô nem quem pede "Não rastrear". Abrir a página já é contado como visita (kind=view).
EVENTOS = {"fundo": "card_edit", "formato": "card_format", "baixar": "card_download", "compartilhar": "card_share"}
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
    elif kind == "card_format":
        detail = format_or_default(detail)
    elif kind == "card_share":
        detail = detail if detail in CANAIS else "folha"
    else:
        detail = ""
    user = getattr(g, "user", None)
    telemetry.record_event(kind, f"/cartao/{verse_id}", detail, user_id=user["id"] if user else None)
    return "", 204
