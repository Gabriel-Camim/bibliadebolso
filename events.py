"""Eventos cristãos com mapa visual (MapLibre + OpenStreetMap).

Qualquer conta cria evento. Privacidade do local: o organizador escolhe entre mostrar o endereço a todos ou só a quem
confirmar presença; nesse segundo caso o pino público é arredondado (cerca de 1 km) e só o bairro/cidade aparece.
A localização de quem visita o mapa nunca é enviada nem guardada: "Perto de mim" só centraliza o mapa no navegador.
"""
import math
import os
import re
import threading
import time
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import requests
from flask import Blueprint, abort, current_app, flash, jsonify, redirect, render_template, request, url_for

from accounts import _is_owner, current_user, login_required
from community import gate, report, REPORT_REASONS
from core import get_db

bp = Blueprint("events", __name__)

BRT = ZoneInfo("America/Sao_Paulo")
CATEGORIES = {"culto": "Culto ou missa", "estudo": "Estudo bíblico", "oracao": "Oração", "jovens": "Jovens", "familia": "Família",
              "voluntariado": "Voluntariado", "musica": "Música e louvor", "outro": "Outro"}
OPENFREEMAP = "https://tiles.openfreemap.org/styles/liberty"
_DOW = ["seg", "ter", "qua", "qui", "sex", "sáb", "dom"]
_MON = ["jan", "fev", "mar", "abr", "mai", "jun", "jul", "ago", "set", "out", "nov", "dez"]
MAX_PER_DAY = 5
DEFAULT_LEN = 3 * 3600


