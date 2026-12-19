"""Passada de estabilidade: erros 500 achados ao bombardear todas as rotas com dados estranhos."""
import pathlib
from datetime import datetime, timedelta, timezone
import tempfile
import unittest

from app import create_app
from community import _flag
from core import get_db


class StabilityPass(unittest.TestCase):
    def setUp(self):
        self.dir = pathlib.Path(tempfile.mkdtemp())
        self.app = create_app({"TESTING": True, "SECRET_KEY": "x" * 40, "DATABASE": self.dir / "t.sqlite3",
                               "APP_DATA_DIR": str(self.dir), "OWNER_GOOGLE_SUB": "dono"})
        with self.app.app_context():
            db = get_db()
            with db:
                for i, sub in enumerate(("dono", "ana", "beto"), start=1):
                    db.execute("INSERT INTO users(google_sub,email,name,phone_e164) VALUES(?,?,?,?)",
                               (sub, f"{sub}@example.invalid", sub.title() + " Silva", f"+551198765432{i}"))
                    db.execute("INSERT INTO user_profiles(user_id,handle,display_name) VALUES(?,?,?)", (i, sub, sub.title() + " Silva"))
                    db.execute("INSERT INTO social_prefs(user_id,birthdate) VALUES(?,'1990-01-01')", (i,))
                db.execute("INSERT INTO community_settings(key,value) VALUES('enabled','1')")
        _flag[0] = 0.0
        self.c = {name: self.client(i) for i, name in enumerate(("dono", "ana", "beto"), start=1)}

    def client(self, uid):
        c = self.app.test_client()
        with c.session_transaction() as s:
            s["_csrf"] = "tok"
            s["user_id"] = uid
        return c

    def post(self, who, url, **data):
        return self.c[who].post(url, data={"csrf_token": "tok", **data})

    def handle_of(self, user_id):
        with self.app.app_context():
            return get_db().execute("SELECT handle FROM user_profiles WHERE user_id=?", (user_id,)).fetchone()[0]

    def test_saving_the_account_profile_with_an_empty_username_keeps_the_current_one(self):
        self.post("ana", "/comunidade/u/beto/amizade", acao="pedir")
        self.post("beto", "/comunidade/u/ana/amizade", acao="aceitar")
        self.post("ana", "/comunidade/publicar", body="Bom dia, irmãos.", audience="amigos")
        saved = self.post("ana", "/conta/perfil", handle="", display_name="Ana Silva", visibility="private")
        self.assertEqual(saved.status_code, 303)
        self.assertEqual(self.handle_of(2), "ana")
        # Trocar o @ continua funcionando.
        self.assertEqual(self.post("ana", "/conta/perfil", handle="ana_nova", visibility="private").status_code, 303)
        self.assertEqual(self.handle_of(2), "ana_nova")
        for path in ("/comunidade", "/comunidade/amigos", "/comunidade/avisos", "/comunidade/mensagens"):
            self.assertEqual(self.c["beto"].get(path).status_code, 200, path)

    def test_a_person_without_username_never_breaks_the_page_of_who_is_looking(self):
        self.post("ana", "/comunidade/u/beto/amizade", acao="pedir")
        self.post("beto", "/comunidade/u/ana/amizade", acao="aceitar")
        self.post("ana", "/comunidade/publicar", body="Bom dia, irmãos.", audience="amigos")
        with self.app.app_context():
            db = get_db()
            with db:          # contas antigas podem estar assim no banco
                db.execute("UPDATE user_profiles SET handle=NULL WHERE user_id=2")
                # Aniversário hoje: a pessoa entra na lateral de todas as páginas da comunidade.
                today = datetime.now(timezone(timedelta(hours=-3)))
                db.execute("UPDATE social_prefs SET birthdate=?, birthday_visibility='amigos' WHERE user_id=2",
                           (f"1990-{today:%m-%d}",))
        for path in ("/comunidade", "/comunidade/amigos", "/comunidade/avisos", "/comunidade/mensagens"):
            self.assertEqual(self.c["beto"].get(path).status_code, 200, path)

    def test_dismissing_a_suggestion_of_an_account_that_does_not_exist_is_not_found(self):
        self.assertEqual(self.post("ana", "/comunidade/sugestoes/999999/dispensar").status_code, 404)
        self.assertEqual(self.post("ana", "/comunidade/sugestoes/3/dispensar").status_code, 303)


if __name__ == "__main__":
    unittest.main()
