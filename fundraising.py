"""Arrecadação das igrejas: campanhas com meta, contribuições pela Stripe e a taxa de intermediação da Bíblia de Bolso.

Como o dinheiro anda
  - A igreja recebe na conta dela. Cada contribuição é um "destination charge" da Stripe Connect: a Stripe entrega o valor à
    conta conectada da igreja e devolve ao site só a taxa (application_fee_amount). O site nunca guarda dinheiro da igreja.
  - A tarifa da própria Stripe (cartão, Pix) e as contestações saem do saldo do site, não da igreja. Por isso o painel
    /ademir/arrecadacao mostra quanto sobra da taxa depois da tarifa.
  - A taxa nasce sem valor (placeholder): enquanto o dono não a define em /ademir/arrecadacao, nenhuma campanha abre.
  - A campanha guarda a taxa do dia em que foi publicada. Mudar a taxa vale para as próximas, nunca para as que já estão no ar.

Quem pode
  - Só igreja (página com church_profiles) arrecada. O responsável pede a liberação com CNPJ; o dono do site aprova; depois a
    igreja confirma os dados e a conta bancária na Stripe.
  - Criar e editar campanhas pede a permissão 'arrecadacao' da equipe. O 'mod' antigo não ganha essa permissão.
  - Quem contribui escolhe se o nome aparece. O padrão é anônimo. Contribuir com uma igreja revela religião (LGPD, art. 11):
    a igreja nunca vê o e-mail e só vê o nome se a pessoa deixar.

O total só conta contribuição confirmada, menos o que foi reembolsado ou contestado. Valores sempre em centavos.
Na demonstração (STAGING=1) o pagamento é simulado e nada é cobrado.
"""
import csv
import io
import re
import secrets
import time
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from flask import Blueprint, Response, abort, current_app, flash, redirect, render_template, request, url_for

import churches
import friends
import social
import staff
from accounts import admin_required, current_user, login_required
from core import client_ip, get_db

bp = social.bp                                     # telas da comunidade: valem a idade mínima, a chave e a suspensão
admin_bp = Blueprint("fundraising", __name__)      # painel do dono
social.UPLOAD_ENDPOINTS.update({"social.campaign_new", "social.campaign_edit", "social.campaign_update"})     # foto de celular passa do limite padrão de 1 MiB

BRT = ZoneInfo("America/Sao_Paulo")
CATEGORIES = {"obra": "Obra e reforma", "social": "Ação social", "missoes": "Missões", "equipamento": "Som, vídeo e móveis",
              "criancas": "Crianças e jovens", "emergencia": "Emergência", "outro": "Outro"}
STATUS = {"rascunho": "Rascunho", "aberta": "Aberta", "pausada": "Pausada", "encerrada": "Encerrada"}
ACCOUNT_STATUS = {"pendente": "Em análise", "aprovada": "Aprovada", "recusada": "Recusada", "suspensa": "Suspensa"}
NAME_MODES = {"anonimo": "Não mostrar meu nome", "igreja": "Só a equipe da igreja vê meu nome", "publico": "Mostrar meu nome na campanha"}
PRESETS = (2000, 5000, 10000, 20000)
MAX_OPEN = 5
MAX_UPDATES = 60
CREATED_PER_DAY = 10
GOAL_MIN, GOAL_MAX = 10_000, 1_000_000_000
STORY_MIN, STORY_MAX = 80, 6000
PAGE = 12
DEFAULTS = {"enabled": "0", "fee_bps": "", "fee_fixed": "0", "min_cents": "500", "max_cents": "500000",
            "cost_bps": "399", "cost_fixed": "39"}
FEE_BPS_MAX, FEE_FIXED_MAX = 3000, 1000
HITS_PER_IP = 60             # em 10 minutos. Folgado de propósito: no culto, a igreja inteira contribui pelo mesmo Wi-Fi
_hits = {}


