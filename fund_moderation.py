"""Arrecadação, etapa 16: moderação e suspensão das campanhas.

O que existe nesta etapa
  - Denúncia da campanha (/campanhas/<id>/denunciar, em fund_page): com conta, uma por conta e campanha, com os motivos de
    REASONS. Fica em community_reports (kind 'campanha'), o fluxo de moderação que já existia: aparece também na fila da
    comunidade em /ademir/comunidade, com o link para decidir aqui. Cada denúncia guarda se a conta conta para a pausa
    (idade da conta, report_min_account_days da política) e a rede de onde veio (HMAC do /24 do IPv4 ou /48 do IPv6, nunca
    o IP). A equipe da campanha não denuncia a própria campanha.
  - Pausa automática (fund_states, ação pausa_automatica, que expira as sessões abertas na Stripe):
      denúncias: report_pause_accounts contas diferentes, de redes diferentes, com a idade mínima, em denúncias ainda não
        decididas. Vale também para a campanha que a equipe já tinha pausado. Só o dono do site retoma.
      cadastro na Stripe: a conta da igreja deixou de poder receber (account.updated, desautorização e o agendador). Volta
        sozinha quando a conta volta a receber (retomada_automatica).
      contas atrasadas: uma campanha da igreja com a prestação de contas atrasada além da tolerância (late_grace_days). Volta
        sozinha quando os comprovantes chegam.
    Aviso campanha_pausa_auto no sino da equipe e por e-mail, e WhatsApp ao dono do site. A página diz só o fato, sem
    detalhes.
  - Fila em /ademir/arrecadacao/denuncias: uma linha por campanha, com a contagem por motivo, a contagem que pausa, as
    campanhas pausadas sozinhas e as suspensas; e /ademir/arrecadacao/denuncias/<id> com as denúncias, o histórico e as
    decisões: arquivar, pedir correção (com prazo; a campanha volta a receber), retomar as contribuições, suspender, liberar
    a suspensão e retirar do ar, com reembolso forçado opcional de todas as contribuições.
  - Suspensão e retirada (fund_states, com motivo): avisos campanha_suspensa e campanha_retirada à equipe (sino e e-mail).
    Suspensa: a página pública mostra só o aviso. Retirada: 404 para o público; o recibo de quem contribuiu continua.
  - Suspensão da igreja em /ademir/arrecadacao/igrejas (fund_connect) suspende as campanhas dela (mod_kind 'igreja'), e a
    reativação libera as que a suspensão da igreja suspendeu.
  - Reembolso forçado ao retirar: todas as contribuições pagas, pelo fluxo da etapa 9 (fund_refunds.refund, source 'dono',
    forçado), pela conta da igreja. Na hora vão as primeiras REFUND_NOW; o agendador (tick) leva o resto, e também o Pix que
    chegar depois da retirada. Quem contribuiu recebe o aviso de reembolso da etapa 9 (sino e e-mail).
  - O painel da campanha e a tela da equipe mostram o motivo (team_note).

Valores em centavos, instantes em segundos UTC.
"""
import hashlib
import hmac
import ipaddress
import json
import time
from datetime import date, datetime, timedelta

from flask import Blueprint, abort, current_app, flash, redirect, render_template, request, url_for

import fund_campaigns as fcamp
import fund_sign
import fund_states as fst
import fundraising
from accounts import admin_required, current_user
from core import get_db

bp = Blueprint("fund_moderation", __name__)

REPORT_KIND = "campanha"
REASONS = (
    ("fraude", "Fraude ou golpe"),
    ("uso", "O dinheiro não está sendo usado como no plano"),
    ("enganoso", "Foto ou texto enganoso"),
    ("dados_pessoais", "Dados pessoais expostos"),
    ("outro", "Outro motivo"),
)
NOTE_MAX = 300
REFUND_NOW = 20            # reembolsos forçados na hora da retirada; o agendador leva o resto
REFUND_BATCH = 50          # reembolsos por campanha em cada rodada do agendador
REFUND_CAMPAIGNS = 20      # campanhas retiradas por rodada; a rodada seguinte continua de onde esta parou
REFUND_CURSOR = "reembolso_cursor"      # fund_settings: o id da última campanha retirada que o agendador viu
SWEEP_BATCH = 500          # campanhas abertas ou pausadas por rodada (Stripe e contas atrasadas)
SWEEP_CURSOR = "moderacao_cursor"       # fund_settings: o id da última campanha que a varredura viu
FIX_DAYS = (3, 7, 15, 30)
PAUSE_CODE = {"stripe": 1, "denuncias": 2, "contas": 3}          # ref2 do aviso campanha_pausa_auto
PAUSE_WHY = {"stripe": "a conta de recebimento da igreja não pode receber agora (cadastro na Stripe ou termo de adesão)", "denuncias": "a campanha recebeu denúncias de contas diferentes",
             "contas": "a prestação de contas de uma campanha da igreja passou da tolerância"}
