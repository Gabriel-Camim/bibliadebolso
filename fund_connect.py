"""Arrecadação, etapa 4: liberação da igreja e conta conectada da Stripe.

O que existe nesta etapa
  - Pedido de liberação (fund_accounts): só o responsável pela página (groups.owner_id) pede, com razão social, CNPJ
    (dígitos conferidos, inclusive o formato alfanumérico), nome e e-mail de quem responde e a declaração de que representa
    a igreja. O termo de adesão assinado (etapa 3, fund_sign) é pré-requisito, e a página precisa ter a idade mínima da
    política (church_min_age_days). Pendente ou recusado, o pedido pode ser corrigido e reenviado; liberado, os dados só
    mudam pelo dono do site.
  - Análise em /ademir/arrecadacao/igrejas: aprovar, recusar com motivo, suspender e reativar. Tudo em fund_audit. A tela
    manda junto o instante do pedido que o dono viu: se a igreja reenviou no meio, a decisão não vale.
  - Conta conectada da Stripe: uma por igreja e por ambiente (teste ou produção), criada com as propriedades "controller"
    (painel completo da Stripe para a igreja, tarifas pagas pela conta). Pronta para cobrança direta, com o cabeçalho
    Stripe-Account (billing._stripe(account=...)). O modo alternativo "cobrança com destino" (o do PR 75) fica guardado por
    igreja (fund_accounts.charge_mode) e a campanha poderá sobrepor (receiver(..., campaign)). Cadastro pelo Account Link
    da Stripe, volta para o site e leitura do estado (charges_enabled, payouts_enabled, pendências) traduzido em frases.
  - Webhook /stripe/connect/webhook: assinatura conferida com um ou mais segredos (STRIPE_CONNECT_WEBHOOK_SECRET, separados
    por vírgula, para a troca de segredo), ambiente igual ao do servidor, conta conhecida (senão 400) e idempotência por
    fund_events (o mesmo evento não é aplicado duas vezes). account.updated e capability.updated atualizam o estado (um
    evento mais antigo que o estado guardado não volta o relógio); account.application.deauthorized aposenta a conta.
    Etapas seguintes: checkout.session.* (fund_give), refund e dispute (fund_refunds) e payout.* (fund_recon).
  - receiver(db, group_id, campaign=None): a pergunta que a etapa de contribuição faz. Devolve a conta e o modo só quando a
    igreja está liberada, com a adesão em dia e a conta do ambiente atual pronta. Conta de teste nunca recebe em produção;
    conta simulada só existe e só recebe na homologação (STAGING=1).

Nada de campanhas nesta etapa. Tudo atrás da chave do módulo: desligado em /ademir, as telas da igreja dão 404 para todos
menos o dono do site. O webhook funciona sempre, para o estado das contas não ficar velho.
"""
import hashlib
import hmac
import json
import re
import secrets
import sqlite3
import time
from datetime import datetime

from flask import Blueprint, abort, current_app, flash, redirect, render_template, request, url_for

import billing
import fund_sign
import fundraising
import staff
from accounts import _is_owner, admin_required, current_user, login_required
from core import get_db

bp = Blueprint("fund_connect", __name__)

BRT = fundraising.BRT
STATUS = {"pendente": "Em análise", "aprovada": "Liberada", "recusada": "Recusada", "suspensa": "Suspensa"}
MODES = {"direta": "Cobrança direta na conta da igreja", "destino": "Cobrança com destino (a Stripe repassa à igreja)"}
REASON_MIN = 10
LEGAL_MIN, LEGAL_MAX = 5, 140
CONTACT_MAX, NOTE_MAX = 100, 600
REMIND_EVERY = 24 * 3600
ACCT_RE = re.compile(r"^acct_[A-Za-z0-9]{6,64}$")
EVENT_RE = re.compile(r"^evt_[A-Za-z0-9]{6,80}$")
WEBHOOK_TOLERANCE = 300
# Conta conectada para cobrança direta [Stripe: confirmar com a Stripe Brasil]. Painel completo: a igreja vê extratos,
# contestações e banco na própria Stripe e paga as tarifas dela. Com o painel completo, a Stripe exige perdas por conta dela
# e a coleta dos dados pela própria Stripe. 'transfers' fica pedido para o modo alternativo (cobrança com destino).
CONTROLLER = {"controller[stripe_dashboard][type]": "full", "controller[fees][payer]": "account",
              "controller[losses][payments]": "stripe", "controller[requirement_collection]": "stripe"}
MCC_RELIGIOUS = "8661"

LOG_TEXT = {"arrecadacao_pedido": "pediu a liberação da arrecadação", "arrecadacao_stripe": "abriu o cadastro da conta na Stripe",
            "arrecadacao_lembrete": "lembrou o responsável do que falta para a arrecadação"}
staff.LOG_TEXT.update(LOG_TEXT)


def init(db):
    db.executescript("""
        -- Pedido de liberação, um por igreja. Sem REFERENCES em groups: o registro fica se a página for apagada.
        CREATE TABLE IF NOT EXISTS fund_accounts (
            group_id INTEGER PRIMARY KEY, legal_name TEXT NOT NULL, cnpj TEXT NOT NULL, contact_name TEXT NOT NULL,
            contact_email TEXT NOT NULL, note TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'pendente' CHECK(status IN ('pendente','aprovada','recusada','suspensa')),
            reason TEXT NOT NULL DEFAULT '', charge_mode TEXT NOT NULL DEFAULT 'direta' CHECK(charge_mode IN ('direta','destino')),
            adhesion_signature_id TEXT, requested_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
            requested INTEGER NOT NULL, first_requested INTEGER NOT NULL, decided INTEGER,
            decided_by INTEGER REFERENCES users(id) ON DELETE SET NULL, updated INTEGER NOT NULL
        );
        CREATE INDEX IF NOT EXISTS fund_accounts_status ON fund_accounts(status, requested);
        CREATE INDEX IF NOT EXISTS fund_accounts_cnpj ON fund_accounts(cnpj);
        -- Contas conectadas da Stripe. No máximo uma em uso por igreja e por ambiente; a aposentada (desautorizada) fica.
        CREATE TABLE IF NOT EXISTS fund_stripe_accounts (
            id TEXT PRIMARY KEY, group_id INTEGER NOT NULL, livemode INTEGER NOT NULL CHECK(livemode IN (0,1)),
            simulated INTEGER NOT NULL DEFAULT 0, charges_enabled INTEGER NOT NULL DEFAULT 0, payouts_enabled INTEGER NOT NULL DEFAULT 0,
            details_submitted INTEGER NOT NULL DEFAULT 0, capabilities_json TEXT NOT NULL DEFAULT '{}',
            capabilities_at_json TEXT NOT NULL DEFAULT '{}',
            requirements_json TEXT NOT NULL DEFAULT '{}', disabled_reason TEXT NOT NULL DEFAULT '',
            state_at INTEGER NOT NULL DEFAULT 0, checked INTEGER, created INTEGER NOT NULL,
            created_by INTEGER REFERENCES users(id) ON DELETE SET NULL, retired INTEGER, retired_reason TEXT NOT NULL DEFAULT ''
        );
        CREATE UNIQUE INDEX IF NOT EXISTS fund_stripe_one ON fund_stripe_accounts(group_id, livemode) WHERE retired IS NULL;
        CREATE INDEX IF NOT EXISTS fund_stripe_group ON fund_stripe_accounts(group_id, livemode, created);
        -- Eventos do webhook Connect já aplicados: o mesmo id nunca é aplicado duas vezes.
        CREATE TABLE IF NOT EXISTS fund_events (
            id TEXT PRIMARY KEY, account TEXT NOT NULL, type TEXT NOT NULL, livemode INTEGER NOT NULL, created INTEGER NOT NULL,
            received INTEGER NOT NULL, processed INTEGER, note TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX IF NOT EXISTS fund_events_account ON fund_events(account, created);
    """)


def _now():
    return int(time.time())


def first_name(name):
    parts = (name or "").split()
    return parts[0] if parts else ""


def live():
    """1 em produção (chave sk_live), 0 em teste. Na homologação a chave de produção é ignorada (billing._config)."""
    return int(billing._live_mode())


