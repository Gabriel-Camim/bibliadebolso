"""Fundos novos do cartão do versículo, desenhados por código (sem foto, sem licença de terceiros, sem custo).

Três grupos, que entram no mesmo campo "estilo" da receita (verse_card):
- os 4 fundos clássicos de verse_card.ESTILOS (pergaminho, sépia, floresta, noite);
- cores e degradês de CORES ("cor-vinho", "cor-mar"...), com as cores da paleta do site;
- famílias desenhadas de FAMILIAS, cada uma com VARIACOES versões ("colinas-3", "luzes-7"...). A mesma família e a
  mesma variação dão sempre a mesma imagem (semente fixa), então "Outra variação" não guarda arquivo novo.

A guarda de leitura (guard) mede o fundo atrás do versículo, da referência e do endereço, escolhe letra clara ou
escura e, quando precisa, põe um véu suave atrás do texto até tudo passar de 4,5:1 (WCAG AA). É o que deixa qualquer
fundo seguro para ler, inclusive os desenhados.

Os desenhos foram adaptados do protótipo do agente 2 (fundos.py da competição dos cartões), só com Pillow.
"""
import math
import random
import re

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageOps, ImageStat

VARIACOES = 12

# Paletas tiradas de static/site.css (dia, sépia, noite) e do verde do cabeçalho. Nenhum matiz novo.
PALETAS = {
    "oliveira": [(31, 58, 47), (46, 74, 58), (168, 116, 42), (236, 217, 169), (251, 243, 220)],
    "aurora": [(21, 31, 26), (43, 74, 60), (217, 180, 106), (196, 87, 26), (251, 243, 220)],
    "areia": [(240, 228, 200), (224, 208, 169), (143, 93, 26), (90, 64, 35), (251, 247, 236)],
    "noite": [(14, 20, 38), (36, 40, 72), (220, 184, 111), (120, 110, 160), (236, 228, 207)],
}

# Cores e degradês: (nome, topo, base). Os swatches da página usam as mesmas duas cores.
CORES = {
    "vinho": ("Vinho", (122, 46, 64), (72, 24, 38)),
    "azul": ("Azul noite", (36, 54, 92), (16, 24, 44)),
    "oliva": ("Oliva", (70, 104, 82), (34, 60, 48)),
    "areia": ("Areia", (247, 238, 218), (226, 210, 172)),
    "por-do-sol": ("Pôr do sol", (240, 190, 120), (122, 46, 64)),
    "mar": ("Mar", (70, 130, 150), (18, 42, 62)),
}

FAMILIAS = {
    "colinas": ("Colinas", ((36, 52, 64), (233, 176, 108))),
    "belem": ("Céu de Belém", ((14, 20, 38), (60, 52, 90))),
    "luz": ("Luz do alto", ((31, 58, 47), (236, 217, 169))),
    "aurora": ("Aurora", ((21, 31, 26), (196, 87, 26))),
    "luzes": ("Luzes", ((46, 74, 58), (217, 180, 106))),
    "papel": ("Papel antigo", ((251, 247, 236), (143, 93, 26))),
}

_DRAWN = re.compile(r"^(?P<familia>[a-z]+)-(?P<n>\d{1,2})$")
_ART = re.compile(r"^arte-(?P<id>\d{1,7})$")

LIGHT_INK = {"ink": (251, 247, 236), "muted": (236, 228, 207), "ref": (240, 214, 150), "accent": (232, 200, 130)}
DARK_INK = {"ink": (28, 34, 30), "muted": (52, 56, 48), "ref": (96, 62, 14), "accent": (123, 84, 25)}
TARGET = 4.5


def kind(slug):
    """("cor", nome) | ("desenho", (familia, n)) | ("arte", linha do acervo) | None para um slug desconhecido.
    Uma arte do acervo (card_art) só vale enquanto estiver aprovada."""
    slug = (slug or "").strip().lower()
    if slug.startswith("cor-") and slug[4:] in CORES:
        return "cor", slug[4:]
    art = _ART.match(slug)
    if art:
        import card_art
        row = card_art.approved_by_id(int(art["id"]))
        return ("arte", row) if row else None
    match = _DRAWN.match(slug)
    if match and match["familia"] in FAMILIAS and 1 <= int(match["n"]) <= VARIACOES:
        return "desenho", (match["familia"], int(match["n"]))
    return None


def name(slug):
    found = kind(slug)
    if found is None:
        return ""
    if found[0] == "cor":
        return CORES[found[1]][0]
    if found[0] == "arte":
        return found[1]["title"] or "Arte do acervo"
    familia, n = found[1]
    return f"{FAMILIAS[familia][0]} · variação {n}"