OUTCOMES = {"arquivada": "Arquivadas", "correcao": "Correção pedida", "suspensa": "Campanha suspensa", "retirada": "Campanha retirada"}
HISTORY = {"campanha_denuncia": "Denúncia", "campanha_pausa_automatica": "Pausa automática", "campanha_retomada_automatica": "Voltou sozinha",
           "campanha_retomar_site": "Contribuições retomadas pela Bíblia de Bolso", "campanha_suspender": "Suspensa",
           "campanha_liberar": "Suspensão liberada", "campanha_retirar": "Retirada do ar", "denuncias_arquivadas": "Denúncias arquivadas",
           "denuncias_correcao": "Correção pedida", "campanha_pausar": "Pausada pela equipe", "campanha_retomar": "Retomada pela equipe",
           "reembolso_forcado": "Reembolso forçado"}


def init(db):
    have = {r[1] for r in db.execute("PRAGMA table_info(fund_campaigns)")}
    for col, decl in (("pause_kind", "TEXT NOT NULL DEFAULT ''"),       # '' (equipe), denuncias, stripe, contas
                      ("mod_kind", "TEXT NOT NULL DEFAULT ''"),         # '' , campanha, igreja (suspensa), retirada
                      ("mod_reason", "TEXT NOT NULL DEFAULT ''"), ("mod_at", "INTEGER"), ("mod_by", "INTEGER"),
                      ("refund_all_at", "INTEGER"),                     # retirada com reembolso forçado de todas as contribuições
                      ("fix_until", "TEXT NOT NULL DEFAULT ''"), ("fix_note", "TEXT NOT NULL DEFAULT ''")):
        if col not in have:
            db.execute(f"ALTER TABLE fund_campaigns ADD COLUMN {col} {decl}")
    db.execute("CREATE INDEX IF NOT EXISTS fund_campaigns_refund_all ON fund_campaigns(refund_all_at) WHERE refund_all_at IS NOT NULL")


def _now():
    return int(time.time())


def _day(stamp, fmt="%d/%m/%Y"):
    return datetime.fromtimestamp(stamp, fundraising.BRT).strftime(fmt) if stamp else ""


def _church(name):
    name = name or ""
    return name if name.lower().startswith("igreja") else f"igreja {name}"


# ───────── a denúncia
def network(ip):
    """A rede de onde veio a denúncia, sem guardar o IP: HMAC do /24 (IPv4) ou do /48 (IPv6). '' se não dá para ler."""
    try:
        addr = ipaddress.ip_address((ip or "").strip())
    except ValueError:
        return ""
    if addr.version == 6 and addr.ipv4_mapped:
        addr = addr.ipv4_mapped
    net = ipaddress.ip_network(f"{addr}/{24 if addr.version == 4 else 48}", strict=False)
    return hmac.new(fund_sign._key("rede-denuncia"), str(net).encode(), hashlib.sha256).hexdigest()[:24]


def account_days(db, uid):
    row = db.execute("SELECT julianday('now') - julianday(created_at) AS d FROM users WHERE id=?", (uid,)).fetchone()
    return max(0.0, row["d"] or 0.0) if row else 0.0


def reported(db, cid, uid):
    return db.execute("SELECT 1 FROM community_reports WHERE kind=? AND target_id=? AND reporter_id=?", (REPORT_KIND, cid, uid)).fetchone() is not None


def report(db, camp, user, reason, note, ip, now=None):
    """Grava a denúncia (uma por conta e campanha) e confere a pausa. Devolve False se a conta já tinha denunciado."""
    now = now or _now()
    pol = fundraising.policy(db)
    days = account_days(db, user["id"])
    counted = int(days >= (pol.get("report_min_account_days") or 0))
    with db:
        fresh = db.execute("""INSERT OR IGNORE INTO community_reports(kind,target_id,reporter_id,reason,note,created,group_id,net,counted)
                              VALUES(?,?,?,?,?,?,?,?,?)""",
                           (REPORT_KIND, camp["id"], user["id"], reason, note[:NOTE_MAX], now, camp["group_id"], network(ip), counted)).rowcount
        if fresh:
            fundraising.audit(db, user, "campanha_denuncia", {"reason": reason, "note": note, "status": camp["status"], "conta": bool(counted)},
                              group_id=camp["group_id"], campaign_id=camp["id"])
    if fresh:
        check(db, camp["id"], now)
    return bool(fresh)


def tally(db, cid):
    """As denúncias ainda não decididas: {'n': todas, 'eligible': de contas com a idade mínima, 'nets': redes diferentes entre
    essas (é o número que pausa), 'reasons': {motivo: n}}."""
    row = db.execute("""SELECT count(*) AS n, COALESCE(SUM(r.counted), 0) AS eligible,
                               count(DISTINCT CASE WHEN r.counted=1 THEN (CASE WHEN r.net='' THEN 'u' || r.reporter_id ELSE r.net END) END) AS nets
                        FROM community_reports r JOIN users u ON u.id=r.reporter_id AND u.disabled=0
                        WHERE r.kind=? AND r.target_id=? AND r.resolved=0""", (REPORT_KIND, cid)).fetchone()
    reasons = {r["reason"]: r["n"] for r in db.execute("""SELECT reason, count(*) AS n FROM community_reports WHERE kind=? AND target_id=?
                                                            AND resolved=0 GROUP BY reason""", (REPORT_KIND, cid))}
    return {"n": row["n"], "eligible": row["eligible"], "nets": row["nets"], "reasons": reasons}


