"""Caderno: páginas pessoais que juntam as marcações da Bíblia, as respostas das trilhas, passagens e texto livre.

Como se encaixa no que já existia
- As marcações (bible_notes) continuam sendo feitas no leitor. Uma página do caderno guarda só a referência a elas,
  então editar a marcação no leitor muda o que aparece na página. Se a marcação for apagada, a página mostra a cópia
  guardada quando ela entrou no caderno.
- As respostas das trilhas (trail_notes) continuam sendo escritas na trilha. Cada trilha com respostas vira uma página
  pronta do caderno (/caderno/trilha/<slug>), e qualquer resposta pode ser posta também numa página própria.
- Páginas novas são livres: título, uma linha de descrição e blocos em qualquer ordem (texto, marcação, passagem,
  resposta de trilha). Cada bloco pode subir, descer ou sair, e um bloco novo entra em qualquer ponto da página.

Compartilhar
- Toda página nasce privada. "Link de leitura" cria um endereço que qualquer pessoa com o link abre, sem editar.
- Publicar no feed e mandar pelo chat ligam esse link (avisando) e levam um cartão da página.
"""
import re
import secrets
import time
from contextlib import closing

from flask import Blueprint, abort, flash, jsonify, redirect, render_template, request, url_for

import bible_jump
import corpus
import reading_plans
from accounts import current_user, login_required
from core import get_db

bp = Blueprint("caderno", __name__, url_prefix="/caderno")
KINDS = ("texto", "marcacao", "passagem", "trilha")
MAX_PAGES = 200
MAX_BLOCKS = 300
TEXT_MAX = 5000
TITLE_MAX = 90


