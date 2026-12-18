"""O Caminho: a aba Praticar como uma caminhada de Nazaré a Jerusalém.

Uma parada por dia. Cada caminhada (~3 min) tem cena e versículo, completar a palavra, uma pergunta do caminho,
montar o versículo, recordar de cor (uma pedra empoeirada ou a de hoje) e um trecho rápido. Ao chegar, a parada
avança, o versículo vira uma "pedra" (um cartão comum de memo_cards, revisado pelas caixas de Leitner) e a pessoa
ganha pontos com award("caminho"), que conta como a missão de memorizar do Hoje.

As respostas nunca saem do servidor: a caminhada é montada a partir de uma semente guardada na sessão (assinada)
e cada resposta é conferida aqui. A montagem do versículo é a exceção natural: a ordem é o próprio versículo,
que a pessoa leu no primeiro passo.

Visitante: o progresso fica no aparelho (localStorage) e entra na conta com POST /caminho/importar, conferido aqui.
"""
import random
import secrets
from datetime import date, timedelta

from flask import Blueprint, abort, jsonify, request, session

import corpus
import journey
import verse_quality
from accounts import current_user, login_required
from caminho_content import FLASH, FLASH_SECONDS, PALS, ROUTE, ROUTE_NAME, STOP_INDEX, STOPS
from core import get_db, query_many, write_one

bp = Blueprint("caminho", __name__)

DDL = """
    CREATE TABLE IF NOT EXISTS path_progress (
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        route TEXT NOT NULL,
        stop_index INTEGER NOT NULL DEFAULT -1,
        last_day TEXT NOT NULL DEFAULT '',
        updated_at INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY (user_id, route)
    );
"""
SCORED = ("gap", "q", "build", "recall", "flash")
GRADES = ("good", "hard", "again")
# Quem passa uns dias longe não perde nada: a volta começa leve, só com as pedras mais empoeiradas.
AWAY_DAYS = 3
POLISH_MAX = 3
PRACTICE_KINDS = {"quiz", "memo_add", "memo_review", "memo_game", "mood", "plan_day", "trail_done",
                  "momento_dia", "oracao_grupo", "caminho"}
WEEKDAY_LETTERS = ("S", "T", "Q", "Q", "S", "S", "D")
WEEKDAY_NAMES = ("segunda", "terça", "quarta", "quinta", "sexta", "sábado", "domingo")


def init_caminho(db):
    db.executescript(DDL)


# ───────────────────────── Conteúdo ─────────────────────────

_verses = {}


def stop_verse(stop):
    """O versículo da parada, tirado do corpus pela referência (em cache por processo)."""
    key = stop["id"]
    if key not in _verses:
        verse = journey.verse_by_reference(*stop["ref"])
        _verses[key] = {"id": verse["id"], "reference": verse["reference"],
                        "text": verse_quality.clean(verse["text"])} if verse else None
    return _verses[key]


def at(stop, prep):
    """Preposição com artigo: "a Caná", "ao Rio Jordão", "no Rio Jordão", "para o Rio Jordão"."""
    art = stop.get("art", "")
    forms = {"a": {"": "a", "o": "ao", "a": "à"}, "em": {"": "em", "o": "no", "a": "na"},
             "para": {"": "para", "o": "para o", "a": "para a"}}
    return f"{forms[prep][art]} {stop['name']}"


def public_stops():
    """O que a página pode saber de cada parada: nada de lacuna, pergunta ou erros."""
    out = []
    for stop in STOPS:
        verse = stop_verse(stop)
        out.append({"id": stop["id"], "name": stop["name"], "icon": stop["icon"], "scene": stop["scene"],
                    "short": stop["short"], "ref": verse["reference"] if verse else stop["short"],
                    "verse_id": verse["id"] if verse else None, "pal": stop.get("pal"), "art": stop.get("art", "")})
    return out


def pals_until(reached):
    return [s["pal"] for s in STOPS[:reached + 1] if s.get("pal")]


# ───────────────────────── Progresso ─────────────────────────

def progress(user_id):
    row = get_db().execute("SELECT stop_index, last_day FROM path_progress WHERE user_id=? AND route=?",
                           (user_id, ROUTE)).fetchone()
    return (row[0], row[1]) if row else (-1, "")


