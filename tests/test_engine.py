"""Skipping, edited files, names, limits, time-outs."""

import io
import json
import os
import re
import subprocess
import sys
import threading
import time
import zipfile
from pathlib import Path

import pytest
import samples
from conftest import convert
from typer.testing import CliRunner

from mdall import cli
from mdall.core import Options, Outcome, Runner, Status, archives, writer
from mdall.core import runner as runner_module
from mdall.core.archives import safe_name
from mdall.core.models import Result
from mdall.core.runner import plan
from mdall.core.textio import decode


def only(converted):
    (outcome,) = converted.outcomes.values()
    return outcome


def _make_newer(path: Path, than: Path) -> None:
    newer = max(time.time(), than.stat().st_mtime) + 2.0
    os.utime(path, (newer, newer))


def test_second_run_skips_then_follows_changes(tmp_path, app_data):
    source = tmp_path / "a.txt"
    source.write_text("uno", "utf-8")
    target = tmp_path / "a.md"
    assert only(convert(tmp_path)).status == "ok"
    assert not (app_data / "mdall" / "files.db").exists()
    before = target.read_bytes()
    assert only(convert(tmp_path)).status == "skipped"
    assert target.read_bytes() == before
    source.write_text("due", "utf-8")
    _make_newer(source, target)
    assert only(convert(tmp_path)).status == "ok"
    assert "due" in target.read_text("utf-8")
    assert not (app_data / "mdall" / "files.db").exists()


def test_plain_markdown_uses_mtime_and_force(tmp_path):
    source = tmp_path / "a.txt"
    source.write_text("uno", "utf-8")
    convert(tmp_path)
    target = tmp_path / "a.md"
    target.write_text(target.read_text("utf-8") + "\nmia nota", "utf-8")
    # Plain .md is newer than source -> skipped without force.
    assert only(convert(tmp_path)).status == "skipped"
    assert "mia nota" in target.read_text("utf-8")
    # With force -> overwritten in place (never creates a.txt.md).
    done = only(convert(tmp_path, force=True))
    assert done.status == "ok" and done.output == str(target)
    assert target.read_text("utf-8") == "uno\n"
    # When source is newer -> reconverted in place.
    source.write_text("due", "utf-8")
    _make_newer(source, target)
    done = only(convert(tmp_path))
    assert done.status == "ok" and done.output == str(target)
    assert target.read_text("utf-8") == "due\n"


def test_stateless_overwrites_plain_markdown_on_force_and_skips_when_newer(tmp_path):
    source = tmp_path / "a.txt"
    source.write_text("uno", "utf-8")
    target = tmp_path / "a.md"
    target.write_text("di altri", "utf-8")
    _make_newer(target, source)
    assert only(convert(source)).status == "skipped"
    assert target.read_text("utf-8") == "di altri"
    done = only(convert(source, force=True))
    assert done.status == "ok" and done.output == str(target)
    assert target.read_text("utf-8") == "uno\n"


def job_of(source, out=None):
    (job,) = plan([source], out)
    return job


def made(source, text="testo"):
    """Write the file of a document without running a converter."""
    job = job_of(source)
    writer.write(job, Result(text, "test"))
    return job


@pytest.fixture
def doc(tmp_path):
    folder = (tmp_path / "in").resolve()
    folder.mkdir()
    (folder / "doc.txt").write_text("testo", "utf-8")
    return folder / "doc.txt"


def test_markdown_read_by_another_worker_is_still_replaced(doc):
    reader = made(doc).target.open("rb")
    timer = threading.Timer(0.1, reader.close)
    timer.start()
    try:
        assert made(doc, "nuovo").target.read_text("utf-8") == "nuovo\n"
    finally:
        timer.join()


def test_only_the_text_is_written(tmp_path):
    source = tmp_path / "in"
    samples.build(source)
    done = convert(source)
    written = {p for p in source.rglob("*.md")}
    assert written == {Path(o.output) for o in done.outcomes.values() if o.output}
    for path in written:
        text = path.read_text("utf-8")
        assert not text.startswith("---") and not re.search(r"<!--|!\[|sha256|\bmdall\b", text), path
    assert not [p for p in source.rglob("*") if p.suffix == ".assets" or p.name in ("_index.md", "_mdall.json")]


NO_TEXT = ["senza testo.png", "muta.mp4", "archivio.zip"]


