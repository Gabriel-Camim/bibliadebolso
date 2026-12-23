"""Arrecadação, etapa 7: a página pública da campanha e o compartilhamento.

O que existe nesta etapa
  - /campanhas/<id>-<slug>: abre sem conta e com a comunidade fechada (fica fora de social.gate()). Slug errado ou ausente
    redireciona (301) para o certo, levando o ?de=. Quem vê o quê, por estado:
      rascunho, assinaturas, em análise, cancelada e retirada: só a equipe (e o dono do site), com a faixa de prévia; 404
        para o público;
      agendada: o público vê "Abre em…" sem as fotos; a equipe vê a página inteira com a faixa;
      aberta, pausada, encerrada e concluída: a página inteira para todos;
      suspensa: o público vê só o cabeçalho e o aviso, sem fotos nem história; a equipe vê tudo com a faixa.
    noindex em tudo o que não é aberta, pausada, encerrada ou concluída.
  - Andamento: progress() recebe o que entrou (received(), com as contribuições confirmadas da etapa 8) e devolve a barra
    com um trecho por item do plano, o texto para leitor de tela e a próxima etapa.
  - SEO e cartão: título "{título} · {igreja}", descrição do resumo, canonical sem ?de=, og:image 1200×630 recortada da capa
    no ponto de enquadramento, gerada uma vez com Pillow e guardada (fund_og_images), JSON-LD DonateAction.
  - Compartilhar: a folha única do site (share_sheet.js) com data-tag-source, que põe ?de=whatsapp|link|feed em cada canal;
    cartaz A4 e telão 16:9 com QR (segno) em /campanhas/<id>/cartaz, com ?de=cartaz no QR.
  - ?de=: contagem por dia e origem em fund_source_daily (sem cookie, sem pessoa, respeitando DNT e GPC, sem robôs e sem a
    equipe), gravada por core.defer_write para não segurar a página. É o que o painel (etapa 13) vai ler.
  - Denunciar: formulário simples (com conta), uma vez por conta; a etapa 16 (fund_moderation) grava, conta e pausa.
  - Orações e comentários (etapa 11): fund_talk.block() monta a seção depois das novidades (render()); quando uma oração
    ou um comentário é recusado, render() volta a página com o texto digitado e o erro ao lado do campo.

Uma ida ao banco por bloco: campanha com igreja e conta, itens, fotos, assinaturas. Valores em centavos.
"""
import io
import json
import time
from datetime import date, datetime

from flask import Blueprint, Response, abort, current_app, flash, redirect, render_template, request, url_for

import fund_campaigns as fcamp
import fund_connect
import fund_moderation
import fund_sign
import fundraising
from accounts import _is_owner, current_user
from core import defer_write, get_db

bp = Blueprint("fund_page", __name__)

BRT = fundraising.BRT
OG_SIZE = (1200, 630)
SOURCES = ("whatsapp", "cartaz", "feed", "mapa", "igreja", "live", "link")
TEAM_ONLY = ("rascunho", "aguarda_responsavel", "aguarda_tesouraria", "em_analise", "cancelada", "retirada")
INDEXABLE = ("aberta", "pausada", "encerrada", "concluida")
PHOTOS_PUBLIC = fcamp.PUBLIC_PHOTO_STATES
STORY_LEAD = 520          # letras da história antes de "Ler a história inteira"
REPORT_REASONS = fund_moderation.REASONS          # etapa 16: os motivos e a pausa automática estão em fund_moderation
REPORT_NOTE_MAX = fund_moderation.NOTE_MAX


