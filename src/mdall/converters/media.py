"""Audio and video: the subtitles, inside the file or beside it. Speech is not transcribed."""

from __future__ import annotations

import re

import av

from ..core.models import ConversionError, Job, Options, Result
from ..core.textio import decode
from ..core.writer import sidecars
from .text import subtitles


def clock(seconds: float) -> str:
    s = max(0, int(seconds))
    return f"{s // 3600:02d}:{s // 60 % 60:02d}:{s % 60:02d}"


def _embedded(path: str, index: int) -> list[str]:
    lines = []
    with av.open(path) as container:
        stream = container.streams[index]
        for packet in container.demux(stream):
            if packet.pts is None:
                continue
            for part in packet.decode():
                raw = getattr(part, "dialogue", None) or getattr(part, "text", None) or getattr(part, "ass", b"")
                text = raw.decode("utf-8", "replace") if isinstance(raw, bytes) else str(raw)
                text = " ".join(re.sub(r"\{\\[^}]*\}|<[^>]+>", "", text.replace("\\N", " ")).split())
                if text:
                    lines.append(f"[{clock(float(packet.pts * stream.time_base))}] {text}")
    return lines


def convert(job: Job, options: Options, ext: str) -> Result:
    result = Result("", "media")
    spoken = False
    tracks, parts = [], []
    try:
        with av.open(str(job.source)) as container:
            result.title = next((v.strip() for k, v in container.metadata.items() if k.lower() == "title"), "")
            for stream in container.streams:
                spoken = spoken or stream.type == "audio"
                if stream.type == "subtitle":
                    tracks.append((stream.index, stream.codec_context.name if stream.codec_context else ""))
    except av.FFmpegError as e:
        raise ConversionError("corrupt_file", f"The media file cannot be read: {e}") from e
    for index, codec in tracks:
        try:
            lines = _embedded(str(job.source), index)
        except (av.FFmpegError, AttributeError, ValueError):
            lines = []
        if lines:
            parts.append("  \n".join(lines))
        else:
            result.warn("subtitles_unreadable", f"Subtitle track {index} ({codec}) has no readable text")
    for path in sidecars(job.source):
        if text := subtitles(decode(path.read_bytes())[0]):
            parts.append(text.replace("\n", "  \n"))
    if spoken and not parts:
        result.warn("speech_not_transcribed", "The file has audio but no subtitles, so spoken words are missing")
    result.markdown = "\n\n".join(parts)
    return result
