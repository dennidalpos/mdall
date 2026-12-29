"""PDF details that need their own page layout."""

import pypdfium2 as pdfium
import pytest
from conftest import convert
from PIL import Image, ImageDraw
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas
from reportlab.platypus import Paragraph, SimpleDocTemplate, Table, TableStyle

from mdall.converters.pdf_clean import unbox_images
from mdall.converters.pdf_tables import Cell, Line, as_form, lines_of, loose_form, rebuild

ROWS = [["Voce", "Q1", "Q2"], ["Ricavi netti", "10", "20"], ["Costi fissi", "5", "7"], ["Margine", "5", "13"]]


def test_rows_merged_between_rules_are_split(tmp_path):
    source = tmp_path / "in"
    source.mkdir()
    rules = TableStyle(
        [("LINEABOVE", (0, r), (-1, r), 1, "black") for r in (0, 1)] + [("LINEBELOW", (0, -1), (-1, -1), 1, "black")]
    )
    text = Paragraph("Testo normale prima e dopo. " * 9, getSampleStyleSheet()["BodyText"])
    SimpleDocTemplate(str(source / "a.pdf"), pagesize=A4).build([text, Table(ROWS, colWidths=110, style=rules), text])
    done = convert(source)
    assert "| Costi fissi | 5 | 7 |" in done.text("a.pdf")
    assert done.text("a.pdf").count("Margine") == 1


@pytest.fixture
def page(tmp_path):
    c = canvas.Canvas(str(tmp_path / "t.pdf"), pagesize=A4)
    for r, row in enumerate(ROWS):
        for col, text in enumerate(row):
            c.drawString(72 + col * 130, 700 - r * 16, text)
    c.save()
    document = pdfium.PdfDocument(tmp_path / "t.pdf")
    yield lines_of(document[0].get_textpage())
    document.close()


def test_merged_table_is_replaced(page):
    merged = "Prima\n\n|Voce|Q1|Q2|\n|---|---|---|\n|Ricavi netti Costi fissi<br><br>Margine|10 5 5|20 7 13|\n\nDopo"
    text, done, doubts = rebuild(merged, page)
    assert (done, doubts) == (1, 0)
    assert "| Margine | 5 | 13 |" in text and text.startswith("Prima") and text.endswith("Dopo")


def test_different_words_are_never_replaced(page):
    other = "|Voce|Q1|Q2|\n|---|---|---|\n|Ricavi netti Costi fissi Margine|10 5 5|20 7 999|"
    assert rebuild(other, page) == (other, 0, 0)


def test_merged_cells_that_cannot_be_split_are_reported(page):
    other = "|A|B|\n|---|---|\n|uno<br><br>due|1<br><br>2|"
    assert rebuild(other, page)[2] >= 1


def test_text_in_another_order_is_reported(page):
    text = "Margine 5 13 Costi fissi 5 7 Voce Q1 Q2 Ricavi netti 10 20"
    assert rebuild(text, page) == (text, 0, 1)


def test_two_columns_of_prose_are_not_a_table(tmp_path):
    c = canvas.Canvas(str(tmp_path / "t.pdf"), pagesize=A4)
    for r in range(8):
        for x in (50, 320):
            c.drawString(x, 700 - r * 14, "Una riga di prosa abbastanza lunga da colonna")
    c.save()
    document = pdfium.PdfDocument(tmp_path / "t.pdf")
    assert rebuild("testo", lines_of(document[0].get_textpage())) == ("testo", 0, 0)
    document.close()


def manual(path):
    """Eight pages with a running header and footer, bookmarks and a box that comes back at the bottom."""
    c = canvas.Canvas(str(path), pagesize=A4)
    for number in range(1, 9):
        c.setFont("Helvetica", 9)
        c.drawString(400, 800, "Manuale di prova")
        c.drawString(72, 40, f"Documento riservato   Pagina {number} di 8")
        c.setFont("Helvetica-Bold", 14)
        c.bookmarkPage(f"c{number}")
        c.bookmarkPage(f"s{number}")
        c.addOutlineEntry(f"Capitolo {number}", f"c{number}", level=0)
        c.drawString(72, 740, f"Capitolo {number}")
        c.addOutlineEntry(f"Sezione {number}", f"s{number}", level=1)
        c.drawString(72, 700, f"Sezione {number}")
        c.setFont("Helvetica", 11)
        for row in range(6):
            c.drawString(72, 660 - row * 14, f"Riga {row} del capitolo {number}, con un testo diverso in ogni pagina.")
        if number in (3, 5):
            c.drawString(110, 100, "Azione richiesta: spegnere la macchina prima di aprire")
            c.drawString(110, 86, "il coperchio, altrimenti si rischiano danni gravi.")
        c.showPage()
    c.save()


