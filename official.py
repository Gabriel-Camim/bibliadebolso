"""Conta oficial @bibliadebolso: novidades, como usar o site e uma dica por dia no feed.

Como funciona
  - É uma conta de sistema (users.auth_provider='sistema'), sem senha e sem Google: ninguém entra nela. O @ já estava
    reservado em panel.RESERVED, então nenhuma pessoa consegue pegá-lo.
  - Nasce quando o dono aperta "Criar a conta oficial" em /ademir/comunidade (ou na primeira publicação "como
    @bibliadebolso" no feed). Não é criada sozinha ao iniciar o banco, para não aparecer em toda cópia de teste.
  - Ao nascer publica as boas-vindas e fixa no feed geral (se houver vaga entre os fixados).
  - Depois, a rotina agendada (/loja/tarefas) publica a próxima dica de DICAS, no máximo uma por dia e só a partir das
    9 h de Brasília. O dono liga e desliga a publicação diária e pode publicar qualquer dica na hora pelo painel.
  - O dono também publica como @bibliadebolso pelo próprio editor do feed (caixa "Como @bibliadebolso").
  - Perfil público, aceita seguidores e não recebe pedido de amizade nem mensagem. Não recebe e-mail.

O estado fica em community_settings (uma linha 'oficial_dica:<chave>' por dica publicada, 'oficial_ultima' e
'oficial_auto'): nenhuma tabela nova.
"""
import base64
import time
from datetime import datetime
from pathlib import Path

from core import get_db

HANDLE = "bibliadebolso"
SUB = "sistema:bibliadebolso"
PROVIDER = "sistema"
NAME = "Bíblia de Bolso"
EMAIL = "oficial@bibliadebolso.invalid"
BIO = "Conta oficial do bibliadebolso.com. Novidades do site, como usar cada parte e uma dica por dia."
DAILY_HOUR = 9                    # hora de Brasília a partir da qual a dica do dia pode sair
MIN_GAP = 20 * 3600               # nunca duas dicas automáticas em menos de 20 h
AVATAR = Path(__file__).resolve().parent / "static" / "icons" / "icon-192.png"

WELCOME = {
    "key": "boas-vindas", "kind": "Comece por aqui", "url": "/hoje", "title": "Abrir o Hoje",
    "text": "Versículo do dia, missões e o que mudou desde ontem.",
    "body": ("Olá! Esta é a conta oficial do **Bíblia de Bolso**.\n\n"
             "Por aqui você vai encontrar as novidades do site, o passo a passo de cada parte e uma dica curta por dia "
             "para aproveitar melhor a leitura, a oração e a comunidade.\n\n"
             "Para começar:\n"
             "- Leia o versículo do dia em Hoje\n"
             "- Escolha uma trilha de estudo\n"
             "- Diga Amém e comente nas publicações dos irmãos\n\n"
             "Siga @bibliadebolso para ver as dicas também na aba Seguindo."),
}

