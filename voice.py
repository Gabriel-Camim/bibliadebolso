"""Voz: texto em áudio MP3, com dois provedores e cache em disco.

Provedores
  elevenlabs  voz principal quando há ELEVENLABS_API_KEY. Soa mais natural em português.
  openai      reserva (e voz principal sem chave da ElevenLabs). ATENÇÃO: a OpenAI anunciou o
              desligamento de gpt-4o-mini-tts e tts-1-hd em 6/jan/2027; o substituto indicado
              (gpt-realtime-2.1-mini) não atende /v1/audio/speech. Por isso a ElevenLabs é o caminho.

Escolha em /ademir/ia > Voz. "auto" usa ElevenLabs se houver chave, senão OpenAI. Se o provedor
escolhido falhar, o outro é tentado antes de desistir. O áudio fica em instance/tts, nomeado por um
hash de provedor, modelo, voz, ajustes e texto; o mesmo texto nunca é cobrado duas vezes.
"""
import hashlib
import os
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import requests
from flask import current_app
from itsdangerous import BadSignature, URLSafeTimedSerializer

import telemetry

ROOT = Path(__file__).resolve().parent
OPENAI_VOICES = ("marin", "cedar", "coral", "sage", "nova", "shimmer", "alloy", "ash", "ballad", "echo", "fable", "onyx", "verse")
OPENAI_MODELS = ("gpt-4o-mini-tts", "tts-1-hd")
ELEVEN_MODELS = ("eleven_v4", "eleven_multilingual_v2", "eleven_v3", "eleven_flash_v2_5")
ELEVEN_FALLBACK_MODEL = "eleven_multilingual_v2"
DEFAULT_ELEVEN_VOICE = "JBFqnCBsd6RMkjVDRZzb"   # "George", voz padrão da ElevenLabs. Troque por uma voz em português em /ademir/ia.
PROVIDERS = ("auto", "elevenlabs", "openai")
OPENAI_STYLE = ("Fale em português do Brasil, com voz calorosa e tranquila, de quem lê a Bíblia para um amigo. "
                "Ritmo pausado e natural, com pequenas pausas entre as frases. Faça uma pausa curta entre a leitura do "
                "versículo e a explicação. Não soe como locutor de rádio nem como assistente virtual.")
SPEECH_SALT = "fala-v1"
MAX_CHARS = 3800

_voices_memo = {"at": 0.0, "rows": []}


# ───────────────────────── Texto falado ─────────────────────────

_FEMININE = ("Crônicas", "Coríntios", "Tessalonicenses")
_ORDINAL = {"1": ("Primeiro", "Primeira"), "2": ("Segundo", "Segunda"), "3": ("Terceiro", "Terceira")}
_BOOK_NUMBERED = re.compile(r"\b([123])\s*(Reis|Samuel|Crônicas|Macabeus|Coríntios|Tessalonicenses|Timóteo|Pedro|João)\b")
_REFERENCE = re.compile(r"\b(\d{1,3}):(\d{1,3})(?:\s*[-–]\s*(\d{1,3}))?\b")


def speakable(text):
    """Deixa a referência bíblica e a pontuação fáceis de ouvir.

    "1 Coríntios 13:4-7" vira "Primeira Coríntios, capítulo 13, versículos 4 a 7". Sem isso o motor de voz
    lê "13 dois-pontos 4 hífen 7" e o resultado soa mecânico.
    """
    text = _BOOK_NUMBERED.sub(
        lambda m: f"{_ORDINAL[m.group(1)][1 if m.group(2) in _FEMININE else 0]} {m.group(2)}", text)

    def reference(m):
        chapter, first, last = m.group(1), m.group(2), m.group(3)
        if last:
            return f"capítulo {chapter}, versículos {first} a {last}"
        return f"capítulo {chapter}, versículo {first}"

    text = _REFERENCE.sub(reference, text)
    text = re.sub(r"\s+[—–]\s+", ", ", text)           # travessão vira pausa
    text = re.sub(r"[\[\]{}]", "", text)               # marcas de nota de rodapé
    text = re.sub(r"[ \t]+", " ", text)
    return text.strip()


# ───────────────────────── Configuração ─────────────────────────

def openai_key():
    return current_app.config.get("OPENAI_API_KEY") or os.getenv("OPENAI_API_KEY")


def eleven_key():
    return current_app.config.get("ELEVENLABS_API_KEY") or os.getenv("ELEVENLABS_API_KEY")


def available():
    return bool(eleven_key() or openai_key())


def has_key(provider):
    return bool(eleven_key() if provider == "elevenlabs" else openai_key())


def primary():
    choice = telemetry.conf("tts_provider")
    if choice in ("elevenlabs", "openai") and has_key(choice):
        return choice
    return "elevenlabs" if eleven_key() else "openai"


