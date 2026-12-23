"""Arrecadação, etapa 10: os avisos da campanha (seção 10 da proposta).

O que existe nesta etapa
  - campanha_nova, em massa, quando a campanha abre (agendada → aberta, também a que abre na hora logo depois das
    assinaturas). Um INSERT ... SELECT (como lives.py faz com live_agendada) para quem segue a página da igreja, os membros
    confirmados e quem segue quem criou a campanha ou o responsável, mais quem marcou "Avise-me quando abrir". Uma vez por
    pessoa; fora quem bloqueou ou foi bloqueado por quem criou ou pelo responsável, contas desativadas, quem não informou a
    data de nascimento ou tem menos de 12 anos (a comunidade é 12+) e quem desligou "Avisos de campanhas" daquela igreja.
    O anúncio largo só sai com "Avisar quando a campanha abrir" ligado na campanha, "Avisar quem segue a igreja" ligado na
    política e fora do intervalo announce_cooldown_days da igreja; quem marcou "Avise-me" recebe sempre (foi pedido).
  - Acompanhar / Deixar de acompanhar na página da campanha (fund_follows). Quem contribui com conta passa a acompanhar;
    follow(..., "orou") fica pronto para as orações (etapa 11). Quem deixou de acompanhar não volta sozinho.
  - Avisos de campanhas no menu da igreja (fund_church_mute guarda só quem desligou: ligado por padrão).
  - Meta (100%: quem acompanha e a equipe com arrecadação) e marcos de 25, 50 e 75% (equipe), uma vez cada, na mesma
    transação que confirmou a contribuição. Uma contribuição que pula dois marcos avisa só o maior.
  - Reta final (faltam 3 dias, abaixo de 100%, para quem acompanha e não contribuiu) e o resumo diário de contribuições
    para a tesouraria, pelo agendador (tick(), dentro de /loja/tarefas). fund_notice_log garante uma vez só.
  - O sino do fluxo de assinatura e análise (fund_states, ao lado dos e-mails que já existiam), da liberação da igreja e
    de pendência nova na Stripe (fund_connect, ao lado do e-mail).
  - Texto e destino de cada aviso: parts() e href(), usados pelo painel do sino, pela página de avisos e pelo e-mail do
    resumo (social_mail, tema Campanhas, desligado por padrão).

Etapa 11 (fund_talk): campanha_oracao agrupado por campanha e dia para a equipe (prayed), campanha_comentario e
campanha_comentario_aprovar para a equipe, campanha_mencao para quem foi mencionado num comentário.

Etapa 14 (fund_proofs): campanha_contas agrupado por campanha e dia para quem contribuiu, campanha_contas_prazo para a
tesouraria (15 e 3 dias antes, no dia e atrasada).

Etapa 16 (fund_moderation): a pausa automática, a suspensão e a retirada; o texto delas está aqui.

Etapa 17: campanha_encerrada (closed(), na transação que encerrou: quem acompanha e a equipe, com o valor) e campanha_aditivo
(amended(), na transação que pôs o aditivo em vigor: quem contribuiu com conta, com o link para "o que mudou").

O que fica para depois (PENDING, abaixo): só a novidade com "avisar" (não há novidades ainda: fund_page.updates() devolve
lista vazia).
"""
import time
from datetime import timedelta

from flask import Blueprint, abort, flash, redirect, request, url_for

import fundraising
import staff
from accounts import current_user, login_required
from core import get_db

bp = Blueprint("fund_notices", __name__)

MARKS = (25, 50, 75)
FINAL_DAYS = 3
FINAL_BATCH = 200          # campanhas por rodada do agendador; as já tratadas saem da consulta
DIGEST_HOUR = 7          # o resumo de ontem sai a partir das 7:00 de Brasília
SOURCES = ("marcou", "doou", "orou")

# O que a tabela 10.2 pede e ainda não é emitido: tipo → (etapa, gatilho). Nada disto sai agora. Depois da etapa 17 (a última
# do plano), fica só a novidade: as novidades não estão em nenhuma das 17 etapas da seção 14 (a página tem o lugar, mas
# fund_page.updates() devolve lista vazia). As etapas 18 (campanhas mensais) e 19 (informe anual) não pedem aviso novo.
PENDING = {
    "campanha_novidade": (10, "novidade com “avisar”, no máximo update_notify_per_week por semana, para quem acompanha. "
                              "Falta a tela de novidades, que nenhuma etapa do plano entregou (fund_page.updates() devolve lista vazia)."),
}

