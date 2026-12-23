"""Arrecadação, etapa 12: lista e mapa de campanhas, campanhas na página da igreja, na lista de igrejas e na transmissão.

O que existe nesta etapa
  - /campanhas (segue final/mapa.html): busca única (igreja, cidade ou causa), filtros em linha (Perto de mim, Termina em 7
    dias, Quase lá, categorias, Igrejas que sigo) e Lista | Mapa. A lista é o conteúdo: vem pronta do servidor, funciona sem
    JavaScript e custa uma ida ao banco (campanha, igreja, capa e o que entrou, numa consulta). O mapa é só uma melhoria:
    fund_map.js baixa o MapLibre (o mesmo de events.js, com os mesmos azulejos) só quando a pessoa abre a aba Mapa, e lembra a
    escolha no navegador. Só campanhas abertas aparecem, na lista e no mapa.
  - Onde fica cada campanha no mapa (public_point): no endereço da igreja; noutro endereço marcado no mapa; ou, quando a
    igreja pediu para mostrar só a região, no centro de um quadrado de GRID graus com um círculo, nunca no ponto exato. "Não
    mostrar no mapa" fica fora do mapa (só na lista e na página da igreja), como o assistente promete. O recorte do mapa
    (w, s, e, n em /campanhas/dados) e a distância de "Perto de mim" usam só esse ponto público: encolher o recorte em volta
    do ponto exato não revela nada (a mesma proteção do mapa de eventos, events._in_box).
  - "Perto de mim": o navegador manda a posição arredondada (cerca de 1 km), que não é gravada; sem ela (negada ou sem
    JavaScript), a lista mostra as campanhas do estado da pessoa (o da igreja principal ou o da cidade do perfil) e oferece
    outro estado.
  - SEO: canonical /campanhas e noindex para qualquer filtro, busca, página ou o modo mapa.
  - Página da igreja (_church.html, fund_church_block): abaixo da transmissão e da reunião de oração, acima do próximo culto,
    até 2 campanhas abertas (a mais recente em destaque, com Contribuir) e o link "Todas as campanhas da igreja (N)" para
    /comunidade/g/<slug>/campanhas, que lista também as encerradas. O bloco some quando não há campanha aberta.
  - Lista de igrejas: filtro "Com campanha aberta" e "Campanha: <título>" no cartão (churches._directory).
  - Transmissão ao vivo: a equipe com a permissão 'lives' fixa uma campanha aberta da própria igreja (lives.fund_campaign_id,
    POST /comunidade/ao-vivo/<id>/campanha). Na sala aparece uma faixa com a barra e Contribuir, que abre a folha de
    contribuição (etapa 8) num <dialog>, sem sair da transmissão.
  - Tudo some com o módulo desligado (fund_sign.module_visible), igreja escondida ou campanha fora dos estados públicos.

Valores em centavos.
"""
import math
import re
import unicodedata
from datetime import timedelta

from flask import Blueprint, abort, current_app, flash, jsonify, redirect, render_template, request, url_for

import fund_campaigns as fcamp
import fund_page
import fund_sign
import fundraising
from accounts import _is_owner, current_user, login_required
from core import get_db

bp = Blueprint("fund_map", __name__)

