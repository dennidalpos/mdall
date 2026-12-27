"""Skipping, edited files, names, limits, time-outs."""

import hashlib
import io
import json
import os
import sys
import uuid
import zipfile
from pathlib import Path

import pytest
import samples
from conftest import convert
from typer.testing import CliRunner

from mdall import cli
from mdall.core import Options, Runner, archives, writer
from mdall.core.archives import safe_name
from mdall.core.models import ASSET_SCHEME, ConversionError, Result
from mdall.core.runner import plan
from mdall.core.textio import decode
from mdall.core.worker import convert_job


def only(converted):
    (outcome,) = converted.outcomes.values()
    return outcome


def test_second_run_skips_then_follows_changes(tmp_path):
    (tmp_path / "a.txt").write_text("uno", "utf-8")
    target = tmp_path / "a.md"
    assert only(convert(tmp_path)).status == "ok"
    before = target.read_bytes()
    assert only(convert(tmp_path)).status == "skipped"
    assert target.read_bytes() == before
    (tmp_path / "a.txt").write_text("due", "utf-8")
    assert only(convert(tmp_path)).status == "ok"
    assert "due" in target.read_text("utf-8")


def test_edited_and_foreign_files_are_kept(tmp_path):
    (tmp_path / "a.txt").write_text("uno", "utf-8")
    convert(tmp_path)
    target = tmp_path / "a.md"
    target.write_text(target.read_text("utf-8") + "\nmia nota", "utf-8")
    assert only(convert(tmp_path)).status == "skipped"
    (tmp_path / "a.txt").write_text("due", "utf-8")
    assert only(convert(tmp_path)).status == "conflict"
    assert "mia nota" in target.read_text("utf-8")
    assert only(convert(tmp_path, force=True)).status == "ok"
    target.write_text("file di altri", "utf-8")
    assert only(convert(tmp_path, force=True)).output == str(tmp_path / "a.txt.md")
    assert target.read_text("utf-8") == "file di altri"
    (tmp_path / "a.txt.md").write_text("anche questo", "utf-8")
    assert only(convert(tmp_path)).status == "conflict"


def test_foreign_pictures_folder_is_kept(tmp_path):
    source = tmp_path / "in"
    samples.build(source)
    (source / "relazione.assets").mkdir()
    (source / "relazione.assets" / "mia.txt").write_text("mia", "utf-8")
    outcome = only(convert(source / "relazione.docx"))
    assert outcome.output == str(source / "relazione.docx.md")
    assert (source / "relazione.assets" / "mia.txt").read_text("utf-8") == "mia"


def tree(folder):
    return {p.relative_to(folder).as_posix(): p.read_bytes() if p.is_file() else None for p in folder.rglob("*")}


@pytest.mark.parametrize("apart", [False, True])
def test_own_pictures_folder_is_reused(tmp_path, apart):
    source = tmp_path / "in"
    out = tmp_path / "out" if apart else None
    source.mkdir()
    samples.docx(source / "doc.docx")
    folder = out or source
    convert(source, out)
    before = tree(folder / "doc.assets")
    assert "_mdall.json" in before and len(before) == 2
    (folder / "doc.md").unlink()
    # Neither the pictures nor the marker of the orphan folder are inputs.
    assert [j.rel for j in plan([source], out)] == ["doc.docx"]
    done = convert(source, out)
    assert only(done).output == str(folder / "doc.md")
    assert tree(folder / "doc.assets") == before
    (picture,) = set(before) - {"_mdall.json"}
    text = (folder / "doc.md").read_text("utf-8")
    assert f"](doc.assets/{picture})" in text and "_mdall" not in text
    assert not list(folder.glob("doc.docx*.md")) and not (folder / "doc.docx.assets").exists()
    if out:
        assert "_mdall" not in (out / "_index.md").read_text("utf-8")

    # The document lost its picture: the old folder does not stay behind.
    (folder / "doc.md").unlink()
    import docx

    plain = docx.Document()
    plain.add_paragraph("solo testo")
    plain.save(source / "doc.docx")
    assert only(convert(source, out)).output == str(folder / "doc.md")
    assert not (folder / "doc.assets").exists() and not (folder / "doc.docx.md").exists()


def pictured(folder):
    """What is left of a converted document with one picture, after its Markdown file was deleted."""
    folder.mkdir()
    (folder / "doc.txt").write_text("testo", "utf-8")
    (job,) = plan([folder / "doc.txt"], None)
    writer.write(job, Result("testo", "test", assets={"a.png": b"picture"}), "txt", "0", "0")
    job.target.unlink()
    return folder / "doc.assets"


