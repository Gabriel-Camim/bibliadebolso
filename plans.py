"""Planos por uso: um saldo de créditos por período de cobrança, níveis e upgrade.

Ideia
  O assinante paga um valor fixo (padrão R$ 29,99) e recebe um saldo de CRÉDITOS por período de
  cobrança. 1 crédito = R$ 0,01 de custo REAL de IA, medido pelo mesmo registro que alimenta o painel
  de custos (ai_usage): respostas do guia, conversa ao vivo, transcrição e leitura em voz das respostas.
  Quando o saldo acaba, a IA para até a renovação, ou a pessoa sobe de nível e a diferença é cobrada
  proporcionalmente. Assim a margem é conhecida de antemão: cada nível tem um teto de custo.

Estrutura
  Nível base ("essencial") = a oferta que já existia (billing_offer*), mais nome e créditos em billing_plan_meta.
  Níveis acima = linhas de billing_tiers. Tudo em modo de teste e de produção separados, como a oferta.
  Preço e texto de cada nível são editados em /ademir/planos; os créditos vêm de lá também.
"""
import math
import time
from datetime import datetime

from flask import Blueprint, current_app, flash, g, redirect, render_template, request, url_for

import billing
import telemetry
from accounts import _is_owner, admin_required, login_required
import core
from core import get_db

bp = Blueprint("plans", __name__)

BASE = "essencial"
BASE_CREDITS = 1200
# Planos personalizados pela IA ("O que estou passando") por período de cobrança, por nível. Cada um é uma chamada à OpenAI.
BASE_PLAN_AI = 4
TIER_PLAN_AI = {"plus": 10, "pro": 30}
DEFAULT_PRICE_CENTS = 2999
TIER_SEEDS = (
    ("plus", "Plus", "Mais chat de voz e leitura em voz para quem estuda todos os dias.", 5999, 2600, 10),
    ("pro", "Pro", "Para líderes, grupos de estudo e uso intenso.", 11999, 5400, 20),
)
# Contas que contam na franquia (o que a pessoa USA na IA). Leitura em voz dos versículos do site não conta.
BILLABLE_SQL = "(kind IN ('chat','stt','realtime') OR (kind='tts' AND voice=1))"


# ───────────────────────── Esquema ─────────────────────────

