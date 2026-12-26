"""The desktop window."""

from __future__ import annotations

import argparse
import multiprocessing
import os
import tempfile
from pathlib import Path

# Set before NiceGUI loads, or it creates its folder in the current directory.
os.environ.setdefault("NICEGUI_STORAGE_PATH", str(Path(tempfile.gettempdir()) / "mdall-ui"))

from nicegui import app, ui

from .guard import LocalOnly
from .i18n import TEXTS, system_language
from .session import Session

PREVIEW = 100_000
ICON = Path(__file__).with_name("mdall.ico")
COLORS = {
    "ok": "positive",
    "partial": "warning",
    "failed": "negative",
    "unsupported": "grey",
    "skipped": "secondary",
    "conflict": "warning",
    "cancelled": "grey",
    "running": "primary",
    "queued": "grey",
}
# What needs attention comes first once the run is over.
ORDER = ["failed", "conflict", "partial", "unsupported", "cancelled", "running", "queued", "ok", "skipped"]
CSS = Path(__file__).with_name("style.css").read_text("utf-8")

session = Session()


def t(key: str, **values: object) -> str:
    language = session.language or system_language()
    text = TEXTS[language].get(key, key)
    return text.format(**values) if values else text


def describe(row: dict) -> str:
    return ". ".join(TEXTS[session.language or system_language()].get(c, row["error"] or c) for c in row["codes"])


def urgency(row: dict) -> int:
    return ORDER.index(row["status"])


async def pick(folder: bool, multiple: bool = False) -> list[str]:
    if not app.native.main_window:
        return []
    import webview

    kind = webview.FileDialog.FOLDER if folder else webview.FileDialog.OPEN
    return list(await app.native.main_window.create_file_dialog(dialog_type=kind, allow_multiple=multiple) or [])


def open_path(path: str) -> None:
    if path and Path(path).exists():
        os.startfile(path)
    else:
        ui.notify(t("missing", path=path), type="warning")


def preview(row: dict) -> None:
    if not row["output"]:
        return
    try:
        with open(row["output"], encoding="utf-8") as f:
            text = f.read(PREVIEW + 1)
    except OSError:
        ui.notify(t("missing", path=row["output"]), type="warning")
        return
    with ui.dialog(value=True) as dialog, ui.card().classes("w-full").style("max-width: 960px; height: 85vh"):
        dialog.on("hide", dialog.delete)
        with ui.row().classes("w-full items-center no-wrap"):
            ui.label(Path(row["output"]).name).classes("text-lg path grow")
            ui.button(t("open_file"), icon="open_in_new", on_click=lambda: open_path(row["output"])).props("flat no-caps")
            ui.button(icon="close", on_click=dialog.close).props(f'flat round aria-label="{t("close")}"')
        if row["codes"]:
            ui.label(describe(row)).classes("quiet")
        with ui.scroll_area().classes("w-full grow"):
            # The source as plain text: it is what an agent reads, and nothing in a document can run or load here.
            ui.label(text[:PREVIEW]).classes("md-source")
            if len(text) > PREVIEW:
                ui.label(t("preview_cut", n=PREVIEW)).classes("quiet")


@ui.refreshable
def source_list() -> None:
    if not session.sources:
        return
    with ui.row().classes("w-full items-center justify-between"):
        ui.label(f"{t('sources')} ({len(session.sources)})").classes("font-semibold")
        ui.button(t("clear"), on_click=lambda: change(session.sources.clear)).props("flat dense no-caps size=sm")
    with ui.column().classes("w-full gap-0").style("max-height: 26vh; overflow-y: auto; flex-wrap: nowrap"):
        for path in session.sources:
            with ui.row().classes("w-full items-center no-wrap gap-2"):
                ui.icon("folder" if path.is_dir() else "description").classes("quiet")
                ui.label(path.name or str(path)).classes("path grow").tooltip(str(path))
                remove = ui.button(icon="close", on_click=lambda p=path: change(lambda: session.sources.remove(p)))
                remove.props(f'flat round dense size=sm aria-label="{t("remove")}: {path.name}"')


def change(action) -> None:
    if not session.running:
        action()
        source_list.refresh()


