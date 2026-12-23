"""Painel do usuário: perfil (com foto), dados da conta, plano e uso, faturas, privacidade e suporte.

Pensado como a base de uma futura rede social cristã: o perfil já tem identificador público (@nome),
igreja, cidade, versículo preferido e três níveis de visibilidade. O padrão é PRIVADO. Nada aparece
fora da conta sem a pessoa escolher, e a foto só sai para quem o nível de visibilidade permitir.
"""
import base64
import io
import json
import re
import time
from datetime import datetime, timezone

from flask import Blueprint, Response, abort, current_app, flash, g, jsonify, make_response, redirect, render_template, request, url_for

import billing
import telemetry
from accounts import _is_owner, current_user, login_required, admin_required
from core import get_db

try:                                    # Pillow é opcional: com ele a foto é recortada e reduzida
    from PIL import Image, ImageOps
except ImportError:                     # pragma: no cover - depende do ambiente
    Image = ImageOps = None

bp = Blueprint("panel", __name__)

VISIBILITY = (("private", "Privado", "Só você vê seu perfil."),
              ("members", "Membros", "Pessoas com conta no site podem ver seu perfil e sua foto."),
              ("public", "Público", "Qualquer pessoa com o link vê seu perfil e sua foto."))
RESERVED = {"admin", "ademir", "conta", "entrar", "sair", "u", "perfil", "api", "static", "loja", "estudo", "biblia", "suporte",
            "afiliados", "assinatura", "checkout", "webhooks", "privacidade", "termos", "ajuda", "bibliadebolso", "moderador", "oficial"}
HANDLE_RE = re.compile(r"[a-z0-9_]{3,24}")
CATEGORIES = (("conta", "Minha conta"), ("cobranca", "Cobrança e planos"), ("ia", "Guia de estudos (IA)"),
              ("loja", "Loja e pedidos"), ("privacidade", "Privacidade e dados"), ("bug", "Algo não funciona"), ("conteudo", "Erro no conteúdo de estudo"), ("outro", "Outro assunto"))
AVATAR_SIDE = 384
AVATAR_MAX_UPLOAD = 4 * 1024 * 1024
AVATAR_MAX_RAW = 200 * 1024            # sem Pillow não dá para reduzir, então o limite é menor


# ───────────────────────── Esquema ─────────────────────────

