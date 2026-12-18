"""Dados da aba Praticar (O Caminho).

A página mostra a pintura com a ovelha, um único botão principal, o mapa das paradas, as pegadas da semana,
as pedras de memória, os companheiros e as outras ferramentas "à beira do caminho". Tudo sai do que a pessoa
fez (path_progress, memo_cards e journey_events). O visitante vê o convite; o progresso dele fica no aparelho
e o static/praticar.js redesenha a página com ele. Nenhuma resposta da caminhada vai para a página.
"""
import caminho
import journey
from caminho_content import PALS, ROUTE_NAME, STOPS


def context(user):
    state = caminho.page_state(user)
    stops = caminho.public_stops()
    reached = state["reached"] if state else -1
    here = stops[max(reached, 0)]
    return {
        "guest": user is None,
        "route_name": ROUTE_NAME,
        "stops": stops,
        "pals": PALS,
        "state": state,
        "hero": caminho.hero_copy(state),
        "study_verse": here["verse_id"],
        "study_ref": here["ref"],
        "stop_count": len(STOPS),
        "today": journey.today().isoformat(),
    }