@ui.refreshable
def window() -> None:
    rows: list[dict] = []
    selected = {"status": None, "running": False}

    async def add(folder: bool) -> None:
        paths = await pick(folder, multiple=True)
        change(lambda: session.add(paths))

    async def choose_output() -> None:
        if paths := await pick(folder=True):
            set_output(Path(paths[0]))

    def set_output(path: Path | None) -> None:
        session.output = path
        output.set_text(str(path) if path else t("beside"))
        beside.set_visibility(path is not None)
        session.save()

    def set_language(e) -> None:
        session.language = e.value
        session.save()
        window.refresh()

    def set_ocr(e) -> None:
        session.ocr = e.value
        session.save()

    def start() -> None:
        session.start()
        tick(force=True)

    def show(status: str | None) -> None:
        selected["status"] = None if selected["status"] == status else status
        tick(force=True)

    def tick(force: bool = False) -> None:
        was_running = selected["running"]
        selected["running"] = session.running
        changed = session.refresh() or was_running != session.running
        if session.error:
            key, values = session.error
            session.error = None
            ui.notify(t(key, **values), type="negative", multi_line=True, timeout=8000)
        convert.set_visibility(not session.running)
        convert.set_enabled(bool(session.sources))
        open_folder.set_enabled(session.folder is not None)
        stop.set_visibility(session.running)
        stop.set_enabled(not session.stopping)
        stop.set_text(t("stopping" if session.stopping else "stop"))
        total = len(session.rows)
        progress.set_visibility(session.running)
        progress.set_value(session.finished / total if total else 0)
        counter.set_text(t("progress", done=session.finished, total=total) if total else "")
        if not (changed or force):
            return
        rows[:] = [
            {
                "id": r["id"],
                "file": r["file"],
                "state": t(f"status_{r['status']}"),
                "color": COLORS[r["status"]],
                "details": describe(r),
            }
            for r in (session.rows.values() if session.running else sorted(session.rows.values(), key=urgency))
            if selected["status"] in (None, r["status"])
        ]
        table.rows = rows
        table.update()
        table.set_visibility(total > 0)
        empty.set_visibility(total == 0)
        hint.set_visibility(total > 0)
        filters.clear()
        with filters:
            for status, n in sorted(session.count.items(), key=lambda item: ORDER.index(item[0])):
                chip = ui.chip(f"{t(f'status_{status}')} {n}", color=COLORS[status], on_click=lambda s=status: show(s))
                chip.props("" if selected["status"] == status else "outline")

    with ui.element("div").classes("shell"):
        with ui.column().classes("side"):
            with ui.row().classes("w-full items-start justify-between no-wrap"):
                with ui.column().classes("gap-1"):
                    ui.label("mdall").classes("brand").props('role="heading" aria-level="1"')
                    ui.label(t("tagline")).classes("quiet")
                language = ui.toggle(
                    {"it": "IT", "en": "EN"}, value=session.language or system_language(), on_change=set_language
                )
                language.props(f'dense no-caps size=sm unelevated aria-label="{t("language")}"')
            with ui.column().classes("drop"):
                ui.label(t("drop")).classes("font-semibold")
                ui.label(t("drop_hint")).classes("quiet")
                with ui.row().classes("gap-2 justify-center"):
                    ui.button(t("add_files"), on_click=lambda: add(False)).props("outline no-caps dense").classes("px-3")
                    ui.button(t("add_folder"), on_click=lambda: add(True)).props("outline no-caps dense").classes("px-3")
            source_list()
            with ui.row().classes("w-full items-center no-wrap"):
                with ui.column().classes("gap-0 grow"):
                    ui.label(t("output")).classes("font-semibold")
                    output = ui.label(str(session.output or t("beside"))).classes("path quiet")
                    beside = ui.button(t("use_beside"), on_click=lambda: set_output(None)).props("flat no-caps dense size=sm")
                    beside.set_visibility(session.output is not None)
                ui.button(t("choose"), on_click=choose_output).props("flat no-caps dense")
            ui.switch(t("ocr"), value=session.ocr, on_change=set_ocr)
            ui.switch(t("force")).bind_value(session, "force")
            convert = ui.button(t("convert"), on_click=start).props("unelevated no-caps size=lg").classes("w-full")
            stop = ui.button(t("stop"), color="negative", on_click=session.stop).props("unelevated no-caps size=lg")
            stop.classes("w-full")
        with ui.column().classes("main"):
            with ui.row().classes("w-full items-center"):
                ui.label(t("results")).classes("text-xl font-semibold").props('role="heading" aria-level="2"')
                counter = ui.label().classes("quiet").props('role="status"')
                ui.space()
                open_folder = ui.button(t("open_folder"), icon="folder_open", on_click=lambda: open_path(str(session.folder)))
                open_folder.props("flat no-caps")
            progress = ui.linear_progress(show_value=False).props("rounded")
            filters = ui.row().classes("gap-1")
            hint = ui.label(t("preview_hint")).classes("quiet")
            empty = ui.label(t("results_empty")).classes("quiet")
            columns = [
                {"name": "file", "label": t("file"), "field": "file", "align": "left", "sortable": True},
                {"name": "state", "label": t("status"), "field": "state", "align": "left", "sortable": True},
                {"name": "details", "label": t("details"), "field": "details", "align": "left"},
            ]
            table = ui.table(columns=columns, rows=[], row_key="id", pagination=50).classes("results w-full")
            table.props(f'flat bordered rows-per-page-label="{t("per_page")}"')
            table.props(":pagination-label='(a, b, n) => `${a}–${b} / ${n}`'")
            table.style("min-height: 0; overflow: auto")
            table.add_slot(
                "body-cell-state",
                '<q-td :props="props"><q-badge :color="props.row.color" outline>{{ props.value }}</q-badge></q-td>',
            )
            table.on("rowClick", lambda e: preview(session.rows[e.args[1]["id"]]), [[], ["id"], None])
    tick(force=True)
    ui.timer(0.4, tick)


@ui.page("/", title="mdall")
def page() -> None:
    ui.colors(primary="#1f6b52", secondary="#4a6fa5", positive="#2c7a4b", negative="#b3372b", warning="#a86400")
    ui.add_css(CSS)
    window()


def dropped(e) -> None:
    change(lambda: session.add(e.args.get("files", [])))


def main() -> None:
    multiprocessing.freeze_support()
    parser = argparse.ArgumentParser(prog="mdall-gui")
    parser.add_argument("paths", nargs="*", help="files or folders to list at start")
    parser.add_argument("--serve", type=int, metavar="PORT", help="no window, for development")
    args = parser.parse_args()
    session.add(args.paths)
    app.add_middleware(LocalOnly)
    app.native.on("drop", dropped)
    app.on_shutdown(session.close)
    options = {"reload": False, "show": False, "dark": None, "favicon": ICON, "title": "mdall", "show_welcome_message": False}
    if args.serve:
        ui.run(host="127.0.0.1", port=args.serve, **options)
    else:
        app.native.window_args["min_size"] = (820, 600)
        ui.run(host="127.0.0.1", native=True, window_size=(1180, 780), **options)


if __name__ in {"__main__", "__mp_main__"}:
    main()
