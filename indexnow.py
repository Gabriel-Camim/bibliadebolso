"""Aviso de páginas novas pelo IndexNow (Bing, Yandex, Seznam, Naver e os outros buscadores do protocolo).

O Google não usa o IndexNow: para ele continuam valendo o sitemap.xml e o Search Console.

Como funciona
- A chave fica em INDEXNOW_KEY ou, sem ela, sai do SECRET_KEY (HMAC-SHA256 de um rótulo fixo, 32 caracteres
  hexadecimais). É estável entre deploys e não revela o SECRET_KEY. O buscador confere a chave em /<chave>.txt.
- Uma vez por dia (horário de Brasília), na rotina de /loja/tarefas, os endereços do sitemap são comparados com o
  que já foi avisado. Cada endereço tem uma impressão (endereço + versão do conteúdo, quando ela é barata de calcular:
  trilhas, temas, humores). Só sai o que é novo ou mudou.
- Primeira vez: o sitemap tem uns 5 mil capítulos e aberturas da Bíblia. O protocolo aceita receber tudo, mas para não
  parecer avalanche saem todas as páginas que não são da Bíblia e no máximo BIBLE_PER_DAY páginas da Bíblia por dia;
  o resto vai nos dias seguintes. Pedidos de no máximo 10.000 endereços (limite do IndexNow).
- 200 e 202 são sucesso. Qualquer outro código ou falha de rede deixa os endereços pendentes, registra um aviso no log
  e tenta de novo depois de RETRY_HOURS. Nunca levanta exceção.
- Só roda na produção: nada na homologação (HOMOLOGACAO=1, STAGING=1), em prévias de pull request da Render
  (IS_PULL_REQUEST=true) ou sem PUBLIC_BASE_URL https com domínio próprio. Nos testes só roda com INDEXNOW_TEST.

O registro fica no banco (tabela community_settings, que é só chave e valor e é lida chave por chave), e não num
arquivo em APP_DATA_DIR: a Render gratuita apaga o disco a cada deploy e a cada vez que o serviço dorme, e o
recomeço mandaria a primeira leva de novo várias vezes por dia. Nada é enviado a pessoas.
"""
import hashlib
import hmac
import json
import os
import re
import time
from datetime import datetime, timedelta, timezone
from ipaddress import ip_address
from urllib.parse import urlsplit

import requests
from flask import current_app

ENDPOINT = "https://api.indexnow.org/indexnow"
MAX_PER_REQUEST = 10_000        # limite do protocolo por pedido
BIBLE_PER_DAY = 2_000           # páginas da Bíblia por dia; as outras vão todas
RETRY_HOURS = 6                 # depois de uma falha, espera isto antes de tentar de novo
TIMEOUT = 20
BIBLE_PREFIX = "/biblia/"
STATE_KEY = "indexnow_estado"   # JSON grande: só a rotina diária lê
DAY_KEY = "indexnow_dia"        # pequeno: a rotina de hora em hora lê só este
FAIL_KEY = "indexnow_falha"
_KEY_LABEL = b"bibliadebolso:indexnow:v1"
_VALID_KEY = re.compile(r"^[A-Za-z0-9-]{8,128}$")
BRASILIA = timezone(timedelta(hours=-3))


def key():
    """INDEXNOW_KEY (8 a 128 letras, números ou hífen) ou 32 hexadecimais derivados do SECRET_KEY."""
    configured = (os.getenv("INDEXNOW_KEY") or "").strip()
    if _VALID_KEY.match(configured):
        return configured
    secret = str(current_app.config.get("SECRET_KEY") or "").encode()
    return hmac.new(secret, _KEY_LABEL, hashlib.sha256).hexdigest()[:32]


def _origin():
    return (current_app.config.get("PUBLIC_BASE_URL") or "").strip().rstrip("/")


def key_location():
    return f"{_origin()}/{key()}.txt"


def skip_reason():
    """Por que não avisar daqui (None = pode avisar)."""
    config = current_app.config
    if config.get("HOMOLOGACAO") or os.getenv("HOMOLOGACAO") == "1" or os.getenv("STAGING") == "1":
        return "homologação"
    if os.getenv("IS_PULL_REQUEST") == "true" or os.getenv("PREVIEW") == "1":
        return "prévia"
    if config.get("TESTING") and not config.get("INDEXNOW_TEST"):
        return "testes"
    parts = urlsplit(_origin())
    host = (parts.hostname or "").rstrip(".").lower()
    if parts.scheme != "https" or not host:
        return "sem PUBLIC_BASE_URL https"
    try:
        address = ip_address(host)
        local = address.is_private or address.is_loopback
    except ValueError:
        local = host == "localhost" or host.endswith((".localhost", ".local", ".internal", ".invalid")) or "." not in host
    if local:
        return "endereço local"
    if host.endswith(".onrender.com"):
        return "sem domínio próprio"      # o endereço provisório da Render não é o canônico do site
    return None