def _save_progress(user_id, reached, last_day):
    import time
    write_one("""INSERT INTO path_progress(user_id, route, stop_index, last_day, updated_at) VALUES(?,?,?,?,?)
                 ON CONFLICT(user_id, route) DO UPDATE SET stop_index=excluded.stop_index,
                 last_day=excluded.last_day, updated_at=excluded.updated_at""",
              (user_id, ROUTE, reached, last_day, int(time.time())))


def week_steps(events, today, extra_days=()):
    """Pegadas dos últimos 7 dias: dia com caminhada, com outra prática ou vazio. Só dados reais."""
    walked = {r[0] for r in events if r[1] == "caminho"} | set(extra_days)
    practiced = {r[0] for r in events if r[1] in PRACTICE_KINDS}
    days = []
    for back in range(6, -1, -1):
        d = today - timedelta(days=back)
        key = d.isoformat()
        state = "walk" if key in walked else "practice" if key in practiced else "none"
        days.append({"date": key, "letter": WEEKDAY_LETTERS[d.weekday()],
                     "name": "hoje" if back == 0 else WEEKDAY_NAMES[d.weekday()], "state": state, "today": back == 0})
    return days


def page_state(user):
    """Estado de quem entrou. Visitante: None (a página lê o aparelho)."""
    if user is None:
        return None
    today = journey.today()
    todays = today.isoformat()
    data = journey.summary()
    events = data["events"]
    stop_ids = {stop_verse(s)["id"]: s["id"] for s in STOPS if stop_verse(s)}
    prog_rows, card_rows, due_rows = query_many(get_db(), [
        ("SELECT stop_index, last_day FROM path_progress WHERE user_id=? AND route=?", (user["id"], ROUTE)),
        ("SELECT verse_id, box, due_day FROM memo_cards WHERE user_id=?", (user["id"],)),
        ("SELECT count(*) FROM memo_cards WHERE user_id=? AND due_day<=?", (user["id"], todays))])
    row = prog_rows.fetchone()
    reached, last_day = (row[0], row[1]) if row else (-1, "")
    stones = {}
    for verse_id, box, due in card_rows.fetchall():
        if verse_id in stop_ids and STOP_INDEX[stop_ids[verse_id]] <= reached:
            stones[stop_ids[verse_id]] = {"box": box, "due": due <= todays}
    active = sorted({r[0] for r in events if r[1] in PRACTICE_KINDS and r[0] < todays})
    away = (today - date.fromisoformat(active[-1])).days if active else None
    return {"reached": reached, "walked_today": last_day == todays, "stones": stones,
            "due_total": due_rows.fetchone()[0] or 0, "week": week_steps(events, today),
            "streak": data["streak"], "away": away, "pals": pals_until(reached)}


def hero_copy(state):
    """Título, frase e botão do topo. O visitante sem progresso vê o convite; o JS refaz isso com o aparelho."""
    if state is None or state["reached"] < 0:
        return {"title": "Atravesse a Galileia, um versículo por dia.",
                "lead": "Treze paradas de Nazaré a Jerusalém. Em cada uma, três minutos para completar, montar e guardar de cor a palavra dita ali.",
                "go": "Dar o primeiro passo", "action": "walk",
                "note": "Primeira parada: Nazaré · 3 min" + (" · sem criar conta" if state is None else "")}
    reached = state["reached"]
    due = max(len([s for s in state["stones"].values() if s["due"]]), state.get("due_total", 0))
    here = STOPS[reached]
    if reached >= len(STOPS) - 1:
        return {"title": "Você chegou a Jerusalém.",
                "lead": "O Caminho da Galileia terminou. As pedras continuam com você: cada uma volta no dia certo para não esquecer.",
                "go": f"Polir {due} {'pedras' if due > 1 else 'pedra'}" if due else "Treino livre",
                "action": "polish" if due else "games", "note": "Treze paradas, treze pedras."}
    nxt = STOPS[reached + 1]
    if state["walked_today"]:
        return {"title": f"Você chegou {at(here, 'a')}.",
                "lead": f"Amanhã o caminho segue {at(nxt, 'para')}. Se quiser ficar mais um pouco, tire a poeira das pedras que já tem.",
                "go": f"Polir {min(due, POLISH_MAX)} {'pedras' if min(due, POLISH_MAX) > 1 else 'pedra'}" if due else "Treino livre",
                "action": "polish" if due else "games", "note": "A caminhada de hoje já conta."}
    left = len(STOPS) - 1 - reached
    if state.get("away") is not None and state["away"] >= AWAY_DAYS:
        lead = (f"Que bom te ver de novo. Nada se perdeu: você continua {at(here, 'em')}. "
                f"Hoje o caminho segue {at(nxt, 'para')}, só com a pedra mais empoeirada no trajeto.")
    else:
        lead = (f"Hoje o caminho segue {at(nxt, 'para')}"
                + (f", e {due} {'pedras pedem' if due > 1 else 'pedra pede'} revisão no trajeto" if due else "")
                + f". {'Falta' if left == 1 else 'Faltam'} {left} {'parada' if left == 1 else 'paradas'} até Jerusalém.")
    return {"title": f"Você está {at(here, 'em')}.", "lead": lead, "go": "Seguir caminhada", "action": "walk",
            "note": f"{nxt['name']} · 3 min"}


