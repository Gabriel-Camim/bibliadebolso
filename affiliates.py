"""Cupons de desconto e programa de afiliados.

Fluxo:
  1. O dono cria cupons em /ademir/cupons. Cada cupom é espelhado na Stripe com o
     mesmo código, e é a Stripe que aplica o desconto e impede o uso além do limite.
  2. Quem entra em /afiliados recebe um link /r/CODIGO e um cupom próprio para
     indicar. O visitante que chega pelo link ganha o cupom automaticamente.
  3. Cada fatura paga de um indicado gera uma comissão. Estornos e contestações
     geram comissões negativas, então o saldo sempre acompanha a receita líquida.
  4. O dono marca o pagamento (PIX) e o saldo pago deixa de aparecer como pendente.

As funções on_* são chamadas por billing.py dentro da mesma transação do evento
da Stripe. Sem cupom ou afiliado envolvido, elas não fazem nada.
"""
import functools
import re
import secrets
import sqlite3
import time
import unicodedata
from datetime import date, datetime, timedelta, timezone

from flask import (Blueprint, abort, current_app, flash, g, redirect, render_template, request,
                   session, url_for)

from accounts import admin_required, current_user, login_required
from core import get_db

bp = Blueprint("affiliates", __name__)
BRASILIA = timezone(timedelta(hours=-3))
DEFAULT_RATE = 20          # % de comissão sobre cada fatura paga
WELCOME_PERCENT = 10       # % do cupom próprio criado para cada afiliado
MIN_PAYOUT_CENTS = 5000    # saldo mínimo para o pagamento
CODE_RE = re.compile(r"^[A-Z0-9]{3,20}$")


def init_affiliates(db):
    """Aditivo. Excluir a conta do afiliado preserva o histórico financeiro."""
    db.executescript("""
        CREATE TABLE IF NOT EXISTS coupons (
            code TEXT PRIMARY KEY,
            percent_off INTEGER NOT NULL CHECK(percent_off BETWEEN 1 AND 100),
            duration TEXT NOT NULL CHECK(duration IN ('once','repeating','forever')),
            months INTEGER,
            max_uses INTEGER,
            uses INTEGER NOT NULL DEFAULT 0,
            expires_day TEXT,
            active INTEGER NOT NULL DEFAULT 1,
            affiliate_id INTEGER,
            synced_test INTEGER NOT NULL DEFAULT 0,
            synced_live INTEGER NOT NULL DEFAULT 0,
            created_day TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS affiliates (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER UNIQUE REFERENCES users(id) ON DELETE SET NULL,
            code TEXT NOT NULL UNIQUE,
            rate_percent INTEGER NOT NULL DEFAULT 20,
            clicks INTEGER NOT NULL DEFAULT 0,
            pix_key TEXT NOT NULL DEFAULT '',
            active INTEGER NOT NULL DEFAULT 1,
            created_day TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS affiliate_referrals (
            user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
            affiliate_id INTEGER NOT NULL REFERENCES affiliates(id),
            created_day TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS coupon_redemptions (
            order_id TEXT PRIMARY KEY,
            code TEXT NOT NULL,
            user_id INTEGER,
            affiliate_id INTEGER,
            redeemed INTEGER NOT NULL DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS affiliate_payouts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            affiliate_id INTEGER NOT NULL REFERENCES affiliates(id),
            amount_cents INTEGER NOT NULL,
            created INTEGER NOT NULL,
            note TEXT NOT NULL DEFAULT ''
        );
        CREATE TABLE IF NOT EXISTS affiliate_commissions (
            id TEXT PRIMARY KEY,
            affiliate_id INTEGER NOT NULL REFERENCES affiliates(id),
            order_id TEXT NOT NULL,
            amount_cents INTEGER NOT NULL,
            created INTEGER NOT NULL,
            payout_id INTEGER REFERENCES affiliate_payouts(id)
        );
        CREATE INDEX IF NOT EXISTS commission_affiliate ON affiliate_commissions(affiliate_id, created);
    """)
    # Escopo do cupom: assinatura (padrão, comportamento anterior), loja ou todos.
    columns = {row[1] for row in db.execute("PRAGMA table_info(coupons)")}
    if "scope" not in columns:
        db.execute("ALTER TABLE coupons ADD COLUMN scope TEXT NOT NULL DEFAULT 'assinatura'")
    # Afiliados cadastrados pela administração não precisam ter conta no site.
    have = {row[1] for row in db.execute("PRAGMA table_info(affiliates)")}
    for name, ddl in {"name": "TEXT NOT NULL DEFAULT ''", "email": "TEXT NOT NULL DEFAULT ''", "phone": "TEXT NOT NULL DEFAULT ''",
                      "handle": "TEXT NOT NULL DEFAULT ''", "platform": "TEXT NOT NULL DEFAULT ''",
                      "followers": "INTEGER NOT NULL DEFAULT 0", "notes": "TEXT NOT NULL DEFAULT ''",
                      "commission_months": "INTEGER NOT NULL DEFAULT 0",    # 0 = comissão em toda fatura paga
                      "origin": "TEXT NOT NULL DEFAULT 'conta'"}.items():
        if name not in have:
            db.execute(f"ALTER TABLE affiliates ADD COLUMN {name} {ddl}")


