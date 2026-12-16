"""Sobre nós e Doações.

Doação aqui é apoio voluntário para lançar o aplicativo (além do site). Não é compra: não dá produto, desconto nem recibo
dedutível. O pagamento é pela Stripe (a mesma conta da loja); o servidor só guarda valor, nome opcional e e-mail que a
Stripe informa. Nada é exibido publicamente sobre quem doou.
"""
import re
import secrets
import time

from flask import Blueprint, abort, current_app, flash, redirect, render_template, request, session, url_for

from accounts import admin_required, current_user
from core import get_db

bp = Blueprint("donations", __name__)

MIN_CENTS, MAX_CENTS = 500, 500_000
PRESETS = (1000, 2500, 5000, 10000)
_hits = {}


def init_donations(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS donations (
            id TEXT PRIMARY KEY, amount_cents INTEGER NOT NULL, name TEXT NOT NULL DEFAULT '', email TEXT NOT NULL DEFAULT '',
            user_id INTEGER, status TEXT NOT NULL DEFAULT 'pending', session_id TEXT, livemode INTEGER NOT NULL DEFAULT 0,
            created INTEGER NOT NULL, paid_at INTEGER, thanked INTEGER NOT NULL DEFAULT 0
        );
        CREATE INDEX IF NOT EXISTS donations_status ON donations(status, created);
        CREATE TABLE IF NOT EXISTS donation_settings (key TEXT PRIMARY KEY, value TEXT NOT NULL DEFAULT '');
    """)


def _now():
    return int(time.time())


def _setting(db, key, default=""):
    row = db.execute("SELECT value FROM donation_settings WHERE key=?", (key,)).fetchone()
    return row["value"] if row else default


def settings(db):
    """Configuração do dono: ligada, meta (centavos), mostrar andamento e texto de prestação de contas."""
    goal = int(_setting(db, "goal_cents", "0") or 0)
    return {"enabled": _setting(db, "enabled", "0") == "1", "goal": goal, "show_progress": _setting(db, "show_progress", "0") == "1" and goal > 0,
            "updates": _setting(db, "updates", "")}


def raised(db):
    """Total já recebido em doações pagas (só ambiente real conta)."""
    from billing import _live_mode
    row = db.execute("SELECT coalesce(sum(amount_cents),0) AS total, count(*) AS n FROM donations WHERE status='paid' AND livemode=?",
                     (int(_live_mode()),)).fetchone()
    return int(row["total"]), int(row["n"])


def _money(cents):
    return f"R$ {cents / 100:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def _throttled():
    ip = (request.access_route[0] if request.access_route else request.remote_addr) or "?"
    now = time.time()
    recent = [t for t in _hits.get(ip, []) if now - t < 600]
    if len(recent) >= 8:
        _hits[ip] = recent
        return True
    recent.append(now)
    if len(_hits) > 2000:
        _hits.clear()
    _hits[ip] = recent
    return False


def _cents(text):
    """Aceita 25, 25,50 ou 25.50 e devolve centavos; None se não for um valor."""
    text = (text or "").strip().replace("R$", "").replace(" ", "")
    if not text:
        return None
    if "," in text:
        text = text.replace(".", "").replace(",", ".")
    try:
        value = round(float(text) * 100)
    except (ValueError, OverflowError):
        return None
    return value if value > 0 else None


@bp.get("/sobre-nos")
def about():
    return render_template("about_us.html")


@bp.get("/doacoes")
def donate():
    db = get_db()
    cfg = settings(db)
    from billing import _configured
    total, count = raised(db) if cfg["show_progress"] else (0, 0)
    user = current_user()
    return render_template("donate.html", cfg=cfg, ready=_configured() and cfg["enabled"], presets=PRESETS, total=total, count=count,
                           pct=min(100, round(100 * total / cfg["goal"])) if cfg["show_progress"] else 0, money=_money,
                           min_cents=MIN_CENTS, max_cents=MAX_CENTS, user=user)


@bp.post("/doacoes/apoiar")
def donate_start():
    from billing import StripeUnavailable, _configured, _live_mode, _origin, _stripe
    db = get_db()
    cfg = settings(db)
    if not cfg["enabled"] or not _configured():
        flash("As doações ainda não estão abertas. Obrigado pela vontade de ajudar!")
        return redirect(url_for("donations.donate"), code=303)
    if _throttled():
        flash("Muitas tentativas seguidas. Espere alguns minutos e tente de novo.")
        return redirect(url_for("donations.donate"), code=303)
    choice = request.form.get("amount", "")
    cents = _cents(request.form.get("custom")) if choice == "outro" else (int(choice) if choice.isdigit() else None)
    if cents is None or not (MIN_CENTS <= cents <= MAX_CENTS):
        flash(f"Escolha um valor entre {_money(MIN_CENTS)} e {_money(MAX_CENTS)}.")
        return redirect(url_for("donations.donate"), code=303)
    name = re.sub(r"\s+", " ", re.sub(r"[\x00-\x1f]", "", request.form.get("name") or "")).strip()[:60]
    donation_id = secrets.token_urlsafe(12)
    user = current_user()
    with db:
        db.execute("INSERT INTO donations(id,amount_cents,name,user_id,livemode,created) VALUES(?,?,?,?,?,?)",
                   (donation_id, cents, name, user["id"] if user else None, int(_live_mode()), _now()))
    origin = _origin()
    fields = {"mode": "payment", "submit_type": "donate", "client_reference_id": donation_id, "locale": "pt-BR",
              "success_url": f"{origin}/doacoes/obrigado?d={donation_id}", "cancel_url": f"{origin}/doacoes",
              "metadata[donation]": donation_id, "payment_intent_data[metadata][donation]": donation_id,
              "payment_intent_data[description]": "Apoio ao aplicativo bibliadebolso",
              "line_items[0][quantity]": "1", "line_items[0][price_data][currency]": "brl",
              "line_items[0][price_data][unit_amount]": str(cents),
              "line_items[0][price_data][product_data][name]": "Apoio ao aplicativo bibliadebolso",
              "line_items[0][price_data][product_data][description]": "Doação voluntária para lançar o aplicativo. Não é uma compra.",
              "expires_at": str(_now() + 31 * 60)}
    if user and user["email"]:
        fields["customer_email"] = user["email"]
    try:
        sess = _stripe("checkout/sessions", fields, idem=f"don-{donation_id}")
    except StripeUnavailable:
        flash("O pagamento está temporariamente indisponível. Tente de novo em instantes.")
        return redirect(url_for("donations.donate"), code=303)
    with db:
        db.execute("UPDATE donations SET session_id=? WHERE id=?", (sess["id"], donation_id))
    return redirect(sess["url"], code=303)


def mark_paid(db, donation_id, email="", stamp=None):
    """Idempotente. Chamada pelo webhook da Stripe e, se ele atrasar, pela volta do checkout."""
    cursor = db.execute("UPDATE donations SET status='paid', paid_at=?, email=CASE WHEN ?<>'' THEN ? ELSE email END WHERE id=? AND status='pending'",
                        (stamp or _now(), email or "", email or "", donation_id))
    return bool(cursor.rowcount)


def on_session(db, obj, kind):
    """Chamado por billing._process_event para sessões criadas por esta página."""
    donation_id = (obj.get("metadata") or {}).get("donation")
    if not donation_id:
        return False
    if kind == "checkout.session.completed" and obj.get("payment_status") == "paid":
        email = ((obj.get("customer_details") or {}).get("email") or obj.get("customer_email") or "")[:200]
        if mark_paid(db, donation_id, email):
            _thank(db, donation_id)
    elif kind == "checkout.session.expired":
        db.execute("UPDATE donations SET status='cancelled' WHERE id=? AND status='pending'", (donation_id,))
    return True


def _thank(db, donation_id):
    """Agradece por e-mail (se a Resend estiver configurada). Uma vez só; falha de envio nunca derruba o webhook."""
    row = db.execute("SELECT * FROM donations WHERE id=?", (donation_id,)).fetchone()
    if row is None or row["thanked"] or not row["email"]:
        return
    try:
        import shop
        first = (row["name"] or "").split(" ")[0]
        body = (f"{'Olá, ' + first + '!' if first else 'Olá!'}\n\nRecebemos o seu apoio de {_money(row['amount_cents'])} para o aplicativo do bibliadebolso. "
                "Obrigado de coração, de verdade.\n\nA doação é voluntária e não é uma compra; por isso não emitimos nota fiscal nem recibo para dedução de imposto. "
                "Se você a fez por engano, responda este e-mail que resolvemos.\n\nA leitura da Bíblia continua gratuita, como sempre.\n\nBíblia de Bolso")
        if shop._send_mail(row["email"], "Obrigado pelo seu apoio ao bibliadebolso", body):
            with db:
                db.execute("UPDATE donations SET thanked=1 WHERE id=?", (donation_id,))
    except Exception:
        current_app.logger.warning("Falha ao enviar o agradecimento da doação")


@bp.get("/doacoes/obrigado")
def thanks():
    """Volta da Stripe. Se o webhook ainda não chegou, consulta a sessão uma vez."""
    from billing import StripeUnavailable, _stripe
    db = get_db()
    row = db.execute("SELECT * FROM donations WHERE id=?", (request.args.get("d", ""),)).fetchone()
    if row is None:
        abort(404)
    if row["status"] == "pending" and row["session_id"]:
        try:
            sess = _stripe("checkout/sessions/" + row["session_id"])
            if sess.get("payment_status") == "paid":
                with db:
                    if mark_paid(db, row["id"], ((sess.get("customer_details") or {}).get("email") or "")[:200]):
                        _thank(db, row["id"])
                row = db.execute("SELECT * FROM donations WHERE id=?", (row["id"],)).fetchone()
        except StripeUnavailable:
            pass
    return render_template("donate_thanks.html", paid=row["status"] == "paid", cents=row["amount_cents"], money=_money)


# ───────────────────────── Painel do dono ─────────────────────────

@bp.route("/ademir/doacoes", methods=["GET", "POST"])
@admin_required
def admin_donations():
    db = get_db()
    if request.method == "POST":
        goal = _cents(request.form.get("goal")) or 0
        values = {"enabled": "1" if request.form.get("enabled") else "0", "goal_cents": str(min(goal, 100_000_000)),
                  "show_progress": "1" if request.form.get("show_progress") else "0",
                  "updates": (request.form.get("updates") or "").replace("\r", "").strip()[:2000]}
        with db:
            for key, value in values.items():
                db.execute("INSERT INTO donation_settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, value))
        flash("Configurações salvas.")
        return redirect(url_for("donations.admin_donations"), code=303)
    from billing import _live_mode
    mode = int(_live_mode())
    rows = db.execute("SELECT * FROM donations WHERE livemode=? AND status IN ('paid','pending') ORDER BY created DESC LIMIT 100", (mode,)).fetchall()
    total, count = raised(db)
    return render_template("admin_donations.html", cfg=settings(db), rows=rows, total=total, count=count, money=_money)