# ───────────────────────── A caminhada ─────────────────────────

def _blank(text, word, mark="_____"):
    at = text.find(word)
    return text if at < 0 else text[:at] + mark + text[at + len(word):]


def _card_text(verse_id):
    verse = corpus.verse_by_id(verse_id)
    return (verse["reference"], verse_quality.clean(verse["text"])) if verse else (None, None)


def build_walk(walk):
    """Monta a caminhada inteira (com as respostas) a partir do que está na sessão. Mesma semente, mesma caminhada."""
    rng = random.Random(walk["w"])
    steps = []
    pals = set(walk.get("pals") or ())
    dest = STOPS[walk["s"]] if walk["m"] == "walk" else None
    old = walk.get("due") or []
    if dest:
        verse = stop_verse(dest)
        quote = " ".join(dest["build"])
        steps.append({"k": "intro", "stop": dest["id"], "name": dest["name"], "icon": dest["icon"],
                      "scene": dest["scene"], "text": verse["text"], "ref": verse["reference"], "verse_id": verse["id"]})
        options = [dest["gap"], *dest["wrong"]]
        rng.shuffle(options)
        steps.append({"k": "gap", "text": _blank(verse["text"], dest["gap"]), "ref": verse["reference"], "options": options,
                      "hint": dest["gap"][0] if "pomba" in pals else None, "_answer": dest["gap"], "_full": verse["text"]})
        q = dest["question"]
        options = [q["answer"], *q["wrong"]]
        rng.shuffle(options)
        steps.append({"k": "q", "prompt": q["prompt"], "quote": quote, "options": options,
                      "book": corpus.BOOKS[dest["ref"][0]] if "aguia" in pals else None, "_answer": q["answer"]})
        pieces = list(dest["build"])
        while len(pieces) > 1 and pieces == list(dest["build"]):
            rng.shuffle(pieces)
        steps.append({"k": "build", "pieces": pieces, "ref": verse["reference"], "_answer": list(dest["build"])})
        if old:
            steps.append(_recall_step(old[0], True))
        else:
            steps.append({"k": "recall", "verse_id": verse["id"], "ref": verse["reference"], "name": dest["name"],
                          "words": quote, "old": False, "box": 0})
    else:
        for item in old[:POLISH_MAX]:
            steps.append(_recall_step(item, True))
    steps.append(_flash_step(rng, walk))
    steps.append({"k": "arrive"})
    return steps


def _recall_step(item, old):
    """item = (verse_id, box). Pedra do Caminho mostra o nome da parada; outro cartão, a referência."""
    verse_id, box = item
    stop = next((s for s in STOPS if stop_verse(s) and stop_verse(s)["id"] == verse_id), None)
    if stop:
        ref, words, name = stop_verse(stop)["reference"], " ".join(stop["build"]), stop["name"]
    else:
        ref, words = _card_text(verse_id)
        name = ref
    return {"k": "recall", "verse_id": verse_id, "ref": ref, "name": name, "words": words, "old": old, "box": box}


