"""Conquistas, níveis, títulos, mascotes e marcos na comunidade.

Como funciona:
- As estatísticas saem dos dados que já existem (eventos da jornada, trilhas, memorização, caderno e comunidade).
- Uma conquista alcançada vira uma linha em user_achievements com a data. Ela fica para sempre, mesmo que a pessoa
  apague um cartão ou desmarque um dia depois, e só é gravada uma vez (INSERT OR IGNORE).
- A checagem roda depois de uma ação que pontua (journey.award), de uma ação na comunidade e ao abrir as páginas da
  jornada. Nunca em toda página.
- Quem já usava o site recebe as conquistas antigas com a data real em que cruzou cada marca, sem aviso e sem publicação.
- O nível vem dos pontos de conquista. Cada nível libera um título e um mascote; a pessoa escolhe o que mostra.
- Marcos só vão para a comunidade quando a pessoa toca em Compartilhar. Comum nunca vira publicação; no máximo um por dia.
"""
import time
from datetime import date, timedelta

from flask import Blueprint, abort, current_app, flash, g, jsonify, redirect, render_template, request, url_for

from accounts import current_user, login_required
from achievements_content import (ACHIEVEMENT_BY_SLUG, ACHIEVEMENTS, CATEGORIES, CATEGORY_BY_SLUG, FLAME_STAGES, LEVELS,
                                  MASCOTS, MAX_PINNED, SHAREABLE_TIERS, STREAK_MILESTONES, TIERS)
from core import get_db, query_many, run_batch

bp = Blueprint("achievements", __name__)


@bp.record_once
def _template_math(state):
    """Os mascotes e as medalhas posicionam juba e entalhes em círculo."""
    import math
    state.app.jinja_env.globals.update(cos=math.cos, sin=math.sin)

DDL = """
    CREATE TABLE IF NOT EXISTS user_achievements (
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        slug TEXT NOT NULL,
        unlocked_at TEXT NOT NULL,
        source TEXT NOT NULL DEFAULT 'ao_vivo',
        PRIMARY KEY (user_id, slug)
    );
    CREATE TABLE IF NOT EXISTS journey_prefs (
        user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
        title_level INTEGER,
        mascot TEXT,
        pinned TEXT NOT NULL DEFAULT '',
        visibility TEXT NOT NULL DEFAULT 'amigos',
        backfilled INTEGER NOT NULL DEFAULT 0
    );
    CREATE TABLE IF NOT EXISTS achievement_posts (
        post_id INTEGER PRIMARY KEY REFERENCES posts(id) ON DELETE CASCADE,
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        ref TEXT NOT NULL,
        created INTEGER NOT NULL
    );
    CREATE INDEX IF NOT EXISTS achievement_posts_user ON achievement_posts(user_id, created);
    CREATE TABLE IF NOT EXISTS share_log (
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        day TEXT NOT NULL,
        channel TEXT NOT NULL,
        path TEXT NOT NULL,
        created INTEGER NOT NULL,
        PRIMARY KEY (user_id, day, channel, path)
    );
"""
# Versão do catálogo. Quando o catálogo cresce, quem já usava o site recebe as conquistas novas com a data real
# (ou a de hoje, quando não há data), sem uma enxurrada de avisos.
CATALOG_VERSION = 2
# Compartilhar para fora (WhatsApp, link, outros apps) só se sabe pelo navegador. Conta uma vez por item, canal e dia,
# até um limite diário, para ninguém inflar a conta clicando sem parar.
OUTSIDE_CHANNELS = {"whatsapp": "WhatsApp", "link": "Copiar link", "apps": "Outros apps"}
OUTSIDE_PER_DAY = 10
STUDY_KINDS = None  # todas as ações contam para "dias ativos", como antes


def init_achievements(db):
    db.executescript(DDL)


# ───────────────────────── Estatísticas (funções puras) ─────────────────────────

def _longest_run(days):
    best = run = 0
    previous = None
    for d in sorted(days):
        run = run + 1 if previous and (d - previous).days == 1 else 1
        best = max(best, run)
        previous = d
    return best


def compute_stats(rows, until, extra=None):
    """rows: (day, kind, ref, xp, detail) da tabela journey_events. extra: contagens fora dos eventos."""
    import journey
    from reading_plans import PLANS
    extra = extra or {}
    rows = [r for r in rows if r[0] <= until.isoformat()]
    days = {date.fromisoformat(r[0]) for r in rows}
    streak = journey.streak_detail(days, until)
    done_trails = {r[2] for r in rows if r[1] == "trail_done" and r[2] in PLANS}
    ordered = sorted(days)
    comebacks = sum((b - a).days >= 8 for a, b in zip(ordered, ordered[1:]))
    stats = {
        "days": len(days), "best_streak": streak["best"], "streak": streak["current"],
        "verses_read": sum(r[1] == "verse_read" for r in rows),
        "plan_days": sum(r[1] == "plan_day" for r in rows),
        "plan_run": _longest_run({date.fromisoformat(r[0]) for r in rows if r[1] == "plan_day"}),
        "trails_done": len(done_trails),
        "trail_themes": len({PLANS[s].category for s in done_trails}),
        "trails_all": int(bool(PLANS) and done_trails >= set(PLANS)),
        "quizzes": sum(r[1] == "quiz" for r in rows),
        "perfect_quizzes": sum(r[1] == "quiz" and (r[4] or "").count("🟩") == 5 for r in rows),
        "moods": len({r[2] for r in rows if r[1] == "mood"}),
        "memo_reviews": len({r[0] for r in rows if r[1] == "memo_review"}),
        "group_prayers": sum(r[1] == "oracao_grupo" for r in rows),
        "quests": sum(r[1] == "quests" for r in rows),
        "comebacks": comebacks,
        "course_lessons": sum(r[1] == "aula" for r in rows),
        "courses_done": len({r[2] for r in rows if r[1] == "curso_done"}),
        "moments": len({r[0] for r in rows if r[1] == "momento_dia"}),
        "plans_done": len({r[2] for r in rows if r[1] == "momento_fim"}),
        "walks": sum(r[1] == "caminho" for r in rows),
        "stone_days": len({r[0] for r in rows if r[1] in ("caminho", "memo_add", "memo_review", "memo_game")}),
        "games": sum(r[1] == "memo_game" for r in rows),
        "game_modes": len({r[2] for r in rows if r[1] == "memo_game"}),
    }
    families = {}
    for slug in done_trails:
        families.setdefault(PLANS[slug].family, set()).add(slug)
    stats["trail_families"] = len(families)
    for family, members in _family_members().items():
        stats[f"fam_all_{family}"] = int(families.get(family, set()) >= members)
    stats.update(calendar_stats(days))
    for key in EXTRA_KEYS:
        stats[key] = int(extra.get(key, 0) or 0)
    return stats


