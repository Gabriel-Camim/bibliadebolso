"""Arrecadação, etapa 5: a campanha em rascunho e o assistente de criação em 7 etapas.

O que existe nesta etapa
  - Tabelas da campanha desde o rascunho: fund_campaigns (dados de cada etapa, revisão de edição para detectar duas pessoas
    na mesma etapa, política, taxa e termo congelados depois, na etapa 6), fund_plan_items (plano de uso: nome, detalhe,
    valor, ordem, fornecedor e anexo opcional de orçamento), fund_photos (capa e galeria, com recortes 4:3 e 16:9 pelo
    mesmo ponto de enquadramento, descrição obrigatória, impressão perceptual para achar foto repetida), fund_files
    (orçamentos anexados) e fund_draft_log (quem gravou qual etapa e quando).
  - Assistente /campanhas/<id>/criar/<etapa>: uma página por etapa, cada uma com POST próprio que grava no servidor. Funciona
    sem JavaScript (botões de enviar para subir, descer, tirar, consertar a soma); o script só melhora (soma ao vivo,
    enquadrar com o dedo, contadores, guardar no aparelho sem conexão).
  - Erros de regra (soma, tetos, frase proibida, foto sem descrição) aparecem na etapa depois da primeira gravação e não
    impedem seguir: só o envio exige tudo pronto. Texto que não dá para ler (valor "abc") segura na mesma etapa.
  - "Enviar para assinatura" passa a campanha para a máquina de estados da etapa 6 (fund_states): congela a política, a
    taxa, a fotografia e o termo, e leva às duas assinaturas. Enquanto espera assinatura, o assistente ainda grava; se o
    conteúdo mudar, o envio é desfeito e a campanha volta a rascunho. Depois das assinaturas, o assistente só mostra.

Quem pode: o responsável pela página (groups.owner_id) e quem tem a permissão arrecadacao na equipe. O dono do site não
edita campanhas das igrejas. Com o módulo desligado em /ademir, tudo dá 404 para todos menos o dono do site.
Valores em centavos, datas de calendário em AAAA-MM-DD (horário de Brasília), instantes em segundos UTC.
"""
import hashlib
import io
import json
import re
import secrets
import time
import unicodedata
from datetime import date, datetime, timedelta

from flask import Blueprint, Response, abort, flash, redirect, render_template, request, url_for

import fund_connect
import fund_sign
import fundraising
import staff
from accounts import _is_owner, current_user, login_required
from core import get_db

bp = Blueprint("fund_campaigns", __name__)
staff.LOG_TEXT.update({"arrecadacao_rascunho": "começou o rascunho de uma campanha", "arrecadacao_pronta": "marcou uma campanha como pronta para assinatura",
                       "arrecadacao_rascunho_apagado": "apagou o rascunho de uma campanha"})

BRT = fundraising.BRT
STEPS = ((1, "Antes de começar"), (2, "Propósito"), (3, "Fotos"), (4, "História"), (5, "Plano de uso e meta"),
         (6, "Prazo, local e regras"), (7, "Revisão"))
STEP_NAME = dict(STEPS)
STEP_HEAD = {1: "Antes de começar", 2: "O que a campanha quer fazer", 3: "Fotos da campanha", 4: "A história",
             5: "Para onde vai o dinheiro", 6: "Prazo, local e regras", 7: "Revisão"}
EDITABLE = ("rascunho", "aguarda_responsavel", "aguarda_tesouraria")     # depois disso, mudar só por aditivo (etapa 17)
DRAFTS_MAX = 10
TITLE_MIN, TITLE_MAX = 5, 70
SUMMARY_MIN, SUMMARY_MAX = 20, 140
STORY_MAX = 6000
ITEMS_MAX, ITEM_MIN_CENTS = 20, 5000
LABEL_MIN, LABEL_MAX, DETAIL_MAX, SUPPLIER_MAX = 2, 60, 140, 80
PLAN_TEXT_MIN, PLAN_TEXT_MAX = 5, 140
PRESET_NOTE_MAX = 60
PLACE_MAX = 120
ALT_MIN, ALT_MAX = 10, 240
NEW_COVER_ALT = "Descreva a foto nova antes de trocar a capa. Sem a descrição, a capa no ar continua a mesma."
PHOTO_MAX_BYTES = 15 * 1024 * 1024
GALLERY_MIN_EDGE = 800
PHOTO_EDGE = 1600
WIDE = (1200, 675)
MINI = (480, 360)
DUP_DISTANCE = 6            # bits diferentes (de 64) para duas fotos contarem como a mesma
QUOTE_MAX_BYTES = 5 * 1024 * 1024
OPEN_STATES = ("agendada", "aberta", "pausada")
PUBLIC_PHOTO_STATES = ("aberta", "pausada", "encerrada", "concluida")     # fotos que o público vê (página da campanha, etapa 7)
STORY_QUESTIONS = ("Qual é a necessidade? Desde quando?", "Quem usa o lugar ou é atendido?", "O que já foi feito até aqui?",
                   "O que muda quando a meta for alcançada?")


def init(db):
    db.executescript("""
        -- Sem chave estrangeira em cascata para igreja e pessoa: a campanha e o que ela assinou ficam mesmo que a página
        -- ou a conta de quem criou deixem de existir.
        CREATE TABLE IF NOT EXISTS fund_campaigns (
            id INTEGER PRIMARY KEY AUTOINCREMENT, group_id INTEGER NOT NULL, status TEXT NOT NULL DEFAULT 'rascunho',
            edit_rev INTEGER NOT NULL DEFAULT 1, revision INTEGER NOT NULL DEFAULT 0,
            title TEXT NOT NULL DEFAULT '', slug TEXT NOT NULL DEFAULT '', category TEXT NOT NULL DEFAULT '',
            summary TEXT NOT NULL DEFAULT '', story TEXT NOT NULL DEFAULT '',
            goal_cents INTEGER, reserve_cents INTEGER NOT NULL DEFAULT 0,
            surplus_plan TEXT NOT NULL DEFAULT '', shortfall_mode TEXT NOT NULL DEFAULT 'ordem', shortfall_plan TEXT NOT NULL DEFAULT '',
            preset_notes TEXT NOT NULL DEFAULT '{}',
            start_mode TEXT NOT NULL DEFAULT 'aprovada', starts_on TEXT NOT NULL DEFAULT '', ends_on TEXT NOT NULL DEFAULT '',
            on_goal TEXT NOT NULL DEFAULT 'continuar',
            place_mode TEXT NOT NULL DEFAULT 'igreja', place_label TEXT NOT NULL DEFAULT '', lat REAL, lng REAL,
            place_approx INTEGER NOT NULL DEFAULT 1,
            talk_on INTEGER NOT NULL DEFAULT 1, comments_review INTEGER NOT NULL DEFAULT 0, announce INTEGER NOT NULL DEFAULT 1,
            has_minors INTEGER, minors_ok INTEGER NOT NULL DEFAULT 0,
            policy_version_id INTEGER, fee_bps INTEGER, fee_fixed_cents INTEGER, contract_version_id INTEGER,
            steps_done TEXT NOT NULL DEFAULT '',
            ready_at INTEGER, ready_by INTEGER, ready_rev INTEGER,
            created_by INTEGER, updated_by INTEGER, created INTEGER NOT NULL, updated INTEGER NOT NULL
        );
        CREATE INDEX IF NOT EXISTS fund_campaigns_group ON fund_campaigns(group_id, status);
        CREATE TABLE IF NOT EXISTS fund_plan_items (
            id INTEGER PRIMARY KEY AUTOINCREMENT, campaign_id INTEGER NOT NULL, position INTEGER NOT NULL,
            label TEXT NOT NULL DEFAULT '', detail TEXT NOT NULL DEFAULT '', planned_cents INTEGER,
            supplier TEXT NOT NULL DEFAULT '', quote_id TEXT
        );
        CREATE INDEX IF NOT EXISTS fund_plan_items_campaign ON fund_plan_items(campaign_id, position);
        CREATE TABLE IF NOT EXISTS fund_photos (
            id TEXT PRIMARY KEY, campaign_id INTEGER NOT NULL, role TEXT NOT NULL CHECK(role IN ('capa','galeria')),
            position INTEGER NOT NULL DEFAULT 0, mime TEXT NOT NULL, w INTEGER NOT NULL, h INTEGER NOT NULL,
            src_w INTEGER NOT NULL, src_h INTEGER NOT NULL, data BLOB NOT NULL, thumb BLOB NOT NULL, wide BLOB NOT NULL,
            fx REAL NOT NULL DEFAULT 0.5, fy REAL NOT NULL DEFAULT 0.5, alt_text TEXT NOT NULL DEFAULT '',
            phash TEXT NOT NULL, sha256 TEXT NOT NULL, dup_campaign_id INTEGER, uploaded_by INTEGER, created INTEGER NOT NULL
        );
        CREATE INDEX IF NOT EXISTS fund_photos_campaign ON fund_photos(campaign_id, role, position);
        CREATE TABLE IF NOT EXISTS fund_files (
            id TEXT PRIMARY KEY, campaign_id INTEGER NOT NULL, mime TEXT NOT NULL, name TEXT NOT NULL, size INTEGER NOT NULL,
            sha256 TEXT NOT NULL, data BLOB NOT NULL, uploaded_by INTEGER, created INTEGER NOT NULL
        );
        CREATE INDEX IF NOT EXISTS fund_files_campaign ON fund_files(campaign_id);
        CREATE TABLE IF NOT EXISTS fund_draft_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT, campaign_id INTEGER NOT NULL, step INTEGER NOT NULL, edit_rev INTEGER NOT NULL,
            user_id INTEGER, created INTEGER NOT NULL
        );
        CREATE INDEX IF NOT EXISTS fund_draft_log_campaign ON fund_draft_log(campaign_id, id DESC);
    """)


