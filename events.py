"""Eventos cristãos com mapa visual (MapLibre + OpenStreetMap).

Qualquer conta cria evento. Privacidade do local: o organizador escolhe entre mostrar o endereço a todos ou só a quem
confirmar presença; nesse segundo caso o pino público é arredondado (cerca de 1 km) e só o bairro/cidade aparece.
A localização de quem visita o mapa nunca é enviada nem guardada: "Perto de mim" só centraliza o mapa no navegador.
"""
import calendar
import math
import os
import re
import threading
import time
import unicodedata
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import requests
from flask import Blueprint, Response, abort, current_app, flash, jsonify, redirect, render_template, request, url_for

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
    for column, ddl in (("online", "INTEGER NOT NULL DEFAULT 0"), ("live_ref", "TEXT NOT NULL DEFAULT ''"), ("live_on", "INTEGER NOT NULL DEFAULT 0"),
                        ("group_id", "INTEGER REFERENCES groups(id) ON DELETE SET NULL"),   # organizado em nome de uma igreja ou grupo
                        ("series_id", "INTEGER")):                                           # datas de um evento que se repete
        if column not in have:
            db.execute(f"ALTER TABLE events ADD COLUMN {column} {ddl}")
    if "reminded" not in {r["name"] for r in db.execute("PRAGMA table_info(event_rsvps)")}:
        db.execute("ALTER TABLE event_rsvps ADD COLUMN reminded INTEGER NOT NULL DEFAULT 0")   # 0 ainda não, 1 sino e e-mail, 2 só o sino
    # Convite de um amigo para um evento: um por pessoa convidada, por quem convidou.
    db.executescript("""
        CREATE TABLE IF NOT EXISTS event_invites (
            event_id INTEGER NOT NULL REFERENCES events(id) ON DELETE CASCADE, from_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            to_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, created INTEGER NOT NULL, PRIMARY KEY(event_id, from_id, to_id)
        );
        CREATE INDEX IF NOT EXISTS event_invites_to ON event_invites(to_id, event_id);
    """)
    db.execute("CREATE INDEX IF NOT EXISTS events_series ON events(series_id, starts_at)")
    db.execute("CREATE INDEX IF NOT EXISTS events_group ON events(group_id, starts_at)")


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
            "when": quando(event["starts_at"]), "place": event["place"], "going": going_count, "by": event["group_name"] or "",
            "url": url_for("events.detail", event_id=event["id"])}


_SELECT = """SELECT e.*, u.name AS organizer, gr.name AS group_name, gr.slug AS group_slug, gr.kind AS group_kind,
             (SELECT cp.city || ' ' || cp.uf || ' ' || cp.district FROM church_profiles cp WHERE cp.group_id=e.group_id) AS church_city,
             (SELECT cp.denomination FROM church_profiles cp WHERE cp.group_id=e.group_id) AS church_denomination,
             (SELECT count(*) FROM event_rsvps r WHERE r.event_id=e.id AND r.status='vou') AS going,
             (SELECT count(*) FROM event_rsvps r WHERE r.event_id=e.id AND r.status='espera') AS waiting
             FROM events e JOIN users u ON u.id=e.user_id LEFT JOIN groups gr ON gr.id=e.group_id AND gr.hidden=0"""
REPEATS = {"": "Não se repete", "semanal": "Toda semana", "quinzenal": "A cada 15 dias", "mensal": "Todo mês"}
MAX_REPEAT = 12


def staff_groups(db, user):
    """Igrejas, páginas e grupos em que a pessoa é da equipe: pode organizar eventos em nome deles."""
    if not user:
        return []
    import staff
    ids = sorted(staff.groups_with(db, user, "eventos"))[:200]         # dono, 'mod' antigo e quem tem papel com 'eventos'
    if not ids:
        return []
    return db.execute(f"SELECT g.id, g.slug, g.name, g.kind FROM groups g WHERE g.id IN ({','.join('?' * len(ids))}) AND g.hidden=0 ORDER BY g.name",
                      ids).fetchall()


def can_manage(db, event, user, site_owner=True):
    """Quem criou, a equipe da igreja/grupo que organiza e (salvo na transmissão) o dono do site."""
    if not user:
        return False
    if user["id"] == event["user_id"] or (site_owner and _is_owner(user)):
        return True
    if not event["group_id"]:
        return False
    import staff
    # perms_map não trata o dono do site como equipe de todo grupo: com site_owner=False ele só entra se for da equipe de fato
    return "eventos" in staff.perms_map(db, user).get(event["group_id"], ())


def _shift(start, repeat, n):
    """n-ésima data de uma série (horário de Brasília). Mensal: mesmo dia do mês; se o mês não tem o dia, o último dia."""
    if repeat == "semanal":
        return start + timedelta(days=7 * n)
    if repeat == "quinzenal":
        return start + timedelta(days=14 * n)
    month = start.month - 1 + n
    year, month = start.year + month // 12, month % 12 + 1
    import calendar
    return start.replace(year=year, month=month, day=min(start.day, calendar.monthrange(year, month)[1]))


def _promote(db, event_id):
    """Abriu vaga: quem está há mais tempo na lista de espera passa a confirmado e recebe aviso. Chamar dentro de transação."""
    event = db.execute("SELECT capacity, (SELECT count(*) FROM event_rsvps WHERE event_id=? AND status='vou') AS going FROM events WHERE id=?",
                       (event_id, event_id)).fetchone()
    if not event:
        return []
    free = (event["capacity"] - event["going"]) if event["capacity"] else 10 ** 6
    moved = []
    for r in db.execute("SELECT user_id FROM event_rsvps WHERE event_id=? AND status='espera' ORDER BY created, rowid LIMIT ?",
                        (event_id, max(0, min(free, 500)))).fetchall():
        db.execute("UPDATE event_rsvps SET status='vou', reminded=0 WHERE event_id=? AND user_id=?", (event_id, r["user_id"]))
        _notify(db, r["user_id"], "evento_vaga", event_id)
        moved.append(r["user_id"])
    return moved


def _notify(db, user_id, kind, event_id):
    import friends
    friends.notify(db, user_id, kind, None, event_id)


