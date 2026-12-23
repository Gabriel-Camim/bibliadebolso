"""Arrecadação, etapa 12: lista e mapa de campanhas, campanhas na página da igreja, na lista de igrejas e na transmissão.

Ana é a responsável pela página da igreja (Igreja Batista Esperança, Campinas); Caio tem conta e não é da equipe; visitante
não tem conta. As campanhas além da primeira são cópias da linha da primeira (sem o assistente), com o local e o estado que o
teste pede. Stripe simulada (GiveBase).
"""
import json
import os
import re
import shutil
import subprocess
import time
import uuid
from datetime import timedelta
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import fund_campaigns as fcamp
import fund_map as fm
from core import get_db
from test_fund_give import GiveBase

HANDLER = re.compile(r"<[^>]*\son[a-z]+\s*=", re.I)
EXACT = (-22.9133, -47.0712)          # ponto exato de uma campanha que pediu para mostrar só a região
CENTER = (-22.925, -47.075)           # o centro do quadrado de 0,05 grau em que ele cai


class MapBase(GiveBase):
    def setUp(self):
        super().setUp()
        self.cid = self.opened()
        self.run_sql("INSERT OR IGNORE INTO social_prefs(user_id,birthdate) VALUES(4,'1990-01-01')")     # Caio passa da idade da comunidade

    def copy(self, status="aberta", **cols):
        """Outra campanha da mesma igreja (cópia da linha), aberta agora, com as colunas pedidas."""
        with self.app.app_context():
            db = get_db()
            names = [r["name"] for r in db.execute("PRAGMA table_info(fund_campaigns)") if r["name"] != "id"]
            with db:
                new = db.execute(f"INSERT INTO fund_campaigns({','.join(names)}) SELECT {','.join(names)} FROM fund_campaigns WHERE id=?",
                                 (self.cid,)).lastrowid
                cols = dict({"status": status, "published_at": int(time.time()) + new, "status_at": int(time.time())}, **cols)
                db.execute(f"UPDATE fund_campaigns SET {', '.join(k + '=?' for k in cols)} WHERE id=?", (*cols.values(), new))
        return new

    def donate(self, cid, cents):
        """Uma contribuição já paga, direto no banco (o caminho da Stripe tem os testes da etapa 8)."""
        self.run_sql("""INSERT INTO fund_donations(id, campaign_id, group_id, campaign_title, church_name, amount_cents, total_cents, fee_cents,
                                                   method, status, charge_mode, stripe_account, consent_version, consent_at, livemode, created, paid_at)
                        VALUES(?,?,?,?,?,?,?,0,'pix','paid','direta','acct_x','v',0,0,?,?)""",
                     (uuid.uuid4().hex, cid, self.gid, "t", "i", cents, cents, int(time.time()), int(time.time())))

    def page(self, client, path, status=200):
        r = client.get(path)
        self.assertEqual(r.status_code, status, r.get_data(as_text=True)[-1500:])
        return r, r.get_data(as_text=True)

    def pins(self, query="", client=None):
        r = (client or self.visitor).get("/campanhas/dados" + query)
        self.assertEqual(r.status_code, 200)
        return r, json.loads(r.get_data(as_text=True))

    def ids(self, html):
        return [int(x) for x in re.findall(r'<li data-id="(\d+)">', html)]

    def other_church(self, name="Igreja do Caminho", city="Valinhos"):
        """Outra igreja, sem campanha (ou com a que o teste copiar para ela)."""
        with self.app.app_context():
            db = get_db()
            with db:
                gid = db.execute("""INSERT INTO groups(slug, name, owner_id, privacy, kind, created) VALUES(?,?,4,'publica','pagina',0)""",
                                 (name.lower().replace(" ", "-").replace("ç", "c"), name)).lastrowid
                db.execute("""INSERT INTO church_profiles(group_id, name_key, denomination, city, city_key, uf, lat, lng, created)
                              VALUES(?,?,?,?,?,?,?,?,0)""", (gid, name.lower(), "Batista", city, city.lower(), "SP", -22.97, -46.99))
        return gid


