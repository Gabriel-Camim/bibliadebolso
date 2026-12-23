"""Arrecadação, etapa 14: a prestação de contas (seções 6.6 e 9.11 da proposta e final/contas.html).

O que existe nesta etapa
  - Comprovantes (fund_expenses): a tesouraria da igreja (só ela; o dono do site age pelo /ademir) envia, por item do plano,
    pela reserva ou pela sobra, uma nota fiscal, um recibo ou uma foto da obra, com valor, data do pagamento, fornecedor,
    descrição e se o arquivo aparece na página. O arquivo fica em fund_files, como os orçamentos do assistente: PDF de até
    5 MB guardado como veio; foto (JPG, PNG ou WEBP, até 15 MB) decodificada e gravada de novo sem EXIF nem localização. A
    foto da obra mostra o andamento e não soma no comprovado. O CPF de fornecedor pessoa física não é guardado: a página diz
    "pessoa física, documento não exibido". Publicar o arquivo exige conferir que não há dado pessoal à mostra.
  - Comprovante tirado da conta pela tesouraria fica no registro (retirado, com motivo) e sai da soma. Arquivo denunciado
    entra no fluxo de denúncias da comunidade (community_reports, tipo comprovante_campanha, fila do dono do site em
    /ademir/comunidade): com o motivo "dados pessoais" sai do ar na hora; com os outros, com 3 denúncias, como publicações. O
    valor continua na conta enquanto a Bíblia de Bolso analisa.
  - Página pública /campanhas/<id>-<slug>/contas (e ?formato=csv): os três números (recebido, chegou à igreja, comprovado),
    a conta inteira, item por item com planejado, recebido (na ordem do plano, a mesma regra da barra e do painel) e
    comprovado, e os comprovantes. Arquivo não público fica fora da página e do CSV (o valor aparece).
  - Prazo e mínimo vêm do termo assinado (fotografia da revisão: contas_ate e minimo_comprovado_pct) e a tolerância, da
    versão da política que a campanha guardou. O comprovado é medido contra o que chegou à igreja (depois da taxa do site e,
    com a conciliação da etapa 15, das tarifas da Stripe lidas no extrato).
  - Situação das contas: nao_se_aplica (nada a comprovar), em_dia, atrasada (prazo vencido sem o mínimo) e concluida.
    Atrasada bloqueia o envio de nova campanha da igreja (fund_campaigns.prerequisites) e aparece no painel e em
    /ademir/arrecadacao/contas. Passada a tolerância, o dono do site recebe um aviso (WhatsApp, notify.queue), uma vez.
  - concluida (fund_states, ação concluir, do sistema): só encerrada, com o mínimo comprovado e, quando entrou mais que a
    meta, com o que foi feito da sobra escrito pela tesouraria. Roda depois de cada comprovante e no agendador.
  - Avisos: campanha_contas_prazo para a tesouraria 15 e 3 dias antes, no dia e atrasada, uma vez cada (fund_notice_log),
    com e-mail na fila de fund_refunds; campanha_contas para quem contribuiu com conta, uma linha por campanha por dia em
    que a igreja publicou comprovantes (quem deixou de acompanhar fica de fora).

Fica para depois: prestação parcial a cada partial_every_days em campanhas longas, perguntas sobre os gastos, conferência
das contas pela Bíblia de Bolso e ofertas fora do site (etapa 19).
Valores em centavos; datas de calendário AAAA-MM-DD (Brasília); instantes em segundos UTC.
"""
import csv
import hashlib
import io
import re
import secrets
import time
import unicodedata
from datetime import date, timedelta

from flask import Blueprint, Response, abort, current_app, flash, redirect, render_template, request, url_for

import fund_campaigns as fcamp
import fund_connect
import fund_page
import fund_sign
import fundraising
import staff
from accounts import _is_owner, admin_required, current_user, login_required
from core import get_db

bp = Blueprint("fund_proofs", __name__)

KINDS = (("nota", "Nota fiscal"), ("recibo", "Recibo"), ("foto", "Foto da obra"))
KIND_NAME = dict(KINDS)
SEND_STATES = ("aberta", "pausada", "encerrada", "concluida")          # quando a tesouraria pode enviar
DUE_STATES = ("aberta", "pausada", "encerrada")                         # contas que ainda correm prazo
PUBLIC_STATES = fund_page.INDEXABLE
REPORT_KIND = "comprovante_campanha"
REPORT_REASONS = {"dados_pessoais": "Dados pessoais à mostra (CPF, endereço, telefone, assinatura)",
                  "falso": "Comprovante falso ou de outra coisa", "outro": "Outro motivo"}
HIDE_NOW = ("dados_pessoais",)
DESC_MIN, DESC_MAX = 3, 140
SUPPLIER_MIN, SUPPLIER_MAX = 2, 80
REASON_MIN, REASON_MAX = 10, 300
NOTE_MAX = 600
AMOUNT_MAX = 100_000_000
PDF_MAX = fcamp.QUOTE_MAX_BYTES
IMAGE_MAX = fcamp.PHOTO_MAX_BYTES
IMAGE_EDGE = 2400                 # lado maior da foto gravada: a nota continua legível
SOON_DAYS = 15                    # o painel destaca o prazo a partir daqui
NOTICE_STEPS = (("contas15", 15), ("contas3", 3), ("contas0", 0))
BATCH = 300                       # campanhas por rodada do agendador; a rodada seguinte continua de onde esta parou
CURSOR_KEY = "contas_cursor"      # fund_settings: o id da última campanha que o agendador viu

staff.LOG_TEXT.update({"comprovante_publicado": "publicou um comprovante na prestação de contas",
                       "comprovante_retirado": "tirou um comprovante da prestação de contas",
                       "contas_sobra": "escreveu o que foi feito da sobra de uma campanha"})


def init(db):
    db.executescript("""
        -- Um comprovante da prestação de contas. Nada é apagado: tirado da conta fica 'retirado', com quem, quando e por
        -- quê. hidden=1 é o arquivo tirado do ar por denúncia (o valor continua na conta). supplier_doc: CNPJ formatado,
        -- 'pf' (pessoa física: o CPF não é guardado) ou vazio.
        CREATE TABLE IF NOT EXISTS fund_expenses (
            id INTEGER PRIMARY KEY AUTOINCREMENT, campaign_id INTEGER NOT NULL, group_id INTEGER NOT NULL,
            bucket TEXT NOT NULL DEFAULT 'item' CHECK(bucket IN ('item','reserva','sobra')), plan_item_id INTEGER,
            kind TEXT NOT NULL CHECK(kind IN ('nota','recibo','foto')), amount_cents INTEGER NOT NULL DEFAULT 0 CHECK(amount_cents >= 0),
            paid_on TEXT NOT NULL, supplier TEXT NOT NULL DEFAULT '', supplier_doc TEXT NOT NULL DEFAULT '',
            description TEXT NOT NULL DEFAULT '', file_id TEXT NOT NULL, public INTEGER NOT NULL DEFAULT 1,
            no_personal INTEGER NOT NULL DEFAULT 0, hidden INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'publicado' CHECK(status IN ('publicado','retirado')),
            nonce TEXT NOT NULL DEFAULT '', created_by INTEGER, created INTEGER NOT NULL,
            removed_by INTEGER, removed_at INTEGER, remove_reason TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX IF NOT EXISTS fund_expenses_campaign ON fund_expenses(campaign_id, status, plan_item_id);
        CREATE UNIQUE INDEX IF NOT EXISTS fund_expenses_nonce ON fund_expenses(campaign_id, nonce) WHERE nonce != '';
    """)
    have = {r[1] for r in db.execute("PRAGMA table_info(fund_campaigns)")}
    if "surplus_note" not in have:          # o que a igreja fez com a sobra, escrito pela tesouraria (aparece nas contas)
        db.execute("ALTER TABLE fund_campaigns ADD COLUMN surplus_note TEXT NOT NULL DEFAULT ''")


