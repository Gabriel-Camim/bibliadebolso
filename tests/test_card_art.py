"""Fase 5: acervo de fundos dos cartões (artes prontas, só licenças com uso comercial livre, aprovadas pelo dono)."""
import os
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from PIL import Image

import card_art
from app import create_app


def picture(size=(1600, 1200), color=(40, 70, 110)):
    out = BytesIO()
    Image.new("RGB", size, color).save(out, "JPEG")
    return out.getvalue()


MET_SEARCH = {"total": 3, "objectIDs": [11, 12, 13]}
MET_OBJECTS = {
    11: {"objectID": 11, "isPublicDomain": True, "primaryImage": "https://images.metmuseum.org/a.jpg",
         "title": "Paisagem com rio", "artistDisplayName": "Pintor Antigo", "objectDate": "1850",
         "objectURL": "https://www.metmuseum.org/art/collection/search/11"},
    12: {"objectID": 12, "isPublicDomain": False, "primaryImage": "https://images.metmuseum.org/b.jpg", "title": "Com direitos"},
    13: {"objectID": 13, "isPublicDomain": True, "primaryImage": "", "title": "Sem imagem"},
}
AIC = {"config": {"iiif_url": "https://www.artic.edu/iiif/2"},
       "data": [{"id": 7, "title": "Mar ao entardecer", "artist_display": "Artista\nFrança, 1800–1870", "date_display": "1860",
                 "image_id": "abc-123", "is_public_domain": True},
                {"id": 8, "title": "Protegida", "image_id": "x", "is_public_domain": False}]}
COMMONS = {"query": {"pages": {
    "1": {"pageid": 1, "index": 1, "title": "File:Ceu.jpg", "imageinfo": [{
        "url": "https://upload.wikimedia.org/ceu.jpg", "thumburl": "https://upload.wikimedia.org/thumb/ceu.jpg",
        "descriptionurl": "https://commons.wikimedia.org/wiki/File:Ceu.jpg", "width": 4000, "height": 3000, "mime": "image/jpeg",
        "extmetadata": {"License": {"value": "cc0"}, "LicenseShortName": {"value": "CC0"},
                        "Artist": {"value": "<a href='x'>Fotógrafa</a>"}, "ObjectName": {"value": "Céu"}}}]},
    "2": {"pageid": 2, "index": 2, "title": "File:BySa.jpg", "imageinfo": [{
        "url": "https://upload.wikimedia.org/bysa.jpg", "width": 4000, "height": 3000, "mime": "image/jpeg",
        "extmetadata": {"License": {"value": "cc-by-sa-4.0"}, "LicenseShortName": {"value": "CC BY-SA 4.0"}}}]},
    "3": {"pageid": 3, "index": 3, "title": "File:Antiga.jpg", "imageinfo": [{
        "url": "https://upload.wikimedia.org/antiga.jpg", "width": 3000, "height": 2000, "mime": "image/jpeg",
        "extmetadata": {"License": {"value": "pd"}, "LicenseShortName": {"value": "Public domain"}}}]},
    "4": {"pageid": 4, "index": 4, "title": "File:NaoComercial.jpg", "imageinfo": [{
        "url": "https://upload.wikimedia.org/nc.jpg", "width": 3000, "height": 2000, "mime": "image/jpeg",
        "extmetadata": {"LicenseShortName": {"value": "CC BY-NC 4.0"}}}]},
    "5": {"pageid": 5, "index": 5, "title": "File:Pequena.jpg", "imageinfo": [{
        "url": "https://upload.wikimedia.org/p.jpg", "width": 600, "height": 400, "mime": "image/jpeg",
        "extmetadata": {"License": {"value": "cc0"}}}]},
}}}
PIXABAY = {"hits": [{"id": 99, "tags": "céu, nuvens", "user": "autora", "pageURL": "https://pixabay.com/photos/ceu-99/",
                     "largeImageURL": "https://pixabay.com/get/ceu.jpg"}]}


