"""Stories da comunidade: foto, frase ou versículo que fica no ar por 24 horas.

Regras
- Quem vê: o mesmo público das publicações (amigos, amigos de amigos ou público), nunca quem bloqueou ou foi bloqueado.
  Na faixa do topo do feed aparecem só os stories de amigos e de quem a pessoa segue; o público aparece no perfil.
- Some sozinho 24 horas depois (as consultas filtram por `expires`; a limpeza apaga a foto junto, sem guardar arquivo).
- Quem publicou vê quem viu e quem disse Amém. Ninguém mais vê essa lista.
- Responder vira mensagem direta, e só entre amigos (a mesma regra das mensagens).
- Denúncia segue a fila da moderação; com 3 denúncias de pessoas diferentes o story sai do ar até a análise.
As rotas ficam no blueprint da comunidade, então valem a porta de idade (12+), o beta fechado e a suspensão.
"""
import json
import time

from flask import abort, flash, jsonify, make_response, redirect, render_template, request, url_for

import corpus
import friends
import social
import verse_quality
from accounts import current_user, login_required
from core import get_db

bp = social.bp
LIFETIME = 24 * 3600
PER_DAY = 20
BODY_MAX = 220
CAPTION_MAX = BODY_MAX           # o editor mostra o mesmo texto sobre a foto e sobre a cor: um limite só
REPLY_MAX = 500
RAIL_MAX = 30
KINDS = ("foto", "texto", "versiculo")
TEXT_STYLES = ("limpo", "caixa", "papel")
STORY_AUDIENCES = {k: v for k, v in friends.AUDIENCES.items() if k != "eu"}
# Fundo dos stories de texto. Cores fixas (o story é um cartão: quem vê no tema noite vê o mesmo que quem publicou).
BACKGROUNDS = {"oliva": "Oliveira", "vinho": "Vinho", "ouro": "Ouro", "noite": "Noite", "areia": "Areia"}

# Story `s` visível para o visitante de id `?` (recebe o id 6 vezes).
VISIBLE_SQL = """s.hidden=0 AND s.expires>? AND (
    s.user_id=?
    OR s.audience='publico'
    OR (s.audience IN ('amigos','fof') AND EXISTS (SELECT 1 FROM friend_edges e WHERE e.u=s.user_id AND e.f=?))
    OR (s.audience='fof' AND EXISTS (SELECT 1 FROM friend_edges e1 JOIN friend_edges e2 ON e2.u=e1.f WHERE e1.u=s.user_id AND e2.f=?)))
    AND NOT EXISTS (SELECT 1 FROM user_blocks k WHERE (k.blocker_id=? AND k.blocked_id=s.user_id) OR (k.blocker_id=s.user_id AND k.blocked_id=?))
    AND EXISTS (SELECT 1 FROM users su WHERE su.id=s.user_id AND su.disabled=0)"""


def _now():
    return int(time.time())


def _visible_args(me):
    return (_now(), me, me, me, me, me)


