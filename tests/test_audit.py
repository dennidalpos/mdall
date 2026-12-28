"""Files that once stopped a whole run, lost a result or were left out without a word."""

import array
import hashlib
import io
import json
import os
import subprocess
import sys
import tarfile
import zipfile
from dataclasses import replace
from pathlib import Path

import pytest
from conftest import convert
from PIL import Image, ImageDraw, ImageFont, TiffImagePlugin
from typer.testing import CliRunner

from mdall import cli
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


@pytest.mark.parametrize("force", [[], ["--force"]])
def test_index_of_someone_else_is_reported(tmp_path, force):
    source, out = tmp_path / "in", tmp_path / "out"
    source.mkdir()
    out.mkdir()
    (source / "a.txt").write_text("x", "utf-8")
    theirs = b"# my notes\r\n\xe8\r\n"  # not UTF-8: it must not even be read and written back
    (out / "_index.md").write_bytes(theirs)
    command = ["convert", str(source), "-o", str(out), *force]
    run = CliRunner().invoke(cli.app, [*command, "--json"])
    assert run.exit_code == 3
    index = json.loads(run.output)["files"][-1]
    assert (index["source"], index["status"], index["error_code"]) == ("_index.md", "conflict", "index_not_ours")
    assert index["output"] == str(out.resolve() / "_index.md")
    run = CliRunner().invoke(cli.app, command)
    assert run.exit_code == 3
    assert "conflict    _index.md  (" in run.output
    assert (out / "_index.md").read_bytes() == theirs
    assert sorted(p.name for p in out.iterdir()) == ["_index.md", "a.md"]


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
    file.write_text(json.dumps({"output": None, "language": "fr", "ocr": False}), "utf-8")
    monkeypatch.setattr(gui, "settings_file", lambda: file)
    session = gui.Session()
    assert session.language is None and session.ocr is False


def document(folder: Path, name: str, text: str) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / name).write_text(text, "utf-8")
    return folder / name


def send(out: Path, *sources: Path, force: bool = False) -> list[tuple[str, str]]:
    """One run towards `out`, without the worker processes. Returns the Markdown file and the status of each source."""
    done = {}
    for job in plan(sources, out):
        digest = writer.sha256(job.source)
        mark = writer.fingerprint(job, Options(), digest, False)
        state = writer.check_existing(job, mark, force)[0]
        if state is None:
            state = writer.write(job, Result(job.source.read_text("utf-8"), "test"), "txt", digest, mark, force)[1]
        done[job.source] = (job.target.relative_to(out).as_posix(), state.value)
    return [done[source] for source in sources]


def tagged(source: Path) -> str:
    """The name for a document when one from another folder has the plain name."""
    return f"{source.stem}-{hashlib.sha256(str(source.parent).encode()).hexdigest()[:6]}"


def bodies(out: Path) -> dict[str, str]:
    found = {p.relative_to(out).as_posix(): p.read_text("utf-8") for p in out.rglob("*.md") if p.name != writer.INDEX}
    return {name: text.split("\n---\n\n", 1)[1].strip() for name, text in found.items()}


def without_folder(path: Path) -> None:
    """Make the file as earlier versions did."""
    lines = path.read_text("utf-8").splitlines(keepends=True)
    text = "".join(line for line in lines if not line.startswith("source_folder_id: "))
    text = writer._HASH_LINE.sub(f"output_sha256: {writer._seal(text)}", text, count=1)
    path.write_text(text, "utf-8", newline="\n")
    header, untouched = writer.read_header(path)
    assert untouched and "source_folder_id" not in header


@pytest.fixture
def pair(tmp_path):
    """Two documents with the same name, and a folder for the results."""
    first = document(tmp_path / "Bianchi", "report.txt", "primo")
    second = document(tmp_path / "Verdi", "report.txt", "secondo")
    return first.resolve(), second.resolve(), (tmp_path / "out").resolve()


def test_same_name_from_two_folders_in_two_runs(pair):
    a, b, out = pair
    assert statuses(convert(a, out)) == {"report.txt": "ok"}
    before = (out / "report.md").read_bytes()
    other = f"{tagged(b)}.txt"
    assert statuses(convert(b, out)) == {other: "ok"}
    assert (out / "report.md").read_bytes() == before
    assert bodies(out) == {"report.md": "primo", f"{tagged(b)}.md": "secondo"}
    a.write_text("primo nuovo", "utf-8")
    b.write_text("secondo nuovo", "utf-8")
    assert statuses(convert(a, out)) == {"report.txt": "ok"}
    assert statuses(convert(b, out)) == {other: "ok"}
    assert statuses(convert(a, out)) == {"report.txt": "skipped"}
    assert statuses(convert(b, out)) == {other: "skipped"}
    assert bodies(out) == {"report.md": "primo nuovo", f"{tagged(b)}.md": "secondo nuovo"}
    assert not any(name in p.read_text("utf-8") for p in out.iterdir() for name in ("Bianchi", "Verdi"))


