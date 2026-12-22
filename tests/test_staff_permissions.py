"""Permissões da equipe: para cada permissão, quem tem pode e quem não tem recebe 403/404.

Atores em cada rodada (uma permissão P por vez):
  ana    responsável pela página (pode tudo)
  dono   dono do site (pode tudo)
  davi   'mod' antigo (tudo menos gerir a equipe e a arrecadação)
  beto   papel só com P
  clara  papel com TODAS as outras permissões, menos P (prova que nenhuma outra permissão abre a porta de P)
  eva    só segue a página
"""
import unittest

from werkzeug.datastructures import MultiDict

import staff
import test_friends
from core import get_db

EVA = 6
AUTOR = 7          # escreve as publicações e comentários de teste; não é ator de nenhuma checagem


class StaffBase(unittest.TestCase):
    client, post, page = test_friends.FriendsTest.client, test_friends.FriendsTest.post, test_friends.FriendsTest.page

    def setUp(self):
        test_friends.FriendsTest.setUp(self)
        with self.app.app_context():
            with get_db() as db:
                db.execute("INSERT INTO users(google_sub,email,name,phone_e164) VALUES('eva','eva@example.invalid','Eva Silva','+5511987654399')")
                db.execute("INSERT INTO user_profiles(user_id,handle,display_name) VALUES(?,?,?)", (EVA, "eva", "Eva Silva"))
                db.execute("INSERT INTO social_prefs(user_id,birthdate) VALUES(?,'1990-01-01')", (EVA,))
                db.execute("INSERT INTO users(google_sub,email,name,phone_e164) VALUES('autor','autor@example.invalid','Autor Silva','+5511987654398')")
                db.execute("INSERT INTO user_profiles(user_id,handle,display_name) VALUES(?,?,?)", (AUTOR, "autor", "Autor Silva"))
        self.c["eva"] = self.client(EVA)
        pairs = [("csrf_token", "tok"), ("name", "Igreja Batista Esperança"), ("city", "Joinville"), ("uf", "SC"), ("denomination", "Batista"),
                 ("svc_day", "6"), ("svc_time", "18:00"), ("svc_kind", "culto"), ("svc_label", "Culto da família"),
                 ("address", "Rua do Príncipe, 500"), ("lat", "-26.3"), ("lng", "-48.84")]
        self.assertEqual(self.c["ana"].post("/comunidade/igrejas/nova", data=MultiDict(pairs)).status_code, 303)
        with self.app.app_context():
            db = get_db()
            row = db.execute("SELECT id, slug FROM groups ORDER BY id DESC").fetchone()
            self.gid, self.slug = row["id"], row["slug"]
            with db:
                for uid in (3, 4, 5, EVA):
                    db.execute("INSERT INTO group_members(group_id,user_id,role,created) VALUES(?,?,?,0)", (self.gid, uid, "mod" if uid == 5 else "membro"))
        self.url = f"/comunidade/g/{self.slug}"

    def sql(self, statement, args=()):
        with self.app.app_context():
            db = get_db()
            with db:
                cur = db.execute(statement, args)
                return cur.lastrowid

    def one(self, statement, args=()):
        with self.app.app_context():
            return get_db().execute(statement, args).fetchone()

    def give(self, user_id, keys, name=None, status="ativo"):
        """Põe a pessoa num papel com exatamente estas permissões (direto no banco; o convite é testado à parte)."""
        name = name or "Papel " + "-".join(sorted(keys))
        with self.app.app_context():
            db = get_db()
            staff.roles(db, self.gid)
            with db:
                db.execute("INSERT OR IGNORE INTO staff_roles(group_id,name,perms,created) VALUES(?,?,?,0)", (self.gid, name, ",".join(keys)))
                rid = db.execute("SELECT id FROM staff_roles WHERE group_id=? AND name=?", (self.gid, name)).fetchone()["id"]
                db.execute("UPDATE staff_roles SET perms=? WHERE id=?", (",".join(keys), rid))
                db.execute("INSERT OR REPLACE INTO staff_members(group_id,user_id,role_id,status,invited_by,created) VALUES(?,?,?,?,2,0)",
                           (self.gid, user_id, rid, status))
        return rid

    def role_id(self, name):
        with self.app.app_context():
            db = get_db()
            staff.roles(db, self.gid)
            return db.execute("SELECT id FROM staff_roles WHERE group_id=? AND name=?", (self.gid, name)).fetchone()["id"]

    def new_post(self, hidden=0, user_id=AUTOR):
        return self.sql("INSERT INTO posts(user_id,group_id,as_page,kind,body,created,audience,hidden) VALUES(?,?,0,'post','texto de teste',1,'publico',?)",
                        (user_id, self.gid, hidden))