def _family_members():
    from reading_plans import PLANS
    out = {}
    for slug, plan in PLANS.items():
        out.setdefault(plan.family, set()).add(slug)
    return out


def easter(year):
    """Domingo de Páscoa (calendário gregoriano, algoritmo de Meeus/Jones/Butcher)."""
    a, b, c = year % 19, year // 100, year % 100
    d, e = divmod(b, 4)
    f = (b + 8) // 25
    g_ = (b - f + 1) // 3
    h = (19 * a + b - d - g_ + 15) % 30
    i, k = divmod(c, 4)
    l_ = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l_) // 451
    month, day = divmod(h + l_ - 7 * m + 114, 31)
    return date(year, month, day + 1)


CALENDAR_KEYS = ("full_weeks", "sundays", "christmas", "easter", "holy_week", "pentecost", "new_year", "advent",
                 "full_months", "active_years", "span_days")


def calendar_stats(days):
    """Datas do ano cristão, semanas e meses completos, anos de caminhada. Só a partir dos dias com atividade."""
    if not days:
        return dict.fromkeys(CALENDAR_KEYS, 0)
    years = sorted({d.year for d in days})
    weeks, months = {}, {}
    for d in days:
        week = d.isocalendar()[:2]
        weeks[week] = weeks.get(week, 0) + 1
        months.setdefault(d.year, set()).add(d.month)
    holy = advent = 0
    for y in years:
        e = easter(y)
        holy += all(e - timedelta(i) in days for i in range(8))
        christmas_eve = date(y, 12, 24)
        fourth = christmas_eve - timedelta((christmas_eve.weekday() + 1) % 7)   # último domingo antes do Natal
        advent += all(fourth - timedelta(7 * i) in days for i in range(4))
    return {
        "full_weeks": sum(n == 7 for n in weeks.values()),
        "sundays": sum(d.weekday() == 6 for d in days),
        "christmas": sum(date(y, 12, 25) in days for y in years),
        "easter": sum(easter(y) in days for y in years),
        "holy_week": holy,
        "pentecost": sum(easter(y) + timedelta(49) in days for y in years),
        "new_year": sum(date(y, 1, 1) in days for y in years),
        "advent": advent,
        "full_months": sum(len(m) == 12 for m in months.values()),
        "active_years": len(years),
        "span_days": (max(days) - min(days)).days,
    }


def evaluate(stats):
    return {slug for slug, _t, _d, _c, _tier, key, need in ACHIEVEMENTS if stats.get(key, 0) >= need}


def points_of(slugs):
    return sum(TIERS[ACHIEVEMENT_BY_SLUG[s][4]][1] for s in slugs if s in ACHIEVEMENT_BY_SLUG)


def level_for_points(points):
    index = max(i for i, row in enumerate(LEVELS) if points >= row[0])
    floor, title, mascot = LEVELS[index]
    nxt = LEVELS[index + 1] if index + 1 < len(LEVELS) else None
    progress = 100 if nxt is None else round(100 * (points - floor) / (nxt[0] - floor))
    return {"number": index + 1, "title": title, "mascot": mascot, "points": points, "floor": floor,
            "next_at": nxt[0] if nxt else None, "next_title": nxt[1] if nxt else None,
            "next_mascot": nxt[2] if nxt else None, "progress": progress}


def flame_stage(streak):
    slug, name = next((s, n) for floor, s, n in reversed(FLAME_STAGES) if streak >= floor)
    return {"slug": slug, "name": name}


# ───────────────────────── Leitura do banco ─────────────────────────

# Contagens fora dos eventos. Cada uma é independente: se a tabela de um módulo não existir (homologação parcial,
# testes antigos), só aquela conta fica em zero. Comunidade conta só o que a pessoa oferece, nunca o que recebe.
def _day_sql(col):
    return f"date({col},'unixepoch','-3 hours')"     # dia civil de Brasília, como journey.today()