OPEN = "aberta"
PUBLIC = ("aberta", "pausada", "encerrada", "concluida")        # o que a página "Todas as campanhas da igreja" mostra
CLOSED = ("encerrada", "concluida")
PAGE = 30                 # itens por página da lista
SCAN = 1000               # campanhas abertas lidas numa consulta (o filtro de texto e a distância são feitos aqui)
NEAR_KM = 100             # "Perto de mim"
ALMOST_PCT = 75           # "Quase lá": de 75% até antes da meta
ENDING_DAYS = 7           # "Termina em 7 dias"
GRID = 0.05               # região: quadrado de 0,05 grau (cerca de 5 km); o pino fica no centro
AREA_M = 4000             # raio do círculo da região, que cobre o quadrado inteiro
CHURCH_OPEN_SHOWN = 2
CHURCH_CLOSED_SHOWN = 2
CATEGORY_CHIPS = ("obra", "social", "missoes", "equipamentos", "criancas", "emergencia", "pessoa")
UF_NAMES = {"AC": "Acre", "AL": "Alagoas", "AM": "Amazonas", "AP": "Amapá", "BA": "Bahia", "CE": "Ceará", "DF": "Distrito Federal",
            "ES": "Espírito Santo", "GO": "Goiás", "MA": "Maranhão", "MG": "Minas Gerais", "MS": "Mato Grosso do Sul", "MT": "Mato Grosso",
            "PA": "Pará", "PB": "Paraíba", "PE": "Pernambuco", "PI": "Piauí", "PR": "Paraná", "RJ": "Rio de Janeiro",
            "RN": "Rio Grande do Norte", "RO": "Rondônia", "RR": "Roraima", "RS": "Rio Grande do Sul", "SC": "Santa Catarina",
            "SE": "Sergipe", "SP": "São Paulo", "TO": "Tocantins"}
FILTERS = ("q", "cat", "perto", "lat", "lng", "quase", "terminando", "uf", "sigo", "w", "s", "e", "n")


def init(db):
    # A lista e o mapa leem só as campanhas abertas, das mais novas para as mais antigas.
    db.execute("CREATE INDEX IF NOT EXISTS fund_campaigns_status ON fund_campaigns(status, published_at)")


# ───────── leitura
def _select():
    import fund_give
    return f"""SELECT c.id, c.slug, c.title, c.category, c.summary, c.status, c.status_at, c.published_at, c.ends_on, c.group_id, c.pause_kind,
                      c.place_mode, c.place_label, c.place_approx, c.lat, c.lng, c.goal_cents, c.reserve_cents,
                      COALESCE(c.goal_cents, (SELECT SUM(i.planned_cents) FROM fund_plan_items i WHERE i.campaign_id=c.id) + c.reserve_cents, 0) AS goal,
                      g.slug AS g_slug, g.name AS g_name, p.city AS g_city, p.uf AS g_uf, p.lat AS g_lat, p.lng AS g_lng,
                      (SELECT f.id FROM fund_photos f WHERE f.campaign_id=c.id AND f.role='capa' LIMIT 1) AS cover_id,
                      (SELECT f.alt_text FROM fund_photos f WHERE f.campaign_id=c.id AND f.role='capa' LIMIT 1) AS cover_alt,
                      {fund_give.TOTALS_SQL}
               FROM fund_campaigns c JOIN groups g ON g.id=c.group_id AND g.hidden=0
               JOIN church_profiles p ON p.group_id=c.group_id AND p.status!='suspensa'"""


def _live_args():
    import fund_give
    return [fund_give.live(), fund_give.live()]


def grid_center(lat, lng):
    """O centro do quadrado de GRID graus em que o ponto cai. É o que o público vê de uma campanha de local aproximado."""
    return (round((math.floor(lat / GRID) + 0.5) * GRID, 6), round((math.floor(lng / GRID) + 0.5) * GRID, 6))


def public_point(row):
    """(ponto, aproximado) que o mapa pode mostrar, ou (None, False) para quem fica fora do mapa."""
    mode = row["place_mode"]
    if mode == "igreja":
        if row["g_lat"] is None or row["g_lng"] is None:
            return None, False
        return (row["g_lat"], row["g_lng"]), False
    if mode == "outro" and row["lat"] is not None and row["lng"] is not None:
        if row["place_approx"]:
            return grid_center(row["lat"], row["lng"]), True
        return (row["lat"], row["lng"]), False
    return None, False          # "Não mostrar no mapa"


def distance_point(row):
    """O ponto que conta para "Perto de mim": o público, ou o da igreja para quem não aparece no mapa."""
    point, _ = public_point(row)
    if point is None and row["g_lat"] is not None and row["g_lng"] is not None:
        point = (row["g_lat"], row["g_lng"])
    return point


