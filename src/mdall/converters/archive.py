from ..core.archives import BROKEN, members
from ..core.models import ConversionError, Job, Options, Result
from ..core.textio import table


def convert(job: Job, options: Options, ext: str) -> Result:
    """List the contents. The files inside are converted as separate jobs."""
    try:
        rows = [[name, size] for name, size, _, _ in members(job.source)]
    except BROKEN as e:
        raise ConversionError("corrupt_file", f"The archive cannot be read: {e}") from e
    name = job.rel.rsplit("/", 1)[-1]
    text = f"# {name}\n\nArchive with {len(rows)} files, converted in the folder `{name}.contents`."
    if rows:
        text += "\n\n" + table([["File", "Bytes"], *rows])
    return Result(text, "archive", metadata={"files": len(rows)})
