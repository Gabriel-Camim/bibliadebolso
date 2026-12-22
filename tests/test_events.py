import unittest
from datetime import datetime, timedelta

from app import create_app
from community import _flag
from core import get_db
from events import BRT


class EventsTest(unittest.TestCase):
    def setUp(self):
        import tempfile, pathlib
        self.dir = pathlib.Path(tempfile.mkdtemp())
        self.app = create_app({"TESTING": True, "SECRET_KEY": "x" * 40, "DATABASE": self.dir / "t.sqlite3", "APP_DATA_DIR": str(self.dir),
                               "OWNER_GOOGLE_SUB": "dono"})
        with self.app.app_context():
            db = get_db()
            with db:
                for i, sub in enumerate(("dono", "ana", "beto"), start=1):
                    db.execute("INSERT INTO users(google_sub,email,name,phone_e164) VALUES(?,?,?,?)", (sub, f"{sub}@example.invalid", sub.title() + " Silva", f"+551198765432{i}"))
                    db.execute("INSERT INTO social_prefs(user_id,birthdate) VALUES(?,'1990-01-01')", (i,))
        _flag[0] = 0.0
        self.owner, self.ana, self.beto = (self.client(i) for i in (1, 2, 3))
        self.guest = self.client(None)

    def client(self, uid):
        c = self.app.test_client()
        with c.session_transaction() as s:
            s["_csrf"] = "tok"
            if uid:
                s["user_id"] = uid
        return c

    def enable(self):
        self.owner.post("/ademir/comunidade", data={"csrf_token": "tok", "action": "settings", "enabled": "on"})
        _flag[0] = 0.0

    def form(self, **kw):
        when = datetime.now(BRT) + timedelta(days=2)
        data = {"csrf_token": "tok", "title": "Estudo de Romanos", "category": "estudo", "date": when.strftime("%Y-%m-%d"), "time": "19:30",
                "end_time": "21:00", "description": "Traga sua Bíblia.", "place": "Centro, Joinville", "address": "Rua das Flores, 100",
                "lat": "-26.3044", "lng": "-48.8487", "privacy": "todos", "capacity": ""}
        data.update(kw)
        return data

    def test_closed_by_default_but_owner_can_preview(self):
        self.assertEqual(self.guest.get("/eventos").status_code, 404)
        self.assertEqual(self.ana.get("/eventos/novo").status_code, 404)
        self.assertEqual(self.owner.get("/eventos").status_code, 200)
        self.assertNotIn(">Eventos</a>", self.guest.get("/").get_data(as_text=True))
        self.enable()
        self.assertEqual(self.guest.get("/eventos").status_code, 200)
        self.assertIn(">Eventos</a>", self.guest.get("/").get_data(as_text=True))

    def test_any_user_creates_and_guest_must_login(self):
        self.enable()
        self.assertEqual(self.guest.get("/eventos/novo").status_code, 302)
        page = self.ana.get("/eventos/novo").get_data(as_text=True)
        self.assertIn("data-events-map", page)
        self.assertIn("maplibre-gl.js", page)
        bad = self.ana.post("/eventos/novo", data=self.form(lat="", lng=""))
        self.assertEqual(bad.status_code, 400)
        self.assertIn("Marque o local", bad.get_data(as_text=True))
        self.assertIn('value="Estudo de Romanos"', bad.get_data(as_text=True))
        ok = self.ana.post("/eventos/novo", data=self.form())
        self.assertEqual(ok.status_code, 303)
        event = self.guest.get(ok.headers["Location"]).get_data(as_text=True)
        self.assertIn("Estudo de Romanos", event)
        self.assertIn("Rua das Flores, 100", event)
        pins = self.guest.get("/eventos/dados").json["pins"]
        self.assertEqual((pins[0]["lat"], pins[0]["lng"]), (-26.3044, -48.8487))

    def test_private_location_only_for_confirmed(self):
        self.enable()
        location = self.ana.post("/eventos/novo", data=self.form(privacy="confirmados", address="Casa da Ana, apto 3")).headers["Location"]
        event_id = int(location.rsplit("/", 1)[1])
        page = self.beto.get(location).get_data(as_text=True)
        self.assertNotIn("Casa da Ana", page)
        self.assertIn("Centro, Joinville", page)
        pin = self.beto.get("/eventos/dados").json["pins"][0]
        self.assertEqual((pin["lat"], pin["lng"]), (-26.3, -48.85))
        self.assertEqual(self.guest.get("/eventos/dados").json["pins"][0]["lat"], -26.3)
        self.beto.post(f"/eventos/{event_id}/presenca", data={"csrf_token": "tok", "status": "vou"})
        self.assertIn("Casa da Ana", self.beto.get(location).get_data(as_text=True))
        self.assertEqual(self.beto.get("/eventos/dados").json["pins"][0]["lat"], -26.3044)
        self.assertIn("Casa da Ana", self.ana.get(location).get_data(as_text=True))

    def test_private_location_does_not_leak_through_map_box(self):
        """Encolher o recorte do mapa em volta do ponto exato não pode revelar onde fica um evento de local reservado."""
        self.enable()
        self.ana.post("/eventos/novo", data=self.form(privacy="confirmados", address="Casa da Ana, apto 3", title="Célula na casa"))
        self.ana.post("/eventos/novo", data=self.form(title="Culto aberto", lat="-26.3044", lng="-48.8487"))
        titles = lambda q: sorted(p["title"] for p in self.beto.get("/eventos/dados?" + q).json["pins"])
        # recorte minúsculo em volta da porta (-26.3044, -48.8487): só o evento de local aberto aparece
        self.assertEqual(titles("w=-48.8488&s=-26.3045&e=-48.8486&n=-26.3043"), ["Culto aberto"])
        # recorte que pega a região arredondada (-26.3, -48.85) mas não a porta: o evento reservado aparece pelo pino público
        self.assertEqual(titles("w=-48.851&s=-26.301&e=-48.849&n=-26.299"), ["Célula na casa"])
        # recorte grande: os dois
        self.assertEqual(titles("w=-50&s=-27&e=-48&n=-26"), ["Culto aberto", "Célula na casa"])
        self.assertEqual(len(self.guest.get("/eventos/dados?w=-48.8488&s=-26.3045&e=-48.8486&n=-26.3043").json["pins"]), 1)
        # quem pode ver o local (a organizadora) continua achando o evento num recorte em volta do ponto exato
        mine = sorted(p["title"] for p in self.ana.get("/eventos/dados?w=-48.8488&s=-26.3045&e=-48.8486&n=-26.3043").json["pins"])
        self.assertEqual(mine, ["Culto aberto", "Célula na casa"])

    def test_private_location_on_rounding_tie_follows_public_pin(self):
        """Num empate de arredondamento (-26.125), o recorte segue só o pino público: mover a borda sul por cima do
        ponto exato, sem passar do pino, não pode fazer o evento sumir (isso revelaria o ponto exato)."""
        self.enable()
        self.ana.post("/eventos/novo", data=self.form(privacy="confirmados", address="Casa da Ana", title="Célula",
                                                       lat="-26.125", lng="-48.85"))
        titles = lambda south: [p["title"] for p in self.beto.get(f"/eventos/dados?w=-48.9&s={south}&e=-48.8&n=-26.0").json["pins"]]
        self.assertEqual(titles("-26.126"), ["Célula"])
        self.assertEqual(titles("-26.124"), ["Célula"])

    def test_map_padding_keeps_wrapped_viewport(self):
        """Recorte que dá a volta pela linha de 180° e deixa de fora só uma faixa estreita: a folga não pode
        transformá-lo num recorte minúsculo."""
        from events import _padded
        self.assertEqual(_padded((-27, -26, 0.005, 0), 0.006)[2:], (-180.0, 180.0))
        south, north, west, east = _padded((-27, -26, 179.9, -179.9), 0.006)
        self.assertAlmostEqual(west, 179.894)
        self.assertAlmostEqual(east, -179.894)
        self.assertEqual(_padded((-27, -26, -179.999, 179.999), 0.006)[2:], (-180.0, 180.0))
        self.enable()
        self.ana.post("/eventos/novo", data=self.form(privacy="confirmados", address="Casa da Ana", title="Célula"))
        pins = self.beto.get("/eventos/dados?w=0.005&s=-27&e=0&n=-26").json["pins"]
        self.assertEqual([p["title"] for p in pins], ["Célula"])

    def test_rsvp_capacity_cancel_and_report(self):
        self.enable()
        location = self.ana.post("/eventos/novo", data=self.form(capacity="1")).headers["Location"]
        event_id = int(location.rsplit("/", 1)[1])
        # a organizadora já ocupa a única vaga
        self.beto.post(f"/eventos/{event_id}/presenca", data={"csrf_token": "tok", "status": "vou"})
        with self.app.app_context():
            row = get_db().execute("SELECT status FROM event_rsvps WHERE event_id=? AND user_id=3", (event_id,)).fetchone()
        self.assertEqual(row["status"], "espera")                  # lotado: entra na lista de espera
        self.beto.post(f"/eventos/{event_id}/presenca", data={"csrf_token": "tok", "status": "talvez"})
        # denúncia vira item na fila do admin e o dono oculta
        self.beto.post(f"/eventos/{event_id}/denunciar", data={"csrf_token": "tok", "reason": "spam"})
        self.assertIn("Estudo de Romanos", self.owner.get("/ademir/comunidade").get_data(as_text=True))
        self.owner.post("/ademir/comunidade", data={"csrf_token": "tok", "action": "hide_event", "event": str(event_id)})
        self.assertEqual(self.guest.get(location).status_code, 404)
        self.assertEqual(self.guest.get("/eventos/dados").json["pins"], [])
        self.assertEqual(self.ana.get(location).status_code, 200)       # a organizadora ainda vê
        # só o organizador cancela
        self.owner.post("/ademir/comunidade", data={"csrf_token": "tok", "action": "show_event", "event": str(event_id)})
        self.assertEqual(self.beto.post(f"/eventos/{event_id}/cancelar", data={"csrf_token": "tok"}).status_code, 403)
        self.ana.post(f"/eventos/{event_id}/cancelar", data={"csrf_token": "tok"})
        self.assertEqual(self.guest.get("/eventos/dados").json["pins"], [])

    def test_limit_per_day_and_past_dates(self):
        self.enable()
        past = (datetime.now(BRT) - timedelta(days=2)).strftime("%Y-%m-%d")
        self.assertIn("já passou", self.ana.post("/eventos/novo", data=self.form(date=past)).get_data(as_text=True))
        for _ in range(5):
            self.assertEqual(self.ana.post("/eventos/novo", data=self.form()).status_code, 303)
        self.assertIn("5 eventos hoje", self.ana.post("/eventos/novo", data=self.form()).get_data(as_text=True))

    def test_online_event_and_live_only_by_organizer(self):
        self.enable()
        ok = self.ana.post("/eventos/novo", data=self.form(mode="online", lat="", lng="", place="", live_url="https://youtu.be/dQw4w9WgXcQ"))
        self.assertEqual(ok.status_code, 303)
        location = ok.headers["Location"]
        event_id = int(location.rsplit("/", 1)[1])
        data = self.guest.get("/eventos/dados").json
        self.assertEqual(data["pins"], [])                         # online não tem pino
        self.assertEqual(data["online"][0]["title"], "Estudo de Romanos")
        page = self.guest.get(location).get_data(as_text=True)
        self.assertIn("Evento online", page)
        self.assertNotIn("youtube-nocookie", page)                 # ainda não está ao vivo
        # só o organizador liga; nem outro usuário nem o dono do site
        for c in (self.beto, self.owner):
            self.assertEqual(c.post(f"/eventos/{event_id}/transmissao", data={"csrf_token": "tok", "acao": "iniciar"}).status_code, 403)
        self.assertEqual(self.guest.post(f"/eventos/{event_id}/transmissao", data={"csrf_token": "tok", "acao": "iniciar"}).status_code, 302)
        self.ana.post(f"/eventos/{event_id}/transmissao", data={"csrf_token": "tok", "acao": "iniciar"})
        live = self.guest.get(location).get_data(as_text=True)
        self.assertIn("AO VIVO", live)
        self.assertIn("youtube-nocookie.com/embed/dQw4w9WgXcQ", live)
        self.assertNotIn('name="acao" value="encerrar"', live)     # visitante não vê os controles
        self.assertIn('value="encerrar"', self.ana.get(location).get_data(as_text=True))
        bad = self.ana.post(f"/eventos/{event_id}/transmissao", data={"csrf_token": "tok", "acao": "salvar", "link": "https://exemplo.com/x"}, follow_redirects=True)
        self.assertIn("YouTube", bad.get_data(as_text=True))
        self.ana.post(f"/eventos/{event_id}/transmissao", data={"csrf_token": "tok", "acao": "encerrar"})
        self.assertNotIn("AO VIVO", self.guest.get(location).get_data(as_text=True).split("ev-detail-grid")[0])
        self.assertEqual(len(self.guest.get("/eventos/dados?modo=presencial").json["online"]), 0)

    def test_private_event_live_needs_confirmation(self):
        self.enable()
        location = self.ana.post("/eventos/novo", data=self.form(privacy="confirmados", live_url="https://youtu.be/dQw4w9WgXcQ")).headers["Location"]
        event_id = int(location.rsplit("/", 1)[1])
        self.ana.post(f"/eventos/{event_id}/transmissao", data={"csrf_token": "tok", "acao": "iniciar"})
        self.assertNotIn("youtube-nocookie", self.beto.get(location).get_data(as_text=True))
        self.beto.post(f"/eventos/{event_id}/presenca", data={"csrf_token": "tok", "status": "vou"})
        self.assertIn("youtube-nocookie", self.beto.get(location).get_data(as_text=True))

    def test_filters_and_bbox(self):
        self.enable()
        self.ana.post("/eventos/novo", data=self.form())
        self.ana.post("/eventos/novo", data=self.form(title="Culto de jovens", category="jovens", lat="-23.55", lng="-46.63"))
        self.assertEqual(len(self.guest.get("/eventos/dados").json["pins"]), 2)
        self.assertEqual(len(self.guest.get("/eventos/dados?cat=jovens").json["pins"]), 1)
        self.assertEqual(len(self.guest.get("/eventos/dados?w=-50&s=-27&e=-48&n=-26").json["pins"]), 1)
        self.assertEqual(len(self.guest.get("/eventos/dados?quando=hoje").json["pins"]), 0)


