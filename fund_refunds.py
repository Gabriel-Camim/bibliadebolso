"""Arrecadação, etapa 9: reembolso e contestação.

O que existe nesta etapa
  - Reembolso pela igreja (quem tem `tesouraria`), total ou parcial, com motivo, em /campanhas/<id>/contribuicoes. Nunca passa
    do que sobrou da contribuição (pago, menos o devolvido, o reembolso em andamento e a contestação). Cobrança direta: o
    reembolso é criado na conta da igreja (Stripe-Account). Com destino: na conta do site, com reverse_transfer. Em ambos,
    refund_application_fee segue a política que a campanha guardou (fee_refund): a taxa do site volta na mesma proporção, ou
    fica. Nada de transação aberta enquanto espera a Stripe; o valor sai do total quando a Stripe confirma.
  - Pedido de reembolso de quem contribuiu, pelo link do recibo (/contribuicao/<código>/recibo, sem conta), com motivo, até
    REQUEST_DAYS dias depois do pagamento. A tesouraria aceita (reembolsa o que sobrou) ou recusa com motivo, até o prazo da
    política (refund_reply_days). Sem resposta no prazo, o pedido aparece para o dono do site em /ademir/arrecadacao/reembolsos,
    que pode lembrar a igreja, reembolsar (caso de fraude, fica marcado como forçado) ou encerrar o pedido com motivo.
  - Webhook Connect (fund_connect) e da plataforma (billing, só o modo com destino): refund.created/updated/failed,
    charge.refund.updated, charge.refunded (reembolso feito direto no painel da Stripe) e charge.dispute.* (contestação).
    Idempotentes: cada reembolso e cada contestação é uma linha em fund_adjustments com a chave da Stripe, e um aviso mais
    antigo, ou que volta de um estado final para um em andamento, não muda nada. Evento de uma conta que não é a da
    campanha é recusado (fica registrado em fund_events, sem efeito). Reembolso ou contestação de um pagamento que ainda não
    vimos confirmado responde 503, para a Stripe mandar de novo depois.
  - Contas: refunded_cents (só reembolso confirmado) e disputed_cents (contestação aberta ou perdida; ganha volta) da
    contribuição são refeitos da soma de fund_adjustments a cada aviso, e os dois juntos nunca passam do valor pago. A
    contribuição fica 'refunded' quando não sobra nada. fund_page.received() e a barra já descontam os dois.
  - Taxa do site: reembolso feito pelo site pede refund_application_fee à Stripe. Reembolso feito no painel da Stripe e
    contestação perdida (fee_dispute_lost) devolvem a taxa pelo site (application_fees/<id>/refunds), na proporção, depois
    de gravar (fee_back_state 'due' → 'done'); o agendador tenta de novo o que falhou.
  - Avisos: e-mail a quem contribuiu quando o reembolso sai (e quando o pedido é recusado, com o motivo); sino e e-mail à
    tesouraria quando chega pedido ou contestação; WhatsApp ao dono do site em contestação e pedido sem resposta. Para a
    igreja, nos avisos, nem valor individual nem e-mail de quem contribuiu: o valor aparece só na tela da tesouraria
    (seção 5 da proposta: a tesouraria vê as contribuições), e o e-mail de quem contribuiu nunca.

Valores em centavos; instantes em segundos UTC.
"""
import json
import re
import sqlite3
import time
from datetime import datetime

from flask import Blueprint, abort, current_app, flash, redirect, render_template, request, url_for

import billing
import fund_give
import fund_sign
import fundraising
import staff
from accounts import _is_owner, admin_required, current_user
from core import get_db

bp = Blueprint("fund_refunds", __name__)

BRT = fundraising.BRT
REFUND_OPEN = ("pending", "requires_action")
REFUND_ENDED = ("succeeded", "failed", "canceled")
DISPUTE_FINAL = ("won", "lost", "warning_closed")
REFUND_EVENTS = ("refund.created", "refund.updated", "refund.failed", "charge.refund.updated", "charge.refunded")
DISPUTE_EVENTS = ("charge.dispute.created", "charge.dispute.updated", "charge.dispute.closed",
                  "charge.dispute.funds_withdrawn", "charge.dispute.funds_reinstated")
EVENTS = REFUND_EVENTS + DISPUTE_EVENTS
REQUEST_DAYS = 90          # [Stripe] o Pix aceita devolução por até 90 dias; o cartão, por mais tempo
REASON_MIN, REASON_MAX = 10, 500
BIG_REFUND = 50_000        # reembolso acima de R$ 500 avisa o responsável pela página (seção 4.4)
LIST_MAX = 60
SOURCES = ("igreja", "dono", "pedido", "stripe")
SOURCE_TEXT = {"igreja": "pela tesouraria", "pedido": "a pedido de quem contribuiu", "dono": "pela Bíblia de Bolso",
               "stripe": "no painel da Stripe"}
DISPUTE_TEXT = {"warning_needs_response": "Consulta do banco: responda na Stripe", "warning_under_review": "Consulta do banco em análise",
                "warning_closed": "Consulta encerrada", "needs_response": "Aberta: responda na Stripe", "under_review": "Em análise pelo banco",
                "won": "Ganha pela igreja", "lost": "Perdida"}

LOG_TEXT = {"arrecadacao_reembolso": "reembolsou uma contribuição", "arrecadacao_pedido_recusado": "recusou um pedido de reembolso"}
staff.LOG_TEXT.update(LOG_TEXT)


def init(db):
    db.executescript("""
        -- Cada reembolso e cada contestação, com a chave da Stripe (re_..., dp_...; sim-... na homologação). Nunca é apagado.
        -- amount: reembolso = valor pedido (conta no total só com status 'succeeded'); contestação = o que ainda está fora da
        -- igreja (gross é o valor contestado). fee_back_*: a taxa do site que volta para a igreja por este movimento.
        CREATE TABLE IF NOT EXISTS fund_adjustments (
            id TEXT PRIMARY KEY, donation_id TEXT NOT NULL, kind TEXT NOT NULL CHECK(kind IN ('refund','dispute')),
            amount INTEGER NOT NULL DEFAULT 0 CHECK(amount >= 0), gross INTEGER NOT NULL DEFAULT 0, status TEXT NOT NULL DEFAULT '',
            event_time INTEGER NOT NULL, source TEXT NOT NULL DEFAULT 'stripe' CHECK(source IN ('igreja','dono','pedido','stripe')),
            reason TEXT NOT NULL DEFAULT '', code TEXT NOT NULL DEFAULT '', actor_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
            forced INTEGER NOT NULL DEFAULT 0, due_by INTEGER,
            fee_back_cents INTEGER NOT NULL DEFAULT 0, fee_back_state TEXT NOT NULL DEFAULT ''
                CHECK(fee_back_state IN ('','auto','due','done','kept')), fee_back_id TEXT,
            told INTEGER NOT NULL DEFAULT 0, mailed INTEGER NOT NULL DEFAULT 0, created INTEGER NOT NULL, updated INTEGER NOT NULL
        );
        CREATE INDEX IF NOT EXISTS fund_adjustments_donation ON fund_adjustments(donation_id, kind);
        CREATE INDEX IF NOT EXISTS fund_adjustments_work ON fund_adjustments(fee_back_state, told, mailed);
        CREATE TRIGGER IF NOT EXISTS fund_adjustments_keep BEFORE DELETE ON fund_adjustments
        BEGIN SELECT RAISE(ABORT, 'movimento de dinheiro nao pode ser apagado'); END;
        -- Pedidos de reembolso de quem contribuiu. Um aberto por contribuição.
        CREATE TABLE IF NOT EXISTS fund_refund_requests (
            id INTEGER PRIMARY KEY AUTOINCREMENT, donation_id TEXT NOT NULL, campaign_id INTEGER NOT NULL, group_id INTEGER NOT NULL,
            reason TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'aberto' CHECK(status IN ('aberto','aceito','recusado')),
            created INTEGER NOT NULL, due_at INTEGER NOT NULL, escalated_at INTEGER,
            decided_by INTEGER REFERENCES users(id) ON DELETE SET NULL, decided_as TEXT NOT NULL DEFAULT '',
            decided_reason TEXT NOT NULL DEFAULT '', decided_at INTEGER, adjustment_id TEXT
        );
        CREATE UNIQUE INDEX IF NOT EXISTS fund_refund_requests_open ON fund_refund_requests(donation_id) WHERE status='aberto';
        CREATE INDEX IF NOT EXISTS fund_refund_requests_campaign ON fund_refund_requests(campaign_id, status);
        CREATE INDEX IF NOT EXISTS fund_refund_requests_due ON fund_refund_requests(status, due_at);
    """)
    have = {r[1] for r in db.execute("PRAGMA table_info(fund_donations)")}
    if "charge_id" not in have:
        db.execute("ALTER TABLE fund_donations ADD COLUMN charge_id TEXT")
    if "app_fee_id" not in have:
        db.execute("ALTER TABLE fund_donations ADD COLUMN app_fee_id TEXT")
    db.execute("CREATE INDEX IF NOT EXISTS fund_donations_charge ON fund_donations(charge_id)")


