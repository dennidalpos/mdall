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
from collections.abc import Callable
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
_HASH_LINE = re.compile(r"^output_sha256: .*$", re.M)
_SIDECARS = (".srt", ".vtt")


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


def is_ours(path: Path) -> bool:
    return read_header(path)[0] is not None


def _made_from(path: Path, name: str) -> bool:
    header, _ = read_header(path)
    return header is not None and str(header.get("source", "")).rsplit("/", 1)[-1] == name


def assign(jobs: list[Job]) -> list[Job]:
    """Choose the names. report.pdf becomes report.md, next to report.docx it becomes report.pdf.md.

    The other files of the source folder count even if they are not converted now, so the
    name does not depend on what else is in the run.
    """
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

    def taken(short: Path, name: str) -> bool:
        return not _made_from(short, name) if short.exists() else _in_the_way(assets_of(short), name)

    wanted = Counter(str(names(job)[0]).lower() for job in jobs)
    long_names = {str(names(job)[1]).lower() for job in jobs}
    result = []
    for job in jobs:
        short, full = names(job)
        base = base_of(job.name).lower()
        bases, files = siblings(job.source.parent)
        contested = (
            wanted[str(short).lower()] > 1
            or bases[base] > 1
            # The short name of report.txt.log is the long name of report.txt.
            or (short != full and (base in files or str(short).lower() in long_names))
            or short.name == INDEX
            or taken(short, job.name)
        )
        result.append(replace(job, target=full if contested else short))
    return result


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


def check_existing(job: Job, mark: str, force: bool) -> tuple[Status | None, dict]:
    """None: convert. SKIPPED: up to date. CONFLICT: would overwrite someone's text."""
    target = job.target
    if not target.exists():
        # A folder with the name we need and no Markdown file is someone else's, unless its marker says otherwise.
        return (Status.CONFLICT if _in_the_way(assets_of(target), job.name) else None), {}
    header, untouched = read_header(target)
    if header is None:  # not even with force: that is for our own files
        return Status.CONFLICT, {}
    if force:
        return None, {}
    if header.get("fingerprint") == mark:
        return Status.SKIPPED, header
    return (None if untouched else Status.CONFLICT), header


def _drop_old_name(job: Job) -> None:
    """The same document may have been written with the other name, when it had no namesake."""
    for path in names(job):
        if path not in (job.target, long_path(job.source)) and _made_from(path, job.name) and read_header(path)[1]:
            assets = long_path(assets_of(path))
            # The two go together: if the folder has to stay, its Markdown file stays too.
            if os.path.lexists(assets) and not _may_go(assets, job.name, leaving=path):
                continue
            _patiently(path.unlink)
            shutil.rmtree(assets, ignore_errors=True)


def _check_again(target: Path, force: bool) -> None:
    """Converting can take minutes, and meanwhile the user may have written in the Markdown file."""
    if not target.exists():
        return
    header, untouched = read_header(target)
    if header is None:
        raise ConversionError("conflict", "The Markdown file is not from mdall, so it was kept")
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
        "source": job.label,
        "title": result.title or job.name,
        "format": fmt,
        "status": status.value,
        **{k: v for k, v in result.metadata.items() if v not in (None, "", [], {})},
        "warnings": [str(w) for w in warnings],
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
        _check_again(target, force)
        if os.path.lexists(assets):
            os.replace(assets, old)  # once moved aside, nothing can slip in before the swap
            if target.exists():
                _keep_added(old, long_path(stage / "assets"), stay)
            elif not _may_go(assets, job.name, now=old):
                raise ConversionError(
                    "conflict", "The pictures folder was changed, is in use or is not from mdall, so it was kept"
                )
            _check_again(target, force)  # copying the user's files can take a while too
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
    _drop_old_name(job)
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
