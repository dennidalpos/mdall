"""Stop, Ctrl+C and the time limit while an archive is being extracted, in the main process."""

import gzip
import io
import tarfile
import zipfile
from types import SimpleNamespace

import pytest

from mdall.core import Options, Runner, archives, runner
from mdall.core.models import ConversionError, Job

FORMATS = ["a.zip", "a.tar", "a.tar.gz", "a.tar.bz2", "a.tar.xz"]


def pack(path, members: dict[str, bytes]):
    if path.suffix == ".zip":
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
            for name, data in members.items():
                z.writestr(name, data)
    else:
        with tarfile.open(path, "w" if path.suffix == ".tar" else f"w:{path.suffix[1:]}") as t:
            for name, data in members.items():
                info = tarfile.TarInfo(name)
                info.size = len(data)
                t.addfile(info, io.BytesIO(data))
    return path


class Enough(BaseException):
    pass


def stop_at(call: int):
    """A check that raises at the given call, and keeps count."""

    def check():
        check.calls += 1
        if check.calls == call:
            raise Enough

    check.calls = 0
    return check


def extract(path, folder, check):
    folder.mkdir()
    return archives.expand(Job(path, path.name, path.name), folder, check)


@pytest.mark.parametrize("name", FORMATS)
def test_stops_between_two_reads_of_a_member(tmp_path, monkeypatch, name):
    monkeypatch.setattr(archives, "_CHUNK", 1000)
    path = pack(tmp_path / name, {"a.txt": bytes(range(256)) * 40, "b.txt": b"b"})
    # One call for the member, then one for each of its 11 reads.
    with pytest.raises(Enough):
        extract(path, tmp_path / "out", stop_at(4))
    written = [p.stat().st_size for p in (tmp_path / "out").rglob("*.txt")]
    assert written == [2000]


@pytest.mark.parametrize("name", FORMATS[1:])
def test_stops_while_passing_over_a_member_that_is_not_extracted(tmp_path, monkeypatch, name):
    monkeypatch.setattr(archives, "_CHUNK", 1000)
    monkeypatch.setattr(archives, "MAX_BYTES", 10)
    path = pack(tmp_path / name, {"big.txt": bytes(100_000), "b.txt": b"b"})
    check = stop_at(0)  # never
    jobs, warnings = extract(path, tmp_path / "all", check)
    assert [j.rel for j in jobs] == [f"{name}.contents/b.txt"]
    assert [w.code for w in warnings] == ["archive_limit"]
    assert check.calls > 90  # nothing is extracted on the way, yet it is looked at
    with pytest.raises(Enough):
        extract(path, tmp_path / "out", stop_at(20))
    assert not list((tmp_path / "out").iterdir())


def test_a_compressed_tar_cut_inside_a_passed_over_member_ends(tmp_path, monkeypatch):
    monkeypatch.setattr(archives, "_CHUNK", 1000)
    monkeypatch.setattr(archives, "MAX_BYTES", 10)
    whole = pack(tmp_path / "a.tar", {"big.txt": bytes(100_000)}).read_bytes()
    path = tmp_path / "a.tar.gz"
    path.write_bytes(gzip.compress(whole[:50_000]))
    with pytest.raises(ConversionError):
        extract(path, tmp_path / "out", stop_at(10_000))  # a limit, should the jumps never end


@pytest.mark.parametrize("name", FORMATS)
def test_extraction_gives_the_files_as_they_are(tmp_path, monkeypatch, name):
    monkeypatch.setattr(archives, "_CHUNK", 1000)
    members = {"sub/a.txt": bytes(range(256)) * 40, "perché.txt": b"", "c.txt": b"c" * 3000}
    jobs, warnings = extract(pack(tmp_path / name, members), tmp_path / "out", stop_at(0))
    assert not warnings
    assert {j.rel.split(".contents/")[1]: j.source.read_bytes() for j in jobs} == members


def interrupted(tmp_path, monkeypatch, trigger, name="a.zip", **options):
    """Convert a folder with an archive and a file, calling `trigger` while the second member is extracted."""
    source = tmp_path / "in"
    source.mkdir()
    pack(source / name, {f"{i}.txt": b"dentro" for i in range(5)})
    (source / "z.txt").write_text("fuori", "utf-8")
    seen, queued, copy = [], [], archives._copy
    job = Runner(Options(**options), workers=1)

    def watched(*args):
        seen.append(args[1])
        if len(seen) == 2:
            trigger(job)
        return copy(*args)

    monkeypatch.setattr(archives, "_copy", watched)
    done = job.run([source], on_event=lambda event, j, _: queued.append(j.label) if event == "queued" else None)
    assert len(seen) == 2  # no further member
    assert sorted(queued) == [name, "z.txt"]  # and none of them is converted
    assert not any(p.exists() for p in seen)
    assert not (source / f"{name}.contents").exists()
    return {o.source: o for o in done}


@pytest.mark.parametrize("name", ["a.zip", "a.tar.gz"])
def test_cancel_during_the_extraction(tmp_path, monkeypatch, name):
    done = interrupted(tmp_path, monkeypatch, Runner.cancel, name)
    assert {n: (o.status, o.error_code) for n, o in done.items()} == {name: ("cancelled", None), "z.txt": ("cancelled", None)}


def test_time_limit_during_the_extraction(tmp_path, monkeypatch):
    now = [0.0]
    # Only the clock of the runner moves, and only when the test says so.
    monkeypatch.setattr(runner, "time", SimpleNamespace(monotonic=lambda: now[0]), raising=False)

    def late(_):
        now[0] += 1000

    done = interrupted(tmp_path, monkeypatch, late, timeout=900)
    archive = done["a.zip"]
    assert (archive.status, archive.error_code, archive.error) == ("failed", "timeout", "Stopped after 900 seconds")
    assert done["z.txt"].status == "ok"


def test_worker_timeout_uses_monotonic_clock(tmp_path, monkeypatch):
    now = [0.0]
    monkeypatch.setattr(runner, "time", SimpleNamespace(monotonic=lambda: now[0]), raising=False)
    calls = {"poll": 0, "kill": 0}

    class FakeConn:
        def send(self, _):
            pass

        def poll(self, _):
            calls["poll"] += 1
            now[0] += 1000
            return False

        def recv(self):
            raise AssertionError("should not receive after timeout")

    class FakeWorker:
        def __init__(self):
            self.conn = FakeConn()
            self.jobs = 0
            self.warm = False

        def kill(self):
            calls["kill"] += 1

        def stop(self):
            pass

    monkeypatch.setattr(runner, "_Worker", FakeWorker)
    source = tmp_path / "doc.txt"
    source.write_text("ciao", "utf-8")
    done = Runner(Options(timeout=900), workers=1).run([source])
    assert len(done) == 1
    assert (done[0].status, done[0].error_code, done[0].error) == ("failed", "timeout", "Stopped after 900 seconds")
    assert calls == {"poll": 1, "kill": 1}
