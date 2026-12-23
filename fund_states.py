"""Arrecadação, etapa 6: estados da campanha, as duas assinaturas e a fila do site.

O que existe nesta etapa
  - A máquina de estados é uma TABELA (TRANSITIONS, logo abaixo): cada linha diz a ação, de que estados ela sai, para onde
    vai, quem pode fazer e em que etapa do plano ela passa a valer. apply() é a única porta: confere o estado, quem pede e a
    condição da ação, faz o efeito e muda o estado na mesma transação, com a troca condicionada ao estado e à revisão lidos
    (duas pessoas ao mesmo tempo: só uma passa). Tudo vai para fund_audit.
  - "Enviar para assinatura" congela a revisão N da campanha (fund_revisions): a versão da política, a taxa (padrão ou da
    categoria, mais o fixo e o teto), se precisa de segunda assinatura e de análise (com os motivos), a fotografia JSON da
    campanha (meta, itens, sobra, falta, prazo, regras) e o termo da campanha já preenchido, a partir da versão vigente do
    termo de campanha (fund_sign). A revisão congelada não muda mais (gatilho no banco). Política nova vale só para envios
    novos.
  - Primeira assinatura: o responsável pela página. Segunda: outra pessoa da equipe com Tesouraria, conta com mais de 30 dias
    e e-mail, quando a política pede (sempre ou acima de um valor). As duas usam fund_sign.sign() sobre o mesmo texto e a mesma
    fotografia; a segunda passa forbid_users com quem assinou a primeira.
  - Mudar a campanha pelo assistente depois do envio desfaz o envio quando o conteúdo mudou de fato: a campanha volta a
    rascunho e a revisão fica "invalidada". As assinaturas ficam no registro (só inclusão), mas não valem para a próxima.
  - Fila do site em /ademir/arrecadacao/fila: a campanha como vai ficar, o termo assinado, os sinais de risco, aprovar ou
    devolver com motivo. A decisão leva a revisão que o dono viu: se a campanha mudou no meio, não vale.
  - Agendamento: aprovada (ou assinada, quando a política não pede análise), a campanha fica "agendada" até opens_at (na
    hora, ou às 00:00 de Brasília do dia escolhido). Abre pelo agendador (tick(), dentro de /loja/tarefas) e também na hora
    de um acesso da equipe. Não abre com o módulo desligado, com "Parar tudo", com a igreja suspensa, sem a conta da Stripe
    pronta ou com o prazo vencido: fica agendada e a tela diz o motivo.
  - E-mails de aviso pelo envio do projeto (fund_sign._send_mail, Resend): o responsável deve assinar, a tesouraria deve
    confirmar, foi para análise, aprovada, devolvida, abriu, e a assinatura deixou de valer. O sino dos mesmos avisos e o
    anúncio da campanha nova estão em fund_notices (etapa 10).

  - Etapa 16 (fund_moderation): pausa automática (denúncias, cadastro na Stripe, contas atrasadas) e a volta sozinha,
    retomada, suspensão (da campanha ou da igreja inteira, com motivo), liberação para o estado anterior e retirada do ar,
    pelas mesmas apply() e tabela. A equipe não retoma uma pausa automática.
  - Etapa 17 (fund_close): encerrar pelo agendador no fim do prazo (23:59:59 de Brasília) e ao bater a meta, quando a campanha
    escolheu "encerrar"; pela equipe antes do prazo, com motivo. Os aditivos ficam em fund_amend (tabela própria): a campanha
    continua no estado em que está, com a revisão anterior, até as duas assinaturas.

Valores em centavos, instantes em segundos UTC, datas de calendário em AAAA-MM-DD (Brasília).
"""
import json
import sqlite3
import time
from collections import namedtuple
from datetime import date, datetime, time as dtime

from flask import Blueprint, abort, flash, redirect, render_template, request, session, url_for

import fund_campaigns as fcamp
import fund_connect
import fund_sign
import fundraising
import staff
from accounts import _is_owner, admin_required, current_user, login_required
from core import client_ip, get_db

bp = Blueprint("fund_states", __name__)

BRT = fundraising.BRT
REASON_MIN, REASON_MAX = 10, 600
PAUSE_MAX = 200
COSIGNER_MIN_DAYS = 30

# ───────── os estados
STATES = {   # chave: (nome curto, frase para a equipe)
    "rascunho": ("Rascunho", "A equipe está preparando a campanha."),
    "aguarda_responsavel": ("Aguardando a assinatura do responsável", "O responsável pela página precisa assinar o termo."),
    "aguarda_tesouraria": ("Aguardando a confirmação da tesouraria", "Alguém da tesouraria precisa confirmar o termo."),
    "em_analise": ("Em análise", "A Bíblia de Bolso está analisando a campanha."),
    "agendada": ("Agendada", "A campanha está aprovada e abre na data marcada."),
    "aberta": ("Aberta", "A campanha está no ar e recebe contribuições."),
    "pausada": ("Pausada", "A campanha está no ar, mas não recebe contribuições."),
    "encerrada": ("Encerrada", "A campanha terminou. Falta a prestação de contas."),
    "concluida": ("Concluída", "A campanha terminou e as contas foram apresentadas."),
    "suspensa": ("Suspensa", "A Bíblia de Bolso suspendeu a campanha enquanto analisa."),
    "retirada": ("Retirada do ar", "A Bíblia de Bolso tirou a campanha do ar."),
    "cancelada": ("Cancelada", "A equipe cancelou a campanha antes de abrir."),
}
SIGNING = ("aguarda_responsavel", "aguarda_tesouraria")
BEFORE_OPEN = ("rascunho",) + SIGNING + ("em_analise", "agendada")
LIVE = ("aberta", "pausada")
FINAL = ("concluida", "retirada", "cancelada")

# ───────── a tabela de transições
# who: equipe (responsável pela página ou permissão arrecadação; o dono do site não), responsavel (o dono da página, 1ª
# assinatura), tesouraria (2ª assinatura, outra pessoa), assina (responsável ou tesouraria que assinaria agora), dono_site,
# sistema (agendador ou o próprio site). to: o estado de chegada; "*" quando depende da política congelada.
# stage: a etapa do plano (seção 14 da proposta) em que a ação passa a valer. Rodam as das etapas em READY_STAGES (a 6 e,
# com a prestação de contas, concluir na 14); as outras estão na tabela para que os estados existam desde já, e apply()
# recusa com o código "futura".
T = namedtuple("T", "action sources to who stage label")
TRANSITIONS = (
    T("enviar", ("rascunho",), "aguarda_responsavel", ("equipe",), 6, "Enviar para assinatura"),
    T("assinar_responsavel", ("aguarda_responsavel",), "*", ("responsavel",), 6, "Assinar como responsável"),
    T("assinar_tesouraria", ("aguarda_tesouraria",), "*", ("tesouraria",), 6, "Confirmar como tesouraria"),
    T("voltar_rascunho", SIGNING, "rascunho", ("equipe", "assina"), 6, "Voltar ao rascunho"),
    T("aprovar", ("em_analise",), "agendada", ("dono_site",), 6, "Aprovar"),
    T("devolver", ("em_analise",), "rascunho", ("dono_site",), 6, "Devolver para ajuste"),
    T("abrir", ("agendada",), "aberta", ("sistema",), 6, "Abrir"),
    T("cancelar", BEFORE_OPEN, "cancelada", ("equipe",), 6, "Cancelar a campanha"),
    T("pausar", ("aberta",), "pausada", ("equipe",), 6, "Pausar as contribuições"),
    T("retomar", ("pausada",), "aberta", ("equipe",), 6, "Retomar as contribuições"),
    T("concluir", ("encerrada",), "concluida", ("sistema",), 14, "Concluir com as contas apresentadas"),
    # Etapa 16 (moderação, em fund_moderation): a pausa automática (denúncias, cadastro na Stripe, contas atrasadas) e a volta
    # sozinha quando o cadastro ou as contas se resolvem; a retomada, a suspensão, a liberação e a retirada pelo dono do site.
    # A pausa por denúncias também vale para a campanha que a equipe já tinha pausado (assim a equipe não a retoma sozinha).
    T("pausa_automatica", LIVE, "pausada", ("sistema",), 16, "Pausa automática (Stripe, denúncias, contas atrasadas)"),
    T("retomada_automatica", ("pausada",), "aberta", ("sistema",), 16, "Volta sozinha (cadastro ou contas em dia)"),
    T("retomar_site", ("pausada",), "aberta", ("dono_site",), 16, "Retomar as contribuições (Bíblia de Bolso)"),
    T("suspender", ("agendada", "aberta", "pausada", "encerrada", "concluida"), "suspensa", ("dono_site",), 16, "Suspender"),
    T("liberar", ("suspensa",), "*", ("dono_site",), 16, "Liberar a suspensão (volta ao estado anterior)"),
    T("retirar", tuple(s for s in STATES if s not in ("retirada", "cancelada")), "retirada", ("dono_site",), 16, "Retirar do ar"),
    # Etapa 17 (fund_close): o agendador encerra no fim do prazo e, quando a campanha escolheu, ao bater a meta; a equipe
    # encerra antes do prazo com motivo. Os aditivos (meta, plano, sobra, falta, prazo) não mudam o estado da campanha: têm a
    # tabela deles em fund_amend.AMEND_TRANSITIONS.
    T("encerrar", LIVE, "encerrada", ("equipe", "sistema"), 17, "Encerrar (prazo, meta ou à mão)"),
)
BY_ACTION = {t.action: t for t in TRANSITIONS}
NOW_STAGE = 6
READY_STAGES = (6, 14, 16, 17)   # as etapas cujas ações já rodam (14: concluir, em fund_proofs; 16: moderação, em fund_moderation;
                                 # 17: encerrar, em fund_close)
AUTO_PAUSES = ("denuncias", "stripe", "contas")       # pause_kind da pausa automática ('' é a pausa da equipe)
LIBERABLE = ("agendada", "aberta", "pausada", "encerrada", "concluida")
TEAM_ACTIONS = ("voltar_rascunho", "cancelar", "pausar", "retomar", "encerrar")      # o que a tela da equipe pede por /estado

staff.LOG_TEXT.update({"arrecadacao_enviada": "enviou uma campanha para assinatura", "arrecadacao_volta": "voltou uma campanha para o rascunho",
                       "arrecadacao_cancelada": "cancelou uma campanha", "arrecadacao_pausada": "pausou as contribuições de uma campanha",
                       "arrecadacao_retomada": "retomou as contribuições de uma campanha",
                       "arrecadacao_assinou": "assinou o termo de uma campanha",
                       "arrecadacao_encerrada": "encerrou uma campanha antes do prazo"})


