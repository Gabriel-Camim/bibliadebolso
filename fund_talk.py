"""Arrecadação, etapa 11: orações e comentários da campanha (seção 9.9 da proposta e final/campanha.html).

O que existe nesta etapa
  - Duas abas na página da campanha, Orações (padrão) e Comentários. Sem JavaScript as abas são dois botões de rádio com
    CSS de irmãos (funciona em qualquer navegador) e ?aba=comentarios abre a segunda; fund_talk.js só melhora: abre a aba
    do endereço (#comentarios, #oracao-12), marca "Orei" sem recarregar, conta as letras e traz mais orações com os
    estados "carregando" e "erro".
  - "Orei hoje": um por pessoa por dia de Brasília (fund_prayer_days). A contagem pública é de pessoas diferentes que
    oraram (marcaram "Orei hoje" ou escreveram uma oração): "34 pessoas oraram por esta campanha". Não é dinheiro, então
    não vira "menos de 5"; com zero, o estado vazio da tela.
  - "Escrever uma oração": até 500 letras, para todos ou "só a igreja vê", sem links, no máximo 10 por hora por pessoa.
    "Deixar outras pessoas compartilharem esta oração" fica desmarcado por padrão (como pede o inventário). A lista mostra
    nome e foto de quem deixou a oração para todos; a oração "só a igreja" aparece só para quem escreveu e para a equipe.
    Cada oração tem "Orei" com a contagem (fund_prayer_amens), Compartilhar (quem escreveu, ou todos se a pessoa deixou)
    e a denúncia pelo fluxo da comunidade (community.report, tipo oracao_campanha, que entra na fila da equipe da igreja,
    na do dono do site e se esconde sozinha com 3 denúncias, como publicações e comentários).
  - A equipe (fund_campaigns.can_edit, quem tem "moderar" na página e o dono do site) oculta e reexibe orações.
  - Quem ora passa a acompanhar a campanha (fund_notices.follow, origem "orou"); quem deixou de acompanhar continua fora.
  - Comentários pelo post âncora da campanha (posts.kind='campanha', hidden=3, ligado à página da igreja), criado quando
    a campanha abre (fund_states._do_abrir) ou na primeira vez que alguém comenta numa campanha aberta antes desta etapa.
    hidden=3 deixa o post fora de toda lista da comunidade (todas pedem hidden=0); os comentários são post_comments de
    verdade: apagar, denunciar (social.flag), esconder sozinho com 3 denúncias, fila da equipe, menções com link
    (timeline.rich) e aviso a quem foi mencionado. Amém em cada comentário (fund_comment_amens) e "Responder", que põe o
    @ da pessoa no campo.
  - A lista de comentários mostra os COMMENT_PAGE mais novos (do mais antigo para o mais novo) e "Ver comentários
    anteriores": sem script, ?comentarios_antes=<id>; com script, GET /campanhas/<id>/comentarios?antes=<id>. Os que
    esperam aprovação ficam numa lista à parte, fora da paginação, para a equipe (todos) e para quem escreveu (os seus).
  - Links de um item: ?oracao=<id> e ?comentario=<id> (compartilhar, denúncia, voltas dos formulários) trazem o item no
    alto da lista quando ele não está entre os primeiros, com a mesma regra de quem vê o quê.
  - A equipe desliga os comentários ou passa a aprovar cada um (fund_talk.comments). Isso fica fora do conteúdo assinado
    (fund_states.content): é moderação, não muda o termo. O valor inicial vem do assistente (talk_on, comments_review).
    Com talk_on desligado no assistente, a página não mostra orações nem comentários.
  - Avisos: campanha_oracao agrupado (uma linha por campanha por dia para a equipe com arrecadação, "Ana e mais 4
    pessoas oraram pela campanha …", fund_notices.prayed), campanha_comentario para a equipe, campanha_comentario_aprovar
    quando espera aprovação e campanha_mencao para quem foi mencionado.
  - Regras da comunidade: conta, comunidade aberta para a pessoa (beta fechado: só convidados), 12 anos ou mais e sem
    suspensão. A página continua abrindo para todos; quem não pode participar vê a contagem e a frase do motivo.

Fica para depois: oração fixada pela igreja, resposta da igreja a uma oração ou comentário, a marca "contribuiu" (precisa
respeitar a escolha de anonimato de quem contribuiu) e as orações e comentários no "Baixar meus dados".
"""
import re
import time
from datetime import datetime, time as dtime

from flask import Blueprint, abort, flash, jsonify, redirect, render_template, request, url_for

import community
import fund_campaigns as fcamp
import fundraising
import staff
from accounts import _is_owner, current_user
from core import get_db

bp = Blueprint("fund_talk", __name__)

