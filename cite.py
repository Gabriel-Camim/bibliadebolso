"""Citar no chat: procurar qualquer coisa do acervo e mandar como cartão na conversa.

GET /comunidade/mensagens/citar.json?q=...&tipo=... devolve itens de vários tipos. Cada item já diz como a mensagem leva:
publicação, versículo e página do caderno vão pelo próprio id (o cartão fica vivo); o resto vai como link interno com rótulo,
título, texto curto e, nas fotos, a miniatura. Só aparece o que quem procura já pode ver.
"""
from flask import jsonify, request, url_for

import corpus
import friends
import social
from accounts import current_user, login_required
from core import get_db

TYPES = {"tudo": "Tudo", "publicacoes": "Publicações", "versiculos": "Versículos", "caderno": "Meu caderno", "planos": "Meus planos",
         "comunidades": "Comunidades", "igrejas": "Igrejas", "trilhas": "Trilhas", "fotos": "Fotos", "videos": "Vídeos",
         "eventos": "Eventos", "paginas": "Páginas do site", "mensagens": "Mensagens recebidas"}
# No estudo com IA a citação vira contexto da resposta: só textos (Bíblia, caderno, trilhas, publicações e mensagens).
STUDY_TYPES = ("tudo", "versiculos", "caderno", "trilhas", "publicacoes", "mensagens")
CHAT_TYPES = tuple(k for k in TYPES if k != "mensagens")
PER_TYPE = 6

# Páginas fixas do site que dá para citar (rótulo, endpoint, descrição curta).
SITE_PAGES = (
    ("Hoje", "journey.hoje", "Versículo do dia, sequência e metas."),
    ("Praticar", "journey.practice", "Quiz, memorização e jogos."),
    ("Quiz do dia", "journey.quiz", "Cinco perguntas novas por dia."),
    ("Memorizar", "journey.memorize", "Revisão de versículos com lacunas."),
    ("Jogos de memorização", "journey.memo_game", "Relâmpago, Monte o versículo e Revele em partes."),
    ("Como você está hoje?", "journey.moods", "Passagens para cada sentimento."),
    ("Biblioteca", "library.index", "Favoritos e coleções."),
    ("Trilhas de leitura", "reading_plans.index", "Planos de leitura por tema."),
    ("Bíblia", "bible.index", "Ler a Bíblia por livro e capítulo."),
    ("Buscar na Bíblia", "bible_search.index", "Procurar palavras e referências."),
    ("Estudo guiado com IA", "study.index", "Perguntar sobre uma passagem."),
    ("Sala de oração", "prayer.room", "Orar junto com a comunidade."),
    ("Comunidade", "social.feed", "O feed da rede."),
    ("Comunidades e páginas", "social.groups", "Grupos para participar."),
    ("Igrejas", "social.church_list", "Igrejas cadastradas na rede."),
    ("Eventos", "events.index", "Encontros perto de você e online."),
)


def _fold(text):
    return corpus._fold(text or "").strip()


def _item(kind, label, title, text="", url="", img="", **ids):
    return {"kind": kind, "label": label, "title": (title or "")[:140], "text": (text or "")[:220], "url": url, "img": img, **ids}


def _posts(db, user, q, video):
    where = "p.video!=''" if video else "p.video='' AND p.kind IN ('post','oracao','testemunho')"
    args = ()
    if q:
        where += " AND p.body LIKE ?"
        args = (f"%{q}%",)
    rows, _ = social._posts(db, user, where, args, limit=PER_TYPE)
    out = []
    for p in rows:
        label = ("Vídeo de " if video else ("Pedido de oração de " if p["kind"] == "oracao" else "Publicação de ")) + p["author"].split(" ")[0]
        out.append(_item("videos" if video else "publicacoes", label, p["body"][:90] or (p["verse"]["reference"] if p["verse"] else "Publicação"),
                         p["body"][90:300] if len(p["body"]) > 90 else "", url_for("social.post_page", post_id=p["id"]),
                         url_for("social.media_mini", media_id=p["photos"][0]["id"]) if p["photos"] else "", post=p["id"]))
    return out


