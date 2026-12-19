"""Igrejas: cadastro sem duplicata, cultos, vínculo de membro com consentimento e privacidade, cargos e convite."""
import unittest

from werkzeug.datastructures import MultiDict

import test_friends
from core import get_db


class ChurchTest(unittest.TestCase):
    setUp, client, post, befriend, page = (test_friends.FriendsTest.setUp, test_friends.FriendsTest.client, test_friends.FriendsTest.post,
                                          test_friends.FriendsTest.befriend, test_friends.FriendsTest.page)

    def create(self, who="ana", name="Igreja Batista Esperança", city="Joinville", uf="SC", **extra):
        pairs = [("csrf_token", "tok"), ("name", name), ("city", city), ("uf", uf), ("denomination", "Batista"),
                 ("svc_day", "6"), ("svc_time", "18:00"), ("svc_kind", "culto"), ("svc_label", "Culto da família"),
                 ("svc_day", "2"), ("svc_time", "20:00"), ("svc_kind", "oracao"), ("svc_label", ""),
                 ("address", "Rua do Príncipe, 500"), ("lat", "-26.3"), ("lng", "-48.84")]
        pairs += list(extra.items())
        return self.c[who].post("/comunidade/igrejas/nova", data=MultiDict(pairs))

    def slug(self):
        with self.app.app_context():
            return get_db().execute("SELECT g.slug FROM groups g JOIN church_profiles c ON c.group_id=g.id ORDER BY g.id DESC").fetchone()["slug"]

    def test_create_church_with_services_and_invite(self):
        r = self.create()
        self.assertEqual(r.status_code, 303)
        self.assertIn("/painel", r.headers["Location"])          # quem cria a igreja cai no painel da equipe
        self.assertIn("Deixe a página pronta", self.page("ana", r.headers["Location"]))
        invite = self.page("ana", f"/comunidade/g/{self.slug()}/igreja/convite")
        self.assertIn("<svg", invite)
        self.assertIn("wa.me", invite)
        html = self.page(None, f"/comunidade/g/{self.slug()}")
        for text in ("Culto da família", "Reunião de oração", "Rua do Príncipe, 500", "Joinville (SC)", "Batista", "data-events-map"):
            self.assertIn(text, html)
        self.assertIn("Igreja Batista Esperança", self.page("beto", "/comunidade/igrejas?cidade=joinville"))

    def test_duplicates_are_caught(self):
        self.create()
        similar = self.create("beto", name="Primeira Batista Esperança")
        self.assertEqual(similar.status_code, 409)
        self.assertIn("Já existe?", similar.get_data(as_text=True))
        exact = self.create("beto", name="Igreja Batista Esperança", confirmar="1")
        self.assertEqual(exact.status_code, 400)
        other = self.create("beto", name="Igreja Batista Esperança", district="Vila Nova", confirmar="1")
        self.assertEqual(other.status_code, 303)
        self.assertEqual(self.create("clara", name="Igreja Batista Esperança", city="Curitiba", uf="PR").status_code, 303)
        self.assertEqual(self.c["beto"].get("/comunidade/igrejas/parecidas?nome=Esperanca&cidade=Joinville&uf=SC").get_json()["results"][0]["name"],
                         "Igreja Batista Esperança")

    def test_each_step_is_checked_and_nothing_is_lost(self):
        page = self.page("ana", "/comunidade/igrejas/nova")
        self.assertIn('data-validate="/comunidade/igrejas/validar"', page)
        self.assertIn("form_steps.js", page)
        check = lambda **f: self.c["ana"].post("/comunidade/igrejas/validar", data=dict({"csrf_token": "tok"}, **f)).get_json()["errors"]
        errors = check(name="Ig", city="", svc_day="6", svc_time="25:00", email="secretaria")
        self.assertEqual(set(errors) >= {"name", "city", "uf", "svc_time", "email"}, True, errors)
        self.assertEqual(check(name="Igreja Batista Esperança", city="Joinville", uf="SC", svc_day="6", svc_time="19:00"), {})
        with self.app.app_context():
            self.assertEqual(get_db().execute("SELECT count(*) FROM church_profiles").fetchone()[0], 0)
        bad = self.create(email="secretaria", about="Uma igreja acolhedora", svc_stream_url="nada")
        self.assertEqual(bad.status_code, 400)
        html = bad.get_data(as_text=True)
        for kept in ('value="Igreja Batista Esperança"', "Uma igreja acolhedora", 'value="Rua do Príncipe, 500"', "Culto da família", 'value="secretaria"'):
            self.assertIn(kept, html)
        self.assertIn("data-errors=", html)
        self.assertIn("&#34;email&#34;", html)

    def test_membership_needs_consent_approval_and_respects_privacy(self):
        self.create()
        slug = self.slug()
        self.post("beto", f"/comunidade/g/{slug}/igreja/entrar", visibilidade="igreja")
        with self.app.app_context():
            self.assertIsNone(get_db().execute("SELECT 1 FROM church_members WHERE user_id=3").fetchone())
        self.post("beto", f"/comunidade/g/{slug}/igreja/entrar", visibilidade="igreja", consentimento="1")
        self.assertIn("pediu para ser membro", self.page("ana", "/comunidade/avisos"))
        self.assertIn("Beto Silva", self.page("ana", f"/comunidade/g/{slug}/igreja/membros"))
        self.assertNotIn("Igreja Batista Esperança", self.page("ana", "/comunidade/u/beto").split('<aside class="cm-rail"')[0])      # pendente não aparece no perfil (a lateral lista os lugares de quem olha)
        self.post("ana", f"/comunidade/g/{slug}/igreja/membros/3", acao="aprovar")
        with self.app.app_context():
            row = get_db().execute("SELECT status, consent_version, is_primary FROM church_members WHERE user_id=3").fetchone()
        self.assertEqual((row["status"], row["consent_version"], row["is_primary"]), ("ativo", 1, 1))
        self.post("ana", f"/comunidade/g/{slug}/igreja/entrar", consentimento="1")    # a criadora também se registra
        self.post("ana", f"/comunidade/g/{slug}/igreja/membros/2", acao="aprovar")       # não aprova a si mesma (403)
        with self.app.app_context():
            with get_db() as db:
                db.execute("UPDATE church_members SET status='ativo' WHERE user_id=2")
        self.assertIn("Igreja Batista Esperança", self.page("ana", "/comunidade/u/beto"))        # membro da mesma igreja vê
        self.assertNotIn("Igreja Batista Esperança", self.page("clara", "/comunidade/u/beto"))   # de fora não vê
        self.assertEqual(self.c["clara"].get(f"/comunidade/g/{slug}/igreja/membros").status_code, 404)
        self.befriend("beto", "clara")
        self.post("beto", f"/comunidade/g/{slug}/igreja/vinculo", visibilidade="amigos")
        self.assertIn("Igreja Batista Esperança", self.page("clara", "/comunidade/u/beto"))
        self.post("beto", f"/comunidade/g/{slug}/igreja/sair")
        with self.app.app_context():
            self.assertIsNone(get_db().execute("SELECT 1 FROM church_members WHERE user_id=3").fetchone())

    def test_small_church_hides_count_and_limit_of_three(self):
        self.create()
        slug = self.slug()
        self.post("beto", f"/comunidade/g/{slug}/igreja/entrar", consentimento="1")
        self.post("ana", f"/comunidade/g/{slug}/igreja/membros/3", acao="aprovar")
        self.assertNotIn("membro no site", self.page("clara", f"/comunidade/g/{slug}"))
        self.assertIn("1 membro no site", self.page("beto", f"/comunidade/g/{slug}"))
        for i, (city, uf) in enumerate((("Curitiba", "PR"), ("Recife", "PE"), ("Natal", "RN"))):
            self.create("clara" if i < 2 else "davi", name=f"Igreja Teste {i}", city=city, uf=uf)
        with self.app.app_context():
            slugs = [r["slug"] for r in get_db().execute("SELECT g.slug FROM groups g JOIN church_profiles c ON c.group_id=g.id ORDER BY g.id")]
        for s in slugs[1:]:
            self.post("beto", f"/comunidade/g/{s}/igreja/entrar", consentimento="1")
        with self.app.app_context():
            self.assertEqual(get_db().execute("SELECT count(*) FROM church_members WHERE user_id=3").fetchone()[0], 3)

    def test_invite_link_joins_without_approval_and_roles(self):
        self.create()
        slug = self.slug()
        with self.app.app_context():
            code = get_db().execute("SELECT invite_code FROM groups WHERE slug=?", (slug,)).fetchone()["invite_code"]
        html = self.page("beto", f"/comunidade/g/{slug}?convite={code}")
        self.assertIn("Você recebeu o convite", html)
        self.post("beto", f"/comunidade/g/{slug}/igreja/entrar", consentimento="1", convite=code)
        self.post("ana", f"/comunidade/g/{slug}/igreja/membros/3", acao="cargo", cargo="lider", titulo="Líder de jovens", admin="1")
        with self.app.app_context():       # cargo é só texto: a caixinha antiga "pode administrar" não dá mais poder
            self.assertEqual(get_db().execute("SELECT role FROM group_members WHERE user_id=3").fetchone()["role"], "membro")
        self.post("ana", f"/comunidade/g/{slug}/equipe", handle="beto", acao="promover")
        with self.app.app_context():
            db = get_db()
            self.assertEqual(db.execute("SELECT status, role_title FROM church_members WHERE user_id=3").fetchone()["role_title"], "Líder de jovens")
            self.assertEqual(db.execute("SELECT role FROM group_members WHERE user_id=3 AND group_id=(SELECT id FROM groups WHERE slug=?)", (slug,)).fetchone()["role"], "mod")
        self.post("ana", f"/comunidade/g/{slug}/igreja/entrar", consentimento="1", convite=code)
        self.assertEqual(self.post("beto", f"/comunidade/g/{slug}/igreja/membros/2", acao="remover").status_code, 403)   # moderador não remove a dona
        r = self.c["clara"].get(f"/comunidade/g/{slug}/igreja/convite")
        self.assertEqual(r.status_code, 303); self.assertNotIn("convite", r.headers["Location"].split("#")[0].rsplit("/", 1)[-1])

    def test_profile_text_suggests_church(self):
        self.create()
        with self.app.app_context():
            with get_db() as db:
                db.execute("UPDATE user_profiles SET church='Batista Esperança' WHERE user_id=3")
        self.assertIn("Associar à sua igreja?", self.page("beto", "/comunidade/perfil"))