def init_events(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS events (
            id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            title TEXT NOT NULL, description TEXT NOT NULL DEFAULT '', category TEXT NOT NULL DEFAULT 'outro',
            starts_at INTEGER NOT NULL, ends_at INTEGER, place TEXT NOT NULL DEFAULT '', address TEXT NOT NULL DEFAULT '',
            lat REAL NOT NULL, lng REAL NOT NULL, exact INTEGER NOT NULL DEFAULT 1, capacity INTEGER,
            created INTEGER NOT NULL, cancelled INTEGER NOT NULL DEFAULT 0, hidden INTEGER NOT NULL DEFAULT 0,
            online INTEGER NOT NULL DEFAULT 0, live_ref TEXT NOT NULL DEFAULT '', live_on INTEGER NOT NULL DEFAULT 0
        );
        CREATE INDEX IF NOT EXISTS events_when ON events(hidden, cancelled, starts_at);
        CREATE INDEX IF NOT EXISTS events_owner ON events(user_id, created);
        CREATE TABLE IF NOT EXISTS event_rsvps (
            event_id INTEGER NOT NULL REFERENCES events(id) ON DELETE CASCADE, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            status TEXT NOT NULL DEFAULT 'vou', created INTEGER NOT NULL, PRIMARY KEY(event_id, user_id)
        );
    """)
    have = {r["name"] for r in db.execute("PRAGMA table_info(events)")}
    for column, ddl in (("online", "INTEGER NOT NULL DEFAULT 0"), ("live_ref", "TEXT NOT NULL DEFAULT ''"), ("live_on", "INTEGER NOT NULL DEFAULT 0")):
        if column not in have:
            db.execute(f"ALTER TABLE events ADD COLUMN {column} {ddl}")


def _now():
    return int(time.time())


def quando(ts):
    d = datetime.fromtimestamp(int(ts), BRT)
    hour = f"{d.hour}h{d.minute:02d}" if d.minute else f"{d.hour}h"
    return f"{_DOW[d.weekday()]}, {d.day} {_MON[d.month - 1]} · {hour}"


def _clean(text, limit):
    return re.sub(r"[ \t]+", " ", re.sub(r"[\x00-\x08\x0b-\x1f]", "", text or "")).strip()[:limit]


def _attribution():
    return current_app.config.get("MAP_ATTRIBUTION") or os.getenv("MAP_ATTRIBUTION") or "© colaboradores do OpenStreetMap"


def _map_attrs():
    """Padrão: estilo vetorial do OpenFreeMap (sem chave, feito para MapLibre). MAP_TILE_URL troca por tiles raster (MapTiler, Stadia…).
    O OpenStreetMap público exige Referer e o site usa Referrer-Policy same-origin, então ele bloqueia (403)."""
    raster = current_app.config.get("MAP_TILE_URL") or os.getenv("MAP_TILE_URL")
    style = "" if raster else (current_app.config.get("MAP_STYLE_URL") or os.getenv("MAP_STYLE_URL") or OPENFREEMAP)
    return {"style": style, "tiles": raster or "", "attribution": _attribution()}


def _end(row):
    return row["ends_at"] or row["starts_at"] + DEFAULT_LEN


def _can_see_place(event, user, going):
    return bool(event["exact"]) or going or (user is not None and (user["id"] == event["user_id"] or _is_owner(user)))


def _public_point(event, see):
    if see:
        return event["lat"], event["lng"]
    return round(event["lat"], 2), round(event["lng"], 2)       # ≈ 1 km: mostra a região, não a porta


def _pin(event, see, going_count):
    lat, lng = _public_point(event, see)
    return {"id": event["id"], "title": event["title"], "cat": event["category"], "lat": lat, "lng": lng, "online": bool(event["online"]),
            "when": quando(event["starts_at"]), "place": event["place"], "going": going_count,
            "url": url_for("events.detail", event_id=event["id"])}


_SELECT = """SELECT e.*, u.name AS organizer, (SELECT count(*) FROM event_rsvps r WHERE r.event_id=e.id AND r.status='vou') AS going
             FROM events e JOIN users u ON u.id=e.user_id"""


def _window(name):
    now = datetime.now(BRT)
    start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    days = {"hoje": 1, "semana": 7, "mes": 31}.get(name)
    return int((start + timedelta(days=days)).timestamp()) if days else None


def _upcoming(db, args):
    sql = _SELECT + " WHERE e.hidden=0 AND e.cancelled=0 AND coalesce(e.ends_at, e.starts_at+?) >= ?"
    params = [DEFAULT_LEN, _now()]
    category = args.get("cat", "")
    if category in CATEGORIES:
        sql += " AND e.category=?"
        params.append(category)
    limit_ts = _window(args.get("quando", ""))
    if limit_ts:
        sql += " AND e.starts_at < ?"
        params.append(limit_ts)
    try:
        w, s, e, n = (float(args[k]) for k in ("w", "s", "e", "n"))
        if all(map(math.isfinite, (w, s, e, n))):
            sql += " AND (e.online=1 OR (e.lat BETWEEN ? AND ?"
            params += [min(s, n), max(s, n)]
            sql += (" AND e.lng BETWEEN ? AND ?))" if w <= e else " AND (e.lng >= ? OR e.lng <= ?)))")
            params += [w, e]
    except (KeyError, ValueError):
        pass
    mode = args.get("modo", "")
    if mode == "online":
        sql += " AND e.online=1"
    elif mode == "presencial":
        sql += " AND e.online=0"
    sql += " ORDER BY e.starts_at LIMIT 200"
    return db.execute(sql, params).fetchall()


def _going_ids(db, user, ids):
    if not user or not ids:
        return set()
    marks = ",".join("?" * len(ids))
    return {r["event_id"] for r in db.execute(f"SELECT event_id FROM event_rsvps WHERE user_id=? AND status='vou' AND event_id IN ({marks})",
                                              (user["id"], *ids))}


@bp.get("/eventos")
def index():
    gate()
    db = get_db()
    rows = _upcoming(db, request.args)
    return render_template("events.html", mode=request.args.get("modo", ""), events=rows, categories=CATEGORIES, quando=quando, cat=request.args.get("cat", ""),
                           when=request.args.get("quando", ""), map=_map_attrs())


@bp.get("/eventos/dados")
def data():
    gate()
    db = get_db()
    user = current_user()
    rows = _upcoming(db, request.args)
    mine = _going_ids(db, user, [r["id"] for r in rows])
    pins = [_pin(r, _can_see_place(r, user, r["id"] in mine), r["going"]) for r in rows]
    # Evento online não tem pino: entra só na lista, para quem filtra por região também ver as aulas e cultos pela internet.
    return jsonify(pins=[p for p in pins if not p["online"]], online=[p for p in pins if p["online"]])


def _form_values(form):
    return {k: form.get(k, "") for k in ("title", "description", "category", "date", "time", "end_time", "place", "address", "lat", "lng",
                                         "capacity", "privacy", "mode", "live_url")}


def _validate(form, editing=False):
    """Devolve (campos, erro). Datas e horas são de Brasília."""
    title = _clean(form.get("title"), 90)
    if len(title) < 4:
        return None, "Dê um título ao evento (pelo menos 4 letras)."
    category = form.get("category") if form.get("category") in CATEGORIES else "outro"
    try:
        starts = datetime.strptime(f"{form.get('date', '')} {form.get('time', '')}", "%Y-%m-%d %H:%M").replace(tzinfo=BRT)
    except ValueError:
        return None, "Informe a data e o horário de início."
    start_ts = int(starts.timestamp())
    if not editing and start_ts < _now() - 3600:
        return None, "A data do evento já passou."
    if start_ts > _now() + 400 * 86400:
        return None, "Só é possível criar eventos para os próximos 12 meses."
    end_ts = None
    if form.get("end_time"):
        try:
            end = datetime.strptime(f"{form.get('date')} {form.get('end_time')}", "%Y-%m-%d %H:%M").replace(tzinfo=BRT)
        except ValueError:
            return None, "O horário de término não é válido."
        end_ts = int(end.timestamp())
        if end_ts <= start_ts:
            end_ts += 86400                # termina depois da meia-noite
    online = form.get("mode") == "online"
    live_ref = ""
    if form.get("live_url", "").strip():
        try:
            live_ref = _live_ref(form["live_url"])
        except ValueError as error:
            return None, str(error)
    if online:
        lat = lng = 0.0
        place = "Online"
    else:
        try:
            lat, lng = float(form.get("lat", "")), float(form.get("lng", ""))
        except ValueError:
            return None, "Marque o local do evento no mapa."
        if not (math.isfinite(lat) and math.isfinite(lng) and -90 <= lat <= 90 and -180 <= lng <= 180):
            return None, "O local marcado no mapa não é válido."
        place = _clean(form.get("place"), 80)
        if not place:
            return None, "Informe o bairro e a cidade (aparece para todos)."
    capacity = None
    if form.get("capacity", "").strip():
        if not form["capacity"].strip().isdigit() or not (1 <= int(form["capacity"]) <= 100000):
            return None, "O limite de vagas deve ser um número entre 1 e 100000."
        capacity = int(form["capacity"])
    return {"title": title, "description": _clean(form.get("description"), 2000), "category": category, "starts_at": start_ts,
            "ends_at": end_ts, "place": place, "address": "" if online else _clean(form.get("address"), 160), "lat": round(lat, 6), "lng": round(lng, 6),
            "exact": 0 if (form.get("privacy") == "confirmados" and not online) else 1, "capacity": capacity, "online": int(online), "live_ref": live_ref}, None


def _live_ref(url):
    """Só YouTube e Vimeo (os mesmos players do site). A transmissão em si roda no provedor; aqui entra o link."""
    from shop import video_ref
    ref = video_ref(url)
    if not ref.startswith(("video:yt:", "video:vi:")):
        raise ValueError("Para transmissão ao vivo use um link do YouTube ou do Vimeo.")
    return ref


def _live_url(ref):
    return {"video:yt:": "https://youtu.be/", "video:vi:": "https://vimeo.com/"}.get(ref[:9], "") + ref[9:] if ref else ""


def _blank():
    tomorrow = datetime.now(BRT) + timedelta(days=1)
    return {"title": "", "description": "", "category": "culto", "date": tomorrow.strftime("%Y-%m-%d"), "time": "19:00", "end_time": "",
            "place": "", "address": "", "lat": "", "lng": "", "capacity": "", "privacy": "todos", "mode": "presencial", "live_url": ""}


@bp.route("/eventos/novo", methods=["GET", "POST"])
@login_required
def create():
    gate()
    user = current_user()
    db = get_db()
    if user["disabled"]:
        abort(403)
    values = _blank()
    if request.method == "POST":
        values = _form_values(request.form)
        recent = db.execute("SELECT count(*) AS n FROM events WHERE user_id=? AND created>?", (user["id"], _now() - 86400)).fetchone()["n"]
        fields, error = _validate(request.form)
        if recent >= MAX_PER_DAY:
            error = f"Você já criou {MAX_PER_DAY} eventos hoje. Tente de novo amanhã."
        if error:
            flash(error)
        else:
            with db:
                cursor = db.execute("""INSERT INTO events(user_id,title,description,category,starts_at,ends_at,place,address,lat,lng,exact,capacity,created,online,live_ref)
                                       VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                                    (user["id"], fields["title"], fields["description"], fields["category"], fields["starts_at"], fields["ends_at"],
                                     fields["place"], fields["address"], fields["lat"], fields["lng"], fields["exact"], fields["capacity"], _now(),
                                     fields["online"], fields["live_ref"]))
                db.execute("INSERT OR IGNORE INTO event_rsvps(event_id,user_id,status,created) VALUES(?,?,?,?)",
                           (cursor.lastrowid, user["id"], "vou", _now()))
            flash("Evento criado. Compartilhe o link com quem você quer convidar.")
            return redirect(url_for("events.detail", event_id=cursor.lastrowid), code=303)
    return render_template("event_form.html", v=values, categories=CATEGORIES, editing=None, map=_map_attrs())


