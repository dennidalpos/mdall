"""Every format in one real run, through the worker processes."""

import pytest
import samples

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
    "scatto.heic": "ok",
    "immagine.avif": "ok",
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
    assert mixed.codes("relazione.docx") == {"images_not_read"}


def test_xlsx_names_sheets_and_flags_formulas(mixed):
    text = mixed.text("dati.xlsx")
    assert text.startswith("## Vendite\n\n|")
    assert "\n\n## Costi\n\n|" in text
    assert text.index("Gennaio") < text.index("Affitto")
    assert mixed.codes("dati.xlsx") == {"formula_without_value"}


def test_pptx_has_slides_and_notes(mixed):
    text = mixed.text("slide.pptx")
    assert text.index("Corpo 1") < text.index("Nota 1") < text.index("Corpo 2") < text.index("Nota 2")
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


def test_email_attachments_are_only_in_the_warning(mixed):
    text = mixed.text("posta.eml")
    assert "In allegato l'offerta." in text
    assert "offerta.pdf" not in text and "offerta.pdf" in mixed.outcomes["posta.eml"].warnings[0]
    assert mixed.codes("posta.eml") == {"attachments_not_converted"}


def test_html_keeps_text_before_the_title(mixed):
    text = mixed.text("pagina.html")
    assert "Prima del titolo" in text
    assert "[link](http://x.example/)" in text


def test_pdf(mixed):
    text = mixed.text(PDF)
    first, second = text.split("Dettaglio prima", 1)
    assert "# Bilancio" in first
    assert "Perché la società è cresciuta." in first
    assert "|Ricavi netti|10|20|30|" in first
    assert "| Costi fissi | 5 | 7 | 12 |" in second
    assert second.index("Dettaglio prima") < second.index("| Margine |") < second.index("Conclusione dopo")
    assert mixed.codes(PDF) == {"table_rebuilt"}


def test_scanned_pdf(mixed):
    text = mixed.text("scansione.pdf")
    assert text.index("La società è già attiva perché più veloce.") < text.index("Seconda pagina digitale")
    assert mixed.codes("scansione.pdf") == {"ocr_used"}


@pytest.mark.parametrize("name", ["foto.png", "ruotata.jpg", "scatto.heic", "immagine.avif"])
def test_images(mixed, name):
    text = mixed.text(name)
    assert "La società è già attiva perché più veloce." in text
    assert "ocr_used" in mixed.codes(name)
    assert name not in text


def test_media(mixed):
    assert mixed.text("riunione.m4a") == "[00:00:01] Buongiorno a tutti\n"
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


def test_media_clock_clamps_negative():
    from mdall.converters.media import clock

    assert clock(-1.5) == "00:00:00"
    assert clock(-0.1) == "00:00:00"
    assert clock(0) == "00:00:00"
    assert clock(3661.9) == "01:01:01"


@pytest.mark.parametrize("ocr_profile", ["standard", "deep"])
def test_heif_extension(tmp_path, ocr_profile):
    import pillow_heif
    from conftest import convert

    pillow_heif.register_heif_opener()
    source = tmp_path / "in"
    source.mkdir()
    samples.scan_image().save(source / "nota.heif", format="HEIF")
    done = convert(source, ocr=ocr_profile)
    assert done.outcomes["nota.heif"].status == "ok"
    assert "La società è già attiva perché più veloce." in done.text("nota.heif")
    assert "ocr_used" in done.codes("nota.heif")


def test_heic_multiframe_reads_primary_only(tmp_path):
    import pillow_heif
    from conftest import convert
    from PIL import Image, ImageDraw, ImageFont

    pillow_heif.register_heif_opener()
    font = ImageFont.truetype("arial.ttf", 48)
    frames = []
    for label in ("PRIMO FRAME UNICO", "SECONDO FRAME IGNORATO"):
        im = Image.new("RGB", (1200, 300), "white")
        ImageDraw.Draw(im).text((40, 100), label, font=font, fill="black")
        frames.append(im)
    source = tmp_path / "in"
    source.mkdir()
    frames[0].save(source / "sequenza.heic", format="HEIF", save_all=True, append_images=frames[1:])
    done = convert(source)
    text = done.text("sequenza.heic")
    assert "PRIMO FRAME UNICO" in text
    assert "SECONDO FRAME IGNORATO" not in text


