"""Consultas de métricas para o painel do dono. Só leitura; nada aqui altera dados."""
import json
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


# ───────────────────────── Gente, robôs e as visitas do dono ─────────────────────────

# O que só acontece quando alguém usa a página: o aviso dela (telemetry.record_human) e os toques no gerador de cartões.
HUMAN_KINDS = ("human", "card_daily", "card_edit", "card_format", "card_text", "card_photo", "card_download", "card_share")


def house_ids(db):
    """Contas do dono: a do painel e as que têm o mesmo celular dela (contas de teste)."""
    from accounts import _setting
    owner = db.execute("SELECT id, phone_e164 FROM users WHERE google_sub=? AND auth_provider='google'",
                       (_setting("OWNER_GOOGLE_SUB") or "",)).fetchone()
    if owner is None:
        return []
    if not owner[1]:
        return [owner[0]]
    return sorted(row[0] for row in db.execute("SELECT id FROM users WHERE id=? OR phone_e164=?", (owner[0], owner[1])))


def crowd(db, n=30, first=None):
    """Separa os visitantes do período em gente, casa (o dono) e o resto (robôs e quem saiu antes de dar sinal).

    Gente é quem deu um sinal de uso (HUMAN_KINDS) ou entrou numa conta. O identificador já é de um dia só, então basta
    ele. Casa são os identificadores do dia em que uma conta do dono apareceu, mesmo nas páginas abertas sem login.
    `people` e `house_users` saem em JSON para as consultas filtrarem com json_each, num parâmetro só."""
    first = first or days_back(n)[0]
    house_users = json.dumps(house_ids(db))
    kinds = ",".join("?" for _ in HUMAN_KINDS)
    seen, house = set(), set()
    for visitor, mine in db.execute(f"""SELECT visitor, max(coalesce(user_id IN (SELECT value FROM json_each(?)), 0))
                                        FROM site_events WHERE day>=? AND (kind IN ({kinds}) OR user_id IS NOT NULL)
                                        GROUP BY visitor""", (house_users, first, *HUMAN_KINDS)):
        (house if mine else seen).add(visitor)
    total = _one(db, "SELECT count(DISTINCT visitor) FROM site_events WHERE kind='view' AND day>=?", (first,))
    known = seen | house
    known_views = _one(db, """SELECT count(DISTINCT visitor) FROM site_events WHERE kind='view' AND day>=?
                              AND visitor IN (SELECT value FROM json_each(?))""", (first, json.dumps(sorted(known)))) if known else 0
    since = db.execute("SELECT min(day) FROM site_events WHERE kind='human'").fetchone()[0]
    return dict(people=json.dumps(sorted(seen)), house_users=house_users, n_people=len(seen), n_house=len(house),
                n_other=total - known_views, since=since, partial=since is None or since > first)


def _only(who):
    """Trecho de SQL e parâmetros que deixam só gente em site_events. Sem `who`, conta tudo."""
    return (" AND visitor IN (SELECT value FROM json_each(?))", (who["people"],)) if who else ("", ())


def _guests(who, column):
    """O mesmo para as tabelas de contas e pedidos: tira as contas do dono."""
    return (f" AND ({column} IS NULL OR {column} NOT IN (SELECT value FROM json_each(?)))", (who["house_users"],)) if who else ("", ())


# ───────────────────────── Audiência ─────────────────────────

def audience(db, n=30, who=None):
    """Audiência do período. Com `who` (de crowd), só gente e sem as contas do dono."""
    days = days_back(n)
    first = days[0]
    only, ids = _only(who)
    guest_user, mine = _guests(who, "user_id")
    guest_account, _ = _guests(who, "id")
    views = series(db, f"SELECT day, count(*) FROM site_events WHERE kind='view' AND day>=?{only} GROUP BY day", days, ids)
    visitors = series(db, f"SELECT day, count(DISTINCT visitor) FROM site_events WHERE kind='view' AND day>=?{only} GROUP BY day", days, ids)
    signups = series(db, f"SELECT substr(created_at,1,10) d, count(*) FROM users WHERE created_at>=?{guest_account} GROUP BY d", days, mine)
    active = series(db, f"SELECT day, count(DISTINCT user_id) FROM site_events WHERE user_id IS NOT NULL AND day>=?{guest_user} GROUP BY day", days, mine)
    t = today()

    def uniq(back):
        start = (t - timedelta(days=back - 1)).isoformat()
        return _one(db, f"SELECT count(DISTINCT user_id) FROM site_events WHERE user_id IS NOT NULL AND day>=?{guest_user}", (start, *mine))

    pages = _rows(db, f"""SELECT path, count(*) views, count(DISTINCT visitor) visitors FROM site_events
                          WHERE kind='view' AND day>=?{only} GROUP BY path ORDER BY views DESC LIMIT 15""", (first, *ids))
    hours = [0] * 24
    for hour, count in db.execute(f"SELECT hour, count(*) FROM site_events WHERE kind='view' AND day>=?{only} GROUP BY hour", (first, *ids)):
        hours[hour] = count
    return dict(days=days, views=views, visitors=visitors, signups=signups, active=active, dau=uniq(1), wau=uniq(7), mau=uniq(30),
                pages=pages, hours=hours, total_views=sum(views), total_visitors=_one(db, f"SELECT count(DISTINCT visitor) FROM site_events WHERE kind='view' AND day>=?{only}", (first, *ids)),
                total_signups=sum(signups), users_total=_one(db, f"SELECT count(*) FROM users WHERE 1=1{guest_account}", mine))


