"""Aba "Tudo" da biblioteca: contagens reais, itens recentes, privacidade e convites para o que está vazio."""
from pathlib import Path
from tempfile import TemporaryDirectory
from time import time
from unittest import TestCase

from app import create_app
from core import get_db


class LibraryOverview(TestCase):
    def setUp(self):
        directory = self.enterContext(TemporaryDirectory())
        self.app = create_app(dict(TESTING=True, SECRET_KEY="somente-no-teste",
                                   DATABASE=Path(directory) / "test.sqlite3"))
        with self.app.app_context():
            db = get_db()
            with db:
                db.executemany("INSERT INTO users(google_sub,email,name,phone_e164) VALUES(?,?,?,'+5511987654321')",
                               [("a", "a@example.invalid", "Ana"), ("b", "b@example.invalid", "Bia")])
        self.first = self.client_for(1)
        self.second = self.client_for(2)

    def client_for(self, user_id):
        client = self.app.test_client()
        with client.session_transaction() as session:
            session["user_id"] = user_id
            session["_csrf"] = f"csrf-de-teste-{user_id}"
        return client

    def post(self, client, path, **fields):
        with client.session_transaction() as session:
            fields["csrf_token"] = session["_csrf"]
        return client.post(path, data=fields)

    def sql(self, statements):
        with self.app.app_context():
            db = get_db()
            with db:
                for query, args in statements:
                    db.execute(query, args)

    def page(self, client, path="/biblioteca"):
        response = client.get(path)
        self.assertEqual(response.status_code, 200)
        return response.get_data(as_text=True)

    def test_empty_library_invites_instead_of_blank_page(self):
        html = self.page(self.first)
        self.assertIn("Sua biblioteca ainda está vazia", html)
        for invite in ("Escreva sua primeira página", "Marque um versículo", "Comece uma trilha",
                       "Decore um versículo", "Ativar o histórico de leitura"):
            self.assertIn(invite, html)
        self.assertNotIn('class="shelf ', html)
        self.assertIn('aria-current="page">Tudo', html)

    def test_sections_show_real_counts_recent_items_and_links(self):
        now = int(time())
        for verse_id in (18022001, 57002016):
            self.assertEqual(self.post(self.first, f"/biblioteca/favoritos/versiculo/{verse_id}").status_code, 303)
        self.post(self.first, "/caderno/nova", title="Notas sobre ansiedade", about="Trilha de paz")
        self.post(self.first, "/trilhas/paz-para-a-mente/dia/1/progresso", state="read")
        self.post(self.first, "/memorizar/adicionar", verse_id="18022001")
        self.post(self.first, "/oracao/diario", kind="pedido", person="Minha mãe", body="Pela cirurgia de amanhã")
        self.sql([
            ("""INSERT INTO bible_notes(user_id,book,chapter,start_verse,end_verse,excerpt,color,title,body,created_at,updated_at)
                VALUES(1,'PHP',4,6,7,'Não andem ansiosos','sage','Ansiedade','Orar em vez de remoer',?,?)""", (now, now)),
            ("INSERT INTO study_chats(id,user_id,verse_id,reference,first_token) VALUES(7,1,57002016,'João 3:16','t')", ()),
            ("INSERT INTO study_turns(chat_id,token,question,answer,sources) VALUES(7,'a','O que é o mundo aqui?','r','[]')", ()),
        ])
        html = self.page(self.first)
        expected = {
            "caderno": ("Notas sobre ansiedade", "/caderno/p/1", "/caderno"),
            "marcacoes": ("Filipenses 4:6–7", "Ansiedade — Orar em vez de remoer", "/caderno/marcacoes"),
            "favoritos": ("João 3:16", "Salmos 23:1", "/biblioteca?aba=favoritos"),
            "trilhas": ("1 de 7 dias", "/trilhas/paz-para-a-mente", "1 em andamento"),
            "memorizar": ("Revisar hoje", "/memorizar"),
            "estudo": ("O que é o mundo aqui?", "/estudo/7", "/estudo/historico"),
            "oracao": ("Pela cirurgia de amanhã", "por Minha mãe", "1 pedido em aberto"),
        }
        for key, needles in expected.items():
            self.assertIn(f'id="{key}"', html)
            for needle in needles:
                self.assertIn(needle, html, (key, needle))
        self.assertIn('<a href="#favoritos"><span>Versículos favoritos</span> <b>2</b></a>', html)
        # Sem consentimento o histórico não vira seção, só convite.
        self.assertNotIn('id="historico"', html)
        self.assertIn("Ativar o histórico de leitura", html)
        # Nada disso aparece para a outra conta.
        other = self.page(self.second)
        for needle in ("Notas sobre ansiedade", "Pela cirurgia", "João 3:16", "O que é o mundo", "Filipenses 4:6"):
            self.assertNotIn(needle, other)
        self.assertIn("Sua biblioteca ainda está vazia", other)

    def test_items_are_limited_and_most_recent_section_comes_first(self):
        self.sql([("INSERT INTO notebook_pages(user_id,title,created,updated) VALUES(1,?,?,?)", (f"Página {n}", n, n))
                  for n in range(1, 7)]
                 + [("INSERT INTO library_favorites(user_id,verse_id,saved_at) VALUES(1,18022001,?)", (int(time()),))])
        html = self.page(self.first)
        self.assertIn('<span class="shelf-count">6</span>', html)
        self.assertIn("Página 6", html)
        self.assertNotIn("Página 3<", html)
        self.assertLess(html.index('id="favoritos"'), html.index('id="caderno"'))

    def test_history_section_only_with_consent(self):
        self.post(self.first, "/biblioteca/historico/preferencia", choice="enable")
        self.sql([("INSERT INTO library_history(user_id,verse_id,kind,occurred_at) VALUES(1,18022001,'draw',?)", (int(time()),)),
                  ("INSERT INTO library_history(user_id,verse_id,kind,occurred_at) VALUES(2,57002016,'draw',?)", (int(time()),))])
        html = self.page(self.first)
        self.assertIn('id="historico"', html)
        self.assertIn("Salmos 23:1", html)
        self.assertNotIn("João 3:16", html)
        self.post(self.first, "/biblioteca/historico/preferencia", choice="disable")
        self.assertNotIn('id="historico"', self.page(self.first))

    def test_saved_posts_respect_community_switch_and_visibility(self):
        now = int(time())
        self.sql([
            ("INSERT INTO posts(id,user_id,body,created,audience) VALUES(1,2,'Texto público salvo',?,'publico')", (now,)),
            ("INSERT INTO posts(id,user_id,body,created,audience,hidden) VALUES(2,2,'Texto removido',?,'publico',1)", (now,)),
            ("INSERT INTO post_saves(user_id,post_id,created) VALUES(1,1,?)", (now,)),
            ("INSERT INTO post_saves(user_id,post_id,created) VALUES(1,2,?)", (now,)),
        ])
        import community
        community._flag[0] = 0                       # a chave geral fica 20 s em memória
        self.addCleanup(community._flag.__setitem__, 0, 0)
        self.assertNotIn("Texto público salvo", self.page(self.first))       # comunidade desligada
        self.sql([("INSERT OR REPLACE INTO community_settings(key,value) VALUES('enabled','1')", ())])
        community._flag[0] = 0
        html = self.page(self.first)
        self.assertIn("Texto público salvo", html)
        self.assertIn("/comunidade/p/1", html)
        self.assertIn("de Bia", html)
        self.assertNotIn("Texto removido", html)
        self.assertIn('<span class="shelf-count">1</span>', html)

    def test_course_shelf_counts_completions_and_hides_unreachable_courses(self):
        now = int(time())
        self.sql([
            ("INSERT INTO groups(id,kind,slug,name,owner_id,created) VALUES(1,'pagina','igreja','Igreja',2,?)", (now,)),
            ("INSERT INTO courses(id,group_id,title,status,created,updated) VALUES(1,1,'Curso aberto','publicado',?,?)", (now, now)),
            ("INSERT INTO courses(id,group_id,title,status,created,updated) VALUES(2,1,'Curso arquivado','arquivado',?,?)", (now, now)),
            ("INSERT INTO course_lessons(id,course_id,pos,title) VALUES(1,1,1,'Aula 1')", ()),
            ("INSERT INTO course_lessons(id,course_id,pos,title) VALUES(2,1,2,'Aula 2')", ()),
            ("INSERT INTO course_enrollments(user_id,course_id,created) VALUES(1,1,?)", (now,)),
            ("INSERT INTO course_enrollments(user_id,course_id,created) VALUES(1,2,?)", (now,)),
            # done guarda o horário da conclusão, não um booleano
            ("INSERT INTO course_progress(user_id,lesson_id,course_id,done) VALUES(1,1,1,?)", (now,)),
            ("INSERT OR REPLACE INTO community_settings(key,value) VALUES('enabled','1')", ()),
        ])
        import community
        community._flag[0] = 0
        self.addCleanup(community._flag.__setitem__, 0, 0)
        html = self.page(self.first)
        self.assertIn("Curso aberto", html)
        self.assertIn("1 de 2", html)
        self.assertNotIn("Curso arquivado", html)

    def test_old_links_and_other_tabs_keep_working(self):
        self.post(self.first, "/biblioteca/favoritos/versiculo/18022001")
        favorites = self.page(self.first, "/biblioteca?aba=favoritos")
        self.assertIn('aria-current="page">Favoritos', favorites)
        self.assertIn("Remover favorito", favorites)
        self.assertIn("Autorizar e ativar meu histórico", self.page(self.first, "/biblioteca?aba=historico"))
        self.assertEqual(self.first.get("/biblioteca?aba=qualquer").status_code, 404)
        self.assertIn("/entrar", self.app.test_client().get("/biblioteca").location)
