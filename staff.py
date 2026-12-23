"""Equipe de páginas, comunidades e igrejas: papéis com permissões que o dono liga e desliga.

Antes só existia dono e 'mod' (tudo ou nada). Agora cada grupo tem papéis (Secretaria, Mídia, Moderador de chat...),
cada papel é uma lista de permissões, e a pessoa só entra na equipe depois de aceitar o convite.

Regras que mantêm o que já existia funcionando
  - O dono do grupo e o dono do site têm todas as permissões, sempre.
  - 'mod' antigo (group_members.role='mod') continua podendo tudo o que podia: todas as permissões menos gerir a equipe
    e as duas do dinheiro (arrecadação e tesouraria), que só chegam a quem o responsável escolher.
  - Quem entra por papel NÃO vira 'mod': os testes antigos (social._staff) continuam negando, e cada tela passa a
    perguntar a permissão certa com staff.can(). Esquecer de trocar um teste nega acesso, nunca dá acesso a mais.

Este módulo também guarda as publicações automáticas de cada grupo (gatilhos de curso e de transmissão) e o registro
do que a equipe fez.
"""
import time

from flask import abort, g as flask_g, has_request_context

PERMS = {
    "publicar": ("Publicar", "Publicar em nome da página e fixar publicações"),
    "moderar": ("Moderar publicações", "Aprovar ou retirar publicações e comentários e decidir denúncias"),
    "chat": ("Moderar o chat", "Apagar mensagens e silenciar pessoas no chat das transmissões"),
    "membros": ("Membros", "Ver pedidos e a lista completa, confirmar, recusar, remover e usar o convite"),
    "eventos": ("Eventos", "Criar e editar eventos"),
    "cursos": ("Cursos", "Criar e editar cursos e ver o progresso dos alunos"),
    "lives": ("Transmissões", "Agendar, começar e encerrar transmissões"),
    "arrecadacao": ("Arrecadação", "Criar e editar campanhas, publicar novidades, responder comentários e orações e ver os números "
                    "sem valores individuais"),
    "tesouraria": ("Tesouraria", "Ver as contribuições, reembolsar, enviar comprovantes, assinar como responsável ou segunda "
                   "assinatura e exportar a planilha"),
    "editar": ("Editar a página", "Dados, horários, endereço, imagens e regras"),
    "equipe": ("Gerir a equipe", "Convidar pessoas, trocar papéis e editar o que cada papel pode"),
}
ALL = frozenset(PERMS)
MONEY = frozenset({"arrecadacao", "tesouraria"})   # só igrejas; só o responsável dá, tira ou edita papel com estas
LEGACY_MOD = ALL - {"equipe"} - MONEY
# Papéis prontos, copiados para o grupo no primeiro uso (a partir daí o dono edita à vontade).
PRESETS = (
    ("admin", "Administração", tuple(k for k in PERMS if k not in MONEY)),
    ("secretaria", "Secretaria", ("membros", "eventos", "editar", "publicar")),
    ("midia", "Mídia", ("publicar", "lives", "chat", "eventos")),
    ("moderador", "Moderação", ("moderar", "chat")),
    ("chat", "Moderação do chat", ("chat",)),
    ("professor", "Ensino", ("cursos",)),
    ("tesouraria", "Tesouraria", ("arrecadacao", "tesouraria")),
)
MAX_ROLES = 12
MAX_TEAM = 60
LOG_DAYS = 180

# Publicações automáticas da página. (rótulo, ligado por padrão)
AUTOPOST = {
    "curso_publicado": ("Quando um curso é publicado", 1),
    "curso_marco": ("Quando um curso chega a 10, 50 e 100 conclusões", 0),
    "live": ("Quando uma transmissão é agendada (a mesma publicação mostra ao vivo e depois a reprise)", 1),
}


