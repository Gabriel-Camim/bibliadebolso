"""Etiqueta do Melhor Envio: uma falha no meio da compra nunca faz comprar (e pagar) uma segunda etiqueta.

A compra tem três passos (carrinho → pagamento com o saldo da carteira → geração). Antes, o código da etiqueta só era
gravado no pedido no fim; se o pagamento ou a geração falhasse, tocar de novo criava e pagava outra etiqueta."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import melhor_envio
from app import create_app
from core import get_db


class Response:
    def __init__(self, data, status=200):
        self.data, self.status_code = data, status

    def json(self):
        return self.data


class LabelResumeTest(TestCase):
    def setUp(self):
        melhor_envio.clear_cache()
        directory = self.enterContext(TemporaryDirectory())
        self.app = create_app(dict(TESTING=True, SECRET_KEY="somente-no-teste", DATABASE=Path(directory) / "t.sqlite3",
                                   PUBLIC_BASE_URL="http://127.0.0.1:5050", OWNER_GOOGLE_SUB="dono",
                                   MELHOR_ENVIO_TOKEN="token-de-teste"))
        self.calls = []
        self.fail_on = {}          # final da URL -> código de erro a devolver (uma vez)
        self.remote_status = "pending"
        self.carts = 0

        def fake_request(method, url, json=None, headers=None, timeout=None):
            self.calls.append(url)
            for end, status in list(self.fail_on.items()):
                if url.endswith(end):
                    del self.fail_on[end]
                    return Response({"message": "Erro temporário"}, status)
            if url.endswith("/me/cart"):
                self.carts += 1
                return Response({"id": f"etiqueta-{self.carts}", "price": 19.4})
            if url.endswith("/shipment/checkout"):
                self.remote_status = "released"
                return Response({"ok": True})
            if url.endswith("/shipment/generate"):
                return Response({"ok": True})
            if url.endswith("/shipment/tracking"):
                label = json["orders"][0]
                return Response({label: {"status": self.remote_status, "tracking": None}})
            return Response({}, 404)
        self.enterContext(patch("melhor_envio.requests.request", side_effect=fake_request))
        with self.app.app_context():
            db = get_db()
            with db:
                db.execute("INSERT INTO users(google_sub,email,name,phone_e164) VALUES('dono','dono@example.invalid','Dono','+5511987654321')")
                settings = dict(me_enabled="1", me_origin_cep="01310100", me_from_name="Loja Teste",
                                me_from_document="12345678909", me_from_phone="11999990000", me_from_email="loja@example.invalid",
                                me_from_street="Rua A", me_from_number="10", me_from_district="Centro",
                                me_from_city="São Paulo", me_from_uf="SP")
                db.executemany("INSERT OR REPLACE INTO shop_settings(key,value) VALUES(?,?)", settings.items())
                items = [{"slug": "biblia-nfc", "name": "Bíblia NFC", "qty": 1, "unit": 4990, "nfc": 1}]
                db.execute("""INSERT INTO shop_orders(id,number,email,name,phone,cep,street,street_no,district,city,uf,items,
                              subtotal,shipping,total,status,created,paid_at,me_service,carrier,document)
                              VALUES('pedido-1',1001,'joana@example.invalid','Joana Silva','11999990000','01001000','Praça da Sé',
                              '1','Sé','São Paulo','SP',?,4990,2150,7140,'paid',1,1,1,'Correios PAC','52998224725')""",
                           (json.dumps(items),))
        self.owner = self.app.test_client()
        with self.owner.session_transaction() as s:
            s["user_id"] = 1
            s["_csrf"] = "csrf-dono"
        self.path = "/ademir/loja/pedidos/pedido-1"

    def buy(self):
        return self.owner.post(self.path, data={"action": "me_comprar", "csrf_token": "csrf-dono"})

    def order(self):
        with self.app.app_context():
            return dict(get_db().execute("SELECT me_label_id, me_status, me_cost_cents FROM shop_orders").fetchone())

    def paid(self):
        return len([u for u in self.calls if u.endswith("/shipment/checkout")])

    def test_generate_failure_then_retry_pays_once(self):
        self.fail_on["/shipment/generate"] = 500
        self.buy()
        state = self.order()
        self.assertEqual((state["me_label_id"], state["me_status"], state["me_cost_cents"]), ("etiqueta-1", "etapa:paga", 1940))
        page = self.owner.get(self.path).get_data(as_text=True)
        self.assertIn("parou no meio", page)
        self.assertIn("Continuar a compra", page)
        self.assertNotIn("Imprimir etiqueta", page)
        self.buy()
        self.assertEqual(self.carts, 1)              # nenhuma etiqueta nova no carrinho
        self.assertEqual(self.paid(), 1)             # e o saldo foi usado uma vez só
        self.assertEqual(self.order()["me_status"], "generated")
        self.assertIn("Imprimir etiqueta", self.owner.get(self.path).get_data(as_text=True))

    def test_payment_failure_retries_same_label(self):
        self.fail_on["/shipment/checkout"] = 422      # por exemplo: saldo insuficiente na carteira
        self.buy()
        self.assertEqual(self.order()["me_status"], "etapa:carrinho")
        self.buy()
        self.assertEqual(self.carts, 1)
        checkouts = [u for u in self.calls if u.endswith("/shipment/checkout")]
        self.assertEqual(len(checkouts), 2)          # tentou pagar de novo a MESMA etiqueta
        self.assertEqual(self.order()["me_status"], "generated")

    def test_lost_payment_answer_is_not_paid_twice(self):
        # O pagamento foi feito, mas a resposta não chegou: o Melhor Envio já mostra a etiqueta como paga.
        self.fail_on["/shipment/checkout"] = 500
        self.buy()
        self.remote_status = "released"
        self.buy()
        self.assertEqual(self.carts, 1)
        self.assertEqual(self.paid(), 1)             # só a primeira tentativa (que falhou na resposta)
        self.assertEqual(self.order()["me_status"], "generated")

    def test_finished_label_cannot_be_bought_again(self):
        self.buy()
        self.buy()
        self.assertEqual(self.carts, 1)
        self.assertEqual(self.paid(), 1)

    def test_status_notice_keeps_unfinished_step(self):
        import shop
        self.fail_on["/shipment/generate"] = 500
        self.buy()
        with self.app.test_request_context():
            shop.apply_tracking(get_db(), "pedido-1", "", "released")
        self.assertEqual(self.order()["me_status"], "etapa:paga")   # o aviso não apaga o passo; o painel continua dele
        self.buy()
        self.assertEqual((self.carts, self.paid(), self.order()["me_status"]), (1, 1, "generated"))

    def test_tracking_finishes_an_unfinished_step(self):
        """A geração deu certo lá, mas a resposta se perdeu, e o envio foi feito pelo painel do Melhor Envio:
        o rastreio que chega encerra o passo, e o painel volta a mostrar a etiqueta para imprimir."""
        import shop
        self.fail_on["/shipment/generate"] = 500
        self.buy()
        with self.app.test_request_context():
            shop.apply_tracking(get_db(), "pedido-1", "BR123456789", "posted")
        self.assertEqual(self.order()["me_status"], "posted")
        page = self.owner.get(self.path).get_data(as_text=True)
        self.assertNotIn("parou no meio", page)
        self.assertIn("Imprimir etiqueta", page)

    def test_paid_notice_moves_cart_step_forward(self):
        import shop
        self.fail_on["/shipment/checkout"] = 500
        self.buy()
        with self.app.test_request_context():
            shop.apply_tracking(get_db(), "pedido-1", "", "released")
        self.assertEqual(self.order()["me_status"], "etapa:paga")