def pause_at(db):
    return int(fundraising.policy(db).get("report_pause_accounts") or 3)


def check(db, cid, now=None):
    """Pausa as contribuições quando as denúncias chegam ao número da política. True se pausou agora."""
    camp = fcamp.campaign(db, cid)
    if camp is None or camp["status"] not in fst.LIVE or camp["pause_kind"] == "denuncias":
        return False
    t = tally(db, cid)
    if t["nets"] < pause_at(db):
        return False
    return _auto(db, cid, "pausa_automatica", "denuncias", f"Denúncias de {t['nets']} contas diferentes", now)


def _auto(db, cid, action, why, reason, now=None):
    try:
        fst.apply(db, cid, action, None, now=now, motivo=why, reason=reason)
    except fst.Refused:
        return False
    _send_soon(db)
    return True


def _send_soon(db):
    import fund_refunds
    fund_refunds._send_soon(db)


# ───────── avisos (dentro da transação da mudança de estado)
def _team(db, camp):
    import fund_notices
    return fund_notices.team(db, camp)


def _panel_url(cid):
    return fund_sign._base_url() + url_for("fund_panel.panel", cid=cid)


def _queue_mail(db, camp, ids, key, subject, lines):
    """Um e-mail por pessoa da equipe, na fila da arrecadação (sai depois da transação; o que falhar sai pelo agendador)."""
    import fund_refunds
    if not ids:
        return
    marks = ",".join("?" * len(ids))
    for p in db.execute(f"""SELECT u.id, u.email, COALESCE(NULLIF(pr.display_name,''), u.name) AS name FROM users u
                            LEFT JOIN user_profiles pr ON pr.user_id=u.id WHERE u.disabled=0 AND u.id IN ({marks})""", tuple(ids)):
        if not fund_sign.email_ok(p["email"]):
            continue
        hello = f"Olá, {(p['name'] or '').split()[0]}." if (p["name"] or "").split() else "Olá."
        body = "\n\n".join([hello] + list(lines) + [f"Veja no painel da campanha: {_panel_url(camp['id'])}", "Bíblia de Bolso"])
        fund_refunds.queue_mail(db, key, p["email"], subject, body)


def _church_name(db, camp):
    row = db.execute("SELECT name FROM groups WHERE id=?", (camp["group_id"],)).fetchone()
    return row["name"] if row else ""


def paused_notice(db, camp, g, why, now):
    """campanha_pausa_auto: sino e e-mail para a equipe, WhatsApp para o dono do site."""
    import fund_notices
    import notify
    ids = _team(db, camp)
    fund_notices._notify_each(db, ids, "campanha_pausa_auto", camp["id"], ref2=PAUSE_CODE[why], now=now)
    title = camp["title"] or "sem título"
    lines = [f"As contribuições da campanha {title} foram pausadas porque {PAUSE_WHY[why]}.",
             {"denuncias": "A página continua no ar. A Bíblia de Bolso vai analisar e decidir; enquanto isso, só ela retoma as contribuições.",
              "stripe": "Abra a página da arrecadação da igreja para ver o que falta. As contribuições voltam sozinhas quando a conta de "
                        "recebimento estiver em dia.",
              "contas": "Envie os comprovantes atrasados no painel da campanha. As contribuições voltam sozinhas quando a prestação de contas "
                        "estiver em dia."}[why]]
    _queue_mail(db, camp, ids, f"pausa-{why}-{camp['id']}-{now}", f"Contribuições pausadas: {title[:60]}", lines)
    notify.queue(db, "campanha_pausa_auto", f"Contribuições pausadas sozinhas na campanha “{title[:80]}”, da {_church(g['name'])[:60]}: "
                 f"{PAUSE_WHY[why]}. Veja em /ademir/arrecadacao/denuncias/{camp['id']}.")


def suspended_notice(db, camp, g, kind, reason, now, refund=False):
    """campanha_suspensa e campanha_retirada: sino e e-mail para a equipe, com o motivo no e-mail e no painel."""
    import fund_notices
    ids = _team(db, camp)
    fund_notices._notify_each(db, ids, kind, camp["id"], now=now)
    title = camp["title"] or "sem título"
    if kind == "campanha_suspensa":
        subject = f"Campanha suspensa: {title[:60]}"
        lines = [f"A Bíblia de Bolso suspendeu a campanha {title}. Motivo: {reason.rstrip('.')}.",
                 "A página mostra só o aviso de suspensão e nada é cobrado enquanto isso. O dinheiro já recebido continua na conta da "
                 "igreja na Stripe."]
    else:
        subject = f"Campanha retirada do ar: {title[:60]}"
        lines = [f"A Bíblia de Bolso retirou a campanha {title} do ar. Motivo: {reason.rstrip('.')}.",
                 "A página não aparece mais para o público, no mapa nem na busca. Quem contribuiu continua vendo o recibo."]
        if refund:
            lines.append("Todas as contribuições serão reembolsadas pela conta da igreja na Stripe, ao mesmo meio de pagamento, e quem "
                         "contribuiu recebe um aviso.")
    _queue_mail(db, camp, ids, f"{kind}-{camp['id']}-{now}", subject, lines)


