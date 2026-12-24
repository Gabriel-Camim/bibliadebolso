"""Posição no Google: o que a pessoa busca no Google e em que lugar o site aparece (API do Search Console).

Uma vez por semana (segunda, horário de Brasília) o relatório diário do dono ganha uma seção com os últimos 7 dias de
dados completos comparados com os 7 dias anteriores: cliques, impressões, posição média, as buscas que mais trouxeram
gente e a lista fixa de buscas que o dono acompanha (`WATCH`). Nada disso vai para os usuários do site.

Variáveis na Render (nada é gravado no banco)
  GSC_SERVICE_ACCOUNT_JSON  conteúdo da chave JSON da conta de serviço (o arquivo inteiro, ou ele em base64)
  GSC_SITE                  (opcional) propriedade do Search Console; padrão sc-domain:bibliadebolso.com

Como fala com o Google (conferido na documentação em 22/12/2026)
  Token: JWT assinado com RS256 pela chave da conta de serviço, trocado em https://oauth2.googleapis.com/token
         (grant_type urn:ietf:params:oauth:grant-type:jwt-bearer). O token vale ~1 h e fica em memória até quase vencer.
  Dados: POST https://www.googleapis.com/webmasters/v3/sites/{site}/searchAnalytics/query, escopo webmasters.readonly.
         As datas são do horário do Pacífico e os dados chegam com 2 a 3 dias de atraso; por isso a semana termina
         3 dias antes de hoje. Só dados finais (dataState padrão).

Três consultas por semana analisada, em paralelo e com tempo curto (o agendador corta em 90 s):
  1. por data (14 dias): totais das duas semanas. A posição média da semana é a média das posições diárias pesada
     pelas impressões, que é como o próprio Search Console calcula.
  2. por busca (7 dias): as buscas que mais trouxeram cliques.
  3. por busca e data (14 dias) só com as buscas acompanhadas (filtro includingRegex). Uma consulta própria, e não
     "as 1.000 primeiras e filtrar aqui", porque uma busca acompanhada com poucas impressões pode ficar fora do topo.
     Variações com e sem acento ("versiculo do dia") contam juntas.
Qualquer falha vira uma linha curta no relatório; nada aqui levanta exceção para quem chama.
"""
import base64
import json
import os
import re
import threading
import time
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from datetime import datetime, timedelta
from urllib.parse import quote
from zoneinfo import ZoneInfo

import requests

TOKEN_URL = "https://oauth2.googleapis.com/token"
QUERY_URL = "https://www.googleapis.com/webmasters/v3/sites/{site}/searchAnalytics/query"
SCOPE = "https://www.googleapis.com/auth/webmasters.readonly"
GRANT = "urn:ietf:params:oauth:grant-type:jwt-bearer"
DEFAULT_SITE = "sc-domain:bibliadebolso.com"
BRT = ZoneInfo("America/Sao_Paulo")
TIMEOUT = (3, 8)            # conectar, ler; cada pedido
BUDGET = 20                 # segundos para as três consultas juntas
LAG_DAYS = 3                # o Search Console fecha os dados com 2 a 3 dias de atraso
CACHE_OK = 6 * 3600
CACHE_FAIL = 600
WATCH = ("salmo 91", "salmo 23", "versículo do dia", "bíblia online", "versículos sobre ansiedade",
         "versículos para o ano novo")

_lock = threading.Lock()
_token = {}                 # {"who": (email, key_id), "value": str, "expires": float}
_cache = {}                 # {(site, end): (stored_at, ttl, result)}


class Failure(Exception):
    """Motivo curto, em português, que pode ir para o relatório (nunca leva a chave nem o token)."""


# ───────────────────────── Chave e token ─────────────────────────

def _env(key):
    return (os.environ.get(key) or "").strip()


def site():
    return _env("GSC_SITE") or DEFAULT_SITE


def configured():
    return bool(_env("GSC_SERVICE_ACCOUNT_JSON"))


