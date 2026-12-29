"""Files that once stopped a whole run, lost a result or were left out without a word."""

import array
import hashlib
import io
import json
import os
import subprocess
import sys
import tarfile
import time
import zipfile
from pathlib import Path

import pytest
from conftest import convert
from PIL import Image, ImageDraw, ImageFont, TiffImagePlugin

from mdall.core import Options, Runner, writer
from mdall.core.models import ConversionError, Result
from mdall.core.resources import long_path, plain_path
from mdall.core.runner import plan
from mdall.gui import session as gui

windows = pytest.mark.skipif(sys.platform != "win32", reason="Windows only")


def statuses(done):
    return {name: str(o.status) for name, o in done.outcomes.items()}


def picture() -> Image.Image:
    image = Image.new("L", (1200, 300), 255)
    ImageDraw.Draw(image).text((40, 90), "Fattura numero 1234", font=ImageFont.load_default(90), fill=0)
    return image


def test_a_long_name_is_not_the_short_name_of_another_file(tmp_path):
    names = ["report.csv", "report.txt", "report.txt.log"]
    for name in names:
        (tmp_path / name).write_text(f"dentro {name}", "utf-8")
    done = convert(tmp_path)
    assert {n: done.path(n).name for n in names} == {n: f"{n}.md" for n in names}
    assert all(f"dentro {n}" in done.text(n) for n in names)
    # The name does not depend on what else is converted.
    assert plan([tmp_path / "report.txt.log"], None)[0].target.name == "report.txt.log.md"


def damaged(path, data: bytes, start: int) -> None:
    path.write_bytes(data[:start] + b"\xff" * 300 + data[start + 300 :])


def test_damaged_archives_do_not_stop_the_others(tmp_path):
    noise = os.urandom(200_000)
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("a.txt", noise.hex())
    damaged(tmp_path / "z.zip", buffer.getvalue(), 40)
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:xz") as t:
        info = tarfile.TarInfo("a.txt")
        info.size = len(noise)
        t.addfile(info, io.BytesIO(noise))
    damaged(tmp_path / "x.tar.xz", buffer.getvalue(), len(buffer.getvalue()) // 2)
    (tmp_path / "ok.txt").write_text("x", "utf-8")
    done = convert(tmp_path)
    assert done.outcomes["ok.txt"].status == "ok"
    assert {done.outcomes[n].error_code for n in ("z.zip", "x.tar.xz")} == {"corrupt_file"}


def test_unexpected_error_stays_with_its_file(tmp_path, monkeypatch):
    from mdall.core import runner

    def broken(*_):
        raise RuntimeError("inatteso")

    monkeypatch.setattr(runner, "expand", broken)
    with zipfile.ZipFile(tmp_path / "a.zip", "w") as z:
        z.writestr("a.txt", "x")
    (tmp_path / "ok.txt").write_text("x", "utf-8")
    assert statuses(convert(tmp_path)) == {"a.zip": "failed", "ok.txt": "ok"}


def test_impossible_date_in_a_note(tmp_path):
    (tmp_path / "note.md").write_text("---\ndate: 2024-02-30\n---\n\nciao\n", "utf-8")
    (tmp_path / "ok.txt").write_text("x", "utf-8")
    assert statuses(convert(tmp_path)) == {"ok.txt": "ok"}


def test_tar_with_names_that_are_not_utf8(tmp_path):
    with tarfile.open(tmp_path / "a.tar", "w", encoding="cp1252", format=tarfile.GNU_FORMAT) as t:
        for name in ("perché.txt", "perché.exe"):
            info = tarfile.TarInfo(name)
            info.size = 2
            t.addfile(info, io.BytesIO(b"\x00b" if name.endswith("exe") else b"ab"))
    done = convert(tmp_path, tmp_path.parent / f"{tmp_path.name}-out")
    assert statuses(done) == {"a.tar": "ok", "a.tar!/perché.txt": "ok", "a.tar!/perché.exe": "unsupported"}


@windows
def test_invalid_unicode_in_a_file_name(tmp_path):
    (tmp_path / "in").mkdir()
    (tmp_path / "in" / "a\ud800.exe").write_bytes(b"\x00\x01")
    assert list(statuses(convert(tmp_path / "in", tmp_path / "out")).values()) == ["unsupported"]


def test_output_folder_that_holds_the_sources(tmp_path):
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "a.txt").write_text("x", "utf-8")
    assert statuses(convert(tmp_path, tmp_path)) == {"sub/a.txt": "ok"}
    # Without files.db, an explicit -o equal to the source folder cannot distinguish plain .md outputs from sources.
    assert "sub/a.txt" in statuses(convert(tmp_path, tmp_path))
    assert "a.txt" in statuses(convert(tmp_path / "sub", tmp_path))


