"""Arrecadação, etapa 8: a contribuição.

O que existe nesta etapa
  - A folha de contribuição na página da campanha (passo 1: valor sugerido ou livre, Pix ou cartão, cobrir as taxas; passo 2:
    como aparecer, e-mail do recibo, 18 anos, consentimento e, se a política deixar, uma mensagem). Sem JavaScript, o passo 2
    é a página /campanhas/<id>/contribuir; com ele, a mesma folha abre num <dialog> por cima da página.
  - Valor, taxa, cobertura das taxas e limites saem só do servidor: a taxa é a congelada na campanha (fee_bps, fixo e teto da
    revisão assinada) e os limites vêm da versão da política que a campanha guardou. O navegador nunca manda taxa.
  - Antes de criar a sessão da Stripe, recusam: módulo desligado, "Parar tudo", campanha que não está aberta, igreja sem
    liberação ou sem conta pronta (fund_connect.receiver), menor de 18 anos, valor fora dos limites, muitas tentativas do
    mesmo IP, total do dia por pessoa. Menor de idade nunca chega à Stripe.
  - Cobrança direta na conta conectada da igreja (cabeçalho Stripe-Account, application_fee_amount = taxa do site). O modo
    "cobrança com destino" (o do PR 75: sessão na conta do site com on_behalf_of e transfer_data) fica como alternativa,
    escolhido por campanha (fund_campaigns.charge_mode) ou, sem escolha, pela igreja (fund_accounts.charge_mode). Cada
    contribuição guarda o modo e a conta com que foi criada.
  - Confirmação idempotente por três caminhos: webhook Connect (/stripe/connect/webhook, eventos checkout.session.*
    da conta da igreja, idempotentes por fund_events; evento de uma conta que não é a da contribuição é recusado), webhook da
    plataforma (/webhooks/stripe, só para o modo com destino) e a volta do pagamento (/contribuicao/<token>), que consulta a
    sessão quando o aviso atrasa. Os três passam por apply_session(), com a troca de estado condicionada ao estado lido.
  - Recibo numerado por igreja, ano e ambiente (fund_receipt_seq), atribuído dentro da transação que marca a contribuição
    como paga: sem buraco (o número só nasce no pagamento) e sem repetição (índice único e gatilho que impede mudar o
    número). E-mail de recibo a quem contribuiu, fora da transação, uma vez; a igreja não recebe valor individual nem e-mail.
  - Ao pausar, suspender, encerrar, retirar a campanha, suspender a igreja ou com "Parar tudo", as sessões abertas daquela
    campanha são expiradas na Stripe (expire_open). O agendador (tick) também varre o que ficou para trás. Um pagamento que
    chega depois do encerramento ainda conta: a confirmação não olha o estado da campanha.

Valores em centavos; instantes em segundos UTC.
"""
import hashlib
import re
import secrets
import time
from datetime import datetime
from urllib.parse import urlencode

from flask import Blueprint, abort, current_app, g as flask_g, has_request_context, jsonify, redirect, render_template, request, url_for

import billing
import fund_campaigns as fcamp
import fund_connect
import fund_sign
import fundraising
from accounts import current_user
from core import client_ip, get_db

bp = Blueprint("fund_give", __name__)

BRT = fundraising.BRT
NAME_MODES = (
    ("anonimo", "Não mostrar meu nome", "Na página e para a igreja, você aparece como “Anônimo”."),
    ("igreja", "Só a tesouraria da igreja vê meu nome", ""),
    ("publico", "Mostrar meu nome na campanha", ""),
)
NAME_MODE_KEYS = tuple(k for k, *_ in NAME_MODES)
METHODS = {"pix": ("Pix", "Confirma em segundos"), "card": ("Cartão", "Crédito: Visa, Mastercard, Elo")}
STATUS = ("pending", "awaiting", "paid", "failed", "expired", "cancelled", "refunded")
OPEN = ("pending", "awaiting")
SETTLED = ("paid", "refunded")
CHECKOUT_EVENTS = ("checkout.session.completed", "checkout.session.async_payment_succeeded",
                   "checkout.session.async_payment_failed", "checkout.session.expired")
SESSION_MINUTES = 31        # a Stripe pede pelo menos 30 minutos entre a criação e o vencimento da sessão
PIX_SECONDS = 30 * 60       # o código Pix vale 30 minutos (a tela diz isso)
HITS_PER_IP = 60            # em 10 minutos. Folgado de propósito: no culto, a igreja inteira contribui pelo mesmo Wi-Fi
CHECK_EVERY = 5             # segundos entre duas consultas à Stripe pela mesma contribuição (volta e acompanhamento do Pix)
NAME_MAX, EMAIL_MAX, MESSAGE_MAX = 60, 200, 280
CONSENT_TEXT = ("Sei que esta contribuição mostra à Bíblia de Bolso e à igreja que apoio uma igreja. Esse dado serve só para o "
                "recibo e para a prestação de contas.")
CONSENT_VERSION = hashlib.sha256(CONSENT_TEXT.encode()).hexdigest()[:12]
TAX_NOTE = "Contribuição voluntária. Este comprovante não serve para dedução no Imposto de Renda."
_hits = {}


