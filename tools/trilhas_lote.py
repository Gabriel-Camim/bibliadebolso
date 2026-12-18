"""Geração das trilhas profundas em lote com a API da Anthropic.

Configuração aprovada pelo dono: Sonnet 5.5 escreve, Sonnet 5.5 critica, conferidor automático gratuito, e toda
lição com nota abaixo de 4, problema do conferidor ou conexão que o versículo não sustenta é reescrita sozinha
e conferida de novo (uma rodada). O que ainda falhar fica marcado para revisão humana. Problemas leves
(pontuação, escolha de palavra) não bloqueiam; graves, conexões não sustentadas e nota 3 ou menos, sim.

Fluxo (tudo grava em data/trilhas/_trabalho/, nada vai para o site sozinho):

  validar                       confere todos os roteiros sem custo. Rode antes de enviar.
  enviar <slug> [...] | --todas manda o lote de redação (uma lição por pedido, com o texto real das passagens).
  acompanhar                    fica de olho nos lotes: ao terminar um, recebe e manda o próximo passo
                                (crítica, reescrita, nova crítica). Sai quando não sobra nada pendente.
  receber <id-do-lote>          o mesmo que acompanhar faz, para um lote só.
  situacao                      lições aprovadas, em andamento e para revisão humana, e o gasto real até agora.
  reenviar                      manda de novo os pedidos que falharam.
  reavaliar <slug> [...]        critica de novo, com as regras atuais, o que está em revisão humana.
  publicar <slug> --revisado-por "Nome"   copia para data/trilhas/ se o conferidor não achar nada.

Teto de gasto: nenhum lote novo sai se o gasto real somado (lido do uso de cada resposta) mais a estimativa do
lote passar de --limite (US$ 20 por padrão).

Credenciais: `ant auth login` (ou ANTHROPIC_API_KEY). Instale com `pip install anthropic`.
A rede do ambiente da nuvem não alcança a API; rode no seu computador.
"""
import argparse
import json
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import trails_deep  # noqa: E402
from trails_content import FAMILIES  # noqa: E402

MODELS = {"sonnet": "claude-sonnet-5-5", "haiku": "claude-haiku-5-5", "opus": "claude-opus-5-5"}
# US$ por milhão de tokens no lote (metade do preço normal): entrada, saída, leitura de cache, escrita de cache.
PRICES = {"claude-sonnet-5-5": (1.0, 5.0, 0.05, 1.25), "claude-haiku-5-5": (0.05, 0.25, 0.005, 0.0625),
          "claude-opus-5-5": (2.0, 10.0, 0.10, 2.5)}
WRITER_MODEL = MODELS["sonnet"]
REVIEWER_MODEL = MODELS["sonnet"]
MAX_ROUNDS = 1   # uma reescrita; se a nova crítica ainda reprovar, vai para revisão humana
LIMIT_USD = 20.0
# Estimativa por pedido (tokens de entrada, de saída) para o teto de gasto, com folga.
EST = {"escrever": (11000, 4500), "reescrever": (14000, 4500), "criticar": (9000, 2500)}
WORK = trails_deep.DIR / "_trabalho"
PILOT = trails_deep.DIR / "perdidos-e-achados.json"

