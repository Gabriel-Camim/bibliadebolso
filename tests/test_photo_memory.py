"""Fotos enviadas não podem derrubar o servidor de 512 MB.

Uma foto de celular de 48 Mpx aberta inteira ocupa 144 MB; a versão antiga ainda fazia duas cópias do tamanho
original (girar e reduzir) e passava de 400 MB com uma foto só. O JPEG agora é decodificado já reduzido.
"""
import io
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image, ImageDraw, ImageFile

import panel
import social

ROOT = Path(__file__).resolve().parent.parent


def phone_jpeg(width, height, rotated=True):
    """Foto como a de um celular deitado de lado: o EXIF manda girar 90° (orientação 6)."""
    image = Image.new("RGB", (width, height), (200, 170, 120))
    draw = ImageDraw.Draw(image)
    for x in range(0, width, max(1, width // 40)):
        draw.line([(x, 0), (width - x, height)], fill=(40, 90, 160), width=5)
    exif = Image.Exif()
    if rotated:
        exif[0x0112] = 6
    out = io.BytesIO()
    image.save(out, "JPEG", quality=85, exif=exif)
    return out.getvalue()


class PhotoMemory(unittest.TestCase):
    def decoded_sizes(self, action):
        """Tamanhos em que o Pillow de fato decodificou cada imagem (é isso que ocupa a memória)."""
        sizes = []
        original = ImageFile.ImageFile.load

        def spy(image):
            sizes.append(image.size)
            return original(image)
        with patch.object(ImageFile.ImageFile, "load", spy):
            result = action()
        return result, sizes

    def test_a_big_jpeg_is_decoded_already_reduced_and_still_turned_upright(self):
        raw = phone_jpeg(6000, 4000)                     # 24 Mpx, deitada
        (big, small, width, height), sizes = self.decoded_sizes(lambda: social._process_image(raw))
        self.assertEqual((width, height), (1067, 1600))      # girada: em pé, lado maior no limite de 1600
        self.assertLessEqual(max(w * h for w, h in sizes), 3000 * 2000, sizes)   # nunca os 24 Mpx inteiros
        self.assertEqual(Image.open(io.BytesIO(big)).size, (1067, 1600))
        self.assertEqual(max(Image.open(io.BytesIO(small)).size), 480)

    def test_avatar_jpeg_is_decoded_already_reduced(self):
        raw = phone_jpeg(4000, 3000, rotated=False)
        (mime, data), sizes = self.decoded_sizes(lambda: panel._process_image(raw))
        self.assertEqual(mime, "image/webp")
        self.assertEqual(Image.open(io.BytesIO(data)).size, (panel.AVATAR_SIDE, panel.AVATAR_SIDE))
        self.assertLessEqual(max(w * h for w, h in sizes), 1000 * 750, sizes)

    def test_formats_that_decode_full_size_have_a_lower_pixel_limit(self):
        png = io.BytesIO()
        Image.new("1", (5000, 4400)).save(png, "PNG")            # 22 Mpx: 88 MB depois de aberto
        with self.assertRaises(ValueError) as refused:
            social._process_image(png.getvalue())
        self.assertIn("20 megapixels", str(refused.exception))
        small_png = io.BytesIO()
        Image.new("RGB", (900, 700), (10, 120, 40)).save(small_png, "PNG")
        self.assertEqual(social._process_image(small_png.getvalue())[2:], (900, 700))

    def test_a_48_megapixel_photo_stays_far_below_the_server_memory(self):
        with tempfile.TemporaryDirectory() as folder:
            photo = Path(folder) / "foto.jpg"
            photo.write_bytes(phone_jpeg(8000, 6000))
            probe = ("import resource, sys\n"
                     "sys.path.insert(0, sys.argv[1])\n"
                     "import social\n"
                     "raw = open(sys.argv[2], 'rb').read()\n"
                     "before = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss\n"
                     "social._process_image(raw)\n"
                     "print((resource.getrusage(resource.RUSAGE_SELF).ru_maxrss - before) // 1024)\n")
            done = subprocess.run([sys.executable, "-c", probe, str(ROOT), str(photo)], capture_output=True, text=True,
                                  cwd=ROOT, timeout=120)
        self.assertEqual(done.returncode, 0, done.stderr)
        extra_mb = int(done.stdout.strip().splitlines()[-1])
        self.assertLess(extra_mb, 150, f"uma foto de 48 Mpx custou {extra_mb} MB de memória")


if __name__ == "__main__":
    unittest.main()