def _now():
    return int(time.time())


def today():
    return datetime.now(BRT).date()


def letters(text):
    """Letras que contam para o mínimo da história: tudo menos espaço."""
    return len(re.sub(r"\s", "", text or ""))


def clean(text, limit):
    text = unicodedata.normalize("NFC", (text or "").replace("\r\n", "\n").replace("\r", "\n"))
    text = "\n".join(line.rstrip() for line in text.split("\n")).strip()
    return text[:limit]


def one_line(text, limit):
    return re.sub(r"\s+", " ", clean(text, limit * 2)).strip()[:limit]


def slugify(text):
    text = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "-", text).strip("-")[:60] or "campanha"


def money(cents, short=False):
    return fundraising.money(cents, short)


def money_input(cents):
    return fundraising.money_input(cents) if cents is not None else ""


def parse_date(text):
    """'2027-01-10' (campo de data) ou '10/01/2027' → date. Vazio → ''. Inválido → None."""
    text = (text or "").strip()
    if not text:
        return ""
    for fmt in ("%Y-%m-%d", "%d/%m/%Y"):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    return None


def show_date(iso, fmt="%d/%m/%Y"):
    try:
        return datetime.strptime(iso, "%Y-%m-%d").strftime(fmt) if iso else ""
    except ValueError:
        return ""


# ───────── leitura
def campaign(db, cid):
    row = db.execute("SELECT * FROM fund_campaigns WHERE id=?", (cid,)).fetchone()
    if row is None:
        return None
    out = dict(row)
    try:
        out["presets"] = json.loads(row["preset_notes"] or "{}")
    except ValueError:
        out["presets"] = {}
    out["done"] = {int(x) for x in (row["steps_done"] or "").split(",") if x.isdigit()}
    return out


def plan_items(db, cid):
    rows = db.execute("""SELECT i.*, f.name AS quote_name, f.size AS quote_size FROM fund_plan_items i
                         LEFT JOIN fund_files f ON f.id=i.quote_id WHERE i.campaign_id=? ORDER BY i.position, i.id""", (cid,))
    return [dict(r) for r in rows]


def crop_box(w, h, ratio, fx, fy):
    """O maior retângulo com a proporção pedida, centrado no ponto de enquadramento (fx, fy de 0 a 1), dentro da foto."""
    if w / h > ratio:
        ch, cw = h, max(1, round(h * ratio))
    else:
        cw, ch = w, max(1, round(w / ratio))
    x = min(max(round(fx * w - cw / 2), 0), w - cw)
    y = min(max(round(fy * h - ch / 2), 0), h - ch)
    return x, y, cw, ch


def object_position(w, h, ratio, fx, fy):
    """O mesmo recorte em CSS (object-fit: cover): object-position em porcentagem."""
    x, y, cw, ch = crop_box(w, h, ratio, fx, fy)
    px = round(100 * x / (w - cw)) if w > cw else 50
    py = round(100 * y / (h - ch)) if h > ch else 50
    return f"{px}% {py}%"


def photos(db, cid):
    out = {"capa": None, "galeria": []}
    for r in db.execute("""SELECT id, campaign_id, role, position, w, h, src_w, src_h, fx, fy, alt_text, dup_campaign_id, created
                           FROM fund_photos WHERE campaign_id=? ORDER BY role, position, created""", (cid,)):
        p = dict(r, pos43=object_position(r["w"], r["h"], 4 / 3, r["fx"], r["fy"]), pos169=object_position(r["w"], r["h"], 16 / 9, r["fx"], r["fy"]),
                 url=url_for("fund_campaigns.photo", cid=cid, pid=r["id"]))
        if r["role"] == "capa":
            out["capa"] = p
        else:
            out["galeria"].append(p)
    return out


def last_save(db, cid):
    row = db.execute("""SELECT l.*, COALESCE(NULLIF(pr.display_name,''), u.name) AS name FROM fund_draft_log l
                        LEFT JOIN users u ON u.id=l.user_id LEFT JOIN user_profiles pr ON pr.user_id=l.user_id
                        WHERE l.campaign_id=? ORDER BY l.id DESC LIMIT 1""", (cid,)).fetchone()
    return dict(row) if row else None


def saved_text(save, user):
    if not save:
        return ""
    when = datetime.fromtimestamp(save["created"], BRT)
    at = f"às {when:%H:%M}" if when.date() == today() else f"em {when:%d/%m} às {when:%H:%M}"
    who = "você" if user and save["user_id"] == user["id"] else (save["name"] or "alguém da equipe")
    return f"Rascunho salvo {at} por {who}"


def church_campaigns(db, group_id):
    rows = db.execute("SELECT * FROM fund_campaigns WHERE group_id=? ORDER BY updated DESC", (group_id,)).fetchall()
    return [campaign(db, r["id"]) for r in rows]


def nth_campaign(db, camp):
    """Qual campanha da igreja esta é (1ª, 2ª...), contando as que já passaram do rascunho, e se é a primeira (teto menor:
    vale até a igreja ter uma campanha concluída, com as contas aprovadas)."""
    before = db.execute("SELECT count(*) AS n FROM fund_campaigns WHERE group_id=? AND id!=? AND status NOT IN ('rascunho','cancelada')",
                        (camp["group_id"], camp["id"])).fetchone()["n"]
    concluded = db.execute("SELECT 1 FROM fund_campaigns WHERE group_id=? AND status='concluida' LIMIT 1", (camp["group_id"],)).fetchone()
    return before + 1, concluded is None


def open_count(db, group_id):
    marks = ",".join("?" * len(OPEN_STATES))
    return db.execute(f"SELECT count(*) AS n FROM fund_campaigns WHERE group_id=? AND status IN ({marks})", (group_id, *OPEN_STATES)).fetchone()["n"]


# ───────── quem pode
def can_edit(db, g, user):
    """Responsável pela página ou alguém da equipe com arrecadação. O dono do site não, mesmo com todas as permissões."""
    if not user:
        return False
    if g["owner_id"] == user["id"]:
        return True
    return not _is_owner(user) and "arrecadacao" in staff.perms(db, g["id"], user)


def church_of(db, group_id):
    import churches
    g = db.execute("SELECT * FROM groups WHERE id=?", (group_id,)).fetchone()
    c = churches.profile(db, group_id) if g else None
    return (g, c) if g and c else (None, None)


def _load(db, cid, user):
    """(campanha, grupo, perfil da igreja) para quem pode editar; 404 para os outros."""
    if not fund_sign.module_visible(db, user):
        abort(404)
    camp = campaign(db, cid)
    if camp is None:
        abort(404)
    g, c = church_of(db, camp["group_id"])
    if g is None or g["hidden"] or not can_edit(db, g, user):
        abort(404)
    import social
    social.gate()
    return camp, g, c


def new_draft_block(db, g):
    """Motivo pelo qual a igreja não abre rascunho novo agora, ou ''. Antes da liberação o rascunho é permitido: a campanha só
    vai para assinatura quando a igreja estiver liberada e com a conta pronta."""
    acc = fund_connect.account(db, g["id"])
    if acc and acc["status"] == "suspensa":
        return "A arrecadação da igreja está suspensa. Não dá para começar campanhas enquanto durar a suspensão."
    n = db.execute("SELECT count(*) AS n FROM fund_campaigns WHERE group_id=? AND status='rascunho'", (g["id"],)).fetchone()["n"]
    if n >= DRAFTS_MAX:
        return f"A igreja já tem {DRAFTS_MAX} rascunhos. Termine ou apague um para começar outro."
    return ""


# ───────── conteúdo proibido
_RULES = (   # (chave, palavras da regra na política, frase do aviso, padrões que acham o trecho)
    ("barganha", r"b[eê]n[cç][aã]o|cura|prosperidade",
     "Pela política do site, a campanha não pode prometer bênção, cura ou prosperidade em troca de contribuição.",
     (r"\b(?:quem|que|todos? (?:os )?que|todo aquele que|se voc[eê]s?|cada (?:um|irm[aã]o|pessoa) que)\b[^.!?\n]{0,60}?"
      r"\b(?:contribu|doa|d[aáê]\b|der\b|derem\b|ofert|sem(?:e|ear)|invest|ajudar)\w*[^.!?\n]{0,80}?"
      r"\b(?:receb|ganh|ter[aá]\b|ter[aã]o\b|alcan[cç]|colh|herd|ser[aá]\b|ser[aã]o\b|vai\s+ter)\w*[^.!?\n]{0,60}?"
      r"(?:b[eê]n[cç][aãõ]|\bcura|\bcurad|prosper|dobro|multiplic|milagre|vit[oó]ria financeira|cent[eu]plo|cem vezes)[^.!?\n]*[.!?]?",
      r"\b(?:sua|a)\s+(?:semente|oferta|contribui[cç][aã]o)\b[^.!?\n]{0,50}?\b(?:volta|retorna|multiplica|rende)\w*[^.!?\n]{0,50}?"
      r"(?:dobro|cem vezes|multiplicad|cent[eu]plo|b[eê]n[cç])[^.!?\n]*[.!?]?",
      r"\b(?:b[eê]n[cç][aã]o|cura|prosperidade|milagre)\b[^.!?\n]{0,30}?\bem troca\b[^.!?\n]*[.!?]?")),
    ("sorteio", r"sorteio|rifa|pr[eê]mio",
     "Pela política do site, a campanha não pode ter sorteio, rifa ou prêmio.",
     (r"[^.!?\n]*\b(?:rifas?|sorteios?|sortear|sorteado|sorteada|bilhetes? premiados?|concorrer[aã]o? a)\b[^.!?\n]*[.!?]?",)),
    ("politica", r"pol[ií]tic|partid",
     "Pela política do site, a campanha não pode ter fins político-partidários.",
     (r"[^.!?\n]*\b(?:votem|vote em|candidat[oa]s?|campanha eleitoral|elei[cç][oõ]es|partido pol[ií]tico)\b[^.!?\n]*[.!?]?",)),
    ("divida", r"d[ií]vida",
     "Pela política do site, a campanha não pode arrecadar para dívida pessoal de pessoa física.",
     (r"[^.!?\n]*\b(?:quitar|pagar)\b[^.!?\n]{0,30}\bd[ií]vidas?\b[^.!?\n]{0,40}"
      r"\b(?:pessoal|pessoais|do irm[aã]o|da irm[aã]|do pastor|da pastora|da fam[ií]lia|de um membro|dele|dela)\b[^.!?\n]*[.!?]?",)),
)