def km_between(a, b):
    lat1, lng1, lat2, lng2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lng2 - lng1) / 2) ** 2
    return 6371.0 * 2 * math.asin(min(1.0, math.sqrt(h)))


def fold(text):
    return unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode().lower()


def short_money(cents):
    """R$ 18.430: reais inteiros, como na tela."""
    cents = max(0, int(cents or 0))
    return fundraising.money(cents - cents % 100, True)


def left_text(ends_on, today=None):
    """'faltam 19 dias', 'termina hoje' ou 'sem prazo' (minúsculo, depois de um ·)."""
    left, _ = fund_page.days_left(ends_on, today)
    if not left:
        return "sem prazo"
    return left[:1].lower() + left[1:]


def card(row, origin=None, today=None):
    """Um item da lista, do mapa e da página da igreja, só com o que é público."""
    raised = max(0, row["raised_cents"] or 0)
    goal = row["goal"] or 0
    pct = int(100 * raised / goal) if goal else 0
    point, approx = public_point(row)
    near = distance_point(row)
    km = km_between(origin, near) if origin and near else None
    path = fund_page.path_of(row)
    city = f"{row['g_city']} ({row['g_uf']})" if row["g_city"] else ""
    return {"id": row["id"], "title": row["title"], "summary": row["summary"], "category": row["category"],
            "category_name": fundraising.CATEGORY_NAMES.get(row["category"], ""), "status": row["status"],
            "path": path, "church": row["g_name"], "church_slug": row["g_slug"], "city": city, "uf": row["g_uf"],
            "raised": raised, "goal": goal, "reserve": row["reserve_cents"] or 0, "pct": pct, "fill": min(pct, 100), "count": row["paid_count"] or 0,
            "raised_text": short_money(raised), "goal_text": short_money(goal), "left": left_text(row["ends_on"], today),
            "ends_on": row["ends_on"], "published_at": row["published_at"] or 0, "status_at": row["status_at"],
            "cover": (url_for("fund_campaigns.photo", cid=row["id"], pid=row["cover_id"]) if row["cover_id"] else None),
            "cover_alt": row["cover_alt"] or "", "point": point, "approx": approx, "on_map": point is not None,
            "km": km, "km_text": (f"{km:.0f} km" if km >= 1 else "menos de 1 km") if km is not None else "",
            "aria": f"{short_money(raised)} de {short_money(goal)}, {pct} por cento"}


# ───────── filtros
def _float(value):
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    return out if math.isfinite(out) else None


def read_filters(args, user=None):
    """Os filtros da lista e do mapa, já limpos. A posição de "Perto de mim" é arredondada (cerca de 1 km) e não é gravada."""
    q = " ".join((args.get("q") or "").split())[:60]
    cat = args.get("cat") if args.get("cat") in fundraising.CATEGORY_NAMES else ""
    uf = (args.get("uf") or "").upper()
    uf = uf if uf in UF_NAMES else ""
    near = bool(args.get("perto"))
    lat, lng = _float(args.get("lat")), _float(args.get("lng"))
    origin = None
    if near and lat is not None and lng is not None and -90 <= lat <= 90 and -180 <= lng <= 180:
        origin = (round(lat, 2), round(lng, 2))
    return {"q": q, "cat": cat, "uf": uf, "perto": near, "origin": origin, "quase": bool(args.get("quase")),
            "terminando": bool(args.get("terminando")), "sigo": bool(args.get("sigo")) and user is not None,
            "box": read_box(args)}


def active(f):
    """Algum filtro ligado (a lista deixa de ser a página indexável)."""
    return bool(f["q"] or f["cat"] or f["uf"] or f["perto"] or f["quase"] or f["terminando"] or f["sigo"] or f["box"])


