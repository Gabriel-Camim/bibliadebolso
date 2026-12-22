"""Cartão do versículo: imagem PNG desenhada no servidor, página que "gera" o cartão e rotina diária."""
import os
import re
from datetime import date
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from PIL import Image

import journey
import verse_card
from app import create_app

PSALM_23_1 = 18022001          # "Um Salmo de Davi. O SENHOR é o meu pastor; nada me faltará."


class VerseCardTest(TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, {"CRON_TOKEN": "segredo-de-teste"}))
        self.app = create_app(dict(TESTING=True, SECRET_KEY="somente-no-teste", DATABASE=self.folder / "cartao.db",
                                   APP_DATA_DIR=str(self.folder), PUBLIC_BASE_URL="https://bibliadebolso.com"))
        self.client = self.app.test_client()


    def test_background_list_comes_right_after_the_card(self):
        # no celular, sobretudo no app instalado, a pessoa troca o fundo e vê o cartão mudar sem rolar
        html = self.client.get(f"/cartao/{PSALM_23_1}").get_data(as_text=True)
        self.assertLess(html.index('data-card-stage'), html.index('class="cg-styles"'))
        self.assertLess(html.index('class="cg-styles"'), html.index('class="cg-side"'))
    def cards(self):
        return sorted(p.name for p in (self.folder / "cartoes").glob("*.png"))

    def test_png_has_the_right_size_and_long_cache(self):
        response = self.client.get(f"/cartao/{PSALM_23_1}.png?estilo=noite&v={verse_card.VERSAO}")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.mimetype, "image/png")
        self.assertIn("immutable", response.headers["Cache-Control"])
        image = Image.open(BytesIO(response.data))
        self.assertEqual(image.format, "PNG")
        self.assertEqual(image.size, (1080, 1350))

    def test_every_style_renders_and_unknown_style_falls_back(self):
        for slug in verse_card.ESTILOS:
            self.assertEqual(self.client.get(f"/cartao/{PSALM_23_1}.png?estilo={slug}").status_code, 200)
        self.assertEqual(self.client.get(f"/cartao/{PSALM_23_1}.png?estilo=../../etc").status_code, 200)
        self.assertEqual(self.cards(), sorted(f"{PSALM_23_1}-{slug}-v{verse_card.VERSAO}.png" for slug in verse_card.ESTILOS))

    def test_unknown_verse_is_not_found(self):
        self.assertEqual(self.client.get("/cartao/999999999.png").status_code, 404)
        self.assertEqual(self.client.get("/cartao/999999999").status_code, 404)

    def test_second_request_comes_from_disk(self):
        first = self.client.get(f"/cartao/{PSALM_23_1}.png").data
        with patch("verse_card.render", side_effect=AssertionError("não devia desenhar de novo")):
            second = self.client.get(f"/cartao/{PSALM_23_1}.png").data
        self.assertEqual(first, second)
        self.assertEqual(len(self.cards()), 1)

    def test_psalm_title_is_left_out(self):
        with self.app.test_request_context():
            verse = verse_card.card_verse(PSALM_23_1)
        self.assertTrue(verse["text"].startswith("O SENHOR é o meu pastor"))

    def test_long_verse_still_fits(self):
        with self.app.test_request_context():
            verse = verse_card.card_verse(PSALM_23_1)
        verse["text"] = " ".join(["palavra"] * 900)
        image = Image.open(BytesIO(verse_card.render(verse, "floresta")))
        self.assertEqual(image.size, (1080, 1350))

    def test_generator_page_points_og_image_to_the_card(self):
        response = self.client.get(f"/cartao/{PSALM_23_1}")
        self.assertEqual(response.status_code, 200)
        html = response.get_data(as_text=True)
        og = re.search(r'<meta property="og:image" content="([^"]+)"', html).group(1).replace("&amp;", "&")
        self.assertTrue(og.startswith(f"https://bibliadebolso.com/cartao/{PSALM_23_1}.png"), og)
        self.assertIn(f'<link rel="canonical" href="https://bibliadebolso.com/cartao/{PSALM_23_1}">', html)
        self.assertIn("Baixar imagem", html)
        self.assertIn("data-card-share", html)
        self.assertIn('download="cartao-psa-23-1.png"', html)
        self.assertIn("cartao.js", html)
        self.assertNotIn("onclick=", html)
        for slug in verse_card.ESTILOS:
            self.assertIn(f'data-card-style="{slug}"', html)
        # O endereço da imagem leva a versão do desenho, para o cache longo valer.
        self.assertIn(f"v={verse_card.VERSAO}", og)

    def test_chosen_style_goes_to_og_image_but_not_to_canonical(self):
        html = self.client.get(f"/cartao/{PSALM_23_1}?estilo=noite").get_data(as_text=True)
        og = re.search(r'<meta property="og:image" content="([^"]+)"', html).group(1)
        self.assertIn("estilo=noite", og)
        self.assertIn(f'<link rel="canonical" href="https://bibliadebolso.com/cartao/{PSALM_23_1}">', html)

    def test_other_pages_keep_the_default_og_image(self):
        html = self.client.get("/humor").get_data(as_text=True)
        self.assertIn("og-card.jpg", re.search(r'<meta property="og:image" content="([^"]+)"', html).group(1))

    def test_card_page_is_not_in_the_sitemap(self):
        self.assertNotIn("/cartao/", self.client.get("/sitemap.xml").get_data(as_text=True))

    def test_create_card_button_on_mood_and_theme_pages(self):
        for path in ("/humor/ansioso", "/versiculos-sobre/ano-novo"):
            html = self.client.get(path).get_data(as_text=True)
            self.assertIn("Criar cartão", html, path)
            links = re.findall(r'href="/cartao/(\d+)"', html)
            self.assertTrue(links, path)
            self.assertEqual(self.client.get(f"/cartao/{links[0]}").status_code, 200)

    def test_create_card_button_on_hoje(self):
        with patch("journey.today", return_value=date(2026, 12, 22)):
            verse = journey.daily_verse()
            html = self.client.get("/hoje").get_data(as_text=True)
        self.assertIn(f'href="/cartao/{verse["id"]}"', html)

    def test_scheduled_tasks_prerender_todays_card(self):
        day = date(2026, 12, 22)
        with patch("journey.today", return_value=day), patch("notify.send_now") as send:
            verse = journey.daily_verse()
            result = self.client.get("/loja/tarefas", headers={"X-Cron-Token": "segredo-de-teste"}).json
            again = self.client.get("/loja/tarefas", headers={"X-Cron-Token": "segredo-de-teste"}).json
        send.assert_not_called()
        self.assertTrue(result["cartao_do_dia"]["ok"])
        self.assertEqual(result["cartao_do_dia"]["id"], verse["id"])
        self.assertEqual(result["cartao_do_dia"]["novos"], len(verse_card.ESTILOS))
        self.assertEqual(again["cartao_do_dia"]["novos"], 0)              # já estavam no disco
        self.assertEqual(len(self.cards()), len(verse_card.ESTILOS))
        with patch("verse_card.render", side_effect=AssertionError("já estava pronto")):
            self.assertEqual(self.client.get(f"/cartao/{verse['id']}.png").status_code, 200)

    def test_scheduled_tasks_survive_a_card_failure(self):
        with patch("verse_card.prerender_daily", side_effect=RuntimeError("sem disco")):
            response = self.client.get("/loja/tarefas", headers={"X-Cron-Token": "segredo-de-teste"})
        self.assertEqual(response.status_code, 200)
        self.assertNotIn("cartao_do_dia", response.json)

    def test_font_is_the_site_serif(self):
        with self.app.app_context():
            self.assertTrue(verse_card.font_in_use())