def _audio_dir():
    base = Path(current_app.config.get("APP_DATA_DIR") or os.getenv("APP_DATA_DIR") or ROOT / "instance")
    path = base / "tts"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _eleven_settings():
    return dict(stability=float(telemetry.conf("eleven_stability")), style=float(telemetry.conf("eleven_style")),
                speed=float(telemetry.conf("eleven_speed")))


# ───────────────────────── Provedores ─────────────────────────

def _openai(text):
    model = telemetry.conf("tts_model")
    payload = {"model": model, "voice": telemetry.conf("tts_voice"), "input": text, "response_format": "mp3"}
    if model.startswith("gpt-4o"):          # tts-1-hd não aceita instruções
        payload["instructions"] = OPENAI_STYLE
    response = requests.post("https://api.openai.com/v1/audio/speech",
                             headers={"Authorization": f"Bearer {openai_key()}"}, json=payload, timeout=(5, 60))
    if response.status_code != 200 or not response.content:
        current_app.logger.warning("Voz OpenAI recusada (HTTP %s)", response.status_code)
        raise RuntimeError("tts_failed")
    return response.content, model


last_error = {"eleven": "", "voices": ""}


def _why(response):
    """Motivo curto devolvido pela ElevenLabs (ex.: 'quota_exceeded: ...'), sem dados sensíveis."""
    try:
        detail = response.json().get("detail")
        if isinstance(detail, dict):
            detail = f"{detail.get('status', '')}: {detail.get('message', '')}".strip(": ")
        elif isinstance(detail, list):
            detail = "; ".join(f"{'.'.join(str(x) for x in d.get('loc', []))} {d.get('msg', '')}" for d in detail[:3])
        text = str(detail or response.text)
    except (ValueError, AttributeError):
        text = getattr(response, "text", "") or ""
    return " ".join(text.split())[:240]


def _eleven_attempts():
    """Combinações tentadas em ordem: o modelo escolhido, o de reserva e, por fim, só os ajustes básicos de voz."""
    settings = _eleven_settings()
    full = {"stability": settings["stability"], "similarity_boost": 0.75, "style": settings["style"],
            "use_speaker_boost": True, "speed": settings["speed"]}
    basic = {"stability": settings["stability"], "similarity_boost": 0.75}
    chosen, fallback = telemetry.conf("eleven_model"), ELEVEN_FALLBACK_MODEL
    attempts = [(chosen, full)]
    if fallback != chosen:
        attempts.append((fallback, full))
    attempts.append((fallback, basic))
    return attempts


def _eleven(text):
    voice_id = (telemetry.conf("eleven_voice_id") or DEFAULT_ELEVEN_VOICE).strip()
    last_error["eleven"] = ""
    for model, voice_settings in _eleven_attempts():
        response = requests.post(
            f"https://api.elevenlabs.io/v1/text-to-speech/{voice_id}", params={"output_format": "mp3_44100_128"},
            headers={"xi-api-key": eleven_key(), "Accept": "audio/mpeg"},
            json={"text": text, "model_id": model, "voice_settings": voice_settings}, timeout=(5, 90))
        if response.status_code == 200 and response.content:
            return response.content, model
        reason = _why(response)
        last_error["eleven"] = f"HTTP {response.status_code} ({model}): {reason}"
        current_app.logger.warning("Voz ElevenLabs recusada (HTTP %s, modelo %s): %s", response.status_code, model, reason)
        if response.status_code not in (400, 404, 422):     # modelo ou ajuste não aceito: tenta a próxima combinação
            break
    raise RuntimeError("tts_failed")


# ───────────────────────── Voz em fluxo (começa a tocar antes de o áudio terminar) ─────────────────────────

# Dividir em fatias deixava uma pausa audível entre elas (cada arquivo MP3 traz um pedacinho de silêncio no fim).
# Por padrão, um único pedido em fluxo: o som começa nos primeiros bytes e sai contínuo até o fim.
SPLIT_STREAM = False
FIRST_CHUNK = 160      # a primeira fatia é curta para o primeiro som sair rápido
NEXT_CHUNK = 650


def _cache_path(name, text):
    if name == "elevenlabs":
        fingerprint = (f"elevenlabs|{telemetry.conf('eleven_model')}|"
                       f"{telemetry.conf('eleven_voice_id') or DEFAULT_ELEVEN_VOICE}|{_eleven_settings()}")
    else:
        fingerprint = f"openai|{telemetry.conf('tts_model')}|{telemetry.conf('tts_voice')}"
    return _audio_dir() / f"{hashlib.sha256(f'{fingerprint}|{text}'.encode()).hexdigest()[:40]}.mp3"