def init(db):
    db.executescript("""
        -- Visitas à página pública por dia e origem (?de=). Só contagem: nenhuma pessoa, nenhum cookie.
        CREATE TABLE IF NOT EXISTS fund_source_daily (
            campaign_id INTEGER NOT NULL, day TEXT NOT NULL, source TEXT NOT NULL, views INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY(campaign_id, day, source)
        );
        -- O cartão 1200×630 dos links (og:image), feito uma vez a partir da capa e do ponto de enquadramento.
        CREATE TABLE IF NOT EXISTS fund_og_images (
            campaign_id INTEGER PRIMARY KEY, photo_id TEXT NOT NULL, focus TEXT NOT NULL, data BLOB NOT NULL, created INTEGER NOT NULL
        );
    """)


def _now():
    return int(time.time())


def path_of(camp):
    return f"/campanhas/{camp['id']}-{camp['slug'] or fcamp.slugify(camp['title'])}"


def public_name(name):
    """'Carlos Eduardo Almeida' → 'Carlos Almeida': o nome com que a pessoa aparece como responsável na página."""
    parts = [p for p in (name or "").split() if p]
    return " ".join(parts[:1] + parts[-1:]) if len(parts) > 1 else (parts[0] if parts else "")


def initials(name):
    """'Igreja Esperança' → 'IE': o avatar da igreja quando não há foto."""
    words = [w for w in (name or "").split() if w[:1].isalpha() and len(w) > 2] or (name or "?").split()
    return "".join(w[0] for w in words[:2]).upper()


def count_text(n):
    """Contagem de contribuições para o público. Abaixo de 5 vira "menos de 5" (regra do produto)."""
    if not n:
        return "nenhuma contribuição"
    if n < 5:
        return "menos de 5 contribuições"
    return f"{n:,} contribuições".replace(",", ".")


def days_left(ends_on, today=None):
    """("Faltam 19 dias", "até 10/01/2027") ou (None, None) sem prazo."""
    end = fcamp.parse_date(ends_on)
    if not isinstance(end, date):
        return None, None
    n = (end - (today or fcamp.today())).days
    until = f"até {end:%d/%m/%Y}"
    if n > 1:
        return f"Faltam {n} dias", until
    if n == 1:
        return "Falta 1 dia", until
    if n == 0:
        return "Termina hoje", None
    return f"Terminou em {end:%d/%m/%Y}", None


# ───────── leitura (uma ida ao banco por bloco)
def load(db, cid):
    """A campanha com a igreja, a conta de recebimento, o que entrou (etapa 8) e quantos comprovantes publicados há (etapa
    14), numa consulta. None se não existe."""
    import fund_give
    row = db.execute(f"""SELECT c.*, g.slug AS g_slug, g.name AS g_name, g.hidden AS g_hidden, g.owner_id AS g_owner, g.about AS g_about,
                               p.city AS g_city, p.uf AS g_uf, p.denomination AS g_denomination,
                               a.legal_name AS acc_legal, a.cnpj AS acc_cnpj, {fund_give.TOTALS_SQL},
                               (SELECT count(*) FROM fund_expenses e WHERE e.campaign_id=c.id AND e.status='publicado') AS n_expenses
                        FROM fund_campaigns c JOIN groups g ON g.id=c.group_id
                        LEFT JOIN church_profiles p ON p.group_id=c.group_id LEFT JOIN fund_accounts a ON a.group_id=c.group_id
                        WHERE c.id=?""", (fund_give.live(), fund_give.live(), cid)).fetchone()
    return dict(row) if row else None


def items_of(db, cid):
    return [dict(r) for r in db.execute("SELECT id, position, label, detail, planned_cents FROM fund_plan_items WHERE campaign_id=? "
                                        "ORDER BY position, id", (cid,))]