def init(db):
    db.executescript("""
        -- Registro financeiro de cada contribuição. Fica mesmo que a campanha, a igreja ou a conta de quem contribuiu sejam
        -- apagadas: sem REFERENCES na campanha e na igreja, e a conta vira NULL. Nunca é apagado.
        CREATE TABLE IF NOT EXISTS fund_donations (
            id TEXT PRIMARY KEY, campaign_id INTEGER NOT NULL, group_id INTEGER NOT NULL,
            campaign_title TEXT NOT NULL, church_name TEXT NOT NULL, legal_name TEXT NOT NULL DEFAULT '', cnpj TEXT NOT NULL DEFAULT '',
            user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
            amount_cents INTEGER NOT NULL CHECK(amount_cents > 0), cover_cents INTEGER NOT NULL DEFAULT 0 CHECK(cover_cents >= 0),
            total_cents INTEGER NOT NULL, fee_cents INTEGER NOT NULL CHECK(fee_cents >= 0),
            refunded_cents INTEGER NOT NULL DEFAULT 0, disputed_cents INTEGER NOT NULL DEFAULT 0,
            method TEXT NOT NULL CHECK(method IN ('pix','card')),
            name TEXT NOT NULL DEFAULT '', name_mode TEXT NOT NULL DEFAULT 'anonimo' CHECK(name_mode IN ('anonimo','igreja','publico')),
            email TEXT NOT NULL DEFAULT '', message TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'pending'
                CHECK(status IN ('pending','awaiting','paid','failed','expired','cancelled','refunded')),
            charge_mode TEXT NOT NULL CHECK(charge_mode IN ('direta','destino')), stripe_account TEXT NOT NULL,
            session_id TEXT, session_url TEXT NOT NULL DEFAULT '', payment_intent TEXT, expires_at INTEGER,
            pix_code TEXT NOT NULL DEFAULT '', pix_expires INTEGER,
            receipt_year INTEGER, receipt_seq INTEGER, receipt_no TEXT,
            consent_version TEXT NOT NULL, consent_at INTEGER NOT NULL, adult_declared INTEGER NOT NULL DEFAULT 0,
            source TEXT NOT NULL DEFAULT 'direto', livemode INTEGER NOT NULL CHECK(livemode IN (0,1)),
            simulated INTEGER NOT NULL DEFAULT 0, created INTEGER NOT NULL, paid_at INTEGER, ended_at INTEGER, checked INTEGER,
            mailed INTEGER NOT NULL DEFAULT 0, cancel_asked INTEGER,
            CHECK(total_cents = amount_cents + cover_cents), CHECK(fee_cents < total_cents)
        );
        CREATE INDEX IF NOT EXISTS fund_donations_campaign ON fund_donations(campaign_id, livemode, status);
        CREATE INDEX IF NOT EXISTS fund_donations_open ON fund_donations(status, created);
        CREATE INDEX IF NOT EXISTS fund_donations_paid ON fund_donations(group_id, livemode, status, paid_at);
        CREATE INDEX IF NOT EXISTS fund_donations_user ON fund_donations(user_id, created);
        CREATE INDEX IF NOT EXISTS fund_donations_email ON fund_donations(email, created);
        CREATE INDEX IF NOT EXISTS fund_donations_intent ON fund_donations(payment_intent);
        CREATE UNIQUE INDEX IF NOT EXISTS fund_donations_session ON fund_donations(session_id) WHERE session_id IS NOT NULL;
        CREATE UNIQUE INDEX IF NOT EXISTS fund_donations_receipt ON fund_donations(receipt_no) WHERE receipt_no IS NOT NULL;
        CREATE UNIQUE INDEX IF NOT EXISTS fund_donations_receipt_seq ON fund_donations(group_id, livemode, receipt_year, receipt_seq)
            WHERE receipt_seq IS NOT NULL;
        -- O número do recibo, uma vez dado, não muda; o registro não é apagado.
        CREATE TRIGGER IF NOT EXISTS fund_donations_receipt_fixed BEFORE UPDATE ON fund_donations
        WHEN OLD.receipt_no IS NOT NULL AND (NEW.receipt_no IS NOT OLD.receipt_no OR NEW.receipt_seq IS NOT OLD.receipt_seq
                                             OR NEW.receipt_year IS NOT OLD.receipt_year)
        BEGIN SELECT RAISE(ABORT, 'numero do recibo nao muda'); END;
        CREATE TRIGGER IF NOT EXISTS fund_donations_keep BEFORE DELETE ON fund_donations
        BEGIN SELECT RAISE(ABORT, 'contribuicao nao pode ser apagada'); END;
        -- Último número de recibo dado por igreja, ano (de Brasília) e ambiente.
        CREATE TABLE IF NOT EXISTS fund_receipt_seq (
            group_id INTEGER NOT NULL, year INTEGER NOT NULL, livemode INTEGER NOT NULL, last INTEGER NOT NULL,
            PRIMARY KEY(group_id, year, livemode)
        );
    """)
    have = {r[1] for r in db.execute("PRAGMA table_info(fund_campaigns)")}
    if "charge_mode" not in have:       # '' = o modo da igreja; 'direta' ou 'destino' = escolhido para esta campanha
        db.execute("ALTER TABLE fund_campaigns ADD COLUMN charge_mode TEXT NOT NULL DEFAULT ''")


def _now():
    return int(time.time())


def live():
    return fund_connect.live()


def money(cents, short=False):
    return fundraising.money(cents, short)


def when(stamp, fmt="%d/%m/%Y às %H:%M"):
    return datetime.fromtimestamp(stamp, BRT).strftime(fmt) if stamp else ""


def first_name(name):
    return fund_connect.first_name(name)


# ───────── regras da campanha (congeladas) e cálculo
def fee_rules(camp):
    """A taxa congelada na campanha (revisão assinada). None sem taxa (campanha que nunca foi enviada)."""
    if camp.get("fee_bps") is None:
        return None
    return {"fee_bps": camp["fee_bps"], "fee_fixed_cents": camp.get("fee_fixed_cents") or 0, "fee_cap_cents": camp.get("fee_cap_cents")}


def rules(db, camp):
    """Limites e meios da versão da política que a campanha guardou ao ser enviada. Sem ela, a política em vigor."""
    return fundraising.policy_version(db, camp.get("policy_version_id")) or fundraising.policy(db)


def receiver(db, camp):
    """fund_connect.receiver, uma vez por pedido e campanha (a página, a folha e o envio perguntam a mesma coisa)."""
    cache = flask_g.setdefault("_fund_receiver", {}) if has_request_context() else {}
    key = (camp["group_id"], camp.get("charge_mode") or "")
    if key not in cache:
        cache[key] = fund_connect.receiver(db, camp["group_id"], camp)
    return cache[key]


def methods_for(db, camp, pol, recv=None):
    """Meios de pagamento que a folha oferece: os da política e que a conta da igreja tem ativos na Stripe."""
    recv = recv if recv is not None else receiver(db, camp)
    if not recv:
        return []
    row = db.execute("SELECT capabilities_json FROM fund_stripe_accounts WHERE id=?", (recv["account"],)).fetchone()
    import json
    caps = json.loads(row["capabilities_json"] or "{}") if row else {}
    need = {"pix": "pix_payments", "card": "card_payments"}
    return [m for m in ("pix", "card") if m in pol["methods"] and caps.get(need[m]) == "active"]


def cover_for(amount, fees, pol, method):
    """Quanto somar para a igreja receber o valor inteiro sem a taxa do site (e sem a tarifa estimada do cartão, quando há
    estimativa). É uma estimativa: a tarifa da Stripe pode variar."""
    if not pol.get("cover_fee_option"):
        return 0
    extra = 0
    for _ in range(40):
        total = amount + extra
        fee = fundraising.fee_of(total, fees) or 0
        cost = fundraising.stripe_estimate(total, pol, method) or 0
        short = amount - (total - fee - cost)
        if short <= 0:
            return extra
        extra += short
    return extra


def quote(camp, pol, amount, method, cover):
    """A conta de uma contribuição, só no servidor: {amount, cover, total, fee, cost, to_church, cover_offer}."""
    fees = fee_rules(camp)
    offer = cover_for(amount, fees, pol, method) if fees else 0
    extra = offer if cover else 0
    total = amount + extra
    fee = fundraising.fee_of(total, fees) if fees else None
    cost = fundraising.stripe_estimate(total, pol, method)
    return {"amount": amount, "cover": extra, "total": total, "fee": fee, "cost": cost, "method": method,
            "to_church": None if fee is None else total - fee, "cover_offer": offer,
            "fee_text": fundraising.pct_text(fees["fee_bps"]) if fees else ""}


def parse_amount(form, pol):
    """(centavos, erro). O valor vem de um dos sugeridos ou do campo "Outro valor"; nunca do que o navegador calculou."""
    choice = (form.get("valor") or "").strip()
    if choice == "outro":
        cents = fundraising.parse_money(form.get("outro") or "")
        if cents in ("", None):
            return None, "Escreva o valor em reais, como 50 ou 50,00."
    elif re.fullmatch(r"[0-9]{1,9}", choice):
        cents = int(choice)
    else:
        return None, "Escolha um valor."
    low, high = pol["gift_min_cents"], pol["gift_max_cents"]
    if cents < low:
        return None, f"O mínimo por contribuição é {money(low, True)}."
    if cents > high:
        return None, f"O máximo por contribuição é {money(high, True)}."
    return cents, ""


