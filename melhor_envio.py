"""Melhor Envio: cotação de frete no checkout, compra e impressão de etiquetas, rastreio e webhook.

Documentação: https://docs.melhorenvio.com.br/ (rotas /api/v2/me/...). O token fica só no servidor.

Variáveis de ambiente (na Render):
  MELHOR_ENVIO_CLIENT_ID       ID do aplicativo (Área Dev do Melhor Envio) para o login oficial (OAuth).
  MELHOR_ENVIO_CLIENT_SECRET   segredo do aplicativo. Com os dois, o botão "Conectar" do admin guarda o acesso e o renova sozinho
                               (o acesso dura 30 dias e a renovação 45, segundo a documentação).
  MELHOR_ENVIO_TOKEN           alternativa simples: um token fixo. Não é renovado: vencendo, é preciso gerar outro.
  MELHOR_ENVIO_ENV             "sandbox" (padrão, para testar sem gastar) ou "production".
  MELHOR_ENVIO_CONTACT         e-mail técnico que o Melhor Envio exige no User-Agent (cai em SUPPORT_EMAIL).
  MELHOR_ENVIO_WEBHOOK_SECRET  segredo do aplicativo, para conferir a assinatura X-ME-Signature dos avisos.

As medidas da embalagem, os dados do remetente e o CEP de origem ficam em /ademir/loja/configuracao.
"""
import base64
import hashlib
import json
import hmac
import math
import os
import re
import threading
import time

import requests
from flask import current_app

BASES = {"sandbox": "https://sandbox.melhorenvio.com.br", "production": "https://melhorenvio.com.br"}
QUOTE_TTL = 600
_cache = {}
_lock = threading.Lock()


class MelhorEnvioError(Exception):
    """Falha da API com um texto que o administrador pode ler. `auth` indica token recusado."""

    def __init__(self, message, auth=False, status=0):
        super().__init__(message)
        self.auth = auth
        self.status = status


def _env(name, default=""):
    return (current_app.config.get(name) or os.getenv(name) or default).strip()


def environment():
    return "production" if _env("MELHOR_ENVIO_ENV", "sandbox").lower() == "production" else "sandbox"


# ───────────────────────── Login oficial (OAuth) ─────────────────────────
# O acesso fica na tabela me_oauth e numa cópia na memória (a hospedagem roda um processo só). Só vale para o ambiente em que
# foi conectado: trocar sandbox por produção exige conectar de novo.

OAUTH_DDL = """
    CREATE TABLE IF NOT EXISTS me_oauth (
        id INTEGER PRIMARY KEY CHECK (id = 1),
        env TEXT NOT NULL, access_token TEXT NOT NULL, refresh_token TEXT NOT NULL DEFAULT '',
        expires_at INTEGER NOT NULL, scope TEXT NOT NULL DEFAULT '', updated_at INTEGER NOT NULL
    );
"""
SCOPES = ("cart-read cart-write shipping-calculate shipping-companies shipping-checkout shipping-generate shipping-print "
          "shipping-tracking orders-read ecommerce-shipping")
REFRESH_MARGIN = 600            # renova quando faltam menos de 10 minutos
_oauth = {"loaded": False, "row": None}


def init_oauth(db):
    db.executescript(OAUTH_DDL)
    _oauth.update(loaded=False, row=None)


def client_id():
    return _env("MELHOR_ENVIO_CLIENT_ID")


def client_secret():
    return _env("MELHOR_ENVIO_CLIENT_SECRET")


def oauth_ready():
    return bool(client_id() and client_secret())


def _stored():
    """A conexão salva para o ambiente atual (ou None)."""
    if not _oauth["loaded"]:
        from core import get_db
        row = get_db().execute("SELECT env, access_token, refresh_token, expires_at, scope, updated_at FROM me_oauth WHERE id=1").fetchone()
        _oauth["row"] = dict(row) if row else None
        _oauth["loaded"] = True
    row = _oauth["row"]
    return row if row and row["env"] == environment() else None