def photos_of(db, cid):
    """Capa e galeria (sem os bytes), com os dois recortes em CSS."""
    out = {"capa": None, "galeria": []}
    # Foto da galeria sem descrição fica fora até ser descrita (etapa 17: no ar, a foto nova entra na hora, sem a descrição).
    for r in db.execute("""SELECT id, role, position, w, h, fx, fy, alt_text FROM fund_photos WHERE campaign_id=?
                           AND (role='capa' OR length(trim(alt_text))>=?) ORDER BY role, position, created""", (cid, fcamp.ALT_MIN)):
        p = dict(r, pos43=fcamp.object_position(r["w"], r["h"], 4 / 3, r["fx"], r["fy"]),
                 pos169=fcamp.object_position(r["w"], r["h"], 16 / 9, r["fx"], r["fy"]),
                 url=url_for("fund_campaigns.photo", cid=cid, pid=r["id"]))
        if r["role"] == "capa":
            out["capa"] = p
        else:
            out["galeria"].append(p)
    out["all"] = ([out["capa"]] if out["capa"] else []) + out["galeria"]
    return out


def signed_term(db, camp):
    """Quem assinou a revisão em vigor, com o código de verificação, e o que foi congelado (razão social, CNPJ, prazo das
    contas), numa consulta. None antes do envio."""
    if not camp["revision"]:
        return None
    rows = db.execute("""SELECT r.status AS rev_status, r.kind AS rev_kind, json_extract(r.snapshot_json, '$.regras.contas_ate') AS contas_ate,
                                json_extract(r.snapshot_json, '$.igreja.razao_social') AS legal_name,
                                json_extract(r.snapshot_json, '$.igreja.cnpj') AS cnpj,
                                s.id AS sid, s.full_name, s.role_title, s.signed_at, s.verify_code
                         FROM fund_revisions r LEFT JOIN fund_signatures s ON s.id IN (r.sig1_id, r.sig2_id)
                         WHERE r.campaign_id=? AND r.revision=? ORDER BY s.id IS NOT r.sig1_id, s.signed_at""", (camp["id"], camp["revision"])).fetchall()
    if not rows:
        return None
    first = rows[0]
    people = [{"name": public_name(r["full_name"]), "role": (r["role_title"] or "").lower(), "at": r["signed_at"], "code": r["verify_code"]}
              for r in rows if r["sid"]]
    last = people[-1] if people else None          # a segunda assinatura fecha o termo; o código dela confere as duas
    proof = fcamp.parse_date(first["contas_ate"] or "")
    return {"status": first["rev_status"], "kind": first["rev_kind"], "legal_name": first["legal_name"], "cnpj": first["cnpj"], "people": people,
            "signed_at": last["at"] if last else None, "code": last["code"] if last else "",
            "proof_until": proof if isinstance(proof, date) else None}


def received(db, camp):
    """O que entrou na campanha: {'cents', 'count'}. Contribuições confirmadas (etapa 8), menos reembolsos e contestações."""
    import fund_give
    if "raised_cents" in camp:          # já veio com a campanha (load), sem outra ida ao banco
        return {"cents": max(0, camp["raised_cents"] or 0), "count": camp["paid_count"] or 0}
    return fund_give.totals(db, camp["id"])


def updates(db, camp):
    """Novidades publicadas pela igreja, da mais nova para a mais antiga: [{id, title, body, created, photo}]. As novidades
    completas (com foto e aviso) chegam depois; a página já tem o lugar e o compartilhar de cada uma."""
    return []


