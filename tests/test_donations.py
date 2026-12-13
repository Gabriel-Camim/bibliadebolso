"""Sobre nós e Ajude-nos: abertas só quando o dono liga, valor validado, pagamento pela Stripe e confirmação por webhook."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from app import create_app
from core import get_db


class DonationTest(TestCase):
    def setUp(self):
        directory = Path(self.enterContext(TemporaryDirectory()))
        self.app = create_app(dict(TESTING=True, SECRET_KEY="somente-no-teste", DATABASE=directory / "t.sqlite3", APP_DATA_DIR=str(directory),
                                   OWNER_GOOGLE_SUB="dono", STRIPE_SECRET_KEY="sk_test_x", STRIPE_WEBHOOK_SECRET="whsec_x",
                                   PUBLIC_BASE_URL="http://127.0.0.1:5000"))
        with self.app.app_context():
            db = get_db()
            with db:
                db.execute("INSERT INTO users(google_sub,email,name,phone_e164) VALUES('dono','d@example.invalid','Dono','+5511987654321')")
        self.guest, self.owner = self.app.test_client(), self.app.test_client()
        for c, uid in ((self.owner, 1),):
            with c.session_transaction() as s:
                s["user_id"] = uid
        for c in (self.guest, self.owner):
            with c.session_transaction() as s:
                s["_csrf"] = "tok"

    def post(self, client, path, **fields):
        return client.post(path, data={"csrf_token": "tok", **fields})

    def rows(self):
        with self.app.app_context():
            return [tuple(r) for r in get_db().execute("SELECT amount_cents,name,status,session_id FROM donations")]

    def open_donations(self):
        self.post(self.owner, "/ademir/doacoes", enabled="on", goal="1000,00", show_progress="on", updates="Primeira atualização.")

    def test_pages_exist_and_donations_start_closed(self):
        about = self.guest.get("/sobre-nos").get_data(as_text=True)
        self.assertIn("Sobre nós", about)
        page = self.guest.get("/doacoes").get_data(as_text=True)
        self.assertIn("ainda não estão abertas", page)
        self.assertNotIn("data-donate", page)
        refused = self.post(self.guest, "/doacoes/apoiar", amount="1000")
        self.assertEqual(refused.status_code, 303)
        self.assertEqual(self.rows(), [])
        self.assertIn("/doacoes", self.guest.get("/").get_data(as_text=True))          # link no rodapé

    def test_open_page_states_the_care_points_and_validates_amounts(self):
        self.open_donations()
        page = self.guest.get("/doacoes").get_data(as_text=True)
        for text in ("É voluntário", "Não é uma compra", "Sem nota fiscal", "Doou por engano", "Primeira atualização."):
            self.assertIn(text, page)
        self.assertIn("data-donate", page)
        with patch("billing._stripe") as stripe:
            for amount, custom in (("outro", "2"), ("outro", "999999"), ("outro", "abc"), ("123", "")):
                self.assertEqual(self.post(self.guest, "/doacoes/apoiar", amount=amount, custom=custom).status_code, 303)
            stripe.assert_not_called()
        self.assertEqual(self.rows(), [])

    def test_payment_goes_through_stripe_and_webhook_confirms_once(self):
        self.open_donations()
        with patch("billing._stripe", return_value={"id": "cs_test_1", "url": "https://checkout.stripe.test/c/1"}) as stripe:
            response = self.post(self.guest, "/doacoes/apoiar", amount="outro", custom="25,50", name="  Maria   Silva ")
        self.assertEqual((response.status_code, response.headers["Location"]), (303, "https://checkout.stripe.test/c/1"))
        sent = stripe.call_args.args[1]
        self.assertEqual((sent["mode"], sent["submit_type"], sent["line_items[0][price_data][unit_amount]"]), ("payment", "donate", "2550"))
        self.assertEqual(self.rows(), [(2550, "Maria Silva", "pending", "cs_test_1")])
        donation_id = sent["metadata[donation]"]
        event = {"type": "checkout.session.completed", "id": "evt_1", "created": 1, "livemode": False,
                 "data": {"object": {"id": "cs_test_1", "payment_status": "paid", "metadata": {"donation": donation_id},
                                     "customer_details": {"email": "maria@example.invalid"}}}}
        with self.app.app_context():
            import billing
            db = get_db()
            with db:
                billing._process_event(db, event, None)
                billing._process_event(db, event, None)                     # repetido: não muda nada
        self.assertEqual(self.rows(), [(2550, "Maria Silva", "paid", "cs_test_1")])
        page = self.guest.get(f"/doacoes/obrigado?d={donation_id}").get_data(as_text=True)
        self.assertIn("Recebemos o seu apoio", page)
        self.assertIn("R$ 25,50", self.owner.get("/ademir/doacoes").get_data(as_text=True))
        self.assertEqual(self.guest.get("/ademir/doacoes").status_code in (302, 303, 403, 404), True)       # só o dono vê o painel