def test_names_are_the_same_together_or_apart(pair, tmp_path):
    a, b, out = pair
    c = document(tmp_path / "Neri", "report.txt", "terzo").resolve()
    want = {"report.md": "primo", f"{tagged(b)}.md": "secondo", f"{tagged(c)}.md": "terzo"}
    for source in (a, b, c):
        send(out, source)
    assert bodies(out) == want
    assert {state for _, state in send(out, a, b, c)} == {"skipped"}
    send(tmp_path / "together", a, b, c)
    assert bodies(tmp_path / "together") == want


def test_who_came_first_keeps_the_plain_name(pair):
    a, b, out = pair
    send(out, b)
    assert send(out, a, b) == [(f"{tagged(a)}.md", "ok"), ("report.md", "skipped")]
    assert bodies(out) == {f"{tagged(a)}.md": "primo", "report.md": "secondo"}


def test_tagged_file_is_used_also_when_the_plain_name_is_free(pair):
    a, b, out = pair
    send(out, a)
    send(out, b)
    (out / "report.md").unlink()
    b.write_text("secondo nuovo", "utf-8")
    assert send(out, b) == [(f"{tagged(b)}.md", "ok")]
    assert bodies(out) == {f"{tagged(b)}.md": "secondo nuovo"}


def test_same_text_in_two_folders_gives_two_files(pair):
    a, b, out = pair
    b.write_text("primo", "utf-8")
    assert send(out, a) + send(out, b) == [("report.md", "ok"), (f"{tagged(b)}.md", "ok")]


def test_long_name_of_another_folder_is_kept(pair):
    a, b, out = pair
    document(a.parent, "report.csv", "x")
    assert send(out, a) == [("report.txt.md", "ok")]
    assert send(out, b) == [(f"{tagged(b)}.md", "ok")]
    # Each keeps its file, also when a namesake comes in its folder.
    other = document(b.parent, "report.csv", "x")
    b.write_text("secondo nuovo", "utf-8")
    assert send(out, b, other) == [(f"{tagged(b)}.md", "ok"), ("report.csv.md", "ok")]
    assert bodies(out) == {"report.txt.md": "primo", f"{tagged(b)}.md": "secondo nuovo", "report.csv.md": "x"}


def test_namesakes_in_subfolders(tmp_path):
    out = tmp_path / "out"
    for name in ("Bianchi", "Verdi"):
        document(tmp_path / name / "sub", "report.txt", name)
        convert(tmp_path / name, out)
    second = (tmp_path / "Verdi" / "sub" / "report.txt").resolve()
    assert bodies(out) == {"sub/report.md": "Bianchi", f"sub/{tagged(second)}.md": "Verdi"}


@pytest.mark.parametrize("force", [False, True])
def test_foreign_file_with_the_tagged_name_is_kept(pair, force):
    a, b, out = pair
    send(out, a)
    (out / f"{tagged(b)}.md").write_text("mio", "utf-8")
    assert send(out, b, force=force) == [(f"{tagged(b)}.txt.md", "ok")]
    assert (out / f"{tagged(b)}.md").read_text("utf-8") == "mio"
    (out / f"{tagged(b)}.txt.md").write_text("mio", "utf-8")
    assert send(out, b, force=force) == [(f"{tagged(b)}.txt.md", "conflict")]
    assert (out / f"{tagged(b)}.txt.md").read_text("utf-8") == "mio"


def test_edited_files_of_both_are_kept(pair):
    a, b, out = pair
    names = [send(out, source)[0][0] for source in (a, b)]
    assert names[0] != names[1]
    for source, name in zip((a, b), names, strict=True):
        with (out / name).open("a", encoding="utf-8") as f:
            f.write("mia nota")
        source.write_text("nuovo", "utf-8")
        assert send(out, source) == [(name, "conflict")]
    assert all(text.endswith("mia nota") for text in bodies(out).values())


@pytest.mark.parametrize("force", [False, True])
def test_document_of_another_folder_that_appears_while_converting_is_kept(pair, force):
    a, b, out = pair
    (job,) = plan([b], out)
    send(out, a)
    with pytest.raises(ConversionError, match="another folder"):
        writer.write(job, Result("secondo", "test"), "txt", "0", "0", force)
    assert writer.check_existing(job, "0", force)[0] == "conflict"
    assert bodies(out) == {"report.md": "primo"}


def test_files_of_earlier_versions_are_updated(pair):
    a, b, out = pair
    names = [name for name, _ in send(out, a, b)]
    for name in names:
        without_folder(out / name)
    assert send(out, a, b) == [(name, "skipped") for name in names]
    a.write_text("primo nuovo", "utf-8")
    b.write_text("secondo nuovo", "utf-8")
    assert send(out, b) + send(out, a) == [(names[1], "ok"), (names[0], "ok")]
    assert bodies(out) == {names[0]: "primo nuovo", names[1]: "secondo nuovo"}
    assert all("source_folder_id" in writer.read_header(out / name)[0] for name in names)


