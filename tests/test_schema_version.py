"""Versão do banco: o esquema não pode mudar sem subir SCHEMA_VERSION.

initialize_database pula todas as migrações quando o banco já registrou a
versão atual. Se uma coluna nova entra sem subir a versão, o site principal
nunca a cria e quebra (foi o que aconteceu com reserved_at na loja).
"""
import hashlib
import sqlite3
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import app as app_module
from app import create_app

FINGERPRINT_FILE = Path(__file__).with_name("schema_fingerprint.txt")
ORDER_COLUMNS_ADDED_AFTER_17 = ("expired_at", "refunds_seen", "reserved_at", "eta_prep", "eta_min", "eta_max")


def schema_fingerprint(path):
    rows = sqlite3.connect(path).execute(
        "SELECT type, name, sql FROM sqlite_master WHERE sql IS NOT NULL AND name NOT LIKE 'sqlite_%' ORDER BY type, name"
    ).fetchall()
    text = "\n".join(" ".join((kind, name, " ".join(sql.split()))) for kind, name, sql in rows)
    return hashlib.sha256(text.encode()).hexdigest()


def make_app(path):
    return create_app(dict(TESTING=True, SECRET_KEY="somente-no-teste", DATABASE=path))


class SchemaVersionTest(TestCase):
    def test_schema_change_requires_new_version(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "t.sqlite3"
            make_app(path)
            current = schema_fingerprint(path)
        version, recorded = FINGERPRINT_FILE.read_text().split()
        version = int(version)
        if current == recorded:
            self.assertEqual(version, app_module.SCHEMA_VERSION,
                             "Atualize a versão em tests/schema_fingerprint.txt para o SCHEMA_VERSION atual.")
            return
        self.assertNotEqual(
            version, app_module.SCHEMA_VERSION,
            "O esquema do banco mudou mas SCHEMA_VERSION não subiu: o site principal pularia a migração. "
            "Suba SCHEMA_VERSION em app.py e atualize tests/schema_fingerprint.txt.")
        self.fail(f"Esquema novo na versão {app_module.SCHEMA_VERSION}: grave "
                  f"'{app_module.SCHEMA_VERSION} {current}' em tests/schema_fingerprint.txt.")

    def test_database_from_previous_version_gets_new_order_columns(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "t.sqlite3"
            make_app(path)
            db = sqlite3.connect(path)
            # Simula o banco do site principal: versão antiga registrada e
            # as colunas novas de pedidos ainda inexistentes.
            for column in ORDER_COLUMNS_ADDED_AFTER_17:
                db.execute(f"ALTER TABLE shop_orders DROP COLUMN {column}")
            db.execute("DELETE FROM site_schema_versions")
            db.executemany("INSERT INTO site_schema_versions(version) VALUES(?)", [(16,), (17,), (18,)])
            db.commit()
            db.close()
            make_app(path)
            db = sqlite3.connect(path)
            columns = {row[1] for row in db.execute("PRAGMA table_info(shop_orders)")}
            versions = {row[0] for row in db.execute("SELECT version FROM site_schema_versions")}
            db.close()
        for column in ORDER_COLUMNS_ADDED_AFTER_17:
            self.assertIn(column, columns)
        self.assertIn(app_module.SCHEMA_VERSION, versions)