class ListTest(MapBase):
    def test_list_shows_open_campaigns_with_photo_bar_money_and_days(self):
        self.donate(self.cid, 1_843_050)
        no_end = self.copy(title="Cestas de Natal", slug="cestas-de-natal", ends_on="")
        hidden = [self.copy(status=s, title=f"Campanha {s}") for s in ("pausada", "encerrada", "agendada", "rascunho", "suspensa")]
        r, html = self.page(self.visitor, "/campanhas")
        self.assertEqual(set(self.ids(html)), {self.cid, no_end})
        self.assertIn('<link rel="canonical" href="https://bibliadebolso.com/campanhas">', html)
        self.assertNotIn("noindex", html)
        self.assertIsNone(r.headers.get("X-Robots-Tag"))
        for piece in ("Campanhas das igrejas", 'placeholder="Igreja, cidade ou causa"', ">Lista</a>", ">Mapa</a>",
                      "Perto de mim", "Termina em 7 dias", "Quase lá", "Obra e reforma", "Missões",
                      "<h3>Telhado novo do templo</h3>", "Igreja Batista Esperança · Campinas (SP)",
                      '<b class="num">R$ 18.430</b> de R$ 42.000 · faltam 30 dias', "<h3>Cestas de Natal</h3>", "de R$ 42.000 · sem prazo",
                      'role="progressbar"', 'aria-valuetext="R$ 18.430 de R$ 42.000, 43 por cento"', "?v=mini",
                      f'href="/campanhas/{self.cid}-telhado-novo-do-templo?de=mapa"', "2 campanhas abertas"):
            self.assertIn(piece, html)
        for cid in hidden:
            self.assertNotIn(f"/campanhas/{cid}-", html)
        # a foto 4:3 da lista abre para quem não tem conta
        photo = re.search(r'src="(/campanhas/\d+/fotos/[^"?]+)\?v=mini"', html).group(1)
        self.assertEqual(self.visitor.get(photo + "?v=mini").status_code, 200)
        # sem os filtros de quem tem conta para quem não tem
        self.assertNotIn("Igrejas que sigo", html)
        self.assertIn("Igrejas que sigo", self.page(self.caio, "/campanhas")[1])

    def test_map_tab_downloads_maplibre_only_when_opened(self):
        _, html = self.page(self.visitor, "/campanhas")
        self.assertIn('data-lib="/static/vendor/maplibre/maplibre-gl.js', html)          # o endereço fica guardado...
        self.assertNotRegex(html, r'<script[^>]+maplibre')                               # ...mas o arquivo não vem com a página
        self.assertNotRegex(html, r'<link[^>]+maplibre')
        self.assertRegex(html, r'<section class="fm-map" id="mapa"[^>]* hidden data-fm-map>')
        r, html = self.page(self.visitor, "/campanhas?ver=mapa")
        self.assertRegex(html, r'<section class="fm-map" id="mapa" aria-label="Mapa com as campanhas da lista. A lista tem as mesmas campanhas." data-fm-map>')
        self.assertIn('<a class="fm-skip" href="#lista">Pular o mapa</a>', html)
        self.assertIn('href="/campanhas?ver=mapa" data-fm-to="mapa" aria-current="page"', html)
        self.assertIn("O mapa não carregou. A lista continua funcionando.", html)          # o estado de erro já vem pronto
        self.assertIn("<h3>Telhado novo do templo</h3>", html)                            # a lista continua sendo o conteúdo
        self.assertEqual(r.headers.get("X-Robots-Tag"), "noindex")
        self.assertNotRegex(html, r'<script[^>]+maplibre')

    def test_seo_noindex_for_filters_search_page_and_map(self):
        for query in ("?q=telhado", "?cat=obra", "?quase=1", "?terminando=1", "?uf=SP", "?perto=1", "?pagina=2", "?ver=mapa", "?sigo=1"):
            r, html = self.page(self.visitor, "/campanhas" + query)
            self.assertIn('<meta name="robots" content="noindex">', html, query)
            self.assertEqual(r.headers.get("X-Robots-Tag"), "noindex", query)
            self.assertIn('<link rel="canonical" href="https://bibliadebolso.com/campanhas">', html, query)

    def test_empty_states(self):
        self.status(self.cid, "encerrada")
        _, html = self.page(self.visitor, "/campanhas")
        self.assertIn("Nenhuma campanha aberta agora.", html)
        self.status(self.cid, "aberta")
        _, html = self.page(self.visitor, "/campanhas?cat=missoes&q=Campinas")
        self.assertIn("Nenhuma campanha de Missões em Campinas.", html)
        self.assertIn('<a class="fp-btn sec sm" href="/campanhas">Limpar filtros</a>', html)
        _, html = self.page(self.visitor, "/campanhas?q=jequitinhonha")
        self.assertIn("Nenhuma campanha para “jequitinhonha”.", html)
        _, html = self.page(self.visitor, "/campanhas?perto=1&lat=-3.10&lng=-60.02")         # Manaus: nada perto
        self.assertIn("Nenhuma campanha aberta perto daqui.", html)
        self.assertIn('<a class="fp-btn sec sm" href="/campanhas">Ver as de todo o Brasil</a>', html)


