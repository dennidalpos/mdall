"""Files as mdall wrote them until version 0.1.5: a header in the text, and the pictures in a folder beside it."""

import hashlib
import json
from pathlib import Path

import yaml

from mdall.core import records, writer


def write(path: Path, body: str, about: dict, pictures: dict[str, bytes] | None = None) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    if pictures:
        assets = writer.assets_of(path)
        assets.mkdir()
        for name, data in pictures.items():
            (assets / name).write_bytes(data)
            body += f"\n\n![]({assets.name}/{name})"
        files = {name: hashlib.sha256(data).hexdigest() for name, data in pictures.items()}
        source = writer._TAG.sub("", Path(about["source"]).name)
        (assets / writer.MARKER).write_text(json.dumps({"source": source, "files": files}), "utf-8")
    text = f"---\n{yaml.safe_dump(about | {'output_sha256': ''}, allow_unicode=True, sort_keys=False)}---\n\n{body}\n"
    text = writer._HASH_LINE.sub(f"output_sha256: {writer._seal(text)}", text, count=1)
    path.write_text(text, "utf-8", newline="\n")
    records.forget(path)
    assert writer.read_header(path)[1]
    return path


def of(source: Path, name: str, body: str = "vecchio", pictures: dict[str, bytes] | None = None, label: str = "") -> Path:
    """The file of a document, next to it."""
    about = {"source": label or source.name, "source_sha256": writer.sha256(source), "fingerprint": "0"}
    return write(source.with_name(name), body, about, pictures)


def without_header(text: str) -> str:
    return text.split("\n---\n\n", 1)[1] if text.startswith("---\n") and "\noutput_sha256: " in text else text
