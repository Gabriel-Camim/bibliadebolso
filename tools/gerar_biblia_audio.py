"""Gera a narração da Bíblia inteira com a voz da ElevenLabs, uma faixa por capítulo, no seu PC.

Saída (pasta --saida, padrão ./biblia-audio):
    GEN/001.mp3   GEN/001.json   ...   index.json   narracao.json
O .json traz a duração e o instante em que começa cada versículo ({"d":152.3,"v":[[0,0.0],[1,3.1],[2,9.8]...]}),
que o leitor usa para destacar o versículo e virar a página sozinho.

Antes de gastar:
    python tools/gerar_biblia_audio.py --dry-run               conta os caracteres e estima o custo, sem chamar nada
    python tools/gerar_biblia_audio.py --pilot                 gera 6 capítulos de teste (João 1, Salmo 23, Gênesis 1...)
Depois:
    python tools/gerar_biblia_audio.py --canon                 só os 66 livros (sem os deuterocanônicos)
    python tools/gerar_biblia_audio.py                         tudo
Pode parar (Ctrl+C) e rodar de novo: o que já está pronto é pulado.

A chave vem da variável ELEVENLABS_API_KEY (ou do arquivo .env desta pasta). Ela nunca é impressa.
A voz e o modelo devem ser os mesmos de /ademir/ia: --voice-id e --model (ou ELEVENLABS_VOICE_ID / ELEVENLABS_MODEL).
"""
import argparse
import base64
import json
import os
import random
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import bible_narration as bn  # noqa: E402

API = os.getenv("ELEVENLABS_API_BASE", "https://api.elevenlabs.io")
CREDIT_FACTOR = {"flash": 0.5, "turbo": 0.5}         # modelos Flash/Turbo gastam meio crédito por caractere
lock = threading.Lock()
state = {"chars": 0, "chapters": 0, "stop": False, "context_ok": True, "timestamps_ok": True}


def load_env():
    env = ROOT / ".env"
    if env.exists():
        for line in env.read_text(encoding="utf-8", errors="ignore").splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                key, _, value = line.partition("=")
                os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def credit_factor(model):
    return next((f for word, f in CREDIT_FACTOR.items() if word in model), 1.0)


def tts(chunk, args, previous, following):
    """Um pedaço → (bytes do mp3, alinhamento|None). Tenta de novo em 429/5xx; desiste dos extras que a API recusar."""
    for attempt in range(8):
        with lock:
            use_ts, use_ctx = state["timestamps_ok"], state["context_ok"]
        body = {"text": chunk["text"], "model_id": args.model,
                "voice_settings": {"stability": args.stability, "similarity_boost": 0.75, "style": args.style,
                                   "use_speaker_boost": True, "speed": args.speed}}
        if use_ctx and previous:
            body["previous_text"] = previous[-400:]
        if use_ctx and following:
            body["next_text"] = following[:400]
        path = f"/v1/text-to-speech/{args.voice_id}" + ("/with-timestamps" if use_ts else "")
        try:
            r = requests.post(API + path, params={"output_format": "mp3_44100_32"}, json=body, timeout=(10, 240),
                              headers={"xi-api-key": os.environ["ELEVENLABS_API_KEY"], "Accept": "application/json" if use_ts else "audio/mpeg"})
        except requests.RequestException:
            time.sleep(min(60, 2 ** attempt + random.random()))
            continue
        if r.status_code == 200:
            if use_ts:
                data = r.json()
                return base64.b64decode(data["audio_base64"]), data.get("alignment")
            return r.content, None
        detail = r.text[:200].replace("\n", " ")
        if r.status_code in (400, 404, 422):
            with lock:
                if use_ctx and ("previous_text" in detail or "next_text" in detail):
                    state["context_ok"] = False
                    print("  (este modelo não aceita contexto entre pedaços; seguindo sem)")
                    continue
                if use_ts:
                    state["timestamps_ok"] = False
                    print(f"  (o endpoint com tempos recusou: HTTP {r.status_code} {detail[:100]}). Seguindo com tempos estimados.")
                    continue
            raise SystemExit(f"A ElevenLabs recusou o pedido: HTTP {r.status_code} {detail}")
        if r.status_code in (401, 403):
            raise SystemExit(f"Chave recusada (HTTP {r.status_code}): {detail}")
        if r.status_code == 402 or "quota" in detail.lower():
            raise SystemExit(f"Créditos acabaram ou plano sem acesso: {detail}\nO que já foi gerado está salvo; rode de novo depois de recarregar.")
        wait = float(r.headers.get("retry-after") or min(90, 3 * 2 ** attempt))
        time.sleep(wait + random.random())
    raise RuntimeError("a ElevenLabs não respondeu depois de várias tentativas")


def narrate(book, chapter, args):
    db = bn._connect()          # sqlite não aceita a mesma conexão em várias threads
    verses = bn.chapter_verses(book, chapter, db)
    if not verses:
        return None
    chunks = bn.build_chunks(book, chapter, verses, args.max_chunk)
    audio, timings, offset, estimated = b"", [], 0.0, False
    for i, chunk in enumerate(chunks):
        if state["stop"]:
            raise KeyboardInterrupt
        previous = chunks[i - 1]["text"] if i else ""
        following = chunks[i + 1]["text"] if i + 1 < len(chunks) else ""
        data, alignment = tts(chunk, args, previous, following)
        seconds = bn.mp3_seconds(data)
        if alignment:
            timings += bn.timings_from_alignment(chunk["marks"], alignment, offset)
        else:
            estimated = True
            timings += bn.timings_estimated(chunk["marks"], chunk["text"], seconds, offset)
        audio, offset = audio + data, offset + seconds
        with lock:
            state["chars"] += len(chunk["text"])
    bn.write_chapter(args.saida, book, chapter, audio, timings, estimated)
    return sum(len(c["text"]) for c in chunks)


