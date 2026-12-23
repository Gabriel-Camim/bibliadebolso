"""Arrecadação, etapa 17: o encerramento da campanha, a sobra e a falta (seções 4.2 e 4.5 da proposta).

O que existe nesta etapa
  - Encerrar (fund_states, ação encerrar, aberta ou pausada → encerrada) de três jeitos, todos pela mesma apply() e uma vez
    só (a troca de estado é condicionada ao estado lido):
      prazo: o agendador (tick(), dentro de /loja/tarefas) e a conferência na hora do acesso (refresh(), na página da
        campanha) encerram a campanha cujo último dia (23:59:59 de Brasília) passou;
      meta: quando a campanha escolheu "encerrar ao bater a meta", a contribuição confirmada que passou da meta encerra na
        mesma transação (close_on_goal(), chamado por fund_notices.after_paid); o agendador pega o que escapar (uma meta
        alcançada por aditivo, por exemplo);
      equipe: quem edita a campanha encerra antes do prazo, com motivo de 10+ letras, que aparece na página. É uma mudança
        sensível (seção 4.4): o dono da página recebe e-mail mesmo que outra pessoa tenha feito. A proposta não pede
        assinatura para encerrar antes: o termo já diz o que acontece com o que entrou (sobra ou falta).
  - Ao encerrar: as sessões de pagamento abertas são expiradas (apply(), e o agendador de fund_give para o que escapar);
    pagamento que chega depois ainda conta (fund_give.mark_paid não olha o estado). O prazo das contas passa a contar do
    dia do encerramento (proof_due = dia + prazo_contas_dias congelado no termo; no prazo, o próprio último dia), e
    fund_proofs lê esse prazo. Aditivo em andamento deixa de valer (fund_amend.drop_open). Aviso campanha_encerrada
    (fund_notices.closed) para quem acompanha e a equipe, com o valor.
  - Sobra e falta (outcome()): o que entrou acima da meta vai para o destino da sobra do termo; abaixo da meta, o que
    entrou vai para o que o termo diz em "se não alcançarmos a meta" (os itens na ordem, ou o outro destino declarado). As
    duas frases aparecem na página da campanha encerrada e na página das contas.

Valores em centavos; datas de calendário AAAA-MM-DD (Brasília); instantes em segundos UTC.
"""
import time
from datetime import date, datetime, timedelta

import fund_campaigns as fcamp
import fundraising

KINDS = ("prazo", "meta", "equipe")
KIND_TEXT = {"prazo": "no fim do prazo", "meta": "ao alcançar a meta", "equipe": "antes do prazo, pela igreja"}
REASON_MIN, REASON_MAX = 10, 300
BATCH = 200


def init(db):
    have = {r[1] for r in db.execute("PRAGMA table_info(fund_campaigns)")}
    for col, decl in (("closed_at", "INTEGER"), ("close_kind", "TEXT NOT NULL DEFAULT ''"), ("close_note", "TEXT NOT NULL DEFAULT ''"),
                      ("closed_by", "INTEGER"), ("proof_due", "TEXT NOT NULL DEFAULT ''")):
        if col not in have:
            db.execute(f"ALTER TABLE fund_campaigns ADD COLUMN {col} {decl}")
    db.execute("CREATE INDEX IF NOT EXISTS fund_campaigns_ends ON fund_campaigns(status, ends_on)")


def _now():
    return int(time.time())


def day_of(stamp):
    return datetime.fromtimestamp(stamp, fundraising.BRT).date()


def _date(iso):
    d = fcamp.parse_date(iso or "")
    return d if isinstance(d, date) else None


def money(cents, short=True):
    return fundraising.money(cents, short)


def past_deadline(camp, today):
    """O último dia da campanha (que vai até 23:59:59 de Brasília) já passou."""
    end = _date(camp["ends_on"])
    return end is not None and end < today


def raised(db, camp):
    """O que entrou (o número da barra): contribuições confirmadas menos reembolsos e contestações."""
    import fund_give
    return fund_give.totals(db, camp["id"])["cents"]


