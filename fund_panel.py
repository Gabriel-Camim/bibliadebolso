"""Arrecadação, etapa 13: o painel da campanha e as métricas (seção 9.6 da proposta e final/painel.html).

O que existe nesta etapa
  - /campanhas/<id>/painel para a equipe da igreja: quem tem tesouraria (o responsável pela página tem), quem tem arrecadação
    e o dono do site. 404 para os outros. Com o módulo desligado, só o dono do site, a menos que a campanha já tenha
    contribuições (a igreja continua vendo o dinheiro dela, como na tela da tesouraria).
  - Começa por "O que precisa de você", cada item com a ação ao lado: contestação com o prazo da Stripe, pedido de reembolso
    (reembolsar ali mesmo ou recusar com motivo na tela da tesouraria), comentários esperando aprovação, orações e
    comentários denunciados, pendência no cadastro da Stripe, assinatura do termo e, com a etapa 14 (fund_proofs), as
    contas atrasadas e os comprovantes a enviar com o prazo.
  - Dinheiro com a conta fechando na tela: pagamentos confirmados, menos reembolsos e contestações, é o Recebido (o mesmo
    número da barra da página); menos a taxa do site (a que ficou, depois do que voltou em reembolsos); menos as tarifas da
    Stripe lidas no extrato (etapa 15, fund_recon) é o que chegou à igreja, dividido entre o que já está na conta bancária
    (saques pagos) e o que está em trânsito, com a hora da última conciliação e o aviso quando ela falhou. Antes da primeira
    conciliação, a tela diz que esses números aparecem depois dela, sem número. Saques para o banco e saque com falha.
  - Andamento por item do plano: planejado, recebido (preenchido na ordem do plano, a mesma regra da barra da página) e
    comprovado (etapa 14), e a prestação de contas: comprovado contra o que chegou à igreja, prazo e mínimo.
  - Gráficos em SVG e HTML puros (como _admin_ui.html): contribuições por dia, Pix e cartão, origem das visitas e das
    contribuições, funil visitas → abriram a folha → foram ao pagamento → pagaram, com o denominador escrito.
  - Contagem de quem abriu a folha (sheet_opens em fund_source_daily, por dia e origem, sem pessoa, sem cookie e sem IP):
    o passo 2 sem script e o "Continuar" com script (conta pedida com abrir=1). Mesmas regras da contagem de visitas: sem a
    equipe, sem robôs, respeitando DNT e GPC. A contagem começou na data guardada em fund_settings (sheet_opens_since).
  - Privacidade: contagens de contribuições abaixo de 5 viram "menos de 5" nos gráficos e para quem não é da tesouraria, e
    valores de um grupo com menos de 5 contribuições não aparecem. Quem tem só arrecadação nunca vê quem contribuiu nem um
    valor individual: nem a lista, nem o valor de uma contestação ou de um pedido, e o gráfico por dia mostra contagens. A
    tesouraria vê as últimas contribuições (nome só quando a pessoa deixou) e baixa a planilha (CSV): número do recibo sim,
    o código da contribuição e o e-mail nunca.
  - Dados de teste: o painel soma só as contribuições do ambiente atual (como a página); as de teste ficam fora e a tela diz.

Poucas idas ao banco, e o número não cresce com as contribuições: a campanha com o total, as contribuições (uma linha leve
por contribuição, agregadas aqui), os itens, as visitas, o que precisa de resposta, a conversa e a conta da Stripe.
Valores em centavos; instantes em segundos UTC; dias de Brasília.
"""
import csv
import io
import math
import statistics
import time
from datetime import date, datetime, timedelta

from flask import Blueprint, Response, abort, current_app, render_template, request, url_for

import fund_campaigns as fcamp
import fund_connect
import fund_give
import fund_page
import fund_sign
import fundraising
import staff
from accounts import _is_owner, current_user
from core import defer_write, get_db

bp = Blueprint("fund_panel", __name__)

BRT = fundraising.BRT
FEW = 5                    # abaixo disto, "menos de 5"
CHART_DAYS = 62            # o gráfico por dia mostra no máximo os últimos 62 dias
RECENT = 5                 # últimas contribuições na tela da tesouraria
SINCE_KEY = "sheet_opens_since"
SOURCE_NAMES = {"whatsapp": "WhatsApp", "cartaz": "QR do cartaz", "feed": "Feed da comunidade", "mapa": "Mapa de campanhas",
                "igreja": "Página da igreja", "live": "Transmissão ao vivo", "link": "Link copiado", "direto": "Sem origem marcada"}
GONE = ("expired", "failed", "cancelled")
NO_STRIPE_TODO = ("rascunho", "cancelada", "retirada", "concluida")
WEEKDAYS = ("seg", "ter", "qua", "qui", "sex", "sáb", "dom")


def init(db):
    have = {r[1] for r in db.execute("PRAGMA table_info(fund_source_daily)")}
    if "sheet_opens" not in have:       # quem abriu a folha de contribuição (o passo 2), por dia e origem
        db.execute("ALTER TABLE fund_source_daily ADD COLUMN sheet_opens INTEGER NOT NULL DEFAULT 0")
    db.execute("INSERT OR IGNORE INTO fund_settings(key, value) VALUES(?,?)", (SINCE_KEY, datetime.now(BRT).strftime("%Y-%m-%d")))


