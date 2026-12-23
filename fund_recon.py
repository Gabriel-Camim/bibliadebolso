"""Arrecadação, etapa 15: conciliação e repasses (seção 6.4 da proposta, final/painel.html e a aba Repasses do /ademir).

Com a cobrança direta, o "repasse" é o saque automático da Stripe da conta da igreja para o banco dela, no calendário que a
igreja escolheu na Stripe. O site não move esse dinheiro: ele observa e confere.

O que existe nesta etapa
  - Conciliação diária por conta conectada (tick(), dentro de /loja/tarefas, a partir das 06:00 de Brasília): lê o extrato
    (balance_transactions, com o objeto de origem expandido) desde a última conciliação, página por página, e guarda cada
    movimento do site em fund_ledger com tipo, valor, tarifa da Stripe, taxa do site, líquido, disponível em e o saque em que
    entrou. Cada movimento é ligado à contribuição (pela cobrança, pelo PaymentIntent ou pelo código da contribuição), ao
    reembolso ou à contestação (fund_adjustments). Movimentos da igreja que não são do site (outras vendas dela na Stripe)
    não são guardados. Uma conta nunca liga um movimento a contribuição de outra conta.
  - Modo com destino (cobrança na conta do site): a conciliação lê também o lado da plataforma, só as transferências para as
    contas das igrejas e as taxas de aplicação, e liga cada uma à contribuição (charge_id, transfer_id, dest_payment).
  - O ponto de onde parou não se perde: cada página lida é gravada com o cursor (run_after). Se a Stripe falhar no meio, a
    próxima tentativa (uma hora depois) continua da página seguinte; uma conta com extrato longo continua na rodada seguinte.
  - Saques: payout.created/updated/paid/failed/canceled no webhook de Connect (fund_connect), idempotentes por fund_events e
    pelo instante do evento (um aviso mais antigo não volta o estado); a conciliação também lista os saques, para o caso de
    um aviso perdido, e lê quais movimentos entraram em cada saque. Saque de outra conta é recusado. Saque com falha avisa a
    tesouraria (sino e e-mail, na fila de fund_refunds, com nova tentativa) e o dono do site (WhatsApp), uma vez.
  - Divergências (fund_recon_issues), refeitas a cada conciliação da igreja: contribuição paga sem movimento no extrato
    (depois de GRACE), movimento de cobrança do site sem contribuição, valor ou taxa do site diferentes. Aparecem em
    /ademir/arrecadacao/repasses na conciliação seguinte (diária: em até 48 h) e avisam o dono do site por WhatsApp uma vez.
    Somem sozinhas quando o extrato passa a bater; o dono do site pode arquivar uma com nota.
  - Os números: cada contribuição ganha stripe_fee_cents (tarifas da Stripe lidas no extrato, contestação inclusive),
    net_cents (líquido no extrato), banked_cents (o líquido que já entrou num saque pago) e payout_id. O painel e as contas
    (fund_panel.ledger) passam a usar "chegou à igreja" = recebido − taxa do site − tarifas da Stripe; na conta da igreja =
    o que entrou em saque pago; em trânsito = o resto.

Valores em centavos; instantes em segundos UTC; a hora da rodada é de Brasília.
"""
import json
import re
import time
from datetime import datetime, timedelta
from urllib.parse import urlencode

from flask import Blueprint, abort, current_app, flash, redirect, render_template, request, url_for

import billing
import fundraising
from accounts import admin_required, current_user
from core import get_db

bp = Blueprint("fund_recon", __name__)

BRT = fundraising.BRT
RUN_HOUR = 6               # a conciliação do dia sai na primeira rodada do agendador a partir das 06:00 de Brasília
RETRY = 3600               # falhou: tenta de novo uma hora depois
OVERLAP = 3600             # a leitura começa uma hora antes do cursor, por segurança (o movimento já lido é só atualizado)
PAGE = 100
MAX_PAGES = 20             # por conta e por rodada; o resto fica para a rodada seguinte, do ponto onde parou
SCOPES_PER_TICK = 25
GRACE = 12 * 3600          # contribuição paga sem movimento no extrato vira divergência depois disto
PAYOUT_LOOKBACK = 14 * 86400
KEEP_RETIRED = 120 * 86400 # conta desconectada continua conciliada por 120 dias (saques e reembolsos atrasados)
PAYOUT_EVENTS = ("payout.created", "payout.updated", "payout.paid", "payout.failed", "payout.canceled")
PAYOUT_FINAL = ("paid", "failed", "canceled")
PAYOUT_TEXT = {"pending": "A caminho", "in_transit": "A caminho", "paid": "Pago", "failed": "Falhou", "canceled": "Cancelado"}
PLATFORM = "plataforma"
PLATFORM_TYPES = ("transfer", "application_fee")
NOTE_MIN = 10
KIND_OF = {"charge": "contribuicao", "payment": "contribuicao", "refund": "reembolso", "payment_refund": "reembolso",
           "payout": "saque", "payout_cancel": "saque", "payout_failure": "saque", "transfer": "repasse",
           "application_fee": "taxa_site", "application_fee_refund": "taxa_devolvida", "dispute": "contestacao"}
ISSUE_TEXT = {"sem_extrato": "Contribuição paga sem movimento no extrato da Stripe",
              "sem_contribuicao": "Cobrança do site no extrato sem contribuição registrada",
              "valor": "Valor diferente entre o site e o extrato"}
FIELD_TEXT = {"valor": "valor pago", "taxa": "taxa do site", "repasse": "valor transferido", "taxa_plataforma": "taxa do site (plataforma)",
              "reembolso": "valor do reembolso"}
ID_RE = re.compile(r"^[a-z]{2,6}_[A-Za-z0-9_]{1,120}$")


