"""Arrecadação das igrejas: base e políticas (etapa 2 do plano).

O que existe nesta etapa
  - Políticas versionadas. Cada gravação em /ademir/arrecadacao/politicas cria uma versão nova, completa (JSON com todas
    as regras), com motivo obrigatório, quem e quando. Nada é editado no lugar: a versão em vigor é a de número maior.
    As campanhas (etapas seguintes) guardam o número da versão com que foram enviadas para assinatura e leem
    policy_version(db, n); o que mudar aqui vale só para as próximas.
  - Chave liga e desliga do módulo, dentro da política. Nasce desligada e sem taxa, e não liga enquanto a taxa estiver vazia.
  - "Parar tudo": suspende todas as contribuições na hora, fora das versões (fund_settings), com motivo, quem e quando.
    As etapas de contribuição precisam perguntar accepting(db) antes de abrir a folha ou a sessão da Stripe.
  - Registro (fund_audit) do que o dono fez aqui.

Valores sempre em centavos; percentuais em pontos-base (2,50% = 250); datas em segundos UTC.
"""
import json
import re
import time
from datetime import datetime
from zoneinfo import ZoneInfo

from flask import Blueprint, abort, flash, g as flask_g, has_request_context, jsonify, redirect, render_template, request, url_for

from accounts import admin_required, current_user
from core import get_db

bp = Blueprint("fundraising", __name__)

BRT = ZoneInfo("America/Sao_Paulo")
FEE_BPS_MAX = 3000          # 30%
FEE_FIXED_MAX = 1000        # R$ 10,00
NOTE_MIN, NOTE_MAX = 5, 300
STOP_REASON_MIN = 10
STOP_WORD = "SUSPENDER"
PREVIEW_AMOUNTS = (2000, 5000, 10000, 50000)      # mais a contribuição mínima, onde a taxa pesa mais
PRESETS_MAX = 6
# Regras fixas de propósito: aparecem travadas na tela, com o motivo.
PHOTO_MIN = (1200, 675)
GALLERY_MAX = 12

CATEGORIES = (   # (chave, nome, ligada por padrão, observação na tela, travada)
    ("obra", "Obra e reforma", True, "", False),
    ("social", "Ação social", True, "", False),
    ("missoes", "Missões", True, "", False),
    ("equipamentos", "Equipamentos", True, "", False),
    ("criancas", "Crianças e jovens", True, "", False),
    ("emergencia", "Emergência", True, "", False),
    ("pessoa", "Pessoa ou família", True, "Exige análise e termo do beneficiário.", False),
    ("sustento", "Sustento ministerial", False, "Desligada até haver regra própria.", False),
    ("mensal", "Manutenção mensal (recorrente)", False, "Desligada até o teste da contribuição mensal com cartão.", True),
)
CATEGORY_NAMES = {key: name for key, name, *_ in CATEGORIES}

CHOICES = {
    "mode": (("convite", "Só igrejas convidadas"), ("aberto", "Qualquer igreja com página")),
    "review": (("todas", "Todas as campanhas"), ("casos", "Só nos casos abaixo"), ("nenhuma", "Nenhuma")),
    "cosigner": (("sempre", "Sempre"), ("acima", "Só com meta acima de um valor")),
}
METHODS = (("pix", "Pix"), ("card", "Cartão de crédito"))