def _save(data, scope=""):
    from core import get_db
    now = int(time.time())
    expires = now + max(60, int(data.get("expires_in") or 2592000))
    row = {"env": environment(), "access_token": data["access_token"], "refresh_token": data.get("refresh_token", ""),
           "expires_at": expires, "scope": scope or (_oauth["row"] or {}).get("scope", ""), "updated_at": now}
    db = get_db()
    with db:
        db.execute("""INSERT INTO me_oauth(id,env,access_token,refresh_token,expires_at,scope,updated_at) VALUES(1,?,?,?,?,?,?)
                      ON CONFLICT(id) DO UPDATE SET env=excluded.env, access_token=excluded.access_token,
                      refresh_token=excluded.refresh_token, expires_at=excluded.expires_at, scope=excluded.scope,
                      updated_at=excluded.updated_at""",
                   (row["env"], row["access_token"], row["refresh_token"], row["expires_at"], row["scope"], now))
    _oauth.update(loaded=True, row=row)


def _token_call(payload):
    """Troca de código ou renovação. Devolve o JSON da resposta ou levanta MelhorEnvioError."""
    try:
        response = requests.post(BASES[environment()] + "/oauth/token", json=payload, timeout=(4, 12),
                                 headers={"Accept": "application/json", "User-Agent": _user_agent()})
    except requests.RequestException:
        raise MelhorEnvioError("O Melhor Envio não respondeu agora.")
    try:
        data = response.json()
    except ValueError:
        data = {}
    if response.status_code >= 400 or not data.get("access_token"):
        raise MelhorEnvioError("O Melhor Envio recusou a autorização. Conecte de novo pelo admin.", auth=True, status=response.status_code)
    return data


def authorize_url(redirect_uri, state):
    from urllib.parse import urlencode
    return BASES[environment()] + "/oauth/authorize?" + urlencode(
        {"client_id": client_id(), "redirect_uri": redirect_uri, "response_type": "code", "scope": SCOPES, "state": state})


def connect(code, redirect_uri):
    data = _token_call({"grant_type": "authorization_code", "client_id": client_id(), "client_secret": client_secret(),
                        "redirect_uri": redirect_uri, "code": code})
    _save(data, SCOPES)
    _cache.clear()


def disconnect():
    from core import get_db
    db = get_db()
    with db:
        db.execute("DELETE FROM me_oauth")
    _oauth.update(loaded=True, row=None)
    _cache.clear()


def refresh(stale=None):
    """Usa o token de renovação. Só uma renovação por vez: quem espera a vez vê que o acesso já mudou e reaproveita.
    `stale` é o acesso que acabou de falhar ou estar perto de vencer; se já não for o salvo, outra requisição renovou."""
    with _refresh_lock:
        row = _stored()
        if not row or not row["refresh_token"] or not oauth_ready():
            raise MelhorEnvioError("A conexão com o Melhor Envio venceu. Conecte de novo pelo admin.", auth=True)
        if stale and row["access_token"] != stale:
            return
        data = _token_call({"grant_type": "refresh_token", "client_id": client_id(), "client_secret": client_secret(),
                            "refresh_token": row["refresh_token"]})
        _save(data)


_refresh_lock = threading.Lock()


def connection():
    """Estado para o painel: de onde vem o acesso e até quando vale."""
    row = _stored()
    if row:
        return {"mode": "oauth", "expires_at": row["expires_at"], "scope": row["scope"], "can_refresh": bool(row["refresh_token"])}
    if _env("MELHOR_ENVIO_TOKEN"):
        return {"mode": "token"}
    return {"mode": "none"}


def token():
    row = _stored()
    if row:
        if row["expires_at"] - time.time() < REFRESH_MARGIN and row["refresh_token"] and oauth_ready():
            try:
                refresh(row["access_token"])
            except MelhorEnvioError:
                pass
            row = _stored() or row
        return row["access_token"]
    return _env("MELHOR_ENVIO_TOKEN")