if __name__ == "__main__":
    unittest.main()


class AgendaAndInvitesTest(EventsTest):
    def befriend(self, a, b):
        with self.app.app_context():
            db = get_db()
            with db:
                db.execute("INSERT INTO friendships(a,b,requested_by,status,created,accepted) VALUES(?,?,?,'amigos',1,1)", (min(a, b), max(a, b), a))

    def make(self, client=None, **kw):
        (client or self.ana).post("/eventos/novo", data=self.form(**kw))
        with self.app.app_context():
            return get_db().execute("SELECT max(id) FROM events").fetchone()[0]

    def test_agenda_lists_confirmed_interested_and_organized(self):
        self.enable()
        self.assertEqual(self.guest.get("/eventos/agenda").status_code, 302)
        culto = self.make(self.ana, title="Culto de celebração")
        estudo = self.make(self.ana, title="Estudo de Romanos")
        self.make(self.ana, title="Evento que o Beto ignora")
        self.beto.post(f"/eventos/{culto}/presenca", data={"csrf_token": "tok", "status": "vou"})
        self.beto.post(f"/eventos/{estudo}/presenca", data={"csrf_token": "tok", "status": "talvez"})
        when = datetime.now(BRT) + timedelta(days=2)
        month = when.strftime("%Y-%m")
        page = self.beto.get(f"/eventos/agenda?mes={month}").get_data(as_text=True)
        self.assertIn("Culto de celebração", page)
        self.assertIn("Estudo de Romanos", page)
        self.assertNotIn("Evento que o Beto ignora", page)
        self.assertIn('class="ag-tag ag-vou">Vou', page)
        self.assertIn('class="ag-tag ag-talvez">Tenho interesse', page)
        self.assertIn(f'href="#dia-{when.day}"', page)                      # o dia aparece marcado no calendário
        self.assertIn("Seu próximo evento", page)
        only = self.beto.get(f"/eventos/agenda?mes={month}&filtro=talvez").get_data(as_text=True)
        self.assertIn('<li class="ag-item', only)
        self.assertNotIn("Culto de celebração", only.split('class="ag-days"')[1])
        mine = self.ana.get(f"/eventos/agenda?mes={month}").get_data(as_text=True)      # quem organiza vê os seus
        self.assertEqual(mine.count('<li class="ag-item'), 3)
        empty = self.beto.get("/eventos/agenda?mes=2021-01").get_data(as_text=True)
        self.assertIn("Nada marcado em janeiro", empty)
        self.assertEqual(self.beto.get("/eventos/agenda?mes=1999-01").status_code, 404)
        self.assertIn("Minha agenda", self.beto.get("/eventos").get_data(as_text=True))

    def test_friends_are_invited_once_and_see_the_invitation(self):
        self.enable()
        self.befriend(2, 3)
        event = self.make(self.ana)
        page = self.ana.get(f"/eventos/{event}").get_data(as_text=True)
        self.assertIn("Convidar amigos da comunidade", page)
        self.assertIn('name="amigo" value="3"', page)
        for _ in range(2):                                                    # repetir não manda outro aviso
            self.ana.post(f"/eventos/{event}/convidar", data={"csrf_token": "tok", "amigo": ["3", "1", "abc"]})   # 1 não é amigo
        with self.app.app_context():
            db = get_db()
            self.assertEqual([tuple(r) for r in db.execute("SELECT from_id, to_id FROM event_invites")], [(2, 3)])
            self.assertEqual([tuple(r) for r in db.execute("SELECT user_id, kind, actor_id, ref FROM notifications WHERE kind='evento_convite'")],
                             [(3, "evento_convite", 2, event)])
        self.assertIn("convidou você para este evento", self.beto.get(f"/eventos/{event}").get_data(as_text=True))
        agenda = self.beto.get("/eventos/agenda").get_data(as_text=True)
        self.assertIn("Convite para você", agenda)
        self.assertIn("Ana convidou você", agenda)
        notes = self.beto.get("/comunidade/avisos").get_data(as_text=True)
        self.assertIn("convidou você para o evento", notes)
        self.assertIn("responder ao convite", notes)
        self.beto.post(f"/eventos/{event}/presenca", data={"csrf_token": "tok", "status": "vou"})
        self.assertNotIn("Convite para você", self.beto.get("/eventos/agenda").get_data(as_text=True))    # respondido
        self.assertIn('value="3" disabled', self.ana.get(f"/eventos/{event}").get_data(as_text=True))

    def test_no_invites_for_a_cancelled_event_or_from_a_blocked_friend(self):
        self.enable()
        self.befriend(2, 3)
        event = self.make(self.ana)
        with self.app.app_context():
            db = get_db()
            with db:
                db.execute("INSERT INTO user_blocks(blocker_id,blocked_id,created) VALUES(3,2,1)")
        self.ana.post(f"/eventos/{event}/convidar", data={"csrf_token": "tok", "amigo": "3"})
        with self.app.app_context():
            self.assertEqual(get_db().execute("SELECT count(*) FROM event_invites").fetchone()[0], 0)
            with get_db() as db:
                db.execute("DELETE FROM user_blocks")
        self.ana.post(f"/eventos/{event}/cancelar", data={"csrf_token": "tok"})
        self.ana.post(f"/eventos/{event}/convidar", data={"csrf_token": "tok", "amigo": "3"})
        with self.app.app_context():
            self.assertEqual(get_db().execute("SELECT count(*) FROM event_invites").fetchone()[0], 0)

    def test_blocking_the_inviter_removes_the_invitation(self):
        self.enable()
        self.befriend(2, 3)
        event = self.make(self.ana)
        self.ana.post(f"/eventos/{event}/convidar", data={"csrf_token": "tok", "amigo": "3"})
        with self.app.app_context():
            db = get_db()
            with db:                                          # bloqueio gravado por fora (dado antigo): as telas já escondem
                db.execute("INSERT INTO user_blocks(blocker_id,blocked_id,created) VALUES(3,2,1)")
        self.assertNotIn("Convite para você", self.beto.get("/eventos/agenda").get_data(as_text=True))
        self.assertNotIn("convidou você para este evento", self.beto.get(f"/eventos/{event}").get_data(as_text=True))
        with self.app.app_context():
            db = get_db()
            with db:
                db.execute("DELETE FROM user_blocks")
                db.execute("INSERT INTO user_profiles(user_id, handle) VALUES(2,'ana') ON CONFLICT(user_id) DO UPDATE SET handle='ana'")
            route = next(r.rule for r in self.app.url_map.iter_rules() if r.endpoint == "friends.block")
        self.beto.post(route.replace("<handle>", "ana"), data={"csrf_token": "tok"})
        with self.app.app_context():
            self.assertEqual(get_db().execute("SELECT count(*) FROM user_blocks").fetchone()[0], 1)
            self.assertEqual(get_db().execute("SELECT count(*) FROM event_invites").fetchone()[0], 0)

    def test_calendar_file_hides_the_private_address(self):
        self.enable()
        event = self.make(self.ana, privacy="confirmados")
        body = self.guest.get(f"/eventos/{event}.ics")
        self.assertEqual(body.mimetype, "text/calendar")
        text = body.get_data(as_text=True)
        self.assertIn("SUMMARY:Estudo de Romanos", text)
        self.assertIn("LOCATION:Centro\\, Joinville", text)
        self.assertNotIn("Rua das Flores", text)
        self.beto.post(f"/eventos/{event}/presenca", data={"csrf_token": "tok", "status": "vou"})
        self.assertIn("Rua das Flores", self.beto.get(f"/eventos/{event}.ics").get_data(as_text=True))