def _now():
    return int(time.time())


def money(cents, short=False):
    return fundraising.money(cents, short)


def when(stamp, fmt="%d/%m/%Y às %H:%M"):
    return datetime.fromtimestamp(stamp, BRT).strftime(fmt) if stamp else ""


def _id(value):
    return value.get("id") if isinstance(value, dict) else value if isinstance(value, str) else None


def _text(raw, limit):
    return " ".join(str(raw or "").split())[:limit]


# ───────── regras da campanha
def _rules(db, campaign_id):
    camp = db.execute("SELECT policy_version_id FROM fund_campaigns WHERE id=?", (campaign_id,)).fetchone()
    return fund_give.rules(db, dict(camp) if camp else {})


def room(db, row):
    """Quanto ainda dá para reembolsar desta contribuição: o pago, menos o devolvido, o reembolso em andamento e o que está em
    contestação. Uma contestação aberta trava o reembolso (a Stripe não reembolsa um pagamento contestado)."""
    moving = db.execute(f"""SELECT COALESCE(SUM(amount),0) FROM fund_adjustments WHERE donation_id=? AND kind='refund'
                            AND status IN ({','.join('?' * len(REFUND_OPEN))})""", (row["id"], *REFUND_OPEN)).fetchone()[0]
    return max(0, row["total_cents"] - row["refunded_cents"] - row["disputed_cents"] - moving)


def open_dispute(db, donation_id):
    return db.execute(f"""SELECT * FROM fund_adjustments WHERE donation_id=? AND kind='dispute'
                          AND status NOT IN ({','.join('?' * len(DISPUTE_FINAL))}) AND status NOT LIKE 'warning%'
                          ORDER BY event_time DESC LIMIT 1""", (donation_id, *DISPUTE_FINAL)).fetchone()


def dispute_left(obj, kind):
    """Quanto a contestação ainda tira da igreja. O extrato da contestação (balance_transactions) diz cada movimento, e a
    devolução pode ser parcial. Ganha (ou consulta do banco, que não move dinheiro), volta tudo."""
    gross = int(obj.get("amount") or 0)
    moves = [int(tx["amount"]) for tx in obj.get("balance_transactions") or []
             if isinstance(tx, dict) and (tx.get("currency") or "brl").lower() == "brl" and isinstance(tx.get("amount"), int) and tx["amount"]]
    status = obj.get("status") or ""
    debit, credit = any(m < 0 for m in moves), any(m > 0 for m in moves)
    if debit and credit:
        return max(0, min(gross, -sum(moves)))
    if status in ("won", "warning_closed") or status.startswith("warning_"):
        return 0
    if kind == "charge.dispute.funds_reinstated":      # devolução sem extrato: volta tudo
        return 0
    if debit:
        return max(0, min(gross, -sum(moves)))
    return gross


# ───────── aplicar um reembolso ou uma contestação (dentro da transação)
def _refund_row(db, row, obj, stamp, fee_default):
    key = obj.get("id")
    if not isinstance(key, str) or not re.fullmatch(r"[A-Za-z0-9_]{3,80}", key):
        return "reembolso sem identificação"
    meta = obj.get("metadata") or {}
    if meta.get("fund_donation") and meta["fund_donation"] != row["id"]:
        return "reembolso de outra contribuição"
    amount = max(0, int(obj.get("amount") or 0))
    status = obj.get("status") if isinstance(obj.get("status"), str) else "pending"
    source = meta.get("fund_source") if meta.get("fund_source") in SOURCES else "stripe"
    fee_state = {"1": "auto", "0": "kept"}.get(meta.get("fund_fee"), fee_default)
    now = _now()
    db.execute("""INSERT INTO fund_adjustments(id,donation_id,kind,amount,gross,status,event_time,source,fee_back_state,created,updated)
                  VALUES(?,?,'refund',?,?,?,?,?,?,?,?)
                  ON CONFLICT(id) DO UPDATE SET amount=excluded.amount, gross=excluded.gross, status=excluded.status,
                      event_time=excluded.event_time, updated=excluded.updated
                  WHERE fund_adjustments.donation_id=excluded.donation_id AND fund_adjustments.kind='refund'
                  AND excluded.event_time>=fund_adjustments.event_time
                  AND NOT (fund_adjustments.status IN ('succeeded','failed','canceled') AND excluded.status IN ('pending','requires_action'))
                  AND NOT (fund_adjustments.status IN ('failed','canceled') AND excluded.status='succeeded')""",
               (key, row["id"], amount, amount, status[:30], stamp, source, fee_state, now, now))
    return f"reembolso {status}"


def _dispute_row(db, row, obj, kind, stamp):
    key = obj.get("id")
    if not isinstance(key, str) or not re.fullmatch(r"[A-Za-z0-9_]{3,80}", key):
        return "contestação sem identificação"
    gross = max(0, int(obj.get("amount") or 0))
    status = obj.get("status") if isinstance(obj.get("status"), str) else ""
    due = (obj.get("evidence_details") or {}).get("due_by")
    now = _now()
    db.execute("""INSERT INTO fund_adjustments(id,donation_id,kind,amount,gross,status,event_time,source,code,due_by,created,updated)
                  VALUES(?,?,'dispute',?,?,?,?,'stripe',?,?,?,?)
                  ON CONFLICT(id) DO UPDATE SET amount=excluded.amount, gross=excluded.gross, status=excluded.status,
                      event_time=excluded.event_time, due_by=COALESCE(excluded.due_by, fund_adjustments.due_by),
                      code=CASE WHEN excluded.code!='' THEN excluded.code ELSE fund_adjustments.code END, updated=excluded.updated,
                      told=CASE WHEN fund_adjustments.told=2 AND excluded.status NOT LIKE 'warning%' THEN 0 ELSE fund_adjustments.told END
                  WHERE fund_adjustments.donation_id=excluded.donation_id AND fund_adjustments.kind='dispute'
                  AND excluded.event_time>=fund_adjustments.event_time
                  AND NOT (fund_adjustments.status IN ('won','lost','warning_closed') AND excluded.status NOT IN ('won','lost','warning_closed'))""",
               (key, row["id"], dispute_left(obj, kind), gross, status[:30], stamp, str(obj.get("reason") or "")[:40],
                due if isinstance(due, int) else None, now, now))
    return f"contestação {status or 'sem situação'}"


