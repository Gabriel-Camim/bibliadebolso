"""Aba Praticar (O Caminho): página, caminhada conferida no servidor, uma chegada por dia, pedras e importação."""
import json
import re
from datetime import date, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import caminho
import journey
from app import create_app
from caminho_content import FLASH, PALS, STOPS
from core import get_db


def page_data(html):
    return json.loads(re.search(r'id="cw-data">(.*?)</script>', html, re.S).group(1))


class ContentTest(TestCase):
    def test_every_stop_matches_the_corpus(self):
        self.assertEqual(len(STOPS), 13)
        self.assertEqual(len({s["id"] for s in STOPS}), 13)
        for stop in STOPS:
            verse = journey.verse_by_reference(*stop["ref"])
            self.assertIsNotNone(verse, stop["id"])
            text = verse["text"]
            self.assertIn(stop["gap"], text, stop["id"])
            self.assertIn(" ".join(stop["build"]), text, stop["id"])
            self.assertEqual(len(stop["wrong"]), 3)
            self.assertNotIn(stop["gap"], stop["wrong"])
            self.assertEqual(len(stop["question"]["wrong"]), 3)
            self.assertNotIn(stop["question"]["answer"], stop["question"]["wrong"])
            if stop.get("pal"):
                self.assertIn(stop["pal"], PALS)

    def test_flash_excerpts_are_literal_pieces_of_the_corpus(self):
        for item in FLASH:
            verse = journey.verse_by_reference(*item["ref"])
            self.assertIn(item["excerpt"], verse["text"], item["ref"])
            self.assertIn(item["answer"], item["excerpt"])
            self.assertNotIn(item["wrong"], item["excerpt"])


