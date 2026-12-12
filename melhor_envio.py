"""Melhor Envio: cotação de frete no checkout, compra e impressão de etiquetas, rastreio e webhook.

Documentação: https://docs.melhorenvio.com.br/ (rotas /api/v2/me/...). O token fica só no servidor.

Variáveis de ambiente (na Render):
  MELHOR_ENVIO_TOKEN           token do aplicativo (Área Dev do Melhor Envio). Sem ele a integração fica desligada.
  MELHOR_ENVIO_ENV             "sandbox" (padrão, para testar sem gastar) ou "production".
  MELHOR_ENVIO_CONTACT         e-mail técnico que o Melhor Envio exige no User-Agent (cai em SUPPORT_EMAIL).
  MELHOR_ENVIO_WEBHOOK_SECRET  segredo do aplicativo, para conferir a assinatura X-ME-Signature dos avisos.

As medidas da embalagem, os dados do remetente e o CEP de origem ficam em /ademir/loja/configuracao.
"""
import hashlib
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


def token():
    return _env("MELHOR_ENVIO_TOKEN")


def environment():
    return "production" if _env("MELHOR_ENVIO_ENV", "sandbox").lower() == "production" else "sandbox"


def configured():
    return bool(token())


def webhook_secret():
    return _env("MELHOR_ENVIO_WEBHOOK_SECRET")


def _user_agent():
    contact = _env("MELHOR_ENVIO_CONTACT") or _env("SUPPORT_EMAIL") or "contato@bibliadebolso.com"
    return f"bibliadebolso.com ({contact})"


def _request(method, path, payload=None, timeout=(4, 12)):
    if not configured():
        raise MelhorEnvioError("O token do Melhor Envio não está configurado.", auth=True)
    try:
        response = requests.request(
            method, BASES[environment()] + path, json=payload, timeout=timeout,
            headers={"Accept": "application/json", "Content-Type": "application/json",
                     "Authorization": "Bearer " + token(), "User-Agent": _user_agent()})
    except requests.RequestException:
        raise MelhorEnvioError("O Melhor Envio não respondeu agora.")
    try:
        data = response.json()
    except ValueError:
        data = {}
    if response.status_code in (401, 403):
        raise MelhorEnvioError("O Melhor Envio recusou o token (vencido ou sem permissão). Gere um novo na Área Dev.", auth=True, status=response.status_code)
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

def package(units, grams, settings):
    """Uma única caixa para o pedido: dimensões da caixa padrão (a altura cresce a cada 3 unidades) e peso somado."""
    def number(key, default):
        try:
            return max(1, int(float(settings.get(key) or default)))
        except ValueError:
            return default
    base_weight = number("me_weight_g", 120)
    total = grams if grams > 0 else base_weight * max(1, units)
    steps = max(1, math.ceil(max(1, units) / 3))
    return {"width": number("me_width_cm", 11), "height": number("me_height_cm", 3) * steps,
            "length": number("me_length_cm", 16), "weight": round(total / 1000, 3)}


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
            "options": {"receipt": False, "own_hand": False}}
    options = parse_quote(_request("POST", "/api/v2/me/shipment/calculate", body, timeout=(4, 9)), settings)
    with _lock:
        if len(_cache) > 400:
            _cache.clear()
        _cache[key] = (now, [dict(o) for o in options])
    return options


def parse_quote(data, settings):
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
    doc = _digits(document)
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


def buy_label(order, items, box, service, document, settings):
    """Cart → pagamento com o saldo da carteira → geração. Devolve o que guardar no pedido."""
    recipient = _party(order["name"], document, order["street"], order["street_no"], order["complement"], order["district"],
                       order["city"], order["uf"], order["cep"], order["phone"] or settings.get("me_from_phone"), order["email"])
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
    price = round(float(added.get("price") or 0) * 100)
    _request("POST", "/api/v2/me/shipment/checkout", {"orders": [label_id]})
    _request("POST", "/api/v2/me/shipment/generate", {"orders": [label_id]})
    return {"id": label_id, "price": price, "status": "generated"}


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


def valid_signature(body, header):
    secret = webhook_secret()
    if not secret or not header:
        return False
    expected = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, header.strip().lower().removeprefix("sha256="))


def clear_cache():
    with _lock:
        _cache.clear()
