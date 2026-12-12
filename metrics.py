"""Consultas de métricas para o painel do dono. Só leitura; nada aqui altera dados."""
import time
from datetime import datetime, timedelta

import billing
import telemetry
from core import get_db

BRT = telemetry.BRT


def today():
    return datetime.now(BRT).date()


def days_back(n):
    end = today()
    return [(end - timedelta(days=i)).isoformat() for i in range(n - 1, -1, -1)]


def _rows(db, sql, params=()):
    return [dict(r) for r in db.execute(sql, params).fetchall()]


def _one(db, sql, params=()):
    row = db.execute(sql, params).fetchone()
    return row[0] if row and row[0] is not None else 0


def safe_div(a, b):
    return (a / b) if b else 0.0


def series(db, sql, days, params=()):
    """Devolve uma lista com um valor por dia (zero onde não houve dados)."""
    first = days[0]
    found = dict(db.execute(sql, (first,) + tuple(params)).fetchall())
    return [found.get(d, 0) or 0 for d in days]


# ───────────────────────── Audiência ─────────────────────────

def audience(db, n=30):
    days = days_back(n)
    first = days[0]
    views = series(db, "SELECT day, count(*) FROM site_events WHERE kind='view' AND day>=? GROUP BY day", days)
    visitors = series(db, "SELECT day, count(DISTINCT visitor) FROM site_events WHERE kind='view' AND day>=? GROUP BY day", days)
    signups = series(db, "SELECT substr(created_at,1,10) d, count(*) FROM users WHERE created_at>=? GROUP BY d", days)
    active = series(db, "SELECT day, count(DISTINCT user_id) FROM site_events WHERE user_id IS NOT NULL AND day>=? GROUP BY day", days)
    t = today()

    def uniq(back):
        start = (t - timedelta(days=back - 1)).isoformat()
        return _one(db, "SELECT count(DISTINCT user_id) FROM site_events WHERE user_id IS NOT NULL AND day>=?", (start,))

    pages = _rows(db, """SELECT path, count(*) views, count(DISTINCT visitor) visitors FROM site_events
                         WHERE kind='view' AND day>=? GROUP BY path ORDER BY views DESC LIMIT 15""", (first,))
    hours = [0] * 24
    for hour, count in db.execute("SELECT hour, count(*) FROM site_events WHERE kind='view' AND day>=? GROUP BY hour", (first,)):
        hours[hour] = count
    return dict(days=days, views=views, visitors=visitors, signups=signups, active=active, dau=uniq(1), wau=uniq(7), mau=uniq(30),
                pages=pages, hours=hours, total_views=sum(views), total_visitors=_one(db, "SELECT count(DISTINCT visitor) FROM site_events WHERE kind='view' AND day>=?", (first,)),
                total_signups=sum(signups), users_total=_one(db, "SELECT count(*) FROM users"))


def breakdown(db, column, n=30, kind="view", limit=12):
    assert column in ("source", "medium", "device", "browser", "os", "lang", "campaign")
    first = days_back(n)[0]
    rows = _rows(db, f"""SELECT {column} label, count(DISTINCT visitor) visitors, count(*) views FROM site_events
                         WHERE kind=? AND day>=? AND {column}!='' GROUP BY {column} ORDER BY visitors DESC LIMIT ?""", (kind, first, limit))
    total = sum(r["visitors"] for r in rows) or 1
    for r in rows:
        r["share"] = r["visitors"] / total
    return rows


# ───────────────────────── Receita e assinaturas ─────────────────────────