def _no_mail(db, rsvp):
    """reminded=2: o lembrete foi para o sino mas o e-mail não saiu. Só assim o resumo da comunidade o leva depois."""
    with db:
        db.execute("UPDATE event_rsvps SET reminded=2 WHERE event_id=? AND user_id=?", (rsvp["event_id"], rsvp["user_id"]))


def flush_reminders(now=None, send=None):
    """Lembrete um dia antes para quem confirmou: aviso no sino e, se a pessoa aceita e-mails da comunidade, um e-mail.
    Roda na rotina agendada (/loja/tarefas e /comunidade/tarefas)."""
    import social_mail
    db = get_db()
    now = now or _now()
    send = send or social_mail._send
    base = (current_app.config.get("PUBLIC_BASE_URL") or "").rstrip("/")
    rows = db.execute("""SELECT r.event_id, r.user_id, e.title, e.starts_at, e.place, e.online, u.email, u.name FROM event_rsvps r
                         JOIN events e ON e.id=r.event_id JOIN users u ON u.id=r.user_id AND u.disabled=0
                         WHERE r.status='vou' AND r.reminded=0 AND e.cancelled=0 AND e.hidden=0 AND e.starts_at BETWEEN ? AND ?
                         LIMIT 500""", (now, now + 26 * 3600)).fetchall()
    sent = 0
    for r in rows:
        with db:
            db.execute("UPDATE event_rsvps SET reminded=1 WHERE event_id=? AND user_id=?", (r["event_id"], r["user_id"]))
            _notify(db, r["user_id"], "evento_lembrete", r["event_id"])
        p = social_mail.prefs(db, r["user_id"])
        if not r["email"] or p["mode"] == "nunca" or "eventos" not in p["topic_set"]:
            _no_mail(db, r)
            continue
        with db:
            social_mail._ensure(db, r["user_id"])
        token = social_mail.prefs(db, r["user_id"])["token"]
        first = (r["name"] or "").split(" ")[0] or "Olá"
        where = "Online" if r["online"] else r["place"]
        text = (f"{first}, lembrete do evento que você confirmou:\n\n{r['title']}\n{quando(r['starts_at'])} · {where}\n\n"
                f"Ver detalhes: {base}{url_for('events.detail', event_id=r['event_id'])}\n\n—\n"
                f"Não quer mais lembretes por e-mail? {base}/comunidade/perfil#avisos-email\n"
                f"Parar de receber e-mails da comunidade: {base}/comunidade/email/sair/{token}")
        if send(r["email"], f"Lembrete: {r['title']}"[:120], text, f"{base}/comunidade/email/sair/{token}"):
            sent += 1
        else:
            _no_mail(db, r)
    import courses
    return {"lembretes": len(rows), "emails": sent, "cursos": courses.nudge(db, now)}


def group_events(group_id, limit=4):
    """Próximos eventos organizados por uma igreja ou grupo (para a página dele)."""
    if not group_id:
        return []
    return get_db().execute(_SELECT + " WHERE e.group_id=? AND e.hidden=0 AND e.cancelled=0 AND coalesce(e.ends_at, e.starts_at+?) >= ? ORDER BY e.starts_at LIMIT ?",
                            (group_id, DEFAULT_LEN, _now(), limit)).fetchall()


def _window(name):
    now = datetime.now(BRT)
    start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    days = {"hoje": 1, "semana": 7, "mes": 31}.get(name)
    return int((start + timedelta(days=days)).timestamp()) if days else None


def _filters(sql, params, args):
    """Filtros que valem no mapa e no calendário: tipo, texto, quem organiza, tipo de igreja, só os meus, presencial/online."""
    category = args.get("cat", "")
    if category in CATEGORIES:
        sql += " AND e.category=?"
        params.append(category)
    text = " ".join((args.get("q") or "").split())[:60]
    if text:
        sql += " AND (e.title LIKE ? OR e.description LIKE ? OR e.place LIKE ? OR gr.name LIKE ?)"
        params += [f"%{text}%"] * 4
    org = args.get("org", "")
    if org == "igreja":
        sql += " AND e.group_id IN (SELECT group_id FROM church_profiles)"
    elif org == "grupo":
        sql += " AND e.group_id IS NOT NULL AND e.group_id NOT IN (SELECT group_id FROM church_profiles)"
    elif org == "pessoa":
        sql += " AND e.group_id IS NULL"
    church = church_type(args)
    if church:                 # tipo de igreja = denominação da igreja que organiza o evento
        sql += " AND e.group_id IN (SELECT group_id FROM church_profiles WHERE denomination=?)"
        params.append(church)
    user = current_user()
    if args.get("meus") and user:
        sql += " AND e.id IN (SELECT event_id FROM event_rsvps WHERE user_id=? AND status IN ('vou','espera','talvez'))"
        params.append(user["id"])
    mode = args.get("modo", "")
    if mode == "online":
        sql += " AND e.online=1"
    elif mode == "presencial":
        sql += " AND e.online=0"
    return sql, params


def church_types():
    from churches import DENOMINATIONS
    return DENOMINATIONS


def church_type(args):
    value = args.get("igreja", "")
    return value if value in church_types() else ""


def _fold(text):
    return unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode().lower()


def _by_place(rows, args):
    """Filtro de localização por palavra inteira, sem acento: "joinville", "SC", "centro sao paulo".
    Olha só o que é público: bairro/cidade, o endereço quando o organizador o mostra a todos, e a cidade da igreja que organiza.
    Eventos online valem para qualquer cidade e continuam na lista."""
    words = re.findall(r"\w+", _fold(_clean(args.get("local"), 60)))
    if not words:
        return rows
    out = []
    for r in rows:
        if r["online"]:
            out.append(r)
            continue
        hay = set(re.findall(r"\w+", _fold(" ".join((r["place"] or "", r["address"] if r["exact"] else "", r["church_city"] or "")))))
        if all(w in hay for w in words):
            out.append(r)
    return out