EXTRA_QUERIES = {
    "cards,mastered": ("SELECT count(*), coalesce(sum(box>=5),0) FROM memo_cards WHERE user_id=?", 1),
    "notes": ("SELECT count(*) FROM trail_notes WHERE user_id=? AND body<>''", 1),
    "posts": ("SELECT count(*) FROM posts WHERE user_id=? AND hidden=0 AND kind<>'marco'", 1),
    "friends": ("SELECT count(*) FROM friend_edges WHERE u=?", 1),
    "amens_given,prayers_given": ("""SELECT coalesce(sum(p.kind<>'oracao'),0), coalesce(sum(p.kind='oracao'),0) FROM post_likes l
                                     JOIN posts p ON p.id=l.post_id WHERE l.user_id=? AND p.user_id<>?""", 2),
    "favorites": ("SELECT count(*) FROM library_favorites WHERE user_id=?", 1),
    "draws,explored": ("""SELECT coalesce(sum(kind='draw'),0), count(DISTINCT CASE WHEN kind='browse' THEN verse_id END)
                          FROM library_history WHERE user_id=?""", 1),
    "stops": ("SELECT coalesce(max(stop_index),-1)+1 FROM path_progress WHERE user_id=? AND route='galileia'", 1),
    "prayer_entries,gratitude,answered": ("""SELECT count(*), coalesce(sum(kind='gratidao'),0),
                                             coalesce(sum(kind='pedido' AND answered_at IS NOT NULL),0)
                                             FROM prayer_journal WHERE user_id=?""", 1),
    "prayer_minutes": ("SELECT coalesce(sum(minutes),0) FROM prayer_sessions WHERE user_id=?", 1),
    "verse_notes,noted_books": ("SELECT count(*), count(DISTINCT book) FROM bible_notes WHERE user_id=?", 1),
    "nb_pages,nb_shared": ("""SELECT count(*), coalesce(sum(share_token IS NOT NULL AND share_token<>''),0)
                              FROM notebook_pages WHERE user_id=?""", 1),
    "nb_blocks": ("SELECT count(*) FROM notebook_blocks b JOIN notebook_pages p ON p.id=b.page_id WHERE p.user_id=?", 1),
    "photos": ("SELECT count(*) FROM post_media m JOIN posts p ON p.id=m.post_id WHERE p.user_id=? AND p.hidden=0", 1),
    "comments": ("""SELECT count(*) FROM post_comments c JOIN posts p ON p.id=c.post_id
                    WHERE c.user_id=? AND c.hidden=0 AND p.user_id<>?""", 2),
    "following": ("SELECT count(*) FROM follows WHERE follower_id=?", 1),
    "feed_shares": ("""SELECT count(*) FROM posts WHERE user_id=? AND hidden=0 AND kind<>'marco'
                       AND (share_url IS NOT NULL OR verse_id IS NOT NULL)""", 1),
    "dm_cards,dm_people": ("SELECT coalesce(sum(kind<>'texto'),0), count(DISTINCT thread_id) FROM dm_messages WHERE sender_id=?", 1),
    "outside_shares,outside_channels": ("SELECT count(*), count(DISTINCT channel) FROM share_log WHERE user_id=?", 1),
    "share_days": (f"""SELECT count(*) FROM (
                         SELECT {_day_sql('created')} FROM posts WHERE user_id=? AND hidden=0
                                AND (share_url IS NOT NULL OR verse_id IS NOT NULL OR kind='marco')
                         UNION SELECT {_day_sql('created')} FROM dm_messages WHERE sender_id=? AND kind<>'texto'
                         UNION SELECT day FROM share_log WHERE user_id=?)""", 3),
    "marcos": ("SELECT count(*) FROM achievement_posts WHERE user_id=?", 1),
    "groups_joined": ("""SELECT count(*) FROM group_members m JOIN groups g ON g.id=m.group_id
                         WHERE m.user_id=? AND g.kind='comunidade' AND g.hidden=0
                         AND NOT EXISTS (SELECT 1 FROM church_profiles c WHERE c.group_id=g.id)""", 1),
    "groups_led": ("""SELECT count(*) FROM groups g WHERE g.owner_id=? AND g.hidden=0
                      AND NOT EXISTS (SELECT 1 FROM church_profiles c WHERE c.group_id=g.id)""", 1),
    "group_posts": ("SELECT count(*) FROM posts WHERE user_id=? AND hidden=0 AND group_id IS NOT NULL", 1),
    "prayer_groups": ("SELECT count(*) FROM prayer_members WHERE user_id=?", 1),
    "prayer_groups_owned": ("SELECT count(*) FROM prayer_groups WHERE owner_id=?", 1),
    "prayer_requests": ("SELECT count(*) FROM prayer_requests WHERE user_id=?", 1),
    "rsvps,events_attended,events_online": ("""SELECT count(*), coalesce(sum(e.starts_at < CAST(strftime('%s','now') AS INTEGER)),0),
                                               coalesce(sum(e.online=1),0)
                                               FROM event_rsvps r JOIN events e ON e.id=r.event_id
                                               WHERE r.user_id=? AND r.status='vou' AND e.cancelled=0 AND e.hidden=0 AND e.user_id<>?""", 2),
    "events_created": ("SELECT count(*) FROM events WHERE user_id=? AND hidden=0 AND cancelled=0", 1),
    "event_guests": ("""SELECT count(*) FROM event_rsvps r JOIN events e ON e.id=r.event_id
                        WHERE e.user_id=? AND r.user_id<>? AND r.status='vou' AND e.hidden=0 AND e.cancelled=0""", 2),
    "church_member,church_days,church_role": ("""SELECT count(*),
                                                 coalesce(max((CAST(strftime('%s','now') AS INTEGER) - coalesce(approved_at, requested_at)) / 86400),0),
                                                 coalesce(sum(role IN ('lider','pastor')),0)
                                                 FROM church_members WHERE user_id=? AND status='ativo'""", 1),
    "church_created,church_verified": ("SELECT count(*), coalesce(sum(status='verificada'),0) FROM church_profiles WHERE created_by=?", 1),
    "church_people": ("SELECT count(*) FROM church_members WHERE approved_by=? AND user_id<>? AND status='ativo'", 2),
}
EXTRA_KEYS = tuple(k for keys in EXTRA_QUERIES for k in keys.split(",")) + ("share_channels",)


