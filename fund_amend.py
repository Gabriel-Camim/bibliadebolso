"""Arrecadação, etapa 17: mudar a campanha depois das assinaturas (seções 4.2 e 9.7 da proposta).

O que existe nesta etapa
  - Duas espécies de mudança, depois que a campanha foi assinada (agendada, aberta ou pausada):
      livre: título, resumo, fotos, história, local no mapa e orações e comentários mudam na hora pelo próprio assistente
        (etapas 2, 3, 4 e 6) e ficam no histórico (fund_changes, só inclusão). A categoria fica como foi assinada (a taxa
        congelada depende dela). Uma mudança livre que quebra uma regra (título curto, história abaixo do mínimo, capa sem
        descrição, frase proibida) não é gravada: a campanha está no ar. Foto nova da galeria sem descrição fica fora da
        página até ser descrita.
      aditivo: meta, reserva, itens do plano, sobra, falta, prazo final e o que acontece ao bater a meta só mudam por
        aditivo (fund_amendments): rascunho com motivo, comparação lado a lado com a revisão em vigor, nova revisão do
        termo (fund_revisions, kind 'aditivo', na mesma versão do termo, política e taxa congeladas da campanha), as duas
        assinaturas de novo (fund_sign, kind 'aditivo') e a análise do site quando a política congelada pede. Enquanto
        isso, a campanha continua com a revisão anterior: nada da campanha muda até o aditivo entrar em vigor.
  - Regras do aditivo: a meta não fica abaixo do que já entrou; item com comprovante não sai do plano (pode mudar de nome e
    de valor, sem ficar abaixo do comprovado); a soma dos itens e da reserva bate com a meta; meta e reserva dentro da
    política congelada; o prazo não fica antes de hoje nem passa da duração máxima, contada da abertura; sobra e falta
    declaradas. Um aditivo aberto por campanha. Encerrar, retirar ou suspender a campanha tira o aditivo em andamento.
  - Em vigor: a campanha passa à revisão do aditivo (o termo, o prazo das contas e o resumo saem dela), os itens mantêm o
    número (os comprovantes continuam ligados), o histórico ganha a comparação, quem contribuiu com conta recebe
    campanha_aditivo no sino com o link para "o que mudou", e por e-mail (o e-mail do recibo, uma vez por endereço); o
    dono da página recebe e-mail (mudança sensível, seção 4.4).
  - O que mudou: /campanhas/<id>-<slug>/mudancas, público como a página da campanha: os aditivos em vigor (motivo, quem
    assinou, a comparação) e as mudanças livres, da mais nova para a mais antiga.
  - Os estados do aditivo estão numa tabela própria (AMEND_TRANSITIONS); apply() é a única porta, com a troca condicionada
    ao estado lido, como em fund_states.

Valores em centavos; datas de calendário AAAA-MM-DD (Brasília); instantes em segundos UTC.
"""
import json
import time
from collections import namedtuple
from datetime import date, datetime, timedelta

from flask import Blueprint, abort, current_app, flash, redirect, render_template, request, session, url_for

import fund_campaigns as fcamp
import fund_connect
import fund_sign
import fundraising
import staff
from accounts import _is_owner, admin_required, current_user, login_required
from core import client_ip, get_db

bp = Blueprint("fund_amend", __name__)

EDIT_STATES = ("agendada", "aberta", "pausada")       # depois das assinaturas: mudança livre e aditivo
FREE_STEPS = (2, 3, 4, 6)
FREE_COLUMNS = {2: ("title", "summary"), 3: ("has_minors", "minors_ok"), 4: ("story",),
                6: ("place_mode", "place_label", "lat", "lng", "place_approx", "talk_on", "comments_review")}
TERM_FIELDS = ("goal_cents", "reserve_cents", "surplus_plan", "shortfall_mode", "shortfall_plan", "ends_on", "on_goal")
REASON_MIN, REASON_MAX = 10, 400

STATES = {
    "rascunho": ("Rascunho do aditivo", "A equipe está preparando o aditivo. A campanha continua como está."),
    "aguarda_responsavel": ("Aguardando a assinatura do responsável", "O responsável pela página precisa assinar o aditivo."),
    "aguarda_tesouraria": ("Aguardando a confirmação da tesouraria", "Alguém da tesouraria precisa confirmar o aditivo."),
    "em_analise": ("Em análise", "A Bíblia de Bolso está analisando o aditivo."),
    "vigente": ("Em vigor", "O aditivo foi assinado e vale para a campanha."),
    "desistido": ("Desistido", "A equipe desistiu do aditivo. Nada mudou na campanha."),
    "devolvido": ("Devolvido", "A Bíblia de Bolso devolveu o aditivo. Nada mudou na campanha."),
    "invalidado": ("Sem efeito", "O aditivo deixou de valer antes das assinaturas. Nada mudou na campanha."),
}
SIGNING = ("aguarda_responsavel", "aguarda_tesouraria")
OPEN = ("rascunho",) + SIGNING + ("em_analise",)

# A tabela dos aditivos. who como em fund_states (equipe, responsavel, tesouraria, assina, dono_site, sistema). to "*": depende
# do que o aditivo congelou (segunda assinatura e análise).
AT = namedtuple("AT", "action sources to who label")
AMEND_TRANSITIONS = (
    AT("enviar", ("rascunho",), "aguarda_responsavel", ("equipe",), "Enviar o aditivo para assinatura"),
    AT("assinar_responsavel", ("aguarda_responsavel",), "*", ("responsavel",), "Assinar o aditivo como responsável"),
    AT("assinar_tesouraria", ("aguarda_tesouraria",), "*", ("tesouraria",), "Confirmar o aditivo como tesouraria"),
    AT("voltar_rascunho", SIGNING, "rascunho", ("equipe", "assina"), "Voltar o aditivo ao rascunho"),
    AT("aprovar", ("em_analise",), "vigente", ("dono_site",), "Aprovar o aditivo"),
    AT("devolver", ("em_analise",), "devolvido", ("dono_site",), "Devolver o aditivo para ajuste"),
    AT("desistir", ("rascunho",) + SIGNING, "desistido", ("equipe",), "Desistir do aditivo"),
    AT("invalidar", OPEN, "invalidado", ("sistema",), "Deixa de valer (a campanha encerrou ou saiu do ar)"),
)
BY_ACTION = {t.action: t for t in AMEND_TRANSITIONS}

staff.LOG_TEXT.update({"arrecadacao_aditivo": "propôs um aditivo a uma campanha", "arrecadacao_aditivo_assinou": "assinou um aditivo de campanha",
                       "arrecadacao_mudanca": "mudou o texto ou as fotos de uma campanha no ar"})


class Refused(Exception):
    """O passo do aditivo não vale agora. code: estado, quem, condicao, corrida."""

    def __init__(self, code, text, errors=None):
        super().__init__(text)
        self.code = code
        self.text = text
        self.errors = errors or {}


class LiveRefused(Exception):
    """Mudança livre que quebra uma regra: nada é gravado (a campanha está no ar)."""

    def __init__(self, errors):
        super().__init__("mudança recusada")
        self.errors = errors


def init(db):
    db.executescript("""
        -- Um aditivo por linha. proposal_json: o plano proposto (meta, reserva, itens com o número do item que continua,
        -- sobra, falta, fim e o que acontece ao bater a meta). revision: a revisão do termo congelada no envio. seq: o
        -- número público ("Aditivo 1"), dado quando entra em vigor.
        CREATE TABLE IF NOT EXISTS fund_amendments (
            id INTEGER PRIMARY KEY AUTOINCREMENT, campaign_id INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'rascunho' CHECK(status IN ('rascunho','aguarda_responsavel','aguarda_tesouraria',
                                                                     'em_analise','vigente','desistido','devolvido','invalidado')),
            base_revision INTEGER NOT NULL, revision INTEGER, seq INTEGER, proposal_json TEXT NOT NULL, reason TEXT NOT NULL DEFAULT '',
            edit_rev INTEGER NOT NULL DEFAULT 1, created_by INTEGER, created INTEGER NOT NULL, updated_by INTEGER, updated INTEGER NOT NULL,
            sent_by INTEGER, sent_at INTEGER, status_at INTEGER, closed_by INTEGER, close_reason TEXT NOT NULL DEFAULT '', in_force_at INTEGER
        );
        CREATE INDEX IF NOT EXISTS fund_amendments_campaign ON fund_amendments(campaign_id, id);
        CREATE UNIQUE INDEX IF NOT EXISTS fund_amendments_one_open ON fund_amendments(campaign_id)
            WHERE status IN ('rascunho','aguarda_responsavel','aguarda_tesouraria','em_analise');
        CREATE INDEX IF NOT EXISTS fund_amendments_status ON fund_amendments(status);
        -- O histórico de mudanças depois das assinaturas: só inclusão. lines_json: [{campo, antes, depois}] (livre) ou a
        -- comparação do aditivo.
        CREATE TABLE IF NOT EXISTS fund_changes (
            id INTEGER PRIMARY KEY AUTOINCREMENT, campaign_id INTEGER NOT NULL, kind TEXT NOT NULL CHECK(kind IN ('livre','aditivo')),
            step INTEGER, amendment_id INTEGER, lines_json TEXT NOT NULL, user_id INTEGER, created INTEGER NOT NULL
        );
        CREATE INDEX IF NOT EXISTS fund_changes_campaign ON fund_changes(campaign_id, id);
        CREATE TRIGGER IF NOT EXISTS fund_changes_no_update BEFORE UPDATE ON fund_changes
        BEGIN SELECT RAISE(ABORT, 'historico de mudancas nao muda'); END;
        CREATE TRIGGER IF NOT EXISTS fund_changes_no_delete BEFORE DELETE ON fund_changes
        BEGIN SELECT RAISE(ABORT, 'historico de mudancas nao pode ser apagado'); END;
    """)
    have = {r[1] for r in db.execute("PRAGMA table_info(fund_revisions)")}
    if "kind" not in have:          # 'campanha' (o envio) ou 'aditivo'
        db.execute("ALTER TABLE fund_revisions ADD COLUMN kind TEXT NOT NULL DEFAULT 'campanha'")