class Refused(Exception):
    """A ação não vale agora. code: estado, quem, condicao, futura, corrida. text: a frase para a tela."""

    def __init__(self, code, text):
        super().__init__(text)
        self.code = code
        self.text = text


def init(db):
    db.executescript("""
        -- Uma linha por envio para assinatura. O que foi congelado (fotografia, termo, política e taxa) não muda mais;
        -- só a situação da revisão e quem a fechou.
        CREATE TABLE IF NOT EXISTS fund_revisions (
            campaign_id INTEGER NOT NULL, revision INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'enviada' CHECK(status IN ('enviada','assinada','aprovada','devolvida','invalidada','cancelada')),
            snapshot_json TEXT NOT NULL, snapshot_sha256 TEXT NOT NULL, doc_text TEXT NOT NULL, doc_sha256 TEXT NOT NULL,
            doc_values TEXT NOT NULL DEFAULT '{}',
            contract_version_id INTEGER NOT NULL, policy_version_id INTEGER NOT NULL,
            fee_bps INTEGER NOT NULL, fee_fixed_cents INTEGER NOT NULL, fee_cap_cents INTEGER,
            cosigner INTEGER NOT NULL, review INTEGER NOT NULL, review_reasons TEXT NOT NULL DEFAULT '[]',
            sig1_id TEXT, sig2_id TEXT, sent_by INTEGER, sent_at INTEGER NOT NULL,
            closed_by INTEGER, closed_at INTEGER, close_reason TEXT NOT NULL DEFAULT '',
            PRIMARY KEY(campaign_id, revision)
        );
        CREATE TRIGGER IF NOT EXISTS fund_revisions_frozen BEFORE UPDATE ON fund_revisions
        WHEN NEW.snapshot_json IS NOT OLD.snapshot_json OR NEW.snapshot_sha256 IS NOT OLD.snapshot_sha256 OR NEW.doc_text IS NOT OLD.doc_text
             OR NEW.doc_values IS NOT OLD.doc_values
             OR NEW.doc_sha256 IS NOT OLD.doc_sha256 OR NEW.contract_version_id IS NOT OLD.contract_version_id
             OR NEW.policy_version_id IS NOT OLD.policy_version_id OR NEW.fee_bps IS NOT OLD.fee_bps
             OR NEW.fee_fixed_cents IS NOT OLD.fee_fixed_cents OR NEW.fee_cap_cents IS NOT OLD.fee_cap_cents
             OR NEW.cosigner IS NOT OLD.cosigner OR NEW.review IS NOT OLD.review OR NEW.sent_at IS NOT OLD.sent_at
             OR (OLD.sig1_id IS NOT NULL AND NEW.sig1_id IS NOT OLD.sig1_id) OR (OLD.sig2_id IS NOT NULL AND NEW.sig2_id IS NOT OLD.sig2_id)
        BEGIN SELECT RAISE(ABORT, 'revisao enviada da campanha nao muda'); END;
        CREATE TRIGGER IF NOT EXISTS fund_revisions_keep BEFORE DELETE ON fund_revisions
        BEGIN SELECT RAISE(ABORT, 'revisao enviada da campanha nao pode ser apagada'); END;
        CREATE INDEX IF NOT EXISTS fund_campaigns_status ON fund_campaigns(status, group_id);
    """)
    have = {r[1] for r in db.execute("PRAGMA table_info(fund_campaigns)")}
    for col, decl in (("sent_at", "INTEGER"), ("sent_by", "INTEGER"), ("status_at", "INTEGER"), ("prev_status", "TEXT NOT NULL DEFAULT ''"),
                      ("opens_at", "INTEGER"), ("published_at", "INTEGER"), ("pause_reason", "TEXT NOT NULL DEFAULT ''"),
                      ("fee_cap_cents", "INTEGER")):
        if col not in have:
            db.execute(f"ALTER TABLE fund_campaigns ADD COLUMN {col} {decl}")
    db.execute("CREATE INDEX IF NOT EXISTS fund_campaigns_due ON fund_campaigns(status, opens_at)")


def _now():
    return int(time.time())


def label(status):
    return STATES.get(status, (status, ""))[0]


# ───────── leitura
def revision(db, cid, n):
    row = db.execute("SELECT * FROM fund_revisions WHERE campaign_id=? AND revision=?", (cid, n)).fetchone() if n else None
    if row is None:
        return None
    out = dict(row)
    out["snapshot"] = json.loads(row["snapshot_json"])
    out["reasons"] = json.loads(row["review_reasons"] or "[]")
    out["values"] = json.loads(row["doc_values"] or "{}")
    return out


def doc_blocks(db, rev):
    """Os blocos do termo congelado para a tela (cláusulas e trechos preenchidos marcados), refeitos da versão publicada
    (que não muda) com os valores congelados. Se por algum motivo não baterem com o texto guardado, vale o texto guardado."""
    v = fund_sign.version(db, rev["contract_version_id"])
    text, blocks = fund_sign.render(v["body"], rev["values"]) if v else ("", [])
    if fund_sign.normalize(text) != rev["doc_text"]:
        _, blocks = fund_sign.render(rev["doc_text"], {})
    return blocks


def current_revision(db, camp):
    return revision(db, camp["id"], camp["revision"])


def signatures(db, rev):
    """(1ª, 2ª) assinaturas da revisão, ou None no lugar de quem ainda não assinou."""
    if rev is None:
        return None, None
    return (fund_sign.signature(db, rev["sig1_id"]) if rev["sig1_id"] else None,
            fund_sign.signature(db, rev["sig2_id"]) if rev["sig2_id"] else None)


def _name(db, uid):
    if not uid:
        return ""
    row = db.execute("""SELECT COALESCE(NULLIF(pr.display_name,''), u.name) AS name FROM users u
                        LEFT JOIN user_profiles pr ON pr.user_id=u.id WHERE u.id=?""", (uid,)).fetchone()
    return row["name"] if row else ""


def cosigners(db, g):
    """Quem pode fazer a segunda assinatura: equipe ativa com Tesouraria, que não é o responsável nem o dono do site, com
    conta de pelo menos 30 dias e e-mail. [{id, name, email}]"""
    out = []
    for r in db.execute(
            """SELECT u.*, COALESCE(NULLIF(pr.display_name,''), u.name) AS shown, r.perms FROM staff_members s
               JOIN staff_roles r ON r.id=s.role_id JOIN users u ON u.id=s.user_id AND u.disabled=0
               LEFT JOIN user_profiles pr ON pr.user_id=u.id
               WHERE s.group_id=? AND s.status='ativo' AND s.user_id!=? AND julianday('now') - julianday(u.created_at) >= ?
               ORDER BY s.created, s.user_id""", (g["id"], g["owner_id"] or 0, COSIGNER_MIN_DAYS)):
        if "tesouraria" in staff._split(r["perms"]) and not _is_owner(r) and fund_sign.email_ok(r["email"]):
            out.append({"id": r["id"], "name": r["shown"], "email": r["email"]})
    return out


def is_cosigner(db, g, user):
    return bool(user) and any(p["id"] == user["id"] for p in cosigners(db, g))


def allowed(db, who, camp, g, user):
    """A pessoa (ou o sistema, com user None) pode fazer uma ação com estes papéis."""
    if user is None:
        return "sistema" in who
    for role in who:
        if role == "equipe" and fcamp.can_edit(db, g, user):
            return True
        if role == "responsavel" and g["owner_id"] == user["id"]:
            return True
        if role == "tesouraria" and is_cosigner(db, g, user):
            return True
        if role == "assina" and (g["owner_id"] == user["id"] or is_cosigner(db, g, user)):
            return True
        if role == "dono_site" and _is_owner(user):
            return True
    return False


# ───────── o que o termo cobre
def content(db, camp, plan=None):
    """O que a equipe escreveu e que a assinatura cobre (só muda pelo assistente). Comparado com a fotografia congelada.
    plan: os itens propostos por um aditivo (etapa 17), no lugar dos gravados."""
    cid = camp["id"]
    items = []
    for it in (fcamp.plan_items(db, cid) if plan is None else plan):
        quote = db.execute("SELECT sha256 FROM fund_files WHERE id=?", (it["quote_id"],)).fetchone() if it["quote_id"] else None
        items.append({"posicao": it["position"], "nome": it["label"], "detalhe": it["detail"], "valor_centavos": it["planned_cents"],
                      "fornecedor": it["supplier"], "orcamento_sha256": quote["sha256"] if quote else None})
    cover = db.execute("SELECT sha256, alt_text, fx, fy FROM fund_photos WHERE campaign_id=? AND role='capa'", (cid,)).fetchone()
    gallery = [{"sha256": r["sha256"], "descricao": r["alt_text"]} for r in db.execute(
        "SELECT sha256, alt_text FROM fund_photos WHERE campaign_id=? AND role='galeria' ORDER BY position, created", (cid,))]
    return {
        "id": cid, "titulo": camp["title"], "categoria": camp["category"], "resumo": camp["summary"],
        "historia_sha256": fund_sign.sha256_text(camp["story"]),
        "capa": {"sha256": cover["sha256"], "descricao": cover["alt_text"], "foco": [round(cover["fx"], 3), round(cover["fy"], 3)]} if cover else None,
        "galeria": gallery, "criancas_nas_fotos": camp["has_minors"], "autorizacao_criancas": camp["minors_ok"],
        "meta_centavos": camp["goal_cents"], "reserva_centavos": camp["reserve_cents"], "itens": items,
        "sobra": camp["surplus_plan"], "falta_modo": camp["shortfall_mode"], "falta": camp["shortfall_plan"],
        "valores_sugeridos": camp["presets"], "inicio_modo": camp["start_mode"], "inicio": camp["starts_on"], "fim": camp["ends_on"],
        "ao_bater_meta": camp["on_goal"],
        "local": {"modo": camp["place_mode"], "rotulo": camp["place_label"], "lat": camp["lat"], "lng": camp["lng"], "aproximado": camp["place_approx"]},
        "conversa": camp["talk_on"], "aprovar_comentarios": camp["comments_review"], "avisar_seguidores": camp["announce"],
    }


def frozen_fee(pol, category):
    cat = (pol.get("categories") or {}).get(category) or {}
    bps = cat.get("fee_bps") if cat.get("fee_bps") is not None else pol["fee_bps"]
    return bps, pol["fee_fixed_cents"] or 0, pol.get("fee_cap_cents")