class SearchTest(MapBase):
    def test_single_search_by_church_city_or_cause_without_accents(self):
        missions = self.copy(title="Viagem missionária ao Vale", slug="viagem", category="missoes", summary="Levar a Palavra ao sertão.")
        for q, expected in (("esperanca", {self.cid, missions}), ("CAMPINAS", {self.cid, missions}), ("telhado", {self.cid}),
                            ("missoes", {missions}), ("sertao", {missions}), ("são paulo", {self.cid, missions}),
                            ("telhado esperança", {self.cid}), ("telhado sertão", set())):
            _, html = self.page(self.visitor, "/campanhas?q=" + q)
            self.assertEqual(set(self.ids(html)), expected, q)

    def test_filters_category_almost_ending_state_and_followed(self):
        missions = self.copy(title="Missões", category="missoes")
        almost = self.copy(title="Quase lá", ends_on=(fcamp.today() + timedelta(days=3)).isoformat())
        done = self.copy(title="Já bateu a meta")
        self.donate(almost, 3_400_000)          # 80%
        self.donate(done, 4_200_000)            # 100%: não está "quase lá"
        _, html = self.page(self.visitor, "/campanhas?cat=missoes")
        self.assertEqual(self.ids(html), [missions])
        self.assertIn('href="/campanhas" aria-current="true">Missões</a>', html)        # tocar de novo desliga
        _, html = self.page(self.visitor, "/campanhas?quase=1")
        self.assertEqual(self.ids(html), [almost])
        _, html = self.page(self.visitor, "/campanhas?terminando=1")
        self.assertEqual(self.ids(html), [almost])
        self.assertIn("faltam 3 dias", html)
        _, html = self.page(self.visitor, "/campanhas?uf=RJ")
        self.assertEqual(self.ids(html), [])
        self.assertIn("Nenhuma campanha em Rio de Janeiro.", html)
        self.assertEqual(len(self.ids(self.page(self.visitor, "/campanhas?uf=SP")[1])), 4)
        # igrejas que sigo: só com conta; Caio passa a seguir a página
        _, html = self.page(self.caio, "/campanhas?sigo=1")
        self.assertEqual(self.ids(html), [])
        self.assertIn("Nenhuma campanha nas igrejas que você segue.", html)
        self.run_sql("INSERT INTO group_members(group_id,user_id,role,created) VALUES(?,4,'membro',0)", (self.gid,))
        self.assertEqual(len(self.ids(self.page(self.caio, "/campanhas?sigo=1")[1])), 4)
        self.assertEqual(len(self.ids(self.page(self.visitor, "/campanhas?sigo=1")[1])), 4)       # sem conta, o filtro não vale

    def test_near_me_sorts_by_distance_and_falls_back_to_the_state(self):
        far = self.copy(title="Longe", place_mode="outro", place_approx=0, lat=-22.70, lng=-47.30)         # ~35 km
        manaus = self.copy(title="Manaus", place_mode="outro", place_approx=0, lat=-3.10, lng=-60.02)
        _, html = self.page(self.visitor, "/campanhas?perto=1&lat=-22.9012&lng=-47.0598")
        self.assertEqual(self.ids(html), [self.cid, far])
        self.assertIn("mais perto primeiro", html)
        self.assertIn("Igreja Batista Esperança · Campinas (SP) · menos de 1 km", html)
        self.assertRegex(html, r"Campinas \(SP\) · 3\d km")
        self.assertIn('<input type="hidden" name="lat" value="-22.9"><input type="hidden" name="lng" value="-47.06">', html)   # arredondada
        self.assertNotIn(f"/campanhas/{manaus}-", html)
        # sem a posição (negada ou sem JavaScript): o estado da pessoa, e a escolha de outro
        _, html = self.page(self.visitor, "/campanhas?perto=1")
        self.assertIn("Sem a sua localização, mostramos as campanhas de todo o Brasil.", html)
        self.assertIn("Escolher um estado", html)
        self.run_sql("UPDATE user_profiles SET city='Campinas' WHERE user_id=4")
        _, html = self.page(self.caio, "/campanhas?perto=1")
        self.assertIn("Sem a sua localização, mostramos as campanhas de São Paulo.", html)
        self.assertIn("Escolher outro estado", html)
        self.assertEqual(set(self.ids(html)), {self.cid, far, manaus})          # o estado é o da igreja que arrecada
        _, html = self.page(self.caio, "/campanhas?perto=1&uf=AM")
        self.assertIn("Sem a sua localização, mostramos as campanhas de Amazonas.", html)
        self.assertEqual(self.ids(html), [])