STYLE = """Você escreve lições de estudo bíblico para o bibliadebolso.com, em português do Brasil, para leitores de
várias igrejas cristãs (católicos, evangélicos, ortodoxos) e para quem está começando.

Regras de conteúdo:
- O texto bíblico vem da Bíblia Portuguesa Mundial e é entregue a você. Só cite entre aspas duplas trechos que
  aparecem IGUAIS, palavra por palavra, nos textos recebidos. Qualquer outra citação usa aspas simples ‘ ’.
- Uma citação seguida de referência, como "..." (Sl 69:9), precisa estar exatamente naquele versículo. Na dúvida,
  parafraseie sem aspas.
- Referências no formato do sistema: [CÓDIGO, capítulo, primeiro, último], com códigos como GEN, EXO, PSA, ISA, MAT,
  MRK, LUK, JHN, ACT, ROM. No texto corrido use abreviações como Gn 1:1, Sl 23:1-4, Lc 15:20.
- Conexões: quando receber um banco de conexões candidatas com texto, escolha SOMENTE entre elas. Cada conexão
  precisa dizer algo que o texto do versículo realmente diz. Tudo é conferido depois contra o texto real.
- Curiosidade: marque "consenso" (estudiosos concordam), "tradicao" (vem da tradição, sem prova) ou "debate".
  Na dúvida, prefira "debate" ou corte a curiosidade. Nada de números, datas ou nomes inventados.
- Palavra-chave em hebraico ou grego só quando o significado é consolidado; senão, null.
- Temas em que as tradições discordam (batismo, eucaristia, Maria, fim dos tempos): "cristãos de diferentes
  tradições entendem...". Nunca linguagem contra judeus (diga "alguns fariseus", "líderes do templo").
- Tom: claro, caloroso, sem jargão, sem promessas de prosperidade, sem culpa. Frases curtas.
- Não use travessão (—). Use vírgula, dois-pontos ou ponto.

Tamanhos: titulo até 70 caracteres; abertura 200 a 450; contexto 400 a 900; ensinamento com 3 parágrafos;
3 a 5 conexoes, cada uma explicando por que a ligação importa; pergunta até 240; pratica até 260;
oracao até 340; frase até 150 e terminando com a referência entre parênteses. Se a frase repete palavras de um
versículo, a referência no fim é exatamente desse versículo (confira o número; versículos vizinhos se parecem).

Responda SOMENTE com o JSON da lição, sem texto antes ou depois."""

REVIEW = """Você é o revisor rigoroso de lições de estudo bíblico do bibliadebolso.com. Recebe a lição em JSON e o
texto real (Bíblia Portuguesa Mundial) de toda passagem que ela usa ou cita. Compare cada afirmação com esse texto.

Cada problema tem gravidade. GRAVE (a lição volta para reescrita automática):
- conexão cujo versículo não diz o que a lição afirma, ou ligação forçada;
- frase ou fato atribuído a um versículo ou capítulo que não o contém (referência trocada);
- citação entre aspas duplas que muda o sentido ou não existe no texto;
- fato histórico, número, data, nome ou costume inventado ou apresentado com mais certeza do que tem;
- curiosidade com marca desonesta (tradição ou debate apresentado como consenso);
- tomar partido de uma denominação em tema disputado, linguagem contra judeus, promessa de prosperidade.
LEVE (não bloqueia; vai junto se a lição for reescrita por outro motivo): pontuação de citação, escolha de palavra,
ressalvas como ‘muitos leitores’, frase longa, detalhe de estilo. Melhorias opcionais vão em "sugestoes".
Não invente problemas: lição correta tem a lista vazia.

Em "conexoes", avalie TODAS as conexões da lição, na ordem: sustenta = true só se o texto real do versículo
apoia a ligação descrita. Nota de 1 a 5: 5 pronta; 4 boa com detalhes leves; 3 ou menos precisa reescrita.
Cada problema diz onde está e como corrigir, em uma frase."""

REVIEW_SCHEMA = {
    "type": "object",
    "properties": {
        "nota": {"type": "integer"},
        "problemas": {"type": "array", "items": {
            "type": "object",
            "properties": {"texto": {"type": "string"}, "gravidade": {"type": "string", "enum": ["grave", "leve"]}},
            "required": ["texto", "gravidade"], "additionalProperties": False}},
        "sugestoes": {"type": "array", "items": {"type": "string"}},
        "conexoes": {"type": "array", "items": {
            "type": "object",
            "properties": {"ref": {"type": "string"}, "sustenta": {"type": "boolean"}, "motivo": {"type": "string"}},
            "required": ["ref", "sustenta", "motivo"], "additionalProperties": False}},
    },
    "required": ["nota", "problemas", "sugestoes", "conexoes"],
    "additionalProperties": False,
}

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