PRAYER_MAX = 500
COMMENT_MAX = 500
PER_HOUR = 10             # orações (e, à parte, comentários de campanha) por pessoa por hora
PAGE = 10                 # orações por vez na página
ALL_PRAYERS = 100         # ?oracoes=todas, o "Ver mais" sem script
COMMENT_PAGE = 30         # comentários por vez: os mais novos; "Ver comentários anteriores" traz os de antes
WAITING_SHOWN = 200       # comentários que esperam aprovação, numa lista à parte (os mais antigos primeiro)
LIVE = ("aberta", "pausada", "encerrada", "concluida")     # a seção aparece
WRITE = ("aberta", "pausada", "encerrada")                 # dá para orar e comentar
COMMENT_MODES = {"abertos": "Abertos", "aprovacao": "Cada comentário passa pela igreja antes de aparecer", "desligados": "Desligados"}
REPORT_KIND = "oracao_campanha"
ANCHOR_HIDDEN = 3         # posts.hidden do post âncora: fora das listas da comunidade
WAITING = 2               # post_comments.hidden do comentário que espera a aprovação da igreja
# Endereços: http(s)://, www., e "algo.com", "bit.ly/x", "wa.me/…" (domínio com um final conhecido).
LINK_RE = re.compile(r"(?i)(?:https?:/|www\.|\b[a-z0-9-]+(?:\.[a-z0-9-]+)*\.(?:com|net|org|br|io|me|ly|app|info|biz|xyz|site|online|"
                     r"link|gl|to|co|tv|gg|shop|store|page|live|club|top|vip)\b|\b[a-z0-9-]+\.[a-z]{2,}/\S)")

staff.LOG_TEXT.update({"oracao_oculta": "ocultou uma oração de campanha", "oracao_reexibida": "reexibiu uma oração de campanha",
                       "campanha_comentarios": "mudou os comentários de uma campanha",
                       "comentario_aprovado": "aprovou um comentário de campanha", "comentario_recusado": "recusou um comentário de campanha"})


def init(db):
    db.executescript("""
        -- Moderação da conversa da campanha (fora do conteúdo assinado) e o post âncora dos comentários.
        CREATE TABLE IF NOT EXISTS fund_talk (
            campaign_id INTEGER PRIMARY KEY REFERENCES fund_campaigns(id) ON DELETE CASCADE,
            anchor_post_id INTEGER UNIQUE REFERENCES posts(id) ON DELETE SET NULL,
            comments TEXT NOT NULL DEFAULT 'abertos' CHECK(comments IN ('abertos','aprovacao','desligados')),
            updated_by INTEGER, updated INTEGER NOT NULL
        );
        -- "Orei hoje": uma linha por pessoa por dia de Brasília.
        CREATE TABLE IF NOT EXISTS fund_prayer_days (
            campaign_id INTEGER NOT NULL REFERENCES fund_campaigns(id) ON DELETE CASCADE,
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            day TEXT NOT NULL, created INTEGER NOT NULL, PRIMARY KEY(campaign_id, user_id, day)
        );
        -- Orações escritas. hidden: 0 aparece, 1 oculta (pela equipe ou por denúncias).
        CREATE TABLE IF NOT EXISTS fund_prayers (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            campaign_id INTEGER NOT NULL REFERENCES fund_campaigns(id) ON DELETE CASCADE,
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            body TEXT NOT NULL, visibility TEXT NOT NULL DEFAULT 'publica' CHECK(visibility IN ('publica','igreja')),
            share_ok INTEGER NOT NULL DEFAULT 0, hidden INTEGER NOT NULL DEFAULT 0, hidden_by INTEGER, hidden_at INTEGER,
            created INTEGER NOT NULL
        );
        CREATE INDEX IF NOT EXISTS fund_prayers_campaign ON fund_prayers(campaign_id, id DESC);
        CREATE INDEX IF NOT EXISTS fund_prayers_user ON fund_prayers(user_id, created);
        -- "Orei" numa oração e "Amém" num comentário de campanha.
        CREATE TABLE IF NOT EXISTS fund_prayer_amens (
            prayer_id INTEGER NOT NULL REFERENCES fund_prayers(id) ON DELETE CASCADE,
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            created INTEGER NOT NULL, PRIMARY KEY(prayer_id, user_id)
        );
        CREATE TABLE IF NOT EXISTS fund_comment_amens (
            comment_id INTEGER NOT NULL REFERENCES post_comments(id) ON DELETE CASCADE,
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            created INTEGER NOT NULL, PRIMARY KEY(comment_id, user_id)
        );
    """)


def _now():
    return int(time.time())


def day_of(now):
    return datetime.fromtimestamp(now, fundraising.BRT).date().isoformat()


def day_bounds(day):
    start = int(datetime.combine(datetime.strptime(day, "%Y-%m-%d").date(), dtime(0, 0), fundraising.BRT).timestamp())
    return start, start + 86400


def has_link(text):
    return bool(LINK_RE.search(text or ""))


def clean(text, limit):
    """Texto de oração ou comentário: sem caracteres de controle, sem linhas vazias demais. (texto, passou do limite)."""
    text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", (text or "").replace("\r\n", "\n"))
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    return text[:limit], len(text) > limit


def people_parts(n):
    """("34 pessoas", "oraram"), ("1 pessoa", "orou") ou ("", "") com zero (o estado vazio)."""
    if not n:
        return "", ""
    return ("1 pessoa", "orou") if n == 1 else (f"{n:,} pessoas".replace(",", "."), "oraram")


# ───────── quem é quem
def default_mode(camp):
    if not camp["talk_on"]:
        return "desligados"
    return "aprovacao" if camp["comments_review"] else "abertos"


def settings(db, camp):
    row = db.execute("SELECT anchor_post_id, comments FROM fund_talk WHERE campaign_id=?", (camp["id"],)).fetchone()
    return {"anchor": row["anchor_post_id"] if row else None, "comments": row["comments"] if row else default_mode(camp)}


def _owner_id(db, camp):
    if "g_owner" in camp:
        return camp["g_owner"]
    row = db.execute("SELECT owner_id FROM groups WHERE id=?", (camp["group_id"],)).fetchone()
    return row["owner_id"] if row else None


