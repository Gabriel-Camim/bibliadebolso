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

    def test_rsvp_capacity_cancel_and_report(self):
        self.enable()
        location = self.ana.post("/eventos/novo", data=self.form(capacity="1")).headers["Location"]
        event_id = int(location.rsplit("/", 1)[1])
        # a organizadora já ocupa a única vaga
        self.beto.post(f"/eventos/{event_id}/presenca", data={"csrf_token": "tok", "status": "vou"})
        with self.app.app_context():
            n = get_db().execute("SELECT count(*) AS n FROM event_rsvps WHERE event_id=? AND user_id=3", (event_id,)).fetchone()["n"]
        self.assertEqual(n, 0)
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

    def test_church_type_saved_and_shown_in_form(self):
        self.enable()
        page = self.ana.get("/eventos/novo").get_data(as_text=True)
        self.assertIn('data-wizard', page)
        self.assertIn('name="church"', page)
        loc = self.ana.post("/eventos/novo", data=self.form(church="catolica")).headers["Location"]
        with self.app.app_context():
            self.assertEqual(get_db().execute("SELECT church FROM events").fetchone()[0], "catolica")
        self.assertIn('value="catolica" selected', self.ana.get(loc + "/editar").get_data(as_text=True))


class EventCalendarTest(EventsTest):
    def test_month_calendar_with_filters(self):
        self.enable()
        when = datetime.now(BRT) + timedelta(days=2)
        self.ana.post("/eventos/novo", data=self.form(church="catolica"))
        self.ana.post("/eventos/novo", data=self.form(title="Culto jovem em São Paulo", category="jovens", place="Sé, São Paulo",
                                                       address="", lat="-23.55", lng="-46.63", church="pentecostal"))
        mes = when.strftime("%Y-%m")
        page = self.guest.get(f"/eventos?ver=calendario&mes={mes}").get_data(as_text=True)
        self.assertIn("ev-cal-grid", page)
        self.assertIn("Estudo de Romanos", page)
        self.assertIn("Culto jovem em São Paulo", page)
        self.assertNotIn("maplibre-gl.js", page)
        only_sp = self.guest.get(f"/eventos?ver=calendario&mes={mes}&local=sao+paulo").get_data(as_text=True)
        self.assertIn("Culto jovem em São Paulo", only_sp)
        self.assertNotIn("Estudo de Romanos", only_sp)
        catolica = self.guest.get(f"/eventos?ver=calendario&mes={mes}&igreja=catolica").get_data(as_text=True)
        self.assertIn("Estudo de Romanos", catolica)
        self.assertNotIn("Culto jovem", catolica)
        jovens = self.guest.get(f"/eventos?ver=calendario&mes={mes}&cat=jovens").get_data(as_text=True)
        self.assertNotIn("Estudo de Romanos", jovens)
        day = self.guest.get(f"/eventos?ver=calendario&mes={mes}&dia={when.strftime('%Y-%m-%d')}").get_data(as_text=True)
        self.assertIn('aria-current="date"', day)
        self.assertEqual(self.guest.get("/eventos?ver=calendario&mes=lixo").status_code, 200)
        # o mapa também respeita o filtro de igreja e de local
        self.assertEqual([p["title"] for p in self.guest.get("/eventos/dados?igreja=pentecostal").json["pins"]], ["Culto jovem em São Paulo"])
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