def recompute(db, donation_id):
    """Refaz o devolvido e o contestado da contribuição a partir dos movimentos. Os dois juntos nunca passam do valor pago.
    Também decide quanto da taxa do site volta em cada movimento que acabou de se confirmar."""
    db.execute("""UPDATE fund_donations SET
                  refunded_cents=MIN(total_cents, (SELECT COALESCE(SUM(amount),0) FROM fund_adjustments
                                                   WHERE donation_id=fund_donations.id AND kind='refund' AND status='succeeded')),
                  disputed_cents=(SELECT COALESCE(SUM(amount),0) FROM fund_adjustments WHERE donation_id=fund_donations.id AND kind='dispute')
                  WHERE id=?""", (donation_id,))
    db.execute("UPDATE fund_donations SET disputed_cents=MAX(0, MIN(disputed_cents, total_cents-refunded_cents)) WHERE id=?", (donation_id,))
    db.execute("""UPDATE fund_donations SET status=CASE WHEN refunded_cents+disputed_cents>=total_cents THEN 'refunded' ELSE 'paid' END
                  WHERE id=? AND status IN ('paid','refunded')""", (donation_id,))
    _fee_shares(db, donation_id)


def _fee_shares(db, donation_id):
    """A parte da taxa do site que volta em cada reembolso confirmado (e em cada contestação perdida, se a política mandar),
    acumulada: a soma das partes nunca passa da taxa, e reembolsar tudo devolve a taxa inteira."""
    row = db.execute("SELECT * FROM fund_donations WHERE id=?", (donation_id,)).fetchone()
    if row is None or not row["fee_cents"]:
        return
    adjs = db.execute("SELECT * FROM fund_adjustments WHERE donation_id=? ORDER BY created, id", (donation_id,)).fetchall()
    pol = None
    covered = given = 0
    for a in adjs:
        settled = (a["kind"] == "refund" and a["status"] == "succeeded") or (a["kind"] == "dispute" and a["status"] == "lost")
        if not settled:
            continue
        state = a["fee_back_state"]
        if a["kind"] == "dispute" and state == "":
            pol = pol or _rules(db, row["campaign_id"])
            state = "due" if pol.get("fee_dispute_lost") else "kept"
            db.execute("UPDATE fund_adjustments SET fee_back_state=? WHERE id=?", (state, a["id"]))
        if state == "kept" or state == "":
            continue
        part_of = a["amount"] if a["kind"] == "refund" else a["gross"]
        covered += part_of
        target = row["fee_cents"] if covered >= row["total_cents"] else row["fee_cents"] * covered // row["total_cents"]
        if a["fee_back_cents"] or state == "done":
            given += a["fee_back_cents"]
            continue
        share = max(0, target - given)
        given += share
        new_state = "done" if state == "due" and share == 0 else state
        db.execute("UPDATE fund_adjustments SET fee_back_cents=?, fee_back_state=? WHERE id=?", (share, new_state, a["id"]))


def apply(db, row, kind, obj, stamp, prepared=None):
    """Aplica um aviso de reembolso ou contestação à contribuição (dentro da transação). Devolve a nota do que aconteceu."""
    if obj.get("currency") and str(obj["currency"]).lower() != "brl":
        return "moeda diferente"
    if row["status"] not in ("paid", "refunded"):
        raise billing.StripeUnavailable        # ainda não vimos o pagamento confirmado: a Stripe manda de novo depois
    charge = obj.get("id") if kind == "charge.refunded" else _id(obj.get("charge"))
    fee = _id(obj.get("application_fee")) if kind == "charge.refunded" else None
    if charge or fee:
        db.execute("UPDATE fund_donations SET charge_id=COALESCE(charge_id, ?), app_fee_id=COALESCE(app_fee_id, ?) WHERE id=?",
                   (charge if isinstance(charge, str) else None, fee if isinstance(fee, str) else None, row["id"]))
    if kind in REFUND_EVENTS:
        fee_default = "due" if _rules(db, row["campaign_id"]).get("fee_refund") else "kept"
        if kind == "charge.refunded":
            items = (prepared or {}).get("refunds") or []
            notes = [_refund_row(db, row, r, stamp, fee_default) for r in items if isinstance(r, dict)]
            note = "; ".join(notes) or "sem reembolsos"
        else:
            note = _refund_row(db, row, obj, stamp, fee_default)
    else:
        note = _dispute_row(db, row, obj, kind, stamp)
    recompute(db, row["id"])
    return note


# ───────── de onde vem o aviso
def _refs(obj, kind):
    if kind == "charge.refunded":
        return _id(obj.get("payment_intent")), obj.get("id")
    return _id(obj.get("payment_intent")), _id(obj.get("charge"))


def find(db, obj, kind):
    """A contribuição de um reembolso ou contestação: pelo código no metadata (reembolso feito pelo site), pelo PaymentIntent
    ou pela cobrança. None quando não é daqui."""
    hint = (obj.get("metadata") or {}).get("fund_donation")
    row = fund_give.donation(db, hint) if hint else None
    intent, charge = _refs(obj, kind)
    if row is None and isinstance(intent, str):
        row = db.execute("SELECT * FROM fund_donations WHERE payment_intent=?", (intent,)).fetchone()
    if row is None and isinstance(charge, str):
        row = db.execute("SELECT * FROM fund_donations WHERE charge_id=?", (charge,)).fetchone()
    return row


def _refund_list(obj, row, account):
    """Os reembolsos de uma cobrança (charge.refunded). Desde 2022 a Stripe não manda mais a lista junto: consulta."""
    data = obj.get("refunds") if isinstance(obj.get("refunds"), dict) else None
    if data and isinstance(data.get("data"), list) and not data.get("has_more"):
        return data["data"]
    out = billing._stripe(f"refunds?charge={obj['id']}&limit=100", account=account)
    return [r for r in out.get("data") or [] if isinstance(r, dict)]


def prepare(db, event, account=None):
    """Fora da transação: acha a contribuição e, para charge.refunded, a lista de reembolsos. Pode consultar a Stripe (com a
    conta da igreja, na cobrança direta). Falha de rede vira StripeUnavailable (a Stripe manda o aviso de novo)."""
    kind, obj = event["type"], event["data"]["object"]
    if kind not in EVENTS or not isinstance(obj, dict):
        return {}
    row = find(db, obj, kind)
    intent, _ = _refs(obj, kind)
    if row is None and isinstance(intent, str) and re.fullmatch(r"pi_[A-Za-z0-9_]{1,80}", intent):
        # O aviso pode chegar antes da confirmação do pagamento, quando ainda não guardamos o PaymentIntent.
        sql = "SELECT 1 FROM fund_donations WHERE payment_intent IS NULL AND livemode=? AND created>?"
        args = [fund_give.live(), _now() - 7 * 86400]
        if account:
            sql += " AND stripe_account=?"
            args.append(account)
        if db.execute(sql + " LIMIT 1", args).fetchone():
            pi = billing._stripe(f"payment_intents/{intent}", account=account)
            row = fund_give.donation(db, (pi.get("metadata") or {}).get("fund_donation"))
    if row is None:
        return {"donation": None}
    out = {"donation": row["id"]}
    if kind == "charge.refunded" and isinstance(obj.get("id"), str) and re.fullmatch(r"(ch|py)_[A-Za-z0-9_]{1,80}", obj["id"]):
        mine = account if row["charge_mode"] == "direta" else None
        out["refunds"] = _refund_list(obj, row, mine)
    return out