def prohibited_rules(pol):
    """As regras da política que o assistente confere: as conhecidas (pelas palavras da linha) e, nas outras linhas, os
    trechos entre aspas, conferidos ao pé da letra."""
    out = []
    for line in (pol.get("prohibited") or "").split("\n"):
        line = line.strip()
        if not line:
            continue
        hit = next((r for r in _RULES if re.search(r[1], line, re.I)), None)
        if hit:
            if all(o[0] != hit[0] for o in out):
                out.append((hit[0], hit[2], [re.compile(p, re.I) for p in hit[3]]))
            continue
        quoted = re.findall(r"[“\"]([^”\"]{3,80})[”\"]", line)
        if quoted:
            out.append(("lista", f"Pela política do site, isto não é permitido nas campanhas: {line.rstrip('.')}.",
                        [re.compile(r"[^.!?\n]*" + re.escape(q) + r"[^.!?\n]*[.!?]?", re.I) for q in quoted]))
    return out


def prohibited(text, rules):
    """(frase do aviso, trecho) da primeira regra que o texto fere, ou None."""
    if not text:
        return None
    for _, message, patterns in rules:
        for p in patterns:
            m = p.search(text)
            if m:
                piece = re.sub(r"\s+", " ", m.group(0)).strip(" ,;:")
                if len(piece) > 120:
                    piece = piece[:117].rstrip() + "…"
                return message, piece
    return None


def prohibited_message(found):
    message, piece = found
    return f"{message} Tire o trecho “{piece}” para continuar."


# ───────── fotos
class PhotoError(ValueError):
    pass


def dhash(image):
    """Impressão perceptual simples (diferença entre vizinhos, 8 × 8): fotos iguais com outro tamanho, outra compressão ou um
    leve ajuste de cor dão o mesmo número, ou quase."""
    from PIL import Image
    small = image.convert("L").resize((9, 8), Image.LANCZOS)
    px = small.tobytes()
    bits = 0
    for row in range(8):
        for col in range(8):
            bits = (bits << 1) | (1 if px[row * 9 + col] > px[row * 9 + col + 1] else 0)
    return f"{bits:016x}"


def distance(a, b):
    return bin(int(a, 16) ^ int(b, 16)).count("1")


def _encode(image, size, quality):
    from PIL import Image
    out = io.BytesIO()
    image.resize(size, Image.LANCZOS).save(out, "WEBP", quality=quality, method=4)
    return out.getvalue()


def crops(big_bytes, fx, fy):
    """(16:9 para compartilhar, 4:3 pequena para o mapa e os cartões) com o mesmo ponto de enquadramento."""
    from PIL import Image
    image = Image.open(io.BytesIO(big_bytes))
    image.load()
    w, h = image.size
    x, y, cw, ch = crop_box(w, h, 16 / 9, fx, fy)
    wide = image.crop((x, y, x + cw, y + ch))
    wide_size = WIDE if cw >= WIDE[0] else (cw, round(cw * 9 / 16))
    x, y, cw, ch = crop_box(w, h, 4 / 3, fx, fy)
    mini = image.crop((x, y, x + cw, y + ch))
    return _encode(wide, wide_size, 80), _encode(mini, MINI if cw >= MINI[0] else (cw, round(cw * 3 / 4)), 74)


def read_photo(raw, cover):
    """Confere e prepara uma foto enviada: (grande em WebP, largura, altura, largura e altura originais, impressão perceptual).
    Tira localização e todos os dados do celular (a foto é decodificada e gravada de novo, sem EXIF)."""
    from PIL import Image
    import social
    if len(raw) > PHOTO_MAX_BYTES:
        mb = len(raw) / 1024 / 1024
        raise PhotoError(f"A foto tem {mb:.0f} MB. O limite é {PHOTO_MAX_BYTES // 1024 // 1024} MB.")
    not_photo = "Este arquivo não é uma foto. Envie JPG, PNG ou WEBP."
    try:
        head = Image.open(io.BytesIO(raw))
        fmt, (w, h) = head.format, head.size
        orientation = head.getexif().get(0x0112, 1)
    except Exception:
        raise PhotoError(not_photo)
    if fmt not in ("JPEG", "MPO", "PNG", "WEBP"):
        raise PhotoError(not_photo)
    if orientation in (5, 6, 7, 8):
        w, h = h, w
    if cover and (w < fundraising.PHOTO_MIN[0] or h < fundraising.PHOTO_MIN[1]):
        raise PhotoError(f"A foto tem {w} × {h}. Envie uma com pelo menos {fundraising.PHOTO_MIN[0]} × {fundraising.PHOTO_MIN[1]}.")
    if not cover and max(w, h) < GALLERY_MIN_EDGE:
        raise PhotoError(f"A foto tem {w} × {h}. Envie uma com pelo menos {GALLERY_MIN_EDGE} pixels no lado maior.")
    try:
        done = social._process_image(raw, PHOTO_EDGE)
    except ValueError as err:
        raise PhotoError(str(err))
    if done is None:
        raise PhotoError(not_photo)
    big, _, bw, bh = done
    image = Image.open(io.BytesIO(big))
    image.load()
    return big, bw, bh, w, h, dhash(image)


def find_duplicate(db, cid, phash):
    """A outra campanha do site que já tem esta foto (ou quase igual), ou None."""
    for r in db.execute("SELECT campaign_id, phash FROM fund_photos WHERE campaign_id!=?", (cid,)):
        if distance(r["phash"], phash) <= DUP_DISTANCE:
            return r["campaign_id"]
    return None


def store_photo(db, camp, user, raw, role):
    """Grava uma foto da campanha (capa troca a anterior). Devolve (id, aviso de foto repetida ou ''). Levanta PhotoError."""
    cover = role == "capa"
    if not cover:
        n = db.execute("SELECT count(*) AS n FROM fund_photos WHERE campaign_id=? AND role='galeria'", (camp["id"],)).fetchone()["n"]
        if n >= fundraising.GALLERY_MAX:
            raise PhotoError(f"A galeria já tem {fundraising.GALLERY_MAX} fotos, o máximo.")
    sha = hashlib.sha256(raw).hexdigest()
    if db.execute("SELECT 1 FROM fund_photos WHERE campaign_id=? AND sha256=?", (camp["id"], sha)).fetchone():
        raise PhotoError("Esta foto já está nesta campanha.")
    big, w, h, sw, sh, phash = read_photo(raw, cover)
    wide, mini = crops(big, 0.5, 0.5)
    dup = find_duplicate(db, camp["id"], phash)
    pid = secrets.token_urlsafe(12)
    if cover:
        db.execute("DELETE FROM fund_photos WHERE campaign_id=? AND role='capa'", (camp["id"],))
        pos = 0
    else:
        pos = db.execute("SELECT COALESCE(max(position),0)+1 AS p FROM fund_photos WHERE campaign_id=? AND role='galeria'", (camp["id"],)).fetchone()["p"]
    db.execute("""INSERT INTO fund_photos(id,campaign_id,role,position,mime,w,h,src_w,src_h,data,thumb,wide,fx,fy,alt_text,phash,sha256,
                  dup_campaign_id,uploaded_by,created) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,0.5,0.5,'',?,?,?,?,?)""",
               (pid, camp["id"], role, pos, "image/webp", w, h, sw, sh, big, mini, wide, phash, sha, dup, user["id"], _now()))
    return pid, ("Esta foto já aparece em outra campanha do site. Envie uma foto tirada pela igreja." if dup else "")


def set_focus(db, cid, pid, fx, fy):
    row = db.execute("SELECT data, fx, fy FROM fund_photos WHERE id=? AND campaign_id=?", (pid, cid)).fetchone()
    if row is None or (abs(row["fx"] - fx) < 0.005 and abs(row["fy"] - fy) < 0.005):
        return
    wide, mini = crops(bytes(row["data"]), fx, fy)
    db.execute("UPDATE fund_photos SET fx=?, fy=?, wide=?, thumb=? WHERE id=?", (fx, fy, wide, mini, pid))


# ───────── orçamento anexado
QUOTE_KINDS = ((b"%PDF-", "application/pdf", "pdf"), (b"\xff\xd8\xff", "image/jpeg", "jpg"), (b"\x89PNG\r\n\x1a\n", "image/png", "png"))


def store_quote(db, camp, user, upload):
    raw = upload.read(QUOTE_MAX_BYTES + 1)
    if not raw:
        return None
    if len(raw) > QUOTE_MAX_BYTES:
        raise PhotoError(f"O orçamento passa de {QUOTE_MAX_BYTES // 1024 // 1024} MB. Envie um arquivo menor.")
    kind = next((k for k in QUOTE_KINDS if raw.startswith(k[0])), None)
    if kind is None and raw[:4] == b"RIFF" and raw[8:12] == b"WEBP":
        kind = (b"", "image/webp", "webp")
    if kind is None:
        raise PhotoError("Envie o orçamento em PDF, JPG, PNG ou WEBP.")
    base = re.sub(r"[^A-Za-z0-9._ -]+", "", unicodedata.normalize("NFKD", upload.filename or "").encode("ascii", "ignore").decode())
    base = re.sub(r"\.[A-Za-z0-9]{1,5}$", "", base).strip(" .-_")[:60] or "orcamento"
    fid = secrets.token_urlsafe(12)
    db.execute("INSERT INTO fund_files(id,campaign_id,mime,name,size,sha256,data,uploaded_by,created) VALUES(?,?,?,?,?,?,?,?,?)",
               (fid, camp["id"], kind[1], f"{base}.{kind[2]}", len(raw), hashlib.sha256(raw).hexdigest(), raw, user["id"], _now()))
    return fid