def _upcoming(db, args, user=None):
    sql = _SELECT + " WHERE e.hidden=0 AND e.cancelled=0 AND coalesce(e.ends_at, e.starts_at+?) >= ?"
    params = [DEFAULT_LEN, _now()]
    limit_ts = _window(args.get("quando", ""))
    if limit_ts:
        sql += " AND e.starts_at < ?"
        params.append(limit_ts)
    box = None
    try:
        w, s, e, n = (float(args[k]) for k in ("w", "s", "e", "n"))
        if all(map(math.isfinite, (w, s, e, n))):
            box = (min(s, n), max(s, n), w, e)
            # O recorte vai inteiro para o banco, antes do LIMIT. Evento de local reservado vem com uma folga do tamanho
            # do arredondamento do pino (os dois pontos possíveis cabem nela) e quem decide é o filtro abaixo, sempre em
            # Python: pelo pino público para todos e pelo exato só para quem pode ver o local. Assim o banco nunca usa
            # outra regra de arredondamento que a do pino.
            exact, exact_params = _box_sql("e.lat", "e.lng", box)
            padded, padded_params = _box_sql("e.lat", "e.lng", _padded(box, ROUND_PAD))
            sql += f" AND (e.online=1 OR (e.exact=1 AND {exact}) OR (e.exact=0 AND {padded}))"
            params += exact_params + padded_params
    except (KeyError, ValueError):
        pass
    sql, params = _filters(sql, params, args)
    sql += " ORDER BY e.starts_at LIMIT 400"
    rows = db.execute(sql, params).fetchall()
    if box:
        reserved = [r["id"] for r in rows if not r["online"] and not r["exact"]]
        going = _going_ids(db, user, reserved)
        rows = [r for r in rows if r["online"] or r["exact"]
                or _in_box(_public_point(r, False), box)
                or (_can_see_place(r, user, r["id"] in going) and _in_box(_public_point(r, True), box))]
    return _by_place(rows, args)[:200]


# Maior diferença entre o ponto exato e o pino arredondado de _public_point (0,005 grau), com sobra.
ROUND_PAD = 0.006


def _padded(box, pad):
    """O recorte com uma folga em volta. A largura é medida antes (um recorte que passa da linha de 180° vai de
    oeste a leste dando a volta), e quando a folga fecha o buraco que sobrava o recorte vira o globo inteiro."""
    south, north, west, east = box
    span = east - west if west <= east else east - west + 360
    if span + 2 * pad >= 360:
        return south - pad, north + pad, -180.0, 180.0
    wrap = lambda lng: ((lng + 180) % 360) - 180
    return south - pad, north + pad, wrap(west - pad), wrap(east + pad)


def _box_sql(lat, lng, box):
    """Condição SQL de "ponto dentro do recorte" para as colunas dadas, com o recorte que passa da linha de 180°."""
    south, north, west, east = box
    lng_sql = f"{lng} BETWEEN ? AND ?" if west <= east else f"({lng} >= ? OR {lng} <= ?)"
    return f"{lat} BETWEEN ? AND ? AND {lng_sql}", [south, north, west, east]


def _in_box(point, box):
    """O ponto está no recorte do mapa? Evento que só mostra o local a quem confirmou presença entra pelo ponto
    arredondado (o mesmo do pino de quem não confirmou); pelo exato, só para quem pode ver o local. Antes o recorte
    usava o ponto exato para todos: bastava ir encolhendo o mapa (w, s, e, n em /eventos/dados) até o evento sumir
    para achar a porta da casa."""
    lat, lng = point
    south, north, west, east = box
    if not south <= lat <= north:
        return False
    return west <= lng <= east if west <= east else (lng >= west or lng <= east)


_DOW_SUN = ["dom", "seg", "ter", "qua", "qui", "sex", "sáb"]
_WEEKDAY_FULL = ["segunda", "terça", "quarta", "quinta", "sexta", "sábado", "domingo"]


def _month_view(db, args):
    """Calendário do mês de todos os eventos (semanas começando no domingo), com os mesmos filtros do mapa. Funciona sem JavaScript."""
    today = datetime.now(BRT).date()
    match = re.fullmatch(r"(\d{4})-(\d{2})", args.get("mes", ""))
    year, month = (int(match[1]), int(match[2])) if match else (today.year, today.month)
    if not (2020 <= year <= today.year + 3 and 1 <= month <= 12):
        year, month = today.year, today.month
    first, after = _month_bounds(year, month)
    sql = _SELECT + " WHERE e.hidden=0 AND e.cancelled=0 AND e.starts_at>=? AND e.starts_at<?"
    sql, params = _filters(sql, [int(first.timestamp()), int(after.timestamp())], args)
    rows = _by_place(db.execute(sql + " ORDER BY e.starts_at LIMIT 1500", params).fetchall(), args)
    by_day = {}
    for r in rows:
        when = datetime.fromtimestamp(r["starts_at"], BRT)
        by_day.setdefault(when.day, []).append(dict(r, hour=f"{when.hour}h{when.minute:02d}" if when.minute else f"{when.hour}h"))
    weeks = [[{"date": d, "iso": d.isoformat(), "day": d.day, "inside": d.month == month, "today": d == today, "past": d < today,
               "events": by_day.get(d.day, []) if d.month == month else []} for d in week]
             for week in calendar.Calendar(firstweekday=6).monthdatescalendar(year, month)]
    try:
        chosen = datetime.strptime(args.get("dia", ""), "%Y-%m-%d").date()
        chosen = chosen if (chosen.year, chosen.month) == (year, month) else None
    except ValueError:
        chosen = None
    if chosen:
        agenda_days = [(chosen, by_day.get(chosen.day, []))]
    else:
        start_day = today.day if (year, month) == (today.year, today.month) else 1
        agenda_days = [(first.date().replace(day=d), by_day[d]) for d in sorted(by_day) if d >= start_day]
    prev_m, next_m = first - timedelta(days=1), after
    next_ev = None
    if not rows:      # mês vazio: aponta o próximo dia com evento (com os mesmos filtros), em vez de deixar a pessoa clicando › às cegas
        sql = _SELECT + " WHERE e.hidden=0 AND e.cancelled=0 AND e.starts_at>=? AND e.starts_at<?"
        sql, params = _filters(sql, [max(int(after.timestamp()), int(datetime.combine(today, datetime.min.time(), BRT).timestamp())),
                                     int(after.timestamp()) + 400 * 86400], args)
        ahead = _by_place(db.execute(sql + " ORDER BY e.starts_at LIMIT 300", params).fetchall(), args)
        if ahead:
            d = datetime.fromtimestamp(ahead[0]["starts_at"], BRT).date()
            if d.year <= today.year + 3:
                next_ev = {"iso": d.isoformat(), "month": f"{d.year}-{d.month:02d}",
                           "label": f"{d.day} de {MONTH_NAMES[d.month - 1]}" + (f" de {d.year}" if d.year != year else "")}
    return {"next_ev": next_ev, "title": f"{MONTH_NAMES[month - 1]} de {year}", "weeks": weeks, "dows": _DOW_SUN, "agenda": agenda_days, "chosen": chosen,
            "chosen_past": bool(chosen and chosen < today), "count": len(rows),
            "prev": f"{prev_m.year}-{prev_m.month:02d}", "next": f"{next_m.year}-{next_m.month:02d}",
            "this": f"{today.year}-{today.month:02d}", "month": f"{year}-{month:02d}", "is_this": (year, month) == (today.year, today.month),
            "day_label": lambda d: f"{_WEEKDAY_FULL[d.weekday()]}, {d.day} de {MONTH_NAMES[d.month - 1]}"}


