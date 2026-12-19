"""Aba Praticar (O Caminho): rotas em sequência, caminhada conferida no servidor, uma chegada por dia, pedras e importação."""
import json
import os
import re
from datetime import date, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import caminho
import journey
from app import create_app
import caminho_routes
from caminho_content import FLASH, PALS, ROUTES, STOPS, place, span
from core import get_db

ROOT = Path(__file__).resolve().parent.parent
MOODS = {"dawn", "day", "dusk", "desert", "night", "sea", "green"}
LAST = len(STOPS) - 1


def page_data(html):
    return json.loads(re.search(r'id="cw-data">(.*?)</script>', html, re.S).group(1))


def js_icons():
    js = (ROOT / "static" / "praticar.js").read_text(encoding="utf-8")
    block = re.search(r"const IC = \{(.*?)\n  \};", js, re.S).group(1)
    return set(re.findall(r"^\s+([a-z]+):", block, re.M))


class ContentTest(TestCase):
    def test_routes_load_in_order(self):
        ids = [r["id"] for r in caminho_routes.ROUTES]
        self.assertEqual(ids[0], "galileia")
        self.assertEqual(ids, [i for i in caminho_routes.ORDER if i in ids])
        self.assertEqual(len(STOPS), sum(len(r["stops"]) for r in caminho_routes.ROUTES))
        # índice global: a Galileia continua 0..12, e cada rota segue a anterior
        self.assertEqual([s["id"] for s in STOPS[:13]], [s["id"] for s in caminho_routes.ROUTES[0]["stops"]])
        for route in ROUTES:
            self.assertEqual(STOPS[route["start"]]["local"], 0)
            self.assertEqual(route["end"] - route["start"], 12)
        self.assertEqual(span(ROUTES[0]), "de Nazaré a Jerusalém")
        self.assertEqual(place("a", "a Nova Jerusalém"), "à Nova Jerusalém")
        self.assertEqual(place("de", "Egito"), "do Egito")

    def test_every_route_and_stop_matches_the_corpus(self):
        icons = js_icons()
        seen_ids, seen_verses = {}, {}
        for raw in caminho_routes.ROUTES:
            rid = raw["id"]
            with self.subTest(route=rid):
                for key in ("name", "from", "to", "tagline", "intro", "finale"):
                    self.assertTrue(raw.get(key), f"{rid}: falta {key}")
                self.assertIn(raw.get("mood"), MOODS, rid)
                self.assertEqual(len(raw["stops"]), 13, rid)
                stop_ids = [s["id"] for s in raw["stops"]]
                if raw.get("pal"):
                    self.assertIn(raw["pal"], PALS, rid)
                    self.assertIn(raw.get("pal_stop"), stop_ids, rid)
                    self.assertTrue(raw.get("pal_line"), rid)
                route_icons = set(raw.get("icons") or {})
                for path in (raw.get("icons") or {}).values():
                    self.assertNotIn("<script", path.lower())
            for stop in raw["stops"]:
                sid = stop["id"]
                with self.subTest(route=rid, stop=sid):
                    self.assertNotIn(sid, seen_ids, f"id repetido: {sid} em {rid} e {seen_ids.get(sid)}")
                    seen_ids[sid] = rid
                    verse = journey.verse_by_reference(*stop["ref"])
                    self.assertIsNotNone(verse, sid)
                    self.assertNotIn(verse["id"], seen_verses, f"{sid}: versículo repetido ({seen_verses.get(verse['id'])})")
                    seen_verses[verse["id"]] = sid
                    text = verse["text"]
                    self.assertIn(stop["gap"], text, sid)
                    self.assertIn(" ".join(stop["build"]), text, sid)
                    self.assertTrue(4 <= len(stop["build"]) <= 7, sid)
                    self.assertEqual(len(stop["wrong"]), 3, sid)
                    self.assertEqual(len(set(stop["wrong"])), 3, sid)
                    self.assertNotIn(stop["gap"], stop["wrong"], sid)
                    self.assertTrue(all(w.strip() for w in stop["wrong"]), sid)
                    q = stop["question"]
                    self.assertTrue(q["prompt"] and q["answer"], sid)
                    self.assertEqual(len(q["wrong"]), 3, sid)
                    self.assertEqual(len(set(q["wrong"])), 3, sid)
                    self.assertNotIn(q["answer"], q["wrong"], sid)
                    self.assertIn(stop.get("art", ""), ("", "o", "a", "os", "as"), sid)
                    self.assertIn(stop["icon"], icons | route_icons, sid)
                    self.assertTrue(stop["scene"] and stop["short"] and stop["name"], sid)
                    if stop.get("pal"):
                        self.assertIn(stop["pal"], PALS, sid)

    def test_every_pal_helps_or_says_it_is_company(self):
        met = [s["pal"] for s in STOPS if s.get("pal")]
        self.assertEqual(len(met), len(set(met)), "cada companheiro entra uma vez")
        for slug in met:
            self.assertIn(slug, PALS)
        for stop in STOPS:
            if stop.get("pal"):
                self.assertTrue(stop["pal_line"], stop["id"])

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

    def stored(self, walk_id):
        return json.loads(self.query("SELECT data FROM path_walks WHERE id=?", (walk_id,))[0][0])

    def answers(self, walk_id):
        """As respostas certas, tiradas do servidor pela mesma semente guardada no banco (o navegador não as tem)."""
        with self.app.test_request_context():
            return caminho.build_walk(self.stored(walk_id))

    def walk(self, client, grade="good", mistakes=(), body=None, between=None):
        """Joga a caminhada inteira como o navegador jogaria. Devolve a resposta da chegada."""
        start = self.post(client, "/caminho/iniciar", {"mode": "walk", **(body or {})}).get_json()
        self.assertTrue(start["ok"], start)
        steps = self.answers(start["walk"])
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
            if between:
                between(i)
        self.last_walk = start["walk"]
        return self.post(client, "/caminho/chegar", {"walk": start["walk"]}).get_json()

    def at_stop(self, index, last_day="2026-03-01"):
        self.write("INSERT INTO path_progress(user_id, route, stop_index, last_day) VALUES(1,'galileia',?,?) "
                   "ON CONFLICT(user_id, route) DO UPDATE SET stop_index=excluded.stop_index, last_day=excluded.last_day",
                   (index, last_day))

    # ───── página ─────

    def test_visitor_page_invites_to_the_first_step_without_answers(self):
        html = self.visitor.get("/praticar").get_data(as_text=True)
        self.assertIn("Atravesse a Galileia, um versículo por dia.", html)
        self.assertIn("Dar o primeiro passo", html)
        self.assertIn("sem criar conta", html)
        data = page_data(html)
        self.assertIsNone(data["state"])
        self.assertEqual(len(data["stops"]), len(STOPS))
        self.assertEqual(len(data["routes"]), len(ROUTES))
        self.assertIn(f"{len(STOPS)} paradas no caminho", html)
        # o que é público de propósito (cenas, nomes, rotas, referências) pode coincidir com uma resposta
        public = json.dumps({"stops": data["stops"], "routes": data["routes"]}, ensure_ascii=False)
        visible = re.sub(r'<script type="application/json" id="cw-data">.*?</script>', "", html, flags=re.S)
        for stop in STOPS:     # nada de pergunta ou erros na página
            answer = stop["question"]["answer"]
            if answer not in public and answer not in journey.verse_by_reference(*stop["ref"])["reference"]:
                self.assertNotIn(answer, visible, stop["id"])
            blob = json.dumps(next(p for p in data["stops"] if p["id"] == stop["id"]), ensure_ascii=False)
            for wrong in stop["wrong"]:
                if not re.search(rf"\b{re.escape(wrong)}\b", stop["scene"] + " " + stop["name"]):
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
        self.assertIn("Faltam 10 paradas até Jerusalém.", html)
        self.assertIn(f"Parada 3 de {len(STOPS)}", html)
        self.assertIn('data-mood="day"', html)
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

    def test_static_files_carry_their_version_without_a_commit(self):
        """No computador (sem RENDER_GIT_COMMIT), o endereço muda quando o arquivo muda: o service worker não fica
        com o praticar.js velho. O cache longo continua só para a publicação."""
        self.assertNotIn("RENDER_GIT_COMMIT", os.environ)
        html = self.visitor.get("/praticar").get_data(as_text=True)
        import hashlib
        stamp = hashlib.sha256((ROOT / "static" / "praticar.js").read_bytes()).hexdigest()[:12]
        self.assertIn(f"praticar.js?v={stamp}", html)
        with self.visitor.get(f"/static/praticar.js?v={stamp}") as res:
            self.assertNotIn("immutable", res.headers.get("Cache-Control", ""))
        self.assertIn('data-static="/static/"', html)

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
        # a caminhada de um visitante não vale para outra pessoa
        self.assertEqual(self.post(self.user, "/caminho/passo", {"walk": start["walk"], "step": 2, "answer": "Lucas"}).status_code, 409)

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

    def test_walk_state_lives_in_the_database_not_in_the_cookie(self):
        """Um pedido paralelo que regrava a sessão com uma cópia velha (prefetch, outra aba) não apaga a caminhada."""
        def clobber(i):
            with self.user.session_transaction() as session:
                session["caminho"] = {"w": "velha", "marks": {}}
                session.pop("caminho_last", None)
        out = self.walk(self.user, between=clobber)
        self.assertTrue(out["ok"], out)
        self.assertEqual(out["reached"], 0)
        self.assertEqual(self.query("SELECT count(*) FROM path_walks WHERE user_id=1"), [(1,)])
        self.assertGreaterEqual(len(self.last_walk), 24)

    def test_arrival_can_be_asked_again_without_counting_twice(self):
        out = self.walk(self.user)
        again = self.post(self.user, "/caminho/chegar", {"walk": self.last_walk}).get_json()
        self.assertTrue(again["ok"])
        self.assertTrue(again["again"])
        self.assertEqual((again["stop"], again["stone"], again["share"]), (out["stop"], out["stone"], out["share"]))
        self.assertEqual(self.query("SELECT count(*) FROM journey_events WHERE kind='caminho'"), [(1,)])
        self.assertEqual(self.query("SELECT stop_index FROM path_progress"), [(0,)])
        # o visitante também
        guest = self.walk(self.visitor)
        self.assertTrue(self.post(self.visitor, "/caminho/chegar", {"walk": self.last_walk}).get_json()["again"])
        self.assertEqual(guest["reached"], 0)

    def test_arrival_already_made_in_another_tab_still_shows_the_arrival(self):
        first = self.post(self.user, "/caminho/iniciar", {"mode": "walk"}).get_json()
        out = self.walk(self.user)              # outra aba chegou primeiro
        self.assertTrue(out["ok"])
        steps = self.answers(first["walk"])
        walk = self.stored(first["walk"])
        walk["marks"] = {str(i): 1 for i, s in enumerate(steps) if s["k"] in caminho.SCORED}
        self.write("UPDATE path_walks SET data=? WHERE id=?", (json.dumps(walk), first["walk"]))
        late = self.post(self.user, "/caminho/chegar", {"walk": first["walk"]}).get_json()
        self.assertTrue(late["ok"])
        self.assertTrue(late["again"])
        self.assertEqual((late["stop"], late["xp"]), ("nazare", 0))
        self.assertEqual(self.query("SELECT count(*) FROM journey_events WHERE kind='caminho'"), [(1,)])

    def test_old_walks_are_cleaned(self):
        self.write("INSERT INTO path_walks(id, user_id, day, data, updated) VALUES('velha-velha', 1, '2026-01-01', '{}', 0)")
        self.post(self.user, "/caminho/iniciar", {"mode": "walk"})
        self.assertEqual(self.query("SELECT count(*) FROM path_walks WHERE id='velha-velha'"), [(0,)])
        start = self.post(self.user, "/caminho/iniciar", {"mode": "walk"}).get_json()
        self.day += timedelta(days=1)          # o dia virou: a caminhada de ontem não chega mais
        self.assertEqual(self.post(self.user, "/caminho/chegar", {"walk": start["walk"]}).status_code, 409)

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
        self.assertEqual(self.post(self.user, "/caminho/importar", {"reached": len(STOPS) + 5}).status_code, 400)
        self.assertEqual(self.post(self.visitor, "/caminho/importar", {"reached": 1}).status_code, 302)

    def test_visitor_cannot_claim_impossible_progress(self):
        self.assertEqual(self.post(self.visitor, "/caminho/iniciar", {"mode": "walk", "reached": len(STOPS)}).status_code, 400)
        self.assertEqual(self.post(self.visitor, "/caminho/iniciar", {"mode": "voar"}).status_code, 400)
        # pedras de paradas ainda não alcançadas são ignoradas
        out = self.post(self.visitor, "/caminho/iniciar", {"mode": "polish", "reached": 0, "due": [{"stop": "jerusalem", "box": 2}]}).get_json()
        self.assertEqual(out["reason"], "limpas")

    # ───── rotas em sequência ─────

    def test_last_stop_of_a_route_celebrates_and_points_to_the_next(self):
        self.at_stop(11)
        out = self.walk(self.user)
        self.assertEqual((out["stop"], out["reached"], out["route"]), ("jerusalem", 12, "galileia"))
        if len(ROUTES) > 1:
            self.assertEqual(out["finale"]["name"], "O Caminho da Galileia")
            self.assertEqual(out["finale"]["next"]["name"], ROUTES[1]["name"])
            self.assertEqual(out["next"], STOPS[13]["name"])
            self.assertIn("Terminei O Caminho da Galileia", out["share"]["title"])
            self.assertEqual(out["pal"]["slug"], "jumentinho")
            self.assertTrue(out["pal"]["company"])
            html = self.user.get("/praticar").get_data(as_text=True)
            self.assertIn("Você chegou a Jerusalém.", html)
            self.assertIn(f"Amanhã começa {ROUTES[1]['name']}", html)
            self.assertIn('aria-current="step"', html)

    def test_next_walk_opens_the_next_route(self):
        if len(ROUTES) < 2:
            self.skipTest("só uma rota carregada")
        second = ROUTES[1]
        self.at_stop(12, "2026-03-09")
        html = self.user.get("/praticar").get_data(as_text=True)
        self.assertIn(f"Hoje começa {second['name']}", html)
        self.assertIn("Começar a nova rota", html)
        self.assertIn(f'data-mood="{second["mood"]}"', html)       # o mapa já mostra a rota nova
        self.assertIn(f"<h2 id=\"cw-map-title\">{second['name']}</h2>", html)
        start = self.post(self.user, "/caminho/iniciar", {"mode": "walk"}).get_json()
        self.assertEqual(start["route"], second["id"])
        self.assertEqual(start["steps"][0]["k"], "route")
        self.assertEqual(start["steps"][0]["name"], second["name"])
        self.assertEqual(start["steps"][0]["intro"], caminho_routes.ROUTES[1]["intro"])
        self.assertEqual(start["dest"], STOPS[13]["name"])
        out = self.walk(self.user)
        self.assertEqual((out["reached"], out["stop"], out["route"]), (13, STOPS[13]["id"], second["id"]))
        self.assertEqual(self.query("SELECT stop_index FROM path_progress WHERE user_id=1"), [(13,)])
        verse = journey.verse_by_reference(*STOPS[13]["ref"])["id"]
        self.assertIn(verse, dict(self.query("SELECT verse_id, box FROM memo_cards WHERE user_id=1")))
        html = self.user.get("/praticar").get_data(as_text=True)
        self.assertIn(f"Parada 14 de {len(STOPS)}", html)
        self.assertIn('<li class="done"', html)
        # a pedra antiga da Galileia continua no polimento
        self.day += timedelta(days=1)
        later = self.post(self.user, "/caminho/iniciar", {"mode": "walk"}).get_json()
        self.assertNotEqual(later["steps"][0]["k"], "route")

    def test_visitor_crosses_routes_with_the_global_index(self):
        out = self.walk(self.visitor, body={"reached": 12})
        self.assertEqual(out["reached"], 13)
        self.assertEqual(out["route"], ROUTES[1]["id"] if len(ROUTES) > 1 else "galileia")
        self.assertEqual(self.post(self.visitor, "/caminho/iniciar", {"mode": "walk", "reached": len(STOPS)}).status_code, 400)

    def test_import_keeps_the_global_index(self):
        reached = min(20, LAST)
        res = self.post(self.user, "/caminho/importar", {"reached": reached, "days": [], "stones": {STOPS[reached]["id"]: {"box": 2}}}).get_json()
        self.assertEqual((res["imported"], res["reached"]), (True, reached))
        self.assertEqual(self.query("SELECT count(*) FROM memo_cards WHERE user_id=1"), [(reached + 1,)])
        self.assertEqual(self.query("SELECT stop_index FROM path_progress WHERE user_id=1"), [(reached,)])
        self.assertEqual(self.post(self.user, "/caminho/importar", {"reached": len(STOPS)}).status_code, 400)

    def test_new_companions_really_help(self):
        pals = {s["pal"]: i for i, s in enumerate(STOPS) if s.get("pal")}

        def start_after(slug):
            self.at_stop(pals[slug])
            out = self.post(self.user, "/caminho/iniciar", {"mode": "walk"}).get_json()
            return out, {s["k"]: s for s in out["steps"]}

        if "corca" in pals:
            out, steps = start_after("corca")
            self.assertEqual(len(steps["gap"]["options"]), 3)
            self.assertTrue(steps["gap"]["fewer"])
        if "cordeiro" in pals:
            out, steps = start_after("cordeiro")
            self.assertEqual(steps["build"]["given"], 1)
        if "leao" in pals:
            out, steps = start_after("leao")
            self.assertEqual(steps["recall"]["shown"], 2)
        if "camelo" in pals:
            out, steps = start_after("camelo")
            self.assertEqual(steps["flash"]["seconds"], 30)
        if "formiga" in pals:
            out, steps = start_after("formiga")
            self.assertEqual(steps["flash"]["need"], 2)
            walk_id = out["walk"]
            index = [s["k"] for s in out["steps"]].index("flash")
            answers = self.answers(walk_id)[index]["_answers"]
            for j in range(2):
                self.post(self.user, "/caminho/passo", {"walk": walk_id, "step": index, "item": j, "answer": answers[j]})
            self.assertTrue(self.post(self.user, "/caminho/passo", {"walk": walk_id, "step": index, "done": True}).get_json()["ok"])
        if "boi" in pals:
            out, steps = start_after("boi")
            self.assertEqual(steps["build"]["tolerance"], 2)
            index = [s["k"] for s in out["steps"]].index("build")
            answer = self.answers(out["walk"])[index]["_answer"]
            res = self.post(self.user, "/caminho/passo", {"walk": out["walk"], "step": index, "answer": answer, "errors": 2}).get_json()
            self.assertTrue(res["ok"])
        # antes deles, nada disso
        self.at_stop(0)
        steps = {s["k"]: s for s in self.post(self.user, "/caminho/iniciar", {"mode": "walk"}).get_json()["steps"]}
        self.assertEqual(len(steps["gap"]["options"]), 4)
        self.assertNotIn("given", steps["build"])
        self.assertEqual(steps["build"]["tolerance"], 1)
        self.assertEqual((steps["flash"]["seconds"], steps["flash"]["need"]), (20, 3))

    def test_route_end(self):
        self.at_stop(LAST)
        out = self.post(self.user, "/caminho/iniciar", {"mode": "walk"}).get_json()
        self.assertEqual(out["reason"], "fim")
        html = self.user.get("/praticar").get_data(as_text=True)
        self.assertIn(f"Você chegou {caminho.at(STOPS[LAST], 'a')}.", html)
        self.assertIn("O caminho inteiro terminou", html)