@pytest.fixture(scope="module")
def converted(tmp_path_factory):
    folder = tmp_path_factory.mktemp("manual")
    (folder / "in").mkdir()
    manual(folder / "in" / "m.pdf")
    return convert(folder / "in")


def test_box_repeated_on_near_pages_is_kept(converted):
    assert converted.text("m.pdf").count("spegnere la macchina") == 2


def test_running_header_and_footer_are_removed_without_a_warning(converted):
    text = converted.text("m.pdf")
    assert "Documento riservato" not in text and "Manuale di prova" not in text
    assert "text_coverage_low" not in converted.codes("m.pdf")


def test_heading_levels_come_from_the_bookmarks(converted):
    text = converted.text("m.pdf")
    assert "\n# Capitolo 4\n" in text and "\n## Sezione 4\n" in text


def test_terms_and_descriptions_are_kept_together(tmp_path):
    c = canvas.Canvas(str(tmp_path / "t.pdf"), pagesize=A4)
    rows = [
        ("Nome", "Il nome del file."),
        ("Stato", "Lo stato attuale,"),
        ("", "aggiornato alla fine."),
        ("Data", "Il giorno."),
    ]
    for r, (term, description) in enumerate(rows):
        c.drawString(72, 700 - r * 20, term)
        c.drawString(220, 700 - r * 20, description)
    c.save()
    document = pdfium.PdfDocument(tmp_path / "t.pdf")
    lines = lines_of(document[0].get_textpage())
    document.close()
    by_column = "Prima\n\nNome Stato Data\n\nIl nome del file. Lo stato attuale, aggiornato alla fine. Il giorno.\n\nDopo"
    text, done, doubts = rebuild(by_column, lines)
    assert (done, doubts) == (1, 0)
    assert "| Stato | Lo stato attuale, aggiornato alla fine. |" in text
    assert text.startswith("Prima") and text.endswith("Dopo")
    changed = by_column.replace("giorno", "mese")
    assert rebuild(changed, lines) == (changed, 0, 1)


def test_numbered_steps_are_not_terms(tmp_path):
    c = canvas.Canvas(str(tmp_path / "t.pdf"), pagesize=A4)
    for r in range(4):
        c.drawString(72, 700 - r * 16, f"{r + 1}.")
        c.drawString(95, 700 - r * 16, "Premere il pulsante e attendere la fine.")
    c.save()
    document = pdfium.PdfDocument(tmp_path / "t.pdf")
    assert rebuild("testo", lines_of(document[0].get_textpage())) == ("testo", 0, 0)
    document.close()


def test_only_boxed_images_leave_their_table():
    assert unbox_images("a\n\n|![x](i.png)|\n|---|\n\nb").split() == ["a", "![x](i.png)", "b"]
    real = "|![x](i.png)|\n|---|\n|Didascalia|"
    assert unbox_images(real) == real


def scanner(path, *pages, transparent=False):
    """A picture of each page under invisible text, as scanner apps make. Some make it transparent instead."""
    c = canvas.Canvas(str(path), pagesize=A4)
    picture = Image.new("RGB", (400, 560), "white")
    ImageDraw.Draw(picture).rectangle((40, 40, 360, 60), fill="black")
    for lines in pages:
        c.drawImage(ImageReader(picture), 0, 0, *A4)
        text = c.beginText()
        if transparent:
            c.setFillAlpha(0)
        else:
            text.setTextRenderMode(3)
        for y, size, cells in lines:
            text.setFont("Helvetica", size)
            for x, value in cells:
                text.setTextOrigin(x, y)
                text.textOut(value)
        c.drawText(text)
        c.showPage()
    c.save()


def test_scanner_text_keeps_the_rows_of_a_receipt(tmp_path):
    rows = [("Voce prima", "110,00"), ("Voce seconda", "25,50"), ("Voce terza", "4,00"), ("TOTALE", "139,50")]
    # Sizes change from line to line, as recognized text does: they are not headings.
    lines = [(700 - i * 60, 10 + i * 4 % 9, [(60, a), (420, b)]) for i, (a, b) in enumerate(rows)]
    scanner(tmp_path / "r.pdf", lines, transparent=True)
    done = convert(tmp_path)
    text = done.text("r.pdf")
    for label, amount in rows:
        assert f"\n{label}   {amount}\n" in f"\n{text}"
    assert "\n#" not in text
    assert done.codes("r.pdf") == {"scanner_text"}