def on_connect_event(db, event, prepared):
    """Webhook Connect (cobrança direta), dentro da transação. Recusa (sem efeito) o aviso de uma conta que não é a da
    contribuição, de outro ambiente ou de uma contribuição do modo com destino."""
    row = fund_give.donation(db, (prepared or {}).get("donation"))
    if row is None:
        return "contribuição desconhecida"
    if row["stripe_account"] != event["account"] or row["charge_mode"] != "direta":
        current_app.logger.warning("Webhook Connect: aviso de reembolso ou contestação de outra conta recusado (%s).", event["type"])
        return "recusado: conta diferente da campanha"
    if row["livemode"] != int(bool(event.get("livemode"))) or row["livemode"] != fund_give.live():
        return "recusado: outro ambiente"
    return apply(db, row, event["type"], event["data"]["object"], event["created"], prepared)


def prepare_platform(db, event):
    """Webhook da plataforma (/webhooks/stripe), fora da transação: reembolsos e contestações de contribuições no modo com
    destino. None quando o aviso não é de uma contribuição (fica para a loja e o estudo); {'fund': True, ...} quando é."""
    kind, obj = event["type"], event["data"]["object"]
    if kind not in EVENTS or not isinstance(obj, dict) or event.get("account"):
        return None
    hint = (obj.get("metadata") or {}).get("fund_donation")
    try:
        row = find(db, obj, kind)
    except sqlite3.OperationalError:          # banco sem a arrecadação (testes da loja e do estudo com esquema próprio)
        return None
    if row is None:
        intent, _ = _refs(obj, kind)
        waiting = isinstance(intent, str) and db.execute(
            """SELECT 1 FROM fund_donations WHERE payment_intent IS NULL AND charge_mode='destino' AND livemode=? AND created>? LIMIT 1""",
            (fund_give.live(), _now() - 7 * 86400)).fetchone()
        if not hint and not waiting:
            return None
        found = prepare(db, event).get("donation")
        row = fund_give.donation(db, found) if found else None
        if row is None:
            return {"fund": True, "fund_donation": None} if hint else None
    if row["charge_mode"] != "destino":
        return {"fund": True, "fund_donation": None}      # contribuição da cobrança direta: vale só pelo webhook Connect
    out = prepare(db, event)
    return {"fund": True, "fund_donation": row["id"], "refunds": out.get("refunds")}


def on_platform_event(db, event, prepared):
    row = fund_give.donation(db, prepared.get("fund_donation")) if prepared.get("fund_donation") else None
    if row is None or row["charge_mode"] != "destino" or row["livemode"] != fund_give.live():
        return "não é desta plataforma"
    return apply(db, row, event["type"], event["data"]["object"], event["created"], prepared)


# ───────── reembolsar (igreja ou dono do site)
class Refused(Exception):
    def __init__(self, text):
        super().__init__(text)
        self.text = text


def refund(db, row, amount, reason, actor, source="igreja", forced=False):
    """Reembolsa `amount` da contribuição. Confere tudo antes, chama a Stripe fora de transação e grava a resposta.
    Devolve (frase, id do movimento). Refused com a frase quando não dá."""
    row = fund_give.donation(db, row["id"])
    if row is None or row["status"] not in ("paid", "refunded") or row["livemode"] != fund_give.live():
        raise Refused("Só dá para reembolsar uma contribuição confirmada.")
    if open_dispute(db, row["id"]):
        raise Refused("Esta contribuição está em contestação no cartão. Responda a contestação no painel da Stripe; "
                      "enquanto ela estiver aberta, a Stripe não aceita reembolso.")
    left = room(db, row)
    if left <= 0:
        moving = db.execute(f"""SELECT 1 FROM fund_adjustments WHERE donation_id=? AND kind='refund'
                                AND status IN ({','.join('?' * len(REFUND_OPEN))})""", (row["id"], *REFUND_OPEN)).fetchone()
        raise Refused("O reembolso já foi pedido. O valor sai do total quando a Stripe confirmar." if moving
                      else "Esta contribuição já foi toda devolvida.")
    if not isinstance(amount, int) or amount <= 0:
        raise Refused("Escreva o valor do reembolso, como 50 ou 50,00.")
    if amount > left:
        raise Refused(f"O valor passa do que sobrou desta contribuição ({money(left)}).")
    reason = _text(reason, REASON_MAX)
    if len(reason) < REASON_MIN:
        raise Refused("Escreva o motivo com pelo menos 10 letras. Fica no registro.")
    fee_back = bool(_rules(db, row["campaign_id"]).get("fee_refund"))
    tries = db.execute("SELECT count(*) FROM fund_adjustments WHERE donation_id=? AND kind='refund'", (row["id"],)).fetchone()[0]
    now = _now()
    if row["simulated"]:
        result = {"id": f"sim_{row['id'][:12]}_{tries}", "amount": amount, "status": "succeeded", "created": now,
                  "metadata": {"fund_donation": row["id"], "fund_source": source, "fund_fee": "1" if fee_back else "0"}}
    else:
        if not row["payment_intent"]:
            raise Refused("Ainda falta a confirmação da Stripe para esta contribuição.")
        fields = {"payment_intent": row["payment_intent"], "amount": str(amount), "reason": "requested_by_customer",
                  "refund_application_fee": "true" if fee_back else "false",
                  "metadata[fund_donation]": row["id"], "metadata[fund_source]": source, "metadata[fund_fee]": "1" if fee_back else "0"}
        account = None
        if row["charge_mode"] == "destino":
            fields["reverse_transfer"] = "true"       # a Stripe busca a parte da igreja de volta
        else:
            account = row["stripe_account"]
        try:
            # Clique duplo manda a mesma chave (mesmo número de tentativas e valor): a Stripe devolve o mesmo reembolso.
            result = billing._stripe("refunds", fields, idem=f"fund-refund-{row['id']}-{tries}-{amount}", account=account)
        except billing.StripeUnavailable:
            raise Refused("A Stripe não aceitou o reembolso agora. Nada foi devolvido. Tente de novo em instantes "
                          "ou confira o pagamento no painel da Stripe.")
        if not isinstance(result.get("id"), str):
            raise Refused("A Stripe não confirmou o reembolso. Confira no painel da Stripe antes de tentar de novo.")
    with db:
        stamp = result.get("created") if isinstance(result.get("created"), int) else now
        _refund_row(db, row, dict(result, metadata=dict(result.get("metadata") or {}, fund_donation=row["id"], fund_source=source,
                                                         fund_fee="1" if fee_back else "0")), stamp, "auto" if fee_back else "kept")
        db.execute("UPDATE fund_adjustments SET reason=?, actor_id=?, source=?, forced=? WHERE id=?",
                   (reason, actor["id"] if actor else None, source, int(forced), result["id"]))
        recompute(db, row["id"])
        fundraising.audit(db, actor, "reembolso_forcado" if forced else "reembolso",
                          {"donation": row["id"][:8], "amount": amount, "refund": result["id"], "source": source, "reason": reason},
                          group_id=row["group_id"], campaign_id=row["campaign_id"])
        if source != "dono":
            staff.log(db, row["group_id"], actor, "arrecadacao_reembolso", row["campaign_title"][:80])
    if amount > BIG_REFUND and source != "dono":
        _mail_page_owner(db, row, actor, amount)
    try:
        flush(db)                     # o e-mail a quem contribuiu, quando a Stripe já confirmou
    except Exception:
        current_app.logger.warning("Falha ao enviar os avisos de reembolso.")
    status = result.get("status")
    return ("Reembolso feito. O valor já saiu do total da campanha." if status == "succeeded"
            else "Reembolso pedido. O valor sai do total quando a Stripe confirmar."), result["id"]


