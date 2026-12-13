"""Presentear um versículo: um cartão com link próprio, que se manda por WhatsApp.

Quem cria não precisa de conta. O texto do versículo vem sempre da Bíblia do site (o cartão guarda só o número
do versículo, o recado e os nomes), e o recado não aceita links, para o cartão não servir de isca. A pessoa que
criou recebe um endereço secreto, separado do endereço do cartão, onde vê se o presente já foi aberto.
Pré-visualizações de aplicativos (WhatsApp, Facebook, buscadores) e carregamentos antecipados não contam como abertura.
"""
import re
import secrets
import time
from contextlib import closing
from urllib.parse import quote

from flask import Blueprint, abort, current_app, make_response, redirect, render_template, request, session, url_for

import bible_browser
import bible_jump
import corpus
from accounts import current_user
from core import get_db, write_one
from journey_content import MOODS

bp = Blueprint("gifts", __name__)

MESSAGE_MAX = 300
NAME_MAX = 40
CREATE_LIMIT = (10, 3600)           # criações por hora e por visitante
_hits = {}

DDL = """
    CREATE TABLE IF NOT EXISTS gift_cards (
        code TEXT PRIMARY KEY,
        manage_token TEXT NOT NULL UNIQUE,
        verse_id INTEGER NOT NULL,
        message TEXT NOT NULL DEFAULT '',
        from_name TEXT NOT NULL DEFAULT '',
        to_name TEXT NOT NULL DEFAULT '',
        user_id INTEGER REFERENCES users(id) ON DELETE CASCADE,
        created_at INTEGER NOT NULL,
        opens INTEGER NOT NULL DEFAULT 0,
        first_opened_at INTEGER,
        last_opened_at INTEGER
    );
    CREATE INDEX IF NOT EXISTS gift_by_user ON gift_cards(user_id, created_at DESC);
"""
BOT_WORDS = ("bot", "spider", "crawl", "preview", "whatsapp", "facebookexternalhit", "telegram", "slack", "discord",
             "twitter", "linkedin", "skype", "headless", "curl", "wget", "python-requests", "okhttp")
LINK_LIKE = re.compile(r"(https?:|www\.|\b\w+\.(com|net|org|br|io|me|ly|co|app|xyz|top|info)\b|@\w+\.\w+)", re.I)
CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f‪-‮⁦-⁩]")


def init_gifts(db):
    db.executescript(DDL)


def _clean(text, limit):
    text = CONTROL.sub("", text or "").replace("\r", "")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    return text[:limit]


def _throttled():
    ip = (request.access_route[0] if request.access_route else request.remote_addr) or "?"
    now = time.time()
    limit, window = CREATE_LIMIT
    recent = [t for t in _hits.get(ip, []) if now - t < window]
    if len(recent) >= limit:
        _hits[ip] = recent
        return True
    recent.append(now)
    if len(_hits) > 2000:
        _hits.clear()
    _hits[ip] = recent
    return False


def verse_from_text(text):
    """Aceita 'João 3:16' (ou 'Jo 3 16'). Devolve o versículo da edição do site ou None."""
    text = " ".join((text or "").split())
    found = re.fullmatch(r"(.+?)\s*(\d{1,3})\s*[:,. ]\s*(\d{1,3})", text)
    if not found:
        return None
    book = bible_jump._book(found[1])
    if not book:
        return None
    with closing(corpus._connect()) as db:
        row = db.execute(f"""SELECT {corpus.FIELDS} FROM verses WHERE book_code=? AND chapter=? AND ? BETWEEN start_verse
                             AND end_verse AND text<>'' ORDER BY start_verse LIMIT 1""",
                         (book, int(found[2]), int(found[3]))).fetchone()
    return corpus._public(row)


def suggestions():
    """Um versículo por humor da Jornada, para quem não sabe qual escolher."""
    out = []
    for mood in MOODS[:8]:
        verse = _verse_by_ref(*mood[6][0])
        if verse:
            out.append({"label": mood[1], "id": verse["id"], "reference": verse["reference"]})
    return out


def _verse_by_ref(book, chapter, number):
    with closing(corpus._connect()) as db:
        row = db.execute(f"""SELECT {corpus.FIELDS} FROM verses WHERE book_code=? AND chapter=? AND ? BETWEEN start_verse
                             AND end_verse AND text<>'' ORDER BY start_verse LIMIT 1""", (book, chapter, number)).fetchone()
    return corpus._public(row)