TEAM_MAIL = {
    "retomada": ("Contribuições retomadas: {title}", ["A Bíblia de Bolso analisou a campanha {title} e retomou as contribuições."]),
    "liberada": ("Campanha liberada: {title}", ["A Bíblia de Bolso liberou a suspensão da campanha {title}. Ela voltou a ficar como estava."]),
    "correcao": ("Correção pedida na campanha {title}", ["A Bíblia de Bolso analisou denúncias da campanha {title} e pede uma correção até "
                                                         "{until}: {note}", "A campanha continua no ar e recebendo contribuições. Sem a "
                                                         "correção no prazo, a Bíblia de Bolso pode suspender a campanha."]),
}


def team_mail(db, camp, g, what, now, **values):
    title = camp["title"] or "sem título"
    subject, lines = TEAM_MAIL[what]
    values = dict(values, title=title)
    _queue_mail(db, camp, _team(db, camp), f"{what}-{camp['id']}-{now}", subject.format(**values)[:200],
                [line.format(**values) for line in lines])


# ───────── textos
def public_pause_text(camp):
    """A frase da página para a pausa automática (sem detalhes), ou None quando a pausa é da equipe."""
    return {"stripe": "Contribuições pausadas enquanto a igreja resolve um cadastro na Stripe. Nada foi cobrado de quem tentou agora.",
            "denuncias": "Contribuições pausadas enquanto a Bíblia de Bolso confere a campanha. As novidades continuam aqui.",
            "contas": "Contribuições pausadas enquanto a igreja apresenta os comprovantes atrasados. As novidades continuam aqui.",
            }.get(camp.get("pause_kind") or "")


def team_note(db, camp):
    """O que a equipe (painel e tela da campanha) lê sobre a moderação: {'tone', 'text'} ou None."""
    st = camp["status"]
    if st == "suspensa":
        text = f"A Bíblia de Bolso suspendeu a campanha em {_day(camp.get('mod_at'))}. Motivo: {(camp.get('mod_reason') or '').rstrip('.')}."
        if camp.get("mod_kind") == "igreja":
            text += " A suspensão é da arrecadação da igreja inteira."
        return {"tone": "bad", "text": text + " Nada é cobrado enquanto isso; o dinheiro já recebido continua na conta da igreja."}
    if st == "retirada" and camp.get("mod_kind") == "retirada":
        text = f"A Bíblia de Bolso retirou a campanha do ar em {_day(camp.get('mod_at'))}. Motivo: {(camp.get('mod_reason') or '').rstrip('.')}."
        if camp.get("refund_all_at"):
            text += " As contribuições estão sendo reembolsadas pela conta da igreja na Stripe."
        return {"tone": "bad", "text": text}
    if st == "pausada" and camp.get("pause_kind") in fst.AUTO_PAUSES:
        since = _day(camp.get("status_at"))
        return {"tone": "bad", "text": f"As contribuições foram pausadas sozinhas em {since} porque {PAUSE_WHY[camp['pause_kind']]}. "
                                       + fst.AUTO_PAUSE_TEAM[camp["pause_kind"]]}
    if camp.get("fix_until") and st in fst.LIVE:
        until = fcamp.show_date(camp["fix_until"])
        return {"tone": "warn", "text": f"A Bíblia de Bolso pediu uma correção até {until}: {camp.get('fix_note') or ''}"}
    return None


# ───────── igreja suspensa, Stripe e contas atrasadas
def church_suspended(db, gid, actor, reason, now=None):
    """A igreja foi suspensa em /ademir/arrecadacao/igrejas: as campanhas publicadas dela vão para suspensa."""
    n = 0
    for r in db.execute(f"""SELECT id FROM fund_campaigns WHERE group_id=? AND status IN ({','.join('?' * len(fst.BY_ACTION['suspender'].sources))})
                            ORDER BY id""", (gid, *fst.BY_ACTION["suspender"].sources)).fetchall():
        try:
            fst.apply(db, r["id"], "suspender", actor, now=now, motivo="igreja", reason=reason)
            n += 1
        except fst.Refused:
            current_app.logger.warning("Campanha %s não foi suspensa com a igreja.", r["id"])
    if n:
        _send_soon(db)
    return n


def church_reactivated(db, gid, actor, now=None):
    """A igreja foi reativada: as campanhas que a suspensão da igreja suspendeu voltam ao estado anterior."""
    n = 0
    for r in db.execute("SELECT id FROM fund_campaigns WHERE group_id=? AND status='suspensa' AND mod_kind='igreja' ORDER BY id", (gid,)).fetchall():
        try:
            fst.apply(db, r["id"], "liberar", actor, now=now)
            n += 1
        except fst.Refused:
            current_app.logger.warning("Campanha %s não foi liberada com a igreja.", r["id"])
    if n:
        _send_soon(db)
    return n