def test_folders_with_the_same_name_keep_their_tree(tmp_path):
    for name in ("x", "y"):
        (tmp_path / name / "docs" / "sub").mkdir(parents=True)
        (tmp_path / name / "docs" / "sub" / "a.txt").write_text(name, "utf-8")
    first, second = plan([tmp_path / "x" / "docs", tmp_path / "y" / "docs"], tmp_path / "out")
    assert first.folder == second.folder == tmp_path / "out" / "docs" / "sub"
    assert first.target != second.target


@windows
def test_folder_that_cannot_be_read_is_reported(tmp_path):
    closed = tmp_path / "chiusa"
    closed.mkdir()
    (closed / "a.txt").write_text("x", "utf-8")
    (tmp_path / "ok.txt").write_text("x", "utf-8")
    everyone = "*S-1-1-0"
    subprocess.run(["icacls", str(closed), "/deny", f"{everyone}:(RD)"], capture_output=True, check=True)
    try:
        done, alone = convert(tmp_path), convert(closed)
    finally:
        subprocess.run(["icacls", str(closed), "/remove:d", everyone], capture_output=True, check=True)
    assert statuses(done) == {"chiusa": "failed", "ok.txt": "ok"}
    assert done.outcomes["chiusa"].error_code == "unreadable"
    assert statuses(alone) == {"chiusa": "failed"}


def test_images_with_16_bits_and_without_resolution(tmp_path):
    image = picture()
    deep = array.array("H", [value * 257 for value in image.tobytes()])
    Image.frombytes("I;16", image.size, deep.tobytes()).save(tmp_path / "a.png")
    tags = TiffImagePlugin.ImageFileDirectory_v2()
    tags[296], tags[282], tags[283] = 2, TiffImagePlugin.IFDRational(0, 0), TiffImagePlugin.IFDRational(0, 0)
    image.save(tmp_path / "b.tif", tiffinfo=tags)
    done = convert(tmp_path)
    assert "1234" in done.text("a.png") and "1234" in done.text("b.tif")


def test_page_as_large_as_a_poster(tmp_path):
    from reportlab.pdfgen import canvas

    page = canvas.Canvas(str(tmp_path / "a.pdf"), pagesize=(14400, 14400))
    page.setFillGray(0)
    page.rect(100, 100, 5000, 5000, fill=1)
    page.save()
    assert convert(tmp_path).outcomes["a.pdf"].error is None


def test_unknown_text_recognition_language(tmp_path):
    from mdall.converters import ocr

    with pytest.raises(ConversionError, match="xyz"):
        ocr.recognize(picture(), Options(languages="eng+xyz"))


@windows
def test_network_paths_are_shown_as_usual():
    path = Path("\\\\server\\share") / ("a" * 250) / "x.md"
    assert str(long_path(path)).startswith("\\\\?\\UNC\\")
    assert plain_path(long_path(path)) == str(path)


def test_unknown_language_in_the_settings(tmp_path, monkeypatch):
    file = tmp_path / "settings.json"
    file.write_text(json.dumps({"language": "fr", "ocr_profile": "off"}), "utf-8")
    monkeypatch.setattr(gui, "settings_file", lambda: file)
    session = gui.Session()
    assert session.language is None and session.ocr_profile == "off"


def document(folder: Path, name: str, text: str) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / name).write_text(text, "utf-8")
    return folder / name


def send(out: Path, *sources: Path, force: bool = False) -> list[tuple[str, str]]:
    """One run towards `out`, without the worker processes. Returns the Markdown file and the status of each source."""
    done = {}
    for job in plan(sources, out):
        state = writer.check_existing(job, force)
        if state is None:
            state = writer.write(job, Result(job.source.read_text("utf-8"), "test"))[1]
        done[job.source] = (job.target.relative_to(out).as_posix(), state.value)
    return [done[source] for source in sources]


def tagged(source: Path) -> str:
    """The name for a document when one from another folder has the plain name."""
    return f"{source.stem}-{hashlib.sha256(str(source.parent).encode()).hexdigest()[:6]}"


def bodies(out: Path) -> dict[str, str]:
    return {p.relative_to(out).as_posix(): p.read_text("utf-8").strip() for p in out.rglob("*.md")}


@pytest.fixture
def pair(tmp_path):
    """Two documents with the same name, and a folder for the results."""
    first = document(tmp_path / "Bianchi", "report.txt", "primo")
    second = document(tmp_path / "Verdi", "report.txt", "secondo")
    return first.resolve(), second.resolve(), (tmp_path / "out").resolve()


