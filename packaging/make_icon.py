"""Draw the application icon: uv run python packaging/make_icon.py"""

from pathlib import Path

from PIL import Image, ImageDraw

S = 1024
image = Image.new("RGBA", (S, S))
d = ImageDraw.Draw(image)
d.rounded_rectangle((40, 40, S - 40, S - 40), 200, fill="#1f6b52")
d.line([(210, 700), (210, 330), (380, 540), (550, 330), (550, 700)], fill="white", width=92, joint="curve")
d.line([(750, 320), (750, 600)], fill="white", width=92)
d.polygon([(620, 540), (880, 540), (750, 720)], fill="white")
target = Path(__file__).parents[1] / "src/mdall/gui/mdall.ico"
image.resize((256, 256), Image.LANCZOS).save(target, sizes=[(n, n) for n in (16, 24, 32, 48, 64, 128, 256)])
