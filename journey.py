"""Jornada: hábito diário, quiz, humores, memorização e conquistas.

Tudo aqui é aditivo. Visitantes usam o quiz, os humores e o versículo do dia
sem conta. Quem entra ganha sequência, pontos, conquistas e um baralho de
memorização que acompanha a pessoa entre aparelhos.

Um evento registra "o que a pessoa fez em qual dia". A chave (usuário, dia,
tipo, referência) torna cada ação idempotente: repetir um clique, abrir duas
abas ou reenviar um formulário nunca soma pontos duas vezes.
"""
import random
import re
import time
from contextlib import closing
from datetime import date, datetime, timedelta, timezone

from flask import Blueprint, abort, current_app, g, jsonify, redirect, render_template, request, url_for

import corpus
import verse_quality
from accounts import current_user, login_required
from core import get_db, query_many, write_one
from journey_content import BADGES, COLLECTIONS, SECRET_BADGES, FAMOUS, LEVELS, MOOD_BY_SLUG, MOODS, PRAYERS, QUIZ_BOOKS

bp = Blueprint("journey", __name__)
BRASILIA = timezone(timedelta(hours=-3))
# Intervalos de revisão, em dias, para cada caixa do baralho (método de Leitner).
INTERVALS = (1, 2, 4, 8, 16, 32, 64)
XP = {"verse_read": 10, "plan_day": 15, "mood": 5, "memo_add": 5, "memo_review": 5, "quests": 15, "nfc": 5, "trail_done": 30, "memo_game": 5, "game": 5, "oracao_grupo": 2, "momento_dia": 10}
# Os 66 livros canônicos usados nas perguntas "de que livro é este versículo?".
CANON = ("GEN EXO LEV NUM DEU JOS JDG RUT 1SA 2SA 1KI 2KI 1CH 2CH EZR NEH EST JOB PSA PRO ECC SNG ISA JER LAM "
         "EZK DAN HOS JOL AMO OBA JON MIC NAM HAB ZEP HAG ZEC MAL MAT MRK LUK JHN ACT ROM 1CO 2CO GAL EPH "
         "PHP COL 1TH 2TH 1TI 2TI TIT PHM HEB JAS 1PE 2PE 1JN 2JN 3JN JUD REV").split()
EVENTS_DDL = """
    CREATE TABLE IF NOT EXISTS journey_events (
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        day TEXT NOT NULL,
        kind TEXT NOT NULL,
        ref TEXT NOT NULL DEFAULT '',
        xp INTEGER NOT NULL DEFAULT 0,
        detail TEXT NOT NULL DEFAULT '',
        PRIMARY KEY (user_id, day, kind, ref)
    );
    CREATE TABLE IF NOT EXISTS memo_cards (
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        verse_id INTEGER NOT NULL,
        box INTEGER NOT NULL DEFAULT 0,
        due_day TEXT NOT NULL,
        reviews INTEGER NOT NULL DEFAULT 0,
        added_day TEXT NOT NULL,
        PRIMARY KEY (user_id, verse_id)
    );
    CREATE INDEX IF NOT EXISTS memo_due ON memo_cards(user_id, due_day);
"""


def init_journey(db):
    """Inicialização aditiva. Excluir a conta apaga eventos e cartões em cascata."""
    db.executescript(EVENTS_DDL)


def today():
    """Dia civil de Brasília. Os testes substituem esta função para simular dias."""
    return datetime.now(BRASILIA).date()


# ───────────────────────── Conteúdo diário (igual para todos) ─────────────────────────

def daily_verse(day=None):
    """Mesmo versículo para todos no mesmo dia, sem guardar nada."""
    day = day or today()
    # Embaralhamos a lista por ciclo de 100+ dias para que a ordem não seja previsível,
    # mas ninguém veja a mesma passagem duas vezes antes de percorrer todas.
    import daily_verses
    refs = daily_verses.daily_refs()
    cycle, position = divmod(day.toordinal(), len(refs))
    order = list(range(len(refs)))
    random.Random(f"ciclo-{cycle}").shuffle(order)
    return verse_quality.present(verse_by_reference(*refs[order[position]]))


