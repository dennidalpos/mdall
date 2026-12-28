"""Write the Markdown files and the index, and tell which ones are up to date."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import time
import uuid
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
from . import formats
from .models import ASSET_SCHEME, ConversionError, Job, Options, Outcome, Result, Status
from .resources import long_path
from .textio import table

INDEX = "_index.md"
MARKER = "_mdall.json"  # in each pictures folder: the source name and the hash of every picture
FOLDER_ID = "source_folder_id"  # in the header, only in a chosen folder: tells apart documents with the same name
PICTURES = "pictures"  # in the header, only if any: how many this file has in the pictures folder
_HASH_LINE = re.compile(r"^output_sha256: .*$", re.M)
_SIDECARS = (".srt", ".vtt")
_TAG = re.compile(r"-[0-9a-f]{6}(?=(\.[^.]*)?$)")  # see _with_tag
_STAGE = re.compile(r"\.mdall-[0-9a-f]{8}", re.I)  # the name of the folder where `write` prepares its files


def sha256(path: Path) -> str:
    with long_path(path).open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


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
    """A pictures folder that holds exactly what mdall wrote in it, for a source with this name."""
    try:
        root = long_path(folder)
        if root.is_symlink() or root.is_junction():
            return False
        marker = json.loads(long_path(folder / MARKER).read_bytes())
        files = marker["files"]
        if source is not None and marker["source"] != source:
            return False
        entries = {p.name: long_path(p) for p in root.iterdir()}
        if not isinstance(files, dict) or not files or set(entries) != {MARKER, *files}:
            return False
        if any(p.is_symlink() or not p.is_file() for p in entries.values()):
            return False
        # Anyone can edit the marker: its names only pick among the files listed in the folder.
        return all(sha256(entries[name]) == digest for name, digest in files.items())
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


def _may_go(assets: Path, source: str, now: Path | None = None, leaving: Path | None = None) -> bool:
    """mdall may replace or delete the pictures folder `assets`, moved aside to `now` if given:
    it is intact and no Markdown file that stays uses it."""
    return is_own_folder(now or assets, source) and not _mentioned(assets, leaving)


def _in_the_way(assets: Path, source: str) -> bool:
    """Something with the name of the pictures folder that must be kept, when there is no Markdown file."""
    return long_path(assets).exists() and not _may_go(assets, source)


def _is_link(path: Path) -> bool:
    return path.is_symlink() or path.is_junction()


def _listed(folder: Path) -> dict:
    """What the marker says mdall wrote in the folder: the hash of each picture."""
    try:
        return dict(json.loads((folder / MARKER).read_bytes())["files"])
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        return {}


def _choose_names(target: Path, pictures: dict[str, str]) -> tuple[dict[str, str], dict[str, str]]:
    """Return (the name each new picture gets, the old pictures of mdall that stay), given the hashes.

    When another Markdown file uses the folder, all that is there keeps its name and content.
    A new picture then takes the name of an old one with the same content, or a free name."""
    names, assets = {name: name for name in pictures}, long_path(assets_of(target))
    if not target.exists() or not assets.is_dir():
        return names, {}
    found = {p.name: sha256(p) if p.is_file() else "" for p in map(long_path, assets.iterdir()) if p.name != MARKER}
    # Looking into the other files takes time: not needed if nothing would change.
    if found.items() <= pictures.items() or not _mentioned(assets, leaving=target):
        return names, {}
    listed = _listed(assets)
    stay = {name: digest for name, digest in found.items() if listed.get(name) == digest}
    same = {digest: name for name, digest in stay.items()}
    there = {name.casefold() for name in found}
    taken = there | {name.casefold() for name in pictures}
    for name, digest in pictures.items():
        if found.get(name) == digest:
            continue
        if digest not in same:
            free, number = name, 0
            while free.casefold() in (taken if number else there):
                number += 1
                free = f"{Path(name).stem}-{number}{Path(name).suffix}"
            taken.add(free.casefold())
            same[digest] = free
        names[name] = same[digest]
    return names, stay


def _rename_links(body: str, names: dict[str, str]) -> str:
    """Point the links to the pictures that got another name."""
    if all(name == new for name, new in names.items()):
        return body
    longest_first = sorted(names, key=len, reverse=True)  # a.png is also the start of a.png.png
    links = re.compile(re.escape(ASSET_SCHEME) + f"({'|'.join(map(re.escape, longest_first))})")
    return links.sub(lambda m: m[0] if names[m[1]] == m[1] else ASSET_SCHEME + quote(names[m[1]]), body)


def _keep_added(old: Path, new: Path, stay: dict[str, str]) -> None:
    """Copy to `new` what mdall did not write in `old`, files the user added or changed, and the pictures in `stay`.

    Without a marker (folders of version 0.1.0) nobody can tell, so everything is kept.
    Copied, not moved, so that `old` can still go back if the swap fails."""
    if _is_link(old) or not old.is_dir():
        raise ConversionError("conflict", "The pictures folder is a link or a file, so it was kept")
    listed = _listed(old)
    for path in map(long_path, old.iterdir()):
        if path.name == MARKER:
            continue
        if _is_link(path):
            raise ConversionError("conflict", "The pictures folder contains a link, so it was kept")
        target = long_path(new / path.name)
        if path.is_file():
            digest = sha256(path)
            replaced = listed.get(path.name) == digest and path.name not in stay
            if replaced or (target.is_file() and sha256(target) == digest):
                continue
        number = 0
        while os.path.lexists(target):  # the new picture needs the name, as the text links it
            number += 1
            target = long_path(new / f"{path.stem} ({number}){path.suffix}")
        new.mkdir(exist_ok=True)
        if path.is_dir():
            shutil.copytree(path, target, symlinks=True)
        else:
            shutil.copy2(path, target)


def is_leftover(path: Path) -> bool:
    """A folder in which `write` was preparing its files when mdall was stopped. It can hold files of the user."""
    return _STAGE.fullmatch(path.name) is not None and long_path(path).is_dir()


def is_ours(path: Path) -> bool:
    return read_header(path)[0] is not None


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
        return _whose(short, job) not in ("own", "unsure") if short.exists() else _in_the_way(assets_of(short), job.name)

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
        contested = (
            wanted[key] > 1
            or bases[base] > 1
            or needed
            or (short != full and key in long_names)
            or short.name == INDEX
            or taken(short, job)
        )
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


def read_header(path: Path) -> tuple[dict | None, bool]:
    """Return (header, untouched). The header is None if mdall did not write the file."""
    try:
        text = path.read_text("utf-8")
    except (OSError, UnicodeDecodeError):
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


def _lacks_pictures(target: Path, header: dict) -> bool:
    """A picture of this file is gone. The header tells that there are some, as the text can hold what only looks
    like a link, and the marker tells their names. Only existence is checked: a picture the user edited is there."""
    count = header.get(PICTURES)
    if not count:  # none, or a file of an earlier version, which does not tell: it stays as it is
        return False
    assets = long_path(assets_of(target))
    listed = _listed(assets)  # it can list more: pictures kept for another Markdown file
    try:
        with os.scandir(assets) as entries:  # once, as there can be thousands
            there = {entry.name for entry in entries if entry.is_file()}
    except OSError:
        return True
    return len(listed) < count or not listed.keys() <= there


def check_existing(job: Job, mark: str, force: bool) -> tuple[Status | None, dict]:
    """None: convert. SKIPPED: up to date. CONFLICT: would overwrite someone's text."""
    target = job.target
    if not target.exists():
        # A folder with the name we need and no Markdown file is someone else's, unless its marker says otherwise.
        return (Status.CONFLICT if _in_the_way(assets_of(target), job.name) else None), {}
    header, untouched = read_header(target)
    # Not even with force: that is for our own files.
    if (
        header is None
        or _from_elsewhere(target, header, job)
        or _has_old_name(target, header, job)
        or _is_of_a_gone_document(header, job)
    ):
        return Status.CONFLICT, {}
    if force:
        return None, {}
    # Missing pictures are made again, but not at the price of an edited text.
    if header.get("fingerprint") == mark and not (untouched and _lacks_pictures(target, header)):
        # The old file was in use when it had to go, or mdall was closed: do it again, as report.txt can need its name.
        if untouched and _always_long(job.source.name) and any(_old_files(job, header.get("source_sha256", ""))):
            return None, header
        return Status.SKIPPED, header
    return (None if untouched else Status.CONFLICT), header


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
        _patiently(path.unlink)
        shutil.rmtree(long_path(assets_of(path)), ignore_errors=True)