def _is_bot():
    agent = (request.headers.get("User-Agent") or "").lower()
    return (not agent or any(word in agent for word in BOT_WORDS)
            or "prefetch" in request.headers.get("Sec-Purpose", "").lower()
            or request.headers.get("Purpose", "").lower() == "prefetch")


def _share_url(code):
    base = (current_app.config.get("PUBLIC_BASE_URL") or request.url_root).rstrip("/")
    return f"{base}/p/{code}"


@bp.route("/presente", methods=["GET", "POST"])
def create():
    error, form = "", {"message": "", "from_name": "", "to_name": "", "reference": ""}
    verse = None
    if request.method == "POST":
        form = {k: _clean(request.form.get(k, ""), MESSAGE_MAX if k == "message" else NAME_MAX if k.endswith("name") else 40)
                for k in form}
        if form["reference"]:             # a passagem escrita vale mais que a que veio preenchida
            verse = verse_from_text(form["reference"])
            if verse is None:
                error = "Não achei essa passagem. Escreva assim: João 3:16."
        else:
            try:
                verse = corpus.verse_by_id(int(request.form.get("verse_id", "")))
            except ValueError:
                verse = None
        if verse is None and not error:
            error = "Escolha o versículo que você quer mandar."
        if not error and any(LINK_LIKE.search(form[k]) for k in ("message", "from_name", "to_name")):
            error = "Por segurança, o recado e os nomes não podem ter links nem endereços."
        if not error and _throttled():
            error = "Você já criou vários cartões agora há pouco. Tente de novo mais tarde."
        if not error:
            user = current_user()
            code, token = secrets.token_urlsafe(7), secrets.token_urlsafe(18)
            write_one("""INSERT INTO gift_cards(code, manage_token, verse_id, message, from_name, to_name, user_id, created_at)
                         VALUES(?,?,?,?,?,?,?,?)""",
                      (code, token, verse["id"], form["message"], form["from_name"], form["to_name"],
                       user["id"] if user else None, int(time.time())))
            mine = list(session.get("gifts_mine", []))[-19:] + [code]
            session["gifts_mine"] = mine
            return redirect(url_for("gifts.manage", token=token), code=303)
    else:
        try:
            verse = corpus.verse_by_id(int(request.args.get("v", "")))
        except ValueError:
            verse = None
        if verse is None:
            try:
                from journey import daily_verse
                verse = daily_verse()
            except Exception:
                verse = None
    user = current_user()
    if not form["from_name"] and user:
        form["from_name"] = _clean((user["name"] or "").split(" ")[0], NAME_MAX)
    return render_template("presente.html", verse=verse, form=form, error=error, suggestions=suggestions(),
                           message_max=MESSAGE_MAX, name_max=NAME_MAX), (400 if error else 200)


def _card(code):
    row = get_db().execute("SELECT * FROM gift_cards WHERE code=?", (code,)).fetchone()
    return row


def _private(response):
    response.headers["X-Robots-Tag"] = "noindex, nofollow, noarchive"
    return response


@bp.get("/p/<code>")
def show(code):
    row = _card(code)
    if row is None:
        abort(404)
    verse = corpus.verse_by_id(row["verse_id"])
    if verse is None:
        abort(404)
    seen = list(session.get("gifts_seen", []))
    mine = code in session.get("gifts_mine", [])
    if not mine and code not in seen and not _is_bot():
        now = int(time.time())
        write_one("""UPDATE gift_cards SET opens=opens+1, first_opened_at=COALESCE(first_opened_at, ?), last_opened_at=?
                     WHERE code=?""", (now, now, code))
        session["gifts_seen"] = (seen + [code])[-40:]
    page = render_template("presente_cartao.html", card=row, verse=verse,
                           read_url=bible_browser._verse_url(verse["book_code"], verse["chapter"], verse["start_verse"]))
    return _private(make_response(page))


@bp.get("/presente/acompanhar/<token>")
def manage(token):
    row = get_db().execute("SELECT * FROM gift_cards WHERE manage_token=?", (token,)).fetchone()
    if row is None:
        abort(404)
    verse = corpus.verse_by_id(row["verse_id"])
    link = _share_url(row["code"])
    to = row["to_name"]
    text = (f"{to}, " if to else "") + "mandei um versículo pra você: " + link
    page = render_template("presente_pronto.html", card=row, verse=verse, link=link,
                           whatsapp=f"https://wa.me/?text={quote(text)}")
    return _private(make_response(page))