def init(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS notebook_pages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            title TEXT NOT NULL, about TEXT NOT NULL DEFAULT '',
            share_token TEXT UNIQUE, created INTEGER NOT NULL, updated INTEGER NOT NULL
        );
        CREATE INDEX IF NOT EXISTS notebook_pages_user ON notebook_pages(user_id, updated);
        CREATE TABLE IF NOT EXISTS notebook_blocks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            page_id INTEGER NOT NULL REFERENCES notebook_pages(id) ON DELETE CASCADE,
            pos REAL NOT NULL, kind TEXT NOT NULL, body TEXT NOT NULL DEFAULT '',
            note_id INTEGER, book TEXT, chapter INTEGER, start_verse INTEGER, end_verse INTEGER,
            plan_slug TEXT, reading_key TEXT,
            snapshot TEXT NOT NULL DEFAULT '',
            created INTEGER NOT NULL, updated INTEGER NOT NULL
        );
        CREATE INDEX IF NOT EXISTS notebook_blocks_page ON notebook_blocks(page_id, pos);
    """)


def _now():
    return int(time.time())


def _clean(value, limit):
    text = (value or "").replace("\r\n", "\n").strip()
    return text[:limit]


def _page(db, page_id, user):
    row = db.execute("SELECT * FROM notebook_pages WHERE id=?", (page_id,)).fetchone()
    if row is None or user is None or row["user_id"] != user["id"]:
        abort(404)
    return row


def pages(db, user):
    return db.execute("""SELECT p.*, (SELECT count(*) FROM notebook_blocks b WHERE b.page_id=p.id) AS blocks
                         FROM notebook_pages p WHERE p.user_id=? ORDER BY p.updated DESC""", (user["id"],)).fetchall()


# ───────── passagens
REF = re.compile(r"(.+?)\s*(\d{1,3})\s*[:,.]\s*(\d{1,3})(?:\s*[-–]\s*(\d{1,3}))?\s*$")


def parse_reference(text):
    """'João 3:16-18' → (book, chapter, start, end). Levanta ValueError com uma mensagem para a pessoa."""
    m = REF.fullmatch(" ".join((text or "").split()))
    book = bible_jump._book(m[1]) if m else None
    if not book:
        raise ValueError("Use uma referência como João 3:16 ou Salmos 23:1-6.")
    chapter, start = int(m[2]), int(m[3])
    end = int(m[4]) if m[4] else start
    if end < start or end - start > 60:
        raise ValueError("Escolha até 60 versículos seguidos.")
    if not verses(book, chapter, start, end):
        raise ValueError(f"Não achei {corpus.BOOKS[book]} {chapter}:{start}.")
    return book, chapter, start, end


def verses(book, chapter, start, end):
    with closing(corpus._connect()) as db:
        return [dict(r) for r in db.execute("""SELECT id, verse, start_verse, end_verse, text FROM verses
                                               WHERE book_code=? AND chapter=? AND end_verse>=? AND start_verse<=? ORDER BY start_verse""",
                                            (book, chapter, start, end))]


def reference(book, chapter, start, end):
    return f"{corpus.BOOKS[book]} {chapter}:{start}" + (f"–{end}" if end != start else "")


def chapter_url(book, chapter, verse):
    return url_for("bible.chapter", book_code=book, chapter=chapter, versiculo=verse, _anchor=f"v{verse}")


# ───────── blocos
def _note(db, note_id, user_id):
    return db.execute("SELECT * FROM bible_notes WHERE id=? AND user_id=?", (note_id, user_id)).fetchone()


def _trail_answer(db, user_id, slug, key):
    plan = reading_plans.PLANS.get(slug)
    if plan is None:
        return None
    day = next((i for i, r in enumerate(plan.readings, start=1) if r.key == key), None)
    if day is None:
        return None
    row = db.execute("SELECT body FROM trail_notes WHERE user_id=? AND plan_slug=? AND reading_key=?", (user_id, slug, key)).fetchone()
    reading = plan.readings[day - 1]
    return {"plan": plan, "day": day, "reading": reading, "body": row["body"] if row else "",
            "url": url_for("reading_plans.detail", slug=slug, day=day, _anchor="caderno")}


def render_blocks(db, page):
    """Blocos prontos para o modelo. Marcações e respostas de trilha são lidas na hora; se sumiram, vale a cópia."""
    out = []
    for b in db.execute("SELECT * FROM notebook_blocks WHERE page_id=? ORDER BY pos, id", (page["id"],)):
        item = dict(b)
        if b["kind"] == "marcacao":
            note = _note(db, b["note_id"], page["user_id"]) if b["note_id"] else None
            if note:
                item.update(title=note["title"], text=note["body"], color=note["color"], excerpt=note["excerpt"],
                            ref=reference(note["book"], note["chapter"], note["start_verse"], note["end_verse"]),
                            url=chapter_url(note["book"], note["chapter"], note["start_verse"]))
                if not note["excerpt"]:
                    item["excerpt"] = " ".join(v["text"] for v in verses(note["book"], note["chapter"], note["start_verse"], note["end_verse"]))[:600]
            else:
                item.update(title="", text=b["snapshot"], color="none", excerpt="", ref=b["body"], url=None, gone=True)
        elif b["kind"] == "passagem":
            item.update(ref=reference(b["book"], b["chapter"], b["start_verse"], b["end_verse"]),
                        url=chapter_url(b["book"], b["chapter"], b["start_verse"]),
                        verses=verses(b["book"], b["chapter"], b["start_verse"], b["end_verse"]))
        elif b["kind"] == "trilha":
            answer = _trail_answer(db, page["user_id"], b["plan_slug"], b["reading_key"])
            if answer:
                item.update(ref=f"{answer['plan'].title} · dia {answer['day']}", question=answer["reading"].question,
                            passage=answer["reading"].reference, text=answer["body"] or b["snapshot"], url=answer["url"])
            else:
                item.update(ref="Trilha", question="", passage="", text=b["snapshot"], url=None, gone=True)
        out.append(item)
    return out


def _position(db, page_id, after):
    """Posição para entrar depois do bloco `after` (0 = no topo; None = no fim)."""
    rows = [r["pos"] for r in db.execute("SELECT pos FROM notebook_blocks WHERE page_id=? ORDER BY pos, id", (page_id,))]
    if not rows:
        return 1.0
    if after is None:
        return rows[-1] + 1
    if after == 0:
        return rows[0] - 1
    here = db.execute("SELECT pos FROM notebook_blocks WHERE id=? AND page_id=?", (after, page_id)).fetchone()
    if here is None:
        return rows[-1] + 1
    later = [p for p in rows if p > here["pos"]]
    return (here["pos"] + later[0]) / 2 if later else here["pos"] + 1


def add_block(db, page, user, form):
    """Cria um bloco a partir de um formulário. Devolve (ok, mensagem)."""
    kind = form.get("kind")
    if kind not in KINDS:
        return False, "Escolha o que pôr na página."
    if db.execute("SELECT count(*) FROM notebook_blocks WHERE page_id=?", (page["id"],)).fetchone()[0] >= MAX_BLOCKS:
        return False, "Esta página já está cheia. Crie outra página."
    after = form.get("depois", type=int) if form.get("depois") not in (None, "") else None
    now = _now()
    fields = {"kind": kind, "body": "", "note_id": None, "book": None, "chapter": None, "start_verse": None, "end_verse": None,
              "plan_slug": None, "reading_key": None, "snapshot": ""}
    if kind == "texto":
        fields["body"] = _clean(form.get("body"), TEXT_MAX)
        if not fields["body"]:
            return False, "Escreva algo antes de pôr na página."
    elif kind == "marcacao":
        note = _note(db, form.get("note_id", type=int), user["id"])
        if note is None:
            return False, "Essa marcação não foi encontrada."
        fields.update(note_id=note["id"], body=reference(note["book"], note["chapter"], note["start_verse"], note["end_verse"]),
                      snapshot=(note["title"] + "\n" if note["title"] else "") + note["body"])
    elif kind == "passagem":
        try:
            book, chapter, start, end = parse_reference(form.get("ref"))
        except ValueError as error:
            return False, str(error)
        fields.update(book=book, chapter=chapter, start_verse=start, end_verse=end)
    else:
        plan, _, key = (form.get("answer") or "").partition("|")
        plan, key = (plan, key) if key else (form.get("plan"), form.get("key"))
        answer = _trail_answer(db, user["id"], plan, key)
        if answer is None or not answer["body"]:
            return False, "Essa resposta da trilha não foi encontrada."
        fields.update(plan_slug=plan, reading_key=key, snapshot=answer["body"])
    with db:
        db.execute("""INSERT INTO notebook_blocks(page_id,pos,kind,body,note_id,book,chapter,start_verse,end_verse,plan_slug,reading_key,snapshot,created,updated)
                      VALUES(:page,:pos,:kind,:body,:note_id,:book,:chapter,:start_verse,:end_verse,:plan_slug,:reading_key,:snapshot,:now,:now)""",
                   {**fields, "page": page["id"], "pos": _position(db, page["id"], after), "now": now})
        db.execute("UPDATE notebook_pages SET updated=? WHERE id=?", (now, page["id"]))
    return True, "Posto na página."


def share_on(db, page):
    """Liga o link de leitura (se ainda não estava) e devolve o token."""
    if page["share_token"]:
        return page["share_token"]
    token = secrets.token_urlsafe(9)
    with db:
        db.execute("UPDATE notebook_pages SET share_token=? WHERE id=?", (token, page["id"]))
    return token


def page_card(db, page_id):
    """Cartão de uma página compartilhada (para o feed e o chat). Só sai se o link de leitura estiver ligado."""
    row = db.execute("""SELECT p.id, p.title, p.about, p.share_token, COALESCE(NULLIF(pr.display_name,''), u.name) AS owner,
                        (SELECT count(*) FROM notebook_blocks b WHERE b.page_id=p.id) AS blocks
                        FROM notebook_pages p JOIN users u ON u.id=p.user_id LEFT JOIN user_profiles pr ON pr.user_id=p.user_id
                        WHERE p.id=?""", (page_id,)).fetchone()
    if row is None or not row["share_token"]:
        return None
    card = dict(row)
    card["url"] = url_for("caderno.shared", token=row["share_token"])
    first = db.execute("""SELECT body, kind, book, chapter, start_verse, end_verse FROM notebook_blocks WHERE page_id=? ORDER BY pos, id LIMIT 1""",
                       (page_id,)).fetchone()
    card["lead"] = ""
    if first is not None:
        if first["kind"] == "texto":
            card["lead"] = first["body"][:220]
        elif first["kind"] == "passagem":
            card["lead"] = reference(first["book"], first["chapter"], first["start_verse"], first["end_verse"])
        else:
            card["lead"] = first["body"][:220]
    return card


# ───────── páginas do caderno
def _trails(db, user):
    """Trilhas com respostas no caderno, da mais recente para a mais antiga."""
    rows = db.execute("""SELECT plan_slug, count(*) AS n, max(updated) AS last FROM trail_notes
                         WHERE user_id=? AND body<>'' GROUP BY plan_slug ORDER BY last DESC""", (user["id"],)).fetchall()
    return [{"plan": reading_plans.PLANS[r["plan_slug"]], "count": r["n"]} for r in rows if r["plan_slug"] in reading_plans.PLANS]


@bp.get("")
@login_required
def index():
    db = get_db()
    user = current_user()
    marks = db.execute("""SELECT id, book, chapter, start_verse, end_verse, color, title, body, updated_at FROM bible_notes
                          WHERE user_id=? AND (title<>'' OR body<>'') ORDER BY updated_at DESC LIMIT 6""", (user["id"],)).fetchall()
    total_marks = db.execute("SELECT count(*) FROM bible_notes WHERE user_id=?", (user["id"],)).fetchone()[0]
    return render_template("caderno.html", pages=pages(db, user), trails=_trails(db, user),
                           marks=[{**dict(m), "ref": reference(m["book"], m["chapter"], m["start_verse"], m["end_verse"])} for m in marks],
                           total_marks=total_marks)


@bp.post("/nova")
@login_required
def new_page():
    db = get_db()
    user = current_user()
    title = _clean(request.form.get("title"), TITLE_MAX)
    if not title:
        flash("Dê um nome para a página.")
        return redirect(url_for("caderno.index"), code=303)
    if db.execute("SELECT count(*) FROM notebook_pages WHERE user_id=?", (user["id"],)).fetchone()[0] >= MAX_PAGES:
        flash("Você chegou ao limite de páginas. Apague uma página antiga para criar outra.")
        return redirect(url_for("caderno.index"), code=303)
    now = _now()
    with db:
        pid = db.execute("INSERT INTO notebook_pages(user_id,title,about,created,updated) VALUES(?,?,?,?,?)",
                         (user["id"], title, _clean(request.form.get("about"), 200), now, now)).lastrowid
    page = db.execute("SELECT * FROM notebook_pages WHERE id=?", (pid,)).fetchone()
    if request.form.get("kind"):                       # "nova página" direto do leitor ou da trilha: já leva o primeiro bloco
        ok, message = add_block(db, page, user, request.form)
        if request.headers.get("X-Requested-With") == "fetch":
            return jsonify(ok=ok, message=message, page={"id": pid, "title": title, "url": url_for("caderno.page", page_id=pid)}), 200 if ok else 400
    elif request.headers.get("X-Requested-With") == "fetch":
        return jsonify(ok=True, page={"id": pid, "title": title, "url": url_for("caderno.page", page_id=pid)})
    return redirect(url_for("caderno.page", page_id=pid), code=303)


@bp.get("/paginas.json")
@login_required
def pages_json():
    return jsonify(pages=[{"id": p["id"], "title": p["title"]} for p in pages(get_db(), current_user())])


@bp.get("/p/<int:page_id>")
@login_required
def page(page_id):
    db = get_db()
    user = current_user()
    row = _page(db, page_id, user)
    marks = db.execute("""SELECT id, book, chapter, start_verse, end_verse, title FROM bible_notes WHERE user_id=?
                          ORDER BY updated_at DESC LIMIT 80""", (user["id"],)).fetchall()
    answers = []
    for t in _trails(db, user)[:8]:
        bodies = {r["reading_key"]: r["body"] for r in db.execute(
            "SELECT reading_key, body FROM trail_notes WHERE user_id=? AND plan_slug=? AND body<>''", (user["id"], t["plan"].slug))}
        for day, r in enumerate(t["plan"].readings, start=1):
            if r.key in bodies:
                answers.append({"plan": t["plan"].slug, "key": r.key, "label": f"{t['plan'].title} · dia {day}: {bodies[r.key][:60]}"})
    return render_template("caderno_pagina.html", page=row, blocks=render_blocks(db, row), owner=True,
                           marks=[{"id": m["id"], "label": reference(m["book"], m["chapter"], m["start_verse"], m["end_verse"]) + (f" · {m['title']}" if m["title"] else "")} for m in marks],
                           answers=answers, share_url=url_for("caderno.shared", token=row["share_token"], _external=True) if row["share_token"] else None)


@bp.post("/p/<int:page_id>")
@login_required
def edit_page(page_id):
    db = get_db()
    row = _page(db, page_id, current_user())
    action = request.form.get("acao", "salvar")
    back = url_for("caderno.page", page_id=page_id)
    with db:
        if action == "salvar":
            title = _clean(request.form.get("title"), TITLE_MAX) or row["title"]
            db.execute("UPDATE notebook_pages SET title=?, about=?, updated=? WHERE id=?",
                       (title, _clean(request.form.get("about"), 200), _now(), page_id))
            flash("Página salva.")
        elif action == "link":
            share_on(db, row)
            flash("Link de leitura ligado. Quem tiver o link lê a página, sem poder editar.")
        elif action == "sem_link":
            db.execute("UPDATE notebook_pages SET share_token=NULL WHERE id=?", (page_id,))
            flash("Link desligado. A página voltou a ser só sua.")
        elif action == "novo_link":
            db.execute("UPDATE notebook_pages SET share_token=? WHERE id=?", (secrets.token_urlsafe(9), page_id))
            flash("Link novo criado. O link antigo parou de abrir.")
        elif action == "apagar":
            db.execute("DELETE FROM notebook_pages WHERE id=?", (page_id,))
            flash("Página apagada. As marcações da Bíblia e as respostas das trilhas continuam guardadas.")
            return redirect(url_for("caderno.index"), code=303)
        else:
            abort(400)
    return redirect(back, code=303)


@bp.post("/p/<int:page_id>/blocos")
@login_required
def add(page_id):
    db = get_db()
    user = current_user()
    row = _page(db, page_id, user)
    ok, message = add_block(db, row, user, request.form)
    if request.headers.get("X-Requested-With") == "fetch":
        return jsonify(ok=ok, message=message, url=url_for("caderno.page", page_id=page_id)), 200 if ok else 400
    flash(message)
    back = request.form.get("voltar") or url_for("caderno.page", page_id=page_id)
    return redirect(back if back.startswith("/") and not back.startswith("//") else url_for("caderno.page", page_id=page_id), code=303)


@bp.post("/p/<int:page_id>/bloco/<int:block_id>")
@login_required
def block(page_id, block_id):
    db = get_db()
    _page(db, page_id, current_user())
    b = db.execute("SELECT * FROM notebook_blocks WHERE id=? AND page_id=?", (block_id, page_id)).fetchone()
    if b is None:
        abort(404)
    action = request.form.get("acao")
    with db:
        if action == "salvar" and b["kind"] == "texto":
            body = _clean(request.form.get("body"), TEXT_MAX)
            if body:
                db.execute("UPDATE notebook_blocks SET body=?, updated=? WHERE id=?", (body, _now(), block_id))
            else:
                db.execute("DELETE FROM notebook_blocks WHERE id=?", (block_id,))
        elif action in ("subir", "descer"):
            op, order = ("<", "DESC") if action == "subir" else (">", "ASC")
            other = db.execute(f"SELECT id, pos FROM notebook_blocks WHERE page_id=? AND (pos {op} ? OR (pos=? AND id {op} ?)) ORDER BY pos {order}, id {order} LIMIT 1",
                               (page_id, b["pos"], b["pos"], block_id)).fetchone()
            if other:
                db.execute("UPDATE notebook_blocks SET pos=? WHERE id=?", (other["pos"], block_id))
                db.execute("UPDATE notebook_blocks SET pos=? WHERE id=?", (b["pos"], other["id"]))
                if other["pos"] == b["pos"]:        # posições iguais: separa para a troca valer
                    db.execute("UPDATE notebook_blocks SET pos=pos+? WHERE id=?", (-0.001 if action == "subir" else 0.001, block_id))
        elif action == "tirar":
            db.execute("DELETE FROM notebook_blocks WHERE id=?", (block_id,))
        else:
            abort(400)
        db.execute("UPDATE notebook_pages SET updated=? WHERE id=?", (_now(), page_id))
    if request.headers.get("X-Requested-With") == "fetch":
        return jsonify(ok=True)
    return redirect(url_for("caderno.page", page_id=page_id, _anchor=f"b{block_id}" if action != "tirar" else None), code=303)


@bp.get("/ver/<token>")
def shared(token):
    db = get_db()
    row = db.execute("SELECT * FROM notebook_pages WHERE share_token=?", (token,)).fetchone()
    if row is None:
        abort(404)
    owner = db.execute("""SELECT u.id, COALESCE(NULLIF(pr.display_name,''), u.name) AS name, pr.handle, pr.avatar_version AS av
                          FROM users u LEFT JOIN user_profiles pr ON pr.user_id=u.id WHERE u.id=?""", (row["user_id"],)).fetchone()
    user = current_user()
    resp = render_template("caderno_pagina.html", page=row, blocks=render_blocks(db, row), owner=bool(user and user["id"] == row["user_id"]),
                           shared=True, author=owner)
    return resp, 200, {"X-Robots-Tag": "noindex"}


@bp.get("/trilha/<slug>")
@login_required
def trail(slug):
    plan = reading_plans.PLANS.get(slug)
    if plan is None:
        abort(404)
    db = get_db()
    user = current_user()
    bodies = {r["reading_key"]: r["body"] for r in db.execute(
        "SELECT reading_key, body FROM trail_notes WHERE user_id=? AND plan_slug=? AND body<>''", (user["id"], slug))}
    days = [{"day": i, "reading": r, "body": bodies.get(r.key, "")} for i, r in enumerate(plan.readings, start=1)]
    return render_template("caderno_trilha.html", plan=plan, days=days, pages=pages(db, user), written=len(bodies))


@bp.get("/marcacoes")
@login_required
def marks():
    db = get_db()
    user = current_user()
    rows = db.execute("SELECT * FROM bible_notes WHERE user_id=? ORDER BY updated_at DESC LIMIT 400", (user["id"],)).fetchall()
    items = [{**dict(r), "ref": reference(r["book"], r["chapter"], r["start_verse"], r["end_verse"]),
              "url": chapter_url(r["book"], r["chapter"], r["start_verse"])} for r in rows]
    return render_template("caderno_marcacoes.html", items=items, pages=pages(db, user))


# ───────── compartilhar na comunidade (feed e chat ficam no blueprint da comunidade, com a porta de idade dela)
import social  # noqa: E402

def init_social(db):
    """Publicação que leva uma página do caderno (chamado por social.init_social, depois de criar posts)."""
    cols = {r[1] for r in db.execute("PRAGMA table_info(posts)")}
    if "notebook_page" not in cols:
        db.execute("ALTER TABLE posts ADD COLUMN notebook_page INTEGER")


@social.bp.post("/comunidade/caderno/<int:page_id>/publicar")
@login_required
def publish_page(page_id):
    social.gate()
    db = get_db()
    user = current_user()
    row = _page(db, page_id, user)
    import friends
    audience = request.form.get("audience") if request.form.get("audience") in friends.AUDIENCES else friends.DEFAULT_AUDIENCE
    body = social._text(request.form.get("body"), 1000)
    if social._throttle("posts", user["id"], "user_id", social.POSTS_PER_DAY):
        flash("Você já publicou bastante hoje. Tente de novo amanhã.")
        return redirect(url_for("caderno.page", page_id=page_id), code=303)
    was_private = not row["share_token"]
    share_on(db, row)
    with db:
        pid = db.execute("INSERT INTO posts(user_id,kind,body,audience,notebook_page,created) VALUES(?,?,?,?,?,?)",
                         (user["id"], "post", body, audience, page_id, _now())).lastrowid
    social.profile_for(db, user)
    flash("Página publicada no feed." + (" O link de leitura dela foi ligado." if was_private else ""))
    return redirect(url_for("social.post_page", post_id=pid), code=303)
