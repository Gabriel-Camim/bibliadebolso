"""Cursos: o painel de quem ensina, o progresso protegido de quem estuda, a vitrine e os gatilhos de publicação."""
import time
import unittest

import courses
import events
import test_friends
from core import get_db


class CourseBase(unittest.TestCase):
    setUp_base, client, post, befriend, page = (test_friends.FriendsTest.setUp, test_friends.FriendsTest.client, test_friends.FriendsTest.post,
                                               test_friends.FriendsTest.befriend, test_friends.FriendsTest.page)

    def setUp(self):
        self.setUp_base()
        with self.app.app_context():
            db = get_db()
            with db:                      # página da Ana (id 2); Beto, Clara e Davi são alunos
                db.execute("INSERT INTO groups(kind,slug,name,about,owner_id,created) VALUES('pagina','escola','Escola Bíblica','',2,?)", (int(time.time()),))
                db.execute("INSERT INTO group_members(group_id,user_id,role,created) VALUES(1,2,'dono',?)", (int(time.time()),))

    def sql(self, query, *args):
        with self.app.app_context():
            return [dict(r) for r in get_db().execute(query, args).fetchall()]

    def run_sql(self, query, *args):
        with self.app.app_context():
            db = get_db()
            with db:
                db.execute(query, args)

    def new_course(self, title="Parábolas do Reino", **extra):
        r = self.post("ana", "/comunidade/g/escola/cursos/novo", title=title, summary="Sete histórias de Jesus.", **extra)
        self.assertEqual(r.status_code, 303, r.get_data(as_text=True)[:300])
        return self.sql("SELECT id FROM courses ORDER BY id DESC LIMIT 1")[0]["id"]

    def add_lesson(self, cid, title, acao="publicar", **extra):
        data = {"title": title, "body": f"Texto da aula {title}.", "question": "O que ficou?", "acao": acao, **extra}
        r = self.post("ana", f"/comunidade/curso/{cid}/aulas/nova", **data)
        self.assertEqual(r.status_code, 303, r.get_data(as_text=True)[:300])
        return self.sql("SELECT id FROM course_lessons ORDER BY id DESC LIMIT 1")[0]["id"]

    def ready(self, n=3, publish=True):
        cid = self.new_course()
        ids = [self.add_lesson(cid, f"Aula {i}") for i in range(1, n + 1)]
        if publish:
            self.assertEqual(self.post("ana", f"/comunidade/curso/{cid}/editar", acao="publicar", anunciar="1", anuncio="").status_code, 303)
        return cid, ids

    def finish(self, who, cid, lid, nota=""):
        return self.post(who, f"/comunidade/curso/{cid}/aula/{lid}/concluir", nota=nota)