def init_plans(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS billing_plan_meta(
            livemode INTEGER PRIMARY KEY CHECK(livemode IN (0,1)),
            name TEXT NOT NULL, credits INTEGER NOT NULL CHECK(credits>=0));
        CREATE TABLE IF NOT EXISTS billing_tiers(
            code TEXT NOT NULL CHECK(code GLOB '[a-z0-9-]*' AND length(code) BETWEEN 2 AND 24),
            livemode INTEGER NOT NULL CHECK(livemode IN (0,1)),
            name TEXT NOT NULL, description TEXT NOT NULL DEFAULT '',
            price_cents INTEGER NOT NULL DEFAULT 0, credits INTEGER NOT NULL DEFAULT 0,
            sort INTEGER NOT NULL DEFAULT 100, published INTEGER NOT NULL DEFAULT 0,
            revision INTEGER NOT NULL DEFAULT 1,
            PRIMARY KEY(code, livemode));
    """)
    for table in ("billing_plan_meta", "billing_tiers"):
        if "plan_ai" not in {r["name"] for r in db.execute(f"PRAGMA table_info({table})")}:
            db.execute(f"ALTER TABLE {table} ADD COLUMN plan_ai INTEGER NOT NULL DEFAULT 0 CHECK(plan_ai>=0)")
            if table == "billing_plan_meta":
                db.execute("UPDATE billing_plan_meta SET plan_ai=?", (BASE_PLAN_AI,))
            else:
                for code, amount in TIER_PLAN_AI.items():
                    db.execute("UPDATE billing_tiers SET plan_ai=? WHERE code=?", (amount, code))
    for mode in (0, 1):
        db.execute("INSERT OR IGNORE INTO billing_plan_meta(livemode,name,credits,plan_ai) VALUES(?,?,?,?)", (mode, "Essencial", BASE_CREDITS, BASE_PLAN_AI))
        for code, name, description, price, credits, sort in TIER_SEEDS:
            db.execute("""INSERT OR IGNORE INTO billing_tiers(code,livemode,name,description,price_cents,credits,sort,plan_ai)
                          VALUES(?,?,?,?,?,?,?,?)""", (code, mode, name, description, price, credits, sort, TIER_PLAN_AI.get(code, 0)))
    # A oferta base nasce em rascunho sem preço; o padrão proposto é R$ 29,99 (ainda não publicado).
    for table in ("billing_offer", "billing_offer_live"):
        db.execute(f"UPDATE {table} SET price_cents=? WHERE id=1 AND price_cents=0 AND published=0 AND revision=1", (DEFAULT_PRICE_CENTS,))


# ───────────────────────── Catálogo ─────────────────────────

def _tier(row):
    return dict(code=row["code"], name=row["name"], title=row["name"], description=row["description"], note="",
                price_cents=row["price_cents"], credits=row["credits"], plan_ai=row["plan_ai"], published=bool(row["published"]),
                revision=row["revision"], sort=row["sort"], base=False)


def catalog(db, published_only=False):
    rows = catalog_with_offer(db)[1]
    return [p for p in rows if p["published"]] if published_only else rows


def catalog_with_offer(db):
    """(linha da oferta, todos os planos) numa única viagem ao banco; a vitrine precisa dos dois."""
    return catalog_batch(db)[:2]


def catalog_batch(db, extra=()):
    """Como catalog_with_offer, levando outras leituras na mesma viagem. Devolve (oferta, planos, cursores das extras)."""
    mode = int(billing._live_mode())
    # As três leituras vão numa só viagem ao banco.
    offer_rows, meta_rows, tier_rows, *extra_cursors = core.query_many(db, [
        (f"SELECT * FROM {billing._offer_table()} WHERE id=1", ()),
        ("SELECT name,credits,plan_ai FROM billing_plan_meta WHERE livemode=?", (mode,)),
        ("SELECT * FROM billing_tiers WHERE livemode=? ORDER BY sort,price_cents", (mode,)), *extra])
    offer, meta = offer_rows.fetchone(), meta_rows.fetchone()
    base = dict(code=BASE, name=meta["name"] if meta else "Essencial", title=offer["title"], description=offer["description"],
                note=offer["note"], price_cents=offer["price_cents"], credits=meta["credits"] if meta else BASE_CREDITS,
                plan_ai=meta["plan_ai"] if meta else BASE_PLAN_AI,
                published=bool(offer["published"]), revision=offer["revision"], sort=0, base=True)
    rows = [base] + [_tier(r) for r in tier_rows]
    return offer, rows, extra_cursors


def get_plan(db, code):
    return next((p for p in catalog(db) if p["code"] == (code or BASE)), None)


def tier_row(db, code):
    """Usado pelo checkout: devolve o nível como dicionário, ou None."""
    plan = get_plan(db, code)
    return plan


# ───────────────────────── Franquia e uso ─────────────────────────

def _add_months(stamp, months):
    moment = datetime.fromtimestamp(stamp, telemetry.BRT)
    month = moment.month - 1 + months
    year, month = moment.year + month // 12, month % 12 + 1
    day = min(moment.day, [31, 29 if year % 4 == 0 and (year % 100 or year % 400 == 0) else 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31][month - 1])
    return int(moment.replace(year=year, month=month, day=day).timestamp())


def _calendar_month(now):
    first = datetime.fromtimestamp(now, telemetry.BRT).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    return int(first.timestamp()), _add_months(int(first.timestamp()), 1)


def active_order(db, user_id):
    """O pedido com período pago vigente (mesmas regras de billing._paid_period), com o fim do período."""
    return db.execute(_ACTIVE_ORDER_SQL, (user_id, int(billing._live_mode()), int(time.time()))).fetchone()


_ACTIVE_ORDER_SQL = """
        SELECT o.id, o.plan, o.subscription, o.customer, max(i.period_end) AS period_end
        FROM billing_orders o JOIN billing_invoices i ON i.order_id=o.id
        WHERE o.user_id=? AND o.livemode=? AND coalesce(o.sub_status,'') NOT IN ('canceled','unpaid','incomplete_expired','paused')
          AND i.period_end>? AND i.amount + coalesce((SELECT sum(a.amount) FROM billing_adjustments a WHERE a.invoice=i.invoice),0)>0
        GROUP BY o.id ORDER BY period_end DESC LIMIT 1"""


def credits_for_cost(cost_usd):
    return math.ceil(round(cost_usd * float(telemetry.conf("usd_brl")) * 100, 6))


def cost_between(db, user_id, start, end, now=None):
    """Custo em US$ do que a pessoa usou na IA no período. Conversa ao vivo aberta conta pelo tempo decorrido."""
    now = now or int(time.time())
    cap = int(telemetry.conf("realtime_max_session_min")) * 60
    total_rows, open_rows = core.query_many(db, [
        (f"""SELECT coalesce(sum(cost_usd),0) FROM ai_usage WHERE user_id=? AND ts>=? AND ts<? AND status='ok' AND {BILLABLE_SQL}""",
         (user_id, start, end)),
        ("SELECT ts, model FROM ai_usage WHERE user_id=? AND kind='realtime' AND status='open' AND ts>=? AND ts<?", (user_id, start, end))])
    total = total_rows.fetchone()[0]
    for row in open_rows:
        total += telemetry.minutes_cost(row["model"], min(cap, max(0, now - row["ts"])))
    return float(total)


def usage(db, user_id, user=None, now=None):
    """Franquia de créditos do assinante no período atual. None para quem não tem plano pago."""
    return usage_with(db, user_id, user, now)[0]


def usage_with(db, user_id, user=None, now=None, extra=()):
    """Como usage(), mas leva junto outras leituras na mesma viagem ao banco. Devolve (franquia, cursores das extras)."""
    now = now or int(time.time())
    cursors = core.query_many(db, [
        (_ACTIVE_ORDER_SQL, (user_id, int(billing._live_mode()), int(time.time()))),
        ("SELECT expires_at FROM study_manual_licenses WHERE user_id=? AND livemode=? AND (expires_at IS NULL OR expires_at>?)",
         (user_id, int(billing._live_mode()), now)), *extra])
    order, manual = cursors[0].fetchone(), cursors[1].fetchone()
    return _franchise(db, user_id, user, now, order, manual), cursors[2:]


def _franchise(db, user_id, user, now, order, manual):
    owner = bool(user and _is_owner(user))
    if not order and not manual and not owner:
        return None
    plans = {p["code"]: p for p in catalog(db)}
    if order:
        plan = plans.get(order["plan"] or BASE) or plans[BASE]
        end = int(order["period_end"])
        start = _add_months(end, -1)
        source = "assinatura"
    else:
        plan = plans[BASE]
        start, end = _calendar_month(now)
        source = "licença" if manual else "dono"
    allowance = int(plan["credits"])
    used = credits_for_cost(cost_between(db, user_id, start, end, now))
    unlimited = owner and not order
    return dict(plan=plan, code=plan["code"], name=plan["name"], allowance=allowance, used=used,
                left=max(0, allowance - used), pct=min(100, round(100 * used / allowance)) if allowance else 100,
                start=start, end=end, source=source, unlimited=unlimited, exhausted=(not unlimited) and used >= allowance)


def exhausted(db, user_id, user=None):
    """(esgotado, uso). Quem não tem plano pago nunca 'esgota' aqui (vale a franquia gratuita)."""
    info = usage(db, user_id, user)
    return bool(info and info["exhausted"]), info


def exhausted_reply(info):
    """Resposta padrão ao esgotar a franquia, com o caminho do upgrade."""
    higher = [p for p in catalog(db=get_db(), published_only=True) if p["price_cents"] > info["plan"]["price_cents"]]
    message = (f"Você usou todo o saldo do plano {info['name']} neste período. "
               + ("Ele volta na renovação" if info["source"] == "assinatura" else "Ele volta no próximo mês")
               + (", ou você pode subir de plano agora." if higher else "."))
    return dict(code="credits_exhausted", message=message, url=url_for("plans.account_plan"), can_upgrade=bool(higher))


# Equivalências para a pessoa entender o saldo. Valores aproximados, calculados do custo médio real quando houver.
def equivalents(db, credits):
    usd_brl = float(telemetry.conf("usd_brl"))
    # A média não depende do plano: uma consulta por página, não uma por cartão.
    if "plan_avg_question" not in g:
        row = db.execute("SELECT avg(cost_usd), count(*) FROM (SELECT cost_usd FROM ai_usage WHERE kind='chat' AND status='ok' AND cost_usd>0 ORDER BY id DESC LIMIT 500)").fetchone()
        g.plan_avg_question = row[0] if row[1] >= 20 else 0.002          # com poucos dados reais, usa uma média de referência
    avg = g.plan_avg_question
    per_question = max(0.2, avg * usd_brl * 100)
    import realtime
    live_model = realtime.ELEVEN_AGENT_MODEL if realtime.provider() == "elevenlabs" else telemetry.conf("realtime_model")
    per_minute_live = telemetry.minutes_cost(live_model, 60) * usd_brl * 100 or 33
    per_read = max(1.0, 900 / 1000 * telemetry.settings()["prices"].get(telemetry.conf("eleven_model"), {}).get("per_1k_chars", 0.08) * usd_brl * 100)
    return dict(questions=int(credits / per_question), live_minutes=int(credits / per_minute_live), reads=int(credits / per_read))


def margin(db, plan):
    """Quanto sobra por assinante se ele gastar TODO o saldo (pior caso) e se gastar metade."""
    fee = plan["price_cents"] * float(telemetry.conf("plan_fee_pct")) / 100 + float(telemetry.conf("plan_fee_fixed_cents"))
    tax = plan["price_cents"] * float(telemetry.conf("plan_tax_pct")) / 100
    net = plan["price_cents"] - fee - tax
    worst = net - plan["credits"]
    half = net - plan["credits"] / 2
    pct = (lambda v: round(100 * v / plan["price_cents"], 1) if plan["price_cents"] else 0)
    return dict(net=net, worst=worst, half=half, worst_pct=pct(worst), half_pct=pct(half), fee=fee, tax=tax)


# ───────────────────────── Tela do assinante: plano e upgrade ─────────────────────────

@bp.get("/conta/plano")
@login_required
def account_plan():
    db = get_db()
    info = usage(db, g.user["id"], g.user)
    order = active_order(db, g.user["id"])
    higher = []
    if info:
        higher = [p for p in catalog(db, published_only=True) if p["price_cents"] > info["plan"]["price_cents"]]
    free_left = None
    if not info:
        import study
        free_left = study._free_remaining(db, g.user["id"], int(time.time()))
    import panel
    return render_template("account_plan.html", profile=panel.profile_of(db, g.user["id"]), info=info, order=order, higher=higher, free_left=free_left,
                           free_limit=int(telemetry.conf("free_prompts")), eq=equivalents(db, info["allowance"]) if info else None,
                           plans=catalog(db, published_only=True), eq_for=lambda c: equivalents(db, c), ready=billing._configured(),
                           live=billing._live_mode(), section="plano")


@bp.post("/conta/plano/upgrade")
@login_required
def upgrade():
    db = get_db()
    info = usage(db, g.user["id"], g.user)
    order = active_order(db, g.user["id"])
    target = get_plan(db, request.form.get("plan"))
    if not info or not order or not order["subscription"] or info["source"] != "assinatura":
        flash("O upgrade vale para quem tem assinatura ativa.")
        return redirect(url_for("plans.account_plan"))
    if (not target or not target["published"] or target["price_cents"] <= info["plan"]["price_cents"]
            or request.form.get("revision", type=int) != target["revision"]):
        flash("Esse plano mudou ou não está disponível. Confira os detalhes e tente de novo.")
        return redirect(url_for("plans.account_plan"))
    try:
        billing.upgrade_subscription(db, order, target)
    except billing.StripeUnavailable:
        flash("Não consegui concluir o upgrade agora. Confira o cartão no portal de cobrança ou tente de novo.")
        return redirect(url_for("plans.account_plan"))
    flash(f"Pronto: você agora está no plano {target['name']}. A diferença foi cobrada proporcionalmente aos dias que faltam.", "toast")
    return redirect(url_for("plans.account_plan"), code=303)


# ───────────────────────── Administração ─────────────────────────

def _cents(raw):
    import re
    raw = (raw or "").strip().replace(",", ".")
    if not re.fullmatch(r"[0-9]{1,5}(\.[0-9]{1,2})?", raw or "x"):
        raise ValueError("Use um preço em reais com até duas casas decimais.")
    whole, _, fraction = raw.partition(".")
    return int(whole) * 100 + int(fraction.ljust(2, "0"))


@bp.get("/ademir/planos")
@admin_required
def admin_plans():
    db = get_db()
    rows = catalog(db)
    return render_template("admin_plans.html", plans=rows, cfg=telemetry.settings(db, fresh=True),
                           margins={p["code"]: margin(db, p) for p in rows}, eq={p["code"]: equivalents(db, p["credits"]) for p in rows},
                           live=billing._live_mode(), mode="live" if billing._live_mode() else "test")


@bp.post("/ademir/planos")
@admin_required
def admin_plans_save():
    db = get_db()
    form = request.form
    if form.get("offer_mode") != ("live" if billing._live_mode() else "test"):
        flash("O ambiente da cobrança mudou. Confira antes de salvar.")
        return redirect(url_for("plans.admin_plans"))
    mode = int(billing._live_mode())
    try:
        section = form.get("section")
        if section == "economics":
            for key, low, high in (("plan_fee_pct", 0, 20), ("plan_fee_fixed_cents", 0, 500), ("plan_tax_pct", 0, 60)):
                value = float((form.get(key) or "").replace(",", "."))
                if not low <= value <= high:
                    raise ValueError("Valor fora do intervalo.")
                telemetry.save_setting(db, key, value)
        elif section == "base":
            credits = int(form.get("credits", ""))
            plan_ai = int(form.get("plan_ai", "0") or 0)
            name = form.get("name", "").strip()
            if not (1 <= len(name) <= 40 and 0 <= credits <= 1_000_000 and 0 <= plan_ai <= 1000):
                raise ValueError("Informe um nome de até 40 letras, os créditos e os planos personalizados do período.")
            with db:
                db.execute("UPDATE billing_plan_meta SET name=?, credits=?, plan_ai=? WHERE livemode=?", (name, credits, plan_ai, mode))
        elif section == "tier":
            code = form.get("code", "")
            name = form.get("name", "").strip()
            description = form.get("description", "").strip()
            credits = int(form.get("credits", ""))
            plan_ai = int(form.get("plan_ai", "0") or 0)
            cents = _cents(form.get("price"))
            publish = form.get("published") == "on"
            sort = int(form.get("sort", "100"))
            if not (1 <= len(name) <= 40 and len(description) <= 200 and 0 <= credits <= 1_000_000 and 0 <= sort <= 1000 and 0 <= plan_ai <= 1000):
                raise ValueError("Confira nome, descrição, créditos e ordem.")
            if publish and cents < 50:
                raise ValueError("Para publicar, o valor mensal precisa ser de pelo menos R$ 0,50.")
            with db:
                updated = db.execute("""UPDATE billing_tiers SET name=?,description=?,price_cents=?,credits=?,plan_ai=?,sort=?,published=?,revision=revision+1
                                        WHERE code=? AND livemode=? AND revision=?""",
                                     (name, description, cents, credits, plan_ai, sort, int(publish), code, mode, form.get("revision", type=int)))
            if not updated.rowcount:
                raise ValueError("O plano foi alterado em outra aba. Confira antes de salvar.")
        elif section == "new":
            import re
            code = form.get("code", "").strip().lower()
            if not re.fullmatch(r"[a-z0-9-]{2,24}", code) or code == BASE:
                raise ValueError("O código tem de 2 a 24 letras minúsculas, números ou hífen.")
            with db:
                db.execute("INSERT INTO billing_tiers(code,livemode,name,description,sort) VALUES(?,?,?,?,?)",
                           (code, mode, form.get("name", code).strip()[:40] or code, "", 200))
        else:
            raise ValueError("Seção desconhecida.")
        flash("Salvo.")
    except (ValueError, KeyError) as error:
        flash(f"Não salvei: {error}")
    except Exception as error:      # código duplicado e afins
        current_app.logger.warning("Planos: %s", type(error).__name__)
        flash("Não salvei: esse código já existe.")
    return redirect(url_for("plans.admin_plans"))


def install(app):
    app.jinja_env.filters["creditos"] = lambda n: f"{int(n):,}".replace(",", ".")
    app.jinja_env.filters["dia"] = lambda stamp: datetime.fromtimestamp(int(stamp), telemetry.BRT).strftime("%d/%m/%Y")