def test_long_name_of_an_earlier_version_is_not_deleted(pair):
    a, b, out = pair
    document(a.parent, "report.csv", "x")
    send(out, a)
    without_folder(out / "report.txt.md")  # nobody can tell whose it is
    send(out, b)
    assert bodies(out) == {"report.txt.md": "primo", "report.md": "secondo"}


def test_chosen_folder_that_holds_one_of_the_documents(pair):
    a, b, _ = pair
    assert send(a.parent, a) == [("report.md", "ok")]
    assert send(a.parent, b) == [(f"{tagged(b)}.md", "ok")]
    assert send(b.parent, a) == [("report.md", "ok")]
    assert send(b.parent, b) == [(f"{tagged(b)}.md", "ok")]
    assert {state for out in (a.parent, b.parent) for _, state in send(out, a, b)} == {"skipped"}
    # Without a chosen folder, what came from elsewhere is kept too.
    b.write_text("secondo nuovo", "utf-8")
    assert plan([b], None)[0].target.name == "report.txt.md"
    writer.write(plan([b], None)[0], Result("secondo nuovo", "test"), "txt", "0", "0")
    assert bodies(b.parent) == {"report.md": "primo", f"{tagged(b)}.md": "secondo", "report.txt.md": "secondo nuovo"}


def beside(*sources: Path) -> list[tuple[str, str]]:
    """One run without a chosen folder. Returns the Markdown file and the status of each source."""
    done = Runner(Options(), workers=2).run(sources)
    assert len({o.source for o in done}) == len(done) == len(sources)  # the list of results tells them apart
    found = {Path(o.output).parent: (Path(o.output).name, str(o.status)) for o in done}
    return [found[source.parent] for source in sources]


def written_before(source: Path, name: str, text: str, label: str = "", out: Path | None = None) -> Path:
    """A Markdown file with a picture as an earlier version wrote it, for a document that had a namesake in the run."""
    label = label or f"{tagged(source)}.txt"
    (job,) = plan([source], out)
    result = Result(f"{text}\n\n![](mdall-asset:i.png)", "test", assets={"i.png": text.encode()})
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(writer, "_drop_old_name", lambda *_: None)  # those versions did not know the other as theirs
        path, _ = writer.write(replace(job, target=job.folder / name), result, "txt", writer.sha256(source), "0")
    old = path.read_text("utf-8").replace(f"source: {source.name}\n", f"source: {label}\n", 1)
    path.write_text(writer._HASH_LINE.sub(f"output_sha256: {writer._seal(old)}", old, count=1), "utf-8", newline="\n")
    header, untouched = writer.read_header(path)
    assert untouched and header["source"] == label
    if out:
        without_folder(path)
    return path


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
    assert [writer.read_header(s.with_suffix(".md"))[0]["source"] for s in (a, b)] == ["report.txt"] * 2
    # Also when they change, together or alone.
    b.write_text("secondo nuovo", "utf-8")
    assert beside(b, a) == [("report.md", "ok"), ("report.md", "skipped")]
    b.write_text("secondo ancora", "utf-8")
    assert beside(b) == [("report.md", "ok")]
    assert bodies(b.parent) == {"report.md": "secondo ancora"}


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
        text = archive.with_suffix(".md").read_text("utf-8")
        assert "\nsource: dati.zip\n" in text and "\n# dati.zip\n" in text and "`dati.zip.contents`" in text
        inner = archive.with_name("dati.zip.contents") / "a.md"
        assert writer.read_header(inner)[0]["source"] == "dati.zip!/a.txt"


@pytest.mark.parametrize("together", [False, True])
def test_second_copy_of_an_earlier_version_is_removed(pair, together):
    a, b, _ = pair
    written_before(b, "report.md", "vecchio")
    written_before(b, "report.txt.md", "vecchio")
    assert len(list(b.parent.iterdir())) == 5
    assert beside(*([a, b] if together else [b]))[-1] == ("report.md", "ok")
    assert sorted(p.name for p in b.parent.iterdir()) == ["report.md", "report.txt"]
    assert bodies(b.parent) == {"report.md": "secondo"}


def test_second_copy_that_the_user_edited_is_kept(pair):
    _, b, _ = pair
    written_before(b, "report.md", "vecchio")
    second = written_before(b, "report.txt.md", "vecchio")
    with second.open("a", encoding="utf-8") as f:
        f.write("mia nota")
    before = {p: data for p, data in content(b.parent).items() if "report.txt." in str(p)}
    assert len(before) == 3
    assert beside(b) == [("report.md", "ok")]
    assert before.items() <= content(b.parent).items()
    assert bodies(b.parent)["report.md"] == "secondo"


