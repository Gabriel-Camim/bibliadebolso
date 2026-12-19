"""Igrejas na comunidade.

Uma igreja é uma página (groups kind='pagina') com uma linha em church_profiles: reaproveita feed, publicações,
equipe, denúncias e a URL /comunidade/g/<slug>. Seguir a página (group_members) é diferente de ser membro da
igreja (church_members): filiação religiosa é dado sensível (LGPD art. 11), então fica numa tabela só, com
consentimento registrado, visibilidade escolhida por vínculo e nunca listada para quem é de fora.

Regras principais
  - Antes de criar, o formulário procura igrejas parecidas na mesma cidade (evita a mesma igreja cadastrada 3 vezes).
  - Até 3 igrejas por pessoa, uma principal. Entrada aberta ou com aprovação da equipe (padrão).
  - Cargo (pastor, líder) só a equipe dá; ninguém se declara pastor.
  - Quem não é membro vê só a contagem, e só a partir de 5 membros (numa igreja pequena, a contagem identificaria).
  - Sem selo de verificada enquanto não existir o processo de verificação; o campo status já está pronto para isso.
"""
import io
import re
import secrets
import time
import unicodedata
from datetime import datetime, timedelta

from flask import Response, abort, flash, jsonify, redirect, render_template, request, url_for

import friends
import group_setup
import social
from accounts import _is_owner, current_user, login_required
from core import get_db

bp = social.bp

MAX_CHURCHES = 3
CHURCHES_PER_DAY = 2
CONSENT_VERSION = 1
MIN_PUBLIC_COUNT = 5
MAX_SERVICES = 10
UFS = ("AC AL AM AP BA CE DF ES GO MA MG MS MT PA PB PE PI PR RJ RN RO RR RS SC SE SP TO").split()
DENOMINATIONS = ("Assembleia de Deus", "Batista", "Presbiteriana", "Metodista", "Luterana", "Anglicana", "Congregacional",
                 "Adventista", "Quadrangular", "Universal", "Deus é Amor", "Congregação Cristã", "Renascer", "Sara Nossa Terra",
                 "Bola de Neve", "Comunidade da Graça", "Católica", "Ortodoxa", "Interdenominacional", "Independente")
SERVICE_KINDS = {"culto": "Culto", "escola": "Escola bíblica", "oracao": "Reunião de oração", "jovens": "Jovens",
                 "celula": "Células", "santa_ceia": "Santa ceia", "missa": "Missa", "ensaio": "Ensaio", "lideres": "Reunião de líderes",
                 "outro": "Outro"}
VISIBILITY = {"igreja": "Só membros desta igreja", "amigos": "Meus amigos e membros desta igreja", "publico": "Qualquer pessoa",
              "eu": "Só eu e a equipe da igreja"}
ROLES = {"membro": "Membro", "lider": "Líder", "pastor": "Pastor ou pastora"}
JOIN_POLICIES = {"aprovacao": "A equipe aprova cada pedido", "aberta": "Entra direto quem pedir"}
MEMBERS_LIST = {"membros": "Membros veem a lista (cada um conforme a própria privacidade)", "equipe": "Só a equipe vê a lista"}
WEEKDAYS = group_setup.WEEKDAYS


