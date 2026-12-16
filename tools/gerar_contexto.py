#!/usr/bin/env python3
"""Gera, uma única vez, o contexto padronizado de cada versículo com a API de lote da OpenAI.

O resultado vai para data/contexto.sqlite3 (arquivo só de leitura para o site). O site
mostra esse texto com efeito de digitação; nenhum visitante gasta IA para ver o contexto.

Uso (na pasta do projeto, com OPENAI_API_KEY no ambiente ou no .env):
  python tools/gerar_contexto.py estimar            custo aproximado, sem gastar nada
  python tools/gerar_contexto.py rapido --n 20      gera 20 versículos agora, para avaliar a qualidade
  python tools/gerar_contexto.py enviar             prepara e envia os lotes (metade do preço)
  python tools/gerar_contexto.py status             mostra o andamento dos lotes
  python tools/gerar_contexto.py baixar             baixa o que terminou e grava no banco
Dá para interromper e repetir qualquer etapa: só o que falta é enviado ou baixado.
A chave nunca é impressa.
"""
import argparse
from contextlib import closing
import json
import os
import sqlite3
import sys
import time
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import corpus  # noqa: E402
from ai_context import BOOK_INTRO  # noqa: E402
import telemetry  # noqa: E402

MODEL = os.getenv("CONTEXT_MODEL", "gpt-6-luna")
OUT = ROOT / "data" / "contexto.sqlite3"
WORK = ROOT / "instance" / "contexto_lotes"
STATE = WORK / "estado.json"
API = "https://api.openai.com/v1"
CHUNK = int(os.getenv("CONTEXT_CHUNK", "1500"))
PRICE_IN, PRICE_OUT = 0.05 / 1e6, 0.25 / 1e6   # gpt-6-luna em lote (metade do preço normal), US$ por token; confira a tabela atual

SYSTEM = """Você escreve notas de estudo para um site de Bíblia em português do Brasil. O texto bíblico é a Bíblia Portuguesa Mundial (BPM).
Para o versículo indicado, escreva exatamente cinco campos, em português simples e caloroso, sem jargão e sem sermão:
- titulo: de 2 a 6 palavras que nomeiam o tema do versículo.
- contexto: 2 a 3 frases. Quem fala ou escreve, para quem, em que situação, e o gênero do livro. Use o que o texto e os versículos vizinhos mostram.
- significado: 2 a 3 frases sobre o que o versículo afirma, em palavras simples.
- aplicacao: 1 a 2 frases com uma aplicação concreta e humilde para o dia a dia.
- reflexao: uma única pergunta aberta para a pessoa pensar.
Regras: não invente fatos históricos, datas, palavras hebraicas ou gregas, nem referências. Se o contexto não for certo, escreva com cautela ("provavelmente", "o texto sugere"). Fale de modo respeitoso a católicos, ortodoxos e protestantes, sem tomar partido em temas disputados. Não cite outros versículos por número, a menos que seja indispensável. Nada de emojis nem Markdown. Cada campo é texto corrido, sem listas."""

SCHEMA = {"type": "json_schema", "json_schema": {"name": "nota", "strict": True, "schema": {
    "type": "object", "additionalProperties": False,
    "required": ["titulo", "contexto", "significado", "aplicacao", "reflexao"],
    "properties": {k: {"type": "string"} for k in ("titulo", "contexto", "significado", "aplicacao", "reflexao")}}}}


def key():
    value = os.getenv("OPENAI_API_KEY")
    if not value:
        env = ROOT / ".env"
        if env.exists():
            for line in env.read_text(encoding="utf-8").splitlines():
                if line.startswith("OPENAI_API_KEY="):
                    value = line.split("=", 1)[1].strip().strip('"\'')
    if not value:
        sys.exit("Defina OPENAI_API_KEY (no ambiente ou no .env).")
    return value


def headers():
    return {"Authorization": f"Bearer {key()}"}