def _load(db, event_id):
    row = db.execute(_SELECT + " WHERE e.id=?", (event_id,)).fetchone()
    user = current_user()
    if row is None or (row["hidden"] and not (user and (user["id"] == row["user_id"] or _is_owner(user)))):
        abort(404)
    return row


@bp.route("/eventos/<int:event_id>/editar", methods=["GET", "POST"])
@login_required
def edit(event_id):
    gate()
    db = get_db()
    user = current_user()
    event = _load(db, event_id)
    if not (user["id"] == event["user_id"] or _is_owner(user)):
        abort(403)
    start = datetime.fromtimestamp(event["starts_at"], BRT)
    values = {"title": event["title"], "description": event["description"], "category": event["category"], "date": start.strftime("%Y-%m-%d"),
              "time": start.strftime("%H:%M"), "end_time": datetime.fromtimestamp(event["ends_at"], BRT).strftime("%H:%M") if event["ends_at"] else "",
              "place": event["place"], "address": event["address"], "lat": str(event["lat"]), "lng": str(event["lng"]),
              "capacity": str(event["capacity"] or ""), "privacy": "todos" if event["exact"] else "confirmados",
              "mode": "online" if event["online"] else "presencial", "live_url": _live_url(event["live_ref"])}
    if request.method == "POST":
        values = _form_values(request.form)
        fields, error = _validate(request.form, editing=True)
        if error:
            flash(error)
        else:
            with db:
                db.execute("""UPDATE events SET title=?,description=?,category=?,starts_at=?,ends_at=?,place=?,address=?,lat=?,lng=?,exact=?,capacity=?,online=?,live_ref=?
                              WHERE id=?""", (fields["title"], fields["description"], fields["category"], fields["starts_at"], fields["ends_at"],
                                              fields["place"], fields["address"], fields["lat"], fields["lng"], fields["exact"], fields["capacity"],
                                              fields["online"], fields["live_ref"], event_id))
            flash("Evento atualizado.")
            return redirect(url_for("events.detail", event_id=event_id), code=303)
    return render_template("event_form.html", v=values, categories=CATEGORIES, editing=event, map=_map_attrs())


