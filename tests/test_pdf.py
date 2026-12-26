"""PDF details that need their own page layout."""

import pypdfium2 as pdfium
import pytest
from conftest import convert
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.pdfgen import canvas
from reportlab.platypus import Paragraph, SimpleDocTemplate, Table, TableStyle

from mdall.converters.pdf_tables import rebuild

ROWS = [["Voce", "Q1", "Q2"], ["Ricavi netti", "10", "20"], ["Costi fissi", "5", "7"], ["Margine", "5", "13"]]


def test_rows_merged_between_rules_are_split(tmp_path):
    source = tmp_path / "in"
    source.mkdir()
    rules = TableStyle(
        [("LINEABOVE", (0, r), (-1, r), 1, "black") for r in (0, 1)] + [("LINEBELOW", (0, -1), (-1, -1), 1, "black")]
    )
    text = Paragraph("Testo normale prima e dopo. " * 9, getSampleStyleSheet()["BodyText"])
    SimpleDocTemplate(str(source / "a.pdf"), pagesize=A4).build([text, Table(ROWS, colWidths=110, style=rules), text])
    done = convert(source, tmp_path / "out")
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
    yield document[0].get_textpage()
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
    assert rebuild("testo", document[0].get_textpage()) == ("testo", 0, 0)
    document.close()
