"""Compartilhar qualquer coisa do site no próprio feed (e, pelo chat, mandar a um amigo).

O botão "Compartilhar" de cada parte do site abre a mesma folha (static/site.js, [data-share-sheet]):
publicar no meu feed, enviar por mensagem, WhatsApp, copiar link e o compartilhar do aparelho.
Aqui fica a parte do feed: uma publicação com um cartão (rótulo, título, texto curto e link interno).
Só caminhos do próprio site entram no cartão (nada de link externo disfarçado).
"""
from flask import flash, jsonify, redirect, request, url_for

import corpus
import friends
import social
from accounts import current_user, login_required
from core import get_db

COLUMNS = (("share_url", "TEXT"), ("share_title", "TEXT"), ("share_text", "TEXT"), ("share_kind", "TEXT"))


def init(db):
    cols = {r[1] for r in db.execute("PRAGMA table_info(posts)")}
    for name, kind in COLUMNS:
        if name not in cols:
            db.execute(f"ALTER TABLE posts ADD COLUMN {name} {kind}")


def internal_path(value):
    """Aceita só caminho do próprio site ('/algo'), sem '//' nem esquema. Devolve None se não servir."""
    value = (value or "").strip()
    if not value.startswith("/") or value.startswith(("//", "/\\")) or any(c in value for c in "\r\n\t<>\"'") or len(value) > 400:
        return None
    return value


def card_fields(form):
    """(url, título, texto, rótulo) de um formulário de compartilhamento, já limpos. url None se inválida."""
    return (internal_path(form.get("url")), social._text(form.get("titulo") or form.get("title"), 140),
            social._text(form.get("texto") or form.get("text"), 500), social._text(form.get("tipo") or form.get("kind"), 40))


@social.bp.post("/comunidade/compartilhar")
@login_required
def share_to_feed():
    social.gate()
    db = get_db()
    user = current_user()
    by_script = request.headers.get("X-Requested-With") == "fetch"

    def answer(ok, message, go=None, code=200):
        if by_script:
            return jsonify(ok=ok, message=message, go=go), code
        flash(message)
        return redirect(go or request.referrer or url_for("social.feed"), code=303)

    body = social._text(request.form.get("body"), 2000)
    audience = request.form.get("audience") if request.form.get("audience") in friends.AUDIENCES else friends.DEFAULT_AUDIENCE
    verse_id = request.form.get("versiculo", type=int)
    verse_id = verse_id if verse_id and corpus.verse_by_id(verse_id) else None
    url, title, text, kind = card_fields(request.form)
    if not url and not verse_id:
        return answer(False, "Não há o que compartilhar.", code=400)
    if url and not title:
        title = "Bíblia de Bolso"
    if social._throttle("posts", user["id"], "user_id", social.POSTS_PER_DAY):
        return answer(False, "Você já publicou bastante hoje. Tente de novo amanhã.", code=429)
    with db:
        pid = db.execute("""INSERT INTO posts(user_id,kind,body,verse_id,audience,share_url,share_title,share_text,share_kind,created)
                            VALUES(?,?,?,?,?,?,?,?,?,?)""",
                         (user["id"], "post", body, verse_id, audience, url, title if url else None, text if url else None,
                          kind if url else None, social._now())).lastrowid
    social.profile_for(db, user)
    import achievements
    achievements.after_social()
    return answer(True, "Publicado no seu feed.", url_for("social.post_page", post_id=pid))