# Cada regra: (chave, rótulo curto para a lista de mudanças, tipo, padrão, mínimo, máximo, unidade).
# Tipos: bool, choice, money (centavos), money? (centavos ou vazio), pct (pontos-base), pct? (ou vazio), int, presets, methods, text.
FIELDS = (
    ("enabled", "Arrecadação ligada no site", "bool", False, None, None, ""),
    ("mode", "Quem pode pedir", "choice", "convite", None, None, ""),
    ("accept_new", "Aceitar novas campanhas", "bool", True, None, None, ""),
    ("fee_bps", "Taxa padrão", "pct?", None, 0, FEE_BPS_MAX, ""),
    ("fee_fixed_cents", "Valor fixo por contribuição", "money", 0, 0, FEE_FIXED_MAX, ""),
    ("fee_cap_cents", "Teto da taxa por contribuição", "money?", None, 1, 100_000, ""),
    ("fee_refund", "Devolver a taxa em reembolsos", "bool", True, None, None, ""),
    ("fee_dispute_lost", "Devolver a taxa em contestação perdida", "bool", True, None, None, ""),
    ("cover_fee_option", "Quem contribui pode cobrir as taxas", "bool", True, None, None, ""),
    ("stripe_card_bps", "Tarifa estimada no cartão", "pct", 399, 0, 1500, ""),
    ("stripe_card_fixed_cents", "Fixo estimado no cartão", "money", 39, 0, 500, ""),
    ("stripe_pix_bps", "Tarifa estimada no Pix", "pct?", None, 0, 1500, ""),
    ("gift_min_cents", "Contribuição mínima", "money", 500, 100, 10_000, ""),
    ("gift_max_cents", "Contribuição máxima", "money", 500_000, 1_000, 5_000_000, ""),
    ("account_above_cents", "Valor que exige conta e e-mail confirmado", "money", 300_000, 100, 5_000_000, ""),
    ("daily_per_person_cents", "Total por pessoa por dia", "money", 1_000_000, 100, 10_000_000, ""),
    ("presets", "Valores sugeridos", "presets", [2000, 5000, 10000, 20000], None, None, ""),
    ("methods", "Meios de pagamento", "methods", ["pix", "card"], None, None, ""),
    ("gift_message", "Mensagem junto da contribuição", "bool", False, None, None, ""),
    ("goal_min_cents", "Meta mínima", "money", 10_000, 1_000, 1_000_000, ""),
    ("goal_max_cents", "Meta máxima", "money", 50_000_000, 10_000, 500_000_000, ""),
    ("first_goal_max_cents", "Meta máxima da primeira campanha", "money", 3_000_000, 1_000, 500_000_000, ""),
    ("cap_90d_cents", "Teto dos primeiros 90 dias", "money", 6_000_000, 1_000, 500_000_000, ""),
    ("duration_min_days", "Duração mínima", "int", 7, 1, 90, "dias"),
    ("duration_max_days", "Duração máxima", "int", 365, 7, 730, "dias"),
    ("open_per_church", "Campanhas abertas por igreja", "int", 3, 1, 10, ""),
    ("story_min", "História com pelo menos", "int", 300, 80, 2000, "letras"),
    ("reserve_max_pct", "Reserva para imprevistos", "int", 10, 0, 30, "% da soma"),
    ("review", "Análise da Bíblia de Bolso", "choice", "todas", None, None, ""),
    ("review_first", "Analisar a primeira campanha", "bool", True, None, None, ""),
    ("review_goal_above_cents", "Analisar meta acima de", "money", 5_000_000, 1_000, 500_000_000, ""),
    ("review_person", "Analisar campanha para pessoa ou família", "bool", True, None, None, ""),
    ("church_min_age_days", "Igreja cadastrada há menos de", "int", 30, 0, 365, "dias"),
    ("cosigner", "Segunda assinatura", "choice", "sempre", None, None, ""),
    ("cosigner_above_cents", "Segunda assinatura a partir de", "money", 1_000_000, 1_000, 500_000_000, ""),
    ("otp_sms", "Código também por SMS", "bool", False, None, None, ""),
    ("reauth_minutes", "Entrada recente para assinar", "int", 10, 5, 30, "min"),
    ("proof_deadline_days", "Prazo da prestação de contas", "int", 90, 30, 180, "dias"),
    ("proof_min_pct", "Mínimo comprovado para concluir", "int", 80, 50, 100, "%"),
    ("late_grace_days", "Tolerância antes de avisar você", "int", 30, 0, 90, "dias"),
    ("partial_every_days", "Prestação parcial a cada", "int", 60, 30, 120, "dias"),
    ("refund_reply_days", "Prazo para responder reembolso", "int", 7, 3, 30, "dias"),
    ("report_pause_accounts", "Pausar com denúncias de", "int", 3, 2, 20, "contas"),
    ("report_min_account_days", "Idade mínima da conta que denuncia", "int", 7, 0, 90, "dias"),
    ("prohibited", "Proibido nas campanhas", "text", "Prometer bênção, cura ou prosperidade em troca de contribuição.\n"
     "Arrecadar para dívida pessoal de pessoa física.\nFins político-partidários.\nSorteio, rifa ou prêmio.", None, None, ""),
    ("notify_followers", "Avisar quem segue a igreja", "bool", True, None, None, ""),
    ("announce_cooldown_days", "Um anúncio de campanha nova a cada", "int", 14, 0, 60, "dias"),
    ("update_notify_per_week", "Novidades que avisam por semana", "int", 1, 0, 3, ""),
)
FIELD = {f[0]: f for f in FIELDS}


def _default_categories():
    return {key: {"on": on, "fee_bps": None} for key, _, on, _, _ in CATEGORIES}


def defaults():
    out = {key: (list(default) if isinstance(default, list) else default) for key, _, _, default, *_ in FIELDS}
    out["categories"] = _default_categories()
    return out