@bp.get("/eventos/<int:event_id>")
def detail(event_id):
    gate()
    db = get_db()
    user = current_user()
    event = _load(db, event_id)
    mine = db.execute("SELECT status FROM event_rsvps WHERE event_id=? AND user_id=?", (event_id, user["id"])).fetchone() if user else None
    see = _can_see_place(event, user, bool(mine and mine["status"] == "vou"))
    lat, lng = _public_point(event, see)
    going = db.execute("""SELECT u.name FROM event_rsvps r JOIN users u ON u.id=r.user_id
                          WHERE r.event_id=? AND r.status='vou' ORDER BY r.created LIMIT 12""", (event_id,)).fetchall()
    maybe = db.execute("SELECT count(*) AS n FROM event_rsvps WHERE event_id=? AND status='talvez'", (event_id,)).fetchone()["n"]
    full = bool(event["capacity"]) and event["going"] >= event["capacity"] and not (mine and mine["status"] == "vou")
    is_owner = bool(user and (user["id"] == event["user_id"] or _is_owner(user)))
    organizer = bool(user and user["id"] == event["user_id"])
    from social import video_embed
    embed = video_embed(event["live_ref"]) if event["live_ref"] else None
    import gallery
    photos = gallery.preview(db, "evento", event_id, limit=3)
    return render_template("event_detail.html", e=event, quando=quando, photo_albums=photos, categories=CATEGORIES, see=see, lat=lat, lng=lng, mine=mine["status"] if mine else "",
                           going=going, maybe=maybe, full=full, is_owner=is_owner, organizer=organizer, embed=embed, live_url=_live_url(event["live_ref"]),
                           watch=see or organizer, finished=_end(event) < _now(), reasons=REPORT_REASONS,
                           map=_map_attrs(), first_name=lambda n: (n or "").split(" ")[0])