# Texto de cada aviso no sino, na página de avisos e no e-mail. {camp}, {church} e {who} saem em negrito no sino.
TEXT = {
    "campanha_nova": "{a_church} abriu a campanha {camp}.",
    "campanha_assinar": "{who} preparou a campanha {camp}. Falta a sua assinatura.",
    "campanha_confirmar": "{who} assinou a campanha {camp}. Falta a confirmação da tesouraria.",
    "campanha_assinada": "A campanha {camp} foi assinada e abre {opens}.",
    "campanha_assinada_analise": "A campanha {camp} foi assinada e entrou na análise da Bíblia de Bolso.",
    "campanha_analise_ok": "A Bíblia de Bolso aprovou a campanha {camp}.",
    "campanha_analise_ajuste": "A Bíblia de Bolso pediu um ajuste na campanha {camp}. O motivo está na campanha.",
    "campanha_meta": "A campanha {camp} alcançou a meta.",
    "campanha_marco_25": "A campanha {camp} chegou a 25% da meta.",
    "campanha_marco_50": "A campanha {camp} chegou a 50% da meta.",
    "campanha_marco_75": "A campanha {camp} chegou a 75% da meta.",
    "campanha_reta_final": "Faltam 3 dias para o fim da campanha {camp}.",
    # etapa 17 (fund_close, fund_amend): o valor do encerramento e o número do aditivo vêm do fund_notice_log (ref2)
    "campanha_encerrada": "A campanha {camp} foi encerrada com {amount}.",
    "campanha_aditivo": "{a_church} alterou o plano de uso da campanha {camp}. Veja o que mudou.",
    "campanha_contribuicoes": "Ontem a campanha {camp} recebeu {count} ({amount}).",
    # etapa 11: orações e comentários (fund_talk). campanha_oracao é uma linha por campanha por dia; o texto muda com
    # o número de pessoas (ALT, abaixo).
    "campanha_oracao": "{who} e mais {others} pessoas oraram pela campanha {camp}.",
    "campanha_comentario": "{who} comentou na campanha {camp}.",
    "campanha_comentario_aprovar": "{who} comentou na campanha {camp}. O comentário espera a aprovação da igreja.",
    "campanha_mencao": "{who} mencionou você num comentário da campanha {camp}.",
    # etapa 14: prestação de contas (fund_proofs). campanha_contas é uma linha por campanha por dia; campanha_contas_prazo
    # muda com o momento (a chave do fund_notice_log, em ALT) e leva o que ainda está sem comprovante.
    "campanha_contas": "{a_church} publicou comprovantes da campanha {camp}.",
    "campanha_contas_prazo": "Falta apresentar os comprovantes da campanha {camp} ({amount} sem comprovante).",
    # etapa 9 (o texto é o mesmo de friends.KIND_TEXT, agora com a frase inteira)
    "campanha_reembolso_pedido": "Um pedido de reembolso chegou na campanha {camp}.",
    "campanha_contestacao": "Uma contribuição com cartão foi contestada na campanha {camp}.",
    "campanha_reembolso": "Você recebeu um reembolso da sua contribuição para a campanha {camp}.",
    # etapa 16 (fund_moderation), para a equipe. campanha_pausa_auto: ref2 diz o motivo (PAUSE_ALT); o motivo da suspensão e
    # da retirada vai no e-mail e no painel.
    "campanha_pausa_auto": "As contribuições da campanha {camp} foram pausadas. O motivo está no painel.",
    "campanha_suspensa": "A Bíblia de Bolso suspendeu a campanha {camp}. O motivo está no painel.",
    "campanha_retirada": "A Bíblia de Bolso retirou do ar a campanha {camp}. O motivo está no painel.",
    # liberação da igreja (etapa 4): ref é o grupo
    "arrecadacao_liberada": "{a_church} foi liberada para arrecadar. Falta assinar o termo e cadastrar a conta na Stripe, se ainda não fez.",
    "arrecadacao_recusada": "A Bíblia de Bolso não aprovou a liberação {of_church}. O motivo está na página da arrecadação.",
    "arrecadacao_stripe": "A Stripe pede dados {of_church} para continuar recebendo.",
    # etapa 15 (fund_recon): saque para o banco com falha, para a tesouraria; ref é o grupo
    "arrecadacao_saque": "Um saque {of_church} para a conta bancária falhou. Confira os dados bancários na Stripe.",
}
# Os textos de campanha_oracao por número de pessoas e os textos sem nome de quem fez (conta apagada).
ALT = {
    ("campanha_oracao", 1): "{who} orou pela campanha {camp}.",
    ("campanha_oracao", 2): "{who} e mais 1 pessoa oraram pela campanha {camp}.",
    ("campanha_oracao", "sem_nome_1"): "Uma pessoa orou pela campanha {camp}.",
    ("campanha_oracao", "sem_nome"): "{people} pessoas oraram pela campanha {camp}.",
    ("campanha_comentario", "sem_nome"): "Há um comentário novo na campanha {camp}.",
    ("campanha_comentario_aprovar", "sem_nome"): "Um comentário na campanha {camp} espera a aprovação da igreja.",
    ("campanha_mencao", "sem_nome"): "Mencionaram você num comentário da campanha {camp}.",
    ("campanha_contas_prazo", "contas15"): "Faltam 15 dias para apresentar os comprovantes da campanha {camp} ({amount} sem comprovante).",
    ("campanha_contas_prazo", "contas3"): "Faltam 3 dias para apresentar os comprovantes da campanha {camp} ({amount} sem comprovante).",
    ("campanha_contas_prazo", "contas0"): "Hoje é o último dia para apresentar os comprovantes da campanha {camp} ({amount} sem comprovante).",
    ("campanha_encerrada", "sem_valor"): "A campanha {camp} foi encerrada.",
    ("campanha_contas_prazo", "contas_atrasada"): "As contas da campanha {camp} estão atrasadas: {amount} sem comprovante. "
                                                  "Sem elas, a igreja não envia campanha nova.",
}
PAUSE_ALT = {1: "As contribuições da campanha {camp} foram pausadas: cadastro da igreja na Stripe.",
             2: "As contribuições da campanha {camp} foram pausadas: denúncias em análise pela Bíblia de Bolso.",
             3: "As contribuições da campanha {camp} foram pausadas: contas atrasadas."}
