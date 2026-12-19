"""O "voltar" do navegador não recarrega as páginas públicas, e nada da conta fica guardado."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from app import create_app
from core import get_db


class PageCacheTest(TestCase):
    def setUp(self):
        directory = Path(self.enterContext(TemporaryDirectory()))
        self.app = create_app(dict(TESTING=True, SECRET_KEY="somente-no-teste", DATABASE=directory / "t.sqlite3",
                                   APP_DATA_DIR=str(directory)))
        with self.app.app_context():
            database = get_db()
            with database:
                database.execute("INSERT INTO users(google_sub,email,name,phone_e164) "
                                 "VALUES('leitor','l@example.invalid','Leitor','+5511987654321')")
        self.guest = self.app.test_client()
        self.member = self.app.test_client()
        with self.member.session_transaction() as s:
            s["user_id"], s["_csrf"] = 1, "tok"

    def test_public_pages_stay_for_back_but_are_always_checked_again(self):
        for path in ("/", "/hoje", "/loja", "/sobre"):
            response = self.guest.get(path)
            self.assertEqual(response.status_code, 200, path)
            header = response.headers["Cache-Control"]
            self.assertIn("no-cache", header, path)       # abrir ou recarregar sempre pede a versão nova
            self.assertIn("private", header, path)        # nenhum servidor no caminho guarda a página
            self.assertNotIn("no-store", header, path)    # o "voltar" volta para a mesma rolagem

    def test_pages_of_a_signed_in_reader_are_never_kept(self):
        for path in ("/", "/hoje", "/conta"):
            response = self.member.get(path)
            self.assertEqual(response.status_code, 200, path)
            self.assertEqual(response.headers["Cache-Control"], "no-store", path)

    def test_data_errors_and_redirects_are_never_kept(self):
        self.assertEqual(self.guest.get("/conta").headers["Cache-Control"], "no-store")       # redireciona para entrar
        self.assertEqual(self.guest.get("/pagina-que-nao-existe").headers["Cache-Control"], "no-store")
        self.assertEqual(self.guest.post("/loja/atacado/orcamento", data={}).headers["Cache-Control"], "no-store")

    def test_profile_photo_stays_in_the_browser_while_its_address_does_not_change(self):
        # A foto leva ?v=<versão> no endereço: o navegador guarda (só nele) em vez de pedir de novo a cada página.
        with self.app.app_context():
            database = get_db()
            with database:
                database.execute("INSERT OR IGNORE INTO user_profiles(user_id) VALUES(1)")
                database.execute("UPDATE user_profiles SET avatar_version=1 WHERE user_id=1")
                database.execute("INSERT INTO user_avatars(user_id,mime,data_b64,updated_at) VALUES(1,'image/webp','UklGRg==',1)")
        response = self.member.get("/avatar/1?v=1")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["Cache-Control"], "private, max-age=86400")
        self.assertEqual(self.guest.get("/avatar/1?v=1").status_code, 404)      # perfil nasce privado
        self.assertEqual(self.guest.get("/avatar/1?v=1").headers["Cache-Control"], "no-store")

    def test_server_timing_is_only_for_the_site_owner(self):
        self.assertNotIn("Server-Timing", self.member.get("/conta").headers)
        self.assertNotIn("Server-Timing", self.guest.get("/sobre").headers)
        self.app.config["OWNER_GOOGLE_SUB"] = "leitor"
        with self.app.app_context():
            database = get_db()
            with database:
                database.execute("UPDATE users SET auth_provider='google' WHERE id=1")
        import accounts
        accounts._user_cache.clear()
        self.assertRegex(self.member.get("/conta").headers.get("Server-Timing", ""), r"^app;dur=\d+")
