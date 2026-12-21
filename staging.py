"""Ambiente de homologação. Só existe quando STAGING=1 (nunca na produção).

Mostra uma faixa "HOMOLOGAÇÃO", pede aos buscadores para não indexar, usa um banco temporário com contas e dados de exemplo e
oferece /homologacao para entrar com um toque como o dono, a Ana (organizadora) ou o Beto. Nada aqui toca em dados reais.
"""
import os
import time
from datetime import datetime, timedelta

from flask import Blueprint, abort, redirect, render_template, request, session, url_for

import accounts
from core import get_db

bp = Blueprint("staging", __name__)
OWNER_SUB = "staging-dono"
PEOPLE = (("dono", "Dono do site", OWNER_SUB, "dono@homologacao.invalid"),
          ("ana", "Ana Souza", "staging-ana", "ana@homologacao.invalid"),
          ("beto", "Beto Lima", "staging-beto", "beto@homologacao.invalid"),
          ("clara", "Clara Ribeiro", "staging-clara", "clara@homologacao.invalid"))


def active():
    return os.getenv("STAGING") == "1"


def seed(db):
    """Cria as contas de exemplo uma vez por banco."""
    if db.execute("SELECT 1 FROM users WHERE google_sub=?", (OWNER_SUB,)).fetchone():
        return
    with db:
        for i, (_key, name, sub, email) in enumerate(PEOPLE, start=1):
            db.execute("INSERT INTO users(google_sub,email,name,phone_e164,tutorial_seen) VALUES(?,?,?,?,1)", (sub, email, name, f"+55119876543{i:02d}"))
        db.execute("INSERT OR REPLACE INTO community_settings(key,value) VALUES('enabled','1')")
        from events import BRT
        day = datetime.now(BRT).replace(hour=19, minute=0, second=0, microsecond=0)
        rows = (("Culto de domingo", "culto", 2, 1, -26.3044, -48.8487, "Centro, Joinville", "Rua do Príncipe, 100", 1, 0, "Culto de celebração para toda a família."),
                ("Estudo bíblico de Romanos", "estudo", 2, 2, -23.5614, -46.6559, "Bela Vista, São Paulo", "Av. Paulista, 900", 1, 0, "Estudo semanal. Traga sua Bíblia."),
                ("Célula na casa da Ana", "familia", 2, 3, -22.9068, -43.1729, "Botafogo, Rio de Janeiro", "Rua Voluntários da Pátria, 45, apto 3", 0, 0, "Encontro pequeno em casa. O endereço aparece para quem confirmar."),
                ("Curso de Teologia Básica (online)", "estudo", 3, 4, 0, 0, "Online", "", 1, 1, "Aulas ao vivo pelo YouTube, com material de apoio."))
        sunday = (6 - day.weekday()) % 7 or 7          # próximo domingo (nunca hoje, para o culto não "começar" já passado)
        wednesday = (2 - day.weekday()) % 7 or 7
        for title, cat, owner, ahead, lat, lng, place, address, exact, online, text in rows:
            ahead = {"Culto de domingo": sunday, "Estudo bíblico de Romanos": wednesday}.get(title, ahead)
            start = int((day + timedelta(days=ahead)).timestamp())
            db.execute("INSERT INTO events(user_id,title,description,category,starts_at,place,address,lat,lng,exact,created,online) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                       (owner, title, text, cat, start, place, address, lat, lng, exact, int(time.time()), online))


def seed_social(db):
    """Algumas publicações, uma comunidade e uma página para a homologação não nascer vazia."""
    _seed_birthdates(db)
    _seed_journey(db)
    if db.execute("SELECT 1 FROM posts LIMIT 1").fetchone():
        return
    now = int(time.time())
    with db:
        for uid, handle, name in ((1, "dono", "Dono do site"), (2, "ana_souza", "Ana Souza"), (3, "beto_lima", "Beto Lima"), (4, "clara_ribeiro", "Clara Ribeiro")):
            db.execute("INSERT OR IGNORE INTO user_profiles(user_id) VALUES(?)", (uid,))
            db.execute("UPDATE user_profiles SET handle=?, display_name=?, bio=?, city=?, visibility='members', updated_at=? WHERE user_id=?",
                       (handle, name, "Bem-vindo(a) à comunidade!" if uid == 2 else "", "Joinville" if uid == 2 else "", now, uid))
        db.execute("INSERT INTO groups(kind,slug,name,about,owner_id,created) VALUES('comunidade','jovens-da-esperanca','Jovens da Esperança','Grupo de jovens: estudos, louvor e amizade.',2,?)", (now,))
        db.execute("INSERT INTO groups(kind,slug,name,about,owner_id,created) VALUES('pagina','igreja-esperanca','Igreja Esperança','Página oficial: avisos, cultos e eventos.',2,?)", (now,))
        for gid, uid, role in ((1, 2, "dono"), (1, 3, "membro"), (2, 2, "dono"), (2, 3, "membro"), (2, 4, "membro")):
            db.execute("INSERT INTO group_members(group_id,user_id,role,created) VALUES(?,?,?,?)", (gid, uid, role, now))
        rows = ((2, None, 0, "post", "Que alegria ver essa comunidade nascendo! Deus seja louvado.", 23, now - 7200),
                (3, None, 0, "oracao", "Peço oração pela minha mãe, que fará uma cirurgia na quinta-feira.", None, now - 5400),
                (2, 2, 1, "post", "Culto de domingo às 18h. Traga um amigo!", None, now - 3600),
                (4, 1, 0, "post", "Quem vem para o estudo de quarta?", None, now - 1800),
                (4, 2, 0, "oracao", "Orem pelo meu novo emprego, começo na segunda.", None, now - 9000),
                (3, 2, 0, "oracao", "Pela viagem missionária dos jovens em janeiro: saúde e recursos.", None, now - 8000),
                (2, 2, 0, "oracao", "Pela recuperação do irmão Jorge, internado desde sábado.", None, now - 6 * 86400))
        for uid, gid, as_page, kind, body, verse, created in rows:
            db.execute("INSERT INTO posts(user_id,group_id,as_page,kind,body,verse_id,created) VALUES(?,?,?,?,?,?,?)", (uid, gid, as_page, kind, body, verse, created))
        db.execute("INSERT INTO post_likes(post_id,user_id,created) VALUES(1,3,?),(1,4,?),(2,2,?),(2,4,?)", (now, now, now, now))
        db.execute("INSERT INTO post_comments(post_id,user_id,body,created) VALUES(2,2,'Estou orando por ela, irmão. Deus no controle!',?)", (now,))
        # um pedido da igreja já respondido (vira testemunho) e o diário de oração da Ana
        db.execute("UPDATE posts SET answered_at=?, answer='O Jorge teve alta ontem. Obrigada a todos que oraram!' WHERE body LIKE 'Pela recuperação do irmão Jorge%'", (now - 86400,))
        db.execute("INSERT INTO post_likes(post_id,user_id,created) SELECT id,3,? FROM posts WHERE body LIKE 'Pela recuperação do irmão Jorge%'", (now,))
        for kind, person, body, ago in (("pedido", "Minha mãe", "Que a cirurgia de quinta corra bem e a recuperação seja rápida.", 3),
                                        ("pedido", "Pedro do trabalho", "Que ele encontre paz no casamento.", 9),
                                        ("pedido", "", "Sabedoria para liderar a reunião de líderes.", 1),
                                        ("gratidao", "", "Pelo batismo de domingo e pelas doze vidas.", 2)):
            db.execute("INSERT INTO prayer_journal(user_id,kind,person,body,created) VALUES(2,?,?,?,?)", (kind, person, body, now - ago * 86400))
        # Ana e Beto são amigos, Beto e Clara também; Clara pediu amizade ao dono. Assim aparecem pedidos e amigos de amigos.
        db.execute("INSERT OR IGNORE INTO friendships(a,b,requested_by,status,created,accepted) VALUES(2,3,2,'amigos',?,?),(3,4,3,'amigos',?,?)", (now,) * 4)
        db.execute("INSERT OR IGNORE INTO friendships(a,b,requested_by,status,created) VALUES(1,4,4,'pendente',?)", (now,))
        db.execute("INSERT INTO notifications(user_id,kind,actor_id,created) VALUES(1,'pedido',4,?)", (now,))
        # O dono e a Ana já são amigos e conversam (mensagens diretas): uma conversa com versículo e um pedido enviados.
        db.execute("INSERT OR IGNORE INTO friendships(a,b,requested_by,status,created,accepted) VALUES(1,2,2,'amigos',?,?)", (now, now))
        db.execute("INSERT INTO dm_threads(a,b,created,updated) VALUES(1,2,?,?)", (now - 4000, now - 600))
        for sender, body, kind, ref, ago in ((2, "Oi! Vi que você entrou na comunidade. Seja bem-vindo!", "texto", None, 4000),
                                             (1, "Obrigado, Ana! Estou conhecendo tudo por aqui.", "texto", None, 3500),
                                             (2, "Lembrei de você hoje.", "versiculo", 1, 1200),
                                             (2, "Se puder, ore pela mãe do Beto também.", "post", 2, 600)):
            db.execute("INSERT INTO dm_messages(thread_id,sender_id,body,kind,ref,created) VALUES(1,?,?,?,?,?)", (sender, body, kind, ref, now - ago))
        db.execute("INSERT INTO dm_state(thread_id,user_id,last_read) VALUES(1,1,2),(1,2,4)")
        # Caderno do dono: duas marcações na Bíblia e uma página com texto, marcação e passagem.
        for book, ch, v, color, title, body in (("JHN", 3, 16, "gold", "O centro de tudo", "Deus amou primeiro, antes de qualquer resposta minha."),
                                                ("PSA", 23, 1, "sage", "", "Ler em dias difíceis.")):
            db.execute("""INSERT INTO bible_notes(user_id,book,chapter,start_verse,end_verse,color,title,body,created_at,updated_at)
                          VALUES(1,?,?,?,?,?,?,?,?,?)""", (book, ch, v, v, color, title, body, now - 7200, now - 7200))
        content = ("<h2>Nicodemos, de noite</h2>"
                   "<p>Nicodemos vem de noite. Jesus não começa pela regra, começa pelo <strong>nascer de novo</strong>.</p>"
                   '<figure data-embed="marcacao" data-ref="1"></figure>'
                   "<p>O versículo mais conhecido vem logo depois de uma conversa difícil. O amor vem <em>antes</em> da resposta.</p>"
                   '<figure data-embed="passagem" data-ref="JHN.3.17.18"></figure>'
                   "<h3>Para o grupo de quarta</h3>"
                   "<ul><li>O que muda quando o amor vem antes da resposta?</li><li>Onde você se vê na conversa de Nicodemos?</li></ul>"
                   "<blockquote>Ler em voz alta antes de começar.</blockquote>")
        db.execute("INSERT INTO notebook_pages(user_id,title,about,content,created,updated) VALUES(1,'Estudo de João 3','Para o grupo de quarta',?,?,?)",
                   (content, now - 5000, now - 900))
        # A Igreja Esperança é uma igreja: endereço, cultos e membros (Ana pastora, Beto membro, Clara aguardando).
        db.execute("""INSERT OR IGNORE INTO church_profiles(group_id,name_key,denomination,district,district_key,city,city_key,uf,address,lat,lng,
                      join_policy,members_list,created_by,created) VALUES(2,'esperanca','Batista','Centro','centro','Joinville','joinville','SC',
                      'Rua do Príncipe, 500',-26.3044,-48.8456,'aprovacao','membros',2,?)""", (now,))
        services = ((6, "09:00", "escola", "Escola bíblica", "Classes por idade. Neste trimestre: o livro de Atos.", "Prof. Marcos", "", None, "", "Salas do anexo", "", "aberto"),
                    (6, "18:00", "culto", "Culto da família", "Louvor, palavra e ceia no primeiro domingo do mês. Há sala para as crianças.", "Pra. Ana Souza", "", None, "familias", "", "https://youtube.com/@igrejaesperanca", "aberto"),
                    (2, "20:00", "oracao", "", "Uma hora de oração pelos pedidos da igreja e da cidade.", "", "Ministério de intercessão", None, "", "", "", "aberto"),
                    (4, "20:00", "jovens", "", "Louvor, estudo e lanche no fim.", "Beto Lima", "Jovens", 1, "jovens", "", "", "aberto"),
                    (0, "20:00", "lideres", "", "Planejamento do mês e oração pelos líderes de célula.", "Pra. Ana Souza", "", None, "lideres", "Sala pastoral", "", "membros"))
        for row in services:
            db.execute("""INSERT INTO church_services(group_id,weekday,time,kind,label,description,leader,ministry,ministry_group,audience,place,stream_url,access)
                          VALUES(2,?,?,?,?,?,?,?,?,?,?,?,?)""", row)
        for uid, status, role, title in ((2, "ativo", "pastor", "Pastora"), (3, "ativo", "membro", ""), (4, "pendente", "membro", "")):
            db.execute("""INSERT OR IGNORE INTO church_members(group_id,user_id,status,role,role_title,is_primary,visibility,consent_version,consent_at,requested_at,approved_at)
                          VALUES(2,?,?,?,?,1,'igreja',1,?,?,?)""", (uid, status, role, title, now, now, now if status == "ativo" else None))
        db.execute("INSERT OR IGNORE INTO church_links(church_id,group_id,created) VALUES(2,1,?)", (now,))
        db.execute("UPDATE groups SET invite_code='convite-esperanca' WHERE id=2 AND invite_code IS NULL")
        _seed_timeline(db, now)
    _seed_marco(db)
    _seed_team_courses_lives(db)
    _seed_fundraising(db)


def _seed_timeline(db, now):
    """Linha do tempo: o dono participa dos dois lugares (com publicações novas esperando), eventos em nome deles,
    um tema, uma enquete, uma citação e um repost, para a demonstração mostrar tudo funcionando."""
    for gid in (1, 2):
        db.execute("INSERT OR IGNORE INTO group_members(group_id,user_id,role,created,notify) VALUES(?,1,'membro',?,'tudo')", (gid, now - 7 * 86400))
    db.execute("UPDATE events SET group_id=2 WHERE title='Culto de domingo'")
    db.execute("UPDATE events SET group_id=1 WHERE title='Estudo bíblico de Romanos'")
    db.execute("INSERT OR IGNORE INTO group_details(group_id) VALUES(1),(2)")
    db.execute("UPDATE group_details SET city='Joinville' WHERE group_id=1")
    db.execute("UPDATE posts SET body='Que alegria ver essa comunidade nascendo! Deus seja louvado. #gratidão', audience='publico' WHERE id=1")
    db.execute("INSERT OR IGNORE INTO post_tags(post_id,tag,label) VALUES(1,'gratidao','gratidão')")
    db.execute("UPDATE posts SET body='Quem vem para o estudo de quarta? Vamos fechar **Romanos 8**. #estudodequarta' WHERE id=4")
    db.execute("INSERT OR IGNORE INTO post_tags(post_id,tag,label) VALUES(4,'estudodequarta','estudodequarta')")
    db.execute("INSERT INTO polls(post_id,ends_at) VALUES(4,?)", (now + 2 * 86400,))
    for pos, text in enumerate(("Vou presencial", "Vou online", "Essa semana não consigo")):
        db.execute("INSERT INTO poll_options(post_id,pos,text) VALUES(4,?,?)", (pos, text))
    db.execute("INSERT INTO poll_votes(post_id,user_id,option_id,created) VALUES(4,2,1,?),(4,3,2,?)", (now, now))
    cursor = db.execute("""INSERT INTO posts(user_id,kind,body,created,audience,quote_id) VALUES(3,'post',
                           'Amém. Li isso hoje cedo, antes de sair para o trabalho, e mudou o meu dia. Obrigado, @ana_souza. #gratidão',?,'publico',1)""", (now - 2400,))
    db.execute("INSERT OR IGNORE INTO post_tags(post_id,tag,label) VALUES(?,'gratidao','gratidão')", (cursor.lastrowid,))
    db.execute("INSERT OR IGNORE INTO post_mentions(post_id,user_id) VALUES(?,2)", (cursor.lastrowid,))
    db.execute("INSERT OR IGNORE INTO post_reposts(post_id,user_id,created) VALUES(1,4,?)", (now - 2000,))


def _seed_journey(db):
    """Ana tem uma jornada de exemplo: 40 dias de histórico, uma trilha concluída com caderno, outra em andamento
    e um marco compartilhado. Serve para ver trilhas, conquistas, mascotes e o perfil sem precisar de semanas de uso."""
    if db.execute("SELECT 1 FROM journey_events WHERE user_id=2 LIMIT 1").fetchone():
        return
    from datetime import timedelta
    import journey
    from reading_plans import PLANS
    today = journey.today()
    done_plan, open_plan = PLANS["paz-para-a-mente"], PLANS["jesus-em-marcos"]
    events, plan_rows, notes = [], [], []
    skip = {13, 14, 15, 16, 17, 18, 19, 20, 3}          # uma pausa longa (recomeço) e um dia coberto pelo descanso
    for back in range(40, -1, -1):
        if back in skip or back == 0:
            continue
        day = (today - timedelta(back)).isoformat()
        events += [(2, day, "verse_read", str(back), 10, ""), (2, day, "quiz", "", 20, "🟩🟩🟩🟩🟥")]
        if back % 4 == 0:
            events.append((2, day, "mood", ("ansioso", "grato", "cansado", "alegre", "com-medo", "sem-rumo")[back // 4 % 6], 5, ""))
    for i, reading in enumerate(done_plan.readings):
        day = (today - timedelta(32 - i)).isoformat()
        events.append((2, day, "plan_day", f"{done_plan.slug}:{reading.key}", 15, ""))
        plan_rows.append((2, done_plan.slug, reading.key))
        if i in (0, 2, 3):
            notes.append((2, done_plan.slug, reading.key, ("Quero presença mais do que respostas.", "Entreguei a preocupação com o trabalho.",
                                                            "Agradecer no meio do pedido mudou o tom da oração.")[(0, 2, 3).index(i)], day))
    events.append((2, (today - timedelta(32 - len(done_plan.readings) + 1)).isoformat(), "trail_done", done_plan.slug, 30, ""))
    for i, reading in enumerate(open_plan.readings[:3]):
        day = (today - timedelta(3 - i if i else 4)).isoformat()
        events.append((2, day, "plan_day", f"{open_plan.slug}:{reading.key}", 15, ""))
        plan_rows.append((2, open_plan.slug, reading.key))
    with db:
        db.executemany("INSERT OR IGNORE INTO journey_events(user_id,day,kind,ref,xp,detail) VALUES(?,?,?,?,?,?)", events)
        db.executemany("INSERT OR IGNORE INTO reading_plan_days(user_id,plan_slug,reading_key) VALUES(?,?,?)", plan_rows)
        db.executemany("INSERT OR IGNORE INTO trail_notes(user_id,plan_slug,reading_key,body,updated) VALUES(?,?,?,?,?)", notes)
        db.execute("INSERT OR IGNORE INTO journey_prefs(user_id, visibility) VALUES(2,'todos')")


def _seed_team_courses_lives(db):
    """Equipe com papéis, um curso com aulas e duas transmissões (uma ao vivo, uma agendada) na Igreja Esperança."""
    if db.execute("SELECT 1 FROM lives LIMIT 1").fetchone() or not db.execute("SELECT 1 FROM groups WHERE id=2 AND slug='igreja-esperanca'").fetchone():
        return
    import staff
    now = int(time.time())
    roles = {r["preset"]: r["id"] for r in staff.roles(db, 2)}
    with db:
        # Beto cuida da mídia; Clara recebeu convite para moderar o chat e ainda não respondeu.
        db.execute("INSERT OR IGNORE INTO staff_members(group_id,user_id,role_id,status,invited_by,created) VALUES(2,3,?,'ativo',2,?)", (roles["midia"], now))
        db.execute("INSERT OR IGNORE INTO staff_members(group_id,user_id,role_id,status,invited_by,created) VALUES(2,4,?,'convidado',2,?)", (roles["chat"], now))
        db.execute("INSERT INTO notifications(user_id,kind,actor_id,ref,created) VALUES(4,'equipe_convite',2,2,?)", (now,))
        cur = db.execute("""INSERT INTO courses(group_id,title,summary,audience,level,status,created_by,created,updated,published)
                            VALUES(2,'As parábolas do Reino','Três histórias que Jesus contou para explicar como Deus age. Uma aula curta por parábola.',
                            'Quem está começando a ler os evangelhos','iniciante','publicado',2,?,?,?)""", (now - 5 * 86400, now, now - 4 * 86400))
        course = cur.lastrowid
        lessons = (("O semeador", "Mateus 13:1-9", "A mesma semente cai em quatro terrenos. A pergunta da parábola não é sobre a semente, é sobre o chão.",
                    "Que tipo de terreno tem sido o seu coração nesta semana?", "https://youtu.be/dQw4w9WgXcQ"),
                   ("O grão de mostarda", "Mateus 13:31-32", "O Reino começa pequeno, quase invisível, e cresce até dar abrigo.",
                    "Que começo pequeno você tem desprezado?", ""),
                   ("O tesouro escondido", "Mateus 13:44", "Quem acha o tesouro vende tudo com alegria. Não é perda, é troca.",
                    "O que você seguraria com menos força se enxergasse o tesouro?", ""))
        from shop import video_ref
        for pos, (title, passage, body, question, video) in enumerate(lessons, 1):
            db.execute("""INSERT INTO course_lessons(course_id,pos,title,passage,body,video,question,minutes,status,section)
                          VALUES(?,?,?,?,?,?,?,10,'publicada','')""", (course, pos, title, passage, body, video_ref(video) if video else "", question))
        db.execute("INSERT INTO course_enrollments(user_id,course_id,created) VALUES(3,?,?)", (course, now - 2 * 86400))
        first = db.execute("SELECT id FROM course_lessons WHERE course_id=? ORDER BY pos LIMIT 1", (course,)).fetchone()["id"]
        db.execute("INSERT INTO course_progress(user_id,lesson_id,course_id,done,note) VALUES(3,?,?,?,'')", (first, course, now - 86400))
        db.execute("INSERT INTO posts(user_id,group_id,as_page,kind,body,created,audience,course_id) VALUES(2,2,1,'post',?,?, 'publico', ?)",
                   ("Curso novo: As parábolas do Reino. 3 aulas.", now - 4 * 86400, course))
        # Transmissões: o culto de agora (ao vivo, com conversa) e o de domingo que vem (agendado).
        from events import BRT
        day = datetime.now(BRT).replace(hour=18, minute=0, second=0, microsecond=0)
        sunday = int((day + timedelta(days=(6 - day.weekday()) % 7 or 7)).timestamp())
        ref = video_ref("https://www.youtube.com/watch?v=jfKfPfyJRdk")
        for title, starts, status, started in (("Culto da família: A esperança que não decepciona", now - 1200, "ao_vivo", now - 1200),
                                               ("Culto da família de domingo", sunday, "agendada", None)):
            cur = db.execute("""INSERT INTO lives(group_id,title,description,video_ref,starts_at,status,started_at,weekly,created_by,created)
                                VALUES(2,?,?,?,?,?,?,?,2,?)""",
                             (title, "Louvor, palavra e oração. Participe pela conversa e deixe o seu pedido.", ref, starts, status, started,
                              1 if status == "agendada" else 0, now))
            live = cur.lastrowid
            post = db.execute("INSERT INTO posts(user_id,group_id,as_page,kind,body,created,audience,live_id) VALUES(2,2,1,'post',?,?, 'publico', ?)",
                              (f"Transmissão: {title}.", now - 1800, live)).lastrowid
            db.execute("UPDATE lives SET post_id=? WHERE id=?", (post, live))
            if status == "ao_vivo":
                for uid, body, ago in ((2, "Boa noite, igreja! Sejam bem-vindos.", 900), (3, "Boa noite! Assistindo de Joinville.", 700),
                                       (4, "Que louvor lindo.", 300)):
                    db.execute("INSERT INTO live_messages(live_id,user_id,kind,body,created) VALUES(?,?,'msg',?,?)", (live, uid, body, now - ago))
            else:
                db.execute("INSERT INTO live_interest(live_id,user_id,mode,created) VALUES(?,3,'online',?)", (live, now))


def _seed_fundraising(db):
    """Arrecadação: a Igreja Esperança liberada com uma campanha andando, uma encerrada e um rascunho; outra igreja esperando
    análise no painel do dono. A taxa de 5% é só exemplo desta demonstração: no site ela nasce sem valor."""
    if db.execute("SELECT 1 FROM fund_campaigns LIMIT 1").fetchone() or not db.execute("SELECT 1 FROM church_profiles WHERE group_id=2").fetchone():
        return
    now, day = int(time.time()), 86400
    with db:
        for key, value in (("enabled", "1"), ("fee_bps", "500"), ("fee_fixed", "0")):
            db.execute("INSERT OR IGNORE INTO fund_settings(key,value) VALUES(?,?)", (key, value))
        db.execute("""INSERT OR IGNORE INTO fund_accounts(group_id,legal_name,cnpj,contact_name,contact_email,status,requested_by,created,decided)
                      VALUES(2,'Igreja Esperança (exemplo)','11222333000181','Ana Souza','ana@homologacao.invalid','aprovada',2,?,?)""", (now - 40 * day, now - 39 * day))
        other = db.execute("INSERT INTO groups(kind,slug,name,about,owner_id,created) VALUES('pagina','igreja-vida-nova','Igreja Vida Nova','Igreja de bairro em Curitiba.',4,?)",
                           (now - 20 * day,)).lastrowid
        db.execute("INSERT INTO group_members(group_id,user_id,role,created) VALUES(?,4,'dono',?)", (other, now - 20 * day))
        db.execute("""INSERT INTO church_profiles(group_id,name_key,denomination,city,city_key,uf,created_by,created)
                      VALUES(?,'vida-nova','Independente','Curitiba','curitiba','PR',4,?)""", (other, now - 20 * day))
        db.execute("""INSERT INTO fund_accounts(group_id,legal_name,cnpj,contact_name,contact_email,note,requested_by,created)
                      VALUES(?,'Igreja Vida Nova (exemplo)','12ABC34501DE35','Clara Ribeiro','clara@homologacao.invalid','Queremos trocar o piso do salão das crianças.',4,?)""", (other, now - day))
        story = ("O telhado do salão tem mais de trinta anos e, desde o inverno, chove dentro da sala das crianças. Já trocamos telhas duas vezes, e o madeiramento não aguenta outro remendo.\n\n"
                 "O dinheiro paga a estrutura nova, as telhas e a mão de obra. O mutirão da igreja cuida da retirada do telhado antigo e da pintura.\n\n"
                 "A cada etapa vamos publicar aqui as fotos e as notas do que foi comprado.")
        rows = (("Um telhado novo para o salão", "Desde o inverno chove na sala das crianças. Vamos trocar o telhado inteiro.", story, "obra", 1850000, now + 38 * day, "aberta", now - 21 * day),
                ("Cestas de Natal do bairro", "Sessenta famílias do bairro com a mesa posta no Natal.", "Montamos sessenta cestas com alimentos básicos e um presente para cada criança. As famílias são indicadas pela assistência social do bairro e a entrega é feita pelos jovens da igreja.", "social", 480000, now - 2 * day, "aberta", now - 35 * day),
                ("Caixa de som para os cultos na praça", "", "", "equipamento", 320000, None, "rascunho", None))
        ids = []
        for title, summary, text, category, goal, ends, status, published in rows:
            ids.append(db.execute("""INSERT INTO fund_campaigns(group_id,title,summary,story,category,goal_cents,ends_at,status,fee_bps,fee_fixed,created_by,created,updated,published)
                                     VALUES(2,?,?,?,?,?,?,?,?,?,2,?,?,?)""", (title, summary, text, category, goal, ends, status, 500 if published else None, 0 if published else None,
                                                                             (published or now) - day, now, published)).lastrowid)
        gifts = ((0, 50000, "Marcos e Júlia", "publico", 19), (0, 10000, "", "anonimo", 18), (0, 200000, "", "anonimo", 15), (0, 15000, "Beto Lima", "publico", 12), (0, 30000, "Dona Lourdes", "igreja", 9),
                 (0, 5000, "", "anonimo", 6), (0, 350000, "", "anonimo", 4), (0, 25000, "Família Prado", "publico", 2), (0, 2000, "Clara Ribeiro", "publico", 1),
                 (1, 120000, "", "anonimo", 30), (1, 200000, "", "anonimo", 22), (1, 180000, "Beto Lima", "publico", 10))
        for n, (which, amount, name, mode, ago) in enumerate(gifts):
            db.execute("""INSERT INTO fund_donations(id,campaign_id,group_id,campaign_title,church_name,amount_cents,fee_cents,name,name_mode,status,simulated,created,paid_at)
                          VALUES(?,?,2,?,'Igreja Esperança',?,?,?,?,'paid',1,?,?)""",
                       (f"exemplo-{n}", ids[which], rows[which][0], amount, amount * 5 // 100, name, mode, now - ago * day, now - ago * day))
        db.execute("INSERT INTO fund_updates(campaign_id,body,created_by,created) VALUES(?,?,2,?)",
                   (ids[0], "Fechamos com a madeireira. A estrutura chega na primeira semana de janeiro e o mutirão para tirar o telhado antigo está marcado para o sábado seguinte, às 8h.", now - 5 * day))
        db.execute("INSERT INTO fund_updates(campaign_id,body,created_by,created) VALUES(?,?,2,?)",
                   (ids[1], "As sessenta cestas foram montadas no domingo e a entrega começou hoje. Obrigado a cada pessoa que ajudou.", now - 2 * day))
        db.execute("INSERT INTO posts(user_id,group_id,as_page,kind,body,created,audience,campaign_id) VALUES(2,2,1,'post',?,?,'publico',?)", (rows[0][1], now - 1200, ids[0]))


def _seed_marco(db):
    """Um marco no feed: Ana compartilhou a chegada da trilha."""
    if db.execute("SELECT 1 FROM achievement_posts LIMIT 1").fetchone():
        return
    now = int(time.time())
    with db:
        cursor = db.execute("INSERT INTO posts(user_id,group_id,as_page,kind,body,verse_id,created,audience) VALUES(2,NULL,0,'marco',?,NULL,?,'publico')",
                            ("Sete dias aprendendo a entregar o que não depende de mim.", now - 900))
        db.execute("INSERT INTO achievement_posts(post_id,user_id,ref,created) VALUES(?,2,'t:paz-para-a-mente',?)", (cursor.lastrowid, now - 900))


def _seed_birthdates(db):
    """Todas as contas de exemplo já têm data de nascimento (o aniversário da Ana cai daqui a dois dias, para aparecer na coluna).
    O banco da homologação é recriado a cada atualização; sem data, o dono teria de responder a pergunta de idade toda vez."""
    from datetime import date, timedelta
    soon = date.today() + timedelta(days=2)
    ana = soon.replace(year=1995) if (soon.month, soon.day) != (2, 29) else date(1995, 3, 1)
    with db:
        for uid, born in ((1, "1988-03-21"), (2, ana.isoformat()), (3, "1990-06-14"), (4, "1998-09-03")):
            db.execute("INSERT OR IGNORE INTO social_prefs(user_id) VALUES(?)", (uid,))
            db.execute("UPDATE social_prefs SET birthdate=? WHERE user_id=? AND birthdate IS NULL", (born, uid))
        db.execute("UPDATE user_profiles SET church='Igreja Esperança' WHERE user_id IN (2,3) AND (church IS NULL OR church='')")


@bp.get("/homologacao")
def home():
    if not active():
        abort(404)
    return render_template("staging.html", people=PEOPLE)


@bp.post("/homologacao/entrar")
def enter():
    if not active():
        abort(404)
    row = db_row(request.form.get("quem", ""))
    if row is None:
        abort(400)
    accounts._renew_session()
    session["user_id"] = row["id"]
    return redirect(request.form.get("next") or url_for("events.index"), code=303)


def db_row(key):
    sub = next((p[2] for p in PEOPLE if p[0] == key), None)
    return get_db().execute("SELECT id FROM users WHERE google_sub=?", (sub,)).fetchone() if sub else None


def init_app(app):
    if not active():
        app.jinja_env.globals["staging_on"] = False
        return
    app.jinja_env.globals["staging_on"] = True

    @app.after_request
    def hide(response):
        response.headers["X-Robots-Tag"] = "noindex, nofollow, noarchive"
        return response
