import sqlite3
from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import diary
from app import create_app
from core import get_db


class DiaryBase:
    def setUp(self):
        folder = self.enterContext(TemporaryDirectory())
        self.app = create_app(dict(TESTING=True, SECRET_KEY="teste", DATABASE=Path(folder) / "d.db"))
        with self.app.app_context():
            db = get_db()
            with db:
                db.execute("INSERT INTO users(google_sub,email,name,phone_e164) VALUES('a','a@x.test','Ana','+5511987654321')")
                db.execute("INSERT INTO users(google_sub,email,name,phone_e164) VALUES('b','b@x.test','Beto','+5511987654322')")
        self.client = self.app.test_client()
        self.login(1)

    def login(self, uid):
        with self.client.session_transaction() as s:
            s["user_id"] = uid
            s["_csrf"] = "t"

    def post(self, path, **data):
        return self.client.post(path, data={"csrf_token": "t", **data})



class DiaryTests(DiaryBase, TestCase):
    def test_requires_login(self):
        anon = self.app.test_client()
        r = anon.get("/diario")
        self.assertEqual(r.status_code, 302)
        self.assertIn("/entrar", r.location)
        self.assertEqual(anon.post("/diario", data={"body": "x"}).status_code in (400, 401, 403), True)

    def test_create_free_entry_with_mood_tags_and_prayer(self):
        r = self.post("/diario", body="Hoje fui grato", mood="grato", tags="Família, #fé fé", is_prayer="1", prompt=diary.todays_prompt())
        self.assertEqual(r.status_code, 303)
        html = self.client.get("/diario").get_data(as_text=True)
        self.assertIn("Hoje fui grato", html)
        self.assertIn("#família", html)
        self.assertIn("#fé", html)
        self.assertIn("Grato", html)
        self.assertIn("Você já respondeu hoje", html)
        self.assertNotIn("noindex-fail", html)

    def test_bible_notes_appear_without_being_copied_or_lost(self):
        self.client.post("/biblia/marcacoes", json={"book": "JHN", "chapter": 3, "start_verse": 16, "end_verse": 16, "color": "gold",
                                                "title": "Amor", "body": "Para sempre"}, headers={"X-CSRF-Token": "t"})
        html = self.client.get("/diario").get_data(as_text=True)
        self.assertIn("João 3:16", html)
        self.assertIn("Para sempre", html)
        with self.app.app_context():
            self.assertEqual(get_db().execute("SELECT COUNT(*) FROM bible_notes").fetchone()[0], 1)
            self.assertEqual(get_db().execute("SELECT COUNT(*) FROM diary_entries").fetchone()[0], 0)

    def test_entries_are_private_per_user(self):
        self.post("/diario", body="segredo da Ana")
        self.login(2)
        self.assertNotIn("segredo da Ana", self.client.get("/diario").get_data(as_text=True))
        self.assertEqual(self.post("/diario/1/excluir").status_code, 404)
        self.assertEqual(self.post("/diario/1", body="roubado").status_code, 404)
        self.login(1)
        self.assertIn("segredo da Ana", self.client.get("/diario").get_data(as_text=True))

    def test_search_is_accent_insensitive_and_filters_tags_and_answered(self):
        self.post("/diario", body="Orei pela minha avó", tags="oração", is_prayer="1")
        self.post("/diario", body="Passeio no parque", tags="lazer")
        html = self.client.get("/diario?q=avo").get_data(as_text=True)
        self.assertIn("Orei pela minha avó", html)
        self.assertNotIn("Passeio no parque", html)
        self.assertNotIn("Passeio no parque", self.client.get("/diario?marcador=oração").get_data(as_text=True))
        self.assertIn("Nada encontrado", self.client.get("/diario?tipo=respondidas").get_data(as_text=True))
        self.assertEqual(self.post("/diario/2/respondida").status_code, 422)       # não é pedido de oração
        self.assertEqual(self.post("/diario/1/respondida").status_code, 303)
        self.assertIn("Orei pela minha avó", self.client.get("/diario?tipo=respondidas").get_data(as_text=True))

    def test_edit_and_delete(self):
        self.post("/diario", body="antes")
        self.post("/diario/1", body="depois", mood="paz")
        self.assertIn("depois", self.client.get("/diario").get_data(as_text=True))
        self.post("/diario/1/excluir")
        self.assertIn("ainda está vazio", self.client.get("/diario").get_data(as_text=True))

    def test_validation(self):
        self.assertEqual(self.post("/diario", body="   ").status_code, 422)
        self.assertEqual(self.post("/diario", body="x" * 4001).status_code, 422)
        self.assertEqual(self.post("/diario", body="ok", mood="inventado").status_code, 422)

    def test_year_ago_and_week_helpers(self):
        today = diary._today()
        old = {"day": today.replace(year=today.year - 1) if not (today.month == 2 and today.day == 29) else today.replace(year=today.year - 1, day=28),
               "body": "um ano atrás", "title": ""}
        recent = {"day": today - timedelta(days=2), "body": "semana", "title": ""}
        far = {"day": today - timedelta(days=30), "body": "antigo", "title": ""}
        self.assertEqual(diary.year_ago([old, recent, far], today), [old])
        self.assertEqual(diary.week_entries([old, recent, far], today), [recent])

    def test_weekly_summary_needs_consent_and_only_prepares_a_draft(self):
        self.post("/diario", body="Semana difícil mas grata")
        self.assertEqual(self.post("/diario/resumo").status_code, 422)
        r = self.post("/diario/resumo", aceite="1")
        self.assertEqual(r.status_code, 303)
        self.assertIn("/estudar/", r.location)
        with self.client.session_transaction() as s:
            self.assertIn("Semana difícil mas grata", s["diary_draft"])
        with self.app.app_context():                   # nada foi consumido da cota nem enviado
            self.assertEqual(get_db().execute("SELECT COUNT(*) FROM study_turns").fetchone()[0], 0)

    def test_export_page_lists_everything_in_order(self):
        self.post("/diario", body="primeira")
        self.post("/diario", body="segunda")
        html = self.client.get("/diario/exportar").get_data(as_text=True)
        self.assertIn("window.print()", html)
        self.assertLess(html.index("primeira"), html.index("segunda"))

    def test_nav_and_robots(self):
        html = self.client.get("/").get_data(as_text=True)
        self.assertIn('href="/diario"', html)
        self.assertIn("Disallow: /diario", self.client.get("/robots.txt").get_data(as_text=True))