def subscriptions(db):
    live = int(billing._live_mode())
    now = int(time.time())
    # Cada assinatura ativa vale a sua última fatura paga; essa soma é o MRR (receita mensal recorrente).
    active = _rows(db, """
        SELECT o.id, o.user_id, o.created, (SELECT i.amount FROM billing_invoices i WHERE i.order_id=o.id ORDER BY i.period_end DESC LIMIT 1) amount
        FROM billing_orders o WHERE o.livemode=? AND o.subscription IS NOT NULL AND coalesce(o.sub_status,'') NOT IN
        ('canceled','unpaid','incomplete_expired','paused')
        AND EXISTS (SELECT 1 FROM billing_invoices i WHERE i.order_id=o.id AND i.period_end>?)""", (live, now))
    mrr = sum(r["amount"] or 0 for r in active)
    manual = _one(db, "SELECT count(*) FROM study_manual_licenses")
    canceled = _one(db, "SELECT count(*) FROM billing_orders WHERE livemode=? AND sub_status IN ('canceled','unpaid','incomplete_expired')", (live,))
    started = _one(db, "SELECT count(*) FROM billing_orders WHERE livemode=? AND subscription IS NOT NULL", (live,))
    users = _one(db, "SELECT count(*) FROM users WHERE disabled=0")
    paying = len({r["user_id"] for r in active if r["user_id"]})
    sales = billing.billing_metrics(db)
    monthly = _rows(db, """SELECT strftime('%Y-%m', i.period_end-2592000, 'unixepoch') month, sum(i.amount) cents, count(*) n
                           FROM billing_invoices i JOIN billing_orders o ON o.id=i.order_id WHERE o.livemode=? AND i.amount>0
                           GROUP BY month ORDER BY month DESC LIMIT 12""", (live,))
    return dict(active=len(active), paying_users=paying, manual=manual, mrr_cents=mrr, canceled=canceled, started=started,
                churn=safe_div(canceled, started), free_users=max(0, users - paying - manual), users=users, sales=sales,
                arpu_cents=int(safe_div(mrr, len(active))), monthly=list(reversed(monthly)), live=bool(live))


# ───────────────────────── IA: uso e custo ─────────────────────────

def ai_summary(db, n=30):
    first = days_back(n)[0]
    days = days_back(n)
    rate = telemetry.conf("usd_brl")
    by_kind = _rows(db, """SELECT kind, count(*) calls, sum(input_tokens) input_tokens, sum(cached_tokens) cached_tokens,
                           sum(output_tokens) output_tokens, sum(chars) chars, sum(seconds) seconds, sum(cost_usd) cost,
                           sum(CASE WHEN status!='ok' THEN 1 ELSE 0 END) errors, sum(cache_hit) cache_hits,
                           avg(latency_ms) latency, avg(CASE WHEN first_token_ms>0 THEN first_token_ms END) first_token
                           FROM ai_usage WHERE day>=? GROUP BY kind""", (first,))
    total_cost = sum(r["cost"] or 0 for r in by_kind)
    cost_day = series(db, "SELECT day, sum(cost_usd) FROM ai_usage WHERE day>=? GROUP BY day", days)
    calls_day = series(db, "SELECT day, count(*) FROM ai_usage WHERE kind='chat' AND day>=? GROUP BY day", days)
    tokens_day = series(db, "SELECT day, sum(input_tokens+output_tokens) FROM ai_usage WHERE kind='chat' AND day>=? GROUP BY day", days)
    split = {}
    for paid in (0, 1):
        r = db.execute("""SELECT count(DISTINCT user_id), sum(cost_usd), count(*), sum(input_tokens+output_tokens)
                          FROM ai_usage WHERE day>=? AND is_paid=? AND user_id IS NOT NULL""", (first, paid)).fetchone()
        split[paid] = dict(users=r[0] or 0, cost=r[1] or 0, calls=r[2] or 0, tokens=r[3] or 0)
    sub = subscriptions(db)
    free_total = max(1, sub["free_users"])
    paid_total = max(1, sub["paying_users"] + sub["manual"])
    chat = next((r for r in by_kind if r["kind"] == "chat"), {})
    month_cost = _one(db, "SELECT sum(cost_usd) FROM ai_usage WHERE day>=?", (today().replace(day=1).isoformat(),))
    revenue_month = sub["mrr_cents"] / 100
    cost_brl_30 = total_cost * rate
    cache_saving = 0.0
    price = telemetry.settings()["prices"].get(telemetry.conf("model"), {})
    if chat and chat.get("cached_tokens"):
        cache_saving = chat["cached_tokens"] * (price.get("in", 0) - price.get("cached", 0)) / 1e6
    return dict(days=days, by_kind=by_kind, total_cost=total_cost, cost_brl=cost_brl_30, cost_day=cost_day, calls_day=calls_day, tokens_day=tokens_day,
                free=split[0], paid=split[1], cost_per_free_user=safe_div(split[0]["cost"], free_total) * rate,
                cost_per_paid_user=safe_div(split[1]["cost"], paid_total) * rate,
                cost_per_active_free=safe_div(split[0]["cost"], split[0]["users"]) * rate,
                cost_per_active_paid=safe_div(split[1]["cost"], split[1]["users"]) * rate,
                cost_per_answer=safe_div(chat.get("cost") or 0, chat.get("calls") or 0) * rate,
                cache_rate=safe_div(chat.get("cached_tokens") or 0, chat.get("input_tokens") or 0), cache_saving_brl=cache_saving * rate,
                month_cost_brl=month_cost * rate, budget=telemetry.conf("budget_brl_month"),
                margin_brl=revenue_month - cost_brl_30, revenue_brl=revenue_month, rate=rate)


