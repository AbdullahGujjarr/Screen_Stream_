"""Draws the app icon (assets/icon.ico) - a red record dot on a dark rounded tile."""
import os
import sys

from PIL import Image, ImageDraw

out = sys.argv[1] if len(sys.argv) > 1 else os.path.join(os.path.dirname(__file__), "..", "assets", "icon.ico")
os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)

S = 1024
img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
d = ImageDraw.Draw(img)
d.rounded_rectangle((40, 40, S - 40, S - 40), radius=220, fill=(30, 31, 36, 255))
d.ellipse((232, 232, S - 232, S - 232), outline=(255, 255, 255, 255), width=44)
d.ellipse((330, 330, S - 330, S - 330), fill=(229, 72, 77, 255))
img.save(out, sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
print("wrote", os.path.abspath(out))
