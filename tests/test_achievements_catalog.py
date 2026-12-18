"""Catálogo amplo de conquistas: escadas por categoria, datas do ano cristão, compartilhar para fora,
link público de uma conquista e a chegada do catálogo novo para quem já tinha conquistas (sem enxurrada de avisos)."""
import json
import pathlib
import tempfile
from datetime import date, timedelta
from unittest import TestCase
from unittest.mock import patch

import achievements
from achievements_content import ACHIEVEMENT_BY_SLUG, ACHIEVEMENTS, CATEGORIES, LEVELS, MASCOTS
from app import create_app
from community import _flag
from core import get_db

OLD_SLUGS = {"primeiro-passo", "tres-dias", "uma-semana", "duas-semanas", "um-mes", "cinquenta-dias", "cem-dias", "um-ano",
             "caminhante-1", "caminhante-2", "caminhante-3", "recomeco", "leitor-fiel", "leitor-fiel-50", "leitor-fiel-200",
             "no-plano", "passo-a-passo", "trilheiro", "tres-trilhas", "sete-temas", "mapa-completo", "primeira-aula",
             "curso-concluido", "tres-cursos", "dez-cursos", "caderno-aberto", "caderno-cheio", "memoria-5", "memoria-20",
             "firme", "firme-10", "revisor", "quiz-perfeito", "quiz-10", "quiz-50", "coracao-aberto", "todos-os-humores",
             "intercessor", "intercessor-100", "dia-completo", "dia-completo-30", "primeira-partilha", "primeiro-amigo",
             "encorajador", "roda-de-oracao"}


class CatalogContent(TestCase):
    def test_catalog_is_wide_and_keeps_every_old_slug(self):
        slugs = [a[0] for a in ACHIEVEMENTS]
        self.assertEqual(len(slugs), len(set(slugs)))
        self.assertLessEqual(OLD_SLUGS, set(slugs))
        self.assertGreaterEqual(len(slugs), 200)
        self.assertEqual({a[3] for a in ACHIEVEMENTS}, {c[0] for c in CATEGORIES})
        for needed in ("compartilhar", "grupos", "eventos", "igrejas", "calendario", "memoria", "quiz"):
            self.assertIn(needed, {a[3] for a in ACHIEVEMENTS})

    def test_every_statistic_is_computed(self):
        stats = achievements.compute_stats([], date(2026, 3, 10), {})
        for slug, *_rest, key, _need in ACHIEVEMENTS:
            self.assertIn(key, stats, slug)

    def test_finished_personal_plans_count_once_each(self):
        rows = [("2026-03-01", "momento_fim", "7", 30, "Ansiedade"), ("2026-03-02", "momento_fim", "7", 30, "Ansiedade"),
                ("2026-03-09", "momento_fim", "9", 30, "Luto")]
        self.assertEqual(achievements.compute_stats(rows, date(2026, 3, 10), {})["plans_done"], 2)

    def test_long_walking_goals_count_stone_practice_after_jerusalem(self):
        rows = [(f"2026-02-{d:02d}", "caminho", f"p{d}", 15, "") for d in range(1, 14)]
        rows += [(f"2026-03-{d:02d}", "memo_review", "", 5, "") for d in range(1, 21)]
        stats = achievements.compute_stats(rows, date(2026, 3, 31), {})
        self.assertEqual((stats["walks"], stats["stone_days"]), (13, 33))
        self.assertIn("caminhada-30", achievements.evaluate(stats))

    def test_levels_and_mascots_go_far(self):
        self.assertEqual(len(LEVELS), 20)
        self.assertLessEqual({m for _f, _t, m in LEVELS}, set(MASCOTS))
        self.assertEqual([f for f, _t, _m in LEVELS], sorted(f for f, _t, _m in LEVELS))
        self.assertGreater(achievements.points_of(set(ACHIEVEMENT_BY_SLUG)), LEVELS[-1][0])

    def test_christian_calendar(self):
        self.assertEqual(achievements.easter(2026), date(2026, 4, 5))
        self.assertEqual(achievements.easter(2027), date(2027, 3, 28))
        holy = {date(2026, 3, 29) + timedelta(i) for i in range(8)}          # Ramos a Páscoa
        advent = {date(2026, 12, 20) - timedelta(7 * i) for i in range(4)}   # 4 domingos antes do Natal
        stats = achievements.calendar_stats(holy | advent | {date(2026, 12, 25), date(2027, 1, 1), date(2026, 5, 24)})
        self.assertEqual((stats["holy_week"], stats["easter"], stats["advent"], stats["christmas"]), (1, 1, 1, 1))
        self.assertEqual((stats["pentecost"], stats["new_year"], stats["active_years"]), (1, 1, 2))
        self.assertEqual(achievements.calendar_stats(holy - {date(2026, 4, 1)})["holy_week"], 0)