def top_ai_users(db, n=30, limit=15):
    first = days_back(n)[0]
    rate = telemetry.conf("usd_brl")
    rows = _rows(db, """SELECT u.id, u.name, u.email, sum(a.cost_usd) cost, count(*) calls, sum(a.input_tokens+a.output_tokens) tokens,
                        max(a.is_paid) paid FROM ai_usage a JOIN users u ON u.id=a.user_id WHERE a.day>=?
                        GROUP BY u.id ORDER BY cost DESC LIMIT ?""", (first, limit))
    for r in rows:
        r["cost_brl"] = (r["cost"] or 0) * rate
    return rows


# ───────────────────────── Funil ─────────────────────────

def funnel(db, n=30):
    first = days_back(n)[0]
    visitors = _one(db, "SELECT count(DISTINCT visitor) FROM site_events WHERE kind='view' AND day>=?", (first,))
    signups = _one(db, "SELECT count(*) FROM users WHERE substr(created_at,1,10)>=?", (first,))
    asked = _one(db, "SELECT count(DISTINCT user_id) FROM ai_usage WHERE kind='chat' AND day>=?", (first,))
    started = _one(db, "SELECT count(*) FROM billing_orders WHERE created>=strftime('%s',?)", (first,))
    paid = _one(db, """SELECT count(DISTINCT o.id) FROM billing_orders o JOIN billing_invoices i ON i.order_id=o.id
                       WHERE o.created>=strftime('%s',?) AND i.amount>0""", (first,))
    steps = [("Visitantes", visitors), ("Contas criadas", signups), ("Usaram o agente de estudos", asked), ("Iniciaram a assinatura", started), ("Pagaram", paid)]
    out, prev = [], None
    for label, value in steps:
        out.append(dict(label=label, value=value, rate=safe_div(value, prev) if prev is not None else None))
        prev = value or None
    return out


# ───────────────────────── Loja ─────────────────────────