def configured():
    return bool(_stored() or _env("MELHOR_ENVIO_TOKEN"))


def webhook_secret():
    return _env("MELHOR_ENVIO_WEBHOOK_SECRET")


def _user_agent():
    contact = _env("MELHOR_ENVIO_CONTACT") or _env("SUPPORT_EMAIL") or "contato@bibliadebolso.com"
    return f"bibliadebolso.com ({contact})"


def _request(method, path, payload=None, timeout=(4, 12), _retry=True):
    if not configured():
        raise MelhorEnvioError("O token do Melhor Envio não está configurado.", auth=True)
    sent = token()
    try:
        response = requests.request(
            method, BASES[environment()] + path, json=payload, timeout=timeout,
            headers={"Accept": "application/json", "Content-Type": "application/json",
                     "Authorization": "Bearer " + sent, "User-Agent": _user_agent()})
    except requests.RequestException:
        raise MelhorEnvioError("O Melhor Envio não respondeu agora.")
    try:
        data = response.json()
    except ValueError:
        data = {}
    if response.status_code == 401 and _stored() and _retry:
        try:
            refresh(sent)
        except MelhorEnvioError:
            pass
        else:
            return _request(method, path, payload, timeout, _retry=False)
    if response.status_code in (401, 403):
        raise MelhorEnvioError("O Melhor Envio recusou o acesso (vencido ou sem permissão). No admin da loja, toque em “Conectar ao Melhor Envio”.", auth=True, status=response.status_code)
    if response.status_code == 429:
        raise MelhorEnvioError("Muitas consultas ao Melhor Envio. Tente de novo em instantes.", status=429)
    if response.status_code >= 400:
        raise MelhorEnvioError(_why(data) or f"Erro {response.status_code} no Melhor Envio.", status=response.status_code)
    return data


def _why(data):
    """Junta as mensagens de validação (422) em uma frase curta."""
    if not isinstance(data, dict):
        return ""
    parts = []
    errors = data.get("errors") or data.get("error")
    if isinstance(errors, dict):
        for key, value in errors.items():
            parts.append(f"{key}: {', '.join(str(v) for v in value) if isinstance(value, list) else value}")
    elif isinstance(errors, str):
        parts.append(errors)
    message = data.get("message")
    text = "; ".join(parts) or (message if isinstance(message, str) else "")
    return text[:300]


# ───────────────────────── Embalagem e cotação ─────────────────────────

DEFAULT_SERVICES = "1,2,3,4,17,34"   # PAC, SEDEX, .Package, .Com, Mini Envios, Loggi Ponto


def _requested(settings):
    """Serviços pedidos na cotação: os permitidos no admin ou, se vazio, os principais. A resposta diz quais a conta atende."""
    chosen = ",".join(re.findall(r"\d+", (settings or {}).get("me_services") or ""))
    return chosen or DEFAULT_SERVICES


MIN_BOX = {"width": 11, "length": 16, "height": 2}


def package(units, grams, settings):
    """Uma única caixa para o pedido: dimensões da caixa padrão (a altura cresce a cada 3 unidades) e peso somado."""
    def number(key, default):
        """Aceita 11,5 e 11.5. Vazio, zero ou texto inválido usam o padrão; centésimos de centímetro não valem a pena."""
        try:
            value = float(str(settings.get(key) or default).replace(",", "."))
        except ValueError:
            return default
        return round(value, 1) if value >= 0.5 else default
    base_weight = int(number("me_weight_g", 120))
    total = grams if grams > 0 else base_weight * max(1, units)
    steps = max(1, math.ceil(max(1, units) / 3))
    # Os Correios recusam pacotes abaixo de 11 × 16 × 2 cm (largura × comprimento × altura): sem isso nenhum serviço responde.
    return {"width": max(MIN_BOX["width"], number("me_width_cm", 11)),
            "height": max(MIN_BOX["height"], round(number("me_height_cm", 3) * steps, 1)),
            "length": max(MIN_BOX["length"], number("me_length_cm", 16)), "weight": max(0.1, round(total / 1000, 3))}


