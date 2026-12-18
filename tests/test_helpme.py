"""“O que estou passando”: triagem de risco, escolha do tema, plano pronto, plano da IA validado e limites."""
import json
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import MagicMock, patch

import helpme
import helpme_content as content
import plans as helpme_plans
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
        self.subscribe(1)

    def subscribe(self, user_id, plan="essencial"):
        """Assinatura paga vigente (mesmo formato do test_plans)."""
        now = int(time.time())
        with self.app.app_context():
            db = get_db()
            with db:
                db.execute("""INSERT INTO billing_orders(id,user_id,created,offer_revision,payload,livemode,state,customer,subscription,sub_status,plan)
                              VALUES(?,?,?,?,?,0,'complete','cus_1',?,'active',?)""", (f"o{user_id}", user_id, now - 100, 1, "{}", f"sub_{user_id}", plan))
                db.execute("INSERT INTO billing_invoices(invoice,order_id,charge,amount,period_end) VALUES(?,?,?,?,?)",
                           (f"in_{user_id}", f"o{user_id}", f"ch_{user_id}", 2999, now + 20 * 86400))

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

    def test_ai_needs_a_paid_plan_and_is_limited_per_period_by_tier(self):
        with patch("helpme.requests.post", return_value=self.ai_reply(self.GOOD)) as post:
            self.ask(self.other, "ansioso", ai="1")                     # conta gratuita: plano pronto, sem chamar a IA
            self.ask(self.visitor, "ansioso", ai="1")
            post.assert_not_called()
            self.assertEqual(self.plans()[-1]["source"], "curated")
            for _ in range(helpme_plans.BASE_PLAN_AI + 2):
                self.ask(self.user, "ansioso", ai="1")
            self.assertEqual(post.call_count, helpme_plans.BASE_PLAN_AI)   # Essencial: 4 por período
            self.subscribe(2, "plus")
            for _ in range(12):
                self.ask(self.other, "ansioso", ai="1")
            self.assertEqual(post.call_count, helpme_plans.BASE_PLAN_AI + helpme_plans.TIER_PLAN_AI["plus"])
        page = self.user.get("/momento").get_data(as_text=True)
        self.assertIn("0 de 4 no plano Essencial", page)
        free = self.client(None)
        self.assertNotIn("Montar sob medida", free.get("/momento").get_data(as_text=True))

    def test_free_account_sees_the_offer_and_not_the_ai_switch(self):
        with self.app.app_context():
            get_db().execute("DELETE FROM billing_invoices")
            get_db().commit()
        page = self.user.get("/momento").get_data(as_text=True)
        self.assertNotIn('name="ai"', page)
        self.assertIn("Ver planos", page)

    def test_admin_limit_per_tier_is_respected(self):
        with self.app.app_context():
            db = get_db()
            with db:
                db.execute("UPDATE billing_plan_meta SET plan_ai=1")
        with patch("helpme.requests.post", return_value=self.ai_reply(self.GOOD)) as post:
            self.ask(self.user, "ansioso", ai="1")
            self.ask(self.user, "ansioso", ai="1")
        self.assertEqual(post.call_count, 1)

    def test_choices_shape_the_request_and_a_seven_day_plan_is_rich(self):
        seven = {"title": "Uma semana de fôlego", "subtitle": "Do cansaço ao descanso", "intro": "Você está carregando muito.",
                 "cover": "campo", "anchor": {"ref": "Mateus 11:28", "why": "Um convite para quem está cansado."},
                 "closing": "Que o descanso de Deus fique com você.", "trail": "paz-para-a-mente",
                 "days": [{"title": f"Passo {n}", "focus": "Pausa", "refs": ["Salmos 23:2", f"Salmos 23:{n}", "Isaías 40:31"],
                           "context": "Um salmo de Davi.", "reflection": "Reflexão.", "prayer": "Senhor. Amém.",
                           "question": "O que me cansa?", "step": "Dormir cedo."} for n in range(1, 8)]}
        with patch("helpme.requests.post", return_value=self.ai_reply(seven)) as post:
            url = self.ask(self.user, "estou exausto", ai="1", dias="7", tempo="15", foco="agir", para="alguem", jeito="fundo").headers["Location"]
        payload = post.call_args.kwargs["json"]
        brief = payload["messages"][1]["content"]
        for piece in ("Dias: 7", "15 minutos", "saber o que fazer", "ir mais fundo", "intercessão", "paz-para-a-mente"):
            self.assertIn(piece, brief)
        self.assertEqual(payload["max_completion_tokens"], 900 + 520 * 7)
        page = self.user.get(url).get_data(as_text=True)
        self.assertEqual(page.count('class="card mo-day'), 7)
        for piece in ("Uma semana de fôlego", "Do cansaço ao descanso", "Feito para orar por alguém", "cerca de 15 min por dia",
                      "Venham a mim", "Guardar de memória", "mo-cover--campo", "Aquietem-se", "Um salmo de Davi"):
            self.assertIn(piece, page)
        stored = json.loads(self.plans()[-1]["plan"])
        self.assertEqual([len(d["refs"]) for d in stored["days"]], [3, 1, 1, 1, 1, 1, 1])   # repetidas saem; o dia fica com uma

    def test_answers_go_to_the_notebook_and_the_end_awards_once(self):
        url = self.ask(self.user, "ansioso").headers["Location"]
        plan_id = int(url.rsplit("/", 1)[1])
        self.user.post(f"{url}/resposta/1", data={"csrf_token": "tok", "answer": "A prova de amanhã."})
        self.assertIn("A prova de amanhã.", self.user.get(url).get_data(as_text=True))
        page = self.user.post(f"{url}/caderno", data={"csrf_token": "tok"}).headers["Location"]
        self.assertIn("/caderno/p/", page)
        self.assertEqual(self.user.post(f"{url}/caderno", data={"csrf_token": "tok"}).headers["Location"], page)   # só uma página
        self.user.post(f"{url}/resposta/2", data={"csrf_token": "tok", "answer": "Duas coisas pequenas."})
        notebook_page = self.user.get(page).get_data(as_text=True)
        for piece in ("Quando a cabeça não para", "A prova de amanhã.", "Duas coisas pequenas.", "Não andem ansiosos"):
            self.assertIn(piece, notebook_page)
        for day in (1, 2, 3, 3):
            response = self.user.post(f"{url}/dia/{day}", data={"csrf_token": "tok"})
        self.assertTrue(response.headers["Location"].endswith("#fim"))
        with self.app.app_context():
            ends = get_db().execute("SELECT ref, xp FROM journey_events WHERE kind='momento_fim'").fetchall()
        self.assertEqual([tuple(e) for e in ends], [(str(plan_id), 30)])
        self.assertIn("Você chegou ao fim", self.user.get(url).get_data(as_text=True))
        self.assertIsNotNone(self.plans()[0]["finished_at"])

    def test_share_link_shows_the_plan_without_answers_and_can_be_turned_off(self):
        url = self.ask(self.user, "ansioso").headers["Location"]
        self.user.post(f"{url}/resposta/1", data={"csrf_token": "tok", "answer": "meu segredo"})
        self.assertEqual(self.other.post(f"{url}/link", data={"csrf_token": "tok"}).status_code, 404)
        card = self.user.post(f"{url}/link", data={"csrf_token": "tok"}).get_json()
        self.assertTrue(card["url"].startswith("/momento/v/"))
        self.assertEqual(card["title"], "Quando a cabeça não para")
        public = self.visitor.get(card["url"]).get_data(as_text=True)
        self.assertIn("Quando a cabeça não para", public)
        self.assertNotIn("meu segredo", public)
        self.assertNotIn("Marcar dia", public)
        self.assertIn("Montar o meu", public)
        self.assertEqual(self.user.post(f"{url}/link", data={"csrf_token": "tok"}).get_json()["url"], card["url"])
        self.assertIn("Desligar link", self.user.get(url).get_data(as_text=True))
        self.user.post(f"{url}/link/desligar", data={"csrf_token": "tok"})
        self.assertEqual(self.visitor.get(card["url"]).status_code, 404)
        self.assertNotIn("Desligar link", self.user.get(url).get_data(as_text=True))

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

    def test_shared_plans_can_be_cited_in_chat(self):
        import cite
        url = self.ask(self.user, "ansioso").headers["Location"]
        with self.app.test_request_context():
            db = get_db()
            user = db.execute("SELECT * FROM users WHERE id=1").fetchone()
            self.assertEqual(cite._plans(db, user, ""), [])                   # sem link de leitura, não aparece
        card = self.user.post(f"{url}/link", data={"csrf_token": "tok"}).get_json()
        with self.app.test_request_context():
            db = get_db()
            user = db.execute("SELECT * FROM users WHERE id=1").fetchone()
            items = cite._plans(db, user, "cabeça")
        self.assertEqual([(i["kind"], i["url"]) for i in items], [("planos", card["url"])])
