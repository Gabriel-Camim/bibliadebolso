"""Leituras adiantadas no banco remoto: a página leva numa só viagem as leituras que costuma fazer.

O que precisa continuar verdadeiro: o resultado é o mesmo de ler uma a uma; ler depois de gravar enxerga a
gravação; o que uma pessoa pediu nunca aparece para outra; e uma falha de rede numa leitura é tentada de novo.
"""
import re
import sqlite3
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import requests

import turso_db
from test_turso_db import LocalPipeline


class ReadAheadConnection(TestCase):
    def setUp(self):
        folder = self.enterContext(TemporaryDirectory())
        self.transport = LocalPipeline(Path(folder) / "banco.db")
        self.addCleanup(self.transport.close)
        self.post = self.enterContext(patch.object(requests.Session, "post", side_effect=self.transport.post))
        self.conn = turso_db.connect("libsql://leitor.turso.io", "token-somente-do-teste")
        self.addCleanup(self.conn.close)
        self.conn.executescript("CREATE TABLE notas(id INTEGER PRIMARY KEY, dono INTEGER, texto TEXT);"
                                "INSERT INTO notas(dono,texto) VALUES(1,'um'),(1,'dois'),(2,'de outra pessoa');")

    def trips(self, action):
        before = self.post.call_count
        result = action()
        return result, self.post.call_count - before

    def test_planned_reads_travel_together_and_match_one_by_one(self):
        count = ("SELECT count(*) FROM notas WHERE dono=?", (1,))
        texts = ("SELECT texto FROM notas WHERE dono=? ORDER BY id", (1,))
        named = ("SELECT texto FROM notas WHERE id=:n", {"n": 3})
        expected = [self.conn.execute(*count).fetchone()[0], [r["texto"] for r in self.conn.execute(*texts)],
                    self.conn.execute(*named).fetchone()["texto"]]
        self.conn.plan = lambda: [count, texts, named]
        first, cost = self.trips(lambda: self.conn.execute(*count).fetchone()[0])
        self.assertEqual(cost, 1)
        rest, cost = self.trips(lambda: [[r["texto"] for r in self.conn.execute(*texts)],
                                         self.conn.execute(*named).fetchone()["texto"]])
        self.assertEqual(cost, 0)                       # já tinham chegado na primeira viagem
        self.assertEqual([first, *rest], expected)

    def test_an_answer_is_served_only_as_often_as_planned(self):
        count = ("SELECT count(*) FROM notas", ())
        self.conn.plan = lambda: [("SELECT 1", ()), count]
        self.conn.execute("SELECT 1")
        self.assertEqual(self.trips(lambda: self.conn.execute(*count).fetchone()[0]), (3, 0))
        # Quem pergunta de novo (para ver se algo mudou) vai ao banco de verdade.
        self.assertEqual(self.trips(lambda: self.conn.execute(*count).fetchone()[0]), (3, 1))

    def test_a_read_after_a_write_always_sees_the_write(self):
        count = ("SELECT count(*) FROM notas", ())
        texts = ("SELECT texto FROM notas WHERE dono=? ORDER BY id", (2,))
        self.conn.plan = lambda: [("SELECT 1", ()), count, texts]
        self.conn.execute("SELECT 1")
        with self.conn:
            self.conn.execute("INSERT INTO notas(dono,texto) VALUES(2,'nova')")
        self.assertEqual(self.conn.execute(*count).fetchone()[0], 4)
        # O que ainda faltava ler viajou junto com a leitura acima, já depois da gravação.
        rows, cost = self.trips(lambda: [r[0] for r in self.conn.execute(*texts)])
        self.assertEqual((rows, cost), (["de outra pessoa", "nova"], 0))

    def test_reads_inside_a_transaction_never_use_what_came_before(self):
        count = ("SELECT count(*) FROM notas", ())
        self.conn.plan = lambda: [("SELECT 1", ()), count]
        self.conn.execute("SELECT 1")
        self.conn.execute("BEGIN IMMEDIATE")
        self.conn.execute("DELETE FROM notas WHERE dono=2")
        self.assertEqual(self.conn.execute(*count).fetchone()[0], 2)
        self.conn.rollback()
        self.assertEqual(self.conn.execute(*count).fetchone()[0], 3)

    def test_a_wrong_guess_is_ignored_and_a_real_error_still_surfaces(self):
        self.conn.plan = lambda: [("SELECT * FROM tabela_que_nao_existe", ()), ("SELECT count(*) FROM notas", ())]
        self.assertEqual(self.conn.execute("SELECT 1").fetchone()[0], 1)
        self.assertEqual(self.trips(lambda: self.conn.execute("SELECT count(*) FROM notas").fetchone()[0]), (3, 0))
        self.conn.plan = lambda: [("SELECT count(*) FROM notas", ())]
        with self.assertRaises(sqlite3.OperationalError):
            self.conn.execute("SELECT * FROM tabela_que_nao_existe")
        self.assertEqual(self.conn.execute("SELECT count(*) FROM notas").fetchone()[0], 3)   # a conexão segue viva

    def test_a_failed_trip_ahead_falls_back_to_the_plain_read(self):
        real = self.transport.post

        def refuses_big_trips(url, **options):
            if len(options["json"]["requests"]) > 4:           # só a viagem adiantada é grande assim
                raise requests.ConnectionError("o servidor recusou o pacote")
            return real(url, **options)
        self.post.side_effect = refuses_big_trips
        self.conn.plan = lambda: [("SELECT 2", ()), ("SELECT 3", ()), ("SELECT count(*) FROM notas", ())]
        self.assertEqual(self.conn.execute("SELECT 1").fetchone()[0], 1)
        self.assertEqual(self.conn.execute("SELECT count(*) FROM notas").fetchone()[0], 3)
        self.assertIsNone(self.conn.plan)

    def test_only_selects_are_ever_sent_ahead(self):
        self.conn.plan = lambda: [("DELETE FROM notas", ()), ("INSERT INTO notas(dono,texto) VALUES(9,'x')", ())]
        self.conn.execute("SELECT 1")
        self.assertEqual(self.conn.execute("SELECT count(*) FROM notas").fetchone()[0], 3)

    def test_query_many_uses_what_arrived_and_fetches_the_rest_in_one_trip(self):
        count = ("SELECT count(*) FROM notas", ())
        mine = ("SELECT count(*) FROM notas WHERE dono=?", (1,))
        other = ("SELECT count(*) FROM notas WHERE dono=?", (2,))
        self.conn.plan = lambda: [count, mine]
        values, cost = self.trips(lambda: [c.fetchone()[0] for c in self.conn.query_many([count, mine, other])])
        self.assertEqual((values, cost), ([3, 2, 1], 1))
        self.conn.plan = lambda: [count, mine, other]
        self.conn.execute(*count)
        values, cost = self.trips(lambda: [c.fetchone()[0] for c in self.conn.query_many([mine, other])])
        self.assertEqual((values, cost), ([2, 1], 0))

    def test_a_dropped_connection_on_a_read_is_tried_again(self):
        real = self.transport.post
        failures = [requests.ConnectionError("conexão reaproveitada fechada pelo servidor")]

        def flaky(url, **options):
            if failures:
                raise failures.pop()
            return real(url, **options)
        self.post.side_effect = flaky
        self.assertEqual(self.conn.execute("SELECT count(*) FROM notas").fetchone()[0], 3)
        failures.append(requests.ConnectionError("de novo"))
        self.assertEqual([c.fetchone()[0] for c in self.conn.query_many([("SELECT 1", ()), ("SELECT 2", ())])], [1, 2])

    def test_a_write_is_never_sent_twice(self):
        real = self.transport.post
        calls = []

        def broken(url, **options):
            calls.append(options["json"]["requests"])
            if any(op.get("stmt", {}).get("sql", "").startswith("INSERT") for op in options["json"]["requests"]):
                raise requests.ConnectionError("caiu no meio da gravação")
            return real(url, **options)
        self.post.side_effect = broken
        with self.assertRaises(sqlite3.OperationalError):
            self.conn.execute_atomic("INSERT INTO notas(dono,texto) VALUES(?,?)", (5, "talvez gravada"))
        inserts = [ops for ops in calls if any(op.get("stmt", {}).get("sql", "").startswith("INSERT") for op in ops)]
        self.assertEqual(len(inserts), 1)

    def test_a_timeout_is_not_waited_twice(self):
        self.post.side_effect = requests.ReadTimeout("o banco não respondeu")
        with self.assertRaises(sqlite3.OperationalError):
            self.conn.execute("SELECT 1")
        self.assertEqual(self.post.side_effect.__class__, requests.ReadTimeout)

    def test_many_rows_are_written_in_blocks_not_one_trip_each(self):
        rows = [(7, f"linha {n}") for n in range(450)]
        with self.conn:
            result, cost = self.trips(lambda: self.conn.executemany("INSERT INTO notas(dono,texto) VALUES(?,?)", rows))
        self.assertEqual(result.rowcount, 450)
        self.assertLessEqual(cost, 4)                   # abrir a transação + 3 blocos de até 200
        self.assertEqual(self.conn.execute("SELECT count(*) FROM notas WHERE dono=7").fetchone()[0], 450)


