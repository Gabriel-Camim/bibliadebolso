"""Geração das trilhas profundas em lote com a API da Anthropic (modo econômico escolhido pelo dono).

Fluxo, uma etapa por comando (cada etapa grava em data/trilhas/_trabalho/, nada vai para o site sozinho):

  1. roteiro <slug> --familia F --titulo "..." --pedido "..." --licoes N
        Uma chamada ao Sonnet 5.5 propõe o roteiro (passagens e títulos). Uma pessoa revisa o arquivo
        _trabalho/roteiros/<slug>.json antes de seguir. Referências inexistentes são recusadas na hora.
  2. enviar <slug> [<slug> ...]
        Manda um lote: uma lição por pedido, Sonnet 5.5 escreve recebendo o texto real das passagens.
  3. receber <id-do-lote>
        Baixa o resultado, monta _trabalho/rascunhos/<slug>.json e roda o conferidor automático.
        Em seguida manda o lote de crítica (Haiku 5.5), que lê o texto real de cada conexão.
  4. receber <id-do-lote-de-critica>
        Grava _trabalho/rascunhos/<slug>.critica.json com nota de 1 a 5 e problemas por lição.
  validar
        Confere todos os roteiros sem custo (referências, campos, capa). Rode antes de enviar.
  5. publicar <slug>
        Só copia para data/trilhas/ se o conferidor não achar nada. A revisão humana vem antes disso.

Credenciais: `ant auth login` (ou ANTHROPIC_API_KEY). Instale com `pip install anthropic`.
A rede do ambiente da nuvem não alcança a API; rode no seu computador.
"""
import argparse
import json
import re
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import trails_deep  # noqa: E402
from trails_content import FAMILIES  # noqa: E402

WRITER_MODEL = "claude-sonnet-5-5"
REVIEWER_MODEL = "claude-haiku-5-5"
WORK = trails_deep.DIR / "_trabalho"
PILOT = trails_deep.DIR / "perdidos-e-achados.json"

STYLE = """Você escreve lições de estudo bíblico para o bibliadebolso.com, em português do Brasil, para leitores de
várias igrejas cristãs (católicos, evangélicos, ortodoxos) e para quem está começando.

Regras de conteúdo:
- O texto bíblico vem da Bíblia Portuguesa Mundial e é entregue a você. Só cite entre aspas duplas trechos que
  aparecem IGUAIS nas passagens recebidas (principal, apoio ou conexões). Qualquer outra citação usa aspas simples ‘ ’.
- Referências no formato do sistema: [CÓDIGO, capítulo, primeiro, último], com códigos como GEN, EXO, PSA, ISA, MAT,
  MRK, LUK, JHN, ACT, ROM. Use apenas referências que você tem certeza que existem e dizem o que você afirma.
- Curiosidade: marque "consenso" (estudiosos concordam), "tradicao" (vem da tradição, sem prova) ou "debate".
  Na dúvida, prefira "debate" ou corte a curiosidade. Nada de números, datas ou nomes inventados.
- Palavra-chave em hebraico ou grego só quando o significado é consolidado; senão, null.
- Temas em que as tradições discordam (batismo, eucaristia, Maria, fim dos tempos): "cristãos de diferentes
  tradições entendem...". Nunca linguagem contra judeus (diga "alguns fariseus", "líderes do templo").
- Tom: claro, caloroso, sem jargão, sem promessas de prosperidade, sem culpa. Frases curtas.
- Não use travessão (—). Use vírgula, dois-pontos ou ponto.

Tamanhos: titulo até 70 caracteres; abertura 200 a 450; contexto 400 a 900; ensinamento com 3 parágrafos;
3 a 5 conexoes, cada uma explicando por que a ligação importa; pergunta até 240; pratica até 260;
oracao até 340; frase até 150 e terminando com a referência entre parênteses.

Responda SOMENTE com o JSON da lição, sem texto antes ou depois."""

REVIEW = """Você revisa lições de estudo bíblico antes da revisão humana. Receberá a lição em JSON e o texto real de
todas as passagens que ela usa. Verifique: (1) cada conexão diz algo que o versículo realmente diz; (2) citações e
fatos históricos plausíveis e sem invenção; (3) a curiosidade está marcada de forma honesta; (4) não toma partido
de uma denominação; (5) tom acolhedor e claro. Responda SOMENTE com JSON:
{"nota": 1-5, "problemas": ["..."], "sugestoes": ["..."]}"""

