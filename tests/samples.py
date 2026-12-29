"""Build sample files on the fly, so the repository holds no real document."""

from __future__ import annotations

import io
import tarfile
import zipfile
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

SCAN = "La società è già attiva perché più veloce."


PLAIN = {
    "guida.adoc": "= Guida\n\nTesto *forte*\n",
    "tesi.tex": r"\documentclass{article}\begin{document}\section{Intro}Formula $x^2$ qui.\end{document}",
    "agenda.ics": "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:x\r\nBEGIN:VEVENT\r\nUID:1\r\nDTSTAMP:20260101T100000Z\r\n"
    "DTSTART:20260102T100000Z\r\nSUMMARY:Riunione budget\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n",
    "voce.wiki": "== Sezione ==\n'''forte''' testo\n* uno\n",
    "salvata.mhtml": "MIME-Version: 1.0\r\nContent-Type: multipart/related; boundary=b\r\n\r\n--b\r\n"
    "Content-Type: text/html; charset=utf-8\r\n\r\n<html><body><h1>Pagina salvata</h1></body></html>\r\n--b--\r\n",
    "misure.tsv": "nome\tvalore\nx\t1\n",
}


def scan_image(text: str = SCAN, dpi: int = 200) -> Image.Image:
    image = Image.new("RGB", (int(8.27 * dpi), int(11.69 * dpi)), "white")
    font = ImageFont.truetype("arial.ttf", int(12 * dpi / 72))
    draw = ImageDraw.Draw(image)
    for i, line in enumerate(["Contratto di fornitura numero 42", text, "Pagamento entro trenta giorni."]):
        draw.text((dpi, dpi * (1 + i * 0.4)), line, font=font, fill="black")
    return image


def docx(path: Path) -> None:
    import docx as lib

    d = lib.Document()
    d.sections[0].header.paragraphs[0].text = "Intestazione aziendale"
    d.add_heading("Relazione", 1)
    d.add_paragraph("Perché è così: a_b <tag> & altro")
    d.add_paragraph("primo punto", style="List Bullet")
    t = d.add_table(2, 2)
    for (r, c), v in {(0, 0): "Voce", (0, 1): "Valore", (1, 0): "Ricavi", (1, 1): "10"}.items():
        t.cell(r, c).text = v
    b = io.BytesIO()
    Image.new("RGB", (120, 80), "red").save(b, "PNG")
    b.seek(0)
    d.add_picture(b)
    run = d.add_paragraph("testo commentato").runs
    d.add_comment(run, text="Da verificare", author="Rev")
    d.save(path)


def xlsx(path: Path) -> None:
    import openpyxl

    w = openpyxl.Workbook()
    w.active.title = "Vendite"
    w.active.append(["Mese", "Totale"])
    w.active.append(["Gennaio", 10])
    w.active.append(["Somma", "=SUM(B2:B2)"])
    w.create_sheet("Costi").append(["Affitto", 5])
    w.save(path)


def pptx(path: Path) -> None:
    import pptx as lib

    p = lib.Presentation()
    for i in (1, 2):
        s = p.slides.add_slide(p.slide_layouts[1])
        s.shapes.title.text = f"Diapositiva {i}"
        s.placeholders[1].text = f"Corpo {i}"
        s.notes_slide.notes_text_frame.text = f"Nota {i}"
    p.save(path)


def odt(path: Path) -> None:
    from odfdo import Document, Header, Paragraph

    d = Document("text")
    d.body.clear()
    d.body.append(Header(1, "Titolo ODT"))
    d.body.append(Paragraph("Testo ODT è qui"))
    d.save(str(path))


def epub(path: Path) -> None:
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("mimetype", "application/epub+zip", zipfile.ZIP_STORED)
        z.writestr(
            "META-INF/container.xml",
            '<?xml version="1.0"?><container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
            '<rootfiles><rootfile full-path="c.opf" media-type="application/oebps-package+xml"/></rootfiles></container>',
        )
        z.writestr(
            "c.opf",
            '<?xml version="1.0"?><package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="i">'
            '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:identifier id="i">x</dc:identifier>'
            "<dc:title>Libro</dc:title><dc:language>it</dc:language></metadata>"
            '<manifest><item id="a" href="a.xhtml" media-type="application/xhtml+xml"/></manifest>'
            '<spine><itemref idref="a"/></spine></package>',
        )
        z.writestr(
            "a.xhtml",
            '<html xmlns="http://www.w3.org/1999/xhtml"><head><title>c</title></head>'
            "<body><h1>Capitolo primo</h1><p>C'era una volta.</p></body></html>",
        )


def eml(path: Path) -> None:
    from email.message import EmailMessage

    m = EmailMessage()
    m["From"], m["To"], m["Subject"] = "a@example.com", "b@example.com", "Offerta"
    m.set_content("In allegato l'offerta.")
    m.add_attachment(b"%PDF-", maintype="application", subtype="pdf", filename="offerta.pdf")
    path.write_bytes(m.as_bytes())