def init(db):
    db.executescript("""
        -- Cada movimento do extrato da Stripe que é do site: da conta da igreja (scope = acct_...) ou, no modo com destino,
        -- da conta do site (scope = 'plataforma': transferências e taxas de aplicação). Atualizado a cada leitura; nunca apagado.
        CREATE TABLE IF NOT EXISTS fund_ledger (
            id TEXT PRIMARY KEY, scope TEXT NOT NULL, group_id INTEGER, livemode INTEGER NOT NULL CHECK(livemode IN (0,1)),
            type TEXT NOT NULL, kind TEXT NOT NULL, amount_cents INTEGER NOT NULL, fee_cents INTEGER NOT NULL DEFAULT 0,
            stripe_fee_cents INTEGER NOT NULL DEFAULT 0, app_fee_cents INTEGER NOT NULL DEFAULT 0, net_cents INTEGER NOT NULL,
            currency TEXT NOT NULL DEFAULT 'brl', status TEXT NOT NULL DEFAULT '', available_on INTEGER, created INTEGER NOT NULL,
            source TEXT NOT NULL DEFAULT '', related TEXT NOT NULL DEFAULT '', payout_id TEXT, donation_id TEXT, adjustment_id TEXT,
            seen INTEGER NOT NULL, updated INTEGER NOT NULL
        );
        CREATE INDEX IF NOT EXISTS fund_ledger_group ON fund_ledger(group_id, livemode, created);
        CREATE INDEX IF NOT EXISTS fund_ledger_donation ON fund_ledger(donation_id);
        CREATE INDEX IF NOT EXISTS fund_ledger_payout ON fund_ledger(payout_id);
        CREATE INDEX IF NOT EXISTS fund_ledger_unlinked ON fund_ledger(scope, kind) WHERE donation_id IS NULL;
        CREATE TRIGGER IF NOT EXISTS fund_ledger_keep BEFORE DELETE ON fund_ledger
        BEGIN SELECT RAISE(ABORT, 'movimento do extrato nao pode ser apagado'); END;
        -- Saques da conta da igreja para o banco dela.
        CREATE TABLE IF NOT EXISTS fund_payouts (
            id TEXT PRIMARY KEY, account TEXT NOT NULL, group_id INTEGER NOT NULL, livemode INTEGER NOT NULL,
            amount_cents INTEGER NOT NULL, currency TEXT NOT NULL DEFAULT 'brl', status TEXT NOT NULL, arrival_date INTEGER,
            automatic INTEGER NOT NULL DEFAULT 1, failure_code TEXT NOT NULL DEFAULT '', failure_message TEXT NOT NULL DEFAULT '',
            created INTEGER NOT NULL, state_at INTEGER NOT NULL DEFAULT 0, linked INTEGER, link_after TEXT, told INTEGER,
            updated INTEGER NOT NULL
        );
        CREATE INDEX IF NOT EXISTS fund_payouts_group ON fund_payouts(group_id, livemode, created);
        CREATE INDEX IF NOT EXISTS fund_payouts_link ON fund_payouts(account, linked);
        -- Onde cada leitura do extrato parou. cursor: tudo o que foi criado antes disto já foi lido. run_*: a leitura em
        -- andamento (desde quando, depois de qual movimento, o mais novo visto), para continuar depois de uma falha.
        CREATE TABLE IF NOT EXISTS fund_recon (
            scope TEXT NOT NULL, livemode INTEGER NOT NULL, group_id INTEGER, cursor INTEGER NOT NULL DEFAULT 0,
            run_since INTEGER, run_after TEXT, run_top INTEGER, run_started INTEGER, run_pages INTEGER NOT NULL DEFAULT 0,
            last_ok INTEGER, last_try INTEGER, last_error TEXT NOT NULL DEFAULT '', next_try INTEGER, fails INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY(scope, livemode)
        );
        -- Divergências entre o site e o extrato. ref: a contribuição (sem_extrato), o movimento (sem_contribuicao) ou
        -- movimento:campo (valor). resolved_by preenchido = arquivada pelo dono do site (não reabre sozinha).
        CREATE TABLE IF NOT EXISTS fund_recon_issues (
            id INTEGER PRIMARY KEY AUTOINCREMENT, group_id INTEGER, livemode INTEGER NOT NULL,
            kind TEXT NOT NULL CHECK(kind IN ('sem_extrato','sem_contribuicao','valor')), ref TEXT NOT NULL,
            donation_id TEXT, txn_id TEXT, field TEXT NOT NULL DEFAULT '', expected INTEGER, found INTEGER,
            first_seen INTEGER NOT NULL, last_seen INTEGER NOT NULL, resolved_at INTEGER,
            resolved_by INTEGER REFERENCES users(id) ON DELETE SET NULL, resolved_note TEXT NOT NULL DEFAULT '', told_at INTEGER,
            UNIQUE(kind, ref, livemode)
        );
        CREATE INDEX IF NOT EXISTS fund_recon_issues_open ON fund_recon_issues(livemode, resolved_at, group_id);
    """)
    have = {r[1] for r in db.execute("PRAGMA table_info(fund_donations)")}
    for col, decl in (("stripe_fee_cents", "INTEGER"), ("net_cents", "INTEGER"), ("banked_cents", "INTEGER NOT NULL DEFAULT 0"),
                      ("payout_id", "TEXT"), ("reconciled_at", "INTEGER"), ("transfer_id", "TEXT"), ("dest_payment", "TEXT")):
        if col not in have:
            db.execute(f"ALTER TABLE fund_donations ADD COLUMN {col} {decl}")
    if "link_after" not in {r[1] for r in db.execute("PRAGMA table_info(fund_payouts)")}:
        db.execute("ALTER TABLE fund_payouts ADD COLUMN link_after TEXT")
    db.execute("CREATE INDEX IF NOT EXISTS fund_donations_payout ON fund_donations(payout_id)")
    db.execute("CREATE INDEX IF NOT EXISTS fund_donations_dest ON fund_donations(dest_payment)")


def _now():
    return int(time.time())


def live():
    import fund_connect
    return fund_connect.live()


def money(cents, short=False):
    return fundraising.money(cents, short)


def when(stamp, fmt="%d/%m/%Y às %H:%M"):
    return datetime.fromtimestamp(stamp, BRT).strftime(fmt) if stamp else ""


def hour(stamp):
    return when(stamp, "%H:%M")


def day_text(stamp, now=None):
    """'hoje', 'ontem' ou 'em 21/12'."""
    if not stamp:
        return ""
    today = datetime.fromtimestamp(now or _now(), BRT).date()
    d = datetime.fromtimestamp(stamp, BRT).date()
    return "hoje" if d == today else "ontem" if d == today - timedelta(days=1) else f"em {d:%d/%m}"


def window(now):
    """Início da rodada diária que vale agora: hoje às 06:00 de Brasília, ou ontem às 06:00 antes dessa hora."""
    d = datetime.fromtimestamp(now, BRT)
    start = d.replace(hour=RUN_HOUR, minute=0, second=0, microsecond=0)
    if d < start:
        start -= timedelta(days=1)
    return int(start.timestamp())


def _id(value):
    """O id de um campo que pode vir como texto ou como objeto expandido."""
    if isinstance(value, dict):
        value = value.get("id")
    return value if isinstance(value, str) and ID_RE.match(value) else None


def _int(value):
    return value if isinstance(value, int) and not isinstance(value, bool) else 0


# ───────── leitura da Stripe
def _get(path, params, account=None):
    out = billing._stripe(path + "?" + urlencode(params), account=account)
    if not isinstance(out, dict) or not isinstance(out.get("data"), list):
        raise billing.StripeUnavailable
    return out


def _charge(charge_id):
    """Uma cobrança da conta do site, pelo id (modo com destino, quando a transferência não trouxe a cobrança expandida)."""
    out = billing._stripe("charges/" + charge_id)
    if not isinstance(out, dict) or out.get("id") != charge_id:
        raise billing.StripeUnavailable
    return out


def _accounts(db, mode, now):
    """As contas conectadas a conciliar: do ambiente atual, não simuladas, em uso ou desconectadas há pouco."""
    return [dict(r) for r in db.execute(
        """SELECT id, group_id, livemode, created FROM fund_stripe_accounts WHERE livemode=? AND simulated=0
           AND (retired IS NULL OR retired>?) ORDER BY created""", (mode, now - KEEP_RETIRED))]


def _known_account(db, acct, mode):
    if not acct:
        return None
    return db.execute("SELECT id, group_id FROM fund_stripe_accounts WHERE id=? AND livemode=? AND simulated=0", (acct, mode)).fetchone()


def _rec(db, scope, mode):
    row = db.execute("SELECT * FROM fund_recon WHERE scope=? AND livemode=?", (scope, mode)).fetchone()
    return dict(row) if row else None


def due(rec, now):
    """A conciliação desta conta deve rodar agora? Uma vez por dia a partir das 06:00; depois de uma falha, na hora marcada;
    uma leitura que parou no meio (falha ou extrato longo) continua na rodada seguinte."""
    if rec is None:
        return True
    if rec["next_try"] and now < rec["next_try"]:
        return False
    if rec["run_started"]:
        return True
    return not rec["last_ok"] or rec["last_ok"] < window(now)