def stripe_changed(db, gid, now=None):
    """A conta da igreja mudou na Stripe: pausa as abertas que não podem mais receber, retoma as que voltaram a poder."""
    import fund_connect
    acc = fund_connect.account(db, gid)
    if not acc or acc["status"] != "aprovada" or not fundraising.is_open(db):
        return 0
    n = 0
    for r in db.execute("SELECT id FROM fund_campaigns WHERE group_id=? AND status IN ('aberta','pausada') ORDER BY id", (gid,)).fetchall():
        camp = fcamp.campaign(db, r["id"])
        ok = fund_connect.receiver(db, gid, camp) is not None
        if camp["status"] == "aberta" and not ok:
            n += _auto(db, camp["id"], "pausa_automatica", "stripe", "A conta da igreja na Stripe não pode receber agora", now)
        elif camp["status"] == "pausada" and camp["pause_kind"] == "stripe" and ok:
            n += _auto(db, camp["id"], "retomada_automatica", "stripe", "A conta da igreja na Stripe voltou a receber", now)
    return n


def _late_groups(db, gids):
    """{grupo: True} para as igrejas com uma campanha de contas atrasadas além da tolerância."""
    import fund_proofs
    return {gid: any(s["past_grace"] for _, s in fund_proofs.late_for_group(db, gid)) for gid in gids}


def _page(db, key, where, args, limit):
    """Até `limit` campanhas que atendem `where`, de id maior que o cursor guardado em fund_settings (`key`); ao chegar ao
    fim, volta ao começo sem passar de onde começou. O cursor já fica no fim da página: uma campanha que falha não segura as
    outras, e todas passam pelo agendador, por mais campanhas que haja (como fund_proofs.tick)."""
    raw = fundraising._setting(db, key, "0")
    start = int(raw) if str(raw).isdigit() else 0
    sql = f"SELECT * FROM fund_campaigns WHERE {where} AND id>?{{}} ORDER BY id LIMIT ?"
    rows = db.execute(sql.format(""), (*args, start, limit)).fetchall()
    if len(rows) < limit and start:
        rows += db.execute(sql.format(" AND id<=?"), (*args, 0, start, limit - len(rows))).fetchall()
    if rows:
        with db:
            fundraising._set(db, key, str(rows[-1]["id"]))
    return rows


def sweep(db, now=None):
    """Agendador: a Stripe (se um aviso não chegou) e as contas atrasadas, nas campanhas que recebem ou estão pausadas.
    Vê até SWEEP_BATCH campanhas por rodada, a partir de onde a rodada anterior parou (SWEEP_CURSOR)."""
    ids = [r["id"] for r in _page(db, SWEEP_CURSOR, "status IN ('aberta','pausada')", (), SWEEP_BATCH)]
    out = {"stripe": 0, "contas": 0}
    if not ids:
        return out
    marks = ",".join("?" * len(ids))
    for gid in sorted({r[0] for r in db.execute(f"SELECT DISTINCT group_id FROM fund_campaigns WHERE id IN ({marks})", ids)}):
        out["stripe"] += stripe_changed(db, gid, now)
    # de novo: a Stripe pode ter mudado o estado de alguma
    rows = db.execute(f"""SELECT id, group_id, status, pause_kind FROM fund_campaigns WHERE id IN ({marks})
                          AND status IN ('aberta','pausada') ORDER BY id""", ids).fetchall()
    late = _late_groups(db, {r["group_id"] for r in rows})
    for r in rows:
        if r["status"] == "aberta" and late.get(r["group_id"]):
            out["contas"] += _auto(db, r["id"], "pausa_automatica", "contas", "Prestação de contas atrasada além da tolerância", now)
        elif r["status"] == "pausada" and r["pause_kind"] == "contas" and not late.get(r["group_id"]):
            out["contas"] += _auto(db, r["id"], "retomada_automatica", "contas", "Prestação de contas em dia", now)
    return out


# ───────── reembolso forçado (retirada)
def refund_all(db, cid, limit=None):
    """Reembolsa o que sobrou de cada contribuição paga de uma campanha retirada com reembolso. {'feitos', 'faltam', 'erros'}."""
    import fund_give
    import fund_refunds
    limit = REFUND_NOW if limit is None else limit
    camp = fcamp.campaign(db, cid)
    out = {"feitos": 0, "faltam": 0, "erros": 0}
    if camp is None or camp["status"] != "retirada" or not camp["refund_all_at"]:
        return out
    actor = db.execute("SELECT * FROM users WHERE id=?", (camp["mod_by"],)).fetchone() if camp["mod_by"] else None
    actor = dict(actor) if actor else None
    reason = f"Campanha retirada do ar pela Bíblia de Bolso: {camp['mod_reason']}"
    rows = db.execute("SELECT id FROM fund_donations WHERE campaign_id=? AND livemode=? AND status='paid' ORDER BY paid_at, id",
                      (cid, fund_give.live())).fetchall()
    for r in rows:
        row = fund_give.donation(db, r["id"])
        left = fund_refunds.room(db, row)
        if left <= 0:
            continue
        if out["feitos"] + out["erros"] >= limit:
            out["faltam"] += 1
            continue
        try:
            fund_refunds.refund(db, row, left, reason, actor, source="dono", forced=True)
            out["feitos"] += 1
        except fund_refunds.Refused:          # contestação aberta, a Stripe não respondeu: o agendador tenta de novo
            out["erros"] += 1
    return out