class CardFunnelTest(TestCase):
    """Fase 0 do plano dos cartões: medir antes de mudar, e a imagem nunca sai com cookie (senão a Cloudflare não guarda)."""

    def setUp(self):
        self.folder = Path(self.enterContext(TemporaryDirectory()))
        self.app = create_app(dict(TESTING=True, SECRET_KEY="somente-no-teste", DATABASE=self.folder / "funil.db",
                                   APP_DATA_DIR=str(self.folder), PUBLIC_BASE_URL="https://bibliadebolso.com"))
        self.client = self.app.test_client()

    def csrf(self):
        html = self.client.get(f"/cartao/{PSALM_23_1}").get_data(as_text=True)
        return re.search(r'name="csrf-token" content="([^"]+)"', html).group(1)

    def post(self, payload, token):
        return self.client.post("/cartao/evento", json=payload, headers={"X-CSRF-Token": token})

    def test_image_never_sets_a_cookie(self):
        from app import CONSENT_COOKIE
        self.client.set_cookie(CONSENT_COOKIE, "preferences")
        response = self.client.get(f"/cartao/{PSALM_23_1}.png?v={verse_card.VERSAO}",
                                   headers={"Referer": "https://www.google.com/"})
        self.assertEqual(response.status_code, 200)
        self.assertNotIn("Set-Cookie", response.headers)
        self.assertIn("public", response.headers["Cache-Control"])

    def test_page_still_remembers_where_the_visitor_came_from(self):
        response = self.client.get(f"/cartao/{PSALM_23_1}", headers={"Referer": "https://web.whatsapp.com/"})
        self.assertIn("Set-Cookie", response.headers)

    def test_events_feed_the_card_funnel(self):
        import metrics
        token = self.csrf()
        for payload in ({"tipo": "fundo", "detalhe": "noite", "verso": PSALM_23_1},
                        {"tipo": "baixar", "verso": PSALM_23_1},
                        {"tipo": "compartilhar", "detalhe": "arquivo", "verso": PSALM_23_1}):
            self.assertEqual(self.post(payload, token).status_code, 204)
        with self.app.app_context():
            from core import get_db
            db = get_db()
            rows = db.execute("SELECT kind, path, detail FROM site_events WHERE kind LIKE 'card_%' ORDER BY id").fetchall()
            self.assertEqual([tuple(r) for r in rows], [("card_edit", f"/cartao/{PSALM_23_1}", "noite"),
                                                        ("card_download", f"/cartao/{PSALM_23_1}", ""),
                                                        ("card_share", f"/cartao/{PSALM_23_1}", "arquivo")])
            funnel = metrics.card_funnel(db)
        self.assertEqual([s["value"] for s in funnel["steps"]], [1, 1, 1, 1])
        self.assertEqual(funnel["channels"], {"arquivo": 1})
        # O mesmo visitante repetindo o toque conta uma vez por canal e por fundo, como os passos do funil.
        for payload in ({"tipo": "fundo", "detalhe": "noite", "verso": PSALM_23_1},
                        {"tipo": "compartilhar", "detalhe": "arquivo", "verso": PSALM_23_1}):
            self.assertEqual(self.post(payload, token).status_code, 204)
        with self.app.app_context():
            from core import get_db
            funnel = metrics.card_funnel(get_db())
        self.assertEqual(funnel["channels"], {"arquivo": 1})
        self.assertEqual([(s["label"], s["n"]) for s in funnel["styles"]], [("noite", 1)])

    def test_unknown_values_are_cleaned_or_refused(self):
        token = self.csrf()
        self.assertEqual(self.post({"tipo": "apagar", "verso": PSALM_23_1}, token).status_code, 400)
        self.assertEqual(self.post({"tipo": "baixar", "verso": "abc"}, token).status_code, 400)
        self.assertEqual(self.post({"tipo": "baixar", "verso": 999999999}, token).status_code, 400)
        self.assertEqual(self.post({"tipo": "fundo", "detalhe": "<script>", "verso": PSALM_23_1}, token).status_code, 204)
        self.assertEqual(self.post({"tipo": "compartilhar", "detalhe": "x" * 500, "verso": PSALM_23_1}, token).status_code, 204)
        with self.app.app_context():
            from core import get_db
            details = [r[0] for r in get_db().execute("SELECT detail FROM site_events WHERE kind LIKE 'card_%' ORDER BY id")]
        self.assertEqual(details, ["pergaminho", "folha"])

    def test_event_needs_the_form_token(self):
        self.assertEqual(self.client.post("/cartao/evento", json={"tipo": "baixar", "verso": PSALM_23_1}).status_code, 400)

    def test_do_not_track_is_respected(self):
        token = self.csrf()
        response = self.client.post("/cartao/evento", json={"tipo": "baixar", "verso": PSALM_23_1},
                                    headers={"X-CSRF-Token": token, "DNT": "1"})
        self.assertEqual(response.status_code, 204)
        with self.app.app_context():
            from core import get_db
            self.assertEqual(get_db().execute("SELECT count(*) FROM site_events WHERE kind LIKE 'card_%'").fetchone()[0], 0)

    def test_admin_metrics_shows_the_card_funnel(self):
        app = create_app(dict(TESTING=True, SECRET_KEY="somente-no-teste", DATABASE=self.folder / "dono.db",
                              APP_DATA_DIR=str(self.folder), OWNER_GOOGLE_SUB="dono"))
        with app.app_context():
            from core import get_db
            db = get_db()
            with db:
                db.execute("INSERT INTO users(google_sub,email,name,phone_e164) VALUES('dono','dono@example.invalid','Dono','+5511987654321')")
        owner = app.test_client()
        with owner.session_transaction() as saved:
            saved["user_id"] = 1
        html = owner.get("/ademir/metricas").get_data(as_text=True)
        self.assertIn("Cartão do versículo", html)
        self.assertIn("Tocaram em Compartilhar", html)
