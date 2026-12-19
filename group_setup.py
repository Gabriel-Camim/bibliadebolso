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

# Regras prontas, em grupos para o formulário. A chave fica guardada; o texto pode ser melhorado depois sem migrar nada.
RULE_GROUPS = {
    "Convivência": {
        "respeito": "Trate todos com respeito e amor, mesmo quando discordar.",
        "linguagem": "Sem palavrões ou conteúdo impróprio.",
        "sem_briga_doutrina": "Discordâncias de doutrina com mansidão; sem ataques a igrejas ou denominações.",
        "sem_politica": "Sem campanha político-partidária.",
        "acolher": "Receba bem quem chega: apresente-se e cumprimente os novos.",
    },
    "Oração e cuidado": {
        "oracao_fica": "Pedidos de oração ficam no grupo: não compartilhe fora sem permissão.",
        "sem_conselho": "Ore e acolha; evite dar diagnóstico ou conselho médico ou jurídico.",
        "crise": "Se alguém estiver em risco, avise a equipe e indique ajuda profissional (CVV 188).",
        "responder": "Quando um pedido for respondido, conte ao grupo.",
    },
    "Conteúdo": {
        "no_tema": "Mantenha as conversas no tema do grupo.",
        "sem_propaganda": "Sem propaganda, vendas ou correntes.",
        "citar": "Ao citar a Bíblia, informe livro, capítulo e versículo.",
        "verdade": "Confira antes de compartilhar: sem boatos ou notícias falsas.",
        "autoria": "Dê crédito a autores, pregadores e músicos ao compartilhar conteúdo deles.",
    },
    "Privacidade e segurança": {
        "fotos": "Não publique fotos de outras pessoas sem a permissão delas.",
        "criancas": "Não exponha crianças: sem nome completo, escola ou rotina.",
        "dados": "Não compartilhe telefone, endereço ou dados de outras pessoas.",
        "mensagens": "Sem mensagens privadas insistentes ou investidas indesejadas.",
        "denunciar": "Viu algo errado? Denuncie a publicação em vez de discutir.",
    },
    "Encontros": {
        "presenca": "Avise se não puder ir ao encontro.",
        "pontualidade": "Chegue no horário combinado.",
        "endereco": "O endereço do encontro é só para membros; não repasse.",
    },
}
RULES = {k: v for group in RULE_GROUPS.values() for k, v in group.items()}

PAGE_CATEGORIES = {
    "ministerio": "Ministério", "obra_social": "Obra social ou ONG", "musica": "Banda ou artista",
    "pregador": "Pregador ou figura pública", "midia": "Podcast ou canal", "editora": "Editora ou livraria",
    "ensino": "Seminário ou escola", "loja": "Loja cristã", "outra": "Outra",
}

ACTIONS = {"": "Nenhum", "contato": "Fale conosco", "eventos": "Ver eventos", "inscrever": "Inscreva-se", "ouvir": "Ouça agora", "site": "Visite o site"}
POST_MODES = {"todos": "Todos os membros publicam", "aprovacao": "Membros publicam, a equipe aprova antes de aparecer", "equipe": "Só a equipe publica"}
WEEKDAYS = ("Segunda", "Terça", "Quarta", "Quinta", "Sexta", "Sábado", "Domingo")
MAX_RULES, MAX_CUSTOM_RULES, MAX_QUESTIONS, MAX_TAGS = 16, 5, 3, 5

AUDIENCES = {"": "Todas as idades (12+)", "jovens": "Jovens", "adultos": "Adultos", "casais": "Casais", "mulheres": "Mulheres",
             "homens": "Homens", "familias": "Famílias", "lideres": "Líderes e obreiros", "melhor_idade": "Melhor idade"}
MEET_MODES = {"": "Presencial", "online": "On-line", "hibrido": "Presencial e on-line"}


class FormError(ValueError):
    """Erro de preenchimento ligado a um campo: o formulário em passos abre no passo do campo."""
    def __init__(self, message, field=""):
        super().__init__(message)
        self.field = field

DEFAULTS = {"template": "outro", "category": "", "rules": [], "custom_rules": [], "questions": [], "post_mode": "todos",
            "meet_day": None, "meet_time": "", "meet_place": "", "meet_private": 1, "cover_media": None, "icon_media": None,
            "site": "", "instagram": "", "contact": "", "area": "", "action": "", "action_url": "",
            "audience": "", "city": "", "tags": [], "welcome": "", "study": "", "tradition": "", "meet_mode": "", "meet_link": "",
            "tagline": "", "founded": None, "email": "", "whatsapp": "", "youtube": "", "spotify": "", "address": "", "hours": ""}