def daily_prayer(day=None):
    day = day or today()
    weekday, title, text = PRAYERS[day.weekday()]
    return {"weekday": weekday, "title": title, "text": text}


def verse_by_reference(book, chapter, verse):
    with closing(corpus._connect()) as db:
        row = db.execute(f"""SELECT {corpus.FIELDS} FROM verses WHERE book_code=? AND chapter=?
            AND start_verse<=? AND end_verse>=? AND text<>'' ORDER BY start_verse LIMIT 1""",
                         (book, chapter, verse, verse)).fetchone()
        return corpus._public(row)


WORD = re.compile(r"[A-Za-zÀ-ÿ]{6,}")
# Palavras de ligação não servem de lacuna: várias delas caberiam na frase.
FUNCTION_WORDS = set("""porque quando então ainda também depois sobre entre contra desde mesmo muito todos todas
nossa nosso vocês pelos pelas dentro durante enquanto embora assim aquele aquela aquilo ninguém nenhum nenhuma
somente apenas ficou fizeram disse disseram estava estavam""".split())


def daily_quiz(day=None):
    """Cinco perguntas determinadas pela data. O servidor guarda as respostas certas."""
    day = day or today()
    rng = random.Random(f"quiz-{day.isoformat()}")
    refs = rng.sample(FAMOUS, 20)
    verses = [v for ref in refs if (v := verse_by_reference(*ref)) and v["book_code"] in CANON]
    # Banco de palavras para os erros, tirado de outras passagens do mesmo conjunto.
    bank = sorted({w.lower() for v in verses for w in WORD.findall(v["text"]) if w.lower() not in FUNCTION_WORDS})
    questions = []
    for verse in verses:
        if len(questions) == 5:
            break
        if len(questions) % 2 == 0:  # perguntas 1, 3 e 5: completar a palavra
            words = [w for w in WORD.findall(verse["text"])
                     if w.lower() not in FUNCTION_WORDS and verse["text"].find(w) > 6]
            if not words:
                continue
            answer = rng.choice(words)
            present = {w.lower() for w in WORD.findall(verse["text"])}
            near = [w for w in bank if w not in present and abs(len(w) - len(answer)) <= 2]
            if len(near) < 3:
                continue
            wrong = rng.sample(near, 3)
            if answer.isupper():
                wrong = [w.upper() for w in wrong]
            elif answer[0].isupper():
                wrong = [w.capitalize() for w in wrong]
            options = [answer] + wrong
            rng.shuffle(options)
            questions.append({"kind": "lacuna", "prompt": "Que palavra completa o versículo?",
                              "text": verse["text"].replace(answer, "_____", 1), "options": options,
                              "answer": answer, "verse": verse})
        else:  # perguntas 2 e 4: de que livro é o versículo
            others = rng.sample([c for c in QUIZ_BOOKS if c != verse["book_code"]], 3)
            options = [corpus.BOOKS[c] for c in [verse["book_code"]] + others]
            rng.shuffle(options)
            questions.append({"kind": "livro", "prompt": "De que livro é este versículo?",
                              "text": verse["text"], "options": options,
                              "answer": corpus.BOOKS[verse["book_code"]], "verse": verse})
    return questions


# ───────────────────────── Eventos, sequência e pontos ─────────────────────────

def award(kind, ref="", xp=None, detail=""):
    """Registra uma ação do dia uma única vez. Devolve True se esta chamada pontuou."""
    user = current_user()
    if user is None or user["disabled"]:
        return False
    points = XP.get(kind, 0) if xp is None else xp
    cursor = write_one("""INSERT INTO journey_events(user_id, day, kind, ref, xp, detail) VALUES(?,?,?,?,?,?)
                          ON CONFLICT(user_id, day, kind, ref) DO NOTHING""",
                       (user["id"], today().isoformat(), kind, str(ref), points, detail))
    created = bool(getattr(cursor, "rowcount", 1))
    g.pop("_journey", None)
    forget_summary(user["id"])
    if created and kind in {"verse_read", "quiz", "memo_add", "memo_review", "memo_game"}:
        _maybe_complete_quests(user["id"])
    return created