def test_heic_exif_orientation_is_not_double_rotated(tmp_path):
    import pillow_heif
    from conftest import convert

    pillow_heif.register_heif_opener()
    base = samples.scan_image()
    # Rotate pixels 90 CCW and tag EXIF Orientation=6 (rotate 90 CW to display upright).
    rotated = base.rotate(90, expand=True)
    exif = rotated.getexif()
    exif[274] = 6
    source = tmp_path / "in"
    source.mkdir()
    rotated.save(source / "orientata.heic", format="HEIF", exif=exif.tobytes())
    done = convert(source)
    assert done.outcomes["orientata.heic"].status == "ok"
    assert "La società è già attiva perché più veloce." in done.text("orientata.heic")


def test_iso_image_magic_detection(tmp_path):
    import pillow_heif
    from conftest import convert

    from mdall.core import formats

    pillow_heif.register_heif_opener()
    source = tmp_path / "in"
    source.mkdir()
    samples.scan_image().save(source / "nascosta.bin", format="HEIF")
    samples.scan_image().save(source / "mascherata.jpg", format="HEIF")
    samples.scan_image().save(source / "foto.bin", format="AVIF")

    assert formats.detect(source / "nascosta.bin", "nascosta.bin") == ("image", "heic")
    assert formats.detect(source / "nascosta.bin", "senza_estensione") == ("image", "heic")
    assert formats.detect(source / "mascherata.jpg", "mascherata.jpg") == ("image", "jpg")
    assert formats.detect(source / "foto.bin", "foto.bin") == ("image", "avif")

    done = convert(source)
    assert done.outcomes["nascosta.bin"].status == "ok"
    assert "La società è già attiva perché più veloce." in done.text("nascosta.bin")
    assert done.outcomes["mascherata.jpg"].status == "ok"
    assert "La società è già attiva perché più veloce." in done.text("mascherata.jpg")
    assert done.outcomes["foto.bin"].status == "ok"
    assert "La società è già attiva perché più veloce." in done.text("foto.bin")


def test_corrupt_heic_and_avif_report_corrupt_file(tmp_path):
    import pillow_heif
    from conftest import convert

    pillow_heif.register_heif_opener()
    source = tmp_path / "in"
    source.mkdir()
    good_heic = source / "_good.heic"
    good_avif = source / "_good.avif"
    samples.scan_image().save(good_heic, format="HEIF")
    samples.scan_image().save(good_avif, format="AVIF")
    (source / "troncato.heic").write_bytes(good_heic.read_bytes()[:-50])
    (source / "troncato.avif").write_bytes(good_avif.read_bytes()[:-50])
    (source / "spazzatura.heic").write_bytes(b"\x00\x00\x00\x18ftypheic\x00\x00\x00\x00" + b"\xff" * 64)
    (source / "spazzatura.avif").write_bytes(b"\x00\x00\x00\x18ftypavif\x00\x00\x00\x00" + b"\xff" * 64)
    good_heic.unlink()
    good_avif.unlink()

    done = convert(source)
    for name in ("troncato.heic", "troncato.avif", "spazzatura.heic", "spazzatura.avif"):
        assert done.outcomes[name].status == "failed"
        assert done.outcomes[name].error_code == "corrupt_file"


def test_heic_ocr_off_skips_text_and_writes_no_md(tmp_path):
    import pillow_heif
    from conftest import convert

    pillow_heif.register_heif_opener()
    source = tmp_path / "in"
    source.mkdir()
    samples.scan_image().save(source / "muta.heic", format="HEIF")
    done = convert(source, ocr="off")
    assert done.outcomes["muta.heic"].status == "partial"
    assert done.outcomes["muta.heic"].output is None
    assert "text_not_extracted" in done.codes("muta.heic")
    assert not (source / "muta.md").exists()


def test_cli_formats_lists_heic_heif_avif():
    from typer.testing import CliRunner

    from mdall.cli import app

    res = CliRunner().invoke(app, ["formats"])
    assert res.exit_code == 0
    image_line = next(line for line in res.output.splitlines() if line.startswith("image:"))
    listed = set(image_line.removeprefix("image:").split())
    assert {"heic", "heif", "avif"} <= listed
