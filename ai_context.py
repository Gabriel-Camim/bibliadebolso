"""Contexto por IA para cada versículo, fala (TTS) e transcrição de voz.

Contexto
  Os textos ficam em data/contexto.sqlite3, um arquivo de leitura gerado uma vez por
  tools/gerar_contexto.py (modelo de linguagem, em lote). Como cada versículo já tem
  texto pronto e padronizado, a página mostra com efeito de digitação sem gastar IA
  a cada visita. Sem texto gerado, a API devolve uma introdução do livro.

Voz
  /api/voz/falar     converte em áudio o versículo e a explicação (somente conteúdo
                     do próprio site, nunca texto livre enviado pelo navegador).
                     Visitante sem conta só ouve o que já está gravado; voz nova pede a conta (401).
  /api/voz/resposta  lê a última resposta de um chat do próprio usuário.
  /api/voz/transcrever transcreve a pergunta falada (somente conta logada).
Sem ELEVENLABS_API_KEY a voz responde 503 e o navegador usa a voz do próprio aparelho.
"""
import hashlib
import json
import os
import re
import sqlite3
import time
from collections import defaultdict, deque
from pathlib import Path

import requests
from flask import Blueprint, Response, abort, current_app, g, jsonify, request, stream_with_context

import corpus
import study
import telemetry
import voice
from accounts import _is_owner, current_user, login_required
from core import client_ip, get_db

bp = Blueprint("ai_context", __name__)
ROOT = Path(__file__).resolve().parent
CONTEXT_FILE = ROOT / "data" / "contexto.sqlite3"
STT_MODEL = os.getenv("OPENAI_STT_MODEL", "gpt-4o-mini-transcribe")
FIELDS = ("titulo", "contexto", "significado", "aplicacao", "reflexao")
_hits = defaultdict(deque)

