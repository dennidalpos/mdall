"""The window's logic, texts and server guard. The widgets are tried by hand."""

import asyncio
import codecs
import time

import pytest

from mdall.core.models import LOSS
from mdall.core.textio import decode
from mdall.gui import session as module
from mdall.gui.guard import LocalOnly
from mdall.gui.i18n import TEXTS
from mdall.gui.session import Session, TextFile


@pytest.fixture
def session(tmp_path, monkeypatch):
    monkeypatch.setattr(module, "settings_file", lambda: tmp_path / "settings.json")
    return Session()


def finish(s: Session) -> None:
    limit = time.time() + 60
    while s.running and time.time() < limit:
        time.sleep(0.05)
    s.refresh()
    assert not s.running


def test_texts_match():
    assert TEXTS["it"].keys() == TEXTS["en"].keys()
    assert LOSS.keys() <= TEXTS["it"].keys()


def test_convert_and_report(session, tmp_path):
    (tmp_path / "a.txt").write_text("ciao", "utf-8")
    (tmp_path / "b.exe").write_bytes(b"\x00\x01")
    session.add([str(tmp_path / "a.txt"), str(tmp_path / "b.exe"), str(tmp_path / "a.txt"), str(tmp_path / "no")])
    assert len(session.sources) == 2
    session.start()
    finish(session)
    assert session.count == {"ok": 1, "unsupported": 1}
    assert session.rows["b.exe"]["codes"] == ["unsupported_format"]
    assert session.finished == 2
    assert session.rows["a.txt"]["output"] == str(tmp_path / "a.md")
    assert session.folder == tmp_path


def test_force_lasts_one_run(session, tmp_path):
    (tmp_path / "a.txt").write_text("uno", "utf-8")
    session.add([str(tmp_path / "a.txt")])
    session.start()
    finish(session)
    edited = (tmp_path / "a.md").read_text("utf-8") + "\nmia nota\n"
    (tmp_path / "a.md").write_text(edited, "utf-8")
    session.force = True
    session.start()
    finish(session)
    assert session.count == {"ok": 1}
    assert session.force is False
    (tmp_path / "a.txt").write_text("due", "utf-8")
    (tmp_path / "a.md").write_text(edited, "utf-8")
    session.start()
    finish(session)
    assert session.count == {"conflict": 1}
    assert (tmp_path / "a.md").read_text("utf-8") == edited


@pytest.mark.parametrize("encoding", ["utf-8", "utf-8-sig", "cp1252", "utf-16"])
def test_text_is_saved_with_its_encoding_and_line_ends(tmp_path, encoding):
    path = tmp_path / "note.md"
    path.write_bytes("Attività\r\nPerché no".encode(encoding))
    file = TextFile.open(path)
    assert file.text == "Attività\nPerché no" and not file.lossy
    file.save(file.text + "\nè così")
    assert path.read_bytes() == "Attività\r\nPerché no\r\nè così".encode(encoding)
    assert [p.name for p in tmp_path.iterdir()] == ["note.md"]
    with pytest.raises(OSError):
        TextFile.open(tmp_path / "no.md")


def test_character_that_the_encoding_does_not_have(tmp_path):
    path = tmp_path / "note.md"
    path.write_bytes("Perché no".encode("cp1252"))
    TextFile.open(path).save("Perché 日本 😀")
    assert path.read_text("utf-8") == "Perché 日本 😀"


@pytest.mark.parametrize(
    ("bom", "encoding"),
    [
        (codecs.BOM_UTF16_BE, "utf-16-be"),
        (codecs.BOM_UTF32_BE, "utf-32-be"),
        (codecs.BOM_UTF32_LE, "utf-32-le"),
    ],
)
def test_bom_endianness_is_preserved(tmp_path, bom, encoding):
    path = tmp_path / "note.md"
    path.write_bytes(bom + "Attività\r\nPerché no".encode(encoding))
    file = TextFile.open(path)
    assert file.encoding == encoding and not file.lossy
    file.save(file.text + "\nè così")
    assert path.read_bytes() == bom + "Attività\r\nPerché no\r\nè così".encode(encoding)


@pytest.mark.parametrize(
    ("raw", "expected_notice"),
    [
        (codecs.BOM_UTF8 + b"ciao\xff", "utf-8-sig with replacements"),
        (codecs.BOM_UTF16_BE + b"\xd8\x00", "utf-16-be with replacements"),
    ],
)
def test_corrupt_bom_file_is_lossy_and_read_only(tmp_path, raw, expected_notice):
    text, guessed = decode(raw)
    assert "\ufffd" in text and guessed == expected_notice
    path = tmp_path / "corrupt.md"
    path.write_bytes(raw)
    file = TextFile.open(path)
    assert file.lossy and "\ufffd" in file.text
    with pytest.raises(ValueError):
        file.save("altro")
    assert path.read_bytes() == raw