def _extra_counts(db, user_id):
    """Todas as contagens numa só viagem ao banco remoto; se alguma tabela faltar, uma a uma."""
    statements = [(sql, (user_id,) * n) for sql, n in EXTRA_QUERIES.values()]
    try:
        rows = [c.fetchone() for c in query_many(db, statements)]
    except Exception:
        rows = []
        for sql, params in statements:
            try:
                rows.append(db.execute(sql, params).fetchone())
            except Exception:
                rows.append(None)
    result = {}
    for keys, row in zip(EXTRA_QUERIES, rows):
        for i, key in enumerate(keys.split(",")):
            result[key] = int((row[i] if row is not None else 0) or 0)
    # Caminhos de compartilhar já usados: feed, mensagem e os de fora (WhatsApp, link, outros apps).
    result["share_channels"] = int(result["feed_shares"] > 0) + int(result["dm_cards"] > 0) + result["outside_channels"]
    return result


def unlocked(db, user_id):
    return {r[0]: {"day": r[1], "source": r[2]} for r in
            db.execute("SELECT slug, unlocked_at, source FROM user_achievements WHERE user_id=?", (user_id,))}


def prefs(db, user_id):
    row = db.execute("SELECT title_level, mascot, pinned, visibility, backfilled FROM journey_prefs WHERE user_id=?",
                     (user_id,)).fetchone()
    if row is None:
        return {"title_level": None, "mascot": None, "pinned": [], "visibility": "amigos", "backfilled": 0}
    return {"title_level": row[0], "mascot": row[1], "pinned": [p for p in (row[2] or "").split(",") if p],
            "visibility": row[3] if row[3] in VISIBILITY else "amigos", "backfilled": row[4]}


VISIBILITY = {"todos": "Todos que veem meu perfil", "amigos": "Só amigos", "eu": "Só eu"}


def _backfill_dates(rows, extra, slugs, today):
    """Para cada conquista já merecida, o primeiro dia em que a pessoa cruzou a marca nos eventos.
    O que não depende de eventos (cartões, caderno, comunidade) recebe a data de hoje."""
    found = {}
    pending = set(slugs)
    for day in sorted({r[0] for r in rows}):
        if not pending:
            break
        reached = evaluate(compute_stats(rows, date.fromisoformat(day), {}))
        for slug in reached & pending:
            found[slug] = day
        pending -= reached
    for slug in pending:
        found[slug] = today.isoformat()
    return found


def _undated(slugs, rows, today):
    """As conquistas que os eventos sozinhos não explicam (dependem de cartões, caderno, comunidade...)."""
    from_events = evaluate(compute_stats(rows, today, {}))
    return {s for s in slugs if s not in from_events}


def sync(announce=True):
    """Grava as conquistas novas da pessoa logada. Devolve a lista de slugs novos (vazia quase sempre)."""
    import journey
    user = current_user()
    if user is None or user["disabled"]:
        return []
    db = get_db()
    data = journey.summary()
    extra = _extra_counts(db, user["id"])
    today = journey.today()
    stats = compute_stats(data["events"], today, extra)
    have = unlocked(db, user["id"])
    reached = evaluate(stats)
    new = reached - set(have)
    my_prefs = prefs(db, user["id"])
    mark_version = ("INSERT INTO journey_prefs(user_id, backfilled) VALUES(?,?) ON CONFLICT(user_id) DO UPDATE SET backfilled=excluded.backfilled",
                    (user["id"], CATALOG_VERSION))
    if not new:
        if my_prefs["backfilled"] < CATALOG_VERSION:
            run_batch(db, [mark_version])
        return []
    before = level_for_points(points_of(have))
    if my_prefs["backfilled"] < CATALOG_VERSION:
        # Primeira vez com este catálogo: datas reais, sem aviso. Na primeira visita de todas, o que foi alcançado hoje
        # ainda merece aviso; quando é só o catálogo que cresceu, tudo entra em silêncio, menos o que tem data de hoje
        # nos eventos (a ação que a pessoa acabou de fazer).
        upgrading = my_prefs["backfilled"] >= 1
        dates = _backfill_dates(data["events"], extra, new, today)
        event_dated = set(dates) - _undated(new, data["events"], today)
        fresh = [s for s, day in dates.items() if day == today.isoformat() and (not upgrading or s in event_dated)]
        statements = [("INSERT OR IGNORE INTO user_achievements(user_id, slug, unlocked_at, source) VALUES(?,?,?,?)",
                       (user["id"], slug, day, "ao_vivo" if slug in fresh else "retroativo"))
                      for slug, day in dates.items()]
        statements.append(mark_version)
        run_batch(db, statements)
        before = level_for_points(points_of(set(have) | (set(dates) - set(fresh))))
    else:
        run_batch(db, [("INSERT OR IGNORE INTO user_achievements(user_id, slug, unlocked_at, source) VALUES(?,?,?,'ao_vivo')",
                        (user["id"], slug, today.isoformat())) for slug in new])
        fresh = sorted(new)
    after = level_for_points(points_of(set(have) | new))
    if announce:
        for slug in sorted(fresh, key=lambda s: -TIERS[ACHIEVEMENT_BY_SLUG[s][4]][1]):
            flash(f"Conquista desbloqueada: {ACHIEVEMENT_BY_SLUG[slug][1]}.", "toast")
        if after["number"] > before["number"]:
            flash(f"Novo nível: {after['title']}. Você liberou o mascote {MASCOTS[after['mascot']][0]}.", "toast")
    g.new_achievements = fresh
    return fresh