# Uma dica por dia, nesta ordem. "months" limita a dica a alguns meses (a retrospectiva só faz sentido na virada do ano).
# Cada dica tem um cartão que leva à parte do site de que fala. Só descreva o que o site faz de verdade.
DICAS = (
    {"key": "hoje", "kind": "Como usar", "url": "/hoje", "title": "Hoje",
     "text": "Versículo do dia, missões e o que mudou desde ontem.",
     "body": ("**Comece o dia pelo Hoje.**\n\n"
              "Ali ficam o versículo do dia, uma nota curta para entender o texto e as missões do dia. "
              "São poucos minutos e ajudam a criar o hábito de abrir a Bíblia todo dia.")},
    {"key": "retrospectiva", "kind": "Novidade", "url": "/retrospectiva", "title": "Sua retrospectiva do ano",
     "text": "Dias ativos, melhor sequência, leituras, trilhas e orações.", "months": (12, 1),
     "body": ("**Sua retrospectiva do ano já está pronta.**\n\n"
              "Veja os dias em que você abriu a Bíblia, sua melhor sequência, as leituras, as trilhas e as orações do ano. "
              "Ela é feita só com o que você registrou no site, e dá para compartilhar a imagem no final.")},
    {"key": "busca-rapida", "kind": "Dica", "url": "/buscar", "title": "Buscar no site",
     "text": "Referências, palavras da Bíblia, trilhas e páginas do site.",
     "body": ("**Ache qualquer versículo em segundos.**\n\n"
              "No computador, aperte Ctrl+K (⌘K no Mac) ou a tecla / em qualquer página e digite:\n"
              "- jo 3 16\n"
              "- salmo 23\n"
              "- uma palavra, como esperança\n\n"
              "A busca rápida leva direto ao versículo, a uma trilha ou a qualquer parte do site.")},
    {"key": "grifar", "kind": "Como usar", "url": "/biblia", "title": "Abrir a Bíblia",
     "text": "Marque versículos com cores e escreva anotações.",
     "body": ("**Grife e anote como num livro de papel.**\n\n"
              "No leitor da Bíblia você marca um versículo, ou um trecho do capítulo, com uma cor e pode escrever um comentário. "
              "As marcações ficam guardadas na sua conta e aparecem também em Meu caderno.")},
    {"key": "trilhas", "kind": "Como usar", "url": "/trilhas", "title": "Trilhas de estudo",
     "text": "Caminhos curtos por tema, com passagem, contexto, pergunta e prática.",
     "body": ("**Não sabe por onde começar? Escolha uma trilha.**\n\n"
              "Trilhas são caminhos curtos por tema ou necessidade. Cada dia traz uma passagem, o contexto, "
              "uma pergunta para pensar e uma prática. As suas respostas viram uma página no seu caderno.")},
    {"key": "caminho", "kind": "Como usar", "url": "/praticar", "title": "Praticar: o Caminho",
     "text": "Uma parada por dia para guardar a Palavra no coração.",
     "body": ("**Uma caminhada de poucos minutos por dia.**\n\n"
              "Em Praticar, cada parada do Caminho tem uma cena, um versículo e exercícios rápidos: completar a palavra, "
              "montar o versículo e recordar de cor. Cada versículo vira uma pedra de memória que volta para revisão.")},
    {"key": "memorizar", "kind": "Dica", "url": "/memorizar", "title": "Memorizar",
     "text": "Seu baralho de versículos, com revisão e jogo.",
     "body": ("**Guarde versículos de cor com cartões.**\n\n"
              "Junte versículos no seu baralho e revise um pouco por dia. Os que você erra voltam mais cedo; "
              "os que já sabe aparecem menos. Quer variar? Tem também o jogo de memorização.")},
    {"key": "momento", "kind": "Como usar", "url": "/momento", "title": "O que você está passando?",
     "text": "Temas prontos com um plano de 3 dias.",
     "body": ("**Passando por um momento difícil?**\n\n"
              "Em \"O que você está passando?\" há temas prontos, como ansiedade, medo, solidão e cansaço, cada um com um plano de 3 dias: "
              "passagens, uma oração e uma pergunta para cada dia. Você vai no seu ritmo.")},
    {"key": "oracao", "kind": "Como usar", "url": "/oracao", "title": "Ambiente de oração",
     "text": "Acenda uma vela, ore em silêncio ou siga uma oração guiada.",
     "body": ("**Um lugar calmo para orar.**\n\n"
              "No ambiente de oração você acende uma vela, ora em silêncio com uma música suave ou segue uma oração guiada. "
              "Não precisa nem de conta.")},
    {"key": "diario", "kind": "Dica", "url": "/oracao/diario", "title": "Diário de oração",
     "text": "Pedidos, gratidão, anotações e lembrete diário.",
     "body": ("**Anote seus pedidos e veja Deus respondendo.**\n\n"
              "O diário de oração é só seu: ninguém mais vê. Escreva pedidos, motivos de gratidão e anotações, "
              "marque \"Deus respondeu\" quando chegar a resposta e, se quiser, receba um lembrete diário por e-mail na hora que escolher.")},
    {"key": "pedido-oracao", "kind": "Comunidade", "url": "/comunidade?aba=oracao", "title": "Pedidos de oração",
     "text": "Ore pelos irmãos e peça oração.",
     "body": ("**Peça oração para a comunidade.**\n\n"
              "Ao publicar, escolha \"Pedido de oração\". Quem orar por você toca em Amém, e você vê quem orou. "
              "Quando Deus responder, abra o menu ⋯ da publicação, toque em \"Deus respondeu\" e conte como foi: "
              "quem orou com você recebe um aviso.")},
    {"key": "stories", "kind": "Comunidade", "url": "/comunidade/stories/novo", "title": "Novo story",
     "text": "Foto ou frase com um versículo por cima, por 24 horas.",
     "body": ("**Compartilhe um versículo nos stories.**\n\n"
              "Tire uma foto ou escolha um fundo, escreva uma frase e coloque um versículo por cima. "
              "O story fica no ar por 24 horas e, de início, só seus amigos veem. Você escolhe quem vê antes de publicar.")},
    {"key": "estudo-ia", "kind": "Como usar", "url": "/estudo", "title": "Estudo com IA",
     "text": "Pergunte sobre um texto e continue a conversa depois.",
     "body": ("**Ficou com dúvida num texto?**\n\n"
              "No estudo com IA você pergunta sobre uma passagem e recebe uma explicação com o contexto e os versículos ligados ao assunto. "
              "Dá para citar um versículo na pergunta, e as conversas ficam em Histórico de estudos para você continuar depois.")},
    {"key": "temas", "kind": "Dica", "url": "/biblia", "title": "Ler com o tema que preferir",
     "text": "Dia, Sépia ou Noite, no menu, em Ajustes.",
     "body": ("**Leia do jeito que é mais confortável para você.**\n\n"
              "No menu, em Ajustes, escolha o tema:\n"
              "- Dia, claro e limpo\n"
              "- Sépia, com cor de papel antigo\n"
              "- Noite, escuro para ler antes de dormir\n\n"
              "A escolha vale para o site inteiro.")},
    {"key": "versiculo-email", "kind": "Dica", "url": "/conta/privacidade", "title": "Versículo do dia por e-mail",
     "text": "Escolha a hora em Conta > Privacidade.",
     "body": ("**Receba o versículo do dia por e-mail.**\n\n"
              "Em Conta > Privacidade, escolha a hora e o versículo do dia chega no seu e-mail todo dia. "
              "Para parar, é só um toque no link do próprio e-mail.")},
    {"key": "jornada", "kind": "Como usar", "url": "/jornada", "title": "Jornada e conquistas",
     "text": "Sequência, pontos, níveis e conquistas.",
     "body": ("**Acompanhe sua jornada.**\n\n"
              "Cada leitura, trilha, oração e revisão conta para a sua sequência de dias e rende pontos. "
              "Com eles você sobe de nível, libera mascotes e ganha conquistas, que podem aparecer no seu perfil.")},
    {"key": "caderno", "kind": "Dica", "url": "/caderno", "title": "Meu caderno",
     "text": "Marcações, respostas das trilhas e páginas suas.",
     "body": ("**Tudo o que você estuda, num lugar só.**\n\n"
              "O Meu caderno junta suas marcações da Bíblia, as respostas das trilhas e páginas que você escreve do zero. "
              "Editou uma marcação no leitor? Ela muda no caderno também.")},
    {"key": "igrejas", "kind": "Comunidade", "url": "/comunidade/igrejas", "title": "Igrejas",
     "text": "Ache uma igreja, veja o próximo culto e como chegar.",
     "body": ("**Procurando uma igreja perto de você?**\n\n"
              "Em Igrejas você busca e filtra por denominação, por culto hoje ou por transmissão, e vê o próximo culto e como chegar. "
              "Encontrou a sua? Toque em \"Sou membro\". Quer conhecer? Toque em \"Vou visitar\".")},
    {"key": "eventos", "kind": "Comunidade", "url": "/eventos/agenda", "title": "Minha agenda",
     "text": "Os eventos que você confirmou, num calendário.",
     "body": ("**Não perca nenhum encontro.**\n\n"
              "Confirme presença num evento e ele entra na sua agenda. Um dia antes, você recebe um lembrete. "
              "Dá também para convidar amigos e salvar o evento no calendário do celular.")},
    {"key": "tutorial", "kind": "Dica", "url": "/", "title": "Página inicial",
     "text": "O tutorial abre pelo botão ? no topo.",
     "body": ("**Quer rever o passeio pelo site?**\n\n"
              "O tutorial mostra, na prática, as principais partes do Bíblia de Bolso. Abra pelo botão ? no topo da página; "
              "no celular, ele fica no menu, em Ajustes.")},
)
BY_KEY = {d["key"]: d for d in (WELCOME, *DICAS)}


