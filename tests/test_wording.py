"""Cada coisa tem um nome só no que o visitante lê: "chat de voz" e "trilhas de estudo"."""
import re
from pathlib import Path
from unittest import TestCase

ROOT = Path(__file__).resolve().parent.parent
OLD_NAMES = re.compile(r"conversa ao vivo|planos de leitura", re.IGNORECASE)


class WordingTest(TestCase):
    def visitor_files(self):
        for path in sorted((ROOT / "templates").glob("*.html")):
            if not path.name.startswith("admin_"):           # o painel do dono pode usar os nomes internos
                yield path
        yield from sorted((ROOT / "static").glob("*.js"))
        yield ROOT / "static" / "manifest.webmanifest"

    def test_visitor_text_uses_one_name_for_each_thing(self):
        found = []
        for path in self.visitor_files():
            for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
                if OLD_NAMES.search(line):
                    found.append(f"{path.relative_to(ROOT)}:{number}")
        self.assertEqual(found, [])

    def test_voice_chat_messages_use_the_button_name(self):
        source = (ROOT / "realtime.py").read_text(encoding="utf-8")
        messages = re.findall(r'message=\(?\s*"([^"]+)"', source) + re.findall(r'"(Você usou[^"]+)"', source)
        self.assertTrue(messages)
        for text in messages:
            self.assertNotRegex(text, OLD_NAMES, text)