def init(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS church_profiles (
            group_id INTEGER PRIMARY KEY REFERENCES groups(id) ON DELETE CASCADE,
            name_key TEXT NOT NULL, denomination TEXT NOT NULL DEFAULT '',
            district TEXT NOT NULL DEFAULT '', district_key TEXT NOT NULL DEFAULT '',
            city TEXT NOT NULL, city_key TEXT NOT NULL, uf TEXT NOT NULL,
            address TEXT NOT NULL DEFAULT '', lat REAL, lng REAL, accessibility TEXT NOT NULL DEFAULT '',
            join_policy TEXT NOT NULL DEFAULT 'aprovacao', members_list TEXT NOT NULL DEFAULT 'membros',
            status TEXT NOT NULL DEFAULT 'nao_verificada' CHECK(status IN ('nao_verificada','verificada','suspensa')),
            created_by INTEGER REFERENCES users(id) ON DELETE SET NULL, created INTEGER NOT NULL, verified_at INTEGER
        );
        CREATE UNIQUE INDEX IF NOT EXISTS church_identity ON church_profiles(uf, city_key, name_key, district_key);
        CREATE INDEX IF NOT EXISTS church_place ON church_profiles(uf, city_key);
        CREATE TABLE IF NOT EXISTS church_services (
            id INTEGER PRIMARY KEY AUTOINCREMENT, group_id INTEGER NOT NULL REFERENCES groups(id) ON DELETE CASCADE,
            weekday INTEGER NOT NULL CHECK(weekday BETWEEN 0 AND 6), time TEXT NOT NULL, kind TEXT NOT NULL DEFAULT 'culto', label TEXT NOT NULL DEFAULT '',
            description TEXT NOT NULL DEFAULT '', leader TEXT NOT NULL DEFAULT '', ministry TEXT NOT NULL DEFAULT '',
            ministry_group INTEGER REFERENCES groups(id) ON DELETE SET NULL, audience TEXT NOT NULL DEFAULT '',
            place TEXT NOT NULL DEFAULT '', stream_url TEXT NOT NULL DEFAULT '', access TEXT NOT NULL DEFAULT 'aberto'
        );
        CREATE INDEX IF NOT EXISTS church_services_group ON church_services(group_id, weekday, time);
        CREATE TABLE IF NOT EXISTS church_members (
            group_id INTEGER NOT NULL REFERENCES groups(id) ON DELETE CASCADE,
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            status TEXT NOT NULL DEFAULT 'pendente' CHECK(status IN ('pendente','ativo')),
            role TEXT NOT NULL DEFAULT 'membro', role_title TEXT NOT NULL DEFAULT '',
            is_primary INTEGER NOT NULL DEFAULT 0, visibility TEXT NOT NULL DEFAULT 'igreja',
            consent_version INTEGER NOT NULL, consent_at INTEGER NOT NULL,
            requested_at INTEGER NOT NULL, approved_at INTEGER, approved_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
            PRIMARY KEY(group_id, user_id)
        );
        CREATE INDEX IF NOT EXISTS church_members_user ON church_members(user_id, status);
        CREATE INDEX IF NOT EXISTS church_members_group ON church_members(group_id, status, role);
        CREATE TABLE IF NOT EXISTS church_links (
            church_id INTEGER NOT NULL REFERENCES groups(id) ON DELETE CASCADE,
            group_id INTEGER NOT NULL REFERENCES groups(id) ON DELETE CASCADE,
            created INTEGER NOT NULL, PRIMARY KEY(church_id, group_id)
        );
    """)
    have = {r[1] for r in db.execute("PRAGMA table_info(church_services)")}
    for column, ddl in SERVICE_COLUMNS.items():
        if column not in have:
            db.execute(f"ALTER TABLE church_services ADD COLUMN {column} {ddl}")


def _now():
    return int(time.time())


# Cada horário da agenda pode ser uma reunião diferente (culto, ensaio, reunião de líderes), com os próprios detalhes.
SERVICE_COLUMNS = {"description": "TEXT NOT NULL DEFAULT ''", "leader": "TEXT NOT NULL DEFAULT ''", "ministry": "TEXT NOT NULL DEFAULT ''",
                   "ministry_group": "INTEGER REFERENCES groups(id) ON DELETE SET NULL", "audience": "TEXT NOT NULL DEFAULT ''",
                   "place": "TEXT NOT NULL DEFAULT ''", "stream_url": "TEXT NOT NULL DEFAULT ''", "access": "TEXT NOT NULL DEFAULT 'aberto'"}
CHURCH_POST_MODES = {"todos": "Membros confirmados publicam direto", "aprovacao": "Membros publicam, a equipe aprova antes",
                     "equipe": "Só a equipe publica"}
SERVICE_ACCESS = {"aberto": "Aberto a todos", "membros": "Só para membros da igreja"}
_SVC_FIELDS = ("weekday", "time", "kind", "label", "description", "leader", "ministry", "ministry_group", "audience", "place", "stream_url", "access")


# ───────── chaves para achar duplicatas
_STOP = {"igreja", "ig", "igr", "templo", "ministerio", "min", "comunidade", "de", "da", "do", "das", "dos", "e", "a", "o"}


def key(text, drop_common=True):
    """'Igreja Batista da Esperança' → 'batista-esperanca'. Sem acento, minúsculo, sem palavras genéricas."""
    plain = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode().lower()
    words = re.findall(r"[a-z0-9]+", plain)
    kept = [w for w in words if w not in _STOP] if drop_common else words
    return "-".join(kept or words)


def similar(db, name, city, uf, limit=5):
    """Igrejas da mesma cidade com nome parecido (mesma chave, uma contém a outra ou duas palavras em comum)."""
    name_key, city_key = key(name), key(city, False)
    if not name_key or not city_key or uf not in UFS:
        return []
    mine = set(name_key.split("-"))
    out = []
    for r in db.execute("""SELECT g.slug, g.name, c.name_key, c.district, c.city, c.uf, c.denomination FROM church_profiles c JOIN groups g ON g.id=c.group_id
                           WHERE c.uf=? AND c.city_key=? AND g.hidden=0 AND c.status!='suspensa' LIMIT 400""", (uf, city_key)):
        theirs = set(r["name_key"].split("-"))
        if r["name_key"] == name_key or name_key in r["name_key"] or r["name_key"] in name_key or len(mine & theirs) >= 2:
            out.append(dict(r))
    return out[:limit]


# ───────── consultas
def profile(db, group_id):
    row = db.execute("SELECT * FROM church_profiles WHERE group_id=?", (group_id,)).fetchone()
    return dict(row) if row else None


def services(db, group_id, insiders=True):
    """A agenda semanal. insiders=False esconde as reuniões só para membros (quem vê de fora não sabe que existem)."""
    out = []
    for r in db.execute("""SELECT s.*, g.slug AS ministry_slug, g.name AS ministry_name FROM church_services s
                           LEFT JOIN groups g ON g.id=s.ministry_group AND g.hidden=0
                           WHERE s.group_id=? ORDER BY s.weekday, s.time""", (group_id,)):
        if r["access"] == "membros" and not insiders:
            continue
        name = r["label"] or SERVICE_KINDS.get(r["kind"], "Culto")
        out.append(dict(r, kind_label=SERVICE_KINDS.get(r["kind"], "Culto"), day=WEEKDAYS[r["weekday"]], name=name,
                        audience_label=group_setup.AUDIENCES.get(r["audience"], "") if r["audience"] else "",
                        has_details=any(r[k] for k in ("description", "leader", "ministry", "ministry_group", "audience", "place", "stream_url"))))
    return out


def linked_groups(db, church_id):
    """Células e ministérios ligados à igreja (para escolher o ministério responsável por uma reunião)."""
    return [dict(r) for r in db.execute("""SELECT g.id, g.name, g.slug FROM church_links l JOIN groups g ON g.id=l.group_id AND g.hidden=0
                                           WHERE l.church_id=? ORDER BY g.name""", (church_id,))]


def save_services(db, group_id, items):
    """Grava a agenda mantendo o id de cada horário (o endereço da página de cada reunião não muda ao editar)."""
    kept = set()
    for item in items:
        values = [item.get(k) for k in _SVC_FIELDS]
        sid = item.get("id")
        if sid and db.execute("SELECT 1 FROM church_services WHERE id=? AND group_id=?", (sid, group_id)).fetchone():
            db.execute(f"UPDATE church_services SET {', '.join(k + '=?' for k in _SVC_FIELDS)} WHERE id=?", (*values, sid))
        else:
            sid = db.execute(f"INSERT INTO church_services(group_id,{','.join(_SVC_FIELDS)}) VALUES(?{',?' * len(_SVC_FIELDS)})",
                             (group_id, *values)).lastrowid
        kept.add(sid)
    db.execute(f"DELETE FROM church_services WHERE group_id=? AND id NOT IN ({','.join('?' * len(kept)) or 'NULL'})", (group_id, *kept))


def next_service(items, now=None):
    """O próximo culto da agenda semanal, em horário de Brasília: (item, 'hoje'|'amanhã'|nome do dia)."""
    if not items:
        return None
    from zoneinfo import ZoneInfo
    local = datetime.fromtimestamp(now or _now(), ZoneInfo("America/Sao_Paulo"))
    best = None
    for s in items:
        hh, mm = (int(x) for x in s["time"].split(":"))
        ahead = (s["weekday"] - local.weekday()) % 7
        at = local.replace(hour=hh, minute=mm, second=0, microsecond=0) + timedelta(days=ahead)
        if at < local:
            at += timedelta(days=7)
        if best is None or at < best[0]:
            best = (at, s)
    days = (best[0].date() - local.date()).days
    return {"item": best[1], "when": "Hoje" if days == 0 else "Amanhã" if days == 1 else best[1]["day"], "time": best[1]["time"]}


def membership(db, group_id, user):
    if not user:
        return None
    row = db.execute("SELECT * FROM church_members WHERE group_id=? AND user_id=?", (group_id, user["id"])).fetchone()
    return dict(row) if row else None


VISIBLE_SQL = """cm.status='ativo' AND (cm.user_id=? OR cm.visibility='publico'
    OR (cm.visibility IN ('igreja','amigos','publico') AND EXISTS (SELECT 1 FROM church_members x WHERE x.group_id=cm.group_id AND x.user_id=? AND x.status='ativo'))
    OR (cm.visibility='amigos' AND EXISTS (SELECT 1 FROM friend_edges e WHERE e.u=cm.user_id AND e.f=?))
    OR EXISTS (SELECT 1 FROM group_members a WHERE a.group_id=cm.group_id AND a.user_id=? AND a.role IN ('dono','mod')))
    AND NOT EXISTS (SELECT 1 FROM user_blocks k WHERE (k.blocker_id=? AND k.blocked_id=cm.user_id) OR (k.blocker_id=cm.user_id AND k.blocked_id=?))"""


def visible_args(viewer):
    v = viewer["id"] if viewer else -1
    return (v,) * 6


def churches_of(db, user_id, viewer):
    """Igrejas de uma pessoa que quem vê pode ver (a principal primeiro). Perfil privado nunca mostra para quem é de fora."""
    return [dict(r) for r in db.execute(f"""SELECT g.slug, g.name, cm.role, cm.role_title, cm.is_primary, c.city, c.uf FROM church_members cm
                                             JOIN groups g ON g.id=cm.group_id AND g.hidden=0 JOIN church_profiles c ON c.group_id=cm.group_id
                                             WHERE cm.user_id=? AND {VISIBLE_SQL} ORDER BY cm.is_primary DESC, cm.approved_at""",
                                        (user_id, *visible_args(viewer)))]


def _staff(db, g, user):
    return bool(user and (_is_owner(user) or social._staff(social._member(db, g["id"], user))))


def _church(db, slug, code=None):
    g = social._group(db, slug, code)
    c = profile(db, g["id"])
    if c is None:
        abort(404)
    return g, c


def page_context(db, g, user, code=None):
    """O que a página do grupo precisa para mostrar o bloco da igreja (None se o grupo não é igreja)."""
    c = profile(db, g["id"])
    if c is None:
        return None
    mine = membership(db, g["id"], user)
    staff = _staff(db, g, user)
    count = db.execute("SELECT count(*) FROM church_members WHERE group_id=? AND status='ativo'", (g["id"],)).fetchone()[0]
    pending = db.execute("SELECT count(*) FROM church_members WHERE group_id=? AND status='pendente'", (g["id"],)).fetchone()[0] if staff else 0
    leaders = [dict(r) for r in db.execute(f"""SELECT cm.user_id, cm.role, cm.role_title, COALESCE(NULLIF(pr.display_name,''), u.name) AS name, pr.handle, pr.avatar_version AS av
                                               FROM church_members cm JOIN users u ON u.id=cm.user_id AND u.disabled=0 LEFT JOIN user_profiles pr ON pr.user_id=cm.user_id
                                               WHERE cm.group_id=? AND cm.role IN ('pastor','lider') AND {VISIBLE_SQL}
                                               ORDER BY cm.role='pastor' DESC, cm.approved_at LIMIT 8""", (g["id"], *visible_args(user)))]
    links = [dict(r) for r in db.execute("""SELECT g.slug, g.name, g.privacy, d.template FROM church_links l JOIN groups g ON g.id=l.group_id AND g.hidden=0
                                            LEFT JOIN group_details d ON d.group_id=g.id WHERE l.church_id=? AND g.privacy!='secreta' ORDER BY g.name""", (g["id"],))]
    insider = staff or bool(mine and mine["status"] == "ativo")
    items = services(db, g["id"], insiders=insider)
    mine_count = db.execute("SELECT count(*) FROM church_members WHERE user_id=?", (user["id"],)).fetchone()[0] if user else 0
    import events
    import prayer_social
    from prayer import present_count
    live = prayer_social.live_meeting(db, g["id"])
    return {"live": live, "praying": present_count(f"igreja:{g['id']}") if live else 0, "c": c, "mine": mine, "staff": staff, "count": count, "show_count": staff or (mine and mine["status"] == "ativo") or count >= MIN_PUBLIC_COUNT,
            "pending": pending, "leaders": leaders, "links": links, "services": items, "next": next_service(items),
            "invited": bool(code), "full": mine_count >= MAX_CHURCHES and not mine, "map": events._map_attrs(),
            "visibility": VISIBILITY, "roles": ROLES, "consent_version": CONSENT_VERSION,
            "osm": f"https://www.openstreetmap.org/?mlat={c['lat']}&mlon={c['lng']}#map=17/{c['lat']}/{c['lng']}" if c["lat"] is not None else ""}


# ───────── diretório
@bp.get("/comunidade/igrejas")
def church_list():
    social.gate()
    db = get_db()
    user = current_user()
    q = social._text(request.args.get("q"), 60)
    uf = request.args.get("uf") if request.args.get("uf") in UFS else ""
    city = social._text(request.args.get("cidade"), 60)
    sql = """SELECT g.slug, g.name, g.about, c.denomination, c.district, c.city, c.uf, d.icon_media,
             (SELECT count(*) FROM church_members m WHERE m.group_id=g.id AND m.status='ativo') AS members
             FROM church_profiles c JOIN groups g ON g.id=c.group_id AND g.hidden=0 LEFT JOIN group_details d ON d.group_id=g.id
             WHERE c.status!='suspensa'"""
    args = []
    if q:
        sql += " AND (g.name LIKE ? OR c.denomination LIKE ? OR c.name_key LIKE ?)"
        args += [f"%{q}%", f"%{q}%", f"%{key(q)}%"]
    if uf:
        sql += " AND c.uf=?"
        args.append(uf)
    if city:
        sql += " AND c.city_key=?"
        args.append(key(city, False))
    sql += " ORDER BY members DESC, g.name LIMIT 60"
    mine = []
    if user:
        mine = [dict(r) for r in db.execute("""SELECT g.slug, g.name, cm.status, cm.is_primary, c.city, c.uf FROM church_members cm JOIN groups g ON g.id=cm.group_id
                                               JOIN church_profiles c ON c.group_id=g.id WHERE cm.user_id=? ORDER BY cm.is_primary DESC""", (user["id"],))]
    return render_template("church_list.html", rows=[dict(r) for r in db.execute(sql, args)], mine=mine, q=q, uf=uf, city=city, ufs=UFS,
                           section="igrejas", min_count=MIN_PUBLIC_COUNT)


@bp.get("/comunidade/igrejas/parecidas")
def church_similar():
    """Checagem de duplicata do passo 1 (só igrejas, nunca pessoas)."""
    social.gate()
    if not current_user():
        abort(403)
    found = similar(get_db(), request.args.get("nome", ""), request.args.get("cidade", ""), request.args.get("uf", ""))
    return jsonify(results=[{"name": r["name"], "where": " · ".join(x for x in (r["district"], f"{r['city']} ({r['uf']})") if x),
                             "url": url_for("social.group", slug=r["slug"])} for r in found])


# ───────── criar e editar
def _services_from_form(form, allowed_groups=()):
    """Uma linha por horário; todos os campos vêm em listas paralelas (cada linha do formulário tem todos os campos)."""
    def col(name):
        return form.getlist("svc_" + name)
    rows = col("day")
    n = len(rows)
    def at(name, i):
        values = col(name)
        return values[i] if i < len(values) else ""
    out = []
    for i in range(n):
        day, hour = at("day", i), at("time", i)
        if not day.strip() and not hour.strip():
            continue
        if not (day.isdigit() and int(day) < 7):
            raise group_setup.FormError("Escolha o dia de cada culto.", "svc_day")
        if not re.match(r"^([01]\d|2[0-3]):[0-5]\d$", hour or ""):
            raise group_setup.FormError("Informe o horário de cada culto, por exemplo 19:30.", "svc_time")
        stream = at("stream_url", i).strip()
        if stream:
            stream = stream if stream.startswith(("http://", "https://")) else "https://" + stream
            if not re.match(r"^https?://[\w.-]+\.[a-z]{2,}(/\S*)?$", stream, re.I):
                raise group_setup.FormError("O link da transmissão não parece um endereço. Ex.: youtube.com/@suaigreja", "svc_stream_url")
        ministry_group = at("ministry_group", i)
        ministry_group = int(ministry_group) if ministry_group.isdigit() and int(ministry_group) in set(allowed_groups) else None
        sid = at("id", i)
        out.append({"id": int(sid) if sid.isdigit() else None, "weekday": int(day), "time": hour,
                    "kind": at("kind", i) if at("kind", i) in SERVICE_KINDS else "culto", "label": social._text(at("label", i), 60),
                    "description": social._text(at("description", i), 400), "leader": social._text(at("leader", i), 60),
                    "ministry": social._text(at("ministry", i), 60), "ministry_group": ministry_group,
                    "audience": at("audience", i) if at("audience", i) in group_setup.AUDIENCES else "",
                    "place": social._text(at("place", i), 80), "stream_url": stream[:200],
                    "access": at("access", i) if at("access", i) in SERVICE_ACCESS else "aberto"})
    return out[:MAX_SERVICES]


def _profile_from_form(form, current=None):
    c = dict(current or {})
    c["denomination"] = social._text(form.get("denomination"), 60)
    c["district"] = social._text(form.get("district"), 60)
    c["address"] = social._text(form.get("address"), 160)
    c["accessibility"] = social._text(form.get("accessibility"), 160)
    try:
        lat, lng = float(form.get("lat") or "x"), float(form.get("lng") or "x")
        c["lat"], c["lng"] = (lat, lng) if -90 <= lat <= 90 and -180 <= lng <= 180 else (None, None)
    except ValueError:
        c["lat"], c["lng"] = None, None
    c["join_policy"] = form.get("join_policy") if form.get("join_policy") in JOIN_POLICIES else "aprovacao"
    c["members_list"] = form.get("members_list") if form.get("members_list") in MEMBERS_LIST else "membros"
    return c


def _render_form(v, d, c, svcs, editing=None, similar_rows=(), errors=None, status=200):
    import events
    return render_template("church_form.html", v=v, d=d, c=c, svcs=svcs, editing=editing, similar=similar_rows, errors=errors or {},
                           ufs=UFS, denominations=DENOMINATIONS, kinds=SERVICE_KINDS, weekdays=WEEKDAYS, policies=JOIN_POLICIES,
                           lists=MEMBERS_LIST, map=events._map_attrs(), cover_hint=social.COVER_HINT, icon_hint=social.ICON_HINT,
                           max_photo_bytes=social.MAX_PHOTO_BYTES, max_services=MAX_SERVICES, section="igrejas",
                           rule_groups=group_setup.RULE_GROUPS, max_custom=group_setup.MAX_CUSTOM_RULES,
                           audiences=group_setup.AUDIENCES, access=SERVICE_ACCESS, ministries=[]), status


EMPTY = {"denomination": "", "district": "", "city": "", "uf": "", "address": "", "lat": None, "lng": None, "accessibility": "",
         "join_policy": "aprovacao", "members_list": "membros"}


def _raw_services(form):
    """Os horários como foram digitados, para o formulário voltar com eles quando algum tiver erro."""
    names = ("day", "time", "kind", "label", "description", "leader", "ministry", "ministry_group", "audience", "place", "stream_url", "access", "id")
    cols = {n: form.getlist("svc_" + n) for n in names}
    out = []
    for i in range(len(cols["day"])):
        row = {n: (cols[n][i] if i < len(cols[n]) else "") for n in names}
        day = row.pop("day")
        row["weekday"] = int(day) if day.isdigit() and int(day) < 7 else None
        row["id"] = None
        row["ministry_group"] = None
        out.append(row)
    return out[:MAX_SERVICES]


def _church_check(db, form, user, d=None):
    """Confere o cadastro inteiro e devolve (v, d, c, svcs, erros, parecidas) sem gravar nada.

    Os erros vêm todos juntos, {campo: mensagem}, e os valores voltam como foram digitados: o mesmo código serve ao
    envio final e à conferência de cada passo (/comunidade/igrejas/validar), então nada se perde e o erro aparece no passo dele."""
    errors = {}
    v = {"kind": "pagina", "name": social._text(form.get("name"), 80), "about": social._text(form.get("about"), 1200)}
    c = _profile_from_form(form, EMPTY)
    c["city"] = social._text(form.get("city"), 60)
    c["uf"] = form.get("uf") if form.get("uf") in UFS else ""
    try:
        svcs = _services_from_form(form)
    except group_setup.FormError as problem:
        errors[problem.field] = str(problem)
        svcs = _raw_services(form)
    d = group_setup.from_form(form, "pagina", d or dict(group_setup.DEFAULTS), errors=errors)
    if len(v["name"]) < 3:
        errors["name"] = "Dê o nome da igreja (pelo menos 3 letras)."
    if not c["city"]:
        errors["city"] = "Informe a cidade da igreja."
    if not c["uf"]:
        errors["uf"] = "Escolha o estado."
    found = []
    if "name" not in errors and c["city"] and c["uf"]:
        if db.execute("SELECT 1 FROM church_profiles WHERE uf=? AND city_key=? AND name_key=? AND district_key=?",
                      (c["uf"], key(c["city"], False), key(v["name"]), key(c["district"], False))).fetchone():
            errors["district"] = "Essa igreja já está cadastrada nesta cidade. Se for outra congregação, informe o bairro."
        found = similar(db, v["name"], c["city"], c["uf"])
        if found and not form.get("confirmar") and "district" not in errors:
            errors["confirmar"] = "Encontramos igrejas parecidas nesta cidade. Se não for nenhuma delas, marque esta opção."
    if db.execute("SELECT count(*) FROM church_profiles WHERE created_by=? AND created>?", (user["id"], _now() - 86400)).fetchone()[0] >= CHURCHES_PER_DAY:
        errors.setdefault("name", "Você já cadastrou igrejas demais hoje. Tente amanhã.")
    return v, d, c, svcs, errors, found


@bp.post("/comunidade/igrejas/validar")
@login_required
def validate_church():
    """Conferência de cada passo do cadastro: mesmas regras do envio, sem gravar."""
    social.gate()
    errors = _church_check(get_db(), request.form, current_user())[4]
    return jsonify(errors=errors)


@bp.route("/comunidade/igrejas/nova", methods=["GET", "POST"])
@login_required
def new_church():
    social.gate()
    db = get_db()
    user = current_user()
    v = {"kind": "pagina", "name": social._text(request.args.get("nome"), 80), "about": ""}
    d = dict(group_setup.DEFAULTS, rules=["respeito", "oracao_fica", "fotos", "criancas"])
    c = dict(EMPTY, city=social._text(request.args.get("cidade"), 60), uf=request.args.get("uf") if request.args.get("uf") in UFS else "")
    svcs = [{"weekday": 6, "time": "19:00", "kind": "culto", "label": ""}]
    if request.method == "POST":
        form = request.form
        v, d, c, svcs, errors, found = _church_check(db, form, user, d)
        if errors:
            if found and set(errors) == {"confirmar"}:
                flash("Encontramos igrejas parecidas na mesma cidade. Confira antes de criar.")
                return _render_form(v, d, c, svcs, similar_rows=found, errors=errors, status=409)
            return _render_form(v, d, c, svcs, similar_rows=found, errors=errors, status=400)
        name_key, city_key, district_key = key(v["name"]), key(c["city"], False), key(c["district"], False)
        try:
            slug = social._slug(f"{v['name']} {c['city']}")
            if db.execute("SELECT 1 FROM groups WHERE slug=?", (slug,)).fetchone():
                slug = f"{slug}-{secrets.randbelow(9000) + 1000}"
            now = _now()
            with db:
                social._save_group_media(db, user["id"], d)
                cur = db.execute("INSERT INTO groups(kind,slug,name,about,owner_id,created,privacy,invite_code) VALUES('pagina',?,?,?,?,?,'publica',?)",
                                 (slug, v["name"], v["about"], user["id"], now, secrets.token_urlsafe(9)))
                gid = cur.lastrowid
                db.execute("INSERT INTO group_members(group_id,user_id,role,created) VALUES(?,?,'dono',?)", (gid, user["id"], now))
                d["category"] = "igreja"
                d["post_mode"] = "todos"          # membros confirmados publicam direto (a igreja muda isso depois)
                group_setup.save(db, gid, d)
                db.execute("""INSERT INTO church_profiles(group_id,name_key,denomination,district,district_key,city,city_key,uf,address,lat,lng,accessibility,
                              join_policy,members_list,created_by,created) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                           (gid, name_key, c["denomination"], c["district"], district_key, c["city"], city_key, c["uf"], c["address"], c["lat"], c["lng"],
                            c["accessibility"], c["join_policy"], c["members_list"], user["id"], now))
                save_services(db, gid, [dict(x, id=None) for x in svcs])
        except ValueError as problem:          # imagem inválida (a única coisa que só dá para conferir no envio)
            field = getattr(problem, "field", "") or "capa"
            return _render_form(v, d, c, svcs, errors={field: str(problem)}, status=400)
        social.profile_for(db, user)
        flash("Igreja criada. Agora convide a sua igreja pelo link ou pelo QR code.")
        return redirect(url_for("social.church_invite", slug=slug), code=303)
    return _render_form(v, d, c, svcs)


