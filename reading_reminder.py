"""Lembrete por e-mail para voltar à leitura: só para quem marcou a caixa em Privacidade (LGPD). Nada vem ligado,
nem para contas antigas.

Quando a pessoa passa 3 dias inteiros sem ler, o agendador de /loja/tarefas manda um e-mail curto com o ponto em que
ela parou: o próximo dia da trilha começada, senão o último capítulo aberto na Bíblia, senão o versículo de Hoje.

"Ler" aqui é o que o site já registra de propósito para a própria pessoa:
- journey_events: toda ação da jornada (versículo de Hoje marcado como lido, dia de trilha, quiz, memorização, oração
  guiada, momento do "Me ajuda"). Grava para toda conta, sem depender de aceite, com o dia de Brasília.
- library_history: versículos abertos na Bíblia e sorteios, só de quem ligou o histórico de leitura (com horário).
- reading_reminders.last_read: toda abertura de capítulo na Bíblia de quem ligou o lembrete (touch, no máximo 1/h).
  Cobre quem não ligou o histórico e quem reabre o mesmo versículo (o histórico junta aberturas seguidas iguais).
Os eventos de visita (site_events) ficam de fora: são estatística, faltam para quem usa "Não rastrear" (DNT/GPC) e uma
visita à loja não é leitura.

Ritmo: no máximo um e-mail a cada 7 dias e um só por pausa (depois do lembrete, o próximo só sai se a pessoa voltar a
ler e parar de novo). Quem marcou a caixa e ainda não leu nada conta a partir do dia do aceite: recebe um lembrete
3 dias inteiros depois, e mais nenhum até ler. Só sai entre 9h e 20h de Brasília.
"""
import secrets
import time
from datetime import datetime, timedelta

from flask import abort, current_app, flash, redirect, render_template, request, url_for

from accounts import current_user, login_required
from core import get_db
from panel import bp

IDLE_DAYS = 3                 # dias inteiros sem ler antes do lembrete
COOLDOWN = 7 * 86400          # nunca mais de um a cada 7 dias
HOURS = range(9, 21)          # horário de Brasília em que o lembrete pode sair
BATCH = 200                   # por rodada do agendador