# ───────── andamento
def progress(items, goal_cents, reserve_cents, raised_cents, count):
    """A barra da campanha: um trecho por item do plano (e a reserva), preenchidos na ordem do plano. Também o texto para
    leitor de tela, a porcentagem e a próxima etapa ("Faltam R$ 5.570 para completar o item 1, telhas e estrutura")."""
    goal = goal_cents or sum(i["planned_cents"] or 0 for i in items) + (reserve_cents or 0)
    parts = [{"label": i["label"], "n": n, "cents": i["planned_cents"] or 0} for n, i in enumerate(items, 1) if i["planned_cents"]]
    if reserve_cents:
        parts.append({"label": "Reserva para imprevistos", "n": None, "cents": reserve_cents})
    left = max(raised_cents, 0)
    nxt = None
    for p in parts:
        got = min(left, p["cents"])
        left -= got
        p["fill"] = round(100 * got / p["cents"], 1) if p["cents"] else 0
        p["full"] = got >= p["cents"]
        if nxt is None and not p["full"]:
            nxt = (p, p["cents"] - got)
    pct = int(100 * raised_cents / goal) if goal else 0
    raised_txt, goal_txt = fundraising.money(raised_cents, True), fundraising.money(goal, True)
    aria = f"{raised_txt} de {goal_txt}, {pct} por cento."
    next_text = ""
    if nxt and raised_cents and nxt[0]["n"]:
        part, missing = nxt
        aria += f" Item {part['n']}, {part['label'].lower()}, com {int(part['fill'])} por cento."
        next_text = f"Faltam {fundraising.money(missing, True)} para completar o item {part['n']}, {part['label'][:1].lower()}{part['label'][1:]}."
    return {"raised": raised_cents, "goal": goal, "pct": pct, "parts": parts, "aria": aria, "next": next_text, "count": count,
            "count_text": count_text(count), "raised_text": raised_txt, "goal_text": goal_txt, "reached": bool(goal) and raised_cents >= goal}


def _when(stamp, fmt="%d/%m/%Y"):
    return datetime.fromtimestamp(stamp, BRT).strftime(fmt) if stamp else ""


def state_note(camp, prog, term, items=None):
    """O que substitui o andamento em cada estado (texto da tela final, como fatos com datas). (tom, frase) ou None."""
    st = camp["status"]
    if st == "agendada":
        at = camp["opens_at"]
        return ("info", f"Abre em {_when(at)} às {_when(at, '%H:%M')}.") if at else ("info", "Abre logo depois da aprovação.")
    if st == "pausada" and fund_moderation.public_pause_text(camp):         # pausa automática (etapa 16), sem detalhes
        return ("warn", fund_moderation.public_pause_text(camp))
    if st == "pausada":
        why = (camp["pause_reason"] or "").strip()
        return ("warn", f"Contribuições pausadas pela igreja: “{why}” As novidades continuam aqui." if why else
                "Contribuições pausadas pela igreja. As novidades continuam aqui.")
    if st == "encerrada":          # etapa 17: como encerrou, a sobra ou a falta pelo termo e o prazo das contas (fund_close)
        import fund_close
        return fund_close.page_note(get_db(), camp, prog, items, (term or {}).get("proof_until"))
    if st == "concluida":
        return ("ok", f"Contas apresentadas em {_when(camp['status_at'])}.")
    if st == "suspensa":
        return ("bad", "Campanha suspensa pela Bíblia de Bolso enquanto analisamos. Nada é cobrado enquanto isso.")
    if st == "aberta" and prog["reached"]:
        return ("ok", f"A meta foi alcançada. O que entrar a mais vai para {fcamp_lower(camp['surplus_plan'])}, como está no termo.")
    return None


def fcamp_lower(text):
    text = (text or "").strip().rstrip(".")
    return text[:1].lower() + text[1:]


def give_names():
    import fund_give
    return fund_give.NAME_MODES


def give_consent():
    import fund_give
    return fund_give.CONSENT_TEXT


def give_default_person(db, user):
    import fund_give
    return fund_give.default_person(db, user)


def give_state(db, camp, user, args=None):
    """O espaço Contribuir: a folha (etapa 8) quando a campanha recebe, ou a frase do motivo."""
    import fund_give
    return fund_give.sheet(db, camp, user, args)


def story_parts(story):
    """(o começo, o resto) da história, cortada entre parágrafos depois de cerca de STORY_LEAD letras."""
    paras = [p.strip() for p in (story or "").split("\n") if p.strip()]
    lead, size = [], 0
    for p in paras:
        if lead and size + len(p) > STORY_LEAD:
            break
        lead.append(p)
        size += len(p)
    return lead, paras[len(lead):]


