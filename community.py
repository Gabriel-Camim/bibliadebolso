"""Comunidade cristã: chave geral (desligada por padrão), denúncias e moderação.

Os eventos (events.py) e a rede social usam as mesmas regras: só aparecem ao público quando o dono liga a comunidade em
Admin → Comunidade (o dono enxerga sempre, para testar). Qualquer conta cria evento; o controle é por denúncia, ocultação
e limite de criação por pessoa. A localização do visitante nunca é guardada.
"""
import time

from flask import Blueprint, abort, flash, redirect, render_template, request, url_for

from accounts import _is_owner, admin_required, current_user, login_required
from core import get_db

bp = Blueprint("community", __name__)

_flag = [0.0, False]          # (instante da leitura, ligada) – evita uma ida ao banco a cada página
REPORT_REASONS = {"spam": "Spam ou propaganda", "ofensivo": "Conteúdo ofensivo", "falso": "Informação falsa ou golpe",
                  "perigo": "Local ou pessoa em risco", "outro": "Outro motivo"}


def init_community(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS community_settings (key TEXT PRIMARY KEY, value TEXT NOT NULL DEFAULT '');
        CREATE TABLE IF NOT EXISTS community_reports (
            id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT NOT NULL, target_id INTEGER NOT NULL,
            reporter_id INTEGER NOT NULL, reason TEXT NOT NULL, note TEXT NOT NULL DEFAULT '',
            created INTEGER NOT NULL, resolved INTEGER NOT NULL DEFAULT 0,
            UNIQUE(kind, target_id, reporter_id)
        );
        CREATE INDEX IF NOT EXISTS community_reports_open ON community_reports(resolved, created);
    """)


def _now():
    return int(time.time())


def setting(db, key, default=""):
    row = db.execute("SELECT value FROM community_settings WHERE key=?", (key,)).fetchone()
    return row["value"] if row else default


def enabled(db=None):
    """Chave geral. Guardada por 20 s na memória do processo; salvar no Admin zera o cache."""
    now = time.time()
    if now - _flag[0] < 20:
        return _flag[1]
    value = setting(db or get_db(), "enabled", "0") == "1"
    _flag[0], _flag[1] = now, value
    return value


def visible():
    """Pública quando ligada; o dono vê sempre (homologação)."""
    return enabled() or _is_owner(current_user())


def gate():
    if not visible():
        abort(404)


def report(kind, target_id, reason, note=""):
    """Registra uma denúncia por pessoa e alvo. Devolve False se a pessoa já havia denunciado."""
    user = current_user()
    db = get_db()
    reason = reason if reason in REPORT_REASONS else "outro"
    with db:
        cursor = db.execute("INSERT OR IGNORE INTO community_reports(kind,target_id,reporter_id,reason,note,created) VALUES(?,?,?,?,?,?)",
                            (kind, target_id, user["id"], reason, (note or "").strip()[:300], _now()))
    return cursor.rowcount > 0


def init_app(app):
    app.jinja_env.globals["community_on"] = lambda: visible()


@bp.route("/ademir/comunidade", methods=["GET", "POST"])
@admin_required
def admin():
    db = get_db()
    if request.method == "POST":
        action = request.form.get("action", "settings")
        with db:
            if action == "settings":
                db.execute("INSERT INTO community_settings(key,value) VALUES('enabled',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                           ("1" if request.form.get("enabled") else "0",))
                flash("Configuração salva.")
            elif action == "resolve":
                db.execute("UPDATE community_reports SET resolved=1 WHERE id=?", (request.form.get("id", type=int),))
            elif action == "hide_event":
                db.execute("UPDATE events SET hidden=1 WHERE id=?", (request.form.get("event", type=int),))
                db.execute("UPDATE community_reports SET resolved=1 WHERE kind='event' AND target_id=?", (request.form.get("event", type=int),))
                flash("Evento ocultado.")
            elif action == "hide_mensagem":
                target = request.form.get("target", type=int)
                db.execute("UPDATE dm_messages SET deleted=1, body='', ref=NULL WHERE id=?", (target,))
                db.execute("UPDATE community_reports SET resolved=1 WHERE kind='mensagem' AND target_id=?", (target,))
                flash("Mensagem removida da conversa.")
            elif action in ("hide_post", "hide_comment", "hide_group"):
                kind, table = {"hide_post": ("post", "posts"), "hide_comment": ("comment", "post_comments"), "hide_group": ("grupo", "groups")}[action]
                target = request.form.get("target", type=int)
                db.execute(f"UPDATE {table} SET hidden=1 WHERE id=?", (target,))
                db.execute("UPDATE community_reports SET resolved=1 WHERE kind=? AND target_id=?", (kind, target))
                flash("Ocultado.")
            elif action == "show_event":
                db.execute("UPDATE events SET hidden=0 WHERE id=?", (request.form.get("event", type=int),))
        _flag[0] = 0.0
        return redirect(url_for("community.admin"), code=303)
    reports = db.execute("""SELECT r.*, u.name AS reporter, e.title AS event_title, e.hidden AS event_hidden,
                            CASE r.kind WHEN 'post' THEN (SELECT substr(body,1,140) FROM posts WHERE id=r.target_id)
                                        WHEN 'comment' THEN (SELECT substr(body,1,140) FROM post_comments WHERE id=r.target_id)
                                        WHEN 'grupo' THEN (SELECT name FROM groups WHERE id=r.target_id) END AS snippet
                            FROM community_reports r LEFT JOIN users u ON u.id=r.reporter_id
                            LEFT JOIN events e ON r.kind='event' AND e.id=r.target_id
                            WHERE r.resolved=0 ORDER BY r.created DESC LIMIT 100""").fetchall()
    events = db.execute("""SELECT e.id, e.title, e.starts_at, e.hidden, e.cancelled, u.name AS organizer,
                           (SELECT count(*) FROM event_rsvps WHERE event_id=e.id) AS going
                           FROM events e JOIN users u ON u.id=e.user_id ORDER BY e.created DESC LIMIT 50""").fetchall()
    return render_template("admin_community.html", on=setting(db, "enabled", "0") == "1", reports=reports, events=events,
                           reasons=REPORT_REASONS)
