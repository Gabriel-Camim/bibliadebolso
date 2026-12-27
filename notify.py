"""Avisos e relatórios por WhatsApp (API oficial WhatsApp Cloud, da Meta).

Como funciona
  Os eventos (pedido pago, reembolso, estoque baixo, assinatura) entram numa fila (`notify_outbox`) NA MESMA transação do
  fato que os causou, então nunca se perde um aviso nem se envia o de um pagamento que não se confirmou. Quem envia é
  `flush()`, chamado junto com o envio de e-mails da loja e pelo agendador (`/loja/tarefas`). Falha de rede só adia: a
  mensagem fica na fila e tenta de novo (até 5 vezes). Nada aqui pode derrubar o pedido ou o webhook da Stripe.

Variáveis na Render (nada é gravado no banco nem aparece no painel)
  WHATSAPP_TOKEN     token permanente do usuário do sistema (Meta Business)
  WHATSAPP_PHONE_ID  identificador do número de telefone da API (não é o número em si)
  WHATSAPP_TO        seu número com DDI e DDD, só dígitos (ex.: 5511999990000)
  WHATSAPP_TEMPLATE  (opcional) nome de um modelo aprovado com UMA variável no corpo, para receber mesmo sem ter falado
                     com o número nas últimas 24 h; sem ele, a mensagem é texto livre (a Meta só entrega dentro da janela)
  WHATSAPP_LANG      (opcional) idioma do modelo, padrão pt_BR
"""
import os
import re
import time
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import requests
from flask import current_app

GRAPH = "https://graph.facebook.com/v21.0"
MAX_TRIES = 5
BRT = ZoneInfo("America/Sao_Paulo")


