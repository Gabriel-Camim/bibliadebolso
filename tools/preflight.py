#!/usr/bin/env python3
"""Confere se o ambiente está pronto, sem imprimir nenhum segredo.

Uso: python tools/preflight.py            (lê o .env ao lado de app.py)
Mostra o que falta, o modo (teste ou produção) e os endereços exatos para cadastrar no Google,
no Facebook e na Stripe. Não faz chamadas de rede e não altera nada.
"""
import os
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OK, WARN, FAIL = "[ok]   ", "[aviso]", "[falta]"
rows = []


def load_env():
    values = {}
    path = ROOT / ".env"
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                key, value = line.split("=", 1)
                values[key.strip()] = value.strip().strip('"\'')
    values.update({k: v for k, v in os.environ.items() if k in values or k.isupper()})
    return values


def add(level, text):
    rows.append((level, text))


def main():
    env = load_env()
    get = lambda key: env.get(key, "")
    if not (ROOT / ".env").exists():
        add(WARN, "Arquivo .env não encontrado ao lado de app.py (copie .env.example e preencha).")

    base = get("PUBLIC_BASE_URL").rstrip("/")
    local = base.startswith(("http://127.0.0.1", "http://localhost"))
    if not base:
        add(FAIL, "PUBLIC_BASE_URL vazio.")
    elif local:
        add(OK, f"PUBLIC_BASE_URL local ({base}). Use a porta que o abrir-site.bat usa.")
    elif base.startswith("https://"):
        add(OK, f"PUBLIC_BASE_URL público ({base}).")
    else:
        add(FAIL, "PUBLIC_BASE_URL público precisa começar com https://.")

    stripe = get("STRIPE_SECRET_KEY")
    if not stripe:
        add(WARN, "STRIPE_SECRET_KEY ausente: a loja funciona só com PIX manual e a assinatura fica desligada.")
    elif stripe.startswith(("sk_test_", "rk_test_")):
        add(OK, "Stripe em MODO DE TESTE (correto para desenvolver).")
    elif stripe.startswith(("sk_live_", "rk_live_")):
        add(WARN, "Stripe em PRODUÇÃO: cobranças reais. Só mantenha assim se for intencional.")
    else:
        add(FAIL, "STRIPE_SECRET_KEY com formato inesperado (deveria começar com sk_test_ ou sk_live_).")
    if stripe and not get("STRIPE_WEBHOOK_SECRET").startswith("whsec_"):
        add(FAIL, "STRIPE_WEBHOOK_SECRET ausente ou sem prefixo whsec_ (sem ele, pagamentos não são confirmados).")

    key = get("OPENAI_API_KEY")
    add(OK if key.startswith("sk-") else FAIL, "OPENAI_API_KEY " + ("configurada." if key.startswith("sk-") else
        "ausente: sem ela o chat, a voz e a geração de notas não funcionam."))
    google = get("GOOGLE_CLIENT_ID")
    if not google or not get("GOOGLE_CLIENT_SECRET"):
        add(WARN, "Login com Google desligado (GOOGLE_CLIENT_ID/SECRET ausentes).")
    elif not google.endswith(".apps.googleusercontent.com"):
        add(FAIL, "GOOGLE_CLIENT_ID com formato estranho (deveria terminar em .apps.googleusercontent.com).")
    else:
        add(OK, "Credenciais do Google presentes.")
    if len(get("SECRET_KEY")) < 32 and not local:
        add(FAIL, "SECRET_KEY curta ou ausente em ambiente público (use 32+ caracteres aleatórios).")
    if get("RESEND_API_KEY") and not get("PASSWORD_EMAIL_FROM"):
        add(FAIL, "RESEND_API_KEY sem PASSWORD_EMAIL_FROM (e-mails do pedido não saem).")
    if not get("RESEND_API_KEY"):
        add(WARN, "Sem RESEND_API_KEY: e-mails de pedido e recuperação de senha não são enviados.")
    if not get("CRON_TOKEN"):
        add(WARN, "CRON_TOKEN ausente: lembretes de carrinho e e-mails em fila só rodam pelo painel.")
    if not get("OWNER_GOOGLE_SUB"):
        add(WARN, "OWNER_GOOGLE_SUB ausente: ninguém tem acesso ao painel /ademir.")

    try:
        import PIL  # noqa: F401
        add(OK, "Pillow instalado (fotos de perfil recortadas e sem dados de localização).")
    except ImportError:
        add(WARN, "Pillow não instalado: fotos de perfil ficam limitadas a 200 KB (pip install Pillow).")
    if not get("SUPPORT_EMAIL"):
        add(WARN, "SUPPORT_EMAIL ausente: chamados de suporte só aparecem em /ademir/suporte, sem aviso por e-mail.")

    bible = ROOT / "data" / "biblia.sqlite3"
    add(OK if bible.exists() else FAIL, "Acervo bíblico " + ("presente." if bible.exists() else "ausente (data/biblia.sqlite3)."))
    context = ROOT / "data" / "contexto.sqlite3"
    if context.exists():
        try:
            total = sqlite3.connect(context).execute("SELECT count(*) FROM contexto").fetchone()[0]
            add(OK, f"Notas de estudo por versículo: {total} geradas.")
        except sqlite3.Error:
            add(FAIL, "data/contexto.sqlite3 existe mas não tem a tabela esperada.")
    else:
        add(WARN, "Notas por versículo ainda não geradas (rode: python tools/gerar_contexto.py estimar). O site mostra a introdução do livro no lugar.")

    for level, text in rows:
        print(level, text)
    print("\nEndereços para cadastrar (copie exatamente):")
    shown = base or "http://127.0.0.1:5055"
    print(f"  Google, URIs de redirecionamento autorizados: {shown}/auth/google/callback")
    print(f"  Facebook, URI de redirecionamento OAuth válido: {shown}/auth/facebook/callback")
    print(f"  Stripe, destino de webhook: {shown}/webhooks/stripe   (eventos checkout.session.completed e os de assinatura)")
    if local:
        print("  Origem JavaScript autorizada no Google (se pedir):", shown)
    failed = sum(level == FAIL for level, _ in rows)
    print(f"\n{failed} item(ns) obrigatório(s) faltando." if failed else "\nNada obrigatório faltando.")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
