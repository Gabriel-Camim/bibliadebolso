"""Comunidade cristã: chave geral (desligada por padrão), denúncias e moderação.

Os eventos (events.py) e a rede social usam as mesmas regras: só aparecem ao público quando o dono liga a comunidade em
Admin → Comunidade (o dono enxerga sempre, para testar). Qualquer conta cria evento; o controle é por denúncia, ocultação
e limite de criação por pessoa. A localização do visitante nunca é guardada.

Beta fechado: com a comunidade ainda fechada ao público, o dono liga o beta e só quem entrou por um convite
(/comunidade/beta/<código>) ou foi adicionado no painel enxerga a comunidade. Participantes do beta mandam opiniões
pelo botão "Opinião do beta", que chegam ao painel.
"""
import secrets
import time

from flask import Blueprint, abort, flash, redirect, render_template, request, url_for

from accounts import _is_owner, admin_required, current_user, login_required
from core import get_db
import official

bp = Blueprint("community", __name__)

_flag = [0.0, False]          # (instante da leitura, ligada) – evita uma ida ao banco a cada página
REPORT_REASONS = {"spam": "Spam ou propaganda", "ofensivo": "Conteúdo ofensivo", "nudez": "Nudez ou conteúdo sexual",
                  "violencia": "Violência ou ameaça", "falso": "Informação falsa ou golpe",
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
        CREATE TABLE IF NOT EXISTS community_beta (
            user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE, created INTEGER NOT NULL, via TEXT NOT NULL DEFAULT ''
        );
        CREATE TABLE IF NOT EXISTS community_beta_invites (
            code TEXT PRIMARY KEY, note TEXT NOT NULL DEFAULT '', max_uses INTEGER NOT NULL DEFAULT 20,
            uses INTEGER NOT NULL DEFAULT 0, created INTEGER NOT NULL, revoked INTEGER NOT NULL DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS community_feedback (
            id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
            page TEXT NOT NULL DEFAULT '', body TEXT NOT NULL, created INTEGER NOT NULL, done INTEGER NOT NULL DEFAULT 0
        );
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


_beta = [0.0, False]


def beta_on(db=None):
    """Beta fechado ligado (só vale enquanto a comunidade não está aberta ao público)."""
    now = time.time()
    if now - _beta[0] < 20:
        return _beta[1]
    value = setting(db or get_db(), "beta", "0") == "1"
    _beta[0], _beta[1] = now, value
    return value


def in_beta(user):
    return bool(user and user.get("community_beta"))


def visible():
    """Pública quando ligada; no beta fechado, só para convidados; o dono vê sempre (homologação)."""
    if enabled():
        return True
    user = current_user()
    return _is_owner(user) or (in_beta(user) and beta_on())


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
        if cursor.rowcount > 0:
            import moderation
            moderation.after_report(db, kind, target_id)
    return cursor.rowcount > 0


def init_app(app):
    app.jinja_env.globals["community_on"] = lambda: visible()
    app.jinja_env.globals["event_indexable"] = event_indexable
    app.jinja_env.globals["event_ld"] = event_ld
    app.jinja_env.globals["community_beta_mode"] = lambda: (not enabled()) and in_beta(current_user()) and beta_on()


@bp.route("/ademir/comunidade", methods=["GET", "POST"])
@admin_required
def admin():
    db = get_db()
    import moderation
    if request.method == "POST":
        action = request.form.get("action", "settings")
        with db:
            done = moderation.admin_action(db, action, request.form, current_user())
            if done:
                flash(done)
            elif action == "settings":
                db.execute("INSERT INTO community_settings(key,value) VALUES('enabled',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                           ("1" if request.form.get("enabled") else "0",))
                db.execute("INSERT INTO community_settings(key,value) VALUES('beta',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                           ("1" if request.form.get("beta") else "0",))
                flash("Configuração salva.")
            elif action == "oficial_criar":
                official.ensure(db)
                flash("Conta @bibliadebolso pronta. As boas-vindas foram publicadas e fixadas no feed.")
            elif action == "oficial_auto":
                official.set_auto(db, bool(request.form.get("auto")))
                flash("Uma dica por dia ligada." if request.form.get("auto") else "Dica diária desligada. Você ainda pode publicar cada uma pelo botão.")
            elif action == "oficial_publicar":
                key = request.form.get("key", "")
                if official.account_id(db) and key in official.BY_KEY and key not in official.published(db):
                    official.publish(db, key)
                    flash("Dica publicada como @bibliadebolso.")
            elif action == "beta_invite":
                code = secrets.token_urlsafe(9)
                uses = max(1, min(request.form.get("max_uses", 20, type=int) or 20, 500))
                db.execute("INSERT INTO community_beta_invites(code,note,max_uses,created) VALUES(?,?,?,?)",
                           (code, (request.form.get("note") or "").strip()[:80], uses, _now()))
                flash("Convite criado. Copie o link na lista abaixo.")
            elif action == "beta_revoke":
                db.execute("UPDATE community_beta_invites SET revoked=1 WHERE code=?", (request.form.get("code", ""),))
                flash("Convite desativado. Quem já entrou continua no beta.")
            elif action == "beta_add":
                email = (request.form.get("email") or "").strip().lower()
                row = db.execute("SELECT id FROM users WHERE lower(email)=?", (email,)).fetchone()
                if row is None:
                    flash("Nenhuma conta com esse e-mail. Mande um link de convite.")
                else:
                    db.execute("INSERT OR IGNORE INTO community_beta(user_id,created,via) VALUES(?,?,'painel')", (row["id"], _now()))
                    from accounts import forget_user
                    forget_user(row["id"])
                    flash("Pessoa adicionada ao beta.")
            elif action == "beta_remove":
                uid = request.form.get("user", type=int)
                db.execute("DELETE FROM community_beta WHERE user_id=?", (uid,))
                from accounts import forget_user
                forget_user(uid)
                flash("Pessoa tirada do beta.")
            elif action == "feedback_done":
                db.execute("UPDATE community_feedback SET done=1 WHERE id=?", (request.form.get("id", type=int),))
            elif action == "resolve":
                db.execute("UPDATE community_reports SET resolved=1 WHERE id=?", (request.form.get("id", type=int),))
            elif action == "hide_event":
                db.execute("UPDATE events SET hidden=1 WHERE id=?", (request.form.get("event", type=int),))
                moderation.close(db, "event", request.form.get("event", type=int), True)
                flash("Evento ocultado.")
            elif action == "hide_mensagem":
                target = request.form.get("target", type=int)
                db.execute("UPDATE dm_messages SET deleted=1, body='', ref=NULL WHERE id=?", (target,))
                moderation.close(db, "mensagem", target, True)
                flash("Mensagem removida da conversa.")
            elif action in ("hide_post", "hide_comment", "hide_group"):
                kind, table = {"hide_post": ("post", "posts"), "hide_comment": ("comment", "post_comments"), "hide_group": ("grupo", "groups")}[action]
                target = request.form.get("target", type=int)
                db.execute(f"UPDATE {table} SET hidden=1 WHERE id=?", (target,))
                moderation.close(db, kind, target, True)
                flash("Ocultado.")
            elif action == "show_event":
                db.execute("UPDATE events SET hidden=0 WHERE id=?", (request.form.get("event", type=int),))
        _flag[0] = _beta[0] = 0.0
        return redirect(url_for("community.admin"), code=303)
    reports = moderation.admin_reports(db)
    events = db.execute("""SELECT e.id, e.title, e.starts_at, e.hidden, e.cancelled, u.name AS organizer,
                           (SELECT count(*) FROM event_rsvps WHERE event_id=e.id) AS going
                           FROM events e JOIN users u ON u.id=e.user_id ORDER BY e.created DESC LIMIT 50""").fetchall()
    return render_template("admin_community.html", on=setting(db, "enabled", "0") == "1", reports=reports, events=events,
                           reasons=_admin_reasons(), bans=moderation.bans(db), ban_days=moderation.BAN_DAYS,
                           beta=setting(db, "beta", "0") == "1", **beta_panel(db), **official.panel(db))


def _admin_reasons():
    """Os motivos para a fila do dono do site, com os do arquivo de comprovante (fund_proofs) que a comunidade não tem."""
    import fund_moderation
    import fund_proofs
    return {**dict(fund_moderation.REASONS), **fund_proofs.REPORT_REASONS, **REPORT_REASONS}


def beta_panel(db):
    invites = db.execute("SELECT * FROM community_beta_invites WHERE revoked=0 ORDER BY created DESC LIMIT 30").fetchall()
    testers = db.execute("""SELECT b.user_id, b.created, b.via, COALESCE(NULLIF(pr.display_name,''), u.name) AS name, u.email
                            FROM community_beta b JOIN users u ON u.id=b.user_id LEFT JOIN user_profiles pr ON pr.user_id=b.user_id
                            ORDER BY b.created DESC LIMIT 200""").fetchall()
    feedback = db.execute("""SELECT f.*, COALESCE(NULLIF(pr.display_name,''), u.name) AS name FROM community_feedback f
                             LEFT JOIN users u ON u.id=f.user_id LEFT JOIN user_profiles pr ON pr.user_id=f.user_id
                             WHERE f.done=0 ORDER BY f.id DESC LIMIT 100""").fetchall()
    return {"invites": invites, "testers": testers, "feedback": feedback}


@bp.route("/comunidade/beta/<code>", methods=["GET", "POST"])
def beta_join(code):
    """Link de convite do beta fechado. Quem já tem conta entra no beta com um toque; quem não tem cria a conta antes."""
    db = get_db()
    invite = db.execute("SELECT * FROM community_beta_invites WHERE code=? AND revoked=0", (code,)).fetchone()
    user = current_user()
    usable = invite is not None and invite["uses"] < invite["max_uses"]
    if request.method == "POST" and user and usable:
        with db:
            cursor = db.execute("INSERT OR IGNORE INTO community_beta(user_id,created,via) VALUES(?,?,?)", (user["id"], _now(), "convite"))
            if cursor.rowcount:
                db.execute("UPDATE community_beta_invites SET uses=uses+1 WHERE code=?", (code,))
        from accounts import forget_user
        forget_user(user["id"])
        flash("Bem-vindo ao beta da comunidade! Conte o que achar pelo botão “Opinião do beta”.")
        return redirect(url_for("social.feed"), code=303)
    return render_template("community_beta.html", invite=invite, usable=usable, already=in_beta(user), open=enabled(),
                           beta=beta_on(db)), (200 if invite else 404)


@bp.post("/comunidade/opiniao")
@login_required
def feedback():
    """Opinião de quem está no beta (ou de qualquer pessoa da comunidade aberta). Vai para o painel do dono."""
    if not visible():
        abort(404)
    body = (request.form.get("body") or "").strip()[:2000]
    page = (request.form.get("page") or "").strip()[:200]
    if not page.startswith("/"):
        page = ""
    if body:
        db = get_db()
        recent = db.execute("SELECT count(*) FROM community_feedback WHERE user_id=? AND created>?", (current_user()["id"], _now() - 3600)).fetchone()[0]
        if recent >= 10:
            flash("Recebemos muitas opiniões suas nesta hora. Tente de novo mais tarde.")
        else:
            with db:
                db.execute("INSERT INTO community_feedback(user_id,page,body,created) VALUES(?,?,?,?)", (current_user()["id"], page, body, _now()))
            flash("Obrigado! Sua opinião chegou à equipe.")
    back = page or url_for("social.feed")
    return redirect(back, code=303)


# ───────── busca do Google: só eventos públicos entram; perfis, grupos, publicações e mensagens nunca
def event_indexable(event):
    return bool(event and enabled() and not event["hidden"] and not event["cancelled"])


@bp.after_app_request
def _robots(response):
    blueprint = request.blueprint
    if blueprint in ("social", "friends", "community"):
        response.headers.setdefault("X-Robots-Tag", "noindex, nofollow")
    elif blueprint == "events":
        ok = request.endpoint == "events.index" and enabled() and not request.args
        if request.endpoint == "events.detail" and response.status_code == 200:
            row = get_db().execute("SELECT hidden, cancelled FROM events WHERE id=?", (request.view_args.get("event_id"),)).fetchone()
            ok = event_indexable(row)
        if not ok:
            response.headers.setdefault("X-Robots-Tag", "noindex")
    return response


def sitemap_paths(db):
    """Endereços da comunidade que entram no sitemap: a lista de eventos e os eventos públicos que ainda vão acontecer."""
    if setting(db, "enabled", "0") != "1":
        return []
    rows = db.execute("SELECT id FROM events WHERE hidden=0 AND cancelled=0 AND starts_at>? ORDER BY starts_at LIMIT 2000", (_now(),)).fetchall()
    return [url_for("events.index")] + [url_for("events.detail", event_id=r["id"]) for r in rows]


def event_ld(e):
    """Dados estruturados (schema.org/Event) de um evento público. O endereço exato só vai se o organizador o mostra a todos."""
    from datetime import datetime, timedelta, timezone
    brt = timezone(timedelta(hours=-3))
    iso = lambda t: datetime.fromtimestamp(int(t), brt).isoformat()
    data = {"@context": "https://schema.org", "@type": "Event", "name": e["title"], "startDate": iso(e["starts_at"]),
            "eventStatus": "https://schema.org/EventScheduled", "description": (e["description"] or "")[:500],
            "url": url_for("events.detail", event_id=e["id"], _external=True)}
    if e["ends_at"]:
        data["endDate"] = iso(e["ends_at"])
    if e["online"]:
        data["eventAttendanceMode"] = "https://schema.org/OnlineEventAttendanceMode"
        data["location"] = {"@type": "VirtualLocation", "url": data["url"]}
    else:
        data["eventAttendanceMode"] = "https://schema.org/OfflineEventAttendanceMode"
        address = e["address"] if e["exact"] and e["address"] else e["place"]
        data["location"] = {"@type": "Place", "name": e["place"] or address, "address": address}
    keys = e.keys() if hasattr(e, "keys") else []
    if "group_name" in keys and e["group_name"]:
        data["organizer"] = {"@type": "Organization", "name": e["group_name"]}
    return data


@bp.post("/comunidade/beta/sair")
@login_required
def beta_leave():
    db = get_db()
    user = current_user()
    with db:
        db.execute("DELETE FROM community_beta WHERE user_id=?", (user["id"],))
    from accounts import forget_user
    forget_user(user["id"])
    flash("Você saiu do beta. Quando a comunidade abrir para todos, ela aparece de novo para você.")
    return redirect(url_for("journey.hoje"), code=303)