def split_for_stream(text):
    """Divide em frases: uma fatia inicial curta e depois fatias maiores. Cada uma termina em fim de frase."""
    sentences = re.split(r"(?<=[.!?…])\s+|\n+", text)
    chunks, current, limit = [], "", FIRST_CHUNK
    for sentence in (x.strip() for x in sentences):
        if not sentence:
            continue
        if current and len(current) + len(sentence) + 1 > limit:
            chunks.append(current)
            current, limit = "", NEXT_CHUNK
        current = f"{current} {sentence}".strip()
    if current:
        chunks.append(current)
    return chunks or [text]


def _open_stream(name, text, before="", after=""):
    """Abre a resposta HTTP do provedor em modo fluxo. RuntimeError se recusar."""
    if name == "elevenlabs":
        voice_id = (telemetry.conf("eleven_voice_id") or DEFAULT_ELEVEN_VOICE).strip()
        last_error["eleven"] = ""
        for model, voice_settings in _eleven_attempts():
            body = {"text": text, "model_id": model, "voice_settings": voice_settings}
            if before:
                body["previous_text"] = before[-300:]
            if after:
                body["next_text"] = after[:300]
            response = requests.post(f"https://api.elevenlabs.io/v1/text-to-speech/{voice_id}/stream",
                                     params={"output_format": "mp3_44100_128"},
                                     headers={"xi-api-key": eleven_key(), "Accept": "audio/mpeg"},
                                     json=body, timeout=(5, 60), stream=True)
            if response.status_code == 200:
                return response, model
            reason = _why(response)
            response.close()
            last_error["eleven"] = f"HTTP {response.status_code} ({model}): {reason}"
            current_app.logger.warning("Voz ElevenLabs (fluxo) recusada (HTTP %s, modelo %s): %s", response.status_code, model, reason)
            if response.status_code not in (400, 404, 422):
                break
        raise RuntimeError("tts_failed")
    model = telemetry.conf("tts_model")
    payload = {"model": model, "voice": telemetry.conf("tts_voice"), "input": text, "response_format": "mp3"}
    if model.startswith("gpt-4o"):
        payload["instructions"] = OPENAI_STYLE
    response = requests.post("https://api.openai.com/v1/audio/speech", headers={"Authorization": f"Bearer {openai_key()}"},
                             json=payload, timeout=(5, 60), stream=True)
    if response.status_code != 200:
        response.close()
        current_app.logger.warning("Voz OpenAI recusada (HTTP %s)", response.status_code)
        raise RuntimeError("tts_failed")
    return response, model


def stream(text, provider=None, cache_only=False):
    """Devolve (gerador de bytes MP3, info). info["done"] vira True ao final e traz cached/model.

    Se o áudio já está em disco, sai inteiro na hora. Senão, a primeira fatia da frase chega em fluxo enquanto
    as demais são sintetizadas em paralelo; no fim, o arquivo completo é guardado no cache.
    cache_only=True: só devolve áudio já guardado; sem ele, RuntimeError("not_cached") e nada é cobrado.
    """
    if not telemetry.conf("tts_enabled"):
        raise RuntimeError("disabled")
    text = speakable(text)[:MAX_CHARS]
    if not text:
        raise RuntimeError("empty")
    first = provider if provider in ("elevenlabs", "openai") and has_key(provider) else primary()
    if not has_key(first):
        raise RuntimeError("missing_key")
    order = [first] + [p for p in ("elevenlabs", "openai") if p != first and has_key(p)]
    info = {"cached": False, "model": "", "done": False, "chars": len(text), "spoken": text}
    for name in order:
        path = _cache_path(name, text)
        if path.exists():
            info.update(cached=True, model=telemetry.conf("eleven_model" if name == "elevenlabs" else "tts_model"))
            data = path.read_bytes()

            def whole():
                info["done"] = True
                yield data
            return whole(), info
    if cache_only:
        raise RuntimeError("not_cached")
    app = current_app._get_current_object()
    chunks = split_for_stream(text) if SPLIT_STREAM else [text]
    for name in order:
        path = _cache_path(name, text)
        try:
            opened, model = _open_stream(name, chunks[0], "", chunks[1] if len(chunks) > 1 else "")
        except (RuntimeError, requests.RequestException):
            continue
        info["model"] = model
        pool = ThreadPoolExecutor(max_workers=3)

        def fetch_rest(index):
            with app.app_context():
                response, _ = _open_stream(name, chunks[index], " ".join(chunks[:index]),
                                           chunks[index + 1] if index + 1 < len(chunks) else "")
                try:
                    return response.content
                finally:
                    response.close()
        futures = [pool.submit(fetch_rest, i) for i in range(1, len(chunks))]

        def generate(opened=opened, futures=futures, pool=pool, path=path):
            collected, ok = [], True
            try:
                for block in opened.iter_content(chunk_size=2048):
                    if block:
                        collected.append(block)
                        yield block
                for future in futures:
                    try:
                        block = future.result(timeout=70)
                    except Exception:
                        ok = False
                        break
                    collected.append(block)
                    yield block
            except (requests.RequestException, GeneratorExit):
                ok = False
                raise
            finally:
                opened.close()
                pool.shutdown(wait=False, cancel_futures=True)
                info["done"] = True
                if ok and collected:
                    try:
                        tmp = path.with_suffix(f".{threading.get_ident()}.part")
                        tmp.write_bytes(b"".join(collected))
                        tmp.replace(path)
                    except OSError:
                        pass
        return generate(), info
    raise RuntimeError("tts_failed")