def simulated():
    import staging
    return staging.active()


# ───────── CNPJ (do PR 75)
def clean_cnpj(text):
    """CNPJ só com letras e números, ou None. Aceita o formato alfanumérico (12 letras ou números + 2 dígitos verificadores)."""
    raw = re.sub(r"[.\-/\s]", "", (text or "").upper())
    if not re.fullmatch(r"[0-9A-Z]{12}[0-9]{2}", raw) or len(set(raw)) == 1:
        return None
    digits = [ord(ch) - 48 for ch in raw]
    for size in (12, 13):
        weights = [(size - 1 - i) % 8 + 2 for i in range(size)]
        rest = sum(d * w for d, w in zip(digits, weights)) % 11
        if digits[size] != (0 if rest < 2 else 11 - rest):
            return None
    return raw


def show_cnpj(raw):
    return f"{raw[:2]}.{raw[2:5]}.{raw[5:8]}/{raw[8:12]}-{raw[12:]}" if len(raw or "") == 14 else raw or ""


# ───────── leitura
def account(db, group_id):
    row = db.execute("SELECT * FROM fund_accounts WHERE group_id=?", (group_id,)).fetchone()
    return dict(row, label=STATUS[row["status"]], cnpj_text=show_cnpj(row["cnpj"])) if row else None


def _stripe_view(row):
    if row is None:
        return None
    out = dict(row)
    out["capabilities"] = json.loads(row["capabilities_json"] or "{}")
    out["capabilities_at"] = json.loads(row["capabilities_at_json"] or "{}")
    out["requirements"] = json.loads(row["requirements_json"] or "{}")
    return out


def stripe_row(db, group_id, livemode=None):
    """A conta em uso desta igreja no ambiente (o atual, se não disser)."""
    mode = live() if livemode is None else int(livemode)
    return _stripe_view(db.execute("SELECT * FROM fund_stripe_accounts WHERE group_id=? AND livemode=? AND retired IS NULL",
                                   (group_id, mode)).fetchone())


def shown_row(db, group_id):
    """A conta que a tela mostra: a em uso no ambiente atual, senão a última aposentada dele (para dizer que foi desconectada)."""
    row = stripe_row(db, group_id)
    if row is None:
        row = _stripe_view(db.execute("SELECT * FROM fund_stripe_accounts WHERE group_id=? AND livemode=? ORDER BY retired DESC LIMIT 1",
                                      (group_id, live())).fetchone())
    return row


def stripe_rows(db, group_id):
    return [_stripe_view(r) for r in db.execute("SELECT * FROM fund_stripe_accounts WHERE group_id=? ORDER BY created DESC", (group_id,))]


def stripe_ready(row, mode="direta"):
    """A conta pode receber pelo modo escolhido. A simulada só vale na homologação; a de outro ambiente nunca vale."""
    if row is None or row["retired"] or row["livemode"] != live():
        return False
    if row["simulated"]:
        return simulated()
    caps = row["capabilities"]
    ok = bool(row["charges_enabled"]) and caps.get("card_payments") == "active"
    return ok and (mode != "destino" or caps.get("transfers") == "active")


def charge_mode(acc, campaign=None):
    """O modo de cobrança: o da campanha, quando ela tiver um (fund_campaigns.charge_mode, etapa 8), senão o da igreja."""
    chosen = (campaign or {}).get("charge_mode") if campaign else None
    return chosen if chosen in MODES else (acc or {}).get("charge_mode") or "direta"


def adhesion_ok(db, group_id):
    status = fund_sign.adhesion_status(db, group_id)
    return bool(status["signed"] and not status["needs"]), status


def receiver(db, group_id, campaign=None):
    """Para onde vai o dinheiro desta igreja agora: {'account', 'mode', 'livemode', 'simulated'} ou None.

    Exige: pedido liberado, termo de adesão em dia e a conta do ambiente atual pronta para o modo de cobrança.
    Não confere a chave do módulo nem o "Parar tudo": isso é fundraising.accepting(db), que a contribuição pergunta antes."""
    acc = account(db, group_id)
    if not acc or acc["status"] != "aprovada" or not adhesion_ok(db, group_id)[0]:
        return None
    mode = charge_mode(acc, campaign)
    row = stripe_row(db, group_id)
    if not stripe_ready(row, mode):
        return None
    return {"account": row["id"], "mode": mode, "livemode": row["livemode"], "simulated": bool(row["simulated"])}


# ───────── pendências da Stripe em frases
REQ_TEXT = (   # (prefixo do código da Stripe, o que falta). O primeiro prefixo que casa vale.
    ("external_account", "cadastrar a conta bancária da igreja"),
    ("tos_acceptance", "aceitar os termos de serviço da Stripe"),
    ("company.verification.document", "enviar um documento da igreja, como o cartão do CNPJ ou o estatuto"),
    ("company.tax_id", "informar o CNPJ da igreja"),
    ("company.name", "informar a razão social da igreja"),
    ("company.address", "informar o endereço da igreja"),
    ("company.phone", "informar o telefone da igreja"),
    ("company.", "completar os dados da igreja"),
    ("business_type", "escolher o tipo de organização"),
    ("business_profile", "descrever a atividade da igreja"),
    ("settings.payments.statement_descriptor", "escolher o nome que aparece na fatura do cartão"),
    ("representative.verification", "enviar o documento de identidade de quem representa a igreja"),
    ("representative", "informar os dados de quem representa a igreja: nome, CPF, data de nascimento e endereço"),
    ("person_", "completar os dados de uma pessoa da diretoria"),
    ("owners", "informar os dirigentes da igreja"),
    ("directors", "informar os dirigentes da igreja"),
    ("executives", "informar os dirigentes da igreja"),
)
DISABLED_TEXT = (
    ("requirements.past_due", "A Stripe parou os recebimentos porque há pendências com prazo vencido."),
    ("requirements.pending_verification", "A Stripe está conferindo os dados enviados."),
    ("under_review", "A Stripe está analisando a conta."),
    ("listed", "A Stripe está analisando a conta."),
    ("rejected", "A Stripe recusou a conta. Fale com a Bíblia de Bolso."),
    ("platform_paused", "Os recebimentos estão pausados pela Bíblia de Bolso."),
    ("action_required", "Falta ativar um meio de pagamento na Stripe."),
)
CAP_TEXT = {"active": "ativo", "pending": "em análise", "inactive": "inativo", "unrequested": "não pedido"}


def requirement_text(code):
    for prefix, text in REQ_TEXT:
        if code.startswith(prefix):
            return text
    return "enviar uma informação que a Stripe pediu"


def _dedup(items):
    out = []
    for item in items:
        if item not in out:
            out.append(item)
    return out


def stripe_state(row, mode="direta"):
    """O que a tela diz da conta: situação, o que falta (frases), se a Stripe está conferindo, prazo, Pix e saques."""
    if row is None:
        return {"key": "sem_conta", "title": "Conta de recebimento ainda não cadastrada", "missing": [], "verifying": False}
    if row["retired"]:
        return {"key": "desconectada", "title": "A igreja tirou a autorização da Bíblia de Bolso na Stripe",
                "text": "As contribuições não chegam a esta conta. Cadastre a conta de novo para voltar a receber.", "missing": [], "verifying": False}
    req, caps = row["requirements"], row["capabilities"]
    due = list(req.get("past_due") or []) + list(req.get("currently_due") or [])
    missing = _dedup([requirement_text(c) for c in due])
    verifying = bool(req.get("pending_verification"))
    deadline = req.get("current_deadline")
    pix = caps.get("pix_payments")
    out = {"missing": missing, "verifying": verifying, "deadline": deadline if isinstance(deadline, int) else None,
           "past_due": bool(req.get("past_due")), "payouts": bool(row["payouts_enabled"]),
           "pix": CAP_TEXT.get(pix, "não pedido") if pix else "não pedido", "card": CAP_TEXT.get(caps.get("card_payments"), "não pedido"),
           "transfers": CAP_TEXT.get(caps.get("transfers"), "não pedido"), "simulated": bool(row["simulated"])}
    if stripe_ready(row, mode):
        out.update(key="pronta", title="Pronta para receber")
    elif row["simulated"]:
        out.update(key="simulada_fora", title="Conta simulada", text="Conta simulada da homologação. Fora da homologação ela não recebe.")
    elif row["livemode"] != live():
        out.update(key="outro_ambiente", title="Conta de teste", text="Esta conta é do ambiente de teste e não recebe em produção.")
    else:
        reason = row["disabled_reason"] or ""
        text = next((t for p, t in DISABLED_TEXT if reason.startswith(p)), "")
        if not row["details_submitted"]:
            out.update(key="cadastro", title="Cadastro na Stripe por terminar", text=text)
        elif verifying and not missing:
            out.update(key="conferindo", title="A Stripe está conferindo o cadastro", text=text or "Isso pode levar alguns dias. Nada a fazer agora.")
        elif mode == "destino" and caps.get("transfers") != "active" and row["charges_enabled"]:
            out.update(key="pendente", title="Falta liberar o repasse da Stripe", text="O modo de cobrança com destino precisa do repasse ativo na conta.")
        else:
            out.update(key="pendente", title="A Stripe pede mais dados", text=text or "A Stripe ainda não liberou os recebimentos.")
    return out