def proof_days(db, camp):
    """Dias para a prestação de contas, congelados no termo (fotografia da revisão em vigor)."""
    row = None
    if camp.get("revision"):
        row = db.execute("SELECT json_extract(snapshot_json, '$.politica.prazo_contas_dias') AS d FROM fund_revisions "
                         "WHERE campaign_id=? AND revision=?", (camp["id"], camp["revision"])).fetchone()
    if row and row["d"] is not None:
        return int(row["d"])
    pol = (fundraising.policy_version(db, camp["policy_version_id"]) if camp.get("policy_version_id") else None) or fundraising.policy(db)
    return int(pol["proof_deadline_days"])


def closed_day(camp):
    """O dia em que a campanha encerrou (Brasília), ou None."""
    if camp.get("close_kind") == "prazo" and _date(camp["ends_on"]):
        return _date(camp["ends_on"])
    stamp = camp.get("closed_at") or (camp.get("status_at") if camp.get("status") in ("encerrada", "concluida") else None)
    return day_of(stamp) if stamp else None


# ───────── a condição e o efeito (fund_states)
def close_block(db, camp, actor, info):
    """Por que encerrar não vale agora, ou ''. Fixa info['motivo'] (a equipe sempre encerra 'antes do prazo')."""
    why = "equipe" if actor else info.get("motivo")
    info["motivo"] = why
    if why not in KINDS:
        return "Motivo do encerramento desconhecido."
    today = day_of(info.get("now") or _now())
    if why == "prazo" and not past_deadline(camp, today):
        return "O prazo da campanha ainda não terminou."
    if why == "meta":
        if camp["on_goal"] != "encerrar":
            return "A campanha escolheu continuar até o prazo depois de bater a meta."
        if not camp["goal_cents"] or raised(db, camp) < camp["goal_cents"]:
            return "A meta ainda não foi alcançada."
    if why == "equipe":
        reason = " ".join((info.get("reason") or "").split())
        if len(reason) < REASON_MIN:
            return f"Escreva o motivo do encerramento com pelo menos {REASON_MIN} letras. Ele aparece na página da campanha."
        info["reason"] = reason[:REASON_MAX]
    return ""


def on_close(db, camp, g, actor, now, info):
    """Efeito do encerramento, dentro da transação de fund_states: datas, prazo das contas, aditivo em andamento e aviso."""
    import fund_amend
    import fund_notices
    why = info["motivo"]
    end = _date(camp["ends_on"])
    day = end if why == "prazo" and end else day_of(now)
    due = day + timedelta(days=proof_days(db, camp))
    db.execute("UPDATE fund_campaigns SET closed_at=?, close_kind=?, close_note=?, closed_by=?, proof_due=? WHERE id=?",
               (now, why, (info.get("reason") or "")[:REASON_MAX] if why == "equipe" else "", actor["id"] if actor else None,
                due.isoformat(), camp["id"]))
    camp.update(closed_at=now, close_kind=why, proof_due=due.isoformat())
    fund_amend.drop_open(db, camp, actor, now, "A campanha encerrou antes de o aditivo valer.")
    fund_notices.closed(db, camp, raised(db, camp), now)


def close_on_goal(db, camp, now):
    """A contribuição confirmada que passou da meta encerra a campanha que escolheu "encerrar ao bater a meta", na mesma
    transação (já com a trava de escrita da confirmação: ninguém muda o estado no meio). Sem e-mail e sem chamar a Stripe:
    as sessões abertas ainda podem terminar e contam; o agendador de fund_give as expira depois."""
    import fund_states as fst
    info = {"motivo": "meta", "now": now}
    if camp["status"] not in fst.LIVE or close_block(db, camp, None, info):
        return False
    g = db.execute("SELECT * FROM groups WHERE id=?", (camp["group_id"],)).fetchone()
    if g is None:
        return False
    fst._transition(db, camp, g, "encerrar", None, now, info, [])
    return True


# ───────── agendador e conferência na hora do acesso
def _apply(db, cid, why, now):
    import fund_states as fst
    try:
        fst.apply(db, cid, "encerrar", None, now=now, motivo=why)
        return True
    except fst.Refused:
        return False


def refresh(db, camp, now=None):
    """Na hora do acesso: encerra a campanha aberta ou pausada cujo prazo passou. Devolve True se encerrou."""
    now = now or _now()
    if camp.get("status") in ("aberta", "pausada") and past_deadline(camp, day_of(now)):
        return _apply(db, camp["id"], "prazo", now)
    return False