def _mail_page_owner(db, row, actor, amount):
    """Mudança sensível (seção 4.4): reembolso acima de R$ 500 avisa o responsável pela página, mesmo que outra pessoa o
    tenha feito. O responsável é da tesouraria: o valor pode ir."""
    import fund_connect
    who = fund_connect._owner(db, row["group_id"])
    if not who or (actor and who["owner_id"] == actor["id"]):
        return
    by = fund_give.first_name((actor or {}).get("name") or "") or "Alguém da tesouraria"
    fund_connect.mail_owner(db, row["group_id"], f"Reembolso de {money(amount)} na campanha {row['campaign_title'][:60]}",
                            [f"{by} reembolsou {money(amount)} de uma contribuição da campanha “{row['campaign_title']}”.",
                             "Você recebe este aviso porque reembolsos acima de R$ 500 sempre avisam o responsável pela página.",
                             f"Veja as contribuições: {fund_sign._base_url()}{url_for('fund_refunds.treasury', cid=row['campaign_id'])}"])


# ───────── pedido de quem contribuiu
def request_of(db, donation_id):
    """O pedido mais recente da contribuição (aberto ou decidido), ou None."""
    return db.execute("SELECT * FROM fund_refund_requests WHERE donation_id=? ORDER BY id DESC LIMIT 1", (donation_id,)).fetchone()


def can_ask(db, row, now=None):
    """(pode pedir, frase quando não pode)."""
    now = now or _now()
    if row["status"] not in ("paid",) or not row["paid_at"]:
        return False, ("Esta contribuição já foi toda devolvida." if row["status"] == "refunded" else "")
    last = request_of(db, row["id"])
    if last and last["status"] == "aberto":
        return False, ""
    if row["paid_at"] < now - REQUEST_DAYS * 86400:
        return False, f"O prazo para pedir reembolso por aqui é de {REQUEST_DAYS} dias depois da contribuição. Fale com a igreja."
    if open_dispute(db, row["id"]):
        return False, "Esta contribuição está em contestação no cartão. O banco decide o que volta."
    if room(db, row) <= 0:
        return False, "O reembolso já está a caminho."
    asked = db.execute("SELECT count(*) FROM fund_refund_requests WHERE donation_id=?", (row["id"],)).fetchone()[0]
    if asked >= 3:
        return False, "Você já fez três pedidos para esta contribuição. Fale com a igreja."
    return True, ""


def receipt_ctx(db, row):
    """O que o recibo mostra sobre devoluções: os reembolsos confirmados, a contestação, o pedido e o formulário."""
    refunds = [dict(a) for a in db.execute("""SELECT * FROM fund_adjustments WHERE donation_id=? AND kind='refund'
                                              AND status IN ('succeeded','pending','requires_action') ORDER BY created""", (row["id"],))]
    ok, why = can_ask(db, row)
    last = request_of(db, row["id"])
    days = _rules(db, row["campaign_id"]).get("refund_reply_days") or 7
    return {"refunds": refunds, "ask_ok": ok, "ask_why": why, "ask": dict(last) if last else None, "reply_days": days,
            "disputed": row["disputed_cents"], "reason_min": REASON_MIN, "reason_max": REASON_MAX}


@bp.post("/contribuicao/<token>/reembolso")
def ask(token):
    """Pedido de reembolso pelo link do recibo. O endereço tem o código secreto da contribuição; não precisa de conta."""
    db = get_db()
    row = fund_give.donation(db, token)
    if row is None:
        abort(404)
    back = url_for("fund_give.receipt", token=token) + "#reembolso"
    ok, why = can_ask(db, row)
    if not ok:
        flash(why or "Já existe um pedido de reembolso desta contribuição.")
        return redirect(back, code=303)
    reason = _text(request.form.get("motivo"), REASON_MAX)
    if len(reason) < REASON_MIN:
        flash("Conte o motivo com pelo menos 10 letras. A igreja vai ler.")
        return redirect(back, code=303)
    now = _now()
    days = _rules(db, row["campaign_id"]).get("refund_reply_days") or 7
    try:
        with db:
            db.execute("""INSERT INTO fund_refund_requests(donation_id,campaign_id,group_id,reason,created,due_at)
                          VALUES(?,?,?,?,?,?)""", (row["id"], row["campaign_id"], row["group_id"], reason, now, now + days * 86400))
            import friends
            for uid in staff.holders(db, row["group_id"], "tesouraria"):
                friends.notify(db, uid, "campanha_reembolso_pedido", None, row["campaign_id"])
            fundraising.audit(db, None, "reembolso_pedido", {"donation": row["id"][:8]}, group_id=row["group_id"],
                              campaign_id=row["campaign_id"])
    except Exception as error:          # dois envios ao mesmo tempo: o índice deixa um só pedido aberto
        if "UNIQUE" not in str(error):
            raise
        flash("Já existe um pedido de reembolso desta contribuição.")
        return redirect(back, code=303)
    _mail_treasury(db, row, "pedido")
    flash(f"Pedido enviado. A igreja tem até {when(now + days * 86400, '%d/%m/%Y')} para responder. Você recebe a resposta por e-mail.")
    return redirect(back, code=303)