@bp.route("/comunidade/g/<slug>/igreja/editar", methods=["GET", "POST"])
@login_required
def edit_church(slug):
    """Dados próprios da igreja: endereço e mapa, cultos, entrada de membros, células e ministérios ligados.
    Nome, cidade e estado ficam fixos (mudar quebraria a checagem de duplicatas); o resto da página é editado em Editar."""
    social.gate()
    db = get_db()
    user = current_user()
    g, c = _church(db, slug)
    if not _staff(db, g, user):
        abort(403)
    svcs = services(db, g["id"])
    mine = [dict(r) for r in db.execute("""SELECT g.id, g.name, g.slug FROM group_members m JOIN groups g ON g.id=m.group_id AND g.hidden=0
                                           WHERE m.user_id=? AND m.role IN ('dono','mod') AND g.kind='comunidade' ORDER BY g.name""", (user["id"],))]
    linked = {r["group_id"] for r in db.execute("SELECT group_id FROM church_links WHERE church_id=?", (g["id"],))}
    links_for_form = linked_groups(db, g["id"])
    if request.method == "POST":
        try:
            new = _profile_from_form(request.form, c)
            new_svcs = _services_from_form(request.form, [x["id"] for x in links_for_form])
            with db:
                db.execute("""UPDATE church_profiles SET denomination=?, district=?, district_key=?, address=?, lat=?, lng=?, accessibility=?,
                              join_policy=?, members_list=? WHERE group_id=?""",
                           (new["denomination"], new["district"], key(new["district"], False), new["address"], new["lat"], new["lng"],
                            new["accessibility"], new["join_policy"], new["members_list"], g["id"]))
                save_services(db, g["id"], new_svcs)
                if request.form.get("post_mode") in group_setup.POST_MODES:
                    details = group_setup.load(db, g["id"])
                    details["post_mode"] = request.form["post_mode"]
                    group_setup.save(db, g["id"], details)
                chosen = {int(x) for x in request.form.getlist("ligar") if x.isdigit()} & {x["id"] for x in mine}
                for gid in {x["id"] for x in mine}:
                    if gid in chosen:
                        db.execute("INSERT OR IGNORE INTO church_links(church_id,group_id,created) VALUES(?,?,?)", (g["id"], gid, _now()))
                    else:
                        db.execute("DELETE FROM church_links WHERE church_id=? AND group_id=?", (g["id"], gid))
        except ValueError as problem:
            flash(str(problem))
            return redirect(url_for("social.edit_church", slug=slug), code=303)
        flash("Dados da igreja salvos.")
        return redirect(url_for("social.group", slug=slug), code=303)
    import events
    return render_template("church_edit.html", grp=g, c=c, svcs=svcs, mine=mine, linked=linked, kinds=SERVICE_KINDS, weekdays=WEEKDAYS,
                           policies=JOIN_POLICIES, lists=MEMBERS_LIST, denominations=DENOMINATIONS, map=events._map_attrs(),
                           max_services=MAX_SERVICES, section="igrejas", audiences=group_setup.AUDIENCES, access=SERVICE_ACCESS,
                           ministries=links_for_form, post_modes=CHURCH_POST_MODES, post_mode=group_setup.load(db, g["id"])["post_mode"])


