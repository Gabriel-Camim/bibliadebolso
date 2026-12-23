"""Arrecadação, etapa 3: termos versionados e assinatura eletrônica com registro de evidências.

O que existe nesta etapa
  - Versões dos termos (fund_contract_versions): termo de adesão da igreja e termo da campanha. Cada versão tem número,
    texto (Markdown simples com campos como {igreja.nome}), compromissos (uma frase por linha, marcados um a um por quem
    assina), SHA-256 do texto, revisão jurídica e data de publicação. O dono cadastra e publica em /ademir/arrecadacao/termos.
    Publicada, a versão não muda mais: gatilhos no banco abortam qualquer mudança de texto e a exclusão.
  - Assinaturas (fund_signatures), só de inclusão: gatilhos abortam todo UPDATE e todo DELETE. Cada linha guarda o texto
    final assinado e o seu SHA-256, a fotografia JSON do que foi assinado e o seu SHA-256, quem (conta, nome, CPF cifrado com
    os 3 últimos números à vista, cargo, base dos poderes), quando (UTC e Brasília), IP, navegador, como confirmou (entrada na
    conta e código por e-mail) e a corrente: cada linha guarda o hash da anterior e row_hash = SHA-256(prev_hash + campos).
    Mexer numa linha direto no banco quebra a corrente dali em diante; verify_chain() aponta onde.
  - sign(): o serviço que as próximas etapas usam (termo da campanha, segunda chave, aditivos). Confere entrada recente,
    versão e conteúdo iguais aos que a pessoa leu, dados de quem assina, código de 6 números por e-mail (10 min, 5 tentativas,
    novo envio depois de 60 s) e, quando pedido, que não é a mesma pessoa de outra assinatura.
  - Tela do termo de adesão de uma igreja (/comunidade/g/<slug>/arrecadacao/adesao), comprovante (/assinaturas/<id>, tela e
    e-mail) e verificação pública (/assinaturas/verificar), que confere a corrente e mostra o resumo sem dados pessoais.
    Enquanto o módulo estiver desligado em /ademir, só o dono do site vê essas telas.

Cifra do CPF (limite, escrito de propósito)
  O projeto não tem a biblioteca cryptography. O CPF é cifrado só com a biblioteca padrão: fluxo de chave gerado por
  HMAC-SHA256(chave, nonce || contador) e XOR, mais etiqueta HMAC-SHA256 sobre nonce e texto cifrado (cifra e depois
  autentica). As chaves derivam de FUND_CPF_KEY, se existir, senão de SECRET_KEY. É uma construção conhecida, mas montada aqui
  e sem auditoria; protege o CPF de quem lê uma cópia do banco sem a chave, não de quem tem a chave do servidor. Trocar a
  SECRET_KEY sem definir FUND_CPF_KEY com o valor antigo torna os CPFs guardados ilegíveis (a assinatura continua válida:
  a corrente usa o texto cifrado). A busca usa HMAC do CPF; como só há 10^9 CPFs possíveis, a busca é tão segura quanto a chave.
  Quando o dono aprovar a dependência, trocar por AES-GCM da cryptography (o prefixo "v1:" permite conviver com o formato novo).
"""
import base64
import difflib
import hashlib
import hmac
import json
import os
import re
import secrets
import sqlite3
import time
import unicodedata
from datetime import datetime, timezone

import requests
from flask import (Blueprint, abort, current_app, flash, jsonify, make_response, redirect, render_template, request, session,
                   url_for)

import fundraising
from accounts import _is_owner, admin_required, current_user, login_required
from core import client_ip, get_db

bp = Blueprint("fund_sign", __name__)

BRT = fundraising.BRT
KINDS = {"adesao": "Termo de adesão da igreja", "campanha": "Termo da campanha"}
KIND_SHORT = {"adesao": "Termo de adesão", "campanha": "Termo da campanha"}
GENESIS = "0" * 64
CODE_TTL = 600            # 10 minutos
CODE_TRIES = 5
CODE_RESEND = 60          # segundos até poder pedir outro
CODES_PER_HOUR = 6
DRAFT_TTL = 24 * 3600
VERIFY_ALPHABET = "23456789ABCDEFGHJKMNPQRSTUVWXYZ"     # sem 0, O, 1, I, L: ninguém confunde ao digitar
VERIFY_RE = re.compile(r"^BB-ASS-[" + VERIFY_ALPHABET + r"]{4}-[" + VERIFY_ALPHABET + r"]{4}$")
NUMBER_RE = re.compile(r"^(\d{1,2})\.(\d{1,2})$")
FIELD_RE = re.compile(r"\{([a-z_]+(?:\.[a-z_]+)*)\}")
BODY_MAX, COMMIT_MAX, NOTE_MAX = 30_000, 2_000, 300
NO_REVIEW = "sem revisão"

ROLE_TITLES = (("presidente", "Presidente"), ("pastor", "Pastor ou pastora titular"), ("tesoureiro", "Tesoureiro ou tesoureira"),
               ("secretario", "Secretário ou secretária"), ("outro", "Outro"))
REPRESENTATION = (("estatuto", "Sou o representante legal no estatuto"), ("procuracao", "Tenho procuração da igreja"),
                  ("ata", "A diretoria me autorizou em ata"))
AUTH_NAMES = {"google": "conta Google", "facebook": "conta Facebook", "senha": "senha", "homologacao": "entrada de homologação"}

# Campos que cada termo aceita. O texto final, com os campos preenchidos, é o que recebe o hash.
FIELDS = {
    "adesao": (
        ("igreja.nome", "Nome da página da igreja"),
        ("igreja.cidade", "Cidade e estado da igreja"),
        ("igreja.endereco", "Endereço da página da igreja no site"),
        ("taxa", "Taxa padrão do site, como na política em vigor"),
        ("politica.versao", "Número da versão da política em vigor"),
        ("contas.prazo", "Prazo da prestação de contas, em dias"),
        ("contas.minimo", "Mínimo comprovado para concluir, em %"),
        ("termo.versao", "Número desta versão do termo"),
    ),
    "campanha": (     # preenchidos no envio para assinatura (fund_states.document)
        ("igreja.nome", "Razão social da igreja (ou o nome da página, sem liberação)"),
        ("igreja.cnpj", "CNPJ da igreja"),
        ("campanha.titulo", "Título da campanha"),
        ("campanha.meta", "Meta em reais"),
        ("campanha.inicio", "Quando abre: “em 05/12/2026” ou “assim que for aprovada pela Bíblia de Bolso”"),
        ("campanha.fim", "Data de encerramento"),
        ("campanha.itens", "Itens do plano de uso, com valor"),
        ("campanha.sobra", "Destino da sobra"),
        ("campanha.falta", "Destino se não alcançar a meta"),
        ("contas.data", "Data-limite da prestação de contas"),
        ("contas.minimo", "Mínimo comprovado para concluir, em %"),
        ("taxa", "Taxa do site nesta campanha"),
        ("adesao.data", "Data em que a igreja assinou o termo de adesão"),
        ("termo.versao", "Número desta versão do termo"),
    ),
}

PROVISIONAL = ("TEXTO PROVISÓRIO. Este termo ainda não foi revisado por advogado e não deve ser usado com igrejas reais antes "
               "dessa revisão.")

DEFAULT_BODY = {
    "adesao": PROVISIONAL + """

## Partes e objeto
{igreja.nome}, de {igreja.cidade}, representada por quem assina este termo, adere à arrecadação da Bíblia de Bolso para publicar campanhas na página {igreja.endereco} e receber contribuições voluntárias na conta dela na Stripe.

## Papéis
A igreja recebe o dinheiro e responde pelo uso dele, conforme o plano de cada campanha. A Bíblia de Bolso mantém a página, o registro das assinaturas e a prestação de contas pública, e não guarda o dinheiro das contribuições.

## Taxa
A Bíblia de Bolso retém {taxa} de cada contribuição, pela Stripe. A tarifa do meio de pagamento é cobrada da igreja pela Stripe. A taxa de cada campanha fica fixa do início ao fim dela; mudanças valem só para campanhas novas.

## O que é proibido
Nenhuma campanha promete bênção, cura ou prosperidade em troca de contribuição. Também não são aceitos fins político-partidários, sorteios, rifas e dívida pessoal de pessoa física.

## Prestação de contas
Em até {contas.prazo} dias depois de encerrar cada campanha, a igreja publica as notas e recibos de pelo menos {contas.minimo} do que chegou a ela, cada um ligado a um item do plano. Sem isso, a igreja não abre outra campanha.

## Reembolsos, contestações e fraude
Reembolsos e contestações de cartão saem da conta da igreja. Em caso de fraude ou de uso fora do plano, a igreja autoriza a Bíblia de Bolso a suspender as campanhas e a devolver o dinheiro a quem contribuiu.

## Suspensão
A Bíblia de Bolso pode suspender a arrecadação da igreja quando houver denúncia grave, atraso na prestação de contas ou descumprimento deste termo, informando o motivo.

## Dados pessoais
Quem assina informa nome, CPF e cargo. O CPF fica guardado cifrado e aparece só com os 3 últimos números. O registro da assinatura guarda também data, hora, endereço IP e navegador, como prova deste termo.

## Assinatura eletrônica e foro
As partes aceitam a assinatura eletrônica no site, com registro de evidências, como meio de prova deste termo. Esta é a versão {termo.versao} do termo, com a política da arrecadação na versão {politica.versao}.
""",
    "campanha": PROVISIONAL + """

## Partes e objeto
{igreja.nome}, CNPJ {igreja.cnpj}, representada por quem assina, publica na Bíblia de Bolso a campanha {campanha.titulo}, para receber contribuições voluntárias na conta da igreja na Stripe, nas condições do termo de adesão assinado em {adesao.data}.

## Plano de uso e meta
A meta é de {campanha.meta}. A campanha abre {campanha.inicio} e termina em {campanha.fim}. Os valores serão usados nos itens do plano, na ordem indicada: {campanha.itens}. A sobra vai para {campanha.sobra}. Se a meta não for alcançada, o valor vai para {campanha.falta}. Mudar meta, itens, sobra, falta ou prazo depende de aditivo assinado pelas mesmas funções.

## Recebimento e taxas
O dinheiro cai direto na conta da igreja na Stripe. A Bíblia de Bolso retém {taxa} de cada contribuição, fixos durante toda a campanha. A tarifa do meio de pagamento é cobrada da igreja pela Stripe.

## Prestação de contas
Até {contas.data}, a igreja publica as notas e recibos de pelo menos {contas.minimo} do que chegou a ela, cada um ligado ao item do plano.

## Conteúdo e imagens
Fotos e textos são verdadeiros. Quem aparece nas fotos autorizou. A campanha não promete bênção, cura ou prosperidade em troca de contribuição.

## Suspensão e reembolsos
Reembolsos e contestações saem da conta da igreja. Em caso de fraude, a Bíblia de Bolso pode suspender a campanha e reembolsar quem contribuiu.

## Assinatura eletrônica e foro
As partes aceitam a assinatura eletrônica no site, com registro de evidências, como meio de prova deste termo. Versão {termo.versao}.
""",
}

