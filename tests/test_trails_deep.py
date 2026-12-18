"""Trilhas profundas: conteúdo conferido contra a Bíblia do site, páginas da lição e eventos de cursos."""
import copy
import json
import pathlib
import tempfile
from datetime import date
from unittest import TestCase
from unittest.mock import patch

import achievements
import trails_deep
from app import create_app
from core import get_db
from reading_plans import FAMILY_NAMES, PLANS


class DeepContentTest(TestCase):
    def test_every_deep_trail_passes_the_checker(self):
        files = sorted(trails_deep.DIR.glob("*.json"))
        self.assertTrue(files)
        for path in files:
            data = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(trails_deep.check(data), [], path.stem)
            self.assertIn(data["slug"], PLANS)
            self.assertIn(data["family"], FAMILY_NAMES)

    def test_checker_catches_invented_reference_and_misquote(self):
        data = json.loads((trails_deep.DIR / "perdidos-e-achados.json").read_text(encoding="utf-8"))
        broken = copy.deepcopy(data)
        broken["lessons"][0]["conexoes"][0]["ref"] = ["MAT", 99, 1, 2]
        self.assertTrue(any("MAT" in p or "99" in p for p in trails_deep.check(broken)))
        broken = copy.deepcopy(data)
        broken["lessons"][2]["ensinamento"][0] += ' Jesus disse: "quem não trabalha não come aos domingos".'
        self.assertTrue(trails_deep.check(broken))
        broken = copy.deepcopy(data)
        broken["lessons"][1]["curiosidade"]["tag"] = "certeza"
        self.assertTrue(trails_deep.check(broken))

    def test_checker_holds_quotes_to_the_verse_they_are_attributed_to(self):
        data = json.loads((trails_deep.DIR / "perdidos-e-achados.json").read_text(encoding="utf-8"))
        # A frase existe em Lucas 15, mas a lição a atribui a um salmo: era o erro do piloto pago.
        broken = copy.deepcopy(data)
        broken["lessons"][0]["ensinamento"][0] += ' Como diz o salmo, "Alegrem-se comigo, porque encontrei a minha ovelha" (Sl 69:9).'
        self.assertTrue(any("atribuída" in p for p in trails_deep.check(broken)))
        broken = copy.deepcopy(data)
        broken["lessons"][0]["contexto"] += " Veja também Salmo 999:1."
        self.assertTrue(any("não existe" in p for p in trails_deep.check(broken)))
        broken = copy.deepcopy(data)
        broken["lessons"][0]["ensinamento"][0] += ' O pastor "a coloca sobre os ombros, alegrando-se" (15:4).'
        self.assertTrue(any("atribuída" in p for p in trails_deep.check(broken)))
        broken = copy.deepcopy(data)
        broken["lessons"][0]["frase"] = "Haverá mais alegria no céu por um pecador que se arrepende (Lc 15:5)"
        self.assertTrue(any("frase reproduz" in p for p in trails_deep.check(broken)))
        broken = copy.deepcopy(data)
        broken["lessons"][0]["frase"] = "Deus procura — sempre (Lc 15:4)"
        self.assertTrue(any("travessão" in p for p in trails_deep.check(broken)))