# Introdução de cada livro, usada quando um versículo ainda não tem texto gerado.
BOOK_INTRO = {
    "GEN": "Gênesis é o livro das origens: da criação, da queda, de Noé e dos patriarcas Abraão, Isaque, Jacó e José. Mostra um Deus que chama e cumpre promessas.",
    "EXO": "Êxodo conta a libertação do povo de Israel da escravidão no Egito, a aliança no Sinai e a construção do tabernáculo. Moisés é a figura central.",
    "LEV": "Levítico reúne leis de culto, pureza e santidade para o povo de Israel. Ensina como viver diante de um Deus santo.",
    "NUM": "Números narra a caminhada de Israel pelo deserto depois do Sinai, com censos, rebeliões e a espera pela terra prometida.",
    "DEU": "Deuteronômio traz os discursos de despedida de Moisés, que lembram a aliança e chamam o povo a amar a Deus antes de entrar na terra.",
    "JOS": "Josué conta a entrada de Israel em Canaã e a divisão da terra, sob a liderança de Josué, sucessor de Moisés.",
    "JDG": "Juízes retrata um tempo instável, em que Israel repete o ciclo de esquecer a Deus, sofrer e ser libertado por líderes como Débora e Gideão.",
    "RUT": "Rute é uma história de lealdade e redenção: uma estrangeira que se apega a Noemi e acaba na linhagem do rei Davi.",
    "1SA": "Primeiro Samuel narra a passagem dos juízes para a monarquia: Samuel, o primeiro rei Saul e o jovem Davi.",
    "2SA": "Segundo Samuel conta o reinado de Davi, com suas vitórias, seu pecado e as consequências na família.",
    "1KI": "Primeiro Reis vai do fim da vida de Davi ao reino de Salomão, à construção do templo e à divisão do reino, com Elias entre os profetas.",
    "2KI": "Segundo Reis acompanha os reinos de Israel e Judá até suas quedas, diante da Assíria e da Babilônia, com os profetas Eliseu e Isaías.",
    "1CH": "Primeiro Crônicas retoma a história de Israel por genealogias e pelo reinado de Davi, escrito depois do exílio para reanimar o povo.",
    "2CH": "Segundo Crônicas conta os reis de Judá, de Salomão ao exílio, com ênfase no templo e na volta do povo a Deus.",
    "EZR": "Esdras narra a volta dos exilados a Jerusalém, a reconstrução do templo e o retorno do povo à Lei.",
    "NEH": "Neemias conta a reconstrução dos muros de Jerusalém e a renovação da aliança, sob a liderança de Neemias.",
    "EST": "Ester é a história de uma jovem judia que, no império persa, arrisca a vida para salvar seu povo.",
    "JOB": "Jó é um poema sobre o sofrimento de um homem justo, os discursos de seus amigos e a resposta de Deus.",
    "PSA": "Salmos reúne cento e cinquenta orações e cânticos de louvor, lamento, gratidão e confiança, muitos atribuídos a Davi.",
    "PRO": "Provérbios é um livro de sabedoria prática, com ditados curtos sobre trabalho, palavras, família e temor a Deus.",
    "ECC": "Eclesiastes reflete sobre o sentido da vida debaixo do sol, entre a vaidade das coisas e o chamado a temer a Deus.",
    "SNG": "Cântico dos Cânticos é um poema de amor entre dois enamorados, lido também como imagem do amor de Deus.",
    "ISA": "Isaías reúne os oráculos de um profeta de Jerusalém: juízo, consolo e a promessa de um Servo que traz salvação.",
    "JER": "Jeremias acompanha o profeta que anunciou a queda de Jerusalém, sofreu por isso e falou também de uma nova aliança.",
    "LAM": "Lamentações são poemas de luto pela destruição de Jerusalém, que misturam dor e esperança na fidelidade de Deus.",
    "EZK": "Ezequiel é o profeta do exílio na Babilônia, com visões da glória de Deus, juízo e a promessa de renovação.",
    "DAN": "Daniel mistura histórias de fidelidade na corte da Babilônia com visões sobre os reinos e o reino de Deus.",
    "HOS": "Oseias usa o casamento do profeta para mostrar o amor persistente de Deus por um povo infiel.",
    "JOL": "Joel parte de uma praga de gafanhotos para chamar o povo ao arrependimento e anunciar o derramar do Espírito.",
    "AMO": "Amós, pastor de Tecoa, denuncia a injustiça social e o culto vazio no reino do norte.",
    "OBA": "Obadias é o menor livro do Antigo Testamento e anuncia juízo sobre Edom, que se alegrou com a queda de Judá.",
    "JON": "Jonas conta a fuga de um profeta que não queria pregar a Nínive e descobre a compaixão de Deus por todos.",
    "MIC": "Miqueias denuncia a injustiça, anuncia o juízo e promete um governante que nascerá em Belém.",
    "NAM": "Naum anuncia a queda de Nínive, capital da Assíria, e consola Judá com a justiça de Deus.",
    "HAB": "Habacuque dialoga com Deus sobre a violência e a injustiça e termina com um cântico de confiança.",
    "ZEP": "Sofonias fala do dia do Senhor, de juízo sobre as nações e de um resto humilde que será restaurado.",
    "HAG": "Ageu anima os exilados que voltaram a reconstruir o templo e a colocar Deus em primeiro lugar.",
    "ZEC": "Zacarias traz visões para encorajar a reconstrução depois do exílio e anuncia um rei humilde.",
    "MAL": "Malaquias é o último livro profético do Antigo Testamento e chama o povo a voltar a Deus com sinceridade.",
    "MAT": "Mateus apresenta Jesus como o Messias prometido, rei e mestre, com o Sermão do Monte e muitas parábolas.",
    "MRK": "Marcos é o evangelho mais curto e direto, com ritmo rápido, que mostra Jesus em ação e a cruz como centro.",
    "LUK": "Lucas apresenta Jesus com atenção aos pobres, às mulheres e aos estrangeiros, e tem uma continuação nos Atos.",
    "JHN": "João conta a vida de Jesus em sinais e longos diálogos, para que o leitor creia e tenha vida em seu nome.",
    "ACT": "Atos narra o nascimento da igreja, do Pentecostes à chegada de Paulo a Roma, guiado pelo Espírito Santo.",
    "ROM": "Romanos é uma carta de Paulo que explica a justiça de Deus e a salvação pela fé para judeus e não judeus.",
    "1CO": "Primeira Coríntios responde a problemas reais da igreja em Corinto, de divisões a ordem no culto, e traz o hino ao amor.",
    "2CO": "Segunda Coríntios é uma carta pessoal em que Paulo defende seu ministério e fala de força na fraqueza.",
    "GAL": "Gálatas defende que somos aceitos pela fé em Cristo e não pelo cumprimento da Lei.",
    "EPH": "Efésios mostra a igreja como um só corpo em Cristo e orienta a vida cristã em casa e no mundo.",
    "PHP": "Filipenses é uma carta de alegria escrita na prisão, com o hino de Cristo que se esvaziou.",
    "COL": "Colossenses afirma a supremacia de Cristo sobre toda a criação e sobre qualquer filosofia que o diminua.",
    "1TH": "Primeira Tessalonicenses anima uma igreja jovem e perseguida e fala da volta de Jesus.",
    "2TH": "Segunda Tessalonicenses esclarece dúvidas sobre a volta de Jesus e pede firmeza e trabalho diário.",
    "1TI": "Primeira Timóteo orienta o jovem Timóteo sobre ensino, culto e liderança na igreja de Éfeso.",
    "2TI": "Segunda Timóteo é a última carta de Paulo, escrita na prisão, com um apelo a guardar a fé e anunciar o evangelho.",
    "TIT": "Tito orienta a organização das igrejas em Creta e lembra que a fé produz boas obras.",
    "PHM": "Filemom é um bilhete pessoal de Paulo pedindo que um senhor receba de volta, como irmão, o escravo Onésimo.",
    "HEB": "Hebreus mostra Jesus como superior aos anjos, a Moisés e aos sacerdotes, e incentiva a perseverar na fé.",
    "JAS": "Tiago é uma carta prática que insiste em que a fé verdadeira aparece nas obras, nas palavras e na justiça.",
    "1PE": "Primeira Pedro consola cristãos que sofrem e os chama a viver com esperança como estrangeiros no mundo.",
    "2PE": "Segunda Pedro alerta contra falsos mestres e lembra que Deus cumprirá suas promessas.",
    "1JN": "Primeira João liga a fé em Jesus ao amor concreto entre irmãos e à confiança de ter vida eterna.",
    "2JN": "Segunda João é uma breve carta que pede amor mútuo e cuidado com ensinos que negam Jesus.",
    "3JN": "Terceira João elogia a hospitalidade de Gaio e adverte contra o orgulho de Diótrefes.",
    "JUD": "Judas é uma carta curta que exorta a defender a fé e a permanecer no amor de Deus diante de falsos mestres.",
    "TOB": "Tobias é um relato familiar do período do exílio, com a viagem do jovem Tobias guiado pelo anjo Rafael. Faz parte do cânon católico e ortodoxo.",
    "JDT": "Judite conta como uma viúva corajosa salva sua cidade sitiada. Faz parte do cânon católico e ortodoxo; protestantes a leem como livro apócrifo.",
    "ESG": "Esta é a versão grega de Ester, que traz acréscimos com orações e referências explícitas a Deus. Faz parte do cânon católico e ortodoxo.",
    "WIS": "Sabedoria é um livro de reflexão sobre a justiça e a sabedoria de Deus, escrito em grego para judeus em ambiente helenista. Faz parte do cânon católico e ortodoxo.",
    "SIR": "Sirácida, também chamado Eclesiástico, reúne conselhos de sabedoria para a vida diária e louva a Deus pela criação e pela história. Faz parte do cânon católico e ortodoxo.",
    "BAR": "Baruc reúne orações de arrependimento e consolo para os exilados na Babilônia, atribuídas ao secretário de Jeremias. Faz parte do cânon católico e ortodoxo.",
    "1MA": "Primeiro Macabeus narra a revolta dos judeus contra o domínio grego no século II a.C. e a família dos Macabeus. Faz parte do cânon católico e ortodoxo.",
    "2MA": "Segundo Macabeus conta episódios da mesma resistência judaica e destaca a fé na ressurreição e a fidelidade até o martírio. Faz parte do cânon católico e ortodoxo.",
    "1ES": "Primeiro Esdras retoma a história da volta do exílio e da reconstrução do templo. É lido em algumas tradições ortodoxas.",
    "MAN": "A Oração de Manassés é uma breve prece de arrependimento atribuída ao rei Manassés de Judá. Aparece em algumas tradições ortodoxas.",
    "PS2": "O Salmo 151 é um breve poema atribuído a Davi, sobre sua escolha como pastor e ungido. Aparece em tradições ortodoxas.",
    "3MA": "Terceiro Macabeus conta uma perseguição aos judeus do Egito e seu livramento. É lido em algumas tradições ortodoxas.",
    "2ES": "Segundo Esdras reúne visões e diálogos sobre o sofrimento do povo e a justiça de Deus. É lido em algumas tradições.",
    "4MA": "Quarto Macabeus é um discurso filosófico que elogia a coragem dos mártires judeus como vitória da razão guiada pela fé. É lido em algumas tradições ortodoxas.",
    "DAG": "Esta é a versão grega de Daniel, com acréscimos como a oração no forno ardente e as histórias de Susana e de Bel. Faz parte do cânon católico e ortodoxo.",
    "REV": "Apocalipse registra visões de João sobre o conflito entre o bem e o mal e a vitória final de Cristo, em linguagem simbólica.",
}


