"""Amizades da comunidade: pedido e aceite, amigos de amigos, sugestões, bloqueio e o sino de avisos.

Amizade é mútua (como no Facebook). Seguir continua existindo para quem liga "permitir seguidores" e para páginas.
Cada publicação tem um público: público, amigos, amigos de amigos ou só eu. As regras de quem vê o quê ficam aqui
(`visible_sql`) para o feed, o perfil e a página da publicação usarem a mesma conta.
"""
import time

from flask import Blueprint, abort, current_app, flash, jsonify, redirect, render_template, request, url_for

from accounts import current_user, login_required
from community import gate
import core
from core import get_db

bp = Blueprint("friends", __name__)

AUDIENCES = {"publico": "Público", "amigos": "Amigos", "fof": "Amigos de amigos", "eu": "Só eu"}
DEFAULT_AUDIENCE = "amigos"
WHO_CAN_REQUEST = {"todos": "Qualquer pessoa", "fof": "Só amigos de amigos"}
LIST_VISIBILITY = {"todos": "Todos", "amigos": "Só amigos", "eu": "Só eu"}
REQUESTS_PER_DAY, MAX_PENDING = 30, 100
SUGGESTIONS = 12


def init_friends(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS friendships (
            a INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, b INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            requested_by INTEGER NOT NULL, status TEXT NOT NULL DEFAULT 'pendente' CHECK(status IN ('pendente','amigos')),
            created INTEGER NOT NULL, accepted INTEGER, CHECK(a < b), PRIMARY KEY(a, b)
        );
        CREATE INDEX IF NOT EXISTS friendships_b ON friendships(b, status);
        CREATE INDEX IF NOT EXISTS friendships_requester ON friendships(requested_by, status, created);
        CREATE VIEW IF NOT EXISTS friend_edges AS
            SELECT a AS u, b AS f FROM friendships WHERE status='amigos'
            UNION ALL SELECT b AS u, a AS f FROM friendships WHERE status='amigos';
        CREATE TABLE IF NOT EXISTS user_blocks (
            blocker_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, blocked_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            created INTEGER NOT NULL, PRIMARY KEY(blocker_id, blocked_id)
        );
        CREATE INDEX IF NOT EXISTS user_blocks_blocked ON user_blocks(blocked_id);
        CREATE TABLE IF NOT EXISTS social_prefs (
            user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
            who_can_request TEXT NOT NULL DEFAULT 'todos', friends_list TEXT NOT NULL DEFAULT 'amigos',
            allow_followers INTEGER NOT NULL DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS suggestion_dismissals (
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, target_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            created INTEGER NOT NULL, PRIMARY KEY(user_id, target_id)
        );
        CREATE TABLE IF NOT EXISTS notifications (
            id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            kind TEXT NOT NULL, actor_id INTEGER REFERENCES users(id) ON DELETE CASCADE, ref INTEGER,
            created INTEGER NOT NULL, read_at INTEGER
        );
        CREATE INDEX IF NOT EXISTS notifications_user ON notifications(user_id, id DESC);
    """)
    have = {r["name"] for r in db.execute("PRAGMA table_info(social_prefs)")}
    for column, ddl in (("birthdate", "TEXT"), ("birthday_visibility", "TEXT NOT NULL DEFAULT 'amigos'"), ("cover_media", "TEXT"),
                        ("share_today", "INTEGER NOT NULL DEFAULT 1")):
        if column not in have:
            db.execute(f"ALTER TABLE social_prefs ADD COLUMN {column} {ddl}")
    # Segundo alvo do aviso (arrecadação, etapa 10: o resumo do dia aponta a campanha em ref e o registro do resumo em ref2).
    if "ref2" not in {r["name"] for r in db.execute("PRAGMA table_info(notifications)")}:
        db.execute("ALTER TABLE notifications ADD COLUMN ref2 INTEGER")


def _now():
    return int(time.time())


def _pair(x, y):
    return (x, y) if x < y else (y, x)


# ───────── consultas usadas pelo feed, perfis e publicações
# Visibilidade de uma publicação `p` para o visitante de id `?` (0 = visitante sem conta). Recebe o id 6 vezes.
VISIBLE_SQL = """(
    (p.user_id=?
     OR (p.group_id IS NOT NULL AND (EXISTS (SELECT 1 FROM groups gv WHERE gv.id=p.group_id AND gv.privacy='publica')
                                     OR EXISTS (SELECT 1 FROM group_members gm WHERE gm.group_id=p.group_id AND gm.user_id=?)))
     OR (p.group_id IS NULL AND p.audience='publico')
     OR (p.audience='amigos' AND EXISTS (SELECT 1 FROM friend_edges e WHERE e.u=p.user_id AND e.f=?))
     OR (p.audience='fof' AND (EXISTS (SELECT 1 FROM friend_edges e WHERE e.u=p.user_id AND e.f=?)
                              OR EXISTS (SELECT 1 FROM friend_edges e1 JOIN friend_edges e2 ON e2.u=e1.f WHERE e1.u=p.user_id AND e2.f=?))))
    AND NOT EXISTS (SELECT 1 FROM user_blocks k WHERE (k.blocker_id=? AND k.blocked_id=p.user_id) OR (k.blocker_id=p.user_id AND k.blocked_id=?))
)"""


def visible_args(user):
    return ((user["id"] if user else 0),) * 7


def blocked_between(db, x, y):
    return core.page_memo(("bloqueio", min(x, y), max(x, y)), lambda: bool(db.execute(
        "SELECT 1 FROM user_blocks WHERE (blocker_id=? AND blocked_id=?) OR (blocker_id=? AND blocked_id=?)", (x, y, y, x)).fetchone()))


def state(db, me, other):
    """'eu' | 'amigos' | 'enviado' | 'recebido' | 'bloqueado' | 'nenhum'."""
    if me == other:
        return "eu"
    if blocked_between(db, me, other):
        return "bloqueado"
    a, b = _pair(me, other)
    row = db.execute("SELECT status, requested_by FROM friendships WHERE a=? AND b=?", (a, b)).fetchone()
    if row is None:
        return "nenhum"
    if row["status"] == "amigos":
        return "amigos"
    return "enviado" if row["requested_by"] == me else "recebido"


def is_friend(db, x, y):
    a, b = _pair(x, y)
    return bool(db.execute("SELECT 1 FROM friendships WHERE a=? AND b=? AND status='amigos'", (a, b)).fetchone())


def mutual_count(db, x, y):
    return db.execute("SELECT count(*) FROM friend_edges e1 JOIN friend_edges e2 ON e2.u=e1.f WHERE e1.u=? AND e2.f=?", (x, y)).fetchone()[0]


def prefs(db, user_id):
    row = core.page_memo(("social_prefs", user_id), lambda: db.execute("SELECT * FROM social_prefs WHERE user_id=?", (user_id,)).fetchone())
    return dict(row) if row else {"user_id": user_id, "who_can_request": "todos", "friends_list": "amigos", "allow_followers": 0,
                                  "birthdate": None, "birthday_visibility": "amigos", "cover_media": None, "share_today": 1}


def set_pref(db, user_id, column, value):
    assert column in {"birthdate", "birthday_visibility", "cover_media", "share_today"}
    with db:
        db.execute("INSERT OR IGNORE INTO social_prefs(user_id) VALUES(?)", (user_id,))
        db.execute(f"UPDATE social_prefs SET {column}=? WHERE user_id=?", (value, user_id))


# ───────── idade: a comunidade é para quem tem 12 anos ou mais (abaixo disso é criança, LGPD art. 14)
MIN_AGE = 12
BIRTHDAY_VISIBILITY = {"amigos": "Amigos veem dia e mês", "ninguem": "Ninguém vê"}


def age(birthdate, today=None):
    from datetime import date
    born = date.fromisoformat(birthdate)
    today = today or date.today()
    return today.year - born.year - ((today.month, today.day) < (born.month, born.day))


def parse_birthdate(text):
    """'AAAA-MM-DD' de um campo de data. Devolve a data ISO ou levanta ValueError com a mensagem para a pessoa."""
    from datetime import date
    try:
        born = date.fromisoformat((text or "").strip())
    except ValueError:
        raise ValueError("Informe sua data de nascimento.")
    if born > date.today() or born.year < 1900:
        raise ValueError("Confira a data de nascimento.")
    return born.isoformat()


def save_prefs(db, user_id, form):
    who = form.get("who_can_request") if form.get("who_can_request") in WHO_CAN_REQUEST else "todos"
    lst = form.get("friends_list") if form.get("friends_list") in LIST_VISIBILITY else "amigos"
    with db:
        db.execute("""INSERT INTO social_prefs(user_id,who_can_request,friends_list,allow_followers) VALUES(?,?,?,?)
                      ON CONFLICT(user_id) DO UPDATE SET who_can_request=excluded.who_can_request, friends_list=excluded.friends_list,
                      allow_followers=excluded.allow_followers""", (user_id, who, lst, 1 if form.get("allow_followers") else 0))


def notify(db, user_id, kind, actor_id=None, ref=None):
    """Grava um aviso para o sino. Chamar dentro de uma transação já aberta."""
    if actor_id and (actor_id == user_id or blocked_between(db, user_id, actor_id)):
        return
    db.execute("INSERT INTO notifications(user_id,kind,actor_id,ref,created) VALUES(?,?,?,?,?)", (user_id, kind, actor_id, ref, _now()))
    _unread_cache.pop(user_id, None)          # o número do sino sobe já na próxima página, sem esperar o cache vencer


def unread(db, user):
    if not user:
        return 0
    return db.execute("SELECT count(*) FROM notifications WHERE user_id=? AND read_at IS NULL", (user["id"],)).fetchone()[0]


_unread_cache = {}          # user_id -> (instante, contagem)
UNREAD_TTL = 45


def unread_cached(user):
    """Número de avisos para a barra de abas, que aparece em todas as páginas do site. Fica 45 s na memória
    para não custar uma ida ao banco a cada página; abrir os avisos zera na hora."""
    if not user:
        return 0
    now = time.time()
    hit = _unread_cache.get(user["id"])
    if hit and now - hit[0] < UNREAD_TTL:
        return hit[1]
    count = unread(get_db(), user)
    if len(_unread_cache) > 5000:
        _unread_cache.clear()
    _unread_cache[user["id"]] = (now, count)
    return count


_PERSON = """SELECT u.id, COALESCE(NULLIF(pr.display_name,''), u.name) AS name, pr.handle, pr.city, pr.church, pr.visibility, pr.avatar_version AS av
             FROM users u LEFT JOIN user_profiles pr ON pr.user_id=u.id WHERE u.disabled=0"""


_suggest_cache = {}
SUGGEST_TTL = 180


def suggestions(db, me, limit=SUGGESTIONS):
    """Pessoas que talvez você conheça. O cálculo (amigos de amigos) é o mais caro da comunidade, então fica guardado
    por alguns minutos por pessoa; quem virou amigo, recebeu pedido, foi bloqueado ou dispensado sai na hora (filtro barato)."""
    from flask import current_app
    hit = _suggest_cache.get(me)
    if hit and hit[0] > time.monotonic() and not current_app.config.get("TESTING"):
        gone = {r[0] for r in db.execute("""SELECT f FROM friend_edges WHERE u=:me
                  UNION SELECT CASE WHEN a=:me THEN b ELSE a END FROM friendships WHERE (a=:me OR b=:me) AND status='pendente'
                  UNION SELECT blocked_id FROM user_blocks WHERE blocker_id=:me UNION SELECT blocker_id FROM user_blocks WHERE blocked_id=:me
                  UNION SELECT target_id FROM suggestion_dismissals WHERE user_id=:me""", {"me": me})}
        return _people(db, [x for x in hit[1] if x["id"] not in gone][:limit])
    out = _compute_suggestions(db, me, max(limit, SUGGESTIONS))
    if len(_suggest_cache) > 5000:
        _suggest_cache.clear()
    _suggest_cache[me] = (time.monotonic() + SUGGEST_TTL, out)
    return _people(db, out[:limit])


def _compute_suggestions(db, me, limit):
    excluded = """SELECT f FROM friend_edges WHERE u=:me
                  UNION SELECT CASE WHEN a=:me THEN b ELSE a END FROM friendships WHERE (a=:me OR b=:me) AND status='pendente'
                  UNION SELECT blocked_id FROM user_blocks WHERE blocker_id=:me
                  UNION SELECT blocker_id FROM user_blocks WHERE blocked_id=:me
                  UNION SELECT target_id FROM suggestion_dismissals WHERE user_id=:me
                  UNION SELECT :me"""
    out, seen = [], set()
    rows = db.execute(f"""SELECT e2.f AS id, count(DISTINCT e1.f) AS mutual FROM friend_edges e1 JOIN friend_edges e2 ON e2.u=e1.f
                          JOIN users u ON u.id=e2.f AND u.disabled=0
                          WHERE e1.u=:me AND e2.f NOT IN ({excluded}) GROUP BY e2.f ORDER BY mutual DESC, e2.f LIMIT 40""", {"me": me}).fetchall()
    for r in rows:
        out.append({"id": r["id"], "reason": f"{r['mutual']} amigo{'s' if r['mutual'] > 1 else ''} em comum", "mutual": r["mutual"]})
        seen.add(r["id"])
    if len(out) < limit:
        for r in db.execute(f"""SELECT m2.user_id AS id, min(g.name) AS gname FROM group_members m1 JOIN group_members m2 ON m2.group_id=m1.group_id
                                JOIN groups g ON g.id=m1.group_id AND g.hidden=0 AND g.id NOT IN (SELECT group_id FROM church_profiles) JOIN users u ON u.id=m2.user_id AND u.disabled=0
                                WHERE m1.user_id=:me AND m2.user_id NOT IN ({excluded}) GROUP BY m2.user_id LIMIT 40""", {"me": me}):
            if r["id"] not in seen:
                out.append({"id": r["id"], "reason": f"Também está em {r['gname']}", "mutual": 0})
                seen.add(r["id"])
    if len(out) < limit:
        mine = db.execute("SELECT church, city FROM user_profiles WHERE user_id=?", (me,)).fetchone()
        for field, label in (("church", "Mesma igreja"), ("city", "Mesma cidade")):
            value = (mine[field] or "").strip() if mine else ""
            if not value:
                continue
            # Só perfis que não são privados: usar a igreja ou a cidade de um perfil privado revelaria o que a pessoa escondeu.
            for r in db.execute(f"""SELECT pr.user_id AS id FROM user_profiles pr JOIN users u ON u.id=pr.user_id AND u.disabled=0
                                    WHERE pr.{field}=:value COLLATE NOCASE AND pr.visibility!='private' AND pr.handle IS NOT NULL
                                    AND pr.user_id NOT IN ({excluded}) LIMIT 20""", {"me": me, "value": value}):
                if r["id"] not in seen:
                    out.append({"id": r["id"], "reason": label, "mutual": 0})
                    seen.add(r["id"])
    return out[:limit]


def _people(db, items):
    if not items:
        return []
    ids = [i["id"] for i in items]
    marks = ",".join("?" * len(ids))
    info = {r["id"]: dict(r) for r in db.execute(f"{_PERSON} AND u.id IN ({marks})", ids)}
    return [{**info[i["id"]], **i} for i in items if i["id"] in info]


def friends_of(db, user_id, limit=200):
    return db.execute(f"""{_PERSON} AND u.id IN (SELECT f FROM friend_edges WHERE u=?) ORDER BY name LIMIT ?""", (user_id, limit)).fetchall()


def can_see_list(db, owner_id, viewer):
    if viewer and viewer["id"] == owner_id:
        return True
    rule = prefs(db, owner_id)["friends_list"]
    return rule == "todos" or (rule == "amigos" and viewer is not None and is_friend(db, owner_id, viewer["id"]))


# ───────── rotas
def _target(db, handle):
    from social import _profile_by_handle
    return _profile_by_handle(db, handle)


def _back(fallback):
    back = request.form.get("voltar") or ""
    return back if back.startswith("/") and not back.startswith(("//", "/\\")) else fallback


@bp.post("/comunidade/u/<handle>/amizade")
@login_required
def friendship(handle):
    """acao = pedir | cancelar | aceitar | recusar | desfazer."""
    gate()
    from social import profile_for
    db = get_db()
    me = current_user()
    person = _target(db, handle)
    other = person["user_id"]
    if other == me["id"]:
        abort(400)
    back = _back(url_for("social.profile", handle=person["handle"]))
    action = request.form.get("acao", "")
    now_state = state(db, me["id"], other)
    a, b = _pair(me["id"], other)
    if action == "pedir":
        if now_state == "bloqueado":
            abort(404)
        if person["official"]:
            flash("A conta oficial não recebe pedidos de amizade. Toque em Seguir para ver as novidades no seu feed.")
            return redirect(back, code=303)
        if now_state == "recebido":
            action = "aceitar"               # os dois pediram: vira amizade
        elif now_state != "nenhum":
            return redirect(back, code=303)
        else:
            if prefs(db, other)["who_can_request"] == "fof" and mutual_count(db, me["id"], other) == 0:
                flash("Essa pessoa só aceita pedidos de amigos de amigos.")
                return redirect(back, code=303)
            sent = db.execute("SELECT count(*) FROM friendships WHERE requested_by=? AND created>?", (me["id"], _now() - 86400)).fetchone()[0]
            pending = db.execute("SELECT count(*) FROM friendships WHERE requested_by=? AND status='pendente'", (me["id"],)).fetchone()[0]
            if sent >= REQUESTS_PER_DAY or pending >= MAX_PENDING:
                flash("Você enviou muitos pedidos de amizade. Espere algumas respostas antes de enviar outros.")
                return redirect(back, code=303)
            profile_for(db, me)
            with db:
                db.execute("INSERT INTO friendships(a,b,requested_by,created) VALUES(?,?,?,?)", (a, b, me["id"], _now()))
                notify(db, other, "pedido", me["id"])
            flash("Pedido de amizade enviado.")
            return redirect(back, code=303)
    if action == "aceitar" and state(db, me["id"], other) == "recebido":
        profile_for(db, me)
        with db:
            db.execute("UPDATE friendships SET status='amigos', accepted=? WHERE a=? AND b=?", (_now(), a, b))
            db.execute("DELETE FROM notifications WHERE user_id=? AND actor_id=? AND kind='pedido'", (me["id"], other))
            notify(db, other, "aceite", me["id"])
        _unread_cache.pop(me["id"], None)
        import achievements
        achievements.after_social()          # quem pediu ganha a conquista na próxima ação; quem aceitou, agora
        flash("Agora vocês são amigos.")
    elif action in ("cancelar", "recusar", "desfazer") and now_state in {"cancelar": ("enviado",), "recusar": ("recebido",), "desfazer": ("amigos",)}[action]:
        with db:
            db.execute("DELETE FROM friendships WHERE a=? AND b=?", (a, b))
            if action == "cancelar":
                db.execute("DELETE FROM notifications WHERE user_id=? AND actor_id=? AND kind='pedido'", (other, me["id"]))
            if action == "recusar":
                db.execute("DELETE FROM notifications WHERE user_id=? AND actor_id=? AND kind='pedido'", (me["id"], other))
        for uid in (me["id"], other):          # os avisos apagados saem do número do sino na hora
            _unread_cache.pop(uid, None)
    return redirect(back, code=303)


@bp.post("/comunidade/u/<handle>/bloquear")
@login_required
def block(handle):
    gate()
    db = get_db()
    me = current_user()
    person = _target(db, handle)
    other = person["user_id"]
    if other == me["id"]:
        abort(400)
    have = db.execute("SELECT 1 FROM user_blocks WHERE blocker_id=? AND blocked_id=?", (me["id"], other)).fetchone()
    a, b = _pair(me["id"], other)
    with db:
        if have:
            db.execute("DELETE FROM user_blocks WHERE blocker_id=? AND blocked_id=?", (me["id"], other))
        else:
            db.execute("INSERT OR IGNORE INTO user_blocks(blocker_id,blocked_id,created) VALUES(?,?,?)", (me["id"], other, _now()))
            db.execute("DELETE FROM friendships WHERE a=? AND b=?", (a, b))
            db.execute("DELETE FROM follows WHERE (follower_id=? AND target_id=?) OR (follower_id=? AND target_id=?)", (me["id"], other, other, me["id"]))
            db.execute("DELETE FROM notifications WHERE (user_id=? AND actor_id=?) OR (user_id=? AND actor_id=?)", (me["id"], other, other, me["id"]))
            # Convites para eventos entre os dois também somem: bloquear encerra todo contato.
            db.execute("DELETE FROM event_invites WHERE (from_id=? AND to_id=?) OR (from_id=? AND to_id=?)", (me["id"], other, other, me["id"]))
    for uid in (me["id"], other):
        _unread_cache.pop(uid, None)
    flash("Desbloqueado." if have else "Bloqueado. Vocês não veem mais as publicações um do outro.")
    return redirect(url_for("friends.friends_page", aba="bloqueados") if have else url_for("social.feed"), code=303)


@bp.post("/comunidade/sugestoes/<int:user_id>/dispensar")
@login_required
def dismiss(user_id):
    gate()
    db = get_db()
    if not db.execute("SELECT 1 FROM users WHERE id=?", (user_id,)).fetchone():
        abort(404)               # conta que não existe (ou já excluída): antes era erro 500
    with db:
        db.execute("INSERT OR IGNORE INTO suggestion_dismissals(user_id,target_id,created) VALUES(?,?,?)", (current_user()["id"], user_id, _now()))
    return redirect(_back(url_for("friends.friends_page")), code=303)


@bp.get("/comunidade/amigos")
@login_required
def friends_page():
    gate()
    db = get_db()
    me = current_user()
    tab = request.args.get("aba") if request.args.get("aba") in ("pedidos", "amigos", "sugestoes", "bloqueados") else "pedidos"
    received = db.execute(f"""{_PERSON} AND u.id IN (SELECT requested_by FROM friendships WHERE (a=? OR b=?) AND status='pendente' AND requested_by!=?)""",
                          (me["id"],) * 3).fetchall()
    sent = db.execute(f"""{_PERSON} AND u.id IN (SELECT CASE WHEN a=? THEN b ELSE a END FROM friendships WHERE requested_by=? AND status='pendente')""",
                      (me["id"],) * 2).fetchall()
    if tab == "pedidos" and not received and not sent:
        tab = "sugestoes"
    data = {"received": [dict(r, mutual=mutual_count(db, me["id"], r["id"])) for r in received], "sent": sent}
    if tab == "amigos":
        data["friends"] = friends_of(db, me["id"])
    elif tab == "sugestoes":
        data["people"] = suggestions(db, me["id"])
    elif tab == "bloqueados":
        data["blocked"] = db.execute(f"{_PERSON} AND u.id IN (SELECT blocked_id FROM user_blocks WHERE blocker_id=?)", (me["id"],)).fetchall()
    return render_template("social_friends.html", tab=tab, section="amigos", **data)


@bp.get("/comunidade/u/<handle>/amigos")
def friend_list(handle):
    gate()
    db = get_db()
    viewer = current_user()
    person = _target(db, handle)
    if viewer and blocked_between(db, viewer["id"], person["user_id"]):
        abort(404)
    if not can_see_list(db, person["user_id"], viewer):
        abort(404)
    mine = {r["id"] for r in db.execute("SELECT f AS id FROM friend_edges WHERE u=?", (viewer["id"],))} if viewer else set()
    people = [dict(r, reason="Amigo em comum" if r["id"] in mine else "") for r in friends_of(db, person["user_id"])]
    return render_template("social_friend_list.html", person=person, people=people, section="perfil")


KIND_TEXT = {"pedido": "quer ser seu amigo", "aceite": "aceitou seu pedido de amizade", "comentario": "comentou sua publicação",
             "amem": "disse Amém à sua publicação", "orei": "orou pelo seu pedido", "oracao_respondida": "contou que o pedido pelo qual você orou foi respondido",
             "grupo_pedido": "pediu para entrar no grupo", "grupo_aceito": "aceitou você no grupo", "grupo_dono": "passou para você a responsabilidade pelo grupo",
             "curso_concluido": "concluiu o seu curso",
             "curso_aula_nova": "tem aula nova.", "curso_retomar": "está esperando você. Continue de onde parou.",
             "live_comecou": "está ao vivo agora.", "live_agendada": "foi agendada.", "live_cancelada": "foi cancelada.",
             "equipe_convite": "convidou você para a equipe de", "equipe_aceito": "aceitou o convite para a equipe de",
             "igreja_pedido": "pediu para ser membro da igreja", "igreja_aceito": "confirmou você como membro da igreja",
             "igreja_cargo": "registrou o seu cargo na igreja",
             "evento_lembrete": "começa em menos de um dia. Você confirmou presença.", "evento_vaga": "abriu uma vaga e sua presença foi confirmada.",
             "evento_cancelado": "foi cancelado pela organização.", "evento_convite": "convidou você para o evento",
             "denuncia_ok": "A equipe analisou a sua denúncia e retirou o conteúdo. Obrigado por cuidar da comunidade.",
             "suspensao": "Sua participação na comunidade foi suspensa pela equipe por desrespeitar as regras. Você continua podendo ler.",
             "hoje_amem": "disse Amém à sua reflexão de hoje", "story_amem": "disse Amém ao seu story",
             "story_mencao": "mencionou você num story",
             "story_retirado": "A equipe analisou uma denúncia e retirou um story seu por desrespeitar as regras da comunidade.",
             # Arrecadação (etapa 9). Sem valor e sem quem contribuiu: a tela da tesouraria mostra o resto.
             "campanha_reembolso_pedido": "Um pedido de reembolso chegou na campanha",
             "campanha_contestacao": "Uma contribuição com cartão foi contestada na campanha",
             "campanha_reembolso": "Você recebeu um reembolso da sua contribuição para a campanha"}


def _recent_notifications(db, me, limit=60):
    rows = db.execute("""SELECT n.*, COALESCE(NULLIF(pr.display_name,''), u.name) AS name, pr.handle, pr.avatar_version AS av, gr.slug AS group_slug, gr.name AS group_name,
                         ev.title AS event_title, lv.title AS live_title, co.title AS course_title, fc.title AS campaign_title,
                         fc.opens_at AS campaign_opens_at, fg.name AS campaign_church, fl.count AS digest_count, fl.cents AS digest_cents, fl.people AS digest_people, fl.key AS digest_key
                         FROM notifications n
                         LEFT JOIN groups gr ON (n.kind LIKE 'grupo%' OR n.kind LIKE 'igreja%' OR n.kind LIKE 'equipe%' OR n.kind LIKE 'arrecadacao%') AND gr.id=n.ref
                         LEFT JOIN lives lv ON n.kind LIKE 'live%' AND lv.id=n.ref
                         LEFT JOIN courses co ON n.kind LIKE 'curso%' AND co.id=n.ref
                         LEFT JOIN events ev ON n.kind LIKE 'evento%' AND ev.id=n.ref
                         LEFT JOIN fund_campaigns fc ON n.kind LIKE 'campanha%' AND fc.id=n.ref
                         LEFT JOIN groups fg ON fg.id=fc.group_id
                         LEFT JOIN fund_notice_log fl ON n.kind IN ('campanha_contribuicoes','campanha_oracao','campanha_contas_prazo','campanha_encerrada','campanha_aditivo') AND fl.id=n.ref2
                         LEFT JOIN users u ON u.id=n.actor_id LEFT JOIN user_profiles pr ON pr.user_id=n.actor_id
                         WHERE n.user_id=? ORDER BY n.id DESC LIMIT ?""", (me["id"], limit)).fetchall()
    return [dict(r, text=KIND_TEXT.get(r["kind"], "")) for r in rows]


def _mark_read(db, me, upto=None):
    """Marca os avisos como lidos e zera o contador da barra na hora.

    upto = id do aviso mais novo que a pessoa acabou de ver (página de avisos): a gravação vai para segundo plano,
    limitada a esse id, para a página não esperar o banco remoto nem descartar as leituras adiantadas, e sem
    marcar um aviso que chegue enquanto a fila espera. Sem upto (sino), grava na hora, como sempre."""
    if upto is None:
        with db:
            db.execute("UPDATE notifications SET read_at=? WHERE user_id=? AND read_at IS NULL", (_now(), me["id"]))
        _unread_cache.pop(me["id"], None)
        return
    core.defer_write("UPDATE notifications SET read_at=? WHERE user_id=? AND read_at IS NULL AND id<=?", (_now(), me["id"], upto))
    _unread_cache[me["id"]] = (time.time(), 0)


@bp.get("/comunidade/avisos")
@login_required
def notifications_page():
    gate()
    db = get_db()
    me = current_user()
    items = _recent_notifications(db, me)
    if any(item["read_at"] is None for item in items):
        _mark_read(db, me, upto=max(item["id"] for item in items))
    return render_template("social_notifications.html", items=items, section="avisos")


@bp.get("/comunidade/avisos/painel")
@login_required
def notifications_panel():
    """Os avisos mais recentes, para o sino ao lado da conta (no topo de todas as páginas). Não marca como lido."""
    gate()
    items = _recent_notifications(get_db(), current_user(), limit=8)
    response = current_app.make_response(render_template("_notifications_panel.html", items=items))
    response.headers["Cache-Control"] = "private, no-store"
    return response


@bp.post("/comunidade/avisos/lidos")
@login_required
def notifications_read():
    """Reconhece somente as linhas exibidas neste painel, pertencentes à conta atual."""
    gate()
    ids = request.form.getlist("id")
    if not 1 <= len(ids) <= 8 or any(not n.isascii() or not n.isdigit() or len(n) > 18 for n in ids):
        abort(400)
    db, me = get_db(), current_user()
    with db:
        db.execute("UPDATE notifications SET read_at=? WHERE user_id=? AND read_at IS NULL AND id IN (" +
                   ",".join("?" for _ in ids) + ")", (_now(), me["id"], *ids))
    _unread_cache.pop(me["id"], None)
    return jsonify(ok=True, remaining=unread(db, me))


def birthdays(db, me, days=7):
    """Amigos que fazem aniversário nos próximos dias (só quem mostra o dia aos amigos)."""
    from datetime import date, timedelta
    today = date.today()
    # uma consulta só: amigos que mostram o aniversário, já com a data (antes era uma ida ao banco por amigo)
    rows = db.execute(f"""{_PERSON} AND u.id IN (SELECT e.f FROM friend_edges e JOIN social_prefs sp ON sp.user_id=e.f
                                                  WHERE e.u=? AND sp.birthdate IS NOT NULL AND sp.birthday_visibility='amigos')""", (me,)).fetchall()
    born_of = {r[0]: r[1] for r in db.execute("""SELECT sp.user_id, sp.birthdate FROM social_prefs sp JOIN friend_edges e ON e.f=sp.user_id
                                                  WHERE e.u=? AND sp.birthdate IS NOT NULL AND sp.birthday_visibility='amigos'""", (me,))}
    out = []
    for r in rows:
        try:
            born = date.fromisoformat(born_of.get(r["id"]) or "")
        except ValueError:
            continue
        for ahead in range(days):
            day = today + timedelta(days=ahead)
            if (day.month, day.day) == (born.month, born.day):
                out.append({**dict(r), "when": "hoje" if ahead == 0 else ("amanhã" if ahead == 1 else day.strftime("%d/%m"))})
                break
    return out


def rail(db, user):
    """Coluna lateral da comunidade: pedidos, aniversários, próximos eventos e sugestões."""
    data = {"requests": [], "birthdays": [], "events": [], "people": []}
    if user:
        data["requests"] = [dict(r) for r in db.execute(f"""{_PERSON} AND u.id IN (SELECT requested_by FROM friendships WHERE (a=? OR b=?)
                                                        AND status='pendente' AND requested_by!=?) LIMIT 3""", (user["id"],) * 3)]
        data["birthdays"] = birthdays(db, user["id"])
        data["people"] = suggestions(db, user["id"], limit=3)
    data["events"] = db.execute("""SELECT id, title, starts_at, place, online FROM events WHERE hidden=0 AND cancelled=0 AND starts_at>?
                                   ORDER BY starts_at LIMIT 3""", (_now(),)).fetchall()
    return data


@bp.route("/comunidade/idade", methods=["GET", "POST"])
@login_required
def age_page():
    gate()
    db = get_db()
    me = current_user()
    p = prefs(db, me["id"])
    target = request.values.get("next") or url_for("social.feed")
    if not target.startswith("/") or target.startswith(("//", "/\\")):
        target = url_for("social.feed")
    if p["birthdate"]:
        if age(p["birthdate"]) < MIN_AGE:
            return render_template("social_age.html", blocked=True, min_age=MIN_AGE), 403
        return redirect(target)
    error = None
    if request.method == "POST":
        try:
            set_pref(db, me["id"], "birthdate", parse_birthdate(request.form.get("birthdate")))
            return redirect(url_for("friends.age_page", next=target), code=303)
        except ValueError as problem:
            error = str(problem)
    return render_template("social_age.html", blocked=False, error=error, next_url=target, min_age=MIN_AGE)


_AGE_FREE = {"friends.age_page", "social.hoje_part", "social.media", "social.media_mini", "social.photo"}


@bp.before_app_request          # roda depois de accounts.load_account (o blueprint de contas é registrado antes)
def _age_gate():
    """Quem tem conta só participa depois de informar a data de nascimento, e só com 12 anos ou mais.
    Visitantes sem conta continuam vendo o que é público. Eventos: ver é livre; criar e confirmar presença passa pela regra."""
    bp_name = request.blueprint
    if bp_name not in ("social", "friends", "events") or request.endpoint in _AGE_FREE:
        return None
    if bp_name == "events" and request.method != "POST":
        return None
    user = current_user()
    if not user:
        return None
    from community import visible
    if not visible():
        return None
    birth = prefs(get_db(), user["id"])["birthdate"]
    if not birth:
        if request.method == "POST":
            if request.headers.get("X-Requested-With") == "fetch" or request.accept_mimetypes.best == "application/json":
                abort(403)
            # formulário comum (confirmar presença, criar evento): leva à pergunta de idade e volta para a página de onde veio
            from urllib.parse import urlsplit
            ref = urlsplit(request.referrer or "")
            back = (ref.path + ("?" + ref.query if ref.query else "")) if ref.netloc in ("", request.host) and ref.path.startswith("/") else ""
            return redirect(url_for("friends.age_page", next=back or url_for("social.feed")), code=303)
        return redirect(url_for("friends.age_page", next=request.full_path.rstrip("?")))
    if age(birth) < MIN_AGE:
        return render_template("social_age.html", blocked=True, min_age=MIN_AGE), 403
    return None


MONTHS = ("jan", "fev", "mar", "abr", "mai", "jun", "jul", "ago", "set", "out", "nov", "dez")


def _local(ts):
    from datetime import datetime
    from events import BRT
    return datetime.fromtimestamp(int(ts), BRT)


def me_card():
    """Nome, @ e foto de quem está logado, para o menu da comunidade (uma consulta por página)."""
    from flask import g
    user = current_user()
    if not user:
        return None
    if "_cm_me" not in g and "profile_av" in user:
        g._cm_me = {"user_id": user["id"], "name": user["profile_name"] or user["name"] or "Você",
                    "handle": user["profile_handle"], "avatar_version": user["profile_av"] or 0}
    if "_cm_me" not in g:
        r = get_db().execute("""SELECT COALESCE(NULLIF(display_name,''),?) AS name, handle, avatar_version
                                FROM user_profiles WHERE user_id=?""", (user["name"], user["id"])).fetchone()
        g._cm_me = {"user_id": user["id"], "name": (r["name"] if r else user["name"]) or "Você",
                    "handle": r["handle"] if r else None, "avatar_version": (r["avatar_version"] if r else 0) or 0}
    return g._cm_me


def pending_count():
    from flask import g
    user = current_user()
    if not user:
        return 0
    if "_cm_pending" not in g:
        g._cm_pending = get_db().execute("""SELECT COUNT(*) FROM friendships WHERE (a=? OR b=?) AND status='pendente'
                                            AND requested_by!=?""", (user["id"],) * 3).fetchone()[0]
    return g._cm_pending


def init_app(app):
    app.jinja_env.globals["community_me"] = me_card
    app.jinja_env.globals["community_rail_requests"] = pending_count
    app.jinja_env.filters["cm_day"] = lambda ts: _local(ts).day
    app.jinja_env.filters["cm_month"] = lambda ts: MONTHS[_local(ts).month - 1]
    app.jinja_env.globals["community_unread"] = lambda: unread_cached(current_user())
    app.jinja_env.globals["site_unread"] = lambda: unread_cached(current_user())
    app.jinja_env.globals["community_rail"] = lambda: rail(get_db(), current_user())
    app.jinja_env.globals["AUDIENCES"] = AUDIENCES