def read_gift(form, camp, pol, methods):
    """(dados, erros) do passo 1: valor, meio, cobrir as taxas."""
    errors = {}
    cents, problem = parse_amount(form, pol)
    if problem:
        errors["valor"] = problem
    method = form.get("meio") if form.get("meio") in methods else None
    if method is None:
        errors["meio"] = "Escolha como pagar."
    cover = bool(form.get("cobrir")) and bool(pol.get("cover_fee_option"))
    data = {"valor": (form.get("valor") or "").strip()[:12], "outro": (form.get("outro") or "").strip()[:20], "meio": method or "",
            "cobrir": cover, "amount": cents, "de": source_of(form)}
    if not errors:
        q = quote(camp, pol, cents, method, cover)
        if q["fee"] is None or q["fee"] >= q["total"]:
            errors["valor"] = "Este valor não cobre a taxa desta campanha. Escolha um valor maior."
        data["quote"] = q
    return data, errors


def source_of(form):
    import fund_page
    de = (form.get("de") or "").strip().lower()
    return de if de in fund_page.SOURCES else "direto"


# ───────── quem pode contribuir agora
def age_of(db, user):
    if not user:
        return None
    row = db.execute("SELECT birthdate FROM social_prefs WHERE user_id=?", (user["id"],)).fetchone()
    if not row or not row["birthdate"]:
        return None
    try:
        import friends
        return friends.age(row["birthdate"])
    except ValueError:
        return None


def is_minor(db, user):
    age = age_of(db, user)
    return age is not None and age < 18


GIVE_TEXT = {
    "pausada": "Contribuições pausadas pela igreja.", "agendada": "As contribuições começam quando a campanha abrir.",
    "encerrada": "A campanha terminou e não recebe mais contribuições.", "concluida": "A campanha terminou e as contas foram apresentadas.",
    "suspensa": "Campanha suspensa enquanto analisamos uma denúncia. Nada é cobrado enquanto isso.",
}


def closed_reason(db, camp, recv=None):
    """(código, frase) quando a campanha não pode receber agora, ou None. É a mesma pergunta na página, no passo 2, antes de
    criar a sessão da Stripe e no agendador."""
    pol = fundraising.policy(db)
    if not fundraising.is_open(db, pol):
        return "modulo", "As contribuições pela Bíblia de Bolso estão desligadas agora. Nada foi cobrado."
    if fundraising.stopped(db) is not None:
        return "parado", "As contribuições estão suspensas em todo o site por enquanto. Nada foi cobrado."
    if camp["status"] != "aberta":
        import fund_moderation          # pausa automática (etapa 16): a frase sem detalhes
        auto = fund_moderation.public_pause_text(camp) if camp["status"] == "pausada" else None
        return "estado", auto or GIVE_TEXT.get(camp["status"], "A campanha ainda não abriu. Nada é cobrado nesta prévia.")
    if fee_rules(camp) is None:
        return "taxa", "Esta campanha ainda não recebe contribuições."
    recv = recv if recv is not None else receiver(db, camp)
    if not recv:
        return "conta", "Contribuições pausadas enquanto a igreja resolve um cadastro na Stripe. Nada foi cobrado de quem tentou agora."
    return None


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


def day_total(db, user, email):
    """O que a pessoa já deu (ou está pagando) nas últimas 24 horas, somando as campanhas, no ambiente atual."""
    since = _now() - 86400
    if user:
        row = db.execute("""SELECT COALESCE(SUM(total_cents),0) FROM fund_donations WHERE user_id=? AND created>? AND livemode=?
                            AND status IN ('pending','awaiting','paid')""", (user["id"], since, live())).fetchone()
    elif email:
        row = db.execute("""SELECT COALESCE(SUM(total_cents),0) FROM fund_donations WHERE email=? AND created>? AND livemode=?
                            AND status IN ('pending','awaiting','paid')""", (email, since, live())).fetchone()
    else:
        return 0
    return row[0]


def read_person(form, db, user, pol):
    """(dados, erros) do passo 2: como aparecer, nome, e-mail, mensagem, 18 anos e consentimento."""
    errors = {}
    from social import _text
    mode = form.get("mostrar") if form.get("mostrar") in NAME_MODE_KEYS else "anonimo"
    name = " ".join(_text(form.get("nome"), NAME_MAX).split())
    if mode != "anonimo" and len(name) < 2:
        errors["nome"] = "Escreva o nome que vai aparecer, ou escolha não mostrar o nome."
    if mode == "anonimo":
        name = ""
    email = (form.get("email") or "").strip()[:EMAIL_MAX]
    if user and not email:
        email = user["email"] or ""
    if not fund_sign.email_ok(email):
        errors["email"] = "Escreva um e-mail válido, como nome@exemplo.com.br. O recibo vai para ele."
    message = ""
    if pol.get("gift_message"):
        message = _text(form.get("mensagem"), MESSAGE_MAX)
        if re.search(r"https?://|www\.", message, re.I):
            errors["mensagem"] = "Tire o link da mensagem."
    adult = bool(form.get("maior"))
    needs_adult = age_of(db, user) is None
    if needs_adult and not adult:
        errors["maior"] = "Contribuições a partir de 18 anos. Marque a caixa para continuar."
    if not form.get("consinto"):
        errors["consinto"] = "Marque esta caixa para continuar."
    return {"mostrar": mode, "nome": name, "email": email, "mensagem": message, "maior": adult, "needs_adult": needs_adult}, errors


# ───────── a folha (o que a página e o passo 2 mostram)
def sheet(db, camp, user, args=None):
    """O que o espaço "Contribuir" mostra: pode contribuir ou a frase do motivo, os valores sugeridos, os meios e a conta."""
    args = args or {}
    why = closed_reason(db, camp)
    if why:
        return {"can": False, "text": why[1], "code": why[0]}
    pol = rules(db, camp)
    methods = methods_for(db, camp, pol)
    if not methods:
        return {"can": False, "code": "conta", "text": closed_reason(db, camp, False)[1]}
    if is_minor(db, user):
        return {"can": False, "code": "menor", "minor": True,
                "text": "Contribuições a partir de 18 anos. Você pode orar e compartilhar a campanha."}
    presets = [p for p in pol["presets"] if pol["gift_min_cents"] <= p <= pol["gift_max_cents"]]
    notes = preset_notes(camp)
    pick = args.get("valor")
    if pick not in [str(p) for p in presets] + ["outro"]:
        pick = str(presets[1] if len(presets) > 1 else presets[0]) if presets else "outro"
    method = args.get("meio") if args.get("meio") in methods else methods[0]
    amount, _ = parse_amount({"valor": pick, "outro": args.get("outro")}, pol)
    q = quote(camp, pol, amount, method, bool(args.get("cobrir"))) if amount else None
    return {"can": True, "pol": pol, "presets": presets,
            "methods": methods, "method_text": METHODS, "pick": pick, "other": (args.get("outro") or "")[:20], "method": method,
            "cover": bool(args.get("cobrir")), "quote": q, "min": pol["gift_min_cents"], "max": pol["gift_max_cents"],
            "fee_text": fundraising.pct_text(camp["fee_bps"]), "cover_on": bool(pol.get("cover_fee_option")),
            "message_on": bool(pol.get("gift_message")), "lines": split_lines(camp, q) if q else [],
            "cover_box": cover_text(q, money(q["amount"], True)) if q else None,
            "note": (f"Com {money(q['amount'], True)}, {notes[str(q['amount'])]}." if q and str(q["amount"]) in notes else "")}


