"""Ambiente de oração, vela de presença e grupos privados de oração.

A sala continua sem conta e sem coleta: quem quiser "orar junto" manda, enquanto a página está aberta, um sinal com um
código aleatório que só existe na memória do servidor e some em um minuto; o que se vê é só um número.
Os grupos (até 10 pessoas, só com convite) guardam pedidos de oração visíveis apenas aos membros.
"""
import re
import secrets
import time

from flask import Blueprint, abort, current_app, flash, jsonify, redirect, render_template, request, url_for

from accounts import current_user, login_required
from core import get_db, write_one
from gifts import _clean

bp = Blueprint("prayer", __name__)

GROUP_MAX_MEMBERS = 10
GROUPS_PER_PERSON = 5
REQUEST_MAX = 400
REQUESTS_SHOWN = 60
REQUESTS_PER_HOUR = 6
PRESENCE_TTL = 75           # segundos sem sinal e a pessoa deixa de contar
_present = {}               # código aleatório -> último sinal (só na memória)
_posts = {}

DDL = """
    CREATE TABLE IF NOT EXISTS prayer_groups (
        id INTEGER PRIMARY KEY,
        code TEXT NOT NULL UNIQUE,
        name TEXT NOT NULL,
        owner_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
        created_at INTEGER NOT NULL
    );
    CREATE TABLE IF NOT EXISTS prayer_members (
        group_id INTEGER NOT NULL REFERENCES prayer_groups(id) ON DELETE CASCADE,
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        joined_at INTEGER NOT NULL,
        PRIMARY KEY (group_id, user_id)
    );
    CREATE INDEX IF NOT EXISTS prayer_member_user ON prayer_members(user_id);
    CREATE TABLE IF NOT EXISTS prayer_requests (
        id INTEGER PRIMARY KEY,
        group_id INTEGER NOT NULL REFERENCES prayer_groups(id) ON DELETE CASCADE,
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        body TEXT NOT NULL,
        created_at INTEGER NOT NULL,
        answered_at INTEGER
    );
    CREATE INDEX IF NOT EXISTS prayer_request_group ON prayer_requests(group_id, created_at DESC);
    CREATE TABLE IF NOT EXISTS prayer_group_trails (
        group_id INTEGER PRIMARY KEY REFERENCES prayer_groups(id) ON DELETE CASCADE,
        plan_slug TEXT NOT NULL,
        started_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
        started_at INTEGER NOT NULL
    );
    CREATE TABLE IF NOT EXISTS prayer_group_trail_joins (
        group_id INTEGER NOT NULL REFERENCES prayer_groups(id) ON DELETE CASCADE,
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        joined_at INTEGER NOT NULL,
        PRIMARY KEY (group_id, user_id)
    );
    CREATE TABLE IF NOT EXISTS prayer_prayed (
        request_id INTEGER NOT NULL REFERENCES prayer_requests(id) ON DELETE CASCADE,
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        at INTEGER NOT NULL,
        PRIMARY KEY (request_id, user_id)
    );
"""


def init_prayer(db):
    db.executescript(DDL)


# ───────────────────────── Sala e presença ─────────────────────────

def _prune(now):
    for key in [k for k, seen in _present.items() if now - seen > PRESENCE_TTL]:
        del _present[key]


def present_count():
    _prune(time.time())
    return len(_present)


@bp.get("/oracao")
def room():
    return render_template("oracao.html", together=present_count())


@bp.post("/oracao/presenca")
def presence():
    """Sinal de quem escolheu orar junto. Sem conta, sem IP guardado: só um código aleatório na memória."""
    payload = request.get_json(silent=True) or {}
    token = str(payload.get("token", ""))
    now = time.time()
    _prune(now)
    if re.fullmatch(r"[a-z0-9]{16,32}", token):
        if payload.get("leave"):
            _present.pop(token, None)
        elif token in _present or len(_present) < 5000:
            _present[token] = now
    return jsonify(n=len(_present))