# ───────── conferências de cada etapa
def categories(pol):
    """As categorias que a política deixa usar: [(chave, nome)]. A mensal nunca, nesta versão."""
    cats = pol.get("categories") or {}
    return [(key, name) for key, name, *_ in fundraising.CATEGORIES if key != "mensal" and (cats.get(key) or {}).get("on")]


def plan_totals(items, camp):
    total = sum(i["planned_cents"] or 0 for i in items)
    reserve = camp["reserve_cents"] or 0
    goal = camp["goal_cents"]
    return {"sum": total, "reserve": reserve, "planned": total + reserve, "goal": goal,
            "diff": None if goal is None else goal - total - reserve}


def goal_limit(db, camp, pol):
    """(teto da meta para esta campanha, texto da dica)."""
    n, first = nth_campaign(db, camp)
    if first:
        cap = min(pol["first_goal_max_cents"], pol["goal_max_cents"])
        hint = (f"É a primeira campanha da igreja. Pela política do site, a primeira pode ir até {money(cap, True)}. "
                "O teto sobe depois da primeira prestação de contas aprovada." if n == 1 else
                f"É a {n}ª campanha da igreja, e nenhuma foi concluída com as contas aprovadas. Até lá, a meta pode ir até {money(cap, True)}.")
    else:
        cap = pol["goal_max_cents"]
        hint = f"É a {n}ª campanha da igreja. Pela política do site, a meta pode ir de {money(pol['goal_min_cents'], True)} a {money(cap, True)}."
    return cap, hint


def duration_bounds(camp, pol):
    """(primeiro dia em que pode terminar, último dia em que pode terminar, a partir de quando conta)."""
    start = parse_date(camp["starts_on"]) if camp["start_mode"] == "data" else None
    base = start if isinstance(start, date) and start >= today() else today()
    return base + timedelta(days=pol["duration_min_days"]), base + timedelta(days=pol["duration_max_days"]), base


def check(db, camp, items, pics, pol, g, c):
    """Os erros de regra de cada etapa: {etapa: {campo: frase}}. Valem para a revisão e para o envio."""
    rules = prohibited_rules(pol)
    out = {n: {} for n, _ in STEPS}

    def bad(step, key, text):
        out[step].setdefault(key, text)

    def scan(step, key, text):
        found = prohibited(text, rules)
        if found:
            bad(step, key, prohibited_message(found))

    # 2. propósito
    title = camp["title"]
    if len(title) < TITLE_MIN:
        bad(2, "title", f"Escreva um título com pelo menos {TITLE_MIN} letras." if title else "Escreva o título da campanha.")
    scan(2, "title", title)
    if camp["category"] not in dict(categories(pol)):
        bad(2, "category", "Escolha uma categoria.")
    if len(camp["summary"]) < SUMMARY_MIN:
        bad(2, "summary", f"Escreva o resumo em uma frase, com pelo menos {SUMMARY_MIN} letras.")
    scan(2, "summary", camp["summary"])

    # 3. fotos
    cover = pics["capa"]
    if cover is None:
        bad(3, "capa", "Envie a foto de capa. Ela é obrigatória.")
    elif len(cover["alt_text"]) < ALT_MIN:
        bad(3, "alt_" + cover["id"], "Descreva a capa para quem não enxerga a tela.")
    for i, p in enumerate(pics["galeria"], start=2):
        if len(p["alt_text"]) < ALT_MIN:
            bad(3, "alt_" + p["id"], "Falta descrever esta foto")
    if camp["has_minors"] is None and (cover or pics["galeria"]):
        bad(3, "minors", "Diga se aparecem crianças ou adolescentes nas fotos.")
    elif camp["has_minors"] and not camp["minors_ok"]:
        bad(3, "minors_ok", "Marque a autorização ou tire as fotos com crianças.")

    # 4. história
    need = pol["story_min"]
    have = letters(camp["story"])
    if have < need:
        bad(4, "story", f"A história tem {have} letras. Escreva pelo menos {need}." if have else f"Conte a história, com pelo menos {need} letras.")
    scan(4, "story", camp["story"])

    # 5. plano de uso e meta
    tot = plan_totals(items, camp)
    if not items:
        bad(5, "items", "Liste pelo menos um item: o que será comprado ou pago.")
    for n, it in enumerate(items, start=1):
        key = f"i{n}"
        if len(it["label"]) < LABEL_MIN:
            bad(5, key + "_label", f"Diga o que é o item {n}.")
        if it["planned_cents"] is None:
            bad(5, key + "_value", f"Diga o valor do item {n}.")
        elif it["planned_cents"] < ITEM_MIN_CENTS:
            bad(5, key + "_value", f"Cada item precisa ser de pelo menos {money(ITEM_MIN_CENTS, True)}.")
        scan(5, key + "_label", it["label"])
        scan(5, key + "_detail", it["detail"])
    max_reserve = tot["sum"] * pol["reserve_max_pct"] // 100
    if tot["reserve"] > max_reserve:
        bad(5, "reserve", f"A reserva pode ser de até {pol['reserve_max_pct']}% da soma dos itens: {money(max_reserve)}.")
    cap, _ = goal_limit(db, camp, pol)
    if tot["goal"] is None:
        bad(5, "goal", "Diga a meta da campanha.")
    elif tot["goal"] < pol["goal_min_cents"]:
        bad(5, "goal", f"A meta precisa ser de pelo menos {money(pol['goal_min_cents'], True)}.")
    elif tot["goal"] > cap:
        n, first = nth_campaign(db, camp)
        bad(5, "goal", f"Pela política do site, {'a primeira campanha' if first else 'a meta'} pode ir até {money(cap, True)}.")
    if items and tot["goal"] is not None and tot["diff"]:
        bad(5, "sum", f"Faltam {money(tot['diff'])} para o plano bater com a meta. Quem contribui precisa saber para onde vai cada real."
            if tot["diff"] > 0 else f"O plano passa da meta em {money(-tot['diff'])}. A soma dos itens e da reserva precisa ser igual à meta.")
    if len(camp["surplus_plan"]) < PLAN_TEXT_MIN:
        bad(5, "surplus", "Diga para onde vai o dinheiro que sobrar.")
    scan(5, "surplus", camp["surplus_plan"])
    if camp["shortfall_mode"] == "outro":
        if len(camp["shortfall_plan"]) < PLAN_TEXT_MIN:
            bad(5, "shortfall", "Escreva para onde vai o valor se a meta não for alcançada.")
        scan(5, "shortfall", camp["shortfall_plan"])
    elif camp["shortfall_mode"] != "ordem":
        bad(5, "shortfall", "Diga para onde vai o valor se a meta não for alcançada.")
    for value, note in (camp["presets"] or {}).items():
        scan(5, f"preset_{value}", note)

    # 6. prazo, local e regras
    first_end, last_end, base = duration_bounds(camp, pol)
    if camp["start_mode"] == "data":
        start = parse_date(camp["starts_on"])
        if not isinstance(start, date):
            bad(6, "starts_on", "Escolha o dia em que a campanha começa.")
        elif start < today():
            bad(6, "starts_on", "O começo não pode ser antes de hoje.")
    end = parse_date(camp["ends_on"])
    if not isinstance(end, date):
        bad(6, "ends_on", "Escolha o dia em que a campanha termina.")
    elif end < first_end:
        bad(6, "ends_on", f"A campanha precisa durar pelo menos {pol['duration_min_days']} dias: termine em {first_end:%d/%m/%Y} ou depois.")
    elif end > last_end:
        bad(6, "ends_on", f"A campanha pode durar até {pol['duration_max_days']} dias: termine até {last_end:%d/%m/%Y}.")
    if camp["place_mode"] == "igreja" and (c.get("lat") is None or c.get("lng") is None):
        bad(6, "place", "A página da igreja não tem o local marcado no mapa. Marque outro endereço ou escolha não mostrar no mapa.")
    elif camp["place_mode"] == "outro":
        if camp["lat"] is None or camp["lng"] is None:
            bad(6, "place", "Marque o local no mapa.")
        if len(camp["place_label"]) < 3:
            bad(6, "place_label", "Escreva o bairro e a cidade do local.")
    return out


def steps_state(camp, errors):
    """Situação de cada etapa: 'pronta', 'erro' (já gravada, com erro) ou '' (ainda não gravada)."""
    out = {}
    for n, _ in STEPS:
        if n in camp["done"]:
            out[n] = "erro" if errors.get(n) else "pronta"
        else:
            out[n] = ""
    return out


def prerequisites(db, g, user, pol):
    """A lista "Antes de começar": a da etapa 4 (fund_connect.steps) e o que vale para campanhas."""
    items = fund_connect.steps(db, g, user, pol)
    cur = fund_sign.current_version(db, "campanha")
    items.append({"key": "termo_campanha", "title": "Termo da campanha publicado pela Bíblia de Bolso", "ok": cur is not None, "who": "site",
                  "who_text": "Quem resolve: a Bíblia de Bolso",
                  "detail": f"Versão {cur['number']}. O responsável assina quando a campanha for para assinatura." if cur else
                            "Sem o termo publicado, nenhuma campanha vai para assinatura."})
    n = open_count(db, g["id"])
    limit = pol["open_per_church"]
    items.append({"key": "abertas", "title": f"Campanhas abertas: {n} de {limit}", "ok": n < limit, "who": "responsavel",
                  "who_text": "Quem resolve: a equipe da igreja",
                  "detail": "Cabe mais uma." if n < limit else "Encerre uma campanha para abrir outra."})
    import fund_proofs                    # etapa 14: contas atrasadas de outra campanha bloqueiam o envio
    items.append(fund_proofs.prerequisite(db, g))
    if not pol["accept_new"]:
        items.append({"key": "pausa", "title": "Novas campanhas", "ok": False, "who": "site", "bad": True, "who_text": "Quem resolve: a Bíblia de Bolso",
                      "detail": "A Bíblia de Bolso pausou o envio de campanhas novas. O rascunho fica guardado."})
    return items