MODERATION_KINDS = ("campanha_pausa_auto", "campanha_suspensa", "campanha_retirada")
TALK_KINDS = ("campanha_comentario", "campanha_comentario_aprovar", "campanha_mencao")
TREASURY_KINDS = ("campanha_contribuicoes", "campanha_reembolso_pedido", "campanha_contestacao")
TEAM_KINDS = ("campanha_assinada", "campanha_assinada_analise", "campanha_analise_ok", "campanha_analise_ajuste",
              "campanha_marco_25", "campanha_marco_50", "campanha_marco_75")
ICON = {"campanha_contestacao": "shield", "campanha_reembolso_pedido": "shield", "campanha_reembolso": "shield",
        "arrecadacao_recusada": "shield", "arrecadacao_stripe": "shield", "arrecadacao_saque": "shield", "campanha_assinar": "check", "campanha_confirmar": "check",
        "campanha_contribuicoes": "heart", "campanha_reta_final": "clock", "campanha_comentario": "chat",
        "campanha_comentario_aprovar": "chat", "campanha_mencao": "chat", "campanha_contas": "check", "campanha_contas_prazo": "clock",
        "campanha_pausa_auto": "shield", "campanha_suspensa": "shield", "campanha_retirada": "shield",
        "campanha_encerrada": "check", "campanha_aditivo": "shield"}


def init(db):
    db.executescript("""
        -- Quem acompanha a campanha. on=0 é quem deixou de acompanhar: não volta sozinho ao contribuir.
        CREATE TABLE IF NOT EXISTS fund_follows (
            campaign_id INTEGER NOT NULL REFERENCES fund_campaigns(id) ON DELETE CASCADE,
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            source TEXT NOT NULL DEFAULT 'marcou' CHECK(source IN ('marcou','doou','orou')),
            "on" INTEGER NOT NULL DEFAULT 1, created INTEGER NOT NULL, updated INTEGER NOT NULL,
            PRIMARY KEY(campaign_id, user_id)
        );
        CREATE INDEX IF NOT EXISTS fund_follows_user ON fund_follows(user_id);
        -- Quem desligou "Avisos de campanhas" de uma igreja (o padrão é ligado).
        CREATE TABLE IF NOT EXISTS fund_church_mute (
            group_id INTEGER NOT NULL REFERENCES groups(id) ON DELETE CASCADE,
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            created INTEGER NOT NULL, PRIMARY KEY(group_id, user_id)
        );
        -- Um aviso de campanha por chave: nova, nova_intervalo, marco25..75, meta, reta_final, dia:AAAA-MM-DD.
        CREATE TABLE IF NOT EXISTS fund_notice_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            campaign_id INTEGER NOT NULL REFERENCES fund_campaigns(id) ON DELETE CASCADE,
            group_id INTEGER NOT NULL, key TEXT NOT NULL, sent_at INTEGER NOT NULL,
            people INTEGER NOT NULL DEFAULT 0, count INTEGER NOT NULL DEFAULT 0, cents INTEGER NOT NULL DEFAULT 0,
            UNIQUE(campaign_id, key)
        );
        CREATE INDEX IF NOT EXISTS fund_notice_log_group ON fund_notice_log(group_id, key, sent_at);
    """)


def _now():
    return int(time.time())


def _today():
    import fund_campaigns as fcamp
    return fcamp.today()


def age_cutoff(today=None):
    """Quem nasceu até esta data tem 12 anos ou mais."""
    import friends
    today = today or _today()
    try:
        return today.replace(year=today.year - friends.MIN_AGE).isoformat()
    except ValueError:              # 29/02
        return (today.replace(month=2, day=28, year=today.year - friends.MIN_AGE)).isoformat()


def _forget(ids):
    import friends
    for uid in ids:
        friends._unread_cache.pop(uid, None)


def _once(db, camp, key, now, people=0, count=0, cents=0):
    """Grava a chave do aviso; False se já estava (outra confirmação chegou antes). Dentro da transação de quem chama."""
    return db.execute("""INSERT OR IGNORE INTO fund_notice_log(campaign_id,group_id,key,sent_at,people,count,cents)
                         VALUES(?,?,?,?,?,?,?)""", (camp["id"], camp["group_id"], key, now, people, count, cents)).rowcount == 1


def _owners(db, camp):
    g = db.execute("SELECT owner_id FROM groups WHERE id=?", (camp["group_id"],)).fetchone()
    owner = g["owner_id"] if g else 0
    return owner or 0, camp["created_by"] or owner or 0


def team(db, camp, perm="arrecadacao"):
    """A equipe que recebe os avisos da campanha: quem tem a permissão (o dono da página entra sempre), com conta ativa."""
    ids = staff.holders(db, camp["group_id"], perm)
    owner, _ = _owners(db, camp)
    if owner:
        ids.add(owner)
    if not ids:
        return []
    marks = ",".join("?" * len(ids))
    return [r["id"] for r in db.execute(f"SELECT id FROM users WHERE disabled=0 AND id IN ({marks}) ORDER BY id", tuple(ids))]