def preset_notes(camp):
    """{centavos: frase} que a igreja escreveu para os valores sugeridos ("cerca de 1 m de calha")."""
    import json
    try:
        raw = json.loads(camp.get("preset_notes") or "{}")
    except ValueError:
        raw = {}
    return raw if isinstance(raw, dict) else {}


def split_lines(camp, q):
    """As linhas do resumo vivo: o que vai para a igreja, a taxa do site e a tarifa do meio de pagamento."""
    church = camp["g_name"] if "g_name" in camp else camp.get("church_name", "igreja")
    lines = [{"to": True, "label": f"Vai para a {church}" if church.lower().startswith("igreja") else f"Vai para {church}",
              "value": money(q["to_church"])},
             {"label": f"Taxa da Bíblia de Bolso ({q['fee_text']}), já incluída", "value": money(q["fee"])}]
    if q["method"] == "pix":
        lines.append({"label": "Tarifa do Pix", "value": "a Stripe desconta da igreja" if q["cost"] is None
                      else f"cerca de {money(q['cost'])}, a Stripe desconta da igreja"})
    else:
        lines.append({"label": "Tarifa do cartão", "value": f"cerca de {money(q['cost'])}, a Stripe desconta da igreja"})
    return lines


def cover_text(q, amount_short):
    if q["method"] == "card" and q["cost"]:
        what = "sem a taxa do site e a tarifa estimada do cartão"
        help_text = "Estimativa. A tarifa do cartão pode variar um pouco."
    else:
        what = "sem a taxa do site"
        help_text = "Estimativa. A tarifa do Pix continua sendo cobrada da igreja pela Stripe." if q["method"] == "pix" else "Estimativa."
    return {"amount": money(q["cover_offer"]), "what": what, "base": amount_short, "help": help_text}


# ───────── páginas: passo 2, criação da sessão
def _campaign(cid):
    import fund_page
    db = get_db()
    user = current_user()
    camp, _ = fund_page.visible_or_404(db, cid, user)
    return db, user, camp


def _render_step2(db, camp, user, gift, person=None, errors=None, notice=None, status=200):
    import fund_page
    s = sheet(db, camp, user, {"valor": gift.get("valor"), "outro": gift.get("outro"), "meio": gift.get("meio"),
                               "cobrir": gift.get("cobrir")})
    q = gift.get("quote")
    ctx = dict(c=camp, camp=camp, user=user, gg=gift, gp=person or default_person(db, user), ge=errors or {}, notice=notice,
               gs=s, q=q, lines=split_lines(camp, q) if q else [], name_modes=NAME_MODES, methods=METHODS, money=money,
               consent_text=CONSENT_TEXT, path=fund_page.path_of(camp), contact=church_contact(db, camp), in_dialog=False,
               gift_errors=[errors[k] for k in ("valor", "meio", "cobrir") if errors and k in errors])
    resp = current_app.make_response((render_template("fund_give.html", **ctx), status))
    resp.headers["Cache-Control"] = "private, no-store"
    resp.headers["X-Robots-Tag"] = "noindex"
    return resp


def default_person(db, user):
    return {"mostrar": "anonimo", "nome": (user["name"] if user else "")[:NAME_MAX], "email": (user["email"] if user else "") or "",
            "mensagem": "", "maior": False, "needs_adult": age_of(db, user) is None}


def church_contact(db, camp):
    """O contato público da igreja, para "fale com a igreja" (valor acima do máximo): a página da igreja."""
    return {"url": url_for("social.group", slug=camp["g_slug"]), "name": camp["g_name"]}


@bp.get("/campanhas/<int:cid>/contribuir")
def step2(cid):
    """Passo 2 sem JavaScript (e o alvo do passo 1): valor e meio já escolhidos; falta como aparecer e o e-mail."""
    import fund_page
    db, user, camp = _campaign(cid)
    s = sheet(db, camp, user, request.args)
    back = fund_page.path_of(camp) + "#contribuir"
    if not s["can"]:
        return _render_step2(db, camp, user, {}, notice=s["text"], status=409 if s.get("code") != "menor" else 403)
    if not request.args.get("valor"):
        return redirect(back, code=303)
    gift, errors = read_gift(request.args, camp, s["pol"], s["methods"])
    if errors:
        return _render_step2(db, camp, user, gift, errors=errors, status=422)
    import fund_panel
    fund_panel.count_sheet(camp, camp.get("role") is not None, gift["de"])      # abriu a folha (o funil do painel, etapa 13)
    return _render_step2(db, camp, user, gift)


@bp.get("/campanhas/<int:cid>/contribuir/conta")
def live_quote(cid):
    """A conta do resumo vivo para o script da folha. Tudo calculado aqui; o navegador só mostra."""
    db, user, camp = _campaign(cid)
    s = sheet(db, camp, user, request.args)
    if not s["can"]:
        return jsonify({"ok": False, "error": s["text"]})
    gift, errors = read_gift(request.args, camp, s["pol"], s["methods"])
    if errors:
        return jsonify({"ok": False, "error": next(iter(errors.values())), "field": next(iter(errors))})
    if request.args.get("abrir") == "1":         # o "Continuar" com script abriu a folha (o funil do painel, etapa 13)
        import fund_panel
        fund_panel.count_sheet(camp, camp.get("role") is not None, gift["de"])
    q = gift["quote"]
    amount = money(q["amount"], True)
    out = {"ok": True, "total": money(q["total"]), "summary": f"{money(q['total'])} por {METHODS[q['method']][0]}",
           "lines": split_lines(camp, q), "cover": cover_text(q, amount) if s["cover_on"] else None,
           "note": (f"Com {amount}, {preset_notes(camp)[str(q['amount'])]}." if str(q["amount"]) in preset_notes(camp) else "")}
    resp = jsonify(out)
    resp.headers["Cache-Control"] = "no-store"
    return resp


