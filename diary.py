"""Diário pessoal: entradas livres e as anotações da Bíblia (bible_notes) numa só linha do tempo.

As anotações continuam sendo editadas na Bíblia e nunca são copiadas ou alteradas aqui; o diário
apenas as lê, junto com as entradas livres (tabela própria). Tudo é privado: cada consulta filtra
pelo usuário da sessão."""
import re
import uuid
import time as _time
from contextlib import closing
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from flask import Blueprint, abort, flash, jsonify, redirect, render_template, request, session, url_for

import bible_notes
import corpus
from accounts import current_user, login_required
from core import get_db

bp = Blueprint("diary", __name__)
TZ = ZoneInfo("America/Sao_Paulo")
BODY_MAX = 4000
PAGE = 40
MOODS = {"grato": "Grato", "paz": "Em paz", "esperanca": "Esperançoso", "ansioso": "Ansioso",
         "triste": "Triste", "cansado": "Cansado"}
PROMPTS = [
    "Pelo que você é grato hoje?", "Que pessoa você quer abençoar nesta semana?",
    "Onde você viu a bondade de Deus hoje?", "O que está pesando no seu coração agora?",
    "Que promessa de Deus você quer guardar hoje?", "O que você aprendeu esta semana sobre a fé?",
    "Que medo você quer entregar em oração?", "Quem precisa do seu perdão, ou de quem você precisa?",
    "Que pequena alegria quase passou despercebida hoje?", "O que você pediria a Deus se pudesse falar sem filtro?",
    "Como Deus cuidou de você nos últimos dias?", "Que passo de obediência está pedindo coragem?",
    "O que você quer lembrar daqui a um ano?", "Em que área você precisa descansar em Deus?",
    "Que versículo tem andado com você?", "Quem esteve com você neste dia, e como agradecer?",
    "O que mudou em você desde o mês passado?", "Que oração você viu ser respondida?",
    "O que você quer entregar antes de dormir?", "Que atitude de amor você pode ter amanhã?",
    "O que você anda adiando que Deus já te mostrou?", "Qual foi o melhor momento do seu dia?",
    "Que cansaço você carrega em silêncio?", "O que significa confiar, hoje, para você?",
    "Que palavra resume a sua semana?", "Que dificuldade se tornou aprendizado?",
    "Do que você precisa se despedir para recomeçar?", "Que bênção você quer pedir pela sua família?",
    "O que você diria ao você de cinco anos atrás?", "Que sinal de esperança você viu hoje?",
    "Como você quer terminar este dia?",
]