class StagingTest(unittest.TestCase):
    def test_inert_without_flag_and_seeds_with_it(self):
        import os, tempfile, pathlib
        d = pathlib.Path(tempfile.mkdtemp())
        base = {"TESTING": True, "SECRET_KEY": "x" * 40, "DATABASE": d / "t.sqlite3", "APP_DATA_DIR": str(d)}
        os.environ.pop("STAGING", None)
        c = create_app(base).test_client()
        self.assertEqual(c.get("/homologacao").status_code, 404)
        self.assertNotIn("staging-bar", c.get("/").get_data(as_text=True))
        os.environ["STAGING"] = "1"
        try:
            d2 = pathlib.Path(tempfile.mkdtemp())
            app = create_app({**base, "DATABASE": d2 / "t.sqlite3", "APP_DATA_DIR": str(d2), "OWNER_GOOGLE_SUB": "staging-dono"})
            c = app.test_client()
            page = c.get("/homologacao")
            self.assertEqual(page.status_code, 200)
            self.assertEqual(page.headers["X-Robots-Tag"], "noindex, nofollow, noarchive")
            with c.session_transaction() as s:
                s["_csrf"] = "tok"
            self.assertEqual(c.post("/homologacao/entrar", data={"csrf_token": "tok", "quem": "dono"}).status_code, 303)
            self.assertIn("Culto de domingo", c.get("/eventos").get_data(as_text=True))
            self.assertEqual(c.get("/ademir/comunidade").status_code, 200)       # o dono de homologação é o dono do site
        finally:
            os.environ.pop("STAGING", None)


