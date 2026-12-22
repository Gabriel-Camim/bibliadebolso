"""Arrecadação, etapa 10: os avisos da campanha.

Linha 10 da seção 14: uma pessoa recebe um só aviso mesmo seguindo a igreja e o pastor; bloqueados e menores de 12 ficam
de fora; o intervalo de 14 dias vale; 2.000 seguidores numa consulta. E ainda: acompanhar, avisos de campanhas por igreja,
meta e marcos, reta final, resumo do dia, o sino do fluxo de assinatura e da liberação, os textos e links do sino e o tema
Campanhas do e-mail. Ana é a responsável pela página; Beto, da equipe com arrecadação e tesouraria. Stripe simulada.
"""
import time
from unittest.mock import patch
from datetime import datetime, timedelta

import fund_campaigns as fcamp
import fund_notices as fn
import fund_states as fst
import fundraising as fr
import social_mail
from core import get_db
from test_fund_give import GiveBase
from test_fund_sign import CPF
from test_fund_states import CPF_BETO


class NoticeBase(GiveBase):
    def setUp(self):
        super().setUp()
        self.n_people = 0

    def person(self, name, birth="1990-01-01"):
        """Uma conta com nome e data de nascimento (None: não informou)."""
        self.n_people += 1
        sub = f"p{self.n_people}"
        with self.app.app_context():
            db = get_db()
            with db:
                cur = db.execute("INSERT INTO users(google_sub,email,name,phone_e164) VALUES(?,?,?,?)",
                                 (sub, f"{sub}@example.invalid", name, f"+5521900{self.n_people:06d}"))
                uid = cur.lastrowid
                db.execute("INSERT INTO user_profiles(user_id,handle,display_name) VALUES(?,?,?)", (uid, sub, name))
                db.execute("INSERT INTO social_prefs(user_id,birthdate) VALUES(?,?)", (uid, birth))
        return uid

    def follows_page(self, uid):
        self.run_sql("INSERT OR IGNORE INTO group_members(group_id,user_id,role,created) VALUES(?,?,'membro',0)", (self.gid, uid))

    def church_member(self, uid):
        self.run_sql("""INSERT INTO church_members(group_id,user_id,status,consent_version,consent_at,requested_at)
                        VALUES(?,?,'ativo',1,0,0)""", (self.gid, uid))

    def follows_user(self, uid, target):
        self.run_sql("INSERT INTO follows(follower_id,target_id,created) VALUES(?,?,0)", (uid, target))

    def notices(self, kind, uid=None, ref=None):
        sql, args = "SELECT * FROM notifications WHERE kind=?", [kind]
        if uid is not None:
            sql, args = sql + " AND user_id=?", args + [uid]
        if ref is not None:
            sql, args = sql + " AND ref=?", args + [ref]
        return self.query(sql, args)

    def told(self, kind, ref=None):
        return sorted(r["user_id"] for r in self.notices(kind, ref=ref))

    def copy_campaign(self, cid, status="agendada"):
        """Outra campanha da mesma igreja, pronta para abrir (cópia da linha, sem o assistente)."""
        with self.app.app_context():
            db = get_db()
            cols = [r["name"] for r in db.execute("PRAGMA table_info(fund_campaigns)") if r["name"] != "id"]
            with db:
                cur = db.execute(f"INSERT INTO fund_campaigns({','.join(cols)}) SELECT {','.join(cols)} FROM fund_campaigns WHERE id=?", (cid,))
                new = cur.lastrowid
                db.execute("UPDATE fund_campaigns SET status=?, opens_at=?, published_at=NULL WHERE id=?", (status, int(time.time()) + 3600, new))
        return new

    def open_now(self, cid, now=None):
        self.assertEqual(self.apply(cid, "abrir", None, now=now or int(time.time()) + 3700), "aberta")

    def log(self, cid):
        return {r["key"]: dict(r) for r in self.query("SELECT * FROM fund_notice_log WHERE campaign_id=?", (cid,))}

    def bell(self, client):
        r = client.get("/comunidade/avisos/painel")
        self.assertEqual(r.status_code, 200)
        return r.get_data(as_text=True)

    def link(self, endpoint, **values):
        from flask import url_for
        with self.app.test_request_context():
            return url_for(endpoint, **values)

    def ftick(self, now):
        with self.app.test_request_context():
            return fn.tick(get_db(), now=now)