class MapDataTest(MapBase):
    def test_only_open_campaigns_on_the_map(self):
        exact = self.copy(title="Exata", place_mode="outro", place_approx=0, lat=-22.95, lng=-47.10)
        closed = [self.copy(status=s, place_mode="outro", place_approx=0, lat=-22.95, lng=-47.10)
                  for s in ("pausada", "encerrada", "concluida", "agendada", "rascunho", "suspensa", "em_analise")]
        hidden = self.copy(title="Sem mapa", place_mode="oculto")
        _, out = self.pins()
        by_id = {p["id"]: p for p in out["pins"]}
        self.assertEqual(set(by_id), {self.cid, exact})
        self.assertEqual((by_id[self.cid]["lat"], by_id[self.cid]["lng"]), (-22.9, -47.06))       # endereço da igreja
        self.assertEqual((by_id[exact]["lat"], by_id[exact]["lng"], by_id[exact]["approx"]), (-22.95, -47.10, False))
        self.assertEqual(by_id[exact]["url"], f"/campanhas/{exact}-telhado-novo-do-templo?de=mapa")
        for cid in closed:
            self.assertNotIn(cid, by_id)
        # "Não mostrar no mapa": fora do mapa, mas na lista
        self.assertNotIn(hidden, by_id)
        self.assertIn(hidden, self.ids(self.page(self.visitor, "/campanhas")[1]))
        # tudo some com a igreja escondida
        self.run_sql("UPDATE groups SET hidden=1 WHERE id=?", (self.gid,))
        self.assertEqual(self.pins()[1]["pins"], [])
        self.assertEqual(self.ids(self.page(self.visitor, "/campanhas")[1]), [])

    def test_map_box_never_reveals_the_exact_point_of_an_approximate_place(self):
        """Encolher o recorte do mapa em volta do ponto exato não pode revelar onde fica uma campanha que pediu para
        mostrar só a região (como o teste do mapa de eventos)."""
        approx = self.copy(title="Região", place_mode="outro", place_approx=1, lat=EXACT[0], lng=EXACT[1], place_label="Taquaral, Campinas")
        r, out = self.pins()
        pin = next(p for p in out["pins"] if p["id"] == approx)
        self.assertEqual((pin["lat"], pin["lng"], pin["approx"], pin["radius"]), (*CENTER, True, fm.AREA_M))
        body = r.get_data(as_text=True)
        _, html = self.page(self.visitor, "/campanhas?ver=mapa")
        for text in (body, html):
            self.assertNotIn("22.9133", text)
            self.assertNotIn("47.0712", text)
        self.assertIn("local aproximado", html)
        # recorte minúsculo em volta do ponto exato (sem o centro da região): a campanha não aparece
        tiny = "?w=-47.0716&s=-22.9137&e=-47.0708&n=-22.9129"
        self.assertNotIn(approx, [p["id"] for p in self.pins(tiny)[1]["pins"]])
        # recortes que cortam a região bem no meio entre o ponto exato e o centro: só conta o centro
        self.assertNotIn(approx, [p["id"] for p in self.pins("?w=-47.074&s=-22.920&e=-47.06&n=-22.90")[1]["pins"]])
        self.assertIn(approx, [p["id"] for p in self.pins("?w=-47.08&s=-22.93&e=-47.072&n=-22.92")[1]["pins"]])
        # recorte em volta do centro (sem o ponto exato): aparece pelo ponto público
        self.assertIn(approx, [p["id"] for p in self.pins("?w=-47.076&s=-22.926&e=-47.074&n=-22.924")[1]["pins"]])
        # o mesmo para "Perto de mim": a distância é medida do centro da região
        with self.app.test_request_context():
            item = fm.card(dict(get_db().execute(fm._select() + " WHERE c.id=?", fm._live_args() + [approx]).fetchone()), origin=EXACT)
        self.assertGreater(item["km"], 1.0)
        # recorte que passa da linha de 180° e o globo inteiro continuam valendo
        self.assertIn(approx, [p["id"] for p in self.pins("?w=170&s=-60&e=-30&n=10")[1]["pins"]])

    def test_list_costs_one_trip_to_the_database(self):
        for i in range(6):
            self.copy(title=f"Campanha {i}", category="missoes" if i % 2 else "obra")
        with self.app.test_request_context():
            db = get_db()
            user = dict(db.execute("SELECT * FROM users WHERE id=4").fetchone())
            for args, who in (({}, None), ({"q": "campanha"}, None), ({"cat": "missoes", "quase": "1"}, None), ({"terminando": "1", "uf": "SP"}, None),
                              ({"sigo": "1"}, user), ({"perto": "1", "lat": "-22.9", "lng": "-47.06"}, None)):
                statements = []
                db.set_trace_callback(statements.append)
                try:
                    items = fm.listing(db, fm.read_filters(args, who), who)
                finally:
                    db.set_trace_callback(None)
                self.assertEqual(len(statements), 1, (args, statements))
            self.assertEqual(len(fm.listing(db, fm.read_filters({}), None)), 7)
            statements = []
            db.set_trace_callback(statements.append)
            try:
                rows = fm.church_rows(db, self.gid)
            finally:
                db.set_trace_callback(None)
            self.assertEqual((len(rows), len(statements)), (7, 1))
        self.assertTrue(items)