def _notify_each(db, ids, kind, ref, actor=None, ref2=None, now=None):
    """Poucos avisos (equipe, tesouraria): um INSERT por pessoa, dentro da transação de quem chama."""
    now = now or _now()
    for uid in dict.fromkeys(ids):
        if actor and uid == actor:
            continue
        db.execute("INSERT INTO notifications(user_id,kind,actor_id,ref,ref2,created) VALUES(?,?,?,?,?,?)", (uid, kind, actor, ref, ref2, now))
    _forget(ids)


# O filtro comum dos avisos em massa, sobre uma lista x(uid): conta ativa, idade informada e 12+, sem bloqueio nos dois
# sentidos com quem criou ou com o responsável, e sem quem está em skip (a equipe, que recebe os avisos dela).
def _filters(skip):
    marks = ",".join("?" * len(skip)) or "NULL"
    return f"""JOIN users u ON u.id=x.uid AND u.disabled=0
               JOIN social_prefs sp ON sp.user_id=x.uid AND sp.birthdate IS NOT NULL AND sp.birthdate<=?
               WHERE NOT EXISTS (SELECT 1 FROM user_blocks k WHERE (k.blocker_id=x.uid AND k.blocked_id IN (?, ?))
                                                            OR (k.blocked_id=x.uid AND k.blocker_id IN (?, ?)))
               AND x.uid NOT IN ({marks})"""


def _filter_args(owner, creator, skip):
    return [age_cutoff(), owner, creator, owner, creator, *skip]


def _bulk(db, camp, kind, source_sql, source_args, skip, now, ref2=None):
    """Um INSERT ... SELECT DISTINCT para todos de source_sql (uma coluna uid), com os filtros. Devolve os ids avisados."""
    owner, creator = _owners(db, camp)
    skip = sorted({owner, creator, *skip} - {0})
    db.execute(f"""INSERT INTO notifications(user_id,kind,actor_id,ref,ref2,created)
                   SELECT DISTINCT x.uid, ?, NULL, ?, ?, ? FROM ({source_sql}) x {_filters(skip)}""",
               (kind, camp["id"], ref2, now, *source_args, *_filter_args(owner, creator, skip)))
    told = [r["user_id"] for r in db.execute("SELECT user_id FROM notifications WHERE kind=? AND ref=? AND created=?", (kind, camp["id"], now))]
    _forget(told)
    return told


FOLLOWERS_SQL = 'SELECT user_id AS uid FROM fund_follows WHERE campaign_id=? AND "on"=1'


# ───────── campanha nova
def announce(db, camp, now=None):
    """Na transação que abriu a campanha. Devolve quantas pessoas foram avisadas (None se já tinha sido feito)."""
    now = now or _now()
    if not _once(db, camp, "nova", now):
        return None
    pol = fundraising.policy(db)
    broad = bool(camp.get("announce")) and bool(pol["notify_followers"])
    days = pol["announce_cooldown_days"] or 0
    if broad and days:
        recent = db.execute("""SELECT 1 FROM fund_notice_log WHERE group_id=? AND key='nova' AND campaign_id!=? AND people>0
                               AND sent_at>? LIMIT 1""", (camp["group_id"], camp["id"], now - days * 86400)).fetchone()
        if recent:
            broad = False
            _once(db, camp, "nova_intervalo", now)
    owner, creator = _owners(db, camp)
    if broad:
        source = """SELECT user_id AS uid FROM group_members WHERE group_id=?
                    UNION SELECT user_id FROM church_members WHERE group_id=? AND status='ativo'
                    UNION SELECT follower_id FROM follows WHERE target_id IN (?, ?)"""
        source = (f"SELECT uid FROM ({source}) b WHERE NOT EXISTS (SELECT 1 FROM fund_church_mute m WHERE m.group_id=? AND m.user_id=b.uid)"
                  f" UNION {FOLLOWERS_SQL}")
        args = [camp["group_id"], camp["group_id"], owner, creator, camp["group_id"], camp["id"]]
    else:
        source, args = FOLLOWERS_SQL, [camp["id"]]
    told = _bulk(db, camp, "campanha_nova", source, args, (), now)
    if broad:          # só o anúncio largo conta para o intervalo da igreja
        db.execute("UPDATE fund_notice_log SET people=? WHERE campaign_id=? AND key='nova'", (max(len(told), 1), camp["id"]))
    return len(told)


def audience_count(db, g, camp):
    """Quantas pessoas recebem o anúncio largo (o número da etapa 6 do assistente), com os mesmos filtros do envio."""
    owner, creator = g["owner_id"] or 0, camp["created_by"] or g["owner_id"] or 0
    source = """SELECT user_id AS uid FROM group_members WHERE group_id=?
                UNION SELECT user_id FROM church_members WHERE group_id=? AND status='ativo'
                UNION SELECT follower_id FROM follows WHERE target_id IN (?, ?)"""
    skip = sorted({owner, creator} - {0})
    sql = f"""SELECT count(DISTINCT x.uid) AS n FROM ({source}) x {_filters(skip)}
              AND NOT EXISTS (SELECT 1 FROM fund_church_mute m WHERE m.group_id=? AND m.user_id=x.uid)"""
    args = [g["id"], g["id"], owner, creator, *_filter_args(owner, creator, skip), g["id"]]
    return db.execute(sql, args).fetchone()["n"]