def _quest_state(user_id, day):
    kinds = {row[0] for row in get_db().execute(
        "SELECT DISTINCT kind FROM journey_events WHERE user_id=? AND day=?", (user_id, day.isoformat()))}
    return {"read": "verse_read" in kinds, "quiz": "quiz" in kinds,
            "memo": bool(kinds & {"memo_add", "memo_review", "memo_game"}), "bonus": "quests" in kinds}


def _maybe_complete_quests(user_id):
    state = _quest_state(user_id, today())
    if state["read"] and state["quiz"] and state["memo"] and not state["bonus"]:
        write_one("""INSERT INTO journey_events(user_id, day, kind, ref, xp) VALUES(?,?,?,?,?)
                     ON CONFLICT(user_id, day, kind, ref) DO NOTHING""",
                  (user_id, today().isoformat(), "quests", "", XP["quests"]))
        forget_summary(user_id)


def _week(day):
    year, week, _ = day.isocalendar()
    return year, week


def _streaks(days):
    """Sequência atual e a melhor de todas, com um dia de graça por semana.

    Pular exatamente um dia não quebra a sequência, desde que aquela semana (segunda a domingo)
    ainda não tenha usado o seu dia de graça. O dia pulado não soma pontos nem dias à contagem."""
    parsed = sorted({date.fromisoformat(d) for d in days})
    best = run = 0
    used = set()
    previous = None
    for d in parsed:
        gap = (d - previous).days if previous else 0
        if previous and gap == 1:
            run += 1
        elif previous and gap == 2 and _week(previous + timedelta(days=1)) not in used:
            used.add(_week(previous + timedelta(days=1)))
            run += 1
        else:
            run, used = 1, set()
        best = max(best, run)
        previous = d
    if previous is None:
        return 0, 0
    behind = (today() - previous).days
    alive = behind <= 1 or (behind == 2 and _week(previous + timedelta(days=1)) not in used)
    return (run if alive else 0), best


def level_for(xp):
    index = max(i for i, (floor, _) in enumerate(LEVELS) if xp >= floor)
    floor, name = LEVELS[index]
    nxt = LEVELS[index + 1] if index + 1 < len(LEVELS) else None
    progress = 100 if nxt is None else round(100 * (xp - floor) / (nxt[0] - floor))
    return {"index": index + 1, "name": name, "next_name": nxt[1] if nxt else None,
            "next_at": nxt[0] if nxt else None, "progress": progress}


# O resumo da jornada aparece no cabeçalho de TODA página. Guardamos por 30 s e apagamos a cada gravação nossa.
_summary_cache = {}


def forget_summary(user_id):
    _summary_cache.pop(user_id, None)