class AnnounceTest(NoticeBase):
    def test_one_notice_per_person_even_following_church_and_pastor(self):
        marta = self.person("Marta Silva")
        self.follows_page(marta)
        self.church_member(marta)
        self.follows_user(marta, 2)             # segue a Ana, a responsável (e quem criou a campanha)
        joao = self.person("João Souza")
        self.follows_user(joao, 2)              # só segue a pastora
        cid = self.opened()
        self.assertEqual(self.told("campanha_nova", cid), sorted([marta, joao]))
        self.assertEqual(self.notices("campanha_nova", uid=2), [])        # a responsável não se avisa
        self.assertEqual(self.log(cid)["nova"]["people"], 2)
        self.assertIn("Igreja Batista Esperança</b> abriu a campanha <b>Telhado novo do templo</b>.", self.bell(self.client(marta)))
        # abrir de novo (retomar, outra conferência) não repete
        with self.app.test_request_context():
            self.assertIsNone(fn.announce(get_db(), fcamp.campaign(get_db(), cid)))
        self.assertEqual(len(self.notices("campanha_nova", ref=cid)), 2)

    def test_blocked_minors_disabled_and_muted_are_left_out(self):
        ok = self.person("Clara Dias")
        kid = self.person("Pedro Criança", birth=(fcamp.today() - timedelta(days=11 * 365)).isoformat())
        unknown = self.person("Sem Data", birth=None)
        blocker = self.person("Bloqueou Ana")
        blocked = self.person("Bloqueado por Ana")
        gone = self.person("Conta Desativada")
        muted = self.person("Desligou Campanhas")
        for uid in (ok, kid, unknown, blocker, blocked, gone, muted):
            self.follows_page(uid)
        self.run_sql("INSERT INTO user_blocks(blocker_id,blocked_id,created) VALUES(?,2,0)", (blocker,))
        self.run_sql("INSERT INTO user_blocks(blocker_id,blocked_id,created) VALUES(2,?,0)", (blocked,))
        self.run_sql("UPDATE users SET disabled=1 WHERE id=?", (gone,))
        r = self.client(muted).post(f"/comunidade/g/{self.slug}/avisos-campanhas", data={"csrf_token": "tok", "ligar": "0"})
        self.assertEqual(r.status_code, 303)
        self.assertIsNotNone(self.one("SELECT 1 FROM fund_church_mute WHERE group_id=? AND user_id=?", (self.gid, muted)))
        cid = self.opened()
        self.assertEqual(self.told("campanha_nova", cid), [ok])
        # o número da etapa 6 do assistente usa os mesmos filtros
        with self.app.test_request_context():
            db = get_db()
            g = db.execute("SELECT * FROM groups WHERE id=?", (self.gid,)).fetchone()
            self.assertEqual(fcamp.audience(db, g, fcamp.campaign(db, cid)), 1)

    def test_church_page_button_and_the_audience_number(self):
        marta = self.person("Marta Silva")
        self.follows_page(marta)
        page = self.client(marta).get(f"/comunidade/g/{self.slug}").get_data(as_text=True)
        self.assertIn("Avisos de campanhas: ligados", page)
        self.assertIn('aria-pressed="true"', page)
        self.assertNotIn("onclick", page)
        self.client(marta).post(f"/comunidade/g/{self.slug}/avisos-campanhas", data={"csrf_token": "tok", "ligar": "0"})
        self.assertIn("Avisos de campanhas: desligados", self.client(marta).get(f"/comunidade/g/{self.slug}").get_data(as_text=True))
        self.client(marta).post(f"/comunidade/g/{self.slug}/avisos-campanhas", data={"csrf_token": "tok", "ligar": "1"})
        self.assertIsNone(self.one("SELECT 1 FROM fund_church_mute WHERE user_id=?", (marta,)))
        # quem não segue nem é membro não vê o botão; com o módulo desligado, ninguém vê
        outsider = self.person("De Fora")
        self.assertNotIn("Avisos de campanhas", self.client(outsider).get(f"/comunidade/g/{self.slug}").get_data(as_text=True))
        self.policy(enabled=False)
        self.assertNotIn("Avisos de campanhas", self.client(marta).get(f"/comunidade/g/{self.slug}").get_data(as_text=True))

    def test_cooldown_of_fourteen_days(self):
        with self.app.test_request_context():
            self.assertEqual(fr.policy(get_db())["announce_cooldown_days"], 14)
        marta = self.person("Marta Silva")
        self.follows_page(marta)
        cid = self.opened()
        self.assertEqual(self.told("campanha_nova", cid), [marta])
        # segunda campanha 13 dias depois: o anúncio largo não sai; quem pediu "Avise-me" recebe
        asked = self.person("Pediu Aviso")
        second = self.copy_campaign(cid)
        self.run_sql("UPDATE fund_notice_log SET sent_at=sent_at-? WHERE campaign_id=?", (13 * 86400, cid))
        self.assertEqual(self.client(asked).post(f"/campanhas/{second}/acompanhar", data={"csrf_token": "tok"}).status_code, 303)
        self.open_now(second)
        self.assertEqual(self.told("campanha_nova", second), [asked])
        self.assertIn("nova_intervalo", self.log(second))
        # terceira campanha, 15 dias depois da primeira: o anúncio volta
        third = self.copy_campaign(cid)
        self.run_sql("UPDATE fund_notice_log SET sent_at=sent_at-? WHERE campaign_id=?", (2 * 86400, cid))
        self.open_now(third)
        self.assertEqual(self.told("campanha_nova", third), [marta])
        # "Avisar quando a campanha abrir" desligado na campanha: só quem pediu
        fourth = self.copy_campaign(cid)
        self.run_sql("UPDATE fund_campaigns SET announce=0 WHERE id=?", (fourth,))
        self.run_sql("UPDATE fund_notice_log SET sent_at=sent_at-? WHERE key='nova'", (30 * 86400,))
        self.open_now(fourth)
        self.assertEqual(self.told("campanha_nova", fourth), [])

    def test_two_thousand_followers_in_one_query(self):
        cid = self.opened()
        with self.app.app_context():
            db = get_db()
            with db:
                base = db.execute("SELECT max(id) FROM users").fetchone()[0]
                db.executemany("INSERT INTO users(id,google_sub,email,name,phone_e164) VALUES(?,?,?,?,?)",
                               [(base + i, f"m{i}", f"m{i}@example.invalid", f"Pessoa {i}", f"+5531{i:09d}") for i in range(1, 2001)])
                db.executemany("INSERT INTO social_prefs(user_id,birthdate) VALUES(?,'1985-05-05')", [(base + i,) for i in range(1, 2001)])
                db.executemany("INSERT INTO group_members(group_id,user_id,role,created) VALUES(?,?,'membro',0)",
                               [(self.gid, base + i) for i in range(1, 2001)])
                db.executemany("INSERT INTO follows(follower_id,target_id,created) VALUES(?,2,0)", [(base + i,) for i in range(1, 1001)])
        second = self.copy_campaign(cid)
        self.run_sql("UPDATE fund_notice_log SET sent_at=sent_at-? WHERE campaign_id=?", (20 * 86400, cid))
        statements = []
        with self.app.test_request_context():
            db = get_db()
            db.set_trace_callback(statements.append)
            try:
                self.assertEqual(fst.apply(db, second, "abrir", None, now=int(time.time()) + 3700), "aberta")
            finally:
                db.set_trace_callback(None)
        inserts = [s for s in statements if "INSERT INTO notifications" in s]
        self.assertEqual(len(inserts), 1)
        self.assertEqual(len(self.notices("campanha_nova", ref=second)), 2000)
        self.assertLess(len(statements), 80, statements)          # nada por pessoa