def _now():
    return int(time.time())


def money(cents, short=False):
    return fundraising.money(cents, short)


def small(n):
    """A contagem para a tela: abaixo de 5 (e acima de zero) vira "menos de 5", para não apontar ninguém numa igreja pequena."""
    n = int(n or 0)
    if 0 < n < FEW:
        return "menos de 5"
    return f"{n:,}".replace(",", ".")


def plural(n, one, many):
    """'1 contestação', '3 contestações' (sem "menos de 5": para coisas que não são contribuições)."""
    return f"{n} {one if n == 1 else many}"


def contributions_text(n):
    text = small(n)
    return text + (" contribuição" if n == 1 else " contribuições") if text != "menos de 5" else "menos de 5 contribuições"


def pct(part, whole):
    return round(100 * part / whole) if whole else 0


def day_of(stamp):
    return datetime.fromtimestamp(stamp, BRT).date()


def when(stamp, fmt="%d/%m/%Y às %H:%M"):
    return datetime.fromtimestamp(stamp, BRT).strftime(fmt) if stamp else ""


# ───────── quem vê
def viewer(db, camp, user):
    """'tesouraria' (vê as contribuições), 'equipe' (só arrecadação: números sem valor individual), 'dono_site' ou None."""
    if not user:
        return None
    if _is_owner(user):
        return "dono_site"
    perms = staff.perms(db, camp["group_id"], user)
    if "tesouraria" in perms:
        return "tesouraria"
    if "arrecadacao" in perms:
        return "equipe"
    return None


def can_view(db, camp, user):
    """O painel abre para esta pessoa (para os links nas outras telas)."""
    if viewer(db, camp, user) is None:
        return False
    return fund_sign.module_visible(db, user) or _has_money(db, camp["id"])


def _has_money(db, cid):
    return db.execute("SELECT 1 FROM fund_donations WHERE campaign_id=? AND status IN ('paid','refunded') LIMIT 1", (cid,)).fetchone() is not None


def load_or_404(cid):
    db, user = get_db(), current_user()
    camp = fund_page.load(db, cid)
    if camp is None:
        abort(404)
    role = viewer(db, camp, user)
    if role is None:
        abort(404)
    if not fund_sign.module_visible(db, user) and not _has_money(db, cid):
        abort(404)
    if camp["status"] == "agendada" and camp["opens_at"] and camp["opens_at"] <= _now():
        import fund_states
        fund_states.refresh(db, cid)
        camp = fund_page.load(db, cid)
    return db, user, camp, role


# ───────── contagem de quem abriu a folha
def count_sheet(camp, team, source):
    """Conta uma abertura da folha de contribuição (o passo 2) por dia e origem. Sem pessoa, sem cookie, sem IP; não conta a
    equipe, robôs nem quem pede para não ser acompanhado."""
    if team or camp["status"] not in fund_page.INDEXABLE:
        return
    if request.headers.get("DNT") == "1" or request.headers.get("Sec-GPC") == "1":
        return
    import telemetry
    if telemetry.parse_agent(request.headers.get("User-Agent"))[0] == "bot":
        return
    day = datetime.now(BRT).strftime("%Y-%m-%d")
    defer_write("""INSERT INTO fund_source_daily(campaign_id, day, source, views, sheet_opens) VALUES(?,?,?,0,1)
                   ON CONFLICT(campaign_id, day, source) DO UPDATE SET sheet_opens=sheet_opens+1""",
                (camp["id"], day, source if source in fund_page.SOURCES else "direto"))


# ───────── os números
DONATION_SQL = """SELECT d.status, d.method, d.source, d.total_cents, d.fee_cents, d.refunded_cents, d.disputed_cents, d.paid_at,
                         d.created, d.livemode, d.simulated, d.session_id IS NOT NULL AS opened, d.stripe_fee_cents, d.reconciled_at,
                         (SELECT COALESCE(SUM(a.fee_back_cents), 0) FROM fund_adjustments a WHERE a.donation_id=d.id) AS fee_back
                  FROM fund_donations d WHERE d.campaign_id=?"""


def donation_rows(db, cid):
    return [dict(r) for r in db.execute(DONATION_SQL, (cid,))]