def fake_get(url, **params):
    if "metmuseum" in url and url.endswith("/search"):
        return MET_SEARCH
    if "metmuseum" in url:
        return MET_OBJECTS[int(url.rsplit("/", 1)[1])]
    if "artic.edu" in url:
        assert params["query[term][is_public_domain]"] == "true"
        return AIC
    if "wikimedia" in url:
        return COMMONS
    if "pixabay" in url:
        assert params["key"] == "chave"
        return PIXABAY
    raise AssertionError(url)


class CardArtSourcesTest(TestCase):
    """Só entram licenças que deixam usar num site que vende, sem pagar e sem obrigação de crédito ou de compartilhar igual."""

    def setUp(self):
        self.enterContext(patch("card_art._get", side_effect=fake_get))

    def test_met_keeps_only_public_domain_with_image(self):
        found = card_art.search_met("landscape", 5)
        self.assertEqual([f["source_id"] for f in found], ["11"])
        self.assertEqual(found[0]["license"], "Domínio público (CC0)")
        self.assertEqual(found[0]["author"], "Pintor Antigo")

    def test_aic_builds_the_iiif_address(self):
        found = card_art.search_aic("sea", 5)
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0]["image_url"], "https://www.artic.edu/iiif/2/abc-123/full/1686,/0/default.jpg")
        self.assertEqual(found[0]["author"], "Artista")

    def test_commons_drops_attribution_share_alike_noncommercial_and_small(self):
        found = card_art.search_commons("sky", 5)
        self.assertEqual([(f["source_id"], f["license"]) for f in found], [("1", "CC0"), ("3", "Domínio público")])
        self.assertEqual(found[0]["author"], "Fotógrafa")            # sem o HTML do Commons
        self.assertEqual(found[0]["image_url"], "https://upload.wikimedia.org/thumb/ceu.jpg")

    def test_pixabay_needs_the_key(self):
        with patch.dict(os.environ, {"PIXABAY_API_KEY": ""}):
            self.assertEqual(card_art.search_pixabay("céu", 5), [])
        with patch.dict(os.environ, {"PIXABAY_API_KEY": "chave"}):
            found = card_art.search_pixabay("céu", 5)
        self.assertEqual((found[0]["source_id"], found[0]["license"]), ("99", "Licença Pixabay"))