LESSON_KEYS = ("titulo", "passagem", "apoio", "abertura", "contexto", "ensinamento", "palavra_chave", "conexoes",
               "curiosidade", "pergunta", "pergunta_grupo", "pratica", "oracao", "frase")


def _client():
    try:
        import anthropic
    except ImportError:
        sys.exit("Instale o SDK: pip install anthropic")
    return anthropic.Anthropic()


def _text_of(*ref):
    if len(ref) != 4 or not isinstance(ref[0], str) or not all(isinstance(x, int) for x in ref[1:]):
        raise ValueError(f"referência fora do formato [LIVRO, capítulo, primeiro, último]: {list(ref)}")
    book, chapter, first, last = ref
    rows = trails_deep.passage(book, chapter, first, last)
    if not rows:
        raise ValueError(f"referência inexistente: {book} {chapter}:{first}-{last}")
    return f"{trails_deep.ref_label(book, chapter, first, last)}\n" + "\n".join(f"{r['verse']} {r['text']}" for r in rows)


def _json_from(text):
    match = re.search(r"\{.*\}", text, re.S)
    if not match:
        raise ValueError("resposta sem JSON")
    return json.loads(match.group(0))


def _message_text(message):
    return "".join(block.text for block in message.content if block.type == "text")


def _example():
    pilot = json.loads(PILOT.read_text(encoding="utf-8"))
    return json.dumps(pilot["lessons"][2], ensure_ascii=False, indent=1)


def _system():
    # Bloco fixo e igual em todos os pedidos: o cache de prompt barateia a entrada repetida.
    return [{"type": "text", "text": STYLE + "\n\nExemplo de lição aprovada (formato e profundidade):\n" + _example(),
             "cache_control": {"type": "ephemeral"}}]


