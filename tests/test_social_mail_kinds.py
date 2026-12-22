"""Resumo da comunidade por e-mail: os sete tipos que ficavam de fora, texto sem autor e a vez de cada conta no envio."""
import time
import unittest

from core import get_db
import social_mail
import test_friends
from test_social_round4 import next_morning

ANA, BETO = 2, 3
# tipo -> assunto que o leva ao e-mail
NEW_KINDS = {"live_comecou": "aovivo", "curso_aula_nova": "aovivo", "evento_lembrete": "eventos",
             "mencao": "mencoes", "equipe_convite": "mencoes", "grupo_post": "publicacoes", "story_mencao": "publicacoes"}


class Base(unittest.TestCase):
    client, post = test_friends.FriendsTest.client, test_friends.FriendsTest.post

    def setUp(self):
        test_friends.FriendsTest.setUp(self)
        self.now = next_morning()
        self.ctx = self.app.test_request_context()
        self.ctx.push()
        self.addCleanup(self.ctx.pop)
        self.db = get_db()

    def run_sql(self, sql, args=()):
        with self.db:
            return self.db.execute(sql, args)

    def seed(self):
        """Uma página com transmissão no ar, curso publicado, evento amanhã, convite para a equipe e um story da Ana."""
        now = self.now
        self.run_sql("INSERT INTO groups(id,kind,slug,name,owner_id,created) VALUES(1,'pagina','igreja-luz','Igreja Luz',1,?)", (now,))
        self.run_sql("INSERT INTO lives(id,group_id,title,starts_at,status,started_at,created) VALUES(1,1,'Culto de domingo',?,'ao_vivo',?,?)", (now - 4000, now - 4000, now - 9000))
        self.run_sql("INSERT INTO courses(id,group_id,title,status,created,updated,published) VALUES(1,1,'Romanos em 8 semanas','publicado',?,?,?)", (now - 9000,) * 3)
        self.run_sql("INSERT INTO events(id,user_id,title,starts_at,lat,lng,created) VALUES(1,1,'Estudo de Romanos',?,0,0,?)", (now + 20 * 3600, now - 9000))
        self.run_sql("INSERT INTO event_rsvps(event_id,user_id,status,created,reminded) VALUES(1,?,'vou',?,2)", (BETO, now - 9000))
        self.run_sql("INSERT INTO staff_roles(id,group_id,name,created) VALUES(1,1,'Mídia',?)", (now - 9000,))
        self.run_sql("INSERT INTO staff_members(group_id,user_id,role_id,status,invited_by,created) VALUES(1,?,1,'convidado',?,?)", (BETO, ANA, now - 9000))
        self.run_sql("INSERT INTO stories(id,user_id,kind,body,created,expires) VALUES(1,?,'texto','oi @beto',?,?)", (ANA, now - 4000, now + 80000))
        refs = {"live_comecou": (None, 1), "curso_aula_nova": (None, 1), "evento_lembrete": (None, 1), "mencao": (ANA, 99),
                "equipe_convite": (ANA, 1), "grupo_post": (ANA, 1), "story_mencao": (ANA, 1)}
        for kind, (actor, ref) in refs.items():
            self.run_sql("INSERT INTO notifications(user_id,kind,actor_id,ref,created) VALUES(?,?,?,?,?)", (BETO, kind, actor, ref, self.now - 3600))

    def set_prefs(self, user_id, topics, mode="diario", last_sent=0):
        self.run_sql("INSERT OR REPLACE INTO social_mail_prefs(user_id,mode,topics,token,last_sent) VALUES(?,?,?,?,?)",
                     (user_id, mode, ",".join(topics), f"token-{user_id}-{'x' * 20}", last_sent))

    def pending_kinds(self, user_id):
        return {n["kind"] for n in social_mail.pending_for(self.db, user_id, social_mail.prefs(self.db, user_id), self.now)}