def after_award(kind):
    """Chamado por journey.award depois de uma ação que pontuou. Nunca derruba a ação principal."""
    try:
        sync()
    except Exception:  # pragma: no cover - a gamificação não pode quebrar a leitura, o quiz ou a oração
        import logging
        logging.getLogger(__name__).exception("falha ao checar conquistas")


# Eventos de cursos das páginas: viram atividade do dia (contam para o foguinho) e alimentam conquistas.
COURSE_EVENTS = {"aula_concluida": "aula", "curso_concluido": "curso_done"}


def emit(db, user_id, event, data=None):
    """Gancho para a comunidade avisar um acontecimento (igreja, grupo, oração, curso) depois do commit.
    Se for a pessoa logada, as conquistas são recalculadas agora; senão, na próxima ação dela."""
    data = data or {}
    if event in COURSE_EVENTS:
        import journey
        kind = COURSE_EVENTS[event]
        ref = f"{data.get('course_id', '')}:{data.get('lesson_id', '')}" if kind == "aula" else str(data.get("course_id", ""))
        db.execute("""INSERT INTO journey_events(user_id, day, kind, ref, xp, detail) VALUES(?,?,?,?,?,'')
                      ON CONFLICT(user_id, day, kind, ref) DO NOTHING""",
                   (user_id, journey.today().isoformat(), kind, ref, journey.XP[kind]))
        db.commit()
        journey.forget_summary(user_id)
        g.pop("_journey", None)
    user = current_user()
    if user is not None and user["id"] == user_id:
        after_social()


def after_social():
    try:
        sync()
    except Exception:  # pragma: no cover
        import logging
        logging.getLogger(__name__).exception("falha ao checar conquistas da comunidade")


# ───────────────────────── Montagem para as telas ─────────────────────────

def catalog(stats, have):
    """Lista por categoria, com progresso real e a data de cada conquista alcançada.
    Dentro de cada categoria as conquistas formam escadas (a mesma estatística com metas crescentes)."""
    groups = []
    for slug, name, icon, shape, about in CATEGORIES:
        items, series = [], {}
        for a_slug, title, text, category, tier, key, need in ACHIEVEMENTS:
            if category != slug:
                continue
            value = min(stats.get(key, 0), need)
            got = have.get(a_slug)
            item = {"slug": a_slug, "title": title, "text": text, "tier": tier, "tier_name": TIERS[tier][0],
                    "points": TIERS[tier][1], "icon": icon, "shape": shape, "have": bool(got), "category": name,
                    "day": got["day"] if got else None, "value": value, "raw": stats.get(key, 0), "need": need,
                    "key": key, "pct": 100 if got else min(99, round(100 * value / need))}
            items.append(item)
            series.setdefault(key, []).append(item)
        ladders = []
        for rungs in series.values():
            rungs.sort(key=lambda i: i["need"])
            done = sum(i["have"] for i in rungs)
            current = next((i for i in rungs if not i["have"]), rungs[-1])
            ladders.append({"key": rungs[0]["key"], "rungs": rungs, "done": done, "current": current,
                            "complete": done == len(rungs),
                            "best": next((i for i in reversed(rungs) if i["have"]), None)})
        groups.append({"slug": slug, "name": name, "icon": icon, "about": about, "items": items, "ladders": ladders,
                       "have": sum(i["have"] for i in items),
                       "points": sum(i["points"] for i in items if i["have"]),
                       "total_points": sum(i["points"] for i in items)})
    return groups


def ladder_of(groups, slug):
    """A escada inteira de uma conquista (para a página de detalhe)."""
    for grp in groups:
        for ladder in grp["ladders"]:
            if any(i["slug"] == slug for i in ladder["rungs"]):
                return grp, ladder
    return None, None


def highlights(groups, limit=4):
    """As alcançadas mais recentes e as mais perto de sair, para a página da jornada.
    "Perto" é por escada (só o próximo degrau de cada uma), para não repetir a mesma meta."""
    items = [i for grp in groups for i in grp["items"]]
    recent = sorted((i for i in items if i["have"]), key=lambda i: i["day"], reverse=True)[:limit]
    nexts = [ladder["current"] for grp in groups for ladder in grp["ladders"] if not ladder["complete"]]
    near = sorted(nexts, key=lambda i: (-i["pct"], i["need"]))[:limit]
    return recent, near


def equipped(level, my_prefs):
    """Título e mascote mostrados: a escolha da pessoa, se ainda liberada; senão os do nível atual."""
    title_level = my_prefs["title_level"]
    if not title_level or title_level > level["number"]:
        title_level = level["number"]
    unlocked_mascots = [LEVELS[i][2] for i in range(level["number"])]
    mascot = my_prefs["mascot"] if my_prefs["mascot"] in unlocked_mascots else level["mascot"]
    return {"title": LEVELS[title_level - 1][1], "title_level": title_level, "mascot": mascot,
            "mascot_name": MASCOTS[mascot][0]}


def medal(slug):
    a = ACHIEVEMENT_BY_SLUG.get(slug)
    if a is None:
        return None
    _s, title, text, category, tier, _k, _n = a
    _c, cname, icon, shape, _about = CATEGORY_BY_SLUG[category]
    return {"slug": slug, "title": title, "text": text, "tier": tier, "tier_name": TIERS[tier][0], "icon": icon,
            "shape": shape, "category": cname}