class EventStepsTest(EventsTest):
    def test_validate_reports_every_field_without_saving(self):
        self.enable()
        past = (datetime.now(BRT) - timedelta(days=3)).strftime("%Y-%m-%d")
        r = self.ana.post("/eventos/validar", data=self.form(title="Oi", date=past, lat="", lng="", place="", capacity="abc",
                                                              live_url="https://exemplo.com/x"))
        self.assertEqual(set(r.json["errors"]), {"title", "date", "lat", "place", "capacity", "live_url"})
        self.assertEqual(self.ana.post("/eventos/validar", data=self.form()).json["errors"], {})
        with self.app.app_context():
            self.assertEqual(get_db().execute("SELECT count(*) FROM events").fetchone()[0], 0)

    def test_wizard_form_and_kept_values_on_edit_errors(self):
        self.enable()
        page = self.ana.get("/eventos/novo").get_data(as_text=True)
        self.assertIn("data-wizard", page)
        self.assertIn('data-step="Onde"', page)
        loc = self.ana.post("/eventos/novo", data=self.form()).headers["Location"]
        bad = self.ana.post(loc + "/editar", data=self.form(title="Novo título", capacity="muitas"))
        self.assertEqual(bad.status_code, 400)
        self.assertIn('value="Novo título"', bad.get_data(as_text=True))
        self.assertIn("limite de vagas", bad.get_data(as_text=True))