# ───────── estado da conta vindo da Stripe
def _requirements(obj):
    req = obj.get("requirements") or {}
    keep = {k: [str(x) for x in (req.get(k) or [])][:40] for k in ("currently_due", "past_due", "eventually_due", "pending_verification")}
    if isinstance(req.get("current_deadline"), int):
        keep["current_deadline"] = req["current_deadline"]
    return keep, str(req.get("disabled_reason") or "")[:80]


def apply_account(db, row, obj, stamp):
    """Grava o estado de um objeto Account da Stripe. Estado mais antigo que o guardado não vale. Devolve (antes, depois) ou None."""
    if stamp < (row["state_at"] or 0):
        return None
    caps = {k: str(v) for k, v in (obj.get("capabilities") or {}).items() if isinstance(v, str)}
    # Uma capacidade que um capability.updated mais novo que este retrato já mudou fica como está.
    newer = {k: t for k, t in (row["capabilities_at"] or {}).items() if t > stamp}
    for name in newer:
        if name in row["capabilities"]:
            caps[name] = row["capabilities"][name]
        else:
            caps.pop(name, None)
    req, reason = _requirements(obj)
    before = {"charges": bool(row["charges_enabled"]), "past_due": bool((row["requirements"] or {}).get("past_due"))}
    db.execute("""UPDATE fund_stripe_accounts SET charges_enabled=?, payouts_enabled=?, details_submitted=?, capabilities_json=?,
                  capabilities_at_json=?, requirements_json=?, disabled_reason=?, state_at=?, checked=? WHERE id=?""",
               (int(bool(obj.get("charges_enabled"))), int(bool(obj.get("payouts_enabled"))), int(bool(obj.get("details_submitted"))),
                json.dumps(caps, sort_keys=True), json.dumps(newer, sort_keys=True), json.dumps(req, sort_keys=True), reason, stamp,
                _now(), row["id"]))
    after = {"charges": bool(obj.get("charges_enabled")), "past_due": bool(req.get("past_due"))}
    return before, after


def apply_capability(db, row, obj, stamp):
    """capability.updated: só o estado daquela capacidade (cartão, Pix, repasse).

    Cada capacidade guarda o instante do último estado aplicado. Vale o evento que não for mais antigo que esse instante
    nem que o último retrato completo da conta (state_at); um evento atrasado não volta a capacidade para trás."""
    if not isinstance(obj.get("id"), str) or not isinstance(obj.get("status"), str):
        return None
    name = obj["id"][:40]
    stamps = dict(row["capabilities_at"] or {})
    if stamp < max(row["state_at"] or 0, stamps.get(name, 0)):
        return None
    caps = dict(row["capabilities"])
    caps[name] = obj["status"][:20]
    stamps[name] = stamp
    db.execute("UPDATE fund_stripe_accounts SET capabilities_json=?, capabilities_at_json=?, checked=? WHERE id=?",
               (json.dumps(caps, sort_keys=True), json.dumps(stamps, sort_keys=True), _now(), row["id"]))
    return True


def sync(db, row):
    """Pergunta à Stripe o estado da conta (na volta do cadastro e no /ademir): (conta, conferiu). Sem resposta, fica o que estava guardado."""
    if row is None or row["simulated"] or row["retired"] or row["livemode"] != live():
        return row, False
    try:
        remote = billing._stripe("accounts/" + row["id"])
    except billing.StripeUnavailable:
        return row, False
    if remote.get("id") != row["id"]:
        return row, False
    with db:
        change = apply_account(db, _stripe_view(db.execute("SELECT * FROM fund_stripe_accounts WHERE id=?", (row["id"],)).fetchone()), remote, _now())
    _after_change(db, row["group_id"], change)
    return _stripe_view(db.execute("SELECT * FROM fund_stripe_accounts WHERE id=?", (row["id"],)).fetchone()), True


# ───────── e-mails (fora da transação)
def _owner(db, group_id):
    return db.execute("""SELECT g.id, g.slug, g.name, g.owner_id, u.email, u.name AS owner_name FROM groups g
                         LEFT JOIN users u ON u.id=g.owner_id WHERE g.id=?""", (group_id,)).fetchone()


def _home_url(slug):
    return fund_sign._base_url() + url_for("fund_connect.church_home", slug=slug)


def owner_mail(db, group_id, lines):
    """(e-mail, texto) do aviso ao responsável pela página, ou None quando não há para quem mandar."""
    who = _owner(db, group_id)
    if not who or not fund_sign.email_ok(who["email"]):
        return None
    body = "\n\n".join([f"Olá, {first_name(who['owner_name']) or 'tudo bem'}."] + list(lines) +
                       [f"Veja na página da arrecadação: {_home_url(who['slug'])}", "Bíblia de Bolso"])
    return who["email"], body


def mail_owner(db, group_id, subject, lines):
    found = owner_mail(db, group_id, lines)
    return fund_sign._send_mail(found[0], subject, found[1]) if found else False


def _moderation_sweep(db, group_id):
    """Etapa 16: a conta deixou de poder receber (pausa automática das abertas) ou voltou (as pausadas por isso voltam)."""
    try:
        import fund_moderation
        fund_moderation.stripe_changed(db, group_id)
    except Exception:              # o agendador confere de novo; o webhook não repete por causa disto
        current_app.logger.warning("Falha ao conferir as campanhas depois da mudança na conta da Stripe.")


def _after_change(db, group_id, change):
    """Avisa o responsável por e-mail quando a Stripe para os recebimentos ou passa a ter pendência vencida."""
    if not change:
        return
    _moderation_sweep(db, group_id)
    before, after = change
    acc = account(db, group_id)
    if not acc or acc["status"] != "aprovada":
        return
    if (before["charges"] and not after["charges"]) or (after["past_due"] and not before["past_due"]):
        try:                                   # o sino do responsável e da tesouraria, ao lado do e-mail (etapa 10)
            import fund_notices
            with db:
                fund_notices.church_bell(db, group_id, "arrecadacao_stripe", "tesouraria")
        except Exception:
            current_app.logger.warning("Falha ao gravar o aviso da Stripe no sino.")
        mail_owner(db, group_id, "A Stripe pede dados da igreja para continuar recebendo",
                   ["A Stripe pediu dados da igreja para continuar recebendo as contribuições. Abra a página da arrecadação para ver "
                    "o que falta e continuar o cadastro na Stripe."])


# ───────── quem pode
def _church(db, slug):
    return fund_sign._church_or_404(db, slug)


def _visible_or_404(db, user):
    if not fund_sign.module_visible(db, user):
        abort(404)


def _can_view(db, g, user):
    """Responsável, dono do site e quem tem arrecadação ou tesouraria na equipe."""
    if g["owner_id"] == user["id"] or _is_owner(user):
        return True
    return bool({"arrecadacao", "tesouraria"} & staff.perms(db, g["id"], user))