def _connect():
    if not CONTEXT_FILE.exists():
        return None
    connection = sqlite3.connect(f"file:{CONTEXT_FILE}?mode=ro", uri=True, check_same_thread=False)
    connection.row_factory = sqlite3.Row
    return connection


def context_for(verse_id):
    """Texto gerado pela IA (ai=True) ou, na falta dele, a introdução do livro."""
    verse = corpus.verse_by_id(verse_id)
    if verse is None:
        return None
    base = {"verse_id": verse["id"], "reference": verse["reference"], "text": verse["text"], "ai": False}
    connection = _connect()
    row = None
    if connection is not None:
        try:
            row = connection.execute("SELECT * FROM contexto WHERE verse_id=?", (verse_id,)).fetchone()
        except sqlite3.Error:
            row = None
        finally:
            connection.close()
    if row:
        base.update({f: row[f] for f in FIELDS}, ai=True)
    else:
        intro = BOOK_INTRO.get(verse["book_code"], "")
        base.update(titulo=corpus.BOOKS.get(verse["book_code"], ""), contexto=intro, significado="",
                    aplicacao="", reflexao="")
    return base


def spoken_text(data, parts="completo"):
    pieces = [data["reference"] + ".", data["text"]]
    if parts != "verso":
        for label, key in (("Contexto", "contexto"), ("O que significa", "significado"),
                           ("Para a vida", "aplicacao"), ("Para refletir", "reflexao")):
            if data.get(key):
                pieces.append(f"{label}. {data[key]}")
    return "\n\n".join(pieces)


