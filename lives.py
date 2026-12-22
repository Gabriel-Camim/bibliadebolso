"""Transmissões ao vivo (YouTube) de páginas e igrejas: sala agendada antes, aviso a quem marcou interesse ou
presença, tela ao vivo com chat, moderação e reprise.

As rotas ficam no blueprint da comunidade (social.bp), então valem a idade mínima e a chave da comunidade.

Como funciona
  - A sala nasce 'agendada'. Vira 'ao_vivo' quando a equipe toca "Começar agora" ou sozinha, na primeira leitura
    depois do horário, se já tem link (UPDATE ... WHERE status='agendada': só quem mudou a linha avisa as pessoas).
  - O chat é por perguntas periódicas (sem conexão permanente). A resposta fica 2 s na memória por sala, então mil
    pessoas na mesma sala dividem as mesmas consultas. O servidor diz ao navegador de quanto em quanto tempo perguntar.
  - Todo limite (tamanho, frequência, link, repetição, silenciado, suspenso) é conferido aqui, nunca só no navegador.
"""
import re
import threading
import time
from datetime import datetime

from flask import Response, abort, flash, jsonify, redirect, render_template, request, url_for

import friends
import social
import staff
from accounts import _is_owner, current_user, login_required
from community import gate
from core import get_db
from events import BRT

bp = social.bp

STATUS = ("agendada", "ao_vivo", "encerrada", "cancelada")
MSG_MAX = 200
MSG_GAP = 3                 # segundos entre mensagens da mesma pessoa (ou o modo lento, se maior)
AMEN_GAP = 10
SLOW = (0, 15, 30, 60)
CHAT_MODES = {"todos": "Todos conversam", "membros": "Só membros conversam", "pausado": "Conversa pausada"}
PAGE = 30                   # mensagens que vêm no HTML
POLL_MAX = 50
REPLAY_MAX = 200
FLAGS_TO_HIDE = 3
STALE = 6 * 3600            # ao vivo há mais de 6 h sem ninguém encerrar: encerra na próxima leitura
WATCH_WINDOW = 90
DISPLAY_MAX = 400           # chat (até 301 cartões) + aba de oração (40) por janela
LIVES_PER_DAY = 10
PRAYER_MAX = 300
PRAYER_GAP = 300
DOW = ("Segunda", "Terça", "Quarta", "Quinta", "Sexta", "Sábado", "Domingo")
MONTHS = ("janeiro", "fevereiro", "março", "abril", "maio", "junho", "julho", "agosto", "setembro", "outubro", "novembro", "dezembro")
LINK_RE = re.compile(r"(https?://|www\.|\b[\w-]+\.(com|net|org|br|io|ly|me|app|tv|gg|link|site|online|xyz)\b)", re.I)

social.UPLOAD_ENDPOINTS.update({"social.live_new", "social.live_edit"})        # a capa passa do limite padrão de 1 MiB

_lock = threading.Lock()
_snap = {}                  # live_id -> (instante, contadores agregados); nunca inclui conteúdo
_seen = {}                  # (live_id, user_id) -> instante da última gravação de "assistindo"


