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
                ("Célula na casa da Ana", "familia", 2, 3, -22.9068, -43.1729, "Botafogo, Rio de Janeiro", "Rua Voluntários da Pátria, 45, apto 3", 0, 0, "Encontro pequeno em casa. O endereço aparece para quem confirmar."))
        for title, cat, owner, ahead, lat, lng, place, address, exact, online, text in rows:
            start = int((day + timedelta(days=ahead)).timestamp())
            db.execute("INSERT INTO events(user_id,title,description,category,starts_at,place,address,lat,lng,exact,created) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                       (owner, title, text, cat, start, place, address, lat, lng, exact, int(time.time())))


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