def decide(db, req, action, reason, actor, as_owner=False):
    """A resposta a um pedido: 'aceitar' reembolsa o que sobrou; 'recusar' encerra com o motivo. Devolve a frase."""
    req = db.execute("SELECT * FROM fund_refund_requests WHERE id=?", (req["id"],)).fetchone()
    if req is None or req["status"] != "aberto":
        raise Refused("Este pedido já foi respondido.")
    row = fund_give.donation(db, req["donation_id"])
    reason = _text(reason, REASON_MAX)
    if action == "aceitar":
        left = room(db, row)
        if left <= 0 and not open_dispute(db, row["id"]):       # já devolvida (ou o reembolso já está a caminho)
            with db:
                db.execute("""UPDATE fund_refund_requests SET status='aceito', decided_by=?, decided_as=?, decided_reason=?, decided_at=?
                              WHERE id=? AND status='aberto'""", (actor["id"] if actor else None, "dono" if as_owner else "igreja",
                                                                 "A contribuição já tinha sido devolvida.", _now(), req["id"]))
            return "Esta contribuição já tinha sido devolvida. O pedido foi encerrado."
        text, adj = refund(db, row, left, reason or f"Pedido de quem contribuiu: {req['reason']}", actor,
                           source="dono" if as_owner else "pedido", forced=as_owner)
        with db:
            done = db.execute("""UPDATE fund_refund_requests SET status='aceito', decided_by=?, decided_as=?, decided_reason=?,
                                 decided_at=?, adjustment_id=? WHERE id=? AND status='aberto'""",
                              (actor["id"] if actor else None, "dono" if as_owner else "igreja", reason, _now(), adj, req["id"])).rowcount
        return text if done else "Este pedido já foi respondido."
    if action != "recusar":
        abort(400)
    if len(reason) < REASON_MIN:
        raise Refused("Escreva o motivo com pelo menos 10 letras. Quem pediu vai ler.")
    with db:
        done = db.execute("""UPDATE fund_refund_requests SET status='recusado', decided_by=?, decided_as=?, decided_reason=?, decided_at=?
                             WHERE id=? AND status='aberto'""",
                          (actor["id"] if actor else None, "dono" if as_owner else "igreja", reason, _now(), req["id"])).rowcount
        if done:
            fundraising.audit(db, actor, "reembolso_pedido_recusado", {"request": req["id"], "reason": reason, "as": "dono" if as_owner else "igreja"},
                              group_id=req["group_id"], campaign_id=req["campaign_id"])
            if not as_owner:
                staff.log(db, req["group_id"], actor, "arrecadacao_pedido_recusado", row["campaign_title"][:80])
    if not done:
        raise Refused("Este pedido já foi respondido.")
    _mail_refused(db, row, reason, as_owner)
    return "Pedido recusado. Quem pediu recebe o motivo por e-mail."


# ───────── avisos (fora da transação)
def _treasury_url(campaign_id):
    return fund_sign._base_url() + url_for("fund_refunds.treasury", cid=campaign_id)


def _people(db, ids):
    if not ids:
        return []
    marks = ",".join("?" * len(ids))
    return db.execute(f"SELECT id, email, name FROM users WHERE id IN ({marks})", tuple(ids)).fetchall()


def _mail_treasury(db, row, what, due_by=None):
    """E-mail à tesouraria (e, na contestação, ao responsável pela página, que é da tesouraria): sem valor e sem o e-mail de
    quem contribuiu. O valor está na tela da tesouraria."""
    title = row["campaign_title"]
    if what == "pedido":
        days = _rules(db, row["campaign_id"]).get("refund_reply_days") or 7
        subject = f"Pedido de reembolso na campanha {title[:60]}"
        lines = [f"Chegou um pedido de reembolso de uma contribuição da campanha “{title}”.",
                 f"Responda em até {days} dias: aceite e reembolse, ou recuse com o motivo. Sem resposta nesse prazo, o pedido vai "
                 "para a Bíblia de Bolso."]
    else:
        subject = f"Contestação de cartão na campanha {title[:60]}"
        lines = [f"Uma contribuição com cartão da campanha “{title}” foi contestada no banco de quem pagou."]
        if row["charge_mode"] == "destino":
            lines.append("Nesta campanha a cobrança passa pela conta da Bíblia de Bolso, que responde à contestação na Stripe e avisa a igreja.")
        else:
            lines.append("O valor sai do saldo da igreja até a decisão. " +
                         (f"Responda no painel da Stripe da igreja até {when(due_by, '%d/%m/%Y')}. " if due_by else
                          "Responda no painel da Stripe da igreja. ") + "Sem resposta, a igreja perde a contestação.")
    lines.append(f"Veja na página da tesouraria: {_treasury_url(row['campaign_id'])}")
    for p in _people(db, staff.holders(db, row["group_id"], "tesouraria")):
        if fund_sign.email_ok(p["email"]):
            hello = f"Olá, {fund_give.first_name(p['name'])}." if fund_give.first_name(p["name"]) else "Olá."
            fund_sign._send_mail(p["email"], subject, "\n\n".join([hello] + lines + ["Bíblia de Bolso"]))


def _church_of(row):
    name = row["church_name"]
    return name if name.lower().startswith("igreja") else f"igreja {name}"


def refund_mail(db, row, adj):
    hello = f"Olá, {fund_give.first_name(row['name'])}." if fund_give.first_name(row["name"]) else "Olá."
    method = "na mesma conta do Pix" if row["method"] == "pix" else "no mesmo cartão"
    lines = [hello,
             f"A {_church_of(row)} devolveu {money(adj['amount'])} da sua contribuição para a campanha “{row['campaign_title']}” "
             f"(recibo {row['receipt_no']}).",
             f"O valor volta {method} usado no pagamento. O prazo para aparecer depende do seu banco ou da operadora do cartão."]
    if row["status"] == "refunded":
        lines.append("Com isso, a contribuição foi toda devolvida.")
    lines.append(f"Veja o recibo: {fund_sign._base_url()}{url_for('fund_give.receipt', token=row['id'])}")
    lines.append("Bíblia de Bolso")
    return f"Reembolso da sua contribuição: {row['campaign_title'][:60]}", "\n\n".join(lines)


def _mail_refused(db, row, reason, as_owner):
    if not row["email"] or row["simulated"]:
        return
    hello = f"Olá, {fund_give.first_name(row['name'])}." if fund_give.first_name(row["name"]) else "Olá."
    who = "A Bíblia de Bolso analisou" if as_owner else f"A {_church_of(row)} respondeu"
    body = "\n\n".join([hello, f"{who} o seu pedido de reembolso da contribuição para a campanha “{row['campaign_title']}” "
                        f"(recibo {row['receipt_no']}) e não vai devolver o valor.", f"Motivo: {reason}",
                        f"Veja o recibo: {fund_sign._base_url()}{url_for('fund_give.receipt', token=row['id'])}", "Bíblia de Bolso"])
    fund_sign._send_mail(row["email"], f"Resposta ao seu pedido de reembolso: {row['campaign_title'][:50]}", body)