def summary():
    """Resumo barato do perfil. Uma consulta de eventos por requisição."""
    user = current_user()
    if user is None:
        return None
    if "_journey" in g:
        return g._journey
    cached = _summary_cache.get(user["id"])
    if cached and cached[0] > time.monotonic() and cached[2] == today().isoformat() and not current_app.config.get("TESTING"):
        g._journey = cached[1]
        return g._journey
    # Eventos e cartões em UMA ida ao banco remoto.
    event_rows, card_rows = query_many(get_db(), [
        ("SELECT day, kind, ref, xp, detail FROM journey_events WHERE user_id=?", (user["id"],)),
        ("SELECT count(*), coalesce(sum(box>=5),0) FROM memo_cards WHERE user_id=?", (user["id"],))])
    rows = event_rows.fetchall()
    days = {r[0] for r in rows}
    xp = sum(r[3] for r in rows)
    current, best = _streaks(days)
    todays = today().isoformat()
    stats = {"days": len(days), "best_streak": best,
             "verses_read": sum(r[1] == "verse_read" for r in rows),
             "plan_days": sum(r[1] == "plan_day" for r in rows),
             "trails_done": sum(r[1] == "trail_done" for r in rows),
             "quizzes": sum(r[1] == "quiz" for r in rows),
             "perfect_quizzes": sum(r[1] == "quiz" and r[4].count("🟩") == 5 for r in rows),
             "moods": len({r[2] for r in rows if r[1] == "mood"})}
    cards = card_rows.fetchone()
    stats["cards"], stats["mastered"] = cards[0], cards[1]
    g._journey = {"streak": current, "best": best, "xp": xp, "level": level_for(xp), "stats": stats,
                  "done_today": todays in days, "days": days, "events": rows}
    _summary_cache[user["id"]] = (time.monotonic() + 30.0, g._journey, todays)
    return g._journey


def badges(stats):
    return [{"slug": s, "title": t, "text": d, "emoji": e, "have": stats.get(key, 0) >= need,
             "progress": min(stats.get(key, 0), need), "need": need, "secret": s in SECRET_SLUGS}
            for s, t, d, e, key, need in BADGES + SECRET_BADGES]


SECRET_SLUGS = {row[0] for row in SECRET_BADGES}


def collections(all_badges):
    """Agrupa as conquistas por coleção. Conquistas escondidas só mostram o nome depois de conquistadas."""
    by_slug = {b["slug"]: b for b in all_badges}
    out = []
    for name, slugs in COLLECTIONS:
        items = [by_slug[s] for s in slugs if s in by_slug]
        out.append({"name": name, "badges": items, "have": sum(b["have"] for b in items)})
    return out


def books_touched(user_id):
    """Livros em que a pessoa anotou, favoritou ou estudou numa trilha (uma só visita ao banco para os dois primeiros)."""
    import corpus
    db = get_db()
    note_rows, trail_rows, fav_rows = query_many(db, [
        ("SELECT DISTINCT book FROM bible_notes WHERE user_id=?", (user_id,)),
        ("SELECT DISTINCT reading_key FROM reading_plan_days WHERE user_id=?", (user_id,)),
        ("SELECT verse_id FROM library_favorites WHERE user_id=? LIMIT 400", (user_id,))])
    found = {r[0] for r in note_rows.fetchall()}
    found |= {r[0].split("-")[0] for r in trail_rows.fetchall()}
    ids = [r[0] for r in fav_rows.fetchall()]
    if ids:
        from contextlib import closing
        with closing(corpus._connect()) as cdb:
            for i in range(0, len(ids), 200):
                chunk = ids[i:i + 200]
                found |= {r[0] for r in cdb.execute(
                    "SELECT DISTINCT book_code FROM verses WHERE id IN (%s)" % ",".join("?" * len(chunk)), chunk)}
    return {code for code in found if code in CANON}


def heatmap(days, weeks=14):
    """Grade de semanas (domingo a sábado) terminando na semana atual."""
    end = today()
    start = end - timedelta(days=(end.weekday() + 1) % 7) - timedelta(weeks=weeks - 1)
    grid = []
    for w in range(weeks):
        column = []
        for d in range(7):
            cell = start + timedelta(weeks=w, days=d)
            column.append({"date": cell.isoformat(), "on": cell.isoformat() in days, "future": cell > end})
        grid.append(column)
    return grid


@bp.app_context_processor
def journey_context():
    """O cabeçalho mostra a sequência só para quem está autenticado."""
    return {"journey_chip": summary}


# ───────────────────────── Memorização ─────────────────────────

def _due_cards(user_id, limit=10):
    rows = get_db().execute("""SELECT verse_id, box, due_day, reviews FROM memo_cards
                               WHERE user_id=? AND due_day<=? ORDER BY due_day, box LIMIT ?""",
                            (user_id, today().isoformat(), limit)).fetchall()
    cards = []
    for verse_id, box, due, reviews in rows:
        verse = corpus.verse_by_id(verse_id)
        if verse:
            cards.append({"id": verse_id, "box": box, "reference": verse["reference"], "text": verse["text"]})
    return cards


