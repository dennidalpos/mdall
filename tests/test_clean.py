"""Synthetic regression tests for conservative extracted-text and OCR cleanup."""

from __future__ import annotations

import openpyxl
from conftest import convert
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas

from mdall.converters.pdf_clean import Headings, dedup_slide_headings
from mdall.converters.pdf_tables import _drop_empty_columns
from mdall.core.clean import clean_markdown, clean_ocr_output
from mdall.core.textio import squeeze


def test_clean_markdown_chars_and_trailing_spaces():
    raw = "Titolo\u200b con\xa0spazio  \n  \nSeconda\u00ad riga\u202fqui\t  \n\ufeffTerza\x07 riga  \n"
    assert clean_markdown(raw) == "Titolo con spazio\n\nSeconda riga qui\nTerza riga"


def test_clean_markdown_preserves_fenced_code_blocks():
    raw = "Prima riga  \n\n```python\nval = 'keep  trailing'  \nrule = '________'\ndots = '........'\n```\n\nDopo ........ 12  \n"
    cleaned = clean_markdown(raw)
    assert "val = 'keep  trailing'  \n" in cleaned
    assert "rule = '________'\n" in cleaned
    assert "dots = '........'\n" in cleaned
    assert cleaned.startswith("Prima riga\n\n```python")
    assert cleaned.endswith("\nDopo 12")


def test_clean_markdown_dot_leaders_and_ellipsis():
    raw = (
        "Indice\n"
        "1. Introduzione .................................................. 1\n"
        ".................................................. 3\n"
        "2. Dettagli . . . . . . . . . . 14\n"
        "Attendere... prima di chiudere.\n"
    )
    assert clean_markdown(raw) == ("Indice\n1. Introduzione 1\n2. Dettagli 14\nAttendere... prima di chiudere.")


def test_clean_markdown_decorative_underscores_preserve_identifiers():
    raw = (
        "Firma: ________________________  Data: ____________\n"
        "__________________________\n"
        "Usa snake_case e __init__ e my__var senza modifiche.\n"
    )
    assert clean_markdown(raw) == ("Firma: Data:\nUsa snake_case e __init__ e my__var senza modifiche.")


def test_clean_markdown_dash_placeholders_preserve_hr_and_single_dash():
    raw = "Voce 1\n-   -\n-   -\n- - -\n---\n- elemento elenco\n-\nFine blocco\n-\n-\n-\n-\nDopo blocco\n"
    assert clean_markdown(raw) == ("Voce 1\n---\n- elemento elenco\n-\nFine blocco\nDopo blocco")


def test_clean_markdown_heading_bullet_and_numbered_step(tmp_path):
    assert clean_markdown("# - 1 Sezione\n## - 2 Altra\n- Voce normale") == ("# 1 Sezione\n## 2 Altra\n- Voce normale")
    pdf_path = tmp_path / "steps.pdf"
    c = canvas.Canvas(str(pdf_path), pagesize=A4)
    c.drawString(72, 750, "Testo")
    c.save()
    import pypdfium2 as pdfium

    doc = pdfium.PdfDocument(pdf_path)
    try:
        headings = Headings(doc)
    finally:
        doc.close()
    assert headings.fix(1, "###### 1. Verificare il documento prima dell'invio.") == (
        "1. Verificare il documento prima dell'invio."
    )


def test_clean_markdown_unwraps_1x1_box_tables_only():
    raw = (
        "|Avviso importante<br>Seconda riga<br>|\n"
        "|---|\n\n"
        "|Intestazione|\n"
        "|---|\n"
        "|Valore unico|\n\n"
        "|Campo|Valore|\n"
        "|---|---|\n"
        "|Codice  alfa|123|\n"
    )
    assert clean_markdown(raw) == (
        "Avviso importante\nSeconda riga\n\n|Intestazione|\n|---|\n|Valore unico|\n\n|Campo|Valore|\n|---|---|\n|Codice alfa|123|"
    )


def test_clean_markdown_pdf_drops_empty_data_columns_while_xlsx_keeps_schema():
    table = (
        "|Giorno|VuotaA|Ore|VuotaB|Note|\n"
        "|---|---|---|---|---|\n"
        "|Lun| |8,00| |Ufficio|\n"
        "|Mar| |8,00| |Sede|\n"
        "|Mer| |6,00| |Trasferta|\n"
    )
    assert clean_markdown(table, compact_pdf_tables=True) == (
        "|Giorno|Ore|Note|\n|---|---|---|\n|Lun|8,00|Ufficio|\n|Mar|8,00|Sede|\n|Mer|6,00|Trasferta|"
    )
    assert clean_markdown(table, compact_pdf_tables=False) == (
        "|Giorno| |Ore| |Note|\n".replace("| |Ore| |", "|VuotaA|Ore|VuotaB|")
        + "|---|---|---|---|---|\n"
        + "|Lun| |8,00| |Ufficio|\n"
        + "|Mar| |8,00| |Sede|\n"
        + "|Mer| |6,00| |Trasferta|"
    )
    assert _drop_empty_columns(table) == (
        "|Giorno|Ore|Note|\n|---|---|---|\n|Lun|8,00|Ufficio|\n|Mar|8,00|Sede|\n|Mer|6,00|Trasferta|\n"
    )