# ───────── acompanhar
def follow(db, cid, uid, source="marcou", now=None):
    """Passa a acompanhar (contribuiu, orou). Quem deixou de acompanhar continua fora. Dentro da transação de quem chama."""
    if not uid or source not in SOURCES:
        return
    now = now or _now()
    db.execute('INSERT OR IGNORE INTO fund_follows(campaign_id,user_id,source,"on",created,updated) VALUES(?,?,?,1,?,?)',
               (cid, uid, source, now, now))


def set_follow(db, cid, uid, on, now=None):
    now = now or _now()
    db.execute("""INSERT INTO fund_follows(campaign_id,user_id,source,"on",created,updated) VALUES(?,?,'marcou',?,?,?)
                  ON CONFLICT(campaign_id,user_id) DO UPDATE SET "on"=excluded."on", updated=excluded.updated""",
               (cid, uid, 1 if on else 0, now, now))


def following(db, cid, uid):
    if not uid:
        return False
    row = db.execute('SELECT "on" FROM fund_follows WHERE campaign_id=? AND user_id=?', (cid, uid)).fetchone()
    return bool(row and row[0])


def followers(db, cid):
    return db.execute(f"SELECT count(*) FROM ({FOLLOWERS_SQL})", (cid,)).fetchone()[0]


def set_church_alert(db, group_id, uid, on):
    if on:
        db.execute("DELETE FROM fund_church_mute WHERE group_id=? AND user_id=?", (group_id, uid))
    else:
        db.execute("INSERT OR IGNORE INTO fund_church_mute(group_id,user_id,created) VALUES(?,?,?)", (group_id, uid, _now()))


# ───────── depois de uma contribuição confirmada (na transação de fund_give.mark_paid)
def after_paid(db, row, now=None):
    """Quem contribuiu com conta passa a acompanhar; meta e marcos, uma vez cada."""
    import fund_campaigns as fcamp
    import fund_give
    now = now or _now()
    follow(db, row["campaign_id"], row["user_id"], "doou", now)
    camp = fcamp.campaign(db, row["campaign_id"])
    if camp is None or camp["status"] not in ("aberta", "pausada") or not camp["goal_cents"]:
        return None
    raised = fund_give.totals(db, camp["id"])["cents"]
    reached = [m for m in MARKS if raised * 100 >= m * camp["goal_cents"]]
    if raised >= camp["goal_cents"]:
        for m in MARKS:                      # a meta fecha os marcos que ficaram para trás
            _once(db, camp, f"marco{m}", now)
        out = None
        if _once(db, camp, "meta", now):
            crew = team(db, camp)
            _bulk(db, camp, "campanha_meta", FOLLOWERS_SQL, [camp["id"]], crew, now)
            _notify_each(db, crew, "campanha_meta", camp["id"], now=now)
            out = "meta"
        if camp["on_goal"] == "encerrar":    # etapa 17: "encerrar ao bater a meta", na mesma transação da contribuição que passou dela
            import fund_close
            fund_close.close_on_goal(db, camp, now)
        return out
    if not reached:
        return None
    top = reached[-1]
    sent = _once(db, camp, f"marco{top}", now)
    for m in reached[:-1]:
        _once(db, camp, f"marco{m}", now)
    if sent:
        _notify_each(db, team(db, camp), f"campanha_marco_{top}", camp["id"], now=now)
        return f"marco{top}"
    return None


# ───────── encerramento e aditivo (etapa 17, dentro da transação de quem chama)
def _log_id(db, camp, key):
    return db.execute("SELECT id FROM fund_notice_log WHERE campaign_id=? AND key=?", (camp["id"], key)).fetchone()["id"]


def closed(db, camp, cents, now=None):
    """campanha_encerrada: quem acompanha e a equipe com arrecadação, uma vez (fund_notice_log 'encerrada', com o valor do
    encerramento, que o texto lê por ref2). Devolve quantas pessoas foram avisadas (None se já tinha sido feito)."""
    now = now or _now()
    if not _once(db, camp, "encerrada", now, cents=max(0, cents or 0)):
        return None
    log = _log_id(db, camp, "encerrada")
    crew = team(db, camp)
    told = _bulk(db, camp, "campanha_encerrada", FOLLOWERS_SQL, [camp["id"]], crew, now, ref2=log)
    _notify_each(db, crew, "campanha_encerrada", camp["id"], ref2=log, now=now)
    db.execute("UPDATE fund_notice_log SET people=? WHERE id=?", (len(told) + len(crew), log))
    return len(told) + len(crew)


CONTRIBUTORS_SQL = """SELECT DISTINCT user_id AS uid FROM fund_donations WHERE campaign_id=? AND livemode=? AND user_id IS NOT NULL
                      AND status IN ('paid','refunded')"""


def amended(db, camp, number, now=None):
    """campanha_aditivo: para quem contribuiu com conta (mesmo quem deixou de acompanhar: o aditivo muda o uso do dinheiro
    que a pessoa deu), uma vez por aditivo (fund_notice_log 'aditivo:N', que o link para "o que mudou" lê por ref2).
    Conta ativa e sem a equipe; quem contribuiu tem 18 anos ou mais, então a regra de idade do sino não se aplica aqui.
    Devolve os ids avisados (None se já tinha sido feito)."""
    import fund_give
    now = now or _now()
    key = f"aditivo:{number}"
    if not _once(db, camp, key, now):
        return None
    log = _log_id(db, camp, key)
    crew = set(team(db, camp))
    ids = [r["uid"] for r in db.execute(f"SELECT x.uid FROM ({CONTRIBUTORS_SQL}) x JOIN users u ON u.id=x.uid AND u.disabled=0",
                                        (camp["id"], fund_give.live())) if r["uid"] not in crew]
    _notify_each(db, ids, "campanha_aditivo", camp["id"], ref2=log, now=now)
    db.execute("UPDATE fund_notice_log SET people=? WHERE id=?", (len(ids), log))
    return ids