def test_scanner_form_loses_only_its_running_header_and_footer(tmp_path):
    pages = []
    for number in range(1, 4):
        rows = [
            # Words of the header and footer, but in the body.
            ("Deposito Esempio chiuso", "1,00"),
            (f"Voce {number}", f"{number}0,00"),
            ("Ricevuta", f"{number},50"),
            ("Pagina allegata", "no"),
        ]
        page = [(810, 9, [(60, "Deposito Esempio"), (420, "Ricevuta merci")])]
        if number == 2:
            page.append((790, 9, [(60, "Copia per il cliente")]))
        page += [(700 - i * 30, 11, [(60, a), (420, b)]) for i, (a, b) in enumerate(rows)]
        page.append((30, 9, [(60, f"Pagina {number} di 3")]))
        pages.append(page)
    scanner(tmp_path / "f.pdf", *pages)
    done = convert(tmp_path)
    kept = ["\n".join("   ".join(value for _, value in cells) for _, _, cells in page[1:-1]) for page in pages]
    assert done.text("f.pdf") == "\n\n".join(kept) + "\n"
    assert done.codes("f.pdf") == {"scanner_text"}


def test_scanner_form_keeps_a_last_line_with_the_words_of_the_header(tmp_path):
    pages = []
    for number in range(1, 4):
        page = [(810, 10, [(60, "Deposito Esempio"), (420, "Ricevuta merci")])]
        page.append((700, 10, [(60, f"Voce {number}"), (420, f"{number}0,00")]))
        pages.append([*page, (640 - number * 40, 10, [(60, "Ricevuta")])])
    scanner(tmp_path / "f.pdf", *pages)
    assert convert(tmp_path).text("f.pdf") == "\n\n".join(f"Voce {n}   {n}0,00\nRicevuta" for n in (1, 2, 3)) + "\n"


def test_scanner_form_keeps_the_hyphen_at_the_end_of_a_line(page):
    lines = [Line(700, 10, [Cell(60, 90, "Docu\ufffe")]), Line(680, 10, [Cell(60, 90, "mento"), Cell(300, 340, "4,00")])]
    assert as_form(lines) == "Docu-\nmento   4,00"


def test_scanner_text_of_a_book_is_not_split_in_rows(tmp_path):
    prose = "Una riga lunga di un libro, che occupa quasi tutta la larghezza della pagina"
    scanner(tmp_path / "p.pdf", [(700 - i * 16, 10 + i % 3, [(60, f"{prose} {i}.")]) for i in range(12)])
    done = convert(tmp_path)
    assert f"{prose} 7." in done.text("p.pdf") and "\n#" not in done.text("p.pdf")
    assert done.codes("p.pdf") == {"scanner_text"}


def test_merged_rows_with_amounts_are_split_and_words_stay_in_their_column():
    lines = [
        Line(700 - i * 15, 10, [Cell(x, x + 30, text) for x, text in cells])
        for i, cells in enumerate(
            [
                [(50, "A1"), (100, "Prima voce"), (300, "11,10"), (500, "1.111,00")],
                [(50, "B2"), (100, "Seconda"), (300, "22,20"), (500, "44,40")],
                [(50, "C3"), (100, "Terza"), (400, "5,50")],
                [(50, "D4"), (100, "Quarta"), (400, "6,60")],
            ]
        )
    ]
    merged = "|A1 B2 C3 D4|Prima voce Seconda Terza Quarta"
    merged += "|11,10<br><br>22,20|5,50 6,60 77,70|1.111,00 44,40|"
    rows = [
        "|A1|Prima voce|11,10||1.111,00|",
        "|B2|Seconda|22,20||44,40|",
        "|C3|Terza||5,50||",
        "|D4|Quarta||6,60||",
        "||||77,70||",
    ]
    head = "|Voce|Descrizione|Valore|Trattenute|Competenze|\n|---|---|---|---|---|\n"
    assert rebuild(head + merged, lines) == (head + "\n".join(rows), 1, 0)
    # Without a header the separator goes under the first row.
    assert rebuild(f"{merged}\n|---|---|---|---|---|", lines)[0].split("\n")[:3] == [rows[0], "|---|---|---|---|---|", rows[1]]