def test_second_copy_with_changed_pictures_is_kept(pair):
    _, b, _ = pair
    written_before(b, "report.md", "vecchio")
    second = written_before(b, "report.txt.md", "vecchio")
    (writer.assets_of(second) / "mio.txt").write_text("mio", "utf-8")
    assert beside(b) == [("report.md", "ok")]
    assert second.exists() and (writer.assets_of(second) / "mio.txt").read_text("utf-8") == "mio"


def test_edited_file_of_a_namesake_is_kept(pair):
    a, b, _ = pair
    with written_before(b, "report.md", "vecchio").open("a", encoding="utf-8") as f:
        f.write("mia nota")
    written_before(b, "report.txt.md", "vecchio")
    before = content(b.parent)
    assert beside(a, b) == [("report.md", "ok"), ("report.md", "conflict")]
    assert content(b.parent) == before


def test_file_with_the_tag_of_another_folder_is_kept(pair):
    a, b, _ = pair
    written_before(b, "report.md", "vecchio", label=f"{tagged(a)}.txt")
    before = content(b.parent)
    assert beside(b) == [("report.txt.md", "ok")]
    assert before.items() <= content(b.parent).items()


def test_next_to_the_original_the_header_has_no_folder(tmp_path):
    document(tmp_path, "a.txt", "x")
    convert(tmp_path)
    assert "source_folder" not in (tmp_path / "a.md").read_text("utf-8")


def test_file_made_next_to_its_original_is_kept(pair):
    a, b, _ = pair
    convert(a)
    before = (a.parent / "report.md").read_bytes()
    for force in (False, True):
        assert send(a.parent, b, force=force) == [(f"{tagged(b)}.md", "ok")]
    assert (a.parent / "report.md").read_bytes() == before
    assert statuses(convert(a)) == {"report.txt": "skipped"}
    # The document itself can go on in the same file, now as in a chosen folder.
    a.write_text("primo nuovo", "utf-8")
    assert send(a.parent, a) == [("report.md", "ok")]
    assert bodies(a.parent) == {"report.md": "primo nuovo", f"{tagged(b)}.md": "secondo"}


def test_markdown_source_of_an_earlier_version_is_updated(tmp_path):
    source, out = document(tmp_path / "in", "note.md", "note").resolve(), (tmp_path / "out").resolve()
    send(out, source)
    without_folder(out / "note.md")  # its source has the same name: it is not an original next to it
    source.write_text("note nuove", "utf-8")
    assert send(out, source) == [("note.md", "ok")]


@windows
def test_same_name_with_other_capitals(tmp_path):
    out = (tmp_path / "out").resolve()
    alone = [document(tmp_path / folder, name, folder).resolve() for folder, name in (("A", "DOC1.TXT"), ("B", "doc1.txt"))]
    alone.append(document(tmp_path / "C", "Doc1.txt", "C").resolve())
    names = [send(out, source)[0] for source in alone]
    assert names == [("DOC1.md", "ok"), (f"{tagged(alone[1])}.md", "ok"), (f"{tagged(alone[2])}.md", "ok")]
    assert send(out, *alone) == [(name, "skipped") for name, _ in names]
    # The same with a namesake in each folder, which leads to the long names.
    out = (tmp_path / "out2").resolve()
    first = [alone[0], document(tmp_path / "A", "DOC1.csv", "x").resolve()]
    second = [alone[1], document(tmp_path / "B", "doc1.csv", "x").resolve()]
    done = send(out, *first) + send(out, *second)
    assert done[:2] == [("DOC1.TXT.md", "ok"), ("DOC1.csv.md", "ok")]
    assert done[2:] == [(f"{tagged(second[0])}.txt.md", "ok"), (f"{tagged(second[0])}.csv.md", "ok")]
    assert send(out, *first, *second) == [(name, "skipped") for name, _ in done]


@pytest.mark.parametrize(("taker", "wanted", "namesake"), [("f.2024.html", "f.2024", "f.html"), ("r.v2.log", "r.v2", "r.csv")])
def test_long_name_taken_by_a_document_with_another_name(tmp_path, taker, wanted, namesake):
    out = (tmp_path / "out").resolve()
    other = document(tmp_path / "B", taker, "altro").resolve()
    mine = [document(tmp_path / "A", name, name).resolve() for name in (wanted, namesake)]
    assert send(out, other) == [(f"{wanted}.md", "ok")]
    done = send(out, *mine)
    assert done == [(f"{tagged(mine[0])}.md", "ok"), (f"{namesake.partition('.')[0]}.md", "ok")]
    assert send(out, other, *mine) == [(f"{wanted}.md", "skipped"), *((name, "skipped") for name, _ in done)]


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