# ───────── quem seria avisado e quem assina
def audience(db, g, camp):
    """Quantas pessoas recebem o aviso de campanha nova: quem segue a página, os membros confirmados e quem segue quem
    criou a campanha ou o responsável. Cada pessoa conta uma vez; o responsável e quem criou ficam de fora, e os mesmos
    filtros do envio valem (bloqueio, conta desativada, menos de 12 anos, quem desligou os avisos de campanhas da igreja)."""
    import fund_notices
    return fund_notices.audience_count(db, g, camp)


def signers(db, g):
    """(nome do responsável, nomes de quem pode fazer a segunda assinatura: Tesouraria, outra pessoa, conta com 30 dias)."""
    import fund_states
    owner = fund_connect._owner(db, g["id"])
    return (owner["owner_name"] if owner else ""), [p["name"] for p in fund_states.cosigners(db, g)]


def needs_cosigner(pol, camp):
    return pol["cosigner"] == "sempre" or (camp["goal_cents"] or 0) >= pol["cosigner_above_cents"]


def proof_until(camp, pol):
    end = parse_date(camp["ends_on"])
    return (end + timedelta(days=pol["proof_deadline_days"])) if isinstance(end, date) else None


def missing_list(db, camp, g, user, pol, errors, prereq):
    """O que falta para enviar: [(etapa, frase)]."""
    out = []
    for it in prereq:
        if not it["ok"]:
            out.append((1, it["title"]))
    for n, _ in STEPS[1:6]:
        if n not in camp["done"] and n != 3:
            out.append((n, f"{STEP_NAME[n]}: etapa ainda não preenchida"))
            continue
        for text in errors.get(n, {}).values():
            out.append((n, f"{STEP_NAME[n]}: {text}"))
    resp, treasurers = signers(db, g)
    if needs_cosigner(pol, camp) and not treasurers:
        out.append((7, "Ninguém da equipe pode fazer a segunda assinatura. Precisa ser outra pessoa, com a permissão Tesouraria, "
                       "conta com mais de 30 dias e e-mail."))
    return out


# ───────── leitura do formulário de cada etapa
def _flag(form, key):
    return 1 if form.get(key) in ("1", "on", "sim") else 0


def read_step2(form, camp, pol):
    return {"title": one_line(form.get("title"), TITLE_MAX), "category": (form.get("category") or "")[:20],
            "summary": one_line(form.get("summary"), SUMMARY_MAX)}, {}


def read_step4(form, camp, pol):
    return {"story": clean(form.get("story"), STORY_MAX)}, {}


def read_items(form):
    """Itens do formulário, na ordem em que vieram: [{id, label, detail, value (texto), cents, supplier, quote_id}], erros."""
    try:
        n = min(int(form.get("n_items") or 0), ITEMS_MAX)
    except ValueError:
        n = 0
    items, errors = [], {}
    for i in range(n):
        p = f"it{i}_"
        if p + "label" not in form:
            continue
        raw = (form.get(p + "value") or "").strip()
        cents = fundraising.parse_money(raw)
        k = f"i{len(items) + 1}_value"
        if cents is None:
            errors[k] = "Escreva o valor só com números, como 1.250,00."
            cents = None
        elif cents == "":
            cents = None
        items.append({"id": (form.get(p + "id") or "").strip(), "label": one_line(form.get(p + "label"), LABEL_MAX),
                      "detail": one_line(form.get(p + "detail"), DETAIL_MAX), "value": raw[:20], "planned_cents": cents,
                      "supplier": one_line(form.get(p + "supplier"), SUPPLIER_MAX), "quote_id": None, "_index": i})
    return items, errors


def read_step5(form, camp, pol):
    errors = {}
    goal_raw = (form.get("goal") or "").strip()
    goal = fundraising.parse_money(goal_raw)
    if goal is None:
        errors["goal"] = "Escreva a meta só com números, como 42.000,00."
    reserve_raw = (form.get("reserve") or "").strip()
    reserve = fundraising.parse_money(reserve_raw)
    if reserve is None:
        errors["reserve"] = "Escreva a reserva só com números, como 1.000,00."
    presets = {}
    for value in pol["presets"]:
        note = one_line(form.get(f"preset_{value}"), PRESET_NOTE_MAX)
        if note:
            presets[str(value)] = note
    mode = form.get("shortfall_mode") if form.get("shortfall_mode") in ("ordem", "outro") else "ordem"
    values = {"goal_cents": goal if isinstance(goal, int) else None, "reserve_cents": reserve if isinstance(reserve, int) else 0,
              "surplus_plan": one_line(form.get("surplus_plan"), PLAN_TEXT_MAX), "shortfall_mode": mode,
              "shortfall_plan": one_line(form.get("shortfall_plan"), PLAN_TEXT_MAX) if mode == "outro" else "",
              "preset_notes": json.dumps(presets, ensure_ascii=False), "_goal_raw": goal_raw[:20], "_reserve_raw": reserve_raw[:20]}
    return values, errors


def read_step6(form, camp, pol):
    errors = {}
    start_mode = "data" if form.get("start_mode") == "data" else "aprovada"
    starts = parse_date(form.get("starts_on")) if start_mode == "data" else ""
    if starts is None:
        errors["starts_on"] = "Escreva a data como 10/01/2027."
    ends = parse_date(form.get("ends_on"))
    if ends is None:
        errors["ends_on"] = "Escreva a data como 10/01/2027."
    place = form.get("place_mode") if form.get("place_mode") in ("igreja", "outro", "oculto") else "igreja"
    lat = lng = None
    if place == "outro":
        try:
            lat = float(form.get("lat")) if (form.get("lat") or "").strip() else None
            lng = float(form.get("lng")) if (form.get("lng") or "").strip() else None
            if (lat is not None and not -90 <= lat <= 90) or (lng is not None and not -180 <= lng <= 180):
                raise ValueError
        except ValueError:
            errors["place"] = "As coordenadas não são válidas. Marque o local no mapa de novo."
            lat = lng = None
    talk = _flag(form, "talk_on")
    values = {"start_mode": start_mode, "starts_on": starts.isoformat() if isinstance(starts, date) else "",
              "ends_on": ends.isoformat() if isinstance(ends, date) else "", "on_goal": "encerrar" if form.get("on_goal") == "encerrar" else "continuar",
              "place_mode": place, "place_label": one_line(form.get("place_label"), PLACE_MAX) if place == "outro" else "",
              "lat": None if lat is None else round(lat, 6), "lng": None if lng is None else round(lng, 6),
              "place_approx": _flag(form, "place_approx") if place == "outro" else 1,
              "talk_on": talk, "comments_review": _flag(form, "comments_review") if talk else 0,
              "announce": _flag(form, "announce") if pol["notify_followers"] else 0,
              "_starts_raw": (form.get("starts_on") or "")[:12], "_ends_raw": (form.get("ends_on") or "")[:12]}
    return values, errors


def read_step3(form, camp, pol):
    values = {"_alts": {}, "_focus": {}}
    for key in form:
        if key.startswith("alt_"):
            values["_alts"][key[4:]] = one_line(form.get(key), ALT_MAX)
        elif key.startswith("fx_"):
            pid = key[3:]
            try:
                fx = min(max(float(form.get(key)) / 100, 0), 1)
                fy = min(max(float(form.get("fy_" + pid, 50)) / 100, 0), 1)
                values["_focus"][pid] = (fx, fy)
            except ValueError:
                pass
    minors = form.get("has_minors")
    values["has_minors"] = 1 if minors == "sim" else (0 if minors == "nao" else camp["has_minors"])
    values["minors_ok"] = _flag(form, "minors_ok") if values["has_minors"] else 0
    return values, {}


READERS = {2: read_step2, 3: read_step3, 4: read_step4, 5: read_step5, 6: read_step6}
COLUMNS = {2: ("title", "category", "summary"), 3: ("has_minors", "minors_ok"), 4: ("story",),
           5: ("goal_cents", "reserve_cents", "surplus_plan", "shortfall_mode", "shortfall_plan", "preset_notes"),
           6: ("start_mode", "starts_on", "ends_on", "on_goal", "place_mode", "place_label", "lat", "lng", "place_approx", "talk_on",
               "comments_review", "announce")}


# ───────── ações de um toque na etapa 5 (funcionam sem script)
def apply_item_action(action, items, camp_values):
    """Subir, descer, tirar, adicionar e os dois consertos da soma. Muda a lista e os valores no lugar; devolve o aviso."""
    kind, _, arg = action.partition(":")
    try:
        idx = int(arg) - 1 if arg else -1
    except ValueError:
        idx = -1
    if kind == "add":
        if len(items) >= ITEMS_MAX:
            return f"O plano pode ter até {ITEMS_MAX} itens."
        items.append({"id": "", "label": "", "detail": "", "value": "", "planned_cents": None, "supplier": "", "quote_id": None})
        return ""
    if kind in ("up", "down", "rm", "rmquote") and not 0 <= idx < len(items):
        return ""
    if kind == "up" and idx > 0:
        items[idx - 1], items[idx] = items[idx], items[idx - 1]
    elif kind == "down" and idx < len(items) - 1:
        items[idx + 1], items[idx] = items[idx], items[idx + 1]
    elif kind == "rm":
        items.pop(idx)
    elif kind == "rmquote":
        items[idx]["quote_id"] = None
        items[idx]["_drop_quote"] = True
    elif kind in ("fixgoal", "fixitem"):
        total = sum(i["planned_cents"] or 0 for i in items)
        planned = total + (camp_values.get("reserve_cents") or 0)
        goal = camp_values.get("goal_cents")
        if kind == "fixgoal":
            camp_values["goal_cents"] = planned
            camp_values["_goal_raw"] = money_input(planned)
        elif items and goal is not None:
            last = items[-1]
            new = (last["planned_cents"] or 0) + goal - planned
            if new >= ITEM_MIN_CENTS:
                last["planned_cents"] = new
                last["value"] = money_input(new)
    return ""


