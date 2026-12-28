"""Convert the test samples with the packaged program and compare with the source code.

A library missing from the package shows up here and nowhere else:
uv run python packaging/smoke.py dist/mdall/mdall.exe
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).parents[1]
sys.path[:0] = [str(ROOT / "tests"), str(ROOT / "src")]


def main(program: str) -> None:
    import samples

    from mdall.core import Runner

    windows = os.environ["SYSTEMROOT"]
    # No Python, Java or project settings within reach, as on a user's PC.
    clean = {k: v for k, v in os.environ.items() if not k.upper().startswith(("PYTHON", "JAVA", "VIRTUAL_ENV", "MDALL"))}
    clean["PATH"] = f"{windows}\\System32;{windows}"
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        clean["LOCALAPPDATA"] = tmp  # not the data of the installed app
        source, ours, theirs = samples.build(Path(tmp) / "in"), Path(tmp) / "ours", Path(tmp) / "theirs"
        command = [str(Path(program).resolve()), "convert", str(source), "-o", str(theirs), "--json"]
        done = subprocess.run(command, capture_output=True, env=clean, check=False)
        got = {f["source"]: f for f in json.loads(done.stdout)["files"]}
        problems = []
        with mock.patch.dict(os.environ, LOCALAPPDATA=tmp):
            wanted = Runner().run([source], ours)
        for expected in wanted:
            packaged = got.get(expected.source, {})
            if packaged.get("status") != expected.status.value:
                problems.append(
                    f"{expected.source}: {packaged.get('status')} instead of {expected.status}, {packaged.get('error')}"
                )
            elif expected.output:
                rel = Path(expected.output).relative_to(ours.resolve())
                if (ours / rel).read_bytes() != (theirs / rel).read_bytes():
                    problems.append(f"{expected.source}: different text")
    if problems:
        raise SystemExit("The package does not match the source code:\n" + "\n".join(problems))
    print(f"The package converts {len(got)} samples like the source code")


if __name__ == "__main__":
    main(sys.argv[1])
