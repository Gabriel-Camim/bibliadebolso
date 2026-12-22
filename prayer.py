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
    CREATE TABLE IF NOT EXISTS prayer_prayed (
        request_id INTEGER NOT NULL REFERENCES prayer_requests(id) ON DELETE CASCADE,
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        at INTEGER NOT NULL,
        PRIMARY KEY (request_id, user_id)
    );
"""


def init_prayer(db):
    db.executescript(DDL)
    import prayer_personal
    prayer_personal.init(db)


# ───────────────────────── Sala e presença ─────────────────────────

def _prune(now):
    for key in [k for k, seen in _present.items() if now - seen > PRESENCE_TTL]:
        del _present[key]


def present_count(room=""):
    """Quantos oram agora. room "" é a sala geral; "igreja:<id>" é a sala da reunião de oração de uma igreja."""
    _prune(time.time())
    return sum(1 for (r, _) in _present if r == room)


def _church_room(slug):
    """A igreja da sala (?igreja=slug), se existir e for visível; None para a sala geral."""
    if not slug or not re.fullmatch(r"[a-z0-9-]{1,80}", slug):
        return None
    db = get_db()
    row = db.execute("""SELECT g.id, g.slug, g.name FROM groups g JOIN church_profiles c ON c.group_id=g.id
                        WHERE g.slug=? AND g.hidden=0 AND c.status<>'suspensa'""", (slug,)).fetchone()
    return dict(row) if row else None


@bp.get("/oracao")
def room():
    import prayer_social
    user = current_user()
    church = _church_room(request.args.get("igreja", ""))
    room_key = f"igreja:{church['id']}" if church else ""
    data = {"requests": [], "answered": [], "targets": [], "live": None, "joined": False}
    db = get_db()
    if church:
        data["live"] = prayer_social.live_meeting(db, church["id"])
    if prayer_social.can_join(user):
        data.update(joined=True, requests=prayer_social.requests_for(db, user, church["id"] if church else None),
                    answered=prayer_social.answered_for(db, user, church["id"] if church else None),
                    targets=prayer_social.post_targets(db, user))
    import prayer_personal
    guided = request.args.get("guiada", type=int)
    return render_template("oracao.html", together=present_count(room_key), church=church, room_key=room_key,
                           guide=prayer_personal.guide_data(db, user), guided=guided if guided in prayer_personal.GUIDED else None,
                           guided_options=prayer_personal.GUIDED, **data)


@bp.post("/oracao/presenca")
def presence():
    """Sinal de quem escolheu orar junto. Sem conta, sem IP guardado: só um código aleatório na memória."""
    payload = request.get_json(silent=True) or {}
    token = str(payload.get("token", ""))
    room = str(payload.get("room", ""))
    room = room if re.fullmatch(r"(igreja:\d{1,9})?", room) else ""
    now = time.time()
    _prune(now)
    if re.fullmatch(r"[a-z0-9]{16,32}", token):
        if payload.get("leave"):
            _present.pop((room, token), None)
        elif (room, token) in _present or len(_present) < 5000:
            _present[(room, token)] = now
    return jsonify(n=present_count(room))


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
    return render_template("oracao_grupo.html", group=group, people=people, requests=requests_, me=user,
                           is_owner=group["owner_id"] == user["id"], first_name=_first_name, request_max=REQUEST_MAX,
                           max_people=GROUP_MAX_MEMBERS, invite=url_for("prayer.group", code=group["code"], _external=True))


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
    db = get_db()
    fresh = secrets.token_hex(8)
    with db:
        removed = db.execute("DELETE FROM prayer_members WHERE group_id=? AND user_id=?", (group["id"], member_id)).rowcount
        if removed:
            # Quem foi tirado ainda tem o link antigo: sem trocar o convite, bastaria tocar em "Entrar" para voltar
            # e ler de novo os pedidos do grupo. Quem continua no grupo chega pela lista de grupos, que usa o código novo.
            db.execute("UPDATE prayer_groups SET code=? WHERE id=?", (fresh, group["id"]))
    if not removed:
        return redirect(url_for("prayer.group", code=code), code=303)
    flash("Pessoa tirada do grupo. O link de convite mudou: o antigo não funciona mais.")
    return redirect(url_for("prayer.group", code=fresh), code=303)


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


import prayer_personal  # noqa: E402,F401  (diário, lembrete e oração guiada, no mesmo blueprint)