def home_uf(db, user):
    """O estado da pessoa para "Perto de mim" sem localização: o da igreja principal, senão o da cidade do perfil."""
    if not user:
        return ""
    import churches
    home = churches._home_city(db, user)
    if not home:
        return ""
    if home[1]:
        return home[1]
    row = db.execute("SELECT uf FROM church_profiles WHERE city_key=? GROUP BY uf ORDER BY count(*) DESC LIMIT 1", (home[2],)).fetchone()
    return row["uf"] if row else ""


def open_rows(db, f, user=None):
    """As campanhas abertas com os filtros que o banco resolve (categoria, estado, prazo, igrejas que sigo). Uma ida ao banco."""
    sql, args = _select() + " WHERE c.status=?", _live_args() + [OPEN]
    if f["cat"]:
        sql += " AND c.category=?"
        args.append(f["cat"])
    if f["uf"]:
        sql += " AND p.uf=?"
        args.append(f["uf"])
    if f["terminando"]:
        today = fcamp.today()
        sql += " AND c.ends_on!='' AND c.ends_on>=? AND c.ends_on<=?"
        args += [today.isoformat(), (today + timedelta(days=ENDING_DAYS)).isoformat()]
    if f["sigo"] and user:
        sql += """ AND c.group_id IN (SELECT group_id FROM group_members WHERE user_id=?
                                      UNION SELECT group_id FROM church_members WHERE user_id=? AND status='ativo')"""
        args += [user["id"], user["id"]]
    sql += " ORDER BY c.published_at DESC, c.id DESC LIMIT ?"
    args.append(SCAN)
    return db.execute(sql, args).fetchall()


def _matches(row, words):
    hay = fold(" ".join((row["title"] or "", row["summary"] or "", row["g_name"] or "", row["g_city"] or "", row["g_uf"] or "",
                         UF_NAMES.get(row["g_uf"] or "", ""), fundraising.CATEGORY_NAMES.get(row["category"], ""),
                         row["place_label"] or "" if row["place_mode"] == "outro" else "")))
    return all(w in hay for w in words)


def listing(db, f, user=None, today=None):
    """Os itens da lista com os filtros, na ordem certa: perto primeiro, ou mais perto da meta, ou terminando antes, ou os mais
    novos. Uma ida ao banco."""
    rows = open_rows(db, f, user)
    words = re.findall(r"\w+", fold(f["q"]))
    if words:
        rows = [r for r in rows if _matches(r, words)]
    items = [card(r, f["origin"], today) for r in rows]
    if f["box"]:                            # "Buscar nesta área": só o ponto público conta, como em /campanhas/dados
        items = [i for i in items if i["on_map"] and in_box(i["point"], f["box"])]
    if f["quase"]:
        items = [i for i in items if ALMOST_PCT <= i["pct"] < 100]
    if f["origin"]:
        items = [i for i in items if i["km"] is not None and i["km"] <= NEAR_KM]
        items.sort(key=lambda i: (i["km"], -i["published_at"]))
    elif f["quase"]:
        items.sort(key=lambda i: -i["pct"])
    elif f["terminando"]:
        items.sort(key=lambda i: (i["ends_on"], -i["published_at"]))
    return items


def in_box(point, box):
    import events
    return events._in_box(point, box)


def read_box(args):
    """O recorte do mapa (sul, norte, oeste, leste) ou None. Arredondado a 5 casas (cerca de 1 m), para que a lista, a
    paginação e os pinos usem exatamente o mesmo recorte."""
    vals = [_float(args.get(k)) for k in ("w", "s", "e", "n")]
    if any(v is None for v in vals):
        return None
    w, s, e, n = (round(v, 5) for v in vals)
    return (min(s, n), max(s, n), w, e)