def test_clean_markdown_compacts_degenerate_sparse_pdf_grid():
    cols = 14
    sep = "|" + "|".join(["---"] * cols) + "|"

    def row(items: dict[int, str]) -> str:
        cells = [items.get(i, " ") for i in range(cols)]
        return "|" + "|".join(cells) + "|"

    sparse_grid = "\n".join(
        [
            row({0: "AZIENDA<br>VIA ESEMPIO 1", 6: "CONTRATTO<br>A1", 13: "LIVELLO<br>4"}),
            sep,
            row({1: "SEDE", 5: "DATA<br>01/01/2026", 11: "CODICE<br>0042"}),
            row({2: "CF", 7: "BADGE", 12: "MATRICOLA"}),
            row({0: "VOCE", 3: "DESCRIZIONE", 8: "ORE", 10: "IMPORTO"}),
            row({0: "100", 3: "RETRIBUZIONE BASE", 8: "26,00", 10: "1.500,00"}),
            row({0: "200", 4: "PREMIO", 9: "45,00", 10: "120,00"}),
        ]
    )
    pdf_out = clean_markdown(sparse_grid, compact_pdf_tables=True)
    assert "| |" not in pdf_out
    assert "<br>" not in pdf_out
    assert pdf_out.splitlines() == [
        "AZIENDA VIA ESEMPIO 1 | CONTRATTO A1 | LIVELLO 4",
        "SEDE | DATA 01/01/2026 | CODICE 0042",
        "CF | BADGE | MATRICOLA",
        "VOCE | DESCRIZIONE | ORE | IMPORTO",
        "100 | RETRIBUZIONE BASE | 26,00 | 1.500,00",
        "200 | PREMIO | 45,00 | 120,00",
    ]
    # Non-PDF mode leaves wide tables intact.
    xlsx_out = clean_markdown(sparse_grid, compact_pdf_tables=False)
    assert xlsx_out.startswith("|AZIENDA<br>VIA ESEMPIO 1|")


def test_xlsx_skips_empty_sheets_and_keeps_headed_empty_columns(tmp_path):
    src = tmp_path / "in"
    src.mkdir()
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Rubrica"
    ws.append(["Nome", "Interno", "GruppoVuoto", "Note"])
    ws.append(["Ufficio  Uno", "101", None, "Attivo\xa0sempre"])
    ws.append(["Ufficio Due", "102", None, "Mattina"])
    ws.append(["Ufficio Tre", "103", None, "Pomeriggio"])
    wb.create_sheet("FoglioVuoto")
    wb.save(src / "rubrica.xlsx")

    text = convert(src).text("rubrica.xlsx")
    assert "## Rubrica" in text
    assert "## FoglioVuoto" not in text
    assert "GruppoVuoto" in text
    assert "Ufficio Uno" in text
    assert "Attivo sempre" in text
    assert "\xa0" not in text


def test_clean_ocr_output_dehyphenates_and_filters_symbol_noise():
    raw = (
        "Il testo racconta le vi-\n"
        "cende e l'e-\n"
        "spansione nel periodo.\n"
        "Valore ABC-\nDEF resta intatto.\n"
        "××\n"
        "*\n"
        "* *\n"
        "Voce × × × × 6,00 €\n"
        "Quota 2× 1,00 €\n"
        "Titolo 7.52 —0.10 e –4.57 (2020–2024)\n"
        "—A—\n"
        "Parola [?] leggibile\n"
        "[?]\n"
    )
    assert clean_ocr_output(raw) == (
        "Il testo racconta le vicende e l'espansione nel periodo.\n"
        "Valore ABC-\nDEF resta intatto.\n"
        "Voce 6,00 €\n"
        "Quota 2× 1,00 €\n"
        "Titolo 7.52 -0.10 e -4.57 (2020–2024)\n"
        "—A—\n"
        "Parola [?] leggibile\n"
        "[?]"
    )