# Colunas acrescentadas depois (versão 26 do banco): ALTER TABLE, porque group_details já existe no site.
EXTRA_COLUMNS = {"audience": "TEXT NOT NULL DEFAULT ''", "city": "TEXT NOT NULL DEFAULT ''", "tags": "TEXT NOT NULL DEFAULT '[]'",
                 "welcome": "TEXT NOT NULL DEFAULT ''", "study": "TEXT NOT NULL DEFAULT ''", "tradition": "TEXT NOT NULL DEFAULT ''",
                 "meet_mode": "TEXT NOT NULL DEFAULT ''", "meet_link": "TEXT NOT NULL DEFAULT ''",
                 "tagline": "TEXT NOT NULL DEFAULT ''", "founded": "INTEGER", "email": "TEXT NOT NULL DEFAULT ''",
                 "whatsapp": "TEXT NOT NULL DEFAULT ''", "youtube": "TEXT NOT NULL DEFAULT ''", "spotify": "TEXT NOT NULL DEFAULT ''",
                 "address": "TEXT NOT NULL DEFAULT ''", "hours": "TEXT NOT NULL DEFAULT ''"}
LIST_COLUMNS = ("rules", "custom_rules", "questions", "tags")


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
    cols = {r["name"] for r in db.execute("PRAGMA table_info(group_details)")}
    for name, ddl in EXTRA_COLUMNS.items():
        if name not in cols:
            db.execute(f"ALTER TABLE group_details ADD COLUMN {name} {ddl}")
    have = {r["name"] for r in db.execute("PRAGMA table_info(group_requests)")}
    if have and "answers" not in have:
        db.execute("ALTER TABLE group_requests ADD COLUMN answers TEXT NOT NULL DEFAULT '[]'")


def load(db, group_id):
    row = db.execute("SELECT * FROM group_details WHERE group_id=?", (group_id,)).fetchone()
    data = dict(DEFAULTS)
    if row:
        data.update(dict(row))
        for key in LIST_COLUMNS:
            try:
                data[key] = [x for x in json.loads(row[key] or "[]") if isinstance(x, str)]
            except ValueError:
                data[key] = []
    data["rule_texts"] = [RULES[k] for k in data["rules"] if k in RULES] + data["custom_rules"]
    data["meeting"] = (f"{WEEKDAYS[data['meet_day']]}{', ' + data['meet_time'] if data['meet_time'] else ''}"
                       if isinstance(data["meet_day"], int) and 0 <= data["meet_day"] < 7 else "")
    if data["meeting"] and data.get("meet_mode"):
        data["meeting"] += " · " + MEET_MODES[data["meet_mode"]].lower() if data["meet_mode"] in MEET_MODES else ""
    data["audience_label"] = AUDIENCES.get(data.get("audience") or "", "") if data.get("audience") else ""
    return data


def _clean(value, limit):
    value = re.sub(r"[\x00-\x1f]", " ", value or "").strip()
    return re.sub(r"\s{2,}", " ", value)[:limit]


def _url(value, field="", hosts=None):
    """Só links https (ou sem esquema, que viram https). Nada de javascript:, data: e afins.
    `hosts` restringe o domínio (por exemplo youtube.com para o canal)."""
    value = _clean(value, 200)
    if not value:
        return ""
    if not re.match(r"^https?://", value, re.I):
        value = "https://" + value.lstrip("/")
    match = re.match(r"^https?://([a-z0-9.-]+\.[a-z]{2,})(:\d+)?(/[^\s<>\"']*)?$", value, re.I)
    if not match:
        raise FormError("Confira o link: use um endereço como https://exemplo.com.br.", field)
    host = match.group(1).lower()
    if hosts and not any(host == h or host.endswith("." + h) for h in hosts):
        raise FormError(f"Esse link precisa ser do {hosts[0]}.", field)
    return value


