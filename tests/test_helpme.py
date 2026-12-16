"""“O que estou passando”: triagem de risco, escolha do tema, plano pronto, plano da IA validado e limites."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import MagicMock, patch

import helpme
import helpme_content as content
from app import create_app
from core import get_db
from journey import verse_by_reference


class HelpmeTest(TestCase):
    def setUp(self):
        directory = self.enterContext(TemporaryDirectory())
        self.app = create_app(dict(TESTING=True, SECRET_KEY="teste-momento", DATABASE=Path(directory) / "t.sqlite3",
                                   OPENAI_API_KEY="sk-teste"))
        helpme._hits.clear()
        with self.app.app_context():
            db = get_db()
            with db:
                for i in (1, 2):
                    db.execute("INSERT INTO users(id,google_sub,email,name,phone_e164) VALUES(?,?,?,?,?)",
                               (i, f"s{i}", f"u{i}@example.invalid", f"Pessoa {i}", f"+55119876543{i}0"))
        self.user, self.other, self.visitor = self.client(1), self.client(2), self.client(None)

    def client(self, user_id):
        client = self.app.test_client()
        with client.session_transaction() as session:
            if user_id:
                session["user_id"] = user_id
            session["_csrf"] = "tok"
        return client

    def ask(self, client, sentence, **extra):
        return client.post("/momento", data={"csrf_token": "tok", "sentence": sentence, **extra})

    def plans(self):
        with self.app.app_context():
            return [dict(r) for r in get_db().execute("SELECT * FROM help_plans")]

    def ai_reply(self, plan):
        reply = MagicMock()
        reply.json.return_value = {"choices": [{"message": {"content": json.dumps(plan)}}], "usage": {"prompt_tokens": 300, "completion_tokens": 500}}
        reply.raise_for_status.return_value = None
        return reply

    GOOD = {"title": "Dias de calma", "intro": "Três dias para respirar.", "days": [
        {"title": f"Dia {n}", "refs": ["Filipenses 4:6", "Salmos 23:1"], "reflection": "Uma reflexão.", "prayer": "Senhor, ajuda-me. Amém.",
         "question": "Como estou?", "step": "Respire."} for n in (1, 2, 3)]}

    # ── conteúdo ──
    def test_every_curated_passage_exists_and_each_theme_has_three_days(self):
        for slug, title, intro, words, days in content.THEMES:
            self.assertEqual(len(days), 3, slug)
            for _title, refs, reflection, prayer, question, step in days:
                self.assertEqual(len(refs), 2)
                self.assertTrue(prayer.endswith("Amém."), (slug, prayer))
                for ref in refs:
                    self.assertIsNotNone(verse_by_reference(*ref), (slug, ref))

    def test_theme_is_picked_from_the_sentence_and_defaults_to_peace(self):
        cases = {"Estou ansioso com a entrevista": "ansiedade", "perdi meu pai e sinto muita saudade": "tristeza",
                 "estou exausto do trabalho": "cansaco", "tenho medo de perder tudo": "medo",
                 "briguei com minha irmã e estou com raiva": "magoa", "estou desempregado e com dívidas": "trabalho",
                 "me sinto sozinho": "solidao", "tenho dúvida se Deus existe": "duvida", "quero agradecer": "gratidao",
                 "bom dia": "paz"}
        for sentence, slug in cases.items():
            self.assertEqual(helpme.pick_theme(sentence), slug, sentence)

    # ── risco ──
    def test_risk_sentences_get_care_and_phones_never_a_plan_nor_an_ai_call(self):
        for sentence in ("Eu quero morrer", "estou pensando em me matar", "penso em me machucar", "não quero mais viver",
                         "tenho pensamentos de suicídio"):
            with patch("helpme.requests.post") as post:
                page = self.ask(self.user, sentence, ai="1").get_data(as_text=True)
                post.assert_not_called()
            self.assertIn("188", page)
            self.assertIn("192", page)
            self.assertNotIn("Dia 1", page)
        self.assertEqual(self.plans(), [])
        abuse = self.ask(self.visitor, "meu marido me bate e tenho medo").get_data(as_text=True)
        self.assertIn("180", abuse)
        self.assertIn("100", abuse)

    # ── plano pronto ──
    def test_visitor_gets_a_plan_without_storing_anything(self):
        page = self.ask(self.visitor, "Estou ansioso com uma entrevista").get_data(as_text=True)
        self.assertIn("Quando a cabeça não para", page)
        self.assertIn("Não andem ansiosos", page)             # texto lido da Bíblia do site
        self.assertIn("188", page)
        self.assertEqual(self.plans(), [])

    def test_theme_buttons_work_for_visitors(self):
        for slug, title, *_ in content.THEMES:
            self.assertIn(title, self.visitor.get(f"/momento?tema={slug}").get_data(as_text=True))

    def test_signed_in_plan_is_saved_without_the_sentence_and_days_can_be_marked_once_for_points(self):
        response = self.ask(self.user, "Estou ansioso com o meu segredo especial")
        self.assertEqual(response.status_code, 303)
        row = self.plans()[0]
        self.assertNotIn("segredo", row["plan"])
        url = response.headers["Location"]
        self.assertIn("Marcar dia 1 como feito", self.user.get(url).get_data(as_text=True))
        self.user.post(f"{url}/dia/1", data={"csrf_token": "tok"})
        self.user.post(f"{url}/dia/1", data={"csrf_token": "tok"})
        self.user.post(f"{url}/dia/3", data={"csrf_token": "tok"})
        self.assertEqual(self.plans()[0]["done"], 0b101)
        with self.app.app_context():
            events = get_db().execute("SELECT kind,ref,xp FROM journey_events ORDER BY ref").fetchall()
        self.assertEqual([tuple(e) for e in events], [("momento_dia", "1:1", 10), ("momento_dia", "1:3", 10)])
        self.assertIn("Dia feito", self.user.get(url).get_data(as_text=True))

    def test_plans_are_private_and_can_be_deleted_by_the_owner_only(self):
        url = self.ask(self.user, "ansioso").headers["Location"]
        self.assertEqual(self.other.get(url).status_code, 404)
        self.assertEqual(self.other.post(f"{url}/dia/1", data={"csrf_token": "tok"}).status_code, 404)
        self.other.post(f"{url}/apagar", data={"csrf_token": "tok"})
        self.assertEqual(len(self.plans()), 1)
        self.user.post(f"{url}/apagar", data={"csrf_token": "tok"})
        self.assertEqual(self.plans(), [])
        self.assertEqual(self.visitor.get(url).status_code, 302)

    # ── IA ──
    def test_ai_plan_is_validated_stored_and_only_the_sentence_is_sent(self):
        with patch("helpme.requests.post", return_value=self.ai_reply(self.GOOD)) as post:
            response = self.ask(self.user, "ansioso com a entrevista", ai="1")
        payload = post.call_args.kwargs["json"]
        self.assertFalse(payload["store"])
        self.assertEqual((payload["model"], payload["reasoning_effort"]), ("gpt-6-luna", "none"))
        self.assertNotIn("temperature", payload)
        self.assertIn("ansioso com a entrevista", payload["messages"][1]["content"])
        self.assertNotIn("Pessoa 1", json.dumps(payload))
        row = self.plans()[0]
        self.assertEqual(row["source"], "ai")
        page = self.user.get(response.headers["Location"]).get_data(as_text=True)
        self.assertIn("Dias de calma", page)
        self.assertIn("Não andem ansiosos", page)              # versículo vindo do corpus, não da IA
        self.assertIn("inteligência artificial", page)

    def test_ai_plan_with_invented_references_or_bad_shape_falls_back_to_the_ready_plan(self):
        bad_refs = json.loads(json.dumps(self.GOOD))
        bad_refs["days"][1]["refs"] = ["Livro Inventado 3:4", "Marcos 99:99"]
        for broken in (bad_refs, {"title": "x", "days": []}, {"days": "nada"}):
            with patch("helpme.requests.post", return_value=self.ai_reply(broken)):
                response = self.ask(self.user, "ansioso", ai="1")
            self.assertEqual(self.plans()[-1]["source"], "curated")
        with patch("helpme.requests.post", side_effect=helpme.requests.ConnectionError("fora do ar")):
            self.ask(self.user, "ansioso", ai="1")
        self.assertEqual(self.plans()[-1]["source"], "curated")

    def test_ai_is_limited_per_day_and_needs_an_account(self):
        with patch("helpme.requests.post", return_value=self.ai_reply(self.GOOD)) as post:
            for _ in range(helpme.AI_PER_DAY + 2):
                self.ask(self.user, "ansioso", ai="1")
            self.assertEqual(post.call_count, helpme.AI_PER_DAY)
            self.ask(self.visitor, "ansioso", ai="1")
            self.assertEqual(post.call_count, helpme.AI_PER_DAY)

    def test_ai_script_injection_in_the_plan_is_escaped(self):
        evil = json.loads(json.dumps(self.GOOD))
        evil["title"] = "<script>alert(1)</script>"
        evil["days"][0]["prayer"] = "<img src=x onerror=alert(1)> Amém."
        with patch("helpme.requests.post", return_value=self.ai_reply(evil)):
            response = self.ask(self.user, "ansioso", ai="1")
        page = self.user.get(response.headers["Location"]).get_data(as_text=True)
        self.assertNotIn("<script>alert(1)", page)
        self.assertNotIn("<img src=x", page)

    def test_short_sentence_is_rejected_and_requests_are_rate_limited(self):
        self.assertEqual(self.ask(self.visitor, "oi").status_code, 303)
        codes = [self.ask(self.visitor, "ansioso").status_code for _ in range(24)]
        self.assertEqual(codes.count(303), 4)       # 20 permitidos viram 200 (visitante) e o resto é barrado
