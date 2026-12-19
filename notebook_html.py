"""HTML das páginas do caderno: lista fechada de marcas, sem atributos soltos, com marcações e passagens embutidas.

O editor do navegador manda o innerHTML da folha. Aqui ele vira um HTML pequeno e previsível:
- texto: p, h2, h3, strong, em, u, s, mark (com cor), a (só http/https ou caminho do site), br, hr;
- estrutura: ul, ol, li, blockquote;
- embutidos: <figure data-embed="marcacao|passagem|trilha" data-ref="..."></figure>, sempre vazios. O conteúdo deles é
  montado na hora de mostrar (render), então editar a marcação na Bíblia muda o que aparece na página.
Qualquer outra marca some, mas o texto dentro dela fica. Estilos, classes, scripts e eventos nunca passam.
"""
import html
import re
from html.parser import HTMLParser

BLOCKS = {"p", "h2", "h3", "ul", "ol", "li", "blockquote"}
INLINE = {"strong", "em", "u", "s", "mark", "a", "br"}
VOID = {"br", "hr"}
RENAME = {"b": "strong", "i": "em", "strike": "s", "del": "s", "ins": "u", "h1": "h2", "h4": "h3", "h5": "h3", "h6": "h3", "div": "p"}
TONES = {"gold", "sage", "rose", "blue"}
EMBEDS = {"marcacao", "passagem", "trilha"}
REF_OK = re.compile(r"^[A-Za-z0-9_.|:-]{1,80}$")
DROP_WITH_CONTENT = {"script", "style", "template", "iframe", "object", "noscript", "svg", "math", "head", "title"}
MAX_LEN = 200_000


def _href(value):
    value = (value or "").strip()
    if re.match(r"^https?://", value, re.I) or (value.startswith("/") and not value.startswith("//")):
        return value[:500]
    return None


class _Cleaner(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out = []
        self.stack = []          # marcas abertas que escrevemos (para fechar na ordem certa)
        self.skip = 0            # dentro de script/style/figura embutida: ignora tudo
        self.skip_tag = None

    def handle_starttag(self, tag, attrs):
        tag = tag.lower()
        if self.skip:
            if tag == self.skip_tag:
                self.skip += 1
            return
        if tag in DROP_WITH_CONTENT:
            self.skip, self.skip_tag = 1, tag
            return
        a = dict(attrs)
        if tag == "figure" or (a.get("data-embed") and tag in ("div", "section", "aside")):
            kind, ref = a.get("data-embed"), a.get("data-ref") or ""
            if kind in EMBEDS and REF_OK.match(ref):
                self._close_inline()
                self.out.append(f'<figure data-embed="{kind}" data-ref="{html.escape(ref)}"></figure>')
            self.skip, self.skip_tag = 1, tag
            return
        tag = RENAME.get(tag, tag)
        if tag == "hr":
            self._close_inline()
            self.out.append("<hr>")
            return
        if tag == "br":
            self.out.append("<br>")
            return
        if tag not in BLOCKS and tag not in INLINE:
            return
        if tag == "a":
            href = _href(a.get("href"))
            if not href:
                return
            self.out.append(f'<a href="{html.escape(href)}" rel="noopener nofollow">')
        elif tag == "mark":
            tone = a.get("data-tone") if a.get("data-tone") in TONES else "gold"
            self.out.append(f'<mark data-tone="{tone}">')
        else:
            self.out.append(f"<{tag}>")
        self.stack.append(tag)

    def handle_endtag(self, tag):
        tag = tag.lower()
        if self.skip:
            if tag == self.skip_tag:
                self.skip -= 1
                if not self.skip:
                    self.skip_tag = None
            return
        tag = RENAME.get(tag, tag)
        if tag not in self.stack:
            return
        while self.stack:
            top = self.stack.pop()
            self.out.append(f"</{top}>")
            if top == tag:
                break

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag.lower() not in VOID and tag.lower() != "figure":
            self.handle_endtag(tag)

    def handle_data(self, data):
        if not self.skip:
            self.out.append(html.escape(data, quote=False))

    def _close_inline(self):
        while self.stack and self.stack[-1] in INLINE:
            self.out.append(f"</{self.stack.pop()}>")

    def result(self):
        while self.stack:
            self.out.append(f"</{self.stack.pop()}>")
        return "".join(self.out)


def clean(raw):
    """HTML seguro e enxuto a partir do que o editor mandou."""
    parser = _Cleaner()
    parser.feed((raw or "")[:MAX_LEN * 2])
    parser.close()
    text = parser.result()
    # tira parágrafos vazios repetidos e espaços sobrando no fim
    text = re.sub(r"(<p>(\s|<br>)*</p>\s*){2,}", "<p><br></p>", text)
    text = re.sub(r"(<p>(\s|<br>)*</p>\s*)+$", "", text.strip())
    return text[:MAX_LEN]


EMBED_RE = re.compile(r'<figure data-embed="(marcacao|passagem|trilha)" data-ref="([^"]*)"></figure>')


def embeds(content):
    return [(m[1], html.unescape(m[2])) for m in EMBED_RE.finditer(content or "")]


def render(content, render_embed):
    """Troca cada figura vazia pelo HTML montado por render_embed(kind, ref)."""
    return EMBED_RE.sub(lambda m: render_embed(m[1], html.unescape(m[2])), content or "")


def plain(content, limit=220):
    """Primeiras palavras do texto (para o cartão no feed e no chat)."""
    text = re.sub(r"<figure[^>]*></figure>", " ", content or "")
    text = re.sub(r"</(p|h2|h3|li|blockquote)>", " ", text)
    text = html.unescape(re.sub(r"<[^>]+>", "", text))
    text = " ".join(text.split())
    return text[:limit] + ("…" if len(text) > limit else "")