class CardArtAdminTest(TestCase):
    def setUp(self):
        card_art._approved.update(at=0.0, rows=None)
        self.folder = Path(self.enterContext(TemporaryDirectory()))
        self.app = create_app(dict(TESTING=True, SECRET_KEY="somente-no-teste", DATABASE=self.folder / "arte.db",
                                   APP_DATA_DIR=str(self.folder), PUBLIC_BASE_URL="https://bibliadebolso.com"))
        self.client = self.app.test_client()
        self.enterContext(patch("card_art._get", side_effect=fake_get))
        self.downloads = []
        self.enterContext(patch("card_art._download", side_effect=lambda url: self.downloads.append(url) or picture()))
        self.stored = {}
        self.enterContext(patch("object_store.put", side_effect=lambda name, data, content_type="image/jpeg": self.stored.update({name: data}) or True))
        self.enterContext(patch("object_store.get",                        # só o acervo; cartões prontos: nenhum
                                side_effect=lambda name, prefix="cartoes/fundos/": self.stored.get(name) if prefix == "cartoes/fundos/" else None))
        self.enterContext(patch("object_store.put_later"))
        self.enterContext(patch("object_store.enabled", return_value=True))
        with self.app.app_context():
            from core import get_db
            db = get_db()
            with db:
                db.execute("INSERT INTO users(google_sub,email,name,phone_e164) VALUES('dono','dono@example.test','Dono','+5511987654321')")
        self.enterContext(patch("accounts._is_owner", side_effect=lambda user: bool(user) and user["google_sub"] == "dono"))
        with self.client.session_transaction() as saved:
            saved["user_id"] = 1
            saved["_csrf"] = "protecao"

    def post(self, path, **data):
        return self.client.post(path, data={"csrf_token": "protecao", **data})

    def rows(self):
        with self.app.app_context():
            from core import get_db
            return [dict(r) for r in get_db().execute("SELECT * FROM card_art ORDER BY id")]

    def test_search_imports_pending_art_with_its_record_and_stores_it(self):
        self.assertEqual(self.post("/ademir/cartoes/fundos/buscar", fonte="commons", termo="céu").status_code, 302)
        rows = self.rows()
        self.assertEqual([(r["source"], r["source_id"], r["status"], r["license"]) for r in rows],
                         [("commons", "1", "pendente", "CC0"), ("commons", "3", "pendente", "Domínio público")])
        self.assertEqual(rows[0]["page_url"], "https://commons.wikimedia.org/wiki/File:Ceu.jpg")
        self.assertEqual(sorted(self.stored), ["1.jpg", "2.jpg"])
        self.assertEqual(Image.open(BytesIO(self.stored["1.jpg"])).size, (1600, 1200))
        # a mesma busca de novo não repete
        self.post("/ademir/cartoes/fundos/buscar", fonte="commons", termo="céu")
        self.assertEqual(len(self.rows()), 2)
        page = self.client.get("/ademir/cartoes/fundos").get_data(as_text=True)
        self.assertIn("Céu · Fotógrafa · Wikimedia Commons · CC0", page)

    def test_failed_durable_upload_keeps_nothing(self):
        with patch("object_store.put", return_value=False):
            self.post("/ademir/cartoes/fundos/buscar", fonte="commons", termo="céu")
        self.assertEqual(self.rows(), [])                       # nada aprovável que sumiria no próximo deploy
        self.post("/ademir/cartoes/fundos/buscar", fonte="commons", termo="céu")
        self.assertEqual(len(self.rows()), 2)                   # a mesma busca funciona depois

    def test_every_art_is_reachable_through_pages(self):
        import time
        with self.app.app_context():
            from core import get_db
            db = get_db()
            with db:
                db.executemany("""INSERT INTO card_art(source,source_id,title,license,license_url,page_url,width,height,status,created)
                                  VALUES('met',?,?,'CC0','x','x',1600,1200,'aprovada',?)""",
                               [(str(i), f"Arte {i}", int(time.time())) for i in range(130)])
        first = self.client.get("/ademir/cartoes/fundos?estado=aprovada").get_data(as_text=True)
        last = self.client.get("/ademir/cartoes/fundos?estado=aprovada&pagina=3").get_data(as_text=True)
        self.assertIn("Página 1 de 3", first)
        self.assertIn("Arte 129", first)
        self.assertIn("Arte 0 ", last.replace("Arte 0 ·", "Arte 0 "))
        self.assertIn("Página 3 de 3", last)

    def test_large_art_is_reduced_and_small_art_is_skipped(self):
        data, width, height = card_art.prepare(picture((4800, 3200)))
        self.assertEqual((width, height), (2400, 1600))
        with self.assertRaises(ValueError):
            card_art.prepare(picture((900, 700)))

    def test_only_approved_art_is_public(self):
        self.post("/ademir/cartoes/fundos/buscar", fonte="aic", termo="landscape")
        art_id = self.rows()[0]["id"]
        anon = self.app.test_client()
        self.assertEqual(anon.get(f"/cartao/arte/{art_id}.jpg").status_code, 404)
        self.assertEqual(anon.get(f"/ademir/cartoes/fundos/{art_id}.jpg").status_code, 302)       # pede entrada
        self.assertEqual(self.client.get(f"/ademir/cartoes/fundos/{art_id}.jpg").status_code, 200)
        self.post(f"/ademir/cartoes/fundos/{art_id}/aprovar", estado="pendente")
        self.assertEqual(self.rows()[0]["status"], "aprovada")
        self.assertEqual(anon.get(f"/cartao/arte/{art_id}.jpg").status_code, 200)
        self.post(f"/ademir/cartoes/fundos/{art_id}/recusar")
        self.assertEqual(anon.get(f"/cartao/arte/{art_id}.jpg").status_code, 404)

    def test_art_comes_back_from_storage_after_a_deploy(self):
        self.post("/ademir/cartoes/fundos/buscar", fonte="aic", termo="sea")
        art_id = self.rows()[0]["id"]
        with self.app.app_context():
            card_art._local(art_id).unlink()                 # o disco da Render some a cada deploy
            self.assertEqual(card_art.image_bytes(art_id), self.stored[f"{art_id}.jpg"])
            self.assertTrue(card_art._local(art_id).exists())

    def test_panel_offers_only_the_chosen_sources(self):
        page = self.client.get("/ademir/cartoes/fundos").get_data(as_text=True)
        self.assertIn('value="aic"', page)
        self.assertIn('value="commons"', page)
        self.assertNotIn('value="met"', page)
        self.assertNotIn('value="pixabay"', page)
        with patch.dict(os.environ, {"PIXABAY_API_KEY": "chave"}):
            self.post("/ademir/cartoes/fundos/buscar", fonte="pixabay", termo="céu")
        self.post("/ademir/cartoes/fundos/buscar", fonte="met", termo="sky")
        self.assertEqual(self.rows(), [])

    def test_pixabay_without_key_is_refused_and_others_need_login(self):
        with patch.dict(os.environ, {"PIXABAY_API_KEY": ""}):
            self.post("/ademir/cartoes/fundos/buscar", fonte="pixabay", termo="céu")
        self.assertEqual(self.rows(), [])
        anon = self.app.test_client()
        self.assertEqual(anon.get("/ademir/cartoes/fundos").status_code, 302)

    def test_failed_search_says_the_status_and_one_bad_object_is_skipped(self):
        import requests

        class Refused:
            status_code = 403
        error = requests.HTTPError("403", response=Refused())
        with patch("card_art._get", side_effect=error), self.app.app_context():
            made, skipped, message = card_art.import_candidates("met", "sky", fetch=card_art.search_met)
        self.assertIn("HTTP 403", message)
        self.assertIn("tente outra fonte", message)

        def flaky(url, **params):
            if url.endswith("/11"):
                raise requests.HTTPError("500", response=Refused())
            return fake_get(url, **params)
        with patch("card_art._get", side_effect=flaky), self.app.app_context():
            self.assertEqual(card_art.search_met("landscape", 5), [])          # 12 e 13 não servem; 11 falhou

    def test_failed_search_reports_and_keeps_going(self):
        import requests
        with patch("card_art._get", side_effect=requests.ConnectionError("fora")):
            response = self.post("/ademir/cartoes/fundos/buscar", fonte="met", termo="sky")
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.rows(), [])

    def test_rotation_gives_each_verse_its_own_first_art(self):
        self.post("/ademir/cartoes/fundos/buscar", fonte="commons", termo="céu")
        self.post("/ademir/cartoes/fundos/buscar", fonte="aic", termo="sea")
        with self.app.app_context():
            card_art.import_candidates("met", "landscape", fetch=card_art.search_met)
        for row in self.rows():
            self.post(f"/ademir/cartoes/fundos/{row['id']}/aprovar")
        with self.app.app_context():
            firsts = {card_art.rotation(verse_id)[0]["id"] for verse_id in range(18022001, 18022041)}
            self.assertEqual(len(card_art.rotation(18022001)), 4)
            self.assertEqual(card_art.rotation(18022001), card_art.rotation(18022001))     # estável
        self.assertGreater(len(firsts), 1)