def _now():
    return int(time.time())


def _today():
    """Hoje em Brasília (à parte, para os testes mudarem o dia só da prestação de contas)."""
    return fcamp.today()


def money(cents, short=False):
    return fundraising.money(cents, short)


def _date(iso):
    d = fcamp.parse_date(iso or "")
    return d if isinstance(d, date) else None


# ───────── as regras da campanha (congeladas no termo)
def rules(db, camp):
    """{deadline (date ou None), min_pct, grace_days}. Prazo e mínimo da fotografia assinada; tolerância da política que a
    campanha guardou. Sem revisão (nunca enviada), a política em vigor. Depois do encerramento, o prazo conta do dia em que
    a campanha encerrou (proof_due, gravado por fund_close)."""
    pol = (fundraising.policy_version(db, camp["policy_version_id"]) if camp.get("policy_version_id") else None) or fundraising.policy(db)
    snap = None
    if camp.get("revision"):
        snap = db.execute("""SELECT json_extract(snapshot_json, '$.regras.contas_ate') AS until,
                                    json_extract(snapshot_json, '$.politica.minimo_comprovado_pct') AS pct
                             FROM fund_revisions WHERE campaign_id=? AND revision=?""", (camp["id"], camp["revision"])).fetchone()
    deadline = _date(snap["until"]) if snap and snap["until"] else fcamp.proof_until(camp, pol)
    if camp.get("proof_due"):          # etapa 17: encerrada, o prazo conta do dia do encerramento (fund_close)
        deadline = _date(camp["proof_due"]) or deadline
    pct = int(snap["pct"]) if snap and snap["pct"] is not None else int(pol["proof_min_pct"])
    return {"deadline": deadline, "min_pct": pct, "grace_days": int(pol.get("late_grace_days") or 0)}


def money_of(db, cid):
    """A conta do dinheiro da campanha (a mesma do painel, etapa 13), no ambiente atual."""
    import fund_give
    import fund_panel
    rows = [r for r in fund_panel.donation_rows(db, cid) if r["livemode"] == fund_give.live()]
    return fund_panel.ledger(rows)


def expenses(db, cid, removed=False):
    sql = "SELECT * FROM fund_expenses WHERE campaign_id=?" + ("" if removed else " AND status='publicado'")
    return [dict(r) for r in db.execute(sql + " ORDER BY paid_on, id", (cid,))]


def status_of(camp, net, proven, rule, today=None):
    """nao_se_aplica, em_dia, atrasada ou concluida."""
    today = today or _today()
    if camp["status"] == "concluida":
        return "concluida"
    if camp["status"] not in DUE_STATES or net <= 0:
        return "nao_se_aplica"
    if rule["deadline"] and today > rule["deadline"] and not enough(net, proven, rule["min_pct"]):
        return "atrasada"
    return "em_dia"


