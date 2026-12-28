"""The desktop window."""

from __future__ import annotations

import argparse
import multiprocessing
import os
import tempfile
from pathlib import Path

# Set before NiceGUI loads, or it creates its folder in the current directory.
os.environ.setdefault("NICEGUI_STORAGE_PATH", str(Path(tempfile.gettempdir()) / "mdall-ui"))

from nicegui import app, core, ui
from nicegui.native import native

from ..core.resources import long_path
from .guard import LocalOnly
from .i18n import TEXTS, system_language
from .session import Session, TextFile

PAGE = 50
ICON = Path(__file__).with_name("mdall.ico")
COLORS = {
    "ok": "positive",
    "partial": "warning",
    "failed": "negative",
    "unsupported": "neutral",
    "skipped": "secondary",
    "conflict": "warning",
    "cancelled": "neutral",
    "running": "primary",
    "queued": "neutral",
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
    if path and long_path(Path(path)).exists():
        try:
            os.startfile(path)
        except OSError:
            try:
                os.startfile(str(long_path(Path(path))))
            except OSError:
                ui.notify(t("missing", path=path), type="warning")
    else:
        ui.notify(t("missing", path=path), type="warning")


def open_row(row_id: str) -> None:
    if row := session.rows.get(row_id):
        preview(row)


async def ask(question: str, *answers: str) -> str | None:
    """Show a question. The answers are names of texts, the first one is the suggested one."""
    with ui.dialog(value=True) as dialog, ui.card().style("max-width: 460px"):
        ui.label(question)
        with ui.row().classes("w-full justify-end gap-2"):
            for answer in reversed(answers):
                button = ui.button(t(answer), on_click=lambda answer=answer: dialog.submit(answer))
                button.props("no-caps unelevated autofocus" if answer == answers[0] else "no-caps flat")
    try:
        return await dialog
    finally:
        dialog.delete()


def warn_on_quit(unsaved: bool) -> None:
    """Closing the window asks first. The window lives in another process, which takes only calls of its methods."""
    if native.method_queue:
        native.method_queue.put(("__setattr__", ("confirm_close", unsaved), {}))


def preview(row: dict) -> None:
    if not row["output"]:
        return
    try:
        file = TextFile.open(row["output"])
    except OSError:
        ui.notify(t("missing", path=row["output"]), type="warning")
        return

    def unsaved() -> bool:
        return editor.value != file.text

    def follow() -> None:
        save_button.set_enabled(unsaved())
        state.set_text(t("unsaved") if unsaved() else "")
        warn_on_quit(unsaved())

    async def save() -> bool:
        if file.lossy or not unsaved():
            return True
        try:
            if file.changed_outside() and await ask(t("changed_outside"), "cancel", "overwrite") != "overwrite":
                return False
            file.save(editor.value)
        except OSError as e:
            ui.notify(t("not_saved", error=e.strerror or str(e)), type="negative", timeout=8000)
            return False
        follow()
        state.set_text(t("saved"))
        return True

    async def close() -> None:
        if unsaved():
            answer = await ask(t("ask_save", name=file.path.name), "save", "discard", "cancel")
            if answer not in ("save", "discard") or (answer == "save" and not await save()):
                return
        warn_on_quit(False)
        dialog.close()

    async def open_outside() -> None:
        if await save():
            open_path(row["output"])

    with (
        # Only `close` closes it, so that no text is lost with Esc or a click outside.
        ui.dialog(value=True).props("persistent no-shake") as dialog,
        ui.card().classes("w-full").style("max-width: 960px; height: 85vh") as card,
    ):
        dialog.on("hide", dialog.delete)
        # The first Esc closes the search panel of the editor, if it is open.
        card.on("keydown.esc", close, js_handler="(e) => { if (!e.defaultPrevented) emit(); }")
        with ui.row().classes("w-full items-center no-wrap"):
            ui.label(Path(row["output"]).name).classes("text-lg path grow")
            state = ui.label().classes("quiet").props('role="status"')
            save_button = ui.button(t("save"), icon="save", on_click=save).props("unelevated no-caps")
            save_button.set_visibility(not file.lossy)
            save_button.set_enabled(False)
            ui.button(t("open_file"), icon="open_in_new", on_click=open_outside).props("flat no-caps")
            ui.button(icon="close", on_click=close).props(f'flat round aria-label="{t("close")}"')
        if row["codes"]:
            ui.label(describe(row)).classes("quiet")
        if file.lossy:
            ui.label(t("read_only")).classes("warning")
        # The source as plain text: it is what an agent reads, and nothing in a document can run or load here.
        editor = ui.codemirror(file.text, on_change=follow, keymap={"Mod-s": save}, line_wrapping=True)
        editor.classes("md-source w-full grow").set_enabled(not file.lossy)


@ui.refreshable
def source_list() -> None:
    if not session.sources:
        return
    with ui.row().classes("w-full items-center justify-between"):
        ui.label(f"{t('sources')} ({len(session.sources)})").classes("font-semibold")
        clear = ui.button(t("clear"), on_click=lambda: change(session.sources.clear)).props("flat dense no-caps size=13px")
        clear.set_enabled(not session.running)
    with ui.column().classes("w-full gap-0").style("max-height: 26vh; overflow-y: auto; flex-wrap: nowrap; flex-shrink: 0"):
        for path in session.sources:
            with ui.row().classes("w-full items-center no-wrap gap-2"):
                ui.icon("folder" if long_path(path).is_dir() else "description").classes("quiet")
                ui.label(path.name or str(path)).classes("path grow").tooltip(str(path))
                remove = ui.button(
                    icon="close", color="neutral", on_click=lambda p=path: change(lambda: session.sources.remove(p))
                )
                remove.set_enabled(not session.running)
                remove.props(f'flat round dense size=sm aria-label="{t("remove")}: {path.name}"')


def change(action) -> None:
    if not session.running:
        action()
        source_list.refresh()


@ui.refreshable
def window() -> None:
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
        if was_running != session.running:
            source_list.refresh()
            for control in locked:
                control.set_enabled(not session.running)
        if session.error:
            key, values = session.error
            session.error = None
            ui.notify(t(key, **values), type="negative", multi_line=True, timeout=8000)
        convert.set_visibility(not session.running)
        convert.set_enabled(bool(session.sources))
        open_folder.set_visibility(session.folder is not None)
        stop.set_visibility(session.running)
        stop.set_enabled(not session.stopping)
        stop.set_text(t("stopping" if session.stopping else "stop"))
        total = len(session.rows)
        progress.set_visibility(session.running)
        progress.set_value(session.finished / total if total else 0)
        counter.set_text(t("progress" if session.running else "finished", done=session.finished, total=total) if total else "")
        if not (changed or force):
            return
        count = session.count
        if selected["status"] not in count:
            selected["status"] = None  # or the table would stay empty, with no chip left to clear the filter
        table.rows = [
            {
                "id": r["id"],
                "file": r["file"],
                "folder": r["file"][: r["file"].rfind("/") + 1],
                "name": r["file"][r["file"].rfind("/") + 1 :],
                "readable": bool(r["output"]),
                "state": t(f"status_{r['status']}"),
                "color": COLORS[r["status"]],
                "details": describe(r),
            }
            for r in (session.rows.values() if session.running else sorted(session.rows.values(), key=urgency))
            if selected["status"] in (None, r["status"])
        ]
        table.props(add="hide-bottom") if len(table.rows) <= PAGE else table.props(remove="hide-bottom")
        table.update()
        table.set_visibility(total > 0)
        empty.set_visibility(total == 0)
        for status, chip in chips.items():
            active = selected["status"] == status
            chip.set_visibility(count[status] > 0)
            chip.set_text(f"{t(f'status_{status}')} {count[status]}")
            chip.props(f"aria-pressed={str(active).lower()}")
            chip.props(remove="outline") if active else chip.props(add="outline")

    with ui.element("div").classes("shell"):
        with ui.column().classes("side"):
            with ui.row().classes("w-full items-start justify-between no-wrap"):
                with ui.column().classes("gap-1"):
                    ui.label("mdall").classes("brand").props('role="heading" aria-level="1"')
                    ui.label(t("tagline")).classes("quiet")
                language = ui.toggle(
                    {"it": "IT", "en": "EN"}, value=session.language or system_language(), on_change=set_language
                )
                language.classes("language").props(f'dense no-caps size=13px unelevated aria-label="{t("language")}"')
            with ui.column().classes("drop"):
                ui.label(t("drop")).classes("font-semibold")
                ui.label(t("drop_hint")).classes("quiet")
                with ui.row().classes("gap-2 justify-center"):
                    add_files = ui.button(t("add_files"), on_click=lambda: add(False))
                    add_folder = ui.button(t("add_folder"), on_click=lambda: add(True))
                    for button in (add_files, add_folder):
                        button.props("outline no-caps dense").classes("px-3")
            source_list()
            with ui.row().classes("w-full items-center no-wrap"):
                with ui.column().classes("gap-0 grow"):
                    ui.label(t("output")).classes("font-semibold")
                    output = ui.label(str(session.output or t("beside"))).classes("path quiet")
                    beside = ui.button(t("use_beside"), on_click=lambda: set_output(None)).props("flat no-caps dense size=13px")
                    beside.set_visibility(session.output is not None)
                choose = ui.button(t("choose"), on_click=choose_output).props("flat no-caps dense")
            ocr = ui.switch(t("ocr"), value=session.ocr, on_change=set_ocr).props("dense")
            force = ui.switch(t("force")).props("dense").bind_value(session, "force")
            with ui.column().classes("action"):
                with ui.element("div").props('role="status"'):
                    ui.label(t("force_warning")).classes("warning").bind_visibility_from(session, "force")
                convert = ui.button(t("convert"), on_click=start).props("unelevated no-caps size=16px").classes("w-full")
                stop = ui.button(t("stop"), color="negative", on_click=session.stop).props("outline no-caps size=16px")
                stop.classes("w-full")
            locked = [add_files, add_folder, beside, choose, ocr, force]
        with ui.column().classes("main"):
            with ui.row().classes("w-full items-center").style("min-height: 36px"):
                ui.label(t("results")).classes("text-xl font-semibold").props('role="heading" aria-level="2"')
                counter = ui.label().classes("quiet").props('role="status"')
                ui.space()
                open_folder = ui.button(t("open_folder"), icon="folder_open", on_click=lambda: open_path(str(session.folder)))
                open_folder.props("flat no-caps")
            progress = ui.linear_progress(show_value=False).props("rounded")
            with ui.row().classes("filters"):
                chips = {s: ui.chip(color=COLORS[s], on_click=lambda s=s: show(s)) for s in ORDER}
            empty = ui.label(t("results_empty")).classes("quiet")
            columns = [
                {"name": "file", "label": t("file"), "field": "file", "align": "left", "sortable": True},
                {"name": "state", "label": t("status"), "field": "state", "align": "left", "sortable": True},
                {"name": "details", "label": t("details"), "field": "details", "align": "left"},
            ]
            table = ui.table(columns=columns, rows=[], row_key="id", pagination=PAGE).classes("results w-full")
            table.props(f'flat bordered rows-per-page-label="{t("per_page")}"')
            table.props(":pagination-label='(a, b, n) => `${a}–${b} / ${n}`'")
            table.style("min-height: 0; overflow: auto")
            # The click on the name reaches the row: the button is there for the keyboard and screen readers.
            table.add_slot(
                "body-cell-file",
                '<q-td :props="props"><button v-if="props.row.readable" type="button" class="file">'
                '<span class="quiet">{{ props.row.folder }}</span><span class="name">{{ props.row.name }}</span></button>'
                '<template v-else><span class="quiet">{{ props.row.folder }}</span>{{ props.row.name }}</template></q-td>',
            )
            table.add_slot(
                "body-cell-state",
                '<q-td :props="props"><q-badge :color="props.row.color" outline>{{ props.value }}</q-badge></q-td>',
            )
            table.on("rowClick", lambda e: open_row(e.args[1]["id"]), [[], ["id"], None])
    tick(force=True)
    ui.timer(0.4, tick)


@ui.page("/", title="mdall")
def page() -> None:
    ui.colors(
        primary="#1f6b52", secondary="#4a6fa5", positive="#2c7a4b", negative="#b3372b", warning="#a86400", neutral="#5a635d"
    )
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
    core.sio.eio.max_http_buffer_size = 100_000_000  # or pasting a long text would cut the connection with the window
    options = {"reload": False, "show": False, "dark": None, "favicon": ICON, "title": "mdall", "show_welcome_message": False}
    if args.serve:
        ui.run(host="127.0.0.1", port=args.serve, **options)
    else:
        app.native.window_args["min_size"] = (820, 600)
        app.native.start_args["localization"] = {"global.quitConfirmation": t("ask_quit")}
        ui.run(host="127.0.0.1", native=True, window_size=(1180, 780), **options)


if __name__ in {"__main__", "__mp_main__"}:
    main()