def ledger(rows):
    """A conta do dinheiro, a partir das contribuições confirmadas (pagas, com reembolso ou contestação).
    Recebido = pagamentos confirmados − reembolsos − contestações; chegou à igreja (after_fee) = recebido − taxa do site que
    ficou − tarifas da Stripe lidas no extrato (etapa 15: a contribuição que ainda não apareceu no extrato entra sem tarifa)."""
    paid = [r for r in rows if r["status"] in fund_give.SETTLED]
    gross = sum(r["total_cents"] for r in paid)
    refunded = sum(r["refunded_cents"] for r in paid)
    disputed = sum(r["disputed_cents"] for r in paid)
    fee = sum(r["fee_cents"] for r in paid)
    fee_back = min(fee, sum(r["fee_back"] for r in paid))
    kept = max(0, gross - refunded - disputed)
    fee_kept = fee - fee_back
    stripe_fee = sum(r.get("stripe_fee_cents") or 0 for r in paid)
    return {"stripe_fee": stripe_fee, "n_reconciled": sum(1 for r in paid if r.get("reconciled_at")),
            "before_stripe": max(0, kept - fee_kept), "n": len(paid), "gross": gross, "refunded": refunded, "disputed": disputed, "kept": kept,
            "n_refunded": sum(1 for r in paid if r["refunded_cents"]), "n_disputed": sum(1 for r in paid if r["disputed_cents"]),
            "n_kept": sum(1 for r in paid if r["status"] == "paid"), "fee": fee, "fee_back": fee_back, "fee_kept": fee_kept,
            "after_fee": max(0, kept - fee_kept - stripe_fee)}


