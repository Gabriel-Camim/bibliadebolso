"""Céu do cartão do versículo: fase do dia em Brasília, nascer e pôr do sol de São Paulo e fase da Lua.

Tudo é calculado pela data e pela hora de America/Sao_Paulo, sem consultar nenhum serviço. O servidor entrega o céu
já certo na primeira pintura e a página consulta /api/ceu de minuto em minuto para a transição suave."""
import math
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from flask import Blueprint, jsonify

bp = Blueprint("sky", __name__)
TZ = ZoneInfo("America/Sao_Paulo")
LAT, LON = -23.5505, -46.6333               # São Paulo
SYNODIC = 29.530588853                      # dias entre duas luas novas
NEW_MOON = datetime(2000, 1, 6, 18, 14, tzinfo=timezone.utc)
MOONS = ("nova", "crescente", "quarto-crescente", "gibosa-crescente", "cheia", "gibosa-minguante", "quarto-minguante", "minguante")
MOON_NAMES = ("Lua nova", "Lua crescente", "Quarto crescente", "Gibosa crescente", "Lua cheia", "Gibosa minguante", "Quarto minguante", "Lua minguante")


def sun_times(day):
    """Nascer e pôr do sol (datetimes em Brasília) de uma data, pelo algoritmo da NOAA (erro de poucos minutos)."""
    n = day.toordinal() - datetime(2000, 1, 1).toordinal()
    mean_anomaly = math.radians((357.5291 + 0.98560028 * n) % 360)
    center = 1.9148 * math.sin(mean_anomaly) + 0.02 * math.sin(2 * mean_anomaly) + 0.0003 * math.sin(3 * mean_anomaly)
    ecliptic = math.radians((280.4665 + 0.98564736 * n + center) % 360)
    declination = math.asin(math.sin(ecliptic) * math.sin(math.radians(23.4393)))
    # equação do tempo (minutos), forma clássica
    b = math.radians(360 / 365 * (day.timetuple().tm_yday - 81))
    equation = 9.87 * math.sin(2 * b) - 7.53 * math.cos(b) - 1.5 * math.sin(b)
    cos_h = (math.cos(math.radians(90.833)) - math.sin(math.radians(LAT)) * math.sin(declination)) / (
        math.cos(math.radians(LAT)) * math.cos(declination))
    hour_angle = math.degrees(math.acos(max(-1, min(1, cos_h))))
    offset = TZ.utcoffset(datetime(day.year, day.month, day.day, 12)).total_seconds() / 3600
    solar_noon = 12 - LON / 15 - equation / 60 + offset
    base = datetime(day.year, day.month, day.day, tzinfo=TZ)
    return (base + timedelta(hours=solar_noon - hour_angle / 15), base + timedelta(hours=solar_noon + hour_angle / 15))


def moon(now):
    """Fase da Lua: índice 0..7, fração iluminada e se está crescendo."""
    age = ((now.astimezone(timezone.utc) - NEW_MOON).total_seconds() / 86400) % SYNODIC
    cycle = age / SYNODIC
    index = int((cycle * 8) + 0.5) % 8
    return {"index": index, "slug": MOONS[index], "name": MOON_NAMES[index], "waxing": cycle < 0.5,
            "lit": round((1 - math.cos(2 * math.pi * cycle)) / 2, 3)}


def phase(now=None):
    """Estado do céu em um instante (padrão: agora em Brasília)."""
    now = (now or datetime.now(TZ)).astimezone(TZ)
    sunrise, sunset = sun_times(now.date())
    minutes = lambda a, b: (a - b).total_seconds() / 60
    since_rise, since_set = minutes(now, sunrise), minutes(now, sunset)
    if since_rise < -30:
        name = "madrugada"
    elif since_rise < 60:
        name = "nascer"
    elif now.hour < 12:
        name = "manha"
    elif since_set < -75:
        name = "tarde"
    elif since_set < 35:
        name = "por"
    else:
        name = "noite"
    day_length = (sunset - sunrise).total_seconds()
    if sunrise <= now <= sunset:                                   # sol sobe e desce em arco
        body, progress = "sol", (now - sunrise).total_seconds() / day_length
    else:                                                          # lua cruza a noite, do pôr do sol ao nascer seguinte
        if now > sunset:
            next_rise = sun_times(now.date() + timedelta(days=1))[0]
            span, passed = (next_rise - sunset).total_seconds(), (now - sunset).total_seconds()
        else:
            previous_set = sun_times(now.date() - timedelta(days=1))[1]
            span, passed = (sunrise - previous_set).total_seconds(), (now - previous_set).total_seconds()
        body, progress = "lua", max(0, min(1, passed / span))
    arc = math.sin(math.pi * progress)                             # 0 no horizonte, 1 no alto
    return {"name": name, "dark": name in ("madrugada", "noite"), "body": body, "p": round(progress, 3),
            "y": round(50 - 38 * arc, 1), "stars": name in ("madrugada", "noite") or (name in ("nascer", "por") and arc < .08),
            "moon": moon(now), "sunrise": sunrise.strftime("%H:%M"), "sunset": sunset.strftime("%H:%M"),
            "time": now.strftime("%H:%M")}


@bp.get("/api/ceu")
def sky():
    response = jsonify(phase())
    response.headers["Cache-Control"] = "no-store"
    return response
