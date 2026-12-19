"""Equipe de páginas, comunidades e igrejas: papéis com permissões que o dono liga e desliga.

Antes só existia dono e 'mod' (tudo ou nada). Agora cada grupo tem papéis (Secretaria, Mídia, Moderador de chat...),
cada papel é uma lista de permissões, e a pessoa só entra na equipe depois de aceitar o convite.

Regras que mantêm o que já existia funcionando
  - O dono do grupo e o dono do site têm todas as permissões, sempre.
  - 'mod' antigo (group_members.role='mod') continua podendo tudo o que podia: todas as permissões menos gerir a equipe.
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
    "editar": ("Editar a página", "Dados, horários, endereço, imagens e regras"),
    "equipe": ("Gerir a equipe", "Convidar pessoas, trocar papéis e editar o que cada papel pode"),
}
ALL = frozenset(PERMS)
LEGACY_MOD = ALL - {"equipe"}
# Papéis prontos, copiados para o grupo no primeiro uso (a partir daí o dono edita à vontade).
PRESETS = (
    ("admin", "Administração", tuple(PERMS)),
    ("secretaria", "Secretaria", ("membros", "eventos", "editar", "publicar")),
    ("midia", "Mídia", ("publicar", "lives", "chat", "eventos")),
    ("moderador", "Moderação", ("moderar", "chat")),
    ("chat", "Moderação do chat", ("chat",)),
    ("professor", "Ensino", ("cursos",)),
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


def can(db, group_id, user, perm):
    return perm in perms(db, group_id, user)


def any_perm(db, group_id, user):
    """Faz parte da equipe (tem pelo menos uma permissão)."""
    return bool(perms(db, group_id, user))


def require(db, group_id, user, perm):
    if not can(db, group_id, user, perm):
        abort(403)


def holders(db, group_id, perm):
    """Ids de quem tem a permissão (para avisar no sino). Dono e 'mod' antigos entram, menos em 'equipe' (só dono)."""
    legacy = ("dono",) if perm == "equipe" else ("dono", "mod")
    marks = ",".join("?" * len(legacy))
    ids = {r["user_id"] for r in db.execute(f"SELECT user_id FROM group_members WHERE group_id=? AND role IN ({marks})", (group_id, *legacy))}
    for r in db.execute("""SELECT s.user_id, r.perms FROM staff_members s JOIN staff_roles r ON r.id=s.role_id
                           WHERE s.group_id=? AND s.status='ativo'""", (group_id,)):
        if perm in _split(r["perms"]):
            ids.add(r["user_id"])
    return ids


def roles(db, group_id):
    """Papéis do grupo. No primeiro uso copia os papéis prontos (chamar dentro de uma transação quando for gravar)."""
    rows = db.execute("""SELECT r.*, (SELECT count(*) FROM staff_members s WHERE s.role_id=r.id) AS people
                         FROM staff_roles r WHERE r.group_id=? ORDER BY r.id""", (group_id,)).fetchall()
    if not rows:
        now = _now()
        for preset, name, keys in PRESETS:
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


# Endereços já combinados com o resto do site (sino, página do grupo e transmissões apontam para eles).
import social  # noqa: E402

bp = social.bp


@bp.get("/comunidade/g/<slug>/painel")
def group_panel(slug):
    """Painel da equipe: o que há para resolver agora e os atalhos que o papel da pessoa permite."""
    abort(404)


@bp.route("/comunidade/g/<slug>/equipe/papeis", methods=["GET", "POST"])
def staff_team(slug):
    """Equipe e papéis: quem está na equipe, convites, e o que cada papel pode fazer."""
    abort(404)
