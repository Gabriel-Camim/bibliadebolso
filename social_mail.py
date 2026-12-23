"""Avisos da comunidade por e-mail: o que ficou sem ler no sino vira um e-mail (na hora, resumo diário ou semanal).

Regras
  - Só avisos ainda não lidos e com mais de 20 minutos (quem está no site já viu no sino).
  - Cada pessoa escolhe a frequência e os assuntos em Comunidade > Editar perfil. Padrão: resumo diário.
  - Todo e-mail traz um link para parar de receber (e o cabeçalho List-Unsubscribe de um clique, RFC 8058).
  - Sem texto de publicação ou pedido de oração no e-mail: só quem fez o quê e um link (pedidos de oração são pessoais).
  - Quem envia é `flush()`, chamado pelo agendador junto com /loja/tarefas. Homologação não envia nada.

Variáveis: RESEND_API_KEY e PASSWORD_EMAIL_FROM (as mesmas da recuperação de senha).
"""
import os
import secrets
import time
from datetime import datetime

import requests
from flask import Blueprint, abort, current_app, flash, redirect, render_template, request, url_for

from core import get_db, require_cron_token

bp = Blueprint("social_mail", __name__)

MODES = {"imediato": "Na hora (no máximo um e-mail a cada 15 minutos)", "diario": "Um resumo por dia, de manhã",
         "semanal": "Um resumo por semana, na segunda", "nunca": "Não quero e-mails da comunidade"}
TOPICS = {"amizade": ("Pedidos e novas amizades", ("pedido", "aceite")),
          "conversa": ("Comentários nas minhas publicações", ("comentario", "campanha_comentario")),
          "oracao": ("Orações e améns", ("orei", "amem", "oracao_respondida")),
          "grupos": ("Meus grupos e páginas", ("grupo_pedido", "grupo_aceito", "grupo_dono", "igreja_pedido", "igreja_aceito", "igreja_cargo")),
          "cursos": ("Cursos", ("curso_concluido",)),
          "eventos": ("Lembretes dos eventos que confirmei", ()),      # o lembrete sai na hora, fora do resumo
          # arrecadação (etapa 10): campanha nova, meta e, quando chegarem, novidades, encerramento e contas. Desligado por padrão.
          "campanhas": ("Campanhas das igrejas que sigo", ("campanha_nova", "campanha_meta", "campanha_novidade", "campanha_encerrada",
                                                         "campanha_contas"))}
OPT_IN = ("campanhas",)          # temas que só aparecem com o módulo ligado e nunca entram ligados
DEFAULT_MODE = "diario"
DEFAULT_TOPICS = ("amizade", "conversa", "oracao", "grupos", "cursos", "eventos")
QUIET = 20 * 60          # aviso precisa ter esta idade e continuar sem ler
BATCH = 200


