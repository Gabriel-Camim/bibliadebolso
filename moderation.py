"""Moderação da comunidade: denúncias que chegam à equipe certa, ocultação automática, suspensão e silenciar.

- Denúncias (community.report) de publicações e comentários de um grupo aparecem também para a equipe daquele grupo.
- Com AUTO_HIDE pessoas diferentes denunciando, publicação, comentário ou reflexão some na hora e espera a análise.
- O dono do site suspende a participação de alguém por alguns dias ou de vez: a pessoa continua lendo, mas não publica,
  não comenta, não manda mensagem, não cria evento. Denunciar, bloquear e silenciar continuam liberados.
- Silenciar tira as publicações de alguém do meu feed sem desfazer amizade e sem avisar a pessoa.
- Quem denunciou recebe um aviso quando a equipe retira o conteúdo.
"""
import time

from flask import abort, flash, redirect, request, url_for

import friends
import social
from accounts import admin_required, current_user, login_required
from core import get_db

AUTO_HIDE = 3
BAN_DAYS = {"1": "1 dia", "7": "7 dias", "30": "30 dias", "0": "Sem prazo"}
# o que cada tipo de denúncia oculta: tabela e coluna de autor
TARGETS = {"post": ("posts", "user_id"), "comment": ("post_comments", "user_id"), "reflexao": ("daily_reflections", "user_id"), "story": ("stories", "user_id"),
           "oracao_campanha": ("fund_prayers", "user_id"),          # oração escrita na página de uma campanha (fund_talk)
           "comprovante_campanha": ("fund_expenses", "created_by")}  # arquivo de um comprovante da prestação de contas (fund_proofs)
GROUP_KINDS = ("post", "comment", "oracao_campanha")              # o que a equipe da página decide
# o que uma pessoa suspensa ainda pode fazer
_FREE = {"social.flag", "friends.block", "social.mute", "friends.age_page", "friends.notifications_page", "events.flag",
         "social.hoje_part", "social.report_profile"}


def _now():
    return int(time.time())


