"""Arrecadação, etapa 2: políticas versionadas no /ademir, chave do módulo, "Parar tudo" e as permissões novas da equipe.

Nada aqui fala com a Stripe: nesta etapa só existem a configuração e a tela do dono.
"""
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from werkzeug.datastructures import MultiDict

import fundraising as fr
import staff
from app import create_app
from core import get_db
from test_staff_permissions import StaffBase

URL = "/ademir/arrecadacao/politicas"


def form_of(pol, **changes):
    """O formulário inteiro, como a tela manda, a partir de uma política; changes troca campos (None tira o campo)."""
    data = MultiDict([("csrf_token", "tok"), ("base", str(pol["version"]))])
    for key, label, kind, *_ in fr.FIELDS:
        if kind == "bool":
            if pol[key]:
                data.add(key, "1")
        elif kind == "methods":
            for m in pol[key]:
                data.add(key, m)
        else:
            data.add(key, fr.show_input(key, pol[key]))
    for key, name, on, note, locked in fr.CATEGORIES:
        item = pol["categories"][key]
        if item["on"] and not locked:
            data.add("cat_" + key, "1")
        if not locked:
            data.add("catfee_" + key, fr.pct(item["fee_bps"]))
    for key, value in changes.items():
        data.poplist(key)
        if value is not None:
            for v in (value if isinstance(value, list) else [value]):
                data.add(key, v)
    return data


