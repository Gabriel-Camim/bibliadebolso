"""Transmissões ao vivo: sala agendada, interesse e aviso, começo automático e manual, chat com limites, moderação e reprise."""
import time
import unittest

import lives
import test_friends
from core import get_db

YT = "https://www.youtube.com/live/dQw4w9WgXcQ"


class LivesTest(unittest.TestCase):
    client, post, page = test_friends.FriendsTest.client, test_friends.FriendsTest.post, test_friends.FriendsTest.page

    def setUp(self):
        test_friends.FriendsTest.setUp(self)
        lives._snap.clear(); lives._seen.clear()
        with self.app.app_context():
            db = get_db()
            with db:      # página da Ana (2); Beto (3) segue; Clara (4) é moderadora de chat por papel; Davi (5) não segue
                db.execute("INSERT INTO groups(id,slug,name,kind,privacy,owner_id,created) VALUES(1,'igreja','Igreja Viva','pagina','publica',2,1)")
                db.execute("INSERT INTO group_members(group_id,user_id,role,created) VALUES(1,2,'dono',1)")
                db.execute("INSERT INTO group_members(group_id,user_id,role,created) VALUES(1,3,'membro',1)")
                db.execute("INSERT INTO staff_roles(id,group_id,name,perms,created) VALUES(1,1,'Chat','chat',1)")
                db.execute("INSERT INTO staff_members(group_id,user_id,role_id,status,created) VALUES(1,4,1,'ativo',1)")

    def sql(self, query, args=(), write=False):
        with self.app.app_context():
            db = get_db()
            if write:
                with db:
                    db.execute(query, args)
                return None
            return db.execute(query, args).fetchall()

    def schedule(self, who="ana", link=YT, ahead=2 * 86400, **extra):
        from datetime import datetime
        d = datetime.fromtimestamp(time.time() + ahead, lives.BRT)
        r = self.post(who, "/comunidade/g/igreja/ao-vivo/nova", title="Culto de domingo", date=d.strftime("%Y-%m-%d"), time=d.strftime("%H:%M"),
                      link=link, description="Venha adorar", **extra)
        return r

    def live_id(self):
        return self.sql("SELECT id FROM lives ORDER BY id DESC LIMIT 1")[0]["id"]

    def go_live(self):
        self.schedule()
        lid = self.live_id()
        self.assertEqual(self.post("ana", f"/comunidade/ao-vivo/{lid}/controle", acao="comecar").status_code, 303)
        return lid

    def say(self, who, lid, body):
        return self.c[who].post(f"/comunidade/ao-vivo/{lid}/chat", data={"csrf_token": "tok", "body": body}, headers={"X-Requested-With": "fetch"})

    def rewind(self, lid, who_id):
        self.sql("UPDATE live_interest SET msg_at=0, amen_at=0 WHERE live_id=? AND user_id=?", (lid, who_id), write=True)

    # ── agendar
    def test_only_team_with_permission_schedules(self):
        self.assertEqual(self.schedule("beto").status_code, 403)
        self.assertEqual(self.schedule("clara").status_code, 403)          # papel só de chat não agenda
        self.assertEqual(self.guest.get("/comunidade/g/igreja/ao-vivo/nova").status_code, 302)
        r = self.schedule()
        self.assertEqual(r.status_code, 303)
        row = self.sql("SELECT * FROM lives")[0]
        self.assertEqual((row["status"], row["video_ref"], row["title"]), ("agendada", "video:yt:dQw4w9WgXcQ", "Culto de domingo"))
        post = self.sql("SELECT * FROM posts WHERE live_id=?", (row["id"],))
        self.assertEqual(len(post), 1)
        self.assertEqual(row["post_id"], post[0]["id"])
        self.assertEqual(self.sql("SELECT action FROM staff_log")[0]["action"], "Transmissão agendada")
        html = self.page("beto", f"/comunidade/ao-vivo/{row['id']}")
        for text in ("Culto de domingo", "Quero assistir", "Vou presencialmente", "Pôr na agenda", "Começa em"):
            self.assertIn(text, html)
        self.assertNotIn("Começar agora", html)
        self.assertIn("Começar agora", self.page("ana", f"/comunidade/ao-vivo/{row['id']}"))
        self.assertIn("Culto de domingo", self.page("beto", "/comunidade/g/igreja/ao-vivo"))
        self.assertIn("Agendar transmissão", self.page("ana", "/comunidade/g/igreja/ao-vivo"))
        self.assertNotIn("Agendar transmissão", self.page("beto", "/comunidade/g/igreja/ao-vivo"))
        self.assertIn("Culto de domingo", self.page("beto", "/comunidade"))            # cartão na publicação automática

    def test_bad_link_and_empty_link(self):
        self.assertEqual(self.schedule(link="https://vimeo.com/123456789").status_code, 400)
        self.assertEqual(self.schedule(link="https://exemplo.com/video").status_code, 400)
        self.assertEqual(self.sql("SELECT count(*) AS n FROM lives")[0]["n"], 0)
        self.assertEqual(self.schedule(link="").status_code, 303)
        self.assertIn("Link ainda não informado", self.page("ana", f"/comunidade/ao-vivo/{self.live_id()}"))
        for url in ("https://youtu.be/dQw4w9WgXcQ", "https://www.youtube.com/watch?v=dQw4w9WgXcQ&t=5", "youtube.com/live/dQw4w9WgXcQ?feature=share"):
            self.assertEqual(lives.youtube_ref(url), "video:yt:dQw4w9WgXcQ")

    # ── interesse e aviso
    def test_interest_alert_and_start_notifies_once(self):
        self.schedule()
        lid = self.live_id()
        self.post("beto", f"/comunidade/ao-vivo/{lid}/interesse", acao="online")
        self.post("beto", f"/comunidade/ao-vivo/{lid}/interesse", acao="alerta", alerta="1")        # interesse e aviso geral: um aviso só
        self.post("davi", f"/comunidade/ao-vivo/{lid}/interesse", acao="presencial")
        self.post("davi", f"/comunidade/ao-vivo/{lid}/interesse", acao="alerta", alerta="1")        # não segue: aviso geral não liga
        self.assertEqual(self.sql("SELECT live_alert FROM group_members WHERE user_id=3")[0]["live_alert"], 1)
        self.assertIn("Você será avisado quando começar", self.page("beto", f"/comunidade/ao-vivo/{lid}"))
        self.assertIn("Desmarcar", self.page("beto", f"/comunidade/ao-vivo/{lid}"))
        ics = self.c["beto"].get(f"/comunidade/ao-vivo/{lid}.ics")
        self.assertIn("SUMMARY:Culto de domingo", ics.get_data(as_text=True))
        self.post("ana", f"/comunidade/ao-vivo/{lid}/controle", acao="comecar")
        self.post("ana", f"/comunidade/ao-vivo/{lid}/controle", acao="comecar")                     # segundo toque não avisa de novo
        told = sorted(r["user_id"] for r in self.sql("SELECT user_id FROM notifications WHERE kind='live_comecou'"))
        self.assertEqual(told, [3, 5])
        self.assertIn("está ao vivo agora", self.page("beto", "/comunidade/avisos"))
        self.assertEqual(self.sql("SELECT status FROM lives")[0]["status"], "ao_vivo")

    def test_starts_alone_after_time_only_with_link(self):
        self.schedule(link="")
        lid = self.live_id()
        self.post("beto", f"/comunidade/ao-vivo/{lid}/interesse", acao="online")
        self.sql("UPDATE lives SET starts_at=? WHERE id=?", (int(time.time()) - 60, lid), write=True)
        self.assertIn("Cole o link do YouTube para começar", self.page("ana", f"/comunidade/ao-vivo/{lid}"))
        self.assertEqual(self.sql("SELECT status FROM lives")[0]["status"], "agendada")
        self.assertEqual(self.post("clara", f"/comunidade/ao-vivo/{lid}/controle", acao="link", link=YT).status_code, 403)
        self.post("ana", f"/comunidade/ao-vivo/{lid}/controle", acao="link", link=YT)
        self.assertIn("youtube-nocookie.com/embed/dQw4w9WgXcQ", self.page("davi", f"/comunidade/ao-vivo/{lid}"))     # a leitura pôs no ar
        self.assertEqual(self.sql("SELECT status FROM lives")[0]["status"], "ao_vivo")
        self.assertEqual(len(self.sql("SELECT 1 FROM notifications WHERE kind='live_comecou'")), 1)

    def test_cancel_and_postpone(self):
        self.schedule()
        lid = self.live_id()
        before = self.sql("SELECT starts_at FROM lives")[0]["starts_at"]
        self.post("beto", f"/comunidade/ao-vivo/{lid}/interesse", acao="online")
        self.assertEqual(self.post("beto", f"/comunidade/ao-vivo/{lid}/controle", acao="cancelar").status_code, 403)
        self.post("ana", f"/comunidade/ao-vivo/{lid}/controle", acao="adiar")
        self.assertEqual(self.sql("SELECT starts_at FROM lives")[0]["starts_at"], before + 900)
        self.post("ana", f"/comunidade/ao-vivo/{lid}/controle", acao="cancelar")
        self.assertEqual(self.sql("SELECT status FROM lives")[0]["status"], "cancelada")
        self.assertEqual([r["user_id"] for r in self.sql("SELECT user_id FROM notifications WHERE kind='live_cancelada'")], [3])
        self.assertEqual(self.c["beto"].get(f"/comunidade/ao-vivo/{lid}").status_code, 404)
        self.assertNotIn("Culto de domingo", self.page("beto", "/comunidade/g/igreja/ao-vivo"))

    def test_members_only_room(self):
        self.schedule(access="membros")
        lid = self.live_id()
        self.assertIn("só para membros", self.page("davi", f"/comunidade/ao-vivo/{lid}"))
        self.assertNotIn("Quero assistir", self.page("davi", f"/comunidade/ao-vivo/{lid}"))
        self.assertEqual(self.post("davi", f"/comunidade/ao-vivo/{lid}/interesse", acao="online").status_code, 404)
        self.assertEqual(self.c["davi"].get(f"/comunidade/ao-vivo/{lid}/chat").status_code, 404)
        self.assertIn("Quero assistir", self.page("beto", f"/comunidade/ao-vivo/{lid}"))      # página sem perfil de igreja: quem segue entra

    # ── chat
    def test_chat_limits(self):
        lid = self.go_live()
        self.assertEqual(self.guest.post(f"/comunidade/ao-vivo/{lid}/chat", data={"csrf_token": "tok", "body": "oi"}).status_code, 302)
        r = self.say("beto", lid, "  Paz   do Senhor  ")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.get_json()["item"]["body"], "Paz do Senhor")
        self.assertEqual(self.say("beto", lid, "rápido demais").status_code, 429)            # 1 a cada 3 s
        self.rewind(lid, 3)
        self.assertEqual(self.say("beto", lid, "x" * 201).status_code, 400)
        self.assertEqual(self.say("beto", lid, "veja http://golpe.example").status_code, 400)
        self.assertEqual(self.say("beto", lid, "entra em meusite.com agora").status_code, 400)
        self.assertEqual(self.say("ana", lid, "A letra está em https://exemplo.org/letra").status_code, 200)       # equipe pode link
        self.assertEqual(self.say("beto", lid, "Paz do Senhor").status_code, 200)
        self.rewind(lid, 3)
        self.assertEqual(self.say("beto", lid, "paz do senhor").status_code, 429)             # mesma frase pela 3ª vez seguida
        self.assertEqual(self.say("beto", lid, "Glória a Deus").status_code, 200)
        self.assertEqual(self.sql("SELECT count(*) AS n FROM live_messages WHERE user_id=3")[0]["n"], 3)

    def test_chat_is_escaped_and_polled(self):
        lid = self.go_live()
        evil = "<img src=x onerror=alert(1)><script>x</script>"
        self.assertEqual(self.say("beto", lid, evil).status_code, 200)
        html = self.page("davi", f"/comunidade/ao-vivo/{lid}")
        self.assertNotIn("<img src=x", html)
        self.assertIn("&lt;img src=x onerror=alert(1)&gt;", html)
        data = self.c["davi"].get(f"/comunidade/ao-vivo/{lid}/chat?depois=0").get_json()
        self.assertEqual(data["messages"][0]["body"], evil)                  # cru no JSON; o script usa textContent
        self.assertEqual(data["state"]["status"], "ao_vivo")
        self.assertEqual(data["wait"], 4000)
        self.assertEqual(self.c["davi"].get(f"/comunidade/ao-vivo/{lid}/chat?depois={data['last']}").get_json()["messages"], [])
        self.page("beto", f"/comunidade/ao-vivo/{lid}")
        lives._snap.clear()
        self.assertEqual(self.c["davi"].get(f"/comunidade/ao-vivo/{lid}/chat").get_json()["state"]["watching"], 2)     # Davi e Beto foram vistos na sala
        self.assertEqual(lives._wait(151), 6000)
        self.assertEqual(lives._wait(501), 10000)

    def test_poll_content_is_fresh_across_viewers(self):
        lid = self.go_live()
        self.say("beto", lid, "primeira")
        self.c["davi"].get(f"/comunidade/ao-vivo/{lid}/chat?depois=0")
        self.sql("INSERT INTO live_messages(live_id,user_id,kind,body,created) VALUES(?,3,'msg','por fora',1)", (lid,), write=True)   # outra instância gravou
        self.assertEqual(len(self.c["clara"].get(f"/comunidade/ao-vivo/{lid}/chat?depois=0").get_json()["messages"]), 2)

    def test_amen_rate_and_counter(self):
        lid = self.go_live()
        url = f"/comunidade/ao-vivo/{lid}/amem"
        head = {"X-Requested-With": "fetch"}
        self.assertEqual(self.c["beto"].post(url, data={"csrf_token": "tok"}, headers=head).get_json()["amens"], 1)
        self.assertEqual(self.c["beto"].post(url, data={"csrf_token": "tok"}, headers=head).status_code, 429)
        self.assertEqual(self.c["davi"].post(url, data={"csrf_token": "tok"}, headers=head).get_json()["amens"], 2)
        self.assertEqual(self.sql("SELECT amens FROM lives")[0]["amens"], 2)

    # ── moderação
    def test_moderation_needs_chat_permission(self):
        lid = self.go_live()
        self.say("beto", lid, "mensagem ruim")
        mid = self.sql("SELECT id FROM live_messages")[0]["id"]
        mod = f"/comunidade/ao-vivo/{lid}/moderar"
        for who in ("beto", "davi"):
            self.assertEqual(self.post(who, mod, acao="apagar", mid=mid).status_code, 403)
            self.assertEqual(self.post(who, mod, acao="silenciar", uid=5).status_code, 403)
            self.assertEqual(self.post(who, mod, acao="ajustes", slow=60).status_code, 403)
        self.assertEqual(self.post("clara", f"/comunidade/ao-vivo/{lid}/controle", acao="encerrar").status_code, 403)    # chat não encerra
        html = self.page("clara", f"/comunidade/ao-vivo/{lid}")
        self.assertIn("Apagar mensagem", html)
        self.assertIn("Silenciar por 10 minutos", html)
        self.assertNotIn("Apagar mensagem", self.page("davi", f"/comunidade/ao-vivo/{lid}"))
        self.assertIn("Denunciar mensagem", self.page("davi", f"/comunidade/ao-vivo/{lid}"))
        self.post("clara", mod, acao="apagar", mid=mid)
        self.assertNotIn("mensagem ruim", self.page("davi", f"/comunidade/ao-vivo/{lid}"))
        self.assertEqual(self.c["davi"].get(f"/comunidade/ao-vivo/{lid}/chat?depois={mid}").get_json()["gone"], [mid])
        log = [r["action"] + "|" + r["note"] for r in self.sql("SELECT action, note FROM staff_log")]
        self.assertIn("Mensagem apagada no chat|Culto de domingo", log)
        self.assertFalse(any("mensagem ruim" in x for x in log))

    def test_mute_slow_mode_pause_and_pin(self):
        lid = self.go_live()
        mod = f"/comunidade/ao-vivo/{lid}/moderar"
        self.post("clara", mod, acao="silenciar10", uid=3)
        r = self.say("beto", lid, "posso falar?")
        self.assertEqual(r.status_code, 403)
        self.assertEqual(r.get_json()["message"], "A equipe pausou as suas mensagens.")
        self.assertIn("A equipe pausou as suas mensagens.", self.page("beto", f"/comunidade/ao-vivo/{lid}"))
        self.assertIn("Silenciados", self.page("clara", f"/comunidade/ao-vivo/{lid}"))
        self.sql("UPDATE live_mutes SET until=? WHERE user_id=3", (int(time.time()) - 1,), write=True)        # passou o prazo
        self.assertEqual(self.say("beto", lid, "voltei").status_code, 200)
        self.post("clara", mod, acao="silenciar", uid=3)
        self.assertEqual(self.sql("SELECT until FROM live_mutes WHERE user_id=3")[0]["until"], 0)
        self.assertEqual(self.say("beto", lid, "de novo").status_code, 403)
        self.post("clara", mod, acao="liberar", uid=3)
        self.rewind(lid, 3)
        self.assertEqual(self.say("beto", lid, "livre").status_code, 200)
        self.assertEqual(self.post("clara", mod, acao="silenciar", uid=2).status_code, 303)                   # equipe não é silenciada
        self.assertEqual(self.sql("SELECT count(*) AS n FROM live_mutes")[0]["n"], 0)
        self.post("clara", mod, acao="ajustes", slow="30", chat_mode="todos", pinned="Oferta pelo PIX da igreja <b>")
        self.assertEqual(self.say("beto", lid, "cedo").status_code, 429)                                      # modo lento de 30 s
        state = self.c["davi"].get(f"/comunidade/ao-vivo/{lid}/chat").get_json()["state"]
        self.assertEqual((state["slow"], state["pinned"]), (30, "Oferta pelo PIX da igreja <b>"))
        self.assertIn("Oferta pelo PIX da igreja &lt;b&gt;", self.page("davi", f"/comunidade/ao-vivo/{lid}"))
        self.post("clara", mod, acao="ajustes", slow="0", chat_mode="membros", pinned="")
        self.assertEqual(self.say("davi", lid, "não sigo").status_code, 403)
        self.rewind(lid, 3)
        self.assertEqual(self.say("beto", lid, "eu sigo").status_code, 200)
        self.post("clara", mod, acao="ajustes", slow="0", chat_mode="pausado", pinned="")
        self.rewind(lid, 3)
        self.assertEqual(self.say("beto", lid, "pausado").status_code, 403)
        self.assertEqual(self.say("clara", lid, "equipe fala").status_code, 200)

    def test_three_flags_hide_until_team_looks(self):
        lid = self.go_live()
        self.say("beto", lid, "frase estranha")
        mid = self.sql("SELECT id FROM live_messages")[0]["id"]
        flag = f"/comunidade/ao-vivo/m/{mid}/denunciar"
        self.assertEqual(self.post("beto", flag).status_code, 403)                     # a própria mensagem
        self.post("davi", flag); self.post("davi", flag); self.post("dono", flag)
        self.assertIn("frase estranha", self.page("davi", f"/comunidade/ao-vivo/{lid}"))     # 2 pessoas diferentes ainda não escondem
        self.post("clara", flag)
        self.assertNotIn("frase estranha", self.page("davi", f"/comunidade/ao-vivo/{lid}").split('id="oracao"')[0])
        self.assertIn("Mensagens denunciadas", self.page("clara", f"/comunidade/ao-vivo/{lid}"))
        self.post("clara", f"/comunidade/ao-vivo/{lid}/moderar", acao="manter", mid=mid)
        self.assertIn("frase estranha", self.page("davi", f"/comunidade/ao-vivo/{lid}"))

    def test_suspended_person_cannot_write(self):
        lid = self.go_live()
        self.sql("INSERT INTO community_bans(user_id,until,reason,created) VALUES(3,0,'x',1)", write=True)
        self.assertEqual(self.say("beto", lid, "oi").status_code, 403)

    # ── oração
    def test_prayer_request_becomes_post_and_card(self):
        lid = self.go_live()
        r = self.post("davi", f"/comunidade/ao-vivo/{lid}/oracao", body="Orem pela minha mãe")       # página: só equipe publica
        self.assertEqual(self.sql("SELECT count(*) AS n FROM posts WHERE kind='oracao'")[0]["n"], 0)
        self.post("ana", f"/comunidade/ao-vivo/{lid}/oracao", body="Orem pela cidade")
        post = self.sql("SELECT id, group_id FROM posts WHERE kind='oracao'")[0]
        self.assertEqual(post["group_id"], 1)
        msg = self.sql("SELECT kind, post_id FROM live_messages")[0]
        self.assertEqual((msg["kind"], msg["post_id"]), ("oracao", post["id"]))
        html = self.page("beto", f"/comunidade/ao-vivo/{lid}")
        self.assertIn("pede oração", html)
        self.assertIn(f"/comunidade/p/{post['id']}/amem", html)
        self.assertEqual(r.status_code, 303)

    def test_prayer_projection_uses_only_visible_canonical_post(self):
        lid = self.go_live()
        self.post("ana", f"/comunidade/ao-vivo/{lid}/oracao", body="Pedido de exemplo")
        card = self.sql("SELECT id, post_id, body FROM live_messages WHERE kind='oracao'")[0]
        self.assertEqual(card["body"], "")
        room = f"/comunidade/ao-vivo/{lid}"
        poll = f"{room}/chat?tela={card['id']}"
        self.sql("UPDATE posts SET body='Texto atual' WHERE id=?", (card["post_id"],), write=True)
        self.assertIn("Texto atual", self.page("beto", room))
        self.assertEqual(self.c["davi"].get(poll).get_json()["messages"][0]["body"], "Texto atual")
        for statement in ("UPDATE posts SET hidden=1 WHERE id=?", "DELETE FROM posts WHERE id=?"):
            self.sql(statement, (card["post_id"],), write=True)
            self.assertNotIn("Texto atual", self.page("beto", room))
            data = self.c["davi"].get(poll).get_json()
            self.assertEqual((data["messages"], data["gone"]), ([], [card["id"]]))
        self.post("ana", room + "/controle", acao="encerrar")
        self.assertNotIn("Texto atual", self.page("beto", room))

    def test_viewer_scope_in_chat_prayer_poll_and_replay(self):
        lid = self.go_live()
        room = f"/comunidade/ao-vivo/{lid}"
        self.say("beto", lid, "Mensagem de exemplo")
        self.post("ana", room + "/oracao", body="Pedido de exemplo")
        # Os dois sentidos do bloqueio valem igualmente para Davi.
        self.sql("INSERT INTO user_blocks VALUES(5,3,1)", write=True)
        self.sql("INSERT INTO user_blocks VALUES(2,5,1)", write=True)
        ids = [r["id"] for r in self.sql("SELECT id FROM live_messages ORDER BY id")]
        poll = room + "/chat?tela=" + ",".join(map(str, ids))
        for who in ("clara", "davi", "clara"):
            result = self.c[who].get(poll).get_json()
            self.assertEqual([m["id"] for m in result["messages"]], [] if who == "davi" else ids)
            self.assertEqual(result["gone"], ids if who == "davi" else [])
        for state in ("ao_vivo", "encerrada"):
            if state == "encerrada":
                self.post("ana", room + "/controle", acao="encerrar")
            for who in ("clara", "davi"):
                html = self.page(who, room)
                for text in ("Mensagem de exemplo", "Pedido de exemplo"):
                    self.assertEqual(text in html, who == "clara")

    def test_old_prayer_copies_are_scrubbed_and_flag_queue_uses_current_source(self):
        lid = self.go_live()
        room = f"/comunidade/ao-vivo/{lid}"
        self.post("ana", room + "/oracao", body="Pedido canônico de exemplo")
        card = self.sql("SELECT id, post_id FROM live_messages WHERE kind='oracao'")[0]
        with self.app.app_context():
            db = get_db()
            with db:
                db.execute("UPDATE live_messages SET body='Cópia antiga', hidden_at=1 WHERE id=?", (card["id"],))
                db.execute("INSERT INTO live_messages(live_id,user_id,kind,body,created) VALUES(?,2,'oracao','Órfão antigo',1)", (lid,))
                lives.init(db)
                lives.init(db)
        self.assertTrue(all(not r["body"] for r in self.sql("SELECT body FROM live_messages WHERE kind='oracao'")))
        html = self.page("clara", room)
        self.assertIn("Pedido canônico de exemplo", html)  # somente a fila da equipe
        self.assertNotIn("Órfão antigo", html)
        poll = f"{room}/chat?equipe={card['id']}"
        self.assertEqual(self.c["clara"].get(poll).get_json()["gone_flags"], [])
        self.sql("UPDATE posts SET hidden=1 WHERE id=?", (card["post_id"],), write=True)
        self.assertNotIn("Pedido canônico de exemplo", self.page("clara", room))
        self.assertEqual(self.c["clara"].get(poll).get_json()["gone_flags"], [card["id"]])

    # ── depois que termina
    def test_end_becomes_replay_and_weekly_spawns_next(self):
        self.schedule(weekly="1")
        lid = self.live_id()
        first = self.sql("SELECT starts_at FROM lives")[0]["starts_at"]
        self.post("ana", f"/comunidade/ao-vivo/{lid}/controle", acao="comecar")
        self.say("beto", lid, "Aleluia")
        self.c["davi"].get(f"/comunidade/ao-vivo/{lid}/chat")
        self.post("ana", f"/comunidade/ao-vivo/{lid}/controle", acao="encerrar")
        self.assertEqual(self.sql("SELECT status FROM lives WHERE id=?", (lid,))[0]["status"], "encerrada")
        html = self.page("davi", f"/comunidade/ao-vivo/{lid}")
        for text in ("REPRISE", "Aleluia", "só para leitura", "youtube-nocookie.com/embed/dQw4w9WgXcQ"):
            self.assertIn(text, html)
        self.assertNotIn("pessoas assistiram", html)
        self.assertIn("2 pessoas assistiram aqui · 1 mensagem · 0 pedidos de oração · 0 Améns", self.page("ana", f"/comunidade/ao-vivo/{lid}"))
        self.assertEqual(self.say("beto", lid, "depois").status_code, 409)
        nxt = self.sql("SELECT * FROM lives WHERE id!=?", (lid,))[0]
        self.assertEqual((nxt["status"], nxt["video_ref"], nxt["title"], nxt["weekly"], nxt["starts_at"]), ("agendada", "", "Culto de domingo", 1, first + 7 * 86400))
        self.assertEqual(len(self.sql("SELECT 1 FROM posts WHERE live_id=?", (nxt["id"],))), 1)
        self.assertIn("Reprises", self.page("beto", "/comunidade/g/igreja/ao-vivo"))

    def test_forgotten_live_ends_after_six_hours(self):
        lid = self.go_live()
        self.sql("UPDATE lives SET started_at=? WHERE id=?", (int(time.time()) - 6 * 3600 - 5, lid), write=True)
        self.assertIn("REPRISE", self.page("davi", f"/comunidade/ao-vivo/{lid}"))
        self.assertEqual(self.sql("SELECT status FROM lives")[0]["status"], "encerrada")

    # ── o que o resto do site lê
    def test_strip_live_now_and_cards(self):
        self.schedule()
        lid = self.live_id()
        with self.app.test_request_context():
            db = get_db()
            strip = lives.page_strip(db, 1, None)
            self.assertEqual((strip["id"], strip["live"], strip["action"]), (lid, False, "Quero assistir"))
            self.assertEqual(lives.live_now(db, [1]), set())
            self.assertIsNone(lives.page_strip(db, 99, None))
        self.post("ana", f"/comunidade/ao-vivo/{lid}/controle", acao="comecar")
        with self.app.test_request_context():
            db = get_db()
            strip = lives.page_strip(db, 1, None)
            self.assertEqual((strip["live"], strip["label"], strip["action"]), (True, "AO VIVO AGORA", "Assistir"))
            self.assertEqual(lives.live_now(db, [1, 2]), {1})
            self.assertEqual(lives.cards(db, {lid})[lid]["state"], "Ao vivo agora")
        self.assertIn("AO VIVO AGORA", self.page("beto", "/comunidade"))

    def test_date_texts(self):
        from datetime import datetime
        ts = int(datetime(2026, 12, 20, 19, 0, tzinfo=lives.BRT).timestamp())
        self.assertEqual(lives.when_long(ts), "Domingo, 20 de dezembro, 19h")
        self.assertEqual(lives.starts_in(ts, ts - 2 * 86400 - 5), "Começa em 2 dias")
        self.assertEqual(lives.starts_in(ts, ts - 20 * 60), "Começa em 20 minutos")
        self.assertEqual(lives.when_short(ts, ts - 3600), "Hoje, 19h")