def credentials():
    """A chave da conta de serviço: o JSON colado ou ele em base64 (comum ou para URL, com ou sem '=' no fim)."""
    raw = _env("GSC_SERVICE_ACCOUNT_JSON")
    if not raw:
        raise Failure("falta a chave")
    data = None
    if raw.startswith("{"):
        try:
            data = json.loads(raw)
        except ValueError:
            pass
    else:
        packed = re.sub(r"\s+", "", raw)
        try:
            data = json.loads(base64.b64decode(packed.replace("-", "+").replace("_", "/") + "=" * (-len(packed) % 4)))
        except (ValueError, UnicodeDecodeError):
            pass
    if not isinstance(data, dict) or not data.get("client_email") or "PRIVATE KEY" not in str(data.get("private_key", "")):
        raise Failure("chave JSON inválida")
    return data


def _b64url(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def signed_jwt(creds, now=None, scope=SCOPE):
    """JWT do fluxo de conta de serviço (RS256), conforme developers.google.com/identity/protocols/oauth2/service-account."""
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import padding
    issued = int(now if now is not None else time.time())
    header = {"alg": "RS256", "typ": "JWT"}
    if creds.get("private_key_id"):
        header["kid"] = creds["private_key_id"]
    claims = {"iss": creds["client_email"], "scope": scope, "aud": TOKEN_URL, "iat": issued, "exp": issued + 3600}
    signing_input = (_b64url(json.dumps(header, separators=(",", ":")).encode()) + "."
                     + _b64url(json.dumps(claims, separators=(",", ":")).encode()))
    try:
        key = serialization.load_pem_private_key(creds["private_key"].encode(), password=None)
        signature = key.sign(signing_input.encode(), padding.PKCS1v15(), hashes.SHA256())
    except (ValueError, TypeError) as error:
        raise Failure("chave privada inválida") from error
    return signing_input + "." + _b64url(signature)


def access_token():
    """Token de acesso, guardado em memória até 2 minutos antes de vencer."""
    creds = credentials()
    who = (creds["client_email"], creds.get("private_key_id", ""))
    with _lock:
        if _token.get("who") == who and _token.get("expires", 0) - 120 > time.time():
            return _token["value"]
    try:
        reply = requests.post(TOKEN_URL, data={"grant_type": GRANT, "assertion": signed_jwt(creds)},
                              timeout=TIMEOUT, allow_redirects=False)
    except requests.RequestException as error:
        raise Failure(f"sem resposta do Google ({type(error).__name__})") from error
    try:
        body = reply.json()
    except ValueError:
        body = {}
    if reply.status_code != 200 or not body.get("access_token"):
        detail = body.get("error", "") if isinstance(body, dict) else ""
        raise Failure(f"login recusado (HTTP {reply.status_code}{' ' + str(detail)[:40] if detail else ''})")
    with _lock:
        _token.update(who=who, value=body["access_token"], expires=time.time() + int(body.get("expires_in") or 3600))
    return body["access_token"]


def _query(token, body):
    url = QUERY_URL.format(site=quote(site(), safe=""))
    try:
        reply = requests.post(url, json=body, timeout=TIMEOUT, allow_redirects=False,
                              headers={"Authorization": "Bearer " + token})
    except requests.RequestException as error:
        raise Failure(f"sem resposta do Google ({type(error).__name__})") from error
    if reply.status_code != 200:
        if reply.status_code in (401, 403):
            with _lock:
                _token.clear()          # um token revogado não deve ficar no cache
        try:
            detail = ((reply.json() or {}).get("error") or {}).get("message", "")
        except (ValueError, AttributeError):
            detail = ""
        hint = " · a conta de serviço é usuária da propriedade?" if reply.status_code == 403 else ""
        raise Failure(f"HTTP {reply.status_code}{(' ' + detail[:60]) if detail else ''}{hint}")
    try:
        return reply.json().get("rows") or []
    except (ValueError, AttributeError) as error:
        raise Failure("resposta inesperada do Google") from error


# ───────────────── Conta de serviço como proprietária (verificação por DNS) ─────────────────
# Quando o Search Console não acha o e-mail da conta de serviço em "Adicionar usuário" (falha do Google com contas
# novas), a própria conta pode virar proprietária verificada do domínio pela API de verificação de sites:
#   1. POST siteVerification/v1/token (DNS_TXT) devolve o registro TXT que é desta conta;
#   2. o dono põe esse TXT no DNS (Cloudflare);
#   3. POST siteVerification/v1/webResource confere o TXT e torna a conta proprietária do domínio;
#   4. PUT webmasters/v3/sites/{site} põe a propriedade na lista da conta.
# Precisa da "Site Verification API" ativada no projeto do Google Cloud da conta. A chave nunca sai do servidor.

VERIFY_SCOPE = "https://www.googleapis.com/auth/siteverification"
MANAGE_SCOPE = "https://www.googleapis.com/auth/webmasters"
VERIFY_TOKEN_URL = "https://www.googleapis.com/siteVerification/v1/token"
VERIFY_RESOURCE_URL = "https://www.googleapis.com/siteVerification/v1/webResource"
SITE_URL = "https://www.googleapis.com/webmasters/v3/sites/{site}"


def domain():
    """O domínio da propriedade (sc-domain:bibliadebolso.com -> bibliadebolso.com)."""
    value = site()
    if value.startswith("sc-domain:"):
        return value.split(":", 1)[1]
    return re.sub(r"^https?://", "", value).split("/", 1)[0]


def _scoped_token(scope):
    """Token novo para um escopo só desta operação (não usa nem mexe no token guardado do relatório)."""
    creds = credentials()
    try:
        reply = requests.post(TOKEN_URL, data={"grant_type": GRANT, "assertion": signed_jwt(creds, scope=scope)},
                              timeout=TIMEOUT, allow_redirects=False)
    except requests.RequestException as error:
        raise Failure(f"sem resposta do Google ({type(error).__name__})") from error
    try:
        body = reply.json()
    except ValueError:
        body = {}
    if reply.status_code != 200 or not body.get("access_token"):
        detail = body.get("error", "") if isinstance(body, dict) else ""
        raise Failure(f"login recusado (HTTP {reply.status_code}{' ' + str(detail)[:40] if detail else ''})")
    return body["access_token"]


def _google(method, url, token, body=None):
    try:
        reply = requests.request(method, url, json=body, timeout=TIMEOUT, allow_redirects=False,
                                 headers={"Authorization": "Bearer " + token})
    except requests.RequestException as error:
        raise Failure(f"sem resposta do Google ({type(error).__name__})") from error
    try:
        data = reply.json() if reply.content else {}
    except ValueError:
        data = {}
    if reply.status_code not in (200, 204):
        detail = ((data or {}).get("error") or {}).get("message", "") if isinstance(data, dict) else ""
        raise Failure(f"HTTP {reply.status_code}{(' ' + str(detail)[:120]) if detail else ''}")
    return data if isinstance(data, dict) else {}


def service_email():
    return credentials()["client_email"]


def owner_txt():
    """O registro TXT que torna a conta de serviço proprietária do domínio (não é segredo: fica público no DNS)."""
    token = _scoped_token(VERIFY_SCOPE)
    data = _google("POST", VERIFY_TOKEN_URL, token, {"site": {"type": "INET_DOMAIN", "identifier": domain()},
                                                      "verificationMethod": "DNS_TXT"})
    value = str(data.get("token") or "")
    if not value.startswith("google-site-verification="):
        raise Failure("o Google não devolveu o registro TXT")
    return value


def verify_owner():
    """Confere o TXT no DNS e torna a conta proprietária. Devolve o e-mail da conta. Levanta Failure se o Google recusar."""
    token = _scoped_token(VERIFY_SCOPE)
    _google("POST", VERIFY_RESOURCE_URL + "?verificationMethod=DNS_TXT", token,
            {"site": {"type": "INET_DOMAIN", "identifier": domain()}})
    manage = _scoped_token(MANAGE_SCOPE)
    _google("PUT", SITE_URL.format(site=quote(site(), safe="")), manage)
    reset()
    return service_email()


# ───────────────────────── Datas e contas ─────────────────────────

def weeks(now=None):
    """((início, fim) da semana atual, (início, fim) da anterior), em datas ISO. Termina LAG_DAYS antes de hoje."""
    today = (now or datetime.now(BRT)).astimezone(BRT).date()
    end = today - timedelta(days=LAG_DAYS)
    start = end - timedelta(days=6)
    prev_end = start - timedelta(days=1)
    return (start.isoformat(), end.isoformat()), ((prev_end - timedelta(days=6)).isoformat(), prev_end.isoformat())


def normalize(text):
    plain = unicodedata.normalize("NFKD", str(text).lower())
    return re.sub(r"\s+", " ", "".join(c for c in plain if not unicodedata.combining(c))).strip()


_ACCENTS = {"a": "aáàâã", "e": "eéê", "i": "ií", "o": "oóôõ", "u": "uúü", "c": "cç"}


def watch_regex(terms=WATCH):
    """RE2 que aceita cada busca acompanhada com ou sem acento, inteira (não 'salmo 91 explicação')."""
    def one(term):
        out = []
        for ch in normalize(term):
            group = _ACCENTS.get(ch)
            out.append(f"[{group}]" if group else (r"\s+" if ch == " " else re.escape(ch)))
        return "".join(out)
    return "(?i)^\\s*(" + "|".join(one(t) for t in terms) + ")\\s*$"


def _empty():
    return dict(clicks=0.0, impressions=0.0, weighted=0.0)


def _add(acc, row):
    impressions = float(row.get("impressions") or 0)
    acc["clicks"] += float(row.get("clicks") or 0)
    acc["impressions"] += impressions
    acc["weighted"] += float(row.get("position") or 0) * impressions


def _close(acc):
    if not acc["impressions"]:
        return None
    return dict(clicks=int(round(acc["clicks"])), impressions=int(round(acc["impressions"])),
                position=acc["weighted"] / acc["impressions"])


def _week_of(day, cur, prev):
    if cur[0] <= day <= cur[1]:
        return "cur"
    if prev[0] <= day <= prev[1]:
        return "prev"
    return None


def fetch(now=None):
    """Lê o Search Console. Devolve dict com ok=True e os números, ou levanta Failure."""
    cur, prev = weeks(now)
    token = access_token()
    bodies = dict(
        totals=dict(startDate=prev[0], endDate=cur[1], dimensions=["date"], rowLimit=40),
        top=dict(startDate=cur[0], endDate=cur[1], dimensions=["query"], rowLimit=50),
        watch=dict(startDate=prev[0], endDate=cur[1], dimensions=["query", "date"], rowLimit=1000,
                   dimensionFilterGroups=[{"groupType": "and", "filters": [
                       {"dimension": "query", "operator": "includingRegex", "expression": watch_regex()}]}]))
    pool = ThreadPoolExecutor(max_workers=3)
    try:
        futures = {name: pool.submit(_query, token, body) for name, body in bodies.items()}
        deadline = time.monotonic() + BUDGET
        rows = {}
        for name, future in futures.items():
            try:
                rows[name] = future.result(timeout=max(0.1, deadline - time.monotonic()))
            except FutureTimeout as error:
                raise Failure("o Google demorou demais") from error
    finally:
        pool.shutdown(wait=False, cancel_futures=True)

    totals = dict(cur=_empty(), prev=_empty())
    for row in rows["totals"]:
        week = _week_of((row.get("keys") or [""])[0], cur, prev)
        if week:
            _add(totals[week], row)
    top = [dict(query=(r.get("keys") or [""])[0], clicks=int(round(r.get("clicks") or 0)),
                impressions=int(round(r.get("impressions") or 0)), position=float(r.get("position") or 0))
           for r in rows["top"]]
    top.sort(key=lambda r: (-r["clicks"], -r["impressions"]))
    wanted = {normalize(t): t for t in WATCH}
    watch = {t: dict(cur=_empty(), prev=_empty()) for t in WATCH}
    for row in rows["watch"]:
        keys = row.get("keys") or ["", ""]
        term = wanted.get(normalize(keys[0]))
        week = _week_of(keys[1] if len(keys) > 1 else "", cur, prev)
        if term and week:
            _add(watch[term][week], row)
    return dict(ok=True, site=site(), start=cur[0], end=cur[1], prev_start=prev[0], prev_end=prev[1],
                cur=_close(totals["cur"]), prev=_close(totals["prev"]), top=top[:3],
                watch=[dict(term=t, cur=_close(w["cur"]), prev=_close(w["prev"])) for t, w in watch.items()])


def summary(now=None):
    """Mesmo que fetch(), mas nunca levanta e guarda o resultado (6 h; falha, 10 min). Sem chave: missing=True."""
    if not configured():
        return dict(ok=False, missing=True, reason="falta ligar o Search Console")
    key = (site(), weeks(now)[0][1])
    with _lock:
        hit = _cache.get(key)
        if hit and time.time() - hit[0] < hit[1]:
            return hit[2]
    try:
        result = fetch(now)
        ttl = CACHE_OK
    except Failure as error:
        result, ttl = dict(ok=False, missing=False, reason=str(error)), CACHE_FAIL
    except Exception as error:      # nunca derrubar o relatório nem a página do painel
        result, ttl = dict(ok=False, missing=False, reason=f"erro inesperado ({type(error).__name__})"), CACHE_FAIL
    with _lock:
        _cache[key] = (time.time(), ttl, result)
    return result


def reset():
    """Esquece token e resultados (testes e troca de chave)."""
    with _lock:
        _token.clear()
        _cache.clear()


# ───────────────────────── Texto do relatório ─────────────────────────

def _int(n):
    return f"{int(n):,}".replace(",", ".")


def _dec(x):
    return f"{x:.1f}".replace(".", ",")


def _delta_int(now_value, before):
    diff = now_value - before
    return "=" if diff == 0 else ("↑" if diff > 0 else "↓") + _int(abs(diff))


def _delta_pos(now_pos, before_pos):
    """Posição menor é melhor: ↑ quer dizer que o site subiu no Google."""
    diff = round(before_pos, 1) - round(now_pos, 1)
    return "=" if abs(diff) < 0.05 else ("↑" if diff > 0 else "↓") + _dec(abs(diff))


def _day(iso):
    return f"{iso[8:10]}/{iso[5:7]}"


def format_lines(data):
    """Linhas curtas para WhatsApp. ↑ = melhorou (mais cliques, mais impressões, posição mais alta)."""
    if not data.get("ok"):
        if data.get("missing"):
            return ["📈 Posição no Google: falta ligar o Search Console"]
        return [f"📈 Posição no Google: não consegui ler o Search Console ({data.get('reason', 'erro')})"[:160]]
    cur, prev = data["cur"], data["prev"]
    lines = [f"📈 Posição no Google {_day(data['start'])}–{_day(data['end'])} (↑ melhorou vs 7 dias antes)"]
    if cur:
        if prev:
            lines.append(f"Cliques {_int(cur['clicks'])} {_delta_int(cur['clicks'], prev['clicks'])} · "
                         f"impr. {_int(cur['impressions'])} {_delta_int(cur['impressions'], prev['impressions'])} · "
                         f"pos. {_dec(cur['position'])} {_delta_pos(cur['position'], prev['position'])}")
        else:
            lines.append(f"Cliques {_int(cur['clicks'])} · impr. {_int(cur['impressions'])} · pos. {_dec(cur['position'])}")
    else:
        lines.append("Sem aparições no Google nesta semana")
    if data["top"]:
        lines.append("Top: " + ", ".join(f"{r['query'][:28]} ({_int(r['clicks'])})" for r in data["top"]))
    for item in data["watch"]:
        now_w, before = item["cur"], item["prev"]
        if not now_w:
            lines.append(f"{item['term']}: sem aparições" + (f" (antes {_dec(before['position'])})" if before else ""))
            continue
        if before:
            lines.append(f"{item['term']}: {_dec(now_w['position'])} {_delta_pos(now_w['position'], before['position'])}"
                         f" · {_int(now_w['clicks'])} cl. {_delta_int(now_w['clicks'], before['clicks'])}")
        else:
            lines.append(f"{item['term']}: {_dec(now_w['position'])} novo · {_int(now_w['clicks'])} cl.")
    return lines


def search_console_lines(now=None):
    """Seção do relatório diário: só às segundas (Brasília); nos outros dias, lista vazia. Nunca levanta."""
    try:
        now = (now or datetime.now(BRT)).astimezone(BRT)
        if now.weekday() != 0:
            return []
        return format_lines(summary(now))
    except Exception:
        return ["📈 Posição no Google: não consegui ler o Search Console (erro inesperado)"]