def church_age_ok(db, g, pol=None):
    """(pode pedir, a partir de quando). A página precisa existir há pelo menos church_min_age_days."""
    pol = pol or fundraising.policy(db)
    since = int(g["created"] or 0) + pol["church_min_age_days"] * 86400
    return _now() >= since, since


def stripe_allowed(acc, pol):
    """Quando o responsável pode cadastrar a conta na Stripe: liberado; no modo aberto, também com o pedido em análise."""
    if not acc:
        return False
    return acc["status"] == "aprovada" or (acc["status"] == "pendente" and pol["mode"] == "aberto")


# ───────── a lista "Antes de começar"
def steps(db, g, user, pol=None):
    """Os itens que a igreja precisa ter, com quem resolve cada um. Cada item: key, title, ok, detail, who, action."""
    pol = pol or fundraising.policy(db)
    is_resp = g["owner_id"] == user["id"]
    owner = _owner(db, g["id"])
    resp_name = first_name(owner["owner_name"] if owner else "") or "o responsável"
    acc = account(db, g["id"])
    signed_ok, adh = adhesion_ok(db, g["id"])
    out = []

    # 1. termo de adesão
    item = {"key": "adesao", "title": "Termo de adesão assinado", "ok": signed_ok, "who": "responsavel"}
    if adh["current"] is None:
        item.update(detail="A Bíblia de Bolso ainda não publicou o termo de adesão.", who="site")
    elif signed_ok:
        s = adh["signed"]
        item["detail"] = f"Por {s['full_name']}, {s['role_title'].lower()}, em {fund_sign.when(s['signed_at'], '%d/%m/%Y')}."
        item["link"] = (url_for("fund_sign.receipt", sid=s["id"]), "Ver o comprovante") if is_resp or _is_owner(user) else None
    else:
        item["detail"] = (f"A Bíblia de Bolso publicou a versão {adh['current']['number']}, que pede nova assinatura."
                          if adh["signed"] else "O responsável pela página assina em nome da igreja.")
        item["action"] = (url_for("fund_sign.adhesion", slug=g["slug"]), "Ler e assinar o termo") if is_resp else None
    out.append(item)

    # 2. pedido de liberação
    age_ok, since = church_age_ok(db, g, pol)
    item = {"key": "pedido", "title": "Pedido de liberação com razão social e CNPJ", "ok": bool(acc), "who": "responsavel"}
    if acc:
        item["detail"] = f"{acc['legal_name']}, CNPJ {acc['cnpj_text']}. Enviado em {fund_sign.when(acc['requested'], '%d/%m/%Y')}."
        if is_resp and acc["status"] in ("pendente", "recusada"):
            item["link"] = (url_for("fund_connect.release", slug=g["slug"]), "Corrigir os dados")
    elif not age_ok:
        item.update(detail=f"A página precisa existir há pelo menos {pol['church_min_age_days']} dias. Você pode pedir a partir de "
                           f"{datetime.fromtimestamp(since, BRT).strftime('%d/%m/%Y')}.", blocked=True)
    elif not signed_ok:
        item.update(detail="Depois do termo de adesão.", blocked=True)
    else:
        item["detail"] = "Razão social e CNPJ, como estão no cartão do CNPJ, e quem responde pela arrecadação."
        item["action"] = (url_for("fund_connect.release", slug=g["slug"]), "Pedir a liberação") if is_resp else None
    out.append(item)

    # 3. análise da Bíblia de Bolso
    item = {"key": "analise", "title": "Igreja liberada pela Bíblia de Bolso", "ok": bool(acc and acc["status"] == "aprovada"), "who": "site"}
    if not acc:
        item["detail"] = "Depois do pedido."
        item["blocked"] = True
    elif acc["status"] == "pendente":
        item["detail"] = f"Em análise desde {fund_sign.when(acc['requested'], '%d/%m/%Y')}. O responsável recebe a resposta por e-mail."
    elif acc["status"] == "aprovada":
        item["detail"] = f"Desde {fund_sign.when(acc['decided'], '%d/%m/%Y')}." if acc["decided"] else "Liberada."
    elif acc["status"] == "recusada":
        item.update(detail=f"Recusado em {fund_sign.when(acc['decided'], '%d/%m/%Y')}: {acc['reason']}", bad=True, who="responsavel")
        item["action"] = (url_for("fund_connect.release", slug=g["slug"]), "Corrigir e pedir de novo") if is_resp else None
    else:
        item.update(detail=f"Suspensa em {fund_sign.when(acc['decided'], '%d/%m/%Y')}: {acc['reason']} As contribuições não chegam "
                           "enquanto durar a suspensão.", bad=True)
    out.append(item)

    # 4. conta na Stripe
    mode = charge_mode(acc)
    row = shown_row(db, g["id"])
    state = stripe_state(row, mode)
    item = {"key": "stripe", "title": "Conta de recebimento na Stripe", "ok": state["key"] == "pronta", "who": "responsavel", "state": state}
    if state["key"] == "pronta":
        item["detail"] = "Sem pendências." if state.get("payouts") else "Pronta para receber. Os saques para o banco ainda não foram liberados pela Stripe."
        if state.get("simulated"):
            item["detail"] = "Conta simulada da homologação. Nada é cobrado."
    elif not stripe_allowed(acc, pol):
        item.update(detail="Depois da liberação." if not acc or acc["status"] in ("pendente", "recusada") else "Parada enquanto a igreja estiver suspensa.",
                    blocked=True)
    else:
        n = len(state["missing"])
        if n:
            item["detail"] = f"A Stripe pede {n} dado{'s' if n > 1 else ''} da igreja. A lista está logo abaixo."
            item["link"] = ("#stripe", "Ver o que falta")
        else:
            item["detail"] = state.get("text") or ("Documentos e conta bancária vão direto para a Stripe. Eles não passam pela Bíblia de Bolso."
                                                   if state["key"] == "sem_conta" else "")
        if state["key"] in ("pendente", "desconectada") or state.get("past_due"):
            item["bad"] = True
        label = {"sem_conta": "Cadastrar na Stripe", "desconectada": "Cadastrar a conta de novo"}.get(state["key"], "Continuar na Stripe")
        item["post"] = (url_for("fund_connect.church_stripe", slug=g["slug"]), label) if is_resp and state["key"] != "conferindo" else None
    out.append(item)

    for it in out:
        it["who_text"] = {"site": "Quem resolve: a Bíblia de Bolso", "responsavel": f"Quem resolve: {'você' if is_resp else resp_name}, responsável pela página"}[it["who"]]
    return out


# ───────── telas da igreja
@bp.get("/comunidade/g/<slug>/arrecadacao")
@login_required
def church_home(slug):
    """Arrecadação da igreja: o que falta antes de abrir campanhas e quem resolve cada coisa."""
    db = get_db()
    user = current_user()
    _visible_or_404(db, user)
    g, c = _church(db, slug)
    if not _can_view(db, g, user):
        abort(404)
    pol = fundraising.policy(db)
    items = steps(db, g, user, pol)
    acc = account(db, g["id"])
    owner = _owner(db, g["id"])
    return fund_sign._no_store(render_template(
        "fund_church.html", grp=g, c=c, items=items, acc=acc, pol=pol, is_resp=g["owner_id"] == user["id"],
        admin_view=_is_owner(user) and g["owner_id"] != user["id"], module_open=fundraising.is_open(db),
        resp_name=first_name(owner["owner_name"] if owner else "") or "o responsável",
        done=sum(1 for i in items if i["ok"]), mode_text=MODES[charge_mode(acc)], can_remind=_can_remind(db, g, user),
        stripe=items[-1]["state"], when=fund_sign.when, payout_failed=_payout_failed(db, g["id"]), money=fundraising.money,
        **_campaigns_ctx(db, g, user)))


def _payout_failed(db, group_id):
    import fund_recon
    return fund_recon.failed_payout(db, group_id)


