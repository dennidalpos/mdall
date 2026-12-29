"""The two promises of the project: no AI models, no network."""

import socket
import tomllib
from pathlib import Path

import samples

from mdall.core import formats, worker, writer
from mdall.core.models import Options
from mdall.core.runner import plan

FORBIDDEN = {
    *("torch", "torchvision", "onnxruntime-gpu", "transformers", "tensorflow", "magika", "huggingface-hub"),
    *("easyocr", "openai-whisper", "faster-whisper", "ctranslate2", "docling-ibm-models", "openai", "anthropic"),
}


def test_no_ai_libraries_in_the_lock_file():
    lock = tomllib.loads((Path(__file__).parents[1] / "uv.lock").read_text("utf-8"))
    assert not FORBIDDEN & {p["name"] for p in lock["package"]}


def test_every_converter_loads():
    for key in formats.CONVERTERS:
        assert callable(formats.converter_for(key))


def test_no_network(tmp_path, monkeypatch):
    used = []

    def refuse(self, address):
        used.append(address)
        raise OSError("network blocked by the test")

    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket.socket, "connect_ex", refuse)
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **k: refuse(None, a))
    source, out, options = samples.build(tmp_path / "in"), tmp_path / "out", Options()
    done = 0
    for job in plan([source], out):
        digest = writer.sha256(job.source)
        done += worker.convert_job(job, options, digest, "x").status in ("ok", "partial")
    assert done >= 18
    # Also verify deep OCR runs completely offline without any network call.
    deep_out = tmp_path / "deep"
    deep_done = 0
    for job in plan([source / "foto.png", source / "scatto.heic", source / "scansione.pdf"], deep_out):
        digest = writer.sha256(job.source)
        deep_done += worker.convert_job(job, Options(ocr="deep"), digest, "x").status in ("ok", "partial")
    assert deep_done == 3
    assert used == []