def _verses(q):
    if not q:
        return []
    import notebook
    try:
        book, chapter, start, end = notebook.parse_reference(q)
        found = notebook.verses(book, chapter, start, min(end, start + PER_TYPE - 1))
        return [_item("versiculos", "Versículo", f"{corpus.BOOKS[book]} {chapter}:{v['verse']}", v["text"], url_for("bible.locate", verse_id=v["id"]), verse=v["id"])
                for v in found]
    except ValueError:
        pass
    return [_item("versiculos", "Versículo", v["reference"], v["text"], url_for("bible.locate", verse_id=v["id"]), verse=v["id"])
            for v in corpus.search_passages(q, limit=PER_TYPE)]


def _notebook(db, user, q):
    rows = db.execute("SELECT id, title FROM notebook_pages WHERE user_id=? AND title LIKE ? ORDER BY updated DESC LIMIT ?",
                      (user["id"], f"%{q}%", PER_TYPE)).fetchall()
    return [_item("caderno", "Página do meu caderno", r["title"] or "Página sem título", "", url_for("caderno.page", page_id=r["id"]), caderno=r["id"]) for r in rows]


def _plans(db, user, q):
    """Planos do "O que estou passando" com link de leitura ligado (quem recebe vê o plano, nunca as respostas)."""
    import json
    rows = db.execute("SELECT id, plan, share_token FROM help_plans WHERE user_id=? AND share_token IS NOT NULL ORDER BY created_at DESC LIMIT 30",
                      (user["id"],)).fetchall()
    out = []
    for r in rows:
        plan = json.loads(r["plan"])
        if q and _fold(q) not in _fold(plan.get("title", "")):
            continue
        out.append(_item("planos", "Plano para o momento", plan.get("title", "Plano"), plan.get("subtitle") or f"{len(plan.get('days', []))} dias de leitura e oração",
                         url_for("helpme.shared", token=r["share_token"])))
        if len(out) >= PER_TYPE:
            break
    return out


def _groups(db, user, q, churches):
    sql = """SELECT g.id, g.slug, g.name, g.about, g.kind FROM groups g WHERE g.hidden=0
             AND (g.privacy!='secreta' OR EXISTS (SELECT 1 FROM group_members m WHERE m.group_id=g.id AND m.user_id=?))
             AND g.name LIKE ? AND """ + ("EXISTS (SELECT 1 FROM church_profiles c WHERE c.group_id=g.id)" if churches
                                          else "NOT EXISTS (SELECT 1 FROM church_profiles c WHERE c.group_id=g.id)") + " ORDER BY g.name LIMIT ?"
    try:
        rows = db.execute(sql, (user["id"], f"%{q}%", PER_TYPE)).fetchall()
    except Exception:          # sem o módulo de igrejas: tudo é comunidade
        rows = [] if churches else db.execute(sql.split(" AND NOT EXISTS")[0] + " ORDER BY g.name LIMIT ?", (user["id"], f"%{q}%", PER_TYPE)).fetchall()
    kind = "igrejas" if churches else "comunidades"
    return [_item(kind, "Igreja" if churches else ("Página" if r["kind"] == "pagina" else "Comunidade"), r["name"], r["about"],
                  url_for("social.group", slug=r["slug"])) for r in rows]


def _trails(q):
    from reading_plans import PLANS
    fq = _fold(q)
    out = []
    for plan in PLANS.values():
        if not fq or fq in _fold(plan.title) or fq in _fold(getattr(plan, "need", "") or ""):
            out.append(_item("trilhas", "Trilha de leitura", plan.title, f"{len(plan.readings)} dias · {plan.minutes} min",
                             url_for("reading_plans.detail", slug=plan.slug), trilha=plan.slug))
        if len(out) >= PER_TYPE:
            break
    return out