def today():
    return datetime.now(BRASILIA).date()


# ───────────────────────── Cupons ─────────────────────────

def normalize(code):
    code = unicodedata.normalize("NFKD", code or "").encode("ascii", "ignore").decode().upper()
    return re.sub(r"[^A-Z0-9]", "", code)


def get_coupon(code):
    return get_db().execute("SELECT * FROM coupons WHERE code=?", (normalize(code),)).fetchone()


def _mode_column():
    from billing import _live_mode
    return "synced_live" if _live_mode() else "synced_test"


def validate(coupon, user=None, scope="assinatura"):
    """Devolve (ok, motivo). O texto serve para mostrar ao cliente.

    scope="loja" vale para a Bíblia NFC: o desconto é calculado pelo site, então
    o cupom não precisa existir na Stripe.
    """
    if coupon is None or not coupon["active"]:
        return False, "Este cupom não existe ou foi desativado."
    if coupon["expires_day"] and today().isoformat() > coupon["expires_day"]:
        return False, "Este cupom expirou."
    if coupon["max_uses"] is not None and coupon["uses"] >= coupon["max_uses"]:
        return False, "Este cupom atingiu o limite de usos."
    allowed = coupon["scope"] if "scope" in coupon.keys() else "assinatura"
    if allowed not in (scope, "todos"):
        return False, "Este cupom não vale para " + ("a loja." if scope == "loja" else "a assinatura.")
    if scope != "loja" and not coupon[_mode_column()]:
        return False, "Este cupom ainda não está disponível para pagamento."
    if user and coupon["affiliate_id"]:
        owner = get_db().execute("SELECT user_id FROM affiliates WHERE id=?", (coupon["affiliate_id"],)).fetchone()
        if owner and owner["user_id"] == user["id"]:
            return False, "Você não pode usar o seu próprio cupom de afiliado."
    return True, ""


def describe(coupon):
    text = f"{coupon['percent_off']}% de desconto"
    if "scope" in coupon.keys() and coupon["scope"] == "loja":
        return text + " na Bíblia NFC"
    if coupon["duration"] == "once":
        return text + " na primeira mensalidade"
    if coupon["duration"] == "repeating":
        return text + f" por {coupon['months']} meses"
    return text + " em todas as mensalidades"


def discounted_first_month(price_cents, coupon):
    return price_cents - round(price_cents * coupon["percent_off"] / 100)


def session_coupon(user=None):
    """Cupom guardado na sessão, já revalidado. Cupom inválido é esquecido."""
    code = session.get("coupon")
    if not code:
        return None
    coupon = get_coupon(code)
    ok, _ = validate(coupon, user)
    if not ok:
        session.pop("coupon", None)
        return None
    return coupon


