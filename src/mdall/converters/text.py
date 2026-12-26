from __future__ import annotations

import re

from ..core.models import ConversionError, Job, Options, Result
from ..core.textio import decode, fence, looks_like_text

_LANGUAGE = {"py": "python", "js": "javascript", "mjs": "javascript", "ts": "typescript", "cs": "csharp",
             "rs": "rust", "rb": "ruby", "kt": "kotlin", "sh": "bash", "ps1": "powershell", "yml": "yaml",
             "h": "c", "hpp": "cpp", "ipynb": "json", "jsonl": "json", "ndjson": "json", "svg": "xml",
             "conf": "ini", "cfg": "ini", "env": "ini", "log": "", "patch": "diff"}  # fmt: skip
_CUE = re.compile(r"(?:(\d+):)?(\d{1,2}):(\d{2})[.,]\d{3}\s*-->")


def subtitles(text: str) -> str:
    """Turn SRT or WebVTT into one line per cue: [00:01:05] text."""
    lines: list[str] = []
    for block in re.split(r"\n\s*\n", text.replace("\r\n", "\n").replace("\r", "\n")):
        rows = block.strip().split("\n")
        at = next((i for i, row in enumerate(rows) if _CUE.match(row.strip())), None)
        if at is None:
            continue
        h, m, s = _CUE.match(rows[at].strip()).groups()
        said = " ".join(re.sub(r"<[^>]+>|\{\\[^}]*\}", "", " ".join(rows[at + 1 :])).split())
        if said:
            lines.append(f"[{int(h or 0):02d}:{int(m):02d}:{s}] {said}")
    return "\n".join(lines)


def convert(job: Job, options: Options, ext: str) -> Result:
    data = job.source.read_bytes()
    if not looks_like_text(data[:65536]):
        raise ConversionError("unsupported_format", f"The .{ext} file is not text", True)
    text, guessed = decode(data)
    result = Result("", "text")
    if guessed:
        result.warn("encoding_guessed", f"Not UTF-8, read as {guessed}")
    if ext in ("srt", "vtt") and (lines := subtitles(text)):
        result.markdown = lines.replace("\n", "  \n")
    elif ext in ("md", "markdown"):
        front = re.match(r"---\n(.*?)\n---\n", text.replace("\r\n", "\n"), re.S)
        body = text.replace("\r\n", "\n")
        result.markdown = fence(front[1], "yaml") + "\n\n" + body[front.end() :] if front else body
        if title := re.search(r"^# +(.+?)\s*#*$", body, re.M):
            result.title = title[1]
    elif ext in ("txt", "text", "rst"):
        result.markdown = text
    else:
        result.markdown = fence(text, _LANGUAGE.get(ext, ext))
    return result
