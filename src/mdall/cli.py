"""Command line: mdall convert <files or folders>."""

from __future__ import annotations

import errno
import json
import multiprocessing
import os
import sys
from collections import Counter
from enum import StrEnum
from pathlib import Path
from typing import Annotated

import typer

from . import __version__
from .core.formats import EXTENSIONS
from .core.models import Job, Options, Outcome, Status
from .core.runner import Runner

app = typer.Typer(no_args_is_help=True, add_completion=False, help="Convert documents and media to Markdown, locally.")

EXIT_FAILED = 3
EXIT_CANCELLED = 130


class Ocr(StrEnum):
    auto = "auto"
    standard = "standard"
    deep = "deep"
    off = "off"


def say(text: str) -> None:
    """Print. If the program that reads the output was closed, as with `| head -1`, go on without printing."""
    try:
        typer.echo(text)
    except OSError as e:
        if e.errno not in (errno.EPIPE, errno.EINVAL):  # Windows says EINVAL
            raise
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())


@app.command()
def convert(
    inputs: Annotated[list[Path], typer.Argument(exists=True, help="Files or folders to convert.")],
    output: Annotated[
        Path | None, typer.Option("--output", "-o", help="Folder for the Markdown files, instead of next to the originals.")
    ] = None,
    ocr: Annotated[Ocr, typer.Option(help="Read text in scans and images.")] = Ocr.auto,
    languages: Annotated[str, typer.Option(help="Text recognition languages.")] = "ita+eng",
    force: Annotated[bool, typer.Option(help="Convert again, and overwrite edited Markdown files.")] = False,
    timeout: Annotated[float, typer.Option(min=1, help="Seconds allowed for each file.")] = 900,
    workers: Annotated[int | None, typer.Option(min=1, max=32, help="Files converted at the same time.")] = None,
    as_json: Annotated[bool, typer.Option("--json", help="Print the results as JSON.")] = False,
) -> None:
    """Convert files and folders. Exit code 0: all converted, 3: some were not, 130: cancelled."""
    if output and output.exists() and not output.is_dir():
        raise typer.BadParameter("must be a folder", param_hint="--output")

    def show(event: str, job: Job, outcome: Outcome | None) -> None:
        if event == "finished" and outcome and not as_json:
            say(f"{outcome.status.value:<11} {outcome.source}" + (f"  ({outcome.error})" if outcome.error else ""))
            for warning in outcome.warnings if outcome.status is not Status.SKIPPED else ():
                say(f"{'':<11}   {warning}")

    runner = Runner(Options(ocr.value, languages, timeout, force), workers)
    outcomes = runner.run(inputs, output, show)
    count = Counter(o.status.value for o in outcomes)
    if as_json:
        summary = {
            "output": str(output.resolve()) if output else None,
            "summary": dict(count),
            "files": [o.as_dict() for o in outcomes],
        }
        say(json.dumps(summary, ensure_ascii=False, indent=2))
    else:
        say(", ".join(f"{n} {s}" for s, n in count.items()) or "Nothing to convert")
    if count[Status.CANCELLED]:
        raise typer.Exit(EXIT_CANCELLED)
    if count[Status.FAILED] or count[Status.UNSUPPORTED] or count[Status.CONFLICT]:
        raise typer.Exit(EXIT_FAILED)


@app.command()
def formats() -> None:
    """List the supported file extensions."""
    groups: dict[str, list[str]] = {}
    for ext, key in EXTENSIONS.items():
        groups.setdefault(key, []).append(ext)
    for key, extensions in groups.items():
        say(f"{key}: {' '.join(extensions)}")


@app.command()
def version() -> None:
    """Print the version."""
    say(__version__)


def main() -> None:
    multiprocessing.freeze_support()
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    app()


if __name__ == "__main__":
    main()
