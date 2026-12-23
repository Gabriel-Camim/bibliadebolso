"""Portão dos desenhos com o Pillow: no máximo poucos ao mesmo tempo, e a memória volta ao sistema depois de cada um.

O servidor tem 512 MB e atende com 16 threads. Cada cartão desenhado cria várias imagens grandes de uma vez
(um status 1080 × 1920 em RGB tem 6 MB, e a guarda de leitura cria uma cópia a cada passo do véu). Com 16 desenhos
juntos (robôs abrindo variações do gerador, por exemplo), o pico passava de 512 MB e a Render reiniciava o site
(22/12/2026). Aqui:
  - no máximo RENDER_SLOTS desenhos ao mesmo tempo (CARD_RENDERS na Render, padrão 2); os outros esperam a vez;
  - menos áreas de memória por thread no glibc (M_ARENA_MAX) e malloc_trim depois de cada desenho, para a memória
    liberada pelo Python voltar ao sistema em vez de ficar presa.
"""
import contextlib
import ctypes
import ctypes.util
import os
import threading

RENDER_SLOTS = max(1, int(os.getenv("CARD_RENDERS") or 2))
WAIT_SECONDS = 45            # a Cloudflare espera 100 s; depois disso, melhor responder 503 do que segurar a thread
_slots = threading.BoundedSemaphore(RENDER_SLOTS)
_libc = None
_inside = threading.local()      # um desenho que chama outro (fundo dentro do cartão) não pede a vez duas vezes


class Busy(Exception):
    """Fila dos desenhos cheia por tempo demais."""


def _glibc():
    global _libc
    if _libc is None:
        try:
            name = ctypes.util.find_library("c")
            lib = ctypes.CDLL(name) if name else None
            _libc = lib if lib is not None and hasattr(lib, "malloc_trim") else False
        except OSError:
            _libc = False
    return _libc or None


def tune():
    """Chamado uma vez na subida: até 2 áreas de memória do malloc (o padrão do glibc é 8 por núcleo)."""
    lib = _glibc()
    if lib is not None and hasattr(lib, "mallopt"):
        try:
            lib.mallopt(-8, 2)          # M_ARENA_MAX
        except Exception:
            pass


def trim():
    lib = _glibc()
    if lib is not None:
        try:
            lib.malloc_trim(0)
        except Exception:
            pass


@contextlib.contextmanager
def heavy():
    """Use em volta de todo desenho grande com o Pillow."""
    if getattr(_inside, "depth", 0):
        _inside.depth += 1
        try:
            yield
        finally:
            _inside.depth -= 1
        return
    if not _slots.acquire(timeout=WAIT_SECONDS):
        raise Busy()
    _inside.depth = 1
    try:
        yield
    finally:
        _inside.depth = 0
        _slots.release()
        trim()
