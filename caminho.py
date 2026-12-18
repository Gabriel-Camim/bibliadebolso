"""O Caminho: a aba Praticar como uma caminhada por rotas em sequência (Galileia, Páscoa, Atos, Gênesis...).

Uma parada por dia. Cada caminhada (~3 min) tem cena e versículo, completar a palavra, uma pergunta do caminho,
montar o versículo, recordar de cor (uma pedra empoeirada ou a de hoje) e um trecho rápido. Ao chegar, a parada
avança, o versículo vira uma "pedra" (um cartão comum de memo_cards, revisado pelas caixas de Leitner) e a pessoa
ganha pontos com award("caminho"), que conta como a missão de memorizar do Hoje. Ao chegar à última parada de uma
rota, a caminhada seguinte abre a rota seguinte (com a tela de abertura da rota).

O progresso é o índice global da parada (caminho_content.STOPS), guardado em path_progress na linha "galileia".

As respostas nunca saem do servidor: a caminhada é montada a partir de uma semente e o estado dela (marcas,
pedras revisadas) fica na tabela path_walks, pelo id aleatório da caminhada. Nada da caminhada vai para o
cookie de sessão: assim um pedido paralelo que regrave a sessão (prefetch, outra aba) não apaga a caminhada.
A montagem do versículo é a exceção natural: a ordem é o próprio versículo, que a pessoa leu no primeiro passo.

Visitante: o progresso fica no aparelho (localStorage) e entra na conta com POST /caminho/importar, conferido aqui.
"""
import json
import random
import secrets
import time
from datetime import date, timedelta

from flask import Blueprint, abort, jsonify, request, session

import corpus
import journey
import verse_quality
from accounts import current_user, login_required
from caminho_content import (COMPANY_ONLY, FLASH, FLASH_BONUS, FLASH_SECONDS, PALS, ROUTE, ROUTES, STOP_INDEX, STOPS,
                             place, route_of, span)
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
    CREATE TABLE IF NOT EXISTS path_walks (
        id TEXT PRIMARY KEY,
        user_id INTEGER REFERENCES users(id) ON DELETE CASCADE,
        day TEXT NOT NULL,
        data TEXT NOT NULL,
        updated INTEGER NOT NULL DEFAULT 0
    );
    CREATE INDEX IF NOT EXISTS path_walks_day ON path_walks(day);
