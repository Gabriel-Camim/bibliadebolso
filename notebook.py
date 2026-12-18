"""Caderno: páginas pessoais que juntam as marcações da Bíblia, as respostas das trilhas, passagens e texto livre.

Como se encaixa no que já existia
- As marcações (bible_notes) continuam sendo feitas no leitor. Uma página do caderno guarda só a referência a elas,
  então editar a marcação no leitor muda o que aparece na página. Se a marcação for apagada, a página mostra a cópia
  guardada quando ela entrou no caderno.
- As respostas das trilhas (trail_notes) continuam sendo escritas na trilha. Cada trilha com respostas vira uma página
  pronta do caderno (/caderno/trilha/<slug>), e qualquer resposta pode ser posta também numa página própria.
- Cada página é uma folha de texto (editor no navegador): títulos, negrito, itálico, listas, citação, marca-texto e link.
  No meio do texto entram marcações, passagens e respostas de trilha, guardadas como <figure data-embed> vazias e
  montadas na hora de mostrar. O HTML que chega do navegador passa por notebook_html.clean (lista fechada de marcas).
- A primeira versão guardava blocos (notebook_blocks). Essas páginas viram texto na primeira leitura (content_of).

Compartilhar
- Toda página nasce privada. "Link de leitura" cria um endereço que qualquer pessoa com o link abre, sem editar.
- Publicar no feed e mandar pelo chat ligam esse link (avisando) e levam um cartão da página.
"""
import html
import re
import secrets
import time
from contextlib import closing

from flask import Blueprint, abort, flash, jsonify, redirect, render_template, request, url_for
from markupsafe import Markup

import notebook_html

import bible_jump
import corpus
import reading_plans
from accounts import current_user, login_required
from core import get_db

