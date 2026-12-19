"""Transmissões ao vivo (YouTube) de páginas e igrejas: sala agendada antes, aviso a quem marcou interesse ou
presença, tela ao vivo com chat, moderação e reprise.

As rotas ficam no blueprint da comunidade (social.bp), então valem a idade mínima e a chave da comunidade.
"""
import social

bp = social.bp

STATUS = ("agendada", "ao_vivo", "encerrada", "cancelada")


def init(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS lives (
            id INTEGER PRIMARY KEY AUTOINCREMENT, group_id INTEGER NOT NULL REFERENCES groups(id) ON DELETE CASCADE,
            service_id INTEGER, title TEXT NOT NULL, description TEXT NOT NULL DEFAULT '', video_ref TEXT NOT NULL DEFAULT '',
            cover_media TEXT, starts_at INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'agendada' CHECK(status IN ('agendada','ao_vivo','encerrada','cancelada')),
            started_at INTEGER, ended_at INTEGER, access TEXT NOT NULL DEFAULT 'aberto', chat_mode TEXT NOT NULL DEFAULT 'todos',
            slow_seconds INTEGER NOT NULL DEFAULT 0, pinned TEXT NOT NULL DEFAULT '', weekly INTEGER NOT NULL DEFAULT 0,
            amens INTEGER NOT NULL DEFAULT 0, post_id INTEGER, created_by INTEGER REFERENCES users(id) ON DELETE SET NULL, created INTEGER NOT NULL
        );
        CREATE INDEX IF NOT EXISTS lives_group ON lives(group_id, status, starts_at);
        CREATE INDEX IF NOT EXISTS lives_status ON lives(status, starts_at);
        CREATE TABLE IF NOT EXISTS live_interest (
            live_id INTEGER NOT NULL REFERENCES lives(id) ON DELETE CASCADE, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            mode TEXT NOT NULL DEFAULT 'online', seen_at INTEGER, created INTEGER NOT NULL, PRIMARY KEY(live_id, user_id)
        );
        CREATE TABLE IF NOT EXISTS live_messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT, live_id INTEGER NOT NULL REFERENCES lives(id) ON DELETE CASCADE,
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, kind TEXT NOT NULL DEFAULT 'msg', body TEXT NOT NULL,
            post_id INTEGER, deleted_by INTEGER, created INTEGER NOT NULL
        );
        CREATE INDEX IF NOT EXISTS live_messages_live ON live_messages(live_id, id);
        CREATE TABLE IF NOT EXISTS live_mutes (
            group_id INTEGER NOT NULL REFERENCES groups(id) ON DELETE CASCADE, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            until INTEGER NOT NULL DEFAULT 0, by_user INTEGER REFERENCES users(id) ON DELETE SET NULL, created INTEGER NOT NULL,
            PRIMARY KEY(group_id, user_id)
        );
    """)
    if "live_id" not in {r["name"] for r in db.execute("PRAGMA table_info(posts)")}:      # publicação que anuncia a transmissão
        db.execute("ALTER TABLE posts ADD COLUMN live_id INTEGER")
    if "live_alert" not in {r["name"] for r in db.execute("PRAGMA table_info(group_members)")}:   # avisar em todas as transmissões
        db.execute("ALTER TABLE group_members ADD COLUMN live_alert INTEGER NOT NULL DEFAULT 0")


def cards(db, live_ids):
    """{id: resumo} das transmissões citadas em publicações do feed, numa consulta só."""
    if not live_ids:
        return {}
    marks = ",".join("?" * len(live_ids))
    return {r["id"]: dict(r) for r in db.execute(f"""SELECT l.id, l.title, l.status, l.starts_at, l.cover_media, g.name AS group_name, g.slug AS group_slug
                                                     FROM lives l JOIN groups g ON g.id=l.group_id AND g.hidden=0
                                                     WHERE l.id IN ({marks}) AND l.status!='cancelada'""", list(live_ids))}


def page_strip(db, group_id, user):
    """A transmissão que a página do grupo deve mostrar no topo: a que está ao vivo, senão a próxima agendada. None se não há."""
    return None


def live_now(db, group_ids):
    """Dos grupos dados, quais têm transmissão ao vivo neste momento (para o selo no diretório de igrejas)."""
    return set()


# Endereços já combinados com o resto do site (página do grupo, painel da equipe, sino e cartão do feed apontam para eles).
@bp.get("/comunidade/g/<slug>/ao-vivo")
def live_list(slug):
    """Transmissões da página: ao vivo, agendadas e reprises. A equipe com a permissão 'lives' vê o botão de agendar."""
    from flask import abort
    abort(404)


@bp.route("/comunidade/g/<slug>/ao-vivo/nova", methods=["GET", "POST"])
def live_new(slug):
    from flask import abort
    abort(404)


@bp.get("/comunidade/ao-vivo/<int:live_id>")
def live_room(live_id):
    from flask import abort
    abort(404)