def _digits(value):
    return re.sub(r"\D", "", value or "")


def quote(cep, box, declared_cents, settings):
    """Opções de envio para o CEP, da mais barata à mais cara. Guarda o resultado por 10 minutos."""
    cep = _digits(cep)
    origin = _digits(settings.get("me_origin_cep"))
    if len(cep) != 8:
        raise MelhorEnvioError("Informe um CEP com 8 números.")
    if len(origin) != 8:
        raise MelhorEnvioError("Falta o CEP de origem em Configuração da loja.")
    insured = round(declared_cents / 100, 2) if settings.get("me_insure") == "1" else 0
    key = (environment(), origin, cep, box["width"], box["height"], box["length"], box["weight"], insured,
           settings.get("me_services"), settings.get("me_extra_cents"))
    now = time.time()
    with _lock:
        hit = _cache.get(key)
        if hit and now - hit[0] < QUOTE_TTL:
            return [dict(o) for o in hit[1]]
    body = {"from": {"postal_code": origin}, "to": {"postal_code": cep},
            "products": [{"id": "pacote", "width": box["width"], "height": box["height"], "length": box["length"],
                          "weight": box["weight"], "insurance_value": insured, "quantity": 1}],
            "options": {"receipt": False, "own_hand": False}, "services": _requested(settings)}
    data = _request("POST", "/api/v2/me/shipment/calculate", body, timeout=(4, 9))
    options = parse_quote(data, settings)
    if options and refusals(data):
        current_app.logger.info("Melhor Envio: serviços recusados para %s: %s", cep, "; ".join(refusals(data)))
    if not options:
        current_app.logger.warning("Melhor Envio sem opções para %s (caixa %s): %s", cep, box, "; ".join(refusals(data)) or "resposta vazia: " + json.dumps(data, ensure_ascii=False)[:500])
    if options:     # resposta vazia não fica guardada: corrigir a configuração vale na hora
        with _lock:
            if len(_cache) > 400:
                _cache.clear()
            _cache[key] = (now, [dict(o) for o in options])
    return options


def refusals(data):
    """Por que cada serviço ficou de fora: ['Correios PAC: dimensões abaixo do mínimo', ...]."""
    out = []
    for item in _services(data):
        if isinstance(item, dict) and item.get("error"):
            company = ((item.get("company") or {}).get("name") or "").strip()
            out.append(f"{company} {item.get('name') or item.get('id')}".strip() + f": {str(item['error'])[:160]}")
    return out


def diagnose(cep, box, settings):
    """Cotação de teste sem cache, para o administrador ver o que cada serviço respondeu."""
    origin = _digits(settings.get("me_origin_cep"))
    body = {"from": {"postal_code": origin}, "to": {"postal_code": _digits(cep)},
            "products": [{"id": "pacote", "width": box["width"], "height": box["height"], "length": box["length"],
                          "weight": box["weight"], "insurance_value": 0, "quantity": 1}],
            "options": {"receipt": False, "own_hand": False}, "services": _requested(settings)}
    data = _request("POST", "/api/v2/me/shipment/calculate", body, timeout=(4, 9))
    raw = json.dumps(data, ensure_ascii=False)[:400] if data not in (None, "") else "(vazio)"
    return parse_quote(data, {}), refusals(data), (len(data) if isinstance(data, list) else 0), raw


def _services(data):
    """A lista de serviços, venha ela solta ou dentro de {"data": [...]}."""
    if isinstance(data, dict):
        for key in ("data", "services", "quotes"):
            if isinstance(data.get(key), list):
                return data[key]
        if data.get("id") is not None and ("price" in data or "custom_price" in data or "error" in data):
            return [data]          # com um único serviço disponível a API pode devolver o objeto solto, sem lista
        if all(isinstance(v, dict) for v in data.values()) and data:
            return list(data.values())   # ou um objeto indexado por número
    return data if isinstance(data, list) else []