def _fees(t):
    """(tarifa da Stripe, taxa do site) de um movimento, pelos detalhes da tarifa."""
    stripe = app = 0
    details = t.get("fee_details")
    if isinstance(details, list) and details:
        for f in details:
            if not isinstance(f, dict):
                continue
            if f.get("type") == "application_fee":
                app += _int(f.get("amount"))
            else:
                stripe += _int(f.get("amount"))
    else:
        stripe = _int(t.get("fee"))
    return stripe, app


def _kind(t, src_id):
    kind = KIND_OF.get(t.get("type"), "outro")
    if kind == "outro" and ((src_id or "").startswith("dp_") or str(t.get("reporting_category") or "").startswith("dispute")):
        kind = "contestacao"
    return kind


def _donation_by(db, col, value, mode):
    if not value:
        return None
    row = db.execute(f"SELECT * FROM fund_donations WHERE {col}=? AND livemode=? LIMIT 1", (value, mode)).fetchone()
    return dict(row) if row else None


def _find(db, mode, account, ids=(), intent=None, token=None, transfer=None, fee=None):
    """A contribuição desta conta que casa com o movimento. Nunca a de outra conta."""
    tries = [("charge_id", i) for i in ids] + [("dest_payment", i) for i in ids] + [("transfer_id", transfer), ("app_fee_id", fee),
                                                                                       ("payment_intent", intent), ("id", token)]
    for col, value in tries:
        row = _donation_by(db, col, value, mode)
        if row and row["stripe_account"] == account and not row["simulated"]:
            return row
    return None


def _link(db, scope, mode, t):
    """Classifica um movimento e acha o que ele é no site. Devolve o dicionário a gravar, ou None (não é do site)."""
    src_id = _id(t.get("source")) or ""
    src = t.get("source") if isinstance(t.get("source"), dict) else {}
    kind = _kind(t, src_id)
    stripe_fee, app_fee = _fees(t)
    out = {"kind": kind, "source": src_id, "stripe_fee": stripe_fee, "app_fee": app_fee, "related": "", "donation": None,
           "adjustment": None, "group_id": None}
    if scope == PLATFORM:
        acct = _id(src.get("destination")) if kind == "repasse" else _id(src.get("account")) if kind == "taxa_site" else None
        known = _known_account(db, acct, mode)
        if known is None:              # transferência ou taxa que não é de igreja (afiliados, loja): não é desta conciliação
            return None
        out["group_id"] = known["group_id"]
        if kind == "repasse":
            charge = src.get("source_transaction")
            charge_id = _id(charge)
            intent = _id(charge.get("payment_intent")) if isinstance(charge, dict) else None
            out["related"] = charge_id or ""
            row = _find(db, mode, acct, ids=[charge_id] if charge_id else (), intent=intent, transfer=src_id)
            if row is None and charge_id and intent is None and charge_id.startswith(("ch_", "py_")):
                # a cobrança veio só pelo id (sem a expansão): lê a cobrança na conta do site para achar o PaymentIntent
                intent = _id(_charge(charge_id).get("payment_intent"))
                row = _find(db, mode, acct, intent=intent) if intent else None
            if row and row["charge_mode"] == "destino":
                out["donation"] = row
                db.execute("""UPDATE fund_donations SET charge_id=COALESCE(charge_id, ?), transfer_id=COALESCE(transfer_id, ?),
                              dest_payment=COALESCE(dest_payment, ?) WHERE id=?""",
                           (charge_id, src_id or None, _id(src.get("destination_payment")), row["id"]))
        else:
            charge = _id(src.get("charge"))
            out["related"] = charge or ""
            row = _find(db, mode, acct, ids=[charge] if charge else (), fee=src_id)
            if row:
                out["donation"] = row
                db.execute("UPDATE fund_donations SET app_fee_id=COALESCE(app_fee_id, ?) WHERE id=?", (src_id or None, row["id"]))
        return out
    known = _known_account(db, scope, mode)
    out["group_id"] = known["group_id"] if known else None
    if kind == "saque":
        return out
    if kind == "contribuicao":
        meta = src.get("metadata") if isinstance(src.get("metadata"), dict) else {}
        token = meta.get("fund_donation") if isinstance(meta.get("fund_donation"), str) else None
        row = _find(db, mode, scope, ids=[src_id] if src_id else (), intent=_id(src.get("payment_intent")), token=token,
                    transfer=_id(src.get("source_transfer")))
        if row:
            out["donation"] = row
            if row["charge_mode"] == "direta":
                db.execute("UPDATE fund_donations SET charge_id=COALESCE(charge_id, ?), app_fee_id=COALESCE(app_fee_id, ?) WHERE id=?",
                           (src_id or None, _id(src.get("application_fee")), row["id"]))
            else:
                db.execute("UPDATE fund_donations SET dest_payment=COALESCE(dest_payment, ?) WHERE id=?", (src_id or None, row["id"]))
            return out
        site = token or app_fee or _int(src.get("application_fee_amount")) or _id(src.get("application_fee"))
        return out if site else None
    if kind in ("reembolso", "contestacao"):
        charge = _id(src.get("charge"))
        out["related"] = charge or ""
        row = _find(db, mode, scope, ids=[charge] if charge else (), intent=_id(src.get("payment_intent")))
        if row is None:
            return None
        out["donation"] = row
        adj = db.execute("SELECT id FROM fund_adjustments WHERE id=? AND donation_id=?", (src_id, row["id"])).fetchone()
        out["adjustment"] = adj["id"] if adj else None
        return out
    if kind == "taxa_devolvida":
        # A taxa do site que voltou para a igreja. Pode vir antes, na leitura, da cobrança que diz qual é a taxa (o extrato vem do
        # mais novo para o mais antigo): fica guardada sem contribuição e relink() liga depois.
        fee = _id(src.get("fee"))
        if not fee:
            return None
        out["related"] = fee
        out["donation"] = _find(db, mode, scope, fee=fee)
        return out
    return None


def store(db, scope, mode, t, now=None):
    """Grava (ou atualiza) um movimento do extrato. Devolve o grupo ligado, True para movimento sem grupo, ou None (não é do site)."""
    now = now or _now()
    if not isinstance(t, dict) or not _id(t.get("id")) or not str(t["id"]).startswith("txn_"):
        return None
    found = _link(db, scope, mode, t)
    if found is None:
        return None
    row = found["donation"]
    gid = found["group_id"] or (row["group_id"] if row else None)
    db.execute("""INSERT INTO fund_ledger(id, scope, group_id, livemode, type, kind, amount_cents, fee_cents, stripe_fee_cents, app_fee_cents,
                      net_cents, currency, status, available_on, created, source, related, donation_id, adjustment_id, seen, updated)
                  VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                  ON CONFLICT(id) DO UPDATE SET status=excluded.status, available_on=excluded.available_on,
                      donation_id=COALESCE(fund_ledger.donation_id, excluded.donation_id),
                      adjustment_id=COALESCE(fund_ledger.adjustment_id, excluded.adjustment_id),
                      group_id=COALESCE(fund_ledger.group_id, excluded.group_id), updated=excluded.updated
                  WHERE fund_ledger.scope=excluded.scope""",
               (t["id"], scope, gid, mode, str(t.get("type") or "")[:40], found["kind"], _int(t.get("amount")), _int(t.get("fee")),
                found["stripe_fee"], found["app_fee"], _int(t.get("net")), str(t.get("currency") or "brl")[:6], str(t.get("status") or "")[:20],
                _int(t.get("available_on")) or None, _int(t.get("created")), found["source"], found["related"],
                row["id"] if row else None, found["adjustment"], now, now))
    return gid or True