# ───────── orações e comentários (etapa 11, chamado por fund_talk dentro da transação da gravação)
def prayed(db, camp, uid, now=None):
    """Oração para todos: uma linha por campanha por dia de Brasília para a equipe com arrecadação (campanha_oracao), com
    quem orou primeiro. As orações seguintes do dia só atualizam o número de pessoas (fund_notice_log.people), que o
    texto do aviso lê na hora: "Ana e mais 4 pessoas oraram pela campanha …"."""
    import fund_talk
    now = now or _now()
    day = fund_talk.day_of(now)
    key = f"oracao:{day}"
    start, stop = fund_talk.day_bounds(day)
    people = db.execute("""SELECT count(DISTINCT user_id) FROM fund_prayers WHERE campaign_id=? AND visibility='publica'
                           AND created>=? AND created<?""", (camp["id"], start, stop)).fetchone()[0]
    if _once(db, camp, key, now, people=max(people, 1)):
        log = db.execute("SELECT id FROM fund_notice_log WHERE campaign_id=? AND key=?", (camp["id"], key)).fetchone()["id"]
        _notify_each(db, team(db, camp), "campanha_oracao", camp["id"], actor=uid, ref2=log, now=now)
        return True
    db.execute("UPDATE fund_notice_log SET people=? WHERE campaign_id=? AND key=?", (max(people, 1), camp["id"], key))
    _forget(team(db, camp))
    return False


def notify_team(db, camp, kind, actor, now=None):
    """Um aviso para cada pessoa da equipe com arrecadação (menos quem fez), dentro da transação de quem chama."""
    _notify_each(db, team(db, camp), kind, camp["id"], actor=actor, now=now)


# ───────── agendador
def tick(db, now=None):
    """Reta final e resumo diário de ontem. {'reta_final': n, 'resumos': n}."""
    import fund_give
    from datetime import datetime
    now = now or _now()
    today = datetime.fromtimestamp(now, fundraising.BRT).date()
    out = {"reta_final": 0, "resumos": 0}
    end = (today + timedelta(days=FINAL_DAYS)).isoformat()
    for camp in db.execute("""SELECT * FROM fund_campaigns c WHERE status='aberta' AND ends_on=?
                              AND NOT EXISTS (SELECT 1 FROM fund_notice_log l WHERE l.campaign_id=c.id AND l.key='reta_final')
                              ORDER BY id LIMIT ?""", (end, FINAL_BATCH)).fetchall():
        camp = dict(camp)
        if camp["goal_cents"] and fund_give.totals(db, camp["id"])["cents"] >= camp["goal_cents"]:
            with db:                     # meta alcançada: sem reta final, e a campanha sai das próximas rodadas
                _once(db, camp, "reta_final", now)
            continue
        with db:
            if not _once(db, camp, "reta_final", now):
                continue
            source = (FOLLOWERS_SQL + " AND user_id NOT IN (SELECT user_id FROM fund_donations WHERE campaign_id=? AND user_id IS NOT NULL"
                      " AND status IN ('paid','refunded'))")
            told = _bulk(db, camp, "campanha_reta_final", source, [camp["id"], camp["id"]], (), now)
            db.execute("UPDATE fund_notice_log SET people=? WHERE campaign_id=? AND key='reta_final'", (len(told), camp["id"]))
        out["reta_final"] += 1
    if datetime.fromtimestamp(now, fundraising.BRT).hour >= DIGEST_HOUR:
        out["resumos"] = _digest(db, today - timedelta(days=1), now)
    return out


def _digest(db, day, now):
    """Resumo de um dia (de Brasília) para a tesouraria de cada campanha que recebeu contribuições."""
    from datetime import datetime, time as dtime
    import fund_give
    start = int(datetime.combine(day, dtime(0, 0), fundraising.BRT).timestamp())
    stop = start + 86400
    key = f"dia:{day.isoformat()}"
    n = 0
    for r in db.execute("""SELECT d.campaign_id, count(*) AS n, COALESCE(SUM(d.total_cents),0) AS cents FROM fund_donations d
                           WHERE d.livemode=? AND d.status IN ('paid','refunded') AND d.paid_at>=? AND d.paid_at<?
                           AND NOT EXISTS (SELECT 1 FROM fund_notice_log l WHERE l.campaign_id=d.campaign_id AND l.key=?)
                           GROUP BY d.campaign_id LIMIT 200""", (fund_give.live(), start, stop, key)).fetchall():
        camp = db.execute("SELECT id, group_id, created_by FROM fund_campaigns WHERE id=?", (r["campaign_id"],)).fetchone()
        if camp is None:
            continue
        with db:
            if not _once(db, camp, key, now, count=r["n"], cents=r["cents"]):
                continue
            log = db.execute("SELECT id FROM fund_notice_log WHERE campaign_id=? AND key=?", (camp["id"], key)).fetchone()["id"]
            _notify_each(db, team(db, camp, "tesouraria"), "campanha_contribuicoes", camp["id"], ref2=log, now=now)
        n += 1
    return n