class CreatorTest(CourseBase):
    def test_only_the_team_creates_and_role_with_cursos_can_edit(self):
        self.assertEqual(self.post("beto", "/comunidade/g/escola/cursos/novo", title="Invasão").status_code, 403)
        cid = self.new_course()
        self.assertEqual(self.c["beto"].get(f"/comunidade/curso/{cid}/editar").status_code, 404)
        self.assertEqual(self.c["beto"].get(f"/comunidade/curso/{cid}").status_code, 404)          # rascunho não existe para os outros
        with self.app.app_context():
            db = get_db()
            with db:                      # Beto entra na equipe pelo papel Ensino: não vira 'mod', mas tem 'cursos'
                db.execute("INSERT INTO staff_roles(group_id,name,perms,preset,created) VALUES(1,'Ensino','cursos','professor',1)")
                db.execute("INSERT INTO staff_members(group_id,user_id,role_id,status,created) VALUES(1,3,1,'ativo',1)")
        self.assertEqual(self.c["beto"].get(f"/comunidade/curso/{cid}/editar").status_code, 200)
        self.assertEqual(self.post("beto", f"/comunidade/curso/{cid}/aulas/nova", title="Aula do Beto", body="Texto.", acao="publicar").status_code, 303)
        self.assertIn("Criar curso", self.page("beto", "/comunidade/g/escola/cursos"))

    def test_create_form_keeps_what_was_typed_and_hides_details(self):
        r = self.post("ana", "/comunidade/g/escola/cursos/novo", title="A", summary="Resumo que não pode sumir", audience="Jovens")
        html = r.get_data(as_text=True)
        self.assertEqual(r.status_code, 400)
        for text in ("Resumo que não pode sumir", 'value="Jovens"', "pelo menos 3 letras", "Mais detalhes", "Criar e montar as aulas"):
            self.assertIn(text, html)

    def test_lesson_error_returns_everything_typed(self):
        cid = self.new_course()
        r = self.post("ana", f"/comunidade/curso/{cid}/aulas/nova", title="O semeador", passage="Livro Que Não Existe 99", body="Um texto longo que custou a escrever.",
                      question="Que solo é o seu?", section="Parte 1", minutes="25", video="https://youtu.be/dQw4w9WgXcQ", acao="publicar")
        html = r.get_data(as_text=True)
        self.assertEqual(r.status_code, 400)
        for text in ("Um texto longo que custou a escrever.", 'value="O semeador"', 'value="Livro Que Não Existe 99"', 'value="Que solo é o seu?"',
                     'value="Parte 1"', 'value="25"', 'value="https://youtu.be/dQw4w9WgXcQ"', "Use uma passagem como"):
            self.assertIn(text, html)
        self.assertEqual(self.sql("SELECT count(*) AS n FROM course_lessons")[0]["n"], 0)

    def test_panel_reorder_modules_and_publish_needs_a_ready_lesson(self):
        cid = self.new_course()
        draft = self.add_lesson(cid, "Só rascunho", acao="rascunho")
        r = self.post("ana", f"/comunidade/curso/{cid}/editar", acao="publicar")
        self.assertEqual(r.status_code, 400)
        self.assertIn("pelo menos uma aula pronta", r.get_data(as_text=True))
        a = self.add_lesson(cid, "Primeira", section="Parte 1")
        b = self.add_lesson(cid, "Segunda", section="Parte 1", video="https://youtu.be/dQw4w9WgXcQ")
        self.post("ana", f"/comunidade/curso/{cid}/editar", acao="subir", aula=str(b))
        self.assertEqual([r["id"] for r in self.sql("SELECT id FROM course_lessons ORDER BY pos")], [draft, b, a])
        self.post("ana", f"/comunidade/curso/{cid}/editar", acao="descer", aula=str(draft))
        self.assertEqual([r["pos"] for r in self.sql("SELECT pos FROM course_lessons ORDER BY pos")], [1, 2, 3])
        html = self.page("ana", f"/comunidade/curso/{cid}/editar")
        for text in ("Rascunho", "com vídeo", 'class="cr-module">Parte 1', "Pronto para publicar com 2 aulas", "1 aula em rascunho fica de fora", "Ver como aluno", "Publicar curso"):
            self.assertIn(text, html)
        self.assertEqual(html.count('class="cr-module"'), 2)      # o rascunho sem módulo ficou no meio: o cabeçalho volta depois dele
        self.assertEqual(self.post("ana", f"/comunidade/curso/{cid}/editar", acao="publicar").status_code, 303)
        student = self.page("beto", f"/comunidade/curso/{cid}")
        self.assertNotIn("Só rascunho", student)
        self.assertIn("2 aulas", student)
        self.assertEqual(self.c["beto"].get(f"/comunidade/curso/{cid}/aula/{draft}").status_code, 404)

    def test_new_lesson_in_published_course_is_draft_and_notice_goes_once_a_day(self):
        cid, ids = self.ready(2)
        self.post("beto", f"/comunidade/curso/{cid}/inscrever")
        self.post("clara", f"/comunidade/curso/{cid}/inscrever")
        for lid in ids:
            self.finish("clara", cid, lid)                  # Clara concluiu: não recebe aviso de aula nova
        form = self.page("ana", f"/comunidade/curso/{cid}/aulas/nova")
        self.assertIn("Salvar e publicar aula", form)
        self.assertIn("Avisar o 1 inscrito ao publicar", form)
        new = self.add_lesson(cid, "Aula extra", acao="rascunho")
        self.assertEqual(self.sql("SELECT status FROM course_lessons WHERE id=?", new)[0]["status"], "rascunho")
        self.assertNotIn("Aula extra", self.page("beto", f"/comunidade/curso/{cid}"))
        self.post("ana", f"/comunidade/curso/{cid}/aulas/{new}", title="Aula extra", body="Texto.", acao="publicar", avisar="1")
        notes = self.sql("SELECT user_id FROM notifications WHERE kind='curso_aula_nova'")
        self.assertEqual([n["user_id"] for n in notes], [3])
        self.assertIn("tem aula nova", self.page("beto", "/comunidade/avisos"))
        other = self.add_lesson(cid, "Mais uma", acao="publicar", avisar="1")       # segundo aviso no mesmo dia não sai
        self.assertEqual(len(self.sql("SELECT 1 FROM notifications WHERE kind='curso_aula_nova'")), 1)
        self.assertEqual(self.sql("SELECT announced FROM course_lessons WHERE id=?", other)[0]["announced"], 0)
        # Quem concluiu continua concluído e vê a etiqueta
        self.assertIsNotNone(self.sql("SELECT finished FROM course_enrollments WHERE user_id=4")[0]["finished"])
        html = self.page("clara", f"/comunidade/curso/{cid}")
        self.assertIn("Aula nova", html)
        self.assertIn("Você concluiu este curso", html)

    def test_lesson_with_progress_is_hidden_not_deleted(self):
        cid, ids = self.ready(3)
        self.post("beto", f"/comunidade/curso/{cid}/inscrever")
        self.finish("beto", cid, ids[0], nota="minha anotação")
        self.finish("beto", cid, ids[1])
        page = self.page("ana", f"/comunidade/curso/{cid}/aulas/{ids[0]}")
        self.assertIn("Tirar do curso", page)
        self.assertNotIn("Apagar aula", page)
        self.assertNotIn("minha anotação", page)
        r = self.post("ana", f"/comunidade/curso/{cid}/aulas/{ids[0]}", acao="apagar", certeza="1")
        self.assertEqual(r.status_code, 400)
        self.assertEqual(len(self.sql("SELECT 1 FROM course_lessons")), 3)
        # sem progresso: apagar pede a caixa "Tenho certeza"
        self.assertEqual(self.post("ana", f"/comunidade/curso/{cid}/aulas/{ids[2]}", acao="apagar").status_code, 400)
        self.assertEqual(self.post("ana", f"/comunidade/curso/{cid}/aulas/{ids[2]}", acao="apagar", certeza="1").status_code, 303)
        self.assertEqual(len(self.sql("SELECT 1 FROM course_lessons")), 2)
        # tirar do curso guarda o progresso; como Beto já fez a que sobrou, o curso dele fica concluído
        self.post("ana", f"/comunidade/curso/{cid}/aulas/{ids[0]}", acao="tirar")
        self.assertEqual(self.sql("SELECT note FROM course_progress WHERE lesson_id=?", ids[0])[0]["note"], "minha anotação")
        self.assertIsNotNone(self.sql("SELECT finished FROM course_enrollments WHERE user_id=3")[0]["finished"])
        self.assertEqual(self.c["beto"].get(f"/comunidade/curso/{cid}/aula/{ids[0]}").status_code, 404)
        self.assertIn("Fora do curso", self.page("ana", f"/comunidade/curso/{cid}/editar"))
        self.post("ana", f"/comunidade/curso/{cid}/aulas/{ids[0]}", acao="devolver")
        self.assertEqual(self.c["beto"].get(f"/comunidade/curso/{cid}/aula/{ids[0]}").status_code, 200)

    def test_duplicate_draft_archive_rules(self):
        cid, ids = self.ready(2)
        r = self.post("ana", f"/comunidade/curso/{cid}/aulas/{ids[0]}", acao="duplicar")
        self.assertEqual(r.status_code, 303)
        rows = self.sql("SELECT title, status, pos FROM course_lessons ORDER BY pos")
        self.assertEqual([(x["title"], x["status"]) for x in rows], [("Aula 1", "publicada"), ("Aula 1 (cópia)", "rascunho"), ("Aula 2", "publicada")])
        settings = self.page("ana", f"/comunidade/curso/{cid}/editar?aba=ajustes")
        self.assertIn("Voltar para rascunho", settings)
        self.post("beto", f"/comunidade/curso/{cid}/inscrever")
        self.assertNotIn("Voltar para rascunho", self.page("ana", f"/comunidade/curso/{cid}/editar?aba=ajustes"))
        self.assertEqual(self.post("ana", f"/comunidade/curso/{cid}/editar", acao="rascunho").status_code, 400)
        self.assertEqual(self.sql("SELECT status FROM courses")[0]["status"], "publicado")
        self.finish("beto", cid, ids[0], nota="guardei isto")
        self.post("ana", f"/comunidade/curso/{cid}/editar", acao="arquivar")
        self.assertEqual(self.c["clara"].get(f"/comunidade/curso/{cid}").status_code, 404)           # quem não estava inscrito não abre
        self.assertNotIn("Parábolas do Reino", self.page("clara", "/comunidade/cursos"))
        html = self.page("beto", f"/comunidade/curso/{cid}/aula/{ids[0]}")                           # inscrito lê, sem marcar
        self.assertIn("guardei isto", html)
        self.assertNotIn('id="cr-finish"', html)
        self.finish("beto", cid, ids[1])
        self.assertEqual(len(self.sql("SELECT 1 FROM course_progress")), 1)
        self.assertIn("Arquivado, só leitura", self.page("beto", "/comunidade/cursos?aba=concluidos"))

    def test_preview_as_student_writes_nothing(self):
        cid, ids = self.ready(2, publish=False)
        html = self.page("ana", f"/comunidade/curso/{cid}?previa=1")
        self.assertIn("Você está vendo como aluno. Nada é gravado.", html)
        self.assertIn("Voltar à edição", html)
        lesson = self.page("ana", f"/comunidade/curso/{cid}/aula/{ids[0]}?previa=1")
        self.assertIn("Você está vendo como aluno", lesson)
        self.assertNotIn('id="cr-finish"', lesson)
        self.assertIn("previa=1", lesson)
        self.assertEqual(self.sql("SELECT count(*) AS n FROM course_enrollments")[0]["n"], 0)
        self.assertEqual(self.sql("SELECT count(*) AS n FROM course_progress")[0]["n"], 0)
        self.assertEqual(self.c["beto"].get(f"/comunidade/curso/{cid}?previa=1").status_code, 404)

    def test_students_tab_shows_progress_and_never_answers(self):
        cid, ids = self.ready(3)
        for who in ("beto", "clara", "davi"):
            self.post(who, f"/comunidade/curso/{cid}/inscrever")
        self.finish("beto", cid, ids[0], nota="segredo do beto")
        self.finish("clara", cid, ids[0], nota="segredo da clara")
        self.finish("clara", cid, ids[1])
        self.finish("clara", cid, ids[2])
        html = self.page("ana", f"/comunidade/curso/{cid}/editar?aba=alunos")
        self.assertNotIn("segredo", html)
        compact = " ".join(html.split())
        for text in ("<dt>Inscritos</dt><dd>3</dd>", "<dt>Começaram</dt><dd>2</dd>", "<dt>Concluíram</dt><dd>1</dd>", "Onde param", "2 concluíram",
                     "Maior queda: 1 pessoa parou", "aula 2 de 3", "Ainda não começou", "Beto Silva", "Concluiu"):
            self.assertIn(text, compact)
        self.assertEqual(self.c["beto"].get(f"/comunidade/curso/{cid}/editar?aba=alunos").status_code, 404)
        self.assertIn("A equipe da página vê seu progresso, nunca suas respostas.", self.page("dono", f"/comunidade/curso/{cid}"))