def _now():
    return int(time.time())


def money(cents, short=True):
    return fundraising.money(cents, short) if cents is not None else "—"


def label(status):
    return STATES.get(status, (status, ""))[0]


def _lower(text):
    text = (text or "").strip().rstrip(".")
    return text[:1].lower() + text[1:]


def _date(iso):
    d = fcamp.parse_date(iso or "")
    return d if isinstance(d, date) else None


def frozen_policy(db, camp):
    """A política que a campanha guardou no envio (os limites do aditivo não mudam com a política nova)."""
    return (fundraising.policy_version(db, camp["policy_version_id"]) if camp.get("policy_version_id") else None) or fundraising.policy(db)


# ───────── leitura
def _row(r):
    if r is None:
        return None
    out = dict(r)
    out["proposal"] = json.loads(r["proposal_json"])
    return out


def amendment(db, aid):
    return _row(db.execute("SELECT * FROM fund_amendments WHERE id=?", (aid,)).fetchone())


def open_amendment(db, cid):
    return _row(db.execute(f"SELECT * FROM fund_amendments WHERE campaign_id=? AND status IN ({','.join('?' * len(OPEN))})",
                           (cid, *OPEN)).fetchone())


def history(db, cid):
    """O histórico público, do mais novo para o mais antigo: [{kind, created, lines, amend, seq, who}]."""
    out = []
    for r in db.execute("""SELECT h.*, a.seq, a.reason, a.revision, COALESCE(NULLIF(pr.display_name,''), u.name) AS who
                           FROM fund_changes h LEFT JOIN fund_amendments a ON a.id=h.amendment_id
                           LEFT JOIN users u ON u.id=h.user_id LEFT JOIN user_profiles pr ON pr.user_id=h.user_id
                           WHERE h.campaign_id=? ORDER BY h.id DESC""", (cid,)):
        out.append(dict(r, lines=json.loads(r["lines_json"])))
    return out


def counts(db, cid):
    """{livre, aditivo}: quantas mudanças o histórico tem (para a página da campanha)."""
    out = {"livre": 0, "aditivo": 0}
    for r in db.execute("SELECT kind, count(*) AS n FROM fund_changes WHERE campaign_id=? GROUP BY kind", (cid,)):
        out[r["kind"]] = r["n"]
    return out


# ───────── o plano (o que só muda por aditivo)
def current_plan(db, camp, items=None):
    items = fcamp.plan_items(db, camp["id"]) if items is None else items
    return {"goal_cents": camp["goal_cents"], "reserve_cents": camp["reserve_cents"] or 0, "surplus_plan": camp["surplus_plan"],
            "shortfall_mode": camp["shortfall_mode"], "shortfall_plan": camp["shortfall_plan"], "ends_on": camp["ends_on"],
            "on_goal": camp["on_goal"],
            "items": [{"id": i["id"], "label": i["label"], "detail": i["detail"], "planned_cents": i["planned_cents"]} for i in items]}


def proven_by_item(db, cid):
    """{item: {'cents': comprovado (notas e recibos), 'rows': comprovantes, fotos da obra também}} dos comprovantes publicados."""
    out = {}
    for r in db.execute("""SELECT plan_item_id, kind, amount_cents FROM fund_expenses WHERE campaign_id=? AND status='publicado'
                           AND bucket='item' AND plan_item_id IS NOT NULL""", (cid,)):
        line = out.setdefault(r["plan_item_id"], {"cents": 0, "rows": 0})
        line["rows"] += 1
        if r["kind"] != "foto":
            line["cents"] += r["amount_cents"]
    return out


def raised(db, camp):
    import fund_give
    return fund_give.totals(db, camp["id"])["cents"]


def read_form(form, base):
    """O formulário do aditivo: (proposta, motivo, erros de digitação, itens como a tela mostra)."""
    errors = {}
    goal_raw = (form.get("goal") or "").strip()
    goal = fundraising.parse_money(goal_raw)
    if goal is None:
        errors["goal"] = "Escreva a meta só com números, como 42.000,00."
    reserve_raw = (form.get("reserve") or "").strip()
    reserve = fundraising.parse_money(reserve_raw)
    if reserve is None:
        errors["reserve"] = "Escreva a reserva só com números, como 1.000,00."
    items, item_errors = fcamp.read_items(form)
    errors.update(item_errors)
    known = {str(i["id"]) for i in base["items"]}
    mode = form.get("shortfall_mode") if form.get("shortfall_mode") in ("ordem", "outro") else "ordem"
    ends = fcamp.parse_date(form.get("ends_on"))
    if ends is None:
        errors["ends_on"] = "Escreva a data como 10/01/2027."
    values = {"goal_cents": goal if isinstance(goal, int) else None, "reserve_cents": reserve if isinstance(reserve, int) else 0,
              "_goal_raw": goal_raw[:20], "_reserve_raw": reserve_raw[:20], "_ends_raw": (form.get("ends_on") or "")[:12]}
    action = form.get("acao", "")
    if action.split(":")[0] in ("add", "up", "down", "rm", "fixgoal", "fixitem"):
        msg = fcamp.apply_item_action(action, items, values)
        if msg:
            errors["items"] = msg
    prop = {"goal_cents": values["goal_cents"], "reserve_cents": values["reserve_cents"],
            "surplus_plan": fcamp.one_line(form.get("surplus_plan"), fcamp.PLAN_TEXT_MAX), "shortfall_mode": mode,
            "shortfall_plan": fcamp.one_line(form.get("shortfall_plan"), fcamp.PLAN_TEXT_MAX) if mode == "outro" else "",
            "ends_on": ends.isoformat() if isinstance(ends, date) else base["ends_on"],
            "on_goal": "encerrar" if form.get("on_goal") == "encerrar" else "continuar",
            "items": [{"id": int(i["id"]) if str(i.get("id") or "") in known else None, "label": i["label"], "detail": i["detail"],
                       "planned_cents": i["planned_cents"]} for i in items]}
    if _repeated(prop["items"]):
        errors["items"] = REPEATED_ITEM
    values["_raw"] = [i.get("value", "") for i in items]          # o valor como foi digitado, na ordem da tela
    reason = " ".join((form.get("reason") or "").split())[:REASON_MAX]
    return prop, reason, errors, values


REPEATED_ITEM = "O mesmo item do plano aparece mais de uma vez. Deixe uma linha só para ele."


def _repeated(items):
    """Um item do plano em vigor em mais de uma linha da proposta (o formulário foi mexido): a meta somaria duas vezes."""
    ids = [it["id"] for it in items if it["id"]]
    return len(ids) != len(set(ids))


def max_end(db, camp, pol):
    """O último dia que o aditivo pode marcar: a duração máxima da política, contada da abertura (ou de hoje)."""
    start = None
    if camp.get("published_at"):
        start = datetime.fromtimestamp(camp["published_at"], fundraising.BRT).date()
    elif camp.get("opens_at"):
        start = datetime.fromtimestamp(camp["opens_at"], fundraising.BRT).date()
    return (start or fcamp.today()) + timedelta(days=pol["duration_max_days"])