class KindsTest(Base):
    def test_each_new_kind_follows_its_topic(self):
        self.seed()
        for kind, topic in NEW_KINDS.items():
            with self.subTest(kind=kind):
                self.set_prefs(BETO, [topic])
                self.assertIn(kind, self.pending_kinds(BETO))
                self.set_prefs(BETO, [t for t in social_mail.TOPICS if t != topic])
                self.assertNotIn(kind, self.pending_kinds(BETO))

    def test_mentions_and_team_invites_are_on_by_default(self):
        self.seed()
        self.assertEqual(self.pending_kinds(BETO) & set(NEW_KINDS), {"mencao", "equipe_convite", "evento_lembrete"})
        self.assertNotIn("aovivo", social_mail.DEFAULT_TOPICS)
        self.assertNotIn("publicacoes", social_mail.DEFAULT_TOPICS)

    def test_only_what_still_makes_sense_goes(self):
        self.seed()
        self.set_prefs(BETO, social_mail.TOPICS)
        self.assertTrue(set(NEW_KINDS) <= self.pending_kinds(BETO))
        self.run_sql("UPDATE lives SET status='encerrada'")
        self.run_sql("UPDATE courses SET status='arquivado'")
        self.run_sql("UPDATE event_rsvps SET reminded=1")              # o lembrete já saiu por e-mail na hora
        self.run_sql("UPDATE staff_members SET status='ativo'")       # já respondeu ao convite
        self.run_sql("UPDATE stories SET expires=?", (self.now - 1,))
        self.assertEqual(self.pending_kinds(BETO) & set(NEW_KINDS), {"mencao", "grupo_post"})

    def test_compose_never_says_someone_for_actorless(self):
        self.seed()
        self.set_prefs(BETO, social_mail.TOPICS)
        user = {"name": "Beto Silva"}
        items = {n["kind"]: n for n in social_mail.pending_for(self.db, BETO, social_mail.prefs(self.db, BETO), self.now)}
        expected = {"live_comecou": "A transmissão “Culto de domingo” começou", "curso_aula_nova": "O curso “Romanos em 8 semanas” tem aula nova",
                    "evento_lembrete": "Lembrete do evento que você confirmou, “Estudo de Romanos”"}
        for kind in social_mail.ACTORLESS:
            with self.subTest(kind=kind):
                subject, text = social_mail.compose(self.db, user, [items[kind]], "t", "https://x")
                self.assertNotIn("Alguém", subject + text)
                self.assertTrue(subject.startswith(expected[kind]), subject)
                self.assertIn("• " + expected[kind], text)
                bare = dict(items[kind], live_title=None, course_title=None, event_title=None, name=None)   # sem o título
                subject, text = social_mail.compose(self.db, user, [bare], "t", "https://x")
                self.assertNotIn("Alguém", subject + text)
                self.assertNotIn("novidades", subject)
        subject, text = social_mail.compose(self.db, user, list(items.values()), "t", "https://x")
        self.assertNotIn("Alguém", text)
        self.assertIn("• Ana convidou você para a equipe de Igreja Luz", text)
        self.assertIn("• Ana mencionou você numa publicação", text)
        self.assertIn("• Ana publicou em Igreja Luz", text)
        self.assertIn("• Ana mencionou você num story", text)

    def test_event_reminder_marks_when_the_email_did_not_go(self):
        import events
        self.seed()
        self.run_sql("UPDATE event_rsvps SET reminded=0")
        self.run_sql("INSERT INTO event_rsvps(event_id,user_id,status,created) VALUES(1,4,'vou',?)", (self.now,))
        self.set_prefs(4, ["amizade"])                                  # Clara não quer lembretes por e-mail
        events.flush_reminders(now=self.now, send=lambda *a: False)    # e o e-mail do Beto falhou
        self.assertEqual({r["user_id"]: r["reminded"] for r in self.db.execute("SELECT user_id, reminded FROM event_rsvps")}, {BETO: 2, 4: 2})
        self.run_sql("UPDATE event_rsvps SET reminded=0")
        events.flush_reminders(now=self.now, send=lambda *a: True)
        self.assertEqual(self.db.execute("SELECT reminded FROM event_rsvps WHERE user_id=?", (BETO,)).fetchone()[0], 1)

    def test_existing_preferences_get_mentions_once(self):
        self.set_prefs(ANA, ["oracao"])
        self.set_prefs(BETO, [])                                  # desmarcou tudo: continua sem nada
        self.run_sql("ALTER TABLE social_mail_prefs DROP COLUMN has_mentions")
        with self.db:
            social_mail.init(self.db)
            social_mail.init(self.db)
        topics = {r["user_id"]: r["topics"] for r in self.db.execute("SELECT user_id, topics FROM social_mail_prefs")}
        self.assertEqual(topics, {ANA: "oracao,mencoes", BETO: ""})
        self.assertIn("Menções e convites para a equipe", test_friends.FriendsTest.page(self, "ana", "/comunidade/perfil"))