class EventCalendarTest(EventsTest):
    def test_month_calendar_with_filters(self):
        self.enable()
        when = datetime.now(BRT) + timedelta(days=2)
        self.ana.post("/eventos/novo", data=self.form())
        self.ana.post("/eventos/novo", data=self.form(title="Culto jovem em São Paulo", category="jovens", place="Sé, São Paulo",
                                                       address="", lat="-23.55", lng="-46.63"))
        with self.app.app_context():         # o culto de São Paulo é organizado por uma igreja Batista
            db = get_db()
            with db:
                gid = db.execute("INSERT INTO groups(kind,slug,name,about,owner_id,created,privacy,invite_code) VALUES('pagina','ib-sp','Igreja Batista da Sé','',2,0,'publica','x')").lastrowid
                db.execute("""INSERT INTO church_profiles(group_id,name_key,denomination,city,city_key,uf,created)
                              VALUES(?,'batista se','Batista','São Paulo','sao paulo','SP',0)""", (gid,))
                db.execute("UPDATE events SET group_id=? WHERE title LIKE 'Culto jovem%'", (gid,))
        mes = when.strftime("%Y-%m")
        page = self.guest.get(f"/eventos?ver=calendario&mes={mes}").get_data(as_text=True)
        self.assertIn("ev-cal-grid", page)
        self.assertIn("Estudo de Romanos", page)
        self.assertIn("Culto jovem em São Paulo", page)
        self.assertNotIn("maplibre-gl.js", page)
        only_sp = self.guest.get(f"/eventos?ver=calendario&mes={mes}&local=sao+paulo").get_data(as_text=True)
        self.assertIn("Culto jovem em São Paulo", only_sp)
        self.assertNotIn("Estudo de Romanos", only_sp)
        batista = self.guest.get(f"/eventos?ver=calendario&mes={mes}&igreja=Batista").get_data(as_text=True)
        self.assertIn("Culto jovem em São Paulo", batista)
        self.assertNotIn("Estudo de Romanos", batista)
        self.assertIn("(Batista)", batista)
        catolica = self.guest.get(f"/eventos?ver=calendario&mes={mes}&igreja=Católica").get_data(as_text=True)
        self.assertNotIn("Culto jovem", catolica)
        self.assertIn("Culto jovem em São Paulo", self.guest.get(f"/eventos?ver=calendario&mes={mes}&local=sp").get_data(as_text=True))
        jovens = self.guest.get(f"/eventos?ver=calendario&mes={mes}&cat=jovens").get_data(as_text=True)
        self.assertNotIn("Estudo de Romanos", jovens)
        day = self.guest.get(f"/eventos?ver=calendario&mes={mes}&dia={when.strftime('%Y-%m-%d')}").get_data(as_text=True)
        self.assertIn('aria-current="date"', day)
        self.assertEqual(self.guest.get("/eventos?ver=calendario&mes=lixo").status_code, 200)
        # o mapa também respeita o filtro de igreja e de local
        self.assertEqual([p["title"] for p in self.guest.get("/eventos/dados?igreja=Batista").json["pins"]], ["Culto jovem em São Paulo"])
        self.assertEqual([p["title"] for p in self.guest.get("/eventos/dados?local=joinville").json["pins"]], ["Estudo de Romanos"])

    def test_private_address_does_not_match_place_filter(self):
        self.enable()
        when = datetime.now(BRT) + timedelta(days=2)
        self.ana.post("/eventos/novo", data=self.form(privacy="confirmados", address="Rua Secreta 9"))
        page = self.guest.get(f"/eventos?ver=calendario&mes={when.strftime('%Y-%m')}&local=secreta").get_data(as_text=True)
        self.assertNotIn("Estudo de Romanos", page)

    def test_create_from_calendar_day_prefills_date(self):
        self.enable()
        day = (datetime.now(BRT) + timedelta(days=5)).strftime("%Y-%m-%d")
        self.assertIn(f'value="{day}"', self.ana.get(f"/eventos/novo?data={day}").get_data(as_text=True))


