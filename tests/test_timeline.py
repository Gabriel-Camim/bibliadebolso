"""Linha do tempo: texto com formatação segura, menções, temas, citar, repostar, enquete, novidades por comunidade e o sino."""
import unittest

from app import create_app
from community import _flag
from core import get_db

JSON = {"Accept": "application/json"}


class TimelineTest(unittest.TestCase):
    def setUp(self):
        import pathlib
        import tempfile
        self.dir = pathlib.Path(tempfile.mkdtemp())
        self.app = create_app({"TESTING": True, "SECRET_KEY": "x" * 40, "DATABASE": self.dir / "t.sqlite3", "APP_DATA_DIR": str(self.dir), "OWNER_GOOGLE_SUB": "dono"})
        with self.app.app_context():
            db = get_db()
            with db:
                for i, sub in enumerate(("dono", "ana", "beto"), start=1):
                    db.execute("INSERT INTO users(google_sub,email,name,phone_e164) VALUES(?,?,?,?)", (sub, f"{sub}@example.invalid", sub.title() + " Silva", f"+551198765432{i}"))
                    db.execute("INSERT INTO social_prefs(user_id,birthdate) VALUES(?,'1990-01-01')", (i,))
                    db.execute("INSERT INTO user_profiles(user_id) VALUES(?)", (i,))
                    db.execute("UPDATE user_profiles SET handle=?, display_name=?, visibility='public' WHERE user_id=?", (f"{sub}_silva", sub.title() + " Silva", i))
                db.execute("INSERT INTO community_settings(key,value) VALUES('enabled','1')")
        _flag[0] = 0.0
        self.owner, self.ana, self.beto, self.guest = (self.client(i) for i in (1, 2, 3, None))

    def client(self, uid):
        c = self.app.test_client()
        with c.session_transaction() as s:
            s["_csrf"] = "tok"
            if uid:
                s["user_id"] = uid
        return c

    def post(self, c, url, headers=None, **data):
        return c.post(url, data={"csrf_token": "tok", **data}, headers=headers or {})

    def one(self, sql, args=()):
        with self.app.app_context():
            return get_db().execute(sql, args).fetchone()

    def test_rich_text_is_escaped_and_only_known_marks_become_tags(self):
        body = "Isso é **forte** e *leve* <script>alert(1)</script>\n- um\n- dois\n> citado\n#Gratidão @beto_silva @ninguem_aqui"
        self.assertEqual(self.post(self.ana, "/comunidade/publicar", body=body, audience="publico").status_code, 303)
        page = self.guest.get("/comunidade").get_data(as_text=True)
        self.assertIn("<strong>forte</strong>", page)
        self.assertIn("<em>leve</em>", page)
        self.assertIn("<ul><li>um</li><li>dois</li></ul>", page)
        self.assertIn("<blockquote>citado</blockquote>", page)
        self.assertNotIn("<script>alert(1)</script>", page)
        self.assertIn("&lt;script&gt;", page)
        self.assertIn('href="/comunidade/tema/gratidao">#Gratidão</a>', page)
        self.assertIn('href="/comunidade/u/beto_silva">@beto_silva</a>', page)
        self.assertNotIn('href="/comunidade/u/ninguem_aqui"', page)          # menção a quem não existe não vira link

    def test_mentions_notify_and_tags_have_a_page(self):
        self.post(self.ana, "/comunidade/publicar", body="Obrigada @beto_silva pela #oração de hoje", audience="publico")
        note = self.one("SELECT kind, actor_id, ref FROM notifications WHERE user_id=3")
        self.assertEqual((note["kind"], note["actor_id"], note["ref"]), ("mencao", 2, 1))
        self.assertIn("mencionou você", self.beto.get("/comunidade/avisos").get_data(as_text=True))
        self.assertIn("Obrigada", self.beto.get("/comunidade?aba=mencoes").get_data(as_text=True))
        self.assertNotIn("Obrigada", self.owner.get("/comunidade?aba=mencoes").get_data(as_text=True))
        tag = self.guest.get("/comunidade/tema/oracao")
        self.assertEqual(tag.status_code, 200)
        self.assertIn("Obrigada", tag.get_data(as_text=True))
        self.assertEqual(self.ana.get("/comunidade/sugerir.json?q=%23ora").json["items"][0]["value"], "oração")
        self.assertEqual(self.ana.get("/comunidade/sugerir.json?q=@bet").json["items"][0]["value"], "beto_silva")
        self.assertEqual(self.guest.get("/comunidade/sugerir.json?q=@bet").status_code, 302)

    def test_mention_in_friends_only_post_does_not_reach_a_stranger(self):
        self.post(self.ana, "/comunidade/publicar", body="Só para amigos, @beto_silva", audience="amigos")
        self.assertIsNone(self.one("SELECT 1 FROM notifications WHERE user_id=3 AND kind='mencao'"))

    def test_verse_search_for_the_editor(self):
        items = self.ana.get("/comunidade/versiculos.json?q=João 3:16").json["items"]
        self.assertTrue(items and items[0]["ref"].endswith("3:16") and items[0]["id"])
        self.assertEqual(self.ana.get("/comunidade/versiculos.json?q=a").json["items"], [])
        words = self.ana.get("/comunidade/versiculos.json?q=não andem ansiosos").json["items"]
        self.assertTrue(words)
        self.assertIn("ansios", words[0]["text"].lower())

    def test_quote_and_repost(self):
        self.post(self.ana, "/comunidade/publicar", body="Original da Ana", audience="publico")
        self.assertIn("Original da Ana", self.beto.get("/comunidade?citar=1").get_data(as_text=True).split('id="publicar"')[1].split("tl-c-bar")[0])
        self.post(self.beto, "/comunidade/publicar", body="Assino embaixo", audience="publico", quote="1")
        self.assertEqual(self.one("SELECT quote_id FROM posts WHERE id=2")["quote_id"], 1)
        page = self.guest.get("/comunidade/p/2").get_data(as_text=True)
        self.assertIn('class="tl-quote"', page)
        self.assertIn("Original da Ana", page)
        self.assertEqual(self.one("SELECT kind FROM notifications WHERE user_id=2 AND actor_id=3")["kind"], "citacao")
        j = self.post(self.beto, "/comunidade/p/1/repostar", headers=JSON).json
        self.assertEqual(j, {"reposted": True, "count": 1})
        self.assertIn("Beto repostou", self.guest.get("/comunidade/u/beto_silva").get_data(as_text=True))
        self.assertEqual(self.post(self.beto, "/comunidade/p/1/repostar", headers=JSON).json, {"reposted": False, "count": 0})
        self.assertEqual(self.guest.post("/comunidade/p/1/repostar", data={"csrf_token": "tok"}).status_code, 302)

    def test_quote_of_a_post_the_viewer_cannot_see_stays_hidden(self):
        self.post(self.ana, "/comunidade/publicar", body="Segredo entre amigos", audience="eu")
        self.post(self.beto, "/comunidade/publicar", body="Tentando citar", audience="publico", quote="1")
        self.assertIsNone(self.one("SELECT quote_id FROM posts WHERE id=2")["quote_id"])
        self.assertNotIn("Segredo entre amigos", self.beto.get("/comunidade?citar=1").get_data(as_text=True))

    def test_poll_one_vote_each(self):
        self.ana.post("/comunidade/publicar", data={"csrf_token": "tok", "audience": "publico", "poll_option": ["Sábado", "Domingo", "", ""], "poll_days": "1"})
        page = self.guest.get("/comunidade").get_data(as_text=True)
        self.assertIn("Sábado", page)
        self.assertIn("entre para votar", page)
        first = self.one("SELECT id FROM poll_options ORDER BY pos LIMIT 1")["id"]
        j = self.post(self.beto, "/comunidade/p/1/votar", headers=JSON, opcao=str(first)).json
        self.assertEqual((j["voted"], j["total"], j["options"][0]["pct"]), (first, 1, 100))
        j = self.post(self.beto, "/comunidade/p/1/votar", headers=JSON, opcao=str(first + 1)).json
        self.assertEqual((j["voted"], j["total"]), (first, 1))                # o voto não muda nem dobra
        self.assertEqual(self.post(self.beto, "/comunidade/p/1/votar", opcao="9999").status_code, 404)
        with self.app.app_context():
            with get_db() as db:
                db.execute("UPDATE polls SET ends_at=1")
        self.assertEqual(self.post(self.owner, "/comunidade/p/1/votar", headers=JSON, opcao=str(first)).json["total"], 1)   # encerrada

    def test_one_option_is_not_a_poll(self):
        r = self.ana.post("/comunidade/publicar", data={"csrf_token": "tok", "poll_option": ["Só uma", ""]})
        self.assertEqual(r.status_code, 303)
        self.assertIsNone(self.one("SELECT 1 FROM posts"))

    def test_inline_reply_answers_in_json(self):
        self.post(self.ana, "/comunidade/publicar", body="Bom dia", audience="publico")
        j = self.post(self.beto, "/comunidade/p/1/comentar", headers=JSON, body="Bom dia, Ana!").json
        self.assertEqual((j["ok"], j["count"], j["name"], j["body"]), (True, 1, "Beto", "Bom dia, Ana!"))
        self.assertEqual(self.post(self.beto, "/comunidade/p/1/comentar", headers=JSON, body="").status_code, 400)

    def _group(self):
        self.post(self.ana, "/comunidade/grupos/novo", tipo="comunidade", name="Jovens", about="Grupo", privacy="publica")
        slug = self.one("SELECT slug FROM groups")["slug"]
        self.post(self.beto, f"/comunidade/g/{slug}/entrar")
        return slug

    def test_unread_per_community_and_bell(self):
        slug = self._group()
        self.assertEqual(self.one("SELECT notify FROM group_members WHERE user_id=3")["notify"], "destaques")
        with self.app.app_context():
            with get_db() as db:
                db.execute("UPDATE group_members SET created=created-100, last_seen=0")
        self.post(self.ana, "/comunidade/publicar", body="Aviso da equipe", group=slug)
        hub = self.beto.get("/comunidade/grupos").get_data(as_text=True)
        self.assertIn("Suas comunidades", hub)
        self.assertIn("1 nova", hub)
        self.assertIn("Aviso da equipe", hub)
        self.assertEqual(self.one("SELECT kind FROM notifications WHERE user_id=3 AND kind='grupo_post'")["kind"], "grupo_post")   # destaques: equipe publicou
        self.beto.get(f"/comunidade/g/{slug}")                                 # abrir a comunidade marca como visto
        self.assertIn("em dia", self.beto.get("/comunidade/grupos").get_data(as_text=True))
        j = self.post(self.beto, f"/comunidade/g/{slug}/avisos", headers=JSON, nivel="nada").json
        self.assertEqual(j["level"], "nada")
        self.post(self.ana, "/comunidade/publicar", body="Outro aviso", group=slug)
        self.assertEqual(self.one("SELECT count(*) AS n FROM notifications WHERE user_id=3 AND kind='grupo_post'")["n"], 1)
        self.post(self.beto, "/comunidade/publicar", body="Membro falando", group=slug)       # membro comum não dispara "destaques"
        self.assertIsNone(self.one("SELECT 1 FROM notifications WHERE user_id=2 AND kind='grupo_post'"))
        self.assertEqual(self.post(self.owner, f"/comunidade/g/{slug}/avisos", nivel="tudo").status_code, 400)   # quem não é membro
        self.assertEqual(self.post(self.beto, f"/comunidade/g/{slug}/avisos", nivel="xyz").status_code, 400)

    def test_group_tabs_and_discover_filters(self):
        slug = self._group()
        members = self.beto.get(f"/comunidade/g/{slug}?aba=membros").get_data(as_text=True)
        self.assertIn("Ana Silva", members)
        self.assertIn("Responsável", members)
        self.assertEqual(self.guest.get(f"/comunidade/g/{slug}?aba=sobre").status_code, 200)
        self.assertEqual(self.guest.get(f"/comunidade/g/{slug}?aba=eventos").status_code, 200)
        with self.app.app_context():
            with get_db() as db:
                db.execute("INSERT OR IGNORE INTO group_details(group_id) VALUES(1)")
                db.execute("UPDATE group_details SET city='Joinville' WHERE group_id=1")
        self.assertIn("Jovens", self.owner.get("/comunidade/grupos?cidade=Joinville").get_data(as_text=True).split('id="descobrir"')[1])
        self.assertNotIn("tl-dcard", self.owner.get("/comunidade/grupos?cidade=Manaus").get_data(as_text=True))
        self.assertNotIn("tl-dcard", self.owner.get("/comunidade/grupos?eventos=1").get_data(as_text=True))
        self.assertNotIn("tl-dcard", self.owner.get("/comunidade/grupos?tipo=pagina").get_data(as_text=True))

    def test_prayer_tab_and_strip(self):
        self.post(self.ana, "/comunidade/publicar", body="Orem por mim", kind="oracao", audience="publico")
        self.post(self.ana, "/comunidade/publicar", body="Palavra comum", audience="publico")
        feed = self.beto.get("/comunidade").get_data(as_text=True)
        self.assertIn("1 pedido espera a sua oração", feed)
        tab = self.beto.get("/comunidade?aba=oracao").get_data(as_text=True)
        self.assertIn("Orem por mim", tab)
        self.assertNotIn("Palavra comum", tab)
        self.post(self.beto, "/comunidade/p/1/amem")
        self.assertNotIn("espera a sua oração", self.beto.get("/comunidade").get_data(as_text=True))


if __name__ == "__main__":
    unittest.main()
