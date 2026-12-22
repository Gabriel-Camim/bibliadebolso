"""Faixa de lançamento da Bíblia NFC: em todas as páginas fora da loja, com X para fechar e sem cobrir nada."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from app import create_app


class NfcLaunchBand(TestCase):
    def setUp(self):
        folder = self.enterContext(TemporaryDirectory())
        self.client = create_app(dict(TESTING=True, SECRET_KEY="teste", DATABASE=Path(folder) / "nfc.db")).test_client()

    def test_band_on_common_pages_links_to_the_product(self):
        for path in ("/", "/biblia", "/hoje", "/cartao/1"):
            html = self.client.get(path, follow_redirects=True).get_data(as_text=True)
            self.assertIn("data-nfc-launch", html, path)
            band = html.split("data-nfc-launch", 1)[1].split("</aside>", 1)[0]
            self.assertIn('href="/loja/biblia-nfc"', band, path)
            self.assertIn("data-nfc-launch-close", band, path)
            self.assertIn('aria-label="Fechar o anúncio da Bíblia NFC"', band, path)
            # começa escondida: só aparece com o script, para quem fechou não ver a faixa piscar
            self.assertIn("hidden>", html.split('class="nfc-launch"', 1)[1].split("\n", 1)[0], path)
            self.assertNotIn(" onclick=", band)
            # fica no fluxo da página, entre o topo e o conteúdo, e não por cima dele
            self.assertLess(html.index('class="masthead"'), html.index("data-nfc-launch"))
            self.assertLess(html.index("data-nfc-launch"), html.index('id="conteudo"'))

    def test_not_on_shop_pages(self):
        for path in ("/loja", "/loja/biblia-nfc", "/loja/carrinho"):
            self.assertNotIn("data-nfc-launch", self.client.get(path).get_data(as_text=True), path)

    def test_band_is_not_fixed_over_the_page(self):
        css = Path(__file__).resolve().parents[1].joinpath("static", "core.css").read_text(encoding="utf-8")
        rule = css.split(".nfc-launch {", 1)[1].split("}", 1)[0]
        self.assertNotIn("position:fixed", rule)
        self.assertNotIn("position:sticky", rule)
