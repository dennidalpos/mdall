"""Write the Markdown files and the index, and tell which ones are up to date."""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import uuid
from collections import Counter
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import quote

import yaml

from .. import __version__
from . import formats
from .models import ASSET_SCHEME, Job, Options, Outcome, Result, Status
from .resources import long_path
from .textio import table

INDEX = "_index.md"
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
    near: dict[Path, Counter[str]] = {}

    def siblings(folder: Path) -> Counter[str]:
        if folder not in near:
            try:
                files = [p for p in long_path(folder).iterdir() if formats.extension_of(p.name) in formats.EXTENSIONS]
            except OSError:
                files = []
            near[folder] = Counter(base_of(p.name).lower() for p in files if not (p.suffix.lower() == ".md" and is_ours(p)))
        return near[folder]

    def taken(short: Path, name: str) -> bool:
        return not _made_from(short, name) if short.exists() else assets_of(short).exists()

    wanted = Counter(str(names(job)[0]).lower() for job in jobs)
    result = []
    for job in jobs:
        short, full = names(job)
        base = base_of(job.name).lower()
        contested = (
            wanted[str(short).lower()] > 1
            or siblings(job.source.parent)[base] > 1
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
    except yaml.YAMLError:
        return None, False
    if not isinstance(header, dict) or "output_sha256" not in header:
        return None, False
    return header, header["output_sha256"] == _seal(text)


def check_existing(job: Job, mark: str, force: bool) -> tuple[Status | None, dict]:
    """None: convert. SKIPPED: up to date. CONFLICT: would overwrite someone's text."""
    target = job.target
    if not target.exists():
        # A folder with the name we need, but no Markdown file of ours, belongs to someone else.
        return (Status.CONFLICT if assets_of(target).exists() else None), {}
    header, untouched = read_header(target)
    if header is None and assets_of(target).exists():
        return Status.CONFLICT, {}
    if force:
        return None, {}
    if header is None:
        return Status.CONFLICT, {}
    if header.get("fingerprint") == mark:
        return Status.SKIPPED, header
    return (None if untouched else Status.CONFLICT), header


def _drop_old_name(job: Job) -> None:
    """The same document may have been written with the other name, when it had no namesake."""
    for path in names(job):
        if path not in (job.target, long_path(job.source)) and _made_from(path, job.name) and read_header(path)[1]:
            path.unlink()
            shutil.rmtree(assets_of(path), ignore_errors=True)


def write(job: Job, result: Result, fmt: str, source_hash: str, mark: str) -> tuple[Path, Status]:
    target = job.target
    target.parent.mkdir(parents=True, exist_ok=True)
    warnings = [*job.warnings, *result.warnings]
    status = Status.PARTIAL if any(w.loss for w in warnings) else Status.OK
    body = result.markdown.replace("\r\n", "\n").replace("\r", "\n").strip()
    assets = assets_of(target)
    original = f"original.{fmt}"
    if original in result.assets and job.folder == job.source.parent:
        del result.assets[original]  # the picture is already there
        body = body.replace(ASSET_SCHEME + original, quote(job.source.name))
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
    try:
        stage.mkdir()
        (stage / "md").write_text(text, "utf-8", newline="\n")
        if result.assets:
            (stage / "assets").mkdir()
            for name, data in result.assets.items():
                (stage / "assets" / name).write_bytes(data)
        if assets.exists():
            os.replace(assets, stage / "old")
        if result.assets:
            os.replace(stage / "assets", assets)
        os.replace(stage / "md", target)
    finally:
        shutil.rmtree(stage, ignore_errors=True)
    _drop_old_name(job)
    return target, status


def write_index(out: Path, outcomes: list[Outcome]) -> Path | None:
    """List every converted file in the folder, plus what this run could not convert."""
    index = out / INDEX
    if index.exists() and read_header(index)[0] is None:
        return None  # someone else's file
    rows: list[list[object]] = [["File", "Title", "Format", "Characters", "Status", "Warnings"]]
    totals = 0
    for path in sorted(long_path(out).rglob("*.md")):
        if path.name == INDEX and path.parent == long_path(out):
            continue
        header, _ = read_header(path)
        if header is None:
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
    out.mkdir(parents=True, exist_ok=True)
    index.write_text(_HASH_LINE.sub(f"output_sha256: {_seal(text)}", text, count=1), "utf-8", newline="\n")
    return index