def breakdown(db, column, n=30, kind="view", limit=12, who=None):
    assert column in ("source", "medium", "device", "browser", "os", "lang", "campaign")
    first = days_back(n)[0]
    only, ids = _only(who)
    rows = _rows(db, f"""SELECT {column} label, count(DISTINCT visitor) visitors, count(*) views FROM site_events
                         WHERE kind=? AND day>=? AND {column}!=''{only} GROUP BY {column} ORDER BY visitors DESC LIMIT ?""", (kind, first, *ids, limit))
    total = sum(r["visitors"] for r in rows) or 1
    for r in rows:
        r["share"] = r["visitors"] / total
    return rows


# ───────────────────────── Chegadas pela busca do Google ─────────────────────────

# Grupos de página de entrada, na ordem em que aparecem quando empatam. "Outras" fica sempre por último.
LANDING_GROUPS = (("/versiculos-sobre", "Temas (/versiculos-sobre)"), ("/humor", "Sentimentos (/humor)"),
                  ("/biblia", "Capítulos (/biblia)"), ("/", "Início (/)"))
OTHER_GROUP = "Outras"


def landing_group(path):
    for prefix, label in LANDING_GROUPS:
        if path == prefix or (prefix != "/" and path.startswith(prefix + "/")):
            return label
    return OTHER_GROUP


def landing_name(path):
    """Nome curto de uma página de entrada: "/biblia/PSA/91" vira "Salmo 91". Sem nome conhecido, o próprio endereço."""
    import corpus
    from journey_content import MOOD_BY_SLUG, MOOD_SEARCH_TITLES, THEME_BY_SLUG
    parts = path.strip("/").split("/")
    if path == "/":
        return "Início"
    if len(parts) == 3 and parts[0] == "biblia" and parts[1] in corpus.BOOKS and parts[2].isdigit():
        return ("Salmo" if parts[1] == "PSA" else corpus.BOOKS[parts[1]]) + " " + parts[2]
    if len(parts) == 2 and parts[0] == "versiculos-sobre" and parts[1] in THEME_BY_SLUG:
        return THEME_BY_SLUG[parts[1]][1]
    if len(parts) == 2 and parts[0] == "humor" and parts[1] in MOOD_BY_SLUG:
        return MOOD_SEARCH_TITLES.get(parts[1]) or MOOD_BY_SLUG[parts[1]][1]
    return path[:48]


def search_arrivals(db, today_date, source="google", days=7, top=5, who=None):
    """Visitas que chegaram pela busca (Google, por padrão) nos `days` dias completos antes de `today_date`, e no período
    igual anterior, para comparar.

    Como a origem é gravada: cada visualização em site_events leva a origem guardada na sessão do navegador
    (session["touch"]), que é a PRIMEIRA origem de fora daquela sessão, e não a da própria página. Quem chega pelo Google
    tem todas as páginas seguintes marcadas como "google", inclusive em outro dia enquanto a sessão durar.
    Por isso uma visita aqui é uma pessoa (o identificador diário do visitante) num dia, e a página de entrada é a
    primeira que ela abriu naquele dia. Recarregar ou navegar pelo site não infla o número. Só conta medium='busca'
    (resultado orgânico); anúncio do Google com utm_source=google fica de fora.

    `who` (de crowd, com os dois períodos dentro) deixa só gente: há robô que finge ter vindo do Google."""
    end = today_date
    start = end - timedelta(days=days)
    previous_start = start - timedelta(days=days)
    only, ids = _only(who)
    rows = db.execute(f"""SELECT e.day, e.path FROM site_events e JOIN (
                              SELECT min(id) first FROM site_events
                              WHERE day>=? AND day<? AND kind='view' AND source=? AND medium='busca'{only}
                              GROUP BY day, visitor) f ON e.id=f.first""",
                      (previous_start.isoformat(), end.isoformat(), source, *ids)).fetchall()
    cutoff = start.isoformat()
    current = [row[1] for row in rows if row[0] >= cutoff]
    groups, pages = {}, {}
    for path in current:
        label = landing_group(path)
        groups[label] = groups.get(label, 0) + 1
        pages[path] = pages.get(path, 0) + 1
    order = {label: i for i, (_prefix, label) in enumerate(LANDING_GROUPS)}
    group_rows = sorted(groups.items(), key=lambda item: (item[0] == OTHER_GROUP, -item[1], order.get(item[0], 99)))
    page_rows = sorted(pages.items(), key=lambda item: (-item[1], item[0]))[:top]
    return dict(start=start, end=end - timedelta(days=1), visits=len(current), previous=len(rows) - len(current),
                groups=[dict(label=label, visits=n) for label, n in group_rows],
                pages=[dict(path=path, name=landing_name(path), visits=n) for path, n in page_rows])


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