def test_same_name_from_two_folders_together(pair):
    a, b, out = pair
    assert send(out, a, b) == [("report.md", "ok"), (f"{tagged(b)}.md", "ok")]
    assert bodies(out) == {"report.md": "primo", f"{tagged(b)}.md": "secondo"}
    assert not any(name in p.read_text("utf-8") for p in out.iterdir() for name in ("Bianchi", "Verdi"))


def test_same_text_in_two_folders_together_gives_two_files(pair):
    a, b, out = pair
    b.write_text("primo", "utf-8")
    assert send(out, a, b) == [("report.md", "ok"), (f"{tagged(b)}.md", "ok")]


def test_chosen_folder_that_holds_one_of_the_documents(pair):
    a, b, _ = pair
    assert send(a.parent, a, b) == [("report.md", "ok"), (f"{tagged(b)}.md", "ok")]
    assert bodies(a.parent) == {"report.md": "primo", f"{tagged(b)}.md": "secondo"}


def beside(*sources: Path) -> list[tuple[str, str]]:
    """One run without a chosen folder. Returns the Markdown file and the status of each source."""
    done = Runner(Options(), workers=2).run(sources)
    assert len({o.source for o in done}) == len(done) == len(sources)  # the list of results tells them apart
    found = {Path(o.output).parent: (Path(o.output).name, str(o.status)) for o in done}
    return [found[source.parent] for source in sources]


def content(*folders: Path) -> dict[Path, bytes]:
    return {p: p.read_bytes() for folder in folders for p in folder.rglob("*") if p.is_file()}


def test_namesakes_next_to_their_sources_keep_their_files(pair):
    a, b, _ = pair
    assert beside(a, b) == [("report.md", "ok")] * 2
    before = content(a.parent, b.parent)
    assert len(before) == 4
    for sources in ((a, b), (b, a), (a,), (b,)):
        assert beside(*sources) == [("report.md", "skipped")] * len(sources)
    assert content(a.parent, b.parent) == before
    # Also when a source is updated (newer mtime), it reconverts cleanly in place.
    b.write_text("secondo nuovo", "utf-8")
    newer = max(time.time(), b.with_suffix(".md").stat().st_mtime) + 2.0
    os.utime(b, (newer, newer))
    assert beside(b, a) == [("report.md", "ok"), ("report.md", "skipped")]
    assert bodies(b.parent) == {"report.md": "secondo nuovo"}


def test_the_text_does_not_depend_on_a_namesake_in_the_run(tmp_path):
    archives = []
    for name in ("Bianchi", "Verdi"):
        (tmp_path / name).mkdir()
        archives.append((tmp_path / name / "dati.zip").resolve())
        with zipfile.ZipFile(archives[-1], "w") as z:
            z.writestr("a.txt", name)
    done = Runner(Options(), workers=2).run(archives)
    assert len({o.source for o in done}) == len(done) == 4
    for archive in archives:
        assert not archive.with_suffix(".md").exists()
        inner = archive.with_name("dati.zip.contents") / "a.md"
        assert inner.read_text("utf-8").strip() == archive.parent.name


def test_next_to_the_original_the_header_has_no_folder(tmp_path):
    document(tmp_path, "a.txt", "x")
    convert(tmp_path)
    assert "source_folder" not in (tmp_path / "a.md").read_text("utf-8")


@windows
def test_same_name_with_other_capitals_together(tmp_path):
    out = (tmp_path / "out").resolve()
    alone = [document(tmp_path / folder, name, folder).resolve() for folder, name in (("A", "DOC1.TXT"), ("B", "doc1.txt"))]
    alone.append(document(tmp_path / "C", "Doc1.txt", "C").resolve())
    names = send(out, *alone)
    assert names == [("DOC1.md", "ok"), (f"{tagged(alone[1])}.md", "ok"), (f"{tagged(alone[2])}.md", "ok")]


NAMES = {
    "report.txt.log": "report.txt.log.md",
    "report.TXT.log": "report.TXT.log.md",
    "backup.sql.zip": "backup.sql.zip.md",
    "note.txt.tar.gz": "note.txt.tar.gz.md",
    "dati.tar.gz.txt": "dati.tar.gz.txt.md",
    "dati.tar.gz": "dati.md",
    "verbale.2024.pdf": "verbale.2024.md",
    "a.b.txt": "a.b.md",
    "log.txt": "log.md",  # the name before the extension is not an extension
    ".txt.log": ".txt.md",
}


@pytest.mark.parametrize("apart", [False, True])
@pytest.mark.parametrize("name", NAMES)
def test_name_with_two_extensions_is_long_from_the_start(pair, tmp_path, name, apart):
    out = pair[2] if apart else None
    first, second = (document(tmp_path / folder, name, folder).resolve() for folder in ("Neri", "Rossi"))
    assert [plan([source], out)[0].target.name for source in (first, second)] == [NAMES[name]] * 2
    if apart:  # the one that gets a tag follows the rule too
        target = plan([first, second], out)[1].target.name
        assert tagged(second) in target and (target == f"{tagged(second)}{second.suffix}.md") == (NAMES[name] == f"{name}.md")