class CardArtBackgroundTest(CardArtAdminTest):
    """As artes aprovadas viram fundo do cartão, com a letra legível e o crédito na página."""

    VERSE = 18022001          # Salmos 23:1

    def approve_one(self, color=(200, 190, 170)):
        with patch("card_art._download", side_effect=lambda url: picture((2000, 1500), color)):
            self.post("/ademir/cartoes/fundos/buscar", fonte="aic", termo="sea")
        art_id = self.rows()[-1]["id"]
        self.post(f"/ademir/cartoes/fundos/{art_id}/aprovar")
        return art_id

    def test_approved_art_renders_as_a_legible_jpeg_card(self):
        import card_backgrounds
        import verse_card
        art_id = self.approve_one()
        response = self.client.get(f"/cartao/{self.VERSE}.jpg?estilo=arte-{art_id}&formato=status&parte=1&v={verse_card.VERSAO}")
        self.assertEqual(response.status_code, 200)
        image = Image.open(BytesIO(response.data))
        self.assertEqual((image.format, image.size), ("JPEG", verse_card.FORMATOS["status"]["size"]))
        with self.app.test_request_context():
            self.assertEqual(card_backgrounds.kind(f"arte-{art_id}")[0], "arte")
            self.assertEqual(verse_card.image_ext(f"arte-{art_id}"), "jpg")
            self.assertTrue(verse_card.legible_colors(f"arte-{art_id}", "status"))

    def test_editor_lists_the_art_with_its_credit(self):
        art_id = self.approve_one()
        page = self.client.get(f"/cartao/{self.VERSE}").get_data(as_text=True)
        self.assertIn(f'data-card-style="arte-{art_id}"', page)
        self.assertIn(f'src="/cartao/arte/{art_id}.jpg"', page)
        self.assertIn("Mar ao entardecer · Artista, 1860 · Art Institute of Chicago · Domínio público (CC0)", page)
        chosen = self.client.get(f"/cartao/{self.VERSE}?estilo=arte-{art_id}").get_data(as_text=True)
        self.assertRegex(chosen, r'data-card-credit\s*>Arte: <span data-card-credit-text>Mar ao entardecer')
        credits = self.client.get("/cartoes/creditos").get_data(as_text=True)
        self.assertIn("Mar ao entardecer", credits)
        self.assertIn("https://www.artic.edu/artworks/7", credits)

    def test_pending_or_removed_art_is_never_a_background(self):
        import verse_card
        self.post("/ademir/cartoes/fundos/buscar", fonte="aic", termo="sea")
        art_id = self.rows()[0]["id"]
        with self.app.test_request_context():
            self.assertEqual(verse_card.style_or_default(f"arte-{art_id}"), verse_card.PADRAO)
        self.assertEqual(self.client.get(f"/cartao/{self.VERSE}.jpg?estilo=arte-{art_id}").status_code, 404)
        self.assertNotIn(f"arte-{art_id}", self.client.get(f"/cartao/{self.VERSE}").get_data(as_text=True))
        self.post(f"/ademir/cartoes/fundos/{art_id}/aprovar")
        self.post(f"/ademir/cartoes/fundos/{art_id}/recusar")
        with self.app.test_request_context():
            self.assertEqual(verse_card.style_or_default(f"arte-{art_id}"), verse_card.PADRAO)

    def test_short_address_keeps_the_art(self):
        import verse_card
        art_id = self.approve_one(color=(20, 30, 60))
        with self.app.test_request_context():
            code = verse_card.recipe_code(self.VERSE, f"arte-{art_id}", "retrato")
        response = self.client.get(f"/c/{code}.jpg?parte=1&v={verse_card.VERSAO}")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.client.get(f"/c/{code}.png?parte=1").status_code, 404)


class CardArtFilesTest(TestCase):
    def test_files_are_written_whole_through_a_temporary_name(self):
        folder = Path(self.enterContext(TemporaryDirectory()))
        app = create_app(dict(TESTING=True, SECRET_KEY="x", DATABASE=folder / "f.db", APP_DATA_DIR=str(folder)))
        seen = []
        real = Path.write_bytes

        def spy(path, data):
            seen.append(path.name)
            return real(path, data)
        with app.app_context(), patch.object(Path, "write_bytes", spy):
            card_art._mini(7, picture(), 240)
        self.assertTrue(seen and all(name.endswith(".part") for name in seen))
        self.assertTrue((folder / "fundos" / "7-mini240.jpg").exists())
