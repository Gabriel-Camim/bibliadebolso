"""Eventos completos: em nome de igreja ou grupo, datas que se repetem, lista de espera, lembrete e filtros."""
import unittest
from datetime import datetime, timedelta

import events
from core import get_db
import test_events


class EventsCompleteTest(unittest.TestCase):
    setUp, client, enable, form = test_events.EventsTest.setUp, test_events.EventsTest.client, test_events.EventsTest.enable, test_events.EventsTest.form

    def db(self, sql, args=()):
        with self.app.app_context():
            db = get_db()
            with db:
                return db.execute(sql, args).fetchall()

    def post(self, who, path, **data):
        return who.post(path, data={"csrf_token": "tok", **data})

    def group(self, slug="igreja-luz", owner=2):
        gid = self.db("INSERT INTO groups(kind,slug,name,about,owner_id,created) VALUES('pagina',?,?,'',?,0) RETURNING id",
                      (slug, "Igreja Luz", owner))[0]["id"]
        self.db("INSERT INTO group_members(group_id,user_id,role,created) VALUES(?,?,'dono',0)", (gid, owner))
        return gid

    def test_organized_by_church_and_team_can_edit(self):
        self.enable()
        gid = self.group()
        self.assertIn("Igreja Luz", self.ana.get("/eventos/novo").get_data(as_text=True))       # equipe vê a opção
        self.assertNotIn("Igreja Luz", self.beto.get("/eventos/novo").get_data(as_text=True))
        self.post(self.beto, "/eventos/novo", **self.form(group="igreja-luz"))                 # quem não é da equipe não usa o nome
        self.assertEqual(self.db("SELECT count(*) n FROM events")[0]["n"], 0)
        self.post(self.ana, "/eventos/novo", **self.form(group="igreja-luz"))
        eid = self.db("SELECT id, group_id FROM events")[0]
        self.assertEqual(eid["group_id"], gid)
        self.db("INSERT INTO group_members(group_id,user_id,role,created) VALUES(?,3,'mod',0)", (gid,))
        self.assertEqual(self.beto.get(f"/eventos/{eid['id']}/editar").status_code, 200)            # moderador da página edita
        self.assertIn('href="/comunidade/g/igreja-luz">Igreja Luz</a>', self.beto.get(f"/eventos/{eid['id']}").get_data(as_text=True))
        group_page = self.beto.get("/comunidade/g/igreja-luz").get_data(as_text=True)
        self.assertIn("Próximos eventos", group_page)
        self.assertIn("Estudo de Romanos", group_page)

    def test_repeating_event_creates_dates_and_edits_following(self):
        self.enable()
        self.post(self.ana, "/eventos/novo", **self.form(repeat="semanal", repeat_count="4"))
        rows = self.db("SELECT id, starts_at, series_id FROM events ORDER BY starts_at")
        self.assertEqual(len(rows), 4)
        self.assertEqual({r["series_id"] for r in rows}, {rows[0]["id"]})
        self.assertEqual(rows[1]["starts_at"] - rows[0]["starts_at"], 7 * 86400)
        self.assertEqual(self.db("SELECT count(*) n FROM event_rsvps WHERE user_id=2")[0]["n"], 4)  # organizadora confirmada em todas
        self.assertIn("Próximas datas", self.beto.get(f"/eventos/{rows[0]['id']}").get_data(as_text=True))
        self.post(self.ana, "/eventos/novo", **self.form(repeat="semanal", repeat_count="40"))
        self.assertEqual(len(self.db("SELECT id FROM events")), 4)                                 # no máximo 12 datas
        start = datetime.fromtimestamp(rows[1]["starts_at"], events.BRT)
        self.post(self.ana, f"/eventos/{rows[1]['id']}/editar", **self.form(title="Estudo de Gálatas", date=start.strftime("%Y-%m-%d"),
                                                                              time=start.strftime("%H:%M"), serie="proximas"))
        titles = [r["title"] for r in self.db("SELECT title FROM events ORDER BY starts_at")]
        self.assertEqual(titles, ["Estudo de Romanos", "Estudo de Gálatas", "Estudo de Gálatas", "Estudo de Gálatas"])
        for row in rows[2:]:                                                                       # beto vai nas duas últimas datas
            self.post(self.beto, f"/eventos/{row['id']}/presenca", status="vou")
        self.post(self.ana, f"/eventos/{rows[2]['id']}/cancelar", serie="proximas")
        self.assertEqual([r["cancelled"] for r in self.db("SELECT cancelled FROM events ORDER BY starts_at")], [0, 0, 1, 1])
        self.assertEqual(self.db("SELECT count(*) n FROM notifications WHERE user_id=3 AND kind='evento_cancelado'")[0]["n"], 1)
        monthly = events._shift(datetime(2027, 1, 31, 19, 0, tzinfo=events.BRT), "mensal", 1)
        self.assertEqual((monthly.month, monthly.day), (2, 28))

    def test_waitlist_moves_when_someone_leaves(self):
        self.enable()
        self.post(self.ana, "/eventos/novo", **self.form(capacity="1"))
        eid = self.db("SELECT id FROM events")[0]["id"]
        self.post(self.beto, f"/eventos/{eid}/presenca", status="vou")
        self.assertEqual(self.db("SELECT status FROM event_rsvps WHERE user_id=3")[0]["status"], "espera")
        self.assertIn("lista de espera", self.beto.get(f"/eventos/{eid}").get_data(as_text=True))
        self.post(self.owner, f"/eventos/{eid}/presenca", status="vou")                           # segundo na fila
        self.post(self.ana, f"/eventos/{eid}/presenca", status="nao")                             # abriu vaga
        status = {r["user_id"]: r["status"] for r in self.db("SELECT user_id, status FROM event_rsvps")}
        self.assertEqual(status, {3: "vou", 1: "espera"})
        self.assertEqual(self.db("SELECT kind, ref FROM notifications WHERE user_id=3")[0]["kind"], "evento_vaga")
        self.assertIn("abriu uma vaga", self.beto.get("/comunidade/avisos").get_data(as_text=True))
        start = datetime.fromtimestamp(self.db("SELECT starts_at FROM events")[0]["starts_at"], events.BRT)
        self.post(self.ana, f"/eventos/{eid}/editar", **self.form(capacity="5", date=start.strftime("%Y-%m-%d"), time=start.strftime("%H:%M")))
        self.assertEqual(self.db("SELECT status FROM event_rsvps WHERE user_id=1")[0]["status"], "vou")   # mais vagas: a fila anda

    def test_reminder_day_before_once(self):
        self.enable()
        soon = datetime.now(events.BRT) + timedelta(hours=20)
        self.post(self.ana, "/eventos/novo", **self.form(date=soon.strftime("%Y-%m-%d"), time=soon.strftime("%H:%M"), end_time=""))
        eid = self.db("SELECT id FROM events")[0]["id"]
        self.post(self.beto, f"/eventos/{eid}/presenca", status="vou")
        sent = []
        with self.app.test_request_context():
            out = events.flush_reminders(send=lambda *a: sent.append(a) or True)
            again = events.flush_reminders(send=lambda *a: sent.append(a) or True)
        self.assertEqual(out["lembretes"], 2)
        self.assertEqual(again["lembretes"], 0)
        self.assertTrue(any("Lembrete: Estudo de Romanos" in a[1] for a in sent))
        self.assertEqual(self.db("SELECT count(*) n FROM notifications WHERE kind='evento_lembrete'")[0]["n"], 2)

    def test_filters_text_organizer_and_mine(self):
        self.enable()
        self.group()
        self.post(self.ana, "/eventos/novo", **self.form(title="Culto de jovens", group="igreja-luz"))
        self.post(self.beto, "/eventos/novo", **self.form(title="Oração na praça"))
        names = lambda q: [p["title"] for p in self.beto.get("/eventos/dados?" + q).get_json()["online"] + self.beto.get("/eventos/dados?" + q).get_json()["pins"]]
        self.assertEqual(names("q=jovens"), ["Culto de jovens"])
        self.assertEqual(names("org=pessoa"), ["Oração na praça"])
        self.assertEqual(names("meus=1"), ["Oração na praça"])
        self.assertEqual(self.beto.get("/eventos/dados?q=jovens").get_json()["pins"][0]["by"], "Igreja Luz")


if __name__ == "__main__":
    unittest.main()
