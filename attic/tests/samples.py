"""Makes files to try the tools on, inside the box: python samples.py FOLDER"""
import subprocess
import sys
from pathlib import Path

import pillow_heif
from docx import Document
from PIL import Image, ImageDraw, ImageFont

to = Path(sys.argv[1])
pillow_heif.register_heif_opener()


def scene(w, h):
    im = Image.effect_noise((w // 4, h // 4), 60).resize((w, h)).convert("RGB")
    d = ImageDraw.Draw(im)
    d.rectangle((0, 0, w, h // 4), fill="red")  # the top is red, so turning shows
    d.ellipse((w // 3, h // 3, w // 2, h // 2), fill="yellow")
    return im


def words(im, text, size=60):
    ImageDraw.Draw(im).multiline_text((120, 160), text, fill="black", font=ImageFont.truetype("/usr/share/fonts/truetype/liberation/LiberationSerif-Regular.ttf", size), spacing=30)
    return im


exif = Image.Exif()
exif[0x0112], exif[0x0132] = 6, "2021:06:01 10:00:00"
# On its side, with a note saying which way is up, as phones do.
scene(1200, 1600).rotate(90, expand=True).save(to / "phone.jpg", quality=96, exif=exif)
scene(2400, 1800).save(to / "wide.jpg", quality=97)
scene(1600, 1200).save(to / "iphone.heic", quality=95)
glass = scene(800, 800).convert("RGBA")
glass.putalpha(Image.linear_gradient("L").resize((800, 800)))
glass.save(to / "glass.png")
frames = [Image.new("RGB", (50, 50), c) for c in ("red", "blue", "green")]
frames[0].save(to / "moving.gif", save_all=True, append_images=frames[1:])
(to / "broken.jpg").write_bytes(b"\xff\xd8\xff" + b"nonsense" * 500)

d = Document()
d.add_heading("Cover letter", 0)
for n in range(60):
    d.add_paragraph(f"Paragraph {n}: the quick brown fox jumps over the lazy dog, café and naïve.")
d.save(str(to / "letter.docx"))
(to / "notes.txt").write_text("Café £5\nسلام\n" * 5, encoding="utf-8")
(to / "table.csv").write_text("Item,Cost\nTea,3\n")
text = "Meeting on Tuesday about\nthe garden fence and\nthe price of timber"
words(Image.new("RGB", (1654, 2339), "white"), text).save(to / "scan.jpg", quality=90)
pages = [words(Image.new("RGB", (1654, 2339), "white"), f"Page number {n}\n{text}") for n in range(1, 4)]
pages[0].save(to / "scan.pdf", save_all=True, append_images=pages[1:], resolution=200)


def ff(*args):
    subprocess.run(["ffmpeg", "-v", "error", "-y", *args], check=True)


sound = ["-f", "lavfi", "-i", "sine=440:duration=6"]
film = lambda size: ["-f", "lavfi", "-i", f"testsrc2=size={size}:rate=30:duration=6"]  # noqa: E731
ff(*film("1920x1080"), *sound, "-c:v", "libx264", "-preset", "ultrafast", "-b:v", "20M", "-minrate", "20M", "-maxrate", "20M", "-bufsize", "20M", "-x264-params", "nal-hrd=cbr", "-c:a", "aac", str(to / "big.mov"))
ff("-display_rotation", "90", "-i", str(to / "big.mov"), "-c", "copy", str(to / "upright.mp4"))
ff(*film("1280x720"), "-c:v", "libx265", "-preset", "ultrafast", "-x265-params", "log-level=error:colorprim=bt2020:transfer=arib-std-b67:colormatrix=bt2020nc", "-pix_fmt", "yuv420p10le",
   "-color_primaries", "bt2020", "-color_trc", "arib-std-b67", "-colorspace", "bt2020nc", "-b:v", "12M", str(to / "bright.mp4"))
ff(*film("640x360"), "-c:v", "mpeg4", "-b:v", "3M", str(to / "old.avi"))
ff(*sound, "-c:a", "aac", str(to / "song.mp4"))