# ───────── vínculo de membro
def _set_primary(db, user_id, group_id):
    db.execute("UPDATE church_members SET is_primary=0 WHERE user_id=?", (user_id,))
    db.execute("UPDATE church_members SET is_primary=1 WHERE user_id=? AND group_id=?", (user_id, group_id))


@bp.post("/comunidade/g/<slug>/igreja/entrar")
@login_required
def join_church(slug):
    social.gate()
    db = get_db()
    user = current_user()
    g, c = _church(db, slug, request.form.get("convite") or None)
    back = url_for("social.group", slug=slug)
    if c["status"] == "suspensa":
        abort(404)
    if membership(db, g["id"], user):
        return redirect(back, code=303)
    if not request.form.get("consentimento"):
        flash("Para registrar que você é membro, marque a autorização. A filiação religiosa é um dado protegido por lei.")
        return redirect(back + "#igreja", code=303)
    if db.execute("SELECT count(*) FROM church_members WHERE user_id=?", (user["id"],)).fetchone()[0] >= MAX_CHURCHES:
        flash(f"Você pode ser membro de até {MAX_CHURCHES} igrejas. Saia de uma antes.")
        return redirect(back, code=303)
    visibility = request.form.get("visibilidade") if request.form.get("visibilidade") in VISIBILITY else "igreja"
    # convite da própria igreja (link ou QR do culto) dispensa aprovação: quem tem o link recebeu da igreja
    code = request.form.get("convite") or ""
    invited = bool(code and g["invite_code"] and secrets.compare_digest(code, g["invite_code"]))
    status = "ativo" if c["join_policy"] == "aberta" or invited else "pendente"
    now = _now()
    first = db.execute("SELECT count(*) FROM church_members WHERE user_id=?", (user["id"],)).fetchone()[0] == 0
    with db:
        db.execute("""INSERT INTO church_members(group_id,user_id,status,visibility,consent_version,consent_at,requested_at,approved_at)
                      VALUES(?,?,?,?,?,?,?,?)""", (g["id"], user["id"], status, visibility, CONSENT_VERSION, now, now, now if status == "ativo" else None))
        if first or request.form.get("principal"):
            _set_primary(db, user["id"], g["id"])
        db.execute("INSERT OR IGNORE INTO group_members(group_id,user_id,role,created) VALUES(?,?,'membro',?)", (g["id"], user["id"], now))
        if status == "pendente":
            for r in db.execute("SELECT user_id FROM group_members WHERE group_id=? AND role IN ('dono','mod')", (g["id"],)).fetchall():
                friends.notify(db, r["user_id"], "igreja_pedido", user["id"], g["id"])
    flash("Pronto, você é membro." if status == "ativo" else "Pedido enviado. A equipe da igreja confirma em breve.")
    return redirect(back, code=303)


