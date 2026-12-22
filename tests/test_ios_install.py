"""Aviso de instalação no iPhone: só aparece no iPhone e muda o primeiro passo conforme o navegador."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from app import create_app

SAFARI = "Mozilla/5.0 (iPhone; CPU iPhone OS 26_1 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/26.1 Mobile/15E148 Safari/604.1"
CHROME_IOS = "Mozilla/5.0 (iPhone; CPU iPhone OS 26_1 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) CriOS/143.0 Mobile/15E148 Safari/604.1"
INSTAGRAM = "Mozilla/5.0 (iPhone; CPU iPhone OS 26_1 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Mobile/15E148 Instagram 400.0.0"
ANDROID = "Mozilla/5.0 (Linux; Android 15; Pixel 9) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/143.0 Mobile Safari/537.36"


class IosInstallTest(TestCase):
    def setUp(self):
        directory = self.enterContext(TemporaryDirectory())
        app = create_app(dict(TESTING=True, SECRET_KEY="somente-no-teste", DATABASE=Path(directory) / "t.sqlite3",
                              APP_DATA_DIR=directory))
        self.client = app.test_client()

    def home(self, ua):
        response = self.client.get("/", headers={"User-Agent": ua})
        self.assertEqual(response.status_code, 200)
        return response.get_data(as_text=True)

    def test_safari_on_iphone_shows_band_and_sheet(self):
        page = self.home(SAFARI)
        self.assertIn("Adicione a Bíblia na sua tela inicial", page)
        band = page.split("data-app-install")[1].split(">")[0]
        self.assertIn("data-ios", band)
        self.assertNotIn("hidden", band)
        self.assertIn('id="app-install-sheet"', page)
        self.assertIn("barra do Safari", page)
        self.assertIn("layout Compacto do iOS 26", page)
        self.assertIn("toque direto em Compartilhar", page)
        self.assertIn("Abrir como App da Web", page)
        self.assertIn("Confirme em <strong>Adicionar</strong>", page)
        self.assertIn("app_install.js", page)

    def test_chrome_on_iphone_points_to_the_top_bar(self):
        page = self.home(CHROME_IOS)
        self.assertIn("ao lado do endereço", page)
        self.assertNotIn("barra do Safari", page)

    def test_in_app_browser_asks_to_open_safari_first(self):
        self.assertIn("Abrir no navegador", self.home(INSTAGRAM))

    def test_android_band_waits_for_the_browser_install_prompt(self):
        for ua in (ANDROID, "Mozilla/5.0 (Windows NT 10.0) Chrome/143.0"):
            page = self.home(ua)
            band = page.split("data-app-install")[1].split(">")[0]
            self.assertIn("hidden", band)
            self.assertNotIn("data-ios", band)
            self.assertNotIn('id="app-install-sheet"', page)
