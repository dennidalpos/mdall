"""Poor images and Word files laid out with spaces."""

import random

import docx
import pytest
from conftest import convert
from PIL import Image, ImageDraw, ImageFont
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas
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
    text, _, confidence, _ = ocr.recognize(small, ITALIAN)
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
    text, _, _, gaps = ocr.recognize(small, ITALIAN)
    assert gaps
    assert "fornitura" in text
    noise = [line for line in text.split("\n") if not any(w in line for w in ("Contratto", "societ", "Pagamento"))]
    assert len(noise) <= 3


def test_clear_scans_are_not_touched():
    text, _, confidence, gaps = ocr.recognize(scan_image(), ITALIAN)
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
    assert text == f"Titolo centrato con {word} nella frase\n"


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
    text, _, confidence, doubt = ocr.recognize(page(4), Options())
    assert confidence >= ocr.LOW and doubt
    assert text == ocr._read(page(4), Options().languages, 200)[0] and ocr.GAP not in text
    assert "ocr_low_confidence" in run.codes("patchy.png")


def pale(image: Image.Image, lines: list[str]) -> Image.Image:
    """Add headings in light gray, which vanish when the engine turns the page into black and white."""
    font = ImageFont.truetype("arialbi.ttf", 38)
    for row, line in enumerate(lines):
        ImageDraw.Draw(image).text((150, 800 + row * 120), line, font=font, fill=190)
    return image


HEADINGS = ["Preparazione del reparto spedizioni", "Controllo delle etichette", "Chiusura del turno serale"]


def test_skipped_text_is_added_at_the_end_and_reported(tmp_path):
    (tmp_path / "in").mkdir()
    image = pale(page(0), HEADINGS)
    image.save(tmp_path / "in" / "pale.png")
    main, missed, confidence, doubt = ocr.recognize(image, Options())
    assert confidence >= ocr.LOW and "etichette" not in main and "skipped" in doubt and "at the end, out of order" in doubt
    assert missed.split("\n") == [f"- {line}" for line in HEADINGS]
    # The second look leaves the engine as it was, and changes neither the main text nor its confidence.
    assert ocr._read(image, Options().languages, 200) == (main, confidence)
    done = convert(tmp_path / "in")
    assert "ocr_low_confidence" in done.codes("pale.png")
    assert done.text("pale.png") == f"{main}\n\n{missed}\n"


def test_nothing_is_added_when_nothing_was_skipped():
    text, missed, confidence, doubt = ocr.recognize(page(0), Options())
    assert not (doubt or missed) and (text, confidence) == ocr._read(page(0), Options().languages, 200)


def test_skipped_text_of_a_scanned_pdf(tmp_path):
    (tmp_path / "in").mkdir()
    lines = [
        "Il magazzino consegna la merce ordinata entro cinque giorni",
        "La fattura riepiloga quantita prezzi e sconti del mese",
    ]
    image = Image.new("L", (1650, 2300), 255)
    for row, line in enumerate(lines):
        ImageDraw.Draw(image).text((150, 150 + row * 70), line, font=ImageFont.truetype("arial.ttf", 33), fill=0)
    pale(image, HEADINGS)
    for name, layer in ("scan.pdf", []), ("layer.pdf", lines):
        c = canvas.Canvas(str(tmp_path / "in" / name), pagesize=(595, 842))
        for row, line in enumerate(layer):  # visible text, under the picture
            c.drawString(60, 760 - row * 25, line)
        c.drawImage(ImageReader(image), 0, 0, 595, 842)
        c.showPage()
        c.drawString(60, 760, "Seconda pagina digitale con testo normale")
        c.save()
    done = convert(tmp_path / "in")
    text = done.text("scan.pdf")
    assert "ocr_low_confidence" in done.codes("scan.pdf")
    # At the end of its page, before the next one.
    added = "\n\n" + "\n".join(f"- {line}" for line in HEADINGS) + "\n\n"
    assert text.index("magazzino") < text.index(added) < text.index("Seconda pagina digitale")
    # The page already has its main text, which is not written twice. What it lacks is added and reported.
    text = done.text("layer.pdf")
    assert text.count("magazzino") == 1 and text.index("magazzino") < text.index(added)
    assert "ocr_low_confidence" in done.codes("layer.pdf")