# A tela, grupo a grupo. Cada linha: nome, explicação, padrão e as regras que ela edita. "locked" é texto fixo.
GROUPS = (
    {"id": "s-liga", "title": "Liga e desliga", "jump": "Liga e desliga", "rows": (
        {"name": "Arrecadação ligada no site", "why": "Desligada, nenhuma campanha aceita contribuição. As páginas e as prestações de "
         "contas continuam abertas. Não liga com a taxa vazia.", "keys": ("enabled",)},
        {"name": "Quem pode pedir", "why": "Convidadas: só as igrejas que você liberou podem pedir a conta de recebimento.", "keys": ("mode",)},
        {"name": "Aceitar novas campanhas", "why": "Desligue para uma pausa sem afetar as campanhas que já estão no ar.", "keys": ("accept_new",)},
    )},
    {"id": "s-taxa", "title": "Taxa da Bíblia de Bolso", "jump": "Taxa",
     "intro": "Sai de cada contribuição direto para a conta do site, pela Stripe. A tarifa do meio de pagamento é cobrada da igreja. "
              "Quem contribui vê as duas antes de pagar.", "rows": (
        {"name": "Taxa padrão", "why": "De 0 a 30. Vazia, o módulo não liga. A taxa não pode levar a contribuição mínima inteira.",
         "keys": ("fee_bps",)},
        {"name": "Valor fixo por contribuição", "def": "Até R$ 10,00", "keys": ("fee_fixed_cents",)},
        {"name": "Teto da taxa por contribuição", "why": "Vazio, sem teto. Com teto, nenhuma contribuição paga mais do que ele de taxa.",
         "keys": ("fee_cap_cents",)},
        {"name": "Devolver a taxa em reembolsos", "why": "Na mesma proporção do valor devolvido.", "keys": ("fee_refund",)},
        {"name": "Devolver a taxa quando a igreja perde uma contestação", "keys": ("fee_dispute_lost",)},
        {"name": "Quem contribui pode cobrir as taxas", "why": "A caixa aparece sempre desmarcada, com o valor estimado.",
         "keys": ("cover_fee_option",)},
        {"name": "Tarifa estimada da Stripe no cartão", "why": "Confira na tabela da Stripe. Serve só para as estimativas na tela; "
         "nunca para cobrar.", "keys": ("stripe_card_bps", "stripe_card_fixed_cents"), "joiner": "+"},
        {"name": "Tarifa estimada da Stripe no Pix", "why": "Sem valor, a folha não mostra estimativa para o Pix e diz que a Stripe "
         "desconta da igreja.", "keys": ("stripe_pix_bps",)},
        {"name": "Gorjeta para a Bíblia de Bolso no pagamento", "why": "Fica desligada de propósito: confunde quem quer dar para a igreja.",
         "locked": "Desligada"},
        {"preview": True},
    )},
    {"id": "s-contr", "title": "Contribuição", "jump": "Contribuição", "intro": "O que a folha de contribuição aceita.", "rows": (
        {"name": "Contribuição mínima", "why": "Abaixo disso, robôs testam cartões roubados.", "def": "Padrão: R$ 5,00",
         "keys": ("gift_min_cents",)},
        {"name": "Contribuição máxima", "why": "Acima disso, a folha manda falar com a igreja.", "keys": ("gift_max_cents",)},
        {"name": "Acima deste valor, só com conta e e-mail confirmado", "keys": ("account_above_cents",)},
        {"name": "Total por pessoa por dia, somando campanhas", "keys": ("daily_per_person_cents",)},
        {"name": "Valores sugeridos na folha", "why": "Até 6 valores, entre o mínimo e o máximo, separados por vírgula.", "keys": ("presets",)},
        {"name": "Meios de pagamento", "keys": ("methods",)},
        {"name": "Quem contribui pode deixar uma mensagem", "why": "Até 280 letras, sem links. Só a tesouraria da igreja lê; "
         "não aparece na página.", "keys": ("gift_message",)},
        {"name": "Menores de 18 anos", "why": "Podem orar, comentar e compartilhar.", "locked": "Não contribuem"},
    )},
    {"id": "s-camp", "title": "Campanhas", "jump": "Campanhas",
     "intro": "Limites para criar. Igrejas novas começam com tetos menores até mostrarem prestação de contas.", "rows": (
        {"name": "Meta", "keys": ("goal_min_cents", "goal_max_cents"), "joiner": "a"},
        {"name": "Meta máxima da primeira campanha da igreja", "why": "Sobe para a meta geral depois de uma prestação final aprovada.",
         "keys": ("first_goal_max_cents",)},
        {"name": "Teto recebido nos primeiros 90 dias da igreja", "keys": ("cap_90d_cents",)},
        {"name": "Duração", "keys": ("duration_min_days", "duration_max_days"), "joiner": "a"},
        {"name": "Campanhas abertas ao mesmo tempo por igreja", "keys": ("open_per_church",)},
        {"name": "História com pelo menos", "keys": ("story_min",)},
        {"name": "Reserva para imprevistos, no máximo", "keys": ("reserve_max_pct",)},
        {"name": "Fotos", "why": f"Capa de pelo menos {PHOTO_MIN[0]} × {PHOTO_MIN[1]}, com descrição. Crianças nas fotos pedem a "
         "autorização dos responsáveis.", "locked": f"Capa obrigatória, até {GALLERY_MAX}"},
        {"categories": True, "name": "Categorias e taxa por categoria", "why": "Taxa vazia usa a taxa padrão."},
    )},
    {"id": "s-anal", "title": "Análise e assinatura", "jump": "Análise e assinatura",
     "intro": "Quem precisa dizer sim antes de a campanha abrir.", "rows": (
        {"name": "Análise da Bíblia de Bolso", "why": "No início, todas. Com “Só nos casos abaixo”, valem as quatro regras seguintes.",
         "keys": ("review",)},
        {"name": "Primeira campanha da igreja", "keys": ("review_first",)},
        {"name": "Meta acima de", "keys": ("review_goal_above_cents",)},
        {"name": "Campanha para uma pessoa ou família", "why": "Pede o termo de consentimento do beneficiário.", "keys": ("review_person",)},
        {"name": "Igreja cadastrada há menos de", "why": "Antes disso, a igreja não pede conta de recebimento.",
         "keys": ("church_min_age_days",)},
        {"name": "Segunda assinatura (tesouraria)", "why": "Precisa ser outra pessoa, com conta de mais de 30 dias e e-mail confirmado. "
         "O valor ao lado só vale com “Só com meta acima de um valor”.", "keys": ("cosigner", "cosigner_above_cents"), "joiner": "a partir de"},
        {"name": "Código para quem assina", "why": "É a prova de que a pessoa controlava o e-mail na hora.", "locked": "Por e-mail, sempre"},
        {"name": "Também por SMS", "why": "Só para quem tem celular confirmado.", "keys": ("otp_sms",)},
        {"name": "Entrada recente exigida para assinar", "keys": ("reauth_minutes",)},
        {"name": "Termo da campanha em vigor", "why": "Sem termo publicado, nenhuma campanha vai para assinatura. As versões ficam em Termos.",
         "locked": "Nenhum publicado", "terms": "campanha"},
    )},
    {"id": "s-contas", "title": "Prestação de contas", "jump": "Prestação de contas",
     "intro": "Sem comprovantes no prazo, a página mostra o atraso com as datas e a igreja não abre outra campanha.", "rows": (
        {"name": "Prazo depois do encerramento", "keys": ("proof_deadline_days",)},
        {"name": "Mínimo comprovado para concluir", "keys": ("proof_min_pct",), "unit": "% do que chegou à igreja"},
        {"name": "Tolerância antes de avisar você", "keys": ("late_grace_days",)},
        {"name": "Prestação parcial em campanhas longas, a cada", "keys": ("partial_every_days",)},
        {"name": "Prazo da igreja para responder um pedido de reembolso", "why": "Sem resposta, o pedido vem para você.",
         "keys": ("refund_reply_days",)},
    )},
    {"id": "s-den", "title": "Denúncias e conteúdo proibido", "jump": "Denúncias",
     "intro": "O texto proibido entra no termo, no aviso do assistente e na lista de motivos de denúncia.", "rows": (
        {"name": "Pausar contribuições com denúncias de", "why": "Contam só contas diferentes, de redes diferentes. A campanha continua "
         "no ar e vai para o topo da fila.", "keys": ("report_pause_accounts",)},
        {"name": "Idade mínima da conta que denuncia", "keys": ("report_min_account_days",)},
        {"name": "Proibido nas campanhas", "why": "Uma regra por linha.", "keys": ("prohibited",), "wide": True},
    )},
    {"id": "s-av", "title": "Avisos aos seguidores", "jump": "Avisos",
     "intro": "Evita que uma igreja vire excesso de avisos no sino de quem a segue.", "rows": (
        {"name": "Avisar quem segue a igreja e quem criou", "why": "Um aviso no sino por pessoa, mesmo que siga os dois.",
         "keys": ("notify_followers",)},
        {"name": "Um anúncio de campanha nova por igreja a cada", "keys": ("announce_cooldown_days",)},
        {"name": "Novidades que avisam, por campanha, por semana", "keys": ("update_notify_per_week",)},
    )},
)