def is_photo_like(slug):
    """Desenhos têm grão e manchas: saem melhor (e muito menores) em JPEG. Cores lisas ficam em PNG."""
    found = kind(slug)
    return bool(found and found[0] in ("desenho", "arte"))


# ───────────────────────── Desenho ─────────────────────────

def _rng(seed):
    return random.Random(f"fundo-{seed}")


def _vertical(top, bottom, size):
    mask = Image.linear_gradient("L").resize(size)
    return Image.composite(Image.new("RGB", size, bottom), Image.new("RGB", size, top), mask)


def _grain(image, amount=10, seed=0):
    """Grão fino: tira o aspecto de "degradê de computador" e esconde faixas no JPEG. Semente fixa: mesma imagem."""
    # Ladrilho de 256 px feito com a semente (Image.effect_noise não aceita semente e mudaria a cada desenho).
    tile = Image.frombytes("L", (256, 256), random.Random(f"grao-{seed}").randbytes(256 * 256))
    tile = tile.filter(ImageFilter.GaussianBlur(.5)).point(lambda v: 128 + (v - 128) * amount // 64)
    noise = Image.new("L", image.size)
    for x in range(0, image.size[0], 256):
        for y in range(0, image.size[1], 256):
            noise.paste(tile, (x, y))
    return ImageChops.overlay(image, Image.merge("RGB", (noise, noise, noise)))


def _blob(size, cx, cy, radius):
    """Mancha redonda suave (máscara L) centrada em (cx, cy)."""
    g = Image.radial_gradient("L").point(lambda v: int((max(0, 255 - 2 * v) / 255) ** 1.6 * 255))
    g = g.resize((radius * 2, radius * 2), Image.BILINEAR)
    mask = Image.new("L", size, 0)
    mask.paste(g, (cx - radius, cy - radius))
    return mask


def _aurora(seed, size):
    rng, pal = _rng(seed), PALETAS["aurora"]
    img = _vertical(pal[0], pal[1], size)
    for _ in range(4):
        r = rng.randrange(size[0] // 3, int(size[0] / 1.4))
        mask = _blob(size, rng.randrange(size[0]), rng.randrange(size[1]), int(r))
        mask = mask.point(lambda v, a=rng.uniform(.35, .7): int(v * a))
        img = Image.composite(Image.new("RGB", size, rng.choice(pal[1:4])), img, mask)
    return _grain(img.filter(ImageFilter.GaussianBlur(30)), 8, seed)


def _luz(seed, size):
    """Raios de luz vindos do alto, como sol entre nuvens."""
    rng, pal = _rng(seed), PALETAS["oliveira"]
    img = _vertical(pal[1], pal[0], size)
    layer = Image.new("L", size, 0)
    d = ImageDraw.Draw(layer)
    ox, oy = rng.randrange(size[0] // 4, size[0] * 3 // 4), -size[1] // 5
    for _ in range(9):
        ang = math.radians(rng.uniform(55, 125))
        spread = math.radians(rng.uniform(2, 6))
        far = size[1] * 1.6
        p1 = (ox + far * math.cos(ang - spread), oy + far * math.sin(ang - spread))
        p2 = (ox + far * math.cos(ang + spread), oy + far * math.sin(ang + spread))
        d.polygon([(ox, oy), p1, p2], fill=rng.randrange(40, 90))
    layer = layer.filter(ImageFilter.GaussianBlur(18))
    fade = Image.linear_gradient("L").resize(size).point(lambda v: 255 - v)       # os raios somem para baixo
    layer = ImageChops.multiply(layer, fade)
    img = Image.composite(Image.new("RGB", size, pal[3]), img, layer)
    img = Image.composite(Image.new("RGB", size, pal[4]), img, _blob(size, ox, 0, size[0] // 2).point(lambda v: v // 3))
    return _grain(img, 7, seed)


def _hills(img, rng, size, far, near, start=.55):
    for i in range(5):
        t = i / 4
        color = tuple(round(a * (1 - t) + b * t) for a, b in zip(far, near))
        base = size[1] * (start + .1 * i)
        amp, f1, f2, ph = rng.uniform(30, 80), rng.uniform(1.2, 2.6), rng.uniform(4, 8), rng.uniform(0, 6.3)
        pts = [(x, base - amp * math.sin(x / size[0] * math.pi * f1 + ph) - amp * .3 * math.sin(x / size[0] * math.pi * f2))
               for x in range(0, size[0] + 20, 20)]
        layer = Image.new("L", size, 0)
        ImageDraw.Draw(layer).polygon(pts + [(size[0], size[1]), (0, size[1])], fill=255)
        layer = layer.filter(ImageFilter.GaussianBlur(max(0, 4 - i * .7)))
        img = Image.composite(Image.new("RGB", size, color), img, layer)
    return img


def _colinas(seed, size):
    """Paisagem simples: céu em degradê, sol e camadas de morros que clareiam com a distância."""
    rng = _rng(seed)
    img = _vertical((36, 52, 64), (233, 176, 108), size)
    sx, sy = rng.randrange(size[0] // 4, size[0] * 3 // 4), int(size[1] * rng.uniform(.42, .52))
    img = Image.composite(Image.new("RGB", size, (255, 226, 170)), img, _blob(size, sx, sy, size[0] // 2).point(lambda v: int(v * .8)))
    ImageDraw.Draw(img).ellipse((sx - 46, sy - 46, sx + 46, sy + 46), fill=(255, 238, 205))
    return _grain(_hills(img, rng, size, (196, 150, 112), (18, 34, 28)), 9, seed)


def _belem(seed, size):
    """Noite com estrelas, uma estrela maior com brilho e morros escuros."""
    rng, pal = _rng(seed), PALETAS["noite"]
    img = _vertical(pal[0], pal[1], size)
    stars = Image.new("L", size, 0)
    d = ImageDraw.Draw(stars)
    for _ in range(int(160 * size[1] / 1350)):
        x, y, r = rng.randrange(size[0]), rng.randrange(int(size[1] * .7)), rng.choice((1, 1, 1, 2, 2, 3))
        d.ellipse((x - r, y - r, x + r, y + r), fill=rng.randrange(80, 220))
    img = Image.composite(Image.new("RGB", size, (240, 232, 210)), img, stars.filter(ImageFilter.GaussianBlur(.6)))
    sx, sy = rng.randrange(size[0] // 4, size[0] * 3 // 4), int(size[1] * rng.uniform(.08, .16))
    img = Image.composite(Image.new("RGB", size, (250, 232, 180)), img, _blob(size, sx, sy, size[0] // 4).point(lambda v: int(v * .7)))
    d = ImageDraw.Draw(img)
    for dx, dy in ((0, 1), (1, 0)):                  # estrela de quatro pontas
        d.polygon([(sx - 60 * dx - 5 * dy, sy - 60 * dy - 5 * dx), (sx + 60 * dx - 5 * dy, sy + 60 * dy - 5 * dx),
                   (sx + 60 * dx + 5 * dy, sy + 60 * dy + 5 * dx), (sx - 60 * dx + 5 * dy, sy - 60 * dy + 5 * dx)], fill=(255, 246, 220))
    return _grain(_hills(img, rng, size, (52, 50, 80), (10, 12, 20), start=.72), 6, seed)


def _luzes(seed, size):
    """Luzes desfocadas, como velas ou luzes de Natal fora de foco."""
    rng, pal = _rng(seed), PALETAS["oliveira"]
    img = _vertical(pal[1], pal[0], size)
    for blur in (26, 12, 5):
        layer = Image.new("L", size, 0)
        d = ImageDraw.Draw(layer)
        for _ in range(14):
            r = rng.randrange(18, 90)
            x, y = rng.randrange(size[0]), rng.randrange(size[1])
            d.ellipse((x - r, y - r, x + r, y + r), fill=rng.randrange(50, 150))
        img = Image.composite(Image.new("RGB", size, rng.choice((pal[2], pal[3], pal[4]))), img,
                              layer.filter(ImageFilter.GaussianBlur(blur)))
    return _grain(img, 6, seed)


def _papel(seed, size):
    """Papel antigo: cor do pergaminho do site, grão, fibras e bordas mais escuras."""
    rng, pal = _rng(seed), PALETAS["areia"]
    img = _vertical(pal[4], pal[1], size)
    fibers = Image.new("L", size, 0)
    d = ImageDraw.Draw(fibers)
    for _ in range(int(900 * size[1] / 1350)):
        x, y = rng.randrange(size[0]), rng.randrange(size[1])
        a = rng.uniform(0, math.pi)
        ln = rng.randrange(6, 26)
        d.line((x, y, x + ln * math.cos(a), y + ln * math.sin(a)), fill=rng.randrange(20, 60))
    img = Image.composite(Image.new("RGB", size, pal[2]), img, fibers.filter(ImageFilter.GaussianBlur(.6)))
    vignette = ImageOps.invert(_blob(size, size[0] // 2, size[1] // 2, int(size[1] * .75))).point(lambda v: int(v * .45))
    img = Image.composite(Image.new("RGB", size, pal[3]), img, vignette)
    return _grain(img, 8, seed)


_DRAW = {"colinas": _colinas, "belem": _belem, "luz": _luz, "aurora": _aurora, "luzes": _luzes, "papel": _papel}


def background(slug, size):
    """Imagem RGB do fundo (cor ou desenho) no tamanho pedido."""
    found = kind(slug)
    if found is None:
        raise ValueError(slug)
    if found[0] == "cor":
        _, top, bottom = CORES[found[1]]
        return _vertical(top, bottom, size)
    if found[0] == "arte":
        return _art(found[1]["id"], size)
    familia, n = found[1]
    return _DRAW[familia](f"{familia}-{n}-{size[0]}x{size[1]}", size)


def _art(art_id, size):
    """A arte do acervo cobrindo o cartão inteiro (corte central, como uma foto de capa). O véu vem da guarda."""
    import card_art
    from io import BytesIO
    data = card_art.image_bytes(art_id)
    if not data:
        raise ValueError(f"arte-{art_id}")
    return ImageOps.fit(Image.open(BytesIO(data)).convert("RGB"), size, Image.LANCZOS, centering=(.5, .45))


# ───────────────────────── Guarda de leitura ─────────────────────────

def _lum(color):
    def channel(v):
        v /= 255
        return v / 12.92 if v <= .04045 else ((v + .055) / 1.055) ** 2.4
    r, g, b = color[:3]
    return .2126 * channel(r) + .7152 * channel(g) + .0722 * channel(b)


def contrast(a, b):
    high, low = sorted((_lum(a), _lum(b)), reverse=True)
    return (high + .05) / (low + .05)


def _worst(image, box, light):
    """Cor de fundo mais difícil atrás do texto: média +/- 1,5 desvio, nos dois sentidos que atrapalham a letra."""
    stat = ImageStat.Stat(image.crop(box))
    dev = sum(stat.stddev) / 3 * 1.5
    return tuple(max(0, min(255, int(m + (dev if light else -dev)))) for m in stat.mean)


def _veil_mask(size, boxes):
    """Máscara de véu (força total = 255): um painel de bordas bem suaves atrás de todo o texto, sem quina visível,
    e cheio dentro das caixas do texto."""
    left = min(b[0] for b in boxes.values())
    top = min(b[1] for b in boxes.values())
    right = max(b[2] for b in boxes.values())
    bottom = max(b[3] for b in boxes.values())
    pad = 80
    mask = Image.new("L", size, 0)
    ImageDraw.Draw(mask).rounded_rectangle((left - pad, top - pad, right + pad, bottom + pad), 120, fill=255)
    mask = mask.filter(ImageFilter.GaussianBlur(50))
    inner = Image.new("L", size, 0)
    for box in boxes.values():
        ImageDraw.Draw(inner).rounded_rectangle((box[0] - 24, box[1] - 24, box[2] + 24, box[3] + 24), 30, fill=255)
    return ImageChops.lighter(mask, inner.filter(ImageFilter.GaussianBlur(16)))


def _passes(image, boxes, colors, light):
    return all(contrast(colors[key], _worst(image, box, light)) >= TARGET for key, box in boxes.items())


def guard(image, boxes, ink=None):
    """Escolhe letra clara ou escura e põe um véu suave atrás do texto até tudo passar de 4,5:1.

    boxes: {"ink": caixa do versículo, "ref": caixa da referência, "muted": caixa do endereço}.
    Devolve (imagem, cores {"ink","muted","ref","accent"}, véu aplicado de 0 a 0,85). Mede o resultado de verdade
    (com o véu já aplicado), não uma estimativa."""
    stat = ImageStat.Stat(image.crop(boxes["ink"]))
    mean, dev = tuple(int(m) for m in stat.mean), sum(stat.stddev) / 3
    if ink is not None:
        # Cor escolhida pela pessoa (aba Texto): o resto acompanha o lado dela, e o véu entra se precisar.
        light = _lum(ink) > .4
        colors = dict(LIGHT_INK if light else DARK_INK, ink=tuple(ink))
        options = (light,)
    else:
        # Letra escura só num fundo claro e calmo (papel, areia); senão letra clara com véu escuro, que fica natural.
        light = not (_lum(mean) > .42 and dev < 30)
        options = (light, not light)
    # Se a letra preferida ou a outra já passam sem véu, nada a fazer (num degradê de cor, por exemplo).
    for option in options:
        candidate = dict(LIGHT_INK if option else DARK_INK, **({"ink": tuple(ink)} if ink is not None else {}))
        if _passes(image, boxes, candidate, option):
            return image, candidate, 0.0
    colors = dict(LIGHT_INK if light else DARK_INK, **({"ink": tuple(ink)} if ink is not None else {}))
    veil = Image.new("RGB", image.size, (0, 0, 0) if light else (255, 255, 255))
    full = _veil_mask(image.size, boxes)
    amount, result = 0.0, image
    while amount < .85:
        amount = round(amount + .05, 2)
        result = Image.composite(veil, image, full.point(lambda v, a=amount: int(v * a)))
        if _passes(result, boxes, colors, light):
            break
    return result, colors, amount
