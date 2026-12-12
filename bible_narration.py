"""Narração da Bíblia: texto falado de cada capítulo, divisão em pedaços e tempos de cada versículo.

É usado pelo gerador (tools/gerar_biblia_audio.py, que roda no PC) e pelo site (player do leitor).
Nada aqui fala com a ElevenLabs; só prepara o texto e lê o resultado.
"""
import json
import os
import re
from pathlib import Path

from corpus import BOOKS, _connect
from voice import speakable

BITRATE = 32_000                       # mp3_44100_32: taxa constante, então bytes → segundos é exato
MAX_CHUNK = 4500                       # abaixo do limite de 5.000 caracteres por pedido dos modelos mais exigentes
SINGLE_CHAPTER = {"OBA", "PHM", "2JN", "3JN", "JUD", "PS2", "MAN"}
_CODES = list(BOOKS)
CANON = _CODES[:39] + _CODES[_CODES.index("MAT"):]     # os 66 livros; fora ficam os deuterocanônicos
PILOT = [("JHN", 1), ("PSA", 23), ("GEN", 1), ("PSA", 117), ("JUD", 1), ("1CO", 13)]


def heading(book, chapter):
    """Frase falada antes do capítulo: “Primeira Coríntios, capítulo 13.” ou “Salmo 23.”"""
    if book == "PSA":
        return f"Salmo {chapter}."
    name = speakable(BOOKS[book])
    return f"{name}." if book in SINGLE_CHAPTER else f"{name}, capítulo {chapter}."


def chapter_verses(book, chapter, db=None):
    """[(versículo inicial, texto falado)] sem os versículos vazios."""
    db = db or _connect()
    rows = db.execute("SELECT start_verse, text FROM verses WHERE book_code=? AND chapter=? ORDER BY start_verse, id",
                      (book, chapter)).fetchall()
    return [(r["start_verse"], speakable(r["text"])) for r in rows if (r["text"] or "").strip()]


def all_chapters(books=None, db=None):
    """[(livro, capítulo)] na ordem do corpus, limitado a `books` quando informado."""
    db = db or _connect()
    wanted = set(books) if books else None
    out = []
    order = {code: i for i, code in enumerate(BOOKS)}
    for r in db.execute("SELECT DISTINCT book_code, chapter FROM verses"):
        if wanted is None or r["book_code"] in wanted:
            out.append((r["book_code"], r["chapter"]))
    return sorted(out, key=lambda x: (order.get(x[0], 999), x[1]))


def build_chunks(book, chapter, verses, limit=MAX_CHUNK):
    """Divide o capítulo em pedaços de até `limit` caracteres, sempre entre versículos.

    Cada pedaço é {"text", "marks": [(versículo, posição do primeiro caractere no texto)]}.
    O título entra no primeiro pedaço com a marca 0 (introdução)."""
    chunks, text, marks = [], "", []

    def flush():
        nonlocal text, marks
        if text:
            chunks.append({"text": text, "marks": marks})
        text, marks = "", []

    head = heading(book, chapter)
    text, marks = head, [(0, 0)]
    for number, body in verses:
        piece = body.strip()
        extra = (1 if text else 0) + len(piece)
        if text and len(text) + extra > limit:
            flush()
        if text:
            text += " "
        marks.append((number, len(text)))
        text += piece
        while len(text) > limit:           # versículo maior que o limite (não existe no corpus, mas não custa proteger)
            cut = text.rfind(". ", 0, limit) + 1 or limit
            chunks.append({"text": text[:cut], "marks": marks})
            text, marks = text[cut:].lstrip(), []
    flush()
    return chunks


def count_chars(chapters, db=None, limit=MAX_CHUNK):
    db = db or _connect()
    return sum(len(c["text"]) for book, chapter in chapters
               for c in build_chunks(book, chapter, chapter_verses(book, chapter, db), limit))


def mp3_seconds(data):
    return len(data) * 8 / BITRATE


def timings_from_alignment(marks, alignment, offset=0.0):
    """Tempo (s) em que começa cada versículo do pedaço, a partir do alinhamento caractere a caractere."""
    starts = (alignment or {}).get("character_start_times_seconds") or []
    out = []
    for number, position in marks:
        i = min(position, len(starts) - 1)
        while i < len(starts) - 1 and (alignment["characters"][i] or " ").isspace():
            i += 1
        out.append([number, round(offset + (starts[i] if starts else 0.0), 2)])
    return out


def timings_estimated(marks, text, total_seconds, offset=0.0):
    """Sem alinhamento: reparte a duração pelo tamanho do texto (aproximado)."""
    size = max(1, len(text))
    return [[number, round(offset + total_seconds * position / size, 2)] for number, position in marks]


def write_chapter(folder, book, chapter, audio, timings, estimated=False):
    """Grava mp3 e json de forma atômica (um arquivo pela metade nunca fica no lugar do bom)."""
    path = Path(folder) / book
    path.mkdir(parents=True, exist_ok=True)
    stem = f"{chapter:03d}"
    meta = {"d": round(mp3_seconds(audio), 2), "v": timings}
    if estimated:
        meta["est"] = 1
    mp3, js = path / f"{stem}.mp3", path / f"{stem}.json"
    (path / f"{stem}.mp3.tmp").write_bytes(audio)
    (path / f"{stem}.json.tmp").write_text(json.dumps(meta, separators=(",", ":")), encoding="utf-8")
    (path / f"{stem}.json.tmp").replace(js)
    (path / f"{stem}.mp3.tmp").replace(mp3)      # o mp3 por último: ele é o que marca “capítulo pronto”
    return meta


def chapter_done(folder, book, chapter):
    base = Path(folder) / book / f"{chapter:03d}"
    return base.with_suffix(".mp3").exists() and base.with_suffix(".json").exists()


def build_index(folder):
    """index.json: {livro: {capítulo: duração em segundos}} do que já foi gerado."""
    folder = Path(folder)
    index = {}
    for js in sorted(folder.glob("*/*.json")):
        try:
            index.setdefault(js.parent.name, {})[str(int(js.stem))] = json.loads(js.read_text(encoding="utf-8"))["d"]
        except (ValueError, KeyError):
            continue
    (folder / "index.json").write_text(json.dumps(index, separators=(",", ":")), encoding="utf-8")
    return index


def available(path_or_dict, book, chapter):
    index = path_or_dict
    return bool(index.get(book, {}).get(str(chapter)))


def clean_slug(value):
    return re.sub(r"[^A-Za-z0-9]", "", value or "")


def audio_dir():
    """Pasta com a narração gerada, para testar localmente ou servir de um disco da Render."""
    from flask import current_app
    configured = current_app.config.get("BIBLE_AUDIO_DIR") or os.getenv("BIBLE_AUDIO_DIR")
    return Path(configured) if configured else Path(current_app.instance_path) / "biblia-audio"


def base_url():
    """Onde o navegador busca os áudios: BIBLE_AUDIO_BASE_URL (CDN/R2) ou a pasta local. Vazio = sem narrador."""
    from flask import current_app
    remote = (current_app.config.get("BIBLE_AUDIO_BASE_URL") or os.getenv("BIBLE_AUDIO_BASE_URL") or "").strip().rstrip("/")
    if remote.startswith("https://") or remote.startswith("http://127.0.0.1"):
        return remote
    return "/biblia/audio" if (audio_dir() / "index.json").exists() else ""
