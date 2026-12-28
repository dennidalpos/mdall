from __future__ import annotations

from dataclasses import asdict, dataclass, field
from enum import StrEnum
from pathlib import Path


class Status(StrEnum):
    OK = "ok"
    PARTIAL = "partial"
    FAILED = "failed"
    UNSUPPORTED = "unsupported"
    SKIPPED = "skipped"
    CONFLICT = "conflict"
    CANCELLED = "cancelled"


# Every warning code, and whether it means that some content may be missing or wrong.
# A result with at least one "loss" warning is reported as partial.
LOSS = {
    "archive_limit": True,
    "archive_member_skipped": True,
    "attachments_not_converted": True,
    "boilerplate_omitted": False,
    "encoding_guessed": False,
    "formula_without_value": True,
    "images_not_read": False,
    "layout_engine_failed": True,
    "no_text_found": True,
    "ocr_low_confidence": True,
    "ocr_used": False,
    "old_pictures_kept": False,
    "scanner_text": False,
    "speech_not_transcribed": True,
    "subtitles_unreadable": True,
    "table_rebuilt": False,
    "table_uncertain": True,
    "text_coverage_low": True,
    "text_not_extracted": True,
}


@dataclass(frozen=True)
class Warn:
    code: str
    message: str

    @property
    def loss(self) -> bool:
        return LOSS[self.code]

    def __str__(self) -> str:
        return f"{self.code}: {self.message}"


@dataclass(frozen=True)
class Options:
    ocr: str = "auto"  # "auto" / "standard", "deep", or "off"
    languages: str = "ita+eng"
    timeout: float = 900.0
    force: bool = False

    @property
    def ocr_mode(self) -> str:
        return "standard" if self.ocr == "auto" else self.ocr

    def key(self) -> str:
        """The options that change the output, used to decide if a file is up to date."""
        return f"ocr={self.ocr_mode};languages={self.languages}"


@dataclass(frozen=True)
class Job:
    """One file to convert. `rel` identifies it, as a path with forward slashes."""

    source: Path
    rel: str
    label: str
    depth: int = 0
    warnings: tuple[Warn, ...] = ()
    folder: Path | None = None  # where the Markdown goes
    target: Path | None = None  # the Markdown file, see writer.assign
    home: str = ""  # the folder of the document, also when `source` is a temporary copy from an archive
    apart: bool = False  # the Markdown goes in a chosen folder, where documents from many folders can meet
    after: str = ""  # the `rel` of a job to finish first: it may free the name of this one, see writer.assign
    plain: str = ""  # the label to remember, if `label` has a tag that is only for the list of results
    source_mtime_ns: int = 0  # parent archive mtime for extracted members

    @property
    def name(self) -> str:
        beside = self.folder == self.source.parent and not self.apart
        return self.source.name if beside else self.rel.rsplit("/", 1)[-1]


@dataclass
class Result:
    """What a converter returns. Every word in `markdown` comes from the document: notes for the user are warnings."""

    markdown: str
    converter: str
    title: str = ""
    warnings: list[Warn] = field(default_factory=list)

    def warn(self, code: str, message: str) -> None:
        self.warnings.append(Warn(code, message))


@dataclass
class Outcome:
    source: str
    status: Status
    output: str | None = None
    title: str = ""
    format: str = ""
    characters: int = 0
    seconds: float = 0.0
    warnings: list[str] = field(default_factory=list)
    error: str | None = None
    error_code: str | None = None

    def as_dict(self) -> dict:
        return asdict(self)


class ConversionError(Exception):
    """An expected failure, with a stable code that the interface can translate."""

    def __init__(self, code: str, message: str, unsupported: bool = False):
        super().__init__(message)
        self.code = code
        self.unsupported = unsupported