def tick(db, now=None):
    """Agendador: encerra as campanhas cujo prazo passou e as que bateram a meta com "encerrar". {'prazo': n, 'meta': n}."""
    import fund_give
    now = now or _now()
    today = day_of(now).isoformat()
    out = {"prazo": 0, "meta": 0}
    for r in db.execute("""SELECT id FROM fund_campaigns WHERE status IN ('aberta','pausada') AND ends_on!='' AND ends_on<?
                           ORDER BY ends_on, id LIMIT ?""", (today, BATCH)).fetchall():
        out["prazo"] += _apply(db, r["id"], "prazo", now)
    for r in db.execute("""SELECT c.id FROM fund_campaigns c WHERE c.status IN ('aberta','pausada') AND c.on_goal='encerrar' AND c.goal_cents>0
                           AND (SELECT COALESCE(SUM(d.total_cents - d.refunded_cents - d.disputed_cents), 0) FROM fund_donations d
                                WHERE d.campaign_id=c.id AND d.livemode=? AND d.status IN ('paid','refunded')) >= c.goal_cents
                           ORDER BY c.id LIMIT ?""", (fund_give.live(), BATCH)).fetchall():
        out["meta"] += _apply(db, r["id"], "meta", now)
    return out


# ───────── sobra e falta
def outcome(db, camp, got=None, items=None):
    """O que o termo manda fazer com o que entrou: {raised, goal, over, short, surplus, shortfall}. over: quanto passou da
    meta (vai para a sobra declarada); short: quanto faltou (o que entrou vai para o destino de "se não alcançarmos")."""
    got = raised(db, camp) if got is None else got
    goal = camp["goal_cents"] or 0
    return {"raised": got, "goal": goal, "over": max(0, got - goal) if goal else 0, "short": max(0, goal - got) if goal else 0,
            "surplus": _lower(camp["surplus_plan"]), "shortfall": shortfall_dest(db, camp, items)}


def _lower(text):
    text = (text or "").strip().rstrip(".")
    return text[:1].lower() + text[1:]


def shortfall_dest(db, camp, items=None):
    """Para onde vai o que entrou quando a meta não foi alcançada, como o termo diz."""
    if camp["shortfall_mode"] == "outro" and camp["shortfall_plan"]:
        return _lower(camp["shortfall_plan"])
    if items is None:
        items = [dict(r) for r in db.execute("SELECT label FROM fund_plan_items WHERE campaign_id=? ORDER BY position, id", (camp["id"],))]
    first = _lower(items[0]["label"]) if items else ""
    return "os itens do plano, na ordem" + (f", {first} primeiro" if first else "")


def outcome_text(out):
    """A frase da sobra ou da falta (página da campanha e das contas), ou ''."""
    if out["over"]:
        return f"Passou da meta em {money(out['over'])}. Como está no termo, a sobra vai para {out['surplus']}."
    if out["short"] and out["raised"]:
        return f"Faltaram {money(out['short'])} para a meta. Como está no termo, o que entrou vai para {out['shortfall']}."
    return ""


def page_note(db, camp, prog, items, proof_until):
    """O aviso da página para a campanha encerrada: quando, como, com quanto, sobra ou falta e o prazo das contas."""
    at = closed_day(camp)
    when = f"{at:%d/%m/%Y}" if at else ""
    how = {"meta": " ao alcançar a meta", "equipe": " antes do prazo pela igreja"}.get(camp.get("close_kind") or "", "")
    if prog["count"] == 0:
        text = f"Encerrada em {when}{how}, sem contribuições."
    else:
        text = f"Encerrada em {when}{how} com {prog['raised_text']} de {prog['count_text']}."
    if camp.get("close_kind") == "equipe" and camp.get("close_note"):
        text += f" Motivo: “{camp['close_note'].rstrip('.')}.”"
    extra = outcome_text(outcome(db, camp, prog["raised"], items))
    if extra:
        text += " " + extra
    if proof_until:
        text += f" A igreja tem até {proof_until:%d/%m/%Y} para apresentar os comprovantes."
    return ("info", text)


def mail_lines(camp):
    due = _date(camp.get("proof_due"))
    return [f"O prazo para apresentar os comprovantes na página da campanha vai até {due:%d/%m/%Y}."] if due else []


def closed_flash(db, camp):
    due = _date(camp.get("proof_due"))
    return ("Campanha encerrada. As contribuições pararam e quem acompanha recebe o aviso."
            + (f" O prazo das contas vai até {due:%d/%m/%Y}." if due else ""))