def _damage(assets, how):
    marker = assets / "_mdall.json"
    picture = next(p for p in assets.iterdir() if p != marker)
    if how == "added":
        (assets / "mia.txt").write_text("mia", "utf-8")
    elif how == "subfolder":
        (assets / "mie").mkdir()
    elif how == "changed":
        picture.write_bytes(picture.read_bytes() + b"x")
    elif how == "removed":
        picture.unlink()
    elif how == "no marker":
        marker.unlink()
    elif how == "other source":
        marker.write_text(marker.read_text("utf-8").replace("doc.txt", "doc.pdf"), "utf-8")
    elif how == "outside":
        picture.unlink()
        digest = hashlib.sha256((assets.parent / "doc.txt").read_bytes()).hexdigest()
        marker.write_text(json.dumps({"source": "doc.txt", "files": {"../doc.txt": digest}}), "utf-8")
    else:
        marker.write_bytes(how)


DAMAGE = ["added", "subfolder", "changed", "removed", "no marker", "other source", "outside"]
BAD_MARKERS = [b"", b"\xff", b"[]", b'{"source": "doc.txt"}', b'{"source": "doc.txt", "files": ["a.png"]}', b"[" * 100_000]


@pytest.mark.parametrize("force", [False, True])
@pytest.mark.parametrize("how", [*DAMAGE, *BAD_MARKERS], ids=lambda how: how if isinstance(how, str) else repr(how[:30]))
def test_touched_pictures_folder_is_kept(tmp_path, how, force):
    assets = pictured(tmp_path / "in")
    _damage(assets, how)
    before = tree(assets)
    done = convert(tmp_path / "in" / "doc.txt", force=force)
    assert only(done).output == str(tmp_path / "in" / "doc.txt.md")
    assert tree(assets) == before


def test_intact_pictures_folder_is_replaced(tmp_path):
    assets = pictured(tmp_path / "in")
    assert only(convert(tmp_path / "in" / "doc.txt")).output == str(tmp_path / "in" / "doc.md")
    assert not assets.exists()


def test_folder_changed_while_converting_is_kept(tmp_path):
    assets = pictured(tmp_path / "in")
    (job,) = plan([tmp_path / "in" / "doc.txt"], None)
    (assets / "mia.txt").write_text("mia", "utf-8")
    before = tree(assets)
    with pytest.raises(ConversionError):
        writer.write(job, Result("testo", "test"), "txt", "0", "0")
    assert tree(assets) == before
    assert sorted(p.name for p in assets.parent.iterdir()) == ["doc.assets", "doc.txt"]


def made(source, picture=b"picture"):
    """Write a .txt source as if it held one picture, without running a converter."""
    (job,) = plan([source], None)
    result = Result(f"![p]({ASSET_SCHEME}a.png)", "test", assets={"a.png": picture})
    writer.write(job, result, "txt", "0", "0")
    return job


def two_pairs(folder):
    """doc.txt.md from a time when doc.assets was touched; now doc.assets is intact again."""
    (folder / "doc.txt").write_text("testo", "utf-8")
    made(folder / "doc.txt").target.unlink()
    (folder / "doc.assets" / "mia.txt").write_text("mia", "utf-8")
    assert made(folder / "doc.txt").target.name == "doc.txt.md"
    (folder / "doc.assets" / "mia.txt").unlink()


@pytest.mark.parametrize("how", ["intact", "touched", "used"])
def test_old_name_goes_only_with_an_intact_unused_folder(tmp_path, how):
    two_pairs(tmp_path)
    if how == "touched":
        (tmp_path / "doc.txt.assets" / "nota.txt").write_text("nota", "utf-8")
    if how == "used":
        (tmp_path / "altro.md").write_text("![p](doc.txt.assets/a.png)", "utf-8")
    before = tree(tmp_path / "doc.txt.assets")
    assert made(tmp_path / "doc.txt").target.name == "doc.md"
    if how == "intact":
        assert not (tmp_path / "doc.txt.md").exists() and not (tmp_path / "doc.txt.assets").exists()
    else:
        assert (tmp_path / "doc.txt.md").exists() and tree(tmp_path / "doc.txt.assets") == before


@pytest.mark.parametrize("stem", ["doc", "il mio doc"])
def test_renamed_markdown_keeps_its_pictures(tmp_path, stem):
    (tmp_path / f"{stem}.txt").write_text("testo", "utf-8")
    made(tmp_path / f"{stem}.txt").target.rename(tmp_path / "mio.md")
    if " " in stem:
        assert "il%20mio%20doc.assets" in (tmp_path / "mio.md").read_text("utf-8")
    assert made(tmp_path / f"{stem}.txt", b"new").target.name == f"{stem}.txt.md"
    assert (tmp_path / f"{stem}.assets" / "a.png").read_bytes() == b"picture"


