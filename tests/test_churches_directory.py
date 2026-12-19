"""Igrejas para quem está de fora: diretório com busca única, filtros e próximo culto; faixa Visite; rota; recado."""
import unittest
from datetime import datetime
from unittest import mock
from zoneinfo import ZoneInfo

from werkzeug.datastructures import MultiDict

import churches
import lives
import test_friends
from core import get_db

# quarta-feira, 15h, horário de Brasília
NOW = int(datetime(2026, 12, 16, 15, 0, tzinfo=ZoneInfo("America/Sao_Paulo")).timestamp())


class DirectoryTest(unittest.TestCase):
    setUp, client, post, page = (test_friends.FriendsTest.setUp, test_friends.FriendsTest.client, test_friends.FriendsTest.post,
                                 test_friends.FriendsTest.page)

    def make(self, who, name, city, uf, services, **extra):
        pairs = [("csrf_token", "tok"), ("name", name), ("city", city), ("uf", uf), ("confirmar", "1")]
        for day, hour, access, stream in services:
            pairs += [("svc_day", str(day)), ("svc_time", hour), ("svc_kind", "culto"), ("svc_label", ""), ("svc_access", access), ("svc_stream_url", stream)]
        r = self.c[who].post("/comunidade/igrejas/nova", data=MultiDict(pairs + list(extra.items())))
        self.assertEqual(r.status_code, 303, r.get_data(as_text=True)[:300])
        return r.headers["Location"].split("/g/")[1].split("/")[0]

    def seed(self):
        self.graca = self.make("ana", "Comunidade da Graça", "São Paulo", "SP", [(6, "10:00", "aberto", "")], district="Vila Mariana", denomination="Batista")
        self.luz = self.make("ana", "Igreja Luz do Mundo", "São Paulo", "SP", [(2, "19:30", "aberto", "youtube.com/@luz")], accessibility="Rampa e intérprete de Libras")
        self.paz = self.make("beto", "Igreja da Paz", "Campinas", "SP", [(2, "09:00", "aberto", ""), (3, "20:00", "aberto", "")], denomination="Presbiteriana")
        self.rio = self.make("beto", "Assembleia Central", "Rio de Janeiro", "RJ", [(2, "17:00", "membros", ""), (5, "18:00", "aberto", "")])

    def listing(self, query="", who="clara"):
        with mock.patch.object(churches, "_now", return_value=NOW):
            html = self.page(who, "/comunidade/igrejas" + query)
        body = html.split('<ul class="ch-list cd-list">')[1].split("</ul>")[0]
        return body, html

    def names(self, body):
        return [part.split("</b>")[0] for part in body.split("<b>")[1:]]

    def test_one_search_box_finds_city_district_and_name_without_accents(self):
        self.seed()
        self.assertEqual(set(self.names(self.listing("?q=sao+paulo")[0])), {"Comunidade da Graça", "Igreja Luz do Mundo"})
        self.assertEqual(self.names(self.listing("?q=vila+mariana")[0]), ["Comunidade da Graça"])
        self.assertEqual(self.names(self.listing("?q=graca")[0]), ["Comunidade da Graça"])
        self.assertEqual(self.names(self.listing("?q=presbiteriana")[0]), ["Igreja da Paz"])
        self.assertEqual(self.names(self.listing("?uf=RJ")[0]), ["Assembleia Central"])
        self.assertEqual(self.names(self.listing("?den=Batista")[0]), ["Comunidade da Graça"])
        self.assertEqual(self.names(self.listing("?cidade=campinas")[0]), ["Igreja da Paz"])          # endereço antigo continua valendo
        body, html = self.listing("?q=xyz")
        self.assertIn("Não achamos igreja com essa busca", body)
        self.assertIn('placeholder="Cidade, bairro ou nome da igreja"', html)

    def test_order_is_next_open_service_and_cards_show_it(self):
        self.seed()
        body, html = self.listing("?todas=1")
        # quarta 15h: Luz hoje 19:30; Paz amanhã 20:00 (o de hoje 09:00 já passou); Rio sábado (o de hoje é só para membros); Graça domingo
        self.assertEqual(self.names(body), ["Igreja Luz do Mundo", "Igreja da Paz", "Assembleia Central", "Comunidade da Graça"])
        for text in ("Hoje 19:30 · Culto", "Amanhã 20:00 · Culto", "Sábado 18:00 · Culto", "Domingo 10:00 · Culto", "Batista · Vila Mariana, São Paulo (SP)"):
            self.assertIn(text, body)
        self.assertNotIn("17:00", body)                                   # reunião só para membros não aparece para quem é de fora
        self.assertEqual(body.count("Transmite on-line"), 1)
        self.assertNotIn("Ao vivo agora", body)
        self.assertNotIn("membros", body)                                 # sem contagem de membros no diretório
        with self.app.app_context():
            rio = get_db().execute("SELECT id FROM groups WHERE slug=?", (self.rio,)).fetchone()["id"]
        with mock.patch.object(lives, "live_now", return_value={rio}):
            body, _ = self.listing("?todas=1")
        self.assertEqual(self.names(body)[0], "Assembleia Central")       # ao vivo agora vem primeiro
        self.assertIn("Ao vivo agora", body)

    def test_chips_filter_and_keep_the_search(self):
        self.seed()
        self.assertEqual(self.names(self.listing("?hoje=1")[0]), ["Igreja Luz do Mundo"])
        self.assertEqual(self.names(self.listing("?transmite=1")[0]), ["Igreja Luz do Mundo"])
        self.assertEqual(self.names(self.listing("?acessivel=1")[0]), ["Igreja Luz do Mundo"])
        self.assertEqual(self.names(self.listing("?hoje=1&q=campinas")[0]), [])
        _, html = self.listing("?q=sao+paulo&hoje=1")
        chips = html.split('<nav class="cd-chips"')[1].split("</nav>")[0]
        self.assertIn('aria-current="true">Hoje', chips)
        self.assertIn("q=sao+paulo", chips)
        self.assertIn("transmite=1", chips)
        with self.app.app_context():
            with get_db() as db:           # transmissão agendada também conta como "transmite"
                gid = db.execute("SELECT id FROM groups WHERE slug=?", (self.paz,)).fetchone()["id"]
                db.execute("INSERT INTO lives(group_id,title,starts_at,status,created) VALUES(?,'Culto ao vivo',?,'agendada',0)", (gid, NOW + 3600))
        self.assertEqual(set(self.names(self.listing("?transmite=1")[0])), {"Igreja Luz do Mundo", "Igreja da Paz"})

    def test_opens_in_the_persons_city(self):
        self.seed()
        self.assertEqual(len(self.names(self.listing()[0])), 4)           # sem cidade no perfil: todas
        with self.app.app_context():
            with get_db() as db:
                db.execute("UPDATE user_profiles SET city='Campinas, SP' WHERE user_id=4")
        body, html = self.listing()
        self.assertEqual(self.names(body), ["Igreja da Paz"])
        self.assertIn("Mostrando igrejas em Campinas.", html)
        self.assertIn("Ver todas", html)
        self.assertEqual(len(self.names(self.listing("?todas=1")[0])), 4)
        # igreja principal vale mais que o texto do perfil, e traz a UF
        self.post("clara", f"/comunidade/g/{self.rio}/igreja/entrar", consentimento="1")
        body, html = self.listing()
        self.assertEqual(self.names(body), ["Assembleia Central"])
        self.assertIn("Mostrando igrejas em Rio de Janeiro (RJ).", html)
        with self.app.app_context():
            with get_db() as db:
                db.execute("UPDATE user_profiles SET city='Cidade Sem Igreja' WHERE user_id=5")
        body, html = self.listing(who="davi")                             # cidade sem igreja: mostra todas, sem aviso
        self.assertEqual(len(self.names(body)), 4)
        self.assertNotIn("Mostrando igrejas em", html)

    def test_directory_costs_three_queries_whatever_the_size(self):
        self.seed()
        with self.app.app_context():
            db = get_db()
            calls = []
            real = db.execute
            class Spy:
                def execute(self, statement, args=()):
                    calls.append(statement)
                    return real(statement, args)
            rows = churches._directory(Spy(), now=NOW)
        self.assertEqual(len(rows), 4)
        self.assertEqual(len(calls), 2)          # igrejas e cultos; a terceira (ao vivo) é de lives.live_now

    def test_visitor_sees_visit_strip_and_three_steps(self):
        slug = self.make("ana", "Igreja Luz do Mundo", "São Paulo", "SP", [(2, "19:30", "aberto", "youtube.com/@luz"), (4, "20:00", "membros", "")],
                         address="Rua A, 10", district="Centro", denomination="Batista", accessibility="Rampa", lat="-23.5", lng="-46.6")
        self.post("ana", f"/comunidade/g/{slug}/igreja/editar", denomination="Batista", district="Centro", address="Rua A, 10", accessibility="Rampa",
                  lat="-23.5", lng="-46.6", visitor_note="Estacionamento ao lado.\nChegue cedo. " + "x" * 200, svc_day="2", svc_time="19:30", svc_kind="culto",
                  svc_stream_url="youtube.com/@luz")
        with self.app.app_context():
            c = get_db().execute("SELECT visitor_note, has_stream FROM church_profiles").fetchone()
        self.assertEqual(len(c["visitor_note"]), 120)
        self.assertNotIn("\n", c["visitor_note"])
        self.assertEqual(c["has_stream"], 1)
        with mock.patch.object(churches, "_now", return_value=NOW):
            html = self.page("beto", f"/comunidade/g/{slug}")
        block = html.split('<section class="ch"')[1].split("</section>")[0]
        for text in ("<h3>Visite</h3>", "Próximo culto: <span>hoje</span>, <b>19:30</b>", "Como chegar", "Assistir on-line", "https://youtube.com/@luz",
                     "Rua A, 10 · Centro · São Paulo (SP) · Batista", "Acessibilidade:</b> Rampa", "Estacionamento ao lado. Chegue cedo.",
                     "Todos os horários (1)", ">Seguir</button>", "Receba os avisos", "Vou visitar", "<summary>Sou membro</summary>", 'name="consentimento"',
                     "data-events-map"):
            self.assertIn(text, block)
        self.assertNotIn("Sou membro desta igreja", html)
        self.assertLess(html.index("<h3>Visite</h3>"), html.index('class="tl-tabs'))       # antes do resto da página
        self.assertIn('property="og:description" content="Batista · São Paulo (SP) · Próximo culto: hoje, 19:30"', html)
        guest = self.page(None, f"/comunidade/g/{slug}")
        self.assertIn("Entrar para seguir", guest)
        self.assertIn("Vou visitar", guest)
        # seguir não vira membro; o passo 1 muda de estado
        self.post("beto", f"/comunidade/g/{slug}/entrar")
        html = self.page("beto", f"/comunidade/g/{slug}")
        self.assertIn("<b>Seguindo</b>", html)
        self.assertIn("<summary>Sou membro</summary>", html)
        with self.app.app_context():
            self.assertIsNone(get_db().execute("SELECT 1 FROM church_members WHERE user_id=3").fetchone())

    def test_member_sees_next_service_first_and_address_folded(self):
        slug = self.make("ana", "Igreja Luz do Mundo", "São Paulo", "SP", [(2, "19:30", "aberto", ""), (2, "17:00", "membros", "")],
                         address="Rua A, 10", lat="-23.5", lng="-46.6", join_policy="aberta")
        self.post("beto", f"/comunidade/g/{slug}/igreja/entrar", consentimento="1")
        with mock.patch.object(churches, "_now", return_value=NOW):
            html = self.page("beto", f"/comunidade/g/{slug}")
        block = html.split('<section class="ch"')[1].split("</section>")[0]
        for text in ("<h3>Próximo culto</h3>", "<b>17:00</b>", "<summary>Endereço e mapa</summary>", "Todos os horários (2)", "Você é membro", "Como chegar"):
            self.assertIn(text, block)                                     # o membro vê também a reunião só para membros
        for text in ("<h3>Visite</h3>", "Vou visitar", "<summary>Sou membro</summary>"):
            self.assertNotIn(text, block)
        self.assertLess(block.index("<h3>Próximo culto</h3>"), block.index("Endereço e mapa"))

    def test_route_goes_to_maps_by_coordinates_or_address(self):
        with_pin = self.make("ana", "Igreja Luz do Mundo", "São Paulo", "SP", [(2, "19:30", "aberto", "")], lat="-23.5", lng="-46.6")
        no_pin = self.make("ana", "Igreja da Paz", "Campinas", "SP", [(2, "19:30", "aberto", "")], address="Rua B, 20", district="Centro")
        r = self.c["beto"].get(f"/comunidade/g/{with_pin}/igreja/rota")
        self.assertEqual((r.status_code, r.headers["Location"]), (302, "https://www.google.com/maps/dir/?api=1&destination=-23.5,-46.6"))
        r = self.c["beto"].get(f"/comunidade/g/{no_pin}/igreja/rota")
        self.assertEqual(r.headers["Location"], "https://www.google.com/maps/dir/?api=1&destination=Rua%20B%2C%2020%2C%20Centro%2C%20Campinas%2C%20SP")
        self.assertEqual(self.c["beto"].get("/comunidade/g/nao-existe/igreja/rota").status_code, 404)
        with self.app.app_context():
            sid = get_db().execute("SELECT id FROM church_services ORDER BY id").fetchone()["id"]
        service = self.page("beto", f"/comunidade/g/{with_pin}/igreja/culto/{sid}")
        for text in ("Pôr na minha agenda", "Como chegar", 'property="og:description" content="Quarta, 19:30 · São Paulo (SP)"'):
            self.assertIn(text, service)