class CatalogLive(TestCase):
    def setUp(self):
        self.dir = pathlib.Path(tempfile.mkdtemp())
        self.app = create_app({"TESTING": True, "SECRET_KEY": "x" * 40, "DATABASE": self.dir / "t.sqlite3",
                               "APP_DATA_DIR": str(self.dir), "OWNER_GOOGLE_SUB": "dono"})
        with self.app.app_context():
            db = get_db()
            with db:
                for i, sub in enumerate(("ana", "beto"), start=1):
                    db.execute("INSERT INTO users(google_sub,email,name,phone_e164) VALUES(?,?,?,?)",
                               (sub, f"{sub}@example.invalid", sub.title(), f"+55119876543{i}0"))
                    db.execute("INSERT INTO user_profiles(user_id,handle,display_name) VALUES(?,?,?)", (i, sub, sub.title()))
                db.execute("INSERT INTO community_settings(key,value) VALUES('enabled','1')")
        _flag[0] = 0.0
        self.c = {name: self.client(i) for i, name in enumerate(("ana", "beto"), start=1)}
        self.anon = self.app.test_client()
        self.day = date(2026, 12, 25)
        self.enterContext(patch("journey.today", side_effect=lambda: self.day))

    def client(self, uid):
        c = self.app.test_client()
        with c.session_transaction() as s:
            s["_csrf"] = "tok"
            s["user_id"] = uid
        return c

    def rows(self, sql, *args):
        with self.app.app_context():
            return [tuple(r) for r in get_db().execute(sql, args)]

    def slugs(self, uid=1):
        return {s for (s,) in self.rows("SELECT slug FROM user_achievements WHERE user_id=?", uid)}

    def beacon(self, who, canal, url="/hoje"):
        return self.c[who].post("/jornada/compartilhei", data=json.dumps({"canal": canal, "url": url}),
                                headers={"X-CSRF-Token": "tok", "Content-Type": "application/json"})

    def test_reading_on_christmas_unlocks_the_christmas_medal(self):
        self.c["ana"].post("/hoje/li", headers={"X-CSRF-Token": "tok"})
        self.assertLessEqual({"primeiro-passo", "natal-1"}, self.slugs())

    def test_sharing_outside_counts_once_per_item_channel_and_day(self):
        self.assertEqual(self.beacon("ana", "whatsapp").status_code, 200)
        self.beacon("ana", "whatsapp")                    # o mesmo item no mesmo canal não conta de novo
        self.beacon("ana", "link")
        self.assertEqual(self.rows("SELECT count(*) FROM share_log WHERE user_id=1"), [(2,)])
        self.assertIn("fora-1", self.slugs())
        self.assertEqual(self.beacon("ana", "telegrama").status_code, 400)
        self.assertEqual(self.beacon("ana", "link", url="https://golpe.example").status_code, 400)
        for i in range(30):                                # teto diário
            self.beacon("ana", "apps", url=f"/v/{i}")
        self.assertEqual(self.rows("SELECT count(*) FROM share_log WHERE user_id=1"), [(achievements.OUTSIDE_PER_DAY,)])
        anon = self.anon.post("/jornada/compartilhei", data=json.dumps({"canal": "link", "url": "/"}),
                              headers={"Content-Type": "application/json"})
        self.assertNotEqual(anon.status_code, 200)

    def test_public_link_shows_one_medal_only_when_earned(self):
        self.assertEqual(self.c["ana"].post("/jornada/conquistas/primeiro-passo/link", headers={"X-CSRF-Token": "tok"}).status_code, 404)
        self.c["ana"].post("/hoje/li", headers={"X-CSRF-Token": "tok"})
        out = self.c["ana"].post("/jornada/conquistas/primeiro-passo/link", headers={"X-CSRF-Token": "tok"}).get_json()
        self.assertTrue(out["url"].startswith("/conquista/"))
        page = self.anon.get(out["url"]).get_data(as_text=True)
        self.assertIn("Primeiro passo", page)
        self.assertIn("Ana desbloqueou", page)
        self.assertIn("Começar a minha caminhada", page)
        self.assertEqual(self.anon.get(out["url"] + "x").status_code, 404)

    def test_community_events_and_churches_feed_the_catalog(self):
        now = 1_800_000_000
        with self.app.app_context():
            db = get_db()
            with db:
                db.execute("""INSERT INTO events(id,user_id,title,starts_at,lat,lng,created,online) VALUES
                              (1,2,'Culto',?,0,0,?,1)""", (now - 86400 * 400, now))
                db.execute("INSERT INTO event_rsvps(event_id,user_id,status,created) VALUES(1,1,'vou',?)", (now,))
                db.execute("INSERT INTO groups(id,kind,slug,name,owner_id,created) VALUES(1,'comunidade','igreja-x','Igreja X',2,?)", (now,))
                db.execute("""INSERT INTO church_profiles(group_id,name_key,city,city_key,uf,created_by,created)
                              VALUES(1,'igreja x','Recife','recife','PE',2,?)""", (now,))
                db.execute("""INSERT INTO church_members(group_id,user_id,status,consent_version,consent_at,requested_at,approved_at,approved_by)
                              VALUES(1,1,'ativo',1,0,0,0,2)""")
        page = self.c["ana"].get("/jornada/conquistas").get_data(as_text=True)
        got = self.slugs()
        self.assertLessEqual({"evento-vou-1", "evento-fui-1", "evento-online-1", "igreja-membro", "igreja-365"}, got)
        self.assertNotIn("grupo-1", got)                   # igreja não conta como comunidade comum
        with self.app.app_context():
            extra = achievements._extra_counts(get_db(), 2)
        self.assertEqual((extra["church_created"], extra["church_people"], extra["event_guests"]), (1, 1, 1))
        self.assertIn("Quase lá", page)
        self.assertIn("Estações e anos", page)

    def test_new_catalog_arrives_silently_for_people_who_already_had_achievements(self):
        with self.app.app_context():
            db = get_db()
            with db:
                for i in range(12):
                    db.execute("INSERT INTO journey_events(user_id,day,kind,ref,xp,detail) VALUES(1,?,'quiz','',10,'')",
                               ((date(2026, 3, 1) + timedelta(i)).isoformat(),))
                db.execute("INSERT INTO user_achievements(user_id,slug,unlocked_at,source) VALUES(1,'primeiro-passo','2026-03-01','ao_vivo')")
                db.execute("INSERT INTO journey_prefs(user_id,backfilled) VALUES(1,1)")      # catálogo antigo
        html = self.c["ana"].get("/jornada").get_data(as_text=True)
        got = dict((s, (d, src)) for s, d, src in self.rows("SELECT slug, unlocked_at, source FROM user_achievements WHERE user_id=1"))
        self.assertEqual(got["quiz-1"], ("2026-03-01", "retroativo"))      # conquista nova, data real
        self.assertEqual(got["semana-cheia"][1], "retroativo")
        self.assertNotIn("Conquista desbloqueada", html)
        self.assertEqual(self.rows("SELECT backfilled FROM journey_prefs WHERE user_id=1"), [(achievements.CATALOG_VERSION,)])

    def test_page_filters_and_detail_ladder(self):
        self.c["ana"].post("/hoje/li", headers={"X-CSRF-Token": "tok"})
        done = self.c["ana"].get("/jornada/conquistas?ver=alcancadas").get_data(as_text=True)
        self.assertIn("Primeiro passo", done)
        self.assertNotIn("Primeira foto", done)
        todo = self.c["ana"].get("/jornada/conquistas?ver=faltam").get_data(as_text=True)
        self.assertIn("Primeira foto", todo)
        detail = self.c["ana"].get("/jornada/conquistas/caminhante-1").get_data(as_text=True)
        self.assertIn("A escada inteira", detail)
        self.assertIn("Mil dias de caminho", detail)