def fixes(items, tot):
    """Os dois consertos de um toque para o erro de soma: [(ação, texto)]."""
    if not items or tot["goal"] is None or not tot["diff"]:
        return []
    out = [("fixgoal", f"Mudar a meta para {money(tot['planned'], True)}")]
    last = items[-1]
    new = (last["planned_cents"] or 0) + tot["diff"]
    if new >= ITEM_MIN_CENTS:
        n = len(items)
        out.append(("fixitem", f"Somar {money(tot['diff'], True)} ao item {n}" if tot["diff"] > 0 else f"Tirar {money(-tot['diff'], True)} do item {n}"))
    return out


# ───────── gravação
def conflict(db, camp, step, rev):
    """Outra gravação desta etapa depois da revisão que a tela leu: {name, at, user_id} ou None."""
    if rev >= camp["edit_rev"]:
        return None
    row = db.execute("""SELECT l.user_id, l.created, COALESCE(NULLIF(pr.display_name,''), u.name) AS name FROM fund_draft_log l
                        LEFT JOIN users u ON u.id=l.user_id LEFT JOIN user_profiles pr ON pr.user_id=l.user_id
                        WHERE l.campaign_id=? AND l.step=? AND l.edit_rev>? ORDER BY l.id DESC LIMIT 1""", (camp["id"], step, rev)).fetchone()
    return dict(row) if row else None


def bump(db, camp, step, user, live=False):
    """Nova revisão de edição, registro de quem gravou a etapa e marca de etapa gravada. Desfaz o 'pronto'. live: mudança
    livre numa campanha já assinada (etapa 17, fund_amend), que vale também em agendada, aberta e pausada."""
    import fund_amend
    states = EDITABLE + (fund_amend.EDIT_STATES if live else ())
    rev = camp["edit_rev"] + 1
    done = sorted(camp["done"] | {step})
    cur = db.execute(f"UPDATE fund_campaigns SET edit_rev=?, steps_done=?, updated=?, updated_by=? WHERE id=? AND edit_rev=? "
                     f"AND status IN ({','.join('?' * len(states))})",
                     (rev, ",".join(map(str, done)), _now(), user["id"], camp["id"], camp["edit_rev"], *states))
    if cur.rowcount != 1:
        row = db.execute("SELECT status FROM fund_campaigns WHERE id=?", (camp["id"],)).fetchone()
        if row is None or row["status"] not in states:
            raise NotEditable()
        raise RevisionRace()
    db.execute("INSERT INTO fund_draft_log(campaign_id,step,edit_rev,user_id,created) VALUES(?,?,?,?,?)", (camp["id"], step, rev, user["id"], _now()))
    camp["edit_rev"] = rev
    camp["done"] = set(done)


class RevisionRace(Exception):
    """Duas gravações ao mesmo tempo: a segunda desiste e a pessoa grava de novo."""


class NotEditable(Exception):
    """A campanha saiu dos estados editáveis (a última assinatura terminou) entre a leitura e a gravação: nada é gravado."""


def save_items(db, camp, items, user, files):
    """Grava os itens do plano na nova ordem, mantendo o número de cada item que já existia: atualiza os que ficaram,
    insere os novos e apaga só os que a pessoa tirou. Assim um anexo nunca some porque outra pessoa gravou antes.
    Anexos novos entram; um anexo só sai quando a pessoa tira o anexo ou o item dele."""
    existing = {}
    for r in db.execute("SELECT id, quote_id FROM fund_plan_items WHERE campaign_id=?", (camp["id"],)):
        existing[str(r["id"])] = r["quote_id"]
    errors = {}
    used, kept = set(), set()
    for pos, it in enumerate(items, start=1):
        rid = it.get("id") or ""
        same = rid in existing and rid not in kept      # um número repetido no formulário vira item novo
        quote = None if it.get("_drop_quote") else (existing[rid] if same else None)
        upload = files.get(f"it{it['_index']}_quote") if "_index" in it else None
        if upload and upload.filename:
            try:
                quote = store_quote(db, camp, user, upload) or quote
            except PhotoError as err:
                errors[f"i{pos}_quote"] = str(err)
        row = (pos, it["label"], it["detail"], it["planned_cents"], it["supplier"], quote)
        if same:
            db.execute("UPDATE fund_plan_items SET position=?, label=?, detail=?, planned_cents=?, supplier=?, quote_id=? WHERE id=? AND campaign_id=?",
                       (*row, int(rid), camp["id"]))
            kept.add(rid)
        else:
            cur = db.execute("INSERT INTO fund_plan_items(campaign_id,position,label,detail,planned_cents,supplier,quote_id) VALUES(?,?,?,?,?,?,?)",
                             (camp["id"], *row))
            it["id"] = str(cur.lastrowid)
            kept.add(it["id"])
        if quote:
            used.add(quote)
    gone = [int(i) for i in existing if i not in kept]
    if gone:
        db.execute(f"DELETE FROM fund_plan_items WHERE campaign_id=? AND id IN ({','.join('?' * len(gone))})", (camp["id"], *gone))
    marks = ",".join("?" * len(used)) or "''"
    # os arquivos dos comprovantes (etapa 14, fund_expenses) ficam: só os orçamentos que saíram do plano são apagados
    db.execute(f"""DELETE FROM fund_files WHERE campaign_id=? AND id NOT IN ({marks})
                   AND id NOT IN (SELECT file_id FROM fund_expenses WHERE campaign_id=?)""", (camp["id"], *used, camp["id"]))
    return errors


def save_photos(db, camp, form, files, user, values, live=False):
    """Etapa 3: descrições, enquadramento, crianças, fotos novas e fotos tiradas. Devolve (erros por foto, avisos).
    live: campanha no ar (etapa 17): a capa nova só entra com a descrição que veio junto (alt_nova_capa); sem ela, a capa
    no ar fica como está."""
    errors, notices = {}, []
    action = form.get("acao", "")
    if action.startswith("tirar:"):
        db.execute("DELETE FROM fund_photos WHERE campaign_id=? AND id=?", (camp["id"], action[6:]))
    for pid, alt in values["_alts"].items():
        db.execute("UPDATE fund_photos SET alt_text=? WHERE campaign_id=? AND id=?", (alt, camp["id"], pid))
    for pid, (fx, fy) in values["_focus"].items():
        set_focus(db, camp["id"], pid, fx, fy)
    cover = files.get("capa")
    if cover and cover.filename and live and not one_line(form.get("alt_nova_capa"), ALT_MAX):
        errors["alt_nova_capa"] = NEW_COVER_ALT
    elif cover and cover.filename:
        try:
            pid, dup = store_photo(db, camp, user, cover.read(PHOTO_MAX_BYTES + 1), "capa")
            alt = one_line(form.get("alt_nova_capa"), ALT_MAX)
            if alt:
                db.execute("UPDATE fund_photos SET alt_text=? WHERE id=?", (alt, pid))
            if dup:
                notices.append(("capa", dup))
        except PhotoError as err:
            errors["capa"] = str(err)
    for n, upload in enumerate(f for f in files.getlist("galeria") if f and f.filename):
        try:
            pid, dup = store_photo(db, camp, user, upload.read(PHOTO_MAX_BYTES + 1), "galeria")
            if dup:
                notices.append((pid, dup))
        except PhotoError as err:
            errors.setdefault("galeria", str(err))
    return errors, notices