def _photos(db, user, q):
    """Fotos de álbuns que a pessoa pode ver: de comunidades abertas ou dela, do próprio perfil ou de amigos, e de eventos."""
    rows = db.execute("""SELECT ap.album_id, ap.media_id, ap.caption, a.title, a.scope, a.owner_id FROM album_photos ap JOIN albums a ON a.id=ap.album_id
                         WHERE (ap.caption LIKE ? OR a.title LIKE ?) AND (
                           (a.scope='grupo' AND EXISTS (SELECT 1 FROM groups g WHERE g.id=a.owner_id AND g.hidden=0 AND
                               (g.privacy='publica' OR EXISTS (SELECT 1 FROM group_members m WHERE m.group_id=g.id AND m.user_id=?))))
                           OR (a.scope='perfil' AND (a.owner_id=? OR EXISTS (SELECT 1 FROM friendships f WHERE
                               f.status='amigos' AND ((f.a=? AND f.b=a.owner_id) OR (f.b=? AND f.a=a.owner_id)))))
                           OR (a.scope='evento' AND EXISTS (SELECT 1 FROM events e WHERE e.id=a.owner_id AND e.hidden=0)))
                         ORDER BY ap.created DESC LIMIT ?""", (f"%{q}%", f"%{q}%", user["id"], user["id"], user["id"], user["id"], PER_TYPE)).fetchall()
    return [_item("fotos", "Foto · " + r["title"], r["caption"] or r["title"], "", url_for("social.album_photo", album_id=r["album_id"], media_id=r["media_id"]),
                  url_for("social.media_mini", media_id=r["media_id"])) for r in rows
            if not (r["scope"] == "perfil" and friends.blocked_between(db, user["id"], r["owner_id"]))]


def _events(db, q):
    import events
    rows = db.execute("SELECT id, title, place, starts_at FROM events WHERE hidden=0 AND cancelled=0 AND title LIKE ? ORDER BY starts_at DESC LIMIT ?",
                      (f"%{q}%", PER_TYPE)).fetchall()
    when = getattr(events, "quando", None)
    return [_item("eventos", "Evento", r["title"], (when(r["starts_at"]) + " · " if when else "") + (r["place"] or ""),
                  url_for("events.detail", event_id=r["id"])) for r in rows]


def _messages(db, user, q):
    """Mensagens do direct que a pessoa recebeu (para citar no estudo)."""
    rows = db.execute("""SELECT m.id, m.body, m.created, COALESCE(NULLIF(pr.display_name,''), u.name) AS sender FROM dm_messages m
                         JOIN dm_threads t ON t.id=m.thread_id JOIN users u ON u.id=m.sender_id LEFT JOIN user_profiles pr ON pr.user_id=m.sender_id
                         WHERE (t.a=? OR t.b=?) AND m.sender_id!=? AND m.deleted=0 AND m.body!='' AND m.body LIKE ?
                         ORDER BY m.id DESC LIMIT ?""", (user["id"], user["id"], user["id"], f"%{q}%", PER_TYPE)).fetchall()
    return [_item("mensagens", "Mensagem de " + (r["sender"] or "alguém").split(" ")[0], r["body"][:90], r["body"][90:300], "", mensagem=r["id"]) for r in rows]


def _site_pages(q):
    fq = _fold(q)
    hits = [(fq not in _fold(title), title, endpoint, about) for title, endpoint, about in SITE_PAGES
            if not fq or fq in _fold(title) or fq in _fold(about)]
    return [_item("paginas", "Página do site", title, about, url_for(endpoint)) for _, title, endpoint, about in sorted(hits, key=lambda h: h[0])][:PER_TYPE]


COMMUNITY_TYPES = {"publicacoes", "comunidades", "igrejas", "fotos", "videos", "eventos"}


def types_for(community, allowed=CHAT_TYPES):
    return [[k, TYPES[k]] for k in allowed if community or k not in COMMUNITY_TYPES | {"mensagens"}]


def find(db, user, q, kind, community=True, allowed=CHAT_TYPES):
    """Itens do acervo para citar. Sem acesso à comunidade (idade, comunidade desligada), só o que é da pessoa ou do site."""
    q = " ".join((q or "").split())[:80]
    blocked = set() if community else COMMUNITY_TYPES | {"mensagens"}
    kind = kind if kind in allowed and kind not in blocked else "tudo"
    want = (lambda k: k in allowed and k not in blocked and kind in ("tudo", k))
    items = []
    if want("versiculos"):
        items += _verses(q)
    if want("publicacoes"):
        items += _posts(db, user, q, video=False)
    if want("caderno"):
        items += _notebook(db, user, q)
    if want("comunidades"):
        items += _groups(db, user, q, churches=False)
    if want("igrejas"):
        items += _groups(db, user, q, churches=True)
    if want("trilhas"):
        items += _trails(q)
    if want("fotos"):
        items += _photos(db, user, q)
    if want("videos"):
        items += _posts(db, user, q, video=True)
    if want("eventos"):
        items += _events(db, q)
    if want("paginas"):
        items += _site_pages(q)
    if want("mensagens"):
        items += _messages(db, user, q)
    return items