class ReadAheadPages(TestCase):
    """As páginas de verdade, sobre o transporte de ensaio: menos viagens e exatamente o mesmo HTML."""
    def build(self, folder, **config):
        import accounts
        import core
        import journey
        from app import create_app
        accounts._user_cache.clear()
        journey._summary_cache.clear()
        core._read_plans.clear()
        self.addCleanup(core._read_plans.clear)
        self.addCleanup(core._flusher.update, app=None)
        self.addCleanup(core._deferred.clear)
        self.addCleanup(core._visits.clear)
        return create_app(dict(SECRET_KEY="somente-para-o-ensaio", DATABASE_BACKEND="turso",
                               TURSO_DATABASE_URL="libsql://leitor.turso.io", TURSO_AUTH_TOKEN="token-de-ensaio",
                               PUBLIC_BASE_URL="http://localhost", PTAX_AUTO=False, APP_DATA_DIR=folder, **config))

    def setUp(self):
        self.folder = self.enterContext(TemporaryDirectory())
        self.transport = LocalPipeline(Path(self.folder) / "site.db")
        self.addCleanup(self.transport.close)
        self.post = self.enterContext(patch.object(requests.Session, "post", side_effect=self.transport.post))

    def signup(self, app, name):
        client = app.test_client()
        with client.session_transaction() as session:
            session.update(_csrf="formulario", cookie_choice="preferences", tutorial_seen=True)
        made = client.post("/auth/senha/cadastro", data=dict(username=name, email=f"{name}@example.test", csrf_token="formulario",
                           password="uma-senha-de-teste", phone=f"(11) 98765-43{len(name):02d}", accept_policies="yes"))
        self.assertEqual(made.status_code, 303)
        return client

    PAGES = ("/jornada", "/jornada/conquistas", "/oracao", "/conta", "/conta/plano", "/caderno", "/memorizar",
             "/trilhas/paz-para-a-mente", "/trilhas/paz-para-a-mente/dia/1", "/biblia/PSA/23", "/doacoes", "/praticar", "/biblioteca")

    @staticmethod
    def same(body):
        body = re.sub(rb'nonce="[^"]+"', b"", body)                     # muda a cada página, de propósito
        return re.sub(rb"(sig|token|t)=[A-Za-z0-9._%-]{20,}", b"", body)  # assinaturas com a hora de emissão

    def test_repeat_visits_cost_few_trips_and_render_the_same_page(self):
        import core
        app = self.build(self.folder)
        reader = self.signup(app, "leitora")
        for path in self.PAGES:
            self.assertEqual(reader.get(path).status_code, 200, path)   # primeira visita: a página ensina o que lê
        ahead, costs = {}, {}
        for path in self.PAGES:
            before = self.post.call_count
            ahead[path] = self.same(reader.get(path).get_data())
            costs[path] = self.post.call_count - before
        app.config["READ_AHEAD"] = False
        core._read_plans.clear()
        for path in self.PAGES:
            before = self.post.call_count
            plain = self.same(reader.get(path).get_data())
            self.assertEqual(ahead[path], plain, f"{path}: o HTML mudou com as leituras adiantadas")
            self.assertLessEqual(costs[path], 3, f"{path}: {costs[path]} idas ao banco")
            self.assertLessEqual(costs[path], self.post.call_count - before, path)
        self.assertLessEqual(sum(costs.values()), len(self.PAGES) + 3)

    def test_what_one_reader_asked_never_reaches_another(self):
        app = self.build(self.folder)
        ana, bia = self.signup(app, "anaclara"), self.signup(app, "beatriz")
        for _ in range(2):
            self.assertIn("anaclara", ana.get("/conta").get_data(as_text=True))
        page = bia.get("/conta").get_data(as_text=True)         # usa o plano aprendido com a outra conta
        self.assertIn("beatriz", page)
        self.assertNotIn("anaclara", page)
        before = self.post.call_count
        self.assertIn("beatriz", bia.get("/conta").get_data(as_text=True))
        self.assertLessEqual(self.post.call_count - before, 2)

    def test_forms_and_other_methods_never_read_ahead(self):
        import core
        app = self.build(self.folder)
        reader = self.signup(app, "leitora")
        reader.get("/conta")
        reader.post("/cookies", data=dict(choice="essential", csrf_token="formulario"))
        self.assertTrue(all(key[0] != "cookies" for key in core._read_plans))
        self.assertTrue(all(isinstance(key[1], bool) for key in core._read_plans))