DEFAULT_COMMITMENTS = {
    "adesao": ("A igreja responde pelo uso do dinheiro de cada campanha, conforme o plano.\n"
               "A igreja publica as notas no prazo de cada campanha.\n"
               "Reembolsos e contestações saem da conta da igreja.\n"
               "Nenhuma campanha promete bênção, cura ou prosperidade em troca de contribuição."),
    "campanha": ("O dinheiro só será usado nos itens do plano, e mudanças precisam de aditivo.\n"
                 "A igreja vai mostrar as notas no prazo do termo.\n"
                 "Reembolsos e contestações saem da conta da igreja.\n"
                 "Fotos e textos são verdadeiros e quem aparece autorizou."),
}

# Colunas de fund_signatures que entram no hash da linha (todas, menos n e row_hash).
SIG_COLUMNS = ("id", "kind", "group_id", "campaign_id", "revision", "contract_version_id", "contract_number", "doc_sha256", "doc_text",
               "snapshot_json", "snapshot_sha256", "user_id", "full_name", "cpf_enc", "cpf_hmac", "cpf_last3", "role_title",
               "representation", "accepted_json", "typed_name", "auth_method", "auth_at", "otp_channel", "otp_to_masked",
               "otp_code_id", "otp_verified_at", "ip", "user_agent", "signed_at", "signed_local", "verify_code", "prev_hash")