class FollowTest(NoticeBase):
    def test_follow_unfollow_and_donors_follow(self):
        cid = self.opened()
        marta = self.person("Marta Silva")
        m = self.client(marta)
        html = m.get(self.page_url(cid)).get_data(as_text=True)
        self.assertIn("Acompanhar a campanha", html)
        self.assertIn('aria-pressed="false"', html)
        self.assertIn("Entrar", self.visitor.get(self.page_url(cid)).get_data(as_text=True))
        self.assertEqual(m.post(f"/campanhas/{cid}/acompanhar", data={"csrf_token": "tok"}).status_code, 303)
        self.assertIn("Deixar de acompanhar", m.get(self.page_url(cid)).get_data(as_text=True))
        self.assertEqual(m.post(f"/campanhas/{cid}/acompanhar", data={"csrf_token": "tok", "acao": "deixar"}).status_code, 303)
        with self.app.test_request_context():
            self.assertFalse(fn.following(get_db(), cid, marta))
        # quem contribui com conta passa a acompanhar; quem deixou de acompanhar não volta sozinho
        joao = self.person("João Souza")
        token = self.give(cid, client=self.client(joao))
        self.assertEqual(self.cx("checkout.session.completed", self.session(token)), 204)
        token = self.give(cid, client=m)
        self.assertEqual(self.cx("checkout.session.completed", self.session(token)), 204)
        with self.app.test_request_context():
            db = get_db()
            self.assertTrue(fn.following(db, cid, joao))
            self.assertFalse(fn.following(db, cid, marta))
            self.assertEqual(fn.followers(db, cid), 1)

    def test_under_twelve_and_no_birthdate_cannot_follow(self):
        cid = self.opened()
        kid = self.person("Criança", birth=(fcamp.today() - timedelta(days=9 * 365)).isoformat())
        self.assertEqual(self.client(kid).post(f"/campanhas/{cid}/acompanhar", data={"csrf_token": "tok"}).status_code, 303)
        nobirth = self.person("Sem Data", birth=None)
        r = self.client(nobirth).post(f"/campanhas/{cid}/acompanhar", data={"csrf_token": "tok"})
        self.assertIn("/comunidade/idade", r.headers["Location"])
        with self.app.test_request_context():
            self.assertFalse(fn.following(get_db(), cid, kid))
            self.assertFalse(fn.following(get_db(), cid, nobirth))

    def test_button_hidden_with_the_module_off(self):
        cid = self.opened()
        marta = self.person("Marta Silva")
        self.policy(enabled=False)
        self.assertNotIn("Acompanhar a campanha", self.client(marta).get(self.page_url(cid)).get_data(as_text=True))