def test_pdf_headings_demote_long_prose_only(tmp_path):
    import pypdfium2 as pdfium

    long_160 = (
        "Questo paragrafo descrive in modo molto dettagliato la struttura organizzativa "
        "e le procedure operative richieste per completare la revisione annuale dei documenti aziendali"
    )
    assert len(long_160) >= 160
    medium_punct = (
        "Questo paragrafo spiega chiaramente il flusso operativo da seguire durante la fase di verifica. "
        "Ogni passaggio resta tracciabile."
    )
    assert 110 <= len(medium_punct) < 160
    medium_no_punct = (
        "Sezione riepilogativa dedicata alla raccolta dei requisiti funzionali e tecnici "
        "per la nuova architettura documentale interna"
    )
    assert 110 <= len(medium_no_punct) < 160
    bookmarked_long = (
        "Titolo lungo esplicitamente registrato nei segnalibri del documento PDF per "
        "verificare che la demozione automatica non alteri mai un titolo confermato dalla struttura"
    )
    assert len(bookmarked_long) >= 160

    pdf_path = tmp_path / "bookmarks.pdf"
    c = canvas.Canvas(str(pdf_path), pagesize=A4)
    c.bookmarkPage("bm_long")
    c.addOutlineEntry("Radice", "bm_long", level=0)
    c.addOutlineEntry("Sezione", "bm_long", level=1)
    c.addOutlineEntry(bookmarked_long, "bm_long", level=2)
    c.drawString(72, 750, "Testo di prova")
    c.save()

    doc = pdfium.PdfDocument(pdf_path)
    try:
        headings = Headings(doc)
    finally:
        doc.close()

    sample = "\n".join(
        [
            f"### {long_160}",
            f"#### {medium_punct}",
            "### Titolo breve",
            f"## {long_160}",
            f"### {medium_no_punct}",
            f"### {bookmarked_long}",
            "```python",
            f"### {long_160}",
            "# commento nel codice",
            "```",
        ]
    )
    assert headings.fix(1, sample) == "\n".join(
        [
            long_160,
            medium_punct,
            "### Titolo breve",
            f"## {long_160}",
            f"### {medium_no_punct}",
            f"### {bookmarked_long}",
            "```python",
            f"### {long_160}",
            "# commento nel codice",
            "```",
        ]
    )


def test_dedup_slide_headings_landscape_vs_portrait():
    pages = [
        ("# Titolo Slide\n\nContenuto pagina 1", True, set()),
        ("# Titolo Slide\n\nContenuto pagina 2", True, set()),
        ("# Titolo Slide\n\nContenuto pagina 3", True, set()),
        ("# Nuovo Titolo\n\nContenuto pagina 4", True, set()),
        ("# Nuovo Titolo\n\nContenuto pagina 5", True, {squeeze("Nuovo Titolo")}),
        ("# Capitolo\n\nProsa pagina 6", False, set()),
        ("# Capitolo\n\nProsa pagina 7", False, set()),
        ("# Duplicato\n\n# Duplicato\n\nTesto", False, set()),
        ("# CrossDup", False, set()),
        ("# CrossDup\n\nCorpo dopo cross", False, set()),
        ("```md\n# Titolo\n```\n\nVoce   10,00", True, set()),
    ]
    out = dedup_slide_headings(pages)
    assert out == [
        "# Titolo Slide\n\nContenuto pagina 1",
        "Contenuto pagina 2",
        "Contenuto pagina 3",
        "# Nuovo Titolo\n\nContenuto pagina 4",
        "# Nuovo Titolo\n\nContenuto pagina 5",
        "# Capitolo\n\nProsa pagina 6",
        "# Capitolo\n\nProsa pagina 7",
        "# Duplicato\n\nTesto",
        "# CrossDup",
        "Corpo dopo cross",
        "```md\n# Titolo\n```\n\nVoce   10,00",
    ]


def test_slide_exported_pdf_end_to_end_dedups_and_keeps_form_spaces(tmp_path):
    src = tmp_path / "in"
    src.mkdir()
    pdf_path = src / "slides.pdf"
    c = canvas.Canvas(str(pdf_path), pagesize=(842, 595))

    c.setFont("Helvetica-Bold", 24)
    c.drawString(60, 520, "Panoramica Progetto")
    c.setFont("Helvetica", 12)
    c.drawString(60, 460, "Primo punto della presentazione sul piano annuale.")
    c.drawString(60, 435, "Obiettivo principale: ridurre i tempi di revisione.")
    c.showPage()

    c.setFont("Helvetica-Bold", 24)
    c.drawString(60, 520, "Panoramica Progetto")
    c.setFont("Helvetica", 12)
    c.drawString(60, 460, "Secondo punto con metriche operative aggiornate.")
    c.drawString(60, 435, "Risultato atteso: flusso completamente tracciabile.")
    c.showPage()

    c.setFont("Helvetica-Bold", 24)
    c.drawString(60, 520, "Conclusioni")
    c.setFont("Helvetica", 12)
    c.drawString(60, 460, "Sintesi finale e prossimi passi approvati dal team.")
    c.showPage()
    c.save()

    text = convert(src).text("slides.pdf")
    assert text.count("Panoramica Progetto") == 1
    assert text.count("Conclusioni") == 1
    assert clean_ocr_output("Voce   10,00") == "Voce   10,00"
