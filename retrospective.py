"""Retrospectiva: o ano da pessoa na Bíblia, contado só com o que ela mesma registrou.

Nada aqui é estimado nem inventado. Cada número sai do histórico da jornada (journey_events), das anotações,
do diário de oração, dos cartões de memorização e das conquistas. Um quadro só aparece quando há dado para ele.
A página é privada (só a própria pessoa abre); o que sai dela é o texto ou a imagem que a pessoa escolher compartilhar.
"""
from collections import Counter
from datetime import date, datetime, timedelta, timezone

from flask import Blueprint, abort, redirect, render_template, url_for

import corpus
import journey
import reading_plans
from accounts import current_user, login_required
from core import get_db, query_many
from journey_content import MOODS

bp = Blueprint("retro", __name__)
BRT = timezone(timedelta(hours=-3))
MONTHS = ("janeiro", "fevereiro", "março", "abril", "maio", "junho", "julho", "agosto", "setembro", "outubro",
          "novembro", "dezembro")
MONTHS_SHORT = ("jan", "fev", "mar", "abr", "mai", "jun", "jul", "ago", "set", "out", "nov", "dez")
WEEKDAYS = ("segunda-feira", "terça-feira", "quarta-feira", "quinta-feira", "sexta-feira", "sábado", "domingo")
MOOD_NAMES = {m[0]: (m[1], m[2]) for m in MOODS}
MIN_DAYS = 3          # com menos que isso não há história para contar: a página convida a começar
SEASON = ((12, 1), (1, 31))      # de 1º de dezembro a 31 de janeiro o convite aparece em Hoje e na Jornada


def years_with_activity(events):
    return sorted({int(row[0][:4]) for row in events}, reverse=True)


def season_year(today=None):
    """O ano que a retrospectiva destaca agora (dezembro: o ano corrente; janeiro: o que acabou). Fora da época, None."""
    today = today or journey.today()
    if today.month == 12:
        return today.year
    if today.month == 1:
        return today.year - 1
    return None


def invitation(summary, today=None):
    """Dados do convite sazonal, ou None. Usa o resumo que o cabeçalho já carregou (nenhuma consulta nova)."""
    year = season_year(today)
    if year is None or not summary:
        return None
    days = {row[0] for row in summary["events"] if row[0].startswith(str(year))}
    if len(days) < MIN_DAYS:
        return None
    return {"year": year, "days": len(days), "url": url_for("retro.page", year=year)}


def _plural(n, one, many):
    return f"{n} {one if n == 1 else many}"