class GoalTest(NoticeBase):
    def test_marks_once_for_the_team_and_goal_for_followers(self):
        cid = self.opened()
        marta = self.person("Marta Silva")
        self.client(marta).post(f"/campanhas/{cid}/acompanhar", data={"csrf_token": "tok"})
        self.run_sql("UPDATE fund_campaigns SET goal_cents=20000 WHERE id=?", (cid,))         # R$ 200 de meta
        self.paid(cid, valor="2000")              # ~10%: nada
        self.assertEqual(self.query("SELECT * FROM notifications WHERE kind LIKE 'campanha_marco%'"), [])
        self.paid(cid, valor="10000")             # pula de ~10% para ~61%: só o marco de 50%, para a equipe
        self.assertEqual(self.told("campanha_marco_50", cid), [2, 3])
        self.assertEqual(self.notices("campanha_marco_25"), [])
        self.assertIn("marco25", self.log(cid))
        self.paid(cid, valor="2000")              # ~71%: nada de novo
        self.assertEqual(len(self.notices("campanha_marco_50")), 2)
        self.paid(cid, valor="10000")             # passou da meta
        self.assertEqual(self.told("campanha_meta", cid), sorted([2, 3, marta]))
        self.assertEqual(self.notices("campanha_marco_75"), [])
        self.paid(cid, valor="2000")
        self.assertEqual(len(self.notices("campanha_meta")), 3)
        html = self.bell(self.ana)
        self.assertIn("alcançou a meta", html)
        self.assertIn("chegou a 50% da meta", html)
        self.assertIn(f'href="{self.link("fund_campaigns.step", cid=cid, etapa=7)}"', html)

    def test_final_stretch_for_who_follows_and_did_not_give(self):
        cid = self.opened()
        marta, joao = self.person("Marta Silva"), self.person("João Souza")
        self.client(marta).post(f"/campanhas/{cid}/acompanhar", data={"csrf_token": "tok"})
        token = self.give(cid, client=self.client(joao))
        self.assertEqual(self.cx("checkout.session.completed", self.session(token)), 204)
        now = int(time.time())
        self.assertEqual(self.ftick(now)["reta_final"], 0)            # ainda faltam 30 dias
        end = (datetime.fromtimestamp(now, fr.BRT).date() + timedelta(days=3)).isoformat()
        self.run_sql("UPDATE fund_campaigns SET ends_on=? WHERE id=?", (end, cid))
        self.assertEqual(self.ftick(now)["reta_final"], 1)
        self.assertEqual(self.told("campanha_reta_final", cid), [marta])
        self.assertEqual(self.ftick(now + 60)["reta_final"], 0)        # uma vez só
        self.assertIn("Faltam 3 dias para o fim da campanha", self.bell(self.client(marta)))

    def test_no_final_stretch_when_the_goal_was_reached(self):
        cid = self.opened()
        marta = self.person("Marta Silva")
        self.client(marta).post(f"/campanhas/{cid}/acompanhar", data={"csrf_token": "tok"})
        self.run_sql("UPDATE fund_campaigns SET goal_cents=1000 WHERE id=?", (cid,))
        self.paid(cid, valor="2000")
        now = int(time.time())
        end = (datetime.fromtimestamp(now, fr.BRT).date() + timedelta(days=3)).isoformat()
        self.run_sql("UPDATE fund_campaigns SET ends_on=? WHERE id=?", (end, cid))
        self.ftick(now)
        self.assertEqual(self.notices("campanha_reta_final"), [])

    def test_final_stretch_reaches_every_campaign_past_the_batch(self):
        """Com mais campanhas no mesmo dia do que cabem numa rodada, as já tratadas (inclusive as que bateram a meta) saem da
        consulta e as seguintes recebem na rodada depois."""
        full = self.opened()
        self.run_sql("UPDATE fund_campaigns SET goal_cents=1000 WHERE id=?", (full,))
        self.paid(full, valor="2000")
        with patch.object(type(self), "ready_church", lambda s: None):     # a mesma igreja, já pronta
            other = self.opened()
        marta = self.person("Marta Silva")
        self.client(marta).post(f"/campanhas/{other}/acompanhar", data={"csrf_token": "tok"})
        now = int(time.time())
        end = (datetime.fromtimestamp(now, fr.BRT).date() + timedelta(days=3)).isoformat()
        self.run_sql("UPDATE fund_campaigns SET ends_on=? WHERE id IN (?,?)", (end, full, other))
        with patch.object(fn, "FINAL_BATCH", 1):
            self.assertEqual(self.ftick(now)["reta_final"], 0)          # a que bateu a meta ocupa a rodada e sai da fila
            self.assertEqual(self.ftick(now + 60)["reta_final"], 1)
            self.assertEqual(self.ftick(now + 120)["reta_final"], 0)
        self.assertEqual(self.told("campanha_reta_final", other), [marta])
        self.assertEqual(self.notices("campanha_reta_final") and self.told("campanha_reta_final", full), [])

    def test_daily_summary_for_the_treasury(self):
        cid = self.opened()
        t1, t2 = self.paid(cid, valor="5000"), self.paid(cid, valor="2000")
        today = fcamp.today()
        noon = int(datetime.combine(today - timedelta(days=1), datetime.min.time(), fr.BRT).timestamp()) + 12 * 3600
        self.run_sql("UPDATE fund_donations SET paid_at=? WHERE id IN (?,?)", (noon, t1, t2))
        early = int(datetime.combine(today, datetime.min.time(), fr.BRT).timestamp()) + 6 * 3600
        self.assertEqual(self.ftick(early)["resumos"], 0)             # antes das 7:00
        morning = early + 2 * 3600
        self.assertEqual(self.ftick(morning)["resumos"], 1)
        self.assertEqual(self.ftick(morning + 600)["resumos"], 0)
        self.assertEqual(self.told("campanha_contribuicoes", cid), [2, 3])       # tesouraria e a responsável
        total = self.one("SELECT SUM(total_cents) AS s FROM fund_donations WHERE id IN (?,?)", (t1, t2))["s"]
        html = self.bell(self.beto)
        self.assertIn(f"Ontem a campanha <b>Telhado novo do templo</b> recebeu 2 contribuições ({fr.money(total)}).", html)
        self.assertIn(f'href="{self.link("fund_refunds.treasury", cid=cid)}"', html)