@pytest.mark.parametrize(
    ("failing", "has_markdown"), [(["assets"], False), (["md"], False), (["md"], True), (["md", "old"], True)]
)
def test_failed_swap_keeps_the_old_folder(tmp_path, monkeypatch, failing, has_markdown):
    (tmp_path / "doc.txt").write_text("testo", "utf-8")
    job = made(tmp_path / "doc.txt")
    if not has_markdown:
        job.target.unlink()
    before = tree(tmp_path / "doc.assets")
    real = os.replace

    def replace(source, target):
        if Path(source).name in failing and Path(source).parent.name.startswith(".mdall-"):
            raise PermissionError("locked")
        real(source, target)

    monkeypatch.setattr(os, "replace", replace)
    with pytest.raises(PermissionError):
        writer.write(job, Result("nuovo", "test", assets={"a.png": b"new"}), "txt", "1", "1")
    if "old" in failing:  # it could not go back, so it stays where it was moved
        (stage,) = tmp_path.glob(".mdall-*")
        assert tree(stage / "old") == before
    else:
        assert tree(tmp_path / "doc.assets") == before
        assert not list(tmp_path.glob(".mdall-*"))


def test_file_added_just_before_the_swap_survives(tmp_path, monkeypatch):
    assets = pictured(tmp_path / "in")
    (job,) = plan([tmp_path / "in" / "doc.txt"], None)
    real = os.replace

    def replace(source, target):
        if Path(source) == assets:
            (assets / "mia.txt").write_text("mia", "utf-8")
        real(source, target)

    monkeypatch.setattr(os, "replace", replace)
    with pytest.raises(ConversionError):
        writer.write(job, Result("testo", "test"), "txt", "0", "0")
    assert (assets / "mia.txt").read_text("utf-8") == "mia"
    assert sorted(p.name for p in assets.parent.iterdir()) == ["doc.assets", "doc.txt"]


def test_folder_changed_while_converting_is_a_conflict(tmp_path):
    assets = pictured(tmp_path / "in")
    (job,) = plan([tmp_path / "in" / "doc.txt"], None)
    (assets / "mia.txt").write_text("mia", "utf-8")
    assert convert_job(job, Options(), "0", "0").status == "conflict"


def changed(source, picture, force, out=None):
    """Convert again with another picture, or with none, as the engine does."""
    source.write_text("altro testo", "utf-8")
    (job,) = plan([source], out)
    mark = uuid.uuid4().hex  # as if the document had changed
    state, _ = writer.check_existing(job, mark, force)
    assert state is None, state
    writer.write(job, Result("nuovo", "test", assets={"a.png": picture} if picture else {}), "txt", "1", mark)


@pytest.mark.parametrize("force", [False, True])
@pytest.mark.parametrize("marked", [True, False], ids=["marked", "0.1.0"])
@pytest.mark.parametrize("picture", [b"new", None])
@pytest.mark.parametrize("apart", [False, True])
def test_files_added_to_the_pictures_folder_stay(tmp_path, picture, marked, force, apart):
    source, out = tmp_path / "doc.txt", tmp_path / "out" if apart else None
    source.write_text("testo", "utf-8")
    (job,) = plan([source], out)
    writer.write(job, Result("x", "test", assets={"a.png": b"picture", "b.png": b"other"}), "txt", "0", "0")
    assets = writer.assets_of(job.target)
    (assets / "mia.txt").write_text("mia", "utf-8")
    (assets / "mie" / "sotto").mkdir(parents=True)
    (assets / "mie" / "sotto" / "nota.txt").write_text("nota", "utf-8")
    if not marked:
        (assets / "_mdall.json").unlink()
    for _ in range(3):  # the copies do not pile up
        changed(source, picture, force, out)
        now = {name: data for name, data in tree(assets).items() if data is not None and name != "_mdall.json"}
        want = {"mia.txt": b"mia", "mie/sotto/nota.txt": b"nota"}
        if picture:
            want["a.png"] = b"new"
        if not marked:
            want |= {"a (1).png" if picture else "a.png": b"picture", "b.png": b"other"}
        assert now == want
    assert not list(assets.parent.glob(".mdall-*"))


def test_changed_picture_stays_with_another_name(tmp_path):
    source = tmp_path / "doc.txt"
    source.write_text("testo", "utf-8")
    made(source)
    (tmp_path / "doc.assets" / "a.png").write_bytes(b"mine")
    changed(source, b"picture", False)
    changed(source, b"new", False)
    assert (tmp_path / "doc.assets" / "a.png").read_bytes() == b"new"
    assert (tmp_path / "doc.assets" / "a (1).png").read_bytes() == b"mine"
    assert len(tree(tmp_path / "doc.assets")) == 3


