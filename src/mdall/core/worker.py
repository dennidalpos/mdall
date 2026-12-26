"""Runs in its own process: convert one file at a time and write the result."""

from __future__ import annotations

import time
from multiprocessing.connection import Connection
from pathlib import Path

from . import formats, writer
from .models import ConversionError, Job, Options, Outcome, Status


def convert_job(job: Job, out: Path, options: Options, source_hash: str, mark: str) -> Outcome:
    started = time.perf_counter()
    outcome = Outcome(job.label, Status.FAILED)
    try:
        key, ext = formats.detect(job.source, job.source.name)
        outcome.format = ext
        if job.source.stat().st_size == 0:
            raise ConversionError("empty_file", "The file is empty")
        result = formats.converter_for(key)(job, options, ext)
        target, outcome.status = writer.write(out, job, result, ext, source_hash, mark)
        outcome.output = str(target).removeprefix("\\\\?\\")
        outcome.title = result.title or Path(job.rel).name
        outcome.characters = len(result.markdown)
        outcome.warnings = [str(w) for w in (*job.warnings, *result.warnings)]
    except ConversionError as e:
        outcome.status = Status.UNSUPPORTED if e.unsupported else Status.FAILED
        outcome.error, outcome.error_code = str(e), e.code
    except Exception as e:  # a broken document must not stop the others
        outcome.error = f"{type(e).__name__}: {' '.join(str(e).split())[:500]}"
        outcome.error_code = "conversion_error"
    outcome.seconds = round(time.perf_counter() - started, 2)
    return outcome


def main(conn: Connection) -> None:
    while True:
        try:
            message = conn.recv()
        except (EOFError, KeyboardInterrupt):
            return
        if message is None:
            return
        conn.send(convert_job(*message))
