"""Datas cristãs: páginas de versículos em /versiculos-sobre/<slug> que entram no ar antes de cada data.

Cada página abre 30 dias antes da primeira vez que a data acontece a partir do lançamento (para o Google
ter tempo de encontrá-la) e não sai mais do ar: uma página já indexada que some perde a posição. Depois da
data ela só deixa de ser destacada; no ano seguinte volta a ser destacada nos 30 dias que antecedem a data.

Nada aqui grava no banco: tudo sai da data de hoje (journey.today, dia civil de Brasília).
"""
from datetime import date, timedelta
from functools import lru_cache

LAUNCH_DATE = date(2026, 12, 22)
LEAD_DAYS = 30

WEEKDAYS = ("segunda-feira", "terça-feira", "quarta-feira", "quinta-feira", "sexta-feira", "sábado", "domingo")
MONTHS = ("janeiro", "fevereiro", "março", "abril", "maio", "junho", "julho", "agosto", "setembro", "outubro",
          "novembro", "dezembro")


def easter(year):
    """Domingo de Páscoa no calendário gregoriano (algoritmo anônimo gregoriano, Meeus/Jones/Butcher)."""
    a = year % 19
    b, c = divmod(year, 100)
    d, e = divmod(b, 4)
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = divmod(c, 4)
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    month, day = divmod(h + l - 7 * m + 114, 31)
    return date(year, month, day + 1)


def nth_sunday(year, month, n):
    first = date(year, month, 1)
    return first + timedelta(days=(6 - first.weekday()) % 7 + 7 * (n - 1))


# slug do tema -> (nome da data, regra que dá a data num ano). O nome entra em "Hoje é ..." e "Em breve: ...".
SEASONS = {
    "ano-novo": ("Ano Novo", lambda y: date(y, 1, 1)),
    "quaresma": ("Quarta-feira de Cinzas", lambda y: easter(y) - timedelta(days=46)),
    "sexta-feira-santa": ("Sexta-feira Santa", lambda y: easter(y) - timedelta(days=2)),
    "pascoa": ("Páscoa", easter),
    "dia-das-maes": ("Dia das Mães", lambda y: nth_sunday(y, 5, 2)),        # Brasil: 2º domingo de maio
    "pentecostes": ("Pentecostes", lambda y: easter(y) + timedelta(days=49)),
    "corpus-christi": ("Corpus Christi", lambda y: easter(y) + timedelta(days=60)),
    # Lei 14.970/2024: Dia Nacional da Pastora Evangélica e do Pastor Evangélico, 2º domingo de junho.
    "dia-do-pastor": ("Dia do Pastor", lambda y: nth_sunday(y, 6, 2)),
    "dia-dos-pais": ("Dia dos Pais", lambda y: nth_sunday(y, 8, 2)),        # Brasil: 2º domingo de agosto
    "natal": ("Natal", lambda y: date(y, 12, 25)),
}


def _today(today):
    if today is not None:
        return today
    import journey
    return journey.today()


def occurrence(slug, year):
    return SEASONS[slug][1](year)


def next_occurrence(slug, today=None):
    """A data neste ano se ainda não passou (hoje conta), senão a do ano seguinte."""
    today = _today(today)
    day = occurrence(slug, today.year)
    return day if day >= today else occurrence(slug, today.year + 1)


@lru_cache(maxsize=None)
def live_from(slug):
    """Dia em que a página entra no ar: 30 dias antes da primeira data a partir do lançamento."""
    return next_occurrence(slug, LAUNCH_DATE) - timedelta(days=LEAD_DAYS)


def published(slug, today=None):
    """Temas que não são de data estão sempre no ar; os de data, a partir de live_from e para sempre."""
    if slug not in SEASONS:
        return True
    return _today(today) >= live_from(slug)


def became_published(today=None):
    """Slugs que entraram no ar hoje (o agendador lista para as outras rotinas)."""
    today = _today(today)
    return [slug for slug in SEASONS if live_from(slug) == today]


def format_day(day, weekday=True):
    """"sexta-feira, 25 de dezembro"; o dia 1 vira "1º"."""
    number = "1º" if day.day == 1 else str(day.day)
    text = f"{number} de {MONTHS[day.month - 1]}"
    return f"{WEEKDAYS[day.weekday()]}, {text}" if weekday else text


def _day_text(slug, day):
    # "Quarta-feira de Cinzas" e "Sexta-feira Santa" já dizem o dia da semana.
    return format_day(day, weekday=not SEASONS[slug][0].lower().startswith(WEEKDAYS[day.weekday()]))


def date_line(slug, today=None):
    """"Páscoa de 2027: domingo, 28 de março" para a próxima vez que a data acontece (hoje incluído)."""
    if slug not in SEASONS:
        return None
    day = next_occurrence(slug, today)
    return f"{SEASONS[slug][0]} de {day.year}: {_day_text(slug, day)}"


def highlight(themes, today=None):
    """O tema de data publicado mais próximo, se a data é hoje ou nos próximos 30 dias."""
    today = _today(today)
    best = None
    for theme in themes:
        slug = theme[0]
        if slug not in SEASONS or not published(slug, today):
            continue
        day = next_occurrence(slug, today)
        days = (day - today).days
        if days <= LEAD_DAYS and (best is None or days < best["days"]):
            name = SEASONS[slug][0]
            label = f"Hoje é {name}" if days == 0 else f"Em breve: {name}, {_day_text(slug, day)}"
            best = dict(slug=slug, theme=theme, day=day, days=days, label=label)
    return best


def visible(themes, today=None):
    """Temas no ar, com o destacado (se houver) na frente. Devolve (lista, destaque)."""
    today = _today(today)
    shown = [t for t in themes if published(t[0], today)]
    soon = highlight(shown, today)
    if soon:
        shown = [soon["theme"]] + [t for t in shown if t[0] != soon["slug"]]
    return shown, soon