def sync_coupon(code):
    """Cria o cupom na Stripe com o mesmo código. Devolve True se já existe ou foi criado."""
    from billing import StripeUnavailable, _configured, _live_mode, _stripe
    coupon = get_coupon(code)
    if coupon is None or not _configured():
        return False
    try:
        try:
            _stripe("coupons/" + coupon["code"])
        except StripeUnavailable:
            fields = {"id": coupon["code"], "name": f"Cupom {coupon['code']}",
                      "percent_off": coupon["percent_off"], "duration": coupon["duration"]}
            if coupon["duration"] == "repeating":
                fields["duration_in_months"] = coupon["months"]
            if coupon["max_uses"] is not None:
                fields["max_redemptions"] = coupon["max_uses"]
            if coupon["expires_day"]:
                last = date.fromisoformat(coupon["expires_day"]) + timedelta(days=1)
                fields["redeem_by"] = int(datetime(last.year, last.month, last.day, tzinfo=BRASILIA).timestamp())
            _stripe("coupons", fields, idem="coupon-" + coupon["code"] + ("-live" if _live_mode() else "-test"))
    except StripeUnavailable:
        return False
    column = "synced_live" if _live_mode() else "synced_test"
    db = get_db()
    with db:
        db.execute(f"UPDATE coupons SET {column}=1 WHERE code=?", (coupon["code"],))
    return True


def checkout_coupon(db, user):
    """Usado por billing.checkout: devolve o cupom da sessão se ainda for válido."""
    return session_coupon(user)


def record_redemption(db, order_id, coupon, user_id):
    """Vincula o pedido ao cupom e, se houver dono, ao afiliado."""
    db.execute("""INSERT OR IGNORE INTO coupon_redemptions(order_id,code,user_id,affiliate_id)
                  VALUES(?,?,?,?)""", (order_id, coupon["code"], user_id, coupon["affiliate_id"]))


@bp.post("/cupom/aplicar")
def apply_coupon():
    code = normalize(request.form.get("code", ""))
    coupon = get_coupon(code) if code else None
    ok, reason = validate(coupon, current_user())
    if not code:
        flash("Digite o código do cupom.")
    elif ok:
        session["coupon"] = coupon["code"]
        flash(f"Cupom {coupon['code']} aplicado: {describe(coupon)}.", "toast")
    else:
        flash(reason)
    return redirect(url_for("billing.offer", verse_id=request.form.get("verse_id", type=int)), code=303)


@bp.post("/cupom/remover")
def remove_coupon():
    session.pop("coupon", None)
    return redirect(url_for("billing.offer", verse_id=request.form.get("verse_id", type=int)), code=303)


# ───────────────────────── Afiliados: link e atribuição ─────────────────────────

def _slug(name):
    base = unicodedata.normalize("NFKD", name or "").encode("ascii", "ignore").decode().upper()
    base = re.sub(r"[^A-Z0-9]", "", base.split(" ")[0] if " " in base.strip() else base)
    return (base or "AMIGO")[:10]


@bp.get("/r/<code>")
def referral(code):
    """Guarda a indicação na sessão e aplica o cupom do afiliado, se houver."""
    code = normalize(code)
    db = get_db()
    affiliate = db.execute("SELECT * FROM affiliates WHERE code=? AND active=1", (code,)).fetchone()
    if affiliate:
        # Só um contador agregado. Não guardamos IP nem quem clicou.
        with db:
            db.execute("UPDATE affiliates SET clicks=clicks+1 WHERE id=?", (affiliate["id"],))
        session["ref"] = affiliate["code"]
        coupon = get_coupon(code)
        if coupon and validate(coupon)[0]:
            session["coupon"] = coupon["code"]
    return redirect(url_for("reader"), code=303)