def pin(item):
    """O que o mapa recebe de uma campanha: o ponto público, nunca o exato de uma campanha de local aproximado."""
    lat, lng = item["point"]
    return {"id": item["id"], "title": item["title"], "church": item["church"], "city": item["city"], "lat": lat, "lng": lng,
            "approx": item["approx"], "radius": AREA_M if item["approx"] else 0, "pct": item["pct"], "fill": item["fill"],
            "raised": item["raised_text"], "goal": item["goal_text"], "left": item["left"], "km": item["km_text"],
            "url": item["path"] + "?de=mapa", "thumb": (item["cover"] + "?v=mini") if item["cover"] else ""}


def empty_text(db, f):
    """A frase do estado sem resultado: "Nenhuma campanha de Missões em Campinas." """
    text = "Nenhuma campanha"
    if f["cat"]:
        text += f" de {fundraising.CATEGORY_NAMES[f['cat']]}"
    if f["q"]:
        import churches
        city = db.execute("SELECT city FROM church_profiles WHERE city_key=? LIMIT 1", (churches.key(f["q"], False),)).fetchone()
        text += f" em {city['city']}" if city else f" para “{f['q']}”"
    if f["uf"]:
        text += f" em {UF_NAMES[f['uf']]}"
    extra = [label for on, label in ((f["terminando"], f"terminando nos próximos {ENDING_DAYS} dias"), (f["quase"], "perto da meta"),
                                     (f["sigo"], "nas igrejas que você segue")) if on]
    return text + (" " + " e ".join(extra) if extra else "") + "."


# ───────── telas
def _visible_or_404(db, user):
    if not fund_sign.module_visible(db, user):
        abort(404)


def _no_index(resp):
    resp.headers["X-Robots-Tag"] = "noindex"
    return resp


def _link(f, view, **change):
    """O endereço da lista trocando só alguns parâmetros (os outros filtros continuam)."""
    params = {"q": f["q"], "cat": f["cat"], "uf": f["uf"], "quase": 1 if f["quase"] else None,
              "terminando": 1 if f["terminando"] else None, "sigo": 1 if f["sigo"] else None,
              "perto": 1 if f["perto"] else None, "lat": f["origin"][0] if f["origin"] else None,
              "lng": f["origin"][1] if f["origin"] else None, "ver": "mapa" if view == "mapa" else None}
    if f["box"]:                            # a área de "Buscar nesta área" continua na paginação e nos filtros
        params.update(w=f["box"][2], s=f["box"][0], e=f["box"][3], n=f["box"][1])
    params.update(change)
    if not params.get("perto"):
        params["lat"] = params["lng"] = None
    return url_for("fund_map.index", **{k: v for k, v in params.items() if v not in (None, "")})


def chips(f, view, user):
    """Os filtros em linha da tela: ligar um liga só ele (as categorias trocam entre si)."""
    out = [{"key": "perto", "label": "Perto de mim", "on": f["perto"], "near": True,
            "url": _link(f, view, perto=None if f["perto"] else 1, uf=None if f["perto"] else f["uf"])},
           {"key": "terminando", "label": f"Termina em {ENDING_DAYS} dias", "on": f["terminando"],
            "url": _link(f, view, terminando=None if f["terminando"] else 1)},
           {"key": "quase", "label": "Quase lá", "on": f["quase"], "url": _link(f, view, quase=None if f["quase"] else 1)}]
    for key in CATEGORY_CHIPS:
        on = f["cat"] == key
        out.append({"key": "cat", "label": fundraising.CATEGORY_NAMES[key], "on": on, "url": _link(f, view, cat=None if on else key)})
    if user:
        out.append({"key": "sigo", "label": "Igrejas que sigo", "on": f["sigo"], "url": _link(f, view, sigo=None if f["sigo"] else 1)})
    return out


