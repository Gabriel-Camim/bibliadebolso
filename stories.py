"""Stories da comunidade: foto, frase ou versículo que fica no ar por 24 horas.

Regras
- Quem vê: o mesmo público das publicações (amigos, amigos de amigos ou público), nunca quem bloqueou ou foi bloqueado.
  Na faixa do topo do feed aparecem só os stories de amigos e de quem a pessoa segue; o público aparece no perfil.
- Some sozinho 24 horas depois (as consultas filtram por `expires`; a limpeza apaga a foto junto, sem guardar arquivo).
- Quem publicou vê quem viu e quem disse Amém. Ninguém mais vê essa lista.
- Responder vira mensagem direta, e só entre amigos (a mesma regra das mensagens).
- Denúncia segue a fila da moderação; com 3 denúncias de pessoas diferentes o story sai do ar até a análise.
  Quem denunciou deixa de ver aquele story na hora. Story denunciado não é apagado ao vencer enquanto a equipe não decide
  (fica até 7 dias), para a análise ver o que foi denunciado. Quem publicou recebe um aviso quando a equipe retira.
- Vídeo: até 60 segundos e 30 MB, guardado no banco em pedaços (a produção não tem disco permanente) e servido com
  Range, que o Safari exige para tocar vídeo. A primeira imagem vai junto como capa (fica em `media_id`).
- Menções (@nome) no texto avisam a pessoa, só se ela puder ver o story; no story viram link para o perfil.
As rotas ficam no blueprint da comunidade, então valem a porta de idade (12+), o beta fechado e a suspensão.
"""
import json
import re
import time

from flask import abort, flash, jsonify, make_response, redirect, render_template, request, url_for

import corpus
import friends
import social
import verse_quality
from accounts import current_user, login_required
from core import get_db

bp = social.bp
LIFETIME = 24 * 3600
PER_DAY = 20
BODY_MAX = 220
CAPTION_MAX = BODY_MAX           # o editor mostra o mesmo texto sobre a foto e sobre a cor: um limite só
REPLY_MAX = 500
RAIL_MAX = 30
KINDS = ("foto", "texto", "versiculo")
TEXT_STYLES = ("limpo", "caixa", "papel")
VERSE_STYLES = ("auto", "papel", "escuro", "limpo")
FONTS = {"moderna": "Moderna", "classica": "Clássica", "manuscrita": "Manuscrita", "forte": "Forte", "maquina": "Máquina"}
ALIGNS = ("l", "c", "r")
HEX_RE = re.compile(r"^#[0-9a-f]{6}$")
MAX_MENTIONS = 5
VIDEO_MAX_BYTES = 30 * 1024 * 1024
VIDEO_MAX_SECONDS = 60
VIDEO_CHUNK = 512 * 1024
UPLOAD_LIMIT = VIDEO_MAX_BYTES + 8 * 1024 * 1024      # vídeo + capa + campos do formulário
REVIEW_KEEP = 7 * 86400                              # story denunciado e ainda sem decisão fica guardado até 7 dias
STORY_AUDIENCES = {k: v for k, v in friends.AUDIENCES.items() if k != "eu"}
# Fundo dos stories de texto. Cores fixas (o story é um cartão: quem vê no tema noite vê o mesmo que quem publicou).
# Além destes, o fundo pode ser uma cor sólida (#rrggbb) escolhida no editor.
BACKGROUNDS = {"oliva": "Oliveira", "vinho": "Vinho", "ouro": "Ouro", "noite": "Noite", "areia": "Areia", "pergaminho": "Pergaminho"}
SOLIDS = ("#111111", "#f6ecd2", "#2f4a3c", "#6b2737", "#1f2f4f", "#c98b2e", "#d96c4f", "#e8a3b4", "#7fb3d5", "#ffffff")
COLORS = ("#ffffff", "#f6ecd2", "#111111", "#f0d391", "#8a3a4a", "#3d6250", "#9cc3e6", "#f2a7b5", "#f08a4b", "#b7d97a")

# Story `s` visível para o visitante de id `?` (recebe o id 7 vezes). Quem denunciou um story deixa de vê-lo.
VISIBLE_SQL = """s.hidden=0 AND s.expires>? AND (
    s.user_id=?
    OR s.audience='publico'
    OR (s.audience IN ('amigos','fof') AND EXISTS (SELECT 1 FROM friend_edges e WHERE e.u=s.user_id AND e.f=?))
    OR (s.audience='fof' AND EXISTS (SELECT 1 FROM friend_edges e1 JOIN friend_edges e2 ON e2.u=e1.f WHERE e1.u=s.user_id AND e2.f=?)))
    AND NOT EXISTS (SELECT 1 FROM user_blocks k WHERE (k.blocker_id=? AND k.blocked_id=s.user_id) OR (k.blocker_id=s.user_id AND k.blocked_id=?))
    AND NOT EXISTS (SELECT 1 FROM community_reports cr WHERE cr.kind='story' AND cr.target_id=s.id AND cr.reporter_id=?)
    AND EXISTS (SELECT 1 FROM users su WHERE su.id=s.user_id AND su.disabled=0)"""


def _now():
    return int(time.time())


