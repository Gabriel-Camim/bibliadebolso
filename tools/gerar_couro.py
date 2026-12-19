"""Gera static/couro.webp: textura de couro granulado que se repete sem emenda.

A imagem é só relevo em cinza (128 = neutro), misturada com soft-light sobre a
cor do couro, que vem do CSS, então a mesma textura serve para a capa preta nos três temas.
Uso: python tools/gerar_couro.py
"""
from pathlib import Path

import numpy as np
from PIL import Image

SIZE = 384          # px do ladrilho; o CSS mostra pela metade (nítido em tela 2x)
CELLS = 1500        # quantidade de grãos do couro
rng = np.random.default_rng(7)


def cellular(size, count):
    """Distâncias F1 e F2 até os grãos, com as bordas costuradas (repetível)."""
    pts = rng.random((count, 2)) * size
    tiles = np.concatenate([pts + [dx * size, dy * size] for dx in (-1, 0, 1) for dy in (-1, 0, 1)])
    y, x = np.mgrid[0:size, 0:size].astype(np.float32)
    f1 = np.full((size, size), np.inf, np.float32)
    f2 = np.full((size, size), np.inf, np.float32)
    for px, py in tiles:
        if not (-24 < px < size + 24 and -24 < py < size + 24):
            continue
        d = np.hypot(x - px, y - py)
        f2 = np.where(d < f1, f1, np.minimum(f2, d))
        f1 = np.minimum(f1, d)
    return f1, f2


def blur(a, sigma):
    """Desfoque gaussiano circular (mantém a repetição sem emenda)."""
    k = np.fft.fftfreq(a.shape[0])
    g = np.exp(-2 * (np.pi * sigma) ** 2 * (k[:, None] ** 2 + k[None, :] ** 2))
    return np.real(np.fft.ifft2(np.fft.fft2(a) * g))


def smooth_noise(size, scale):
    """Ruído suave repetível (soma de senos com fase aleatória)."""
    y, x = np.mgrid[0:size, 0:size] / size * 2 * np.pi
    out = np.zeros((size, size))
    for _ in range(14):
        kx, ky = rng.integers(1, scale, 2) * rng.choice([-1, 1], 2)
        out += np.sin(kx * x + ky * y + rng.random() * 6.28) / np.hypot(kx, ky)
    return out / np.abs(out).max()


f1, f2 = cellular(SIZE, CELLS)
crease = np.clip((f2 - f1) / 3.0, 0, 1)            # 0 no vinco entre grãos
height = np.sqrt(crease) * .7 + np.exp(-(f1 / 4.5) ** 2) * .3   # grão abaulado
height = blur(height, 1.1) + smooth_noise(SIZE, 9) * .12
height += blur(rng.normal(0, .05, height.shape), .6)        # poro fino

# Luz vinda do alto à esquerda, como no chaveiro.
gy, gx = np.gradient(height)
light = -(gx * -0.7 + gy * -0.7)
light = light / np.abs(light).max()
shade = light * .85 - blur((1 - crease) ** 4, .7) * .45

gray = np.clip(128 + shade * 70, 0, 255).astype(np.uint8)   # 128 = neutro no soft-light
out = Path(__file__).resolve().parent.parent / "static" / "couro.webp"
Image.fromarray(gray, "L").convert("RGB").save(out, "WEBP", quality=55, method=6)
print(out, out.stat().st_size, "bytes")