class PolicyTest(TestCase):
    def setUp(self):
        directory = Path(self.enterContext(TemporaryDirectory()))
        self.app = create_app(dict(TESTING=True, SECRET_KEY="somente-no-teste", DATABASE=directory / "t.sqlite3",
                                   APP_DATA_DIR=str(directory), OWNER_GOOGLE_SUB="dono"))
        with self.app.app_context():
            db = get_db()
            with db:
                db.execute("INSERT INTO users(google_sub,email,name,phone_e164) VALUES('dono','d@example.invalid','Gabriel Dono','+5511987654321')")
                db.execute("INSERT INTO users(google_sub,email,name,phone_e164) VALUES('ana','a@example.invalid','Ana Silva','+5511987654322')")
        self.owner, self.ana, self.guest = (self.client(uid) for uid in (1, 2, None))

    def client(self, uid):
        c = self.app.test_client()
        with c.session_transaction() as s:
            s["_csrf"] = "tok"
            if uid:
                s["user_id"] = uid
        return c

    def pol(self):
        with self.app.app_context():
            return fr.policy(get_db())

    def versions(self):
        with self.app.app_context():
            return [dict(r) for r in get_db().execute("SELECT * FROM fund_policy_versions ORDER BY id")]

    def save(self, note="Taxa do lançamento", client=None, **changes):
        return (client or self.owner).post(URL, data=form_of(self.pol(), acao="salvar", note=note, **changes))

    def live(self, **changes):
        r = self.owner.post(URL, data=form_of(self.pol(), acao="previa", formato="json", **changes))
        self.assertEqual(r.status_code, 200)
        return r.get_json()

    # ── nasce desligado
    def test_starts_off_and_without_fee(self):
        with self.app.app_context():
            db = get_db()
            pol = fr.policy(db)
            self.assertEqual(pol["version"], 0)
            self.assertFalse(pol["enabled"])
            self.assertIsNone(pol["fee_bps"])
            self.assertFalse(fr.is_open(db))
            self.assertFalse(fr.accepting(db))
            self.assertIsNone(fr.stopped(db))
            self.assertIsNone(fr.policy_version(db, 1))
            self.assertIsNone(fr.policy_version(db, 0))
        page = self.owner.get(URL).get_data(as_text=True)
        self.assertIn("Arrecadação desligada", page)
        self.assertIn("Nenhuma versão salva", page)
        self.assertIn("Salvar versão 1", page)
        self.assertIn('aria-current="page">Arrecadação</a>', page)        # entra no menu do /ademir
        self.assertIn("fund_admin.css", page)
        self.assertIn("admin_panels.css", page)

    def test_cannot_turn_on_without_fee(self):
        r = self.save(enabled="1")
        self.assertEqual(r.status_code, 422)
        self.assertIn("Defina a taxa padrão antes de ligar a arrecadação.", r.get_data(as_text=True))
        self.assertEqual(self.versions(), [])
        # um corpo gravado como ligado mas sem taxa (gravação manual ou antiga) continua fechado
        with self.app.app_context():
            db = get_db()
            self.assertFalse(fr.is_open(db, dict(fr.defaults(), enabled=True)))

    def test_turns_on_with_fee(self):
        self.assertEqual(self.save(enabled="1", fee_bps="2,5").status_code, 303)
        with self.app.app_context():
            db = get_db()
            self.assertTrue(fr.is_open(db))
            self.assertTrue(fr.accepting(db))
        self.assertIn("Arrecadação ligada para igrejas convidadas.", self.owner.get(URL).get_data(as_text=True))

    # ── taxa que consome a contribuição mínima
    def test_refuses_fee_that_takes_the_whole_minimum(self):
        r = self.save(fee_bps="2", fee_fixed_cents="5,00")          # R$ 0,10 + R$ 5,00 numa contribuição mínima de R$ 5,00
        self.assertEqual(r.status_code, 422)
        self.assertIn("a contribuição mínima de R$ 5,00 ficaria inteira com o site", r.get_data(as_text=True))
        r = self.save(fee_bps="30", fee_fixed_cents="0,50", gift_min_cents="1,00", presets="20, 50")   # 0,80 + tarifa 0,43 > 1,00
        self.assertEqual(r.status_code, 422)
        self.assertIn("a igreja não receberia nada", r.get_data(as_text=True))
        r = self.save(fee_bps="2", fee_fixed_cents="4,00", catfee_missoes="30")      # a taxa da categoria também conta
        self.assertEqual(r.status_code, 422)
        self.assertIn("Com esta taxa de Missões", r.get_data(as_text=True))
        self.assertEqual(self.versions(), [])
        self.assertEqual(self.save(fee_bps="2").status_code, 303)
        self.assertEqual(len(self.versions()), 1)
        # o teto limita a taxa: com teto de R$ 0,05 a contribuição mínima não fica inteira com o site
        with self.app.app_context():
            pol = dict(fr.defaults(), fee_bps=3000, fee_fixed_cents=1000, fee_cap_cents=50)
            self.assertEqual(fr.fee_of(500, pol), 50)
            self.assertEqual(fr.fee_of(100, dict(pol, fee_cap_cents=None)), 100)        # nunca passa do valor

    def test_cross_checks(self):
        data = self.live(fee_bps="2", cap_90d_cents="20.000,00")
        self.assertEqual(data["rows"]["r-cap_90d_cents"]["err"],
                         "O teto de 90 dias (R$ 20.000) ficou menor que a meta máxima da primeira campanha (R$ 30.000). "
                         "Aumente o teto ou reduza a meta.")
        self.assertEqual(data["rows"]["r-cap_90d_cents"]["was"], "Alterado: era R$ 60.000,00")
        self.assertFalse(data["can_save"])
        self.assertIn({"row": "r-cap_90d_cents", "name": "Teto recebido nos primeiros 90 dias da igreja"}, data["bad_rows"])
        self.assertIn({"text": "Teto dos primeiros 90 dias: R$ 60.000,00 → R$ 20.000,00", "bad": True}, data["changes"])
        checks = {"gift_max_cents": dict(gift_max_cents="4,00"), "presets": dict(presets="20, 50, 9.000"),
                  "methods": dict(methods=None), "duration_max_days": dict(duration_min_days="60", duration_max_days="30"),
                  "fee_bps": dict(fee_bps="abc"), "categories": {"cat_" + k: None for k, *_ in fr.CATEGORIES},
                  "prohibited": dict(prohibited="  "), "story_min": dict(story_min="10")}
        for key, change in checks.items():
            with self.subTest(key=key):
                errors = self.live(**change)["errors"]
                self.assertIn(key, errors)

    # ── versões
    def test_each_save_creates_a_version_with_who_when_and_why(self):
        before = int(time.time())
        self.assertEqual(self.save(note="Taxa do lançamento", fee_bps="2,5").status_code, 303)
        self.assertEqual(self.save(note="Taxa menor em fevereiro", fee_bps="2").status_code, 303)
        rows = self.versions()
        self.assertEqual([r["id"] for r in rows], [1, 2])
        self.assertEqual([r["note"] for r in rows], ["Taxa do lançamento", "Taxa menor em fevereiro"])
        self.assertTrue(all(r["created_by"] == 1 and r["created"] >= before for r in rows))
        with self.app.app_context():
            db = get_db()
            self.assertEqual(fr.policy(db)["version"], 2)
            self.assertEqual(fr.policy(db)["fee_bps"], 200)
            self.assertEqual(fr.policy_version(db, 1)["fee_bps"], 250)       # a versão antiga não muda
            self.assertEqual(fr.policy_version(db, 2)["fee_bps"], 200)
            import json
            body = json.loads(rows[0]["body_json"])
            self.assertEqual(set(body), set(fr.FIELD) | {"categories"})      # cada versão guarda a política inteira
            self.assertEqual(db.execute("SELECT count(*) AS n FROM fund_audit WHERE action='politica_versao'").fetchone()["n"], 2)
        page = self.owner.get(URL).get_data(as_text=True)
        self.assertIn("Em vigor: <b>versão 2</b>, salva por você", page)
        self.assertIn("Taxa menor em fevereiro", page)
        self.assertIn("comparar com a 1", page)
        cmp = self.owner.get(URL + "?comparar=2").get_data(as_text=True)
        self.assertIn("Versão 2 comparada com a 1", cmp)
        self.assertIn("Taxa padrão: 2,50% → 2,00%", cmp)

    def test_note_is_required_and_nothing_changes_without_a_change(self):
        r = self.save(note="", fee_bps="2")
        self.assertEqual(r.status_code, 422)
        self.assertIn("Escreva o que mudou e por quê", r.get_data(as_text=True))
        self.assertEqual(self.save(note="ok", fee_bps="2").status_code, 422)          # curto demais
        self.assertEqual(self.versions(), [])
        self.assertEqual(self.save(fee_bps="2").status_code, 303)
        r = self.save(note="Salvando de novo")
        self.assertEqual(r.status_code, 422)
        self.assertIn("Nada mudou em relação à versão em vigor.", r.get_data(as_text=True))
        self.assertEqual(len(self.versions()), 1)

    def test_stale_screen_does_not_overwrite_a_newer_version(self):
        old = form_of(self.pol(), acao="salvar", note="Primeira tela aberta", fee_bps="3")
        self.assertEqual(self.save(fee_bps="2").status_code, 303)
        r = self.owner.post(URL, data=old)
        self.assertEqual(r.status_code, 422)
        self.assertIn("Outra gravação entrou enquanto você editava", r.get_data(as_text=True))
        self.assertEqual(self.pol()["fee_bps"], 200)

    def test_two_saves_from_the_same_base_only_one_wins(self):
        # As duas abas leram a mesma versão em vigor; a segunda gravação não pode passar pela conferência.
        with self.app.app_context():
            db = get_db()
            base = fr.policy(db)["version"]
            draft = dict(fr.policy(db), fee_bps=300)
            with db:
                first = fr.save_version(db, None, draft, "Primeira aba", base=base)
            with db:
                second = fr.save_version(db, None, dict(draft, fee_bps=400), "Segunda aba", base=base)
        self.assertEqual(first, base + 1)
        self.assertIsNone(second)
        self.assertEqual([v["note"] for v in self.versions()], ["Primeira aba"])

    def test_preview_shows_effect_in_reais_and_the_previous_value(self):
        self.assertEqual(self.save(fee_bps="2,5").status_code, 303)
        data = self.live(fee_bps="2")
        self.assertEqual(data["rows"]["r-fee_bps"]["was"], "Alterado: era 2,50%")
        self.assertEqual(data["changes"], [{"text": "Taxa padrão: 2,50% → 2,00%", "bad": False}])
        self.assertTrue(data["can_save"])
        # R$ 5,00 no cartão: taxa R$ 0,10, tarifa estimada R$ 0,59 (3,99% + R$ 0,39), chega R$ 4,31 (era R$ 4,28)
        for text in ("R$ 0,10", "R$ 0,59", "R$ 4,31", "era R$ 4,28", "R$ 469,66", "era R$ 467,16"):
            self.assertIn(text, data["preview"])
        self.assertIn("R$ 93,62", data["sim"])
        self.assertIn("recebe R$ 0,50 a mais", data["sim"])
        pix = self.owner.post(URL, data=form_of(self.pol(), acao="previa", formato="json", sim_method="pix")).get_json()
        self.assertIn("sem estimativa", pix["sim"])
        # sem script: o mesmo pelo botão "Ver o que muda"
        page = self.owner.post(URL, data=form_of(self.pol(), acao="previa", fee_bps="2")).get_data(as_text=True)
        self.assertIn("1 mudança não salva", page)
        self.assertIn("Alterado: era 2,50%", page)
        self.assertEqual(len(self.versions()), 1)                 # prévia não grava

    # ── Parar tudo
    def test_stop_everything_is_recorded_and_read(self):
        self.assertEqual(self.save(enabled="1", fee_bps="2").status_code, 303)
        bad = self.owner.post(URL, data={"csrf_token": "tok", "acao": "parar", "reason": "Fraude com cartões", "confirm": "sim"})
        self.assertEqual(bad.status_code, 422)
        self.assertIn("Digite SUSPENDER para confirmar.", bad.get_data(as_text=True))
        short = self.owner.post(URL, data={"csrf_token": "tok", "acao": "parar", "reason": "fraude", "confirm": "SUSPENDER"})
        self.assertEqual(short.status_code, 422)
        with self.app.app_context():
            self.assertIsNone(fr.stopped(get_db()))
        r = self.owner.post(URL, data={"csrf_token": "tok", "acao": "parar", "reason": "Suspeita de fraude com cartões em várias campanhas.",
                                       "confirm": "suspender"})
        self.assertEqual(r.status_code, 303)
        with self.app.app_context():
            db = get_db()
            stop = fr.stopped(db)
            self.assertEqual(stop["by"], 1)
            self.assertEqual(stop["reason"], "Suspeita de fraude com cartões em várias campanhas.")
            self.assertTrue(fr.is_open(db))              # o módulo continua ligado; só as contribuições param
            self.assertFalse(fr.accepting(db))
            self.assertEqual(fr.policy(db)["version"], 1)  # vale na hora, sem versão nova
        page = self.owner.get(URL).get_data(as_text=True)
        self.assertIn("Contribuições suspensas em todo o site desde", page)
        self.assertIn("Retomar as contribuições", page)
        self.assertEqual(self.owner.post(URL, data={"csrf_token": "tok", "acao": "retomar"}).status_code, 303)
        with self.app.app_context():
            db = get_db()
            self.assertIsNone(fr.stopped(db))
            self.assertTrue(fr.accepting(db))
            actions = [r["action"] for r in db.execute("SELECT action FROM fund_audit ORDER BY id")]
            self.assertEqual(actions, ["politica_versao", "parar_tudo", "retomar"])

    def test_stop_box_opens_without_script(self):
        page = self.owner.get(URL + "?parar=1").get_data(as_text=True)
        self.assertIn('id="parar" data-stop-box', page)        # sem o atributo hidden
        self.assertIn('id="parar" hidden', self.owner.get(URL).get_data(as_text=True))

    # ── acesso
    def test_only_the_site_owner(self):
        self.assertIn("/entrar", self.guest.get(URL).headers.get("Location", ""))
        self.assertEqual(self.ana.get(URL).status_code, 403)
        self.assertEqual(self.save(client=self.ana, fee_bps="2").status_code, 403)
        self.assertEqual(self.ana.post(URL, data={"csrf_token": "tok", "acao": "parar", "reason": "x" * 20, "confirm": "SUSPENDER"}).status_code, 403)
        self.assertEqual(self.ana.get("/ademir/arrecadacao").status_code, 403)
        self.assertEqual(self.owner.get(URL).status_code, 200)
        self.assertTrue(self.owner.get("/ademir/arrecadacao").headers["Location"].endswith(URL))
        with self.app.app_context():
            self.assertIsNone(fr.stopped(get_db()))
        self.assertEqual(self.versions(), [])

    def test_parsers(self):
        self.assertEqual(fr.parse_money("5.000,00"), 500000)
        self.assertEqual(fr.parse_money("R$ 5"), 500)
        self.assertEqual(fr.parse_money("25.000"), 2500000)
        self.assertEqual(fr.parse_money("2,5"), 250)
        self.assertEqual(fr.parse_money(""), "")
        self.assertIsNone(fr.parse_money("dez"))
        self.assertEqual(fr.parse_pct("2,5%"), 250)
        self.assertEqual(fr.parse_pct("30"), 3000)
        self.assertIsNone(fr.parse_pct("2,555"))
        self.assertEqual(fr.money(2000000, short=True), "R$ 20.000")


