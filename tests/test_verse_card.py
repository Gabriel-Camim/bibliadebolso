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
        self.assertLess(html.index('data-card-stage'), html.index('data-card-editor'))
        self.assertLess(html.index('data-card-panel="fundo"'), html.index('class="cg-side"'))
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
        self.assertEqual(self.cards(), sorted(f"{PSALM_23_1}-{slug}-retrato-1-v{verse_card.VERSAO}.png" for slug in verse_card.ESTILOS))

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

    def test_only_curated_card_pages_are_in_the_sitemap(self):
        # Fase 4: só os versículos da lista do versículo do dia (os mais procurados) ganham a página de cartão no mapa.
        import daily_verses
        xml = self.client.get("/sitemap.xml").get_data(as_text=True)
        pages = set(re.findall(r"<loc>[^<]*/cartao/(\d+)</loc>", xml))
        with self.app.app_context():
            curated = {str(journey.verse_by_reference(*ref)["id"]) for ref in daily_verses.daily_refs()}
        self.assertEqual(pages, curated)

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
        # conversa e status, em todos os fundos (o versículo do dia cabe num cartão só), mais o cartão de hoje do /hoje
        # em status e papel de parede e o do e-mail (endereço curto, fundo desenhado do dia)
        self.assertEqual(result["cartao_do_dia"]["novos"], 2 * len(verse_card.ESTILOS) + 3)
        self.assertEqual(again["cartao_do_dia"]["novos"], 0)              # já estavam no disco
        self.assertEqual(len(self.cards()), 2 * len(verse_card.ESTILOS))
        self.assertEqual(len(list((self.folder / "cartoes").glob("c-*"))), 3)       # o cartão de hoje (status, tela e o do e-mail)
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
        self.assertEqual([s["value"] for s in funnel["steps"]], [1, 1, 0, 0, 0, 1, 1])      # não trocou o formato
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


def contrast(a, b):
    def lum(color):
        out = []
        for v in color[:3]:
            v /= 255
            out.append(v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4)
        return 0.2126 * out[0] + 0.7152 * out[1] + 0.0722 * out[2]
    high, low = sorted((lum(a), lum(b)), reverse=True)
    return (high + 0.05) / (low + 0.05)


