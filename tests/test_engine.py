"""Skipping, edited files, names, limits, time-outs."""

import io
import json
import threading
import zipfile

import pytest
import samples
from conftest import convert
from typer.testing import CliRunner

from mdall import cli
from mdall.core import Options, Runner, archives
from mdall.core.archives import safe_name
from mdall.core.runner import plan
from mdall.core.textio import decode


def only(converted):
    (outcome,) = converted.outcomes.values()
    return outcome


def test_second_run_skips_then_follows_changes(tmp_path):
    source, out = tmp_path / "in", tmp_path / "out"
    source.mkdir()
    (source / "a.txt").write_text("uno", "utf-8")
    assert only(convert(source, out)).status == "ok"
    before = (out / "a.txt.md").read_bytes()
    assert only(convert(source, out)).status == "skipped"
    assert (out / "a.txt.md").read_bytes() == before
    (source / "a.txt").write_text("due", "utf-8")
    assert only(convert(source, out)).status == "ok"
    assert "due" in (out / "a.txt.md").read_text("utf-8")


def test_edited_and_foreign_files_are_kept(tmp_path):
    source, out = tmp_path / "in", tmp_path / "out"
    source.mkdir()
    (source / "a.txt").write_text("uno", "utf-8")
    convert(source, out)
    target = out / "a.txt.md"
    target.write_text(target.read_text("utf-8") + "\nmia nota", "utf-8")
    assert only(convert(source, out)).status == "skipped"
    (source / "a.txt").write_text("due", "utf-8")
    assert only(convert(source, out)).status == "conflict"
    assert "mia nota" in target.read_text("utf-8")
    assert only(convert(source, out, force=True)).status == "ok"
    target.write_text("file di altri", "utf-8")
    assert only(convert(source, out)).status == "conflict"
    assert target.read_text("utf-8") == "file di altri"


def test_ocr_off_is_reported(tmp_path):
    source = tmp_path / "in"
    source.mkdir()
    samples.scanned_pdf(source / "s.pdf")
    done = convert(source, tmp_path / "out", ocr="off")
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
    done = convert(tmp_path / "in", tmp_path / "out")
    assert only(done).status == "ok", only(done)


def test_timeout_and_cancel(tmp_path, monkeypatch):
    source = tmp_path / "in"
    source.mkdir()
    samples.pdf(source / "a.pdf")
    outcome = only(convert(source, tmp_path / "out", timeout=0.2))
    assert outcome.error_code == "timeout"
    runner = Runner(Options(), workers=1)
    threading.Timer(0.5, runner.cancel).start()
    assert [o.status for o in runner.run([source], tmp_path / "out")] == ["cancelled"]


def test_archive_limits(tmp_path, monkeypatch):
    monkeypatch.setattr(archives, "MAX_FILES", 2)
    source = tmp_path / "in"
    source.mkdir()
    with zipfile.ZipFile(source / "a.zip", "w") as z:
        for i in range(4):
            z.writestr(f"{i}.txt", "x")
    done = convert(source, tmp_path / "out")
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