# ───────────────────────── Grupos ─────────────────────────

def _first_name(name):
    return (name or "").split(" ")[0] or "Alguém"


MISSES_PER_HOUR = 15


def _too_many_misses(user_id, add=False):
    """Adivinhar o convite de um grupo de oração é a única forma de entrar sem ser chamado; limita as tentativas."""
    now = time.time()
    misses = current_app.extensions.setdefault("prayer_misses", {})      # user_id -> instantes dos códigos errados
    recent = [t for t in misses.get(user_id, []) if now - t < 3600]
    if add:
        recent.append(now)
    misses[user_id] = recent
    if len(misses) > 5000:
        for key in [k for k, v in misses.items() if not v or now - v[-1] > 3600]:
            misses.pop(key, None)
    return len(recent) >= MISSES_PER_HOUR


def _group_for(code, user, *, member_required=True):
    if _too_many_misses(user["id"]):
        abort(429, description="Muitas tentativas com códigos que não existem. Tente de novo mais tarde.")
    group = get_db().execute("SELECT * FROM prayer_groups WHERE code=?", (code.lower(),)).fetchone()
    if group is None:
        _too_many_misses(user["id"], add=True)
        abort(404)
    member = get_db().execute("SELECT 1 FROM prayer_members WHERE group_id=? AND user_id=?",
                              (group["id"], user["id"])).fetchone()
    if member_required and member is None:
        abort(404)
    return group, bool(member)


def _members(group_id):
    return get_db().execute("""SELECT u.id, u.name FROM prayer_members m JOIN users u ON u.id=m.user_id
                               WHERE m.group_id=? ORDER BY m.joined_at, u.id""", (group_id,)).fetchall()


def _join(group, user):
    db = get_db()
    if db.execute("SELECT 1 FROM prayer_members WHERE group_id=? AND user_id=?", (group["id"], user["id"])).fetchone():
        return True
    if db.execute("SELECT COUNT(*) FROM prayer_members WHERE group_id=?", (group["id"],)).fetchone()[0] >= GROUP_MAX_MEMBERS:
        flash(f"Este grupo já tem {GROUP_MAX_MEMBERS} pessoas.")
        return False
    if db.execute("SELECT COUNT(*) FROM prayer_members WHERE user_id=?", (user["id"],)).fetchone()[0] >= GROUPS_PER_PERSON:
        flash(f"Você já participa de {GROUPS_PER_PERSON} grupos. Saia de um para entrar em outro.")
        return False
    write_one("INSERT INTO prayer_members(group_id,user_id,joined_at) VALUES(?,?,?) ON CONFLICT DO NOTHING",
              (group["id"], user["id"], int(time.time())))
    return True


@bp.get("/oracao/grupos")
@login_required
def groups():
    user = current_user()
    rows = get_db().execute("""SELECT g.code, g.name, (SELECT COUNT(*) FROM prayer_members WHERE group_id=g.id) AS people,
                                      (SELECT COUNT(*) FROM prayer_requests r WHERE r.group_id=g.id AND r.answered_at IS NULL) AS open
                               FROM prayer_groups g JOIN prayer_members m ON m.group_id=g.id WHERE m.user_id=?
                               ORDER BY m.joined_at DESC""", (user["id"],)).fetchall()
    return render_template("oracao_grupos.html", groups=rows, limit=GROUPS_PER_PERSON)


@bp.post("/oracao/grupos/novo")
@login_required
def group_new():
    user = current_user()
    name = _clean(request.form.get("name", ""), 50)
    if len(name) < 2:
        flash("Dê um nome ao grupo, por exemplo: Família Silva.")
        return redirect(url_for("prayer.groups"), code=303)
    if get_db().execute("SELECT COUNT(*) FROM prayer_members WHERE user_id=?", (user["id"],)).fetchone()[0] >= GROUPS_PER_PERSON:
        flash(f"Você já participa de {GROUPS_PER_PERSON} grupos. Saia de um para criar outro.")
        return redirect(url_for("prayer.groups"), code=303)
    code = secrets.token_hex(8)
    write_one("INSERT INTO prayer_groups(code,name,owner_id,created_at) VALUES(?,?,?,?)", (code, name, user["id"], int(time.time())))
    group, _ = _group_for(code, user, member_required=False)
    _join(group, user)
    return redirect(url_for("prayer.group", code=code), code=303)