def save_step(db, camp, step, form, files, user, pol, live=None):
    """Grava a etapa. Devolve (valores lidos, erros de digitação, avisos). Os erros de regra não impedem gravar.
    live=(grupo, perfil): mudança livre numa campanha já assinada (etapa 17): só os campos que mudam sem aditivo, nada é
    gravado se quebrar uma regra (levanta fund_amend.LiveRefused) e o que mudou vai para o histórico."""
    import fund_amend
    reader = READERS.get(step)
    values, typed_errors = reader(form, camp, pol) if reader else ({}, {})
    if live is not None:
        free = fund_amend.FREE_COLUMNS.get(step, ())
        values = {k: v for k, v in values.items() if k in free or k.startswith("_")}
        typed_errors = {k: v for k, v in typed_errors.items() if step != 6 or k == "place"}
    notices = []
    items = None
    if step == 5:
        items, item_errors = read_items(form)
        typed_errors.update(item_errors)
        old = {str(i["id"]): i for i in plan_items(db, camp["id"])}
        for it in items:     # o anexo vem do banco (o formulário não carrega o arquivo de volta)
            if it["id"] in old:
                it["quote_id"] = old[it["id"]]["quote_id"]
                it["quote_name"] = old[it["id"]]["quote_name"]
        action = form.get("acao", "")
        if action and action.split(":")[0] in ("add", "up", "down", "rm", "rmquote", "fixgoal", "fixitem"):
            msg = apply_item_action(action, items, values)
            if msg:
                typed_errors["items"] = msg
    import fund_states
    mails, undone = [], None
    with db:
        if not db.in_transaction:
            db.execute("BEGIN IMMEDIATE")     # a trava de escrita vem antes de conferir o estado: assinatura nenhuma termina no meio
        before = fund_amend.free_state(db, camp["id"], step) if live is not None else None
        bump(db, camp, step, user, live=live is not None)    # só passa com a campanha ainda editável e na revisão que a tela leu
        cols = [k for k in COLUMNS.get(step, ()) if k in values]
        if cols:
            db.execute(f"UPDATE fund_campaigns SET {', '.join(k + '=?' for k in cols)} WHERE id=?",
                       (*[values[k] for k in cols], camp["id"]))
            if step == 2:
                db.execute("UPDATE fund_campaigns SET slug=? WHERE id=?", (slugify(values["title"]), camp["id"]))
        if step == 3:
            photo_errors, notices = save_photos(db, camp, form, files, user, values, live=live is not None)
            typed_errors.update(photo_errors)
        if step == 5:
            typed_errors.update(save_items(db, camp, items, user, files))
        if live is not None:           # a campanha está no ar: regra quebrada não entra; o que mudou fica no histórico
            broken = dict(fund_amend.free_errors(db, campaign(db, camp["id"]), step, *live), **typed_errors)
            if step == 3:      # a descrição da capa nova (curta, proibida) aparece no campo em que foi digitada
                cover = db.execute("SELECT id FROM fund_photos WHERE campaign_id=? AND role='capa'", (camp["id"],)).fetchone()
                if cover and cover["id"] not in before["_photos"] and "alt_" + cover["id"] in broken:
                    broken["alt_nova_capa"] = broken.pop("alt_" + cover["id"])
            if broken:
                raise fund_amend.LiveRefused(broken)
            fund_amend.record_free(db, camp, step, before, user)
        # Na mesma transação: se a campanha esperava assinatura e o conteúdo mudou, o envio é desfeito antes de gravar.
        undone = fund_states.undo_send_in_edit(db, campaign(db, camp["id"]), user, step, mails)
    if undone is not None:
        fund_states.send_after_edit(db, camp["id"], user, mails, undone)
    return values, typed_errors, notices, items, undone is not None


# ───────── telas
@bp.app_template_filter("fw_hhmm")
def _hhmm(stamp):
    return fund_sign.hhmm(stamp)


@bp.app_template_filter("fw_when")
def _when(stamp):
    return fund_sign.when(stamp)


@bp.app_template_filter("fw_stepname")
def _stepname(n):
    return STEP_NAME.get(n, "").lower()


@bp.app_template_filter("fw_short")
def _short(text):
    text = (text or "").rstrip(".")
    return text[:1].lower() + text[1:]


def _no_store(resp):
    return fund_sign._no_store(resp)


def _form_view(step, camp, values, items):
    """Valores que a tela mostra: os gravados, trocados pelos digitados quando a tela volta com erro ou conflito."""
    v = dict(camp)
    if values:
        v.update({k: val for k, val in values.items() if not k.startswith("_")})
        if "preset_notes" in values:
            try:
                v["presets"] = json.loads(values["preset_notes"])
            except ValueError:
                pass
    v["goal_text"] = values.get("_goal_raw") if values and "_goal_raw" in values else money_input(v.get("goal_cents"))
    reserve = v.get("reserve_cents")
    v["reserve_text"] = values.get("_reserve_raw") if values and "_reserve_raw" in values else (money_input(reserve) if reserve else "")
    v["starts_text"] = values.get("_starts_raw") if values and values.get("_starts_raw") is not None and step == 6 else v.get("starts_on", "")
    v["ends_text"] = values.get("_ends_raw") if values and values.get("_ends_raw") is not None and step == 6 else v.get("ends_on", "")
    for key in ("starts_text", "ends_text"):     # o campo de data aceita AAAA-MM-DD; um texto como 10/01/2027 vira esse formato
        d = parse_date(v[key])
        if isinstance(d, date):
            v[key] = d.isoformat()
    return v


def context(db, camp, g, c, user, step, values=None, typed_errors=None, items=None, clash=None, notices=None):
    pol = fundraising.policy(db)
    saved_items = plan_items(db, camp["id"])
    pics = photos(db, camp["id"])
    errors = check(db, camp, saved_items, pics, pol, g, c)
    prereq = prerequisites(db, g, user, pol)
    if any(not i["ok"] for i in prereq):          # a etapa 1 só fica pronta com a lista toda pronta
        errors[1] = {"prereq": "falta algo do lado da igreja"}
    state = steps_state(camp, errors)
    shown = {} if step not in camp["done"] or step == 1 else dict(errors.get(step, {}))
    import fund_amend
    if fund_amend.live_step(camp, step) and step in (2, 6):     # depois das assinaturas: só os erros do que muda na hora
        shown = {k: val for k, val in shown.items() if k in ("title", "summary", "place", "place_label")}
    shown.update(typed_errors or {})
    view_items = items if items is not None else saved_items
    for it in view_items:
        it.setdefault("value", money_input(it.get("planned_cents")))
    v = _form_view(step, camp, values, view_items)
    tot = plan_totals(view_items, v)
    cap, goal_hint = goal_limit(db, camp, pol)
    first_end, last_end, base = duration_bounds(v, pol)
    resp_name, treasurers = signers(db, g)
    live = fund_amend.live_step(camp, step)
    ctx = dict(camp=camp, v=v, grp=g, c=c, user=user, step=step, steps=STEPS, step_name=STEP_NAME, step_head=STEP_HEAD, state=state,
               live_edit=live, locked=camp["status"] not in EDITABLE and not live, after_sign=camp["status"] in fund_amend.EDIT_STATES,
               amend=fund_amend.open_amendment(db, camp["id"]) if camp["status"] in fund_amend.EDIT_STATES else None,
               errors=shown, all_errors=errors, pol=pol, items=view_items, pics=pics, tot=tot, fixes=fixes(view_items, tot),
               goal_hint=goal_hint, goal_cap=cap, cats=categories(pol), prereq=prereq, clash=clash, notices=notices or [],
               saved=saved_text(last_save(db, camp["id"]), user), money=money, money_input=money_input, letters=letters,
               show_date=show_date, first_end=first_end, last_end=last_end, start_base=base, today=today(),
               questions=STORY_QUESTIONS, resp_name=resp_name, treasurers=treasurers, cosigner=needs_cosigner(pol, v),
               proof_until=proof_until(v, pol), limits=dict(title=(TITLE_MIN, TITLE_MAX), summary=(SUMMARY_MIN, SUMMARY_MAX),
               items=ITEMS_MAX, item_min=ITEM_MIN_CENTS, alt=(ALT_MIN, ALT_MAX), label=LABEL_MAX, detail=DETAIL_MAX,
               plan=PLAN_TEXT_MAX, preset=PRESET_NOTE_MAX, gallery=fundraising.GALLERY_MAX, photo_min=fundraising.PHOTO_MIN,
               story_max=STORY_MAX), owner_first=fund_connect.first_name(resp_name) or "o responsável",
               is_resp=g["owner_id"] == user["id"], category_name=dict(categories(pol)).get(v.get("category"), ""),
               new_cover_alt=((values or {}).get("_alts") or {}).get("nova_capa", ""))
    if step == 6:
        import events
        ctx["map"] = events._map_attrs()
        ctx["audience"] = audience(db, g, camp)
    if camp["status"] != "rascunho" or camp["revision"]:
        import fund_states
        ctx["st"] = fund_states.view(db, camp, g, user)
    if step in (1, 7):
        ctx["missing"] = missing_list(db, camp, g, user, pol, errors, prereq)
        ctx["can_remind"] = fund_connect._can_remind(db, g, user)
        ctx["waiting_resp"] = [i for i in prereq if not i["ok"] and i["who"] == "responsavel" and i["key"] not in ("abertas",) and not i.get("blocked")]
    return ctx


NEXT = {"continuar": 1, "voltar": -1}


@bp.post("/comunidade/g/<slug>/arrecadacao/nova")
@login_required
def new(slug):
    db = get_db()
    user = current_user()
    if not fund_sign.module_visible(db, user):
        abort(404)
    g, c = fund_sign._church_or_404(db, slug)
    if not can_edit(db, g, user):
        abort(404)
    block = new_draft_block(db, g)
    if block:
        flash(block)
        return redirect(url_for("fund_connect.church_home", slug=slug), code=303)
    now = _now()
    with db:
        cid = db.execute("INSERT INTO fund_campaigns(group_id,created_by,updated_by,created,updated) VALUES(?,?,?,?,?)",
                         (g["id"], user["id"], user["id"], now, now)).lastrowid
        db.execute("INSERT INTO fund_draft_log(campaign_id,step,edit_rev,user_id,created) VALUES(?,0,1,?,?)", (cid, user["id"], now))
        fundraising.audit(db, user, "campanha_rascunho", {}, group_id=g["id"], campaign_id=cid)
        staff.log(db, g["id"], user, "arrecadacao_rascunho")
    return redirect(url_for("fund_campaigns.step", cid=cid, etapa=1), code=303)


@bp.route("/campanhas/<int:cid>/criar", methods=["GET"])
@login_required
def start(cid):
    db = get_db()
    camp, g, c = _load(db, cid, current_user())
    first_open = next((n for n, _ in STEPS if n not in camp["done"]), 7) if camp["status"] == "rascunho" else 7
    return redirect(url_for("fund_campaigns.step", cid=cid, etapa=first_open))


