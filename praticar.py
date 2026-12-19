"""Dados da aba Praticar (O Caminho).

A página mostra a pintura com a ovelha, um único botão principal, a faixa com as rotas do caminho, o mapa da rota
atual, as pegadas da semana, as pedras de memória, os companheiros e as outras ferramentas "à beira do caminho".
Tudo sai do que a pessoa fez (path_progress, memo_cards e journey_events). O visitante vê o convite; o progresso
dele fica no aparelho e o static/praticar.js redesenha a página com ele. Nenhuma resposta da caminhada vai para a página.
"""
import caminho
import journey
from caminho_content import COMPANY_ONLY, ICONS, PALS, ROUTES, STOPS


def context(user):
    state = caminho.page_state(user)
    stops = caminho.public_stops()
    reached = state["reached"] if state else -1
    here = stops[max(reached, 0)]
    route = caminho.map_route(state)
    return {
        "guest": user is None,
        "route": route,
        "route_name": route["name"],
        "routes": caminho.public_routes(),
        "stops": stops,
        "route_stops": [s for s in stops if s["route"] == route["id"]],
        "pals": PALS,
        "company_note": " e ".join(f"o {PALS[slug]['name'].lower()}" for slug in PALS if slug in COMPANY_ONLY)
                        + (" vem só de companhia" if len(COMPANY_ONLY) == 1 else " vêm só de companhia") if COMPANY_ONLY else "",
        "icons": ICONS,
        "state": state,
        "reached": reached,
        "hero": caminho.hero_copy(state),
        "study_verse": here["verse_id"],
        "study_ref": here["ref"],
        "stop_count": route["end"] - route["start"] + 1,
        "total": len(STOPS),
        "today": journey.today().isoformat(),
    }