def from_form(form, kind, current=None, errors=None):
    """Lê o formulário (criar ou editar) e devolve o dicionário validado.

    Sem `errors`, levanta FormError no primeiro problema (com a mensagem para a pessoa).
    Com `errors` (um dict), anota todos os problemas como {campo: mensagem} e devolve o que foi digitado,
    para o formulário voltar preenchido e cada passo poder ser conferido antes do último."""
    data = dict(current or DEFAULTS)

    def fail(message, field):
        if errors is None:
            raise FormError(message, field)
        errors.setdefault(field, message)

    def url(field, hosts=None, raw=None):
        try:
            return _url(form.get(field) if raw is None else raw, field, hosts)
        except FormError as problem:
            fail(str(problem), field)
            return _clean(form.get(field) if raw is None else raw, 200)

    template = form.get("template") if form.get("template") in TEMPLATES else data.get("template", "outro")
    data["template"] = template if kind == "comunidade" else "outro"
    if data.get("category") == "igreja":           # igreja tem formulário próprio; a categoria não muda pela edição da página
        pass
    else:
        data["category"] = form.get("category") if kind == "pagina" and form.get("category") in PAGE_CATEGORIES else ("outra" if kind == "pagina" else "")
    data["rules"] = [k for k in form.getlist("rules") if k in RULES][:MAX_RULES]
    data["custom_rules"] = [r for r in (_clean(x, 140) for x in form.getlist("custom_rule")) if r][:MAX_CUSTOM_RULES]
    data["questions"] = [q for q in (_clean(x, 140) for x in form.getlist("question")) if q][:MAX_QUESTIONS]
    previous = data.get("post_mode") or "todos"
    data["post_mode"] = form.get("post_mode") if form.get("post_mode") in POST_MODES else "todos"
    if kind == "pagina":
        # página comum: só a equipe. Igreja: quem publica se escolhe em "Cultos, endereço e células" e não muda aqui.
        data["post_mode"] = previous if data.get("category") == "igreja" else "equipe"
    day = form.get("meet_day", "")
    data["meet_day"] = int(day) if day.isdigit() and int(day) < 7 else None
    time_ = _clean(form.get("meet_time"), 5)
    data["meet_time"] = time_ if re.match(r"^([01]\d|2[0-3]):[0-5]\d$", time_) else ""
    data["meet_place"] = _clean(form.get("meet_place"), 120)
    data["meet_private"] = 0 if form.get("meet_public") else 1
    data["meet_mode"] = form.get("meet_mode") if form.get("meet_mode") in MEET_MODES else ""
    data["meet_link"] = url("meet_link") if data["meet_mode"] in ("online", "hibrido") else ""
    data["audience"] = form.get("audience") if form.get("audience") in AUDIENCES else ""
    data["city"] = _clean(form.get("city"), 60)
    data["welcome"] = _clean(form.get("welcome"), 400)
    data["study"] = _clean(form.get("study"), 80)
    data["tradition"] = _clean(form.get("tradition"), 60)
    tags = []
    for raw in re.split(r"[,#]", form.get("tags") or ""):
        tag = _clean(raw, 24).lower()
        if tag and tag not in tags:
            tags.append(tag)
    data["tags"] = tags[:MAX_TAGS]
    data["tagline"] = _clean(form.get("tagline"), 140)
    year = (form.get("founded") or "").strip()
    if year and not (year.isdigit() and 1500 <= int(year) <= 2100):
        fail("Informe o ano de fundação com 4 dígitos, por exemplo 1998.", "founded")
        data["founded"] = year[:4]
    else:
        data["founded"] = int(year) if year else None
    email = _clean(form.get("email"), 120)
    if email and not re.match(r"^[^@\s]+@[^@\s]+\.[a-z]{2,}$", email, re.I):
        fail("Confira o e-mail de contato.", "email")
    data["email"] = email
    phone = re.sub(r"\D", "", form.get("whatsapp") or "")
    if phone and not 10 <= len(phone) <= 13:
        fail("O WhatsApp precisa ter DDD e número, por exemplo (47) 99999-0000.", "whatsapp")
        phone = _clean(form.get("whatsapp"), 20)
    data["whatsapp"] = phone
    data["youtube"] = url("youtube", ("youtube.com", "youtu.be"))
    data["spotify"] = url("spotify", ("spotify.com",))
    data["address"] = _clean(form.get("address"), 160)
    data["hours"] = _clean(form.get("hours"), 120)
    data["site"] = url("site")
    insta = _clean(form.get("instagram"), 40).lstrip("@")
    if insta and not re.match(r"^[A-Za-z0-9._]{1,30}$", insta):
        fail("O Instagram deve ser só o @, por exemplo igrejaesperanca.", "instagram")
    data["instagram"] = insta
    data["contact"] = _clean(form.get("contact"), 120)
    data["area"] = _clean(form.get("area"), 120)
    data["action"] = form.get("action") if kind == "pagina" and form.get("action") in ACTIONS else ""
    data["action_url"] = url("action_url") if data["action"] in ("inscrever", "ouvir", "site") else ""
    if data["action"] in ("inscrever", "ouvir") and not data["action_url"]:
        fail("Informe o link do botão de ação.", "action_url")
    return data


def save(db, group_id, data):
    cols = ("template", "category", "rules", "custom_rules", "questions", "post_mode", "meet_day", "meet_time", "meet_place",
            "meet_private", "cover_media", "icon_media", "site", "instagram", "contact", "area", "action", "action_url", *EXTRA_COLUMNS)
    values = [json.dumps(data.get(c) or [], ensure_ascii=False) if c in LIST_COLUMNS else data.get(c, DEFAULTS.get(c)) for c in cols]
    db.execute(f"INSERT OR REPLACE INTO group_details(group_id,{','.join(cols)}) VALUES(?,{','.join('?' * len(cols))})", (group_id, *values))