def state(user_id=None):
    """Tudo o que as telas da jornada precisam, para a pessoa logada."""
    import journey
    db = get_db()
    user = current_user()
    data = journey.summary()
    have = unlocked(db, user["id"])
    my_prefs = prefs(db, user["id"])
    level = level_for_points(points_of(have))
    pinned = [medal(s) | {"day": have[s]["day"]} for s in my_prefs["pinned"] if s in have and medal(s)]
    return {"have": have, "prefs": my_prefs, "level": level, "equipped": equipped(level, my_prefs), "pinned": pinned,
            "total": len(ACHIEVEMENTS), "count": len([s for s in have if s in ACHIEVEMENT_BY_SLUG]),
            "flame": flame_stage(data["streak"]), "journey": data}


def can_view(db, user_id, viewer=None):
    """Quem vê a jornada de alguém: a própria pessoa sempre; amigos se 'amigos'; quem vê o perfil se 'todos'."""
    import friends
    viewer_id = viewer["id"] if isinstance(viewer, dict) or hasattr(viewer, "keys") else viewer
    if viewer_id and viewer_id == user_id:
        return True
    level = prefs(db, user_id)["visibility"]
    if level == "todos":
        return True
    if level == "amigos" and viewer_id:
        return bool(friends.is_friend(db, viewer_id, user_id))
    return False


def public_showcase(db, user_id, viewer=None):
    """Bloco do perfil na comunidade, sem depender de quem está logado. None quando quem olha não pode ver."""
    import journey
    my_prefs = prefs(db, user_id)
    if not can_view(db, user_id, viewer):
        return None
    have = unlocked(db, user_id)
    level = level_for_points(points_of(have))
    days = {r[0] for r in db.execute("SELECT DISTINCT day FROM journey_events WHERE user_id=?", (user_id,))}
    streak = journey.streak_detail(days)
    chosen = [s for s in my_prefs["pinned"] if s in have and s in ACHIEVEMENT_BY_SLUG]
    if len(chosen) < MAX_PINNED:      # sem escolha, as mais raras e recentes
        rest = sorted((s for s in have if s in ACHIEVEMENT_BY_SLUG and s not in chosen),
                      key=lambda s: (-TIERS[ACHIEVEMENT_BY_SLUG[s][4]][1], have[s]["day"]), reverse=False)
        chosen += rest[:MAX_PINNED - len(chosen)]
    return {"level": level, "equipped": equipped(level, my_prefs), "streak": streak["current"], "best": streak["best"],
            "flame": flame_stage(streak["current"]), "count": len([s for s in have if s in ACHIEVEMENT_BY_SLUG]),
            "total": len(ACHIEVEMENTS), "pinned": [medal(s) | {"day": have[s]["day"]} for s in chosen],
            "all": sorted((medal(s) | {"day": have[s]["day"]} for s in have if s in ACHIEVEMENT_BY_SLUG),
                          key=lambda m: m["day"], reverse=True)}


def week_strip(data):
    """Os últimos 7 dias, de hoje para trás: feito, descanso, hoje pendente ou vazio."""
    import journey
    today = journey.today()
    days = {date.fromisoformat(d) for d in data["days"]}
    detail = journey.streak_detail(days, today)
    names = ("S", "T", "Q", "Q", "S", "S", "D")   # segunda = 0
    strip = []
    for i in range(6, -1, -1):
        d = today - timedelta(i)
        status = "feito" if d in days else ("descanso" if d in detail["rest_days"] else ("hoje" if d == today else "vazio"))
        strip.append({"date": d.isoformat(), "letter": names[d.weekday()], "status": status, "today": d == today})
    return strip, detail


# ───────────────────────── Marcos na comunidade ─────────────────────────

def describe_ref(ref):
    """Texto e medalha de um marco a partir da referência guardada (c:slug, t:trilha, n:nível)."""
    from reading_plans import PLANS
    kind, _, value = ref.partition(":")
    if kind == "c" and value in ACHIEVEMENT_BY_SLUG:
        m = medal(value)
        return {"kind": "conquista", "line": f"Desbloqueou a conquista {m['title']}", "medal": m,
                "link": url_for("achievements.detail", slug=value)}
    if kind == "t" and value in PLANS:
        plan = PLANS[value]
        return {"kind": "trilha", "line": f"Concluiu a trilha {plan.title}", "plan": plan,
                "link": url_for("reading_plans.detail", slug=value)}
    if kind == "n" and value.isdigit() and 1 <= int(value) <= len(LEVELS):
        floor, title, mascot = LEVELS[int(value) - 1]
        return {"kind": "nivel", "line": f"Chegou ao nível {value}: {title}", "mascot": mascot,
                "mascot_name": MASCOTS[mascot][0], "link": url_for("achievements.page")}
    return None


def can_share(db, user_id, ref):
    from reading_plans import PLANS
    kind, _, value = ref.partition(":")
    if kind == "c":
        a = ACHIEVEMENT_BY_SLUG.get(value)
        return bool(a and a[4] in SHAREABLE_TIERS and db.execute(
            "SELECT 1 FROM user_achievements WHERE user_id=? AND slug=?", (user_id, value)).fetchone())
    if kind == "t":
        return value in PLANS and bool(db.execute(
            "SELECT 1 FROM journey_events WHERE user_id=? AND kind='trail_done' AND ref=?", (user_id, value)).fetchone())
    if kind == "n" and value.isdigit():
        return 2 <= int(value) <= level_for_points(points_of(unlocked(db, user_id)))["number"]
    return False