def _flash_step(rng, walk):
    mine = []
    upto = walk["s"] if walk["m"] == "walk" else walk.get("reached", 0)
    for stop in STOPS[:max(0, upto) + 1]:
        verse = stop_verse(stop)
        line = " ".join(stop["build"])
        mine.append({"line": line if stop["gap"] in line else verse["text"], "answer": stop["gap"],
                     "wrong": rng.choice(stop["wrong"])})
    rng.shuffle(mine)
    extra = [{"line": f["excerpt"], "answer": f["answer"], "wrong": f["wrong"]} for f in FLASH]
    rng.shuffle(extra)
    items = (mine[:4] + extra)[:9]
    public = []
    for item in items:
        options = [item["answer"], item["wrong"]]
        rng.shuffle(options)
        public.append({"text": _blank(item["line"], item["answer"]), "options": options})
    return {"k": "flash", "items": public, "seconds": FLASH_SECONDS, "_answers": [i["answer"] for i in items]}


def public_step(step):
    return {k: v for k, v in step.items() if not k.startswith("_") and v is not None}


def _walk_or_404(walk_id):
    walk = session.get("caminho")
    if not walk or walk.get("w") != walk_id or walk.get("d") != journey.today().isoformat():
        abort(409, description="Esta caminhada expirou. Abra o Praticar de novo.")
    return walk


def _save_walk(walk):
    session["caminho"] = walk
    session.modified = True


def _guest_state(payload):
    """O que o visitante traz do aparelho, conferido: parada alcançada e pedras (por id de parada)."""
    try:
        reached = int(payload.get("reached", -1))
    except (TypeError, ValueError):
        abort(400)
    if not -1 <= reached < len(STOPS):
        abort(400)
    due = []
    for item in (payload.get("due") or [])[:len(STOPS)]:
        if not isinstance(item, dict) or item.get("stop") not in STOP_INDEX or STOP_INDEX[item["stop"]] > reached:
            continue
        try:
            box = max(0, min(6, int(item.get("box", 0))))
        except (TypeError, ValueError):
            box = 0
        due.append((stop_verse(STOPS[STOP_INDEX[item["stop"]]])["id"], box))
    return reached, due


@bp.post("/caminho/iniciar")
def start():
    """Começa a caminhada do dia (mode=walk) ou o polimento das pedras (mode=polish). Devolve os passos sem respostas."""
    payload = request.get_json(silent=True) or {}
    mode = payload.get("mode")
    if mode not in ("walk", "polish"):
        abort(400)
    user = current_user()
    today = journey.today()
    if user:
        reached, last_day = progress(user["id"])
        walked = last_day == today.isoformat()
        rows = get_db().execute("""SELECT verse_id, box FROM memo_cards WHERE user_id=? AND due_day<=?
                                   ORDER BY due_day, box LIMIT ?""", (user["id"], today.isoformat(), POLISH_MAX)).fetchall()
        # As pedras do Caminho vêm antes dos outros cartões.
        stone_ids = {stop_verse(s)["id"] for s in STOPS[:reached + 1]}
        due = sorted(((r[0], r[1]) for r in rows), key=lambda item: item[0] not in stone_ids)
    else:
        reached, due = _guest_state(payload)
        walked = session.get("caminho_last") == today.isoformat()
    if mode == "walk":
        if walked:
            return jsonify(ok=False, reason="hoje", message="A caminhada de hoje já foi. Amanhã o caminho segue.")
        if reached >= len(STOPS) - 1:
            return jsonify(ok=False, reason="fim", message="Você já chegou a Jerusalém.")
    elif not due:
        return jsonify(ok=False, reason="limpas", message="Nenhuma pedra com poeira agora.")
    walk = {"w": secrets.token_hex(6), "d": today.isoformat(), "m": mode, "s": reached + 1 if mode == "walk" else -1,
            "reached": reached, "due": [list(d) for d in due[:1 if mode == "walk" else POLISH_MAX]],
            "pals": pals_until(reached), "marks": {}, "chance": 1 if "pardal" in pals_until(reached) else 0,
            "hits": [], "rg": None, "news": {}}
    _save_walk(walk)
    steps = build_walk(walk)
    origin = STOPS[reached]["name"] if reached >= 0 else "Início"
    return jsonify(ok=True, walk=walk["w"], mode=mode, origin=origin,
                   dest=STOPS[walk["s"]]["name"] if mode == "walk" else "Pedras polidas",
                   steps=[public_step(s) for s in steps], pals=walk["pals"])