def _going_ids(db, user, ids):
    if not user or not ids:
        return set()
    marks = ",".join("?" * len(ids))
    return {r["event_id"] for r in db.execute(f"SELECT event_id FROM event_rsvps WHERE user_id=? AND status='vou' AND event_id IN ({marks})",
                                              (user["id"], *ids))}


@bp.get("/eventos")
def index():
    """Aba Eventos: mapa com lista (padrão) ou calendário do mês (?ver=calendario), com os mesmos filtros."""
    gate()
    db = get_db()
    args = request.args
    view = "calendario" if args.get("ver") == "calendario" else "mapa"
    f = {k: args.get(k, "") for k in ("quando", "modo", "cat", "org", "q", "meus", "local")}
    f["igreja"] = church_type(args)
    f["local"] = _clean(f["local"], 60)
    cal = _month_view(db, args) if view == "calendario" else None
    rows = [] if cal else _upcoming(db, args, current_user())

    def link(**change):
        """Endereço desta página trocando só alguns parâmetros (os filtros continuam)."""
        params = {**f, "ver": view if view == "calendario" else "", "mes": args.get("mes", ""), "dia": args.get("dia", ""), **change}
        if params.get("ver") == "mapa":
            params["ver"] = ""
        return url_for("events.index", **{k: v for k, v in params.items() if v})

    active = sum(bool(f[k]) for k in ("modo", "cat", "org", "q", "meus", "local", "igreja")) + bool(view == "mapa" and f["quando"])
    return render_template("events.html", view=view, cal=cal, link=link, f=f, active=active, mode=f["modo"], events=rows, categories=CATEGORIES,
                           churches=church_types(), quando=quando, cat=f["cat"], when=f["quando"], map=_map_attrs(), q=f["q"], org=f["org"],
                           meus=bool(f["meus"]))


# ───────────────────────── Minha agenda ─────────────────────────

MONTH_NAMES = ("janeiro", "fevereiro", "março", "abril", "maio", "junho", "julho", "agosto", "setembro", "outubro", "novembro", "dezembro")
STATUS_LABEL = {"vou": "Vou", "talvez": "Tenho interesse", "espera": "Lista de espera", "organizo": "Organizo"}
_MINE = _SELECT.replace(" FROM events e JOIN users u", ", my.status AS my_status FROM events e JOIN users u", 1) + \
    " LEFT JOIN event_rsvps my ON my.event_id=e.id AND my.user_id=?"
assert "my_status" in _MINE


def _month_bounds(year, month):
    start = datetime(year, month, 1, tzinfo=BRT)
    end = datetime(year + (month == 12), month % 12 + 1, 1, tzinfo=BRT)
    return start, end


def _mark(row, user_id):
    """Como este evento entra na agenda da pessoa: a presença dela ou, sem presença, o fato de organizar."""
    return row["my_status"] if row["my_status"] in ("vou", "talvez", "espera") else ("organizo" if row["user_id"] == user_id else "")


def my_events(db, user_id, start_ts, end_ts, only=""):
    """Eventos da pessoa num intervalo: os que confirmou, marcou interesse, espera vaga ou organiza."""
    rows = db.execute(_MINE + """ WHERE e.hidden=0 AND e.starts_at>=? AND e.starts_at<?
                                 AND (my.status IN ('vou','talvez','espera') OR e.user_id=?) ORDER BY e.starts_at LIMIT 300""",
                      (user_id, start_ts, end_ts, user_id)).fetchall()
    items = [dict(r, mark=_mark(r, user_id)) for r in rows]
    return [i for i in items if not only or i["mark"] == only]


def pending_invites(db, user_id, limit=20):
    """Convites de amigos para eventos que ainda vão acontecer e que a pessoa não respondeu."""
    rows = db.execute("""SELECT e.id, e.title, e.starts_at, e.place, e.online, i.created,
                                COALESCE(NULLIF(pr.display_name,''), u.name) AS inviter
                         FROM event_invites i JOIN events e ON e.id=i.event_id JOIN users u ON u.id=i.from_id AND u.disabled=0
                         LEFT JOIN user_profiles pr ON pr.user_id=i.from_id
                         WHERE i.to_id=? AND e.hidden=0 AND e.cancelled=0 AND coalesce(e.ends_at, e.starts_at+?)>=?
                           AND NOT EXISTS (SELECT 1 FROM event_rsvps r WHERE r.event_id=e.id AND r.user_id=i.to_id)
                           AND NOT EXISTS (SELECT 1 FROM user_blocks b WHERE (b.blocker_id=i.to_id AND b.blocked_id=i.from_id) OR (b.blocker_id=i.from_id AND b.blocked_id=i.to_id))
                         ORDER BY e.starts_at, i.created LIMIT 120""", (user_id, DEFAULT_LEN, _now())).fetchall()
    grouped = {}
    for r in rows:
        item = grouped.setdefault(r["id"], dict(r, inviters=[]))
        item["inviters"].append((r["inviter"] or "").split(" ")[0])
    return list(grouped.values())[:limit]