def test_failed_copy_puts_the_pictures_folder_back(tmp_path, monkeypatch):
    source = tmp_path / "doc.txt"
    source.write_text("testo", "utf-8")
    made(source)
    (tmp_path / "doc.assets" / "mia.txt").write_text("mia", "utf-8")
    before = tree(tmp_path)

    def full(*_, **__):
        raise OSError("disk full")

    monkeypatch.setattr(writer.shutil, "copy2", full)
    with pytest.raises(OSError, match="disk full"):
        made(source, b"new")
    assert tree(tmp_path) == before


@pytest.mark.parametrize("force", [False, True])
def test_foreign_markdown_is_never_overwritten(tmp_path, force):
    (tmp_path / "a.txt").write_text("uno", "utf-8")
    for name in ("a.md", "a.txt.md"):
        (tmp_path / name).write_text("di altri", "utf-8")
    before = tree(tmp_path)
    assert only(convert(tmp_path / "a.txt", force=force)).status == "conflict"
    assert tree(tmp_path) == before


def test_foreign_markdown_that_appears_while_converting_is_kept(tmp_path):
    (tmp_path / "a.txt").write_text("uno", "utf-8")
    (job,) = plan([tmp_path / "a.txt"], None)
    (tmp_path / "a.md").write_text("di altri", "utf-8")
    assert convert_job(job, Options(force=True), "0", "0").status == "conflict"
    assert (tmp_path / "a.md").read_text("utf-8") == "di altri"


@pytest.mark.skipif(sys.platform != "win32", reason="junctions are a Windows feature")
@pytest.mark.parametrize("inside", [False, True])
def test_linked_pictures_folder_is_not_replaced(tmp_path, inside):
    import _winapi

    source, elsewhere, assets = tmp_path / "doc.txt", tmp_path / "elsewhere", tmp_path / "doc.assets"
    source.write_text("testo", "utf-8")
    made(source)
    if inside:
        elsewhere.mkdir()
        (elsewhere / "mia.txt").write_text("mia", "utf-8")
    else:
        assets.rename(elsewhere)
    link = assets / "link" if inside else assets
    _winapi.CreateJunction(str(elsewhere), str(link))
    before = tree(elsewhere)
    with pytest.raises(ConversionError):
        made(source, b"new")
    assert link.is_junction() and tree(elsewhere) == before
    assert not list(tmp_path.glob(".mdall-*"))


@pytest.mark.skipif(sys.platform != "win32", reason="junctions are a Windows feature")
def test_junction_as_pictures_folder_is_left_alone(tmp_path):
    import _winapi

    assets = pictured(tmp_path / "in")
    elsewhere = assets.rename(tmp_path / "elsewhere")
    _winapi.CreateJunction(str(elsewhere), str(assets))
    before = tree(elsewhere)
    assert only(convert(tmp_path / "in" / "doc.txt")).output == str(tmp_path / "in" / "doc.txt.md")
    assert assets.is_junction() and tree(elsewhere) == before


def test_marker_inside_an_archive_is_not_converted(tmp_path):
    source = tmp_path / "in"
    source.mkdir()
    with zipfile.ZipFile(source / "a.zip", "w") as z:
        z.writestr("doc.txt", "testo")
        z.writestr("doc.assets/_mdall.json", '{"source": "doc.txt", "files": {}}')
    assert not [name for name in convert(source).outcomes if "_mdall" in name]
    assert not list(source.rglob("_mdall*"))


def test_namesakes_keep_the_extension(tmp_path):
    (tmp_path / "a.txt").write_text("testo", "utf-8")
    convert(tmp_path)
    assert (tmp_path / "a.md").exists()
    (tmp_path / "a.csv").write_text("x;y\n1;2\n", "utf-8")
    # The namesake counts even when only one of the two is converted.
    assert only(convert(tmp_path / "a.csv")).output == str(tmp_path / "a.csv.md")
    convert(tmp_path)
    assert sorted(p.name for p in tmp_path.iterdir()) == ["a.csv", "a.csv.md", "a.txt", "a.txt.md"]
    assert {o.status for o in convert(tmp_path).outcomes.values()} == {"skipped"}


def test_markdown_sources_are_left_alone(tmp_path):
    (tmp_path / "note.md").write_text("# Mie note", "utf-8")
    (tmp_path / "note.txt").write_text("altro", "utf-8")
    assert only(convert(tmp_path)).output == str(tmp_path / "note.txt.md")
    assert (tmp_path / "note.md").read_text("utf-8") == "# Mie note"


