"""Runs in its own process: convert one file at a time and write the result."""

from __future__ import annotations

import signal
import time
from multiprocessing.connection import Connection

from . import formats, writer
from .models import ConversionError, Job, Options, Outcome, Status
from .resources import plain_path


def convert_job(job: Job, options: Options, source_hash: str, mark: str) -> Outcome:
    started = time.perf_counter()
    outcome = Outcome(job.label, Status.FAILED)
    try:
        key, ext = formats.detect(job.source, job.source.name)
        outcome.format = ext
        if job.source.stat().st_size == 0:
            raise ConversionError("empty_file", "The file is empty")
        result = formats.converter_for(key)(job, options, ext)
        # The files in an archive have their own results.
        if not result.markdown.strip() and key != "archive" and not any(w.loss for w in result.warnings):
            result.warn("no_text_found", "There is no text to export")
        target, outcome.status = writer.write(job, result, ext, source_hash, mark, options.force, media=key == "media")
        outcome.output = plain_path(target) if target else None
        outcome.title = result.title or job.name
        outcome.characters = len(result.markdown)
        outcome.warnings = [str(w) for w in (*job.warnings, *result.warnings)]
    except ConversionError as e:
        outcome.status = Status.UNSUPPORTED if e.unsupported else Status.FAILED
        if e.code == "conflict":
            outcome.status = Status.CONFLICT
        outcome.error, outcome.error_code = str(e), e.code
    except PermissionError as e:
        outcome.error = f"Cannot write in {job.folder}: {e.strerror}"
        outcome.error_code = "not_writable"
    except Exception as e:  # a broken document must not stop the others
        outcome.error = f"{type(e).__name__}: {' '.join(str(e).split())[:500]}"
        outcome.error_code = "conversion_error"
    outcome.seconds = round(time.perf_counter() - started, 2)
    return outcome


def main(conn: Connection) -> None:
    # Ctrl+C reaches every process of the console. The main one stops the workers by itself.
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    while True:
        try:
            message = conn.recv()
        except EOFError:
            return
        if message is None:
            return
        conn.send(convert_job(*message))
