#!/usr/bin/env python3
"""Gera as notas por versículo com um modelo ABERTO rodando no seu computador (Ollama), sem pagar API.

Grava no mesmo arquivo do gerador pago: data/contexto.sqlite3. Dá para parar e continuar quando quiser:
só o que falta é gerado. Nada sai do seu computador.

  python tools/gerar_contexto_local.py amostra --n 20       20 notas para você avaliar a qualidade
  python tools/gerar_contexto_local.py gerar                gera todas, as mais visíveis primeiro, e continua de onde parou
  python tools/gerar_contexto_local.py gerar --ate 3000     só as 3.000 primeiras (as do versículo do dia e sorteio)
  python tools/gerar_contexto_local.py status               quantas já existem

Opções úteis: --modelo qwen3:14b  --paralelo 4  --url http://localhost:11434
Também serve para qualquer servidor compatível com a API da OpenAI (Groq, OpenRouter, LM Studio):
  --api openai --url https://api.groq.com/openai/v1 --chave-env GROQ_API_KEY --modelo llama-3.3-70b-versatile
"""
import argparse
import json
import os
import re
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import closing
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).resolve().parent))
import gerar_contexto as base  # noqa: E402  (reaproveita instruções, esquema e banco do gerador pago)

corpus = base.corpus
FIELDS = ("titulo", "contexto", "significado", "aplicacao", "reflexao")
LIMITS = {"titulo": (6, 60), "contexto": (60, 520), "significado": (60, 520), "aplicacao": (30, 380), "reflexao": (15, 220)}
PT_PT = re.compile(r"\b(ficheiro|ecrã|telemóvel|autocarro|facto de|a fazer|a ler|a pensar|a viver|a confiar|nós próprios)\b", re.I)
OTHER_SCRIPT = re.compile(r"[Ѐ-ӿ֐-ۿ぀-ヿ一-鿿가-힯]")
MARKDOWN = re.compile(r"(\*\*|^\s*[-•#]\s|`|\n\s*\d+\.)", re.M)
ENGLISH = re.compile(r"\b(the|and|which|this verse|context:|meaning:)\b", re.I)
EMOJI = re.compile("[\U0001F300-\U0001FAFF☀-➿]")


def parse():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    for name in ("amostra", "gerar"):
        s = sub.add_parser(name)
        s.add_argument("--n", type=int, default=20, help="(amostra) quantos versículos")
        s.add_argument("--ate", type=int, default=0, help="(gerar) para depois de N notas novas")
        s.add_argument("--modelo", default=os.getenv("CONTEXT_LOCAL_MODEL", "qwen3:8b"))
        s.add_argument("--url", default=os.getenv("CONTEXT_LOCAL_URL", "http://localhost:11434"))
        s.add_argument("--api", choices=("ollama", "openai"), default="ollama")
        s.add_argument("--chave-env", default="")
        s.add_argument("--paralelo", type=int, default=2)
        s.add_argument("--sem-prioridade", action="store_true", help="segue a ordem da Bíblia em vez de começar pelos mais visíveis")
    sub.add_parser("status")
    return p.parse_args()


def ordered_ids(db, priority=True):
    ids = base.pending_ids(db)
    if not priority:
        return ids
    import verse_quality
    wanted = {i for i, _ in verse_quality.pool()}
    first = [i for i in ids if i in wanted]
    return first + [i for i in ids if i not in wanted]


def build_prompt(source, verse_id):
    verse = corpus._public(source.execute(f"SELECT {corpus.FIELDS} FROM verses WHERE id=?", (verse_id,)).fetchone())
    return (f"Livro: {verse['book']} ({base.BOOK_INTRO.get(verse['book_code'], '')})\n"
            f"Versículo: {verse['reference']}\n{verse['text']}\n\n"
            f"Versículos vizinhos para entender o contexto:\n{base.neighbors(source, verse)}\n\n"
            "Responda somente com o objeto JSON pedido.")


def call(args, prompt):
    """Uma chamada ao modelo local. Devolve o texto JSON ou levanta erro."""
    schema = base.SCHEMA["json_schema"]["schema"]
    if args.api == "ollama":
        reply = requests.post(f"{args.url.rstrip('/')}/api/chat", timeout=600, json={
            "model": args.modelo, "stream": False, "think": False, "format": schema,
            "options": {"temperature": 0.4, "num_predict": 700, "num_ctx": 4096},
            "messages": [{"role": "system", "content": base.SYSTEM}, {"role": "user", "content": prompt}]})
        reply.raise_for_status()
        return reply.json()["message"]["content"]
    headers = {}
    if args.chave_env:
        headers["Authorization"] = f"Bearer {os.getenv(args.chave_env, '')}"
    reply = requests.post(f"{args.url.rstrip('/')}/chat/completions", headers=headers, timeout=180, json={
        "model": args.modelo, "temperature": 0.4, "max_tokens": 700, "response_format": {"type": "json_object"},
        "messages": [{"role": "system", "content": base.SYSTEM + "\nResponda em JSON com as chaves: " + ", ".join(FIELDS) + "."},
                     {"role": "user", "content": prompt}]})
    if reply.status_code == 429:
        time.sleep(float(reply.headers.get("retry-after", 20)))
        raise RuntimeError("limite de uso da API, tentando de novo")
    reply.raise_for_status()
    return reply.json()["choices"][0]["message"]["content"]