def test_wrapped_cells_are_not_split():
    lines = [
        Line(700, 10, [Cell(50, 90, "Stato del"), Cell(200, 300, "Lo stato attuale")]),
        Line(688, 10, [Cell(50, 90, "documento"), Cell(200, 300, "del documento, che")]),
        Line(676, 10, [Cell(50, 90, "corrente"), Cell(200, 300, "cambia nel tempo")]),
    ]
    row = "|Stato del documento corrente|Lo stato attuale del documento, che cambia nel tempo|"
    assert row in rebuild(f"|Campo|Descrizione|\n|---|---|\n{row}", lines)[0]


COLUMNS = (30, 190, 270, 340, 410, 490)
HEADS = [
    "Scaffale /\ngenere di merce",
    "Data",
    "Pezzi\ncontati\nper turno",
    "Valore\nimballi",
    "Nastro e\ncartone\n(scatole)",
    "SOMMA",
]
FORM = [
    ["Contato da:", "ROSSI ADA", "", "Turno:", "SERA", ""],
    ["CORSIA PROVA", "03/03/2031", "120,00", "7,10", "", "65,10"],
    ["CORSIA ESEMPIO", "11/03/2031", "", "3,20", "41,30", "44,50"],
    ["CORSIA PROVA", "18/03/2031", "80,00", "", "", "38,60"],
    ["", "", "", "", "", "-"],
    ["Somma", "", "200,00", "10,30", "41,30", "148,20"],
    ["Scorta iniziale", "", "", "", "", "-"],
    ["Resto in magazzino", "", "", "", "", "148,20"],
]


def draw_form(c, top):
    """The headers are centered in height, as Excel does, so their lines do not match."""
    for x, head in zip(COLUMNS, HEADS, strict=True):
        parts = head.split("\n")
        for i, part in enumerate(parts):
            c.drawString(x, top - 30 + (len(parts) - 1) * 5 - i * 10, part)
    for y, row in zip((0, *range(55, 160, 15)), FORM, strict=True):
        for x, text in zip(COLUMNS, row, strict=True):
            c.drawString(x, top - y, text)


def printed_form(path):
    """Three pages of a spreadsheet printed without borders, with a picture and a running header and footer."""
    c = canvas.Canvas(str(path), pagesize=A4)
    for number in range(1, 4):
        c.setFont("Helvetica", 9)
        c.drawString(30, 810, "Azienda Inventata")
        c.drawString(30, 30, f"Modulo {number} di 3")
        c.drawImage(ImageReader(Image.new("RGB", (60, 40), "green")), 480, 740, 60, 40)
        draw_form(c, 700)
        c.drawString(30, 500, f"Firma numero {number}")
        c.showPage()
    c.save()


def test_printed_spreadsheet_form_keeps_each_amount_with_its_label(tmp_path):
    printed_form(tmp_path / "f.pdf")
    done = convert(tmp_path)
    text = done.text("f.pdf")
    for row in FORM:
        assert f"\n{text}".count("\n" + "   ".join(filter(None, row)) + "\n") == 3
    assert "![" not in text and "Firma numero 2" in text
    assert "|" not in text
    assert "Azienda Inventata" not in text and "Modulo 2" not in text
    # An empty cell no longer shows, so the column of an amount is not certain.
    assert done.codes("f.pdf") == {"table_uncertain"}


PAGE_TEXT = "\n".join(" ".join(row) for row in ROWS)


def test_form_is_not_used_when_a_character_has_no_position(page):
    assert "Costi fissi   5   7" in loose_form("testo", page, PAGE_TEXT)
    assert loose_form("testo", page, f"{PAGE_TEXT} 9") == ""


def test_table_found_by_the_engine_does_not_become_rows_of_text(page):
    found = "|Voce|Q1|Q2|\n|---|---|---|\n|Ricavi netti<br><br>Costi fissi|10<br><br>5|20<br><br>7|\n|Margine|5|13|"
    assert loose_form(found, page, PAGE_TEXT) == ""


def test_uncertain_table_in_a_page_of_prose_does_not_become_rows_of_text(tmp_path):
    c = canvas.Canvas(str(tmp_path / "p.pdf"), pagesize=A4)
    prose = "Una riga di prosa che occupa quasi tutta la larghezza della pagina di prova"
    for r in range(12):
        c.drawString(50, 780 - r * 14, f"{prose} {r}.")
    c.setFont("Helvetica", 9)
    draw_form(c, 560)
    c.save()
    done = convert(tmp_path)
    assert "table_uncertain" in done.codes("p.pdf")
    assert "CORSIA ESEMPIO   11/03/2031" not in done.text("p.pdf")


