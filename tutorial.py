"""O tutorial começa por um toque. Só lembramos uma abertura escolhida pelo leitor."""
from flask import Blueprint, current_app, g, jsonify, request, session

from core import write_one


bp = Blueprint("tutorial", __name__)
SEEN_COOKIE = "biblia_guia_visto"


def _has_seen():
    """A escolha antiga também vale em contas e navegadores da versão anterior."""
    return bool((g.get("user") and g.user["tutorial_seen"]) or session.get("tutorial_seen") or
                (session.get("cookie_choice") == "preferences" and request.cookies.get(SEEN_COOKIE) == "1"))


@bp.app_context_processor
def tutorial_context():
    """O estado só muda o rótulo acessível do botão. A página sempre abre na leitura."""
    return {"tutorial_seen": _has_seen()}


def sync_preference_cookie(response, seen=False):
    """Somente a preferência consentida usa um cookie entre visitas anônimas."""
    if session.get("cookie_choice") == "preferences" and (seen or _has_seen()):
        response.set_cookie(SEEN_COOKIE, "1", max_age=365*86400, httponly=True,
                            secure=current_app.config["SESSION_COOKIE_SECURE"], samesite="Lax")
    elif session.get("cookie_choice") == "essential" and request.cookies.get(SEEN_COOKIE):
        response.delete_cookie(SEEN_COOKIE, httponly=True,
                               secure=current_app.config["SESSION_COOKIE_SECURE"], samesite="Lax")
    return response


@bp.post("/tutorial/visto")
def remember():
    """O pedido parte do botão e é idempotente. A sessão do sorteio fica intacta."""
    if g.user and not g.user["tutorial_seen"]:
        write_one("UPDATE users SET tutorial_seen=1 WHERE id=? AND tutorial_seen=0", (g.user["id"],))
        from accounts import forget_user
        forget_user(g.user["id"])
    return sync_preference_cookie(jsonify(ok=True), seen=True)