def database():
    OUT.parent.mkdir(exist_ok=True)
    db = sqlite3.connect(OUT)
    db.execute("""CREATE TABLE IF NOT EXISTS contexto(
        verse_id INTEGER PRIMARY KEY, titulo TEXT NOT NULL, contexto TEXT NOT NULL, significado TEXT NOT NULL,
        aplicacao TEXT NOT NULL, reflexao TEXT NOT NULL, model TEXT, created INTEGER)""")
    return db


def pending_ids(db):
    with closing(corpus._connect()) as source:
        ids = [r[0] for r in source.execute("SELECT verse_id FROM readings ORDER BY position")]
    done = {r[0] for r in db.execute("SELECT verse_id FROM contexto")}
    return [i for i in ids if i not in done]


def neighbors(source, verse):
    rows = source.execute("""SELECT verse, text FROM verses WHERE book_code=? AND chapter=? AND id<>?
                             AND start_verse BETWEEN ? AND ? ORDER BY start_verse""",
                          (verse["book_code"], verse["chapter"], verse["id"],
                           verse["start_verse"] - 2, verse["end_verse"] + 2)).fetchall()
    return "\n".join(f"{r['verse']}. {r['text']}" for r in rows) or "(nenhum)"


def request_body(source, verse_id):
    verse = corpus._public(source.execute(f"SELECT {corpus.FIELDS} FROM verses WHERE id=?", (verse_id,)).fetchone())
    prompt = (f"Livro: {verse['book']} ({BOOK_INTRO.get(verse['book_code'], '')})\n"
              f"Versículo: {verse['reference']}\n{verse['text']}\n\nVersículos vizinhos para entender o contexto:\n{neighbors(source, verse)}")
    return {"model": MODEL, **telemetry.sampling(MODEL, 0.4), "max_completion_tokens": 600, "response_format": SCHEMA, "store": False,
            "messages": [{"role": "system", "content": SYSTEM}, {"role": "user", "content": prompt}]}


def save(db, verse_id, payload):
    note = json.loads(payload)
    if not all(isinstance(note.get(f), str) and note[f].strip() for f in ("titulo", "contexto", "significado", "aplicacao", "reflexao")):
        raise ValueError("campos vazios")
    db.execute("INSERT OR REPLACE INTO contexto VALUES(?,?,?,?,?,?,?,?)",
               (verse_id, *(note[f].strip() for f in ("titulo", "contexto", "significado", "aplicacao", "reflexao")), MODEL, int(time.time())))


def estimate(args):
    db = database()
    ids = pending_ids(db)
    with closing(corpus._connect()) as source:
        sample = [request_body(source, i) for i in ids[:50]]
    chars = sum(len(m["content"]) for body in sample for m in body["messages"]) / max(1, len(sample))
    tokens_in = chars / 3.6
    tokens_out = 260
    cost = len(ids) * (tokens_in * PRICE_IN + tokens_out * PRICE_OUT)
    print(f"{len(ids)} versículos pendentes. Cerca de {tokens_in:.0f} tokens de entrada e {tokens_out} de saída cada.")
    print(f"Custo aproximado em lote com {MODEL}: US$ {cost:.2f} (confira os preços atuais da OpenAI).")


def quick(args):
    db = database()
    ids = pending_ids(db)[:args.n] if not args.verse else [args.verse]
    with closing(corpus._connect()) as source:
        for verse_id in ids:
            body = request_body(source, verse_id)
            reply = requests.post(f"{API}/chat/completions", headers=headers(), json=body, timeout=60)
            reply.raise_for_status()
            content = reply.json()["choices"][0]["message"]["content"]
            save(db, verse_id, content)
            db.commit()
            verse = corpus.verse_by_id(verse_id)
            note = json.loads(content)
            print(f"\n{verse['reference']}: {verse['text']}\n  [{note['titulo']}]\n  {note['contexto']}\n  {note['significado']}\n  {note['aplicacao']}\n  ? {note['reflexao']}")


def load_state():
    return json.loads(STATE.read_text()) if STATE.exists() else {"batches": []}