def shortfall_text(camp, items):
    if camp["shortfall_mode"] == "outro" and camp["shortfall_plan"]:
        return camp["shortfall_plan"].rstrip(".") + "."
    first = items[0]["label"] if items else ""
    return "Tudo o que entrar fica com a igreja e vai para os itens na ordem acima." + (f" {first} primeiro." if first else "")


# ───────── quem vê
def team_role(db, camp, user):
    """'dono_site', 'equipe' (responsável pela página ou arrecadação), 'tesouraria' (pode assinar) ou None."""
    if not user:
        return None
    if _is_owner(user):
        return "dono_site"
    g = {"id": camp["group_id"], "owner_id": camp["g_owner"]}
    if fcamp.can_edit(db, g, user):
        return "equipe"
    import fund_states
    return "tesouraria" if fund_states.is_cosigner(db, g, user) else None


def mode_for(camp, team):
    """'full' (página inteira), 'limited' (só o aviso: agendada e suspensa para o público) ou None (404)."""
    st = camp["status"]
    if team:
        return "full"
    if st in TEAM_ONLY:
        return None
    if st == "suspensa":
        return "limited"
    if st == "agendada":
        return "scheduled"
    return "full"


def photos_visible(camp, team):
    return team or camp["status"] in PHOTOS_PUBLIC


def visible_or_404(db, cid, user):
    """(campanha, é da equipe) ou 404: módulo desligado, igreja escondida, campanha que o público não vê."""
    if not fund_sign.module_visible(db, user):
        abort(404)
    camp = load(db, cid)
    if camp is None or camp["g_city"] is None:
        abort(404)
    if camp["status"] == "agendada":        # conferência na hora do acesso: abre se a hora chegou
        import fund_states
        if camp["opens_at"] and camp["opens_at"] <= _now():
            fund_states.refresh(db, cid)
            camp = load(db, cid)
    if camp["status"] in ("aberta", "pausada"):     # etapa 17: e encerra se o prazo passou (o agendador faz o mesmo de hora em hora)
        import fund_close
        if fund_close.refresh(db, camp):
            camp = load(db, cid)
    role = team_role(db, camp, user)
    team = role is not None
    if camp["g_hidden"] and not (user and _is_owner(user)):
        abort(404)
    if mode_for(camp, team) is None:
        abort(404)
    camp["role"] = role
    return camp, team


# ───────── contagem por origem
def source_of(args):
    de = (args.get("de") or "").strip().lower()
    return de if de in SOURCES else "direto"


def count_view(camp, team):
    """Conta a visita por dia e origem. Não conta a equipe, robôs, quem pede para não ser acompanhado nem o que o público
    não vê inteiro."""
    if team or request.method != "GET" or camp["status"] not in INDEXABLE + ("agendada",):
        return
    if request.headers.get("DNT") == "1" or request.headers.get("Sec-GPC") == "1":
        return
    import telemetry
    if telemetry.parse_agent(request.headers.get("User-Agent"))[0] == "bot":
        return
    day = datetime.now(BRT).strftime("%Y-%m-%d")
    defer_write("""INSERT INTO fund_source_daily(campaign_id, day, source, views) VALUES(?,?,?,1)
                   ON CONFLICT(campaign_id, day, source) DO UPDATE SET views=views+1""", (camp["id"], day, source_of(request.args)))


def source_counts(db, cid, since=None):
    """{origem: visitas} da campanha (para o painel da etapa 13)."""
    sql, args = "SELECT source, SUM(views) AS n FROM fund_source_daily WHERE campaign_id=?", [cid]
    if since:
        sql += " AND day>=?"
        args.append(since)
    return {r["source"]: r["n"] for r in db.execute(sql + " GROUP BY source", args)}


# ───────── cartão para os links
def base_url():
    return (current_app.config.get("PUBLIC_BASE_URL") or "").rstrip("/")


