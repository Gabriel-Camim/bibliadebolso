"""Arquivos dos cartões no mesmo bucket R2 dos áudios: o acervo de fundos (cartoes/fundos/) e os cartões já
desenhados (cartoes/prontos/, para cada cartão ser desenhado uma vez só, mesmo depois de um deploy).

A Render não tem disco permanente neste serviço: sem o R2, as artes importadas somem a cada deploy. Usa as mesmas
variáveis e a mesma assinatura do audio_store.py (sem boto3).
"""
import logging
import threading

import requests

import audio_store

log = logging.getLogger("app")
PREFIX = "cartoes/fundos/"
PRONTOS = "cartoes/prontos/"


def enabled():
    return audio_store.enabled()


def get(name, prefix=PREFIX):
    if not enabled():
        return None
    try:
        response = audio_store._request("GET", name, prefix=prefix)
    except requests.RequestException as error:
        log.warning("Acervo dos cartões no R2: leitura falhou (%s)", type(error).__name__)
        return None
    if response.status_code == 200 and response.content:
        return response.content
    if response.status_code != 404:
        log.warning("Acervo dos cartões no R2: leitura HTTP %s", response.status_code)
    return None


def put(name, data, content_type="image/jpeg", prefix=PREFIX):
    if not enabled() or not data:
        return False
    try:
        response = audio_store._request("PUT", name, body=data, content_type=content_type, prefix=prefix)
    except requests.RequestException as error:
        log.warning("Acervo dos cartões no R2: gravação falhou (%s)", type(error).__name__)
        return False
    if response.status_code in (200, 201):
        return True
    log.warning("Acervo dos cartões no R2: gravação HTTP %s", response.status_code)
    return False


def delete(name):
    if not enabled():
        return False
    try:
        return audio_store._request("DELETE", name, prefix=PREFIX).status_code in (200, 204)
    except requests.RequestException:
        return False


def put_later(name, data, content_type, prefix):
    """Envia em segundo plano, para a resposta não esperar o upload."""
    if enabled() and data:
        threading.Thread(target=put, args=(name, data, content_type, prefix), daemon=True).start()