def get_current_id():
    return current_user()["id"]


@bp.post("/oracao/grupos/entrar")
@login_required
def group_join_code():
    code = re.sub(r"[^a-f0-9]", "", (request.form.get("code", "").strip().lower().rsplit("/", 1)[-1]))
    row = get_db().execute("SELECT 1 FROM prayer_groups WHERE code=?", (code,)).fetchone() if code else None
    if _too_many_misses(get_current_id()):
        abort(429, description="Muitas tentativas com códigos que não existem. Tente de novo mais tarde.")
    if row is None:
        _too_many_misses(get_current_id(), add=True)
        flash("Não achei esse grupo. Confira o código do convite.")
        return redirect(url_for("prayer.groups"), code=303)
    return redirect(url_for("prayer.group", code=code), code=303)


@bp.get("/oracao/grupos/<code>")
@login_required
def group(code):
    user = current_user()
    group, member = _group_for(code, user, member_required=False)
    people = _members(group["id"])
    if not member:
        return render_template("oracao_grupo_convite.html", group=group, people=len(people), full=len(people) >= GROUP_MAX_MEMBERS)
    requests_ = get_db().execute("""SELECT r.id, r.body, r.created_at, r.answered_at, r.user_id, u.name,
                                           (SELECT COUNT(*) FROM prayer_prayed p WHERE p.request_id=r.id) AS prayed,
                                           EXISTS(SELECT 1 FROM prayer_prayed p WHERE p.request_id=r.id AND p.user_id=?) AS i_prayed
                                    FROM prayer_requests r JOIN users u ON u.id=r.user_id WHERE r.group_id=?
                                    ORDER BY (r.answered_at IS NOT NULL), r.created_at DESC, r.id DESC LIMIT ?""",
                                 (user["id"], group["id"], REQUESTS_SHOWN)).fetchall()
    import reading_plans
    trail_row = get_db().execute("SELECT plan_slug FROM prayer_group_trails WHERE group_id=?", (group["id"],)).fetchone()
    trail = None
    if trail_row and trail_row["plan_slug"] in reading_plans.PLANS:
        plan = reading_plans.PLANS[trail_row["plan_slug"]]
        total = len(plan.readings)
        keys = [r.key for r in plan.readings]
        marks = ",".join("?" * len(keys))
        # Só aparece o progresso de quem escolheu participar da trilha do grupo.
        rows = get_db().execute(f"""SELECT u.id, u.name,
                   (SELECT COUNT(*) FROM reading_plan_days d WHERE d.user_id=u.id AND d.plan_slug=? AND d.reading_key IN ({marks})) AS done
                   FROM prayer_group_trail_joins j JOIN users u ON u.id=j.user_id WHERE j.group_id=? ORDER BY done DESC, j.joined_at""",
                                (plan.slug, *keys, group["id"])).fetchall()
        trail = {"plan": plan, "total": total, "people": rows, "joined": any(r["id"] == user["id"] for r in rows)}
    return render_template("oracao_grupo.html", trail=trail, group=group, people=people, requests=requests_, me=user,
                           is_owner=group["owner_id"] == user["id"], first_name=_first_name, request_max=REQUEST_MAX,
                           max_people=GROUP_MAX_MEMBERS, invite=url_for("prayer.group", code=group["code"], _external=True))