def init(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS community_bans (
            user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE, until INTEGER NOT NULL DEFAULT 0,
            reason TEXT NOT NULL DEFAULT '', by_id INTEGER, created INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS user_mutes (
            muter_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, muted_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            created INTEGER NOT NULL, PRIMARY KEY(muter_id, muted_id)
        );
    """)
    have = {r[1] for r in db.execute("PRAGMA table_info(community_reports)")}
    # net e counted: só as denúncias de campanha (fund_moderation) usam: a rede de onde veio (HMAC, nunca o IP) e se a conta
    # tinha a idade mínima para contar na pausa automática.
    for column, ddl in (("group_id", "INTEGER"), ("outcome", "TEXT NOT NULL DEFAULT ''"), ("net", "TEXT NOT NULL DEFAULT ''"),
                        ("counted", "INTEGER NOT NULL DEFAULT 1")):
        if column not in have:
            db.execute(f"ALTER TABLE community_reports ADD COLUMN {column} {ddl}")
    db.execute("CREATE INDEX IF NOT EXISTS community_reports_group ON community_reports(group_id, resolved)")


# ───────── suspensão
def ban_of(db, user_id):
    """A suspensão em vigor (linha) ou None."""
    row = db.execute("SELECT * FROM community_bans WHERE user_id=?", (user_id,)).fetchone()
    return row if row and (row["until"] == 0 or row["until"] > _now()) else None


def ban_text(row):
    if row is None:
        return ""
    if row["until"] == 0:
        return "Sua participação na comunidade está suspensa. Você ainda pode ler, mas não publicar, comentar ou mandar mensagens."
    from datetime import datetime, timedelta, timezone
    when = datetime.fromtimestamp(row["until"], timezone(timedelta(hours=-3))).strftime("%d/%m às %Hh%M")
    return f"Sua participação na comunidade está suspensa até {when}. Até lá você pode ler, mas não publicar, comentar ou mandar mensagens."


@social.bp.before_app_request
def _ban_gate():
    """Barra o que escreve na comunidade (POST nos blueprints da rede) para quem está suspenso."""
    if request.method != "POST" or request.blueprint not in ("social", "friends", "events") or request.endpoint in _FREE:
        return None
    user = current_user()
    if not user:
        return None
    row = ban_of(get_db(), user["id"])
    if row is None:
        return None
    if request.headers.get("X-Requested-With") == "fetch" or request.accept_mimetypes.best == "application/json":
        abort(403)
    flash(ban_text(row))
    return redirect(social._safe_back(url_for("social.feed")), code=303)


# ───────── denúncias
def group_of(db, kind, target_id):
    """Grupo ao qual o alvo pertence (publicação ou comentário de grupo), para a equipe do grupo também ver."""
    if kind == "post":
        row = db.execute("SELECT group_id FROM posts WHERE id=?", (target_id,)).fetchone()
    elif kind == "comment":
        row = db.execute("SELECT p.group_id FROM post_comments c JOIN posts p ON p.id=c.post_id WHERE c.id=?", (target_id,)).fetchone()
    elif kind == "oracao_campanha":
        row = db.execute("SELECT c.group_id FROM fund_prayers p JOIN fund_campaigns c ON c.id=p.campaign_id WHERE p.id=?", (target_id,)).fetchone()
    elif kind == "comprovante_campanha":
        row = db.execute("SELECT group_id FROM fund_expenses WHERE id=?", (target_id,)).fetchone()
    elif kind == "campanha":                                  # a campanha inteira (fund_moderation): quem decide é o dono do site
        row = db.execute("SELECT group_id FROM fund_campaigns WHERE id=?", (target_id,)).fetchone()
    else:
        return None
    return row[0] if row else None


def after_report(db, kind, target_id):
    """Chamado logo depois de gravar uma denúncia nova (dentro da transação)."""
    group_id = group_of(db, kind, target_id)
    if group_id:
        db.execute("UPDATE community_reports SET group_id=? WHERE kind=? AND target_id=? AND group_id IS NULL", (group_id, kind, target_id))
    if kind in TARGETS:
        n = db.execute("SELECT count(DISTINCT reporter_id) FROM community_reports WHERE kind=? AND target_id=? AND resolved=0",
                       (kind, target_id)).fetchone()[0]
        if n >= AUTO_HIDE:
            table = TARGETS[kind][0]
            db.execute(f"UPDATE {table} SET hidden=1 WHERE id=? AND hidden=0", (target_id,))
            db.execute("UPDATE community_reports SET outcome='auto' WHERE kind=? AND target_id=? AND resolved=0", (kind, target_id))


def close(db, kind, target_id, removed):
    """Fecha as denúncias de um alvo. Se o conteúdo saiu, avisa quem denunciou."""
    reporters = [r[0] for r in db.execute("SELECT DISTINCT reporter_id FROM community_reports WHERE kind=? AND target_id=? AND resolved=0",
                                          (kind, target_id))]
    db.execute("UPDATE community_reports SET resolved=1, outcome=? WHERE kind=? AND target_id=? AND resolved=0",
               ("removido" if removed else "mantido", kind, target_id))
    if removed:
        for uid in reporters:
            friends.notify(db, uid, "denuncia_ok", None, None)


def hide(db, kind, target_id):
    table = TARGETS[kind][0]
    db.execute(f"UPDATE {table} SET hidden=1 WHERE id=?", (target_id,))
    close(db, kind, target_id, True)
    if kind == "story":                            # quem publicou fica sabendo por que o story sumiu
        author = author_of(db, kind, target_id)
        if author:
            friends.notify(db, author, "story_retirado", None, None)


def restore(db, kind, target_id):
    table = TARGETS[kind][0]
    db.execute(f"UPDATE {table} SET hidden=0 WHERE id=? AND hidden=1", (target_id,))
    close(db, kind, target_id, False)


def author_of(db, kind, target_id):
    if kind in TARGETS:
        table, column = TARGETS[kind]
        row = db.execute(f"SELECT {column} FROM {table} WHERE id=?", (target_id,)).fetchone()
    elif kind == "perfil":
        return target_id
    elif kind == "mensagem":
        row = db.execute("SELECT sender_id FROM dm_messages WHERE id=?", (target_id,)).fetchone()
    elif kind == "event":
        row = db.execute("SELECT user_id FROM events WHERE id=?", (target_id,)).fetchone()
    else:
        return None
    return row[0] if row else None


def group_reports(db, group_id):
    """Fila da equipe de um grupo: denúncias abertas de publicações, comentários e orações de campanha dele, uma linha por
    alvo, com o endereço onde ver (link)."""
    import fund_talk
    rows = db.execute("""SELECT r.kind, r.target_id, count(*) AS n, max(r.created) AS last, group_concat(DISTINCT r.reason) AS reasons, max(r.outcome) AS outcome,
                         CASE r.kind WHEN 'post' THEN (SELECT substr(body,1,200) FROM posts WHERE id=r.target_id)
                                     WHEN 'oracao_campanha' THEN (SELECT substr(body,1,200) FROM fund_prayers WHERE id=r.target_id)
                                     ELSE (SELECT substr(body,1,200) FROM post_comments WHERE id=r.target_id) END AS snippet,
                         CASE r.kind WHEN 'post' THEN r.target_id WHEN 'oracao_campanha' THEN NULL
                                     ELSE (SELECT post_id FROM post_comments WHERE id=r.target_id) END AS post_id
                         FROM community_reports r WHERE r.group_id=? AND r.resolved=0 AND r.kind IN ('post','comment','oracao_campanha')
                         GROUP BY r.kind, r.target_id ORDER BY last DESC LIMIT 30""", (group_id,)).fetchall()
    out = []
    for r in rows:
        link = fund_talk.report_link(db, r["kind"], r["target_id"]) if r["kind"] != "post" else None
        out.append(dict(r, link=link or (url_for("social.post_page", post_id=r["post_id"]) if r["post_id"] else "")))
    return out


@social.bp.post("/comunidade/g/<slug>/denuncias")
@login_required
def group_report_action(slug):
    """A equipe do grupo decide: retirar ou manter. Vale só para o que é do próprio grupo."""
    social.gate()
    db = get_db()
    g = social._group(db, slug)
    import staff
    user = current_user()
    staff.require(db, g["id"], user, "moderar")
    kind, target = request.form.get("kind"), request.form.get("target", type=int)
    if kind not in GROUP_KINDS or not target or group_of(db, kind, target) != g["id"]:
        abort(404)
    with db:
        if request.form.get("acao") == "retirar":
            hide(db, kind, target)
            staff.log(db, g["id"], user, "denuncia_retirar")
            flash("Conteúdo retirado. Quem denunciou recebe um aviso.")
        else:
            restore(db, kind, target)
            staff.log(db, g["id"], user, "denuncia_manter")
            flash("Denúncia encerrada. O conteúdo continua no grupo.")
    return redirect(url_for("social.group", slug=slug) + "#moderacao", code=303)


@social.bp.post("/comunidade/u/<handle>/denunciar")
@login_required
def report_profile(handle):
    social.gate()
    from community import report
    db = get_db()
    person = social._profile_by_handle(db, handle)
    if person["user_id"] == current_user()["id"]:
        abort(400)
    flash("Denúncia recebida. A equipe vai olhar este perfil." if report("perfil", person["user_id"], request.form.get("reason"), request.form.get("note"))
          else "Você já denunciou este perfil. Vamos analisar.")
    return redirect(url_for("social.profile", handle=handle), code=303)


# ───────── silenciar
def muted(db, me, other):
    return bool(db.execute("SELECT 1 FROM user_mutes WHERE muter_id=? AND muted_id=?", (me, other)).fetchone())


MUTE_SQL = "p.user_id NOT IN (SELECT muted_id FROM user_mutes WHERE muter_id=?)"


@social.bp.post("/comunidade/u/<handle>/silenciar")
@login_required
def mute(handle):
    social.gate()
    db = get_db()
    me = current_user()
    person = social._profile_by_handle(db, handle)
    if person["user_id"] == me["id"]:
        abort(400)
    with db:
        if muted(db, me["id"], person["user_id"]):
            db.execute("DELETE FROM user_mutes WHERE muter_id=? AND muted_id=?", (me["id"], person["user_id"]))
            flash(f"{person['name']} voltou a aparecer no seu feed.")
        else:
            db.execute("INSERT OR IGNORE INTO user_mutes(muter_id,muted_id,created) VALUES(?,?,?)", (me["id"], person["user_id"], _now()))
            flash(f"{person['name']} foi silenciado. As publicações somem do seu feed, sem aviso e sem desfazer a amizade.")
    return redirect(social._safe_back(url_for("social.profile", handle=handle)), code=303)


# ───────── painel do dono do site
def admin_action(db, action, form, me):
    """Ações novas do painel /ademir/comunidade. Devolve a mensagem para o flash ou None se a ação não é daqui."""
    kind, target = form.get("kind"), form.get("target", type=int)
    if kind == "campanha":                  # denúncia de campanha: a decisão (e a pausa) fica na fila da arrecadação
        return "Decida as denúncias de campanha em Arrecadação, Denúncias."
    if action == "retirar" and kind in TARGETS and target:
        hide(db, kind, target)
        return "Conteúdo retirado. Quem denunciou recebe um aviso."
    if action == "manter" and kind and target:
        if kind in TARGETS:
            restore(db, kind, target)
        else:
            close(db, kind, target, False)
        return "Denúncia encerrada."
    if action == "suspender":
        uid = form.get("user", type=int)
        days = form.get("dias", "7")
        if not uid or days not in BAN_DAYS or uid == me["id"]:
            return "Escolha a pessoa e o prazo."
        until = 0 if days == "0" else _now() + int(days) * 86400
        db.execute("""INSERT INTO community_bans(user_id,until,reason,by_id,created) VALUES(?,?,?,?,?)
                      ON CONFLICT(user_id) DO UPDATE SET until=excluded.until, reason=excluded.reason, by_id=excluded.by_id, created=excluded.created""",
                   (uid, until, (form.get("motivo") or "").strip()[:200], me["id"], _now()))
        friends.notify(db, uid, "suspensao", None, None)
        if kind and target:
            if kind in TARGETS:
                hide(db, kind, target)
            else:
                close(db, kind, target, True)
        return f"Participação suspensa ({BAN_DAYS[days].lower()})."
    if action == "liberar":
        db.execute("DELETE FROM community_bans WHERE user_id=?", (form.get("user", type=int),))
        return "Suspensão encerrada."
    return None


def admin_reports(db):
    """Fila do dono do site: uma linha por alvo, com autor e trecho."""
    rows = db.execute("""SELECT r.kind, r.target_id, count(*) AS n, max(r.created) AS last, group_concat(DISTINCT r.reason) AS reasons,
                         max(r.outcome) AS outcome, group_concat(nullif(r.note,''), ' / ') AS notes, g.name AS group_name
                         FROM community_reports r LEFT JOIN groups g ON g.id=r.group_id WHERE r.resolved=0
                         GROUP BY r.kind, r.target_id ORDER BY (max(r.outcome)='auto') DESC, last DESC LIMIT 100""").fetchall()
    out = []
    for r in rows:
        item = dict(r)
        item["author_id"] = author_of(db, r["kind"], r["target_id"])
        snippet = link = ""
        if r["kind"] == "post":
            row = db.execute("SELECT substr(body,1,200), hidden FROM posts WHERE id=?", (r["target_id"],)).fetchone()
            snippet, link = (row[0] if row else ""), url_for("social.post_page", post_id=r["target_id"])
        elif r["kind"] == "comment":
            import fund_talk
            row = db.execute("SELECT substr(body,1,200), post_id FROM post_comments WHERE id=?", (r["target_id"],)).fetchone()
            snippet, link = (row[0] if row else ""), (url_for("social.post_page", post_id=row[1]) + "#comentarios" if row else "")
            link = fund_talk.report_link(db, "comment", r["target_id"]) or link          # comentário de campanha: a página dela
        elif r["kind"] == "oracao_campanha":
            import fund_talk
            row = db.execute("SELECT substr(body,1,200) FROM fund_prayers WHERE id=?", (r["target_id"],)).fetchone()
            snippet, link = (row[0] if row else ""), (fund_talk.report_link(db, r["kind"], r["target_id"]) or "")
        elif r["kind"] == "comprovante_campanha":
            import fund_proofs
            snippet, link = fund_proofs.report_snippet(db, r["target_id"])
        elif r["kind"] == "campanha":
            row = db.execute("SELECT title FROM fund_campaigns WHERE id=?", (r["target_id"],)).fetchone()
            snippet, link = (row[0] if row else ""), url_for("fund_moderation.admin_review", cid=r["target_id"])
        elif r["kind"] == "reflexao":
            row = db.execute("SELECT substr(body,1,200) FROM daily_reflections WHERE id=?", (r["target_id"],)).fetchone()
            snippet = row[0] if row else ""
        elif r["kind"] == "story":
            row = db.execute("SELECT kind, body, verse_id, media_id FROM stories WHERE id=?", (r["target_id"],)).fetchone()
            if row:
                import corpus
                verse = corpus.verse_by_id(row["verse_id"]) if row["verse_id"] else None
                snippet = " · ".join(x for x in (verse["reference"] if verse else "", row["body"]) if x) or "(foto sem legenda)"
                link = url_for("social.story_review", story_id=r["target_id"])
        elif r["kind"] == "grupo":
            row = db.execute("SELECT name, slug FROM groups WHERE id=?", (r["target_id"],)).fetchone()
            snippet, link = (row[0], url_for("social.group", slug=row[1])) if row else ("", "")
        elif r["kind"] == "event":
            row = db.execute("SELECT title FROM events WHERE id=?", (r["target_id"],)).fetchone()
            snippet, link = (row[0] if row else ""), url_for("events.detail", event_id=r["target_id"])
        elif r["kind"] == "mensagem":
            row = db.execute("SELECT substr(body,1,200) FROM dm_messages WHERE id=?", (r["target_id"],)).fetchone()
            snippet = row[0] if row else ""
        elif r["kind"] == "perfil":
            row = db.execute("SELECT handle FROM user_profiles WHERE user_id=?", (r["target_id"],)).fetchone()
            link = url_for("social.profile", handle=row[0]) if row and row[0] else ""
        if item["author_id"]:
            who = db.execute("SELECT COALESCE(NULLIF(pr.display_name,''), u.name) FROM users u LEFT JOIN user_profiles pr ON pr.user_id=u.id WHERE u.id=?",
                             (item["author_id"],)).fetchone()
            item["author"] = who[0] if who else ""
            item["banned"] = ban_of(db, item["author_id"]) is not None
        item["snippet"], item["link"] = snippet, link
        out.append(item)
    return out


def bans(db):
    return db.execute("""SELECT b.*, COALESCE(NULLIF(pr.display_name,''), u.name) AS name FROM community_bans b JOIN users u ON u.id=b.user_id
                         LEFT JOIN user_profiles pr ON pr.user_id=b.user_id WHERE b.until=0 OR b.until>? ORDER BY b.created DESC LIMIT 50""",
                      (_now(),)).fetchall()