class CardFormatsTest(TestCase):
    """Fase 1 do plano dos cartões: formatos de status e quadrado, leitura de 4,5:1 e versículo longo em partes."""

    def setUp(self):
        self.folder = Path(self.enterContext(TemporaryDirectory()))
        self.app = create_app(dict(TESTING=True, SECRET_KEY="somente-no-teste", DATABASE=self.folder / "formatos.db",
                                   APP_DATA_DIR=str(self.folder), PUBLIC_BASE_URL="https://bibliadebolso.com"))
        self.client = self.app.test_client()

    def test_each_format_has_its_size(self):
        for slug, spec in verse_card.FORMATOS.items():
            response = self.client.get(f"/cartao/{PSALM_23_1}.png?estilo=noite&formato={slug}&parte=1&v={verse_card.VERSAO}")
            self.assertEqual(response.status_code, 200, slug)
            self.assertEqual(Image.open(BytesIO(response.data)).size, spec["size"], slug)
        # formato desconhecido volta ao de conversa
        response = self.client.get(f"/cartao/{PSALM_23_1}.png?formato=cartaz")
        self.assertEqual(Image.open(BytesIO(response.data)).size, (1080, 1350))

    def test_part_out_of_range_is_not_found(self):
        self.assertEqual(self.client.get(f"/cartao/{PSALM_23_1}.png?parte=2").status_code, 404)
        self.assertEqual(self.client.get(f"/cartao/{PSALM_23_1}.png?parte=0").status_code, 404)
        self.assertEqual(self.client.get(f"/cartao/{PSALM_23_1}.png?parte=abc").status_code, 404)

    def test_status_keeps_the_text_away_from_whatsapp_bars(self):
        spec = verse_card.FORMATOS["status"]
        top, bottom = spec["box"]
        self.assertGreaterEqual(min(spec["ornament"], top), 300)          # o alto do status (barra e nome)
        self.assertLessEqual(max(spec["ref"], spec["site"]) + 30, 1920 - 300)   # o "responder" embaixo

    def test_long_verse_becomes_parts_instead_of_being_cut(self):
        text = " ".join(f"palavra{i}," if i % 9 == 8 else f"palavra{i}" for i in range(260)) + "."
        for slug, spec in verse_card.FORMATOS.items():
            parts = verse_card.split_text(text, slug)
            self.assertGreater(len(parts), 1, slug)
            self.assertEqual(" ".join(parts), text, slug)                # nada some, nada se repete
            width, height = spec["size"][0] - 2 * verse_card.MARGIN, spec["box"][1] - spec["box"][0]
            for part in parts:
                self.assertTrue(verse_card._fits(part, width, height, verse_card.PART_MIN), slug)
            # corta de preferência depois de uma pausa
            self.assertTrue(all(part.endswith((",", ".")) for part in parts[:-1]), (slug, parts))

    def test_short_verse_stays_in_one_card(self):
        self.assertEqual(verse_card.split_text("O SENHOR é o meu pastor; nada me faltará.", "quadrado"),
                         ["O SENHOR é o meu pastor; nada me faltará."])

    def test_parts_get_the_count_in_the_reference_and_route(self):
        with self.app.test_request_context():
            verse = verse_card.card_verse(PSALM_23_1)
        verse["text"] = " ".join(["Bem-aventurado o que confia."] * 60)
        parts = verse_card.split_text(verse["text"], "retrato")
        self.assertGreater(len(parts), 1)
        with patch("verse_card.card_verse", return_value=verse):
            last = self.client.get(f"/cartao/{PSALM_23_1}.png?parte={len(parts)}")
            self.assertEqual(last.status_code, 200)
            self.assertEqual(self.client.get(f"/cartao/{PSALM_23_1}.png?parte={len(parts) + 1}").status_code, 404)
            html = self.client.get(f"/cartao/{PSALM_23_1}").get_data(as_text=True)
        self.assertIn(f"Este versículo ficou em <span data-card-parts-count>{len(parts)}</span> cartões", html)
        self.assertIn(f"1 de {len(parts)}", html)
        self.assertNotRegex(html, r'data-card-parts\s+hidden')

    def test_text_reference_and_address_read_at_4_5_to_1(self):
        with self.app.test_request_context():
            verse = verse_card.card_verse(PSALM_23_1)
        for estilo, style in verse_card.ESTILOS.items():
            for formato, spec in verse_card.FORMATOS.items():
                image = Image.open(BytesIO(verse_card.render(verse, estilo, formato))).convert("RGB")
                w = spec["size"][0]
                # fundo logo ao lado de cada texto (fora das letras), onde o degradê está mais perto da cor do texto
                ref_bg = image.getpixel((w // 2 - 330, spec["ref"]))
                site_bg = image.getpixel((w // 2 - 330, spec["site"]))
                text_bg = image.getpixel((70, (spec["box"][0] + spec["box"][1]) // 2))
                self.assertGreaterEqual(contrast(style["ref"], ref_bg), 4.5, (estilo, formato, "referência"))
                self.assertGreaterEqual(contrast(style["muted"], site_bg), 4.5, (estilo, formato, "endereço"))
                self.assertGreaterEqual(contrast(style["ink"], text_bg), 4.5, (estilo, formato, "versículo"))

    def test_page_switches_format_without_losing_style(self):
        # robô (sem endereço curto): a imagem é a do gerador, com o formato e o fundo no endereço
        html = self.client.get(f"/cartao/{PSALM_23_1}?estilo=noite&formato=status",
                               headers={"User-Agent": "Googlebot/2.1"}).get_data(as_text=True)
        self.assertIn('data-formato="status"', html)
        self.assertIn("--cg-w:1080;--cg-h:1920", html)
        self.assertIn('download="cartao-psa-23-1-status.png"', html)
        self.assertIn(f"?estilo=noite&amp;formato=status&amp;parte=1&amp;v={verse_card.VERSAO}", html)
        for slug in verse_card.FORMATOS:
            self.assertIn(f'data-card-format="{slug}"', html)
        self.assertRegex(html, r'data-card-parts\s+hidden')               # cabe num cartão só: sem "1 de 2"
        og = re.search(r'<meta property="og:image" content="([^"]+)"', html).group(1)
        self.assertIn("formato=retrato", og)                               # a prévia do WhatsApp continua em 4:5

    def test_format_choice_is_measured(self):
        html = self.client.get(f"/cartao/{PSALM_23_1}").get_data(as_text=True)
        token = re.search(r'name="csrf-token" content="([^"]+)"', html).group(1)
        reply = self.client.post("/cartao/evento", json={"tipo": "formato", "detalhe": "status", "verso": PSALM_23_1},
                                 headers={"X-CSRF-Token": token})
        self.assertEqual(reply.status_code, 204)
        with self.app.app_context():
            from core import get_db
            row = get_db().execute("SELECT kind, detail FROM site_events WHERE kind='card_format'").fetchone()
        self.assertEqual(tuple(row), ("card_format", "status"))


class ShortAddressTest(TestCase):
    """Fase 1 do plano dos cartões: cada cartão leva bibliadebolso.com/c/<código>, que abre a página de quem recebe."""

    BROWSER = {"User-Agent": "Mozilla/5.0 (Linux; Android 14) AppleWebKit/537.36 Chrome/131 Mobile Safari/537.36"}

    def setUp(self):
        self.folder = Path(self.enterContext(TemporaryDirectory()))
        self.app = create_app(dict(TESTING=True, SECRET_KEY="somente-no-teste", DATABASE=self.folder / "link.db",
                                   APP_DATA_DIR=str(self.folder), PUBLIC_BASE_URL="https://bibliadebolso.com"))
        self.client = self.app.test_client()

    def db(self):
        from core import get_db
        return get_db()

    def page(self, query=""):
        return self.client.get(f"/cartao/{PSALM_23_1}{query}", headers=self.BROWSER).get_data(as_text=True)

    def test_generator_page_gives_people_a_short_address(self):
        html = self.page("?estilo=noite&formato=status")
        code = re.search(r'data-code="([A-Z0-9]{5})"', html).group(1)
        self.assertTrue(set(code) <= set(verse_card.CODE_ALPHABET))
        self.assertIn(f'src="/c/{code}.png?parte=1&amp;v={verse_card.VERSAO}"', html)
        self.assertIn(f"bibliadebolso.com/c/{code}", html)
        self.assertIn(f'data-url="/c/{code}"', html)
        # a mesma escolha recebe sempre o mesmo código (uma imagem só no cache)
        self.assertIn(f'data-code="{code}"', self.page("?estilo=noite&formato=status"))
        self.assertNotIn(f'data-code="{code}"', self.page("?estilo=noite"))
        with self.app.app_context():
            self.assertEqual(self.db().execute("SELECT count(*) FROM card_recipes").fetchone()[0], 2)

    def test_robots_do_not_create_recipes(self):
        html = self.client.get(f"/cartao/{PSALM_23_1}", headers={"User-Agent": "Googlebot/2.1"}).get_data(as_text=True)
        self.assertIn('data-code=""', html)
        with self.app.app_context():
            self.assertEqual(self.db().execute("SELECT count(*) FROM card_recipes").fetchone()[0], 0)

    def test_recipe_endpoint_and_image_with_the_address(self):
        html = self.page()
        token = re.search(r'name="csrf-token" content="([^"]+)"', html).group(1)
        reply = self.client.post("/cartao/receita", json={"verso": PSALM_23_1, "estilo": "floresta", "formato": "quadrado"},
                                 headers={"X-CSRF-Token": token})
        self.assertEqual(reply.status_code, 200)
        code = reply.json["codigo"]
        self.assertEqual(reply.json["endereco"], f"/c/{code}")
        image = self.client.get(reply.json["imagens"][0], headers=self.BROWSER)
        self.assertEqual(image.status_code, 200)
        self.assertEqual(Image.open(BytesIO(image.data)).size, (1080, 1080))
        self.assertIn("immutable", image.headers["Cache-Control"])
        self.assertNotIn("Set-Cookie", image.headers)
        # a imagem com endereço é outra, guardada à parte
        plain = self.client.get(f"/cartao/{PSALM_23_1}.png?estilo=floresta&formato=quadrado&parte=1&v={verse_card.VERSAO}")
        self.assertNotEqual(image.data, plain.data)
        self.assertEqual(self.client.get(f"/c/{code}.png?parte=2").status_code, 404)
        self.assertEqual(self.client.post("/cartao/receita", json={"verso": "x"}, headers={"X-CSRF-Token": token}).status_code, 400)
        self.assertEqual(self.client.post("/cartao/receita", json={"verso": PSALM_23_1}).status_code, 400)   # sem token

    def test_footer_draws_the_short_address(self):
        with self.app.test_request_context():
            verse = verse_card.card_verse(PSALM_23_1)
        with patch("verse_card.ImageDraw", create=True), patch("PIL.ImageDraw.ImageDraw.text", autospec=True) as text:
            verse_card.render(verse, "noite", "status", 1, "K7Q2M")
        drawn = [call.args[2] for call in text.call_args_list]
        self.assertIn("bibliadebolso.com/c/K7Q2M", drawn)

    def test_received_page_counts_and_attributes_the_visit(self):
        code = re.search(r'data-code="([A-Z0-9]{5})"', self.page("?estilo=noite")).group(1)
        visitor = self.app.test_client()
        reply = visitor.get(f"/c/{code}", headers=self.BROWSER)
        self.assertEqual(reply.status_code, 200)
        html = reply.get_data(as_text=True)
        self.assertIn("O SENHOR é o meu pastor", html)
        self.assertIn("Fazer o meu", html)
        self.assertIn(f'href="/cartao/{PSALM_23_1}?estilo=noite"', html)
        self.assertIn('<meta name="robots" content="noindex">', html)
        self.assertEqual(reply.headers["X-Robots-Tag"], "noindex")
        self.assertIn(f'<link rel="canonical" href="https://bibliadebolso.com/cartao/{PSALM_23_1}">', html)
        og = re.search(r'<meta property="og:image" content="([^"]+)"', html).group(1)
        self.assertTrue(og.startswith(f"https://bibliadebolso.com/c/{code}.png"), og)
        visitor.get(f"/c/{code.lower()}", headers=self.BROWSER)          # digitado em minúsculas: redireciona
        visitor.get(f"/cartao/{PSALM_23_1}", headers=self.BROWSER)       # e foi fazer o próprio
        self.client.get(f"/c/{code}", headers={"User-Agent": "Mozilla/5.0 (compatible; Googlebot/2.1)"})   # robô não conta
        with self.app.app_context():
            db = self.db()
            self.assertEqual(db.execute("SELECT opens FROM card_recipes WHERE code=?", (code,)).fetchone()[0], 1)
            rows = db.execute("SELECT path, source, campaign FROM site_events WHERE kind='view' AND source='cartao' ORDER BY id").fetchall()
            self.assertEqual([tuple(r) for r in rows], [(f"/c/{code}", "cartao", code), (f"/cartao/{PSALM_23_1}", "cartao", code)])
            import metrics
            back = metrics.card_funnel(db)["back"]
        self.assertEqual((back["opened"], back["made"]), (1, 1))

    def test_received_page_respects_do_not_track(self):
        code = re.search(r'data-code="([A-Z0-9]{5})"', self.page()).group(1)
        visitor = self.app.test_client()
        self.assertEqual(visitor.get(f"/c/{code}", headers={**self.BROWSER, "Sec-GPC": "1"}).status_code, 200)
        with visitor.session_transaction() as saved:
            self.assertNotEqual((saved.get("touch") or {}).get("source"), "cartao")

    def test_unknown_or_malformed_code_goes_to_today(self):
        for code in ("ZZZZZ", "0OIL1", "abc", "K7Q2MX"):
            reply = self.client.get(f"/c/{code}", headers=self.BROWSER)
            self.assertEqual(reply.status_code, 302, code)
            self.assertIn("/hoje", reply.headers["Location"])
        self.assertEqual(self.client.get("/c/ZZZZZ.png").status_code, 404)

    def test_old_unused_recipes_are_purged(self):
        self.page()
        with self.app.app_context():
            db = self.db()
            with db:
                db.execute("UPDATE card_recipes SET last_seen=last_seen-?", ((verse_card.RECIPE_KEEP_DAYS + 1) * 86400,))
            self.page("?estilo=sepia")
            self.assertEqual(verse_card.purge_recipes(), 1)
            self.assertEqual(db.execute("SELECT count(*) FROM card_recipes").fetchone()[0], 1)


class CardBackgroundsTest(TestCase):
    """Fase 2 do plano dos cartões: cores, fundos desenhados com variações e a guarda de leitura (4,5:1)."""

    BROWSER = {"User-Agent": "Mozilla/5.0 (Linux; Android 14) AppleWebKit/537.36 Chrome/131 Mobile Safari/537.36"}

    def setUp(self):
        self.folder = Path(self.enterContext(TemporaryDirectory()))
        self.app = create_app(dict(TESTING=True, SECRET_KEY="somente-no-teste", DATABASE=self.folder / "fundos.db",
                                   APP_DATA_DIR=str(self.folder), PUBLIC_BASE_URL="https://bibliadebolso.com"))
        self.client = self.app.test_client()


    def test_cache_limit_counts_jpeg_cards_too(self):
        import os, tempfile
        from pathlib import Path
        from unittest import mock
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            for i, ext in enumerate(["png", "jpg", "jpg", "png", "jpg"]):
                path = folder / f"{i}.{ext}"
                path.write_bytes(b"x")
                os.utime(path, (1000 + i, 1000 + i))
            with mock.patch.object(verse_card, "MAX_FILES", 2), mock.patch.object(verse_card.random, "random", return_value=0):
                verse_card._prune(folder)
            self.assertEqual(sorted(p.name for p in folder.iterdir()), ["3.png", "4.jpg"])
    def test_style_names_are_checked(self):
        import card_backgrounds as cb
        self.assertEqual(verse_card.style_or_default("cor-vinho"), "cor-vinho")
        self.assertEqual(verse_card.style_or_default("COLINAS-12"), "colinas-12")
        for bad in ("colinas-13", "colinas-0", "cor-rosa", "vitral-2", "colinas-1; drop", "../x"):
            self.assertEqual(verse_card.style_or_default(bad), verse_card.PADRAO, bad)
        self.assertEqual(verse_card.image_ext("luzes-3"), "jpg")
        self.assertEqual(verse_card.image_ext("cor-mar"), "png")
        self.assertEqual(verse_card.image_ext("noite"), "png")
        self.assertEqual(cb.name("belem-4"), "Céu de Belém · variação 4")

    def test_guard_keeps_every_background_readable(self):
        import card_backgrounds as cb
        size = (1080, 1920)
        boxes = {"ink": (200, 700, 880, 1000), "ref": (380, 1370, 700, 1430), "muted": (300, 1505, 780, 1555)}
        slugs = [f"cor-{key}" for key in cb.CORES] + [f"{key}-{n}" for key in cb.FAMILIAS for n in (1, 7)]
        for slug in slugs:
            image, colors, veil = cb.guard(cb.background(slug, size), boxes)
            light = colors["ink"] == cb.LIGHT_INK["ink"]
            for key, box in boxes.items():
                self.assertGreaterEqual(cb.contrast(colors[key], cb._worst(image, box, light)), cb.TARGET, (slug, key, veil))

    def test_same_variation_is_the_same_image_and_another_one_differs(self):
        import card_backgrounds as cb
        a = cb.background("colinas-3", (540, 675)).tobytes()
        self.assertEqual(a, cb.background("colinas-3", (540, 675)).tobytes())
        self.assertNotEqual(a, cb.background("colinas-4", (540, 675)).tobytes())

    def test_drawn_backgrounds_are_jpeg_and_colors_png(self):
        drawn = self.client.get(f"/cartao/{PSALM_23_1}.jpg?estilo=luz-2&formato=status&parte=1&v={verse_card.VERSAO}")
        self.assertEqual(drawn.status_code, 200)
        self.assertEqual(drawn.mimetype, "image/jpeg")
        image = Image.open(BytesIO(drawn.data))
        self.assertEqual((image.format, image.size), ("JPEG", (1080, 1920)))
        self.assertLess(len(drawn.data), 400 * 1024)
        color = self.client.get(f"/cartao/{PSALM_23_1}.png?estilo=cor-mar&parte=1&v={verse_card.VERSAO}")
        self.assertEqual((color.status_code, color.mimetype), (200, "image/png"))
        # um endereço só por cartão: a extensão errada não serve a imagem
        self.assertEqual(self.client.get(f"/cartao/{PSALM_23_1}.png?estilo=luz-2").status_code, 404)
        self.assertEqual(self.client.get(f"/cartao/{PSALM_23_1}.jpg?estilo=noite").status_code, 404)

    def test_page_groups_backgrounds_and_offers_another_variation(self):
        html = self.client.get(f"/cartao/{PSALM_23_1}?estilo=belem-3&formato=status", headers=self.BROWSER).get_data(as_text=True)
        for title in ("Do site", "Cores", "Desenhados"):
            self.assertIn(f'<p class="cg-group">{title}</p>', html)
        self.assertIn('data-card-style="belem-3" data-ext="jpg" data-familia="belem"', html)
        self.assertIn('data-card-style="colinas-1"', html)
        self.assertIn("Variação 3 de 12", html)
        self.assertNotRegex(html, r"data-card-variation\s+hidden")
        code = re.search(r'data-code="([A-Z0-9]{5})"', html).group(1)
        self.assertIn(f'src="/c/{code}.jpg?parte=1&amp;v={verse_card.VERSAO}"', html)
        self.assertIn('download="cartao-psa-23-1-status.jpg"', html)
        image = self.client.get(f"/c/{code}.jpg?parte=1&v={verse_card.VERSAO}")
        self.assertEqual((image.status_code, image.mimetype), (200, "image/jpeg"))
        self.assertEqual(self.client.get(f"/c/{code}.png?parte=1").status_code, 404)
        classic = self.client.get(f"/cartao/{PSALM_23_1}", headers=self.BROWSER).get_data(as_text=True)
        self.assertRegex(classic, r"data-card-variation\s+hidden")

    def test_recipe_for_a_drawn_background_points_to_jpeg(self):
        html = self.client.get(f"/cartao/{PSALM_23_1}", headers=self.BROWSER).get_data(as_text=True)
        token = re.search(r'name="csrf-token" content="([^"]+)"', html).group(1)
        reply = self.client.post("/cartao/receita", json={"verso": PSALM_23_1, "estilo": "aurora-5", "formato": "retrato"},
                                 headers={"X-CSRF-Token": token})
        self.assertTrue(reply.json["imagens"][0].startswith(f"/c/{reply.json['codigo']}.jpg?"))


class CardTextOptionsTest(TestCase):
    """Fase 3 do plano dos cartões: aba Texto do editor (letra, tamanho e alinhamento), guardados na receita."""

    BROWSER = {"User-Agent": "Mozilla/5.0 (Linux; Android 14) AppleWebKit/537.36 Chrome/131 Mobile Safari/537.36"}

    def setUp(self):
        self.folder = Path(self.enterContext(TemporaryDirectory()))
        self.app = create_app(dict(TESTING=True, SECRET_KEY="somente-no-teste", DATABASE=self.folder / "texto.db",
                                   APP_DATA_DIR=str(self.folder), PUBLIC_BASE_URL="https://bibliadebolso.com"))
        self.client = self.app.test_client()
        self.ctx = self.app.app_context()
        self.ctx.push()
        self.addCleanup(self.ctx.pop)

    def page(self, query=""):
        return self.client.get(f"/cartao/{PSALM_23_1}{query}", headers=self.BROWSER).get_data(as_text=True)

    def csrf(self):
        html = self.page()
        return re.search(r'<meta name="csrf-token" content="([^"]+)"', html).group(1)

    def test_options_are_cleaned(self):
        clean = verse_card.options({"letra": "Moderna ", "tamanho": "9", "alinhar": "diagonal"})
        self.assertEqual({k: clean[k] for k in ("letra", "tamanho", "alinhar")}, {"letra": "moderna", "tamanho": 0, "alinhar": "centro"})
        self.assertEqual(verse_card.options({"tamanho": "-2"})["tamanho"], -2)
        # a letra Forte (caixa alta) só vale para texto curto
        self.assertEqual(verse_card.options({"letra": "forte"}, "x" * 121)["letra"], "classica")
        self.assertEqual(verse_card.options({"letra": "forte"}, "x" * 120)["letra"], "forte")
        self.assertEqual(verse_card.changed_options(verse_card.options({"letra": "classica", "alinhar": "esquerda"})),
                         {"alinhar": "esquerda"})

    def test_default_card_keeps_its_old_recipe(self):
        plain = verse_card.recipe_code(PSALM_23_1, "noite", "status")
        same = verse_card.recipe_code(PSALM_23_1, "noite", "status", verse_card.options({}))
        moved = verse_card.recipe_code(PSALM_23_1, "noite", "status", verse_card.options({"alinhar": "esquerda"}))
        self.assertEqual(plain, same)
        self.assertNotEqual(plain, moved)
        spec, _ = verse_card.recipe(moved)
        self.assertEqual(spec["alinhar"], "esquerda")
        self.assertNotIn("letra", spec)

    def test_each_option_changes_the_picture(self):
        verse = verse_card.card_verse(PSALM_23_1)
        base = verse_card.render(verse, "noite", "status", 1, "ABCDE")
        self.assertEqual(base, verse_card.render(verse, "noite", "status", 1, "ABCDE", verse_card.options({})))
        seen = {base}
        for opts in ({"letra": "moderna"}, {"letra": "manuscrita"}, {"letra": "forte"}, {"tamanho": 2}, {"tamanho": -2},
                     {"alinhar": "esquerda"}, {"alinhar": "direita"}):
            picture = verse_card.render(verse, "noite", "status", 1, "ABCDE", opts)
            self.assertNotIn(picture, seen, opts)
            seen.add(picture)

    def test_size_steps_never_leave_the_box(self):
        long_text = "palavra " * 60
        spec = verse_card.FORMATOS["status"]
        width, height = spec["size"][0] - 2 * verse_card.MARGIN, spec["box"][1] - spec["box"][0]
        for letra in verse_card.LETRAS:
            for tamanho in verse_card.TAMANHOS:
                for text in ("Jesus chorou.", long_text):
                    sizes = verse_card._chosen_sizes([text], width, height, verse_card._sizes(spec), letra, tamanho)
                    font, lines, step = verse_card._fit(text, width, height, sizes, letra)
                    self.assertLessEqual(len(lines) * step, height, (letra, tamanho))
                    self.assertTrue(all(font.getlength(line) <= width for line in lines), (letra, tamanho))
        auto = verse_card._chosen_sizes(["Jesus chorou."], width, height, verse_card._sizes(spec))[0]
        bigger = verse_card._chosen_sizes(["Jesus chorou."], width, height, verse_card._sizes(spec), tamanho=2)[0]
        smaller = verse_card._chosen_sizes(["Jesus chorou."], width, height, verse_card._sizes(spec), tamanho=-2)[0]
        self.assertLess(smaller, auto)
        self.assertGreater(bigger, auto)

    def test_page_offers_the_text_tab_and_keeps_choices_in_links(self):
        html = self.page("?letra=manuscrita&alinhar=esquerda&estilo=noite")
        for name in ("Clássica", "Moderna", "Manuscrita", "Forte", "Automático", "Esquerda", "Centro", "Direita"):
            self.assertIn(name, html)
        self.assertIn('role="tablist"', html)
        self.assertIn('data-letra="manuscrita"', html)
        # o link de trocar o fundo leva a letra e o alinhamento junto
        self.assertRegex(html, r'href="/cartao/\d+\?[^"]*estilo=sepia[^"]*"')
        link = re.search(r'href="(/cartao/\d+\?[^"]*estilo=sepia[^"]*)"', html).group(1).replace("&amp;", "&")
        self.assertIn("letra=manuscrita", link)
        self.assertIn("alinhar=esquerda", link)
        code = re.search(r'data-code="([A-Z0-9]{5})"', html).group(1)
        spec, _ = verse_card.recipe(code)
        self.assertEqual((spec["letra"], spec["alinhar"], spec["estilo"]), ("manuscrita", "esquerda", "noite"))

    def test_recipe_endpoint_and_received_page_carry_the_options(self):
        token = self.csrf()
        reply = self.client.post("/cartao/receita", json={"verso": PSALM_23_1, "estilo": "noite", "letra": "forte", "tamanho": 1},
                                 headers={**self.BROWSER, "X-CSRF-Token": token})
        data = reply.get_json()
        image = self.client.get(data["imagens"][0], headers=self.BROWSER)
        self.assertEqual(image.status_code, 200)
        verse = verse_card.card_verse(PSALM_23_1)
        self.assertEqual(image.data, verse_card.render(verse, "noite", "retrato", 1, data["codigo"], {"letra": "forte", "tamanho": 1}))
        received = self.client.get(f"/c/{data['codigo']}", headers=self.BROWSER).get_data(as_text=True)
        self.assertRegex(received, r'href="/cartao/\d+\?[^"]*letra=forte')

    def test_text_event_is_recorded_clean(self):
        token = self.csrf()
        for detail in ("letra:moderna", "alinhar:qualquer", "senha:123"):
            self.assertEqual(self.client.post("/cartao/evento", json={"tipo": "texto", "detalhe": detail, "verso": PSALM_23_1},
                                              headers={**self.BROWSER, "X-CSRF-Token": token}).status_code, 204)
        from core import get_db
        rows = [r[0] for r in get_db().execute("SELECT detail FROM site_events WHERE kind='card_text' ORDER BY id")]
        self.assertEqual(rows, ["letra:moderna", "alinhar:centro", "letra:classica"])


class CardHighlightTest(TestCase):
    """Fase 3: destaque de palavras, cor da letra que passa no contraste e assinatura curta."""

    BROWSER = {"User-Agent": "Mozilla/5.0 (Linux; Android 14) AppleWebKit/537.36 Chrome/131 Mobile Safari/537.36"}

    def setUp(self):
        self.folder = Path(self.enterContext(TemporaryDirectory()))
        self.app = create_app(dict(TESTING=True, SECRET_KEY="somente-no-teste", DATABASE=self.folder / "destaque.db",
                                   APP_DATA_DIR=str(self.folder), PUBLIC_BASE_URL="https://bibliadebolso.com"))
        self.client = self.app.test_client()
        self.ctx = self.app.app_context()
        self.ctx.push()
        self.addCleanup(self.ctx.pop)

    def page(self, query=""):
        return self.client.get(f"/cartao/{PSALM_23_1}{query}", headers=self.BROWSER).get_data(as_text=True)

    def test_signature_keeps_names_and_drops_links_and_phones(self):
        clean = verse_card.clean_signature
        self.assertEqual(clean("  Com   carinho,  Ana  "), "Com carinho, Ana")
        self.assertEqual(clean("x" * 60), "x" * verse_card.ASSINATURA_MAX)
        for bad in ("Ana www.loja.com", "ana@gmail.com", "Liga 11 98765-4321", "https://x.io", "Ana 1234567"):
            self.assertEqual(clean(bad), "", bad)
        self.assertEqual(clean("Família <b>Silva</b>"), "Família Silva")

    def test_highlights_are_limited_and_counted_in_the_whole_verse(self):
        text = "um dois três quatro cinco"
        self.assertEqual(verse_card.options({"destaque": "4,0,9,x,1,2"}, text)["destaque"], [0, 1, 2])
        self.assertEqual(verse_card.options({"destaque": [3]}, text)["destaque"], [3])
        # sem palavra destacada, o estilo do destaque não entra na receita
        self.assertEqual(verse_card.changed_options(verse_card.options({"marca": "marca"}, text)), {})

    def test_only_legible_colors_are_offered_and_used(self):
        dark = [c["slug"] for c in verse_card.legible_colors("noite", "status")]
        light = [c["slug"] for c in verse_card.legible_colors("pergaminho", "status")]
        self.assertIn("creme", dark)
        self.assertNotIn("tinta", dark)
        self.assertIn("tinta", light)
        self.assertNotIn("branco", light)
        self.assertTrue(all(c["ratio"] >= 4.5 for c in verse_card.legible_colors("aurora-2", "retrato")))
        verse = verse_card.card_verse(PSALM_23_1)
        base = verse_card.render(verse, "noite", "status", 1, "ABCDE")
        # cor ilegível neste fundo: o cartão fica como no automático
        self.assertEqual(base, verse_card.render(verse, "noite", "status", 1, "ABCDE", {"cor": "tinta"}))
        self.assertNotEqual(base, verse_card.render(verse, "noite", "status", 1, "ABCDE", {"cor": "dourado-claro"}))

    def test_highlight_and_signature_change_the_picture(self):
        verse = verse_card.card_verse(PSALM_23_1)
        base = verse_card.render(verse, "pergaminho", "retrato", 1, "ABCDE")
        seen = {base}
        for opts in ({"destaque": [1]}, {"destaque": [1], "marca": "marca"}, {"destaque": [1], "marca": "sublinhado"},
                     {"assinatura": "Com carinho, Ana"}, {"destaque": [0, 2], "letra": "forte", "assinatura": "Ana"}):
            picture = verse_card.render(verse, "pergaminho", "retrato", 1, "ABCDE", opts)
            self.assertNotIn(picture, seen, opts)
            seen.add(picture)
        for estilo in ("aurora-2", "cor-mar"):
            for formato in verse_card.FORMATOS:
                verse_card.render(verse, estilo, formato, 1, "ABCDE", {"assinatura": "Com carinho, Ana e família", "cor": "creme",
                                                                       "destaque": [0, 1, 2], "marca": "marca"})

    def test_page_lists_words_colors_and_signature(self):
        html = self.page("?estilo=noite&destaque=1&assinatura=Ana")
        self.assertIn("Destacar palavras", html)
        self.assertIn('data-card-word="1" aria-pressed="true"', html)
        self.assertIn("Cor da letra", html)
        self.assertIn('data-value="creme"', html)
        self.assertNotIn('data-value="tinta"', html)
        self.assertIn("Escondidas neste fundo:", html)
        self.assertIn('value="Ana"', html)
        code = re.search(r'data-code="([A-Z0-9]{5})"', html).group(1)
        spec, _ = verse_card.recipe(code)
        self.assertEqual((spec["destaque"], spec["assinatura"]), ([1], "Ana"))
        self.assertNotIn("marca", spec)

    def test_received_page_does_not_hand_over_the_signature(self):
        code = verse_card.recipe_code(PSALM_23_1, "noite", "status", verse_card.options({"assinatura": "Ana", "destaque": "2"}))
        html = self.client.get(f"/c/{code}", headers=self.BROWSER).get_data(as_text=True)
        own = re.search(r'href="(/cartao/\d+[^"]*)"[^>]*>\s*Fazer o meu', html) or re.search(r'href="(/cartao/\d+\?[^"]*destaque[^"]*)"', html)
        self.assertIsNotNone(own)
        self.assertNotIn("assinatura", own.group(1))
        self.assertIn("destaque=2", own.group(1))

    def test_recipe_endpoint_returns_the_colors_for_the_new_background(self):
        token = re.search(r'<meta name="csrf-token" content="([^"]+)"', self.page()).group(1)
        data = self.client.post("/cartao/receita", json={"verso": PSALM_23_1, "estilo": "pergaminho", "assinatura": "Ana www.x.com"},
                                headers={**self.BROWSER, "X-CSRF-Token": token}).get_json()
        self.assertIn("tinta", [c["slug"] for c in data["cores"]])
        self.assertIn("Branco", data["escondidas"])
        self.assertEqual(data["assinatura"], "")
        for detail, kept in (("destaque:3,4", "destaque:on"), ("assinatura:Maria", "assinatura:on"), ("cor:creme", "cor:creme")):
            self.client.post("/cartao/evento", json={"tipo": "texto", "detalhe": detail, "verso": PSALM_23_1},
                             headers={**self.BROWSER, "X-CSRF-Token": token})
            from core import get_db
            last = get_db().execute("SELECT detail FROM site_events WHERE kind='card_text' ORDER BY id DESC LIMIT 1").fetchone()[0]
            self.assertEqual(last, kept)


class CardPassageTest(TestCase):
    """Fase 3: trecho de até 4 versículos seguidos e os formatos Tela do celular e Telão."""

    BROWSER = {"User-Agent": "Mozilla/5.0 (Linux; Android 14) AppleWebKit/537.36 Chrome/131 Mobile Safari/537.36"}

    def setUp(self):
        self.folder = Path(self.enterContext(TemporaryDirectory()))
        self.app = create_app(dict(TESTING=True, SECRET_KEY="somente-no-teste", DATABASE=self.folder / "trecho.db",
                                   APP_DATA_DIR=str(self.folder), PUBLIC_BASE_URL="https://bibliadebolso.com"))
        self.client = self.app.test_client()
        self.ctx = self.app.app_context()
        self.ctx.push()
        self.addCleanup(self.ctx.pop)

    def test_passage_joins_up_to_four_verses_of_the_same_chapter(self):
        first = verse_card.card_verse(PSALM_23_1)
        passage = verse_card.card_passage(PSALM_23_1, PSALM_23_1 + 3)
        self.assertTrue(passage["text"].startswith(first["text"]))
        self.assertIn("–", passage["reference"])
        self.assertEqual(passage["ate"], PSALM_23_1 + 3)
        # pedir mais de 4 para no quarto; pedir para trás ou lixo dá o versículo sozinho
        self.assertEqual(verse_card.card_passage(PSALM_23_1, PSALM_23_1 + 9)["ate"], PSALM_23_1 + 3)
        self.assertEqual(verse_card.card_passage(PSALM_23_1, PSALM_23_1 - 1), first)
        self.assertEqual(verse_card.card_passage(PSALM_23_1, "abc"), first)
        self.assertEqual(len(verse_card.following_verses(PSALM_23_1)), verse_card.MAX_TRECHO - 1)

    def test_passage_walks_past_merged_records(self):
        # 4 Macabeus 8:28-29 é um registro só (o id seguinte não existe) e fecha o capítulo
        following = verse_card.following_verses(52007026)
        self.assertEqual([v["verse"] for v in following], ["27", "28-29"])
        passage = verse_card.card_passage(52007026, 52007028)
        self.assertTrue(passage["reference"].endswith("8:26–29"), passage["reference"])
        # registro sem texto nesta edição (Sirácida 11:15-16): o trecho para antes, sem prometer versículos que faltam
        self.assertEqual(verse_card.following_verses(43010014), [])
        self.assertEqual([v["verse"] for v in verse_card.following_verses(43010012)], ["13", "14"])

    def test_passage_never_crosses_into_the_next_chapter(self):
        first = verse_card.card_verse(PSALM_23_1)
        last = PSALM_23_1
        while True:
            nxt = verse_card.card_verse(last + 1)
            if nxt is None or nxt["chapter"] != first["chapter"] or nxt["book_code"] != first["book_code"]:
                break
            last += 1
        self.assertEqual(verse_card.following_verses(last), [])
        self.assertEqual(verse_card.card_passage(last, last + 3)["id"], last)
        self.assertNotIn("ate", verse_card.card_passage(last, last + 3))

    def test_passage_recipe_page_and_image(self):
        html = self.client.get(f"/cartao/{PSALM_23_1}?ate={PSALM_23_1 + 2}", headers=self.BROWSER).get_data(as_text=True)
        self.assertIn('data-card-tab="trecho"', html)
        self.assertIn(f'data-ate="{PSALM_23_1 + 2}"', html)
        code = re.search(r'data-code="([A-Z0-9]{5})"', html).group(1)
        spec, verse = verse_card.recipe(code)
        self.assertEqual(spec["ate"], PSALM_23_1 + 2)
        self.assertIn("–", verse["reference"])
        image = self.client.get(f"/c/{code}.png?parte=1", headers=self.BROWSER)
        self.assertEqual(image.status_code, 200)
        received = self.client.get(f"/c/{code}", headers=self.BROWSER).get_data(as_text=True)
        self.assertIn(f"ate={PSALM_23_1 + 2}", received)
        # o versículo sozinho continua com a receita de antes
        self.assertEqual(verse_card.recipe_code(PSALM_23_1, "pergaminho", "retrato"),
                         verse_card.recipe_code(PSALM_23_1, "pergaminho", "retrato", None, PSALM_23_1))

    def test_new_formats_draw_at_their_size(self):
        verse = verse_card.card_verse(PSALM_23_1)
        for formato, size in (("tela", (1080, 2340)), ("telao", (1920, 1080))):
            for estilo in ("pergaminho", "aurora-1"):
                picture = Image.open(BytesIO(verse_card.render(verse, estilo, formato, 1, "ABCDE")))
                self.assertEqual(picture.size, size)
            response = self.client.get(f"/cartao/{PSALM_23_1}.png?estilo=noite&formato={formato}")
            self.assertEqual(Image.open(BytesIO(response.data)).size, size)


class CardPhotoLayerTest(TestCase):
    """Fase 3: cartão com a foto da pessoa. O site só manda a camada do texto; a foto fica no celular."""

    BROWSER = {"User-Agent": "Mozilla/5.0 (Linux; Android 14) AppleWebKit/537.36 Chrome/131 Mobile Safari/537.36"}

    def setUp(self):
        self.folder = Path(self.enterContext(TemporaryDirectory()))
        self.app = create_app(dict(TESTING=True, SECRET_KEY="somente-no-teste", DATABASE=self.folder / "foto.db",
                                   APP_DATA_DIR=str(self.folder), PUBLIC_BASE_URL="https://bibliadebolso.com"))
        self.client = self.app.test_client()
        self.ctx = self.app.app_context()
        self.ctx.push()
        self.addCleanup(self.ctx.pop)

    def test_layer_is_transparent_text_at_the_card_size_without_cookie(self):
        code = verse_card.recipe_code(PSALM_23_1, "noite", "status", verse_card.options({"letra": "manuscrita", "destaque": "1"}))
        response = self.client.get(f"/c/{code}/camada.png?parte=1&v={verse_card.VERSAO}", headers=self.BROWSER)
        self.assertEqual(response.status_code, 200)
        self.assertNotIn("Set-Cookie", response.headers)
        self.assertIn("immutable", response.headers["Cache-Control"])
        picture = Image.open(BytesIO(response.data))
        self.assertEqual((picture.mode, picture.size), ("RGBA", (1080, 1920)))
        alpha = picture.getchannel("A")
        self.assertEqual(alpha.getpixel((5, 5)), 0)                   # canto: transparente (a foto aparece)
        self.assertGreater(alpha.getextrema()[1], 200)                 # o texto é opaco
        # letra clara: o que é opaco é claro
        pixels = picture.load()
        opaque = [pixels[x, y] for x in range(0, 1080, 3) for y in range(0, 1920, 3) if pixels[x, y][3] > 250]
        self.assertTrue(opaque and sum(sum(p[:3]) / 3 for p in opaque) / len(opaque) > 150)

    def test_photo_script_uses_the_card_size_not_the_screen_size(self):
        # img.width é o tamanho mostrado (até 26rem); as caixas do texto estão em pixels do cartão
        script = (Path(verse_card.ROOT) / "static" / "cartao-foto.js").read_text()
        self.assertIn('getAttribute("width")', script)
        self.assertNotRegex(script, r"img\.(width|height)\)")

    def test_layer_refuses_unknown_code_and_parts(self):
        self.assertEqual(self.client.get("/c/ZZZZZ/camada.png").status_code, 404)
        code = verse_card.recipe_code(PSALM_23_1, "noite", "retrato")
        self.assertEqual(self.client.get(f"/c/{code}/camada.png?parte=9").status_code, 404)

    def test_page_offers_the_photo_and_records_only_the_choice(self):
        html = self.client.get(f"/cartao/{PSALM_23_1}", headers=self.BROWSER).get_data(as_text=True)
        self.assertIn("A foto não sai do seu celular.", html)
        self.assertIn("cartao-foto.js", html)
        self.assertIn("data-boxes=", html)
        token = re.search(r'<meta name="csrf-token" content="([^"]+)"', html).group(1)
        for detail, kept in (("escolheu", "escolheu"), ("pb", "pb"), ("data:image/png;base64,AAAA", "escolheu")):
            self.client.post("/cartao/evento", json={"tipo": "foto", "detalhe": detail, "verso": PSALM_23_1},
                             headers={**self.BROWSER, "X-CSRF-Token": token})
            from core import get_db
            last = get_db().execute("SELECT detail FROM site_events WHERE kind='card_photo' ORDER BY id DESC LIMIT 1").fetchone()[0]
            self.assertEqual(last, kept)


class CardTemplatesTest(TestCase):
    """Fase 3: modelos guardados na conta (o jeito do cartão, para usar em outro versículo)."""

    BROWSER = {"User-Agent": "Mozilla/5.0 (Linux; Android 14) AppleWebKit/537.36 Chrome/131 Mobile Safari/537.36"}

    def setUp(self):
        self.folder = Path(self.enterContext(TemporaryDirectory()))
        self.app = create_app(dict(TESTING=True, SECRET_KEY="somente-no-teste", DATABASE=self.folder / "modelos.db",
                                   APP_DATA_DIR=str(self.folder), PUBLIC_BASE_URL="https://bibliadebolso.com"))
        self.client = self.app.test_client()
        with self.app.app_context():
            from core import get_db
            db = get_db()
            with db:
                db.executemany("INSERT INTO users(google_sub,email,name,phone_e164) VALUES(?,?,?,?)",
                               [("ana", "ana@example.test", "Ana", "+5511987654321"), ("bia", "bia@example.test", "Bia", "+5511987654322")])

    def login(self, user_id, client=None):
        with (client or self.client).session_transaction() as saved:
            saved["user_id"] = user_id
            saved["_csrf"] = "protecao"

    def save(self, **body):
        return self.client.post("/cartao/modelos", json=body, headers={**self.BROWSER, "X-CSRF-Token": "protecao"})

    def test_visitor_is_asked_to_sign_in(self):
        html = self.client.get(f"/cartao/{PSALM_23_1}", headers=self.BROWSER).get_data(as_text=True)
        self.assertIn("para guardar modelos", html)
        self.assertNotIn("data-card-model-form", html)
        with self.client.session_transaction() as saved:
            saved["_csrf"] = "protecao"
        self.assertEqual(self.save(nome="x").status_code, 401)

    def test_template_keeps_the_look_not_the_verse(self):
        self.login(1)
        data = self.save(nome="  Meu   Natal ", estilo="belem-4", formato="status", letra="manuscrita", cor="creme",
                         assinatura="Com carinho, Ana", destaque=[1, 2], ate=PSALM_23_1 + 2, verso=PSALM_23_1).get_json()
        self.assertTrue(data["ok"])
        [model] = data["modelos"]
        self.assertEqual(model["nome"], "Meu Natal")
        self.assertEqual(model["spec"], {"estilo": "belem-4", "formato": "status", "letra": "manuscrita", "tamanho": 0,
                                         "alinhar": "centro", "cor": "creme", "assinatura": "Com carinho, Ana"})
        self.assertNotIn("destaque", model["query"])
        # na página de outro versículo o modelo aparece com o link que aplica o jeito
        html = self.client.get(f"/cartao/{PSALM_23_1 + 1}", headers=self.BROWSER).get_data(as_text=True)
        link = re.search(r'href="(/cartao/\d+\?[^"]*)"[^>]*>Meu Natal<', html).group(1).replace("&amp;", "&")
        for part in ("estilo=belem-4", "formato=status", "letra=manuscrita", "cor=creme", "assinatura=Com"):
            self.assertIn(part, link)
        applied = self.client.get(link, headers=self.BROWSER).get_data(as_text=True)
        self.assertIn('data-letra="manuscrita"', applied)

    def test_only_three_per_account_and_only_the_owner_deletes(self):
        self.login(1)
        for n in range(5):
            data = self.save(nome=f"m{n}").get_json()
        self.assertEqual([m["nome"] for m in data["modelos"]], ["m2", "m3", "m4"])
        first = data["modelos"][0]["id"]
        other = self.app.test_client()
        self.login(2, other)
        other.post(f"/cartao/modelos/{first}/apagar", json={}, headers={**self.BROWSER, "X-CSRF-Token": "protecao"})
        with self.app.app_context():
            self.assertEqual(len(verse_card.templates_of(1)), 3)
            self.assertEqual(verse_card.templates_of(2), [])
        data = self.client.post(f"/cartao/modelos/{first}/apagar", json={},
                                headers={**self.BROWSER, "X-CSRF-Token": "protecao"}).get_json()
        self.assertEqual([m["nome"] for m in data["modelos"]], ["m3", "m4"])

    def test_form_without_javascript_saves_and_returns_to_the_card(self):
        self.login(1)
        reply = self.client.post("/cartao/modelos", data={"csrf_token": "protecao", "nome": "Simples", "verso": PSALM_23_1,
                                                          "estilo": "noite", "alinhar": "esquerda", "ate": PSALM_23_1 + 1},
                                 headers=self.BROWSER)
        self.assertEqual(reply.status_code, 302)
        self.assertIn(f"ate={PSALM_23_1 + 1}", reply.headers["Location"])
        self.assertIn("estilo=noite", reply.headers["Location"])
        self.assertIn("alinhar=esquerda", reply.headers["Location"])

    def test_templates_leave_with_the_account(self):
        self.login(1)
        self.save(nome="Some comigo", assinatura="Ana")
        with self.app.app_context():
            from core import get_db
            db = get_db()
            with db:
                db.execute("DELETE FROM users WHERE id=1")
            self.assertEqual(db.execute("SELECT count(*) FROM card_templates").fetchone()[0], 0)


class DailyCardTest(TestCase):
    """Fase 4: cartão de hoje no /hoje, pronto para o status e para o papel de parede."""

    BROWSER = {"User-Agent": "Mozilla/5.0 (Linux; Android 14) AppleWebKit/537.36 Chrome/131 Mobile Safari/537.36"}

    def setUp(self):
        verse_card._daily_codes.clear()
        self.folder = Path(self.enterContext(TemporaryDirectory()))
        self.app = create_app(dict(TESTING=True, SECRET_KEY="somente-no-teste", DATABASE=self.folder / "dia.db",
                                   APP_DATA_DIR=str(self.folder), PUBLIC_BASE_URL="https://bibliadebolso.com"))
        self.client = self.app.test_client()

    def test_style_rotates_through_the_drawn_families(self):
        from datetime import timedelta
        import card_backgrounds
        days = [date(2026, 12, 22) + timedelta(days=i) for i in range(len(card_backgrounds.FAMILIAS))]
        styles = [verse_card.daily_style(d) for d in days]
        self.assertEqual({s.rsplit("-", 1)[0] for s in styles}, set(card_backgrounds.FAMILIAS))   # uma família por dia
        self.assertTrue(all(verse_card.style_or_default(s) == s for s in styles))                  # todos válidos
        self.assertEqual(verse_card.daily_style(days[0]), verse_card.daily_style(days[0]))         # o mesmo para todos

    def test_today_page_shows_the_card_with_status_and_wallpaper(self):
        day = date(2026, 12, 22)
        with patch("journey.today", return_value=day):
            verse = journey.daily_verse()
            html = self.client.get("/hoje", headers=self.BROWSER).get_data(as_text=True)
            again = self.client.get("/hoje", headers=self.BROWSER).get_data(as_text=True)
        self.assertIn("data-daily-card", html)
        self.assertIn("Postar no status", html)
        self.assertIn("Papel de parede", html)
        self.assertIn("cartao-dia.js", html)
        estilo = verse_card.daily_style(day)
        self.assertIn(f"estilo={estilo}", html)                          # "Editar" abre o gerador com o fundo de hoje
        codes = re.findall(r'data-url="/c/([A-Za-z0-9]+)"', html)
        self.assertEqual(len(codes), 1)
        self.assertEqual(codes, re.findall(r'data-url="/c/([A-Za-z0-9]+)"', again))     # mesma receita a cada visita
        with self.app.app_context():
            spec, found = verse_card.recipe(codes[0])
        self.assertEqual((spec["estilo"], spec["formato"], found["id"]), (estilo, "status", verse["id"]))
        papel = re.search(r'href="(/c/[A-Za-z0-9]+\.(?:png|jpg)\?[^"]+)" download="([^"]+)"', html)
        self.assertTrue(papel)
        self.assertTrue(papel.group(2).endswith("-papel-de-parede." + verse_card.image_ext(estilo)))
        image = self.client.get(papel.group(1).replace("&amp;", "&"))
        self.assertEqual(image.status_code, 200)
        self.assertEqual(Image.open(BytesIO(image.data)).size, verse_card.FORMATOS["tela"]["size"])

    def test_today_page_does_not_write_a_recipe_each_visit(self):
        day = date(2026, 12, 22)
        with patch("journey.today", return_value=day):
            self.client.get("/hoje", headers=self.BROWSER)
            with patch("verse_card.recipe_code", side_effect=AssertionError("foi ao banco de novo")):
                self.assertEqual(self.client.get("/hoje", headers=self.BROWSER).status_code, 200)

    def test_thumbnail_is_small_and_cached_apart(self):
        with self.app.app_context(), self.app.test_request_context():
            code = verse_card.recipe_code(PSALM_23_1, "colinas-1", "status")
        ext = verse_card.image_ext("colinas-1")
        full = self.client.get(f"/c/{code}.{ext}?parte=1&v={verse_card.VERSAO}")
        mini = self.client.get(f"/c/{code}.{ext}?parte=1&v={verse_card.VERSAO}&mini=1")
        self.assertEqual(mini.status_code, 200)
        self.assertEqual(Image.open(BytesIO(mini.data)).size[0], verse_card.MINI_WIDTH)
        self.assertLess(len(mini.data), len(full.data) / 3)
        self.assertNotEqual(full.headers["ETag"], mini.headers["ETag"])

    def test_daily_events_are_counted_in_the_panel(self):
        import metrics
        with self.client.session_transaction() as saved:
            saved["_csrf"] = "protecao"
        for detail in ("status", "papel", "status", "outra"):
            self.client.post("/cartao/evento", json={"tipo": "dia", "detalhe": detail, "verso": PSALM_23_1},
                             headers={**self.BROWSER, "X-CSRF-Token": "protecao"})
        with self.app.app_context():
            from core import get_db
            rows = get_db().execute("SELECT detail FROM site_events WHERE kind='card_daily'").fetchall()
        self.assertEqual(sorted(r[0] for r in rows), ["papel", "status", "status", "status"])
        with self.app.app_context():
            from core import get_db
            funnel = metrics.card_funnel(get_db())
        self.assertGreaterEqual(funnel["daily"].get("status", 0), 1)


class DailyMailImageTest(TestCase):
    """Fase 4: o e-mail do versículo do dia leva o cartão de hoje como imagem."""

    def setUp(self):
        verse_card._daily_codes.clear()
        self.folder = Path(self.enterContext(TemporaryDirectory()))
        self.app = create_app(dict(TESTING=True, SECRET_KEY="somente-no-teste", DATABASE=self.folder / "mail.db",
                                   APP_DATA_DIR=str(self.folder), PUBLIC_BASE_URL="https://bibliadebolso.com"))
        self.client = self.app.test_client()

    def test_mail_image_is_the_absolute_short_address_and_opens(self):
        day = date(2026, 12, 22)
        with patch("journey.today", return_value=day), self.app.test_request_context():
            verse = journey.daily_verse(day)
            image = verse_card.daily_mail_image(verse, day)
        self.assertTrue(image["src"].startswith("https://bibliadebolso.com/c/"))
        self.assertEqual((image["width"], image["height"]), verse_card.FORMATOS["retrato"]["size"])
        response = self.client.get(image["src"].removeprefix("https://bibliadebolso.com"))
        self.assertEqual(response.status_code, 200)

    def test_html_escapes_the_verse_and_keeps_the_text_version(self):
        import verse_mail
        verse = {"id": 1, "text": 'Amor <b>"puro"</b> & paz', "reference": "Teste 1:1"}
        image = {"src": "https://bibliadebolso.com/c/ABCDE.png?parte=1&v=1", "width": 1080, "height": 1350}
        subject, text, html = verse_mail.compose({"name": "Ana<x> Souza"}, verse, "tok", "https://bibliadebolso.com", image)
        self.assertNotIn("<b>", html)
        self.assertIn("&lt;b&gt;", html)
        self.assertIn("Ana&lt;x&gt;, o versículo", html)
        self.assertIn("?parte=1&amp;v=1", html)
        self.assertIn('Amor <b>"puro"</b> & paz', text)
        self.assertIsNone(verse_mail.compose({"name": "Ana"}, verse, "tok", "https://x", None)[2])   # sem imagem, só texto

    def test_mail_goes_as_text_when_the_card_fails(self):
        import verse_mail
        with self.app.test_request_context(), patch("verse_card.daily_mail_image", side_effect=OSError("sem fonte")):
            self.assertIsNone(verse_mail._mail_image({"id": PSALM_23_1, "text": "x"}, date(2026, 12, 22)))

    def test_resend_gets_html_only_when_there_is_one(self):
        import social_mail
        calls = []

        class Answer:
            status_code = 200
        env = {"RESEND_API_KEY": "k", "PASSWORD_EMAIL_FROM": "a@b.test"}
        with patch.dict(os.environ, env), patch("requests.post", side_effect=lambda *a, **k: calls.append(k["json"]) or Answer()):
            self.assertTrue(social_mail._send("x@y.test", "s", "t", "https://u"))
            self.assertTrue(social_mail._send("x@y.test", "s", "t", "https://u", "<p>oi</p>"))
        self.assertNotIn("html", calls[0])
        self.assertEqual((calls[1]["html"], calls[1]["text"]), ("<p>oi</p>", "t"))


class CardCollectionsTest(TestCase):
    """Fase 4: coleções de cartões por data cristã (/cartoes) e cartões no sitemap para o Google Imagens."""

    BROWSER = {"User-Agent": "Mozilla/5.0 (Linux; Android 14) AppleWebKit/537.36 Chrome/131 Mobile Safari/537.36"}
    GOOGLE = {"User-Agent": "Mozilla/5.0 (compatible; Googlebot/2.1; +http://www.google.com/bot.html)"}

    def setUp(self):
        self.folder = Path(self.enterContext(TemporaryDirectory()))
        self.app = create_app(dict(TESTING=True, SECRET_KEY="somente-no-teste", DATABASE=self.folder / "colecoes.db",
                                   APP_DATA_DIR=str(self.folder), PUBLIC_BASE_URL="https://bibliadebolso.com"))
        self.client = self.app.test_client()
        self.enterContext(patch("journey.today", return_value=date(2026, 12, 22)))

    def recipes(self):
        with self.app.app_context():
            from core import get_db
            return get_db().execute("SELECT count(*) FROM card_recipes").fetchone()[0]

    def test_every_theme_has_a_valid_background_and_title(self):
        from journey_content import THEMES
        for theme in THEMES:
            self.assertEqual(verse_card.style_or_default(verse_card.FUNDO_DO_TEMA[theme[0]]), verse_card.FUNDO_DO_TEMA[theme[0]])
            self.assertIn(theme[0], verse_card.TITULO_COLECAO)

    def test_christmas_collection_shows_cards_with_text_and_editor_links(self):
        html = self.client.get("/cartoes/natal", headers=self.BROWSER).get_data(as_text=True)
        self.assertIn("<h1>Cartões de Natal</h1>", html)
        minis = re.findall(r'src="(/cartao/\d+\.(?:png|jpg)\?estilo=belem-1&amp;formato=retrato[^"]*mini=1)"', html)
        self.assertGreaterEqual(len(minis), 10)
        self.assertIn("estilo=belem-1", html)               # "Usar este cartão" abre o gerador com o fundo de Natal
        self.assertIn("Lucas", html)                        # o versículo também vai em texto
        mini = self.client.get(minis[0].replace("&amp;", "&"))
        self.assertEqual(mini.status_code, 200)
        self.assertEqual(Image.open(BytesIO(mini.data)).size[0], verse_card.MINI_WIDTH)
        self.assertEqual(self.recipes(), 0)                 # a coleção não grava receitas (é a mesma para todos)

    def test_index_lists_open_dates_and_hides_closed_ones(self):
        html = self.client.get("/cartoes", headers=self.BROWSER).get_data(as_text=True)
        self.assertIn("/cartoes/natal", html)
        self.assertIn("/cartoes/ano-novo", html)
        self.assertNotIn("/cartoes/pascoa", html)           # a Páscoa só abre 30 dias antes
        self.assertEqual(self.client.get("/cartoes/pascoa").status_code, 404)
        self.assertEqual(self.client.get("/cartoes/nao-existe").status_code, 404)

    def test_theme_page_links_to_its_cards(self):
        html = self.client.get("/versiculos-sobre/natal", headers=self.BROWSER).get_data(as_text=True)
        self.assertIn('href="/cartoes/natal"', html)

    def test_sitemap_lists_collections_and_card_pages_with_images(self):
        xml = self.client.get("/sitemap.xml").get_data(as_text=True)
        self.assertIn('xmlns:image="http://www.google.com/schemas/sitemap-image/1.1"', xml)
        natal = re.search(r"<url><loc>https://bibliadebolso.com/cartoes/natal</loc>(.*?)</url>", xml)
        self.assertTrue(natal)
        self.assertGreaterEqual(natal.group(1).count("<image:loc>"), 10)
        self.assertIn("estilo=belem-1&amp;formato=retrato", natal.group(1))
        self.assertIn("<loc>https://bibliadebolso.com/cartoes</loc>", xml)
        cards = re.findall(r"<url><loc>https://bibliadebolso.com/cartao/(\d+)</loc><image:image><image:loc>https://bibliadebolso.com/cartao/\1\.png", xml)
        import daily_verses
        self.assertEqual(len(cards), len(daily_verses.daily_refs()))
        self.assertNotIn("/cartoes/pascoa", xml)

    def test_search_engines_and_the_map_check_create_no_recipes(self):
        import seo
        self.client.get(f"/cartao/{PSALM_23_1}", headers=self.GOOGLE)
        self.client.get(f"/cartao/{PSALM_23_1}", headers={"User-Agent": seo.HEALTH_AGENT, "DNT": "1"})
        self.assertEqual(self.recipes(), 0)


class WhatsAppCardTest(TestCase):
    """Fase 4: o cartão de hoje no cabeçalho do WhatsApp, pronto mas desligado até VERSE_WHATSAPP_IMAGE=1."""

    ENV = {"VERSE_WHATSAPP": "1", "WHATSAPP_TOKEN": "t", "WHATSAPP_PHONE_ID": "1", "WHATSAPP_VERSE_TEMPLATE": "versiculo_do_dia",
           "HOMOLOGACAO": "0", "STAGING": "0"}

    def setUp(self):
        verse_card._daily_codes.clear()
        self.folder = Path(self.enterContext(TemporaryDirectory()))
        self.app = create_app(dict(TESTING=True, SECRET_KEY="somente-no-teste", DATABASE=self.folder / "zap.db",
                                   APP_DATA_DIR=str(self.folder), PUBLIC_BASE_URL="https://bibliadebolso.com"))
        with self.app.app_context():
            from core import get_db
            db = get_db()
            with db:
                db.execute("INSERT INTO users(google_sub,email,name,phone_e164) VALUES('ana','ana@example.test','Ana','+5511987654321')")
                db.execute("INSERT INTO verse_whatsapp(user_id,hour,token,phone) VALUES(1,7,'tok','+5511987654321')")

    def flush(self, env):
        import verse_mail
        from datetime import datetime
        from events import BRT
        calls = []
        send = lambda *args: calls.append(args) or (True, "")
        with patch.dict(os.environ, env), self.app.test_request_context():
            self.assertEqual(verse_mail.flush_whatsapp(send, datetime(2026, 12, 22, 7, 5, tzinfo=BRT)), 1)
        return calls

    def test_off_by_default_sends_text_only(self):
        (call,) = self.flush({**self.ENV, "VERSE_WHATSAPP_IMAGE": ""})
        self.assertEqual(len(call), 2)                     # número e variáveis, sem imagem

    def test_switch_on_sends_the_card_of_the_day(self):
        (call,) = self.flush({**self.ENV, "VERSE_WHATSAPP_IMAGE": "1"})
        to, params, image = call
        self.assertEqual(to, "5511987654321")
        self.assertRegex(image, r"^https://bibliadebolso\.com/c/[A-Za-z0-9]+\.(png|jpg)\?parte=1&v=")
        self.assertEqual(len(params), 3)

    def test_without_the_card_nobody_is_claimed_and_the_next_round_retries(self):
        import verse_mail
        from datetime import datetime
        from events import BRT
        calls = []
        send = lambda *args: calls.append(args) or (True, "")
        with patch.dict(os.environ, {**self.ENV, "VERSE_WHATSAPP_IMAGE": "1"}), self.app.test_request_context():
            with patch("verse_card.daily_mail_image", side_effect=OSError("sem fonte")):
                self.assertEqual(verse_mail.flush_whatsapp(send, datetime(2026, 12, 22, 7, 5, tzinfo=BRT)), 0)
            from core import get_db
            self.assertEqual(get_db().execute("SELECT last_day FROM verse_whatsapp").fetchone()[0], "")
            self.assertEqual(calls, [])
            self.assertEqual(verse_mail.flush_whatsapp(send, datetime(2026, 12, 22, 8, 5, tzinfo=BRT)), 1)
        self.assertEqual(len(calls[0]), 3)

    def test_long_verse_still_gets_the_first_card_in_the_header(self):
        with self.app.test_request_context():
            verse = {"id": PSALM_23_1, "book_code": "PSA", "chapter": 23, "verse": 1, "reference": "Salmos 23:1",
                     "text": "palavra " * 120}
            self.assertIsNone(verse_card.daily_mail_image(verse, date(2026, 12, 22)))
            self.assertTrue(verse_card.daily_mail_image(verse, date(2026, 12, 22), first_part=True)["src"].startswith("https://"))

    def test_meta_request_puts_the_image_in_the_header(self):
        import notify
        captured = {}

        class Reply:
            status_code = 200
        with patch.dict(os.environ, {"WHATSAPP_TOKEN": "t", "WHATSAPP_PHONE_ID": "1", "HOMOLOGACAO": "0", "STAGING": "0"}), \
                patch("notify.requests.post", lambda url, json=None, **k: captured.update(body=json) or Reply()):
            ok = notify.send_template("5511987654321", "versiculo_do_dia", ["a", "b", "c"], header_image="https://x.test/c/A.png")
            self.assertEqual(ok, (True, ""))
            components = captured["body"]["template"]["components"]
            self.assertEqual(components[0], {"type": "header", "parameters": [{"type": "image", "image": {"link": "https://x.test/c/A.png"}}]})
            self.assertEqual(components[1]["type"], "body")
            self.assertFalse(notify.send_template("5511987654321", "v", ["a"], header_image="http://x.test/a.png")[0])