def test_old_name_of_two_extensions_is_replaced(logs):
    (log, *others), out, there = logs
    old = written_before(log, "report.txt.md", "vecchio", log.name, out)
    # All together: report.txt waits until its name is free.
    assert {str(o.status) for o in Runner(Options(), workers=4).run([*others, log], out)} == {"ok"}
    assert bodies(there).keys() - {"_index.md"} == {"report.txt.log.md", "report.txt.md", "report.csv.md"}
    assert bodies(there)["report.txt.md"] == "testo txt" and not writer.assets_of(old).exists()
    assert {str(o.status) for o in Runner(Options(), workers=4).run([*others, log], out)} == {"skipped"}


@pytest.mark.parametrize("force", [False, True])
@pytest.mark.parametrize("edited", [False, True])
def test_old_name_of_two_extensions_is_not_taken_by_another_document(logs, edited, force):
    (log, *others), out, there = logs
    old = written_before(log, "report.txt.md", "vecchio", log.name, out)
    if edited:
        old.write_text(old.read_text("utf-8") + "mia nota", "utf-8")
    before = old.read_bytes()
    log.unlink()
    done = {o.source: str(o.status) for o in Runner(Options(force=force), workers=2).run(others, out)}
    assert done == {"report.txt": "conflict", "report.csv": "ok"}
    # Also when it appears during the conversion.
    (job,) = plan(others[:1], out)
    with pytest.raises(ConversionError, match="another document"):
        writer.write(job, Result("nuovo", "test"), "txt", "0", "0", force)
    assert old.read_bytes() == before and writer.assets_of(old).exists()
    # Its own document is back: the old file goes away, if the user did not write in it.
    document(log.parent, log.name, "testo txt.log")
    Runner(Options(), workers=2).run([log], out)
    assert "testo txt.log" in bodies(there)["report.txt.log.md"] and old.exists() == edited


def test_old_file_of_another_folder_is_kept(pair):
    a, b, out = (source.with_name("report.txt.log") for source in pair)
    out = pair[2]
    a.write_text("testo a", "utf-8")
    b.write_text("testo b", "utf-8")
    written_before(a, "report.txt.md", "testo a", a.name, out)  # its header does not say the folder
    pair[0].unlink()
    csv = document(b.parent, "report.csv", "x").resolve()
    assert send(out, b, pair[1], csv) == [("report.txt.log.md", "ok"), ("report.txt.md", "conflict"), ("report.csv.md", "ok")]
    assert "testo a" in bodies(out)["report.txt.md"]
    # Its own document replaces it, also with a tag, and the name is free.
    assert send(out, a) == [(f"report.txt-{tagged(a)[-6:]}.log.md", "ok")]
    assert send(out, b, pair[1]) == [("report.txt.log.md", "skipped"), ("report.txt.md", "ok")]


@pytest.mark.parametrize("sibling", [False, True])
def test_long_name_of_an_unknown_folder_is_not_overwritten(pair, sibling):
    a, b = (source.with_name("report.txt.log") for source in pair[:2])
    out = pair[2]
    a.write_text("testo a", "utf-8")
    b.write_text("testo b", "utf-8")
    if not sibling:
        pair[0].unlink()
    with written_before(a, "report.txt.md", "testo a", a.name, out).open("a", encoding="utf-8") as f:
        f.write("mia nota")
    written_before(b, "report.txt.log.md", "testo b", b.name, out)
    before = content(out)
    assert send(out, a) == [(f"report.txt-{tagged(a)[-6:]}.log.md", "ok")]
    assert before.items() <= content(out).items()
    assert send(out, b, a)[0] == ("report.txt.log.md", "ok")
    assert {state for _, state in send(out, b, a)} == {"skipped"}


def test_old_name_that_could_not_be_removed_goes_in_the_next_run(logs, monkeypatch):
    (log, *others), out, there = logs
    old = written_before(log, "report.txt.md", "vecchio", log.name, out)
    out_of = out or there

    def run():
        done = {}
        for job in sorted(plan([*others, log], out), key=lambda job: bool(job.after)):
            digest = writer.sha256(job.source)
            state = writer.check_existing(job, digest, False)[0]
            if state is None:
                try:
                    state = writer.write(job, Result("nuovo", "test"), "txt", digest, digest)[1]
                except PermissionError:
                    state = "failed"
            done[job.target.relative_to(out_of).as_posix()] = str(state)
        return done

    def locked(*_):
        raise PermissionError

    with monkeypatch.context() as patch:
        patch.setattr(writer, "_drop_old_name", locked)
        assert run()["report.txt.md"] == "conflict"
    assert run() == {"report.txt.log.md": "ok", "report.txt.md": "ok", "report.csv.md": "skipped"}
    assert set(run().values()) == {"skipped"}
    # An old file that has to stay is not a reason to convert again.
    (there / "report.txt.md").unlink()
    with written_before(log, "report.txt.md", "vecchio", log.name, out).open("a", encoding="utf-8") as f:
        f.write("mia nota")
    assert run() == {"report.txt.log.md": "skipped", "report.txt.md": "conflict", "report.csv.md": "skipped"}
    assert old.exists()


