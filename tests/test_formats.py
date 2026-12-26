"""Every format in one real run, through the worker processes."""

import pytest
import samples

from mdall.core.writer import read_header

PDF = "sotto cartella è/relazione 日本.pdf"

STATUS = {
    "relazione.docx": "ok",
    "dati.xlsx": "partial",
    "slide.pptx": "ok",
    "testo.odt": "ok",
    "libro.epub": "ok",
    "posta.eml": "partial",
    PDF: "ok",
    "protetto.pdf": "failed",
    "scansione.pdf": "ok",
    "foto.png": "ok",
    "ruotata.jpg": "ok",
    "senza testo.png": "partial",
    "riunione.m4a": "ok",
    "riunione.it.srt": "ok",
    "muta.mp4": "partial",
    "pagina.html": "ok",
    "elenco.csv": "ok",
    "note.txt": "ok",
    "codice.py": "ok",
    **dict.fromkeys(samples.PLAIN, "ok"),
    "vuoto.docx": "failed",
    "rotto.docx": "failed",
    "rotto.pdf": "failed",
    "programma.exe": "unsupported",
    "archivio.zip": "partial",
    "archivio.zip!/doc/leggimi.md": "ok",
    "archivio.zip!/interno.zip": "ok",
    "archivio.zip!/interno.zip!/dentro.txt": "ok",
    "raccolta.tar.gz": "ok",
    "raccolta.tar.gz!/a/dato.json": "ok",
}


def test_every_file_has_an_outcome(mixed):
    got = {name: f"{o.status.value} {o.error or ''} {o.warnings}" for name, o in mixed.outcomes.items()}
    assert {k: v.split()[0] for k, v in got.items()} == STATUS, got


def test_docx(mixed):
    text = mixed.text("relazione.docx")
    assert "# Relazione" in text
    assert "Perché è così: a_b <tag> & altro" in text
    assert "- primo punto" in text
    assert "| Ricavi" in text
    assert "Da verificare" in text
    assert "Intestazione aziendale" in text
    assert "](relazione.assets/image-1.png)" in text
    assert (mixed.source / "relazione.assets" / "image-1.png").stat().st_size > 0


def test_xlsx_names_sheets_and_flags_formulas(mixed):
    text = mixed.text("dati.xlsx")
    assert "<!-- sheet: 1 -->\n\n## Vendite" in text
    assert "<!-- sheet: 2 -->\n\n## Costi" in text
    assert text.index("Gennaio") < text.index("Affitto")
    assert mixed.codes("dati.xlsx") == {"formula_without_value"}


def test_pptx_has_slides_and_notes(mixed):
    text = mixed.text("slide.pptx")
    assert text.index("<!-- slide: 1 -->") < text.index("Nota 1") < text.index("<!-- slide: 2 -->") < text.index("Nota 2")
    assert "Corpo 2" in text


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("testo.odt", "Testo ODT è qui"),
        ("libro.epub", "# Capitolo primo"),
        ("note.txt", "Solo testo: è così"),
        ("codice.py", '````python\nprint("```")\n````'),
        ("elenco.csv", "Forlì"),
        ("guida.adoc", "Testo **forte**"),
        ("tesi.tex", "Formula $x^2$ qui."),
        ("agenda.ics", "Riunione budget"),
        ("voce.wiki", "**forte** testo"),
        ("salvata.mhtml", "# Pagina salvata"),
        ("misure.tsv", "| x | 1 |"),
        ("riunione.it.srt", "[00:00:01] Buongiorno a tutti"),
    ],
)
def test_simple_formats(mixed, name, expected):
    assert expected in mixed.text(name)


def test_email_lists_attachments(mixed):
    text = mixed.text("posta.eml")
    assert "In allegato l'offerta." in text
    assert "offerta.pdf" in text
    assert mixed.codes("posta.eml") == {"attachments_not_converted"}


def test_html_keeps_text_before_the_title(mixed):
    text = mixed.text("pagina.html")
    assert "Prima del titolo" in text
    assert "[link](http://x.example/)" in text


def test_pdf(mixed):
    text = mixed.text(PDF)
    first, second = text.split("<!-- page: 2 -->")
    assert "# Bilancio" in first
    assert "Perché la società è cresciuta." in first
    assert "|Ricavi netti|10|20|30|" in first
    assert "| Costi fissi | 5 | 7 | 12 |" in second
    assert second.index("Dettaglio prima") < second.index("| Margine |") < second.index("Conclusione dopo")
    assert mixed.codes(PDF) == {"table_rebuilt"}
    assert read_header(mixed.path(PDF))[0]["pages"] == 2


def test_scanned_pdf(mixed):
    text = mixed.text("scansione.pdf")
    first, second = text.split("<!-- page: 2 -->")
    assert "La società è già attiva perché più veloce." in first
    assert "Seconda pagina digitale" in second
    assert "<!-- page: 3 -->" in second
    assert mixed.codes("scansione.pdf") == {"ocr_used"}


@pytest.mark.parametrize("name", ["foto.png", "ruotata.jpg"])
def test_images(mixed, name):
    text = mixed.text(name)
    assert "La società è già attiva perché più veloce." in text
    assert "ocr_used" in mixed.codes(name)
    assert f"]({name})" in text
    assert not mixed.path(name).with_suffix(".assets").exists()


def test_media(mixed):
    text = mixed.text("riunione.m4a")
    assert "# Riunione" in text
    assert "[00:00:01] Buongiorno a tutti" in text
    assert mixed.codes("muta.mp4") == {"speech_not_transcribed"}


def test_archive(mixed):
    assert "Dentro lo zip" in mixed.text("archivio.zip!/doc/leggimi.md")
    assert "annidato" in mixed.text("archivio.zip!/interno.zip!/dentro.txt")
    assert mixed.codes("archivio.zip") == {"archive_member_skipped"}
    assert mixed.path("archivio.zip!/doc/leggimi.md") == mixed.source / "archivio.zip.contents/doc/leggimi.md"
    assert not list(mixed.source.parent.rglob("fuori*"))


@pytest.mark.parametrize(
    ("name", "code"),
    [
        ("protetto.pdf", "password_protected"),
        ("vuoto.docx", "empty_file"),
        ("rotto.docx", "corrupt_file"),
        ("rotto.pdf", "corrupt_file"),
        ("programma.exe", "unsupported_format"),
    ],
)
def test_failures_say_why(mixed, name, code):
    assert mixed.outcomes[name].error_code == code
    source = mixed.source / name
    assert not source.with_suffix(".md").exists() and not source.with_name(f"{name}.md").exists()


def test_markdown_is_next_to_the_original_with_its_name(mixed):
    for name, outcome in mixed.outcomes.items():
        if outcome.output and "!/" not in name:
            source = mixed.source / name
            stem = source.name.removesuffix(".tar.gz").removesuffix(source.suffix)
            assert mixed.path(name) == source.with_name(f"{stem}.md")
    assert not (mixed.source / "_index.md").exists()


def test_no_leftovers(mixed):
    assert not [p for p in mixed.source.rglob(".mdall-*")]