class StudentTest(CourseBase):
    def test_button_labels_and_path_to_the_end(self):
        cid, ids = self.ready(3)
        landing = self.page("beto", f"/comunidade/curso/{cid}")
        self.assertIn("Fazer o curso", landing)
        self.assertIn("Ao se inscrever você passa a seguir Escola Bíblica.", landing)
        r = self.post("beto", f"/comunidade/curso/{cid}/inscrever")
        self.assertIn(f"/aula/{ids[0]}", r.headers["Location"])
        first = self.page("beto", f"/comunidade/curso/{cid}/aula/{ids[0]}")
        for text in ("Aula 1 de 3", "Concluir e seguir", "Sua anotação", "Só você vê.", "Para pensar", "<summary>Aulas</summary>"):
            self.assertIn(text, first)
        self.assertIn(f"/aula/{ids[1]}", self.finish("beto", cid, ids[0], nota="primeira nota").headers["Location"])
        # pula a segunda e vai à última: ainda falta uma, então o botão não promete concluir o curso
        last = self.page("beto", f"/comunidade/curso/{cid}/aula/{ids[2]}")
        self.assertIn(">Concluir aula<", last)
        self.assertNotIn("Concluir o curso", last)
        r = self.finish("beto", cid, ids[2])
        self.assertIn(f"/aula/{ids[1]}", r.headers["Location"])
        pending = self.page("beto", r.headers["Location"])
        self.assertIn("Falta 1 aula para concluir: Aula 2.", pending)
        self.assertIn(">Concluir o curso<", pending)
        self.assertIn("Continuar: aula 2", self.page("beto", f"/comunidade/curso/{cid}"))
        # aula já feita: salva a anotação e fica na mesma aula
        done = self.page("beto", f"/comunidade/curso/{cid}/aula/{ids[0]}")
        self.assertIn(">Salvar anotação<", done)
        self.assertIn("primeira nota", done)
        r = self.finish("beto", cid, ids[0], nota="nota melhorada")
        self.assertTrue(r.headers["Location"].endswith(f"/aula/{ids[0]}"))
        self.assertIn("Anotação salva.", self.page("beto", r.headers["Location"]))
        r = self.finish("beto", cid, ids[1])
        self.assertIn("concluido=1", r.headers["Location"])
        finale = self.page("beto", r.headers["Location"])
        for text in ("Você concluiu Parábolas do Reino", "3 aulas · começou em", "terminou em", "Suas anotações", "nota melhorada", "Contar no feed?"):
            self.assertIn(text, finale)
        self.assertNotIn("Próximo curso de", finale)
        self.assertIn("Rever o curso", self.page("beto", f"/comunidade/curso/{cid}"))
        other = self.new_course("Salmos para orar")
        self.add_lesson(other, "Salmo 23")
        self.post("ana", f"/comunidade/curso/{other}/editar", acao="publicar")
        self.assertIn("Próximo curso de Escola Bíblica", self.page("beto", f"/comunidade/curso/{cid}?concluido=1"))

    def test_progress_needs_enrollment_and_leaving_keeps_what_was_done(self):
        cid, ids = self.ready(2)
        self.finish("beto", cid, ids[0])
        self.assertEqual(self.sql("SELECT count(*) AS n FROM course_progress")[0]["n"], 0)
        self.assertIn("Fazer o curso", self.page("beto", f"/comunidade/curso/{cid}/aula/{ids[1]}"))
        r = self.post("beto", f"/comunidade/curso/{cid}/inscrever", aula=str(ids[1]))
        self.assertIn(f"/aula/{ids[1]}", r.headers["Location"])
        self.finish("beto", cid, ids[1], nota="fica guardado")
        self.assertIn("Sair do curso", self.page("beto", f"/comunidade/curso/{cid}"))
        self.post("beto", f"/comunidade/curso/{cid}/sair")
        self.assertEqual(self.sql("SELECT count(*) AS n FROM course_enrollments")[0]["n"], 0)
        self.post("beto", f"/comunidade/curso/{cid}/inscrever")
        self.assertIn("fica guardado", self.page("beto", f"/comunidade/curso/{cid}/aula/{ids[1]}"))
        self.assertIn("Entrar para fazer o curso", self.page(None, f"/comunidade/curso/{cid}"))
        self.assertIn("Entrar para marcar progresso", self.page(None, f"/comunidade/curso/{cid}/aula/{ids[0]}"))

    def test_video_comes_before_passage_with_link_that_works_without_js(self):
        cid = self.new_course()
        lid = self.add_lesson(cid, "Com vídeo", passage="Salmos 23", video="https://youtu.be/dQw4w9WgXcQ")
        self.post("ana", f"/comunidade/curso/{cid}/editar", acao="publicar")
        html = self.page("beto", f"/comunidade/curso/{cid}/aula/{lid}")
        self.assertIn('href="https://youtu.be/dQw4w9WgXcQ"', html)
        self.assertIn("Ver o vídeo no YouTube", html)
        self.assertIn("Abrir no capítulo", html)
        self.assertLess(html.index("Ver o vídeo no YouTube"), html.index("cr-passage"))