def _review_system():
    return [{"type": "text", "text": REVIEW, "cache_control": {"type": "ephemeral"}}]


def _ref_texts(refs):
    texts = []
    for ref in refs:
        try:
            texts.append(_text_of(*ref))
        except ValueError as error:
            texts.append(f"[{error}]")
    return texts


def _lesson_refs(lesson):
    """Toda referência que a lição usa: passagem, apoio, conexões e as citadas no meio do texto."""
    refs = [lesson["passagem"], *lesson.get("apoio", []), *[c.get("ref") for c in lesson.get("conexoes", [])]]
    body = json.dumps({k: v for k, v in lesson.items() if k not in ("passagem", "apoio", "chave")}, ensure_ascii=False)
    refs += [list(r[:4]) for r in trails_deep.inline_refs(body)]
    seen, out = set(), []
    for ref in refs:
        key = json.dumps(ref)
        if key not in seen:
            seen.add(key)
            out.append(ref)
    return out


def _candidates_block(planned):
    pool = planned.get("conexoes_candidatas") or []
    if not pool:
        return ("Não há banco de conexões candidatas para esta lição: escolha de 3 a 5 conexões que você tem certeza "
                "de que existem e dizem o que você afirma. Elas serão conferidas contra o texto real.")
    lines = [f"{json.dumps(c['ref'])} ({c.get('por_que', '')})\n{_text_of(*c['ref'])}" for c in pool]
    return ("Banco de conexões candidatas (use SOMENTE estas nas conexoes, de 3 a 5, e só se o texto sustentar):\n\n"
            + "\n\n".join(lines))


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
    message = _client().messages.create(model=MODELS[args.escritor], max_tokens=16000, system=_system(),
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
        for c in lesson.get("conexoes_candidatas", []):
            try:
                _text_of(*c["ref"])
            except (TypeError, ValueError, KeyError) as error:
                problems.append(f"lição {n}: conexão candidata {error}")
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


# ───────────── pedidos ─────────────

def _outline(slug):
    return json.loads((WORK / "roteiros" / f"{slug}.json").read_text(encoding="utf-8"))


def _params(model, system, content, max_tokens=16000, effort="medium", schema=None):
    config = {"effort": effort}
    if schema:
        config["format"] = {"type": "json_schema", "schema": schema}
    return {"model": model, "max_tokens": max_tokens, "system": system, "output_config": config,
            "messages": [{"role": "user", "content": content}]}


def _lesson_request(outline, index, lesson, model=WRITER_MODEL):
    parts = [_text_of(*lesson["passagem"])] + [_text_of(*ref) for ref in lesson.get("apoio", [])]
    prompt = (f"Trilha: {outline['title']} ({outline['family']}). Lição {index + 1} de {len(outline['licoes'])}.\n"
              f"Título sugerido: {lesson['titulo']}\nFoco: {lesson.get('foco', '')}\n"
              f"passagem = {json.dumps(lesson['passagem'])}; apoio = {json.dumps(lesson.get('apoio', []))}\n\n"
              "Texto das passagens:\n\n" + "\n\n".join(parts) + "\n\n" + _candidates_block(lesson) +
              f"\n\nEscreva a lição com exatamente estas chaves: {', '.join(LESSON_KEYS)}.")
    return {"custom_id": f"escrever__{outline['slug']}__{index}__0", "params": _params(model, _system(), prompt)}


def _rewrite_request(slug, index, lesson, problems, rnd, model=WRITER_MODEL):
    planned = _outline(slug)["licoes"][index]
    prompt = ("Esta lição foi reprovada na conferência. Reescreva corrigindo TODOS os problemas abaixo e mantendo o "
              "que estava certo. Conexão que o versículo não sustenta: troque por outra do banco de candidatas ou "
              "retire (mínimo de 3). Citação que não confere: copie o texto exato ou parafraseie sem aspas.\n\n"
              "Problemas:\n- " + "\n- ".join(problems) +
              "\n\nLição atual:\n" + json.dumps(lesson, ensure_ascii=False) +
              "\n\nTexto real de tudo que a lição usa:\n\n" + "\n\n".join(_ref_texts(_lesson_refs(lesson))) +
              "\n\n" + _candidates_block(planned) +
              f"\n\nResponda com a lição inteira, com exatamente estas chaves: {', '.join(LESSON_KEYS)}.")
    return {"custom_id": f"reescrever__{slug}__{index}__{rnd}", "params": _params(model, _system(), prompt)}


def _review_request(slug, index, lesson, rnd=0, model=REVIEWER_MODEL):
    content = ("Lição:\n" + json.dumps(lesson, ensure_ascii=False) + "\n\nTexto real das passagens:\n\n"
               + "\n\n".join(_ref_texts(_lesson_refs(lesson))))
    return {"custom_id": f"criticar__{slug}__{index}__{rnd}",
            "params": _params(model, _review_system(), content, max_tokens=8000, schema=REVIEW_SCHEMA)}


def build_write_requests(slugs, model=WRITER_MODEL):
    requests = []
    for slug in slugs:
        outline = _outline(slug)
        requests += [_lesson_request(outline, i, lesson, model) for i, lesson in enumerate(outline["licoes"])]
    return requests


# ───────────── estado e gasto ─────────────

def _state_path(slug):
    return WORK / "rascunhos" / f"{slug}.estado.json"


def _state(slug):
    path = _state_path(slug)
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {"licoes": {}}


def _lot_records():
    folder = WORK / "lotes"
    return [(p, json.loads(p.read_text(encoding="utf-8"))) for p in sorted(folder.glob("*.json"))] if folder.exists() else []


def _usage_cost(model, usage):
    p_in, p_out, p_read, p_write = PRICES.get(model, PRICES[MODELS["opus"]])
    return (getattr(usage, "input_tokens", 0) * p_in + getattr(usage, "output_tokens", 0) * p_out
            + (getattr(usage, "cache_read_input_tokens", 0) or 0) * p_read
            + (getattr(usage, "cache_creation_input_tokens", 0) or 0) * p_write) / 1e6


def spent():
    """Gasto real somado dos lotes recebidos, mais a estimativa dos que ainda estão rodando."""
    total = 0.0
    for _, record in _lot_records():
        total += record.get("gasto_real", record.get("estimativa", 0.0))
    return total


def _real_average(kind):
    """Custo médio real por pedido nos lotes já recebidos deste tipo (None se ainda não houver)."""
    lots = [r for _, r in _lot_records() if r.get("tipo") == kind and r.get("recebido") and r.get("pedidos")]
    if not lots:
        return None
    return sum(r["gasto_real"] for r in lots) / sum(r["pedidos"] for r in lots)


def estimate(requests):
    """Usa o custo real médio dos lotes anteriores do mesmo tipo (com 20% de folga); sem histórico, a estimativa fixa."""
    total = 0.0
    for request in requests:
        kind = request["custom_id"].split("__")[0]
        average = _real_average(kind)
        if average is not None:
            total += average * 1.2
            continue
        p_in, p_out, _, _ = PRICES.get(request["params"]["model"], PRICES[MODELS["opus"]])
        tokens_in, tokens_out = EST[kind]
        total += (tokens_in * p_in + tokens_out * p_out) / 1e6
    return total


class CapReached(SystemExit):
    pass


def _park(requests, reason):
    """Pedidos que não saíram (teto): as lições ficam como ‘falhou’ na etapa certa, e `reenviar` as retoma."""
    for request in requests:
        kind, slug, index, _ = request["custom_id"].split("__")
        state = _state(slug)
        entry = state["licoes"].setdefault(index, {"rodada": 0})
        entry.update(situacao="falhou", etapa=kind, erro=reason)
        _save(_state_path(slug), state)


def _submit_or_park(client, requests, kind, models, limit):
    try:
        return _submit(client, requests, kind, models, limit)
    except CapReached as stop:
        _park(requests, "teto de gasto")
        print(stop.code)
        return None


def _submit(client, requests, kind, models, limit):
    if not requests:
        return None
    cost = estimate(requests)
    if spent() + cost > limit:
        raise CapReached(f"Parado pelo teto: já gasto ~US$ {spent():.2f}, este lote ~US$ {cost:.2f}, teto US$ {limit:.2f}. "
                         "Nada foi enviado. Com o ok do dono: reenviar --limite <novo teto>.")
    batch = client.messages.batches.create(requests=requests)
    _save(WORK / "lotes" / f"{batch.id}.json", {"tipo": kind, "pedidos": len(requests), "estimativa": round(cost, 4),
                                                "modelos": models, "recebido": False,
                                                "ids": [r["custom_id"] for r in requests]})
    print(f"Lote de {kind} {batch.id}: {len(requests)} pedidos, ~US$ {cost:.2f}.")
    return batch.id


def cmd_send(args):
    slugs = sorted(p.stem for p in (WORK / "roteiros").glob("*.json")) if args.todas else args.slugs
    if not slugs:
        sys.exit("Diga quais trilhas (ou --todas).")
    bad = [slug for slug in slugs if check_outline(_outline(slug))]
    if bad:
        sys.exit("Roteiros com problema (rode validar): " + ", ".join(bad))
    models = {"escritor": MODELS[args.escritor], "critico": MODELS[args.critico]}
    requests = build_write_requests(slugs, models["escritor"])
    _submit(_client(), requests, "escrever", models, args.limite)
    print("Depois: python tools/trilhas_lote.py acompanhar")


# ───────────── receber: escrita → crítica → reescrita → crítica ─────────────

def _assemble(slug, state):
    outline = _outline(slug)
    draft = {key: outline.get(key) for key in ("slug", "title", "family", "description", "need", "introducao", "levar")}
    models = state.get("modelos", {})
    draft.update(category=outline.get("category", "jesus"), icon=outline.get("icon", "book"),
                 colors=outline.get("colors", ["#3d3a5c", "#5b5784", "#efe2b8"]), minutes=outline.get("minutes", 12),
                 level="Profundo", encerramento=outline.get("encerramento", ""), next=None, closing=None,
                 revisao={"feito_por": f"Escrito com {models.get('escritor', WRITER_MODEL)}, criticado e corrigido com "
                                       f"{models.get('critico', REVIEWER_MODEL)}.", "data": None, "versao": 1},
                 lessons=[state["licoes"][str(i)]["licao"] for i in range(len(outline["licoes"]))
                          if state["licoes"].get(str(i), {}).get("licao")])
    draft["cover"] = outline.get("cover", "colinas")
    draft["deuterocanonico"] = bool(outline.get("deuterocanonico"))
    return draft


def _fix_from_outline(slug, index, lesson):
    # Passagens e versículo-chave vêm do roteiro aprovado, nunca da redação (o progresso depende delas).
    planned = _outline(slug)["licoes"][index]
    lesson["passagem"], lesson["apoio"] = planned["passagem"], planned.get("apoio", [])
    if planned.get("chave"):
        lesson["chave"] = planned["chave"]
    return lesson


def _problem_text(item):
    return item if isinstance(item, str) else item.get("texto", "")


def _verdict(review, checker):
    """(bloqueia, problemas). Bloqueia: conferidor, problema grave, conexão não sustentada ou nota 3 ou menos.
    Problemas leves só vão junto quando a lição já volta por outro motivo."""
    graves = [_problem_text(p) for p in review.get("problemas", []) if isinstance(p, str) or p.get("gravidade") == "grave"]
    leves = [_problem_text(p) for p in review.get("problemas", []) if isinstance(p, dict) and p.get("gravidade") != "grave"]
    blocking = list(checker) + graves
    blocking += [f"conexão {c['ref']} não sustentada pelo texto: {c.get('motivo', '')}"
                 for c in review.get("conexoes", []) if not c.get("sustenta")]
    if review.get("nota", 0) < 4 and not blocking:
        blocking.append(f"nota {review.get('nota')} do revisor; aplique as sugestões: " + "; ".join(review.get("sugestoes", [])))
    return bool(blocking), blocking + [f"(leve) {item}" for item in leves]


def receive(client, batch_id, limit):
    record_path = WORK / "lotes" / f"{batch_id}.json"
    record = json.loads(record_path.read_text(encoding="utf-8")) if record_path.exists() else {"modelos": {}}
    models = {"escritor": record.get("modelos", {}).get("escritor", WRITER_MODEL),
              "critico": record.get("modelos", {}).get("critico", REVIEWER_MODEL)}
    states, failed, cost = {}, [], 0.0
    next_reviews, next_rewrites = [], []
    for result in client.messages.batches.results(batch_id):
        kind, slug, index, rnd = result.custom_id.split("__")
        index, rnd = int(index), int(rnd)
        state = states.setdefault(slug, _state(slug))
        state["modelos"] = models
        entry = state["licoes"].setdefault(str(index), {"rodada": 0})
        message = result.result.message if result.result.type == "succeeded" else None
        if message is not None:
            cost += _usage_cost(message.model, message.usage)
        try:
            if message is None or message.stop_reason == "refusal":
                raise ValueError(result.result.type if message is None else "recusa")
            data = _json_from(_message_text(message))
        except (ValueError, json.JSONDecodeError) as error:
            failed.append(result.custom_id)
            entry.update(situacao="falhou", etapa=kind, erro=str(error))
            continue
        try:
            if kind in ("escrever", "reescrever"):
                if not isinstance(data.get("ensinamento", []), list):
                    data["ensinamento"] = [data["ensinamento"]] if data.get("ensinamento") else []
                lesson = _fix_from_outline(slug, index, data)
                checker = trails_deep.check_lesson(lesson, None, index + 1)
                review = _review_request(slug, index, lesson, rnd, models["critico"])
                # Só grava depois que tudo deu certo: numa reescrita malformada, a versão anterior fica.
                entry.update(licao=lesson, rodada=rnd, situacao="criticando", conferidor=checker)
                next_reviews.append(review)
            else:
                entry["critica"] = data
                blocked, problems = _verdict(data, entry.get("conferidor", []))
                entry["problemas"] = problems
                if not blocked:
                    entry["situacao"] = "aprovada"
                elif rnd < MAX_ROUNDS:
                    entry["situacao"] = "reescrevendo"
                    next_rewrites.append(_rewrite_request(slug, index, entry["licao"], problems, rnd + 1, models["escritor"]))
                else:
                    entry["situacao"] = "revisao_humana"
        except Exception as error:   # uma lição malformada não derruba o lote inteiro
            failed.append(result.custom_id)
            entry.update(situacao="falhou", etapa=kind, erro=f"{type(error).__name__}: {error}")
    for slug, state in states.items():
        _save(_state_path(slug), state)
        _save(WORK / "rascunhos" / f"{slug}.json", _assemble(slug, state))
        counts = {}
        for entry in state["licoes"].values():
            counts[entry.get("situacao")] = counts.get(entry.get("situacao"), 0) + 1
        print(f"{slug}: " + ", ".join(f"{v} {k}" for k, v in sorted(counts.items(), key=lambda kv: str(kv[0]))))
    record.update(recebido=True, gasto_real=round(cost, 4), falhas=failed)
    _save(record_path, record)
    print(f"Lote {batch_id}: gasto real US$ {cost:.2f}; total até agora ~US$ {spent():.2f}.")
    if failed:
        print(f"{len(failed)} pedido(s) sem resultado utilizável; `reenviar` manda de novo.")
    _submit_or_park(client, next_reviews, "criticar", models, limit)
    _submit_or_park(client, next_rewrites, "reescrever", models, limit)


def cmd_receive(args):
    client = _client()
    batch = client.messages.batches.retrieve(args.batch_id)
    if batch.processing_status != "ended":
        sys.exit(f"Lote ainda em {batch.processing_status}. Tente mais tarde.")
    receive(client, args.batch_id, args.limite)


def cmd_follow(args):
    client = _client()
    while True:
        # Registros do piloto antigo não têm "recebido" e já foram baixados.
        pending = [path.stem for path, record in _lot_records() if record.get("recebido") is False]
        if not pending:
            print("Nenhum lote pendente.")
            return cmd_status(args)
        for batch_id in pending:
            if client.messages.batches.retrieve(batch_id).processing_status == "ended":
                receive(client, batch_id, args.limite)
        time.sleep(args.intervalo)


def cmd_retry(args):
    models = None
    requests = []
    for path in sorted((WORK / "rascunhos").glob("*.estado.json")):
        slug = path.name[:-len(".estado.json")]
        state = _state(slug)
        models = state.get("modelos") or {"escritor": WRITER_MODEL, "critico": REVIEWER_MODEL}
        for index, entry in state["licoes"].items():
            if entry.get("situacao") != "falhou":
                continue
            i, rnd = int(index), entry.get("rodada", 0)
            if entry.get("etapa") == "criticar":
                requests.append(_review_request(slug, i, entry["licao"], rnd, models["critico"]))
            elif entry.get("etapa") == "reescrever":
                requests.append(_rewrite_request(slug, i, entry["licao"], entry.get("problemas", []), rnd + 1, models["escritor"]))
            else:
                requests.append(_lesson_request(_outline(slug), i, _outline(slug)["licoes"][i], models["escritor"]))
            entry["situacao"] = "reenviada"
        _save(path, state)
    if not requests:
        print("Nada para reenviar.")
        return
    by_kind = {}
    for request in requests:
        by_kind.setdefault(request["custom_id"].split("__")[0], []).append(request)
    client = _client()
    for kind, group in by_kind.items():
        _submit_or_park(client, group, kind, models, args.limite)


def cmd_reassess(args):
    """Critica de novo, com as regras atuais, as lições marcadas para revisão humana (ou todas, com --todas-licoes)."""
    requests, models = [], None
    for slug in args.slugs:
        state = _state(slug)
        models = state.get("modelos") or {"escritor": WRITER_MODEL, "critico": REVIEWER_MODEL}
        for index, entry in state["licoes"].items():
            if not entry.get("licao") or (entry.get("situacao") != "revisao_humana" and not args.todas_licoes):
                continue
            i = int(index)
            entry.update(rodada=0, situacao="criticando", conferidor=trails_deep.check_lesson(entry["licao"], None, i + 1))
            requests.append(_review_request(slug, i, entry["licao"], 0, models["critico"]))
        _save(_state_path(slug), state)
    if not requests:
        print("Nada para reavaliar.")
        return
    _submit_or_park(_client(), requests, "criticar", models, args.limite)
    print("Depois: python tools/trilhas_lote.py acompanhar")


def cmd_status(args):
    totals = {}
    for path in sorted((WORK / "rascunhos").glob("*.estado.json")):
        slug = path.name[:-len(".estado.json")]
        state = _state(slug)
        human = [int(i) + 1 for i, e in state["licoes"].items() if e.get("situacao") == "revisao_humana"]
        for entry in state["licoes"].values():
            totals[entry.get("situacao")] = totals.get(entry.get("situacao"), 0) + 1
        total = len(_outline(slug)["licoes"])
        ok = sum(1 for e in state["licoes"].values() if e.get("situacao") == "aprovada")
        print(f"{slug}: {ok}/{total} aprovadas" + (f"; revisão humana nas lições {human}" if human else ""))
    print("Total: " + (", ".join(f"{v} {k}" for k, v in sorted(totals.items(), key=lambda kv: str(kv[0]))) or "nada ainda"))
    print(f"Gasto até agora: ~US$ {spent():.2f}")
    print(projection())


def projection():
    """Custo médio real de cada etapa × fração das lições que precisou de reescrita. Não mistura o piloto antigo
    nem reavaliações no custo por lição."""
    averages = {kind: _real_average(kind) for kind in EST}
    if not averages["escrever"] or not averages["criticar"]:
        return "Projeção: ainda sem lote de escrita e crítica recebido."
    entries = [e for p in (WORK / "rascunhos").glob("*.estado.json")
               for e in _state(p.name[:-len(".estado.json")])["licoes"].values()
               if e.get("situacao") in ("aprovada", "revisao_humana")]
    share = sum(1 for e in entries if e.get("rodada", 0) >= 1) / len(entries) if entries else 0.5
    rewrite = averages["reescrever"] or averages["escrever"] * 1.4
    per = averages["escrever"] + averages["criticar"] + share * (rewrite + averages["criticar"])
    all_lessons = sum(len(_outline(p.stem)["licoes"]) for p in (WORK / "roteiros").glob("*.json"))
    worst = averages["escrever"] + 2 * averages["criticar"] + rewrite
    return (f"Projeção para as {all_lessons} lições: ~US$ {per * all_lessons:.2f} ({share:.0%} reescritas até agora); "
            f"no pior caso, todas reescritas: ~US$ {worst * all_lessons:.2f}.")


# ───────────── 5. publicar ─────────────

def cmd_publish(args):
    source = WORK / "rascunhos" / f"{args.slug}.json"
    draft = json.loads(source.read_text(encoding="utf-8"))
    state = _state(args.slug)
    if len(draft["lessons"]) != len(_outline(args.slug)["licoes"]):
        sys.exit("Não publicado: ainda faltam lições neste rascunho.")
    human = [int(i) + 1 for i, e in state["licoes"].items() if e.get("situacao") == "revisao_humana"]
    if human:
        print(f"Atenção: as lições {human} foram marcadas para revisão humana; confira-as no rascunho.")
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

    def with_models(p):
        p.add_argument("--escritor", choices=sorted(MODELS), default="sonnet")
        p.add_argument("--critico", choices=sorted(MODELS), default="sonnet")
        return p

    def with_limit(p):
        p.add_argument("--limite", type=float, default=LIMIT_USD, help="teto de gasto total em US$")
        return p

    outline = with_models(sub.add_parser("roteiro"))
    outline.add_argument("slug")
    outline.add_argument("--familia", required=True)
    outline.add_argument("--titulo", required=True)
    outline.add_argument("--pedido", required=True)
    outline.add_argument("--licoes", type=int, default=7)
    send = with_limit(with_models(sub.add_parser("enviar")))
    send.add_argument("slugs", nargs="*")
    send.add_argument("--todas", action="store_true")
    receive_p = with_limit(sub.add_parser("receber"))
    receive_p.add_argument("batch_id")
    follow = with_limit(sub.add_parser("acompanhar"))
    follow.add_argument("--intervalo", type=int, default=120, help="segundos entre consultas")
    with_limit(sub.add_parser("reenviar"))
    reassess = with_limit(sub.add_parser("reavaliar"))
    reassess.add_argument("slugs", nargs="+")
    reassess.add_argument("--todas-licoes", action="store_true")
    sub.add_parser("situacao")
    sub.add_parser("validar")
    publish = sub.add_parser("publicar")
    publish.add_argument("slug")
    publish.add_argument("--revisado-por")
    args = parser.parse_args(argv)
    return {"roteiro": cmd_outline, "enviar": cmd_send, "receber": cmd_receive, "acompanhar": cmd_follow,
            "reenviar": cmd_retry, "reavaliar": cmd_reassess, "situacao": cmd_status, "publicar": cmd_publish, "validar": cmd_validate}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
