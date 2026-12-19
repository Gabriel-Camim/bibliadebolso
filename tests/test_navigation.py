"""Navegação do site: menus, aba marcada, caminhos de volta e redirecionamentos depois de ações."""
import time
import unittest

from app import create_app
from community import _flag
from core import get_db


class NavigationTest(unittest.TestCase):
    def setUp(self):
        import pathlib
        import tempfile
        self.dir = pathlib.Path(tempfile.mkdtemp())
        self.app = create_app({"TESTING": True, "SECRET_KEY": "x" * 40, "DATABASE": self.dir / "t.sqlite3",
                               "APP_DATA_DIR": str(self.dir), "OWNER_GOOGLE_SUB": "dono"})
        with self.app.app_context():
            db = get_db()
            with db:
                for i, sub in enumerate(("dono", "ana", "beto"), start=1):
                    db.execute("INSERT INTO users(google_sub,email,name,phone_e164,tutorial_seen) VALUES(?,?,?,?,1)",
                               (sub, f"{sub}@example.invalid", sub.title() + " Silva", f"+551198765432{i}"))
                    db.execute("INSERT INTO social_prefs(user_id,birthdate) VALUES(?,'1990-01-01')", (i,))
                db.execute("INSERT INTO community_settings(key,value) VALUES('enabled','1')")
                now = int(time.time())
                db.execute("INSERT INTO groups(kind,slug,name,owner_id,created) VALUES('comunidade','jovens','Jovens da Esperança',2,?)", (now,))
                db.execute("INSERT INTO group_members(group_id,user_id,role,created) VALUES(1,2,'dono',?)", (now,))
                db.execute("""INSERT INTO posts(user_id,group_id,as_page,kind,body,created,audience,hidden)
                              VALUES(2,1,0,'post','Estudo de quarta',?,'publico',0)""", (now,))
                db.execute("""INSERT INTO posts(user_id,group_id,as_page,kind,body,created,audience,hidden)
                              VALUES(2,NULL,0,'post','Bom dia',?,'publico',0)""", (now,))
        _flag[0] = 0.0
        self.ana, self.beto, self.guest = (self.client(i) for i in (2, 3, None))

    def client(self, uid):
        c = self.app.test_client()
        with c.session_transaction() as s:
            s["_csrf"] = "tok"
            if uid:
                s["user_id"] = uid
        return c

    def set_community(self, on):
        with self.app.app_context():
            db = get_db()
            with db:
                db.execute("UPDATE community_settings SET value=? WHERE key='enabled'", ("1" if on else "0",))
        _flag[0] = 0.0

    def test_community_is_a_main_destination(self):
        page = self.ana.get("/hoje").get_data(as_text=True)
        top = page.split('<nav class="main-nav"', 1)[1].split("</nav>", 1)[0]
        self.assertIn(">Comunidade</a>", top)
        self.assertNotIn(">Loja", top)                                   # a loja vira a sacola com nome
        self.assertIn('class="shop-launch"', page)
        tabbar = page.split('<nav class="tabbar"', 1)[1].split("</nav>", 1)[0]
        self.assertIn("<span>Comunidade</span>", tabbar)
        self.assertLessEqual(tabbar.count("<a "), 5)                  # no máximo cinco destinos no celular
        # Com a Comunidade, Praticar sai da barra mas não some: fica no menu do celular (sem data-tab, que o esconderia),
        # no topo do computador e dentro de Hoje; as telas de prática acendem a aba Hoje.
        self.assertNotIn("<span>Praticar</span>", tabbar)
        menu = page.split('class="menu-group menu-destinations"', 1)[1].split("</nav>", 1)[0]
        self.assertRegex(menu, r'href="/praticar" data-nav="praticar" >Praticar</a>|href="/praticar" data-nav="praticar"\s*>Praticar')
        self.assertIn('href="/praticar"', page.split('<main id="conteudo"', 1)[1])   # "Mais para praticar" em Hoje
        practice = self.ana.get("/praticar").get_data(as_text=True).split('<nav class="tabbar"', 1)[1].split("</nav>", 1)[0]
        self.assertRegex(practice, r'aria-current="page">\s*<svg[^>]*>.*?</svg><span>Hoje</span>')
        # sem comunidade, Praticar volta para a barra
        self.set_community(False)
        tabbar = self.ana.get("/hoje").get_data(as_text=True).split('<nav class="tabbar"', 1)[1].split("</nav>", 1)[0]
        self.assertIn("<span>Praticar</span>", tabbar)
        self.assertNotIn("Comunidade", tabbar)
        self.assertLessEqual(tabbar.count("<a "), 5)

    def test_community_keeps_the_site_tabbar(self):
        """No celular a pessoa nunca fica presa na comunidade: a barra do site continua, com a aba Comunidade marcada."""
        page = self.ana.get("/comunidade").get_data(as_text=True)
        tabbar = page.split('<nav class="tabbar"', 1)[1].split("</nav>", 1)[0]
        self.assertIn("<span>Bíblia</span>", tabbar)
        self.assertRegex(tabbar, r'aria-current="page">\s*<svg[^>]*>.*?</svg><span>Comunidade</span>'.replace("\\s*", "\\s*"))
        self.assertIn('class="cm-tabs cm-strip"', page)
        self.assertIn('class="cm-fab"', page)
        self.assertNotIn('class="cm-bar"', page)
        # Eventos e grupos de oração também acendem a aba Comunidade
        events = self.ana.get("/eventos").get_data(as_text=True)
        self.assertIn('data-nav="comunidade" data-tab aria-current="page"', events)

    def test_achievements_light_up_the_today_tab(self):
        page = self.ana.get("/jornada/conquistas").get_data(as_text=True)
        self.assertIn('data-nav="hoje" data-tab aria-current="page"', page)

    def test_group_post_goes_back_to_its_group(self):
        page = self.guest.get("/comunidade/p/1").get_data(as_text=True)
        self.assertIn('href="/comunidade/g/jovens">← Jovens da Esperança', page)
        self.assertIn('href="/comunidade">← Comunidade', self.guest.get("/comunidade/p/2").get_data(as_text=True))

    def test_back_paths_must_stay_on_this_site(self):
        r = self.ana.post("/comunidade/post/2/denunciar", data={"csrf_token": "tok", "reason": "spam", "voltar": "https://example.com/x"})
        self.assertEqual(r.headers["Location"], "/comunidade")
        r = self.ana.post("/comunidade/post/2/denunciar", data={"csrf_token": "tok", "reason": "spam", "voltar": "//example.com"})
        self.assertEqual(r.headers["Location"], "/comunidade")
        r = self.ana.post("/comunidade/p/2/apagar", data={"csrf_token": "tok", "voltar": "https://example.com/x"})
        self.assertEqual(r.headers["Location"], "/comunidade")

    def test_deleting_from_the_post_page_does_not_go_back_to_it(self):
        r = self.ana.post("/comunidade/p/1/apagar", data={"csrf_token": "tok", "voltar": "/comunidade/p/1"})
        self.assertEqual(r.headers["Location"], "/comunidade")

    def test_guest_action_returns_to_the_page_after_login(self):
        """Visitante que toca em Amém entra e volta para a publicação, não para /conta."""
        r = self.guest.post("/comunidade/p/2/amem", data={"csrf_token": "tok"}, headers={"Referer": "http://localhost/comunidade/p/2"})
        self.assertIn("next=/comunidade/p/2", r.headers["Location"].replace("%2F", "/"))
        r = self.guest.post("/comunidade/p/2/amem", data={"csrf_token": "tok"}, headers={"Referer": "https://outro.site/armadilha"})
        self.assertIn("next=/conta", r.headers["Location"].replace("%2F", "/"))

    def test_old_public_profile_points_to_the_community_profile(self):
        self.ana.post("/comunidade/publicar", data={"csrf_token": "tok", "body": "Oi"})      # ganha um @ automático
        with self.app.app_context():
            db = get_db()
            with db:
                db.execute("UPDATE user_profiles SET visibility='public' WHERE user_id=2")
            handle = db.execute("SELECT handle FROM user_profiles WHERE user_id=2").fetchone()["handle"]
        r = self.guest.get(f"/u/{handle}")
        self.assertEqual((r.status_code, r.headers["Location"]), (302, f"/comunidade/u/{handle}"))
        self.set_community(False)
        self.assertEqual(self.guest.get(f"/u/{handle}").status_code, 200)


if __name__ == "__main__":
    unittest.main()