def moderator(db, camp, user):
    """Quem oculta orações e cuida dos comentários: responsável e equipe com arrecadação (fund_campaigns.can_edit), quem
    tem "moderar" na página da igreja e o dono do site."""
    if not user:
        return False
    if _is_owner(user):
        return True
    g = {"id": camp["group_id"], "owner_id": _owner_id(db, camp)}
    return fcamp.can_edit(db, g, user) or staff.can(db, camp["group_id"], user, "moderar")


def why_not(db, user):
    """Por que esta pessoa não pode orar nem comentar agora: None (pode), 'conta', 'comunidade', 'idade' (sem data de
    nascimento), 'menor' (menos de 12), 'suspensa' ou 'desativada'. A regra é a da comunidade."""
    import friends
    import moderation
    if not user:
        return "conta"
    if user.get("disabled"):
        return "desativada"
    if not community.visible():
        return "comunidade"
    birth = friends.prefs(db, user["id"])["birthdate"]
    if not birth:
        return "idade"
    if friends.age(birth) < friends.MIN_AGE:
        return "menor"
    if moderation.ban_of(db, user["id"]) is not None:
        return "suspensa"
    return None


def why_text(db, user, reason):
    import friends
    import moderation
    if reason == "menor":
        return f"As orações e os comentários da comunidade são para quem tem {friends.MIN_AGE} anos ou mais."
    if reason == "suspensa":
        return moderation.ban_text(moderation.ban_of(db, user["id"]))
    if reason == "comunidade":
        return "As orações e os comentários abrem junto com a comunidade da Bíblia de Bolso."
    if reason == "desativada":
        return "Esta conta está desativada."
    return ""


# ───────── post âncora
def ensure_anchor(db, camp, now=None):
    """O post âncora dos comentários: kind='campanha' na página da igreja, em nome dela, hidden=3 (fora das listas da
    comunidade). Criado quando a campanha abre; de novo aqui se sumiu. Dentro da transação de quem chama. Devolve o id."""
    now = now or _now()
    row = db.execute("SELECT t.anchor_post_id, p.id AS pid FROM fund_talk t LEFT JOIN posts p ON p.id=t.anchor_post_id WHERE t.campaign_id=?",
                     (camp["id"],)).fetchone()
    if row and row["pid"]:
        return row["pid"]
    author = camp["created_by"] or _owner_id(db, camp)
    if not db.execute("SELECT 1 FROM users WHERE id=?", (author,)).fetchone():
        author = _owner_id(db, camp)
    pid = db.execute("""INSERT INTO posts(user_id,group_id,as_page,kind,body,created,audience,hidden) VALUES(?,?,1,'campanha',?,?,'publico',?)""",
                     (author, camp["group_id"], camp["title"], now, ANCHOR_HIDDEN)).lastrowid
    db.execute("""INSERT INTO fund_talk(campaign_id,anchor_post_id,comments,updated) VALUES(?,?,?,?)
                  ON CONFLICT(campaign_id) DO UPDATE SET anchor_post_id=excluded.anchor_post_id""", (camp["id"], pid, default_mode(camp), now))
    return pid


def on_open(db, camp, now):
    """Na transação que abriu a campanha (fund_states._do_abrir)."""
    ensure_anchor(db, camp, now)


def campaign_of_post(db, post_id):
    row = db.execute("SELECT campaign_id FROM fund_talk WHERE anchor_post_id=?", (post_id,)).fetchone()
    return row["campaign_id"] if row else None


def report_link(db, kind, target_id):
    """Onde a equipe e o dono do site veem uma oração ou um comentário de campanha denunciado (None: não é de campanha)."""
    import fund_page
    if kind == REPORT_KIND:
        row = db.execute("""SELECT c.id, c.slug, c.title FROM fund_prayers p JOIN fund_campaigns c ON c.id=p.campaign_id WHERE p.id=?""",
                         (target_id,)).fetchone()
        return f"{fund_page.path_of(row)}?oracao={target_id}#oracao-{target_id}" if row else None
    if kind == "comment":
        row = db.execute("""SELECT f.id, f.slug, f.title FROM post_comments c JOIN fund_talk t ON t.anchor_post_id=c.post_id
                            JOIN fund_campaigns f ON f.id=t.campaign_id WHERE c.id=?""", (target_id,)).fetchone()
        return f"{fund_page.path_of(row)}?aba=comentarios&comentario={target_id}#comentario-{target_id}" if row else None
    return None


# ───────── leitura para a página
def _not_blocked(alias):
    return f"""NOT EXISTS (SELECT 1 FROM user_blocks k WHERE (k.blocker_id=? AND k.blocked_id={alias}.user_id)
                                                     OR (k.blocker_id={alias}.user_id AND k.blocked_id=?))"""


def _prayer_filter(mod):
    """O que a pessoa vê da lista: a equipe vê tudo (as ocultas marcadas); os outros, as orações para todos que não foram
    ocultadas, e as próprias."""
    seen = "1" if mod else "(p.hidden=0 AND (p.visibility='publica' OR p.user_id=?))"
    return f"p.campaign_id=? AND {seen} AND {_not_blocked('p')}"


def _prayer_args(cid, uid, mod):
    return [cid] + ([] if mod else [uid]) + [uid, uid]