def test_zero_size_page_and_negative_bounds(tmp_path, monkeypatch):
    from mdall.converters import pdf
    from mdall.core.models import Options, Result

    class FakeImage:
        def __init__(self, bounds):
            self._bounds = bounds

        def get_bounds(self):
            return self._bounds

    class FakeTextPage:
        def count_chars(self):
            return 0

        def get_text_range(self):
            return ""

        def get_text_bounded(self):
            return ""

        def close(self):
            pass

    class FakePage:
        def __init__(self, size, images=()):
            self._size = size
            self._images = images

        def get_size(self):
            return self._size

        def get_height(self):
            return self._size[1]

        def get_objects(self, filter=None, max_depth=3):
            return self._images

        def get_textpage(self):
            return FakeTextPage()

        def render(self, scale):
            raise AssertionError("should not render a zero-size page")

        def close(self):
            pass

    class FakeDoc:
        def __init__(self, pages):
            self._pages = pages

        def get_metadata_dict(self):
            return {}

        def get_toc(self):
            return []

        def __iter__(self):
            return iter(self._pages)

    assert pdf._image_share(FakePage((0, 0), [FakeImage((0, 0, 10, 10))])) == 0.0
    assert pdf._image_share(FakePage((100, 100), [FakeImage((-100, -100, -10, -10))])) == 0.0

    monkeypatch.setattr(pdf, "_layout", lambda folder, timeout: {})
    result = Result("", "opendataloader-pdf")
    pdf._fill(result, FakeDoc([FakePage((0, 0))]), tmp_path, Options())
    assert "no_text_found" in {w.code for w in result.warnings}


def test_glued_scanner_text_detection():
    from mdall.converters.pdf import _glued

    normal = "La consegna della merce ordinata dal cliente avviene entro cinque giorni lavorativi " * 6
    assert not _glued(normal)
    assert not _glued("parolamoltolungaincollata " * 8)  # too few words
    glued = (
        "Consegna dellamerceordinata dal cliente avviene entrocinquegiorni lavorativi "
        "presso ilmagazzinocentrale della azienda con modulofirmatodalresponsabile "
        "per ogni singolo ordine dellasettimanascorrente in modo chiaro e completo. "
    ) * 3
    assert _glued(glued)


def _make_scanner_pdf(path, visible_lines: list[str], hidden_lines: list[str]) -> None:
    from PIL import ImageFont

    img = Image.new("L", (1650, 2200), 255)
    draw = ImageDraw.Draw(img)
    font = ImageFont.truetype("arial.ttf", 34)
    for i, line in enumerate(visible_lines):
        draw.text((100, 120 + i * 64), line, font=font, fill=0)

    c = canvas.Canvas(str(path), pagesize=A4)
    c.drawImage(ImageReader(img), 0, 0, A4[0], A4[1])
    text_obj = c.beginText(40, 780)
    text_obj.setTextRenderMode(3)  # invisible scanner OCR layer
    text_obj.setFont("Helvetica", 10)
    for line in hidden_lines:
        text_obj.textLine(line)
    c.drawText(text_obj)
    c.showPage()
    c.save()


def test_glued_scanner_layer_falls_back_to_ocr(tmp_path):
    from mdall.converters import pdf
    from mdall.core.models import Job, Options

    visible = [
        "La procedura descrive come preparare il documento",
        "prima della consegna finale al responsabile di sede.",
        "Ogni modulo deve riportare data, firma e riferimento",
        "chiaro al progetto corrente senza campi vuoti.",
        "Il controllo finale verifica la qualita del testo",
        "stampato e la corretta separazione tra le parole.",
        "In caso di errore occorre ripetere la scansione",
        "con illuminazione uniforme sul foglio completo.",
        "Conservare sempre una copia di sicurezza nella cartella",
        "indicata dal manuale operativo del gruppo di lavoro.",
    ]
    hidden_glued = [
        "Laproceduradescrive come preparare ildocumento",
        "primadellaconsegna finale alresponsabiledisede.",
        "Ognimodulodeve riportare data, firma eriferimento",
        "chiaro alprogettocorrente senza campi vuoti.",
        "Ilcontrollofinale verifica laqualitadeltesto",
        "stampato e lacorrettaseparazione tra le parole.",
        "Incaso dierrore occorre ripetere lascansione",
        "conilluminazioneuniforme sul foglio completo.",
        "Conservare sempre una copia di sicurezza nella cartella",
        "indicata dal manuale operativo del gruppo di lavoro.",
    ]
    pdf_path = tmp_path / "glued.pdf"
    _make_scanner_pdf(pdf_path, visible, hidden_glued)

    job = Job(pdf_path, "glued.pdf", "glued.pdf")
    res_auto = pdf.convert(job, Options(ocr="auto"), "pdf")
    codes_auto = {w.code for w in res_auto.warnings}
    assert "ocr_used" in codes_auto
    assert "scanner_text" not in codes_auto
    assert "consegna finale" in res_auto.markdown
    assert "corretta separazione" in res_auto.markdown
    assert "Laproc" not in res_auto.markdown

    res_off = pdf.convert(job, Options(ocr="off"), "pdf")
    codes_off = {w.code for w in res_off.warnings}
    assert "scanner_text" in codes_off
    assert "ocr_used" not in codes_off
    assert "Laproceduradescrive" in res_off.markdown