@pytest.mark.parametrize("name", NO_TEXT)
def test_without_a_text_there_is_no_file(mixed, name):
    outcome = mixed.outcomes[name]
    assert outcome.output is None and outcome.error is None
    assert not (mixed.source / name).with_suffix(".md").exists()


def test_empty_result_does_not_delete_plain_markdown(doc):
    job = made(doc)
    assert writer.write(job, Result("", "test")) == (None, "ok")
    assert job.target.exists() and job.target.read_text("utf-8") == "testo\n"


def test_no_database_is_created_in_appdata(tmp_path, app_data):
    (tmp_path / "a.txt").write_text("uno", "utf-8")
    assert only(convert(tmp_path)).status == "ok"
    assert not (app_data / "mdall" / "files.db").exists()


def test_folder_of_the_user_with_the_name_of_a_pictures_folder(doc):
    (doc.parent / "doc.assets").mkdir()
    (doc.parent / "doc.assets" / "mia.txt").write_text("mia", "utf-8")
    done = convert(doc.parent)
    assert {n: o.status for n, o in done.outcomes.items()} == {"doc.txt": "ok", "doc.assets/mia.txt": "ok"}
    assert done.path("doc.txt").name == "doc.md" and not done.outcomes["doc.txt"].warnings
    assert len(convert(doc.parent).outcomes) == 2


def test_stale_staging_file_is_ignored(doc):
    (doc.parent / ".mdall-0a1b2c3d").write_text("partial", "utf-8")
    assert [j.source.name for j in plan([doc.parent], None)] == ["doc.txt"]


def test_namesakes_keep_the_extension(tmp_path):
    (tmp_path / "a.txt").write_text("testo", "utf-8")
    convert(tmp_path)
    assert (tmp_path / "a.md").exists()
    (tmp_path / "a.csv").write_text("x;y\n1;2\n", "utf-8")
    # The namesake counts even when only one of the two is converted.
    assert only(convert(tmp_path / "a.csv")).output == str(tmp_path / "a.csv.md")
    convert(tmp_path)
    # Without files.db, plain a.md is kept alongside the new namesake outputs.
    assert {"a.csv", "a.csv.md", "a.txt", "a.txt.md"} <= {p.name for p in tmp_path.iterdir()}
    assert {o.status for o in convert(tmp_path).outcomes.values()} == {"skipped"}


def test_markdown_sources_are_not_converted_beside_originals(tmp_path):
    note = tmp_path / "note.md"
    note.write_text("# Mie note", "utf-8")
    assert plan([tmp_path], None) == []
    other = tmp_path / "altro.txt"
    other.write_text("altro", "utf-8")
    assert [j.source.name for j in plan([tmp_path], None)] == ["altro.txt"]
    assert note.read_text("utf-8") == "# Mie note"


def test_chosen_folder_gets_the_tree_and_nothing_else(tmp_path):
    source, out = tmp_path / "in", tmp_path / "out"
    (source / "sub").mkdir(parents=True)
    (source / "sub" / "a.txt").write_text("uno", "utf-8")
    (source / "b.exe").write_bytes(b"\x00\x01")
    assert convert(source, out).path("sub/a.txt") == out / "sub" / "a.md"
    assert sorted(p.relative_to(out).as_posix() for p in out.rglob("*")) == ["sub", "sub/a.md"]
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


def test_reader_of_the_output_that_closes(tmp_path):
    """mdall convert ... | head -1"""
    for i in range(3):
        (tmp_path / f"{i}.txt").write_text("x", "utf-8")
    command = [sys.executable, "-m", "mdall.cli", "convert", str(tmp_path)]
    run = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    run.stdout.close()
    errors = run.stderr.read()
    assert (run.wait(60), errors) == (0, b"")
    assert len(list(tmp_path.glob("*.md"))) == 3


def test_extracted_files_go_as_soon_as_an_archive_is_given_up(doc, monkeypatch):
    archive = doc.with_name("a.zip")
    with zipfile.ZipFile(archive, "w") as z:
        z.writestr("x.txt", "x")
    left = []

    def stuck(job, folder, check):
        (folder / "x.txt").write_text("x", "utf-8")
        left.append(folder)
        raise runner_module._Stop(Outcome(job.label, Status.FAILED, error_code="timeout"))

    def finished(event, job, outcome):
        if event == "finished":
            left.append(left[0].exists())

    monkeypatch.setattr(runner_module, "expand", stuck)
    Runner(Options(), workers=1).run([archive], on_event=finished)
    assert left[1:] == [False]
