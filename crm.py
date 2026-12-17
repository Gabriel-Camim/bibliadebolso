"""Mini CRM/ERP do marketplace: clientes, leads de atacado, expedição, nota fiscal manual, estoque e campanhas de afiliados.

Notas fiscais e envios acontecem fora do site: aqui só registramos número, chave, link e código de rastreio
e avisamos o cliente por e-mail. Nada é emitido ou postado automaticamente."""
import csv
import io
import json
import re
import time
from datetime import datetime, timedelta

from flask import Blueprint, Response, abort, current_app, flash, redirect, render_template, request, url_for

import billing
import metrics
import shop
import telemetry
from accounts import admin_required
from core import get_db

bp = Blueprint("crm", __name__)
BRT = telemetry.BRT
PAID = ("paid", "preparing", "shipped", "delivered")
STAGES = [("novo", "Novo"), ("contato", "Em contato"), ("orcamento", "Orçamento enviado"), ("negociacao", "Negociando"),
          ("ganho", "Fechado"), ("perdido", "Perdido")]
STAGE_LABEL = dict(STAGES)
MOVES = {"producao": "Produção (entrada)", "ajuste": "Ajuste de inventário", "perda": "Perda ou defeito", "brinde": "Brinde ou amostra"}


def init_crm(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS crm_leads (
            id INTEGER PRIMARY KEY AUTOINCREMENT, created INTEGER NOT NULL, updated INTEGER NOT NULL,
            source TEXT NOT NULL DEFAULT 'atacado', name TEXT NOT NULL, email TEXT NOT NULL DEFAULT '', phone TEXT NOT NULL DEFAULT '',
            company TEXT NOT NULL DEFAULT '', qty INTEGER NOT NULL DEFAULT 0, message TEXT NOT NULL DEFAULT '',
            stage TEXT NOT NULL DEFAULT 'novo', value_cents INTEGER NOT NULL DEFAULT 0,
            next_action TEXT NOT NULL DEFAULT '', next_day TEXT NOT NULL DEFAULT '', order_id TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX IF NOT EXISTS crm_leads_stage ON crm_leads(stage, updated);
        CREATE TABLE IF NOT EXISTS crm_notes (
            id INTEGER PRIMARY KEY AUTOINCREMENT, created INTEGER NOT NULL, kind TEXT NOT NULL, ref TEXT NOT NULL, body TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS crm_notes_ref ON crm_notes(kind, ref, created);
        CREATE TABLE IF NOT EXISTS crm_customers (email TEXT PRIMARY KEY, tags TEXT NOT NULL DEFAULT '');
        CREATE TABLE IF NOT EXISTS stock_moves (
            id INTEGER PRIMARY KEY AUTOINCREMENT, created INTEGER NOT NULL, slug TEXT NOT NULL, delta INTEGER NOT NULL,
            reason TEXT NOT NULL, unit_cost_cents INTEGER NOT NULL DEFAULT 0, note TEXT NOT NULL DEFAULT ''
        );
        CREATE TABLE IF NOT EXISTS campaigns (
            id INTEGER PRIMARY KEY AUTOINCREMENT, created INTEGER NOT NULL, name TEXT NOT NULL,
            affiliate_id INTEGER REFERENCES affiliates(id) ON DELETE SET NULL, utm TEXT NOT NULL DEFAULT '',
            platform TEXT NOT NULL DEFAULT '', status TEXT NOT NULL DEFAULT 'ativa',
            start_day TEXT NOT NULL DEFAULT '', end_day TEXT NOT NULL DEFAULT '',
            followers INTEGER NOT NULL DEFAULT 0, reach INTEGER NOT NULL DEFAULT 0, impressions INTEGER NOT NULL DEFAULT 0,
            profile_visits INTEGER NOT NULL DEFAULT 0, reported_clicks INTEGER NOT NULL DEFAULT 0,
            posts INTEGER NOT NULL DEFAULT 0, reels INTEGER NOT NULL DEFAULT 0, stories INTEGER NOT NULL DEFAULT 0,
            lives INTEGER NOT NULL DEFAULT 0, likes INTEGER NOT NULL DEFAULT 0, comments INTEGER NOT NULL DEFAULT 0,
            shares INTEGER NOT NULL DEFAULT 0, saves INTEGER NOT NULL DEFAULT 0,
            cost_cents INTEGER NOT NULL DEFAULT 0, gift_cost_cents INTEGER NOT NULL DEFAULT 0, notes TEXT NOT NULL DEFAULT ''
        );
    """)


def _now():
    return int(time.time())


def _int(value, default=0, low=0, high=10**9):
    try:
        return max(low, min(high, int(float(str(value).replace(",", ".")))))
    except (TypeError, ValueError):
        return default


def _cents(value):
    try:
        return max(0, int(round(float(str(value or "0").replace(".", "").replace(",", ".") if "," in str(value) else str(value or "0")) * 100)))
    except ValueError:
        return 0


def _clean(value, limit=200):
    return re.sub(r"\s+", " ", (value or "").strip())[:limit]


def _live():
    return int(billing._live_mode())


# ───────────────────────── Visão geral ─────────────────────────

@bp.get("/ademir/crm")
@admin_required
def home():
    db = get_db()
    live = _live()
    queue = db.execute("""SELECT * FROM shop_orders WHERE livemode=? AND status IN ('paid','preparing') ORDER BY paid_at LIMIT 50""", (live,)).fetchall()
    pix = db.execute("SELECT * FROM shop_orders WHERE livemode=? AND status='awaiting_pix' ORDER BY created LIMIT 20", (live,)).fetchall()
    stages = dict(db.execute("SELECT stage, count(*) FROM crm_leads GROUP BY stage").fetchall())
    pipeline = db.execute("SELECT coalesce(sum(value_cents),0) FROM crm_leads WHERE stage NOT IN ('ganho','perdido')").fetchone()[0]
    today = datetime.now(BRT).strftime("%Y-%m-%d")
    due = db.execute("""SELECT * FROM crm_leads WHERE stage NOT IN ('ganho','perdido') AND next_day!='' AND next_day<=? ORDER BY next_day LIMIT 20""", (today,)).fetchall()
    low = db.execute("SELECT * FROM shop_products WHERE active=1 AND base_slug='' AND stock<=? ORDER BY stock", (shop.setting_int("low_stock"),)).fetchall()
    finance = db.execute("""SELECT count(*), coalesce(sum(total),0), coalesce(sum(shipping),0), coalesce(sum(cost_cents),0), coalesce(sum(discount+pix_discount),0)
                            FROM shop_orders WHERE livemode=? AND status IN ('paid','preparing','shipped','delivered')""", (live,)).fetchone()
    products_revenue = finance[1] - finance[2]
    return render_template("admin_crm.html", queue=queue, pix=pix, stages=stages, stage_list=STAGES, pipeline=pipeline, due=due, low=low,
                           orders=finance[0], revenue=finance[1], shipping=finance[2], cost=finance[3], discounts=finance[4],
                           margin=products_revenue - finance[3], money=shop._money, labels=shop.STATUS_LABEL,
                           customers=db.execute("SELECT count(DISTINCT lower(email)) FROM shop_orders WHERE livemode=? AND status IN ('paid','preparing','shipped','delivered')", (live,)).fetchone()[0])


# ───────────────────────── Expedição, nota e rastreio ─────────────────────────

@bp.post("/ademir/crm/pedidos/<order_id>/despachar")
@admin_required
def dispatch(order_id):
    """Registra nota (opcional) e código de rastreio, marca como enviado e avisa o cliente por e-mail."""
    db = get_db()
    order = db.execute("SELECT * FROM shop_orders WHERE id=?", (order_id,)).fetchone()
    if order is None:
        abort(404)
    form = request.form
    tracking = re.sub(r"[^A-Za-z0-9-]", "", form.get("tracking", ""))[:40].upper()
    if order["status"] not in ("paid", "preparing", "shipped", "delivered"):
        flash("Este pedido ainda não foi pago.")
        return redirect(request.referrer or url_for("crm.home"), code=303)
    if form.get("ship") and not tracking and order["delivery"] == "envio":
        flash("Informe o código de rastreio para enviar o pedido.")
        return redirect(request.referrer or url_for("crm.home"), code=303)
    with db:
        db.execute("""UPDATE shop_orders SET invoice_number=?, invoice_key=?, invoice_url=?, invoice_date=?, internal_note=? WHERE id=?""",
                   (_clean(form.get("invoice_number"), 30), re.sub(r"\D", "", form.get("invoice_key", ""))[:44],
                    _clean(form.get("invoice_url"), 300) if _clean(form.get("invoice_url"), 300).startswith(("http://", "https://")) else "",
                    _clean(form.get("invoice_date"), 10), _clean(form.get("internal_note"), 500), order_id))
        if form.get("ship") and order["status"] in ("paid", "preparing", "shipped"):
            db.execute("""UPDATE shop_orders SET status='shipped', shipped_at=?, carrier=?, tracking=?, mail_shipped=0 WHERE id=?""",
                       (_now(), _clean(form.get("carrier"), 30) or "Correios", tracking, order_id))
        elif form.get("ship") and tracking and order["status"] == "delivered":
            db.execute("UPDATE shop_orders SET tracking=?, mail_shipped=0 WHERE id=?", (tracking, order_id))
    sent = shop.flush_emails()
    flash("Pedido atualizado." + (" E-mail enviado ao cliente." if sent else " E-mail ao cliente ainda não saiu (confira a chave do Resend); ele sai na próxima rotina."), "toast")
    return redirect(request.referrer or url_for("crm.home"), code=303)


@bp.post("/ademir/crm/pedidos/<order_id>/entregue")
@admin_required
def delivered(order_id):
    db = get_db()
    with db:
        db.execute("UPDATE shop_orders SET status='delivered', delivered_at=? WHERE id=? AND status='shipped'", (_now(), order_id))
    return redirect(request.referrer or url_for("crm.home"), code=303)


# ───────────────────────── Clientes ─────────────────────────

def customer_rows(db, search="", limit=100, offset=0):
    live = _live()
    like = f"%{search.lower()}%"
    rows = db.execute(f"""
        SELECT lower(email) email, max(name) name, max(phone) phone, max(uf) uf, max(company) company, count(*) all_orders,
          sum(CASE WHEN status IN ('paid','preparing','shipped','delivered') THEN 1 ELSE 0 END) orders,
          sum(CASE WHEN status IN ('paid','preparing','shipped','delivered') THEN total ELSE 0 END) spent,
          sum(CASE WHEN status IN ('paid','preparing','shipped','delivered') THEN cost_cents ELSE 0 END) cost,
          max(created) last_order, min(created) first_order, max(CASE WHEN channel='atacado' THEN 1 ELSE 0 END) wholesale,
          (SELECT tags FROM crm_customers c WHERE c.email=lower(shop_orders.email)) tags
        FROM shop_orders WHERE livemode=? AND (?='' OR lower(email) LIKE ? OR lower(name) LIKE ? OR lower(company) LIKE ?)
        GROUP BY lower(email) ORDER BY last_order DESC LIMIT ? OFFSET ?""", (live, search, like, like, like, limit, offset)).fetchall()
    out = []
    cutoff = _now() - 180 * 86400
    for r in rows:
        d = dict(r)
        d["segment"] = ("Atacado" if d["wholesale"] else "Recorrente" if d["orders"] >= 2 else "Cliente" if d["orders"] == 1 else "Só carrinho")
        d["at_risk"] = bool(d["orders"]) and d["last_order"] < cutoff
        out.append(d)
    return out


@bp.get("/ademir/crm/clientes")
@admin_required
def customers():
    db = get_db()
    search = request.args.get("q", "").strip()[:100]
    rows = customer_rows(db, search)
    return render_template("admin_crm_customers.html", rows=rows, search=search, money=shop._money)


@bp.get("/ademir/crm/clientes.csv")
@admin_required
def customers_csv():
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(["email", "nome", "empresa", "telefone", "uf", "segmento", "pedidos_pagos", "total_gasto_brl", "ultimo_pedido", "tags"])
    for r in customer_rows(get_db(), "", 20000):
        def cell(v):
            t = str(v or "")
            return "'" + t if t[:1] in "=+-@\t\r" else t
        writer.writerow([cell(r["email"]), cell(r["name"]), cell(r["company"]), cell(r["phone"]), cell(r["uf"]), cell(r["segment"]), r["orders"],
                         f"{r['spent'] / 100:.2f}", datetime.fromtimestamp(r["last_order"], BRT).strftime("%Y-%m-%d"), cell(r["tags"])])
    return Response("﻿" + out.getvalue(), mimetype="text/csv", headers={"Content-Disposition": "attachment; filename=clientes-loja.csv"})


@bp.route("/ademir/crm/cliente", methods=["GET", "POST"])
@admin_required
def customer():
    db = get_db()
    email = (request.values.get("email") or "").strip().lower()[:160]
    if not email:
        abort(404)
    if request.method == "POST":
        action = request.form.get("action")
        with db:
            if action == "nota" and _clean(request.form.get("body"), 800):
                db.execute("INSERT INTO crm_notes(created,kind,ref,body) VALUES(?,?,?,?)", (_now(), "cliente", email, _clean(request.form.get("body"), 800)))
            elif action == "tags":
                tags = ", ".join(sorted({t.strip().lower()[:20] for t in request.form.get("tags", "").split(",") if t.strip()}))[:200]
                db.execute("INSERT INTO crm_customers(email,tags) VALUES(?,?) ON CONFLICT(email) DO UPDATE SET tags=excluded.tags", (email, tags))
        return redirect(url_for("crm.customer", email=email), code=303)
    orders = db.execute("SELECT * FROM shop_orders WHERE lower(email)=? ORDER BY created DESC", (email,)).fetchall()
    if not orders:
        abort(404)
    notes = db.execute("SELECT * FROM crm_notes WHERE kind='cliente' AND ref=? ORDER BY created DESC", (email,)).fetchall()
    tags = (db.execute("SELECT tags FROM crm_customers WHERE email=?", (email,)).fetchone() or {"tags": ""})["tags"]
    user = db.execute("SELECT u.*, q.source, q.campaign FROM users u LEFT JOIN user_acquisition q ON q.user_id=u.id WHERE lower(u.email)=?", (email,)).fetchone()
    leads = db.execute("SELECT * FROM crm_leads WHERE lower(email)=? ORDER BY created DESC", (email,)).fetchall()
    paid = [o for o in orders if o["status"] in PAID]
    return render_template("admin_crm_customer.html", email=email, orders=orders, notes=notes, tags=tags, user=user, leads=leads,
                           spent=sum(o["total"] for o in paid), count=len(paid), money=shop._money, labels=shop.STATUS_LABEL,
                           subscribed=bool(user and billing.has_study_license(db, user["id"])), stage_label=STAGE_LABEL)


# ───────────────────────── Leads de atacado ─────────────────────────

@bp.post("/loja/atacado/orcamento")
def quote_request():
    """Formulário público de orçamento para quantidades grandes. Vira um lead no CRM."""
    form = request.form
    if form.get("website"):                      # campo-armadilha para robôs
        return redirect(url_for("shop.wholesale"), code=303)
    name, email = _clean(form.get("name"), 120), _clean(form.get("email"), 160).lower()
    if len(name) < 3 or not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email) or _int(form.get("qty")) < 1:
        flash("Preencha nome, e-mail válido e a quantidade desejada.")
        return redirect(url_for("shop.wholesale") + "#orcamento", code=303)
    db = get_db()
    recent = db.execute("SELECT count(*) FROM crm_leads WHERE lower(email)=? AND created>?", (email, _now() - 3600)).fetchone()[0]
    if recent >= 3:
        flash("Recebemos seus pedidos de orçamento. Responderemos em breve.")
        return redirect(url_for("shop.wholesale"), code=303)
    qty, company = _int(form.get("qty"), 0, 0, 1_000_000), _clean(form.get("company"), 120)
    who = f"{name} ({company})" if company else name
    with db:
        db.execute("""INSERT INTO crm_leads(created,updated,source,name,email,phone,company,qty,message) VALUES(?,?,?,?,?,?,?,?,?)""",
                   (_now(), _now(), "atacado", name, email, _clean(form.get("phone"), 30), company,
                    qty, (form.get("message") or "").strip()[:800]))
        # A página promete resposta em 1 dia útil, então o aviso não pode depender só do e-mail de contato do painel:
        # sem ele, vai para o e-mail de quem vende; e também pelo WhatsApp, quando estiver configurado.
        import notify
        notify.queue(db, "orcamento_atacado", f"Novo pedido de orçamento (atacado): {who} quer {qty} unidades. Abra o CRM para responder.")
    shop._send_mail(shop.setting("contact_email") or shop._support_email(), "Novo pedido de orçamento (atacado)",
                    f"{who} <{email}> quer {qty} unidades.\nAbra o CRM para responder.")
    flash("Recebemos o seu pedido. Retornamos com o orçamento em até 1 dia útil.")
    return redirect(url_for("shop.wholesale"), code=303)


@bp.route("/ademir/crm/leads", methods=["GET", "POST"])
@admin_required
def leads():
    db = get_db()
    if request.method == "POST":
        form = request.form
        with db:
            if form.get("action") == "novo" and _clean(form.get("name")):
                db.execute("""INSERT INTO crm_leads(created,updated,source,name,email,phone,company,qty,message,value_cents)
                              VALUES(?,?,?,?,?,?,?,?,?,?)""",
                           (_now(), _now(), _clean(form.get("source"), 20) or "manual", _clean(form.get("name"), 120), _clean(form.get("email"), 160).lower(),
                            _clean(form.get("phone"), 30), _clean(form.get("company"), 120), _int(form.get("qty")), (form.get("message") or "")[:800],
                            _cents(form.get("value"))))
            elif form.get("action") == "atualizar":
                lead_id = _int(form.get("id"))
                stage = form.get("stage") if form.get("stage") in STAGE_LABEL else "novo"
                db.execute("""UPDATE crm_leads SET stage=?, value_cents=?, next_action=?, next_day=?, updated=? WHERE id=?""",
                           (stage, _cents(form.get("value")), _clean(form.get("next_action"), 160), _clean(form.get("next_day"), 10), _now(), lead_id))
                if _clean(form.get("note"), 600):
                    db.execute("INSERT INTO crm_notes(created,kind,ref,body) VALUES(?,?,?,?)", (_now(), "lead", str(lead_id), _clean(form.get("note"), 600)))
        return redirect(url_for("crm.leads"), code=303)
    stage = request.args.get("etapa", "")
    rows = db.execute("SELECT * FROM crm_leads" + (" WHERE stage=?" if stage in STAGE_LABEL else "") + " ORDER BY updated DESC LIMIT 200",
                      (stage,) if stage in STAGE_LABEL else ()).fetchall()
    notes = {}
    for n in db.execute("SELECT * FROM crm_notes WHERE kind='lead' ORDER BY created DESC LIMIT 300"):
        notes.setdefault(int(n["ref"]), []).append(n)
    counts = dict(db.execute("SELECT stage, count(*) FROM crm_leads GROUP BY stage").fetchall())
    return render_template("admin_crm_leads.html", leads=rows, stages=STAGES, current=stage, notes=notes, counts=counts, money=shop._money,
                           when=lambda ts: datetime.fromtimestamp(ts, BRT).strftime("%d/%m/%Y"))


# ───────────────────────── Estoque ─────────────────────────

@bp.route("/ademir/crm/estoque", methods=["GET", "POST"])
@admin_required
def stock():
    db = get_db()
    if request.method == "POST":
        slug = request.form.get("slug", "")
        reason = request.form.get("reason")
        qty = _int(request.form.get("qty"), 0, 1, 1_000_000)
        product = db.execute("SELECT * FROM shop_products WHERE slug=?", (slug,)).fetchone()
        if product is None or reason not in MOVES or not qty:
            flash("Confira produto, motivo e quantidade.")
        else:
            delta = qty if reason == "producao" else (-qty if reason in ("perda", "brinde") else (qty if request.form.get("sign") != "-" else -qty))
            with db:
                db.execute("UPDATE shop_products SET stock=max(0, stock+?) WHERE slug=?", (delta, slug))
                db.execute("INSERT INTO stock_moves(created,slug,delta,reason,unit_cost_cents,note) VALUES(?,?,?,?,?,?)",
                           (_now(), slug, delta, reason, _cents(request.form.get("unit_cost")), _clean(request.form.get("note"), 200)))
                if reason == "producao" and _cents(request.form.get("unit_cost")):
                    db.execute("UPDATE shop_products SET cost_cents=? WHERE slug=?", (_cents(request.form.get("unit_cost")), slug))
            flash("Movimentação registrada.")
        return redirect(url_for("crm.stock"), code=303)
    products = db.execute("SELECT * FROM shop_products ORDER BY kind, sort, id").fetchall()
    # Unidades já vendidas e ainda não enviadas ficam "comprometidas" (já saíram do estoque, falta postar).
    committed = {}
    for order in db.execute("SELECT items FROM shop_orders WHERE status IN ('paid','preparing')"):
        for line in json.loads(order["items"]):
            committed[line.get("base") or line["slug"]] = committed.get(line.get("base") or line["slug"], 0) + line["qty"] * max(1, line.get("pack", 1))
    moves = db.execute("SELECT * FROM stock_moves ORDER BY created DESC LIMIT 60").fetchall()
    return render_template("admin_crm_stock.html", products=products, committed=committed, moves=moves, reasons=MOVES, money=shop._money,
                           low=shop.setting_int("low_stock"), when=lambda ts: datetime.fromtimestamp(ts, BRT).strftime("%d/%m/%Y %H:%M"))


# ───────────────────────── Campanhas de afiliados ─────────────────────────

CAMPAIGN_NUMBERS = ("followers", "reach", "impressions", "profile_visits", "reported_clicks", "posts", "reels", "stories", "lives",
                    "likes", "comments", "shares", "saves")


def campaign_results(db, c):
    """Resultados reais atribuídos a uma campanha pelo afiliado (cupom e link) e pelo UTM."""
    start = c["start_day"] or "1970-01-01"
    end = c["end_day"] or "2999-12-31"
    t0 = int(datetime.fromisoformat(start).replace(tzinfo=BRT).timestamp())
    t1 = int((datetime.fromisoformat(end) + timedelta(days=1)).replace(tzinfo=BRT).timestamp()) if c["end_day"] else 2**40
    out = dict(clicks=0, signups=0, subscribers=0, active_subs=0, revenue=0, commission=0, shop_orders=0, shop_revenue=0)
    if c["affiliate_id"]:
        aid = c["affiliate_id"]
        out["clicks"] = db.execute("SELECT clicks FROM affiliates WHERE id=?", (aid,)).fetchone()[0] if not c["start_day"] else 0
        out["signups"] = db.execute("SELECT count(*) FROM affiliate_referrals WHERE affiliate_id=? AND created_day BETWEEN ? AND ?", (aid, start, end)).fetchone()[0]
        orders = [r[0] for r in db.execute("""SELECT o.id FROM billing_orders o JOIN coupon_redemptions r ON r.order_id=o.id
                    WHERE r.affiliate_id=? AND o.created BETWEEN ? AND ? AND o.livemode=?""", (aid, t0, t1, _live()))]
        if orders:
            marks = ",".join("?" for _ in orders)
            out["subscribers"] = db.execute(f"SELECT count(DISTINCT order_id) FROM billing_invoices WHERE order_id IN ({marks}) AND amount>0", orders).fetchone()[0]
            out["revenue"] = db.execute(f"SELECT coalesce(sum(amount),0) FROM billing_invoices WHERE order_id IN ({marks})", orders).fetchone()[0]
            out["commission"] = db.execute(f"SELECT coalesce(sum(amount_cents),0) FROM affiliate_commissions WHERE affiliate_id=? AND order_id IN ({marks})", [aid] + orders).fetchone()[0]
            now = _now()
            out["active_subs"] = db.execute(f"""SELECT count(DISTINCT order_id) FROM billing_invoices WHERE order_id IN ({marks}) AND period_end>?""", orders + [now]).fetchone()[0]
        shop_row = db.execute("""SELECT count(*), coalesce(sum(total),0) FROM shop_orders WHERE affiliate_id=? AND status IN ('paid','preparing','shipped','delivered')
                                 AND created BETWEEN ? AND ? AND livemode=?""", (aid, t0, t1, _live())).fetchone()
        out["shop_orders"], out["shop_revenue"] = shop_row
        out["commission"] += db.execute("""SELECT coalesce(sum(amount_cents),0) FROM affiliate_commissions WHERE affiliate_id=? AND created BETWEEN ? AND ?
                                           AND order_id IN (SELECT id FROM shop_orders WHERE affiliate_id=?)""", (aid, t0, t1, aid)).fetchone()[0]
    if c["utm"]:
        out["utm_visitors"] = db.execute("SELECT count(DISTINCT visitor) FROM site_events WHERE campaign=? AND day BETWEEN ? AND ?", (c["utm"], start, end)).fetchone()[0]
        out["utm_signups"] = db.execute("SELECT count(*) FROM user_acquisition WHERE campaign=? AND first_seen BETWEEN ? AND ?", (c["utm"], start, end)).fetchone()[0]
    total_revenue = out["revenue"] + out["shop_revenue"]
    spend = c["cost_cents"] + c["gift_cost_cents"] + out["commission"]
    customers = out["subscribers"] + out["shop_orders"]
    out.update(total_revenue=total_revenue, spend=spend, customers=customers, profit=total_revenue - spend,
               roi=((total_revenue - spend) / spend) if spend else None, cpa=(spend / customers) if customers else None,
               cpm=(c["cost_cents"] / c["reach"] * 1000) if c["reach"] else None,
               cpc=(c["cost_cents"] / out["clicks"]) if out["clicks"] else None,
               conv=(out["signups"] / out["clicks"]) if out["clicks"] else None,
               engagement=((c["likes"] + c["comments"] + c["shares"] + c["saves"]) / c["reach"]) if c["reach"] else None,
               pieces=c["posts"] + c["reels"] + c["stories"] + c["lives"])
    return out


@bp.route("/ademir/campanhas", methods=["GET", "POST"])
@admin_required
def campaigns():
    db = get_db()
    if request.method == "POST":
        form = request.form
        name = _clean(form.get("name"), 120)
        if not name:
            flash("Dê um nome à campanha.")
            return redirect(url_for("crm.campaigns"), code=303)
        aid = _int(form.get("affiliate_id"), 0) or None
        with db:
            cursor = db.execute("""INSERT INTO campaigns(created,name,affiliate_id,utm,platform,start_day,end_day,cost_cents,gift_cost_cents,notes)
                                   VALUES(?,?,?,?,?,?,?,?,?,?)""",
                                (_now(), name, aid, re.sub(r"[^a-z0-9_-]", "", form.get("utm", "").lower())[:60], _clean(form.get("platform"), 30),
                                 _clean(form.get("start_day"), 10), _clean(form.get("end_day"), 10), _cents(form.get("cost")),
                                 _cents(form.get("gift_cost")), (form.get("notes") or "")[:600]))
        return redirect(url_for("crm.campaign", campaign_id=cursor.lastrowid), code=303)
    rows = db.execute("SELECT c.*, a.code affiliate_code, coalesce(nullif(a.name,''), (SELECT name FROM users WHERE id=a.user_id)) affiliate_name FROM campaigns c LEFT JOIN affiliates a ON a.id=c.affiliate_id ORDER BY c.created DESC").fetchall()
    cards = []
    for row in rows:
        cards.append((row, campaign_results(db, row)))
    affiliates = db.execute("SELECT a.id, a.code, coalesce(nullif(a.name,''), (SELECT name FROM users WHERE id=a.user_id), a.code) label FROM affiliates a WHERE a.active=1 ORDER BY label").fetchall()
    return render_template("admin_campaigns.html", cards=cards, affiliates=affiliates, money=shop._money, base=current_app.config.get("PUBLIC_BASE_URL", "").rstrip("/"))


@bp.route("/ademir/campanhas/<int:campaign_id>", methods=["GET", "POST"])
@admin_required
def campaign(campaign_id):
    db = get_db()
    row = db.execute("""SELECT c.*, a.code affiliate_code FROM campaigns c LEFT JOIN affiliates a ON a.id=c.affiliate_id WHERE c.id=?""", (campaign_id,)).fetchone()
    if row is None:
        abort(404)
    if request.method == "POST":
        form = request.form
        values = {k: _int(form.get(k)) for k in CAMPAIGN_NUMBERS}
        with db:
            db.execute(f"""UPDATE campaigns SET name=?, platform=?, status=?, start_day=?, end_day=?, utm=?, cost_cents=?, gift_cost_cents=?, notes=?,
                           {', '.join(k + '=?' for k in CAMPAIGN_NUMBERS)} WHERE id=?""",
                       (_clean(form.get("name"), 120) or row["name"], _clean(form.get("platform"), 30), form.get("status") if form.get("status") in ("ativa", "pausada", "encerrada") else "ativa",
                        _clean(form.get("start_day"), 10), _clean(form.get("end_day"), 10), re.sub(r"[^a-z0-9_-]", "", form.get("utm", "").lower())[:60],
                        _cents(form.get("cost")), _cents(form.get("gift_cost")), (form.get("notes") or "")[:600], *values.values(), campaign_id))
        flash("Campanha salva.")
        return redirect(url_for("crm.campaign", campaign_id=campaign_id), code=303)
    return render_template("admin_campaign.html", c=row, r=campaign_results(db, row), money=shop._money,
                           base=current_app.config.get("PUBLIC_BASE_URL", "").rstrip("/"))
