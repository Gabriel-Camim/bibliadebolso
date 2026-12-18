"""Detalhes de comunidades e páginas: modelos prontos, regras, perguntas de entrada, quem publica,
encontro semanal, capa e ícone, contato e botão de ação das páginas.

Fica numa tabela à parte (group_details, 1:1 com groups) para não reconstruir `groups` no Turso.
Listas (regras, perguntas) são guardadas como JSON em texto.
"""
import json
import re

# Modelos de comunidade: escolhem a privacidade, as regras e quem publica; a pessoa pode mudar tudo depois.
TEMPLATES = {
    "celula": {"label": "Célula", "hint": "Encontro na casa de alguém, com estudo, oração e comunhão.",
               "privacy": "fechada", "rules": ["respeito", "oracao_fica", "presenca"], "post_mode": "todos"},
    "oracao": {"label": "Grupo de oração", "hint": "Pedidos e agradecimentos entre pessoas de confiança.",
               "privacy": "fechada", "rules": ["respeito", "oracao_fica", "sem_conselho"], "post_mode": "todos"},
    "estudo": {"label": "Estudo bíblico", "hint": "Um livro ou tema por vez, com leitura combinada.",
               "privacy": "publica", "rules": ["respeito", "no_tema", "sem_propaganda"], "post_mode": "todos"},
    "jovens": {"label": "Jovens", "hint": "Encontros, louvor, estudos e passeios do grupo de jovens.",
               "privacy": "publica", "rules": ["respeito", "sem_propaganda", "linguagem"], "post_mode": "todos"},
    "casais": {"label": "Casais", "hint": "Casais que caminham juntos na fé.",
               "privacy": "fechada", "rules": ["respeito", "oracao_fica", "linguagem"], "post_mode": "todos"},
    "mulheres": {"label": "Mulheres", "hint": "Ministério de mulheres: estudos, oração e encontros.",
                 "privacy": "fechada", "rules": ["respeito", "oracao_fica"], "post_mode": "todos"},
    "homens": {"label": "Homens", "hint": "Ministério de homens: estudos, oração e encontros.",
               "privacy": "fechada", "rules": ["respeito", "oracao_fica"], "post_mode": "todos"},
    "louvor": {"label": "Louvor", "hint": "Escalas, repertório, ensaios e cifras do ministério de louvor.",
               "privacy": "fechada", "rules": ["respeito", "no_tema"], "post_mode": "todos"},
    "missoes": {"label": "Missões e ação social", "hint": "Projetos, viagens, arrecadações e voluntariado.",
                "privacy": "publica", "rules": ["respeito", "sem_propaganda", "no_tema"], "post_mode": "aprovacao"},
    "outro": {"label": "Outro", "hint": "Qualquer outro grupo cristão.",
              "privacy": "publica", "rules": ["respeito"], "post_mode": "todos"},
}

RULES = {
    "respeito": "Trate todos com respeito e amor, mesmo quando discordar.",
    "oracao_fica": "Pedidos de oração ficam no grupo: não compartilhe fora sem permissão.",
    "sem_propaganda": "Sem propaganda, vendas ou correntes.",
    "no_tema": "Mantenha as conversas no tema do grupo.",
    "linguagem": "Sem palavrões ou conteúdo impróprio.",
    "sem_conselho": "Ore e acolha; evite dar diagnóstico ou conselho médico ou jurídico.",
    "presenca": "Avise se não puder ir ao encontro.",
}

PAGE_CATEGORIES = {
    "ministerio": "Ministério", "obra_social": "Obra social ou ONG", "musica": "Banda ou artista",
    "pregador": "Pregador ou figura pública", "midia": "Podcast ou canal", "editora": "Editora ou livraria",
    "ensino": "Seminário ou escola", "loja": "Loja cristã", "outra": "Outra",
}

ACTIONS = {"": "Nenhum", "contato": "Fale conosco", "eventos": "Ver eventos", "inscrever": "Inscreva-se", "ouvir": "Ouça agora", "site": "Visite o site"}
POST_MODES = {"todos": "Todos os membros publicam", "aprovacao": "Membros publicam, a equipe aprova antes de aparecer", "equipe": "Só a equipe publica"}
WEEKDAYS = ("Segunda", "Terça", "Quarta", "Quinta", "Sexta", "Sábado", "Domingo")
MAX_RULES, MAX_QUESTIONS = 8, 3

DEFAULTS = {"template": "outro", "category": "", "rules": [], "custom_rules": [], "questions": [], "post_mode": "todos",
            "meet_day": None, "meet_time": "", "meet_place": "", "meet_private": 1, "cover_media": None, "icon_media": None,
            "site": "", "instagram": "", "contact": "", "area": "", "action": "", "action_url": ""}