@windows
@pytest.mark.parametrize("label", ["Report.txt.log", "tag"])
def test_old_name_with_other_capitals_is_replaced(pair, label):
    b = pair[1]
    log = document(b.parent, "Report.txt.log", "x").resolve()
    label = f"Report.txt-{tagged(b)[-6:]}.log" if label == "tag" else label
    old = written_before(log, "Report.txt.md", "vecchio", label)
    log = log.rename(log.with_name("report.txt.log"))
    document(b.parent, "report.csv", "x")
    assert beside(log) == [("report.txt.log.md", "ok")]
    assert beside(b) == [("report.txt.md", "ok")] and old.read_text("utf-8").endswith("secondo\n")


def test_only_who_needs_the_name_waits(logs):
    (log, *others), out, _ = logs
    json_ = document(log.parent, "report.txt.json", "{}").resolve()
    sources = [*others, json_, log]
    assert not any(job.after for job in plan(sources, out))
    written_before(log, "report.txt.md", "vecchio", log.name, out)
    assert {job.source.name: job.after for job in plan(sources, out) if job.after} == {"report.txt": "report.txt.log"}


def test_old_name_with_a_tag_is_not_taken_by_another_document(pair):
    b = pair[1]
    log = document(b.parent, "report.txt.log", "x").resolve()
    old = written_before(log, "report.txt.md", "vecchio", f"report.txt-{tagged(b)[-6:]}.log")
    document(b.parent, "report.csv", "x")
    assert beside(b) == [("report.txt.md", "conflict")]
    assert beside(log) == [("report.txt.log.md", "ok")]
    assert not old.exists()
    assert beside(b) == [("report.txt.md", "ok")]


def test_name_without_extension_taken_by_another_folder(pair):
    a, b, out = pair
    send(out, a)
    plain = document(b.parent, "report", "senza estensione").resolve()  # it has only one possible name
    assert send(out, plain) == [(f"{tagged(plain)}.md", "ok")]
    assert send(out, a, plain) == [("report.md", "skipped"), (f"{tagged(plain)}.md", "skipped")]


def test_short_name_stays_when_another_folder_took_the_long_one(pair, tmp_path):
    out = pair[2]
    a = document(tmp_path / "Rossi", "report.2024", "primo").resolve()
    assert send(out, a) == [("report.md", "ok")]
    other = document(tmp_path / "Neri", "report.2024.txt", "altro").resolve()
    assert send(out, other) == [("report.2024.md", "ok")]
    document(a.parent, "report.csv", "x")  # two new documents would both get the long name
    a.write_text("primo nuovo", "utf-8")
    assert send(out, a) == [("report.md", "ok")]
    assert bodies(out) == {"report.md": "primo nuovo", "report.2024.md": "altro"}


@windows
def test_folder_written_with_other_capitals_is_the_same(pair):
    a, b, out = pair
    send(out, a, b)
    other = [Path(str(source.parent).upper()) / "REPORT.TXT" for source in (a, b)]
    jobs = plan(other, out)
    assert [writer.check_existing(j, "", False)[1]["source_folder_id"] for j in jobs] == [writer.folder_id(j) for j in jobs]
    assert [j.target.name for j in jobs] == ["report.md", f"{tagged(b)}.md"]


GONE = [("makefile.txt", "makefile"), ("R.csv", "r"), ("notes.txt", "notes"), ("bilancio.2024.txt", "bilancio.2024")]


@pytest.fixture(params=[False, True], ids=["beside", "apart"])
def place(request, tmp_path):
    """The folder of the documents, the chosen folder if there is one, and where the Markdown files go."""
    source, out = (tmp_path / "in").resolve(), (tmp_path / "out").resolve()
    source.mkdir()
    return source, out if request.param else None, out if request.param else source


def run_in(source: Path, out: Path | None, force: bool = False) -> dict[str, str]:
    """One run without the worker processes. Returns the status of each document."""
    done = {}
    for job in sorted(plan([source], out), key=lambda job: bool(job.after)):
        digest = writer.sha256(job.source)
        mark = writer.fingerprint(job, Options(), digest, False)
        state = writer.check_existing(job, mark, force)[0]
        if state is None:
            state = writer.write(job, Result(job.source.read_text("utf-8"), "test"), "txt", digest, mark, force)[1]
        done[job.source.name] = str(state)
    return done


