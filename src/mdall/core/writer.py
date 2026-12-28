"""Write the Markdown files, which hold only the text, and tell which ones are up to date."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import time
from collections import Counter
from collections.abc import Callable, Iterator
from contextlib import suppress
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote, unquote

import yaml

from .. import __version__
from . import formats, records
from .models import ConversionError, Job, Options, Result, Status
from .records import Record
from .resources import long_path

# Until version 0.1.5 each file began with a header, and its pictures were in a folder beside it. In that folder:
MARKER = "_mdall.json"  # the source name and the hash of every picture
FOLDER_ID = "source_folder_id"  # only with a chosen folder: tells apart documents with the same name
_HASH_LINE = re.compile(r"^output_sha256: .*$", re.M)
_SIDECARS = (".srt", ".vtt")
_TAG = re.compile(r"-[0-9a-f]{6}(?=(\.[^.]*)?$)")  # see _with_tag
STAGE = re.compile(r"\.mdall-[0-9a-f]{8}", re.I)  # the new text before it takes its place. It was a folder, too
_CHUNK = 4 * 1024 * 1024


def sha256(path: Path, check: Callable[[], None] = lambda: None) -> str:
    """`check` is called all along, and raises to stop: a huge file takes a while."""
    digest = hashlib.sha256()
    with long_path(path).open("rb") as f:
        while chunk := f.read(_CHUNK):
            check()
            digest.update(chunk)
    return digest.hexdigest()


def sidecars(source: Path) -> list[Path]:
    """Subtitle files next to a media file: film.srt, film.it.vtt."""
    try:
        siblings = list(source.parent.iterdir())
    except OSError:
        return []
    return sorted(
        p for p in siblings if p.suffix.lower() in _SIDECARS and (p.stem == source.stem or p.stem.startswith(source.stem + "."))
    )


def fingerprint(job: Job, options: Options, source_hash: str, media: bool) -> str:
    parts = [source_hash, __version__, options.key(), *map(str, job.warnings)]
    if media:
        parts += [p.name + sha256(p) for p in sidecars(job.source)]
    return hashlib.sha256("\n".join(parts).encode()).hexdigest()[:16]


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


def assets_of(target: Path) -> Path:
    return target.with_name(target.name[:-3] + ".assets")


def is_own_folder(folder: Path, source: str | None = None) -> bool:
    """A pictures folder with nothing else than what mdall wrote in it, for a source with this name."""
    try:
        root = long_path(folder)
        if root.is_symlink() or root.is_junction():
            return False
        marker = json.loads(long_path(folder / MARKER).read_bytes())
        files = marker["files"]
        if source is not None and marker["source"] != source:
            return False
        entries = {p.name: long_path(p) for p in root.iterdir()}
        if not isinstance(files, dict) or not files or not set(entries) <= {MARKER, *files}:
            return False
        if any(p.is_symlink() or not p.is_file() for p in entries.values()):
            return False
        # Anyone can edit the marker: its names only pick among the files listed in the folder.
        return all(sha256(path) == files[name] for name, path in entries.items() if name != MARKER)
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        return False  # in doubt, it is someone else's


def _patiently(action: Callable[..., Any], *args: Any) -> Any:
    """On Windows a file cannot be replaced while another worker reads it, nor the reverse: wait a moment."""
    for pause in (0.02, 0.05, 0.1, 0.2, 0.4):
        try:
            return action(*args)
        except PermissionError:
            time.sleep(pause)
    return action(*args)


def _mentioned(assets: Path, leaving: Path | None) -> bool:
    """A Markdown file beside the folder, other than `leaving`, uses these pictures: a renamed one, for example."""
    wanted = assets.name.casefold()
    try:
        for path in map(long_path, long_path(assets.parent).iterdir()):
            if path.suffix.lower() not in (".md", ".markdown") or not path.is_file():
                continue
            if leaving and os.path.samefile(path, leaving):
                continue
            text = _patiently(path.read_text, "utf-8").casefold()
            # my report.md links my%20report.assets/, which is not report.assets. Only as mdall writes it:
            # in (report.md, the text "(report.assets/" is a link to the other folder.
            text = text.replace(f"{quote(assets_of(path).name)}/".casefold(), "/")
            if wanted in text or wanted in unquote(text).casefold():
                return True
    except (OSError, UnicodeDecodeError):
        return True  # what cannot be read may use them
    return False


def _may_go(assets: Path, source: str, leaving: Path | None = None) -> bool:
    """mdall may delete this pictures folder: it is intact and no Markdown file that stays uses it."""
    return is_own_folder(assets, source) and not _mentioned(assets, leaving)


def _touched(assets: Path) -> bool:
    """The user added something to this pictures folder, or changed it. Version 0.1.0 left nothing to tell it by."""
    try:
        json.loads(long_path(assets / MARKER).read_bytes())
    except (OSError, ValueError, RecursionError):
        return False
    return not is_own_folder(assets)


def _drop_pictures(job: Job) -> bool:
    """Delete the pictures folders that earlier versions made for this document. False if the one of the target stays."""
    for path in {job.target, *names(job)}:
        if path != job.target and path.exists():
            continue  # that file stays, and may show its pictures
        assets = assets_of(path)
        if os.path.lexists(long_path(assets)) and _may_go(assets, job.name):
            shutil.rmtree(long_path(assets), ignore_errors=True)
    return not os.path.lexists(long_path(assets_of(job.target)))


def is_leftover(path: Path) -> bool:
    """A folder in which an earlier version was preparing its files when it was stopped. It can hold files of the user."""
    return STAGE.fullmatch(path.name) is not None and long_path(path).is_dir()


def is_ours(path: Path) -> bool:
    return read_header(path)[0] is not None


def is_pictures_folder(path: Path) -> bool:
    """A pictures folder of an earlier version, also when the user added something to it."""
    return (
        path.suffix.lower() == ".assets"
        and long_path(path).is_dir()
        and (long_path(path / MARKER).exists() or _is_old(read_header(long_path(path.with_suffix(".md")))[0]))
    )


def folder_id(job: Job) -> str:
    """Stands for the folder of the document without telling its name. Windows ignores the case of a path."""
    return hashlib.sha256(os.path.normcase(job.home).encode("utf-8", "surrogatepass")).hexdigest()[:12]


def _tag(job: Job) -> str:
    """What a name gets when another document has it. Earlier versions made it like this: keep it to find their files."""
    return hashlib.sha256(job.home.encode("utf-8", "surrogatepass")).hexdigest()[:6]


def _with_tag(path: str, job: Job) -> str:
    """report.pdf becomes report-1a2b3c.pdf."""
    head, slash, name = path.rpartition("/")
    return f"{head}{slash}{Path(name).stem}-{_tag(job)}{Path(name).suffix}"


def _tagged(job: Job) -> Job:
    result = replace(job, rel=_with_tag(job.rel, job), label=_with_tag(job.label, job))
    # Next to its source the Markdown file has no tag. In the header it would change with what else is in the run.
    return replace(result, plain=job.label) if result.name == job.name else result


def _from_elsewhere(path: Path, header: dict | None, job: Job) -> bool:
    """The file was made from a document of another folder, whatever the name of the document."""
    if header is None:
        return False
    if FOLDER_ID in header:
        return str(header[FOLDER_ID]) != folder_id(job)
    # Without the folder: made by an earlier version, or next to its original, which is then still there.
    original = long_path(path.parent / Path(str(header.get("source", ""))).name)
    if not job.apart or not original.is_file():
        return False
    with suppress(OSError):  # in doubt, it is another one
        if os.path.samefile(original, long_path(job.source)):
            return False
    return not (original.suffix.lower() == ".md" and is_ours(original))  # out/notes.md, made from notes.md


def _has_old_name(path: Path, header: dict | None, job: Job) -> bool:
    """The file is of another document, report.txt.log, which had the name report.txt.md until version 0.1.3.
    Its text may have no other copy."""
    source = _TAG.sub("", str((header or {}).get("source", "")).rsplit("/", 1)[-1])
    old = _always_long(source) and f"{base_of(source)}.md".lower() == path.name.lower()
    return old and source.lower() != job.name.lower()


def _is_of_a_gone_document(header: dict | None, job: Job) -> bool:
    """The file was made from a document with another name that is not there any more: its text may have no other copy.
    makefile and makefile.txt both want makefile.md, and makefile has no other name."""
    source = str((header or {}).get("source", "")).rsplit("/", 1)[-1]
    written = {source, _TAG.sub("", source)}
    if not source or {name.lower() for name in written} & {job.name.lower(), job.source.name.lower()}:
        return False
    if any(long_path(Path(job.home) / name).is_file() for name in written):
        return False
    return not _same_source(header, job)  # the same content: the user gave the document another name


def _is_from_elsewhere(path: Path, job: Job) -> bool:
    return _from_elsewhere(path, read_header(path)[0], job)


def _whose(path: Path, job: Job) -> str:
    """Compare a Markdown file with a document. Empty if mdall did not make it from a document with this name, else:
    "own", "other" (the document is in another folder) or "unsure" (an earlier version did not write the folder)."""
    header, _ = read_header(path)
    if header is None:
        return ""
    source, name = str(header.get("source", "")).rsplit("/", 1)[-1], job.name
    # In a chosen folder Doc.txt and doc.txt can come from two folders, and want the same file. And an old file
    # of Report.txt.log is still the one of report.txt.log, as for _has_old_name.
    any_case = job.apart or _always_long(name)
    tagged = _with_tag(name, job)
    if not job.apart and (source == tagged or (any_case and source.lower() == tagged.lower())):
        source = name  # earlier versions wrote the tag also next to the source, see _tagged
    if source != name and not (any_case and source.lower() == name.lower()):
        return ""
    if _from_elsewhere(path, header, job):
        return "other"
    # A tag in the name tells the folder too.
    return "own" if FOLDER_ID in header or not job.apart or _tag(job) in job.name else "unsure"


def _tell_apart(jobs: list[Job]) -> list[Job]:
    """Add a tag to the documents whose name belongs to one from another folder, in this run or in an earlier one."""

    def has(job: Job, whose: str) -> bool:
        return job.apart and any(_whose(path, job) == whose for path in names(job))

    def blocked(job: Job) -> bool:
        """The long name, the last resort, belongs to a document with any name: report.2024.txt can have report.2024.md."""
        short, full = names(job)
        return job.apart and _is_from_elsewhere(full, job) and _whose(short, job) != "unsure"

    owners = [has(job, "own") for job in jobs]
    result, taken = list(jobs), set()
    # Who already has a file with the plain name keeps it, or that file would stay behind as a stale copy.
    for i in sorted(range(len(jobs)), key=lambda i: not owners[i]):
        job, tagged = jobs[i], _tagged(jobs[i])
        # The tagged file is used also when the plain name has become free, for the same reason.
        if job.rel.lower() in taken or (not owners[i] and (has(job, "other") or blocked(job) or has(tagged, "own"))):
            result[i] = tagged
        taken.add(result[i].rel.lower())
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
            files = [p.name for p in files if not (p.suffix.lower() == ".md" and is_ours(p))]
            near[folder] = Counter(base_of(name).lower() for name in files), {name.lower() for name in files}
        return near[folder]

    def taken(short: Path, job: Job) -> bool:
        return short.exists() and _whose(short, job) not in ("own", "unsure")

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
        contested = wanted[key] > 1 or bases[base] > 1 or needed or (short != full and key in long_names) or taken(short, job)
        if contested and job.apart and not needed:
            # With documents of many folders, one that has the short name keeps it: the long one may not be free.
            whose = _whose(short, job)
            contested = whose != "own" and not (whose == "unsure" and _is_from_elsewhere(full, job))
        return full if contested else short

    def doubtful(job: Job) -> bool:
        """The long name of report.txt.log is of an unknown folder, probably another: earlier versions used it
        only when the short name was in use, or when report.txt or another report.txt.* was there."""
        short, full = names(job)
        if not _always_long(job.source.name) or _whose(full, job) != "unsure" or _same_source(read_header(full)[0], job):
            return False
        base = base_of(job.source.name).lower()
        bases, files = siblings(job.source.parent)
        return _whose(short, job) == "unsure" or not (base in files or bases[base] > 1)

    result = []
    for job in jobs:
        target = choose(job)
        if job.apart and target == names(job)[1] and (_is_from_elsewhere(target, job) or doubtful(job)):
            job = _tagged(job)
            target = choose(job)
        result.append(replace(job, target=target))
    # When report.txt.log still has report.txt.md, or makefile.txt has makefile.md, converting it frees that name.
    targets = {job.target for job in result}
    waited = [job for job in result if _always_long(job.source.name) or targets & ({*names(job)} - {job.target})]
    freed = {path: job.rel for job in waited for path in _old_files(job)}
    return [replace(job, after=freed.get(job.target, "")) for job in result]


def _seal(text: str) -> str:
    return hashlib.sha256(_HASH_LINE.sub("", text, count=1).encode()).hexdigest()


def _old_header(data: bytes) -> tuple[dict | None, bool]:
    """The header that versions until 0.1.5 wrote in the file, and whether the file is as they left it."""
    try:
        text = data.decode("utf-8").replace("\r\n", "\n")
    except UnicodeDecodeError:
        return None, False
    if not text.startswith("---\n") or (end := text.find("\n---\n", 4)) < 0:
        return None, False
    try:
        header = yaml.safe_load(text[4:end])
    except (yaml.YAMLError, ValueError, OverflowError, RecursionError):  # an impossible date is a ValueError
        return None, False
    if not isinstance(header, dict) or "output_sha256" not in header:
        return None, False
    return header, header["output_sha256"] == _seal(text)


def read_header(path: Path) -> tuple[dict | None, bool]:
    """Return (what is known of the file, untouched). None if mdall did not write it.

    A document without text has no file, but its name is taken: an archive keeps its folder by it."""
    try:
        data = path.read_bytes()
    except FileNotFoundError:
        record = records.get(path)
        return (record.about, True) if record and not record.sha256 else (None, False)
    except OSError:
        return None, False
    record = records.get(path)
    if record is None:
        return _old_header(data)
    digest = hashlib.sha256(data).hexdigest()
    if digest == record.sha256:
        return record.about, True
    if digest == record.before:  # mdall was closed before the new text took its place: do it again
        return record.about | {"fingerprint": ""}, True
    old, untouched = _old_header(data)  # from a backup, or from a PC with an earlier version
    if untouched:
        return old, True
    return (record.about, False) if record.sha256 else (old, False)


def _is_old(header: dict | None) -> bool:
    return "output_sha256" in (header or {})


def check_existing(job: Job, mark: str, force: bool) -> tuple[Status | None, dict]:
    """None: convert. SKIPPED: up to date. CONFLICT: would overwrite someone's text."""
    target = job.target
    if not target.exists():
        # There was no text in it, and there is none now.
        record = None if force else records.get(target)
        same = record and not record.sha256 and record.about.get("fingerprint") == mark
        return (Status.SKIPPED, record.about) if same else (None, {})
    header, untouched = read_header(target)
    # Not even with force: that is for our own files.
    if _why_not_ours(header, job):
        return Status.CONFLICT, {}
    if force:
        return None, {}
    if not untouched or (_is_old(header) and _touched(assets_of(target))):
        # An edited file that is up to date has nothing to lose or to gain.
        return (Status.SKIPPED if header.get("fingerprint") == mark else Status.CONFLICT), header
    if header.get("fingerprint") == mark:
        # The old file was in use when it had to go, or mdall was closed: do it again, as report.txt can need its name.
        if _always_long(job.source.name) and any(_old_files(job, header.get("source_sha256", ""))):
            return None, header
        return Status.SKIPPED, header
    return None, header