STARTER_IDS_BY_REF = (("JHN", 3, 16), ("PSA", 23, 1), ("PHP", 4, 13))


def next_due_text(user_id):
    row = get_db().execute("SELECT min(due_day) FROM memo_cards WHERE user_id=? AND due_day>?",
                           (user_id, today().isoformat())).fetchone()
    if not row or not row[0]:
        return None
    days = (date.fromisoformat(row[0]) - today()).days
    return "amanhã" if days == 1 else f"em {days} dias"


# ───────────────────────── Páginas ─────────────────────────

@bp.get("/hoje")
def hoje():
    verse = daily_verse()
    user = current_user()
    state = {"read": False, "quiz": False, "memo": False, "bonus": False}
    due = 0
    total_cards = 0
    if user:
        kinds_rows, card_rows = query_many(get_db(), [
            ("SELECT DISTINCT kind FROM journey_events WHERE user_id=? AND day=?", (user["id"], today().isoformat())),
            ("SELECT coalesce(sum(due_day<=?),0), count(*) FROM memo_cards WHERE user_id=?", (today().isoformat(), user["id"]))])
        kinds = {row[0] for row in kinds_rows}
        state = {"read": "verse_read" in kinds, "quiz": "quiz" in kinds,
                 "memo": bool(kinds & {"memo_add", "memo_review", "memo_game"}), "bonus": "quests" in kinds}
        due, total_cards = card_rows.fetchone()
    done = sum(state[k] for k in ("read", "quiz", "memo"))
    return render_template("hoje.html", verse=verse, prayer=daily_prayer(), state=state, done=done,
                           due=due, total_cards=total_cards, moods=MOODS, today=today())


@bp.post("/hoje/li")
@login_required
def mark_read():
    verse = daily_verse()
    gained = award("verse_read", verse["id"])
    return jsonify(ok=True, gained=XP["verse_read"] if gained else 0)


@bp.get("/praticar")
def practice():
    user = current_user()
    due, quiz_done = 0, False
    if user:
        # Cartões vencidos e missão do quiz numa só viagem ao banco.
        due_rows, kind_rows = query_many(get_db(), [
            ("SELECT coalesce(sum(due_day<=?),0) FROM memo_cards WHERE user_id=?", (today().isoformat(), user["id"])),
            ("SELECT DISTINCT kind FROM journey_events WHERE user_id=? AND day=?", (user["id"], today().isoformat()))])
        due = due_rows.fetchone()[0]
        quiz_done = "quiz" in {row[0] for row in kind_rows}
    return render_template("praticar.html", due=due, quiz_done=quiz_done, moods=MOODS)


@bp.get("/humor")
def moods():
    return render_template("humor.html", moods=MOODS, mood=None, verses=[])


@bp.get("/humor/<slug>")
def mood(slug):
    mood = MOOD_BY_SLUG.get(slug)
    if mood is None:
        abort(404)
    verses = [v for ref in mood[6] if (v := verse_by_reference(*ref))]
    award("mood", slug)
    return render_template("humor.html", moods=MOODS, mood=mood, verses=verses)


@bp.get("/quiz")
def quiz():
    questions = daily_quiz()
    user = current_user()
    result = None
    if user:
        row = get_db().execute("SELECT xp, detail FROM journey_events WHERE user_id=? AND day=? AND kind='quiz'",
                               (user["id"], today().isoformat())).fetchone()
        if row:
            result = {"xp": row[0], "grid": row[1], "score": row[1].count("🟩")}
    public = [{"kind": q["kind"], "prompt": q["prompt"], "text": q["text"], "options": q["options"]}
              for q in questions]
    return render_template("quiz.html", questions=public, result=result, today=today())