def problems(db, camp, prop, reason, base=None, got=None, today=None, need_reason=True):
    """Os erros de regra do aditivo: {campo: frase}. Valem para gravar, enviar, assinar e entrar em vigor."""
    pol = frozen_policy(db, camp)
    base = base or current_plan(db, camp)
    got = raised(db, camp) if got is None else got
    today = today or fcamp.today()
    rules = fcamp.prohibited_rules(pol)
    out = {}

    def bad(key, text):
        out.setdefault(key, text)

    def scan(key, text):
        found = fcamp.prohibited(text, rules)
        if found:
            bad(key, fcamp.prohibited_message(found))

    items = prop["items"]
    proven = proven_by_item(db, camp["id"])
    if not items:
        bad("items", "Liste pelo menos um item: o que será comprado ou pago.")
    if len(items) > fcamp.ITEMS_MAX:
        bad("items", f"O plano pode ter até {fcamp.ITEMS_MAX} itens.")
    if _repeated(items):
        bad("items", REPEATED_ITEM)
    for n, it in enumerate(items, start=1):
        key = f"i{n}"
        if len(it["label"] or "") < fcamp.LABEL_MIN:
            bad(key + "_label", f"Diga o que é o item {n}.")
        if it["planned_cents"] is None:
            bad(key + "_value", f"Diga o valor do item {n}.")
        elif it["planned_cents"] < fcamp.ITEM_MIN_CENTS:
            bad(key + "_value", f"Cada item precisa ser de pelo menos {money(fcamp.ITEM_MIN_CENTS)}.")
        elif it["id"] in proven and it["planned_cents"] < proven[it["id"]]["cents"]:
            bad(key + "_value", f"Este item já tem {money(proven[it['id']]['cents'])} comprovados. O valor não pode ficar abaixo disso.")
        scan(key + "_label", it["label"])
        scan(key + "_detail", it["detail"])
    kept = {it["id"] for it in items if it["id"]}
    for it in base["items"]:
        if it["id"] not in kept and it["id"] in proven:
            bad("items", f"O item “{it['label']}” já tem comprovantes e não pode sair do plano. Você pode mudar o nome dele.")
    total = sum(i["planned_cents"] or 0 for i in items)
    reserve = prop["reserve_cents"] or 0
    if reserve > total * pol["reserve_max_pct"] // 100:
        bad("reserve", f"A reserva pode ser de até {pol['reserve_max_pct']}% da soma dos itens: {money(total * pol['reserve_max_pct'] // 100, False)}.")
    goal = prop["goal_cents"]
    cap, _ = fcamp.goal_limit(db, camp, pol)
    if goal is None:
        bad("goal", "Diga a meta da campanha.")
    elif goal < got:
        bad("goal", f"A meta não pode ficar abaixo do que já entrou na campanha: {money(got, False)}.")
    elif goal < pol["goal_min_cents"]:
        bad("goal", f"A meta precisa ser de pelo menos {money(pol['goal_min_cents'])}.")
    elif goal > cap and goal != base["goal_cents"]:
        bad("goal", f"Pela política da campanha, a meta pode ir até {money(cap)}.")
    if items and goal is not None and goal != total + reserve:
        diff = goal - total - reserve
        bad("sum", f"Faltam {money(diff, False)} para o plano bater com a meta." if diff > 0 else
            f"O plano passa da meta em {money(-diff, False)}. A soma dos itens e da reserva precisa ser igual à meta.")
    if len(prop["surplus_plan"] or "") < fcamp.PLAN_TEXT_MIN:
        bad("surplus", "Diga para onde vai o dinheiro que sobrar.")
    scan("surplus", prop["surplus_plan"])
    if prop["shortfall_mode"] == "outro":
        if len(prop["shortfall_plan"] or "") < fcamp.PLAN_TEXT_MIN:
            bad("shortfall", "Escreva para onde vai o valor se a meta não for alcançada.")
        scan("shortfall", prop["shortfall_plan"])
    end = _date(prop["ends_on"])
    last = max_end(db, camp, pol)
    if end is None:
        bad("ends_on", "Escolha o dia em que a campanha termina.")
    elif end != _date(base["ends_on"]) and end < today:
        bad("ends_on", "O fim não pode ser antes de hoje.")
    elif end > last:
        bad("ends_on", f"A campanha pode durar até {pol['duration_max_days']} dias desde a abertura: termine até {last:%d/%m/%Y}.")
    if not compare(base, prop)["changed"]:
        bad("_", "Nada mudou em relação ao plano em vigor. Mude a meta, os itens, a sobra, a falta ou o prazo.")
    if need_reason and len(reason or "") < REASON_MIN:
        bad("reason", f"Explique o motivo com pelo menos {REASON_MIN} letras. Ele aparece no histórico da campanha e no aviso a quem contribuiu.")
    return out


# ───────── a comparação lado a lado
def _shortfall_text(plan):
    if plan["shortfall_mode"] == "outro" and plan["shortfall_plan"]:
        return plan["shortfall_plan"].rstrip(".")
    return "Os itens, na ordem do plano"


def _end_text(iso):
    d = _date(iso)
    return f"{d:%d/%m/%Y}" if d else "—"


ON_GOAL = {"continuar": "Continuar até o prazo", "encerrar": "Encerrar na hora"}


def compare(before, after):
    """A comparação do plano em vigor com o proposto: {rows, items, changed, lines}. rows: [{label, before, after, changed}];
    items: [{n, before, after, change}] (change: igual, nome, valor, detalhe, novo, tirado); lines: as frases do que mudou."""
    rows = []

    def row(name, a, b):
        rows.append({"label": name, "before": a, "after": b, "changed": a != b})

    row("Meta", money(before["goal_cents"]), money(after["goal_cents"]))
    if before["reserve_cents"] or after["reserve_cents"]:
        row("Reserva para imprevistos", money(before["reserve_cents"] or 0), money(after["reserve_cents"] or 0))
    row("Se sobrar dinheiro", (before["surplus_plan"] or "—").rstrip("."), (after["surplus_plan"] or "—").rstrip("."))
    row("Se não alcançar a meta", _shortfall_text(before), _shortfall_text(after))
    row("Termina em", _end_text(before["ends_on"]), _end_text(after["ends_on"]))
    row("Quando bater a meta", ON_GOAL.get(before["on_goal"], before["on_goal"]), ON_GOAL.get(after["on_goal"], after["on_goal"]))
    old = {i["id"]: (n, i) for n, i in enumerate(before["items"], start=1)}
    items, lines = [], []
    seen = set()
    for n, it in enumerate(after["items"], start=1):
        text = f"{it['label'] or 'Item ' + str(n)}: {money(it['planned_cents'])}"
        prev = old.get(it["id"]) if it["id"] else None
        if prev is None:
            items.append({"n": n, "before": "", "after": text, "change": "novo", "detail": it["detail"]})
            lines.append(f"Item novo: {it['label']} ({money(it['planned_cents'])}).")
            continue
        seen.add(it["id"])
        pn, p = prev
        change = []
        if p["label"] != it["label"]:
            change.append("nome")
            lines.append(f"O item “{p['label']}” passou a se chamar “{it['label']}”.")
        if p["planned_cents"] != it["planned_cents"]:
            change.append("valor")
            lines.append(f"{it['label']}: de {money(p['planned_cents'])} para {money(it['planned_cents'])}.")
        if (p["detail"] or "") != (it["detail"] or ""):
            change.append("detalhe")
            lines.append(f"{it['label']}: o detalhe mudou.")
        if pn != n and not change:
            change.append("ordem")
        items.append({"n": n, "before": f"{p['label']}: {money(p['planned_cents'])}", "after": text,
                      "change": ", ".join(change) or "igual", "detail": it["detail"]})
    for it in before["items"]:
        if it["id"] not in seen:
            items.append({"n": None, "before": f"{it['label']}: {money(it['planned_cents'])}", "after": "", "change": "tirado", "detail": ""})
            lines.append(f"Item tirado do plano: {it['label']} ({money(it['planned_cents'])}).")
    if [i["id"] for i in before["items"]] != [i["id"] for i in after["items"] if i["id"]] and not any(
            i["change"] in ("novo", "tirado") for i in items):
        lines.append("A ordem dos itens mudou (é a ordem em que o dinheiro enche a barra).")
    for r in rows:
        if r["changed"]:
            lines.insert(0, f"{r['label']}: de {r['before']} para {r['after']}.")
    changed = any(r["changed"] for r in rows) or any(i["change"] != "igual" for i in items)
    return {"rows": rows, "items": items, "changed": changed, "lines": lines}


# ───────── mudança livre (pelo assistente, etapas 2, 3, 4 e 6)
def live_step(camp, step):
    return camp["status"] in EDIT_STATES and step in FREE_STEPS


PLACE = {"igreja": "Endereço da igreja", "outro": "Outro endereço", "oculto": "Não mostrar no mapa"}


def free_state(db, cid, step):
    """O que a mudança livre daquela etapa pode mudar, como texto, para comparar antes e depois."""
    camp = fcamp.campaign(db, cid)
    if step == 2:
        return {"Título": camp["title"], "Resumo": camp["summary"]}
    if step == 4:
        return {"História": camp["story"]}
    if step == 6:
        place = PLACE.get(camp["place_mode"], "")
        if camp["place_mode"] == "outro":
            place += f": {camp['place_label']}" + (" (só a região)" if camp["place_approx"] else "")
        return {"Local no mapa": place, "Orações e comentários": "Abertos" if camp["talk_on"] else "Fechados",
                "Aprovar comentários antes": "Sim" if camp["talk_on"] and camp["comments_review"] else "Não"}
    if step == 3:
        rows = db.execute("SELECT id, role, alt_text, sha256 FROM fund_photos WHERE campaign_id=? ORDER BY role, position, created", (cid,)).fetchall()
        return {"_photos": {r["id"]: (r["role"], r["sha256"], r["alt_text"]) for r in rows}}
    return {}


