from __future__ import annotations

import hashlib
import importlib.util
import io
import urllib.error
import urllib.request
from email.message import Message
from pathlib import Path

import pytest

_SCRIPT = Path(__file__).parents[1] / "packaging" / "fetch_vendor.py"


def _load_module():
    spec = importlib.util.spec_from_file_location("fetch_vendor", _SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


fv = _load_module()


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def test_fetch_retries_transient_errors_then_succeeds(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    data = b"vendor payload"
    name = "dl/item.bin"
    url = "https://example.invalid/item.bin"
    monkeypatch.setattr(fv, "VENDOR", tmp_path)
    monkeypatch.setattr(fv, "FILES", {name: (url, _sha256(data))})

    outcomes: list[BaseException | bytes] = [TimeoutError("timed out"), urllib.error.URLError("temp"), data]
    calls = 0
    delays: list[float] = []

    def fake_urlopen(_url: str, timeout: int = 0) -> io.BytesIO:
        nonlocal calls
        outcome = outcomes[calls]
        calls += 1
        if isinstance(outcome, BaseException):
            raise outcome
        return io.BytesIO(outcome)

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)

    fv.fetch(name, sleep=delays.append)

    target = tmp_path / name
    assert calls == 3
    assert delays == [2.0, 4.0]
    assert target.read_bytes() == data
    assert not target.with_suffix(".part").exists()


def test_fetch_exhausts_attempts_and_cleans_part(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    name = "dl/item.bin"
    url = "https://example.invalid/item.bin"
    monkeypatch.setattr(fv, "VENDOR", tmp_path)
    monkeypatch.setattr(fv, "FILES", {name: (url, _sha256(b"payload"))})

    calls = 0
    delays: list[float] = []

    def fake_urlopen(_url: str, timeout: int = 0) -> io.BytesIO:
        nonlocal calls
        calls += 1
        raise TimeoutError("timed out")

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)

    with pytest.raises(TimeoutError):
        fv.fetch(name, attempts=3, sleep=delays.append)

    target = tmp_path / name
    assert calls == 3
    assert delays == [2.0, 4.0]
    assert not target.exists()
    assert not target.with_suffix(".part").exists()


def test_fetch_fails_fast_on_non_retryable_http_error(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    name = "dl/item.bin"
    url = "https://example.invalid/item.bin"
    monkeypatch.setattr(fv, "VENDOR", tmp_path)
    monkeypatch.setattr(fv, "FILES", {name: (url, _sha256(b"payload"))})

    calls = 0
    delays: list[float] = []

    def fake_urlopen(_url: str, timeout: int = 0) -> io.BytesIO:
        nonlocal calls
        calls += 1
        raise urllib.error.HTTPError(url, 404, "Not Found", Message(), None)

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)

    with pytest.raises(urllib.error.HTTPError) as exc_info:
        fv.fetch(name, sleep=delays.append)

    target = tmp_path / name
    assert exc_info.value.code == 404
    assert calls == 1
    assert delays == []
    assert not target.exists()
    assert not target.with_suffix(".part").exists()


def test_fetch_retries_on_503_http_error(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    data = b"recovered payload"
    name = "dl/item.bin"
    url = "https://example.invalid/item.bin"
    monkeypatch.setattr(fv, "VENDOR", tmp_path)
    monkeypatch.setattr(fv, "FILES", {name: (url, _sha256(data))})

    calls = 0
    delays: list[float] = []

    def fake_urlopen(_url: str, timeout: int = 0) -> io.BytesIO:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise urllib.error.HTTPError(url, 503, "Service Unavailable", Message(), None)
        return io.BytesIO(data)

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)

    fv.fetch(name, sleep=delays.append)

    target = tmp_path / name
    assert calls == 2
    assert delays == [2.0]
    assert target.read_bytes() == data
    assert not target.with_suffix(".part").exists()


def test_fetch_no_retry_on_hash_mismatch(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    name = "dl/item.bin"
    url = "https://example.invalid/item.bin"
    monkeypatch.setattr(fv, "VENDOR", tmp_path)
    monkeypatch.setattr(fv, "FILES", {name: (url, _sha256(b"expected"))})

    calls = 0
    delays: list[float] = []

    def fake_urlopen(_url: str, timeout: int = 0) -> io.BytesIO:
        nonlocal calls
        calls += 1
        return io.BytesIO(b"wrong")

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)

    with pytest.raises(SystemExit):
        fv.fetch(name, sleep=delays.append)

    target = tmp_path / name
    assert calls == 1
    assert delays == []
    assert not target.exists()
    assert not target.with_suffix(".part").exists()


def test_fetch_skips_download_when_cached_hash_matches(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    data = b"cached payload"
    name = "dl/item.bin"
    url = "https://example.invalid/item.bin"
    target = tmp_path / name
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)

    monkeypatch.setattr(fv, "VENDOR", tmp_path)
    monkeypatch.setattr(fv, "FILES", {name: (url, _sha256(data))})

    def fail_urlopen(_url: str, timeout: int = 0) -> io.BytesIO:
        raise AssertionError("urlopen should not be called when cached hash matches")

    monkeypatch.setattr(urllib.request, "urlopen", fail_urlopen)

    fv.fetch(name)

    assert target.read_bytes() == data