def main():
    load_env()
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--saida", default="biblia-audio")
    p.add_argument("--voice-id", default=os.getenv("ELEVENLABS_VOICE_ID", ""))
    p.add_argument("--model", default=os.getenv("ELEVENLABS_MODEL", "eleven_v4"))
    p.add_argument("--stability", type=float, default=0.5)
    p.add_argument("--style", type=float, default=0.2)
    p.add_argument("--speed", type=float, default=0.95)
    p.add_argument("--livros", help="códigos separados por vírgula, ex.: JHN,PSA")
    p.add_argument("--canon", action="store_true", help="só os 66 livros (sem deuterocanônicos)")
    p.add_argument("--pilot", action="store_true", help="só 6 capítulos de teste")
    p.add_argument("--dry-run", action="store_true", help="conta e estima; não chama a ElevenLabs")
    p.add_argument("--workers", type=int, default=3, help="capítulos ao mesmo tempo (limite do seu plano)")
    p.add_argument("--preco-por-mil", type=float, default=0.10, help="US$ por 1.000 créditos (veja o seu plano)")
    p.add_argument("--teto", type=float, default=0.0, help="para quando o gasto estimado passar disso, em US$ (0 = sem teto)")
    p.add_argument("--max-chunk", type=int, default=bn.MAX_CHUNK)
    p.add_argument("--refazer", action="store_true", help="gera de novo mesmo o que já existe")
    p.add_argument("--indice", action="store_true", help="só refaz o index.json")
    args = p.parse_args()

    if args.indice:
        print(f"index.json refeito: {sum(len(v) for v in bn.build_index(args.saida).values())} capítulos")
        return
    db = bn._connect()
    if args.pilot:
        chapters = list(bn.PILOT)
    else:
        books = args.livros.upper().split(",") if args.livros else (bn.CANON if args.canon else None)
        chapters = bn.all_chapters(books, db)
    todo = [c for c in chapters if args.refazer or not bn.chapter_done(args.saida, *c)]
    chars = bn.count_chars(todo, db, args.max_chunk)
    factor = credit_factor(args.model)
    credits = chars * factor
    cost = credits / 1000 * args.preco_por_mil
    hours = chars / 900 / 60            # ~900 caracteres por minuto de fala
    print(f"Capítulos: {len(todo)} a gerar de {len(chapters)} (já prontos: {len(chapters) - len(todo)})")
    print(f"Caracteres: {chars:,}".replace(",", ".") + f" · créditos estimados: {credits:,.0f}".replace(",", ".") +
          f" · custo estimado: US$ {cost:,.0f} (a US$ {args.preco_por_mil:.2f} por mil créditos)")
    print(f"Duração aproximada: {hours:,.0f} h · espaço aproximado: {hours * 3600 * bn.BITRATE / 8 / 1e9:.2f} GB")
    if args.dry_run or not todo:
        return
    if not os.getenv("ELEVENLABS_API_KEY"):
        raise SystemExit("Falta a chave: defina ELEVENLABS_API_KEY (variável de ambiente ou arquivo .env).")
    if not args.voice_id:
        raise SystemExit("Informe a voz: --voice-id (o mesmo de /ademir/ia) ou a variável ELEVENLABS_VOICE_ID.")
    out = Path(args.saida)
    out.mkdir(parents=True, exist_ok=True)
    sig = {"voice_id": args.voice_id, "model": args.model, "stability": args.stability, "style": args.style, "speed": args.speed}
    sig_file = out / "narracao.json"
    if sig_file.exists() and not args.refazer:
        old = json.loads(sig_file.read_text(encoding="utf-8"))
        if {k: old.get(k) for k in sig} != sig:
            raise SystemExit("A voz, o modelo ou os ajustes mudaram em relação ao que já foi gerado nesta pasta.\n"
                             "Misturar vozes numa Bíblia soa estranho. Use uma pasta nova (--saida) ou --refazer.")
    sig_file.write_text(json.dumps({**sig, "criado": time.strftime("%Y-%m-%d %H:%M")}, indent=1), encoding="utf-8")

    started, done = time.time(), 0
    try:
        with ThreadPoolExecutor(max_workers=max(1, args.workers)) as pool:
            futures = {}
            for book, chapter in todo:
                futures[pool.submit(narrate, book, chapter, args)] = (book, chapter)
            for future in as_completed(futures):
                book, chapter = futures[future]
                try:
                    future.result()
                except KeyboardInterrupt:
                    raise
                except Exception as exc:
                    print(f"  ! {book} {chapter}: {exc}")
                    continue
                done += 1
                spent = state["chars"] * factor / 1000 * args.preco_por_mil
                rate = state["chars"] / max(1, time.time() - started)
                left = (chars - state["chars"]) / max(1, rate)
                print(f"[{done}/{len(todo)}] {book} {chapter:>3} · gasto ~US$ {spent:,.2f} · faltam ~{left / 60:,.0f} min", flush=True)
                if args.teto and spent >= args.teto:
                    print(f"Teto de US$ {args.teto:.2f} atingido. Parando; rode de novo para continuar.")
                    state["stop"] = True
                    for f in futures:
                        f.cancel()
                    break
    except KeyboardInterrupt:
        state["stop"] = True
        print("\nInterrompido. O que terminou está salvo.")
    finally:
        index = bn.build_index(out)
        print(f"Pronto: {sum(len(v) for v in index.values())} capítulos na pasta {out}")


if __name__ == "__main__":
    main()