class StateBellTest(NoticeBase):
    def test_signing_flow_and_release_ring_the_bell(self):
        self.policy(review="nenhuma")
        cid = self.sent()
        self.assertEqual(self.notices("campanha_assinar", uid=2), [])            # Ana enviou e é a responsável: não se avisa
        self.sign(cid, self.ana, "Ana Maria Souza", CPF)
        conf = self.notices("campanha_confirmar", uid=3)
        self.assertEqual(len(conf), 1)
        self.assertEqual(conf[0]["actor_id"], 2)
        html = self.bell(self.beto)
        self.assertIn("<b>Ana Maria Souza</b> assinou a campanha <b>Telhado novo do templo</b>. Falta a confirmação da tesouraria.", html)
        self.assertIn(f'href="{self.link("fund_states.sign_page", cid=cid)}"', html)
        self.sign(cid, self.beto, "Beto Lima", CPF_BETO)
        self.assertEqual(len(self.notices("campanha_assinada", uid=2)), 1)
        self.assertEqual(self.notices("campanha_assinada", uid=3), [])            # Beto fez a última assinatura
        self.assertEqual(len(self.notices("arrecadacao_liberada", uid=2)), 1)     # da liberação da igreja (ready_church)
        html = self.ana.get("/comunidade/avisos").get_data(as_text=True)
        self.assertIn("foi liberada para arrecadar", html)
        self.assertIn(f'href="{self.link("fund_connect.church_home", slug=self.slug)}"', html)

    def test_review_approve_and_return(self):
        cid = self.sent()
        self.sign_both(cid)
        self.assertEqual(self.camp(cid)["status"], "em_analise")
        self.assertEqual(len(self.notices("campanha_assinada_analise", uid=2)), 1)
        self.assertEqual(self.judge(cid, "devolver", "Troque a foto da capa, por favor.").status_code, 303)
        self.assertEqual(len(self.notices("campanha_analise_ajuste", uid=2)), 1)
        self.assertIn("pediu um ajuste na campanha", self.bell(self.ana))