@bp.route("/campanhas/<int:cid>/criar/<int:etapa>", methods=["GET", "POST"])
@login_required
def step(cid, etapa):
    db = get_db()
    user = current_user()
    camp, g, c = _load(db, cid, user)
    if etapa not in STEP_NAME:
        abort(404)
    if request.method == "GET":
        import fund_states
        if camp["status"] == "agendada":           # conferência na hora do acesso: abre se a hora chegou
            fund_states.refresh(db, cid)
            camp = campaign(db, cid)
        return _no_store(render_template("fund_wizard.html", **context(db, camp, g, c, user, etapa)))

    import fund_amend
    live = fund_amend.live_step(camp, etapa)          # etapa 17: assinada, muda na hora o que não precisa de aditivo
    if camp["status"] not in EDITABLE and not live:
        abort(409, description="Esta campanha já saiu do rascunho e não muda mais pelo assistente.")
    pol = fundraising.policy(db)
    try:
        rev = int(request.form.get("rev") or 0)
    except ValueError:
        rev = 0
    action = request.form.get("acao", "continuar")
    clash = conflict(db, camp, etapa, rev) if etapa in READERS else None
    if clash:
        reader = READERS[etapa]
        values, typed = reader(request.form, camp, pol)
        items = read_items(request.form)[0] if etapa == 5 else None
        if items:
            old = {str(i["id"]): i for i in plan_items(db, camp["id"])}
            for it in items:     # o anexo que está no banco continua aparecendo na tela de conflito
                if it["id"] in old:
                    it["quote_id"] = old[it["id"]]["quote_id"]
                    it["quote_name"] = old[it["id"]]["quote_name"]
                it.setdefault("quote_name", None)
        return _no_store(render_template("fund_wizard.html", **context(db, camp, g, c, user, etapa, values, typed, items, clash))), 409
    try:
        values, typed, notices, items, undone = save_step(db, camp, etapa, request.form, request.files, user, pol, live=(g, c) if live else None)
    except fund_amend.LiveRefused as e:
        camp = campaign(db, cid)
        values, _ = READERS[etapa](request.form, camp, pol)
        return _no_store(render_template("fund_wizard.html", **context(db, camp, g, c, user, etapa, values, e.errors))), 422
    except RevisionRace:
        camp = campaign(db, cid)
        flash("Outra pessoa gravou o rascunho no mesmo instante. Confira e grave de novo.")
        return redirect(url_for("fund_campaigns.step", cid=cid, etapa=etapa), code=303)
    except NotEditable:
        flash("As assinaturas terminaram enquanto você editava, e nada foi gravado. Depois de assinada, a campanha só muda por aditivo.")
        return redirect(url_for("fund_campaigns.step", cid=cid, etapa=7) + "#estado", code=303)
    if undone:     # antes de tudo: mesmo com erro de digitação, o que foi gravado conta
        flash("A campanha mudou depois do envio e voltou ao rascunho. As assinaturas feitas ficam no registro, mas não valem: "
              "envie de novo para assinatura quando terminar.")
    camp = campaign(db, cid)
    inline = action.split(":")[0] in ("add", "up", "down", "rm", "rmquote", "fixgoal", "fixitem", "tirar", "enviar_fotos", "salvar")
    if typed:
        # Texto que não dá para gravar (valor que não é número, foto recusada): a tela volta com o que foi digitado.
        flash_items = items if etapa == 5 else None
        return _no_store(render_template("fund_wizard.html", **context(db, camp, g, c, user, etapa, values, typed, flash_items, notices=notices))), 422
    if notices:
        for _, text in notices[:1]:
            flash(text)
    if live and action not in ("sair",) and not action.startswith("ir:"):
        flash("Mudança gravada. Ela já aparece na página e fica no histórico da campanha.")
    if action == "sair":
        flash("Rascunho salvo. Você continua de onde parou quando quiser.")
        return redirect(url_for("fund_connect.church_home", slug=g["slug"]) + "#campanhas", code=303)
    if action.startswith("ir:"):
        try:
            target = int(action[3:])
        except ValueError:
            target = etapa
        return redirect(url_for("fund_campaigns.step", cid=cid, etapa=target if target in STEP_NAME else etapa), code=303)
    if inline:
        anchor = {"add": "#b-it", "up": "#b-it", "down": "#b-it", "rm": "#b-it", "rmquote": "#b-it", "fixgoal": "#b-meta", "fixitem": "#b-meta",
                  "tirar": "#b-gal", "enviar_fotos": "#b-capa"}.get(action.split(":")[0], "")
        return redirect(url_for("fund_campaigns.step", cid=cid, etapa=etapa) + anchor, code=303)
    target = min(max(etapa + NEXT.get(action, 1), 1), 7)
    return redirect(url_for("fund_campaigns.step", cid=cid, etapa=target), code=303)


@bp.post("/campanhas/<int:cid>/enviar")
@login_required
def send(cid):
    """Envia para assinatura: congela política, taxa, fotografia e termo e avisa o responsável (fund_states)."""
    import fund_states
    db = get_db()
    user = current_user()
    camp, g, c = _load(db, cid, user)
    try:
        rev = int(request.form.get("rev") or 0)
    except ValueError:
        rev = 0
    back = url_for("fund_campaigns.step", cid=cid, etapa=7)
    try:
        fund_states.apply(db, cid, "enviar", user, edit_rev=rev, church=c)
    except fund_states.Refused as e:
        if e.code == "estado":
            abort(409)
        flash(e.text)
        return redirect(back, code=303)
    owner = fund_connect.first_name(fund_connect._owner(db, g["id"])["owner_name"] or "")
    flash("Campanha enviada para assinatura. " + ("Agora é a sua vez de assinar o termo." if g["owner_id"] == user["id"] else
          f"{owner or 'O responsável'} recebeu o aviso por e-mail para assinar."))
    return redirect(url_for("fund_states.sign_page", cid=cid) if g["owner_id"] == user["id"] else back + "#estado", code=303)


@bp.post("/campanhas/<int:cid>/apagar")
@login_required
def delete(cid):
    """Apaga um rascunho que nunca foi enviado (fotos, itens e anexos juntos)."""
    db = get_db()
    user = current_user()
    camp, g, c = _load(db, cid, user)
    if camp["status"] != "rascunho" or camp["revision"]:
        abort(409)
    with db:
        for table in ("fund_photos", "fund_plan_items", "fund_files", "fund_draft_log"):
            db.execute(f"DELETE FROM {table} WHERE campaign_id=?", (cid,))
        db.execute("DELETE FROM fund_campaigns WHERE id=?", (cid,))
        fundraising.audit(db, user, "campanha_rascunho_apagado", {"title": camp["title"]}, group_id=g["id"], campaign_id=cid)
        staff.log(db, g["id"], user, "arrecadacao_rascunho_apagado")
    flash("Rascunho apagado.")
    return redirect(url_for("fund_connect.church_home", slug=g["slug"]) + "#campanhas", code=303)


@bp.get("/campanhas/<int:cid>/previa")
@login_required
def preview(cid):
    """A página da campanha como vai ficar, só para a equipe, com faixa de prévia e sem indexar."""
    db = get_db()
    user = current_user()
    camp, g, c = _load(db, cid, user)
    ctx = context(db, camp, g, c, user, 7)
    return _no_store(render_template("fund_campaign_preview.html", **ctx))


def _media_response(body, mime, private=True):
    return Response(bytes(body), mimetype=mime, headers={"Cache-Control": "private, max-age=600" if private else "public, max-age=86400",
                                                         "X-Content-Type-Options": "nosniff", "Content-Security-Policy": "default-src 'none'; sandbox"})


def _load_media(db, cid, user):
    """Quem edita vê sempre; o dono do site vê a campanha que já saiu do rascunho (fila e acompanhamento)."""
    camp = campaign(db, cid)
    if camp is not None and _is_owner(user) and (camp["status"] != "rascunho" or camp["revision"]):
        return camp
    return _load(db, cid, user)[0]


def _public_photo(db, cid, user):
    """A campanha no ar (ou encerrada) mostra as fotos a todos, sem conta e com a comunidade fechada."""
    camp = campaign(db, cid)
    if camp is None or camp["status"] not in PUBLIC_PHOTO_STATES or not fund_sign.module_visible(db, user):
        return None
    g = db.execute("SELECT hidden FROM groups WHERE id=?", (camp["group_id"],)).fetchone()
    return camp if g is not None and not g["hidden"] else None


def _preview_photo(db, cid, user):
    """Quem vê a prévia da página (equipe, tesouraria que assina, dono do site) vê as fotos dela, sem poder editar."""
    import fund_page
    camp = fund_page.load(db, cid)
    if camp is None or camp["g_city"] is None:
        return False
    if camp["status"] == "rascunho" and not camp["revision"]:     # rascunho nunca enviado: só quem edita
        return False
    return fund_page.team_role(db, camp, user) is not None


@bp.get("/campanhas/<int:cid>/fotos/<pid>")
def photo(cid, pid):
    """Foto da campanha. No ar, pública; antes de abrir, só para quem edita e para o dono do site.
    ?v=wide (16:9) ou ?v=mini (4:3 pequena)."""
    db = get_db()
    user = current_user()
    public = _public_photo(db, cid, user) is not None
    if not public:
        if not user:
            abort(404)
        if not _preview_photo(db, cid, user):
            _load_media(db, cid, user)
    column = {"wide": "wide", "mini": "thumb"}.get(request.args.get("v"), "data")
    row = db.execute(f"SELECT mime, {column} AS body FROM fund_photos WHERE id=? AND campaign_id=?", (pid, cid)).fetchone()
    if row is None:
        abort(404)
    return _media_response(row["body"], row["mime"], private=not public)


@bp.get("/campanhas/<int:cid>/orcamentos/<fid>")
@login_required
def quote(cid, fid):
    db = get_db()
    _load_media(db, cid, current_user())
    row = db.execute("SELECT * FROM fund_files WHERE id=? AND campaign_id=?", (fid, cid)).fetchone()
    if row is None:
        abort(404)
    resp = _media_response(row["data"], row["mime"])
    resp.headers["Content-Disposition"] = f'attachment; filename="{row["name"]}"'
    return resp