@bp.post("/comunidade/g/<slug>/igreja/sair")
@login_required
def leave_church(slug):
    social.gate()
    db = get_db()
    user = current_user()
    g, _ = _church(db, slug)
    mine = membership(db, g["id"], user)
    if mine:
        with db:
            db.execute("DELETE FROM church_members WHERE group_id=? AND user_id=?", (g["id"], user["id"]))
            if mine["is_primary"]:
                other = db.execute("SELECT group_id FROM church_members WHERE user_id=? ORDER BY status='ativo' DESC, requested_at LIMIT 1", (user["id"],)).fetchone()
                if other:
                    _set_primary(db, user["id"], other["group_id"])
        flash("Vínculo apagado. Você continua seguindo a página; para parar, use Seguindo.")
    return redirect(url_for("social.group", slug=slug), code=303)


@bp.post("/comunidade/g/<slug>/igreja/vinculo")
@login_required
def church_link_prefs(slug):
    social.gate()
    db = get_db()
    user = current_user()
    g, _ = _church(db, slug)
    if not membership(db, g["id"], user):
        abort(404)
    with db:
        if request.form.get("visibilidade") in VISIBILITY:
            db.execute("UPDATE church_members SET visibility=? WHERE group_id=? AND user_id=?", (request.form["visibilidade"], g["id"], user["id"]))
        if request.form.get("principal"):
            _set_primary(db, user["id"], g["id"])
    flash("Preferências do vínculo salvas.")
    return redirect(url_for("social.group", slug=slug) + "#igreja", code=303)