@bp.post("/caminho/passo")
def check():
    """Confere uma resposta. Devolve se acertou e, quando errou, a resposta certa com a referência."""
    payload = request.get_json(silent=True) or {}
    walk = _walk_or_404(payload.get("walk"))
    steps = build_walk(walk)
    try:
        index = int(payload.get("step"))
    except (TypeError, ValueError):
        abort(400)
    if not 0 <= index < len(steps) or steps[index]["k"] not in SCORED:
        abort(400)
    step = steps[index]
    key = str(index)
    marks = walk["marks"]
    kind = step["k"]

    if kind == "flash":
        if payload.get("done"):
            hits = len(set(walk["hits"]))
            marks[key] = 1 if hits >= 3 else 0
            _save_walk(walk)
            return jsonify(ok=bool(marks[key]), hits=hits)
        try:
            item = int(payload.get("item"))
        except (TypeError, ValueError):
            abort(400)
        if not 0 <= item < len(step["_answers"]):
            abort(400)
        ok = payload.get("answer") == step["_answers"][item]
        if ok and item not in walk["hits"] and key not in marks:
            walk["hits"].append(item)
            _save_walk(walk)
        return jsonify(ok=ok, answer=step["_answers"][item])

    if key in marks:   # cada passo conta uma vez
        return jsonify(ok=bool(marks[key]), repeated=True, answer=step.get("_answer"))

    if kind in ("gap", "q"):
        ok = payload.get("answer") == step["_answer"]
        if not ok and walk.get("chance"):
            walk["chance"] = 0
            _save_walk(walk)
            return jsonify(ok=False, retry=True, message="O pardal segurou esta. Tente de novo.")
        marks[key] = int(ok)
        _save_walk(walk)
        out = {"ok": ok, "answer": step["_answer"]}
        if kind == "gap":
            out.update(text=step["_full"], ref=step["ref"])
        return jsonify(out)

    if kind == "build":
        order = payload.get("answer")
        try:
            errors = max(0, int(payload.get("errors", 0)))
        except (TypeError, ValueError):
            errors = 0
        right = order == step["_answer"]
        ok = right and errors <= 1
        marks[key] = int(ok)
        _save_walk(walk)
        return jsonify(ok=ok, complete=right, text=" ".join(step["_answer"]), ref=step["ref"], errors=errors)

    # recall: a própria pessoa diz se lembrou. A nota move a caixa do cartão (pedra antiga) ou define a da pedra nova.
    grade = payload.get("grade")
    if grade not in GRADES:
        abort(400)
    marks[key] = 0 if grade == "again" else 1
    out = {"ok": grade != "again", "grade": grade}
    if step["old"]:
        user = current_user()
        if user:
            result = journey.rate_card(user["id"], step["verse_id"], grade)
            if result:
                out.update(box=result[0], due=result[1].isoformat())
        else:
            box, due = journey.next_box(step["box"], grade)
            out.update(box=box, due=due.isoformat())
        if "box" in out:
            walk["news"][str(step["verse_id"])] = [out["box"], out["due"]]
    else:
        walk["rg"] = grade
    _save_walk(walk)
    return jsonify(out)


def _stone_for(grade):
    """Primeira caixa da pedra nova: lembrou inteiro volta em 2 dias; senão, amanhã."""
    box = 1 if grade == "good" else 0
    return box, journey.today() + timedelta(days=journey.INTERVALS[box] if box else 1)


