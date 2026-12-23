"""Loja da Bíblia NFC: catálogo, carrinho, frete próprio, pagamento e pedidos.

Princípios
- O servidor sempre recalcula preços, descontos e frete. O navegador só envia
  produto, quantidade, estado e dados de entrega.
- Pagamento só por Stripe Checkout (cartão e PIX, conforme o painel da Stripe).
  Pedidos antigos de PIX manual (awaiting_pix) continuam aparecendo e podem ser
  confirmados no painel, mas o checkout não cria mais esse tipo.
- O envio é do próprio dono: tabela de frete por estado, retirada opcional e código
  de rastreio informado no painel.
- Cada unidade paga gera um código NFC. Gravado na tag, ele abre /n/<código>, que
  leva ao Versículo do dia e dá pontos na Jornada de quem toca o chaveiro.
- Gatilhos de compra só usam fatos reais: estoque, faixa de frete grátis, desconto
  por quantidade, prazo de entrega e avaliações de compradores verificados.

Os dados desta loja ficam em tabelas próprias (shop_*). Nada aqui altera as
assinaturas existentes. A confirmação de pagamento chega por billing.py
(webhook assinado), que chama on_session().
"""
import base64
import csv
import io
import json
import os
import re
import hmac
import secrets
import time
import unicodedata
from datetime import datetime, timedelta, timezone

import requests
from flask import (Blueprint, after_this_request, Response, abort, current_app, flash, g, jsonify, redirect,
                   render_template, request, session, url_for)

from accounts import admin_required, current_user, login_required
from core import client_ip, get_db, query_many, require_cron_token

bp = Blueprint("shop", __name__)
BRASILIA = timezone(timedelta(hours=-3))
CODE_ALPHABET = "23456789ABCDEFGHJKMNPQRSTUVWXYZ"
STATUS_LABEL = {
    "pending": "Aguardando pagamento", "awaiting_pix": "Aguardando PIX", "paid": "Pago",
    "preparing": "Em preparação", "shipped": "Enviado", "delivered": "Entregue",
    "cancelled": "Cancelado", "refunded": "Reembolsado",
}
OPEN_STATUSES = ("pending", "awaiting_pix")
UFS = ("AC AL AP AM BA CE DF ES GO MA MT MS MG PA PB PR PE PI RJ RN RS RO RR SC SP SE TO").split()
REGIONS = {
    "Sudeste": "SP RJ MG ES", "Sul": "PR SC RS", "Centro-Oeste": "DF GO MT MS",
    "Nordeste": "BA SE AL PE PB RN CE PI MA", "Norte": "AM PA AC RO RR AP TO",
}
DEFAULT_SHIPPING = {  # UF: (centavos, dias mínimos, dias máximos)
    **{uf: (1490, 3, 6) for uf in REGIONS["Sudeste"].split()},
    **{uf: (1790, 4, 8) for uf in REGIONS["Sul"].split()},
    **{uf: (1990, 5, 9) for uf in REGIONS["Centro-Oeste"].split()},
    **{uf: (2290, 6, 11) for uf in REGIONS["Nordeste"].split()},
    **{uf: (2690, 8, 14) for uf in REGIONS["Norte"].split()},
}
DEFAULT_SETTINGS = {
    "free_shipping_cents": "9900",     # frete grátis a partir deste subtotal (já com descontos)
    "bundle2_pct": "10",               # 2 unidades
    "bundle3_pct": "15",               # 3 ou mais
    "manual_pix_pct": "5",             # desconto extra no PIX manual (0 desliga)
    "pix_key": "",
    "pix_instructions": "Faça o PIX e envie o comprovante respondendo ao e-mail de confirmação ou pelo WhatsApp.",
    "handling_days": "2",              # dias úteis para postar depois do pagamento
    "low_stock": "12",                 # mostra “restam N” quando o estoque cai a este valor
    "social_proof_min": "10",          # só exibe “N enviadas” a partir deste total real
    "pickup_enabled": "0", "pickup_text": "Retirada em mãos combinada pelo WhatsApp.",
    "whatsapp": "", "contact_email": "", "abandon_coupon": "",
    # Quem vende (Decreto 7.962/2013 pede nome, CPF ou CNPJ e endereço na loja online). O documento fica só no painel,
    # nunca no código: o repositório é público.
    "seller_name": "", "seller_email": "lobbyprint3d@gmail.com", "seller_doc": "", "seller_address": "", "warranty_days": "30",
    "affiliate_shop_pct": "10",        # comissão do afiliado sobre o valor dos produtos
    # Melhor Envio (cotação real e etiquetas). O token fica na variável MELHOR_ENVIO_TOKEN, nunca aqui.
    "me_enabled": "0", "me_insure": "1", "me_services": "", "me_extra_cents": "0",
    "me_origin_cep": "", "me_width_cm": "11", "me_height_cm": "3", "me_length_cm": "16", "me_weight_g": "120",
    "me_from_name": "", "me_from_document": "", "me_from_ie": "", "me_from_phone": "", "me_from_email": "",
    "me_from_street": "", "me_from_number": "", "me_from_complement": "", "me_from_district": "",
    "me_from_city": "", "me_from_uf": "",
}
ME_KEYS = [k for k in DEFAULT_SETTINGS if k.startswith("me_")]
SEED_PRODUCT = {
    "slug": "biblia-nfc", "name": "Bíblia NFC · Chaveiro",
    "tagline": "A Palavra no seu chaveiro. Encoste o celular e abra o versículo do dia.",
    "description": ("Uma Bíblia em miniatura impressa em 3D, com capa preta, páginas brancas e detalhes dourados. "
                    "Dentro dela há uma tag NFC de 25 mm: ao encostar o celular, o site abre o Versículo do dia "
                    "e registra a sua sequência na Jornada. Tamanho aproximado de 42 × 52 mm, com 10 mm de espessura. "
                    "Acompanha argola para chaves."),
    "price_cents": 4990, "compare_cents": 0, "stock": 25, "sort": 1,
}
SPECS = [("Tamanho", "42 × 52 mm, 10 mm de espessura"), ("Cores", "Preto, branco e dourado"),
         ("Tag NFC", "25 mm, embutida no miolo"), ("Funciona com", "iPhone XS ou mais novo e Android com NFC"),
         ("Envio", "Postagem própria, com código de rastreio")]
LEGAL_WARRANTY_DAYS = 90   # art. 26, II, do CDC: produto durável


def faq(product=None):
    """Perguntas frequentes com os números do painel (prazo de postagem, garantia) e a regra de frete do produto."""
    handling, warranty, free_at = setting_int("handling_days"), setting_int("warranty_days"), setting_int("free_shipping_cents")
    post = f"em até {handling} dia{'s' if handling != 1 else ''} út{'eis' if handling != 1 else 'il'}" if handling else "no mesmo dia útil"
    how = "pelo seu CEP" if me_active() else "conforme o seu estado"
    mode = product["ship_mode"] if product is not None else "tabela"
    if mode == "gratis":
        free = " O frete deste produto é grátis."
    elif mode == "fixo":   # o valor fixo por item continua valendo acima da faixa de frete grátis (price_cart)
        free = f" Este produto tem frete fixo de {_money(product['ship_flat_cents'])} por unidade, mesmo em pedidos grandes."
    else:
        free = f" Acima de {_money(free_at)} em produtos, o frete é grátis." if free_at else ""
    shop_warranty = (f" Além disso, a loja dá {warranty} dias de garantia contra defeito de fabricação, somados à garantia legal."
                     if warranty else "")
    return [
        ("Como funciona o NFC?", "Basta aproximar a parte de trás do celular do chaveiro. O navegador abre o Versículo do dia no bibliadebolso.com. Não precisa instalar aplicativo."),
        ("Funciona no meu celular?", "Funciona em iPhones a partir do XS e na maioria dos Androids com NFC ligado. Capas muito grossas ou metálicas podem atrapalhar a leitura."),
        ("Posso devolver?", "Sim. Por lei, em compras online você tem 7 dias após o recebimento para desistir, e o frete de volta fica por nossa conta. "
                            f"Se a peça tiver defeito de fabricação, a garantia legal é de {LEGAL_WARRANTY_DAYS} dias.{shop_warranty} "
                            "O contato e o passo a passo estão em Trocas e garantia, no rodapé."),
        ("Quanto tempo leva para chegar?", f"Postamos {post} depois da confirmação do pagamento. O prazo da transportadora, em dias úteis, aparece no carrinho, calculado {how}.{free}"),
        ("Como acompanho o meu pedido?", "Pelo link do e-mail de confirmação ou em Acompanhar pedido, no rodapé, com o número do pedido e o e-mail da compra."),
        ("O que acontece se eu não tiver NFC?", "O chaveiro continua sendo uma Bíblia de bolso. Dá para abrir o site normalmente, digitando bibliadebolso.com no navegador."),
    ]


# ───────────────────────── Banco ─────────────────────────

def _add_columns(db, table, columns):
    have = {row[1] for row in db.execute(f"PRAGMA table_info({table})")}
    for name, ddl in columns.items():
        if name not in have:
            db.execute(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}")


PRODUCT_COLUMNS = {
    "kind": "TEXT NOT NULL DEFAULT 'varejo'",          # varejo (unidade) ou lote (pacote com várias unidades)
    "sku": "TEXT NOT NULL DEFAULT ''",
    "pack_qty": "INTEGER NOT NULL DEFAULT 1",          # unidades físicas dentro de cada item vendido
    "base_slug": "TEXT NOT NULL DEFAULT ''",           # de qual produto sai o estoque (vazio = estoque próprio)
    "min_qty": "INTEGER NOT NULL DEFAULT 1", "max_qty": "INTEGER NOT NULL DEFAULT 10",
    "tiers": "TEXT NOT NULL DEFAULT '[]'",             # [[quantidade mínima, preço unitário em centavos], ...]
    "cost_cents": "INTEGER NOT NULL DEFAULT 0",        # custo de produção por item vendido, para a margem
    "weight_g": "INTEGER NOT NULL DEFAULT 0",
    "ship_mode": "TEXT NOT NULL DEFAULT 'tabela'",     # tabela (por estado), fixo (valor por item) ou gratis
    "ship_flat_cents": "INTEGER NOT NULL DEFAULT 0",
    "lead_days": "INTEGER NOT NULL DEFAULT 0",         # dias extras de produção (lotes grandes)
}
ORDER_COLUMNS = {
    "channel": "TEXT NOT NULL DEFAULT 'varejo'", "company": "TEXT NOT NULL DEFAULT ''", "document": "TEXT NOT NULL DEFAULT ''",
    "invoice_number": "TEXT NOT NULL DEFAULT ''", "invoice_key": "TEXT NOT NULL DEFAULT ''", "invoice_url": "TEXT NOT NULL DEFAULT ''",
    "invoice_date": "TEXT NOT NULL DEFAULT ''", "cost_cents": "INTEGER NOT NULL DEFAULT 0",
    "mail_tracking_at": "INTEGER NOT NULL DEFAULT 0", "preparing_at": "INTEGER", "internal_note": "TEXT NOT NULL DEFAULT ''",
    "me_service": "INTEGER NOT NULL DEFAULT 0", "me_label_id": "TEXT NOT NULL DEFAULT ''",
    "me_status": "TEXT NOT NULL DEFAULT ''", "me_cost_cents": "INTEGER NOT NULL DEFAULT 0",
    "reference": "TEXT NOT NULL DEFAULT ''", "buyer_notes": "TEXT NOT NULL DEFAULT ''",   # ponto de referência e observações do cliente
    "expired_at": "INTEGER",   # a sessão da Stripe expirou sem pagamento (diferente de um cancelamento feito no painel)
    "refunds_seen": "TEXT NOT NULL DEFAULT ''",   # ids dos reembolsos parciais já avisados, separados por espaço
    "reserved_at": "INTEGER",  # quando o "Pagar agora" renovou a reserva de estoque e cupom (vazio = vale a data do pedido)
    # Prazo escolhido no checkout, em dias úteis: preparo (postagem + produção) e trânsito da opção de frete.
    # 0/0/0 em pedidos antigos: a previsão cai na tabela por estado.
    "eta_prep": "INTEGER NOT NULL DEFAULT 0", "eta_min": "INTEGER NOT NULL DEFAULT 0", "eta_max": "INTEGER NOT NULL DEFAULT 0",
}


