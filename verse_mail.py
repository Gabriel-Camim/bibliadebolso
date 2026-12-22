"""Versículo do dia por e-mail e por WhatsApp: a pessoa escolhe a hora (Brasília) e os canais em Privacidade; sai com
um toque pelo link de cada mensagem. Nada vem ligado: só recebe quem marcou (LGPD).

O texto é o mesmo versículo do dia de /hoje (igual para todos). O envio corre no agendador de /loja/tarefas,
como o lembrete de oração: uma vez por dia, na primeira chamada a partir da hora escolhida.

WhatsApp fica desligado até a chave VERSE_WHATSAPP=1 na Render. Fora da janela de 24 h a Meta só entrega mensagens de
modelo aprovado e cobra cada uma, então também precisa de WHATSAPP_VERSE_TEMPLATE (modelo com três variáveis no corpo:
{{1}} referência, {{2}} texto, {{3}} link para sair) e, se não for pt_BR, WHATSAPP_VERSE_LANG. Usa o mesmo WHATSAPP_TOKEN
e WHATSAPP_PHONE_ID dos avisos da loja (notify.py).

Cartão de hoje no WhatsApp: com VERSE_WHATSAPP_IMAGE=1 a mensagem leva o cartão de hoje no cabeçalho. Só ligue depois de
aprovar na Meta um modelo com cabeçalho de imagem (o nome vai em WHATSAPP_VERSE_TEMPLATE): um modelo sem esse cabeçalho
recusa a mensagem. A Meta cobra por mensagem de modelo, com ou sem imagem.
"""
import os
import re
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
        CREATE TABLE IF NOT EXISTS verse_whatsapp (
            user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
            hour INTEGER NOT NULL CHECK(hour BETWEEN 0 AND 23), last_day TEXT NOT NULL DEFAULT '', token TEXT NOT NULL UNIQUE,
            phone TEXT NOT NULL
        );
    """)


def whatsapp_on():
    """O WhatsApp do versículo só existe com a chave ligada, o modelo definido e a API configurada (nunca na homologação)."""
    import notify
    return (os.environ.get("VERSE_WHATSAPP") or "").strip() == "1" and bool(_template()) and notify.can_message_users()


def _template():
    return (os.environ.get("WHATSAPP_VERSE_TEMPLATE") or "").strip()


def whatsapp_image_on():
    """O cartão de hoje no cabeçalho do WhatsApp: desligado até VERSE_WHATSAPP_IMAGE=1 (precisa de modelo com imagem)."""
    return (os.environ.get("VERSE_WHATSAPP_IMAGE") or "").strip() == "1"


def _digits(phone):
    return re.sub(r"\D", "", phone or "")


def hour_for(db, user_id):
    row = db.execute("SELECT hour FROM verse_mail WHERE user_id=?", (user_id,)).fetchone()
    if row is None:
        row = db.execute("SELECT hour FROM verse_whatsapp WHERE user_id=?", (user_id,)).fetchone()
    return row["hour"] if row else None


def channels_for(db, user_id, phone=None):
    """{'email': bool, 'whatsapp': bool} do que a pessoa marcou. O aceite do WhatsApp só vale para o número em que foi
    dado: se o celular da conta mudou, a caixa aparece desmarcada e é preciso marcar de novo."""
    wa = db.execute("SELECT phone FROM verse_whatsapp WHERE user_id=?", (user_id,)).fetchone()
    return {"email": db.execute("SELECT 1 FROM verse_mail WHERE user_id=?", (user_id,)).fetchone() is not None,
            "whatsapp": wa is not None and bool(phone) and _digits(wa["phone"]) == _digits(phone)}


@bp.post("/conta/versiculo-por-email")
@login_required
def verse_mail_save():
    """Uma hora para os dois canais. O formulário novo manda canais=1 e uma caixa por canal; o antigo só a hora (= e-mail)."""
    db = get_db()
    user = current_user()
    form = request.form
    hour = form.get("hora", "")
    hour = int(hour) if hour.isdigit() and int(hour) in HOURS else None
    by_email = (form.get("email") == "1") if form.get("canais") == "1" else True
    by_whatsapp = form.get("whatsapp") == "1"
    by_email = by_email and hour is not None and bool(user["email"])
    by_whatsapp = by_whatsapp and hour is not None and bool(user["phone_e164"]) and whatsapp_on()
    with db:
        if by_email:
            db.execute("""INSERT INTO verse_mail(user_id,hour,token) VALUES(?,?,?)
                          ON CONFLICT(user_id) DO UPDATE SET hour=excluded.hour""", (user["id"], hour, secrets.token_urlsafe(18)))
        else:
            db.execute("DELETE FROM verse_mail WHERE user_id=?", (user["id"],))
        if by_whatsapp:
            if not channels_for(db, user["id"], user["phone_e164"])["whatsapp"]:     # aceite novo ou de outro número
                db.execute("DELETE FROM verse_whatsapp WHERE user_id=?", (user["id"],))
            db.execute("""INSERT INTO verse_whatsapp(user_id,hour,token,phone) VALUES(?,?,?,?)
                          ON CONFLICT(user_id) DO UPDATE SET hour=excluded.hour, phone=excluded.phone""",
                       (user["id"], hour, secrets.token_urlsafe(18), user["phone_e164"]))
        elif hour is None or (form.get("canais") == "1" and whatsapp_on()) or \
                not channels_for(db, user["id"], user["phone_e164"])["whatsapp"]:
            # Desliga o WhatsApp só quando a pessoa desmarcou de fato. Com a chave desligada a caixa nem aparece, então
            # salvar o e-mail não pode apagar um aceite antigo; o formulário antigo (só a hora) também não mexe nele.
            db.execute("DELETE FROM verse_whatsapp WHERE user_id=?", (user["id"],))
    names = [n for n, on in (("e-mail", by_email), ("WhatsApp", by_whatsapp)) if on]
    if names:
        flash(f"Versículo do dia por {' e '.join(names)} às {hour}h, horário de Brasília.")
    else:
        flash("Versículo do dia desligado.")
    return redirect(url_for("panel.privacy") + "#versiculo-email", code=303)


def _unsubscribe(table, token, channel):
    db = get_db()
    if request.method == "GET":          # o link só mostra o botão; quem apaga é o POST (pré-visualizadores abrem links)
        if not db.execute(f"SELECT 1 FROM {table} WHERE token=?", (token,)).fetchone():
            abort(404)
        return render_template("versiculo_email_off.html", ask=True, channel=channel)
    with db:
        found = db.execute(f"DELETE FROM {table} WHERE token=?", (token,)).rowcount
    if not found:
        abort(404)
    return render_template("versiculo_email_off.html", channel=channel)


@bp.route("/versiculo-do-dia/email/sair/<token>", methods=["GET", "POST"])
def verse_mail_off(token):
    return _unsubscribe("verse_mail", token, "e-mail")


@bp.route("/versiculo-do-dia/whatsapp/sair/<token>", methods=["GET", "POST"])
def verse_whatsapp_off(token):
    return _unsubscribe("verse_whatsapp", token, "WhatsApp")


def compose(user, verse, token, base, image=None):
    """Assunto, texto e HTML do e-mail. O HTML só sai com a imagem do cartão de hoje (o texto continua para quem
    não carrega imagens); o preço do envio é o mesmo, porque a imagem vai por endereço e não anexada."""
    first = (user["name"] or "").split(" ")[0] or "Olá"
    leave = f"{base}/versiculo-do-dia/email/sair/{token}"
    text = (f"{first}, o versículo de hoje:\n\n“{verse['text']}”\n{verse['reference']}\n\n"
            f"Ler com calma e marcar como lido: {base}/hoje\n"
            f"Estudar esta passagem com a IA: {base}/estudar/{verse['id']}\n\n—\n"
            f"Você pediu este e-mail em Privacidade, na sua conta. Parar de receber: {leave}")
    html = _html(first, verse, base, leave, image) if image else None
    return f"Versículo do dia · {verse['reference']}", text, html


def _html(first, verse, base, leave, image):
    from markupsafe import escape
    e = lambda value: str(escape(value))
    alt = e(f"“{verse['text']}” {verse['reference']}")
    ink, muted, gold = "#1f2a24", "#5d6660", "#8a6a2b"
    return f"""<!doctype html><html lang="pt-BR"><body style="margin:0;padding:0;background:#f6f1e6">
