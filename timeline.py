"""Linha do tempo da comunidade: o que deixa o feed com cara de rede social de verdade.

- Texto com formatação leve (**negrito**, *itálico*, listas com "- " e citações com "> "), guardado como texto puro e
  convertido na hora de mostrar (`rich`): nunca se guarda HTML vindo do navegador.
- @menções (avisam a pessoa) e #temas (página por tema e "temas da semana").
- Repostar e citar outra publicação.
- Enquetes de 2 a 4 opções, com prazo.
- Publicações novas por comunidade (o que chegou desde a última visita) e o sino por comunidade (tudo, destaques, nada).
- Buscas do editor: versículos (por referência ou palavras), pessoas e temas, sem sair da tela.
"""
import re
import time

from flask import abort, flash, jsonify, redirect, render_template, request, url_for
from markupsafe import Markup, escape

import corpus
import friends
import social
from accounts import current_user, login_required
from community import REPORT_REASONS, gate
import core
from core import get_db, query_many

bp = social.bp

NOTIFY = {"tudo": "Tudo", "destaques": "Destaques", "nada": "Nada"}
NOTIFY_HELP = {"tudo": "Cada publicação nova", "destaques": "Só avisos da equipe", "nada": "Sem avisos daqui"}
POLL_DAYS = (1, 3, 7)
MAX_TAGS, MAX_MENTIONS, FANOUT = 8, 10, 500
TAG_RE = re.compile(r"(?<![\w&/])#([A-Za-zÀ-ÖØ-öø-ÿ][0-9A-Za-zÀ-ÖØ-öø-ÿ_]{1,29})")
MENTION_RE = re.compile(r"(?<![\w@/.])@([a-z0-9_]{3,24})(?![\w@])")