def _visible_args(me):
    return (_now(), me, me, me, me, me, me)


def init(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS stories (
            id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            kind TEXT NOT NULL CHECK(kind IN ('foto','texto','versiculo')), media_id TEXT, body TEXT NOT NULL DEFAULT '',
            bg TEXT NOT NULL DEFAULT 'oliva', verse_id INTEGER, audience TEXT NOT NULL DEFAULT 'amigos',
            created INTEGER NOT NULL, expires INTEGER NOT NULL, hidden INTEGER NOT NULL DEFAULT 0, layout TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX IF NOT EXISTS stories_user ON stories(user_id, expires);
        CREATE INDEX IF NOT EXISTS stories_expires ON stories(expires);
        CREATE TABLE IF NOT EXISTS story_views (
            story_id INTEGER NOT NULL REFERENCES stories(id) ON DELETE CASCADE, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            created INTEGER NOT NULL, PRIMARY KEY(story_id, user_id)
        );
        CREATE TABLE IF NOT EXISTS story_amens (
            story_id INTEGER NOT NULL REFERENCES stories(id) ON DELETE CASCADE, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            created INTEGER NOT NULL, PRIMARY KEY(story_id, user_id)
        );
    """)
    have = {r[1] for r in db.execute("PRAGMA table_info(stories)")}
    if "layout" not in have:      # banco criado antes do editor em tela cheia
        db.execute("ALTER TABLE stories ADD COLUMN layout TEXT NOT NULL DEFAULT ''")
    if "video_id" not in have:    # banco criado antes do vídeo
        db.execute("ALTER TABLE stories ADD COLUMN video_id TEXT")
    db.executescript("""
        CREATE TABLE IF NOT EXISTS story_videos (
            id TEXT PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, mime TEXT NOT NULL,
            size INTEGER NOT NULL, seconds REAL NOT NULL DEFAULT 0, created INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS story_video_chunks (
            video_id TEXT NOT NULL REFERENCES story_videos(id) ON DELETE CASCADE, n INTEGER NOT NULL, data BLOB NOT NULL,
            PRIMARY KEY(video_id, n)
        );
        CREATE TABLE IF NOT EXISTS story_mentions (
            story_id INTEGER NOT NULL REFERENCES stories(id) ON DELETE CASCADE, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            handle TEXT NOT NULL, PRIMARY KEY(story_id, user_id)
        );
    """)


def clean_color(value):
    """Cor do editor: só #rrggbb (vai para um atributo style, então nada além disso passa)."""
    value = (value or "").strip().lower() if isinstance(value, str) else ""
    return value if HEX_RE.match(value) else ""


def clean_bg(value):
    return value if value in BACKGROUNDS else (clean_color(value) or "oliva")


def ink_for(hex_color):
    """Cor da letra sobre um fundo sólido: escura sobre cor clara, clara sobre cor escura."""
    r, g, b = (int(hex_color[i:i + 2], 16) / 255 for i in (1, 3, 5))
    lum = .2126 * r + .7152 * g + .0722 * b
    return "#241808" if lum > .55 else "#f8f1de"


def clean_layout(raw):
    """Posição, tamanho, giro e estilo do texto e do versículo sobre o story, vindos do editor. Só números dentro do
    cartão, cores #rrggbb e estilos conhecidos. Devolve JSON compacto, ou '' quando não há nada aproveitável
    (o story usa então o desenho padrão)."""
    try:
        data = json.loads(raw or "")
    except (TypeError, ValueError):
        return ""
    if not isinstance(data, dict):
        return ""

    def box(item, low, high, plain):
        if not isinstance(item, dict):
            return None
        try:
            x, y, size, turn = float(item.get("x", .5)), float(item.get("y", .5)), float(item.get("s", 1)), float(item.get("r", 0))
        except (TypeError, ValueError):
            return None
        if not all(v == v and abs(v) < 1000 for v in (x, y, size, turn)):            # recusa NaN e infinito
            return None
        out = {"x": round(min(max(x, .05), .95), 3), "y": round(min(max(y, .05), .95), 3), "s": round(min(max(size, low), high), 2)}
        turn = ((turn + 180) % 360) - 180
        if abs(turn) >= .5:
            out["r"] = round(turn, 1)
        color = clean_color(item.get("c"))
        if color:
            out["c"] = color
        if item.get("f") in FONTS and item.get("f") != plain:
            out["f"] = item["f"]
        if item.get("b") == 1:
            out["b"] = 1
        if item.get("i") == 1:
            out["i"] = 1
        if item.get("a") in ALIGNS and item.get("a") != "c":
            out["a"] = item["a"]
        return out
    out = {}
    text = box(data.get("t"), .4, 3.5, "moderna")
    if text:
        style = data["t"].get("k")
        text["k"] = style if style in TEXT_STYLES else "limpo"
        out["t"] = text
    verse = box(data.get("v"), .45, 2.2, "classica")
    if verse:
        style = data["v"].get("k")
        if style in VERSE_STYLES and style != "auto":
            verse["k"] = style
        out["v"] = verse
    if data.get("fit") == 1:                     # foto já recortada em 9:16 pelo editor: preenche o cartão
        out["fit"] = 1
    if data.get("vf") in ("cover", "contain"):   # vídeo: enche a tela ou aparece inteiro
        out["vf"] = data["vf"]
    if data.get("cb") == 1:                      # versículo sobre o fundo escolhido (e não sobre o pergaminho de sempre)
        out["cb"] = 1
    return json.dumps(out, separators=(",", ":")) if out else ""


def _style_of(box):
    """Atributo style do texto ou do versículo no visualizador (valores já limpos por clean_layout)."""
    if not box:
        return ""
    parts = [f"--x:{box['x']}", f"--y:{box['y']}", f"--s:{box['s']}"]
    if box.get("r"):
        parts.append(f"--r:{box['r']}deg")
    if box.get("c"):
        parts.append(f"--c:{box['c']}")
    return ";".join(parts)


def _classes_of(box):
    if not box:
        return ""
    out = []
    if box.get("f"):
        out.append("st-f-" + box["f"])
    if box.get("b"):
        out.append("st-b")
    if box.get("i"):
        out.append("st-i")
    if box.get("a"):
        out.append("st-a-" + box["a"])
    if box.get("c"):
        out.append("has-color")
    return " ".join(out)


# ───────── vídeo
def sniff_video(raw):
    """Tipo do vídeo pelos primeiros bytes (não pelo nome nem pelo que o navegador diz)."""
    if len(raw) > 12 and raw[4:8] == b"ftyp":
        return "video/quicktime" if raw[8:12] == b"qt  " else "video/mp4"
    if raw[:4] == b"\x1a\x45\xdf\xa3":
        return "video/webm"
    return None


def mp4_seconds(raw):
    """Duração de um MP4/MOV lida do cabeçalho mvhd, ou None se não achar."""
    at = raw.find(b"mvhd")
    if at < 4 or len(raw) < at + 32:
        return None
    version = raw[at + 4]
    try:
        if version == 1:
            scale = int.from_bytes(raw[at + 24:at + 28], "big")
            length = int.from_bytes(raw[at + 28:at + 36], "big")
        else:
            scale = int.from_bytes(raw[at + 16:at + 20], "big")
            length = int.from_bytes(raw[at + 20:at + 24], "big")
    except (IndexError, ValueError):
        return None
    return length / scale if scale else None


def save_video(db, user_id, upload):
    raw = upload.read(VIDEO_MAX_BYTES + 1)
    if len(raw) > VIDEO_MAX_BYTES:
        raise ValueError("O vídeo passa de 30 MB. Escolha um mais curto ou grave de novo.")
    mime = sniff_video(raw)
    if mime is None:
        raise ValueError("Envie vídeos em MP4, MOV ou WebM.")
    seconds = mp4_seconds(raw) if mime != "video/webm" else None
    if seconds is not None and seconds > VIDEO_MAX_SECONDS + 1:
        raise ValueError(f"O vídeo tem {int(seconds)} segundos. O máximo no story é {VIDEO_MAX_SECONDS}.")
    import secrets
    video_id = secrets.token_urlsafe(14)
    db.execute("INSERT INTO story_videos(id,user_id,mime,size,seconds,created) VALUES(?,?,?,?,?,?)",
               (video_id, user_id, mime, len(raw), seconds or 0, _now()))
    for n, at in enumerate(range(0, len(raw), VIDEO_CHUNK)):
        db.execute("INSERT INTO story_video_chunks(video_id,n,data) VALUES(?,?,?)", (video_id, n, raw[at:at + VIDEO_CHUNK]))
    return video_id


def _drop_videos(db, where, args):
    ids = [r[0] for r in db.execute(f"SELECT video_id FROM stories WHERE {where} AND video_id IS NOT NULL", args)]
    if ids:
        marks = ",".join("?" * len(ids))
        db.execute(f"DELETE FROM story_video_chunks WHERE video_id IN ({marks})", ids)
        db.execute(f"DELETE FROM story_videos WHERE id IN ({marks})", ids)


# ───────── menções
def _mention_people(db, story_id, author_id, body):
    """Grava e avisa quem foi mencionado com @ e pode ver o story (dentro da transação da publicação)."""
    import timeline
    handles = list(dict.fromkeys(timeline.MENTION_RE.findall(body or "")))[:MAX_MENTIONS]
    if not handles:
        return
    marks = ",".join("?" * len(handles))
    for r in db.execute(f"SELECT user_id, handle FROM user_profiles WHERE handle IN ({marks})", handles).fetchall():
        uid = r["user_id"]
        if uid == author_id:
            continue
        if not db.execute(f"SELECT 1 FROM stories s WHERE s.id=? AND {VISIBLE_SQL}", (story_id, *_visible_args(uid))).fetchone():
            continue
        db.execute("INSERT OR IGNORE INTO story_mentions(story_id,user_id,handle) VALUES(?,?,?)", (story_id, uid, r["handle"]))
        friends.notify(db, uid, "story_mencao", author_id, story_id)


def _parts(body, handles):
    """Texto do story em pedaços: (texto, None) ou (\"@nome\", nome) para virar link no visualizador."""
    import timeline
    out, at = [], 0
    for m in timeline.MENTION_RE.finditer(body or ""):
        if m.group(1) not in handles:
            continue
        if m.start() > at:
            out.append((body[at:m.start()], None))
        out.append((m.group(0), m.group(1)))
        at = m.end()
    if at < len(body or ""):
        out.append((body[at:], None))
    return out


def purge(db):
    """Apaga stories vencidos com foto e vídeo (chamado ao publicar, dentro de uma transação). Story denunciado e ainda
    sem decisão da equipe espera até 7 dias, para a análise ver o que foi denunciado."""
    old = [r[0] for r in db.execute("""SELECT id FROM stories s WHERE expires<=? AND NOT (expires>? AND EXISTS (
                                           SELECT 1 FROM community_reports r WHERE r.kind='story' AND r.target_id=s.id AND r.resolved=0))
                                       LIMIT 300""", (_now(), _now() - REVIEW_KEEP))]
    if not old:
        return
    marks = ",".join("?" * len(old))
    _drop_videos(db, f"id IN ({marks})", old)
    db.execute(f"""DELETE FROM media WHERE id IN (SELECT media_id FROM stories WHERE id IN ({marks}) AND media_id IS NOT NULL)
                   AND id NOT IN (SELECT media_id FROM post_media)""", old)
    db.execute(f"DELETE FROM stories WHERE id IN ({marks})", old)


# ───────── leitura
_PERSON = "COALESCE(NULLIF(pr.display_name,''), u.name) AS name, pr.handle, pr.avatar_version AS av"


def rail(db, user):
    """Faixa do feed: eu primeiro, depois amigos e seguidos com story no ar; quem tem story não visto vem antes."""
    if not user:
        return {"me": None, "people": []}
    me = user["id"]
    rows = db.execute(f"""SELECT s.user_id, {_PERSON}, count(*) AS n, max(s.id) AS last,
                             sum(CASE WHEN v.story_id IS NULL THEN 1 ELSE 0 END) AS unseen
                          FROM stories s JOIN users u ON u.id=s.user_id LEFT JOIN user_profiles pr ON pr.user_id=s.user_id
                          LEFT JOIN story_views v ON v.story_id=s.id AND v.user_id=?
                          WHERE {VISIBLE_SQL} AND (s.user_id=? OR s.user_id IN (SELECT f FROM friend_edges WHERE u=?)
                                                   OR s.user_id IN (SELECT target_id FROM follows WHERE follower_id=?))
                            AND NOT EXISTS (SELECT 1 FROM user_mutes m WHERE m.muter_id=? AND m.muted_id=s.user_id)
                          GROUP BY s.user_id ORDER BY (s.user_id=?) DESC, (unseen>0) DESC, last DESC LIMIT ?""",
                      (me, *_visible_args(me), me, me, me, me, me, RAIL_MAX)).fetchall()
    mine = next((dict(r) for r in rows if r["user_id"] == me), None)
    return {"me": mine, "people": [dict(r) for r in rows if r["user_id"] != me and r["handle"]]}


def active_count(db, owner_id, viewer):
    """Quantos stories de `owner_id` esta pessoa pode ver agora (anel na foto do perfil)."""
    me = viewer["id"] if viewer else 0
    return db.execute(f"SELECT count(*) FROM stories s WHERE s.user_id=? AND {VISIBLE_SQL}", (owner_id, *_visible_args(me))).fetchone()[0]


def _stories_of(db, owner_id, me):
    rows = db.execute(f"""SELECT s.*, EXISTS(SELECT 1 FROM story_views v WHERE v.story_id=s.id AND v.user_id=?) AS seen,
                             EXISTS(SELECT 1 FROM story_amens a WHERE a.story_id=s.id AND a.user_id=?) AS amened
                          FROM stories s WHERE s.user_id=? AND {VISIBLE_SQL} ORDER BY s.id""",
                      (me, me, owner_id, *_visible_args(me))).fetchall()
    out = [_dress(db, r) for r in rows]
    return out


def _dress(db, row):
    """Story pronto para o cartão: versículo, layout, classes e estilos do texto e do versículo, fundo, menções e vídeo."""
    item = dict(row)
    item["verse"] = _verse(row["verse_id"])
    item["left"] = max(0, row["expires"] - _now())
    try:
        layout = json.loads(row["layout"]) if row["layout"] else {}
    except ValueError:
        layout = {}
    item["layout"] = layout
    item["t_style"], item["t_class"] = _style_of(layout.get("t")), _classes_of(layout.get("t"))
    item["v_style"], item["v_class"] = _style_of(layout.get("v")), _classes_of(layout.get("v"))
    item["v_kind"] = (layout.get("v") or {}).get("k", "")
    # fundo: tema pronto (classe) ou cor sólida (variável); o versículo usa o pergaminho, salvo se o editor mandou outro fundo
    bg = row["bg"] or "oliva"
    item["bg_solid"] = bg if HEX_RE.match(bg) else ""
    item["bg_ink"] = ink_for(bg) if item["bg_solid"] else ""
    item["bg_class"] = ""
    if not row["media_id"] and (row["kind"] == "texto" or (row["kind"] == "versiculo" and layout.get("cb"))):
        item["bg_class"] = "st-bg-solid" if item["bg_solid"] else "st-bg-" + bg
    handles = {r[0] for r in db.execute("SELECT handle FROM story_mentions WHERE story_id=?", (row["id"],))}
    item["parts"] = _parts(row["body"], handles) if handles else [(row["body"], None)]
    item["video"] = None
    if row["video_id"]:
        video = db.execute("SELECT mime, seconds FROM story_videos WHERE id=?", (row["video_id"],)).fetchone()
        if video:
            item["video"] = {"mime": video["mime"], "seconds": video["seconds"], "fit": layout.get("vf", "cover")}
    return item


def _owner_extras(db, stories):
    """Para quem publicou: quem viu e quem disse Amém em cada story."""
    for s in stories:
        s["viewers"] = db.execute(f"""SELECT u.id, {_PERSON}, EXISTS(SELECT 1 FROM story_amens a WHERE a.story_id=v.story_id AND a.user_id=v.user_id) AS amen
                                      FROM story_views v JOIN users u ON u.id=v.user_id LEFT JOIN user_profiles pr ON pr.user_id=v.user_id
                                      WHERE v.story_id=? AND v.user_id!=? ORDER BY v.created DESC LIMIT 200""",
                                  (s["id"], s["user_id"])).fetchall()
        s["amens"] = sum(1 for v in s["viewers"] if v["amen"])


def _verse(verse_id):
    """Versículo pronto para o cartão: sem o título de salmo e sem aspas soltas."""
    return verse_quality.present(corpus.verse_by_id(verse_id)) if verse_id else None


def _mark_seen(db, story_id, me):
    with db:
        db.execute("INSERT OR IGNORE INTO story_views(story_id,user_id,created) VALUES(?,?,?)", (story_id, me, _now()))


def _visible_story(db, story_id, user):
    row = db.execute(f"SELECT s.* FROM stories s WHERE s.id=? AND {VISIBLE_SQL}", (story_id, *_visible_args(user["id"]))).fetchone()
    if row is None:
        abort(404)
    return row


# ───────── rotas
@bp.get("/comunidade/stories/<handle>")
@login_required
def story_view(handle):
    social.gate()
    db = get_db()
    user = current_user()
    owner = social._profile_by_handle(db, handle)
    if owner is None:
        abort(404)
    me = user["id"]
    stories = _stories_of(db, owner["user_id"], me)
    if not stories:
        flash("Os stories de " + owner["name"] + " já saíram do ar." if owner["user_id"] != me else "Você não tem stories no ar agora.")
        return redirect(url_for("social.feed"), code=303)
    asked = request.args.get("s", type=int)
    start = next((i for i, s in enumerate(stories) if s["id"] == asked), None)
    if start is None:
        start = next((i for i, s in enumerate(stories) if not s["seen"]), 0) if owner["user_id"] != me else 0
    mine = owner["user_id"] == me
    # vizinhos na faixa, na ordem de antes de marcar como visto (senão a pessoa atual pula para o fim e não há "próxima")
    people = rail(db, user)["people"]
    order = [p["handle"] for p in people]
    fresh = {p["handle"] for p in people if p["unseen"]}
    if mine:
        _owner_extras(db, stories)
    else:
        _mark_seen(db, stories[start]["id"], me)
    pos = order.index(owner["handle"]) if owner["handle"] in order else -1
    # Quem está vendo stories novos segue só para quem ainda tem story novo: a pessoa que acabou de ser vista vai para
    # o fim da faixa, e sem isso a sequência voltaria nela. Quem abriu alguém já visto segue pela faixa como está.
    after = order[pos + 1:] if pos >= 0 else []
    if owner["handle"] in fresh:
        after = [h for h in after if h in fresh]
    next_handle = after[0] if after else None
    prev_handle = order[pos - 1] if pos > 0 else None
    import chat
    return render_template("story_view.html", owner=owner, stories=stories, start=start, mine=mine,
                           next_url=url_for("social.story_view", handle=next_handle) if next_handle else None,
                           prev_url=url_for("social.story_view", handle=prev_handle) if prev_handle else None,
                           can_reply=(not mine) and chat.can_write(db, me, owner["user_id"]),
                           reasons=social.REPORT_REASONS, backgrounds=BACKGROUNDS, audiences=STORY_AUDIENCES)


@bp.get("/comunidade/stories/s/<int:story_id>")
@login_required
def story_open(story_id):
    """Link fixo de um story (avisos). Se já venceu, explica em vez de dar erro."""
    social.gate()
    db = get_db()
    row = db.execute(f"""SELECT pr.handle FROM stories s JOIN user_profiles pr ON pr.user_id=s.user_id WHERE s.id=? AND {VISIBLE_SQL}""",
                     (story_id, *_visible_args(current_user()["id"]))).fetchone()
    if row is None:
        flash("Esse story já saiu do ar. Stories ficam 24 horas.")
        return redirect(url_for("social.feed"), code=303)
    return redirect(url_for("social.story_view", handle=row["handle"], s=story_id))


@bp.get("/comunidade/stories/<int:story_id>/foto")
@login_required
def story_photo(story_id):
    """Foto do story com a mesma regra de quem vê (público, bloqueio, 24 horas). O dono do site vê para moderar."""
    social.gate()
    db = get_db()
    user = current_user()
    if social._is_owner(user):
        row = db.execute("SELECT * FROM stories WHERE id=?", (story_id,)).fetchone()
    else:
        row = db.execute(f"SELECT s.* FROM stories s WHERE s.id=? AND {VISIBLE_SQL}", (story_id, *_visible_args(user["id"]))).fetchone()
    if row is None or not row["media_id"]:
        abort(404)
    media = db.execute("SELECT mime, data FROM media WHERE id=?", (row["media_id"],)).fetchone()
    if media is None:
        abort(404)
    from flask import Response
    # sem "public": o app marca no-store, e a foto não fica em cache depois que o story vence
    return Response(bytes(media["data"]), mimetype=media["mime"], headers={"X-Content-Type-Options": "nosniff"})


@bp.get("/comunidade/stories/<int:story_id>/video")
@login_required
def story_video(story_id):
    """Vídeo do story, com a mesma regra da foto. Responde a Range (206), que o Safari exige para tocar vídeo, lendo do
    banco só os pedaços pedidos."""
    social.gate()
    db = get_db()
    user = current_user()
    if social._is_owner(user):
        row = db.execute("SELECT * FROM stories WHERE id=?", (story_id,)).fetchone()
    else:
        row = db.execute(f"SELECT s.* FROM stories s WHERE s.id=? AND {VISIBLE_SQL}", (story_id, *_visible_args(user["id"]))).fetchone()
    video = db.execute("SELECT * FROM story_videos WHERE id=?", (row["video_id"],)).fetchone() if row is not None and row["video_id"] else None
    if video is None:
        abort(404)
    from flask import Response
    size = video["size"]
    start, end = 0, size - 1
    ranged = re.match(r"^bytes=(\d*)-(\d*)$", request.headers.get("Range", "").strip())
    if ranged and (ranged.group(1) or ranged.group(2)):
        if ranged.group(1):
            start = int(ranged.group(1))
            end = int(ranged.group(2)) if ranged.group(2) else size - 1
        else:                                       # bytes=-500: os últimos 500
            start = max(0, size - int(ranged.group(2)))
        end = min(end, size - 1, start + 4 * VIDEO_CHUNK - 1)      # no máximo 2 MB por resposta
        if start >= size or start > end:
            return Response(status=416, headers={"Content-Range": f"bytes */{size}"})
    first, last = start // VIDEO_CHUNK, end // VIDEO_CHUNK
    pieces = db.execute("SELECT data FROM story_video_chunks WHERE video_id=? AND n BETWEEN ? AND ? ORDER BY n",
                        (video["id"], first, last)).fetchall()
    blob = b"".join(bytes(p["data"]) for p in pieces)
    body = blob[start - first * VIDEO_CHUNK:end - first * VIDEO_CHUNK + 1]
    headers = {"Accept-Ranges": "bytes", "X-Content-Type-Options": "nosniff", "Content-Length": str(len(body))}
    if ranged:
        headers["Content-Range"] = f"bytes {start}-{start + len(body) - 1}/{size}"
        return Response(body, status=206, mimetype=video["mime"], headers=headers)
    return Response(body, mimetype=video["mime"], headers=headers)


@bp.get("/comunidade/stories/<int:story_id>/moderar")
@login_required
def story_review(story_id):
    """Story denunciado como as pessoas viam (foto ou vídeo, texto, versículo), mesmo fora do ar. Só o dono do site."""
    social.gate()
    db = get_db()
    if not social._is_owner(current_user()):
        abort(404)
    row = db.execute("SELECT * FROM stories WHERE id=?", (story_id,)).fetchone()
    if row is None:
        abort(404)
    owner = db.execute("""SELECT pr.user_id, pr.handle, pr.avatar_version AS av, COALESCE(NULLIF(pr.display_name,''), u.name) AS name
                          FROM users u LEFT JOIN user_profiles pr ON pr.user_id=u.id WHERE u.id=?""", (row["user_id"],)).fetchone()
    item = _dress(db, row)
    item["seen"], item["amened"] = 1, 0
    reports = db.execute("""SELECT r.reason, r.note, r.created, r.resolved FROM community_reports r WHERE r.kind='story' AND r.target_id=?
                            ORDER BY r.id DESC""", (story_id,)).fetchall()
    return render_template("story_view.html", owner=owner, stories=[item], start=0, mine=False, review=True, reports=reports,
                           next_url=None, prev_url=None, can_reply=False, reasons=social.REPORT_REASONS,
                           backgrounds=BACKGROUNDS, audiences=STORY_AUDIENCES, close_url=url_for("community.admin"))


@bp.post("/comunidade/stories/<int:story_id>/visto")
@login_required
def story_seen(story_id):
    social.gate()
    db = get_db()
    user = current_user()
    story = _visible_story(db, story_id, user)
    if story["user_id"] != user["id"]:
        _mark_seen(db, story_id, user["id"])
    return jsonify(ok=True)


@bp.post("/comunidade/stories/<int:story_id>/amem")
@login_required
def story_amen(story_id):
    social.gate()
    db = get_db()
    user = current_user()
    story = _visible_story(db, story_id, user)
    me = user["id"]
    if story["user_id"] == me:
        abort(400)
    with db:
        if db.execute("DELETE FROM story_amens WHERE story_id=? AND user_id=?", (story_id, me)).rowcount:
            on = False
        else:
            db.execute("INSERT INTO story_amens(story_id,user_id,created) VALUES(?,?,?)", (story_id, me, _now()))
            db.execute("INSERT OR IGNORE INTO story_views(story_id,user_id,created) VALUES(?,?,?)", (story_id, me, _now()))
            on = True
            if not db.execute("SELECT 1 FROM notifications WHERE user_id=? AND kind='story_amem' AND actor_id=? AND ref=?",
                              (story["user_id"], me, story_id)).fetchone():
                friends.notify(db, story["user_id"], "story_amem", me, story_id)
    if request.headers.get("X-Requested-With") == "fetch":
        return jsonify(ok=True, on=on)
    handle = social.profile_for(db, db.execute("SELECT * FROM users WHERE id=?", (story["user_id"],)).fetchone())["handle"]
    return redirect(url_for("social.story_view", handle=handle, s=story_id), code=303)


@bp.post("/comunidade/stories/<int:story_id>/responder")
@login_required
def story_reply(story_id):
    """Resposta a um story chega como mensagem direta, com o trecho do story citado."""
    social.gate()
    db = get_db()
    user = current_user()
    story = _visible_story(db, story_id, user)
    owner = db.execute("SELECT handle FROM user_profiles WHERE user_id=?", (story["user_id"],)).fetchone()
    back = url_for("social.story_view", handle=owner["handle"], s=story_id)
    by_script = request.headers.get("X-Requested-With") == "fetch"

    def refuse(message, code=400):
        if by_script:
            return jsonify(ok=False, message=message), code
        flash(message)
        return redirect(back, code=303)
    import chat
    if story["user_id"] == user["id"] or not chat.can_write(db, user["id"], story["user_id"]):
        return refuse("Só amigos podem responder stories.", 403)
    text = social._text(request.form.get("body"), REPLY_MAX)
    if not text:
        return refuse("Escreva a resposta.")
    if db.execute("SELECT count(*) FROM dm_messages WHERE sender_id=? AND created>?", (user["id"], _now() - 86400)).fetchone()[0] >= chat.PER_DAY:
        return refuse("Você mandou muitas mensagens hoje. Tente de novo amanhã.", 429)
    if story["kind"] == "versiculo" and story["verse_id"]:
        verse = corpus.verse_by_id(story["verse_id"])
        quote = verse["reference"] if verse else "um versículo"
    elif story["kind"] == "foto":
        quote = (story["body"][:60] or "uma foto")
    else:
        quote = story["body"][:60]
    body = f"Respondeu ao seu story ({quote}):\n{text}"[:chat.BODY_MAX]
    with db:
        thread = chat.thread_with(db, user["id"], story["user_id"], create=True)
        now = _now()
        mid = db.execute("INSERT INTO dm_messages(thread_id,sender_id,body,kind,ref,card,created) VALUES(?,?,?,?,?,?,?)",
                         (thread["id"], user["id"], body, "texto", None, None, now)).lastrowid
        db.execute("UPDATE dm_threads SET updated=? WHERE id=?", (now, thread["id"]))
        db.execute("UPDATE dm_state SET last_read=? WHERE thread_id=? AND user_id=?", (mid, thread["id"], user["id"]))
    if by_script:
        return jsonify(ok=True, message="Resposta enviada por mensagem.")
    flash("Resposta enviada por mensagem.")
    return redirect(back, code=303)


@bp.post("/comunidade/stories/<int:story_id>/apagar")
@login_required
def story_delete(story_id):
    social.gate()
    db = get_db()
    user = current_user()
    row = db.execute("SELECT * FROM stories WHERE id=? AND user_id=?", (story_id, user["id"])).fetchone()
    if row is None and social._is_owner(user):
        row = db.execute("SELECT * FROM stories WHERE id=?", (story_id,)).fetchone()
    if row is None:
        abort(404)
    with db:
        if row["media_id"]:
            db.execute("DELETE FROM media WHERE id=? AND id NOT IN (SELECT media_id FROM post_media)", (row["media_id"],))
        _drop_videos(db, "id=?", (story_id,))
        db.execute("DELETE FROM stories WHERE id=?", (story_id,))
    flash("Story apagado.")
    left = db.execute("SELECT 1 FROM stories WHERE user_id=? AND expires>? AND hidden=0", (row["user_id"], _now())).fetchone()
    if left and row["user_id"] == user["id"]:
        return redirect(url_for("social.story_view", handle=social.profile_for(db, user)["handle"]), code=303)
    return redirect(url_for("social.feed"), code=303)


def _verse_card(verse):
    return {"id": verse["id"], "reference": verse["reference"], "text": verse["text"]}


@bp.get("/comunidade/stories/versiculos")
@login_required
def story_verses():
    """Busca de versículo do editor: aceita referência (João 3:16) ou palavras. Sem busca, devolve o versículo do dia."""
    social.gate()
    query = " ".join((request.args.get("q") or "").split())[:80]
    if len(query) < 3:
        import journey
        daily = journey.daily_verse()
        return jsonify(ok=True, verses=[_verse_card(daily)] if daily else [])
    found = [verse_quality.present(v) for v in corpus.search_passages(query, limit=6) if v.get("text")]
    return jsonify(ok=True, verses=[_verse_card(v) for v in found])


@bp.route("/comunidade/stories/novo", methods=["GET", "POST"])
@login_required
def story_new():
    """Editor em tela cheia. O envio aceita os mesmos campos com ou sem JavaScript; o editor manda a foto já recortada
    em 9:16 (ou o vídeo com a capa em `poster`) e `layout` com a posição, o tamanho e o estilo do texto e do versículo.
    Pedido feito por fetch recebe JSON."""
    social.gate()
    db = get_db()
    user = current_user()
    import journey
    daily = journey.daily_verse()
    asked_verse = request.values.get("versiculo", type=int)
    verse = _verse(asked_verse)
    values = {"kind": request.values.get("tipo") if request.values.get("tipo") in KINDS else ("versiculo" if verse else "foto"),
              "body": "", "caption": "", "bg": "oliva", "audience": friends.DEFAULT_AUDIENCE}
    error = ""
    by_script = request.headers.get("X-Requested-With") == "fetch"
    if request.method == "POST":
        if user["disabled"]:
            abort(403)
        kind = request.form.get("kind") if request.form.get("kind") in KINDS else "texto"
        audience = request.form.get("audience") if request.form.get("audience") in STORY_AUDIENCES else friends.DEFAULT_AUDIENCE
        bg = clean_bg(request.form.get("bg"))
        body = social._text(request.form.get("body"), BODY_MAX) if kind == "texto" else social._text(request.form.get("caption"), CAPTION_MAX)
        layout = clean_layout(request.form.get("layout"))
        values.update(kind=kind, audience=audience, bg=bg, body=body if kind == "texto" else "", caption=body if kind != "texto" else "")
        verse_id = None
        upload = request.files.get("foto")
        video_up = request.files.get("video")
        has_video = bool(video_up and video_up.filename) and kind != "texto"
        if has_video:                                   # a capa do vídeo chega como foto
            upload = request.files.get("poster")
        has_photo = bool(upload and upload.filename)
        if kind == "versiculo":
            verse_id = request.form.get("verse", type=int)
            verse = corpus.verse_by_id(verse_id) if verse_id else None
            if verse is None:
                verse = daily
            verse_id = verse["id"] if verse else None
        if kind == "foto" and not has_photo and not has_video:
            error = "Tire ou escolha uma foto."
        elif kind == "texto" and not body:
            error = "Escreva a frase do story."
        elif kind == "versiculo" and not verse_id:
            error = "Escolha um versículo."
        elif db.execute("SELECT count(*) FROM stories WHERE user_id=? AND created>?", (user["id"], _now() - 86400)).fetchone()[0] >= PER_DAY:
            error = f"Você já publicou {PER_DAY} stories hoje. Tente de novo amanhã."
        story_id = None
        if not error:
            try:
                with db:
                    media_id = video_id = None
                    if has_video:
                        video_id = save_video(db, user["id"], video_up)
                    if has_photo and kind != "texto":           # foto (ou capa do vídeo), ou versículo sobre uma foto
                        saved = social.save_photos(db, user["id"], [upload], edge=1920)
                        if not saved:
                            raise ValueError("Não foi possível ler essa foto. Tente outra.")
                        media_id = saved[0]
                    now = _now()
                    story_id = db.execute("""INSERT INTO stories(user_id,kind,media_id,body,bg,verse_id,audience,created,expires,layout,video_id)
                                             VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
                                          (user["id"], kind, media_id, body, bg, verse_id, audience, now, now + LIFETIME, layout, video_id)).lastrowid
                    _mention_people(db, story_id, user["id"], body)
                    purge(db)
            except ValueError as problem:
                error = str(problem)
        if not error:
            handle = social.profile_for(db, user)["handle"]
            flash("Story publicado. Fica no ar por 24 horas.")
            target = url_for("social.story_view", handle=handle, s=story_id)
            return jsonify(ok=True, url=target) if by_script else redirect(target, code=303)
        if by_script:
            return jsonify(ok=False, message=error), 400
    response = make_response(render_template(
        "story_new.html", values=values, error=error, verse=verse or daily, daily=daily, backgrounds=BACKGROUNDS,
        audiences=STORY_AUDIENCES, body_max=BODY_MAX, caption_max=CAPTION_MAX, me=social.profile_for(db, user),
        fonts=FONTS, colors=COLORS, solids=SOLIDS, video_max_mb=VIDEO_MAX_BYTES // (1024 * 1024), video_max_s=VIDEO_MAX_SECONDS))
    # o editor abre a câmera do aparelho; o resto do site segue com a câmera desligada
    response.headers["Permissions-Policy"] = "camera=(self), geolocation=(), microphone=(), payment=(), usb=()"
    return response