@bp.post("/campanhas/<int:cid>/contribuir")
def give(cid):
    """Cria a contribuição e leva ao pagamento na Stripe. Não exige conta. Tudo o que vale dinheiro é calculado aqui."""
    db, user, camp = _campaign(cid)
    form = request.form
    s = sheet(db, camp, user, form)
    if not s["can"]:
        return _render_step2(db, camp, user, {}, notice=s["text"], status=403 if s.get("code") == "menor" else 409)
    pol = s["pol"]
    gift, errors = read_gift(form, camp, pol, s["methods"])
    person, perrors = read_person(form, db, user, pol)
    errors.update(perrors)
    if errors:
        return _render_step2(db, camp, user, gift, person, errors, status=422)
    if _throttled():
        return _render_step2(db, camp, user, gift, person, notice="Muitas tentativas seguidas deste endereço. Espere alguns minutos "
                             "e tente de novo. Nada foi cobrado.", status=429)
    q = gift["quote"]
    if q["total"] > pol["gift_max_cents"]:
        errors["cobrir"] = f"Com as taxas, o valor passa do máximo de {money(pol['gift_max_cents'], True)}. Desmarque a caixa ou diminua o valor."
    if q["total"] > pol["account_above_cents"] and not user:
        errors["valor"] = f"Para contribuir com mais de {money(pol['account_above_cents'], True)}, entre na sua conta."
    if errors:
        return _render_step2(db, camp, user, gift, person, errors, status=422)
    recv = fund_connect.receiver(db, camp["group_id"], camp)
    if not recv:                       # a conta mudou entre a folha e o envio
        return _render_step2(db, camp, user, gift, person, notice=closed_reason(db, camp, False)[1], status=409)
    try:
        donation = create(db, camp, user, q, person, recv, gift["de"], pol["daily_per_person_cents"])
    except OverDayLimit:
        errors["valor"] = (f"Este valor passa do limite de {money(pol['daily_per_person_cents'], True)} por pessoa em 24 horas, "
                           "somando as campanhas.")
        return _render_step2(db, camp, user, gift, person, errors, status=422)
    if donation is None:
        return _render_step2(db, camp, user, gift, person, notice=GIVE_TEXT.get("pausada"), status=409)
    if recv["simulated"]:
        return redirect(url_for("fund_give.status", token=donation), code=303)
    try:
        sess = open_session(db, camp, donation, q, person, user, recv)
    except billing.StripeUnavailable:
        with db:
            db.execute("UPDATE fund_donations SET status='cancelled', ended_at=? WHERE id=? AND status='pending'", (_now(), donation))
        return _render_step2(db, camp, user, gift, person, notice="O pagamento está indisponível agora. Nada foi cobrado. "
                             "Tente de novo em instantes.", status=503)
    return redirect(sess["url"], code=303)


class OverDayLimit(Exception):
    """A contribuição passaria do limite por pessoa em 24 horas."""


def create(db, camp, user, q, person, recv, source, day_limit=None):
    """Grava a contribuição pendente, só se a campanha ainda estiver aberta. Devolve o código (24 bytes aleatórios).
    Com day_limit, a soma do dia e a gravação ficam na mesma transação, com a trava de escrita tomada antes de somar: duas
    contribuições da mesma pessoa ao mesmo tempo não leem o mesmo total. Passou do limite: OverDayLimit, nada gravado."""
    token = secrets.token_urlsafe(24)
    now = _now()
    with db:
        if not db.in_transaction:
            db.execute("BEGIN IMMEDIATE")
        if day_limit is not None and day_total(db, user, person["email"]) + q["total"] > day_limit:
            raise OverDayLimit
        cur = db.execute("""INSERT INTO fund_donations(id,campaign_id,group_id,campaign_title,church_name,legal_name,cnpj,user_id,
                            amount_cents,cover_cents,total_cents,fee_cents,method,name,name_mode,email,message,status,charge_mode,
                            stripe_account,consent_version,consent_at,adult_declared,source,livemode,simulated,created)
                            SELECT ?,c.id,c.group_id,c.title,?,?,?,?,?,?,?,?,?,?,?,?,?,'pending',?,?,?,?,?,?,?,?,?
                            FROM fund_campaigns c WHERE c.id=? AND c.status='aberta'""",
                         (token, camp["g_name"], camp.get("acc_legal") or "", camp.get("acc_cnpj") or "", user["id"] if user else None,
                          q["amount"], q["cover"], q["total"], q["fee"], q["method"], person["nome"], person["mostrar"], person["email"],
                          person["mensagem"], recv["mode"], recv["account"], CONSENT_VERSION, now, int(person["maior"]), source,
                          recv["livemode"], int(recv["simulated"]), now, camp["id"]))
    return token if cur.rowcount == 1 else None


def open_session(db, camp, donation, q, person, user, recv):
    """Cria a sessão de pagamento da Stripe, fora de qualquer transação. Cobrança direta: na conta da igreja (Stripe-Account),
    com application_fee_amount. Com destino: na conta do site, com on_behalf_of e transfer_data para a igreja."""
    origin = billing._origin()
    back = origin + url_for("fund_give.status", token=donation)
    title = camp["title"]
    fields = {"mode": "payment", "submit_type": "donate", "locale": "pt-BR", "client_reference_id": donation,
              "payment_method_types[0]": q["method"], "success_url": back, "cancel_url": back + "?cancelou=1",
              "customer_email": person["email"], "metadata[fund_donation]": donation, "metadata[campaign]": str(camp["id"]),
              "payment_intent_data[metadata][fund_donation]": donation,
              "payment_intent_data[description]": f"Contribuição para {title}"[:200],
              "line_items[0][quantity]": "1", "line_items[0][price_data][currency]": "brl",
              "line_items[0][price_data][unit_amount]": str(q["total"]),
              "line_items[0][price_data][product_data][name]": f"Contribuição para {title}"[:120],
              "line_items[0][price_data][product_data][description]": f"Contribuição voluntária para {camp['g_name']}"[:200],
              "expires_at": str(_now() + SESSION_MINUTES * 60)}
    if q["method"] == "pix":
        fields["payment_method_options[pix][expires_after_seconds]"] = str(PIX_SECONDS)
    if q["fee"]:
        fields["payment_intent_data[application_fee_amount]"] = str(q["fee"])
    account = None
    if recv["mode"] == "destino":
        fields["payment_intent_data[on_behalf_of]"] = recv["account"]
        fields["payment_intent_data[transfer_data][destination]"] = recv["account"]
    else:
        account = recv["account"]
    sess = billing._stripe("checkout/sessions", fields, idem=f"fund-{donation}", account=account)
    if not str(sess.get("id") or "").startswith("cs_") or not str(sess.get("url") or "").startswith("https://"):
        raise billing.StripeUnavailable
    with db:
        db.execute("UPDATE fund_donations SET session_id=?, session_url=?, expires_at=? WHERE id=?",
                   (sess["id"], sess["url"][:500], sess.get("expires_at") if isinstance(sess.get("expires_at"), int) else None, donation))
    return sess


# ───────── confirmação (webhooks e volta do pagamento)
def donation(db, token):
    if not isinstance(token, str) or not re.fullmatch(r"[A-Za-z0-9_-]{20,64}", token):
        return None
    return db.execute("SELECT * FROM fund_donations WHERE id=?", (token,)).fetchone()


