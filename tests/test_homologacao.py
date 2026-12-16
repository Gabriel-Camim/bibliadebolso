"""Homologação: faixa no topo, fora do Google, sem mensagens a clientes e sem cobrança real."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from app import create_app


class Homologacao(TestCase):
    def build(self, **env):
        folder = self.enterContext(TemporaryDirectory())
        with patch.dict(os.environ, env):
            return create_app(dict(TESTING=True, SECRET_KEY="teste", DATABASE=Path(folder) / "site.db"))

    def test_banner_noindex_and_robots_only_in_staging(self):
        staging = self.build(HOMOLOGACAO="1")
        page = staging.test_client().get("/")
        self.assertIn("Homologação", page.get_data(as_text=True))
        self.assertEqual(page.headers.get("X-Robots-Tag"), "noindex, nofollow")
        robots = staging.test_client().get("/robots.txt").get_data(as_text=True)
        self.assertEqual(robots, "User-agent: *\nDisallow: /\n")

        with patch.dict(os.environ, {"HOMOLOGACAO": ""}):
            live = self.build()
            page = live.test_client().get("/")
            self.assertNotIn('class="homologacao"', page.get_data(as_text=True))
            self.assertIsNone(page.headers.get("X-Robots-Tag"))
            self.assertIn("Sitemap:", live.test_client().get("/robots.txt").get_data(as_text=True))

    def test_no_whatsapp_or_email_in_staging(self):
        import notify, shop
        env = dict(HOMOLOGACAO="1", WHATSAPP_TOKEN="t", WHATSAPP_PHONE_ID="1", WHATSAPP_TO="5511999999999",
                   RESEND_API_KEY="re_x", PASSWORD_EMAIL_FROM="loja@exemplo.com")
        with patch.dict(os.environ, env), patch("shop.requests.post") as post:
            self.assertFalse(notify.configured())
            self.assertFalse(shop._send_mail("cliente@exemplo.com", "Pedido", "Oi"))
            post.assert_not_called()
        with patch.dict(os.environ, dict(env, HOMOLOGACAO="")):
            self.assertTrue(notify.configured())

    def test_password_email_is_off_in_staging(self):
        from password_auth import _mail_settings
        app = self.build(HOMOLOGACAO="1")
        app.config.update(RESEND_API_KEY="re_x", PASSWORD_EMAIL_FROM="loja@exemplo.com",
                          PUBLIC_BASE_URL="https://hml.exemplo.com")
        with app.test_request_context():
            self.assertIsNone(_mail_settings())
            app.config["HOMOLOGACAO"] = False
            self.assertIsNotNone(_mail_settings())

    def test_live_stripe_key_is_ignored_in_staging(self):
        import billing
        app = self.build(HOMOLOGACAO="1")
        with patch.dict(os.environ, STRIPE_SECRET_KEY="sk_live_abc"), app.app_context():
            self.assertEqual(billing._config("STRIPE_SECRET_KEY"), "")
            self.assertFalse(billing._live_mode())
        with patch.dict(os.environ, STRIPE_SECRET_KEY="sk_test_abc"), app.app_context():
            self.assertEqual(billing._config("STRIPE_SECRET_KEY"), "sk_test_abc")
        live = self.build(HOMOLOGACAO="")
        with patch.dict(os.environ, STRIPE_SECRET_KEY="sk_live_abc", HOMOLOGACAO=""), live.app_context():
            self.assertTrue(billing._live_mode())

    def test_staging_may_use_the_temporary_disk_on_render(self):
        folder = self.enterContext(TemporaryDirectory())
        env = dict(RENDER="true", DATABASE_BACKEND="sqlite", APP_DATA_DIR=folder, SECRET_KEY="teste",
                   RENDER_EXTERNAL_URL="https://hml.onrender.com")
        with patch.dict(os.environ, dict(env, HOMOLOGACAO="")):
            with self.assertRaises(RuntimeError):
                create_app(dict(TESTING=True))
        with patch.dict(os.environ, dict(env, HOMOLOGACAO="1")):
            app = create_app(dict(TESTING=True))
        self.assertTrue(app.config["HOMOLOGACAO"])
        self.assertEqual(app.config["DATABASE_BACKEND"], "sqlite")