def flush(db=None):
    """Depois de gravar: e-mail a quem contribuiu pelos reembolsos confirmados, sino e e-mail à tesouraria pelas contestações
    novas, a taxa do site que volta para a igreja. Reserva antes de enviar; falha devolve a reserva. Devolve o que fez."""
    db = db or get_db()
    out = {"emails": 0, "contestacoes": 0, "taxas": 0}
    import friends
    import notify
    for adj in db.execute("""SELECT a.*, d.email, d.simulated FROM fund_adjustments a JOIN fund_donations d ON d.id=a.donation_id
                             WHERE a.kind='refund' AND a.status='succeeded' AND a.mailed=0 AND a.created>? LIMIT 20""",
                          (_now() - 7 * 86400,)).fetchall():
        with db:
            if not db.execute("UPDATE fund_adjustments SET mailed=1 WHERE id=? AND mailed=0", (adj["id"],)).rowcount:
                continue
            row = fund_give.donation(db, adj["donation_id"])
            if row["user_id"] and not adj["told"]:
                db.execute("UPDATE fund_adjustments SET told=1 WHERE id=?", (adj["id"],))
                friends.notify(db, row["user_id"], "campanha_reembolso", None, row["campaign_id"])
        if not adj["email"] or adj["simulated"]:
            continue
        try:
            subject, text = refund_mail(db, row, adj)
            ok = fund_sign._send_mail(row["email"], subject, text)
        except Exception:
            ok = False
            current_app.logger.warning("Falha ao montar ou enviar o aviso de reembolso.")
        if ok:
            out["emails"] += 1
        else:
            with db:
                db.execute("UPDATE fund_adjustments SET mailed=0 WHERE id=?", (adj["id"],))
    for adj in db.execute("SELECT * FROM fund_adjustments WHERE kind='dispute' AND told=0 LIMIT 20").fetchall():
        row = fund_give.donation(db, adj["donation_id"])
        with db:
            inquiry = (adj["status"] or "").startswith("warning_")
            # Consulta do banco (não move dinheiro): fica só na tela, marcada com 2, e avisa se virar contestação.
            if not db.execute("UPDATE fund_adjustments SET told=? WHERE id=? AND told=0", (2 if inquiry else 1, adj["id"])).rowcount:
                continue
            if inquiry or adj["status"] in DISPUTE_FINAL:
                continue
            people = set(staff.holders(db, row["group_id"], "tesouraria"))
            owner = db.execute("SELECT owner_id FROM groups WHERE id=?", (row["group_id"],)).fetchone()
            if owner and owner["owner_id"]:
                people.add(owner["owner_id"])
            for uid in people:
                friends.notify(db, uid, "campanha_contestacao", None, row["campaign_id"])
            notify.queue(db, "campanha_contestacao", f"Contestação de {money(adj['gross'])} numa contribuição da campanha "
                         f"“{row['campaign_title'][:80]}”, da {row['church_name'][:60]}.")
        out["contestacoes"] += 1
        _mail_treasury(db, row, "contestacao", adj["due_by"])
    out["taxas"] = settle_fees(db)
    return out


def settle_fees(db, limit=20):
    """Devolve à igreja a taxa do site que a política manda devolver e que a Stripe não devolveu sozinha (reembolso feito no
    painel da Stripe, contestação perdida). Fora de transação; chave de idempotência por movimento."""
    n = 0
    for adj in db.execute("""SELECT * FROM fund_adjustments WHERE fee_back_state='due' AND fee_back_cents>0
                             AND ((kind='refund' AND status='succeeded') OR (kind='dispute' AND status='lost')) LIMIT ?""", (limit,)).fetchall():
        row = fund_give.donation(db, adj["donation_id"])
        if row is None or row["simulated"] or row["livemode"] != fund_give.live():
            continue
        account = row["stripe_account"] if row["charge_mode"] == "direta" else None
        try:
            fee = row["app_fee_id"]
            if not fee:
                charge = row["charge_id"]
                if not charge and row["payment_intent"]:
                    charge = _id(billing._stripe(f"payment_intents/{row['payment_intent']}", account=account).get("latest_charge"))
                if not charge:
                    continue
                fee = _id(billing._stripe(f"charges/{charge}", account=account).get("application_fee"))
                if not isinstance(fee, str) or not re.fullmatch(r"fee_[A-Za-z0-9_]{1,80}", fee):
                    continue
                with db:
                    db.execute("UPDATE fund_donations SET charge_id=COALESCE(charge_id, ?), app_fee_id=? WHERE id=?", (charge, fee, row["id"]))
            # A taxa é da plataforma: a devolução sai da conta do site, sem Stripe-Account.
            back = billing._stripe(f"application_fees/{fee}/refunds", {"amount": str(adj["fee_back_cents"]),
                                                                        "metadata[fund_adjustment]": adj["id"]}, idem=f"fund-feeback-{adj['id']}")
        except billing.StripeUnavailable:
            continue
        with db:
            n += db.execute("UPDATE fund_adjustments SET fee_back_state='done', fee_back_id=? WHERE id=? AND fee_back_state='due'",
                            (_id(back) if isinstance(back, dict) else None, adj["id"])).rowcount
    return n


def tick(db, now=None):
    """Agendador: pedidos sem resposta no prazo vão para o dono do site (uma vez), e o que ficou para trás em flush()."""
    now = now or _now()
    import notify
    late = 0
    for req in db.execute("""SELECT r.*, d.campaign_title, d.church_name FROM fund_refund_requests r JOIN fund_donations d ON d.id=r.donation_id
                             WHERE r.status='aberto' AND r.due_at<=? AND r.escalated_at IS NULL LIMIT 50""", (now,)).fetchall():
        with db:
            if db.execute("UPDATE fund_refund_requests SET escalated_at=? WHERE id=? AND escalated_at IS NULL", (now, req["id"])).rowcount:
                late += 1
                notify.queue(db, "reembolso_sem_resposta", f"Pedido de reembolso sem resposta da {req['church_name'][:60]} na campanha "
                             f"“{req['campaign_title'][:80]}”. Veja em /ademir/arrecadacao/reembolsos.")
                fundraising.audit(db, None, "reembolso_pedido_atrasado", {"request": req["id"]}, group_id=req["group_id"],
                                  campaign_id=req["campaign_id"])
    out = flush(db)
    out["pedidos_atrasados"] = late
    return out


# ───────── tela da tesouraria
def _treasury_or_404(cid):
    import fund_campaigns as fcamp
    db, user = get_db(), current_user()
    camp = fcamp.campaign(db, cid)
    if camp is None or not user:
        abort(404)
    # O dono do site tem todas as permissões, mas age pelo /ademir (como na edição da campanha, fund_campaigns.can_edit).
    if _is_owner(user) or not staff.can(db, camp["group_id"], user, "tesouraria"):
        abort(404)
    if not fund_sign.module_visible(db, user) and not db.execute(
            "SELECT 1 FROM fund_donations WHERE campaign_id=? AND status IN ('paid','refunded') LIMIT 1", (cid,)).fetchone():
        abort(404)
    g = db.execute("SELECT id, slug, name, owner_id FROM groups WHERE id=?", (camp["group_id"],)).fetchone()
    return db, user, camp, g


def shown_name(row):
    return row["name"] if row["name_mode"] in ("igreja", "publico") and row["name"] else "Anônimo"


def ledger(db, cid):
    """Os números da tesouraria: pagamentos confirmados, reembolsado, contestado e o que fica na campanha."""
    live = fund_give.live()
    t = db.execute("""SELECT count(*) AS n, COALESCE(SUM(total_cents),0) AS gross, COALESCE(SUM(refunded_cents),0) AS refunded,
                             COALESCE(SUM(disputed_cents),0) AS disputed, COALESCE(SUM(refunded_cents>0),0) AS n_refunded,
                             COALESCE(SUM(disputed_cents>0),0) AS n_disputed, COALESCE(SUM(status='paid'),0) AS n_kept
                      FROM fund_donations WHERE campaign_id=? AND livemode=? AND status IN ('paid','refunded')""", (cid, live)).fetchone()
    out = dict(t)
    out["kept"] = max(0, t["gross"] - t["refunded"] - t["disputed"])
    return out


def _todo(db, cid, now):
    disputes = [dict(a, d=dict(fund_give.donation(db, a["donation_id"]))) for a in db.execute(
        """SELECT a.* FROM fund_adjustments a JOIN fund_donations d ON d.id=a.donation_id WHERE d.campaign_id=? AND a.kind='dispute'
           AND a.status NOT IN ('won','lost','warning_closed') ORDER BY a.due_by IS NULL, a.due_by""", (cid,))]
    asks = [dict(r, d=dict(fund_give.donation(db, r["donation_id"]))) for r in db.execute(
        "SELECT * FROM fund_refund_requests WHERE campaign_id=? AND status='aberto' ORDER BY created", (cid,))]
    for a in asks:
        a["left"] = room(db, a["d"])
        a["late"] = a["due_at"] <= now
    return disputes, asks