def init_notify(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS notify_outbox (
            id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT NOT NULL, text TEXT NOT NULL,
            created INTEGER NOT NULL, sent_at INTEGER, tries INTEGER NOT NULL DEFAULT 0, last_error TEXT NOT NULL DEFAULT '');
        CREATE INDEX IF NOT EXISTS notify_outbox_pending ON notify_outbox(sent_at, tries);
    """)


def _env(key):
    return (os.environ.get(key) or "").strip()


def configured():
    if _env("HOMOLOGACAO") == "1":      # a homologação nunca fala com o WhatsApp de verdade
        return False
    return bool(_env("WHATSAPP_TOKEN") and _env("WHATSAPP_PHONE_ID") and recipients())


def recipients():
    """Números que recebem os avisos. WHATSAPP_TO aceita um número ou vários, separados por vírgula.
    Um número mal escrito invalida a lista inteira: é melhor o painel acusar do que um administrador ficar sem aviso."""
    numbers = [n.strip() for n in _env("WHATSAPP_TO").split(",") if n.strip()]
    if not numbers or not all(re.fullmatch(r"\d{10,15}", n) for n in numbers):
        return []
    return list(dict.fromkeys(numbers))


def queue(db, kind, text):
    """Coloca um aviso na fila. Chamar dentro da transação do fato; não faz nada se o WhatsApp não está configurado."""
    if not configured():
        return False
    db.execute("INSERT INTO notify_outbox(kind,text,created) VALUES(?,?,?)", (kind, text[:900], int(time.time())))
    return True


def _post(text):
    """(ok, erro) para todos os administradores. Conta como enviado se chegou a pelo menos um; o erro lista quem falhou."""
    results = [(number, *_post_one(text, number)) for number in recipients()]
    failed = [f"…{number[-4:]}: {error}" for number, ok, error in results if not ok]
    return any(ok for _number, ok, _error in results), "; ".join(failed)[:200]


def _post_one(text, to):
    """(ok, erro). O erro nunca contém o token."""
    body = {"messaging_product": "whatsapp", "to": to}
    template = _env("WHATSAPP_TEMPLATE")
    if template:
        body.update(type="template", template={"name": template, "language": {"code": _env("WHATSAPP_LANG") or "pt_BR"},
                                              "components": [{"type": "body", "parameters": [{"type": "text", "text": text.replace("\n", " · ")[:900]}]}]})
    else:
        body.update(type="text", text={"body": text, "preview_url": False})
    return _graph_send(body)


def _graph_send(body):
    """(ok, erro) de um envio à API de mensagens. O erro nunca contém o token."""
    try:
        reply = requests.post(f"{GRAPH}/{_env('WHATSAPP_PHONE_ID')}/messages", json=body, timeout=(4, 10), allow_redirects=False,
                              headers={"Authorization": "Bearer " + _env("WHATSAPP_TOKEN")})
    except requests.RequestException as error:
        return False, type(error).__name__
    if reply.status_code == 200:
        return True, ""
    try:
        detail = (reply.json().get("error") or {}).get("message", "")
    except ValueError:
        detail = ""
    return False, f"HTTP {reply.status_code} {detail}"[:200]


def can_message_users():
    """Token e número da API existem e não é a homologação. Não depende de WHATSAPP_TO (que é a lista dos administradores)."""
    return _env("HOMOLOGACAO") != "1" and bool(_env("WHATSAPP_TOKEN") and _env("WHATSAPP_PHONE_ID"))


def send_template(to, name, params, lang="pt_BR", header_image=None):
    """Mensagem de modelo aprovado para um número (só dígitos, com DDI). Devolve (ok, erro).
    Fora da janela de 24 h a Meta só entrega modelos, e cobra cada um conforme a categoria do modelo.
    header_image: endereço https público (JPEG ou PNG) para um modelo aprovado com cabeçalho de imagem."""
    if not can_message_users():
        return False, "WhatsApp não configurado."
    if not re.fullmatch(r"\d{10,15}", to or ""):
        return False, "Número inválido."
    clean = [re.sub(r"\s+", " ", str(p)).strip()[:700] for p in params]       # a Meta recusa quebra de linha e tab nas variáveis
    components = [{"type": "body", "parameters": [{"type": "text", "text": p} for p in clean]}]
    if header_image:
        if not str(header_image).startswith("https://"):
            return False, "Imagem do cabeçalho precisa de endereço https."
        components.insert(0, {"type": "header", "parameters": [{"type": "image", "image": {"link": header_image}}]})
    return _graph_send({"messaging_product": "whatsapp", "to": to, "type": "template",
                        "template": {"name": name, "language": {"code": lang}, "components": components}})


MESSAGE_LIMIT = 900     # o modelo do WhatsApp corta o texto aqui (_post_one); passou disso, vira mais de uma mensagem


def _parts(text):
    """Divide um texto longo em mensagens de até MESSAGE_LIMIT caracteres, sempre entre linhas (como o modelo mostra:
    linhas juntadas por " · "). A segunda em diante começa com "(2/3)" para o dono saber que é continuação."""
    lines, parts, current = text.split("\n"), [], []
    for line in lines:
        line = line[:MESSAGE_LIMIT - 10]
        if current and len(" · ".join(current + [line])) > MESSAGE_LIMIT - 10:
            parts.append(current)
            current = []
        current.append(line)
    parts.append(current)
    if len(parts) == 1:
        return ["\n".join(parts[0])]
    return [("" if i == 1 else f"({i}/{len(parts)}) ") + "\n".join(part) for i, part in enumerate(parts, 1)]


def send_now(text):
    """Envio direto (teste e relatório sob demanda). Devolve (ok, erro). Texto longo (o relatório de segunda) sai em
    mais de uma mensagem; conta como enviado se alguma chegou, e o erro diz quais falharam."""
    if not configured():
        return False, "WhatsApp não configurado."
    parts = _parts(text)
    results = [_post(part) for part in parts]
    if len(results) == 1:
        return results[0]
    failed = [f"parte {i}: {error}" for i, (ok, error) in enumerate(results, 1) if not ok]
    return any(ok for ok, _error in results), "; ".join(failed)[:200]


def flush(db, limit=10):
    """Envia a fila pendente, em ordem. Devolve quantas saíram."""
    if not configured():
        return 0
    sent = 0
    rows = db.execute("SELECT id,text FROM notify_outbox WHERE sent_at IS NULL AND tries<? ORDER BY id LIMIT ?", (MAX_TRIES, limit)).fetchall()
    for row in rows:
        ok, error = _post(row["text"])
        with db:
            if ok:
                db.execute("UPDATE notify_outbox SET sent_at=?, last_error='' WHERE id=?", (int(time.time()), row["id"]))
                sent += 1
            else:
                db.execute("UPDATE notify_outbox SET tries=tries+1, last_error=? WHERE id=?", (error, row["id"]))
        if not ok:
            current_app.logger.warning("WhatsApp: envio falhou (%s)", error)
            break              # se um falhou (token, rede), os próximos também; tenta de novo na próxima rotina
    return sent


def pending(db):
    return db.execute("SELECT count(*) FROM notify_outbox WHERE sent_at IS NULL AND tries<?", (MAX_TRIES,)).fetchone()[0]


def _money(cents):
    return "R$ " + f"{cents / 100:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def report(db, live, now=None, sitemap_health=None):
    """Resumo do dia (fuso de São Paulo) para mandar ao dono. Às segundas, acrescenta as chegadas pela busca do Google.
    `sitemap_health` (só às segundas, pelo agendador) é o resultado de seo.check_sitemap; o botão do painel não passa
    nada e o relatório sai sem essa parte."""
    now = now.astimezone(BRT) if now else datetime.now(BRT)
    start = int(now.replace(hour=0, minute=0, second=0, microsecond=0).timestamp())
    paid = db.execute("SELECT count(*), coalesce(sum(total),0) FROM shop_orders WHERE livemode=? AND paid_at>=?", (live, start)).fetchone()
    waiting = db.execute("SELECT count(*) FROM shop_orders WHERE livemode=? AND status IN ('paid','preparing')", (live,)).fetchone()[0]
    stock = db.execute("SELECT name, stock FROM shop_products WHERE active=1 ORDER BY sort,id LIMIT 3").fetchall()
    users = db.execute("SELECT count(*) FROM users WHERE date(created_at, '-3 hours')=?", (now.strftime("%Y-%m-%d"),)).fetchone()[0]
    reviews = db.execute("SELECT count(*) FROM shop_reviews WHERE status='pending'").fetchone()[0]
    lines = [f"📊 Bíblia de Bolso · {now.strftime('%d/%m %H:%M')}",
             f"Pedidos pagos hoje: {paid[0]} ({_money(paid[1])})",
             f"Aguardando envio: {waiting}",
             f"Novas contas hoje: {users}"]
    lines += [f"Estoque · {r['name']}: {r['stock']}" for r in stock]
    if reviews:
        lines.append(f"Avaliações para aprovar: {reviews}")
    # Segunda-feira: partes semanais. Passando de 900 caracteres o relatório sai em mais de uma mensagem (send_now);
    # as linhas curtas e que pedem ação (mapa do site, posição no Google) vêm antes da lista mais longa.
    lines += sitemap_health_lines(sitemap_health)
    lines += search_console_lines(now)
    if now.weekday() == 0:
        lines += search_lines(db, now)
    return "\n".join(lines)


def search_console_lines(now):
    """Seção semanal (segunda) do Search Console. Independente das outras seções; nunca derruba o relatório."""
    try:
        import search_console
        return search_console.search_console_lines(now)
    except Exception:
        return []


def search_lines(db, now):
    """Linhas semanais: visitas vindas da busca do Google nos 7 dias completos (segunda a domingo), por grupo de página
    de entrada e as 5 páginas que mais receberam gente. Se a consulta falhar, o relatório sai sem esta parte."""
    import metrics
    try:
        # Só gente, desde que a medição exista: há robô que finge vir do Google (4 mil "visitas" em dez/2026, zero cliques).
        crowd = metrics.crowd(db, first=(now.date() - timedelta(days=14)).isoformat())
        counted = crowd["since"] is not None
        data = metrics.search_arrivals(db, now.date(), who=crowd if counted else None)
    except Exception as error:
        current_app.logger.warning("Relatório: falha ao contar as visitas do Google (%s)", type(error).__name__)
        return []
    # Como a visita é contada está no painel (/ademir/metricas); aqui só os números, para caber no WhatsApp.
    before = f"{data['previous']} na semana anterior"
    if counted and crowd["partial"]:          # as duas semanas ainda não foram medidas inteiras: não dá para comparar
        before = f"só gente, medida desde {crowd['since'][8:10]}/{crowd['since'][5:7]}"
    lines = [f"🔎 Google, últimos 7 dias: {data['visits']} visitas ({before})"]
    if not data["visits"]:
        return lines
    lines += [f"{g['label']}: {g['visits']}" for g in data["groups"]]
    lines.append("Páginas que mais receberam gente:")
    lines += [f"· {p['name']}: {p['visits']}" for p in data["pages"]]
    return lines


SITEMAP_HEALTH_SHOWN = 5        # páginas com problema listadas; o resto vira "e mais N"


def _count(n):
    return f"{n:,}".replace(",", ".")


def sitemap_health_lines(health):
    """Parte "Mapa do site" do relatório: páginas do sitemap que falham, redirecionam, demoram ou não têm título,
    descrição ou canônico certo. Curta de propósito: o modelo do WhatsApp corta o texto em 900 caracteres."""
    if not health:
        return []
    if health.get("error"):
        return [f"🩺 Mapa do site: a conferência falhou ({health['error']})"]
    checked, problems = health.get("checked", 0), health.get("problems") or []
    head = f"🩺 Mapa do site: {_count(checked)} páginas conferidas"
    status = f"{len(problems)} com problema" if problems else "todas ok"
    lines = [f"{head}, {status}"]
    for path, found in problems[:SITEMAP_HEALTH_SHOWN]:
        shown = path if len(path) <= 48 else path[:47] + "…"
        lines.append(f"· {shown}: {', '.join(found)}"[:110])
    if len(problems) > SITEMAP_HEALTH_SHOWN:
        lines.append(f"· e mais {len(problems) - SITEMAP_HEALTH_SHOWN}")
    return lines


def order_paid_text(order, low_stock_lines=()):
    place = f"{order['city']}/{order['uf']}" if order["city"] else "retirada"
    text = f"💰 Pedido #{order['number']} pago · {_money(order['total'])} · {place}"
    return text + "".join("\n⚠️ " + line for line in low_stock_lines)