def _assign_receipt(db, row, paid_at):
    """Dentro da transação que marcou a contribuição como paga: o próximo número da igreja no ano (de Brasília)."""
    year = datetime.fromtimestamp(paid_at, BRT).year
    db.execute("""INSERT INTO fund_receipt_seq(group_id, year, livemode, last) VALUES(?,?,?,1)
                  ON CONFLICT(group_id, year, livemode) DO UPDATE SET last=last+1""", (row["group_id"], year, row["livemode"]))
    seq = db.execute("SELECT last FROM fund_receipt_seq WHERE group_id=? AND year=? AND livemode=?",
                     (row["group_id"], year, row["livemode"])).fetchone()[0]
    number = f"{'BB' if row['livemode'] else 'BB-TESTE'}-{row['group_id']}-{year}-{seq:06d}"
    db.execute("UPDATE fund_donations SET receipt_year=?, receipt_seq=?, receipt_no=? WHERE id=? AND receipt_no IS NULL",
               (year, seq, number, row["id"]))
    return number


def mark_paid(db, row, intent=None, email="", stamp=None):
    """Idempotente: a mesma confirmação pode chegar pelos dois webhooks e pela volta. Só a primeira muda e numera o recibo.
    Não olha o estado da campanha: um pagamento que chega depois do encerramento ainda conta."""
    paid_at = stamp or _now()
    done = db.execute("""UPDATE fund_donations SET status='paid', paid_at=?, ended_at=NULL, payment_intent=COALESCE(?, payment_intent),
                         email=CASE WHEN email='' THEN ? ELSE email END
                         WHERE id=? AND status IN ('pending','awaiting','expired','cancelled','failed')""",
                      (paid_at, intent, (email or "")[:EMAIL_MAX], row["id"])).rowcount
    if not done:
        return False
    _assign_receipt(db, row, paid_at)
    try:                       # quem contribuiu passa a acompanhar; meta e marcos (etapa 10). Aviso nunca desfaz o pagamento.
        import fund_notices
        fund_notices.after_paid(db, row)
    except Exception:
        current_app.logger.warning("Falha ao gravar os avisos da contribuição confirmada.")
    return True


def _intent_id(sess):
    pi = sess.get("payment_intent")
    return pi.get("id") if isinstance(pi, dict) else pi if isinstance(pi, str) else None


def _pix_of(sess):
    """O código Pix "copia e cola" e o vencimento, quando a sessão traz o PaymentIntent expandido."""
    pi = sess.get("payment_intent")
    action = (pi.get("next_action") or {}) if isinstance(pi, dict) else {}
    qr = action.get("pix_display_qr_code") or {}
    code = qr.get("data") if isinstance(qr.get("data"), str) else ""
    return code[:1000], qr.get("expires_at") if isinstance(qr.get("expires_at"), int) else None


def apply_session(db, row, sess, kind=None, stamp=None):
    """Aplica uma sessão de pagamento da Stripe à contribuição (dentro da transação). Confere a sessão, o código, o valor e a
    moeda. Devolve a nota do que aconteceu. kind: o tipo do evento, quando veio de webhook."""
    if row["session_id"] and sess.get("id") != row["session_id"]:
        return "sessão diferente da criada"
    if (sess.get("metadata") or {}).get("fund_donation") != row["id"]:
        return "contribuição diferente"
    now = stamp or _now()
    if kind == "checkout.session.async_payment_failed":
        done = db.execute("UPDATE fund_donations SET status='failed', ended_at=? WHERE id=? AND status IN ('pending','awaiting')",
                          (now, row["id"])).rowcount
        return "pagamento recusado" if done else "sem mudança"
    if kind == "checkout.session.expired" or sess.get("status") == "expired":
        # Quem pediu para cancelar (voltou da Stripe sem pagar) fica cancelado; o resto, vencido.
        done = db.execute("""UPDATE fund_donations SET status=CASE WHEN cancel_asked IS NOT NULL THEN 'cancelled' ELSE 'expired' END,
                             ended_at=? WHERE id=? AND status IN ('pending','awaiting')""", (now, row["id"])).rowcount
        return "sessão vencida" if done else "sem mudança"
    if sess.get("payment_status") == "paid":
        if sess.get("amount_total") != row["total_cents"] or (sess.get("currency") or "").lower() != "brl":
            current_app.logger.error("Contribuição %s: a sessão paga não confere com o registro.", row["id"][:6])
            return "valor ou moeda não conferem"
        email = ((sess.get("customer_details") or {}).get("email") or sess.get("customer_email") or "")
        return "paga" if mark_paid(db, row, _intent_id(sess), email, now) else "já estava paga"
    if sess.get("status") == "complete":     # Pix: a pessoa terminou a sessão e o banco ainda não pagou
        code, expires = _pix_of(sess)
        done = db.execute("""UPDATE fund_donations SET status=CASE WHEN status='pending' THEN 'awaiting' ELSE status END,
                             payment_intent=COALESCE(?, payment_intent), pix_code=CASE WHEN ?!='' THEN ? ELSE pix_code END,
                             pix_expires=COALESCE(?, pix_expires) WHERE id=? AND status IN ('pending','awaiting')""",
                          (_intent_id(sess), code, code, expires, row["id"])).rowcount
        return "esperando o Pix" if done else "sem mudança"
    return "sem mudança"


def on_connect_event(db, event):
    """Eventos checkout.session.* que chegam pelo webhook Connect (cobrança direta), dentro da transação do webhook.
    Recusa (sem efeito) o evento de uma conta que não é a da contribuição, de outro ambiente ou de uma contribuição do modo
    com destino."""
    obj = event["data"]["object"]
    row = donation(db, (obj.get("metadata") or {}).get("fund_donation"))
    if row is None:
        return "contribuição desconhecida"
    if row["stripe_account"] != event["account"] or row["charge_mode"] != "direta":
        current_app.logger.warning("Webhook Connect: evento de contribuição de outra conta recusado (%s).", event["type"])
        return "recusado: conta diferente da campanha"
    if row["livemode"] != int(bool(event.get("livemode"))) or row["livemode"] != live():
        return "recusado: outro ambiente"
    return apply_session(db, row, obj, event["type"], event.get("created"))


def on_platform_session(db, obj, kind, stamp=None):
    """Eventos checkout.session.* do webhook da plataforma (/webhooks/stripe): só o modo de cobrança com destino."""
    row = donation(db, (obj.get("metadata") or {}).get("fund_donation"))
    if row is None or row["charge_mode"] != "destino" or row["livemode"] != live():
        return "não é desta plataforma"
    return apply_session(db, row, obj, kind, stamp)


def refresh(db, row, force=False):
    """Volta do pagamento e acompanhamento do Pix: se o aviso da Stripe atrasou, consulta a sessão. No máximo uma consulta a
    cada CHECK_EVERY segundos por contribuição. Nada de transação aberta enquanto espera a Stripe. Devolve a linha nova."""
    if (row["status"] not in OPEN or not row["session_id"] or row["simulated"] or row["livemode"] != live()):
        return row
    now = _now()
    if not force and row["checked"] and now - row["checked"] < CHECK_EVERY:
        return row
    with db:
        db.execute("UPDATE fund_donations SET checked=? WHERE id=?", (now, row["id"]))
    account = row["stripe_account"] if row["charge_mode"] == "direta" else None
    try:
        sess = billing._stripe(f"checkout/sessions/{row['session_id']}?expand[]=payment_intent", account=account)
    except billing.StripeUnavailable:
        return row
    with db:
        apply_session(db, row, sess)
    flush_receipts(db, row["id"])
    return donation(db, row["id"])