def test_two_extensions_in_an_archive(tmp_path):
    with zipfile.ZipFile(tmp_path / "x.zip", "w") as z:
        z.writestr("report.txt.log", "dentro")
    convert(tmp_path)
    assert [p.name for p in (tmp_path / "x.zip.contents").iterdir()] == ["report.txt.log.md"]


@pytest.fixture(params=[False, True], ids=["beside", "apart"])
def logs(request, pair):
    """report.txt.log, report.txt and report.csv, and the folder of the Markdown files, chosen or not."""
    folder = pair[0].parent
    sources = [document(folder, f"report.{end}", f"testo {end}").resolve() for end in ("txt.log", "txt", "csv")]
    return sources, pair[2] if request.param else None, pair[2] if request.param else folder


def test_the_text_of_a_document_that_is_gone_stays(logs):
    (log, *others), out, there = logs
    for other in others:
        other.unlink()
    Runner(Options(), workers=2).run([log], out)
    log.unlink()
    for other in others:
        document(other.parent, other.name, f"testo {other.name.removeprefix('report.')}")
    assert {str(o.status) for o in Runner(Options(), workers=2).run(others, out)} == {"ok"}
    for end in ("txt.log", "txt", "csv"):
        assert f"testo {end}" in bodies(there)[f"report.{end}.md"]


@pytest.fixture(params=[False, True], ids=["beside", "apart"])
def place(request, tmp_path):
    """The folder of the documents, the chosen folder if there is one, and where the Markdown files go."""
    source, out = (tmp_path / "in").resolve(), (tmp_path / "out").resolve()
    source.mkdir()
    return source, out if request.param else None, out if request.param else source


def run_in(source: Path, out: Path | None, force: bool = False) -> dict[str, str]:
    """One run without the worker processes. Returns the status of each document."""
    done = {}
    for job in plan([source], out):
        state = writer.check_existing(job, force)
        if state is None:
            state = writer.write(job, Result(job.source.read_text("utf-8"), "test"))[1]
        done[job.source.name] = str(state)
    return done


def test_similar_names_that_are_both_there_are_converted(place):
    folder, out, there = place
    document(folder, "makefile.txt", "vecchio")
    run_in(folder, out)
    makefile = document(folder, "makefile", "nuovo")
    newer = max(time.time(), (there / "makefile.md").stat().st_mtime) + 2.0
    os.utime(makefile, (newer, newer))
    # One at a time too: the text of the other can be made again.
    assert run_in(folder / "makefile", out) == {"makefile": "ok"}
    assert run_in(folder, out) == {"makefile": "skipped", "makefile.txt": "ok"}
    assert bodies(there) == {"makefile.md": "nuovo", "makefile.txt.md": "vecchio"}


def test_similar_names_in_an_archive(place):
    folder, out, there = place

    def pack(**members: str) -> dict[str, str]:
        with zipfile.ZipFile(folder / "x.zip", "w") as z:
            for name, text in members.items():
                z.writestr(name.replace("_", "."), text)
        done = Runner(Options(), workers=2).run([folder], out)
        return {o.source.removeprefix("x.zip!/"): str(o.status) for o in done}

    assert pack(makefile="nuovo", makefile_txt="vecchio") == {"x.zip": "ok", "makefile": "ok", "makefile.txt": "ok"}
    assert "nuovo" in bodies(there)["x.zip.contents/makefile.md"]
    assert "vecchio" in bodies(there)["x.zip.contents/makefile.txt.md"]


def archive(folder: Path, text: str) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    inner = io.BytesIO()
    with zipfile.ZipFile(inner, "w") as z:
        z.writestr("nota.txt", f"{text} interno")
    with zipfile.ZipFile(folder / "x.zip", "w") as z:
        z.writestr("sub/nota.txt", text)
        z.writestr("y.zip", inner.getvalue())
    return (folder / "x.zip").resolve()


def test_archives_with_the_same_name_together(tmp_path):
    out = tmp_path / "out"
    sources = [archive(tmp_path / name, name) for name in ("Bianchi", "Verdi")]
    names = ["x", tagged(sources[1])]
    assert {str(o.status) for o in Runner(Options(), workers=2).run(sources, out)} == {"ok"}
    want = {}
    for source, name in zip(sources, names, strict=True):
        want[f"{name}.zip.contents/sub/nota.md"] = source.parent.name
        want[f"{name}.zip.contents/y.zip.contents/nota.md"] = f"{source.parent.name} interno"
    notes = {name: text for name, text in bodies(out).items() if "nota" in name}
    assert notes == want