def decorate_posts(db, rows):
    """Chamado por social._decorate: anexa o marco às publicações do tipo 'marco'."""
    ids = [r["id"] for r in rows if r.get("kind") == "marco"]
    if not ids:
        return
    marks = ",".join("?" * len(ids))
    refs = {r[0]: r[1] for r in db.execute(f"SELECT post_id, ref FROM achievement_posts WHERE post_id IN ({marks})", ids)}
    for r in rows:
        if r.get("kind") == "marco":
            r["marco"] = describe_ref(refs.get(r["id"], ""))


@bp.post("/jornada/compartilhar")
@login_required
def share():
    import community
    import friends
    import social
    db = get_db()
    user = current_user()
    back = request.form.get("voltar") or url_for("achievements.page")
    if not back.startswith("/") or back.startswith("//"):
        back = url_for("achievements.page")
    if user["disabled"]:
        abort(403)
    if not community.visible():
        flash("A comunidade ainda não está aberta.", "toast")
        return redirect(back, code=303)
    ref = (request.form.get("ref") or "").strip()
    if not can_share(db, user["id"], ref):
        abort(400)
    birth = friends.prefs(db, user["id"])["birthdate"]
    if not birth:
        return redirect(url_for("friends.age_page", next=back), code=303)
    if friends.age(birth) < friends.MIN_AGE:
        abort(403)
    if db.execute("SELECT 1 FROM achievement_posts WHERE user_id=? AND ref=?", (user["id"], ref)).fetchone():
        flash("Você já compartilhou este marco.", "toast")
        return redirect(back, code=303)
    if db.execute("SELECT 1 FROM achievement_posts WHERE user_id=? AND created>?", (user["id"], int(time.time()) - 86400)).fetchone():
        flash("Você já compartilhou um marco hoje. Amanhã dá para compartilhar outro.", "toast")
        return redirect(back, code=303)
    audience = request.form.get("audience") if request.form.get("audience") in friends.AUDIENCES else friends.DEFAULT_AUDIENCE
    note = social._text(request.form.get("body"), 500)
    now = int(time.time())
    with db:
        cursor = db.execute("INSERT INTO posts(user_id,group_id,as_page,kind,body,verse_id,video,created,audience) VALUES(?,?,?,?,?,?,?,?,?)",
                            (user["id"], None, 0, "marco", note, None, "", now, audience))
        db.execute("INSERT INTO achievement_posts(post_id, user_id, ref, created) VALUES(?,?,?,?)", (cursor.lastrowid, user["id"], ref, now))
    social.profile_for(db, user)
    flash("Marco compartilhado com " + ("todos." if audience == "publico" else "seus amigos."), "toast")
    return redirect(back, code=303)


def shared_refs(db, user_id):
    return {r[0] for r in db.execute("SELECT ref FROM achievement_posts WHERE user_id=?", (user_id,))}


# ───────────────────────── Páginas ─────────────────────────

def _community_ready():
    try:
        import community
        return community.visible()
    except Exception:
        return False


@bp.get("/jornada/conquistas")
@login_required
def page():
    import journey
    sync(announce=False)
    db = get_db()
    st = state()
    stats = compute_stats(st["journey"]["events"], journey.today(), _extra_counts(db, current_user()["id"]))
    groups = catalog(stats, st["have"])
    view = request.args.get("ver") if request.args.get("ver") in VIEWS else "todas"
    today = journey.today().isoformat()
    recent = sorted((dict(medal(s), day=v["day"]) for s, v in st["have"].items() if s in ACHIEVEMENT_BY_SLUG and v["source"] == "ao_vivo"),
                    key=lambda m: m["day"], reverse=True)[:3]
    _recent, near = highlights(groups, limit=4)
    plural = {"comum": "Comuns", "rara": "Raras", "epica": "Épicas", "lendaria": "Lendárias"}
    tiers = [{"slug": t, "name": TIERS[t][0], "plural": plural[t], "points": TIERS[t][1],
              "have": sum(1 for s in st["have"] if s in ACHIEVEMENT_BY_SLUG and ACHIEVEMENT_BY_SLUG[s][4] == t),
              "total": sum(1 for a in ACHIEVEMENTS if a[4] == t)} for t in TIERS]
    return render_template("conquistas.html", st=st, groups=groups, recent=recent, near=near, tiers=tiers, view=view,
                           views=VIEWS, today=today, shared=shared_refs(db, current_user()["id"]),
                           sharing_on=_community_ready(), shareable=SHAREABLE_TIERS, levels=LEVELS, mascots=MASCOTS)


VIEWS = {"todas": "Todas", "alcancadas": "Alcançadas", "faltam": "Faltam"}


@bp.get("/jornada/conquistas/<slug>")
@login_required
def detail(slug):
    import journey
    if slug not in ACHIEVEMENT_BY_SLUG:
        abort(404)
    db = get_db()
    st = state()
    stats = compute_stats(st["journey"]["events"], journey.today(), _extra_counts(db, current_user()["id"]))
    groups = catalog(stats, st["have"])
    group, ladder = ladder_of(groups, slug)
    item = next(i for i in ladder["rungs"] if i["slug"] == slug)
    return render_template("conquista.html", st=st, item=item, group=group, ladder=ladder, sharing_on=_community_ready(),
                           shared=shared_refs(db, current_user()["id"]), shareable=SHAREABLE_TIERS, max_pinned=MAX_PINNED)


# ───────────────────────── Compartilhar para fora ─────────────────────────