@bp.before_app_request
def attach_referral():
    """Associa quem acabou de entrar ao afiliado do link, uma única vez e sem pedidos anteriores."""
    # Arquivos públicos não tocam na sessão, para continuarem cacheáveis.
    if request.endpoint in {"static", "health", "billing.webhook", "fund_connect.webhook"}:
        return
    user = getattr(g, "user", None)
    code = session.get("ref") if user else None
    if not user or not code:
        return
    db = get_db()
    affiliate = db.execute("SELECT * FROM affiliates WHERE code=? AND active=1", (code,)).fetchone()
    session.pop("ref", None)
    if not affiliate or affiliate["user_id"] == user["id"]:
        return
    if db.execute("SELECT 1 FROM billing_orders WHERE user_id=? LIMIT 1", (user["id"],)).fetchone():
        return
    with db:
        db.execute("""INSERT INTO affiliate_referrals(user_id,affiliate_id,created_day) VALUES(?,?,?)
                      ON CONFLICT(user_id) DO NOTHING""", (user["id"], affiliate["id"], today().isoformat()))


# ───────────────────────── Ganchos de cobrança ─────────────────────────

def _affiliate_for_order(db, order_id):
    redemption = db.execute("SELECT affiliate_id, user_id FROM coupon_redemptions WHERE order_id=?",
                            (order_id,)).fetchone()
    if redemption and redemption["affiliate_id"]:
        return redemption["affiliate_id"]
    order = db.execute("SELECT user_id FROM billing_orders WHERE id=?", (order_id,)).fetchone()
    if not order or order["user_id"] is None:
        return None
    ref = db.execute("SELECT affiliate_id FROM affiliate_referrals WHERE user_id=?", (order["user_id"],)).fetchone()
    return ref["affiliate_id"] if ref else None


def _tolerant(function):
    """Instalações e testes que só têm a cobrança não precisam das tabelas de afiliados."""
    @functools.wraps(function)
    def wrapper(*args, **kwargs):
        try:
            return function(*args, **kwargs)
        except sqlite3.OperationalError as error:
            if "no such table" not in str(error):
                raise
    return wrapper


@_tolerant
def on_checkout_complete(db, order_id):
    """Conta o uso do cupom uma única vez, quando o checkout é concluído."""
    changed = db.execute("UPDATE coupon_redemptions SET redeemed=1 WHERE order_id=? AND redeemed=0",
                         (order_id,)).rowcount
    if changed:
        db.execute("""UPDATE coupons SET uses=uses+1 WHERE code=
                      (SELECT code FROM coupon_redemptions WHERE order_id=?)""", (order_id,))


def _commission(db, key, order_id, amount_cents, stamp):
    affiliate_id = _affiliate_for_order(db, order_id)
    if not affiliate_id:
        return
    affiliate = db.execute("SELECT rate_percent, commission_months FROM affiliates WHERE id=?", (affiliate_id,)).fetchone()
    if not affiliate or not amount_cents:
        return
    if affiliate["commission_months"] and key.startswith("invoice/") and amount_cents > 0:
        # Limite opcional de meses de comissão por assinatura indicada.
        paid = db.execute("""SELECT count(*) FROM affiliate_commissions WHERE affiliate_id=? AND order_id=? AND id LIKE 'invoice/%'
                             AND amount_cents>0 AND id!=?""", (affiliate_id, order_id, key)).fetchone()[0]
        if paid >= affiliate["commission_months"]:
            return
    cents = round(amount_cents * affiliate["rate_percent"] / 100)
    if cents:
        db.execute("""INSERT OR IGNORE INTO affiliate_commissions(id,affiliate_id,order_id,amount_cents,created)
                      VALUES(?,?,?,?,?)""", (key, affiliate_id, order_id, cents, stamp))


@_tolerant
def on_invoice_paid(db, order_id, invoice, amount_cents, stamp=None):
    _commission(db, "invoice/" + invoice, order_id, amount_cents, stamp or int(time.time()))


@_tolerant
def on_adjustment(db, order_id, key, amount_cents, status, stamp):
    """Reembolsos e contestações bem-sucedidos reduzem a comissão do afiliado."""
    if status in {"pending", "requires_action", "failed", "canceled"} or not amount_cents:
        return
    _commission(db, "adjustment/" + key, order_id, amount_cents, stamp)


