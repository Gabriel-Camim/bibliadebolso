"""Ambiente de homologação. Só existe quando STAGING=1 (nunca na produção).

Mostra uma faixa "HOMOLOGAÇÃO", pede aos buscadores para não indexar, usa um banco temporário com contas e dados de exemplo e
oferece /homologacao para entrar com um toque como o dono, a Ana (organizadora) ou o Beto. Nada aqui toca em dados reais.
"""
import os
import time
from datetime import datetime, timedelta

from flask import Blueprint, abort, redirect, render_template, request, session, url_for

import accounts
from core import get_db

bp = Blueprint("staging", __name__)
OWNER_SUB = "staging-dono"
PEOPLE = (("dono", "Dono do site", OWNER_SUB, "dono@homologacao.invalid"),
          ("ana", "Ana Souza", "staging-ana", "ana@homologacao.invalid"),
          ("beto", "Beto Lima", "staging-beto", "beto@homologacao.invalid"),
          ("clara", "Clara Ribeiro", "staging-clara", "clara@homologacao.invalid"))


def active():
    return os.getenv("STAGING") == "1"


def seed(db):
    """Cria as contas de exemplo uma vez por banco."""
    if db.execute("SELECT 1 FROM users WHERE google_sub=?", (OWNER_SUB,)).fetchone():
        return
    with db:
        for i, (_key, name, sub, email) in enumerate(PEOPLE, start=1):
            db.execute("INSERT INTO users(google_sub,email,name,phone_e164,tutorial_seen) VALUES(?,?,?,?,1)", (sub, email, name, f"+55119876543{i:02d}"))
        db.execute("INSERT OR REPLACE INTO community_settings(key,value) VALUES('enabled','1')")
        from events import BRT
        day = datetime.now(BRT).replace(hour=19, minute=0, second=0, microsecond=0)
        rows = (("Culto de domingo", "culto", 2, 1, -26.3044, -48.8487, "Centro, Joinville", "Rua do Príncipe, 100", 1, 0, "Culto de celebração para toda a família."),
                ("Estudo bíblico de Romanos", "estudo", 2, 2, -23.5614, -46.6559, "Bela Vista, São Paulo", "Av. Paulista, 900", 1, 0, "Estudo semanal. Traga sua Bíblia."),
                ("Célula na casa da Ana", "familia", 2, 3, -22.9068, -43.1729, "Botafogo, Rio de Janeiro", "Rua Voluntários da Pátria, 45, apto 3", 0, 0, "Encontro pequeno em casa. O endereço aparece para quem confirmar."),
                ("Curso de Teologia Básica (online)", "estudo", 3, 4, 0, 0, "Online", "", 1, 1, "Aulas ao vivo pelo YouTube, com material de apoio."))
        sunday = (6 - day.weekday()) % 7 or 7          # próximo domingo (nunca hoje, para o culto não "começar" já passado)
        wednesday = (2 - day.weekday()) % 7 or 7
        for title, cat, owner, ahead, lat, lng, place, address, exact, online, text in rows:
            ahead = {"Culto de domingo": sunday, "Estudo bíblico de Romanos": wednesday}.get(title, ahead)
            start = int((day + timedelta(days=ahead)).timestamp())
            db.execute("INSERT INTO events(user_id,title,description,category,starts_at,place,address,lat,lng,exact,created,online) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                       (owner, title, text, cat, start, place, address, lat, lng, exact, int(time.time()), online))


def seed_social(db):
    """Algumas publicações, uma comunidade e uma página para a homologação não nascer vazia."""
    _seed_birthdates(db)
    if db.execute("SELECT 1 FROM posts LIMIT 1").fetchone():
        return
    now = int(time.time())
    with db:
        for uid, handle, name in ((1, "dono", "Dono do site"), (2, "ana_souza", "Ana Souza"), (3, "beto_lima", "Beto Lima"), (4, "clara_ribeiro", "Clara Ribeiro")):
            db.execute("INSERT OR IGNORE INTO user_profiles(user_id) VALUES(?)", (uid,))
            db.execute("UPDATE user_profiles SET handle=?, display_name=?, bio=?, city=?, visibility='members', updated_at=? WHERE user_id=?",
                       (handle, name, "Bem-vindo(a) à comunidade!" if uid == 2 else "", "Joinville" if uid == 2 else "", now, uid))
        db.execute("INSERT INTO groups(kind,slug,name,about,owner_id,created) VALUES('comunidade','jovens-da-esperanca','Jovens da Esperança','Grupo de jovens: estudos, louvor e amizade.',2,?)", (now,))
        db.execute("INSERT INTO groups(kind,slug,name,about,owner_id,created) VALUES('pagina','igreja-esperanca','Igreja Esperança','Página oficial: avisos, cultos e eventos.',2,?)", (now,))
        for gid, uid, role in ((1, 2, "dono"), (1, 3, "membro"), (2, 2, "dono"), (2, 3, "membro"), (2, 4, "membro")):
            db.execute("INSERT INTO group_members(group_id,user_id,role,created) VALUES(?,?,?,?)", (gid, uid, role, now))
        rows = ((2, None, 0, "post", "Que alegria ver essa comunidade nascendo! Deus seja louvado.", 23, now - 7200),
                (3, None, 0, "oracao", "Peço oração pela minha mãe, que fará uma cirurgia na quinta-feira.", None, now - 5400),
                (2, 2, 1, "post", "Culto de domingo às 18h. Traga um amigo!", None, now - 3600),
                (4, 1, 0, "post", "Quem vem para o estudo de quarta?", None, now - 1800))
        for uid, gid, as_page, kind, body, verse, created in rows:
            db.execute("INSERT INTO posts(user_id,group_id,as_page,kind,body,verse_id,created) VALUES(?,?,?,?,?,?,?)", (uid, gid, as_page, kind, body, verse, created))
        db.execute("INSERT INTO post_likes(post_id,user_id,created) VALUES(1,3,?),(1,4,?),(2,2,?),(2,4,?)", (now, now, now, now))
        db.execute("INSERT INTO post_comments(post_id,user_id,body,created) VALUES(2,2,'Estou orando por ela, irmão. Deus no controle!',?)", (now,))
        # Ana e Beto são amigos, Beto e Clara também; Clara pediu amizade ao dono. Assim aparecem pedidos e amigos de amigos.
        db.execute("INSERT OR IGNORE INTO friendships(a,b,requested_by,status,created,accepted) VALUES(2,3,2,'amigos',?,?),(3,4,3,'amigos',?,?)", (now,) * 4)
        db.execute("INSERT OR IGNORE INTO friendships(a,b,requested_by,status,created) VALUES(1,4,4,'pendente',?)", (now,))
        db.execute("INSERT INTO notifications(user_id,kind,actor_id,created) VALUES(1,'pedido',4,?)", (now,))


def _seed_birthdates(db):
    """Ana, Beto e Clara já têm data de nascimento (o aniversário da Ana cai daqui a dois dias, para aparecer na coluna).
    O dono fica sem, para a demonstração mostrar a pergunta de idade na primeira entrada."""
    from datetime import date, timedelta
    soon = date.today() + timedelta(days=2)
    ana = soon.replace(year=1995) if (soon.month, soon.day) != (2, 29) else date(1995, 3, 1)
    with db:
        for uid, born in ((2, ana.isoformat()), (3, "1990-06-14"), (4, "1998-09-03")):
            db.execute("INSERT OR IGNORE INTO social_prefs(user_id) VALUES(?)", (uid,))
            db.execute("UPDATE social_prefs SET birthdate=? WHERE user_id=? AND birthdate IS NULL", (born, uid))
        db.execute("UPDATE user_profiles SET church='Igreja Esperança' WHERE user_id IN (2,3) AND (church IS NULL OR church='')")


@bp.get("/homologacao")
def home():
    if not active():
        abort(404)
    return render_template("staging.html", people=PEOPLE)


@bp.post("/homologacao/entrar")
def enter():
    if not active():
        abort(404)
    row = db_row(request.form.get("quem", ""))
    if row is None:
        abort(400)
    accounts._renew_session()
    session["user_id"] = row["id"]
    return redirect(request.form.get("next") or url_for("events.index"), code=303)


def db_row(key):
    sub = next((p[2] for p in PEOPLE if p[0] == key), None)
    return get_db().execute("SELECT id FROM users WHERE google_sub=?", (sub,)).fetchone() if sub else None


def init_app(app):
    if not active():
        app.jinja_env.globals["staging_on"] = False
        return
    app.jinja_env.globals["staging_on"] = True

    @app.after_request
    def hide(response):
        response.headers["X-Robots-Tag"] = "noindex, nofollow, noarchive"
        return response