class AreaListTest(MapBase):
    """ "Buscar nesta área" com mais de uma página: a lista vem do servidor com a área (w, s, e, n sobre o ponto público, como
    /campanhas/dados), e a paginação continua na área."""
    SP = "w=-46.7&s=-23.6&e=-46.5&n=-23.4"                  # São Paulo, longe da igreja (Campinas)
    CHURCH = "w=-47.1&s=-22.95&e=-47.0&n=-22.85"            # em volta do endereço da igreja

    def setUp(self):
        super().setUp()
        self.copies = [self.copy(title=f"Campanha {i}", slug=f"campanha-{i}") for i in range(31)]     # mais novas que a primeira
        self.run_sql("UPDATE fund_campaigns SET place_mode='outro', place_approx=0, lat=-23.5, lng=-46.6 WHERE id=?", (self.cid,))

    def query_of(self, href):
        return {k: v[0] for k, v in parse_qs(urlsplit(href.replace("&amp;", "&")).query).items()}

    def test_area_brings_a_campaign_from_the_second_page(self):
        _, html = self.page(self.visitor, "/campanhas?ver=mapa")
        self.assertNotIn(self.cid, self.ids(html))                                        # a 32ª: só na página 2 sem a área
        self.assertIn("32 campanhas abertas", html)
        r, html = self.page(self.visitor, "/campanhas?ver=mapa&" + self.SP)
        self.assertEqual(self.ids(html), [self.cid])
        self.assertIn("1 campanha aberta nesta área", html)
        self.assertNotIn("Mostrar mais", html)
        self.assertEqual(r.headers.get("X-Robots-Tag"), "noindex")
        self.assertIn('<meta name="robots" content="noindex">', html)
        # a lista e os pinos da mesma área batem
        self.assertEqual([p["id"] for p in self.pins("?" + self.SP)[1]["pins"]], [self.cid])
        # "Ver todas" tira só a área; os filtros, as abas e a busca levam a área
        all_url = re.search(r'Só as campanhas da área escolhida no mapa\. <a href="([^"]+)">Ver todas</a>', html).group(1)
        self.assertEqual(self.query_of(all_url), {"ver": "mapa"})
        quase = re.search(r'<a class="fm-chip" href="([^"]+)">Quase lá</a>', html).group(1)
        self.assertEqual(self.query_of(quase), {"quase": "1", "ver": "mapa", "w": "-46.7", "s": "-23.6", "e": "-46.5", "n": "-23.4"})
        lista = re.search(r'<a href="([^"]+)" data-fm-to="lista"', html).group(1)
        self.assertEqual(self.query_of(lista), {"w": "-46.7", "s": "-23.6", "e": "-46.5", "n": "-23.4"})
        search = html[html.index('class="fm-search"'):html.index("</form>", html.index('class="fm-search"'))]
        for k, v in (("w", "-46.7"), ("s", "-23.6"), ("e", "-46.5"), ("n", "-23.4")):
            self.assertIn(f'<input type="hidden" name="{k}" value="{v}">', search)
        # área sem campanha: o estado diz isso e oferece todas
        _, html = self.page(self.visitor, "/campanhas?ver=mapa&w=-60.1&s=-3.2&e=-59.9&n=-3.0")
        self.assertEqual(self.ids(html), [])
        self.assertIn("Nenhuma campanha nesta área.", html)
        self.assertIn('<a class="fp-btn sec sm" href="/campanhas?ver=mapa">Ver todas as campanhas</a>', html)

    def test_pagination_keeps_the_area(self):
        _, html = self.page(self.visitor, "/campanhas?" + self.CHURCH)
        first = self.ids(html)
        self.assertEqual(len(first), fm.PAGE)
        self.assertNotIn(self.cid, first)
        self.assertIn("31 campanhas abertas nesta área", html)
        more = re.search(r'<a class="fp-btn sec fm-more" href="([^"]+)">Mostrar mais 1</a>', html).group(1)
        self.assertEqual(self.query_of(more), {"w": "-47.1", "s": "-22.95", "e": "-47.0", "n": "-22.85", "pagina": "2"})
        _, html = self.page(self.visitor, more.replace("&amp;", "&"))
        second = self.ids(html)
        self.assertEqual(len(second), 1)
        self.assertEqual(set(first + second), set(self.copies))                          # a da outra área não entra
        # sem a área, a página 2 traz a 32ª
        self.assertIn(self.cid, self.ids(self.page(self.visitor, "/campanhas?pagina=2")[1]))

    def test_area_list_costs_one_trip_and_only_counts_the_public_point(self):
        approx = self.copy(title="Região", place_mode="outro", place_approx=1, lat=EXACT[0], lng=EXACT[1])
        with self.app.test_request_context():
            db = get_db()
            statements = []
            db.set_trace_callback(statements.append)
            try:
                items = fm.listing(db, fm.read_filters({"w": "-47.0716", "s": "-22.9137", "e": "-47.0708", "n": "-22.9129"}))
            finally:
                db.set_trace_callback(None)
        self.assertEqual(len(statements), 1)
        self.assertNotIn(approx, [i["id"] for i in items])                              # o recorte em volta do ponto exato não revela
        _, html = self.page(self.visitor, "/campanhas?w=-47.076&s=-22.926&e=-47.074&n=-22.924")
        self.assertEqual(self.ids(html), [approx])


class MapScriptTest(MapBase):
    """static/fund_map.js num DOM de mentira (tests/js/mapa_campanhas.js), com o node se houver; e a ordem do arquivo sempre."""
    ROOT = Path(__file__).resolve().parent

    def test_saved_map_preference_does_not_throw_and_starts_loading(self):
        node = shutil.which("node") or next((p for p in ("/usr/bin/node", "/opt/node22/bin/node") if os.path.exists(p)), None)
        if not node:
            self.skipTest("node não instalado")
        out = json.loads(subprocess.run([node, str(self.ROOT / "js" / "mapa_campanhas.js"), str(self.ROOT.parent / "static" / "fund_map.js")],
                                        capture_output=True, text=True, check=True, timeout=60).stdout)
        for case in ("preferenciaSalva", "pedidoNoEndereco"):
            got = out[case]
            self.assertIsNone(got["error"], case)
            self.assertEqual((got["view"], got["regionHidden"], got["status"]), ("mapa", False, "Carregando o mapa"), case)
            self.assertEqual(got["head"], ["link /static/vendor/maplibre/maplibre-gl.css", "script /static/vendor/maplibre/maplibre-gl.js"], case)
        self.assertEqual(out["preferenciaSalva"]["replaced"], ["/campanhas?ver=mapa"])      # a preferência vira o endereço
        lista = out["preferenciaLista"]
        self.assertEqual((lista["error"], lista["view"], lista["head"]), (None, "lista", []))  # sem o mapa, nada baixa
        # com o MapLibre: "Buscar nesta área" pede os pinos e a lista da área e põe a área no endereço
        got = out["comMapa"]
        self.assertIsNone(got["error"])
        self.assertTrue(got["hereShownAfterMove"])
        area = "w=-47.12346&s=-22.95&e=-47&n=-22.85"
        self.assertEqual(got["fetched"], ["/campanhas/dados?", f"/campanhas/dados?{area}", f"/campanhas?ver=mapa&{area}"])
        self.assertEqual(got["replaced"], [f"/campanhas?ver=mapa&{area}"])
        self.assertEqual(got["listAfter"], ["1 campanha aberta nesta área", "31"])
        self.assertEqual((got["chipHref"], got["formHidden"]), ("/campanhas?quase=1&w=-47.12346", ["w"]))
        self.assertEqual(got["status"], "1 campanha nesta área.")
        # voltar com a área no endereço: os pinos da área e o mapa enquadrado nela
        back = out["voltaComArea"]
        self.assertIsNone(back["error"])
        self.assertEqual(back["fetched"], ["/campanhas/dados?w=-47.2&s=-23&e=-47&n=-22.8"])
        self.assertEqual(back["fitted"], [[-47.2, -23], [-47, -22.8]])

    def test_view_is_restored_after_the_map_state_is_declared(self):
        """Sem node: setView("mapa") chama startMap(), que usa `started` (let). Chamar antes da declaração dá ReferenceError."""
        src = (self.ROOT.parent / "static" / "fund_map.js").read_text()
        restore = src.index('setView("mapa", !asked)')
        for decl in ("let started = false", "function startMap()", "function build(", "const loading ="):
            self.assertLess(src.index(decl), restore, decl)