def init(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS fund_settings (key TEXT PRIMARY KEY, value TEXT NOT NULL DEFAULT '');
        -- Uma linha por gravação; nunca é alterada nem apagada. O id é o número da versão.
        CREATE TABLE IF NOT EXISTS fund_policy_versions (
            id INTEGER PRIMARY KEY AUTOINCREMENT, body_json TEXT NOT NULL,
            created_by INTEGER REFERENCES users(id) ON DELETE SET NULL, created INTEGER NOT NULL, note TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS fund_audit (
            id INTEGER PRIMARY KEY AUTOINCREMENT, group_id INTEGER, campaign_id INTEGER,
            actor_id INTEGER REFERENCES users(id) ON DELETE SET NULL, action TEXT NOT NULL, detail_json TEXT NOT NULL DEFAULT '{}',
            created INTEGER NOT NULL
        );
        CREATE INDEX IF NOT EXISTS fund_audit_recent ON fund_audit(id DESC);
        CREATE INDEX IF NOT EXISTS fund_audit_group ON fund_audit(group_id, id DESC);
    """)


def _now():
    return int(time.time())


# ───────── política em vigor
def _merge(body):
    """Corpo gravado sobre os padrões: uma regra nova, criada depois da versão, entra com o valor padrão."""
    out = defaults()
    for key, value in (body or {}).items():
        if key == "categories" and isinstance(value, dict):
            for cat, item in value.items():
                if cat in out["categories"] and isinstance(item, dict):
                    out["categories"][cat] = {"on": bool(item.get("on")), "fee_bps": item.get("fee_bps")}
        elif key in FIELD:
            out[key] = value
    return out


def _row_policy(row):
    out = _merge(json.loads(row["body_json"]))
    out.update(version=row["id"], created=row["created"], created_by=row["created_by"], note=row["note"])
    return out


def policy(db):
    """A política em vigor (a versão de número maior). Sem nenhuma gravação: os padrões, versão 0, desligada e sem taxa."""
    cache = flask_g.setdefault("_fund_policy", {}) if has_request_context() else None
    if cache is not None and "now" in cache:
        return cache["now"]
    row = db.execute("SELECT * FROM fund_policy_versions ORDER BY id DESC LIMIT 1").fetchone()
    out = _row_policy(row) if row else dict(defaults(), version=0, created=None, created_by=None, note="")
    if cache is not None:
        cache["now"] = out
    return out


def policy_version(db, n):
    """Uma versão gravada, como ficou (para a campanha que a guardou). None se não existe."""
    row = db.execute("SELECT * FROM fund_policy_versions WHERE id=?", (int(n),)).fetchone() if n else None
    return _row_policy(row) if row else None


def _forget():
    if has_request_context():
        flask_g.pop("_fund_policy", None)


def _setting(db, key, default=""):
    row = db.execute("SELECT value FROM fund_settings WHERE key=?", (key,)).fetchone()
    return row["value"] if row else default


def _set(db, key, value):
    db.execute("INSERT INTO fund_settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, value))


def stopped(db):
    """'Parar tudo' em vigor: {at, by, reason} ou None."""
    raw = _setting(db, "stop", "")
    if not raw:
        return None
    try:
        return json.loads(raw)
    except ValueError:
        return {"at": 0, "by": None, "reason": ""}      # gravação estragada ainda conta como parado: o lado seguro


def is_open(db, pol=None):
    """O módulo está ligado e tem taxa (sem taxa ele não abre, mesmo que alguém tenha gravado ligado)."""
    pol = pol or policy(db)
    return bool(pol["enabled"] and pol["fee_bps"] is not None)


def accepting(db):
    """Contribuições podem entrar agora: módulo aberto e sem 'Parar tudo'."""
    return is_open(db) and stopped(db) is None


def audit(db, actor, action, detail=None, group_id=None, campaign_id=None):
    """Dentro da transação da ação."""
    db.execute("INSERT INTO fund_audit(group_id,campaign_id,actor_id,action,detail_json,created) VALUES(?,?,?,?,?,?)",
               (group_id, campaign_id, actor["id"] if actor else None, action[:60], json.dumps(detail or {}, ensure_ascii=False), _now()))


# ───────── dinheiro e percentuais
def money(cents, short=False):
    """R$ 5.000,00 (short: R$ 5.000 quando não há centavos)."""
    if cents is None:
        return "—"
    units, rest = divmod(abs(int(cents)), 100)
    whole = f"{units:,}".replace(",", ".")
    text = f"{'-' if cents < 0 else ''}R$ {whole}" + ("" if short and not rest else f",{rest:02}")
    return text


def money_input(cents):
    """Valor para o campo: 5.000,00."""
    return "" if cents is None else money(cents)[3:]


def pct(bps):
    return "" if bps is None else f"{bps // 100},{bps % 100:02}"


def pct_text(bps):
    return "vazia" if bps is None else pct(bps) + "%"


def parse_money(text):
    """'5', '5,00', '5.000', '5.000,00', 'R$ 5,5' → centavos. '' → ''. Texto que não é valor → None."""
    text = re.sub(r"[R$\s]", "", text or "")
    if not text:
        return ""
    if re.fullmatch(r"\d{1,3}(\.\d{3})+(,\d{1,2})?", text):        # 5.000 e 5.000,50: ponto separa milhar
        text = text.replace(".", "")
    elif "," in text and "." in text:
        return None
    text = text.replace(",", ".")
    match = re.fullmatch(r"(\d{1,9})(?:\.(\d{1,2}))?", text)
    if not match:
        return None
    return int(match.group(1)) * 100 + int((match.group(2) or "0").ljust(2, "0"))


def parse_pct(text):
    """'2', '2,5', '2,50%' → 250. '' → ''. Inválido → None."""
    text = (text or "").strip().rstrip("%").strip().replace(",", ".")
    if not text:
        return ""
    match = re.fullmatch(r"(\d{1,3})(?:\.(\d{1,2}))?", text)
    if not match:
        return None
    return int(match.group(1)) * 100 + int((match.group(2) or "0").ljust(2, "0"))


def fee_of(amount, pol, category=None):
    """Taxa do site sobre uma contribuição: percentual + fixo, limitada pelo teto e nunca maior que o valor."""
    bps = pol["fee_bps"]
    cat = (pol.get("categories") or {}).get(category) if category else None
    if cat and cat.get("fee_bps") is not None:
        bps = cat["fee_bps"]
    if bps is None:
        return None
    fee = (amount * bps + 5000) // 10000 + (pol["fee_fixed_cents"] or 0)
    if pol.get("fee_cap_cents"):
        fee = min(fee, pol["fee_cap_cents"])
    return min(amount, fee)


def stripe_estimate(amount, pol, method="card"):
    """Tarifa estimada da Stripe (só para mostrar). None quando o Pix não tem estimativa definida."""
    if method == "pix":
        bps = pol["stripe_pix_bps"]
        return None if bps is None else (amount * bps + 5000) // 10000
    return (amount * pol["stripe_card_bps"] + 5000) // 10000 + pol["stripe_card_fixed_cents"]


def show(key, value):
    """Valor de uma regra em texto (lista de mudanças, histórico)."""
    kind = FIELD[key][2]
    unit = FIELD[key][6]
    if kind == "bool":
        return "ligado" if value else "desligado"
    if kind == "choice":
        return dict(CHOICES[key]).get(value, value)
    if kind in ("money", "money?"):
        return "vazio" if value is None else money(value)
    if kind in ("pct", "pct?"):
        return pct_text(value)
    if kind == "int":
        return f"{value}%" if unit.startswith("%") else f"{value} {unit}".strip()
    if kind == "presets":
        return ", ".join(money(v, short=True)[3:] for v in value) or "nenhum"
    if kind == "methods":
        return " e ".join(label for k, label in METHODS if k in value) or "nenhum"
    if kind == "text":
        lines = [x for x in (value or "").split("\n") if x.strip()]
        return f"{len(lines)} {'regra' if len(lines) == 1 else 'regras'}"
    return str(value)


def show_input(key, value):
    """Valor como vai no campo do formulário."""
    kind = FIELD[key][2]
    if kind in ("money", "money?"):
        return money_input(value)
    if kind in ("pct", "pct?"):
        return pct(value)
    if kind == "presets":
        return ", ".join(money(v, short=True)[3:] for v in value)
    if kind == "int":
        return str(value)
    return value


# ───────── formulário: leitura, validação e diferença
def read_form(form, base):
    """(rascunho, textos digitados, erros de digitação). O rascunho parte da política em vigor e troca o que veio no formulário."""
    draft = json.loads(json.dumps({k: v for k, v in base.items() if k in FIELD or k == "categories"}))
    raw, errors = {}, {}
    for key, label, kind, default, low, high, unit in FIELDS:
        if kind == "bool":
            draft[key] = bool(form.get(key))
            continue
        if kind == "methods":
            draft[key] = [k for k, _ in METHODS if k in form.getlist(key)]
            continue
        text = form.get(key, "")
        raw[key] = text
        if kind == "choice":
            if text not in dict(CHOICES[key]):
                errors[key] = "Escolha uma das opções."
            else:
                draft[key] = text
        elif kind in ("money", "money?", "pct", "pct?"):
            value = parse_money(text) if kind.startswith("money") else parse_pct(text)
            if value == "" and kind.endswith("?"):
                draft[key] = None
            elif value == "" or value is None:
                errors[key] = "Digite um valor em reais, como 5,00." if kind.startswith("money") else "Digite um percentual, como 2,5."
            elif value < low or value > high:
                errors[key] = (f"Use de {money(low)} a {money(high)}." if kind.startswith("money")
                               else f"Use de {pct(low)}% a {pct(high)}%.")
            else:
                draft[key] = value
        elif kind == "int":
            text = text.strip()
            if not re.fullmatch(r"\d{1,6}", text):
                errors[key] = "Digite um número inteiro."
            elif not low <= int(text) <= high:
                errors[key] = f"Use de {low} a {high}."
            else:
                draft[key] = int(text)
        elif kind == "presets":
            parts = [p for p in re.split(r"\s*;\s*|,\s+|\s+", text.strip()) if p]
            values = [parse_money(p) for p in parts]
            if not parts or any(v in (None, "") for v in values):
                errors[key] = "Digite os valores em reais separados por vírgula e espaço, como 20, 50, 100."
            else:
                draft[key] = sorted(set(values))
        elif kind == "text":
            lines = [" ".join(x.split()) for x in text.replace("\r", "").split("\n")]
            draft[key] = "\n".join(x[:200] for x in lines if x)[:2000]
    cats = {}
    for key, name, on, note, locked in CATEGORIES:
        current = base["categories"].get(key, {"on": on, "fee_bps": None})
        if locked:
            cats[key] = dict(current)
            continue
        text = form.get("catfee_" + key, "")
        raw["catfee_" + key] = text
        fee = parse_pct(text)
        if fee is None or (fee != "" and fee > FEE_BPS_MAX):
            errors["catfee_" + key] = f"Taxa de {name}: use de 0 a 30%, ou deixe vazio para a taxa padrão."
            fee = current.get("fee_bps")
        cats[key] = {"on": bool(form.get("cat_" + key)), "fee_bps": None if fee == "" else fee}
    draft["categories"] = cats
    return draft, raw, errors


def validate(draft, errors=None):
    """Regras que olham mais de um valor. Devolve {chave: mensagem}, juntando os erros de digitação."""
    errors = dict(errors or {})
    def bad(key, message):
        errors.setdefault(key, message)
    d = draft
    if d["enabled"] and d["fee_bps"] is None:
        bad("enabled", "Defina a taxa padrão antes de ligar a arrecadação.")
    low, high = d["gift_min_cents"], d["gift_max_cents"]
    if low >= high:
        bad("gift_max_cents", "A contribuição máxima precisa ser maior que a mínima.")
    if not low <= d["account_above_cents"] <= high:
        bad("account_above_cents", "Use um valor entre a contribuição mínima e a máxima.")
    if d["daily_per_person_cents"] < high:
        bad("daily_per_person_cents", "O total por dia não pode ser menor que a contribuição máxima.")
    if d["fee_cap_cents"] is not None and d["fee_cap_cents"] < d["fee_fixed_cents"]:
        bad("fee_cap_cents", "O teto não pode ser menor que o valor fixo da taxa.")
    # A taxa nunca pode levar a contribuição mínima inteira (regra do PR 75), nem junto com a tarifa estimada do cartão.
    for cat in [None] + [k for k, item in d["categories"].items() if item["on"] and item["fee_bps"] is not None]:
        fee = fee_of(low, d, cat)
        if fee is None:
            continue
        where = "fee_bps" if cat is None else "catfee_" + cat
        name = "" if cat is None else f" de {CATEGORY_NAMES[cat]}"
        if fee >= low:
            bad(where, f"Com esta taxa{name}, a contribuição mínima de {money(low)} ficaria inteira com o site. "
                       "Reduza a taxa ou aumente o mínimo.")
        elif fee + stripe_estimate(low, d) >= low:
            bad(where, f"Com esta taxa{name} e a tarifa estimada do cartão, a igreja não receberia nada de uma contribuição de "
                       f"{money(low)}. Reduza a taxa ou aumente o mínimo.")
    presets = d["presets"]
    if "presets" not in errors:
        if not 1 <= len(presets) <= PRESETS_MAX:
            bad("presets", f"Use de 1 a {PRESETS_MAX} valores.")
        elif any(not low <= v <= high for v in presets):
            bad("presets", f"Cada valor sugerido precisa ficar entre {money(low)} e {money(high)}.")
    if not d["methods"]:
        bad("methods", "Deixe pelo menos um meio de pagamento.")
    if d["goal_min_cents"] >= d["goal_max_cents"]:
        bad("goal_max_cents", "A meta máxima precisa ser maior que a mínima.")
    first = d["first_goal_max_cents"]
    if not d["goal_min_cents"] <= first <= d["goal_max_cents"]:
        bad("first_goal_max_cents", "A meta da primeira campanha precisa ficar entre a meta mínima e a máxima.")
    if d["cap_90d_cents"] < first:
        bad("cap_90d_cents", f"O teto de 90 dias ({money(d['cap_90d_cents'], short=True)}) ficou menor que a meta máxima da primeira "
                             f"campanha ({money(first, short=True)}). Aumente o teto ou reduza a meta.")
    if d["duration_min_days"] > d["duration_max_days"]:
        bad("duration_max_days", "A duração máxima precisa ser maior que a mínima.")
    if not [k for k, item in d["categories"].items() if item["on"]]:
        bad("categories", "Deixe pelo menos uma categoria ligada.")
    if not (d["prohibited"] or "").strip():
        bad("prohibited", "Escreva pelo menos uma regra. Ela entra no termo e nos motivos de denúncia.")
    return errors


def changes(old, new):
    """Lista do que mudou, em texto: [(chave, rótulo, antes, depois)]."""
    out = []
    for key, label, *_ in FIELDS:
        if old.get(key) != new.get(key):
            out.append((key, label, show(key, old.get(key)), show(key, new.get(key))))
    for key, name, *_ in CATEGORIES:
        a, b = old["categories"].get(key, {}), new["categories"].get(key, {})
        if bool(a.get("on")) != bool(b.get("on")):
            out.append(("cat_" + key, f"Categoria {name}", "ligada" if a.get("on") else "desligada", "ligada" if b.get("on") else "desligada"))
        if a.get("fee_bps") != b.get("fee_bps"):
            text = lambda v: "taxa padrão" if v is None else pct_text(v)
            out.append(("catfee_" + key, f"Taxa de {name}", text(a.get("fee_bps")), text(b.get("fee_bps"))))
    return out


def body_of(pol):
    return {k: pol[k] for k in list(FIELD) + ["categories"]}


def save_version(db, user, draft, note, base=None):
    """Grava uma versão nova (dentro de uma transação). Devolve o número, ou None se outra gravação entrou depois de `base`.

    A conferência e a gravação são um só comando: duas abas salvando juntas não passam as duas pela mesma versão base."""
    body = json.dumps(body_of(draft), ensure_ascii=False, sort_keys=True)
    by, now = (user["id"] if user else None), _now()
    if base is None:
        cur = db.execute("INSERT INTO fund_policy_versions(body_json,created_by,created,note) VALUES(?,?,?,?)", (body, by, now, note))
    else:
        cur = db.execute("""INSERT INTO fund_policy_versions(body_json,created_by,created,note)
                            SELECT ?,?,?,? WHERE (SELECT COALESCE(MAX(id),0) FROM fund_policy_versions)=?""", (body, by, now, note, base))
        if not cur.rowcount:
            return None
    audit(db, user, "politica_versao", {"version": cur.lastrowid, "note": note})
    _forget()
    return cur.lastrowid


# ───────── prévia
def preview_rows(draft, current):
    """Contribuições de exemplo no cartão: taxa, tarifa estimada, quanto chega à igreja, e quanto chegava na versão em vigor."""
    low = draft["gift_min_cents"]
    amounts = sorted({low, *(a for a in PREVIEW_AMOUNTS if low < a <= draft["gift_max_cents"])})
    rows = []
    for amount in amounts:
        fee = fee_of(amount, draft)
        cost = stripe_estimate(amount, draft)
        net = None if fee is None else max(0, amount - fee - cost)
        old_fee = fee_of(amount, current)
        old_net = None if old_fee is None else max(0, amount - old_fee - stripe_estimate(amount, current))
        rows.append({"amount": amount, "fee": fee, "cost": cost, "net": net, "was": old_net if old_net != net else None})
    return rows


def simulate(draft, current, amount, method, category):
    fee = fee_of(amount, draft, category)
    cost = stripe_estimate(amount, draft, method)
    out = {"amount": amount, "method": method, "category": category, "fee": fee, "cost": cost,
           "fee_bps": (draft["categories"].get(category) or {}).get("fee_bps") if category else None}
    if out["fee_bps"] is None:
        out["fee_bps"] = draft["fee_bps"]
    out["net"] = None if fee is None else max(0, amount - fee - (cost or 0))
    old_fee = fee_of(amount, current, category)
    old_cost = stripe_estimate(amount, current, method)
    out["old_net"] = None if old_fee is None else max(0, amount - old_fee - (old_cost or 0))
    return out


# ───────── tela
def _row_keys(row):
    if row.get("categories"):
        return ["categories"] + [p + key for key, *_ in CATEGORIES for p in ("cat_", "catfee_")]
    return list(row.get("keys") or ())


def row_id(row):
    return "r-" + _row_keys(row)[0]


def row_states(diff, errors):
    """Por linha da tela: o que mudou ("Alterado: era ...") e o primeiro erro. É o que a tela marca, com ou sem script."""
    old = {key: (label, before) for key, label, before, _ in diff}
    out = {}
    for group in GROUPS:
        for row in group["rows"]:
            keys = _row_keys(row)
            if not keys:
                continue
            hit = [k for k in keys if k in old]
            if not hit:
                was = ""
            elif len(keys) == 1:
                was = f"Alterado: era {old[hit[0]][1]}"
            else:
                was = "Alterado: " + "; ".join(f"{old[k][0].lower() if k.startswith('cat') else old[k][0]} era {old[k][1]}" for k in hit)
            err = next((errors[k] for k in keys if k in errors), "")
            out[row_id(row)] = {"was": was, "err": err, "bad": [k for k in keys if k in errors]}
    return out


def when(stamp):
    if not stamp:
        return ""
    moment = datetime.fromtimestamp(stamp, BRT)
    return moment.strftime("%d/%m/%Y às %H:%M")


def _people(db, ids):
    ids = [i for i in set(ids) if i]
    if not ids:
        return {}
    marks = ",".join("?" * len(ids))
    return {r["id"]: r["name"] for r in db.execute(
        f"""SELECT u.id, COALESCE(NULLIF(p.display_name,''), u.name) AS name FROM users u
            LEFT JOIN user_profiles p ON p.user_id=u.id WHERE u.id IN ({marks})""", ids)}


def history(db, limit=30):
    rows = db.execute("SELECT * FROM fund_policy_versions ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
    names = _people(db, [r["created_by"] for r in rows])
    return [dict(id=r["id"], note=r["note"], created=r["created"], by=r["created_by"], by_name=names.get(r["created_by"], "conta apagada"))
            for r in rows]


def compare(db, n):
    """Mudanças da versão n em relação à anterior. None se a versão não existe."""
    new = policy_version(db, n)
    if new is None:
        return None
    old = policy_version(db, n - 1) or dict(defaults(), version=0)
    return {"version": n, "previous": n - 1, "changes": changes(old, new), "note": new["note"], "created": new["created"]}


SIM_DEFAULT = {"amount": 10000, "method": "card", "category": "obra"}


def _sim_args(form):
    amount = parse_money(form.get("sim_amount", "")) if form else ""
    method = form.get("sim_method") if form else None
    category = form.get("sim_category") if form else None
    return (amount if isinstance(amount, int) and 0 < amount <= 100_000_000 else SIM_DEFAULT["amount"],
            method if method in ("card", "pix") else SIM_DEFAULT["method"],
            category if category in CATEGORY_NAMES else SIM_DEFAULT["category"])


def _context(db, current, draft=None, raw=None, errors=None, form=None, note="", compare_n=None, stop_form=False, stop_errors=None):
    draft = draft or current
    errors = errors or {}
    diff = changes(current, draft)
    changed = {c[0]: c[2] for c in diff}
    user = current_user()
    stop = stopped(db)
    if stop:
        stop = dict(stop, when=when(stop.get("at")), by_name="você" if user and stop.get("by") == user["id"]
                    else _people(db, [stop.get("by")]).get(stop.get("by"), "conta apagada"))
    hist = history(db)
    for h in hist:
        h["by_label"] = "você" if user and h["by"] == user["id"] else h["by_name"]
        h["when"] = when(h["created"])
    cmp = compare(db, compare_n) if compare_n else None
    states = row_states(diff, errors)
    bad_rows = [{"row": row_id(r), "name": r["name"]} for grp in GROUPS for r in grp["rows"] if _row_keys(r) and states[row_id(r)]["err"]]
    return dict(rows=states, bad_rows=bad_rows, row_id=row_id, pol=current, draft=draft, raw=raw or {}, errors=errors, diff=diff, changed=changed, groups=GROUPS, fields=FIELD,
                choices=CHOICES, methods=METHODS, categories=CATEGORIES, money=money, pct=pct, pct_text=pct_text, show=show,
                show_input=show_input, preview=preview_rows(draft, current), sim=simulate(draft, current, *_sim_args(form)),
                history=hist, cmp=cmp, stop=stop, stop_form=stop_form, stop_errors=stop_errors or {}, stop_word=STOP_WORD,
                open_now=is_open(db, current), when=when, note=note, next_version=current["version"] + 1,
                current_by=("você" if user and current["created_by"] == user["id"] else _people(db, [current["created_by"]]).get(current["created_by"], "conta apagada")),
                subnav=subnav("politicas"), terms_now=_terms_now(db))


def _terms_now(db):
    import fund_sign
    return fund_sign.terms_now(db)


def subnav(active):
    """Submenu da arrecadação no /ademir. Só entra o que já existe; as etapas seguintes acrescentam as telas delas.
    Igrejas mostra quantos pedidos esperam análise; Fila, quantas campanhas."""
    from flask import current_app
    items = [("politicas", "Políticas", "fundraising.admin_policies"), ("termos", "Termos", "fund_sign.admin_terms"),
             ("igrejas", "Igrejas", "fund_connect.admin_churches"), ("fila", "Fila", "fund_states.admin_queue"),
             ("denuncias", "Denúncias", "fund_moderation.admin_page"), ("reembolsos", "Reembolsos", "fund_refunds.admin_refunds"), ("contas", "Contas", "fund_proofs.admin_page"),
             ("repasses", "Repasses", "fund_recon.admin_page"), ("assinaturas", "Assinaturas", "fund_sign.admin_signatures")]
    out = [dict(key=k, label=label, url=url_for(endpoint), current=k == active, n=0)
           for k, label, endpoint in items if endpoint in current_app.view_functions]
    for item in out:
        if item["key"] == "igrejas":
            import fund_connect
            item["n"] = fund_connect.pending_count(get_db())
        elif item["key"] == "fila":
            import fund_states
            item["n"] = fund_states.queue_count(get_db())
        elif item["key"] == "denuncias":
            import fund_moderation
            item["n"] = fund_moderation.open_count(get_db())
        elif item["key"] == "reembolsos":
            import fund_refunds
            item["n"] = fund_refunds.late_count(get_db())
        elif item["key"] == "contas":
            import fund_proofs
            item["n"] = fund_proofs.late_count(get_db())
        elif item["key"] == "repasses":
            import fund_recon
            item["n"] = fund_recon.issue_count(get_db()) + fund_recon.failed_count(get_db())
    return out


@bp.get("/ademir/arrecadacao")
@admin_required
def admin_home():
    """A visão geral chega com as campanhas; por enquanto a arrecadação abre nas políticas."""
    return redirect(url_for("fundraising.admin_policies"))


@bp.route("/ademir/arrecadacao/politicas", methods=["GET", "POST"])
@admin_required
def admin_policies():
    db = get_db()
    current = policy(db)
    if request.method == "GET":
        n = request.args.get("comparar", type=int)
        return render_template("admin_fund_policies.html", **_context(db, current, compare_n=n, stop_form=request.args.get("parar") == "1"))
    action = request.form.get("acao", "")
    user = current_user()
    if action in ("previa", "salvar"):
        draft, raw, typed = read_form(request.form, current)
        errors = validate(draft, typed)
        note = " ".join((request.form.get("note") or "").split())[:NOTE_MAX]
        if action == "salvar" and not errors:
            base = request.form.get("base", type=int)
            if base is not None and base != current["version"]:
                errors["_base"] = (f"Outra gravação entrou enquanto você editava (agora a versão em vigor é a {current['version']}). "
                                   "Confira as mudanças de novo antes de salvar.")
            elif not changes(current, draft):
                errors["_note"] = "Nada mudou em relação à versão em vigor."
            elif len(note) < NOTE_MIN:
                errors["_note"] = "Escreva o que mudou e por quê. Vai para o histórico."
            else:
                with db:
                    number = save_version(db, user, draft, note, base=current["version"] if base is None else base)
                if number is None:
                    _forget()
                    current = policy(db)
                    errors["_base"] = (f"Outra gravação entrou enquanto você editava (agora a versão em vigor é a {current['version']}). "
                                       "Confira as mudanças de novo antes de salvar.")
                    ctx = _context(db, current, draft, raw, errors, request.form, note)
                    return render_template("admin_fund_policies.html", **ctx), 422
                flash(f"Versão {number} salva. Vale para as campanhas enviadas para assinatura daqui em diante.")
                return redirect(url_for("fundraising.admin_policies"), code=303)
        ctx = _context(db, current, draft, raw, errors, request.form, note)
        if request.form.get("formato") == "json":
            return jsonify(_live(ctx))
        status = 422 if action == "salvar" else 200
        return render_template("admin_fund_policies.html", **ctx), status
    if action == "parar":
        reason = " ".join((request.form.get("reason") or "").split())[:500]
        problems = {}
        if len(reason) < STOP_REASON_MIN:
            problems["reason"] = "Escreva o motivo com pelo menos 10 letras. As igrejas leem."
        if (request.form.get("confirm") or "").strip().upper() != STOP_WORD:
            problems["confirm"] = f"Digite {STOP_WORD} para confirmar."
        if problems:
            ctx = _context(db, current, stop_form=True, stop_errors=problems)
            ctx["stop_reason"] = reason
            return render_template("admin_fund_policies.html", **ctx), 422
        with db:
            if stopped(db) is None:
                _set(db, "stop", json.dumps({"at": _now(), "by": user["id"], "reason": reason}, ensure_ascii=False))
                audit(db, user, "parar_tudo", {"reason": reason})
        import fund_give                      # as sessões de pagamento abertas expiram na Stripe na hora
        fund_give.expire_open(db)
        flash("Contribuições suspensas em todo o site.")
        return redirect(url_for("fundraising.admin_policies") + "#s-parar", code=303)
    if action == "retomar":
        with db:
            was = stopped(db)
            if was is not None:
                db.execute("DELETE FROM fund_settings WHERE key='stop'")
                audit(db, user, "retomar", {"stopped_at": was.get("at")})
        flash("Contribuições retomadas.")
        return redirect(url_for("fundraising.admin_policies") + "#s-parar", code=303)
    abort(400)


def _live(ctx):
    """O que o script da tela troca sem recarregar: marcas, erros, lista de mudanças, prévia e simulação."""
    preview = render_template("_fund_policy_preview.html", **ctx)
    sim = render_template("_fund_policy_sim.html", **ctx)
    errors = {k: v for k, v in ctx["errors"].items()}
    return {"rows": ctx["rows"], "errors": errors, "bad_rows": ctx["bad_rows"],
            "changes": [{"text": f"{label}: {a} → {b}", "bad": key in errors} for key, label, a, b in ctx["diff"]],
            "preview": preview, "sim": sim, "can_save": not errors and bool(ctx["diff"])}
