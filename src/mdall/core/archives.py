"""Open ZIP and TAR files with limits, so a hostile archive cannot fill the disk."""

from __future__ import annotations

import lzma
import re
import tarfile
import zipfile
import zlib
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import IO

from .models import ConversionError, Job, Warn
from .textio import decode
from .writer import MARKER

# What the libraries raise on a damaged archive.
BROKEN = (zipfile.BadZipFile, zlib.error, lzma.LZMAError, EOFError, OSError, NotImplementedError, ValueError)
MAX_DEPTH = 3
MAX_FILES = 10_000
MAX_BYTES = 2 * 1024**3
MAX_RATIO = 200
_CHUNK = 1024 * 1024
_BAD = re.compile(r'[<>:"|?*\x00-\x1f]')
_RESERVED = re.compile(r"^(con|prn|aux|nul|com\d|lpt\d)(\..*)?$", re.I)


def safe_name(name: str) -> str | None:
    """A relative path that stays inside the output folder and is valid on Windows, or None."""
    name = name.replace("\\", "/")
    parts = [p for p in name.split("/") if p not in ("", ".")]
    if not parts or ".." in parts or name.startswith("/") or re.match(r"^[A-Za-z]:", name):
        return None
    clean = [_BAD.sub("_", p).rstrip(" .") or "_" for p in parts]
    return "/".join(f"_{p}" if _RESERVED.match(p) else p for p in clean)


def _seek_in_steps(f: IO[bytes], check: Callable[[], None]) -> None:
    """Call `check` during long jumps forward: in a compressed TAR they decompress all that they pass."""
    seek = f.seek

    def stepped(position: int, whence: int = 0) -> int:
        while whence == 0 and position - (here := f.tell()) > _CHUNK:
            check()
            if seek(here + _CHUNK) <= here:  # the file ends before
                break
        return seek(position, whence)

    f.seek = stepped


def members(path: Path, check: Callable[[], None] = lambda: None) -> Iterator[tuple[str, int, int, object]]:
    """Yield (name, size, packed size, opener) for each regular file."""
    if zipfile.is_zipfile(path):
        with zipfile.ZipFile(path) as z:
            for info in z.infolist():
                check()
                if info.is_dir():
                    continue
                if info.flag_bits & 1:
                    raise ConversionError("password_protected", "The archive is protected by a password")
                yield info.filename, info.file_size, info.compress_size, lambda i=info: z.open(i)
    else:
        try:
            with tarfile.open(path) as t:
                _seek_in_steps(t.fileobj, check)
                for info in t:
                    check()
                    if info.isfile():
                        # Old programs write names in the Windows code page, not in UTF-8.
                        name = decode(info.name.encode("utf-8", "surrogateescape"))[0]
                        yield name, info.size, info.size, lambda i=info: t.extractfile(i)
        except tarfile.TarError as e:
            raise ConversionError("corrupt_file", f"The archive cannot be read: {e}") from e


def _copy(source: IO[bytes], target: Path, limit: int, check: Callable[[], None] = lambda: None) -> int:
    done = 0
    with target.open("wb") as f:
        while chunk := source.read(_CHUNK):
            check()
            done += len(chunk)
            if done > limit:  # the declared size was false
                raise ConversionError("corrupt_file", "The archive expands to more than it declares")
            f.write(chunk)
    return done


def expand(job: Job, folder: Path, check: Callable[[], None] = lambda: None) -> tuple[list[Job], list[Warn]]:
    """Extract the files of an archive and return one job for each.

    `check` is called all along and raises to stop. What it raises must not be an Exception,
    or it could be taken for a damaged archive."""
    jobs: list[Job] = []
    warnings: list[Warn] = []
    taken: set[str] = set()
    total = 0
    try:
        for name, size, packed, opener in members(job.source, check):
            safe = safe_name(name)
            if safe is None:
                warnings.append(Warn("archive_member_skipped", f"Unsafe path in the archive: {name!r}"))
                continue
            if safe.startswith("__MACOSX/") or safe.rsplit("/", 1)[-1] in (".DS_Store", "Thumbs.db", MARKER):
                continue
            if len(jobs) >= MAX_FILES or total + size > MAX_BYTES or (size > 50 * _CHUNK and size > packed * MAX_RATIO):
                warnings.append(Warn("archive_limit", f"Not extracted, over the size or file limits: {name}"))
                if len(jobs) >= MAX_FILES:
                    break
                continue
            if safe.lower() in taken:
                warnings.append(Warn("archive_member_skipped", f"Duplicate name in the archive: {name}"))
                continue
            taken.add(safe.lower())
            # Flat temporary names avoid long paths. Keep the real name for its extension.
            place = folder / str(len(jobs))
            place.mkdir()
            target = place / safe.rsplit("/", 1)[-1][-80:]
            with opener() as source:
                total += _copy(source, target, size, check)
            jobs.append(Job(target, f"{job.rel}.contents/{safe}", f"{job.label}!/{safe}", job.depth + 1))
    except BROKEN as e:
        raise ConversionError("corrupt_file", f"The archive cannot be read: {e}") from e
    check()  # the last read can take long too: do not queue anything then
    return jobs, warnings