def session_affiliate_id():
    """Afiliado do link /r/ guardado na sessão, ou o que indicou a conta logada."""
    db = get_db()
    code = session.get("ref")
    if code:
        row = db.execute("SELECT id FROM affiliates WHERE code=? AND active=1", (code,)).fetchone()
        if row:
            return row["id"]
    user = current_user()
    if user:
        row = db.execute("SELECT affiliate_id FROM affiliate_referrals WHERE user_id=?", (user["id"],)).fetchone()
        if row:
            return row["affiliate_id"]
    return None


def _shop_percent(db):
    row = db.execute("SELECT value FROM shop_settings WHERE key='affiliate_shop_pct'").fetchone()
    try:
        return int(row["value"]) if row else 10
    except ValueError:
        return 10


@_tolerant
def on_shop_paid(db, order, stamp):
    """Comissão sobre o valor dos produtos (sem frete) de um pedido pago da loja."""
    if not order["affiliate_id"]:
        return
    affiliate = db.execute("SELECT user_id,active FROM affiliates WHERE id=?", (order["affiliate_id"],)).fetchone()
    if not affiliate or not affiliate["active"] or (order["user_id"] and affiliate["user_id"] == order["user_id"]):
        return
    base = order["subtotal"] - order["discount"] - order["pix_discount"]
    cents = round(base * _shop_percent(db) / 100)
    if cents > 0:
        db.execute("""INSERT OR IGNORE INTO affiliate_commissions(id,affiliate_id,order_id,amount_cents,created)
                      VALUES(?,?,?,?,?)""", ("shop/" + order["id"], order["affiliate_id"], "shop:" + order["id"], cents, stamp))


@_tolerant
def on_shop_refund(db, order, stamp):
    row = db.execute("SELECT affiliate_id,amount_cents FROM affiliate_commissions WHERE id=?",
                     ("shop/" + order["id"],)).fetchone()
    if row:
        db.execute("""INSERT OR IGNORE INTO affiliate_commissions(id,affiliate_id,order_id,amount_cents,created)
                      VALUES(?,?,?,?,?)""", ("shop-refund/" + order["id"], row["affiliate_id"], "shop:" + order["id"],
                                             -row["amount_cents"], stamp))


# ───────────────────────── Painel do afiliado ─────────────────────────

def _affiliate_row(user_id):
    return get_db().execute("SELECT * FROM affiliates WHERE user_id=?", (user_id,)).fetchone()


def _balance(db, affiliate_id):
    pending = db.execute("SELECT coalesce(sum(amount_cents),0) FROM affiliate_commissions "
                         "WHERE affiliate_id=? AND payout_id IS NULL", (affiliate_id,)).fetchone()[0]
    paid = db.execute("SELECT coalesce(sum(amount_cents),0) FROM affiliate_payouts WHERE affiliate_id=?",
                      (affiliate_id,)).fetchone()[0]
    return pending, paid