def og_image(db, camp):
    """Os bytes do cartão 1200×630 da capa (JPEG), feitos uma vez e guardados. Refeitos só se a capa ou o enquadramento
    mudarem. None sem capa."""
    row = db.execute("""SELECT p.id, p.fx, p.fy, p.data, o.photo_id AS og_photo, o.focus AS og_focus, o.data AS og_data
                        FROM fund_photos p LEFT JOIN fund_og_images o ON o.campaign_id=p.campaign_id
                        WHERE p.campaign_id=? AND p.role='capa'""", (camp["id"],)).fetchone()
    if row is None:
        return None
    focus = f"{row['fx']:.3f},{row['fy']:.3f}"
    if row["og_data"] is not None and row["og_photo"] == row["id"] and row["og_focus"] == focus:
        return bytes(row["og_data"])
    from PIL import Image
    img = Image.open(io.BytesIO(row["data"])).convert("RGB")
    x, y, w, h = fcamp.crop_box(img.width, img.height, OG_SIZE[0] / OG_SIZE[1], row["fx"], row["fy"])
    card = img.crop((x, y, x + w, y + h)).resize(OG_SIZE, Image.LANCZOS)
    out = io.BytesIO()
    card.save(out, "JPEG", quality=84, optimize=True, progressive=True)
    data = out.getvalue()
    with db:
        db.execute("""INSERT INTO fund_og_images(campaign_id, photo_id, focus, data, created) VALUES(?,?,?,?,?)
                      ON CONFLICT(campaign_id) DO UPDATE SET photo_id=excluded.photo_id, focus=excluded.focus, data=excluded.data,
                      created=excluded.created""", (camp["id"], row["id"], focus, data, _now()))
    return data


def json_ld(camp, url, image, church_url):
    """schema.org/DonateAction: quem recebe é a igreja (nome e cidade; o CNPJ não vai)."""
    data = {"@context": "https://schema.org", "@type": "DonateAction", "name": camp["title"], "description": camp["summary"], "url": url,
            "actionStatus": "https://schema.org/PotentialActionStatus" if camp["status"] in ("aberta", "pausada") else
            "https://schema.org/CompletedActionStatus",
            "recipient": {"@type": "Organization", "name": camp["g_name"], "url": church_url,
                          "address": {"@type": "PostalAddress", "addressLocality": camp["g_city"], "addressRegion": camp["g_uf"], "addressCountry": "BR"}}}
    if camp["acc_legal"] and camp["acc_legal"] != camp["g_name"]:
        data["recipient"]["legalName"] = camp["acc_legal"]
    if image:
        data["image"] = image
    if camp["published_at"]:
        data["startTime"] = datetime.fromtimestamp(camp["published_at"], BRT).isoformat()
    end = fcamp.parse_date(camp["ends_on"])
    if isinstance(end, date):
        data["endTime"] = end.isoformat()
    return data


def share_item(camp, prog):
    church = camp["g_name"]
    title = f"Ajude a {church if church.lower().startswith('igreja') else 'igreja ' + church}: {camp['title']}."
    text = f"{prog['raised_text']} de {prog['goal_text']}" if prog["raised"] else f"Meta de {prog['goal_text']}"
    return {"title": title, "text": text, "message": f"{title}\n{camp['summary']}"}


# ───────── telas
def _no_index(resp):
    resp.headers["X-Robots-Tag"] = "noindex"
    return resp