def typical(rows):
    """Mediana e média do que cada pessoa pagou, só com 5 contribuições ou mais."""
    values = [r["total_cents"] for r in rows if r["status"] == "paid"]
    if len(values) < FEW:
        return None
    return {"median": int(statistics.median(values)), "mean": sum(values) // len(values)}


def by_method(rows):
    kept = [r for r in rows if r["status"] == "paid"]
    total = len(kept)
    out = []
    for key in ("pix", "card"):
        mine = [r for r in kept if r["method"] == key]
        n = len(mine)
        cents = sum(r["total_cents"] - r["refunded_cents"] - r["disputed_cents"] for r in mine)
        out.append({"key": key, "label": fund_give.METHODS[key][0], "n": n, "count": small(n), "few": 0 < n < FEW,
                    "cents": None if n < FEW else cents, "pct": pct(n, total)})
    if any(m["few"] for m in out):          # com um grupo pequeno, o valor do outro também some (senão a conta revela o pequeno)
        for m in out:
            m["cents"] = None
    if total:
        shown = [m for m in out if m["n"]]
        for m in shown:                       # grupo pequeno: largura fixa, para a barra não contar o que o número esconde
            m["width"] = 12 if m["few"] else m["pct"]
        rest = 100 - sum(m["width"] for m in shown if m["few"])
        big = [m for m in shown if not m["few"]]
        for m in big:
            m["width"] = round(rest * m["n"] / sum(x["n"] for x in big)) if big else 0
    return {"total": total, "rows": out, "text": contributions_text(total)}


def by_source(counts):
    """Barras horizontais de {origem: contagem}, da maior para a menor; contagem pequena vira "menos de 5" e não leva %."""
    total = sum(counts.values())
    items = sorted(((k, v) for k, v in counts.items() if v), key=lambda kv: (-kv[1], kv[0]))
    top = items[0][1] if items else 0
    out = []
    for key, n in items:
        few = n < FEW
        out.append({"key": key, "label": SOURCE_NAMES.get(key, key), "count": small(n), "few": few,
                    "pct": None if few or total < FEW else pct(n, total), "width": 4 if few else max(4, round(100 * n / top, 1))})
    return {"total": total, "rows": out}


def visits(db, cid):
    rows = db.execute("SELECT day, source, views, sheet_opens FROM fund_source_daily WHERE campaign_id=?", (cid,)).fetchall()
    by = {}
    for r in rows:
        by[r["source"]] = by.get(r["source"], 0) + r["views"]
    return {"views": sum(r["views"] for r in rows), "opens": sum(r["sheet_opens"] for r in rows), "by_source": by}


def funnel(rows, seen, camp, since):
    """Visitas → abriram a folha → foram ao pagamento → pagaram, com o denominador escrito em cada passo."""
    opened = [r for r in rows if r["opened"] or r["simulated"]]
    paid = [r for r in rows if r["status"] in fund_give.SETTLED]
    steps = [("Visitas à página", seen["views"], None, "Contadas sem cookie: a mesma pessoa em dois aparelhos conta duas vezes."),
             ("Abriram a folha de contribuição", seen["opens"], "das visitas", ""),
             ("Foram para a página de pagamento", len(opened), "de quem abriu a folha", ""),
             ("Pagaram", len(paid), "de quem foi ao pagamento", "Inclui o que depois foi reembolsado ou contestado.")]
    out, top = [], max(1, seen["views"], seen["opens"], len(opened), len(paid))
    prev = None
    for label, n, of, note in steps:
        share = f"{min(100, pct(n, prev))}% {of}" if of and prev is not None and prev >= FEW and n >= FEW else ""
        out.append({"label": label, "count": small(n), "share": share, "note": note,
                    "width": 6 if 0 < n < FEW else max(3, round(100 * n / top)) if n else 0})
        prev = n
    left = [r for r in opened if r["status"] not in fund_give.SETTLED]
    pix = sum(1 for r in left if r["method"] == "pix" and r["status"] in GONE)
    card = sum(1 for r in left if r["method"] == "card" and r["status"] in GONE)
    waiting = sum(1 for r in left if r["status"] in fund_give.OPEN)
    parts = []
    if pix:
        parts.append(f"{small(pix)} {'Pix venceu' if pix == 1 else 'Pix venceram'} ou não {'foi pago' if pix == 1 else 'foram pagos'}")
    if card:
        parts.append(f"{small(card)} com cartão {'ficou' if card == 1 else 'ficaram'} sem pagamento (recusado ou página fechada)")
    if waiting:
        parts.append(f"{small(waiting)} ainda {'pode' if waiting == 1 else 'podem'} ser {'pago' if waiting == 1 else 'pagos'}")
    gap = ""
    if left:
        gap = f"{small(len(left))} não {'concluiu' if len(left) == 1 else 'concluíram'}: " + _join(parts) + "."
    late = None
    start = fund_page._when(camp["published_at"], "%Y-%m-%d") if camp["published_at"] else ""
    if since and start and start < since:
        late = datetime.strptime(since, "%Y-%m-%d").strftime("%d/%m/%Y")
    return {"steps": out, "gap": gap, "since": late}


def _join(parts):
    if len(parts) <= 1:
        return "".join(parts)
    return ", ".join(parts[:-1]) + " e " + parts[-1]


def daily(rows, camp, as_money, today=None):
    """Barras por dia, do primeiro dia da campanha (ou do primeiro pagamento) até hoje, no máximo CHART_DAYS. Com dinheiro
    (tesouraria e dono do site): o valor pago no dia. Sem (só arrecadação): a contagem, e o dia com menos de 5 tem a mesma
    barra baixa para qualquer número de 1 a 4."""
    today = today or fcamp.today()
    paid = [r for r in rows if r["status"] in fund_give.SETTLED and r["paid_at"]]
    if not paid:
        return None
    first = min(day_of(r["paid_at"]) for r in paid)
    if camp["published_at"]:
        first = min(first, day_of(camp["published_at"]))
    last = max(day_of(r["paid_at"]) for r in paid)
    if camp["status"] in ("aberta", "pausada"):
        last = max(last, today)
    first = max(first, last - timedelta(days=CHART_DAYS - 1))
    days = [first + timedelta(days=i) for i in range((last - first).days + 1)]
    cents, count = {d: 0 for d in days}, {d: 0 for d in days}
    for r in paid:
        d = day_of(r["paid_at"])
        if d in cents:
            cents[d] += r["total_cents"]
            count[d] += 1
    values = [cents[d] if as_money else (max(count[d], FEW - 1) if 0 < count[d] < FEW else count[d]) for d in days]
    top = max(values) or 1
    step = _nice_step(top / (100 if as_money else 1))
    lines = []
    if step:
        unit = step * (100 if as_money else 1)
        k = 1
        while unit * k <= top * 1.02 and k <= 4:
            lines.append({"value": unit * k, "label": _axis(unit * k, as_money)})
            k += 1
    peak = max(top, lines[-1]["value"] if lines else 0)
    w, h, left, base, room = 560, 200, 52, 170, 150
    slot = (w - left) / len(days)
    bar = max(2.0, min(28.0, slot * 0.8))
    bars = []
    for i, d in enumerate(days):
        v = values[i]
        height = round(room * v / peak, 1) if v else 0
        x = round(left + i * slot + (slot - bar) / 2, 1)
        n = count[d]
        label = f"{d:%d/%m}: " + (money(cents[d], True) if as_money else ("nenhuma contribuição" if not n else
                                                                         contributions_text(n)))
        bars.append({"x": x, "y": round(base - height, 1), "w": round(bar, 1), "h": height, "sunday": d.weekday() == 6, "title": label,
                     "day": d, "few": not as_money and 0 < n < FEW, "value": money(cents[d], True) if as_money else small(n), "n": n})
    for ln in lines:
        ln["y"] = round(base - room * ln["value"] / peak, 1)
    ticks = sorted({0, len(days) // 2, len(days) - 1})
    axis = [{"x": round(left + i * slot + slot / 2, 1), "label": f"{days[i]:%d/%m}"} for i in ticks]
    total_n = sum(count.values())
    big = sorted((b for b in bars if b["sunday"] and b["n"]), key=lambda b: -(cents[b["day"]] if as_money else b["n"]))[:3]
    desc = f"De {days[0]:%d/%m} a {days[-1]:%d/%m/%Y}."
    if as_money and big:
        desc += " Maiores valores nos domingos: " + ", ".join(f"{b['day']:%d/%m} {money(cents[b['day']], True)}" for b in big) + "."
    return {"bars": bars, "lines": lines, "axis": axis, "w": w, "h": h, "left": left, "money": as_money, "desc": desc,
            "range": f"{days[0]:%d/%m} a {days[-1]:%d/%m}", "total": contributions_text(total_n), "cut": len(days) == CHART_DAYS}


def _nice_step(top):
    """Um passo redondo para 2 a 4 linhas de grade (1, 2, 5 × 10^n)."""
    if top <= 0:
        return 0
    raw = top / 3
    mag = 10 ** math.floor(math.log10(raw)) if raw >= 1 else 1
    for m in (1, 2, 5, 10):
        if raw <= m * mag:
            return m * mag
    return 10 * mag


def _axis(value, as_money):
    if not as_money:
        return str(int(value))
    reais = value // 100
    if reais >= 1000:
        k = reais / 1000
        return "R$ " + (f"{k:.1f}".rstrip("0").rstrip(".").replace(".", ",")) + " mil"
    return f"R$ {reais}"


def plan(items, reserve, raised):
    """Planejado e recebido por item, preenchidos na ordem do plano (o item 1 recebe até completar, depois o item 2)."""
    out, left = [], max(0, raised)
    parts = [(i["label"], i["planned_cents"] or 0) for i in items]
    if reserve:
        parts.append(("Reserva para imprevistos", reserve))
    for label, planned in parts:
        got = min(left, planned)
        left -= got
        out.append({"label": label, "planned": planned, "got": got, "pct": pct(got, planned), "full": planned and got >= planned})
    return {"rows": out, "planned": sum(p for _, p in parts), "got": sum(i["got"] for i in out), "extra": left}


def rhythm(rows, camp, prog, planned, today=None):
    """O achado em uma frase: o que falta para o próximo item e, com 7 dias no ar e 5 contribuições na semana, a projeção do
    fim no ritmo dos últimos 7 dias, com a conta explicada. None quando não dá para dizer nada honesto."""
    today = today or fcamp.today()
    if camp["status"] != "aberta" or not camp["published_at"]:
        return None
    week = [r for r in rows if r["status"] in fund_give.SETTLED and r["paid_at"] and 0 <= (today - day_of(r["paid_at"])).days < 7]
    days_open = (today - day_of(camp["published_at"])).days + 1
    if days_open < 7 or len(week) < FEW:
        return {"text": prog["next"], "help": "A estimativa do ritmo aparece com 7 dias no ar e 5 contribuições na última semana."} if prog["next"] else None
    avg = sum(r["total_cents"] for r in week) / 7
    text = []
    if prog["next"]:
        text.append(prog["next"])
        missing = next((i["planned"] - i["got"] for i in planned["rows"] if i["got"] < i["planned"]), 0)
        if missing and avg:
            n = math.ceil(missing / avg)
            text.append(f"No ritmo dos últimos 7 dias, ele fecha em cerca de {plural(n, 'dia', 'dias')}.")
    end = fcamp.parse_date(camp["ends_on"])
    if isinstance(end, date) and end >= today and prog["goal"]:
        left_days = (end - today).days
        guess = prog["raised"] + avg * left_days
        rounded = int(round(guess / 10000) * 10000)
        where = "acima da meta" if rounded >= prog["goal"] else "abaixo da meta"
        text.append(f"No mesmo ritmo, a campanha termina com cerca de {money(rounded, True)}, {where}.")
    if not text:
        return None
    return {"text": " ".join(text), "help": f"Estimativa pela média diária dos últimos 7 dias ({money(int(avg // 100 * 100), True)}). "
                                            "Domingos e cultos puxam a média para cima."}


# ───────── o que precisa de você
def disputes(db, cid):
    return [dict(r) for r in db.execute(
        """SELECT a.id, a.status, a.amount, a.gross, a.due_by, d.method, d.paid_at, d.charge_mode, d.livemode
           FROM fund_adjustments a JOIN fund_donations d ON d.id=a.donation_id
           WHERE d.campaign_id=? AND a.kind='dispute' AND a.status NOT IN ('won','lost','warning_closed')
           ORDER BY a.due_by IS NULL, a.due_by""", (cid,))]


def requests_open(db, cid):
    return [dict(r) for r in db.execute(
        """SELECT r.id, r.reason, r.created, r.due_at,
                  MAX(0, d.total_cents - d.refunded_cents - d.disputed_cents
                         - (SELECT COALESCE(SUM(a.amount), 0) FROM fund_adjustments a WHERE a.donation_id=d.id AND a.kind='refund'
                            AND a.status IN ('pending','requires_action'))) AS left_cents
           FROM fund_refund_requests r JOIN fund_donations d ON d.id=r.donation_id
           WHERE r.campaign_id=? AND r.status='aberto' ORDER BY r.created""", (cid,))]


def talk(db, cid):
    """Conversa e pessoas numa consulta: quem acompanha, quem orou, comentários, os que esperam aprovação e os denunciados."""
    import fund_talk
    row = db.execute(f"""WITH t(a) AS (SELECT COALESCE((SELECT anchor_post_id FROM fund_talk WHERE campaign_id=:c), 0))
        SELECT (SELECT count(*) FROM fund_follows WHERE campaign_id=:c AND "on"=1) AS follows,
               (SELECT count(DISTINCT user_id) FROM fund_prayer_days WHERE campaign_id=:c) AS prayed,
               (SELECT count(*) FROM fund_prayers WHERE campaign_id=:c AND hidden=0) AS prayers,
               (SELECT count(*) FROM post_comments, t WHERE post_id=t.a AND hidden=0) AS comments,
               (SELECT count(*) FROM post_comments, t WHERE post_id=t.a AND hidden={fund_talk.WAITING}) AS waiting,
               (SELECT min(created) FROM post_comments, t WHERE post_id=t.a AND hidden={fund_talk.WAITING}) AS waiting_first,
               (SELECT count(DISTINCT r.target_id) FROM community_reports r JOIN fund_prayers p ON p.id=r.target_id
                 WHERE r.kind='{fund_talk.REPORT_KIND}' AND r.resolved=0 AND p.campaign_id=:c) AS reported_prayers,
               (SELECT min(r.target_id) FROM community_reports r JOIN fund_prayers p ON p.id=r.target_id
                 WHERE r.kind='{fund_talk.REPORT_KIND}' AND r.resolved=0 AND p.campaign_id=:c) AS first_prayer,
               (SELECT count(DISTINCT r.target_id) FROM community_reports r JOIN post_comments m ON m.id=r.target_id, t
                 WHERE r.kind='comment' AND r.resolved=0 AND m.post_id=t.a) AS reported_comments,
               (SELECT min(r.target_id) FROM community_reports r JOIN post_comments m ON m.id=r.target_id, t
                 WHERE r.kind='comment' AND r.resolved=0 AND m.post_id=t.a) AS first_comment""", {"c": cid}).fetchone()
    return dict(row)


def stripe_todo(db, camp):
    """A pendência no cadastro da Stripe da igreja, em frases, ou {'ok': True}."""
    if camp["status"] in NO_STRIPE_TODO:
        return None
    acc = fund_connect.account(db, camp["group_id"])
    state = fund_connect.stripe_state(fund_connect.shown_row(db, camp["group_id"]), fund_connect.charge_mode(acc, camp))
    if state["key"] == "pronta":
        return {"ok": True}
    missing = state.get("missing") or []
    text = state.get("text") or ""
    if missing:
        text = (text + " " if text else "") + "A Stripe pede: " + _join(missing) + "."
    paused = camp["status"] == "aberta" or (camp["status"] == "pausada" and camp.get("pause_kind") == "stripe")
    return {"ok": False, "title": state["title"], "text": text.strip(), "deadline": state.get("deadline"), "paused": paused}


def sign_todo(db, camp, user):
    import fund_amend
    import fund_states
    if camp["status"] in fund_amend.EDIT_STATES:                # etapa 17: um aditivo esperando assinatura
        amend = fund_amend.open_amendment(db, camp["id"])
        if amend is None or amend["status"] not in fund_amend.SIGNING:
            return None
        g = db.execute("SELECT * FROM groups WHERE id=?", (camp["group_id"],)).fetchone()
        rev = fund_amend.revision(db, amend)
        mine = bool(user and not _is_owner(user) and fund_amend.sign_role(db, camp, g, user, amend, rev))
        return {"mine": mine, "status": amend["status"], "label": "Aditivo: " + fund_amend.label(amend["status"]).lower(), "amend": True}
    if camp["status"] not in fund_states.SIGNING:
        return None
    g = {"id": camp["group_id"], "owner_id": camp["g_owner"]}
    rev = fund_states.current_revision(db, camp)
    mine = bool(user and not _is_owner(user) and fund_states._sign_role(db, camp, g, user, rev))
    return {"mine": mine, "status": camp["status"], "label": fund_states.label(camp["status"])}


def todo(db, camp, user, role, chat, proofs=None, failed=None):
    """Os itens de "O que precisa de você", na ordem: contestação, reembolso, contas atrasadas, assinatura, Stripe,
    moderação e comprovantes a enviar."""
    import fund_talk
    items = []
    values = role in ("tesouraria", "dono_site")
    dps, asks = disputes(db, camp["id"]), requests_open(db, camp["id"])
    now = _now()
    if values:
        for a in dps:
            items.append({"kind": "dispute", "tone": "hot", "a": a})
        for r in asks:
            items.append({"kind": "request", "tone": "warn", "r": r, "late": r["due_at"] <= now})
    elif dps or asks:
        dues = [a["due_by"] for a in dps if a["due_by"]] + [r["due_at"] for r in asks]
        what = []
        if dps:
            what.append(plural(len(dps), "contestação", "contestações"))
        if asks:
            what.append(plural(len(asks), "pedido de reembolso", "pedidos de reembolso"))
        items.append({"kind": "money_team", "tone": "warn", "what": _join(what), "due": min(dues) if dues else None})
    if failed:                                   # etapa 15: saque para o banco com falha (valor da igreja, não de quem contribuiu)
        items.append({"kind": "payout", "tone": "hot", "p": failed})
    if proofs and proofs["state"] == "atrasada":
        items.append({"kind": "proofs", "tone": "hot", "p": proofs})
    sign = sign_todo(db, camp, user)
    if sign:
        items.append({"kind": "sign", "tone": "warn" if sign["mine"] else "", "s": sign})
    stripe = stripe_todo(db, camp)
    if stripe and not stripe["ok"]:
        items.append({"kind": "stripe", "tone": "hot" if stripe["paused"] else "warn", "s": stripe})
    if fund_talk.moderator(db, camp, user):
        if chat["waiting"]:
            items.append({"kind": "comments", "tone": "", "n": chat["waiting"], "first": chat["waiting_first"]})
        if chat["reported_prayers"]:
            items.append({"kind": "reported", "tone": "", "n": chat["reported_prayers"], "what": "prayer",
                          "href": fund_talk.report_link(db, fund_talk.REPORT_KIND, chat["first_prayer"])})
        if chat["reported_comments"]:
            items.append({"kind": "reported", "tone": "", "n": chat["reported_comments"], "what": "comment",
                          "href": fund_talk.report_link(db, "comment", chat["first_comment"])})
    if proofs and proofs["state"] == "em_dia" and proofs["net"] > 0 and proofs["missing"]:     # etapa 14: comprovantes a enviar
        items.append({"kind": "proofs", "tone": "warn" if proofs["soon"] else "", "p": proofs})
    return items, (stripe or {}).get("ok", False)


def recent(db, cid):
    import fund_refunds
    rows = db.execute("""SELECT receipt_no, total_cents, refunded_cents, disputed_cents, method, status, paid_at, name, name_mode
                         FROM fund_donations WHERE campaign_id=? AND livemode=? AND status IN ('paid','refunded')
                         ORDER BY paid_at DESC, receipt_no DESC LIMIT ?""", (cid, fund_give.live(), RECENT)).fetchall()
    return [dict(receipt_no=r["receipt_no"], shown=fund_refunds.shown_name(r), total=r["total_cents"], back=r["refunded_cents"] + r["disputed_cents"],
                 method=fund_give.METHODS[r["method"]][0], paid_at=r["paid_at"], status=r["status"]) for r in rows]


def test_note(rows, live):
    """Contribuições de outro ambiente ficam fora. Em produção: as de teste; no ambiente de teste, a tela diz que tudo é teste."""
    other = sum(1 for r in rows if r["livemode"] != live and r["status"] in fund_give.SETTLED)
    if live:
        return "Contribuições de teste não entram nestes números." if other else ""
    mine = sum(1 for r in rows if r["livemode"] == live and r["status"] in fund_give.SETTLED)
    return "Ambiente de teste: estes números são de contribuições de teste." if mine else ""


def context(db, camp, user, role):
    live = fund_give.live()
    every = donation_rows(db, camp["id"])
    rows = [r for r in every if r["livemode"] == live]
    led = ledger(rows)
    items = fund_page.items_of(db, camp["id"])
    prog = fund_page.progress(items, camp["goal_cents"], camp["reserve_cents"], led["kept"], led["n_kept"])
    planned = plan(items, camp["reserve_cents"], led["kept"])
    seen = visits(db, camp["id"])
    chat = talk(db, camp["id"])
    import fund_proofs
    proofs = fund_proofs.summary(db, camp, led=led, items=items) if camp["status"] in fund_proofs.SEND_STATES else None
    import fund_recon
    rc = fund_recon.campaign_money(db, camp, led)
    todo_items, stripe_ok = todo(db, camp, user, role, chat, proofs, failed=rc["failed"])
    treasury = role == "tesouraria"
    values = role in ("tesouraria", "dono_site")
    since = fundraising._setting(db, SINCE_KEY)
    left, until = fund_page.days_left(camp["ends_on"])
    paid_by_source = {}
    for r in rows:
        if r["status"] == "paid":
            paid_by_source[r["source"]] = paid_by_source.get(r["source"], 0) + 1
    return dict(
        camp=camp, c=camp, role=role, treasury=treasury, values=values, editor=fcamp.can_edit(db, {"id": camp["group_id"], "owner_id": camp["g_owner"]}, user),
        led=led, prog=prog, typical=typical(rows), methods=by_method(rows), origins=by_source(paid_by_source),
        visit_origins=by_source(seen["by_source"]), funnel=funnel(rows, seen, camp, since), chart=daily(rows, camp, values),
        plan=planned, rhythm=rhythm(rows, camp, prog, planned), todo=todo_items, stripe_ok=stripe_ok,
        chat=chat, recent=recent(db, camp["id"]) if treasury else [], test_note=test_note(every, live), left=left, until=until,
        fee_text=fundraising.pct_text(camp["fee_bps"]) if camp["fee_bps"] is not None else "", path=fund_page.path_of(camp),
        church_url=url_for("social.group", slug=camp["g_slug"]), home_url=url_for("fund_connect.church_home", slug=camp["g_slug"]),
        state_label=_state_label(camp["status"]), shareable=camp["status"] in ("aberta", "pausada", "encerrada", "concluida", "agendada"),
        share=fund_page.share_item(camp, prog), money=money, small=small, when=when, contributions_text=contributions_text,
        plural=plural, dashboard_url=_dashboard_url, live=live, now=_now(), proofs=proofs, rc=rc, hour=fund_recon.hour,
        payout_url=_payout_url, moderation=_moderation_note(db, camp),
        proofs_url=(url_for("fund_proofs.team_page", cid=camp["id"]) if treasury else ""),
        contas_url=(fund_proofs.contas_path(camp) if camp["status"] in fund_proofs.PUBLIC_STATES else ""))


def _moderation_note(db, camp):
    """Etapa 16: pausa automática, suspensão, retirada ou correção pedida, com o motivo (fund_moderation.team_note)."""
    import fund_moderation
    return fund_moderation.team_note(db, camp)


def _state_label(status):
    import fund_states
    return fund_states.label(status)


def _payout_url(payout_id, livemode):
    """O saque no painel da Stripe da igreja."""
    return f"https://dashboard.stripe.com/{'' if livemode else 'test/'}payouts/{payout_id}"


def _dashboard_url(adj, livemode):
    import fund_refunds
    return fund_refunds.dashboard_url(adj, livemode)


# ───────── telas
@bp.get("/campanhas/<int:cid>/painel")
def panel(cid):
    db, user, camp, role = load_or_404(cid)
    resp = current_app.make_response(render_template("fund_panel.html", **context(db, camp, user, role)))
    resp.headers["Cache-Control"] = "private, no-store"
    resp.headers["X-Robots-Tag"] = "noindex"
    return resp


CSV_HEAD = ("recibo", "pago_em", "meio", "origem", "valor_pago_brl", "cobertura_das_taxas_brl", "taxa_do_site_brl",
            "taxa_devolvida_brl", "reembolsado_brl", "contestado_brl", "recebido_brl", "tarifa_stripe_brl", "liquido_extrato_brl",
            "saque", "situacao", "nome")


def _cell(value):
    """Evita que a planilha execute fórmula escrita num nome."""
    text = str(value or "")
    return "'" + text if text[:1] in "=+-@\t\r" else text


def _brl(cents):
    return f"{(cents or 0) / 100:.2f}"


@bp.get("/campanhas/<int:cid>/painel/contribuicoes.csv")
def export(cid):
    """A planilha da tesouraria: uma linha por contribuição confirmada. Número do recibo sim; o código da contribuição e o
    e-mail nunca; o nome só quando a pessoa deixou."""
    db, user, camp, role = load_or_404(cid)
    if role != "tesouraria":
        abort(404)
    import fund_refunds
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(CSV_HEAD)
    for r in db.execute("""SELECT d.receipt_no, d.paid_at, d.method, d.source, d.total_cents, d.cover_cents, d.fee_cents, d.refunded_cents,
                                  d.disputed_cents, d.status, d.name, d.name_mode, d.stripe_fee_cents, d.net_cents, d.payout_id,
                                  (SELECT COALESCE(SUM(a.fee_back_cents), 0) FROM fund_adjustments a WHERE a.donation_id=d.id) AS fee_back
                           FROM fund_donations d WHERE d.campaign_id=? AND d.livemode=? AND d.status IN ('paid','refunded')
                           ORDER BY d.paid_at, d.receipt_no""", (cid, fund_give.live())):
        writer.writerow([r["receipt_no"], when(r["paid_at"], "%Y-%m-%d %H:%M"), fund_give.METHODS[r["method"]][0],
                         SOURCE_NAMES.get(r["source"], r["source"]), _brl(r["total_cents"]), _brl(r["cover_cents"]), _brl(r["fee_cents"]),
                         _brl(min(r["fee_back"], r["fee_cents"])), _brl(r["refunded_cents"]), _brl(r["disputed_cents"]),
                         _brl(max(0, r["total_cents"] - r["refunded_cents"] - r["disputed_cents"])),
                         # etapa 15: o que o extrato da Stripe diz (vazio até a contribuição aparecer numa conciliação)
                         "" if r["stripe_fee_cents"] is None else _brl(r["stripe_fee_cents"]),
                         "" if r["net_cents"] is None else _brl(r["net_cents"]), r["payout_id"] or "",
                         "paga" if r["status"] == "paid" else "devolvida", _cell(fund_refunds.shown_name(r))])
    staff.log(db, camp["group_id"], user, "arrecadacao_planilha")
    db.commit()
    resp = Response("\ufeff" + out.getvalue(), mimetype="text/csv",
                    headers={"Content-Disposition": f"attachment; filename=campanha-{cid}-contribuicoes.csv"})
    resp.headers["Cache-Control"] = "private, no-store"
    resp.headers["X-Robots-Tag"] = "noindex"
    return resp


staff.LOG_TEXT.update({"arrecadacao_planilha": "baixou a planilha das contribuições de uma campanha"})


# ───────── links nas outras telas
def church_strip(db, feat_id, user):
    """A faixa da equipe na página da igreja: comentários esperando e o link do painel da campanha em destaque."""
    import fund_talk
    camp = db.execute("SELECT id, group_id, title FROM fund_campaigns WHERE id=?", (feat_id,)).fetchone()
    if camp is None or not can_view(db, dict(camp), user):
        return None
    row = db.execute(f"""SELECT count(*) FROM post_comments c JOIN fund_talk t ON t.anchor_post_id=c.post_id
                         WHERE t.campaign_id=? AND c.hidden={fund_talk.WAITING}""", (feat_id,)).fetchone()
    return {"url": url_for("fund_panel.panel", cid=feat_id), "waiting": row[0], "title": camp["title"],
            "role": viewer(db, dict(camp), user)}
