"""Plan the work and spread it over worker processes."""

from __future__ import annotations

import multiprocessing
import os
import subprocess
import sys
import tempfile
import threading
import time
from collections import deque
from collections.abc import Callable, Iterable
from dataclasses import replace
from pathlib import Path

from . import formats, writer
from .archives import MAX_DEPTH, expand
from .models import ConversionError, Job, Options, Outcome, Status, Warn
from .resources import NO_WINDOW, long_path, plain_path
from .worker import main as worker_main

_IGNORED_DIRS = {".git", ".svn", ".hg", "__pycache__", "node_modules", "$recycle.bin", "system volume information"}
_IGNORED_FILES = {"thumbs.db", "desktop.ini", ".ds_store", writer.MARKER}
_JOBS_PER_WORKER = 100  # restart workers now and then to give memory back

Event = Callable[[str, Job, Outcome | None], None]


def _ignored(name: str) -> bool:
    return name.lower() in _IGNORED_FILES or name.startswith("~$")


def _is_output(path: Path) -> bool:
    """Something mdall wrote: its Markdown files, and the pictures next to them."""
    if path.suffix.lower() == ".assets":
        # When the Markdown file was deleted, the marker inside still tells that the folder is ours.
        return writer.is_ours(long_path(path.with_suffix(".md"))) or writer.is_own_folder(path)
    return path.suffix.lower() == ".md" and writer.is_ours(long_path(path))


def _leftovers(here: Path, dirs: list[str], top: Path, prefix: str) -> list[tuple[Path, str]]:
    """Take out of `dirs`, so that nothing in them is read, the folders that an interrupted run left."""
    left = [here / d for d in dirs if writer.is_leftover(here / d)]
    dirs[:] = [d for d in dirs if here / d not in left]
    return [(folder, prefix + folder.relative_to(top).as_posix()) for folder in left]


def plan(inputs: Iterable[Path], out: Path | None) -> list[Job]:
    """Turn files and folders into jobs. Without `out` each Markdown file goes next to its source."""
    out = out.resolve() if out else None
    inputs = [Path(p).resolve() for p in inputs]
    found: list[tuple[Path, str]] = []
    folders = [p for p in inputs if p.is_dir()]
    for item in inputs:
        if item.is_file():
            if not _is_output(item):
                found.append((item, item.name))
            continue
        if not item.is_dir():
            raise FileNotFoundError(str(item))
        if writer.is_leftover(item):
            found.append((item, item.name))
            continue
        prefix = f"{item.name or item.drive.rstrip(':')}/" if len(folders) > 1 or len(inputs) > 1 else ""

        def unreadable(error: OSError, item: Path = item, prefix: str = prefix) -> None:
            # Opening it as a file fails too, and that puts it among the results.
            folder = Path(error.filename)
            found.append((folder, prefix + folder.relative_to(item.parent if folder == item else item).as_posix()))

        for base, dirs, files in os.walk(item, onerror=unreadable):
            here = Path(base)
            found.extend(_leftovers(here, dirs, item, prefix))
            dirs[:] = sorted(d for d in dirs if d.lower() not in _IGNORED_DIRS and here / d != out and not _is_output(here / d))
            for name in sorted(files):
                # Do not feed our own output back when it is mixed with the sources.
                if _ignored(name) or _is_output(here / name):
                    continue
                # A Markdown file needs no Markdown file next to it.
                if out or not name.lower().endswith((".md", ".markdown")):
                    found.append((here / name, prefix + (here / name).relative_to(item).as_posix()))
    if out:  # it is not among the sources, but an earlier run may have left a folder in it
        for base, dirs, _ in os.walk(out):
            found.extend(_leftovers(Path(base), dirs, out, f"{out.name or out.drive.rstrip(':')}/"))
            dirs[:] = [d for d in dirs if d.lower() not in _IGNORED_DIRS]
    jobs, left, seen = [], [], set()
    for source, rel in found:
        if source in seen:
            continue
        seen.add(source)
        folder = (out / rel).parent if out else source.parent
        job = Job(source, rel, rel, folder=folder, home=plain_path(source.parent), apart=out is not None)
        if not writer.is_leftover(source):
            jobs.append(job)
            continue
        if any(other.rel == rel for other in left):  # in a copy of a folder it has the same name: tell where
            job = replace(job, rel=source.as_posix(), label=source.as_posix())
        left.append(job)
    return writer.assign(jobs) + left  # nothing is written for them, so they need no name


def _inside(child: Job, archive: Job) -> Job:
    """Complete the job of a file found in an archive."""
    parent = Path(child.rel.removeprefix(f"{archive.rel}.contents/")).parent
    return replace(
        child,
        folder=archive.folder / f"{archive.name}.contents" / parent,
        # It was extracted in a temporary folder, which changes every time: the archive does not.
        home=f"{archive.home}/{archive.source.name}/{parent.as_posix()}",
        apart=archive.apart,
        plain=archive.plain and archive.plain + child.label.removeprefix(archive.label),
    )