@bp.get("/comunidade/g/<slug>/igreja/membros")
def church_members(slug):
    """Equipe: todos, pendentes primeiro. Membros: a lista se a igreja deixar, cada pessoa conforme a privacidade dela."""
    social.gate()
    db = get_db()
    user = current_user()
    g, c = _church(db, slug)
    staff = _staff(db, g, user)
    mine = membership(db, g["id"], user)
    if not staff and not (mine and mine["status"] == "ativo" and c["members_list"] == "membros"):
        abort(404)
    person = """SELECT cm.*, COALESCE(NULLIF(pr.display_name,''), u.name) AS name, pr.handle, pr.avatar_version AS av FROM church_members cm
                JOIN users u ON u.id=cm.user_id AND u.disabled=0 LEFT JOIN user_profiles pr ON pr.user_id=cm.user_id WHERE cm.group_id=?"""
    pending = [dict(r) for r in db.execute(person + " AND cm.status='pendente' ORDER BY cm.requested_at", (g["id"],))] if staff else []
    if staff:
        rows = db.execute(person + " AND cm.status='ativo' ORDER BY cm.role='pastor' DESC, cm.role='lider' DESC, name LIMIT 500", (g["id"],))
    else:
        rows = db.execute(person + f" AND {VISIBLE_SQL} ORDER BY cm.role='pastor' DESC, cm.role='lider' DESC, name LIMIT 500", (g["id"], *visible_args(user)))
    team = {r["user_id"] for r in db.execute("SELECT user_id FROM group_members WHERE group_id=? AND role IN ('dono','mod')", (g["id"],))}
    return render_template("church_members.html", grp=g, c=c, staff=staff, pending=pending, rows=[dict(r) for r in rows], roles=ROLES, team=team,
                           visibility=VISIBILITY, section="igrejas")