class ModuleOffTest(MapBase):
    def test_everything_disappears_with_the_module_off(self):
        live = self.live_on()
        self.run_sql("UPDATE lives SET fund_campaign_id=? WHERE id=?", (self.cid, live))
        self.policy(enabled=False)
        for path in ("/campanhas", "/campanhas/dados", "/campanhas?ver=mapa", f"/comunidade/g/{self.slug}/campanhas"):
            self.assertEqual(self.visitor.get(path).status_code, 404, path)
            self.assertEqual(self.caio.get(path).status_code, 404, path)
        self.assertEqual(self.owner.get("/campanhas").status_code, 200)                    # o dono do site confere antes de ligar
        _, html = self.page(self.visitor, f"/comunidade/g/{self.slug}")
        self.assertNotIn('id="fm-church-h"', html)
        _, html = self.page(self.visitor, "/comunidade/igrejas?todas=1")
        self.assertNotIn("Com campanha aberta", html)
        self.assertNotIn("Campanha: Telhado", html)
        _, html = self.page(self.visitor, f"/comunidade/ao-vivo/{live}")
        self.assertNotIn("fixada pela igreja", html)
        self.assertEqual(self.ana.post(f"/comunidade/ao-vivo/{live}/campanha", data={"csrf_token": "tok", "acao": "fixar",
                                                                                     "campanha": str(self.cid)}).status_code, 404)

    def live_on(self):
        now = int(time.time())
        with self.app.app_context():
            db = get_db()
            with db:
                return db.execute("""INSERT INTO lives(group_id, title, video_ref, starts_at, status, started_at, created, created_by)
                                     VALUES(?, 'Culto de domingo', 'dQw4w9WgXcQ', ?, 'ao_vivo', ?, ?, 2)""", (self.gid, now, now, now)).lastrowid


