"""Sala de oração: pedidos da comunidade, pedido respondido, reunião ao vivo da igreja, diário, lembrete e oração guiada."""
import unittest
from datetime import datetime, timedelta

import test_churches_more
from core import get_db


class PrayerMoreTest(unittest.TestCase):
    setUp, client, post, befriend, page = (test_churches_more.ChurchMoreTest.setUp, test_churches_more.ChurchMoreTest.client,
                                          test_churches_more.ChurchMoreTest.post, test_churches_more.ChurchMoreTest.befriend,
                                          test_churches_more.ChurchMoreTest.page)
    create, slug, church_with_member, db = (test_churches_more.ChurchMoreTest.create, test_churches_more.ChurchMoreTest.slug,
                                            test_churches_more.ChurchMoreTest.church_with_member, test_churches_more.ChurchMoreTest.db)

    def test_room_shows_requests_from_my_church_and_friends_only(self):
        slug = self.church_with_member()
        self.befriend("beto", "clara")
        self.post("ana", "/comunidade/publicar", body="Pela reforma do templo", kind="oracao", group=slug)
        self.post("clara", "/comunidade/publicar", body="Pela prova de sábado", kind="oracao", audience="amigos")
        self.post("davi", "/comunidade/publicar", body="Pedido de um estranho", kind="oracao", audience="publico")
        room = self.page("beto", "/oracao")
        self.assertIn("Pela reforma do templo", room)
        self.assertIn("Pela prova de sábado", room)
        self.assertNotIn("Pedido de um estranho", room)
        # orar de dentro da sala avisa quem pediu
        pid = self.db("SELECT id FROM posts WHERE body='Pela prova de sábado'")[0]["id"]
        r = self.c["beto"].post(f"/comunidade/p/{pid}/amem", data={"csrf_token": "tok"}, headers={"Accept": "application/json"})
        self.assertTrue(r.get_json()["liked"])
        self.assertIn("orou pelo seu pedido", self.page("clara", "/comunidade/avisos"))
        # sala da igreja: só os pedidos dela
        church_room = self.page("beto", f"/oracao?igreja={slug}")
        self.assertIn("Pela reforma do templo", church_room)
        self.assertNotIn("Pela prova de sábado", church_room)
        # sem conta, a sala abre igual, sem a lista
        self.assertNotIn("Pela reforma do templo", self.page(None, "/oracao"))

    def test_answered_request_becomes_testimony_and_notifies(self):
        self.befriend("ana", "beto")
        self.post("ana", "/comunidade/publicar", body="Pelo exame da minha filha", kind="oracao", audience="amigos")
        pid = self.db("SELECT id FROM posts")[0]["id"]
        self.post("beto", f"/comunidade/p/{pid}/amem")
        self.assertEqual(self.post("beto", f"/comunidade/p/{pid}/respondido", answer="x").status_code, 403)
        self.post("ana", f"/comunidade/p/{pid}/respondido", answer="O exame veio limpo. Obrigada!")
        self.assertIn("pedido pelo qual você orou foi respondido", self.page("beto", "/comunidade/avisos"))
        page = self.page("beto", f"/comunidade/p/{pid}")
        self.assertIn("Deus respondeu", page)
        self.assertIn("O exame veio limpo", page)
        self.assertNotIn("Pelo exame da minha filha", self.page("beto", "/oracao").split("Deus respondeu</h3>")[0].split('id="pz-requests"')[-1])
        self.post("ana", f"/comunidade/p/{pid}/respondido", acao="desfazer")
        self.assertIsNone(self.db("SELECT answered_at FROM posts WHERE id=?", (pid,))[0]["answered_at"])
        # marcar de novo depois de desfazer não repete o aviso para quem orou
        self.post("ana", f"/comunidade/p/{pid}/respondido", answer="O exame veio limpo.")
        self.assertEqual(self.db("SELECT count(*) AS n FROM notifications WHERE kind='oracao_respondida'")[0]["n"], 1)

    def test_church_prayer_meeting_goes_live(self):
        import prayer_social
        from events import BRT
        slug = self.church_with_member()
        with self.app.app_context():
            db = get_db()
            gid = db.execute("SELECT group_id FROM church_profiles").fetchone()[0]
            wed = datetime(2026, 12, 16, 20, 30, tzinfo=BRT)          # quarta, 20h30: a reunião de oração das 20h está acontecendo
            self.assertTrue(prayer_social.live_meeting(db, gid, wed)["started"])
            self.assertFalse(prayer_social.live_meeting(db, gid, wed - timedelta(minutes=40))["started"])    # 19h50: começa logo
            self.assertIsNone(prayer_social.live_meeting(db, gid, wed + timedelta(hours=2)))
            self.assertIsNone(prayer_social.live_meeting(db, gid, wed - timedelta(days=1)))

    def test_journal_reminder_and_guided_prayer(self):
        self.post("ana", "/oracao/diario", kind="pedido", person="Minha mãe", body="Pela cirurgia de quinta")
        self.post("ana", "/oracao/diario", kind="gratidao", body="Pelo batismo")
        page = self.page("ana", "/oracao/diario")
        self.assertIn("Pela cirurgia de quinta", page)
        self.assertIn("Pelo batismo", page)
        self.assertNotIn("Pela cirurgia de quinta", self.page("beto", "/oracao/diario"))        # diário é só da pessoa
        eid = self.db("SELECT id FROM prayer_journal WHERE kind='pedido'")[0]["id"]
        self.assertEqual(self.post("beto", f"/oracao/diario/{eid}", acao="apagar").status_code, 404)
        self.post("ana", f"/oracao/diario/{eid}", acao="respondido", answer="Correu tudo bem")
        self.assertIn("Correu tudo bem", self.page("ana", "/oracao/diario"))
        # a oração guiada usa a lista (pedido reaberto volta para a lista)
        self.post("ana", f"/oracao/diario/{eid}", acao="reabrir")
        self.assertIn("Pela cirurgia de quinta", self.page("ana", "/oracao?guiada=10"))
        self.assertEqual(self.post("ana", "/oracao/guiada", minutos="10").status_code, 303)
        self.post("ana", "/oracao/guiada", minutos="10")
        self.assertEqual(len(self.db("SELECT 1 FROM prayer_sessions")), 1)                 # repetida logo em seguida não conta duas vezes
        self.assertEqual(self.post("ana", "/oracao/guiada", minutos="7").status_code, 400)
        # lembrete às 7h, uma vez por dia
        import prayer_personal
        from events import BRT
        self.post("ana", "/oracao/lembrete", hora="7")
        sent = []
        with self.app.test_request_context():
            morning = datetime(2026, 12, 18, 7, 5, tzinfo=BRT)
            self.assertEqual(prayer_personal.flush_reminders(lambda *a: sent.append(a) or True, morning), 1)
            self.assertEqual(prayer_personal.flush_reminders(lambda *a: sent.append(a) or True, morning + timedelta(hours=1)), 0)
            self.assertEqual(prayer_personal.flush_reminders(lambda *a: sent.append(a) or True, datetime(2026, 12, 19, 6, 0, tzinfo=BRT)), 0)
        self.assertIn("Minha mãe: Pela cirurgia de quinta", sent[0][2])
        token = self.db("SELECT token FROM prayer_reminders")[0]["token"]
        self.assertEqual(self.guest.post(f"/oracao/lembrete/sair/{token}").status_code, 200)
        self.assertFalse(self.db("SELECT 1 FROM prayer_reminders"))

    def test_empty_trail_notebook_does_not_say_deleted(self):
        from reading_plans import PLANS
        slug = next(iter(PLANS))
        self.post("ana", f"/trilhas/{slug}/dia/1/caderno", body="")
        page = self.page("ana", f"/trilhas/{slug}?dia=1")
        self.assertNotIn("Anotação apagada", page)
        self.post("ana", f"/trilhas/{slug}/dia/1/caderno", body="Minha resposta")
        self.post("ana", f"/trilhas/{slug}/dia/1/caderno", body="")
        self.assertIn("Anotação apagada", self.page("ana", f"/trilhas/{slug}?dia=1"))


if __name__ == "__main__":
    unittest.main()