class _Stop(BaseException):
    """Cancelled or out of time in the main process. Not an Exception, so no library takes it for its own error."""

    def __init__(self, outcome: Outcome) -> None:
        super().__init__()
        self.outcome = outcome


class _Board:
    """The jobs to do. Loading the document parser takes seconds and mostly reads files, so when
    several workers do it together each one takes three times as long. One loads it at a time,
    and the others take other kinds of files in the meantime."""

    def __init__(self) -> None:
        self._changed = threading.Condition()
        self._jobs: deque[Job] = deque()
        self._open: list[str] = []  # the `rel` of the jobs that are not finished
        self._loading = False

    def put(self, jobs: list[Job]) -> None:
        """Together, or one could be taken before the job it has to wait for is here."""
        with self._changed:
            self._jobs.extend(jobs)
            self._open.extend(job.rel for job in jobs)
            self._changed.notify_all()

    def take(self, warm: bool) -> tuple[Job, bool] | None:
        """Wait for a job. Returns (job, whether the parser must be loaded), or None at the end."""
        with self._changed:
            while self._open:
                for i, job in enumerate(self._jobs):
                    loads = not warm and formats.EXTENSIONS.get(formats.extension_of(job.rel)) in ("document", "legacy")
                    if (loads and self._loading) or (job.after and job.after in self._open):
                        continue
                    del self._jobs[i]
                    self._loading = self._loading or loads
                    return job, loads
                self._changed.wait(0.5)
            return None

    def finish(self, job: Job, loaded: bool) -> None:
        with self._changed:
            self._open.remove(job.rel)
            if loaded:
                self._loading = False
            self._changed.notify_all()


class _Worker:
    def __init__(self) -> None:
        context = multiprocessing.get_context("spawn")
        self.conn, child = context.Pipe()
        self.process = context.Process(target=worker_main, args=(child,), daemon=True)
        self.process.start()
        child.close()
        self.jobs = 0
        self.warm = False

    def kill(self) -> None:
        if self.process.is_alive():
            # Also ends the Java or LibreOffice process the worker may have started.
            if sys.platform == "win32":
                subprocess.run(
                    ["taskkill", "/T", "/F", "/PID", str(self.process.pid)],
                    capture_output=True,
                    creationflags=NO_WINDOW,
                    check=False,
                )
            self.process.kill()
        self.process.join(5)
        self.conn.close()

    def stop(self) -> None:
        try:
            self.conn.send(None)
            self.process.join(5)
        except OSError:
            pass
        self.kill()