def init(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS stories (
            id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            kind TEXT NOT NULL CHECK(kind IN ('foto','texto','versiculo')), media_id TEXT, body TEXT NOT NULL DEFAULT '',
            bg TEXT NOT NULL DEFAULT 'oliva', verse_id INTEGER, audience TEXT NOT NULL DEFAULT 'amigos',
            created INTEGER NOT NULL, expires INTEGER NOT NULL, hidden INTEGER NOT NULL DEFAULT 0, layout TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX IF NOT EXISTS stories_user ON stories(user_id, expires);
        CREATE INDEX IF NOT EXISTS stories_expires ON stories(expires);
        CREATE TABLE IF NOT EXISTS story_views (
            story_id INTEGER NOT NULL REFERENCES stories(id) ON DELETE CASCADE, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            created INTEGER NOT NULL, PRIMARY KEY(story_id, user_id)
        );
        CREATE TABLE IF NOT EXISTS story_amens (
            story_id INTEGER NOT NULL REFERENCES stories(id) ON DELETE CASCADE, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            created INTEGER NOT NULL, PRIMARY KEY(story_id, user_id)
        );
    """)
    if "layout" not in {r[1] for r in db.execute("PRAGMA table_info(stories)")}:      # banco criado antes do editor em tela cheia
        db.execute("ALTER TABLE stories ADD COLUMN layout TEXT NOT NULL DEFAULT ''")


def clean_layout(raw):
    """Posição do texto e do versículo sobre o story, vinda do editor. Só números dentro do cartão e estilos conhecidos.
    Devolve JSON compacto, ou '' quando não há nada aproveitável (o story usa então o desenho padrão)."""
    try:
        data = json.loads(raw or "")
    except (TypeError, ValueError):
        return ""
    if not isinstance(data, dict):
        return ""

    def box(item, low, high):
        if not isinstance(item, dict):
            return None
        try:
            x, y, size = float(item.get("x", .5)), float(item.get("y", .5)), float(item.get("s", 1))
        except (TypeError, ValueError):
            return None
        if not all(v == v and abs(v) < 100 for v in (x, y, size)):                   # recusa NaN e infinito
            return None
        return {"x": round(min(max(x, .05), .95), 3), "y": round(min(max(y, .05), .95), 3), "s": round(min(max(size, low), high), 2)}
    out = {}
    text = box(data.get("t"), .6, 2.2)
    if text:
        style = data["t"].get("k")
        text["k"] = style if style in TEXT_STYLES else "limpo"
        out["t"] = text
    verse = box(data.get("v"), .6, 1.4)
    if verse:
        out["v"] = verse
    if data.get("fit") == 1:                     # foto já recortada em 9:16 pelo editor: preenche o cartão
        out["fit"] = 1
    return json.dumps(out, separators=(",", ":")) if out else ""


def purge(db):
    """Apaga stories vencidos e as fotos deles (chamado ao publicar, dentro de uma transação)."""
    old = [r[0] for r in db.execute("SELECT id FROM stories WHERE expires<=? LIMIT 300", (_now(),))]
    if not old:
        return
    marks = ",".join("?" * len(old))
    db.execute(f"""DELETE FROM media WHERE id IN (SELECT media_id FROM stories WHERE id IN ({marks}) AND media_id IS NOT NULL)
                   AND id NOT IN (SELECT media_id FROM post_media)""", old)
    db.execute(f"DELETE FROM stories WHERE id IN ({marks})", old)


# ───────── leitura
_PERSON = "COALESCE(NULLIF(pr.display_name,''), u.name) AS name, pr.handle, pr.avatar_version AS av"


def rail(db, user):
    """Faixa do feed: eu primeiro, depois amigos e seguidos com story no ar; quem tem story não visto vem antes."""
    if not user:
        return {"me": None, "people": []}
    me = user["id"]
    rows = db.execute(f"""SELECT s.user_id, {_PERSON}, count(*) AS n, max(s.id) AS last,
                             sum(CASE WHEN v.story_id IS NULL THEN 1 ELSE 0 END) AS unseen
                          FROM stories s JOIN users u ON u.id=s.user_id LEFT JOIN user_profiles pr ON pr.user_id=s.user_id
                          LEFT JOIN story_views v ON v.story_id=s.id AND v.user_id=?
                          WHERE {VISIBLE_SQL} AND (s.user_id=? OR s.user_id IN (SELECT f FROM friend_edges WHERE u=?)
                                                   OR s.user_id IN (SELECT target_id FROM follows WHERE follower_id=?))
                            AND NOT EXISTS (SELECT 1 FROM user_mutes m WHERE m.muter_id=? AND m.muted_id=s.user_id)
                          GROUP BY s.user_id ORDER BY (s.user_id=?) DESC, (unseen>0) DESC, last DESC LIMIT ?""",
                      (me, *_visible_args(me), me, me, me, me, me, RAIL_MAX)).fetchall()
    mine = next((dict(r) for r in rows if r["user_id"] == me), None)
    return {"me": mine, "people": [dict(r) for r in rows if r["user_id"] != me and r["handle"]]}


def active_count(db, owner_id, viewer):
    """Quantos stories de `owner_id` esta pessoa pode ver agora (anel na foto do perfil)."""
    me = viewer["id"] if viewer else 0
    return db.execute(f"SELECT count(*) FROM stories s WHERE s.user_id=? AND {VISIBLE_SQL}", (owner_id, *_visible_args(me))).fetchone()[0]


def _stories_of(db, owner_id, me):
    rows = db.execute(f"""SELECT s.*, EXISTS(SELECT 1 FROM story_views v WHERE v.story_id=s.id AND v.user_id=?) AS seen,
                             EXISTS(SELECT 1 FROM story_amens a WHERE a.story_id=s.id AND a.user_id=?) AS amened
                          FROM stories s WHERE s.user_id=? AND {VISIBLE_SQL} ORDER BY s.id""",
                      (me, me, owner_id, *_visible_args(me))).fetchall()
    out = []
    for r in rows:
        item = dict(r)
        item["verse"] = _verse(r["verse_id"])
        item["left"] = max(0, r["expires"] - _now())
        try:
            item["layout"] = json.loads(r["layout"]) if r["layout"] else {}
        except ValueError:
            item["layout"] = {}
        out.append(item)
    return out


def _owner_extras(db, stories):
    """Para quem publicou: quem viu e quem disse Amém em cada story."""
    for s in stories:
        s["viewers"] = db.execute(f"""SELECT u.id, {_PERSON}, EXISTS(SELECT 1 FROM story_amens a WHERE a.story_id=v.story_id AND a.user_id=v.user_id) AS amen
                                      FROM story_views v JOIN users u ON u.id=v.user_id LEFT JOIN user_profiles pr ON pr.user_id=v.user_id
                                      WHERE v.story_id=? AND v.user_id!=? ORDER BY v.created DESC LIMIT 200""",
                                  (s["id"], s["user_id"])).fetchall()
        s["amens"] = sum(1 for v in s["viewers"] if v["amen"])


def _verse(verse_id):
    """Versículo pronto para o cartão: sem o título de salmo e sem aspas soltas."""
    return verse_quality.present(corpus.verse_by_id(verse_id)) if verse_id else None


def _mark_seen(db, story_id, me):
    with db:
        db.execute("INSERT OR IGNORE INTO story_views(story_id,user_id,created) VALUES(?,?,?)", (story_id, me, _now()))


def _visible_story(db, story_id, user):
    row = db.execute(f"SELECT s.* FROM stories s WHERE s.id=? AND {VISIBLE_SQL}", (story_id, *_visible_args(user["id"]))).fetchone()
    if row is None:
        abort(404)
    return row


# ───────── rotas
@bp.get("/comunidade/stories/<handle>")
@login_required
def story_view(handle):
    social.gate()
    db = get_db()
    user = current_user()
    owner = social._profile_by_handle(db, handle)
    if owner is None:
        abort(404)
    me = user["id"]
    stories = _stories_of(db, owner["user_id"], me)
    if not stories:
        flash("Os stories de " + owner["name"] + " já saíram do ar." if owner["user_id"] != me else "Você não tem stories no ar agora.")
        return redirect(url_for("social.feed"), code=303)
    asked = request.args.get("s", type=int)
    start = next((i for i, s in enumerate(stories) if s["id"] == asked), None)
    if start is None:
        start = next((i for i, s in enumerate(stories) if not s["seen"]), 0) if owner["user_id"] != me else 0
    mine = owner["user_id"] == me
    # vizinhos na faixa, na ordem de antes de marcar como visto (senão a pessoa atual pula para o fim e não há "próxima")
    people = rail(db, user)["people"]
    order = [p["handle"] for p in people]
    fresh = {p["handle"] for p in people if p["unseen"]}
    if mine:
        _owner_extras(db, stories)
    else:
        _mark_seen(db, stories[start]["id"], me)
    pos = order.index(owner["handle"]) if owner["handle"] in order else -1
    # Quem está vendo stories novos segue só para quem ainda tem story novo: a pessoa que acabou de ser vista vai para
    # o fim da faixa, e sem isso a sequência voltaria nela. Quem abriu alguém já visto segue pela faixa como está.
    after = order[pos + 1:] if pos >= 0 else []
    if owner["handle"] in fresh:
        after = [h for h in after if h in fresh]
    next_handle = after[0] if after else None
    prev_handle = order[pos - 1] if pos > 0 else None
    import chat
    return render_template("story_view.html", owner=owner, stories=stories, start=start, mine=mine,
                           next_url=url_for("social.story_view", handle=next_handle) if next_handle else None,
                           prev_url=url_for("social.story_view", handle=prev_handle) if prev_handle else None,
                           can_reply=(not mine) and chat.can_write(db, me, owner["user_id"]),
                           reasons=social.REPORT_REASONS, backgrounds=BACKGROUNDS, audiences=STORY_AUDIENCES)


@bp.get("/comunidade/stories/s/<int:story_id>")
@login_required
def story_open(story_id):
    """Link fixo de um story (avisos). Se já venceu, explica em vez de dar erro."""
    social.gate()
    db = get_db()
    row = db.execute(f"""SELECT pr.handle FROM stories s JOIN user_profiles pr ON pr.user_id=s.user_id WHERE s.id=? AND {VISIBLE_SQL}""",
                     (story_id, *_visible_args(current_user()["id"]))).fetchone()
    if row is None:
        flash("Esse story já saiu do ar. Stories ficam 24 horas.")
        return redirect(url_for("social.feed"), code=303)
    return redirect(url_for("social.story_view", handle=row["handle"], s=story_id))


@bp.get("/comunidade/stories/<int:story_id>/foto")
@login_required
def story_photo(story_id):
    """Foto do story com a mesma regra de quem vê (público, bloqueio, 24 horas). O dono do site vê para moderar."""
    social.gate()
    db = get_db()
    user = current_user()
    if social._is_owner(user):
        row = db.execute("SELECT * FROM stories WHERE id=?", (story_id,)).fetchone()
    else:
        row = db.execute(f"SELECT s.* FROM stories s WHERE s.id=? AND {VISIBLE_SQL}", (story_id, *_visible_args(user["id"]))).fetchone()
    if row is None or not row["media_id"]:
        abort(404)
    media = db.execute("SELECT mime, data FROM media WHERE id=?", (row["media_id"],)).fetchone()
    if media is None:
        abort(404)
    from flask import Response
    # sem "public": o app marca no-store, e a foto não fica em cache depois que o story vence
    return Response(bytes(media["data"]), mimetype=media["mime"], headers={"X-Content-Type-Options": "nosniff"})


@bp.post("/comunidade/stories/<int:story_id>/visto")
@login_required
def story_seen(story_id):
    social.gate()
    db = get_db()
    user = current_user()
    story = _visible_story(db, story_id, user)
    if story["user_id"] != user["id"]:
        _mark_seen(db, story_id, user["id"])
    return jsonify(ok=True)


@bp.post("/comunidade/stories/<int:story_id>/amem")
@login_required
def story_amen(story_id):
    social.gate()
    db = get_db()
    user = current_user()
    story = _visible_story(db, story_id, user)
    me = user["id"]
    if story["user_id"] == me:
        abort(400)
    with db:
        if db.execute("DELETE FROM story_amens WHERE story_id=? AND user_id=?", (story_id, me)).rowcount:
            on = False
        else:
            db.execute("INSERT INTO story_amens(story_id,user_id,created) VALUES(?,?,?)", (story_id, me, _now()))
            db.execute("INSERT OR IGNORE INTO story_views(story_id,user_id,created) VALUES(?,?,?)", (story_id, me, _now()))
            on = True
            if not db.execute("SELECT 1 FROM notifications WHERE user_id=? AND kind='story_amem' AND actor_id=? AND ref=?",
                              (story["user_id"], me, story_id)).fetchone():
                friends.notify(db, story["user_id"], "story_amem", me, story_id)
    if request.headers.get("X-Requested-With") == "fetch":
        return jsonify(ok=True, on=on)
    handle = social.profile_for(db, db.execute("SELECT * FROM users WHERE id=?", (story["user_id"],)).fetchone())["handle"]
    return redirect(url_for("social.story_view", handle=handle, s=story_id), code=303)


@bp.post("/comunidade/stories/<int:story_id>/responder")
@login_required
def story_reply(story_id):
    """Resposta a um story chega como mensagem direta, com o trecho do story citado."""
    social.gate()
    db = get_db()
    user = current_user()
    story = _visible_story(db, story_id, user)
    owner = db.execute("SELECT handle FROM user_profiles WHERE user_id=?", (story["user_id"],)).fetchone()
    back = url_for("social.story_view", handle=owner["handle"], s=story_id)
    by_script = request.headers.get("X-Requested-With") == "fetch"

    def refuse(message, code=400):
        if by_script:
            return jsonify(ok=False, message=message), code
        flash(message)
        return redirect(back, code=303)
    import chat
    if story["user_id"] == user["id"] or not chat.can_write(db, user["id"], story["user_id"]):
        return refuse("Só amigos podem responder stories.", 403)
    text = social._text(request.form.get("body"), REPLY_MAX)
    if not text:
        return refuse("Escreva a resposta.")
    if db.execute("SELECT count(*) FROM dm_messages WHERE sender_id=? AND created>?", (user["id"], _now() - 86400)).fetchone()[0] >= chat.PER_DAY:
        return refuse("Você mandou muitas mensagens hoje. Tente de novo amanhã.", 429)
    if story["kind"] == "versiculo" and story["verse_id"]:
        verse = corpus.verse_by_id(story["verse_id"])
        quote = verse["reference"] if verse else "um versículo"
    elif story["kind"] == "foto":
        quote = (story["body"][:60] or "uma foto")
    else:
        quote = story["body"][:60]
    body = f"Respondeu ao seu story ({quote}):\n{text}"[:chat.BODY_MAX]
    with db:
        thread = chat.thread_with(db, user["id"], story["user_id"], create=True)
        now = _now()
        mid = db.execute("INSERT INTO dm_messages(thread_id,sender_id,body,kind,ref,card,created) VALUES(?,?,?,?,?,?,?)",
                         (thread["id"], user["id"], body, "texto", None, None, now)).lastrowid
        db.execute("UPDATE dm_threads SET updated=? WHERE id=?", (now, thread["id"]))
        db.execute("UPDATE dm_state SET last_read=? WHERE thread_id=? AND user_id=?", (mid, thread["id"], user["id"]))
    if by_script:
        return jsonify(ok=True, message="Resposta enviada por mensagem.")
    flash("Resposta enviada por mensagem.")
    return redirect(back, code=303)


@bp.post("/comunidade/stories/<int:story_id>/apagar")
@login_required
def story_delete(story_id):
    social.gate()
    db = get_db()
    user = current_user()
    row = db.execute("SELECT * FROM stories WHERE id=? AND user_id=?", (story_id, user["id"])).fetchone()
    if row is None and social._is_owner(user):
        row = db.execute("SELECT * FROM stories WHERE id=?", (story_id,)).fetchone()
    if row is None:
        abort(404)
    with db:
        if row["media_id"]:
            db.execute("DELETE FROM media WHERE id=? AND id NOT IN (SELECT media_id FROM post_media)", (row["media_id"],))
        db.execute("DELETE FROM stories WHERE id=?", (story_id,))
    flash("Story apagado.")
    left = db.execute("SELECT 1 FROM stories WHERE user_id=? AND expires>? AND hidden=0", (row["user_id"], _now())).fetchone()
    if left and row["user_id"] == user["id"]:
        return redirect(url_for("social.story_view", handle=social.profile_for(db, user)["handle"]), code=303)
    return redirect(url_for("social.feed"), code=303)


def _verse_card(verse):
    return {"id": verse["id"], "reference": verse["reference"], "text": verse["text"]}


@bp.get("/comunidade/stories/versiculos")
@login_required
def story_verses():
    """Busca de versículo do editor: aceita referência (João 3:16) ou palavras. Sem busca, devolve o versículo do dia."""
    social.gate()
    query = " ".join((request.args.get("q") or "").split())[:80]
    if len(query) < 3:
        import journey
        daily = journey.daily_verse()
        return jsonify(ok=True, verses=[_verse_card(daily)] if daily else [])
    found = [verse_quality.present(v) for v in corpus.search_passages(query, limit=6) if v.get("text")]
    return jsonify(ok=True, verses=[_verse_card(v) for v in found])


@bp.route("/comunidade/stories/novo", methods=["GET", "POST"])
@login_required
def story_new():
    """Editor em tela cheia. O envio aceita os mesmos campos com ou sem JavaScript; o editor manda a foto já recortada
    em 9:16 e `layout` com a posição do texto e do versículo. Pedido feito por fetch recebe JSON."""
    social.gate()
    db = get_db()
    user = current_user()
    import journey
    daily = journey.daily_verse()
    asked_verse = request.values.get("versiculo", type=int)
    verse = _verse(asked_verse)
    values = {"kind": request.values.get("tipo") if request.values.get("tipo") in KINDS else ("versiculo" if verse else "foto"),
              "body": "", "caption": "", "bg": "oliva", "audience": friends.DEFAULT_AUDIENCE}
    error = ""
    by_script = request.headers.get("X-Requested-With") == "fetch"
    if request.method == "POST":
        if user["disabled"]:
            abort(403)
        kind = request.form.get("kind") if request.form.get("kind") in KINDS else "texto"
        audience = request.form.get("audience") if request.form.get("audience") in STORY_AUDIENCES else friends.DEFAULT_AUDIENCE
        bg = request.form.get("bg") if request.form.get("bg") in BACKGROUNDS else "oliva"
        body = social._text(request.form.get("body"), BODY_MAX) if kind == "texto" else social._text(request.form.get("caption"), CAPTION_MAX)
        layout = clean_layout(request.form.get("layout"))
        values.update(kind=kind, audience=audience, bg=bg, body=body if kind == "texto" else "", caption=body if kind != "texto" else "")
        verse_id = None
        upload = request.files.get("foto")
        has_photo = bool(upload and upload.filename)
        if kind == "versiculo":
            verse_id = request.form.get("verse", type=int)
            verse = corpus.verse_by_id(verse_id) if verse_id else None
            if verse is None:
                verse = daily
            verse_id = verse["id"] if verse else None
        if kind == "foto" and not has_photo:
            error = "Tire ou escolha uma foto."
        elif kind == "texto" and not body:
            error = "Escreva a frase do story."
        elif kind == "versiculo" and not verse_id:
            error = "Escolha um versículo."
        elif db.execute("SELECT count(*) FROM stories WHERE user_id=? AND created>?", (user["id"], _now() - 86400)).fetchone()[0] >= PER_DAY:
            error = f"Você já publicou {PER_DAY} stories hoje. Tente de novo amanhã."
        story_id = None
        if not error:
            try:
                with db:
                    media_id = None
                    if has_photo and kind != "texto":           # foto, ou versículo sobre uma foto
                        saved = social.save_photos(db, user["id"], [upload], edge=1920)
                        if not saved:
                            raise ValueError("Não foi possível ler essa foto. Tente outra.")
                        media_id = saved[0]
                    now = _now()
                    story_id = db.execute("""INSERT INTO stories(user_id,kind,media_id,body,bg,verse_id,audience,created,expires,layout)
                                             VALUES(?,?,?,?,?,?,?,?,?,?)""",
                                          (user["id"], kind, media_id, body, bg, verse_id, audience, now, now + LIFETIME, layout)).lastrowid
                    purge(db)
            except ValueError as problem:
                error = str(problem)
        if not error:
            handle = social.profile_for(db, user)["handle"]
            flash("Story publicado. Fica no ar por 24 horas.")
            target = url_for("social.story_view", handle=handle, s=story_id)
            return jsonify(ok=True, url=target) if by_script else redirect(target, code=303)
        if by_script:
            return jsonify(ok=False, message=error), 400
    response = make_response(render_template(
        "story_new.html", values=values, error=error, verse=verse or daily, daily=daily, backgrounds=BACKGROUNDS,
        audiences=STORY_AUDIENCES, body_max=BODY_MAX, caption_max=CAPTION_MAX, me=social.profile_for(db, user)))
    # o editor abre a câmera do aparelho; o resto do site segue com a câmera desligada
    response.headers["Permissions-Policy"] = "camera=(self), geolocation=(), microphone=(), payment=(), usb=()"
    return response