# ───────── expirar sessões abertas
def expire_open(db, campaign_id=None, group_id=None, limit=50):
    """Expira na Stripe as sessões de pagamento abertas (de uma campanha, de uma igreja ou de todas). Sessão que a pessoa já
    terminou (Pix esperando o banco) não é expirada: o Pix vence sozinho e, se chegar, conta. Devolve quantas expirou."""
    sql = "SELECT * FROM fund_donations WHERE status='pending' AND livemode=? AND created>?"
    args = [live(), _now() - 2 * 86400]
    if campaign_id is not None:
        sql += " AND campaign_id=?"
        args.append(campaign_id)
    if group_id is not None:
        sql += " AND group_id=?"
        args.append(group_id)
    n = 0
    # Na hora da pausa vão as primeiras `limit` sessões (a tela não espera demais); o agendador (tick) leva o resto.
    for row in db.execute(sql + " ORDER BY created DESC LIMIT ?", args + [limit]).fetchall():
        if row["simulated"]:
            with db:
                n += db.execute("UPDATE fund_donations SET status='expired', ended_at=? WHERE id=? AND status='pending'",
                                (_now(), row["id"])).rowcount
            continue
        if not row["session_id"]:
            if row["created"] < _now() - 600:     # a sessão nunca foi criada (a Stripe não respondeu e a página caiu)
                with db:
                    n += db.execute("UPDATE fund_donations SET status='cancelled', ended_at=? WHERE id=? AND status='pending'",
                                    (_now(), row["id"])).rowcount
            continue
        account = row["stripe_account"] if row["charge_mode"] == "direta" else None
        try:
            sess = billing._stripe(f"checkout/sessions/{row['session_id']}/expire", {}, account=account)
        except billing.StripeUnavailable:     # a pessoa pode ter acabado de pagar: o webhook decide
            continue
        with db:
            note = apply_session(db, row, sess)
        n += note == "sessão vencida"
    return n


def tick(db):
    """Agendador: expira as sessões de campanhas que deixaram de receber (pausa, suspensão, encerramento, conta da igreja,
    módulo desligado, "Parar tudo"), tenta de novo os cancelamentos que a Stripe não confirmou e manda os recibos que
    falharam. {'expiradas': n, 'recibos': n}."""
    expired = 0
    for row in db.execute("""SELECT * FROM fund_donations WHERE status='pending' AND cancel_asked IS NOT NULL AND livemode=?
                             AND created>? ORDER BY created LIMIT 50""", (live(), _now() - 2 * 86400)).fetchall():
        expired += cancel(db, row)
    for r in db.execute("SELECT DISTINCT campaign_id FROM fund_donations WHERE status='pending' AND livemode=? AND created>?",
                        (live(), _now() - 2 * 86400)).fetchall():
        camp = fcamp.campaign(db, r["campaign_id"])
        if camp is None or closed_reason(db, camp) is not None:
            expired += expire_open(db, campaign_id=r["campaign_id"], limit=500)
    return {"expiradas": expired, "recibos": flush_receipts(db)}


# ───────── totais da campanha
TOTALS_SQL = """(SELECT COALESCE(SUM(d.total_cents - d.refunded_cents - d.disputed_cents), 0) FROM fund_donations d
                   WHERE d.campaign_id=c.id AND d.livemode=? AND d.status IN ('paid','refunded')) AS raised_cents,
                  (SELECT count(*) FROM fund_donations d WHERE d.campaign_id=c.id AND d.livemode=? AND d.status='paid') AS paid_count"""


def totals(db, cid):
    """O que entrou na campanha no ambiente atual: {'cents', 'count'}. Contribuições confirmadas (o valor pago, com a taxa do
    site e a cobertura), menos reembolsos e contestações. A contagem é de contribuições pagas."""
    row = db.execute("""SELECT COALESCE(SUM(total_cents - refunded_cents - disputed_cents), 0) AS cents,
                               COALESCE(SUM(status='paid'), 0) AS n
                        FROM fund_donations WHERE campaign_id=? AND livemode=? AND status IN ('paid','refunded')""",
                     (cid, live())).fetchone()
    return {"cents": max(0, row["cents"]), "count": row["n"]}


# ───────── recibo por e-mail
def _receipt_link(row):
    return fund_sign._base_url() + url_for("fund_give.receipt", token=row["id"])


def _campaign_link(db, row):
    camp = db.execute("SELECT id, slug, title FROM fund_campaigns WHERE id=?", (row["campaign_id"],)).fetchone()
    if camp is None:
        return fund_sign._base_url()
    import fund_page
    return fund_sign._base_url() + fund_page.path_of(dict(camp))


def receipt_mail(db, row):
    """(assunto, texto) do recibo. Só para quem contribuiu; a igreja não recebe nada disto."""
    who = row["name"]
    if not who and row["user_id"]:
        u = db.execute("SELECT name FROM users WHERE id=?", (row["user_id"],)).fetchone()
        who = u["name"] if u else ""
    hello = f"Olá, {first_name(who)}." if first_name(who) else "Olá."
    church = row["church_name"] + (f" ({row['legal_name']}, CNPJ {fund_connect.show_cnpj(row['cnpj'])})" if row["legal_name"] and row["cnpj"]
                                   else "")
    method = "Pix" if row["method"] == "pix" else "cartão de crédito"
    lines = [hello,
             f"Recebemos a sua contribuição de {money(row['total_cents'])} para a campanha “{row['campaign_title']}”, da {church}, "
             f"em {when(row['paid_at'])}, por {method}.",
             f"Recibo {row['receipt_no']}."]
    if row["cover_cents"]:
        lines.append(f"Desse valor, {money(row['cover_cents'])} você somou para cobrir as taxas.")
    lines.append(f"A taxa da Bíblia de Bolso incluída neste valor é de {money(row['fee_cents'])}. "
                 "A tarifa do meio de pagamento é descontada da igreja.")
    lines.append(f"Acompanhe a campanha e a prestação de contas: {_campaign_link(db, row)}")
    lines.append(f"Veja e imprima o recibo: {_receipt_link(row)}")
    lines.append(f"Precisa de reembolso? Peça pelo recibo: {_receipt_link(row)}#reembolso")
    lines.append(TAX_NOTE)
    lines.append("Bíblia de Bolso")
    return f"Recibo da sua contribuição: {row['campaign_title'][:60]}", "\n\n".join(lines)