def refund_due(db):
    """As campanhas retiradas com reembolso que ainda têm o que reembolsar (fund_refunds.room > 0 numa contribuição paga:
    o resto da retirada, um reembolso que falhou, o Pix que chegou depois, a contestação ganha), até REFUND_CAMPAIGNS por
    rodada, a partir de onde a rodada anterior parou (REFUND_CURSOR). As que já terminaram não ocupam lugar."""
    import fund_give
    import fund_refunds
    where = f"""status='retirada' AND refund_all_at IS NOT NULL AND EXISTS (SELECT 1 FROM fund_donations d
                WHERE d.campaign_id=fund_campaigns.id AND d.livemode=? AND d.status='paid' AND {fund_refunds.ROOM_SQL} > 0)"""
    return _page(db, REFUND_CURSOR, where, (fund_give.live(),), REFUND_CAMPAIGNS)


def tick(db, now=None):
    """Agendador (dentro de /loja/tarefas): Stripe e contas atrasadas, reembolsos forçados que faltam e o prazo de correção
    vencido (WhatsApp ao dono do site, uma vez)."""
    import fund_notices
    import notify
    now = now or _now()
    out = sweep(db, now)
    out["reembolsos"] = 0
    for r in refund_due(db):
        out["reembolsos"] += refund_all(db, r["id"], REFUND_BATCH)["feitos"]
    today = datetime.fromtimestamp(now, fundraising.BRT).date().isoformat()
    out["correcoes"] = 0
    for r in db.execute("SELECT * FROM fund_campaigns WHERE fix_until!='' AND fix_until<? AND status IN ('aberta','pausada')", (today,)).fetchall():
        camp = dict(r)
        with db:
            if fund_notices._once(db, camp, f"correcao:{camp['fix_until']}", now):
                notify.queue(db, "campanha_correcao", f"Venceu em {fcamp.show_date(camp['fix_until'])} o prazo da correção pedida na campanha "
                             f"“{camp['title'][:80]}”. Veja em /ademir/arrecadacao/denuncias/{camp['id']}.")
                out["correcoes"] += 1
    return out


# ───────── decisões do dono do site
class Refused(Exception):
    def __init__(self, text):
        super().__init__(text)
        self.text = text


def close_reports(db, cid, outcome, removed):
    """Fecha as denúncias ainda abertas da campanha. removed: a campanha saiu (suspensa ou retirada), e quem denunciou recebe
    o aviso denuncia_ok. Dentro da transação de quem chama. Devolve quantas fechou."""
    import friends
    reporters = [r[0] for r in db.execute("SELECT DISTINCT reporter_id FROM community_reports WHERE kind=? AND target_id=? AND resolved=0",
                                          (REPORT_KIND, cid))]
    db.execute("UPDATE community_reports SET resolved=1, outcome=? WHERE kind=? AND target_id=? AND resolved=0", (outcome, REPORT_KIND, cid))
    if removed:
        for uid in reporters:
            friends.notify(db, uid, "denuncia_ok", None, None)
    return len(reporters)


def _resume_if_reported(db, cid, actor):
    """Depois de arquivar ou pedir correção: a pausa por denúncias acaba. Devolve a frase do que aconteceu."""
    camp = fcamp.campaign(db, cid)
    if camp["status"] != "pausada" or camp["pause_kind"] != "denuncias":
        return ""
    try:
        fst.apply(db, cid, "retomar_site", actor)
        return " As contribuições voltaram."
    except fst.Refused as e:
        return f" As contribuições continuam pausadas: {e.text}"


