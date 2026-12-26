"""Audio and video: metadata, chapters and subtitles. Speech is not transcribed."""

from __future__ import annotations

import re

import av

from ..core.models import ConversionError, Job, Options, Result
from ..core.textio import decode, table
from ..core.writer import sidecars
from .text import subtitles

_TAGS = ("title", "artist", "album", "date", "genre", "comment", "description", "synopsis", "show", "language")


def clock(seconds: float) -> str:
    s = int(seconds)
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
    name = job.rel.rsplit("/", 1)[-1]
    result = Result("", "media")
    spoken = found = False
    try:
        with av.open(str(job.source)) as container:
            tags = {k.lower(): v.strip() for k, v in container.metadata.items() if v.strip()}
            if container.duration:
                result.metadata["duration"] = clock(container.duration / av.time_base)
            chapters = [
                (float(c["start"] * c["time_base"]), (c.get("metadata") or {}).get("title", "")) for c in container.chapters()
            ]
            rows, tracks = [], []
            for stream in container.streams:
                codec = stream.codec_context.name if stream.codec_context else ""
                language = stream.metadata.get("language", "")
                detail = ""
                if stream.type == "video":
                    detail = f"{stream.width}x{stream.height}"
                elif stream.type == "audio":
                    spoken = True
                    detail = f"{stream.codec_context.sample_rate} Hz"
                elif stream.type == "subtitle":
                    tracks.append((stream.index, language, codec))
                rows.append([stream.type, codec, detail, language])
    except av.FFmpegError as e:
        raise ConversionError("corrupt_file", f"The media file cannot be read: {e}") from e
    result.title = tags.get("title", "")
    parts = [f"# {result.title or name}"]
    listed = [[k, tags[k]] for k in _TAGS if k in tags]
    if listed:
        parts.append(table([["Tag", "Value"], *listed]))
    parts += ["## Tracks", table([["Type", "Codec", "Detail", "Language"], *rows])]
    if chapters:
        parts += ["## Chapters", "\n".join(f"- [{clock(at)}] {title or 'Untitled'}" for at, title in chapters)]
    for index, language, codec in tracks:
        try:
            lines = _embedded(str(job.source), index)
        except (av.FFmpegError, AttributeError, ValueError):
            lines = []
        if lines:
            found = True
            parts += [f"## Subtitles ({language or f'track {index}'})", "  \n".join(lines)]
        else:
            result.warn("subtitles_unreadable", f"Subtitle track {index} ({codec}) has no readable text")
    for path in sidecars(job.source):
        text = subtitles(decode(path.read_bytes())[0])
        if text:
            found = True
            parts += [f"## Subtitles ({path.name})", text.replace("\n", "  \n")]
    if spoken and not found:
        result.warn("speech_not_transcribed", "The file has audio but no subtitles, so spoken words are missing")
    result.markdown = "\n\n".join(parts)
    return result