def synthesize(text, provider=None, strict=False, cache_only=False):
    """Devolve (bytes MP3, veio_do_cache, modelo_usado). RuntimeError se faltar chave ou todos falharem.
    cache_only=True: só áudio já guardado; sem ele, RuntimeError("not_cached")."""
    if not telemetry.conf("tts_enabled"):
        raise RuntimeError("disabled")
    text = speakable(text)[:MAX_CHARS]
    if not text:
        raise RuntimeError("empty")
    first = provider if provider in ("elevenlabs", "openai") and has_key(provider) else primary()
    order = [first] + [p for p in ("elevenlabs", "openai") if p != first and has_key(p)]
    if not has_key(first):
        raise RuntimeError("missing_key")
    for name in order:
        if name == "elevenlabs":
            model = telemetry.conf("eleven_model")
            fingerprint = f"elevenlabs|{model}|{telemetry.conf('eleven_voice_id') or DEFAULT_ELEVEN_VOICE}|{_eleven_settings()}"
        else:
            model = telemetry.conf("tts_model")
            fingerprint = f"openai|{model}|{telemetry.conf('tts_voice')}"
        path = _audio_dir() / f"{hashlib.sha256(f'{fingerprint}|{text}'.encode()).hexdigest()[:40]}.mp3"
        if path.exists():
            return path.read_bytes(), True, model
        if cache_only:
            continue
        try:
            audio, used = _eleven(text) if name == "elevenlabs" else _openai(text)
        except (RuntimeError, requests.RequestException):
            if strict:          # no teste do painel, mostrar a falha em vez de trocar de provedor em silêncio
                raise RuntimeError("tts_failed")
            continue
        path.write_bytes(audio)
        return audio, False, used
    raise RuntimeError("not_cached" if cache_only else "tts_failed")


# ───────────────────────── Vozes da conta ElevenLabs ─────────────────────────

def eleven_voices():
    """Vozes disponíveis na conta (lista própria + premade). Memoriza por 10 minutos; vazio se não houver chave."""
    if not eleven_key():
        return []
    if time.monotonic() - _voices_memo["at"] < 600 and _voices_memo["rows"]:
        return _voices_memo["rows"]
    last_error["voices"] = ""
    rows = []
    try:
        # v2 é a rota atual; a antiga /v1/voices serve de reserva para chaves sem a permissão nova.
        for url, params in (("https://api.elevenlabs.io/v2/voices", {"page_size": 100}), ("https://api.elevenlabs.io/v1/voices", {})):
            response = requests.get(url, params=params, headers={"xi-api-key": eleven_key()}, timeout=(5, 15))
            if response.status_code == 200:
                for v in response.json().get("voices", []):
                    labels = v.get("labels") or {}
                    rows.append(dict(id=v["voice_id"], name=v.get("name", ""),
                                     note=", ".join(x for x in (labels.get("language"), labels.get("accent"), labels.get("gender"),
                                                                labels.get("descriptive")) if x)))
                rows.sort(key=lambda r: (not r["note"].lower().startswith(("pt", "portug")), r["name"].lower()))
                last_error["voices"] = ""
                break
            last_error["voices"] = f"HTTP {response.status_code}: {_why(response)}"
        _voices_memo.update(at=time.monotonic(), rows=rows)
        if not rows and last_error["voices"]:
            current_app.logger.warning("Lista de vozes ElevenLabs indisponível (%s)", last_error["voices"])
        return rows
    except (requests.RequestException, ValueError, KeyError):
        last_error["voices"] = "sem resposta da ElevenLabs"
        return []


# ───────────────────────── Texto assinado (botões "Ouvir" das páginas) ─────────────────────────

def _serializer():
    return URLSafeTimedSerializer(current_app.secret_key, salt=SPEECH_SALT)


def speech_token(text):
    """Assina um texto que o PRÓPRIO site renderizou. Só texto assinado vira áudio: ninguém usa o servidor como voz grátis."""
    return _serializer().dumps(text.strip()[:MAX_CHARS])


def read_speech_token(token):
    try:
        return _serializer().loads(token, max_age=3 * 24 * 3600)
    except BadSignature:
        return None


def install(app):
    app.jinja_env.globals["speak_token"] = speech_token
