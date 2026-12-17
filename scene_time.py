"""Hora de Brasília para a paisagem do versículo do dia.

A mesma arte recebe a luz da hora: amanhecer, dia, entardecer e noite. O
servidor escolhe o período ao montar a página e o navegador o atualiza se a
aba ficar aberta, sempre pelo relógio de Brasília e não pelo do aparelho.
"""
from datetime import datetime

from telemetry import BRT

LABELS = {
    "amanhecer": "Jesus com ovelhas nas colinas ao amanhecer",
    "dia": "Jesus com ovelhas nas colinas durante o dia",
    "entardecer": "Jesus com ovelhas nas colinas ao entardecer",
    "noite": "Jesus com ovelhas nas colinas à noite",
}


def period(now=None):
    """Mesmos limites usados em static/site.js. Mudou aqui, mude lá."""
    hour = (now or datetime.now(BRT)).astimezone(BRT).hour
    if 5 <= hour < 8:
        return "amanhecer"
    if 8 <= hour < 16:
        return "dia"
    if 16 <= hour < 19:
        return "entardecer"
    return "noite"