def init(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS social_mail_prefs (
            user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
            mode TEXT NOT NULL DEFAULT 'diario', topics TEXT NOT NULL DEFAULT 'amizade,conversa,oracao,grupos,cursos,eventos',
            token TEXT NOT NULL UNIQUE, last_sent INTEGER NOT NULL DEFAULT 0, last_seen_id INTEGER NOT NULL DEFAULT 0
        );
    """)
    # Lembretes de eventos chegaram depois: quem já tinha preferências ganha o tema uma vez (e pode tirar depois).
    if "has_events" not in {r[1] for r in db.execute("PRAGMA table_info(social_mail_prefs)")}:
        db.execute("ALTER TABLE social_mail_prefs ADD COLUMN has_events INTEGER NOT NULL DEFAULT 1")
        db.execute("UPDATE social_mail_prefs SET topics=topics||',eventos' WHERE instr(topics,'eventos')=0")


def _now():
    return int(time.time())


def prefs(db, user_id):
    row = db.execute("SELECT * FROM social_mail_prefs WHERE user_id=?", (user_id,)).fetchone()
    if row:
        return dict(row, topic_set=set(row["topics"].split(",")) - {""})
    return {"user_id": user_id, "mode": DEFAULT_MODE, "topics": ",".join(DEFAULT_TOPICS), "topic_set": set(DEFAULT_TOPICS),
            "token": "", "last_sent": 0, "last_seen_id": 0}


def _ensure(db, user_id):
    db.execute("INSERT OR IGNORE INTO social_mail_prefs(user_id,mode,topics,token) VALUES(?,?,?,?)",
               (user_id, DEFAULT_MODE, ",".join(DEFAULT_TOPICS), secrets.token_urlsafe(24)))


def save_prefs(db, user_id, form):
    mode = form.get("email_mode") if form.get("email_mode") in MODES else DEFAULT_MODE
    chosen = set(form.getlist("email_topics"))
    shown = set(form.getlist("email_topics_shown"))
    for k in OPT_IN:                  # tema escondido (módulo desligado) fica como estava
        if k not in shown and k in prefs(db, user_id)["topic_set"]:
            chosen.add(k)
    topics = ",".join(k for k in TOPICS if k in chosen)
    with db:
        _ensure(db, user_id)
        db.execute("UPDATE social_mail_prefs SET mode=?, topics=? WHERE user_id=?", (mode, topics, user_id))


def _due(p, now):
    """A frequência escolhida já permite outro e-mail?"""
    local = datetime.fromtimestamp(now, _brt())
    if p["mode"] == "imediato":
        return now - p["last_sent"] >= 15 * 60
    if p["mode"] == "diario":
        return now - p["last_sent"] >= 20 * 3600 and local.hour >= 8
    if p["mode"] == "semanal":
        return now - p["last_sent"] >= 6 * 86400 and local.weekday() == 0 and local.hour >= 8
    return False


def _brt():
    from zoneinfo import ZoneInfo
    return ZoneInfo("America/Sao_Paulo")


def compose(db, user, items, token, base):
    """(assunto, texto) do e-mail. `items` são avisos com nome de quem fez e o texto do tipo."""
    import friends
    first = (user["name"] or "").split(" ")[0] or "Olá"
    lines = []
    for n in items[:12]:
        if n["kind"].startswith("campanha"):         # aviso sem autor: a frase inteira vem de fund_notices
            import fund_notices
            lines.append(f"• {fund_notices.sentence(n)}")
            continue
        who = (n["name"] or "Alguém").split(" ")[0]
        what = friends.KIND_TEXT.get(n["kind"], "")
        where = f" {n['group_name']}" if n["group_name"] else ""
        lines.append(f"• {who} {what}{where}")
    if len(items) > 12:
        lines.append(f"• e mais {len(items) - 12} aviso{'s' if len(items) - 12 > 1 else ''}")
    count = len(items)
    subject = (f"{items[0]['name'].split(' ')[0]} {friends.KIND_TEXT.get(items[0]['kind'], '')}" if count == 1 and items[0]["name"]
               else f"{count} novidades na comunidade")
    if count == 1 and items[0]["kind"].startswith("campanha"):
        import fund_notices
        subject = fund_notices.sentence(items[0]).rstrip(".")
    text = (f"{first}, veja o que aconteceu na comunidade da Bíblia de Bolso:\n\n" + "\n".join(lines) +
            f"\n\nVer tudo: {base}/comunidade/avisos\n\n—\n"
            f"Você recebe este e-mail porque participa da comunidade. Mudar a frequência: {base}/comunidade/perfil#avisos-email\n"
            f"Parar de receber: {base}/comunidade/email/sair/{token}")
    return subject[:120], text


def _send(to, subject, text, unsubscribe):
    key, sender = os.environ.get("RESEND_API_KEY"), os.environ.get("PASSWORD_EMAIL_FROM")
    if not key or not sender or os.environ.get("HOMOLOGACAO") == "1" or os.environ.get("STAGING") == "1":
        return False
    try:
        response = requests.post("https://api.resend.com/emails", headers={"Authorization": f"Bearer {key}"},
                                 json={"from": sender, "to": [to], "subject": subject, "text": text,
                                       "headers": {"List-Unsubscribe": f"<{unsubscribe}>", "List-Unsubscribe-Post": "List-Unsubscribe=One-Click"}},
                                 timeout=(4, 10), allow_redirects=False)
        return response.status_code == 200
    except requests.RequestException:
        return False


def pending_for(db, user_id, p, now):
    kinds = [k for t in p["topic_set"] if t in TOPICS for k in TOPICS[t][1]]
    if not kinds:
        return []
    marks = ",".join("?" * len(kinds))
    return [dict(r) for r in db.execute(f"""SELECT n.id, n.kind, n.ref, COALESCE(NULLIF(pr.display_name,''), u.name) AS name, gr.name AS group_name,
                                            fc.title AS campaign_title, fg.name AS campaign_church, fl.cents AS digest_cents, fl.key AS digest_key
                                            FROM notifications n LEFT JOIN users u ON u.id=n.actor_id LEFT JOIN user_profiles pr ON pr.user_id=n.actor_id
                                            LEFT JOIN groups gr ON (n.kind LIKE 'grupo%' OR n.kind LIKE 'igreja%') AND gr.id=n.ref
                                            LEFT JOIN fund_campaigns fc ON n.kind LIKE 'campanha%' AND fc.id=n.ref LEFT JOIN groups fg ON fg.id=fc.group_id
                                            LEFT JOIN fund_notice_log fl ON n.kind='campanha_encerrada' AND fl.id=n.ref2
                                            WHERE n.user_id=? AND n.read_at IS NULL AND n.id>? AND n.created<=? AND n.kind IN ({marks})
                                            ORDER BY n.id DESC LIMIT 50""", (user_id, p["last_seen_id"], now - QUIET, *kinds))]


def flush(send=None, now=None):
    """Manda os e-mails devidos. Devolve quantos saíram. `send` permite testar sem rede."""
    import friends
    db = get_db()
    now = now or _now()
    send = send or _send
    base = (current_app.config.get("PUBLIC_BASE_URL") or "").rstrip("/")
    sent = 0
    # quem tem aviso sem ler, conta ativa e idade informada (a comunidade é 12+)
    people = db.execute("""SELECT DISTINCT u.id, u.name, u.email FROM notifications n JOIN users u ON u.id=n.user_id AND u.disabled=0
                           JOIN social_prefs sp ON sp.user_id=u.id AND sp.birthdate IS NOT NULL
                           WHERE n.read_at IS NULL AND n.created<=? AND n.created>? LIMIT ?""", (now - QUIET, now - 8 * 86400, BATCH)).fetchall()
    for person in people:
        if not person["email"] or friends.age(friends.prefs(db, person["id"])["birthdate"]) < friends.MIN_AGE:
            continue
        p = prefs(db, person["id"])
        if p["mode"] == "nunca" or not _due(p, now):
            continue
        items = pending_for(db, person["id"], p, now)
        if not items:
            continue
        with db:
            _ensure(db, person["id"])
        token = prefs(db, person["id"])["token"]
        subject, text = compose(db, person, items, token, base)
        ok = send(person["email"], subject, text, f"{base}/comunidade/email/sair/{token}")
        with db:      # mesmo se falhar, não reenvia os mesmos avisos em loop; o sino continua com eles
            db.execute("UPDATE social_mail_prefs SET last_sent=?, last_seen_id=? WHERE user_id=?", (now, max(i["id"] for i in items), person["id"]))
        sent += 1 if ok else 0
    return sent


@bp.route("/comunidade/email/sair/<token>", methods=["GET", "POST"])
def unsubscribe(token):
    """Sem login: o link do e-mail basta. POST é o clique único do provedor de e-mail (List-Unsubscribe-Post)."""
    db = get_db()
    row = db.execute("SELECT user_id, mode FROM social_mail_prefs WHERE token=?", (token,)).fetchone()
    if row is None or len(token) < 16:
        abort(404)
    if request.method == "POST":
        with db:
            db.execute("UPDATE social_mail_prefs SET mode='nunca' WHERE token=?", (token,))
        if request.form.get("List-Unsubscribe") == "One-Click":
            return "", 204
        flash("Pronto. Você não vai mais receber e-mails da comunidade.")
        return redirect(url_for("social_mail.unsubscribe", token=token), code=303)
    return render_template("social_mail_off.html", off=row["mode"] == "nunca", token=token)


@bp.get("/comunidade/tarefas")
def scheduled():
    """Para um agendador próprio, com o cabeçalho X-Cron-Token (o /loja/tarefas também chama flush)."""
    require_cron_token()
    from flask import jsonify
    import events
    return jsonify(emails=flush(), eventos=events.flush_reminders())
