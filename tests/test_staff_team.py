"""Equipe e papéis: convite com aceite, travas de quem gere a equipe, registro, painel e avisos."""
import staff
from core import get_db
from test_staff_permissions import EVA, StaffBase


class TeamTest(StaffBase):
    def papeis(self, who, **data):
        return self.post(who, self.url + "/equipe/papeis", **data)

    def member(self, user_id):
        return self.one("SELECT s.status, r.name FROM staff_members s JOIN staff_roles r ON r.id=s.role_id WHERE s.group_id=? AND s.user_id=?", (self.gid, user_id))

    def test_invite_needs_acceptance_and_notifies_both_sides(self):
        html = self.page("ana", self.url + "/equipe/papeis")
        for text in ("Equipe e papéis", "Responsável", "Administração (acesso antigo)", "Secretaria", "Moderação do chat", "Criar papel", "Enviar convite"):
            self.assertIn(text, html)
        self.assertEqual(self.papeis("ana", acao="convidar", handle="@Beto", papel=str(self.role_id("Secretaria"))).status_code, 303)
        self.assertEqual(tuple(self.member(3)), ("convidado", "Secretaria"))
        self.assertIn("Convite enviado", self.page("ana", self.url + "/equipe/papeis"))
        self.assertIn("convidou você para a equipe de", self.page("beto", "/comunidade/avisos"))
        self.assertEqual(self.c["beto"].get(self.url + "/igreja/membros").status_code, 404)          # sem aceite, sem poder
        for path in (self.url, self.url + "/equipe/papeis"):
            html = self.page("beto", path)
            self.assertIn("Você foi convidado para ser <b>Secretaria</b>", html)
            self.assertIn("Agora não", html)
        self.assertNotIn("Enviar convite", self.page("beto", self.url + "/equipe/papeis"))            # o convidado só vê o próprio convite
        r = self.papeis("beto", acao="aceitar")
        self.assertIn("/painel", r.headers["Location"])
        self.assertEqual(self.member(3)["status"], "ativo")
        self.assertEqual(self.c["beto"].get(self.url + "/igreja/membros").status_code, 200)
        self.assertEqual(self.c["beto"].get(self.url + "/equipe/registro").status_code, 403)          # Secretaria não gere a equipe
        self.assertIn("aceitou o convite para a equipe de", self.page("ana", "/comunidade/avisos"))
        self.assertNotIn("Você foi convidado", self.page("beto", self.url))
        self.assertIn("Gerenciar", self.page("beto", self.url))
        self.assertNotIn("Gerenciar", self.page("eva", self.url))
        self.assertEqual(self.papeis("beto", acao="aceitar").status_code, 404)                          # não há mais convite para aceitar

    def test_declining_and_cancelling_an_invite(self):
        rid = str(self.role_id("Mídia"))
        self.papeis("ana", acao="convidar", handle="beto", papel=rid)
        self.assertEqual(self.papeis("beto", acao="recusar").status_code, 303)
        self.assertIsNone(self.member(3))
        self.papeis("ana", acao="convidar", handle="beto", papel=rid)
        self.assertEqual(self.papeis("ana", acao="tirar", user_id="3").status_code, 303)
        self.assertIsNone(self.member(3))
        self.assertEqual(self.papeis("beto", acao="aceitar").status_code, 403)                          # convite cancelado: nada a aceitar, e ele nem é da equipe

    def test_who_can_be_invited(self):
        rid = str(self.role_id("Mídia"))
        self.sql("DELETE FROM group_members WHERE group_id=? AND user_id=?", (self.gid, EVA))
        for handle in ("eva", "ninguem", "ana", "davi", ""):        # não segue; não existe; a responsável; 'mod' antigo; vazio
            self.papeis("ana", acao="convidar", handle=handle, papel=rid)
        self.assertEqual(self.one("SELECT count(*) AS n FROM staff_members WHERE group_id=?", (self.gid,))["n"], 0)
        self.papeis("ana", acao="convidar", handle="beto", papel=rid)
        self.papeis("ana", acao="convidar", handle="beto", papel=str(self.role_id("Secretaria")))       # segundo convite não troca o primeiro
        self.assertEqual(self.member(3)["name"], "Mídia")
        # membro confirmado da igreja que deixou de seguir a página também pode ser convidado
        self.sql("""INSERT INTO church_members(group_id,user_id,status,visibility,consent_version,consent_at,requested_at)
                    VALUES(?,?,'ativo','igreja',1,1,1)""", (self.gid, EVA))
        self.papeis("ana", acao="convidar", handle="eva", papel=rid)
        self.assertEqual(self.member(EVA)["status"], "convidado")

    def test_blocked_person_is_not_invited(self):
        self.sql("INSERT INTO user_blocks(blocker_id,blocked_id,created) VALUES(3,2,0)")
        self.papeis("ana", acao="convidar", handle="beto", papel=str(self.role_id("Mídia")))
        self.assertIsNone(self.member(3))

    def test_team_limit(self):
        old = staff.MAX_TEAM
        staff.MAX_TEAM = 1
        self.addCleanup(setattr, staff, "MAX_TEAM", old)
        rid = str(self.role_id("Mídia"))
        self.papeis("ana", acao="convidar", handle="beto", papel=rid)
        self.papeis("ana", acao="convidar", handle="clara", papel=rid)
        self.assertIsNotNone(self.member(3))
        self.assertIsNone(self.member(4))

    def test_manager_cannot_climb_above_own_permissions(self):
        """Quem tem 'equipe' (sem ser o responsável) não dá, não cria e não edita nada com 'equipe' nem fora das próprias permissões."""
        coord = self.give(3, ["equipe", "membros", "chat"], "Coordenação")
        admin, secretaria, chat = self.role_id("Administração"), self.role_id("Secretaria"), self.role_id("Moderação do chat")
        self.give(4, list(staff.PERMS), "Administração")
        # dar papel
        self.assertEqual(self.papeis("beto", acao="convidar", handle="eva", papel=str(admin)).status_code, 403)        # contém 'equipe'
        self.assertEqual(self.papeis("beto", acao="convidar", handle="eva", papel=str(coord)).status_code, 403)        # o próprio papel contém 'equipe'
        self.assertEqual(self.papeis("beto", acao="convidar", handle="eva", papel=str(secretaria)).status_code, 403)   # 'editar' e 'publicar' ele não tem
        self.assertIsNone(self.member(EVA))
        self.assertEqual(self.papeis("beto", acao="convidar", handle="eva", papel=str(chat)).status_code, 303)         # dentro do que ele tem
        self.assertEqual(self.member(EVA)["name"], "Moderação do chat")
        self.assertEqual(self.papeis("beto", acao="trocar", user_id=str(EVA), papel=str(secretaria)).status_code, 403)
        self.assertEqual(self.member(EVA)["name"], "Moderação do chat")
        # criar e editar papel
        self.assertEqual(self.papeis("beto", acao="papel_criar", nome="Chefe", perm="equipe").status_code, 403)
        self.assertEqual(self.papeis("beto", acao="papel_criar", nome="Editor", perm="editar").status_code, 403)
        self.assertEqual(self.papeis("beto", acao="papel_salvar", papel=str(chat), perm=["chat", "moderar"]).status_code, 403)   # acrescentar o que não tem
        self.assertEqual(self.papeis("beto", acao="papel_salvar", papel=str(secretaria), perm="membros").status_code, 403)      # papel maior que ele
        self.assertEqual(self.papeis("beto", acao="papel_salvar", papel=str(coord), perm=["equipe", "membros", "chat", "editar"]).status_code, 403)
        self.assertEqual(self.papeis("beto", acao="papel_apagar", papel=str(self.role_id("Mídia"))).status_code, 403)
        self.assertEqual(self.one("SELECT perms FROM staff_roles WHERE id=?", (chat,))["perms"], "chat")
        self.assertEqual(self.one("SELECT perms FROM staff_roles WHERE id=?", (secretaria,))["perms"], "membros,eventos,editar,publicar")
        self.assertIsNone(self.one("SELECT 1 FROM staff_roles WHERE group_id=? AND name IN ('Chefe','Editor')", (self.gid,)))
        self.assertEqual(self.papeis("beto", acao="papel_criar", nome="Recepção", perm=["membros", "chat"]).status_code, 303)
        self.assertEqual(self.one("SELECT perms FROM staff_roles WHERE group_id=? AND name='Recepção'", (self.gid,))["perms"], "chat,membros")
        # mexer em gente
        self.assertEqual(self.papeis("beto", acao="tirar", user_id="4").status_code, 403)             # clara é Administração
        self.assertEqual(self.papeis("beto", acao="trocar", user_id="4", papel=str(chat)).status_code, 403)
        self.assertEqual(self.papeis("beto", acao="tirar", user_id="5").status_code, 403)             # 'mod' antigo: só o responsável
        self.assertEqual(self.papeis("beto", acao="tirar", user_id="2").status_code, 403)             # a responsável
        self.assertEqual(self.papeis("beto", acao="trocar", user_id="3", papel=str(chat)).status_code, 403)   # o próprio papel
        self.assertEqual(self.papeis("beto", acao="tirar", user_id="3").status_code, 403)
        self.assertEqual(self.member(4)["name"], "Administração")
        self.assertEqual(self.one("SELECT role FROM group_members WHERE group_id=? AND user_id=5", (self.gid,))["role"], "mod")
        # nem a Administração (que não é a responsável) dá ou edita papel com 'equipe', nem muda o próprio papel
        self.assertEqual(self.papeis("clara", acao="convidar", handle="autor", papel=str(admin)).status_code, 403)
        self.assertEqual(self.papeis("clara", acao="papel_salvar", papel=str(admin), perm="chat").status_code, 403)
        self.assertEqual(self.papeis("clara", acao="tirar", user_id="3").status_code, 403)            # beto tem 'equipe'
        self.assertEqual(self.papeis("clara", acao="trocar", user_id="4", papel=str(chat)).status_code, 403)
        self.assertEqual(self.papeis("clara", acao="tirar", user_id=str(EVA)).status_code, 303)       # mas tira quem está num papel sem 'equipe'
        # a tela só oferece o que o servidor aceita
        html = self.page("beto", self.url + "/equipe/papeis")
        self.assertNotIn('value="equipe"', html)
        self.assertNotIn('value="editar"', html)
        self.assertIn("Só o responsável pela página muda este papel.", html)

    def test_owner_manages_everything_and_roles_respect_limits(self):
        admin, chat = self.role_id("Administração"), self.role_id("Moderação do chat")
        self.assertEqual(self.papeis("ana", acao="convidar", handle="beto", papel=str(admin)).status_code, 303)
        self.papeis("beto", acao="aceitar")
        self.assertEqual(self.papeis("ana", acao="trocar", user_id="3", papel=str(chat)).status_code, 303)
        self.assertEqual(tuple(self.member(3)), ("ativo", "Moderação do chat"))
        self.assertEqual(self.c["beto"].get(self.url + "/editar").status_code, 403)                    # o poder mudou junto com o papel
        self.assertEqual(self.papeis("ana", acao="trocar", user_id="2", papel=str(chat)).status_code, 403)   # nem a responsável muda o próprio papel
        self.assertIsNone(self.member(2))
        # papel: nome repetido, sem permissão, permissão inventada, apagar com gente
        self.papeis("ana", acao="papel_criar", nome="secretaria", perm="chat")
        self.papeis("ana", acao="papel_criar", nome="Vazio")
        self.papeis("ana", acao="papel_criar", nome="Estranho", perm=["root", "chat"])
        self.assertEqual(self.one("SELECT count(*) AS n FROM staff_roles WHERE group_id=?", (self.gid,))["n"], len(staff.PRESETS) + 1)
        self.assertEqual(self.one("SELECT perms FROM staff_roles WHERE name='Estranho'")["perms"], "chat")
        self.papeis("ana", acao="papel_apagar", papel=str(chat))
        self.assertIsNotNone(self.one("SELECT 1 FROM staff_roles WHERE id=?", (chat,)))                # tem gente: não apaga
        self.papeis("ana", acao="tirar", user_id="3")
        self.papeis("ana", acao="papel_apagar", papel=str(chat))
        self.assertIsNone(self.one("SELECT 1 FROM staff_roles WHERE id=?", (chat,)))
        for i in range(staff.MAX_ROLES):
            self.papeis("ana", acao="papel_criar", nome=f"Papel {i}", perm="chat")
        self.assertEqual(self.one("SELECT count(*) AS n FROM staff_roles WHERE group_id=?", (self.gid,))["n"], staff.MAX_ROLES)
        self.assertEqual(self.papeis("ana", acao="inventada").status_code, 400)

    def test_legacy_mod_keeps_power_and_owner_can_convert(self):
        self.assertEqual(self.c["davi"].get(self.url + "/editar").status_code, 200)
        self.assertEqual(self.c["davi"].get(self.url + "/igreja/membros").status_code, 200)
        self.assertEqual(self.c["davi"].get(self.url + "/painel").status_code, 200)
        html = self.page("davi", self.url + "/equipe/papeis")                                          # vê a equipe, não gere
        self.assertIn("Administração (acesso antigo)", html)
        self.assertNotIn("Enviar convite", html)
        self.assertEqual(self.papeis("davi", acao="papel_criar", nome="X", perm="chat").status_code, 403)
        chat = self.role_id("Moderação do chat")
        self.assertEqual(self.papeis("ana", acao="trocar", user_id="5", papel=str(chat)).status_code, 303)
        self.assertEqual(self.one("SELECT role FROM group_members WHERE group_id=? AND user_id=5", (self.gid,))["role"], "membro")
        self.assertEqual(tuple(self.member(5)), ("ativo", "Moderação do chat"))
        self.assertEqual(self.c["davi"].get(self.url + "/editar").status_code, 403)

    def test_leaving_drops_the_role(self):
        self.give(3, ["membros"], "Recepção")
        self.give(4, ["membros"], "Recepção")
        self.assertEqual(self.papeis("beto", acao="sair").status_code, 303)
        self.assertIsNone(self.member(3))
        self.assertEqual(self.c["beto"].get(self.url + "/painel").status_code, 403)
        self.post("clara", self.url + "/sair")                       # deixar de seguir a página tira da equipe
        self.assertIsNone(self.member(4))
        self.assertEqual(self.c["clara"].get(self.url + "/igreja/membros").status_code, 404)
        self.assertEqual(self.papeis("eva", acao="sair").status_code, 403)

    def test_log_records_actions_without_naming_refused_people(self):
        self.give(3, ["membros", "moderar"], "Recepção")
        for status, action in (("pendente", "aprovar"), ("pendente", "recusar"), ("ativo", "remover")):
            self.sql("DELETE FROM church_members WHERE user_id=?", (EVA,))
            self.sql("""INSERT INTO church_members(group_id,user_id,status,visibility,consent_version,consent_at,requested_at)
                        VALUES(?,?,?,'igreja',1,1,1)""", (self.gid, EVA, status))
            self.post("beto", f"{self.url}/igreja/membros/{EVA}", acao=action)
        pid = self.new_post(hidden=2)
        self.post("beto", f"{self.url}/aprovar/{pid}", acao="publicar")
        self.post("beto", f"/comunidade/p/{pid}/apagar")
        self.post("ana", self.url + "/editar", name="Igreja Batista Esperança", about="novo texto")
        self.papeis("ana", acao="convidar", handle="clara", papel=str(self.role_id("Mídia")))
        actions = [r["action"] for r in self._rows("SELECT action FROM staff_log WHERE group_id=? ORDER BY id", (self.gid,))]
        self.assertEqual(actions, ["membro_confirmado", "membro_recusado", "membro_removido", "post_aprovado", "post_retirado", "dados_editados", "equipe_convite"])
        notes = " ".join(r["note"] + r["action"] for r in self._rows("SELECT action, note FROM staff_log"))
        for name in ("Eva", "eva", "Clara", "clara", str(EVA)):
            self.assertNotIn(name, notes)
        html = self.page("ana", self.url + "/equipe/registro")
        for text in ("<b>Beto</b> (Recepção) confirmou um pedido de membro", "recusou um pedido de membro", "removeu um membro da igreja",
                     "<b>Ana</b> (Responsável) convidou uma pessoa para a equipe: Mídia"):
            self.assertIn(text, html)
        self.assertNotIn("Eva", html.split('<ul class="st-log">')[1].split("</ul>")[0])
        self.assertEqual(self.c["beto"].get(self.url + "/equipe/registro").status_code, 403)

    def _rows(self, statement, args=()):
        with self.app.app_context():
            return [dict(r) for r in get_db().execute(statement, args)]

    def test_log_pages_by_fifty(self):
        for i in range(60):
            self.sql("INSERT INTO staff_log(group_id,actor_id,action,note,created) VALUES(?,2,'papel_criado',?,?)", (self.gid, f"n{i:02d}", 2000000000 + i))
        first = self.page("ana", self.url + "/equipe/registro")
        self.assertEqual(first.count("criou um papel"), 50)
        self.assertIn("n59", first)
        self.assertNotIn("n09", first)
        self.assertIn("Ver mais antigos", first)
        last = self.one("SELECT id FROM staff_log WHERE note='n10'")["id"]
        second = self.page("ana", f"{self.url}/equipe/registro?antes={last}")
        self.assertEqual(second.count("criou um papel"), 10)
        self.assertNotIn("Ver mais antigos", second)

    def test_panel_shows_only_what_the_role_allows(self):
        self.give(3, ["membros"], "Recepção")
        self.give(4, ["publicar", "lives"], "Mídia nova")
        self.sql("""INSERT INTO church_members(group_id,user_id,status,visibility,consent_version,consent_at,requested_at)
                    VALUES(?,?,'pendente','igreja',1,1,1)""", (self.gid, EVA))
        self.new_post(hidden=2)
        beto, clara, ana = (self.page(who, self.url + "/painel").split('<div class="sp-col st">')[1].split("<footer")[0] for who in ("beto", "clara", "ana"))
        self.assertIn("1 pedido de membro", beto)
        self.assertNotIn("publicação esperando", beto)
        for text in ("Membros", "Convite (link e QR)", "Convide a igreja"):
            self.assertIn(text, beto)
        for text in ("Cultos e endereço", "Equipe e papéis", "Transmissões", "Publicações automáticas", "Registro da equipe", "Cursos"):
            self.assertNotIn(text, beto)
        self.assertNotIn("Para resolver agora", clara)
        for text in ("Transmissões", "Publicações automáticas"):
            self.assertIn(text, clara)
        for text in ("pedido de membro", "Membros</strong>", "Cultos e endereço", "Eventos"):
            self.assertNotIn(text, clara)
        for text in ("1 pedido de membro", "1 publicação esperando", "Deixe a página pronta", "Endereço e mapa", "Capa e logo", "Mais horários",
                     "Monte a equipe", "Cultos e endereço", "Nome, imagens e contato", "Equipe e papéis", "Transmissões", "Cursos", "Eventos", "Registro da equipe"):
            self.assertIn(text, ana)
        # publicações automáticas: grava e respeita a permissão
        self.assertEqual(self.post("clara", self.url + "/painel/automaticas", auto_curso_marco="1").status_code, 303)
        with self.app.app_context():
            self.assertEqual(staff.autopost_settings(get_db(), self.gid), {"curso_publicado": False, "curso_marco": True, "live": False, "campanha": False})
        self.assertEqual(self.post("beto", self.url + "/painel/automaticas", auto_live="1").status_code, 403)

    def test_church_request_notifies_only_who_handles_members(self):
        self.give(3, ["membros"], "Recepção")
        self.give(4, ["moderar", "chat"], "Moderação nova")
        self.post("eva", self.url + "/igreja/entrar", consentimento="1", visibilidade="igreja")
        for who, told in (("ana", True), ("davi", True), ("beto", True), ("clara", False)):
            with self.subTest(who=who):
                self.assertEqual("pediu para ser membro" in self.page(who, "/comunidade/avisos"), told)
        self.assertIn("1 novo", self.page("beto", self.url))
        self.assertNotIn("Membros e pedidos", self.page("clara", self.url))

    def test_member_with_eu_visibility_is_seen_by_who_handles_members(self):
        self.give(3, ["membros"], "Recepção")
        self.give(4, ["publicar"], "Avisos")
        self.sql("""INSERT INTO church_members(group_id,user_id,status,visibility,consent_version,consent_at,requested_at,role)
                    VALUES(?,?,'ativo','eu',1,1,1,'lider')""", (self.gid, EVA))
        self.assertIn("Eva Silva", self.page("beto", self.url))            # liderança: quem cuida dos membros vê
        self.assertNotIn("Eva Silva", self.page("clara", self.url))        # outro papel da equipe não vê vínculo privado

    def test_publishing_roles_post_as_page_and_skip_approval(self):
        self.sql("UPDATE group_details SET post_mode='aprovacao' WHERE group_id=?", (self.gid,))
        self.give(3, ["publicar"], "Avisos")
        self.sql("""INSERT INTO church_members(group_id,user_id,status,visibility,consent_version,consent_at,requested_at)
                    VALUES(?,?,'ativo','igreja',1,1,1)""", (self.gid, EVA))
        self.post("beto", "/comunidade/publicar", body="aviso da equipe", group=self.slug)
        self.post("eva", "/comunidade/publicar", body="aviso de membro", group=self.slug)
        rows = {r["body"]: r for r in self._rows("SELECT body, as_page, hidden FROM posts WHERE group_id=?", (self.gid,))}
        self.assertEqual((rows["aviso da equipe"]["as_page"], rows["aviso da equipe"]["hidden"]), (1, 0))
        self.assertEqual((rows["aviso de membro"]["as_page"], rows["aviso de membro"]["hidden"]), (0, 2))