@bp.get("/campanhas")
def index():
    """Lista e mapa de campanhas. Abre sem conta e com a comunidade fechada, como a página da campanha."""
    db = get_db()
    user = current_user()
    _visible_or_404(db, user)
    args = request.args
    f = read_filters(args, user)
    view = "mapa" if args.get("ver") == "mapa" else "lista"
    denied = f["perto"] and not f["origin"]
    if denied and not f["uf"]:              # sem a posição: o estado da pessoa, se o site sabe
        f["uf"] = home_uf(db, user)
    items = listing(db, f, user)
    try:
        page = max(1, int(args.get("pagina") or 1))
    except ValueError:
        page = 1
    shown = items[(page - 1) * PAGE: page * PAGE]
    more = max(0, len(items) - page * PAGE)
    filtered = active(f)
    indexable = not filtered and view == "lista" and page == 1 and not any(k in args for k in FILTERS + ("pagina", "ver"))
    empty = None
    if not items:
        if f["box"]:
            empty = {"kind": "area", "text": "Nenhuma campanha nesta área.", "action": "Ver todas as campanhas",
                     "url": _link(f, view, w=None, s=None, e=None, n=None)}
        elif f["origin"]:
            empty = {"kind": "perto", "text": "Nenhuma campanha aberta perto daqui.", "action": "Ver as de todo o Brasil",
                     "url": url_for("fund_map.index")}
        elif filtered:
            empty = {"kind": "filtro", "text": empty_text(db, f), "action": "Limpar filtros", "url": url_for("fund_map.index")}
        else:
            empty = {"kind": "vazio", "text": "Nenhuma campanha aberta agora.", "action": "", "url": ""}
    import events
    ctx = dict(f=f, view=view, items=shown, total=len(items), more=more, page=page, chips=chips(f, view, user), empty=empty,
               denied=denied, uf_names=UF_NAMES, indexable=indexable, map=events._map_attrs(), user=user,
               link=lambda **change: _link(f, view, **change),
               lista_url=_link(f, "lista", pagina=None), mapa_url=_link(f, "mapa", pagina=None),
               more_url=_link(f, view, pagina=page + 1) if more else "", data_url=url_for("fund_map.data"),
               heading=heading(len(items), f),
               all_area_url=_link(f, view, w=None, s=None, e=None, n=None) if f["box"] else "")
    resp = current_app.make_response(render_template("fund_map.html", **ctx))
    if not indexable:
        _no_index(resp)
    return resp


def heading(n, f):
    if not n:
        return "Nenhuma campanha"
    word = "campanha aberta" if n == 1 else "campanhas abertas"
    where = " nesta área" if f["box"] else " perto de você" if f["origin"] else (f" em {UF_NAMES[f['uf']]}" if f["uf"] else "")
    return f"{n} {word}{where}"


@bp.get("/campanhas/dados")
def data():
    """Os pinos do mapa no recorte w, s, e, n, com os filtros da lista. Só campanhas abertas e só o ponto público."""
    db = get_db()
    user = current_user()
    _visible_or_404(db, user)
    f = read_filters(request.args, user)
    if f["perto"] and not f["origin"] and not f["uf"]:
        f["uf"] = home_uf(db, user)
    items = [i for i in listing(db, f, user) if i["on_map"]]          # o recorte (w, s, e, n) já vem em f["box"]
    resp = jsonify(pins=[pin(i) for i in items], total=len(items))
    resp.headers["Cache-Control"] = "private, no-store" if user else "public, max-age=60"
    return _no_index(resp)


# ───────── página da igreja
def church_rows(db, group_id):
    """As campanhas públicas da igreja (abertas primeiro, das mais novas), com o que entrou. Uma ida ao banco."""
    marks = ",".join("?" * len(PUBLIC))
    return db.execute(_select() + f""" WHERE c.group_id=? AND c.status IN ({marks})
                                       ORDER BY c.status='aberta' DESC, c.status='pausada' DESC,
                                                CASE WHEN c.status IN ('aberta','pausada') THEN c.published_at ELSE c.status_at END DESC, c.id DESC""",
                      _live_args() + [group_id, *PUBLIC]).fetchall()


def closed_text(item):
    if item["status"] == "concluida":
        return f"Contas apresentadas em {fund_page._when(item['status_at'])}"
    if item["status"] == "encerrada":
        return f"Encerrada em {fund_page._when(item['status_at'])}"
    return "Contribuições pausadas" if item["pause_kind"] else "Contribuições pausadas pela igreja"


