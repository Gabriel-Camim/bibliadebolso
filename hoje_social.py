"""Hoje compartilhado: o versículo do dia vivido com amigos e grupos.

- Quem leu: amigos que marcaram o versículo do dia como lido (cada um pode deixar de mostrar).
- Reflexão do dia: uma frase por pessoa por dia sobre o versículo, vista pelos amigos e, se a pessoa quiser,
  também pelo grupo que ela escolher. Amigos e membros dizem "Amém".
- No grupo: quantos membros leram hoje e as reflexões levadas ao grupo.

O cartão do Hoje chega por fetch (/comunidade/hoje/parte) para a página Hoje continuar com uma ida ao banco.
"""
import time

from flask import abort, flash, jsonify, redirect, render_template, request, url_for

import friends
import social
from accounts import current_user, login_required
from core import get_db

BODY_MAX = 280
READERS_SHOWN = 6


def _now():
    return int(time.time())


def init(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS daily_reflections (
            id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            day TEXT NOT NULL, verse_id INTEGER, body TEXT NOT NULL, group_id INTEGER REFERENCES groups(id) ON DELETE SET NULL,
            created INTEGER NOT NULL, hidden INTEGER NOT NULL DEFAULT 0, UNIQUE(user_id, day)
        );
        CREATE INDEX IF NOT EXISTS daily_reflections_day ON daily_reflections(day, hidden);
        CREATE TABLE IF NOT EXISTS daily_reflection_amens (
            reflection_id INTEGER NOT NULL REFERENCES daily_reflections(id) ON DELETE CASCADE,
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, created INTEGER NOT NULL, PRIMARY KEY(reflection_id, user_id)
        );
    """)


def _today():
    import journey
    return journey.today().isoformat()


def _verse():
    import journey
    return journey.daily_verse()


def _open(db, user):
    """Pode participar: comunidade visível, data de nascimento informada e 16+."""
    from community import visible
    if not user or not visible():
        return False
    birth = friends.prefs(db, user["id"])["birthdate"]
    return bool(birth) and friends.age(birth) >= friends.MIN_AGE


# Reflexão `r` visível para o usuário `?` (recebe o id 5 vezes).
_VISIBLE = """r.hidden=0 AND (r.user_id=? OR EXISTS (SELECT 1 FROM friend_edges e WHERE e.u=r.user_id AND e.f=?)
              OR (r.group_id IS NOT NULL AND EXISTS (SELECT 1 FROM group_members gm WHERE gm.group_id=r.group_id AND gm.user_id=?)))
              AND NOT EXISTS (SELECT 1 FROM user_blocks k WHERE (k.blocker_id=? AND k.blocked_id=r.user_id) OR (k.blocker_id=r.user_id AND k.blocked_id=?))"""

_SELECT = """SELECT r.id, r.user_id, r.body, r.group_id, r.created, COALESCE(NULLIF(pr.display_name,''), u.name) AS name, pr.handle,
             pr.avatar_version AS av, g.name AS group_name, g.slug AS group_slug,
             (SELECT count(*) FROM daily_reflection_amens a WHERE a.reflection_id=r.id) AS amens,
             (SELECT count(*) FROM daily_reflection_amens a WHERE a.reflection_id=r.id AND a.user_id=?) AS amened
             FROM daily_reflections r JOIN users u ON u.id=r.user_id LEFT JOIN user_profiles pr ON pr.user_id=r.user_id
             LEFT JOIN groups g ON g.id=r.group_id"""


def _shares(db, user_id):
    row = db.execute("SELECT share_today FROM social_prefs WHERE user_id=?", (user_id,)).fetchone()
    return True if row is None or row[0] is None else bool(row[0])


def friend_readers(db, me, day):
    """Amigos que leram o versículo do dia e mostram isso aos amigos."""
    return db.execute("""SELECT u.id, COALESCE(NULLIF(pr.display_name,''), u.name) AS name, pr.handle, pr.avatar_version AS av
                         FROM journey_events je JOIN users u ON u.id=je.user_id LEFT JOIN user_profiles pr ON pr.user_id=u.id
                         LEFT JOIN social_prefs sp ON sp.user_id=u.id
                         WHERE je.day=? AND je.kind='verse_read' AND coalesce(sp.share_today,1)=1 AND u.disabled=0
                           AND je.user_id IN (SELECT f FROM friend_edges WHERE u=?)
                           AND NOT EXISTS (SELECT 1 FROM user_blocks k WHERE (k.blocker_id=? AND k.blocked_id=u.id) OR (k.blocker_id=u.id AND k.blocked_id=?))
                         ORDER BY je.rowid DESC LIMIT 60""", (day, me, me, me)).fetchall()


def context(db, user):
    day = _today()
    me = user["id"]
    readers = friend_readers(db, me, day)
    rows = db.execute(f"{_SELECT} WHERE r.day=? AND {_VISIBLE} ORDER BY (r.user_id=?) DESC, r.id DESC LIMIT 40",
                      (me, day, me, me, me, me, me, me)).fetchall()
    mine = next((r for r in rows if r["user_id"] == me), None)
    groups = db.execute("""SELECT g.id, g.name, g.slug FROM group_members m JOIN groups g ON g.id=m.group_id
                           WHERE m.user_id=? AND g.hidden=0 ORDER BY g.name LIMIT 20""", (me,)).fetchall()
    has_friends = bool(db.execute("SELECT 1 FROM friend_edges WHERE u=? LIMIT 1", (me,)).fetchone())
    read_today = bool(db.execute("SELECT 1 FROM journey_events WHERE user_id=? AND day=? AND kind='verse_read'", (me, day)).fetchone())
    return {"verse": _verse(), "readers": readers[:READERS_SHOWN], "readers_total": len(readers),
            "reflections": [r for r in rows if r["user_id"] != me], "mine": mine, "groups": groups,
            "has_friends": has_friends, "read_today": read_today, "sharing": _shares(db, me), "body_max": BODY_MAX,
            "reasons": social.REPORT_REASONS}


def group_today(group_id):
    """Bloco "Hoje no grupo": só para membros (a página do grupo chama quando a pessoa participa)."""
    user = current_user()
    db = get_db()
    if not user or not db.execute("SELECT 1 FROM group_members WHERE group_id=? AND user_id=?", (group_id, user["id"])).fetchone():
        return None
    day = _today()
    read = db.execute("""SELECT count(*) FROM journey_events je JOIN group_members m ON m.user_id=je.user_id AND m.group_id=?
                         LEFT JOIN social_prefs sp ON sp.user_id=je.user_id
                         WHERE je.day=? AND je.kind='verse_read' AND coalesce(sp.share_today,1)=1""", (group_id, day)).fetchone()[0]
    me = user["id"]
    rows = db.execute(f"""{_SELECT} WHERE r.day=? AND r.group_id=? AND r.hidden=0
                          AND NOT EXISTS (SELECT 1 FROM user_blocks k WHERE (k.blocker_id=? AND k.blocked_id=r.user_id) OR (k.blocker_id=r.user_id AND k.blocked_id=?))
                          ORDER BY r.id DESC LIMIT 6""", (me, day, group_id, me, me)).fetchall()
    return {"verse": _verse(), "read": read, "reflections": rows}


@social.bp.get("/comunidade/hoje/parte")
def hoje_part():
    """Cartão "Hoje com os amigos" da página Hoje (HTML parcial, carregado por fetch)."""
    db = get_db()
    user = current_user()
    if not user:
        return "", 204
    from community import visible
    if not visible():
        return "", 204
    birth = friends.prefs(db, user["id"])["birthdate"]
    if not birth:
        return render_template("_hoje_social.html", ask_age=True)
    if friends.age(birth) < friends.MIN_AGE:
        return "", 204
    return render_template("_hoje_social.html", **context(db, user))


def _back():
    return redirect(social._safe_back(url_for("journey.hoje")) + "#hoje-amigos", code=303)


@social.bp.post("/comunidade/hoje/reflexao")
@login_required
def hoje_reflect():
    social.gate()
    db = get_db()
    user = current_user()
    if not _open(db, user):
        abort(403)
    day = _today()
    if request.form.get("acao") == "apagar":
        with db:
            db.execute("DELETE FROM daily_reflections WHERE user_id=? AND day=?", (user["id"], day))
        flash("Reflexão apagada.")
        return _back()
    body = social._text(request.form.get("body"), BODY_MAX)
    if not body:
        flash("Escreva uma frase sobre o versículo.")
        return _back()
    group_id = None
    slug = request.form.get("grupo") or ""
    if slug:
        row = db.execute("""SELECT g.id FROM groups g JOIN group_members m ON m.group_id=g.id AND m.user_id=?
                            WHERE g.slug=? AND g.hidden=0""", (user["id"], slug)).fetchone()
        if row is None:
            abort(403)
        group_id = row[0]
    with db:
        db.execute("""INSERT INTO daily_reflections(user_id,day,verse_id,body,group_id,created) VALUES(?,?,?,?,?,?)
                      ON CONFLICT(user_id, day) DO UPDATE SET body=excluded.body, group_id=excluded.group_id""",
                   (user["id"], day, _verse()["id"], body, group_id, _now()))
    flash("Reflexão compartilhada com seus amigos" + (" e o grupo." if group_id else "."))
    return _back()


@social.bp.post("/comunidade/hoje/reflexao/<int:reflection_id>/amem")
@login_required
def hoje_amen(reflection_id):
    social.gate()
    db = get_db()
    user = current_user()
    if not _open(db, user):
        abort(403)
    me = user["id"]
    row = db.execute(f"SELECT r.id, r.user_id FROM daily_reflections r WHERE r.id=? AND {_VISIBLE}",
                     (reflection_id, me, me, me, me, me)).fetchone()
    if row is None:
        abort(404)
    with db:
        if db.execute("SELECT 1 FROM daily_reflection_amens WHERE reflection_id=? AND user_id=?", (reflection_id, me)).fetchone():
            db.execute("DELETE FROM daily_reflection_amens WHERE reflection_id=? AND user_id=?", (reflection_id, me))
            on = False
        else:
            db.execute("INSERT INTO daily_reflection_amens(reflection_id,user_id,created) VALUES(?,?,?)", (reflection_id, me, _now()))
            on = True
            if not db.execute("SELECT 1 FROM notifications WHERE user_id=? AND kind='hoje_amem' AND actor_id=? AND ref=?",
                              (row["user_id"], me, reflection_id)).fetchone():
                friends.notify(db, row["user_id"], "hoje_amem", me, reflection_id)
    count = db.execute("SELECT count(*) FROM daily_reflection_amens WHERE reflection_id=?", (reflection_id,)).fetchone()[0]
    if request.headers.get("X-Requested-With") == "fetch":
        return jsonify(ok=True, on=on, count=count)
    return _back()


@social.bp.post("/comunidade/hoje/privacidade")
@login_required
def hoje_privacy():
    social.gate()
    db = get_db()
    user = current_user()
    on = request.form.get("mostrar") == "1"
    friends.set_pref(db, user["id"], "share_today", 1 if on else 0)
    flash("Seus amigos voltam a ver quando você lê o versículo do dia." if on else "Pronto. Seus amigos não veem mais quando você lê o versículo do dia.")
    return _back()


social.bp.add_app_template_global(group_today, "group_today")