def check(text):
    """Valida a nota. Devolve (dicionário, None) ou (None, motivo). Rejeita o que não serve em vez de gravar."""
    try:
        note = json.loads(re.sub(r"^```(?:json)?|```$", "", text.strip(), flags=re.M).strip())
    except ValueError:
        return None, "JSON inválido"
    for field in FIELDS:
        value = note.get(field)
        if not isinstance(value, str):
            return None, f"falta {field}"
        value = re.sub(r"\s+", " ", value).strip()
        low, high = LIMITS[field]
        if not low <= len(value) <= high:
            return None, f"{field} com {len(value)} caracteres"
        if OTHER_SCRIPT.search(value) or EMOJI.search(value) or MARKDOWN.search(value):
            return None, f"{field} com símbolo ou alfabeto indevido"
        if PT_PT.search(value) or ENGLISH.search(value):
            return None, f"{field} fora do português do Brasil"
        note[field] = value
    if not note["reflexao"].endswith("?"):
        return None, "a reflexão não é uma pergunta"
    return {f: note[f] for f in FIELDS}, None


def work(args, verse_id):
    with closing(corpus._connect()) as source:
        prompt = build_prompt(source, verse_id)
    reason = "sem resposta"
    for attempt in range(3):
        try:
            note, reason = check(call(args, prompt))
        except (requests.RequestException, RuntimeError, KeyError) as error:
            note, reason = None, f"erro de conexão com o modelo ({type(error).__name__})"
            time.sleep(2 + attempt * 3)
        if note:
            return verse_id, note, None
    return verse_id, None, reason


def store(db, verse_id, note, model):
    db.execute("INSERT OR REPLACE INTO contexto VALUES(?,?,?,?,?,?,?,?)",
               (verse_id, *(note[f] for f in FIELDS), model, int(time.time())))


def run(args, limit, show):
    db = base.database()
    ids = ordered_ids(db, not args.sem_prioridade)
    if limit:
        ids = ids[:limit]
    if not ids:
        print("Nada a gerar: todas as notas já existem.")
        return
    lock, done, failed, started = threading.Lock(), 0, 0, time.time()
    rejected = {}
    print(f"{len(ids)} versículos com {args.modelo} ({args.api}), {args.paralelo} em paralelo. Ctrl+C para parar; ao rodar de novo continua.")
    try:
        with ThreadPoolExecutor(max_workers=max(1, args.paralelo)) as pool:
            futures = [pool.submit(work, args, i) for i in ids]
            for future in as_completed(futures):
                verse_id, note, reason = future.result()
                with lock:
                    if note:
                        store(db, verse_id, note, args.modelo)
                        done += 1
                        if done % 25 == 0:
                            db.commit()
                        if show:
                            verse = corpus.verse_by_id(verse_id)
                            print(f"\n{verse['reference']}: {verse['text']}\n  [{note['titulo']}]\n  {note['contexto']}\n  {note['significado']}\n  {note['aplicacao']}\n  ? {note['reflexao']}")
                    else:
                        failed += 1
                        rejected[reason] = rejected.get(reason, 0) + 1
                    count = done + failed
                    if count % 50 == 0 and not show:
                        rate = count / max(1, time.time() - started)
                        left = (len(ids) - count) / rate / 3600 if rate else 0
                        print(f"{done} gravadas, {failed} rejeitadas. {rate * 60:.0f}/min. Faltam cerca de {left:.1f} h.", flush=True)
    except KeyboardInterrupt:
        print("\nInterrompido. O que já estava pronto foi guardado.")
        for future in futures:
            future.cancel()
    finally:
        db.commit()
        db.close()
    print(f"\nFim desta rodada: {done} gravadas, {failed} rejeitadas pela validação (serão tentadas de novo na próxima).")
    for reason, n in sorted(rejected.items(), key=lambda x: -x[1])[:5]:
        print(f"  rejeitadas por: {reason} ({n})")


def status(_):
    db = base.database()
    total = len(base.pending_ids(db)) + db.execute("SELECT count(*) FROM contexto").fetchone()[0]
    have = db.execute("SELECT count(*) FROM contexto").fetchone()[0]
    print(f"{have} de {total} versículos têm nota ({100 * have / max(1, total):.1f}%).")
    for model, n in db.execute("SELECT model, count(*) FROM contexto GROUP BY model"):
        print(f"  {model}: {n}")


if __name__ == "__main__":
    parsed = parse()
    if parsed.cmd == "status":
        status(parsed)
    elif parsed.cmd == "amostra":
        run(parsed, parsed.n, True)
    else:
        run(parsed, parsed.ate, False)