def test_spaced_scanner_layer_keeps_scanner_text(tmp_path):
    from mdall.converters import pdf
    from mdall.core.models import Job, Options

    lines = [
        "La procedura descrive come preparare il documento",
        "prima della consegna finale al responsabile di sede.",
        "Ogni modulo deve riportare data, firma e riferimento",
        "chiaro al progetto corrente senza campi vuoti.",
        "Il controllo finale verifica la qualita del testo",
        "stampato e la corretta separazione tra le parole.",
    ]
    pdf_path = tmp_path / "spaced.pdf"
    _make_scanner_pdf(pdf_path, lines, lines)
    res = pdf.convert(Job(pdf_path, "spaced.pdf", "spaced.pdf"), Options(ocr="auto"), "pdf")
    codes = {w.code for w in res.warnings}
    assert "scanner_text" in codes
    assert "ocr_used" not in codes


def test_noisy_scanner_text_detection_and_fallback(tmp_path):
    from mdall.converters import pdf
    from mdall.core.models import Job, Options

    clean = "Documento ufficiale del comune di esempio con importo pari a 120,00 euro pagati regolarmente " * 3
    assert not pdf._noisy_scanner_text(clean)
    noisy = (
        "Documento ufficĪale del comune di esempİo con o999 importo pari a 7,0Q euro pagati "
        "VerDi giallo blu scrisSe contaBile e 14,0Q codice K7777 nella via principale del centro "
        "secondo il modulo numero 12345 compilato alle ore 22:x del giorno ab/04/28 senza errori"
    )
    assert pdf._noisy_scanner_text(noisy)

    visible = [
        "Documento ufficiale del comune di esempio",
        "Importo totale dovuto pari a 120,50 euro",
        "Pagamento ricevuto il 15 maggio 2026",
        "Codice pratica numero 45678 senza errori",
        "Verifica completata dal responsabile di sede",
    ]
    hidden_noisy = [
        "Documento ufficĪale del comune di esempİo",
        "Importo totale dovuto pari a 7,0Q euro",
        "Pagamento ricevuto il ab/04/28 alle 22:x",
        "Codice o999 pratica numero K7777 senza errori",
        "Verifica VerDi scrisSe contaBile di sede",
    ]
    pdf_path = tmp_path / "noisy.pdf"
    _make_scanner_pdf(pdf_path, visible, hidden_noisy)

    job = Job(pdf_path, "noisy.pdf", "noisy.pdf")
    res_std = pdf.convert(job, Options(ocr="standard"), "pdf")
    assert "ocr_used" in {w.code for w in res_std.warnings}
    assert "120,50" in res_std.markdown

    # Deep mode always replaces hidden scanner text layer with RapidOCR.
    res_deep = pdf.convert(job, Options(ocr="deep"), "pdf")
    assert "ocr_used" in {w.code for w in res_deep.warnings}
    assert "scanner_text" not in {w.code for w in res_deep.warnings}
    assert "120,50" in res_deep.markdown
    assert "ufficiale" in res_deep.markdown


def test_deep_mode_forces_ocr_even_on_clean_scanner_layer(tmp_path):
    from mdall.converters import pdf
    from mdall.core.models import Job, Options

    visible = [
        "Testo stampato chiaramente sulla pagina di prova",
        "Con valore corretto pari a 99,00 euro netti",
        "Data emissione documento 10 marzo 2026",
        "Riferimento interno pratica numero 77889",
    ]
    hidden_wrong_value = [
        "Testo stampato chiaramente sulla pagina di prova",
        "Con valore corretto pari a 11,00 euro netti",
        "Data emissione documento 10 marzo 2026",
        "Riferimento interno pratica numero 77889",
    ]
    pdf_path = tmp_path / "clean_layer_wrong_val.pdf"
    _make_scanner_pdf(pdf_path, visible, hidden_wrong_value)
    res_deep = pdf.convert(Job(pdf_path, pdf_path.name, pdf_path.name), Options(ocr="deep"), "pdf")
    assert "ocr_used" in {w.code for w in res_deep.warnings}
    assert "99,00" in res_deep.markdown