def init_shop(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS shop_products (
            id INTEGER PRIMARY KEY AUTOINCREMENT, slug TEXT NOT NULL UNIQUE, name TEXT NOT NULL,
            tagline TEXT NOT NULL DEFAULT '', description TEXT NOT NULL DEFAULT '',
            price_cents INTEGER NOT NULL CHECK(price_cents>=0), compare_cents INTEGER NOT NULL DEFAULT 0,
            stock INTEGER NOT NULL DEFAULT 0, active INTEGER NOT NULL DEFAULT 1,
            images TEXT NOT NULL DEFAULT '[]', nfc INTEGER NOT NULL DEFAULT 1, sort INTEGER NOT NULL DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS shop_settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS shop_shipping (
            uf TEXT PRIMARY KEY, price_cents INTEGER NOT NULL, days_min INTEGER NOT NULL, days_max INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS shop_media (
            id INTEGER PRIMARY KEY AUTOINCREMENT, mime TEXT NOT NULL, data TEXT NOT NULL, created INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS shop_orders (
            id TEXT PRIMARY KEY, number INTEGER NOT NULL UNIQUE, user_id INTEGER, email TEXT NOT NULL,
            name TEXT NOT NULL, phone TEXT NOT NULL DEFAULT '', cep TEXT NOT NULL DEFAULT '',
            street TEXT NOT NULL DEFAULT '', street_no TEXT NOT NULL DEFAULT '', complement TEXT NOT NULL DEFAULT '',
            district TEXT NOT NULL DEFAULT '', city TEXT NOT NULL DEFAULT '', uf TEXT NOT NULL DEFAULT '',
            delivery TEXT NOT NULL DEFAULT 'envio', method TEXT NOT NULL DEFAULT 'stripe',
            items TEXT NOT NULL, subtotal INTEGER NOT NULL, discount INTEGER NOT NULL DEFAULT 0,
            pix_discount INTEGER NOT NULL DEFAULT 0, shipping INTEGER NOT NULL DEFAULT 0, total INTEGER NOT NULL,
            coupon TEXT NOT NULL DEFAULT '', affiliate_id INTEGER, gift_message TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'pending', session_id TEXT, livemode INTEGER NOT NULL DEFAULT 0,
            created INTEGER NOT NULL, paid_at INTEGER, shipped_at INTEGER, delivered_at INTEGER,
            carrier TEXT NOT NULL DEFAULT '', tracking TEXT NOT NULL DEFAULT '', notes TEXT NOT NULL DEFAULT '',
            mail_paid INTEGER NOT NULL DEFAULT 0, mail_shipped INTEGER NOT NULL DEFAULT 0,
            reminded INTEGER NOT NULL DEFAULT 0
        );
        CREATE INDEX IF NOT EXISTS shop_orders_status ON shop_orders(status, created);
        CREATE INDEX IF NOT EXISTS shop_orders_user ON shop_orders(user_id, created);
        CREATE TABLE IF NOT EXISTS shop_nfc (
            code TEXT PRIMARY KEY, order_id TEXT NOT NULL REFERENCES shop_orders(id) ON DELETE CASCADE,
            idx INTEGER NOT NULL, user_id INTEGER, taps INTEGER NOT NULL DEFAULT 0, last_tap INTEGER
        );
        CREATE TABLE IF NOT EXISTS shop_carts (
            user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
            cart TEXT NOT NULL DEFAULT '{}', updated INTEGER NOT NULL DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS shop_addresses (
            user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
            phone TEXT NOT NULL DEFAULT '', cep TEXT NOT NULL DEFAULT '', street TEXT NOT NULL DEFAULT '',
            street_no TEXT NOT NULL DEFAULT '', apt TEXT NOT NULL DEFAULT '', complement TEXT NOT NULL DEFAULT '',
            district TEXT NOT NULL DEFAULT '', city TEXT NOT NULL DEFAULT '', uf TEXT NOT NULL DEFAULT '',
            reference TEXT NOT NULL DEFAULT '', notes TEXT NOT NULL DEFAULT '', updated INTEGER NOT NULL DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS shop_reviews (
            id INTEGER PRIMARY KEY AUTOINCREMENT, product_id INTEGER NOT NULL, order_id TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL, rating INTEGER NOT NULL CHECK(rating BETWEEN 1 AND 5), body TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'pending', created INTEGER NOT NULL
        );
    """)
    _add_columns(db, "shop_products", PRODUCT_COLUMNS)
    _add_columns(db, "shop_orders", ORDER_COLUMNS)
    if not db.execute("SELECT 1 FROM shop_products LIMIT 1").fetchone():
        images = json.dumps(["static:shop/capa-frente.svg", "static:shop/capa-verso.svg"])
        with db:
            db.execute("""INSERT INTO shop_products(slug,name,tagline,description,price_cents,compare_cents,stock,images,sort)
                          VALUES(?,?,?,?,?,?,?,?,?)""",
                       (SEED_PRODUCT["slug"], SEED_PRODUCT["name"], SEED_PRODUCT["tagline"], SEED_PRODUCT["description"],
                        SEED_PRODUCT["price_cents"], SEED_PRODUCT["compare_cents"], SEED_PRODUCT["stock"], images,
                        SEED_PRODUCT["sort"]))
    if not db.execute("SELECT 1 FROM shop_shipping LIMIT 1").fetchone():
        with db:
            db.executemany("INSERT INTO shop_shipping(uf,price_cents,days_min,days_max) VALUES(?,?,?,?)",
                           [(uf, *vals) for uf, vals in DEFAULT_SHIPPING.items()])


def setting(key):
    snap = _snap()
    if snap is not None:
        return snap["settings"].get(key, DEFAULT_SETTINGS[key])
    row = get_db().execute("SELECT value FROM shop_settings WHERE key=?", (key,)).fetchone()
    return row["value"] if row else DEFAULT_SETTINGS[key]


# Vitrine, produto e carrinho só leem. Em vez de uma ida ao banco remoto por configuração, por produto e por estado
# (eram 26 só na página do produto), `prime()` traz tudo de uma vez e guarda na requisição. Páginas que gravam não chamam
# `prime()`, então continuam lendo o banco a cada consulta e enxergam as próprias gravações.
_SNAPSHOT_SQL = (("SELECT key,value FROM shop_settings", ()), ("SELECT * FROM shop_products ORDER BY sort,id", ()),
                 ("SELECT * FROM shop_shipping", ()))


def _snap():
    try:
        return g.get("shop_snap")
    except RuntimeError:
        return None


def prime(db, extra=()):
    """Carrega configurações, produtos e fretes (mais as consultas extras) em uma só viagem. Devolve os cursores extras."""
    extra = list(extra)
    results = query_many(db, list(_SNAPSHOT_SQL) + extra)
    products = results[1].fetchall()
    g.shop_snap = {
        "settings": {row["key"]: row["value"] for row in results[0].fetchall()},
        "products": products,
        "by_slug": {row["slug"]: row for row in products},
        "shipping": {row["uf"]: row for row in results[2].fetchall()},
    }
    return results[3:]


def setting_int(key):
    try:
        return int(setting(key))
    except ValueError:
        return int(DEFAULT_SETTINGS[key] or 0)


def _now():
    return int(time.time())


def _live():
    from billing import _live_mode
    return int(_live_mode())


# ───────────────────────── Preço e frete ─────────────────────────

def video_ref(url):
    """Valida o link de vídeo informado pelo dono e devolve a referência guardada em `images`.
    Aceita YouTube e Vimeo (tocam dentro da página, só depois do toque) ou um arquivo .mp4/.webm em https."""
    from urllib.parse import parse_qs, urlparse
    text = (url or "").strip()
    if not text:
        raise ValueError("Cole o link do vídeo.")
    if not re.match(r"^https?://", text, re.I):
        text = "https://" + text
    parts = urlparse(text)
    host = (parts.hostname or "").lower().removeprefix("www.").removeprefix("m.")
    if host in ("youtube.com", "youtube-nocookie.com", "youtu.be"):
        segments = [x for x in parts.path.split("/") if x]
        code = (segments[0] if host == "youtu.be" and segments else
                parse_qs(parts.query).get("v", [""])[0] or (segments[1] if len(segments) > 1 and segments[0] in ("shorts", "embed", "live", "v") else ""))
        if re.fullmatch(r"[\w-]{11}", code or ""):
            return "video:yt:" + code
        raise ValueError("Não encontrei o código do vídeo nesse link do YouTube.")
    if host in ("vimeo.com", "player.vimeo.com"):
        found = re.search(r"/(\d{6,12})(?:$|[/?])", parts.path + "/")
        if found:
            return "video:vi:" + found.group(1)
        raise ValueError("Não encontrei o código do vídeo nesse link do Vimeo.")
    if parts.scheme == "https" and re.search(r"\.(mp4|webm|m4v|mov)$", parts.path, re.I) and len(text) <= 400:
        return "video:url:" + text
    raise ValueError("Use um link do YouTube, do Vimeo ou de um arquivo .mp4/.webm em https.")


def product_media(product):
    """Fotos e vídeos do anúncio, na ordem do dono: [{i, kind, src, label}]. kind: image, youtube, vimeo ou file."""
    out = []
    for i, ref in enumerate(json.loads(product["images"] or "[]")):
        if ref.startswith("static:"):
            out.append({"i": i, "kind": "image", "src": url_for("static", filename=ref[7:])})
        elif ref.startswith("media:"):
            out.append({"i": i, "kind": "image", "src": url_for("shop.media", media_id=int(ref[6:]))})
        elif ref.startswith("video:yt:"):
            out.append({"i": i, "kind": "youtube", "src": f"https://www.youtube-nocookie.com/embed/{ref[9:]}?autoplay=1&rel=0&playsinline=1&modestbranding=1"})
        elif ref.startswith("video:vi:"):
            out.append({"i": i, "kind": "vimeo", "src": f"https://player.vimeo.com/video/{ref[9:]}?autoplay=1&dnt=1"})
        elif ref.startswith("video:url:"):
            out.append({"i": i, "kind": "file", "src": ref[10:]})
    return out


def product_images(product):
    """Só as fotos (listas, carrinho e vitrine usam a primeira)."""
    return [m["src"] for m in product_media(product) if m["kind"] == "image"]


def shipping_for(uf, subtotal_after, delivery="envio"):
    """Devolve (centavos, dias_min, dias_max, gratis)."""
    if delivery == "retirada" and setting("pickup_enabled") == "1":
        return 0, 0, 0, True
    snap = _snap()
    if snap is not None:
        row = snap["shipping"].get((uf or "").upper())
    else:
        row = get_db().execute("SELECT * FROM shop_shipping WHERE uf=?", ((uf or "").upper(),)).fetchone()
    if not row:
        return None
    free = subtotal_after >= setting_int("free_shipping_cents") > 0
    return (0 if free else row["price_cents"]), row["days_min"], row["days_max"], free


def bundle_percent(quantity):
    if quantity >= 3:
        return setting_int("bundle3_pct")
    if quantity == 2:
        return setting_int("bundle2_pct")
    return 0


def shop_coupon(code, user=None):
    """Cupom válido para a loja. Retorna (cupom, motivo)."""
    import affiliates
    coupon = affiliates.get_coupon(code) if code else None
    ok, reason = affiliates.validate(coupon, user, scope="loja")
    return (coupon if ok else None), reason


def parse_tiers(raw):
    try:
        tiers = sorted((int(q), int(p)) for q, p in json.loads(raw or "[]"))
    except (ValueError, TypeError):
        return []
    return [(q, p) for q, p in tiers if q > 0 and p >= 0]


def tier_price(product, qty):
    """Preço unitário pela maior faixa de quantidade já atingida."""
    price = product["price_cents"]
    for minimum, tier in parse_tiers(product["tiers"]):
        if qty >= minimum:
            price = tier
    return price


def available(db, product):
    """Quantos itens deste anúncio ainda podem ser vendidos. Lotes tiram do estoque do produto-base."""
    pack = max(1, product["pack_qty"])
    base = product["base_slug"]
    if base and base != product["slug"]:
        snap = _snap()
        row = snap["by_slug"].get(base) if snap is not None else db.execute("SELECT stock FROM shop_products WHERE slug=?", (base,)).fetchone()
        return (row["stock"] if row else 0) // pack
    return product["stock"] // pack


def cart_items(db, cart):
    """Linhas do carrinho como dicionários: price_cents já traz a faixa de quantidade e stock traz a disponibilidade."""
    items = []
    snap = _snap()
    for slug, qty in cart.items():
        if snap is not None:
            row = snap["by_slug"].get(slug)
            row = row if row is not None and row["active"] else None
        else:
            row = db.execute("SELECT * FROM shop_products WHERE slug=? AND active=1", (slug,)).fetchone()
        if not row or qty <= 0:
            continue
        product = dict(row)
        qty = max(product["min_qty"], min(int(qty), product["max_qty"]))
        product["list_price_cents"] = row["price_cents"]
        product["price_cents"] = tier_price(row, qty)
        product["stock"] = available(db, row)
        items.append((product, qty))
    return items


def price_cart(db, cart, uf="", coupon=None, method="stripe", delivery="envio", option=None):
    items = cart_items(db, cart)
    quantity = sum(q for _, q in items)
    subtotal = sum(p["price_cents"] * q for p, q in items)
    # Desconto por combo e cupom valem só para o varejo; o lote já tem a sua tabela de preços por faixa.
    retail = [(p, q) for p, q in items if p["kind"] == "varejo"]
    retail_qty = sum(q for _, q in retail)
    retail_subtotal = sum(p["price_cents"] * q for p, q in retail)
    pct_bundle = bundle_percent(retail_qty)
    pct_coupon = coupon["percent_off"] if coupon else 0
    pct = max(pct_bundle, pct_coupon)
    discount = round(retail_subtotal * pct / 100)
    reason = ("coupon" if pct_coupon >= pct_bundle else "bundle") if pct else ""
    pix_pct = setting_int("manual_pix_pct") if method == "pix" else 0
    pix_discount = round((subtotal - discount) * pix_pct / 100)
    after = subtotal - discount - pix_discount
    ship = shipping_for(uf, after, delivery) if (uf or delivery == "retirada") else None
    if option and delivery != "retirada":
        # Opção cotada no Melhor Envio: vale o preço e o prazo reais; o frete grátis por valor continua valendo.
        free_at_now = setting_int("free_shipping_cents")
        free_now = after >= free_at_now > 0
        ship = (0 if free_now else option["price"], option["min"], option["max"], free_now)
    shipping = 0
    if ship and delivery != "retirada":
        # O frete grátis por valor zera a tabela por estado; o valor fixo por item que você definiu num anúncio continua valendo.
        table_part = 0 if ship[3] else (ship[0] if any(p["ship_mode"] == "tabela" for p, _ in items) else 0)
        flat_part = sum(p["ship_flat_cents"] * q for p, q in items if p["ship_mode"] == "fixo")
        shipping = table_part + flat_part
        lead = max((p["lead_days"] for p, _ in items), default=0)
        ship = (shipping, ship[1] + lead, ship[2] + lead, shipping == 0)
    free_at = setting_int("free_shipping_cents")
    return {
        "lines": items, "quantity": quantity, "subtotal": subtotal, "discount": discount, "discount_pct": pct,
        "discount_reason": reason, "pix_discount": pix_discount, "after": after, "ship": ship,
        "shipping": shipping, "total": after + shipping,
        "free_missing": max(0, free_at - after) if free_at and quantity else 0, "free_at": free_at,
        "next_bundle": (2 - retail_qty, setting_int("bundle2_pct")) if retail_qty == 1 and setting_int("bundle2_pct") else
                       ((3 - retail_qty, setting_int("bundle3_pct")) if retail_qty == 2 and setting_int("bundle3_pct") else None),
    }


def _cart():
    cart = session.get("cart")
    return cart if isinstance(cart, dict) else {}


_SOCIAL_SQL = """SELECT coalesce(sum(json_extract(j.value,'$.qty')),0) FROM shop_orders o,
                 json_each(o.items) j WHERE o.status IN ('paid','preparing','shipped','delivered')
                 AND o.livemode=?"""


def _social_count(count):
    return int(count) if count >= setting_int("social_proof_min") else 0


_REVIEWS_SQL = "SELECT * FROM shop_reviews WHERE product_id=? AND status='approved' ORDER BY created DESC LIMIT 20"


def _reviews(db, product_id, rows=None):
    rows = db.execute(_REVIEWS_SQL, (product_id,)).fetchall() if rows is None else rows
    avg = round(sum(r["rating"] for r in rows) / len(rows), 1) if rows else 0
    return rows, avg


# ───────────────────────── Vitrine ─────────────────────────

@bp.app_context_processor
def shop_context():
    cart = session.get("cart") if session else None
    count = sum(v for v in cart.values() if isinstance(v, int)) if isinstance(cart, dict) else 0
    return {"cart_count": count}


_FIRST_RETAIL = "(SELECT id FROM shop_products WHERE active=1 AND kind='varejo' ORDER BY sort,id LIMIT 1)"


@bp.get("/loja")
def home():
    db = get_db()
    # Com um único produto a vitrine é a própria página dele: sem redirecionamento e na mesma viagem ao banco.
    reviews, social = prime(db, [(_REVIEWS_SQL.replace("product_id=?", "product_id=" + _FIRST_RETAIL), ()), (_SOCIAL_SQL, (_live(),))])
    products = [row for row in _snap()["products"] if row["active"] and row["kind"] == "varejo"]
    if len(products) == 1:
        return _product_page(db, products[0], reviews.fetchall(), social.fetchone()[0])
    return render_template("shop_home.html", products=products, images=product_images)


@bp.get("/loja/<slug>")
def product(slug):
    db = get_db()
    review_rows, social = prime(db, [(_REVIEWS_SQL.replace("product_id=?", "product_id=(SELECT id FROM shop_products WHERE slug=?)"), (slug,)),
                                     (_SOCIAL_SQL, (_live(),))])
    item = _snap()["by_slug"].get(slug)
    if item is None or not item["active"]:
        abort(404)
    if item["kind"] == "lote":
        return redirect(url_for("shop.wholesale") + "#" + slug, code=302)
    return _product_page(db, item, review_rows.fetchall(), social.fetchone()[0])


def _qty_table(db, item):
    """Preço do pedido para cada quantidade possível (1 até o limite), para o seletor mostrar o total na hora."""
    limit = max(1, min(item["max_qty"], item["stock"], 30))
    rows = []
    for q in range(max(1, item["min_qty"]), limit + 1):
        priced = price_cart(db, {item["slug"]: q}, "")
        rows.append({"q": q, "total": priced["after"], "full": priced["subtotal"], "pct": priced["discount_pct"] if priced["discount"] else 0,
                     "each": priced["after"] // q, "free_missing": priced["free_missing"]})
    return rows


def _product_page(db, item, review_rows, social_count):
    slug = item["slug"]
    reviews, avg = _reviews(db, item["id"], review_rows)
    uf = session.get("uf", "")
    one = price_cart(db, {slug: 1}, uf)
    table = _qty_table(db, item) if item["stock"] > 0 else []
    in_cart = _cart().get(slug, 0)
    return render_template(
        "shop_product.html", p=item, images=product_images(item) or [url_for("static", filename="shop/capa-frente.svg")], media=product_media(item), specs=SPECS, faq=faq(item), reviews=reviews, avg=avg, table=table,
        sold=_social_count(social_count), low=setting_int("low_stock"), one=one, uf=uf, ufs=UFS,
        bundle2=setting_int("bundle2_pct"), bundle3=setting_int("bundle3_pct"), free_at=setting_int("free_shipping_cents"),
        handling=setting_int("handling_days"), pickup=setting("pickup_enabled") == "1", me=me_active(), in_cart=in_cart,
        limit=table[-1]["q"] if table else 0)


@bp.get("/loja/midia/<int:media_id>")
def media(media_id):
    row = get_db().execute("SELECT mime,data FROM shop_media WHERE id=?", (media_id,)).fetchone()
    if row is None:
        abort(404)
    resp = Response(base64.b64decode(row["data"]), mimetype=row["mime"])
    resp.headers["Cache-Control"] = "public, max-age=31536000, immutable"
    return resp


@bp.get("/loja/frete")
def shipping_quote():
    """Estimativa de prazo e valor para o estado informado."""
    db = get_db()
    prime(db)
    uf = request.args.get("uf", "").upper()[:2]
    qty = max(1, min(request.args.get("qty", 1, type=int), 10))
    slug = request.args.get("slug", "")
    if uf not in UFS:
        return jsonify(error="Estado inválido."), 400
    session["uf"] = uf
    priced = price_cart(db, {slug: qty} if slug else _cart(), uf)
    ship = priced["ship"]
    return jsonify(price=ship[0], min=ship[1], max=ship[2], free=ship[3], free_missing=priced["free_missing"],
                   handling=setting_int("handling_days")) if ship else (jsonify(error="Não entregamos nesse estado."), 404)


# ───────────────────────── Melhor Envio ─────────────────────────

def me_active():
    """Cotação real ligada: o administrador ativou e o token existe."""
    import melhor_envio
    return setting("me_enabled") == "1" and melhor_envio.configured()


def _me_settings():
    return {key: setting(key) for key in ME_KEYS}


def _box_for(entries):
    """Caixa única do pedido. `entries` = [(peso_unitario_g, unidades)]. Sem peso cadastrado, vale o peso padrão por unidade."""
    import melhor_envio
    units = sum(max(1, int(q)) for _, q in entries)
    known = all(w > 0 for w, _ in entries) and entries
    grams = sum(w * q for w, q in entries) if known else 0
    return melhor_envio.package(units, grams, _me_settings())


def _cart_entries(items):
    return [(p["weight_g"], q * max(1, p["pack_qty"])) for p, q in items]


_me_hits = {}


def _me_throttled():
    """No máximo 40 consultas ao Melhor Envio a cada 10 minutos por visitante (o cache já poupa as repetidas)."""
    ip = client_ip()
    now = time.time()
    hits = [t for t in _me_hits.get(ip, []) if now - t < 600]
    if len(hits) >= 40:
        _me_hits[ip] = hits
        return True
    hits.append(now)
    if len(_me_hits) > 2000:
        _me_hits.clear()
    _me_hits[ip] = hits
    return False


def me_options(db, items, after, cep):
    """Opções cotadas para o carrinho e CEP. Levanta MelhorEnvioError."""
    import melhor_envio
    box = _box_for(_cart_entries(items))
    return melhor_envio.quote(cep, box, after, _me_settings())


def _option_rows(db, cart, coupon, cep):
    """Opções reais de frete para o carrinho e o CEP, já com o total do pedido para cada uma.
    Devolve (linhas, None) ou (None, (corpo, status))."""
    import melhor_envio
    base = price_cart(db, cart, "", coupon, "stripe")
    if not base["lines"]:
        return None, ({"error": "Seu carrinho está vazio."}, 400)
    try:
        options = me_options(db, base["lines"], base["after"], cep)
    except melhor_envio.MelhorEnvioError as exc:
        current_app.logger.warning("Melhor Envio (cotação): %s", exc)
        return None, ({"error": "Não conseguimos calcular o frete agora.", "fallback": True}, 503)
    if not options:
        return None, ({"error": "Nenhuma transportadora atende esse CEP com essa embalagem.", "options": []}, 404)
    rows = []
    for opt in options:
        priced = price_cart(db, cart, "", coupon, "stripe", option=opt)
        rows.append({"service": opt["service"], "label": opt["label"], "min": opt["min"], "max": opt["max"], "ship": priced["shipping"],
                     "free": priced["ship"][3] if priced["ship"] else False, "total": priced["total"]})
    return rows, None


@bp.get("/loja/frete/opcoes")
def shipping_options():
    """Opções reais de frete (Correios, Jadlog…) para o CEP."""
    db = get_db()
    prime(db)
    if not me_active():
        return jsonify(enabled=False)
    cep = re.sub(r"\D", "", request.args.get("cep", ""))[:8]
    if len(cep) != 8:
        return jsonify(error="Informe o CEP com 8 números."), 400
    if _me_throttled():
        return jsonify(error="Muitas consultas seguidas. Espere um instante."), 429
    slug = request.args.get("slug", "")
    qty = max(1, min(request.args.get("qty", 1, type=int) or 1, 100))
    cart = {slug: qty} if slug else _cart()
    coupon, _ = shop_coupon(session.get("shop_coupon"), current_user()) if session.get("shop_coupon") else (None, "")
    rows, failure = _option_rows(db, cart, coupon, cep)
    if failure:
        return jsonify(**failure[0]), failure[1]
    return jsonify(enabled=True, options=rows, handling=setting_int("handling_days"))


def _saved_option(db, coupon):
    """Opção de frete que o cliente guardou no carrinho, conferida de novo no servidor (o preço nunca vem do navegador)."""
    import melhor_envio
    choice = session.get("ship")
    if not (isinstance(choice, dict) and me_active() and _cart()):
        return None
    base = price_cart(db, _cart(), "", coupon, "stripe")
    try:
        options = me_options(db, base["lines"], base["after"], choice.get("cep", ""))
    except melhor_envio.MelhorEnvioError:
        return None
    return next((o for o in options if o["service"] == choice.get("service")), None)


@bp.post("/loja/carrinho/frete")
def cart_ship():
    """Guarda no carrinho o CEP e a forma de envio escolhidos; devolve os valores para o resumo."""
    db = get_db()
    prime(db)
    if request.form.get("limpar"):
        session.pop("ship", None)
        return jsonify(ok=True)
    if not me_active():
        return jsonify(error="Frete por CEP indisponível."), 400
    cep = re.sub(r"\D", "", request.form.get("cep", ""))[:8]
    service = request.form.get("service", type=int)
    if len(cep) != 8 or not service:
        return jsonify(error="Informe o CEP e a forma de envio."), 400
    coupon, _ = shop_coupon(session.get("shop_coupon"), current_user()) if session.get("shop_coupon") else (None, "")
    rows, failure = _option_rows(db, _cart(), coupon, cep)
    if failure:
        return jsonify(**failure[0]), failure[1]
    row = next((r for r in rows if r["service"] == service), None)
    if row is None:
        return jsonify(error="Essa forma de envio não está mais disponível. Escolha de novo."), 409
    session["ship"] = {"cep": cep, "service": service}
    return jsonify(ok=True, option=row)


def _chosen_option(db, coupon, cep, service):
    """Confere no servidor a opção escolhida (o preço nunca vem do navegador). Devolve (opção|None, erro|'').
    Se o Melhor Envio estiver fora do ar, o pedido segue com a tabela por estado."""
    import melhor_envio
    base = price_cart(db, _cart(), "", coupon, "stripe")
    try:
        options = me_options(db, base["lines"], base["after"], cep)
    except melhor_envio.MelhorEnvioError as exc:
        current_app.logger.warning("Melhor Envio (checkout): %s", exc)
        return None, ""
    if not options:
        return None, "Nenhuma transportadora atende esse CEP. Confira o CEP e tente de novo."
    if not service:
        return None, "Escolha a forma de envio."
    for opt in options:
        if opt["service"] == service:
            return opt, ""
    return None, "A forma de envio escolhida mudou. Escolha de novo."


# ───────────────────────── Carrinho ─────────────────────────

@bp.post("/loja/carrinho/adicionar")
def cart_add():
    db = get_db()
    prime(db)
    slug = request.form.get("slug", "")
    product_row = _snap()["by_slug"].get(slug)
    if product_row is None or not product_row["active"]:
        abort(404)
    qty = max(1, request.form.get("qty", 1, type=int) or 1)
    cart = dict(_cart())
    cart[slug] = min(product_row["max_qty"], max(product_row["min_qty"], cart.get(slug, 0) + qty))
    stock = available(db, product_row)
    if cart[slug] > stock:
        cart[slug] = max(stock, 0)
        flash("Temos apenas %d em estoque." % stock if stock else "Produto esgotado no momento.")
        if not cart[slug]:
            cart.pop(slug)
    elif cart[slug] == product_row["min_qty"] and product_row["min_qty"] > 1 and qty < product_row["min_qty"]:
        flash(f"A compra mínima deste anúncio é de {product_row['min_qty']}.")
    session["cart"] = cart
    _persist_cart(db)
    # Frete já escolhido na página do produto: vai para o carrinho (o servidor confere o valor de novo ao mostrar).
    ship_cep = re.sub(r"\D", "", request.form.get("ship_cep", ""))[:8]
    ship_service = request.form.get("ship_service", type=int)
    if len(ship_cep) == 8 and ship_service and me_active():
        session["ship"] = {"cep": ship_cep, "service": ship_service}
    if request.form.get("go") == "stay":
        flash("Adicionado ao carrinho.", "toast")
        return redirect(url_for("shop.product", slug=slug), code=303)
    if request.form.get("go") == "checkout":
        return redirect(url_for("shop.checkout"), code=303)
    return redirect(url_for("shop.cart"), code=303)


@bp.post("/loja/carrinho/atualizar")
def cart_update():
    db = get_db()
    prime(db)
    cart = {}
    for slug in list(_cart()):
        qty = request.form.get("qty_" + slug, type=int)
        row = _snap()["by_slug"].get(slug)
        if slug == request.form.get("remove"):
            continue
        if qty and qty > 0 and row:
            cart[slug] = max(row["min_qty"], min(qty, row["max_qty"], max(available(db, row), 0)))
    session["cart"] = cart
    _persist_cart(db)
    if not cart:
        session.pop("ship", None)
    uf = request.form.get("uf", "").upper()
    if uf in UFS:
        session["uf"] = uf
    return redirect(url_for("shop.cart"), code=303)


@bp.post("/loja/carrinho/cupom")
def cart_coupon():
    code = request.form.get("code", "").strip()
    if request.form.get("remover"):
        session.pop("shop_coupon", None)
    else:
        coupon, reason = shop_coupon(code, current_user())
        if coupon:
            session["shop_coupon"] = coupon["code"]
            flash(f"Cupom {coupon['code']} aplicado.", "toast")
        else:
            flash(reason or "Digite o código do cupom.")
    return redirect(url_for("shop.cart"), code=303)


SELLER_FALLBACK_EMAIL = "lobbyprint3d@gmail.com"


@bp.get("/loja/trocas-e-garantia")
def policy():
    """Quem vende, direito de arrependimento, troca por defeito e garantia, num endereço fixo para o rodapé e o checkout."""
    return render_template("shop_policy.html", name=setting("seller_name"), doc=setting("seller_doc"),
                           address=setting("seller_address"), email=setting("seller_email") or setting("contact_email") or SELLER_FALLBACK_EMAIL,
                           whatsapp=re.sub(r"\D", "", setting("whatsapp")), warranty=setting_int("warranty_days"),
                           handling=setting_int("handling_days"), legal=LEGAL_WARRANTY_DAYS)


@bp.get("/loja/carrinho")
def cart():
    db = get_db()
    user = current_user()
    extras = [(_SOCIAL_SQL, (_live(),))] + ([("SELECT cart FROM shop_carts WHERE user_id=?", (user["id"],))] if user else [])
    cursors = prime(db, extras)
    sold = _social_count(cursors[0].fetchone()[0])
    _restore_cart(cursors[1].fetchone() if user else None)
    coupon, _ = shop_coupon(session.get("shop_coupon"), user) if session.get("shop_coupon") else (None, "")
    me = me_active()
    uf = "" if me else session.get("uf", "")
    option = _saved_option(db, coupon) if me else None
    priced = price_cart(db, _cart(), uf, coupon, "stripe", option=option)
    ship = session.get("ship") if option else None
    others = [row for row in _snap()["products"] if row["active"] and row["kind"] == "varejo" and row["slug"] not in _cart() and available(db, row) > 0][:3]
    return render_template("shop_cart.html", c=priced, coupon=coupon, uf=uf, ufs=UFS, images=product_images,
                           pickup=setting("pickup_enabled") == "1", me=me, ship=ship, option=option, others=others,
                           handling=setting_int("handling_days"), sold=sold)


def _persist_cart(db):
    """Quem está logado leva o carrinho para qualquer aparelho."""
    user = current_user()
    if not user:
        return
    with db:
        db.execute("""INSERT INTO shop_carts(user_id,cart,updated) VALUES(?,?,?)
                      ON CONFLICT(user_id) DO UPDATE SET cart=excluded.cart,updated=excluded.updated""",
                   (user["id"], json.dumps(_cart()), _now()))


def _restore_cart(row):
    """Carrinho vazio neste aparelho e conta com carrinho salvo (linha shop_carts já lida): devolve os itens ainda à venda."""
    if row is None or _cart():
        return
    try:
        saved = json.loads(row["cart"])
    except ValueError:
        saved = {}
    cart = {}
    for slug, qty in (saved.items() if isinstance(saved, dict) else []):
        product_row = _snap()["by_slug"].get(slug)
        stock = available(None, product_row) if product_row is not None and product_row["active"] else 0
        if stock > 0 and isinstance(qty, int):
            cart[slug] = max(product_row["min_qty"], min(qty, product_row["max_qty"], stock))
    if cart:
        session["cart"] = cart


# ───────────────────────── Checkout ─────────────────────────

def _clean(value, limit=120):
    return re.sub(r"\s+", " ", (value or "")).strip()[:limit]


def _next_number(db):
    row = db.execute("SELECT coalesce(max(number),1000)+1 FROM shop_orders").fetchone()
    return row[0]


def clean_document(text):
    """Só números e letras maiúsculas: o CNPJ alfanumérico (desde julho de 2026) tem letras nas 12 primeiras posições."""
    return re.sub(r"[^0-9A-Z]", "", (text or "").upper())[:14]


def valid_document(text):
    """CPF (11 números) ou CNPJ (14 posições, numérico ou alfanumérico) com os dígitos verificadores certos."""
    doc = clean_document(text)
    if len(doc) == 11 and doc.isdigit() and doc != doc[0] * 11:
        nums = [int(d) for d in doc]
        for size in (9, 10):
            total = sum(n * w for n, w in zip(nums[:size], range(size + 1, 1, -1)))
            if (total * 10 % 11) % 10 != nums[size]:
                return False
        return True
    if len(doc) != 14 or not doc[12:].isdigit() or doc == doc[0] * 14:
        return False
    values = [ord(c) - 48 for c in doc]          # regra da Receita: o valor de cada caractere é o código ASCII menos 48
    for size in (12, 13):
        weights = list(range(size - 7, 1, -1)) + list(range(9, 1, -1))
        total = sum(v * w for v, w in zip(values[:size], weights))
        check = 11 - total % 11
        if (0 if check >= 10 else check) != values[size]:
            return False
    return True


def _checkout_page(db, user, coupon, method, delivery, uf, option, *, saved=None, ship=None, me=None,
                   typed=None, filled=None, errors=None, status=200):
    me = me_active() if me is None else me
    html = render_template("shop_checkout.html", c=price_cart(db, _cart(), uf, coupon, method, delivery, option),
                           coupon=coupon, ufs=UFS, uf=uf, user=user, method=method, delivery=delivery,
                           pickup=setting("pickup_enabled") == "1", stripe_ready=_stripe_ready(), me=me,
                           saved=saved, ship=ship, option=option, handling=setting_int("handling_days"),
                           typed=typed, filled=filled, errors=errors or {},
                           seller_label=" · ".join(p for p in (setting("seller_name") or "Bíblia de Bolso", setting("seller_doc")) if p))
    return html, status


def _checkout_again(db, user, coupon, method, delivery, uf, option, form, errors):
    """Mostra o checkout de novo com o que a pessoa digitou e o erro ao lado de cada campo (sem redirecionar)."""
    filled = {key: form.get(key, "") for key in ("phone", "cep", "street", "street_no", "apt", "complement",
                                                  "district", "city", "reference")}
    filled["notes"] = form.get("buyer_notes", "")
    typed = {key: form.get(key, "") for key in ("name", "email", "document", "gift_message")}
    typed["gift"] = bool(form.get("gift"))
    typed["save_address"] = bool(form.get("save_address"))
    service = form.get("me_service", "")
    ship = {"cep": re.sub(r"\D", "", form.get("cep", ""))[:8], "service": service} if service else None
    saved = _saved_address(db, user)
    return _checkout_page(db, user, coupon, method, delivery, uf, option, saved=saved, ship=ship,
                          typed=typed, filled=filled, errors=errors, status=422)


@bp.route("/loja/finalizar", methods=["GET", "POST"])
@login_required(post_return=lambda: url_for("shop.checkout"))
def checkout():
    db = get_db()
    user = current_user()
    cursors = []
    if request.method == "GET":
        # só leitura: configurações, produtos, fretes, carrinho salvo e endereço salvo numa única viagem
        cursors = prime(db, ([("SELECT cart FROM shop_carts WHERE user_id=?", (user["id"],)), ("SELECT * FROM shop_addresses WHERE user_id=?", (user["id"],))] if user else []))
    coupon, _ = shop_coupon(session.get("shop_coupon"), user) if session.get("shop_coupon") else (None, "")
    if request.method == "GET":
        _restore_cart(cursors[0].fetchone())
    if not cart_items(db, _cart()):
        flash("Seu carrinho está vazio.")
        return redirect(url_for("shop.home"))
    method = "stripe"          # o pagamento é só pela Stripe (cartão ou PIX dentro dela)
    delivery = request.values.get("delivery", "envio")
    if request.method == "GET":
        row = cursors[1].fetchone() if user else None
        saved = dict(row) if row else None
        me = me_active()
        option = _saved_option(db, coupon) if me else None
        uf = (saved["uf"] if saved else "") if me else session.get("uf", "")
        choice = session.get("ship") if option else None
        return _checkout_page(db, user, coupon, method, delivery, uf, option, saved=saved, ship=choice, me=me)
    form = request.form
    uf = form.get("uf", "").upper()
    delivery = "retirada" if (form.get("delivery") == "retirada" and setting("pickup_enabled") == "1") else "envio"
    name, email = _clean(form.get("name")), _clean(form.get("email"), 160).lower()
    cep = re.sub(r"\D", "", form.get("cep", ""))[:8]
    street, district, city = _clean(form.get("street")), _clean(form.get("district")), _clean(form.get("city"))
    document = clean_document(form.get("document", ""))
    errors = {}                       # campo -> mensagem; "geral" para o que não é de um campo só
    def fail(field, message):
        errors.setdefault(field, message)
    if len(name) < 3: fail("name", "Informe o nome completo.")
    if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email): fail("email", "Informe um e-mail válido.")
    me = me_active()
    if document and not valid_document(document):
        fail("document", "Confira o CPF ou CNPJ: os números não batem.")
    if delivery == "envio":
        if not document and me: fail("document", "Informe o CPF ou CNPJ. A transportadora exige para emitir a etiqueta.")
        if uf not in UFS: fail("uf", "Escolha o estado.")
        if len(cep) != 8: fail("cep", "O CEP precisa ter 8 números.")
        if not street: fail("street", "Informe a rua.")
        if not _clean(form.get("street_no")): fail("street_no", "Informe o número (ou s/n).")
        if not district: fail("district", "Informe o bairro.")
        if not city: fail("city", "Informe a cidade.")
    apt, complement = _clean(form.get("apt"), 40), _clean(form.get("complement"), 60)
    complement_full = " · ".join(part for part in (("Apto/bloco " + apt) if apt else "", complement) if part)[:100]
    reference, buyer_notes = _clean(form.get("reference"), 140), _clean(form.get("buyer_notes"), 400)
    option = None
    if delivery == "envio" and not errors and me:
        option, why = _chosen_option(db, coupon, cep, form.get("me_service", type=int))
        if why:
            fail("me_service", why)
    priced = price_cart(db, _cart(), uf, coupon, method, delivery, option)
    if delivery == "envio" and not priced["ship"] and uf in UFS: fail("uf", "Não entregamos nesse estado.")
    stock_msgs = [f"“{product_row['name']}” tem apenas {product_row['stock']} em estoque."
                  for product_row, qty in priced["lines"] if qty > product_row["stock"]]
    if stock_msgs: fail("geral", " ".join(stock_msgs) + " Ajuste a quantidade no carrinho.")
    if not priced["lines"]:
        flash("Seu carrinho está vazio.")
        return redirect(url_for("shop.home"))
    if method == "stripe" and not _stripe_ready(): fail("geral", "O pagamento online ainda está em preparação. Tente de novo mais tarde.")
    if errors:
        return _checkout_again(db, user, coupon, method, delivery, uf, option, form, errors)
    session["uf"] = uf if uf in UFS else session.get("uf", "")
    import affiliates
    affiliate_id = coupon["affiliate_id"] if coupon and coupon["affiliate_id"] else affiliates.session_affiliate_id()
    order_id = secrets.token_urlsafe(9)
    lines = [{"slug": p["slug"], "name": p["name"], "qty": q, "unit": p["price_cents"], "nfc": p["nfc"],
              "pack": p["pack_qty"], "base": p["base_slug"] or p["slug"], "cost": p["cost_cents"], "kind": p["kind"]}
             for p, q in priced["lines"]]
    channel = "atacado" if any(p["kind"] == "lote" for p, _ in priced["lines"]) else "varejo"
    cost_total = sum(p["cost_cents"] * q for p, q in priced["lines"])
    eta = _eta_parts(priced) if delivery == "envio" else (0, 0, 0)
    db.execute("BEGIN IMMEDIATE")
    try:
        superseded = _release_own_coupon_holds(db, email, coupon, user)
        short = _unavailable(db, lines, coupon, email, order_id)   # dentro da transação: dois pedidos simultâneos não passam pelo mesmo estoque
        if short:
            db.rollback()
            return _checkout_again(db, user, coupon, method, delivery, uf, option, form,
                                   {"geral": " ".join(short) + " Ajuste a quantidade no carrinho."})
        db.execute("""INSERT INTO shop_orders(id,number,user_id,email,name,phone,cep,street,street_no,complement,district,
                      city,uf,delivery,method,items,subtotal,discount,pix_discount,shipping,total,coupon,affiliate_id,
                      gift_message,status,livemode,created,channel,company,document,cost_cents,carrier,me_service,
                      reference,buyer_notes,eta_prep,eta_min,eta_max)
                      VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                   (order_id, _next_number(db), user["id"], email, name,
                    _clean(form.get("phone"), 30), cep, street, _clean(form.get("street_no"), 20),
                    complement_full, district, city, uf if delivery == "envio" else "",
                    delivery, method, json.dumps(lines), priced["subtotal"], priced["discount"], priced["pix_discount"],
                    priced["shipping"], priced["total"], coupon["code"] if coupon else "", affiliate_id,
                    _clean(form.get("gift_message"), 240) if form.get("gift") else "",
                    "awaiting_pix" if method == "pix" else "pending", _live(), _now(), channel,
                    _clean(form.get("company"), 120), document, cost_total,
                    option["label"][:40] if option else "", option["service"] if option else 0, reference, buyer_notes,
                    *eta))
        if user and delivery == "envio" and form.get("save_address"):
            db.execute("""INSERT INTO shop_addresses(user_id,phone,cep,street,street_no,apt,complement,district,city,uf,reference,notes,updated)
                          VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(user_id) DO UPDATE SET phone=excluded.phone,cep=excluded.cep,
                          street=excluded.street,street_no=excluded.street_no,apt=excluded.apt,complement=excluded.complement,
                          district=excluded.district,city=excluded.city,uf=excluded.uf,reference=excluded.reference,
                          notes=excluded.notes,updated=excluded.updated""",
                       (user["id"], _clean(form.get("phone"), 30), cep, street, _clean(form.get("street_no"), 20), apt, complement,
                        district, city, uf, reference, buyer_notes, _now()))
        db.commit()
    except Exception:
        db.rollback()
        raise
    _remember_own_order(order_id)
    _expire_sessions(superseded)
    if method == "pix":
        return redirect(url_for("shop.order", order_id=order_id), code=303)
    return _start_stripe(order_id)


RESERVE_SECONDS = 35 * 60          # a sessão da Stripe expira em 31 min; pedidos pendentes seguram o estoque até lá
PIX_RESERVE_SECONDS = 48 * 3600


def _reserved_orders(db, except_order=""):
    """Pedidos ainda não pagos que seguram estoque e cupom: (e-mail, linhas, cupom)."""
    now = _now()
    rows = db.execute("""SELECT email, items, coupon FROM shop_orders WHERE ((status='pending' AND coalesce(reserved_at,created)>?)
                         OR (status='awaiting_pix' AND coalesce(reserved_at,created)>?)) AND id<>?""",
                      (now - RESERVE_SECONDS, now - PIX_RESERVE_SECONDS, except_order)).fetchall()
    return [(r["email"].lower(), json.loads(r["items"]), r["coupon"]) for r in rows]


def _unavailable(db, lines, coupon, email="", order_id=""):
    """Mensagens se o estoque (menos o que outros pedidos em aberto seguram) ou o cupom não cobrem este pedido.

    O estoque ignora os outros pedidos em aberto do mesmo e-mail: quem refaz o próprio pedido não disputa com ele mesmo.
    O cupom com limite de usos conta todos, o mesmo e-mail inclusive, e só vale uma vez por e-mail."""
    email = (email or "").lower()
    held = {}
    coupon_held = coupon_held_here = 0
    for owner, items, code in _reserved_orders(db, order_id):
        if coupon and code == coupon["code"]:
            coupon_held += 1
            coupon_held_here += owner == email
        if owner == email:
            continue
        for line in items:
            base = line.get("base") or line["slug"]
            held[base] = held.get(base, 0) + line["qty"] * max(1, line.get("pack", 1))
    need = {}
    names = {}
    for line in lines:
        base = line.get("base") or line["slug"]
        need[base] = need.get(base, 0) + line["qty"] * max(1, line.get("pack", 1))
        names[base] = line["name"]
    messages = []
    for base, units in need.items():
        row = db.execute("SELECT stock FROM shop_products WHERE slug=?", (base,)).fetchone()
        free = max(0, (row["stock"] if row else 0) - held.get(base, 0))
        if units > free:
            messages.append(f"“{names[base]}” tem apenas {free} disponível agora (outros pedidos em andamento seguram o resto)."
                            if free else f"“{names[base]}” esgotou enquanto você finalizava.")
    if coupon and _limited(coupon):
        if email and db.execute("""SELECT 1 FROM shop_orders WHERE lower(email)=? AND coupon=? AND id<>?
                                   AND status IN ('paid','preparing','shipped','delivered')""",
                                (email, coupon["code"], order_id)).fetchone():
            messages.append("Esse cupom vale uma vez por pessoa, e este e-mail já usou.")
        elif coupon_held_here and coupon["uses"] + coupon_held >= coupon["max_uses"]:
            messages.append("Esse cupom já está reservado num pedido em aberto com este e-mail. Pague esse pedido pelo link "
                            "do e-mail de confirmação ou espere cerca de meia hora para a reserva acabar.")
        elif coupon["uses"] + coupon_held >= coupon["max_uses"]:
            messages.append("Esse cupom acabou de ser usado por outro pedido.")
    return messages


def _limited(coupon):
    return "max_uses" in coupon.keys() and coupon["max_uses"] is not None


OWN_ORDERS_KEY = "shop_open_orders"     # pedidos criados nesta sessão do navegador (prova de que são de quem está aqui)


def _remember_own_order(order_id):
    session[OWN_ORDERS_KEY] = (session.get(OWN_ORDERS_KEY, []) + [order_id])[-5:]


def _release_own_coupon_holds(db, email, coupon, user=None):
    """Quem refez o próprio pedido com um cupom de uso limitado: os pedidos anteriores ainda não pagos deixam de segurar
    o cupom. Só valem pedidos desta pessoa de verdade (da conta logada ou criados nesta sessão do navegador), porque o
    e-mail digitado no checkout não prova nada. Devolve as sessões da Stripe a encerrar depois da transação."""
    if not coupon or not _limited(coupon):
        return []
    mine = [i for i in session.get(OWN_ORDERS_KEY, []) if isinstance(i, str)][-5:]
    marks = ",".join("?" * len(mine)) or "''"
    rows = db.execute(f"""SELECT id, session_id FROM shop_orders WHERE lower(email)=lower(?) AND coupon=?
                          AND status='pending' AND method='stripe' AND (id IN ({marks}) OR (user_id IS NOT NULL AND user_id=?))""",
                      (email, coupon["code"], *mine, user["id"] if user else None)).fetchall()
    for row in rows:
        db.execute("UPDATE shop_orders SET status='cancelled', expired_at=? WHERE id=? AND status='pending'", (_now(), row["id"]))
    return [row["session_id"] for row in rows if row["session_id"]]


def _expire_sessions(session_ids):
    """Fecha na Stripe as sessões de pedidos substituídos, para ninguém pagar duas vezes com o mesmo cupom."""
    if not session_ids or not _stripe_ready():
        return
    from billing import StripeUnavailable, _stripe
    for sid in session_ids:
        try:
            _stripe(f"checkout/sessions/{sid}/expire", {})
        except StripeUnavailable:
            pass     # se a sessão já expirou ou foi paga, mark_paid avisa o dono do cupom usado a mais


# ───────────────────────── CEP e endereço salvo ─────────────────────────

def _saved_address(db, user):
    if not user:
        return None
    row = db.execute("SELECT * FROM shop_addresses WHERE user_id=?", (user["id"],)).fetchone()
    return dict(row) if row else None


_cep_cache = {}
_cep_hits = {}


def lookup_cep(cep):
    """Rua, bairro, cidade e estado de um CEP (ViaCEP, com a BrasilAPI de reserva). None se não achar."""
    cep = re.sub(r"\D", "", cep or "")
    if len(cep) != 8:
        return None
    hit = _cep_cache.get(cep)
    if hit and time.time() - hit[0] < 86400:
        return hit[1]
    found = None
    for url, parse in (
            (f"https://viacep.com.br/ws/{cep}/json/",
             lambda d: None if d.get("erro") else {"street": d.get("logradouro", ""), "district": d.get("bairro", ""),
                                                   "city": d.get("localidade", ""), "uf": d.get("uf", "")}),
            (f"https://brasilapi.com.br/api/cep/v2/{cep}",
             lambda d: {"street": d.get("street", ""), "district": d.get("neighborhood", ""),
                        "city": d.get("city", ""), "uf": d.get("state", "")} if d.get("city") else None)):
        try:
            response = requests.get(url, timeout=4, headers={"User-Agent": "bibliadebolso.com"})
            if response.status_code == 200:
                found = parse(response.json())
                if found:
                    break
        except (requests.RequestException, ValueError):
            continue
    if found:
        found = {k: str(v)[:120] for k, v in found.items()}
        if found["uf"].upper() not in UFS:
            found = None
    if found:
        if len(_cep_cache) >= 5000:          # teto de memória: recomeça em vez de crescer sem fim
            _cep_cache.clear()
        _cep_cache[cep] = (time.time(), found)
    return found


@bp.get("/loja/cep/<cep>")
def cep_lookup(cep):
    """Endereço pelo CEP, para o checkout abrir o formulário já preenchido."""
    cep = re.sub(r"\D", "", cep)
    if len(cep) != 8:
        return jsonify(error="CEP inválido."), 400
    ip = client_ip()
    now = time.time()
    hits = [t for t in _cep_hits.get(ip, []) if now - t < 600]
    if len(hits) >= 40:
        _cep_hits[ip] = hits
        return jsonify(error="Muitas consultas seguidas. Espere um instante."), 429
    hits.append(now)
    if len(_cep_hits) > 2000:
        _cep_hits.clear()
    _cep_hits[ip] = hits
    found = lookup_cep(cep)
    if not found:
        return jsonify(error="Não achamos esse CEP. Preencha o endereço à mão."), 404
    return jsonify(found)


@bp.post("/loja/endereco/apagar")
def address_delete():
    user = current_user()
    if user:
        db = get_db()
        with db:
            db.execute("DELETE FROM shop_addresses WHERE user_id=?", (user["id"],))
        flash("Endereço salvo apagado.")
    return redirect(url_for("shop.checkout"), code=303)


def _stripe_ready():
    from billing import _configured
    return _configured()


def _stripe_fields(order, lines):
    from billing import _origin
    origin = _origin()
    fields = {"mode": "payment", "client_reference_id": order["id"], "customer_email": order["email"],
              "success_url": f"{origin}/loja/retorno?order={order['id']}", "cancel_url": f"{origin}/loja/pedido/{order['id']}",
              "metadata[shop_order]": order["id"], "payment_intent_data[metadata][shop_order]": order["id"],
              "locale": "pt-BR", "expires_at": str(_now() + 31 * 60)}
    discount_left = order["discount"]
    base = order["subtotal"]
    for i, line in enumerate(lines):
        raw = line["unit"] * line["qty"]
        share = round(order["discount"] * raw / base) if base else 0
        share = min(share, discount_left)
        discount_left -= share
        amount = raw - share
        fields[f"line_items[{i}][quantity]"] = "1"
        fields[f"line_items[{i}][price_data][currency]"] = "brl"
        fields[f"line_items[{i}][price_data][unit_amount]"] = str(amount)
        label = line["name"] + (f" × {line['qty']}" if line["qty"] > 1 else "")
        fields[f"line_items[{i}][price_data][product_data][name]"] = label
    if order["shipping"] > 0:
        j = len(lines)
        fields[f"line_items[{j}][quantity]"] = "1"
        fields[f"line_items[{j}][price_data][currency]"] = "brl"
        fields[f"line_items[{j}][price_data][unit_amount]"] = str(order["shipping"])
        fields[f"line_items[{j}][price_data][product_data][name]"] = f"Frete para {order['uf']}"
    return fields


def _start_stripe(order_id):
    from billing import StripeUnavailable, _stripe
    db = get_db()
    order = db.execute("SELECT * FROM shop_orders WHERE id=?", (order_id,)).fetchone()
    try:
        if order["session_id"]:
            existing = _stripe("checkout/sessions/" + order["session_id"])
            if existing.get("status") == "open":
                return redirect(existing["url"], code=303)
            if existing.get("status") == "complete":
                return redirect(url_for("shop.returned", order=order_id), code=303)
        sess = _stripe("checkout/sessions", _stripe_fields(order, json.loads(order["items"])),
                       idem=f"shop-{order_id}-{int(time.time() // 600)}")
    except StripeUnavailable:
        flash("O pagamento está temporariamente indisponível. Tente novamente em instantes.")
        return redirect(url_for("shop.order", order_id=order_id), code=303)
    with db:
        db.execute("UPDATE shop_orders SET session_id=? WHERE id=?", (sess["id"], order_id))
    return redirect(sess["url"], code=303)


@bp.post("/loja/pedido/<order_id>/pagar")
@login_required(post_return=lambda order_id: url_for("shop.order", order_id=order_id))
def pay_again(order_id):
    db = get_db()
    order = db.execute("SELECT * FROM shop_orders WHERE id=?", (order_id,)).fetchone()
    if (order is None or order["status"] != "pending" or order["method"] != "stripe"
            or (order["user_id"] is not None and order["user_id"] != current_user()["id"])):
        abort(404)
    if (order["reserved_at"] or order["created"]) <= _now() - RESERVE_SECONDS:
        # A reserva de estoque e cupom deste pedido já venceu: confere de novo antes de abrir outro pagamento.
        import affiliates
        coupon = affiliates.get_coupon(order["coupon"]) if order["coupon"] else None
        db.execute("BEGIN IMMEDIATE")
        try:
            short = _unavailable(db, json.loads(order["items"]), coupon, order["email"], order_id)
            if not short:
                db.execute("UPDATE shop_orders SET reserved_at=? WHERE id=?", (_now(), order_id))
            db.commit()
        except Exception:
            db.rollback()
            raise
        if short:
            flash("Não deu para pagar este pedido agora. " + " ".join(short) + " Faça um novo pedido pela loja.")
            return redirect(url_for("shop.order", order_id=order_id), code=303)
    return _start_stripe(order_id)


@bp.get("/loja/retorno")
def returned():
    """Volta da Stripe. Se o webhook ainda não chegou, consulta a sessão uma vez."""
    from billing import StripeUnavailable, _stripe
    db = get_db()
    order_id = request.args.get("order", "")
    order = db.execute("SELECT * FROM shop_orders WHERE id=?", (order_id,)).fetchone()
    if order is None:
        abort(404)
    if order["status"] == "pending" and order["session_id"]:
        try:
            sess = _stripe("checkout/sessions/" + order["session_id"])
            if sess.get("payment_status") == "paid":
                db.execute("BEGIN IMMEDIATE")
                try:
                    mark_paid(db, order_id, _now())
                    db.commit()
                except Exception:
                    db.rollback()
                    raise
        except StripeUnavailable:
            pass
        order = db.execute("SELECT status FROM shop_orders WHERE id=?", (order_id,)).fetchone()
    if order is not None and order["status"] in ("paid", "preparing", "shipped", "delivered"):
        # Pedido pago: o carrinho, o frete guardado e o cupom já cumpriram o papel.
        for key in ("cart", "ship", "shop_coupon"):
            session.pop(key, None)
        user = current_user()
        if user:
            with db:
                db.execute("DELETE FROM shop_carts WHERE user_id=?", (user["id"],))
    return redirect(url_for("shop.order", order_id=order_id), code=303)


# ───────────────────────── Pedido do cliente ─────────────────────────

def _timeline(order):
    """Etapas do pedido para o cliente. 'now' marca a etapa em andamento."""
    status = order["status"]
    if status in ("cancelled", "refunded"):
        return [("Pedido feito", order["created"], ""), ("Pedido cancelado" if status == "cancelled" else "Pedido reembolsado", None, "now")]
    rank = {"pending": 0, "awaiting_pix": 0, "paid": 1, "preparing": 2, "shipped": 3, "delivered": 4}[status]
    steps = [("Pedido feito", order["created"], "Recebemos o seu pedido."),
             ("Pagamento confirmado", order["paid_at"], "Pagamento aprovado."),
             ("Em preparação", order["preparing_at"] or (order["paid_at"] if rank >= 2 else None), "Estamos separando e embalando o seu pedido."),
             ("Enviado", order["shipped_at"], "O pedido saiu com o código de rastreio abaixo."),
             ("Entregue", order["delivered_at"], "Pedido entregue.")]
    out = []
    for index, (label, stamp, text) in enumerate(steps):
        state = "done" if index < rank or (index == rank and index in (0, 4)) else ("now" if index == rank else "")
        if index == 0 and rank == 0:
            state = "now" if order["status"] in OPEN_STATUSES else "done"
        out.append((label, stamp, state, text))
    return out


def _eta_parts(priced):
    """(preparo, trânsito mínimo, trânsito máximo) em dias úteis, como o checkout mostrou ao cliente."""
    ship = priced.get("ship")
    if not ship:
        return (0, 0, 0)
    lead = max((p["lead_days"] for p, _ in priced["lines"]), default=0)
    return (setting_int("handling_days") + lead, max(0, ship[1] - lead), max(0, ship[2] - lead))


def add_business_days(stamp, days):
    """Data (em Brasília) depois de `days` dias úteis, contando de segunda a sexta. Feriados não entram na conta."""
    day = datetime.fromtimestamp(stamp, BRASILIA)
    while days > 0:
        day += timedelta(days=1)
        if day.weekday() < 5:
            days -= 1
    return day


def estimate(order, db=None):
    """Janela de entrega prevista em dias úteis, a partir do pagamento (ou da postagem). Devolve texto ou ''."""
    if order["status"] in ("cancelled", "refunded", "delivered", "pending", "awaiting_pix") or order["delivery"] == "retirada":
        return ""
    if not order["paid_at"]:
        return ""
    if order["eta_max"]:
        prep, low, high = order["eta_prep"], order["eta_min"], order["eta_max"]
    else:   # pedido de antes de o prazo ficar guardado: tabela por estado de hoje
        db = db or get_db()
        row = db.execute("SELECT days_min,days_max FROM shop_shipping WHERE uf=?", (order["uf"],)).fetchone()
        if not row:
            return ""
        lead = 0
        for line in json.loads(order["items"]):
            item = db.execute("SELECT lead_days FROM shop_products WHERE slug=?", (line["slug"],)).fetchone()
            lead = max(lead, item["lead_days"] if item else 0)
        prep, low, high = setting_int("handling_days") + lead, row["days_min"], row["days_max"]
    if order["shipped_at"]:
        start = order["shipped_at"]
    else:
        start = add_business_days(order["paid_at"], prep).timestamp()
    first, last = add_business_days(start, low), add_business_days(start, high)
    return f"{first:%d/%m} a {last:%d/%m}"


def tracking_url(order):
    if not order["tracking"]:
        return ""
    if order["me_label_id"]:
        import melhor_envio
        return melhor_envio.tracking_link(order["tracking"])
    return "https://rastreamento.correios.com.br/app/index.php?objeto=" + order["tracking"] if \
        order["carrier"].lower() in ("", "correios", "pac", "sedex") else ""


@bp.get("/loja/pedido/<order_id>")
def order(order_id):
    db = get_db()
    row = db.execute("SELECT * FROM shop_orders WHERE id=?", (order_id,)).fetchone()
    if row is None:
        abort(404)
    codes = db.execute("SELECT * FROM shop_nfc WHERE order_id=? ORDER BY idx", (order_id,)).fetchall()
    review = db.execute("SELECT * FROM shop_reviews WHERE order_id=?", (order_id,)).fetchone()
    return render_template("shop_order.html", o=row, items=json.loads(row["items"]), labels=STATUS_LABEL,
                           timeline=_timeline(row), eta=estimate(row, db), track=tracking_url(row), codes=codes, review=review,
                           pix_key=setting("pix_key"), pix_text=setting("pix_instructions"),
                           whatsapp=re.sub(r"\D", "", setting("whatsapp")), stripe_ready=_stripe_ready(),
                           pickup_text=setting("pickup_text"), base=_site_base(), support_email=_support_email())


def _site_base():
    from billing import _origin
    return _origin() or request.url_root.rstrip("/")


@bp.get("/loja/meus-pedidos")
@login_required
def my_orders():
    rows = get_db().execute("SELECT * FROM shop_orders WHERE user_id=? ORDER BY created DESC", (g.user["id"],)).fetchall()
    return render_template("shop_orders.html", orders=rows, labels=STATUS_LABEL)


@bp.post("/loja/pedido/<order_id>/avaliar")
def review(order_id):
    db = get_db()
    row = db.execute("SELECT * FROM shop_orders WHERE id=?", (order_id,)).fetchone()
    if row is None or row["status"] not in ("shipped", "delivered"):
        abort(404)
    rating = request.form.get("rating", type=int)
    body = _clean(request.form.get("body"), 600)
    if rating not in (1, 2, 3, 4, 5) or len(body) < 10:
        flash("Dê uma nota e escreva ao menos uma frase.")
        return redirect(url_for("shop.order", order_id=order_id), code=303)
    item = json.loads(row["items"])[0]
    product_row = db.execute("SELECT id FROM shop_products WHERE slug=?", (item["slug"],)).fetchone() \
        or db.execute("SELECT id FROM shop_products WHERE slug=?", (item.get("base") or item["slug"],)).fetchone()
    if product_row is None:              # o produto saiu da loja depois da compra
        flash("Este produto não está mais na loja, então não dá para avaliá-lo.")
        return redirect(url_for("shop.order", order_id=order_id), code=303)
    first = row["name"].split()[0]
    with db:
        db.execute("""INSERT OR IGNORE INTO shop_reviews(product_id,order_id,name,rating,body,created)
                      VALUES(?,?,?,?,?,?)""", (product_row["id"], order_id, first, rating, body, _now()))
    flash("Obrigado! Sua avaliação aparece depois de aprovada.", "toast")
    return redirect(url_for("shop.order", order_id=order_id), code=303)


# ───────────────────────── Pagamento confirmado ─────────────────────────

def _code():
    return "".join(secrets.choice(CODE_ALPHABET) for _ in range(8))


def mark_paid(db, order_id, stamp, revive=False):
    """Idempotente. Deve ser chamada dentro de uma transação aberta.
    revive=True: o dinheiro entrou na Stripe, então um pedido cancelado antes disso volta a valer."""
    allowed = "('pending','awaiting_pix','cancelled')" if revive else "('pending','awaiting_pix')"
    cursor = db.execute(f"""UPDATE shop_orders SET status='paid', paid_at=? WHERE id=? AND status IN {allowed}""",
                        (stamp, order_id))
    if not cursor.rowcount:
        return False
    order_row = db.execute("SELECT * FROM shop_orders WHERE id=?", (order_id,)).fetchone()
    index = 0
    alerts = []
    for line in json.loads(order_row["items"]):
        units = line["qty"] * max(1, line.get("pack", 1))
        base = line.get("base") or line["slug"]
        product = db.execute("SELECT name, stock FROM shop_products WHERE slug=?", (base,)).fetchone()
        if product is not None and product["stock"] < units:
            # O pagamento chegou (às vezes depois de a reserva vencer) e não há estoque para tudo: o dono precisa saber.
            alerts.append(f"Estoque insuficiente: {product['name']} tinha {product['stock']} e o pedido pede {units}")
        db.execute("UPDATE shop_products SET stock=max(stock-?,0) WHERE slug=?", (units, base))
        if line.get("nfc"):
            for _ in range(units):
                index += 1
                db.execute("INSERT INTO shop_nfc(code,order_id,idx) VALUES(?,?,?)", (_code(), order_id, index))
    if order_row["coupon"]:
        used = db.execute("SELECT uses, max_uses FROM coupons WHERE code=?", (order_row["coupon"],)).fetchone()
        if used is not None and used["max_uses"] is not None and used["uses"] >= used["max_uses"]:
            alerts.append(f"Cupom {order_row['coupon']} usado além do limite ({used['uses'] + 1} de {used['max_uses']})")
        db.execute("UPDATE coupons SET uses=uses+1 WHERE code=?", (order_row["coupon"],))
    if alerts:
        current_app.logger.warning("Pedido %s pago com alerta: %s", order_id, "; ".join(alerts))
        note = "; ".join(alerts)
        db.execute("UPDATE shop_orders SET internal_note=trim(internal_note || ' ' || ?) WHERE id=?", (note[:400], order_id))
    try:
        import affiliates
        affiliates.on_shop_paid(db, order_row, stamp)
    except Exception:  # comissão nunca pode impedir a confirmação do pedido
        current_app.logger.warning("Falha ao registrar comissão do pedido %s", order_id)
    try:
        import notify          # o aviso entra na fila na mesma transação do pagamento; quem envia é notify.flush()
        floor = setting_int("low_stock")
        low = alerts + [f"Estoque baixo: {r['name']} ({r['stock']})" for r in db.execute(
            "SELECT name,stock FROM shop_products WHERE active=1 AND stock<=?", (floor,))]
        notify.queue(db, "pedido_pago", notify.order_paid_text(order_row, low))
    except Exception:
        current_app.logger.warning("Falha ao enfileirar o aviso do pedido %s", order_id)
    return True


def on_session(db, obj, kind):
    """Chamado por billing._process_event para sessões criadas por esta loja."""
    order_id = (obj.get("metadata") or {}).get("shop_order")
    if not order_id:
        return False
    if kind == "checkout.session.completed" and obj.get("payment_status") == "paid":
        was = db.execute("SELECT status FROM shop_orders WHERE id=?", (order_id,)).fetchone()
        if was and was["status"] == "cancelled":
            current_app.logger.warning("Pagamento recebido para o pedido %s, que estava cancelado: o pedido foi reativado", order_id)
        if mark_paid(db, order_id, int(time.time()), revive=True):
            @after_this_request
            def _confirm(response):
                try:
                    flush_emails()      # o cliente recebe a confirmação na hora; a rotina agendada cobre eventuais falhas
                except Exception:
                    current_app.logger.warning("Falha ao enviar a confirmação do pedido %s", order_id)
                return response
    elif kind == "checkout.session.expired":
        db.execute("UPDATE shop_orders SET status='cancelled', expired_at=? WHERE id=? AND status='pending'",
                   (int(time.time()), order_id))
    return True


def apply_refund(db, row, stamp):
    """Marca o pedido como reembolsado, devolve o estoque, estorna a comissão e avisa o dono.

    Idempotente: só age em pedido pago. Serve ao botão do painel e ao aviso da Stripe,
    então um reembolso feito direto no painel da Stripe também chega ao pedido."""
    if not db.execute("UPDATE shop_orders SET status='refunded' WHERE id=? AND status IN ('paid','preparing','shipped','delivered')",
                      (row["id"],)).rowcount:
        return False
    for line in json.loads(row["items"]):
        db.execute("UPDATE shop_products SET stock=stock+? WHERE slug=?",
                   (line["qty"] * max(1, line.get("pack", 1)), line.get("base") or line["slug"]))
    try:
        import affiliates
        affiliates.on_shop_refund(db, row, stamp)
    except Exception:
        current_app.logger.warning("Falha ao estornar comissão do pedido %s", row["id"])
    _owner_notice(db, "pedido_reembolsado", f"↩️ Pedido #{row['number']} reembolsado · {_money(row['total'])}")
    return True


def _owner_notice(db, kind, text):
    try:
        import notify
        notify.queue(db, kind, text)
    except Exception:
        current_app.logger.warning("Falha ao enfileirar o aviso %s", kind)


def prepare_adjustment(db, obj, kind):
    """Acha o pedido da loja de um reembolso ou contestação. Consulta a Stripe,
    então billing._prepare_event chama esta função fora da transação.
    Devolve None quando não é da loja, ou {"shop_order": id, "refunded": centavos já reembolsados na cobrança}."""
    from billing import _stripe
    order_id = (obj.get("metadata") or {}).get("shop_order")
    intent = obj.get("payment_intent")
    intent = intent.get("id") if isinstance(intent, dict) else intent
    if not order_id and intent:
        # O checkout da loja grava shop_order nos metadados do PaymentIntent.
        order_id = (_stripe("payment_intents/" + intent).get("metadata") or {}).get("shop_order")
    if not (order_id and db.execute("SELECT 1 FROM shop_orders WHERE id=?", (order_id,)).fetchone()):
        return None
    refunded = 0
    charge = obj.get("charge")
    charge = charge.get("id") if isinstance(charge, dict) else charge
    if kind.startswith("refund.") and charge:
        # Vários reembolsos parciais podem somar o total. A cobrança traz a soma já reembolsada.
        refunded = int(_stripe("charges/" + charge).get("amount_refunded") or 0)
    return {"shop_order": order_id, "refunded": refunded}


def on_adjustment(db, order_id, obj, kind, stamp, refunded=0):
    """Chamado por billing._process_event, dentro da transação, para reembolsos e contestações da loja."""
    from billing import StripeUnavailable
    row = db.execute("SELECT * FROM shop_orders WHERE id=?", (order_id,)).fetchone()
    if row is None:
        return
    amount = int(obj.get("amount") or 0)
    if kind.startswith("refund."):
        # Reembolso pendente ou recusado não muda nada. Parcial só avisa: o pedido segue valendo.
        if obj.get("status") != "succeeded":
            return
        if row["status"] in ("pending", "awaiting_pix", "cancelled"):
            # O reembolso chegou antes da confirmação do pagamento. Pedimos à Stripe para
            # reenviar depois, em vez de esquecer o reembolso e marcar o pedido como pago.
            raise StripeUnavailable
        if max(amount, refunded) >= row["total"]:
            apply_refund(db, row, stamp)
        elif row["status"] != "refunded":
            # A Stripe pode mandar refund.created e depois refund.updated do mesmo reembolso
            # (por exemplo quando acrescenta o número do estorno). O dono recebe um aviso por reembolso.
            refund_id = obj.get("id") or ""
            seen = (row["refunds_seen"] or "").split()
            if refund_id in seen:
                return
            db.execute("UPDATE shop_orders SET refunds_seen=? WHERE id=?", (" ".join(seen + [refund_id]).strip(), order_id))
            _owner_notice(db, "pedido_reembolsado",
                          f"↩️ Reembolso parcial no pedido #{row['number']} · {_money(amount)} de {_money(row['total'])}. O pedido continua ativo.")
    elif kind == "charge.dispute.funds_withdrawn":
        when = datetime.fromtimestamp(stamp, timezone(timedelta(hours=-3))).strftime("%d/%m/%Y")
        note = f"Contestação aberta na Stripe em {when} ({_money(amount)})."
        if note not in (row["notes"] or ""):
            db.execute("UPDATE shop_orders SET notes=? WHERE id=?",
                       ((note + " " + (row["notes"] or "")).strip()[:500], order_id))
            _owner_notice(db, "pedido_contestado",
                          f"⚠️ Contestação no pedido #{row['number']} · {_money(amount)} saiu do saldo. "
                          "Confira o pedido antes de enviar e responda pelo painel da Stripe.")
    elif kind == "charge.dispute.funds_reinstated":
        _owner_notice(db, "pedido_contestado",
                      f"✅ Contestação do pedido #{row['number']} resolvida a favor da loja · {_money(amount)} voltou ao saldo.")


# ───────────────────────── E-mails ─────────────────────────

def _send_mail(to, subject, text):
    key, sender = os.environ.get("RESEND_API_KEY"), os.environ.get("PASSWORD_EMAIL_FROM")
    if not key or not sender or os.environ.get("HOMOLOGACAO") == "1":     # homologação não manda e-mail
        return False
    try:
        response = requests.post("https://api.resend.com/emails", headers={"Authorization": f"Bearer {key}"},
                                 json={"from": sender, "to": [to], "subject": subject, "text": text},
                                 timeout=(4, 10), allow_redirects=False)
        return response.status_code == 200
    except requests.RequestException:
        return False


def _items_text(order):
    lines = []
    for item in json.loads(order["items"]):
        pack = f" (lote de {item['pack']})" if item.get("pack", 1) > 1 else ""
        lines.append(f"  {item['qty']} × {item['name']}{pack} — {_money(item['unit'] * item['qty'])}")
    return "\n".join(lines)


def _address_text(order):
    if order["delivery"] == "retirada":
        return "Retirada em mãos (combinaremos pelo WhatsApp)."
    extra = f" · Referência: {order['reference']}" if order["reference"] else ""
    return (f"{order['street']}, {order['street_no']} {order['complement']} · {order['district']} · {order['city']}/{order['uf']} · CEP {order['cep']}{extra}")


def _support_email():
    return setting("seller_email") or setting("contact_email") or SELLER_FALLBACK_EMAIL


def _support_line(base):
    """Rodapé dos e-mails: onde acompanhar o pedido, onde falar com a loja e onde estão trocas e garantia."""
    email = _support_email()
    return (f"Acompanhar pedido: {base}/acompanhar\n"
            f"Dúvidas, troca ou garantia: {email} · {base}/loja/trocas-e-garantia")


def flush_emails():
    """Envia ao cliente a confirmação de compra e, quando houver, o código de rastreio. Cada e-mail sai uma única vez."""
    db = get_db()
    base = _site_base()
    sent = 0
    for o in db.execute("SELECT * FROM shop_orders WHERE status IN ('paid','preparing','shipped','delivered') AND mail_paid=0 LIMIT 20"):
        body = (f"Olá, {o['name'].split()[0]}!\n\nRecebemos o pagamento do pedido #{o['number']}. Obrigado pela compra!\n\n"
                f"Itens:\n{_items_text(o)}\n\nFrete: {'grátis' if not o['shipping'] else _money(o['shipping'])}\n"
                f"Total: {_money(o['total'])}\n\nEntrega em: {_address_text(o)}\n\n"
                f"Assim que o pedido for postado, enviaremos o código de rastreio por e-mail.\n"
                f"Acompanhe a qualquer momento: {base}/loja/pedido/{o['id']}\n\n{_support_line(base)}\n\nBíblia de Bolso")
        if _send_mail(o["email"], f"Compra confirmada · pedido #{o['number']}", body):
            with db:
                db.execute("UPDATE shop_orders SET mail_paid=1 WHERE id=?", (o["id"],))
            sent += 1
    for o in db.execute("SELECT * FROM shop_orders WHERE status IN ('shipped','delivered') AND mail_shipped=0 AND tracking!='' LIMIT 20"):
        link = tracking_url(o)
        body = (f"Olá, {o['name'].split()[0]}! Seu pedido #{o['number']} foi postado.\n\n"
                f"Transportadora: {o['carrier'] or 'Correios'}\nCódigo de rastreio: {o['tracking']}"
                + (f"\nRastrear: {link}" if link else "") +
                f"\n\nPrevisão e detalhes: {base}/loja/pedido/{o['id']}\n\n{_support_line(base)}\n\nBíblia de Bolso")
        if _send_mail(o["email"], f"Pedido #{o['number']} a caminho · código de rastreio", body):
            with db:
                db.execute("UPDATE shop_orders SET mail_shipped=1, mail_tracking_at=? WHERE id=?", (_now(), o["id"]))
            sent += 1
    try:
        import notify
        notify.flush(db)       # avisos do dono por WhatsApp saem junto, com a mesma rotina
    except Exception:
        current_app.logger.warning("Falha ao enviar os avisos por WhatsApp.")
    return sent


def remind_abandoned(hours=1):
    """Lembra quem começou a pagar e não terminou. Um lembrete por pessoa a cada carrinho, no máximo.

    A sessão da Stripe expira em cerca de meia hora e o pedido vira 'cancelled' (com expired_at).
    Por isso o lembrete também vale para esses pedidos, mas nunca para um cancelamento feito no painel
    nem para quem comprou depois."""
    db = get_db()
    base = _site_base()
    cutoff = _now() - hours * 3600
    since = _now() - 3 * 86400
    sent = 0
    done = set()
    code = setting("abandon_coupon")
    rows = db.execute("""SELECT * FROM shop_orders o WHERE o.reminded=0 AND o.created<? AND o.created>?
                           AND (o.status='pending' OR (o.status='cancelled' AND o.expired_at IS NOT NULL))
                           AND NOT EXISTS (SELECT 1 FROM shop_orders p WHERE lower(p.email)=lower(o.email) AND p.created>=o.created
                                           AND p.status IN ('awaiting_pix','paid','preparing','shipped','delivered'))
                           ORDER BY o.created DESC LIMIT 20""", (cutoff, since)).fetchall()
    for o in rows:
        email = o["email"].lower()
        if email in done:
            continue
        done.add(email)
        extra = f"\n\nUse o cupom {code} no carrinho para ganhar um desconto." if code else ""
        body = (f"Olá, {o['name'].split()[0]}! Você separou a Bíblia NFC, mas o pagamento não foi concluído.\n\n"
                f"Os itens continuam esperando por você. É só voltar ao carrinho: {base}/loja/pedido/{o['id']}/retomar{extra}\n\n"
                f"{_support_line(base)}\n\nBíblia de Bolso")
        if _send_mail(o["email"], "Sua Bíblia NFC ficou no carrinho", body):
            with db:
                # Marca todas as tentativas recentes desta pessoa, para ela receber um lembrete só.
                db.execute("""UPDATE shop_orders SET reminded=1 WHERE lower(email)=? AND created>?
                              AND status IN ('pending','cancelled')""", (email, since))
            sent += 1
    return sent


@bp.get("/loja/pedido/<order_id>/retomar")
def resume(order_id):
    """Link do lembrete: põe de volta no carrinho os itens de um pedido que não foi pago."""
    db = get_db()
    row = db.execute("SELECT items,status FROM shop_orders WHERE id=?", (order_id,)).fetchone()
    if row is None:
        abort(404)
    if row["status"] not in ("pending", "cancelled"):
        return redirect(url_for("shop.order", order_id=order_id), code=303)
    prime(db)
    cart = dict(_cart())
    missing = False
    for line in json.loads(row["items"]):
        product_row = _snap()["by_slug"].get(line.get("slug"))
        if product_row is None or not product_row["active"]:
            missing = True
            continue
        qty = min(product_row["max_qty"], max(product_row["min_qty"], int(line.get("qty") or 1)),
                  max(available(db, product_row), 0))
        if qty > 0:
            cart[line["slug"]] = qty
        else:
            missing = True
    session["cart"] = cart
    _persist_cart(db)
    if missing:
        flash("Algum item do seu pedido acabou ou mudou. Confira o carrinho antes de pagar.")
    return redirect(url_for("shop.cart"), code=303)


@bp.get("/loja/tarefas")
def scheduled_tasks():
    """Chamada por um agendador (cron), com o cabeçalho X-Cron-Token. Envia e-mails e lembretes."""
    require_cron_token()
    result = dict(emails=flush_emails(), reminders=remind_abandoned())
    try:                                    # avisos da comunidade por e-mail, no mesmo agendador
        import social_mail
        result["comunidade"] = social_mail.flush()
    except Exception:                       # a loja não para por causa da comunidade
        current_app.logger.warning("Falha ao enviar os avisos da comunidade por e-mail.")
    try:                                    # lembrete um dia antes dos eventos confirmados
        import events
        result["eventos"] = events.flush_reminders()
    except Exception:
        current_app.logger.warning("Falha ao enviar os lembretes de eventos.")
    try:                                    # campanhas de arrecadação agendadas cuja hora de abrir chegou
        import fund_states
        result["campanhas"] = fund_states.tick(get_db())
    except Exception:
        current_app.logger.warning("Falha ao abrir as campanhas agendadas.")
    try:                                    # moderação das campanhas: pausa automática (Stripe, contas atrasadas), reembolsos forçados
        import fund_moderation              # e o prazo de correção vencido. Antes das contribuições, que expiram as sessões.
        result["moderacao"] = fund_moderation.tick(get_db())
    except Exception:
        current_app.logger.warning("Falha na moderação das campanhas.")
    try:                                    # encerramento das campanhas: prazo vencido e meta batida com "encerrar" (etapa 17).
        import fund_close                   # Antes das contribuições, que expiram as sessões das que encerraram.
        result["encerramentos"] = fund_close.tick(get_db())
    except Exception:
        current_app.logger.warning("Falha ao encerrar as campanhas.")
    try:                                    # contribuições: sessões de campanhas que pararam de receber e recibos atrasados
        import fund_give
        result["contribuicoes"] = fund_give.tick(get_db())
    except Exception:
        current_app.logger.warning("Falha ao conferir as contribuições abertas.")
    try:                                    # conciliação com o extrato da Stripe das igrejas (uma vez por dia, a partir das 06:00).
        # Antes dos reembolsos, que mandam a fila de e-mails (o aviso de saque com falha sai na mesma rodada).
        import fund_recon
        result["conciliacao"] = fund_recon.tick(get_db())
    except Exception:
        current_app.logger.warning("Falha na conciliação das contas das igrejas.")
    try:                                    # reembolsos: pedidos sem resposta no prazo, avisos e a taxa que volta para a igreja
        import fund_refunds
        result["reembolsos"] = fund_refunds.tick(get_db())
    except Exception:
        current_app.logger.warning("Falha ao conferir os reembolsos e as contestações.")
    try:                                    # avisos das campanhas: reta final e o resumo de ontem para a tesouraria
        import fund_notices
        result["avisos_campanhas"] = fund_notices.tick(get_db())
    except Exception:
        current_app.logger.warning("Falha ao mandar os avisos das campanhas.")
    try:                                    # prestação de contas: concluir, avisos de prazo e o atraso além da tolerância
        import fund_proofs
        result["contas"] = fund_proofs.tick(get_db())
    except Exception:
        current_app.logger.warning("Falha ao conferir as prestações de contas.")
    try:                                    # lembrete diário de oração (quem marcou a hora no diário)
        import prayer_personal
        result["oracao"] = prayer_personal.flush_reminders()
    except Exception:
        current_app.logger.warning("Falha ao enviar os lembretes de oração.")
    try:                                    # versículo do dia por e-mail (quem marcou a hora em Privacidade)
        import verse_mail
        result["versiculo"] = verse_mail.flush()
    except Exception:
        current_app.logger.warning("Falha ao enviar o versículo do dia por e-mail.")
    try:                                    # o mesmo versículo por WhatsApp (só com VERSE_WHATSAPP=1 e o modelo aprovado)
        import verse_mail
        result["versiculo_whatsapp"] = verse_mail.flush_whatsapp()
    except Exception:
        current_app.logger.warning("Falha ao enviar o versículo do dia por WhatsApp.")
    try:                                    # páginas de datas cristãs que abriram hoje (já estão no mapa do site)
        import datas_cristas
        result["datas_cristas"] = [url_for("journey.theme", slug=slug) for slug in datas_cristas.became_published()]
    except Exception:
        current_app.logger.warning("Falha ao listar as páginas de datas cristãs.")
    try:                                    # páginas novas ou mudadas para o Bing e os outros buscadores do IndexNow
        import indexnow                     # (uma vez por dia, só na produção; o Google não usa o IndexNow)
        result["indexnow"] = indexnow.run(get_db())
    except Exception:
        current_app.logger.warning("Falha ao avisar o IndexNow.")
    try:                                    # lembrete para voltar à leitura (só quem ligou em Privacidade)
        import reading_reminder
        result["lembrete_leitura"] = reading_reminder.flush()
    except Exception:
        current_app.logger.warning("Falha ao enviar o lembrete de leitura por e-mail.")
    try:                                    # cartão (imagem) do versículo do dia já desenhado, para ninguém esperar; não envia nada
        import verse_card
        result["cartao_do_dia"] = verse_card.prerender_daily()
    except Exception:
        current_app.logger.warning("Falha ao preparar o cartão do versículo do dia.")
    try:                                    # dica do dia da conta oficial @bibliadebolso (no máximo uma por dia)
        import official
        result["oficial"] = official.flush()
    except Exception:
        current_app.logger.warning("Falha ao publicar a dica do dia da conta oficial.")
    wanted = request.args.get("relatorio")
    if wanted == "1" or (wanted == "auto" and _report_due()):
        import notify
        health = _sitemap_health(result)
        result["relatorio"], error = notify.send_now(notify.report(get_db(), _live(), now=_brt_today(),
                                                                   sitemap_health=health))
        if result["relatorio"]:
            _mark_report_sent()
        else:       # só no registro do servidor: a resposta aparece no log público do GitHub
            current_app.logger.warning("Relatório diário não saiu pelo WhatsApp: %s", error)
    return jsonify(result)


REPORT_HOUR = 8         # o relatório do dia sai na primeira rotina a partir das 8h de Brasília


def _brt_today():
    return datetime.now(BRASILIA)


def _report_due():
    """Com ?relatorio=auto, o relatório sai uma vez por dia, na primeira rotina depois das 8h de Brasília.
    O GitHub atrasa ou pula horários do agendador, então não dá para contar com uma chamada exata às 8h."""
    now = _brt_today()
    if now.hour < REPORT_HOUR:
        return False
    row = get_db().execute("SELECT value FROM shop_settings WHERE key='report_last_day'").fetchone()
    return not row or row["value"] != now.date().isoformat()


def _sitemap_health(result):
    """Às segundas o relatório traz a saúde do mapa do site (seo.check_sitemap, ~20 s de páginas abertas por dentro).
    Só roda no agendador e com o WhatsApp configurado; se o envio falhar, a rotina seguinte do mesmo dia reaproveita o
    resultado em vez de conferir tudo de novo. Uma falha aqui nunca segura o relatório."""
    import notify
    today = _brt_today()
    if today.weekday() != 0 or not notify.configured():
        return None
    cache = current_app.extensions.setdefault("sitemap_health", {})
    day = today.date().isoformat()
    if cache.get("day") != day:
        try:
            import seo
            cache.update(day=day, health=seo.check_sitemap())
        except Exception as error:
            current_app.logger.warning("Falha ao conferir o mapa do site: %s", type(error).__name__)
            return {"error": type(error).__name__}
    health = cache["health"]
    # Só números na resposta: ela aparece no log público do GitHub.
    result["mapa_do_site"] = {"conferidas": health["checked"], "problemas": len(health["problems"]),
                              "segundos": health["seconds"]}
    return health


def _mark_report_sent():
    db = get_db()
    with db:
        db.execute("INSERT INTO shop_settings(key,value) VALUES('report_last_day',?) "
                   "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (_brt_today().date().isoformat(),))


# ───────────────────────── Atacado e acompanhamento ─────────────────────────

@bp.get("/loja/atacado")
def wholesale():
    db = get_db()
    prime(db)
    lots = []
    for row in (r for r in _snap()["products"] if r["active"] and r["kind"] == "lote"):
        item = dict(row)
        item["tier_list"] = parse_tiers(row["tiers"]) or [(row["min_qty"], row["price_cents"])]
        item["available"] = available(db, row)
        item["units"] = max(1, row["pack_qty"])
        lots.append(item)
    return render_template("shop_wholesale.html", lots=lots, images=product_images, free_at=setting_int("free_shipping_cents"),
                           whatsapp=re.sub(r"\D", "", setting("whatsapp")), handling=setting_int("handling_days"))


_track_hits = {}
TRACK_TRIES_SESSION, TRACK_TRIES_IP = 8, 20    # por 10 minutos; o limite por IP pega quem apaga o cookie a cada tentativa


@bp.route("/acompanhar", methods=["GET", "POST"])
def track():
    """Consulta pública: número do pedido + e-mail usado na compra. Limita tentativas por sessão e por IP."""
    found = None
    if request.method == "POST":
        now = _now()
        attempts = [t for t in session.get("track_tries", []) if t > now - 600]
        ip = client_ip()
        hits = [t for t in _track_hits.get(ip, []) if t > now - 600]
        if len(attempts) >= TRACK_TRIES_SESSION or len(hits) >= TRACK_TRIES_IP:
            _track_hits[ip] = hits
            flash("Muitas tentativas. Aguarde alguns minutos e tente de novo.")
            return render_template("shop_track.html"), 429
        session["track_tries"] = attempts + [now]
        if len(_track_hits) > 2000:
            _track_hits.clear()
        _track_hits[ip] = hits + [now]
        number = re.sub(r"\D", "", request.form.get("number", ""))[:9]
        email = request.form.get("email", "").strip().lower()
        row = get_db().execute("SELECT id FROM shop_orders WHERE number=? AND lower(email)=?", (int(number or 0), email)).fetchone()
        if row:
            return redirect(url_for("shop.order", order_id=row["id"]), code=303)
        flash("Não encontramos um pedido com esse número e e-mail. Confira os dados do e-mail de confirmação.")
    return render_template("shop_track.html", found=found)


# ───────────────────────── NFC ─────────────────────────

@bp.get("/n/<code>")
def nfc_tap(code):
    """Endereço gravado na tag. Registra o toque e abre o Versículo do dia."""
    code = code.upper()
    db = get_db()
    row = db.execute("SELECT * FROM shop_nfc WHERE code=?", (code,)).fetchone()
    if row is None:
        return redirect(url_for("journey.hoje"), code=302)
    user = current_user()
    with db:
        db.execute("UPDATE shop_nfc SET taps=taps+1,last_tap=?,user_id=coalesce(user_id,?) WHERE code=?",
                   (_now(), user["id"] if user else None, code))
    if user:
        import journey
        journey.award("nfc", code, 5, "Toque no chaveiro")
    return redirect(url_for("journey.hoje", nfc=1), code=302)


# ───────────────────────── Administração ─────────────────────────

def _money(cents):
    return f"R$ {cents / 100:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


@bp.get("/ademir/loja")
@admin_required
def admin_home():
    db = get_db()
    status = request.args.get("status", "")
    live = _live()
    sql = "SELECT * FROM shop_orders WHERE livemode=?" + (" AND status=?" if status in STATUS_LABEL else "") + " ORDER BY created DESC LIMIT 200"
    orders = db.execute(sql, (live, status) if status in STATUS_LABEL else (live,)).fetchall()
    stats = {r["status"]: r for r in db.execute(
        "SELECT status,count(*) n,coalesce(sum(total),0) t FROM shop_orders WHERE livemode=? GROUP BY status", (live,))}
    revenue = sum(r["t"] for s, r in stats.items() if s in ("paid", "preparing", "shipped", "delivered"))
    products = db.execute("SELECT * FROM shop_products ORDER BY sort,id").fetchall()
    return render_template("admin_shop.html", orders=orders, stats=stats, labels=STATUS_LABEL, status=status,
                           revenue=revenue, products=products, live=bool(live), money=_money,
                           low=setting_int("low_stock"), pending_reviews=db.execute(
                               "SELECT count(*) FROM shop_reviews WHERE status='pending'").fetchone()[0])


@bp.route("/ademir/loja/pedidos/<order_id>", methods=["GET", "POST"])
@admin_required
def admin_order(order_id):
    db = get_db()
    row = db.execute("SELECT * FROM shop_orders WHERE id=?", (order_id,)).fetchone()
    if row is None:
        abort(404)
    if request.method == "POST":
        action = request.form.get("action")
        now = _now()
        if action == "reembolsar_stripe":
            if row["status"] not in ("paid", "preparing", "shipped", "delivered") or row["method"] != "stripe" or not row["session_id"]:
                flash("Este pedido não tem pagamento na Stripe para reembolsar.")
                return redirect(url_for("shop.admin_order", order_id=order_id), code=303)
            from billing import StripeUnavailable, _stripe
            try:
                intent = (_stripe("checkout/sessions/" + row["session_id"]).get("payment_intent") or "")
                if not intent:
                    raise StripeUnavailable
                _stripe("refunds", {"payment_intent": intent, "reason": "requested_by_customer",
                                    "metadata[shop_order]": order_id}, idem=f"shop-refund-{order_id}")
            except StripeUnavailable:
                flash("Não consegui reembolsar na Stripe agora. Nada foi alterado no pedido; confira no painel da Stripe e tente de novo.")
                return redirect(url_for("shop.admin_order", order_id=order_id), code=303)
            action = "reembolsar"            # o dinheiro já voltou: registra no pedido, devolve ao estoque e estorna a comissão
        db.execute("BEGIN IMMEDIATE")
        try:
            if action == "pago":
                mark_paid(db, order_id, now)
            elif action == "preparar":
                db.execute("UPDATE shop_orders SET status='preparing', preparing_at=? WHERE id=? AND status='paid'", (now, order_id))
            elif action == "enviar":
                db.execute("""UPDATE shop_orders SET status='shipped',shipped_at=?,carrier=?,tracking=?,mail_shipped=0
                              WHERE id=? AND status IN ('paid','preparing','shipped')""",
                           (now, _clean(request.form.get("carrier"), 30) or "Correios",
                            _clean(request.form.get("tracking"), 40).upper(), order_id))
            elif action in ("me_comprar", "me_rastrear", "me_etiqueta"):
                db.commit()
                return _me_action(db, row, action)
            elif action == "entregue":
                db.execute("UPDATE shop_orders SET status='delivered',delivered_at=? WHERE id=? AND status='shipped'", (now, order_id))
            elif action == "cancelar":
                db.execute("UPDATE shop_orders SET status='cancelled' WHERE id=? AND status IN ('pending','awaiting_pix')", (order_id,))
            elif action in ("reembolsar", "reembolso_manual"):
                apply_refund(db, row, now)
            elif action == "nota":
                db.execute("UPDATE shop_orders SET notes=? WHERE id=?", (_clean(request.form.get("notes"), 500), order_id))
            db.commit()
        except Exception:
            db.rollback()
            raise
        flush_emails()
        flash("Pedido atualizado.", "toast")
        return redirect(url_for("shop.admin_order", order_id=order_id), code=303)
    codes = db.execute("SELECT * FROM shop_nfc WHERE order_id=? ORDER BY idx", (order_id,)).fetchall()
    return render_template("admin_shop_order.html", o=row, items=json.loads(row["items"]), labels=STATUS_LABEL,
                           codes=codes, base=_site_base(), money=_money, track=tracking_url(row),
                           me=_me_state(row))


def _me_state(row):
    """O que o painel mostra sobre a etiqueta deste pedido."""
    import melhor_envio
    if row["delivery"] == "retirada":
        return None
    settings = _me_settings()
    return {"configured": melhor_envio.configured(), "env": melhor_envio.environment(),
            "missing": melhor_envio.missing_sender(settings), "service": row["me_service"],
            "label": row["me_label_id"] if not label_step(row) else "", "status": row["me_status"], "cost": row["me_cost_cents"],
            "step": label_step(row),
            "can_buy": row["status"] in ("paid", "preparing") and (not row["me_label_id"] or bool(label_step(row)))}


def _order_lines_for_label(db, row):
    lines = json.loads(row["items"])
    prepared, entries = [], []
    for line in lines:
        product = db.execute("SELECT weight_g,pack_qty FROM shop_products WHERE slug=?", (line["slug"],)).fetchone()
        weight = product["weight_g"] if product else 0
        units = line["qty"] * max(1, line.get("pack", 1))
        entries.append((weight, units))
        prepared.append({"name": line["name"], "qty": line["qty"], "unit": line["unit"]})
    return prepared, entries


def _me_action(db, row, action):
    """Compra a etiqueta, devolve o link de impressão ou puxa o rastreio. Mensagens claras, nada de estourar."""
    import melhor_envio
    order_id = row["id"]
    back = redirect(url_for("shop.admin_order", order_id=order_id), code=303)
    try:
        if action == "me_comprar":
            if (row["me_label_id"] and not label_step(row)) or row["status"] not in ("paid", "preparing"):
                flash("Este pedido não pode comprar etiqueta agora.")
                return back
            settings = _me_settings()
            missing = melhor_envio.missing_sender(settings)
            if missing:
                flash("Falta preencher em Configuração da loja: " + ", ".join(missing) + ".")
                return back
            if not row["me_service"]:
                flash("Este pedido foi feito sem cotação do Melhor Envio. Registre o envio manualmente.")
                return back
            document = clean_document(row["document"] or request.form.get("document", ""))
            if len(document) not in (11, 14):
                flash("Informe o CPF ou CNPJ do destinatário (a transportadora exige).")
                return back
            _buy_label_steps(db, row, document, settings)
            flash("Etiqueta comprada e gerada. Agora é só imprimir.", "toast")
        elif action == "me_etiqueta":
            if not row["me_label_id"] or label_step(row):
                flash("Ainda não há etiqueta neste pedido.")
                return back
            return redirect(melhor_envio.label_url(row["me_label_id"]), code=303)
        else:
            sync_tracking(db, row)
            flash("Rastreio atualizado.", "toast")
    except melhor_envio.MelhorEnvioError as exc:
        now_row = db.execute("SELECT me_label_id, me_status FROM shop_orders WHERE id=?", (order_id,)).fetchone()
        hint = {"carrinho": " A etiqueta já foi criada e ainda não foi paga.",
                "paga": " A etiqueta já foi paga; falta só gerar."}.get(label_step(now_row) if now_row else "", "")
        flash("Melhor Envio: " + str(exc) + hint + (" Toque em Continuar a compra para seguir com a mesma etiqueta, sem cobrar de novo." if hint else ""))
    return back


STEP_PREFIX = "etapa:"      # me_status enquanto a compra da etiqueta não terminou: etapa:carrinho ou etapa:paga


def label_step(row):
    """Em que passo parou a compra da etiqueta: 'carrinho' (criada, falta pagar), 'paga' (falta gerar) ou '' (terminou)."""
    status = row["me_status"] or ""
    return status[len(STEP_PREFIX):] if row["me_label_id"] and status.startswith(STEP_PREFIX) else ""


def _buy_label_steps(db, row, document, settings):
    """Compra a etiqueta em três passos e grava cada um assim que dá certo (carrinho → pagamento → geração).

    Se o Melhor Envio falhar no meio (saldo insuficiente, demora, erro na geração), o pedido guarda a etiqueta já criada.
    Tocar de novo continua DA MESMA etiqueta: nunca cria e paga uma segunda pelo mesmo pedido."""
    import melhor_envio
    order_id = row["id"]
    label, step = row["me_label_id"], label_step(row)
    if not label:
        lines, entries = _order_lines_for_label(db, row)
        added = melhor_envio.label_cart(row, lines, _box_for(entries), row["me_service"], document, settings)
        label, step = added["id"], "carrinho"
        with db:
            db.execute("UPDATE shop_orders SET me_label_id=?, me_status=?, me_cost_cents=?, document=? WHERE id=?",
                       (label, STEP_PREFIX + step, added["price"], document, order_id))
    if step == "carrinho":
        # Numa nova tentativa, a resposta do pagamento anterior pode ter se perdido com o dinheiro já debitado: confere antes.
        if not (row["me_label_id"] and melhor_envio.label_paid(label)):
            melhor_envio.label_pay(label)
        step = "paga"
        with db:
            db.execute("UPDATE shop_orders SET me_status=? WHERE id=?", (STEP_PREFIX + step, order_id))
    melhor_envio.label_generate(label)
    with db:
        db.execute("UPDATE shop_orders SET me_status='generated' WHERE id=?", (order_id,))


def sync_tracking(db, row):
    """Lê o rastreio da etiqueta e, quando há código, marca o pedido como enviado (e depois entregue)."""
    import melhor_envio
    info = melhor_envio.tracking([row["me_label_id"]]).get(row["me_label_id"]) or {}
    return apply_tracking(db, row["id"], info.get("tracking") or "", str(info.get("status") or ""),
                          delivered=bool(info.get("delivered_at")))


def apply_tracking(db, order_id, code, status, delivered=False):
    now = _now()
    code = re.sub(r"[^0-9A-Za-z]", "", code or "").upper()[:40]
    with db:
        if status or code:
            # Enquanto a compra da etiqueta não termina, o passo gravado vale mais que um aviso genérico (o painel
            # continua dele). Mas um aviso de que a etiqueta já foi gerada ou postada, ou um código de rastreio, mostra
            # que a compra terminou pelo próprio Melhor Envio: aí o passo sai e o painel volta a mostrar a etiqueta.
            done = bool(code) or status in ("generated", "posted", "delivered", "undelivered")
            db.execute("UPDATE shop_orders SET me_status=? WHERE id=? AND (me_status NOT LIKE 'etapa:%' OR ?)",
                       ((status or "posted")[:30], order_id, done))
            if status == "released":
                db.execute("UPDATE shop_orders SET me_status='etapa:paga' WHERE id=? AND me_status='etapa:carrinho'", (order_id,))
        if code:
            db.execute("""UPDATE shop_orders SET status='shipped', shipped_at=coalesce(shipped_at,?), tracking=?,
                          carrier=CASE WHEN carrier='' THEN 'Melhor Envio' ELSE carrier END,
                          mail_shipped=CASE WHEN tracking=? THEN mail_shipped ELSE 0 END
                          WHERE id=? AND status IN ('paid','preparing','shipped')""", (now, code, code, order_id))
        if delivered:
            db.execute("UPDATE shop_orders SET status='delivered', delivered_at=? WHERE id=? AND status='shipped'", (now, order_id))
    return code


@bp.post("/loja/webhook/melhorenvio")
def melhor_envio_webhook():
    """Avisos do Melhor Envio (postado, entregue…). Só vale com a assinatura X-ME-Signature correta."""
    import melhor_envio
    body = request.get_data()
    signed = melhor_envio.valid_signature(body, request.headers.get("X-ME-Signature", ""))
    payload = request.get_json(silent=True, force=True)
    payload = payload if isinstance(payload, dict) else {}
    data = payload.get("data") if isinstance(payload.get("data"), dict) else payload
    label_id = str(data.get("id") or data.get("order_id") or "")
    event = str(payload.get("event") or "")
    db = get_db()
    row = db.execute("SELECT * FROM shop_orders WHERE me_label_id=?", (label_id,)).fetchone() if label_id else None
    if not signed:
        # O teste feito ao cadastrar a URL no Melhor Envio não toca em nenhum pedido: responde 200 sem fazer nada.
        # Já um aviso sem assinatura válida sobre um pedido nosso é recusado (e fica no log).
        if row is not None:
            current_app.logger.warning("Aviso do Melhor Envio recusado: assinatura inválida (pedido %s)", row["id"])
            return jsonify(error="assinatura inválida"), 401
        return jsonify(ok=True, ignored=True)
    if row is None:
        return jsonify(ok=True)
    delivered = event == "order.delivered"
    code = str(data.get("tracking") or "")
    if event in ("order.posted", "order.delivered") and not code:
        try:
            code = (melhor_envio.tracking([label_id]).get(label_id) or {}).get("tracking") or ""
        except melhor_envio.MelhorEnvioError:
            code = ""
    apply_tracking(db, row["id"], code, event.replace("order.", ""), delivered=delivered)
    try:
        flush_emails()
    except Exception:
        current_app.logger.warning("Falha ao enviar e-mails do pedido %s", row["id"])
    return jsonify(ok=True)


@bp.get("/ademir/loja/nfc.csv")
@admin_required
def admin_nfc_csv():
    """Lista de códigos e endereços para gravar nas tags."""
    base = _site_base()
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["pedido", "unidade", "codigo", "url", "toques"])
    for r in get_db().execute("""SELECT o.number,n.idx,n.code,n.taps FROM shop_nfc n JOIN shop_orders o ON o.id=n.order_id
                                 ORDER BY o.number,n.idx"""):
        writer.writerow([r["number"], r["idx"], r["code"], f"{base}/n/{r['code']}", r["taps"]])
    return Response(buf.getvalue(), mimetype="text/csv",
                    headers={"Content-Disposition": "attachment; filename=nfc-codigos.csv"})


@bp.get("/ademir/loja/pedidos.csv")
@admin_required
def admin_orders_csv():
    def safe(v):                                           # =, +, -, @ no começo viram fórmula na planilha
        t = str(v if v is not None else "")
        return "'" + t if t[:1] in "=+-@\t\r" else t
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["numero", "data", "status", "nome", "email", "telefone", "cep", "endereco", "cidade", "uf",
                     "itens", "total", "rastreio"])
    for o in get_db().execute("SELECT * FROM shop_orders ORDER BY number DESC"):
        items = "; ".join(f"{i['qty']}x {i['name']}" for i in json.loads(o["items"]))
        when = datetime.fromtimestamp(o["created"], BRASILIA).strftime("%Y-%m-%d %H:%M")
        writer.writerow([o["number"], when, o["status"], safe(o["name"]), safe(o["email"]), safe(o["phone"]), o["cep"],
                         safe(f"{o['street']}, {o['street_no']} {o['complement']} - {o['district']}"), safe(o["city"]), safe(o["uf"]),
                         safe(items), o["total"] / 100, safe(o["tracking"])])
    return Response(buf.getvalue(), mimetype="text/csv",
                    headers={"Content-Disposition": "attachment; filename=pedidos.csv"})


@bp.route("/ademir/loja/configuracao", methods=["GET", "POST"])
@admin_required
def admin_config():
    db = get_db()
    if request.method == "POST":
        form = request.form

        def to_cents(text):
            return str(int(round(float((text or "0").replace(",", ".")) * 100)))

        with db:
            for key in DEFAULT_SETTINGS:
                if key in ("pickup_enabled", "me_enabled", "me_insure"):
                    value = "1" if form.get(key) else "0"
                elif key in ("me_origin_cep", "me_from_document", "me_from_phone"):
                    value = re.sub(r"\D", "", form.get(key, ""))[:20]
                elif key == "me_services":
                    value = ",".join(re.findall(r"\d+", form.get(key, "")))[:60]
                elif key not in form:
                    continue
                elif key.endswith("_cents"):
                    value = to_cents(form[key])
                elif key.endswith(("_pct", "_days", "_min")) or key == "low_stock":
                    value = str(max(0, int(float((form[key] or "0").replace(",", ".")))))
                else:
                    value = form[key].strip()[:400]
                db.execute("INSERT INTO shop_settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                           (key, value))
            for uf in UFS:
                if f"ship_{uf}" in form:
                    db.execute("UPDATE shop_shipping SET price_cents=?,days_min=?,days_max=? WHERE uf=?",
                               (int(to_cents(form[f"ship_{uf}"])), form.get(f"min_{uf}", type=int) or 1,
                                form.get(f"max_{uf}", type=int) or 1, uf))
        flash("Configurações salvas.", "toast")
        return redirect(url_for("shop.admin_config"), code=303)
    settings = {k: setting(k) for k in DEFAULT_SETTINGS}
    ship = {r["uf"]: r for r in db.execute("SELECT * FROM shop_shipping")}
    import melhor_envio
    return render_template("admin_shop_config.html", s=settings, ship=ship, regions=REGIONS, money=_money,
                           me_env="produção" if melhor_envio.environment() == "production" else "teste (sandbox)",
                           me_token=melhor_envio.configured(), webhook_url=_site_base() + "/loja/webhook/melhorenvio",
                           me_conn=melhor_envio.connection(), me_oauth_ready=melhor_envio.oauth_ready(),
                           me_test=session.pop("me_test", None), me_live=me_active(), me_origin_ok=len(re.sub(r"\D", "", setting("me_origin_cep"))) == 8,
                           me_redirect=_site_base() + "/ademir/loja/melhorenvio/retorno")


def _money_in(text):
    """Aceita 49,90 ou 49.90 e devolve centavos."""
    text = (text or "0").strip().replace("R$", "").replace(" ", "")
    if "," in text:
        text = text.replace(".", "").replace(",", ".")
    try:
        value = int(round(float(text) * 100))
    except ValueError:
        raise ValueError("Confira os valores em reais.")
    if value < 0 or value > 100_000_000:
        raise ValueError("Valor fora do intervalo.")
    return value


def _tiers_text(raw):
    return "\n".join(f"{q} = {p / 100:.2f}".replace(".", ",") for q, p in parse_tiers(raw))


def _parse_tiers_text(text):
    """Uma faixa por linha: '50 = 38,00' (a partir de 50 unidades, cada uma sai por R$ 38,00)."""
    tiers = {}
    for line in (text or "").splitlines():
        if not line.strip():
            continue
        match = re.fullmatch(r"\s*(\d{1,6})\s*[=:;]\s*([\d.,]+)\s*", line)
        if not match:
            raise ValueError(f"Faixa inválida: “{line.strip()[:40]}”. Use o formato 50 = 38,00.")
        tiers[int(match.group(1))] = _money_in(match.group(2))
    return json.dumps(sorted([q, p] for q, p in tiers.items()))


def _product_fields(form, row=None):
    """Valida o formulário do produto. Ordem: campos até 'active' (7), depois os demais (sem 'images')."""
    kind = form.get("kind", "varejo")
    if kind not in ("varejo", "lote"):
        raise ValueError("Tipo de anúncio inválido.")
    ship_mode = form.get("ship_mode", "tabela")
    if ship_mode not in ("tabela", "fixo", "gratis"):
        raise ValueError("Modo de frete inválido.")
    pack = max(1, min(form.get("pack_qty", 1, type=int) or 1, 100000))
    min_qty = max(1, form.get("min_qty", 1, type=int) or 1)
    max_qty = max(min_qty, min(form.get("max_qty", 10, type=int) or 10, 100000))
    return (_clean(form.get("name"), 120) or (row["name"] if row is not None else ""), _clean(form.get("tagline"), 200),
            (form.get("description") or "").strip()[:2000], _money_in(form.get("price")), _money_in(form.get("compare")),
            max(0, form.get("stock", type=int) or 0), 1 if form.get("active") else 0,
            1 if form.get("nfc") else 0, kind, _clean(form.get("sku"), 40), pack if kind == "lote" else 1,
            re.sub(r"[^a-z0-9-]", "", form.get("base_slug", "").lower())[:60] if kind == "lote" else "", min_qty, max_qty,
            _parse_tiers_text(form.get("tiers")), _money_in(form.get("cost")), max(0, form.get("weight_g", type=int) or 0), ship_mode,
            _money_in(form.get("ship_flat")), max(0, form.get("lead_days", type=int) or 0))


@bp.get("/ademir/loja/melhorenvio/conectar")
@admin_required
def me_connect():
    import melhor_envio
    if not melhor_envio.oauth_ready():
        flash("Falta colocar MELHOR_ENVIO_CLIENT_ID e MELHOR_ENVIO_CLIENT_SECRET na Render.")
        return redirect(url_for("shop.admin_config", _anchor="melhor-envio"))
    state = secrets.token_urlsafe(24)
    session["me_state"] = state
    return redirect(melhor_envio.authorize_url(_site_base() + "/ademir/loja/melhorenvio/retorno", state))


@bp.get("/ademir/loja/melhorenvio/retorno")
@admin_required
def me_return():
    import melhor_envio
    expected = session.pop("me_state", "")
    if not expected or not hmac.compare_digest(expected.encode(), request.args.get("state", "").encode()):
        flash("A resposta do Melhor Envio não bate com o pedido feito. Tente conectar de novo.")
    elif request.args.get("error") or not request.args.get("code"):
        flash("A conexão com o Melhor Envio foi cancelada ou recusada.")
    else:
        try:
            melhor_envio.connect(request.args["code"], _site_base() + "/ademir/loja/melhorenvio/retorno")
            db = get_db()
            with db:  # conectar já liga a cotação real no checkout
                db.execute("INSERT INTO shop_settings(key,value) VALUES('me_enabled','1') ON CONFLICT(key) DO UPDATE SET value='1'")
            flash("Melhor Envio conectado e cotação por CEP ligada. O acesso será renovado sozinho."
                  + ("" if len(re.sub(r"\D", "", setting("me_origin_cep"))) == 8 else " Falta preencher o CEP de origem abaixo."))
        except melhor_envio.MelhorEnvioError as exc:
            flash(str(exc))
    return redirect(url_for("shop.admin_config", _anchor="melhor-envio"))


@bp.post("/ademir/loja/melhorenvio/testar")
@admin_required
def me_test():
    """Cotação de teste: mostra o que o Melhor Envio respondeu e, se recusou algum serviço, por quê. O resultado aparece no próprio bloco."""
    import melhor_envio
    cep = re.sub(r"\D", "", request.form.get("cep", ""))[:8] or "01001000"
    settings = _me_settings()
    box = melhor_envio.package(1, 0, settings)
    size = f"{box['width']:g} × {box['length']:g} × {box['height']:g} cm, {box['weight'] * 1000:g} g"
    origin = re.sub(r"\D", "", settings.get("me_origin_cep", ""))
    lines = [f"Teste para o CEP {cep}, saindo de {origin or 'CEP de origem em branco'}.", f"Caixa enviada: {size}."]
    if cep == origin:
        lines.append("Atenção: o destino é igual ao CEP de origem; teste com outro CEP.")
    try:
        options, refused, total, raw = melhor_envio.diagnose(cep, box, settings)
        if options:
            lines.append("Opções: " + "; ".join(f"{o['label']} {_money(o['price'])} ({o['min']} a {o['max']} dias)" for o in options[:6]) + ".")
        else:
            lines.append(f"Nenhuma opção. O Melhor Envio devolveu {total} serviço(s).")
        if refused:
            lines.append("Recusados: " + "; ".join(refused[:6]) + ".")
        if not options:
            lines.append("Resposta bruta: " + raw)
    except melhor_envio.MelhorEnvioError as exc:
        lines.append(f"O Melhor Envio devolveu erro: {exc}")
    session["me_test"] = lines
    return redirect(url_for("shop.admin_config", _anchor="me-test-result"), code=303)


@bp.post("/ademir/loja/melhorenvio/desconectar")
@admin_required
def me_disconnect():
    import melhor_envio
    melhor_envio.disconnect()
    flash("Melhor Envio desconectado.")
    return redirect(url_for("shop.admin_config", _anchor="melhor-envio"))


@bp.get("/ademir/loja/catalogo")
@admin_required
def admin_catalog():
    db = get_db()
    rows = []
    for row in db.execute("SELECT * FROM shop_products ORDER BY kind, sort, id"):
        item = dict(row)
        item["available"] = available(db, row)
        item["margin"] = row["price_cents"] - row["cost_cents"]
        item["tier_list"] = parse_tiers(row["tiers"])
        rows.append(item)
    return render_template("admin_catalog.html", products=rows, money=_money, low=setting_int("low_stock"),
                           free_at=setting_int("free_shipping_cents"), bundle2=setting_int("bundle2_pct"), bundle3=setting_int("bundle3_pct"))


@bp.post("/ademir/loja/catalogo/novo")
@admin_required
def admin_product_new():
    db = get_db()
    kind = "lote" if request.form.get("kind") == "lote" else "varejo"
    name = _clean(request.form.get("name"), 120)
    if len(name) < 3:
        flash("Dê um nome ao anúncio.")
        return redirect(url_for("shop.admin_catalog"), code=303)
    slug = re.sub(r"[^a-z0-9]+", "-", unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()).strip("-")[:50] or "produto"
    base_slug = slug
    n = 2
    while db.execute("SELECT 1 FROM shop_products WHERE slug=?", (slug,)).fetchone():
        slug, n = f"{base_slug}-{n}", n + 1
    base = db.execute("SELECT * FROM shop_products WHERE kind='varejo' ORDER BY sort,id LIMIT 1").fetchone()
    with db:
        cursor = db.execute("""INSERT INTO shop_products(slug,name,tagline,description,price_cents,stock,active,images,nfc,sort,kind,pack_qty,base_slug,
                               min_qty,max_qty,ship_mode,cost_cents) VALUES(?,?,?,?,?,?,0,?,?,?,?,?,?,?,?,?,?)""",
                           (slug, name, "", "", base["price_cents"] if base else 0, 0, base["images"] if base else "[]", base["nfc"] if base else 1, 50,
                            kind, 10 if kind == "lote" else 1, base["slug"] if (base and kind == "lote") else "", 1 if kind == "lote" else 1,
                            200 if kind == "lote" else 10, "tabela", base["cost_cents"] * (10 if kind == "lote" else 1) if base else 0))
    flash("Anúncio criado como rascunho. Preencha os dados e marque “À venda” para publicar.")
    return redirect(url_for("shop.admin_product", product_id=cursor.lastrowid), code=303)


@bp.route("/ademir/loja/produtos/<int:product_id>", methods=["GET", "POST"])
@admin_required
def admin_product(product_id):
    db = get_db()
    row = db.execute("SELECT * FROM shop_products WHERE id=?", (product_id,)).fetchone()
    if row is None:
        abort(404)
    if request.method == "POST":
        form = request.form
        images = json.loads(row["images"])
        upload = request.files.get("image")
        if upload and upload.filename:
            data = upload.read(1_500_001)
            mime = upload.mimetype
            if mime not in ("image/jpeg", "image/png", "image/webp") or len(data) > 1_500_000:
                flash("Envie uma imagem JPG, PNG ou WebP de até 1,5 MB.")
                return redirect(url_for("shop.admin_product", product_id=product_id), code=303)
            with db:
                media_id = db.execute("INSERT INTO shop_media(mime,data,created) VALUES(?,?,?)",
                                      (mime, base64.b64encode(data).decode(), _now())).lastrowid
            images.append(f"media:{media_id}")
        video = (form.get("video_url") or "").strip()
        if video:
            try:
                images.append(video_ref(video))
            except ValueError as error:
                flash(str(error))
                return redirect(url_for("shop.admin_product", product_id=product_id), code=303)
        remove = form.get("remove_image", type=int)
        if remove is not None and 0 <= remove < len(images):
            images.pop(remove)
        first = form.get("first_image", type=int)
        if first is not None and 0 < first < len(images):
            images.insert(0, images.pop(first))
        try:
            fields = _product_fields(form, row)
        except ValueError as error:
            flash(str(error))
            return redirect(url_for("shop.admin_product", product_id=product_id), code=303)
        with db:
            db.execute("""UPDATE shop_products SET name=?,tagline=?,description=?,price_cents=?,compare_cents=?,stock=?,
                          active=?,images=?,nfc=?,kind=?,sku=?,pack_qty=?,base_slug=?,min_qty=?,max_qty=?,tiers=?,cost_cents=?,
                          weight_g=?,ship_mode=?,ship_flat_cents=?,lead_days=? WHERE id=?""", (*fields[:7], json.dumps(images), *fields[7:], product_id))
        flash("Produto salvo.", "toast")
        return redirect(url_for("shop.admin_product", product_id=product_id), code=303)
    return render_template("admin_shop_product.html", p=row, images=product_media(row), tiers_text=_tiers_text(row["tiers"]),
                           bases=db.execute("SELECT slug,name FROM shop_products WHERE kind='varejo' AND id!=?", (product_id,)).fetchall(),
                           is_new=False, money=_money)


@bp.route("/ademir/loja/avaliacoes", methods=["GET", "POST"])
@admin_required
def admin_reviews():
    db = get_db()
    if request.method == "POST":
        status = "approved" if request.form.get("action") == "aprovar" else "rejected"
        with db:
            db.execute("UPDATE shop_reviews SET status=? WHERE id=?", (status, request.form.get("id", type=int)))
        return redirect(url_for("shop.admin_reviews"), code=303)
    rows = db.execute("SELECT * FROM shop_reviews ORDER BY (status='pending') DESC, created DESC LIMIT 100").fetchall()
    return render_template("admin_shop_reviews.html", reviews=rows)


@bp.route("/ademir/notificacoes", methods=["GET", "POST"])
@admin_required
def admin_notify():
    """Avisos do dono por WhatsApp: estado da configuração, teste e relatório sob demanda."""
    import notify
    db = get_db()
    if request.method == "POST":
        action = request.form.get("action")
        if not notify.configured():
            flash("Defina WHATSAPP_TOKEN, WHATSAPP_PHONE_ID e WHATSAPP_TO na Render primeiro.")
        elif action == "teste":
            ok, error = notify.send_now("✅ Teste de aviso · Bíblia de Bolso. Se você leu isto, o WhatsApp está funcionando.")
            flash("Mensagem de teste enviada." if ok else f"Não enviei: {error}", "toast" if ok else "")
        elif action == "relatorio":
            ok, error = notify.send_now(notify.report(db, _live()))
            flash("Relatório enviado." if ok else f"Não enviei: {error}", "toast" if ok else "")
        elif action == "fila":
            flash(f"{notify.flush(db)} aviso(s) enviado(s) da fila.", "toast")
        return redirect(url_for("shop.admin_notify"), code=303)
    recent = [dict(r, when=datetime.fromtimestamp(r["created"], BRASILIA).strftime("%d/%m %H:%M")) for r in db.execute(
        "SELECT kind,text,created,sent_at,tries,last_error FROM notify_outbox ORDER BY id DESC LIMIT 15")]
    return render_template("admin_notify.html", configured=notify.configured(), pending=notify.pending(db), recent=recent,
                           template=bool(os.environ.get("WHATSAPP_TEMPLATE")), cron=bool(os.environ.get("CRON_TOKEN")))


@bp.post("/ademir/loja/tarefas")
@admin_required
def admin_run_tasks():
    sent = flush_emails() + remind_abandoned()
    flash(f"{sent} e-mail(s) enviado(s)." if sent else "Nenhum e-mail pendente, ou o envio de e-mail não está configurado.", "toast")
    return redirect(url_for("shop.admin_home"), code=303)