def build(user_id, year, events, today=None):
    """Monta os quadros do ano. events = linhas (day, kind, ref, xp, detail) de toda a jornada da pessoa."""
    today = today or journey.today()
    prefix = str(year)
    rows = [r for r in events if r[0].startswith(prefix)]
    days = sorted({r[0] for r in rows})
    last_day = min(today, date(year, 12, 31))
    elapsed = max(1, (last_day - date(year, 1, 1)).days + 1) if year <= today.year else 0
    start = int(datetime(year, 1, 1, tzinfo=BRT).timestamp())
    end = int(datetime(year + 1, 1, 1, tzinfo=BRT).timestamp())
    first, nxt = f"{year}-01-01", f"{year + 1}-01-01"
    notes, books, minutes, journal, cards, unlocked, favorites, trail_notes = query_many(get_db(), [
        ("SELECT count(*) FROM bible_notes WHERE user_id=? AND created_at>=? AND created_at<?", (user_id, start, end)),
        ("SELECT book, count(*) AS n FROM bible_notes WHERE user_id=? AND created_at>=? AND created_at<? GROUP BY book ORDER BY n DESC, book LIMIT 1",
         (user_id, start, end)),
        ("SELECT count(*), coalesce(sum(minutes),0) FROM prayer_sessions WHERE user_id=? AND created>=? AND created<?", (user_id, start, end)),
        # Pedido criado em dezembro e respondido em janeiro conta como resposta do ano em que foi respondido.
        ("SELECT count(*), coalesce(sum(kind='gratidao'),0),"
         " (SELECT count(*) FROM prayer_journal WHERE user_id=? AND answered_at>=? AND answered_at<?)"
         " FROM prayer_journal WHERE user_id=? AND created>=? AND created<?",
         (user_id, start, end, user_id, start, end)),
        ("SELECT count(*), coalesce(sum(box>=5),0) FROM memo_cards WHERE user_id=? AND added_day>=? AND added_day<?", (user_id, first, nxt)),
        ("SELECT count(*) FROM user_achievements WHERE user_id=? AND unlocked_at>=? AND unlocked_at<?", (user_id, first, nxt)),
        ("SELECT count(*) FROM library_favorites WHERE user_id=? AND saved_at>=? AND saved_at<?", (user_id, start, end)),
        ("SELECT count(*) FROM trail_notes WHERE user_id=? AND updated>=? AND updated<? AND body!=''", (user_id, first, nxt)),
    ])
    notes = notes.fetchone()[0]
    top_book = books.fetchone()
    sessions, minutes = minutes.fetchone()
    entries, thanks, answered = journal.fetchone()
    cards, mastered = cards.fetchone()
    unlocked = unlocked.fetchone()[0]
    favorites = favorites.fetchone()[0]
    trail_notes = trail_notes.fetchone()[0]

    kinds = Counter(r[1] for r in rows)
    streak = journey.streak_detail(days, until=last_day)
    per_month = [0] * 12
    weekday = Counter()
    for d in days:
        parsed = date.fromisoformat(d)
        per_month[parsed.month - 1] += 1
        weekday[parsed.weekday()] += 1
    peak = max(per_month) if days else 0
    best_month = per_month.index(peak) if peak else None
    best_weekday = weekday.most_common(1)[0][0] if weekday else None

    quiz_rows = [r for r in rows if r[1] == "quiz"]
    hits = sum(r[4].count("🟩") for r in quiz_rows)
    asked = hits + sum(r[4].count("🟥") for r in quiz_rows)

    lessons = Counter(r[2].split(":", 1)[0] for r in rows if r[1] == "plan_day" and ":" in r[2])
    trails = []
    for slug, count in lessons.most_common(3):
        plan = reading_plans.PLANS.get(slug)
        if plan:
            trails.append({"slug": slug, "title": plan.title, "lessons": count, "total": len(plan.readings),
                           "cover": slug in reading_plans.ILLUSTRATED_COVERS})
    finished = [reading_plans.PLANS[r[2]].title for r in rows if r[1] == "trail_done" and r[2] in reading_plans.PLANS]

    moods = Counter(r[2] for r in rows if r[1] == "mood" and r[2] in MOOD_NAMES)
    top_mood = None
    if moods:
        slug, count = moods.most_common(1)[0]
        top_mood = {"slug": slug, "name": MOOD_NAMES[slug][0], "emoji": MOOD_NAMES[slug][1], "times": count,
                    "kinds": len(moods), "total": sum(moods.values())}

    xp = sum(r[3] for r in rows)
    data = {
        "year": year, "ongoing": year == today.year, "days": len(days), "elapsed": elapsed,
        "share_of_year": round(100 * len(days) / elapsed) if elapsed else 0,
        "first_day": date.fromisoformat(days[0]) if days else None,
        "best_streak": streak["best"], "xp": xp,
        "months": [{"name": MONTHS[i], "short": MONTHS_SHORT[i], "days": n,
                    "height": round(100 * n / peak) if peak else 0, "top": peak and n == peak} for i, n in enumerate(per_month)],
        "best_month": {"name": MONTHS[best_month], "days": peak} if best_month is not None else None,
        "best_weekday": WEEKDAYS[best_weekday] if best_weekday is not None else None,
        "verses": kinds["verse_read"], "lessons": kinds["plan_day"], "trails": trails, "finished": finished,
        "quizzes": len(quiz_rows), "quiz_hits": hits, "quiz_asked": asked,
        "quiz_rate": round(100 * hits / asked) if asked else None,
        "perfect": sum(r[4].count("🟩") == 5 and "🟥" not in r[4] for r in quiz_rows),
        "mood": top_mood,
        "prayer": {"sessions": sessions, "minutes": minutes, "entries": entries, "thanks": thanks, "answered": answered},
        "notes": notes, "trail_notes": trail_notes, "favorites": favorites,
        "top_book": {"code": top_book[0], "name": corpus.BOOKS.get(top_book[0], top_book[0]), "notes": top_book[1]} if top_book else None,
        "cards": cards, "mastered": mastered, "unlocked": unlocked,
    }
    data["has_reading"] = bool(data["verses"] or data["lessons"])
    data["has_prayer"] = bool(sessions or entries or answered)
    data["has_writing"] = bool(notes or trail_notes or cards or favorites)
    data["enough"] = len(days) >= MIN_DAYS
    data["share_text"] = share_text(data)
    data["card"] = card_lines(data)
    return data