@bp.route("/afiliados", methods=["GET", "POST"])
@login_required
def dashboard():
    user = current_user()
    db = get_db()
    affiliate = _affiliate_row(user["id"])
    if request.method == "POST":
        if user["disabled"]:
            abort(403)
        if affiliate is None and request.form.get("accept") == "on":
            for _ in range(20):
                code = _slug(user["name"]) + str(secrets.randbelow(900) + 100)
                if not db.execute("SELECT 1 FROM affiliates WHERE code=?", (code,)).fetchone() and \
                        not db.execute("SELECT 1 FROM coupons WHERE code=?", (code,)).fetchone():
                    break
            with db:
                cursor = db.execute("""INSERT INTO affiliates(user_id,code,rate_percent,created_day)
                                       VALUES(?,?,?,?)""", (user["id"], code, DEFAULT_RATE, today().isoformat()))
                db.execute("""INSERT INTO coupons(code,percent_off,duration,affiliate_id,created_day,scope)
                              VALUES(?,?,'once',?,?,'todos')""", (code, WELCOME_PERCENT, cursor.lastrowid, today().isoformat()))
            sync_coupon(code)
            flash("Você agora é afiliado. Seu link e seu cupom já estão prontos.", "toast")
        elif affiliate is not None and "pix_key" in request.form:
            pix = request.form.get("pix_key", "").strip()[:140]
            with db:
                db.execute("UPDATE affiliates SET pix_key=? WHERE id=?", (pix, affiliate["id"]))
            flash("Chave PIX salva.", "toast")
        elif affiliate is None:
            flash("Aceite as regras do programa para continuar.")
        return redirect(url_for("affiliates.dashboard"), code=303)
    if affiliate is None:
        return render_template("afiliados.html", affiliate=None, rate=DEFAULT_RATE, welcome=WELCOME_PERCENT,
                               minimum=MIN_PAYOUT_CENTS)
    signups = db.execute("SELECT count(*) FROM affiliate_referrals WHERE affiliate_id=?", (affiliate["id"],)).fetchone()[0]
    customers = db.execute("SELECT count(DISTINCT order_id) FROM affiliate_commissions "
                           "WHERE affiliate_id=? AND amount_cents>0", (affiliate["id"],)).fetchone()[0]
    pending, paid = _balance(db, affiliate["id"])
    recent = db.execute("SELECT amount_cents, created FROM affiliate_commissions WHERE affiliate_id=? "
                        "ORDER BY created DESC, rowid DESC LIMIT 12", (affiliate["id"],)).fetchall()
    coupon = db.execute("SELECT * FROM coupons WHERE affiliate_id=? ORDER BY code LIMIT 1", (affiliate["id"],)).fetchone()
    link = current_app.config["PUBLIC_BASE_URL"].rstrip("/") + url_for("affiliates.referral", code=affiliate["code"])
    return render_template("afiliados.html", affiliate=affiliate, signups=signups, customers=customers,
                           pending=pending, paid=paid, recent=recent, coupon=coupon, link=link,
                           rate=affiliate["rate_percent"], welcome=WELCOME_PERCENT, minimum=MIN_PAYOUT_CENTS,
                           describe=describe)


# ───────────────────────── Administração ─────────────────────────

@bp.route("/ademir/cupons", methods=["GET", "POST"])
@admin_required
def admin_coupons():
    db = get_db()
    if request.method == "POST":
        code = normalize(request.form.get("code", ""))
        try:
            percent = int(request.form.get("percent", ""))
            max_uses = int(request.form["max_uses"]) if request.form.get("max_uses", "").strip() else None
            months = int(request.form["months"]) if request.form.get("months", "").strip() else None
            expires = request.form.get("expires", "").strip() or None
            if expires:
                date.fromisoformat(expires)
        except (ValueError, KeyError):
            flash("Confira os números e a data informados.")
            return redirect(url_for("affiliates.admin_coupons"), code=303)
        duration = request.form.get("duration")
        if (not CODE_RE.match(code) or not 1 <= percent <= 100 or duration not in {"once", "repeating", "forever"}
                or (duration == "repeating" and not months) or (max_uses is not None and max_uses < 1)):
            flash("Use um código de 3 a 20 letras ou números, desconto de 1 a 100% e uma duração válida.")
            return redirect(url_for("affiliates.admin_coupons"), code=303)
        if db.execute("SELECT 1 FROM coupons WHERE code=?", (code,)).fetchone():
            flash("Já existe um cupom com este código.")
            return redirect(url_for("affiliates.admin_coupons"), code=303)
        with db:
            scope = request.form.get("scope") if request.form.get("scope") in {"assinatura", "loja", "todos"} else "assinatura"
            db.execute("""INSERT INTO coupons(code,percent_off,duration,months,max_uses,expires_day,created_day,scope)
                          VALUES(?,?,?,?,?,?,?,?)""",
                       (code, percent, duration, months if duration == "repeating" else None, max_uses, expires,
                        today().isoformat(), scope))
        flash(f"Cupom {code} criado." + ("" if sync_coupon(code) else " Falta sincronizar com a Stripe."))
        return redirect(url_for("affiliates.admin_coupons"), code=303)
    rows = db.execute("""SELECT c.*, a.code AS affiliate_code FROM coupons c
                         LEFT JOIN affiliates a ON a.id=c.affiliate_id ORDER BY c.created_day DESC, c.code""").fetchall()
    from billing import _live_mode
    return render_template("admin_cupons.html", coupons=rows, describe=describe, live=_live_mode(),
                           column="synced_live" if _live_mode() else "synced_test")


