"""Junta os arquivos CSS e JS que toda página carrega em poucos pacotes.

Menos pedidos = página pronta mais cedo, principalmente no celular. Os pacotes são gerados dos arquivos-fonte
(que continuam sendo editados normalmente) e ficam em static/. Na inicialização o app confere se estão em dia e,
se algum fonte mudou, regrava. Também dá para rodar: python assets_build.py
"""
from pathlib import Path

STATIC = Path(__file__).parent / "static"

BUNDLES = {
    # A ordem é a da cascata. O CSS da página entra entre "core" e "night" (night.css precisa vir por último).
    "core.css": ["site.css", "accounts.css", "tutorial.css", "journey.css", "hoje.css"],   # hoje.css: painel de Hoje, que também vive no Início   # tutorial.css = só o botão; admin_panels.css entra só nas telas de admin (admin_page no template)
    "night-all.css": ["subtons.css", "night.css", "night-fixes.css"],   # subtons.css vale nos três temas; vem aqui para ficar depois do CSS de cada página
    "core.js": ["site.js", "share_sheet.js", "tutorial.js", "journey.js"],
}


def render(name):
    parts = []
    for source in BUNDLES[name]:
        text = (STATIC / source).read_text(encoding="utf-8")
        parts.append(f"/* ── {source} ── */\n{text}\n")
    return "".join(parts)


def ensure(write=True):
    """Devolve a lista de pacotes que estavam desatualizados (e os regrava quando write=True)."""
    stale = []
    for name in BUNDLES:
        wanted = render(name)
        target = STATIC / name
        current = target.read_text(encoding="utf-8") if target.exists() else None
        if current != wanted:
            stale.append(name)
            if write:
                try:
                    target.write_text(wanted, encoding="utf-8")
                except OSError:
                    pass       # disco somente leitura: o pacote commitado continua valendo
    return stale


if __name__ == "__main__":
    changed = ensure()
    print("regravados:", ", ".join(changed) if changed else "nada (tudo em dia)")