@bp.get("/eventos/agenda")
@login_required
def agenda():
    gate()
    db = get_db()
    user = current_user()
    today = datetime.now(BRT)
    match = re.fullmatch(r"(\d{4})-(\d{2})", request.args.get("mes", ""))
    year, month = (int(match[1]), int(match[2])) if match else (today.year, today.month)
    if not (2020 <= year <= today.year + 3 and 1 <= month <= 12):
        abort(404)
    only = request.args.get("filtro", "")
    only = only if only in STATUS_LABEL else ""
    start, end = _month_bounds(year, month)
    everything = my_events(db, user["id"], int(start.timestamp()), int(end.timestamp()))
    items = [i for i in everything if not only or i["mark"] == only]
    by_day = {}
    for item in items:
        by_day.setdefault(datetime.fromtimestamp(item["starts_at"], BRT).day, []).append(item)
    # Grade do mês, começando no domingo. Cada célula: (dia ou None, eventos do dia).
    lead = (start.weekday() + 1) % 7
    days_in_month = (end - timedelta(days=1)).day
    cells = [None] * lead + list(range(1, days_in_month + 1))
    cells += [None] * (-len(cells) % 7)
    weeks = [[(d, by_day.get(d, []) if d else []) for d in cells[i:i + 7]] for i in range(0, len(cells), 7)]
    prev_m = (start - timedelta(days=1))
    now = _now()
    upcoming = [i for i in my_events(db, user["id"], now - DEFAULT_LEN, now + 366 * 86400) if not i["cancelled"] and _end(i) >= now]
    counts = {key: sum(1 for i in everything if i["mark"] == key) for key in STATUS_LABEL}
    return render_template("events_agenda.html", weeks=weeks, by_day=by_day, items=items, year=year, month=month, month_name=MONTH_NAMES[month - 1],
                           prev=f"{prev_m.year}-{prev_m.month:02d}", next=f"{end.year}-{end.month:02d}",
                           this_month=f"{today.year}-{today.month:02d}", is_current=(year, month) == (today.year, today.month),
                           today=today.day if (year, month) == (today.year, today.month) else None, only=only, labels=STATUS_LABEL, counts=counts,
                           total=len(everything), next_event=upcoming[0] if upcoming else None, invites=pending_invites(db, user["id"]),
                           quando=quando, now=now, end_of=_end, section="eventos",
                           hour=lambda ts: quando(ts).split(" · ")[1], weekday=lambda ts: _DOW[datetime.fromtimestamp(ts, BRT).weekday()])


@bp.get("/eventos/dados")
def data():
    gate()
    db = get_db()
    user = current_user()
    rows = _upcoming(db, request.args, user)
    mine = _going_ids(db, user, [r["id"] for r in rows])
    pins = [_pin(r, _can_see_place(r, user, r["id"] in mine), r["going"]) for r in rows]
    # Evento online não tem pino: entra só na lista, para quem filtra por região também ver as aulas e cultos pela internet.
    return jsonify(pins=[p for p in pins if not p["online"]], online=[p for p in pins if p["online"]])


def _form_values(form):
    return {k: form.get(k, "") for k in ("title", "description", "category", "date", "time", "end_time", "place", "address", "lat", "lng",
                                         "capacity", "privacy", "mode", "live_url", "group", "repeat", "repeat_count")}


def _check(form, editing=False, groups=()):
    """Confere o formulário inteiro e devolve (campos, {campo: erro}). Datas e horas são de Brasília.
    `groups`: onde a pessoa pode organizar em nome. Todos os problemas voltam juntos, cada um no seu campo,
    para o formulário em passos avisar no passo certo (e não só no fim)."""
    errors = {}
    title = _clean(form.get("title"), 90)
    if len(title) < 4:
        errors["title"] = "Dê um título ao evento (pelo menos 4 letras)."
    category = form.get("category") if form.get("category") in CATEGORIES else "outro"
    start_ts = end_ts = None
    try:
        start_ts = int(datetime.strptime(f"{form.get('date', '')} {form.get('time', '')}", "%Y-%m-%d %H:%M").replace(tzinfo=BRT).timestamp())
    except ValueError:
        errors["date" if not form.get("date") else "time"] = "Informe a data e o horário de início."
    if start_ts is not None:
        if not editing and start_ts < _now() - 3600:
            errors["date"] = "A data do evento já passou."
        elif start_ts > _now() + 400 * 86400:
            errors["date"] = "Só é possível criar eventos para os próximos 12 meses."
        if form.get("end_time"):
            try:
                end_ts = int(datetime.strptime(f"{form.get('date')} {form.get('end_time')}", "%Y-%m-%d %H:%M").replace(tzinfo=BRT).timestamp())
                if end_ts <= start_ts:
                    end_ts += 86400                # termina depois da meia-noite
            except ValueError:
                errors["end_time"] = "O horário de término não é válido."
    online = form.get("mode") == "online"
    live_ref = ""
    if form.get("live_url", "").strip():
        try:
            live_ref = _live_ref(form["live_url"])
        except ValueError as error:
            errors["live_url"] = str(error)
    lat = lng = 0.0
    place = "Online"
    if not online:
        try:
            lat, lng = float(form.get("lat", "")), float(form.get("lng", ""))
            if not (math.isfinite(lat) and math.isfinite(lng) and -90 <= lat <= 90 and -180 <= lng <= 180):
                errors["lat"] = "O local marcado no mapa não é válido."
        except ValueError:
            errors["lat"] = "Marque o local do evento no mapa."
        place = _clean(form.get("place"), 80)
        if not place:
            errors["place"] = "Informe o bairro e a cidade (aparece para todos)."
    capacity = None
    if form.get("capacity", "").strip():
        if not form["capacity"].strip().isdigit() or not (1 <= int(form["capacity"]) <= 100000):
            errors["capacity"] = "O limite de vagas deve ser um número entre 1 e 100000."
        else:
            capacity = int(form["capacity"])
    group_id = None
    if form.get("group"):
        match = [g for g in groups if g["slug"] == form["group"]]
        if match:
            group_id = match[0]["id"]
        else:
            errors["group"] = "Você só pode organizar em nome de uma igreja ou grupo em que está na equipe."
    repeat = form.get("repeat") if form.get("repeat") in REPEATS else ""
    count = 1
    if repeat and not editing:
        count = int(form["repeat_count"]) if (form.get("repeat_count") or "").isdigit() else 0
        if not 2 <= count <= MAX_REPEAT:
            errors["repeat_count"] = f"Escolha de 2 a {MAX_REPEAT} datas para o evento que se repete."
    if errors:
        return None, errors
    return {"group_id": group_id, "repeat": repeat, "count": count,
            "title": title, "description": _clean(form.get("description"), 2000), "category": category, "starts_at": start_ts,
            "ends_at": end_ts, "place": place, "address": "" if online else _clean(form.get("address"), 160), "lat": round(lat, 6), "lng": round(lng, 6),
            "exact": 0 if (form.get("privacy") == "confirmados" and not online) else 1, "capacity": capacity, "online": int(online), "live_ref": live_ref}, {}