@bp.post("/ademir/cupons/<code>/<action>")
@admin_required
def admin_coupon_action(code, action):
    db = get_db()
    coupon = get_coupon(code)
    if coupon is None:
        abort(404)
    if action == "sincronizar":
        flash("Cupom sincronizado com a Stripe." if sync_coupon(coupon["code"]) else
              "Não foi possível sincronizar agora. Confira as chaves da Stripe.")
    elif action == "alternar":
        with db:
            db.execute("UPDATE coupons SET active=1-active WHERE code=?", (coupon["code"],))
        flash("Cupom " + ("ativado." if not coupon["active"] else "desativado."))
    else:
        abort(404)
    return redirect(url_for("affiliates.admin_coupons"), code=303)


PARTNER_PERCENT = 50       # desconto do cupom de parceiro na mensalidade
PARTNER_MONTHS = 3         # por quantos meses o desconto vale


def create_partner(db, *, name, email="", phone="", handle="", platform="", followers=0, code="", rate=DEFAULT_RATE,
                   percent=PARTNER_PERCENT, months=PARTNER_MONTHS, pix_key="", commission_months=0, notes=""):
    """Cadastra um afiliado sem exigir conta e cria o cupom dele (desconto por alguns meses na assinatura da IA).

    Devolve (id, código). O link /r/CÓDIGO aplica o cupom; quem assinar por ele gera comissão para este afiliado."""
    code = normalize(code) or (_slug(name) + str(secrets.randbelow(90) + 10))
    if not CODE_RE.match(code):
        raise ValueError("Use um código de 3 a 20 letras ou números.")
    if db.execute("SELECT 1 FROM affiliates WHERE code=?", (code,)).fetchone() or db.execute("SELECT 1 FROM coupons WHERE code=?", (code,)).fetchone():
        raise ValueError("Já existe um afiliado ou cupom com este código.")
    if not 1 <= percent <= 100 or not 1 <= months <= 36 or not 0 <= rate <= 80:
        raise ValueError("Confira desconto, meses e comissão.")
    user = db.execute("SELECT id FROM users WHERE lower(email)=lower(?)", (email,)).fetchone() if email else None
    if user and db.execute("SELECT 1 FROM affiliates WHERE user_id=?", (user["id"],)).fetchone():
        user = None
    with db:
        cursor = db.execute("""INSERT INTO affiliates(user_id,code,rate_percent,pix_key,created_day,name,email,phone,handle,platform,
                               followers,notes,commission_months,origin) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,'admin')""",
                            (user["id"] if user else None, code, rate, pix_key[:140], today().isoformat(), name[:120], email[:160],
                             phone[:30], handle[:60], platform[:30], max(0, followers), notes[:500], commission_months))
        db.execute("""INSERT INTO coupons(code,percent_off,duration,months,affiliate_id,created_day,scope)
                      VALUES(?,?,?,?,?,?,'assinatura')""", (code, percent, "repeating" if months > 1 else "once",
                                                           months if months > 1 else None, cursor.lastrowid, today().isoformat()))
    sync_coupon(code)
    return cursor.lastrowid, code


@bp.post("/ademir/afiliados/novo")
@admin_required
def admin_affiliate_create():
    form = request.form
    try:
        affiliate_id, code = create_partner(
            get_db(), name=form.get("name", "").strip(), email=form.get("email", "").strip(), phone=form.get("phone", "").strip(),
            handle=form.get("handle", "").strip().lstrip("@"), platform=form.get("platform", "").strip(),
            followers=int(form.get("followers") or 0), code=form.get("code", ""), rate=int(form.get("rate") or DEFAULT_RATE),
            percent=int(form.get("percent") or PARTNER_PERCENT), months=int(form.get("months") or PARTNER_MONTHS),
            pix_key=form.get("pix_key", "").strip(), commission_months=int(form.get("commission_months") or 0),
            notes=form.get("notes", "").strip())
    except ValueError as error:
        flash(str(error) if str(error) and not str(error).startswith("invalid literal") else "Confira os números informados.")
        return redirect(url_for("affiliates.admin_affiliates"), code=303)
    if not form.get("name", "").strip():
        flash("Informe o nome do afiliado.")
        return redirect(url_for("affiliates.admin_affiliates"), code=303)
    base = current_app.config.get("PUBLIC_BASE_URL", "").rstrip("/")
    flash(f"Afiliado cadastrado. Link: {base}/r/{code}  ·  cupom {code}")
    return redirect(url_for("affiliates.admin_affiliates"), code=303)