def _check_again(job: Job, force: bool) -> None:
    """Converting can take minutes, and meanwhile the user may have written in the Markdown file."""
    if not job.target.exists():
        return
    header, untouched = read_header(job.target)
    if header is None:
        raise ConversionError("conflict", "The Markdown file is not from mdall, so it was kept")
    if _from_elsewhere(job.target, header, job):
        raise ConversionError("conflict", "The Markdown file is of a document from another folder, so it was kept")
    if _has_old_name(job.target, header, job) or _is_of_a_gone_document(header, job):
        raise ConversionError("conflict", "The Markdown file is of another document, so it was kept")
    if not (untouched or force):
        raise ConversionError("conflict", "The Markdown file was edited during the conversion, so it was kept")


def write(job: Job, result: Result, fmt: str, source_hash: str, mark: str, force: bool = False) -> tuple[Path, Status]:
    target = job.target
    target.parent.mkdir(parents=True, exist_ok=True)
    warnings = [*job.warnings, *result.warnings]
    status = Status.PARTIAL if any(w.loss for w in warnings) else Status.OK
    body = result.markdown.replace("\r\n", "\n").replace("\r", "\n").strip()
    assets = long_path(assets_of(target))
    original = f"original.{fmt}"
    if original in result.assets and job.folder == job.source.parent:
        del result.assets[original]  # the picture is already there
        body = body.replace(ASSET_SCHEME + original, quote(job.source.name))
    hashes = {name: hashlib.sha256(data).hexdigest() for name, data in result.assets.items()}
    names, stay = _choose_names(target, hashes)
    body = _rename_links(body, names)
    body = body.replace(ASSET_SCHEME, quote(assets.name) + "/")
    header = {
        "source": job.plain or job.label,
        **({FOLDER_ID: folder_id(job)} if job.apart else {}),
        "title": result.title or job.name,
        "format": fmt,
        "status": status.value,
        **{k: v for k, v in result.metadata.items() if v not in (None, "", [], {})},
        "warnings": [str(w) for w in warnings],
        **({PICTURES: len({names[name] for name in hashes})} if hashes else {}),  # equal ones can share a name
        "converter": f"mdall {__version__} ({result.converter})",
        "converted_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "source_sha256": source_hash,
        "fingerprint": mark,
        "output_sha256": "",
    }
    text = f"---\n{yaml.safe_dump(header, allow_unicode=True, sort_keys=False, width=10**6)}---\n\n{body}\n"
    seal = _seal(text)
    text = _HASH_LINE.sub(f"output_sha256: {seal}", text, count=1)

    # Write next to the target, then swap, so a crash never leaves half a file.
    stage = target.with_name(f".mdall-{uuid.uuid4().hex[:8]}")
    old = long_path(stage / "old")
    placed = done = False
    try:
        stage.mkdir()
        (stage / "md").write_text(text, "utf-8", newline="\n")
        if result.assets or stay:
            (stage / "assets").mkdir()
            for name, data in result.assets.items():
                long_path(stage / "assets" / names[name]).write_bytes(data)
            # The old pictures that stay are listed too: they go when no other file uses the folder.
            files = stay | {names[name]: digest for name, digest in hashes.items()}
            long_path(stage / "assets" / MARKER).write_text(json.dumps({"source": job.name, "files": files}), "utf-8")
        _check_again(job, force)
        if os.path.lexists(assets):
            os.replace(assets, old)  # once moved aside, nothing can slip in before the swap
            if target.exists():
                _keep_added(old, long_path(stage / "assets"), stay)
            elif not _may_go(assets, job.name, now=old):
                raise ConversionError(
                    "conflict", "The pictures folder was changed, is in use or is not from mdall, so it was kept"
                )
            _check_again(job, force)  # copying the user's files can take a while too
        if (stage / "assets").exists():
            os.replace(stage / "assets", assets)
            placed = True
        _patiently(os.replace, stage / "md", target)
        done = True
    finally:
        if not done and os.path.lexists(old):
            with suppress(OSError):  # what cannot go back stays in the staging folder
                if placed:
                    os.replace(assets, stage / "assets")
                if not os.path.lexists(assets):
                    os.replace(old, assets)
        if done or not os.path.lexists(old):
            shutil.rmtree(stage, ignore_errors=True)
    _drop_old_name(job, source_hash)
    return target, status