class CaminhoTest(TestCase):
    def setUp(self):
        directory = self.enterContext(TemporaryDirectory())
        self.app = create_app(dict(TESTING=True, SECRET_KEY="somente-no-teste",
                                   DATABASE=Path(directory) / "test.sqlite3"))
        with self.app.app_context():
            db = get_db()
            with db:
                db.execute("INSERT INTO users(google_sub,email,name,phone_e164) "
                           "VALUES('a','a@example.invalid','Ana','+5511987654321')")
        self.day = date(2026, 3, 10)
        self.enterContext(patch("journey.today", side_effect=lambda: self.day))
        self.user = self.client_for(1)
        self.visitor = self.client_for(None)

    def client_for(self, user_id):
        client = self.app.test_client()
        with client.session_transaction() as session:
            if user_id is not None:
                session["user_id"] = user_id
            session["_csrf"] = f"csrf-{user_id}"
        client.csrf = f"csrf-{user_id}"
        return client

    def post(self, client, url, body):
        return client.post(url, json=body, headers={"X-CSRF-Token": client.csrf})

    def query(self, sql, params=()):
        with self.app.app_context():
            return [tuple(r) for r in get_db().execute(sql, params).fetchall()]

    def write(self, sql, params=()):
        with self.app.app_context():
            db = get_db()
            with db:
                db.execute(sql, params)

    def answers(self, client):
        """As respostas certas, tiradas do servidor pela mesma semente da sessão (o navegador não as tem)."""
        with client.session_transaction() as session:
            walk = dict(session["caminho"])
        with self.app.test_request_context():
            return caminho.build_walk(walk)

    def walk(self, client, grade="good", mistakes=()):
        """Joga a caminhada inteira como o navegador jogaria. Devolve a resposta da chegada."""
        start = self.post(client, "/caminho/iniciar", {"mode": "walk"}).get_json()
        self.assertTrue(start["ok"], start)
        steps = self.answers(client)
        for i, step in enumerate(steps):
            kind = step["k"]
            if kind in ("gap", "q"):
                answer = step["_answer"] if i not in mistakes else next(o for o in step["options"] if o != step["_answer"])
                out = self.post(client, "/caminho/passo", {"walk": start["walk"], "step": i, "answer": answer}).get_json()
                if out.get("retry"):
                    out = self.post(client, "/caminho/passo", {"walk": start["walk"], "step": i, "answer": answer}).get_json()
                self.assertEqual(out["ok"], i not in mistakes)
            elif kind == "build":
                out = self.post(client, "/caminho/passo", {"walk": start["walk"], "step": i, "answer": step["_answer"], "errors": 0}).get_json()
                self.assertTrue(out["ok"])
            elif kind == "recall":
                self.post(client, "/caminho/passo", {"walk": start["walk"], "step": i, "grade": grade})
            elif kind == "flash":
                for j, answer in enumerate(step["_answers"][:4]):
                    self.assertTrue(self.post(client, "/caminho/passo", {"walk": start["walk"], "step": i, "item": j, "answer": answer}).get_json()["ok"])
                self.assertTrue(self.post(client, "/caminho/passo", {"walk": start["walk"], "step": i, "done": True}).get_json()["ok"])
        return self.post(client, "/caminho/chegar", {"walk": start["walk"]}).get_json()

    # ───── página ─────

    def test_visitor_page_invites_to_the_first_step_without_answers(self):
        html = self.visitor.get("/praticar").get_data(as_text=True)
        self.assertIn("Atravesse a Galileia, um versículo por dia.", html)
        self.assertIn("Dar o primeiro passo", html)
        self.assertIn("sem criar conta", html)
        data = page_data(html)
        self.assertIsNone(data["state"])
        self.assertEqual(len(data["stops"]), 13)
        for stop in STOPS:     # nada de pergunta ou erros na página (nomes de livro aparecem nas referências)
            # (a cena da parada é contexto de leitura: "Marta sai ao encontro de Jesus" pode citar quem fala)
            if stop["question"]["answer"] not in ("Lucas", "Marcos") and stop["question"]["answer"] not in stop["scene"]:
                self.assertNotIn(stop["question"]["answer"], html)
            blob = json.dumps(next(p for p in data["stops"] if p["id"] == stop["id"]), ensure_ascii=False)
            for wrong in stop["wrong"]:
                self.assertNotRegex(blob, rf"\b{re.escape(wrong)}\b")
        for key in ("gap", "wrong", "question", "build", "answer"):
            self.assertTrue(all(key not in s for s in data["stops"]))
        for path in ("/humor", "/momento", "/memorizar/jogo", "/quiz", "/memorizar", "/trilhas", "/oracao/grupos", "/estudar/"):
            self.assertIn(f'href="{path}', html, path)

    def test_logged_page_shows_where_the_person_is(self):
        self.write("INSERT INTO path_progress(user_id, route, stop_index, last_day) VALUES(1,'galileia',2,'2026-03-08')")
        html = self.user.get("/praticar").get_data(as_text=True)
        self.assertIn("Você está em Caná.", html)
        self.assertIn("Seguir caminhada", html)
        self.assertEqual(page_data(html)["state"]["reached"], 2)

    def test_walk_route_and_old_tools_still_open(self):
        for path in ("/praticar/caminhada", "/quiz", "/memorizar", "/memorizar/jogo", "/humor"):
            self.assertEqual(self.visitor.get(path).status_code, 200, path)
        self.assertIn('data-autostart="1"', self.visitor.get("/praticar/caminhada").get_data(as_text=True))

    def test_every_theme_renders(self):
        for theme in ("day", "sepia", "night"):
            self.visitor.set_cookie("biblia.tema.v1", theme)
            self.assertEqual(self.visitor.get("/praticar").status_code, 200)
        css = Path(self.app.static_folder, "praticar.css").read_text(encoding="utf-8")
        for theme in ("sepia", "night"):
            self.assertIn(f':root[data-theme="{theme}"]', css)
        self.assertIn("prefers-reduced-motion", css)

    # ───── a caminhada ─────

    def test_start_sends_steps_without_answers(self):
        out = self.post(self.visitor, "/caminho/iniciar", {"mode": "walk", "reached": -1}).get_json()
        self.assertTrue(out["ok"])
        self.assertEqual([s["k"] for s in out["steps"]], ["intro", "gap", "q", "build", "recall", "flash", "arrive"])
        raw = json.dumps(out, ensure_ascii=False)
        self.assertNotIn("_answer", raw)
        gap = out["steps"][1]
        self.assertIn("_____", gap["text"])
        self.assertNotIn("sabedoria", gap["text"])
        self.assertNotIn("hint", gap)        # sem a pomba, sem dica

    def test_check_answer_reveals_the_right_one_only_after_answering(self):
        start = self.post(self.visitor, "/caminho/iniciar", {"mode": "walk", "reached": -1}).get_json()
        wrong = next(o for o in start["steps"][1]["options"] if o != "sabedoria")
        out = self.post(self.visitor, "/caminho/passo", {"walk": start["walk"], "step": 1, "answer": wrong}).get_json()
        self.assertEqual(out, {"ok": False, "answer": "sabedoria", "text": out["text"], "ref": "Lucas 2:52"})
        again = self.post(self.visitor, "/caminho/passo", {"walk": start["walk"], "step": 1, "answer": "sabedoria"}).get_json()
        self.assertFalse(again["ok"])       # cada passo conta uma vez
        bad = self.post(self.visitor, "/caminho/passo", {"walk": "outra", "step": 1, "answer": "x"})
        self.assertEqual(bad.status_code, 409)
        no_csrf = self.visitor.post("/caminho/passo", json={"walk": start["walk"], "step": 2, "answer": "Lucas"})
        self.assertEqual(no_csrf.status_code, 400)

    def test_arrive_needs_every_step(self):
        start = self.post(self.visitor, "/caminho/iniciar", {"mode": "walk", "reached": -1}).get_json()
        self.assertEqual(self.post(self.visitor, "/caminho/chegar", {"walk": start["walk"]}).status_code, 400)

    def test_logged_walk_creates_a_stone_once_per_day(self):
        out = self.walk(self.user)
        self.assertTrue(out["ok"])
        self.assertEqual((out["stop"], out["reached"], out["right"], out["total"]), ("nazare", 0, 5, 5))
        self.assertEqual(out["xp"], journey.XP["caminho"])
        self.assertEqual(self.query("SELECT stop_index, last_day FROM path_progress WHERE user_id=1"), [(0, "2026-03-10")])
        nazare = journey.verse_by_reference("LUK", 2, 52)["id"]
        self.assertEqual(self.query("SELECT verse_id, box, due_day FROM memo_cards WHERE user_id=1"), [(nazare, 1, "2026-03-12")])
        self.assertEqual(self.query("SELECT kind, ref FROM journey_events WHERE user_id=1 AND kind='caminho'"), [("caminho", "nazare")])
        # a missão de memorizar do Hoje conta
        with self.app.test_request_context():
            self.assertTrue(journey._quest_state(1, self.day)["memo"])
        again = self.post(self.user, "/caminho/iniciar", {"mode": "walk"}).get_json()
        self.assertEqual((again["ok"], again["reason"]), (False, "hoje"))
        html = self.user.get("/praticar").get_data(as_text=True)
        self.assertIn("Você chegou a Nazaré.", html)
        self.assertIn("Amanhã o caminho segue para o Rio Jordão.", html)

    def test_next_day_walk_brings_the_dusty_stone_and_moves_its_box(self):
        self.walk(self.user, grade="again")    # Nazaré: pedra na caixa 0, volta amanhã
        self.day += timedelta(days=1)
        start = self.post(self.user, "/caminho/iniciar", {"mode": "walk"}).get_json()
        recall = next(s for s in start["steps"] if s["k"] == "recall")
        self.assertTrue(recall["old"])
        self.assertEqual(recall["name"], "Nazaré")
        index = start["steps"].index(recall)
        out = self.post(self.user, "/caminho/passo", {"walk": start["walk"], "step": index, "grade": "good"}).get_json()
        self.assertEqual((out["box"], out["due"]), (1, "2026-03-13"))
        self.assertEqual(self.query("SELECT reviews FROM memo_cards WHERE user_id=1"), [(1,)])

    def test_companions_help_after_their_stop(self):
        self.write("INSERT INTO path_progress(user_id, route, stop_index, last_day) VALUES(1,'galileia',5,'2026-03-01')")
        start = self.post(self.user, "/caminho/iniciar", {"mode": "walk"}).get_json()
        gap = start["steps"][1]
        self.assertEqual(gap["hint"], "C")                 # pomba: primeira letra de "Coragem"
        wrong = next(o for o in gap["options"] if o != "Coragem")
        out = self.post(self.user, "/caminho/passo", {"walk": start["walk"], "step": 1, "answer": wrong}).get_json()
        self.assertTrue(out["retry"])                      # pardal: segura um erro
        self.assertNotIn("answer", out)
        out = self.post(self.user, "/caminho/passo", {"walk": start["walk"], "step": 1, "answer": "Coragem"}).get_json()
        self.assertTrue(out["ok"])

    def test_polish_reviews_due_stones_only(self):
        out = self.post(self.user, "/caminho/iniciar", {"mode": "polish"}).get_json()
        self.assertEqual((out["ok"], out["reason"]), (False, "limpas"))
        self.walk(self.user, grade="again")
        self.day += timedelta(days=1)
        out = self.post(self.user, "/caminho/iniciar", {"mode": "polish"}).get_json()
        self.assertEqual([s["k"] for s in out["steps"]], ["recall", "flash", "arrive"])

    def test_returning_after_days_away_is_welcomed_lightly(self):
        self.walk(self.user)
        self.day += timedelta(days=6)
        html = self.user.get("/praticar").get_data(as_text=True)
        self.assertIn("Que bom te ver de novo. Nada se perdeu", html)
        start = self.post(self.user, "/caminho/iniciar", {"mode": "walk"}).get_json()
        self.assertEqual(sum(s["k"] == "recall" for s in start["steps"]), 1)

    # ───── visitante ─────

    def test_visitor_walks_once_per_day_and_imports_on_login(self):
        out = self.walk(self.visitor)
        self.assertTrue(out["ok"])
        self.assertEqual(out["reached"], 0)
        self.assertIsNone(out["streak"])
        self.assertEqual(self.query("SELECT count(*) FROM memo_cards"), [(0,)])
        again = self.post(self.visitor, "/caminho/iniciar", {"mode": "walk", "reached": 0}).get_json()
        self.assertEqual(again["reason"], "hoje")
        # depois cria a conta: o caminho do aparelho entra, conferido
        res = self.post(self.user, "/caminho/importar", {"reached": 1, "days": ["2026-03-09", "2026-03-10", "1999-01-01", "x"],
                                                         "stones": {"nazare": {"box": 9, "due": "2030-01-01"}, "jordao": {"box": 1}, "fora": {"box": 3}}}).get_json()
        self.assertEqual((res["imported"], res["reached"]), (True, 1))
        rows = dict(self.query("SELECT verse_id, box FROM memo_cards WHERE user_id=1"))
        self.assertEqual(rows, {journey.verse_by_reference("LUK", 2, 52)["id"]: 6, journey.verse_by_reference("MAT", 3, 16)["id"]: 1})
        due = self.query("SELECT max(due_day) FROM memo_cards WHERE user_id=1")[0][0]
        self.assertLessEqual(due, (self.day + timedelta(days=64)).isoformat())
        self.assertEqual(self.query("SELECT stop_index, last_day FROM path_progress WHERE user_id=1"), [(1, "2026-03-10")])
        # importar de novo (ou um progresso menor) não muda nada
        self.assertFalse(self.post(self.user, "/caminho/importar", {"reached": 0}).get_json()["imported"])
        self.assertEqual(self.post(self.user, "/caminho/importar", {"reached": 40}).status_code, 400)
        self.assertEqual(self.post(self.visitor, "/caminho/importar", {"reached": 1}).status_code, 302)

    def test_visitor_cannot_claim_impossible_progress(self):
        self.assertEqual(self.post(self.visitor, "/caminho/iniciar", {"mode": "walk", "reached": 13}).status_code, 400)
        self.assertEqual(self.post(self.visitor, "/caminho/iniciar", {"mode": "voar"}).status_code, 400)
        # pedras de paradas ainda não alcançadas são ignoradas
        out = self.post(self.visitor, "/caminho/iniciar", {"mode": "polish", "reached": 0, "due": [{"stop": "jerusalem", "box": 2}]}).get_json()
        self.assertEqual(out["reason"], "limpas")

    def test_route_end(self):
        self.write("INSERT INTO path_progress(user_id, route, stop_index, last_day) VALUES(1,'galileia',12,'2026-03-01')")
        out = self.post(self.user, "/caminho/iniciar", {"mode": "walk"}).get_json()
        self.assertEqual(out["reason"], "fim")
        self.assertIn("Você chegou a Jerusalém.", self.user.get("/praticar").get_data(as_text=True))
