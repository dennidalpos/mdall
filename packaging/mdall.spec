# PyInstaller: one folder with mdall.exe (console) and mdall-gui.exe (window).
import sys
from importlib.metadata import PackageNotFoundError, distribution
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, collect_submodules, copy_metadata

root = Path(SPECPATH).parent
# build.py copies vendor/ afterwards: PyInstaller would inspect every library in the Java runtime.
datas = [
    (str(root / "src/mdall/gui/mdall.ico"), "mdall/gui"),
    (str(root / "src/mdall/gui/style.css"), "mdall/gui"),
]
for package in ("docling", "docling_core", "opendataloader_pdf", "latex2mathml", "docx", "pptx", "odfdo", "nicegui", "rapidocr"):
    datas += collect_data_files(package)
# Some libraries read their own version when they load.
sys.path.insert(0, SPECPATH)
import licenses

for package in licenses.shipped():
    try:
        datas += copy_metadata(package)
    except PackageNotFoundError:
        pass  # for another platform
hidden = collect_submodules("mdall") + collect_submodules("docling.backend") + collect_submodules("docling.models")
# Docling loads these only when it meets the format, out of PyInstaller's sight.
for package in ("odfdo", "oxmsg", "mailparser", "marko", "pylatexenc", "bs4", "latex2mathml", "openpyxl", "docx", "pptx"):
    hidden += collect_submodules(package)
hidden += collect_submodules("rapidocr") + ["onnxruntime"]
hidden += collect_submodules("pillow_heif") + ["_pillow_heif"]
binaries = []
try:
    for item in distribution("pillow-heif").files or []:
        if str(item).lower().endswith(".dll"):
            path = Path(distribution("pillow-heif").locate_file(item))
            if path.is_file():
                binaries.append((str(path), "."))
except PackageNotFoundError:
    pass
excludes = ["tkinter", "matplotlib", "reportlab", "pytest", "IPython", "setuptools", "PyInstaller"]


# One analysis for both programs, which share all their libraries.
scripts = [str(root / "packaging" / name) for name in ("entry_cli.py", "entry_gui.py")]
a = Analysis(scripts, binaries=binaries, datas=datas, hiddenimports=hidden, excludes=excludes)
pyz = PYZ(a.pure)


def program(entry, name, console):
    other = {"entry_cli", "entry_gui"} - {entry}
    return EXE(
        pyz,
        [s for s in a.scripts if s[0] not in other],
        exclude_binaries=True,
        name=name,
        console=console,
        icon=str(root / "src/mdall/gui/mdall.ico"),
    )


COLLECT(program("entry_cli", "mdall", True), program("entry_gui", "mdall-gui", False), a.binaries, a.datas, name="mdall")