def _campaigns_ctx(db, g, user):
    """Rascunhos e campanhas da igreja, para a equipe que cria (etapa 5)."""
    import fund_campaigns as fcamp
    if not fcamp.can_edit(db, g, user):
        return {"campaigns": None, "draft_block": ""}
    import fund_states
    for camp in fcamp.church_campaigns(db, g["id"]):     # conferência na hora do acesso: abre a agendada cuja hora chegou
        if camp["status"] == "agendada":
            fund_states.refresh(db, camp["id"])
    rows = []
    treasurer = staff.can(db, g["id"], user, "tesouraria")
    for camp in fcamp.church_campaigns(db, g["id"]):
        cover = db.execute("SELECT id FROM fund_photos WHERE campaign_id=? AND role='capa'", (camp["id"],)).fetchone()
        save = fcamp.last_save(db, camp["id"])
        rows.append(dict(camp, cover=url_for("fund_campaigns.photo", cid=camp["id"], pid=cover["id"]) + "?v=mini" if cover else None,
                         saved=fcamp.saved_text(save, user), steps_n=len(camp["done"] - {0}),
                         treasury=treasurer and camp["status"] in ("aberta", "pausada", "encerrada", "concluida", "suspensa")))
    return {"campaigns": rows, "draft_block": fcamp.new_draft_block(db, g)}


def _can_remind(db, g, user):
    """Quem é da equipe com arrecadação ou tesouraria (não o responsável nem o dono do site) lembra o responsável por e-mail,
    uma vez por dia por igreja."""
    if g["owner_id"] == user["id"] or _is_owner(user) or not {"arrecadacao", "tesouraria"} & staff.perms(db, g["id"], user):
        return False
    last = db.execute("SELECT max(created) AS t FROM fund_audit WHERE group_id=? AND action='lembrete'", (g["id"],)).fetchone()["t"]
    return not last or _now() - last >= REMIND_EVERY


@bp.post("/comunidade/g/<slug>/arrecadacao/avisar")
@login_required
def church_remind(slug):
    db = get_db()
    user = current_user()
    _visible_or_404(db, user)
    g, _ = _church(db, slug)
    if not _can_view(db, g, user) or g["owner_id"] == user["id"] or _is_owner(user):
        abort(404)
    back = url_for("fund_connect.church_home", slug=slug)
    volta = request.form.get("volta", "")
    if re.fullmatch(r"/campanhas/\d+/criar/\d", volta):        # o botão "Avisar" do assistente volta para a etapa
        back = volta
    if not _can_remind(db, g, user):
        flash("O responsável já foi lembrado nas últimas 24 horas.")
        return redirect(back, code=303)
    missing = [i["title"].lower() for i in steps(db, g, user) if not i["ok"] and i["who"] == "responsavel" and not i.get("blocked")]
    if not missing:
        flash("Não há nada esperando o responsável agora.")
        return redirect(back, code=303)
    with db:
        fundraising.audit(db, user, "lembrete", {"missing": missing}, group_id=g["id"])
        staff.log(db, g["id"], user, "arrecadacao_lembrete")
    sent = mail_owner(db, g["id"], "Falta você na arrecadação da igreja",
                      [f"{first_name(user['name']) or 'Alguém da equipe'} pediu para você resolver o que falta na arrecadação "
                       f"{fund_sign.of_church(g['name'])}: " + "; ".join(missing) + "."])
    flash("Avisamos o responsável por e-mail." if sent else "Não conseguimos mandar o e-mail agora. Fale com o responsável pela página.")
    return redirect(back, code=303)


def _release_form(acc, user):
    if acc:
        return {"legal_name": acc["legal_name"], "cnpj": acc["cnpj_text"], "contact_name": acc["contact_name"],
                "contact_email": acc["contact_email"], "note": acc["note"], "declaro": False}
    return {"legal_name": "", "cnpj": "", "contact_name": user["name"] or "", "contact_email": user["email"] or "", "note": "", "declaro": False}


def check_release(form):
    """(valores limpos, {campo: erro})."""
    from social import _text
    data = {"legal_name": " ".join(_text(form.get("legal_name"), LEGAL_MAX).split()), "cnpj": (form.get("cnpj") or "").strip()[:24],
            "contact_name": " ".join(_text(form.get("contact_name"), CONTACT_MAX).split()),
            "contact_email": (form.get("contact_email") or "").strip()[:160], "note": _text(form.get("note"), NOTE_MAX),
            "declaro": form.get("declaro") == "1"}
    errors = {}
    if len(data["legal_name"]) < LEGAL_MIN:
        errors["legal_name"] = "Informe a razão social, como está no cartão do CNPJ."
    cnpj = clean_cnpj(data["cnpj"])
    if not data["cnpj"]:
        errors["cnpj"] = "Informe o CNPJ da igreja."
    elif not cnpj:
        errors["cnpj"] = "Confira o CNPJ. Os dígitos finais não batem com os outros números."
    if len(data["contact_name"]) < 3:
        errors["contact_name"] = "Informe o nome completo de quem responde pela arrecadação."
    if not fund_sign.email_ok(data["contact_email"]):
        errors["contact_email"] = "Informe um e-mail válido, como nome@exemplo.com."
    if not data["declaro"]:
        errors["declaro"] = "Marque esta caixa para enviar o pedido."
    data["cnpj_clean"] = cnpj
    return data, errors


@bp.route("/comunidade/g/<slug>/arrecadacao/liberar", methods=["GET", "POST"])
@login_required
def release(slug):
    """Pedido de liberação: só o responsável pela página, depois do termo de adesão."""
    db = get_db()
    user = current_user()
    _visible_or_404(db, user)
    g, c = _church(db, slug)
    if g["owner_id"] != user["id"]:
        abort(404 if not _can_view(db, g, user) else 403)
    pol = fundraising.policy(db)
    acc = account(db, g["id"])
    signed_ok, adh = adhesion_ok(db, g["id"])
    age_ok, since = church_age_ok(db, g, pol)
    locked = bool(acc and acc["status"] in ("aprovada", "suspensa"))
    ctx = dict(grp=g, c=c, acc=acc, pol=pol, signed_ok=signed_ok, adh=adh, age_ok=age_ok, since=since, locked=locked, errors={},
               when=fund_sign.when, since_text=datetime.fromtimestamp(since, BRT).strftime("%d/%m/%Y"))
    if request.method == "GET":
        return fund_sign._no_store(render_template("fund_release.html", form=_release_form(acc, user), **ctx))
    if locked:
        abort(409)                       # liberado ou suspenso: CNPJ e razão social só mudam pelo dono do site
    if not signed_ok or not age_ok:
        abort(409)
    data, errors = check_release(request.form)
    if errors:
        return fund_sign._no_store((render_template("fund_release.html", form=data, **dict(ctx, errors=errors)), 422))
    now = _now()
    with db:
        if not db.in_transaction:
            db.execute("BEGIN IMMEDIATE")
        changed = db.execute("""INSERT INTO fund_accounts(group_id,legal_name,cnpj,contact_name,contact_email,note,status,adhesion_signature_id,
                                    requested_by,requested,first_requested,updated) VALUES(?,?,?,?,?,?,'pendente',?,?,?,?,?)
                                ON CONFLICT(group_id) DO UPDATE SET legal_name=excluded.legal_name, cnpj=excluded.cnpj,
                                    contact_name=excluded.contact_name, contact_email=excluded.contact_email, note=excluded.note,
                                    status='pendente', reason='', adhesion_signature_id=excluded.adhesion_signature_id,
                                    requested_by=excluded.requested_by, requested=max(excluded.requested, fund_accounts.requested+1),
                                    decided=NULL, decided_by=NULL, updated=excluded.updated
                                WHERE fund_accounts.status IN ('pendente','recusada')""",
                             (g["id"], data["legal_name"], data["cnpj_clean"], data["contact_name"], data["contact_email"], data["note"],
                              adh["signed"]["id"], user["id"], now, now, now)).rowcount
        if not changed:
            abort(409)
        fundraising.audit(db, user, "liberacao_pedido", {"cnpj": data["cnpj_clean"], "legal_name": data["legal_name"],
                                                         "again": bool(acc)}, group_id=g["id"])
        staff.log(db, g["id"], user, "arrecadacao_pedido")
    flash("Pedido enviado. A resposta da Bíblia de Bolso chega por e-mail e aparece nesta página.")
    return redirect(url_for("fund_connect.church_home", slug=slug), code=303)


# ───────── cadastro na Stripe
def _stripe_configured():
    return bool(billing._config("STRIPE_SECRET_KEY") and billing._origin())