<div style="max-width:560px;margin:0 auto;padding:24px 16px;font-family:Georgia,'Times New Roman',serif;color:{ink}">
<p style="margin:0 0 16px;font-size:17px">{e(first)}, o versículo de hoje:</p>
<a href="{e(base)}/hoje" style="display:block;text-decoration:none">
<img src="{e(image['src'])}" width="480" alt="{alt}" style="display:block;width:100%;max-width:480px;height:auto;margin:0 auto;border:0;border-radius:12px"></a>
<p style="margin:20px 0 6px;font-size:19px;line-height:1.45">“{e(verse['text'])}”</p>
<p style="margin:0 0 22px;font-style:italic;color:{gold}">{e(verse['reference'])}</p>
<p style="margin:0 0 8px;font-family:Arial,Helvetica,sans-serif;font-size:15px"><a href="{e(base)}/hoje" style="color:{ink};font-weight:bold">Ler com calma e postar o cartão no status</a></p>
<p style="margin:0 0 28px;font-family:Arial,Helvetica,sans-serif;font-size:15px"><a href="{e(base)}/estudar/{int(verse['id'])}" style="color:{ink}">Estudar esta passagem com a IA</a></p>
<p style="margin:0;font-family:Arial,Helvetica,sans-serif;font-size:12px;color:{muted}">Você pediu este e-mail em Privacidade, na sua conta. <a href="{e(leave)}" style="color:{muted}">Parar de receber</a></p>
</div></body></html>"""


def _mail_image(verse, day, first_part=False):
    """Cartão de hoje para o e-mail; se o desenho falhar, o e-mail sai só com o texto."""
    import verse_card
    try:
        return verse_card.daily_mail_image(verse, day, first_part)
    except Exception:
        current_app.logger.warning("Versículo por e-mail: sem a imagem do cartão de hoje", exc_info=True)
        return None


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
    image = _mail_image(verse, now.date()) if verse else None
    sent = 0
    for r in rows:
        with db:            # reserva a linha antes de mandar (duas rodadas ao mesmo tempo não repetem o e-mail)
            claimed = db.execute("UPDATE verse_mail SET last_day=? WHERE user_id=? AND last_day<>?",
                                 (today, r["user_id"], today)).rowcount
        if not claimed or not r["email"] or not verse:
            continue
        subject, text, html = compose(r, verse, r["token"], base, image)
        sent += 1 if send(r["email"], subject, text, f"{base}/versiculo-do-dia/email/sair/{r['token']}", html) else 0
    return sent


def flush_whatsapp(send=None, now=None, limit=200):
    """Manda o versículo do dia por WhatsApp a quem marcou esta hora, uma vez por dia. Devolve quantos saíram.
    O dia é marcado antes do envio: uma mensagem paga nunca sai duas vezes, mesmo se a rede cair no meio.
    Se um envio falha (token, modelo, rede), para e deixa o resto para a próxima rodada do agendador."""
    if not whatsapp_on():
        return 0
    import journey
    import notify
    import prayer_personal
    db = get_db()
    now = now or prayer_personal._brt_now()
    today = now.date().isoformat()
    template, lang = _template(), (os.environ.get("WHATSAPP_VERSE_LANG") or "").strip() or "pt_BR"
    send = send or (lambda to, params, image=None: notify.send_template(to, template, params, lang, header_image=image))
    base = (current_app.config.get("PUBLIC_BASE_URL") or "").rstrip("/")
    rows = db.execute("""SELECT r.user_id, r.token, r.phone, u.phone_e164 FROM verse_whatsapp r JOIN users u ON u.id=r.user_id AND u.disabled=0
                         WHERE r.hour<=? AND r.last_day<>? ORDER BY r.hour, r.user_id LIMIT ?""", (now.hour, today, limit)).fetchall()
    if not rows:
        return 0
    verse = journey.daily_verse(now.date())
    if not verse:
        return 0
    picture = None
    if whatsapp_image_on():
        # O modelo com cabeçalho de imagem recusa a mensagem sem imagem: sem o cartão, ninguém é marcado e a próxima
        # rodada do agendador tenta de novo (nenhuma mensagem paga se perde).
        image = _mail_image(verse, now.date(), first_part=True)
        picture = image["src"] if image and image["src"].startswith("https://") else None
        if not picture:
            current_app.logger.warning("Versículo por WhatsApp: sem o cartão de hoje para o cabeçalho; fica para a próxima rodada")
            return 0
    sent = 0
    for r in rows:
        if _digits(r["phone"]) != _digits(r["phone_e164"]):     # trocou de número: o aceite era para o número antigo
            with db:
                db.execute("DELETE FROM verse_whatsapp WHERE user_id=?", (r["user_id"],))
            continue
        with db:            # reserva a linha: duas rodadas ao mesmo tempo não mandam a mesma mensagem paga
            claimed = db.execute("UPDATE verse_whatsapp SET last_day=? WHERE user_id=? AND last_day<>?",
                                 (today, r["user_id"], today)).rowcount
        if not claimed:
            continue
        params = [verse["reference"], verse["text"], f"{base}/versiculo-do-dia/whatsapp/sair/{r['token']}"]
        ok, error = send(_digits(r["phone"]), params, picture) if picture else send(_digits(r["phone"]), params)
        if not ok:
            current_app.logger.warning("Versículo por WhatsApp: envio falhou (%s)", error)
            break
        sent += 1
    return sent