class DeepPagesTest(TestCase):
    def setUp(self):
        self.dir = pathlib.Path(tempfile.mkdtemp())
        self.app = create_app({"TESTING": True, "SECRET_KEY": "x" * 40, "DATABASE": self.dir / "t.sqlite3",
                               "APP_DATA_DIR": str(self.dir), "OWNER_GOOGLE_SUB": "dono"})
        with self.app.app_context():
            db = get_db()
            with db:
                db.execute("INSERT INTO users(google_sub,email,name,phone_e164) VALUES('ana','ana@example.invalid','Ana','+5511987654310')")
        self.c = self.app.test_client()
        self.day = date(2026, 3, 10)
        self.enterContext(patch("journey.today", side_effect=lambda: self.day))

    def test_lesson_page_shows_the_rich_parts_and_verse_text(self):
        html = self.c.get("/trilhas/perdidos-e-achados/dia/3").get_data(as_text=True)
        for part in ("O que a passagem ensina", "Conexões na Bíblia", "Curiosidade", "Consenso entre estudiosos",
                     "Para conversar em grupo", "Oração", "Como este conteúdo foi feito", "splanchnízomai"):
            self.assertIn(part, html)
        self.assertIn("Certamente terei misericórdia dele", html)     # Jeremias 31:20, vindo da Bíblia do site
        self.assertIn("categoria=conteudo", html)

    def test_index_filters_by_family(self):
        html = self.c.get("/trilhas?familia=parabolas").get_data(as_text=True)
        self.assertIn("A ovelha, a moeda e o filho", html)
        self.assertNotIn("Aquietem-se", html)
        self.assertIn("Estudo profundo", self.c.get("/trilhas").get_data(as_text=True))

    def test_course_events_count_for_the_day_and_unlock_achievements(self):
        c = self.c
        with c.session_transaction() as s:
            s["_csrf"], s["user_id"] = "tok", 1
        with self.app.test_request_context():
            from flask import g
            db = get_db()
            g.user = db.execute("SELECT * FROM users WHERE id=1").fetchone()
            achievements.emit(db, 1, "aula_concluida", {"course_id": 7, "lesson_id": 1})
            achievements.emit(db, 1, "aula_concluida", {"course_id": 7, "lesson_id": 1})      # repetido não conta de novo
            achievements.emit(db, 1, "curso_concluido", {"course_id": 7, "group_id": 3, "lessons": 1})
            rows = db.execute("SELECT kind, ref FROM journey_events WHERE user_id=1 ORDER BY kind").fetchall()
            self.assertEqual([tuple(r) for r in rows], [("aula", "7:1"), ("curso_done", "7")])
            have = {r[0] for r in db.execute("SELECT slug FROM user_achievements WHERE user_id=1")}
        self.assertTrue({"primeira-aula", "curso-concluido"} <= have)


class BatchToolTest(TestCase):
    def test_requests_carry_real_verse_text_and_refuse_bad_references(self):
        import sys
        sys.path.insert(0, "tools")
        import trilhas_lote as lote
        pilot = json.loads(lote.PILOT.read_text(encoding="utf-8"))
        outline = {"slug": "teste", "title": "Teste", "family": "parabolas",
                   "licoes": [{"titulo": "A ovelha", "passagem": ["LUK", 15, 1, 7], "apoio": [], "foco": "x"}]}
        request = lote._lesson_request(outline, 0, outline["licoes"][0])
        self.assertEqual(request["params"]["model"], "claude-sonnet-5-5")
        self.assertIn("Qual de vocês", request["params"]["messages"][0]["content"])
        review = lote._review_request("teste", 0, pilot["lessons"][0])
        self.assertEqual(review["params"]["model"], "claude-sonnet-5-5")
        self.assertEqual(review["params"]["output_config"]["format"]["type"], "json_schema")
        # O crítico recebe o texto real de cada conexão.
        self.assertIn("Buscarei a que estava perdida", review["params"]["messages"][0]["content"])
        with self.assertRaises(ValueError):
            lote._text_of("LUK", 99, 1, 2)


class _Result:
    def __init__(self, custom_id, payload, model="claude-sonnet-5-5"):
        from types import SimpleNamespace as NS
        usage = NS(input_tokens=10000, output_tokens=3000, cache_read_input_tokens=0, cache_creation_input_tokens=0)
        message = NS(model=model, usage=usage, stop_reason="end_turn",
                     content=[NS(type="text", text=json.dumps(payload, ensure_ascii=False))])
        self.custom_id = custom_id
        self.result = NS(type="succeeded", message=message)


class _FakeBatches:
    """Faz o papel da API de lotes: cada pedido é respondido pela função `answer`."""
    def __init__(self, answer):
        self.answer, self.sent, self.store = answer, [], {}

    def create(self, requests):
        from types import SimpleNamespace as NS
        batch_id = f"lote{len(self.sent)}"
        self.sent.append(requests)
        self.store[batch_id] = [_Result(r["custom_id"], self.answer(r)) for r in requests]
        return NS(id=batch_id)

    def results(self, batch_id):
        return self.store[batch_id]