# ───────── saques
def _payout_status(obj, kind):
    status = obj.get("status") if isinstance(obj.get("status"), str) else ""
    if not status and kind:
        status = {"payout.paid": "paid", "payout.failed": "failed", "payout.canceled": "canceled"}.get(kind, "pending")
    return status[:20] or "pending"


def store_payout(db, account, group_id, mode, obj, stamp, kind=None):
    """Grava um saque (dentro da transação). Um estado mais antigo que o guardado não vale; saque de outra conta é recusado.
    Devolve a nota do que fez."""
    pid = _id(obj.get("id"))
    if not pid or not pid.startswith("po_"):
        return "saque sem id"
    old = db.execute("SELECT * FROM fund_payouts WHERE id=?", (pid,)).fetchone()
    if old and (old["account"] != account or old["livemode"] != mode):
        current_app.logger.warning("Saque de outra conta recusado (%s).", kind or "conciliação")
        return "saque de outra conta"
    if old and stamp < old["state_at"]:
        return "mais antigo que o estado guardado"
    status = _payout_status(obj, kind)
    now = _now()
    if old:
        db.execute("""UPDATE fund_payouts SET amount_cents=?, status=?, arrival_date=?, failure_code=?, failure_message=?, state_at=?,
                      updated=? WHERE id=?""",
                   (_int(obj.get("amount")) or old["amount_cents"], status, _int(obj.get("arrival_date")) or old["arrival_date"],
                    str(obj.get("failure_code") or "")[:60], str(obj.get("failure_message") or "")[:300], stamp, now, pid))
    else:
        db.execute("""INSERT INTO fund_payouts(id, account, group_id, livemode, amount_cents, currency, status, arrival_date, automatic,
                          failure_code, failure_message, created, state_at, updated) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                   (pid, account, group_id, mode, _int(obj.get("amount")), str(obj.get("currency") or "brl")[:6], status,
                    _int(obj.get("arrival_date")) or None, int(obj.get("automatic", True) is not False), str(obj.get("failure_code") or "")[:60],
                    str(obj.get("failure_message") or "")[:300], _int(obj.get("created")) or stamp, stamp, now))
    if not old or old["status"] != status:
        _bank(db, pid)
    if status == "failed":
        _payout_failed(db, pid)
    return "aplicado"


def _bank(db, payout_id):
    """Refaz o que já está no banco das contribuições cujos movimentos entraram neste saque."""
    db.execute("""UPDATE fund_donations SET banked_cents=COALESCE((SELECT SUM(l.net_cents) FROM fund_ledger l JOIN fund_payouts p ON p.id=l.payout_id
                      WHERE l.donation_id=fund_donations.id AND l.scope=fund_donations.stripe_account AND p.status='paid'), 0)
                  WHERE id IN (SELECT donation_id FROM fund_ledger WHERE payout_id=? AND donation_id IS NOT NULL)""", (payout_id,))


def _payout_failed(db, payout_id):
    """Saque com falha: sino e e-mail para a tesouraria (o responsável pela página tem) e WhatsApp ao dono do site, uma vez."""
    if not db.execute("UPDATE fund_payouts SET told=? WHERE id=? AND told IS NULL", (_now(), payout_id)).rowcount:
        return
    p = db.execute("SELECT * FROM fund_payouts WHERE id=?", (payout_id,)).fetchone()
    g = db.execute("SELECT id, name, slug FROM groups WHERE id=?", (p["group_id"],)).fetchone()
    import fund_notices
    import fund_refunds
    import fund_sign
    import notify
    import staff
    fund_notices.church_bell(db, p["group_id"], "arrecadacao_saque", "tesouraria")
    name = g["name"] if g else "igreja"
    notify.queue(db, "arrecadacao_saque", f"Saque de {money(p['amount_cents'])} da {name[:60]} para o banco falhou"
                 f"{' (' + p['failure_code'] + ')' if p['failure_code'] else ''}. Veja em /ademir/arrecadacao/repasses.")
    fundraising.audit(db, None, "saque_falhou", {"payout": payout_id, "code": p["failure_code"]}, group_id=p["group_id"])
    link = fund_sign._base_url() + url_for("fund_connect.church_home", slug=g["slug"]) if g else fund_sign._base_url()
    lines = [f"O saque de {money(p['amount_cents'])} da conta da igreja na Stripe para a conta bancária falhou. Confira os dados "
             "bancários na Stripe.",
             "O dinheiro volta para o saldo da igreja na Stripe e sai no próximo saque, depois que os dados estiverem certos. "
             "A Bíblia de Bolso não move esse dinheiro.",
             f"Veja na página da arrecadação: {link}"]
    ids = set(staff.holders(db, p["group_id"], "tesouraria"))
    for person in fund_refunds._people(db, sorted(ids)):
        if fund_sign.email_ok(person["email"]):
            first = (person["name"] or "").split()
            hello = f"Olá, {first[0]}." if first else "Olá."
            fund_refunds.queue_mail(db, f"saque-{payout_id}", person["email"], "O saque da igreja para o banco falhou",
                                    "\n\n".join([hello] + lines + ["Bíblia de Bolso"]))


def on_payout_event(db, event, row):
    """payout.* do webhook de Connect, dentro da transação. A conta é a do evento (já conferida pelo webhook)."""
    obj = event["data"]["object"]
    return store_payout(db, row["id"], row["group_id"], row["livemode"], obj, event["created"], kind=event["type"])


def _read_payouts(db, acc, since, now):
    """Lista os saques da conta desde a leitura (aviso perdido) e lê quais movimentos entraram em cada saque ainda não ligado."""
    after = None
    since = max(0, since - PAYOUT_LOOKBACK)        # um saque criado antes pode ter mudado de estado (pago, falhou) depois
    for _ in range(MAX_PAGES):
        params = [("limit", PAGE), ("created[gte]", since)] + ([("starting_after", after)] if after else [])
        page = _get("payouts", params, account=acc["id"])
        with db:
            for obj in page["data"]:
                if isinstance(obj, dict):      # o estado lido agora vale como o mais novo; um aviso atrasado não o volta
                    store_payout(db, acc["id"], acc["group_id"], acc["livemode"], obj, now)
        if not page.get("has_more") or not page["data"]:
            break
        after = _id(page["data"][-1])
    for p in db.execute("""SELECT id, status, link_after FROM fund_payouts WHERE account=? AND livemode=? AND linked IS NULL
                           AND status IN ('pending','in_transit','paid') AND automatic=1 ORDER BY created LIMIT 30""",
                        (acc["id"], acc["livemode"])).fetchall():
        # cada página lida fica gravada com o ponto onde parou (link_after); um saque com mais movimentos que MAX_PAGES * PAGE
        # continua da página seguinte na próxima rodada, e só é marcado como ligado depois da última página
        after, done = p["link_after"], False
        for _ in range(MAX_PAGES):
            params = [("payout", p["id"]), ("limit", PAGE)] + ([("starting_after", after)] if after else [])
            page = _get("balance_transactions", params, account=acc["id"])
            ids = [t["id"] for t in page["data"] if isinstance(t, dict) and _id(t.get("id"))]
            done = not page.get("has_more") or not page["data"]
            if page["data"]:
                after = _id(page["data"][-1]) or after
            with db:
                for chunk in range(0, len(ids), 200):
                    part = ids[chunk:chunk + 200]
                    db.execute(f"UPDATE fund_ledger SET payout_id=? WHERE scope=? AND id IN ({','.join('?' * len(part))})",
                               (p["id"], acc["id"], *part))
                if done:
                    # o saque pago tem a lista final; o que ainda está a caminho é lido de novo, do começo, na próxima vez
                    # (a Stripe pode acrescentar)
                    db.execute("UPDATE fund_payouts SET link_after=NULL, linked=CASE WHEN status='paid' THEN ? ELSE NULL END WHERE id=?",
                               (now, p["id"]))
                else:
                    db.execute("UPDATE fund_payouts SET link_after=? WHERE id=?", (after, p["id"]))
                _bank(db, p["id"])
            if done:
                break


# ───────── uma leitura
def _save(db, scope, mode, gid, **cols):
    sets = ", ".join(f"{k}=?" for k in cols)
    with db:
        db.execute("INSERT OR IGNORE INTO fund_recon(scope, livemode, group_id) VALUES(?,?,?)", (scope, mode, gid))
        if cols:
            db.execute(f"UPDATE fund_recon SET {sets} WHERE scope=? AND livemode=?", (*cols.values(), scope, mode))


def run_scope(db, scope, mode, gid=None, start=0, now=None, ttype=None):
    """Lê o extrato de uma conta (ou um tipo do lado da plataforma) desde o cursor. Devolve 'ok', 'parcial' ou 'falhou'.
    Cada página lida fica gravada com o ponto onde parou; a Stripe falhar no meio não perde o que já foi lido."""
    now = now or _now()
    key = scope if ttype is None else f"{PLATFORM}:{ttype}"
    rec = _rec(db, key, mode)
    if rec is None or not rec["run_started"]:
        cursor = rec["cursor"] if rec else 0
        since = max(0, (cursor - OVERLAP) if cursor else start)
        _save(db, key, mode, gid, run_since=since, run_after=None, run_top=cursor, run_started=now, run_pages=0)
        rec = _rec(db, key, mode)
    account = None if ttype else scope
    pages = 0
    try:
        while True:
            params = [("limit", PAGE), ("created[gte]", rec["run_since"]), ("expand[]", "data.source")]
            if ttype:
                params.append(("type", ttype))
            if ttype == "transfer":        # a cobrança de origem, com o PaymentIntent que liga a transferência à contribuição
                params.append(("expand[]", "data.source.source_transaction"))
            if rec["run_after"]:
                params.append(("starting_after", rec["run_after"]))
            page = _get("balance_transactions", params, account=account)
            data = [t for t in page["data"] if isinstance(t, dict)]
            top = max([rec["run_top"] or 0] + [_int(t.get("created")) for t in data])
            last = _id(data[-1]) if data else rec["run_after"]
            with db:
                for t in data:
                    store(db, PLATFORM if ttype else scope, mode, t, now)
                db.execute("UPDATE fund_recon SET run_after=?, run_top=?, run_pages=run_pages+1 WHERE scope=? AND livemode=?",
                           (last, top, key, mode))
            rec = dict(rec, run_after=last, run_top=top)
            pages += 1
            if not page.get("has_more") or not data:
                break
            if pages >= MAX_PAGES:                 # extrato longo: continua na próxima rodada, do ponto onde parou
                _save(db, key, mode, gid, next_try=None)
                return "parcial"
        if not ttype:
            acc = {"id": scope, "group_id": gid, "livemode": mode}
            _read_payouts(db, acc, rec["run_since"], now)
    except billing.StripeUnavailable:
        with db:
            db.execute("""UPDATE fund_recon SET last_try=?, last_error='stripe', next_try=?, fails=fails+1 WHERE scope=? AND livemode=?""",
                       (now, now + RETRY, key, mode))
        return "falhou"
    _save(db, key, mode, gid, cursor=rec["run_top"] or rec["run_since"], run_since=None, run_after=None, run_top=None, run_started=None,
          run_pages=0, last_ok=now, last_try=now, last_error="", next_try=None, fails=0)
    return "ok"


def relink(db, mode):
    """Liga os movimentos que ficaram sem contribuição quando a contribuição (ou a transferência) só apareceu depois."""
    n = 0
    for r in db.execute("""SELECT id, scope, kind, source, related FROM fund_ledger WHERE donation_id IS NULL AND livemode=?
                           AND kind IN ('contribuicao','taxa_devolvida') AND scope!=? LIMIT 500""", (mode, PLATFORM)).fetchall():
        if r["kind"] == "taxa_devolvida":
            row = _find(db, mode, r["scope"], fee=r["related"]) if r["related"] else None
        else:
            row = _find(db, mode, r["scope"], ids=[r["source"]] if r["source"] else ())
        if row:
            n += db.execute("UPDATE fund_ledger SET donation_id=? WHERE id=? AND donation_id IS NULL", (row["id"], r["id"])).rowcount
    # lado da plataforma: a taxa do site lida antes da transferência que diz qual é o pagamento na conta da igreja (por exemplo,
    # quando a leitura das transferências falhou e a das taxas não); a transferência cuja contribuição só apareceu depois
    for r in db.execute("""SELECT id, group_id, kind, source, related FROM fund_ledger WHERE donation_id IS NULL AND livemode=?
                           AND scope=? AND kind IN ('repasse','taxa_site') AND group_id IS NOT NULL LIMIT 500""", (mode, PLATFORM)).fetchall():
        for acct in [a["id"] for a in db.execute("SELECT id FROM fund_stripe_accounts WHERE group_id=? AND livemode=? AND simulated=0",
                                                  (r["group_id"], mode))]:
            ids = [r["related"]] if r["related"] else ()
            if r["kind"] == "taxa_site":
                row = _find(db, mode, acct, ids=ids, fee=r["source"])
            else:
                row = _find(db, mode, acct, ids=ids, transfer=r["source"])
                row = row if row and row["charge_mode"] == "destino" else None
            if row:
                n += db.execute("UPDATE fund_ledger SET donation_id=? WHERE id=? AND donation_id IS NULL", (row["id"], r["id"])).rowcount
                if r["kind"] == "taxa_site":
                    db.execute("UPDATE fund_donations SET app_fee_id=COALESCE(app_fee_id, ?) WHERE id=?", (r["source"] or None, row["id"]))
                break
    return n


def recompute(db, group_id, mode, now=None):
    """Tarifas, líquido, o que já está no banco e o saque de cada contribuição da igreja, pelo extrato (lado da igreja)."""
    now = now or _now()
    db.execute("""UPDATE fund_donations SET
           stripe_fee_cents=(SELECT SUM(l.stripe_fee_cents) FROM fund_ledger l WHERE l.donation_id=fund_donations.id AND l.scope=fund_donations.stripe_account),
           net_cents=(SELECT SUM(l.net_cents) FROM fund_ledger l WHERE l.donation_id=fund_donations.id AND l.scope=fund_donations.stripe_account),
           banked_cents=COALESCE((SELECT SUM(l.net_cents) FROM fund_ledger l JOIN fund_payouts p ON p.id=l.payout_id
                WHERE l.donation_id=fund_donations.id AND l.scope=fund_donations.stripe_account AND p.status='paid'), 0),
           payout_id=(SELECT l.payout_id FROM fund_ledger l WHERE l.donation_id=fund_donations.id AND l.scope=fund_donations.stripe_account
                AND l.kind='contribuicao' LIMIT 1),
           reconciled_at=CASE WHEN EXISTS(SELECT 1 FROM fund_ledger l WHERE l.donation_id=fund_donations.id
                AND l.scope=fund_donations.stripe_account AND l.kind='contribuicao') THEN COALESCE(reconciled_at, ?) ELSE NULL END
           WHERE group_id=? AND livemode=? AND status IN ('paid','refunded')""", (now, group_id, mode))


def check(db, group_id, mode, now=None):
    """Refaz as divergências da igreja. Devolve as novas (ainda não avisadas)."""
    now = now or _now()
    found = {}
    accounts = [r["id"] for r in db.execute("SELECT id FROM fund_stripe_accounts WHERE group_id=? AND livemode=? AND simulated=0",
                                            (group_id, mode))]
    oks = {a: (_rec(db, a, mode) or {}).get("last_ok") for a in accounts}
    marks = ",".join("?" * len(accounts)) or "''"
    for r in db.execute(f"""SELECT id, amount_cents FROM fund_ledger WHERE scope IN ({marks}) AND livemode=? AND kind='contribuicao'
                            AND donation_id IS NULL""", (*accounts, mode)):
        found[("sem_contribuicao", r["id"])] = {"txn": r["id"], "found": r["amount_cents"]}
    for r in db.execute(f"""SELECT l.id, l.amount_cents, l.app_fee_cents, l.scope, l.kind, d.id AS did, d.total_cents, d.fee_cents, d.charge_mode
                            FROM fund_ledger l JOIN fund_donations d ON d.id=l.donation_id
                            WHERE l.livemode=? AND d.group_id=? AND l.kind IN ('contribuicao','repasse','taxa_site')""", (mode, group_id)):
        if r["kind"] == "contribuicao":
            if r["amount_cents"] != r["total_cents"]:
                found[("valor", f"{r['id']}:valor")] = {"txn": r["id"], "did": r["did"], "field": "valor", "expected": r["total_cents"],
                                                         "found": r["amount_cents"]}
            if r["app_fee_cents"] != r["fee_cents"]:
                found[("valor", f"{r['id']}:taxa")] = {"txn": r["id"], "did": r["did"], "field": "taxa", "expected": r["fee_cents"],
                                                        "found": r["app_fee_cents"]}
        elif r["kind"] == "repasse" and abs(r["amount_cents"]) != r["total_cents"]:
            found[("valor", f"{r['id']}:repasse")] = {"txn": r["id"], "did": r["did"], "field": "repasse", "expected": r["total_cents"],
                                                       "found": abs(r["amount_cents"])}
        elif r["kind"] == "taxa_site" and r["amount_cents"] != r["fee_cents"]:
            found[("valor", f"{r['id']}:taxa_plataforma")] = {"txn": r["id"], "did": r["did"], "field": "taxa_plataforma",
                                                               "expected": r["fee_cents"], "found": r["amount_cents"]}
    for r in db.execute("""SELECT l.id, l.amount_cents, a.amount, a.donation_id FROM fund_ledger l JOIN fund_adjustments a ON a.id=l.adjustment_id
                           JOIN fund_donations d ON d.id=a.donation_id
                           WHERE l.livemode=? AND d.group_id=? AND l.kind='reembolso' AND a.kind='refund' AND a.status='succeeded'""", (mode, group_id)):
        if abs(r["amount_cents"]) != r["amount"]:
            found[("valor", f"{r['id']}:reembolso")] = {"txn": r["id"], "did": r["donation_id"], "field": "reembolso", "expected": r["amount"],
                                                         "found": abs(r["amount_cents"])}
    for r in db.execute("""SELECT d.id, d.total_cents, d.paid_at, d.stripe_account FROM fund_donations d
                           WHERE d.group_id=? AND d.livemode=? AND d.simulated=0 AND d.status IN ('paid','refunded') AND d.paid_at IS NOT NULL
                           AND NOT EXISTS(SELECT 1 FROM fund_ledger l WHERE l.donation_id=d.id AND l.kind='contribuicao'
                                          AND l.scope=d.stripe_account)""", (group_id, mode)):
        ok = oks.get(r["stripe_account"])
        if ok and r["paid_at"] < ok - GRACE:
            found[("sem_extrato", r["id"])] = {"did": r["id"], "expected": r["total_cents"]}
    new = []
    with db:
        for (kind, ref), v in found.items():
            cur = db.execute("INSERT OR IGNORE INTO fund_recon_issues(group_id, livemode, kind, ref, donation_id, txn_id, field, expected, found, "
                             "first_seen, last_seen) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                             (group_id, mode, kind, ref, v.get("did"), v.get("txn"), v.get("field", ""), v.get("expected"), v.get("found"), now, now))
            if not cur.rowcount:
                db.execute("""UPDATE fund_recon_issues SET last_seen=?, expected=?, found=?,
                              resolved_at=CASE WHEN resolved_by IS NULL THEN NULL ELSE resolved_at END
                              WHERE kind=? AND ref=? AND livemode=?""", (now, v.get("expected"), v.get("found"), kind, ref, mode))
        for r in db.execute("SELECT id, kind, ref FROM fund_recon_issues WHERE group_id=? AND livemode=? AND resolved_at IS NULL",
                            (group_id, mode)).fetchall():
            if (r["kind"], r["ref"]) not in found:
                db.execute("UPDATE fund_recon_issues SET resolved_at=? WHERE id=?", (now, r["id"]))
        new = [dict(r) for r in db.execute("""SELECT * FROM fund_recon_issues WHERE group_id=? AND livemode=? AND resolved_at IS NULL
                                              AND told_at IS NULL""", (group_id, mode))]
        if new:
            import notify
            g = db.execute("SELECT name FROM groups WHERE id=?", (group_id,)).fetchone()
            kinds = sorted({ISSUE_TEXT[i["kind"]].lower() for i in new})
            notify.queue(db, "arrecadacao_divergencia", f"Conciliação da {(g['name'] if g else 'igreja')[:60]}: "
                         f"{len(new)} divergência{'s' if len(new) > 1 else ''} nova{'s' if len(new) > 1 else ''} ({'; '.join(kinds)}). "
                         "Veja em /ademir/arrecadacao/repasses.")
            db.execute(f"UPDATE fund_recon_issues SET told_at=? WHERE id IN ({','.join('?' * len(new))})", (now, *[i["id"] for i in new]))
    return new


def reconcile_group(db, group_id, now=None, force=False):
    """Todas as contas de uma igreja (e o lado da plataforma, se a igreja tem contribuições com destino). Para o /ademir."""
    now = now or _now()
    mode = live()
    out = {}
    first = _destination_used(db, mode, group_id)
    if first is not None:
        for ttype in PLATFORM_TYPES:
            if force:
                _save(db, f"{PLATFORM}:{ttype}", mode, None, next_try=None)
            out[f"{PLATFORM}:{ttype}"] = run_scope(db, PLATFORM, mode, None, start=first, now=now, ttype=ttype)
    for acc in _accounts(db, mode, now):
        if acc["group_id"] == group_id:
            if force:
                _save(db, acc["id"], mode, group_id, next_try=None)
            out[acc["id"]] = run_scope(db, acc["id"], mode, group_id, start=acc["created"] - 86400, now=now)
    _finish(db, mode, {group_id}, now)
    return out


def _destination_used(db, mode, group_id=None):
    """O instante da primeira contribuição confirmada no modo com destino (de onde a leitura da plataforma começa), ou None."""
    sql = "SELECT MIN(created) FROM fund_donations WHERE livemode=? AND charge_mode='destino' AND simulated=0 AND status IN ('paid','refunded')"
    args = [mode]
    if group_id is not None:
        sql += " AND group_id=?"
        args.append(group_id)
    first = db.execute(sql, args).fetchone()[0]
    return None if first is None else max(0, first - 86400)


def _finish(db, mode, groups, now):
    with db:
        relink(db, mode)
        for gid in groups:
            recompute(db, gid, mode, now)
    issues = 0
    for gid in groups:
        issues += len(check(db, gid, mode, now))
    return issues


def tick(db, now=None):
    """Agendador: concilia as contas que estão no horário (uma vez por dia; falha tenta de novo uma hora depois)."""
    now = now or _now()
    if not billing._config("STRIPE_SECRET_KEY"):
        return {"pulado": "sem chave da Stripe"}
    mode = live()
    out = {"ok": 0, "parcial": 0, "falhou": 0, "divergencias": 0}
    touched = set()
    budget = SCOPES_PER_TICK
    first = _destination_used(db, mode)
    if first is not None:
        for ttype in PLATFORM_TYPES:
            if budget and due(_rec(db, f"{PLATFORM}:{ttype}", mode), now):
                budget -= 1
                out[run_scope(db, PLATFORM, mode, None, start=first, now=now, ttype=ttype)] += 1
                touched.update(r["group_id"] for r in db.execute(
                    "SELECT DISTINCT group_id FROM fund_ledger WHERE scope=? AND livemode=? AND updated>=?", (PLATFORM, mode, now)))
    for acc in _accounts(db, mode, now):
        if not budget:
            break
        if due(_rec(db, acc["id"], mode), now):
            budget -= 1
            result = run_scope(db, acc["id"], mode, acc["group_id"], start=acc["created"] - 86400, now=now)
            out[result] += 1
            if result != "falhou":
                touched.add(acc["group_id"])
    touched.discard(None)
    if touched:
        out["divergencias"] = _finish(db, mode, touched, now)
    return out


# ───────── o que as telas mostram
def state(db, accounts, mode=None, now=None, recs=None):
    """A situação da conciliação das contas: {'ok': instante da última que deu certo, 'failed': instante da falha, 'retry': quando
    tenta de novo, 'never': nunca conciliou}."""
    mode = live() if mode is None else mode
    now = now or _now()
    if recs is None:
        recs = [r for r in (_rec(db, a, mode) for a in accounts if a) if r]
    oks = [r["last_ok"] for r in recs if r["last_ok"]]
    bad = [r for r in recs if r["last_error"] and (r["last_try"] or 0) > (r["last_ok"] or 0)]
    out = {"ok": min(oks) if oks and len(oks) == len(recs) else (max(oks) if oks else None), "never": not oks, "failed": None, "retry": None}
    if bad:
        worst = max(bad, key=lambda r: r["last_try"])
        out.update(failed=worst["last_try"], retry=worst["next_try"])
    out["ok_text"] = (f"{day_text(out['ok'], now)} às {hour(out['ok'])}") if out["ok"] else ""
    return out


def payouts_of(db, accounts, mode=None, limit=6):
    mode = live() if mode is None else mode
    if not accounts:
        return []
    marks = ",".join("?" * len(accounts))
    return [dict(r, label=PAYOUT_TEXT.get(r["status"], r["status"])) for r in db.execute(
        f"""SELECT id, amount_cents, status, arrival_date, created, failure_code FROM fund_payouts WHERE account IN ({marks}) AND livemode=?
            ORDER BY COALESCE(arrival_date, created) DESC, created DESC LIMIT ?""", (*accounts, mode, limit))]


def failed_payout(db, group_id, mode=None, now=None):
    """O último saque com falha da igreja nos últimos 30 dias, se nenhum saque pago veio depois dele."""
    mode = live() if mode is None else mode
    now = now or _now()
    row = db.execute(FAILED_SQL, {"g": group_id, "m": mode, "since": now - 30 * 86400}).fetchone()
    return json.loads(row[0]) if row else None


FAILED_SQL = """SELECT json_object('id', p.id, 'amount_cents', p.amount_cents, 'failure_code', p.failure_code, 'updated', p.updated,
                                     'created', p.created)
                 FROM fund_payouts p WHERE p.group_id=:g AND p.livemode=:m AND p.status='failed' AND p.created>:since
                 AND NOT EXISTS(SELECT 1 FROM fund_payouts q WHERE q.group_id=p.group_id AND q.livemode=p.livemode AND q.status='paid'
                                AND q.created>p.created)
                 ORDER BY p.created DESC LIMIT 1"""


def campaign_money(db, camp, led, mode=None, now=None):
    """Os números da conciliação no painel da campanha, numa ida ao banco: na conta da igreja, em trânsito, saques, o saque com
    falha e a situação da conciliação das contas que receberam as contribuições (ou a conta em uso da igreja)."""
    mode = live() if mode is None else mode
    now = now or _now()
    row = db.execute(f"""WITH acc(id) AS (
            SELECT DISTINCT stripe_account FROM fund_donations WHERE campaign_id=:c AND livemode=:m AND simulated=0
            UNION SELECT id FROM fund_stripe_accounts WHERE group_id=:g AND livemode=:m AND simulated=0 AND retired IS NULL)
        SELECT (SELECT json_group_array(id) FROM acc) AS accounts,
               (SELECT json_group_array(json_object('last_ok', last_ok, 'last_try', last_try, 'last_error', last_error, 'next_try', next_try))
                  FROM fund_recon WHERE livemode=:m AND scope IN (SELECT id FROM acc)) AS recs,
               (SELECT COALESCE(SUM(banked_cents), 0) FROM fund_donations WHERE campaign_id=:c AND livemode=:m AND simulated=0
                  AND status IN ('paid','refunded')) AS banked,
               (SELECT COUNT(*) FROM fund_donations WHERE campaign_id=:c AND livemode=:m AND simulated=0 AND status IN ('paid','refunded')
                  AND reconciled_at IS NULL) AS unrec,
               (SELECT COUNT(DISTINCT p.id) FROM fund_ledger l JOIN fund_donations d ON d.id=l.donation_id AND l.scope=d.stripe_account
                  JOIN fund_payouts p ON p.id=l.payout_id WHERE d.campaign_id=:c AND d.livemode=:m AND p.status='paid') AS n_paid,
               (SELECT MIN(arrival_date) FROM fund_payouts WHERE account IN (SELECT id FROM acc) AND livemode=:m
                  AND status IN ('pending','in_transit')) AS next_arrival,
               (SELECT json_group_array(json_object('id', id, 'amount_cents', amount_cents, 'status', status, 'arrival_date', arrival_date,
                                                    'created', created, 'failure_code', failure_code))
                  FROM (SELECT * FROM fund_payouts WHERE account IN (SELECT id FROM acc) AND livemode=:m
                        ORDER BY COALESCE(arrival_date, created) DESC, created DESC LIMIT 5)) AS payouts,
               ({FAILED_SQL}) AS failed""",
                     {"c": camp["id"], "g": camp["group_id"], "m": mode, "since": now - 30 * 86400}).fetchone()
    accounts = [a for a in json.loads(row["accounts"] or "[]") if a]
    st = state(db, accounts, mode, now, recs=json.loads(row["recs"] or "[]"))
    payouts = [dict(p, label=PAYOUT_TEXT.get(p["status"], p["status"])) for p in json.loads(row["payouts"] or "[]")]
    return {"state": st, "banked": row["banked"], "transit": led["after_fee"] - row["banked"], "n_payouts": row["n_paid"] or 0,
            "unreconciled": row["unrec"] or 0, "next_arrival": row["next_arrival"], "payouts": payouts,
            "failed": json.loads(row["failed"]) if row["failed"] else None, "accounts": accounts}


def church_numbers(db, group_id, mode=None):
    """Os três números de uma igreja: o que o site registrou, o que a Stripe diz e o que chegou na conta bancária."""
    mode = live() if mode is None else mode
    site = db.execute("""SELECT COUNT(*) AS n, COALESCE(SUM(total_cents), 0) AS gross, COALESCE(SUM(refunded_cents + disputed_cents), 0) AS back,
                                COALESCE(SUM(fee_cents), 0) AS fee FROM fund_donations
                         WHERE group_id=? AND livemode=? AND simulated=0 AND status IN ('paid','refunded')""", (group_id, mode)).fetchone()
    accounts = [r["id"] for r in db.execute("SELECT id FROM fund_stripe_accounts WHERE group_id=? AND livemode=? AND simulated=0", (group_id, mode))]
    marks = ",".join("?" * len(accounts)) or "''"
    stripe = db.execute(f"""SELECT COUNT(CASE WHEN kind='contribuicao' THEN 1 END) AS n,
                                   COALESCE(SUM(CASE WHEN kind IN ('contribuicao','reembolso','contestacao') THEN amount_cents END), 0) AS kept,
                                   COALESCE(SUM(CASE WHEN kind IN ('contribuicao','reembolso','contestacao','taxa_devolvida') THEN stripe_fee_cents END), 0) AS fees,
                                   COALESCE(SUM(CASE WHEN kind IN ('contribuicao','reembolso','contestacao','taxa_devolvida') THEN app_fee_cents END), 0) AS app,
                                   COALESCE(SUM(CASE WHEN kind IN ('contribuicao','reembolso','contestacao','taxa_devolvida') THEN net_cents END), 0) AS net
                            FROM fund_ledger WHERE scope IN ({marks}) AND livemode=? AND donation_id IS NOT NULL""", (*accounts, mode)).fetchone()
    bank = db.execute(f"""SELECT COALESCE(SUM(l.net_cents), 0) AS banked, COUNT(DISTINCT l.payout_id) AS n FROM fund_ledger l
                          JOIN fund_payouts p ON p.id=l.payout_id WHERE l.scope IN ({marks}) AND l.livemode=? AND p.status='paid'
                          AND l.donation_id IS NOT NULL AND l.kind IN ('contribuicao','reembolso','contestacao','taxa_devolvida')""",
                      (*accounts, mode)).fetchone()
    kept = site["gross"] - site["back"]
    out = {"site": {"n": site["n"], "gross": site["gross"], "kept": kept, "fee": site["fee"]},
           "stripe": {"n": stripe["n"], "kept": stripe["kept"], "fees": stripe["fees"], "app": stripe["app"], "net": stripe["net"]},
           "bank": {"banked": bank["banked"], "n": bank["n"], "transit": stripe["net"] - bank["banked"]},
           "state": state(db, accounts, mode), "accounts": accounts}
    out["match"] = out["site"]["kept"] == out["stripe"]["kept"] and out["site"]["n"] == out["stripe"]["n"]
    out["gap"] = out["site"]["kept"] - out["stripe"]["kept"]
    return out


def open_issues(db, mode=None, group_id=None, limit=200):
    mode = live() if mode is None else mode
    sql = """SELECT i.*, g.name AS g_name, d.receipt_no, d.campaign_title, d.paid_at FROM fund_recon_issues i
             LEFT JOIN groups g ON g.id=i.group_id LEFT JOIN fund_donations d ON d.id=i.donation_id
             WHERE i.livemode=? AND i.resolved_at IS NULL"""
    args = [mode]
    if group_id is not None:
        sql += " AND i.group_id=?"
        args.append(group_id)
    return [dict(r, text=ISSUE_TEXT[r["kind"]], field_text=FIELD_TEXT.get(r["field"], "")) for r in
            db.execute(sql + " ORDER BY i.first_seen LIMIT ?", (*args, limit))]


def issue_count(db):
    return db.execute("SELECT count(*) FROM fund_recon_issues WHERE livemode=? AND resolved_at IS NULL", (live(),)).fetchone()[0]


def failed_count(db):
    return db.execute("""SELECT count(*) FROM fund_payouts p WHERE livemode=? AND status='failed' AND created>?
                         AND NOT EXISTS(SELECT 1 FROM fund_payouts q WHERE q.group_id=p.group_id AND q.livemode=p.livemode
                                        AND q.status='paid' AND q.created>p.created)""", (live(), _now() - 30 * 86400)).fetchone()[0]


# ───────── /ademir/arrecadacao/repasses
@bp.route("/ademir/arrecadacao/repasses", methods=["GET", "POST"])
@admin_required
def admin_page():
    """Conciliação por igreja: os três números, a hora da última conciliação, saques, falhas e divergências."""
    db, user = get_db(), current_user()
    if request.method == "POST":
        action = request.form.get("acao")
        if action == "conciliar":
            gid = request.form.get("igreja", type=int)
            if not gid or not db.execute("SELECT 1 FROM fund_stripe_accounts WHERE group_id=?", (gid,)).fetchone():
                abort(404)
            if not billing._config("STRIPE_SECRET_KEY"):
                flash("A chave da Stripe não está configurada.")
            else:
                result = reconcile_group(db, gid, force=True)
                with db:
                    fundraising.audit(db, user, "conciliacao_manual", {"result": result}, group_id=gid)
                flash("Conciliação feita." if result and all(v == "ok" for v in result.values()) else
                      "A Stripe não respondeu a tudo. O que foi lido ficou guardado; a próxima tentativa continua de onde parou."
                      if result else "Nenhuma conta para conciliar.")
            return redirect(url_for("fund_recon.admin_page") + (f"#igreja-{gid}" if gid else ""), code=303)
        if action == "arquivar":
            note = (request.form.get("nota") or "").strip()[:500]
            iid = request.form.get("divergencia", type=int)
            if len(note) < NOTE_MIN:
                flash("Escreva o que foi conferido, com pelo menos 10 letras.")
            else:
                with db:
                    row = db.execute("SELECT * FROM fund_recon_issues WHERE id=?", (iid,)).fetchone()
                    if row is None:
                        abort(404)
                    db.execute("UPDATE fund_recon_issues SET resolved_at=?, resolved_by=?, resolved_note=? WHERE id=? AND resolved_at IS NULL",
                               (_now(), user["id"], note, iid))
                    fundraising.audit(db, user, "divergencia_arquivada", {"issue": iid, "note": note}, group_id=row["group_id"])
                flash("Divergência arquivada com a nota.")
            return redirect(url_for("fund_recon.admin_page"), code=303)
        abort(400)
    mode = live()
    churches = []
    for r in db.execute("""SELECT DISTINCT s.group_id, g.name, g.slug FROM fund_stripe_accounts s LEFT JOIN groups g ON g.id=s.group_id
                           WHERE s.livemode=? AND s.simulated=0 ORDER BY g.name""", (mode,)).fetchall():
        nums = church_numbers(db, r["group_id"], mode)
        churches.append(dict(gid=r["group_id"], name=r["name"] or f"Igreja {r['group_id']}", slug=r["slug"], nums=nums,
                             payouts=payouts_of(db, nums["accounts"], mode, 8), failed=failed_payout(db, r["group_id"], mode),
                             issues=len(open_issues(db, mode, r["group_id"]))))
    return render_template("admin_fund_recon.html", subnav=fundraising.subnav("repasses"), churches=churches, issues=open_issues(db, mode),
                           money=money, when=when, hour=hour, live=mode, note_min=NOTE_MIN, configured=bool(billing._config("STRIPE_SECRET_KEY")))