class PermissionMatrixTest(StaffBase):
    def actions(self):
        """{permissão: [(nome, função(quem) -> True se a ação foi aceita)]}. Cada função prepara o próprio alvo."""
        url = self.url
        ok = (200, 303)

        def publish(who):
            before = self.one("SELECT count(*) AS n FROM posts WHERE group_id=? AND as_page=1", (self.gid,))["n"]
            self.post(who, "/comunidade/publicar", body=f"aviso de {who}", group=self.slug)
            return self.one("SELECT count(*) AS n FROM posts WHERE group_id=? AND as_page=1", (self.gid,))["n"] == before + 1

        def pinned_ok(who):
            pid = self.new_post()
            status = self.post(who, f"/comunidade/p/{pid}/fixar").status_code
            done = self.one("SELECT 1 FROM post_pins WHERE post_id=?", (pid,)) is not None
            self.sql("DELETE FROM post_pins")
            self.assertEqual(done, status == 303)
            return done

        def autopost(who):
            return self.post(who, url + "/painel/automaticas", auto_live="1").status_code in ok

        def approve(who):
            pid = self.new_post(hidden=2)
            status = self.post(who, f"{url}/aprovar/{pid}", acao="publicar").status_code
            done = self.one("SELECT hidden FROM posts WHERE id=?", (pid,))["hidden"] == 0
            self.assertEqual(done, status == 303)
            return done

        def delete_post(who):
            pid = self.new_post()
            self.post(who, f"/comunidade/p/{pid}/apagar")
            return self.one("SELECT 1 FROM posts WHERE id=?", (pid,)) is None

        def delete_comment(who):
            pid = self.new_post()
            cid = self.sql("INSERT INTO post_comments(post_id,user_id,body,created) VALUES(?,?,'comentário',1)", (pid, AUTOR))
            self.post(who, f"/comunidade/c/{cid}/apagar")
            return self.one("SELECT 1 FROM post_comments WHERE id=?", (cid,)) is None

        def report(who):
            pid = self.new_post()
            self.sql("INSERT INTO community_reports(kind,target_id,reporter_id,reason,note,created,group_id) VALUES('post',?,?,'spam','',1,?)", (pid, EVA, self.gid))
            status = self.post(who, url + "/denuncias", kind="post", target=str(pid), acao="retirar").status_code
            done = self.one("SELECT hidden FROM posts WHERE id=?", (pid,))["hidden"] == 1
            self.assertEqual(done, status == 303)
            return done

        def see_requests(who):
            r = self.c[who].get(url + "/igreja/membros")
            return r.status_code == 200 and "Pedidos (" in r.get_data(as_text=True)

        def confirm_member(who):
            self.sql("DELETE FROM church_members WHERE user_id=?", (EVA,))
            self.sql("""INSERT INTO church_members(group_id,user_id,status,visibility,consent_version,consent_at,requested_at)
                        VALUES(?,?,'pendente','igreja',1,1,1)""", (self.gid, EVA))
            status = self.post(who, f"{url}/igreja/membros/{EVA}", acao="aprovar").status_code
            done = self.one("SELECT status FROM church_members WHERE user_id=?", (EVA,))["status"] == "ativo"
            self.assertEqual(done, status == 303)
            return done

        def remove_member(who):
            self.sql("DELETE FROM church_members WHERE user_id=?", (EVA,))
            self.sql("""INSERT INTO church_members(group_id,user_id,status,visibility,consent_version,consent_at,requested_at)
                        VALUES(?,?,'ativo','igreja',1,1,1)""", (self.gid, EVA))
            self.post(who, f"{url}/igreja/membros/{EVA}", acao="remover")
            return self.one("SELECT 1 FROM church_members WHERE user_id=?", (EVA,)) is None

        def set_title(who):
            self.sql("DELETE FROM church_members WHERE user_id=?", (EVA,))
            self.sql("""INSERT INTO church_members(group_id,user_id,status,visibility,consent_version,consent_at,requested_at)
                        VALUES(?,?,'ativo','igreja',1,1,1)""", (self.gid, EVA))
            self.post(who, f"{url}/igreja/membros/{EVA}", acao="cargo", cargo="lider", titulo="Líder")
            return self.one("SELECT role FROM church_members WHERE user_id=?", (EVA,))["role"] == "lider"

        def invite_screen(who):
            return self.c[who].get(url + "/igreja/convite").status_code == 200

        def invite_qr(who):
            return self.c[who].get(url + "/igreja/qr.svg").status_code == 200

        def swap_invite(who):
            before = self.one("SELECT invite_code FROM groups WHERE id=?", (self.gid,))["invite_code"]
            status = self.post(who, url + "/convite").status_code
            done = self.one("SELECT invite_code FROM groups WHERE id=?", (self.gid,))["invite_code"] != before
            self.assertEqual(done, status == 303)
            return done

        def edit_screen(who):
            return self.c[who].get(url + "/editar").status_code == 200

        def edit_save(who):
            self.post(who, url + "/editar", name="Igreja Batista Esperança", about=f"editado por {who}")
            return self.one("SELECT about FROM groups WHERE id=?", (self.gid,))["about"] == f"editado por {who}"

        def church_screen(who):
            return self.c[who].get(url + "/igreja/editar").status_code == 200

        def church_save(who):
            self.c[who].post(url + "/igreja/editar", data=MultiDict([("csrf_token", "tok"), ("denomination", "Batista"), ("visitor_note", f"recado de {who}"),
                                                                    ("svc_day", "6"), ("svc_time", "18:00"), ("svc_kind", "culto")]))
            return self.one("SELECT visitor_note FROM church_profiles WHERE group_id=?", (self.gid,))["visitor_note"] == f"recado de {who}"

        def events_listed(who):
            import events
            with self.app.app_context():
                db = get_db()
                user = db.execute("SELECT * FROM users WHERE google_sub=?", (who,)).fetchone()
                return self.gid in [g["id"] for g in events.staff_groups(db, user)]

        def events_manage(who):
            import events
            with self.app.app_context():
                db = get_db()
                user = db.execute("SELECT * FROM users WHERE google_sub=?", (who,)).fetchone()
                return events.can_manage(db, {"user_id": 999, "group_id": self.gid}, user, site_owner=False)

        def log_screen(who):
            return self.c[who].get(url + "/equipe/registro").status_code == 200

        def invite_form(who):
            r = self.c[who].get(url + "/equipe/papeis")
            return r.status_code == 200 and "Enviar convite" in r.get_data(as_text=True)

        def create_role(who):
            status = self.post(who, url + "/equipe/papeis", acao="papel_criar", nome=f"Novo de {who}", perm="chat").status_code
            done = self.one("SELECT 1 FROM staff_roles WHERE group_id=? AND name=?", (self.gid, f"Novo de {who}")) is not None
            self.sql("DELETE FROM staff_roles WHERE name=?", (f"Novo de {who}",))
            self.assertEqual(done, status == 303)
            return done

        def invite_person(who):
            self.sql("DELETE FROM staff_members WHERE user_id=?", (EVA,))
            self.post(who, url + "/equipe/papeis", acao="convidar", handle="eva", papel=str(self.role_id("Moderação do chat")))
            done = self.one("SELECT 1 FROM staff_members WHERE user_id=?", (EVA,)) is not None
            self.sql("DELETE FROM staff_members WHERE user_id=?", (EVA,))
            return done

        def fund_screen(who):
            return self.c[who].get(url + "/arrecadacao").status_code == 200

        def fund_create(who):
            title = f"Campanha de {who}"
            status = self.post(who, url + "/arrecadacao/nova", title=title, goal="1000").status_code
            done = self.one("SELECT 1 FROM fund_campaigns WHERE title=?", (title,)) is not None
            self.assertEqual(done, status == 303)
            return done

        def fund_target():
            return self.sql("""INSERT INTO fund_campaigns(group_id,title,goal_cents,status,fee_bps,fee_fixed,created,updated,published)
                               VALUES(?,'Campanha alvo',100000,'aberta',500,0,1,1,1)""", (self.gid,))

        def fund_edit(who):
            cid = fund_target()
            self.post(who, f"/comunidade/campanha/{cid}/editar", acao="pausar")
            return self.one("SELECT status FROM fund_campaigns WHERE id=?", (cid,))["status"] == "pausada"

        def fund_news(who):
            cid = fund_target()
            self.post(who, f"/comunidade/campanha/{cid}/novidade", body="As telhas chegaram hoje.")
            return self.one("SELECT 1 FROM fund_updates WHERE campaign_id=?", (cid,)) is not None

        def fund_gifts(who):
            return self.c[who].get(f"/comunidade/campanha/{fund_target()}/contribuicoes").status_code == 200

        def can_only(perm):
            def check(who):
                with self.app.app_context():
                    db = get_db()
                    user = db.execute("SELECT * FROM users WHERE google_sub=?", (who,)).fetchone()
                    return staff.can(db, self.gid, user, perm)
            return check

        return {
            "publicar": [("publicar em nome da página", publish), ("fixar", pinned_ok), ("publicações automáticas", autopost)],
            "moderar": [("aprovar publicação", approve), ("apagar publicação alheia", delete_post), ("apagar comentário alheio", delete_comment),
                        ("decidir denúncia", report)],
            "membros": [("ver pedidos", see_requests), ("confirmar membro", confirm_member), ("remover membro", remove_member), ("cargo", set_title),
                        ("tela do convite", invite_screen), ("QR do convite", invite_qr), ("trocar link de convite", swap_invite)],
            "editar": [("tela de editar", edit_screen), ("salvar edição", edit_save), ("tela de cultos", church_screen), ("salvar cultos", church_save)],
            "eventos": [("grupo na lista de organizadores", events_listed), ("gerir evento do grupo", events_manage)],
            "equipe": [("registro", log_screen), ("formulário de convite", invite_form), ("criar papel", create_role), ("convidar", invite_person)],
            "arrecadacao": [("tela", fund_screen), ("criar campanha", fund_create), ("pausar campanha", fund_edit), ("novidade", fund_news),
                            ("ver contribuições", fund_gifts)],
            "chat": [("staff.can chat", can_only("chat"))], "cursos": [("staff.can cursos", can_only("cursos"))],
            "lives": [("staff.can lives", can_only("lives"))],
        }

    def test_each_permission_opens_only_its_own_doors(self):
        actions = self.actions()
        self.assertEqual(set(actions), set(staff.PERMS))                 # nenhuma permissão fica sem prova
        self.sql("UPDATE group_details SET post_mode='equipe' WHERE group_id=?", (self.gid,))
        for perm, checks in actions.items():
            others = [k for k in staff.PERMS if k != perm]
            # quem tem 'equipe' só dá e cria papel dentro das próprias permissões: para ter o que dar, o papel leva também 'chat'
            self.give(3, [perm, "chat"] if perm == "equipe" else [perm], "Só uma")
            self.give(4, others, "Todas as outras")
            for name, check in checks:
                # o dono do site pode tudo nas telas, mas não aparece como organizador de eventos de grupos de que não participa
                site_owner_counts = name not in ("gerir evento do grupo", "grupo na lista de organizadores")
                expected = {"ana": True, "dono": site_owner_counts, "davi": perm not in ("equipe", "arrecadacao"), "beto": True, "clara": False, "eva": False}
                for who, allowed in expected.items():
                    with self.subTest(perm=perm, action=name, who=who):
                        self.assertEqual(bool(check(who)), allowed)

    def test_status_codes_for_those_without_permission(self):
        """Quem não tem a permissão recebe 403 (ou 404 quando a tela nem deve existir para a pessoa); visitante sem conta vai ao login."""
        self.give(3, ["chat"], "Só chat")
        pid = self.new_post(hidden=2)
        url = self.url
        for who in ("beto", "eva"):
            for method, path, data, code in (
                    ("post", f"{url}/aprovar/{pid}", {"acao": "publicar"}, 403), ("post", f"/comunidade/p/{pid}/apagar", {}, 403),
                    ("post", url + "/denuncias", {"kind": "post", "target": str(pid)}, 403), ("get", url + "/igreja/membros", {}, 404),
                    ("post", f"{url}/igreja/membros/{EVA if who == 'beto' else 3}", {"acao": "aprovar"}, 403), ("post", url + "/convite", {}, 403),
                    ("get", url + "/editar", {}, 403), ("post", url + "/editar", {"name": "x"}, 403), ("get", url + "/igreja/editar", {}, 403),
                    ("post", url + "/igreja/editar", {}, 403), ("get", url + "/equipe/registro", {}, 403),
                    ("post", url + "/equipe/papeis", {"acao": "papel_criar", "nome": "X", "perm": "chat"}, 403),
                    ("post", url + "/equipe/papeis", {"acao": "convidar", "handle": "eva", "papel": "1"}, 403),
                    ("post", url + "/painel/automaticas", {}, 403), ("post", f"/comunidade/p/{self.new_post()}/fixar", {}, 403),
                    ("post", url + "/transferir", {"user_id": "3"}, 403), ("post", url + "/encerrar", {"confirmar": self.slug}, 403),
                    ("post", url + "/privacidade", {"privacy": "fechada"}, 403), ("post", url + "/equipe", {"handle": "eva", "acao": "promover"}, 403)):
                with self.subTest(who=who, path=path):
                    r = self.post(who, path, **data) if method == "post" else self.c[who].get(path)
                    self.assertEqual(r.status_code, code)
        self.assertEqual(self.c["eva"].get(url + "/painel").status_code, 403)           # quem só segue não tem painel
        self.assertEqual(self.c["eva"].get(url + "/equipe/papeis").status_code, 403)
        self.assertEqual(self.c["beto"].get(url + "/painel").status_code, 200)          # qualquer papel abre o painel
        for path in ("/painel", "/equipe/papeis", "/equipe/registro"):
            self.assertIn("/entrar", self.guest.get(url + path).headers.get("Location", ""))
        self.assertEqual(self.one("SELECT hidden FROM posts WHERE id=?", (pid,))["hidden"], 2)
        self.assertEqual(self.one("SELECT role FROM group_members WHERE group_id=? AND user_id=?", (self.gid, EVA))["role"], "membro")

    def test_owner_only_actions_stay_with_the_owner(self):
        """Transferir, encerrar, privacidade e a rota antiga de promover: nem a Administração (todas as permissões) nem o 'mod' antigo."""
        self.give(3, list(staff.PERMS), "Administração")
        community = self.sql("INSERT INTO groups(kind,slug,name,about,owner_id,created,privacy,invite_code) VALUES('comunidade','celula','Célula','',2,0,'publica','abc')")
        self.sql("INSERT INTO group_members(group_id,user_id,role,created) VALUES(?,2,'dono',0)", (community,))
        self.sql("INSERT INTO group_members(group_id,user_id,role,created) VALUES(?,3,'mod',0)", (community,))
        for who in ("beto", "davi"):
            self.assertEqual(self.post(who, self.url + "/transferir", user_id="3").status_code, 403)
            self.assertEqual(self.post(who, self.url + "/encerrar", confirmar=self.slug).status_code, 403)
            self.assertEqual(self.post(who, self.url + "/equipe", handle="eva", acao="promover").status_code, 403)
        self.assertEqual(self.post("beto", "/comunidade/g/celula/privacidade", privacy="fechada").status_code, 403)
        row = self.one("SELECT owner_id, hidden FROM groups WHERE id=?", (self.gid,))
        self.assertEqual((row["owner_id"], row["hidden"]), (2, 0))
        self.assertEqual(self.post("ana", self.url + "/equipe", handle="eva", acao="promover").status_code, 303)      # a rota antiga segue valendo para o dono
        self.assertEqual(self.one("SELECT role FROM group_members WHERE group_id=? AND user_id=?", (self.gid, EVA))["role"], "mod")
        self.assertEqual(self.post("ana", "/comunidade/g/celula/privacidade", privacy="fechada").status_code, 303)
        self.assertEqual(self.post("ana", self.url + "/transferir", user_id="3").status_code, 303)
        self.assertEqual(self.one("SELECT owner_id FROM groups WHERE id=?", (self.gid,))["owner_id"], 3)
        self.assertIsNone(self.one("SELECT 1 FROM staff_members WHERE group_id=? AND user_id=3", (self.gid,)))       # o novo responsável não fica em staff_members

    def test_invited_person_has_no_power_until_accepting(self):
        self.give(3, list(staff.PERMS), "Administração", status="convidado")
        self.assertEqual(self.c["beto"].get(self.url + "/painel").status_code, 403)
        self.assertEqual(self.c["beto"].get(self.url + "/editar").status_code, 403)
        self.assertEqual(self.c["beto"].get(self.url + "/igreja/membros").status_code, 404)
        with self.app.app_context():
            self.assertNotIn(3, staff.holders(get_db(), self.gid, "membros"))

    def test_role_in_one_group_gives_nothing_in_another(self):
        self.give(3, list(staff.PERMS), "Administração")
        other = self.sql("INSERT INTO groups(kind,slug,name,about,owner_id,created,privacy,invite_code) VALUES('pagina','outra','Outra página','',4,0,'publica','abc')")
        self.sql("INSERT INTO group_members(group_id,user_id,role,created) VALUES(?,4,'dono',0)", (other,))
        self.sql("INSERT INTO group_members(group_id,user_id,role,created) VALUES(?,3,'membro',0)", (other,))
        for path in ("/painel", "/editar", "/equipe/papeis", "/equipe/registro"):
            self.assertEqual(self.c["beto"].get("/comunidade/g/outra" + path).status_code, 403)
        # e o id de um papel de outro grupo não serve para convidar aqui
        foreign = self.sql("INSERT INTO staff_roles(group_id,name,perms,created) VALUES(?,'Externo','publicar,moderar',0)", (other,))
        self.assertEqual(self.post("ana", self.url + "/equipe/papeis", acao="convidar", handle="eva", papel=str(foreign)).status_code, 404)

    def test_closed_community_requests_need_membros(self):
        gid = self.sql("INSERT INTO groups(kind,slug,name,about,owner_id,created,privacy,invite_code) VALUES('comunidade','jovens','Jovens','',2,0,'fechada','abc')")
        self.sql("INSERT INTO group_members(group_id,user_id,role,created) VALUES(?,2,'dono',0)", (gid,))
        for uid in (3, 4):
            self.sql("INSERT INTO group_members(group_id,user_id,role,created) VALUES(?,?,'membro',0)", (gid, uid))
        with self.app.app_context():
            staff.roles(get_db(), gid)
        rid = self.one("SELECT id FROM staff_roles WHERE group_id=? AND preset='secretaria'", (gid,))["id"]
        mod = self.one("SELECT id FROM staff_roles WHERE group_id=? AND preset='moderador'", (gid,))["id"]
        self.sql("INSERT INTO staff_members(group_id,user_id,role_id,status,created) VALUES(?,3,?,'ativo',0)", (gid, rid))
        self.sql("INSERT INTO staff_members(group_id,user_id,role_id,status,created) VALUES(?,4,?,'ativo',0)", (gid, mod))
        self.post("eva", "/comunidade/g/jovens/entrar")
        self.assertIn("pediu para entrar", self.page("beto", "/comunidade/avisos"))            # o aviso vai para quem tem 'membros'
        self.assertNotIn("pediu para entrar", self.page("clara", "/comunidade/avisos"))
        self.assertNotIn("Pedidos para entrar", self.page("clara", "/comunidade/g/jovens"))
        self.assertIn("Pedidos para entrar", self.page("beto", "/comunidade/g/jovens"))
        self.assertEqual(self.post("clara", f"/comunidade/g/jovens/pedidos/{EVA}", acao="aprovar").status_code, 403)
        self.assertEqual(self.post("beto", f"/comunidade/g/jovens/pedidos/{EVA}", acao="aprovar").status_code, 303)
        self.assertIsNotNone(self.one("SELECT 1 FROM group_members WHERE group_id=? AND user_id=?", (gid, EVA)))


if __name__ == "__main__":
    unittest.main()
