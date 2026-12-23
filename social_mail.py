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
          # o lembrete sai na hora (events.flush_reminders); no resumo só entra se aquele e-mail não saiu
          "eventos": ("Lembretes dos eventos que confirmei", ("evento_lembrete",)),
          "mencoes": ("Menções e convites para a equipe de uma página", ("mencao", "equipe_convite")),
          "aovivo": ("Transmissões ao vivo e aulas novas dos meus cursos", ("live_comecou", "curso_aula_nova")),
          "publicacoes": ("Novidades nos meus grupos e menções em stories", ("grupo_post", "story_mencao")),
          # arrecadação (etapa 10): campanha nova, meta e, quando chegarem, novidades, encerramento e contas. Desligado por padrão.
          "campanhas": ("Campanhas das igrejas que sigo", ("campanha_nova", "campanha_meta", "campanha_novidade", "campanha_encerrada",
                                                         "campanha_contas"))}
OPT_IN = ("campanhas",)          # temas que só aparecem com o módulo ligado e nunca entram ligados
DEFAULT_MODE = "diario"
# Menções e convites para a equipe pedem resposta: vêm ligados. Transmissões, aulas, grupos e stories, só se a pessoa marcar.
DEFAULT_TOPICS = ("amizade", "conversa", "oracao", "grupos", "cursos", "eventos", "mencoes")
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
    # Menções e convites para a equipe chegaram depois: entram uma vez para quem já tinha preferências,
    # menos para quem desmarcou todos os assuntos (a pessoa disse que não quer nenhum).
    if "has_mentions" not in {r[1] for r in db.execute("PRAGMA table_info(social_mail_prefs)")}:
        db.execute("ALTER TABLE social_mail_prefs ADD COLUMN has_mentions INTEGER NOT NULL DEFAULT 1")
        db.execute("UPDATE social_mail_prefs SET topics=topics||',mencoes' WHERE topics<>'' AND instr(topics,'mencoes')=0")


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


# Avisos sem autor (actor_id nulo) que podem ir por e-mail: a frase começa pelo que aconteceu, nunca por "Alguém".
ACTORLESS = ("live_comecou", "curso_aula_nova", "evento_lembrete")


def _actorless_line(n):
    import events
    kind = n["kind"]
    if kind == "live_comecou":
        return f"A transmissão “{n['live_title']}” começou" if n.get("live_title") else "Uma transmissão que você acompanha começou"
    if kind == "curso_aula_nova":
        return f"O curso “{n['course_title']}” tem aula nova" if n.get("course_title") else "Um curso em que você se inscreveu tem aula nova"
    if kind == "evento_lembrete":
        if n.get("event_title"):
            when = f": {events.quando(n['event_starts'])}" if n.get("event_starts") else ""
            return f"Lembrete do evento que você confirmou, “{n['event_title']}”{when}"
        return "Um evento que você confirmou começa em menos de um dia"
    return "Você tem um aviso novo na comunidade"


def _line(n):
    import friends
    if n.get("actor_id") is None and n["kind"] in ACTORLESS:
        return _actorless_line(n)
    who = (n["name"] or "Alguém").split(" ")[0]
    what = friends.KIND_TEXT.get(n["kind"], "")
    where = f" {n['group_name']}" if n["group_name"] else ""
    return f"{who} {what}{where}"


def compose(db, user, items, token, base):
    """(assunto, texto) do e-mail. `items` são avisos com nome de quem fez e o texto do tipo."""
    import friends
    first = (user["name"] or "").split(" ")[0] or "Olá"
    def _text(n):
        if n["kind"].startswith("campanha"):         # aviso da arrecadação: a frase inteira vem de fund_notices
            import fund_notices
            return fund_notices.sentence(n)
        return _line(n)
    lines = [f"• {_text(n)}" for n in items[:12]]
    if len(items) > 12:
        lines.append(f"• e mais {len(items) - 12} aviso{'s' if len(items) - 12 > 1 else ''}")
    count = len(items)
    if count == 1 and items[0]["kind"].startswith("campanha"):
        subject = _text(items[0]).rstrip(".")
    elif count == 1 and items[0].get("actor_id") is None and items[0]["kind"] in ACTORLESS:
        subject = _actorless_line(items[0])
    elif count == 1 and items[0]["name"]:
        subject = f"{items[0]['name'].split(' ')[0]} {friends.KIND_TEXT.get(items[0]['kind'], '')}"
    else:
        subject = f"{count} novidades na comunidade"
    text = (f"{first}, veja o que aconteceu na comunidade da Bíblia de Bolso:\n\n" + "\n".join(lines) +
            f"\n\nVer tudo: {base}/comunidade/avisos\n\n—\n"
            f"Você recebe este e-mail porque participa da comunidade. Mudar a frequência: {base}/comunidade/perfil#avisos-email\n"
            f"Parar de receber: {base}/comunidade/email/sair/{token}")
    return subject[:120], text