# ───────── fluxo de assinatura e análise (chamado por fund_states._send, depois da gravação)
MAIL_TO_BELL = {"assinar": "campanha_assinar", "confirmar": "campanha_confirmar", "para_analise": "campanha_assinada_analise",
                "agendada": "campanha_assinada", "aprovada": "campanha_analise_ok", "devolvida": "campanha_analise_ajuste"}


def state_bell(db, camp, kind, ids, actor):
    """O sino ao lado do e-mail de fund_states. ids: quem recebe o e-mail (contas ativas)."""
    bell = MAIL_TO_BELL.get(kind)
    if not bell:
        return
    ids = list(ids)
    if bell == "campanha_assinada" or bell == "campanha_assinada_analise":
        ids += team(db, camp)
    actor_id = actor["id"] if actor else None
    with_actor = bell in ("campanha_assinar", "campanha_confirmar")
    ids = [i for i in dict.fromkeys(ids) if i and i != actor_id]
    if ids:
        with db:
            _notify_each(db, ids, bell, camp["id"], actor=actor_id if with_actor else None)


def church_bell(db, group_id, kind, perm=None):
    """Aviso da liberação ou da Stripe para o dono da página (e quem tem perm), dentro da transação de quem chama."""
    g = db.execute("SELECT owner_id FROM groups WHERE id=?", (group_id,)).fetchone()
    ids = set(staff.holders(db, group_id, perm)) if perm else set()
    if g and g["owner_id"]:
        ids.add(g["owner_id"])
    _notify_each(db, sorted(ids), kind, group_id)


# ───────── texto e destino (sino, página de avisos e e-mail)
def parts(n):
    """A frase do aviso em pedaços [(texto, negrito)]. n: linha de friends._recent_notifications (ou do e-mail)."""
    import fundraising as fr
    from datetime import datetime
    kind = n["kind"]
    if kind.startswith("campanha") and not n.get("campaign_title"):
        return [("Esta campanha não está mais no site.", False)]
    church = n.get("campaign_church") or n.get("group_name") or ""
    opens = ""
    if n.get("campaign_opens_at"):
        opens = "em " + datetime.fromtimestamp(n["campaign_opens_at"], fr.BRT).strftime("%d/%m")
    count = n.get("digest_count") or 0
    values = {"camp": (n.get("campaign_title") or "da igreja", True), "who": ((n.get("name") or "Alguém da equipe"), True),
              "a_church": None, "of_church": None, "church": (church, True), "opens": (opens or "na data marcada", False),
              "count": (f"{count} contribuição" if count == 1 else f"{count} contribuições", False),
              "amount": (fr.money(n.get("digest_cents") or 0), False)}
    people = max(1, n.get("digest_people") or 1)
    values["others"] = (f"{people - 1:,}".replace(",", "."), False)
    values["people"] = (f"{people:,}".replace(",", "."), False)
    template = _template(kind, bool(n.get("name")), people)
    if kind == "campanha_contas_prazo":
        template = ALT.get((kind, n.get("digest_key")), template)
    elif kind == "campanha_pausa_auto":
        template = PAUSE_ALT.get(n.get("ref2"), template)
    elif kind == "campanha_encerrada" and not n.get("digest_cents"):
        template = ALT[(kind, "sem_valor")]
    out = []
    for chunk in _split(template):
        if chunk.startswith("{") and chunk.endswith("}"):
            name = chunk[1:-1]
            if name in ("a_church", "of_church"):
                lead = ("A " if name == "a_church" else "da ") + ("" if church.lower().startswith("igreja") else "igreja ")
                out += [(lead.rstrip() if not church else lead, False)] + ([(church, True)] if church else [])
            else:
                out.append(values[name])
        elif chunk:
            out.append((chunk, False))
    return out


def _template(kind, named, people):
    if kind == "campanha_oracao":
        if not named:
            return ALT[(kind, "sem_nome_1" if people == 1 else "sem_nome")]
        if people <= 2:
            return ALT[(kind, people)]
    elif not named and (kind, "sem_nome") in ALT:
        return ALT[(kind, "sem_nome")]
    return TEXT.get(kind) or "{camp}"


def _split(template):
    import re
    return re.split(r"(\{[a-z_]+\})", template)


def sentence(n):
    """A frase sem marcação (e-mail)."""
    return "".join(t for t, _ in parts(n)).replace("  ", " ")