def test_file_changed_by_another_program_is_noticed(tmp_path):
    path = tmp_path / "note.md"
    path.write_text("uno", "utf-8")
    file = TextFile.open(path)
    assert not file.changed_outside()
    path.write_text("due", "utf-8")
    assert file.changed_outside()
    file.save("tre")
    assert not file.changed_outside() and path.read_text("utf-8") == "tre"
    path.unlink()
    assert file.changed_outside()


def test_text_saved_in_the_window_is_not_overwritten(session, tmp_path):
    source = tmp_path / "a.txt"
    source.write_text("uno", "utf-8")
    session.add([str(source)])
    session.start()
    finish(session)
    TextFile.open(session.rows["a.txt"]["output"]).save("uno, corretto\n")
    for change, status in ((None, "skipped"), ("due", "conflict")):
        if change:
            source.write_text(change, "utf-8")
        session.start()
        finish(session)
        assert session.count == {status: 1}
    assert (tmp_path / "a.md").read_text("utf-8") == "uno, corretto\n"


def test_missing_source_and_empty_folder(session, tmp_path):
    (tmp_path / "a.txt").write_text("x", "utf-8")
    session.add([str(tmp_path / "a.txt")])
    (tmp_path / "a.txt").unlink()
    session.start()
    assert session.error[0] == "missing"
    session.sources = [tmp_path / "vuota"]
    session.sources[0].mkdir()
    session.start()
    finish(session)
    assert session.error[0] == "nothing"


def test_settings_survive(session, tmp_path):
    assert session.output is None
    session.language, session.ocr, session.output = "en", False, tmp_path / "out"
    session.save()
    again = Session()
    assert (again.language, again.ocr, again.output) == ("en", False, tmp_path / "out")


@pytest.mark.parametrize(
    ("headers", "allowed"),
    [
        ({"host": "127.0.0.1:8000"}, True),
        ({"host": "127.0.0.1:8000", "origin": "http://127.0.0.1:8000"}, True),
        ({"host": "evil.example:8000"}, False),
        ({"host": "127.0.0.1:8000", "origin": "https://evil.example"}, False),
        ({"host": "127.0.0.1:8000", "origin": "null"}, False),
        ({}, False),
    ],
)
def test_guard(headers, allowed):
    reached, sent = [], []

    async def inner(scope, receive, send):
        reached.append(scope)

    async def send(message):
        sent.append(message)

    scope = {"type": "http", "headers": [(k.encode(), v.encode()) for k, v in headers.items()]}
    asyncio.run(LocalOnly(inner)(scope, None, send))
    assert bool(reached) is allowed
    assert allowed or sent[0]["status"] == 403


def test_session_supports_long_paths(session, tmp_path):
    from mdall.core.resources import long_path

    deep = tmp_path
    while len(str(deep)) < 260:
        deep = deep / ("segmento_" * 5)
    source = deep / "nota.txt"
    long_path(deep).mkdir(parents=True, exist_ok=True)
    long_path(source).write_text("contenuto lungo", "utf-8")
    out = deep / "uscita"
    assert len(str(source)) > 260

    session.add([str(source)])
    assert session.sources == [source]
    session.output = out
    session.start()
    finish(session)
    assert session.count == {"ok": 1}
    assert long_path(out / "nota.md").read_text("utf-8") == "contenuto lungo\n"


def test_open_row_ignores_missing_id(monkeypatch):
    from mdall.gui import app

    opened = []
    monkeypatch.setattr(app, "preview", opened.append)
    app.session.rows.clear()
    app.open_row("stale-row-id")
    assert opened == []


def test_open_path_handles_long_and_missing_paths(tmp_path, monkeypatch):
    from mdall.core.resources import long_path
    from mdall.gui import app

    deep = tmp_path
    while len(str(deep)) < 260:
        deep = deep / ("cartella_" * 5)
    target = deep / "documento.md"
    long_path(deep).mkdir(parents=True, exist_ok=True)
    long_path(target).write_text("ok", "utf-8")

    calls, notices = [], []
    monkeypatch.setattr(app.ui, "notify", lambda message, **kwargs: notices.append((message, kwargs.get("type"))))

    def startfile_ok(path):
        calls.append(path)

    monkeypatch.setattr(app.os, "startfile", startfile_ok, raising=False)
    app.open_path(str(target))
    assert calls == [str(target)] and notices == []

    calls.clear()

    def startfile_fallback(path):
        calls.append(path)
        if len(calls) == 1:
            raise OSError("path too long")

    monkeypatch.setattr(app.os, "startfile", startfile_fallback, raising=False)
    app.open_path(str(target))
    assert calls == [str(target), str(long_path(target))] and notices == []

    calls.clear()
    app.open_path(str(deep / "manca.md"))
    assert calls == [] and len(notices) == 1 and notices[0][1] == "warning"
