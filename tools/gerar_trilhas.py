"""Ferramenta das trilhas profundas (data/trilhas/*.json).

    python tools/gerar_trilhas.py conferir [slug ...]   confere referências, citações entre aspas, campos e tamanhos
    python tools/gerar_trilhas.py orcamento [--licoes N] estima quanto custa gerar N lições com IA (preços de lote)

A geração em lote (um modelo escreve, outro confere) só deve rodar depois que o dono aprovar o gasto
e um revisor de confiança aprovar as instruções e a trilha piloto. Nenhuma lição entra no site sem
passar por `conferir` sem problemas; os testes também rodam o conferidor em todas as trilhas.
"""
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import trails_deep  # noqa: E402

# Preços por milhão de tokens já com os 50% de desconto de lote (tabela de 18/12/2026). Revise antes de usar.
MODELS = {
    "opus": ("claude-opus-5-5", 2.00, 10.00),
    "sonnet": ("claude-sonnet-5-5", 1.00, 5.00),
    "haiku": ("claude-haiku-5-5", 0.05, 0.25),
}
# Escolha do dono (18/12/2026): modo econômico.
WRITER, REVIEWER = "sonnet", "sonnet"
# Tokens por lição (a lição piloto tem cerca de 1.150 tokens; a saída inclui folga): instruções + passagens + notas do site na entrada; JSON da lição na saída.
DRAFT_IN, DRAFT_OUT = 8000, 1500
REVIEW_IN, REVIEW_OUT = 8000, 1200
REWRITE_SHARE, MARGIN = 0.40, 1.15   # parte das lições que volta para reescrita e nova crítica
BRL = 5.7256


def estimate(lessons, writer=WRITER, reviewer=REVIEWER):
    _, w_in, w_out = MODELS[writer]
    _, r_in, r_out = MODELS[reviewer]
    draft = (DRAFT_IN * w_in + DRAFT_OUT * w_out) / 1e6
    review = (REVIEW_IN * r_in + REVIEW_OUT * r_out) / 1e6
    per_lesson = ((draft + review) * (1 + REWRITE_SHARE)) * MARGIN
    return per_lesson * lessons


def cmd_check(slugs):
    files = sorted(trails_deep.DIR.glob("*.json"))
    if slugs:
        files = [f for f in files if f.stem in slugs]
    bad = 0
    for path in files:
        data = json.loads(path.read_text(encoding="utf-8"))
        problems = trails_deep.check(data)
        print(f"{path.stem}: {len(data['lessons'])} lições, " + ("ok" if not problems else f"{len(problems)} problema(s)"))
        for item in problems:
            print("   -", item)
        bad += bool(problems)
    return 1 if bad else 0


def cmd_budget(lessons):
    for writer, reviewer in ((WRITER, REVIEWER), ("opus", "sonnet"), ("sonnet", "sonnet")):
        usd = estimate(lessons, writer, reviewer)
        print(f"{MODELS[writer][0]} escreve, {MODELS[reviewer][0]} confere: US$ {usd:,.2f} (R$ {usd * BRL:,.2f})")
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd", required=True)
    check = sub.add_parser("conferir")
    check.add_argument("slugs", nargs="*")
    budget = sub.add_parser("orcamento")
    budget.add_argument("--licoes", type=int, default=468)
    args = parser.parse_args(argv)
    return cmd_check(args.slugs) if args.cmd == "conferir" else cmd_budget(args.licoes)


if __name__ == "__main__":
    sys.exit(main())