class CalendarNavigationTest(EventsTest):
    """‹ › e Hoje não podem jogar a pessoa para o topo: sem JavaScript caem no calendário (#calendario); com JavaScript,
    events.js troca só os blocos data-swap. O servidor garante a âncora, os blocos e o anúncio para leitor de tela."""

    def test_month_links_land_on_the_calendar(self):
        self.enable()
        page = self.guest.get("/eventos?ver=calendario&mes=2027-03").get_data(as_text=True)
        self.assertIn('id="calendario" data-swap="cal"', page)
        self.assertIn('data-swap-announce="março de 2027: 0 eventos.', page)
        self.assertIn('aria-live="polite" data-swap-live', page)
        self.assertIn('href="/eventos?ver=calendario&amp;mes=2027-04#calendario"', page)
        self.assertIn('href="/eventos?ver=calendario&amp;mes=2027-02#calendario"', page)
        self.assertIn('href="/eventos?ver=calendario#calendario" data-swap-link data-swap-key="today"', page)
        self.assertIn("data-swap-form", page)
        self.assertIn("events.js", page)
        # os filtros continuam nos links do mês
        filtered = self.guest.get("/eventos?ver=calendario&mes=2027-03&cat=jovens").get_data(as_text=True)
        self.assertIn("mes=2027-04", filtered)
        self.assertRegex(filtered, r'href="/eventos\?[^"]*cat=jovens[^"]*mes=2027-04[^"]*#calendario"')

    def test_agenda_month_links_land_on_the_calendar(self):
        self.enable()
        page = self.beto.get("/eventos/agenda?mes=2027-03").get_data(as_text=True)
        self.assertIn('href="/eventos/agenda?mes=2027-04#calendario"', page)
        self.assertIn('href="/eventos/agenda?mes=2027-02#calendario"', page)
        self.assertIn('id="calendario"', page)
        self.assertIn('data-swap="ag"', page)
        self.assertIn("events.js", page)

    def test_empty_month_points_to_the_next_event(self):
        self.enable()
        when = datetime.now(BRT) + timedelta(days=40)           # sempre em outro mês: o mês atual fica vazio
        self.ana.post("/eventos/novo", data=self.form(category="jovens", date=when.strftime("%Y-%m-%d")))
        page = self.guest.get("/eventos?ver=calendario").get_data(as_text=True)
        self.assertIn("Nenhum evento", page)
        self.assertIn(f"mes={when.strftime('%Y-%m')}&amp;dia={when.strftime('%Y-%m-%d')}#agenda", page)
        self.assertIn(f"Próximo: {when.day} de", page)
        # com um filtro que não acha nada, não há "Próximo", e o vazio oferece limpar os filtros
        none = self.guest.get("/eventos?ver=calendario&cat=musica").get_data(as_text=True)
        self.assertIn("Nenhum evento com esses filtros", none)
        self.assertNotIn("Próximo:", none)
        self.assertIn("Limpar filtros", none)

    def test_filters_live_in_one_panel_with_labels(self):
        self.enable()
        page = self.beto.get("/eventos?ver=calendario&cat=jovens&modo=online").get_data(as_text=True)
        self.assertIn('<details class="ev-filters"', page)
        self.assertIn('data-ev-fcount data-swap="fcount">2<', page)    # contador no botão Filtros
        for label in ("Tipo de evento<select", "Igreja<select", "Quem organiza<select", "Formato<select", "Nome do evento ou igreja<input"):
            self.assertIn(label, page)
        self.assertIn('name="meus"', page)
        mapa = self.beto.get("/eventos").get_data(as_text=True)
        self.assertIn('name="quando"', mapa)                         # "Quando" só no mapa
        self.assertIn("data-ev-near", mapa)
        self.assertIn("Minha agenda", mapa)
        self.assertIn("Criar evento", mapa)