def parse_quote(data, settings):
    data = _services(data)
    allowed = {int(x) for x in re.findall(r"\d+", settings.get("me_services") or "")}
    try:
        extra = int(float(settings.get("me_extra_cents") or 0))
    except ValueError:
        extra = 0
    options = []
    for item in data if isinstance(data, list) else []:
        if not isinstance(item, dict) or item.get("error") or item.get("id") is None:
            continue
        raw = item.get("custom_price") if item.get("custom_price") not in (None, "") else item.get("price")
        try:
            cents = round(float(raw) * 100)
            service = int(item["id"])
        except (TypeError, ValueError):
            continue
        if allowed and service not in allowed:
            continue
        window = item.get("custom_delivery_range") or item.get("delivery_range") or {}
        fallback = item.get("custom_delivery_time") or item.get("delivery_time") or 0
        try:
            low, high = int(window.get("min") or fallback), int(window.get("max") or fallback)
        except (TypeError, ValueError):
            low = high = 0
        company = ((item.get("company") or {}).get("name") or "").strip()
        name = (item.get("name") or "").strip()
        label = name if company and company.lower() in name.lower() else f"{company} {name}".strip()
        options.append({"service": service, "label": label or f"Serviço {service}", "company": company,
                        "price": max(0, cents) + extra, "min": low, "max": max(low, high)})
    options.sort(key=lambda o: (o["price"], o["max"]))
    return options


# ───────────────────────── Etiqueta ─────────────────────────

def _party(name, document, street, number, complement, district, city, uf, cep, phone, email, state_register=None):
    doc = re.sub(r"[^0-9A-Z]", "", (document or "").upper())     # o CNPJ alfanumérico (desde julho de 2026) tem letras
    party = {"name": name, "address": street, "number": number or "s/n", "complement": complement or "", "district": district,
             "city": city, "state_abbr": (uf or "").upper(), "country_id": "BR", "postal_code": _digits(cep),
             "phone": _digits(phone), "email": email}
    if len(doc) == 14:
        party["company_document"] = doc
    else:
        party["document"] = doc
    if state_register is not None:
        party["state_register"] = state_register
    return party


def sender(settings):
    return _party(settings.get("me_from_name"), settings.get("me_from_document"), settings.get("me_from_street"),
                  settings.get("me_from_number"), settings.get("me_from_complement"), settings.get("me_from_district"),
                  settings.get("me_from_city"), settings.get("me_from_uf"), settings.get("me_origin_cep"),
                  settings.get("me_from_phone"), settings.get("me_from_email"), settings.get("me_from_ie") or "ISENTO")


def missing_sender(settings):
    """Dados do remetente que ainda faltam (nomes em português, para mostrar ao administrador)."""
    need = {"me_origin_cep": "CEP de origem", "me_from_name": "nome do remetente", "me_from_document": "CPF ou CNPJ do remetente",
            "me_from_street": "rua", "me_from_number": "número", "me_from_district": "bairro", "me_from_city": "cidade",
            "me_from_uf": "estado", "me_from_phone": "telefone", "me_from_email": "e-mail do remetente"}
    return [label for key, label in need.items() if not (settings.get(key) or "").strip()]


