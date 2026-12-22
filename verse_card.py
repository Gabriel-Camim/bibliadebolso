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

Endereço curto: cada combinação de versículo, fundo e formato vira uma receita (card_recipes) com um código de 5
letras. O cartão que a pessoa baixa ou compartilha leva "bibliadebolso.com/c/K7Q2M" no rodapé: quem vê no status do
WhatsApp (onde não há link clicável) consegue digitar. /c/<código> é a página de quem recebe, com "Fazer o meu", e
marca a visita como vinda de um cartão (telemetria e atribuição da conta). A receita guarda só escolhas de listas
fixas, nunca texto: o versículo vem sempre da Bíblia do site, e o total possível de receitas é limitado.
A rotina diária (shop.scheduled_tasks) chama prerender_daily() para o cartão do versículo do dia já estar pronto.
"""
import hashlib
import json
import os
import random
import re
import secrets
import threading
import time
from functools import lru_cache

import render_gate
from io import BytesIO
from pathlib import Path

from flask import Blueprint, Response, abort, current_app, g, jsonify, redirect, render_template, request, session, url_for

import card_backgrounds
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
    # Tela de bloqueio: o relógio ocupa o terço de cima; o versículo fica do meio para baixo.
    "tela": {"nome": "Tela do celular", "dica": "papel de parede, deixa o relógio livre", "size": (1080, 2340),
             "ornament": 860, "box": (940, 1820), "ref": 1910, "site": 2040, "quote": 280, "bigger": (104, 96)},
    # Telão da igreja (projetor 16:9): margens largas para não encostar na borda da tela.
    "telao": {"nome": "Telão", "dica": "16:9, para projetar na igreja", "size": (1920, 1080), "margin": 230,
              "ornament": 110, "box": (180, 800), "ref": 880, "site": 990, "quote": 240, "bigger": (110, 100)},
}
FORMATO_PADRAO = "retrato"
MAX_TRECHO = 4            # versículos seguidos num cartão (aba Trecho)
SIZES = (86, 80, 74, 68, 60, 56, 52, 48, 45, 42, 39, 36, 34)
MARGIN = 128
MAX_PARTES = 8
PART_MIN = 42             # ao dividir, cada parte precisa caber em letra de leitura confortável (não na menor)

# Letras do editor (aba Texto). family: lista de arquivos abaixo; scale: multiplica as letras tentadas (a Caveat e a
# Bebas são menores que a Baskervville no mesmo tamanho); step: entrelinha; upper: caixa alta; max: só para textos até
# esse número de letras (a Bebas, toda em maiúsculas e estreita, cansa em texto longo).
LETRAS = {
    "classica": {"nome": "Clássica", "dica": "Como a Bíblia impressa", "family": "serif", "weight": 400, "scale": 1.0, "step": 1.34},
    "moderna": {"nome": "Moderna", "dica": "Simples e limpa", "family": "sans", "weight": 400, "scale": .9, "step": 1.4},
    "manuscrita": {"nome": "Manuscrita", "dica": "Escrita à mão", "family": "hand", "weight": 500, "scale": 1.22, "step": 1.18},
    "forte": {"nome": "Forte", "dica": "Até 120 letras", "family": "display", "weight": 400, "scale": 1.18, "step": 1.08,
              "upper": True, "max": 120},
}
LETRA_PADRAO = "classica"
ALINHAMENTOS = {"esquerda": "Esquerda", "centro": "Centro", "direita": "Direita"}
ALINHAR_PADRAO = "centro"
TAMANHOS = (-2, -1, 0, 1, 2)       # passos na lista de letras a partir da escolhida pelo automático; 0 é o automático
BIG = (124, 112, 100, 92)          # letras maiores que o A+ pode usar quando o texto é curto
# Cores de letra que a pessoa pode escolher. Só aparecem as que passam de 4,5:1 no fundo escolhido (legible_colors).
CORES_LETRA = {
    "creme": ("Creme", (251, 243, 220)), "branco": ("Branco", (255, 255, 255)), "dourado-claro": ("Dourado claro", (232, 200, 130)),
    "areia": ("Areia", (236, 220, 190)), "floresta": ("Verde-floresta", (31, 60, 45)), "marrom": ("Marrom", (80, 52, 26)),
    "dourado-escuro": ("Dourado escuro", (123, 84, 25)), "tinta": ("Tinta", (31, 42, 34)),
}
COR_PADRAO = "auto"
MARCAS = {"dourado": "Dourado", "marca": "Marca-texto", "sublinhado": "Só sublinhado"}
MARCA_PADRAO = "dourado"
MAX_DESTAQUES = 3
ASSINATURA_MAX = 40
OPCOES_PADRAO = {"letra": LETRA_PADRAO, "tamanho": 0, "alinhar": ALINHAR_PADRAO, "cor": COR_PADRAO, "destaque": [],
                 "marca": MARCA_PADRAO, "assinatura": ""}
_SIGN_OK = re.compile(r"[^\w\s.,;:!?'’\-–()&]", re.UNICODE)

SERIF = (FONTS / "Baskervville.woff2", "/usr/share/fonts/truetype/dejavu/DejaVuSerif.ttf",
         "/usr/share/fonts/truetype/liberation/LiberationSerif-Regular.ttf")
SANS = (FONTS / "DM-Sans.woff2", "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf")

HAND = (FONTS / "Caveat.woff2",) + SERIF
DISPLAY = (FONTS / "Bebas-Neue.woff2",) + SANS
FAMILIES = {"serif": SERIF, "sans": SANS, "hand": HAND, "display": DISPLAY}

_lock = threading.Lock()

CODE_ALPHABET = "23456789ABCDEFGHJKMNPQRSTUVWXYZ"     # o mesmo da loja: sem 0/O, 1/I/L, fácil de digitar
CODE_LEN = 5
RECIPE_KEEP_DAYS = 400
MAX_MODELOS = 3           # modelos guardados por conta (o plano pago, mais adiante, pode liberar mais)
# O modelo guarda o jeito do cartão, não o versículo: fundo, formato, letra, tamanho, alinhamento, cor, assinatura.
CAMPOS_MODELO = ("estilo", "formato", "letra", "tamanho", "alinhar", "cor", "assinatura")    # receita que ninguém abre nem gera há mais de um ano sai na rotina diária


def init(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS card_recipes(
            code TEXT PRIMARY KEY,
            spec_hash TEXT NOT NULL UNIQUE,
            spec TEXT NOT NULL,
            verse_id INTEGER NOT NULL,
            fmt TEXT NOT NULL,
            created INTEGER NOT NULL,
            last_seen INTEGER NOT NULL,
            opens INTEGER NOT NULL DEFAULT 0);
        CREATE INDEX IF NOT EXISTS card_recipes_seen ON card_recipes(last_seen);
        CREATE TABLE IF NOT EXISTS card_templates(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            nome TEXT NOT NULL,
            spec TEXT NOT NULL,
            created INTEGER NOT NULL);
        CREATE INDEX IF NOT EXISTS card_templates_user ON card_templates(user_id, id);
    """)


def style_or_default(value):
    """Fundo clássico (ESTILOS), cor ("cor-vinho") ou desenho com variação ("colinas-3"); senão o padrão."""
    value = (value or "").strip().lower()
    return value if value in ESTILOS or card_backgrounds.kind(value) else PADRAO


def image_ext(estilo):
    """Desenhos com grão saem em JPEG (5 a 10 vezes menores que PNG); o resto em PNG. WebP nunca: no WhatsApp do
    Android a imagem WebP vira figurinha."""
    return "jpg" if card_backgrounds.is_photo_like(style_or_default(estilo)) else "png"


def _margin(spec):
    return spec.get("margin", MARGIN)