def test_drop_empty_spacer_columns():
    from mdall.converters.pdf_tables import _drop_empty_columns

    sparse = "|Voce| | |Importo| | |\n|---|---|---|---|---|---|\n|Stipendio| | |1.500,00| | |\n|Premio| | |250,00| | |\n"
    assert _drop_empty_columns(sparse) == ("|Voce|Importo|\n|---|---|\n|Stipendio|1.500,00|\n|Premio|250,00|\n")
    full = "|A|B|\n|---|---|\n|1| |\n| |2|\n"
    assert _drop_empty_columns(full) == full


def test_centered_single_cell_header_keeps_grid_together():
    from mdall.converters.pdf_tables import Cell, Line, grids

    lines = [
        Line(530.0, 10.0, [Cell(40, 80, "DATA"), Cell(120, 170, "ORA"), Cell(340, 410, "IMPORTO")]),
        Line(524.5, 10.0, [Cell(230, 290, "CODICE")]),
        Line(519.0, 10.0, [Cell(40, 85, "USCITA"), Cell(120, 175, "USCITA"), Cell(340, 405, "TOTALE")]),
        Line(
            503.0, 10.0, [Cell(40, 100, "2026-01-02"), Cell(120, 160, "09:15"), Cell(230, 290, "AB123"), Cell(340, 390, "12,50")]
        ),
        Line(
            487.0, 10.0, [Cell(40, 100, "2026-01-03"), Cell(120, 160, "18:40"), Cell(230, 290, "AB123"), Cell(340, 390, "14,00")]
        ),
    ]
    found = grids(lines)
    assert len(found) == 1
    assert found[0] == [
        ["DATA USCITA", "ORA USCITA", "CODICE", "IMPORTO TOTALE"],
        ["2026-01-02", "09:15", "AB123", "12,50"],
        ["2026-01-03", "18:40", "AB123", "14,00"],
    ]


def test_multiline_header_merge_does_not_merge_numeric_rows():
    from mdall.converters.pdf_tables import Cell, Line, grids

    # Tight 2-line header merges with numeric row below.
    with_header = [
        Line(530.0, 10.0, [Cell(40, 100, "IMP."), Cell(160, 220, "QUOTA")]),
        Line(518.0, 10.0, [Cell(40, 100, "LORDO"), Cell(160, 220, "NETTA")]),
        Line(500.0, 10.0, [Cell(40, 100, "100,00"), Cell(160, 220, "80,00")]),
        Line(484.0, 10.0, [Cell(40, 100, "200,00"), Cell(160, 220, "160,00")]),
    ]
    merged = grids(with_header)
    assert len(merged) == 1
    assert merged[0] == [
        ["IMP. LORDO", "QUOTA NETTA"],
        ["100,00", "80,00"],
        ["200,00", "160,00"],
    ]

    # Rows containing digits must never be merged together.
    numeric_rows = [
        Line(530.0, 10.0, [Cell(40, 100, "2025"), Cell(160, 220, "10,00")]),
        Line(518.0, 10.0, [Cell(40, 100, "2026"), Cell(160, 220, "20,00")]),
        Line(506.0, 10.0, [Cell(40, 100, "2027"), Cell(160, 220, "30,00")]),
        Line(494.0, 10.0, [Cell(40, 100, "2028"), Cell(160, 220, "40,00")]),
    ]
    unmerged = grids(numeric_rows)
    assert len(unmerged) == 1
    assert len(unmerged[0]) == 4


def test_clean_tables_strips_breaks_and_drops_empty_rows_and_cols():
    from mdall.converters.pdf_tables import _clean_tables

    dirty = (
        "|<br><br>Voce<br><br>Dettaglio<br>| |Importo<br/>|\n"
        "|---|---|---|\n"
        "| | | |\n"
        "|Stipendio<br><br>base| |1.200,00<br><br>|\n"
        "|   |   |   |\n"
        "|Premio| |300,00|\n"
    )
    assert _clean_tables(dirty) == ("|Voce<br>Dettaglio|Importo|\n|---|---|\n|Stipendio<br>base|1.200,00|\n|Premio|300,00|\n")