def _new_account(db, g, acc, user):
    """Cria a conta conectada do ambiente atual (ou devolve a que já existe). A chave de idempotência é por igreja, ambiente
    e geração (uma conta desautorizada abre a geração seguinte): dois cliques ao mesmo tempo dão a mesma conta."""
    mode = live()
    row = stripe_row(db, g["id"], mode)
    if row:
        return row
    gen = db.execute("SELECT count(*) FROM fund_stripe_accounts WHERE group_id=? AND livemode=?", (g["id"], mode)).fetchone()[0]
    page = billing._origin() + url_for("social.group", slug=g["slug"])
    fields = {"country": "BR", "email": acc["contact_email"], "default_currency": "brl", **CONTROLLER,
              "capabilities[card_payments][requested]": "true", "capabilities[transfers][requested]": "true",
              "business_type": "company", "company[name]": acc["legal_name"][:100], "company[tax_id]": acc["cnpj"],
              "business_profile[name]": g["name"][:100], "business_profile[mcc]": MCC_RELIGIOUS, "business_profile[url]": page,
              "metadata[church]": str(g["id"]), "metadata[site]": "bibliadebolso"}
    remote = billing._stripe("accounts", fields, idem=f"fund-account-{mode}-{g['id']}-{gen}")
    number = remote.get("id") or ""
    if not ACCT_RE.match(number):
        raise billing.StripeUnavailable
    try:
        with db:
            db.execute("INSERT INTO fund_stripe_accounts(id,group_id,livemode,created,created_by) VALUES(?,?,?,?,?)",
                       (number, g["id"], mode, _now(), user["id"]))
            fundraising.audit(db, user, "stripe_conta_criada", {"account": number, "livemode": mode}, group_id=g["id"])
            staff.log(db, g["id"], user, "arrecadacao_stripe")
    except sqlite3.IntegrityError:          # outro clique gravou a mesma conta (mesma chave de idempotência) no mesmo instante
        pass
    try:
        billing._stripe(f"accounts/{number}/capabilities/pix_payments", {"requested": "true"})
    except billing.StripeUnavailable:       # sem Pix a igreja ainda recebe por cartão [Stripe: Pix em conta conectada]
        current_app.logger.warning("A Stripe não liberou o Pix para a conta de uma igreja.")
    return stripe_row(db, g["id"], mode)


def _simulated_account(db, g, user):
    row = stripe_row(db, g["id"], 0)
    if row:
        return row
    number = "acct_sim" + secrets.token_hex(8)
    with db:
        db.execute("""INSERT INTO fund_stripe_accounts(id,group_id,livemode,simulated,charges_enabled,payouts_enabled,details_submitted,
                      capabilities_json,state_at,checked,created,created_by) VALUES(?,?,0,1,1,1,1,?,?,?,?,?)""",
                   (number, g["id"], json.dumps({"card_payments": "active", "pix_payments": "active", "transfers": "active"}),
                    _now(), _now(), _now(), user["id"]))
        fundraising.audit(db, user, "stripe_conta_simulada", {"account": number}, group_id=g["id"])
    return stripe_row(db, g["id"], 0)


def _link(row, g):
    origin = billing._origin()
    back = origin + url_for("fund_connect.stripe_return", slug=g["slug"])
    again = origin + url_for("fund_connect.stripe_refresh", slug=g["slug"])
    link = billing._stripe("account_links", {"account": row["id"], "type": "account_onboarding", "refresh_url": again, "return_url": back})
    url = link.get("url") or ""
    if not url.startswith("https://"):
        raise billing.StripeUnavailable
    return url


def _stripe_guard(db, slug, user):
    _visible_or_404(db, user)
    g, _ = _church(db, slug)
    if g["owner_id"] != user["id"]:
        abort(404 if not _can_view(db, g, user) else 403)
    acc = account(db, g["id"])
    if not stripe_allowed(acc, fundraising.policy(db)) or not adhesion_ok(db, g["id"])[0]:
        abort(409)
    return g, acc


@bp.post("/comunidade/g/<slug>/arrecadacao/stripe")
@login_required
def church_stripe(slug):
    """Cria a conta conectada (uma por igreja e ambiente) e abre o cadastro na própria Stripe. Documentos e banco não passam por aqui."""
    db = get_db()
    user = current_user()
    g, acc = _stripe_guard(db, slug, user)
    back = url_for("fund_connect.church_home", slug=slug)
    if simulated():
        _simulated_account(db, g, user)
        flash("Conta simulada criada para a homologação. Nada é cobrado.")
        return redirect(back + "#stripe", code=303)
    if not _stripe_configured():
        flash("O cadastro na Stripe não está disponível agora. Tente mais tarde.")
        return redirect(back + "#stripe", code=303)
    try:
        row = _new_account(db, g, acc, user)
        url = _link(row, g)
    except billing.StripeUnavailable:
        flash("A Stripe não respondeu. Nada foi alterado. Tente de novo em instantes.")
        return redirect(back + "#stripe", code=303)
    return redirect(url, code=303)


@bp.get("/comunidade/g/<slug>/arrecadacao/stripe/renovar")
@login_required
def stripe_refresh(slug):
    """A Stripe manda para cá quando o link de cadastro venceu: abre um link novo para a mesma conta."""
    db = get_db()
    user = current_user()
    g, _ = _stripe_guard(db, slug, user)
    back = url_for("fund_connect.church_home", slug=slug) + "#stripe"
    row = stripe_row(db, g["id"])
    if row is None or row["simulated"] or not _stripe_configured():
        return redirect(back, code=303)
    try:
        return redirect(_link(row, g), code=303)
    except billing.StripeUnavailable:
        flash("A Stripe não respondeu. Tente de novo em instantes.")
        return redirect(back, code=303)


@bp.get("/comunidade/g/<slug>/arrecadacao/stripe/volta")
@login_required
def stripe_return(slug):
    """Volta do cadastro na Stripe: lê o estado da conta na hora (o webhook pode atrasar) e mostra o que falta."""
    db = get_db()
    user = current_user()
    _visible_or_404(db, user)
    g, _ = _church(db, slug)
    if not _can_view(db, g, user):
        abort(404)
    row, _ = sync(db, stripe_row(db, g["id"]))
    acc = account(db, g["id"])
    state = stripe_state(row, charge_mode(acc))
    flash({"pronta": "A conta na Stripe está pronta para receber.", "conferindo": "Dados enviados. A Stripe está conferindo o cadastro."}
          .get(state["key"], "Você voltou da Stripe. Veja abaixo o que ainda falta."))
    return redirect(url_for("fund_connect.church_home", slug=slug) + "#stripe", code=303)


# ───────── webhook Connect
def webhook_secrets():
    """Um ou mais segredos (durante a troca de segredo na Stripe, os dois valem), separados por vírgula ou espaço."""
    return [s for s in re.split(r"[\s,;]+", billing._config("STRIPE_CONNECT_WEBHOOK_SECRET") or "") if s]


def _signed_event():
    """Confere a assinatura dos bytes originais antes de ler o JSON. Aceita qualquer v1 com qualquer segredo configurado."""
    keys = webhook_secrets()
    if not keys:
        abort(503)
    raw = request.get_data()
    parts = [item.strip().split("=", 1) for item in request.headers.get("Stripe-Signature", "").split(",")]
    stamps = [p[1] for p in parts if len(p) == 2 and p[0] == "t"]
    sigs = [p[1] for p in parts if len(p) == 2 and p[0] == "v1" and re.fullmatch("[0-9a-f]{64}", p[1])]
    if len(stamps) != 1 or not re.fullmatch(r"[0-9]{1,12}", stamps[0]) or abs(time.time() - int(stamps[0])) > WEBHOOK_TOLERANCE:
        abort(400)
    signed = stamps[0].encode() + b"." + raw
    digests = [hmac.new(k.encode(), signed, hashlib.sha256).hexdigest() for k in keys]
    if not any(hmac.compare_digest(s, d) for s in sigs for d in digests):
        abort(400)
    try:
        event = json.loads(raw)
        obj = event["data"]["object"]
        ok = (isinstance(obj, dict) and isinstance(event["id"], str) and EVENT_RE.match(event["id"]) and isinstance(event["type"], str)
              and isinstance(event["created"], int) and isinstance(event.get("account"), str) and ACCT_RE.match(event["account"]))
    except (KeyError, TypeError, ValueError, UnicodeError):
        abort(400)
    if not ok or event.get("livemode") is not billing._live_mode():
        abort(400)              # evento sem conta, malformado ou de outro ambiente (teste em produção, produção em teste)
    return event