class DiscoveryTest(CourseBase):
    def test_catalog_continue_filters_and_feed_strip(self):
        cid, ids = self.ready(3)
        deep = self.new_course("Romanos a fundo", level="avancado")
        self.add_lesson(deep, "Capítulo 1")
        self.post("ana", f"/comunidade/curso/{deep}/editar", acao="publicar")
        guest = self.page(None, "/comunidade/cursos")
        self.assertIn("Parábolas do Reino", guest)
        self.assertIn("Romanos a fundo", guest)
        self.assertNotIn('id="cr-cont"', guest)
        only = self.page("beto", "/comunidade/cursos?nivel=avancado")
        self.assertIn("Romanos a fundo", only)
        self.assertNotIn("Parábolas do Reino", only)
        self.assertIn("Nenhum curso com este filtro", self.page("beto", "/comunidade/cursos?meus=1"))
        self.assertNotIn("Continuar o curso", self.page("beto", "/comunidade"))
        self.post("beto", f"/comunidade/curso/{cid}/inscrever")
        self.finish("beto", cid, ids[0])
        html = self.page("beto", "/comunidade/cursos")
        for text in ('id="cr-cont"', "1 de 3", "Continuar: aula 2", f"/aula/{ids[1]}"):
            self.assertIn(text, html)
        self.assertIn("Parábolas do Reino", self.page("beto", "/comunidade/cursos?meus=1"))       # inscrever fez o Beto seguir a página
        feed = self.page("beto", "/comunidade")
        self.assertIn("Continuar o curso", feed)
        self.assertIn("Continuar o curso · aula 2 de 3", feed)
        self.assertIn('href="/comunidade/cursos"', feed)
        self.finish("beto", cid, ids[1])
        self.finish("beto", cid, ids[2])
        self.assertNotIn("Continuar o curso", self.page("beto", "/comunidade"))
        self.assertIn("Concluído", self.page("beto", "/comunidade/cursos?aba=concluidos"))

    def test_catalog_pages_with_antes(self):
        for i in range(courses.CATALOG_PAGE + 2):
            self.run_sql("INSERT INTO courses(group_id,title,status,created,updated,published) VALUES(1,?,'publicado',1,1,?)", f"Curso número {i:02d}", 1000 + i)
        first = self.page(None, "/comunidade/cursos")
        self.assertIn("Curso número 13", first)
        self.assertNotIn("Curso número 01", first)
        self.assertIn("Ver mais", first)
        rest = self.page(None, f"/comunidade/cursos?antes={1000 + 2}")
        self.assertIn("Curso número 01", rest)
        self.assertNotIn("Ver mais", rest)

    def test_publish_announces_on_the_page_and_respects_the_box(self):
        cid = self.new_course()
        self.add_lesson(cid, "Aula 1")
        self.add_lesson(cid, "Aula 2")
        self.run_sql("INSERT INTO group_members(group_id,user_id,role,created,notify) VALUES(1,4,'membro',1,'tudo')")
        self.assertIn("Curso novo: Parábolas do Reino. 2 aulas.", self.page("ana", f"/comunidade/curso/{cid}/editar"))
        self.post("ana", f"/comunidade/curso/{cid}/editar", acao="publicar", anunciar="1", anuncio="")
        posts = self.sql("SELECT body, as_page, course_id FROM posts WHERE group_id=1")
        self.assertEqual([(p["body"], p["as_page"], p["course_id"]) for p in posts], [("Curso novo: Parábolas do Reino. 2 aulas.", 1, cid)])
        self.assertEqual([n["user_id"] for n in self.sql("SELECT user_id FROM notifications WHERE kind='grupo_post'")], [4])
        quiet = self.new_course("Sem anúncio")
        self.add_lesson(quiet, "Aula 1")
        self.post("ana", f"/comunidade/curso/{quiet}/editar", acao="publicar")
        self.assertEqual(len(self.sql("SELECT 1 FROM posts WHERE group_id=1")), 1)

    def test_start_offer_once_and_one_course_post_a_day(self):
        cid, ids = self.ready(3)
        self.post("beto", f"/comunidade/curso/{cid}/inscrever")
        r = self.finish("beto", cid, ids[0])
        self.assertIn("comecou=1", r.headers["Location"])
        self.assertIn("Contar aos amigos", self.page("beto", r.headers["Location"]))
        self.assertEqual(len(self.sql("SELECT 1 FROM posts WHERE user_id=3")), 0)                 # nada é publicado sozinho
        self.assertNotIn("comecou", self.finish("beto", cid, ids[1]).headers["Location"])
        self.post("beto", f"/comunidade/curso/{cid}/comecei")
        post = self.sql("SELECT body, audience, course_id FROM posts WHERE user_id=3")
        self.assertEqual([(p["body"], p["audience"]) for p in post], [("Comecei o curso Parábolas do Reino, de Escola Bíblica. Quem faz comigo?", "amigos")])
        self.post("beto", f"/comunidade/curso/{cid}/comecei")
        self.assertEqual(len(self.sql("SELECT 1 FROM posts WHERE user_id=3")), 1)
        self.finish("beto", cid, ids[2])
        self.assertIn("Você já contou sobre este curso no feed.", self.page("beto", f"/comunidade/curso/{cid}?concluido=1"))
        # outro curso concluído no mesmo dia: o teto de uma publicação de curso por dia segura
        other = self.new_course("Outro curso")
        lid = self.add_lesson(other, "Única")
        self.post("ana", f"/comunidade/curso/{other}/editar", acao="publicar")
        self.post("beto", f"/comunidade/curso/{other}/inscrever")
        self.assertIn("concluido=1", self.finish("beto", other, lid).headers["Location"])
        self.assertIn("Você já publicou sobre um curso hoje", self.page("beto", f"/comunidade/curso/{other}?concluido=1"))
        self.post("beto", f"/comunidade/curso/{other}/compartilhar", body="Concluí!")
        self.assertEqual(len(self.sql("SELECT 1 FROM posts WHERE user_id=3")), 1)
        self.run_sql("UPDATE posts SET created=created-90000 WHERE user_id=3")
        self.assertEqual(self.post("beto", f"/comunidade/curso/{other}/compartilhar", body="Concluí!").status_code, 303)
        self.assertEqual(len(self.sql("SELECT 1 FROM posts WHERE user_id=3")), 2)
        self.assertEqual(self.post("clara", f"/comunidade/curso/{other}/compartilhar").status_code, 403)

    def test_finish_notifies_team_once_and_milestone_posts_once(self):
        cid = self.new_course()
        lid = self.add_lesson(cid, "Única")
        self.post("ana", f"/comunidade/curso/{cid}/editar", acao="publicar")
        self.run_sql("INSERT INTO group_autopost(group_id,key,enabled) VALUES(1,'curso_marco',1)")
        for uid in range(20, 29):                              # nove pessoas já concluíram
            self.run_sql("INSERT INTO users(id,google_sub,email,name) VALUES(?,?,?,?)", uid, f"s{uid}", f"s{uid}@example.invalid", f"Aluno {uid}")
            self.run_sql("INSERT INTO course_enrollments(user_id,course_id,created,finished) VALUES(?,?,1,2)", uid, cid)
        self.post("beto", f"/comunidade/curso/{cid}/inscrever")
        self.finish("beto", cid, lid)
        self.assertEqual([p["body"] for p in self.sql("SELECT body FROM posts WHERE group_id=1")], ["10 pessoas já concluíram o curso Parábolas do Reino."])
        self.post("clara", f"/comunidade/curso/{cid}/inscrever")
        self.finish("clara", cid, lid)
        self.assertEqual(len(self.sql("SELECT 1 FROM posts WHERE group_id=1")), 1)
        notes = self.sql("SELECT user_id, actor_id FROM notifications WHERE kind='curso_concluido'")
        self.assertEqual([(n["user_id"], n["actor_id"]) for n in notes], [(2, 3)])              # a Ana tem um não lido deste curso: não repete

    def test_nudge_once_after_a_week(self):
        cid, ids = self.ready(2)
        self.post("beto", f"/comunidade/curso/{cid}/inscrever")
        self.post("clara", f"/comunidade/curso/{cid}/inscrever")
        self.run_sql("UPDATE course_enrollments SET last_at=last_at-8*86400, created=created-8*86400 WHERE user_id=3")
        with self.app.test_request_context():
            self.assertEqual(events.flush_reminders(send=lambda *a: True)["cursos"], 1)
            self.assertEqual(courses.nudge(get_db()), 0)
        self.assertEqual([n["user_id"] for n in self.sql("SELECT user_id FROM notifications WHERE kind='curso_retomar'")], [3])
        self.assertIn("está esperando você", self.page("beto", "/comunidade/avisos"))


if __name__ == "__main__":
    unittest.main()