def context(db, camp, team, user):
    items = items_of(db, camp["id"])
    shown = photos_visible(camp, team)
    pics = photos_of(db, camp["id"]) if shown else {"capa": None, "galeria": [], "all": []}
    term = signed_term(db, camp)
    if term and camp.get("proof_due"):          # encerrada: o prazo das contas conta do dia do encerramento (etapa 17)
        term = dict(term, proof_until=fcamp.parse_date(camp["proof_due"]) or term["proof_until"])
    got = received(db, camp)
    prog = progress(items, camp["goal_cents"], camp["reserve_cents"], got["cents"], got["count"])
    left, until = days_left(camp["ends_on"])
    lead, rest = story_parts(camp["story"])
    path = path_of(camp)
    base = base_url()
    church_url = url_for("social.group", slug=camp["g_slug"])
    indexable = camp["status"] in INDEXABLE and not camp["g_hidden"]
    image = (base + url_for("fund_page.card", cid=camp["id"])) if shown and pics["capa"] else ""
    give = give_state(db, camp, user, request.args)
    import fund_proofs
    proofs = fund_proofs.page_bits(db, camp, items, term) if mode_for(camp, team) == "full" else None     # etapa 14: as contas
    note = state_note(camp, prog, term, items)
    if proofs and proofs["note"]:
        note = proofs["note"]
    band = None
    if team and camp["status"] not in INDEXABLE:
        import fund_states
        band = {"label": fund_states.label(camp["status"]),
                "text": ("Só a equipe vê a página inteira. O público vê só o aviso." if camp["status"] == "suspensa" else
                         "Só a equipe vê esta página." if camp["status"] in ("cancelada", "retirada") else "Prévia: só a equipe vê.")}
    return dict(camp=camp, team=team, user=user, items=items, pics=pics, term=term, prog=prog, left=left, until=until,
                lead=lead, rest=rest, path=path, canonical_path=path, church_url=church_url, indexable=indexable,
                og_image=image, ld=json_ld(camp, base + path, image, base + church_url) if indexable else None,
                note=note, proofs=proofs, give=give, give_person=give_default_person(db, user) if give["can"] else None,
                name_modes=give_names(), consent_text=give_consent(), can_give=give["can"], give_text=give.get("text", ""), band=band, mode=mode_for(camp, team),
                share=share_item(camp, prog), news=updates(db, camp), shortfall=shortfall_text(camp, items),
                cnpj=(term or {}).get("cnpj") or fund_connect.show_cnpj(camp["acc_cnpj"] or ""),
                legal=(term or {}).get("legal_name") or camp["acc_legal"] or camp["g_name"],
                proof_until=(term or {}).get("proof_until"), reasons=REPORT_REASONS, money=fundraising.money,
                category=fundraising.CATEGORY_NAMES.get(camp["category"], ""), when=_when,
                live=camp["status"] in ("aberta", "pausada", "encerrada", "concluida"), initials=initials(camp["g_name"]),
                editor=camp.get("role") == "equipe", panel_url=panel_link(db, camp, user, team), **follow_state(db, camp, user))


def panel_link(db, camp, user, team):
    """O painel da campanha (etapa 13) para quem é da equipe e pode abrir; senão ''."""
    import fund_panel
    return url_for("fund_panel.panel", cid=camp["id"]) if team and fund_panel.can_view(db, camp, user) else ""


def follow_state(db, camp, user):
    """O botão Acompanhar (etapa 10): só com o módulo ligado, nos estados em que ainda há aviso a receber."""
    import fund_notices
    on = camp["status"] in ("agendada", "aberta", "pausada", "encerrada") and fundraising.is_open(db)
    return {"follow_on": on, "following": bool(on and user and fund_notices.following(db, camp["id"], user["id"]))}


@bp.get("/campanhas/<int:cid>")
@bp.get("/campanhas/<int:cid>-<slug>")
def page(cid, slug=None):
    db = get_db()
    user = current_user()
    camp, team = visible_or_404(db, cid, user)
    path = path_of(camp)
    if request.path != path:
        query = request.query_string.decode("utf-8", "ignore")
        return redirect(path + ("?" + query if query else ""), code=301)
    count_view(camp, team)
    return render(db, camp, team, user)


def render(db, camp, team, user, talk_draft=None, status=200):
    """A página inteira. talk_draft: o que a pessoa escreveu numa oração ou comentário recusado (etapa 11), que volta ao
    campo com o erro ao lado."""
    import fund_talk
    ctx = context(db, camp, team, user)
    ctx["talk"] = fund_talk.block(db, camp, user, request.args, talk_draft) if ctx["mode"] == "full" else None
    resp = current_app.make_response((render_template("fund_page.html", **ctx), status))
    if team or (user and ctx["talk"]):
        resp.headers["Cache-Control"] = "private, no-store"
    if not ctx["indexable"]:
        _no_index(resp)
    return resp