def need_of(net, pct):
    """Quanto precisa estar comprovado: pct% do que chegou, arredondado para cima ao centavo."""
    return -(-net * pct // 100) if net > 0 else 0


def enough(net, proven, pct):
    return net > 0 and proven >= need_of(net, pct)


def summary(db, camp, today=None, led=None, items=None, rows=None):
    """Tudo o que as telas mostram da prestação de contas de uma campanha."""
    import fund_panel
    today = today or _today()
    led = led or money_of(db, camp["id"])
    rows = expenses(db, camp["id"]) if rows is None else rows
    items = fund_page.items_of(db, camp["id"]) if items is None else items
    rule = rules(db, camp)
    net = led["after_fee"]
    proven = sum(e["amount_cents"] for e in rows)
    docs = [e for e in rows if e["kind"] != "foto"]
    plan = fund_panel.plan(items, camp["reserve_cents"], led["kept"])
    by_item = {}
    for e in rows:
        key = e["plan_item_id"] if e["bucket"] == "item" else e["bucket"]
        by_item.setdefault(key, []).append(e)
    lines = []
    for it, p in zip(items, plan["rows"]):
        mine = by_item.get(it["id"], [])
        lines.append({"key": it["id"], "label": it["label"], "n": it["position"], "planned": p["planned"], "got": p["got"],
                      "proven": sum(e["amount_cents"] for e in mine), "rows": mine})
    if camp["reserve_cents"]:
        mine = by_item.get("reserva", [])
        lines.append({"key": "reserva", "label": "Reserva para imprevistos", "n": None, "planned": camp["reserve_cents"],
                      "got": plan["rows"][-1]["got"] if plan["rows"] else 0, "proven": sum(e["amount_cents"] for e in mine), "rows": mine})
    extra = by_item.get("sobra", [])
    surplus = {"got": plan["extra"], "proven": sum(e["amount_cents"] for e in extra), "rows": extra}
    for line in lines:
        line["n_photos"] = sum(1 for e in line["rows"] if e["kind"] == "foto")
        line["n_docs"] = len(line["rows"]) - line["n_photos"]
        line["missing"] = max(0, line["planned"] - line["proven"])
        line["pct_got"] = fund_panel.pct(line["got"], line["planned"])
        line["pct_proven"] = min(100, fund_panel.pct(line["proven"], line["planned"]))
    state = status_of(camp, net, proven, rule, today)
    need = need_of(net, rule["min_pct"])
    deadline = rule["deadline"]
    days = (deadline - today).days if deadline else None
    last = max((e["created"] for e in rows), default=None)
    return {"led": led, "net": net, "proven": proven, "missing": max(0, net - proven), "need": need, "short": max(0, need - proven),
            "enough": enough(net, proven, rule["min_pct"]), "pct": min(100, fund_panel.pct(proven, net)) if net else 0,
            "min_pct": rule["min_pct"], "deadline": deadline, "days": days, "grace": rule["grace_days"], "state": state,
            "late_days": -days if state == "atrasada" and days is not None else 0,
            "past_grace": state == "atrasada" and days is not None and -days > rule["grace_days"],
            "soon": state == "em_dia" and net > 0 and days is not None and 0 <= days <= SOON_DAYS,
            "items": lines, "surplus": surplus, "n_docs": len(docs), "n_photos": len(rows) - len(docs), "rows": rows, "last": last,
            "over_goal": bool(camp["goal_cents"]) and led["kept"] > camp["goal_cents"]}


def late_for_group(db, group_id, skip=None):
    """As campanhas da igreja com as contas atrasadas: [(campanha, resumo)]. É o que bloqueia nova campanha."""
    out = []
    for r in db.execute(f"""SELECT * FROM fund_campaigns WHERE group_id=? AND status IN ({','.join('?' * len(DUE_STATES))})
                            AND revision>0 AND id!=? ORDER BY id""", (group_id, *DUE_STATES, skip or 0)).fetchall():
        camp = dict(r)
        rule = rules(db, camp)
        if not rule["deadline"] or _today() <= rule["deadline"]:
            continue
        s = summary(db, camp)
        if s["state"] == "atrasada":
            out.append((camp, s))
    return out


def prerequisite(db, g, camp=None):
    """O item "Prestação de contas em dia" da lista Antes de começar (fund_campaigns.prerequisites)."""
    late = late_for_group(db, g["id"], skip=camp["id"] if camp else None)
    if not late:
        return {"key": "contas", "title": "Prestação de contas das campanhas anteriores em dia", "ok": True, "who": "tesouraria",
                "who_text": "Quem resolve: a tesouraria da igreja", "detail": "Nenhuma campanha com contas atrasadas."}
    c, s = late[0]
    more = f" e mais {len(late) - 1}" if len(late) > 1 else ""
    return {"key": "contas", "title": "Prestação de contas atrasada", "ok": False, "who": "tesouraria", "bad": True,
            "who_text": "Quem resolve: a tesouraria da igreja",
            "detail": f"A campanha “{c['title']}”{more} passou do prazo de {s['deadline']:%d/%m/%Y} sem os comprovantes de pelo menos "
                      f"{s['min_pct']}% do que chegou. Faltam {money(s['short'])}. Sem isso, a igreja não envia campanha nova.",
            "action": (url_for("fund_proofs.team_page", cid=c["id"]), "Enviar os comprovantes")}


# ───────── concluir (fund_states, ação concluir)
def conclusion_block(db, camp):
    """Por que a campanha encerrada ainda não conclui, ou ''."""
    s = summary(db, camp)
    if s["net"] <= 0:
        return "Nada chegou à igreja nesta campanha: não há contas a apresentar."
    if not s["enough"]:
        return (f"Faltam {money(s['short'])} em comprovantes para chegar a {s['min_pct']}% do que chegou à igreja "
                f"({money(s['need'])} de {money(s['net'])}).")
    if s["over_goal"] and not (camp.get("surplus_note") or "").strip():
        return "Entrou mais que a meta. Escreva o que foi feito com a sobra antes de concluir."
    return ""


def try_conclude(db, cid):
    """Conclui a campanha encerrada que já tem o que a política pede. Fora de transação. Devolve True se concluiu."""
    import fund_states
    camp = fcamp.campaign(db, cid)
    if camp is None or camp["status"] != "encerrada":
        return False
    try:
        fund_states.apply(db, cid, "concluir", None)
        return True
    except fund_states.Refused:
        return False


# ───────── o arquivo
def _file_name(upload, ext):
    base = re.sub(r"[^A-Za-z0-9._ -]+", "", unicodedata.normalize("NFKD", upload.filename or "").encode("ascii", "ignore").decode())
    base = re.sub(r"\.[A-Za-z0-9]{1,5}$", "", base).strip(" .-_")[:60] or "comprovante"
    return f"{base}.{ext}"


def read_file(upload):
    """(bytes, mime, extensão) do arquivo enviado, ou levanta ValueError com a frase para a tela. PDF como veio; foto
    decodificada e gravada de novo em WebP, sem EXIF e sem localização."""
    if upload is None or not upload.filename:
        raise ValueError("Escolha a foto ou o PDF do comprovante.")
    raw = upload.read(IMAGE_MAX + 1)
    if not raw:
        raise ValueError("Escolha a foto ou o PDF do comprovante.")
    if raw.startswith(b"%PDF-"):
        if len(raw) > PDF_MAX:
            raise ValueError(f"O PDF passa de {PDF_MAX // 1024 // 1024} MB. Envie um arquivo menor.")
        return raw, "application/pdf", "pdf"
    image = raw.startswith((b"\xff\xd8\xff", b"\x89PNG\r\n\x1a\n")) or (raw[:4] == b"RIFF" and raw[8:12] == b"WEBP")
    if not image:
        raise ValueError("Envie o comprovante em PDF, JPG, PNG ou WEBP.")
    if len(raw) > IMAGE_MAX:
        raise ValueError(f"A foto passa de {IMAGE_MAX // 1024 // 1024} MB. Envie uma menor.")
    import social
    try:
        done = social._process_image(raw, IMAGE_EDGE)
    except ValueError as err:
        raise ValueError(str(err))
    if done is None:
        raise ValueError("Envie o comprovante em PDF, JPG, PNG ou WEBP.")
    return done[0], "image/webp", "webp"


# ───────── formulário da tesouraria
def buckets(camp, items):
    """As opções de "Item do plano": [(valor, texto)]."""
    out = [(str(i["id"]), f"{i['position']}. {i['label']}") for i in items]
    if camp["reserve_cents"]:
        out.append(("reserva", "Reserva para imprevistos"))
    out.append(("sobra", "Sobra (o que passou da meta)"))
    return out


def supplier_doc(text):
    """('CNPJ formatado' | 'pf' | '', erro). O CPF de pessoa física não é guardado."""
    digits = re.sub(r"[.\-/\s]", "", (text or "").upper())
    if not digits:
        return "", ""
    if re.fullmatch(r"\d{11}", digits):
        return "pf", ""
    cnpj = fund_connect.clean_cnpj(digits)
    if cnpj:
        return fund_connect.show_cnpj(cnpj), ""
    return "", "Confira o CNPJ (14 números). Para pessoa física, o CPF não aparece na página."


def read_form(form, camp, items, today=None):
    """(valores, erros) do formulário Adicionar comprovante."""
    today = today or _today()
    v = {"kind": form.get("kind") or "nota", "amount": (form.get("amount") or "").strip()[:20], "paid_on": (form.get("paid_on") or "").strip()[:12],
         "bucket": form.get("bucket") or "", "supplier": fcamp.one_line(form.get("supplier"), SUPPLIER_MAX),
         "doc": (form.get("doc") or "").strip()[:24], "description": fcamp.one_line(form.get("description"), DESC_MAX),
         "public": form.get("public") == "1", "no_personal": form.get("no_personal") == "1", "nonce": (form.get("nonce") or "")[:40]}
    err = {}
    if v["kind"] not in KIND_NAME:
        err["kind"] = "Escolha o tipo do comprovante."
    photo = v["kind"] == "foto"
    cents = fundraising.parse_money(v["amount"])
    if photo:
        cents = 0 if cents in ("", None) else cents
        if cents:
            err["amount"] = "A foto da obra não soma no comprovado. Deixe o valor em branco ou envie a nota ou o recibo."
    elif cents in ("", None) or cents <= 0:
        err["amount"] = "Escreva o valor pago, como 2.940,00."
    elif cents > AMOUNT_MAX:
        err["amount"] = "Confira o valor."
    v["cents"] = cents if isinstance(cents, int) else 0
    day = fcamp.parse_date(v["paid_on"])
    if not isinstance(day, date):
        err["paid_on"] = "Escreva a data " + ("da foto" if photo else "do pagamento") + ", como 08/01/2027."
    elif day > today:
        err["paid_on"] = "A data não pode ser depois de hoje."
    elif day.year < 2000:
        err["paid_on"] = "Confira o ano."
    v["day"] = day if isinstance(day, date) else None
    choices = dict(buckets(camp, items))
    if v["bucket"] not in choices:
        err["bucket"] = "Escolha o item do plano."
    if not photo and len(v["supplier"]) < SUPPLIER_MIN:
        err["supplier"] = "Escreva quem recebeu o pagamento."
    doc, problem = supplier_doc(v["doc"])
    v["supplier_doc"] = doc
    if problem:
        err["doc"] = problem
    if len(v["description"]) < DESC_MIN:
        err["description"] = "Diga o que foi pago, como “Vigas, 2º de 3 lotes”."
    if v["public"] and not v["no_personal"]:
        err["no_personal"] = "Confira o arquivo e marque esta caixa, ou desmarque “Mostrar o arquivo”."
    return v, err


def publish(db, camp, user, v, blob, now=None):
    """Grava o comprovante e o arquivo. Dentro de uma transação. Devolve o id, ou None se o mesmo envio já foi gravado."""
    now = now or _now()
    if v["nonce"] and db.execute("SELECT 1 FROM fund_expenses WHERE campaign_id=? AND nonce=?", (camp["id"], v["nonce"])).fetchone():
        return None
    data, mime, ext = blob["data"], blob["mime"], blob["ext"]
    fid = secrets.token_urlsafe(12)
    db.execute("INSERT INTO fund_files(id,campaign_id,mime,name,size,sha256,data,uploaded_by,created) VALUES(?,?,?,?,?,?,?,?,?)",
               (fid, camp["id"], mime, blob["name"] if blob.get("name") else f"comprovante.{ext}", len(data), hashlib.sha256(data).hexdigest(),
                data, user["id"], now))
    bucket = v["bucket"] if v["bucket"] in ("reserva", "sobra") else "item"
    item = int(v["bucket"]) if bucket == "item" else None
    cur = db.execute("""INSERT INTO fund_expenses(campaign_id,group_id,bucket,plan_item_id,kind,amount_cents,paid_on,supplier,supplier_doc,
                        description,file_id,public,no_personal,nonce,created_by,created) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                     (camp["id"], camp["group_id"], bucket, item, v["kind"], v["cents"], v["day"].isoformat(), v["supplier"], v["supplier_doc"],
                      v["description"], fid, int(v["public"]), int(v["no_personal"]), v["nonce"], user["id"], now))
    eid = cur.lastrowid
    fundraising.audit(db, user, "comprovante_publicado", {"id": eid, "tipo": v["kind"], "valor": v["cents"], "publico": v["public"]},
                      group_id=camp["group_id"], campaign_id=camp["id"])
    staff.log(db, camp["group_id"], user, "comprovante_publicado")
    published_notice(db, camp, user, now)
    return eid


# ───────── avisos
def published_notice(db, camp, actor, now=None):
    """campanha_contas: uma linha por campanha por dia de Brasília para quem contribuiu com conta (contribuição paga no
    ambiente atual; quem deixou de acompanhar a campanha fica de fora). Dentro da transação da gravação."""
    import fund_give
    import fund_notices
    import fund_talk
    now = now or _now()
    day = fund_talk.day_of(now)
    if not fund_notices._once(db, camp, f"contas:{day}", now):
        return 0
    actor_id = actor["id"] if actor else 0
    db.execute("""INSERT INTO notifications(user_id,kind,actor_id,ref,created)
                  SELECT DISTINCT d.user_id, 'campanha_contas', NULL, ?, ? FROM fund_donations d JOIN users u ON u.id=d.user_id AND u.disabled=0
                  WHERE d.campaign_id=? AND d.livemode=? AND d.status='paid' AND d.user_id IS NOT NULL AND d.user_id!=?
                  AND NOT EXISTS (SELECT 1 FROM fund_follows f WHERE f.campaign_id=d.campaign_id AND f.user_id=d.user_id AND f."on"=0)""",
               (camp["id"], now, camp["id"], fund_give.live(), actor_id))
    told = [r[0] for r in db.execute("SELECT user_id FROM notifications WHERE kind='campanha_contas' AND ref=? AND created=?", (camp["id"], now))]
    fund_notices._forget(told)
    db.execute("UPDATE fund_notice_log SET people=? WHERE campaign_id=? AND key=?", (len(told), camp["id"], f"contas:{day}"))
    return len(told)


PRAZO_SUBJECT = {"contas15": "Faltam 15 dias para os comprovantes da campanha {t}",
                 "contas3": "Faltam 3 dias para os comprovantes da campanha {t}",
                 "contas0": "Hoje é o último dia para os comprovantes da campanha {t}",
                 "contas_atrasada": "Comprovantes atrasados na campanha {t}"}


def _deadline_mail(db, camp, key, s, ids):
    import fund_give
    import fund_refunds
    title = camp["title"]
    lines = {"contas15": f"Faltam 15 dias para a igreja apresentar os comprovantes da campanha “{title}”.",
             "contas3": f"Faltam 3 dias para a igreja apresentar os comprovantes da campanha “{title}”.",
             "contas0": f"Hoje é o último dia para a igreja apresentar os comprovantes da campanha “{title}”.",
             "contas_atrasada": f"O prazo dos comprovantes da campanha “{title}” acabou em {s['deadline']:%d/%m/%Y}."}[key]
    body = [lines, f"Chegaram {money(s['net'])} à igreja e há {money(s['proven'])} comprovados. O termo pede pelo menos {s['min_pct']}% "
                   f"({money(s['need'])}): faltam {money(s['short'])}.",
            "Enquanto as contas estiverem atrasadas, a igreja não envia campanha nova." if key == "contas_atrasada" else
            "Sem as contas no prazo, a página mostra o atraso e a igreja não envia campanha nova.",
            f"Envie os comprovantes: {fund_sign._base_url()}{url_for('fund_proofs.team_page', cid=camp['id'])}"]
    for p in fund_refunds._people(db, ids):
        if fund_sign.email_ok(p["email"]):
            hello = f"Olá, {fund_give.first_name(p['name'])}." if fund_give.first_name(p["name"]) else "Olá."
            fund_refunds.queue_mail(db, f"{key}-{camp['id']}", p["email"], PRAZO_SUBJECT[key].format(t=title[:60]),
                                    "\n\n".join([hello] + body + ["Bíblia de Bolso"]))


def deadline_step(days):
    """A chave do aviso de prazo para quantos dias faltam (None: longe demais)."""
    if days is None:
        return None
    if days < 0:
        return "contas_atrasada"
    for key, limit in reversed(NOTICE_STEPS):
        if days <= limit:
            return key
    return None


KEYS = tuple(k for k, _ in NOTICE_STEPS) + ("contas_atrasada",)


def tick(db, now=None):
    """Agendador (dentro de /loja/tarefas): conclui as encerradas que já têm o mínimo, manda os avisos de prazo (uma vez
    cada) e avisa o dono do site do que passou da tolerância. {'concluidas', 'avisos', 'tolerancia'}.
    Vê até BATCH campanhas por rodada, a partir de onde a rodada anterior parou (CURSOR_KEY); ao chegar ao fim, volta ao
    começo. Assim todas passam pelo agendador, por mais campanhas que haja, e cada rodada custa o mesmo."""
    import fund_notices
    import notify
    now = now or _now()
    from datetime import datetime
    today = datetime.fromtimestamp(now, fundraising.BRT).date()
    out = {"concluidas": 0, "avisos": 0, "tolerancia": 0}
    horizon = (today + timedelta(days=NOTICE_STEPS[0][1])).isoformat()
    start = _cursor(db)
    rows = _due(db, horizon, start, BATCH)
    if len(rows) < BATCH and start:                     # chegou ao fim: volta ao começo, sem passar de onde começou
        rows += _due(db, horizon, 0, BATCH - len(rows), upto=start)
    queued = False
    last = start
    try:
        for r in rows:
            camp = dict(r)
            last = camp["id"]                           # uma campanha que falha não segura as outras na rodada seguinte
            if camp["status"] == "encerrada" and not conclusion_block(db, camp) and try_conclude(db, camp["id"]):
                out["concluidas"] += 1
                continue
            s = summary(db, camp, today=today)
            if s["net"] <= 0 or s["enough"]:
                continue
            key = deadline_step(s["days"])
            if key is None:
                continue
            with db:
                for earlier in KEYS[:KEYS.index(key)]:      # o que ficou para trás (o agendador parou) não sai atrasado
                    fund_notices._once(db, camp, earlier, now)
                if fund_notices._once(db, camp, key, now, cents=s["missing"]):
                    log = db.execute("SELECT id FROM fund_notice_log WHERE campaign_id=? AND key=?", (camp["id"], key)).fetchone()["id"]
                    ids = fund_notices.team(db, camp, "tesouraria")
                    fund_notices._notify_each(db, ids, "campanha_contas_prazo", camp["id"], ref2=log, now=now)
                    _deadline_mail(db, camp, key, s, ids)
                    out["avisos"] += 1
                    queued = True
                # Uma vez só (a chave no fund_notice_log); a campanha continua no agendador para concluir depois.
                if s["past_grace"] and fund_notices._once(db, camp, "contas_tolerancia", now, cents=s["missing"]):
                    church = db.execute("SELECT name FROM groups WHERE id=?", (camp["group_id"],)).fetchone()
                    notify.queue(db, "campanha_contas_atrasada",
                                 f"Contas atrasadas há {s['late_days']} dias na campanha “{camp['title'][:80]}”, da "
                                 f"{(church['name'] if church else 'igreja')[:60]}: faltam {money(s['short'])} em comprovantes. "
                                 "Veja em /ademir/arrecadacao/contas.")
                    out["tolerancia"] += 1
    finally:
        with db:
            fundraising._set(db, CURSOR_KEY, str(last))
    if queued:
        import fund_refunds
        fund_refunds._send_soon(db)
    return out


def _cursor(db):
    raw = fundraising._setting(db, CURSOR_KEY, "0")
    return int(raw) if str(raw).isdigit() else 0


def _due(db, horizon, after, limit, upto=None):
    """As campanhas que correm prazo de contas (encerradas, ou com o prazo a menos de 15 dias), de id maior que `after`
    (e até `upto`, na volta ao começo), em ordem de id."""
    top = " AND c.id<=?" if upto is not None else ""
    return db.execute(f"""SELECT c.* FROM fund_campaigns c JOIN fund_revisions r ON r.campaign_id=c.id AND r.revision=c.revision
                          WHERE c.status IN ({','.join('?' * len(DUE_STATES))})
                          AND (c.status='encerrada' OR COALESCE(NULLIF(c.proof_due,''), json_extract(r.snapshot_json, '$.regras.contas_ate')) <= ?)
                          AND c.id>?{top} ORDER BY c.id LIMIT ?""",
                      (*DUE_STATES, horizon, after, *([upto] if upto is not None else []), limit)).fetchall()


# ───────── quem vê
def can_send(db, camp, user):
    """Só a tesouraria da igreja envia (o responsável pela página tem); o dono do site não."""
    return bool(user) and not _is_owner(user) and staff.can(db, camp["group_id"], user, "tesouraria")


def public_or_404(cid, slug=None):
    """(db, user, campanha, é da equipe) para a página de contas: o público vê as campanhas no ar, encerradas e concluídas;
    a equipe (e o dono do site), também nos outros estados depois de abrir."""
    db, user = get_db(), current_user()
    camp, team = fund_page.visible_or_404(db, cid, user)
    if fund_page.mode_for(camp, team) != "full":
        abort(404)
    if camp["status"] not in PUBLIC_STATES and not (team and camp["published_at"]):
        abort(404)
    return db, user, camp, team


def contas_path(camp):
    return fund_page.path_of(camp) + "/contas"


def _file_public(e):
    return e["public"] and not e["hidden"] and e["status"] == "publicado"


def file_url(camp, e):
    return url_for("fund_proofs.file", cid=camp["id"], eid=e["id"])


def church_of(name):
    return name if (name or "").lower().startswith("igreja") else f"igreja {name}"


def state_text(camp, s):
    """(tom, frase) do topo da página de contas e da página da campanha, com as datas."""
    if s["state"] == "concluida":
        at = fund_page._when(camp["status_at"])
        n = s["n_docs"]
        if not n or s["net"] <= 0:
            return ("ok", f"Contas apresentadas em {at}.")
        return ("ok", f"Contas apresentadas em {at}: {n} {'comprovante cobre' if n == 1 else 'comprovantes cobrem'} {s['pct']}% do que "
                      "chegou à igreja.")
    if s["state"] == "atrasada":
        import fund_close
        end = fund_close.closed_day(camp) or _date(camp["ends_on"])
        until = f" recebidos até {end:%d/%m/%Y}" if end else ""
        return ("bad", f"A igreja ainda não apresentou comprovantes de {money(s['missing'], True)}{until}. "
                       f"O prazo era {s['deadline']:%d/%m/%Y}.")
    if not s["deadline"]:
        return None
    min_text = f"pelo menos {s['min_pct']}% do que chegou a ela"
    if camp["status"] in ("aberta", "pausada"):
        end = _date(camp["ends_on"])
        return ("info", "Contas parciais. A campanha está aberta" + (f" até {end:%d/%m/%Y}" if end else "") +
                f", e a igreja tem até {s['deadline']:%d/%m/%Y} para comprovar {min_text}.")
    if camp["status"] == "encerrada":
        import fund_close
        day = fund_close.closed_day(camp)
        when = f" em {day:%d/%m/%Y}" if day else ""
        return ("info", f"A campanha encerrou{when}. A igreja tem até {s['deadline']:%d/%m/%Y} para comprovar {min_text}.")
    return None


def page_bits(db, camp, items=None, term=None, today=None):
    """O que a página da campanha (etapa 7) mostra da prestação de contas: {url, line, note, items}. Sem ir ao banco à toa:
    load() já traz quantos comprovantes há (n_expenses); a conta do dinheiro só é lida quando a frase precisa dela
    (concluída, ou prazo vencido)."""
    if camp["status"] not in PUBLIC_STATES:
        return None
    today = today or _today()
    count = camp.get("n_expenses")
    rows = expenses(db, camp["id"]) if count is None or count else []
    until = (term or {}).get("proof_until") if term is not None else rules(db, camp)["deadline"]
    late_check = camp["status"] in DUE_STATES and until and today > until
    note = None
    if camp["status"] == "concluida" or late_check:
        s = summary(db, camp, today=today, items=items, rows=rows)
        if s["state"] in ("atrasada", "concluida"):
            note = state_text(camp, s)
    per_item = {}
    for e in rows:
        key = e["plan_item_id"] if e["bucket"] == "item" else e["bucket"]
        line = per_item.setdefault(key, {"proven": 0, "rows": []})
        line["proven"] += e["amount_cents"]
        line["rows"].append(e)
    docs = [e for e in rows if e["kind"] != "foto"]
    text = ""
    if docs:
        noun = "comprovante" if len(docs) == 1 else "comprovantes"
        text = f"{money(sum(e['amount_cents'] for e in docs), True)} já comprovados com {len(docs)} {noun}."
    return {"url": contas_path(camp), "line": text, "note": note, "items": per_item}


@bp.app_template_global("fund_proofs_for")
def proofs_for(ids):
    """Para as listas de campanhas encerradas (página da igreja): {id: {url, n, when}} numa consulta."""
    ids = [int(i) for i in ids if i]
    if not ids:
        return {}
    db = get_db()
    marks = ",".join("?" * len(ids))
    out = {}
    for r in db.execute(f"""SELECT c.id, c.slug, c.title, (SELECT count(*) FROM fund_expenses e WHERE e.campaign_id=c.id AND e.status='publicado'
                                   AND e.kind!='foto') AS n FROM fund_campaigns c WHERE c.id IN ({marks})""", ids):
        out[r["id"]] = {"url": contas_path(r), "n": r["n"]}
    return out


def report_snippet(db, eid):
    """(trecho, link) de um arquivo de comprovante denunciado, para a fila do dono do site (moderation.admin_reports)."""
    row = db.execute("""SELECT e.id, e.kind, e.description, e.supplier, e.amount_cents, e.hidden, c.id AS cid, c.slug, c.title
                        FROM fund_expenses e JOIN fund_campaigns c ON c.id=e.campaign_id WHERE e.id=?""", (eid,)).fetchone()
    if row is None:
        return "", ""
    camp = {"id": row["cid"], "slug": row["slug"], "title": row["title"]}
    text = f"{KIND_NAME[row['kind']]} · {row['supplier'] or row['description']} · {money(row['amount_cents'])} · campanha “{row['title']}”"
    if row["hidden"]:
        text += " (arquivo fora do ar)"
    return text, url_for("fund_proofs.file", cid=row["cid"], eid=row["id"])


# ───────── telas
def _no_index(resp):
    resp.headers["X-Robots-Tag"] = "noindex"
    return resp


def doc_line(e):
    """'CNPJ 98.765.432/0001-10 · 10/12/2026 · 4.200 telhas' ou com 'Pessoa física, documento não exibido'."""
    parts = []
    if e["supplier_doc"] == "pf":
        parts.append("Pessoa física, documento não exibido")
    elif e["supplier_doc"]:
        parts.append(f"CNPJ {e['supplier_doc']}")
    d = _date(e["paid_on"])
    if d:
        parts.append(f"{d:%d/%m/%Y}")
    if e["description"]:
        parts.append(e["description"])
    return " · ".join(parts)


def day_text(iso):
    d = _date(iso)
    return f"{d:%d/%m/%Y}" if d else ""


def context(db, camp, team, user):
    s = summary(db, camp)
    reported = set()
    if user:
        reported = {r[0] for r in db.execute("SELECT target_id FROM community_reports WHERE kind=? AND reporter_id=?", (REPORT_KIND, user["id"]))}
    led = s["led"]
    return dict(camp=camp, c=camp, s=s, team=team, user=user, led=led, note=state_text(camp, s), path=fund_page.path_of(camp),
                contas_url=contas_path(camp), money=money, when=fund_page._when, kind_name=KIND_NAME, doc_line=doc_line, day_text=day_text,
                file_public=_file_public, file_url=lambda e: file_url(camp, e), reasons=REPORT_REASONS, reported=reported,
                can_send=can_send(db, camp, user), fee_text=fundraising.pct_text(camp["fee_bps"]) if camp["fee_bps"] is not None else "",
                count_text=fund_page.count_text(led["n_kept"]), indexable=camp["status"] in PUBLIC_STATES and not camp["g_hidden"],
                share=fund_page.share_item(camp, fund_page.progress([], camp["goal_cents"], 0, led["kept"], led["n_kept"])),
                church=church_of(camp["g_name"]), outcome=_outcome(db, camp))


def _outcome(db, camp):
    """Etapa 17: a sobra e a falta pelo termo, depois do encerramento (fund_close). None com a campanha no ar."""
    if camp["status"] not in ("encerrada", "concluida"):
        return None
    import fund_close
    out = fund_close.outcome(db, camp)
    return dict(out, text=fund_close.outcome_text(out))


@bp.get("/campanhas/<int:cid>/contas")
@bp.get("/campanhas/<int:cid>-<slug>/contas")
def page(cid, slug=None):
    db, user, camp, team = public_or_404(cid, slug)
    path = contas_path(camp)
    if request.path != path:
        query = request.query_string.decode("utf-8", "ignore")
        return redirect(path + ("?" + query if query else ""), code=301)
    if request.args.get("formato") == "csv":
        return _csv(db, camp)
    ctx = context(db, camp, team, user)
    resp = current_app.make_response(render_template("fund_proofs.html", **ctx))
    if team or user:
        resp.headers["Cache-Control"] = "private, no-store"
    if not ctx["indexable"]:
        _no_index(resp)
    return resp


CSV_HEAD = ("item", "tipo", "data_do_pagamento", "fornecedor", "documento_do_fornecedor", "descricao", "valor_brl", "arquivo")


def _csv(db, camp):
    """A planilha aberta das contas: um comprovante por linha. Arquivo só quando é público e está no ar."""
    import fund_panel
    s = summary(db, camp)
    base = fund_page.base_url() or request.host_url.rstrip("/")
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(CSV_HEAD)
    groups = [(f"{i['n']}. {i['label']}" if i["n"] else i["label"], i["rows"]) for i in s["items"]] + [("Sobra", s["surplus"]["rows"])]
    for label, rows in groups:
        for e in rows:
            doc = "pessoa física" if e["supplier_doc"] == "pf" else e["supplier_doc"]
            w.writerow([fund_panel._cell(label), KIND_NAME[e["kind"]], e["paid_on"], fund_panel._cell(e["supplier"]), doc,
                        fund_panel._cell(e["description"]), fund_panel._brl(e["amount_cents"]),
                        base + file_url(camp, e) if _file_public(e) else ""])
    resp = Response("\ufeff" + out.getvalue(), mimetype="text/csv",
                    headers={"Content-Disposition": f"attachment; filename=campanha-{camp['id']}-contas.csv"})
    return _no_index(resp)


@bp.get("/campanhas/<int:cid>/contas/<int:eid>/arquivo")
def file(cid, eid):
    """O arquivo de um comprovante. Público quando a igreja deixou, não foi tirado do ar e a campanha está no ar; senão, só
    para a equipe da campanha e o dono do site."""
    db, user = get_db(), current_user()
    camp = fund_page.load(db, cid)
    if camp is None or camp["g_city"] is None:
        abort(404)
    e = db.execute("SELECT * FROM fund_expenses WHERE id=? AND campaign_id=?", (eid, cid)).fetchone()
    if e is None:
        abort(404)
    public = (_file_public(e) and camp["status"] in PUBLIC_STATES and fund_sign.module_visible(db, user)
              and not camp["g_hidden"])
    if not public:
        import fund_panel
        if not user or not (_is_owner(user) or fund_panel.viewer(db, camp, user) is not None or can_send(db, camp, user)):
            abort(404)
    row = db.execute("SELECT mime, name, data FROM fund_files WHERE id=? AND campaign_id=?", (e["file_id"], cid)).fetchone()
    if row is None:
        abort(404)
    resp = fcamp._media_response(row["data"], row["mime"])
    resp.headers["Cache-Control"] = "private, max-age=300" if public else "private, no-store"
    disposition = "attachment" if row["mime"] == "application/pdf" else "inline"
    resp.headers["Content-Disposition"] = f'{disposition}; filename="{row["name"]}"'
    resp.headers["X-Robots-Tag"] = "noindex"
    return resp


@bp.post("/campanhas/<int:cid>/contas/<int:eid>/denunciar")
def report(cid, eid):
    """Denúncia de um arquivo de comprovante, pelo fluxo da comunidade (community_reports). "Dados pessoais à mostra" tira
    o arquivo do ar na hora; os outros motivos, com 3 denúncias. O dono do site decide em /ademir/comunidade."""
    db, user, camp, team = public_or_404(cid)
    back = contas_path(camp) + f"#comprovante-{eid}"
    if not user:
        return redirect(url_for("accounts.login", next=contas_path(camp)), code=303)
    e = db.execute("SELECT * FROM fund_expenses WHERE id=? AND campaign_id=? AND status='publicado'", (eid, cid)).fetchone()
    if e is None or not e["public"]:
        abort(404)
    reason = request.form.get("reason")
    if reason not in REPORT_REASONS:
        flash("Escolha o motivo da denúncia.")
        return redirect(back, code=303)
    note = " ".join((request.form.get("note") or "").split())[:300]
    import moderation
    with db:
        cur = db.execute("INSERT OR IGNORE INTO community_reports(kind,target_id,reporter_id,reason,note,created) VALUES(?,?,?,?,?,?)",
                         (REPORT_KIND, eid, user["id"], reason, note, _now()))
        fresh = cur.rowcount > 0
        if fresh:
            moderation.after_report(db, REPORT_KIND, eid)
            if reason in HIDE_NOW:
                db.execute("UPDATE fund_expenses SET hidden=1 WHERE id=? AND hidden=0", (eid,))
                db.execute("UPDATE community_reports SET outcome='auto' WHERE kind=? AND target_id=? AND resolved=0", (REPORT_KIND, eid))
            fundraising.audit(db, user, "comprovante_denuncia", {"id": eid, "reason": reason}, group_id=camp["group_id"], campaign_id=cid)
    if not fresh:
        flash("Você já denunciou este arquivo. A Bíblia de Bolso vai analisar.")
    elif reason in HIDE_NOW:
        flash("Obrigado por avisar. O arquivo saiu do ar enquanto a Bíblia de Bolso analisa.")
    else:
        flash("Denúncia recebida. A Bíblia de Bolso vai analisar.")
    return redirect(back, code=303)


def _team_load(cid):
    import fund_refunds
    db, user, camp, g = fund_refunds._treasury_or_404(cid)
    full = fund_page.load(db, cid)
    if full["status"] not in SEND_STATES + ("suspensa",) and not full["published_at"]:
        abort(404)
    return db, user, full, g


def team_context(db, camp, user, values=None, errors=None):
    items = fund_page.items_of(db, camp["id"])
    s = summary(db, camp, items=items)
    removed = [e for e in expenses(db, camp["id"], removed=True) if e["status"] == "retirado"]
    return dict(camp=camp, c=camp, s=s, items=items, choices=buckets(camp, items), kinds=KINDS, v=values or {"kind": "nota", "public": True},
                err=errors or {}, removed=removed, open=camp["status"] in SEND_STATES, money=money, when=fund_page._when, doc_line=doc_line,
                kind_name=KIND_NAME, file_url=lambda e: file_url(camp, e), contas_url=contas_path(camp), nonce=secrets.token_urlsafe(12),
                day_text=day_text,
                today=_today(), note=state_text(camp, s), block=conclusion_block(db, camp) if camp["status"] == "encerrada" else "",
                limits={"pdf": PDF_MAX // 1024 // 1024, "image": IMAGE_MAX // 1024 // 1024}, desc_max=DESC_MAX, supplier_max=SUPPLIER_MAX,
                reason_min=REASON_MIN, reason_max=REASON_MAX, note_max=NOTE_MAX)


def _team_response(html, status=200):
    resp = current_app.make_response((html, status))
    resp.headers["Cache-Control"] = "private, no-store"
    return _no_index(resp)


@bp.route("/campanhas/<int:cid>/comprovantes", methods=["GET", "POST"])
@login_required
def team_page(cid):
    """A tesouraria envia e tira comprovantes e escreve o que foi feito da sobra."""
    db, user, camp, g = _team_load(cid)
    if request.method == "GET":
        return _team_response(render_template("fund_proofs_team.html", **team_context(db, camp, user)))
    action = request.form.get("acao") or "publicar"
    back = url_for("fund_proofs.team_page", cid=cid)
    if action == "retirar":
        return _remove(db, camp, user, back)
    if action == "sobra":
        text = fcamp.clean(request.form.get("surplus_note"), NOTE_MAX)
        if camp["status"] == "concluida" and not text.strip() and summary(db, camp)["over_goal"]:
            # Como em _remove: a conclusão pediu esse texto; apagá-lo deixaria as contas sem a explicação da sobra.
            flash("A campanha já está concluída e passou da meta. O texto da sobra fica nas contas: corrija-o, mas não o apague.")
            return redirect(back + "#sobra", code=303)
        with db:
            db.execute("UPDATE fund_campaigns SET surplus_note=? WHERE id=?", (text, cid))
            fundraising.audit(db, user, "contas_sobra", {"texto": text}, group_id=camp["group_id"], campaign_id=cid)
            staff.log(db, camp["group_id"], user, "contas_sobra")
        done = try_conclude(db, cid)
        flash("Campanha concluída: as contas foram apresentadas." if done else "Texto da sobra salvo.")
        return redirect(back + "#sobra", code=303)
    if camp["status"] not in SEND_STATES:
        abort(409)
    items = fund_page.items_of(db, cid)
    v, err = read_form(request.form, camp, items)
    blob = None
    if not err:
        upload = request.files.get("file")
        try:
            data, mime, ext = read_file(upload)
            blob = {"data": data, "mime": mime, "ext": ext, "name": _file_name(upload, ext)}
        except ValueError as no:
            err["file"] = str(no)
    if err:
        if "file" not in err:
            err["file_again"] = "Escolha o arquivo de novo: por segurança, o navegador não guarda o arquivo depois de um erro."
        ctx = team_context(db, camp, user, v, err)
        return _team_response(render_template("fund_proofs_team.html", **ctx), 400)
    with db:
        eid = publish(db, camp, user, v, blob)
    if eid is None:
        flash("Este comprovante já estava publicado.")
        return redirect(back, code=303)
    done = try_conclude(db, cid)
    flash("Comprovante publicado. " + ("Com ele, a campanha está concluída: as contas foram apresentadas." if done else
                                       "Quem contribuiu recebe um aviso no sino (uma vez por dia)."))
    return redirect(back + f"#comprovante-{eid}", code=303)


def _remove(db, camp, user, back):
    eid = request.form.get("id", type=int)
    e = db.execute("SELECT * FROM fund_expenses WHERE id=? AND campaign_id=? AND status='publicado'", (eid, camp["id"])).fetchone()
    if e is None:
        abort(404)
    reason = fcamp.one_line(request.form.get("motivo"), REASON_MAX)
    if len(reason) < REASON_MIN:
        flash(f"Escreva o motivo com pelo menos {REASON_MIN} letras. Ele fica no registro.")
        return redirect(back + f"#comprovante-{eid}", code=303)
    if camp["status"] == "concluida" and e["amount_cents"]:
        s = summary(db, camp)
        if s["net"] > 0 and s["proven"] - e["amount_cents"] < s["need"]:
            flash("A campanha já está concluída. Sem este comprovante, as contas ficariam abaixo do mínimo: envie o certo antes de tirar este.")
            return redirect(back + f"#comprovante-{eid}", code=303)
    with db:
        db.execute("UPDATE fund_expenses SET status='retirado', removed_by=?, removed_at=?, remove_reason=? WHERE id=? AND status='publicado'",
                   (user["id"], _now(), reason, eid))
        fundraising.audit(db, user, "comprovante_retirado", {"id": eid, "motivo": reason}, group_id=camp["group_id"], campaign_id=camp["id"])
        staff.log(db, camp["group_id"], user, "comprovante_retirado")
    flash("Comprovante tirado da conta. Ele fica no registro, com o motivo.")
    return redirect(back, code=303)


# ───────── /ademir/arrecadacao/contas
def late_count(db):
    """Campanhas com as contas atrasadas (para o número do submenu)."""
    return len(_admin_rows(db, only_late=True))


def _admin_rows(db, only_late=False):
    out = []
    today = _today()
    late_sql = " AND COALESCE(NULLIF(c.proof_due,''), json_extract(r.snapshot_json, '$.regras.contas_ate')) < ?" if only_late else ""
    for r in db.execute(f"""SELECT c.*, g.name AS g_name, g.slug AS g_slug FROM fund_campaigns c JOIN groups g ON g.id=c.group_id
                            JOIN fund_revisions r ON r.campaign_id=c.id AND r.revision=c.revision
                            WHERE c.status IN ({','.join('?' * len(DUE_STATES))}) AND c.revision>0{late_sql} ORDER BY c.id""",
                        (*DUE_STATES, *([today.isoformat()] if only_late else []))).fetchall():
        camp = dict(r)
        rule = rules(db, camp)
        if only_late and (not rule["deadline"] or today <= rule["deadline"]):
            continue
        s = summary(db, camp, today=today)
        if s["state"] == "nao_se_aplica" or (only_late and s["state"] != "atrasada"):
            continue
        out.append((camp, s))
    return out


@bp.get("/ademir/arrecadacao/contas")
@admin_required
def admin_page():
    """Prestação de contas no /ademir: atrasadas primeiro (as que passaram da tolerância em destaque), as que correm prazo,
    as concluídas há pouco e os arquivos denunciados que esperam decisão."""
    db = get_db()
    rows = _admin_rows(db)
    late = sorted([x for x in rows if x[1]["state"] == "atrasada"], key=lambda x: -x[1]["late_days"])
    running = sorted([x for x in rows if x[1]["state"] == "em_dia"], key=lambda x: (x[1]["days"] is None, x[1]["days"] or 0))
    done = db.execute("""SELECT c.id, c.slug, c.title, c.status_at, g.name AS g_name FROM fund_campaigns c JOIN groups g ON g.id=c.group_id
                         WHERE c.status='concluida' ORDER BY c.status_at DESC LIMIT 20""").fetchall()
    reports = db.execute("""SELECT r.target_id, count(*) AS n, group_concat(DISTINCT r.reason) AS reasons, max(r.created) AS last,
                                   e.campaign_id, e.description, e.hidden, c.title, c.slug FROM community_reports r
                            JOIN fund_expenses e ON e.id=r.target_id JOIN fund_campaigns c ON c.id=e.campaign_id
                            WHERE r.kind=? AND r.resolved=0 GROUP BY r.target_id ORDER BY last DESC LIMIT 50""", (REPORT_KIND,)).fetchall()
    resp = current_app.make_response(render_template(
        "admin_fund_proofs.html", subnav=fundraising.subnav("contas"), late=late, running=running, done=done, reports=reports,
        money=money, when=fund_page._when, contas_path=contas_path, reasons=REPORT_REASONS))
    return _no_index(resp)
