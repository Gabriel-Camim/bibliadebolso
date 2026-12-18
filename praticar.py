"""Dados da aba Praticar.

Tudo sai do que a pessoa realmente fez: eventos da jornada (já carregados pelo resumo do cabeçalho,
que fica em cache), cartões de memorização e dias de trilha. Além do resumo, a página faz UMA ida
ao banco (várias leituras com ``query_many``). Visitantes não tocam no banco do usuário.
"""
from datetime import date, timedelta

import corpus
import journey
import verse_quality
from core import get_db, query_many

# O que conta como "dia de treino" nesta aba (ler o versículo do dia sozinho não conta).
PRACTICE_KINDS = {"quiz", "memo_add", "memo_review", "memo_game", "mood", "plan_day", "trail_done",
                  "momento_dia", "oracao_grupo"}
GAME_NAMES = {"relampago": "Relâmpago", "monte": "Monte o versículo", "revele": "Revele em partes"}
# Caixas do método de Leitner agrupadas em quatro estágios legíveis (5 e 6 = "guardado", como em summary()).
STAGES = (("novo", "Novos", (0,)), ("aprendendo", "Aprendendo", (1, 2)),
          ("firmando", "Firmando", (3, 4)), ("guardado", "Guardados", (5, 6)))
WEEKDAY_LETTERS = ("S", "T", "Q", "Q", "S", "S", "D")
WEEKDAY_NAMES = ("segunda", "terça", "quarta", "quinta", "sexta", "sábado", "domingo")

_quiz_cache = {}


def public_quiz(day):
    """As perguntas do dia sem as respostas. Calculadas uma vez por dia e por processo."""
    key = day.isoformat()
    if key not in _quiz_cache:
        _quiz_cache.clear()
        _quiz_cache[key] = [{"kind": q["kind"], "prompt": q["prompt"], "text": q["text"], "options": q["options"]}
                            for q in journey.daily_quiz(day)]
    return _quiz_cache[key]


def short_day(value, today):
    day = date.fromisoformat(value) if isinstance(value, str) else value
    delta = (today - day).days
    if delta == 0:
        return "hoje"
    if delta == 1:
        return "ontem"
    return day.strftime("%d/%m")


def week(events, today):
    """Os últimos 7 dias (de 6 dias atrás até hoje) com treino ou não."""
    practiced = {row[0] for row in events if row[1] in PRACTICE_KINDS}
    days = []
    for back in range(6, -1, -1):
        d = today - timedelta(days=back)
        days.append({"date": d.isoformat(), "letter": WEEKDAY_LETTERS[d.weekday()],
                     "name": "hoje" if back == 0 else WEEKDAY_NAMES[d.weekday()],
                     "on": d.isoformat() in practiced, "today": back == 0})
    return {"days": days, "count": sum(d["on"] for d in days)}


def quiz_history(events, today):
    rows = sorted((r for r in events if r[1] == "quiz"), key=lambda r: r[0], reverse=True)
    todays = today.isoformat()
    current = next(({"grid": r[4], "score": r[4].count("🟩"), "xp": r[3]} for r in rows if r[0] == todays), None)
    previous = [{"day": short_day(r[0], today), "grid": r[4], "score": r[4].count("🟩")}
                for r in rows if r[0] != todays][:4]
    return {"today": current, "previous": previous, "total": len(rows),
            "perfect": sum(r[4].count("🟩") == 5 for r in rows)}


def recent_games(events, today, limit=3):
    rows = sorted((r for r in events if r[1] == "memo_game"), key=lambda r: (r[0], r[2]), reverse=True)
    return [{"name": GAME_NAMES.get(r[2], r[2]), "score": r[4], "day": short_day(r[0], today)}
            for r in rows[:limit]]


def deck_stages(box_rows):
    counts = {box: n for box, n in box_rows}
    total = sum(counts.values())
    stages = []
    for slug, label, boxes in STAGES:
        n = sum(counts.get(b, 0) for b in boxes)
        stages.append({"slug": slug, "label": label, "count": n,
                       "share": round(100 * n / total, 1) if total else 0})
    return {"total": total, "stages": stages}


def resume_trail(plan_rows):
    """A trilha começada e não terminada com mais dias feitos (o mesmo critério de /trilhas)."""
    from reading_plans import PLANS
    done = {}
    for slug, key in plan_rows:
        if slug in PLANS:
            done.setdefault(slug, set()).add(key)
    best = None
    for slug, keys in done.items():
        plan = PLANS[slug]
        count = sum(r.key in keys for r in plan.readings)
        if 0 < count < len(plan.readings) and (best is None or count > best[1]):
            best = (plan, count, keys)
    if best is None:
        return None
    plan, count, keys = best
    day = next(i for i, r in enumerate(plan.readings, 1) if r.key not in keys)
    return {"slug": plan.slug, "title": plan.title, "day": day, "done": count, "total": len(plan.readings)}


def starter_verses():
    verses = []
    for ref in journey.STARTER_IDS_BY_REF:
        verse = journey.verse_by_reference(*ref)
        if verse:
            verses.append({"id": verse["id"], "reference": verse["reference"], "text": verse_quality.clean(verse["text"])})
    return verses


def context(user):
    """Tudo o que o template precisa. ``user`` pode ser None (visitante)."""
    today = journey.today()
    if user is None:
        return {"guest": True, "quiz_questions": public_quiz(today), "today": today}

    data = journey.summary()
    events = data["events"]
    todays = today.isoformat()
    box_rows, due_rows, next_rows, plan_rows = query_many(get_db(), [
        ("SELECT box, count(*) FROM memo_cards WHERE user_id=? GROUP BY box", (user["id"],)),
        ("SELECT verse_id, box FROM memo_cards WHERE user_id=? AND due_day<=? ORDER BY due_day, box LIMIT 5",
         (user["id"], todays)),
        ("SELECT min(due_day), count(*) FROM memo_cards WHERE user_id=? AND due_day<=?", (user["id"], todays)),
        ("SELECT plan_slug, reading_key FROM reading_plan_days WHERE user_id=?", (user["id"],))])
    deck = deck_stages(box_rows.fetchall())
    due_total = next_rows.fetchone()[1] or 0
    due_cards = []
    for verse_id, box in due_rows.fetchall():
        verse = corpus.verse_by_id(verse_id)
        if verse:
            due_cards.append({"id": verse_id, "box": box, "reference": verse["reference"],
                              "text": verse_quality.clean(verse["text"])})
    kinds_today = {r[1] for r in events if r[0] == todays}
    quiz = quiz_history(events, today)
    trail = resume_trail(plan_rows.fetchall())
    next_due = journey.next_due_text(user["id"]) if deck["total"] and not due_total else None

    if quiz["today"] is None:
        focus = "quiz"
    elif due_total:
        focus = "revisar"
    elif not deck["total"]:
        focus = "comecar"
    else:
        focus = "feito"
    return {
        "guest": False, "today": today, "focus": focus,
        "quiz_questions": public_quiz(today) if focus == "quiz" else [],
        "quiz": quiz, "deck": deck, "due_total": due_total, "due_cards": due_cards, "next_due": next_due,
        "games": recent_games(events, today), "played_today": "memo_game" in kinds_today,
        "reviewed_today": "memo_review" in kinds_today,
        "week": week(events, today), "trail": trail,
        "starters": starter_verses() if focus == "comecar" else [],
    }