def format_or_default(value):
    value = (value or "").strip().lower()
    return value if value in FORMATOS else FORMATO_PADRAO


def options(data=None, text=""):
    """Escolhas da aba Texto, limpas: letra, tamanho (-2 a 2, 0 = automático) e alinhamento. Valor desconhecido volta
    ao padrão; a letra Forte só vale para textos curtos."""
    data = data or {}
    letra = str(data.get("letra") or "").strip().lower()
    letra = letra if letra in LETRAS else LETRA_PADRAO
    if LETRAS[letra].get("max") and len(text) > LETRAS[letra]["max"]:
        letra = LETRA_PADRAO
    try:
        tamanho = int(data.get("tamanho") or 0)
    except (TypeError, ValueError):
        tamanho = 0
    tamanho = tamanho if tamanho in TAMANHOS else 0
    alinhar = str(data.get("alinhar") or "").strip().lower()
    alinhar = alinhar if alinhar in ALINHAMENTOS else ALINHAR_PADRAO
    cor = str(data.get("cor") or "").strip().lower()
    cor = cor if cor in CORES_LETRA else COR_PADRAO
    marca = str(data.get("marca") or "").strip().lower()
    marca = marca if marca in MARCAS else MARCA_PADRAO
    return {"letra": letra, "tamanho": tamanho, "alinhar": alinhar, "cor": cor,
            "destaque": _highlights(data.get("destaque"), text), "marca": marca,
            "assinatura": clean_signature(data.get("assinatura"))}


def _highlights(raw, text):
    """Posições das palavras destacadas (até 3), contadas no versículo inteiro a partir de 0."""
    if isinstance(raw, str):
        raw = raw.split(",")
    total = len(text.split()) if text else 10_000
    found = set()
    for item in raw if isinstance(raw, (list, tuple)) else ():
        try:
            n = int(item)
        except (TypeError, ValueError):
            continue
        if 0 <= n < total:
            found.add(n)
    return sorted(found)[:MAX_DESTAQUES]


def clean_signature(value):
    """Assinatura curta (até 40 letras): sem link, e-mail ou telefone, sem símbolos estranhos. O que não passa some."""
    import gifts
    text = " ".join(re.sub(r"<[^>]*>", "", str(value or "")).split())[:ASSINATURA_MAX].strip()
    if not text or gifts.LINK_LIKE.search(text) or "@" in text or re.search(r"\d{4,}|\d[\d\s().-]{6,}\d", text):
        return ""
    return _SIGN_OK.sub("", text).strip()


def changed_options(opts):
    """Só o que difere do padrão (é o que entra na receita e no endereço; cartão sem mudanças fica igual ao de antes).
    O estilo do destaque só conta quando há palavra destacada."""
    changed = {key: value for key, value in (opts or {}).items() if OPCOES_PADRAO.get(key) != value}
    if not changed.get("destaque"):
        changed.pop("marca", None)
    return changed


# ───────────────────────── Fontes ─────────────────────────

@lru_cache(maxsize=64)
def _font(family, size, weight=400):
    """Primeira fonte da lista que o Pillow consegue abrir, já no peso pedido (fontes variáveis)."""
    from PIL import ImageFont
    for path in FAMILIES.get(family, SANS):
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


def _face(size, letra=LETRA_PADRAO):
    info = LETRAS[letra]
    return _font(info["family"], round(size * info["scale"]), info["weight"])


def _shown(text, letra=LETRA_PADRAO):
    return text.upper() if LETRAS[letra].get("upper") else text


def _try(text, size, width, height, letra=LETRA_PADRAO):
    """Linhas do texto na letra pedida, ou None se não couber na caixa."""
    font = _face(size, letra)
    text = _shown(text, letra)
    lines = _wrap(text, font, width)
    step = round(size * LETRAS[letra]["scale"] * LETRAS[letra]["step"])
    if len(lines) * step <= height and all(font.getlength(line) <= width for line in lines):
        return font, _balance(text, font, width, lines), step
    return None