def _today():
    return datetime.now(BRASILIA).date().isoformat()


def _token(path, version):
    return hashlib.sha256(f"{path}\n{version}".encode()).hexdigest()[:12]


def _get(db, name, default=""):
    row = db.execute("SELECT value FROM community_settings WHERE key=?", (name,)).fetchone()
    return row["value"] if row else default


def _put(db, pairs):
    with db:
        for name, value in pairs:
            db.execute("INSERT INTO community_settings(key,value) VALUES(?,?) "
                       "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (name, value))


def _load(db):
    try:
        data = json.loads(_get(db, STATE_KEY) or "{}")
        return set(data.get("enviados") or ())
    except (ValueError, TypeError, AttributeError):
        return set()


def plan(entries, sent, bible_limit=BIBLE_PER_DAY):
    """Escolhe o que avisar hoje. Devolve (lote, pendentes no total) com o lote como [(caminho, impressão)]."""
    pending = [(path, _token(path, version)) for path, version in entries if _token(path, version) not in sent]
    others = [item for item in pending if not item[0].startswith(BIBLE_PREFIX)]
    bible = [item for item in pending if item[0].startswith(BIBLE_PREFIX)][:max(0, bible_limit)]
    return others + bible, len(pending)


def _post(urls):
    """Um pedido ao IndexNow. Devolve (ok, descrição curta)."""
    payload = {"host": urlsplit(_origin()).hostname, "key": key(), "keyLocation": key_location(), "urlList": urls}
    try:
        response = requests.post(ENDPOINT, json=payload, timeout=TIMEOUT,
                                 headers={"Content-Type": "application/json; charset=utf-8"})
    except Exception as error:             # rede, DNS, tempo esgotado: tenta de novo depois
        return False, type(error).__name__
    if response.status_code in (200, 202):
        return True, str(response.status_code)
    return False, f"HTTP {response.status_code}"


def run(db=None):
    """Chamada pela rotina de /loja/tarefas. Devolve {enviadas, pendentes} ou {pulado: motivo}. Nunca levanta."""
    try:
        return _run(db)
    except Exception:
        current_app.logger.warning("IndexNow: falha inesperada ao preparar o aviso.", exc_info=True)
        return {"pulado": "erro interno"}


def _run(db):
    reason = skip_reason()
    if reason:
        return {"pulado": reason}
    if db is None:
        from core import get_db
        db = get_db()
    today = _today()
    if _get(db, DAY_KEY) == today:
        return {"pulado": "já avisou hoje"}
    failed = _get(db, FAIL_KEY)
    if failed.isdigit() and time.time() - int(failed) < RETRY_HOURS * 3600:
        return {"pulado": "aguardando nova tentativa"}
    import seo
    entries = seo.sitemap_entries()
    sent = _load(db)
    batch, pending = plan(entries, sent)
    origin = _origin()
    done, error = [], ""
    for start in range(0, len(batch), MAX_PER_REQUEST):
        chunk = batch[start:start + MAX_PER_REQUEST]
        ok, detail = _post([origin + path for path, _ in chunk])
        if not ok:
            error = detail
            break
        done.extend(token for _, token in chunk)
    current = {_token(path, version) for path, version in entries}
    # Guarda só impressões de páginas que ainda existem: página removida ou mudada sai do registro sozinha.
    kept = sorted((sent | set(done)) & current)
    pairs = [(STATE_KEY, json.dumps({"v": 1, "enviados": kept}, separators=(",", ":")))] if done or not error else []
    if error:
        pairs.append((FAIL_KEY, str(int(time.time()))))
        current_app.logger.warning("IndexNow: aviso de %d endereços não foi aceito (%s); ficam para a próxima.",
                                   len(batch) - len(done), error)
    else:
        pairs += [(DAY_KEY, today), (FAIL_KEY, "")]
        if done:
            current_app.logger.info("IndexNow: %d endereços avisados.", len(done))
    _put(db, pairs)
    result = {"enviadas": len(done), "pendentes": pending - len(done)}
    if error:
        result["erro"] = error
    return result


def key_file(name):
    """Conteúdo de /<name>.txt quando name é a chave; None nos outros casos (404)."""
    expected = key()
    if hmac.compare_digest(name.encode(), expected.encode()):
        return expected
    return None