def init(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS reading_reminders (
            user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
            token TEXT NOT NULL UNIQUE,
            consented_at INTEGER NOT NULL,
            last_sent INTEGER NOT NULL DEFAULT 0,
            last_read INTEGER NOT NULL DEFAULT 0
        );
    """)


def touch(db, user_id, now=None):
    """Marca leitura na Bíblia de quem ligou o lembrete (não grava nada para quem não ligou).

    O histórico de leitura não serve sozinho: só existe para quem o ligou e junta aberturas seguidas do mesmo
    versículo sem atualizar o horário. No máximo uma escrita por hora por pessoa."""
    now = int(now if now is not None else time.time())
    with db:
        db.execute("UPDATE reading_reminders SET last_read=? WHERE user_id=? AND last_read<?",
                   (now, user_id, now - 3600))


def _brt_now():
    from events import BRT
    return datetime.now(BRT)


def state_for(db, user_id):
    """Quando a pessoa ligou o lembrete (epoch), ou None se está desligado."""
    row = db.execute("SELECT consented_at FROM reading_reminders WHERE user_id=?", (user_id,)).fetchone()
    return row["consented_at"] if row else None


@bp.post("/conta/lembrete-de-leitura")
@login_required
def reading_reminder_save():
    db = get_db()
    user = current_user()
    wanted = request.form.get("lembrete") == "1" and bool(user["email"])
    with db:
        if wanted:          # religar sem ter desligado mantém o aceite original
            db.execute("""INSERT INTO reading_reminders(user_id,token,consented_at) VALUES(?,?,?)
                          ON CONFLICT(user_id) DO NOTHING""", (user["id"], secrets.token_urlsafe(18), int(time.time())))
        else:
            db.execute("DELETE FROM reading_reminders WHERE user_id=?", (user["id"],))
    flash("Lembrete de leitura ligado: um e-mail quando você passar 3 dias sem ler." if wanted else "Lembrete de leitura desligado.")
    return redirect(url_for("panel.privacy") + "#lembrete-leitura", code=303)


@bp.route("/lembrete-de-leitura/sair/<token>", methods=["GET", "POST"])
def reading_reminder_off(token):
    db = get_db()
    if request.method == "GET":          # o link só mostra o botão; quem apaga é o POST (pré-visualizadores abrem links)
        if not db.execute("SELECT 1 FROM reading_reminders WHERE token=?", (token,)).fetchone():
            abort(404)
        return render_template("lembrete_leitura_off.html", ask=True)
    with db:
        found = db.execute("DELETE FROM reading_reminders WHERE token=?", (token,)).rowcount
    if not found:
        abort(404)
    return render_template("lembrete_leitura_off.html")


def resume_point(db, user_id):
    """Onde a pessoa parou: {'kind': 'trilha'|'capitulo'|'hoje', 'path': ..., ...}."""
    import journey
    marks = db.execute("SELECT plan_slug, reading_key FROM reading_plan_days WHERE user_id=?", (user_id,)).fetchall()
    if marks:
        events = db.execute("SELECT day, kind, ref FROM journey_events WHERE user_id=? AND kind='plan_day'", (user_id,)).fetchall()
        trail = journey._trail_in_progress([tuple(m) for m in marks], [tuple(e) for e in events])
        if trail:
            plan, reading = trail["plan"], trail["reading"]
            return {"kind": "trilha", "path": f"/trilhas/{plan.slug}/dia/{trail['day']}", "title": plan.title,
                    "day": trail["day"], "total": trail["total"], "reading": reading.title, "reference": reading.reference}
    row = db.execute("""SELECT verse_id FROM library_history WHERE user_id=? AND kind='browse'
                        ORDER BY occurred_at DESC, id DESC LIMIT 1""", (user_id,)).fetchone()
    if row:
        import corpus
        verse = corpus.verse_by_id(row["verse_id"])
        if verse:
            number = verse["start_verse"]
            return {"kind": "capitulo", "label": f"{verse['book']} {verse['chapter']}",
                    "path": f"/biblia/{verse['book_code']}/{verse['chapter']}?versiculo={number}#v{number}"}
    return {"kind": "hoje", "path": "/hoje"}


def compose(user, point, token, base):
    first = (user["name"] or "").split(" ")[0] or "Olá"
    if point["kind"] == "trilha":
        subject = f"Sua trilha “{point['title']}” continua de onde você parou"
        where = (f"Você parou no dia {point['day']} de {point['total']} da trilha “{point['title']}”: "
                 f"{point['reading']} ({point['reference']}).\n"
                 f"Continuar de onde parou: {base}{point['path']}")
    elif point["kind"] == "capitulo":
        subject = f"Sua leitura de {point['label']} continua de onde você parou"
        where = (f"A última passagem que você abriu foi {point['label']}.\n"
                 f"Continuar a leitura: {base}{point['path']}")
    else:
        subject = "Um versículo para hoje, quando der"
        where = (f"O versículo de hoje está te esperando: {base}/hoje\n"
                 f"Ou escolha um tema para ler: {base}/versiculos-sobre")
    text = (f"{first}, passando para lembrar da sua leitura.\n\n{where}\n\n"
            f"Sem pressa: cinco minutos já são um bom recomeço.\n\n—\n"
            f"Você recebe este e-mail porque pediu, em Privacidade na sua conta, um lembrete quando passasse "
            f"{IDLE_DAYS} dias sem ler. Ele vem uma vez por pausa e nunca mais de uma vez por semana.\n"
            f"Parar de receber: {base}/lembrete-de-leitura/sair/{token}")
    return subject, text


def flush(send=None, now=None, limit=BATCH):
    """Manda o lembrete a quem marcou a caixa e está há 3 dias inteiros sem ler. Devolve quantos saíram.

    Cada envio é reservado antes de sair (last_sent trocado só se ainda for o valor lido), então duas rodadas ao mesmo
    tempo não mandam o mesmo e-mail. Se um envio falha, a reserva volta e a rodada para: tenta de novo na próxima."""
    import social_mail
    from events import BRT
    db = get_db()
    now = now or _brt_now()
    if now.hour not in HOURS:
        return 0
    send = send or social_mail._send
    base = (current_app.config.get("PUBLIC_BASE_URL") or "").rstrip("/")
    stamp = int(now.timestamp())
    # Lido por último em D: os dias D+1, D+2 e D+3 passam inteiros sem leitura e o lembrete sai a partir de D+4.
    quiet_from = now.date() - timedelta(days=IDLE_DAYS)
    cutoff_day = quiet_from.isoformat()
    cutoff_ts = int(datetime(quiet_from.year, quiet_from.month, quiet_from.day, tzinfo=BRT).timestamp())
    rows = db.execute("""
        SELECT * FROM (
            SELECT r.user_id, r.token, r.consented_at, r.last_sent, u.name, u.email,
                   coalesce((SELECT max(j.day) FROM journey_events j WHERE j.user_id=r.user_id), '') AS last_day,
                   max(r.last_read,
                       coalesce((SELECT max(h.occurred_at) FROM library_history h WHERE h.user_id=r.user_id), 0)
                   ) AS last_open
            FROM reading_reminders r JOIN users u ON u.id=r.user_id AND u.disabled=0
            WHERE u.email<>'' AND r.consented_at<? AND r.last_sent<=?
        ) c
        WHERE c.last_day<? AND c.last_open<?
          AND (c.last_sent=0 OR c.last_day>=date(c.last_sent,'unixepoch','-3 hours') OR c.last_open>c.last_sent)
        ORDER BY c.last_sent, c.user_id LIMIT ?""",
                      (cutoff_ts, stamp - COOLDOWN, cutoff_day, cutoff_ts, limit)).fetchall()
    sent = 0
    for r in rows:
        with db:            # reserva cada envio antes de mandar
            claimed = db.execute("UPDATE reading_reminders SET last_sent=? WHERE user_id=? AND last_sent=?",
                                 (stamp, r["user_id"], r["last_sent"])).rowcount
        if not claimed:
            continue
        subject, text = compose(r, resume_point(db, r["user_id"]), r["token"], base)
        if send(r["email"], subject, text, f"{base}/lembrete-de-leitura/sair/{r['token']}"):
            sent += 1
            continue
        with db:            # não saiu (chave ausente, homologação, rede): devolve a reserva e deixa o resto para depois
            db.execute("UPDATE reading_reminders SET last_sent=? WHERE user_id=? AND last_sent=?",
                       (r["last_sent"], r["user_id"], stamp))
        break
    return sent