@bp.post("/quiz/responder")
def quiz_answer():
    payload = request.get_json(silent=True) or {}
    answers = payload.get("answers")
    questions = daily_quiz()
    if not isinstance(answers, list) or len(answers) != len(questions):
        abort(400)
    results = []
    for question, given in zip(questions, answers):
        ok = given == question["answer"]
        verse = question["verse"]
        results.append({"ok": ok, "answer": question["answer"], "reference": verse["reference"],
                        "text": verse["text"]})
    score = sum(r["ok"] for r in results)
    grid = "".join("🟩" if r["ok"] else "🟥" for r in results)
    xp = score * 5 + (10 if score == len(results) else 0)
    first = award("quiz", "", xp=xp, detail=grid)
    return jsonify(results=results, score=score, grid=grid, xp=xp if first else 0, counted=first,
                   share=f"Quiz do dia · bibliadebolso.com\n{today().strftime('%d/%m')} · {score}/5\n{grid}")


@bp.get("/memorizar")
def memorize():
    user = current_user()
    cards, total, nxt = [], 0, None
    if user:
        cards = _due_cards(user["id"])
        total = get_db().execute("SELECT count(*) FROM memo_cards WHERE user_id=?", (user["id"],)).fetchone()[0]
        nxt = next_due_text(user["id"]) if not cards else None
    else:
        for ref in STARTER_IDS_BY_REF:
            verse = verse_by_reference(*ref)
            if verse:
                cards.append({"id": verse["id"], "box": 0, "reference": verse["reference"], "text": verse["text"]})
    return render_template("memorizar.html", cards=cards, total=total, next_due=nxt, guest=user is None)


@bp.post("/memorizar/adicionar")
@login_required
def memo_add():
    try:
        verse_id = int(request.form.get("verse_id", ""))
    except ValueError:
        abort(400)
    if corpus.verse_by_id(verse_id) is None:
        abort(404)
    user = current_user()
    if user["disabled"]:
        abort(403)
    cursor = write_one("""INSERT INTO memo_cards(user_id, verse_id, box, due_day, added_day) VALUES(?,?,0,?,?)
                          ON CONFLICT(user_id, verse_id) DO NOTHING""",
                       (user["id"], verse_id, today().isoformat(), today().isoformat()))
    added = bool(getattr(cursor, "rowcount", 1))
    forget_summary(user["id"])
    if added:
        award("memo_add", verse_id)
    if request.headers.get("X-Requested-With") == "fetch":
        return jsonify(ok=True, added=added)
    return redirect(request.form.get("next") or url_for("journey.memorize"), code=303)


@bp.post("/memorizar/avaliar")
@login_required
def memo_rate():
    payload = request.get_json(silent=True) or {}
    grade = payload.get("grade")
    if grade not in {"again", "hard", "good", "easy"}:
        abort(400)
    try:
        verse_id = int(payload.get("verse_id"))
    except (TypeError, ValueError):
        abort(400)
    user = current_user()
    row = get_db().execute("SELECT box FROM memo_cards WHERE user_id=? AND verse_id=?",
                           (user["id"], verse_id)).fetchone()
    if row is None:
        abort(404)
    box = {"again": 0, "hard": max(row[0] - 1, 0), "good": min(row[0] + 1, len(INTERVALS) - 1),
           "easy": min(row[0] + 2, len(INTERVALS) - 1)}[grade]
    due = today() + timedelta(days=INTERVALS[box] if grade != "again" else 1)
    write_one("UPDATE memo_cards SET box=?, due_day=?, reviews=reviews+1 WHERE user_id=? AND verse_id=?",
              (box, due.isoformat(), user["id"], verse_id))
    forget_summary(user["id"])
    first = award("memo_review", verse_id)
    return jsonify(ok=True, box=box, next=due.isoformat(), xp=XP["memo_review"] if first else 0)