class MoneyPermissionsTest(StaffBase):
    """'arrecadacao' e 'tesouraria': o 'mod' antigo não ganha, o responsável tem, e só o responsável dá."""

    def user(self, sub):
        return get_db().execute("SELECT * FROM users WHERE google_sub=?", (sub,)).fetchone()

    def test_old_mod_does_not_get_money_permissions(self):
        with self.app.app_context():
            db = get_db()
            davi, ana = self.user("davi"), self.user("ana")
            for perm in ("arrecadacao", "tesouraria"):
                self.assertFalse(staff.can(db, self.gid, davi, perm))
                self.assertTrue(staff.can(db, self.gid, ana, perm))
                self.assertNotIn(davi["id"], staff.holders(db, self.gid, perm))
                self.assertIn(ana["id"], staff.holders(db, self.gid, perm))
            self.assertTrue(staff.can(db, self.gid, davi, "moderar"))        # o resto que ele podia continua
            self.assertIn(davi["id"], staff.holders(db, self.gid, "moderar"))

    def test_treasury_preset_and_administration_without_money(self):
        with self.app.app_context():
            db = get_db()
            roles = {r["name"]: set(r["keys"]) for r in staff.roles(db, self.gid)}
            self.assertEqual(roles["Tesouraria"], {"arrecadacao", "tesouraria"})
            self.assertFalse(roles["Administração"] & staff.MONEY)
            with db:
                other = db.execute("INSERT INTO groups(kind,slug,name,about,owner_id,created,privacy,invite_code) "
                                   "VALUES('comunidade','celula-x','Célula','',2,0,'publica','abcx')").lastrowid
            self.assertNotIn("Tesouraria", {r["name"] for r in staff.roles(db, other)})     # só igreja arrecada
            self.assertFalse(set(staff.offered(db, other)) & staff.MONEY)

    def test_only_the_responsible_gives_money_permissions(self):
        self.give(3, ["equipe", "tesouraria", "chat"], "Gerente")          # beto gere a equipe e até tem tesouraria
        r = self.post("beto", self.url + "/equipe/papeis", acao="papel_criar", nome="Caixa", perm="tesouraria")
        self.assertEqual(r.status_code, 403)
        self.assertIsNone(self.one("SELECT 1 FROM staff_roles WHERE group_id=? AND name='Caixa'", (self.gid,)))
        self.assertEqual(self.post("ana", self.url + "/equipe/papeis", acao="papel_criar", nome="Caixa", perm="tesouraria").status_code, 303)
        self.assertEqual(self.one("SELECT perms FROM staff_roles WHERE group_id=? AND name='Caixa'", (self.gid,))["perms"], "tesouraria")
        page = self.page("ana", self.url + "/equipe/papeis")
        self.assertIn("Tesouraria", page)
        self.assertIn('value="arrecadacao"', page)