class ChurchPageTest(MapBase):
    def test_block_below_live_and_prayer_above_next_service_with_up_to_two_open(self):
        older = self.copy(title="Retiro de jovens 2027", published_at=1)
        second = self.copy(title="Cadeiras novas", slug="cadeiras-novas")
        third = self.copy(title="Terceira aberta", published_at=0)
        closed = self.copy(status="encerrada", title="Cestas de Páscoa", status_at=int(time.time()) - 86400)
        self.copy(status="rascunho", title="Rascunho que ninguém vê")
        self.run_sql("UPDATE fund_campaigns SET published_at=? WHERE id=?", (int(time.time()) + 999, self.cid))     # a mais recente
        self.donate(self.cid, 312_000)
        ModuleOffTest.live_on(self)
        _, html = self.page(self.visitor, f"/comunidade/g/{self.slug}")
        block = html[html.index('id="campanhas"'):html.index("</section>", html.index('id="campanhas"'))]
        self.assertLess(html.index("lv-strip"), html.index('id="campanhas"'))              # depois da transmissão
        self.assertLess(html.index('id="campanhas"'), html.index("<h3>Visite</h3>"))       # antes do próximo culto
        # a mais recente em destaque, com foto e Contribuir; a outra em linha; a terceira só no "Todas"
        path = f"/campanhas/{self.cid}-telhado-novo-do-templo"
        self.assertIn(f'<h4 id="fm-feat-h"><a href="{path}?de=igreja">Telhado novo do templo</a></h4>', block)
        self.assertIn(f'href="{path}?de=igreja#contribuir">Contribuir</a>', block)
        self.assertIn("?v=wide", block)
        self.assertIn('<b class="num">R$ 3.120</b> de R$ 42.000', block)
        self.assertIn('role="progressbar"', block)
        self.assertIn("Faltam R$ 20.880 para completar o item 1, telhas e estrutura de madeira.", block)
        self.assertIn(f'href="/campanhas/{second}-cadeiras-novas?de=igreja"><span><b>Cadeiras novas</b>', block)
        self.assertNotIn("Terceira aberta", block)
        self.assertNotIn("Retiro de jovens 2027", block)
        self.assertIn("Encerradas", block)
        self.assertIn("Cestas de Páscoa", block)
        self.assertNotIn("Rascunho", block)
        self.assertIn(f'<a href="/comunidade/g/{self.slug}/campanhas">Todas as campanhas da igreja (5)</a>', block)
        # visitante e quem segue veem o mesmo bloco
        self.run_sql("INSERT INTO group_members(group_id,user_id,role,created) VALUES(?,4,'membro',0)", (self.gid,))
        self.assertIn("Todas as campanhas da igreja (5)", self.page(self.caio, f"/comunidade/g/{self.slug}")[1])
        # a lista de todas, com as encerradas
        _, html = self.page(self.visitor, f"/comunidade/g/{self.slug}/campanhas")
        for cid in (self.cid, older, second, third, closed):
            self.assertIn(f"/campanhas/{cid}-", html)
        self.assertIn("Encerrada em", html)
        self.assertNotIn("Rascunho que ninguém vê", html)

    def test_block_bar_counts_the_reserve(self):
        """R$ 100 de itens e R$ 20 de reserva: com R$ 100, o item enche e a reserva não; a barra não fica cheia."""
        self.run_sql("DELETE FROM fund_plan_items WHERE campaign_id=? AND position>(SELECT MIN(position) FROM fund_plan_items WHERE campaign_id=?)",
                     (self.cid, self.cid))
        self.run_sql("UPDATE fund_plan_items SET planned_cents=10000 WHERE campaign_id=?", (self.cid,))
        for goal in (12000, None):                           # meta gravada (com a reserva) ou a soma dos itens mais a reserva
            self.run_sql("UPDATE fund_campaigns SET goal_cents=?, reserve_cents=2000 WHERE id=?", (goal, self.cid))
            if goal:
                self.donate(self.cid, 10000)
            _, html = self.page(self.visitor, f"/comunidade/g/{self.slug}")
            block = html[html.index('id="campanhas"'):html.index("</section>", html.index('id="campanhas"'))]
            bar = block[block.index('class="fp-bar"'):block.index("</div>", block.index('class="fp-bar"'))]
            self.assertIn('<i style="flex:10000" class="full">', bar, goal)
            self.assertIn('<i style="flex:2000"></i>', bar, goal)                          # a reserva, ainda vazia
            self.assertIn('aria-valuetext="R$ 100 de R$ 120, 83 por cento."', bar, goal)
            self.assertIn('<b class="num">R$ 100</b> de R$ 120', block, goal)
            with self.app.test_request_context():
                fb = fm.church_block(get_db(), {"id": self.gid, "slug": self.slug, "hidden": 0}, None)
            self.assertEqual((fb["prog"]["goal"], fb["prog"]["reached"], fb["prog"]["pct"]), (12000, False, 83), goal)

    def test_block_disappears_without_an_open_campaign(self):
        self.status(self.cid, "encerrada")
        _, html = self.page(self.visitor, f"/comunidade/g/{self.slug}")
        self.assertNotIn('id="fm-church-h"', html)
        _, html = self.page(self.visitor, f"/comunidade/g/{self.slug}/campanhas")
        self.assertIn("A Igreja Batista Esperança não tem campanha aberta agora.", html)
        self.assertIn("Telhado novo do templo", html)                                      # a encerrada continua na lista
        _, html = self.page(self.ana, f"/comunidade/g/{self.slug}/campanhas")
        self.assertRegex(html, r"Nenhuma campanha aberta\. A última encerrou em \d\d/\d\d/\d{4} e tem contas até \d\d/\d\d/\d{4}\.")
        self.assertIn(">Nova campanha</a>", html)
        # pausada, agendada ou suspensa também não fazem o bloco aparecer
        for status in ("pausada", "agendada", "suspensa"):
            self.status(self.cid, status)
            self.assertNotIn('id="fm-church-h"', self.page(self.visitor, f"/comunidade/g/{self.slug}")[1], status)

    def test_team_sees_where_to_start_a_campaign_without_an_open_one(self):
        """Sem campanha aberta, o público não vê o bloco, mas a equipe que cria vê "Começar uma campanha" no Início da
        página da igreja, e o dono do site vê onde fica a arrecadação da igreja."""
        self.status(self.cid, "encerrada")
        home = f"/comunidade/g/{self.slug}/arrecadacao"
        _, html = self.page(self.ana, f"/comunidade/g/{self.slug}")
        self.assertIn('id="fm-church-h"', html)
        self.assertIn(f'href="{home}#campanhas">Começar uma campanha</a>', html)
        self.assertNotIn("Contribuir", html.split('id="fm-church-h"')[1].split("</section>")[0])
        _, html = self.page(self.owner, f"/comunidade/g/{self.slug}")
        self.assertIn(f'href="{home}">Ver a arrecadação da igreja</a>', html)
        self.assertNotIn("Começar uma campanha", html)
        for client in (self.visitor, self.caio):
            self.assertNotIn('id="fm-church-h"', self.page(client, f"/comunidade/g/{self.slug}")[1])
        # o botão leva ao lugar em que a equipe começa a campanha
        self.assertIn(">Começar uma campanha</button>", self.page(self.ana, home)[1])

    def test_church_list_filter_and_mention(self):
        self.other_church()
        _, html = self.page(self.visitor, "/comunidade/igrejas?todas=1")
        self.assertIn("Campanha: Telhado novo do templo", html)
        self.assertIn("<b>Igreja do Caminho</b>", html)
        self.assertIn(">Com campanha aberta</a>", html)
        _, html = self.page(self.visitor, "/comunidade/igrejas?campanha=1")
        self.assertIn("Igreja Batista Esperança", html)
        self.assertNotIn("<b>Igreja do Caminho</b>", html)
        self.status(self.cid, "pausada")
        _, html = self.page(self.visitor, "/comunidade/igrejas?todas=1")
        self.assertNotIn("Campanha: Telhado", html)