def init(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS staff_roles (
            id INTEGER PRIMARY KEY AUTOINCREMENT, group_id INTEGER NOT NULL REFERENCES groups(id) ON DELETE CASCADE,
            name TEXT NOT NULL, perms TEXT NOT NULL DEFAULT '', preset TEXT NOT NULL DEFAULT '', created INTEGER NOT NULL,
            UNIQUE(group_id, name)
        );
        CREATE TABLE IF NOT EXISTS staff_members (
            group_id INTEGER NOT NULL REFERENCES groups(id) ON DELETE CASCADE, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            role_id INTEGER NOT NULL REFERENCES staff_roles(id) ON DELETE CASCADE,
            status TEXT NOT NULL DEFAULT 'convidado' CHECK(status IN ('convidado','ativo')),
            invited_by INTEGER REFERENCES users(id) ON DELETE SET NULL, created INTEGER NOT NULL, PRIMARY KEY(group_id, user_id)
        );
        CREATE INDEX IF NOT EXISTS staff_members_user ON staff_members(user_id, status);
        CREATE TABLE IF NOT EXISTS staff_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT, group_id INTEGER NOT NULL REFERENCES groups(id) ON DELETE CASCADE,
            actor_id INTEGER REFERENCES users(id) ON DELETE SET NULL, action TEXT NOT NULL, note TEXT NOT NULL DEFAULT '', created INTEGER NOT NULL
        );
        CREATE INDEX IF NOT EXISTS staff_log_group ON staff_log(group_id, id DESC);
        CREATE TABLE IF NOT EXISTS group_autopost (
            group_id INTEGER NOT NULL REFERENCES groups(id) ON DELETE CASCADE, key TEXT NOT NULL, enabled INTEGER NOT NULL,
            PRIMARY KEY(group_id, key)
        );
    """)


def _now():
    return int(time.time())


def _split(text):
    return frozenset(p for p in (text or "").split(",") if p in PERMS)


def perms(db, group_id, user):
    """As permissões da pessoa neste grupo (conjunto de chaves de PERMS). Uma consulta, guardada pela requisição."""
    if not user:
        return frozenset()
    cache = None
    if has_request_context():
        cache = flask_g.setdefault("_staff_perms", {})
        hit = cache.get((group_id, user["id"]))
        if hit is not None:
            return hit
    from accounts import _is_owner
    if _is_owner(user):
        found = ALL
    else:
        row = db.execute("""SELECT g.owner_id, m.role, r.perms FROM groups g
                            LEFT JOIN group_members m ON m.group_id=g.id AND m.user_id=?
                            LEFT JOIN staff_members s ON s.group_id=g.id AND s.user_id=? AND s.status='ativo'
                            LEFT JOIN staff_roles r ON r.id=s.role_id WHERE g.id=?""", (user["id"], user["id"], group_id)).fetchone()
        if row is None:
            found = frozenset()
        elif row["owner_id"] == user["id"] or row["role"] == "dono":
            found = ALL
        else:
            found = (LEGACY_MOD if row["role"] == "mod" else frozenset()) | _split(row["perms"])
    if cache is not None:
        cache[(group_id, user["id"])] = found
    return found


def forget(group_id=None, user_id=None):
    """Depois de mudar a equipe na mesma requisição, descarta o que estava guardado."""
    if has_request_context():
        flask_g.pop("_staff_perms", None)
        flask_g.pop("_perms_map_memo", None)


def can(db, group_id, user, perm):
    return perm in perms(db, group_id, user)


def any_perm(db, group_id, user):
    """Faz parte da equipe (tem pelo menos uma permissão)."""
    return bool(perms(db, group_id, user))


def require(db, group_id, user, perm):
    if not can(db, group_id, user, perm):
        abort(403)


def holders(db, group_id, perm):
    """Ids de quem tem a permissão (para avisar no sino). Dono e 'mod' antigos entram, menos em 'equipe' e nas do dinheiro (só dono)."""
    legacy = ("dono", "mod") if perm in LEGACY_MOD else ("dono",)
    marks = ",".join("?" * len(legacy))
    ids = {r["user_id"] for r in db.execute(f"SELECT user_id FROM group_members WHERE group_id=? AND role IN ({marks})", (group_id, *legacy))}
    for r in db.execute("""SELECT s.user_id, r.perms FROM staff_members s JOIN staff_roles r ON r.id=s.role_id
                           WHERE s.group_id=? AND s.status='ativo'""", (group_id,)):
        if perm in _split(r["perms"]):
            ids.add(r["user_id"])
    return ids


def is_church(db, group_id):
    """Só igreja arrecada: as permissões do dinheiro e o papel Tesouraria não aparecem em comunidades e páginas."""
    return db.execute("SELECT 1 FROM church_profiles WHERE group_id=?", (group_id,)).fetchone() is not None


def offered(db, group_id):
    """Permissões que fazem sentido neste grupo (as do dinheiro, só em igreja)."""
    return dict(PERMS) if is_church(db, group_id) else {k: v for k, v in PERMS.items() if k not in MONEY}


def roles(db, group_id):
    """Papéis do grupo. No primeiro uso copia os papéis prontos (chamar dentro de uma transação quando for gravar)."""
    rows = db.execute("""SELECT r.*, (SELECT count(*) FROM staff_members s WHERE s.role_id=r.id) AS people
                         FROM staff_roles r WHERE r.group_id=? ORDER BY r.id""", (group_id,)).fetchall()
    if not rows:
        now = _now()
        church = is_church(db, group_id)
        for preset, name, keys in PRESETS:
            if not church and set(keys) <= MONEY:
                continue
            db.execute("INSERT OR IGNORE INTO staff_roles(group_id,name,perms,preset,created) VALUES(?,?,?,?,?)",
                       (group_id, name, ",".join(keys), preset, now))
        db.commit()
        rows = db.execute("""SELECT r.*, 0 AS people FROM staff_roles r WHERE r.group_id=? ORDER BY r.id""", (group_id,)).fetchall()
    return [dict(r, keys=[k for k in PERMS if k in _split(r["perms"])]) for r in rows]


def log(db, group_id, actor, action, note=""):
    """Registro da equipe. Chamar dentro da transação da própria ação. Nunca gravar nome de quem foi recusado ou removido."""
    db.execute("INSERT INTO staff_log(group_id,actor_id,action,note,created) VALUES(?,?,?,?,?)",
               (group_id, actor["id"] if actor else None, action[:80], (note or "")[:160], _now()))
    db.execute("DELETE FROM staff_log WHERE group_id=? AND created<?", (group_id, _now() - LOG_DAYS * 86400))


# ───────── publicações automáticas (gatilhos)
def autopost_settings(db, group_id):
    saved = {r["key"]: r["enabled"] for r in db.execute("SELECT key, enabled FROM group_autopost WHERE group_id=?", (group_id,))}
    return {key: bool(saved.get(key, default)) for key, (_, default) in AUTOPOST.items()}


def autopost_on(db, group_id, key):
    row = db.execute("SELECT enabled FROM group_autopost WHERE group_id=? AND key=?", (group_id, key)).fetchone()
    return bool(row["enabled"]) if row else bool(AUTOPOST[key][1])


def save_autopost(db, group_id, form):
    for key in AUTOPOST:
        db.execute("""INSERT INTO group_autopost(group_id,key,enabled) VALUES(?,?,?)
                      ON CONFLICT(group_id,key) DO UPDATE SET enabled=excluded.enabled""", (group_id, key, 1 if form.get("auto_" + key) else 0))


def autopost(db, group_id, key, user_id, body, course_id=None, live_id=None, force=False):
    """Publica em nome da página se o gatilho estiver ligado. Devolve o id da publicação ou None. Dentro de uma transação."""
    if not force and not autopost_on(db, group_id, key):
        return None
    cur = db.execute("""INSERT INTO posts(user_id,group_id,as_page,kind,body,created,audience,course_id,live_id)
                        VALUES(?,?,1,'post',?,?, 'publico', ?, ?)""", (user_id, group_id, body[:600], _now(), course_id, live_id))
    return cur.lastrowid



# ───────── consultas em lote e pequenas regras da equipe
def perms_map(db, user):
    """{group_id: permissões} de todos os grupos em que a pessoa é da equipe, numa consulta só (listas e feed)."""
    if not user:
        return {}
    # O feed chama isto uma vez por bloco de publicações (fixadas, feed, citações, orações): em páginas de
    # leitura a resposta vale para o pedido inteiro, em vez de uma ida ao banco por bloco.
    from flask import g, has_request_context, request
    keep = has_request_context() and request.method == "GET"
    if keep and getattr(g, "_perms_map_memo", (None,))[0] == user["id"]:
        return g._perms_map_memo[1]
    out = {}
    for r in db.execute("""SELECT group_id, role AS legacy, '' AS perms FROM group_members WHERE user_id=? AND role IN ('dono','mod')
                           UNION ALL
                           SELECT s.group_id, '' AS legacy, r.perms FROM staff_members s JOIN staff_roles r ON r.id=s.role_id
                           WHERE s.user_id=? AND s.status='ativo'""", (user["id"], user["id"])):
        found = ALL if r["legacy"] == "dono" else LEGACY_MOD if r["legacy"] == "mod" else _split(r["perms"])
        out[r["group_id"]] = out.get(r["group_id"], frozenset()) | found
    if keep:
        g._perms_map_memo = (user["id"], out)
    return out


def groups_with(db, user, perm):
    """Ids dos grupos em que a pessoa tem a permissão."""
    return {gid for gid, found in perms_map(db, user).items() if perm in found}


def is_boss(group, user):
    """O responsável pelo grupo (ou o dono do site): o único que mexe em quem pode gerir a equipe."""
    from accounts import _is_owner
    return bool(user and (group["owner_id"] == user["id"] or _is_owner(user)))


def may_handle(boss, mine, keys):
    """Posso dar, tirar ou editar um papel com estas permissões? O responsável pode tudo; quem tem 'equipe' só mexe
    em papel sem 'equipe', sem as do dinheiro e que não passa das permissões que ele mesmo tem."""
    keys = frozenset(keys)
    return bool(boss or ("equipe" in mine and "equipe" not in keys and not keys & MONEY and keys <= mine))


def my_invite(db, group_id, user):
    """O convite de equipe que esta pessoa ainda não respondeu neste grupo (None se não há)."""
    if not user:
        return None
    row = db.execute("""SELECT s.role_id, s.invited_by, r.name AS role_name FROM staff_members s JOIN staff_roles r ON r.id=s.role_id
                        WHERE s.group_id=? AND s.user_id=? AND s.status='convidado'""", (group_id, user["id"])).fetchone()
    return dict(row) if row else None


def drop(db, group_id, user_id):
    """Tira a pessoa da equipe por papel (quem sai do grupo ou vira responsável não fica em staff_members)."""
    db.execute("DELETE FROM staff_members WHERE group_id=? AND user_id=?", (group_id, user_id))


# O que aparece no registro para cada ação. Ação que não está aqui (gravada por outra área) aparece como foi escrita.
LOG_TEXT = {
    "membro_confirmado": "confirmou um pedido de membro", "membro_recusado": "recusou um pedido de membro",
    "membro_removido": "removeu um membro da igreja", "cargo": "registrou o cargo de um membro",
    "pedido_aceito": "aceitou um pedido para entrar", "pedido_recusado": "recusou um pedido para entrar",
    "post_aprovado": "aprovou uma publicação", "post_descartado": "descartou uma publicação que esperava aprovação",
    "post_retirado": "retirou uma publicação", "comentario_retirado": "retirou um comentário",
    "denuncia_retirar": "decidiu uma denúncia e retirou o conteúdo", "denuncia_manter": "decidiu uma denúncia e manteve o conteúdo",
    "dados_editados": "editou nome, imagens e contato", "igreja_editada": "editou cultos e endereço",
    "convite_trocado": "trocou o link de convite", "autopost": "mudou as publicações automáticas",
    "equipe_convite": "convidou uma pessoa para a equipe", "equipe_convite_cancelado": "cancelou um convite da equipe",
    "equipe_aceito": "aceitou o convite da equipe", "equipe_saiu": "saiu da equipe", "equipe_tirou": "tirou uma pessoa da equipe",
    "equipe_trocou": "trocou o papel de uma pessoa", "papel_criado": "criou um papel", "papel_editado": "editou um papel",
    "papel_apagado": "apagou um papel",
}
LOG_PAGE = 50
INVITES_PER_DAY = 30


# Endereços já combinados com o resto do site (sino, página do grupo e transmissões apontam para eles).
import social  # noqa: E402

bp = social.bp


import friends  # noqa: E402
from accounts import current_user, login_required  # noqa: E402
from core import get_db  # noqa: E402
from flask import flash, redirect, render_template, request, url_for  # noqa: E402

_PERSON = """SELECT u.id, COALESCE(NULLIF(pr.display_name,''), u.name) AS name, pr.handle, pr.avatar_version AS av"""


def _role_or_404(all_roles, role_id):
    role = next((r for r in all_roles if r["id"] == role_id), None)
    if role is None:
        abort(404)
    return role


def _keys_from_form(allowed=PERMS):
    return [k for k in allowed if k in set(request.form.getlist("perm"))]


def team_rows(db, g):
    """Quem está na equipe: responsável, administração antiga e quem tem papel (convites pendentes por último)."""
    rows = db.execute(f"""{_PERSON}, m.role AS legacy, s.status, s.role_id, r.name AS role_name, r.perms
                          FROM users u LEFT JOIN user_profiles pr ON pr.user_id=u.id
                          LEFT JOIN group_members m ON m.group_id=? AND m.user_id=u.id AND m.role IN ('dono','mod')
                          LEFT JOIN staff_members s ON s.group_id=? AND s.user_id=u.id
                          LEFT JOIN staff_roles r ON r.id=s.role_id
                          WHERE u.disabled=0 AND u.id IN (SELECT user_id FROM group_members WHERE group_id=? AND role IN ('dono','mod')
                                                          UNION SELECT user_id FROM staff_members WHERE group_id=?)
                          ORDER BY (m.role='dono') DESC, (m.role='mod') DESC, (s.status='ativo') DESC, name LIMIT 200""",
                      (g["id"],) * 4).fetchall()
    out = []
    for r in rows:
        boss_row = r["id"] == g["owner_id"] or r["legacy"] == "dono"
        label = "Responsável" if boss_row else "Administração (acesso antigo)" if r["legacy"] == "mod" else r["role_name"]
        out.append(dict(r, label=label, is_boss=boss_row, keys=_split(r["perms"]),
                        invited=r["status"] == "convidado" and not r["legacy"]))
    return out


@bp.route("/comunidade/g/<slug>/equipe/papeis", methods=["GET", "POST"])
@login_required
def staff_team(slug):
    """Equipe e papéis: quem está na equipe, convites, e o que cada papel pode fazer."""
    social.gate()
    db = get_db()
    user = current_user()
    g = social._group(db, slug)
    mine = perms(db, g["id"], user)
    invite = my_invite(db, g["id"], user)
    if not mine and not invite:
        abort(403)
    if request.method == "POST":
        return _team_post(db, g, user, mine, invite)
    boss = is_boss(g, user)
    manage = "equipe" in mine
    all_roles = roles(db, g["id"]) if manage or mine else []
    people = team_rows(db, g) if mine else []
    for p in people:
        # só aparece o botão que o servidor vai aceitar
        p["can_manage"] = bool(manage and p["id"] != user["id"] and not p["is_boss"]
                               and (boss if p["legacy"] == "mod" else may_handle(boss, mine, p["keys"])))
    for r in all_roles:
        r["can_edit"] = manage and may_handle(boss, mine, r["keys"])
    my_row = next((p for p in people if p["id"] == user["id"]), None)
    return render_template("staff_team.html", grp=g, perms=mine, manage=manage, boss=boss, roles=all_roles, people=people, invite=invite,
                           my_row=my_row, perm_info=offered(db, g["id"]), boss_only=("equipe", *MONEY), max_roles=MAX_ROLES, max_team=MAX_TEAM,
                           givable=[r for r in all_roles if r["can_edit"]], section=social.group_section(get_db(), g))


def _team_post(db, g, user, mine, invite):
    act = request.form.get("acao")
    gid = g["id"]
    back = redirect(url_for("social.staff_team", slug=g["slug"]), code=303)
    boss = is_boss(g, user)

    # ── respostas de quem foi convidado e saída voluntária: não pedem a permissão 'equipe'
    if act in ("aceitar", "recusar"):
        if not invite:
            abort(404)
        still_here = db.execute("""SELECT 1 FROM group_members WHERE group_id=? AND user_id=? UNION
                                   SELECT 1 FROM church_members WHERE group_id=? AND user_id=? AND status='ativo'""",
                                (gid, user["id"], gid, user["id"])).fetchone()
        with db:
            if act == "aceitar" and still_here:
                db.execute("UPDATE staff_members SET status='ativo' WHERE group_id=? AND user_id=? AND status='convidado'", (gid, user["id"]))
                log(db, gid, user, "equipe_aceito", invite["role_name"])
                if invite["invited_by"]:
                    friends.notify(db, invite["invited_by"], "equipe_aceito", user["id"], gid)
            else:
                drop(db, gid, user["id"])
        if invite["invited_by"]:
            friends._unread_cache.pop(invite["invited_by"], None)
        forget()
        if act == "aceitar" and still_here:
            flash(f"Você agora faz parte da equipe como {invite['role_name']}.")
            return redirect(url_for("social.group_panel", slug=g["slug"]), code=303)
        flash("Convite recusado." if act == "recusar" else "Para entrar na equipe, siga a página primeiro e peça um novo convite.")
        return redirect(url_for("social.group", slug=g["slug"]), code=303)
    if act == "sair":
        row = db.execute("SELECT r.name FROM staff_members s JOIN staff_roles r ON r.id=s.role_id WHERE s.group_id=? AND s.user_id=? AND s.status='ativo'",
                         (gid, user["id"])).fetchone()
        if row is None:
            abort(404)
        with db:
            drop(db, gid, user["id"])
            log(db, gid, user, "equipe_saiu", row["name"])
        forget()
        flash("Você saiu da equipe.")
        return redirect(url_for("social.group", slug=g["slug"]), code=303)

    if "equipe" not in mine:
        abort(403)
    all_roles = roles(db, gid)

    if act == "convidar":
        role = _role_or_404(all_roles, request.form.get("papel", type=int))
        if not may_handle(boss, mine, role["keys"]):
            abort(403)
        handle = (request.form.get("handle") or "").strip().lower().lstrip("@")[:40]
        target = db.execute("""SELECT u.id, m.role AS legacy, (SELECT 1 FROM staff_members s WHERE s.group_id=? AND s.user_id=u.id) AS has_role
                               FROM user_profiles p JOIN users u ON u.id=p.user_id AND u.disabled=0
                               LEFT JOIN group_members m ON m.group_id=? AND m.user_id=u.id
                               WHERE p.handle=? AND (m.user_id IS NOT NULL OR EXISTS
                                     (SELECT 1 FROM church_members c WHERE c.group_id=? AND c.user_id=u.id AND c.status='ativo'))""",
                            (gid, gid, handle, gid)).fetchone() if handle else None
        if target is None or friends.blocked_between(db, user["id"], target["id"]):
            flash("Não achei esse @ entre quem segue a página. A pessoa precisa seguir ou ser membro primeiro.")
        elif target["id"] == user["id"]:
            flash("Você não pode mudar o próprio papel.")
        elif target["id"] == g["owner_id"] or target["legacy"] in ("dono", "mod"):
            flash("Essa pessoa já é da administração da página.")
        elif target["has_role"]:
            flash("Essa pessoa já está na equipe ou já tem um convite.")
        elif db.execute("SELECT count(*) FROM staff_members WHERE group_id=?", (gid,)).fetchone()[0] >= MAX_TEAM:
            flash(f"A equipe chegou ao limite de {MAX_TEAM} pessoas.")
        elif db.execute("SELECT count(*) FROM staff_log WHERE group_id=? AND actor_id=? AND action='equipe_convite' AND created>?",
                        (gid, user["id"], _now() - 86400)).fetchone()[0] >= INVITES_PER_DAY:
            flash("Muitos convites hoje. Tente de novo amanhã.")
        else:
            with db:
                db.execute("INSERT INTO staff_members(group_id,user_id,role_id,status,invited_by,created) VALUES(?,?,?,'convidado',?,?)",
                           (gid, target["id"], role["id"], user["id"], _now()))
                friends.notify(db, target["id"], "equipe_convite", user["id"], gid)
                log(db, gid, user, "equipe_convite", role["name"])
            friends._unread_cache.pop(target["id"], None)
            flash("Convite enviado. A pessoa entra na equipe quando aceitar.")
        return back

    if act in ("trocar", "tirar"):
        target_id = request.form.get("user_id", type=int)
        if not target_id or target_id == user["id"] or target_id == g["owner_id"]:
            abort(403)                                   # ninguém muda o próprio papel; o responsável não tem papel
        row = db.execute("""SELECT s.status, s.role_id, m.role AS legacy FROM users u
                            LEFT JOIN staff_members s ON s.group_id=? AND s.user_id=u.id
                            LEFT JOIN group_members m ON m.group_id=? AND m.user_id=u.id WHERE u.id=?""", (gid, gid, target_id)).fetchone()
        if row is None or (row["role_id"] is None and row["legacy"] != "mod"):
            abort(404)
        if row["legacy"] == "dono":
            abort(403)
        if row["legacy"] == "mod" and not boss:
            abort(403)                                   # administração antiga: só o responsável mexe
        current = _role_or_404(all_roles, row["role_id"]) if row["role_id"] else None
        if current and not may_handle(boss, mine, current["keys"]):
            abort(403)
        new = None
        if act == "trocar":
            new = _role_or_404(all_roles, request.form.get("papel", type=int))
            if not may_handle(boss, mine, new["keys"]):
                abort(403)
        with db:
            if row["legacy"] == "mod":
                db.execute("UPDATE group_members SET role='membro' WHERE group_id=? AND user_id=? AND role='mod'", (gid, target_id))
            if new:
                if current:
                    db.execute("UPDATE staff_members SET role_id=? WHERE group_id=? AND user_id=?", (new["id"], gid, target_id))
                else:                                    # já era da administração: passa direto ao papel, sem novo convite
                    db.execute("INSERT INTO staff_members(group_id,user_id,role_id,status,invited_by,created) VALUES(?,?,?,'ativo',?,?)",
                               (gid, target_id, new["id"], user["id"], _now()))
                log(db, gid, user, "equipe_trocou", new["name"])
            else:
                drop(db, gid, target_id)
                log(db, gid, user, "equipe_convite_cancelado" if row["status"] == "convidado" and row["legacy"] != "mod" else "equipe_tirou",
                    current["name"] if current else "Administração")
        flash("Papel trocado." if new else "Convite cancelado." if row["status"] == "convidado" and row["legacy"] != "mod" else "Pessoa retirada da equipe.")
        return back

    if act in ("papel_salvar", "papel_criar"):
        keys = _keys_from_form(offered(db, gid))
        name = social._text(request.form.get("nome"), 40)
        role = _role_or_404(all_roles, request.form.get("papel", type=int)) if act == "papel_salvar" else None
        if not may_handle(boss, mine, keys) or (role and not may_handle(boss, mine, role["keys"])):
            abort(403)
        name = name or (role["name"] if role else "")
        if len(name) < 2:
            flash("Dê um nome ao papel.")
        elif not keys:
            flash("Marque pelo menos uma permissão.")
        elif any(r["name"].lower() == name.lower() and (role is None or r["id"] != role["id"]) for r in all_roles):
            flash("Já existe um papel com esse nome.")
        elif role is None and len(all_roles) >= MAX_ROLES:
            flash(f"O limite é de {MAX_ROLES} papéis. Apague um antes de criar outro.")
        else:
            with db:
                if role:
                    db.execute("UPDATE staff_roles SET name=?, perms=? WHERE id=? AND group_id=?", (name, ",".join(keys), role["id"], gid))
                else:
                    db.execute("INSERT INTO staff_roles(group_id,name,perms,created) VALUES(?,?,?,?)", (gid, name, ",".join(keys), _now()))
                log(db, gid, user, "papel_editado" if role else "papel_criado", name)
            flash("Papel salvo." if role else "Papel criado.")
        return back

    if act == "papel_apagar":
        role = _role_or_404(all_roles, request.form.get("papel", type=int))
        if not may_handle(boss, mine, role["keys"]):
            abort(403)
        if role["people"]:
            flash("Esse papel ainda tem gente. Troque o papel dessas pessoas antes de apagar.")
        else:
            with db:
                # a condição repete a checagem: se alguém entrou no papel neste meio tempo, nada é apagado
                db.execute("DELETE FROM staff_roles WHERE id=? AND group_id=? AND NOT EXISTS (SELECT 1 FROM staff_members s WHERE s.role_id=staff_roles.id)",
                           (role["id"], gid))
                log(db, gid, user, "papel_apagado", role["name"])
            flash("Papel apagado.")
        return back
    abort(400)


@bp.get("/comunidade/g/<slug>/equipe/registro")
@login_required
def staff_log(slug):
    """Registro da equipe: quem fez o quê, 50 por página. Para o responsável e quem tem 'equipe'."""
    social.gate()
    db = get_db()
    user = current_user()
    g = social._group(db, slug)
    require(db, g["id"], user, "equipe")
    before = request.args.get("antes", type=int)
    rows = db.execute(f"""SELECT l.id, l.actor_id, l.action, l.note, l.created, COALESCE(NULLIF(pr.display_name,''), u.name) AS name,
                          m.role AS legacy, r.name AS role_name FROM staff_log l LEFT JOIN users u ON u.id=l.actor_id
                          LEFT JOIN user_profiles pr ON pr.user_id=l.actor_id
                          LEFT JOIN group_members m ON m.group_id=l.group_id AND m.user_id=l.actor_id
                          LEFT JOIN staff_members s ON s.group_id=l.group_id AND s.user_id=l.actor_id AND s.status='ativo'
                          LEFT JOIN staff_roles r ON r.id=s.role_id
                          WHERE l.group_id=? {'AND l.id<?' if before else ''} ORDER BY l.id DESC LIMIT ?""",
                      (g["id"], *((before,) if before else ()), LOG_PAGE + 1)).fetchall()
    items = []
    for r in rows[:LOG_PAGE]:
        role = "Responsável" if r["actor_id"] == g["owner_id"] else "Administração" if r["legacy"] in ("dono", "mod") else (r["role_name"] or "")
        items.append({"who": (r["name"] or "Alguém").split(" ")[0], "role": role, "text": LOG_TEXT.get(r["action"], r["action"]),
                      "note": r["note"], "created": r["created"]})
    more = rows[LOG_PAGE - 1]["id"] if len(rows) > LOG_PAGE else None
    return render_template("staff_log.html", grp=g, items=items, more=more, days=LOG_DAYS, section=social.group_section(get_db(), g))


# ───────── painel da equipe
def panel_counts(db, group_id):
    """Tudo o que o painel conta, numa consulta só."""
    row = db.execute("""SELECT
        (SELECT count(*) FROM church_members WHERE group_id=? AND status='pendente') AS church_pending,
        (SELECT count(*) FROM church_members WHERE group_id=? AND status='ativo') AS church_members,
        (SELECT count(*) FROM church_services WHERE group_id=?) AS services,
        (SELECT count(*) FROM group_requests WHERE group_id=?) AS requests,
        (SELECT count(*) FROM posts WHERE group_id=? AND hidden=2) AS waiting,
        (SELECT count(DISTINCT kind || ':' || target_id) FROM community_reports WHERE group_id=? AND resolved=0 AND kind IN ('post','comment')) AS reports,
        (SELECT count(*) FROM staff_members WHERE group_id=? AND status='convidado') AS invites,
        (SELECT count(*) FROM staff_members WHERE group_id=? AND status='ativo') AS team,
        (SELECT count(*) FROM group_members WHERE group_id=? AND role='mod') AS mods""", (group_id,) * 9).fetchone()
    return dict(row)


def _plural(n, one, many):
    return f"{n} {one if n == 1 else many}"


@bp.get("/comunidade/g/<slug>/painel")
@login_required
def group_panel(slug):
    """Painel da equipe: o que há para resolver agora e os atalhos que o papel da pessoa permite."""
    social.gate()
    db = get_db()
    user = current_user()
    g = social._group(db, slug)
    mine = perms(db, g["id"], user)
    if not mine:
        abort(403)
    import churches
    import group_setup
    church = churches.profile(db, g["id"])
    n = panel_counts(db, g["id"])
    here = url_for("social.group", slug=slug)
    todo = []
    if "membros" in mine and n["church_pending"]:
        todo.append((_plural(n["church_pending"], "pedido de membro", "pedidos de membro"), url_for("social.church_members", slug=slug)))
    if "membros" in mine and n["requests"]:
        todo.append((_plural(n["requests"], "pedido para entrar", "pedidos para entrar"), here + "#pedidos"))
    if "moderar" in mine and n["waiting"]:
        todo.append((_plural(n["waiting"], "publicação esperando", "publicações esperando"), here + "#aprovar"))
    if "moderar" in mine and n["reports"]:
        todo.append((_plural(n["reports"], "denúncia", "denúncias"), here + "#moderacao"))
    if "equipe" in mine and n["invites"]:
        todo.append((_plural(n["invites"], "convite de equipe sem resposta", "convites de equipe sem resposta"), url_for("social.staff_team", slug=slug)))
    steps = []
    if church:
        details = group_setup.load(db, g["id"])
        edit_church, edit_group = url_for("social.edit_church", slug=slug), url_for("social.edit_group", slug=slug)
        if "editar" in mine:
            steps += [("Endereço e mapa", "Para quem visita achar o caminho.", edit_church, bool(church["address"] and church["lat"] is not None)),
                      ("Capa e logo", "A página fica com a cara da igreja.", edit_group, bool(details["cover_media"] and details["icon_media"])),
                      ("Mais horários", "Escola bíblica, oração, jovens.", edit_church, n["services"] >= 2)]
        if "equipe" in mine:
            steps.append(("Monte a equipe", "Divida o trabalho com papéis.", url_for("social.staff_team", slug=slug), n["team"] + n["mods"] + n["invites"] >= 1))
        if "membros" in mine:
            steps.append(("Convide a igreja", "Link e QR code para o culto.", url_for("social.church_invite", slug=slug), n["church_members"] >= 2))
        if all(s[3] for s in steps):
            steps = []
    links = []
    def add(perm, label, hint, url):
        if perm is None or perm in mine:
            links.append((label, hint, url))
    if church:
        add("editar", "Cultos e endereço", "Horários, mapa, entrada de membros", url_for("social.edit_church", slug=slug))
    add("editar", "Nome, imagens e contato", "Capa, logo, descrição e regras", url_for("social.edit_group", slug=slug))
    if church:
        add("membros", "Membros", "Pedidos, lista e cargos", url_for("social.church_members", slug=slug))
    add("equipe", "Equipe e papéis", "Quem ajuda e o que cada um pode", url_for("social.staff_team", slug=slug))
    if church:
        add("membros", "Convite (link e QR)", "Para o WhatsApp, o telão e o mural", url_for("social.church_invite", slug=slug))
    elif g["kind"] != "pagina":
        add("membros", "Convite (link)", "Quem abre o link entra sem aprovação", here + "#convite")
    add("lives", "Transmissões", "Agendar e abrir a sala ao vivo", url_for("social.live_list", slug=slug))
    if g["kind"] == "pagina":
        add("cursos", "Cursos", "Criar, editar e ver o progresso", url_for("social.courses", slug=slug))
    add("eventos", "Eventos", "Criar um evento em nome da página", url_for("events.create", grupo=slug))
    if church and mine & MONEY:
        import fund_sign
        if fund_sign.module_visible(db, user):
            links.append(("Arrecadação e campanhas", "Começar uma campanha, liberação e conta de recebimento",
                          url_for("fund_connect.church_home", slug=slug)))
    add("equipe", "Registro da equipe", "Quem fez o quê", url_for("social.staff_log", slug=slug))
    if "equipe" not in mine:
        links.append(("Equipe", "Quem faz parte e o seu papel", url_for("social.staff_team", slug=slug)))
    return render_template("staff_panel.html", grp=g, perms=mine, todo=todo, steps=steps, links=links, church=church,
                           autopost=autopost_settings(db, g["id"]) if "publicar" in mine else None, autopost_info=AUTOPOST,
                           section="igrejas" if church else "grupos")


@bp.post("/comunidade/g/<slug>/painel/automaticas")
@login_required
def group_autopost(slug):
    """Liga e desliga as publicações automáticas da página (cursos e transmissões)."""
    social.gate()
    db = get_db()
    user = current_user()
    g = social._group(db, slug)
    require(db, g["id"], user, "publicar")
    with db:
        save_autopost(db, g["id"], request.form)
        log(db, g["id"], user, "autopost")
    flash("Publicações automáticas salvas.")
    return redirect(url_for("social.group_panel", slug=slug) + "#automaticas", code=303)
