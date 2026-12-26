from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import pytest
import samples

from mdall.core import Options, Outcome, Runner


@dataclass
class Converted:
    source: Path
    out: Path
    outcomes: dict[str, Outcome]

    def text(self, name: str) -> str:
        return (self.out / f"{name}.md").read_text("utf-8")

    def codes(self, name: str) -> set[str]:
        return {w.split(":")[0] for w in self.outcomes[name].warnings}


def convert(source: Path, out: Path, **options) -> Converted:
    outcomes = Runner(Options(**options), workers=4).run([source], out)
    return Converted(source, out, {o.source: o for o in outcomes})


@pytest.fixture(scope="session")
def mixed(tmp_path_factory) -> Converted:
    base = tmp_path_factory.mktemp("mixed")
    return convert(samples.build(base / "in"), base / "out")
