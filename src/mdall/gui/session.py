"""What the window shows, without any widget: sources, progress, results, settings."""

from __future__ import annotations

import hashlib
import json
import queue
import threading
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from ..core.models import Job, Options, Outcome, Status
from ..core.resources import data_dir, long_path
from ..core.runner import Runner
from ..core.textio import bom_of, decode, encode
from ..core.writer import replace_file
from .i18n import TEXTS

DONE = {s.value for s in Status}
OCR_PROFILES = ("off", "standard", "deep")


def settings_file() -> Path:
    return data_dir() / "settings.json"


def _digest(path: Path) -> str:
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except FileNotFoundError:
        return ""


@dataclass
class TextFile:
    """A text file open in the window. It is written back as it was: encoding and line ends."""

    path: Path
    text: str
    encoding: str
    newline: str
    digest: str  # of the file on the disk, to notice when another program changes it

    @classmethod
    def open(cls, path: str | Path) -> TextFile:
        path = long_path(Path(path))
        data = path.read_bytes()
        text, guessed = decode(data)
        encoding = guessed or bom_of(data) or "utf-8"
        newline = "\r\n" if "\r\n" in text else "\n"
        return cls(path, text.replace("\r\n", "\n"), encoding, newline, hashlib.sha256(data).hexdigest())

    @property
    def lossy(self) -> bool:
        """Some bytes could not be read as text: saving would destroy them."""
        return " " in self.encoding

    def changed_outside(self) -> bool:
        return _digest(self.path) != self.digest

    def save(self, text: str) -> None:
        if self.lossy:
            raise ValueError("Cannot save a lossy file")
        whole = text.replace("\n", self.newline)
        try:
            data = encode(whole, self.encoding)
        except UnicodeEncodeError:  # a character that the old encoding does not have
            self.encoding = "utf-8"
            data = whole.encode()
        replace_file(self.path, data)
        self.text, self.digest = text, hashlib.sha256(data).hexdigest()


class Session:
    def __init__(self) -> None:
        self.sources: list[Path] = []
        self.output: Path | None = None  # Always None in the GUI: save beside the originals
        self.ocr_profile = "deep"
        self.force = False
        self.language: str | None = None
        self.rows: dict[str, dict] = {}
        self.running = False
        self.stopping = False
        self.error: tuple[str, dict] | None = None
        self._events: queue.Queue[tuple[str, Job, Outcome | None]] = queue.Queue()
        self._runner: Runner | None = None
        self._thread: threading.Thread | None = None
        self._load()

    def _load(self) -> None:
        try:
            saved = json.loads(settings_file().read_text("utf-8"))
            self.output = None
            self.language = saved["language"] if saved.get("language") in TEXTS else None
            profile = saved.get("ocr_profile")
            if profile in OCR_PROFILES:
                self.ocr_profile = profile
            elif "ocr" in saved:
                self.ocr_profile = "deep" if saved["ocr"] else "off"
        except (OSError, ValueError, KeyError, TypeError):
            pass

    def save(self) -> None:
        data = {"language": self.language, "ocr_profile": self.ocr_profile}
        try:
            settings_file().parent.mkdir(parents=True, exist_ok=True)
            settings_file().write_text(json.dumps(data, ensure_ascii=False), "utf-8")
        except OSError:
            pass  # the settings are a convenience, the app works without them

    def add(self, paths: list[str]) -> None:
        for path in (Path(p) for p in paths if p):
            if long_path(path).exists() and path not in self.sources:
                self.sources.append(path)

    def clear_results(self) -> None:
        if not self.running:
            self.rows.clear()
            self.error = None

    def clear_all(self) -> None:
        if not self.running:
            self.sources.clear()
            self.rows.clear()
            self.error = None

    def start(self) -> None:
        if self.running or not self.sources:
            return
        if gone := next((p for p in self.sources if not long_path(p).exists()), None):
            self.error = ("missing", {"path": str(gone)})
            return
        self.rows.clear()
        self.running, self.stopping = True, False
        self._runner = Runner(Options(ocr=self.ocr_profile, force=self.force))
        self._thread = threading.Thread(target=self._run, args=(self._runner, list(self.sources), None), daemon=True)
        self._thread.start()

    def _run(self, runner: Runner, sources: list[Path], output: Path | None) -> None:
        try:
            if not runner.run(sources, output, lambda *event: self._events.put(event)):
                self.error = ("nothing", {})
        except Exception as e:
            self.error = ("failed_run", {"error": f"{type(e).__name__}: {e}"})
        finally:
            self.force = False  # it overwrites edited files, so it must be chosen again for each run
            self.running = False

    def stop(self) -> None:
        if self._runner and self.running:
            self.stopping = True
            self._runner.cancel()

    def close(self) -> None:
        self.stop()
        if self._thread:
            self._thread.join(10)

    def refresh(self) -> bool:
        """Take in what the workers reported. True if something changed."""
        changed = False
        while True:
            try:
                event, job, outcome = self._events.get_nowait()
            except queue.Empty:
                return changed
            changed = True
            row = self.rows.setdefault(job.rel, {"id": job.rel, "file": job.label, "codes": [], "error": "", "output": ""})
            if event == "finished" and outcome:
                codes = [w.split(":")[0] for w in outcome.warnings]
                row |= {"status": outcome.status.value, "output": outcome.output or "", "error": outcome.error or ""}
                row["codes"] = list(dict.fromkeys([outcome.error_code, *codes] if outcome.error_code else codes))
            else:
                row["status"] = "running" if event == "started" else "queued"

    @property
    def folder(self) -> Path | None:
        """The folder to open: the one of the first result, or the first configured source folder."""
        first = next((r["output"] for r in self.rows.values() if r["output"]), None)
        if first:
            return Path(first).parent
        if self.sources:
            source = self.sources[0]
            return source if long_path(source).is_dir() else source.parent
        return None

    @property
    def count(self) -> Counter[str]:
        return Counter(r["status"] for r in self.rows.values())

    @property
    def finished(self) -> int:
        return sum(n for status, n in self.count.items() if status in DONE)