@bp.post("/comunidade/g/<slug>/igreja/membros/<int:user_id>")
@login_required
def church_member_action(slug, user_id):
    social.gate()
    db = get_db()
    user = current_user()
    g, _ = _church(db, slug)
    if not _staff(db, g, user) or user_id == user["id"]:
        abort(403)
    row = db.execute("SELECT * FROM church_members WHERE group_id=? AND user_id=?", (g["id"], user_id)).fetchone()
    if row is None:
        abort(404)
    action = request.form.get("acao")
    now = _now()
    with db:
        if action == "aprovar" and row["status"] == "pendente":
            db.execute("UPDATE church_members SET status='ativo', approved_at=?, approved_by=? WHERE group_id=? AND user_id=?", (now, user["id"], g["id"], user_id))
            friends.notify(db, user_id, "igreja_aceito", user["id"], g["id"])
        elif action in ("recusar", "remover"):
            if user_id == g["owner_id"]:
                abort(403)
            db.execute("DELETE FROM church_members WHERE group_id=? AND user_id=?", (g["id"], user_id))     # sem histórico: dado sensível
        elif action == "cargo" and row["status"] == "ativo":
            role = request.form.get("cargo") if request.form.get("cargo") in ROLES else "membro"
            db.execute("UPDATE church_members SET role=?, role_title=? WHERE group_id=? AND user_id=?",
                       (role, social._text(request.form.get("titulo"), 40), g["id"], user_id))
            if request.form.get("admin") and g["owner_id"] == user["id"]:
                db.execute("""INSERT INTO group_members(group_id,user_id,role,created) VALUES(?,?,'mod',?)
                              ON CONFLICT(group_id,user_id) DO UPDATE SET role=CASE WHEN role='dono' THEN 'dono' ELSE 'mod' END""", (g["id"], user_id, now))
            if role != "membro":
                friends.notify(db, user_id, "igreja_cargo", user["id"], g["id"])
        else:
            abort(400)
    return redirect(url_for("social.church_members", slug=slug), code=303)


# ───────── convite em massa: link e QR para o culto
def invite_url(g):
    return url_for("social.group", slug=g["slug"], convite=g["invite_code"], _external=True)


@bp.get("/comunidade/g/<slug>/igreja/convite")
@login_required
def church_invite(slug):
    social.gate()
    db = get_db()
    user = current_user()
    g, c = _church(db, slug)
    if not _staff(db, g, user):
        # Quem recebeu o endereço desta tela (e não o link do convite) cai na página da igreja, com o caminho para entrar.
        flash("Esta tela é da equipe da igreja. Para participar, use o botão “Sou membro desta igreja” abaixo.")
        return redirect(url_for("social.group", slug=slug) + "#igreja", code=303)
    if not g["invite_code"]:
        with db:
            db.execute("UPDATE groups SET invite_code=? WHERE id=?", (secrets.token_urlsafe(9), g["id"]))
        g = social._group(db, slug)
    link = invite_url(g)
    whatsapp = f"Nossa igreja está na Bíblia de Bolso. Entre por aqui para acompanhar avisos, cultos e pedidos de oração: {link}"
    return render_template("church_invite.html", grp=g, c=c, link=link, whatsapp=whatsapp, qr=_qr_svg(link), section="igrejas",
                           next=next_service(services(db, g["id"], insiders=False)))