def _why_not_ours(header: dict | None, job: Job) -> str:
    """Why the file with the name of the target may not be replaced, or ""."""
    if not (header or {}).get("source"):  # also the list of documents, _index.md, of earlier versions
        return "The Markdown file is not from mdall, so it was kept"
    if _from_elsewhere(job.target, header, job):
        return "The Markdown file is of a document from another folder, so it was kept"
    if _has_old_name(job.target, header, job) or _is_of_a_gone_document(header, job):
        return "The Markdown file is of another document, so it was kept"
    return ""


def _same_source(header: dict | None, job: Job, source_hash: str = "") -> bool:
    try:
        return (header or {}).get("source_sha256") == (source_hash or sha256(job.source))
    except OSError:
        return False


def _old_files(job: Job, source_hash: str = "") -> Iterator[Path]:
    """What was written for this document with a name it does not use any more, if it may go."""
    always_long = _always_long(job.source.name)
    places = [(path, job) for path in names(job)]
    if always_long and job.apart and job.name != job.source.name:  # it had no tag yet
        plain = replace(job, rel=job.rel[: -len(job.name)] + job.source.name)
        places.append((names(plain)[0], plain))
    for path, named in places:
        if path in (job.target, long_path(job.source)):
            continue
        header, untouched = read_header(path)
        whose = _whose(path, named)
        # Of an unknown folder: another report.txt.log can have made it, so the content has to be the same.
        mine = whose == "own" or (whose == "unsure" and always_long and _same_source(header, job, source_hash))
        if not (mine and untouched):
            continue
        written = _TAG.sub("", str(header["source"]).rsplit("/", 1)[-1])
        if written.lower() != named.name.lower():
            written = named.name
        assets = long_path(assets_of(path))
        # The two go together: if the folder has to stay, its Markdown file stays too.
        if os.path.lexists(assets) and not _may_go(assets, written, leaving=path):  # written: with its capitals
            continue
        yield path