class TrailIntegration(DiaryBase, TestCase):
    """Etapa 13: dia de trilha escreve no diário e grupo de oração faz a trilha junto."""

    def test_trail_day_line_goes_to_diary_with_the_question_and_trail_tag(self):
        import reading_plans
        slug = next(iter(reading_plans.PLANS))
        plan = reading_plans.PLANS[slug]
        page = self.client.get(f"/trilhas/{slug}/dia/1").get_data(as_text=True)
        self.assertIn("Escrever no diário", page)
        self.assertIn('class="rp-map"', page)
        r = self.post("/diario", body="Aprendi a esperar", trail=f"{slug}:1", next=f"/trilhas/{slug}/dia/1")
        self.assertEqual(r.status_code, 303)
        self.assertTrue(r.location.endswith(f"/trilhas/{slug}/dia/1"))
        diary_page = self.client.get("/diario?marcador=" + slug).get_data(as_text=True)
        self.assertIn("Aprendi a esperar", diary_page)
        self.assertIn(plan.readings[0].question, diary_page)
        again = self.client.get(f"/trilhas/{slug}/dia/1").get_data(as_text=True)
        self.assertIn("Aprendi a esperar", again)

    def test_trail_hijack_via_next_is_ignored(self):
        r = self.post("/diario", body="x", next="//evil.example/")
        self.assertTrue(r.location.endswith("/diario"))

    def test_group_trail_flow_and_opt_in_progress(self):
        import reading_plans
        slug = next(iter(reading_plans.PLANS))
        self.post("/oracao/grupos/novo", name="Família")
        with self.app.app_context():
            code = get_db().execute("SELECT code FROM prayer_groups").fetchone()[0]
            get_db().execute("INSERT INTO prayer_members(group_id,user_id,joined_at) VALUES(1,2,0)")
            get_db().commit()
        self.assertIn("Começar com Família", self.client.get(f"/trilhas/{slug}/dia/1").get_data(as_text=True))
        self.assertEqual(self.post(f"/oracao/grupos/{code}/trilha", slug=slug).status_code, 303)
        page = self.client.get(f"/oracao/grupos/{code}").get_data(as_text=True)
        self.assertIn("Trilha do grupo", page)
        self.assertIn("Ana", page)                       # quem começou participa
        self.login(2)
        page2 = self.client.get(f"/oracao/grupos/{code}").get_data(as_text=True)
        self.assertNotIn("Beto</span><progress", page2)    # Beto ainda não escolheu participar
        self.assertEqual(self.post(f"/oracao/grupos/{code}/trilha", slug=slug).status_code, 403)  # só o dono troca
        self.post(f"/oracao/grupos/{code}/trilha/participar")
        self.assertIn("Beto</span><progress", self.client.get(f"/oracao/grupos/{code}").get_data(as_text=True))
        self.assertEqual(self.post(f"/oracao/grupos/{code}/trilha", action="stop").status_code, 403)
        self.login(1)
        self.assertEqual(self.post(f"/oracao/grupos/{code}/trilha", action="stop").status_code, 303)
        self.assertNotIn("grp-trail-title", self.client.get(f"/oracao/grupos/{code}").get_data(as_text=True))

    def test_completion_art_button_and_script(self):
        import reading_plans
        slug = next(iter(reading_plans.PLANS))
        plan = reading_plans.PLANS[slug]
        for number in range(1, len(plan.readings) + 1):
            self.post(f"/trilhas/{slug}/dia/{number}/progresso", state="read")
        page = self.client.get(f"/trilhas/{slug}/dia/1").get_data(as_text=True)
        self.assertIn("data-trail-art", page)
        self.assertIn("trail_art.js", page)


