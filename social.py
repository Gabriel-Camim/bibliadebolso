"""Rede social cristã: perfis, publicações (texto, versículo, fotos, vídeo por link), Amém, comentários, seguir, pedidos de oração,
comunidades (grupos em que todos publicam) e páginas (igrejas/ministérios em que só a equipe publica).

Ligada e desligada pela mesma chave de events/community. Fotos são reduzidas e re-codificadas no servidor (sem EXIF) e ficam no
banco nesta fase (`media`); em produção com muito uso, o certo é um armazenamento de objetos (R2/S3) – a rota /m/<id> não muda.
"""
import io
import re
import secrets
import time
import unicodedata

from flask import Blueprint, abort, flash, jsonify, redirect, render_template, request, url_for

import corpus
from accounts import _is_owner, current_user, login_required
from community import REPORT_REASONS, gate, report
from core import get_db, query_many
import panel
import friends
import group_setup
import social_mail

bp = Blueprint("social", __name__)

PAGE = 15
MAX_PHOTOS = 6
MAX_PHOTO_BYTES = 15 * 1024 * 1024
MAX_PIXELS = 50_000_000          # 50 megapixels: fotos de celular de 48 Mpx passam; decodificar mais que isso custa memória demais
MAX_PIXELS_OTHER = 20_000_000    # PNG, WebP e GIF são decodificados no tamanho cheio (até 80 MB); o JPEG sai já reduzido
# Capa e ícone de comunidades e páginas (também mostrados no formulário)
COVER_HINT = {"max_mb": 15, "rec": "1920 × 720", "min": "960 × 360", "ratio": "8:3"}
ICON_HINT = {"max_mb": 15, "rec": "800 × 800", "min": "200 × 200", "ratio": "1:1"}
UPLOAD_LIMIT = 48 * 1024 * 1024
# Rotas que recebem fotos. Fora delas vale o teto de 1 MiB do site; sem esta lista o servidor recusava a capa
# de uma comunidade com 1 MB e, atrás do proxy, o navegador ficava reenviando o formulário (o "loop" ao criar página).
UPLOAD_ENDPOINTS = {"social.publish", "social.edit_profile", "social.new_group", "social.edit_group", "social.new_album", "social.album_add", "social.story_new"}
POSTS_PER_DAY, COMMENTS_PER_DAY, GROUPS_PER_DAY = 30, 80, 3
HANDLE_RE = re.compile(r"^[a-z0-9_]{3,24}$")
PRIVACY = {"publica": "Pública: qualquer pessoa vê as publicações",
           "fechada": "Fechada: todos veem que o grupo existe, só membros leem; você aprova quem entra",
           "secreta": "Secreta: só quem recebe o convite encontra o grupo"}