def init(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS fund_contract_versions (
            id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT NOT NULL CHECK(kind IN ('adesao','campanha')),
            number TEXT NOT NULL, body TEXT NOT NULL, commitments TEXT NOT NULL DEFAULT '', sha256 TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'rascunho' CHECK(status IN ('rascunho','vigente','aposentada')),
            requires_reaccept INTEGER NOT NULL DEFAULT 0, note TEXT NOT NULL DEFAULT '',
            created_by INTEGER REFERENCES users(id) ON DELETE SET NULL, created INTEGER NOT NULL, updated INTEGER NOT NULL,
            legal_reviewed_by TEXT NOT NULL DEFAULT '', legal_reviewed_at TEXT NOT NULL DEFAULT '',
            published_by INTEGER REFERENCES users(id) ON DELETE SET NULL, published_at INTEGER, retired_at INTEGER,
            UNIQUE(kind, number)
        );
        CREATE INDEX IF NOT EXISTS fund_contract_kind ON fund_contract_versions(kind, status);
        -- Publicada, a versão só pode ser aposentada. Texto, número, revisão e data ficam como estavam.
        CREATE TRIGGER IF NOT EXISTS fund_contract_frozen BEFORE UPDATE ON fund_contract_versions
        WHEN OLD.status != 'rascunho' AND (NEW.body IS NOT OLD.body OR NEW.commitments IS NOT OLD.commitments
             OR NEW.sha256 IS NOT OLD.sha256 OR NEW.number IS NOT OLD.number OR NEW.kind IS NOT OLD.kind
             OR NEW.requires_reaccept IS NOT OLD.requires_reaccept OR NEW.legal_reviewed_by IS NOT OLD.legal_reviewed_by
             OR NEW.legal_reviewed_at IS NOT OLD.legal_reviewed_at OR NEW.published_at IS NOT OLD.published_at
             OR (NEW.published_by IS NOT OLD.published_by AND NEW.published_by IS NOT NULL) OR NEW.created IS NOT OLD.created
             OR NEW.status NOT IN (OLD.status, 'aposentada') OR (OLD.status = 'aposentada' AND NEW.status != 'aposentada'))
        BEGIN SELECT RAISE(ABORT, 'versao publicada do termo nao muda'); END;
        CREATE TRIGGER IF NOT EXISTS fund_contract_keep BEFORE DELETE ON fund_contract_versions WHEN OLD.status != 'rascunho'
        BEGIN SELECT RAISE(ABORT, 'versao publicada do termo nao pode ser apagada'); END;

        -- Registro de evidências: só inclusão. Sem ON DELETE CASCADE: apagar a igreja ou a conta não apaga a prova.
        CREATE TABLE IF NOT EXISTS fund_signatures (
            n INTEGER PRIMARY KEY AUTOINCREMENT, id TEXT NOT NULL UNIQUE,
            kind TEXT NOT NULL, group_id INTEGER, campaign_id INTEGER, revision INTEGER,
            contract_version_id INTEGER NOT NULL, contract_number TEXT NOT NULL,
            doc_sha256 TEXT NOT NULL, doc_text TEXT NOT NULL, snapshot_json TEXT NOT NULL, snapshot_sha256 TEXT NOT NULL,
            user_id INTEGER, full_name TEXT NOT NULL, cpf_enc TEXT NOT NULL, cpf_hmac TEXT NOT NULL, cpf_last3 TEXT NOT NULL,
            role_title TEXT NOT NULL, representation TEXT NOT NULL, accepted_json TEXT NOT NULL, typed_name TEXT NOT NULL,
            auth_method TEXT NOT NULL, auth_at INTEGER NOT NULL, otp_channel TEXT NOT NULL, otp_to_masked TEXT NOT NULL,
            otp_code_id INTEGER NOT NULL, otp_verified_at INTEGER NOT NULL,
            ip TEXT NOT NULL, user_agent TEXT NOT NULL, signed_at INTEGER NOT NULL, signed_local TEXT NOT NULL,
            verify_code TEXT NOT NULL UNIQUE, prev_hash TEXT NOT NULL UNIQUE, row_hash TEXT NOT NULL UNIQUE
        );
        CREATE INDEX IF NOT EXISTS fund_signatures_group ON fund_signatures(group_id, kind);
        CREATE INDEX IF NOT EXISTS fund_signatures_campaign ON fund_signatures(campaign_id, revision);
        CREATE INDEX IF NOT EXISTS fund_signatures_user ON fund_signatures(user_id);
        CREATE TRIGGER IF NOT EXISTS fund_signatures_no_update BEFORE UPDATE ON fund_signatures
        BEGIN SELECT RAISE(ABORT, 'registro de assinatura nao muda'); END;
        CREATE TRIGGER IF NOT EXISTS fund_signatures_no_delete BEFORE DELETE ON fund_signatures
        BEGIN SELECT RAISE(ABORT, 'registro de assinatura nao pode ser apagado'); END;

        -- Códigos de 6 números. Guardamos só o HMAC do código.
        CREATE TABLE IF NOT EXISTS fund_sign_codes (
            id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            target TEXT NOT NULL, code_hash TEXT NOT NULL, sent_to TEXT NOT NULL, channel TEXT NOT NULL DEFAULT 'email',
            status TEXT NOT NULL DEFAULT 'enviado' CHECK(status IN ('enviado','falhou','usado','trocado')),
            attempts INTEGER NOT NULL DEFAULT 0, sent_at INTEGER NOT NULL, expires INTEGER NOT NULL, used_at INTEGER
        );
        CREATE INDEX IF NOT EXISTS fund_sign_codes_target ON fund_sign_codes(user_id, target, id DESC);

        -- O que a pessoa já preencheu, para voltar à tela com tudo preenchido depois de entrar de novo. Some ao assinar.
        CREATE TABLE IF NOT EXISTS fund_sign_drafts (
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, target TEXT NOT NULL,
            body_json TEXT NOT NULL, cpf_enc TEXT NOT NULL DEFAULT '', updated INTEGER NOT NULL,
            PRIMARY KEY(user_id, target)
        );
    """)


def _now():
    return int(time.time())


# ───────── texto, hash e campos
def normalize(text):
    """Forma única do texto antes do hash: Unicode NFC, quebras \\n, sem espaço no fim das linhas nem linhas vazias nas pontas."""
    text = unicodedata.normalize("NFC", text or "").replace("\r\n", "\n").replace("\r", "\n")
    return "\n".join(line.rstrip() for line in text.split("\n")).strip("\n")


def sha256_text(text):
    return hashlib.sha256(normalize(text).encode("utf-8")).hexdigest()


def canonical(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def sha256_json(obj):
    return hashlib.sha256(canonical(obj).encode("utf-8")).hexdigest()


def fields_in(body):
    return set(FIELD_RE.findall(body or ""))


def unknown_fields(kind, body):
    known = {k for k, _ in FIELDS[kind]}
    return sorted(fields_in(body) - known)


def render(body, values):
    """Preenche os campos. Devolve (texto final normalizado, blocos para a tela). Nos blocos, cada trecho preenchido vem
    marcado, para a tela destacar os dados (a maquete usa <mark>). Linhas "## " viram cláusulas numeradas."""
    blocks, lines_out, clause = [], [], 0
    para = []

    def flush():
        if para:
            blocks.append({"kind": "p", "segs": [s for i, line in enumerate(para) for s in ([(" ", False)] if i else []) + line]})
            para.clear()

    for raw in normalize(body).split("\n"):
        segs, pos = [], 0
        for m in FIELD_RE.finditer(raw):
            if m.start() > pos:
                segs.append((raw[pos:m.start()], False))
            value = values.get(m.group(1))
            text = m.group(0) if value is None else " ".join(str(value).split())
            segs.append((text, value is not None))
            pos = m.end()
        if pos < len(raw):
            segs.append((raw[pos:], False))
        line = "".join(t for t, _ in segs)
        if line.startswith("## "):
            flush()
            clause += 1
            title = line[3:].strip()
            lines_out.append(f"{clause}. {title}")
            blocks.append({"kind": "h", "id": f"cl-{clause}", "n": clause, "title": title})
            continue
        lines_out.append(line)
        if not line.strip():
            flush()
        else:
            para.append(segs)
    flush()
    return normalize("\n".join(lines_out)), blocks


def clauses(blocks):
    return [b for b in blocks if b["kind"] == "h"]


def reading_minutes(text):
    return max(1, round(len((text or "").split()) / 200))


def commitments_of(version):
    return [line.strip() for line in (version["commitments"] or "").split("\n") if line.strip()]


def provisional(version):
    """Sem revisão jurídica registrada, a tela diz que o texto é provisório."""
    who = " ".join((version["legal_reviewed_by"] or "").split()).lower()
    return not who or who in (NO_REVIEW, "sem revisao") or PROVISIONAL[:17] in (version["body"] or "")


# ───────── CPF
def cpf_digits(text):
    return re.sub(r"\D", "", text or "")


def cpf_valid(text):
    d = cpf_digits(text)
    if len(d) != 11 or d == d[0] * 11:
        return False
    for size in (9, 10):
        total = sum(int(d[i]) * (size + 1 - i) for i in range(size))
        check = (total * 10) % 11 % 10
        if check != int(d[size]):
            return False
    return True


def cpf_format(text):
    d = cpf_digits(text)
    return f"{d[:3]}.{d[3:6]}.{d[6:9]}-{d[9:]}" if len(d) == 11 else text


def cpf_masked(last3):
    last3 = (last3 or "")[-3:].rjust(3, "•")
    return f"•••.•••.••{last3[0]}-{last3[1:]}"


def _key(purpose):
    base = current_app.config.get("FUND_CPF_KEY") or os.environ.get("FUND_CPF_KEY") or current_app.secret_key
    if not base:
        raise RuntimeError("Sem SECRET_KEY não há como cifrar o CPF.")
    base = base if isinstance(base, bytes) else str(base).encode()
    return hmac.new(base, b"bibliadebolso/arrecadacao/" + purpose.encode(), hashlib.sha256).digest()


def _stream(key, nonce, size):
    out, counter = bytearray(), 0
    while len(out) < size:
        out += hmac.new(key, nonce + counter.to_bytes(8, "big"), hashlib.sha256).digest()
        counter += 1
    return bytes(out[:size])


def _key_id():
    return hashlib.sha256(_key("cpf-enc")).hexdigest()[:6]


def cpf_encrypt(cpf):
    """'v1:<id da chave>:<base64(nonce|cifrado|etiqueta)>'. Cada chamada dá um texto diferente para o mesmo CPF."""
    plain = cpf_digits(cpf).encode()
    nonce = os.urandom(16)
    body = bytes(a ^ b for a, b in zip(plain, _stream(_key("cpf-enc"), nonce, len(plain))))
    tag = hmac.new(_key("cpf-mac"), b"v1" + nonce + body, hashlib.sha256).digest()[:16]
    return f"v1:{_key_id()}:" + base64.urlsafe_b64encode(nonce + body + tag).decode()


def cpf_decrypt(token):
    """O CPF, ou None se o texto foi alterado ou a chave mudou."""
    try:
        version, kid, data = (token or "").split(":", 2)
        raw = base64.urlsafe_b64decode(data.encode())
    except ValueError:
        return None
    if version != "v1" or len(raw) < 33 or not hmac.compare_digest(kid, _key_id()):
        return None
    nonce, body, tag = raw[:16], raw[16:-16], raw[-16:]
    if not hmac.compare_digest(tag, hmac.new(_key("cpf-mac"), b"v1" + nonce + body, hashlib.sha256).digest()[:16]):
        return None
    return bytes(a ^ b for a, b in zip(body, _stream(_key("cpf-enc"), nonce, len(body)))).decode()


def cpf_lookup(cpf):
    return hmac.new(_key("cpf-busca"), cpf_digits(cpf).encode(), hashlib.sha256).hexdigest()


# ───────── e-mail, entrada e pessoas
def mask_email(email):
    local, _, domain = (email or "").partition("@")
    if not local or not domain:
        return ""
    return f"{local[0]}•••@{domain}"


def email_ok(email):
    return bool(re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email or ""))


def _send_mail(to, subject, text):
    """Resend, como o resto do site. Sem chave, em homologação ou em ensaio, não sai nada e devolve False."""
    key, sender = os.environ.get("RESEND_API_KEY"), os.environ.get("PASSWORD_EMAIL_FROM")
    if not key or not sender or os.environ.get("HOMOLOGACAO") == "1" or os.environ.get("STAGING") == "1":
        return False
    try:
        response = requests.post("https://api.resend.com/emails", headers={"Authorization": f"Bearer {key}"},
                                 json={"from": sender, "to": [to], "subject": subject, "text": text},
                                 timeout=(4, 10), allow_redirects=False)
        return response.status_code == 200
    except requests.RequestException:
        return False


def _staging():
    return os.environ.get("STAGING") == "1"


def auth_info():
    """Quando e como a pessoa entrou neste navegador (gravado por accounts.mark_sign_in)."""
    at = session.get("auth_at")
    return {"at": at if isinstance(at, int) else None, "via": session.get("auth_via") or ""}


def reauth_seconds(db):
    return int(fundraising.policy(db)["reauth_minutes"]) * 60


def auth_recent(db, auth=None, now=None):
    auth = auth or auth_info()
    return bool(auth["at"] and (now or _now()) - auth["at"] <= reauth_seconds(db))


def short_name(name):
    """'Carlos Eduardo Almeida' → 'Carlos A.' (o que a verificação pública mostra)."""
    parts = [p for p in (name or "").split() if p]
    if not parts:
        return "—"
    if len(parts) == 1:
        return parts[0]
    return f"{parts[0]} {parts[-1][0].upper()}."


def same_name(a, b):
    def key(text):
        text = unicodedata.normalize("NFKD", text or "")
        return " ".join("".join(c for c in text if not unicodedata.combining(c)).casefold().split())
    return bool(key(a)) and key(a) == key(b)


def when(stamp, fmt="%d/%m/%Y às %H:%M"):
    return datetime.fromtimestamp(stamp, BRT).strftime(fmt) if stamp else ""


def hhmm(stamp):
    return when(stamp, "%H:%M")


def utc(stamp, fmt="%H:%M UTC"):
    return datetime.fromtimestamp(stamp, timezone.utc).strftime(fmt) if stamp else ""


def hash_blocks(value):
    return " ".join(value[i:i + 4] for i in range(0, len(value or ""), 4))


# ───────── versões dos termos
def version(db, vid):
    return db.execute("SELECT * FROM fund_contract_versions WHERE id=?", (vid,)).fetchone() if vid else None


def current_version(db, kind):
    return db.execute("SELECT * FROM fund_contract_versions WHERE kind=? AND status='vigente' ORDER BY published_at DESC, id DESC LIMIT 1",
                      (kind,)).fetchone()


def draft_version(db, kind):
    return db.execute("SELECT * FROM fund_contract_versions WHERE kind=? AND status='rascunho' ORDER BY id DESC LIMIT 1", (kind,)).fetchone()


def versions(db, kind):
    return db.execute("SELECT * FROM fund_contract_versions WHERE kind=? ORDER BY id DESC", (kind,)).fetchall()


def label(v):
    return f"{KINDS[v['kind']]}, versão {v['number']}"


def _number_key(number):
    m = NUMBER_RE.match(number or "")
    return (int(m.group(1)), int(m.group(2))) if m else None


def next_number(db, kind, major=False):
    keys = [_number_key(r["number"]) for r in db.execute("SELECT number FROM fund_contract_versions WHERE kind=?", (kind,))]
    keys = [k for k in keys if k]
    if not keys:
        return "1.0"
    a, b = max(keys)
    return f"{a + 1}.0" if major else f"{a}.{b + 1}"


def check_draft(db, kind, number, body, commitments, exclude_id=None):
    errors = {}
    if not _number_key(number):
        errors["number"] = "Use o formato 1.0, 1.1, 2.0."
    else:
        taken = db.execute("SELECT id FROM fund_contract_versions WHERE kind=? AND number=? AND id IS NOT ?", (kind, number, exclude_id)).fetchone()
        published = [_number_key(r["number"]) for r in db.execute("SELECT number FROM fund_contract_versions WHERE kind=? AND status!='rascunho'", (kind,))]
        if taken:
            errors["number"] = f"Já existe a versão {number}."
        elif published and _number_key(number) <= max(k for k in published if k):
            errors["number"] = "Use um número maior que o da última versão publicada."
    text = normalize(body)
    if len(text) < 200:
        errors["body"] = "Escreva o texto do termo (pelo menos 200 letras)."
    elif len(text) > BODY_MAX:
        errors["body"] = f"O texto passou de {BODY_MAX:,} letras.".replace(",", ".")
    elif "## " not in text:
        errors["body"] = "Divida o texto em cláusulas: cada título começa com ## no início da linha."
    else:
        bad = unknown_fields(kind, text)
        if bad:
            errors["body"] = "Campos que este termo não conhece: " + ", ".join("{" + b + "}" for b in bad) + ". Use só os da lista."
    lines = [x for x in normalize(commitments).split("\n") if x.strip()]
    if not 1 <= len(lines) <= 8:
        errors["commitments"] = "Escreva de 1 a 8 compromissos, um por linha."
    elif any(len(x) > 200 for x in lines):
        errors["commitments"] = "Cada compromisso pode ter até 200 letras."
    return errors


def save_draft(db, user, kind, number, body, commitments, note):
    """Cria ou atualiza o rascunho do termo (um por tipo). Devolve (id, erros)."""
    body, commitments = normalize(body), "\n".join(x.strip() for x in normalize(commitments).split("\n") if x.strip())
    current = draft_version(db, kind)
    errors = check_draft(db, kind, number, body, commitments, current["id"] if current else None)
    if errors:
        return None, errors
    now = _now()
    note = " ".join((note or "").split())[:NOTE_MAX]
    with db:
        if current:
            db.execute("UPDATE fund_contract_versions SET number=?,body=?,commitments=?,sha256=?,note=?,updated=? WHERE id=? AND status='rascunho'",
                       (number, body, commitments, sha256_text(body), note, now, current["id"]))
            vid = current["id"]
        else:
            vid = db.execute("""INSERT INTO fund_contract_versions(kind,number,body,commitments,sha256,note,created_by,created,updated)
                                VALUES(?,?,?,?,?,?,?,?,?)""", (kind, number, body, commitments, sha256_text(body), note, user["id"], now, now)).lastrowid
        fundraising.audit(db, user, "termo_rascunho", {"kind": kind, "version_id": vid, "number": number})
    return vid, {}


def publish(db, user, vid, legal_by, legal_at, requires_reaccept, confirmed):
    """Publica o rascunho: vira a vigente do tipo e a anterior é aposentada. Devolve erros (vazio = publicou)."""
    v = version(db, vid)
    if v is None or v["status"] != "rascunho":
        return {"_": "Este rascunho já foi publicado ou apagado. Recarregue a página."}
    errors = check_draft(db, v["kind"], v["number"], v["body"], v["commitments"], v["id"])
    legal_by = " ".join((legal_by or "").split())[:200]
    legal_at = (legal_at or "").strip()[:10]
    if not legal_by:
        errors["legal_by"] = f"Diga quem revisou (nome do advogado ou escritório) ou escreva “{NO_REVIEW}”."
    elif legal_by.lower() not in (NO_REVIEW, "sem revisao") and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", legal_at):
        errors["legal_at"] = "Informe a data da revisão."
    if not confirmed:
        errors["confirm"] = "Confirme que entende que a versão publicada não muda mais."
    if errors:
        return errors
    now = _now()
    sha = sha256_text(v["body"])
    with db:
        db.execute("UPDATE fund_contract_versions SET status='aposentada', retired_at=? WHERE kind=? AND status='vigente'", (now, v["kind"]))
        db.execute("""UPDATE fund_contract_versions SET status='vigente', sha256=?, legal_reviewed_by=?, legal_reviewed_at=?,
                      requires_reaccept=?, published_by=?, published_at=?, updated=? WHERE id=? AND status='rascunho'""",
                   (sha, legal_by, "" if legal_by.lower() in (NO_REVIEW, "sem revisao") else legal_at,
                    1 if (requires_reaccept and v["kind"] == "adesao") else 0, user["id"], now, now, vid))
        fundraising.audit(db, user, "termo_publicado", {"kind": v["kind"], "version_id": vid, "number": v["number"], "sha256": sha,
                                                        "legal_reviewed_by": legal_by})
    return {}


def text_diff(old, new):
    """Linhas do texto com a marca do que entrou (add), saiu (del) ou ficou igual (eq)."""
    out = []
    for line in difflib.ndiff(normalize(old).split("\n"), normalize(new).split("\n")):
        tag = line[:2]
        if tag == "? ":
            continue
        out.append(({"+ ": "add", "- ": "del"}.get(tag, "eq"), line[2:]))
    return out


# ───────── códigos por e-mail
class SignError(Exception):
    """Motivo pelo qual nada foi assinado. code é a chave do estado na tela."""

    def __init__(self, code, **info):
        super().__init__(code)
        self.code = code
        self.info = info


def _code_hash(code_id, code):
    return hmac.new(_key("codigo"), f"{code_id}:{code}".encode(), hashlib.sha256).hexdigest()


def latest_code(db, user, target):
    return db.execute("SELECT * FROM fund_sign_codes WHERE user_id=? AND target=? ORDER BY id DESC LIMIT 1", (user["id"], target)).fetchone()


def code_view(row, now=None):
    """O que a tela mostra sobre o último código."""
    if row is None:
        return None
    now = now or _now()
    return {"id": row["id"], "to": row["sent_to"], "sent": hhmm(row["sent_at"]), "until": hhmm(row["expires"]),
            "failed": row["status"] == "falhou", "used": row["status"] == "usado",
            "live": row["status"] == "enviado" and row["expires"] > now and row["attempts"] < CODE_TRIES,
            "expired": row["status"] == "enviado" and row["expires"] <= now, "spent": row["attempts"] >= CODE_TRIES,
            "left": max(0, CODE_TRIES - row["attempts"]), "wait": max(0, row["sent_at"] + CODE_RESEND - now)}


def send_code(db, user, target, subject, what):
    """Gera e manda um código novo (o anterior deixa de valer). Devolve a linha; levanta SignError se não deu."""
    if not email_ok(user["email"]):
        raise SignError("sem_email")
    now = _now()
    last = latest_code(db, user, target)
    if last and now - last["sent_at"] < CODE_RESEND:
        raise SignError("espere", wait=CODE_RESEND - (now - last["sent_at"]))
    recent = db.execute("SELECT count(*) FROM fund_sign_codes WHERE user_id=? AND sent_at>?", (user["id"], now - 3600)).fetchone()[0]
    if recent >= CODES_PER_HOUR:
        raise SignError("limite")
    code = f"{secrets.randbelow(10 ** 6):06d}"
    with db:
        db.execute("UPDATE fund_sign_codes SET status='trocado' WHERE user_id=? AND target=? AND status='enviado'", (user["id"], target))
        cid = db.execute("""INSERT INTO fund_sign_codes(user_id,target,code_hash,sent_to,sent_at,expires) VALUES(?,?,?,?,?,?)""",
                         (user["id"], target, "-", mask_email(user["email"]), now, now + CODE_TTL)).lastrowid
        db.execute("UPDATE fund_sign_codes SET code_hash=? WHERE id=?", (_code_hash(cid, code), cid))
    text = (f"Seu código para assinar {what} na Bíblia de Bolso é:\n\n{code}\n\n"
            f"Ele vale por 10 minutos, até as {hhmm(now + CODE_TTL)} (horário de Brasília). Não passe este código para ninguém: "
            "com ele, alguém pode assinar em seu nome.\n\nSe não foi você que pediu, ignore este e-mail e troque a senha da sua conta.")
    if not _send_mail(user["email"], subject, text):
        if _staging():
            session["fund_staging_code"] = {"target": target, "code": code}
        else:
            with db:
                db.execute("UPDATE fund_sign_codes SET status='falhou' WHERE id=?", (cid,))
            raise SignError("envio_falhou")
    return db.execute("SELECT * FROM fund_sign_codes WHERE id=?", (cid,)).fetchone()


def _check_code(db, user, target, typed, now):
    """Confere o código dentro da transação da assinatura. Devolve a linha do código ou o erro (sem levantar)."""
    typed = re.sub(r"\D", "", typed or "")
    row = db.execute("SELECT * FROM fund_sign_codes WHERE user_id=? AND target=? ORDER BY id DESC LIMIT 1", (user["id"], target)).fetchone()
    if row is None or row["status"] in ("falhou", "usado", "trocado"):
        return None, SignError("sem_codigo")
    if row["attempts"] >= CODE_TRIES:
        return None, SignError("tentativas")
    if row["expires"] <= now:
        return None, SignError("codigo_vencido", at=hhmm(row["expires"]))
    if len(typed) != 6 or not hmac.compare_digest(_code_hash(row["id"], typed), row["code_hash"]):
        db.execute("UPDATE fund_sign_codes SET attempts=attempts+1 WHERE id=?", (row["id"],))
        left = CODE_TRIES - row["attempts"] - 1
        return None, (SignError("tentativas") if left <= 0 else SignError("codigo_errado", left=left))
    return row, None


# ───────── assinatura
def _verify_code(db):
    for _ in range(8):
        code = "BB-ASS-" + "".join(secrets.choice(VERIFY_ALPHABET) for _ in range(4)) + "-" + "".join(secrets.choice(VERIFY_ALPHABET) for _ in range(4))
        if not db.execute("SELECT 1 FROM fund_signatures WHERE verify_code=?", (code,)).fetchone():
            return code
    raise RuntimeError("Não foi possível gerar um código de verificação único.")


def row_hash(fields):
    """SHA-256(prev_hash + "\\n" + JSON canônico dos campos). Qualquer campo alterado muda o hash."""
    body = {k: fields[k] for k in SIG_COLUMNS}
    return hashlib.sha256((fields["prev_hash"] + "\n" + canonical(body)).encode("utf-8")).hexdigest()


def check_signer(form_like, commitments):
    """Confere os dados de quem assina. Devolve (dados limpos, {campo: erro})."""
    errors = {}
    name = " ".join((form_like.get("full_name") or "").split())[:160]
    if len(name) < 5 or len(name.split()) < 2:
        errors["full_name"] = "Escreva o nome completo, como no documento."
    cpf = cpf_digits(form_like.get("cpf"))
    if not cpf:
        errors["cpf"] = "Digite o CPF."
    elif not cpf_valid(cpf):
        errors["cpf"] = "Este CPF não existe. Confira os números."
    role = form_like.get("role") or ""
    role_other = " ".join((form_like.get("role_other") or "").split())[:80]
    titles = dict(ROLE_TITLES)
    if role not in titles:
        errors["role"] = "Escolha o seu cargo na igreja."
    elif role == "outro" and len(role_other) < 3:
        errors["role"] = "Escreva o seu cargo."
    representation = form_like.get("representation") or ""
    if representation not in dict(REPRESENTATION):
        errors["representation"] = "Diga por que você pode assinar pela igreja."
    agreed = form_like.get("agreed") or []
    if {int(x) for x in agreed if str(x).isdigit()} != set(range(len(commitments))):
        errors["agreed"] = "Marque todos os compromissos para assinar."
    if not form_like.get("concordo"):
        errors["concordo"] = "Marque que leu o termo e concorda com ele."
    typed = " ".join((form_like.get("typed_name") or "").split())[:160]
    if not typed:
        errors["typed_name"] = "Digite seu nome completo como assinatura."
    elif "full_name" not in errors and not same_name(typed, name):
        errors["typed_name"] = "Digite o mesmo nome do campo Nome completo."
    clean = {"full_name": name, "cpf": cpf, "role": role, "role_title": role_other if role == "outro" else titles.get(role, ""),
             "representation": representation, "typed_name": typed}
    return clean, errors


def sign(db, user, *, kind, version_row, doc_text, snapshot, target, signer, code, shown, auth, concordo_text,
         group_id=None, campaign_id=None, revision=None, forbid_users=(), forbid_text="", ip="", user_agent="", now=None):
    """Assina um documento. É o serviço genérico das etapas seguintes.

    version_row: a versão do termo que vale para este documento (para a 2ª chave, a mesma da 1ª assinatura).
    doc_text: o texto final, já preenchido; snapshot: a fotografia (dict) do que se assina.
    shown: {'version_id', 'doc_sha', 'snapshot_sha'} da tela que a pessoa leu (campos ocultos do formulário).
    signer: o formulário (full_name, cpf, role, role_other, representation, agreed[], concordo, typed_name).
    auth: {'at', 'via'} da sessão. forbid_users: contas que não podem assinar (quem já assinou a 1ª chave).
    Levanta SignError; nada é gravado nesse caso, só a tentativa errada do código. Devolve a linha gravada (dict)."""
    now = now or _now()
    if user["id"] in set(forbid_users or ()):
        raise SignError("mesma_pessoa", text=forbid_text)
    if not email_ok(user["email"]):
        raise SignError("sem_email")
    if not (auth.get("at") and now - auth["at"] <= reauth_seconds(db)):
        raise SignError("entrada_antiga", minutes=reauth_seconds(db) // 60)
    if version_row is None or version_row["status"] == "rascunho":
        raise SignError("sem_termo")
    if str(shown.get("version_id") or "") != str(version_row["id"]):
        raise SignError("versao_trocada", number=version_row["number"])
    doc_sha, snap_json = sha256_text(doc_text), canonical(snapshot)
    snap_sha = hashlib.sha256(snap_json.encode("utf-8")).hexdigest()
    if shown.get("doc_sha") != doc_sha or shown.get("snapshot_sha") != snap_sha:
        raise SignError("conteudo_mudou")
    commitments = commitments_of(version_row)
    clean, errors = check_signer(signer, commitments)
    if errors:
        raise SignError("dados", errors=errors)
    accepted = [commitments[i] for i in range(len(commitments))] + [concordo_text]
    for attempt in range(3):
        failure = None
        try:
            with db:
                if not db.in_transaction:
                    db.execute("BEGIN IMMEDIATE")
                code_row, failure = _check_code(db, user, target, code, now)
                if failure is None:
                    last = db.execute("SELECT row_hash FROM fund_signatures ORDER BY n DESC LIMIT 1").fetchone()
                    fields = {
                        "id": "sig_" + secrets.token_urlsafe(12), "kind": kind, "group_id": group_id, "campaign_id": campaign_id,
                        "revision": revision, "contract_version_id": version_row["id"], "contract_number": version_row["number"],
                        "doc_sha256": doc_sha, "doc_text": normalize(doc_text), "snapshot_json": snap_json, "snapshot_sha256": snap_sha,
                        "user_id": user["id"], "full_name": clean["full_name"], "cpf_enc": cpf_encrypt(clean["cpf"]),
                        "cpf_hmac": cpf_lookup(clean["cpf"]), "cpf_last3": clean["cpf"][-3:], "role_title": clean["role_title"],
                        "representation": clean["representation"], "accepted_json": canonical(accepted), "typed_name": clean["typed_name"],
                        "auth_method": auth.get("via") or "desconhecido", "auth_at": int(auth["at"]), "otp_channel": "email",
                        "otp_to_masked": code_row["sent_to"], "otp_code_id": code_row["id"], "otp_verified_at": now,
                        "ip": (ip or "?")[:45], "user_agent": (user_agent or "")[:300], "signed_at": now,
                        "signed_local": datetime.fromtimestamp(now, BRT).isoformat(), "verify_code": _verify_code(db),
                        "prev_hash": last["row_hash"] if last else GENESIS,
                    }
                    fields["row_hash"] = row_hash(fields)
                    cols = SIG_COLUMNS + ("row_hash",)
                    db.execute(f"INSERT INTO fund_signatures({','.join(cols)}) VALUES({','.join('?' * len(cols))})", [fields[c] for c in cols])
                    db.execute("UPDATE fund_sign_codes SET status='usado', used_at=? WHERE id=?", (now, code_row["id"]))
                    db.execute("DELETE FROM fund_sign_drafts WHERE user_id=? AND target=?", (user["id"], target))
                    fundraising.audit(db, user, "assinatura", {"signature": fields["id"], "kind": kind, "version": version_row["number"]},
                                      group_id=group_id, campaign_id=campaign_id)
        except sqlite3.IntegrityError:
            if attempt == 2:          # duas assinaturas ao mesmo tempo disputaram o mesmo elo da corrente
                raise
            continue
        if failure is not None:
            raise failure
        return fields
    raise SignError("tente_de_novo")


def signature(db, sid):
    return db.execute("SELECT * FROM fund_signatures WHERE id=?", (sid,)).fetchone()


def _row_ok(row):
    """Problemas da própria linha: hash da linha, do texto e da fotografia."""
    if row_hash(dict(row)) != row["row_hash"]:
        return "os dados da assinatura foram alterados depois de gravados"
    if sha256_text(row["doc_text"]) != row["doc_sha256"]:
        return "o texto assinado foi alterado"
    if hashlib.sha256(row["snapshot_json"].encode("utf-8")).hexdigest() != row["snapshot_sha256"]:
        return "a fotografia do que foi assinado foi alterada"
    return None


def verify_chain(db, upto_n=None):
    """Confere a corrente desde a primeira assinatura (até upto_n, se dado). {'ok', 'count', 'bad': {id, n, reason} ou None}."""
    expected, count = GENESIS, 0
    sql, args = "SELECT * FROM fund_signatures ORDER BY n", ()
    if upto_n is not None:
        sql, args = "SELECT * FROM fund_signatures WHERE n<=? ORDER BY n", (upto_n,)
    for row in db.execute(sql, args):
        count += 1
        reason = None
        if row["prev_hash"] != expected:
            reason = "falta uma assinatura anterior ou ela foi alterada"
        else:
            reason = _row_ok(row)
        if reason:
            return {"ok": False, "count": count, "bad": {"id": row["id"], "n": row["n"], "reason": reason, "code": row["verify_code"]}}
        expected = row["row_hash"]
    if upto_n is not None:
        nxt = db.execute("SELECT prev_hash, id, n, verify_code FROM fund_signatures WHERE n>? ORDER BY n LIMIT 1", (upto_n,)).fetchone()
        if nxt and nxt["prev_hash"] != expected:
            return {"ok": False, "count": count, "bad": {"id": nxt["id"], "n": nxt["n"], "code": nxt["verify_code"],
                                                       "reason": "a assinatura seguinte não aponta para esta"}}
    return {"ok": True, "count": count, "bad": None}


def normalize_code(text):
    raw = re.sub(r"[^0-9A-Za-z]", "", (text or "").upper())
    if raw.startswith("BBASS"):
        raw = raw[5:]
    if len(raw) != 8:
        return None
    code = f"BB-ASS-{raw[:4]}-{raw[4:]}"
    return code if VERIFY_RE.match(code) else None


def doc_title(db, row):
    snap = json.loads(row["snapshot_json"])
    church = (snap.get("igreja") or {}).get("nome")
    if row["kind"] == "adesao":
        return f"Termo de adesão {of_church(church)}" if church else "Termo de adesão"
    title = (snap.get("campanha") or {}).get("titulo")
    if row["kind"] == "aditivo":          # etapa 17: o termo da campanha assinado de novo com o plano do aditivo
        return f"Aditivo ao termo da campanha {title}" if title else "Aditivo ao termo da campanha"
    return f"Termo da campanha {title}" if title else "Termo da campanha"


def public_summary(db, code):
    """O que a verificação pública mostra. Nada de CPF, IP, e-mail ou nome completo."""
    code = normalize_code(code)
    row = db.execute("SELECT * FROM fund_signatures WHERE verify_code=?", (code,)).fetchone() if code else None
    if row is None:
        return {"found": False, "code": code}
    chain = verify_chain(db, upto_n=row["n"])
    siblings = db.execute("""SELECT * FROM fund_signatures WHERE kind=? AND group_id IS ? AND campaign_id IS ? AND revision IS ?
                             AND contract_version_id=? AND doc_sha256=? ORDER BY n""",
                          (row["kind"], row["group_id"], row["campaign_id"], row["revision"], row["contract_version_id"], row["doc_sha256"])).fetchall()
    people = [{"name": short_name(s["full_name"]), "role": s["role_title"].lower(), "when": when(s["signed_at"]), "this": s["id"] == row["id"]}
              for s in siblings]
    parts = [f"{p['name']}, {p['role']}, em {p['when']}" for p in people]
    people_text = parts[0] if len(parts) == 1 else ", ".join(parts[:-1]) + " e por " + parts[-1]
    return {"found": True, "ok": chain["ok"], "chain": chain, "code": code, "title": doc_title(db, row), "number": row["contract_number"],
            "revision": row["revision"], "people": people, "people_text": people_text, "doc_sha": row["doc_sha256"], "signed": when(row["signed_at"])}


# ───────── rascunho do formulário (para voltar depois de entrar de novo)
def load_form_draft(db, user, target):
    row = db.execute("SELECT * FROM fund_sign_drafts WHERE user_id=? AND target=?", (user["id"], target)).fetchone()
    if row is None or _now() - row["updated"] > DRAFT_TTL:
        return {}
    data = json.loads(row["body_json"])
    if row["cpf_enc"]:
        data["cpf"] = cpf_format(cpf_decrypt(row["cpf_enc"]) or "")
    return data


def save_form_draft(db, user, target, form):
    data = {k: " ".join((form.get(k) or "").split())[:160] for k in ("full_name", "role", "role_other", "representation")}
    data["agreed"] = [x for x in form.getlist("agreed") if x.isdigit()][:10]
    data["concordo"] = bool(form.get("concordo"))
    cpf = cpf_digits(form.get("cpf"))[:11]
    with db:
        db.execute("""INSERT INTO fund_sign_drafts(user_id,target,body_json,cpf_enc,updated) VALUES(?,?,?,?,?)
                      ON CONFLICT(user_id,target) DO UPDATE SET body_json=excluded.body_json, cpf_enc=excluded.cpf_enc, updated=excluded.updated""",
                   (user["id"], target, canonical(data), cpf_encrypt(cpf) if cpf else "", _now()))


# ───────── termo de adesão de uma igreja
def module_visible(db, user):
    """Enquanto o módulo estiver desligado em /ademir, só o dono do site vê as telas da assinatura."""
    return fundraising.is_open(db) or bool(user and _is_owner(user))


def _base_url():
    base = (current_app.config.get("PUBLIC_BASE_URL") or os.environ.get("PUBLIC_BASE_URL") or "").rstrip("/")
    return base or "https://bibliadebolso.com"


def adhesion_document(db, g, c, version_row, pol=None):
    """(texto final, blocos, fotografia, valores) do termo de adesão desta igreja nesta versão, com a política em vigor."""
    pol = pol or fundraising.policy(db)
    fee = ("a taxa que a Bíblia de Bolso definir antes de ligar a arrecadação" if pol["fee_bps"] is None
           else fundraising.pct_text(pol["fee_bps"]) + (f" mais {fundraising.money(pol['fee_fixed_cents'])}" if pol["fee_fixed_cents"] else ""))
    values = {"igreja.nome": g["name"], "igreja.cidade": f"{c['city']} ({c['uf']})",
              "igreja.endereco": _base_url().split("://", 1)[-1] + f"/comunidade/g/{g['slug']}", "taxa": fee,
              "politica.versao": str(pol["version"]), "contas.prazo": str(pol["proof_deadline_days"]),
              "contas.minimo": f"{pol['proof_min_pct']}%", "termo.versao": version_row["number"]}
    text, blocks = render(version_row["body"], values)
    snapshot = {"documento": "adesao", "termo": {"id": version_row["id"], "versao": version_row["number"], "sha256": version_row["sha256"]},
                "igreja": {"id": g["id"], "slug": g["slug"], "nome": g["name"], "cidade": c["city"], "uf": c["uf"]},
                "politica": {"versao": pol["version"], "taxa_bps": pol["fee_bps"], "taxa_fixa_centavos": pol["fee_fixed_cents"],
                             "prazo_contas_dias": pol["proof_deadline_days"], "minimo_comprovado_pct": pol["proof_min_pct"]},
                "compromissos": commitments_of(version_row)}
    return text, blocks, snapshot, values


def of_church(name):
    """'da Igreja Esperança' ou 'da igreja Bola de Neve': o nome quase sempre já começa com Igreja."""
    return f"da {name}" if (name or "").lower().startswith("igreja") else f"da igreja {name}"


def concordo_text(g):
    return f"Li o termo e concordo com ele em nome {of_church(g['name'])}."


def adhesion_summary(g, c, pol):
    fee = ("A taxa do site ainda não foi definida. Ela aparece aqui antes de a arrecadação ser ligada."
           if pol["fee_bps"] is None else
           f"A taxa do site hoje é de {fundraising.pct_text(pol['fee_bps'])} por contribuição"
           + (f", mais {fundraising.money(pol['fee_fixed_cents'])}" if pol["fee_fixed_cents"] else "")
           + ". Cada campanha fica com a taxa do dia em que abriu.")
    return [f"Você assina em nome {of_church(g['name'])}, de {c['city']} ({c['uf']}), como responsável pela página dela.",
            "A igreja recebe as contribuições na conta dela na Stripe e responde pelo uso do dinheiro.",
            fee,
            f"Em até {pol['proof_deadline_days']} dias depois de encerrar cada campanha, a igreja publica as notas de pelo menos "
            f"{pol['proof_min_pct']}% do que chegou a ela.",
            "Reembolsos e contestações de cartão saem da conta da igreja. Em caso de fraude, a Bíblia de Bolso pode suspender e devolver o dinheiro.",
            "Nenhuma campanha promete bênção, cura ou prosperidade em troca de contribuição."]


def adhesion_status(db, group_id):
    """{'current': versão vigente, 'signed': última assinatura de adesão da igreja, 'needs': precisa assinar (de novo)}."""
    cur = current_version(db, "adesao")
    last = db.execute("SELECT * FROM fund_signatures WHERE kind='adesao' AND group_id=? ORDER BY n DESC LIMIT 1", (group_id,)).fetchone()
    # Pede de novo se alguma versão publicada depois da assinada exigiu novo aceite, mesmo que a vigente não exija.
    pending = last is not None and db.execute(
        "SELECT 1 FROM fund_contract_versions WHERE kind='adesao' AND status!='rascunho' AND requires_reaccept=1 AND id>? LIMIT 1",
        (last["contract_version_id"],)).fetchone() is not None
    needs = cur is not None and (last is None or pending)
    return {"current": cur, "signed": last, "needs": needs}


def _church_or_404(db, slug):
    import churches
    import social
    social.gate()
    g = social._group(db, slug)
    c = churches.profile(db, g["id"])
    if c is None:
        abort(404)
    return g, c


ERRORS = {   # título e texto de cada estado em que nada foi assinado
    "codigo_errado": ("Código errado", "O código não confere."),
    "tentativas": ("Código bloqueado", "Você errou o código 5 vezes. Peça outro código."),
    "codigo_vencido": ("Código vencido", "Este código venceu."),
    "sem_codigo": ("Falta o código", "Peça o código de 6 números antes de assinar."),
    "conteudo_mudou": ("O termo mudou enquanto você lia", "Leia o resumo novo antes de assinar. Nada foi assinado."),
    "versao_trocada": ("Versão do termo trocada", "A Bíblia de Bolso publicou outra versão do termo enquanto você lia. Leia a versão nova antes de assinar. Nada foi assinado."),
    "entrada_antiga": ("Entrada antiga", "Por segurança, entre de novo na sua conta para assinar. Você volta para esta tela com tudo preenchido."),
    "mesma_pessoa": ("Mesma pessoa nas duas assinaturas", "A confirmação precisa ser de outra pessoa da tesouraria."),
    "sem_email": ("Conta sem e-mail", "Sua conta não tem um e-mail para receber o código. Cadastre um e-mail na sua conta e volte aqui."),
    "envio_falhou": ("O código não foi enviado", "O envio do e-mail falhou. Tente de novo em 1 minuto. Nada foi assinado."),
    "espere": ("Espere um pouco", "Você acabou de pedir um código."),
    "limite": ("Muitos códigos", "Você pediu muitos códigos na última hora. Tente de novo mais tarde."),
    "sem_termo": ("Sem termo publicado", "Ainda não há termo publicado para assinar."),
    "dados": ("Confira os campos", "Alguns campos precisam de correção. Nada foi assinado."),
    "tente_de_novo": ("Tente de novo", "Outra assinatura entrou no mesmo instante. Tente de novo. Nada foi assinado."),
}


def error_view(err):
    if err is None:
        return None
    title, text = ERRORS.get(err.code, ("Não foi possível assinar", "Nada foi assinado."))
    info = err.info
    if err.code == "codigo_errado":
        left = info.get("left", 0)
        text += f" Falta{'m' if left != 1 else ''} {left} tentativa{'s' if left != 1 else ''}."
    elif err.code == "codigo_vencido" and info.get("at"):
        text = f"Este código venceu às {info['at']}. Peça outro código."
    elif err.code == "entrada_antiga":
        text = (f"Por segurança, entre de novo na sua conta para assinar. Sua última entrada foi há mais de {info.get('minutes', 10)} minutos. "
                "Você volta para esta tela com tudo preenchido.")
    elif err.code == "espere":
        wait = info.get("wait", CODE_RESEND)
        text = f"Você pode pedir outro código em {wait // 60}:{wait % 60:02d}."
    elif err.code == "mesma_pessoa" and info.get("text"):
        text = info["text"] + " " + text
    where = {"codigo_errado": "confirmar", "tentativas": "confirmar", "codigo_vencido": "confirmar", "sem_codigo": "confirmar",
             "envio_falhou": "confirmar", "espere": "confirmar", "limite": "confirmar", "sem_email": "confirmar",
             "entrada_antiga": "confirmar", "dados": "quem", "conteudo_mudou": "resumo", "versao_trocada": "resumo"}.get(err.code, "assinar")
    return {"code": err.code, "title": title, "text": text, "where": where, "errors": info.get("errors") or {}}


def _target(g):
    return f"adesao:{g['id']}"


def _adhesion_context(db, g, c, user, form=None, err=None, notice=None):
    pol = fundraising.policy(db)
    status = adhesion_status(db, g["id"])
    v = status["current"]
    ctx = dict(grp=g, c=c, pol=pol, status=status, v=v, kinds=KINDS, role_titles=ROLE_TITLES, representation=REPRESENTATION,
               is_signer=g["owner_id"] == user["id"], admin_view=_is_owner(user) and g["owner_id"] != user["id"], when=when, hhmm=hhmm,
               hash_blocks=hash_blocks, err=error_view(err), notice=notice, module_open=fundraising.is_open(db), auth_names=AUTH_NAMES,
               of_church=of_church, is_admin=_is_owner(user))
    if v is None:
        return ctx
    text, blocks, snapshot, _ = adhesion_document(db, g, c, v, pol)
    target = _target(g)
    filled = load_form_draft(db, user, target)
    if form is not None:
        filled = {k: form.get(k, "") for k in ("full_name", "cpf", "role", "role_other", "representation", "typed_name")}
        filled["agreed"] = form.getlist("agreed")
        filled["concordo"] = bool(form.get("concordo"))
    if not filled.get("full_name"):
        filled["full_name"] = user["name"]
    auth = auth_info()
    recent = auth_recent(db, auth)
    code = code_view(latest_code(db, user, target))
    staging_code = session.get("fund_staging_code") if _staging() else None
    if staging_code and staging_code.get("target") != target:
        staging_code = None
    done = {"ler": True, "concordar": bool(filled.get("agreed")), "identificar": bool(filled.get("cpf")), "confirmar": bool(code and code["live"])}
    ctx.update(text=text, blocks=blocks, toc=clauses(blocks), minutes=reading_minutes(text), snapshot=snapshot,
               doc_sha=sha256_text(text), snap_sha=sha256_json(snapshot), summary=adhesion_summary(g, c, pol), commitments=commitments_of(v),
               provisional=provisional(v), filled=filled, auth=auth, auth_ago=max(0, (_now() - auth["at"]) // 60) if auth["at"] else None,
               recent=recent, reauth_minutes=reauth_seconds(db) // 60, code=code, masked=mask_email(user["email"]), has_email=email_ok(user["email"]),
               staging_code=staging_code["code"] if staging_code else None, done=done,
               concordo_text=concordo_text(g),
               login_next=url_for("fund_sign.adhesion", slug=g["slug"]) + "#confirmar")
    return ctx


def _no_store(response):
    response = make_response(response)
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Robots-Tag"] = "noindex, nofollow"
    return response


@bp.route("/comunidade/g/<slug>/arrecadacao/adesao", methods=["GET", "POST"])
@login_required
def adhesion(slug):
    """Termo de adesão da igreja: resumo, texto completo, compromissos, quem assina, código e assinatura."""
    db = get_db()
    user = current_user()
    if not module_visible(db, user):
        abort(404)
    g, c = _church_or_404(db, slug)
    if g["owner_id"] != user["id"] and not _is_owner(user):
        abort(404)                       # só o responsável pela página assina; o dono do site vê para conferir
    if request.method == "GET":
        return _no_store(render_template("fund_sign.html", **_adhesion_context(db, g, c, user)))
    if g["owner_id"] != user["id"]:
        abort(403)
    status = adhesion_status(db, g["id"])
    v = status["current"]
    if v is None:
        abort(409)
    action = request.form.get("acao")
    target = _target(g)
    save_form_draft(db, user, target, request.form)
    if action == "reentrar":         # guarda o que foi preenchido e leva à entrada; a volta é para esta tela
        return redirect(url_for("accounts.login", next=url_for("fund_sign.adhesion", slug=slug) + "#confirmar"), code=303)
    if action == "codigo":
        try:
            if not auth_recent(db):
                raise SignError("entrada_antiga", minutes=reauth_seconds(db) // 60)
            send_code(db, user, target, "Seu código para assinar o termo de adesão", f"o termo de adesão {of_church(g['name'])}")
        except SignError as e:
            return _no_store((render_template("fund_sign.html", **_adhesion_context(db, g, c, user, request.form, e)), 422))
        return redirect(url_for("fund_sign.adhesion", slug=slug) + "#confirmar", code=303)
    if action != "assinar":
        abort(400)
    text, _, snapshot, _ = adhesion_document(db, g, c, v)
    form = request.form
    signer = {k: form.get(k) for k in ("full_name", "cpf", "role", "role_other", "representation", "typed_name", "concordo")}
    signer["agreed"] = form.getlist("agreed")
    try:
        row = sign(db, user, kind="adesao", version_row=v, doc_text=text, snapshot=snapshot, target=target, signer=signer,
                   code=form.get("code"), shown={"version_id": form.get("version_id"), "doc_sha": form.get("doc_sha"),
                                                 "snapshot_sha": form.get("snap_sha")},
                   auth=auth_info(), concordo_text=concordo_text(g), group_id=g["id"],
                   ip=client_ip(), user_agent=request.headers.get("User-Agent", ""))
    except SignError as e:
        return _no_store((render_template("fund_sign.html", **_adhesion_context(db, g, c, user, form, e)), 422))
    session.pop("fund_staging_code", None)
    mailed = send_receipt(db, row, user)
    flash("Termo assinado." + ("" if mailed else " Não conseguimos mandar a cópia por e-mail agora; ela fica nesta página."))
    return redirect(url_for("fund_sign.receipt", sid=row["id"], feito=1), code=303)


@bp.get("/comunidade/g/<slug>/arrecadacao/adesao/termo.txt")
@login_required
def adhesion_text(slug):
    """O texto do termo como a igreja vai assinar, para guardar ou mandar ao advogado da igreja."""
    db = get_db()
    user = current_user()
    if not module_visible(db, user):
        abort(404)
    g, c = _church_or_404(db, slug)
    if g["owner_id"] != user["id"] and not _is_owner(user):
        abort(404)
    v = current_version(db, "adesao")
    if v is None:
        abort(404)
    text, _, _, _ = adhesion_document(db, g, c, v)
    body = f"{KINDS['adesao']}, versão {v['number']}\nCódigo do texto (SHA-256): {sha256_text(text)}\n\n{text}\n"
    response = make_response(body)
    response.headers["Content-Type"] = "text/plain; charset=utf-8"
    response.headers["Content-Disposition"] = f'attachment; filename="termo-de-adesao-v{v["number"]}.txt"'
    response.headers["Cache-Control"] = "no-store"
    return response


# ───────── comprovante
def manifest(db, row):
    snap = json.loads(row["snapshot_json"])
    via = AUTH_NAMES.get(row["auth_method"], "conta")
    return {"title": doc_title(db, row), "kind": dict(KINDS, aditivo="Aditivo ao termo da campanha").get(row["kind"], row["kind"]), "number": row["contract_number"],
            "revision": row["revision"], "doc_sha": row["doc_sha256"], "snap_sha": row["snapshot_sha256"],
            "name": row["full_name"], "role": row["role_title"], "cpf": cpf_masked(row["cpf_last3"]),
            "representation": dict(REPRESENTATION).get(row["representation"], row["representation"]),
            "brt": when(row["signed_at"]) + ", horário de Brasília", "utc": utc(row["signed_at"], "%d/%m/%Y %H:%M UTC"),
            "how": f"Entrada pela {via} às {hhmm(row['auth_at'])} e código enviado para {row['otp_to_masked']}, confirmado às {hhmm(row['otp_verified_at'])}",
            "ip": row["ip"], "ua": row["user_agent"], "code": row["verify_code"], "church": (snap.get("igreja") or {}),
            "accepted": json.loads(row["accepted_json"]), "typed": row["typed_name"]}


def can_see_receipt(db, user, row):
    import staff
    if not user:
        return False
    if row["user_id"] == user["id"] or _is_owner(user):
        return True
    return bool(row["group_id"] and staff.can(db, row["group_id"], user, "tesouraria"))


def send_receipt(db, row, user):
    m = manifest(db, row)
    base = _base_url()
    text = "\n".join([
        f"Você assinou: {m['title']}, versão {m['number']}.", "",
        f"Código do texto (SHA-256): {m['doc_sha']}",
        f"Assinou: {m['name']}, {m['role']} · CPF {m['cpf']}",
        f"Representação: {m['representation']}",
        f"Quando: {m['brt']} · {m['utc']}",
        f"Como confirmou: {m['how']}",
        f"Endereço IP: {m['ip']}", "",
        f"Comprovante e texto assinado: {base}{url_for('fund_sign.receipt', sid=row['id'])}",
        f"Código de verificação: {m['code']}. Qualquer pessoa confere em {base}{url_for('fund_sign.verify')} sem ver o CPF.", "",
        "Assinatura eletrônica no site, com registro de evidências. Não é assinatura com certificado ICP-Brasil.",
        "Se não foi você que assinou, responda este e-mail agora."])
    return _send_mail(user["email"], f"Comprovante: {m['title']}", text) if email_ok(user["email"]) else False


@bp.get("/assinaturas/<sid>")
@login_required
def receipt(sid):
    db = get_db()
    user = current_user()
    row = signature(db, sid)
    if row is None or not can_see_receipt(db, user, row):
        abort(404)
    _, blocks = render(row["doc_text"], {})
    own = _row_ok(row) is None
    back = None
    if row["group_id"]:
        g = db.execute("SELECT slug, name FROM groups WHERE id=?", (row["group_id"],)).fetchone()
        back = (url_for("social.group", slug=g["slug"]), g["name"]) if g else None
    return _no_store(render_template("fund_receipt.html", row=row, m=manifest(db, row), blocks=blocks, own_ok=own, back=back,
                                     done=request.args.get("feito") == "1", hash_blocks=hash_blocks))


# ───────── verificação pública
@bp.route("/assinaturas/verificar", methods=["GET", "POST"])
def verify():
    db = get_db()
    if not module_visible(db, current_user()):
        abort(404)
    typed = (request.values.get("codigo") or "").strip()[:40]
    result = public_summary(db, typed) if typed else None
    response = make_response(render_template("fund_verify.html", typed=typed, result=result, hash_blocks=hash_blocks))
    response.headers["X-Robots-Tag"] = "noindex"
    return response


# ───────── /ademir: termos e assinaturas
def _sample_values(kind, number):
    if kind == "adesao":
        return {"igreja.nome": "Igreja Esperança (exemplo)", "igreja.cidade": "Campinas (SP)",
                "igreja.endereco": "bibliadebolso.com/comunidade/g/igreja-esperanca", "taxa": "2,50%", "politica.versao": "3",
                "contas.prazo": "90", "contas.minimo": "80%", "termo.versao": number}
    return {"igreja.nome": "Igreja Esperança (exemplo)", "campanha.titulo": "Telhado novo do templo", "campanha.meta": "R$ 42.000,00",
            "campanha.inicio": "05/12/2026", "campanha.fim": "10/01/2027",
            "campanha.itens": "telhas e estrutura (R$ 24.000), mão de obra (R$ 12.500), calhas e forro (R$ 5.500)",
            "campanha.sobra": "pintura do salão de entrada", "campanha.falta": "os itens na ordem, telhas primeiro",
            "contas.data": "10/04/2027", "contas.minimo": "80%", "taxa": "2,50%", "adesao.data": "21/11/2026", "termo.versao": number}


def _admin_context(db, kind, form=None, errors=None, view_id=None):
    cur, draft = current_version(db, kind), draft_version(db, kind)
    names = fundraising._people(db, [r["created_by"] for r in versions(db, kind)] + [r["published_by"] for r in versions(db, kind)])
    rows = [dict(r, by_name=names.get(r["published_by"] or r["created_by"], "conta apagada"), provisional=provisional(r),
                 signed=db.execute("SELECT count(*) FROM fund_signatures WHERE contract_version_id=?", (r["id"],)).fetchone()[0])
            for r in versions(db, kind)]
    editing = {"number": draft["number"] if draft else next_number(db, kind),
               "body": draft["body"] if draft else DEFAULT_BODY[kind], "commitments": draft["commitments"] if draft else DEFAULT_COMMITMENTS[kind],
               "note": draft["note"] if draft else ""}
    if form is not None:
        editing = {k: form.get(k, editing[k]) for k in editing}
    preview_text, preview_blocks = render(editing["body"], _sample_values(kind, editing["number"]))
    diff = text_diff(cur["body"], editing["body"]) if cur else None
    view = version(db, view_id) if view_id else None
    if view is not None and view["kind"] != kind:
        view = None
    view_prev = None
    if view is not None:
        view_prev = db.execute("SELECT * FROM fund_contract_versions WHERE kind=? AND id<? AND status!='rascunho' ORDER BY id DESC LIMIT 1",
                               (kind, view["id"])).fetchone()
    return dict(kind=kind, kinds=KINDS, cur=cur, draft=draft, rows=rows, editing=editing, errors=errors or {}, fields=FIELDS[kind],
                preview_blocks=preview_blocks, preview_sha=sha256_text(editing["body"]), diff=diff, when=when, hash_blocks=hash_blocks,
                view=view, view_blocks=render(view["body"], {})[1] if view else None,
                view_diff=text_diff(view_prev["body"], view["body"]) if view is not None and view_prev is not None else None, view_prev=view_prev,
                no_review=NO_REVIEW, provisional=provisional, subnav=fundraising.subnav("termos"), today=datetime.now(BRT).strftime("%Y-%m-%d"),
                draft_unknown=unknown_fields(kind, editing["body"]))


@bp.route("/ademir/arrecadacao/termos", methods=["GET", "POST"])
@admin_required
def admin_terms():
    db = get_db()
    kind = request.values.get("tipo") if request.values.get("tipo") in KINDS else "adesao"
    if request.method == "GET":
        return render_template("admin_fund_terms.html", **_admin_context(db, kind, view_id=request.args.get("ver", type=int)))
    user = current_user()
    action = request.form.get("acao")
    here = url_for("fund_sign.admin_terms", tipo=kind)
    if action == "salvar":
        _, errors = save_draft(db, user, kind, (request.form.get("number") or "").strip(), request.form.get("body"),
                               request.form.get("commitments"), request.form.get("note"))
        if errors:
            return render_template("admin_fund_terms.html", **_admin_context(db, kind, request.form, errors)), 422
        flash("Rascunho salvo. Ele só vale depois de publicado.")
        return redirect(here + "#rascunho", code=303)
    if action == "apagar":
        draft = draft_version(db, kind)
        if draft:
            with db:
                db.execute("DELETE FROM fund_contract_versions WHERE id=? AND status='rascunho'", (draft["id"],))
                fundraising.audit(db, user, "termo_rascunho_apagado", {"kind": kind, "version_id": draft["id"]})
        flash("Rascunho apagado.")
        return redirect(here, code=303)
    if action == "publicar":
        draft = draft_version(db, kind)
        if draft is None:
            flash("Não há rascunho para publicar.")
            return redirect(here, code=303)
        errors = publish(db, user, draft["id"], request.form.get("legal_by"), request.form.get("legal_at"),
                         bool(request.form.get("reaccept")), bool(request.form.get("confirm")))
        if errors:
            ctx = _admin_context(db, kind, errors=errors)
            ctx["publish_form"] = request.form
            return render_template("admin_fund_terms.html", **ctx), 422
        flash(f"Versão {draft['number']} publicada. A partir de agora, quem assinar este termo assina esta versão.")
        return redirect(here, code=303)
    abort(400)


@bp.get("/ademir/arrecadacao/assinaturas")
@admin_required
def admin_signatures():
    db = get_db()
    chain = verify_chain(db)
    rows = db.execute("""SELECT s.n, s.id, s.kind, s.contract_number, s.full_name, s.role_title, s.cpf_last3, s.signed_at, s.verify_code,
                                s.group_id, g.name AS church FROM fund_signatures s LEFT JOIN groups g ON g.id=s.group_id
                         ORDER BY s.n DESC LIMIT 100""").fetchall()
    return render_template("admin_fund_signatures.html", chain=chain, rows=rows, kinds=KIND_SHORT, when=when, cpf_masked=cpf_masked,
                           checked_at=hhmm(_now()), subnav=fundraising.subnav("assinaturas"))


@bp.get("/ademir/arrecadacao/assinaturas/<sid>.json")
@admin_required
def admin_signature_json(sid):
    """Evidências de uma assinatura, para entregar a um advogado. O CPF vai mascarado (o cifrado vai como está)."""
    db = get_db()
    row = signature(db, sid)
    if row is None:
        abort(404)
    data = {k: row[k] for k in SIG_COLUMNS + ("row_hash", "n")}
    data["snapshot"] = json.loads(row["snapshot_json"])
    data["accepted"] = json.loads(row["accepted_json"])
    data["cpf_mascarado"] = cpf_masked(row["cpf_last3"])
    data["conferencia"] = {"linha": _row_ok(row) or "confere", "corrente": verify_chain(db, upto_n=row["n"])}
    response = jsonify(data)
    response.headers["Content-Disposition"] = f'attachment; filename="assinatura-{row["verify_code"]}.json"'
    response.headers["Cache-Control"] = "no-store"
    return response


def terms_now(db):
    """Texto curto da versão em vigor de cada termo (para a tela de políticas)."""
    out = {}
    for kind in KINDS:
        v = current_version(db, kind)
        out[kind] = f"Versão {v['number']}, de {when(v['published_at'], '%d/%m/%Y')}" if v else "Nenhum publicado"
    return out
