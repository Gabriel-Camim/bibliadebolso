"""Mensagens diretas: conversa só entre amigos, e só entre quem tem 16 anos ou mais (a porta de idade da comunidade
vale aqui, porque as rotas ficam no blueprint da comunidade).

Regras
- Só começa conversa quem é amigo. Se a amizade acabar ou alguém bloquear, a conversa fica só para leitura.
- Ninguém além das duas pessoas lê a conversa. Uma mensagem denunciada vai para a fila da moderação com o texto
  copiado na denúncia (o dono do site não abre conversas inteiras).
- A pessoa pode apagar a própria mensagem (some para as duas pontas) e pode silenciar a conversa.
- Mensagens podem levar junto uma publicação, um versículo ou um pedido de oração ("Enviar a um amigo").
O navegador pergunta por novidades a cada poucos segundos enquanto a conversa está aberta (sem conexão permanente).
"""
import json
import re
import time

from flask import abort, flash, jsonify, redirect, render_template, request, url_for

import corpus
import friends
import share
import social
from accounts import current_user, login_required
from core import get_db

bp = social.bp
BODY_MAX = 2000
PER_DAY = 400
PAGE = 50
KINDS = ("texto", "post", "versiculo", "caderno", "link")


def init(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS dm_threads (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            a INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            b INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            created INTEGER NOT NULL, updated INTEGER NOT NULL,
            CHECK(a < b), UNIQUE(a, b)
        );
        CREATE TABLE IF NOT EXISTS dm_messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            thread_id INTEGER NOT NULL REFERENCES dm_threads(id) ON DELETE CASCADE,
            sender_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            body TEXT NOT NULL DEFAULT '', kind TEXT NOT NULL DEFAULT 'texto', ref INTEGER,
            created INTEGER NOT NULL, deleted INTEGER NOT NULL DEFAULT 0
        );
        CREATE INDEX IF NOT EXISTS dm_messages_thread ON dm_messages(thread_id, id);
        CREATE INDEX IF NOT EXISTS dm_messages_sender ON dm_messages(sender_id, created);
        CREATE TABLE IF NOT EXISTS dm_state (
            thread_id INTEGER NOT NULL REFERENCES dm_threads(id) ON DELETE CASCADE,
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            last_read INTEGER NOT NULL DEFAULT 0, muted INTEGER NOT NULL DEFAULT 0, hidden_before INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY(thread_id, user_id)
        );
    """)
    if "card" not in {r[1] for r in db.execute("PRAGMA table_info(dm_messages)")}:
        db.execute("ALTER TABLE dm_messages ADD COLUMN card TEXT")   # kind 'link': cartão de algo do site (JSON)


def _now():
    return int(time.time())


def _pair(x, y):
    return (x, y) if x < y else (y, x)


def can_write(db, me, other):
    return friends.is_friend(db, me, other) and not friends.blocked_between(db, me, other)


def thread_with(db, me, other, create=False):
    a, b = _pair(me, other)
    row = db.execute("SELECT * FROM dm_threads WHERE a=? AND b=?", (a, b)).fetchone()
    if row is None and create:
        now = _now()
        db.execute("INSERT OR IGNORE INTO dm_threads(a,b,created,updated) VALUES(?,?,?,?)", (a, b, now, now))
        row = db.execute("SELECT * FROM dm_threads WHERE a=? AND b=?", (a, b)).fetchone()
        for uid in (a, b):
            db.execute("INSERT OR IGNORE INTO dm_state(thread_id,user_id) VALUES(?,?)", (row["id"], uid))
    return row


def unread_count(db, user):
    """Conversas com mensagem nova (não silenciadas), para o menu."""
    if not user:
        return 0
    return db.execute("""SELECT count(*) FROM dm_threads t JOIN dm_state s ON s.thread_id=t.id AND s.user_id=?
                         WHERE s.muted=0 AND EXISTS (SELECT 1 FROM dm_messages m WHERE m.thread_id=t.id AND m.id>s.last_read
                                                     AND m.sender_id<>? AND m.deleted=0)""", (user["id"], user["id"])).fetchone()[0]


def inbox(db, user):
    rows = db.execute("""SELECT t.id, t.updated, CASE WHEN t.a=? THEN t.b ELSE t.a END AS other, s.last_read, s.muted,
                         (SELECT m.id FROM dm_messages m WHERE m.thread_id=t.id AND m.id>s.hidden_before ORDER BY m.id DESC LIMIT 1) AS last_id
                         FROM dm_threads t JOIN dm_state s ON s.thread_id=t.id AND s.user_id=?
                         WHERE (t.a=? OR t.b=?) ORDER BY t.updated DESC LIMIT 100""", (user["id"],) * 4).fetchall()
    out = []
    for r in rows:
        if not r["last_id"]:
            continue
        person = _person(db, r["other"])
        if person is None:
            continue
        last = db.execute("SELECT * FROM dm_messages WHERE id=?", (r["last_id"],)).fetchone()
        out.append({"thread": r["id"], "person": person, "last": _preview(last, user), "when": last["created"],
                    "unread": last["sender_id"] != user["id"] and last["id"] > r["last_read"] and not last["deleted"], "muted": r["muted"]})
    return out


def _person(db, user_id):
    row = db.execute(friends._PERSON + " AND u.id=?", (user_id,)).fetchone()
    return dict(row) if row else None


def _preview(m, user):
    mine = "Você: " if m["sender_id"] == user["id"] else ""
    if m["deleted"]:
        return mine + "mensagem apagada"
    if m["kind"] == "post":
        return mine + "enviou uma publicação" + (f": {m['body'][:60]}" if m["body"] else "")
    if m["kind"] == "caderno":
        return mine + "enviou uma página do caderno" + (f": {m['body'][:60]}" if m["body"] else "")
    if m["kind"] == "link":
        return mine + "enviou um link" + (f": {m['body'][:60]}" if m["body"] else "")
    if m["kind"] == "versiculo":
        return mine + "enviou um versículo" + (f": {m['body'][:60]}" if m["body"] else "")
    return mine + m["body"][:90]


def _messages(db, thread, user, after=0, before=None):
    state = db.execute("SELECT * FROM dm_state WHERE thread_id=? AND user_id=?", (thread["id"], user["id"])).fetchone()
    floor = max(after, state["hidden_before"] if state else 0)
    sql, args = "SELECT * FROM dm_messages WHERE thread_id=? AND id>?", [thread["id"], floor]
    if before:
        sql += " AND id<?"
        args.append(before)
    rows = [dict(r) for r in db.execute(sql + " ORDER BY id DESC LIMIT ?", (*args, PAGE + 1))]
    more = len(rows) > PAGE
    rows = list(reversed(rows[:PAGE]))
    for m in rows:
        m["mine"] = m["sender_id"] == user["id"]
        m["attachment"] = _attachment(db, m, user) if not m["deleted"] else None
    return rows, more


def _attachment(db, m, user):
    if m["kind"] == "link" and m["card"]:
        try:
            card = json.loads(m["card"])
        except ValueError:
            return None
        return {"kind": "link", **card} if isinstance(card, dict) and share.internal_path(card.get("url")) else None
    if m["kind"] == "versiculo" and m["ref"]:
        v = corpus.verse_by_id(m["ref"])
        return {"kind": "versiculo", "text": v["text"], "reference": v["reference"], "url": url_for("bible.locate", verse_id=v["id"])} if v else None
    if m["kind"] == "caderno" and m["ref"]:
        import notebook
        card = notebook.page_card(db, m["ref"])
        return {"kind": "caderno", **card} if card else {"kind": "caderno", "missing": True}
    if m["kind"] == "post" and m["ref"]:
        posts, _ = social._posts(db, user, "p.id=?", (m["ref"],))
        if not posts:
            return {"kind": "post", "missing": True}
        p = posts[0]
        return {"kind": "post", "author": p["user_name"], "body": p["body"][:280], "url": url_for("social.post_page", post_id=p["id"]),
                "prayer": p["kind"] == "oracao", "photo": p["photos"][0]["id"] if p["photos"] else None}
    return None


def _mark_read(db, thread, user):
    last = db.execute("SELECT coalesce(max(id),0) FROM dm_messages WHERE thread_id=?", (thread["id"],)).fetchone()[0]
    with db:
        db.execute("INSERT OR IGNORE INTO dm_state(thread_id,user_id) VALUES(?,?)", (thread["id"], user["id"]))
        db.execute("UPDATE dm_state SET last_read=max(last_read, ?) WHERE thread_id=? AND user_id=?", (last, thread["id"], user["id"]))


def _other_by_handle(db, handle, user):
    person = db.execute(friends._PERSON + " AND pr.handle=?", (handle,)).fetchone()
    if person is None or person["id"] == user["id"]:
        abort(404)
    return dict(person)


# ───────── páginas
@bp.get("/comunidade/mensagens")
@login_required
def messages():
    social.gate()
    db = get_db()
    user = current_user()
    mine = {r["f"] for r in db.execute("SELECT f FROM friend_edges WHERE u=?", (user["id"],))}
    talked = inbox(db, user)
    others = {c["person"]["id"] for c in talked}
    start = [p for p in (_person(db, f) for f in mine if f not in others) if p and p["handle"]][:12]
    return render_template("chat_inbox.html", chats=talked, start=start, section="mensagens", sending=_sending())


def _sending():
    """Algo para enviar escolhido antes de abrir a conversa (?post=ID ou ?versiculo=ID), repassado ao link de cada amigo."""
    for key in ("post", "versiculo", "caderno"):
        value = request.args.get(key, type=int)
        if value:
            return {key: value}
    card = link_card(request.args)
    if not card:
        return {}
    return {"url": card["url"], "titulo": card["title"], "texto": card["text"], "tipo": card["label"], **({"img": card["img"]} if card["img"] else {})}


def link_card(form):
    """Cartão de algo do site vindo do botão Compartilhar ou da citação: só caminho interno, textos curtos, miniatura só do próprio acervo."""
    url, title, text, label = share.card_fields(form)
    if not url:
        return None
    img = (form.get("img") or "").strip()
    return {"url": url, "title": title or "Bíblia de Bolso", "text": text, "label": label or "Do site",
            "img": img if re.fullmatch(r"/m/[A-Za-z0-9_-]{8,40}/mini", img) else ""}


@bp.get("/comunidade/mensagens/<handle>")
@login_required
def conversation(handle):
    social.gate()
    db = get_db()
    user = current_user()
    other = _other_by_handle(db, handle, user)
    if friends.blocked_between(db, user["id"], other["id"]):
        abort(404)
    thread = thread_with(db, user["id"], other["id"])
    if thread is None and not can_write(db, user["id"], other["id"]):
        abort(404)                       # sem amizade e sem conversa antiga: não existe conversa a abrir
    rows, more = _messages(db, thread, user, before=request.args.get("antes", type=int)) if thread else ([], False)
    if thread:
        _mark_read(db, thread, user)
    state = db.execute("SELECT muted FROM dm_state WHERE thread_id=? AND user_id=?", (thread["id"], user["id"])).fetchone() if thread else None
    pending = _sending()
    preview = None
    if pending.get("post"):
        posts, _ = social._posts(db, user, "p.id=?", (pending["post"],))
        preview = {"kind": "post", "id": pending["post"], "text": posts[0]["body"][:200] if posts else "", "ok": bool(posts)}
    elif pending.get("caderno"):
        page = db.execute("SELECT id, title FROM notebook_pages WHERE id=? AND user_id=?", (pending["caderno"], user["id"])).fetchone()
        preview = {"kind": "caderno", "id": page["id"], "text": page["title"], "ok": True} if page else None
    elif pending.get("versiculo"):
        v = corpus.verse_by_id(pending["versiculo"])
        preview = {"kind": "versiculo", "id": v["id"], "text": f"{v['reference']} · {v['text'][:160]}", "ok": True} if v else None
    elif pending.get("url"):
        card = link_card(pending)
        preview = {"kind": "link", "card": card, "text": f"{card['label']} · {card['title']}", "ok": True}
    return render_template("chat_thread.html", other=other, rows=rows, more=more, can=can_write(db, user["id"], other["id"]),
                           muted=bool(state and state["muted"]), preview=preview, section="mensagens", reasons=social.REPORT_REASONS,
                           last_id=rows[-1]["id"] if rows else 0)


@bp.post("/comunidade/mensagens/<handle>")
@login_required
def send(handle):
    social.gate()
    db = get_db()
    user = current_user()
    other = _other_by_handle(db, handle, user)
    by_script = request.headers.get("X-Requested-With") == "fetch"
    back = url_for("social.conversation", handle=handle)

    def refuse(message, code=400):
        if by_script:
            return jsonify(ok=False, message=message), code
        flash(message)
        return redirect(back, code=303)
    if not can_write(db, user["id"], other["id"]):
        return refuse("Vocês não são mais amigos. A conversa ficou só para leitura.", 403)
    body = social._text(request.form.get("body"), BODY_MAX)
    kind, ref, card = "texto", None, None
    if request.form.get("post", type=int):
        kind, ref = "post", request.form.get("post", type=int)
        if not social._posts(db, user, "p.id=?", (ref,))[0]:
            return refuse("Essa publicação não está disponível.")
    elif request.form.get("caderno", type=int):
        kind, ref = "caderno", request.form.get("caderno", type=int)
        page = db.execute("SELECT * FROM notebook_pages WHERE id=? AND user_id=?", (ref, user["id"])).fetchone()
        if page is None:
            return refuse("Essa página do caderno não foi encontrada.")
        import notebook
        notebook.share_on(db, page)              # quem recebe abre a página pelo link de leitura
    elif request.form.get("versiculo", type=int):
        kind, ref = "versiculo", request.form.get("versiculo", type=int)
        if corpus.verse_by_id(ref) is None:
            return refuse("Versículo não encontrado.")
    elif request.form.get("url"):
        card = link_card(request.form)
        if card is None:
            return refuse("Esse link não é do site.")
        kind = "link"
    if not body and kind == "texto":
        return refuse("Escreva uma mensagem.")
    if db.execute("SELECT count(*) FROM dm_messages WHERE sender_id=? AND created>?", (user["id"], _now() - 86400)).fetchone()[0] >= PER_DAY:
        return refuse("Você mandou muitas mensagens hoje. Tente de novo amanhã.", 429)
    with db:
        thread = thread_with(db, user["id"], other["id"], create=True)
        now = _now()
        mid = db.execute("INSERT INTO dm_messages(thread_id,sender_id,body,kind,ref,card,created) VALUES(?,?,?,?,?,?,?)",
                         (thread["id"], user["id"], body, kind, ref, json.dumps(card, ensure_ascii=False) if card else None, now)).lastrowid
        db.execute("UPDATE dm_threads SET updated=? WHERE id=?", (now, thread["id"]))
        db.execute("UPDATE dm_state SET last_read=? WHERE thread_id=? AND user_id=?", (mid, thread["id"], user["id"]))
    if by_script:
        rows, _ = _messages(db, thread, user, after=request.form.get("depois", type=int) or 0)
        return jsonify(ok=True, html=render_template("_chat_messages.html", rows=rows, other=other, REPORT_REASONS=social.REPORT_REASONS), last=rows[-1]["id"] if rows else mid)
    return redirect(back + "#fim", code=303)


@bp.get("/comunidade/mensagens/<handle>/novas")
@login_required
def poll(handle):
    """Mensagens depois de ?depois=ID (o navegador pergunta enquanto a conversa está aberta)."""
    social.gate()
    db = get_db()
    user = current_user()
    other = _other_by_handle(db, handle, user)
    thread = thread_with(db, user["id"], other["id"])
    if thread is None or friends.blocked_between(db, user["id"], other["id"]):
        return jsonify(html="", last=request.args.get("depois", type=int) or 0)
    after = request.args.get("depois", type=int) or 0
    rows, _ = _messages(db, thread, user, after=after)
    if rows:
        _mark_read(db, thread, user)
    deleted = [r["id"] for r in db.execute("SELECT id FROM dm_messages WHERE thread_id=? AND deleted=1 AND id<=?", (thread["id"], after))]
    return jsonify(html=render_template("_chat_messages.html", rows=rows, other=other, REPORT_REASONS=social.REPORT_REASONS) if rows else "", last=rows[-1]["id"] if rows else after, deleted=deleted)


@bp.post("/comunidade/mensagens/<handle>/acao")
@login_required
def thread_action(handle):
    social.gate()
    db = get_db()
    user = current_user()
    other = _other_by_handle(db, handle, user)
    thread = thread_with(db, user["id"], other["id"])
    if thread is None:
        abort(404)
    action = request.form.get("acao")
    back = url_for("social.conversation", handle=handle)
    with db:
        if action in ("silenciar", "ativar"):
            db.execute("UPDATE dm_state SET muted=? WHERE thread_id=? AND user_id=?", (1 if action == "silenciar" else 0, thread["id"], user["id"]))
            flash("Conversa silenciada: ela não conta mais no menu." if action == "silenciar" else "Avisos da conversa ligados.")
        elif action == "limpar":
            last = db.execute("SELECT coalesce(max(id),0) FROM dm_messages WHERE thread_id=?", (thread["id"],)).fetchone()[0]
            db.execute("UPDATE dm_state SET hidden_before=?, last_read=max(last_read, ?) WHERE thread_id=? AND user_id=?", (last, last, thread["id"], user["id"]))
            flash("Conversa apagada para você. A outra pessoa continua vendo as mensagens dela.")
            return redirect(url_for("social.messages"), code=303)
        elif action == "apagar":
            mid = request.form.get("mensagem", type=int)
            db.execute("UPDATE dm_messages SET deleted=1, body='', ref=NULL WHERE id=? AND thread_id=? AND sender_id=?", (mid, thread["id"], user["id"]))
            if request.headers.get("X-Requested-With") == "fetch":
                return jsonify(ok=True)
        elif action == "denunciar":
            mid = request.form.get("mensagem", type=int)
            m = db.execute("SELECT * FROM dm_messages WHERE id=? AND thread_id=? AND sender_id<>? AND deleted=0", (mid, thread["id"], user["id"])).fetchone()
            if m is None:
                abort(404)
            from community import report
            note = f"Mensagem de {other['name']}: {m['body'][:240]}"
            flash("Denúncia recebida. A equipe vai analisar só esta mensagem." if report("mensagem", mid, request.form.get("reason"), note)
                  else "Você já denunciou esta mensagem.")
        else:
            abort(400)
    return redirect(back, code=303)


def init_app(app):
    def count():
        from flask import g
        if "_dm_unread" not in g:
            g._dm_unread = unread_count(get_db(), current_user())
        return g._dm_unread
    app.jinja_env.globals["community_messages"] = count