def init_social(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS groups (
            id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT NOT NULL CHECK(kind IN ('comunidade','pagina')), slug TEXT NOT NULL UNIQUE COLLATE NOCASE,
            name TEXT NOT NULL, about TEXT NOT NULL DEFAULT '', owner_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            created INTEGER NOT NULL, hidden INTEGER NOT NULL DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS group_members (
            group_id INTEGER NOT NULL REFERENCES groups(id) ON DELETE CASCADE, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            role TEXT NOT NULL DEFAULT 'membro', created INTEGER NOT NULL, PRIMARY KEY(group_id, user_id)
        );
        CREATE TABLE IF NOT EXISTS follows (
            follower_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, target_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            created INTEGER NOT NULL, PRIMARY KEY(follower_id, target_id)
        );
        CREATE TABLE IF NOT EXISTS media (
            id TEXT PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, mime TEXT NOT NULL, w INTEGER, h INTEGER,
            data BLOB NOT NULL, thumb BLOB NOT NULL, created INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS posts (
            id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            group_id INTEGER REFERENCES groups(id) ON DELETE CASCADE, as_page INTEGER NOT NULL DEFAULT 0,
            kind TEXT NOT NULL DEFAULT 'post', body TEXT NOT NULL DEFAULT '', verse_id INTEGER, video TEXT NOT NULL DEFAULT '',
            created INTEGER NOT NULL, hidden INTEGER NOT NULL DEFAULT 0
        );
        CREATE INDEX IF NOT EXISTS posts_recent ON posts(hidden, id DESC);
        CREATE INDEX IF NOT EXISTS posts_group ON posts(group_id, id DESC);
        CREATE INDEX IF NOT EXISTS posts_user ON posts(user_id, id DESC);
        CREATE TABLE IF NOT EXISTS post_media (
            post_id INTEGER NOT NULL REFERENCES posts(id) ON DELETE CASCADE, media_id TEXT NOT NULL REFERENCES media(id) ON DELETE CASCADE,
            pos INTEGER NOT NULL, PRIMARY KEY(post_id, media_id)
        );
        CREATE TABLE IF NOT EXISTS post_likes (
            post_id INTEGER NOT NULL REFERENCES posts(id) ON DELETE CASCADE, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            created INTEGER NOT NULL, PRIMARY KEY(post_id, user_id)
        );
        CREATE TABLE IF NOT EXISTS post_comments (
            id INTEGER PRIMARY KEY AUTOINCREMENT, post_id INTEGER NOT NULL REFERENCES posts(id) ON DELETE CASCADE,
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, body TEXT NOT NULL, created INTEGER NOT NULL, hidden INTEGER NOT NULL DEFAULT 0
        );
        CREATE INDEX IF NOT EXISTS post_comments_post ON post_comments(post_id, id);
    """)
    have = {r["name"] for r in db.execute("PRAGMA table_info(posts)")}
    if "audience" not in have:     # publicações antigas continuam públicas; as novas nascem para amigos
        db.execute("ALTER TABLE posts ADD COLUMN audience TEXT NOT NULL DEFAULT 'publico'")
    # Privacidade dos grupos: publica (todos leem), fechada (todos veem que existe, só membros leem; entrada com aprovação),
    # secreta (só quem tem o convite sabe que existe). Páginas são sempre públicas.
    have = {r["name"] for r in db.execute("PRAGMA table_info(groups)")}
    if "privacy" not in have:
        db.execute("ALTER TABLE groups ADD COLUMN privacy TEXT NOT NULL DEFAULT 'publica'")
    if "invite_code" not in have:
        db.execute("ALTER TABLE groups ADD COLUMN invite_code TEXT NOT NULL DEFAULT ''")
    db.executescript("""
        CREATE TABLE IF NOT EXISTS group_requests (
            group_id INTEGER NOT NULL REFERENCES groups(id) ON DELETE CASCADE, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            created INTEGER NOT NULL, PRIMARY KEY(group_id, user_id)
        );
    """)
    db.executescript("""
        CREATE TABLE IF NOT EXISTS post_pins (
            post_id INTEGER NOT NULL REFERENCES posts(id) ON DELETE CASCADE, scope TEXT NOT NULL CHECK(scope IN ('grupo','perfil','feed')),
            by_user INTEGER REFERENCES users(id) ON DELETE SET NULL, created INTEGER NOT NULL, PRIMARY KEY(post_id, scope)
        );
        CREATE TABLE IF NOT EXISTS post_saves (
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, post_id INTEGER NOT NULL REFERENCES posts(id) ON DELETE CASCADE,
            created INTEGER NOT NULL, PRIMARY KEY(user_id, post_id)
        );
    """)
    group_setup.init(db)
    import courses
    courses.init(db)
    import churches
    churches.init(db)
    import staff
    staff.init(db)
    import lives
    lives.init(db)
    import fundraising
    fundraising.init(db)
    import gallery
    gallery.init(db)
    import prayer_social
    prayer_social.init(db)
    import chat
    chat.init(db)
    import notebook
    notebook.init_social(db)
    import share
    share.init(db)
    moderation.init(db)
    hoje_social.init(db)
    timeline.init(db)
    stories.init(db)


MAX_PINS = 5          # fixados por grupo, perfil ou feed geral
PERIODS = {"tudo": ("Qualquer data", 0), "hoje": ("Hoje", 86400), "semana": ("Esta semana", 7 * 86400),
           "mes": ("Este mês", 30 * 86400), "ano": ("Este ano", 365 * 86400)}
ORDERS = {"recentes": "Mais recentes", "relevantes": "Mais relevantes"}


def _listing():
    """Ordem e período escolhidos na barra de filtros (?ordem=relevantes&periodo=semana). Relevantes usa página numerada."""
    order = request.args.get("ordem") if request.args.get("ordem") in ORDERS else "recentes"
    period = request.args.get("periodo") if request.args.get("periodo") in PERIODS else ("semana" if order == "relevantes" else "tudo")
    page = max(1, min(request.args.get("pg", 1, type=int) or 1, 50))
    return {"order": order, "period": period, "page": page, "orders": ORDERS, "periods": PERIODS}


def _now():
    return int(time.time())


def _text(value, limit):
    value = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", (value or "").replace("\r\n", "\n"))
    return re.sub(r"\n{3,}", "\n\n", value).strip()[:limit]


def _slug(text):
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "-", text).strip("-")[:40]


def _handle_base(name):
    return re.sub(r"[^a-z0-9_]+", "", _slug(name).replace("-", "_"))[:18] or "irmao"


def profile_for(db, user):
    """Perfil único da conta (user_profiles, o mesmo de /conta/perfil). Na primeira vez na comunidade ganha um @ automático;
    a pessoa troca o @, o nome e a bio depois. A visibilidade (privado/membros/público) continua a escolhida na conta."""
    row = panel.profile_of(db, user["id"])
    if not row["handle"]:
        base = _handle_base(user["name"])
        for attempt in range(8):
            handle = (base if attempt == 0 and len(base) >= 3 and base not in panel.RESERVED else f"{base}{secrets.randbelow(9000) + 1000}")[:24]
            try:
                with db:
                    db.execute("UPDATE user_profiles SET handle=?, display_name=CASE WHEN display_name='' THEN ? ELSE display_name END, updated_at=? "
                               "WHERE user_id=? AND handle IS NULL", (handle, (user["name"] or handle)[:60], _now(), user["id"]))
                break
            except Exception:
                continue
        row = panel.profile_of(db, user["id"])
    out = dict(row)
    out["name"] = row["display_name"] or user["name"] or row["handle"]
    return out


def _throttle(table, user_id, column, limit, window=86400):
    row = get_db().execute(f"SELECT count(*) AS n FROM {table} WHERE {column}=? AND created>?", (user_id, _now() - window)).fetchone()
    return row["n"] >= limit


# ───────── fotos
def _process_image(raw, edge=1600):
    """Valida, corrige a orientação, remove EXIF e devolve (grande, miniatura, largura, altura) em WebP; ou None.
    Imagens acima do limite levantam ValueError (lê só o cabeçalho antes de decodificar).

    Memória: o servidor tem 512 MB. Uma foto de celular de 48 Mpx aberta inteira ocupa 144 MB, e a versão antiga ainda
    fazia mais duas cópias do tamanho original (girar e reduzir): uma foto sozinha passava de 400 MB e derrubava o site.
    Agora o JPEG é decodificado já reduzido (o próprio decodificador entrega 1/2, 1/4 ou 1/8 do tamanho, nunca menor
    que o pedido), a redução é feita no lugar e o giro acontece na imagem pequena. Outros formatos não sabem decodificar
    reduzido, então têm um limite de pixels menor."""
    from PIL import Image, ImageOps
    Image.MAX_IMAGE_PIXELS = MAX_PIXELS * 2
    try:
        image = Image.open(io.BytesIO(raw))
        if image.format not in ("JPEG", "PNG", "WEBP", "GIF", "MPO"):
            return None
        jpeg = image.format in ("JPEG", "MPO")
        limit = MAX_PIXELS if jpeg else MAX_PIXELS_OTHER
        if image.width * image.height > limit:
            raise ValueError(f"Essa imagem tem {image.width} × {image.height} pixels. "
                             f"O máximo é {limit // 1_000_000} megapixels{'' if jpeg else ' (em JPG vão até 50)'}.")
        longest = max(image.size)
        if jpeg and longest > edge:
            # Pede ao decodificador o tamanho final da foto (nunca menos): 48 Mpx viram 2000 × 1500 já na leitura.
            image.draft("RGB", (max(1, image.width * edge // longest), max(1, image.height * edge // longest)))
        image.load()
    except ValueError:
        raise
    except Exception:
        return None
    if image.mode not in ("RGB", "RGBA"):
        image = image.convert("RGBA" if "transparency" in image.info else "RGB")
    image.thumbnail((edge, edge))
    ImageOps.exif_transpose(image, in_place=True)

    def encode(img, quality):
        out = io.BytesIO()
        img.save(out, "WEBP", quality=quality, method=4)
        return out.getvalue()
    big = encode(image, 82)
    small = image.copy()
    small.thumbnail((480, 480))
    return big, encode(small, 74), image.width, image.height


def save_photos(db, user_id, files, edge=1600):
    ids = []
    for f in files[:MAX_PHOTOS]:
        raw = f.read(MAX_PHOTO_BYTES + 1)
        if not raw:
            continue
        if len(raw) > MAX_PHOTO_BYTES:
            raise ValueError("Uma das fotos passa de 15 MB. Escolha uma menor.")
        done = _process_image(raw, edge)
        if done is None:
            raise ValueError("Envie fotos em JPG, PNG, WebP ou GIF.")
        big, small, w, h = done
        media_id = secrets.token_urlsafe(14)
        db.execute("INSERT INTO media(id,user_id,mime,w,h,data,thumb,created) VALUES(?,?,?,?,?,?,?,?)", (media_id, user_id, "image/webp", w, h, big, small, _now()))
        ids.append(media_id)
    return ids


@bp.get("/m/<media_id>/mini")
def media_mini(media_id):
    return media(media_id, mini=True)


@bp.get("/m/<media_id>")
def media(media_id, mini=False):
    gate()
    # Só a coluna que vai ser entregue: a miniatura (~60 KB) vinha do banco remoto junto com a foto grande (~800 KB),
    # e uma grade de 30 miniaturas puxava 24 MB do Turso em vez de 2 MB.
    column = "thumb" if mini else "data"
    row = get_db().execute(f"SELECT mime, {column} AS body FROM media WHERE id=?", (media_id,)).fetchone()
    if row is None:
        abort(404)
    from flask import Response
    body = row["body"]
    return Response(bytes(body), mimetype=row["mime"], headers={"Cache-Control": "public, max-age=31536000, immutable", "X-Content-Type-Options": "nosniff"})


@bp.get("/comunidade/foto/<int:user_id>")
def photo(user_id):
    """Foto de perfil na comunidade: segue a visibilidade do perfil da conta (público, membros ou privado),
    e amigos sempre veem o rosto um do outro. Bloqueio esconde. A foto é a mesma da conta (/conta/perfil)."""
    gate()
    import base64
    from flask import Response
    db = get_db()
    viewer = current_user()
    row = db.execute("""SELECT a.mime, a.data_b64, pr.visibility, pr.user_id FROM user_avatars a JOIN user_profiles pr ON pr.user_id=a.user_id
                        JOIN users u ON u.id=a.user_id AND u.disabled=0 WHERE a.user_id=? AND pr.handle IS NOT NULL""", (user_id,)).fetchone()
    if row is None or (viewer and friends.blocked_between(db, viewer["id"], user_id)):
        abort(404)
    if not panel._can_view(row, viewer) and not (viewer and friends.is_friend(db, viewer["id"], user_id)):
        abort(404)
    return Response(base64.b64decode(row["data_b64"]), mimetype=row["mime"],
                    headers={"Cache-Control": "private, max-age=86400", "X-Content-Type-Options": "nosniff", "Content-Security-Policy": "default-src 'none'; sandbox"})


def save_avatar(db, user_id, upload):
    """Troca a foto da conta a partir da comunidade (mesma regra de /conta/foto)."""
    import base64
    mime, data = panel._process_image(upload.read(panel.AVATAR_MAX_UPLOAD + 1))
    panel.profile_of(db, user_id)
    with db:
        db.execute("""INSERT INTO user_avatars(user_id,mime,data_b64,updated_at) VALUES(?,?,?,?)
                      ON CONFLICT(user_id) DO UPDATE SET mime=excluded.mime,data_b64=excluded.data_b64,updated_at=excluded.updated_at""",
                   (user_id, mime, base64.b64encode(data).decode(), _now()))
        db.execute("UPDATE user_profiles SET avatar_version=MAX(avatar_version+1, ?), updated_at=? WHERE user_id=?", (_now(), _now(), user_id))


# ───────── vídeo por link
def video_embed(ref):
    """('youtube'|'vimeo'|'file', url) ou None, a partir da referência guardada."""
    if ref.startswith("video:yt:"):
        return "youtube", "https://www.youtube-nocookie.com/embed/" + ref[9:]
    if ref.startswith("video:vi:"):
        return "vimeo", "https://player.vimeo.com/video/" + ref[9:]
    if ref.startswith("video:url:"):
        return "file", ref[10:]
    return None


# ───────── leitura de publicações
def _posts(db, user, where="", params=(), before=None, limit=PAGE, listing=None, pinned_scope=None, quotes=True):
    """Publicações visíveis para `user`. `listing` (de _listing) escolhe ordem e período: em 'recentes' a página seguinte
    vem por ?antes=<id>; em 'relevantes' (curtidas/orações + 2× comentários, desempate pelo mais novo) por ?pg=N.
    Devolve (posts, próxima) onde próxima é o id para ?antes= ou o número da próxima página."""
    sql = """SELECT p.*, COALESCE(NULLIF(pr.display_name,''), u.name) AS user_name, pr.handle AS handle, pr.avatar_version AS av, (u.auth_provider='sistema') AS official, g.name AS group_name, g.slug AS group_slug, g.kind AS group_kind,
             (SELECT count(*) FROM post_likes l WHERE l.post_id=p.id) AS likes,
             (SELECT count(*) FROM post_comments c WHERE c.post_id=p.id AND c.hidden=0) AS comments,
             (SELECT count(*) FROM post_likes l WHERE l.post_id=p.id AND l.user_id=?) AS liked,
             (SELECT count(*) FROM post_saves s WHERE s.post_id=p.id AND s.user_id=?) AS saved
             FROM posts p JOIN users u ON u.id=p.user_id LEFT JOIN user_profiles pr ON pr.user_id=p.user_id LEFT JOIN groups g ON g.id=p.group_id
             WHERE p.hidden=0 AND (p.group_id IS NULL OR g.hidden=0) AND """ + friends.VISIBLE_SQL
    viewer = user["id"] if user else 0
    args = [viewer, viewer, *friends.visible_args(user)]
    if where:
        sql += " AND (" + where + ")"
        args += list(params)
    listing = listing or {"order": "recentes", "period": "tudo", "page": 1}
    window = PERIODS.get(listing["period"], PERIODS["tudo"])[1]
    if window:
        sql += " AND p.created>?"
        args.append(_now() - window)
    if pinned_scope:
        sql += " AND p.id IN (SELECT post_id FROM post_pins WHERE scope=?)"
        args.append(pinned_scope)
    top = listing["order"] == "relevantes"
    if before and not top:
        sql += " AND p.id<?"
        args.append(before)
    if top:
        sql += " ORDER BY (likes + 2 * comments) DESC, p.id DESC LIMIT ? OFFSET ?"
        args += [limit + 1, (listing["page"] - 1) * limit]
    else:
        sql += " ORDER BY p.id DESC LIMIT ?"
        args.append(limit + 1)
    rows = [dict(r) for r in db.execute(sql, args).fetchall()]
    more = len(rows) > limit
    shown = timeline.decorate(db, user, _mark_pins(db, user, _decorate(db, rows[:limit])), quotes)
    if not more:
        return shown, None
    return shown, (listing["page"] + 1 if top else rows[limit - 1]["id"])


def _mark_pins(db, user, rows):
    """pins: lugares onde o post está fixado; pin_here: onde quem vê pode fixar (para o menu ⋯)."""
    if not rows:
        return rows
    ids = [r["id"] for r in rows]
    pins = {}
    for r in db.execute(f"SELECT post_id, scope FROM post_pins WHERE post_id IN ({','.join('?' * len(ids))})", ids):
        pins.setdefault(r["post_id"], set()).add(r["scope"])
    staff_of = set()
    if user:
        staff_of = staff.groups_with(db, user, "publicar")        # fixar no grupo: quem publica em nome dele
    owner = bool(user and _is_owner(user))
    for r in rows:
        r["pins"] = pins.get(r["id"], set())
        here = None
        if user:
            if r["group_id"]:
                here = "grupo" if r["group_id"] in staff_of else None
            elif r["user_id"] == user["id"] and not r["as_page"]:
                here = "perfil"
        r["pin_here"] = here
        r["pin_feed"] = owner and not r["group_id"] or (owner and r.get("group_kind") == "pagina")
    return rows


def _pinned(db, user, scope, where, params):
    """Fixados de um lugar (grupo, perfil ou feed geral), do mais recente fixado para o mais antigo."""
    rows, _ = _posts(db, user, where + " AND p.id IN (SELECT post_id FROM post_pins WHERE scope=?)", (*params, scope), limit=MAX_PINS)
    order = {r["post_id"]: r["created"] for r in db.execute("SELECT post_id, created FROM post_pins WHERE scope=?", (scope,))}
    for r in rows:
        r["pinned"] = True
    return sorted(rows, key=lambda r: -order.get(r["id"], 0))


def _decorate(db, rows):
    if not rows:
        return rows
    ids = [r["id"] for r in rows]
    marks = ",".join("?" * len(ids))
    prayer_ids = [r["id"] for r in rows if r["kind"] == "oracao"]
    pm = ",".join("?" * len(prayer_ids))
    # As três leituras viajam juntas ao banco remoto (uma ida em vez de três).
    reads = [(f"SELECT post_id, media_id, m.w, m.h FROM post_media pm JOIN media m ON m.id=pm.media_id WHERE post_id IN ({marks}) ORDER BY pos", ids),
             (f"""SELECT c.post_id, c.id, c.body, c.user_id, u.name FROM post_comments c JOIN users u ON u.id=c.user_id
                  WHERE c.hidden=0 AND c.id IN (SELECT id FROM post_comments c2 WHERE c2.post_id=c.post_id AND c2.hidden=0 ORDER BY id DESC LIMIT 2)
                  AND c.post_id IN ({marks}) ORDER BY c.id""", ids)]
    if prayer_ids:
        reads.append((f"""SELECT l.post_id, l.user_id, COALESCE(NULLIF(pr.display_name,''), u.name) AS name, pr.avatar_version AS av, pr.handle
                          FROM post_likes l JOIN users u ON u.id=l.user_id LEFT JOIN user_profiles pr ON pr.user_id=l.user_id
                          WHERE l.post_id IN ({pm}) ORDER BY l.created DESC""", prayer_ids))
    got = query_many(db, reads)
    photos = {}
    for r in got[0]:
        photos.setdefault(r["post_id"], []).append({"id": r["media_id"], "w": r["w"], "h": r["h"]})
    recent = {}
    for r in got[1]:
        recent.setdefault(r["post_id"], []).append(dict(r))
    prayed = {}
    if prayer_ids:
        for r in got[2]:
            if len(prayed.setdefault(r["post_id"], [])) < 6:
                prayed[r["post_id"]].append(dict(r))
    course_cards = courses.course_cards(db, {r["course_id"] for r in rows if r.get("course_id")})
    live_cards = lives.cards(db, {r["live_id"] for r in rows if r.get("live_id")})
    campaign_cards = fundraising.cards(db, {r["campaign_id"] for r in rows if r.get("campaign_id")})
    for r in rows:
        r["prayed"] = prayed.get(r["id"], [])
        r["photos"] = photos.get(r["id"], [])
        r["recent"] = recent.get(r["id"], [])
        r["embed"] = video_embed(r["video"]) if r["video"] else None
        r["verse"] = corpus.verse_by_id(r["verse_id"]) if r["verse_id"] else None
        r["author"] = r["group_name"] if r["as_page"] and r["group_name"] else r["user_name"]
        r["course"] = course_cards.get(r.get("course_id"))
        r["live"] = live_cards.get(r.get("live_id"))
        r["campaign"] = campaign_cards.get(r.get("campaign_id"))
        r["notebook"] = notebook.page_card(db, r["notebook_page"]) if r.get("notebook_page") else None
    import achievements
    achievements.decorate_posts(db, rows)
    return rows


def _my_groups(db, user):
    if not user:
        return []
    return db.execute("""SELECT g.id, g.name, g.slug, g.kind, m.role FROM group_members m JOIN groups g ON g.id=m.group_id
                         WHERE m.user_id=? AND g.hidden=0 ORDER BY g.name""", (user["id"],)).fetchall()


def _can_post(group, member, mode="todos", church_member=False, publisher=None):
    """Página: só a equipe, exceto na página de igreja, onde os membros confirmados também publicam (se a igreja não
    escolheu 'só a equipe'). Comunidade: membros, a menos que o grupo tenha escolhido 'só a equipe publica'.
    publisher: a pessoa tem a permissão 'publicar' (staff.can); sem ele vale o dono e o 'mod' antigo."""
    if group is None:
        return True
    team = bool(member and member["role"] in ("dono", "mod")) if publisher is None else bool(publisher)
    if mode == "equipe":
        return team
    if group["kind"] == "pagina":
        return team or church_member
    return member is not None


def _publisher(db, group, user):
    """Publica em nome do grupo (permissão 'publicar')."""
    return bool(group is not None and staff.can(db, group["id"], user, "publicar"))


def _church_member(db, group, user):
    """Membro confirmado (status ativo) da igreja desta página."""
    if not user or group is None or group["kind"] != "pagina":
        return False
    return bool(db.execute("SELECT 1 FROM church_members WHERE group_id=? AND user_id=? AND status='ativo'",
                           (group["id"], user["id"])).fetchone())


def _member(db, group_id, user):
    return db.execute("SELECT role, created, notify, last_seen FROM group_members WHERE group_id=? AND user_id=?", (group_id, user["id"])).fetchone() if user else None


def _is_moderator(db, post, user):
    if not user:
        return False
    if user["id"] == post["user_id"] or _is_owner(user):
        return True
    return bool(post["group_id"] and staff.can(db, post["group_id"], user, "moderar"))


def _compose_context(db, user):
    mine = staff.groups_with(db, user, "publicar")
    return {"groups": [g for g in _my_groups(db, user) if g["kind"] == "comunidade" or g["id"] in mine]}


@bp.get("/comunidade")
def feed():
    gate()
    db = get_db()
    user = current_user()
    asked = request.args.get("aba")
    tab = ("amigos" if asked in ("amigos", "seguindo") else asked if asked in ("salvos", "oracao", "mencoes") else "todos") if user else "todos"
    before = request.args.get("antes", type=int)
    listing = _listing()
    where, params = "", ()
    if tab == "amigos":
        where = """p.user_id=? OR p.user_id IN (SELECT f FROM friend_edges WHERE u=?) OR p.user_id IN (SELECT target_id FROM follows WHERE follower_id=?)
                   OR p.group_id IN (SELECT group_id FROM group_members WHERE user_id=?)
                   OR p.id IN (SELECT post_id FROM post_reposts WHERE user_id=? OR user_id IN (SELECT f FROM friend_edges WHERE u=?))"""
        params = (user["id"],) * 6
    elif tab == "oracao":
        where, params = "p.kind='oracao' AND p.answered_at IS NULL", ()
    elif tab == "mencoes":
        where, params = "p.id IN (SELECT post_id FROM post_mentions WHERE user_id=?)", (user["id"],)
    elif tab == "salvos":
        where, params = "p.id IN (SELECT post_id FROM post_saves WHERE user_id=?)", (user["id"],)
    pinned = []
    if tab == "todos" and not before and listing["order"] == "recentes" and listing["period"] == "tudo" and listing["page"] == 1:
        pinned = _pinned(db, user, "feed", "1=1", ())
    if pinned:
        where, params = "p.id NOT IN (SELECT post_id FROM post_pins WHERE scope='feed')", ()
    if user and tab not in ("salvos", "mencoes"):         # silenciados somem do feed (continuam no perfil e nos grupos)
        where, params = (f"({where}) AND " if where else "") + moderation.MUTE_SQL, (*params, user["id"])
    posts, more = _posts(db, user, where, params, before, listing=listing)
    verse = quote = None
    if request.args.get("versiculo", type=int):
        verse = corpus.verse_by_id(request.args.get("versiculo", type=int))
    if user and request.args.get("citar", type=int):
        found, _ = _posts(db, user, "p.id=?", (request.args.get("citar", type=int),), quotes=False)
        quote = found[0] if found else None
    ctx = _compose_context(db, user) if user else {"groups": []}
    people = friends.suggestions(db, user["id"], limit=3) if user else []
    prayers = timeline.open_prayers(db, user) if user and tab in ("todos", "amigos") and not before else None
    story_rail = stories.rail(db, user) if user and tab in ("todos", "amigos") and not before and listing["page"] == 1 else None
    course_resume = courses.resume(db, user) if user and tab == "todos" and not before and listing["page"] == 1 else None
    return render_template("social_feed.html", posts=posts, pinned=pinned, more=more, tab=tab, listing=listing, verse=verse, quote=quote, reasons=REPORT_REASONS,
                           section="feed", video_embed=video_embed, people=people, prayers=prayers, story_rail=story_rail,
                           course_resume=course_resume, **ctx)


@bp.post("/comunidade/publicar")
@login_required
def publish():
    gate()
    db = get_db()
    user = current_user()
    if user["disabled"]:
        abort(403)
    back = request.form.get("voltar") or url_for("social.feed")
    if not back.startswith("/") or back.startswith(("//", "/\\")):
        back = url_for("social.feed")
    by_script = request.headers.get("X-Requested-With") == "fetch"     # envio com fotos (social.js): responde em JSON

    def refuse(message):
        """Erro: no envio por script o texto digitado fica na tela e o aviso aparece ao lado do botão."""
        if by_script:
            return jsonify(ok=False, message=message), 400
        flash(message)
        return redirect(back, code=303)
    body = _text(request.form.get("body"), 2000)
    kind = request.form.get("kind") if request.form.get("kind") in ("oracao", "testemunho") else "post"
    audience = request.form.get("audience") if request.form.get("audience") in friends.AUDIENCES else friends.DEFAULT_AUDIENCE
    verse_id = request.form.get("verse", type=int)
    verse_id = verse_id if verse_id and corpus.verse_by_id(verse_id) else None
    video = ""
    if request.form.get("video", "").strip():
        from shop import video_ref
        try:
            video = video_ref(request.form["video"])
        except ValueError as error:
            return refuse(str(error))
    as_official = request.form.get("como") == "oficial" and _is_owner(user)
    if as_official and request.form.get("group"):
        return refuse("A conta oficial publica só no feed. Em \"Onde publicar\", escolha \"No meu perfil\".")
    group, mode = None, "todos"
    if request.form.get("group"):
        group = db.execute("SELECT * FROM groups WHERE slug=? AND hidden=0", (request.form["group"],)).fetchone()
        mode = group_setup.load(db, group["id"])["post_mode"] if group else "todos"
        if group is None or not _can_post(group, _member(db, group["id"], user), mode, _church_member(db, group, user), _publisher(db, group, user)):
            return refuse("Você não pode publicar nesse lugar.")
    files = [f for f in request.files.getlist("fotos") if f and f.filename]
    has_poll = len([x for x in request.form.getlist("poll_option") if x.strip()]) >= 2
    if not (body or video or verse_id or files or has_poll or request.form.get("quote", type=int)):
        return refuse("Escreva algo, anexe uma foto, um vídeo ou um versículo.")
    if as_official:                 # o dono fala como @bibliadebolso: a publicação é da conta oficial e sempre pública
        import official
        official.ensure(db)
        user, audience = dict(official.account(db)), "publico"
    if _throttle("posts", user["id"], "user_id", POSTS_PER_DAY):
        return refuse("Você já publicou bastante hoje. Tente de novo amanhã.")
    try:
        with db:
            media_ids = save_photos(db, user["id"], files)
            # na página, só a equipe fala em nome dela; o membro da igreja publica com o próprio nome
            team = staff.perms(db, group["id"], user) if group else frozenset()
            as_page = 1 if group and group["kind"] == "pagina" and "publicar" in team else 0
            audience = "publico" if group else audience        # no grupo vale a privacidade do grupo
            # quem publica em nome do grupo ou aprova publicações não espera a própria aprovação
            waiting = bool(group and mode == "aprovacao" and not ({"publicar", "moderar"} & team))
            cursor = db.execute("INSERT INTO posts(user_id,group_id,as_page,kind,body,verse_id,video,created,audience,hidden) VALUES(?,?,?,?,?,?,?,?,?,?)",
                                (user["id"], group["id"] if group else None, as_page, kind, body, verse_id, video, _now(), audience, 2 if waiting else 0))
            for pos, media_id in enumerate(media_ids):
                db.execute("INSERT INTO post_media(post_id,media_id,pos) VALUES(?,?,?)", (cursor.lastrowid, media_id, pos))
            timeline.after_publish(db, cursor.lastrowid, user, body, request.form, group, waiting)
    except ValueError as error:
        return refuse(str(error))
    if not as_official:
        profile_for(db, user)
        import achievements
        achievements.after_social()
    flash("Enviado. A equipe do grupo aprova antes de aparecer." if waiting else "Publicado.")
    return jsonify(ok=True, go=back) if by_script else redirect(back, code=303)


@bp.get("/comunidade/p/<int:post_id>")
def post_page(post_id):
    gate()
    db = get_db()
    user = current_user()
    posts, _ = _posts(db, user, "p.id=?", (post_id,))
    if not posts:
        abort(404)
    comments = db.execute("""SELECT c.*, COALESCE(NULLIF(pr.display_name,''), u.name) AS name, pr.handle, pr.avatar_version AS av FROM post_comments c JOIN users u ON u.id=c.user_id LEFT JOIN user_profiles pr ON pr.user_id=c.user_id
                             WHERE c.post_id=? AND c.hidden=0 ORDER BY c.id LIMIT 200""", (post_id,)).fetchall()
    # Publicação de grupo: a seção marcada e o "voltar" levam ao grupo, não ao início da comunidade.
    return render_template("social_post.html", p=posts[0], comments=comments, reasons=REPORT_REASONS,
                           section="grupos" if posts[0]["group_slug"] else "feed",
                           can_moderate=_is_moderator(db, posts[0], user))


def _visible_post(db, post_id, user):
    """A publicação, se existir e se esta pessoa puder vê-la (público, bloqueio); senão 404."""
    row = db.execute("SELECT p.id, p.user_id, p.kind, p.group_id, p.as_page FROM posts p LEFT JOIN groups g ON g.id=p.group_id WHERE p.id=? AND p.hidden=0 AND (p.group_id IS NULL OR g.hidden=0) AND "
                     + friends.VISIBLE_SQL, (post_id, *friends.visible_args(user))).fetchone()
    if row is None:
        abort(404)
    return row


def _safe_back(fallback):
    """Caminho de volta enviado pelo formulário, só se for deste site (evita mandar a pessoa para outro endereço)."""
    back = request.form.get("voltar") or ""
    return back if back.startswith("/") and not back.startswith(("//", "/\\")) and "\\" not in back else fallback


def _json_or_back(payload, fallback):
    if request.headers.get("Accept", "").startswith("application/json") or request.is_json:
        return jsonify(payload)
    return redirect(fallback, code=303)


@bp.post("/comunidade/p/<int:post_id>/amem")
@login_required
def like(post_id):
    gate()
    db = get_db()
    user = current_user()
    post = _visible_post(db, post_id, user)
    have = db.execute("SELECT 1 FROM post_likes WHERE post_id=? AND user_id=?", (post_id, user["id"])).fetchone()
    with db:
        if have:
            db.execute("DELETE FROM post_likes WHERE post_id=? AND user_id=?", (post_id, user["id"]))
        else:
            db.execute("INSERT OR IGNORE INTO post_likes(post_id,user_id,created) VALUES(?,?,?)", (post_id, user["id"], _now()))
            if not db.execute("SELECT 1 FROM notifications WHERE user_id=? AND actor_id=? AND ref=? AND kind IN ('amem','orei')", (post["user_id"], user["id"], post_id)).fetchone():
                friends.notify(db, post["user_id"], "orei" if post["kind"] == "oracao" else "amem", user["id"], post_id)
    if not have and post["user_id"] != user["id"]:
        import achievements
        achievements.after_social()
    n = db.execute("SELECT count(*) AS n FROM post_likes WHERE post_id=?", (post_id,)).fetchone()["n"]
    return _json_or_back({"liked": not have, "count": n}, request.form.get("voltar") or url_for("social.post_page", post_id=post_id))


def _local_back(fallback):
    """'voltar' do formulário, só se for um caminho deste site."""
    back = request.form.get("voltar") or ""
    return back if back.startswith("/") and not back.startswith(("//", "/\\")) else fallback


@bp.post("/comunidade/p/<int:post_id>/salvar")
@login_required
def save_post(post_id):
    """Guardar para ler depois: só quem salvou vê, na aba Salvos."""
    gate()
    db = get_db()
    user = current_user()
    _visible_post(db, post_id, user)
    have = db.execute("SELECT 1 FROM post_saves WHERE user_id=? AND post_id=?", (user["id"], post_id)).fetchone()
    with db:
        if have:
            db.execute("DELETE FROM post_saves WHERE user_id=? AND post_id=?", (user["id"], post_id))
        else:
            db.execute("INSERT OR IGNORE INTO post_saves(user_id,post_id,created) VALUES(?,?,?)", (user["id"], post_id, _now()))
    return _json_or_back({"saved": not have}, _local_back(url_for("social.post_page", post_id=post_id)))


def pin_scope(db, post, user):
    """Onde esta pessoa pode fixar a publicação: no grupo (equipe), no próprio perfil (autor, fora de grupos)
    ou no feed geral (dono do site, com ?onde=feed). None se não pode."""
    if not user:
        return None
    if request.form.get("onde") == "feed" and _is_owner(user):
        return "feed"
    if post["group_id"]:
        return "grupo" if staff.can(db, post["group_id"], user, "publicar") else None
    return "perfil" if post["user_id"] == user["id"] and not post["as_page"] else None


@bp.post("/comunidade/p/<int:post_id>/fixar")
@login_required
def pin_post(post_id):
    gate()
    db = get_db()
    user = current_user()
    post = _visible_post(db, post_id, user)
    scope = pin_scope(db, post, user)
    if scope is None:
        abort(403)
    back = _local_back(url_for("social.post_page", post_id=post_id))
    have = db.execute("SELECT 1 FROM post_pins WHERE post_id=? AND scope=?", (post_id, scope)).fetchone()
    if have:
        with db:
            db.execute("DELETE FROM post_pins WHERE post_id=? AND scope=?", (post_id, scope))
        flash("Publicação desafixada.")
        return redirect(back, code=303)
    # limite por lugar: o grupo do post, o perfil do autor ou o feed geral
    if scope == "grupo":
        count = db.execute("SELECT count(*) FROM post_pins pp JOIN posts p ON p.id=pp.post_id WHERE pp.scope='grupo' AND p.group_id=?", (post["group_id"],)).fetchone()[0]
    elif scope == "perfil":
        count = db.execute("SELECT count(*) FROM post_pins pp JOIN posts p ON p.id=pp.post_id WHERE pp.scope='perfil' AND p.user_id=?", (post["user_id"],)).fetchone()[0]
    else:
        count = db.execute("SELECT count(*) FROM post_pins WHERE scope='feed'").fetchone()[0]
    if count >= MAX_PINS:
        flash(f"Já há {MAX_PINS} publicações fixadas aqui. Desafixe uma antes.")
        return redirect(back, code=303)
    with db:
        db.execute("INSERT INTO post_pins(post_id,scope,by_user,created) VALUES(?,?,?,?)", (post_id, scope, user["id"], _now()))
    flash({"grupo": "Fixada no topo do grupo.", "perfil": "Fixada no topo do seu perfil.", "feed": "Fixada no topo do feed para todos."}[scope])
    return redirect(back, code=303)


@bp.post("/comunidade/p/<int:post_id>/comentar")
@login_required
def comment(post_id):
    gate()
    db = get_db()
    user = current_user()
    if user["disabled"]:
        abort(404)
    post = _visible_post(db, post_id, user)
    body = _text(request.form.get("body"), 500)
    if not body:
        flash("Escreva o comentário.")
    elif _throttle("post_comments", user["id"], "user_id", COMMENTS_PER_DAY):
        flash("Muitos comentários hoje. Tente de novo amanhã.")
    else:
        with db:
            db.execute("INSERT INTO post_comments(post_id,user_id,body,created) VALUES(?,?,?,?)", (post_id, user["id"], body, _now()))
            friends.notify(db, post["user_id"], "comentario", user["id"], post_id)
        profile_for(db, user)
        if request.headers.get("Accept", "").startswith("application/json"):
            n = db.execute("SELECT count(*) AS n FROM post_comments WHERE post_id=? AND hidden=0", (post_id,)).fetchone()["n"]
            return jsonify(ok=True, count=n, name=profile_for(db, user)["name"].split(" ")[0], body=body)
    if request.headers.get("Accept", "").startswith("application/json"):
        from flask import get_flashed_messages
        return jsonify(ok=False, message=" ".join(get_flashed_messages()) or "Não consegui enviar."), 400
    return redirect(url_for("social.post_page", post_id=post_id) + "#comentarios", code=303)


@bp.post("/comunidade/p/<int:post_id>/apagar")
@login_required
def delete_post(post_id):
    gate()
    db = get_db()
    post = db.execute("SELECT * FROM posts WHERE id=?", (post_id,)).fetchone()
    if post is None:
        abort(404)
    user = current_user()
    if not _is_moderator(db, post, user):
        abort(403)
    with db:
        db.execute("DELETE FROM posts WHERE id=?", (post_id,))
        if post["group_id"] and post["user_id"] != user["id"]:
            staff.log(db, post["group_id"], user, "post_retirado")
    flash("Publicação apagada.")
    # Quem apaga de dentro da própria página da publicação não pode voltar para ela (não existe mais).
    back = _safe_back(url_for("social.feed"))
    if back.split("#")[0].split("?")[0] == url_for("social.post_page", post_id=post_id):
        back = url_for("social.feed")
    return redirect(back, code=303)


@bp.post("/comunidade/c/<int:comment_id>/apagar")
@login_required
def delete_comment(comment_id):
    gate()
    db = get_db()
    row = db.execute("SELECT c.*, p.user_id AS post_user, p.group_id FROM post_comments c JOIN posts p ON p.id=c.post_id WHERE c.id=?", (comment_id,)).fetchone()
    if row is None:
        abort(404)
    user = current_user()
    allowed = user["id"] in (row["user_id"], row["post_user"]) or _is_owner(user)
    by_team = False
    if row["group_id"] and not allowed:
        allowed = by_team = staff.can(db, row["group_id"], user, "moderar")
    if not allowed:
        abort(403)
    with db:
        db.execute("DELETE FROM post_comments WHERE id=?", (comment_id,))
        if by_team:
            staff.log(db, row["group_id"], user, "comentario_retirado")
    return redirect(url_for("social.post_page", post_id=row["post_id"]) + "#comentarios", code=303)


@bp.post("/comunidade/<kind>/<int:target_id>/denunciar")
@login_required
def flag(kind, target_id):
    gate()
    table = {"post": "posts", "comment": "post_comments", "grupo": "groups", "reflexao": "daily_reflections", "story": "stories", "campanha": "fund_campaigns"}.get(kind)
    if not table or get_db().execute(f"SELECT 1 FROM {table} WHERE id=?", (target_id,)).fetchone() is None:
        abort(404)
    if kind == "story" and get_db().execute("SELECT 1 FROM stories WHERE id=? AND user_id=?", (target_id, current_user()["id"])).fetchone():
        abort(400)                                 # o próprio story se apaga, não se denuncia
    fresh = report(kind, target_id, request.form.get("reason"), request.form.get("note"))
    message = "Denúncia recebida. Obrigado por cuidar da comunidade." if fresh else "Você já denunciou isto. Vamos analisar."
    if kind == "story":
        message += " Você não verá mais este story."
    if request.headers.get("X-Requested-With") == "fetch":
        return jsonify(ok=True, message=message)
    flash(message)
    return redirect(_safe_back(url_for("social.feed")), code=303)


# ───────── perfis
def _profile_by_handle(db, handle):
    row = db.execute("""SELECT pr.user_id, pr.handle, pr.bio, pr.city, pr.church, pr.favorite_verse, pr.avatar_version AS av, pr.visibility, COALESCE(NULLIF(pr.display_name,''), u.name) AS name, u.disabled, (u.auth_provider='sistema') AS official
                        FROM user_profiles pr JOIN users u ON u.id=pr.user_id WHERE pr.handle=?""", (handle,)).fetchone()
    if row is None or row["disabled"]:
        abort(404)
    return row


@bp.get("/comunidade/u/<handle>")
def profile(handle):
    gate()
    db = get_db()
    user = current_user()
    person = dict(_profile_by_handle(db, handle))
    if user and friends.blocked_between(db, user["id"], person["user_id"]):
        abort(404)
    open_profile = panel._can_view(person, user) or bool(user and friends.is_friend(db, user["id"], person["user_id"]))
    if not open_profile:          # perfil da conta fechado para quem não é amigo: aparecem só o nome, a foto (se permitida) e as publicações
        person["bio"] = person["city"] = person["church"] = person["favorite_verse"] = ""
    tab = request.args.get("aba") if request.args.get("aba") in ("sobre", "amigos", "fotos", "conquistas") else "publicacoes"
    import achievements
    journey_box = achievements.public_showcase(db, person["user_id"], user) if open_profile or (user and user["id"] == person["user_id"]) else None
    # Contagens, "sigo?", grupos, total de amigos e data de entrada viajam juntos ao banco remoto (uma ida em vez de cinco).
    pid, vid = person["user_id"], (user["id"] if user else 0)
    got = query_many(db, [
        ("""SELECT (SELECT count(*) FROM follows WHERE target_id=?) AS followers, (SELECT count(*) FROM follows WHERE follower_id=?) AS following,
            (SELECT count(*) FROM posts WHERE user_id=? AND hidden=0 AND as_page=0) AS posts""", (pid,) * 3),
        ("SELECT 1 FROM follows WHERE follower_id=? AND target_id=?", (vid, pid)),
        ("""SELECT g.name, g.slug, g.kind FROM group_members m JOIN groups g ON g.id=m.group_id WHERE m.user_id=? AND g.hidden=0 AND g.id NOT IN (SELECT group_id FROM church_profiles)
            AND (g.privacy='publica' OR EXISTS (SELECT 1 FROM group_members v WHERE v.group_id=g.id AND v.user_id=?))
            ORDER BY g.name LIMIT 12""", (pid, vid)),
        ("SELECT count(*) FROM friend_edges WHERE u=?", (pid,)),
        ("SELECT created_at FROM users WHERE id=?", (pid,))])
    counts = got[0].fetchone()
    following = bool(user and got[1].fetchone())
    groups = got[2].fetchall()
    friend_total = got[3].fetchone()[0]
    since = got[4].fetchone()["created_at"]
    relation = friends.state(db, user["id"], person["user_id"]) if user else "nenhum"
    rules = friends.prefs(db, person["user_id"])
    social = {"relation": relation, "mutual": friends.mutual_count(db, user["id"], person["user_id"]) if user and relation != "eu" else 0,
              "friends": friend_total,
              "list_ok": friends.can_see_list(db, person["user_id"], user), "followers_on": bool(rules["allow_followers"])}
    birthday = None
    if rules["birthdate"] and rules["birthday_visibility"] == "amigos" and (relation in ("amigos", "eu")):
        b = rules["birthdate"]
        birthday = f"{int(b[8:10])} de {('janeiro','fevereiro','março','abril','maio','junho','julho','agosto','setembro','outubro','novembro','dezembro')[int(b[5:7]) - 1]}"
    posts, more, people, photos, pinned, albums = [], None, [], [], [], []
    if tab == "publicacoes":
        before = request.args.get("antes", type=int)
        if not before:
            pinned = _pinned(db, user, "perfil", "p.user_id=? AND p.group_id IS NULL", (person["user_id"],))
        extra = " AND p.id NOT IN (SELECT post_id FROM post_pins WHERE scope='perfil')" if pinned else ""
        posts, more = _posts(db, user, "((p.user_id=? AND p.as_page=0) OR p.id IN (SELECT post_id FROM post_reposts WHERE user_id=?))" + extra,
                             (person["user_id"],) * 2, before)
        for p in posts:
            if p["user_id"] != person["user_id"] or p["as_page"]:
                p["reposted_by"] = person["name"]
    elif tab == "amigos" and social["list_ok"]:
        mine = {r["f"] for r in db.execute("SELECT f FROM friend_edges WHERE u=?", (user["id"],))} if user else set()
        people = [dict(r, reason="Amigo em comum" if r["id"] in mine else "") for r in friends.friends_of(db, person["user_id"])]
    elif tab == "fotos":
        shown, _ = _posts(db, user, "p.user_id=? AND p.as_page=0 AND EXISTS (SELECT 1 FROM post_media pm WHERE pm.post_id=p.id)", (person["user_id"],), limit=60)
        photos = [dict(f, post_id=p["id"]) for p in shown for f in p["photos"]]
        if open_profile or (user and user["id"] == person["user_id"]):
            import gallery
            albums = gallery.preview(db, "perfil", person["user_id"])
    church_list = churches.churches_of(db, person["user_id"], user)
    is_muted = bool(user and relation != "eu" and moderation.muted(db, user["id"], person["user_id"]))
    return render_template("social_profile.html", is_muted=is_muted, person=person, church_list=church_list, posts=posts, pinned=pinned, more=more, counts=counts, following=following, groups=groups,
                           mine=bool(user and user["id"] == person["user_id"]), reasons=REPORT_REASONS, section="perfil", video_embed=video_embed,
                           social=social, tab=tab, cover=rules["cover_media"], birthday=birthday, since=str(since)[:4], people=people, photos=photos, albums=albums,
                           open_profile=open_profile, journey=journey_box, story_count=stories.active_count(db, person["user_id"], user) if user else 0)


@bp.post("/comunidade/u/<handle>/seguir")
@login_required
def follow(handle):
    gate()
    db = get_db()
    user = current_user()
    person = _profile_by_handle(db, handle)
    if person["user_id"] == user["id"]:
        abort(400)
    have = db.execute("SELECT 1 FROM follows WHERE follower_id=? AND target_id=?", (user["id"], person["user_id"])).fetchone()
    if not have and (not friends.prefs(db, person["user_id"])["allow_followers"] or friends.blocked_between(db, user["id"], person["user_id"])):
        abort(403)
    with db:
        if have:
            db.execute("DELETE FROM follows WHERE follower_id=? AND target_id=?", (user["id"], person["user_id"]))
        else:
            db.execute("INSERT OR IGNORE INTO follows(follower_id,target_id,created) VALUES(?,?,?)", (user["id"], person["user_id"], _now()))
    return redirect(url_for("social.profile", handle=person["handle"]), code=303)


@bp.route("/comunidade/perfil", methods=["GET", "POST"])
@login_required
def edit_profile():
    gate()
    db = get_db()
    user = current_user()
    mine = profile_for(db, user)
    if request.method == "POST":
        handle = (request.form.get("handle") or "").strip().lower().lstrip("@")
        name = _text(request.form.get("name"), 60) or mine["name"]
        if not HANDLE_RE.match(handle) or handle in panel.RESERVED:
            flash("O @ precisa ter de 3 a 24 letras minúsculas, números ou _.")
        elif db.execute("SELECT 1 FROM user_profiles WHERE handle=? AND user_id!=?", (handle, user["id"])).fetchone():
            flash("Esse @ já está em uso.")
        else:
            with db:
                db.execute("UPDATE user_profiles SET handle=?, display_name=?, bio=?, city=?, church=?, updated_at=? WHERE user_id=?",
                           (handle, name, _text(request.form.get("bio"), 280), _text(request.form.get("city"), 60),
                            _text(request.form.get("church"), 80), _now(), user["id"]))
                # Um editor de perfil só: os campos que antes viviam só em /conta/perfil também ficam aqui.
                for field, size in (("denomination", 60), ("favorite_verse", 120)):
                    if field in request.form:
                        db.execute(f"UPDATE user_profiles SET {field}=? WHERE user_id=?", (_text(request.form.get(field), size), user["id"]))
            friends.save_prefs(db, user["id"], request.form)
            if request.form.get("email_mode"):
                social_mail.save_prefs(db, user["id"], request.form)
            if request.form.get("birthday_visibility") in friends.BIRTHDAY_VISIBILITY:
                friends.set_pref(db, user["id"], "birthday_visibility", request.form["birthday_visibility"])
            try:
                if request.files.get("foto") and request.files["foto"].filename:
                    save_avatar(db, user["id"], request.files["foto"])
                if request.files.get("capa") and request.files["capa"].filename:
                    with db:
                        cover = save_photos(db, user["id"], [request.files["capa"]])
                    if cover:
                        friends.set_pref(db, user["id"], "cover_media", cover[0])
                elif request.form.get("sem_capa"):
                    friends.set_pref(db, user["id"], "cover_media", None)
            except ValueError as problem:
                flash(str(problem))
                return redirect(url_for("social.edit_profile"), code=303)
            flash("Perfil salvo.")
            return redirect(url_for("social.profile", handle=handle), code=303)
    return render_template("social_profile_edit.html", me=mine, section="perfil", prefs=friends.prefs(db, user["id"]),
                           who_options=friends.WHO_CAN_REQUEST, list_options=friends.LIST_VISIBILITY,
                           mail=social_mail.prefs(db, user["id"]), mail_modes=social_mail.MODES, mail_topics=social_mail.TOPICS,
                           church_hint=churches.suggestions_for_text(db, user["id"]), my_churches=churches.churches_of(db, user["id"], user))


# ───────── comunidades e páginas
@bp.get("/comunidade/grupos")
def groups():
    """Comunidades e páginas: as da pessoa (com o que há de novo em cada uma) e a descoberta, com filtro por tipo,
    cidade e "com eventos próximos"."""
    gate()
    db = get_db()
    user = current_user()
    kind = request.args.get("tipo") if request.args.get("tipo") in ("comunidade", "pagina", "igreja") else ""
    city = _text(request.args.get("cidade"), 60)
    soon = request.args.get("eventos") == "1"
    now = _now()
    sql = """SELECT g.*, d.icon_media, d.city AS d_city, c.city AS c_city, c.uf AS c_uf, c.district AS c_district, (c.group_id IS NOT NULL) AS church,
             (SELECT count(*) FROM group_members m WHERE m.group_id=g.id) AS members,
             EXISTS (SELECT 1 FROM group_members m WHERE m.group_id=g.id AND m.user_id=?) AS joined,
             (SELECT e.title FROM events e WHERE e.group_id=g.id AND e.hidden=0 AND e.cancelled=0 AND e.starts_at>? ORDER BY e.starts_at LIMIT 1) AS event_title,
             (SELECT e.starts_at FROM events e WHERE e.group_id=g.id AND e.hidden=0 AND e.cancelled=0 AND e.starts_at>? ORDER BY e.starts_at LIMIT 1) AS event_at,
             (SELECT e.id FROM events e WHERE e.group_id=g.id AND e.hidden=0 AND e.cancelled=0 AND e.starts_at>? ORDER BY e.starts_at LIMIT 1) AS event_id
             FROM groups g LEFT JOIN group_details d ON d.group_id=g.id LEFT JOIN church_profiles c ON c.group_id=g.id WHERE g.hidden=0
             AND (g.privacy!='secreta' OR EXISTS (SELECT 1 FROM group_members m WHERE m.group_id=g.id AND m.user_id=?))"""
    me = user["id"] if user else 0
    args = [me, now, now, now, me]
    if kind == "igreja":
        sql += " AND c.group_id IS NOT NULL"
    elif kind:
        sql += " AND g.kind=? AND c.group_id IS NULL"
        args.append(kind)
    q = _text(request.args.get("q"), 60)
    if q:
        sql += " AND (g.name LIKE ? OR g.about LIKE ? OR d.tags LIKE ?)"
        args += [f"%{q}%"] * 3
    if city:
        sql += " AND (d.city LIKE ? OR c.city_key=? OR c.district LIKE ?)"
        args += [f"%{city}%", churches.key(city, False), f"%{city}%"]
    if soon:
        sql += " AND EXISTS (SELECT 1 FROM events e WHERE e.group_id=g.id AND e.hidden=0 AND e.cancelled=0 AND e.starts_at>? AND e.starts_at<?)"
        args += [now, now + 14 * 86400]
    sql += " ORDER BY joined, members DESC, g.id DESC LIMIT 60"
    rows = [dict(r) for r in db.execute(sql, args).fetchall()]
    for r in rows:
        r["where"] = ", ".join(x for x in (r["c_district"], f"{r['c_city']} ({r['c_uf']})" if r["c_city"] else "") if x) or r["d_city"] or ""
    places = timeline.places(db, user)
    my_city = (profile_for(db, user).get("city") or "").strip() if user else ""
    filtered = bool(q or kind or city or soon)
    return render_template("social_groups.html", rows=rows, places=places, communities=[p for p in places if p["kind"] == "comunidade"],
                           pages=[p for p in places if p["kind"] == "pagina"], week=timeline.week(db, user) if places and not filtered else [],
                           kind=kind, q=q, city=city, soon=soon, my_city=my_city, filtered=filtered, section="grupos")


def _group_form_values(kind, base=None, details=None):
    tpl = request.args.get("modelo") if request.args.get("modelo") in group_setup.TEMPLATES else "outro"
    preset = group_setup.TEMPLATES[tpl]
    v = dict(base or {"kind": kind, "name": "", "about": "", "privacy": preset["privacy"]})
    d = dict(details or {**group_setup.DEFAULTS, "template": tpl, "rules": list(preset["rules"]), "post_mode": preset["post_mode"]})
    return v, d


def _save_group_media(db, user_id, details):
    """Capa e ícone opcionais; 'sem_capa' e 'sem_icone' apagam. A capa guarda até 2400 px de largura para telas grandes."""
    for field, column, edge in (("capa", "cover_media", 2400), ("icone", "icon_media", 1024)):
        upload = request.files.get(field)
        if upload and upload.filename:
            ids = save_photos(db, user_id, [upload], edge)
            if ids:
                details[column] = ids[0]
        elif request.form.get("sem_" + field):
            details[column] = None


def _render_group_form(v, d, editing=None, error_field="", errors=None, **extra):
    return render_template("social_group_form.html", v=v, d=d, editing=editing, section="grupos", privacy_options=PRIVACY,
                           templates=group_setup.TEMPLATES, rules=group_setup.RULES, rule_groups=group_setup.RULE_GROUPS,
                           categories=group_setup.PAGE_CATEGORIES, actions=group_setup.ACTIONS, post_modes=group_setup.POST_MODES,
                           weekdays=group_setup.WEEKDAYS, max_questions=group_setup.MAX_QUESTIONS, max_custom=group_setup.MAX_CUSTOM_RULES,
                           audiences=group_setup.AUDIENCES, meet_modes=group_setup.MEET_MODES, cover_hint=COVER_HINT, icon_hint=ICON_HINT,
                           max_photo_bytes=MAX_PHOTO_BYTES, error_field=error_field, errors=errors or {}, **extra)


def _group_check(kind, d):
    """Lê o formulário de criar comunidade/página e confere tudo de uma vez: (valores, detalhes, {campo: erro}).
    Os valores voltam como a pessoa digitou, para nada se perder quando algo precisa de correção."""
    v = {"kind": kind, "name": _text(request.form.get("name"), 60), "about": _text(request.form.get("about"), 1200),
         "privacy": request.form.get("privacy") if request.form.get("privacy") in PRIVACY and kind == "comunidade" else "publica"}
    errors = {}
    d = group_setup.from_form(request.form, kind, d, errors=errors)
    if len(v["name"]) < 3 or len(_slug(v["name"])) < 3:
        errors = {"name": "Dê um nome com pelo menos 3 letras.", **errors}
    return v, d, errors


@bp.post("/comunidade/grupos/validar")
@login_required
def validate_group():
    """Conferência de cada passo do formulário em passos: devolve {campo: erro} sem gravar nada."""
    gate()
    kind = "pagina" if request.form.get("kind") == "pagina" else "comunidade"
    _, _, errors = _group_check(kind, _group_form_values(kind)[1])
    return jsonify(errors=errors)


@bp.route("/comunidade/grupos/novo", methods=["GET", "POST"])
@login_required
def new_group():
    """Criar comunidade ou página: um formulário em passos (o JS mostra um passo por vez e confere cada um no servidor;
    sem JS, é uma página só). Se algo falhar no fim, tudo volta preenchido e os campos com problema ficam marcados."""
    gate()
    db = get_db()
    user = current_user()
    kind = "pagina" if (request.form.get("kind") or request.args.get("tipo")) == "pagina" else "comunidade"
    v, d = _group_form_values(kind)
    if request.method == "POST":
        v, d, errors = _group_check(kind, d)
        if errors:
            return _render_group_form(v, d, error_field=next(iter(errors)), errors=errors), 400
        slug = _slug(v["name"])
        try:
            if _throttle("groups", user["id"], "owner_id", GROUPS_PER_DAY):
                raise ValueError("Você já criou grupos demais hoje. Tente amanhã.")
            if db.execute("SELECT 1 FROM groups WHERE slug=?", (slug,)).fetchone():
                slug = f"{slug}-{secrets.randbelow(9000) + 1000}"
            with db:
                _save_group_media(db, user["id"], d)
                cursor = db.execute("INSERT INTO groups(kind,slug,name,about,owner_id,created,privacy,invite_code) VALUES(?,?,?,?,?,?,?,?)",
                                    (kind, slug, v["name"], v["about"], user["id"], _now(), v["privacy"], secrets.token_urlsafe(9)))
                db.execute("INSERT INTO group_members(group_id,user_id,role,created) VALUES(?,?,?,?)", (cursor.lastrowid, user["id"], "dono", _now()))
                group_setup.save(db, cursor.lastrowid, d)
        except ValueError as problem:
            field = getattr(problem, "field", "") or "capa"
            return _render_group_form(v, d, error_field=field, errors={field: str(problem)}), 400
        profile_for(db, user)
        flash("Pronto! Agora convide pessoas pelo link de convite." if kind == "comunidade" else "Página criada. Publique a primeira novidade.")
        return redirect(url_for("social.group", slug=slug), code=303)
    return _render_group_form(v, d)


@bp.route("/comunidade/g/<slug>/editar", methods=["GET", "POST"])
@login_required
def edit_group(slug):
    """Quem tem a permissão 'editar' muda os detalhes; só o dono muda privacidade, transfere ou encerra."""
    gate()
    db = get_db()
    user = current_user()
    g = _group(db, slug)
    staff.require(db, g["id"], user, "editar")
    owner = g["owner_id"] == user["id"]
    v = {"kind": g["kind"], "name": g["name"], "about": g["about"], "privacy": g["privacy"]}
    d = group_setup.load(db, g["id"])
    members = []
    if owner:
        members = [dict(r) for r in db.execute(f"""{friends._PERSON} AND u.id IN (SELECT user_id FROM group_members WHERE group_id=? AND user_id!=?) LIMIT 200""",
                                              (g["id"], user["id"]))]
    if request.method == "POST":
        v.update(name=_text(request.form.get("name"), 60) or g["name"], about=_text(request.form.get("about"), 1200))
        errors = {}
        d = group_setup.from_form(request.form, g["kind"], d, errors=errors)
        if errors:
            return _render_group_form(v, d, editing=g, error_field=next(iter(errors)), errors=errors, owner=owner, members=members), 400
        try:
            with db:
                _save_group_media(db, user["id"], d)
                db.execute("UPDATE groups SET name=?, about=? WHERE id=?", (v["name"], v["about"], g["id"]))
                group_setup.save(db, g["id"], d)
                staff.log(db, g["id"], user, "dados_editados")
        except ValueError as problem:
            field = getattr(problem, "field", "") or "capa"
            return _render_group_form(v, d, editing=g, error_field=field, errors={field: str(problem)}, owner=owner, members=members), 400
        flash("Alterações salvas.")
        return redirect(url_for("social.group", slug=slug), code=303)
    return _render_group_form(v, d, editing=g, owner=owner, members=members)


@bp.post("/comunidade/g/<slug>/transferir")
@login_required
def transfer_group(slug):
    """O dono passa o grupo para outro membro e continua na equipe como moderador."""
    gate()
    db = get_db()
    user = current_user()
    g = _group(db, slug)
    target = request.form.get("user_id", type=int)
    if g["owner_id"] != user["id"] or not target or target == user["id"]:
        abort(403)
    if not db.execute("SELECT 1 FROM group_members WHERE group_id=? AND user_id=?", (g["id"], target)).fetchone():
        abort(404)
    with db:
        db.execute("UPDATE groups SET owner_id=? WHERE id=?", (target, g["id"]))
        db.execute("UPDATE group_members SET role='dono' WHERE group_id=? AND user_id=?", (g["id"], target))
        db.execute("UPDATE group_members SET role='mod' WHERE group_id=? AND user_id=?", (g["id"], user["id"]))
        staff.drop(db, g["id"], target)                    # o responsável não tem papel: já pode tudo
        friends.notify(db, target, "grupo_dono", user["id"], g["id"])
    flash("Pronto. O grupo agora tem um novo responsável, e você segue na equipe.")
    return redirect(url_for("social.group", slug=slug), code=303)


@bp.post("/comunidade/g/<slug>/encerrar")
@login_required
def close_group(slug):
    """O dono encerra o grupo: ele some da lista e das buscas (publicações ficam guardadas para a moderação)."""
    gate()
    db = get_db()
    user = current_user()
    g = _group(db, slug)
    if g["owner_id"] != user["id"] or request.form.get("confirmar") != g["slug"]:
        abort(403)
    with db:
        db.execute("UPDATE groups SET hidden=1 WHERE id=?", (g["id"],))
        fundraising.close_all(db, g["id"])
    flash(f"{g['name']} foi encerrado.")
    return redirect(url_for("social.groups"), code=303)


@bp.post("/comunidade/g/<slug>/aprovar/<int:post_id>")
@login_required
def approve_post(slug, post_id):
    """Grupos com aprovação: a equipe publica ou descarta o que chegou."""
    gate()
    db = get_db()
    user = current_user()
    g = _group(db, slug)
    staff.require(db, g["id"], user, "moderar")
    with db:
        if request.form.get("acao") == "publicar":
            done = db.execute("UPDATE posts SET hidden=0 WHERE id=? AND group_id=? AND hidden=2", (post_id, g["id"])).rowcount
        else:
            done = db.execute("DELETE FROM posts WHERE id=? AND group_id=? AND hidden=2", (post_id, g["id"])).rowcount
        if done:
            staff.log(db, g["id"], user, "post_aprovado" if request.form.get("acao") == "publicar" else "post_descartado")
    return redirect(url_for("social.group", slug=slug), code=303)


def _group(db, slug, code=None):
    row = db.execute("SELECT * FROM groups WHERE slug=?", (slug,)).fetchone()
    user = current_user()
    if row is None or (row["hidden"] and not (user and _is_owner(user))):
        abort(404)
    if (row["privacy"] == "secreta" and not (user and _is_owner(user)) and not _member(db, row["id"], user)
            and not (code and secrets.compare_digest(code, row["invite_code"] or "-"))):
        abort(404)                         # grupo secreto: para quem não é membro nem tem o convite, ele não existe
    return row


def _staff(member):
    return bool(member and member["role"] in ("dono", "mod"))


@bp.get("/comunidade/g/<slug>")
def group(slug):
    gate()
    db = get_db()
    user = current_user()
    code = request.args.get("convite") or None
    g = _group(db, slug, code)
    member = _member(db, g["id"], user)
    can_read = g["privacy"] == "publica" or member is not None or bool(user and _is_owner(user))
    tab = request.args.get("aba") if request.args.get("aba") in ("fixados", "eventos", "membros", "sobre") else "publicacoes"
    listing = _listing()
    before = request.args.get("antes", type=int)
    posts, more, pinned = [], None, []
    if can_read:
        pinned = _pinned(db, user, "grupo", "p.group_id=?", (g["id"],))
        if tab == "fixados":
            posts = pinned
        elif tab == "publicacoes":
            first = not before and listing["order"] == "recentes" and listing["period"] == "tudo" and listing["page"] == 1
            extra = " AND p.id NOT IN (SELECT post_id FROM post_pins WHERE scope='grupo')" if first and pinned else ""
            posts, more = _posts(db, user, "p.group_id=?" + extra, (g["id"],), before, listing=listing)
            pinned = pinned if first else []
    members = db.execute("SELECT count(*) AS n FROM group_members WHERE group_id=?", (g["id"],)).fetchone()["n"]
    team = db.execute("""SELECT COALESCE(NULLIF(pr.display_name,''), u.name) AS name, pr.handle, m.role FROM group_members m JOIN users u ON u.id=m.user_id LEFT JOIN user_profiles pr ON pr.user_id=m.user_id
                         WHERE m.group_id=? AND m.role IN ('dono','mod') ORDER BY m.role DESC LIMIT 8""", (g["id"],)).fetchall()
    requested = bool(user and not member and db.execute("SELECT 1 FROM group_requests WHERE group_id=? AND user_id=?", (g["id"], user["id"])).fetchone())
    import json
    details = group_setup.load(db, g["id"])
    pending, waiting = [], []
    perms = staff.perms(db, g["id"], user)
    if "membros" in perms:
        answers = {r["user_id"]: r["answers"] for r in db.execute("SELECT user_id, answers FROM group_requests WHERE group_id=?", (g["id"],))}
        for r in db.execute(f"""{friends._PERSON} AND u.id IN (SELECT user_id FROM group_requests WHERE group_id=?) LIMIT 50""", (g["id"],)):
            try:
                got = json.loads(answers.get(r["id"]) or "[]")
            except ValueError:
                got = []
            pending.append(dict(r, answers=list(zip(details["questions"], got))))
    if "moderar" in perms:
        waiting = db.execute("""SELECT p.id, p.body, p.kind, p.created, COALESCE(NULLIF(pr.display_name,''), u.name) AS name FROM posts p JOIN users u ON u.id=p.user_id
                                LEFT JOIN user_profiles pr ON pr.user_id=p.user_id WHERE p.group_id=? AND p.hidden=2 ORDER BY p.id LIMIT 30""", (g["id"],)).fetchall()
    invite = url_for("social.group", slug=g["slug"], convite=g["invite_code"], _external=True) if "membros" in perms and g["invite_code"] else ""
    reports = moderation.group_reports(db, g["id"]) if "moderar" in perms else []
    can_post = _can_post(g, member, details["post_mode"], _church_member(db, g, user), "publicar" in perms)
    people = []
    if tab == "membros" and can_read:
        people = [dict(r) for r in db.execute(f"""SELECT x.*, m.role FROM ({friends._PERSON}) x JOIN group_members m ON m.user_id=x.id AND m.group_id=?
                                                  ORDER BY (m.role='dono') DESC, (m.role='mod') DESC, x.name LIMIT 200""", (g["id"],))]
    notify_level = member["notify"] if member else None
    if member and tab == "publicacoes":
        timeline.mark_seen(db, g["id"], user)
    return render_template("social_group.html", people=people, notify_level=notify_level, reports=reports, grp=g, group=g if can_post else None, member=member, can_post=can_post, details=details, waiting=waiting,
                           tab=tab, listing=listing, pinned=pinned,
                           courses_on=g["kind"] == "pagina" and ("cursos" in perms or courses.has_courses(db, g["id"])),
                           cover=details["cover_media"], group_icon=details["icon_media"], posts=posts, more=more, members=members, team=team,
                           reasons=REPORT_REASONS, section="grupos", video_embed=video_embed, can_read=can_read, requested=requested, pending=pending,
                           invite=invite, code=code, privacy_options=PRIVACY, staff="publicar" in perms, actions=group_setup.ACTIONS,
                           staff_invite=staff.my_invite(db, g["id"], user) if user and not perms else None,
                           welcome_new=bool(member and member["created"] > _now() - 7 * 86400),
                           church=churches.page_context(db, g, user, code),
                           perms=perms, live_strip=lives.page_strip(db, g["id"], user))


@bp.post("/comunidade/g/<slug>/entrar")
@login_required
def join(slug):
    """Pública: entra na hora. Fechada: vira pedido para a equipe aprovar (ou entra direto com o convite). Secreta: só com o convite."""
    gate()
    db = get_db()
    user = current_user()
    code = request.form.get("convite") or None
    g = _group(db, slug, code)
    if friends.blocked_between(db, user["id"], g["owner_id"]):
        abort(404)
    invited = bool(code and g["invite_code"] and secrets.compare_digest(code, g["invite_code"]))
    if _member(db, g["id"], user):
        return redirect(url_for("social.group", slug=slug), code=303)
    with db:
        if g["privacy"] == "publica" or invited:
            db.execute("INSERT OR IGNORE INTO group_members(group_id,user_id,role,created) VALUES(?,?,'membro',?)", (g["id"], user["id"], _now()))
            db.execute("DELETE FROM group_requests WHERE group_id=? AND user_id=?", (g["id"], user["id"]))
        elif g["privacy"] == "fechada":
            import json
            answers = [_text(a, 300) for a in request.form.getlist("resposta")][:group_setup.MAX_QUESTIONS]
            if db.execute("INSERT OR IGNORE INTO group_requests(group_id,user_id,created,answers) VALUES(?,?,?,?)",
                          (g["id"], user["id"], _now(), json.dumps(answers, ensure_ascii=False))).rowcount:
                for holder in staff.holders(db, g["id"], "membros"):
                    friends.notify(db, holder, "grupo_pedido", user["id"], g["id"])
                    friends._unread_cache.pop(holder, None)
            flash("Pedido enviado. A equipe do grupo vai responder.")
        else:
            abort(404)
    profile_for(db, user)
    return redirect(url_for("social.group", slug=slug), code=303)


@bp.post("/comunidade/g/<slug>/pedidos/<int:user_id>")
@login_required
def answer_request(slug, user_id):
    """A equipe aprova ou recusa um pedido para entrar num grupo fechado."""
    gate()
    db = get_db()
    user = current_user()
    g = _group(db, slug)
    staff.require(db, g["id"], user, "membros")
    if not db.execute("SELECT 1 FROM group_requests WHERE group_id=? AND user_id=?", (g["id"], user_id)).fetchone():
        abort(404)
    with db:
        db.execute("DELETE FROM group_requests WHERE group_id=? AND user_id=?", (g["id"], user_id))
        if request.form.get("acao") == "aprovar":
            db.execute("INSERT OR IGNORE INTO group_members(group_id,user_id,role,created) VALUES(?,?,'membro',?)", (g["id"], user_id, _now()))
            friends.notify(db, user_id, "grupo_aceito", user["id"], g["id"])
        staff.log(db, g["id"], user, "pedido_aceito" if request.form.get("acao") == "aprovar" else "pedido_recusado")   # sem o nome de quem pediu
    return redirect(url_for("social.group", slug=slug), code=303)


@bp.post("/comunidade/g/<slug>/privacidade")
@login_required
def group_privacy(slug):
    """Só o dono muda a privacidade de uma comunidade. Abrir um grupo expõe o que já foi publicado: a tela avisa antes."""
    gate()
    db = get_db()
    user = current_user()
    g = _group(db, slug)
    choice = request.form.get("privacy")
    if g["owner_id"] != user["id"] or g["kind"] == "pagina" or choice not in PRIVACY:
        abort(403)
    with db:
        db.execute("UPDATE groups SET privacy=?, invite_code=CASE WHEN invite_code='' THEN ? ELSE invite_code END WHERE id=?", (choice, secrets.token_urlsafe(9), g["id"]))
        if choice == "publica":
            for r in db.execute("SELECT user_id FROM group_requests WHERE group_id=?", (g["id"],)).fetchall():
                db.execute("INSERT OR IGNORE INTO group_members(group_id,user_id,role,created) VALUES(?,?,'membro',?)", (g["id"], r["user_id"], _now()))
            db.execute("DELETE FROM group_requests WHERE group_id=?", (g["id"],))
    flash("Privacidade do grupo atualizada.")
    return redirect(url_for("social.group", slug=slug), code=303)


@bp.post("/comunidade/g/<slug>/convite")
@login_required
def new_invite(slug):
    """Troca o link de convite (o antigo para de funcionar)."""
    gate()
    db = get_db()
    user = current_user()
    g = _group(db, slug)
    staff.require(db, g["id"], user, "membros")
    with db:
        db.execute("UPDATE groups SET invite_code=? WHERE id=?", (secrets.token_urlsafe(9), g["id"]))
        staff.log(db, g["id"], user, "convite_trocado")
    flash("Link de convite trocado. O anterior não funciona mais.")
    return redirect(url_for("social.group", slug=slug), code=303)


@bp.post("/comunidade/g/<slug>/sair")
@login_required
def leave(slug):
    gate()
    db = get_db()
    user = current_user()
    g = _group(db, slug)
    if g["owner_id"] == user["id"]:
        flash("Quem criou não pode sair. Peça ao administrador do site para encerrar o grupo, se quiser.")
    else:
        with db:
            db.execute("DELETE FROM group_members WHERE group_id=? AND user_id=?", (g["id"], user["id"]))
            if not _church_member(db, g, user):            # quem sai do grupo sai também da equipe (membro da igreja continua)
                staff.drop(db, g["id"], user["id"])
    return redirect(url_for("social.group", slug=slug), code=303)


@bp.post("/comunidade/g/<slug>/equipe")
@login_required
def team(slug):
    """O dono do grupo promove ou rebaixa um membro (pelo @)."""
    gate()
    db = get_db()
    user = current_user()
    g = _group(db, slug)
    if g["owner_id"] != user["id"]:
        abort(403)
    handle = (request.form.get("handle") or "").strip().lower().lstrip("@")
    target = db.execute("SELECT p.user_id FROM user_profiles p JOIN group_members m ON m.user_id=p.user_id AND m.group_id=? WHERE p.handle=?", (g["id"], handle)).fetchone()
    if target is None:
        flash("Essa pessoa precisa ser membro do grupo primeiro.")
    elif target["user_id"] != g["owner_id"]:
        role = "mod" if request.form.get("acao") == "promover" else "membro"
        with db:
            db.execute("UPDATE group_members SET role=? WHERE group_id=? AND user_id=?", (role, g["id"], target["user_id"]))
        flash("Equipe atualizada.")
    return redirect(url_for("social.group", slug=slug), code=303)


def _ago(stamp):
    delta = _now() - int(stamp)
    if delta < 60:
        return "agora"
    for size, unit in ((86400 * 30, "mês"), (86400, "d"), (3600, "h"), (60, "min")):
        if delta >= size:
            n = delta // size
            return f"{n} {unit if unit != 'mês' or n == 1 else 'meses'}".replace("1 mês", "1 mês")
    return "agora"


def init_app(app):
    """Eleva o limite de corpo só nas rotas que recebem fotos (o padrão do site é 1 MiB) e antes da checagem do formulário."""
    app.jinja_env.filters["ago"] = _ago
    app.jinja_env.globals["site_owner"] = lambda: _is_owner(current_user())
    def raise_limit():
        if request.endpoint in UPLOAD_ENDPOINTS:
            request.max_content_length = UPLOAD_LIMIT
    app.before_request_funcs.setdefault(None, []).insert(0, raise_limit)

    def person_without_handle(error, endpoint, values):
        """Perfil sem @ (conta antiga que nunca abriu a comunidade): o link leva ao início da comunidade em vez de
        derrubar a página inteira de quem está olhando."""
        if endpoint in ("social.profile", "social.conversation") and not values.get("handle"):
            return url_for("social.feed")
        return None
    app.url_build_error_handlers.append(person_without_handle)


import courses  # noqa: E402,F401  (rotas dos cursos das páginas, no mesmo blueprint)
import fundraising  # noqa: E402,F401  (campanhas de arrecadação das igrejas, no mesmo blueprint)
import churches  # noqa: E402,F401  (igrejas: páginas com perfil de igreja e membros)
import staff  # noqa: E402,F401  (equipe: papéis com permissões, registro e publicações automáticas)
import lives  # noqa: E402,F401  (transmissões ao vivo com sala agendada e chat)
import gallery  # noqa: E402,F401  (galeria: álbuns de perfil, grupo e evento)
import prayer_social  # noqa: E402,F401  (oração em comunidade: sala, respondido, reunião ao vivo)
import chat  # noqa: E402,F401  (mensagens diretas entre amigos 12+)
import notebook  # noqa: E402,F401  (caderno: publicar uma página no feed)
import share  # noqa: E402,F401  (compartilhar qualquer parte do site no feed)
import cite  # noqa: E402,F401  (citar o acervo do site no chat)
import moderation  # noqa: E402  (denúncias para a equipe certa, suspensão e silenciar)
import hoje_social  # noqa: E402  (o versículo do dia vivido com amigos e grupos)
import timeline  # noqa: E402  (temas, menções, repostar, citar, enquetes e novidades por comunidade)
import stories  # noqa: E402  (stories de 24 horas: foto, frase ou versículo)


def group_section(db, grp):
    """Seção acesa no menu da comunidade para as páginas de um grupo: Igrejas quando ele é uma igreja."""
    from churches import profile
    return "igrejas" if profile(db, grp["id"]) else "grupos"