def pdf(path: Path, password: str | None = None) -> None:
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.pdfencrypt import StandardEncryption
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.platypus import PageBreak, Paragraph, SimpleDocTemplate, Table, TableStyle

    st = getSampleStyleSheet()
    rows = [["Voce", "Q1", "Q2", "Totale"], ["Ricavi netti", "10", "20", "30"], ["Costi fissi", "5", "7", "12"]]
    encrypt = StandardEncryption(password) if password else None
    SimpleDocTemplate(str(path), pagesize=A4, title="Bilancio 2026", encrypt=encrypt).build(
        [
            Paragraph("Bilancio", st["Heading1"]),
            Paragraph("Perché la società è cresciuta. " * 8, st["BodyText"]),
            Table(rows, style=TableStyle([("GRID", (0, 0), (-1, -1), 1, "black")])),
            PageBreak(),
            Paragraph("Dettaglio prima della tabella. " * 8, st["BodyText"]),
            Table([*rows, ["Margine", "5", "13", "18"]], colWidths=110),
            Paragraph("Conclusione dopo la tabella. " * 8, st["BodyText"]),
        ]
    )


def scanned_pdf(path: Path) -> None:
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.utils import ImageReader
    from reportlab.pdfgen import canvas

    c = canvas.Canvas(str(path), pagesize=A4)
    c.drawImage(ImageReader(scan_image()), 0, 0, *A4)
    c.showPage()
    c.drawString(72, 700, "Seconda pagina digitale con testo normale")
    c.showPage()
    c.showPage()
    c.save()


def video(path: Path, subtitles: bool) -> None:
    import av
    import numpy as np

    with av.open(str(path), "w") as out:
        out.metadata["title"] = "Riunione"
        stream = out.add_stream("aac", rate=16000)
        frame = av.AudioFrame.from_ndarray(np.zeros((1, 16000), dtype=np.float32), format="fltp", layout="mono")
        frame.sample_rate = 16000
        for packet in stream.encode(frame):
            out.mux(packet)
        for packet in stream.encode(None):
            out.mux(packet)
    if subtitles:
        text = "1\n00:00:01,000 --> 00:00:02,000\n<i>Buongiorno</i> a tutti\n"
        path.with_name(path.stem + ".it.srt").write_text(text, "utf-8")


def build(folder: Path) -> Path:
    """A folder with one file for each case."""
    import pillow_heif

    pillow_heif.register_heif_opener()
    (folder / "sotto cartella è").mkdir(parents=True)
    docx(folder / "relazione.docx")
    xlsx(folder / "dati.xlsx")
    pptx(folder / "slide.pptx")
    odt(folder / "testo.odt")
    epub(folder / "libro.epub")
    eml(folder / "posta.eml")
    pdf(folder / "sotto cartella è" / "relazione 日本.pdf")
    pdf(folder / "protetto.pdf", password="x")
    scanned_pdf(folder / "scansione.pdf")
    scan_image().save(folder / "foto.png", dpi=(200, 200))
    scan_image().rotate(90, expand=True).save(folder / "ruotata.jpg", quality=95)
    scan_image().save(folder / "scatto.heic", format="HEIF")
    scan_image().save(folder / "immagine.avif", format="AVIF")
    Image.new("RGB", (400, 300), "navy").save(folder / "senza testo.png")
    video(folder / "riunione.m4a", subtitles=True)
    video(folder / "muta.mp4", subtitles=False)
    (folder / "pagina.html").write_text(
        "<html><body><p>Prima del titolo</p><h1>Titolo</h1><p>Testo <a href='http://x.example/'>link</a></p>"
        "<img src='http://x.example/i.png'></body></html>",
        "utf-8",
    )
    (folder / "elenco.csv").write_bytes("Città;Note\nForlì;è così\n".encode("cp1252"))
    (folder / "note.txt").write_text("Solo testo: è così", "utf-16")
    for name, text in PLAIN.items():
        (folder / name).write_text(text, "utf-8", newline="")
    (folder / "codice.py").write_text('print("```")\n', "utf-8")
    (folder / "vuoto.docx").write_bytes(b"")
    (folder / "rotto.docx").write_bytes(b"non sono un docx")
    (folder / "rotto.pdf").write_bytes(b"%PDF-1.7 rotto")
    (folder / "programma.exe").write_bytes(b"MZ\x00\x01" * 100)
    inner = io.BytesIO()
    with zipfile.ZipFile(inner, "w") as z:
        z.writestr("dentro.txt", "annidato")
    with zipfile.ZipFile(folder / "archivio.zip", "w") as z:
        z.writestr("doc/leggimi.md", "# Ciao\n\nDentro lo zip")
        z.writestr("interno.zip", inner.getvalue())
        z.writestr("../fuori.txt", "evasione")
    with tarfile.open(folder / "raccolta.tar.gz", "w:gz") as t:
        info = tarfile.TarInfo("a/dato.json")
        info.size = 7
        t.addfile(info, io.BytesIO(b'{"a":1}'))
    return folder