class GamesTests(DiaryBase, TestCase):
    def test_hub_and_pages_render(self):
        self.assertIn("Jogos da Bíblia", self.client.get("/praticar/jogos").get_data(as_text=True))
        for slug in ("complete", "livros", "linha", "quem"):
            page = self.client.get(f"/praticar/jogos/{slug}")
            self.assertEqual(page.status_code, 200, slug)
            self.assertIn(f'data-slug="{slug}"', page.get_data(as_text=True))
        self.assertEqual(self.client.get("/praticar/jogos/nada").status_code, 404)

    def test_rounds_are_well_formed(self):
        data = self.client.get("/api/jogos/complete").json["rounds"]
        self.assertGreaterEqual(len(data), 3)
        for r in data:
            self.assertEqual(len(r["options"]), 4)
            self.assertIn(r["answer"], r["options"])
            self.assertEqual(len({o.lower() for o in r["options"]}), 4)
        for slug in ("livros", "linha"):
            for r in self.client.get(f"/api/jogos/{slug}").json["rounds"]:
                ranks = [i["rank"] for i in r["items"]]
                self.assertEqual(len(ranks), 5)
                self.assertEqual(len(set(ranks)), 5)
        for r in self.client.get("/api/jogos/quem").json["rounds"]:
            self.assertIn(r["answer"], r["options"])
            self.assertNotIn(r["answer"].split()[-1], r["quote"].split()[:1])
        self.assertEqual(self.client.get("/api/jogos/xyz").status_code, 404)

    def test_book_order_matches_canon(self):
        import corpus
        import journey
        for r in self.client.get("/api/jogos/livros").json["rounds"]:
            for item in r["items"]:
                self.assertEqual(corpus.BOOKS[journey.CANON[item["rank"]]], item["name"])

    def test_finish_awards_once_per_day_and_validates(self):
        self.assertEqual(self.client.post("/api/jogos/complete/fim", json={"score": 9}, headers={"X-CSRF-Token": "t"}).status_code, 400)
        first = self.client.post("/api/jogos/complete/fim", json={"score": 4}, headers={"X-CSRF-Token": "t"})
        self.assertEqual(first.json["xp"], 5)
        again = self.client.post("/api/jogos/complete/fim", json={"score": 5}, headers={"X-CSRF-Token": "t"})
        self.assertEqual(again.json["xp"], 0)
        low = self.client.post("/api/jogos/livros/fim", json={"score": 1}, headers={"X-CSRF-Token": "t"})
        self.assertEqual(low.json["xp"], 0)
        anon = self.app.test_client()
        with anon.session_transaction() as s:
            s["_csrf"] = "t"
        self.assertIn(anon.post("/api/jogos/complete/fim", json={"score": 5}, headers={"X-CSRF-Token": "t"}).status_code, (302, 401, 403))


class FlockTests(DiaryBase, TestCase):
    def test_journey_page_has_flock_collections_shelf_and_secret_badges(self):
        page = self.client.get("/jornada").get_data(as_text=True)
        self.assertIn("Seu rebanho", page)
        self.assertIn("Sua estante", page)
        self.assertIn("0 de 66 livros", page)
        self.assertIn("Conquista escondida", page)
        self.assertNotIn("Cem dias de Palavra", page)             # escondida até ser conquistada
        self.assertIn("Sequência", page)
        self.assertIn("dia de graça", page)

    def test_flock_grows_with_badges_and_shelf_lights_books(self):
        self.client.post("/biblia/marcacoes", json={"book": "JHN", "chapter": 3, "start_verse": 16, "end_verse": 16,
                                                    "color": "gold", "title": "", "body": ""}, headers={"X-CSRF-Token": "t"})
        for n in range(7):
            self.post("/diario", body=f"entrada {n}")
        page = self.client.get("/jornada").get_data(as_text=True)
        self.assertIn("1 de 66 livros", page)
        self.assertIn("João: aberto", page)
        self.assertIn("Diário em dia", page)                      # a escondida revelada com 7 entradas
        self.assertRegex(page, r"[1-9]\d* ovelhinhas?")