def decide(db, cid, action, actor, form):
    """Uma decisão da fila. Devolve a frase para a tela; levanta Refused (nada muda)."""
    camp = fcamp.campaign(db, cid)
    if camp is None:
        abort(404)
    reason = " ".join((form.get("reason") or "").split())[:fst.REASON_MAX]
    now = _now()
    if action in ("arquivar", "corrigir"):
        t = tally(db, cid)
        if not t["n"] and action == "arquivar":
            raise Refused("Não há denúncias abertas para arquivar.")
        if action == "corrigir":
            if camp["status"] not in fst.LIVE:
                raise Refused("A correção vale para campanha aberta ou pausada.")
            if len(reason) < fst.REASON_MIN:
                raise Refused(f"Escreva o que a igreja precisa corrigir, com pelo menos {fst.REASON_MIN} letras. A igreja lê.")
            days = form.get("dias", type=int)
            if days not in FIX_DAYS:
                raise Refused("Escolha o prazo da correção.")
            until = (fcamp.today() + timedelta(days=days)).isoformat()
        g = db.execute("SELECT * FROM groups WHERE id=?", (camp["group_id"],)).fetchone()
        with db:
            n = close_reports(db, cid, "arquivada" if action == "arquivar" else "correcao", False)
            if action == "corrigir":
                db.execute("UPDATE fund_campaigns SET fix_until=?, fix_note=? WHERE id=?", (until, reason, cid))
                team_mail(db, camp, g, "correcao", now, until=fcamp.show_date(until), note=reason.rstrip(".") + ".")
            fundraising.audit(db, actor, "denuncias_arquivadas" if action == "arquivar" else "denuncias_correcao",
                              {"denuncias": n, **({"motivo": reason} if reason else {}), **({"ate": until} if action == "corrigir" else {})},
                              group_id=camp["group_id"], campaign_id=cid)
        extra = _resume_if_reported(db, cid, actor)
        _send_soon(db)
        if action == "arquivar":
            return "Denúncias arquivadas." + extra
        return f"Correção pedida até {fcamp.show_date(until)}. A equipe recebe o pedido por e-mail." + extra
    if action == "retomar":
        _apply(db, cid, "retomar_site", actor)
        return "Contribuições retomadas. A equipe recebe aviso por e-mail."
    if action == "suspender":
        _apply(db, cid, "suspender", actor, motivo="campanha", reason=reason)
        with db:
            close_reports(db, cid, "suspensa", True)
        return "Campanha suspensa. A página mostra só o aviso e a equipe recebe o motivo."
    if action == "liberar":
        _apply(db, cid, "liberar", actor)
        with db:
            db.execute("UPDATE fund_campaigns SET fix_until='', fix_note='' WHERE id=?", (cid,))
        return "Suspensão liberada. A campanha voltou a ficar como estava."
    if action == "retirar":
        refund = bool(form.get("reembolsar"))
        if refund and (form.get("confirmar") or "").strip().upper() != "REEMBOLSAR":
            raise Refused("Para reembolsar todas as contribuições, digite REEMBOLSAR.")
        _apply(db, cid, "retirar", actor, reason=reason, reembolsar=refund)
        with db:
            close_reports(db, cid, "retirada", True)
        if not refund:
            return "Campanha retirada do ar. A equipe recebe o motivo."
        done = refund_all(db, cid)
        text = f"Campanha retirada do ar. {done['feitos']} reembolso{'s' if done['feitos'] != 1 else ''} feito{'s' if done['feitos'] != 1 else ''}."
        if done["faltam"] or done["erros"]:
            text += " O resto sai pelo agendador, nos próximos minutos."
        return text
    abort(400)


def _apply(db, cid, action, actor, **info):
    try:
        fst.apply(db, cid, action, actor, **info)
    except fst.Refused as e:
        raise Refused(e.text)
    _send_soon(db)


# ───────── telas do dono do site
def open_count(db):
    """Campanhas com denúncias abertas, mais as pausadas sozinhas por denúncias (o número no submenu)."""
    return db.execute("""SELECT count(*) FROM (SELECT target_id FROM community_reports WHERE kind=? AND resolved=0
                         UNION SELECT id FROM fund_campaigns WHERE status='pausada' AND pause_kind='denuncias')""", (REPORT_KIND,)).fetchone()[0]


def _row(db, cid, last=None):
    camp = fcamp.campaign(db, cid)
    if camp is None:
        return None
    g = db.execute("SELECT name, slug FROM groups WHERE id=?", (camp["group_id"],)).fetchone()
    return {"camp": camp, "church": g["name"] if g else "", "t": tally(db, cid), "last": last, "note": team_note(db, camp),
            "label": fst.label(camp["status"])}


def queue_rows(db):
    """Fila: uma linha por campanha com denúncia aberta ou pausa automática por denúncias. As pausadas primeiro."""
    ids = {}
    for r in db.execute("SELECT target_id, max(created) AS last FROM community_reports WHERE kind=? AND resolved=0 GROUP BY target_id",
                        (REPORT_KIND,)):
        ids[r["target_id"]] = r["last"]
    for r in db.execute("SELECT id, status_at FROM fund_campaigns WHERE status='pausada' AND pause_kind='denuncias'"):
        ids.setdefault(r["id"], r["status_at"])
    rows = [x for x in (_row(db, cid, last) for cid, last in ids.items()) if x]
    rows.sort(key=lambda x: (x["camp"]["pause_kind"] != "denuncias", -x["t"]["nets"], -(x["last"] or 0)))
    return rows


def watch_rows(db):
    """Suspensas, pausadas sozinhas por Stripe ou contas, e as com correção pedida."""
    out = []
    for r in db.execute("""SELECT id, status_at FROM fund_campaigns WHERE status='suspensa' OR (status='pausada' AND pause_kind IN ('stripe','contas'))
                           OR (fix_until!='' AND status IN ('aberta','pausada')) ORDER BY status_at DESC LIMIT 100"""):
        row = _row(db, r["id"], r["status_at"])
        if row:
            out.append(row)
    return out