def _qr_svg(text):
    try:
        import segno
    except ImportError:
        return ""
    out = io.BytesIO()
    qr = segno.make(text, error="m")
    qr.save(out, kind="svg", scale=8, border=4, dark="#1d2a22", light="#ffffff", xmldecl=False, svgns=True,
            title="QR code do convite", nl=False)
    # Sem viewBox o navegador corta o desenho quando o CSS encolhe o SVG; com ele, o QR escala inteiro.
    side = qr.symbol_size(scale=8, border=4)[0]
    size = f'width="{side}" height="{side}"'
    return out.getvalue().decode().replace(size, f'{size} viewBox="0 0 {side} {side}"', 1)


@bp.get("/comunidade/g/<slug>/igreja/qr.svg")
@login_required
def church_qr(slug):
    social.gate()
    db = get_db()
    g, _ = _church(db, slug)
    if not _staff(db, g, current_user()):
        return redirect(url_for("social.group", slug=slug) + "#igreja", code=303)
    svg = _qr_svg(invite_url(g))
    if not svg:
        abort(404)
    return Response(svg, mimetype="image/svg+xml", headers={"Content-Disposition": f'attachment; filename="convite-{slug}.svg"',
                                                             "Cache-Control": "private, no-store"})


# ───────── texto livre antigo do perfil → sugestão de associar
def suggestions_for_text(db, user_id):
    """O campo livre 'igreja' do perfil vira sugestão: igrejas com nome parecido (na cidade do perfil, se houver)."""
    row = db.execute("SELECT church, city FROM user_profiles WHERE user_id=?", (user_id,)).fetchone()
    if not row or not (row["church"] or "").strip():
        return []
    have = {r["group_id"] for r in db.execute("SELECT group_id FROM church_members WHERE user_id=?", (user_id,))}
    words = [w for w in key(row["church"]).split("-") if len(w) >= 3]
    if not words:
        return []
    sql = """SELECT g.id, g.slug, g.name, c.city, c.uf FROM church_profiles c JOIN groups g ON g.id=c.group_id AND g.hidden=0
             WHERE c.status!='suspensa' AND (""" + " OR ".join("c.name_key LIKE ?" for _ in words) + ")"
    args = [f"%{w}%" for w in words]
    if row["city"]:
        city = key(row["city"].split("(")[0].split("/")[0].split(",")[0], False)
        sql += " ORDER BY c.city_key=? DESC"
        args.append(city)
    sql += " LIMIT 5"
    return [dict(r) for r in db.execute(sql, args) if r["id"] not in have][:3]


# ───────── cada reunião da agenda tem a própria página (e um .ics para o calendário do celular)
def _service_or_404(db, g, sid, user):
    mine = membership(db, g["id"], user)
    insider = _staff(db, g, user) or bool(mine and mine["status"] == "ativo")
    item = next((x for x in services(db, g["id"], insiders=insider) if x["id"] == sid), None)
    if item is None:
        abort(404)
    return item, insider


def _next_date(item, now=None):
    from datetime import datetime, timedelta
    from events import BRT
    now = now or datetime.now(BRT)
    hour, minute = map(int, item["time"].split(":"))
    for ahead in range(0, 8):
        day = (now + timedelta(days=ahead)).replace(hour=hour, minute=minute, second=0, microsecond=0)
        if day.weekday() == item["weekday"] and day > now:
            return day
    return None


@bp.get("/comunidade/g/<slug>/igreja/culto/<int:sid>")
def church_service(slug, sid):
    social.gate()
    db = get_db()
    user = current_user()
    g, c = _church(db, slug)
    item, insider = _service_or_404(db, g, sid, user)
    when = _next_date(item)
    return render_template("church_service.html", grp=g, c=c, s=item, when=when, insider=insider, section="igrejas",
                           others=[x for x in services(db, g["id"], insiders=insider) if x["id"] != sid][:6],
                           months=("jan", "fev", "mar", "abr", "mai", "jun", "jul", "ago", "set", "out", "nov", "dez"))


@bp.get("/comunidade/g/<slug>/igreja/culto/<int:sid>.ics")
def church_service_ics(slug, sid):
    """Evento semanal recorrente para importar no calendário (RRULE semanal no fuso de Brasília)."""
    social.gate()
    db = get_db()
    g, c = _church(db, slug)
    item, _ = _service_or_404(db, g, sid, current_user())
    when = _next_date(item)
    if when is None:
        abort(404)
    def esc(text):
        return (text or "").replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")
    days = ("MO", "TU", "WE", "TH", "FR", "SA", "SU")
    place = item["place"] or ", ".join(x for x in (c["address"], c["district"], f"{c['city']} ({c['uf']})") if x)
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Biblia de Bolso//Igrejas//PT", "BEGIN:VEVENT",
             f"UID:culto-{item['id']}@bibliadebolso.com", f"DTSTAMP:{time.strftime('%Y%m%dT%H%M%SZ', time.gmtime())}",
             f"DTSTART;TZID=America/Sao_Paulo:{when.strftime('%Y%m%dT%H%M00')}", "DURATION:PT2H",
             f"RRULE:FREQ=WEEKLY;BYDAY={days[item['weekday']]}",
             f"SUMMARY:{esc(item['name'] + ' · ' + g['name'])}", f"LOCATION:{esc(place)}",
             f"DESCRIPTION:{esc(item['description'])}", f"URL:{url_for('social.church_service', slug=slug, sid=sid, _external=True)}",
             "END:VEVENT", "END:VCALENDAR"]
    return Response("\r\n".join(lines) + "\r\n", mimetype="text/calendar",
                    headers={"Content-Disposition": f'attachment; filename="{slug}-{sid}.ics"'})