def free_lines(step, before, after):
    """[{campo, antes, depois}] do que mudou."""
    if step != 3:
        return [{"campo": k, "antes": before[k], "depois": after[k]} for k in before if before[k] != after.get(k)]
    a, b = before["_photos"], after["_photos"]
    out = []
    cover_a = next((v for v in a.values() if v[0] == "capa"), None)
    cover_b = next((v for v in b.values() if v[0] == "capa"), None)
    if (cover_a and cover_a[1]) != (cover_b and cover_b[1]):
        out.append({"campo": "Foto de capa", "antes": "", "depois": "Trocada"})
    new = [k for k in b if k not in a and b[k][0] == "galeria"]
    gone = [k for k in a if k not in b and a[k][0] == "galeria"]
    if new:
        out.append({"campo": "Galeria", "antes": "", "depois": f"{len(new)} foto{'s' if len(new) > 1 else ''} nova{'s' if len(new) > 1 else ''}"})
    if gone:
        out.append({"campo": "Galeria", "antes": "", "depois": f"{len(gone)} foto{'s' if len(gone) > 1 else ''} tirada{'s' if len(gone) > 1 else ''}"})
    alts = [k for k in a if k in b and a[k][2] != b[k][2]]
    if alts:
        out.append({"campo": "Descrição das fotos", "antes": "", "depois": f"{len(alts)} alterada{'s' if len(alts) > 1 else ''}"})
    return out


def free_errors(db, camp, step, g, c):
    """Os erros de regra que barram a mudança livre daquela etapa. A descrição de foto nova da galeria não barra: a foto
    fica fora da página até ser descrita."""
    pol = fundraising.policy(db)
    errors = fcamp.check(db, camp, fcamp.plan_items(db, camp["id"]), fcamp.photos(db, camp["id"]), pol, g, c).get(step, {})
    if step == 2:
        errors = {k: v for k, v in errors.items() if k in ("title", "summary")}
    elif step == 6:
        errors = {k: v for k, v in errors.items() if k in ("place", "place_label")}
    elif step == 3:
        cover = db.execute("SELECT id FROM fund_photos WHERE campaign_id=? AND role='capa'", (camp["id"],)).fetchone()
        errors = {k: v for k, v in errors.items() if not k.startswith("alt_") or (cover and k == "alt_" + cover["id"])}
    return errors


def record_free(db, camp, step, before, user, now=None):
    """Na transação da gravação: grava no histórico o que mudou (nada, se nada mudou). Devolve as linhas."""
    after = free_state(db, camp["id"], step)
    lines = free_lines(step, before, after)
    if lines:
        db.execute("INSERT INTO fund_changes(campaign_id,kind,step,lines_json,user_id,created) VALUES(?,?,?,?,?,?)",
                   (camp["id"], "livre", step, json.dumps(lines, ensure_ascii=False), user["id"], now or _now()))
        fundraising.audit(db, user, "campanha_mudanca", {"etapa": step, "campos": [ln["campo"] for ln in lines]},
                          group_id=camp["group_id"], campaign_id=camp["id"])
        staff.log(db, camp["group_id"], user, "arrecadacao_mudanca")
    return lines


# ───────── o termo do aditivo
def merged(camp, prop):
    return dict(camp, **{k: prop[k] for k in TERM_FIELDS})


def content_items(db, camp, prop):
    """Os itens propostos no formato do termo (com fornecedor e orçamento do item que continua)."""
    old = {i["id"]: i for i in fcamp.plan_items(db, camp["id"])}
    out = []
    for n, it in enumerate(prop["items"], start=1):
        o = old.get(it["id"]) or {}
        out.append({"position": n, "label": it["label"], "detail": it["detail"], "planned_cents": it["planned_cents"],
                    "supplier": o.get("supplier", ""), "quote_id": o.get("quote_id")})
    return out


