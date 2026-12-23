"""Cópia permanente dos áudios da voz num bucket Cloudflare R2 (ou outro S3 compatível).

A Render não tem disco permanente neste serviço: a pasta instance/tts some a cada deploy. Com o R2 configurado,
cada áudio gerado também é guardado no bucket e, depois de um deploy, volta de lá em vez de ser cobrado de novo
na ElevenLabs. Sem as variáveis, tudo continua só no disco local, como antes.

Variáveis (no painel da Render, nunca no código):
  R2_ACCOUNT_ID, R2_ACCESS_KEY_ID, R2_SECRET_ACCESS_KEY  credenciais de um token R2 com leitura e escrita
  R2_TTS_BUCKET                                          bucket privado (se faltar, usa R2_BUCKET)
  R2_TTS_PREFIX                                          pasta dentro do bucket (padrão "tts/")

A assinatura AWS SigV4 é feita aqui mesmo, com requests, para não carregar o boto3 num servidor de 512 MB.
"""
import hashlib
import hmac
import logging
import os
import threading
from datetime import datetime, timezone
from urllib.parse import quote

import requests

log = logging.getLogger("app")
_warned = {"get": False, "put": False}


def _conf():
    account = (os.getenv("R2_ACCOUNT_ID") or "").strip()
    key_id = (os.getenv("R2_ACCESS_KEY_ID") or "").strip()
    secret = (os.getenv("R2_SECRET_ACCESS_KEY") or "").strip()
    bucket = (os.getenv("R2_TTS_BUCKET") or os.getenv("R2_BUCKET") or "").strip()
    if not (account and key_id and secret and bucket):
        return None
    prefix = os.getenv("R2_TTS_PREFIX", "tts/").strip().lstrip("/")
    return dict(host=f"{account}.r2.cloudflarestorage.com", key_id=key_id, secret=secret, bucket=bucket, prefix=prefix)


def enabled():
    return _conf() is not None


def _sign(key, message):
    return hmac.new(key, message.encode(), hashlib.sha256).digest()


def _request(method, name, body=b"", content_type=None, now=None, prefix=None):
    """Monta e envia uma requisição S3 assinada (SigV4, região auto). Devolve a resposta do requests.
    prefix: outra pasta do mesmo bucket (o acervo dos cartões usa "cartoes/fundos/")."""
    conf = _conf()
    now = now or datetime.now(timezone.utc)
    stamp, day = now.strftime("%Y%m%dT%H%M%SZ"), now.strftime("%Y%m%d")
    folder = conf["prefix"] if prefix is None else prefix
    path = "/" + quote(f"{conf['bucket']}/{folder}{name}", safe="/-_.~")
    payload = hashlib.sha256(body).hexdigest()
    headers = {"host": conf["host"], "x-amz-content-sha256": payload, "x-amz-date": stamp}
    if content_type:
        headers["content-type"] = content_type
    signed = ";".join(sorted(headers))
    canonical = "\n".join([method, path, "", "".join(f"{k}:{headers[k]}\n" for k in sorted(headers)), signed, payload])
    scope = f"{day}/auto/s3/aws4_request"
    to_sign = "\n".join(["AWS4-HMAC-SHA256", stamp, scope, hashlib.sha256(canonical.encode()).hexdigest()])
    key = _sign(_sign(_sign(_sign(f"AWS4{conf['secret']}".encode(), day), "auto"), "s3"), "aws4_request")
    signature = hmac.new(key, to_sign.encode(), hashlib.sha256).hexdigest()
    headers["authorization"] = (f"AWS4-HMAC-SHA256 Credential={conf['key_id']}/{scope}, "
                                f"SignedHeaders={signed}, Signature={signature}")
    return requests.request(method, f"https://{conf['host']}{path}", headers=headers, data=body or None,
                            timeout=(3, 15))


def get(name):
    """Bytes do áudio guardado no bucket, ou None (sem R2, não existe ou o R2 falhou: aí a voz segue sem ele)."""
    if not enabled():
        return None
    try:
        response = _request("GET", name)
    except requests.RequestException as error:
        _warn("get", f"sem resposta ({type(error).__name__})")
        return None
    if response.status_code == 200 and response.content:
        return response.content
    if response.status_code != 404:
        _warn("get", f"HTTP {response.status_code}")
    return None


def put(name, data):
    """Guarda o áudio no bucket. True se gravou. Falha não interrompe a voz: o arquivo local continua valendo."""
    if not enabled() or not data:
        return False
    try:
        response = _request("PUT", name, body=data, content_type="audio/mpeg")
    except requests.RequestException as error:
        _warn("put", f"sem resposta ({type(error).__name__})")
        return False
    if response.status_code in (200, 201):
        return True
    _warn("put", f"HTTP {response.status_code}")
    return False


def put_later(name, data):
    """Envia em segundo plano, para a resposta ao usuário não esperar o upload."""
    if enabled() and data:
        threading.Thread(target=put, args=(name, data), daemon=True).start()


def _warn(kind, detail):
    # Um aviso por tipo e por processo: um R2 fora do ar não deve encher o log a cada áudio.
    if not _warned[kind]:
        _warned[kind] = True
        log.warning("Cópia dos áudios no R2 (%s) falhou: %s", kind, detail)