PRAYER_SELECT = """SELECT p.id, p.user_id, p.body, p.visibility, p.share_ok, p.hidden, p.created,
                          COALESCE(NULLIF(pr.display_name,''), u.name) AS name, pr.handle, pr.avatar_version AS av,
                          (SELECT count(*) FROM fund_prayer_amens a WHERE a.prayer_id=p.id) AS amens,
                          EXISTS (SELECT 1 FROM fund_prayer_amens a WHERE a.prayer_id=p.id AND a.user_id=?) AS mine
                   FROM fund_prayers p JOIN users u ON u.id=p.user_id AND u.disabled=0 LEFT JOIN user_profiles pr ON pr.user_id=p.user_id"""


def prayers(db, camp, uid, mod, before=None, limit=PAGE):
    sql = PRAYER_SELECT + " WHERE " + _prayer_filter(mod)
    args = [uid] + _prayer_args(camp["id"], uid, mod)
    if before:
        sql += " AND p.id<?"
        args.append(before)
    return [dict(r) for r in db.execute(sql + " ORDER BY p.id DESC LIMIT ?", (*args, limit))]


def prayer_for(db, camp, uid, mod, pid):
    """Uma oração pelo id (o link compartilhado, ?oracao=<id>), com a mesma regra da lista: oculta e "só a igreja" só para
    quem pode ver. None quando a pessoa não vê."""
    if not pid:
        return None
    row = db.execute(PRAYER_SELECT + " WHERE " + _prayer_filter(mod) + " AND p.id=?", (uid, *_prayer_args(camp["id"], uid, mod), pid)).fetchone()
    return dict(row) if row else None


COMMENT_SELECT = """SELECT c.id, c.user_id, c.body, c.created, c.hidden, COALESCE(NULLIF(pr.display_name,''), u.name) AS name,
                           pr.handle, pr.avatar_version AS av,
                           (SELECT count(*) FROM fund_comment_amens a WHERE a.comment_id=c.id) AS amens,
                           EXISTS (SELECT 1 FROM fund_comment_amens a WHERE a.comment_id=c.id AND a.user_id=?) AS mine
                    FROM post_comments c JOIN users u ON u.id=c.user_id AND u.disabled=0 LEFT JOIN user_profiles pr ON pr.user_id=c.user_id"""


def _rich(rows):
    import timeline
    return [dict(r, html=timeline.rich(r["body"])) for r in rows]


def comments(db, anchor, uid, before=None, limit=COMMENT_PAGE):
    """Os comentários que aparecem, em páginas a partir dos mais novos: (lista do mais antigo para o mais novo, há
    anteriores). before: só os de id menor (o "Ver comentários anteriores"). Os que esperam aprovação ficam em waiting()."""
    if not anchor:
        return [], False
    sql = COMMENT_SELECT + f" WHERE c.post_id=? AND c.hidden=0 AND {_not_blocked('c')}"
    args = [uid, anchor, uid, uid]
    if before:
        sql += " AND c.id<?"
        args.append(before)
    rows = db.execute(sql + " ORDER BY c.id DESC LIMIT ?", (*args, limit + 1)).fetchall()
    return _rich(reversed(rows[:limit])), len(rows) > limit


def waiting(db, anchor, uid, mod):
    """Os comentários que esperam a aprovação da igreja, à parte da lista paginada para nunca sumirem: a equipe vê todos
    (até WAITING_SHOWN, os mais antigos primeiro); quem escreveu, os seus."""
    if not anchor:
        return []
    who = "1" if mod else "c.user_id=?"
    rows = db.execute(COMMENT_SELECT + f" WHERE c.post_id=? AND c.hidden={WAITING} AND {who} AND {_not_blocked('c')} ORDER BY c.id LIMIT ?",
                      (uid, anchor, *([] if mod else [uid]), uid, uid, WAITING_SHOWN)).fetchall()
    return _rich(rows)


def comment_for(db, anchor, uid, mod, comment_id):
    """Um comentário pelo id (o link da denúncia ou do aviso, ?comentario=<id>): o que aparece para todos; o que espera
    aprovação para quem escreveu e a equipe; o escondido pelas denúncias só para a equipe. None quando a pessoa não vê."""
    if not anchor or not comment_id:
        return None
    seen = "1" if mod else f"(c.hidden=0 OR (c.hidden={WAITING} AND c.user_id=?))"
    row = db.execute(COMMENT_SELECT + f" WHERE c.post_id=? AND c.id=? AND {seen} AND {_not_blocked('c')}",
                     (uid, anchor, comment_id, *([] if mod else [uid]), uid, uid)).fetchone()
    return _rich([row])[0] if row else None


def _int_arg(args, name):
    try:
        n = int(args.get(name) or 0)
    except (TypeError, ValueError):
        return 0
    return n if 0 < n < 2 ** 62 else 0