def funnel(db, n=30, who=None):
    first = days_back(n)[0]
    only, ids = _only(who)
    guest_user, mine = _guests(who, "user_id")
    guest_account, _ = _guests(who, "id")
    guest_order, _ = _guests(who, "o.user_id")
    visitors = _one(db, f"SELECT count(DISTINCT visitor) FROM site_events WHERE kind='view' AND day>=?{only}", (first, *ids))
    signups = _one(db, f"SELECT count(*) FROM users WHERE substr(created_at,1,10)>=?{guest_account}", (first, *mine))
    asked = _one(db, f"SELECT count(DISTINCT user_id) FROM ai_usage WHERE kind='chat' AND day>=?{guest_user}", (first, *mine))
    started = _one(db, f"SELECT count(*) FROM billing_orders WHERE created>=strftime('%s',?){guest_user}", (first, *mine))
    paid = _one(db, f"""SELECT count(DISTINCT o.id) FROM billing_orders o JOIN billing_invoices i ON i.order_id=o.id
                        WHERE o.created>=strftime('%s',?) AND i.amount>0{guest_order}""", (first, *mine))
    steps = [("Visitantes", visitors), ("Contas criadas", signups), ("Usaram o agente de estudos", asked), ("Iniciaram a assinatura", started), ("Pagaram", paid)]
    out, prev = [], None
    for label, value in steps:
        out.append(dict(label=label, value=value, rate=safe_div(value, prev) if prev is not None else None))
        prev = value or None
    return out


def card_funnel(db, n=30, who=None):
    """Cartão do versículo: quantos visitantes abriram o gerador, trocaram o fundo, baixaram e tocaram em Compartilhar.
    Conta visitantes distintos (o identificador muda a cada dia), não toques; quem pede "Não rastrear" fica de fora."""
    first = days_back(n)[0]
    only, ids = _only(who)
    opened = _one(db, f"""SELECT count(DISTINCT visitor) FROM site_events WHERE kind='view' AND day>=?
                          AND path LIKE '/cartao/%' AND path NOT LIKE '/cartao/%.png'{only}""", (first, *ids))

    def did(kind):
        return _one(db, f"SELECT count(DISTINCT visitor) FROM site_events WHERE kind=? AND day>=?{only}", (kind, first, *ids))

    steps = [("Abriram o gerador", opened), ("Trocaram o fundo", did("card_edit")), ("Trocaram o formato", did("card_format")),
             ("Mexeram no texto", did("card_text")),
             ("Usaram uma foto", did("card_photo")),
             ("Baixaram", did("card_download")), ("Tocaram em Compartilhar", did("card_share"))]
    out = [dict(label=label, value=value, rate=safe_div(value, opened) if i else None) for i, (label, value) in enumerate(steps)]
    # A volta: quem abriu um cartão recebido (/c/<código>, inclusive digitando o endereço do rodapé) e as contas novas
    # cuja primeira origem foi um cartão (telemetry.attach_acquisition).
    back = dict(
        opened=_one(db, f"SELECT count(DISTINCT visitor) FROM site_events WHERE kind='view' AND day>=? AND path LIKE '/c/%'{only}", (first, *ids)),
        made=_one(db, f"""SELECT count(DISTINCT visitor) FROM site_events WHERE kind='view' AND day>=? AND source='cartao'
                          AND path LIKE '/cartao/%'{only}""", (first, *ids)),
        accounts=_one(db, "SELECT count(*) FROM user_acquisition WHERE source='cartao' AND first_seen>=?", (first,)))
    channels = {row[0] or "folha": row[1] for row in db.execute(
        f"SELECT detail, count(DISTINCT visitor) FROM site_events WHERE kind='card_share' AND day>=?{only} GROUP BY detail", (first, *ids))}
    styles = _rows(db, f"""SELECT detail label, count(DISTINCT visitor) n FROM site_events WHERE kind='card_edit' AND day>=?{only}
                          GROUP BY detail ORDER BY n DESC""", (first, *ids))
    formats = _rows(db, f"""SELECT detail label, count(DISTINCT visitor) n FROM site_events WHERE kind='card_format' AND day>=?{only}
                           GROUP BY detail ORDER BY n DESC""", (first, *ids))
    daily = {row[0]: row[1] for row in db.execute(
        f"SELECT detail, count(DISTINCT visitor) FROM site_events WHERE kind='card_daily' AND day>=?{only} GROUP BY detail", (first, *ids))}
    texts = _rows(db, f"""SELECT detail label, count(DISTINCT visitor) n FROM site_events WHERE kind='card_text' AND day>=?{only}
                         GROUP BY detail ORDER BY n DESC LIMIT 8""", (first, *ids))
    return dict(steps=out, channels=channels, styles=styles, formats=formats, texts=texts, back=back, daily=daily)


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
