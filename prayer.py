"""Ambiente de oração: um cenário calmo, sem conta e sem coleta de dados, para rezar diante de um altar virtual."""
from flask import Blueprint, render_template

bp = Blueprint("prayer", __name__)


@bp.get("/oracao")
def room():
    return render_template("oracao.html")
