"""Contraste dos botões ligados (Ouvir, Foco) e do play do narrador na Bíblia, nos temas dia, sépia e noite."""
import pathlib
import re
import unittest

CSS = pathlib.Path(__file__).resolve().parent.parent / "static" / "bible_browser.css"
HEX = r"#(?:[0-9a-fA-F]{6}|[0-9a-fA-F]{3})\b"


def luminance(color):
    if len(color) == 4:
        color = "#" + "".join(c * 2 for c in color[1:])
    channels = []
    for i in (1, 3, 5):
        v = int(color[i:i + 2], 16) / 255
        channels.append(v / 12.92 if v <= .03928 else ((v + .055) / 1.055) ** 2.4)
    return .2126 * channels[0] + .7152 * channels[1] + .0722 * channels[2]


def contrast(a, b):
    la, lb = sorted((luminance(a), luminance(b)), reverse=True)
    return (la + .05) / (lb + .05)


def rules():
    css = re.sub(r"/\*.*?\*/", "", CSS.read_text(encoding="utf-8"), flags=re.S)
    return [(m.group(1).strip(), m.group(2)) for m in re.finditer(r"([^{}]+)\{([^{}]*)\}", css)]


class ReaderToggleContrastTest(unittest.TestCase):
    def test_pressed_toggles_have_readable_text(self):
        """Texto do botão ligado precisa de 4,5:1 (texto pequeno). Antes: branco sobre #b88a2e, 3,1:1."""
        checked = 0
        for selector, body in rules():
            if not re.search(r'\.narrate-open\.on|\.focus-open\[aria-pressed="true"\]', selector):
                continue
            color = re.search(r"(?:^|;)\s*color\s*:\s*(" + HEX + ")", body)
            background = re.search(r"background(?:-color)?\s*:\s*(" + HEX + ")", body)
            if not (color and background):
                continue
            checked += 1
            with self.subTest(seletor=selector):
                self.assertGreaterEqual(contrast(color.group(1), background.group(1)), 4.5)
        self.assertGreaterEqual(checked, 5)

    def test_narrator_play_is_visible_at_night(self):
        """No tema noite o dourado (#d9b46a) é claro: o símbolo do play precisa ser escuro (ícone: pelo menos 3:1)."""
        night = [body for selector, body in rules() if selector == ':root[data-theme="night"] .nr-play']
        self.assertTrue(night)
        color = re.search(r"color\s*:\s*(" + HEX + ")", night[0]).group(1)
        self.assertGreaterEqual(contrast(color, "#d9b46a"), 3)

    def test_narrator_play_keeps_gold_when_focused(self):
        """Com o teclado, o fundo de foco de .nr-btn (dourado translúcido) não pode tomar o lugar do dourado do play:
        o símbolo escuro da noite sumiria sobre o fundo escuro."""
        focused = [body for selector, body in rules() if ".nr-play:focus-visible" in selector and ".nr-btn" not in selector]
        self.assertTrue(focused)
        self.assertRegex(focused[0], r"background\s*:\s*var\(--gold")


if __name__ == "__main__":
    unittest.main()