def _card_signer():
    from itsdangerous import URLSafeSerializer
    return URLSafeSerializer(current_app.secret_key, salt="conquista.cartao.v1")


@bp.post("/jornada/conquistas/<slug>/link")
@login_required
def public_link(slug):
    """Prepara o link público de UMA conquista alcançada (a folha de Compartilhar chama isto antes de abrir).
    O link mostra só esta medalha, o nome de exibição e a data, mesmo que a jornada da pessoa seja privada."""
    db = get_db()
    user = current_user()
    got = unlocked(db, user["id"]).get(slug)
    if slug not in ACHIEVEMENT_BY_SLUG or not got:
        abort(404)
    token = _card_signer().dumps([user["id"], slug])
    m = medal(slug)
    return jsonify(url=url_for("achievements.public_card", token=token), title=f"Conquista: {m['title']}",
                   text=m["text"], kind="Conquista",
                   message=f"Desbloqueei a conquista \u201c{m['title']}\u201d na Bíblia de Bolso. {m['text']}")


@bp.get("/conquista/<token>")
def public_card(token):
    from itsdangerous import BadData
    try:
        user_id, slug = _card_signer().loads(token)
    except (BadData, ValueError, TypeError):
        abort(404)
    db = get_db()
    got = unlocked(db, user_id).get(slug)
    row = db.execute("""SELECT u.name, u.disabled, p.display_name FROM users u LEFT JOIN user_profiles p ON p.user_id=u.id
                        WHERE u.id=?""", (user_id,)).fetchone()
    if not got or row is None or row["disabled"] or slug not in ACHIEVEMENT_BY_SLUG:
        abort(404)
    name = (row["display_name"] or row["name"] or "Alguém").split()[0]
    viewer = current_user()
    return render_template("conquista_publica.html", m=medal(slug), day=got["day"], name=name,
                           mine=bool(viewer and viewer["id"] == user_id))


@bp.post("/jornada/compartilhei")
def shared_outside():
    """A folha de Compartilhar avisa quando algo saiu pelo WhatsApp, por link ou por outro app."""
    import journey
    user = current_user()
    if user is None or user["disabled"]:
        return ("", 204)
    payload = request.get_json(silent=True) or request.form
    channel = payload.get("canal")
    path = (payload.get("url") or "")[:300]
    if channel not in OUTSIDE_CHANNELS or not path.startswith("/") or path.startswith("//"):
        return jsonify(ok=False), 400
    db = get_db()
    today = journey.today().isoformat()
    if db.execute("SELECT count(*) FROM share_log WHERE user_id=? AND day=?", (user["id"], today)).fetchone()[0] < OUTSIDE_PER_DAY:
        run_batch(db, [("INSERT OR IGNORE INTO share_log(user_id, day, channel, path, created) VALUES(?,?,?,?,?)",
                        (user["id"], today, channel, path, int(time.time())))])
        try:
            sync()
        except Exception:  # pragma: no cover - contar um compartilhamento nunca pode dar erro na tela
            import logging
            logging.getLogger(__name__).exception("falha ao checar conquistas de compartilhamento")
    return jsonify(ok=True)


@bp.post("/jornada/conquistas/<slug>/fixar")
@login_required
def pin(slug):
    db = get_db()
    user = current_user()
    if slug not in unlocked(db, user["id"]):
        abort(403)
    pinned = prefs(db, user["id"])["pinned"]
    if slug in pinned:
        pinned.remove(slug)
        message = "Conquista retirada do perfil."
    elif len(pinned) >= MAX_PINNED:
        flash(f"Você já fixou {MAX_PINNED}. Retire uma antes de fixar outra.", "toast")
        return redirect(url_for("achievements.detail", slug=slug), code=303)
    else:
        pinned.append(slug)
        message = "Conquista fixada no perfil."
    run_batch(db, [("INSERT INTO journey_prefs(user_id, pinned) VALUES(?,?) ON CONFLICT(user_id) DO UPDATE SET pinned=excluded.pinned",
                    (user["id"], ",".join(pinned)))])
    flash(message, "toast")
    return redirect(url_for("achievements.detail", slug=slug), code=303)


@bp.route("/jornada/vitrine", methods=["GET", "POST"])
@login_required
def showcase():
    db = get_db()
    user = current_user()
    sync(announce=False)
    st = state()
    if request.method == "POST":
        level_n = st["level"]["number"]
        title_level = request.form.get("titulo", type=int) or level_n
        mascot = request.form.get("mascote") or st["level"]["mascot"]
        allowed = {LEVELS[i][2] for i in range(level_n)}
        if not 1 <= title_level <= level_n or mascot not in allowed:
            abort(403)
        visibility = request.form.get("visibilidade") if request.form.get("visibilidade") in VISIBILITY else "amigos"
        run_batch(db, [("""INSERT INTO journey_prefs(user_id, title_level, mascot, visibility) VALUES(?,?,?,?)
                           ON CONFLICT(user_id) DO UPDATE SET title_level=excluded.title_level, mascot=excluded.mascot,
                           visibility=excluded.visibility""", (user["id"], title_level, mascot, visibility))])
        flash("Vitrine salva.", "toast")
        return redirect(url_for("achievements.showcase"), code=303)
    return render_template("vitrine.html", st=st, levels=LEVELS, mascots=MASCOTS, visibility=VISIBILITY)


__all__ = ["bp", "init_achievements", "sync", "after_award", "after_social", "state", "public_showcase", "week_strip",
           "decorate_posts", "describe_ref", "flame_stage", "level_for_points", "STREAK_MILESTONES"]