@bp.post("/oracao/grupos/<code>/trilha")
@login_required
def group_trail(code):
    """Escolhe a trilha que o grupo faz junto. Qualquer membro começa; só o dono troca ou encerra."""
    import reading_plans
    user = current_user()
    group, _ = _group_for(code, user)
    slug = request.form.get("slug", "")
    if request.form.get("action") == "stop":
        if group["owner_id"] != user["id"]:
            abort(403)
        write_one("DELETE FROM prayer_group_trails WHERE group_id=?", (group["id"],))
        write_one("DELETE FROM prayer_group_trail_joins WHERE group_id=?", (group["id"],))
        flash("Trilha do grupo encerrada.")
        return redirect(url_for("prayer.group", code=code), code=303)
    if slug not in reading_plans.PLANS:
        abort(404)
    current = get_db().execute("SELECT 1 FROM prayer_group_trails WHERE group_id=?", (group["id"],)).fetchone()
    if current and group["owner_id"] != user["id"]:
        abort(403, description="O grupo já faz uma trilha. Só quem criou o grupo pode trocá-la.")
    now = int(time.time())
    if current:
        write_one("DELETE FROM prayer_group_trail_joins WHERE group_id=?", (group["id"],))
    write_one("INSERT OR REPLACE INTO prayer_group_trails(group_id,plan_slug,started_by,started_at) VALUES(?,?,?,?)",
              (group["id"], slug, user["id"], now))
    write_one("INSERT OR IGNORE INTO prayer_group_trail_joins(group_id,user_id,joined_at) VALUES(?,?,?)", (group["id"], user["id"], now))
    flash("Trilha escolhida. Cada pessoa participa quando quiser.")
    return redirect(url_for("prayer.group", code=code), code=303)


@bp.post("/oracao/grupos/<code>/trilha/participar")
@login_required
def group_trail_join(code):
    user = current_user()
    group, _ = _group_for(code, user)
    if not get_db().execute("SELECT 1 FROM prayer_group_trails WHERE group_id=?", (group["id"],)).fetchone():
        abort(404)
    if request.form.get("action") == "leave":
        write_one("DELETE FROM prayer_group_trail_joins WHERE group_id=? AND user_id=?", (group["id"], user["id"]))
    else:
        write_one("INSERT OR IGNORE INTO prayer_group_trail_joins(group_id,user_id,joined_at) VALUES(?,?,?)",
                  (group["id"], user["id"], int(time.time())))
    return redirect(url_for("prayer.group", code=code), code=303)


@bp.post("/oracao/grupos/<code>/entrar")
@login_required
def group_join(code):
    user = current_user()
    group, _ = _group_for(code, user, member_required=False)
    ok = _join(group, user)
    return redirect(url_for("prayer.group", code=code) if ok else url_for("prayer.groups"), code=303)


@bp.post("/oracao/grupos/<code>/sair")
@login_required
def group_leave(code):
    user = current_user()
    group, _ = _group_for(code, user)
    write_one("DELETE FROM prayer_members WHERE group_id=? AND user_id=?", (group["id"], user["id"]))
    write_one("DELETE FROM prayer_group_trail_joins WHERE group_id=? AND user_id=?", (group["id"], user["id"]))
    remaining = get_db().execute("SELECT user_id FROM prayer_members WHERE group_id=? ORDER BY joined_at LIMIT 1", (group["id"],)).fetchone()
    if remaining is None:
        write_one("DELETE FROM prayer_groups WHERE id=?", (group["id"],))
    elif group["owner_id"] == user["id"]:
        write_one("UPDATE prayer_groups SET owner_id=? WHERE id=?", (remaining[0], group["id"]))
    flash("Você saiu do grupo.")
    return redirect(url_for("prayer.groups"), code=303)


@bp.post("/oracao/grupos/<code>/membro/<int:member_id>/remover")
@login_required
def group_remove_member(code, member_id):
    user = current_user()
    group, _ = _group_for(code, user)
    if group["owner_id"] != user["id"] or member_id == user["id"]:
        abort(403)
    write_one("DELETE FROM prayer_members WHERE group_id=? AND user_id=?", (group["id"], member_id))
    write_one("DELETE FROM prayer_group_trail_joins WHERE group_id=? AND user_id=?", (group["id"], member_id))
    return redirect(url_for("prayer.group", code=code), code=303)


