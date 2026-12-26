"""Poor images and Word files laid out with spaces."""

import random

import docx
import pytest
from conftest import convert
from PIL import Image, ImageDraw, ImageFont
from samples import scan_image

from mdall.converters import ocr
from mdall.core.models import Options

ITALIAN = Options(languages="ita")


def crop(image: Image.Image) -> Image.Image:
    return image.crop((image.width // 10, image.height // 20, image.width, image.height // 4))


def test_small_images_are_read_enlarged(monkeypatch):
    sizes = []
    read = ocr._read
    monkeypatch.setattr(ocr, "_read", lambda image, *rest: sizes.append(image.width) or read(image, *rest))
    small = crop(scan_image(dpi=200))
    small = small.resize((small.width // 4, small.height // 4), Image.Resampling.LANCZOS)
    plain = read(small, "ita", 200)[1]
    text, confidence, _ = ocr.recognize(small, ITALIAN)
    assert plain < ocr.LOW and confidence > plain
    assert max(sizes) >= small.width * 2
    assert "trenta giorni" in text


def test_scribbles_are_left_out_and_reported():
    image = crop(scan_image()).convert("L")
    canvas = Image.new("L", (image.width, image.height + 700), 255)
    canvas.paste(image)
    draw = ImageDraw.Draw(canvas)
    for row in range(9):
        y = image.height + 20 + row * 70
        for i in range(24):
            x = 60 + i * 60
            shape = (x, y + (i * 13 + row * 7) % 20, x + 35, y + 25 + (i * 7) % 25)
            draw.arc(shape, (i * 47) % 360, (i * 47) % 360 + 230, fill=0, width=3)
            draw.line((x + 10, y + 40, x + 30, y + (i * 11) % 30), fill=0, width=3)
    small = canvas.resize((canvas.width // 2, canvas.height // 2), Image.Resampling.LANCZOS)
    text, _, gaps = ocr.recognize(small, ITALIAN)
    assert gaps
    assert "fornitura" in text
    noise = [line for line in text.split("\n") if not any(w in line for w in ("Contratto", "societ", "Pagamento"))]
    assert len(noise) <= 3


def test_clear_scans_are_not_touched():
    text, confidence, gaps = ocr.recognize(scan_image(), ITALIAN)
    assert confidence >= ocr.LOW and not gaps
    assert ocr.GAP not in text


@pytest.mark.parametrize("bold", [False, True])
def test_layout_spaces_are_dropped(tmp_path, bold):
    (tmp_path / "in").mkdir()
    d = docx.Document()
    p = d.add_paragraph("          Titolo      centrato con ")
    p.add_run("parola").bold = bold
    p.add_run(" nella frase")
    d.save(tmp_path / "in" / "a.docx")
    text = convert(tmp_path / "in").text("a.docx")
    word = "**parola**" if bold else "parola"
    assert f"\nTitolo centrato con {word} nella frase" in text.replace("\n ", "\n")


def page(spoiled: int) -> Image.Image:
    """Clean lines, a drawing, and some lines printed over one another."""
    image = Image.new("L", (1650, 2300), 255)
    draw = ImageDraw.Draw(image)
    font = ImageFont.truetype("arial.ttf", 33)
    for row in range(8):
        draw.text((150, 150 + row * 70), "Il magazzino consegna la merce ordinata entro cinque giorni", font=font, fill=0)
    for row in range(spoiled):
        y = 800 + row * 90
        draw.text((150, y), "La fattura riepiloga quantita prezzi e sconti del mese", font=font, fill=0)
        draw.text((159, y + 7), "Ogni reso richiede il modulo firmato dal responsabile", font=font, fill=0)
    draw.ellipse((900, 1500, 1300, 1900), outline=0, width=12)
    draw.rectangle((150, 1500, 700, 1900), fill=90)
    for row in range(5):
        draw.line((100, 2000 + row * 30, 1550, 2000 + row * 30), fill=0, width=3)
    return image


def test_a_badly_read_part_is_reported_and_the_text_kept(tmp_path):
    (tmp_path / "in").mkdir()
    page(0).save(tmp_path / "in" / "clean.png")
    page(1).save(tmp_path / "in" / "odd line.png")
    page(4).save(tmp_path / "in" / "patchy.png")
    run = convert(tmp_path / "in")
    assert {name: o.status.value for name, o in run.outcomes.items()} == {
        "clean.png": "ok",
        "odd line.png": "ok",
        "patchy.png": "partial",
    }
    text, confidence, doubt = ocr.recognize(page(4), Options())
    assert confidence >= ocr.LOW and doubt
    assert text == ocr._read(page(4), Options().languages, 200)[0] and ocr.GAP not in text
    assert "ocr_low_confidence" in run.codes("patchy.png")


def test_the_ocr_engine_does_not_write_in_the_terminal(capfd):
    # Scattered numbers make its image library complain about boxes outside the page.
    chance = random.Random(1)
    image = Image.new("L", (500, 700), 255)
    draw = ImageDraw.Draw(image)
    for _ in range(60):
        at = chance.randint(-20, 480), chance.randint(-10, 690)
        number = str(chance.randint(10, 9999))
        font = ImageFont.truetype("arial.ttf", chance.choice((14, 22, 40)))
        draw.text(at, number, font=font, fill=chance.choice((0, 90)))
    ocr.recognize(image, Options())
    assert capfd.readouterr().err == ""