def fee_text(bps, fixed, cap):
    text = fundraising.pct_text(bps)
    if fixed:
        text += f" mais {fundraising.money(fixed)}"
    if cap:
        text += f", até {fundraising.money(cap)} por contribuição"
    return text


def review_reasons(db, camp, pol):
    """Por que a campanha vai para a análise do site, pela política congelada. [] quando não vai."""
    if pol["review"] == "todas":
        return ["A política pede análise de todas as campanhas."]
    if pol["review"] == "nenhuma":
        return []
    out = []
    n, _ = fcamp.nth_campaign(db, camp)
    if pol["review_first"] and n == 1:
        out.append("É a primeira campanha da igreja.")
    if (camp["goal_cents"] or 0) > pol["review_goal_above_cents"]:
        out.append(f"A meta passa de {fundraising.money(pol['review_goal_above_cents'], True)}.")
    if pol["review_person"] and camp["category"] == "pessoa":
        out.append("É uma campanha para uma pessoa ou família.")
    return out


def _lower_first(text):
    text = (text or "").strip().rstrip(".")
    return text[:1].lower() + text[1:]


def _br(iso):
    return fcamp.show_date(iso) if iso else ""


def document(db, camp, g, c, pol, version_row, number, items=None):
    """(texto final do termo, fotografia) da revisão number, com a política pol e a versão do termo version_row. items: os
    itens de um aditivo (etapa 17), no lugar dos gravados."""
    acc = fund_connect.account(db, g["id"]) or {}
    adh = fund_sign.adhesion_status(db, g["id"])["signed"]
    body = content(db, camp, items)
    bps, fixed, cap = frozen_fee(pol, camp["category"])
    cosign = fcamp.needs_cosigner(pol, camp)
    reasons = review_reasons(db, camp, pol)
    proof = fcamp.proof_until(camp, pol)
    legal = acc.get("legal_name") or g["name"]
    items = "; ".join(f"{i['posicao']}) {i['nome']}, {fundraising.money(i['valor_centavos'])}" for i in body["itens"])
    if camp["reserve_cents"]:
        items += f"; e reserva para imprevistos de {fundraising.money(camp['reserve_cents'])}"
    start = (f"em {_br(camp['starts_on'])}" if camp["start_mode"] == "data" else
             "assim que for aprovada pela Bíblia de Bolso" if reasons else "assim que o termo estiver assinado")
    shortfall = (_lower_first(camp["shortfall_plan"]) if camp["shortfall_mode"] == "outro" else "os itens do plano, na ordem indicada")
    values = {"igreja.nome": legal, "igreja.cnpj": acc.get("cnpj_text") or "", "campanha.titulo": camp["title"],
              "campanha.meta": fundraising.money(camp["goal_cents"]), "campanha.inicio": start, "campanha.fim": _br(camp["ends_on"]),
              "campanha.itens": items, "campanha.sobra": _lower_first(camp["surplus_plan"]), "campanha.falta": shortfall,
              "contas.data": proof.strftime("%d/%m/%Y") if proof else "", "contas.minimo": f"{pol['proof_min_pct']}%",
              "taxa": fee_text(bps, fixed, cap), "adesao.data": fund_sign.when(adh["signed_at"], "%d/%m/%Y") if adh else "",
              "termo.versao": version_row["number"]}
    text, _ = fund_sign.render(version_row["body"], values)
    snapshot = {
        "documento": "campanha", "revisao": number,
        "termo": {"id": version_row["id"], "versao": version_row["number"], "sha256": version_row["sha256"]},
        "igreja": {"id": g["id"], "slug": g["slug"], "nome": g["name"], "razao_social": legal, "cnpj": acc.get("cnpj_text") or "",
                   "cidade": c["city"], "uf": c["uf"], "adesao": adh["id"] if adh else None},
        "campanha": body,
        "politica": {"versao": pol["version"], "taxa_bps": bps, "taxa_fixa_centavos": fixed, "teto_taxa_centavos": cap,
                     "prazo_contas_dias": pol["proof_deadline_days"], "minimo_comprovado_pct": pol["proof_min_pct"],
                     "segunda_assinatura": pol["cosigner"], "segunda_assinatura_a_partir_centavos": pol["cosigner_above_cents"],
                     "analise": pol["review"]},
        "regras": {"segunda_assinatura": cosign, "analise": bool(reasons), "motivos_analise": reasons,
                   "contas_ate": proof.isoformat() if proof else None},
        "compromissos": fund_sign.commitments_of(version_row),
    }
    return text, snapshot, values


def summary(snapshot, signer=True):
    """O resumo em palavras simples, da fotografia congelada (o que a tela mostra antes do texto completo). signer: falar
    com quem assina ("Você assina"); senão, com quem só lê."""
    ch, cp, pol, rules = snapshot["igreja"], snapshot["campanha"], snapshot["politica"], snapshot["regras"]
    items = cp["itens"]
    parts = ", ".join(f"{_lower_first(i['nome'])} ({fundraising.money(i['valor_centavos'], True)})" for i in items)
    lines = [(f"Você assina em nome {fund_sign.of_church(ch['razao_social'])}" if signer else
              f"Quem assina fala em nome {fund_sign.of_church(ch['razao_social'])}") + ", que recebe o dinheiro na conta dela na Stripe.",
             f"A meta é {fundraising.money(cp['meta_centavos'], True)} em {len(items)} {'item' if len(items) == 1 else 'itens'}: {parts}."
             + (f" Mais {fundraising.money(cp['reserva_centavos'], True)} de reserva para imprevistos." if cp["reserva_centavos"] else "")]
    start = f"Começa em {_br(cp['inicio'])}" if cp["inicio_modo"] == "data" else (
        "Começa assim que a Bíblia de Bolso aprovar" if rules["analise"] else "Começa assim que o termo estiver assinado")
    lines.append(f"{start} e termina em {_br(cp['fim'])}.")
    first = _lower_first(items[0]["nome"]) if items else ""
    shortfall = (f"vai para {_lower_first(cp['falta'])}" if cp["falta_modo"] == "outro" else f"vai para os itens na ordem, {first} primeiro")
    lines.append(f"Se sobrar, o dinheiro vai para {_lower_first(cp['sobra'])}. Se faltar, {shortfall}.")
    if rules["contas_ate"]:
        lines.append(f"Até {_br(rules['contas_ate'])} a igreja publica na página as notas de pelo menos {pol['minimo_comprovado_pct']}% "
                     "do que chegou a ela.")
    lines.append("Reembolsos e contestações de cartão saem da conta da igreja. "
                 f"A taxa do site fica em {fee_text(pol['taxa_bps'], pol['taxa_fixa_centavos'], pol['teto_taxa_centavos'])} até o fim da campanha.")
    lines.append("A campanha não promete bênção, cura ou prosperidade em troca de contribuição. "
                 "Mudar meta, plano ou sobra exige um aditivo e aviso a quem contribuiu.")
    return lines


def changed(db, camp, rev):
    """O conteúdo da campanha não é mais o da revisão congelada."""
    return rev is None or fund_sign.canonical(content(db, camp)) != fund_sign.canonical(rev["snapshot"]["campanha"])


# ───────── abertura
def opens_at_for(camp, now):
    """Quando a campanha abre: na hora (aprovada) ou às 00:00 de Brasília do dia escolhido, o que vier depois."""
    if camp["start_mode"] == "data":
        day = fcamp.parse_date(camp["starts_on"])
        if isinstance(day, date):
            return max(now, int(datetime.combine(day, dtime(0, 0), BRT).timestamp()))
    return now


def open_block(db, camp):
    """Por que a campanha não abre agora (sem contar a hora), ou ''."""
    if not fundraising.is_open(db):
        return "A arrecadação está desligada no site."
    stop = fundraising.stopped(db)
    if stop is not None:
        return "A Bíblia de Bolso suspendeu todas as contribuições do site." + (f" Motivo: {stop.get('reason')}" if stop.get("reason") else "")
    acc = fund_connect.account(db, camp["group_id"])
    if acc and acc["status"] == "suspensa":
        return "A arrecadação da igreja está suspensa pela Bíblia de Bolso."
    if fund_connect.receiver(db, camp["group_id"], camp) is None:
        return "A conta da igreja na Stripe ainda não pode receber, ou falta o termo de adesão em dia."
    end = fcamp.parse_date(camp["ends_on"])
    if isinstance(end, date) and end < fcamp.today():
        return "O prazo da campanha já passou."
    return ""


# ───────── efeitos de cada ação (dentro da transação; devolvem o estado de chegada)
def _after_signatures(db, camp, rev, now, mails):
    db.execute("UPDATE fund_revisions SET status='assinada' WHERE campaign_id=? AND revision=?", (camp["id"], rev["revision"]))
    if rev["review"]:
        mails.append(("equipe", "para_analise"))
        return "em_analise"
    db.execute("UPDATE fund_campaigns SET opens_at=? WHERE id=?", (opens_at_for(camp, now), camp["id"]))
    mails.append(("equipe", "agendada"))
    return "agendada"


def _close_revision(db, camp, status, actor, now, reason):
    db.execute("UPDATE fund_revisions SET status=?, closed_by=?, closed_at=?, close_reason=? WHERE campaign_id=? AND revision=? AND status IN ('enviada','assinada')",
               (status, actor["id"] if actor else None, now, reason[:REASON_MAX], camp["id"], camp["revision"]))


def _guard_enviar(db, camp, g, actor, info):
    if info.get("edit_rev") is not None and info["edit_rev"] != camp["edit_rev"]:
        return "O rascunho mudou desde que você abriu a revisão. Confira de novo antes de enviar."
    c = info["church"]
    pol = fundraising.policy(db)
    errors = fcamp.check(db, camp, fcamp.plan_items(db, camp["id"]), fcamp.photos(db, camp["id"]), pol, g, c)
    missing = fcamp.missing_list(db, camp, g, actor, pol, errors, fcamp.prerequisites(db, g, actor, pol))
    if missing:
        n = len(missing)
        return f"Ainda falta{'m' if n > 1 else ''} {n} ponto{'s' if n > 1 else ''} para enviar. A lista está abaixo."
    if not pol["version"] or pol["fee_bps"] is None or not fundraising.is_open(db, pol):
        return "A Bíblia de Bolso ainda não ligou a arrecadação com a taxa definida."
    if fund_sign.current_version(db, "campanha") is None:
        return "A Bíblia de Bolso ainda não publicou o termo da campanha."
    return ""