def test_chosen_folder_gets_the_tree_and_an_index(tmp_path):
    source, out = tmp_path / "in", tmp_path / "out"
    (source / "sub").mkdir(parents=True)
    (source / "sub" / "a.txt").write_text("uno", "utf-8")
    (source / "b.exe").write_bytes(b"\x00\x01")
    assert convert(source, out).path("sub/a.txt") == out / "sub" / "a.md"
    index = (out / "_index.md").read_text("utf-8")
    assert "[sub/a.md](<sub/a.md>)" in index
    assert "b.exe" in index.split("## Not converted")[1]
    assert sorted(p.name for p in source.rglob("*")) == ["a.txt", "b.exe", "sub"]


def test_ocr_off_is_reported(tmp_path):
    source = tmp_path / "in"
    source.mkdir()
    samples.scanned_pdf(source / "s.pdf")
    done = convert(source, ocr="off")
    assert done.outcomes["s.pdf"].status == "partial"
    assert done.codes("s.pdf") == {"text_not_extracted"}


def test_output_inside_source_is_not_read_again(tmp_path):
    (tmp_path / "a.txt").write_text("x", "utf-8")
    out = tmp_path / "out"
    convert(tmp_path, out)
    assert [j.rel for j in plan([tmp_path], out)] == ["a.txt"]


def test_same_names_do_not_collide(tmp_path):
    files = []
    for folder in ("uno", "due"):
        (tmp_path / folder).mkdir()
        files.append(tmp_path / folder / "a.txt")
        files[-1].write_text(folder, "utf-8")
    assert len({j.rel for j in plan(files, tmp_path / "out")}) == 2


def test_long_paths(tmp_path):
    from mdall.core.resources import long_path

    deep = tmp_path / "in" / ("a" * 90) / ("b" * 90)
    long_path(deep / ("c" * 80)).mkdir(parents=True)
    long_path(deep / ("c" * 80) / "nota.txt").write_text("in fondo", "utf-8")
    done = convert(tmp_path / "in")
    assert only(done).status == "ok", only(done)


def test_timeout_and_cancel(tmp_path, monkeypatch):
    source = tmp_path / "in"
    source.mkdir()
    samples.pdf(source / "a.pdf")
    outcome = only(convert(source, timeout=0.2))
    assert outcome.error_code == "timeout"
    runner = Runner(Options(), workers=1)

    def cancel_once_started(event, job, outcome):
        if event == "started":
            runner.cancel()

    assert [o.status for o in runner.run([source], on_event=cancel_once_started)] == ["cancelled"]


def test_archive_limits(tmp_path, monkeypatch):
    monkeypatch.setattr(archives, "MAX_FILES", 2)
    source = tmp_path / "in"
    source.mkdir()
    with zipfile.ZipFile(source / "a.zip", "w") as z:
        for i in range(4):
            z.writestr(f"{i}.txt", "x")
    done = convert(source)
    assert len(done.outcomes) == 3
    assert done.codes("a.zip") == {"archive_limit"}


def test_false_size_is_refused(tmp_path):
    with pytest.raises(archives.ConversionError):
        archives._copy(io.BytesIO(b"x" * 100), tmp_path / "f", 10)


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("a/b.txt", "a/b.txt"),
        ("../b.txt", None),
        ("/etc/x", None),
        ("C:\\x", None),
        ("a\\..\\..\\x", None),
        ("a/con.txt", "a/_con.txt"),
        ("a/b?.txt ", "a/b_.txt"),
    ],
)
def test_safe_name(name, expected):
    assert safe_name(name) == expected


def test_decode():
    assert decode("è".encode("utf-8-sig")) == ("è", None)
    assert decode("è".encode("utf-16")) == ("è", None)
    assert decode("perché".encode("cp1252")) == ("perché", "cp1252")


def test_cli(tmp_path):
    source = tmp_path / "in"
    source.mkdir()
    (source / "a.txt").write_text("è", "utf-8")
    run = CliRunner().invoke(cli.app, ["convert", str(source), "-o", str(tmp_path / "out"), "--json"])
    assert run.exit_code == 0, run.output
    assert json.loads(run.output)["summary"] == {"ok": 1}
    (source / "b.exe").write_bytes(b"\x00\x01")
    run = CliRunner().invoke(cli.app, ["convert", str(source), "-o", str(tmp_path / "out")])
    assert run.exit_code == cli.EXIT_FAILED
    assert "skipped" in run.output and "unsupported" in run.output