def init(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS fund_settings (key TEXT PRIMARY KEY, value TEXT NOT NULL DEFAULT '');
        CREATE TABLE IF NOT EXISTS fund_accounts (
            group_id INTEGER PRIMARY KEY REFERENCES groups(id) ON DELETE CASCADE,
            legal_name TEXT NOT NULL, cnpj TEXT NOT NULL, contact_name TEXT NOT NULL, contact_email TEXT NOT NULL, note TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'pendente' CHECK(status IN ('pendente','aprovada','recusada','suspensa')), reason TEXT NOT NULL DEFAULT '',
            stripe_account TEXT NOT NULL DEFAULT '', livemode INTEGER NOT NULL DEFAULT 0, details_ok INTEGER NOT NULL DEFAULT 0, can_charge INTEGER NOT NULL DEFAULT 0,
            requested_by INTEGER REFERENCES users(id) ON DELETE SET NULL, created INTEGER NOT NULL, decided INTEGER, checked INTEGER
        );
        CREATE TABLE IF NOT EXISTS fund_campaigns (
            id INTEGER PRIMARY KEY AUTOINCREMENT, group_id INTEGER NOT NULL REFERENCES groups(id) ON DELETE CASCADE,
            title TEXT NOT NULL, summary TEXT NOT NULL DEFAULT '', story TEXT NOT NULL DEFAULT '', category TEXT NOT NULL DEFAULT 'outro',
            goal_cents INTEGER NOT NULL DEFAULT 0, cover_media TEXT, ends_at INTEGER,
            status TEXT NOT NULL DEFAULT 'rascunho' CHECK(status IN ('rascunho','aberta','pausada','encerrada')),
            hidden INTEGER NOT NULL DEFAULT 0, hidden_reason TEXT NOT NULL DEFAULT '', fee_bps INTEGER, fee_fixed INTEGER, goal_told INTEGER NOT NULL DEFAULT 0,
            created_by INTEGER REFERENCES users(id) ON DELETE SET NULL, created INTEGER NOT NULL, updated INTEGER NOT NULL, published INTEGER, closed INTEGER
        );
        CREATE INDEX IF NOT EXISTS fund_campaigns_group ON fund_campaigns(group_id, status);
        CREATE INDEX IF NOT EXISTS fund_campaigns_open ON fund_campaigns(status, hidden, published DESC);
        CREATE TABLE IF NOT EXISTS fund_updates (
            id INTEGER PRIMARY KEY AUTOINCREMENT, campaign_id INTEGER NOT NULL REFERENCES fund_campaigns(id) ON DELETE CASCADE,
            body TEXT NOT NULL, media_id TEXT, created_by INTEGER REFERENCES users(id) ON DELETE SET NULL, created INTEGER NOT NULL
        );
        CREATE INDEX IF NOT EXISTS fund_updates_campaign ON fund_updates(campaign_id, id DESC);
        -- Registro financeiro: fica mesmo que a campanha, a igreja ou a conta de quem contribuiu sejam apagadas (por isso sem REFERENCES na campanha).
        CREATE TABLE IF NOT EXISTS fund_donations (
            id TEXT PRIMARY KEY, campaign_id INTEGER NOT NULL, group_id INTEGER NOT NULL, campaign_title TEXT NOT NULL, church_name TEXT NOT NULL,
            user_id INTEGER REFERENCES users(id) ON DELETE SET NULL, amount_cents INTEGER NOT NULL, fee_cents INTEGER NOT NULL,
            refunded_cents INTEGER NOT NULL DEFAULT 0, disputed_cents INTEGER NOT NULL DEFAULT 0,
            name TEXT NOT NULL DEFAULT '', name_mode TEXT NOT NULL DEFAULT 'anonimo', email TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','paid','cancelled','refunded')),
            session_id TEXT, payment_intent TEXT, livemode INTEGER NOT NULL DEFAULT 0, simulated INTEGER NOT NULL DEFAULT 0,
            created INTEGER NOT NULL, paid_at INTEGER, mailed INTEGER NOT NULL DEFAULT 0
        );
        CREATE INDEX IF NOT EXISTS fund_donations_campaign ON fund_donations(campaign_id, livemode, status);
        CREATE INDEX IF NOT EXISTS fund_donations_recent ON fund_donations(livemode, status, created DESC);
        CREATE INDEX IF NOT EXISTS fund_donations_intent ON fund_donations(payment_intent);
        CREATE INDEX IF NOT EXISTS fund_donations_user ON fund_donations(user_id);
        CREATE TABLE IF NOT EXISTS fund_adjustments (
            id TEXT PRIMARY KEY, donation_id TEXT NOT NULL REFERENCES fund_donations(id), kind TEXT NOT NULL CHECK(kind IN ('refund','dispute')),
            amount INTEGER NOT NULL, status TEXT NOT NULL, event_time INTEGER NOT NULL
        );
        CREATE INDEX IF NOT EXISTS fund_adjustments_donation ON fund_adjustments(donation_id);
    """)
    if "campaign_id" not in {r["name"] for r in db.execute("PRAGMA table_info(posts)")}:      # publicação que anuncia uma campanha
        db.execute("ALTER TABLE posts ADD COLUMN campaign_id INTEGER")


# ───────── configuração e contas
def _now():
    return int(time.time())


def money(cents):
    from billing import brl
    return brl(cents or 0)


def simulated():
    """Só na demonstração (banco SQLite descartável): o pagamento é de mentira e a conta da Stripe não é exigida."""
    import staging
    return staging.active()


def _mode():
    from billing import _live_mode
    return int(_live_mode())


def settings(db):
    raw = dict(DEFAULTS, **{r["key"]: r["value"] for r in db.execute("SELECT key, value FROM fund_settings")})
    out = {k: int(raw[k] or 0) for k in ("fee_fixed", "min_cents", "max_cents", "cost_bps", "cost_fixed")}
    out["fee_bps"] = int(raw["fee_bps"]) if raw["fee_bps"] != "" else None
    out["fee_defined"] = out["fee_bps"] is not None
    out["enabled"] = raw["enabled"] == "1"
    return out


def ready(db, cfg=None):
    """O módulo aceita campanhas e contribuições: ligado, com taxa definida e com pagamento configurado."""
    cfg = cfg or settings(db)
    from billing import _configured
    return bool(cfg["enabled"] and cfg["fee_defined"] and (simulated() or _configured()))


def fee_of(amount, bps, fixed):
    """Taxa em centavos, arredondada para o centavo mais próximo e nunca maior que o valor."""
    return min(amount, (amount * (bps or 0) + 5000) // 10000 + (fixed or 0))


def fee_text(bps, fixed=0):
    """5% ou 4,99% + R$ 0,50."""
    if bps is None:
        return "a definir"
    percent = f"{bps / 100:.2f}".rstrip("0").rstrip(".").replace(".", ",") + "%"
    if fixed and bps:
        return f"{percent} + {money(fixed)}"
    return money(fixed) if fixed else percent


def account(db, group_id):
    row = db.execute("SELECT * FROM fund_accounts WHERE group_id=?", (group_id,)).fetchone()
    return dict(row, ready=_account_ready(row), label=ACCOUNT_STATUS[row["status"]]) if row else None


def _account_ready(acc):
    if acc["status"] != "aprovada":
        return False
    return simulated() or bool(acc["stripe_account"] and acc["can_charge"] and acc["livemode"] == _mode())


def _cents(text):
    from donations import _cents as parse
    text = re.sub(r"[R$\s]", "", text or "")
    return parse(text.replace(".", "") if re.fullmatch(r"\d{1,3}(\.\d{3})+", text) else text)     # 25.000 são vinte e cinco mil, não 25


def _bps(text):
    """'4,99' → 499. None se não for percentual entre 0 e o teto."""
    text = (text or "").strip().rstrip("%").strip().replace(",", ".")
    if not re.fullmatch(r"\d{1,2}(\.\d{1,2})?", text):
        return None
    whole, _, part = text.partition(".")
    value = int(whole) * 100 + int(part.ljust(2, "0") or 0)
    return value if value <= FEE_BPS_MAX else None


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


def _throttled():
    ip, now = client_ip(), time.time()
    recent = [t for t in _hits.get(ip, []) if now - t < 600]
    blocked = len(recent) >= HITS_PER_IP
    if not blocked:
        recent.append(now)
    if len(_hits) > 2000:
        _hits.clear()
    _hits[ip] = recent
    return blocked


def _minor(db, user):
    """Conta de menor de 18 anos: contribuir com dinheiro fica com o responsável."""
    if not user:
        return False
    row = db.execute("SELECT birthdate FROM social_prefs WHERE user_id=?", (user["id"],)).fetchone()
    return bool(row and row["birthdate"] and friends.age(row["birthdate"]) < 18)


# ───────── consultas
def _sums(alias="c"):
    """Somas das contribuições confirmadas de uma campanha, no ambiente atual (teste e produção nunca se misturam)."""
    base = f"FROM fund_donations d WHERE d.campaign_id={alias}.id AND d.livemode={_mode()} AND d.status IN ('paid','refunded')"
    return (f"(SELECT COALESCE(SUM(d.amount_cents-d.refunded_cents-d.disputed_cents),0) {base}) AS raised, "
            f"(SELECT count(*) {base} AND d.status='paid') AS supporters")


_FROM = """FROM fund_campaigns c JOIN groups g ON g.id=c.group_id JOIN church_profiles cp ON cp.group_id=c.group_id
           LEFT JOIN group_details gd ON gd.group_id=c.group_id LEFT JOIN fund_accounts a ON a.group_id=c.group_id"""


def _select():
    return (f"SELECT c.*, g.name AS church_name, g.slug AS group_slug, g.hidden AS group_hidden, cp.status AS church_status, cp.city, cp.uf, "
            f"gd.icon_media AS church_icon, a.status AS acc_status, a.stripe_account, a.can_charge, a.livemode AS acc_live, a.legal_name, a.cnpj, {_sums()} {_FROM}")


def _view(row, now=None):
    """Campanha pronta para a tela: andamento, prazo e se aceita contribuição agora."""
    c, now = dict(row), now or _now()
    c["pct"] = min(100, c["raised"] * 100 // c["goal_cents"]) if c["goal_cents"] else 0
    c["reached"] = bool(c["goal_cents"] and c["raised"] >= c["goal_cents"])
    c["missing"] = max(0, c["goal_cents"] - c["raised"])
    c["ended"] = c["status"] == "encerrada" or bool(c["ends_at"] and c["ends_at"] <= now)
    c["days_left"] = None
    if c["ends_at"] and not c["ended"]:
        c["days_left"] = (datetime.fromtimestamp(c["ends_at"], BRT).date() - datetime.fromtimestamp(now, BRT).date()).days
    c["last_day"] = datetime.fromtimestamp(c["ends_at"], BRT).strftime("%d/%m/%Y") if c["ends_at"] else ""
    c["category_label"] = CATEGORIES.get(c["category"], CATEGORIES["outro"])
    c["status_label"] = "Encerrada" if c["ended"] and c["status"] != "rascunho" else STATUS[c["status"]]
    c["fee_label"] = fee_text(c["fee_bps"], c["fee_fixed"] or 0)
    c["cnpj_label"] = show_cnpj(c["cnpj"])
    acc_ok = c["acc_status"] == "aprovada" and (simulated() or bool(c["stripe_account"] and c["can_charge"] and c["acc_live"] == _mode()))
    c["accepting"] = bool(c["status"] == "aberta" and not c["hidden"] and not c["ended"] and not c["group_hidden"]
                          and c["church_status"] != "suspensa" and acc_ok and c["fee_bps"] is not None)
    return c


# Aparece para qualquer pessoa. Pausada e encerrada continuam abertas para leitura: quem contribuiu acompanha as novidades.
_PUBLIC = "c.hidden=0 AND c.status!='rascunho' AND g.hidden=0 AND cp.status!='suspensa'"


def _open_sql(now):
    return f"{_PUBLIC} AND c.status='aberta' AND (c.ends_at IS NULL OR c.ends_at>{int(now)}) AND a.status='aprovada'"


def _campaign(db, campaign_id, user=None, edit=False):
    row = db.execute(_select() + " WHERE c.id=?", (campaign_id,)).fetchone()
    if row is None:
        abort(404)
    can = staff.can(db, row["group_id"], user, "arrecadacao")
    public = row["status"] != "rascunho" and not row["hidden"] and not row["group_hidden"] and row["church_status"] != "suspensa"
    if edit and not can or not can and not public:
        abort(404)
    return dict(_view(row), staff=can)


def church_campaigns(db, group_id, limit=3):
    """Campanhas abertas da igreja, para o bloco na página dela."""
    if not ready(db):
        return []
    rows = db.execute(f"{_select()} WHERE {_open_sql(_now())} AND c.group_id=? ORDER BY c.published DESC LIMIT ?", (group_id, limit))
    return [_view(r) for r in rows]


def cards(db, ids):
    """{id: resumo} das campanhas anunciadas em publicações, numa consulta só para o feed inteiro."""
    if not ids:
        return {}
    rows = db.execute(f"{_select()} WHERE {_PUBLIC} AND c.id IN ({','.join('?' * len(ids))})", list(ids))
    return {r["id"]: _view(r) for r in rows}


def _updates(db, campaign_id):
    return [dict(r) for r in db.execute("SELECT id, body, media_id, created FROM fund_updates WHERE campaign_id=? ORDER BY id DESC LIMIT ?", (campaign_id, MAX_UPDATES))]


# ───────── telas públicas
@bp.get("/comunidade/campanhas")
def campaigns_index():
    social.gate()
    db = get_db()
    category = request.args.get("tema") if request.args.get("tema") in CATEGORIES else ""
    uf = request.args.get("uf") if request.args.get("uf") in churches.UFS else ""
    page = max(1, min(request.args.get("pg", 1, type=int) or 1, 50))
    is_ready = ready(db)
    rows = []
    if is_ready:
        where, args = _open_sql(_now()), []
        for column, value in (("c.category", category), ("cp.uf", uf)):
            if value:
                where += f" AND {column}=?"
                args.append(value)
        rows = [_view(r) for r in db.execute(f"{_select()} WHERE {where} ORDER BY c.published DESC, c.id DESC LIMIT ? OFFSET ?",
                                             (*args, PAGE + 1, (page - 1) * PAGE))]
    user = current_user()
    mine = [dict(r) for r in db.execute(f"""SELECT g.slug, g.name FROM groups g JOIN church_profiles cp ON cp.group_id=g.id WHERE g.hidden=0
                                            AND g.id IN ({','.join(str(int(i)) for i in staff.groups_with(db, user, 'arrecadacao')) or 'NULL'}) ORDER BY g.name LIMIT 5""")]
    return render_template("fund_index.html", rows=rows[:PAGE], more=page + 1 if len(rows) > PAGE else None, category=category, uf=uf, categories=CATEGORIES,
                           ufs=churches.UFS, ready=is_ready, mine=mine, money=money, section="campanhas")


@bp.get("/comunidade/campanha/<int:campaign_id>")
def campaign(campaign_id):
    social.gate()
    db = get_db()
    user = current_user()
    c = _campaign(db, campaign_id, user)
    cfg = settings(db)
    names = [r["name"] for r in db.execute("""SELECT name FROM fund_donations WHERE campaign_id=? AND livemode=? AND status='paid' AND name_mode='publico'
                                              AND name!='' ORDER BY paid_at DESC LIMIT 30""", (campaign_id, _mode()))]
    return render_template("fund_campaign.html", c=c, cfg=cfg, open=c["accepting"] and ready(db, cfg), updates=_updates(db, campaign_id), names=names,
                           presets=[p for p in PRESETS if cfg["min_cents"] <= p <= cfg["max_cents"]], name_modes=NAME_MODES, minor=_minor(db, user),
                           fee_of=fee_of, money=money, simulated=simulated(), reasons=social.REPORT_REASONS, section="campanhas")


@bp.post("/comunidade/campanha/<int:campaign_id>/contribuir")
def campaign_give(campaign_id):
    """Cria a contribuição e leva ao pagamento. Não exige conta. O valor e a taxa são calculados aqui, nunca no navegador."""
    social.gate()
    from billing import StripeUnavailable, _origin, _stripe
    db = get_db()
    user = current_user()
    c = _campaign(db, campaign_id, user)
    cfg = settings(db)
    back = redirect(url_for("social.campaign", campaign_id=campaign_id) + "#contribuir", code=303)
    if not (c["accepting"] and ready(db, cfg)):
        flash("Esta campanha não está recebendo contribuições agora.")
        return back
    if _minor(db, user):
        flash("Para contribuir é preciso ter 18 anos. Peça a um responsável.")
        return back
    if _throttled():
        flash("Muitas tentativas seguidas. Espere alguns minutos e tente de novo.")
        return back
    choice = request.form.get("valor", "")
    cents = _cents(request.form.get("outro")) if choice == "outro" else int(choice) if re.fullmatch(r"[0-9]{1,9}", choice) else None
    if cents is None or not cfg["min_cents"] <= cents <= cfg["max_cents"]:
        flash(f"Escolha um valor entre {money(cfg['min_cents'])} e {money(cfg['max_cents'])}.")
        return back
    mode = request.form.get("mostrar") if request.form.get("mostrar") in NAME_MODES else "anonimo"
    name = " ".join(social._text(request.form.get("nome"), 60).split())
    if mode == "anonimo" or not name:
        mode, name = "anonimo", ""
    fee = fee_of(cents, c["fee_bps"], c["fee_fixed"])
    if fee >= cents:                           # a taxa é a do dia da publicação: o mínimo pode ter baixado depois
        flash("Este valor não cobre a taxa desta campanha. Escolha um valor maior.")
        return back
    demo = simulated()
    donation = secrets.token_urlsafe(18)
    with db:
        db.execute("""INSERT INTO fund_donations(id,campaign_id,group_id,campaign_title,church_name,user_id,amount_cents,fee_cents,name,name_mode,livemode,simulated,created)
                      VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""", (donation, campaign_id, c["group_id"], c["title"], c["church_name"], user["id"] if user else None,
                                                            cents, fee, name, mode, _mode(), int(demo), _now()))
    if demo:
        return redirect(url_for("social.gift_status", token=donation), code=303)
    origin = _origin()
    fields = {"mode": "payment", "submit_type": "donate", "client_reference_id": donation, "locale": "pt-BR",
              "success_url": origin + url_for("social.gift_status", token=donation), "cancel_url": origin + url_for("social.campaign", campaign_id=campaign_id),
              "metadata[fund_donation]": donation, "payment_intent_data[metadata][fund_donation]": donation,
              "payment_intent_data[description]": f"Contribuição: {c['title']}"[:200],
              "payment_intent_data[on_behalf_of]": c["stripe_account"], "payment_intent_data[transfer_data][destination]": c["stripe_account"],
              "line_items[0][quantity]": "1", "line_items[0][price_data][currency]": "brl", "line_items[0][price_data][unit_amount]": str(cents),
              "line_items[0][price_data][product_data][name]": c["title"][:120],
              "line_items[0][price_data][product_data][description]": f"Contribuição voluntária para {c['church_name']}"[:200],
              "expires_at": str(_now() + 31 * 60)}
    if fee:
        fields["payment_intent_data[application_fee_amount]"] = str(fee)
    if user and user["email"]:
        fields["customer_email"] = user["email"]
    try:
        sess = _stripe("checkout/sessions", fields, idem=f"fund-{donation}")
    except StripeUnavailable:
        flash("O pagamento está temporariamente indisponível. Nada foi cobrado. Tente de novo em instantes.")
        return back
    with db:
        db.execute("UPDATE fund_donations SET session_id=? WHERE id=?", (sess["id"], donation))
    return redirect(sess["url"], code=303)


def _donation(db, token):
    row = db.execute("SELECT * FROM fund_donations WHERE id=?", (token,)).fetchone()
    if row is None:
        abort(404)
    return row


@bp.get("/comunidade/contribuicao/<token>")
def gift_status(token):
    """Volta do pagamento. O endereço tem um código que só quem contribuiu conhece. Se o aviso da Stripe atrasar, consulta a sessão."""
    social.gate()
    from billing import StripeUnavailable, _stripe
    db = get_db()
    d = _donation(db, token)
    if d["status"] == "pending" and d["session_id"] and d["livemode"] == _mode():
        try:
            sess = _stripe("checkout/sessions/" + d["session_id"])
            if sess.get("payment_status") == "paid":
                with db:
                    _settle(db, sess)
                flush_emails(db, token)
                d = _donation(db, token)
        except StripeUnavailable:
            pass
    row = db.execute(f"{_select()} WHERE c.id=? AND {_PUBLIC}", (d["campaign_id"],)).fetchone()
    return render_template("fund_status.html", d=dict(d), c=_view(row) if row else None, money=money, simulated=bool(d["simulated"]) and simulated(), section="campanhas")


@bp.post("/comunidade/contribuicao/<token>/simular")
def gift_simulate(token):
    """Demonstração: confirma ou cancela um pagamento de mentira. Fora do STAGING=1 este endereço não existe."""
    if not simulated():
        abort(404)
    social.gate()
    db = get_db()
    d = _donation(db, token)
    if not d["simulated"]:
        abort(404)
    with db:
        if request.form.get("acao") == "pagar":
            _mark_paid(db, token)
        else:
            db.execute("UPDATE fund_donations SET status='cancelled' WHERE id=? AND status='pending'", (token,))
    return redirect(url_for("social.gift_status", token=token), code=303)


# ───────── confirmação, reembolso e contestação (chamados pelo webhook de billing.py)
def _mark_paid(db, donation_id, email="", intent=None, stamp=None):
    """Idempotente: a mesma confirmação pode chegar pelo webhook e pela volta do pagamento."""
    done = db.execute("""UPDATE fund_donations SET status='paid', paid_at=?, email=CASE WHEN ?!='' THEN ? ELSE email END, payment_intent=COALESCE(?,payment_intent)
                         WHERE id=? AND status IN ('pending','cancelled')""", (stamp or _now(), email, email, intent, donation_id)).rowcount
    if not done:
        return False
    row = db.execute(f"{_select()} WHERE c.id=(SELECT campaign_id FROM fund_donations WHERE id=?)", (donation_id,)).fetchone()
    if row and row["goal_cents"] and row["raised"] >= row["goal_cents"] and not row["goal_told"]:
        if db.execute("UPDATE fund_campaigns SET goal_told=1 WHERE id=? AND goal_told=0", (row["id"],)).rowcount:
            for uid in staff.holders(db, row["group_id"], "arrecadacao"):
                friends.notify(db, uid, "campanha_meta", None, row["id"])
    return True


def _settle(db, sess):
    """Marca como paga a contribuição de uma sessão paga, se valor, moeda e sessão são os que este servidor criou."""
    from billing import _id
    donation_id = (sess.get("metadata") or {}).get("fund_donation")
    row = db.execute("SELECT * FROM fund_donations WHERE id=? AND livemode=?", (donation_id, _mode())).fetchone()
    if row is None:
        return False
    if (sess.get("amount_total") != row["amount_cents"] or (sess.get("currency") or "").lower() != "brl"
            or (row["session_id"] and sess.get("id") != row["session_id"])):
        current_app.logger.error("Contribuição %s: a sessão paga não confere com o registro.", donation_id[:6])
        return False
    email = ((sess.get("customer_details") or {}).get("email") or sess.get("customer_email") or "")[:200]
    return _mark_paid(db, donation_id, email, _id(sess.get("payment_intent")))


def on_session(db, obj, kind):
    """Eventos checkout.session.* de uma contribuição. Pix e cartão confirmam em 'completed'; meio demorado, em 'async_payment_succeeded'."""
    if kind == "checkout.session.expired":
        db.execute("UPDATE fund_donations SET status='cancelled' WHERE id=? AND livemode=? AND status='pending'",
                   ((obj.get("metadata") or {}).get("fund_donation"), _mode()))
    elif obj.get("payment_status") == "paid":
        _settle(db, obj)


def prepare_adjustment(db, obj):
    """Acha a contribuição de um reembolso ou contestação, fora da transação. None quando não é daqui."""
    from billing import _id, _stripe
    intent, donation_id = _id(obj.get("payment_intent")), (obj.get("metadata") or {}).get("fund_donation")
    if not (intent or donation_id):
        return None
    row = db.execute("SELECT id FROM fund_donations WHERE livemode=? AND (id=? OR payment_intent=?)", (_mode(), donation_id, intent)).fetchone()
    if row:
        return {"fund_donation": row["id"]}
    # O reembolso pode chegar antes da confirmação do pagamento, quando ainda não guardamos o PaymentIntent.
    if intent and db.execute("SELECT 1 FROM fund_donations WHERE livemode=? AND payment_intent IS NULL AND status IN ('pending','cancelled') AND created>? LIMIT 1",
                             (_mode(), _now() - 7 * 86400)).fetchone():
        donation_id = (_stripe("payment_intents/" + intent).get("metadata") or {}).get("fund_donation")
        if donation_id and db.execute("SELECT 1 FROM fund_donations WHERE id=?", (donation_id,)).fetchone():
            return {"fund_donation": donation_id}
    return None


def on_adjustment(db, donation_id, obj, kind, stamp):
    """Aplica um reembolso ou contestação e refaz o total da contribuição. Repetir o mesmo aviso não muda nada."""
    from billing import StripeUnavailable
    row = db.execute("SELECT status FROM fund_donations WHERE id=?", (donation_id,)).fetchone()
    if row is None:
        return
    if row["status"] in ("pending", "cancelled"):
        raise StripeUnavailable                 # ainda não vimos o pagamento: a Stripe reenvia depois
    if kind.startswith("refund."):
        _adjust(db, obj["id"], donation_id, "refund", int(obj.get("amount") or 0), obj.get("status") or "pending", stamp)
    else:
        _adjust(db, obj["id"], donation_id, "dispute", *_dispute_debit(obj, kind.endswith("withdrawn")), stamp)


def _dispute_debit(obj, withdrawn):
    """Quanto a contestação ainda tira do site. A devolução pode ser parcial: o extrato (balance_transactions) diz cada movimento."""
    moves = [tx["amount"] for tx in obj.get("balance_transactions") or [] if isinstance(tx, dict) and tx.get("currency") == "brl" and tx.get("amount")]
    total = int(obj.get("amount") or 0)
    if any(cents < 0 for cents in moves):
        left = max(0, -sum(moves))
    elif withdrawn or moves:                    # sem o débito no extrato, vale o valor contestado
        left = max(0, total - sum(moves))
    else:                                       # devolução sem extrato: volta tudo
        left = 0
    return left, "withdrawn" if withdrawn else "reinstated"


def _adjust(db, key, donation_id, kind, amount, status, stamp):
    db.execute("""INSERT INTO fund_adjustments(id,donation_id,kind,amount,status,event_time) VALUES(?,?,?,?,?,?)
                  ON CONFLICT(id) DO UPDATE SET amount=excluded.amount, status=excluded.status, event_time=excluded.event_time
                  WHERE excluded.event_time>=fund_adjustments.event_time
                  AND NOT (fund_adjustments.status IN ('succeeded','failed','canceled') AND excluded.status IN ('pending','requires_action'))
                  AND NOT (fund_adjustments.status IN ('failed','canceled') AND excluded.status='succeeded')
                  AND NOT (fund_adjustments.status='reinstated' AND excluded.status='withdrawn' AND excluded.event_time=fund_adjustments.event_time)""", (key, donation_id, kind, amount, status, stamp))
    db.execute("""UPDATE fund_donations SET
                  refunded_cents=MIN(amount_cents,(SELECT COALESCE(SUM(amount),0) FROM fund_adjustments WHERE donation_id=fund_donations.id AND kind='refund' AND status='succeeded')),
                  disputed_cents=(SELECT COALESCE(SUM(amount),0) FROM fund_adjustments WHERE donation_id=fund_donations.id AND kind='dispute')
                  WHERE id=?""", (donation_id,))
    db.execute("""UPDATE fund_donations SET disputed_cents=MIN(disputed_cents, amount_cents-refunded_cents) WHERE id=?""", (donation_id,))
    db.execute("""UPDATE fund_donations SET status=CASE WHEN refunded_cents+disputed_cents>=amount_cents THEN 'refunded' ELSE 'paid' END
                  WHERE id=? AND status IN ('paid','refunded')""", (donation_id,))


def flush_emails(db=None, only=None):
    """Recibo por e-mail, uma vez por contribuição e fora da transação do webhook. Falha de envio tenta de novo no próximo aviso.
    only: na volta do pagamento sai só o recibo daquela pessoa, para ela não esperar o envio dos outros."""
    db = db or get_db()
    import shop
    rows = db.execute("SELECT * FROM fund_donations WHERE status='paid' AND mailed=0 AND simulated=0 AND email!='' AND paid_at>? AND (? IS NULL OR id=?) LIMIT 20",
                      (_now() - 3 * 86400, only, only)).fetchall()
    for d in rows:
        # Reserva antes de enviar: dois avisos ao mesmo tempo não mandam o recibo em dobro.
        with db:
            if not db.execute("UPDATE fund_donations SET mailed=1 WHERE id=? AND mailed=0", (d["id"],)).rowcount:
                continue
        link = (current_app.config.get("PUBLIC_BASE_URL") or "").rstrip("/") + url_for("social.gift_status", token=d["id"])
        body = (f"{'Olá, ' + d['name'].split(' ')[0] + '!' if d['name'] else 'Olá!'}\n\nSua contribuição de {money(d['amount_cents'])} para a campanha "
                f"\"{d['campaign_title']}\", de {d['church_name']}, foi confirmada. Obrigado por participar.\n\n"
                f"Desse valor, {money(d['fee_cents'])} são a taxa de intermediação da Bíblia de Bolso e {money(d['amount_cents'] - d['fee_cents'])} vão para a igreja.\n\n"
                f"Acompanhe a campanha: {link}\n\nEste e-mail confirma o pagamento e não é recibo para dedução de imposto. "
                "Para dúvidas sobre o uso do valor, fale com a igreja. Se foi engano, responda este e-mail.\n\nBíblia de Bolso")
        if not shop._send_mail(d["email"], f"Contribuição confirmada: {d['campaign_title'][:60]}", body):
            with db:
                db.execute("UPDATE fund_donations SET mailed=0 WHERE id=?", (d["id"],))


# ───────── painel da igreja
def _church_page(db, slug, user):
    """A igreja e quem mexe na arrecadação dela. Sem a permissão, 403."""
    g, _ = churches._church(db, slug)
    staff.require(db, g["id"], user, "arrecadacao")
    return g


@bp.get("/comunidade/g/<slug>/arrecadacao")
@login_required
def church_fund(slug):
    social.gate()
    db = get_db()
    user = current_user()
    g = _church_page(db, slug, user)
    rows = [_view(r) for r in db.execute(f"{_select()} WHERE c.group_id=? ORDER BY c.status='encerrada', c.status='rascunho', c.id DESC LIMIT 100", (g["id"],))]
    totals = db.execute(f"""SELECT COALESCE(SUM(amount_cents-refunded_cents),0) AS gross, COALESCE(SUM({_FEE_NET}),0) AS fees, count(*) AS n
                            FROM fund_donations WHERE group_id=? AND livemode=? AND status IN ('paid','refunded')""", (g["id"], _mode())).fetchone()
    cfg = settings(db)
    return render_template("fund_church.html", grp=g, rows=rows, acc=account(db, g["id"]), boss=staff.is_boss(g, user), cfg=cfg, ready=ready(db, cfg),
                           totals={"gross": totals["gross"], "fees": totals["fees"], "net": totals["gross"] - totals["fees"], "n": totals["n"]},
                           fee_label=fee_text(cfg["fee_bps"], cfg["fee_fixed"]), fee_example=fee_of(10000, cfg["fee_bps"], cfg["fee_fixed"]), money=money, section="igrejas")


# Reembolso devolve a taxa na mesma proporção (refund_application_fee=true).
_FEE_NET = "fee_cents - (fee_cents*refunded_cents)/amount_cents"


@bp.route("/comunidade/g/<slug>/arrecadacao/recebimento", methods=["GET", "POST"])
@login_required
def church_receiving(slug):
    """Liberação para receber: dados da igreja (só o responsável), análise do dono do site e cadastro na Stripe."""
    social.gate()
    db = get_db()
    user = current_user()
    g = _church_page(db, slug, user)
    if not staff.is_boss(g, user):
        abort(403)
    acc = account(db, g["id"])
    form, error = dict(acc or {"legal_name": "", "cnpj": "", "contact_name": user["name"] or "", "contact_email": user["email"] or "", "note": ""}), ""
    form["cnpj"] = show_cnpj(form["cnpj"])
    if request.method == "POST":
        if acc and acc["status"] in ("aprovada", "suspensa"):
            abort(409)                         # depois de aprovado, CNPJ e nome só mudam com o dono do site
        form = {"legal_name": social._text(request.form.get("legal_name"), 140), "cnpj": (request.form.get("cnpj") or "")[:24],
                "contact_name": social._text(request.form.get("contact_name"), 100), "contact_email": (request.form.get("contact_email") or "").strip()[:160],
                "note": social._text(request.form.get("note"), 600)}
        cnpj = clean_cnpj(form["cnpj"])
        if len(form["legal_name"]) < 5:
            error = "Informe a razão social, como está no cartão do CNPJ."
        elif not cnpj:
            error = "Confira o CNPJ. Os números não batem."
        elif len(form["contact_name"]) < 3 or not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", form["contact_email"]):
            error = "Informe o nome e o e-mail de quem responde pela arrecadação."
        elif request.form.get("declaro") != "1":
            error = "Confirme que você responde legalmente pela igreja ou tem autorização dela."
        else:
            with db:
                db.execute("""INSERT INTO fund_accounts(group_id,legal_name,cnpj,contact_name,contact_email,note,requested_by,created) VALUES(?,?,?,?,?,?,?,?)
                              ON CONFLICT(group_id) DO UPDATE SET legal_name=excluded.legal_name, cnpj=excluded.cnpj, contact_name=excluded.contact_name,
                              contact_email=excluded.contact_email, note=excluded.note, requested_by=excluded.requested_by, created=excluded.created,
                              status='pendente', reason='', decided=NULL WHERE fund_accounts.status IN ('pendente','recusada')""",
                           (g["id"], form["legal_name"], cnpj, form["contact_name"], form["contact_email"], form["note"], user["id"], _now()))
                staff.log(db, g["id"], user, "arrecadacao_pedido")
            flash("Pedido enviado. Você recebe um aviso no sino quando a análise terminar.")
            return redirect(url_for("social.church_receiving", slug=slug), code=303)
    elif acc and acc["status"] == "aprovada" and acc["stripe_account"] and not simulated():
        acc = _sync(db, acc)
    return render_template("fund_receiving.html", grp=g, acc=acc, form=form, error=error, simulated=simulated(), section="igrejas"), 400 if error else 200


def _sync(db, acc):
    """Pergunta à Stripe se a conta da igreja já pode receber. Sem resposta, fica o que já estava guardado."""
    from billing import StripeUnavailable, _stripe
    if acc["livemode"] != _mode():
        return acc
    try:
        remote = _stripe("accounts/" + acc["stripe_account"])
    except StripeUnavailable:
        return acc
    caps = remote.get("capabilities") or {}
    can = bool(remote.get("charges_enabled") and caps.get("transfers") == "active" and caps.get("card_payments") == "active")
    with db:
        db.execute("UPDATE fund_accounts SET details_ok=?, can_charge=?, checked=? WHERE group_id=? AND stripe_account=?",
                   (int(bool(remote.get("details_submitted"))), int(can), _now(), acc["group_id"], acc["stripe_account"]))
    return account(db, acc["group_id"])


@bp.post("/comunidade/g/<slug>/arrecadacao/recebimento/stripe")
@login_required
def church_receiving_stripe(slug):
    """Cria a conta conectada (uma por igreja e ambiente) e abre o cadastro na própria Stripe: documentos e banco nunca passam por aqui."""
    social.gate()
    from billing import StripeUnavailable, _configured, _origin, _stripe
    db = get_db()
    user = current_user()
    g = _church_page(db, slug, user)
    if not staff.is_boss(g, user):
        abort(403)
    acc = account(db, g["id"])
    back = url_for("social.church_receiving", slug=slug)
    if not acc or acc["status"] != "aprovada":
        abort(409)
    if simulated() or not _configured():
        flash("O cadastro na Stripe não está disponível neste ambiente.")
        return redirect(back, code=303)
    origin, mode = _origin(), _mode()
    try:
        number = acc["stripe_account"] if acc["livemode"] == mode else ""
        if not number:
            number = _stripe("accounts", {"type": "express", "country": "BR", "email": acc["contact_email"], "default_currency": "brl",
                                          "capabilities[card_payments][requested]": "true", "capabilities[transfers][requested]": "true",
                                          "business_profile[name]": g["name"][:100], "business_profile[mcc]": "8661",
                                          "business_profile[url]": origin + url_for("social.group", slug=g["slug"]),
                                          "metadata[church]": str(g["id"])}, idem=f"fund-account-{mode}-{g['id']}")["id"]
            with db:
                db.execute("UPDATE fund_accounts SET stripe_account=?, livemode=?, details_ok=0, can_charge=0 WHERE group_id=?", (number, mode, g["id"]))
            try:
                _stripe(f"accounts/{number}/capabilities/pix_payments", {"requested": "true"})
            except StripeUnavailable:          # sem Pix a igreja ainda recebe por cartão
                current_app.logger.warning("A Stripe não liberou o Pix para a conta de uma igreja.")
        link = _stripe("account_links", {"account": number, "type": "account_onboarding", "refresh_url": origin + back, "return_url": origin + back})
    except StripeUnavailable:
        flash("A Stripe não respondeu. Tente de novo em instantes.")
        return redirect(back, code=303)
    return redirect(link["url"], code=303)


def _raw(form, current=None):
    data = dict(current or {"cover_media": None})
    data.update(title=" ".join(social._text(form.get("title"), 90).split()), summary=" ".join(social._text(form.get("summary"), 160).split()),
                story=social._text(form.get("story"), STORY_MAX), category=form.get("category") if form.get("category") in CATEGORIES else "outro",
                goal_text=(form.get("goal") or "").strip()[:20], ends_text=(form.get("ends") or "").strip()[:10])
    return data


def _check(data):
    if len(data["title"]) < 5:
        raise ValueError("Dê à campanha um título com pelo menos 5 letras.")
    goal = _cents(data["goal_text"])
    if goal is None or not GOAL_MIN <= goal <= GOAL_MAX:
        raise ValueError(f"Informe a meta em reais, a partir de {money(GOAL_MIN)}.")
    data["goal_cents"], data["ends_at"] = goal, None
    if data["ends_text"]:
        try:
            day = datetime.strptime(data["ends_text"], "%Y-%m-%d")
        except ValueError:
            raise ValueError("Confira a data de encerramento.") from None
        ends = int(day.replace(hour=23, minute=59, second=59, tzinfo=BRT).timestamp())
        if ends > _now() + 730 * 86400:
            raise ValueError("Use um prazo de até dois anos.")
        data["ends_at"] = ends


def _publishable(c, db):
    """O que falta para publicar. Lista vazia: pode ir ao ar."""
    acc, cfg, missing = account(db, c["group_id"]), settings(db), []
    if len(c["story"]) < STORY_MIN:
        missing.append("Conte a história da campanha: para que é o dinheiro e como vai ser usado.")
    if c["ends_at"] and c["ends_at"] <= _now():
        missing.append("O prazo já passou. Escolha outra data.")
    if not (acc and acc["ready"]):
        missing.append("A igreja ainda não está liberada para receber.")
    if not ready(db, cfg):
        missing.append("A arrecadação ainda não foi aberta pela Bíblia de Bolso.")
    if db.execute("SELECT count(*) FROM fund_campaigns WHERE group_id=? AND status='aberta' AND id!=?", (c["group_id"], c["id"])).fetchone()[0] >= MAX_OPEN:
        missing.append(f"A igreja já tem {MAX_OPEN} campanhas abertas. Encerre uma antes.")
    return missing


def _form_page(g, c, error="", status=200, **extra):
    return render_template("fund_form.html", grp=g, c=c, categories=CATEGORIES, error=error, cover_hint=social.COVER_HINT, story_min=STORY_MIN, story_max=STORY_MAX,
                           goal_min=GOAL_MIN, money=money, section="igrejas", today=datetime.now(BRT).strftime("%Y-%m-%d"),
                           **{"editing": False, "missing": [], "locked": False, "fee_label": "", "updates": [], **extra}), status


def _cover(db, user, current=None):
    upload = request.files.get("capa")
    if upload and upload.filename:
        ids = social.save_photos(db, user["id"], [upload], 2000)
        return ids[0] if ids else current
    return current


@bp.route("/comunidade/g/<slug>/arrecadacao/nova", methods=["GET", "POST"])
@login_required
def campaign_new(slug):
    social.gate()
    db = get_db()
    user = current_user()
    g = _church_page(db, slug, user)
    data = {"title": "", "summary": "", "story": "", "category": "obra", "goal_text": "", "ends_text": "", "cover_media": None}
    if request.method == "POST":
        data = _raw(request.form)
        try:
            _check(data)
            if db.execute("SELECT count(*) FROM fund_campaigns WHERE group_id=? AND created>?", (g["id"], _now() - 86400)).fetchone()[0] >= CREATED_PER_DAY:
                raise ValueError("Já foram criadas campanhas demais hoje. Tente amanhã.")
            with db:
                now = _now()
                cid = db.execute("""INSERT INTO fund_campaigns(group_id,title,summary,story,category,goal_cents,cover_media,ends_at,created_by,created,updated)
                                    VALUES(?,?,?,?,?,?,?,?,?,?,?)""", (g["id"], data["title"], data["summary"], data["story"], data["category"], data["goal_cents"],
                                                                     _cover(db, user), data["ends_at"], user["id"], now, now)).lastrowid
                staff.log(db, g["id"], user, "campanha_criada", data["title"])
        except ValueError as problem:
            return _form_page(g, data, str(problem), 400)
        flash("Rascunho salvo. Confira tudo e publique quando estiver pronto.")
        return redirect(url_for("social.campaign_edit", campaign_id=cid), code=303)
    return _form_page(g, data)


def _paid_count(db, campaign_id):
    return db.execute("SELECT count(*) FROM fund_donations WHERE campaign_id=? AND status IN ('paid','refunded')", (campaign_id,)).fetchone()[0]


@bp.route("/comunidade/campanha/<int:campaign_id>/editar", methods=["GET", "POST"])
@login_required
def campaign_edit(campaign_id):
    social.gate()
    db = get_db()
    user = current_user()
    c = _campaign(db, campaign_id, user, edit=True)
    g = db.execute("SELECT * FROM groups WHERE id=?", (c["group_id"],)).fetchone()
    c["goal_text"] = f"{c['goal_cents'] / 100:,.2f}".translate(str.maketrans(",.", ".,"))
    c["ends_text"] = datetime.fromtimestamp(c["ends_at"], BRT).strftime("%Y-%m-%d") if c["ends_at"] else ""
    locked = _paid_count(db, campaign_id) > 0       # quem já contribuiu deu para esta finalidade: título e tema não mudam mais
    cfg = settings(db)
    extra = {"editing": True, "locked": locked, "updates": _updates(db, campaign_id),
             "fee_label": c["fee_label"] if c["published"] else fee_text(cfg["fee_bps"], cfg["fee_fixed"]),
             "fee_seen": f"{cfg['fee_bps']}-{cfg['fee_fixed']}", "fee_example": fee_of(10000, cfg["fee_bps"], cfg["fee_fixed"])}
    if request.method == "GET":
        return _form_page(g, c, missing=_publishable(c, db), **extra)
    action, here = request.form.get("acao", "salvar"), redirect(url_for("social.campaign_edit", campaign_id=campaign_id), code=303)
    if action in ("salvar", "publicar"):
        if c["status"] == "encerrada":
            abort(409)
        data = _raw(request.form, c)
        if locked:
            data["title"], data["category"] = c["title"], c["category"]
        try:
            _check(data)
            if c["status"] != "rascunho" and len(data["story"]) < STORY_MIN:
                raise ValueError("A campanha já foi publicada. Mantenha a história, com o uso que será feito do dinheiro.")
            with db:
                data["cover_media"] = _cover(db, user, c["cover_media"])
                db.execute("""UPDATE fund_campaigns SET title=?, summary=?, story=?, category=?, goal_cents=?, cover_media=?, ends_at=?, updated=? WHERE id=?""",
                           (data["title"], data["summary"], data["story"], data["category"], data["goal_cents"], data["cover_media"], data["ends_at"], _now(), campaign_id))
        except ValueError as problem:
            return _form_page(g, data, str(problem), 400, missing=_publishable(c, db), **extra)
        if action == "publicar" and c["status"] == "rascunho":
            missing = _publishable(data, db)
            if missing:
                return _form_page(g, data, "O rascunho foi salvo, mas ainda não dá para publicar. " + missing[0], 400, missing=missing, **extra)
            if request.form.get("taxa_ok") != "1" or request.form.get("taxa_vista") != f"{cfg['fee_bps']}-{cfg['fee_fixed']}":
                return _form_page(g, data, "Confirme que a igreja está de acordo com a taxa antes de publicar.", 400, missing=[], **extra)
            with db:
                now = _now()
                if db.execute("UPDATE fund_campaigns SET status='aberta', published=?, updated=?, fee_bps=?, fee_fixed=? WHERE id=? AND status='rascunho'",
                              (now, now, cfg["fee_bps"], cfg["fee_fixed"], campaign_id)).rowcount:
                    staff.log(db, g["id"], user, "campanha_publicada", data["title"])
                    staff.autopost(db, g["id"], "campanha", user["id"], data["summary"] or f"Nova campanha: {data['title']}", campaign_id=campaign_id)
            flash("Campanha no ar. Compartilhe o link com a igreja.")
            return redirect(url_for("social.campaign", campaign_id=campaign_id), code=303)
        flash("Campanha salva.")
        return here
    moves = {"pausar": ("aberta", "pausada", "Campanha pausada. Ela continua visível, mas não recebe contribuições."),
             "retomar": ("pausada", "aberta", "Campanha aberta de novo."),
             "encerrar": (None, "encerrada", "Campanha encerrada. Continue publicando novidades para mostrar o resultado.")}
    if action in moves:
        old, new, message = moves[action]
        if action == "retomar":
            missing = _publishable(c, db)
            if missing:
                return _form_page(g, c, missing[0], 400, missing=missing, **extra)
        with db:
            done = db.execute(f"UPDATE fund_campaigns SET status=?, updated=?, closed=CASE WHEN ?='encerrada' THEN ? ELSE closed END WHERE id=? AND status "
                              f"{'=?' if old else 'IN (?,?)'}", (new, _now(), new, _now(), campaign_id, *((old,) if old else ("aberta", "pausada")))).rowcount
            if done:
                staff.log(db, g["id"], user, {"pausar": "campanha_pausada", "retomar": "campanha_retomada", "encerrar": "campanha_encerrada"}[action], c["title"])
        flash(message if done else "Esta campanha já tinha mudado de situação.")
        return here
    if action == "apagar":
        if c["status"] != "rascunho" or db.execute("SELECT 1 FROM fund_donations WHERE campaign_id=? LIMIT 1", (campaign_id,)).fetchone():
            abort(409)                         # campanha que já foi ao ar não some: encerra
        with db:
            db.execute("DELETE FROM fund_campaigns WHERE id=? AND status='rascunho'", (campaign_id,))
            staff.log(db, g["id"], user, "campanha_apagada", c["title"])
        flash("Rascunho apagado.")
        return redirect(url_for("social.church_fund", slug=g["slug"]), code=303)
    abort(400)


@bp.post("/comunidade/campanha/<int:campaign_id>/novidade")
@login_required
def campaign_update(campaign_id):
    """Prestação de contas: a igreja conta o que já foi feito. Vale também depois de encerrar."""
    social.gate()
    db = get_db()
    user = current_user()
    c = _campaign(db, campaign_id, user, edit=True)
    back = redirect(url_for("social.campaign", campaign_id=campaign_id) + "#novidades", code=303)
    if c["status"] == "rascunho":
        abort(409)
    drop = request.form.get("apagar", type=int)
    if drop:
        with db:
            if db.execute("DELETE FROM fund_updates WHERE id=? AND campaign_id=?", (drop, campaign_id)).rowcount:
                staff.log(db, c["group_id"], user, "campanha_novidade_apagada", c["title"])
        return back
    body = social._text(request.form.get("body"), 1500)
    if len(body) < 10:
        flash("Escreva o que há de novo na campanha.")
        return back
    if db.execute("SELECT count(*) FROM fund_updates WHERE campaign_id=?", (campaign_id,)).fetchone()[0] >= MAX_UPDATES:
        flash(f"Esta campanha já tem {MAX_UPDATES} novidades. Apague uma antiga antes.")
        return back
    upload = request.files.get("foto")
    try:
        with db:
            photo = social.save_photos(db, user["id"], [upload]) if upload and upload.filename else []
            db.execute("INSERT INTO fund_updates(campaign_id,body,media_id,created_by,created) VALUES(?,?,?,?,?)",
                       (campaign_id, body, photo[0] if photo else None, user["id"], _now()))
            staff.log(db, c["group_id"], user, "campanha_novidade", c["title"])
    except ValueError as problem:
        flash(str(problem))
        return back
    flash("Novidade publicada.")
    return back


# Sem o id: ele é o código que abre a página de quem contribuiu.
_GIFTS = f"""SELECT amount_cents, amount_cents-refunded_cents AS kept, {_FEE_NET} AS fee, refunded_cents, disputed_cents, status, paid_at, simulated,
             CASE WHEN name_mode IN ('igreja','publico') THEN name ELSE '' END AS name FROM fund_donations
             WHERE campaign_id=? AND livemode=? AND status IN ('paid','refunded') ORDER BY paid_at DESC"""


def _stamp(value):
    return datetime.fromtimestamp(value, BRT).strftime("%d/%m/%Y %H:%M") if value else ""


@bp.get("/comunidade/campanha/<int:campaign_id>/contribuicoes")
@login_required
def campaign_gifts(campaign_id):
    """Contribuições para a tesouraria. Nome só de quem deixou, e-mail nunca. ?formato=csv baixa a planilha."""
    social.gate()
    db = get_db()
    user = current_user()
    c = _campaign(db, campaign_id, user, edit=True)
    if request.args.get("formato") == "csv":
        out = io.StringIO()
        writer = csv.writer(out, delimiter=";")
        writer.writerow(["data", "nome", "valor", "reembolsado", "contestado", "taxa", "para a igreja"])
        number = lambda cents: f"{cents / 100:.2f}".replace(".", ",")
        for r in db.execute(_GIFTS, (campaign_id, _mode())):
            writer.writerow([_stamp(r["paid_at"]), _sheet(r["name"] or "Anônimo"), number(r["amount_cents"]), number(r["refunded_cents"]), number(r["disputed_cents"]),
                             number(r["fee"]), number(r["kept"] - r["fee"])])
        return Response("\ufeff" + out.getvalue(), mimetype="text/csv", headers={
            "Content-Disposition": f'attachment; filename="contribuicoes-campanha-{campaign_id}.csv"', "Cache-Control": "no-store"})
    rows = [dict(r, when=_stamp(r["paid_at"]), net=r["kept"] - r["fee"]) for r in db.execute(_GIFTS + " LIMIT 300", (campaign_id, _mode()))]
    totals = db.execute(f"""SELECT COALESCE(SUM(amount_cents-refunded_cents),0) AS gross, COALESCE(SUM({_FEE_NET}),0) AS fees, count(*) AS n FROM fund_donations
                            WHERE campaign_id=? AND livemode=? AND status IN ('paid','refunded')""", (campaign_id, _mode())).fetchone()
    g = db.execute("SELECT * FROM groups WHERE id=?", (c["group_id"],)).fetchone()
    return render_template("fund_gifts.html", grp=g, c=c, rows=rows, totals={"gross": totals["gross"], "fees": totals["fees"], "net": totals["gross"] - totals["fees"], "n": totals["n"]},
                           money=money, section="igrejas")


def _sheet(text):
    """Planilha não pode executar um nome que começa com =, +, - ou @."""
    return "'" + text if text[:1] in "=+-@\t\r" else text


def blocks_deletion(db, user_id):
    """O responsável por uma igreja com campanha no ar encerra antes de apagar a conta: apagar levaria a página junto."""
    return db.execute("""SELECT 1 FROM fund_campaigns c JOIN groups g ON g.id=c.group_id WHERE g.owner_id=? AND c.status IN ('aberta','pausada') LIMIT 1""",
                      (user_id,)).fetchone() is not None


def forget_donor(db, user_id):
    """Conta apagada: o registro financeiro fica, mas sem nome nem e-mail, e o nome sai da campanha. Dentro da transação da exclusão."""
    db.execute("UPDATE fund_donations SET name='', name_mode='anonimo', email='' WHERE user_id=?", (user_id,))


def close_all(db, group_id):
    """Igreja encerrada: as campanhas dela encerram junto. Dentro de uma transação."""
    db.execute("UPDATE fund_campaigns SET status='encerrada', closed=?, updated=? WHERE group_id=? AND status IN ('aberta','pausada')", (_now(), _now(), group_id))


# ───────── painel do dono
def _margin(cfg, amounts=(2000, 5000, 10000, 50000)):
    """O que sobra da taxa depois da tarifa estimada da Stripe, por valor de contribuição."""
    out = []
    for amount in amounts:
        fee = fee_of(amount, cfg["fee_bps"], cfg["fee_fixed"])
        cost = fee_of(amount, cfg["cost_bps"], cfg["cost_fixed"])
        out.append({"amount": amount, "fee": fee, "church": amount - fee, "cost": cost, "left": fee - cost})
    return out


@admin_bp.route("/ademir/arrecadacao", methods=["GET", "POST"])
@admin_required
def admin():
    db = get_db()
    if request.method == "POST":
        return _admin_post(db)
    cfg, mode = settings(db), _mode()
    from billing import _configured
    t = db.execute(f"""SELECT count(*) AS n, COALESCE(SUM(amount_cents-refunded_cents),0) AS gross, COALESCE(SUM({_FEE_NET}),0) AS fees,
                       COALESCE(SUM(disputed_cents),0) AS disputed, COALESCE(SUM(refunded_cents),0) AS refunded,
                       COALESCE(SUM((amount_cents*? + 5000)/10000 + ?),0) AS cost
                       FROM fund_donations WHERE livemode=? AND status IN ('paid','refunded')""", (cfg["cost_bps"], cfg["cost_fixed"], mode)).fetchone()
    accounts = [dict(r, ready=_account_ready(r), label=ACCOUNT_STATUS[r["status"]], cnpj_label=show_cnpj(r["cnpj"])) for r in db.execute(
        """SELECT a.*, g.name AS church_name, g.slug, cp.city, cp.uf, cp.created AS church_created,
           (SELECT count(*) FROM church_members m WHERE m.group_id=a.group_id AND m.status='ativo') AS members
           FROM fund_accounts a JOIN groups g ON g.id=a.group_id JOIN church_profiles cp ON cp.group_id=a.group_id
           ORDER BY a.status!='pendente', a.created DESC LIMIT 100""")]
    campaigns = [_view(r) for r in db.execute(f"{_select()} WHERE c.status!='rascunho' ORDER BY c.published DESC LIMIT 100")]
    gifts = [dict(r, when=_stamp(r["paid_at"] or r["created"])) for r in db.execute(
        f"SELECT *, {_FEE_NET} AS fee_net FROM fund_donations WHERE livemode=? AND status!='cancelled' ORDER BY created DESC LIMIT 100", (mode,))]
    amounts = sorted({cfg["min_cents"], *(a for a in (2000, 5000, 10000, 50000) if cfg["min_cents"] < a <= cfg["max_cents"])})   # o menor valor é onde a taxa mais falha
    return render_template("admin_fund.html", cfg=cfg, ready=ready(db, cfg), configured=_configured(), live=bool(mode), simulated=simulated(),
                           totals=dict(t, church=t["gross"] - t["fees"], left=t["fees"] - t["cost"] - t["disputed"]), margin=_margin(cfg, amounts), accounts=accounts,
                           campaigns=campaigns, gifts=gifts, fee_label=fee_text(cfg["fee_bps"], cfg["fee_fixed"]), money=money)


def _fixed(text):
    """Valor fixo em reais: vazio ou zero vale 0; texto que não é valor, ou acima do teto, volta None em vez de virar 0 calado."""
    text = (text or "").strip()
    value = 0 if re.fullmatch(r"(R\$)?\s*(0+([.,]0*)?)?", text) else _cents(text)
    return value if value is not None and value <= FEE_FIXED_MAX else None


def _admin_post(db):
    action, form = request.form.get("acao"), request.form
    def done(message, anchor=""):
        flash(message)
        return redirect(url_for("fundraising.admin") + anchor, code=303)
    if action == "salvar":
        raw = (form.get("fee_percent") or "").strip()
        fee, fixed = _bps(raw) if raw else None, _fixed(form.get("fee_fixed"))
        cost, cost_fixed = _bps(form.get("cost_percent")), _fixed(form.get("cost_fixed"))
        low, high = _cents(form.get("min")), _cents(form.get("max"))
        if raw and fee is None:
            return done(f"Informe a taxa como percentual, de 0 a {FEE_BPS_MAX // 100}, por exemplo 5 ou 4,99.")
        if fixed is None or cost is None or cost_fixed is None:
            return done("Confira o valor fixo da taxa e a tarifa da Stripe.")
        if not low or not high or low < 100 or high > 5_000_000 or low + fixed >= high or fixed >= low:
            return done("Confira o menor e o maior valor de contribuição. O menor precisa ser maior que a taxa fixa.")
        if fee_of(low, fee, fixed) >= low:
            return done("No menor valor de contribuição, a taxa levaria tudo. Aumente o menor valor ou reduza a taxa.")
        if form.get("enabled") and fee is None:
            return done("Defina a taxa antes de abrir a arrecadação.")
        values = {"enabled": "1" if form.get("enabled") else "0", "fee_bps": "" if fee is None else str(fee), "fee_fixed": str(fixed),
                  "min_cents": str(low), "max_cents": str(high), "cost_bps": str(cost), "cost_fixed": str(cost_fixed)}
        with db:
            for key, value in values.items():
                db.execute("INSERT INTO fund_settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, value))
        return done("Configuração salva. A taxa nova vale para as próximas campanhas publicadas.")
    if action in ("conta_aprovar", "conta_recusar", "conta_suspender"):
        gid = form.get("group", type=int)
        reason = social._text(form.get("reason"), 300)
        new, old = {"conta_aprovar": ("aprovada", ("pendente", "suspensa")), "conta_recusar": ("recusada", ("pendente",)),
                    "conta_suspender": ("suspensa", ("aprovada",))}[action]
        if new != "aprovada" and len(reason) < 5:
            return done("Escreva o motivo. A igreja vai ler.", "#igrejas")
        seen = form.get("visto", type=int)      # a igreja pode ter trocado o CNPJ depois que o dono abriu a tela
        if seen and db.execute("SELECT 1 FROM fund_accounts WHERE group_id=? AND created!=?", (gid, seen)).fetchone():
            return done("A igreja mudou o pedido enquanto você analisava. Confira os dados de novo.", "#igrejas")
        with db:
            changed = db.execute(f"UPDATE fund_accounts SET status=?, reason=?, decided=? WHERE group_id=? AND status IN ({','.join('?' * len(old))})",
                                 (new, "" if new == "aprovada" else reason, _now(), gid, *old)).rowcount
            owner = db.execute("SELECT owner_id FROM groups WHERE id=?", (gid,)).fetchone()
            if changed and owner:
                friends.notify(db, owner["owner_id"], "arrecadacao_ok" if new == "aprovada" else "arrecadacao_nao", None, gid)
        return done({"aprovada": "Igreja liberada para arrecadar.", "recusada": "Pedido recusado.", "suspensa": "Recebimento suspenso. As campanhas pararam de receber."}[new]
                    if changed else "Este pedido já tinha mudado de situação.", "#igrejas")
    if action in ("campanha_bloquear", "campanha_liberar"):
        reason = social._text(form.get("reason"), 300)
        if action == "campanha_bloquear" and len(reason) < 5:
            return done("Escreva o motivo. A igreja vai ler.", "#campanhas")
        with db:
            db.execute("UPDATE fund_campaigns SET hidden=?, hidden_reason=? WHERE id=?",
                       (int(action == "campanha_bloquear"), reason if action == "campanha_bloquear" else "", form.get("campaign", type=int)))
        return done("Campanha retirada do ar." if action == "campanha_bloquear" else "Campanha de volta ao ar.", "#campanhas")
    if action == "reembolsar":
        return done(_refund(db, form.get("donation", "")), "#contribuicoes")
    abort(400)


def _refund(db, donation_id):
    """Devolve o valor inteiro a quem contribuiu: a Stripe busca a parte da igreja e a taxa volta junto."""
    from billing import StripeUnavailable, _stripe
    row = db.execute("SELECT * FROM fund_donations WHERE id=? AND livemode=?", (donation_id, _mode())).fetchone()
    if row is None or row["status"] != "paid" or row["disputed_cents"] or row["refunded_cents"]:
        return "Só dá para reembolsar por aqui uma contribuição paga, sem reembolso nem contestação."
    tries = [r["status"] for r in db.execute("SELECT status FROM fund_adjustments WHERE donation_id=? AND kind='refund'", (row["id"],))]
    if any(status in ("pending", "requires_action") for status in tries):
        return "O reembolso já foi pedido. O valor sai do total quando a Stripe confirmar."
    if row["simulated"]:
        with db:
            _adjust(db, "sim-" + row["id"], row["id"], "refund", row["amount_cents"], "succeeded", _now())
        return "Reembolso simulado."
    if not row["payment_intent"]:
        return "Ainda falta a confirmação da Stripe para esta contribuição."
    try:
        result = _stripe("refunds", {"payment_intent": row["payment_intent"], "reverse_transfer": "true", "refund_application_fee": "true",
                                     "metadata[fund_donation]": row["id"]}, idem=f"fund-refund-{row['id']}-{len(tries)}")      # reembolso que falhou pede chave nova
    except StripeUnavailable:
        return "A Stripe não aceitou o reembolso agora. Confira o pagamento no painel dela."
    with db:
        _adjust(db, result["id"], row["id"], "refund", int(result.get("amount") or 0), result.get("status") or "pending", int(result.get("created") or _now()))
    return "Reembolso feito." if result.get("status") == "succeeded" else "Reembolso pedido. O valor sai do total quando a Stripe confirmar."