def label_cart(order, items, box, service, document, settings):
    """Passo 1 da etiqueta: põe o envio no carrinho do Melhor Envio. Ainda não cobra nada. Devolve {"id", "price"}."""
    recipient = _party(order["name"], document, order["street"], order["street_no"], order["complement"], order["district"],
                       order["city"], order["uf"], order["cep"], order["phone"] or settings.get("me_from_phone"), order["email"])
    note = " | ".join(part for part in (order["reference"], order["buyer_notes"]) if part)[:200]
    if note:
        recipient["note"] = note
    declared = round(order["subtotal"] / 100, 2)
    body = {"service": int(service), "from": sender(settings), "to": recipient,
            "products": [{"name": line["name"][:60], "quantity": str(line["qty"]), "unitary_value": f"{line['unit'] / 100:.2f}"} for line in items],
            "volumes": [{"height": box["height"], "width": box["width"], "length": box["length"], "weight": box["weight"]}],
            "options": {"insurance_value": declared if settings.get("me_insure") == "1" else 0, "receipt": False, "own_hand": False,
                        "reverse": False, "non_commercial": True, "platform": "bibliadebolso.com",
                        "tags": [{"tag": f"Pedido {order['number']}", "url": None}]}}
    added = _request("POST", "/api/v2/me/cart", body)
    label_id = (added or {}).get("id")
    if not label_id:
        raise MelhorEnvioError("O Melhor Envio não devolveu o código da etiqueta.")
    return {"id": str(label_id), "price": round(float(added.get("price") or 0) * 100)}


def label_pay(label_id):
    """Passo 2: paga ESTA etiqueta com o saldo da carteira. Repetir com o mesmo código nunca cria uma etiqueta nova."""
    _request("POST", "/api/v2/me/shipment/checkout", {"orders": [label_id]})


def label_generate(label_id):
    """Passo 3: gera a etiqueta já paga (pode ser repetido sem nova cobrança)."""
    _request("POST", "/api/v2/me/shipment/generate", {"orders": [label_id]})


PAID_STATUSES = ("released", "generated", "posted", "delivered", "undelivered")


def label_paid(label_id):
    """True quando o Melhor Envio diz que a etiqueta já foi paga; None quando não deu para saber."""
    try:
        info = tracking([label_id]).get(label_id) or {}
    except MelhorEnvioError:
        return None
    status = str(info.get("status") or "").lower()
    return (status in PAID_STATUSES) if status else None


def buy_label(order, items, box, service, document, settings):
    """Os três passos de uma vez (carrinho → pagamento com o saldo da carteira → geração). O painel da loja usa os passos
    separados e grava cada um, para que uma falha no meio nunca faça comprar uma segunda etiqueta."""
    added = label_cart(order, items, box, service, document, settings)
    label_pay(added["id"])
    label_generate(added["id"])
    return {"id": added["id"], "price": added["price"], "status": "generated"}


def label_url(label_id):
    data = _request("POST", "/api/v2/me/shipment/print", {"mode": "public", "orders": [label_id]})
    url = (data or {}).get("url", "")
    if not url.startswith("https://"):
        raise MelhorEnvioError("O Melhor Envio não devolveu o link da etiqueta.")
    return url


def tracking(label_ids):
    """Estado e código de rastreio de cada etiqueta: {id: {status, tracking, ...}}."""
    data = _request("POST", "/api/v2/me/shipment/tracking", {"orders": list(label_ids)})
    return data if isinstance(data, dict) else {}


def tracking_link(code):
    return "https://melhorrastreio.com.br/rastreio/" + code if code else ""


def webhook_secrets():
    """Chaves aceitas na assinatura: a do aviso (se houver) e o segredo do aplicativo, que é o que o Melhor Envio usa."""
    return [s for s in (webhook_secret(), client_secret()) if s]


def valid_signature(body, header):
    """X-ME-Signature = HMAC-SHA256 do corpo com o segredo do aplicativo; aceita base64 (o que eles enviam) e hexadecimal."""
    header = (header or "").strip()
    if header[:7].lower() == "sha256=":
        header = header[7:]
    if not header:
        return False
    for secret in webhook_secrets():
        mac = hmac.new(secret.encode(), body, hashlib.sha256)
        if hmac.compare_digest(base64.b64encode(mac.digest()).decode(), header) or hmac.compare_digest(mac.hexdigest(), header.lower()):
            return True
    return False


def clear_cache():
    with _lock:
        _cache.clear()