def init_panel(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS user_profiles(
            user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
            handle TEXT UNIQUE COLLATE NOCASE,
            display_name TEXT NOT NULL DEFAULT '', bio TEXT NOT NULL DEFAULT '',
            church TEXT NOT NULL DEFAULT '', denomination TEXT NOT NULL DEFAULT '',
            city TEXT NOT NULL DEFAULT '', uf TEXT NOT NULL DEFAULT '',
            favorite_verse TEXT NOT NULL DEFAULT '',
            visibility TEXT NOT NULL DEFAULT 'private' CHECK(visibility IN ('private','members','public')),
            notify_account INTEGER NOT NULL DEFAULT 1, notify_study INTEGER NOT NULL DEFAULT 0, notify_news INTEGER NOT NULL DEFAULT 0,
            avatar_version INTEGER NOT NULL DEFAULT 0, updated_at INTEGER NOT NULL DEFAULT 0);
        CREATE TABLE IF NOT EXISTS user_avatars(
            user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
            mime TEXT NOT NULL, data_b64 TEXT NOT NULL, updated_at INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS support_tickets(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            category TEXT NOT NULL, subject TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'open' CHECK(status IN ('open','answered','closed')),
            created INTEGER NOT NULL, updated INTEGER NOT NULL);
        CREATE INDEX IF NOT EXISTS support_by_user ON support_tickets(user_id, updated DESC);
        CREATE TABLE IF NOT EXISTS support_messages(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ticket_id INTEGER NOT NULL REFERENCES support_tickets(id) ON DELETE CASCADE,
            author TEXT NOT NULL CHECK(author IN ('user','team')), body TEXT NOT NULL, ts INTEGER NOT NULL);
    """)


def profile_of(db, user_id):
    row = db.execute("SELECT * FROM user_profiles WHERE user_id=?", (user_id,)).fetchone()
    if row is None:
        with db:
            db.execute("INSERT OR IGNORE INTO user_profiles(user_id) VALUES(?)", (user_id,))
        row = db.execute("SELECT * FROM user_profiles WHERE user_id=?", (user_id,)).fetchone()
    return row


def _clean(value, limit):
    return re.sub(r"[\x00-\x08\x0b-\x1f\x7f]", "", (value or "")).strip()[:limit]


def _fmt_day(stamp):
    return datetime.fromtimestamp(stamp, telemetry.BRT).strftime("%d/%m/%Y")


def _context(section, **extra):
    if "profile" not in extra:
        extra["profile"] = profile_of(get_db(), g.user["id"])
    return dict(section=section, is_owner_account=_is_owner(g.user), **extra)


# ───────────────────────── Visão geral ─────────────────────────

def overview():
    """Renderizada por accounts.profile (/conta)."""
    import plans
    db = get_db()
    uid = g.user["id"]
    portal_sql, portal_args = billing.portal_statement(uid)
    # Franquia, contagens, cobranças e perfil: uma só viagem ao banco.
    info, (count_rows, portal_rows, profile_rows) = plans.usage_with(db, uid, g.user, extra=[
        ("""SELECT (SELECT count(*) FROM support_tickets WHERE user_id=? AND status='answered'),
                   (SELECT count(*) FROM library_favorites WHERE user_id=?),
                   (SELECT count(*) FROM bible_notes WHERE user_id=?),
                   (SELECT count(*) FROM study_chats WHERE user_id=?)""", (uid, uid, uid, uid)),
        (portal_sql, tuple(portal_args)),
        ("SELECT * FROM user_profiles WHERE user_id=?", (uid,))])
    row = count_rows.fetchone()
    tickets, counts = row[0], dict(favorites=row[1], notes=row[2], chats=row[3])
    profile = profile_rows.fetchone() or profile_of(db, uid)
    return render_template("panel_overview.html", user=g.user, info=info, answered=tickets, counts=counts,
                           billing_orders=billing.portal_options(portal_rows),
                           **_context("visao", profile=profile))


# ───────────────────────── Perfil e foto ─────────────────────────

@bp.route("/conta/perfil", methods=["GET", "POST"])
@login_required
def profile_edit():
    # Com a comunidade ligada existe um editor de perfil só: o da comunidade (mesmos campos, mais foto de capa e avisos).
    from community import visible as community_visible
    if request.method == "GET" and community_visible():
        return redirect(url_for("social.edit_profile"))
    db = get_db()
    profile = profile_of(db, g.user["id"])
    if request.method == "POST":
        form = request.form
        handle = _clean(form.get("handle"), 40).lower().lstrip("@")
        values = dict(display_name=_clean(form.get("display_name"), 60), bio=_clean(form.get("bio"), 280),
                      church=_clean(form.get("church"), 80), denomination=_clean(form.get("denomination"), 60),
                      city=_clean(form.get("city"), 60), uf=_clean(form.get("uf"), 10).upper(),
                      favorite_verse=_clean(form.get("favorite_verse"), 120), visibility=form.get("visibility", "private"))
        error = None
        # Campo vazio mantém o @ atual. Apagar o @ de quem já participa da comunidade derrubava (erro 500) toda
        # página em que a pessoa aparecia para os outros: publicações, amigos, aniversários, mensagens.
        handle = handle or (profile["handle"] or "")
        if handle and (not HANDLE_RE.fullmatch(handle) or handle in RESERVED):
            error = "O nome de usuário tem de 3 a 24 letras minúsculas, números ou _ e não pode ser um nome reservado."
        elif values["visibility"] not in {v[0] for v in VISIBILITY}:
            error = "Escolha uma visibilidade válida."
        elif values["uf"] and not re.fullmatch(r"[A-Z]{2}", values["uf"]):
            error = "Use a sigla do estado, por exemplo SP."
        elif values["visibility"] != "private" and not (handle or profile["handle"]):
            error = "Para ter um perfil visível, escolha um nome de usuário."
        if not error:
            try:
                with db:
                    db.execute("""UPDATE user_profiles SET handle=?, display_name=?, bio=?, church=?, denomination=?, city=?, uf=?,
                                  favorite_verse=?, visibility=?, updated_at=? WHERE user_id=?""",
                               (handle or None, values["display_name"], values["bio"], values["church"], values["denomination"],
                                values["city"], values["uf"], values["favorite_verse"], values["visibility"], int(time.time()), g.user["id"]))
                flash("Perfil salvo.", "toast")
                return redirect(url_for("panel.profile_edit"), code=303)
            except Exception as problem:     # UNIQUE do handle
                if "UNIQUE" not in str(problem).upper():
                    raise
                error = "Esse nome de usuário já está em uso."
        flash(error)
        profile = {**dict(profile), **values, "handle": handle}
    return render_template("panel_profile.html", visibilities=VISIBILITY, pillow=Image is not None, **_context("perfil", profile=profile))


def _process_image(raw):
    """Valida e normaliza a foto. Devolve (mime, bytes) ou levanta ValueError com a mensagem para a pessoa."""
    if len(raw) > AVATAR_MAX_UPLOAD:
        raise ValueError("A foto passa de 4 MB. Escolha uma menor.")
    magic = {b"\xff\xd8\xff": "image/jpeg", b"\x89PNG": "image/png", b"RIFF": "image/webp"}
    kind = next((mime for sig, mime in magic.items() if raw.startswith(sig)), None)
    if kind is None or (kind == "image/webp" and raw[8:12] != b"WEBP"):
        raise ValueError("Use uma foto JPG, PNG ou WebP.")
    if Image is None:
        if len(raw) > AVATAR_MAX_RAW:
            raise ValueError("Neste servidor a foto precisa ter até 200 KB (instale a biblioteca Pillow para reduzir fotos automaticamente).")
        return kind, raw
    try:
        Image.MAX_IMAGE_PIXELS = 40_000_000
        picture = Image.open(io.BytesIO(raw))
        if picture.width * picture.height > 16_000_000:       # lê só o cabeçalho; decodificar 80 Mpx custa ~500 MB de memória
            raise ValueError("Essa imagem é grande demais. Use uma foto de até 16 megapixels.")
        # JPEG: decodifica já reduzida (nunca menor que o lado da foto de perfil) e só então gira e recorta.
        # Uma foto de 12 Mpx inteira ocupava ~100 MB de memória num servidor de 512 MB.
        picture.draft("RGB", (AVATAR_SIDE, AVATAR_SIDE))
        picture.load()
        picture = ImageOps.exif_transpose(picture)
        picture = ImageOps.fit(picture.convert("RGB"), (AVATAR_SIDE, AVATAR_SIDE), Image.LANCZOS)
    except ValueError:
        raise
    except Exception:
        raise ValueError("Não consegui abrir essa imagem. Tente outra foto.")
    out = io.BytesIO()
    picture.save(out, "WEBP", quality=82, method=4)      # reexportar remove EXIF e GPS da foto original
    return "image/webp", out.getvalue()


@bp.post("/conta/foto")
@login_required
def avatar_upload():
    upload = request.files.get("photo")
    if upload is None or not upload.filename:
        flash("Escolha uma foto.")
        return redirect(url_for("panel.profile_edit"))
    try:
        mime, data = _process_image(upload.read(AVATAR_MAX_UPLOAD + 1))
    except ValueError as problem:
        flash(str(problem))
        return redirect(url_for("panel.profile_edit"))
    stamp = int(time.time())
    db = get_db()
    profile_of(db, g.user["id"])
    with db:
        db.execute("""INSERT INTO user_avatars(user_id,mime,data_b64,updated_at) VALUES(?,?,?,?)
                      ON CONFLICT(user_id) DO UPDATE SET mime=excluded.mime,data_b64=excluded.data_b64,updated_at=excluded.updated_at""",
                   (g.user["id"], mime, base64.b64encode(data).decode(), stamp))
        db.execute("UPDATE user_profiles SET avatar_version=MAX(avatar_version+1, ?), updated_at=? WHERE user_id=?", (stamp, stamp, g.user["id"]))
    flash("Foto atualizada.", "toast")
    return redirect(url_for("panel.profile_edit"), code=303)


@bp.post("/conta/foto/remover")
@login_required
def avatar_remove():
    db = get_db()
    with db:
        db.execute("DELETE FROM user_avatars WHERE user_id=?", (g.user["id"],))
        db.execute("UPDATE user_profiles SET avatar_version=0, updated_at=? WHERE user_id=?", (int(time.time()), g.user["id"]))
    flash("Foto removida.", "toast")
    return redirect(url_for("panel.profile_edit"), code=303)


def _can_view(profile, viewer):
    if viewer is not None and viewer["id"] == profile["user_id"]:
        return True
    return profile["visibility"] == "public" or (profile["visibility"] == "members" and viewer is not None)


@bp.get("/avatar/<int:user_id>")
def avatar(user_id):
    db = get_db()
    row = profile = db.execute("""SELECT pr.user_id, pr.visibility, a.mime, a.data_b64 FROM user_profiles pr
                                  JOIN user_avatars a ON a.user_id=pr.user_id WHERE pr.user_id=?""", (user_id,)).fetchone()
    if row is None or not _can_view(profile, current_user()):
        abort(404)
    response = make_response(base64.b64decode(row["data_b64"]))
    response.headers["Content-Type"] = row["mime"]
    response.headers["X-Content-Type-Options"] = "nosniff"
    age = 86400 if request.args.get("v") else 3600        # com ?v= o endereço muda quando a foto muda
    response.headers["Cache-Control"] = f"private, max-age={age}" if profile["visibility"] != "public" else f"public, max-age={age}"
    response.headers["Content-Security-Policy"] = "default-src 'none'; sandbox"
    return response


@bp.get("/u/<handle>")
def public_profile(handle):
    db = get_db()
    profile = db.execute("SELECT * FROM user_profiles WHERE handle=?", (handle.lower(),)).fetchone()
    if profile is None or not _can_view(profile, current_user()):
        abort(404)
    since = db.execute("SELECT created_at FROM users WHERE id=? AND disabled=0", (profile["user_id"],)).fetchone()
    if since is None:
        abort(404)
    # Com a comunidade ligada existe um perfil só: o da comunidade (publicações, amigos, conquistas).
    from community import visible as community_visible
    if community_visible():
        return redirect(url_for("social.profile", handle=profile["handle"]))
    name = profile["display_name"] or "Leitor"
    streak = db.execute("SELECT count(DISTINCT day) FROM journey_events WHERE user_id=?", (profile["user_id"],)).fetchone()[0]
    return render_template("panel_public.html", p=profile, name=name, since=str(since["created_at"])[:4], days_active=streak,
                           mine=bool(g.user and g.user["id"] == profile["user_id"]), has_photo=bool(profile["avatar_version"]))


# ───────────────────────── Conta e dados ─────────────────────────

@bp.get("/conta/dados")
@login_required
def account_data():
    db = get_db()
    credential = db.execute("SELECT username FROM password_credentials WHERE user_id=?", (g.user["id"],)).fetchone()
    return render_template("panel_data.html", user=g.user, username=credential["username"] if credential else None,
                           created=str(g.user["created_at"])[:10], **_context("dados"))


EXPORTS = (   # (nome, SQL com um parâmetro user_id). Nunca inclui senhas, tokens ou identificadores de pagamento.
    ("perfil", "SELECT handle,display_name,bio,church,denomination,city,uf,favorite_verse,visibility FROM user_profiles WHERE user_id=?"),
    ("favoritos", "SELECT verse_id,saved_at FROM library_favorites WHERE user_id=?"),
    ("historico_de_leitura", "SELECT verse_id,kind,occurred_at FROM library_history WHERE user_id=?"),
    ("anotacoes", "SELECT book,chapter,start_verse,end_verse,excerpt,color,title,body,created_at,updated_at FROM bible_notes WHERE user_id=?"),
    ("memorizacao", "SELECT verse_id,box,due_day,reviews,added_day FROM memo_cards WHERE user_id=?"),
    ("caminho", "SELECT route,stop_index,last_day FROM path_progress WHERE user_id=?"),
    ("planos_de_leitura", "SELECT plan_slug,reading_key FROM reading_plan_days WHERE user_id=?"),
    ("jornada", "SELECT day,kind,ref,xp FROM journey_events WHERE user_id=?"),
    ("conquistas", "SELECT slug,unlocked_at,source FROM user_achievements WHERE user_id=?"),
    ("compartilhamentos_fora", "SELECT day,channel,path FROM share_log WHERE user_id=?"),
    ("vitrine_da_jornada", "SELECT title_level,mascot,pinned,visibility FROM journey_prefs WHERE user_id=?"),
    ("caderno_das_trilhas", "SELECT plan_slug,reading_key,body,updated FROM trail_notes WHERE user_id=?"),
    ("aceites", "SELECT version,accepted_at FROM study_consents WHERE user_id=?"),
    ("estudos_conversas", "SELECT id,reference,updated_at FROM study_chats WHERE user_id=?"),
    ("estudos_mensagens", "SELECT t.chat_id,t.question,t.answer FROM study_turns t JOIN study_chats c ON c.id=t.chat_id WHERE c.user_id=? ORDER BY t.id"),
    ("assinaturas", "SELECT created,plan,sub_status,livemode FROM billing_orders WHERE user_id=?"),
    ("faturas", "SELECT i.invoice,i.amount,i.period_end FROM billing_invoices i JOIN billing_orders o ON o.id=i.order_id WHERE o.user_id=?"),
    ("pedidos_da_loja", "SELECT number,created,status,total,items FROM shop_orders WHERE user_id=?"),
    ("uso_de_ia", "SELECT ts,kind,model,input_tokens,output_tokens,seconds,chars FROM ai_usage WHERE user_id=?"),
    ("versiculo_por_email", "SELECT hour,last_day FROM verse_mail WHERE user_id=?"),
    ("versiculo_por_whatsapp", "SELECT hour,last_day,phone FROM verse_whatsapp WHERE user_id=?"),
    ("lembrete_de_leitura", "SELECT consented_at,last_sent FROM reading_reminders WHERE user_id=?"),
    ("chamados_de_suporte", "SELECT id,category,subject,status,created FROM support_tickets WHERE user_id=?"),
)


@bp.get("/conta/dados/exportar")
@login_required
def export_data():
    """Entrega uma cópia dos dados da pessoa (LGPD, art. 18, V). Campos de pagamento da Stripe e senhas ficam de fora."""
    db = get_db()
    user = g.user
    package = {"gerado_em": datetime.now(timezone.utc).isoformat(timespec="seconds"),
               "conta": {"id": user["id"], "nome": user["name"], "email": user["email"], "celular": user["phone_e164"],
                         "acesso_por": user["auth_provider"], "criada_em": str(user["created_at"])}}
    for name, sql in EXPORTS:
        try:
            package[name] = [dict(row) for row in db.execute(sql, (user["id"],))]
        except Exception:       # tabela ausente neste ambiente
            package[name] = []
    body = json.dumps(package, ensure_ascii=False, indent=1, default=str)
    return Response(body, mimetype="application/json", headers={
        "Content-Disposition": 'attachment; filename="meus-dados-bibliadebolso.json"', "Cache-Control": "no-store"})


# ───────────────────────── Plano, faturas ─────────────────────────

@bp.get("/conta/faturas")
@login_required
def invoices():
    from billing import portal_orders
    db = get_db()
    rows = db.execute("""
        SELECT i.invoice, i.amount, i.period_end, o.plan, o.livemode,
               i.amount + coalesce((SELECT sum(a.amount) FROM billing_adjustments a WHERE a.invoice=i.invoice),0) AS net
        FROM billing_invoices i JOIN billing_orders o ON o.id=i.order_id
        WHERE o.user_id=? ORDER BY i.period_end DESC LIMIT 60""", (g.user["id"],)).fetchall()
    import plans
    names = {p["code"]: p["name"] for p in plans.catalog(db)}
    shop = db.execute("SELECT id,number,created,status,total FROM shop_orders WHERE user_id=? ORDER BY created DESC LIMIT 30", (g.user["id"],)).fetchall()
    import shop as shop_module
    return render_template("panel_invoices.html", rows=rows, labels=shop_module.STATUS_LABEL, names=names, shop=shop, billing_orders=portal_orders(db, g.user["id"]),
                           fmt_day=_fmt_day, **_context("faturas"))


# ───────────────────────── Privacidade e permissões ─────────────────────────

def _reminder_since(db):
    """Dia (dd/mm/aaaa) em que a pessoa ligou o lembrete de leitura, ou None se está desligado."""
    since = reading_reminder.state_for(db, g.user["id"])
    return _fmt_day(since) if since else None


@bp.route("/conta/privacidade", methods=["GET", "POST"])
@login_required
def privacy():
    import study
    db = get_db()
    if request.method == "POST":
        form = request.form
        with db:
            profile_of(db, g.user["id"])
            # As antigas caixas de e-mail saíram da tela: nenhum envio as lia. Os avisos que existem têm o próprio ajuste.
            db.execute("UPDATE user_profiles SET updated_at=? WHERE user_id=?", (int(time.time()), g.user["id"]))
            if form.get("visibility") in {v[0] for v in VISIBILITY}:
                profile = profile_of(db, g.user["id"])
                if form["visibility"] != "private" and not profile["handle"]:
                    flash("Escolha um nome de usuário no Perfil antes de tornar o perfil visível.")
                else:
                    db.execute("UPDATE user_profiles SET visibility=? WHERE user_id=?", (form["visibility"], g.user["id"]))
        flash("Preferências salvas.", "toast")
        return redirect(url_for("panel.privacy"), code=303)
    history = db.execute("SELECT 1 FROM library_history_consent WHERE user_id=?", (g.user["id"],)).fetchone() is not None
    chats = db.execute("SELECT count(*) FROM study_chats WHERE user_id=?", (g.user["id"],)).fetchone()[0]
    consents = db.execute("SELECT accepted_at FROM account_consents WHERE user_id=? ORDER BY accepted_at DESC LIMIT 1", (g.user["id"],)).fetchone()
    return render_template("panel_privacy.html", visibilities=VISIBILITY, study_consent=study._consented(db), history_consent=history,
                           chats=chats, account_consent=consents["accepted_at"] if consents else None,
                           verse_hour=verse_mail.hour_for(db, g.user["id"]), verse_hours=verse_mail.HOURS,
                           verse_channels=verse_mail.channels_for(db, g.user["id"], g.user["phone_e164"]), verse_whatsapp=verse_mail.whatsapp_on(),
                           reading_reminder_since=_reminder_since(db), **_context("privacidade"))


# ───────────────────────── Suporte ─────────────────────────

def _notify_support(ticket_id, user, category, subject, body):
    """Avisa o time por e-mail (se a caixa estiver configurada). O chamado já está salvo mesmo que o envio falhe."""
    import os
    import shop
    destination = os.environ.get("SUPPORT_EMAIL")
    if not destination:
        return False
    text = (f"Novo chamado #{ticket_id} ({category}) de {user['name']} <{user['email'] or 'sem e-mail'}>\n\n"
            f"{subject}\n\n{body}\n\nResponder em: {current_app.config.get('PUBLIC_BASE_URL', '')}/ademir/suporte")
    return shop._send_mail(destination, f"[Suporte] #{ticket_id} {subject[:60]}", text)


@bp.route("/conta/suporte", methods=["GET", "POST"])
@login_required
def support():
    db = get_db()
    if request.method == "POST":
        category = request.form.get("category", "outro")
        subject, body = _clean(request.form.get("subject"), 120), _clean(request.form.get("body"), 4000)
        if category not in dict(CATEGORIES) or len(subject) < 4 or len(body) < 10:
            flash("Informe o assunto e descreva o que aconteceu (pelo menos algumas palavras).")
        else:
            now = int(time.time())
            open_count = db.execute("SELECT count(*) FROM support_tickets WHERE user_id=? AND status<>'closed' AND created>?", (g.user["id"], now - 86400)).fetchone()[0]
            if open_count >= 5:
                flash("Você já abriu vários chamados hoje. Responda aos que estão abertos ou aguarde nosso retorno.")
            else:
                with db:
                    cursor = db.execute("INSERT INTO support_tickets(user_id,category,subject,created,updated) VALUES(?,?,?,?,?)",
                                        (g.user["id"], category, subject, now, now))
                    ticket_id = cursor.lastrowid
                    db.execute("INSERT INTO support_messages(ticket_id,author,body,ts) VALUES(?,?,?,?)", (ticket_id, "user", body, now))
                _notify_support(ticket_id, g.user, dict(CATEGORIES)[category], subject, body)
                flash("Chamado enviado. Responderemos aqui no painel.", "toast")
                return redirect(url_for("panel.ticket", ticket_id=ticket_id), code=303)
    tickets = db.execute("SELECT * FROM support_tickets WHERE user_id=? ORDER BY updated DESC LIMIT 50", (g.user["id"],)).fetchall()
    return render_template("panel_support.html", tickets=tickets, categories=CATEGORIES, fmt_day=_fmt_day, **_context("suporte"))


def _owned_ticket(db, ticket_id):
    ticket = db.execute("SELECT * FROM support_tickets WHERE id=? AND user_id=?", (ticket_id, g.user["id"])).fetchone()
    if ticket is None:
        abort(404)
    return ticket


@bp.route("/conta/suporte/<int:ticket_id>", methods=["GET", "POST"])
@login_required
def ticket(ticket_id):
    db = get_db()
    row = _owned_ticket(db, ticket_id)
    if request.method == "POST":
        body = _clean(request.form.get("body"), 4000)
        if row["status"] == "closed":
            flash("Este chamado foi encerrado. Abra um novo se precisar.")
        elif len(body) < 2:
            flash("Escreva sua mensagem.")
        else:
            now = int(time.time())
            with db:
                db.execute("INSERT INTO support_messages(ticket_id,author,body,ts) VALUES(?,?,?,?)", (ticket_id, "user", body, now))
                db.execute("UPDATE support_tickets SET status='open', updated=? WHERE id=?", (now, ticket_id))
            _notify_support(ticket_id, g.user, "resposta", row["subject"], body)
            return redirect(url_for("panel.ticket", ticket_id=ticket_id), code=303)
    messages = db.execute("SELECT * FROM support_messages WHERE ticket_id=? ORDER BY id", (ticket_id,)).fetchall()
    return render_template("panel_ticket.html", t=row, messages=messages, fmt_day=_fmt_day, **_context("suporte"))


@bp.post("/conta/suporte/<int:ticket_id>/encerrar")
@login_required
def ticket_close(ticket_id):
    db = get_db()
    _owned_ticket(db, ticket_id)
    with db:
        db.execute("UPDATE support_tickets SET status='closed', updated=? WHERE id=?", (int(time.time()), ticket_id))
    flash("Chamado encerrado.", "toast")
    return redirect(url_for("panel.support"), code=303)


@bp.get("/ademir/suporte")
@admin_required
def admin_support():
    db = get_db()
    status = request.args.get("status", "open")
    where, args = ("", ()) if status == "all" else ("WHERE t.status=?", (status if status in ("open", "answered", "closed") else "open",))
    rows = db.execute(f"""SELECT t.*, u.name, u.email FROM support_tickets t JOIN users u ON u.id=t.user_id {where}
                          ORDER BY t.updated DESC LIMIT 200""", args).fetchall()
    counts = {r["status"]: r["n"] for r in db.execute("SELECT status, count(*) n FROM support_tickets GROUP BY status")}
    return render_template("admin_support.html", rows=rows, counts=counts, status=status, fmt_day=_fmt_day)


@bp.route("/ademir/suporte/<int:ticket_id>", methods=["GET", "POST"])
@admin_required
def admin_ticket(ticket_id):
    db = get_db()
    row = db.execute("""SELECT t.*, u.name, u.email FROM support_tickets t JOIN users u ON u.id=t.user_id WHERE t.id=?""", (ticket_id,)).fetchone()
    if row is None:
        abort(404)
    if request.method == "POST":
        action = request.form.get("action", "reply")
        now = int(time.time())
        if action == "close":
            with db:
                db.execute("UPDATE support_tickets SET status='closed', updated=? WHERE id=?", (now, ticket_id))
        else:
            body = _clean(request.form.get("body"), 4000)
            if len(body) < 2:
                flash("Escreva a resposta.")
                return redirect(url_for("panel.admin_ticket", ticket_id=ticket_id))
            with db:
                db.execute("INSERT INTO support_messages(ticket_id,author,body,ts) VALUES(?,?,?,?)", (ticket_id, "team", body, now))
                db.execute("UPDATE support_tickets SET status='answered', updated=? WHERE id=?", (now, ticket_id))
            if row["email"]:
                import shop
                shop._send_mail(row["email"], f"Resposta ao seu chamado #{ticket_id}",
                                f"{body}\n\nVocê também pode ver esta resposta em {current_app.config.get('PUBLIC_BASE_URL', '')}/conta/suporte/{ticket_id}")
        flash("Salvo.")
        return redirect(url_for("panel.admin_ticket", ticket_id=ticket_id))
    messages = db.execute("SELECT * FROM support_messages WHERE ticket_id=? ORDER BY id", (ticket_id,)).fetchall()
    return render_template("admin_ticket.html", t=row, messages=messages, fmt_day=_fmt_day)


import verse_mail  # noqa: E402,F401  (versículo do dia por e-mail, no mesmo blueprint)
import reading_reminder  # noqa: E402,F401  (lembrete de leitura por e-mail, no mesmo blueprint)