def _validate(form, editing=False, groups=()):
    """Compatível com o código antigo: (campos, primeiro erro)."""
    fields, errors = _check(form, editing, groups)
    return fields, next(iter(errors.values()), None)


@bp.post("/eventos/validar")
@login_required
def validate():
    """Conferência de cada passo do formulário de evento: devolve {campo: erro} sem gravar nada."""
    gate()
    db = get_db()
    user = current_user()
    groups = list(staff_groups(db, user))
    editing = request.form.get("editing", type=int)
    if editing:            # quem edita um evento da igreja continua podendo manter a igreja como organizadora
        row = db.execute(_SELECT + " WHERE e.id=?", (editing,)).fetchone()
        if row and can_manage(db, row, user) and row["group_id"] and row["group_slug"] and not any(g["id"] == row["group_id"] for g in groups):
            groups.append({"id": row["group_id"], "slug": row["group_slug"]})
    _, errors = _check(request.form, editing=bool(editing), groups=groups)
    return jsonify(errors=errors)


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
    try:      # "Criar um evento neste dia", vindo do calendário
        asked = datetime.strptime(request.args.get("data", ""), "%Y-%m-%d").replace(tzinfo=BRT)
        if asked.date() >= datetime.now(BRT).date():
            tomorrow = asked
    except ValueError:
        pass
    return {"title": "", "description": "", "category": "culto", "date": tomorrow.strftime("%Y-%m-%d"), "time": "19:00", "end_time": "",
            "place": "", "address": "", "lat": "", "lng": "", "capacity": "", "privacy": "todos", "mode": "presencial", "live_url": "",
            "group": request.args.get("grupo", ""), "repeat": "", "repeat_count": "4"}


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
        # uma série conta como um evento só no limite do dia
        recent = db.execute("SELECT count(DISTINCT coalesce(series_id, id)) AS n FROM events WHERE user_id=? AND created>?",
                            (user["id"], _now() - 86400)).fetchone()["n"]
        fields, errors = _check(request.form, groups=staff_groups(db, user))
        if recent >= MAX_PER_DAY:
            errors = {"_": f"Você já criou {MAX_PER_DAY} eventos hoje. Tente de novo amanhã."}
        if not errors:
            first_id = None
            start = datetime.fromtimestamp(fields["starts_at"], BRT)
            length = (fields["ends_at"] - fields["starts_at"]) if fields["ends_at"] else None
            with db:
                for n in range(fields["count"]):
                    begins = int(_shift(start, fields["repeat"], n).timestamp()) if n else fields["starts_at"]
                    cursor = db.execute("""INSERT INTO events(user_id,title,description,category,starts_at,ends_at,place,address,lat,lng,exact,capacity,created,
                                           online,live_ref,group_id,series_id) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                                        (user["id"], fields["title"], fields["description"], fields["category"], begins,
                                         begins + length if length else None, fields["place"], fields["address"], fields["lat"], fields["lng"],
                                         fields["exact"], fields["capacity"], _now(), fields["online"], fields["live_ref"], fields["group_id"], first_id))
                    if first_id is None:
                        first_id = cursor.lastrowid
                        if fields["count"] > 1:
                            db.execute("UPDATE events SET series_id=? WHERE id=?", (first_id, first_id))
                    db.execute("INSERT OR IGNORE INTO event_rsvps(event_id,user_id,status,created) VALUES(?,?,?,?)",
                               (cursor.lastrowid, user["id"], "vou", _now()))
            flash(f"Evento criado com {fields['count']} datas. Cada data tem a própria lista de presença." if fields["count"] > 1
                  else "Evento criado. Compartilhe o link com quem você quer convidar.")
            return redirect(url_for("events.detail", event_id=first_id), code=303)
    else:
        errors = {}
    return render_template("event_form.html", v=values, categories=CATEGORIES, editing=None, map=_map_attrs(),
                           groups=staff_groups(db, user), repeats=REPEATS, max_repeat=MAX_REPEAT, errors=errors), 400 if errors else 200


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
    if not can_manage(db, event, user):
        abort(403)
    groups = list(staff_groups(db, user))
    if event["group_id"] and not any(g["id"] == event["group_id"] for g in groups) and event["group_slug"]:
        groups.append({"id": event["group_id"], "slug": event["group_slug"], "name": event["group_name"], "kind": event["group_kind"]})
    start = datetime.fromtimestamp(event["starts_at"], BRT)
    values = {"title": event["title"], "description": event["description"], "category": event["category"], "date": start.strftime("%Y-%m-%d"),
              "time": start.strftime("%H:%M"), "end_time": datetime.fromtimestamp(event["ends_at"], BRT).strftime("%H:%M") if event["ends_at"] else "",
              "place": event["place"], "address": event["address"], "lat": str(event["lat"]), "lng": str(event["lng"]),
              "capacity": str(event["capacity"] or ""), "privacy": "todos" if event["exact"] else "confirmados",
              "mode": "online" if event["online"] else "presencial", "live_url": _live_url(event["live_ref"]),
              "group": event["group_slug"] or "", "repeat": "", "repeat_count": ""}
    errors = {}
    if request.method == "POST":
        values = _form_values(request.form)
        fields, errors = _check(request.form, editing=True, groups=groups)
        if not errors:
            following = request.form.get("serie") == "proximas" and event["series_id"]
            with db:
                db.execute("""UPDATE events SET title=?,description=?,category=?,starts_at=?,ends_at=?,place=?,address=?,lat=?,lng=?,exact=?,capacity=?,online=?,live_ref=?,group_id=?
                              WHERE id=?""", (fields["title"], fields["description"], fields["category"], fields["starts_at"], fields["ends_at"],
                                              fields["place"], fields["address"], fields["lat"], fields["lng"], fields["exact"], fields["capacity"],
                                              fields["online"], fields["live_ref"], fields["group_id"], event_id))
                _promote(db, event_id)                     # mais vagas: a lista de espera anda
                if following:                              # as próximas datas da série recebem tudo, menos a data
                    later = [r["id"] for r in db.execute("SELECT id FROM events WHERE series_id=? AND starts_at>? AND id!=?",
                                                          (event["series_id"], event["starts_at"], event_id))]
                    for other in later:
                        db.execute("""UPDATE events SET title=?,description=?,category=?,place=?,address=?,lat=?,lng=?,exact=?,capacity=?,online=?,live_ref=?,group_id=?
                                      WHERE id=?""", (fields["title"], fields["description"], fields["category"], fields["place"], fields["address"],
                                                      fields["lat"], fields["lng"], fields["exact"], fields["capacity"], fields["online"], fields["live_ref"],
                                                      fields["group_id"], other))
                        _promote(db, other)
            flash("Evento e próximas datas atualizados." if following else "Evento atualizado.")
            return redirect(url_for("events.detail", event_id=event_id), code=303)
    return render_template("event_form.html", v=values, categories=CATEGORIES, editing=event, map=_map_attrs(), groups=groups,
                           repeats=REPEATS, max_repeat=MAX_REPEAT, errors=errors), 400 if errors else 200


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
    position = None
    if mine and mine["status"] == "espera":
        position = db.execute("""SELECT count(*) AS n FROM event_rsvps WHERE event_id=? AND status='espera'
                                 AND (created < (SELECT created FROM event_rsvps WHERE event_id=? AND user_id=?)
                                      OR (created = (SELECT created FROM event_rsvps WHERE event_id=? AND user_id=?) AND rowid <=
                                          (SELECT rowid FROM event_rsvps WHERE event_id=? AND user_id=?)))""",
                              (event_id, event_id, user["id"], event_id, user["id"], event_id, user["id"])).fetchone()["n"]
    series = db.execute("SELECT id, starts_at, cancelled FROM events WHERE series_id=? AND hidden=0 AND starts_at>=? ORDER BY starts_at LIMIT 13",
                        (event["series_id"], _now() - DEFAULT_LEN)).fetchall() if event["series_id"] else []
    is_owner = can_manage(db, event, user)
    can_live = can_manage(db, event, user, site_owner=False)
    organizer = bool(user and user["id"] == event["user_id"])
    from social import video_embed
    embed = video_embed(event["live_ref"]) if event["live_ref"] else None
    import gallery
    photos = gallery.preview(db, "evento", event_id, limit=3)
    open_now = not event["cancelled"] and not event["hidden"] and _end(event) >= _now()
    friends_list = invitable_friends(db, user, event_id) if user and open_now else []
    invited_by = [(r["name"] or "").split(" ")[0] for r in db.execute(
        """SELECT COALESCE(NULLIF(pr.display_name,''), u.name) AS name FROM event_invites i JOIN users u ON u.id=i.from_id AND u.disabled=0
           LEFT JOIN user_profiles pr ON pr.user_id=i.from_id WHERE i.event_id=? AND i.to_id=? AND NOT EXISTS (SELECT 1 FROM user_blocks b WHERE (b.blocker_id=i.to_id AND b.blocked_id=i.from_id) OR (b.blocker_id=i.from_id AND b.blocked_id=i.to_id)) ORDER BY i.created LIMIT 5""",
        (event_id, user["id"]))] if user and not mine else []
    return render_template("event_detail.html", e=event, quando=quando, photo_albums=photos, categories=CATEGORIES, see=see, lat=lat, lng=lng, mine=mine["status"] if mine else "",
                           going=going, maybe=maybe, full=full, is_owner=is_owner, can_live=can_live, position=position, series=series, organizer=organizer, embed=embed, live_url=_live_url(event["live_ref"]),
                           watch=see or organizer, finished=_end(event) < _now(), reasons=REPORT_REASONS,
                           friends_list=friends_list, invited_by=invited_by, invite_room=INVITES_PER_EVENT,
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
            current = db.execute("SELECT status FROM event_rsvps WHERE event_id=? AND user_id=?", (event_id, user["id"])).fetchone()
            db.execute("DELETE FROM event_rsvps WHERE event_id=? AND user_id=?", (event_id, user["id"]))
            if current and current["status"] == "vou":
                _promote(db, event_id)
        flash("Você saiu da lista de espera." if current and current["status"] == "espera" else "Presença removida.")
    elif status in ("vou", "talvez"):
        current = db.execute("SELECT status FROM event_rsvps WHERE event_id=? AND user_id=?", (event_id, user["id"])).fetchone()
        if status == "vou" and current and current["status"] == "espera":
            flash("Você já está na lista de espera. Se abrir uma vaga, a presença é confirmada e você recebe um aviso.")
        elif status == "vou" and event["capacity"] and event["going"] >= event["capacity"] and not (current and current["status"] == "vou"):
            with db:   # vagas esgotadas: entra na lista de espera, por ordem de chegada
                db.execute("INSERT INTO event_rsvps(event_id,user_id,status,created) VALUES(?,?,'espera',?) "
                           "ON CONFLICT(event_id,user_id) DO UPDATE SET status='espera', created=excluded.created", (event_id, user["id"], _now()))
            flash("As vagas acabaram. Você entrou na lista de espera e recebe um aviso se abrir uma vaga.")
        else:
            with db:
                db.execute("INSERT INTO event_rsvps(event_id,user_id,status,created) VALUES(?,?,?,?) ON CONFLICT(event_id,user_id) DO UPDATE SET status=excluded.status",
                           (event_id, user["id"], status, _now()))
                if current and current["status"] == "vou" and status == "talvez":
                    _promote(db, event_id)
            flash("Presença confirmada. O evento está na sua agenda." if status == "vou" else "Interesse marcado. O evento está na sua agenda.")
    return redirect(url_for("events.detail", event_id=event_id), code=303)


INVITES_PER_EVENT = 60        # por pessoa que convida: chega para um grupo grande e não vira corrente


def invitable_friends(db, user, event_id):
    """Amigos de quem está logado, com o que já se sabe de cada um neste evento (já vai, já foi convidado por mim)."""
    import friends
    people = [dict(r) for r in friends.friends_of(db, user["id"], limit=300)]
    if not people:
        return []
    ids = [p["id"] for p in people]
    marks = ",".join("?" * len(ids))
    going = {r["user_id"]: r["status"] for r in db.execute(
        f"SELECT user_id, status FROM event_rsvps WHERE event_id=? AND user_id IN ({marks})", (event_id, *ids))}
    invited = {r["to_id"] for r in db.execute("SELECT to_id FROM event_invites WHERE event_id=? AND from_id=?", (event_id, user["id"]))}
    for p in people:
        p["going"], p["invited"] = going.get(p["id"], ""), p["id"] in invited
    return people


@bp.post("/eventos/<int:event_id>/convidar")
@login_required
def invite(event_id):
    """Convida amigos para o evento: cada um recebe um aviso no sino, uma única vez por quem convidou."""
    gate()
    import friends
    db = get_db()
    user = current_user()
    event = _load(db, event_id)
    back = redirect(url_for("events.detail", event_id=event_id) + "#convidar", code=303)
    if event["cancelled"] or event["hidden"] or _end(event) < _now():
        flash("Este evento não está mais aberto para convites.")
        return back
    wanted = []
    for raw in request.form.getlist("amigo")[:INVITES_PER_EVENT]:
        if raw.isdigit() and int(raw) != user["id"] and int(raw) not in wanted:
            wanted.append(int(raw))
    if not wanted:
        flash("Escolha pelo menos um amigo para convidar.")
        return back
    already = db.execute("SELECT count(*) FROM event_invites WHERE event_id=? AND from_id=?", (event_id, user["id"])).fetchone()[0]
    room = max(0, INVITES_PER_EVENT - already)
    sent = 0
    with db:
        for friend_id in wanted:
            if sent >= room:
                break
            if not friends.is_friend(db, user["id"], friend_id) or friends.blocked_between(db, user["id"], friend_id):
                continue
            if db.execute("SELECT 1 FROM event_rsvps WHERE event_id=? AND user_id=? AND status IN ('vou','espera')", (event_id, friend_id)).fetchone():
                continue           # já vai: não precisa de convite
            cursor = db.execute("INSERT INTO event_invites(event_id,from_id,to_id,created) VALUES(?,?,?,?) ON CONFLICT DO NOTHING",
                                (event_id, user["id"], friend_id, _now()))
            if getattr(cursor, "rowcount", 1):
                friends.notify(db, friend_id, "evento_convite", user["id"], event_id)
                sent += 1
    if sent:
        flash("Convite enviado a 1 amigo." if sent == 1 else f"Convite enviado a {sent} amigos.")
    elif room == 0:
        flash(f"Você já convidou {INVITES_PER_EVENT} pessoas para este evento. Para chamar mais gente, compartilhe o link.")
    else:
        flash("Esses amigos já foram convidados ou já confirmaram presença.")
    return back


@bp.get("/eventos/<int:event_id>.ics")
def ics(event_id):
    """O evento para o calendário do celular. O endereço exato só entra para quem pode vê-lo no site."""
    gate()
    db = get_db()
    user = current_user()
    event = _load(db, event_id)
    if event["cancelled"]:
        abort(404)
    mine = db.execute("SELECT status FROM event_rsvps WHERE event_id=? AND user_id=?", (event_id, user["id"])).fetchone() if user else None
    see = _can_see_place(event, user, bool(mine and mine["status"] == "vou"))

    def esc(text):
        return (text or "").replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\r", "").replace("\n", "\\n")

    def utc(ts):
        return time.strftime("%Y%m%dT%H%M%SZ", time.gmtime(int(ts)))
    place = "Online" if event["online"] else ((event["address"] or event["place"]) if see else event["place"])
    link = url_for("events.detail", event_id=event_id, _external=True)
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Biblia de Bolso//Eventos//PT", "BEGIN:VEVENT",
             f"UID:evento-{event_id}@bibliadebolso.com", f"DTSTAMP:{utc(_now())}", f"DTSTART:{utc(event['starts_at'])}", f"DTEND:{utc(_end(event))}",
             f"SUMMARY:{esc(event['title'])}", f"LOCATION:{esc(place)}", f"DESCRIPTION:{esc((event['description'] or '')[:600])}", f"URL:{link}",
             "END:VEVENT", "END:VCALENDAR"]
    return Response("\r\n".join(lines) + "\r\n", mimetype="text/calendar",
                    headers={"Content-Disposition": f'attachment; filename="evento-{event_id}.ics"', "Cache-Control": "private, no-store"})


@bp.post("/eventos/<int:event_id>/transmissao")
@login_required
def live(event_id):
    """Só o organizador define o link e liga/desliga a transmissão ao vivo do evento."""
    gate()
    db = get_db()
    user = current_user()
    event = _load(db, event_id)
    if not can_manage(db, event, user, site_owner=False):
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
    if not can_manage(db, event, user):
        abort(403)
    ids = [event_id]
    if request.form.get("serie") == "proximas" and event["series_id"]:
        ids += [r["id"] for r in db.execute("SELECT id FROM events WHERE series_id=? AND starts_at>? AND cancelled=0",
                                            (event["series_id"], event["starts_at"]))]
    told = set()            # numa série cancelada, cada pessoa recebe um aviso só, o da primeira data dela
    with db:
        for one in ids:
            db.execute("UPDATE events SET cancelled=1, live_on=0 WHERE id=?", (one,))
            for r in db.execute("SELECT user_id FROM event_rsvps WHERE event_id=? AND status IN ('vou','espera','talvez') AND user_id!=?",
                                (one, user["id"])).fetchall():
                if r["user_id"] not in told:
                    told.add(r["user_id"])
                    _notify(db, r["user_id"], "evento_cancelado", one)
    flash("Evento e próximas datas cancelados." if len(ids) > 1 else "Evento cancelado. Ele sai do mapa.")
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


bp.add_app_template_global(group_events, "group_events")
bp.add_app_template_global(quando, "quando_evento")