class TextTest(NoticeBase):
    def test_every_kind_renders_in_the_bell_and_the_page(self):
        cid = self.opened()
        with self.app.app_context():
            db = get_db()
            with db:
                for kind in fn.TEXT:
                    ref = self.gid if kind.startswith("arrecadacao") else cid
                    actor = 3 if kind in ("campanha_assinar", "campanha_confirmar") else None
                    db.execute("INSERT INTO notifications(user_id,kind,actor_id,ref,created) VALUES(2,?,?,?,1)", (kind, actor, ref))
                db.execute("INSERT INTO notifications(user_id,kind,actor_id,ref,created) VALUES(2,'campanha_nova',NULL,999999,1)")    # apagada
        page = self.ana.get("/comunidade/avisos")
        self.assertEqual(page.status_code, 200)
        for text in (page.get_data(as_text=True), self.bell(self.ana)):
            self.assertNotIn("None", text)
            for hole in ("{camp", "{who", "{a_church", "{of_church", "{count", "{amount", "{opens"):
                self.assertNotIn(hole, text)
            self.assertNotIn("Alguém", text)
        html = page.get_data(as_text=True)
        self.assertIn(f'href="{self.link("fund_states.sign_page", cid=cid)}"', html)
        self.assertIn(f'href="{self.link("fund_refunds.treasury", cid=cid)}"', html)
        self.assertIn(f'href="{self.link("fund_page.page", cid=cid)}"', html)
        self.assertIn(f'href="{self.link("fund_connect.church_home", slug=self.slug)}"', html)
        self.assertIn("Esta campanha não está mais no site.", html)                 # a campanha apagada
        self.assertNotIn('href="/campanhas/999999"', html)
        self.assertNotIn("onclick", page.get_data(as_text=True))

    def test_pending_kinds_are_registered_and_not_emitted(self):
        import pathlib
        here = pathlib.Path(fn.__file__).parent
        code = "".join(p.read_text() for p in here.glob("*.py") if p.name not in ("fund_notices.py", "social_mail.py"))   # o e-mail só lê
        for kind in fn.PENDING:
            self.assertNotIn(f"'{kind}'", code, kind)
            self.assertNotIn(f'"{kind}"', code, kind)