@bp.post("/eventos/<int:event_id>/presenca")
@login_required
def rsvp(event_id):
    gate()
    db = get_db()
    user = current_user()
    event = _load(db, event_id)
    status = request.form.get("status")
    if event["cancelled"] or _end(event) < _now():
        flash("Este evento não está mais aberto para confirmações.")
    elif status == "nao":
        with db:
            db.execute("DELETE FROM event_rsvps WHERE event_id=? AND user_id=?", (event_id, user["id"]))
        flash("Presença removida.")
    elif status in ("vou", "talvez"):
        current = db.execute("SELECT status FROM event_rsvps WHERE event_id=? AND user_id=?", (event_id, user["id"])).fetchone()
        if status == "vou" and event["capacity"] and event["going"] >= event["capacity"] and not (current and current["status"] == "vou"):
            flash("As vagas deste evento acabaram.")
        else:
            with db:
                db.execute("INSERT INTO event_rsvps(event_id,user_id,status,created) VALUES(?,?,?,?) ON CONFLICT(event_id,user_id) DO UPDATE SET status=excluded.status",
                           (event_id, user["id"], status, _now()))
            flash("Presença confirmada." if status == "vou" else "Marcado como “talvez”.")
    return redirect(url_for("events.detail", event_id=event_id), code=303)


