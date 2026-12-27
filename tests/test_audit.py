"""Files that once stopped a whole run, lost a result or were left out without a word."""

import array
import io
import json
import os
import subprocess
import sys
import tarfile
import zipfile

import pytest
from conftest import convert
from PIL import Image, ImageDraw, ImageFont, TiffImagePlugin

from mdall.core import Options, Runner
from mdall.core.models import ConversionError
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
    assert "a?.exe" in (tmp_path / "out" / "_index.md").read_text("utf-8")


def test_output_folder_that_holds_the_sources(tmp_path):
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "a.txt").write_text("x", "utf-8")
    assert statuses(convert(tmp_path, tmp_path)) == {"sub/a.txt": "ok"}
    assert statuses(convert(tmp_path, tmp_path)) == {"sub/a.txt": "skipped"}
    assert statuses(convert(tmp_path / "sub", tmp_path)) == {"a.txt": "ok"}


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


def test_edited_index_is_kept_as_a_copy(tmp_path):
    source, out = tmp_path / "in", tmp_path / "out"
    source.mkdir()
    (source / "a.txt").write_text("x", "utf-8")
    index = out / "_index.md"
    convert(source, out)
    for note in ("prima nota", "seconda nota"):
        index.write_text(index.read_text("utf-8") + note, "utf-8")
        convert(source, out)
    convert(source, out)  # not edited: no other copy
    assert sorted(p.name for p in out.iterdir()) == ["_index (1).md", "_index (2).md", "_index.md", "a.md"]
    assert "prima nota" in (out / "_index (1).md").read_text("utf-8")
    assert "seconda nota" in (out / "_index (2).md").read_text("utf-8")
    assert "1 documents" in index.read_text("utf-8")


def test_index_that_cannot_be_written(tmp_path):
    source, out = tmp_path / "in", tmp_path / "out"
    source.mkdir()
    (source / "a.txt").write_text("x", "utf-8")
    convert(source, out)
    (out / "_index.md").chmod(0o444)
    seen = []
    try:
        outcomes = Runner(Options()).run([source], out, lambda event, job, _: seen.append((event, job.rel)))
    finally:
        (out / "_index.md").chmod(0o666)
    assert [(o.source, o.status, o.error_code) for o in outcomes] == [
        ("a.txt", "skipped", None),
        ("_index.md", "failed", "index_not_written"),
    ]
    assert ("finished", "_index.md") in seen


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
    from pathlib import Path

    path = Path("\\\\server\\share") / ("a" * 250) / "x.md"
    assert str(long_path(path)).startswith("\\\\?\\UNC\\")
    assert plain_path(long_path(path)) == str(path)


def test_unknown_language_in_the_settings(tmp_path, monkeypatch):
    file = tmp_path / "settings.json"
    file.write_text(json.dumps({"output": None, "language": "fr", "ocr": False}), "utf-8")
    monkeypatch.setattr(gui, "settings_file", lambda: file)
    session = gui.Session()
    assert session.language is None and session.ocr is False