def _apply_event(db, event, row, prepared=None):
    """Dentro da transação. Devolve (nota, mudança para avisar)."""
    kind, obj, stamp = event["type"], event["data"]["object"], event["created"]
    import fund_give
    import fund_refunds
    if kind in fund_give.CHECKOUT_EVENTS:      # contribuição (etapa 8): vale mesmo com a conta aposentada, o pagamento já aconteceu
        return fund_give.on_connect_event(db, event), ("recibo", None)
    if kind in fund_refunds.EVENTS:            # reembolso e contestação (etapa 9): idem
        return fund_refunds.on_connect_event(db, event, prepared), ("reembolso", None)
    import fund_recon
    if kind in fund_recon.PAYOUT_EVENTS:       # saque para o banco da igreja (etapa 15): idem, o saque da conta aposentada conta
        return fund_recon.on_payout_event(db, event, row), ("saque", None)
    if row["retired"]:
        return "conta aposentada", None
    if kind == "account.updated":
        if obj.get("id") != row["id"]:
            return "objeto de outra conta", None
        change = apply_account(db, row, obj, stamp)
        return ("aplicado" if change else "mais antigo que o estado guardado"), change
    if kind == "capability.updated":
        if obj.get("account") != row["id"]:
            return "objeto de outra conta", None
        return ("aplicado" if apply_capability(db, row, obj, stamp) else "mais antigo que o estado guardado"), None
    if kind == "account.application.deauthorized":
        db.execute("UPDATE fund_stripe_accounts SET retired=?, retired_reason='desautorizada', charges_enabled=0, payouts_enabled=0 WHERE id=?",
                   (_now(), row["id"]))
        fundraising.audit(db, None, "stripe_desautorizada", {"account": row["id"], "event": event["id"]}, group_id=row["group_id"])
        return "conta desautorizada", ("deauthorized", None)
    return "sem efeito nesta etapa", None


@bp.post("/stripe/connect/webhook")
def webhook():
    """Eventos das contas conectadas. 2xx só depois de gravar (ou de reconhecer um evento repetido)."""
    event = _signed_event()
    db = get_db()
    acct = event["account"]
    try:
        if db.execute("SELECT 1 FROM fund_events WHERE id=?", (event["id"],)).fetchone():
            return "", 204
        row = _stripe_view(db.execute("SELECT * FROM fund_stripe_accounts WHERE id=?", (acct,)).fetchone())
        if row is None or row["livemode"] != int(event["livemode"]) or row["simulated"]:
            current_app.logger.warning("Webhook Connect recusado: conta desconhecida ou de outro ambiente (%s).", event["type"])
            return "", 400
        import fund_refunds
        # Reembolso feito no painel da Stripe e aviso que chega antes da confirmação: consultas à Stripe antes do bloqueio.
        prepared = fund_refunds.prepare(db, event, account=acct) if event["type"] in fund_refunds.EVENTS else None
        db.execute("BEGIN IMMEDIATE")
        change = None
        if not db.execute("SELECT 1 FROM fund_events WHERE id=?", (event["id"],)).fetchone():
            row = _stripe_view(db.execute("SELECT * FROM fund_stripe_accounts WHERE id=?", (acct,)).fetchone())
            note, change = _apply_event(db, event, row, prepared)
            db.execute("INSERT INTO fund_events(id,account,type,livemode,created,received,processed,note) VALUES(?,?,?,?,?,?,?,?)",
                       (event["id"], acct, event["type"][:80], int(event["livemode"]), event["created"], _now(), _now(), note))
        db.commit()
    except billing.StripeUnavailable:      # a Stripe não respondeu, ou o pagamento ainda não foi visto: ela manda de novo
        db.rollback()
        return "", 503
    except Exception:
        db.rollback()
        raise
    if change and change[0] == "reembolso":
        import fund_refunds
        try:
            fund_refunds.flush(db)
        except Exception:          # e-mail nunca faz a Stripe repetir o evento
            current_app.logger.warning("Falha ao enviar os avisos de reembolso e contestação.")
        change = None
    if change and change[0] == "saque":
        import fund_refunds
        fund_refunds._send_soon(db)        # e-mail do saque com falha; o que não sair, sai pelo agendador
        change = None
    if change and change[0] == "deauthorized":
        _moderation_sweep(db, row["group_id"])
        mail_owner(db, row["group_id"], "A conta da igreja na Stripe foi desconectada da Bíblia de Bolso",
                   ["A autorização da Bíblia de Bolso na conta da igreja na Stripe foi retirada. As contribuições não chegam a essa conta. "
                    "Se não foi a igreja que fez isso, abra a página da arrecadação e cadastre a conta de novo."])
    elif change and change[0] == "recibo":
        import fund_give
        try:
            fund_give.flush_receipts(db)
        except Exception:          # e-mail nunca faz a Stripe repetir o evento
            current_app.logger.warning("Falha ao enviar os recibos das contribuições.")
    elif change:
        _after_change(db, row["group_id"], change)
    return "", 204


# ───────── /ademir/arrecadacao/igrejas
FILTERS = (("pendente", "Pedidos"), ("aprovada", "Liberadas"), ("suspensa", "Suspensas"), ("recusada", "Recusadas"), ("todas", "Todas"))
AUDIT_TEXT = {"liberacao_pedido": "Pedido enviado", "liberacao_aprovada": "Liberada", "liberacao_recusada": "Recusada",
              "liberacao_suspensa": "Suspensa", "liberacao_reativada": "Reativada", "cobranca_modo": "Modo de cobrança trocado",
              "stripe_conta_criada": "Conta criada na Stripe", "stripe_conta_simulada": "Conta simulada criada",
              "stripe_desautorizada": "Autorização retirada na Stripe", "lembrete": "Equipe lembrou o responsável",
              "assinatura": "Termo assinado", "stripe_conferida": "Conferida na Stripe"}


def pending_count(db):
    return db.execute("SELECT count(*) FROM fund_accounts WHERE status='pendente'").fetchone()[0]