bp = Blueprint("caderno", __name__, url_prefix="/caderno")
KINDS = ("texto", "marcacao", "passagem", "trilha")
MAX_PAGES = 200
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
        CREATE TABLE IF NOT EXISTS notebook_snapshots (
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            kind TEXT NOT NULL, ref TEXT NOT NULL, text TEXT NOT NULL DEFAULT '',
            PRIMARY KEY(user_id, kind, ref)
        );
    """)
    cols = {r[1] for r in db.execute("PRAGMA table_info(notebook_pages)")}
    if "content" not in cols:
        db.execute("ALTER TABLE notebook_pages ADD COLUMN content TEXT")          # NULL: página antiga, em blocos
    if "revision" not in cols:
        db.execute("ALTER TABLE notebook_pages ADD COLUMN revision INTEGER NOT NULL DEFAULT 0")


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
    out = []
    for p in db.execute("SELECT * FROM notebook_pages WHERE user_id=? ORDER BY updated DESC", (user["id"],)).fetchall():
        item = dict(p)
        content = content_of(db, p)
        item["lead"] = notebook_html.plain(content, 140)
        item["words"] = len(notebook_html.plain(content, 10 ** 6).split())
        item.pop("content")
        out.append(item)
    return out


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


# ───────── embutidos (marcação, passagem, resposta de trilha) dentro do texto
def passage_ref(book, chapter, start, end):
    return f"{book}.{chapter}.{start}.{end}"


def _snapshot(db, user_id, kind, ref, text):
    with db:
        db.execute("""INSERT INTO notebook_snapshots(user_id,kind,ref,text) VALUES(?,?,?,?)
                      ON CONFLICT(user_id,kind,ref) DO UPDATE SET text=excluded.text""", (user_id, kind, ref, text[:3000]))


def _gone(db, user_id, kind, ref, fallback):
    """Embutido cuja origem sumiu: mostra a cópia (1ª linha = rótulo)."""
    snap = db.execute("SELECT text FROM notebook_snapshots WHERE user_id=? AND kind=? AND ref=?", (user_id, kind, ref)).fetchone()
    label, _, text = (snap["text"] if snap else "").partition("\n")
    return {"kind": kind, "ref": ref, "gone": True, "label": (label or fallback) + " · apagada" if kind == "marcacao" else (label or fallback), "text": text}


def remember(db, user_id, content):
    """Guarda a cópia de cada marcação e resposta de trilha que está na página (para quando a origem for apagada)."""
    for kind, ref in notebook_html.embeds(content):
        if kind == "passagem":
            continue
        data = embed_data(db, user_id, kind, ref)
        if data and not data.get("gone"):
            body = "\n".join(x for x in (data.get("title"), data.get("text")) if x)
            _snapshot(db, user_id, kind, ref, data["label"] + "\n" + body)


def embed_data(db, user_id, kind, ref):
    """Dados de um embutido para o modelo, lidos na hora. None se o ref não faz sentido."""
    if kind == "marcacao":
        note = _note(db, int(ref), user_id) if ref.isdigit() else None
        if note is None:
            return _gone(db, user_id, kind, ref, "Marcação")
        excerpt = note["excerpt"] or " ".join(v["text"] for v in verses(note["book"], note["chapter"], note["start_verse"], note["end_verse"]))[:600]
        return {"kind": kind, "ref": ref, "label": reference(note["book"], note["chapter"], note["start_verse"], note["end_verse"]),
                "url": chapter_url(note["book"], note["chapter"], note["start_verse"]), "tone": note["color"], "excerpt": excerpt,
                "title": note["title"], "text": note["body"]}
    if kind == "passagem":
        try:
            book, chapter, start, end = ref.split(".")
            chapter, start, end = int(chapter), int(start), int(end)
        except ValueError:
            return None
        if book not in corpus.BOOKS:
            return None
        found = verses(book, chapter, start, end)
        if not found:
            return None
        return {"kind": kind, "ref": ref, "label": reference(book, chapter, start, end), "url": chapter_url(book, chapter, start), "verses": found}
    if kind == "trilha":
        slug, _, key = ref.partition("|")
        answer = _trail_answer(db, user_id, slug, key)
        if answer is None or not answer["body"]:
            return _gone(db, user_id, kind, ref, "Resposta de trilha")
        return {"kind": kind, "ref": ref, "label": f"{answer['plan'].title} · dia {answer['day']}", "url": answer["url"],
                "passage": answer["reading"].reference, "question": answer["reading"].question, "text": answer["body"]}
    return None


def render_embed(db, user_id, kind, ref, editable=False):
    data = embed_data(db, user_id, kind, ref)
    if data is None:
        return ""
    return render_template("_caderno_embed.html", e=data, editable=editable)


def render_content(db, page, editable=False):
    return Markup(notebook_html.render(content_of(db, page), lambda k, r: render_embed(db, page["user_id"], k, r, editable)))


def make_embed(db, user, kind, value):
    """Valida o pedido de embutido e devolve (ref, erro). value: id da marcação, 'João 3:16' ou 'slug|chave'."""
    value = (value or "").strip()
    if kind == "marcacao":
        note = _note(db, int(value), user["id"]) if value.isdigit() else None
        if note is None:
            return None, "Essa marcação não foi encontrada."
        return value, None
    if kind == "passagem":
        try:
            return passage_ref(*parse_reference(value)), None
        except ValueError as error:
            return None, str(error)
    if kind == "trilha":
        slug, _, key = value.partition("|")
        answer = _trail_answer(db, user["id"], slug, key)
        if answer is None or not answer["body"]:
            return None, "Essa resposta da trilha não foi encontrada."
        return value, None
    return None, "Escolha o que inserir."


def content_of(db, page):
    """Texto da página. Páginas da primeira versão (em blocos) viram texto na primeira leitura."""
    if page["content"] is not None:
        return page["content"]
    parts = []
    for b in db.execute("SELECT * FROM notebook_blocks WHERE page_id=? ORDER BY pos, id", (page["id"],)):
        if b["kind"] == "texto":
            parts += [f"<p>{html.escape(para).replace(chr(10), '<br>')}</p>" for para in b["body"].split("\n\n") if para.strip()]
        elif b["kind"] == "marcacao" and b["note_id"]:
            _snapshot(db, page["user_id"], "marcacao", str(b["note_id"]), b["body"] + "\n" + b["snapshot"])
            parts.append(f'<figure data-embed="marcacao" data-ref="{b["note_id"]}"></figure>')
        elif b["kind"] == "passagem":
            parts.append(f'<figure data-embed="passagem" data-ref="{passage_ref(b["book"], b["chapter"], b["start_verse"], b["end_verse"])}"></figure>')
        elif b["kind"] == "trilha":
            ref = f'{b["plan_slug"]}|{b["reading_key"]}'
            _snapshot(db, page["user_id"], "trilha", ref, "Resposta de trilha\n" + b["snapshot"])
            parts.append(f'<figure data-embed="trilha" data-ref="{html.escape(ref)}"></figure>')
    content = notebook_html.clean("".join(parts))
    with db:
        db.execute("UPDATE notebook_pages SET content=? WHERE id=?", (content, page["id"]))
    return content


def append(db, page, user, form):
    """Põe algo no fim da página (do leitor, da trilha ou das marcações). Devolve (ok, mensagem)."""
    kind = form.get("kind")
    if kind == "texto":
        body = _clean(form.get("body"), TEXT_MAX)
        if not body:
            return False, "Escreva algo antes de pôr na página."
        piece = "".join(f"<p>{html.escape(p)}</p>" for p in body.split("\n\n") if p.strip())
    else:
        value = form.get("note_id") if kind == "marcacao" else form.get("ref") if kind == "passagem" else (
            form.get("answer") or f'{form.get("plan")}|{form.get("key")}')
        ref, error = make_embed(db, user, kind, value)
        if error:
            return False, error
        piece = f'<figure data-embed="{kind}" data-ref="{html.escape(ref)}"></figure>'
    content = notebook_html.clean(content_of(db, page) + piece)
    remember(db, user["id"], piece)
    with db:
        db.execute("UPDATE notebook_pages SET content=?, revision=revision+1, updated=? WHERE id=?", (content, _now(), page["id"]))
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
    row = db.execute("""SELECT p.*, COALESCE(NULLIF(pr.display_name,''), u.name) AS owner
                        FROM notebook_pages p JOIN users u ON u.id=p.user_id LEFT JOIN user_profiles pr ON pr.user_id=p.user_id
                        WHERE p.id=?""", (page_id,)).fetchone()
    if row is None or not row["share_token"]:
        return None
    card = dict(row)
    card["url"] = url_for("caderno.shared", token=row["share_token"])
    content = content_of(db, row)
    card["lead"] = notebook_html.plain(content)
    card["embeds"] = len(notebook_html.embeds(content))
    card.pop("content", None)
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
        pid = db.execute("INSERT INTO notebook_pages(user_id,title,about,content,created,updated) VALUES(?,?,?,'',?,?)",
                         (user["id"], title, _clean(request.form.get("about"), 200), now, now)).lastrowid
    page = db.execute("SELECT * FROM notebook_pages WHERE id=?", (pid,)).fetchone()
    if request.form.get("kind"):                       # "nova página" direto do leitor ou da trilha: já leva o primeiro bloco
        ok, message = append(db, page, user, request.form)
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
                          ORDER BY updated_at DESC LIMIT 120""", (user["id"],)).fetchall()
    answers = []
    for t in _trails(db, user)[:10]:
        bodies = {r["reading_key"]: r["body"] for r in db.execute(
            "SELECT reading_key, body FROM trail_notes WHERE user_id=? AND plan_slug=? AND body<>''", (user["id"], t["plan"].slug))}
        for day, r in enumerate(t["plan"].readings, start=1):
            if r.key in bodies:
                answers.append({"value": f"{t['plan'].slug}|{r.key}", "label": f"{t['plan'].title} · dia {day}: {bodies[r.key][:60]}"})
    row = db.execute("SELECT * FROM notebook_pages WHERE id=?", (page_id,)).fetchone()
    return render_template("caderno_pagina.html", page=row, body=render_content(db, row, editable=True), owner=True,
                           marks=[{"id": m["id"], "label": reference(m["book"], m["chapter"], m["start_verse"], m["end_verse"]) + (f" · {m['title']}" if m["title"] else "")} for m in marks],
                           answers=answers, share_url=url_for("caderno.shared", token=row["share_token"], _external=True) if row["share_token"] else None)