@bp.post("/oracao/grupos/<code>/apagar")
@login_required
def group_delete(code):
    user = current_user()
    group, _ = _group_for(code, user)
    if group["owner_id"] != user["id"]:
        abort(403)
    write_one("DELETE FROM prayer_groups WHERE id=?", (group["id"],))
    flash("Grupo apagado, com todos os pedidos.")
    return redirect(url_for("prayer.groups"), code=303)


def _request_throttled(user_id):
    now = time.time()
    recent = [t for t in _posts.get(user_id, []) if now - t < 3600]
    if len(recent) >= REQUESTS_PER_HOUR:
        _posts[user_id] = recent
        return True
    recent.append(now)
    if len(_posts) > 2000:
        _posts.clear()
    _posts[user_id] = recent
    return False


@bp.post("/oracao/grupos/<code>/pedido")
@login_required
def request_add(code):
    user = current_user()
    group, _ = _group_for(code, user)
    body = _clean(request.form.get("body", ""), REQUEST_MAX)
    if len(body) < 3:
        flash("Escreva o pedido de oração.")
    elif _request_throttled(user["id"]):
        flash("Você já fez vários pedidos agora há pouco. Tente de novo mais tarde.")
    else:
        write_one("INSERT INTO prayer_requests(group_id,user_id,body,created_at) VALUES(?,?,?,?)",
                  (group["id"], user["id"], body, int(time.time())))
    return redirect(url_for("prayer.group", code=code), code=303)


def _request_row(group, request_id):
    row = get_db().execute("SELECT * FROM prayer_requests WHERE id=? AND group_id=?", (request_id, group["id"])).fetchone()
    if row is None:
        abort(404)
    return row


@bp.post("/oracao/grupos/<code>/pedido/<int:request_id>/orei")
@login_required
def request_prayed(code, request_id):
    user = current_user()
    group, _ = _group_for(code, user)
    row = _request_row(group, request_id)
    if row["user_id"] != user["id"]:
        cursor = write_one("INSERT INTO prayer_prayed(request_id,user_id,at) VALUES(?,?,?) ON CONFLICT DO NOTHING",
                           (request_id, user["id"], int(time.time())))
        if getattr(cursor, "rowcount", 1):
            try:
                from journey import award
                award("oracao_grupo", request_id)
            except Exception:
                pass
    if request.headers.get("X-Requested-With") == "fetch":
        n = get_db().execute("SELECT COUNT(*) FROM prayer_prayed WHERE request_id=?", (request_id,)).fetchone()[0]
        return jsonify(ok=True, prayed=n)
    return redirect(url_for("prayer.group", code=code, _anchor=f"p{request_id}"), code=303)


@bp.post("/oracao/grupos/<code>/pedido/<int:request_id>/respondido")
@login_required
def request_answered(code, request_id):
    user = current_user()
    group, _ = _group_for(code, user)
    row = _request_row(group, request_id)
    if row["user_id"] != user["id"]:
        abort(403)
    write_one("UPDATE prayer_requests SET answered_at=? WHERE id=?", (None if row["answered_at"] else int(time.time()), request_id))
    return redirect(url_for("prayer.group", code=code, _anchor=f"p{request_id}"), code=303)


@bp.post("/oracao/grupos/<code>/pedido/<int:request_id>/apagar")
@login_required
def request_delete(code, request_id):
    user = current_user()
    group, _ = _group_for(code, user)
    row = _request_row(group, request_id)
    if row["user_id"] != user["id"] and group["owner_id"] != user["id"]:
        abort(403)
    write_one("DELETE FROM prayer_requests WHERE id=?", (request_id,))
    return redirect(url_for("prayer.group", code=code), code=303)
