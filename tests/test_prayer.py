"""Sala de oração (presença anônima) e grupos privados de pedidos."""
import json
import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import prayer
from app import create_app
from core import get_db


class PrayerTest(TestCase):
    def setUp(self):
        directory = self.enterContext(TemporaryDirectory())
        self.app = create_app(dict(TESTING=True, SECRET_KEY="teste-oracao", DATABASE=Path(directory) / "t.sqlite3"))
        prayer._present.clear()
        prayer._posts.clear()
        with self.app.app_context():
            db = get_db()
            with db:
                for i, name in enumerate(("Ana Silva", "Bruno Costa", "Carla Dias", "Davi Melo"), 1):
                    db.execute("INSERT INTO users(id,google_sub,email,name,phone_e164) VALUES(?,?,?,?,?)",
                               (i, f"s{i}", f"u{i}@example.invalid", name, f"+55119876543{i}0"))
        self.ana, self.bruno, self.carla, self.davi = (self.client(i) for i in (1, 2, 3, 4))
        self.visitor = self.client(None)

    def client(self, user_id):
        client = self.app.test_client()
        with client.session_transaction() as session:
            if user_id:
                session["user_id"] = user_id
            session["_csrf"] = "tok"
        return client

    def post(self, client, path, **fields):
        fields["csrf_token"] = "tok"
        return client.post(path, data=fields)

    def make_group(self, owner=None, name="Família Silva"):
        owner = owner or self.ana
        response = self.post(owner, "/oracao/grupos/novo", name=name)
        self.assertEqual(response.status_code, 303)
        return response.headers["Location"].rsplit("/", 1)[1]

    def count(self, table):
        with self.app.app_context():
            return get_db().execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]

    # ── presença ──
    def test_presence_counts_anonymous_tokens_and_expires(self):
        def beat(token, **extra):
            return self.visitor.post("/oracao/presenca", json={"token": token, **extra}, headers={"X-CSRF-Token": "tok"}).get_json()["n"]
        self.assertEqual(beat("a" * 20), 1)
        self.assertEqual(beat("b" * 20), 2)
        self.assertEqual(beat("b" * 20), 2)
        self.assertEqual(beat("not valid!"), 2)           # códigos fora do formato são ignorados
        self.assertEqual(beat("a" * 20, leave=True), 1)
        self.assertIn("Orar junto · 1 agora", self.visitor.get("/oracao").get_data(as_text=True))
        with patch("prayer.time.time", return_value=__import__("time").time() + 200):
            self.assertEqual(prayer.present_count(), 0)

    def test_presence_needs_a_csrf_token_and_stores_nothing(self):
        self.assertEqual(self.visitor.post("/oracao/presenca", json={"token": "a" * 20}).status_code, 400)
        self.assertEqual(self.count("users"), 4)

    # ── grupos ──
    def test_groups_require_login(self):
        self.assertEqual(self.visitor.get("/oracao/grupos").status_code, 302)

    def test_create_invite_join_and_see_requests(self):
        code = self.make_group()
        self.assertEqual(self.bruno.get(f"/oracao/grupos/{code}").status_code, 200)     # página de convite
        self.assertIn("Entrar no grupo", self.bruno.get(f"/oracao/grupos/{code}").get_data(as_text=True))
        self.post(self.ana, f"/oracao/grupos/{code}/pedido", body="Pela saúde da minha mãe")
        self.assertNotIn("saúde da minha mãe", self.bruno.get(f"/oracao/grupos/{code}").get_data(as_text=True))
        self.post(self.bruno, f"/oracao/grupos/{code}/entrar")
        page = self.bruno.get(f"/oracao/grupos/{code}").get_data(as_text=True)
        self.assertIn("saúde da minha mãe", page)
        self.assertIn("Ana, Bruno", page)
        self.assertNotIn("Costa", page)                      # só o primeiro nome aparece
        self.assertNotIn("Ana Silva", page)

    def test_non_members_cannot_post_pray_or_read_requests(self):
        code = self.make_group()
        self.post(self.ana, f"/oracao/grupos/{code}/pedido", body="Pedido privado")
        self.assertEqual(self.post(self.carla, f"/oracao/grupos/{code}/pedido", body="intruso").status_code, 404)
        self.assertEqual(self.post(self.carla, f"/oracao/grupos/{code}/pedido/1/orei").status_code, 404)
        self.assertEqual(self.post(self.carla, f"/oracao/grupos/{code}/pedido/1/apagar").status_code, 404)
        self.assertEqual(self.client(3).get("/oracao/grupos/zzzzzzzz").status_code, 404)

    def test_prayed_is_counted_once_and_not_for_your_own_request(self):
        code = self.make_group()
        self.post(self.bruno, f"/oracao/grupos/{code}/entrar")
        self.post(self.ana, f"/oracao/grupos/{code}/pedido", body="Pelo meu trabalho")
        self.post(self.ana, f"/oracao/grupos/{code}/pedido/1/orei")
        self.assertEqual(self.count("prayer_prayed"), 0)
        self.post(self.bruno, f"/oracao/grupos/{code}/pedido/1/orei")
        self.post(self.bruno, f"/oracao/grupos/{code}/pedido/1/orei")
        self.assertEqual(self.count("prayer_prayed"), 1)
        self.assertIn("1 pessoa orou", self.ana.get(f"/oracao/grupos/{code}").get_data(as_text=True))

    def test_only_author_marks_answered_author_or_owner_deletes(self):
        code = self.make_group()
        self.post(self.bruno, f"/oracao/grupos/{code}/entrar")
        self.post(self.carla, f"/oracao/grupos/{code}/entrar")
        self.post(self.bruno, f"/oracao/grupos/{code}/pedido", body="Pedido do Bruno")
        self.assertEqual(self.post(self.carla, f"/oracao/grupos/{code}/pedido/1/respondido").status_code, 403)
        self.assertEqual(self.post(self.carla, f"/oracao/grupos/{code}/pedido/1/apagar").status_code, 403)
        self.assertEqual(self.post(self.bruno, f"/oracao/grupos/{code}/pedido/1/respondido").status_code, 303)
        self.assertIn("Deus respondeu", self.ana.get(f"/oracao/grupos/{code}").get_data(as_text=True))
        self.assertEqual(self.post(self.ana, f"/oracao/grupos/{code}/pedido/1/apagar").status_code, 303)   # dona do grupo
        self.assertEqual(self.count("prayer_requests"), 0)

    def test_group_is_limited_to_ten_people_and_five_groups_each(self):
        code = self.make_group()
        with self.app.app_context():
            db = get_db()
            with db:
                for i in range(10, 17):
                    db.execute("INSERT INTO users(id,google_sub,email,name,phone_e164) VALUES(?,?,?,?,?)",
                               (i, f"s{i}", f"u{i}@example.invalid", f"Pessoa {i}", f"+551198765{i}00"))
                gid = db.execute("SELECT id FROM prayer_groups").fetchone()[0]
                for i in range(10, 17):
                    db.execute("INSERT INTO prayer_members(group_id,user_id,joined_at) VALUES(?,?,1)", (gid, i))
        self.post(self.bruno, f"/oracao/grupos/{code}/entrar")        # 8 pessoas
        self.post(self.carla, f"/oracao/grupos/{code}/entrar")        # 9
        self.post(self.davi, f"/oracao/grupos/{code}/entrar")         # 10
        with self.app.app_context():
            self.assertEqual(get_db().execute("SELECT COUNT(*) FROM prayer_members WHERE group_id=?", (gid,)).fetchone()[0], 10)
            db = get_db()
            with db:
                db.execute("INSERT INTO users(id,google_sub,email,name,phone_e164) VALUES(30,'s30','u30@example.invalid','Extra','+5511987650030')")
        extra = self.client(30)
        self.post(extra, f"/oracao/grupos/{code}/entrar")
        self.assertEqual(self.count("prayer_members"), 10)
        for n in range(6):
            self.post(extra, "/oracao/grupos/novo", name=f"G{n}")
        self.assertEqual(self.count("prayer_groups"), 1 + prayer.GROUPS_PER_PERSON)   # o sexto grupo da mesma pessoa é barrado

    def test_leaving_passes_ownership_and_empty_group_disappears(self):
        code = self.make_group()
        self.post(self.bruno, f"/oracao/grupos/{code}/entrar")
        self.post(self.ana, f"/oracao/grupos/{code}/sair")
        with self.app.app_context():
            self.assertEqual(get_db().execute("SELECT owner_id FROM prayer_groups").fetchone()[0], 2)
        self.post(self.bruno, f"/oracao/grupos/{code}/sair")
        self.assertEqual(self.count("prayer_groups"), 0)

    def test_owner_removes_members_but_others_cannot(self):
        code = self.make_group()
        self.post(self.bruno, f"/oracao/grupos/{code}/entrar")
        self.post(self.carla, f"/oracao/grupos/{code}/entrar")
        self.post(self.ana, f"/oracao/grupos/{code}/pedido", body="Pela cirurgia do meu pai")
        self.assertEqual(self.post(self.bruno, f"/oracao/grupos/{code}/membro/3/remover").status_code, 403)
        removed = self.post(self.ana, f"/oracao/grupos/{code}/membro/3/remover")
        self.assertEqual(removed.status_code, 303)
        self.assertEqual(self.count("prayer_members"), 2)
        # quem foi tirado não volta com o link antigo: o convite mudou
        fresh = removed.headers["Location"].rsplit("/", 1)[1]
        self.assertNotEqual(fresh, code)
        self.assertEqual(self.carla.get(f"/oracao/grupos/{code}").status_code, 404)
        self.assertEqual(self.post(self.carla, f"/oracao/grupos/{code}/entrar").status_code, 404)
        self.assertEqual(self.count("prayer_members"), 2)
        self.assertNotIn("cirurgia do meu pai", self.carla.get("/oracao/grupos").get_data(as_text=True))
        # quem ficou continua chegando pela lista de grupos, que já leva ao código novo
        self.assertIn(f"/oracao/grupos/{fresh}", self.bruno.get("/oracao/grupos").get_data(as_text=True))
        self.assertIn("cirurgia do meu pai", self.bruno.get(f"/oracao/grupos/{fresh}").get_data(as_text=True))
        # o link novo, mandado a alguém de novo de propósito, volta a servir para entrar
        self.assertEqual(self.carla.get(f"/oracao/grupos/{fresh}").status_code, 200)
        # tirar quem não está no grupo não troca o convite
        self.post(self.ana, f"/oracao/grupos/{fresh}/membro/4/remover")
        self.assertEqual(self.bruno.get(f"/oracao/grupos/{fresh}").status_code, 200)

    def test_request_rate_limit_and_text_cleaning(self):
        code = self.make_group()
        for i in range(8):
            self.post(self.ana, f"/oracao/grupos/{code}/pedido", body=f"Pedido {i}\x00‮  com   espaços")
        self.assertEqual(self.count("prayer_requests"), prayer.REQUESTS_PER_HOUR)
        with self.app.app_context():
            body = get_db().execute("SELECT body FROM prayer_requests ORDER BY id").fetchone()[0]
        self.assertEqual(body, "Pedido 0 com espaços")
        self.post(self.ana, f"/oracao/grupos/{code}/pedido", body="<b>x</b>")
        page = self.ana.get(f"/oracao/grupos/{code}").get_data(as_text=True)
        self.assertNotIn("<b>x</b>", page)

    def test_deleting_an_account_removes_memberships_and_requests_but_keeps_the_group(self):
        code = self.make_group()
        self.post(self.bruno, f"/oracao/grupos/{code}/entrar")
        self.post(self.bruno, f"/oracao/grupos/{code}/pedido", body="Pedido")
        with self.app.app_context():
            db = get_db()
            db.execute("PRAGMA foreign_keys=ON")
            with db:
                db.execute("DELETE FROM users WHERE id=2")
        self.assertEqual(self.count("prayer_requests"), 0)
        self.assertEqual(self.count("prayer_members"), 1)

    def test_exit_returns_to_previous_page_and_falls_back_to_home(self):
        page = self.visitor.get("/oracao").get_data(as_text=True)
        self.assertEqual(page.count("data-leave"), 2)                 # "Sair" e "Voltar ao site"
        node = shutil.which("node")
        if not node:
            self.skipTest("node não instalado")
        root = Path(__file__).resolve().parent
        out = json.loads(subprocess.run([node, str(root / "js" / "sair_da_oracao.js"), str(root.parent / "static" / "oracao.js")],
                                        capture_output=True, text=True, check=True, timeout=30).stdout)
        self.assertEqual(out["vindoDaBiblia"], "back")
        self.assertEqual(out["escVindoDaBiblia"], "back")
        self.assertEqual(out["abaNovaVindoDoSite"], "back, assign https://biblia.test/hoje")   # voltar não saiu da página
        self.assertEqual(out["soPaginaParaFrente"], "assign https://biblia.test/hoje")
        self.assertEqual(out["soPaginaParaFrenteSemNavigation"], "back, assign https://biblia.test/hoje")
        self.assertEqual(out["voltaComNavigation"], "back")
        self.assertEqual(out["semOrigem"], "assign /")
        self.assertEqual(out["escSemOrigem"], "assign /")
        self.assertEqual(out["deOutroSite"], "assign /")
        self.assertEqual(out["recarregouAPropriaPagina"], "assign /")
        self.assertEqual(out["ctrlCliqueAbreNovaAba"], "link normal")