def block(db, camp, user, args, draft=None):
    """A seção Orações e comentários da página, ou None quando ela não aparece (estado, conversa desligada no assistente).
    Do endereço: ?aba=comentarios, ?oracoes=todas, ?oracao=<id> (a oração do link, trazida mesmo se for antiga),
    ?comentario=<id> (idem para um comentário), ?comentarios_antes=<id> (a página de comentários anteriores sem script)
    e ?responder=<@>."""
    if camp["status"] not in LIVE or not camp["talk_on"]:
        return None
    uid = user["id"] if user else 0
    mod = moderator(db, camp, user)
    conf = settings(db, camp)
    why = why_not(db, user)
    readable = community.visible()
    today = day_of(_now())
    row = db.execute(f"""SELECT (SELECT count(DISTINCT user_id) FROM fund_prayer_days WHERE campaign_id=?) AS people,
                                EXISTS (SELECT 1 FROM fund_prayer_days WHERE campaign_id=? AND user_id=? AND day=?) AS today,
                                (SELECT count(*) FROM fund_prayers p JOIN users u ON u.id=p.user_id AND u.disabled=0 WHERE {_prayer_filter(mod)}) AS n_prayers,
                                (SELECT count(*) FROM post_comments c WHERE c.post_id=? AND c.hidden=0) AS n_comments,
                                (SELECT count(*) FROM post_comments c WHERE c.post_id=? AND c.hidden={WAITING}) AS n_waiting""",
                     (camp["id"], camp["id"], uid, today, *_prayer_args(camp["id"], uid, mod), conf["anchor"] or 0, conf["anchor"] or 0)).fetchone()
    show_all = (args.get("oracoes") == "todas")
    plist = prayers(db, camp, uid, mod, limit=ALL_PRAYERS if show_all else PAGE) if readable else []
    linked_prayer = prayer_for(db, camp, uid, mod, _int_arg(args, "oracao")) if readable else None
    if linked_prayer and any(p["id"] == linked_prayer["id"] for p in plist):
        linked_prayer = None                     # já está na lista: o endereço só rola até ela
    off = conf["comments"] == "desligados"
    shows_comments = readable and (mod or not off)
    before = _int_arg(args, "comentarios_antes")
    clist, older = comments(db, conf["anchor"], uid, before=before) if shows_comments else ([], False)
    wlist = waiting(db, conf["anchor"], uid, mod) if shows_comments else []
    asked = _int_arg(args, "comentario")
    linked_comment = comment_for(db, conf["anchor"], uid, mod, asked) if shows_comments else None
    if linked_comment and any(m["id"] == asked for m in clist + wlist):
        linked_comment = None
    cm_tab = args.get("aba") == "comentarios" or (draft or {}).get("form") == "comentario" or bool(asked or before)
    tab = "comentarios" if cm_tab else "oracoes"
    reply = (args.get("responder") or "").strip().lower()
    reply = reply if re.fullmatch(r"[a-z0-9_]{1,24}", reply) else ""
    draft = draft or {}
    return {"mod": mod, "mode": conf["comments"], "modes": COMMENT_MODES, "off": off, "people": row["people"],
            "people_count": people_parts(row["people"])[0], "people_verb": people_parts(row["people"])[1], "prayed_today": bool(row["today"]), "readable": readable,
            "why": why, "why_text": why_text(db, user, why) if why and why not in ("conta", "idade") else "",
            "can_write": camp["status"] in WRITE, "prayers": plist, "n_prayers": row["n_prayers"], "linked_prayer": linked_prayer,
            "more": max(0, row["n_prayers"] - len(plist) - (1 if linked_prayer else 0)),
            "comments": clist, "older": older, "newer": bool(before), "waiting": wlist, "linked_comment": linked_comment,
            "n_comments": row["n_comments"], "n_waiting": row["n_waiting"] if mod else 0,
            "waiting_cut": mod and row["n_waiting"] > len(wlist), "tab": tab, "reasons": community.REPORT_REASONS, "uid": uid,
            "draft": draft, "reply": reply, "prayer_max": PRAYER_MAX, "comment_max": COMMENT_MAX}


# ───────── gravações
def mark_day(db, cid, uid, now):
    """Orei hoje. True se foi a primeira vez hoje."""
    return db.execute("INSERT OR IGNORE INTO fund_prayer_days(campaign_id,user_id,day,created) VALUES(?,?,?,?)",
                      (cid, uid, day_of(now), now)).rowcount == 1


def prayers_last_hour(db, uid, now):
    return db.execute("SELECT count(*) FROM fund_prayers WHERE user_id=? AND created>?", (uid, now - 3600)).fetchone()[0]


def comments_last_hour(db, uid, now):
    return db.execute("""SELECT count(*) FROM post_comments c JOIN fund_talk t ON t.anchor_post_id=c.post_id
                         WHERE c.user_id=? AND c.created>?""", (uid, now - 3600)).fetchone()[0]


def add_prayer(db, camp, uid, body, visibility, share_ok, now=None):
    """Grava a oração e o "Orei hoje" do dia, passa a acompanhar e avisa a equipe (oração para todos). Dentro da transação
    de quem chama. Devolve o id."""
    import fund_notices
    now = now or _now()
    pid = db.execute("""INSERT INTO fund_prayers(campaign_id,user_id,body,visibility,share_ok,created) VALUES(?,?,?,?,?,?)""",
                     (camp["id"], uid, body, visibility, 1 if share_ok and visibility == "publica" else 0, now)).lastrowid
    mark_day(db, camp["id"], uid, now)
    fund_notices.follow(db, camp["id"], uid, "orou", now)
    if visibility == "publica":
        fund_notices.prayed(db, camp, uid, now)
    return pid


def notify_mentions(db, camp, body, actor):
    import friends
    import timeline
    handles = list(dict.fromkeys(timeline.MENTION_RE.findall(body or "")))[:timeline.MAX_MENTIONS]
    if not handles:
        return
    marks = ",".join("?" * len(handles))
    for r in db.execute(f"""SELECT pr.user_id FROM user_profiles pr JOIN users u ON u.id=pr.user_id AND u.disabled=0
                            WHERE pr.handle IN ({marks})""", handles).fetchall():
        friends.notify(db, r["user_id"], "campanha_mencao", actor, camp["id"])


def _team_bell(db, camp, kind, actor):
    import fund_notices
    fund_notices.notify_team(db, camp, kind, actor)


