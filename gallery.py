"""Galeria de fotos: álbuns de pessoa, de grupo (comunidade, página, igreja) e de evento.

A galeria junta duas coisas: as fotos que já foram publicadas ali (seguindo a visibilidade de cada publicação)
e os álbuns, que a equipe (ou a própria pessoa, no perfil) cria. Quem participa pode acrescentar fotos aos álbuns:
membros da comunidade, membros confirmados da igreja, quem confirmou presença no evento.
As rotas ficam no blueprint da comunidade, então valem a mesma porta de idade (12+) e o mesmo interruptor.
"""
import time

from flask import abort, flash, redirect, render_template, request, url_for

import friends
import panel
import social
from accounts import current_user, login_required
from core import get_db

bp = social.bp
SCOPES = ("perfil", "grupo", "evento")
MAX_ALBUMS = 60                 # por lugar
MAX_ALBUM_PHOTOS = 300
PHOTOS_PER_SEND = 12
PHOTOS_PER_DAY = 150
TITLE_MAX, ABOUT_MAX, CAPTION_MAX = 80, 300, 200


def init(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS albums (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            scope TEXT NOT NULL CHECK(scope IN ('perfil','grupo','evento')), owner_id INTEGER NOT NULL,
            title TEXT NOT NULL, about TEXT NOT NULL DEFAULT '',
            created_by INTEGER REFERENCES users(id) ON DELETE SET NULL, created INTEGER NOT NULL, updated INTEGER NOT NULL
        );
        CREATE INDEX IF NOT EXISTS albums_owner ON albums(scope, owner_id, updated);
        CREATE TABLE IF NOT EXISTS album_photos (
            album_id INTEGER NOT NULL REFERENCES albums(id) ON DELETE CASCADE,
            media_id TEXT NOT NULL REFERENCES media(id) ON DELETE CASCADE,
            caption TEXT NOT NULL DEFAULT '', added_by INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            created INTEGER NOT NULL, PRIMARY KEY(album_id, media_id)
        );
        CREATE INDEX IF NOT EXISTS album_photos_order ON album_photos(album_id, created);
        CREATE INDEX IF NOT EXISTS album_photos_user ON album_photos(added_by, created);
    """)


def _now():
    return int(time.time())


# ───────── quem pode o quê em cada lugar
def place(db, scope, ref, user):
    """Resolve o dono da galeria e as permissões de quem está vendo. 404 quando o lugar não existe ou não é visível."""
    site_owner = bool(user and social._is_owner(user))
    if scope == "perfil":
        person = dict(social._profile_by_handle(db, ref))
        if user and friends.blocked_between(db, user["id"], person["user_id"]):
            abort(404)
        me = bool(user and user["id"] == person["user_id"])
        view = me or panel._can_view(person, user) or bool(user and friends.is_friend(db, user["id"], person["user_id"]))
        return {"scope": scope, "ref": ref, "owner_id": person["user_id"], "name": person["name"], "kind": "perfil",
                "back": url_for("social.profile", handle=ref), "view": view, "create": me, "add": me, "moderate": me or site_owner,
                "post_where": "p.user_id=? AND p.as_page=0", "post_args": (person["user_id"],)}
    if scope == "grupo":
        g = social._group(db, ref)
        member = social._member(db, g["id"], user)
        import staff as team
        mine = team.perms(db, g["id"], user)                 # álbuns: quem publica cria, quem modera retira
        staff = "publicar" in mine or site_owner
        church_member = social._church_member(db, g, user)
        view = g["privacy"] == "publica" or member is not None or site_owner
        participant = staff or church_member or (g["kind"] == "comunidade" and member is not None)
        return {"scope": scope, "ref": ref, "owner_id": g["id"], "name": g["name"], "kind": g["kind"], "group": g,
                "back": url_for("social.group", slug=ref), "view": view, "create": staff, "add": participant, "moderate": "moderar" in mine or site_owner,
                "post_where": "p.group_id=?", "post_args": (g["id"],)}
    if scope == "evento":
        import events
        if not str(ref).isdigit():
            abort(404)
        e = events._load(db, int(ref))
        organizer = bool(user and user["id"] == e["user_id"])
        going = bool(user and db.execute("SELECT 1 FROM event_rsvps WHERE event_id=? AND user_id=? AND status='vou'", (e["id"], user["id"])).fetchone())
        return {"scope": scope, "ref": str(e["id"]), "owner_id": e["id"], "name": e["title"], "kind": "evento",
                "back": url_for("events.detail", event_id=e["id"]), "view": True, "create": organizer or site_owner,
                "add": organizer or going or site_owner, "moderate": organizer or site_owner, "post_where": None, "post_args": ()}
    abort(404)


def _album(db, album_id, user):
    row = db.execute("SELECT * FROM albums WHERE id=?", (album_id,)).fetchone()
    if row is None:
        abort(404)
    ref = _ref_of(db, row)
    if ref is None:
        abort(404)
    where = place(db, row["scope"], ref, user)
    if not where["view"]:
        abort(404)
    return dict(row), where


def _ref_of(db, album):
    if album["scope"] == "perfil":
        r = db.execute("SELECT handle FROM user_profiles WHERE user_id=?", (album["owner_id"],)).fetchone()
        return r["handle"] if r and r["handle"] else None
    if album["scope"] == "grupo":
        r = db.execute("SELECT slug FROM groups WHERE id=?", (album["owner_id"],)).fetchone()
        return r["slug"] if r else None
    return str(album["owner_id"])


# ───────── consultas
def albums_of(db, scope, owner_id, limit=MAX_ALBUMS):
    return [dict(r) for r in db.execute("""SELECT a.*, (SELECT count(*) FROM album_photos p WHERE p.album_id=a.id) AS n,
                                           (SELECT p.media_id FROM album_photos p WHERE p.album_id=a.id ORDER BY p.created DESC LIMIT 1) AS cover
                                           FROM albums a WHERE a.scope=? AND a.owner_id=? ORDER BY a.updated DESC LIMIT ?""", (scope, owner_id, limit))]


def photos_of(db, album_id):
    return [dict(r) for r in db.execute("""SELECT ap.*, m.w, m.h, COALESCE(NULLIF(pr.display_name,''), u.name) AS by_name, pr.handle AS by_handle
                                           FROM album_photos ap JOIN media m ON m.id=ap.media_id JOIN users u ON u.id=ap.added_by
                                           LEFT JOIN user_profiles pr ON pr.user_id=ap.added_by
                                           WHERE ap.album_id=? AND u.disabled=0 ORDER BY ap.created, ap.media_id""", (album_id,))]


def post_photos(db, user, where, args, limit=48):
    """Fotos de publicações do lugar, só das publicações que quem vê pode ver."""
    if not where:
        return []
    shown, _ = social._posts(db, user, where + " AND EXISTS (SELECT 1 FROM post_media pm WHERE pm.post_id=p.id)", args, limit=limit)
    return [dict(f, post_id=p["id"]) for p in shown for f in p["photos"]]


def preview(db, scope, owner_id, limit=6):
    """Para a página do lugar: últimos álbuns (com capa), sem checar permissão (quem chama já decidiu que pode ver)."""
    return [a for a in albums_of(db, scope, owner_id, limit) if a["n"]]


# ───────── páginas
@bp.get("/comunidade/fotos/<scope>/<ref>")
def gallery(scope, ref):
    social.gate()
    if scope not in SCOPES:
        abort(404)
    db = get_db()
    user = current_user()
    where = place(db, scope, ref, user)
    if not where["view"]:
        abort(404)
    return render_template("gallery.html", where=where, albums=albums_of(db, scope, where["owner_id"]),
                           posts=post_photos(db, user, where["post_where"], where["post_args"]), section=_section(where),
                           limits={"per_send": PHOTOS_PER_SEND, "mb": social.MAX_PHOTO_BYTES // (1024 * 1024)})


def _section(where):
    if where["scope"] == "perfil":
        return "perfil"
    if where["scope"] == "evento":
        return "eventos"
    from churches import profile
    return "igrejas" if profile(get_db(), where["owner_id"]) else "grupos"


def _save_uploads(db, user, album_id, files, caption=""):
    files = [f for f in files if f and f.filename][:PHOTOS_PER_SEND]
    if not files:
        raise ValueError("Escolha pelo menos uma foto.")
    if social._throttle("album_photos", user["id"], "added_by", PHOTOS_PER_DAY):
        raise ValueError("Você já enviou muitas fotos hoje. Tente de novo amanhã.")
    have = db.execute("SELECT count(*) FROM album_photos WHERE album_id=?", (album_id,)).fetchone()[0]
    if have + len(files) > MAX_ALBUM_PHOTOS:
        raise ValueError(f"Um álbum guarda até {MAX_ALBUM_PHOTOS} fotos. Crie outro álbum para as próximas.")
    now = _now()
    ids = []
    for start in range(0, len(files), social.MAX_PHOTOS):
        ids += social.save_photos(db, user["id"], files[start:start + social.MAX_PHOTOS])
    for i, media_id in enumerate(ids):
        db.execute("INSERT INTO album_photos(album_id,media_id,caption,added_by,created) VALUES(?,?,?,?,?)",
                   (album_id, media_id, caption if len(ids) == 1 else "", user["id"], now + i))
    db.execute("UPDATE albums SET updated=? WHERE id=?", (now, album_id))
    return len(ids)


@bp.post("/comunidade/fotos/<scope>/<ref>/album")
@login_required
def new_album(scope, ref):
    social.gate()
    if scope not in SCOPES:
        abort(404)
    db = get_db()
    user = current_user()
    where = place(db, scope, ref, user)
    if not (where["view"] and where["create"]):
        abort(403)
    back = url_for("social.gallery", scope=scope, ref=where["ref"])
    title = social._text(request.form.get("title"), TITLE_MAX)
    if not title:
        flash("Dê um nome ao álbum.")
        return redirect(back, code=303)
    if db.execute("SELECT count(*) FROM albums WHERE scope=? AND owner_id=?", (scope, where["owner_id"])).fetchone()[0] >= MAX_ALBUMS:
        flash(f"Este lugar já tem {MAX_ALBUMS} álbuns. Apague um antigo antes.")
        return redirect(back, code=303)
    try:
        with db:
            now = _now()
            album_id = db.execute("INSERT INTO albums(scope,owner_id,title,about,created_by,created,updated) VALUES(?,?,?,?,?,?,?)",
                                  (scope, where["owner_id"], title, social._text(request.form.get("about"), ABOUT_MAX), user["id"], now, now)).lastrowid
            files = [f for f in request.files.getlist("fotos") if f and f.filename]
            sent = _save_uploads(db, user, album_id, files) if files else 0
    except ValueError as problem:
        flash(str(problem))
        return redirect(back, code=303)
    flash(f"Álbum criado com {sent} foto{'s' if sent != 1 else ''}." if sent else "Álbum criado. Agora acrescente as fotos.")
    return redirect(url_for("social.album", album_id=album_id), code=303)


@bp.get("/comunidade/album/<int:album_id>")
def album(album_id):
    social.gate()
    db = get_db()
    user = current_user()
    a, where = _album(db, album_id, user)
    return render_template("gallery_album.html", a=a, where=where, photos=photos_of(db, album_id), section=_section(where),
                           limits={"per_send": PHOTOS_PER_SEND, "mb": social.MAX_PHOTO_BYTES // (1024 * 1024)})


@bp.post("/comunidade/album/<int:album_id>/fotos")
@login_required
def album_add(album_id):
    social.gate()
    db = get_db()
    user = current_user()
    a, where = _album(db, album_id, user)
    if not where["add"]:
        abort(403)
    try:
        with db:
            sent = _save_uploads(db, user, album_id, request.files.getlist("fotos"), social._text(request.form.get("caption"), CAPTION_MAX))
    except ValueError as problem:
        flash(str(problem))
        return redirect(url_for("social.album", album_id=album_id), code=303)
    flash(f"{sent} foto{'s' if sent != 1 else ''} no álbum.")
    return redirect(url_for("social.album", album_id=album_id), code=303)


@bp.get("/comunidade/album/<int:album_id>/foto/<media_id>")
def album_photo(album_id, media_id):
    social.gate()
    db = get_db()
    user = current_user()
    a, where = _album(db, album_id, user)
    photos = photos_of(db, album_id)
    index = next((i for i, p in enumerate(photos) if p["media_id"] == media_id), None)
    if index is None:
        abort(404)
    photo = photos[index]
    mine = bool(user and user["id"] == photo["added_by"])
    return render_template("gallery_photo.html", a=a, where=where, p=photo, index=index, total=len(photos),
                           prev=photos[index - 1]["media_id"] if index > 0 else None,
                           next=photos[index + 1]["media_id"] if index + 1 < len(photos) else None,
                           can_remove=mine or where["moderate"], can_edit=mine, section=_section(where))


@bp.post("/comunidade/album/<int:album_id>/foto/<media_id>")
@login_required
def album_photo_action(album_id, media_id):
    social.gate()
    db = get_db()
    user = current_user()
    a, where = _album(db, album_id, user)
    row = db.execute("SELECT added_by FROM album_photos WHERE album_id=? AND media_id=?", (album_id, media_id)).fetchone()
    if row is None:
        abort(404)
    mine = user["id"] == row["added_by"]
    action = request.form.get("acao")
    if action == "legenda" and mine:
        with db:
            db.execute("UPDATE album_photos SET caption=? WHERE album_id=? AND media_id=?",
                       (social._text(request.form.get("caption"), CAPTION_MAX), album_id, media_id))
        return redirect(url_for("social.album_photo", album_id=album_id, media_id=media_id), code=303)
    if action == "tirar" and (mine or where["moderate"]):
        with db:
            db.execute("DELETE FROM album_photos WHERE album_id=? AND media_id=?", (album_id, media_id))
            # a foto só existia no álbum: apaga o arquivo também (não está em publicação nem em outro álbum)
            db.execute("""DELETE FROM media WHERE id=? AND NOT EXISTS (SELECT 1 FROM post_media WHERE media_id=?)
                          AND NOT EXISTS (SELECT 1 FROM album_photos WHERE media_id=?)""", (media_id, media_id, media_id))
        flash("Foto tirada do álbum.")
        return redirect(url_for("social.album", album_id=album_id), code=303)
    abort(403)


@bp.post("/comunidade/album/<int:album_id>/editar")
@login_required
def album_edit(album_id):
    social.gate()
    db = get_db()
    user = current_user()
    a, where = _album(db, album_id, user)
    if not where["moderate"]:
        abort(403)
    if request.form.get("acao") == "apagar":
        with db:
            ids = [r["media_id"] for r in db.execute("SELECT media_id FROM album_photos WHERE album_id=?", (album_id,))]
            db.execute("DELETE FROM albums WHERE id=?", (album_id,))
            for media_id in ids:
                db.execute("""DELETE FROM media WHERE id=? AND NOT EXISTS (SELECT 1 FROM post_media WHERE media_id=?)
                              AND NOT EXISTS (SELECT 1 FROM album_photos WHERE media_id=?)""", (media_id, media_id, media_id))
        flash("Álbum apagado.")
        return redirect(url_for("social.gallery", scope=where["scope"], ref=where["ref"]), code=303)
    title = social._text(request.form.get("title"), TITLE_MAX)
    if title:
        with db:
            db.execute("UPDATE albums SET title=?, about=? WHERE id=?", (title, social._text(request.form.get("about"), ABOUT_MAX), album_id))
    return redirect(url_for("social.album", album_id=album_id), code=303)
