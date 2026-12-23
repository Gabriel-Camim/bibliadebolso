"""Homologação: a arrecadação nova nasce ligada, com os termos padrão publicados, só com HOMOLOGACAO=1 e STAGING=1."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app import create_app
from core import get_db
import fund_sign
import fundraising
import staging

BOTH = {"HOMOLOGACAO": "1", "STAGING": "1"}


def build(folder, **extra):
    return create_app({"TESTING": True, "SECRET_KEY": "x" * 40, "DATABASE": Path(folder) / "t.sqlite3",
                       "APP_DATA_DIR": str(folder), "OWNER_GOOGLE_SUB": "staging-dono", **extra})


class StagingFundraisingTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()

    def counts(self, app):
        with app.app_context():
            db = get_db()
            return (db.execute("SELECT count(*) FROM fund_policy_versions").fetchone()[0],
                    db.execute("SELECT count(*) FROM fund_contract_versions").fetchone()[0])

    def test_both_flags_turn_it_on_once(self):
        with patch.dict(os.environ, BOTH):
            app = build(self.dir)
            with app.app_context():
                db = get_db()
                pol = fundraising.policy(db)
                self.assertTrue(pol["enabled"])
                self.assertTrue(fundraising.is_open(db))
                self.assertEqual(pol["note"], "Ligada na homologação")
                owner = db.execute("SELECT id FROM users WHERE google_sub='staging-dono'").fetchone()["id"]
                self.assertEqual(pol["created_by"], owner)
                self.assertEqual(fundraising._setting(db, staging.FUND_MARK), str(pol["version"]))
                for kind in fund_sign.KINDS:
                    cur = fund_sign.current_version(db, kind)
                    self.assertIsNotNone(cur, kind)
                    self.assertEqual(cur["number"], "1.0")
                    self.assertEqual(cur["body"], fund_sign.normalize(fund_sign.DEFAULT_BODY[kind]))
                    self.assertEqual(cur["legal_reviewed_by"], fund_sign.NO_REVIEW)
                    self.assertTrue(fund_sign.provisional(cur))
                    self.assertEqual(cur["published_by"], owner)
                self.assertGreaterEqual(db.execute("SELECT julianday('now') - julianday(created_at) FROM users WHERE id=?",
                                                   (owner,)).fetchone()[0], 59)
            first = self.counts(app)
            self.assertEqual(first, (1, 2))
            again = build(self.dir)                     # subir de novo no mesmo banco não grava nada
            self.assertEqual(self.counts(again), first)
            with again.app_context():
                db = get_db()
                with db:
                    fundraising.save_version(db, None, dict(fundraising.policy(db), enabled=False), "Desligada pelo dono")
            third = build(self.dir)                     # o dono desligou: o passo não liga de novo
            with third.app_context():
                self.assertFalse(fundraising.policy(get_db())["enabled"])
            self.assertEqual(self.counts(third), (2, 2))

    def test_owner_sees_it_on_and_campaigns_page_answers(self):
        with patch.dict(os.environ, BOTH):
            client = build(self.dir).test_client()
            self.assertEqual(client.get("/campanhas").status_code, 200)
            with client.session_transaction() as s:
                s["_csrf"] = "tok"
            self.assertEqual(client.post("/homologacao/entrar", data={"csrf_token": "tok", "quem": "dono"}).status_code, 303)
            page = client.get("/ademir/arrecadacao/politicas")
            self.assertEqual(page.status_code, 200)
            text = page.get_data(as_text=True)
            self.assertIn("Ligada na homologação", text)
            self.assertIn('name="enabled" value="1" checked', text)
            self.assertEqual(client.get("/ademir/arrecadacao/termos").status_code, 200)

    def test_without_owner_account_the_system_signs(self):
        with patch.dict(os.environ, BOTH):
            app = build(self.dir, OWNER_GOOGLE_SUB="")
            with app.app_context():
                db = get_db()
                pol = fundraising.policy(db)
                self.assertTrue(pol["enabled"])
                self.assertIsNone(pol["created_by"])
                self.assertIsNone(fund_sign.current_version(db, "adesao")["published_by"])

    def test_owner_draft_is_left_alone(self):
        with patch.dict(os.environ, {"HOMOLOGACAO": "", "STAGING": "1"}):
            app = build(self.dir)
        with app.app_context():
            db = get_db()
            owner = dict(db.execute("SELECT * FROM users WHERE google_sub='staging-dono'").fetchone())
            fund_sign.save_draft(db, owner, "adesao", "1.0", fund_sign.DEFAULT_BODY["adesao"] + "\n\n## Extra\nTexto do dono.",
                                 fund_sign.DEFAULT_COMMITMENTS["adesao"], "")
        with patch.dict(os.environ, BOTH):
            app = build(self.dir)
        with app.app_context():
            db = get_db()
            self.assertIsNone(fund_sign.current_version(db, "adesao"))
            self.assertIn("Texto do dono.", fund_sign.draft_version(db, "adesao")["body"])
            self.assertIsNotNone(fund_sign.current_version(db, "campanha"))

    def test_production_and_half_flags_change_nothing(self):
        for env in ({"HOMOLOGACAO": "", "STAGING": ""}, {"HOMOLOGACAO": "1", "STAGING": ""}, {"HOMOLOGACAO": "", "STAGING": "1"}):
            folder = tempfile.mkdtemp()
            with patch.dict(os.environ, env):
                app = build(folder)
            with app.app_context():
                db = get_db()
                self.assertFalse(fundraising.policy(db)["enabled"], env)
                self.assertEqual(fundraising.policy(db)["version"], 0, env)
                self.assertEqual(fundraising._setting(db, "homologacao_datas"), "", env)
            self.assertEqual(self.counts(app), (0, 0), env)


if __name__ == "__main__":
    unittest.main()
