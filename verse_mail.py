"""Versículo do dia por e-mail: a pessoa escolhe a hora (Brasília) em Privacidade; sai com um toque pelo link do e-mail.

O texto é o mesmo versículo do dia de /hoje (igual para todos). O envio corre no agendador de /loja/tarefas,
como o lembrete de oração: uma vez por dia, na primeira chamada a partir da hora escolhida.
"""
import secrets

from flask import abort, current_app, flash, redirect, render_template, request, url_for

from accounts import current_user, login_required
from core import get_db
from panel import bp

HOURS = list(range(5, 23))


def init(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS verse_mail (
            user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
            hour INTEGER NOT NULL CHECK(hour BETWEEN 0 AND 23), last_day TEXT NOT NULL DEFAULT '', token TEXT NOT NULL UNIQUE
        );
    """)


def hour_for(db, user_id):
    row = db.execute("SELECT hour FROM verse_mail WHERE user_id=?", (user_id,)).fetchone()
    return row["hour"] if row else None


@bp.post("/conta/versiculo-por-email")
@login_required
def verse_mail_save():
    db = get_db()
    user = current_user()
    hour = request.form.get("hora", "")
    with db:
        if hour.isdigit() and int(hour) in HOURS:
            db.execute("""INSERT INTO verse_mail(user_id,hour,token) VALUES(?,?,?)
                          ON CONFLICT(user_id) DO UPDATE SET hour=excluded.hour""", (user["id"], int(hour), secrets.token_urlsafe(18)))
            flash(f"Versículo do dia por e-mail às {int(hour)}h, horário de Brasília.")
        else:
            db.execute("DELETE FROM verse_mail WHERE user_id=?", (user["id"],))
            flash("Versículo do dia por e-mail desligado.")
    return redirect(url_for("panel.privacy") + "#versiculo-email", code=303)


@bp.route("/versiculo-do-dia/email/sair/<token>", methods=["GET", "POST"])
def verse_mail_off(token):
    db = get_db()
    if request.method == "GET":          # o link do e-mail só mostra o botão; quem apaga é o POST (pré-visualizadores abrem links)
        if not db.execute("SELECT 1 FROM verse_mail WHERE token=?", (token,)).fetchone():
            abort(404)
        return render_template("versiculo_email_off.html", ask=True)
    with db:
        found = db.execute("DELETE FROM verse_mail WHERE token=?", (token,)).rowcount
    if not found:
        abort(404)
    return render_template("versiculo_email_off.html")


def compose(user, verse, token, base):
    first = (user["name"] or "").split(" ")[0] or "Olá"
    text = (f"{first}, o versículo de hoje:\n\n“{verse['text']}”\n{verse['reference']}\n\n"
            f"Ler com calma e marcar como lido: {base}/hoje\n"
            f"Estudar esta passagem com a IA: {base}/estudar/{verse['id']}\n\n—\n"
            f"Você pediu este e-mail em Privacidade, na sua conta. Parar de receber: {base}/versiculo-do-dia/email/sair/{token}")
    return f"Versículo do dia · {verse['reference']}", text


def flush(send=None, now=None):
    """Manda o versículo do dia a quem marcou esta hora (horário de Brasília), uma vez por dia. Devolve quantos saíram."""
    import journey
    import prayer_personal
    import social_mail
    db = get_db()
    now = now or prayer_personal._brt_now()
    today = now.date().isoformat()
    send = send or social_mail._send
    base = (current_app.config.get("PUBLIC_BASE_URL") or "").rstrip("/")
    rows = db.execute("""SELECT r.user_id, r.token, u.name, u.email FROM verse_mail r JOIN users u ON u.id=r.user_id AND u.disabled=0
                         WHERE r.hour<=? AND r.last_day<>? LIMIT 300""", (now.hour, today)).fetchall()
    if not rows:
        return 0
    verse = journey.daily_verse(now.date())
    sent = 0
    for r in rows:
        with db:
            db.execute("UPDATE verse_mail SET last_day=? WHERE user_id=?", (today, r["user_id"]))
        if not r["email"] or not verse:
            continue
        subject, text = compose(r, verse, r["token"], base)
        sent += 1 if send(r["email"], subject, text, f"{base}/versiculo-do-dia/email/sair/{r['token']}") else 0
    return sent