def _now():
    return int(time.time())


def _setting(db, key, default=""):
    row = db.execute("SELECT value FROM community_settings WHERE key=?", (key,)).fetchone()
    return row["value"] if row else default


def _set(db, key, value):
    db.execute("INSERT INTO community_settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, str(value)))


def account_id(db=None):
    """Id da conta oficial, ou None enquanto ela não foi criada."""
    row = (db or get_db()).execute("SELECT id FROM users WHERE google_sub=?", (SUB,)).fetchone()
    return row["id"] if row else None


def is_official(db, user_id):
    return bool(user_id) and account_id(db) == user_id


def account(db=None):
    """A linha de users da conta oficial (para quem precisa de um 'user', como timeline.after_publish), ou None."""
    db = db or get_db()
    return db.execute("SELECT * FROM users WHERE google_sub=?", (SUB,)).fetchone()


def ensure(db=None, now=None):
    """Cria a conta (se faltar) e publica as boas-vindas. Pode ser chamada quantas vezes quiser. Devolve o id."""
    db = db or get_db()
    uid = account_id(db)
    if uid is None:
        stamp = now or _now()
        with db:
            uid = db.execute("INSERT INTO users(google_sub,auth_provider,email,name,tutorial_seen) VALUES(?,?,?,?,1)",
                             (SUB, PROVIDER, EMAIL, NAME)).lastrowid
            avatar = 1 if AVATAR.exists() else 0
            db.execute("""INSERT INTO user_profiles(user_id,handle,display_name,bio,visibility,notify_account,notify_study,notify_news,avatar_version,updated_at)
                          VALUES(?,?,?,?,'public',0,0,0,?,?)
                          ON CONFLICT(user_id) DO UPDATE SET handle=excluded.handle, display_name=excluded.display_name, bio=excluded.bio,
                          visibility='public', avatar_version=excluded.avatar_version""", (uid, HANDLE, NAME, BIO, avatar, stamp))
            if avatar:
                db.execute("INSERT OR REPLACE INTO user_avatars(user_id,mime,data_b64,updated_at) VALUES(?,?,?,?)",
                           (uid, "image/png", base64.b64encode(AVATAR.read_bytes()).decode(), stamp))
            # aceita seguidores; pedidos de amizade são recusados em friends.friendship
            db.execute("""INSERT INTO social_prefs(user_id,who_can_request,friends_list,allow_followers) VALUES(?,'todos','amigos',1)
                          ON CONFLICT(user_id) DO UPDATE SET allow_followers=1""", (uid,))
            # nenhum e-mail sai para o endereço de mentira (curtidas e comentários continuam no sino da conta)
            import secrets
            db.execute("""INSERT INTO social_mail_prefs(user_id,mode,topics,token) VALUES(?,'nunca','',?)
                          ON CONFLICT(user_id) DO UPDATE SET mode='nunca'""", (uid, secrets.token_urlsafe(24)))
    if not published(db).get(WELCOME["key"]):
        post_id = publish(db, WELCOME["key"], now=now)
        import social
        with db:
            if post_id is None:
                return uid
            if db.execute("SELECT count(*) FROM post_pins WHERE scope='feed'").fetchone()[0] < social.MAX_PINS:
                db.execute("INSERT OR IGNORE INTO post_pins(post_id,scope,by_user,created) VALUES(?,'feed',NULL,?)", (post_id, now or _now()))
    return uid


def published(db):
    """{chave da dica: id da publicação} das que já saíram (cada uma tem a sua linha 'oficial_dica:<chave>')."""
    out = {}
    for r in db.execute("SELECT key, value FROM community_settings WHERE key LIKE 'oficial_dica:%'"):
        out[r["key"].split(":", 1)[1]] = int(r["value"]) if str(r["value"]).isdigit() else None
    return out


def auto_on(db):
    return _setting(db, "oficial_auto", "1") == "1"


def set_auto(db, on):
    with db:
        _set(db, "oficial_auto", "1" if on else "0")


def publish(db, key, now=None):
    """Publica uma dica (ou as boas-vindas) como @bibliadebolso. Devolve o id da publicação, ou None se ela já saiu.
    A dica é reservada antes de publicar (INSERT OR IGNORE da linha dela): dois pedidos ao mesmo tempo, da rotina ou
    do painel, nunca publicam a mesma dica duas vezes."""
    tip = BY_KEY[key]
    uid = account_id(db)
    if uid is None:
        raise LookupError("A conta oficial ainda não existe.")
    stamp = now or _now()
    with db:
        if not db.execute("INSERT OR IGNORE INTO community_settings(key,value) VALUES(?, '')", ("oficial_dica:" + key,)).rowcount:
            return None
        post_id = db.execute("""INSERT INTO posts(user_id,kind,body,audience,share_url,share_title,share_text,share_kind,created)
                                VALUES(?,'post',?,'publico',?,?,?,?,?)""",
                             (uid, tip["body"], tip["url"], tip["title"], tip["text"], tip["kind"], stamp)).lastrowid
        _set(db, "oficial_dica:" + key, post_id)
        if key != WELCOME["key"]:
            _set(db, "oficial_ultima", stamp)
    return post_id


def _in_season(tip, month):
    return not tip.get("months") or month in tip["months"]


def next_tip(db, now=None):
    """A próxima dica da fila que vale neste mês, ou None quando todas já saíram."""
    import telemetry
    month = datetime.fromtimestamp(now or _now(), telemetry.BRT).month
    done = published(db)
    return next((t for t in DICAS if t["key"] not in done and _in_season(t, month)), None)


def flush(now=None):
    """Rotina agendada: publica a dica do dia se a conta existe, a publicação diária está ligada, já passou das 9 h de
    Brasília e a última dica automática saiu há mais de 20 h. Devolve quantas publicou (0 ou 1)."""
    import telemetry
    db = get_db()
    now = now or _now()
    if account_id(db) is None or not auto_on(db):
        return 0
    if datetime.fromtimestamp(now, telemetry.BRT).hour < DAILY_HOUR:
        return 0
    if now - int(_setting(db, "oficial_ultima", "0") or 0) < MIN_GAP:
        return 0
    tip = next_tip(db, now)
    if tip is None:
        return 0
    # Reserva o dia: só um pedido passa por esta troca condicional, mesmo com duas rotinas ao mesmo tempo.
    with db:
        db.execute("INSERT OR IGNORE INTO community_settings(key,value) VALUES('oficial_ultima','0')")
        if not db.execute("UPDATE community_settings SET value=? WHERE key='oficial_ultima' AND CAST(value AS INTEGER) <= ?",
                          (str(now), now - MIN_GAP)).rowcount:
            return 0
    return 1 if publish(db, tip["key"], now=now) else 0


def panel(db):
    """Dados do quadro da conta oficial em /ademir/comunidade."""
    uid = account_id(db)
    done = published(db)
    stats = {}
    ids = [v for v in done.values() if v]
    if ids:
        marks = ",".join("?" * len(ids))
        for r in db.execute(f"""SELECT p.id, p.hidden, (SELECT count(*) FROM post_likes l WHERE l.post_id=p.id) AS likes,
                                (SELECT count(*) FROM post_comments c WHERE c.post_id=p.id AND c.hidden=0) AS comments
                                FROM posts p WHERE p.id IN ({marks})""", ids):
            stats[r["id"]] = dict(r)
    upcoming = next_tip(db) if uid else None
    rows = []
    for tip in (WELCOME, *DICAS):
        post_id = done.get(tip["key"])
        rows.append({"key": tip["key"], "kind": tip["kind"], "headline": tip["body"].split("\n")[0].strip("*") if tip is not WELCOME else "Boas-vindas (fixada no feed)",
                     "post_id": post_id, "stats": stats.get(post_id), "gone": bool(post_id) and post_id not in stats,
                     "next": bool(upcoming and upcoming["key"] == tip["key"]), "months": tip.get("months")})
    followers = db.execute("SELECT count(*) FROM follows WHERE target_id=?", (uid,)).fetchone()[0] if uid else 0
    return {"official": {"id": uid, "handle": HANDLE, "auto": auto_on(db), "rows": rows, "followers": followers,
                         "left": sum(1 for t in DICAS if t["key"] not in done)}}