def _freeze(db, camp, g, amend, actor, now):
    """Congela a revisão do aditivo (o termo da campanha com o plano proposto, na versão do termo e na política que a
    campanha guardou, com a mesma taxa). Devolve o número da revisão."""
    import fund_states as fst
    pol = frozen_policy(db, camp)
    v = fund_sign.version(db, camp["contract_version_id"])
    number = db.execute("SELECT COALESCE(MAX(revision), 0) + 1 FROM fund_revisions WHERE campaign_id=?", (camp["id"],)).fetchone()[0]
    c = fcamp.church_of(db, camp["group_id"])[1]
    base = current_plan(db, camp)
    cmp = compare(base, amend["proposal"])
    text, snapshot, values = fst.document(db, merged(camp, amend["proposal"]), g, c, pol, v, number,
                                          items=content_items(db, camp, amend["proposal"]))
    snapshot["documento"] = "aditivo"
    snapshot["aditivo"] = {"revisao_em_vigor": camp["revision"], "motivo": amend["reason"], "mudancas": cmp["lines"],
                           "proposta": amend["proposal"]}       # o que entra em vigor é isto, e só isto
    rules = snapshot["regras"]
    db.execute("""INSERT INTO fund_revisions(campaign_id,revision,kind,snapshot_json,snapshot_sha256,doc_text,doc_sha256,doc_values,
                  contract_version_id,policy_version_id,fee_bps,fee_fixed_cents,fee_cap_cents,cosigner,review,review_reasons,sent_by,sent_at)
                  VALUES(?,?,'aditivo',?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
               (camp["id"], number, fund_sign.canonical(snapshot), fund_sign.sha256_json(snapshot), fund_sign.normalize(text),
                fund_sign.sha256_text(text), fund_sign.canonical(values), v["id"], camp["policy_version_id"], camp["fee_bps"],
                camp["fee_fixed_cents"] or 0, camp.get("fee_cap_cents"), int(rules["segunda_assinatura"]), int(rules["analise"]),
                json.dumps(rules["motivos_analise"], ensure_ascii=False), actor["id"], now))
    return number


def revision(db, amend):
    import fund_states as fst
    return fst.revision(db, amend["campaign_id"], amend["revision"]) if amend and amend["revision"] else None


NOT_SIGNED = "O aditivo gravado não é o que foi enviado para assinatura. Volte o aditivo ao rascunho e envie de novo."


def signed_proposal(db, amend, rev=None):
    """A proposta congelada na revisão enviada (a que as assinaturas cobrem), ou None se a linha do aditivo não bate com ela."""
    rev = rev or revision(db, amend)
    frozen = ((rev or {}).get("snapshot") or {}).get("aditivo", {}).get("proposta")
    if frozen is None or fund_sign.canonical(frozen) != fund_sign.canonical(amend["proposal"]):
        return None
    return frozen


# ───────── a tabela: apply() é a única porta
def _allowed(db, who, camp, g, user):
    import fund_states as fst
    return fst.allowed(db, who, camp, g, user)


def _guard(db, camp, g, amend, action, actor, info):
    import fund_states as fst
    if action in ("enviar", "assinar_responsavel", "assinar_tesouraria", "aprovar") and camp["status"] not in EDIT_STATES:
        return f"A campanha está “{fst.label(camp['status']).lower()}”: o aditivo não vale agora."
    if action == "enviar":
        if info.get("edit_rev") is not None and info["edit_rev"] != amend["edit_rev"]:
            return "O aditivo mudou desde que você abriu. Confira de novo antes de enviar."
        if amend["base_revision"] != camp["revision"]:
            return "A campanha mudou de revisão depois do rascunho. Comece um aditivo novo."
        if fund_sign.version(db, camp["contract_version_id"]) is None:
            return "O termo da campanha não foi encontrado."
        errors = problems(db, camp, amend["proposal"], amend["reason"])
        if errors:
            raise Refused("condicao", "Corrija o aditivo antes de enviar.", errors)
    if action in ("assinar_responsavel", "assinar_tesouraria"):
        sig = info.get("signature")
        if not sig or sig["campaign_id"] != camp["id"] or sig["revision"] != amend["revision"] or sig["user_id"] != actor["id"]:
            return "A assinatura não é deste aditivo."
        if action == "assinar_tesouraria":
            rev = revision(db, amend)
            first = fund_sign.signature(db, rev["sig1_id"]) if rev and rev["sig1_id"] else None
            if first and first["user_id"] == actor["id"]:
                return "A confirmação precisa ser de outra pessoa da tesouraria."
    if action in ("aprovar", "devolver") and info.get("revision") != amend["revision"]:
        return "O aditivo mudou depois que você abriu. Confira de novo antes de decidir."
    if action == "devolver" and len(info.get("reason") or "") < REASON_MIN:
        return f"Escreva o motivo com pelo menos {REASON_MIN} letras. A igreja lê."
    if action in ("assinar_responsavel", "assinar_tesouraria", "aprovar"):
        return force_block(db, camp, amend, action)
    return ""


def next_after_signature(rev, action):
    if action == "assinar_responsavel" and rev["cosigner"]:
        return "aguarda_tesouraria"
    return "em_analise" if rev["review"] else "vigente"


def force_block(db, camp, amend, action="aprovar"):
    """Por que o aditivo não pode entrar em vigor agora (quando o próximo passo o poria em vigor), ou ''."""
    rev = revision(db, amend)
    if signed_proposal(db, amend, rev) is None:
        return NOT_SIGNED
    if action != "aprovar" and next_after_signature(rev, action) != "vigente":
        return ""
    if amend["base_revision"] != camp["revision"]:
        return "A campanha mudou de revisão depois deste aditivo. Ele não pode mais valer: comece um novo."
    errors = problems(db, camp, amend["proposal"], amend["reason"], need_reason=False)
    errors.pop("_", None)
    if errors:
        first = next(iter(errors.values()))
        return f"O aditivo não pode valer como está: {_lower(first)}. Volte o aditivo ao rascunho e ajuste."
    return ""


def apply(db, aid, action, actor, now=None, **info):
    """Um passo da tabela dos aditivos. Levanta Refused (nada muda). Devolve o estado de chegada do aditivo."""
    t = BY_ACTION.get(action)
    if t is None:
        raise Refused("estado", "Ação desconhecida.")
    now = now or _now()
    info["now"] = now
    # A trava de escrita vem antes de ler e conferir: uma gravação do rascunho não entra entre a conferência e o congelamento.
    own = not db.in_transaction
    if own:
        db.execute("BEGIN IMMEDIATE")
    try:
        amend = amendment(db, aid)
        if amend is None:
            raise Refused("estado", "Aditivo não encontrado.")
        camp = fcamp.campaign(db, amend["campaign_id"])
        g = db.execute("SELECT * FROM groups WHERE id=?", (camp["group_id"],)).fetchone() if camp else None
        if camp is None or g is None:
            raise Refused("estado", "A campanha não existe mais.")
        if amend["status"] not in t.sources:
            raise Refused("estado", f"O aditivo está “{label(amend['status']).lower()}”: “{t.label.lower()}” não vale agora.")
        if not _allowed(db, t.who, camp, g, actor):
            raise Refused("quem", "Você não pode fazer isso neste aditivo.")
        problem = _guard(db, camp, g, amend, action, actor, info)
        if problem:
            raise Refused("condicao", problem)
    except BaseException:
        if own:
            db.rollback()
        raise
    mails = []
    with db:
        target = _transition(db, camp, g, amend, action, actor, now, info, mails)
    _after(db, camp["id"], mails)
    return target


def _transition(db, camp, g, amend, action, actor, now, info, mails):
    """O efeito e a troca de estado do aditivo, dentro da transação de quem chama (troca condicionada ao estado lido)."""
    before = amend["status"]
    sets = {}
    rev = revision(db, amend)
    if action == "enviar":
        number = _freeze(db, camp, g, amend, actor, now)
        sets.update(revision=number, sent_by=actor["id"], sent_at=now)
        target = "aguarda_responsavel"
        staff.log(db, g["id"], actor, "arrecadacao_aditivo")
        mails.append(("responsavel", "assinar", amend["id"]))
    elif action in ("assinar_responsavel", "assinar_tesouraria"):
        col = "sig1_id" if action == "assinar_responsavel" else "sig2_id"
        db.execute(f"UPDATE fund_revisions SET {col}=? WHERE campaign_id=? AND revision=?", (info["signature"]["id"], camp["id"], amend["revision"]))
        staff.log(db, g["id"], actor, "arrecadacao_aditivo_assinou")
        target = next_after_signature(rev, action)
        if target == "aguarda_tesouraria":
            mails.append(("tesouraria", "confirmar", amend["id"]))
        else:
            db.execute("UPDATE fund_revisions SET status='assinada' WHERE campaign_id=? AND revision=?", (camp["id"], amend["revision"]))
            if target == "em_analise":
                mails.append(("equipe", "analise", amend["id"]))
                import notify
                notify.queue(db, "campanha_aditivo_analise", f"Aditivo para analisar na campanha “{(camp['title'] or '')[:80]}”. "
                             f"Veja em /ademir/arrecadacao/aditivos/{amend['id']}.")
    elif action == "aprovar":
        db.execute("UPDATE fund_revisions SET status='aprovada', closed_by=?, closed_at=? WHERE campaign_id=? AND revision=?",
                   (actor["id"], now, camp["id"], amend["revision"]))
        target = "vigente"
    elif action in ("voltar_rascunho", "desistir", "devolver", "invalidar"):
        if amend["revision"]:
            status = "devolvida" if action == "devolver" else ("cancelada" if action == "desistir" else "invalidada")
            db.execute("""UPDATE fund_revisions SET status=?, closed_by=?, closed_at=?, close_reason=? WHERE campaign_id=? AND revision=?
                          AND status IN ('enviada','assinada')""",
                       (status, actor["id"] if actor else None, now, (info.get("reason") or "")[:REASON_MAX], camp["id"], amend["revision"]))
        if action == "voltar_rascunho":
            sets.update(revision=None, sent_at=None, sent_by=None, edit_rev=amend["edit_rev"] + 1)
            if rev and rev["sig1_id"]:
                mails.append(("assinou", "invalidado", amend["id"]))
        sets.update(closed_by=actor["id"] if actor else None, close_reason=(info.get("reason") or "")[:REASON_MAX])
        target = BY_ACTION[action].to
        if action == "devolver":
            mails.append(("equipe", "devolvido", amend["id"]))
    else:
        raise Refused("estado", "Ação desconhecida.")
    if target == "vigente":
        seq = _enter_force(db, camp, amend, actor, now)
        sets.update(seq=seq, in_force_at=now)
        mails.append(("vigente", "vigente", amend["id"]))
    sets.update(status=target, status_at=now, updated=now)
    cols = ", ".join(f"{k}=?" for k in sets)
    cur = db.execute(f"UPDATE fund_amendments SET {cols} WHERE id=? AND status=? AND edit_rev=?",
                     (*sets.values(), amend["id"], before, amend["edit_rev"]))
    if cur.rowcount != 1:
        raise Refused("corrida", "Outra pessoa mudou o aditivo no mesmo instante. Confira e tente de novo.")
    fundraising.audit(db, actor, f"aditivo_{action}", {"aditivo": amend["id"], "de": before, "para": target,
                                                         **({"motivo": info["reason"]} if info.get("reason") else {})},
                      group_id=camp["group_id"], campaign_id=camp["id"])
    return target


def _enter_force(db, camp, amend, actor, now):
    """O aditivo passa a valer (na transação da última assinatura ou da aprovação): a campanha muda de plano e de revisão,
    os itens mantêm o número, o histórico ganha a comparação e quem contribuiu é avisado. Devolve o número público."""
    import fund_notices
    prop = signed_proposal(db, amend)          # exatamente o que foi congelado e assinado
    if prop is None:
        raise Refused("condicao", NOT_SIGNED)
    base = current_plan(db, camp)
    cmp = compare(base, prop)
    db.execute("""UPDATE fund_campaigns SET goal_cents=?, reserve_cents=?, surplus_plan=?, shortfall_mode=?, shortfall_plan=?, ends_on=?,
                  on_goal=?, revision=?, updated=? WHERE id=? AND revision=?""",
               (prop["goal_cents"], prop["reserve_cents"], prop["surplus_plan"], prop["shortfall_mode"], prop["shortfall_plan"],
                prop["ends_on"], prop["on_goal"], amend["revision"], now, camp["id"], amend["base_revision"]))
    if db.execute("SELECT revision FROM fund_campaigns WHERE id=?", (camp["id"],)).fetchone()["revision"] != amend["revision"]:
        raise Refused("corrida", "A campanha mudou de revisão no mesmo instante. Confira e tente de novo.")
    keep = set()
    for n, it in enumerate(prop["items"], start=1):
        if it["id"]:
            db.execute("UPDATE fund_plan_items SET position=?, label=?, detail=?, planned_cents=? WHERE id=? AND campaign_id=?",
                       (n, it["label"], it["detail"], it["planned_cents"], it["id"], camp["id"]))
            keep.add(it["id"])
        else:
            keep.add(db.execute("INSERT INTO fund_plan_items(campaign_id,position,label,detail,planned_cents,supplier) VALUES(?,?,?,?,?,'')",
                                (camp["id"], n, it["label"], it["detail"], it["planned_cents"])).lastrowid)
    gone = [i["id"] for i in base["items"] if i["id"] not in keep]
    if gone:
        proven = proven_by_item(db, camp["id"])
        if any(i in proven for i in gone):         # um comprovante chegou no meio: o item fica
            raise Refused("condicao", "Um item que o aditivo tira do plano recebeu um comprovante. Volte o aditivo ao rascunho e ajuste.")
        db.execute(f"DELETE FROM fund_plan_items WHERE campaign_id=? AND id IN ({','.join('?' * len(gone))})", (camp["id"], *gone))
    seq = db.execute("SELECT COALESCE(MAX(seq), 0) + 1 FROM fund_amendments WHERE campaign_id=?", (camp["id"],)).fetchone()[0]
    db.execute("INSERT INTO fund_changes(campaign_id,kind,amendment_id,lines_json,user_id,created) VALUES(?,?,?,?,?,?)",
               (camp["id"], "aditivo", amend["id"], json.dumps({"rows": cmp["rows"], "items": cmp["items"], "lines": cmp["lines"]},
                                                              ensure_ascii=False), amend["created_by"], now))
    fundraising.audit(db, actor, "campanha_aditivo", {"aditivo": amend["id"], "revisao": amend["revision"], "de": amend["base_revision"]},
                      group_id=camp["group_id"], campaign_id=camp["id"])
    fund_notices.amended(db, camp, seq, now)
    _contributor_mail(db, camp, amend, seq, cmp)
    return seq


def drop_open(db, camp, actor, now, reason):
    """O aditivo em andamento deixa de valer (a campanha encerrou, foi retirada ou suspensa). Na transação de quem chama."""
    amend = open_amendment(db, camp["id"])
    if amend is None:
        return False
    g = db.execute("SELECT * FROM groups WHERE id=?", (camp["group_id"],)).fetchone()
    _transition(db, camp, g, amend, "invalidar", None, now, {"reason": reason, "now": now}, [])
    return True


# ───────── avisos e e-mails
def _url(endpoint, **kw):
    return fund_sign._base_url() + url_for(endpoint, **kw)


def changes_path(camp):
    import fund_page
    return fund_page.path_of(camp) + "/mudancas"


def _contributor_mail(db, camp, amend, seq, cmp):
    """O e-mail de quem contribuiu (o do recibo, uma vez por endereço), na fila da arrecadação, dentro da transação."""
    import fund_give
    import fund_refunds
    church = db.execute("SELECT name FROM groups WHERE id=?", (camp["group_id"],)).fetchone()
    church = fund_sign.of_church(church["name"] if church else "")
    title = camp["title"] or "sem título"
    link = fund_sign._base_url() + changes_path(camp) + f"#aditivo-{seq}"
    body = "\n\n".join(["Olá.", f"A {church.removeprefix('da ').removeprefix('de ')} alterou o plano de uso da campanha {title}, para a qual "
                        "você contribuiu. A mudança foi assinada pelo responsável pela página" +
                        (" e pela tesouraria" if (revision(db, amend) or {}).get("cosigner") else "") + " e já vale.",
                        "O que mudou:\n" + "\n".join(f"• {line}" for line in cmp["lines"]),
                        f"Motivo: {amend['reason'].rstrip('.')}.", f"Veja a comparação completa: {link}",
                        "Se quiser pedir o reembolso, use o link do seu recibo.", "Bíblia de Bolso"])
    for r in db.execute("""SELECT DISTINCT email FROM fund_donations WHERE campaign_id=? AND livemode=? AND email!=''
                           AND status IN ('paid','refunded')""", (camp["id"], fund_give.live())):
        if fund_sign.email_ok(r["email"]):
            fund_refunds.queue_mail(db, f"aditivo-{camp['id']}-{seq}", r["email"], f"Mudança no plano da campanha {title}"[:200], body)


MAIL = {
    "assinar": ("Assine o aditivo da campanha {title}", ["{who} propôs um aditivo à campanha {title}: {lines}",
                                                          "Você assina primeiro, como responsável pela página. Até as assinaturas, a campanha continua como está."]),
    "confirmar": ("Confirme o aditivo da campanha {title}", ["O responsável assinou o aditivo da campanha {title}: {lines}",
                                                              "Agora falta a confirmação de alguém da tesouraria. Quem assinou como responsável não pode confirmar."]),
    "analise": ("O aditivo da campanha {title} foi para a análise", ["As assinaturas do aditivo estão feitas. A Bíblia de Bolso vai analisar; "
                                                                     "até lá, a campanha continua como está."]),
    "devolvido": ("O aditivo da campanha {title} precisa de ajuste", ["A Bíblia de Bolso devolveu o aditivo. Motivo: {reason}",
                                                                     "Nada mudou na campanha. Se quiser, comece um aditivo novo."]),
    "invalidado": ("O aditivo da campanha {title} voltou ao rascunho", ["O aditivo voltou ao rascunho depois da sua assinatura. A sua assinatura "
                                                                       "fica no registro, mas não vale para a nova versão."]),
    "vigente": ("Aditivo em vigor na campanha {title}", ["O aditivo da campanha {title} foi assinado e já vale: {lines}",
                                                         "Quem contribuiu com conta recebe o aviso no sino e quem deu e-mail no recibo, por e-mail."]),
}


def _after(db, cid, mails):
    """E-mails do aditivo para a equipe (fila da arrecadação) e envio da fila, depois de gravar."""
    import fund_moderation
    import fund_notices
    import fund_refunds
    import fund_states as fst
    if not mails:
        return
    camp = fcamp.campaign(db, cid)
    g = db.execute("SELECT * FROM groups WHERE id=?", (camp["group_id"],)).fetchone()
    with db:
        for audience, kind, aid in mails:
            amend = amendment(db, aid)
            rev = revision(db, amend)
            sig1 = fund_sign.signature(db, rev["sig1_id"]) if rev and rev["sig1_id"] else None
            if audience == "responsavel":
                ids = [g["owner_id"]]
            elif audience == "tesouraria":
                ids = [p["id"] for p in fst.cosigners(db, g)]
            elif audience == "assinou":
                ids = [sig1["user_id"]] if sig1 else []
            elif audience == "vigente":           # a equipe e, sempre, o dono da página (mudança sensível)
                ids = fund_notices.team(db, camp)
            else:
                ids = fund_notices.team(db, camp)
            subject, lines = MAIL[kind]
            if kind == "vigente":          # depois de valer, o plano em vigor já é o do aditivo: as frases vêm do histórico
                row = db.execute("SELECT lines_json FROM fund_changes WHERE amendment_id=? ORDER BY id DESC LIMIT 1", (aid,)).fetchone()
                said = json.loads(row["lines_json"]).get("lines", []) if row else []
            else:
                said = compare(current_plan(db, camp), amend["proposal"])["lines"]
            values = {"title": camp["title"] or "sem título", "who": fst._name(db, amend["created_by"]) or "Alguém da equipe",
                      "lines": " ".join(said), "reason": (amend["close_reason"] or "").rstrip(".") + "."}
            text = [line.format(**values) for line in lines]
            if kind in ("assinar", "confirmar"):
                text.append(f"Ler e assinar: {_url('fund_amend.sign_page', cid=cid)}")
            fund_moderation._queue_mail(db, camp, [i for i in ids if i], f"aditivo-{kind}-{aid}-{amend['status_at']}",
                                        subject.format(**values)[:200], text)
    fund_refunds._send_soon(db)


# ───────── telas
def _load(cid, user):
    """(db, campanha, igreja, perfil) para quem edita a campanha; 404 para os outros."""
    db = get_db()
    if not fund_sign.module_visible(db, user):
        abort(404)
    camp = fcamp.campaign(db, cid)
    if camp is None:
        abort(404)
    g, c = fcamp.church_of(db, camp["group_id"])
    if g is None or g["hidden"]:
        abort(404)
    import social
    social.gate()
    return db, camp, g, c


def _can_see(db, camp, g, user):
    import fund_states as fst
    return fcamp.can_edit(db, g, user) or fst.is_cosigner(db, g, user) or staff.can(db, g["id"], user, "tesouraria")


def editor_context(db, camp, g, c, user, prop=None, reason=None, errors=None, values=None, status=200):
    import fund_states as fst
    amend = open_amendment(db, camp["id"])
    base = current_plan(db, camp)
    got = raised(db, camp)
    pol = frozen_policy(db, camp)
    if prop is None:
        prop = amend["proposal"] if amend else base
        reason = amend["reason"] if amend else ""
    shown_errors = dict(errors or {})
    if amend and amend["status"] == "rascunho" and errors is None:      # o rascunho gravado mostra o que falta para enviar
        shown_errors = problems(db, camp, prop, reason, base, got)
    items = []
    proven = proven_by_item(db, camp["id"])
    raw = (values or {}).get("_raw") or []
    for n, it in enumerate(prop["items"]):
        typed = raw[n] if n < len(raw) and raw[n] else ""
        items.append(dict(it, value=typed or fcamp.money_input(it["planned_cents"]), proven=proven.get(it["id"], {}).get("cents", 0),
                          has_proofs=it["id"] in proven))
    v = {"goal_text": (values or {}).get("_goal_raw") if values and "_goal_raw" in values else fcamp.money_input(prop["goal_cents"]),
         "reserve_text": (values or {}).get("_reserve_raw") if values and "_reserve_raw" in values else
         (fcamp.money_input(prop["reserve_cents"]) if prop["reserve_cents"] else "")}
    tot = {"sum": sum(i["planned_cents"] or 0 for i in prop["items"]), "reserve": prop["reserve_cents"] or 0, "goal": prop["goal_cents"]}
    tot["planned"] = tot["sum"] + tot["reserve"]
    tot["diff"] = None if tot["goal"] is None else tot["goal"] - tot["planned"]
    rev = revision(db, amend)
    resp_name, treasurers = fcamp.signers(db, g)
    editable = fcamp.can_edit(db, g, user) and camp["status"] in EDIT_STATES and (amend is None or amend["status"] == "rascunho")
    return dict(camp=camp, grp=g, c=c, user=user, amend=amend, rev=rev, prop=prop, reason=reason or "", base=base, cmp=compare(base, prop),
                errors=shown_errors, items=items, v=v, tot=tot, got=got, pol=pol, money=money, label=label, fst_label=fst.label,
                editable=editable, can_edit=fcamp.can_edit(db, g, user), max_end=max_end(db, camp, pol), today=fcamp.today(),
                resp_name=resp_name, treasurers=treasurers, when=fund_sign.when, history=history(db, camp["id"]),
                fixes=fcamp.fixes(prop["items"], tot), on_goal=ON_GOAL, limits={"items": fcamp.ITEMS_MAX, "label": fcamp.LABEL_MAX,
                "detail": fcamp.DETAIL_MAX, "plan": fcamp.PLAN_TEXT_MAX, "reason": REASON_MAX},
                changes_url=changes_path(camp), status_code=status,
                can_sign=bool(amend and user and sign_role(db, camp, g, user, amend, rev)))


@bp.route("/campanhas/<int:cid>/aditivo", methods=["GET", "POST"])
@login_required
def editor(cid):
    """O aditivo: propor, comparar com o plano em vigor, enviar para as duas assinaturas, desistir."""
    user = current_user()
    db, camp, g, c = _load(cid, user)
    if not _can_see(db, camp, g, user):
        abort(404)
    if request.method == "GET":
        return fund_sign._no_store(render_template("fund_amend.html", **editor_context(db, camp, g, c, user)))
    action = request.form.get("acao", "salvar")
    amend = open_amendment(db, cid)
    if action in ("desistir", "voltar_rascunho"):          # apply() confere o papel (quem assina também volta ao rascunho)
        if amend is None:
            return redirect(url_for("fund_amend.editor", cid=cid), code=303)
        try:
            apply(db, amend["id"], action, user, reason=" ".join((request.form.get("motivo_desistir") or "").split())[:REASON_MAX])
        except Refused as e:
            flash(e.text)
        else:
            flash("Você desistiu do aditivo. Nada mudou na campanha." if action == "desistir" else
                  "O aditivo voltou ao rascunho. As assinaturas feitas ficam no registro, mas não valem para o próximo envio.")
        return redirect(url_for("fund_amend.editor", cid=cid), code=303)
    if not fcamp.can_edit(db, g, user):
        abort(403)
    if camp["status"] not in EDIT_STATES:
        abort(409)
    if amend and amend["status"] != "rascunho":
        flash("O aditivo já foi enviado para assinatura. Para mudar, volte o aditivo ao rascunho.")
        return redirect(url_for("fund_amend.editor", cid=cid), code=303)
    base = current_plan(db, camp)
    prop, reason, typed, values = read_form(request.form, base)
    if typed:
        ctx = editor_context(db, camp, g, c, user, prop, reason, typed, values, status=422)
        return fund_sign._no_store((render_template("fund_amend.html", **ctx), 422))
    now = _now()
    if amend and request.form.get("edit_rev", type=int) not in (None, amend["edit_rev"]):
        ctx = editor_context(db, camp, g, c, user, prop, reason, {"_": "Outra pessoa da equipe mudou este aditivo agora há pouco. "
                                                                       "Confira o que está gravado antes de salvar de novo."}, values, status=409)
        return fund_sign._no_store((render_template("fund_amend.html", **ctx), 409))
    with db:
        if not db.in_transaction:
            db.execute("BEGIN IMMEDIATE")
        if amend is None:
            aid = db.execute("""INSERT INTO fund_amendments(campaign_id,base_revision,proposal_json,reason,created_by,created,updated_by,updated)
                                VALUES(?,?,?,?,?,?,?,?)""", (cid, camp["revision"], json.dumps(prop, ensure_ascii=False), reason, user["id"],
                                                             now, user["id"], now)).lastrowid
            saved_rev = 1
        else:
            aid = amend["id"]
            cur = db.execute("""UPDATE fund_amendments SET proposal_json=?, reason=?, updated_by=?, updated=?, edit_rev=edit_rev+1
                                WHERE id=? AND status='rascunho' AND edit_rev=?""",
                             (json.dumps(prop, ensure_ascii=False), reason, user["id"], now, aid, amend["edit_rev"]))
            saved_rev = amend["edit_rev"] + 1 if cur.rowcount == 1 else None
    if saved_rev is None:            # outra pessoa gravou ou enviou entre a leitura e a gravação: nada foi gravado
        flash("Outra pessoa da equipe mudou este aditivo agora há pouco. Nada foi gravado: confira o que está gravado.")
        return redirect(url_for("fund_amend.editor", cid=cid), code=303)
    if action.split(":")[0] in ("add", "up", "down", "rm", "fixgoal", "fixitem"):
        return redirect(url_for("fund_amend.editor", cid=cid) + "#itens", code=303)
    if action == "enviar":
        try:
            apply(db, aid, "enviar", user, edit_rev=saved_rev)       # o que esta gravação deixou, não o que estiver lá agora
        except Refused as e:
            ctx = editor_context(db, camp, g, c, user, prop, reason, e.errors or {"_": e.text}, values, status=422)
            return fund_sign._no_store((render_template("fund_amend.html", **ctx), 422))
        flash("Aditivo enviado para assinatura. A campanha continua como está até as assinaturas.")
        return redirect(url_for("fund_amend.sign_page", cid=cid) if g["owner_id"] == user["id"] else url_for("fund_amend.editor", cid=cid), code=303)
    flash("Rascunho do aditivo salvo. Nada mudou na campanha.")
    return redirect(url_for("fund_amend.editor", cid=cid) + "#comparar", code=303)


# ───────── assinatura do aditivo (a mesma tela do termo da campanha)
def sign_target(camp, amend):
    return f"aditivo:{camp['id']}:{amend['revision']}"


def sign_role(db, camp, g, user, amend, rev):
    import fund_states as fst
    if not user or not amend or camp["status"] not in EDIT_STATES:
        return None
    if amend["status"] == "aguarda_responsavel" and g["owner_id"] == user["id"]:
        return "responsavel"
    if amend["status"] == "aguarda_tesouraria" and fst.is_cosigner(db, g, user):
        first = fund_sign.signature(db, rev["sig1_id"]) if rev and rev["sig1_id"] else None
        return None if first and first["user_id"] == user["id"] else "tesouraria"
    return None


def sign_view(db, camp, g, user, amend, rev):
    """O que a tela de assinatura precisa de 'st' (fund_states.view) para o aditivo."""
    import fund_states as fst
    sig1, sig2 = fst.signatures(db, rev)
    owner = fund_connect._owner(db, g["id"])
    steps = []
    if rev:
        steps.append(("Aditivo enviado para assinatura", "d", f"{fund_sign.when(rev['sent_at'])} por {fst._name(db, rev['sent_by']) or 'alguém da equipe'}"))
        steps.append(("Assinatura do responsável", "d" if sig1 else ("c" if amend["status"] == "aguarda_responsavel" else "t"),
                      f"{sig1['full_name']}, {fund_sign.when(sig1['signed_at'])}" if sig1 else (owner["owner_name"] if owner else "")))
        if rev["cosigner"]:
            steps.append(("Confirmação da tesouraria", "d" if sig2 else ("c" if amend["status"] == "aguarda_tesouraria" else "t"),
                          f"{sig2['full_name']}, {fund_sign.when(sig2['signed_at'])}" if sig2 else
                          " ou ".join(p["name"] for p in fst.cosigners(db, g))))
        if rev["review"]:
            steps.append(("Análise da Bíblia de Bolso", "c" if amend["status"] == "em_analise" else ("d" if amend["status"] == "vigente" else "t"), ""))
        steps.append(("Passa a valer", "d" if amend["status"] == "vigente" else "t", fund_sign.when(amend["in_force_at"]) if amend["in_force_at"] else ""))
    can_back = bool(user and amend["status"] in SIGNING and _allowed(db, BY_ACTION["voltar_rascunho"].who, camp, g, user))
    return {"key": amend["status"], "label": label(amend["status"]), "text": STATES[amend["status"]][1], "rev": rev, "sig1": sig1,
            "sig2": sig2, "owner_name": owner["owner_name"] if owner else "o responsável", "treasurers": fst.cosigners(db, g),
            "can_sign": False, "note": "", "block": "", "actions": [("voltar_rascunho", "Voltar o aditivo ao rascunho")] if can_back else [],
            "steps": steps}


def _sign_load(cid, user):
    db, camp, g, c = _load(cid, user)
    if not (_can_see(db, camp, g, user) or _is_owner(user)):
        abort(404)
    amend = open_amendment(db, cid)
    if amend is None or not amend["revision"]:
        abort(404)
    return db, camp, g, c, amend


def _render_sign(db, camp, g, c, user, amend, form=None, err=None, status=200):
    import fund_states as fst
    ctx = fst._sign_context(db, camp, g, c, user, form, err, amend=amend)
    return fund_sign._no_store((render_template("fund_campaign_sign.html", **ctx), status))


@bp.route("/campanhas/<int:cid>/aditivo/assinar", methods=["GET", "POST"])
@login_required
def sign_page(cid):
    """As duas assinaturas do aditivo, na mesma tela do termo da campanha, com a comparação no topo."""
    user = current_user()
    db, camp, g, c, amend = _sign_load(cid, user)
    if request.method == "GET":
        return _render_sign(db, camp, g, c, user, amend)
    rev = revision(db, amend)
    role = sign_role(db, camp, g, user, amend, rev)
    form = request.form
    if role is None:
        if form.get("revisao", type=int) not in (None, amend["revision"]):
            return _render_sign(db, camp, g, c, user, amend, form, fund_sign.SignError("conteudo_mudou"), 409)
        abort(403)
    target = sign_target(camp, amend)
    fund_sign.save_form_draft(db, user, target, form)
    action = form.get("acao")
    if action == "reentrar":
        return redirect(url_for("accounts.login", next=url_for("fund_amend.sign_page", cid=cid) + "#confirmar"), code=303)
    if action == "codigo":
        try:
            if not fund_sign.auth_recent(db):
                raise fund_sign.SignError("entrada_antiga", minutes=fund_sign.reauth_seconds(db) // 60)
            fund_sign.send_code(db, user, target, "Seu código para assinar o aditivo da campanha", f"o aditivo da campanha {camp['title']}")
        except fund_sign.SignError as e:
            return _render_sign(db, camp, g, c, user, amend, form, e, 422)
        return redirect(url_for("fund_amend.sign_page", cid=cid) + "#confirmar", code=303)
    if action != "assinar":
        abort(400)
    if form.get("revisao", type=int) != amend["revision"]:
        return _render_sign(db, camp, g, c, user, amend, form, fund_sign.SignError("conteudo_mudou"), 409)
    step = "assinar_responsavel" if role == "responsavel" else "assinar_tesouraria"
    block = force_block(db, camp, amend, step)
    if block:
        flash(block)
        return redirect(url_for("fund_amend.editor", cid=cid), code=303)
    v = fund_sign.version(db, rev["contract_version_id"])
    sig1 = fund_sign.signature(db, rev["sig1_id"]) if rev["sig1_id"] else None
    signer = {k: form.get(k) for k in ("full_name", "cpf", "role", "role_other", "representation", "typed_name", "concordo")}
    signer["agreed"] = form.getlist("agreed")
    legal = rev["snapshot"]["igreja"]["razao_social"]
    try:
        row = fund_sign.sign(db, user, kind="aditivo", version_row=v, doc_text=rev["doc_text"], snapshot=rev["snapshot"], target=target,
                             signer=signer, code=form.get("code"),
                             shown={"version_id": form.get("version_id"), "doc_sha": form.get("doc_sha"), "snapshot_sha": form.get("snap_sha")},
                             auth=fund_sign.auth_info(), concordo_text=f"Li o aditivo e concordo com ele em nome {fund_sign.of_church(legal)}.",
                             group_id=g["id"], campaign_id=cid, revision=amend["revision"],
                             forbid_users=[sig1["user_id"]] if (role == "tesouraria" and sig1) else (),
                             forbid_text="Você já assinou como responsável.", ip=client_ip(), user_agent=request.headers.get("User-Agent", ""))
    except fund_sign.SignError as e:
        return _render_sign(db, camp, g, c, user, amend, form, e, 422)
    session.pop("fund_staging_code", None)
    try:
        after = apply(db, amend["id"], step, user, signature=row)
    except Refused as e:
        flash(f"A assinatura ficou no registro, mas não valeu para o aditivo: {e.text}")
        return redirect(url_for("fund_sign.receipt", sid=row["id"]), code=303)
    mailed = fund_sign.send_receipt(db, row, user)
    nxt = {"aguarda_tesouraria": " Agora falta a confirmação da tesouraria.", "em_analise": " O aditivo entrou na análise da Bíblia de Bolso.",
           "vigente": " O aditivo já vale para a campanha, e quem contribuiu foi avisado."}.get(after, "")
    flash("Aditivo assinado." + nxt + ("" if mailed else " Não conseguimos mandar a cópia por e-mail agora; ela fica nesta página."))
    return redirect(url_for("fund_sign.receipt", sid=row["id"], feito=1), code=303)


@bp.get("/campanhas/<int:cid>/aditivo/termo.txt")
@login_required
def sign_text(cid):
    user = current_user()
    db, camp, g, c, amend = _sign_load(cid, user)
    rev = revision(db, amend)
    v = fund_sign.version(db, rev["contract_version_id"])
    body = (f"Aditivo ao {fund_sign.KINDS['campanha'].lower()}, versão {v['number']}, revisão {rev['revision']} da campanha\n"
            f"Código do texto (SHA-256): {rev['doc_sha256']}\n\nO que muda:\n"
            + "\n".join(f"- {line}" for line in rev["snapshot"].get("aditivo", {}).get("mudancas", []))
            + f"\n\n{rev['doc_text']}\n")
    resp = fund_sign.make_response(body)
    resp.headers["Content-Type"] = "text/plain; charset=utf-8"
    resp.headers["Content-Disposition"] = f'attachment; filename="aditivo-da-campanha-{cid}-r{rev["revision"]}.txt"'
    resp.headers["Cache-Control"] = "no-store"
    return resp


# ───────── o que mudou (público como a página da campanha)
@bp.get("/campanhas/<int:cid>/mudancas")
@bp.get("/campanhas/<int:cid>-<slug>/mudancas")
def changes(cid, slug=None):
    import fund_page
    db, user = get_db(), current_user()
    camp, team = fund_page.visible_or_404(db, cid, user)
    if fund_page.mode_for(camp, team) != "full" or not camp["revision"]:
        abort(404)
    path = changes_path(camp)
    if request.path != path:
        return redirect(path, code=301)
    rows = history(db, cid)
    signers = {}
    for h in rows:
        if h["kind"] == "aditivo" and h["revision"]:
            signers[h["id"]] = [{"name": fund_page.public_name(s["full_name"]), "role": (s["role_title"] or "").lower(), "at": s["signed_at"],
                                 "code": s["verify_code"]}
                                for s in db.execute("""SELECT s.* FROM fund_revisions r JOIN fund_signatures s ON s.id IN (r.sig1_id, r.sig2_id)
                                                       WHERE r.campaign_id=? AND r.revision=? ORDER BY s.n""", (cid, h["revision"]))]
    resp = current_app.make_response(render_template("fund_changes.html", camp=camp, team=team, rows=rows, signers=signers,
                                                     path=fund_page.path_of(camp), when=fund_sign.when, step_name=fcamp.STEP_NAME))
    resp.headers["X-Robots-Tag"] = "noindex"
    if team or user:
        resp.headers["Cache-Control"] = "private, no-store"
    return resp


# ───────── análise do site
def review_count(db):
    return db.execute("SELECT count(*) FROM fund_amendments WHERE status='em_analise'").fetchone()[0]


def review_rows(db):
    out = []
    for r in db.execute("""SELECT a.*, c.title, c.slug, g.name AS g_name FROM fund_amendments a JOIN fund_campaigns c ON c.id=a.campaign_id
                           JOIN groups g ON g.id=c.group_id WHERE a.status='em_analise' ORDER BY a.status_at, a.id""").fetchall():
        out.append(dict(_row(r), title=r["title"], g_name=r["g_name"]))
    return out


@bp.route("/ademir/arrecadacao/aditivos/<int:aid>", methods=["GET", "POST"])
@admin_required
def admin_review(aid):
    """Um aditivo na fila do site: a comparação, o termo, quem assinou, aprovar ou devolver com motivo."""
    import fund_states as fst
    db, user = get_db(), current_user()
    amend = amendment(db, aid)
    if amend is None or not amend["revision"]:
        abort(404)
    camp = fcamp.campaign(db, amend["campaign_id"])
    g, c = fcamp.church_of(db, camp["group_id"])
    errors, reason = {}, ""
    if request.method == "POST":
        action = request.form.get("acao")
        if action not in ("aprovar", "devolver"):
            abort(400)
        reason = " ".join((request.form.get("reason") or "").split())[:REASON_MAX]
        try:
            apply(db, aid, action, user, revision=request.form.get("visto", type=int), reason=reason)
        except Refused as e:
            errors["reason" if action == "devolver" and len(reason) < REASON_MIN else "_"] = e.text
        else:
            flash("Aditivo aprovado: já vale para a campanha, e quem contribuiu foi avisado." if action == "aprovar" else
                  "Aditivo devolvido com o motivo. A campanha continua como estava.")
            return redirect(url_for("fund_states.admin_queue"), code=303)
        amend = amendment(db, aid)
        camp = fcamp.campaign(db, amend["campaign_id"])
    rev = revision(db, amend)
    sig1, sig2 = fst.signatures(db, rev)
    resp = render_template("admin_fund_amend.html", amend=amend, camp=camp, grp=g, rev=rev, sig1=sig1, sig2=sig2, errors=errors, reason=reason,
                           cmp=compare(current_plan(db, camp), amend["proposal"]), label=label, when=fund_sign.when,
                           summary=fst.summary(rev["snapshot"], False), subnav=fundraising.subnav("fila"), cpf_masked=fund_sign.cpf_masked,
                           block=force_block(db, camp, amend) if amend["status"] == "em_analise" else "")
    return fund_sign._no_store((resp, 422 if errors else 200))


@bp.app_template_global("fund_amend_counts")
def _counts_global(cid):
    return counts(get_db(), cid)