def _drop_old_name(job: Job, source_hash: str) -> None:
    """The same document may have been written with the other name, when it had no namesake."""
    for path in list(_old_files(job, source_hash)):
        _patiently(path.unlink, True)
        records.forget(path)
        shutil.rmtree(long_path(assets_of(path)), ignore_errors=True)


def _check_again(job: Job, force: bool) -> tuple[dict | None, str]:
    """Converting can take minutes, and meanwhile the user may have written in the Markdown file.
    Return what is known of the file that will be replaced and, if nobody edited it, its hash."""
    if not job.target.exists():
        return None, ""
    header, untouched = read_header(job.target)
    if why := _why_not_ours(header, job):
        raise ConversionError("conflict", why)
    if not (untouched or force):
        raise ConversionError("conflict", "The Markdown file was edited, so it was kept")
    return header, sha256(job.target) if untouched else ""


def replace_file(target: Path, data: bytes, ready: Callable[[], None] = lambda: None) -> None:
    """Write next to the target, then swap, so a crash never leaves half a file. `ready` can still stop it."""
    # Always the same name: what a crash leaves here is taken over by the next run.
    stage = target.with_name(f".mdall-{hashlib.sha256(target.name.encode('utf-8', 'surrogatepass')).hexdigest()[:8]}")
    try:
        stage.write_bytes(data)
        ready()
        _patiently(os.replace, stage, target)
    finally:
        stage.unlink(missing_ok=True)