def _save(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    text = data if isinstance(data, str) else json.dumps(data, ensure_ascii=False, indent=1) + "\n"
    path.write_text(text, encoding="utf-8")


# ───────────── 1. roteiro ─────────────

def cmd_outline(args):
    families = {f[0] for f in FAMILIES}
    if args.familia not in families:
        sys.exit(f"família deve ser uma de: {', '.join(sorted(families))}")
    prompt = (f"Proponha o roteiro de uma trilha de estudo com {args.licoes} lições.\nTítulo: {args.titulo}\n"
              f"Família: {args.familia}\nPedido: {args.pedido}\n\nResponda SOMENTE com JSON: "
              '{"description": "...", "need": "para quem é, em uma frase", "introducao": "...", '
              '"levar": ["3 itens"], "licoes": [{"titulo": "...", "passagem": ["LUK", 15, 1, 7], '
              '"apoio": [["MAT", 18, 12, 14]], "foco": "o que a lição quer ensinar"}]}\n'
              "Cada passagem principal com 5 a 25 versículos.")
    message = _client().messages.create(model=WRITER_MODEL, max_tokens=16000, system=_system(),
                                        output_config={"effort": "medium"},
                                        messages=[{"role": "user", "content": prompt}])
    path = WORK / "roteiros" / f"{args.slug}.json"
    _save(path.with_suffix(".bruto.txt"), _message_text(message))   # a chamada paga nunca se perde
    outline = _json_from(_message_text(message))
    outline.update(slug=args.slug, title=args.titulo, family=args.familia)
    _save(path, outline)
    problems = check_outline(outline)
    print(f"Roteiro em {path}.")
    if problems:
        print("Corrija antes de enviar (validar mostra de novo):\n - " + "\n - ".join(problems))
    else:
        print(f"Conferido. Revise as passagens antes de `enviar {args.slug}`.")


def check_outline(outline):
    """Conferência sem custo de um roteiro: campos, cores, cena da capa e toda referência existindo na Bíblia do site."""
    from trails_content import CATEGORIES, COVERS
    problems = []
    for key in ("slug", "title", "family", "category", "icon", "colors", "description", "need", "introducao", "levar", "licoes"):
        if not outline.get(key):
            problems.append(f"campo ausente: {key}")
    if outline.get("family") not in {f[0] for f in FAMILIES}:
        problems.append("família inválida")
    if outline.get("category") not in {c[0] for c in CATEGORIES}:
        problems.append("categoria inválida")
    if outline.get("cover") not in set(COVERS.values()) | {"colinas"}:
        problems.append(f"cena de capa inválida: {outline.get('cover')}")
    if len(outline.get("colors", [])) != 3:
        problems.append("colors precisa de 3 cores")
    for n, lesson in enumerate(outline.get("licoes", []), 1):
        for ref in [lesson.get("passagem"), *lesson.get("apoio", [])]:
            try:
                _text_of(*ref)
            except (TypeError, ValueError) as error:
                problems.append(f"lição {n}: {error}")
        if lesson.get("chave"):
            try:
                _text_of(lesson["chave"][0], lesson["chave"][1], lesson["chave"][2], lesson["chave"][2])
            except (TypeError, ValueError) as error:
                problems.append(f"lição {n}: chave {error}")
        if not lesson.get("titulo") or not lesson.get("foco"):
            problems.append(f"lição {n}: falta título ou foco")
    return problems


def cmd_validate(args):
    files = sorted((WORK / "roteiros").glob("*.json"))
    total, bad = 0, 0
    for path in files:
        outline = json.loads(path.read_text(encoding="utf-8"))
        problems = check_outline(outline)
        total += len(outline.get("licoes", []))
        print(f"{path.stem}: {len(outline.get('licoes', []))} lições, " + ("ok" if not problems else f"{len(problems)} problema(s)"))
        for item in problems:
            print("   -", item)
        bad += bool(problems)
    print(f"{len(files)} roteiros, {total} lições, {bad} com problema")
    return 1 if bad else 0


# ───────────── 2. enviar (redação) ─────────────

def _lesson_request(outline, index, lesson):
    parts = [_text_of(*lesson["passagem"])] + [_text_of(*ref) for ref in lesson.get("apoio", [])]
    prompt = (f"Trilha: {outline['title']} ({outline['family']}). Lição {index + 1} de {len(outline['licoes'])}.\n"
              f"Título sugerido: {lesson['titulo']}\nFoco: {lesson.get('foco', '')}\n"
              f"passagem = {json.dumps(lesson['passagem'])}; apoio = {json.dumps(lesson.get('apoio', []))}\n\n"
              "Texto das passagens:\n\n" + "\n\n".join(parts) +
              f"\n\nEscreva a lição com exatamente estas chaves: {', '.join(LESSON_KEYS)}.")
    return {"custom_id": f"escrever__{outline['slug']}__{index}",
            "params": {"model": WRITER_MODEL, "max_tokens": 16000, "system": _system(),
                       "output_config": {"effort": "medium"},
                       "messages": [{"role": "user", "content": prompt}]}}


def build_write_requests(slugs):
    requests = []
    for slug in slugs:
        outline = json.loads((WORK / "roteiros" / f"{slug}.json").read_text(encoding="utf-8"))
        requests += [_lesson_request(outline, i, lesson) for i, lesson in enumerate(outline["licoes"])]
    return requests


def cmd_send(args):
    requests = build_write_requests(args.slugs)
    batch = _client().messages.batches.create(requests=requests)
    _save(WORK / "lotes" / f"{batch.id}.json", {"tipo": "escrever", "slugs": args.slugs, "pedidos": len(requests)})
    print(f"Lote {batch.id} com {len(requests)} lições enviado. Em até 24 h: receber {batch.id}")


# ───────────── 3 e 4. receber ─────────────

def _assemble(slug, lessons):
    outline = json.loads((WORK / "roteiros" / f"{slug}.json").read_text(encoding="utf-8"))
    draft = {key: outline.get(key) for key in ("slug", "title", "family", "description", "need", "introducao", "levar")}
    draft.update(category=outline.get("category", "jesus"), icon=outline.get("icon", "book"),
                 colors=outline.get("colors", ["#3d3a5c", "#5b5784", "#efe2b8"]), minutes=outline.get("minutes", 12),
                 level="Profundo", encerramento=outline.get("encerramento", ""), next=None, closing=None,
                 revisao={"feito_por": f"Escrito com {WRITER_MODEL}, criticado por {REVIEWER_MODEL}.", "data": None, "versao": 1},
                 lessons=[lessons[i] for i in sorted(lessons)])
    draft["cover"] = outline.get("cover", "colinas")
    draft["deuterocanonico"] = bool(outline.get("deuterocanonico"))
    # Passagens e versículo-chave vêm do roteiro aprovado, nunca da redação (o progresso depende delas).
    for i, lesson in zip(sorted(lessons), draft["lessons"]):
        planned = outline["licoes"][i]
        lesson["passagem"], lesson["apoio"] = planned["passagem"], planned.get("apoio", [])
        if planned.get("chave"):
            lesson["chave"] = planned["chave"]
    return draft


def _review_request(slug, index, lesson):
    refs = [lesson["passagem"], *lesson.get("apoio", []), *[c["ref"] for c in lesson.get("conexoes", [])]]
    texts = []
    for ref in refs:
        try:
            texts.append(_text_of(*ref))
        except ValueError as error:
            texts.append(f"[{error}]")
    content = "Lição:\n" + json.dumps(lesson, ensure_ascii=False) + "\n\nTexto real das passagens:\n\n" + "\n\n".join(texts)
    return {"custom_id": f"criticar__{slug}__{index}",
            "params": {"model": REVIEWER_MODEL, "max_tokens": 4000, "system": REVIEW,
                       "output_config": {"effort": "low"}, "messages": [{"role": "user", "content": content}]}}


def cmd_receive(args):
    client = _client()
    batch = client.messages.batches.retrieve(args.batch_id)
    if batch.processing_status != "ended":
        sys.exit(f"Lote ainda em {batch.processing_status}. Tente mais tarde.")
    by_slug, failed = {}, []
    for result in client.messages.batches.results(args.batch_id):
        kind, slug, index = result.custom_id.split("__")
        if result.result.type != "succeeded":
            failed.append(result.custom_id)
            continue
        try:
            by_slug.setdefault(slug, {})[int(index)] = _json_from(_message_text(result.result.message))
        except (ValueError, json.JSONDecodeError):
            failed.append(result.custom_id)
    if failed:
        print("Sem resultado utilizável (reenvie):", ", ".join(failed))
    if kind == "criticar":
        for slug, notes in by_slug.items():
            _save(WORK / "rascunhos" / f"{slug}.critica.json", [notes[i] for i in sorted(notes)])
            low = [i + 1 for i in sorted(notes) if notes[i].get("nota", 0) < 4]
            print(f"{slug}: crítica salva; lições com nota abaixo de 4: {low or 'nenhuma'}")
        return
    reviews = []
    for slug, lessons in by_slug.items():
        draft = _assemble(slug, lessons)
        _save(WORK / "rascunhos" / f"{slug}.json", draft)
        problems = trails_deep.check(draft)
        print(f"{slug}: {len(lessons)} lições, conferidor: {'ok' if not problems else f'{len(problems)} problema(s)'}")
        for item in problems:
            print("   -", item)
        reviews += [_review_request(slug, i, lessons[i]) for i in sorted(lessons)]
    if reviews and not args.sem_critica:
        review = client.messages.batches.create(requests=reviews)
        _save(WORK / "lotes" / f"{review.id}.json", {"tipo": "criticar", "slugs": list(by_slug), "pedidos": len(reviews)})
        print(f"Lote de crítica {review.id} enviado. Depois: receber {review.id}")


# ───────────── 5. publicar ─────────────

def cmd_publish(args):
    source = WORK / "rascunhos" / f"{args.slug}.json"
    draft = json.loads(source.read_text(encoding="utf-8"))
    problems = trails_deep.check(draft)
    if problems:
        sys.exit("Não publicado; o conferidor encontrou:\n - " + "\n - ".join(problems))
    if not args.revisado_por:
        sys.exit("Informe quem revisou: --revisado-por 'Nome'")
    from datetime import date
    draft["revisao"].update(data=date.today().isoformat(), revisor=args.revisado_por)
    _save(trails_deep.DIR / f"{args.slug}.json", draft)
    print(f"Publicada em data/trilhas/{args.slug}.json. Rode os testes e faça o commit.")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd", required=True)
    outline = sub.add_parser("roteiro")
    outline.add_argument("slug")
    outline.add_argument("--familia", required=True)
    outline.add_argument("--titulo", required=True)
    outline.add_argument("--pedido", required=True)
    outline.add_argument("--licoes", type=int, default=7)
    send = sub.add_parser("enviar")
    send.add_argument("slugs", nargs="+")
    receive = sub.add_parser("receber")
    receive.add_argument("batch_id")
    receive.add_argument("--sem-critica", action="store_true")
    sub.add_parser("validar")
    publish = sub.add_parser("publicar")
    publish.add_argument("slug")
    publish.add_argument("--revisado-por")
    args = parser.parse_args(argv)
    {"roteiro": cmd_outline, "enviar": cmd_send, "receber": cmd_receive, "publicar": cmd_publish, "validar": cmd_validate}[args.cmd](args)


if __name__ == "__main__":
    main()