@bp.get("/ademir/afiliados")
@admin_required
def admin_affiliates():
    db = get_db()
    rows = db.execute("""SELECT a.*, coalesce(u.name, nullif(a.name,'')) AS display_name, coalesce(u.email, nullif(a.email,'')) AS display_email,
        (SELECT count(*) FROM affiliate_referrals r WHERE r.affiliate_id=a.id) AS signups,
        (SELECT coalesce(sum(amount_cents),0) FROM affiliate_commissions c WHERE c.affiliate_id=a.id AND c.payout_id IS NULL) AS pending,
        (SELECT coalesce(sum(amount_cents),0) FROM affiliate_payouts p WHERE p.affiliate_id=a.id) AS paid
        FROM affiliates a LEFT JOIN users u ON u.id=a.user_id ORDER BY pending DESC, a.id""").fetchall()
    base = current_app.config.get("PUBLIC_BASE_URL", "").rstrip("/")
    return render_template("admin_afiliados.html", affiliates=rows, minimum=MIN_PAYOUT_CENTS, base=base,
                           partner_percent=PARTNER_PERCENT, partner_months=PARTNER_MONTHS, default_rate=DEFAULT_RATE)


@bp.post("/ademir/afiliados/<int:affiliate_id>")
@admin_required
def admin_affiliate_update(affiliate_id):
    db = get_db()
    affiliate = db.execute("SELECT * FROM affiliates WHERE id=?", (affiliate_id,)).fetchone()
    if affiliate is None:
        abort(404)
    action = request.form.get("action")
    if action == "taxa":
        rate = request.form.get("rate", type=int)
        if rate is None or not 0 <= rate <= 80:
            flash("Use uma comissão entre 0% e 80%.")
        else:
            with db:
                db.execute("UPDATE affiliates SET rate_percent=? WHERE id=?", (rate, affiliate_id))
            flash("Comissão atualizada. Vale para as próximas faturas.")
    elif action == "alternar":
        with db:
            db.execute("UPDATE affiliates SET active=1-active WHERE id=?", (affiliate_id,))
            db.execute("UPDATE coupons SET active=? WHERE affiliate_id=?", (0 if affiliate["active"] else 1, affiliate_id))
        flash("Afiliado " + ("desativado." if affiliate["active"] else "reativado."))
    elif action == "pagar":
        with db:
            db.execute("BEGIN IMMEDIATE") if not db.in_transaction else None
            total = db.execute("SELECT coalesce(sum(amount_cents),0) FROM affiliate_commissions "
                               "WHERE affiliate_id=? AND payout_id IS NULL", (affiliate_id,)).fetchone()[0]
            if total < MIN_PAYOUT_CENTS:
                flash("O saldo ainda não chegou ao mínimo para pagamento.")
            else:
                cursor = db.execute("INSERT INTO affiliate_payouts(affiliate_id,amount_cents,created,note) VALUES(?,?,?,?)",
                                    (affiliate_id, total, int(time.time()), request.form.get("note", "")[:200]))
                db.execute("UPDATE affiliate_commissions SET payout_id=? WHERE affiliate_id=? AND payout_id IS NULL",
                           (cursor.lastrowid, affiliate_id))
                flash("Pagamento registrado. O saldo pendente foi zerado.")
    else:
        abort(400)
    return redirect(url_for("affiliates.admin_affiliates"), code=303)