def clean_markdown(text):
    text = re.sub(r"^#+\s*", "", text, flags=re.M)
    text = re.sub(r"[*_`>]", "", text)
    text = re.sub(r"\(([^)]*\d+:\d+[^)]*)\)", r"\1", text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def _key():
    return current_app.config.get("OPENAI_API_KEY") or os.getenv("OPENAI_API_KEY")


def _limited(kind, limit, window):
    """Limite simples por visitante (conta ou endereço). Acertos de cache não contam."""
    user = current_user()
    who = f"u{user['id']}" if user else client_ip()
    queue = _hits[(kind, who)]
    now = time.monotonic()
    while queue and now - queue[0] > window:
        queue.popleft()
    if len(queue) >= limit:
        return True
    queue.append(now)
    return False


def _log_tts(text, cached, started, status="ok", model="", billable=False):
    user = current_user()
    seconds = len(text) / max(1, telemetry.conf("chars_per_minute_speech")) * 60
    telemetry.record_ai(get_db(), "tts", user_id=user["id"] if user else None, model=model or telemetry.conf("eleven_model"),
                        chars=len(text), seconds=seconds, cache_hit=cached, status=status, voice=billable,
                        latency_ms=int((time.monotonic() - started) * 1000))


LOGIN_FOR_VOICE = "Entre na sua conta para ouvir com a voz natural."


PLAN_FOR_VOICE = "Áudios novos com a voz natural fazem parte do plano. Por enquanto, vamos usar a voz do aparelho."


def _may_generate(user):
    """Só quem assina (ou tem licença manual) e o dono geram áudio novo na ElevenLabs. Conta grátis e visitante
    ouvem à vontade o que já foi gravado: uma conta grátis percorrendo as notas de versículo gastava a franquia
    do mês inteiro sem descontar crédito nenhum."""
    import billing
    return bool(user) and (_is_owner(user) or billing.has_study_license(get_db(), user["id"]))


def _visitor_reply(user=None):
    """Sem áudio gravado e sem direito a gerar: o navegador cai na voz do aparelho.
    Visitante recebe o convite para entrar; conta grátis, o aviso de que a voz nova é do plano."""
    if user:
        return jsonify(message=PLAN_FOR_VOICE, plan=True), 402
    return jsonify(message=LOGIN_FOR_VOICE, login=True), 401


def _speak(text, billable=False):
    """Converte em áudio, registra o uso e devolve a resposta HTTP. billable=True: conta na franquia do plano."""
    started = time.monotonic()
    user = current_user()
    try:
        audio, cached, model = voice.synthesize(text, cache_only=not _may_generate(user))
    except RuntimeError as error:
        if str(error) == "not_cached":
            return _visitor_reply(user)
        _log_tts(text, False, started, "error", billable=billable)
        return jsonify(message="A voz está indisponível agora."), 503
    _log_tts(voice.speakable(text), cached, started, model=model, billable=billable)
    return _audio(audio, cached)


def _speak_stream(text, billable=False):
    """Mesma voz, mas em fluxo: o <audio> começa a tocar quando chegam os primeiros bytes (GET, para ir em src=)."""
    started = time.monotonic()
    user = current_user()
    user_id = user["id"] if user else None
    try:
        chunks, info = voice.stream(text, cache_only=not _may_generate(user))
    except RuntimeError as error:
        if str(error) == "not_cached":
            return _visitor_reply(user)
        _log_tts(text, False, started, "error", billable=billable)
        return jsonify(message="A voz está indisponível agora."), 503

    def body():
        try:
            yield from chunks
        finally:
            # O registro de uso sai DEPOIS do áudio, sem atrasar o primeiro som.
            try:
                seconds = len(info["spoken"]) / max(1, telemetry.conf("chars_per_minute_speech")) * 60
                telemetry.record_ai(get_db(), "tts", user_id=user_id, model=info["model"] or telemetry.conf("eleven_model"),
                                    chars=info["chars"], seconds=seconds, cache_hit=info["cached"],
                                    status="ok" if info["done"] else "error", voice=billable,
                                    latency_ms=int((time.monotonic() - started) * 1000))
            except Exception:
                current_app.logger.warning("Uso de voz não registrado.")
    response = Response(stream_with_context(body()), mimetype="audio/mpeg",
                        headers={"Cache-Control": "private, max-age=86400", "X-Accel-Buffering": "no",
                                 "X-Voice-Cache": "hit" if info["cached"] else "miss"})
    response.direct_passthrough = True      # sem gzip nem buffer: cada pedaço sai assim que existe
    return response


@bp.get("/api/voz/fluxo")
def speak_flow():
    """Áudio em fluxo para src= do <audio>. Aceita texto assinado (t), versículo (verse) ou resposta de chat (chat)."""
    billable = False
    if request.args.get("t"):
        text = voice.read_speech_token(request.args["t"])
        if not text:
            abort(400)
    elif request.args.get("verse", type=int):
        data = context_for(request.args.get("verse", type=int))
        if data is None:
            abort(404)
        text = spoken_text(data, "verso" if request.args.get("parts") == "verso" else "completo")
    elif request.args.get("chat", type=int):
        if current_user() is None:
            abort(401)
        row = get_db().execute("""SELECT t.answer FROM study_turns t JOIN study_chats c ON c.id=t.chat_id
                                  WHERE c.id=? AND c.user_id=? ORDER BY t.id DESC LIMIT 1""",
                               (request.args.get("chat", type=int), g.user["id"])).fetchone()
        if row is None:
            abort(404)
        blocked = _plan_blocked()
        if blocked:
            return blocked
        text, billable = clean_markdown(row["answer"]), True
    else:
        abort(400)
    if _limited("tts", 30, 600):
        return jsonify(message="Muitos áudios em pouco tempo. Tente de novo em alguns minutos."), 429
    return _speak_stream(text, billable)


def _plan_blocked():
    """Assinante com o saldo de créditos esgotado não usa a IA até a renovação (ou o upgrade)."""
    import plans
    spent, info = plans.exhausted(get_db(), g.user["id"], g.user)
    return (jsonify(**plans.exhausted_reply(info)), 402) if spent else None


def _audio(data, cached):
    return Response(data, mimetype="audio/mpeg",
                    headers={"Cache-Control": "private, max-age=86400", "X-Voice-Cache": "hit" if cached else "miss"})


@bp.get("/api/contexto/<int:verse_id>")
def context(verse_id):
    data = context_for(verse_id)
    if data is None:
        abort(404)
    data["voice"] = voice.available()
    resp = jsonify(data)
    resp.headers["Cache-Control"] = "public, max-age=3600"
    return resp


@bp.post("/api/voz/falar")
def speak():
    payload = request.get_json(silent=True) or request.form
    verse_id = int(payload.get("verse_id") or 0)
    parts = "verso" if payload.get("parts") == "verso" else "completo"
    data = context_for(verse_id) if verse_id else None
    if data is None:
        abort(404)
    text = spoken_text(data, parts)
    if _limited("tts", 12, 600):
        return jsonify(message="Muitos áudios em pouco tempo. Tente de novo em alguns minutos."), 429
    return _speak(text)


@bp.post("/api/voz/texto")
def speak_text():
    """Lê um texto que o próprio site renderizou e assinou (botões Ouvir de /hoje, oração e humor)."""
    payload = request.get_json(silent=True) or {}
    text = voice.read_speech_token(str(payload.get("token") or ""))
    if not text:
        abort(400)
    if _limited("tts", 20, 600):
        return jsonify(message="Muitos áudios em pouco tempo. Tente de novo em alguns minutos."), 429
    return _speak(text)


@bp.post("/api/voz/resposta")
@login_required
def speak_answer():
    """Lê em voz alta a última resposta de uma conversa do próprio usuário."""
    payload = request.get_json(silent=True) or request.form
    chat_id = int(payload.get("chat_id") or 0)
    row = get_db().execute("""SELECT t.answer FROM study_turns t JOIN study_chats c ON c.id=t.chat_id
                              WHERE c.id=? AND c.user_id=? ORDER BY t.id DESC LIMIT 1""",
                           (chat_id, g.user["id"])).fetchone()
    if row is None:
        abort(404)
    if _limited("tts", 30, 600):
        return jsonify(message="Muitos áudios em pouco tempo. Tente de novo em alguns minutos."), 429
    blocked = _plan_blocked()
    if blocked:
        return blocked
    return _speak(clean_markdown(row["answer"]), billable=True)


@bp.post("/api/voz/transcrever")
@login_required
def transcribe():
    upload = request.files.get("audio")
    if not study._consented(get_db()):
        return jsonify(message="Marque a autorização de uso das mensagens antes de falar com o guia."), 403
    blocked = _plan_blocked()
    if blocked:
        return blocked
    key = _key()
    if upload is None or not key or not telemetry.conf("stt_enabled"):
        return jsonify(message="A transcrição está indisponível agora."), 503
    blob = upload.read(8_000_001)
    if not blob or len(blob) > 8_000_000:
        return jsonify(message="Áudio vazio ou longo demais (limite de cerca de 2 minutos)."), 400
    if _limited("stt", 20, 600):
        return jsonify(message="Muitas gravações em pouco tempo. Aguarde um pouco."), 429
    started = time.monotonic()
    extension = "mp4" if "mp4" in (upload.mimetype or "") else "ogg" if "ogg" in (upload.mimetype or "") else "webm"
    try:
        response = requests.post(
            "https://api.openai.com/v1/audio/transcriptions", headers={"Authorization": f"Bearer {key}"},
            data={"model": STT_MODEL, "language": "pt", "response_format": "json",
                  "prompt": "Pergunta de estudo bíblico em português do Brasil."},
            files={"file": (f"fala.{extension}", blob, upload.mimetype or "audio/webm")}, timeout=(5, 60))
    except requests.RequestException:
        return jsonify(message="Não foi possível transcrever agora."), 503
    if response.status_code != 200:
        current_app.logger.warning("Transcrição recusada (HTTP %s)", response.status_code)
        return jsonify(message="Não foi possível transcrever agora."), 503
    body = response.json()
    usage = body.get("usage") or {}
    seconds = usage.get("seconds") or len(blob) / 4000       # sem a duração, estimamos pelo tamanho do arquivo
    telemetry.record_ai(get_db(), "stt", user_id=g.user["id"], model=STT_MODEL, seconds=float(seconds),
                        input_tokens=usage.get("input_tokens", 0), output_tokens=usage.get("output_tokens", 0),
                        latency_ms=int((time.monotonic() - started) * 1000))
    return jsonify(text=(body.get("text") or "").strip()[:3000])


def context_total():
    """Quantas notas de versículo geradas por IA existem no arquivo de contexto (None se o arquivo não foi gerado)."""
    connection = _connect()
    if connection is None:
        return None
    try:
        return connection.execute("SELECT count(*) FROM contexto").fetchone()[0]
    except sqlite3.Error:
        return None
    finally:
        connection.close()