def _fit(text, width, height, sizes=SIZES, letra=LETRA_PADRAO):
    """Maior letra em que o texto cabe na caixa. Se nem a menor couber, corta no fim com reticências
    (só acontece com um trecho já dividido em MAX_PARTES que ainda assim não cabe)."""
    for size in sizes:
        found = _try(text, size, width, height, letra)
        if found:
            return found
    size = sizes[-1]
    font, step = _face(size, letra), round(size * LETRAS[letra]["scale"] * LETRAS[letra]["step"])
    lines = _wrap(_shown(text, letra), font, width)[:max(1, height // step)]
    last = lines[-1].rstrip(" ,;:.")
    while last and font.getlength(last + "…") > width:
        last = last.rsplit(" ", 1)[0] if " " in last else last[:-1]
    lines[-1] = last + "…"
    return font, lines, step


def _sizes(spec):
    """Letras tentadas no formato: o status, mais alto, começa com letras maiores para não parecer vazio."""
    return tuple(spec.get("bigger", ())) + SIZES


def _fits(text, width, height, smallest=SIZES[-1], letra=LETRA_PADRAO):
    return _try(text, smallest, width, height, letra) is not None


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


@lru_cache(maxsize=512)
def split_text(text, formato=FORMATO_PADRAO, letra=LETRA_PADRAO):
    """O versículo em pedaços que cabem inteiros no formato: [texto] quando cabe num cartão só."""
    spec = FORMATOS[format_or_default(formato)]
    letra = letra if letra in LETRAS else LETRA_PADRAO
    width, height = spec["size"][0] - 2 * _margin(spec), spec["box"][1] - spec["box"][0]
    if _fits(text, width, height, letra=letra):
        return [text]
    words = text.split()
    parts = [text]
    for n in range(2, MAX_PARTES + 1):
        parts = _split(words, n)
        if all(_fits(part, width, height, PART_MIN, letra) for part in parts):
            return parts
    return parts


def _shared_size(parts, width, height, sizes=SIZES, letra=LETRA_PADRAO):
    """Mesma letra em todas as partes: a maior em que todas cabem."""
    for size in sizes:
        if all(_try(part, size, width, height, letra) for part in parts):
            return size
    return None


def _chosen_sizes(parts, width, height, sizes, letra=LETRA_PADRAO, tamanho=0):
    """Letras a tentar, já com o tamanho escolhido. O automático usa a maior que cabe em todas as partes; A+ sobe
    degraus (até as letras de BIG, só se o texto ainda couber); A− desce degraus a partir do automático."""
    auto = _shared_size(parts, width, height, sizes, letra)
    if auto is None:
        return sizes
    if not tamanho:
        return (auto,) if len(parts) > 1 else sizes
    ladder = sorted(set(BIG) | set(sizes), reverse=True)
    i0 = ladder.index(auto)
    if tamanho < 0:
        return tuple(ladder[min(len(ladder) - 1, i0 - tamanho):])
    for size in ladder[max(0, i0 - tamanho):i0]:
        if all(_try(part, size, width, height, letra) for part in parts):
            return (size,) + tuple(ladder[ladder.index(size) + 1:])
    return (auto,) + tuple(ladder[i0 + 1:])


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


def _plain_background(slug, spec):
    if slug in ESTILOS:
        return _background(ESTILOS[slug], 0, spec)
    return card_backgrounds.background(slug, spec["size"])


@lru_cache(maxsize=256)
def legible_colors(estilo, formato=FORMATO_PADRAO):
    """Cores de letra que passam de 4,5:1 atrás do texto neste fundo e formato: [{"slug","nome","hex","ratio"}].
    Mede o fundo de verdade (a parte mais difícil da caixa do texto), como a guarda de leitura."""
    import render_gate
    slug, spec = style_or_default(estilo), FORMATOS[format_or_default(formato)]
    with render_gate.heavy():
        return _legible_colors(slug, spec)


def _legible_colors(slug, spec):
    image = _plain_background(slug, spec)
    box = (_margin(spec), spec["box"][0], spec["size"][0] - _margin(spec), spec["box"][1])
    found = []
    for key, (nome, rgb) in CORES_LETRA.items():
        light = card_backgrounds._lum(rgb) > .4
        ratio = card_backgrounds.contrast(rgb, card_backgrounds._worst(image, box, light))
        if ratio >= card_backgrounds.TARGET:
            found.append({"slug": key, "nome": nome, "hex": "#%02x%02x%02x" % rgb, "ratio": round(ratio, 1)})
    return tuple(sorted(found, key=lambda c: -c["ratio"]))


def _draw_marked(draw, words, marked, font, x, anchor, cy, colors, marca):
    """Uma linha com palavras destacadas, palavra por palavra (a linha comum sai inteira, como sempre saiu)."""
    line = " ".join(words)
    width = font.getlength(line)
    left = {"lm": x, "rm": x - width}.get(anchor, x - width / 2)
    size = getattr(font, "size", 40)
    spans = []
    for k, word in enumerate(words):
        start = left + (font.getlength(" ".join(words[:k]) + " ") if k else 0)
        spans.append((start, font.getlength(word)))
    if marca == "marca":
        for (start, w), on in zip(spans, marked):
            if on:
                draw.rounded_rectangle((start - size * .12, cy - size * .36, start + w + size * .12, cy + size * .4),
                                       radius=round(size * .14), fill=colors["mark"])
    for (start, w), word, on in zip(spans, words, marked):
        fill = colors["hi"] if on and marca == "dourado" else colors["ink"]
        draw.text((start, cy), word, font=font, fill=fill, anchor="lm")
        if on and marca in ("dourado", "sublinhado"):
            thick = max(2, round(size / 16))
            line_y = cy + size * .42
            draw.line((start, line_y, start + w, line_y), fill=colors["hi"], width=thick)


def render(verse, estilo=PADRAO, formato=FORMATO_PADRAO, parte=1, code=None, opts=None, layer=False):
    """PNG ou JPEG (bytes, ver image_ext) do cartão de um versículo já limpo (verse_quality.present). parte conta de 1; code põe o endereço
    curto no rodapé ("bibliadebolso.com/c/K7Q2M"); opts: escolhas da aba Texto (options).
    layer: só a camada do texto, em PNG transparente e letra clara, para o celular pôr por cima da foto da pessoa
    (a foto nunca vem para o site)."""
    from PIL import ImageDraw
    slug = style_or_default(estilo)
    spec = FORMATOS[format_or_default(formato)]
    opts = options(opts, verse["text"])
    letra = opts["letra"]
    w, h = spec["size"]
    cx = w // 2
    parts = split_text(verse["text"], formato, letra)
    parte = min(max(1, int(parte)), len(parts))

    # Caixa do texto: entre o ornamento e a referência. Partes do mesmo versículo usam a mesma letra.
    box_top, box_bottom = spec["box"]
    margin = _margin(spec)
    width, height = w - 2 * margin, box_bottom - box_top
    sizes = _chosen_sizes(parts, width, height, _sizes(spec), letra, opts["tamanho"])
    font, lines, step = _fit(parts[parte - 1], width, height, sizes, letra)
    nominal = round(getattr(font, "size", 0) / LETRAS[letra]["scale"])
    block = len(lines) * step
    y = box_top + (height - block) // 2
    reference = verse["reference"] + (f" · {parte} de {len(parts)}" if len(parts) > 1 else "")
    ref_font = _font("sans", 40, 600)
    site_font = _font("sans", 36 if h > 1500 else 30, 500)       # no status a imagem encolhe mais: letra maior para digitar
    site_text = f"{SITE}/c/{code}" if code else SITE
    signature = opts["assinatura"]
    sign_y = (spec["ref"] + spec["site"]) // 2
    sign_font = _font("hand", 48 if h > 1500 else 44, 500)
    chosen = None
    if opts["cor"] != COR_PADRAO and any(c["slug"] == opts["cor"] for c in legible_colors(slug, formato)):
        chosen = CORES_LETRA[opts["cor"]][1]

    if layer:
        from PIL import Image
        image = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        colors = dict(card_backgrounds.LIGHT_INK)
        wanted = CORES_LETRA.get(opts["cor"], (None, None))[1]
        if wanted and card_backgrounds._lum(wanted) > .4:            # na foto (sempre escurecida) só letra clara
            colors["ink"] = wanted
        accent, ink, muted, ref_color = colors["accent"], colors["ink"], colors["muted"], colors["ref"]
        frame_base = (0, 0, 0)
        quote_color = _mix(accent, frame_base, .35)
    elif slug in ESTILOS:
        style = ESTILOS[slug]
        image = _background(style, verse["id"], spec)
        accent, ink, muted, ref_color, frame_base = style["accent"], style["ink"], style["muted"], style.get("ref", style["accent"]), style["bottom"]
        quote_color = _mix(accent, style["top"], .55)
        ink = chosen or ink
    else:
        # Cor ou desenho: a guarda de leitura escolhe letra clara ou escura e põe véu atrás do texto se precisar.
        image = card_backgrounds.background(slug, (w, h))
        widest = max(font.getlength(line) for line in lines) if lines else width
        half_ref = ref_font.getlength(reference) / 2 + 12
        half_site = site_font.getlength(site_text) / 2 + 12
        left = {"esquerda": margin, "direita": w - margin - widest}.get(opts["alinhar"], cx - widest / 2)
        if signature:
            half_site = max(half_site, sign_font.getlength(signature) / 2 + 12)
        boxes = {"ink": (int(left - 12), y - 8, int(left + widest + 12), y + block + 8),
                 "ref": (int(cx - half_ref), spec["ref"] - 30, int(cx + half_ref), spec["ref"] + 30),
                 "muted": (int(cx - half_site), (sign_y - 32) if signature else (spec["site"] - 26), int(cx + half_site),
                           spec["site"] + 26)}
        image, colors, _ = card_backgrounds.guard(image, boxes, ink=chosen)
        accent, ink, muted, ref_color = colors["accent"], colors["ink"], colors["muted"], colors["ref"]
        frame_base = _mix(accent, (0, 0, 0) if ink[0] > 128 else (255, 255, 255), .5)
        quote_color = _mix(accent, frame_base, .35)
    draw = ImageDraw.Draw(image)

    # Moldura fina, a 44 px da borda.
    draw.rounded_rectangle((44, 44, w - 45, h - 45), radius=28, outline=_mix(accent, frame_base, .45), width=2)

    # Topo: ramo pequeno (linha, losango, linha).
    top_y = spec["ornament"]
    draw.line((cx - 120, top_y, cx - 18, top_y), fill=accent, width=2)
    draw.line((cx + 18, top_y, cx + 120, top_y), fill=accent, width=2)
    draw.polygon(((cx, top_y - 9), (cx + 9, top_y), (cx, top_y + 9), (cx - 9, top_y)), fill=accent)

    # Aspas grandes e claras atrás do começo do texto: só na primeira parte e quando a letra é grande (com letra
    # miúda o texto ocupa a largura toda e as aspas encostariam na primeira linha).
    # Com letra Forte (caixa alta) ou texto encostado num lado, as aspas brigariam com o texto: ficam de fora.
    if parte == 1 and nominal >= 56 and letra != "forte" and opts["alinhar"] == "centro":
        quote = _font("serif", spec["quote"])
        draw.text((margin - 40, max(70, y - 150)), "“", font=quote, fill=quote_color)

    x, anchor = {"esquerda": (margin, "lm"), "direita": (w - margin, "rm")}.get(opts["alinhar"], (cx, "mm"))
    marked_words = set(opts["destaque"])
    index = sum(len(part.split()) for part in parts[:parte - 1])      # palavras das partes anteriores
    light_ink = card_backgrounds._lum(ink) > .4
    marks = {"ink": ink, "hi": ref_color, "mark": _mix(accent, (0, 0, 0) if light_ink else (255, 255, 255), .55)}
    for line in lines:
        words = line.split(" ")
        marked = [index + k in marked_words for k in range(len(words))]
        if any(marked):
            _draw_marked(draw, words, marked, font, x, anchor, y + step // 2, marks, opts["marca"])
        else:
            draw.text((x, y + step // 2), line, font=font, fill=ink, anchor=anchor)
        index += len(words)
        y += step

    # Referência (com "1 de 2" quando o versículo foi dividido) e endereço.
    ref_y = spec["ref"]
    draw.line((cx - 40, ref_y - 52, cx + 40, ref_y - 52), fill=accent, width=2)
    draw.text((cx, ref_y), reference, font=ref_font, fill=ref_color, anchor="mm")
    if signature:
        draw.text((cx, sign_y), signature, font=sign_font, fill=muted, anchor="mm")
    draw.text((cx, spec["site"]), site_text, font=site_font, fill=muted, anchor="mm")

    out = BytesIO()
    if layer:
        image.save(out, "PNG", optimize=False, compress_level=7)
    elif image_ext(slug) == "jpg":
        image.save(out, "JPEG", quality=85, optimize=True, progressive=True)
    else:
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
    return _dir() / (f"{int(verse_id)}-{style_or_default(estilo)}-{format_or_default(formato)}-{int(parte)}-v{VERSAO}"
                     f".{image_ext(estilo)}")


def card_verse(verse_id):
    """Versículo pronto para o cartão (título de salmo removido), ou None."""
    verse = corpus.verse_by_id(verse_id)
    if verse is None or not (verse.get("text") or "").strip():
        return None
    return verse_quality.present(verse)


def _next_records(verse_id, n):
    """Os próximos n registros do mesmo capítulo. Versículos juntos num registro só ("11:15–16") deixam um id sem
    registro logo depois; por isso pula os ids que faltam em vez de parar no primeiro buraco."""
    first = card_verse(verse_id)
    found, missing, vid = [], 0, int(verse_id)
    while first is not None and len(found) < n and missing < 4:
        vid += 1
        record = corpus.verse_by_id(vid)
        if record is None:
            missing += 1
            continue
        verse = card_verse(vid)
        # registro sem texto nesta edição: o trecho para ali, para a referência não prometer versículos que faltam
        if verse is None or verse["book_code"] != first["book_code"] or verse["chapter"] != first["chapter"]:
            break
        found.append(verse)
        missing = 0
    return found


def card_passage(verse_id, ate=None):
    """O versículo, ou um trecho de até MAX_TRECHO versículos seguidos do mesmo capítulo (aba Trecho), pronto para
    o cartão: texto junto e referência "Lamentações 3:22–25". ate: id do último registro do trecho."""
    first = card_verse(verse_id)
    try:
        ate = int(ate or 0)
    except (TypeError, ValueError):
        ate = 0
    if first is None or ate <= int(verse_id):
        return first
    verses = [first]
    for verse in _next_records(verse_id, MAX_TRECHO - 1):
        if verse["id"] > ate:
            break
        verses.append(verse)
    if len(verses) == 1:
        return first
    last = verses[-1]
    end = last.get("end_verse") or last["verse"]
    return dict(first, text=" ".join(v["text"] for v in verses), ate=last["id"], end_verse=end,
                reference=f"{first['book']} {first['chapter']}:{first.get('start_verse') or first['verse']}–{end}")


def following_verses(verse_id, n=MAX_TRECHO - 1):
    """Os próximos versículos do mesmo capítulo, para a aba Trecho."""
    return _next_records(verse_id, n)


# Cartões já desenhados também vão para o R2 (cartoes/prontos/): o disco da Render se apaga a cada deploy, e sem
# isso o mesmo cartão era desenhado de novo, com o custo de memória que derrubou o site em 22/12/2026. O nome já traz
# a VERSAO, então um desenho novo não reaproveita o antigo. Limite de envios por dia, para robôs abrindo variações não
# encherem o bucket: R2_POR_DIA cartões de ~200 KB são ~0,6 GB por dia no pior caso.
R2_POR_DIA = 3000
_r2_sent = {"day": None, "count": 0}


def _store_later(name, data):
    import object_store
    today = time.strftime("%Y-%m-%d")
    with _lock:
        if _r2_sent["day"] != today:
            _r2_sent.update(day=today, count=0)
        if _r2_sent["count"] >= R2_POR_DIA:
            return
        _r2_sent["count"] += 1
    object_store.put_later(name, data, "image/jpeg" if name.endswith(".jpg") else "image/png", object_store.PRONTOS)


def _save(path, data):
    try:
        tmp = path.with_suffix(f".{threading.get_ident()}.part")
        tmp.write_bytes(data)
        tmp.replace(path)
        _prune(path.parent)
    except OSError:
        current_app.logger.warning("Não consegui guardar o cartão %s no disco.", path.name)


def png_for(verse, estilo, formato=FORMATO_PADRAO, parte=1, code=None, opts=None):
    """Bytes do cartão: do disco ou do R2, se já foi desenhado; senão desenha e guarda nos dois."""
    import object_store
    if (estilo or "").startswith("arte-") and not card_backgrounds.kind(estilo):
        raise ValueError("arte fora do acervo")    # recusada depois: o cartão guardado não volta a sair
    path = (_dir() / f"c-{code}-{int(parte)}-v{VERSAO}.{image_ext(estilo)}") if code else cache_path(verse["id"], estilo, formato, parte)
    try:
        return path.read_bytes()
    except OSError:
        pass
    data = object_store.get(path.name, object_store.PRONTOS)     # fora da vez de desenhar: é só rede, sem memória
    if data:
        _save(path, data)
        return data
    import render_gate
    with render_gate.heavy():
        try:                                       # outro pedido pode ter desenhado enquanto este esperava a vez
            return path.read_bytes()
        except OSError:
            pass
        data = render(verse, estilo, formato, parte, code, opts if code else None)   # sem código, só o cartão padrão
    _save(path, data)
    _store_later(path.name, data)
    return data


def _prune(folder):
    """Mantém no máximo MAX_FILES cartões. Checa de vez em quando, para não listar a pasta a cada cartão."""
    if random.random() > .05:
        return
    with _lock:
        files = sorted([*folder.glob("*.png"), *folder.glob("*.jpg")], key=lambda p: p.stat().st_mtime)   # os desenhados saem em JPEG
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
    # Cartão do dia do /hoje (status e papel de parede, com o endereço curto): pronto antes de a primeira pessoa abrir.
    estilo = daily_style(day)
    for formato in ("status", "tela", "retrato"):       # retrato: a imagem do e-mail do versículo do dia
        code = recipe_code(verse["id"], estilo, formato)
        for parte in range(1, len(split_text(verse["text"], formato)) + 1):
            if not (_dir() / f"c-{code}-{parte}-v{VERSAO}.{image_ext(estilo)}").exists():
                png_for(verse, estilo, formato, parte, code)
                made += 1
    return {"ok": True, "versiculo": verse["reference"], "id": verse["id"], "novos": made, "receitas_apagadas": purge_recipes()}


# ───────────────────────── Receitas e endereço curto ─────────────────────────

def _spec(verse_id, estilo, formato, opts=None, ate=None):
    # Só as escolhas que mudam algo entram: a receita de um cartão sem mudanças é a mesma de antes do editor.
    spec = {"v": 1, "verso": int(verse_id), "estilo": style_or_default(estilo), "formato": format_or_default(formato),
            **changed_options(opts)}
    if ate and int(ate) > int(verse_id):
        spec["ate"] = int(ate)
    return spec


def spec_options(spec, verse):
    """Escolhas da aba Texto guardadas na receita, já limpas."""
    return options(spec, verse["text"])


def recipe_code(verse_id, estilo, formato, opts=None, ate=None):
    """Código curto da receita (cria na primeira vez). A mesma escolha sempre recebe o mesmo código, então a
    imagem fica uma só no cache, e o total de receitas é limitado (versículos x fundos x formatos)."""
    from core import get_db
    spec = _spec(verse_id, estilo, formato, opts, ate)
    text = json.dumps(spec, sort_keys=True, separators=(",", ":"))
    digest = hashlib.sha256(text.encode()).hexdigest()
    db, now = get_db(), int(time.time())
    row = db.execute("SELECT code, last_seen FROM card_recipes WHERE spec_hash=?", (digest,)).fetchone()
    if row is not None:
        if now - row["last_seen"] > 86400:        # uma gravação por dia basta para a limpeza saber que está em uso
            with db:
                db.execute("UPDATE card_recipes SET last_seen=? WHERE code=?", (now, row["code"]))
        return row["code"]
    for _ in range(8):
        code = "".join(secrets.choice(CODE_ALPHABET) for _ in range(CODE_LEN))
        with db:
            db.execute("""INSERT OR IGNORE INTO card_recipes(code,spec_hash,spec,verse_id,fmt,created,last_seen)
                          VALUES(?,?,?,?,?,?,?)""", (code, digest, text, spec["verso"], spec["formato"], now, now))
        row = db.execute("SELECT code FROM card_recipes WHERE spec_hash=?", (digest,)).fetchone()
        if row is not None:                       # a nossa, ou a de quem gravou a mesma escolha ao mesmo tempo
            return row["code"]
    raise RuntimeError("Não consegui criar o código do cartão.")


def recipe(code):
    """(receita, versículo) do código, ou (None, None)."""
    from core import get_db
    code = (code or "").upper()
    if len(code) != CODE_LEN or any(ch not in CODE_ALPHABET for ch in code):
        return None, None
    row = get_db().execute("SELECT * FROM card_recipes WHERE code=?", (code,)).fetchone()
    if row is None:
        return None, None
    spec = json.loads(row["spec"])
    verse = card_passage(spec["verso"], spec.get("ate"))
    return (dict(spec, code=row["code"], opens=row["opens"]), verse) if verse else (None, None)


def short_image_url(code, parte=1, external=False, estilo=PADRAO):
    path = url_for("cartao.short_image", code=code, ext=image_ext(estilo)) + f"?parte={int(parte)}&v={VERSAO}"
    if external:
        return (current_app.config.get("PUBLIC_BASE_URL") or "").rstrip("/") + path
    return path


def purge_recipes(now=None):
    from core import get_db
    db = get_db()
    limit = int(now or time.time()) - RECIPE_KEEP_DAYS * 86400
    with db:
        return db.execute("DELETE FROM card_recipes WHERE last_seen<?", (limit,)).rowcount


def _is_robot():
    import gifts
    import telemetry
    agent = request.headers.get("User-Agent") or ""
    # A saúde do mapa do site abre as páginas de cartão por dentro: não deve criar receitas.
    return agent.startswith("SaudeDoMapa/") or gifts._is_bot() or telemetry.parse_agent(agent)[0] == "bot"


# ───────────────────────── Cartão do dia (/hoje) ─────────────────────────

MINI_WIDTH = 360          # miniatura do /hoje e das coleções: o cartão inteiro pesa 200 a 300 KB, a miniatura uns 25 KB
_daily_codes = {}


def _thumbnail(data, ext):
    import render_gate
    with render_gate.heavy():
        return _thumbnail_now(data, ext)


def _thumbnail_now(data, ext):
    from PIL import Image
    image = Image.open(BytesIO(data))
    image.draft("RGB", (MINI_WIDTH, MINI_WIDTH * 3))
    image.thumbnail((MINI_WIDTH, MINI_WIDTH * 3))
    out = BytesIO()
    if ext == "jpg":
        image.convert("RGB").save(out, "JPEG", quality=82, optimize=True, progressive=True)
    else:
        image.save(out, "PNG", optimize=True)
    return out.getvalue()


def daily_style(day=None):
    """Fundo do cartão do dia: as famílias desenhadas se revezam a cada dia, e cada volta usa outra variação."""
    import journey
    day = day or journey.today()
    families = list(card_backgrounds.FAMILIAS)
    n = day.toordinal()
    return f"{families[n % len(families)]}-{(n // len(families)) % card_backgrounds.VARIACOES + 1}"


def _daily_code(verse_id, estilo, formato):
    key = (int(verse_id), estilo, formato)
    if key not in _daily_codes:
        if len(_daily_codes) > 64:
            _daily_codes.clear()
        _daily_codes[key] = recipe_code(verse_id, estilo, formato)
    return _daily_codes[key]


def daily_cards(verse, day=None):
    """Cartão do dia pronto para o /hoje: o mesmo para todos, em status e papel de parede, com o endereço curto.
    A receita fica guardada na memória do processo para a página não ir ao banco toda vez."""
    estilo = daily_style(day)
    cards = {"estilo": estilo, "nome": card_backgrounds.name(estilo),
             "editar": url_for("cartao.page", verse_id=verse["id"], estilo=estilo, formato="status")}
    for formato in ("status", "tela"):
        code = _daily_code(verse["id"], estilo, formato)
        partes = len(split_text(verse["text"], formato))
        cards[formato] = {"code": code, "partes": partes,
                          "images": [short_image_url(code, i, estilo=estilo) for i in range(1, partes + 1)]}
    cards["mini"] = cards["status"]["images"][0] + "&mini=1"
    base = f"cartao-{verse['book_code'].lower()}-{verse['chapter']}-{verse['verse']}".replace(" ", "")
    cards["nome_arquivo"] = base + "-status." + image_ext(estilo)
    cards["nome_papel"] = base + "-papel-de-parede." + image_ext(estilo)
    return cards


def daily_mail_image(verse, day=None, first_part=False):
    """Imagem do e-mail do versículo do dia: o cartão de hoje no formato de conversa (4:5), pelo endereço curto
    absoluto. Devolve None se o versículo não cabe num cartão só (o e-mail sai só com o texto), a não ser com
    first_part: aí vem a primeira parte (o WhatsApp com cabeçalho de imagem não aceita mensagem sem imagem, e o
    texto inteiro vai no corpo)."""
    estilo = daily_style(day)
    if len(split_text(verse["text"], "retrato")) != 1 and not first_part:
        return None
    code = _daily_code(verse["id"], estilo, "retrato")
    width, height = FORMATOS["retrato"]["size"]
    return {"src": short_image_url(code, 1, external=True, estilo=estilo), "width": width, "height": height,
            "nome": card_backgrounds.name(estilo)}


# ───────────────────────── Coleções (/cartoes) ─────────────────────────
# Cartões prontos dos temas de datas cristãs (journey_content.THEMES), com o fundo da data. As imagens vão pelo
# endereço do versículo (sem receita: robôs e buscadores não gravam nada) e entram no sitemap para o Google Imagens.

FUNDO_DO_TEMA = {"natal": "belem-1", "ano-novo": "luzes-1", "quaresma": "papel-1", "sexta-feira-santa": "noite",
                 "pascoa": "aurora-1", "dia-das-maes": "cor-por-do-sol", "pentecostes": "luz-1",
                 "corpus-christi": "pergaminho", "dia-do-pastor": "colinas-1", "dia-dos-pais": "floresta"}
FORMATO_COLECAO = "retrato"
ARTES_NO_GERADOR = 12         # artes do acervo mostradas no gerador, a partir da vez do versículo
TITULO_COLECAO = {"natal": "Cartões de Natal", "ano-novo": "Cartões de Ano Novo", "quaresma": "Cartões para a Quaresma",
                  "sexta-feira-santa": "Cartões da Sexta-feira Santa", "pascoa": "Cartões de Páscoa",
                  "dia-das-maes": "Cartões do Dia das Mães", "pentecostes": "Cartões de Pentecostes",
                  "corpus-christi": "Cartões de Corpus Christi", "dia-do-pastor": "Cartões do Dia do Pastor",
                  "dia-dos-pais": "Cartões do Dia dos Pais"}


def collection_title(slug):
    from journey_content import THEME_BY_SLUG
    return TITULO_COLECAO.get(slug) or "Cartões: " + THEME_BY_SLUG[slug][1]


def theme_style(slug):
    return style_or_default(FUNDO_DO_TEMA.get(slug))


def collection(slug):
    """(tema, [cartões]) de uma coleção aberta (data cristã já publicada), ou None. Cada cartão: versículo, imagem
    inteira, miniatura e o gerador já com o fundo da coleção. Só versículos que cabem num cartão."""
    import datas_cristas
    import journey
    from journey_content import THEME_BY_SLUG
    theme = THEME_BY_SLUG.get(slug)
    if theme is None or not datas_cristas.published(slug):
        return None
    estilo = theme_style(slug)
    cards = []
    for ref in theme[4]:
        found = journey.verse_by_reference(*ref)
        verse = card_verse(found["id"]) if found else None
        if verse is None or len(split_text(verse["text"], FORMATO_COLECAO)) != 1:
            continue
        full = image_url(verse["id"], estilo, formato=FORMATO_COLECAO)
        cards.append({"verse": verse, "image": full, "mini": full + "&mini=1",
                      "editar": url_for("cartao.page", verse_id=verse["id"], estilo=estilo)})
    return theme, cards


def collection_images(slug):
    """Endereços absolutos das imagens de uma coleção (para o sitemap)."""
    found = collection(slug)
    if not found:
        return []
    base = (current_app.config.get("PUBLIC_BASE_URL") or "").rstrip("/")
    return [base + card["image"] for card in found[1]]


@bp.get("/cartoes")
def collections():
    import datas_cristas
    from journey_content import THEMES
    themes, soon = datas_cristas.visible(THEMES)
    items = []
    for theme in themes:
        found = collection(theme[0])
        if found and found[1]:
            items.append({"slug": theme[0], "titulo": collection_title(theme[0]), "lema": theme[2], "capa": found[1][0], "total": len(found[1])})
    return render_template("cartoes.html", items=items, soon=soon, date_line=datas_cristas.date_line)


@bp.get("/cartoes/<slug>")
def collection_page(slug):
    import datas_cristas
    found = collection(slug)
    if not found or not found[1]:
        abort(404)
    theme, cards = found
    width, height = FORMATOS[FORMATO_COLECAO]["size"]
    return render_template("cartoes_colecao.html", theme=theme, cards=cards, date_line=datas_cristas.date_line(slug),
                           titulo=collection_title(slug),
                           nome_fundo=card_backgrounds.name(theme_style(slug)) or ESTILOS.get(theme_style(slug), {}).get("nome", ""),
                           mini_w=MINI_WIDTH, mini_h=round(MINI_WIDTH * height / width),
                           og_image=image_url(cards[0]["verse"]["id"], theme_style(slug), external=True))


# ───────────────────────── Rotas ─────────────────────────

@bp.app_errorhandler(render_gate.Busy)
def _render_busy(_error):
    """Fila dos desenhos cheia: pede para tentar de novo em vez de segurar a thread (e a memória)."""
    return Response("Muitos cartões sendo desenhados agora. Tente de novo em alguns segundos.", status=503,
                    mimetype="text/plain", headers={"Retry-After": "10", "Cache-Control": "no-store"})


def image_url(verse_id, estilo=PADRAO, external=False, formato=FORMATO_PADRAO, parte=1):
    # Sempre na mesma ordem (estilo, formato, parte, v): o cartao.js monta o mesmo endereço e a Cloudflare guarda um só.
    path = url_for("cartao.image", verse_id=verse_id, ext=image_ext(estilo)) + (
        f"?estilo={style_or_default(estilo)}&formato={format_or_default(formato)}&parte={int(parte)}&v={VERSAO}")
    if external:
        return (current_app.config.get("PUBLIC_BASE_URL") or "").rstrip("/") + path
    return path


@bp.get("/cartao/<int:verse_id>.<any(png, jpg):ext>")
def image(verse_id, ext="png"):
    verse = card_verse(verse_id)
    if verse is None or ext != image_ext(request.args.get("estilo")):      # um endereço só por cartão
        abort(404)
    estilo = style_or_default(request.args.get("estilo"))
    formato = format_or_default(request.args.get("formato"))
    mini = request.args.get("mini") == "1"
    try:
        parte = int(request.args.get("parte") or 1)
        if not 1 <= parte <= MAX_PARTES:
            abort(404)
        if parte > len(split_text(verse["text"], formato)):
            abort(404)
        data = png_for(verse, estilo, formato, parte)
        if mini:
            data = _thumbnail(data, ext)
    except ValueError:
        abort(404)
    except ImportError:                          # sem Pillow no servidor
        abort(503)
    response = Response(data, mimetype="image/jpeg" if ext == "jpg" else "image/png")
    # O endereço com ?v= da versão atual nunca muda de conteúdo; sem ele, um dia de cache basta.
    if request.args.get("v") == VERSAO:
        response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
    else:
        response.headers["Cache-Control"] = "public, max-age=86400"
    response.set_etag(hashlib.sha256(f"{verse_id}|{estilo}|{formato}|{parte}|{VERSAO}|{int(mini)}".encode()).hexdigest()[:16])
    return response.make_conditional(request)


# Gerador aberto sem conta: no máximo tantas páginas por rede (/24) a cada 10 minutos. Cada variação do gerador
# (fundo, formato, letra...) é um endereço novo, e robôs que se passam por navegador abriam centenas delas (22/12/2026),
# cada uma medindo cores num desenho novo. Uma pessoa troca de fundo pelo JavaScript, sem abrir página nova.
PAGINAS_POR_REDE = 120
_page_throttle = None


def _page_wait():
    global _page_throttle
    import core
    import robots_guard
    # Conta só as variações (?estilo=, ?formato=...): a página sem nada é a do mapa do site, sempre a mesma. Quem tem
    # conta e os buscadores que se identificam (Google, Bing) não entram na conta.
    if not request.args or getattr(g, "user", None) or _is_robot():
        return 0
    if _page_throttle is None:
        _page_throttle = robots_guard.AuthThrottle(limit=PAGINAS_POR_REDE)
    return _page_throttle.hit(robots_guard.ip_block(core.client_ip()))


@bp.get("/cartao/<int:verse_id>")
def page(verse_id):
    wait = _page_wait()
    if wait:
        return Response("Muitas páginas de cartão abertas a partir da sua rede. Tente de novo em alguns minutos.", status=429,
                        mimetype="text/plain", headers={"Retry-After": str(wait), "Cache-Control": "no-store"})
    verse = card_passage(verse_id, request.args.get("ate"))
    if verse is None:
        abort(404)
    ate = verse.get("ate")
    estilo = style_or_default(request.args.get("estilo"))
    formato = format_or_default(request.args.get("formato"))
    opts = options(request.args, verse["text"])
    letra = opts["letra"]
    hexa = "#%02x%02x%02x".__mod__
    current = card_backgrounds.kind(estilo)
    drawn_now = current[1] if current and current[0] == "desenho" else (None, 1)
    style_groups = [
        ("Do site", [{"slug": slug, "nome": s["nome"], "swatch": hexa(s["top"]), "swatch2": hexa(s["accent"])}
                     for slug, s in ESTILOS.items()]),
        ("Cores", [{"slug": f"cor-{key}", "nome": nome, "swatch": hexa(top), "swatch2": hexa(bottom)}
                   for key, (nome, top, bottom) in card_backgrounds.CORES.items()]),
        ("Desenhados", [{"slug": f"{key}-{drawn_now[1] if drawn_now[0] == key else 1}", "nome": nome, "familia": key,
                         "swatch": hexa(a), "swatch2": hexa(b)}
                        for key, (nome, (a, b)) in card_backgrounds.FAMILIAS.items()]),
    ]
    # Artes do acervo (aprovadas pelo dono): cada versículo começa por uma diferente (o rodízio).
    import card_art
    arts = card_art.rotation(verse_id, ARTES_NO_GERADOR)
    if current and current[0] == "arte" and all(a["id"] != current[1]["id"] for a in arts):
        arts = [current[1]] + arts[:-1]
    if arts:
        style_groups.append(("Artes", [{"slug": f"arte-{a['id']}", "nome": a["title"] or "Arte do acervo",
                                         "thumb": url_for("cartao.art_thumb", art_id=a["id"]), "credito": card_art.credit(a),
                                         "swatch": "#000", "swatch2": "#000"} for a in arts]))
    for _, group in style_groups:
        for item in group:
            item["ext"] = image_ext(item["slug"])
    parts = {slug: len(split_text(verse["text"], slug, letra)) for slug in FORMATOS}
    formats = [{"slug": slug, "nome": f["nome"], "dica": f["dica"], "w": f["size"][0], "h": f["size"][1], "partes": parts[slug]}
               for slug, f in FORMATOS.items()]
    base = f"cartao-{verse['book_code'].lower()}-{verse['chapter']}-{verse['verse']}".replace(" ", "")
    if ate:
        base += f"-{verse['end_verse']}"
    size = FORMATOS[formato]["size"]
    # Gente recebe o cartão já com o endereço curto no rodapé; robôs (buscadores, prévias) não criam receitas.
    code = None if _is_robot() else recipe_code(verse_id, estilo, formato, opts, ate)
    images = ([short_image_url(code, i, estilo=estilo) for i in range(1, parts[formato] + 1)] if code else
              [image_url(verse_id, estilo, formato=formato, parte=i) for i in range(1, parts[formato] + 1)])
    words = verse["text"].split()
    cores = legible_colors(estilo, formato)
    hidden_colors = [nome for key, (nome, _) in CORES_LETRA.items() if not any(c["slug"] == key for c in cores)]
    letras = [{"slug": slug, "nome": l["nome"], "dica": l["dica"],
               "ok": not l.get("max") or len(verse["text"]) <= l["max"]} for slug, l in LETRAS.items()]
    # Links sem JavaScript: cada escolha leva as outras junto (só as que mudam algo).
    def link(**changes):
        current = {"estilo": estilo if estilo != PADRAO else None, "formato": formato if formato != FORMATO_PADRAO else None,
                   "ate": ate, **changed_options(opts)}
        current.update(changes)
        defaults = dict(OPCOES_PADRAO, estilo=PADRAO, formato=FORMATO_PADRAO)
        merged = {key: (",".join(map(str, value)) if isinstance(value, list) else value) for key, value in current.items()
                  if value is not None and defaults.get(key) != value}
        if "destaque" not in merged:
            merged.pop("marca", None)
        return url_for("cartao.page", verse_id=verse_id, **merged)
    return render_template("cartao.html", verse=verse, estilo=estilo, formato=formato, style_groups=style_groups, formats=formats,
                           opts=opts, letras=letras, alinhamentos=ALINHAMENTOS, tamanhos=TAMANHOS, link=link,
                           words=words, cores=cores, hidden_colors=hidden_colors, marcas=MARCAS, max_destaques=MAX_DESTAQUES,
                           assinatura_max=ASSINATURA_MAX, following=following_verses(verse_id), ate=ate,
                           first_text=card_verse(verse_id)["text"] if ate else verse["text"], max_trecho=MAX_TRECHO,
                           boxes={slug: [f["box"][0], f["site"] + 30] for slug, f in FORMATOS.items()},
                           modelos=[dict(t, link=url_for("cartao.page", verse_id=verse_id, ate=ate, **template_query(t["spec"])))
                                    for t in templates_of(g.user["id"])] if getattr(g, "user", None) else None,
                           max_modelos=MAX_MODELOS,
                           variacao=drawn_now[1] if drawn_now[0] else None, variacoes=card_backgrounds.VARIACOES,
                           credito=card_art.credit(current[1]) if current and current[0] == "arte" else "",
                           partes=parts[formato], size=size, base_name=base, versao=VERSAO, code=code,
                           image_base=f"/cartao/{verse_id}", ext=image_ext(estilo),
                           filename=f"{base}{'' if formato == FORMATO_PADRAO else '-' + formato}.{image_ext(estilo)}",
                           images=images,
                           og_image=image_url(verse_id, estilo, external=True),
                           canonical_path=url_for("cartao.page", verse_id=verse_id))


@bp.post("/cartao/receita")
def make_recipe():
    """Código curto da escolha atual (o cartao.js pede ao trocar fundo ou formato)."""
    data = request.get_json(silent=True) or {}
    try:
        verse_id = int(data.get("verso"))
    except (TypeError, ValueError):
        abort(400)
    verse = card_passage(verse_id, data.get("ate"))
    if verse is None:
        abort(400)
    formato = format_or_default(data.get("formato"))
    opts = options(data, verse["text"])
    code = recipe_code(verse_id, data.get("estilo"), formato, opts, verse.get("ate"))
    partes = len(split_text(verse["text"], formato, opts["letra"]))
    cores = legible_colors(style_or_default(data.get("estilo")), formato)
    return jsonify(codigo=code, endereco=url_for("cartao.received", code=code), cores=cores, cor=opts["cor"],
                   assinatura=opts["assinatura"],
                   escondidas=[nome for key, (nome, _) in CORES_LETRA.items() if not any(c["slug"] == key for c in cores)],
                   imagens=[short_image_url(code, i, estilo=data.get("estilo")) for i in range(1, partes + 1)], partes=partes,
                   referencia=verse["reference"], texto=verse["text"], ate=verse.get("ate"))


@bp.get("/c/<code>.<any(png, jpg):ext>")
def short_image(code, ext="png"):
    spec, verse = recipe(code)
    if spec is None or ext != image_ext(spec["estilo"]):
        abort(404)
    try:
        parte = int(request.args.get("parte") or 1)
    except ValueError:
        abort(404)
    opts = spec_options(spec, verse)
    if not 1 <= parte <= len(split_text(verse["text"], spec["formato"], opts["letra"])):
        abort(404)
    mini = request.args.get("mini") == "1"
    try:
        data = png_for(verse, spec["estilo"], spec["formato"], parte, spec["code"], opts)
        if mini:
            data = _thumbnail(data, ext)
    except ImportError:
        abort(503)
    except ValueError:                           # arte do acervo que não está mais disponível
        abort(404)
    response = Response(data, mimetype="image/jpeg" if ext == "jpg" else "image/png")
    if request.args.get("v") == VERSAO:
        response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
    else:
        response.headers["Cache-Control"] = "public, max-age=86400"
    response.set_etag(hashlib.sha256(f"c|{spec['code']}|{parte}|{VERSAO}|{int(mini)}".encode()).hexdigest()[:16])
    return response.make_conditional(request)


@bp.get("/c/<code>/camada.png")
def text_layer(code):
    """Camada do texto da receita (PNG transparente) para o cartão com a foto da pessoa, montado no celular."""
    spec, verse = recipe(code)
    if spec is None:
        abort(404)
    opts = spec_options(spec, verse)
    try:
        parte = int(request.args.get("parte") or 1)
    except ValueError:
        abort(404)
    if not 1 <= parte <= len(split_text(verse["text"], spec["formato"], opts["letra"])):
        abort(404)
    try:
        import render_gate
        with render_gate.heavy():
            data = render(verse, spec["estilo"], spec["formato"], parte, spec["code"], opts, layer=True)
    except ImportError:
        abort(503)
    response = Response(data, mimetype="image/png")
    response.headers["Cache-Control"] = ("public, max-age=31536000, immutable" if request.args.get("v") == VERSAO
                                         else "public, max-age=86400")
    response.set_etag(hashlib.sha256(f"camada|{spec['code']}|{parte}|{VERSAO}".encode()).hexdigest()[:16])
    return response.make_conditional(request)


@bp.get("/c/<code>")
def received(code):
    """Página de quem recebeu o cartão (ou digitou o endereço do rodapé): o cartão, o versículo e "Fazer o meu"."""
    spec, verse = recipe(code)
    if spec is None:
        return redirect(url_for("journey.hoje"), code=302)
    if code != spec["code"]:
        return redirect(url_for("cartao.received", code=spec["code"]), code=301)
    if not _is_robot():
        from core import get_db
        db = get_db()
        with db:
            db.execute("UPDATE card_recipes SET opens=opens+1, last_seen=? WHERE code=?", (int(time.time()), spec["code"]))
        # Quem digitou o endereço do status chega sem referência: a visita e a conta que vier depois contam como "cartao".
        import telemetry
        touch = session.get("touch")
        if telemetry._tracking_allowed() and (touch is None or touch.get("landing") == request.path[:120]):
            from datetime import datetime
            session["touch"] = {"source": "cartao", "medium": "cartao", "campaign": spec["code"], "landing": request.path[:120],
                                "day": datetime.now(telemetry.BRT).strftime("%Y-%m-%d")}
    opts = spec_options(spec, verse)
    partes = len(split_text(verse["text"], spec["formato"], opts["letra"]))
    own = url_for("cartao.page", verse_id=verse["id"], estilo=spec["estilo"] if spec["estilo"] != PADRAO else None, ate=spec.get("ate"),
                  formato=spec["formato"] if spec["formato"] != FORMATO_PADRAO else None,
                  **{key: (",".join(map(str, value)) if isinstance(value, list) else value)
                     for key, value in changed_options(opts).items() if key != "assinatura"})     # a assinatura é de quem mandou
    size = FORMATOS[spec["formato"]]["size"]
    response = current_app.make_response(render_template(
        "cartao_recebido.html", verse=verse, code=spec["code"], size=size, partes=partes, own=own,
        images=[short_image_url(spec["code"], i, estilo=spec["estilo"]) for i in range(1, partes + 1)],
        og_image=short_image_url(spec["code"], external=True, estilo=spec["estilo"]), og_size=size,
        canonical_path=url_for("cartao.page", verse_id=verse["id"])))
    response.headers["X-Robots-Tag"] = "noindex"        # é o cartão de alguém; a página do versículo é /cartao/<id>
    return response


# ───────────────────────── Modelos ─────────────────────────

def template_spec(data):
    """Só o jeito do cartão, limpo (sem versículo, trecho nem palavras destacadas)."""
    opts = options(data)
    spec = {"estilo": style_or_default(data.get("estilo")), "formato": format_or_default(data.get("formato")),
            **{key: opts[key] for key in CAMPOS_MODELO if key in opts}}
    return spec


def templates_of(user_id):
    from core import get_db
    rows = get_db().execute("SELECT id, nome, spec FROM card_templates WHERE user_id=? ORDER BY id", (user_id,)).fetchall()
    return [{"id": row["id"], "nome": row["nome"], "spec": json.loads(row["spec"])} for row in rows]


def template_query(spec):
    """Parâmetros de /cartao/<id> que aplicam o modelo (só o que difere do padrão)."""
    defaults = dict(OPCOES_PADRAO, estilo=PADRAO, formato=FORMATO_PADRAO)
    return {key: value for key, value in spec.items() if key in defaults and defaults[key] != value}


@bp.post("/cartao/modelos")
def save_template():
    """Guarda a escolha atual como modelo da conta (até MAX_MODELOS; o mais antigo sai para dar lugar)."""
    user = getattr(g, "user", None)
    if not user:
        return jsonify(ok=False, erro="entrar"), 401
    data = request.get_json(silent=True) or request.form
    nome = " ".join(str(data.get("nome") or "").split())[:30] or "Meu modelo"
    spec = template_spec(data)
    from core import get_db
    db = get_db()
    with db:
        db.execute("INSERT INTO card_templates(user_id, nome, spec, created) VALUES(?,?,?,?)",
                   (user["id"], nome, json.dumps(spec, sort_keys=True), int(time.time())))
        extra = db.execute("SELECT id FROM card_templates WHERE user_id=? ORDER BY id DESC LIMIT -1 OFFSET ?",
                           (user["id"], MAX_MODELOS)).fetchall()
        for row in extra:
            db.execute("DELETE FROM card_templates WHERE id=?", (row["id"],))
    if not request.is_json:
        verse_id = request.form.get("verso", type=int)
        ate = request.form.get("ate", type=int)                # o trecho não vai para o modelo, mas a pessoa volta a ele
        return redirect(url_for("cartao.page", verse_id=verse_id, ate=ate, **template_query(spec)) if verse_id
                        else url_for("journey.hoje"))
    return jsonify(ok=True, modelos=[dict(t, query=template_query(t["spec"])) for t in templates_of(user["id"])])


@bp.post("/cartao/modelos/<int:template_id>/apagar")
def delete_template(template_id):
    user = getattr(g, "user", None)
    if not user:
        abort(401)
    from core import get_db
    db = get_db()
    with db:
        db.execute("DELETE FROM card_templates WHERE id=? AND user_id=?", (template_id, user["id"]))
    if not request.is_json:
        return redirect(request.referrer or url_for("journey.hoje"))
    return jsonify(ok=True, modelos=[dict(t, query=template_query(t["spec"])) for t in templates_of(user["id"])])


# ───────────────────────── Funil ─────────────────────────
# O que a pessoa faz na página do cartão vira um evento em site_events (sem texto pessoal, sem IP), com as mesmas
# regras das visitas: não conta robô nem quem pede "Não rastrear". Abrir a página já é contado como visita (kind=view).
EVENTOS = {"dia": "card_daily", "fundo": "card_edit", "formato": "card_format", "texto": "card_text", "foto": "card_photo", "baixar": "card_download",
           "compartilhar": "card_share"}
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
    elif kind == "card_daily":
        detail = detail if detail in ("status", "papel") else "status"
    elif kind == "card_photo":
        detail = detail if detail in ("escolheu", "natural", "pb", "sepia", "site") else "escolheu"   # nunca a foto
    elif kind == "card_text":
        field, _, value = detail.partition(":")         # "letra:moderna", "tamanho:1", "cor:creme", "destaque:on"
        if field in ("destaque", "assinatura"):           # nunca guarda quais palavras nem o nome escrito
            detail = f"{field}:on"
        else:
            clean = options({field: value}) if field in OPCOES_PADRAO else None
            detail = f"{field}:{clean[field]}" if clean else "letra:" + LETRA_PADRAO
    elif kind == "card_share":
        detail = detail if detail in CANAIS else "folha"
    else:
        detail = ""
    user = getattr(g, "user", None)
    telemetry.record_event(kind, f"/cartao/{verse_id}", detail, user_id=user["id"] if user else None)
    return "", 204