class LiveStripTest(MapBase):
    def test_team_pins_a_campaign_of_its_own_church_and_the_strip_opens_the_sheet(self):
        live = ModuleOffTest.live_on(self)
        room = f"/comunidade/ao-vivo/{live}"
        _, html = self.page(self.ana, room)
        self.assertIn(f'action="/comunidade/ao-vivo/{live}/campanha"', html)                  # a caixa da equipe
        self.assertIn(">Telhado novo do templo</option>", html)
        self.assertNotIn("fixada pela igreja", html)
        # quem não é da equipe não fixa
        form = {"csrf_token": "tok", "acao": "fixar", "campanha": str(self.cid)}
        self.assertEqual(self.caio.post(room + "/campanha", data=form).status_code, 403)
        self.assertNotIn(f'action="/comunidade/ao-vivo/{live}/campanha"', self.page(self.caio, room)[1])
        r = self.ana.post(room + "/campanha", data=form)
        self.assertEqual((r.status_code, r.headers["Location"]), (303, room + "#equipe"))
        self.assertEqual(self.one("SELECT fund_campaign_id FROM lives WHERE id=?", (live,))["fund_campaign_id"], self.cid)
        _, html = self.page(self.visitor, room)
        strip = html[html.index('class="fp fm-live"'):]
        self.assertIn("<b>Telhado novo do templo</b><small>R$ 0 de R$ 42.000 · fixada pela igreja</small>", strip)
        self.assertIn(f'href="/campanhas/{self.cid}-telhado-novo-do-templo?de=live#contribuir" target="_blank" rel="noopener" data-fm-live-open>Contribuir</a>', strip)
        self.assertIn("data-fm-live-sheet", strip)
        self.assertIn(f'action="/campanhas/{self.cid}/contribuir"', strip)                    # passo 1 da folha, dentro da sala
        self.assertIn('<input type="hidden" name="de" value="live">', strip)
        self.assertIn("data-give-dialog", strip)                                              # passo 2
        self.assertIn('role="progressbar"', strip)
        self.assertRegex(html, r'<script src="/static/fund_give\.js[^"]*"></script><script src="/static/fund_map\.js')
        # tirar
        self.ana.post(room + "/campanha", data={"csrf_token": "tok", "acao": "tirar"})
        self.assertIsNone(self.one("SELECT fund_campaign_id FROM lives WHERE id=?", (live,))["fund_campaign_id"])
        self.assertNotIn("fixada pela igreja", self.page(self.visitor, room)[1])

    def test_strip_only_for_an_open_campaign_of_the_same_church(self):
        live = ModuleOffTest.live_on(self)
        room = f"/comunidade/ao-vivo/{live}"
        other = self.other_church()
        foreign = self.copy(title="Campanha de outra igreja", group_id=other)
        paused = self.copy(status="pausada", title="Pausada")
        for cid in (foreign, paused, 999999):
            self.ana.post(room + "/campanha", data={"csrf_token": "tok", "acao": "fixar", "campanha": str(cid)})
            self.assertIsNone(self.one("SELECT fund_campaign_id FROM lives WHERE id=?", (live,))["fund_campaign_id"], cid)
        # mesmo gravada direto no banco, campanha de outra igreja não vira faixa
        self.run_sql("UPDATE lives SET fund_campaign_id=? WHERE id=?", (foreign, live))
        self.assertNotIn("fixada pela igreja", self.page(self.visitor, room)[1])
        # a fixada que sai do ar (pausada, encerrada) some da faixa
        self.run_sql("UPDATE lives SET fund_campaign_id=? WHERE id=?", (self.cid, live))
        self.assertIn("fixada pela igreja", self.page(self.visitor, room)[1])
        for status in ("pausada", "encerrada", "suspensa"):
            self.status(self.cid, status)
            self.assertNotIn("fixada pela igreja", self.page(self.visitor, room)[1], status)
        self.status(self.cid, "aberta")
        self.run_sql("UPDATE groups SET hidden=1 WHERE id=?", (self.gid,))
        self.assertEqual(self.visitor.get(room).status_code, 404)


class HtmlTest(MapBase):
    def test_no_inline_event_handlers(self):
        live = ModuleOffTest.live_on(self)
        self.run_sql("UPDATE lives SET fund_campaign_id=? WHERE id=?", (self.cid, live))
        self.copy(status="encerrada", title="Encerrada")
        for client, path in ((self.visitor, "/campanhas"), (self.visitor, "/campanhas?ver=mapa"), (self.visitor, "/campanhas?perto=1"),
                             (self.visitor, "/campanhas?q=nada"), (self.visitor, f"/comunidade/g/{self.slug}"),
                             (self.visitor, f"/comunidade/g/{self.slug}/campanhas"), (self.ana, f"/comunidade/g/{self.slug}/campanhas"),
                             (self.visitor, "/comunidade/igrejas?todas=1"), (self.visitor, f"/comunidade/ao-vivo/{live}"),
                             (self.ana, f"/comunidade/ao-vivo/{live}")):
            _, html = self.page(client, path)
            self.assertIsNone(HANDLER.search(html), (path, HANDLER.search(html)))
            for tag in re.findall(r"<script\b[^>]*>", html):
                self.assertTrue("src=" in tag or "nonce=" in tag, (path, tag))