def init_diary(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS diary_entries (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            body TEXT NOT NULL,
            mood TEXT,
            tags TEXT NOT NULL DEFAULT '',
            prompt TEXT,
            is_prayer INTEGER NOT NULL DEFAULT 0,
            answered INTEGER NOT NULL DEFAULT 0,
            created_at INTEGER NOT NULL,
            updated_at INTEGER NOT NULL,
            request_id TEXT,
            UNIQUE(user_id, request_id)
        );
        CREATE INDEX IF NOT EXISTS diary_entries_user_time ON diary_entries(user_id, created_at DESC);
    """)


def _today():
    return datetime.now(TZ).date()


def todays_prompt(day=None):
    return PROMPTS[(day or _today()).toordinal() % len(PROMPTS)]


def _tags(raw):
    """Marcadores: até 5, minúsculos, só letras, números e hífen."""
    found = []
    for part in re.split(r"[,\s#]+", raw or ""):
        part = re.sub(r"[^\w-]", "", part.lower(), flags=re.UNICODE).strip("-_")[:24]
        if part and part not in found:
            found.append(part)
    return found[:5]


def _day(ts):
    return datetime.fromtimestamp(ts, TZ).date()


def _free(row):
    return {"kind": "free", "id": row["id"], "ts": row["created_at"], "day": _day(row["created_at"]),
            "body": row["body"], "title": "", "ref": "", "url": "", "excerpt": "", "mood": row["mood"],
            "mood_label": MOODS.get(row["mood"], ""), "tags": [t for t in row["tags"].split(",") if t],
            "prompt": row["prompt"], "is_prayer": bool(row["is_prayer"]), "answered": bool(row["answered"])}


def _note(note):
    return {"kind": "note", "id": note["id"], "ts": note["created_at"], "day": _day(note["created_at"]),
            "body": note["body"], "title": note["title"], "ref": note["reference"], "url": note["url"],
            "excerpt": note["excerpt"], "mood": None, "mood_label": "", "tags": [], "prompt": None,
            "is_prayer": False, "answered": False, "quick": note["quick"], "color": note["color"],
            "book": note["book"], "chapter": note["chapter"], "start": note["start_verse"]}


def entries_for(user_id):
    """Entradas livres + anotações da Bíblia (sem os marca-páginas vazios), mais novas primeiro."""
    db = get_db()
    items = [_free(r) for r in db.execute(
        "SELECT * FROM diary_entries WHERE user_id=? ORDER BY created_at DESC, id DESC LIMIT 5000", (user_id,))]
    rows = db.execute(f"SELECT {bible_notes.FIELDS} FROM bible_notes WHERE user_id=? ORDER BY created_at DESC LIMIT 5000",
                      (user_id,))
    for row in rows:
        note = bible_notes._public(row)
        # Marca-páginas e grifos sem texto aparecem só como referência; são parte da jornada.
        items.append(_note(note))
    items.sort(key=lambda e: (e["ts"], e["id"]), reverse=True)
    return items


def _search_blob(entry):
    return corpus._fold(" ".join([entry["body"], entry["title"], entry["ref"], entry["excerpt"], " ".join(entry["tags"]),
                                  entry["prompt"] or "", entry["mood_label"]]))


def _filter(items, q, tag, kind):
    if kind == "livres":
        items = [e for e in items if e["kind"] == "free"]
    elif kind == "versiculos":
        items = [e for e in items if e["kind"] == "note"]
    elif kind == "oracoes":
        items = [e for e in items if e["is_prayer"]]
    elif kind == "respondidas":
        items = [e for e in items if e["answered"]]
    if tag:
        items = [e for e in items if tag in e["tags"]]
    if q:
        terms = corpus._fold(q).split()
        items = [e for e in items if all(t in _search_blob(e) for t in terms)]
    return items


def year_ago(items, today=None):
    today = today or _today()
    try:
        center = today.replace(year=today.year - 1)
    except ValueError:                       # 29 de fevereiro
        center = today.replace(year=today.year - 1, day=28)
    near = [e for e in items if abs((e["day"] - center).days) <= 3 and (e["body"] or e["title"])]
    near.sort(key=lambda e: abs((e["day"] - center).days))
    return near[:3]


def week_entries(items, today=None):
    today = today or _today()
    start = today - timedelta(days=6)
    return [e for e in items if start <= e["day"] <= today and (e["body"] or e["title"])]


@bp.before_request
def _gate():
    if current_user() is None:
        # Entrar e voltar ao diário.
        if request.method == "GET":
            return redirect(url_for("accounts.login", next=request.full_path.rstrip("?")))
        abort(401)


@bp.get("/diario")
def index():
    user = current_user()
    q = " ".join(request.args.get("q", "").split())[:80]
    tag = (_tags(request.args.get("marcador", "")) or [""])[0]
    kind = request.args.get("tipo", "")
    page = max(1, request.args.get("pagina", 1, type=int) or 1)
    items = entries_for(user["id"])
    all_tags = {}
    for e in items:
        for t in e["tags"]:
            all_tags[t] = all_tags.get(t, 0) + 1
    shown = _filter(items, q, tag, kind)
    window = shown[:PAGE * page]
    today = _today()
    prompt = todays_prompt(today)
    answered_today = any(e["kind"] == "free" and e["prompt"] == prompt and e["day"] == today for e in items)
    today_mood = next((e["mood"] for e in items if e["kind"] == "free" and e["mood"] and e["day"] == today), None)
    groups = []
    for e in window:
        if not groups or groups[-1]["day"] != e["day"]:
            groups.append({"day": e["day"], "entries": []})
        groups[-1]["entries"].append(e)
    return render_template(
        "diario.html", request_id=str(uuid.uuid4()), groups=groups, total=len(shown), has_more=len(shown) > len(window), page=page, q=q, tag=tag, kind=kind,
        tags=sorted(all_tags.items(), key=lambda kv: (-kv[1], kv[0]))[:14], moods=MOODS, prompt=prompt,
        answered_today=answered_today, today_mood=today_mood, today=today, ago=year_ago(items, today),
        counts={"livres": sum(e["kind"] == "free" for e in items), "versiculos": sum(e["kind"] == "note" for e in items),
                "oracoes": sum(e["is_prayer"] for e in items), "respondidas": sum(e["answered"] for e in items)},
        week=len(week_entries(items, today)), empty=not items, disabled=bool(user["disabled"]))


def _fields():
    return request.get_json(silent=True) or {} if request.is_json else request.form


def _clean(fields):
    body = fields.get("body", "")
    if not isinstance(body, str) or "\x00" in body or len(body.strip()) == 0 or len(body) > BODY_MAX:
        abort(422, description=f"Escreva até {BODY_MAX} caracteres.")
    mood = fields.get("mood") or None
    if mood is not None and mood not in MOODS:
        abort(422, description="Escolha um humor da lista.")
    prompt = fields.get("prompt") or None
    if prompt is not None and (not isinstance(prompt, str) or prompt != todays_prompt()):
        prompt = None              # só vale a pergunta do dia atual
    tag_list = _tags(fields.get("tags", "") if isinstance(fields.get("tags", ""), str) else "")
    trail = fields.get("trail")
    if isinstance(trail, str) and ":" in trail:
        # Linha escrita num dia de trilha: guarda a pergunta do dia da trilha e marca com o nome dela.
        import reading_plans
        slug, _, number = trail.partition(":")
        plan = reading_plans.PLANS.get(slug)
        if plan is not None and number.isdigit() and 1 <= int(number) <= len(plan.readings):
            prompt = plan.readings[int(number) - 1].question
            tag_list = [slug] + [t for t in tag_list if t != slug][:4]
    tags = ",".join(tag_list)
    prayer = 1 if str(fields.get("is_prayer", "")).lower() in {"1", "true", "on", "sim"} else 0
    return body.strip(), mood, tags, prompt, prayer


def _done(message, status=200):
    if request.is_json or request.accept_mimetypes.best == "application/json":
        return jsonify(message=message), status
    flash(message, "toast")
    return redirect(request.form.get("next") if re.match(r"^/(diario|trilhas/[a-z0-9-]+/dia/\d+)(\?|#|$)", request.form.get("next") or "") else url_for("diary.index"), code=303)


@bp.post("/diario")
def create():
    user = current_user()
    if user["disabled"]:
        abort(403, description="Esta conta está suspensa para novas entradas.")
    fields = _fields()
    body, mood, tags, prompt, prayer = _clean(fields)
    now = int(_time.time())
    request_id = fields.get("request_id") or None
    db = get_db()
    with db:
        db.execute("""INSERT INTO diary_entries(user_id,body,mood,tags,prompt,is_prayer,answered,created_at,updated_at,request_id)
                      VALUES(?,?,?,?,?,?,0,?,?,?) ON CONFLICT(user_id,request_id) DO NOTHING""",
                   (user["id"], body, mood, tags, prompt, prayer, now, now, request_id))
    return _done("Entrada salva no seu diário.", 201)


def _owned(entry_id):
    row = get_db().execute("SELECT * FROM diary_entries WHERE id=? AND user_id=?", (entry_id, current_user()["id"])).fetchone()
    if row is None:
        abort(404)
    return row


@bp.post("/diario/<int:entry_id>")
def edit(entry_id):
    row = _owned(entry_id)
    if current_user()["disabled"]:
        abort(403, description="Esta conta está suspensa para edições.")
    body, mood, tags, _prompt, prayer = _clean(_fields())
    db = get_db()
    with db:
        db.execute("UPDATE diary_entries SET body=?,mood=?,tags=?,is_prayer=?,answered=CASE WHEN ?=1 THEN answered ELSE 0 END,updated_at=? WHERE id=? AND user_id=?",
                   (body, mood, tags, prayer, prayer, int(_time.time()), row["id"], row["user_id"]))
    return _done("Entrada atualizada.")


@bp.post("/diario/<int:entry_id>/respondida")
def answered(entry_id):
    row = _owned(entry_id)
    if not row["is_prayer"]:
        abort(422, description="Só pedidos de oração podem ser marcados como respondidos.")
    db = get_db()
    with db:
        db.execute("UPDATE diary_entries SET answered=1-answered,updated_at=? WHERE id=? AND user_id=?",
                   (int(_time.time()), row["id"], row["user_id"]))
    return _done("Oração marcada como respondida." if not row["answered"] else "Marcação de resposta removida.")


@bp.post("/diario/<int:entry_id>/excluir")
def delete(entry_id):
    row = _owned(entry_id)
    db = get_db()
    with db:
        db.execute("DELETE FROM diary_entries WHERE id=? AND user_id=?", (row["id"], row["user_id"]))
    return _done("Entrada apagada.")


@bp.get("/diario/exportar")
def export():
    """Página de impressão (use Imprimir → Salvar como PDF). Inclui tudo, do mais antigo ao mais novo."""
    items = list(reversed(entries_for(current_user()["id"])))
    items = [e for e in items if e["body"] or e["title"] or e["kind"] == "note"]
    return render_template("diario_exportar.html", items=items, generated=_today(), name=current_user()["name"])


@bp.post("/diario/resumo")
def weekly():
    """Prepara, no chat de estudo, o pedido de resumo da semana. Só com aceite explícito.

    Nada é enviado à IA aqui: o texto vira rascunho na conversa e a pessoa decide enviar,
    dentro da cota e do aceite de privacidade do próprio estudo."""
    if request.form.get("aceite") != "1":
        abort(422, description="Marque o aceite para preparar o resumo.")
    items = week_entries(entries_for(current_user()["id"]))
    if not items:
        abort(422, description="Escreva algo esta semana para resumir.")
    lines, used = [], 0
    for e in reversed(items):
        text = (e["body"] or e["title"]).replace("\n", " ")
        text = (f"{e['ref']}: " if e["ref"] else "") + text
        piece = f"- {e['day']:%d/%m} {text[:220]}"
        if used + len(piece) > 1800:
            break
        lines.append(piece)
        used += len(piece)
    draft = ("Faça um resumo carinhoso da minha semana a partir destas anotações do meu diário, "
             "aponte um tema e sugira um versículo para a próxima semana:\n" + "\n".join(lines))
    session["diary_draft"] = draft[:2900]
    verse = None
    for e in items:
        if e["kind"] == "note":
            with closing(corpus._connect()) as c:
                row = c.execute("""SELECT id FROM verses WHERE book_code=? AND chapter=? AND start_verse<=? AND end_verse>=?
                                   AND text<>'' LIMIT 1""", (e["book"], e["chapter"], e["start"], e["start"])).fetchone()
            if row:
                verse = row["id"]
                break
    if verse is None:
        verse = corpus.random_verse()["id"]
    return redirect(url_for("study.start", verse_id=verse), code=303)
