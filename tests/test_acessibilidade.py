"""Acessibilidade: botões que perdem o texto no celular continuam com nome para o leitor de tela."""
import pathlib
import re
import tempfile
import time
import unittest

from app import create_app
from community import _flag
from core import get_db

STATIC = pathlib.Path(__file__).resolve().parent.parent / "static"

# (arquivo, seletor) dos rótulos que somem da vista em telas estreitas. Com display:none o leitor de tela também
# deixa de ler o texto e o botão fica só com o ícone (sem nome) ou só com um número.
HIDDEN_ON_PHONE = [
    ("timeline.css", ".tl-act span.tl-lab"),                # Orar, Amém, Responder nas publicações da comunidade
    ("oracao.css", ".pz-tools #pz-music span"),             # Música de oração, no altar
    ("events.css", ".ev-filters summary > span"),           # Filtros, na lista de eventos
]


def rule_bodies(css, selector):
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    return [m.group(1) for m in re.finditer(r"(?:^|[{};])\s*" + re.escape(selector) + r"\s*\{([^{}]*)\}", css)]


class LabelsHiddenOnPhoneTest(unittest.TestCase):
    def test_labels_hidden_on_phone_stay_readable(self):
        for name, selector in HIDDEN_ON_PHONE:
            with self.subTest(arquivo=name, seletor=selector):
                bodies = rule_bodies((STATIC / name).read_text(encoding="utf-8"), selector)
                self.assertTrue(bodies, f"regra {selector} não encontrada em {name}")
                for body in bodies:
                    self.assertNotRegex(body, r"display\s*:\s*none")
                    self.assertRegex(body, r"clip-path\s*:\s*inset\(50%\)")
                    self.assertRegex(body, r"position\s*:\s*absolute")


class PostActionsNamesTest(unittest.TestCase):
    def setUp(self):
        self.dir = pathlib.Path(tempfile.mkdtemp())
        self.app = create_app({"TESTING": True, "SECRET_KEY": "x" * 40, "DATABASE": self.dir / "t.sqlite3",
                               "APP_DATA_DIR": str(self.dir), "OWNER_GOOGLE_SUB": "dono"})
        with self.app.app_context():
            db = get_db()
            with db:
                for i, sub in enumerate(("dono", "ana", "beto"), start=1):
                    db.execute("INSERT INTO users(google_sub,email,name,phone_e164,tutorial_seen) VALUES(?,?,?,?,1)",
                               (sub, f"{sub}@example.invalid", sub.title() + " Silva", f"+551198765432{i}"))
                    db.execute("INSERT INTO social_prefs(user_id,birthdate) VALUES(?,'1990-01-01')", (i,))
                db.execute("INSERT INTO community_settings(key,value) VALUES('enabled','1')")
                now = int(time.time())
                db.execute("""INSERT INTO posts(user_id,group_id,as_page,kind,body,created,audience,hidden)
                              VALUES(2,NULL,0,'post','Bom dia',?,'publico',0)""", (now,))
                db.execute("""INSERT INTO posts(user_id,group_id,as_page,kind,body,created,audience,hidden)
                              VALUES(2,NULL,0,'oracao','Pela cirurgia da minha mãe',?,'publico',0)""", (now - 5,))
                for post_id in (1, 2):
                    db.execute("INSERT INTO post_likes(post_id,user_id,created) VALUES(?,3,?)", (post_id, now))
        _flag[0] = 0.0
        self.ana = self.app.test_client()
        with self.ana.session_transaction() as s:
            s["_csrf"] = "tok"
            s["user_id"] = 2

    def actions(self, post_id):
        page = self.ana.get(f"/comunidade/p/{post_id}").get_data(as_text=True)
        return page.split('<div class="tl-acts">', 1)[1].split('<span class="tl-end">', 1)[0]

    def test_amen_reply_and_repost_keep_their_count(self):
        """O nome do botão vem do texto (Amém + número): um aria-label fixo escondia quantas pessoas disseram Amém."""
        acts = self.actions(1)
        amen = re.search(r'<button type="submit" class="tl-act"[^>]*>.*?</button>', acts, re.S).group(0)
        self.assertNotIn("aria-label", amen)
        self.assertIn('data-like-label>Amém</span>', amen)
        self.assertIn('<b data-like-count>1</b>', amen)
        reply = re.search(r'<a class="tl-act" href="[^"]*#comentarios"[^>]*>', acts).group(0)
        self.assertNotIn("aria-label", reply)
        repost = re.search(r'<summary class="tl-act is-rp"[^>]*>.*?</summary>', acts, re.S).group(0)
        self.assertNotIn("aria-label", repost)
        self.assertIn('<span class="visually-hidden">Repostar ou citar</span>', repost)

    def test_pray_button_has_a_name(self):
        acts = self.actions(2)
        pray = re.search(r'<button type="submit" class="tl-act is-pray sp-pray"[^>]*>.*?</button>', acts, re.S).group(0)
        self.assertIn('<span class="tl-lab" data-like-label>Orar</span>', pray)


if __name__ == "__main__":
    unittest.main()
