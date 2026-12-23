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
import datas_cristas
import verse_quality
from accounts import current_user, login_required
from core import get_db, query_many, write_one
from journey_content import (BADGES, FAMOUS, LEVELS, MOOD_BY_SLUG, MOOD_SEARCH_TITLES, MOODS, PRAYERS, QUIZ_BOOKS,
                             THEME_BY_SLUG, THEMES)

bp = Blueprint("journey", __name__)
BRASILIA = timezone(timedelta(hours=-3))
# Intervalos de revisão, em dias, para cada caixa do baralho (método de Leitner).
INTERVALS = (1, 2, 4, 8, 16, 32, 64)
XP = {"verse_read": 10, "plan_day": 15, "mood": 5, "memo_add": 5, "memo_review": 5, "quests": 15, "nfc": 5, "trail_done": 30, "memo_game": 5, "oracao_grupo": 2, "momento_dia": 10, "aula": 10, "curso_done": 30, "caminho": 15}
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
    if created and kind in {"verse_read", "quiz", "memo_add", "memo_review", "memo_game", "caminho"}:
        _maybe_complete_quests(user["id"])
    if created:
        import achievements
        achievements.after_award(kind)
    return created


def _quest_state(user_id, day):
    kinds = {row[0] for row in get_db().execute(
        "SELECT DISTINCT kind FROM journey_events WHERE user_id=? AND day=?", (user_id, day.isoformat()))}
    return {"read": "verse_read" in kinds, "quiz": "quiz" in kinds,
            "memo": bool(kinds & {"memo_add", "memo_review", "memo_game", "caminho"}), "bonus": "quests" in kinds}


def _maybe_complete_quests(user_id):
    state = _quest_state(user_id, today())
    if state["read"] and state["quiz"] and state["memo"] and not state["bonus"]:
        write_one("""INSERT INTO journey_events(user_id, day, kind, ref, xp) VALUES(?,?,?,?,?)
                     ON CONFLICT(user_id, day, kind, ref) DO NOTHING""",
                  (user_id, today().isoformat(), "quests", "", XP["quests"]))
        forget_summary(user_id)


def streak_detail(days, until=None):
    """Sequência com dias de descanso.

    A cada 7 dias ativos na sequência atual a pessoa guarda um dia de descanso (no máximo 2).
    Um intervalo sem atividade que caiba nos descansos guardados não quebra a sequência,
    mas também não conta como dia ativo. Tudo sai do histórico: nada extra é gravado.
    """
    from achievements_content import REST_EVERY, REST_MAX
    until = until or today()
    parsed = sorted(d for d in {date.fromisoformat(x) if isinstance(x, str) else x for x in days} if d <= until)
    run = best = bank = 0
    rest_days = set()
    previous = None
    for d in parsed:
        gap = (d - previous).days - 1 if previous else None
        if gap is None or gap > bank:
            run, bank = 1, 0
        else:
            bank -= gap
            rest_days.update(previous + timedelta(i) for i in range(1, gap + 1))
            run += 1
        if run % REST_EVERY == 0:
            bank = min(REST_MAX, bank + 1)
        best = max(best, run)
        previous = d
    current = 0
    if previous is not None:
        missing = 0 if previous == until else (until - previous).days - 1
        if missing <= bank:
            current = run
            covering = {previous + timedelta(i) for i in range(1, missing + 1)}
            rest_days |= covering
            bank -= missing
        else:
            bank = 0
    return {"current": current, "best": best, "rest_left": bank if current else 0, "rest_days": rest_days}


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
    streak = streak_detail(days)
    current, best = streak["current"], streak["best"]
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
    from achievements import flame_stage
    g._journey = {"streak": current, "best": best, "rest_left": streak["rest_left"], "flame": flame_stage(current), "xp": xp, "level": level_for(xp), "stats": stats,
                  "done_today": todays in days, "days": days, "events": rows}
    _summary_cache[user["id"]] = (time.monotonic() + 30.0, g._journey, todays)
    return g._journey


def badges(stats):
    return [{"slug": s, "title": t, "text": d, "emoji": e, "have": stats.get(key, 0) >= need,
             "progress": min(stats.get(key, 0), need), "need": need}
            for s, t, d, e, key, need in BADGES]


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

WEEKDAYS = ("seg", "ter", "qua", "qui", "sex", "sáb", "dom")
WEEKDAY_NAMES = ("segunda", "terça", "quarta", "quinta", "sexta", "sábado", "domingo")
MISSION_KINDS = {"read": {"verse_read"}, "quiz": {"quiz"}, "memo": {"memo_add", "memo_review", "memo_game", "caminho"}}


def _missions(kinds):
    return {key: bool(kinds & wanted) for key, wanted in MISSION_KINDS.items()}