def flush_receipts(db=None, only=None):
    """Recibo por e-mail, uma vez por contribuição paga e fora da transação de quem confirmou. Reserva antes de enviar (dois
    avisos ao mesmo tempo não mandam em dobro); se o envio falha, devolve a reserva para a próxima vez. Devolve quantos foram."""
    db = db or get_db()
    rows = db.execute("""SELECT * FROM fund_donations WHERE status='paid' AND mailed=0 AND simulated=0 AND email!='' AND paid_at>?
                         AND (? IS NULL OR id=?) LIMIT 20""", (_now() - 3 * 86400, only, only)).fetchall()
    sent = 0
    for row in rows:
        with db:
            if not db.execute("UPDATE fund_donations SET mailed=1 WHERE id=? AND mailed=0", (row["id"],)).rowcount:
                continue
        try:
            subject, text = receipt_mail(db, row)
            ok = fund_sign._send_mail(row["email"], subject, text)
        except Exception:
            ok = False
            current_app.logger.warning("Falha ao montar ou enviar o recibo de uma contribuição.")
        if ok:
            sent += 1
        else:
            with db:
                db.execute("UPDATE fund_donations SET mailed=0 WHERE id=?", (row["id"],))
    return sent


# ───────── volta do pagamento e recibo
def _token_page(template, **ctx):
    resp = current_app.make_response(render_template(template, **ctx))
    resp.headers["Cache-Control"] = "private, no-store"
    resp.headers["X-Robots-Tag"] = "noindex, nofollow"
    return resp


def _status_key(row):
    """O que a volta mostra: recebido, esperando o Pix, indo para o pagamento, cancelado, Pix vencido, recusado."""
    st = row["status"]
    if st in SETTLED:
        return "recebido"
    if st == "pending" and row["cancel_asked"]:
        return "confirmando"
    if st == "awaiting" or (st == "pending" and row["method"] == "pix" and row["pix_code"]):
        return "pix"
    if st == "pending":
        return "pendente"
    if st == "expired":
        return "pix_vencido" if row["method"] == "pix" else "vencido"
    if st == "failed":
        return "recusado"
    return "cancelado"


def qr_svg(code):
    import fund_page
    return fund_page.qr_svg(code, "QR code do Pix") if code else ""


def _status_ctx(db, row):
    import fund_page
    camp = fund_page.load(db, row["campaign_id"])
    path = fund_page.path_of(camp) if camp else "/"
    retry = path + "?" + urlencode({"valor": "outro", "outro": money(row["amount_cents"])[3:], "meio": row["method"]}) + "#contribuir"
    who = row["name"]
    if not who and row["user_id"]:
        u = db.execute("SELECT name FROM users WHERE id=?", (row["user_id"],)).fetchone()
        who = u["name"] if u else ""
    return dict(d=row, key=_status_key(row), camp=camp, path=path, retry=retry, money=money, when=when, first=first_name(who),
                qr=qr_svg(row["pix_code"]) if _status_key(row) == "pix" else "", methods=METHODS,
                share_title=(f"Contribuí com a campanha {camp['title']}, da {camp['g_name']}." if camp else ""),
                simulated=bool(row["simulated"]) and fund_connect.simulated(), cnpj=fund_connect.show_cnpj(row["cnpj"]), now_ts=_now())


@bp.get("/contribuicao/<token>")
def status(token):
    """Volta do pagamento. O endereço tem o código secreto da contribuição. Se o aviso da Stripe atrasou, consulta a sessão;
    se a pessoa voltou pelo "cancelar" da Stripe, expira a sessão e, com a expiração confirmada, diz que nada foi cobrado.
    Um cancelamento ainda não confirmado é tentado de novo a cada visita."""
    db = get_db()
    row = donation(db, token)
    if row is None:
        abort(404)
    if (request.args.get("cancelou") or row["cancel_asked"]) and row["status"] == "pending":
        row = refresh(db, row, force=True)
        if row["status"] == "pending":
            cancel(db, row)
            row = donation(db, token)
    else:
        row = refresh(db, row)
    flush_receipts(db, row["id"])
    return _token_page("fund_give_status.html", **_status_ctx(db, donation(db, token)))


def cancel(db, row):
    """A pessoa voltou da Stripe sem pagar: expira a sessão (para não pagar depois sem querer). Só fica cancelada depois de a
    Stripe confirmar a expiração. Se a Stripe não responde, ou recusa porque o pagamento terminou logo antes, a contribuição
    continua pendente, com o pedido anotado (cancel_asked): a volta, o webhook, o refresh e o tick ainda a conferem, e a tela
    diz que o resultado não está confirmado. Devolve 1 se ficou cancelada agora."""
    now = _now()
    if not row["session_id"] or row["simulated"]:      # nada foi aberto na Stripe
        with db:
            return db.execute("UPDATE fund_donations SET status='cancelled', ended_at=? WHERE id=? AND status='pending'",
                              (now, row["id"])).rowcount
    with db:                                           # o pedido fica anotado antes de chamar a Stripe
        db.execute("UPDATE fund_donations SET cancel_asked=COALESCE(cancel_asked, ?) WHERE id=? AND status='pending'", (now, row["id"]))
    account = row["stripe_account"] if row["charge_mode"] == "direta" else None
    try:
        sess = billing._stripe(f"checkout/sessions/{row['session_id']}/expire", {}, account=account)
    except billing.StripeUnavailable:
        # Tempo esgotado ou recusa (a sessão pode ter acabado de ser paga): consulta a sessão uma vez; o resto fica para
        # o webhook, a próxima visita e o tick.
        refresh(db, donation(db, row["id"]), force=True)
        return 0
    with db:
        note = apply_session(db, donation(db, row["id"]), sess)
    flush_receipts(db, row["id"])
    return int(note == "sessão vencida")


@bp.get("/contribuicao/<token>/estado")
def state(token):
    """Para o acompanhamento do Pix (a cada 4 segundos, por até 10 minutos): a situação, lida no banco e, de vez em quando,
    na Stripe."""
    db = get_db()
    row = donation(db, token)
    if row is None:
        abort(404)
    row = refresh(db, row)
    resp = jsonify({"key": _status_key(row)})
    resp.headers["Cache-Control"] = "no-store"
    resp.headers["X-Robots-Tag"] = "noindex"
    return resp


@bp.get("/contribuicao/<token>/recibo")
def receipt(token):
    """Recibo imprimível, só de contribuição confirmada. O endereço tem o código secreto."""
    db = get_db()
    row = donation(db, token)
    if row is None:
        abort(404)
    if row["status"] not in SETTLED or not row["receipt_no"]:
        return redirect(url_for("fund_give.status", token=token), code=303)
    import fund_refunds
    return _token_page("fund_give_receipt.html", **_status_ctx(db, row), tax_note=TAX_NOTE, rf=fund_refunds.receipt_ctx(db, row))


@bp.post("/contribuicao/<token>/simular")
def simulate(token):
    """Homologação: confirma, vence ou cancela um pagamento de mentira. Fora do STAGING=1 este endereço não existe."""
    if not fund_connect.simulated():
        abort(404)
    db = get_db()
    row = donation(db, token)
    if row is None or not row["simulated"]:
        abort(404)
    action = request.form.get("acao")
    with db:
        if action == "pagar":
            mark_paid(db, row)
        elif action == "vencer":
            db.execute("UPDATE fund_donations SET status='expired', ended_at=? WHERE id=? AND status IN ('pending','awaiting')", (_now(), token))
        else:
            db.execute("UPDATE fund_donations SET status='cancelled', ended_at=? WHERE id=? AND status='pending'", (_now(), token))
    return redirect(url_for("fund_give.status", token=token), code=303)