def init(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS post_tags (
            post_id INTEGER NOT NULL REFERENCES posts(id) ON DELETE CASCADE, tag TEXT NOT NULL, label TEXT NOT NULL, PRIMARY KEY(post_id, tag)
        );
        CREATE INDEX IF NOT EXISTS post_tags_tag ON post_tags(tag, post_id DESC);
        CREATE TABLE IF NOT EXISTS post_mentions (
            post_id INTEGER NOT NULL REFERENCES posts(id) ON DELETE CASCADE, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            PRIMARY KEY(post_id, user_id)
        );
        CREATE TABLE IF NOT EXISTS post_reposts (
            post_id INTEGER NOT NULL REFERENCES posts(id) ON DELETE CASCADE, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            created INTEGER NOT NULL, PRIMARY KEY(post_id, user_id)
        );
        CREATE INDEX IF NOT EXISTS post_reposts_user ON post_reposts(user_id, created DESC);
        CREATE TABLE IF NOT EXISTS polls (
            post_id INTEGER PRIMARY KEY REFERENCES posts(id) ON DELETE CASCADE, ends_at INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS poll_options (
            id INTEGER PRIMARY KEY AUTOINCREMENT, post_id INTEGER NOT NULL REFERENCES posts(id) ON DELETE CASCADE, pos INTEGER NOT NULL, text TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS poll_options_post ON poll_options(post_id, pos);
        CREATE TABLE IF NOT EXISTS poll_votes (
            post_id INTEGER NOT NULL REFERENCES posts(id) ON DELETE CASCADE, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            option_id INTEGER NOT NULL REFERENCES poll_options(id) ON DELETE CASCADE, created INTEGER NOT NULL, PRIMARY KEY(post_id, user_id)
        );
    """)
    have = {r["name"] for r in db.execute("PRAGMA table_info(posts)")}
    if "quote_id" not in have:
        db.execute("ALTER TABLE posts ADD COLUMN quote_id INTEGER")
    have = {r["name"] for r in db.execute("PRAGMA table_info(group_members)")}
    if "last_seen" not in have:
        db.execute("ALTER TABLE group_members ADD COLUMN last_seen INTEGER NOT NULL DEFAULT 0")
    if "notify" not in have:      # quem já era membro começa em "destaques": avisos da equipe, sem enxurrada
        db.execute("ALTER TABLE group_members ADD COLUMN notify TEXT NOT NULL DEFAULT 'destaques'")


def _now():
    return int(time.time())


def fold(text):
    return corpus._fold(text or "").strip()


# ───────── texto com formatação leve
def _inline(text, handles):
    text = re.sub(r"\*\*(?!\s)(.+?)(?<!\s)\*\*", r"<strong>\1</strong>", text)
    text = re.sub(r"(?<![\*\w])\*(?![\s\*])(.+?)(?<![\s\*])\*(?![\*\w])", r"<em>\1</em>", text)

    def mention(m):
        if m.group(1) not in handles:
            return m.group(0)
        return f'<a class="sp-tok" href="{url_for("social.profile", handle=m.group(1))}">@{m.group(1)}</a>'

    def tag(m):
        return f'<a class="sp-tok" href="{url_for("social.tag_page", tag=fold(m.group(1)))}">#{m.group(1)}</a>'
    return TAG_RE.sub(tag, MENTION_RE.sub(mention, text))


def rich(body):
    """Texto da publicação em HTML seguro. Tudo é escapado antes; só as marcas conhecidas viram etiquetas."""
    body = body or ""
    handles = set()
    found = set(MENTION_RE.findall(body))
    if found:
        marks = ",".join("?" * len(found))
        handles = {r["handle"] for r in get_db().execute(f"SELECT handle FROM user_profiles WHERE handle IN ({marks})", tuple(found))}
    out, para, mode, items = [], [], None, []

    def flush():
        nonlocal para, mode, items
        if para:
            out.append("<p>" + "<br>".join(para) + "</p>")
        if items:
            out.append("<ul>" + "".join(f"<li>{x}</li>" for x in items) + "</ul>" if mode == "ul"
                       else "<blockquote>" + "<br>".join(items) + "</blockquote>")
        para, mode, items = [], None, []
    for raw in body.split("\n"):
        line = raw.rstrip()
        kind = "ul" if re.match(r"^\s*[-•]\s+\S", line) else "quote" if re.match(r"^\s*>\s?\S", line) else None
        if kind:
            if mode != kind:
                flush()
                mode = kind
            content = re.sub(r"^\s*(?:[-•]\s+|>\s?)", "", line)
            items.append(_inline(str(escape(content)), handles))
        elif not line.strip():
            flush()
        else:
            if mode:
                flush()
            para.append(_inline(str(escape(line)), handles))
    flush()
    return Markup("".join(out))


def plain(body, limit=140):
    """Texto sem as marcas, para prévias de uma linha."""
    text = re.sub(r"\*\*?|^\s*(?:[-•]|>)\s+", "", body or "", flags=re.M)
    text = re.sub(r"\s+", " ", text).strip()
    return text if len(text) <= limit else text[:limit - 1].rstrip() + "…"


# ───────── depois de publicar
def _can_see(db, post_id, user_id):
    return bool(db.execute("SELECT 1 FROM posts p WHERE p.id=? AND " + friends.VISIBLE_SQL, (post_id, *((user_id,) * 7))).fetchone())


def after_publish(db, post_id, user, body, form, group, waiting=False):
    """Temas, menções, citação, enquete e avisos da comunidade. Roda dentro da transação da publicação."""
    seen = {}
    for label in TAG_RE.findall(body):
        seen.setdefault(fold(label), label)
    for tag, label in list(seen.items())[:MAX_TAGS]:
        db.execute("INSERT OR IGNORE INTO post_tags(post_id,tag,label) VALUES(?,?,?)", (post_id, tag, label))
    quote = form.get("quote", type=int)
    if quote:
        target = db.execute("SELECT p.id, p.user_id FROM posts p LEFT JOIN groups g ON g.id=p.group_id WHERE p.id=? AND p.hidden=0 AND (p.group_id IS NULL OR g.hidden=0) AND "
                            + friends.VISIBLE_SQL, (quote, *friends.visible_args(user))).fetchone()
        if target:
            db.execute("UPDATE posts SET quote_id=? WHERE id=?", (target["id"], post_id))
            if not waiting:
                friends.notify(db, target["user_id"], "citacao", user["id"], post_id)
    options = [social._text(x, 60) for x in form.getlist("poll_option")]
    options = [x for x in options if x][:4]
    if len(options) >= 2:
        days = form.get("poll_days", type=int)
        days = days if days in POLL_DAYS else 3
        db.execute("INSERT INTO polls(post_id,ends_at) VALUES(?,?)", (post_id, _now() + days * 86400))
        for pos, text in enumerate(options):
            db.execute("INSERT INTO poll_options(post_id,pos,text) VALUES(?,?,?)", (post_id, pos, text))
    if waiting:
        return
    handles = list(dict.fromkeys(MENTION_RE.findall(body)))[:MAX_MENTIONS]
    if handles:
        marks = ",".join("?" * len(handles))
        for r in db.execute(f"SELECT user_id FROM user_profiles WHERE handle IN ({marks})", handles).fetchall():
            if r["user_id"] != user["id"] and _can_see(db, post_id, r["user_id"]):
                db.execute("INSERT OR IGNORE INTO post_mentions(post_id,user_id) VALUES(?,?)", (post_id, r["user_id"]))
                friends.notify(db, r["user_id"], "mencao", user["id"], post_id)
    if group:
        notify_group(db, group, user, post_id)


def notify_group(db, group, user, post_id):
    """Sino da comunidade: 'tudo' recebe cada publicação; 'destaques' só o que a equipe publica."""
    import staff as team
    staff = team.can(db, group["id"], user, "publicar")       # 'destaques' recebe o que a equipe que publica escreve
    levels = ("tudo", "destaques") if staff else ("tudo",)
    marks = ",".join("?" * len(levels))
    rows = db.execute(f"SELECT user_id FROM group_members WHERE group_id=? AND user_id!=? AND notify IN ({marks}) LIMIT ?",
                      (group["id"], user["id"], *levels, FANOUT)).fetchall()
    for r in rows:
        friends.notify(db, r["user_id"], "grupo_post", user["id"], group["id"])
        friends._unread_cache.pop(r["user_id"], None)


# ───────── enfeites de cada publicação (citação, enquete, repost)
def decorate(db, user, rows, quotes=True):
    if not rows:
        return rows
    me = user["id"] if user else 0
    ids = [r["id"] for r in rows]
    marks = ",".join("?" * len(ids))
    # Reposts, enquetes, opções e votos viajam juntos ao banco remoto (uma ida em vez de até seis).
    reads = [(f"SELECT post_id, count(*) AS n FROM post_reposts WHERE post_id IN ({marks}) GROUP BY post_id", ids),
             (f"SELECT * FROM polls WHERE post_id IN ({marks})", ids),
             (f"""SELECT o.id, o.post_id, o.text, (SELECT count(*) FROM poll_votes v WHERE v.option_id=o.id) AS votes
                  FROM poll_options o WHERE o.post_id IN ({marks}) ORDER BY o.pos""", ids)]
    if me:
        reads += [(f"SELECT post_id FROM post_reposts WHERE user_id=? AND post_id IN ({marks})", (me, *ids)),
                  (f"""SELECT rp.post_id, COALESCE(NULLIF(pr.display_name,''), u.name) AS name FROM post_reposts rp JOIN users u ON u.id=rp.user_id
                       LEFT JOIN user_profiles pr ON pr.user_id=rp.user_id
                       WHERE rp.post_id IN ({marks}) AND rp.user_id IN (SELECT f FROM friend_edges WHERE u=?) ORDER BY rp.created DESC""", (*ids, me)),
                  (f"SELECT post_id, option_id FROM poll_votes WHERE user_id=? AND post_id IN ({marks})", (me, *ids))]
    got = query_many(db, reads)
    reposts = {r["post_id"]: r["n"] for r in got[0]}
    mine = {r["post_id"] for r in got[3]} if me else set()
    by = {}
    if me:
        for r in got[4]:
            by.setdefault(r["post_id"], r["name"])
    polls = {r["post_id"]: {"ends_at": r["ends_at"], "options": [], "total": 0, "voted": None} for r in got[1]}
    if polls:
        for r in got[2]:
            if r["post_id"] in polls:
                polls[r["post_id"]]["options"].append(dict(r))
                polls[r["post_id"]]["total"] += r["votes"]
        if me:
            for r in got[5]:
                if r["post_id"] in polls:
                    polls[r["post_id"]]["voted"] = r["option_id"]
        now = _now()
        for poll in polls.values():
            poll["closed"] = poll["ends_at"] <= now
            poll["open_results"] = poll["closed"] or poll["voted"] is not None
            for o in poll["options"]:
                o["pct"] = round(100 * o["votes"] / poll["total"]) if poll["total"] else 0
            left = poll["ends_at"] - now
            poll["left"] = "encerrada" if left <= 0 else ("termina em %d dia%s" % (left // 86400 + (1 if left % 86400 else 0), "" if left <= 86400 else "s")
                                                         if left > 3600 * 20 else "termina em %d h" % max(1, left // 3600))
    quoted = {}
    wanted = [r["quote_id"] for r in rows if r.get("quote_id")]
    if quotes and wanted:
        qm = ",".join("?" * len(wanted))
        found, _ = social._posts(db, user, f"p.id IN ({qm})", wanted, limit=len(wanted), quotes=False)
        quoted = {q["id"]: q for q in found}
    for r in rows:
        r["reposts"] = reposts.get(r["id"], 0)
        r["reposted"] = r["id"] in mine
        r["reposted_by"] = by.get(r["id"])
        r["poll"] = polls.get(r["id"])
        r["quote"] = quoted.get(r.get("quote_id")) if r.get("quote_id") else None
        r["quote_gone"] = bool(r.get("quote_id")) and quotes and r["quote"] is None
    return rows


# ───────── rotas: repostar, votar, temas, buscas do editor
@bp.post("/comunidade/p/<int:post_id>/repostar")
@login_required
def repost(post_id):
    gate()
    db = get_db()
    user = current_user()
    if user["disabled"]:
        abort(403)
    post = social._visible_post(db, post_id, user)
    have = db.execute("SELECT 1 FROM post_reposts WHERE post_id=? AND user_id=?", (post_id, user["id"])).fetchone()
    with db:
        if have:
            db.execute("DELETE FROM post_reposts WHERE post_id=? AND user_id=?", (post_id, user["id"]))
        else:
            db.execute("INSERT OR IGNORE INTO post_reposts(post_id,user_id,created) VALUES(?,?,?)", (post_id, user["id"], _now()))
            if not db.execute("SELECT 1 FROM notifications WHERE user_id=? AND actor_id=? AND ref=? AND kind='repost'", (post["user_id"], user["id"], post_id)).fetchone():
                friends.notify(db, post["user_id"], "repost", user["id"], post_id)
    n = db.execute("SELECT count(*) AS n FROM post_reposts WHERE post_id=?", (post_id,)).fetchone()["n"]
    return social._json_or_back({"reposted": not have, "count": n}, social._safe_back(url_for("social.post_page", post_id=post_id)))


@bp.post("/comunidade/p/<int:post_id>/votar")
@login_required
def vote(post_id):
    gate()
    db = get_db()
    user = current_user()
    social._visible_post(db, post_id, user)
    poll = db.execute("SELECT * FROM polls WHERE post_id=?", (post_id,)).fetchone()
    option = db.execute("SELECT id FROM poll_options WHERE id=? AND post_id=?", (request.form.get("opcao", type=int), post_id)).fetchone()
    if poll is None or option is None:
        abort(404)
    if poll["ends_at"] > _now():
        with db:
            db.execute("INSERT OR IGNORE INTO poll_votes(post_id,user_id,option_id,created) VALUES(?,?,?,?)", (post_id, user["id"], option["id"], _now()))
    rows = decorate(db, user, [{"id": post_id}], quotes=False)
    p = rows[0]["poll"]
    return social._json_or_back({"voted": p["voted"], "total": p["total"], "options": [{"id": o["id"], "pct": o["pct"], "votes": o["votes"]} for o in p["options"]]},
                                social._safe_back(url_for("social.post_page", post_id=post_id)))


@bp.get("/comunidade/tema/<tag>")
def tag_page(tag):
    gate()
    db = get_db()
    user = current_user()
    key = fold(tag)[:30]
    label = db.execute("SELECT label FROM post_tags WHERE tag=? ORDER BY post_id DESC LIMIT 1", (key,)).fetchone()
    before = request.args.get("antes", type=int)
    listing = social._listing()
    posts, more = social._posts(db, user, "p.id IN (SELECT post_id FROM post_tags WHERE tag=?)", (key,), before, listing=listing)
    ctx = social._compose_context(db, user) if user else {"groups": []}
    return render_template("social_feed.html", posts=posts, pinned=[], more=more, tab="tema", tema=(label["label"] if label else tag), tema_key=key, listing=listing,
                           verse=None, quote=None, reasons=REPORT_REASONS, section="feed", video_embed=social.video_embed, people=[], prayers=None, **ctx)


def trending(db, limit=5, days=7):
    """Temas mais usados na semana, contando só o que qualquer pessoa pode ver."""
    return db.execute("""SELECT t.tag, max(t.label) AS label, count(*) AS n FROM post_tags t JOIN posts p ON p.id=t.post_id LEFT JOIN groups g ON g.id=p.group_id
                         WHERE p.hidden=0 AND p.created>? AND ((p.group_id IS NULL AND p.audience='publico') OR (g.privacy='publica' AND g.hidden=0))
                         GROUP BY t.tag ORDER BY n DESC, max(p.id) DESC LIMIT ?""", (_now() - days * 86400, limit)).fetchall()


@bp.get("/comunidade/sugerir.json")
@login_required
def suggest():
    """Autocompletar do editor: ?q=@an devolve pessoas, ?q=#gra devolve temas."""
    gate()
    db = get_db()
    user = current_user()
    q = (request.args.get("q") or "")[:32]
    sign, term = q[:1], fold(q[1:])
    if sign == "#":
        rows = db.execute("""SELECT t.tag, max(t.label) AS label, count(*) AS n FROM post_tags t JOIN posts p ON p.id=t.post_id LEFT JOIN groups g ON g.id=p.group_id
                             WHERE t.tag LIKE ? AND p.hidden=0 AND ((p.group_id IS NULL AND p.audience='publico') OR (g.privacy='publica' AND g.hidden=0))
                             GROUP BY t.tag ORDER BY n DESC LIMIT 6""", (term.replace("%", "") + "%",)).fetchall()
        return jsonify(items=[{"value": r["label"], "note": f"{r['n']} publicaç{'ão' if r['n'] == 1 else 'ões'}"} for r in rows])
    if sign != "@":
        return jsonify(items=[])
    like = "%" + term.replace("%", "").replace("_", r"\_") + "%"
    rows = db.execute(f"""{friends._PERSON} AND pr.handle IS NOT NULL AND pr.handle!='' AND u.id!=?
                          AND (pr.handle LIKE ? ESCAPE '\\' OR lower(COALESCE(NULLIF(pr.display_name,''), u.name)) LIKE ? ESCAPE '\\')
                          AND (pr.visibility!='privado' OR u.id IN (SELECT f FROM friend_edges WHERE u=?))
                          AND NOT EXISTS (SELECT 1 FROM user_blocks k WHERE (k.blocker_id=? AND k.blocked_id=u.id) OR (k.blocker_id=u.id AND k.blocked_id=?))
                          ORDER BY (u.id IN (SELECT f FROM friend_edges WHERE u=?)) DESC, name LIMIT 6""",
                      (user["id"], like, "%" + (q[1:].lower().replace("%", "")) + "%", user["id"], user["id"], user["id"], user["id"])).fetchall()
    return jsonify(items=[{"value": r["handle"], "name": r["name"], "id": r["id"],
                           "photo": url_for("social.photo", user_id=r["id"], v=r["av"]) if r["av"] else ""} for r in rows])


@bp.get("/comunidade/versiculos.json")
@login_required
def verses():
    """Busca de versículo do editor, por referência (João 3:16, Salmos 23:1-4) ou por palavras."""
    gate()
    q = social._text(request.args.get("q"), 80)
    return jsonify(items=find_verses(q) if len(q) >= 2 else [])


def find_verses(q, limit=6):
    """Referência exata primeiro. Por palavras, a busca do acervo traz 30 candidatos e aqui sobem os que têm a frase
    inteira, depois os que têm todas as palavras (sem isso, "não andem ansiosos" trazia vizinhos antes de Filipenses 4:6)."""
    import notebook
    try:
        book, chapter, start, end = notebook.parse_reference(q)
        return [{"id": v["id"], "ref": f"{corpus.BOOKS[book]} {chapter}:{v['verse']}", "text": v["text"]}
                for v in notebook.verses(book, chapter, start, min(end, start + limit - 1))]
    except ValueError:
        pass
    phrase = fold(q)
    words = [w for w in re.findall(r"\w+", phrase) if len(w) > 2] or phrase.split()

    def score(item):
        text = fold(item[1]["text"])
        hits = sum(1 for w in words if w in text)
        return (-(phrase in text), -(hits == len(words)), -hits, item[0])
    found = sorted(enumerate(corpus.search_passages(q, limit=30)), key=score)
    return [{"id": v["id"], "ref": v["reference"], "text": v["text"]} for _, v in found[:limit]]


# ───────── comunidades: o que há de novo e o sino
def mark_seen(db, group_id, user):
    if user:
        core.defer_write("UPDATE group_members SET last_seen=? WHERE group_id=? AND user_id=?", (_now(), group_id, user["id"]))


@bp.post("/comunidade/g/<slug>/avisos")
@login_required
def group_notify(slug):
    gate()
    db = get_db()
    user = current_user()
    g = social._group(db, slug)
    level = request.form.get("nivel")
    if level not in NOTIFY or social._member(db, g["id"], user) is None:
        abort(400)
    with db:
        db.execute("UPDATE group_members SET notify=? WHERE group_id=? AND user_id=?", (level, g["id"], user["id"]))
    if not (request.headers.get("Accept", "").startswith("application/json")):
        flash(f"Avisos de {g['name']}: {NOTIFY[level].lower()}.")
    return social._json_or_back({"level": level, "label": NOTIFY[level]}, social._safe_back(url_for("social.group", slug=slug)))


def places(db, user, limit=40):
    """Comunidades e páginas da pessoa, com o que importa de cada uma: novas desde a última visita, última publicação,
    próximo evento, pendências da equipe e o nível do sino. As que têm novidade vêm primeiro."""
    if not user:
        return []
    now = _now()
    rows = [dict(r) for r in db.execute("""
        SELECT g.id, g.name, g.slug, g.kind, g.privacy, g.about, m.role, m.notify, m.last_seen, d.icon_media, d.city,
               (SELECT count(*) FROM group_members x WHERE x.group_id=g.id) AS members,
               (SELECT count(*) FROM posts p WHERE p.group_id=g.id AND p.hidden=0 AND p.user_id!=m.user_id AND p.created>max(m.last_seen, m.created)) AS unread,
               (SELECT count(*) FROM group_requests q WHERE q.group_id=g.id) AS requests,
               (SELECT count(*) FROM posts p WHERE p.group_id=g.id AND p.hidden=2) AS waiting,
               EXISTS (SELECT 1 FROM church_profiles c WHERE c.group_id=g.id) AS church
        FROM group_members m JOIN groups g ON g.id=m.group_id LEFT JOIN group_details d ON d.group_id=g.id
        WHERE m.user_id=? AND g.hidden=0 ORDER BY unread DESC, g.name LIMIT ?""", (user["id"], limit))]
    # Última publicação e próximo evento de todas as comunidades numa só viagem ao banco (eram duas por comunidade).
    statements = []
    for r in rows:
        statements.append(("""SELECT p.body, p.created, p.kind, p.as_page, COALESCE(NULLIF(pr.display_name,''), u.name) AS name FROM posts p JOIN users u ON u.id=p.user_id
                             LEFT JOIN user_profiles pr ON pr.user_id=p.user_id WHERE p.group_id=? AND p.hidden=0 ORDER BY p.id DESC LIMIT 1""", (r["id"],)))
        statements.append(("""SELECT id, title, starts_at, online, place FROM events WHERE group_id=? AND hidden=0 AND cancelled=0 AND starts_at>?
                                   ORDER BY starts_at LIMIT 1""", (r["id"], now - 3600)))
    answers = [cursor.fetchone() for cursor in query_many(db, statements)] if statements else []
    import staff
    team = staff.perms_map(db, user)
    for index, r in enumerate(rows):
        last, r["event"] = answers[2 * index], answers[2 * index + 1]
        r["last"] = {"who": "" if last["as_page"] else last["name"].split(" ")[0], "text": plain(last["body"], 110) or ("Pedido de oração" if last["kind"] == "oracao" else "Publicação"),
                     "created": last["created"]} if last else None
        mine = team.get(r["id"], frozenset())
        r["staff"] = bool(mine)
        # cada contagem só aparece para quem pode resolver: pedidos (membros), publicações esperando (moderar)
        r["requests"] = r["requests"] if "membros" in mine else 0
        r["waiting"] = r["waiting"] if "moderar" in mine else 0
        r["todo"] = r["requests"] + r["waiting"]
    return rows


def week(db, user, days=7):
    """Os próximos sete dias com os eventos das comunidades e páginas da pessoa."""
    from datetime import datetime, timedelta
    from events import BRT
    today = datetime.now(BRT).replace(hour=0, minute=0, second=0, microsecond=0)
    out = [{"date": today + timedelta(days=i), "events": []} for i in range(days)]
    if user:
        rows = db.execute("""SELECT e.id, e.title, e.starts_at, e.online, g.name AS group_name FROM events e JOIN groups g ON g.id=e.group_id
                             WHERE e.hidden=0 AND e.cancelled=0 AND e.starts_at>=? AND e.starts_at<? AND g.hidden=0
                             AND e.group_id IN (SELECT group_id FROM group_members WHERE user_id=?) ORDER BY e.starts_at""",
                          (int(today.timestamp()), int((today + timedelta(days=days)).timestamp()), user["id"])).fetchall()
        for e in rows:
            when = datetime.fromtimestamp(e["starts_at"], BRT)
            out[(when.date() - today.date()).days]["events"].append(dict(e, hour=when.strftime("%Hh%M").replace("h00", "h")))
    names = ("seg", "ter", "qua", "qui", "sex", "sáb", "dom")
    for i, d in enumerate(out):
        d["label"] = "hoje" if i == 0 else names[d["date"].weekday()]
        d["day"] = d["date"].day
    return out


def open_prayers(db, user, limit=3):
    """Pedidos de oração abertos que a pessoa pode ver e pelos quais ainda não orou."""
    if not user:
        return {"count": 0, "items": []}
    where = "p.kind='oracao' AND p.answered_at IS NULL AND p.user_id!=? AND p.created>? AND NOT EXISTS (SELECT 1 FROM post_likes l WHERE l.post_id=p.id AND l.user_id=?)"
    args = (user["id"], _now() - 30 * 86400, user["id"])
    n = db.execute("SELECT count(*) FROM posts p LEFT JOIN groups g ON g.id=p.group_id WHERE p.hidden=0 AND (p.group_id IS NULL OR g.hidden=0) AND "
                   + friends.VISIBLE_SQL + " AND " + where, (*friends.visible_args(user), *args)).fetchone()[0]
    items = []
    if n:
        rows, _ = social._posts(db, user, where, args, limit=limit, quotes=False)
        items = [{"id": p["id"], "who": p["user_name"].split(" ")[0], "text": plain(p["body"], 90)} for p in rows]
    return {"count": n, "items": items}


def init_app(app):
    app.jinja_env.filters["rich"] = rich
    app.jinja_env.filters["plain"] = plain
    app.jinja_env.globals["community_places"] = lambda: places(get_db(), current_user(), limit=6)
    app.jinja_env.globals["community_trending"] = lambda: trending(get_db())
    app.jinja_env.globals["NOTIFY_LEVELS"] = NOTIFY
    app.jinja_env.globals["NOTIFY_HELP"] = NOTIFY_HELP
    friends.KIND_TEXT.update({"mencao": "mencionou você numa publicação", "citacao": "citou a sua publicação", "repost": "repostou a sua publicação",
                              "grupo_post": "publicou em"})
