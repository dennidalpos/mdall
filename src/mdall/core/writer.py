"""Write the Markdown files, which hold only the text, and tell which ones are up to date."""

from __future__ import annotations

import hashlib
import os
import re
import time
from collections import Counter
from collections.abc import Callable
from contextlib import suppress
from dataclasses import replace
from pathlib import Path
from typing import Any

from . import formats
from .models import Job, Result, Status
from .resources import long_path

_SIDECARS = (".srt", ".vtt")
STAGE = re.compile(r"\.mdall-[0-9a-f]{8}", re.I)  # temporary staging file before atomic replace


def sidecars(source: Path) -> list[Path]:
    """Subtitle files next to a media file: film.srt, film.it.vtt."""
    try:
        siblings = list(source.parent.iterdir())
    except OSError:
        return []
    return sorted(
        p for p in siblings if p.suffix.lower() in _SIDECARS and (p.stem == source.stem or p.stem.startswith(source.stem + "."))
    )


def names(job: Job) -> tuple[Path, Path]:
    """The two possible names of the Markdown file: report.md and report.pdf.md."""
    return long_path(job.folder / f"{base_of(job.name)}.md"), long_path(job.folder / f"{job.name}.md")


def base_of(name: str) -> str:
    extension = formats.extension_of(name)
    return name[: -len(extension) - 1] or name if extension else name


def _always_long(name: str) -> bool:
    """report.txt.log, also when it is alone: report.txt.md is for report.txt, which can need it later."""
    base = base_of(name)
    return base_of(base) != base and formats.extension_of(base) in formats.EXTENSIONS


def _patiently(action: Callable[..., Any], *args: Any) -> Any:
    """On Windows a file cannot be replaced while another worker reads it, nor the reverse: wait a moment."""
    for pause in (0.02, 0.05, 0.1, 0.2, 0.4):
        try:
            return action(*args)
        except PermissionError:
            time.sleep(pause)
    return action(*args)


def _tag(job: Job) -> str:
    return hashlib.sha256(job.home.encode("utf-8", "surrogatepass")).hexdigest()[:6]


def _with_tag(path: str, job: Job) -> str:
    """report.pdf becomes report-1a2b3c.pdf."""
    head, slash, name = path.rpartition("/")
    return f"{head}{slash}{Path(name).stem}-{_tag(job)}{Path(name).suffix}"


def _tagged(job: Job) -> Job:
    return replace(job, rel=_with_tag(job.rel, job), label=_with_tag(job.label, job))


def source_mtime_ns(job: Job, media: bool = False) -> int:
    """The modification time to compare against an existing plain Markdown file."""
    if job.source_mtime_ns > 0:
        return job.source_mtime_ns
    try:
        mtime = long_path(job.source).stat().st_mtime_ns
    except OSError:
        return 0
    if media:
        for sidecar in sidecars(job.source):
            with suppress(OSError):
                mtime = max(mtime, long_path(sidecar).stat().st_mtime_ns)
    return mtime


def _tell_apart(jobs: list[Job]) -> list[Job]:
    """Add a tag to the documents whose relative path collides with another folder in this run."""
    result: list[Job] = []
    taken: set[str] = set()
    for job in jobs:
        chosen = _tagged(job) if job.rel.lower() in taken else job
        result.append(chosen)
        taken.add(chosen.rel.lower())
    return result


def assign(jobs: list[Job]) -> list[Job]:
    """Choose the names. report.pdf becomes report.md, next to report.docx it becomes report.pdf.md.

    The other files of the source folder count even if they are not converted now, so the
    name does not depend on what else is in the run. report.txt.log always becomes report.txt.log.md.
    """
    jobs = _tell_apart(jobs)
    near: dict[Path, tuple[Counter[str], set[str]]] = {}

    def siblings(folder: Path) -> tuple[Counter[str], set[str]]:
        if folder not in near:
            try:
                files = [p for p in long_path(folder).iterdir() if formats.extension_of(p.name) in formats.EXTENSIONS]
            except OSError:
                files = []
            files = [p.name for p in files if p.suffix.lower() not in (".md", ".markdown")]
            near[folder] = Counter(base_of(name).lower() for name in files), {name.lower() for name in files}
        return near[folder]

    wanted = Counter(str(names(job)[0]).lower() for job in jobs)
    long_names = {str(names(job)[1]).lower() for job in jobs}
    long_here = {(job.home, str(names(job)[1]).lower()) for job in jobs}

    def choose(job: Job) -> Path:
        short, full = names(job)
        if _always_long(job.source.name):  # not job.name, which can have a tag
            return full
        key = str(short).lower()
        base = base_of(job.source.name).lower()
        bases, files = siblings(job.source.parent)
        # The short name of makefile.txt is the only name of makefile, and that of report.2024.txt is the long
        # name of report.2024.
        needed = short != full and (base in files or (job.home, key) in long_here)
        contested = wanted[key] > 1 or bases[base] > 1 or needed or (short != full and key in long_names)
        return full if contested else short

    return [replace(job, target=choose(job)) for job in jobs]


def check_existing(job: Job, force: bool, media: bool = False) -> Status | None:
    """None: convert. SKIPPED: up to date."""
    target = job.target
    if force or not target.exists():
        return None
    try:
        target_mtime = target.stat().st_mtime_ns
    except OSError:
        return None
    src_mtime = source_mtime_ns(job, media)
    if src_mtime > 0 and target_mtime >= src_mtime:
        return Status.SKIPPED
    return None


def replace_file(target: Path, data: bytes) -> None:
    """Write next to the target, then swap, so a crash never leaves half a file."""
    # Always the same name: what a crash leaves here is taken over by the next run.
    stage = target.with_name(f".mdall-{hashlib.sha256(target.name.encode('utf-8', 'surrogatepass')).hexdigest()[:8]}")
    try:
        stage.write_bytes(data)
        _patiently(os.replace, stage, target)
    finally:
        stage.unlink(missing_ok=True)


def write(job: Job, result: Result, media: bool = False) -> tuple[Path | None, Status]:
    """Write the text and nothing else. Without a text there is no file."""
    target = job.target
    warnings = [*job.warnings, *result.warnings]
    status = Status.PARTIAL if any(w.loss for w in warnings) else Status.OK
    body = result.markdown.replace("\r\n", "\n").replace("\r", "\n").strip()
    data = f"{body}\n".encode() if body else b""
    if data:
        target.parent.mkdir(parents=True, exist_ok=True)
        replace_file(target, data)
        src_mtime = source_mtime_ns(job, media)
        if src_mtime > 0:
            with suppress(OSError):
                if target.stat().st_mtime_ns < src_mtime:
                    os.utime(target, ns=(src_mtime, src_mtime))
    return target if data else None, status
