"""What mdall remembers of the Markdown files it wrote, in the data of the app: the files hold only the text."""

from __future__ import annotations

import json
import os
import sqlite3
from collections.abc import Iterable, Iterator
from contextlib import closing, contextmanager, suppress
from dataclasses import dataclass
from pathlib import Path

from .models import ConversionError
from .resources import data_dir, long_path, plain_path

_TABLE = "CREATE TABLE IF NOT EXISTS files (path BLOB PRIMARY KEY, about TEXT, sha256 TEXT, before TEXT) WITHOUT ROWID"


@dataclass(frozen=True)
class Record:
    about: dict  # the document it was made from, and how the conversion went
    sha256: str  # of the file as mdall wrote it, or "" if there was no text and so there is no file
    before: str  # of the file it replaced: if mdall was closed in between, that one is still there


def _file() -> Path:
    return data_dir() / "files.db"


@contextmanager
def _open() -> Iterator[sqlite3.Connection]:
    _file().parent.mkdir(parents=True, exist_ok=True)
    # Many processes write here. Each waits for its turn.
    with closing(sqlite3.connect(_file(), timeout=30, isolation_level=None)) as db:
        db.execute(_TABLE)
        yield db


def _key(path: Path) -> bytes:
    """Windows ignores the case of a path, and allows names that are not valid Unicode."""
    return os.path.normcase(plain_path(path.absolute())).encode("utf-8", "surrogatepass")


def get(path: Path) -> Record | None:
    if not _file().exists():
        return None
    try:
        with _open() as db:
            row = db.execute("SELECT about, sha256, before FROM files WHERE path = ?", (_key(path),)).fetchone()
        return Record(json.loads(row[0]), row[1], row[2]) if row else None
    except (sqlite3.Error, OSError, ValueError):
        return None  # without its data a file counts as someone else's, and is kept


def put(path: Path, record: Record) -> None:
    row = (_key(path), json.dumps(record.about), record.sha256, record.before)
    for last in (False, True):
        try:
            with _open() as db:
                db.execute("INSERT OR REPLACE INTO files VALUES (?, ?, ?, ?)", row)
            return
        except (sqlite3.Error, OSError) as e:
            # Exactly this class means a damaged file. Its children are other troubles, such as a full disk.
            if last or type(e) is not sqlite3.DatabaseError:
                raise ConversionError("data_not_writable", f"The data of mdall cannot be written in {_file().parent}: {e}") from e
            with suppress(OSError):
                os.replace(_file(), _file().with_suffix(".damaged"))


def forget(*paths: Path) -> None:
    with suppress(sqlite3.Error, OSError), _open() as db:
        db.executemany("DELETE FROM files WHERE path = ?", [(_key(path),) for path in paths])


def _is_there(document: Path) -> bool:
    """The document, or the archive it is in, still exists."""
    for path in (document, *document.parents):
        if long_path(path).exists():
            return long_path(path).is_file()
    return False


def forget_missing(folders: Iterable[Path]) -> None:
    """Drop the data of the files that are gone. Only on the drives of these folders: another one may be unplugged."""
    drives = {_key(Path(folder.absolute().anchor)) for folder in map(Path, map(plain_path, folders))}
    if not _file().exists():
        return
    with suppress(sqlite3.Error, OSError, ValueError):
        with _open() as db:
            rows = db.execute("SELECT path, sha256, about FROM files").fetchall()
        gone = []
        for key, digest, about in rows:
            if not any(key.startswith(drive) for drive in drives):
                continue
            path = Path(key.decode("utf-8", "surrogatepass"))
            # Without a text there is no file to look for, but the document it was looked for in.
            if not (long_path(path).exists() if digest else _is_there(Path(json.loads(about)["document"]))):
                gone.append(path)
        if gone:
            forget(*gone)