# ───────── rotas
def _wants_json():
    return request.headers.get("X-Requested-With") == "fetch" or request.accept_mimetypes.best == "application/json"


def _done(back, message=None, **payload):
    if _wants_json():
        return jsonify(ok=True, message=message or "", **payload)
    if message:
        flash(message)
    return redirect(back, code=303)


def _refuse(back, message, code=400):
    if _wants_json():
        return jsonify(ok=False, message=message), code
    flash(message)
    return redirect(back, code=303)


def _campaign(cid):
    import fund_page
    db, user = get_db(), current_user()
    camp, team = fund_page.visible_or_404(db, cid, user)
    if camp["status"] not in LIVE or not camp["talk_on"]:
        abort(404)
    return db, user, camp


def _path(camp, tab=None, anchor="oracoes"):
    """O endereço de volta. Com a âncora de uma oração ou de um comentário, leva também ?oracao=<id> ou ?comentario=<id>,
    para a página trazer o item mesmo quando ele não está entre os primeiros."""
    import fund_page
    query = ["aba=comentarios"] if tab == "comentarios" else []
    item = re.fullmatch(r"(oracao|comentario)-(\d+)", anchor)
    if item:
        query.append(f"{item[1]}={item[2]}")
    return fund_page.path_of(camp) + ("?" + "&".join(query) if query else "") + f"#{anchor}"


def _gate(db, camp, user, back):
    """A regra da comunidade para orar e comentar. None quando pode; senão a resposta."""
    if camp["status"] not in WRITE:
        return _refuse(back, "Esta campanha não recebe mais orações nem comentários.", 409)
    why = why_not(db, user)
    if why is None:
        return None
    if why == "conta":
        if _wants_json():
            return jsonify(ok=False, message="Entre na sua conta para orar e comentar.", login=url_for("accounts.login", next=back)), 401
        return redirect(url_for("accounts.login", next=back), code=303)
    if why == "comunidade":
        abort(404)
    if why == "idade":
        if _wants_json():
            return jsonify(ok=False, message="Informe a sua data de nascimento para participar.", go=url_for("friends.age_page", next=back)), 403
        return redirect(url_for("friends.age_page", next=back), code=303)
    return _refuse(back, why_text(db, user, why), 403)


def _render_with(camp, user, draft, status=422):
    """A página da campanha de novo, com o texto digitado e o erro ao lado do campo (sem script nada se perde)."""
    import fund_page
    db = get_db()
    team = fund_page.team_role(db, camp, user) is not None
    return fund_page.render(db, camp, team, user, talk_draft=draft, status=status)


@bp.post("/campanhas/<int:cid>/orar")
def pray(cid):
    """Orei hoje (acao=hoje) ou uma oração escrita (acao=escrever)."""
    db, user, camp = _campaign(cid)
    back = _path(camp)
    stop = _gate(db, camp, user, back)
    if stop is not None:
        return stop
    now = _now()
    if request.form.get("acao") == "hoje":
        import fund_notices
        with db:
            fresh = mark_day(db, cid, user["id"], now)
            fund_notices.follow(db, cid, user["id"], "orou", now)
        people = db.execute("SELECT count(DISTINCT user_id) FROM fund_prayer_days WHERE campaign_id=?", (cid,)).fetchone()[0]
        return _done(back, "Obrigado por orar por esta campanha." if fresh else "Você já marcou que orou hoje. Amanhã dá para marcar de novo.",
                     people=people, people_count=people_parts(people)[0], people_verb=people_parts(people)[1], fresh=fresh)
    body, too_long = clean(request.form.get("body"), PRAYER_MAX)
    visibility = "igreja" if request.form.get("vis") == "igreja" else "publica"
    share_ok = request.form.get("compartilhar") == "1"
    draft = {"form": "oracao", "body": (request.form.get("body") or "")[:PRAYER_MAX * 2], "vis": visibility, "share": share_ok}
    error = None
    if not body:
        error = "Escreva a oração."
    elif too_long:
        error = f"A oração passou de {PRAYER_MAX} letras. Encurte um pouco e publique de novo."
    elif has_link(body):
        error = "Orações não aceitam links. Tire o endereço e publique de novo."
    elif prayers_last_hour(db, user["id"], now) >= PER_HOUR:
        error = f"Você já escreveu {PER_HOUR} orações na última hora. Tente de novo mais tarde."
    if error:
        if _wants_json():
            return jsonify(ok=False, message=error), 422
        return _render_with(camp, user, dict(draft, error=error))
    with db:
        pid = add_prayer(db, camp, user["id"], body, visibility, share_ok, now)
    flash("Oração publicada." if visibility == "publica" else "Oração enviada. Só a igreja vê.")
    return redirect(_path(camp, anchor=f"oracao-{pid}"), code=303)


def _prayer(db, camp, pid, user, mod):
    row = db.execute("SELECT * FROM fund_prayers WHERE id=? AND campaign_id=?", (pid, camp["id"])).fetchone()
    if row is None:
        abort(404)
    if not mod and (row["hidden"] or (row["visibility"] != "publica" and row["user_id"] != (user or {}).get("id"))):
        abort(404)
    return row


