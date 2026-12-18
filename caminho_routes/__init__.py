"""As rotas do Caminho (aba Praticar), em sequência. Cada arquivo desta pasta define uma ROUTE.

A pessoa anda uma parada por dia e, ao chegar à última parada de uma rota, a caminhada seguinte abre a rota
seguinte. O progresso guarda o índice global da parada (0..N-1, somando as rotas nesta ordem), por isso a
ordem só pode crescer no fim: uma rota nova entra depois das que já existem.

Formato de uma rota (todas as chaves de texto em português do Brasil):
    id, name, from, to, tagline, intro, finale, pal (ou None), pal_stop, pal_line, mood, icons, stops (13)
Cada parada: id, name, art, icon, scene, ref (livro, capítulo, versículo), short, gap, wrong (3),
question {prompt, answer, wrong (3)}, build (4 a 7 pedaços literais do versículo). tests/test_praticar.py
confere tudo contra o corpus do site.

Só os arquivos que existem são carregados: o site funciona com as rotas que já chegaram.
"""
import importlib

ORDER = ("galileia", "paixao", "atos", "genesis", "exodo", "terra", "reis", "profetas", "cartas")


def load():
    routes = []
    for route_id in ORDER:
        name = f"{__name__}.{route_id}"
        try:
            module = importlib.import_module(name)
        except ModuleNotFoundError as error:
            if error.name == name:
                continue
            raise
        routes.append(module.ROUTE)
    return tuple(routes)


ROUTES = load()
