"""Stories: publicar foto, frase e versículo; quem vê; faixa do feed; visto, Amém, resposta por mensagem;
vencer em 24 horas; apagar; denunciar; idade mínima."""
import io
import time
import unittest

import test_friends
from core import get_db


def png():
    from PIL import Image
    out = io.BytesIO()
    Image.new("RGB", (60, 100), (40, 90, 60)).save(out, "PNG")
    out.seek(0)
    return out


class StoriesTest(unittest.TestCase):
    setUp, client, post, befriend, page = (test_friends.FriendsTest.setUp, test_friends.FriendsTest.client,
                                           test_friends.FriendsTest.post, test_friends.FriendsTest.befriend, test_friends.FriendsTest.page)

    def db(self, sql, args=()):
        with self.app.app_context():
            db = get_db()
            with db:
                return db.execute(sql, args).fetchall()

    def story(self, who, **data):
        data.setdefault("kind", "texto")
        data.setdefault("audience", "amigos")
        return self.post(who, "/comunidade/stories/novo", **data)

    def test_text_story_reaches_friends_only(self):
        self.befriend("ana", "beto")
        r = self.story("beto", body="Deus é fiel todos os dias.", bg="vinho")
        self.assertEqual(r.status_code, 303)
        self.assertIn("/comunidade/stories/beto", r.headers["Location"])
        # faixa do feed: amiga vê o anel novo; quem não é amigo não vê
        feed = self.page("ana", "/comunidade")
        self.assertIn('aria-label="Story de Beto Silva, novo"', feed)
        self.assertNotIn("Story de Beto", self.page("clara", "/comunidade"))
        # visualizador
        view = self.page("ana", "/comunidade/stories/beto")
        self.assertIn("Deus é fiel todos os dias.", view)
        self.assertIn("st-bg-vinho", view)
        self.assertEqual(self.c["clara"].get("/comunidade/stories/beto").status_code, 303)    # nada visível: volta ao feed
        # abrir marca como visto; o anel fica cinza e o autor vê quem viu
        self.assertIn('aria-label="Story de Beto Silva"', self.page("ana", "/comunidade"))
        own = self.page("beto", "/comunidade/stories/beto")
        self.assertIn("Visto por 1", own)
        self.assertIn("Ana Silva", own)
        # visitante sem conta vai para o login
        self.assertEqual(self.guest.get("/comunidade/stories/beto").status_code, 302)

    def test_public_story_on_profile_and_audiences(self):
        self.story("davi", body="Para todos", audience="publico")
        self.assertIn("st-ring", self.page("clara", "/comunidade/u/davi"))
        self.assertIn("Para todos", self.page("clara", "/comunidade/stories/davi"))
        self.assertNotIn("Story de Davi", self.page("clara", "/comunidade"))     # público não entra na faixa de quem não segue
        # amigos de amigos
        self.befriend("ana", "beto")
        self.befriend("beto", "clara")
        self.story("ana", body="Só para amigos de amigos", audience="fof")
        self.assertIn("Só para amigos de amigos", self.page("clara", "/comunidade/stories/ana"))
        self.assertEqual(self.c["davi"].get("/comunidade/stories/ana").status_code, 303)
        # bloqueio esconde
        self.post("ana", "/comunidade/u/clara/bloquear")
        self.assertEqual(self.c["clara"].get("/comunidade/stories/ana").status_code, 303)

    def test_photo_and_verse_story(self):
        self.befriend("ana", "beto")
        r = self.c["beto"].post("/comunidade/stories/novo", data={"csrf_token": "tok", "kind": "foto", "audience": "amigos",
                                                                  "caption": "Culto de domingo", "foto": (png(), "culto.png")},
                                content_type="multipart/form-data")
        self.assertEqual(r.status_code, 303)
        row = self.db("SELECT media_id, body FROM stories")[0]
        self.assertTrue(row["media_id"])
        view = self.page("ana", "/comunidade/stories/beto")
        sid = self.db("SELECT id FROM stories")[0]["id"]
        self.assertIn(f"/comunidade/stories/{sid}/foto", view)
        self.assertNotIn(row["media_id"], view)                     # o id da mídia não vaza
        ok = self.c["ana"].get(f"/comunidade/stories/{sid}/foto")
        self.assertEqual(ok.status_code, 200)
        self.assertNotIn("public", ok.headers["Cache-Control"])
        self.assertEqual(self.c["clara"].get(f"/comunidade/stories/{sid}/foto").status_code, 404)   # não é amiga
        self.assertEqual(self.guest.get(f"/comunidade/stories/{sid}/foto").status_code, 302)        # sem conta
        self.assertEqual(self.c["dono"].get(f"/comunidade/stories/{sid}/foto").status_code, 200)    # moderação
        self.db("UPDATE stories SET expires=?", (int(time.time()) - 1,))
        self.assertEqual(self.c["ana"].get(f"/comunidade/stories/{sid}/foto").status_code, 404)     # venceu
        self.db("UPDATE stories SET expires=?", (int(time.time()) + 3600,))
        self.assertIn("Culto de domingo", view)
        # foto sem arquivo
        self.assertIn("Tire ou escolha uma foto.", self.story("beto", kind="foto").get_data(as_text=True))
        # versículo: sem escolher, vai o do dia
        self.story("beto", kind="versiculo")
        self.assertEqual(len(self.db("SELECT 1 FROM stories WHERE kind='versiculo' AND verse_id IS NOT NULL")), 1)
        self.assertIn("st-verse", self.page("ana", "/comunidade/stories/beto"))
        # o formulário abre com o versículo pedido
        page = self.page("beto", "/comunidade/stories/novo?versiculo=1")
        self.assertIn('name="verse" value="1"', page)

    def test_expire_after_24h_and_purge(self):
        self.befriend("ana", "beto")
        self.c["beto"].post("/comunidade/stories/novo", data={"csrf_token": "tok", "kind": "foto", "audience": "amigos", "foto": (png(), "a.png")},
                            content_type="multipart/form-data")
        media_id = self.db("SELECT media_id FROM stories")[0]["media_id"]
        self.db("UPDATE stories SET expires=?", (int(time.time()) - 1,))
        self.assertNotIn("Story de Beto", self.page("ana", "/comunidade"))
        self.assertEqual(self.c["ana"].get("/comunidade/stories/beto").status_code, 303)
        self.story("ana", body="novo")             # publicar limpa os vencidos, com a foto
        self.assertEqual(len(self.db("SELECT 1 FROM stories")), 1)
        self.assertEqual(len(self.db("SELECT 1 FROM media WHERE id=?", (media_id,))), 0)

    def test_amen_reply_delete_and_report(self):
        self.befriend("ana", "beto")
        self.story("beto", body="Orem por mim hoje")
        sid = self.db("SELECT id FROM stories")[0]["id"]
        on = self.c["ana"].post(f"/comunidade/stories/{sid}/amem", data={"csrf_token": "tok"}, headers={"X-Requested-With": "fetch"}).get_json()
        self.assertTrue(on["on"])
        self.assertIn("disse Amém ao seu story", self.page("beto", "/comunidade/avisos"))
        self.assertIn("1 Amém", self.page("beto", "/comunidade/stories/beto"))
        off = self.c["ana"].post(f"/comunidade/stories/{sid}/amem", data={"csrf_token": "tok"}, headers={"X-Requested-With": "fetch"}).get_json()
        self.assertFalse(off["on"])
        self.c["ana"].post(f"/comunidade/stories/{sid}/amem", data={"csrf_token": "tok"}, headers={"X-Requested-With": "fetch"})
        self.assertEqual(len(self.db("SELECT 1 FROM notifications WHERE kind='story_amem'")), 1)     # avisa uma vez
        # resposta vira mensagem direta
        r = self.c["ana"].post(f"/comunidade/stories/{sid}/responder", data={"csrf_token": "tok", "body": "Orando!"}, headers={"X-Requested-With": "fetch"})
        self.assertEqual(r.status_code, 200)
        msg = self.db("SELECT body, sender_id FROM dm_messages")[0]
        self.assertIn("Orando!", msg["body"])
        self.assertIn("Orem por mim hoje", msg["body"])
        # quem não é amigo nem vê, nem responde
        self.assertEqual(self.post("clara", f"/comunidade/stories/{sid}/responder", body="oi").status_code, 404)
        self.assertEqual(self.post("clara", f"/comunidade/stories/{sid}/amem").status_code, 404)
        # denúncia de 3 pessoas tira do ar
        self.befriend("clara", "beto")
        self.befriend("davi", "beto")
        for who in ("ana", "clara", "davi"):
            self.post(who, f"/comunidade/story/{sid}/denunciar", reason="ofensivo")
        self.assertEqual(self.db("SELECT hidden FROM stories WHERE id=?", (sid,))[0]["hidden"], 1)
        # apagar: só o autor (ou o dono do site)
        self.story("beto", body="Outro")
        sid2 = self.db("SELECT max(id) AS id FROM stories")[0]["id"]
        self.assertEqual(self.post("ana", f"/comunidade/stories/{sid2}/apagar").status_code, 404)
        self.post("beto", f"/comunidade/stories/{sid2}/apagar")
        self.assertEqual(len(self.db("SELECT 1 FROM stories WHERE id=?", (sid2,))), 0)

    def test_next_person_after_viewing(self):
        for who in ("beto", "clara"):
            self.befriend("ana", who)
            self.story(who, body=f"story de {who}")
        first = self.page("ana", "/comunidade")
        a, b = ("beto", "clara") if first.index("Story de Beto") < first.index("Story de Clara") else ("clara", "beto")
        self.assertIn(f'data-next="/comunidade/stories/{b}"', self.page("ana", f"/comunidade/stories/{a}"))

    def test_admin_sees_and_removes_reported_story(self):
        self.befriend("ana", "beto")
        self.story("beto", body="Texto denunciado")
        sid = self.db("SELECT id FROM stories")[0]["id"]
        self.post("ana", f"/comunidade/story/{sid}/denunciar", reason="ofensivo")
        panel = self.page("dono", "/ademir/comunidade")
        self.assertIn("Story", panel)
        self.assertIn("Texto denunciado", panel)
        self.post("dono", "/ademir/comunidade", action="retirar", kind="story", target=str(sid))
        self.assertEqual(self.db("SELECT hidden FROM stories WHERE id=?", (sid,))[0]["hidden"], 1)

    def test_limits_and_age(self):
        self.assertIn("Escreva a frase do story.", self.story("ana", body="").get_data(as_text=True))
        now = int(time.time())
        for _ in range(20):
            self.db("INSERT INTO stories(user_id,kind,body,created,expires) VALUES(2,'texto','x',?,?)", (now, now + 86400))
        self.assertIn("20 stories hoje", self.story("ana", body="mais um").get_data(as_text=True))
        # menor de 12 anos não entra
        self.db("UPDATE social_prefs SET birthdate='2020-01-01' WHERE user_id=3")
        self.assertEqual(self.c["beto"].get("/comunidade/stories/novo").status_code, 403)

    def test_verse_page_offers_story(self):
        self.assertIn('id="story-link"', self.page("ana", "/"))
        self.assertNotIn('id="story-link"', self.page(None, "/"))


    def test_editor_layout_and_verse_over_photo(self):
        """O editor manda a posição do texto e do versículo; o servidor só guarda números dentro do cartão e estilos conhecidos."""
        import json
        self.befriend("ana", "beto")
        layout = json.dumps({"t": {"x": .3, "y": 7, "s": 99, "k": "<script>"}, "v": {"x": .5, "y": .25, "s": 1}, "fit": 1, "lixo": "x"})
        r = self.c["beto"].post("/comunidade/stories/novo", headers={"X-Requested-With": "fetch"}, content_type="multipart/form-data",
                                data={"csrf_token": "tok", "kind": "versiculo", "audience": "amigos", "caption": "Para hoje",
                                      "layout": layout, "foto": (png(), "story.jpg")})
        self.assertEqual(r.status_code, 200)
        row = self.db("SELECT id, media_id, layout, verse_id FROM stories")[0]
        self.assertEqual(r.get_json(), {"ok": True, "url": f"/comunidade/stories/beto?s={row['id']}"})
        self.assertTrue(row["media_id"] and row["verse_id"])            # versículo sobre a foto
        saved = json.loads(row["layout"])
        self.assertEqual(saved, {"t": {"x": .3, "y": .95, "s": 3.5, "k": "limpo"}, "v": {"x": .5, "y": .25, "s": 1.0}, "fit": 1})
        view = self.page("ana", "/comunidade/stories/beto")
        self.assertIn('class="st-otext st-ot-limpo" style="--x:0.3;--y:0.95;--s:3.5">Para hoje</p>', view)
        self.assertIn('style="--x:0.5;--y:0.25;--s:1.0"', view)
        self.assertIn("has-photo st-fit", view)
        self.assertNotIn("st-caption", view.split('class="st-card')[1].split("st-tap")[0])
        # erro pelo editor volta em JSON; layout inválido é ignorado
        bad = self.c["beto"].post("/comunidade/stories/novo", headers={"X-Requested-With": "fetch"}, data={"csrf_token": "tok", "kind": "texto"})
        self.assertEqual((bad.status_code, bad.get_json()["message"]), (400, "Escreva a frase do story."))
        self.story("beto", body="Sem editor", layout="{nao e json")
        self.assertEqual(self.db("SELECT layout FROM stories WHERE body='Sem editor'")[0]["layout"], "")

    def test_playback_does_not_return_to_people_already_seen(self):
        self.befriend("ana", "beto")
        self.befriend("ana", "clara")
        self.story("beto", body="Do Beto")
        self.story("clara", body="Da Clara")
        first = self.page("ana", "/comunidade/stories/clara")            # a mais nova vem primeiro na faixa
        self.assertIn('data-next="/comunidade/stories/beto"', first)
        self.assertIn('data-next=""', self.page("ana", "/comunidade/stories/beto"))   # Clara já foi vista: acaba aqui
        long = "x" * 200                                                 # texto sobre a foto usa o mesmo limite da frase
        self.c["beto"].post("/comunidade/stories/novo", content_type="multipart/form-data",
                            data={"csrf_token": "tok", "kind": "foto", "caption": long, "foto": (png(), "s.png")})
        self.assertEqual(self.db("SELECT body FROM stories WHERE kind='foto'")[0]["body"], long)

    def test_verse_search_for_editor(self):
        found = self.c["ana"].get("/comunidade/stories/versiculos?q=João 3:16").get_json()
        self.assertEqual(found["verses"][0]["reference"], "João 3:16")
        self.assertEqual(set(found["verses"][0]), {"id", "reference", "text"})
        self.assertEqual(len(self.c["ana"].get("/comunidade/stories/versiculos").get_json()["verses"]), 1)     # sem busca: o do dia
        self.assertEqual(self.guest.get("/comunidade/stories/versiculos?q=amor").status_code, 302)

    def test_editor_page_allows_camera_only_there(self):
        page = self.c["ana"].get("/comunidade/stories/novo")
        self.assertIn("camera=(self)", page.headers["Permissions-Policy"])
        self.assertIn("camera=()", self.c["ana"].get("/comunidade").headers["Permissions-Policy"])
        html = page.get_data(as_text=True)
        self.assertIn('capture="environment"', html)                     # sem câmera na página, o aparelho abre a dele
        self.assertNotIn(" onclick=", html)
        # "Outra cor" abre cada fileira, para nunca ficar fora da tela num celular estreito
        sheet = html.split("data-st-bgsheet", 1)[1]
        self.assertLess(sheet.index("data-st-bgpick"), sheet.index("data-st-bg="))
        colors = html.split("data-st-colors", 1)[1]
        self.assertLess(colors.index("data-st-colorpick"), colors.index("data-st-color="))

    # ───────── editor novo: estilo, giro, fundo sólido, menções, vídeo e moderação

    def test_style_rotation_and_solid_background(self):
        """Pinça e giro chegam como s e r; cor, fonte, negrito, itálico e alinhamento passam limpos para o visualizador."""
        import json
        self.befriend("ana", "beto")
        layout = json.dumps({"t": {"x": .5, "y": .5, "s": 2.8, "r": 395, "k": "caixa", "c": "#FFAA00", "f": "manuscrita", "b": 1, "i": 1, "a": "l"},
                             "v": {"x": .5, "y": .3, "s": 1.9, "r": -12, "k": "escuro", "c": "red;background:url(x)", "f": "moderna", "a": "c"}, "cb": 1})
        self.c["beto"].post("/comunidade/stories/novo", data={"csrf_token": "tok", "kind": "versiculo", "audience": "amigos", "caption": "Força",
                                                              "bg": "#1F2F4F", "layout": layout})
        row = self.db("SELECT bg, layout FROM stories")[0]
        self.assertEqual(row["bg"], "#1f2f4f")
        saved = json.loads(row["layout"])
        self.assertEqual(saved["t"], {"x": .5, "y": .5, "s": 2.8, "r": 35.0, "c": "#ffaa00", "f": "manuscrita", "b": 1, "i": 1, "a": "l", "k": "caixa"})
        self.assertEqual(saved["v"], {"x": .5, "y": .3, "s": 1.9, "r": -12.0, "f": "moderna", "k": "escuro"})   # cor inválida some
        view = self.page("ana", "/comunidade/stories/beto")
        self.assertIn("st-bg-solid", view)
        self.assertIn("--bg:#1f2f4f;--ink:#f8f1de", view)                  # fundo escuro: letra clara
        self.assertIn('st-otext st-ot-caixa st-f-manuscrita st-b st-i st-a-l has-color" style="--x:0.5;--y:0.5;--s:2.8;--r:35.0deg;--c:#ffaa00"', view)
        self.assertIn("st-vk-escuro st-f-moderna", view)
        self.assertNotIn("url(x)", view)
        # fundo que não é tema nem cor vira o padrão
        self.story("beto", body="Outro", bg="javascript:alert(1)")
        self.assertEqual(self.db("SELECT bg FROM stories WHERE body='Outro'")[0]["bg"], "oliva")

    def test_mentions_notify_only_who_can_see(self):
        self.befriend("ana", "beto")
        self.story("beto", body="Obrigado @ana e @clara pelo culto")       # clara não é amiga: não vê, não é avisada
        sid = self.db("SELECT id FROM stories")[0]["id"]
        self.assertEqual([r["user_id"] for r in self.db("SELECT user_id FROM story_mentions WHERE story_id=?", (sid,))], [2])
        self.assertIn("mencionou você num story", self.page("ana", "/comunidade/avisos"))
        self.assertEqual(len(self.db("SELECT 1 FROM notifications WHERE kind='story_mencao' AND user_id=4")), 0)
        view = self.page("ana", "/comunidade/stories/beto")
        self.assertIn('<a class="st-mention" href="/comunidade/u/ana">@ana</a>', view)
        self.assertNotIn('href="/comunidade/u/clara">@clara', view)       # quem não foi marcado de verdade fica texto
        self.assertIn("@clara pelo culto", view)

    def test_video_story_is_chunked_and_served_with_range(self):
        import stories
        self.befriend("ana", "beto")

        def mp4(seconds, size):
            head = b"\x00\x00\x00\x18ftypisom\x00\x00\x02\x00isomiso2"
            mvhd = b"\x00\x00\x00\x6cmvhd\x00\x00\x00\x00" + b"\x00" * 8 + (1000).to_bytes(4, "big") + (seconds * 1000).to_bytes(4, "big")
            body = head + mvhd
            return io.BytesIO(body + bytes(range(256)) * ((size - len(body)) // 256 + 1))
        r = self.c["beto"].post("/comunidade/stories/novo", headers={"X-Requested-With": "fetch"}, content_type="multipart/form-data",
                                data={"csrf_token": "tok", "kind": "foto", "audience": "amigos", "caption": "Louvor",
                                      "video": (mp4(12, 2_500_000), "louvor.mp4"), "poster": (png(), "capa.jpg"),
                                      "layout": '{"vf":"contain"}'})
        self.assertEqual(r.status_code, 200, r.get_data(as_text=True))
        row = self.db("SELECT id, video_id, media_id, layout FROM stories")[0]
        sid = row["id"]
        self.assertTrue(row["video_id"] and row["media_id"])                 # vídeo e capa
        video = self.db("SELECT * FROM story_videos")[0]
        self.assertEqual((video["mime"], round(video["seconds"])), ("video/mp4", 12))
        self.assertEqual(len(self.db("SELECT 1 FROM story_video_chunks")), -(-video["size"] // stories.VIDEO_CHUNK))
        view = self.page("ana", "/comunidade/stories/beto")
        self.assertIn(f'src="/comunidade/stories/{sid}/video"', view)
        self.assertIn("st-vf-contain", view)
        self.assertIn(f'poster="/comunidade/stories/{sid}/foto"', view)
        self.assertIn('data-kind="video"', view)
        # Range: os bytes certos, atravessando a divisa entre dois pedaços
        whole = mp4(12, 2_500_000).getvalue()[:video["size"]]
        at = stories.VIDEO_CHUNK - 10
        part = self.c["ana"].get(f"/comunidade/stories/{sid}/video", headers={"Range": f"bytes={at}-{at + 99}"})
        self.assertEqual(part.status_code, 206)
        self.assertEqual(part.data, whole[at:at + 100])
        self.assertEqual(part.headers["Content-Range"], f"bytes {at}-{at + 99}/{video['size']}")
        self.assertEqual(self.c["ana"].get(f"/comunidade/stories/{sid}/video", headers={"Range": "bytes=0-"}).headers["Content-Range"],
                         f"bytes 0-{4 * stories.VIDEO_CHUNK - 1}/{video['size']}")
        self.assertEqual(self.c["ana"].get(f"/comunidade/stories/{sid}/video", headers={"Range": "bytes=99999999-"}).status_code, 416)
        self.assertEqual(self.c["ana"].get(f"/comunidade/stories/{sid}/video").data, whole)
        self.assertEqual(self.c["clara"].get(f"/comunidade/stories/{sid}/video").status_code, 404)   # não é amiga
        # longo demais e arquivo que não é vídeo
        long = self.c["beto"].post("/comunidade/stories/novo", headers={"X-Requested-With": "fetch"}, content_type="multipart/form-data",
                                   data={"csrf_token": "tok", "kind": "foto", "video": (mp4(95, 4000), "longo.mp4")})
        self.assertIn("95 segundos", long.get_json()["message"])
        fake = self.c["beto"].post("/comunidade/stories/novo", headers={"X-Requested-With": "fetch"}, content_type="multipart/form-data",
                                   data={"csrf_token": "tok", "kind": "foto", "video": (io.BytesIO(b"<html>" * 100), "x.mp4")})
        self.assertIn("MP4, MOV ou WebM", fake.get_json()["message"])
        self.assertEqual(len(self.db("SELECT 1 FROM story_videos")), 1)     # recusados não deixam nada para trás
        # apagar leva o vídeo junto
        self.post("beto", f"/comunidade/stories/{sid}/apagar")
        self.assertEqual(len(self.db("SELECT 1 FROM story_video_chunks")), 0)

    def test_report_hides_for_reporter_keeps_for_review_and_tells_author(self):
        self.befriend("ana", "beto")
        self.befriend("clara", "beto")
        self.story("beto", body="Story duvidoso")
        sid = self.db("SELECT id FROM stories")[0]["id"]
        self.assertEqual(self.post("beto", f"/comunidade/story/{sid}/denunciar", reason="spam").status_code, 400)   # o próprio, não
        r = self.c["ana"].post(f"/comunidade/story/{sid}/denunciar", data={"csrf_token": "tok", "reason": "nudez", "note": "foto imprópria"},
                               headers={"X-Requested-With": "fetch"})
        self.assertIn("Você não verá mais este story.", r.get_json()["message"])
        self.assertEqual(self.c["ana"].get("/comunidade/stories/beto").status_code, 303)        # some para quem denunciou
        self.assertIn("Story duvidoso", self.page("clara", "/comunidade/stories/beto"))       # os outros ainda veem
        # vencido, mas denunciado e sem decisão: fica guardado para a análise
        self.db("UPDATE stories SET expires=?", (int(time.time()) - 60,))
        self.story("davi", body="limpa os vencidos")
        self.assertEqual(len(self.db("SELECT 1 FROM stories WHERE id=?", (sid,))), 1)
        # prévia para a moderação: só o dono do site, com o motivo
        self.assertEqual(self.c["ana"].get(f"/comunidade/stories/{sid}/moderar").status_code, 404)
        review = self.page("dono", f"/comunidade/stories/{sid}/moderar")
        self.assertIn("Story duvidoso", review)
        self.assertIn("Nudez ou conteúdo sexual: foto imprópria", review)
        self.assertIn(f"/comunidade/stories/{sid}/moderar", self.page("dono", "/ademir/comunidade"))
        # retirar avisa quem publicou e quem denunciou; depois disso, ao vencer, sai de vez
        self.post("dono", "/ademir/comunidade", action="retirar", kind="story", target=str(sid))
        self.assertIn("retirou um story seu", self.page("beto", "/comunidade/avisos"))
        self.assertIn("retirou o conteúdo", self.page("ana", "/comunidade/avisos"))
        self.story("davi", body="limpa de novo")
        self.assertEqual(len(self.db("SELECT 1 FROM stories WHERE id=?", (sid,))), 0)

    def test_editor_page_has_style_tools_and_video(self):
        html = self.page("ana", "/comunidade/stories/novo")
        for needle in ('data-st-font="manuscrita"', 'data-st-color="#f0d391"', 'data-st-bg="#111111"', 'data-st-bg="pergaminho"',
                       'type="color"', 'data-st-bold', 'data-st-italic', 'data-st-align', 'accept="video/*" capture="environment"',
                       'data-suggest="/comunidade/sugerir.json"', 'name="video"'):
            self.assertIn(needle, html)
        self.assertNotIn(" onclick=", html)


if __name__ == "__main__":
    unittest.main()
