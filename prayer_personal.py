"""Oração pessoal: diário (pedidos, gratidão e notas), lista de oração com lembrete por e-mail e oração guiada.

Tudo aqui é só da pessoa: ninguém mais vê o diário. Não depende da comunidade (nem da idade mínima dela).
"""
import secrets
import time
from datetime import datetime

from flask import abort, current_app, flash, redirect, render_template, request, url_for

from accounts import current_user, login_required
from core import get_db
from prayer import bp

KINDS = {"pedido": "Pedido", "gratidao": "Gratidão", "nota": "Anotação"}
BODY_MAX, PERSON_MAX, ANSWER_MAX = 600, 60, 600
MAX_ENTRIES = 1000
GUIDED = (5, 10, 15)
HOURS = list(range(5, 23))


def init(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS prayer_journal (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            kind TEXT NOT NULL CHECK(kind IN ('pedido','gratidao','nota')),
            person TEXT NOT NULL DEFAULT '', body TEXT NOT NULL,
            created INTEGER NOT NULL, prayed_at INTEGER, answered_at INTEGER, answer TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX IF NOT EXISTS prayer_journal_user ON prayer_journal(user_id, kind, answered_at, created);
        CREATE TABLE IF NOT EXISTS prayer_reminders (
            user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
            hour INTEGER NOT NULL CHECK(hour BETWEEN 0 AND 23), last_day TEXT NOT NULL DEFAULT '', token TEXT NOT NULL UNIQUE
        );
        CREATE TABLE IF NOT EXISTS prayer_sessions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            minutes INTEGER NOT NULL, created INTEGER NOT NULL
        );
        CREATE INDEX IF NOT EXISTS prayer_sessions_user ON prayer_sessions(user_id, created);
    """)


def _now():
    return int(time.time())


def _brt_now():
    from events import BRT
    return datetime.now(BRT)


def _clean(value, limit):
    import social
    return social._text(value, limit)


def open_list(db, user_id, limit=50):
    """Pedidos ainda sem resposta, os menos orados recentemente primeiro."""
    return [dict(r) for r in db.execute("""SELECT * FROM prayer_journal WHERE user_id=? AND kind='pedido' AND answered_at IS NULL
                                           ORDER BY COALESCE(prayed_at, 0), created DESC LIMIT ?""", (user_id, limit))]


def guide_data(db, user):
    """O que a oração guiada usa: a lista pessoal, gratidões recentes e pedidos da comunidade (só o primeiro nome)."""
    if not user:
        return {"list": [], "thanks": [], "community": []}
    items = [{"person": r["person"], "body": r["body"][:160]} for r in open_list(db, user["id"], 8)]
    thanks = [r["body"][:140] for r in db.execute("""SELECT body FROM prayer_journal WHERE user_id=? AND kind='gratidao'
                                                     ORDER BY created DESC LIMIT 3""", (user["id"],))]
    community = []
    import prayer_social
    if prayer_social.can_join(user):
        for p in prayer_social.requests_for(db, user, limit=6):
            if p["user_id"] != user["id"]:
                community.append({"person": p["user_name"].split(" ")[0], "body": p["body"][:160]})
    return {"list": items, "thanks": thanks, "community": community[:5]}


# ───────── diário
@bp.get("/oracao/diario")
@login_required
def journal():
    db = get_db()
    user = current_user()
    rows = [dict(r) for r in db.execute("SELECT * FROM prayer_journal WHERE user_id=? ORDER BY created DESC LIMIT 300", (user["id"],))]
    reminder = db.execute("SELECT hour FROM prayer_reminders WHERE user_id=?", (user["id"],)).fetchone()
    month = _brt_now().replace(day=1, hour=0, minute=0, second=0, microsecond=0).timestamp()
    stats = db.execute("SELECT count(*) AS n, coalesce(sum(minutes),0) AS m FROM prayer_sessions WHERE user_id=? AND created>=?",
                       (user["id"], int(month))).fetchone()
    return render_template("oracao_diario.html", open_items=open_list(db, user["id"], 200),
                           answered=[r for r in rows if r["kind"] == "pedido" and r["answered_at"]][:30],
                           thanks=[r for r in rows if r["kind"] == "gratidao"][:30], notes=[r for r in rows if r["kind"] == "nota"][:30],
                           kinds=KINDS, reminder=reminder["hour"] if reminder else None, hours=HOURS, stats=stats, guided=GUIDED,
                           mail_on=bool(user["email"]))


@bp.post("/oracao/diario")
@login_required
def journal_add():
    db = get_db()
    user = current_user()
    kind = request.form.get("kind") if request.form.get("kind") in KINDS else "pedido"
    body = _clean(request.form.get("body"), BODY_MAX)
    if not body:
        flash("Escreva o pedido, a gratidão ou a anotação.")
        return redirect(url_for("prayer.journal"), code=303)
    if db.execute("SELECT count(*) FROM prayer_journal WHERE user_id=?", (user["id"],)).fetchone()[0] >= MAX_ENTRIES:
        flash("Seu diário chegou ao limite. Apague anotações antigas para continuar.")
        return redirect(url_for("prayer.journal"), code=303)
    with db:
        db.execute("INSERT INTO prayer_journal(user_id,kind,person,body,created) VALUES(?,?,?,?,?)",
                   (user["id"], kind, _clean(request.form.get("person"), PERSON_MAX) if kind == "pedido" else "", body, _now()))
    return redirect(url_for("prayer.journal") + {"pedido": "#lista", "gratidao": "#gratidao", "nota": "#notas"}[kind], code=303)


@bp.post("/oracao/diario/<int:entry_id>")
@login_required
def journal_entry(entry_id):
    db = get_db()
    user = current_user()
    row = db.execute("SELECT * FROM prayer_journal WHERE id=? AND user_id=?", (entry_id, user["id"])).fetchone()
    if row is None:
        abort(404)
    action = request.form.get("acao")
    with db:
        if action == "orei":
            db.execute("UPDATE prayer_journal SET prayed_at=? WHERE id=?", (_now(), entry_id))
        elif action == "respondido" and row["kind"] == "pedido":
            db.execute("UPDATE prayer_journal SET answered_at=COALESCE(answered_at, ?), answer=? WHERE id=?",
                       (_now(), _clean(request.form.get("answer"), ANSWER_MAX), entry_id))
        elif action == "reabrir":
            db.execute("UPDATE prayer_journal SET answered_at=NULL, answer='' WHERE id=?", (entry_id,))
        elif action == "apagar":
            db.execute("DELETE FROM prayer_journal WHERE id=?", (entry_id,))
        else:
            abort(400)
    anchor = "#respondidos" if action == "respondido" else ("#lista" if row["kind"] == "pedido" else "")
    return redirect(url_for("prayer.journal") + anchor, code=303)


# ───────── lembrete diário por e-mail
@bp.post("/oracao/lembrete")
@login_required
def reminder():
    db = get_db()
    user = current_user()
    hour = request.form.get("hora", "")
    with db:
        if hour.isdigit() and int(hour) in HOURS:
            db.execute("""INSERT INTO prayer_reminders(user_id,hour,token) VALUES(?,?,?)
                          ON CONFLICT(user_id) DO UPDATE SET hour=excluded.hour""", (user["id"], int(hour), secrets.token_urlsafe(18)))
            flash(f"Lembrete marcado para as {int(hour)}h, horário de Brasília.")
        else:
            db.execute("DELETE FROM prayer_reminders WHERE user_id=?", (user["id"],))
            flash("Lembrete desligado.")
    return redirect(url_for("prayer.journal") + "#lembrete", code=303)


@bp.route("/oracao/lembrete/sair/<token>", methods=["GET", "POST"])
def reminder_off(token):
    db = get_db()
    if request.method == "GET":          # o link do e-mail só mostra o botão; quem apaga é o POST (pré-visualizadores abrem links)
        if not db.execute("SELECT 1 FROM prayer_reminders WHERE token=?", (token,)).fetchone():
            abort(404)
        return render_template("oracao_lembrete_off.html", ask=True)
    with db:
        found = db.execute("DELETE FROM prayer_reminders WHERE token=?", (token,)).rowcount
    if not found:
        abort(404)
    return render_template("oracao_lembrete_off.html")


def compose_reminder(user, items, token, base):
    first = (user["name"] or "").split(" ")[0] or "Olá"
    lines = [f"• {(i['person'] + ': ') if i['person'] else ''}{i['body'][:140]}" for i in items[:5]]
    text = (f"{first}, é a sua hora de oração.\n\n" +
            ("Hoje, ore por:\n" + "\n".join(lines) + "\n\n" if lines else "Separe alguns minutos para falar com Deus.\n\n") +
            f"Oração guiada de 5 minutos: {base}/oracao?guiada=5\nSeu diário: {base}/oracao/diario\n\n—\n"
            f"Você pediu este lembrete no seu diário de oração. Parar de receber: {base}/oracao/lembrete/sair/{token}")
    return "Sua hora de oração", text


def flush_reminders(send=None, now=None):
    """Manda o lembrete de quem marcou esta hora (horário de Brasília), uma vez por dia. Devolve quantos saíram."""
    import social_mail
    db = get_db()
    now = now or _brt_now()
    today = now.date().isoformat()
    send = send or social_mail._send
    base = (current_app.config.get("PUBLIC_BASE_URL") or "").rstrip("/")
    sent = 0
    rows = db.execute("""SELECT r.user_id, r.token, u.name, u.email FROM prayer_reminders r JOIN users u ON u.id=r.user_id AND u.disabled=0
                         WHERE r.hour<=? AND r.last_day<>? LIMIT 300""", (now.hour, today)).fetchall()
    for r in rows:
        with db:
            db.execute("UPDATE prayer_reminders SET last_day=? WHERE user_id=?", (today, r["user_id"]))
        if not r["email"]:
            continue
        subject, text = compose_reminder(r, open_list(db, r["user_id"], 5), r["token"], base)
        sent += 1 if send(r["email"], subject, text, f"{base}/oracao/lembrete/sair/{r['token']}") else 0
    return sent


# ───────── oração guiada
@bp.post("/oracao/guiada")
@login_required
def guided_done():
    db = get_db()
    user = current_user()
    minutes = request.form.get("minutos", type=int)
    if minutes not in GUIDED:
        abort(400)
    recent = db.execute("SELECT 1 FROM prayer_sessions WHERE user_id=? AND created>?", (user["id"], _now() - minutes * 50)).fetchone()
    if not recent:              # duas sessões no mesmo intervalo não contam duas vezes
        with db:
            db.execute("INSERT INTO prayer_sessions(user_id,minutes,created) VALUES(?,?,?)", (user["id"], minutes, _now()))
        from journey import award
        award("oracao_guiada", str(minutes), xp=10)
    return ("", 204) if request.headers.get("X-Requested-With") == "fetch" else redirect(url_for("prayer.journal"), code=303)
