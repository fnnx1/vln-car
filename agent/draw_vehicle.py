"""Regenerate the simulation reference with Pillow and Noto Sans."""

from pathlib import Path
from PIL import Image, ImageDraw, ImageFont

base = Path(__file__).parent
navy, teal, red, grey = "#153247", "#007e7a", "#ca351c", "#526879"


def label(x, y, s, color=navy, size=20, anchor="lm"):
    font = ImageFont.truetype("NotoSans-Bold.ttf", size)
    d.text((x, y), s, font=font, fill=color, anchor=anchor)


def line(points, color=navy, width=3):
    d.line(points, fill=color, width=width)


def dot(x, y, r, c):
    d.ellipse((x - r, y - r, x + r, y + r), fill=c, outline="white", width=2)


def dimension(x1, x2, y, text):
    line([(x1, y), (x2, y)], red)
    for x in (x1, x2):
        line([(x, y - 9), (x, y + 9)], red)
    label((x1 + x2) // 2, y - 21, text, red, 23, "mm")


# Exterior, with the optical center called out on the original rendering.
im = Image.open(base / "vehicle.png").convert("RGB")
d = ImageDraw.Draw(im)
line([(438, 119), (503, 45), (609, 45)], red)
dot(438, 119, 11, red)
label(608, 24, "CAMERA", red, 24, "rm")
im.save(base / "vehicle_camera.png")

# Top view, 14 pixels/cm. Front and rear dimensions share the same origin.
im = Image.new("RGB", (720, 480), "white")
d = ImageDraw.Draw(im)
label(20, 29, "TOP VIEW", grey, 21)
d.rounded_rectangle((136, 92, 500, 400), 15, fill="#e0f3f2", outline=teal, width=4)
for x in (166, 392):
    for y in (92, 359):
        d.rounded_rectangle((x, y, x + 78, y + 41), 8, fill=navy)
line([(136, 246), (518, 246)], teal)
dot(136, 246, 9, navy)
dot(318, 246, 10, teal)
dot(518, 246, 12, red)
label(123, 246, "REAR", navy, 24, "rm")
label(318, 279, "CENTER", teal, 23, "mm")
label(534, 206, "CAMERA", red, 22)
line([(541, 246), (673, 246)], teal, 6)
d.polygon([(670, 230), (702, 246), (670, 262)], fill=teal)
label(536, 285, "FORWARD", teal, 21)
dimension(136, 518, 64, "CAMERA TO REAR")
dimension(318, 518, 336, "TO CENTER")
label(360, 440, "Lens sits just ahead of the nose.", navy, 23, "mm")
im.save(base / "vehicle_top.png")

# Side section, 10 pixels/cm. Ground distances start at the nose.
im = Image.new("RGB", (800, 400), "white")
d = ImageDraw.Draw(im)
label(24, 30, "SIDE VIEW", grey, 21)
d.polygon([(333, 114), (800, 73), (800, 280), (576, 280)], fill="#cdeee9")
d.polygon([(333, 114), (576, 280), (320, 280)], fill="#ffe5d8")
d.rounded_rectangle((60, 187, 320, 245), 10, fill=teal)
for x in (110, 266):
    dot(x, 246, 35, navy)
    dot(x, 246, 15, grey)
d.rectangle((268, 99, 319, 191), fill=navy)
dot(333, 114, 11, red)
label(333, 80, "CAMERA", red, 22, "mm")
label(631, 169, "VISIBLE", teal, 24, "mm")
label(398, 251, "HIDDEN", red, 21, "mm")
line([(10, 280), (795, 280)])
line([(320, 281), (320, 353)], grey, 2)
line([(576, 281), (576, 353)], grey, 2)
dimension(320, 576, 341, "BLIND AREA")
label(320, 373, "NOSE", navy, 18, "mm")
label(576, 373, "FIRST VISIBLE FLOOR", teal, 18, "mm")

im.save(base / "vehicle_side.png")