@pytest.mark.parametrize("force", [False, True])
@pytest.mark.parametrize(("gone", "new"), GONE)
def test_document_that_is_gone_is_not_replaced_by_a_similar_name(place, gone, new, force):
    folder, out, there = place
    old = document(folder, gone, "vecchio")
    if new == "bilancio.2024":  # with a namesake it needs its long name, which is the short one of the other
        document(folder, "bilancio.csv", "x")
    run_in(folder, out)
    kept = there / f"{new}.md"
    before = kept.read_bytes()
    old.unlink()
    document(folder, new, "nuovo")
    assert run_in(folder, out, force)[new] == "conflict"
    # Also when it appears during the conversion.
    (job,) = (job for job in plan([folder], out) if job.source.name == new)
    with pytest.raises(ConversionError, match="another document"):
        writer.write(job, Result("nuovo", "test"), "txt", "0", "0", force)
    assert kept.read_bytes() == before
    # Once the user has moved it, the name is free.
    kept.rename(kept.with_name("vecchio.md"))
    assert run_in(folder, out)[new] == "ok"
    assert bodies(there)[f"{new}.md"] == "nuovo" and bodies(there)["vecchio.md"] == "vecchio"


def test_document_with_a_new_name_keeps_its_file(place):
    folder, out, there = place
    old = document(folder, "notes.txt", "testo")
    run_in(folder, out)
    old.rename(folder / "notes")
    assert run_in(folder, out, force=True) == {"notes": "ok"}
    assert bodies(there) == {"notes.md": "testo"}
    assert writer.read_header(there / "notes.md")[0]["source"] == "notes"


def test_similar_names_that_are_both_there_are_converted(place):
    folder, out, there = place
    document(folder, "makefile.txt", "vecchio")
    run_in(folder, out)
    document(folder, "makefile", "nuovo")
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

    pack(makefile_txt="vecchio")
    # The one with the long name goes first and frees the short one.
    assert pack(makefile="nuovo", makefile_txt="vecchio") == {"x.zip": "ok", "makefile": "ok", "makefile.txt": "ok"}
    (there / "x.zip.contents" / "makefile.md").unlink()
    (there / "x.zip.contents" / "makefile.txt.md").unlink()
    pack(makefile_txt="vecchio")
    assert pack(makefile="nuovo")["makefile"] == "conflict"
    assert bodies(there)["x.zip.contents/makefile.md"] == "vecchio"


def test_file_of_an_earlier_version_with_a_tag_is_of_the_same_document(tmp_path):
    source = document(tmp_path, "makefile", "nuovo").resolve()
    written_before(source, "makefile.md", "vecchio", tagged(source))
    assert run_in(source, None) == {"makefile": "ok"}


def archive(folder: Path, text: str) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    inner = io.BytesIO()
    with zipfile.ZipFile(inner, "w") as z:
        z.writestr("nota.txt", f"{text} interno")
    with zipfile.ZipFile(folder / "x.zip", "w") as z:
        z.writestr("sub/nota.txt", text)
        z.writestr("y.zip", inner.getvalue())
    return (folder / "x.zip").resolve()


def test_archives_with_the_same_name_in_two_runs(tmp_path):
    out = tmp_path / "out"
    sources = [archive(tmp_path / name, name) for name in ("Bianchi", "Verdi")]
    names = ["x", tagged(sources[1])]

    def notes():
        return {name: text for name, text in bodies(out).items() if "nota" in name}

    for version in ("", " nuovo"):
        for source in sources:
            archive(source.parent, source.parent.name + version)
            assert set(statuses(convert(source, out)).values()) == {"ok"}
        want = {}
        for source, name in zip(sources, names, strict=True):
            want[f"{name}.zip.contents/sub/nota.md"] = source.parent.name + version
            want[f"{name}.zip.contents/y.zip.contents/nota.md"] = f"{source.parent.name}{version} interno"
        assert notes() == want
        for source in sources:
            assert set(statuses(convert(source, out)).values()) == {"skipped"}
    # Only the Markdown file of the first archive is gone: what it held is not overwritten.
    (out / "x.md").unlink()
    third = archive(tmp_path / "Neri", "Neri")
    convert(third, out)
    assert want.items() <= notes().items()
    assert len(notes()) == 6
    assert not any(name in p.read_text("utf-8").split("\n---\n")[0] for p in out.rglob("*.md") for name in ("Verdi", "Neri"))


def leftover(folder: Path, name: str = ".mdall-0a1b2c3d") -> Path:
    """What a run killed in the middle of the swap leaves: the new text and the old pictures folder."""
    document(folder / name / "old", "appunti.txt", "mio")
    document(folder / name / "assets", "nuovo.txt", "immagine")
    document(folder / name, "md", "testo")
    return folder / name


def snapshot(folder: Path) -> dict[str, bytes | None]:
    return {p.relative_to(folder).as_posix(): p.read_bytes() if p.is_file() else None for p in folder.rglob("*")}


def codes(done) -> dict[str, tuple[str, str | None]]:
    return {name: (str(o.status), o.error_code) for name, o in done.outcomes.items()}


LEFT = ("conflict", "leftover_folder")


