from ..core.archives import BROKEN, members
from ..core.models import ConversionError, Job, Options, Result


def convert(job: Job, options: Options, ext: str) -> Result:
    """Only check it: the files inside are converted as separate jobs, and an archive has no text of its own."""
    try:
        files = sum(1 for _ in members(job.source))
    except BROKEN as e:
        raise ConversionError("corrupt_file", f"The archive cannot be read: {e}") from e
    result = Result("", "archive")
    if not files:
        result.warn("no_text_found", "The archive is empty")
    return result