def dashboard_url(adj, livemode):
    """Onde a igreja responde a contestação: o painel da Stripe dela."""
    return f"https://dashboard.stripe.com/{'' if livemode else 'test/'}disputes/{adj['id']}"


@bp.get("/campanhas/<int:cid>/contribuicoes")
def treasury(cid):
    """Tesouraria: o que precisa de resposta (contestação, pedido de reembolso), os números e as contribuições com o botão
    de reembolsar. Só quem tem tesouraria na igreja. O e-mail de quem contribuiu nunca aparece; o nome só quando a pessoa deixou."""
    db, user, camp, g = _treasury_or_404(cid)
    now = _now()
    disputes, asks = _todo(db, cid, now)
    receipt = (request.args.get("recibo") or "").strip().upper()[:40]
    sql = "SELECT * FROM fund_donations WHERE campaign_id=? AND livemode=? AND status IN ('paid','refunded')"
    args = [cid, fund_give.live()]
    if receipt:
        sql += " AND receipt_no LIKE ?"
        args.append(f"%{receipt.replace('%', '').replace('_', '')}%")
    rows = [dict(r) for r in db.execute(sql + " ORDER BY paid_at DESC LIMIT ?", args + [LIST_MAX + 1])]
    more = len(rows) > LIST_MAX
    rows = rows[:LIST_MAX]
    moves = {}
    if rows:
        marks = ",".join("?" * len(rows))
        for a in db.execute(f"SELECT * FROM fund_adjustments WHERE donation_id IN ({marks}) ORDER BY created", [r["id"] for r in rows]):
            moves.setdefault(a["donation_id"], []).append(dict(a))
    for r in rows:
        r["moves"] = moves.get(r["id"], [])
        r["left"] = room(db, r)
        r["shown"] = shown_name(r)
        r["dispute"] = next((m for m in r["moves"] if m["kind"] == "dispute" and m["status"] not in DISPUTE_FINAL
                             and not m["status"].startswith("warning")), None)
    pol = _rules(db, cid)
    resp = current_app.make_response(render_template(
        "fund_refunds.html", camp=camp, g=g, rows=rows, more=more, receipt=receipt, disputes=disputes, asks=asks, totals=ledger(db, cid),
        fee_back=bool(pol.get("fee_refund")), reply_days=pol.get("refund_reply_days") or 7, money=money, when=when,
        money_input=fundraising.money_input, dispute_text=DISPUTE_TEXT, source_text=SOURCE_TEXT, dashboard_url=dashboard_url,
        live=fund_give.live(), reason_min=REASON_MIN, reason_max=REASON_MAX, now=now))
    resp.headers["Cache-Control"] = "private, no-store"
    resp.headers["X-Robots-Tag"] = "noindex"
    return resp


@bp.post("/campanhas/<int:cid>/reembolsar/<token>")
def church_refund(cid, token):
    db, user, camp, g = _treasury_or_404(cid)
    row = fund_give.donation(db, token)
    if row is None or row["campaign_id"] != cid:
        abort(404)
    raw = (request.form.get("valor") or "").strip()
    cents = fundraising.parse_money(raw) if raw else room(db, row)
    try:
        text, _ = refund(db, row, cents if isinstance(cents, int) else None, request.form.get("motivo"), user)
    except Refused as no:
        text = no.text
    flash(text)
    return redirect(url_for("fund_refunds.treasury", cid=cid) + f"#d-{token[:10]}", code=303)


@bp.post("/campanhas/<int:cid>/pedidos/<int:rid>")
def church_decide(cid, rid):
    db, user, camp, g = _treasury_or_404(cid)
    req = db.execute("SELECT * FROM fund_refund_requests WHERE id=? AND campaign_id=?", (rid, cid)).fetchone()
    if req is None:
        abort(404)
    try:
        text = decide(db, req, request.form.get("acao"), request.form.get("motivo"), user)
    except Refused as no:
        text = no.text
    flash(text)
    return redirect(url_for("fund_refunds.treasury", cid=cid) + "#precisa", code=303)


# ───────── /ademir/arrecadacao/reembolsos
def late_count(db):
    return db.execute("SELECT count(*) FROM fund_refund_requests WHERE status='aberto' AND due_at<=?", (_now(),)).fetchone()[0]


@bp.route("/ademir/arrecadacao/reembolsos", methods=["GET", "POST"])
@admin_required
def admin_refunds():
    """Pedidos de reembolso que a igreja não respondeu no prazo e contestações abertas, por igreja. O dono do site pode lembrar a
    igreja, reembolsar (caso de fraude: fica como forçado) ou encerrar o pedido com motivo."""
    db, user = get_db(), current_user()
    if request.method == "POST":
        req = db.execute("SELECT * FROM fund_refund_requests WHERE id=?", (request.form.get("pedido", type=int),)).fetchone()
        if req is None:
            abort(404)
        action = request.form.get("acao")
        if action == "lembrar":
            if req["status"] == "aberto":
                _mail_treasury(db, fund_give.donation(db, req["donation_id"]), "pedido")
                with db:
                    fundraising.audit(db, user, "reembolso_pedido_lembrete", {"request": req["id"]}, group_id=req["group_id"],
                                      campaign_id=req["campaign_id"])
            flash("A tesouraria da igreja recebeu o lembrete por e-mail.")
        else:
            try:
                flash(decide(db, req, {"reembolsar": "aceitar", "encerrar": "recusar"}.get(action, ""), request.form.get("motivo"),
                             user, as_owner=True))
            except Refused as no:
                flash(no.text)
        return redirect(url_for("fund_refunds.admin_refunds"), code=303)
    now = _now()
    late = []
    for r in db.execute("""SELECT r.*, g.name AS g_name, g.slug AS g_slug FROM fund_refund_requests r LEFT JOIN groups g ON g.id=r.group_id
                           WHERE r.status='aberto' ORDER BY r.due_at""").fetchall():
        d = dict(fund_give.donation(db, r["donation_id"]))
        late.append(dict(r, d=d, left=room(db, d), late=r["due_at"] <= now))
    disputes = [dict(a) for a in db.execute(
        """SELECT a.*, d.campaign_title, d.church_name, d.campaign_id, d.method, d.paid_at, d.livemode FROM fund_adjustments a
           JOIN fund_donations d ON d.id=a.donation_id WHERE a.kind='dispute' AND a.status NOT IN ('won','lost','warning_closed')
           AND d.livemode=? ORDER BY a.due_by IS NULL, a.due_by LIMIT 100""", (fund_give.live(),))]
    recent = [dict(r) for r in db.execute(
        """SELECT a.*, d.campaign_title, d.church_name FROM fund_adjustments a JOIN fund_donations d ON d.id=a.donation_id
           WHERE a.kind='refund' AND d.livemode=? ORDER BY a.created DESC LIMIT 20""", (fund_give.live(),))]
    return render_template("admin_fund_refunds.html", subnav=fundraising.subnav("reembolsos"), late=late, disputes=disputes, recent=recent,
                           money=money, when=when, dispute_text=DISPUTE_TEXT, source_text=SOURCE_TEXT, reason_min=REASON_MIN,
                           reason_max=REASON_MAX)