@bp.get("/campanhas/<int:cid>/imagem.jpg")
def card(cid):
    """O cartão dos links (og:image). Público quando as fotos da campanha são públicas."""
    db = get_db()
    camp, team = visible_or_404(db, cid, current_user())
    if not photos_visible(camp, team):
        abort(404)
    data = og_image(db, camp)
    if data is None:
        abort(404)
    return Response(data, mimetype="image/jpeg", headers={"Cache-Control": "private, max-age=600" if camp["status"] not in PHOTOS_PUBLIC
                                                          else "public, max-age=86400", "X-Content-Type-Options": "nosniff"})


def qr_svg(text, title):
    import segno
    out = io.BytesIO()
    qr = segno.make(text, error="m")
    qr.save(out, kind="svg", scale=10, border=2, dark="#1f2a22", light="#ffffff", xmldecl=False, svgns=True, title=title, nl=False)
    side = qr.symbol_size(scale=10, border=2)[0]
    size = f'width="{side}" height="{side}"'
    return out.getvalue().decode().replace(size, f'{size} viewBox="0 0 {side} {side}" role="img" aria-label="{title}"', 1)


@bp.get("/campanhas/<int:cid>/cartaz")
def poster(cid):
    """Cartaz A4 (padrão) ou telão 16:9 (?formato=telao) com QR para a página, que leva ?de=cartaz."""
    db = get_db()
    user = current_user()
    camp, team = visible_or_404(db, cid, user)
    if camp["status"] == "suspensa" and not team:
        abort(404)
    fmt = "telao" if request.args.get("formato") == "telao" else "a4"
    items = items_of(db, camp["id"])
    shown = photos_visible(camp, team)
    pics = photos_of(db, camp["id"]) if shown else {"capa": None, "galeria": [], "all": []}
    path = path_of(camp)
    target = (base_url() or request.host_url.rstrip("/")) + path + "?de=cartaz"
    left, until = days_left(camp["ends_on"])
    goal = camp["goal_cents"] or sum(i["planned_cents"] or 0 for i in items) + (camp["reserve_cents"] or 0)
    resp = current_app.make_response(render_template(
        "fund_poster.html", camp=camp, fmt=fmt, pics=pics, qr=qr_svg(target, "QR code da página da campanha"), path=path,
        short=target.split("://", 1)[-1].split("?", 1)[0], goal=fundraising.money(goal, True), until=until, team=team))
    return _no_index(resp)


@bp.post("/campanhas/<int:cid>/denunciar")
def report(cid):
    """Denúncia da campanha, com conta. Uma por conta e campanha; fund_moderation grava, conta e pausa (etapa 16)."""
    from core import client_ip
    db = get_db()
    user = current_user()
    camp, team = visible_or_404(db, cid, user)
    back = path_of(camp) + "#denunciar"
    if not user:
        return redirect(url_for("accounts.login", next=path_of(camp)), code=303)
    if team:
        flash("A equipe da campanha não denuncia a própria campanha. Para falar com a Bíblia de Bolso, use a ajuda do site.")
        return redirect(back, code=303)
    reason = request.form.get("reason")
    if reason not in dict(REPORT_REASONS):
        flash("Escolha o motivo da denúncia.")
        return redirect(back, code=303)
    note = " ".join((request.form.get("note") or "").split())[:REPORT_NOTE_MAX]
    if not fund_moderation.report(db, camp, user, reason, note, client_ip()):
        flash("Você já denunciou esta campanha. A Bíblia de Bolso vai analisar.")
        return redirect(back, code=303)
    flash("Denúncia recebida. A Bíblia de Bolso vai analisar. Obrigado por avisar.")
    return redirect(back, code=303)