def write(job: Job, result: Result, fmt: str, source_hash: str, mark: str, force: bool = False) -> tuple[Path | None, Status]:
    """Write the text and nothing else. Without a text there is no file."""
    target = job.target
    warnings = [*job.warnings, *result.warnings]
    status = Status.PARTIAL if any(w.loss for w in warnings) else Status.OK
    body = result.markdown.replace("\r\n", "\n").replace("\r", "\n").strip()
    data = f"{body}\n".encode() if body else b""
    about = {
        "source": job.plain or job.label,
        **({FOLDER_ID: folder_id(job)} if job.apart else {}),
        "document": f"{job.home}/{job.source.name}",
        "title": result.title or job.name,
        "warnings": [str(w) for w in warnings],
        "converter": f"mdall {__version__} ({result.converter})",
        "converted_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "source_sha256": source_hash,
        "fingerprint": mark,
    }
    old: dict | None = None

    def remember() -> None:
        nonlocal old
        # An edited text can be replaced by the new one, not by nothing.
        old, before = _check_again(job, force and bool(data))
        records.put(target, Record(about, hashlib.sha256(data).hexdigest() if data else "", before))

    if data:
        target.parent.mkdir(parents=True, exist_ok=True)
        replace_file(target, data, remember)
    else:
        remember()
        if target.exists():  # it had a text, or an earlier version wrote only the title
            _patiently(target.unlink)
    if not _drop_pictures(job) and _is_old(old):
        result.warn("old_pictures_kept", f"{assets_of(target).name} was changed or is in use, so it was not deleted")
    _drop_old_name(job, source_hash)
    return target if data else None, status