"""
SCORED = ("gap", "q", "build", "recall", "flash")
GRADES = ("good", "hard", "again")
# Quem passa uns dias longe não perde nada: a volta começa leve, só com as pedras mais empoeiradas.
AWAY_DAYS = 3
POLISH_MAX = 3
WALK_KEEP_DAYS = 2          # caminhadas mais velhas que isso saem do banco
PRACTICE_KINDS = {"quiz", "memo_add", "memo_review", "memo_game", "mood", "plan_day", "trail_done",
                  "momento_dia", "oracao_grupo", "caminho"}
WEEKDAY_LETTERS = ("S", "T", "Q", "Q", "S", "S", "D")
WEEKDAY_NAMES = ("segunda", "terça", "quarta", "quinta", "sexta", "sábado", "domingo")
LAST = len(STOPS) - 1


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
    forms = {"a": {"": "a", "o": "ao", "a": "à", "os": "aos", "as": "às"},
             "em": {"": "em", "o": "no", "a": "na", "os": "nos", "as": "nas"},
             "para": {"": "para", "o": "para o", "a": "para a", "os": "para os", "as": "para as"},
             "de": {"": "de", "o": "do", "a": "da", "os": "dos", "as": "das"}}
    return f"{forms[prep][art]} {stop['name']}"


def public_stops():
    """O que a página pode saber de cada parada: nada de lacuna, pergunta ou erros."""
    out = []
    for stop in STOPS:
        verse = stop_verse(stop)
        out.append({"id": stop["id"], "name": stop["name"], "icon": stop["icon"], "scene": stop["scene"],
                    "short": stop["short"], "ref": verse["reference"] if verse else stop["short"],
                    "verse_id": verse["id"] if verse else None, "pal": stop.get("pal"), "art": stop.get("art", ""),
                    "route": stop["route"]})
    return out


def public_routes():
    return [{**{k: r[k] for k in ("id", "name", "from", "to", "tagline", "mood", "number", "start", "end", "pal")},
             "span": span(r), "until": place("até", r["to"])} for r in ROUTES]


def pals_until(reached):
    return [s["pal"] for s in STOPS[:reached + 1] if s.get("pal")]


def map_route(state):
    """A rota que o mapa mostra: a da próxima parada; no dia em que a pessoa chegou, a da parada de hoje."""
    if state is None:
        return ROUTES[0]
    reached = state["reached"]
    return route_of(reached if state["walked_today"] or reached >= LAST else reached + 1)


# ───────────────────────── Progresso ─────────────────────────

def progress(user_id):
    row = get_db().execute("SELECT stop_index, last_day FROM path_progress WHERE user_id=? AND route=?",
                           (user_id, ROUTE)).fetchone()
    return (row[0], row[1]) if row else (-1, "")


def _save_progress(user_id, reached, last_day):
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
    reached = max(-1, min(reached, LAST))
    stones = {}
    for verse_id, box, due in card_rows.fetchall():
        if verse_id in stop_ids and STOP_INDEX[stop_ids[verse_id]] <= reached:
            stones[stop_ids[verse_id]] = {"box": box, "due": due <= todays}
    active = sorted({r[0] for r in events if r[1] in PRACTICE_KINDS and r[0] < todays})
    away = (today - date.fromisoformat(active[-1])).days if active else None
    return {"reached": reached, "walked_today": last_day == todays, "stones": stones,
            "due_total": due_rows.fetchone()[0] or 0, "week": week_steps(events, today),
            "streak": data["streak"], "away": away, "pals": pals_until(reached)}


def _stones_word(n):
    return f"{n} {'pedras' if n > 1 else 'pedra'}"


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
    route = route_of(reached)
    if reached >= LAST:
        return {"title": f"Você chegou {at(here, 'a')}.",
                "lead": f"O caminho inteiro terminou: {len(STOPS)} paradas, {len(STOPS)} pedras. Elas continuam com você: cada uma volta no dia certo para não esquecer.",
                "go": f"Polir {_stones_word(due)}" if due else "Treino livre",
                "action": "polish" if due else "games", "note": f"{len(ROUTES)} rotas, {len(STOPS)} pedras."}
    nxt = STOPS[reached + 1]
    nroute = route_of(reached + 1)
    opens = nroute is not route
    if state["walked_today"]:
        n = min(due, POLISH_MAX)
        lead = (f"{route['name']} terminou. Amanhã começa {nroute['name']}, {span(nroute)}." if opens else
                f"Amanhã o caminho segue {at(nxt, 'para')}.") + " Se quiser ficar mais um pouco, tire a poeira das pedras que já tem."
        return {"title": f"Você chegou {at(here, 'a')}.", "lead": lead,
                "go": f"Polir {_stones_word(n)}" if n else "Treino livre",
                "action": "polish" if n else "games", "note": "A caminhada de hoje já conta."}
    if opens:
        lead = (f"Hoje começa {nroute['name']}, {span(nroute)}. {nroute['tagline']}".strip())
        return {"title": f"Você está {at(here, 'em')}.", "lead": lead, "go": "Começar a nova rota", "action": "walk",
                "note": f"Rota {nroute['number']} de {len(ROUTES)} · {nxt['name']} · 3 min"}
    left = nroute["end"] - reached
    if state.get("away") is not None and state["away"] >= AWAY_DAYS:
        lead = (f"Que bom te ver de novo. Nada se perdeu: você continua {at(here, 'em')}. "
                f"Hoje o caminho segue {at(nxt, 'para')}, só com a pedra mais empoeirada no trajeto.")
    else:
        lead = (f"Hoje o caminho segue {at(nxt, 'para')}"
                + (f", e {due} {'pedras pedem' if due > 1 else 'pedra pede'} revisão no trajeto" if due else "")
                + f". {'Falta' if left == 1 else 'Faltam'} {left} {'parada' if left == 1 else 'paradas'} {place('até', nroute['to'])}.")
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
    """Monta a caminhada inteira (com as respostas) a partir do estado guardado. Mesma semente, mesma caminhada."""
    rng = random.Random(walk["w"])
    steps = []
    pals = set(walk.get("pals") or ())
    dest = STOPS[walk["s"]] if walk["m"] == "walk" else None
    old = walk.get("due") or []
    if dest:
        verse = stop_verse(dest)
        quote = " ".join(dest["build"])
        route = route_of(walk["s"])
        if dest["local"] == 0 and route["number"] > 1:
            steps.append({"k": "route", "route": route["id"], "name": route["name"], "from": route["from"],
                          "to": route["to"], "tagline": route["tagline"], "intro": route["intro"], "number": route["number"],
                          "of": len(ROUTES), "stops": route["end"] - route["start"] + 1, "mood": route["mood"]})
        steps.append({"k": "intro", "stop": dest["id"], "name": dest["name"], "icon": dest["icon"],
                      "scene": dest["scene"], "text": verse["text"], "ref": verse["reference"], "verse_id": verse["id"]})
        wrong = list(dest["wrong"])
        if "corca" in pals:          # a corça afasta uma opção errada
            wrong = wrong[:2]
        options = [dest["gap"], *wrong]
        rng.shuffle(options)
        steps.append({"k": "gap", "text": _blank(verse["text"], dest["gap"]), "ref": verse["reference"], "options": options,
                      "hint": dest["gap"][0] if "pomba" in pals else None, "fewer": True if "corca" in pals else None,
                      "_answer": dest["gap"], "_full": verse["text"]})
        q = dest["question"]
        options = [q["answer"], *q["wrong"]]
        rng.shuffle(options)
        steps.append({"k": "q", "prompt": q["prompt"], "quote": quote, "options": options,
                      "book": corpus.BOOKS[dest["ref"][0]] if "aguia" in pals else None, "_answer": q["answer"]})
        pieces = list(dest["build"])
        while len(pieces) > 1 and pieces == list(dest["build"]):
            rng.shuffle(pieces)
        steps.append({"k": "build", "pieces": pieces, "ref": verse["reference"], "_answer": list(dest["build"]),
                      "given": 1 if "cordeiro" in pals else None, "tolerance": 2 if "boi" in pals else 1})
        if old:
            steps.append(_recall_step(old[0], True, pals))
        else:
            steps.append({"k": "recall", "verse_id": verse["id"], "ref": verse["reference"], "name": dest["name"],
                          "words": quote, "old": False, "box": 0, "shown": 2 if "leao" in pals else None})
    else:
        for item in old[:POLISH_MAX]:
            steps.append(_recall_step(item, True, pals))
    steps.append(_flash_step(rng, walk, pals))
    steps.append({"k": "arrive"})
    return steps


def _recall_step(item, old, pals=()):
    """item = (verse_id, box). Pedra do Caminho mostra o nome da parada; outro cartão, a referência."""
    verse_id, box = item
    stop = next((s for s in STOPS if stop_verse(s) and stop_verse(s)["id"] == verse_id), None)
    if stop:
        ref, words, name = stop_verse(stop)["reference"], " ".join(stop["build"]), stop["name"]
    else:
        ref, words = _card_text(verse_id)
        name = ref
    return {"k": "recall", "verse_id": verse_id, "ref": ref, "name": name, "words": words, "old": old, "box": box,
            "stop": stop["id"] if stop else None, "shown": 2 if "leao" in pals else None}


def _flash_step(rng, walk, pals=()):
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
    seconds = FLASH_SECONDS + sum(bonus for slug, bonus in FLASH_BONUS.items() if slug in pals)
    return {"k": "flash", "items": public, "seconds": seconds, "need": 2 if "formiga" in pals else 3,
            "_answers": [i["answer"] for i in items]}


def public_step(step):
    return {k: v for k, v in step.items() if not k.startswith("_") and v is not None}


# Estado da caminhada no banco (path_walks), pelo id. Só quem começou a caminhada sabe o id; com conta, o id
# também precisa ser da mesma pessoa.

def _new_walk_id():
    return secrets.token_urlsafe(18)


def _store_walk(walk, user, insert=False):
    data = json.dumps(walk, separators=(",", ":"), ensure_ascii=False)
    if insert:
        write_one("INSERT INTO path_walks(id, user_id, day, data, updated) VALUES(?,?,?,?,?)",
                  (walk["w"], user["id"] if user else None, walk["d"], data, int(time.time())))
    else:
        write_one("UPDATE path_walks SET data=?, updated=? WHERE id=?", (data, int(time.time()), walk["w"]))


def load_walk(walk_id, user=None):
    """A caminhada guardada, ou None. Confere o dia e a pessoa."""
    if not isinstance(walk_id, str) or not 8 <= len(walk_id) <= 64:
        return None
    row = get_db().execute("SELECT user_id, day, data FROM path_walks WHERE id=?", (walk_id,)).fetchone()
    if not row or row[1] != journey.today().isoformat():
        return None
    if (row[0] or None) != (user["id"] if user else None):
        return None
    try:
        return json.loads(row[2])
    except (TypeError, ValueError):
        return None


def _walk_or_409(walk_id):
    walk = load_walk(walk_id, current_user())
    if walk is None:
        abort(409, description="Esta caminhada expirou. Abra o Praticar de novo.")
    return walk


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
        reached = max(-1, min(reached, LAST))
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
        if reached >= LAST:
            return jsonify(ok=False, reason="fim", message=f"Você já chegou {at(STOPS[LAST], 'a')}: o caminho inteiro está feito.")
    elif not due:
        return jsonify(ok=False, reason="limpas", message="Nenhuma pedra com poeira agora.")
    walk = {"w": _new_walk_id(), "d": today.isoformat(), "m": mode, "s": reached + 1 if mode == "walk" else -1,
            "reached": reached, "due": [list(d) for d in due[:1 if mode == "walk" else POLISH_MAX]],
            "pals": pals_until(reached), "marks": {}, "chance": 1 if "pardal" in pals_until(reached) else 0,
            "hits": [], "rg": None, "news": {}}
    # Limpa as caminhadas velhas e o estado antigo que ficava no cookie (versões anteriores).
    write_one("DELETE FROM path_walks WHERE day < ?", ((today - timedelta(days=WALK_KEEP_DAYS)).isoformat(),))
    session.pop("caminho", None)
    _store_walk(walk, user, insert=True)
    steps = build_walk(walk)
    origin = STOPS[reached]["name"] if reached >= 0 else "Início"
    out = dict(ok=True, walk=walk["w"], mode=mode, origin=origin,
               dest=STOPS[walk["s"]]["name"] if mode == "walk" else "Pedras polidas",
               steps=[public_step(s) for s in steps], pals=walk["pals"])
    if mode == "walk":
        out["route"] = route_of(walk["s"])["id"]
    return jsonify(out)


@bp.post("/caminho/passo")
def check():
    """Confere uma resposta. Devolve se acertou e, quando errou, a resposta certa com a referência."""
    payload = request.get_json(silent=True) or {}
    walk = _walk_or_409(payload.get("walk"))
    user = current_user()
    steps = build_walk(walk)
    try:
        index = int(payload.get("step"))
    except (TypeError, ValueError):
        abort(400)
    if not 0 <= index < len(steps) or steps[index]["k"] not in SCORED:
        abort(400)
    if walk.get("done"):
        abort(409, description="Esta caminhada já chegou.")
    step = steps[index]
    key = str(index)
    marks = walk["marks"]
    kind = step["k"]

    if kind == "flash":
        if payload.get("done"):
            hits = len(set(walk["hits"]))
            if key not in marks:
                marks[key] = 1 if hits >= step["need"] else 0
                _store_walk(walk, user)
            return jsonify(ok=bool(marks[key]), hits=hits, need=step["need"])
        try:
            item = int(payload.get("item"))
        except (TypeError, ValueError):
            abort(400)
        if not 0 <= item < len(step["_answers"]):
            abort(400)
        ok = payload.get("answer") == step["_answers"][item]
        if ok and item not in walk["hits"] and key not in marks:
            walk["hits"].append(item)
            _store_walk(walk, user)
        return jsonify(ok=ok, answer=step["_answers"][item])

    if key in marks:   # cada passo conta uma vez
        return jsonify(ok=bool(marks[key]), repeated=True, answer=step.get("_answer"))

    if kind in ("gap", "q"):
        ok = payload.get("answer") == step["_answer"]
        if not ok and walk.get("chance"):
            walk["chance"] = 0
            _store_walk(walk, user)
            return jsonify(ok=False, retry=True, message="O pardal segurou esta. Tente de novo.")
        marks[key] = int(ok)
        _store_walk(walk, user)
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
        ok = right and errors <= step["tolerance"]
        marks[key] = int(ok)
        _store_walk(walk, user)
        return jsonify(ok=ok, complete=right, text=" ".join(step["_answer"]), ref=step["ref"], errors=errors)

    # recall: a própria pessoa diz se lembrou. A nota move a caixa do cartão (pedra antiga) ou define a da pedra nova.
    grade = payload.get("grade")
    if grade not in GRADES:
        abort(400)
    marks[key] = 0 if grade == "again" else 1
    out = {"ok": grade != "again", "grade": grade}
    if step["old"]:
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
    _store_walk(walk, user)
    return jsonify(out)


def _stone_for(grade):
    """Primeira caixa da pedra nova: lembrou inteiro volta em 2 dias; senão, amanhã."""
    box = 1 if grade == "good" else 0
    return box, journey.today() + timedelta(days=journey.INTERVALS[box] if box else 1)


def _arrival(walk, marks, xp, streak, stone, again=False):
    """O resumo da chegada, igual na primeira vez e numa repetição do mesmo pedido."""
    today = journey.today()
    right = sum(marks)
    reached = walk["s"]
    dest = STOPS[reached]
    verse = stop_verse(dest)
    route = route_of(reached)
    pal = dest.get("pal")
    nxt = STOPS[reached + 1] if reached < LAST else None
    out = {"ok": True, "marks": marks, "right": right, "total": len(marks), "mode": "walk", "again": again,
           "stop": dest["id"], "name": dest["name"], "reached": reached, "day": today.isoformat(), "route": route["id"],
           "stone": {**stone, "verse_id": verse["id"], "ref": verse["reference"]},
           "pal": pal and {"slug": pal, **{k: v for k, v in PALS[pal].items() if k != "line"},
                           "line": dest.get("pal_line", ""), "company": pal in COMPANY_ONLY},
           "next": nxt["name"] if nxt else None, "xp": xp, "streak": streak, "stones": walk["news"],
           "share": {"kind": route["name"], "url": "/praticar", "title": f"Cheguei {at(dest, 'a')}",
                     "text": f"“{' '.join(dest['build'])}” ({verse['reference']})",
                     "message": f"Cheguei {at(dest, 'a')} no {route['name']}.\n“{' '.join(dest['build'])}” ({verse['reference']})\n"
                                f"{right} de {len(marks)} passos certos."}}
    if reached == route["end"]:
        nroute = route_of(reached + 1) if nxt else None
        out["finale"] = {"name": route["name"], "text": route["finale"], "stops": route["end"] - route["start"] + 1,
                         "next": nroute and {"name": nroute["name"], "span": span(nroute), "number": nroute["number"],
                                             "tagline": nroute["tagline"]}}
        out["share"]["title"] = f"Terminei {route['name']}"
        out["share"]["message"] = (f"Terminei {route['name']}, {span(route)}, no Praticar.\n"
                                   f"“{' '.join(dest['build'])}” ({verse['reference']})")
    return out


@bp.post("/caminho/chegar")
def arrive():
    """Fim da caminhada. Uma chegada por dia: avança a parada, cria a pedra e dá os pontos.

    Pedir de novo a chegada da mesma caminhada (a resposta se perdeu na rede, "Tentar de novo") devolve o mesmo
    resumo, sem contar duas vezes."""
    payload = request.get_json(silent=True) or {}
    walk = _walk_or_409(payload.get("walk"))
    if walk.get("done"):
        return jsonify({**walk["done"], "again": True})
    steps = build_walk(walk)
    scored = [i for i, s in enumerate(steps) if s["k"] in SCORED]
    marks = [walk["marks"].get(str(i)) for i in scored]
    if any(m is None for m in marks):
        abort(400, description="Faltam passos nesta caminhada.")
    user = current_user()
    today = journey.today()
    if walk["m"] == "polish":
        summary = {"ok": True, "marks": marks, "right": sum(marks), "total": len(marks), "mode": "polish",
                   "stones": walk["news"]}
        walk["done"] = summary
        _store_walk(walk, user)
        return jsonify(summary)

    dest = STOPS[walk["s"]]
    verse = stop_verse(dest)
    box, due = _stone_for(walk.get("rg") or "again")
    xp = 0
    if user:
        reached, last_day = progress(user["id"])
        if last_day == today.isoformat() and reached == walk["s"]:
            # Já chegou hoje a esta mesma parada (por outra aba ou outra caminhada): mostra a chegada que vale.
            row = get_db().execute("SELECT box, due_day FROM memo_cards WHERE user_id=? AND verse_id=?",
                                   (user["id"], verse["id"])).fetchone()
            stone = {"box": row[0], "due": row[1]} if row else {"box": box, "due": due.isoformat()}
            return jsonify(_arrival(walk, marks, 0, journey.summary()["streak"], stone, again=True))
        if last_day == today.isoformat() or reached + 1 != walk["s"]:
            return jsonify(ok=False, reason="hoje", reached=max(-1, min(reached, LAST)), day=last_day,
                           message="A caminhada de hoje já foi registrada.")
        write_one("""INSERT INTO memo_cards(user_id, verse_id, box, due_day, added_day) VALUES(?,?,?,?,?)
                     ON CONFLICT(user_id, verse_id) DO NOTHING""",
                  (user["id"], verse["id"], box, due.isoformat(), today.isoformat()))
        _save_progress(user["id"], walk["s"], today.isoformat())
        if journey.award("caminho", dest["id"], detail=f"{sum(marks)}/{len(marks)}"):
            xp = journey.XP["caminho"]
        streak = journey.summary()["streak"]
    else:
        if session.get("caminho_last") == today.isoformat():
            return jsonify(ok=False, reason="hoje", message="A caminhada de hoje já foi registrada.")
        session["caminho_last"] = today.isoformat()
        streak = None
    summary = _arrival(walk, marks, xp, streak, {"box": box, "due": due.isoformat()})
    walk["done"] = summary
    _store_walk(walk, user)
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