def write_index(out: Path, outcomes: list[Outcome]) -> Path | None:
    """List every converted file in the folder, plus what this run could not convert."""
    index = out / INDEX
    edited = False
    if index.exists():
        header, untouched = read_header(index)
        if header is None:
            return None  # someone else's file
        edited = not untouched
    rows: list[list[object]] = [["File", "Title", "Format", "Characters", "Status", "Warnings"]]
    totals = 0
    for path in sorted(long_path(out).rglob("*.md")):
        header, _ = read_header(path)
        if header is None or "source" not in header:  # not a document: an index, or an old copy of it
            continue
        rel = path.relative_to(long_path(out)).as_posix()
        size = len(path.read_text("utf-8"))
        totals += size
        codes = dict.fromkeys(str(w).split(":")[0] for w in header.get("warnings") or [])
        link = f"[{rel}](<{rel}>)"
        rows.append([link, header.get("title"), header.get("format"), size, header.get("status"), ", ".join(codes)])
    body = ["# Index", f"{len(rows) - 1} documents, {totals} characters (about {totals // 4} tokens)."]
    if len(rows) > 1:
        body.append(table(rows))
    bad = [o for o in outcomes if o.status in (Status.FAILED, Status.UNSUPPORTED, Status.CONFLICT)]
    if bad:
        body += [
            "## Not converted in the last run",
            table([["File", "Status", "Reason"]] + [[o.source, o.status.value, o.error or ""] for o in bad]),
        ]
    header = {"title": "Index", "generated_by": f"mdall {__version__}", "output_sha256": ""}
    text = f"---\n{yaml.safe_dump(header, sort_keys=False)}---\n\n" + "\n\n".join(body) + "\n"
    text = text.encode("utf-8", "replace").decode()  # Windows allows file names that are not valid Unicode
    out.mkdir(parents=True, exist_ok=True)
    if edited:  # keep the user's notes
        number = 1
        while os.path.lexists(copy := out / f"{index.stem} ({number}).md"):
            number += 1
        index.rename(copy)
    index.write_text(_HASH_LINE.sub(f"output_sha256: {_seal(text)}", text, count=1), "utf-8", newline="\n")
    return index
