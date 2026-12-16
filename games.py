"""Jogos de Praticar: Complete o versículo, Ordem dos livros, Linha do tempo e Quem disse?

As rodadas são sorteadas no servidor a cada partida (texto sempre do acervo). O placar vem do navegador,
então só vale como incentivo: a pontuação diária é dada uma vez por jogo."""
import random
import re

from flask import Blueprint, abort, jsonify, render_template, request

import corpus
import daily_verses
import journey
from accounts import current_user, login_required
from games_content import SPEAKERS, TIMELINE

bp = Blueprint("games", __name__)
ROUNDS = 5
NEEDED = 3
GAMES = {
    "complete": ("Complete o versículo", "Uma palavra sumiu. Escolha a que completa.", "target"),
    "livros": ("Ordem dos livros", "Coloque cinco livros na ordem em que aparecem na Bíblia.", "book"),
    "linha": ("Linha do tempo", "Do mais antigo ao mais recente: ordene cinco acontecimentos.", "route"),
    "quem": ("Quem disse?", "Uma fala da Bíblia. Quem a pronunciou?", "chat"),
}
WORD = re.compile(r"[A-Za-zÀ-ÿ]{5,}")


def _short_verses(count):
    refs = list(daily_verses.daily_refs())
    random.shuffle(refs)
    found = []
    for book, chapter, verse in refs:
        row = journey.verse_by_reference(book, chapter, verse)
        if row and row["text"] and 40 <= len(row["text"]) <= 170:
            found.append(row)
            if len(found) == count:
                break
    return found


def complete_rounds():
    verses = _short_verses(ROUNDS + 4)
    pool = [w for v in verses for w in WORD.findall(v["text"])]
    rounds = []
    for verse in verses[:ROUNDS]:
        words = [m for m in WORD.finditer(verse["text"])]
        if len(words) < 2:
            continue
        # Evita a primeira palavra (maiúscula denuncia) e nomes próprios no meio da frase.
        candidates = [m for m in words[1:] if not m.group().isupper() and m.group()[0].islower()] or words[1:]
        pick = random.choice(candidates)
        answer = pick.group()
        near = [w for w in pool if w.lower() != answer.lower() and abs(len(w) - len(answer)) <= 2 and w[0].islower() == answer[0].islower()]
        random.shuffle(near)
        options = []
        for w in near:
            if w.lower() not in {o.lower() for o in options}:
                options.append(w)
            if len(options) == 3:
                break
        if len(options) < 3:
            continue
        options.append(answer)
        random.shuffle(options)
        rounds.append({"ref": verse["reference"], "before": verse["text"][:pick.start()], "after": verse["text"][pick.end():],
                       "options": options, "answer": answer})
    return rounds


def book_rounds():
    out = []
    for _ in range(ROUNDS):
        picks = sorted(random.sample(range(len(journey.CANON)), 5))
        items = [{"name": corpus.BOOKS[journey.CANON[i]], "rank": i} for i in picks]
        random.shuffle(items)
        out.append({"items": items, "note": ""})
    return out


def timeline_rounds():
    out = []
    for _ in range(ROUNDS):
        picks = sorted(random.sample(TIMELINE, 5))
        items = [{"name": name, "rank": rank, "ref": ref} for rank, name, ref in picks]
        random.shuffle(items)
        out.append({"items": items})
    return out


def who_rounds():
    pool = [s[3] for s in SPEAKERS]
    rounds = []
    for book, chapter, verse, speaker in random.sample(SPEAKERS, ROUNDS):
        row = journey.verse_by_reference(book, chapter, verse)
        if not row or not row["text"]:
            continue
        text = row["text"]
        # Só as palavras entre aspas, para não entregar o nome de quem fala na narração.
        quote = text.split("“", 1)[1] if "“" in text else text
        quote = quote.rstrip("”").strip()
        others = random.sample([n for n in pool if n != speaker], 3)
        options = others + [speaker]
        random.shuffle(options)
        rounds.append({"ref": row["reference"], "quote": quote, "options": options, "answer": speaker})
    return rounds


BUILDERS = {"complete": complete_rounds, "livros": book_rounds, "linha": timeline_rounds, "quem": who_rounds}


@bp.get("/praticar/jogos")
def hub():
    return render_template("jogos.html", games=GAMES, needed=NEEDED, rounds=ROUNDS)


@bp.get("/praticar/jogos/<slug>")
def play(slug):
    if slug not in GAMES:
        abort(404)
    title, blurb, icon_name = GAMES[slug]
    return render_template("jogo.html", slug=slug, title=title, blurb=blurb, rounds=ROUNDS, needed=NEEDED,
                           guest=current_user() is None)


@bp.get("/api/jogos/<slug>")
def rounds(slug):
    if slug not in BUILDERS:
        abort(404)
    data = BUILDERS[slug]()
    response = jsonify(rounds=data, needed=NEEDED)
    response.headers["Cache-Control"] = "no-store"
    return response


@bp.post("/api/jogos/<slug>/fim")
@login_required
def finish(slug):
    if slug not in GAMES:
        abort(404)
    payload = request.get_json(silent=True) or {}
    try:
        score = int(payload.get("score"))
    except (TypeError, ValueError):
        abort(400)
    if not 0 <= score <= ROUNDS:
        abort(400)
    first = score >= NEEDED and journey.award("game", slug, detail=str(score))
    return jsonify(ok=True, xp=journey.XP["game"] if first else 0, needed=NEEDED)