CITE_MAX = 5
TEXT_MAX = 4000


def resolve(db, user, value, community):
    """Uma citação escolhida no estudo ("tipo:id") vira texto com a origem no site, conferida aqui no servidor:
    ninguém consegue citar o que não pode ver nem disfarçar a origem de um texto."""
    kind, _, ref = (value or "").partition(":")
    if kind == "versiculo" and ref.isdigit():
        v = corpus.verse_by_id(int(ref))
        if v and v.get("text"):
            return {"kind": "versiculo", "id": v["id"], "origin": "Bíblia (BPM)", "reference": v["reference"], "text": v["text"]}
    if kind == "caderno" and ref.isdigit():
        import notebook
        import notebook_html
        page = db.execute("SELECT * FROM notebook_pages WHERE id=? AND user_id=?", (int(ref), user["id"])).fetchone()
        if page:
            return {"kind": "caderno", "origin": "Caderno pessoal da própria pessoa (anotação dela, não é texto bíblico)",
                    "reference": f"Página do caderno: {page['title'] or 'sem título'}",
                    "text": notebook_html.plain(notebook.content_of(db, page), TEXT_MAX)}
    if kind == "trilha" and ref:
        from reading_plans import PLANS
        plan = PLANS.get(ref)
        if plan:
            days = "\n".join(f"Dia {n}: {r.title} ({r.context[:220]})" for n, r in enumerate(plan.readings, start=1))
            return {"kind": "trilha", "origin": "Trilha de leitura do site Bíblia de Bolso (material de estudo, não é texto bíblico)",
                    "reference": f"Trilha “{plan.title}”", "text": (plan.description + "\n" + days)[:TEXT_MAX]}
    if kind == "post" and ref.isdigit() and community:
        rows, _ = social._posts(db, user, "p.id=?", (int(ref),))
        if rows:
            p = rows[0]
            body = p["body"] + (f"\n[versículo anexado: {p['verse']['reference']}] {p['verse']['text']}" if p["verse"] else "")
            return {"kind": "post", "origin": f"Publicação de {p['author'].split(' ')[0]} na comunidade do site (palavras de uma pessoa, não é texto bíblico)",
                    "reference": f"Publicação de {p['author'].split(' ')[0]}", "text": body[:TEXT_MAX]}
    if kind == "mensagem" and ref.isdigit() and community:
        m = db.execute("""SELECT m.body, m.sender_id, COALESCE(NULLIF(pr.display_name,''), u.name) AS sender FROM dm_messages m
                          JOIN dm_threads t ON t.id=m.thread_id JOIN users u ON u.id=m.sender_id LEFT JOIN user_profiles pr ON pr.user_id=m.sender_id
                          WHERE m.id=? AND (t.a=? OR t.b=?) AND m.deleted=0""", (int(ref), user["id"], user["id"])).fetchone()
        if m and m["body"]:
            who = (m["sender"] or "alguém").split(" ")[0]
            mine = m["sender_id"] == user["id"]
            return {"kind": "mensagem", "origin": "Mensagem que a própria pessoa enviou no direct" if mine else
                    f"Mensagem que a pessoa recebeu de {who} no direct do site (palavras de outra pessoa, não é texto bíblico)",
                    "reference": "Mensagem enviada" if mine else f"Mensagem de {who}", "text": m["body"][:TEXT_MAX]}
    return None


def community_open():
    """A pessoa pode ver a comunidade agora? (mesma porta das rotas da comunidade, sem interromper a página)."""
    from community import visible
    user = current_user()
    if not user or not visible():
        return False
    birth = friends.prefs(get_db(), user["id"])["birthdate"]
    return bool(birth) and friends.age(birth) >= friends.MIN_AGE


@social.bp.get("/comunidade/mensagens/citar.json")
@login_required
def cite_search():
    social.gate()
    items = find(get_db(), current_user(), request.args.get("q"), request.args.get("tipo"))
    return jsonify(items=items, types=types_for(True))
