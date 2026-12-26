"""Write the Markdown files and the index, and tell which ones are up to date."""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import uuid
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import quote

import yaml

from .. import __version__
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


def target_of(out: Path, job: Job) -> Path:
    return long_path(out / (job.rel + ".md"))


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


def check_existing(out: Path, job: Job, mark: str, force: bool) -> tuple[Status | None, dict]:
    """None: convert. SKIPPED: up to date. CONFLICT: would overwrite someone's text."""
    target = target_of(out, job)
    if force or not target.exists():
        return None, {}
    header, untouched = read_header(target)
    if header is None:
        return Status.CONFLICT, {}
    if header.get("fingerprint") == mark:
        return Status.SKIPPED, header
    return (None if untouched else Status.CONFLICT), header


def write(out: Path, job: Job, result: Result, fmt: str, source_hash: str, mark: str) -> tuple[Path, Status]:
    target = target_of(out, job)
    target.parent.mkdir(parents=True, exist_ok=True)
    warnings = [*job.warnings, *result.warnings]
    status = Status.PARTIAL if any(w.loss for w in warnings) else Status.OK
    body = result.markdown.replace("\r\n", "\n").replace("\r", "\n").strip()
    assets = target.with_name(target.name[:-3] + ".assets")
    body = body.replace(ASSET_SCHEME, quote(assets.name) + "/")
    header = {
        "source": job.label,
        "title": result.title or Path(job.rel).name,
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