def church_block(db, grp, user):
    """O bloco de campanhas do Início da página da igreja, ou None (módulo desligado, igreja escondida, nenhuma aberta)."""
    if not grp or grp.get("hidden") or not fund_sign.module_visible(db, user):
        return None
    items = [card(r) for r in church_rows(db, grp["id"])]
    opened = [i for i in items if i["status"] == OPEN]
    if not opened:
        return _team_entry(db, grp, user, len(items))
    feat = opened[0]
    camp_items = fund_page.items_of(db, feat["id"])
    prog = fund_page.progress(camp_items, feat["goal"], feat["reserve"], feat["raised"], feat["count"])
    closed = [dict(i, when=closed_text(i)) for i in items if i["status"] in CLOSED][:CHURCH_CLOSED_SHOWN]
    strip = None
    if user:                       # a faixa da equipe (final/igreja.html): comentários esperando, Nova campanha e o painel (etapa 13)
        import fund_panel
        strip = fund_panel.church_strip(db, feat["id"], user)
        if strip:
            strip["new_url"] = url_for("fund_connect.church_home", slug=grp["slug"]) + "#campanhas" if fcamp.can_edit(db, grp, user) else ""
    return {"feat": feat, "prog": prog, "others": opened[1:CHURCH_OPEN_SHOWN], "closed": closed, "count": len(items),
            "all_url": url_for("fund_map.church_all", slug=grp["slug"]), "money": fundraising.money, "strip": strip}


def _team_entry(db, grp, user, count):
    """Sem campanha aberta o bloco some para o público, mas a equipe que cria vê por onde começar, e o dono do site vê
    onde fica a arrecadação desta igreja. Sem isso, o caminho para criar uma campanha ficava só em Gerenciar."""
    if not user:
        return None
    home = url_for("fund_connect.church_home", slug=grp["slug"])
    if fcamp.can_edit(db, grp, user):
        return {"team_only": "equipe", "new_url": home + "#campanhas", "count": count,
                "all_url": url_for("fund_map.church_all", slug=grp["slug"])}
    if _is_owner(user):
        return {"team_only": "dono_site", "new_url": home, "count": count,
                "all_url": url_for("fund_map.church_all", slug=grp["slug"])}
    return None


@bp.app_template_global("fund_church_block")
def _church_block_global(grp):
    return church_block(get_db(), dict(grp) if grp else None, current_user())


def _church_or_404(db, slug, user):
    g = db.execute("""SELECT g.*, p.city, p.uf FROM groups g JOIN church_profiles p ON p.group_id=g.id WHERE g.slug=?""", (slug,)).fetchone()
    if g is None or (g["hidden"] and not (user and _is_owner(user))):
        abort(404)
    return dict(g)


@bp.get("/comunidade/g/<slug>/campanhas")
def church_all(slug):
    """Todas as campanhas da igreja: as abertas e as encerradas, com o que cada uma recebeu."""
    db = get_db()
    user = current_user()
    _visible_or_404(db, user)
    g = _church_or_404(db, slug, user)
    items = [card(r) for r in church_rows(db, g["id"])]
    opened = [i for i in items if i["status"] in ("aberta", "pausada")]
    closed = [dict(i, when=closed_text(i)) for i in items if i["status"] in CLOSED]
    team = fcamp.can_edit(db, g, user)
    last = None
    if team and not opened and closed:
        row = fund_page.load(db, closed[0]["id"])
        term = fund_page.signed_term(db, row) if row else None
        last = {"when": fund_page._when(closed[0]["status_at"]), "proof": term["proof_until"] if term else None}
    resp = current_app.make_response(render_template("fund_church_campaigns.html", grp=g, opened=opened, closed=closed, team=team, last=last,
                                                     church_url=url_for("social.group", slug=g["slug"]), money=fundraising.money))
    if not items or g["hidden"]:
        _no_index(resp)
    if team:
        resp.headers["Cache-Control"] = "private, no-store"
    return resp