def history(db, cid=None, limit=40):
    """As decisões e os fatos da moderação, mais novos primeiro (de uma campanha ou do site todo)."""
    actions = tuple(HISTORY)
    sql = f"""SELECT a.*, c.title FROM fund_audit a LEFT JOIN fund_campaigns c ON c.id=a.campaign_id
              WHERE a.action IN ({','.join('?' * len(actions))})"""
    args = list(actions)
    if cid:
        sql += " AND a.campaign_id=?"
        args.append(cid)
    else:
        sql += " AND a.action NOT IN ('campanha_denuncia','campanha_pausar','campanha_retomar','reembolso_forcado')"
    out = []
    for r in db.execute(sql + " ORDER BY a.id DESC LIMIT ?", args + [limit]):
        d = json.loads(r["detail_json"] or "{}")
        text = d.get("motivo") or ""
        if r["action"] == "campanha_denuncia":
            text = dict(REASONS).get(d.get("reason"), d.get("reason") or "") + (f": “{d['note']}”" if d.get("note") else "")
            if d.get("conta") is False:
                text += " (conta nova, não conta para a pausa)"
        elif r["action"] == "reembolso_forcado":
            text = f"{fundraising.money(d.get('amount') or 0)}, recibo {d.get('recibo', '')}"
        elif r["action"] == "denuncias_correcao" and d.get("ate"):
            text = f"Até {fcamp.show_date(d['ate'])}: {text}"
        out.append({"when": fund_sign.when(r["created"]), "what": HISTORY[r["action"]], "text": text, "cid": r["campaign_id"],
                    "title": r["title"] or f"Campanha {r['campaign_id']}", "by_site": r["actor_id"] is not None and r["action"] != "campanha_denuncia"})
    return out


def reports_of(db, cid):
    """As denúncias da campanha (sem quem denunciou): abertas primeiro."""
    out = []
    for r in db.execute("""SELECT r.*, julianday(datetime(r.created, 'unixepoch')) - julianday(u.created_at) AS age FROM community_reports r
                           LEFT JOIN users u ON u.id=r.reporter_id WHERE r.kind=? AND r.target_id=? ORDER BY r.resolved, r.created DESC LIMIT 200""",
                        (REPORT_KIND, cid)):
        out.append({"when": fund_sign.when(r["created"]), "reason": dict(REASONS).get(r["reason"], r["reason"]), "note": r["note"],
                    "counted": bool(r["counted"]), "days": max(0, int(r["age"] or 0)), "open": not r["resolved"],
                    "outcome": OUTCOMES.get(r["outcome"], "")})
    return out


def _ctx(db, **extra):
    return dict(subnav=fundraising.subnav("denuncias"), reasons=dict(REASONS), pause_at=pause_at(db), when=fund_sign.when,
                money=fundraising.money, label=fst.label, fix_days=FIX_DAYS, reason_min=fst.REASON_MIN, reason_max=fst.REASON_MAX,
                min_days=fundraising.policy(db).get("report_min_account_days") or 0, **extra)


@bp.get("/ademir/arrecadacao/denuncias")
@admin_required
def admin_page():
    db = get_db()
    return fund_sign._no_store(render_template("admin_fund_reports.html", **_ctx(db, rows=queue_rows(db), watch=watch_rows(db),
                                                                                    recent=history(db), detail=None)))


@bp.route("/ademir/arrecadacao/denuncias/<int:cid>", methods=["GET", "POST"])
@admin_required
def admin_review(cid):
    """Uma campanha: as denúncias, o histórico e as decisões (arquivar, correção, retomar, suspender, liberar, retirar)."""
    db, user = get_db(), current_user()
    camp = fcamp.campaign(db, cid)
    if camp is None or not camp["revision"]:
        abort(404)
    error, status = "", 200
    if request.method == "POST":
        try:
            flash(decide(db, cid, request.form.get("acao", ""), user, request.form))
        except Refused as e:
            error, status = e.text, 422
        else:
            return redirect(url_for("fund_moderation.admin_review", cid=cid), code=303)
    row = _row(db, cid)
    camp = row["camp"]
    import fund_page
    can = {a: camp["status"] in fst.BY_ACTION[t].sources for a, t in (("retomar", "retomar_site"), ("suspender", "suspender"),
                                                                    ("liberar", "liberar"), ("retirar", "retirar"))}
    can["corrigir"] = camp["status"] in fst.LIVE
    import fund_give
    paid = db.execute("SELECT count(*) AS n, COALESCE(SUM(total_cents - refunded_cents - disputed_cents), 0) AS cents FROM fund_donations "
                      "WHERE campaign_id=? AND livemode=? AND status='paid'", (cid, fund_give.live())).fetchone()
    html = render_template("admin_fund_reports.html", **_ctx(db, detail=row, reports=reports_of(db, cid), recent=history(db, cid, 80), can=can,
                                                             error=error, form=request.form if error else {}, page_url=fund_page.path_of(camp),
                                                             panel_url=url_for("fund_panel.panel", cid=cid), paid=paid))
    return fund_sign._no_store((html, status))