@bp.post("/eventos/<int:event_id>/transmissao")
@login_required
def live(event_id):
    """Só o organizador define o link e liga/desliga a transmissão ao vivo do evento."""
    gate()
    db = get_db()
    user = current_user()
    event = _load(db, event_id)
    if user["id"] != event["user_id"]:
        abort(403)
    action = request.form.get("acao")
    try:
        ref = _live_ref(request.form["link"]) if request.form.get("link", "").strip() else event["live_ref"]
    except ValueError as error:
        flash(str(error))
        return redirect(url_for("events.detail", event_id=event_id), code=303)
    if action == "iniciar":
        if not ref:
            flash("Cole o link da transmissão (YouTube ou Vimeo) para iniciar.")
        elif event["cancelled"]:
            flash("O evento está cancelado.")
        else:
            with db:
                db.execute("UPDATE events SET live_ref=?, live_on=1 WHERE id=?", (ref, event_id))
            flash("Transmissão no ar. Quem confirmou presença já pode assistir.")
    elif action == "encerrar":
        with db:
            db.execute("UPDATE events SET live_on=0 WHERE id=?", (event_id,))
        flash("Transmissão encerrada.")
    else:
        with db:
            db.execute("UPDATE events SET live_ref=? WHERE id=?", (ref, event_id))
        flash("Link salvo.")
    return redirect(url_for("events.detail", event_id=event_id), code=303)


@bp.post("/eventos/<int:event_id>/cancelar")
@login_required
def cancel(event_id):
    gate()
    db = get_db()
    user = current_user()
    event = _load(db, event_id)
    if not (user["id"] == event["user_id"] or _is_owner(user)):
        abort(403)
    with db:
        db.execute("UPDATE events SET cancelled=1, live_on=0 WHERE id=?", (event_id,))
    flash("Evento cancelado. Ele sai do mapa.")
    return redirect(url_for("events.detail", event_id=event_id), code=303)


@bp.post("/eventos/<int:event_id>/denunciar")
@login_required
def flag(event_id):
    gate()
    _load(get_db(), event_id)
    flash("Denúncia recebida. Obrigado por cuidar da comunidade." if report("event", event_id, request.form.get("reason"), request.form.get("note"))
          else "Você já denunciou este evento. Vamos analisar.")
    return redirect(url_for("events.detail", event_id=event_id), code=303)


# ───────── busca de endereço (proxy do Nominatim: regra de uso pede identificação e no máximo 1 pedido por segundo)
_geo_lock = threading.Lock()
_geo_last = [0.0]
_geo_cache = {}
_geo_hits = {}


@bp.get("/eventos/buscar-endereco")
def geocode():
    gate()
    query = _clean(request.args.get("q"), 120)
    if len(query) < 3:
        return jsonify(results=[])
    key = query.lower()
    cached = _geo_cache.get(key)
    if cached and time.time() - cached[0] < 86400:
        return jsonify(results=cached[1])
    user = current_user()
    who = user["id"] if user else (request.access_route[0] if request.access_route else request.remote_addr)
    now = time.time()
    recent = [t for t in _geo_hits.get(who, []) if now - t < 60]
    if len(recent) >= 12:
        return jsonify(results=[], error="Muitas buscas seguidas. Espere um instante."), 429
    if len(_geo_hits) > 2000:
        _geo_hits.clear()
    _geo_hits[who] = recent + [now]
    with _geo_lock:
        wait = _geo_last[0] + 1.1 - time.time()
        if wait > 0:
            time.sleep(wait)
        _geo_last[0] = time.time()
        try:
            reply = requests.get(os.getenv("GEOCODER_URL") or "https://nominatim.openstreetmap.org/search",
                                 params={"q": query, "format": "jsonv2", "limit": 5, "accept-language": "pt-BR", "addressdetails": 0},
                                 headers={"User-Agent": "bibliadebolso.com (eventos; contato via site)"}, timeout=6)
            reply.raise_for_status()
            found = [{"label": item["display_name"][:140], "lat": float(item["lat"]), "lng": float(item["lon"])} for item in reply.json()]
        except (requests.RequestException, ValueError, KeyError):
            return jsonify(results=[], error="Não consegui buscar o endereço agora. Marque o local direto no mapa."), 502
    if len(_geo_cache) > 500:
        _geo_cache.clear()
    _geo_cache[key] = (time.time(), found)
    return jsonify(results=found)