def href(n):
    kind, ref = n["kind"], n["ref"]
    if kind.startswith("arrecadacao"):
        return url_for("fund_connect.church_home", slug=n["group_slug"]) if n.get("group_slug") else url_for("friends.notifications_page")
    if not ref or not n.get("campaign_title"):          # campanha apagada
        return url_for("friends.notifications_page")
    if kind in ("campanha_assinar", "campanha_confirmar"):
        return url_for("fund_states.sign_page", cid=ref)
    if kind == "campanha_contas_prazo":
        return url_for("fund_proofs.team_page", cid=ref)
    if kind == "campanha_contas":
        return url_for("fund_proofs.page", cid=ref)
    if kind in TREASURY_KINDS:
        return url_for("fund_refunds.treasury", cid=ref)
    if kind in TEAM_KINDS:
        return url_for("fund_campaigns.step", cid=ref, etapa=7)
    if kind in MODERATION_KINDS:
        return url_for("fund_panel.panel", cid=ref)
    if kind == "campanha_oracao":
        return url_for("fund_page.page", cid=ref, _anchor="oracoes")
    if kind == "campanha_aditivo":
        number = (n.get("digest_key") or "").partition(":")[2]
        return url_for("fund_amend.changes", cid=ref, _anchor=f"aditivo-{number}" if number.isdigit() else "aditivos")
    if kind in TALK_KINDS:
        return url_for("fund_page.page", cid=ref, aba="comentarios", _anchor="comentarios")
    return url_for("fund_page.page", cid=ref)


def icon(n):
    return ICON.get(n["kind"], "heart")


def link_text(n):
    kind = n["kind"]
    if kind == "campanha_assinar":
        return "assinar"
    if kind == "campanha_confirmar":
        return "confirmar"
    if kind in ("campanha_reembolso_pedido", "campanha_contestacao"):
        return "responder"
    if kind == "campanha_contribuicoes":
        return "ver as contribuições"
    if kind == "campanha_oracao":
        return "ver as orações"
    if kind == "campanha_contas":
        return "ver as contas"
    if kind == "campanha_contas_prazo":
        return "enviar os comprovantes"
    if kind == "campanha_aditivo":
        return "ver o que mudou"
    if kind == "campanha_comentario_aprovar":
        return "aprovar"
    if kind in TALK_KINDS:
        return "ver o comentário"
    if kind.startswith("arrecadacao"):
        return "ver a arrecadação"
    if kind in MODERATION_KINDS:
        return "ver o painel"
    return "ver a campanha"


@bp.app_template_global("fund_notice_parts")
def _parts_global(n):
    return parts(n)


@bp.app_template_global("fund_notice_href")
def _href_global(n):
    return href(n)


@bp.app_template_global("fund_notice_icon")
def _icon_global(n):
    return icon(n)


@bp.app_template_global("fund_notice_link")
def _link_global(n):
    return link_text(n)


@bp.app_template_global("fund_module_on")
def _module_on():
    return fundraising.is_open(get_db())


@bp.app_template_global("fund_church_alert")
def _church_alert_global(grp):
    """Para o botão "Avisos de campanhas" na página da igreja: None quando não se aplica (sem conta, não é igreja, módulo
    desligado, não segue nem é membro); senão, se está ligado."""
    user = current_user()
    if not user or not grp:
        return None
    db = get_db()
    if not fundraising.is_open(db) or not staff.is_church(db, grp["id"]):
        return None
    gid, uid = grp["id"], user["id"]
    row = db.execute("""SELECT (EXISTS (SELECT 1 FROM group_members WHERE group_id=? AND user_id=?)
                                OR EXISTS (SELECT 1 FROM church_members WHERE group_id=? AND user_id=? AND status='ativo')) AS near,
                               EXISTS (SELECT 1 FROM fund_church_mute WHERE group_id=? AND user_id=?) AS muted""",
                     (gid, uid, gid, uid, gid, uid)).fetchone()
    return None if not row["near"] else not row["muted"]


# ───────── rotas
def _safe_back(fallback):
    back = request.form.get("voltar") or ""
    return back if back.startswith("/") and not back.startswith(("//", "/\\")) else fallback


@bp.post("/campanhas/<int:cid>/acompanhar")
@login_required
def follow_route(cid):
    import fund_page
    import friends
    db, user = get_db(), current_user()
    camp, team_view = fund_page.visible_or_404(db, cid, user)
    back = fund_page.path_of(camp) + "#acompanhar"
    on = request.form.get("acao") != "deixar"
    if on:
        if camp["status"] not in ("agendada", "aberta", "pausada", "encerrada"):
            abort(409)
        birth = friends.prefs(db, user["id"])["birthdate"]
        if not birth:
            return redirect(url_for("friends.age_page", next=back), code=303)
        if friends.age(birth) < friends.MIN_AGE:
            flash(f"Os avisos da comunidade são para quem tem {friends.MIN_AGE} anos ou mais.")
            return redirect(back, code=303)
    with db:
        set_follow(db, cid, user["id"], on)
    flash(("Pronto. Você recebe um aviso quando a campanha abrir." if camp["status"] == "agendada" else
           "Pronto. Você recebe os avisos desta campanha no sino.") if on else "Você deixou de acompanhar esta campanha.")
    return redirect(back, code=303)


@bp.post("/comunidade/g/<slug>/avisos-campanhas")
@login_required
def church_alert_route(slug):
    db, user = get_db(), current_user()
    g = db.execute("SELECT id, slug, name FROM groups WHERE slug=?", (slug,)).fetchone()
    if g is None or _church_alert_global(g) is None:
        abort(404)
    on = request.form.get("ligar") == "1"
    with db:
        set_church_alert(db, g["id"], user["id"], on)
    flash(f"Avisos de campanhas da {g['name']}: {'ligados' if on else 'desligados'}." if g["name"].lower().startswith("igreja") else
          f"Avisos de campanhas de {g['name']}: {'ligados' if on else 'desligados'}.")
    return redirect(_safe_back(url_for("social.group", slug=slug)), code=303)