@bp.post("/p/<int:page_id>/texto")
@login_required
def save_text(page_id):
    """Salvamento do editor (automático). Recusa se a página mudou noutra aba depois que esta abriu."""
    db = get_db()
    row = _page(db, page_id, current_user())
    data = request.get_json(silent=True) or {}
    if data.get("revision") is not None and int(data["revision"]) != row["revision"]:
        return jsonify(ok=False, message="Esta página foi mudada em outra aba. Recarregue para ver a versão mais nova.",
                       revision=row["revision"]), 409
    content = notebook_html.clean(data.get("content", ""))
    remember(db, row["user_id"], content)
    title = _clean(data.get("title"), TITLE_MAX) or row["title"]
    with db:
        db.execute("UPDATE notebook_pages SET content=?, title=?, revision=revision+1, updated=? WHERE id=?",
                   (content, title, _now(), page_id))
    return jsonify(ok=True, revision=row["revision"] + 1)


@bp.get("/p/<int:page_id>/embutir")
@login_required
def embed(page_id):
    """HTML de um embutido para o editor inserir onde está o cursor."""
    db = get_db()
    user = current_user()
    _page(db, page_id, user)
    kind = request.args.get("tipo")
    ref, error = make_embed(db, user, kind, request.args.get("valor"))
    if error:
        return jsonify(ok=False, message=error), 400
    return jsonify(ok=True, html=render_embed(db, user["id"], kind, ref, editable=True))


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
    ok, message = append(db, row, user, request.form)
    if request.headers.get("X-Requested-With") == "fetch":
        return jsonify(ok=ok, message=message, url=url_for("caderno.page", page_id=page_id)), 200 if ok else 400
    flash(message)
    back = request.form.get("voltar") or url_for("caderno.page", page_id=page_id)
    return redirect(back if back.startswith("/") and not back.startswith("//") else url_for("caderno.page", page_id=page_id), code=303)


@bp.get("/ver/<token>")
def shared(token):
    db = get_db()
    row = db.execute("SELECT * FROM notebook_pages WHERE share_token=?", (token,)).fetchone()
    if row is None:
        abort(404)
    owner = db.execute("""SELECT u.id, COALESCE(NULLIF(pr.display_name,''), u.name) AS name, pr.handle, pr.avatar_version AS av
                          FROM users u LEFT JOIN user_profiles pr ON pr.user_id=u.id WHERE u.id=?""", (row["user_id"],)).fetchone()
    user = current_user()
    resp = render_template("caderno_pagina.html", page=row, body=render_content(db, row), owner=bool(user and user["id"] == row["user_id"]),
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
