"""Render assets/icon.ico (used for VideoSync.exe) from the same shapes as assets/icon.svg.
Run once after changing the icon:  python tools/make_icon.py   (needs: pip install pillow)"""
from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent.parent
S = 1024  # draw large, then let Pillow downscale to every icon size
k = S / 64

img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
d = ImageDraw.Draw(img)
d.rounded_rectangle([0, 0, S - 1, S - 1], radius=14 * k, fill="#151A22")
d.rounded_rectangle([12 * k, 20 * k, 52 * k, 30 * k], radius=3 * k, fill="#7AA7FF")   # picture
d.rounded_rectangle([20 * k, 34 * k, 52 * k, 44 * k], radius=3 * k, fill="#C29BFF")   # sound

img.save(ROOT / "assets" / "icon.ico", sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
img.resize((256, 256), Image.LANCZOS).save(ROOT / "assets" / "icon.png")
print("Wrote assets/icon.ico and assets/icon.png")
