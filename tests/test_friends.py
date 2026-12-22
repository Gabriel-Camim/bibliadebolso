import re
import pathlib
import tempfile
import unittest

from app import create_app
from community import _flag
from core import get_db


class FriendsTest(unittest.TestCase):
    """Amizades: pedido e aceite, público das publicações, amigos de amigos, bloqueio e avisos."""

    def setUp(self):
        self.dir = pathlib.Path(tempfile.mkdtemp())
        self.app = create_app({"TESTING": True, "SECRET_KEY": "x" * 40, "DATABASE": self.dir / "t.sqlite3", "APP_DATA_DIR": str(self.dir), "OWNER_GOOGLE_SUB": "dono"})
        with self.app.app_context():
            db = get_db()
            with db:
                for i, sub in enumerate(("dono", "ana", "beto", "clara", "davi"), start=1):
                    db.execute("INSERT INTO users(google_sub,email,name,phone_e164) VALUES(?,?,?,?)", (sub, f"{sub}@example.invalid", sub.title() + " Silva", f"+551198765432{i}"))
                    db.execute("INSERT INTO user_profiles(user_id,handle,display_name) VALUES(?,?,?)", (i, sub, sub.title() + " Silva"))
                    db.execute("INSERT INTO social_prefs(user_id,birthdate) VALUES(?,'1990-01-01')", (i,))
                db.execute("INSERT INTO community_settings(key,value) VALUES('enabled','1')")
        _flag[0] = 0.0
        self.c = {name: self.client(i) for i, name in enumerate(("dono", "ana", "beto", "clara", "davi"), start=1)}
        self.guest = self.client(None)

    def client(self, uid):
        c = self.app.test_client()
        with c.session_transaction() as s:
            s["_csrf"] = "tok"
            if uid:
                s["user_id"] = uid
        return c

    def post(self, who, url, **data):
        return self.c[who].post(url, data={"csrf_token": "tok", **data})

    def befriend(self, x, y):
        self.post(x, f"/comunidade/u/{y}/amizade", acao="pedir")
        self.post(y, f"/comunidade/u/{x}/amizade", acao="aceitar")

    def page(self, who, url):
        client = self.guest if who is None else self.c[who]
        return client.get(url).get_data(as_text=True)

    def test_request_accept_and_notifications(self):
        self.post("ana", "/comunidade/u/beto/amizade", acao="pedir")
        self.assertIn("Aceitar pedido", self.page("beto", "/comunidade/u/ana"))
        self.assertIn("quer ser seu amigo", self.page("beto", "/comunidade/avisos"))
        self.post("beto", "/comunidade/u/ana/amizade", acao="aceitar")
        self.assertIn('class="button secondary">Amigos</summary>', self.page("ana", "/comunidade/u/beto"))
        self.assertIn("aceitou seu pedido", self.page("ana", "/comunidade/avisos"))
        self.post("ana", "/comunidade/u/beto/amizade", acao="desfazer")
        self.assertIn("Adicionar amigo", self.page("ana", "/comunidade/u/beto"))

    def test_bell_next_to_account_shows_recent_and_clears_count(self):
        self.post("ana", "/comunidade/u/beto/amizade", acao="pedir")
        home = self.page("beto", "/hoje")
        self.assertIn("data-notif", home)
        self.assertIn('class="notif-badge" data-notif-badge>1<', home)
        self.assertLess(home.index('class="me-chip"'), home.index("data-notif"))      # o sino vem colado no chip de quem está logado
        # sino e conta ficam juntos no grupo da direita do topo, depois dos destinos
        account = home.split('<div class="nav-account">', 1)[1].split('<details class="mobile-nav site-menu">', 1)[0]
        self.assertIn('class="me-chip"', account)
        self.assertIn("data-notif", account)
        self.assertLess(home.index('class="main-nav"'), home.index("data-notif"))
        self.assertNotIn("data-notif", self.page(None, "/hoje"))
        panel = self.page("beto", "/comunidade/avisos/painel")
        self.assertIn("quer ser seu amigo", panel)
        self.assertIn("is-new", panel)
        ids = re.findall(r'data-notif-id="(\d+)"', panel)
        self.assertEqual(len(ids), 1)
        self.assertEqual(self.post("beto", "/comunidade/avisos/lidos").status_code, 400)
        self.post("clara", "/comunidade/u/beto/amizade", acao="pedir")
        self.assertEqual(self.post("beto", "/comunidade/avisos/lidos", id=ids).json, {"ok": True, "remaining": 1})
        self.assertIn('data-notif-badge>1<', self.page("beto", "/hoje"))
        self.assertNotIn('data-notif-id="' + ids[0] + '"', self.page("beto", "/comunidade/avisos/painel"))
        self.assertEqual(self.c["beto"].post("/comunidade/avisos/lidos").status_code, 400)   # sem o token CSRF

    def test_both_requesting_becomes_friendship(self):
        self.post("ana", "/comunidade/u/beto/amizade", acao="pedir")
        self.post("beto", "/comunidade/u/ana/amizade", acao="pedir")
        self.assertIn('class="button secondary">Amigos</summary>', self.page("ana", "/comunidade/u/beto"))

    def test_audiences(self):
        self.befriend("ana", "beto")
        self.befriend("beto", "clara")
        for audience in ("publico", "amigos", "fof", "eu"):
            self.post("ana", "/comunidade/publicar", body=f"texto-{audience}", audience=audience)
        seen = {who: self.page(who, "/comunidade") for who in (None, "beto", "clara", "davi", "ana")}
        expected = {None: {"publico"}, "davi": {"publico"}, "clara": {"publico", "fof"}, "beto": {"publico", "amigos", "fof"},
                    "ana": {"publico", "amigos", "fof", "eu"}}
        for who, allowed in expected.items():
            for audience in ("publico", "amigos", "fof", "eu"):
                (self.assertIn if audience in allowed else self.assertNotIn)(f"texto-{audience}", seen[who], (who, audience))
        with self.app.app_context():
            only_me = get_db().execute("SELECT id FROM posts WHERE body='texto-eu'").fetchone()["id"]
        self.assertEqual(self.c["beto"].get(f"/comunidade/p/{only_me}").status_code, 404)
        self.assertEqual(self.post("beto", f"/comunidade/p/{only_me}/amem").status_code, 404)
        self.assertEqual(self.post("beto", f"/comunidade/p/{only_me}/comentar", body="oi").status_code, 404)

    def test_default_audience_is_friends(self):
        self.post("ana", "/comunidade/publicar", body="sem escolher")
        self.assertNotIn("sem escolher", self.page(None, "/comunidade"))
        self.assertIn("sem escolher", self.page("ana", "/comunidade"))

    def test_friends_of_friends_suggestions(self):
        self.befriend("ana", "beto")
        self.befriend("beto", "clara")
        self.befriend("ana", "davi")
        self.befriend("davi", "clara")
        page = self.page("ana", "/comunidade/amigos?aba=sugestoes")
        self.assertIn("Clara Silva", page)
        self.assertIn("2 amigos em comum", page)
        self.assertNotIn("Beto Silva", page)          # já é amigo
        with self.app.app_context():
            clara = 4
        self.post("ana", f"/comunidade/sugestoes/{clara}/dispensar")
        self.assertNotIn("Clara Silva", self.page("ana", "/comunidade/amigos?aba=sugestoes"))

    def test_only_friends_of_friends_can_request(self):
        self.befriend("beto", "clara")
        self.post("clara", "/comunidade/perfil", handle="clara", name="Clara Silva", who_can_request="fof", friends_list="amigos")
        self.post("ana", "/comunidade/u/clara/amizade", acao="pedir")
        self.assertIn("Adicionar amigo", self.page("ana", "/comunidade/u/clara"))
        self.befriend("ana", "beto")
        self.post("ana", "/comunidade/u/clara/amizade", acao="pedir")
        self.assertIn("Cancelar pedido", self.page("ana", "/comunidade/u/clara"))

    def test_block_hides_both_ways_and_ends_friendship(self):
        self.befriend("ana", "beto")
        self.post("beto", "/comunidade/publicar", body="post do beto", audience="publico")
        self.post("ana", "/comunidade/u/beto/bloquear")
        self.assertNotIn("post do beto", self.page("ana", "/comunidade"))
        self.assertEqual(self.c["beto"].get("/comunidade/u/ana").status_code, 404)
        self.assertEqual(self.c["ana"].get("/comunidade/u/beto").status_code, 404)
        self.post("beto", "/comunidade/u/ana/amizade", acao="pedir")
        with self.app.app_context():
            self.assertIsNone(get_db().execute("SELECT 1 FROM friendships").fetchone())
        self.assertIn("Beto Silva", self.page("ana", "/comunidade/amigos?aba=bloqueados"))
        self.post("ana", "/comunidade/u/beto/bloquear")
        self.assertIn("post do beto", self.page("ana", "/comunidade"))

    def test_friend_list_visibility(self):
        self.befriend("ana", "beto")
        self.assertEqual(self.c["clara"].get("/comunidade/u/ana/amigos").status_code, 404)   # padrão: só amigos
        self.assertIn("Ana Silva", self.page("beto", "/comunidade/u/beto/amigos"))
        self.assertIn("Beto Silva", self.page("beto", "/comunidade/u/ana/amigos"))

    def test_request_limits(self):
        import friends
        with self.app.app_context():
            db = get_db()
            with db:
                for i in range(friends.REQUESTS_PER_DAY):
                    db.execute("INSERT INTO users(google_sub,email,name,phone_e164) VALUES(?,?,?,?)", (f"x{i}", f"x{i}@example.invalid", "X", f"+5511900000{i:03d}"))
                    uid = db.execute("SELECT last_insert_rowid()").fetchone()[0]
                    db.execute("INSERT INTO friendships(a,b,requested_by,created) VALUES(?,?,?,strftime('%s','now'))", (2, uid, 2))
        self.post("ana", "/comunidade/u/beto/amizade", acao="pedir")
        self.assertIn("Adicionar amigo", self.page("ana", "/comunidade/u/beto"))

    def test_follow_needs_permission(self):
        self.assertEqual(self.post("ana", "/comunidade/u/beto/seguir").status_code, 403)
        self.post("beto", "/comunidade/perfil", handle="beto", name="Beto Silva", allow_followers="1")
        self.assertEqual(self.post("ana", "/comunidade/u/beto/seguir").status_code, 303)

    def test_comment_and_amen_notify_author(self):
        self.post("ana", "/comunidade/publicar", body="peço oração", kind="oracao", audience="publico")
        self.post("beto", "/comunidade/p/1/amem")
        self.post("beto", "/comunidade/p/1/amem")
        self.post("beto", "/comunidade/p/1/amem")
        self.post("clara", "/comunidade/p/1/comentar", body="orando")
        page = self.page("ana", "/comunidade/avisos")
        self.assertEqual(page.count("orou pelo seu pedido"), 1)
        self.assertIn("comentou sua publicação", page)

    # ───────── Sprint 2: idade, fotos, perfil em abas, coluna lateral
    def set_birth(self, uid, value):
        with self.app.app_context():
            db = get_db()
            with db:
                db.execute("UPDATE social_prefs SET birthdate=? WHERE user_id=?", (value, uid))

    def test_age_gate_asks_birthdate_and_blocks_under_12(self):
        from datetime import date
        self.set_birth(2, None)
        first = self.c["ana"].get("/comunidade")
        self.assertEqual(first.status_code, 302)
        self.assertIn("/comunidade/idade", first.headers["Location"])
        early = self.post("ana", "/comunidade/publicar", body="oi", audience="publico")
        self.assertEqual(early.status_code, 303)
        self.assertIn("/comunidade/idade", early.headers["Location"])
        with self.app.app_context():
            self.assertEqual(get_db().execute("SELECT count(*) FROM posts").fetchone()[0], 0)
        self.assertEqual(self.c["ana"].get("/eventos").status_code, 200)              # ver eventos continua livre
        form = self.c["ana"].post("/eventos/novo", data={"csrf_token": "tok"}, headers={"Referer": "http://localhost/eventos"})
        self.assertEqual(form.status_code, 303)                                        # formulário comum vai para a pergunta de idade
        self.assertIn("/comunidade/idade?next=/eventos", form.headers["Location"])
        self.assertIn("Confira a data", self.post("ana", "/comunidade/idade", birthdate="2999-01-01").get_data(as_text=True))
        young = date.today().replace(year=date.today().year - 11, day=1).isoformat()
        self.post("ana", "/comunidade/idade", birthdate=young, next="/comunidade")
        blocked = self.c["ana"].get("/comunidade")
        self.assertEqual(blocked.status_code, 403)
        self.assertIn("12 anos ou mais", blocked.get_data(as_text=True))
        self.assertEqual(self.post("ana", "/comunidade/idade", birthdate="1990-01-01").status_code, 403)   # não dá para trocar a data
        self.assertEqual(self.guest.get("/comunidade").status_code, 200)              # visitante sem conta vê o que é público

    def test_age_page_refuses_outside_redirects(self):
        self.set_birth(2, None)
        r = self.post("ana", "/comunidade/idade", birthdate="1990-01-01", next="//mal.example")
        self.assertEqual(r.status_code, 303)
        self.assertNotIn("mal.example", self.c["ana"].get(r.headers["Location"]).headers.get("Location", ""))

    def test_profile_photo_follows_account_visibility(self):
        import base64
        with self.app.app_context():
            db = get_db()
            with db:
                db.execute("INSERT INTO user_avatars(user_id,mime,data_b64,updated_at) VALUES(2,'image/png',?,1)", (base64.b64encode(b"png").decode(),))
                db.execute("UPDATE user_profiles SET avatar_version=1, visibility='private' WHERE user_id=2")
        self.assertEqual(self.c["beto"].get("/comunidade/foto/2").status_code, 404)    # privado: só amigos
        self.befriend("ana", "beto")
        self.assertEqual(self.c["beto"].get("/comunidade/foto/2").status_code, 200)
        self.assertEqual(self.guest.get("/comunidade/foto/2").status_code, 404)
        self.post("ana", "/comunidade/u/clara/bloquear")
        self.assertEqual(self.c["clara"].get("/comunidade/foto/2").status_code, 404)
        self.assertIn("/comunidade/foto/2?v=1", self.page("beto", "/comunidade/u/ana"))

    def test_profile_tabs_and_birthday_only_for_friends(self):
        self.set_birth(2, "1995-07-09")
        self.post("ana", "/comunidade/perfil", handle="ana", name="Ana Silva", church="Igreja Esperança", birthday_visibility="amigos")
        self.befriend("ana", "beto")
        about = self.page("beto", "/comunidade/u/ana?aba=sobre")
        self.assertIn("Igreja Esperança", about)
        self.assertIn("9 de julho", about)
        self.assertNotIn("1995", about)
        self.assertNotIn("9 de julho", self.page("clara", "/comunidade/u/ana?aba=sobre"))
        self.assertNotIn("Igreja Esperança", self.page("clara", "/comunidade/u/ana?aba=sobre"))   # perfil da conta é privado
        self.assertIn("Beto Silva", self.page("beto", "/comunidade/u/ana?aba=amigos"))
        self.post("ana", "/comunidade/perfil", handle="ana", name="Ana Silva", birthday_visibility="ninguem")
        self.assertNotIn("9 de julho", self.page("beto", "/comunidade/u/ana?aba=sobre"))

    def test_rail_shows_requests_and_friend_birthdays(self):
        from datetime import date, timedelta
        soon = date.today() + timedelta(days=1)
        self.set_birth(3, soon.replace(year=1990).isoformat() if (soon.month, soon.day) != (2, 29) else "1990-03-01")
        self.befriend("ana", "beto")
        self.post("clara", "/comunidade/u/ana/amizade", acao="pedir")
        page = self.page("ana", "/comunidade")
        self.assertIn("Pedidos de amizade", page)
        self.assertIn("Clara Silva", page)
        if (soon.month, soon.day) != (2, 29):
            self.assertIn("faz aniversário amanhã", page)

    # ───────── Sprint 3: grupos públicos, fechados e secretos
    def group_code(self, slug):
        with self.app.app_context():
            return get_db().execute("SELECT invite_code FROM groups WHERE slug=?", (slug,)).fetchone()[0]

    def test_closed_group_hides_posts_and_needs_approval(self):
        self.post("ana", "/comunidade/grupos/novo", kind="comunidade", name="Celula Centro", privacy="fechada")
        self.post("ana", "/comunidade/publicar", body="orem pela minha prova", kind="oracao", group="celula-centro")
        self.assertNotIn("minha prova", self.page(None, "/comunidade/g/celula-centro"))
        self.assertNotIn("minha prova", self.page("beto", "/comunidade"))
        self.assertIn("Celula Centro", self.page("beto", "/comunidade/grupos"))          # fechado: aparece na lista
        self.post("beto", "/comunidade/g/celula-centro/entrar")
        self.assertIn("Pedido enviado", self.page("beto", "/comunidade/g/celula-centro"))
        self.assertNotIn("minha prova", self.page("beto", "/comunidade/g/celula-centro"))
        self.assertIn("pediu para entrar", self.page("ana", "/comunidade/avisos"))
        self.assertEqual(self.post("clara", "/comunidade/g/celula-centro/pedidos/3", acao="aprovar").status_code, 403)
        self.post("ana", "/comunidade/g/celula-centro/pedidos/3", acao="aprovar")
        self.assertIn("minha prova", self.page("beto", "/comunidade/g/celula-centro"))
        self.assertIn("aceitou você no grupo", self.page("beto", "/comunidade/avisos"))
        self.assertEqual(self.post("beto", "/comunidade/publicar", body="x", group="celula-centro").status_code, 303)

    def test_secret_group_only_with_invite(self):
        self.post("ana", "/comunidade/grupos/novo", kind="comunidade", name="Oracao Familia", privacy="secreta")
        self.assertNotIn("Oracao Familia", self.page("beto", "/comunidade/grupos"))
        self.assertEqual(self.c["beto"].get("/comunidade/g/oracao-familia").status_code, 404)
        self.assertEqual(self.post("beto", "/comunidade/g/oracao-familia/entrar").status_code, 404)
        code = self.group_code("oracao-familia")
        self.assertEqual(self.c["beto"].get(f"/comunidade/g/oracao-familia?convite={code}").status_code, 200)
        self.post("beto", "/comunidade/g/oracao-familia/entrar", convite=code)
        self.assertIn("Oracao Familia", self.page("beto", "/comunidade/grupos"))
        self.assertNotIn("Oracao Familia", self.page("clara", "/comunidade/u/beto?aba=sobre"))   # não vaza no perfil
        self.post("ana", "/comunidade/g/oracao-familia/convite")
        self.assertEqual(self.c["clara"].get(f"/comunidade/g/oracao-familia?convite={code}").status_code, 404)  # link antigo morre

    def test_opening_a_group_and_pages_stay_public(self):
        self.post("ana", "/comunidade/grupos/novo", kind="pagina", name="Igreja Teste", privacy="secreta")
        with self.app.app_context():
            self.assertEqual(get_db().execute("SELECT privacy FROM groups WHERE slug='igreja-teste'").fetchone()[0], "publica")
        self.post("ana", "/comunidade/grupos/novo", kind="comunidade", name="Estudo Quarta", privacy="fechada")
        self.post("beto", "/comunidade/g/estudo-quarta/entrar")
        self.assertEqual(self.post("beto", "/comunidade/g/estudo-quarta/privacidade", privacy="publica").status_code, 403)
        self.post("ana", "/comunidade/g/estudo-quarta/privacidade", privacy="publica")
        self.assertIn("Participando", self.page("beto", "/comunidade/g/estudo-quarta"))     # pedidos pendentes entram

    # ───────── Sprint 3: criação de comunidades e páginas
    def form(self, who, url, pairs):
        from werkzeug.datastructures import MultiDict
        return self.c[who].post(url, data=MultiDict([("csrf_token", "tok"), *pairs]))

    def test_community_wizard_saves_rules_questions_and_private_meeting(self):
        r = self.form("ana", "/comunidade/grupos/novo", [("kind", "comunidade"), ("template", "celula"), ("name", "Celula Norte"), ("about", "Toda quinta"),
                     ("privacy", "fechada"), ("rules", "respeito"), ("rules", "oracao_fica"), ("custom_rule", "Chegue no horário"),
                     ("question", "Qual sua igreja?"), ("post_mode", "aprovacao"), ("meet_day", "3"), ("meet_time", "20:00"), ("meet_place", "Rua das Flores 120")])
        self.assertEqual(r.status_code, 303)
        owner_view = self.page("ana", "/comunidade/g/celula-norte?aba=sobre")
        self.assertIn("Chegue no horário", owner_view)
        self.assertIn("Quinta, 20:00 · Rua das Flores 120", owner_view)
        outsider = self.page("beto", "/comunidade/g/celula-norte")
        self.assertNotIn("Rua das Flores", outsider)
        self.assertIn("local visível para membros", outsider)
        self.assertIn("Qual sua igreja?", outsider)
        self.form("beto", "/comunidade/g/celula-norte/entrar", [("resposta", "Igreja Esperança")])
        self.assertIn("Igreja Esperança", self.page("ana", "/comunidade/g/celula-norte"))
        self.post("ana", "/comunidade/g/celula-norte/pedidos/3", acao="aprovar")
        self.post("beto", "/comunidade/publicar", body="texto para aprovar", group="celula-norte")
        self.assertNotIn("texto para aprovar", self.page("beto", "/comunidade/g/celula-norte"))
        self.assertIn("Aguardando aprovação", self.page("ana", "/comunidade/g/celula-norte"))
        with self.app.app_context():
            post_id = get_db().execute("SELECT id FROM posts WHERE body='texto para aprovar'").fetchone()[0]
        self.assertEqual(self.post("beto", f"/comunidade/g/celula-norte/aprovar/{post_id}", acao="publicar").status_code, 403)
        self.post("ana", f"/comunidade/g/celula-norte/aprovar/{post_id}", acao="publicar")
        self.assertIn("texto para aprovar", self.page("beto", "/comunidade/g/celula-norte"))

    def test_page_links_are_validated_and_only_staff_posts(self):
        bad = self.form("ana", "/comunidade/grupos/novo", [("kind", "pagina"), ("category", "musica"), ("name", "Banda Luz"), ("action", "ouvir"), ("action_url", "javascript:alert(1)")])
        self.assertEqual(bad.status_code, 400)
        self.assertIn("Confira o link", bad.get_data(as_text=True))
        self.form("ana", "/comunidade/grupos/novo", [("kind", "pagina"), ("category", "musica"), ("name", "Banda Luz"), ("action", "ouvir"),
                  ("action_url", "open.spotify.com/artist/x"), ("instagram", "@bandaluz")])
        page = self.page("beto", "/comunidade/g/banda-luz")
        self.assertIn("https://open.spotify.com/artist/x", page)
        self.assertIn("@bandaluz", page)
        self.post("beto", "/comunidade/g/banda-luz/entrar")
        self.post("beto", "/comunidade/publicar", body="posso?", group="banda-luz")
        self.assertNotIn("posso?", self.page("beto", "/comunidade/g/banda-luz"))

    def test_edit_transfer_and_close(self):
        self.post("ana", "/comunidade/grupos/novo", kind="comunidade", name="Louvor Sede", privacy="publica")
        self.post("beto", "/comunidade/g/louvor-sede/entrar")
        self.assertEqual(self.c["beto"].get("/comunidade/g/louvor-sede/editar").status_code, 403)
        self.post("ana", "/comunidade/g/louvor-sede/equipe", handle="beto", acao="promover")
        self.assertEqual(self.c["beto"].get("/comunidade/g/louvor-sede/editar").status_code, 200)
        self.post("beto", "/comunidade/g/louvor-sede/editar", name="Louvor da Sede", about="Ensaios")
        self.assertIn("Louvor da Sede", self.page(None, "/comunidade/g/louvor-sede"))
        self.assertEqual(self.post("beto", "/comunidade/g/louvor-sede/transferir", user_id="2").status_code, 403)
        self.post("ana", "/comunidade/g/louvor-sede/transferir", user_id="3")
        self.assertIn("passou para você", self.page("beto", "/comunidade/avisos"))
        self.assertEqual(self.post("ana", "/comunidade/g/louvor-sede/encerrar", confirmar="louvor-sede").status_code, 403)
        self.assertEqual(self.post("beto", "/comunidade/g/louvor-sede/encerrar", confirmar="errado").status_code, 403)
        self.post("beto", "/comunidade/g/louvor-sede/encerrar", confirmar="louvor-sede")
        self.assertEqual(self.c["clara"].get("/comunidade/g/louvor-sede").status_code, 404)


