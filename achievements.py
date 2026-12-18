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

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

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
"""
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
    }
    for key in ("cards", "mastered", "notes", "posts", "friends", "amens_given", "prayers_given"):
        stats[key] = int(extra.get(key, 0) or 0)
    return stats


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

def _extra_counts(db, user_id):
    """Contagens fora dos eventos numa só viagem. Comunidade: só o que a pessoa oferece."""
    statements = [
        ("SELECT count(*), coalesce(sum(box>=5),0) FROM memo_cards WHERE user_id=?", (user_id,)),
        ("SELECT count(*) FROM trail_notes WHERE user_id=? AND body<>''", (user_id,)),
        ("SELECT count(*) FROM posts WHERE user_id=? AND hidden=0 AND kind<>'marco'", (user_id,)),
        ("SELECT count(*) FROM friend_edges WHERE u=?", (user_id,)),
        ("""SELECT coalesce(sum(p.kind<>'oracao'),0), coalesce(sum(p.kind='oracao'),0) FROM post_likes l JOIN posts p ON p.id=l.post_id
            WHERE l.user_id=? AND p.user_id<>?""", (user_id, user_id)),
    ]
    try:
        cards, notes, posts, friends_n, likes = query_many(db, statements)
    except Exception:           # bancos sem as tabelas da comunidade (testes antigos, homologação parcial)
        cards = db.execute(statements[0][0], statements[0][1])
        notes = db.execute(statements[1][0], statements[1][1])
        posts = friends_n = likes = None
    c = cards.fetchone()
    result = {"cards": c[0], "mastered": c[1], "notes": notes.fetchone()[0]}
    if posts is not None:
        result["posts"] = posts.fetchone()[0]
        result["friends"] = friends_n.fetchone()[0]
        amens, prayers = likes.fetchone()
        result.update(amens_given=amens, prayers_given=prayers)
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
    if not new:
        if not my_prefs["backfilled"]:
            run_batch(db, [("INSERT INTO journey_prefs(user_id, backfilled) VALUES(?,1) ON CONFLICT(user_id) DO UPDATE SET backfilled=1",
                            (user["id"],))])
        return []
    before = level_for_points(points_of(have))
    if not my_prefs["backfilled"]:
        # Primeira vez com o novo sistema: datas reais, sem aviso. O que foi alcançado hoje ainda merece aviso.
        dates = _backfill_dates(data["events"], extra, new, today)
        statements = [("INSERT OR IGNORE INTO user_achievements(user_id, slug, unlocked_at, source) VALUES(?,?,?,?)",
                       (user["id"], slug, day, "ao_vivo" if day == today.isoformat() else "retroativo"))
                      for slug, day in dates.items()]
        statements.append(("INSERT INTO journey_prefs(user_id, backfilled) VALUES(?,1) ON CONFLICT(user_id) DO UPDATE SET backfilled=1",
                           (user["id"],)))
        run_batch(db, statements)
        fresh = [s for s, day in dates.items() if day == today.isoformat()]
        before = level_for_points(points_of(set(have) | {s for s, d in dates.items() if d != today.isoformat()}))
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
    """Lista por categoria, com progresso real e a data de cada conquista alcançada."""
    groups = []
    for slug, name, icon, shape in CATEGORIES:
        items = []
        for a_slug, title, text, category, tier, key, need in ACHIEVEMENTS:
            if category != slug:
                continue
            value = min(stats.get(key, 0), need)
            got = have.get(a_slug)
            items.append({"slug": a_slug, "title": title, "text": text, "tier": tier, "tier_name": TIERS[tier][0],
                          "points": TIERS[tier][1], "icon": icon, "shape": shape, "have": bool(got),
                          "day": got["day"] if got else None, "value": value, "need": need,
                          "pct": 100 if got else round(100 * value / need)})
        groups.append({"slug": slug, "name": name, "icon": icon, "items": items,
                       "have": sum(i["have"] for i in items)})
    return groups


def highlights(groups, limit=4):
    """As alcançadas mais recentes e as mais perto de sair, para a página da jornada."""
    items = [i for grp in groups for i in grp["items"]]
    recent = sorted((i for i in items if i["have"]), key=lambda i: i["day"], reverse=True)[:limit]
    near = sorted((i for i in items if not i["have"]), key=lambda i: -i["pct"])[:limit]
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
    _c, cname, icon, shape = CATEGORY_BY_SLUG[category]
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
    today = journey.today().isoformat()
    recent = sorted((dict(medal(s), day=v["day"]) for s, v in st["have"].items() if s in ACHIEVEMENT_BY_SLUG and v["source"] == "ao_vivo"),
                    key=lambda m: m["day"], reverse=True)[:3]
    return render_template("conquistas.html", st=st, groups=groups, recent=recent, today=today,
                           shared=shared_refs(db, current_user()["id"]), sharing_on=_community_ready(),
                           shareable=SHAREABLE_TIERS, levels=LEVELS, mascots=MASCOTS)


@bp.get("/jornada/conquistas/<slug>")
@login_required
def detail(slug):
    import journey
    if slug not in ACHIEVEMENT_BY_SLUG:
        abort(404)
    db = get_db()
    st = state()
    stats = compute_stats(st["journey"]["events"], journey.today(), _extra_counts(db, current_user()["id"]))
    item = next(i for grp in catalog(stats, st["have"]) for i in grp["items"] if i["slug"] == slug)
    return render_template("conquista.html", st=st, item=item, sharing_on=_community_ready(),
                           shared=shared_refs(db, current_user()["id"]), shareable=SHAREABLE_TIERS, max_pinned=MAX_PINNED)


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