@bp.post("/caminho/chegar")
def arrive():
    """Fim da caminhada. Uma chegada por dia: avança a parada, cria a pedra e dá os pontos."""
    payload = request.get_json(silent=True) or {}
    walk = _walk_or_404(payload.get("walk"))
    steps = build_walk(walk)
    scored = [i for i, s in enumerate(steps) if s["k"] in SCORED]
    marks = [walk["marks"].get(str(i)) for i in scored]
    if any(m is None for m in marks):
        abort(400, description="Faltam passos nesta caminhada.")
    right = sum(marks)
    user = current_user()
    today = journey.today()
    summary = {"ok": True, "marks": marks, "right": right, "total": len(marks), "mode": walk["m"]}
    if walk["m"] == "polish":
        summary["stones"] = walk["news"]
        session.pop("caminho", None)
        return jsonify(summary)

    dest = STOPS[walk["s"]]
    verse = stop_verse(dest)
    box, due = _stone_for(walk.get("rg") or "again")
    xp = 0
    if user:
        reached, last_day = progress(user["id"])
        if last_day == today.isoformat() or reached + 1 != walk["s"]:
            session.pop("caminho", None)
            return jsonify(ok=False, reason="hoje", message="A caminhada de hoje já foi registrada.")
        write_one("""INSERT INTO memo_cards(user_id, verse_id, box, due_day, added_day) VALUES(?,?,?,?,?)
                     ON CONFLICT(user_id, verse_id) DO NOTHING""",
                  (user["id"], verse["id"], box, due.isoformat(), today.isoformat()))
        _save_progress(user["id"], walk["s"], today.isoformat())
        if journey.award("caminho", dest["id"], detail=f"{right}/{len(marks)}"):
            xp = journey.XP["caminho"]
        streak = journey.summary()["streak"]
    else:
        if session.get("caminho_last") == today.isoformat():
            session.pop("caminho", None)
            return jsonify(ok=False, reason="hoje", message="A caminhada de hoje já foi registrada.")
        session["caminho_last"] = today.isoformat()
        streak = None
    session.pop("caminho", None)
    reached = walk["s"]
    pal = dest.get("pal")
    nxt = STOPS[reached + 1]["name"] if reached + 1 < len(STOPS) else None
    summary.update(stop=dest["id"], name=dest["name"], reached=reached, day=today.isoformat(),
                   stone={"box": box, "due": due.isoformat(), "verse_id": verse["id"], "ref": verse["reference"]},
                   pal=pal and {"slug": pal, **PALS[pal]}, next=nxt, xp=xp, streak=streak, stones=walk["news"],
                   share={"kind": ROUTE_NAME, "url": "/praticar", "title": f"Cheguei {at(dest, 'a')}",
                          "text": f"“{' '.join(dest['build'])}” ({verse['reference']})",
                          "message": f"Cheguei {at(dest, 'a')} no {ROUTE_NAME}.\n“{' '.join(dest['build'])}” ({verse['reference']})\n"
                                     f"{right} de {len(marks)} passos certos."})
    return jsonify(summary)


@bp.post("/caminho/importar")
@login_required
def import_guest():
    """Leva o caminho feito no aparelho para a conta. Nada vindo do aparelho passa sem conferência."""
    payload = request.get_json(silent=True) or {}
    try:
        reached = int(payload.get("reached", -1))
    except (TypeError, ValueError):
        abort(400)
    if not -1 <= reached < len(STOPS):
        abort(400)
    today = journey.today()
    days = set()
    for value in (payload.get("days") or [])[:60]:
        try:
            day = date.fromisoformat(str(value))
        except ValueError:
            continue
        if today - timedelta(days=60) <= day <= today:
            days.add(day.isoformat())
    stones = payload.get("stones") if isinstance(payload.get("stones"), dict) else {}
    user = current_user()
    current, last_day = progress(user["id"])
    if reached <= current:
        return jsonify(ok=True, imported=False, reached=current)
    for stop in STOPS[:reached + 1]:
        info = stones.get(stop["id"]) if isinstance(stones.get(stop["id"]), dict) else {}
        try:
            box = max(0, min(6, int(info.get("box", 0))))
        except (TypeError, ValueError):
            box = 0
        try:
            due = date.fromisoformat(str(info.get("due")))
        except ValueError:
            due = today + timedelta(days=journey.INTERVALS[box])
        due = min(max(due, today), today + timedelta(days=journey.INTERVALS[box]))
        verse = stop_verse(stop)
        write_one("""INSERT INTO memo_cards(user_id, verse_id, box, due_day, added_day) VALUES(?,?,?,?,?)
                     ON CONFLICT(user_id, verse_id) DO NOTHING""",
                  (user["id"], verse["id"], box, due.isoformat(), today.isoformat()))
    walked_today = today.isoformat() in days
    _save_progress(user["id"], reached, today.isoformat() if walked_today or last_day == today.isoformat() else last_day)
    if walked_today:
        journey.award("caminho", STOPS[reached]["id"], detail="importado")
    journey.forget_summary(user["id"])
    return jsonify(ok=True, imported=True, reached=reached)