def test_dot_leader_toc_heading_is_removed():
    import re

    sample = "Indice\n\n- 1 Sede\n\n### .................. 2 ............ 2 ......... 3\n\n### 1. Introduzione...\n\n# - 1 Sede\n"
    cleaned = re.sub(r"(?m)^#{1,6}[ \t]+(?:\.{3,}[ \t]*\d*[ \t]*)+$", "", sample)
    assert "### .................." not in cleaned
    assert "### 1. Introduzione..." in cleaned
    assert "# - 1 Sede" in cleaned


def test_standalone_br_lines_are_stripped_outside_tables():
    import re

    sample = "Testo prima\n\n<br><br>\n\n|A|B|\n|---|---|\n|x<br><br>y|z|\n\nDopo"
    cleaned = re.sub(r"(?m)^(?:<br\s*/?>\s*)+$", "", sample)
    assert "<br><br>\n\n|" not in cleaned
    assert "|x<br><br>y|z|" in cleaned


def test_table_uncertain_ignores_headers_boxes_edge_br_and_single_wraps():
    # Header row with <br><br> in multiple columns -> no doubt.
    header_breaks = "|Voce<br><br>Dettaglio|Importo<br><br>Euro|\n|---|---|\n|Stipendio|1.200,00|"
    assert rebuild(header_breaks, [])[2] == 0

    # Single-row 2-column bordered box (header only, no data rows) -> no doubt.
    single_row_box = "|Titolo<br><br>uno|Valore<br><br>due|\n|---|---|"
    assert rebuild(single_row_box, [])[2] == 0

    # 1-column multi-row box with <br><br> -> no doubt.
    one_col_box = "|Nota|\n|---|\n|uno<br><br>due|\n|tre<br><br>quattro|"
    assert rebuild(one_col_box, [])[2] == 0

    # Data row with only leading/trailing <br> in multiple columns -> no doubt.
    edge_br = "|A|B|\n|---|---|\n|<br>uno<br>|<br>1<br>|"
    assert rebuild(edge_br, [])[2] == 0

    # Data row with a single soft <br> wrap in multiple columns -> no doubt.
    single_wrap = "|A|B|\n|---|---|\n|uno<br>due|1<br>2|"
    assert rebuild(single_wrap, [])[2] == 0

    # Data row with 2 cells containing <br><br> -> doubt reported.
    double_br = "|A|B|\n|---|---|\n|uno<br><br>due|1<br><br>2|"
    assert rebuild(double_br, [])[2] >= 1

    # Data row with 2 cells containing 2 internal <br> -> doubt reported.
    two_internal = "|A|B|\n|---|---|\n|a<br>b<br>c|x<br>y<br>z|"
    assert rebuild(two_internal, [])[2] >= 1

    # Data row with case-variant <BR/> <br> in 2 cells -> doubt reported.
    case_variant = "|A|B|\n|---|---|\n|uno<BR/> <br>due|1<BR/> <br>2|"
    assert rebuild(case_variant, [])[2] >= 1


def test_collapse_spanned_empty_header_column_conservatively():
    from mdall.converters.pdf_tables import _drop_empty_columns

    # Sparse empty-header column disjoint with unique adjacent headed neighbor -> merged and dropped.
    spanned = (
        "|Voce| |Importo|Note|\n"
        "|---|---|---|---|\n"
        "|Stipendio| |1.500,00|ok|\n"
        "| |Extra|200,00|ok|\n"
        "|Premio| |300,00|ok|\n"
        "|Bonus| |100,00|ok|\n"
    )
    assert _drop_empty_columns(spanned) == (
        "|Voce|Importo|Note|\n|---|---|---|\n|Stipendio|1.500,00|ok|\n|Extra|200,00|ok|\n|Premio|300,00|ok|\n|Bonus|100,00|ok|\n"
    )

    # Ambiguous empty-header column disjoint with BOTH headed neighbors -> untouched.
    ambiguous = "|A| |B|\n|---|---|---|\n|1| |2|\n| |x| |\n|3| |4|\n"
    assert _drop_empty_columns(ambiguous) == ambiguous

    # Two headed disjoint columns -> never collapsed.
    headed = "|Dare|Avere|Note|\n|---|---|---|\n|100| |ok|\n| |50|ok|\n|200| |ok|\n"
    assert _drop_empty_columns(headed) == headed

    # Non-sparse empty-header column (2 of 4 rows populated > max(1, 4//3)=1) -> untouched.
    non_sparse = "|Voce| |Importo|\n|---|---|---|\n|Stipendio| |100|\n| |Extra1|200|\n| |Extra2|300|\n|Premio| |400|\n"
    assert _drop_empty_columns(non_sparse) == non_sparse