def init(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS group_details (
            group_id INTEGER PRIMARY KEY REFERENCES groups(id) ON DELETE CASCADE,
            template TEXT NOT NULL DEFAULT 'outro', category TEXT NOT NULL DEFAULT '',
            rules TEXT NOT NULL DEFAULT '[]', custom_rules TEXT NOT NULL DEFAULT '[]', questions TEXT NOT NULL DEFAULT '[]',
            post_mode TEXT NOT NULL DEFAULT 'todos',
            meet_day INTEGER, meet_time TEXT NOT NULL DEFAULT '', meet_place TEXT NOT NULL DEFAULT '', meet_private INTEGER NOT NULL DEFAULT 1,
            cover_media TEXT, icon_media TEXT,
            site TEXT NOT NULL DEFAULT '', instagram TEXT NOT NULL DEFAULT '', contact TEXT NOT NULL DEFAULT '', area TEXT NOT NULL DEFAULT '',
            action TEXT NOT NULL DEFAULT '', action_url TEXT NOT NULL DEFAULT ''
        );
    """)
    have = {r["name"] for r in db.execute("PRAGMA table_info(group_requests)")}
    if have and "answers" not in have:
        db.execute("ALTER TABLE group_requests ADD COLUMN answers TEXT NOT NULL DEFAULT '[]'")


def load(db, group_id):
    row = db.execute("SELECT * FROM group_details WHERE group_id=?", (group_id,)).fetchone()
    data = dict(DEFAULTS)
    if row:
        data.update(dict(row))
        for key in ("rules", "custom_rules", "questions"):
            try:
                data[key] = [x for x in json.loads(row[key] or "[]") if isinstance(x, str)]
            except ValueError:
                data[key] = []
    data["rule_texts"] = [RULES[k] for k in data["rules"] if k in RULES] + data["custom_rules"]
    data["meeting"] = (f"{WEEKDAYS[data['meet_day']]}{', ' + data['meet_time'] if data['meet_time'] else ''}"
                       if isinstance(data["meet_day"], int) and 0 <= data["meet_day"] < 7 else "")
    return data


def _clean(value, limit):
    value = re.sub(r"[\x00-\x1f]", " ", value or "").strip()
    return re.sub(r"\s{2,}", " ", value)[:limit]


def _url(value):
    """Só links https (ou sem esquema, que viram https). Nada de javascript:, data: e afins."""
    value = _clean(value, 200)
    if not value:
        return ""
    if not re.match(r"^https?://", value, re.I):
        value = "https://" + value.lstrip("/")
    if not re.match(r"^https?://[a-z0-9.-]+\.[a-z]{2,}(/[^\s<>\"']*)?$", value, re.I):
        raise ValueError("Confira o link: use um endereço como https://exemplo.com.br.")
    return value


def from_form(form, kind, current=None):
    """Lê o formulário (criar ou editar) e devolve o dicionário validado. Levanta ValueError com a mensagem para a pessoa."""
    data = dict(current or DEFAULTS)
    template = form.get("template") if form.get("template") in TEMPLATES else data.get("template", "outro")
    data["template"] = template if kind == "comunidade" else "outro"
    data["category"] = form.get("category") if kind == "pagina" and form.get("category") in PAGE_CATEGORIES else ("outra" if kind == "pagina" else "")
    data["rules"] = [k for k in form.getlist("rules") if k in RULES][:MAX_RULES]
    data["custom_rules"] = [r for r in (_clean(x, 140) for x in form.getlist("custom_rule")) if r][:MAX_RULES - len(data["rules"])]
    data["questions"] = [q for q in (_clean(x, 140) for x in form.getlist("question")) if q][:MAX_QUESTIONS]
    data["post_mode"] = form.get("post_mode") if form.get("post_mode") in POST_MODES else "todos"
    if kind == "pagina":
        data["post_mode"] = "equipe"
    day = form.get("meet_day", "")
    data["meet_day"] = int(day) if day.isdigit() and int(day) < 7 else None
    time_ = _clean(form.get("meet_time"), 5)
    data["meet_time"] = time_ if re.match(r"^([01]\d|2[0-3]):[0-5]\d$", time_) else ""
    data["meet_place"] = _clean(form.get("meet_place"), 120)
    data["meet_private"] = 0 if form.get("meet_public") else 1
    data["site"] = _url(form.get("site"))
    insta = _clean(form.get("instagram"), 40).lstrip("@")
    if insta and not re.match(r"^[A-Za-z0-9._]{1,30}$", insta):
        raise ValueError("O Instagram deve ser só o @, por exemplo igrejaesperanca.")
    data["instagram"] = insta
    data["contact"] = _clean(form.get("contact"), 120)
    data["area"] = _clean(form.get("area"), 120)
    data["action"] = form.get("action") if kind == "pagina" and form.get("action") in ACTIONS else ""
    data["action_url"] = _url(form.get("action_url")) if data["action"] in ("inscrever", "ouvir", "site") else ""
    if data["action"] in ("inscrever", "ouvir") and not data["action_url"]:
        raise ValueError("Informe o link do botão de ação.")
    return data


def save(db, group_id, data):
    cols = ("template", "category", "rules", "custom_rules", "questions", "post_mode", "meet_day", "meet_time", "meet_place",
            "meet_private", "cover_media", "icon_media", "site", "instagram", "contact", "area", "action", "action_url")
    values = [json.dumps(data[c], ensure_ascii=False) if c in ("rules", "custom_rules", "questions") else data.get(c) for c in cols]
    db.execute(f"INSERT OR REPLACE INTO group_details(group_id,{','.join(cols)}) VALUES(?,{','.join('?' * len(cols))})", (group_id, *values))