@bp.post("/memorizar/remover")
@login_required
def memo_remove():
    try:
        verse_id = int(request.form.get("verse_id", ""))
    except ValueError:
        abort(400)
    write_one("DELETE FROM memo_cards WHERE user_id=? AND verse_id=?", (current_user()["id"], verse_id))
    forget_summary(current_user()["id"])
    return redirect(url_for("journey.deck"), code=303)


@bp.get("/memorizar/baralho")
@login_required
def deck():
    user = current_user()
    rows = get_db().execute("SELECT verse_id, box, due_day, reviews FROM memo_cards WHERE user_id=? "
                            "ORDER BY added_day DESC, verse_id", (user["id"],)).fetchall()
    cards = []
    for verse_id, box, due, reviews in rows:
        verse = corpus.verse_by_id(verse_id)
        if verse:
            cards.append({"id": verse_id, "box": box, "due": due, "reviews": reviews,
                          "reference": verse["reference"], "text": verse["text"],
                          "due_now": due <= today().isoformat()})
    return render_template("memorizar_baralho.html", cards=cards)


# ───────────────────────── Jogos de memorização ─────────────────────────

GAME_MODES = ("relampago", "monte", "revele")


def _game_pool():
    """Até 24 versículos curtos: primeiro os do baralho de quem entrou, depois os mais conhecidos."""
    pool, seen = [], set()

    def add(verse):
        if verse and verse["id"] not in seen and 30 <= len(verse["text"]) <= 240:
            seen.add(verse["id"])
            pool.append({"id": verse["id"], "reference": verse["reference"], "text": verse["text"]})

    user = current_user()
    if user:
        rows = get_db().execute("SELECT verse_id FROM memo_cards WHERE user_id=? ORDER BY box, due_day LIMIT 24",
                                (user["id"],)).fetchall()
        for (verse_id,) in rows:
            add(corpus.verse_by_id(verse_id))
    famous = list(FAMOUS)
    random.Random(today().isoformat()).shuffle(famous)
    for ref in famous:
        if len(pool) >= 24:
            break
        add(verse_by_reference(*ref))
    return pool


@bp.get("/memorizar/jogo")
def memo_game():
    user = current_user()
    return render_template("memorizar_jogo.html", pool=_game_pool(), guest=user is None,
                           in_deck=[c[0] for c in get_db().execute(
                               "SELECT verse_id FROM memo_cards WHERE user_id=?", (user["id"],))] if user else [])


@bp.post("/memorizar/jogo/fim")
@login_required
def memo_game_end():
    """Um jogo por modo e por dia rende pontos. O placar vem do navegador, então só vale como incentivo."""
    payload = request.get_json(silent=True) or {}
    mode = payload.get("mode")
    try:
        score = int(payload.get("score"))
    except (TypeError, ValueError):
        abort(400)
    if mode not in GAME_MODES or not 0 <= score <= 200:
        abort(400)
    needed = {"relampago": 5, "monte": 3, "revele": 3}[mode]
    first = score >= needed and award("memo_game", mode, detail=str(score))
    return jsonify(ok=True, xp=XP["memo_game"] if first else 0, needed=needed)


@bp.get("/jornada")
@login_required
def journey_page():
    import corpus
    data = summary()
    user = current_user()
    touched = books_touched(user["id"])
    diary_rows, = query_many(get_db(), [("SELECT count(*) FROM diary_entries WHERE user_id=?", (user["id"],))])
    stats = dict(data["stats"], books=len(touched), diary=diary_rows.fetchone()[0],
                 games=sum(r[1] == "game" for r in data["events"]),
                 group_prayers=sum(r[1] == "oracao_grupo" for r in data["events"]))
    all_badges = badges(stats)
    flock = sum(b["have"] for b in all_badges)
    shelf = [{"code": c, "name": corpus.BOOKS[c], "have": c in touched} for c in CANON]
    return render_template("jornada.html", data=data, badges=all_badges, collections=collections(all_badges), flock=flock,
                           shelf=shelf, touched=len(touched), grid=heatmap(data["days"]), today=today())