def init(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS lives (
            id INTEGER PRIMARY KEY AUTOINCREMENT, group_id INTEGER NOT NULL REFERENCES groups(id) ON DELETE CASCADE,
            service_id INTEGER, title TEXT NOT NULL, description TEXT NOT NULL DEFAULT '', video_ref TEXT NOT NULL DEFAULT '',
            cover_media TEXT, starts_at INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'agendada' CHECK(status IN ('agendada','ao_vivo','encerrada','cancelada')),
            started_at INTEGER, ended_at INTEGER, access TEXT NOT NULL DEFAULT 'aberto', chat_mode TEXT NOT NULL DEFAULT 'todos',
            slow_seconds INTEGER NOT NULL DEFAULT 0, pinned TEXT NOT NULL DEFAULT '', weekly INTEGER NOT NULL DEFAULT 0,
            amens INTEGER NOT NULL DEFAULT 0, post_id INTEGER, created_by INTEGER REFERENCES users(id) ON DELETE SET NULL, created INTEGER NOT NULL
        );
        CREATE INDEX IF NOT EXISTS lives_group ON lives(group_id, status, starts_at);
        CREATE INDEX IF NOT EXISTS lives_status ON lives(status, starts_at);
        CREATE TABLE IF NOT EXISTS live_interest (
            live_id INTEGER NOT NULL REFERENCES lives(id) ON DELETE CASCADE, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            mode TEXT NOT NULL DEFAULT 'online', seen_at INTEGER, created INTEGER NOT NULL, msg_at INTEGER NOT NULL DEFAULT 0,
            amen_at INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(live_id, user_id)
        );
        CREATE TABLE IF NOT EXISTS live_messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT, live_id INTEGER NOT NULL REFERENCES lives(id) ON DELETE CASCADE,
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, kind TEXT NOT NULL DEFAULT 'msg', body TEXT NOT NULL,
            post_id INTEGER, deleted_by INTEGER, created INTEGER NOT NULL, hidden_at INTEGER, flags INTEGER NOT NULL DEFAULT 0,
            cleared INTEGER NOT NULL DEFAULT 0
        );
        CREATE INDEX IF NOT EXISTS live_messages_live ON live_messages(live_id, id);
        CREATE INDEX IF NOT EXISTS live_prayer_legacy ON live_messages(id) WHERE kind='oracao' AND body!='';
        CREATE TABLE IF NOT EXISTS live_mutes (
            group_id INTEGER NOT NULL REFERENCES groups(id) ON DELETE CASCADE, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            until INTEGER NOT NULL DEFAULT 0, by_user INTEGER REFERENCES users(id) ON DELETE SET NULL, created INTEGER NOT NULL,
            PRIMARY KEY(group_id, user_id)
        );
        CREATE TABLE IF NOT EXISTS live_flags (
            message_id INTEGER NOT NULL REFERENCES live_messages(id) ON DELETE CASCADE, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            created INTEGER NOT NULL, PRIMARY KEY(message_id, user_id)
        );
    """)
    if "live_id" not in {r["name"] for r in db.execute("PRAGMA table_info(posts)")}:      # publicação que anuncia a transmissão
        db.execute("ALTER TABLE posts ADD COLUMN live_id INTEGER")
    if "live_alert" not in {r["name"] for r in db.execute("PRAGMA table_info(group_members)")}:   # avisar em todas as transmissões
        db.execute("ALTER TABLE group_members ADD COLUMN live_alert INTEGER NOT NULL DEFAULT 0")
    # bancos que já tinham as tabelas da base, sem as colunas do chat
    have = {r["name"] for r in db.execute("PRAGMA table_info(live_interest)")}
    for column in ("msg_at", "amen_at"):
        if column not in have:
            db.execute(f"ALTER TABLE live_interest ADD COLUMN {column} INTEGER NOT NULL DEFAULT 0")
    have = {r["name"] for r in db.execute("PRAGMA table_info(live_messages)")}
    for column, ddl in (("hidden_at", "INTEGER"), ("flags", "INTEGER NOT NULL DEFAULT 0"), ("cleared", "INTEGER NOT NULL DEFAULT 0")):
        if column not in have:
            db.execute(f"ALTER TABLE live_messages ADD COLUMN {column} {ddl}")
    # Arrecadação, etapa 12: a campanha da igreja que a equipe fixou na transmissão (fund_map.live_pin).
    if "fund_campaign_id" not in {r["name"] for r in db.execute("PRAGMA table_info(lives)")}:
        db.execute("ALTER TABLE lives ADD COLUMN fund_campaign_id INTEGER")

    # O texto privado existe apenas na publicação. Limpeza idempotente de cópias antigas.
    db.execute("UPDATE live_messages SET body='' WHERE kind='oracao' AND body!=''")


def _now():
    return int(time.time())


# ───────── datas em português (horário de Brasília)
def _hour(d):
    return f"{d.hour}h{d.minute:02d}" if d.minute else f"{d.hour}h"


def when_long(ts):
    """'Domingo, 21 de dezembro, 19h'."""
    d = datetime.fromtimestamp(int(ts), BRT)
    return f"{DOW[d.weekday()]}, {d.day} de {MONTHS[d.month - 1]}, {_hour(d)}"


def when_short(ts, now=None):
    """'Hoje, 19h', 'Amanhã, 19h', 'Domingo, 19h' (nos próximos 6 dias) ou '21 de dezembro, 19h'."""
    d = datetime.fromtimestamp(int(ts), BRT)
    today = datetime.fromtimestamp(now or _now(), BRT).date()
    days = (d.date() - today).days
    if days == 0:
        return f"Hoje, {_hour(d)}"
    if days == 1:
        return f"Amanhã, {_hour(d)}"
    if 1 < days < 7:
        return f"{DOW[d.weekday()]}, {_hour(d)}"
    return f"{d.day} de {MONTHS[d.month - 1]}, {_hour(d)}"


def starts_in(ts, now=None):
    """'Começa em 2 dias', 'Começa em 3 horas', 'Começa em 20 minutos' ou 'Está na hora'."""
    left = int(ts) - (now or _now())
    if left <= 0:
        return "Está na hora"
    if left >= 2 * 86400:
        return f"Começa em {left // 86400} dias"
    if left >= 86400:
        return "Começa amanhã" if datetime.fromtimestamp(int(ts), BRT).date().toordinal() - datetime.fromtimestamp(now or _now(), BRT).date().toordinal() == 1 else "Começa em 1 dia"
    if left >= 2 * 3600:
        return f"Começa em {left // 3600} horas"
    if left >= 3600:
        return "Começa em 1 hora"
    minutes = max(1, left // 60)
    return f"Começa em {minutes} minuto{'s' if minutes != 1 else ''}"


def _clock(ts):
    d = datetime.fromtimestamp(int(ts), BRT)
    return f"{d.hour:02d}:{d.minute:02d}"


def youtube_ref(url):
    """Referência 'video:yt:CÓDIGO' de um link do YouTube (watch?v=, youtu.be/, /live/, /embed/, /shorts/). Só YouTube."""
    from shop import video_ref
    try:
        ref = video_ref(url)
    except ValueError:
        raise ValueError("Não encontrei o vídeo nesse link. Cole o link da transmissão no YouTube.")
    if not ref.startswith("video:yt:"):
        raise ValueError("Use um link do YouTube para a transmissão.")
    return ref


def youtube_url(ref):
    return "https://www.youtube.com/watch?v=" + ref[9:] if ref else ""


def embed_url(ref):
    return "https://www.youtube-nocookie.com/embed/" + ref[9:] if ref and ref.startswith("video:yt:") else ""


# ───────── leitura
_LIVE = """SELECT l.*, g.name AS group_name, g.slug AS group_slug, g.kind AS group_kind, g.privacy AS group_privacy, g.hidden AS group_hidden,
           d.cover_media AS group_cover FROM lives l JOIN groups g ON g.id=l.group_id LEFT JOIN group_details d ON d.group_id=l.group_id"""


def _load(db, live_id, user=None):
    row = db.execute(_LIVE + " WHERE l.id=?", (live_id,)).fetchone()
    if row is None or (row["group_hidden"] and not (user and _is_owner(user))):
        abort(404)
    return dict(row)


def _viewer(db, live, user):
    """O que esta pessoa é para a sala, numa consulta: segue a página, é membro da igreja, marcou interesse, está silenciada."""
    blank = {"follows": False, "alert": 0, "church": False, "is_church": False, "mode": "", "mute_until": None, "muted": False}
    if not user:
        return blank
    gid, uid = live["group_id"], user["id"]
    row = db.execute("""SELECT (SELECT live_alert FROM group_members WHERE group_id=? AND user_id=?) AS alert,
                               (SELECT 1 FROM church_members WHERE group_id=? AND user_id=? AND status='ativo') AS church,
                               (SELECT 1 FROM church_profiles WHERE group_id=?) AS is_church,
                               (SELECT mode FROM live_interest WHERE live_id=? AND user_id=?) AS mode,
                               (SELECT until FROM live_mutes WHERE group_id=? AND user_id=?) AS mute_until""",
                     (gid, uid, gid, uid, gid, live["id"], uid, gid, uid)).fetchone()
    until = row["mute_until"]
    return {"follows": row["alert"] is not None, "alert": row["alert"] or 0, "church": bool(row["church"]), "is_church": bool(row["is_church"]),
            "mode": row["mode"] or "", "mute_until": until, "muted": until is not None and (until == 0 or until > _now())}


def _allowed(live, viewer, perms, user):
    """Pode assistir e ler a conversa. Sala 'só membros': membros confirmados da igreja (ou quem segue, se a página não é igreja)."""
    if perms or (user and _is_owner(user)):
        return True
    if live["group_privacy"] != "publica" and not viewer["follows"]:
        return False
    if live["access"] == "membros":
        return viewer["church"] or (not viewer["is_church"] and viewer["follows"])
    return True


def _open(db, live_id):
    """Sala, pessoa, permissões e se ela pode entrar. Grupo secreto não existe para quem é de fora."""
    user = current_user()
    live = _load(db, live_id, user)
    perms = staff.perms(db, live["group_id"], user)
    viewer = _viewer(db, live, user)
    if live["group_privacy"] == "secreta" and not perms and not viewer["follows"]:
        abort(404)
    if live["status"] == "cancelada" and "lives" not in perms:
        abort(404)
    return live, user, perms, viewer, _allowed(live, viewer, perms, user)


def _forget(live_id):
    """Depois de qualquer escrita na sala, a próxima pergunta lê de novo (neste processo)."""
    with _lock:
        _snap.pop(live_id, None)


# ───────── mudanças de estado
def _notify_start(db, live):
    """Um INSERT ... SELECT: quem marcou interesse nesta sala e quem pediu aviso de todas as transmissões da página,
    sem repetir a pessoa. Em sala só para membros, o aviso geral só vai para membros da igreja."""
    only_members = ""
    if live["access"] == "membros":
        only_members = " AND (m.user_id IN (SELECT user_id FROM church_members WHERE group_id=m.group_id AND status='ativo') OR NOT EXISTS (SELECT 1 FROM church_profiles WHERE group_id=m.group_id))"
    db.execute(f"""INSERT INTO notifications(user_id,kind,actor_id,ref,created)
                   SELECT x.uid, 'live_comecou', NULL, ?, ? FROM (
                       SELECT user_id AS uid FROM live_interest WHERE live_id=? AND mode IN ('online','presencial')
                       UNION SELECT m.user_id FROM group_members m WHERE m.group_id=? AND m.live_alert=1{only_members}
                   ) x JOIN users u ON u.id=x.uid AND u.disabled=0""", (live["id"], _now(), live["id"], live["group_id"]))
    return [r["user_id"] for r in db.execute("SELECT user_id FROM notifications WHERE kind='live_comecou' AND ref=?", (live["id"],))]


def _start(db, live, actor=None):
    """Põe a sala ao vivo. Só vale para quem conseguiu mudar a linha; devolve True nesse caso."""
    if not live["video_ref"]:
        return False
    now = _now()
    with db:
        changed = db.execute("UPDATE lives SET status='ao_vivo', started_at=? WHERE id=? AND status='agendada' AND video_ref!=''", (now, live["id"])).rowcount > 0
        if changed:
            told = _notify_start(db, live)
            staff.log(db, live["group_id"], actor, "Transmissão começada", live["title"])
    if changed:
        for uid in told:
            friends._unread_cache.pop(uid, None)
        live.update(status="ao_vivo", started_at=now)
        _forget(live["id"])
    return changed


def _end(db, live, actor=None, started=True):
    """Encerra. Se a sala é de toda semana, a próxima nasce aqui (mesmo título e capa, sem link, 7 dias depois)."""
    now = _now()
    with db:
        changed = db.execute("UPDATE lives SET status='encerrada', ended_at=?, started_at=COALESCE(started_at, ?) WHERE id=? AND status IN ('ao_vivo','agendada')",
                             (now, live["starts_at"] if started and live["video_ref"] else None, live["id"])).rowcount > 0
        if changed:
            staff.log(db, live["group_id"], actor, "Transmissão encerrada", live["title"])
            if live["weekly"]:
                nxt = live["starts_at"] + 7 * 86400
                while nxt <= now:
                    nxt += 7 * 86400
                cur = db.execute("""INSERT INTO lives(group_id,service_id,title,description,cover_media,starts_at,access,weekly,created_by,created)
                                    VALUES(?,?,?,?,?,?,?,1,?,?)""", (live["group_id"], live["service_id"], live["title"], live["description"], live["cover_media"],
                                                                     nxt, live["access"], live["created_by"], now))
                author = (actor["id"] if actor else None) or live["created_by"]
                if author:
                    post_id = staff.autopost(db, live["group_id"], "live", author, _announce(live["title"], nxt), live_id=cur.lastrowid)
                    if post_id:
                        db.execute("UPDATE lives SET post_id=? WHERE id=?", (post_id, cur.lastrowid))
    if changed:
        live.update(status="encerrada", ended_at=now)
        _forget(live["id"])
    return changed


def _tick(db, live):
    """Passagens automáticas na leitura: começa no horário se já tem link; encerra o que ficou aberto por mais de 6 horas."""
    now = _now()
    if live["status"] == "agendada" and now >= live["starts_at"]:
        if now > live["starts_at"] + STALE:
            _end(db, live)                       # passou do dia e ninguém começou: sai da lista de próximas
        elif live["video_ref"]:
            _start(db, live)
    elif live["status"] == "ao_vivo" and now > (live["started_at"] or live["starts_at"]) + STALE:
        _end(db, live)
    return live


def _announce(title, starts_at):
    return f"Transmissão ao vivo: {title}. {when_long(starts_at)}."


# ───────── o que o resto do site lê
def cards(db, live_ids):
    """{id: resumo} das transmissões citadas em publicações do feed, numa consulta só. O cartão mostra o estado atual."""
    if not live_ids:
        return {}
    marks = ",".join("?" * len(live_ids))
    now = _now()
    out = {}
    for r in db.execute(f"""SELECT l.id, l.title, l.status, l.starts_at, l.video_ref, COALESCE(l.cover_media, d.cover_media) AS cover_media,
                                   g.name AS group_name, g.slug AS group_slug
                            FROM lives l JOIN groups g ON g.id=l.group_id AND g.hidden=0 LEFT JOIN group_details d ON d.group_id=l.group_id
                            WHERE l.id IN ({marks}) AND l.status!='cancelada'""", list(live_ids)):
        card = dict(r)
        card["has_video"] = bool(card.pop("video_ref"))
        card["when"] = when_long(r["starts_at"])
        card["state"] = {"ao_vivo": "Ao vivo agora", "encerrada": "Reprise" if card["has_video"] else "Encerrada"}.get(r["status"], when_short(r["starts_at"], now))
        out[r["id"]] = card
    return out


def page_strip(db, group_id, user):
    """A transmissão que a página do grupo deve mostrar no topo: a que está ao vivo, senão a próxima agendada. None se não há."""
    now = _now()
    row = db.execute("""SELECT l.id, l.group_id, l.title, l.status, l.starts_at, l.started_at, l.video_ref, l.weekly, l.service_id, l.description,
                               l.cover_media, l.access, l.created_by,
                               (SELECT mode FROM live_interest WHERE live_id=l.id AND user_id=?) AS mine
                        FROM lives l WHERE l.group_id=? AND (l.status='ao_vivo' OR (l.status='agendada' AND l.starts_at>?))
                        ORDER BY (l.status='ao_vivo') DESC, l.starts_at LIMIT 1""", (user["id"] if user else 0, group_id, now - STALE)).fetchone()
    if row is None:
        return None
    live = _tick(db, dict(row))
    if live["status"] not in ("ao_vivo", "agendada"):
        return None
    on = live["status"] == "ao_vivo"
    return {"id": live["id"], "title": live["title"], "live": on, "starts_at": live["starts_at"], "when": when_short(live["starts_at"], now),
            "mine": live["mine"] or "", "label": "AO VIVO AGORA" if on else when_short(live["starts_at"], now),
            "action": "Assistir" if on else ("Ver transmissão" if live["mine"] else "Quero assistir")}


def live_now(db, group_ids):
    """Dos grupos dados, quais têm transmissão ao vivo neste momento (para o selo no diretório de igrejas)."""
    ids = list(group_ids or ())
    if not ids:
        return set()
    marks = ",".join("?" * len(ids))
    return {r["group_id"] for r in db.execute(f"SELECT DISTINCT group_id FROM lives WHERE status='ao_vivo' AND started_at>? AND group_id IN ({marks})",
                                              (_now() - STALE, *ids))}


# ───────── lista e formulário
@bp.get("/comunidade/g/<slug>/ao-vivo")
def live_list(slug):
    """Transmissões da página: ao vivo, agendadas e reprises. A equipe com a permissão 'lives' vê o botão de agendar."""
    gate()
    db = get_db()
    user = current_user()
    g = social._group(db, slug)
    perms = staff.perms(db, g["id"], user)
    member = social._member(db, g["id"], user)
    if g["privacy"] != "publica" and not member and not perms:
        abort(404)
    now = _now()
    rows = [dict(r) for r in db.execute(_LIVE + """ WHERE l.group_id=? AND l.status!='cancelada'
                                                   ORDER BY (l.status='encerrada'), CASE WHEN l.status='encerrada' THEN -l.starts_at ELSE l.starts_at END LIMIT 60""", (g["id"],))]
    on, soon, past = [], [], []
    for live in rows:
        _tick(db, live)
        live["when"] = when_long(live["starts_at"] if live["status"] == "agendada" else live["started_at"] or live["starts_at"])
        live["cover"] = live["cover_media"] or live["group_cover"]
        if live["status"] == "ao_vivo":
            on.append(live)
        elif live["status"] == "agendada":
            live["soon"] = starts_in(live["starts_at"], now)
            soon.append(live)
        elif live["video_ref"] and len(past) < 30:
            past.append(live)
    return render_template("live_list.html", grp=g, on=on, soon=soon, past=past, can_schedule="lives" in perms, section=social.group_section(get_db(), g))


def _services(db, group_id):
    import churches
    return [{"id": r["id"], "name": f"{churches.WEEKDAYS[r['weekday']]}, {r['time']} · {r['label'] or churches.SERVICE_KINDS.get(r['kind'], 'Culto')}"}
            for r in db.execute("SELECT id, weekday, time, kind, label FROM church_services WHERE group_id=? ORDER BY weekday, time", (group_id,))]


def _from_form(form, services, base=None):
    """Campos conferidos do formulário. Levanta ValueError com a frase para a pessoa."""
    v = {"title": social._text(form.get("title"), 90).replace("\n", " "), "description": social._text(form.get("description"), 1200),
         "date": (form.get("date") or "").strip()[:10], "time": (form.get("time") or "").strip()[:5], "link": (form.get("link") or "").strip()[:300],
         "weekly": 1 if form.get("weekly") else 0, "access": "membros" if form.get("access") == "membros" else "aberto",
         "service_id": form.get("service_id", type=int)}
    if v["service_id"] not in {s["id"] for s in services}:
        v["service_id"] = None
    problem = None
    if len(v["title"]) < 3:
        problem = "Dê um título à transmissão (pelo menos 3 letras)."
    starts_at = base["starts_at"] if base else None
    if not base or base["status"] == "agendada":
        try:
            starts_at = int(datetime.strptime(f"{v['date']} {v['time']}", "%Y-%m-%d %H:%M").replace(tzinfo=BRT).timestamp())
        except ValueError:
            problem = problem or "Informe a data e a hora da transmissão."
        else:
            if starts_at < _now() - 3600 and not (base and base["starts_at"] == starts_at):
                problem = problem or "Essa data já passou."
            elif starts_at > _now() + 400 * 86400:
                problem = problem or "Só é possível agendar para os próximos 12 meses."
    ref = ""
    if v["link"]:
        try:
            ref = youtube_ref(v["link"])
        except ValueError as error:
            problem = problem or str(error)
    if problem:
        raise _FormError(problem, v)
    v.update(starts_at=starts_at, video_ref=ref)
    return v


class _FormError(ValueError):
    def __init__(self, message, values):
        super().__init__(message)
        self.values = values


def _blank(db, group_id):
    from datetime import timedelta
    day = datetime.now(BRT) + timedelta(days=1)
    return {"title": "", "description": "", "date": day.strftime("%Y-%m-%d"), "time": "19:00", "link": "", "weekly": 0, "access": "aberto", "service_id": None}


def _cover(db, user):
    upload = request.files.get("capa")
    if upload and upload.filename:
        ids = social.save_photos(db, user["id"], [upload], 1920)
        return ids[0] if ids else None
    return None


@bp.route("/comunidade/g/<slug>/ao-vivo/nova", methods=["GET", "POST"])
@login_required
def live_new(slug):
    gate()
    db = get_db()
    user = current_user()
    g = social._group(db, slug)
    staff.require(db, g["id"], user, "lives")
    services = _services(db, g["id"])
    values = _blank(db, g["id"])
    if request.method == "POST":
        try:
            values = _from_form(request.form, services)
            if user["disabled"]:
                abort(403)
            if social._throttle("lives", user["id"], "created_by", LIVES_PER_DAY):
                raise _FormError("Você já agendou transmissões demais hoje. Tente amanhã.", values)
            with db:
                cover = _cover(db, user)
                now = _now()
                cur = db.execute("""INSERT INTO lives(group_id,service_id,title,description,video_ref,cover_media,starts_at,access,weekly,created_by,created)
                                    VALUES(?,?,?,?,?,?,?,?,?,?,?)""", (g["id"], values["service_id"], values["title"], values["description"], values["video_ref"],
                                                                       cover, values["starts_at"], values["access"], values["weekly"], user["id"], now))
                live_id = cur.lastrowid
                post_id = staff.autopost(db, g["id"], "live", user["id"], _announce(values["title"], values["starts_at"]), live_id=live_id)
                if post_id:
                    db.execute("UPDATE lives SET post_id=? WHERE id=?", (post_id, live_id))
                # quem pediu aviso de todas as transmissões da página fica sabendo da nova sala
                only = ("" if values["access"] != "membros" else
                        " AND (m.user_id IN (SELECT user_id FROM church_members WHERE group_id=m.group_id AND status='ativo') OR NOT EXISTS (SELECT 1 FROM church_profiles WHERE group_id=m.group_id))")
                db.execute(f"""INSERT INTO notifications(user_id,kind,actor_id,ref,created)
                               SELECT m.user_id, 'live_agendada', NULL, ?, ? FROM group_members m JOIN users u ON u.id=m.user_id AND u.disabled=0
                               WHERE m.group_id=? AND m.live_alert=1 AND m.user_id!=?{only}""", (live_id, now, g["id"], user["id"]))
                told = [r["user_id"] for r in db.execute("SELECT user_id FROM notifications WHERE kind='live_agendada' AND ref=?", (live_id,))]
                staff.log(db, g["id"], user, "Transmissão agendada", values["title"])
        except _FormError as problem:
            flash(str(problem))
            return render_template("live_form.html", grp=g, v=problem.values, services=services, live=None, section="grupos", cover_hint=social.COVER_HINT), 400
        except ValueError as problem:           # foto recusada
            flash(str(problem))
            return render_template("live_form.html", grp=g, v=values, services=services, live=None, section="grupos", cover_hint=social.COVER_HINT), 400
        for uid in told:
            friends._unread_cache.pop(uid, None)
        flash("Transmissão agendada." if values["video_ref"] else "Transmissão agendada. Cole o link do YouTube quando tiver.")
        return redirect(url_for("social.live_room", live_id=live_id), code=303)
    return render_template("live_form.html", grp=g, v=values, services=services, live=None, section="grupos", cover_hint=social.COVER_HINT)


@bp.route("/comunidade/ao-vivo/<int:live_id>/editar", methods=["GET", "POST"])
@login_required
def live_edit(live_id):
    gate()
    db = get_db()
    user = current_user()
    live = _load(db, live_id, user)
    staff.require(db, live["group_id"], user, "lives")
    if live["status"] == "cancelada":
        abort(404)
    g = {"id": live["group_id"], "name": live["group_name"], "slug": live["group_slug"]}
    services = _services(db, live["group_id"])
    d = datetime.fromtimestamp(live["starts_at"], BRT)
    values = {"title": live["title"], "description": live["description"], "date": d.strftime("%Y-%m-%d"), "time": d.strftime("%H:%M"),
              "link": youtube_url(live["video_ref"]), "weekly": live["weekly"], "access": live["access"], "service_id": live["service_id"]}
    if request.method == "POST":
        try:
            values = _from_form(request.form, services, base=live)
            if live["status"] == "ao_vivo" and not values["video_ref"]:
                raise _FormError("A transmissão está ao vivo. Ela precisa de um link do YouTube.", values)
            with db:
                cover = _cover(db, user) or (None if request.form.get("sem_capa") else live["cover_media"])
                db.execute("""UPDATE lives SET title=?, description=?, video_ref=?, cover_media=?, starts_at=?, access=?, weekly=?, service_id=? WHERE id=?""",
                           (values["title"], values["description"], values["video_ref"], cover, values["starts_at"], values["access"], values["weekly"],
                            values["service_id"], live_id))
                if live["post_id"] and live["status"] == "agendada":
                    db.execute("UPDATE posts SET body=? WHERE id=? AND live_id=?", (_announce(values["title"], values["starts_at"]), live["post_id"], live_id))
        except _FormError as problem:
            flash(str(problem))
            return render_template("live_form.html", grp=g, v=problem.values, services=services, live=live, section="grupos", cover_hint=social.COVER_HINT), 400
        except ValueError as problem:
            flash(str(problem))
            return render_template("live_form.html", grp=g, v=values, services=services, live=live, section="grupos", cover_hint=social.COVER_HINT), 400
        _forget(live_id)
        flash("Transmissão atualizada.")
        return redirect(url_for("social.live_room", live_id=live_id), code=303)
    return render_template("live_form.html", grp=g, v=values, services=services, live=live, section="grupos", cover_hint=social.COVER_HINT)


# ───────── a sala
# O pedido não é uma segunda publicação. A projeção só existe enquanto a
# publicação canônica da mesma sala e autoria estiver visível para o leitor.
_MSG_FROM = """ FROM live_messages m JOIN lives l ON l.id=m.live_id
    JOIN users u ON u.id=m.user_id LEFT JOIN user_profiles pr ON pr.user_id=m.user_id
    LEFT JOIN posts p ON m.kind='oracao' AND p.id=m.post_id AND p.kind='oracao'
                      AND p.group_id=l.group_id AND p.user_id=m.user_id
    WHERE m.live_id=? AND m.deleted_by IS NULL
      AND NOT EXISTS (SELECT 1 FROM user_blocks k WHERE (k.blocker_id=? AND k.blocked_id=m.user_id)
                       OR (k.blocker_id=m.user_id AND k.blocked_id=?))
      AND (m.kind!='oracao' OR (p.id IS NOT NULL AND p.hidden=0
           AND EXISTS(SELECT 1 FROM groups g WHERE g.id=p.group_id AND g.hidden=0)
           AND """ + friends.VISIBLE_SQL + """))"""
_MSG_SELECT = """SELECT m.id, m.kind, CASE WHEN m.kind='oracao' THEN p.body ELSE m.body END AS body,
    m.post_id, m.user_id, m.created, m.flags, COALESCE(NULLIF(pr.display_name,''), u.name) AS name"""


def _scope(live_id, user):
    uid = user["id"] if user else 0
    return (live_id, uid, uid, *friends.visible_args(user))


def _msg(row):
    """A mensagem como o navegador recebe. O texto vai cru no JSON e entra na tela por textContent."""
    return {"id": row["id"], "kind": row["kind"], "body": row["body"], "post": row["post_id"], "uid": row["user_id"], "name": row["name"],
            "at": _clock(row["created"])}


def _messages(db, live_id, user, after=0, limit=PAGE):
    query = _MSG_SELECT + _MSG_FROM + " AND m.hidden_at IS NULL"
    args = _scope(live_id, user)
    if after:
        rows = db.execute(query + " AND m.id>? ORDER BY m.id LIMIT ?", (*args, after, limit)).fetchall()
    else:
        rows = reversed(db.execute(query + " ORDER BY m.id DESC LIMIT ?", (*args, limit)).fetchall())
    return [_msg(r) for r in rows]


def _counts(db, live_id):
    row = db.execute("""SELECT sum(mode='online') AS online, sum(mode='presencial') AS presencial, sum(seen_at>?) AS watching,
                               sum(seen_at IS NOT NULL) AS watched FROM live_interest WHERE live_id=?""", (_now() - WATCH_WINDOW, live_id)).fetchone()
    return {k: row[k] or 0 for k in ("online", "presencial", "watching", "watched")}


def _wait(watching):
    return 4000 if watching <= 150 else 6000 if watching <= 500 else 10000


def _mark_seen(db, live_id, user_id):
    """'Assistindo aqui': grava no máximo uma vez por minuto por pessoa."""
    now = _now()
    key = (live_id, user_id)
    with _lock:
        if now - _seen.get(key, 0) < 60:
            return
        if len(_seen) > 20000:
            _seen.clear()
        _seen[key] = now
    with db:
        db.execute("""INSERT INTO live_interest(live_id,user_id,mode,seen_at,created) VALUES(?,?,'',?,?)
                      ON CONFLICT(live_id,user_id) DO UPDATE SET seen_at=excluded.seen_at""", (live_id, user_id, now, now))


@bp.get("/comunidade/ao-vivo/<int:live_id>")
def live_room(live_id):
    gate()
    db = get_db()
    live, user, perms, viewer, allowed = _open(db, live_id)
    _tick(db, live)
    now = _now()
    on = live["status"] == "ao_vivo"
    ended = live["status"] == "encerrada"
    if on and allowed and user:
        _mark_seen(db, live_id, user["id"])
    counts = _counts(db, live_id)
    messages, prayers, muted, flagged, stats = [], [], [], [], None
    if allowed and (on or ended):
        messages = _messages(db, live_id, user, limit=PAGE if on else REPLAY_MAX)
        prayers = [dict(r) for r in db.execute(_MSG_SELECT + """,
                (SELECT count(*) FROM post_likes k WHERE k.post_id=p.id) AS prayed,
                EXISTS(SELECT 1 FROM post_likes k WHERE k.post_id=p.id AND k.user_id=?) AS mine"""
                + _MSG_FROM + " AND m.kind='oracao' AND m.hidden_at IS NULL ORDER BY m.id DESC LIMIT 40",
                (user["id"] if user else 0, *_scope(live_id, user)))]
    if "chat" in perms and (on or ended):
        muted = [dict(r) for r in db.execute("""SELECT x.user_id, x.until, COALESCE(NULLIF(pr.display_name,''), u.name) AS name FROM live_mutes x
                                                JOIN users u ON u.id=x.user_id LEFT JOIN user_profiles pr ON pr.user_id=x.user_id
                                                WHERE x.group_id=? AND (x.until=0 OR x.until>?)
                                                AND NOT EXISTS (SELECT 1 FROM user_blocks k WHERE (k.blocker_id=? AND k.blocked_id=x.user_id)
                                                             OR (k.blocker_id=x.user_id AND k.blocked_id=?))
                                                ORDER BY x.created DESC LIMIT 50""", (live["group_id"], now, user["id"], user["id"]))]
        flagged = [dict(r) for r in db.execute(_MSG_SELECT + _MSG_FROM + " AND m.hidden_at IS NOT NULL ORDER BY m.id DESC LIMIT 20", _scope(live_id, user))]
    if ended and perms:
        row = db.execute("SELECT count(*) AS messages, sum(m.kind='oracao') AS prayers" + _MSG_FROM + " AND m.hidden_at IS NULL", _scope(live_id, user)).fetchone()
        stats = {"watched": counts["watched"], "messages": (row["messages"] or 0) - (row["prayers"] or 0), "prayers": row["prayers"] or 0, "amens": live["amens"]}
    can_write, why = _may_write(db, live, user, perms, viewer) if on and allowed else (False, "")
    tab = request.args.get("aba") if request.args.get("aba") in ("oracao", "sobre") else "conversa"
    return render_template(
        "live_room.html", live=live, grp={"id": live["group_id"], "name": live["group_name"], "slug": live["group_slug"], "kind": live["group_kind"]},
        on=on, ended=ended, allowed=allowed, viewer=viewer, perms=perms, counts=counts, messages=messages, prayers=prayers, muted=muted, flagged=flagged,
        stats=stats, tab=tab, can_write=can_write, why=why, cover=live["cover_media"] or live["group_cover"], embed=embed_url(live["video_ref"]),
        when=when_long(live["starts_at"] if live["status"] in ("agendada", "cancelada") else live["started_at"] or live["starts_at"]), soon=starts_in(live["starts_at"], now), due=now >= live["starts_at"],
        show_counts=(counts["online"] + counts["presencial"] >= 5) or bool(perms), last_id=messages[-1]["id"] if messages else 0,
        wait=_wait(counts["watching"]), slow_options=SLOW, chat_modes=CHAT_MODES, video_url=youtube_url(live["video_ref"]),
        can_pray=bool(user) and allowed and (on or ended), section=social.group_section(db, {"id": live["group_id"]}), rail=False)


def _may_write(db, live, user, perms, viewer):
    """(pode escrever, frase que explica por que não). Conferido de novo a cada envio."""
    if not user:
        return False, "Entre na sua conta para conversar."
    if user["disabled"]:
        return False, "Sua conta não pode escrever aqui."
    import moderation
    ban = moderation.ban_of(db, user["id"])
    if ban:
        return False, moderation.ban_text(ban)
    if "chat" in perms or "lives" in perms:
        return True, ""
    if viewer["muted"]:
        return False, "A equipe pausou as suas mensagens."
    if live["chat_mode"] == "pausado":
        return False, "A equipe pausou a conversa."
    if live["chat_mode"] == "membros" and not (viewer["follows"] or viewer["church"]):
        return False, "Agora só membros desta página conversam."
    return True, ""


def _json():
    return request.headers.get("X-Requested-With") == "fetch"


def _reply(ok, message="", live_id=None, status=200, anchor="conversa", **extra):
    """Resposta de uma ação da sala: JSON para o script, ou aviso e volta para a sala sem ele."""
    if _json():
        return jsonify(ok=ok, message=message, **extra), status
    if message:
        flash(message)
    return redirect(url_for("social.live_room", live_id=live_id, _anchor=anchor), code=303)


def _poll_counts(db, live_id):
    now = time.monotonic()
    with _lock:
        hit = _snap.get(live_id)
        if hit and now - hit[0] < 2:
            return hit[1]
    counts = _counts(db, live_id)
    with _lock:
        if len(_snap) > 2000:
            _snap.clear()
        _snap[live_id] = (now, counts)
    return counts


def _withdrawn(db, live_id, user, ids, *, flagged=False):
    if not ids:
        return []
    marks = ",".join("?" for _ in ids)
    moderation = "IS NOT NULL" if flagged else "IS NULL"
    rows = db.execute("SELECT m.id" + _MSG_FROM + f" AND m.hidden_at {moderation} AND m.id IN ({marks})",
                      (*_scope(live_id, user), *ids))
    return sorted(ids.difference(r["id"] for r in rows))


def _snapshot(db, live, user, after, displayed, flagged, perms):
    live_id = live["id"]
    counts = _poll_counts(db, live_id)
    messages = _messages(db, live_id, user, after, POLL_MAX) if live["status"] == "ao_vivo" else []
    # Revalidar somente os cartões presentes na tela (inclusive na aba Oração).
    # Nenhum ID de terceiros é enumerado na remoção; desaparecimento pode ter
    # qualquer causa: bloqueio em outro dispositivo, moderação ou exclusão.
    gone = _withdrawn(db, live_id, user, displayed)
    gone_flags = _withdrawn(db, live_id, user, flagged, flagged=True) if "chat" in perms else sorted(flagged)
    return {"messages": messages, "gone": gone, "gone_flags": gone_flags, "last": messages[-1]["id"] if messages else after, "wait": _wait(counts["watching"]),
            "state": {"status": live["status"], "pinned": live["pinned"], "slow": live["slow_seconds"], "chat_mode": live["chat_mode"],
                      "amens": live["amens"], "watching": counts["watching"], "has_video": bool(live["video_ref"])}}


def _display_ids(raw, limit):
    if not raw:
        return set()
    parts = raw.split(",")
    if len(parts) > limit or any(not re.fullmatch(r"[0-9]{1,19}", x) for x in parts):
        abort(400)
    ids = {int(x) for x in parts}
    if max(ids) > 2**63 - 1:
        abort(400)
    return ids


@bp.get("/comunidade/ao-vivo/<int:live_id>/chat")
def live_poll(live_id):
    gate()
    db = get_db()
    live, user, perms, _, allowed = _open(db, live_id)
    if not allowed or live["status"] == "cancelada":
        abort(404)
    after = max(0, request.args.get("depois", 0, type=int) or 0)
    if after > 2**63 - 1:
        abort(400)
    displayed = _display_ids(request.args.get("tela", str(after) if after else ""), DISPLAY_MAX)
    flagged = _display_ids(request.args.get("equipe", ""), 20)
    data = _snapshot(db, _tick(db, live), user, after, displayed, flagged, perms)
    if user and data["state"]["status"] == "ao_vivo":
        _mark_seen(db, live_id, user["id"])
    response = jsonify(data)
    response.headers["Cache-Control"] = "private, no-store"
    return response


@bp.post("/comunidade/ao-vivo/<int:live_id>/chat")
@login_required
def live_say(live_id):
    gate()
    db = get_db()
    live, user, perms, viewer, allowed = _open(db, live_id)
    if not allowed:
        abort(404)
    if live["status"] != "ao_vivo":
        return _reply(False, "A conversa só abre durante a transmissão.", live_id, 409)
    ok, why = _may_write(db, live, user, perms, viewer)
    if not ok:
        return _reply(False, why, live_id, 403, muted=viewer["muted"])
    body = re.sub(r"\s+", " ", social._text(request.form.get("body"), 2000))
    if not body:
        return _reply(False, "Escreva uma mensagem.", live_id, 400)
    if len(body) > MSG_MAX:
        return _reply(False, f"A mensagem passa de {MSG_MAX} letras.", live_id, 400)
    team = "chat" in perms or "lives" in perms
    if not team and LINK_RE.search(body):
        return _reply(False, "Links não são aceitos na conversa.", live_id, 400)
    last = [r["body"].casefold() for r in db.execute("SELECT body FROM live_messages WHERE live_id=? AND user_id=? AND kind='msg' ORDER BY id DESC LIMIT 2", (live_id, user["id"]))]
    if len(last) == 2 and last[0] == last[1] == body.casefold():
        return _reply(False, "Você já mandou essa frase. Escreva outra coisa.", live_id, 429)
    gap = MSG_GAP if team else max(MSG_GAP, live["slow_seconds"])
    now = _now()
    with db:
        db.execute("INSERT OR IGNORE INTO live_interest(live_id,user_id,mode,created) VALUES(?,?,'',?)", (live_id, user["id"], now))
        # o intervalo é marcado numa escrita só: duas mensagens ao mesmo tempo não passam as duas
        if db.execute("UPDATE live_interest SET msg_at=?, seen_at=? WHERE live_id=? AND user_id=? AND msg_at<=?", (now, now, live_id, user["id"], now - gap)).rowcount == 0:
            wait = gap
            return _reply(False, f"Modo lento: uma mensagem a cada {wait} segundos." if gap > MSG_GAP else "Espere um instante antes de mandar outra.", live_id, 429, retry=wait)
        cur = db.execute("INSERT INTO live_messages(live_id,user_id,kind,body,created) VALUES(?,?,'msg',?,?)", (live_id, user["id"], body, now))
    _forget(live_id)
    name = db.execute("SELECT COALESCE(NULLIF(pr.display_name,''), u.name) AS name FROM users u LEFT JOIN user_profiles pr ON pr.user_id=u.id WHERE u.id=?", (user["id"],)).fetchone()["name"]
    return _reply(True, "", live_id, anchor="fim", item={"id": cur.lastrowid, "kind": "msg", "body": body, "post": None, "uid": user["id"], "name": name, "at": _clock(now)})


@bp.post("/comunidade/ao-vivo/<int:live_id>/amem")
@login_required
def live_amen(live_id):
    gate()
    db = get_db()
    live, user, perms, viewer, allowed = _open(db, live_id)
    if not allowed or live["status"] != "ao_vivo":
        return _reply(False, "O Amém vale durante a transmissão.", live_id, 409)
    if user["disabled"]:
        abort(403)
    now = _now()
    with db:
        db.execute("INSERT OR IGNORE INTO live_interest(live_id,user_id,mode,created) VALUES(?,?,'',?)", (live_id, user["id"], now))
        if db.execute("UPDATE live_interest SET amen_at=? WHERE live_id=? AND user_id=? AND amen_at<=?", (now, live_id, user["id"], now - AMEN_GAP)).rowcount == 0:
            return _reply(False, "", live_id, 429, amens=live["amens"])
        db.execute("UPDATE lives SET amens=amens+1 WHERE id=?", (live_id,))
    _forget(live_id)
    return _reply(True, "", live_id, amens=live["amens"] + 1)


@bp.post("/comunidade/ao-vivo/<int:live_id>/oracao")
@login_required
def live_pray(live_id):
    """Pedido de oração feito na sala: vira publicação kind='oracao' na página (mesmas regras de quem pode publicar lá)
    e um cartão na conversa."""
    gate()
    db = get_db()
    live, user, perms, viewer, allowed = _open(db, live_id)
    if not allowed or live["status"] not in ("ao_vivo", "encerrada"):
        abort(404)
    import group_setup
    import moderation
    import timeline
    if user["disabled"] or moderation.ban_of(db, user["id"]) or viewer["muted"]:
        return _reply(False, "Você não pode enviar pedidos aqui agora.", live_id, 403, anchor="oracao")
    group = db.execute("SELECT * FROM groups WHERE id=?", (live["group_id"],)).fetchone()
    member = social._member(db, group["id"], user)
    mode = group_setup.load(db, group["id"])["post_mode"]
    if not ("publicar" in perms or social._can_post(group, member, mode, viewer["church"])):
        return _reply(False, "Só membros desta página podem pedir oração aqui.", live_id, 403, anchor="oracao")
    body = social._text(request.form.get("body"), 2000)
    if len(body) < 3:
        return _reply(False, "Escreva o seu pedido.", live_id, 400, anchor="oracao")
    if len(body) > PRAYER_MAX:
        return _reply(False, f"O pedido passa de {PRAYER_MAX} letras.", live_id, 400, anchor="oracao")
    if LINK_RE.search(body) and not perms:
        return _reply(False, "Links não são aceitos no pedido.", live_id, 400, anchor="oracao")
    now = _now()
    if (social._throttle("posts", user["id"], "user_id", social.POSTS_PER_DAY)
            or db.execute("SELECT 1 FROM live_messages WHERE live_id=? AND user_id=? AND kind='oracao' AND created>?", (live_id, user["id"], now - PRAYER_GAP)).fetchone()):
        return _reply(False, "Você acabou de enviar um pedido. Espere alguns minutos.", live_id, 429, anchor="oracao")
    waiting = mode == "aprovacao" and not social._staff(member) and "publicar" not in perms
    with db:
        cur = db.execute("INSERT INTO posts(user_id,group_id,as_page,kind,body,created,audience,hidden) VALUES(?,?,0,'oracao',?,?,'publico',?)",
                         (user["id"], group["id"], body, now, 2 if waiting else 0))
        timeline.after_publish(db, cur.lastrowid, user, body, request.form, group, waiting)
        item = None
        if not waiting:
            mid = db.execute("INSERT INTO live_messages(live_id,user_id,kind,body,post_id,created) VALUES(?,?,'oracao','',?,?)",
                             (live_id, user["id"], cur.lastrowid, now)).lastrowid
            name = db.execute("SELECT COALESCE(NULLIF(pr.display_name,''), u.name) AS name FROM users u LEFT JOIN user_profiles pr ON pr.user_id=u.id WHERE u.id=?", (user["id"],)).fetchone()["name"]
            item = {"id": mid, "kind": "oracao", "body": body, "post": cur.lastrowid, "uid": user["id"], "name": name, "at": _clock(now)}
    _forget(live_id)
    return _reply(True, "Pedido enviado. A equipe aprova antes de aparecer." if waiting else "Pedido enviado. A igreja ora com você.", live_id, anchor="oracao", item=item)


# ───────── interesse, agenda
@bp.post("/comunidade/ao-vivo/<int:live_id>/interesse")
@login_required
def live_interest(live_id):
    gate()
    db = get_db()
    live, user, perms, viewer, allowed = _open(db, live_id)
    if not allowed:
        abort(404)
    action = request.form.get("acao")
    now = _now()
    message = ""
    with db:
        if action in ("online", "presencial") and live["status"] in ("agendada", "ao_vivo"):
            db.execute("""INSERT INTO live_interest(live_id,user_id,mode,created) VALUES(?,?,?,?)
                          ON CONFLICT(live_id,user_id) DO UPDATE SET mode=excluded.mode""", (live_id, user["id"], action, now))
            message = "Você será avisado quando começar."
        elif action == "desmarcar":
            db.execute("UPDATE live_interest SET mode='' WHERE live_id=? AND user_id=?", (live_id, user["id"]))
            message = "Desmarcado."
        elif action == "alerta" and viewer["follows"]:
            on = 1 if request.form.get("alerta") else 0
            db.execute("UPDATE group_members SET live_alert=? WHERE group_id=? AND user_id=?", (on, live["group_id"], user["id"]))
            message = "Você será avisado de todas as transmissões desta página." if on else "Aviso geral desligado."
    return _reply(True, message, live_id, anchor="aviso")


@bp.get("/comunidade/ao-vivo/<int:live_id>.ics")
def live_ics(live_id):
    """A transmissão para o calendário do celular."""
    gate()
    db = get_db()
    live, user, perms, viewer, allowed = _open(db, live_id)
    if not allowed or live["status"] != "agendada":
        abort(404)

    def esc(text):
        return (text or "").replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\r", "").replace("\n", "\\n")

    def utc(ts):
        return time.strftime("%Y%m%dT%H%M%SZ", time.gmtime(int(ts)))
    link = url_for("social.live_room", live_id=live_id, _external=True)
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Biblia de Bolso//Transmissoes//PT", "BEGIN:VEVENT",
             f"UID:transmissao-{live_id}@bibliadebolso.com", f"DTSTAMP:{utc(_now())}", f"DTSTART:{utc(live['starts_at'])}", f"DTEND:{utc(live['starts_at'] + 5400)}",
             f"SUMMARY:{esc(live['title'])}", f"LOCATION:{esc(live['group_name'] + ' (ao vivo)')}", f"DESCRIPTION:{esc((live['description'] or '')[:600])}", f"URL:{link}",
             "END:VEVENT", "END:VCALENDAR"]
    return Response("\r\n".join(lines) + "\r\n", mimetype="text/calendar",
                    headers={"Content-Disposition": f'attachment; filename="transmissao-{live_id}.ics"', "Cache-Control": "private, no-store"})


# ───────── equipe: transmissão (permissão 'lives')
@bp.post("/comunidade/ao-vivo/<int:live_id>/controle")
@login_required
def live_control(live_id):
    gate()
    db = get_db()
    user = current_user()
    live = _load(db, live_id, user)
    staff.require(db, live["group_id"], user, "lives")
    action = request.form.get("acao")
    if live["status"] == "cancelada":
        abort(404)
    if action == "link" or (action == "comecar" and request.form.get("link", "").strip()):
        try:
            ref = youtube_ref(request.form.get("link"))
        except ValueError as error:
            return _reply(False, str(error), live_id, 400, anchor="equipe")
        with db:
            db.execute("UPDATE lives SET video_ref=? WHERE id=?", (ref, live_id))
        live["video_ref"] = ref
        _forget(live_id)
        if action == "link":
            return _reply(True, "Link trocado.", live_id, anchor="equipe", reload=True)
    if action == "comecar":
        if live["status"] != "agendada":
            return _reply(False, "Esta transmissão já começou.", live_id, 409, anchor="equipe")
        if not live["video_ref"]:
            return _reply(False, "Cole o link do YouTube para começar.", live_id, 400, anchor="equipe")
        _start(db, live, user)
        return _reply(True, "Transmissão no ar. Quem marcou interesse foi avisado.", live_id, reload=True)
    if action == "adiar":
        if live["status"] != "agendada":
            return _reply(False, "Só dá para adiar antes de começar.", live_id, 409, anchor="equipe")
        with db:
            starts = max(live["starts_at"], _now()) + 900
            db.execute("UPDATE lives SET starts_at=? WHERE id=? AND status='agendada'", (starts, live_id))
            if live["post_id"]:
                db.execute("UPDATE posts SET body=? WHERE id=? AND live_id=?", (_announce(live["title"], starts), live["post_id"], live_id))
        _forget(live_id)
        return _reply(True, f"Adiada. Novo horário: {when_short(starts)}.", live_id, anchor="equipe", reload=True)
    if action == "encerrar":
        if live["status"] != "ao_vivo":
            return _reply(False, "A transmissão não está ao vivo.", live_id, 409, anchor="equipe")
        _end(db, live, user)
        return _reply(True, "Transmissão encerrada. O vídeo fica aqui como reprise.", live_id, reload=True)
    if action == "cancelar":
        if live["status"] != "agendada":
            return _reply(False, "Só dá para cancelar antes de começar.", live_id, 409, anchor="equipe")
        with db:
            changed = db.execute("UPDATE lives SET status='cancelada', ended_at=? WHERE id=? AND status='agendada'", (_now(), live_id)).rowcount > 0
            told = []
            if changed:
                db.execute("""INSERT INTO notifications(user_id,kind,actor_id,ref,created)
                              SELECT i.user_id, 'live_cancelada', NULL, ?, ? FROM live_interest i JOIN users u ON u.id=i.user_id AND u.disabled=0
                              WHERE i.live_id=? AND i.mode IN ('online','presencial') AND i.user_id!=?""", (live_id, _now(), live_id, user["id"]))
                told = [r["user_id"] for r in db.execute("SELECT user_id FROM notifications WHERE kind='live_cancelada' AND ref=?", (live_id,))]
                if live["post_id"]:
                    db.execute("UPDATE posts SET hidden=1 WHERE id=? AND live_id=?", (live["post_id"], live_id))
                staff.log(db, live["group_id"], user, "Transmissão cancelada", live["title"])
        for uid in told:
            friends._unread_cache.pop(uid, None)
        _forget(live_id)
        flash("Transmissão cancelada. Quem marcou interesse foi avisado.")
        if _json():
            return jsonify(ok=True, go=url_for("social.live_list", slug=live["group_slug"]))
        return redirect(url_for("social.live_list", slug=live["group_slug"]), code=303)
    abort(400)


# ───────── equipe: conversa (permissão 'chat')
@bp.post("/comunidade/ao-vivo/<int:live_id>/moderar")
@login_required
def live_moderate(live_id):
    gate()
    db = get_db()
    user = current_user()
    live = _load(db, live_id, user)
    staff.require(db, live["group_id"], user, "chat")
    action = request.form.get("acao")
    now = _now()
    if action == "ajustes":
        slow = request.form.get("slow", type=int)
        slow = slow if slow in SLOW else 0
        mode = request.form.get("chat_mode") if request.form.get("chat_mode") in CHAT_MODES else "todos"
        pinned = re.sub(r"\s+", " ", social._text(request.form.get("pinned"), MSG_MAX))
        with db:
            db.execute("UPDATE lives SET slow_seconds=?, chat_mode=?, pinned=? WHERE id=?", (slow, mode, pinned, live_id))
        _forget(live_id)
        return _reply(True, "Conversa ajustada.", live_id, anchor="equipe")
    if action in ("apagar", "manter"):
        row = db.execute("SELECT id, user_id, post_id FROM live_messages WHERE id=? AND live_id=?", (request.form.get("mid", type=int), live_id)).fetchone()
        if row is None:
            abort(404)
        with db:
            if action == "apagar":
                db.execute("UPDATE live_messages SET deleted_by=?, hidden_at=? WHERE id=?", (user["id"], now, row["id"]))
                staff.log(db, live["group_id"], user, "Mensagem apagada no chat", live["title"])
            else:
                db.execute("UPDATE live_messages SET hidden_at=NULL, cleared=1 WHERE id=? AND deleted_by IS NULL", (row["id"],))
        _forget(live_id)
        return _reply(True, "Mensagem apagada." if action == "apagar" else "Mensagem mantida.", live_id, gone=row["id"] if action == "apagar" else None)
    if action in ("silenciar10", "silenciar", "liberar"):
        target = request.form.get("uid", type=int)
        if not target or not db.execute("SELECT 1 FROM users WHERE id=?", (target,)).fetchone():
            abort(404)
        if action == "liberar":
            with db:
                db.execute("DELETE FROM live_mutes WHERE group_id=? AND user_id=?", (live["group_id"], target))
            return _reply(True, "Pessoa liberada.", live_id, anchor="equipe", freed=target)
        target_row = db.execute("SELECT * FROM users WHERE id=?", (target,)).fetchone()
        if target == user["id"] or staff.perms(db, live["group_id"], target_row):
            return _reply(False, "Não dá para silenciar alguém da equipe.", live_id, 400)
        until = now + 600 if action == "silenciar10" else 0
        with db:
            db.execute("""INSERT INTO live_mutes(group_id,user_id,until,by_user,created) VALUES(?,?,?,?,?)
                          ON CONFLICT(group_id,user_id) DO UPDATE SET until=excluded.until, by_user=excluded.by_user, created=excluded.created""",
                       (live["group_id"], target, until, user["id"], now))
            staff.log(db, live["group_id"], user, "Pessoa silenciada no chat", "por 10 minutos" if until else "nesta página")
        return _reply(True, "Silenciada por 10 minutos." if until else "Silenciada nesta página.", live_id)
    abort(400)


@bp.post("/comunidade/ao-vivo/m/<int:message_id>/denunciar")
@login_required
def live_flag(message_id):
    """Denúncia de mensagem do chat. Três pessoas diferentes escondem a mensagem até a equipe olhar."""
    gate()
    db = get_db()
    row = db.execute("SELECT id, live_id, user_id, cleared, hidden_at FROM live_messages WHERE id=?", (message_id,)).fetchone()
    if row is None:
        abort(404)
    live, user, perms, viewer, allowed = _open(db, row["live_id"])
    visible = allowed and db.execute("SELECT m.id" + _MSG_FROM + " AND m.id=? AND m.hidden_at IS NULL",
                                     (*_scope(live["id"], user), message_id)).fetchone()
    if not visible:
        abort(404)
    if user["disabled"] or row["user_id"] == user["id"]:
        abort(403)
    hidden = False
    with db:
        if db.execute("SELECT count(*) AS n FROM live_flags WHERE user_id=? AND created>?", (user["id"], _now() - 3600)).fetchone()["n"] >= 20:
            return _reply(False, "Você já denunciou muitas mensagens. Tente mais tarde.", live["id"], 429)
        added = db.execute("INSERT OR IGNORE INTO live_flags(message_id,user_id,created) VALUES(?,?,?)", (message_id, user["id"], _now())).rowcount > 0
        if added:
            db.execute("UPDATE live_messages SET flags=flags+1 WHERE id=?", (message_id,))
            hidden = db.execute("UPDATE live_messages SET hidden_at=? WHERE id=? AND flags>=? AND cleared=0 AND hidden_at IS NULL",
                                (_now(), message_id, FLAGS_TO_HIDE)).rowcount > 0
    if hidden:
        _forget(live["id"])
    return _reply(True, "Denúncia enviada. A equipe vai olhar.", live["id"], gone=message_id if hidden else None)