def week_strip(events, days_active, until=None):
    """Os últimos 7 dias (terminando hoje), só com o que está em journey_events. Nada gravado."""
    until = until or today()
    by_day = {}
    for row in events:
        by_day.setdefault(row[0], set()).add(row[1])
    rest = {d.isoformat() for d in streak_detail(days_active, until)["rest_days"]}
    strip = []
    for back in range(6, -1, -1):
        day = until - timedelta(days=back)
        key = day.isoformat()
        kinds = by_day.get(key, set())
        missions = sum(_missions(kinds).values())
        state = ("full" if missions == 3 else "part" if missions else "active" if kinds
                 else "rest" if key in rest else "none")
        strip.append({"date": day, "label": WEEKDAYS[day.weekday()], "name": WEEKDAY_NAMES[day.weekday()],
                      "missions": missions, "state": state, "today": back == 0})
    return strip


def _trail_in_progress(marks, events):
    """A trilha começada e não terminada que a pessoa mexeu por último (ou a com mais dias lidos)."""
    import reading_plans
    done = {}
    for slug, key in marks:
        done.setdefault(slug, set()).add(key)
    last_touch, today_slugs = {}, set()
    for day, kind, ref, *_ in events:
        if kind == "plan_day" and ":" in ref:
            slug = ref.split(":", 1)[0]
            last_touch[slug] = max(last_touch.get(slug, ""), day)
            if day == today().isoformat():
                today_slugs.add(slug)
    started = []
    for slug, keys in done.items():
        plan = reading_plans.PLANS.get(slug)
        if plan is None:
            continue
        count = sum(r.key in keys for r in plan.readings)
        if 0 < count < len(plan.readings):
            started.append((last_touch.get(slug, ""), count, plan, keys))
    if not started:
        return None
    _, count, plan, keys = max(started, key=lambda item: (item[0], item[1]))
    day = reading_plans._next_day(plan, keys)
    return {"plan": plan, "count": count, "total": len(plan.readings), "day": day,
            "reading": plan.readings[day - 1], "read_today": plan.slug in today_slugs,
            "percent": round(100 * count / len(plan.readings))}


def _since_yesterday(user, yesterday_kinds, note_rows, prayer_rows):
    """O que reconecta com ontem: o versículo, a página do caderno e os pedidos do grupo."""
    from prayer import _first_name
    verse = daily_verse(today() - timedelta(days=1))
    items = {"verse": verse, "verse_read": "verse_read" in yesterday_kinds, "note": None, "prayers": []}
    if user:
        note = note_rows.fetchone()
        if note:
            items["note"] = {"id": note[0], "title": note[1]}
        items["prayers"] = [{"name": _first_name(r[1]), "group": r[2], "code": r[3],
                             "body": r[0] if len(r[0]) <= 90 else r[0][:88].rstrip() + "…"} for r in prayer_rows.fetchall()]
    return items


@bp.get("/hoje")
def hoje():
    verse = daily_verse()
    user = current_user()
    import verse_card
    daily_card = verse_card.daily_cards(verse) if verse else None      # status e papel de parede de hoje, prontos
    return render_template("hoje.html", verse=verse, prayer=daily_prayer(), moods=MOODS, today=today(), daily_card=daily_card,
                           **hoje_context(user))


def hoje_context(user, extra=()):
    """Painel de Hoje (missões, semana, trilha, desde ontem), usado em /hoje e no Início.
    extra: consultas a mais que viajam na mesma ida ao banco; os resultados voltam em "extra_rows"."""
    state = {"read": False, "quiz": False, "memo": False, "bonus": False}
    due = 0
    total_cards = 0
    week = trail = None
    note_rows = prayer_rows = None
    extra_rows = []
    yesterday_kinds = set()
    if user:
        # Tudo o que o painel precisa em UMA ida ao banco; os eventos vêm do resumo, que o cabeçalho já carrega.
        now = int(time.time())
        card_rows, mark_rows, note_rows, prayer_rows, *extra_rows = query_many(get_db(), [
            ("SELECT coalesce(sum(due_day<=?),0), count(*) FROM memo_cards WHERE user_id=?", (today().isoformat(), user["id"])),
            ("SELECT plan_slug, reading_key FROM reading_plan_days WHERE user_id=?", (user["id"],)),
            ("SELECT id, title FROM notebook_pages WHERE user_id=? AND updated>=? ORDER BY updated DESC LIMIT 1",
             (user["id"], now - 3 * 86400)),
            ("""SELECT r.body, u.name, pg.name, pg.code FROM prayer_requests r
                JOIN prayer_members m ON m.group_id=r.group_id AND m.user_id=?
                JOIN prayer_groups pg ON pg.id=r.group_id JOIN users u ON u.id=r.user_id
                WHERE r.answered_at IS NULL AND r.user_id<>? AND r.created_at>=?
                  AND NOT EXISTS(SELECT 1 FROM prayer_prayed p WHERE p.request_id=r.id AND p.user_id=?)
                ORDER BY r.created_at DESC LIMIT 2""", (user["id"], user["id"], now - 7 * 86400, user["id"])), *extra])
        journal = summary()
        events = journal["events"]
        todays, yesterdays = today().isoformat(), (today() - timedelta(days=1)).isoformat()
        kinds = {row[1] for row in events if row[0] == todays}
        yesterday_kinds = {row[1] for row in events if row[0] == yesterdays}
        state = {**_missions(kinds), "bonus": "quests" in kinds}
        due, total_cards = card_rows.fetchone()
        week = {"days": week_strip(events, journal["days"]), "streak": journal["streak"], "best": journal["best"],
                "rest_left": journal["rest_left"], "xp": journal["xp"], "ever": bool(events)}
        trail = _trail_in_progress(mark_rows.fetchall(), events)
    done = sum(state[k] for k in ("read", "quiz", "memo"))
    return dict(state=state, done=done, due=due, total_cards=total_cards, week=week, trail=trail,
                since=_since_yesterday(user, yesterday_kinds, note_rows, prayer_rows), extra_rows=extra_rows)