def _send(to, subject, text, unsubscribe, html=None):
    key, sender = os.environ.get("RESEND_API_KEY"), os.environ.get("PASSWORD_EMAIL_FROM")
    if not key or not sender or os.environ.get("HOMOLOGACAO") == "1" or os.environ.get("STAGING") == "1":
        return False
    body = {"from": sender, "to": [to], "subject": subject, "text": text,
            "headers": {"List-Unsubscribe": f"<{unsubscribe}>", "List-Unsubscribe-Post": "List-Unsubscribe=One-Click"}}
    if html:
        body["html"] = html             # o texto vai junto: quem não abre HTML lê o mesmo e-mail
    try:
        response = requests.post("https://api.resend.com/emails", headers={"Authorization": f"Bearer {key}"},
                                 json=body,
                                 timeout=(4, 10), allow_redirects=False)
        return response.status_code == 200
    except requests.RequestException:
        return False


def _still_worth_it(now):
    """Condição SQL sobre `n`: o aviso ainda faz sentido num e-mail. A transmissão continua no ar, o curso publicado,
    o evento por vir (e o lembrete não saiu por e-mail na hora), o convite para a equipe sem resposta, o story no ar.
    Os outros tipos passam sempre. `now` é um inteiro nosso, por isso entra direto no texto."""
    now = int(now)
    return f"""(CASE n.kind
        WHEN 'live_comecou' THEN EXISTS (SELECT 1 FROM lives l WHERE l.id=n.ref AND l.status='ao_vivo')
        WHEN 'curso_aula_nova' THEN EXISTS (SELECT 1 FROM courses c WHERE c.id=n.ref AND c.status='publicado')
        WHEN 'evento_lembrete' THEN EXISTS (SELECT 1 FROM events e JOIN event_rsvps r ON r.event_id=e.id AND r.user_id=n.user_id
                                           WHERE e.id=n.ref AND e.cancelled=0 AND e.hidden=0 AND e.starts_at>{now}
                                           AND r.status='vou' AND r.reminded=2)
        WHEN 'equipe_convite' THEN EXISTS (SELECT 1 FROM staff_members m WHERE m.group_id=n.ref AND m.user_id=n.user_id AND m.status='convidado')
        WHEN 'story_mencao' THEN EXISTS (SELECT 1 FROM stories s WHERE s.id=n.ref AND s.hidden=0 AND s.expires>{now})
        ELSE 1 END)"""


def _topics_sql(topics_expr):
    """Condição SQL: o tipo de `n` está num dos assuntos da lista separada por vírgulas em `topics_expr`.
    Chaves e tipos são constantes deste arquivo, não vêm de quem usa o site."""
    parts = [f"(instr(',' || {topics_expr} || ',', ',{key},')>0 AND n.kind IN ({','.join(repr(k) for k in kinds)}))"
             for key, (_label, kinds) in TOPICS.items() if kinds]
    return "(" + " OR ".join(parts) + ")"


