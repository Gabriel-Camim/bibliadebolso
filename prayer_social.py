"""Oração em comunidade: pedidos das igrejas, grupos e amigos dentro da sala, pedido respondido que vira testemunho,
e a sala ao vivo na hora da reunião de oração da igreja.

Os pedidos são publicações do tipo 'oracao' (social.py): seguem a mesma visibilidade e o mesmo botão "Orar"
(que já avisa quem pediu). Aqui ficam só as consultas para a sala e o "Deus respondeu".
"""
import time
from datetime import datetime, timedelta

from flask import abort, flash, redirect, request, url_for

import friends
import social
from accounts import current_user, login_required
from core import get_db

bp = social.bp
ANSWER_MAX = 600
ROOM_REQUESTS = 30
REQUEST_WINDOW = 45 * 86400          # pedidos dos últimos 45 dias aparecem na sala
LIVE_BEFORE, LIVE_AFTER = 15 * 60, 90 * 60     # a sala da igreja abre 15 min antes e fica 1h30 depois do início


def init(db):
    have = {r["name"] for r in db.execute("PRAGMA table_info(posts)")}
    if "answered_at" not in have:
        db.execute("ALTER TABLE posts ADD COLUMN answered_at INTEGER")
    if "answer" not in have:
        db.execute("ALTER TABLE posts ADD COLUMN answer TEXT NOT NULL DEFAULT ''")


def _now():
    return int(time.time())


def can_join(user):
    """A parte social da sala é da comunidade: conta, comunidade visível e 12+ (o mesmo critério da porta de idade)."""
    if not user:
        return False
    from community import visible
    if not visible():
        return False
    birth = friends.prefs(get_db(), user["id"])["birthdate"]
    return bool(birth) and friends.age(birth) >= friends.MIN_AGE


def circles(db, user):
    """Ids dos grupos da pessoa (comunidades, páginas que segue) e das igrejas em que é membro confirmado."""
    groups = [r[0] for r in db.execute("SELECT group_id FROM group_members WHERE user_id=?", (user["id"],))]
    churches = [r[0] for r in db.execute("SELECT group_id FROM church_members WHERE user_id=? AND status='ativo'", (user["id"],))]
    return sorted(set(groups) | set(churches))


def requests_for(db, user, church_id=None, limit=ROOM_REQUESTS):
    """Pedidos abertos para a sala. Sem igreja: dos meus grupos e igrejas, dos amigos e os meus. Com igreja: só os dela."""
    since = _now() - REQUEST_WINDOW
    if church_id:
        where, args = "p.kind='oracao' AND p.answered_at IS NULL AND p.created>? AND p.group_id=?", (since, church_id)
    else:
        mine = circles(db, user)
        marks = ",".join("?" * len(mine)) or "NULL"
        where = (f"p.kind='oracao' AND p.answered_at IS NULL AND p.created>? AND (p.user_id=? OR p.group_id IN ({marks}) "
                 "OR (p.group_id IS NULL AND p.user_id IN (SELECT f FROM friend_edges WHERE u=?)))")
        args = (since, user["id"], *mine, user["id"])
    posts, _ = social._posts(db, user, where, args, limit=limit)
    # quem ainda não orou vê primeiro os pedidos com menos orações
    return sorted(posts, key=lambda p: (bool(p["liked"]), p["user_id"] == user["id"], p["likes"], -p["id"]))


def answered_for(db, user, church_id=None, limit=6):
    """Respostas recentes, para encorajar (mesma visibilidade dos pedidos)."""
    since = _now() - 60 * 86400
    if church_id:
        where, args = "p.kind='oracao' AND p.answered_at>? AND p.group_id=?", (since, church_id)
    else:
        mine = circles(db, user)
        marks = ",".join("?" * len(mine)) or "NULL"
        where = (f"p.kind='oracao' AND p.answered_at>? AND (p.user_id=? OR p.group_id IN ({marks}) "
                 "OR (p.group_id IS NULL AND p.user_id IN (SELECT f FROM friend_edges WHERE u=?)))")
        args = (since, user["id"], *mine, user["id"])
    posts, _ = social._posts(db, user, where, args, limit=limit)
    return posts


def post_targets(db, user):
    """Onde a pessoa pode pedir oração direto da sala: amigos (perfil) ou um dos grupos/igrejas em que pode publicar."""
    out = []
    for gid in circles(db, user):
        g = db.execute("SELECT * FROM groups WHERE id=? AND hidden=0", (gid,)).fetchone()
        if g is None:
            continue
        mode = __import__("group_setup").load(db, gid)["post_mode"]
        if social._can_post(g, social._member(db, gid, user), mode, social._church_member(db, g, user), social._publisher(db, g, user)):
            out.append({"slug": g["slug"], "name": g["name"]})
    return out


# ───────── reunião de oração da igreja ao vivo
def live_meeting(db, church_id, now=None):
    """A reunião de oração da agenda que está acontecendo (ou começa em até 15 min). Só horários abertos a todos
    entram aqui; a reunião interna aparece para os membros pela página da própria reunião."""
    from churches import services
    from events import BRT
    now = now or datetime.now(BRT)
    for s in services(db, church_id, insiders=True):
        if s["kind"] != "oracao":
            continue
        hour, minute = map(int, s["time"].split(":"))
        for back in (0, 1):                 # reunião que começou ontem perto da meia-noite
            day = (now - timedelta(days=back)).replace(hour=hour, minute=minute, second=0, microsecond=0)
            if day.weekday() != s["weekday"]:
                continue
            delta = (now - day).total_seconds()
            if -LIVE_BEFORE <= delta <= LIVE_AFTER:
                return dict(s, starts=day, started=delta >= 0)
    return None


# ───────── "Deus respondeu": o pedido vira testemunho
@bp.post("/comunidade/p/<int:post_id>/respondido")
@login_required
def answered(post_id):
    social.gate()
    db = get_db()
    user = current_user()
    post = db.execute("SELECT * FROM posts WHERE id=? AND hidden=0", (post_id,)).fetchone()
    if post is None or post["kind"] != "oracao":
        abort(404)
    if post["user_id"] != user["id"]:
        abort(403)
    back = social._local_back(url_for("social.post_page", post_id=post_id))
    if request.form.get("acao") == "desfazer":
        with db:
            db.execute("UPDATE posts SET answered_at=NULL, answer='' WHERE id=?", (post_id,))
        return redirect(back, code=303)
    text = social._text(request.form.get("answer"), ANSWER_MAX)
    first = post["answered_at"] is None
    with db:
        db.execute("UPDATE posts SET answered_at=COALESCE(answered_at, ?), answer=? WHERE id=?", (_now(), text, post_id))
        if first:
            # Desfazer e marcar de novo não repete o aviso para quem já recebeu.
            for r in db.execute("""SELECT l.user_id FROM post_likes l WHERE l.post_id=? AND l.user_id<>? AND NOT EXISTS (
                                    SELECT 1 FROM notifications n WHERE n.user_id=l.user_id AND n.kind='oracao_respondida' AND n.ref=l.post_id)""",
                                (post_id, user["id"])).fetchall():
                friends.notify(db, r["user_id"], "oracao_respondida", user["id"], post_id)
    flash("Que alegria! Quem orou com você vai saber." if first else "Testemunho atualizado.")
    return redirect(back, code=303)