@bp.post("/campanhas/<int:cid>/oracoes/<int:pid>/orei")
def prayer_amen(cid, pid):
    """Orei por esta oração (liga e desliga)."""
    db, user, camp = _campaign(cid)
    back = _path(camp, anchor=f"oracao-{pid}")
    stop = _gate(db, camp, user, back)
    if stop is not None:
        return stop
    _prayer(db, camp, pid, user, moderator(db, camp, user))
    with db:
        gone = db.execute("DELETE FROM fund_prayer_amens WHERE prayer_id=? AND user_id=?", (pid, user["id"])).rowcount
        if not gone:
            db.execute("INSERT OR IGNORE INTO fund_prayer_amens(prayer_id,user_id,created) VALUES(?,?,?)", (pid, user["id"], _now()))
    n = db.execute("SELECT count(*) FROM fund_prayer_amens WHERE prayer_id=?", (pid,)).fetchone()[0]
    return _done(back, None, on=not gone, count=n)


@bp.post("/campanhas/<int:cid>/oracoes/<int:pid>/ocultar")
def prayer_hide(cid, pid):
    """A equipe oculta (acao=ocultar) ou reexibe (acao=reexibir) uma oração. Denúncias abertas são fechadas junto."""
    import moderation
    db, user, camp = _campaign(cid)
    if not moderator(db, camp, user):
        abort(403)
    _prayer(db, camp, pid, user, True)
    hide = request.form.get("acao") != "reexibir"
    with db:
        if hide:
            db.execute("UPDATE fund_prayers SET hidden=1, hidden_by=?, hidden_at=? WHERE id=?", (user["id"], _now(), pid))
        else:
            db.execute("UPDATE fund_prayers SET hidden=0, hidden_by=NULL, hidden_at=NULL WHERE id=?", (pid,))
        if db.execute("SELECT 1 FROM community_reports WHERE kind=? AND target_id=? AND resolved=0", (REPORT_KIND, pid)).fetchone():
            moderation.close(db, REPORT_KIND, pid, hide)
        if not _is_owner(user):
            staff.log(db, camp["group_id"], user, "oracao_oculta" if hide else "oracao_reexibida")
    return _done(_path(camp, anchor=f"oracao-{pid}"), "Oração oculta. Só a equipe vê." if hide else "A oração voltou a aparecer.")


@bp.post("/campanhas/<int:cid>/oracoes/<int:pid>/apagar")
def prayer_delete(cid, pid):
    """Quem escreveu apaga a própria oração."""
    db, user, camp = _campaign(cid)
    if not user:
        abort(403)
    row = db.execute("SELECT user_id FROM fund_prayers WHERE id=? AND campaign_id=?", (pid, cid)).fetchone()
    if row is None:
        abort(404)
    if row["user_id"] != user["id"]:
        abort(403)
    with db:
        db.execute("DELETE FROM fund_prayers WHERE id=?", (pid,))
    return _done(_path(camp), "Oração apagada.")


@bp.get("/campanhas/<int:cid>/oracoes")
def prayer_page(cid):
    """Mais orações (o "Ver mais" com script): só os itens da lista, a partir de ?antes=<id>."""
    db, user, camp = _campaign(cid)
    if not community.visible():
        abort(404)
    before = request.args.get("antes", type=int)
    mod = moderator(db, camp, user)
    uid = user["id"] if user else 0
    items = prayers(db, camp, uid, mod, before=before, limit=PAGE + 1)
    more = len(items) > PAGE
    items = items[:PAGE]
    resp = render_template("_fund_talk_prayers.html", c=camp, t={"mod": mod, "uid": uid, "reasons": community.REPORT_REASONS,
                                                                   "can_write": camp["status"] in WRITE, "why": why_not(db, user)},
                           items=items, more=more, path=_path(camp).split("#")[0])
    out = jsonify(ok=True, html=resp, more=more, last=items[-1]["id"] if items else None)
    out.headers["Cache-Control"] = "private, no-store"
    return out


@bp.get("/campanhas/<int:cid>/comentarios")
def comment_page(cid):
    """Comentários anteriores (o "Ver comentários anteriores" com script): só os itens, antes de ?antes=<id>."""
    db, user, camp = _campaign(cid)
    if not community.visible():
        abort(404)
    mod = moderator(db, camp, user)
    conf = settings(db, camp)
    off = conf["comments"] == "desligados"
    if off and not mod:
        abort(404)
    uid = user["id"] if user else 0
    items, older = comments(db, conf["anchor"], uid, before=request.args.get("antes", type=int))
    html = render_template("_fund_talk_comments.html", c=camp, t={"mod": mod, "uid": uid, "reasons": community.REPORT_REASONS, "off": off,
                                                                    "can_write": camp["status"] in WRITE, "why": why_not(db, user)},
                           items=items, path=_path(camp).split("#")[0])
    out = jsonify(ok=True, html=html, more=older, first=items[0]["id"] if items else None)
    out.headers["Cache-Control"] = "private, no-store"
    return out