def pending_for(db, user_id, p, now):
    kinds = [k for t in p["topic_set"] if t in TOPICS for k in TOPICS[t][1]]
    if not kinds:
        return []
    marks = ",".join("?" * len(kinds))
    return [dict(r) for r in db.execute(f"""SELECT n.id, n.kind, n.ref, n.actor_id, COALESCE(NULLIF(pr.display_name,''), u.name) AS name, gr.name AS group_name,
                                                   lv.title AS live_title, co.title AS course_title, ev.title AS event_title, ev.starts_at AS event_starts,
                                                   fc.title AS campaign_title, fg.name AS campaign_church, fl.cents AS digest_cents, fl.key AS digest_key
                                            FROM notifications n LEFT JOIN users u ON u.id=n.actor_id LEFT JOIN user_profiles pr ON pr.user_id=n.actor_id
                                            LEFT JOIN groups gr ON (n.kind LIKE 'grupo%' OR n.kind LIKE 'igreja%' OR n.kind LIKE 'equipe%') AND gr.id=n.ref
                                            LEFT JOIN lives lv ON n.kind LIKE 'live%' AND lv.id=n.ref
                                            LEFT JOIN courses co ON n.kind LIKE 'curso%' AND co.id=n.ref
                                            LEFT JOIN events ev ON n.kind LIKE 'evento%' AND ev.id=n.ref
                                            LEFT JOIN fund_campaigns fc ON n.kind LIKE 'campanha%' AND fc.id=n.ref LEFT JOIN groups fg ON fg.id=fc.group_id
                                            LEFT JOIN fund_notice_log fl ON n.kind='campanha_encerrada' AND fl.id=n.ref2
                                            WHERE n.user_id=? AND n.read_at IS NULL AND n.id>? AND n.created<=? AND n.kind IN ({marks})
                                            AND {_still_worth_it(now)}
                                            ORDER BY n.id DESC LIMIT 50""", (user_id, p["last_seen_id"], now - QUIET, *kinds))]


def _oldest_birthdate_allowed():
    """Data de nascimento mais recente de quem já tem a idade mínima da comunidade (texto AAAA-MM-DD, como em social_prefs)."""
    import friends
    from datetime import date
    today = date.today()
    try:
        return today.replace(year=today.year - friends.MIN_AGE).isoformat()
    except ValueError:                       # 29 de fevereiro
        return today.replace(year=today.year - friends.MIN_AGE, day=28).isoformat()


def due_people(db, now, limit=None):
    """Quem está na vez e tem o que receber, de quem recebeu há mais tempo para quem recebeu agora há pouco.
    Tudo o que decide se sai um e-mail (frequência, assuntos, avisos que ainda valem) fica aqui no SQL, para que
    um lote de contas sem nada a mandar não tome o lugar de quem tem."""
    local = datetime.fromtimestamp(now, _brt())
    modes = ["imediato"] + (["diario"] if local.hour >= 8 else []) + (["semanal"] if local.weekday() == 0 and local.hour >= 8 else [])
    marks = ",".join("?" * len(modes))
    defaults = ",".join(DEFAULT_TOPICS)
    return db.execute(f"""SELECT u.id, u.name, u.email FROM social_prefs sp
                          JOIN users u ON u.id=sp.user_id AND u.disabled=0 AND COALESCE(u.email,'')<>''
                          LEFT JOIN social_mail_prefs sm ON sm.user_id=u.id
                          WHERE sp.birthdate IS NOT NULL AND sp.birthdate<=?
                          AND COALESCE(sm.mode, ?) IN ({marks})
                          AND COALESCE(sm.last_sent, 0) <= CASE COALESCE(sm.mode, ?) WHEN 'imediato' THEN ? WHEN 'diario' THEN ? ELSE ? END
                          AND EXISTS (SELECT 1 FROM notifications n WHERE n.user_id=u.id AND n.read_at IS NULL
                                      AND n.created<=? AND n.created>? AND n.id>COALESCE(sm.last_seen_id, 0)
                                      AND {_topics_sql(f"COALESCE(sm.topics, '{defaults}')")} AND {_still_worth_it(now)})
                          ORDER BY COALESCE(sm.last_sent, 0), u.id LIMIT ?""",
                      (_oldest_birthdate_allowed(), DEFAULT_MODE, *modes, DEFAULT_MODE, now - 15 * 60, now - 20 * 3600, now - 6 * 86400,
                       now - QUIET, now - 8 * 86400, limit or BATCH)).fetchall()


def flush(send=None, now=None):
    """Manda os e-mails devidos. Devolve quantos saíram. `send` permite testar sem rede."""
    import friends
    db = get_db()
    now = now or _now()
    send = send or _send
    base = (current_app.config.get("PUBLIC_BASE_URL") or "").rstrip("/")
    sent = 0
    # quem tem aviso sem ler, conta ativa e idade informada (a comunidade é 12+), na vez e com algo a mandar
    for person in due_people(db, now):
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