def test_folder_left_by_an_interrupted_run_is_not_converted(tmp_path):
    left = [leftover(tmp_path), leftover(tmp_path / "sub" / "giù", ".mdall-ffffffff")]
    document(tmp_path, "ok.txt", "x")
    before = [snapshot(folder) for folder in left]
    done = convert(tmp_path)
    assert codes(done) == {".mdall-0a1b2c3d": LEFT, "sub/giù/.mdall-ffffffff": LEFT, "ok.txt": ("ok", None)}
    assert done.outcomes[".mdall-0a1b2c3d"].output is None
    assert [snapshot(folder) for folder in left] == before


def test_left_folder_given_as_input(tmp_path):
    left = leftover(tmp_path)
    before = snapshot(left)
    assert codes(convert(left)) == {".mdall-0a1b2c3d": LEFT}
    assert codes(convert(left, tmp_path / "out")) == {".mdall-0a1b2c3d": LEFT}
    assert snapshot(left) == before


def test_left_folders_in_the_chosen_folder_are_reported(tmp_path):
    source, out = tmp_path / "in", tmp_path / "out"
    document(source, "a.txt", "x")
    left = [leftover(source), leftover(out), leftover(out / "sub", ".mdall-ffffffff")]
    before = [snapshot(folder) for folder in left]
    done = convert(source, out)
    assert codes(done) == {
        ".mdall-0a1b2c3d": LEFT,
        "out/.mdall-0a1b2c3d": LEFT,
        "out/sub/.mdall-ffffffff": LEFT,
        "a.txt": ("ok", None),
    }
    assert "out/sub/.mdall-ffffffff" in (out / "_index.md").read_text("utf-8")
    assert [snapshot(folder) for folder in left] == before


def test_left_folders_with_the_same_path_are_all_reported(tmp_path):
    copies = [leftover(tmp_path / name / "docs").parent for name in ("x", "y")]
    done = Runner(Options()).run(copies)
    assert [o.error_code for o in done] == ["leftover_folder"] * 2
    assert len({o.source for o in done}) == 2


@pytest.mark.parametrize("out", [".", "md"])
def test_left_folder_is_reported_once_when_input_and_output_overlap(tmp_path, out):
    leftover(tmp_path / "md")
    name = "md/.mdall-0a1b2c3d"
    assert [(j.label, j.target) for j in plan([tmp_path], tmp_path / out)] == [(name, None)]


def test_names_that_only_look_like_a_left_folder(tmp_path):
    names = [".mdall", ".mdall-notes", ".mdall-0a1b2c3", ".mdall-0a1b2c3d4", ".mdall-0a1b2c3g", "x.mdall-0a1b2c3d"]
    for name in names:
        document(tmp_path / name, "a.txt", "x")
    document(tmp_path, ".mdall-ffffffff", "a file, not a folder")
    found = sorted(j.rel for j in plan([tmp_path], None))
    assert found == sorted([".mdall-ffffffff", *(f"{name}/a.txt" for name in names)])
    done = convert(tmp_path)
    assert all(done.outcomes[f"{name}/a.txt"].status == "ok" for name in names)
    assert done.outcomes[".mdall-ffffffff"].error_code != "leftover_folder"


def test_left_folder_in_the_terminal(tmp_path, monkeypatch):
    from typer.testing import CliRunner

    from mdall.cli import app
    from mdall.core import runner

    def unwanted(*_):
        raise AssertionError("a left folder needs no worker and no hash")

    monkeypatch.setattr(runner, "_Worker", unwanted)
    monkeypatch.setattr(writer, "sha256", unwanted)
    leftover(tmp_path)
    plain = CliRunner().invoke(app, ["convert", str(tmp_path)])
    assert plain.exit_code == 3
    assert plain.output.splitlines()[0].startswith("conflict    .mdall-0a1b2c3d  (Left by an interrupted run")
    as_json = CliRunner().invoke(app, ["convert", str(tmp_path), "--json"])
    assert as_json.exit_code == 3
    (found,) = json.loads(as_json.output)["files"]
    assert (found["source"], found["status"], found["error_code"]) == (".mdall-0a1b2c3d", "conflict", "leftover_folder")


def test_left_folder_in_the_window(tmp_path, monkeypatch):
    from mdall.gui.i18n import TEXTS

    monkeypatch.setattr(gui, "settings_file", lambda: tmp_path / "settings.json")
    leftover(tmp_path / "in" / "sub")
    session = gui.Session()
    session.add([str(tmp_path / "in")])
    session.start()
    session._thread.join(60)
    session.refresh()
    (row,) = session.rows.values()
    assert (row["file"], row["status"], row["codes"]) == ("sub/.mdall-0a1b2c3d", "conflict", ["leftover_folder"])
    assert all(TEXTS[language]["leftover_folder"] for language in ("it", "en"))