def card_lines(data):
    """Até quatro números para a imagem de compartilhar, do mais marcante ao menos."""
    lines = [(str(data["days"]), "dia com a Palavra" if data["days"] == 1 else "dias com a Palavra")]
    if data["best_streak"] > 1:
        lines.append((str(data["best_streak"]), "dias seguidos"))
    if data["verses"]:
        lines.append((str(data["verses"]), "versículo do dia lido" if data["verses"] == 1 else "versículos do dia lidos"))
    if data["lessons"]:
        lines.append((str(data["lessons"]), "lição de trilha" if data["lessons"] == 1 else "lições de trilha"))
    if data["prayer"]["minutes"]:
        lines.append((str(data["prayer"]["minutes"]), "minuto de oração" if data["prayer"]["minutes"] == 1 else "minutos de oração"))
    if data["quiz_rate"] is not None:
        lines.append((f"{data['quiz_rate']}%", "de acerto no quiz"))
    if data["notes"]:
        lines.append((str(data["notes"]), "anotação na Bíblia" if data["notes"] == 1 else "anotações na Bíblia"))
    return [{"value": value, "label": label} for value, label in lines[:4]]


def share_text(data):
    parts = [f"Meu {data['year']} na Bíblia: {_plural(data['days'], 'dia', 'dias')} com a Palavra"]
    if data["best_streak"] > 1:
        parts.append(f"{data['best_streak']} dias seguidos na melhor sequência")
    if data["lessons"]:
        parts.append(_plural(data["lessons"], "lição de trilha", "lições de trilha"))
    if data["prayer"]["minutes"]:
        parts.append(_plural(data["prayer"]["minutes"], "minuto de oração", "minutos de oração"))
    return ", ".join(parts) + "."


@bp.get("/retrospectiva")
@login_required
def latest():
    """Abre o ano em destaque: o da época (dez/jan) se houver atividade, senão o mais recente com atividade."""
    summary = journey.summary()
    years = years_with_activity(summary["events"])
    wanted = season_year()
    year = wanted if wanted in years else (years[0] if years else journey.today().year)
    return redirect(url_for("retro.page", year=year))


@bp.get("/retrospectiva/<int:year>")
@login_required
def page(year):
    today = journey.today()
    if not 2020 <= year <= today.year:
        abort(404)
    summary = journey.summary()
    years = years_with_activity(summary["events"])
    data = build(current_user()["id"], year, summary["events"], today)
    return render_template("retrospectiva.html", r=data, years=years, today=today)


@bp.app_context_processor
def _context():
    """retro_invite() nos templates: o convite da época para quem tem conta e história no ano (sem consulta nova)."""
    def retro_invite():
        user = current_user()
        return invitation(journey.summary()) if user else None
    return {"retro_invite": retro_invite}