class GenerationLoopTest(TestCase):
    """Escrita, crítica, reescrita automática e nova crítica, sem gastar nada (API simulada)."""

    def setUp(self):
        import shutil
        import sys
        from types import SimpleNamespace as NS
        sys.path.insert(0, "tools")
        import trilhas_lote as lote
        self.lote = lote
        work = pathlib.Path(tempfile.mkdtemp())
        (work / "roteiros").mkdir()
        pilot = json.loads(lote.PILOT.read_text(encoding="utf-8"))
        self.good = pilot["lessons"][0]
        outline = {"slug": "teste", "title": "Teste", "family": "parabolas", "category": "jesus", "icon": "book",
                   "colors": ["#111111", "#222222", "#333333"], "cover": "ovelha", "description": "d", "need": "n",
                   "introducao": "i", "levar": ["a"], "licoes": [{k: self.good[k] for k in ("titulo", "passagem", "apoio", "chave")} | {"foco": "f"}]}
        (work / "roteiros" / "teste.json").write_text(json.dumps(outline, ensure_ascii=False), encoding="utf-8")
        self.enterContext(patch.object(lote, "WORK", work))
        self.work = work
        self.reviews = []

        def answer(request):
            kind = request["custom_id"].split("__")[0]
            if kind == "escrever":
                bad = copy.deepcopy(self.good)
                bad["ensinamento"][0] += ' "Alegrem-se comigo, porque encontrei a minha ovelha" (Sl 69:9).'
                return bad
            if kind == "reescrever":
                self.rewrite_prompt = request["params"]["messages"][0]["content"]
                return copy.deepcopy(self.good)
            self.reviews.append(request)
            return {"nota": 4, "problemas": [{"texto": "vírgula antes da citação", "gravidade": "leve"}],
                    "sugestoes": [], "conexoes": []}
        self.batches = _FakeBatches(answer)
        self.client = NS(messages=NS(batches=self.batches))
        self.addCleanup(shutil.rmtree, work, True)

    def _run(self):
        self.lote._submit(self.client, self.lote.build_write_requests(["teste"]), "escrever", {}, 20)
        done = 0
        while done < len(self.batches.sent):
            self.lote.receive(self.client, f"lote{done}", 20)
            done += 1

    def test_checker_problem_is_rewritten_and_rechecked(self):
        self._run()
        kinds = [batch[0]["custom_id"].split("__")[0] for batch in self.batches.sent]
        self.assertEqual(kinds, ["escrever", "criticar", "reescrever", "criticar"])
        self.assertIn("atribuída", self.rewrite_prompt)
        state = self.lote._state("teste")
        self.assertEqual(state["licoes"]["0"]["situacao"], "aprovada")
        self.assertEqual(trails_deep.check(json.loads((self.work / "rascunhos" / "teste.json").read_text(encoding="utf-8"))), [])
        self.assertGreater(self.lote.spent(), 0)

    def test_grave_problem_after_the_rewrite_goes_to_a_person(self):
        self.good = copy.deepcopy(self.good)
        original = self.batches.answer

        def answer(request):
            if request["custom_id"].startswith("criticar"):
                return {"nota": 3, "problemas": [{"texto": "o copo foi achado em 44:12", "gravidade": "grave"}],
                        "sugestoes": [], "conexoes": []}
            return original(request)
        self.batches.answer = answer
        self._run()
        kinds = [batch[0]["custom_id"].split("__")[0] for batch in self.batches.sent]
        self.assertEqual(kinds, ["escrever", "criticar", "reescrever", "criticar"])
        self.assertEqual(self.lote._state("teste")["licoes"]["0"]["situacao"], "revisao_humana")

    def test_spending_cap_blocks_new_batches(self):
        with self.assertRaises(SystemExit):
            self.lote._submit(self.client, self.lote.build_write_requests(["teste"]), "escrever", {}, 0.001)
        self.assertEqual(self.batches.sent, [])

    def test_null_fields_are_problems_not_crashes(self):
        lesson = copy.deepcopy(self.good)
        lesson.update(curiosidade=None, apoio=None, abertura=None, palavra_chave=None)
        problems = trails_deep.check_lesson(lesson)
        self.assertTrue(any("curiosidade" in p for p in problems))

    def test_one_malformed_lesson_does_not_sink_the_batch(self):
        self.batches.answer = lambda request: {"ensinamento": 5, "conexoes": "x"}
        self.lote._submit(self.client, self.lote.build_write_requests(["teste"]), "escrever", {}, 20)
        self.lote.receive(self.client, "lote0", 20)
        self.assertEqual(self.lote._state("teste")["licoes"]["0"]["situacao"], "falhou")

    def test_cap_during_the_cycle_parks_lessons_for_retry(self):
        self.lote._submit(self.client, self.lote.build_write_requests(["teste"]), "escrever", {}, 20)
        self.lote.receive(self.client, "lote0", 0.0001)   # o teto barra a crítica
        entry = self.lote._state("teste")["licoes"]["0"]
        self.assertEqual((entry["situacao"], entry["etapa"]), ("falhou", "criticar"))
        self.assertIn("Projeção", self.lote.projection())
