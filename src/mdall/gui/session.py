"""What the window shows, without any widget: sources, progress, results, settings."""

from __future__ import annotations

import json
import os
import queue
import threading
from collections import Counter
from pathlib import Path

from ..core.models import Job, Options, Outcome, Status
from ..core.runner import Runner
from ..core.textio import decode
from .i18n import TEXTS

DONE = {s.value for s in Status}


def settings_file() -> Path:
    return Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "mdall" / "settings.json"


def beginning(path: str | Path, size: int) -> str:
    """The first characters of a text file."""
    try:
        with open(path, encoding="utf-8") as f:
            return f.read(size)
    except UnicodeDecodeError:  # not from mdall: an _index.md of another program is in the list too
        text, _ = decode(Path(path).read_bytes())
        return text.replace("\r\n", "\n")[:size]


class Session:
    def __init__(self) -> None:
        self.sources: list[Path] = []
        self.output: Path | None = None  # None: next to the originals
        self.ocr = True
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
            self.output = Path(saved["output"]) if saved["output"] else None
            self.language = saved["language"] if saved.get("language") in TEXTS else None
            self.ocr = bool(saved.get("ocr", True))
        except (OSError, ValueError, KeyError, TypeError):
            pass

    def save(self) -> None:
        data = {"output": str(self.output) if self.output else None, "language": self.language, "ocr": self.ocr}
        try:
            settings_file().parent.mkdir(parents=True, exist_ok=True)
            settings_file().write_text(json.dumps(data, ensure_ascii=False), "utf-8")
        except OSError:
            pass  # the settings are a convenience, the app works without them

    def add(self, paths: list[str]) -> None:
        for path in (Path(p) for p in paths if p):
            if path.exists() and path not in self.sources:
                self.sources.append(path)

    def start(self) -> None:
        if self.running or not self.sources:
            return
        if gone := next((p for p in self.sources if not p.exists()), None):
            self.error = ("missing", {"path": str(gone)})
            return
        try:
            if self.output:
                self.output.mkdir(parents=True, exist_ok=True)
        except OSError as e:
            self.error = ("bad_output", {"error": e.strerror or str(e)})
            return
        self.rows.clear()
        self.running, self.stopping = True, False
        self._runner = Runner(Options(ocr="auto" if self.ocr else "off", force=self.force))
        self._thread = threading.Thread(target=self._run, args=(self._runner, list(self.sources), self.output), daemon=True)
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
        """The folder to open: the chosen one, or the one of the first result."""
        first = next((r["output"] for r in self.rows.values() if r["output"]), None)
        return self.output or (Path(first).parent if first else None)

    @property
    def count(self) -> Counter[str]:
        return Counter(r["status"] for r in self.rows.values())

    @property
    def finished(self) -> int:
        return sum(n for status, n in self.count.items() if status in DONE)