@bp.post("/campanhas/<int:cid>/comentar")
def comment(cid):
    import social
    db, user, camp = _campaign(cid)
    back = _path(camp, "comentarios", "comentarios")
    stop = _gate(db, camp, user, back)
    if stop is not None:
        return stop
    conf = settings(db, camp)
    if conf["comments"] == "desligados":
        return _refuse(back, "A igreja desligou os comentários desta campanha.", 409)
    now = _now()
    body, too_long = clean(request.form.get("body"), COMMENT_MAX)
    draft = {"form": "comentario", "body": (request.form.get("body") or "")[:COMMENT_MAX * 2]}
    error = None
    if not body:
        error = "Escreva o comentário."
    elif too_long:
        error = f"O comentário passou de {COMMENT_MAX} letras. Encurte um pouco e publique de novo."
    elif comments_last_hour(db, user["id"], now) >= PER_HOUR:
        error = f"Você já comentou {PER_HOUR} vezes na última hora. Tente de novo mais tarde."
    elif social._throttle("post_comments", user["id"], "user_id", social.COMMENTS_PER_DAY):
        error = "Muitos comentários hoje. Tente de novo amanhã."
    if error:
        if _wants_json():
            return jsonify(ok=False, message=error), 422
        return _render_with(camp, user, dict(draft, error=error))
    mod = moderator(db, camp, user)
    waiting = conf["comments"] == "aprovacao" and not mod
    with db:
        anchor = ensure_anchor(db, camp, now)
        new = db.execute("INSERT INTO post_comments(post_id,user_id,body,created,hidden) VALUES(?,?,?,?,?)",
                         (anchor, user["id"], body, now, WAITING if waiting else 0)).lastrowid
        if waiting:
            _team_bell(db, camp, "campanha_comentario_aprovar", user["id"])
        else:
            _team_bell(db, camp, "campanha_comentario", user["id"])
            notify_mentions(db, camp, body, user["id"])
    social.profile_for(db, user)
    flash("Comentário enviado. A igreja aprova antes de aparecer." if waiting else "Comentário publicado.")
    return redirect(_path(camp, "comentarios", f"comentario-{new}"), code=303)


def _comment(db, camp, comment_id):
    conf = settings(db, camp)
    row = db.execute("SELECT * FROM post_comments WHERE id=? AND post_id=?", (comment_id, conf["anchor"] or 0)).fetchone()
    if row is None:
        abort(404)
    return row, conf


@bp.post("/campanhas/<int:cid>/comentarios/<int:comment_id>/amem")
def comment_amen(cid, comment_id):
    db, user, camp = _campaign(cid)
    back = _path(camp, "comentarios", f"comentario-{comment_id}")
    stop = _gate(db, camp, user, back)
    if stop is not None:
        return stop
    row, conf = _comment(db, camp, comment_id)
    if row["hidden"] or (conf["comments"] == "desligados" and not moderator(db, camp, user)):
        abort(404)
    with db:
        gone = db.execute("DELETE FROM fund_comment_amens WHERE comment_id=? AND user_id=?", (comment_id, user["id"])).rowcount
        if not gone:
            db.execute("INSERT OR IGNORE INTO fund_comment_amens(comment_id,user_id,created) VALUES(?,?,?)", (comment_id, user["id"], _now()))
    n = db.execute("SELECT count(*) FROM fund_comment_amens WHERE comment_id=?", (comment_id,)).fetchone()[0]
    return _done(back, None, on=not gone, count=n)


@bp.post("/campanhas/<int:cid>/comentarios/<int:comment_id>/aprovar")
def comment_review(cid, comment_id):
    """A equipe aprova (acao=aprovar) ou recusa (acao=recusar) um comentário que esperava."""
    db, user, camp = _campaign(cid)
    if not moderator(db, camp, user):
        abort(403)
    row, _ = _comment(db, camp, comment_id)
    if row["hidden"] != WAITING:
        abort(409)
    ok = request.form.get("acao") == "aprovar"
    with db:
        if ok:
            db.execute("UPDATE post_comments SET hidden=0 WHERE id=?", (comment_id,))
            notify_mentions(db, camp, row["body"], row["user_id"])
        else:
            db.execute("DELETE FROM post_comments WHERE id=?", (comment_id,))
        if not _is_owner(user):
            staff.log(db, camp["group_id"], user, "comentario_aprovado" if ok else "comentario_recusado")
    return _done(_path(camp, "comentarios", f"comentario-{comment_id}" if ok else "comentarios"),
                 "Comentário aprovado." if ok else "Comentário recusado.")


@bp.post("/campanhas/<int:cid>/comentarios/<int:comment_id>/apagar")
def comment_delete(cid, comment_id):
    """Quem escreveu ou a equipe apaga um comentário (a mesma regra de social.delete_comment)."""
    db, user, camp = _campaign(cid)
    if not user:
        abort(403)
    row, _ = _comment(db, camp, comment_id)
    mine = row["user_id"] == user["id"]
    if not (mine or moderator(db, camp, user)):
        abort(403)
    with db:
        db.execute("DELETE FROM post_comments WHERE id=?", (comment_id,))
        if not mine and not _is_owner(user):
            staff.log(db, camp["group_id"], user, "comentario_retirado")
    return _done(_path(camp, "comentarios", "comentarios"), "Comentário apagado.")


@bp.post("/campanhas/<int:cid>/conversa")
def talk_settings(cid):
    """A equipe liga, desliga ou passa a aprovar os comentários (comentarios=abertos|aprovacao|desligados)."""
    db, user, camp = _campaign(cid)
    if not moderator(db, camp, user):
        abort(403)
    mode = request.form.get("comentarios")
    if mode not in COMMENT_MODES:
        abort(400)
    now = _now()
    with db:
        ensure_anchor(db, camp, now)
        db.execute("UPDATE fund_talk SET comments=?, updated_by=?, updated=? WHERE campaign_id=?", (mode, user["id"], now, cid))
        if not _is_owner(user):
            staff.log(db, camp["group_id"], user, "campanha_comentarios", COMMENT_MODES[mode].lower())
    return _done(_path(camp, "comentarios", "comentarios"), {"abertos": "Comentários abertos.",
                                                              "aprovacao": "Pronto. Cada comentário novo espera a aprovação da igreja.",
                                                              "desligados": "Comentários desligados. As orações continuam abertas."}[mode])