class Runner:
    def __init__(self, options: Options | None = None, workers: int | None = None) -> None:
        self.options = options or Options()
        self.workers = workers or max(1, min(4, (os.cpu_count() or 2) // 2))
        self._cancel = threading.Event()

    def cancel(self) -> None:
        self._cancel.set()

    def _timed_out(self, label: str, ext: str) -> Outcome:
        message = f"Stopped after {self.options.timeout:.0f} seconds"
        return Outcome(label, Status.FAILED, format=ext, error=message, error_code="timeout")

    def _watch(self, label: str, ext: str) -> Callable[[], None]:
        """For work in this process, which cannot be killed: a function that raises when it is time to stop."""
        end = time.monotonic() + self.options.timeout

        def check() -> None:
            if self._cancel.is_set():
                raise _Stop(Outcome(label, Status.CANCELLED, format=ext))
            if time.monotonic() >= end:
                raise _Stop(self._timed_out(label, ext))

        return check

    def run(self, inputs: Iterable[Path], out: Path | None = None, on_event: Event | None = None) -> list[Outcome]:
        """Convert everything, next to the sources or in the folder `out`.

        `on_event` gets ("queued" | "started" | "finished", job, outcome)
        and can be called from several threads."""
        emit = on_event or (lambda *_: None)
        out = Path(out).resolve() if out else None
        jobs = plan(inputs, out)
        if out:
            out.mkdir(parents=True, exist_ok=True)
        todo = _Board()
        outcomes: dict[str, Outcome] = {}
        for job in jobs:
            emit("queued", job, None)
        todo.put(jobs)
        errors: list[BaseException] = []
        with tempfile.TemporaryDirectory(prefix="mdall-", ignore_cleanup_errors=True) as tmp:

            def loop() -> None:
                worker: _Worker | None = None
                try:
                    while taken := todo.take(worker is not None and worker.warm):
                        job, loads = taken
                        try:
                            if self._cancel.is_set():
                                outcome = Outcome(job.label, Status.CANCELLED)
                            else:
                                emit("started", job, None)
                                outcome, worker = self._one(job, Path(tmp), todo, emit, worker)
                            outcomes[job.rel] = outcome
                            emit("finished", job, outcome)
                        finally:
                            if worker and loads:
                                worker.warm = True
                            todo.finish(job, loads)
                except BaseException as e:
                    errors.append(e)
                    self._cancel.set()
                finally:
                    if worker:
                        worker.stop()

            threads = [threading.Thread(target=loop, daemon=True) for _ in range(self.workers)]
            for t in threads:
                t.start()
            try:
                for t in threads:
                    while t.is_alive():
                        t.join(0.2)
            except KeyboardInterrupt:
                self.cancel()
                for t in threads:
                    t.join(10)
        if errors:
            raise errors[0]
        ordered = [outcomes[rel] for rel in sorted(outcomes)]
        if ordered and out:
            index, problem = out / writer.INDEX, None
            try:
                if writer.write_index(out, ordered) is None:
                    message = f"{writer.INDEX} is not from mdall, so it was kept and the documents are not listed"
                    problem = Outcome(writer.INDEX, Status.CONFLICT, str(index), error=message, error_code="index_not_ours")
            except OSError as e:  # the documents are done: say what is missing, do not fail
                message = f"The index cannot be written: {e.strerror or e}"
                problem = Outcome(writer.INDEX, Status.FAILED, error=message, error_code="index_not_written")
            if problem:
                # A document can be called _index.md too: the window needs another name to keep both rows.
                rel = index.as_posix() if writer.INDEX in outcomes else writer.INDEX
                emit("finished", Job(index, rel, writer.INDEX, folder=out), problem)
                ordered.append(problem)
        return ordered

    def _one(self, job: Job, tmp: Path, todo: _Board, emit: Event, worker: _Worker | None) -> tuple[Outcome, _Worker | None]:
        beside = job.folder == job.source.parent
        job = replace(job, source=long_path(job.source))
        if beside:
            job = replace(job, folder=job.source.parent)
        if writer.is_leftover(job.source):
            message = "Left by an interrupted run: it can hold files of yours, so check it and then delete it"
            return Outcome(job.label, Status.CONFLICT, error=message, error_code="leftover_folder"), worker
        try:
            key, ext = formats.detect(job.source, job.source.name)
            if key == "archive" and job.depth < MAX_DEPTH:
                folder = Path(tempfile.mkdtemp(dir=tmp))
                children, warnings = expand(job, folder, self._watch(job.label, ext))
                job = replace(job, warnings=(*job.warnings, *warnings))
                children = writer.assign([_inside(c, job) for c in children])
                for child in children:
                    emit("queued", child, None)
                todo.put(children)
            elif key == "archive":
                job = replace(job, warnings=(Warn("archive_limit", f"Nested deeper than {MAX_DEPTH} archives, not opened"),))
            source_hash = writer.sha256(job.source)
            mark = writer.fingerprint(job, self.options, source_hash, key == "media")
            state, header = writer.check_existing(job, mark, self.options.force)
        except _Stop as e:
            return e.outcome, worker
        except ConversionError as e:
            status = Status.UNSUPPORTED if e.unsupported else Status.FAILED
            return Outcome(job.label, status, error=str(e), error_code=e.code), worker
        except OSError as e:
            return Outcome(job.label, Status.FAILED, error=e.strerror or str(e), error_code="unreadable"), worker
        except Exception as e:  # a broken file must not stop the others
            message = f"{type(e).__name__}: {' '.join(str(e).split())[:500]}"
            return Outcome(job.label, Status.FAILED, error=message, error_code="conversion_error"), worker
        target = plain_path(job.target)
        if state is Status.SKIPPED:
            warnings = [str(w) for w in header.get("warnings") or []]
            return Outcome(job.label, state, target, str(header.get("title", "")), ext, warnings=warnings), worker
        if state is Status.CONFLICT:
            message = "The Markdown file or its pictures folder was edited or does not come from this document, so it was kept"
            return Outcome(job.label, state, target, format=ext, error=message, error_code="conflict"), worker

        if worker and worker.jobs >= _JOBS_PER_WORKER:
            worker.stop()
            worker = None
        worker = worker or _Worker()
        worker.jobs += 1
        worker.conn.send((job, self.options, source_hash, mark))
        waited = 0.0
        while True:
            try:
                if worker.conn.poll(0.2):
                    return worker.conn.recv(), worker
            except (EOFError, OSError):
                worker.kill()
                return Outcome(
                    job.label, Status.FAILED, format=ext, error="The converter crashed on this file", error_code="crashed"
                ), None
            waited += 0.2
            if self._cancel.is_set():
                worker.kill()
                return Outcome(job.label, Status.CANCELLED, format=ext), None
            if waited >= self.options.timeout:
                worker.kill()
                return self._timed_out(job.label, ext), None