def _do_enviar(db, camp, g, actor, now, info, mails):
    pol = fundraising.policy(db)
    v = fund_sign.current_version(db, "campanha")
    number = camp["revision"] + 1
    text, snapshot, values = document(db, camp, g, info["church"], pol, v, number)
    rules = snapshot["regras"]
    bps, fixed, cap = frozen_fee(pol, camp["category"])
    db.execute("""INSERT INTO fund_revisions(campaign_id,revision,snapshot_json,snapshot_sha256,doc_text,doc_sha256,doc_values,contract_version_id,
                  policy_version_id,fee_bps,fee_fixed_cents,fee_cap_cents,cosigner,review,review_reasons,sent_by,sent_at)
                  VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
               (camp["id"], number, fund_sign.canonical(snapshot), fund_sign.sha256_json(snapshot), fund_sign.normalize(text),
                fund_sign.sha256_text(text), fund_sign.canonical(values), v["id"], pol["version"], bps, fixed, cap, int(rules["segunda_assinatura"]),
                int(rules["analise"]), json.dumps(rules["motivos_analise"], ensure_ascii=False), actor["id"], now))
    db.execute("""UPDATE fund_campaigns SET revision=?, policy_version_id=?, fee_bps=?, fee_fixed_cents=?, fee_cap_cents=?,
                  contract_version_id=?, sent_at=?, sent_by=?, opens_at=NULL WHERE id=?""",
               (number, pol["version"], bps, fixed, cap, v["id"], now, actor["id"], camp["id"]))
    camp["revision"] = number
    staff.log(db, g["id"], actor, "arrecadacao_enviada")
    mails.append(("responsavel", "assinar"))
    return "aguarda_responsavel"


def _guard_signature(db, camp, g, actor, info):
    sig = info.get("signature")
    if not sig or sig["campaign_id"] != camp["id"] or sig["revision"] != camp["revision"] or sig["user_id"] != actor["id"]:
        return "A assinatura não é desta revisão da campanha."
    if changed(db, camp, current_revision(db, camp)):     # conferido sob a trava: a assinatura vale só para o conteúdo congelado
        return "A campanha mudou depois do envio. A assinatura não vale para o texto novo."
    return ""


def _do_assinar_responsavel(db, camp, g, actor, now, info, mails):
    rev = current_revision(db, camp)
    db.execute("UPDATE fund_revisions SET sig1_id=? WHERE campaign_id=? AND revision=?", (info["signature"]["id"], camp["id"], camp["revision"]))
    staff.log(db, g["id"], actor, "arrecadacao_assinou")
    if rev["cosigner"]:
        mails.append(("tesouraria", "confirmar"))
        return "aguarda_tesouraria"
    return _after_signatures(db, camp, rev, now, mails)


def _guard_tesouraria(db, camp, g, actor, info):
    problem = _guard_signature(db, camp, g, actor, info)
    rev = current_revision(db, camp)
    if not problem and rev["sig1_id"]:
        first = fund_sign.signature(db, rev["sig1_id"])
        if first and first["user_id"] == actor["id"]:
            problem = "A confirmação precisa ser de outra pessoa da tesouraria."
    return problem


def _do_assinar_tesouraria(db, camp, g, actor, now, info, mails):
    rev = current_revision(db, camp)
    db.execute("UPDATE fund_revisions SET sig2_id=? WHERE campaign_id=? AND revision=?", (info["signature"]["id"], camp["id"], camp["revision"]))
    staff.log(db, g["id"], actor, "arrecadacao_assinou")
    return _after_signatures(db, camp, rev, now, mails)


def _do_voltar(db, camp, g, actor, now, info, mails):
    rev = current_revision(db, camp)
    reason = info.get("reason") or "Voltou ao rascunho pela equipe."
    _close_revision(db, camp, "invalidada", actor, now, reason)
    if rev and rev["sig1_id"]:
        mails.append(("assinou", "invalidada"))
    if actor:
        staff.log(db, g["id"], actor, "arrecadacao_volta")
    return "rascunho"


def _guard_aprovar(db, camp, g, actor, info):
    if info.get("revision") != camp["revision"]:
        return "A campanha mudou depois que você abriu. Confira de novo antes de decidir."
    if changed(db, camp, current_revision(db, camp)):
        return "O conteúdo da campanha não é mais o que foi assinado. Devolva para a igreja enviar de novo."
    end = fcamp.parse_date(camp["ends_on"])
    if isinstance(end, date) and end < fcamp.today():
        return "O prazo da campanha já passou. Devolva para a igreja escolher outra data."
    return ""


def _do_aprovar(db, camp, g, actor, now, info, mails):
    _close_revision(db, camp, "aprovada", actor, now, "")
    db.execute("UPDATE fund_campaigns SET opens_at=? WHERE id=?", (opens_at_for(camp, now), camp["id"]))
    mails.append(("equipe", "aprovada"))
    return "agendada"


def _guard_devolver(db, camp, g, actor, info):
    if info.get("revision") != camp["revision"]:
        return "A campanha mudou depois que você abriu. Confira de novo antes de decidir."
    if len(info.get("reason") or "") < REASON_MIN:
        return f"Escreva o motivo com pelo menos {REASON_MIN} letras. A igreja lê."
    return ""


def _do_devolver(db, camp, g, actor, now, info, mails):
    _close_revision(db, camp, "devolvida", actor, now, info["reason"])
    mails.append(("equipe", "devolvida"))
    return "rascunho"


def _guard_abrir(db, camp, g, actor, info):
    if not camp["opens_at"] or camp["opens_at"] > info["now"]:
        return "Ainda não chegou a hora de abrir."
    return open_block(db, camp)


def _do_abrir(db, camp, g, actor, now, info, mails):
    db.execute("UPDATE fund_campaigns SET published_at=COALESCE(published_at, ?) WHERE id=?", (now, camp["id"]))
    import fund_notices
    fund_notices.announce(db, camp, now)          # campanha_nova no sino, em massa, na mesma transação (etapa 10)
    import fund_talk
    fund_talk.on_open(db, camp, now)              # o post âncora dos comentários (etapa 11)
    mails.append(("equipe", "aberta"))
    return "aberta"


def _do_cancelar(db, camp, g, actor, now, info, mails):
    _close_revision(db, camp, "cancelada", actor, now, info.get("reason") or "")
    staff.log(db, g["id"], actor, "arrecadacao_cancelada")
    return "cancelada"


def _do_pausar(db, camp, g, actor, now, info, mails):
    # As sessões de pagamento abertas são expiradas na Stripe por apply(), depois da transação (fund_give.expire_open).
    db.execute("UPDATE fund_campaigns SET pause_reason=?, pause_kind='' WHERE id=?", ((info.get("reason") or "")[:PAUSE_MAX], camp["id"]))
    staff.log(db, g["id"], actor, "arrecadacao_pausada")
    return "pausada"


AUTO_PAUSE_TEAM = {   # por que a equipe não retoma uma pausa automática
    "denuncias": "As contribuições foram pausadas pela Bíblia de Bolso enquanto ela analisa denúncias. Só a Bíblia de Bolso retoma.",
    "stripe": "As contribuições voltam sozinhas quando a conta de recebimento da igreja estiver em dia.",
    "contas": "As contribuições voltam sozinhas quando a igreja enviar os comprovantes atrasados.",
}


def _guard_retomar(db, camp, g, actor, info):
    if camp.get("pause_kind") in AUTO_PAUSES:
        return AUTO_PAUSE_TEAM[camp["pause_kind"]]
    return open_block(db, camp)


def _do_retomar(db, camp, g, actor, now, info, mails):
    db.execute("UPDATE fund_campaigns SET pause_reason='', pause_kind='' WHERE id=?", (camp["id"],))
    staff.log(db, g["id"], actor, "arrecadacao_retomada")
    return "aberta"


# ───────── etapa 16: moderação (os avisos e as telas estão em fund_moderation)
def _reason_ok(info):
    if len(info.get("reason") or "") < REASON_MIN:
        return f"Escreva o motivo com pelo menos {REASON_MIN} letras. A igreja lê."
    return ""


def _guard_pausa_automatica(db, camp, g, actor, info):
    why = info.get("motivo")
    if why not in AUTO_PAUSES:
        return "Motivo da pausa automática desconhecido."
    if camp["status"] == "pausada" and (why != "denuncias" or camp.get("pause_kind") == "denuncias"):
        return "As contribuições já estão pausadas."
    return ""


def _do_pausa_automatica(db, camp, g, actor, now, info, mails):
    import fund_moderation
    db.execute("UPDATE fund_campaigns SET pause_kind=? WHERE id=?", (info["motivo"], camp["id"]))
    fund_moderation.paused_notice(db, camp, g, info["motivo"], now)
    return "pausada"


def _guard_retomada_automatica(db, camp, g, actor, info):
    if camp.get("pause_kind") not in ("stripe", "contas") or info.get("motivo") != camp.get("pause_kind"):
        return "Esta pausa não volta sozinha."
    return open_block(db, camp)


def _do_retomada(db, camp, g, actor, now, info, mails):
    db.execute("UPDATE fund_campaigns SET pause_kind='', pause_reason='' WHERE id=?", (camp["id"],))
    if actor:
        import fund_moderation
        fund_moderation.team_mail(db, camp, g, "retomada", now)
    return "aberta"


def _guard_retomar_site(db, camp, g, actor, info):
    return open_block(db, camp)


def _guard_suspender(db, camp, g, actor, info):
    if info.get("motivo", "campanha") not in ("campanha", "igreja"):
        return "Motivo da suspensão desconhecido."
    return _reason_ok(info)


def _do_suspender(db, camp, g, actor, now, info, mails):
    import fund_moderation
    db.execute("UPDATE fund_campaigns SET mod_kind=?, mod_reason=?, mod_at=?, mod_by=? WHERE id=?",
               (info.get("motivo", "campanha"), info["reason"][:REASON_MAX], now, actor["id"] if actor else None, camp["id"]))
    fund_moderation.suspended_notice(db, camp, g, "campanha_suspensa", info["reason"], now)
    import fund_amend
    fund_amend.drop_open(db, camp, actor, now, "A Bíblia de Bolso suspendeu a campanha antes de o aditivo valer.")
    return "suspensa"


def _target_liberar(camp):
    return camp.get("prev_status") if camp.get("prev_status") in LIBERABLE else ""


def _guard_liberar(db, camp, g, actor, info):
    if not _target_liberar(camp):
        return "Não dá para saber em que estado a campanha estava antes da suspensão."
    acc = fund_connect.account(db, camp["group_id"])
    if acc and acc["status"] == "suspensa":
        return "A igreja continua suspensa. Reative a igreja em Igrejas para liberar as campanhas dela."
    return ""


def _do_liberar(db, camp, g, actor, now, info, mails):
    import fund_moderation
    db.execute("UPDATE fund_campaigns SET mod_kind='', mod_reason='', mod_at=?, mod_by=? WHERE id=?",
               (now, actor["id"] if actor else None, camp["id"]))
    fund_moderation.team_mail(db, camp, g, "liberada", now)
    return _target_liberar(camp)


def _guard_retirar(db, camp, g, actor, info):
    return _reason_ok(info)


def _do_retirar(db, camp, g, actor, now, info, mails):
    import fund_moderation
    _close_revision(db, camp, "cancelada", actor, now, info["reason"])
    db.execute("UPDATE fund_campaigns SET mod_kind='retirada', mod_reason=?, mod_at=?, mod_by=?, refund_all_at=? WHERE id=?",
               (info["reason"][:REASON_MAX], now, actor["id"] if actor else None, now if info.get("reembolsar") else None, camp["id"]))
    fund_moderation.suspended_notice(db, camp, g, "campanha_retirada", info["reason"], now, refund=bool(info.get("reembolsar")))
    import fund_amend
    fund_amend.drop_open(db, camp, actor, now, "A Bíblia de Bolso retirou a campanha do ar antes de o aditivo valer.")
    return "retirada"


def _guard_encerrar(db, camp, g, actor, info):
    import fund_close
    return fund_close.close_block(db, camp, actor, info)


def _do_encerrar(db, camp, g, actor, now, info, mails):
    import fund_close
    fund_close.on_close(db, camp, g, actor, now, info)
    if actor:
        staff.log(db, g["id"], actor, "arrecadacao_encerrada")
        mails.append(("responsavel", "encerrada"))       # mudança sensível: o dono da página sabe, mesmo que outra pessoa tenha feito
    return "encerrada"


def _guard_concluir(db, camp, g, actor, info):
    import fund_proofs
    return fund_proofs.conclusion_block(db, camp)


def _do_concluir(db, camp, g, actor, now, info, mails):
    return "concluida"


GUARDS = {"enviar": _guard_enviar, "concluir": _guard_concluir, "encerrar": _guard_encerrar, "assinar_responsavel": _guard_signature, "assinar_tesouraria": _guard_tesouraria,
          "aprovar": _guard_aprovar, "devolver": _guard_devolver, "abrir": _guard_abrir, "retomar": _guard_retomar,
          "pausa_automatica": _guard_pausa_automatica, "retomada_automatica": _guard_retomada_automatica, "retomar_site": _guard_retomar_site,
          "suspender": _guard_suspender, "liberar": _guard_liberar, "retirar": _guard_retirar}
EFFECTS = {"enviar": _do_enviar, "assinar_responsavel": _do_assinar_responsavel, "assinar_tesouraria": _do_assinar_tesouraria,
           "voltar_rascunho": _do_voltar, "aprovar": _do_aprovar, "devolver": _do_devolver, "abrir": _do_abrir,
           "cancelar": _do_cancelar, "pausar": _do_pausar, "retomar": _do_retomar,
           "concluir": _do_concluir, "pausa_automatica": _do_pausa_automatica, "retomada_automatica": _do_retomada,
           "retomar_site": _do_retomada, "suspender": _do_suspender, "liberar": _do_liberar, "retirar": _do_retirar,
           "encerrar": _do_encerrar}


def apply(db, cid, action, actor, now=None, **info):
    """Faz uma transição da tabela. Levanta Refused; nada muda nesse caso. Devolve o estado de chegada.
    actor None é o sistema (agendador). info: o que a ação precisa (church, edit_rev, revision, reason, signature)."""
    t = BY_ACTION.get(action)
    if t is None:
        raise Refused("estado", "Ação desconhecida.")
    if t.stage not in READY_STAGES:
        raise Refused("futura", f"“{t.label}” chega na etapa {t.stage} do plano.")
    now = now or _now()
    info["now"] = now
    # A trava de escrita vem antes de ler e conferir (como em fund_amend.apply): uma gravação do rascunho, uma assinatura
    # ou uma decisão da análise não entra entre a conferência e o congelamento; o que é conferido é o que é congelado.
    own = not db.in_transaction
    if own:
        db.execute("BEGIN IMMEDIATE")
    mails = []
    try:
        camp = fcamp.campaign(db, cid)
        if camp is None:
            raise Refused("estado", "Campanha não encontrada.")
        g = db.execute("SELECT * FROM groups WHERE id=?", (camp["group_id"],)).fetchone()
        if g is None:
            raise Refused("estado", "A página da igreja não existe mais.")
        if camp["status"] not in t.sources:
            raise Refused("estado", f"A campanha está “{label(camp['status']).lower()}”: “{t.label.lower()}” não vale agora.")
        if not allowed(db, t.who, camp, g, actor):
            raise Refused("quem", "Você não pode fazer isso nesta campanha.")
        info["church"] = fcamp.church_of(db, camp["group_id"])[1]       # lido sob a trava, não o que a tela tinha
        guard = GUARDS.get(action)
        problem = guard(db, camp, g, actor, info) if guard else ""
        if problem:
            raise Refused("condicao", problem)
        with db:
            target = _transition(db, camp, g, action, actor, now, info, mails)
    except sqlite3.IntegrityError:          # dois envios ao mesmo tempo disputaram a mesma revisão
        if own and db.in_transaction:
            db.rollback()
        raise Refused("corrida", "Outra pessoa mudou a campanha no mesmo instante. Confira e tente de novo.")
    except BaseException:
        if own and db.in_transaction:
            db.rollback()
        raise
    _send(db, camp["id"], mails, actor, info)
    if camp["status"] == "aberta" and target != "aberta":     # pausar, suspender, encerrar, retirar: expira as sessões abertas
        import fund_give
        fund_give.expire_open(db, campaign_id=camp["id"])
    return target


def _transition(db, camp, g, action, actor, now, info, mails):
    """Efeito da ação, troca de estado (só se o estado ainda for o lido) e registro. Roda dentro da transação de quem chama."""
    before, rev_before, edit_before = camp["status"], camp["revision"], camp["edit_rev"]
    target = EFFECTS[action](db, camp, g, actor, now, info, mails)
    # Estado, revisão e edit_rev lidos: se o rascunho mudou depois da leitura, nada do que foi congelado vale.
    cur = db.execute("""UPDATE fund_campaigns SET status=?, prev_status=?, status_at=?, updated=? WHERE id=? AND status=? AND revision=?
                        AND edit_rev=?""",
                     (target, before, now, now, camp["id"], before, camp["revision"] if action == "enviar" else rev_before, edit_before))
    if cur.rowcount != 1:
        raise Refused("corrida", "Outra pessoa mudou a campanha no mesmo instante. Confira e tente de novo.")
    fundraising.audit(db, actor, f"campanha_{action}", {"de": before, "para": target, "revisao": camp["revision"],
                                                        **({"motivo": info["reason"]} if info.get("reason") else {})},
                      group_id=g["id"], campaign_id=camp["id"])
    return target


def refresh(db, cid, now=None):
    """Conferência na hora do acesso: abre a campanha agendada cuja hora chegou. Devolve o estado."""
    camp = fcamp.campaign(db, cid)
    if camp and camp["status"] == "agendada" and camp["opens_at"] and camp["opens_at"] <= (now or _now()):
        try:
            return apply(db, cid, "abrir", None, now=now)
        except Refused:
            pass
    return camp["status"] if camp else None


def tick(db, now=None):
    """Agendador: abre as agendadas cuja hora chegou. {'abertas': n, 'esperando': n}."""
    now = now or _now()
    opened = waiting = 0
    for r in db.execute("SELECT id FROM fund_campaigns WHERE status='agendada' AND opens_at<=? ORDER BY opens_at LIMIT 200", (now,)).fetchall():
        try:
            apply(db, r["id"], "abrir", None, now=now)
            opened += 1
        except Refused:
            waiting += 1
    return {"abertas": opened, "esperando": waiting}


# ───────── e-mails
def _people(db, ids):
    marks = ",".join("?" * len(ids)) or "''"
    return db.execute(f"""SELECT u.id, u.email, COALESCE(NULLIF(pr.display_name,''), u.name) AS name FROM users u
                          LEFT JOIN user_profiles pr ON pr.user_id=u.id WHERE u.disabled=0 AND u.id IN ({marks})""", tuple(ids)).fetchall()


def _team_ids(db, camp, g, rev):
    ids = [g["owner_id"], camp["created_by"], camp["sent_by"]]
    for s in signatures(db, rev):
        if s:
            ids.append(s["user_id"])
    return [i for i in dict.fromkeys(ids) if i]


def _url(endpoint, **kw):
    return fund_sign._base_url() + url_for(endpoint, **kw)


def _send(db, cid, mails, actor, info):
    """Manda os avisos depois de gravar. Falha de envio não desfaz nada (a tela da campanha mostra o estado)."""
    if not mails:
        return
    camp = fcamp.campaign(db, cid)
    g = db.execute("SELECT * FROM groups WHERE id=?", (camp["group_id"],)).fetchone()
    rev = current_revision(db, camp)
    title = camp["title"] or "sem título"
    sign_url = _url("fund_states.sign_page", cid=cid)
    home_url = _url("fund_campaigns.step", cid=cid, etapa=7)
    who = _name(db, actor["id"]) if actor else ""
    sig1, _ = signatures(db, rev)
    for audience, kind in mails:
        if audience == "responsavel":
            ids = [g["owner_id"]]
        elif audience == "tesouraria":
            ids = [p["id"] for p in cosigners(db, g)]
        elif audience == "assinou":
            ids = [sig1["user_id"]] if sig1 else []
        else:
            ids = _team_ids(db, camp, g, rev)
        if actor and (audience == "equipe" and kind in ("agendada", "para_analise") or kind == "encerrada"):
            ids = [i for i in ids if i != actor["id"]]
        subject, lines, link = _message(kind, title, g, camp, rev, who, sig1, info)
        if kind in ("assinar", "confirmar"):
            link = sign_url
        people = _people(db, ids)
        try:                                      # o mesmo aviso no sino (etapa 10); nunca desfaz nada
            import fund_notices
            fund_notices.state_bell(db, camp, kind, [p["id"] for p in people], actor)
        except Exception:
            from flask import current_app
            current_app.logger.warning("Falha ao gravar o aviso da campanha no sino.")
        for p in people:
            if not fund_sign.email_ok(p["email"]):
                continue
            body = "\n\n".join([f"Olá, {fund_connect.first_name(p['name']) or 'tudo bem'}."] + lines +
                               [f"{link or home_url}", "Bíblia de Bolso"])
            fund_sign._send_mail(p["email"], subject, body)


def _message(kind, title, g, camp, rev, who, sig1, info):
    when_opens = fund_sign.when(camp["opens_at"]) if camp["opens_at"] else ""
    if kind == "assinar":
        return (f"Assine o termo da campanha {title}",
                [f"{who or 'Alguém da equipe'} enviou a campanha {title}, {fund_sign.of_church(g['name'])}, para assinatura.",
                 "Você assina primeiro, como responsável pela página. Leia o resumo e o texto completo antes de assinar."
                 + (" Depois, alguém da tesouraria confirma." if rev and rev["cosigner"] else "")], None)
    if kind == "confirmar":
        return (f"Confirme o termo da campanha {title}",
                [f"{sig1['full_name'] if sig1 else 'O responsável'} assinou o termo da campanha {title} como responsável.",
                 f"Agora falta a confirmação de alguém da tesouraria. É o mesmo texto, versão {sig1['contract_number'] if sig1 else ''}, "
                 f"revisão {camp['revision']} da campanha. Quem assinou como responsável não pode confirmar."], None)
    if kind == "para_analise":
        return (f"A campanha {title} foi para a análise",
                ["As assinaturas do termo estão feitas. A campanha entrou na fila de análise da Bíblia de Bolso.",
                 "Você recebe um e-mail quando ela for aprovada ou se precisar de ajuste."], None)
    if kind == "agendada":
        return (f"A campanha {title} está agendada",
                ["As assinaturas do termo estão feitas e a campanha não precisa de análise.",
                 f"Ela abre em {when_opens}." if when_opens else "Ela abre na data marcada."], None)
    if kind == "aprovada":
        return (f"A campanha {title} foi aprovada",
                ["A Bíblia de Bolso aprovou a campanha.", f"Ela abre em {when_opens}, horário de Brasília." if when_opens else "Ela abre na data marcada."], None)
    if kind == "devolvida":
        return (f"A campanha {title} precisa de ajuste",
                ["A Bíblia de Bolso devolveu a campanha para ajuste antes de abrir.", f"Motivo: {info.get('reason', '')}",
                 "A campanha voltou ao rascunho. Depois do ajuste, ela vai de novo para assinatura. As assinaturas anteriores ficam no "
                 "registro, mas não valem para a nova versão."], None)
    if kind == "aberta":
        return (f"A campanha {title} abriu", ["A campanha está no ar e já recebe contribuições."], None)
    if kind == "encerrada":
        import fund_close
        return (f"A campanha {title} foi encerrada antes do prazo",
                [f"{who or 'Alguém da equipe'} encerrou a campanha {title} antes do prazo. Motivo: {info.get('reason', '').rstrip('.')}.",
                 "As contribuições pararam. Pagamentos que já tinham começado ainda podem terminar e contam."]
                + fund_close.mail_lines(camp), None)
    if kind == "invalidada":
        return (f"A campanha {title} mudou depois da sua assinatura",
                [f"A campanha {title} voltou ao rascunho{(': ' + info['reason'].rstrip('.') + '.') if info.get('reason') else '.'}",
                 "A sua assinatura fica no registro, mas não vale para a nova versão. Quando a campanha for enviada de novo, você "
                 "recebe outro aviso para assinar."], None)
    return (f"Campanha {title}", [], None)


# ───────── chamadas do assistente
def submit(db, cid, user, edit_rev):
    """Enviar para assinatura (rascunho → aguardando o responsável)."""
    return apply(db, cid, "enviar", user, edit_rev=edit_rev)


def undo_send_in_edit(db, camp, user, step, mails):
    """O assistente acabou de gravar uma etapa, na mesma transação (já com a trava de escrita) em que leu o estado.
    Se a campanha esperava assinatura e o conteúdo mudou, o envio é desfeito ali mesmo: a assinatura não tem como
    terminar entre a gravação e a invalidação. Devolve o que os avisos precisam (para send_after_edit, depois de gravar)
    ou None se nada foi desfeito. Os avisos ficam em mails."""
    if camp["status"] not in SIGNING:
        return None
    if not changed(db, camp, current_revision(db, camp)):
        return None
    g = db.execute("SELECT * FROM groups WHERE id=?", (camp["group_id"],)).fetchone()
    now = _now()
    info = {"now": now, "reason": f"{_name(db, user['id']) or 'Alguém da equipe'} alterou a etapa {fcamp.STEP_NAME.get(step, step).lower()}"}
    _transition(db, camp, g, "voltar_rascunho", user, now, info, mails)
    return info


def send_after_edit(db, cid, user, mails, info):
    """Avisos de envio desfeito, depois que a gravação do assistente terminou."""
    _send(db, cid, mails, user, info or {})


# ───────── o que a equipe vê
def view(db, camp, g, user, now=None):
    """O estado da campanha para as telas: nome, frase, linha do tempo, quem assina e o que a pessoa pode fazer."""
    now = now or _now()
    status = camp["status"]
    rev = current_revision(db, camp)
    sig1, sig2 = signatures(db, rev)
    owner = fund_connect._owner(db, g["id"])
    owner_name = owner["owner_name"] if owner else "o responsável"
    treasurers = cosigners(db, g)
    out = {"key": status, "label": label(status), "text": STATES.get(status, ("", ""))[1], "rev": rev, "sig1": sig1, "sig2": sig2,
           "owner_name": owner_name, "treasurers": treasurers, "can_sign": False, "note": "", "block": "", "actions": []}
    if rev:
        frozen = rev["snapshot"]["regras"]
        steps = [("Enviada para assinatura", "d", f"{fund_sign.when(rev['sent_at'])} por {_name(db, rev['sent_by']) or 'alguém da equipe'}")]
        steps.append(("Assinatura do responsável", "d" if sig1 else ("c" if status == "aguarda_responsavel" else "t"),
                      f"{sig1['full_name']}, {fund_sign.when(sig1['signed_at'])}" if sig1 else owner_name))
        if frozen["segunda_assinatura"]:
            steps.append(("Confirmação da tesouraria", "d" if sig2 else ("c" if status == "aguarda_tesouraria" else "t"),
                          f"{sig2['full_name']}, {fund_sign.when(sig2['signed_at'])}" if sig2 else
                          (" ou ".join(p["name"] for p in treasurers) or "Ninguém da equipe pode confirmar ainda")))
        if frozen["analise"]:
            state = "c" if status == "em_analise" else ("d" if rev["status"] == "aprovada" or status in ("agendada",) + LIVE else "t")
            steps.append(("Análise da Bíblia de Bolso", state, " ".join(rev["reasons"])))
        open_state = "d" if status in LIVE or camp["published_at"] else ("c" if status == "agendada" else "t")
        steps.append(("Abre", open_state, fund_sign.when(camp["published_at"] or camp["opens_at"]) if (camp["published_at"] or camp["opens_at"]) else
                      (f"Em {_br(camp['starts_on'])}, às 00:00" if camp["start_mode"] == "data" else "Logo depois")))
        if status in ("rascunho", "cancelada") and rev["status"] in ("invalidada", "devolvida", "cancelada"):
            steps = []
        out["steps"] = steps
        if rev["status"] == "devolvida" and status == "rascunho":
            out["note"] = f"A Bíblia de Bolso devolveu a campanha em {fund_sign.when(rev['closed_at'])}. Motivo: {rev['close_reason']}"
        elif rev["status"] == "invalidada" and status == "rascunho":
            out["note"] = (f"O envio foi desfeito em {fund_sign.when(rev['closed_at'])}: {_lower_first(rev['close_reason'])}."
                           + (" As assinaturas feitas ficam no registro, mas não valem para a próxima versão." if sig1 else ""))
    else:
        out["steps"] = []
    if status == "agendada":
        out["block"] = open_block(db, camp)
    if status == "encerrada" and camp.get("closed_at"):          # etapa 17: como e quando encerrou, e o prazo das contas
        import fund_close
        day, due = fund_close.closed_day(camp), fcamp.parse_date(camp.get("proof_due") or "")
        out["note"] = (f"Encerrada em {day:%d/%m/%Y} {fund_close.KIND_TEXT.get(camp.get('close_kind'), '')}".rstrip() + "."
                       + (f" Motivo: {camp['close_note'].rstrip('.')}." if camp.get("close_note") else "")
                       + (f" A prestação de contas vai até {due:%d/%m/%Y}." if isinstance(due, date) else ""))
    import fund_moderation
    moderation_note = fund_moderation.team_note(db, camp)       # etapa 16: pausa automática, suspensão, retirada, correção pedida
    if moderation_note:
        out["note"] = moderation_note["text"]
    if user:
        if status == "aguarda_responsavel" and g["owner_id"] == user["id"]:
            out["can_sign"] = True
        elif status == "aguarda_tesouraria" and is_cosigner(db, g, user) and not (sig1 and sig1["user_id"] == user["id"]):
            out["can_sign"] = True
        for action in TEAM_ACTIONS:
            t = BY_ACTION[action]
            if action == "retomar" and camp.get("pause_kind") in AUTO_PAUSES:      # só a Bíblia de Bolso ou o próprio cadastro
                continue
            if status in t.sources and allowed(db, t.who, camp, g, user):
                out["actions"].append((action, t.label))
    return out


@bp.app_template_filter("fs_money")
def _money_short(cents):
    return fundraising.money(cents, True)


@bp.app_template_filter("fs_pct")
def _pct(bps):
    return fundraising.pct_text(bps)


@bp.app_template_filter("fs_state")
def _state_label(status):
    return label(status)


# ───────── tela de assinatura
def _target(camp):
    return f"campanha:{camp['id']}:{camp['revision']}"


def _sign_role(db, camp, g, user, rev):
    """'responsavel' ou 'tesouraria' quando é a vez desta pessoa assinar; senão None."""
    if camp["status"] == "aguarda_responsavel" and g["owner_id"] == user["id"]:
        return "responsavel"
    if camp["status"] == "aguarda_tesouraria" and is_cosigner(db, g, user):
        sig1 = fund_sign.signature(db, rev["sig1_id"]) if rev and rev["sig1_id"] else None
        return None if sig1 and sig1["user_id"] == user["id"] else "tesouraria"
    return None


def _can_open_sign(db, camp, g, user):
    return (g["owner_id"] == user["id"] or fcamp.can_edit(db, g, user) or is_cosigner(db, g, user)
            or staff.can(db, g["id"], user, "tesouraria") or _is_owner(user))


def _load_sign(cid, user):
    db = get_db()
    if not fund_sign.module_visible(db, user):
        abort(404)
    refresh(db, cid)
    camp = fcamp.campaign(db, cid)
    if camp is None:
        abort(404)
    g, c = fcamp.church_of(db, camp["group_id"])
    if g is None or (g["hidden"] and not _is_owner(user)) or not _can_open_sign(db, camp, g, user):
        abort(404)
    import social
    social.gate()
    return db, camp, g, c


def _sign_context(db, camp, g, c, user, form=None, err=None, amend=None):
    """A tela de assinatura. amend: um aditivo (etapa 17, fund_amend), assinado na mesma tela com a comparação no topo."""
    if amend is None:
        rev = current_revision(db, camp)
        role = _sign_role(db, camp, g, user, rev)
        st = view(db, camp, g, user)
        target, signing = _target(camp), camp["status"]
    else:
        import fund_amend
        rev = fund_amend.revision(db, amend)
        role = fund_amend.sign_role(db, camp, g, user, amend, rev)
        st = fund_amend.sign_view(db, camp, g, user, amend, rev)
        target, signing = fund_amend.sign_target(camp, amend), amend["status"]
    ctx = dict(camp=camp, grp=g, c=c, rev=rev, role=role, st=st, err=fund_sign.error_view(err), when=fund_sign.when, hhmm=fund_sign.hhmm,
               hash_blocks=fund_sign.hash_blocks, of_church=fund_sign.of_church, role_titles=fund_sign.ROLE_TITLES,
               representation=fund_sign.REPRESENTATION, auth_names=fund_sign.AUTH_NAMES, admin_view=_is_owner(user),
               preparer=_name(db, rev["sent_by"]) if rev else "", is_signer=role is not None, same_person=False, v=None, amend=amend,
               text_url=url_for("fund_amend.sign_text", cid=camp["id"]) if amend else url_for("fund_states.sign_text", cid=camp["id"]),
               signing_status=signing)
    if amend is not None:
        import fund_amend
        base = fund_amend.current_plan(db, camp)
        ctx.update(cmp=fund_amend.compare(base, amend["proposal"]), back_url=url_for("fund_amend.editor", cid=camp["id"]),
                   back_label="Aditivo", amend_reason=amend["reason"])
    elif fcamp.can_edit(db, g, user):
        ctx.update(back_url=url_for("fund_campaigns.step", cid=camp["id"], etapa=7), back_label=camp["title"] or "Campanha")
    elif _is_owner(user) and camp["status"] == "em_analise":
        ctx.update(back_url=url_for("fund_states.admin_review", cid=camp["id"]), back_label="Fila do site")
    else:
        ctx.update(back_url=url_for("social.group", slug=g["slug"]), back_label=g["name"])
    if rev is None:
        return ctx
    v = fund_sign.version(db, rev["contract_version_id"])
    snap = rev["snapshot"]
    blocks = doc_blocks(db, rev)
    filled = fund_sign.load_form_draft(db, user, target)
    if form is not None:
        filled = {k: form.get(k, "") for k in ("full_name", "cpf", "role", "role_other", "representation", "typed_name")}
        filled["agreed"] = form.getlist("agreed")
        filled["concordo"] = bool(form.get("concordo"))
    if not filled.get("full_name"):
        filled["full_name"] = user["name"]
    auth = fund_sign.auth_info()
    code = fund_sign.code_view(fund_sign.latest_code(db, user, target))
    staging_code = session.get("fund_staging_code") if fund_sign._staging() else None
    if staging_code and staging_code.get("target") != target:
        staging_code = None
    sig1, sig2 = st["sig1"], st["sig2"]
    current = fund_sign.current_version(db, "campanha")
    legal = snap["igreja"]["razao_social"]
    concordo = f"Li o {'aditivo' if amend else 'termo'} e concordo com ele em nome {fund_sign.of_church(legal)}."
    done = {"concordar": bool(filled.get("agreed")), "identificar": bool(filled.get("cpf")), "confirmar": bool(code and code["live"])}
    ctx.update(v=v, snap=snap, text=rev["doc_text"], blocks=blocks, toc=fund_sign.clauses(blocks), minutes=fund_sign.reading_minutes(rev["doc_text"]),
               doc_sha=rev["doc_sha256"], snap_sha=rev["snapshot_sha256"], summary=summary(snap, role is not None), commitments=fund_sign.commitments_of(v),
               provisional=fund_sign.provisional(v), filled=filled, auth=auth,
               auth_ago=max(0, (_now() - auth["at"]) // 60) if auth["at"] else None, recent=fund_sign.auth_recent(db, auth),
               reauth_minutes=fund_sign.reauth_seconds(db) // 60, code=code, masked=fund_sign.mask_email(user["email"]),
               has_email=fund_sign.email_ok(user["email"]), staging_code=staging_code["code"] if staging_code else None, done=done,
               concordo_text=concordo, legal=legal, newer=current if current and current["id"] != v["id"] else None,
               same_person=bool(signing == "aguarda_tesouraria" and sig1 and sig1["user_id"] == user["id"]),
               sign_label=("Confirmar e assinar como tesouraria" if role == "tesouraria" else
                           f"Assinar o {'aditivo' if amend else 'termo'} em nome {fund_sign.of_church(legal)}"))
    return ctx


@bp.route("/campanhas/<int:cid>/assinar", methods=["GET", "POST"])
@login_required
def sign_page(cid):
    """Termo da campanha: resumo, texto, compromissos, quem assina, código e assinatura. Serve as duas assinaturas."""
    user = current_user()
    db, camp, g, c = _load_sign(cid, user)
    if request.method == "GET":
        return fund_sign._no_store(render_template("fund_campaign_sign.html", **_sign_context(db, camp, g, c, user)))
    rev = current_revision(db, camp)
    role = _sign_role(db, camp, g, user, rev)
    form = request.form
    action = form.get("acao")
    if role is None:
        # A campanha mudou de estado, ou não é a vez desta pessoa. Se ela leu uma revisão que foi desfeita, diz isso.
        shown = form.get("revisao", type=int)
        if shown and (shown != camp["revision"] or camp["status"] not in SIGNING):
            err = fund_sign.SignError("conteudo_mudou")
            return fund_sign._no_store((render_template("fund_campaign_sign.html", **_sign_context(db, camp, g, c, user, form, err)), 409))
        abort(403)
    target = _target(camp)
    fund_sign.save_form_draft(db, user, target, form)
    if action == "reentrar":
        return redirect(url_for("accounts.login", next=url_for("fund_states.sign_page", cid=cid) + "#confirmar"), code=303)
    if action == "codigo":
        try:
            if not fund_sign.auth_recent(db):
                raise fund_sign.SignError("entrada_antiga", minutes=fund_sign.reauth_seconds(db) // 60)
            fund_sign.send_code(db, user, target, "Seu código para assinar o termo da campanha", f"o termo da campanha {camp['title']}")
        except fund_sign.SignError as e:
            return fund_sign._no_store((render_template("fund_campaign_sign.html", **_sign_context(db, camp, g, c, user, form, e)), 422))
        return redirect(url_for("fund_states.sign_page", cid=cid) + "#confirmar", code=303)
    if action != "assinar":
        abort(400)
    if form.get("revisao", type=int) != camp["revision"]:
        err = fund_sign.SignError("conteudo_mudou")
        return fund_sign._no_store((render_template("fund_campaign_sign.html", **_sign_context(db, camp, g, c, user, form, err)), 409))
    if changed(db, camp, rev):
        # O conteúdo mudou sem passar pelo assistente (ou no mesmo instante): nada é assinado e o envio é desfeito.
        try:
            apply(db, cid, "voltar_rascunho", user, reason="A campanha mudou depois do envio")
        except Refused:
            pass
        camp = fcamp.campaign(db, cid)
        err = fund_sign.SignError("conteudo_mudou")
        return fund_sign._no_store((render_template("fund_campaign_sign.html", **_sign_context(db, camp, g, c, user, form, err)), 409))
    v = fund_sign.version(db, rev["contract_version_id"])
    sig1, _ = signatures(db, rev)
    signer = {k: form.get(k) for k in ("full_name", "cpf", "role", "role_other", "representation", "typed_name", "concordo")}
    signer["agreed"] = form.getlist("agreed")
    legal = rev["snapshot"]["igreja"]["razao_social"]
    try:
        row = fund_sign.sign(db, user, kind="campanha", version_row=v, doc_text=rev["doc_text"], snapshot=rev["snapshot"], target=target,
                             signer=signer, code=form.get("code"),
                             shown={"version_id": form.get("version_id"), "doc_sha": form.get("doc_sha"), "snapshot_sha": form.get("snap_sha")},
                             auth=fund_sign.auth_info(), concordo_text=f"Li o termo e concordo com ele em nome {fund_sign.of_church(legal)}.",
                             group_id=g["id"], campaign_id=cid, revision=camp["revision"],
                             forbid_users=[sig1["user_id"]] if (role == "tesouraria" and sig1) else (),
                             forbid_text="Você já assinou como responsável.",
                             ip=client_ip(), user_agent=request.headers.get("User-Agent", ""))
    except fund_sign.SignError as e:
        return fund_sign._no_store((render_template("fund_campaign_sign.html", **_sign_context(db, camp, g, c, user, form, e)), 422))
    session.pop("fund_staging_code", None)
    try:
        after = apply(db, cid, "assinar_responsavel" if role == "responsavel" else "assinar_tesouraria", user, signature=row)
    except Refused as e:
        flash(f"A assinatura ficou no registro, mas não valeu para a campanha: {e.text}")
        return redirect(url_for("fund_sign.receipt", sid=row["id"]), code=303)
    if after == "agendada":
        refresh(db, cid)
    mailed = fund_sign.send_receipt(db, row, user)
    nxt = {"aguarda_tesouraria": " Agora falta a confirmação da tesouraria.", "em_analise": " A campanha entrou na análise da Bíblia de Bolso.",
           "agendada": " A campanha está agendada."}.get(after, "")
    flash("Termo assinado." + nxt + ("" if mailed else " Não conseguimos mandar a cópia por e-mail agora; ela fica nesta página."))
    return redirect(url_for("fund_sign.receipt", sid=row["id"], feito=1), code=303)


@bp.get("/campanhas/<int:cid>/assinar/termo.txt")
@login_required
def sign_text(cid):
    """O texto congelado do termo, para guardar ou mandar ao advogado da igreja."""
    user = current_user()
    db, camp, g, c = _load_sign(cid, user)
    rev = current_revision(db, camp)
    if rev is None:
        abort(404)
    v = fund_sign.version(db, rev["contract_version_id"])
    body = (f"{fund_sign.KINDS['campanha']}, versão {v['number']}, revisão {rev['revision']} da campanha\n"
            f"Código do texto (SHA-256): {rev['doc_sha256']}\n\n{rev['doc_text']}\n")
    resp = fund_sign.make_response(body)
    resp.headers["Content-Type"] = "text/plain; charset=utf-8"
    resp.headers["Content-Disposition"] = f'attachment; filename="termo-da-campanha-{cid}-r{rev["revision"]}.txt"'
    resp.headers["Cache-Control"] = "no-store"
    return resp


# ───────── ações da equipe
@bp.post("/campanhas/<int:cid>/estado")
@login_required
def change_state(cid):
    """Voltar ao rascunho, cancelar, pausar, retomar e encerrar antes do prazo (com motivo), pela tela da campanha."""
    user = current_user()
    db, camp, g, c = _load_sign(cid, user)       # equipe, quem assina e o dono do site abrem; apply() confere o papel de cada ação
    action = request.form.get("acao", "")
    if action not in TEAM_ACTIONS:
        abort(400)
    if request.form.get("revisao", type=int) not in (None, camp["revision"]):
        flash("A campanha mudou desde que você abriu a tela. Confira antes de mudar.")
        return redirect(url_for("fund_campaigns.step", cid=cid, etapa=7) + "#estado", code=303)
    reason = " ".join((request.form.get("reason") or "").split())
    if action == "voltar_rascunho":
        reason = f"{_name(db, user['id'])} voltou a campanha ao rascunho" + (f": {reason}" if reason else "")
    extra = {"motivo": "equipe"} if action == "encerrar" else {}
    try:
        apply(db, cid, action, user, reason=reason[:REASON_MAX], **extra)
    except Refused as e:
        flash(e.text)
        back = _back(db, cid, user)
        return redirect(back.replace("#estado", "#encerrar") if action == "encerrar" else back, code=303)
    if action == "encerrar":
        import fund_close
        flash(fund_close.closed_flash(db, fcamp.campaign(db, cid)))
        return redirect(_back(db, cid, user), code=303)
    flash({"voltar_rascunho": "A campanha voltou ao rascunho. As assinaturas feitas ficam no registro, mas não valem para o próximo envio.",
           "cancelar": "Campanha cancelada.", "pausar": "Contribuições pausadas. A página continua no ar.",
           "retomar": "Contribuições retomadas."}[action])
    return redirect(_back(db, cid, user), code=303)


def _back(db, cid, user):
    camp = fcamp.campaign(db, cid)
    g, _ = fcamp.church_of(db, camp["group_id"])
    if fcamp.can_edit(db, g, user):
        return url_for("fund_campaigns.step", cid=cid, etapa=7) + "#estado"
    return url_for("fund_states.sign_page", cid=cid)


# ───────── fila do site
def queue_count(db):
    import fund_amend           # etapa 17: os aditivos que pedem análise entram na mesma fila
    return db.execute("SELECT count(*) FROM fund_campaigns WHERE status='em_analise'").fetchone()[0] + fund_amend.review_count(db)


def risks(db, camp, g, c):
    """Sinais para o dono olhar com mais cuidado. [(texto, grave)]"""
    out = []
    days = max(0, (_now() - int(g["created"] or 0)) // 86400)
    if days < 30:
        out.append((f"A página da igreja foi criada há {days} dia{'s' if days != 1 else ''}.", True))
    members = db.execute("SELECT count(*) FROM church_members WHERE group_id=? AND status='ativo'", (g["id"],)).fetchone()[0]
    if not members:
        out.append(("A igreja não tem membros confirmados.", True))
    n, first = fcamp.nth_campaign(db, camp)
    if n == 1:
        out.append(("É a primeira campanha da igreja.", False))
    avg = db.execute("""SELECT avg(goal_cents) AS a, count(*) AS n FROM fund_campaigns WHERE id!=? AND goal_cents IS NOT NULL
                        AND status IN ('agendada','aberta','pausada','encerrada','concluida')""", (camp["id"],)).fetchone()
    if avg["n"] >= 3 and camp["goal_cents"] and camp["goal_cents"] > 2 * avg["a"]:
        out.append((f"A meta é mais que o dobro da média das campanhas do site ({fundraising.money(int(avg['a']), True)}).", False))
    dup = db.execute("SELECT DISTINCT dup_campaign_id FROM fund_photos WHERE campaign_id=? AND dup_campaign_id IS NOT NULL", (camp["id"],)).fetchall()
    for r in dup:
        out.append((f"Uma foto é igual ou quase igual a uma foto da campanha {r['dup_campaign_id']}.", True))
    if camp["has_minors"]:
        out.append(("Há crianças ou adolescentes nas fotos (a igreja declarou a autorização dos responsáveis).", False))
    if camp["category"] == "pessoa":
        out.append(("Campanha para uma pessoa ou família.", False))
    rev = current_revision(db, camp)
    sig1, sig2 = signatures(db, rev)
    if sig1 and sig2 and sig1["cpf_hmac"] == sig2["cpf_hmac"]:
        out.append(("As duas assinaturas têm o mesmo CPF.", True))
    block = open_block(db, camp)
    if block:
        out.append((f"Hoje a campanha não abriria: {block}", True))
    return out


def _queue_rows(db):
    rows = []
    for r in db.execute("SELECT id FROM fund_campaigns WHERE status='em_analise' ORDER BY status_at, id").fetchall():
        camp = fcamp.campaign(db, r["id"])
        g, c = fcamp.church_of(db, camp["group_id"])
        if g is None:
            continue
        cover = db.execute("SELECT id FROM fund_photos WHERE campaign_id=? AND role='capa'", (camp["id"],)).fetchone()
        rows.append(dict(camp=camp, g=g, c=c, rev=current_revision(db, camp), risks=risks(db, camp, g, c),
                         cover=url_for("fund_campaigns.photo", cid=camp["id"], pid=cover["id"]) + "?v=mini" if cover else None))
    return rows


def _recent_decisions(db, limit=8):
    out = []
    for r in db.execute("""SELECT a.*, c.title FROM fund_audit a LEFT JOIN fund_campaigns c ON c.id=a.campaign_id
                           WHERE a.action IN ('campanha_aprovar','campanha_devolver') ORDER BY a.id DESC LIMIT ?""", (limit,)):
        detail = json.loads(r["detail_json"] or "{}")
        out.append({"title": r["title"] or f"Campanha {r['campaign_id']}", "cid": r["campaign_id"], "approved": r["action"] == "campanha_aprovar",
                    "when": fund_sign.when(r["created"]), "reason": detail.get("motivo", "")})
    return out


@bp.get("/ademir/arrecadacao/fila")
@admin_required
def admin_queue():
    db = get_db()
    import fund_amend
    return fund_sign._no_store(render_template("admin_fund_queue.html", rows=_queue_rows(db), recent=_recent_decisions(db), detail=None,
                                               amends=fund_amend.review_rows(db),
                                               subnav=fundraising.subnav("fila"), money=fundraising.money, when=fund_sign.when))


@bp.route("/ademir/arrecadacao/fila/<int:cid>", methods=["GET", "POST"])
@admin_required
def admin_review(cid):
    """Uma campanha da fila: como vai ficar, o termo assinado, os sinais de risco, aprovar ou devolver com motivo."""
    db = get_db()
    user = current_user()
    camp = fcamp.campaign(db, cid)
    if camp is None or not camp["revision"]:          # rascunho nunca enviado é da igreja, não da fila
        abort(404)
    g, c = fcamp.church_of(db, camp["group_id"])
    if g is None:
        abort(404)
    errors = {}
    reason = ""
    if request.method == "POST":
        action = request.form.get("acao")
        if action == "cobranca":          # etapa 8: modo de cobrança desta campanha (vazio = o da igreja)
            mode = request.form.get("charge_mode", "")
            if mode not in ("",) + tuple(fund_connect.MODES):
                abort(400)
            with db:
                db.execute("UPDATE fund_campaigns SET charge_mode=? WHERE id=?", (mode, cid))
                fundraising.audit(db, user, "campanha_cobranca", {"de": camp.get("charge_mode") or "", "para": mode},
                                  group_id=camp["group_id"], campaign_id=cid)
            flash("Modo de cobrança da campanha salvo. Vale para as próximas contribuições.")
            return redirect(url_for("fund_states.admin_review", cid=cid), code=303)
        if action not in ("aprovar", "devolver"):
            abort(400)
        reason = " ".join((request.form.get("reason") or "").split())[:REASON_MAX]
        try:
            apply(db, cid, action, user, revision=request.form.get("visto", type=int), reason=reason)
        except Refused as e:
            if e.code == "condicao" and action == "devolver" and len(reason) < REASON_MIN:
                errors["reason"] = e.text
            else:
                errors["_"] = e.text
        else:
            refresh(db, cid)
            flash("Campanha aprovada. A equipe recebe aviso por e-mail." if action == "aprovar" else "Campanha devolvida com o motivo. A equipe recebe aviso por e-mail.")
            return redirect(url_for("fund_states.admin_queue"), code=303)
        camp = fcamp.campaign(db, cid)
    ctx = fcamp.context(db, camp, g, c, user, 7)
    rev = current_revision(db, camp)
    sig1, sig2 = signatures(db, rev)
    blocks = doc_blocks(db, rev) if rev else []
    ctx.update(detail=True, rev=rev, sig1=sig1, sig2=sig2, blocks=blocks, toc=fund_sign.clauses(blocks), risks=risks(db, camp, g, c),
               summary=summary(rev["snapshot"], False) if rev else [], form_errors=errors, reason=reason, st=view(db, camp, g, user),
               subnav=fundraising.subnav("fila"), when=fund_sign.when, cpf_masked=fund_sign.cpf_masked, hash_blocks=fund_sign.hash_blocks,
               representation=dict(fund_sign.REPRESENTATION),
               charge_modes=[("", "O da igreja (" + fund_connect.MODES[fund_connect.charge_mode(fund_connect.account(db, g["id"]))].lower() + ")")]
               + list(fund_connect.MODES.items()))
    status = 422 if errors else 200
    return fund_sign._no_store((render_template("admin_fund_queue.html", **ctx), status))
