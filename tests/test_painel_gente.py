"""Painel do dono: separa gente, robôs e as visitas do próprio dono (telemetry.record_human, metrics.crowd)."""
import re
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import metrics
import notify
from app import create_app
from core import get_db

CHROME = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/143.0.0.0 Safari/537.36"
PHONE = "+5511987654321"


class PeopleOnly(TestCase):
    def setUp(self):
        folder = self.enterContext(TemporaryDirectory())
        self.app = create_app(dict(TESTING=True, SECRET_KEY="somente-teste", DATABASE=Path(folder) / "t.db",
                                   APP_DATA_DIR=folder, OWNER_GOOGLE_SUB="dono"))
        with self.app.app_context():
            db = get_db()
            with db:
                for sub, phone in (("dono", PHONE), ("teste", PHONE), ("maria", "+5521912345678")):
                    db.execute("INSERT INTO users(google_sub,email,name,phone_e164) VALUES(?,?,?,?)",
                               (sub, f"{sub}@example.invalid", sub, phone))

    def open(self, path="/humor", ip="198.51.100.1", client=None, agent=CHROME, **headers):
        client = client or self.app.test_client()
        page = client.get(path, headers={"User-Agent": agent, "CF-Connecting-IP": ip, **headers})
        self.assertEqual(page.status_code, 200)
        return client, re.search(r'name="csrf-token" content="([^"]+)"', page.get_data(as_text=True)).group(1)

    def signal(self, client, token, ip="198.51.100.1", agent=CHROME, **headers):
        return client.post("/visita", headers={"User-Agent": agent, "CF-Connecting-IP": ip, "X-CSRF-Token": token, **headers})

    def rows(self, kind="human"):
        with self.app.app_context():
            return get_db().execute("SELECT visitor,user_id,path,detail FROM site_events WHERE kind=?", (kind,)).fetchall()

    def add(self, day, visitor, path="/", kind="view", source="direto", medium="", user=None):
        with self.app.app_context():
            db = get_db()
            with db:
                db.execute("""INSERT INTO site_events(ts,day,hour,visitor,user_id,kind,path,source,medium,device)
                              VALUES(1,?,10,?,?,?,?,?,?,'mobile')""", (day.isoformat(), visitor, user, kind, path, source, medium))

    def owner(self):
        client = self.app.test_client()
        with client.session_transaction() as saved:
            saved["user_id"] = 1
        return client

    def test_the_page_signal_is_stored_once_and_carries_nothing_else(self):
        client, token = self.open()
        self.assertEqual(self.signal(client, token).status_code, 204)
        again = self.signal(client, token)
        self.assertNotIn("Set-Cookie", again.headers)          # nunca disputa o cookie com o carrinho ou o login
        found = self.rows()
        self.assertEqual(len(found), 1)
        self.assertEqual(tuple(found[0])[1:], (None, "", ""))
        self.assertEqual(found[0][0], self.rows("view")[0][0])       # o mesmo identificador da visita

    def test_signal_needs_the_page_token_and_respects_bots_and_do_not_track(self):
        self.assertEqual(self.app.test_client(use_cookies=False).post("/visita", headers={"User-Agent": CHROME}).status_code, 400)
        client, token = self.open(ip="198.51.100.2")
        self.assertEqual(self.signal(client, "errado", ip="198.51.100.2").status_code, 400)
        self.signal(client, token, ip="198.51.100.2", agent="FooBot/1.0")
        self.signal(client, token, ip="198.51.100.3", DNT="1")
        self.assertEqual(self.rows(), [])

    def test_robots_the_owner_and_test_accounts_stay_out(self):
        for number in range(30):                                  # robô: um IP por abertura, sem cookie e sem script
            self.open("/humor", ip=f"203.0.113.{number + 1}", client=self.app.test_client(use_cookies=False))
        client, token = self.open(ip="198.51.100.9")
        self.signal(client, token, ip="198.51.100.9")
        for user, ip in ((1, "198.51.100.20"), (2, "198.51.100.21"), (3, "198.51.100.22")):
            mine, _ = self.open("/humor", ip=ip)                  # antes de entrar na conta, no mesmo aparelho
            with mine.session_transaction() as saved:
                saved["user_id"] = user
            self.open("/humor", ip=ip, client=mine)
        with self.app.app_context():
            db = get_db()
            crowd = metrics.crowd(db, 7)
            self.assertEqual((crowd["n_people"], crowd["n_house"], crowd["n_other"]), (2, 2, 30))
            people = metrics.audience(db, 7, crowd)
            self.assertEqual((people["total_visitors"], people["total_views"]), (2, 3))
            self.assertEqual((people["mau"], people["users_total"], people["total_signups"]), (1, 1, 1))
            self.assertEqual(metrics.funnel(db, 7, crowd)[0]["value"], 2)
            self.assertEqual(sum(r["visitors"] for r in metrics.breakdown(db, "device", 7, who=crowd)), 2)
            everything = metrics.audience(db, 7)
            self.assertEqual((everything["total_visitors"], everything["mau"], everything["users_total"]), (34, 3, 3))

    def test_card_buttons_also_prove_a_person(self):
        self.add(metrics.today(), "a", "/cartao/19023001")
        self.add(metrics.today(), "b", "/cartao/19023001")
        self.add(metrics.today(), "a", "/cartao/19023001", kind="card_download")
        with self.app.app_context():
            crowd = metrics.crowd(get_db(), 7)
            steps = metrics.card_funnel(get_db(), 7, crowd)["steps"]
        self.assertEqual((steps[0]["value"], steps[5]["value"]), (1, 1))
        self.assertIsNone(crowd["since"])

    def test_no_people_yet_counts_zero_and_the_page_says_so(self):
        self.add(metrics.today(), "robo", "/entrar")
        html = self.owner().get("/ademir/metricas?dias=7").get_data(as_text=True)
        self.assertIn("ainda não recebeu nenhum sinal", html)
        self.assertNotIn("<td>/entrar</td>", html)
        everything = self.owner().get("/ademir/metricas?dias=7&ver=tudo").get_data(as_text=True)
        self.assertIn("<td>/entrar</td>", everything)
        self.assertIn('href="?dias=30&amp;ver=tudo"', everything.replace("&ver", "&amp;ver"))

    def test_page_shows_the_networks_people_came_from(self):
        self.add(metrics.today(), "p", source="instagram", medium="bio")
        self.add(metrics.today(), "p", kind="human", source="instagram")
        self.add(metrics.today(), "robo", source="google", medium="busca")
        html = self.owner().get("/ademir/metricas?dias=7").get_data(as_text=True)
        self.assertIn('<span class="hb-label">instagram</span>', html)
        self.assertNotIn('<span class="hb-label">google</span>', html)
        self.assertIn("A medição de gente começou em", html)

    def test_monday_report_leaves_fake_google_visits_out(self):
        monday = datetime(2026, 12, 28, 9, 30, tzinfo=notify.BRT)
        sunday = monday.date() - timedelta(days=1)
        for name in ("r1", "r2", "p"):
            self.add(sunday, name, "/biblia/PSA/23", source="google", medium="busca")
        with self.app.app_context():
            self.assertIn("3 visitas (0 na semana anterior)", "\n".join(notify.search_lines(get_db(), monday)))    # sem medição: como antes
        self.add(sunday, "p", kind="human")
        with self.app.app_context():
            self.assertIn("1 visitas (só gente, medida desde 27/12)", "\n".join(notify.search_lines(get_db(), monday)))
        self.add(sunday - timedelta(days=20), "antigo", kind="human")
        with self.app.app_context():
            self.assertIn("1 visitas (0 na semana anterior)", "\n".join(notify.search_lines(get_db(), monday)))