# ───────── lista de igrejas
@bp.app_template_global("fund_directory_on")
def _directory_on():
    return fund_sign.module_visible(get_db(), current_user())


# ───────── transmissão ao vivo
def live_options(db, live, user):
    """Para a caixa da equipe na sala: as campanhas abertas da igreja que dá para fixar e a fixada. None sem o módulo."""
    if not live or not fund_sign.module_visible(db, user):
        return None
    rows = db.execute("SELECT id, title FROM fund_campaigns WHERE group_id=? AND status=? ORDER BY published_at DESC, id DESC",
                      (live["group_id"], OPEN)).fetchall()
    pinned = live.get("fund_campaign_id")
    if not rows and not pinned:
        return None
    return {"options": [dict(r) for r in rows], "pinned": pinned}


@bp.app_template_global("fund_live_options")
def _live_options_global(live):
    return live_options(get_db(), live, current_user())


def live_strip(db, live, user):
    """A faixa da campanha fixada na transmissão, ou None. Só a campanha da própria igreja, aberta, com o módulo ligado."""
    cid = live.get("fund_campaign_id") if live else None
    if not cid or not fund_sign.module_visible(db, user):
        return None
    camp = fund_page.load(db, cid)
    if camp is None or camp["group_id"] != live["group_id"] or camp["status"] != OPEN or camp["g_hidden"] or camp["g_city"] is None:
        return None
    import fund_give
    items = fund_page.items_of(db, cid)
    got = fund_page.received(db, camp)
    prog = fund_page.progress(items, camp["goal_cents"], camp["reserve_cents"], got["cents"], got["count"])
    give = fund_give.sheet(db, camp, user, {})
    return {"camp": camp, "path": fund_page.path_of(camp), "prog": prog, "give": give,
            "person": fund_give.default_person(db, user) if give["can"] else None, "money": fund_give.money,
            "name_modes": fund_give.NAME_MODES, "consent_text": fund_give.CONSENT_TEXT,
            "raised_text": short_money(got["cents"]), "goal_text": short_money(prog["goal"])}


@bp.app_template_global("fund_live_strip")
def _live_strip_global(live):
    return live_strip(get_db(), live, current_user())


@bp.post("/comunidade/ao-vivo/<int:live_id>/campanha")
@login_required
def live_pin(live_id):
    """A equipe com a permissão 'lives' fixa (ou tira) uma campanha aberta da própria igreja na transmissão."""
    import community
    import lives
    import staff
    community.gate()
    db = get_db()
    user = current_user()
    live = lives._load(db, live_id, user)
    staff.require(db, live["group_id"], user, "lives")
    _visible_or_404(db, user)
    back = url_for("social.live_room", live_id=live_id) + "#equipe"
    if request.form.get("acao") == "tirar":
        with db:
            db.execute("UPDATE lives SET fund_campaign_id=NULL WHERE id=?", (live_id,))
            staff.log(db, live["group_id"], user, "Campanha tirada da transmissão", live["title"])
        flash("A campanha saiu da transmissão.")
        return redirect(back, code=303)
    try:
        cid = int(request.form.get("campanha") or 0)
    except ValueError:
        cid = 0
    row = db.execute("SELECT id, title FROM fund_campaigns WHERE id=? AND group_id=? AND status=?", (cid, live["group_id"], OPEN)).fetchone()
    if row is None:
        flash("Escolha uma campanha aberta da igreja.")
        return redirect(back, code=303)
    with db:
        db.execute("UPDATE lives SET fund_campaign_id=? WHERE id=?", (row["id"], live_id))
        staff.log(db, live["group_id"], user, "Campanha fixada na transmissão", row["title"])
    flash("Campanha fixada. Quem assiste vê a faixa com Contribuir.")
    return redirect(back, code=303)