def send(args):
    db = database()
    WORK.mkdir(parents=True, exist_ok=True)
    state = load_state()
    queued = {i for b in state["batches"] for i in b["ids"]}
    ids = [i for i in pending_ids(db) if i not in queued]
    if not ids:
        print("Nada novo para enviar.")
        return
    print(f"{len(ids)} versículos para enviar em lotes de {CHUNK}.")
    with closing(corpus._connect()) as source:
        for start in range(0, len(ids), CHUNK):
            part = ids[start:start + CHUNK]
            path = WORK / f"lote_{len(state['batches']) + 1:03d}.jsonl"
            with path.open("w", encoding="utf-8") as handle:
                for verse_id in part:
                    handle.write(json.dumps({"custom_id": str(verse_id), "method": "POST", "url": "/v1/chat/completions",
                                             "body": request_body(source, verse_id)}, ensure_ascii=False) + "\n")
            with path.open("rb") as handle:
                upload = requests.post(f"{API}/files", headers=headers(), data={"purpose": "batch"}, files={"file": handle}, timeout=300)
            upload.raise_for_status()
            batch = requests.post(f"{API}/batches", headers=headers(), timeout=60, json={
                "input_file_id": upload.json()["id"], "endpoint": "/v1/chat/completions", "completion_window": "24h"})
            if batch.status_code != 200:
                print("A OpenAI recusou o lote:", batch.json().get("error", {}).get("message", batch.status_code))
                print("Se for limite de fila, rode 'baixar', espere terminar e rode 'enviar' de novo.")
                break
            state["batches"].append({"id": batch.json()["id"], "ids": part, "imported": False})
            STATE.write_text(json.dumps(state))
            print(f"Lote {batch.json()['id']} enviado ({len(part)}).")


def status(args):
    state = load_state()
    for batch in state["batches"]:
        info = requests.get(f"{API}/batches/{batch['id']}", headers=headers(), timeout=30).json()
        counts = info.get("request_counts", {})
        print(batch["id"], info.get("status"), f"{counts.get('completed', 0)}/{counts.get('total', len(batch['ids']))} ok, {counts.get('failed', 0)} falhas",
              "(já importado)" if batch["imported"] else "")


def download(args):
    db = database()
    state = load_state()
    total = failed = 0
    for batch in state["batches"]:
        if batch["imported"]:
            continue
        info = requests.get(f"{API}/batches/{batch['id']}", headers=headers(), timeout=30).json()
        if info.get("status") not in ("completed", "expired", "cancelled") or not info.get("output_file_id"):
            print(batch["id"], "ainda em", info.get("status"))
            continue
        raw = requests.get(f"{API}/files/{info['output_file_id']}/content", headers=headers(), timeout=300)
        raw.raise_for_status()
        for line in raw.text.splitlines():
            row = json.loads(line)
            try:
                body = row["response"]["body"]
                if row["response"]["status_code"] != 200 or body["choices"][0]["finish_reason"] != "stop":
                    raise ValueError("resposta incompleta")
                save(db, int(row["custom_id"]), body["choices"][0]["message"]["content"])
                total += 1
            except (KeyError, ValueError, TypeError):
                failed += 1
        db.commit()
        batch["imported"] = info.get("status") == "completed"
        STATE.write_text(json.dumps(state))
    left = len(pending_ids(db))
    print(f"{total} gravados, {failed} falharam. Faltam {left}. Rode 'enviar' de novo para refazer o que falhou.")
    if left == 0:
        db.execute("VACUUM")
        print(f"Pronto: {OUT} ({OUT.stat().st_size / 1e6:.1f} MB). Copie este arquivo para data/ no servidor.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("estimar").set_defaults(fn=estimate)
    quick_parser = sub.add_parser("rapido")
    quick_parser.add_argument("--n", type=int, default=10)
    quick_parser.add_argument("--verse", type=int)
    quick_parser.set_defaults(fn=quick)
    sub.add_parser("enviar").set_defaults(fn=send)
    sub.add_parser("status").set_defaults(fn=status)
    sub.add_parser("baixar").set_defaults(fn=download)
    parsed = parser.parse_args()
    parsed.fn(parsed)