@bp.post("/hoje/li")
@login_required
def mark_read():
    verse = daily_verse()
    gained = award("verse_read", verse["id"])
    return jsonify(ok=True, gained=XP["verse_read"] if gained else 0)


@bp.get("/praticar")
def practice():
    import praticar
    return render_template("praticar.html", **praticar.context(current_user()))


@bp.get("/praticar/caminhada")
def practice_walk():
    """A caminhada abre em tela cheia sobre o Praticar; este endereço existe para o histórico e para recarregar."""
    import praticar
    return render_template("praticar.html", autostart=True, **praticar.context(current_user()))


@bp.get("/humor")
def moods():
    themes, soon = datas_cristas.visible(THEMES)
    return render_template("humor.html", moods=MOODS, mood=None, verses=[], themes=themes, soon=soon,
                           search_title=None)


@bp.get("/humor/<slug>")
def mood(slug):
    mood = MOOD_BY_SLUG.get(slug)
    if mood is None:
        abort(404)
    verses = [v for ref in mood[6] if (v := verse_by_reference(*ref))]
    award("mood", slug)
    themes, soon = datas_cristas.visible(THEMES)
    return render_template("humor.html", moods=MOODS, mood=mood, verses=verses, themes=themes, soon=soon,
                           search_title=MOOD_SEARCH_TITLES.get(slug))


@bp.get("/versiculos-sobre")
def themes():
    """Índice dos temas: as páginas de tema e as de sentimento, com o nome que as pessoas procuram."""
    feelings = [(m[0], MOOD_SEARCH_TITLES.get(m[0], m[1])) for m in MOODS]
    themes, soon = datas_cristas.visible(THEMES)
    return render_template("versiculos_temas.html", themes=themes, soon=soon, feelings=feelings)


@bp.get("/versiculos-sobre/<slug>")
def theme(slug):
    theme = THEME_BY_SLUG.get(slug)
    # Página de data cristã só abre 30 dias antes da data (datas_cristas); depois disso fica no ar.
    if theme is None or not datas_cristas.published(slug):
        abort(404)
    verses = [v for ref in theme[4] if (v := verse_by_reference(*ref))]
    themes, soon = datas_cristas.visible(THEMES)
    return render_template("versiculos_tema.html", theme=theme, verses=verses, themes=themes, soon=soon,
                           date_line=datas_cristas.date_line(slug))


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
    target = request.form.get("next", "")
    # Volta só a um caminho deste site, nunca a outro domínio.
    if not (target.startswith("/") and not target.startswith("//") and "\\" not in target and len(target) <= 300
            and not any(ord(ch) < 32 for ch in target)):
        target = url_for("journey.memorize")
    return redirect(target, code=303)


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
    result = rate_card(current_user()["id"], verse_id, grade)
    if result is None:
        abort(404)
    box, due, xp = result
    return jsonify(ok=True, box=box, next=due.isoformat(), xp=xp)


def next_box(box, grade):
    """Caixa e próxima revisão depois de uma nota (método de Leitner). Usado também pelo Caminho (visitante)."""
    box = {"again": 0, "hard": max(box - 1, 0), "good": min(box + 1, len(INTERVALS) - 1),
           "easy": min(box + 2, len(INTERVALS) - 1)}[grade]
    return box, today() + timedelta(days=INTERVALS[box] if grade != "again" else 1)


def rate_card(user_id, verse_id, grade):
    """Aplica a nota ao cartão. Devolve (caixa, próxima revisão, pontos) ou None se o cartão não existe."""
    row = get_db().execute("SELECT box FROM memo_cards WHERE user_id=? AND verse_id=?",
                           (user_id, verse_id)).fetchone()
    if row is None:
        return None
    box, due = next_box(row[0], grade)
    write_one("UPDATE memo_cards SET box=?, due_day=?, reviews=reviews+1 WHERE user_id=? AND verse_id=?",
              (box, due.isoformat(), user_id, verse_id))
    forget_summary(user_id)
    first = award("memo_review", verse_id)
    return box, due, XP["memo_review"] if first else 0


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
    import achievements
    achievements.sync(announce=False)
    data = summary()
    st = achievements.state()
    strip, detail = achievements.week_strip(data)
    stats = achievements.compute_stats(data["events"], today(), achievements._extra_counts(get_db(), current_user()["id"]))
    recent, near = achievements.highlights(achievements.catalog(stats, st["have"]))
    return render_template("jornada.html", data=data, badges=badges(data["stats"]), st=st, strip=strip,
                           rest_left=detail["rest_left"], recent=recent, near=near, grid=heatmap(data["days"]), today=today())