def test_which_skipped_words_are_added(monkeypatch):
    class Item:
        def __init__(self, row, confidence):
            self.row, self.confidence = row, confidence

        def BoundingBox(self, _):
            return 0, self.row, 9, self.row + 1

        def Confidence(self, _):
            return self.confidence

    rows = [
        [("Montaggio", 95), ("del", 95), ("supporto", 95), ("superiore", 95), ("|", 95)],
        [("Fase", 95), ("2", 95), ("sconto", 95), ("10", 95), ("%", 95)],
        [("Pressione", 95), ("88", 40), ("xx", 20), ("bar", 95), ("--", 20)],
        [("7", 95), ("ab", 95)],  # scraps
        [("1250", 95)],
        [("Dubbia", 69)],
        [("<!--", 95), ("<!--page:", 95), ("9", 95), ("-->", 95)],
        [("```testo", 95)],
    ]
    looks = iter([[], [(Item(y, sure), text) for y, row in enumerate(rows) for text, sure in row]])
    monkeypatch.setattr(ocr, "_found", lambda *_: iter(next(looks)))
    assert ocr._skipped(Image.new("L", (200, 200), 255), Options().languages, 200).split("\n") == [
        "- Montaggio del supporto superiore",
        "- Fase 2 sconto 10 %",
        "- Pressione [?] bar",
        "- 1250",
        "- <! --page: 9",
        "- ```testo",
    ]


def test_equal_words_of_a_bad_line_are_all_kept(monkeypatch):
    class Item:
        def __init__(self, first, confidence):
            self.first, self.confidence = first, confidence

        def IsAtBeginningOf(self, _):
            return self.first

        def Confidence(self, _):
            return self.confidence

    row = [("Totale", 90), ("1250", 90), ("1250", 90), ("xx", 5), ("yyyyyyyyyyyyyyyy", 5), ("euro", 90), ("euro", 90)]
    monkeypatch.setattr(ocr, "_found", lambda *_: iter([(Item(i == 0, sure), text) for i, (text, sure) in enumerate(row)]))
    text, gaps = ocr._clear(Image.new("L", (200, 200), 255), Options().languages, 200)
    assert (text, gaps) == ("Totale 1250 1250 [?] euro euro", True)


def test_pictures_and_logos_are_not_skipped_text():
    chance = random.Random(3)
    image = page(0)
    # A photo: soft shapes with grain. A logo: a word in a disc.
    photo = Image.new("L", (90, 60))
    photo.putdata([chance.randint(20, 235) for _ in range(90 * 60)])
    photo = photo.resize((900, 600), Image.Resampling.BICUBIC)
    grain = Image.effect_noise(photo.size, 60)
    image.paste(Image.blend(photo, grain, 0.4), (150, 800))
    draw = ImageDraw.Draw(image)
    draw.ellipse((1200, 850, 1500, 1150), fill=60)
    draw.text((1240, 970), "FERRAMENTA", font=ImageFont.truetype("arialbd.ttf", 32), fill=200)
    text, _, confidence, doubt = ocr.recognize(image, Options())
    assert "magazzino" in text and confidence >= ocr.LOW and not doubt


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


def test_patterned_colored_background_is_read():
    image = Image.new("RGB", (900, 550), (185, 210, 200))
    draw = ImageDraw.Draw(image)
    for x in range(0, 900, 2):
        shade = 155 + (x * 60) // 900
        draw.line((x, 0, x, 550), fill=(shade - 15, shade + 10, shade), width=2)
    for y in range(0, 550, 16):
        pts = [(x, y + (10 if (x // 30) % 2 else -10)) for x in range(0, 920, 30)]
        draw.line(pts, fill=(130, 155, 145), width=2)
    font = ImageFont.truetype("arialbd.ttf", 34)
    draw.text((70, 80), "Documento di prova", font=font, fill=(25, 25, 30))
    draw.text((70, 170), "Comune di Esempio", font=font, fill=(25, 25, 30))
    draw.text((70, 260), "Codice AB12345CD", font=font, fill=(25, 25, 30))
    draw.text((70, 350), "Valido fino al 10.05.2032", font=font, fill=(25, 25, 30))
    text, _, confidence, _ = ocr.recognize(image, ITALIAN)
    assert confidence >= ocr.USELESS
    assert "Documento" in text and "Esempio" in text and "AB12345CD" in text


def test_low_res_dense_gray_text_recovers():
    image = Image.new("L", (1400, 900), 215)
    draw = ImageDraw.Draw(image)
    font = ImageFont.truetype("arial.ttf", 24)
    rows = [
        "Articolo alpha primo valore 12,45 secondo valore 18,90",
        "Articolo beta primo valore 23,10 secondo valore 31,40",
        "Articolo gamma primo valore 44,00 secondo valore 52,80",
        "Articolo delta primo valore 61,25 secondo valore 70,15",
        "Articolo omega primo valore 88,50 secondo valore 94,75",
    ]
    for i, line in enumerate(rows * 2):
        draw.text((50, 40 + i * 48), line, font=font, fill=45)
    small = image.resize((image.width // 2, image.height // 2), Image.Resampling.LANCZOS)
    plain_text, plain_conf = ocr._read(small, "ita", 200)
    text, _, confidence, _ = ocr.recognize(small, ITALIAN)
    assert confidence >= ocr.LOW
    assert confidence >= plain_conf
    assert "alpha" in text and "gamma" in text and "omega" in text
    assert len(text) >= len(plain_text) * 0.85