class MailTopicTest(NoticeBase):
    def test_campaigns_topic_off_by_default_and_sentence_without_actor(self):
        marta = self.person("Marta Silva")
        self.follows_page(marta)
        cid = self.opened()
        now = int(time.time()) + 3600
        with self.app.test_request_context():
            db = get_db()
            p = social_mail.prefs(db, marta)
            self.assertNotIn("campanhas", p["topic_set"])
            self.assertEqual(social_mail.pending_for(db, marta, p, now), [])
            p["topic_set"] = p["topic_set"] | {"campanhas"}
            items = social_mail.pending_for(db, marta, p, now)
            self.assertEqual([i["kind"] for i in items], ["campanha_nova"])
            subject, text = social_mail.compose(db, {"name": "Marta Silva"}, items, "tok", "https://bibliadebolso.com")
        self.assertEqual(subject, "A Igreja Batista Esperança abriu a campanha Telhado novo do templo")
        self.assertIn("• A Igreja Batista Esperança abriu a campanha Telhado novo do templo.", text)
        self.assertNotIn("Alguém", text)

    def test_topic_shown_only_with_the_module_on(self):
        marta = self.person("Marta Silva")
        self.assertIn("Campanhas das igrejas que sigo", self.client(marta).get("/comunidade/perfil").get_data(as_text=True))
        with self.app.app_context():
            db = get_db()
            with db:
                social_mail._ensure(db, marta)
                db.execute("UPDATE social_mail_prefs SET topics='amizade,campanhas' WHERE user_id=?", (marta,))
        self.policy(enabled=False)
        self.assertNotIn("Campanhas das igrejas que sigo", self.client(marta).get("/comunidade/perfil").get_data(as_text=True))
        with self.app.test_request_context():
            from werkzeug.datastructures import MultiDict
            social_mail.save_prefs(get_db(), marta, MultiDict([("email_mode", "diario"), ("email_topics", "amizade")]))
            self.assertIn("campanhas", social_mail.prefs(get_db(), marta)["topic_set"])     # escondido fica como estava
