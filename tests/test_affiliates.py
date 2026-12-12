"""Cupons e afiliados: desconto no checkout, atribuição, comissões e pagamento."""
import hashlib
import hmac
import json
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import affiliates
import billing
from app import create_app
from core import get_db


class AffiliateTest(TestCase):
    def setUp(self):
        directory = self.enterContext(TemporaryDirectory())
        self.app = create_app(dict(TESTING=True, SECRET_KEY="somente-no-teste", DATABASE=Path(directory) / "t.sqlite3",
                                   STRIPE_SECRET_KEY="sk_test_exemplo", STRIPE_WEBHOOK_SECRET="seg-local",
                                   PUBLIC_BASE_URL="http://127.0.0.1:5050", OWNER_GOOGLE_SUB="dono"))
        with self.app.app_context():
            db = get_db()
            with db:
                for sub, name in (("dono", "Dono"), ("af", "Maria Souza"), ("cli", "Cliente")):
                    db.execute("INSERT INTO users(google_sub,email,name,phone_e164) VALUES(?,?,?,'+5511987654321')",
                               (sub, sub + "@example.invalid", name))
                db.execute("UPDATE billing_offer SET published=1, price_cents=3000, revision=2")
        self.owner, self.partner, self.buyer = (self.client_for(i) for i in (1, 2, 3))
        self.reply = {}

        def fake_stripe(path, fields=None, **kwargs):
            # Um cupom que ainda não existe na Stripe responde com erro ao ser consultado.
            if path.startswith("coupons/") and fields is None:
                raise billing.StripeUnavailable
            return self.reply
        self.stripe = self.enterContext(patch("billing._stripe", side_effect=fake_stripe))

    def client_for(self, user_id):
        client = self.app.test_client()
        with client.session_transaction() as s:
            s["user_id"] = user_id
            s["_csrf"] = f"csrf-{user_id}"
        return client

    def post(self, client, path, **fields):
        with client.session_transaction() as s:
            fields["csrf_token"] = s["_csrf"]
        return client.post(path, data=fields)

    def query(self, sql, *args):
        with self.app.app_context():
            return [tuple(r) for r in get_db().execute(sql, args)]

    def join(self):
        self.post(self.partner, "/afiliados", accept="on")
        return self.query("SELECT code FROM affiliates")[0][0]

    def webhook(self, event_id, kind, obj):
        stamp = str(int(time.time()))
        body = json.dumps({"id": event_id, "type": kind, "created": int(stamp), "livemode": False,
                           "data": {"object": obj}}).encode()
        sig = hmac.new(b"seg-local", stamp.encode() + b"." + body, hashlib.sha256).hexdigest()
        return self.buyer.post("/webhooks/stripe", data=body, content_type="application/json",
                               headers={"Stripe-Signature": f"t={stamp},v1={sig}"}).status_code

    def test_joining_creates_link_and_welcome_coupon(self):
        self.assertEqual(self.partner.get("/afiliados").status_code, 200)
        self.assertEqual(self.post(self.partner, "/afiliados").status_code, 303)  # sem aceitar as regras
        self.assertEqual(self.query("SELECT count(*) FROM affiliates"), [(0,)])
        code = self.join()
        self.assertTrue(code.startswith("MARIA"))
        self.assertEqual(self.query("SELECT percent_off, duration, synced_test FROM coupons WHERE code=?", code), [(10, "once", 1)])
        self.assertIn(f"/r/{code}", self.partner.get("/afiliados").get_data(as_text=True))
        self.post(self.partner, "/afiliados", pix_key="maria@pix.example")
        self.assertEqual(self.query("SELECT pix_key FROM affiliates"), [("maria@pix.example",)])

    def test_link_attributes_signup_once_and_applies_coupon(self):
        code = self.join()
        self.assertEqual(self.buyer.get(f"/r/{code}").status_code, 303)
        self.assertEqual(self.query("SELECT clicks FROM affiliates"), [(1,)])
        page = self.buyer.get("/assinatura").get_data(as_text=True)
        self.assertIn(f"Cupom {code}", page)
        self.assertIn("27,00", page)
        self.assertEqual(self.query("SELECT user_id FROM affiliate_referrals"), [(3,)])
        # Quem indica a si mesmo não ganha vínculo nem pode usar o próprio cupom.
        self.partner.get(f"/r/{code}")
        self.partner.get("/")
        self.assertEqual(self.query("SELECT count(*) FROM affiliate_referrals"), [(1,)])
        self.post(self.partner, "/cupom/aplicar", code=code)
        self.assertNotIn(f"Cupom {code}", self.partner.get("/assinatura").get_data(as_text=True))
        with self.partner.session_transaction() as s:
            self.assertNotIn("coupon", s)  # o cupom inválido é esquecido ao abrir a oferta

    def test_checkout_sends_coupon_to_stripe_and_counts_use_on_completion(self):
        code = self.join()
        self.buyer.get(f"/r/{code}")
        self.reply = {"id": "cs_1", "status": "open", "url": "https://example.invalid/pay"}
        form = dict(revision="2", offer_mode="test")
        self.assertEqual(self.post(self.buyer, "/checkout", **form).status_code, 303)
        fields = self.stripe.call_args.args[1]
        self.assertEqual(fields["discounts[0][coupon]"], code)
        order = fields["client_reference_id"]
        self.assertEqual(self.query("SELECT code, affiliate_id FROM coupon_redemptions"), [(code, 1)])
        completed = {"id": "cs_1", "customer": "cus_1", "subscription": "sub_1", "metadata": {"order": order}}
        self.assertEqual(self.webhook("e1", "checkout.session.completed", completed), 204)
        self.assertEqual(self.webhook("e1b", "checkout.session.completed", completed), 204)
        self.assertEqual(self.query("SELECT uses FROM coupons WHERE code=?", code), [(1,)])

        invoice = {"id": "in_1", "amount_paid": 2700, "status": "paid", "currency": "brl", "customer": "cus_1",
                   "parent": {"type": "subscription_details", "subscription_details": {
                       "subscription": "sub_1", "metadata": {"order": order}}},
                   "lines": {"data": [{"parent": {"type": "subscription_item_details"},
                                       "period": {"end": int(time.time()) + 30 * 86400}}]}}
        self.assertEqual(self.webhook("e2", "invoice.paid", invoice), 204)
        self.assertEqual(self.webhook("e2", "invoice.paid", invoice), 204)  # reentrega
        self.assertEqual(self.query("SELECT id, amount_cents FROM affiliate_commissions"), [("invoice/in_1", 540)])
        # Um reembolso total devolve a comissão correspondente.
        with self.app.app_context():
            db = get_db()
            with db:
                affiliates.on_adjustment(db, order, "re_1", -2700, "succeeded", int(time.time()))
                affiliates.on_adjustment(db, order, "re_1", -2700, "succeeded", int(time.time()))
        self.assertEqual(self.query("SELECT sum(amount_cents) FROM affiliate_commissions"), [(0,)])

    def test_coupon_limits_and_admin_management(self):
        self.assertEqual(self.post(self.buyer, "/ademir/cupons", code="X").status_code, 403)
        ok = self.post(self.owner, "/ademir/cupons", code="bem-vindo10", percent="10", duration="once", max_uses="1")
        self.assertEqual(ok.status_code, 303)
        self.assertEqual(self.query("SELECT code, max_uses, synced_test FROM coupons"), [("BEMVINDO10", 1, 1)])
        self.assertEqual(self.stripe.call_args_list[-1].args[1]["max_redemptions"], 1)
        for bad in (dict(code="AB", percent="10"), dict(code="OKAY", percent="0"), dict(code="OKAY", percent="101"),
                    dict(code="BEMVINDO10", percent="5")):
            self.post(self.owner, "/ademir/cupons", duration="once", **bad)
        self.assertEqual(self.query("SELECT count(*) FROM coupons"), [(1,)])
        self.post(self.buyer, "/cupom/aplicar", code="bemvindo10")
        self.assertIn("BEMVINDO10", self.buyer.get("/assinatura").get_data(as_text=True))
        with self.app.app_context():
            db = get_db()
            with db:
                db.execute("UPDATE coupons SET uses=1")
        self.assertFalse(affiliates.validate(dict(self._coupon()))[0])
        self.assertNotIn("Cupom BEMVINDO10", self.buyer.get("/assinatura").get_data(as_text=True))
        self.post(self.owner, "/ademir/cupons/BEMVINDO10/alternar")
        self.assertEqual(self.query("SELECT active FROM coupons"), [(0,)])

    def _coupon(self):
        with self.app.app_context():
            return get_db().execute("SELECT * FROM coupons").fetchone()

    def test_unsynced_or_unknown_coupon_is_refused(self):
        self.post(self.owner, "/ademir/cupons", code="NOVO20", percent="20", duration="forever")
        with self.app.app_context():
            db = get_db()
            with db:
                db.execute("UPDATE coupons SET synced_test=0")
        self.post(self.buyer, "/cupom/aplicar", code="NOVO20")
        self.post(self.buyer, "/cupom/aplicar", code="NAOEXISTE")
        with self.buyer.session_transaction() as s:
            self.assertNotIn("coupon", s)

    def test_payout_requires_owner_and_minimum_balance(self):
        code = self.join()
        with self.app.app_context():
            db = get_db()
            with db:
                db.execute("INSERT INTO affiliate_commissions VALUES('a',1,'o',3000,1,NULL)")
        self.assertEqual(self.post(self.partner, "/ademir/afiliados/1", action="pagar").status_code, 403)
        self.post(self.owner, "/ademir/afiliados/1", action="pagar")
        self.assertEqual(self.query("SELECT count(*) FROM affiliate_payouts"), [(0,)])  # abaixo de R$ 50
        with self.app.app_context():
            db = get_db()
            with db:
                db.execute("INSERT INTO affiliate_commissions VALUES('b',1,'o',3000,2,NULL)")
        self.post(self.owner, "/ademir/afiliados/1", action="pagar", note="PIX 123")
        self.assertEqual(self.query("SELECT amount_cents, note FROM affiliate_payouts"), [(6000, "PIX 123")])
        self.assertEqual(self.query("SELECT count(*) FROM affiliate_commissions WHERE payout_id IS NULL"), [(0,)])
        self.post(self.owner, "/ademir/afiliados/1", action="taxa", rate="25")
        self.assertEqual(self.query("SELECT rate_percent FROM affiliates"), [(25,)])
        self.post(self.owner, "/ademir/afiliados/1", action="taxa", rate="95")
        self.assertEqual(self.query("SELECT rate_percent FROM affiliates"), [(25,)])
        self.assertEqual(self.owner.get("/ademir/afiliados").status_code, 200)
        self.assertEqual(self.owner.get("/ademir/cupons").status_code, 200)