class FairFlushTest(Base):
    def add_people(self, count, start=10):
        """`count` contas com idade e um pedido de amizade sem ler há uma hora. Devolve os ids em ordem."""
        ids = list(range(start, start + count))
        with self.db:
            for uid in ids:
                self.db.execute("INSERT INTO users(id,google_sub,email,name) VALUES(?,?,?,?)", (uid, f"p{uid}", f"p{uid}@example.invalid", f"Pessoa {uid}"))
                self.db.execute("INSERT INTO social_prefs(user_id,birthdate) VALUES(?,'1990-01-01')", (uid,))
            self.notify_all(ids)
        return ids

    def notify_all(self, ids):
        with self.db:
            self.db.executemany("INSERT INTO notifications(user_id,kind,actor_id,ref,created) VALUES(?,'pedido',?,NULL,?)",
                                [(uid, ANA, self.now - 3600) for uid in ids])

    def flush(self, now):
        sent = []
        social_mail.flush(send=lambda to, *a: sent.append(to) or True, now=now)
        return sent

    def test_two_hundred_with_nothing_to_send_do_not_block_the_rest(self):
        ids = self.add_people(250)
        for i, uid in enumerate(ids[:200]):
            if i % 3 == 0:
                self.set_prefs(uid, social_mail.DEFAULT_TOPICS, mode="nunca")
            elif i % 3 == 1:
                self.set_prefs(uid, ["oracao", "cursos"])                                  # pedidos de amizade desligados
            else:
                self.set_prefs(uid, social_mail.DEFAULT_TOPICS, last_sent=self.now - 3600)  # já recebeu hoje
        sent = self.flush(self.now)
        self.assertEqual(sorted(sent), sorted(f"p{uid}@example.invalid" for uid in ids[200:]))
        self.assertEqual(self.flush(self.now + 60), [])

    def test_whoever_waited_longest_goes_first(self):
        ids = self.add_people(250)
        for uid in ids:                       # quanto maior o id, há mais tempo recebeu o último e-mail
            self.set_prefs(uid, social_mail.DEFAULT_TOPICS, mode="imediato", last_sent=self.now - 86400 - uid)
        first = self.flush(self.now)
        self.assertEqual(len(first), social_mail.BATCH)
        self.assertEqual(set(first), {f"p{uid}@example.invalid" for uid in ids[-social_mail.BATCH:]})
        later = self.now + 16 * 60 + social_mail.QUIET
        self.now = later
        self.notify_all(ids)                  # novos avisos para todo mundo
        old, social_mail.BATCH = social_mail.BATCH, 50
        try:
            second = self.flush(later)
        finally:
            social_mail.BATCH = old
        self.assertEqual(set(second), {f"p{uid}@example.invalid" for uid in ids[:50]})   # os 50 que ficaram de fora vêm antes


if __name__ == "__main__":
    unittest.main()