def _queue(db, status):
    where = "" if status == "todas" else "WHERE a.status=?"
    args = () if status == "todas" else (status,)
    rows = db.execute(f"""SELECT a.*, g.slug, g.name AS church, g.created AS page_created, g.owner_id, cp.city, cp.uf, cp.status AS church_status,
                              COALESCE(NULLIF(pr.display_name,''), u.name) AS requester,
                              (SELECT count(*) FROM church_members m WHERE m.group_id=a.group_id AND m.status='ativo') AS members,
                              (SELECT count(*) FROM church_services s WHERE s.group_id=a.group_id) AS services,
                              (SELECT count(*) FROM staff_members sm WHERE sm.group_id=a.group_id AND sm.status='ativo') AS team,
                              (SELECT group_concat(COALESCE(og.name, 'página apagada ' || o.group_id), '; ') FROM fund_accounts o LEFT JOIN groups og ON og.id=o.group_id
                               WHERE o.cnpj=a.cnpj AND o.group_id!=a.group_id) AS same_cnpj
                          FROM fund_accounts a LEFT JOIN groups g ON g.id=a.group_id LEFT JOIN church_profiles cp ON cp.group_id=a.group_id
                          LEFT JOIN users u ON u.id=a.requested_by LEFT JOIN user_profiles pr ON pr.user_id=a.requested_by
                          {where} ORDER BY a.status='pendente' DESC, a.requested {'ASC' if status == 'pendente' else 'DESC'} LIMIT 200""", args).fetchall()
    out = []
    for r in rows:
        item = dict(r, label=STATUS[r["status"]], cnpj_text=show_cnpj(r["cnpj"]))
        item["page_days"] = max(0, (_now() - (r["page_created"] or _now())) // 86400)
        status = fund_sign.adhesion_status(db, r["group_id"])
        item["adhesion"] = status
        item["adhesion_ok"] = bool(status["signed"] and not status["needs"])
        item["stripe"] = []
        for s in stripe_rows(db, r["group_id"]):
            item["stripe"].append(dict(s, state=stripe_state(s, r["charge_mode"]), env="produção" if s["livemode"] else "teste"))
        item["history"] = [dict(h, text=AUDIT_TEXT.get(h["action"], h["action"]), detail=json.loads(h["detail_json"] or "{}"))
                           for h in db.execute("""SELECT f.action, f.created, f.detail_json, COALESCE(NULLIF(pr.display_name,''), u.name) AS who
                                                  FROM fund_audit f LEFT JOIN users u ON u.id=f.actor_id LEFT JOIN user_profiles pr ON pr.user_id=f.actor_id
                                                  WHERE f.group_id=? ORDER BY f.id DESC LIMIT 8""", (r["group_id"],))]
        out.append(item)
    return out


def _counts(db):
    found = {r["status"]: r["n"] for r in db.execute("SELECT status, count(*) AS n FROM fund_accounts GROUP BY status")}
    found["todas"] = sum(found.values())
    return found


@bp.route("/ademir/arrecadacao/igrejas", methods=["GET", "POST"])
@admin_required
def admin_churches():
    db = get_db()
    user = current_user()
    status = request.values.get("ver") if request.values.get("ver") in dict(FILTERS) else "pendente"
    here = url_for("fund_connect.admin_churches", ver=status)
    if request.method == "POST":
        gid = request.form.get("group", type=int)
        anchor = f"#igreja-{gid}"
        message, _ = _decide(db, user, gid, request.form)
        flash(message)
        return redirect(here + anchor, code=303)
    rows = _queue(db, status)
    return render_template("admin_fund_churches.html", rows=rows, status=status, filters=FILTERS, counts=_counts(db), modes=MODES,
                           subnav=fundraising.subnav("igrejas"), when=fund_sign.when, money=fundraising.money, live=live(),
                           connect_ready=bool(webhook_secrets()), pol=fundraising.policy(db),
                           cpf_masked=fund_sign.cpf_masked, fmt_day=lambda t: datetime.fromtimestamp(t, BRT).strftime("%d/%m/%Y") if t else "—")


DECISIONS = {   # ação: (situação nova, situações de onde pode sair, motivo obrigatório)
    "aprovar": ("aprovada", ("pendente",), False),
    "recusar": ("recusada", ("pendente",), True),
    "suspender": ("suspensa", ("aprovada",), True),
    "reativar": ("aprovada", ("suspensa",), False),
}
DECIDED_TEXT = {"aprovar": "Igreja liberada para arrecadar.", "recusar": "Pedido recusado. A igreja lê o motivo.",
                "suspender": "Igreja suspensa. Nenhuma contribuição chega a ela enquanto durar a suspensão.",
                "reativar": "Igreja reativada."}


def _decide(db, user, gid, form):
    """(mensagem, mudou). Toda decisão vai para fund_audit, com o motivo."""
    action = form.get("acao", "")
    from social import _text
    reason = " ".join(_text(form.get("reason"), 400).split())
    acc = account(db, gid) if gid else None
    if not acc:
        return "Pedido não encontrado.", False
    if action == "conferir":
        row = stripe_row(db, gid)
        if row is None or row["simulated"]:
            return "Nenhuma conta da Stripe para conferir neste ambiente.", False
        row, ok = sync(db, row)
        if not ok:
            return "A Stripe não respondeu. Nada mudou.", False
        with db:
            fundraising.audit(db, user, "stripe_conferida", {"account": row["id"]}, group_id=gid)
        return "Estado da conta conferido na Stripe.", True
    if action == "modo":
        mode = form.get("charge_mode")
        if mode not in MODES:
            return "Escolha um modo de cobrança.", False
        if mode == acc["charge_mode"]:
            return "O modo de cobrança já era esse.", False
        with db:
            db.execute("UPDATE fund_accounts SET charge_mode=?, updated=? WHERE group_id=?", (mode, _now(), gid))
            fundraising.audit(db, user, "cobranca_modo", {"from": acc["charge_mode"], "to": mode}, group_id=gid)
        return f"Modo de cobrança: {MODES[mode].lower()}. Vale para as campanhas criadas daqui em diante.", True
    if action not in DECISIONS:
        abort(400)
    new, olds, needs_reason = DECISIONS[action]
    if needs_reason and len(reason) < REASON_MIN:
        return f"Escreva o motivo com pelo menos {REASON_MIN} letras. A igreja lê.", False
    seen = form.get("visto", type=int)
    if action == "aprovar" and seen != acc["requested"]:
        return "A igreja mudou o pedido enquanto você analisava. Confira os dados de novo.", False
    if action == "aprovar" and not adhesion_ok(db, gid)[0]:
        return "A igreja precisa assinar o termo de adesão em vigor antes de ser liberada.", False
    # A aprovação só vale para o pedido que o dono viu: se a igreja reenviou depois da leitura, o UPDATE não pega nada.
    same = " AND requested=?" if action == "aprovar" else ""
    with db:
        changed = db.execute(f"""UPDATE fund_accounts SET status=?, reason=?, decided=?, decided_by=?, updated=?
                                 WHERE group_id=? AND status IN ({','.join('?' * len(olds))}){same}""",
                             (new, reason if new in ("recusada", "suspensa") else "", _now(), user["id"], _now(), gid, *olds,
                              *((seen,) if same else ()))).rowcount
        if changed:
            fundraising.audit(db, user, "liberacao_" + {"aprovar": "aprovada", "recusar": "recusada", "suspender": "suspensa",
                                                        "reativar": "reativada"}[action],
                              {"reason": reason, "from": acc["status"], "requested": acc["requested"]}, group_id=gid)
            if action in ("aprovar", "recusar"):          # o sino do responsável, ao lado do e-mail (etapa 10)
                import fund_notices
                fund_notices.church_bell(db, gid, "arrecadacao_liberada" if action == "aprovar" else "arrecadacao_recusada")
    if not changed:
        now_acc = account(db, gid)
        if action == "aprovar" and now_acc and now_acc["requested"] != seen:
            return "A igreja mudou o pedido enquanto você analisava. Confira os dados de novo.", False
        return "Este pedido já tinha mudado de situação. Confira de novo.", False
    if action in ("suspender", "reativar"):        # etapa 16: as campanhas da igreja vão junto (e voltam junto)
        import fund_moderation
        if action == "suspender":
            fund_moderation.church_suspended(db, gid, user, reason)
        else:
            fund_moderation.church_reactivated(db, gid, user)
    if action == "suspender":       # etapa 8: as sessões de pagamento abertas da igreja expiram na Stripe
        import fund_give
        fund_give.expire_open(db, group_id=gid)
    _decision_mail(db, gid, action, reason)
    return DECIDED_TEXT[action], True


def _decision_mail(db, gid, action, reason):
    texts = {
        "aprovar": ("A igreja foi liberada para arrecadar", ["A Bíblia de Bolso liberou a igreja para arrecadar. Falta cadastrar a conta "
                    "de recebimento na Stripe, se ainda não cadastrou."]),
        "recusar": ("O pedido de liberação não foi aprovado", [f"A Bíblia de Bolso não aprovou o pedido de liberação. Motivo: {reason}",
                    "Você pode corrigir os dados e pedir de novo na página da arrecadação."]),
        "suspender": ("A arrecadação da igreja foi suspensa", [f"A Bíblia de Bolso suspendeu a arrecadação da igreja. Motivo: {reason}",
                      "Enquanto durar a suspensão, nenhuma contribuição chega à igreja pelo site."]),
        "reativar": ("A arrecadação da igreja voltou", ["A Bíblia de Bolso reativou a arrecadação da igreja."]),
    }
    subject, lines = texts[action]
    try:
        mail_owner(db, gid, subject, lines)
    except Exception:          # e-mail nunca desfaz a decisão
        current_app.logger.warning("Falha ao avisar a igreja por e-mail sobre a liberação.")