def shop_summary(db, n=30):
    first = days_back(n)[0]
    start = int(datetime.fromisoformat(first).replace(tzinfo=BRT).timestamp())
    paid_status = "('paid','preparing','shipped','delivered')"
    live = int(billing._live_mode())
    row = db.execute(f"""SELECT count(*) n, sum(total) revenue, sum(shipping) shipping, sum(discount+pix_discount) discounts
                         FROM shop_orders WHERE status IN {paid_status} AND livemode=? AND created>=?""", (live, start)).fetchone()
    orders, revenue = row[0] or 0, row[1] or 0
    by_status = dict(db.execute("SELECT status, count(*) FROM shop_orders WHERE livemode=? GROUP BY status", (live,)).fetchall())
    created = _one(db, "SELECT count(*) FROM shop_orders WHERE livemode=? AND created>=?", (live, start))
    days = days_back(n)
    revenue_day = series(db, f"""SELECT strftime('%Y-%m-%d', created, 'unixepoch', '-3 hours') d, sum(total) FROM shop_orders
                                 WHERE status IN {paid_status} AND livemode={live} AND strftime('%Y-%m-%d', created, 'unixepoch', '-3 hours')>=? GROUP BY d""", days)
    uf = _rows(db, f"""SELECT uf, count(*) n, sum(total) revenue FROM shop_orders WHERE status IN {paid_status} AND livemode=? AND created>=?
                       AND uf!='' GROUP BY uf ORDER BY revenue DESC LIMIT 10""", (live, start))
    return dict(orders=orders, revenue_cents=revenue, aov_cents=int(safe_div(revenue, orders)), shipping_cents=row[2] or 0,
                discounts_cents=row[3] or 0, by_status=by_status, conversion=safe_div(orders, created), created=created, days=days,
                revenue_day=revenue_day, uf=uf, abandoned=by_status.get("pending", 0) + by_status.get("awaiting_pix", 0))


# ───────────────────────── Afiliados ─────────────────────────

def affiliate_summary(db):
    return dict(
        affiliates=_one(db, "SELECT count(*) FROM affiliates WHERE active=1"),
        clicks=_one(db, "SELECT sum(clicks) FROM affiliates"),
        signups=_one(db, "SELECT count(*) FROM affiliate_referrals"),
        commissions_cents=_one(db, "SELECT sum(amount_cents) FROM affiliate_commissions"),
        pending_cents=_one(db, "SELECT sum(amount_cents) FROM affiliate_commissions WHERE payout_id IS NULL"),
    )


# ───────────────────────── ICP: perfil de cada usuário ─────────────────────────

def user_profiles(db, search="", limit=50, offset=0, only_paid=False):
    live = int(billing._live_mode())
    now = int(time.time())
    like = f"%{search.lower()}%"
    paid_sql = billing._paid_period('u.id').replace('?', str(live), 1).replace('?', str(now), 1)
    sql = f"""SELECT u.id, u.name, u.email, u.phone_e164, u.created_at, u.disabled,
        coalesce(q.source,'—') source, coalesce(q.medium,'') medium, coalesce(q.campaign,'') campaign, coalesce(q.device,'') device,
        coalesce(q.affiliate,'') affiliate, coalesce(q.landing,'') landing, coalesce(q.lang,'') lang,
        (SELECT max(ts) FROM site_events e WHERE e.user_id=u.id) last_seen,
        (SELECT count(*) FROM site_events e WHERE e.user_id=u.id AND e.kind='view') views,
        (SELECT count(*) FROM ai_usage a WHERE a.user_id=u.id AND a.kind='chat') prompts,
        coalesce((SELECT sum(cost_usd) FROM ai_usage a WHERE a.user_id=u.id),0) ai_cost,
        (EXISTS(SELECT 1 FROM study_manual_licenses m WHERE m.user_id=u.id) OR {paid_sql}) paid,
        coalesce((SELECT sum(i.amount) FROM billing_invoices i JOIN billing_orders o ON o.id=i.order_id
                  WHERE o.user_id=u.id AND o.livemode={live} AND i.amount>0),0) subscription_cents,
        coalesce((SELECT sum(total) FROM shop_orders s WHERE s.user_id=u.id AND s.livemode={live}
                  AND s.status IN ('paid','preparing','shipped','delivered')),0) shop_cents,
        (SELECT count(*) FROM shop_orders s WHERE s.user_id=u.id AND s.status IN ('paid','preparing','shipped','delivered')) shop_orders
        FROM users u LEFT JOIN user_acquisition q ON q.user_id=u.id
        WHERE (?='' OR lower(u.name) LIKE ? OR lower(u.email) LIKE ?)
        ORDER BY u.id DESC LIMIT ? OFFSET ?"""
    return _rows(db, sql, (search, like, like, limit, offset))