if __name__ == "__main__":
    unittest.main()


class BellPanelKindsTest(FriendsTest):
    """O painel do sino abre com qualquer tipo de aviso e leva cada um para uma página que existe."""

    def notify(self, uid, kind, actor=None, ref=None):
        with self.app.app_context():
            db = get_db()
            with db:
                db.execute("INSERT INTO notifications(user_id,kind,actor_id,ref,created) VALUES(?,?,?,?,1)", (uid, kind, actor, ref))

    def url(self, endpoint, **values):
        from flask import url_for
        with self.app.test_request_context():
            return url_for(endpoint, **values)

    def test_story_removed_without_actor_opens_the_panel(self):
        self.notify(2, "story_retirado", None, 7)
        panel = self.c["ana"].get("/comunidade/avisos/painel")
        self.assertEqual(panel.status_code, 200)
        text = panel.get_data(as_text=True)
        self.assertNotIn("None", text)
        self.assertIn(f'href="{self.url("friends.notifications_page")}"', text)

    def test_story_mention_and_cancelled_live_link_to_pages_that_open(self):
        self.notify(2, "story_mencao", 3, 7)
        self.notify(2, "live_cancelada", None, 9)
        panel = self.page("ana", "/comunidade/avisos/painel")
        self.assertIn(f'href="{self.url("social.story_open", story_id=7)}"', panel)
        self.assertNotIn(f'href="{self.url("social.post_page", post_id=7)}"', panel)
        self.assertNotIn(f'href="{self.url("social.live_room", live_id=9)}"', panel)
        self.assertNotIn(f'href="{self.url("social.live_room", live_id=9)}"', self.page("ana", "/comunidade/avisos"))
