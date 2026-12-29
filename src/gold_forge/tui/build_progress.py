"""Show the running build and its result without blocking the wizard."""

from contextlib import suppress
from typing import ClassVar, override

from textual import events, on, work
from textual.app import ComposeResult
from textual.binding import Binding, BindingType
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.message import Message
from textual.widgets import Button, Footer, RichLog, Static
from textual.worker import Worker, WorkerCancelled, WorkerState

from gold_forge.blueprint import Blueprint
from gold_forge.build import BuildProgress, BuildResult, PreparedSources, build
from gold_forge.exceptions import BuildError
from gold_forge.i18n import gettext, retranslate

from .header import WizardHeader
from .wizard import WizardScreen

__all__ = ["BuildProgressScreen", "FinishRequested"]


class FinishRequested(Message):
    """Return to project selection after reviewing a build."""


class BuildProgressScreen(WizardScreen):
    """Run one build. Stop returns to the patch picker after cleanup."""

    TITLE: ClassVar[str | None] = gettext("Build Progress")
    SUB_TITLE: ClassVar[str | None] = ""
    CSS_PATH = "build_progress.tcss"
    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("escape", "stop", gettext("Stop")),
        Binding("q", "app.quit", gettext("Quit")),
    ]

    def __init__(self, blueprint: Blueprint, sources: PreparedSources | None = None) -> None:
        super().__init__()
        self.VERTICAL_BREAKPOINTS = [(0, "-short"), (26, "-tall")]
        self.sub_title = blueprint.project.title
        self._blueprint = blueprint
        self._sources = sources
        self._stage = gettext("Starting build…")
        self._result: BuildResult | BuildError | None = None
        self._worker: Worker[None] | None = None

    @override
    def compose(self) -> ComposeResult:
        yield WizardHeader(4)
        with Vertical(id="main-container"):
            yield RichLog(id="log-view", max_lines=5000, min_width=1, wrap=True, markup=False)
            with Vertical(id="build-status") as status:
                status.border_title = gettext("Status")
                with Horizontal(id="stage-container"):
                    yield Static(gettext("Starting build…"), id="stage-label", markup=False)
                    yield Static("", id="stage-progress", markup=False)
                with VerticalScroll(id="summary"):
                    yield Static("", id="summary-label", markup=False)
            with Horizontal(id="action-bar"):
                yield Button(gettext("Quit"), id="quit-btn", action="app.quit")
                yield Button(gettext("Stop"), id="stop-btn", variant="warning")
                yield Button(gettext("< Back"), id="back-btn")
                yield Button(gettext("Finish"), id="finish-btn", variant="primary")
        yield Footer()

    def on_mount(self) -> None:
        log = self.query_one(RichLog)
        log.focus()
        self._worker = self._run_build()

    @override
    def retranslate(self) -> None:
        super().retranslate()
        self.query_one(RichLog).border_title = gettext("Build log")
        self.query_one("#build-status").border_title = gettext("Status")
        self.query_one("#stop-btn", Button).label = gettext("Stop")
        self.query_one("#finish-btn", Button).label = gettext("Finish")
        self.query_one("#stage-label", Static).update(retranslate(self._stage))
        if self._result is not None:
            self._render_summary(self._result)

    async def stop_build(self) -> None:
        """Wait for cancellation and cleanup even if Stop was already pressed."""
        self.action_stop()
        if self._worker is not None:
            with suppress(WorkerCancelled):
                await self._worker.wait()

    @on(Button.Pressed, "#stop-btn")
    def action_stop(self) -> None:
        if self._worker is not None and self._can_stop:
            self.query_one("#stop-btn", Button).disabled = True
            self._set_stage(gettext("Stopping…"))
            self._worker.cancel()
            self.refresh_bindings()

    @override
    def check_action(self, action: str, parameters: tuple[object, ...]) -> bool | None:
        if action == "stop":
            return self._can_stop
        return super().check_action(action, parameters)

    @on(events.ScreenResume)
    @on(Worker.StateChanged)
    def _return_after_stop(self) -> None:
        # Textual dismisses the top screen, which may still be the command palette
        if (
            self._worker is not None
            and self._worker.state == WorkerState.CANCELLED
            and self.app.screen is self
        ):
            self.dismiss()

    @on(Button.Pressed, "#back-btn")
    def _back(self) -> None:
        self.dismiss()

    @on(Button.Pressed, "#finish-btn")
    def _finish(self) -> None:
        self.post_message(FinishRequested())

    @property
    def _can_stop(self) -> bool:
        return (
            self._worker is not None and self._worker.is_running and not self._worker.is_cancelled
        )

    @work
    async def _run_build(self) -> None:
        log = self.query_one(RichLog)

        def append_log(line: str) -> None:
            log.write(line)

        try:
            result = await build(
                self._blueprint,
                sources=self._sources,
                on_progress=self._update_progress,
                on_log=append_log,
            )
        except BuildError as exc:
            self._show_result(exc)
        else:
            self._show_result(result)

    def _show_result(self, result: BuildResult | BuildError) -> None:
        self._result = result
        if isinstance(result, BuildError):
            self.add_class("failed")
            self._set_stage(gettext("Build failed"))
        else:
            self._set_stage(gettext("Build completed successfully"))
        self._render_summary(result)
        self.add_class("finished")
        self.query_one("#finish-btn", Button).focus()
        self.refresh_bindings()

    def _render_summary(self, result: BuildResult | BuildError) -> None:
        if isinstance(result, BuildError):
            summary = retranslate(result)
        else:
            summary = gettext("Artifacts: {artifacts_dir}").format(
                artifacts_dir=result.artifacts_dir
            )
        if result.log_path is not None:
            summary += "\n" + gettext("Log file: {log_path}").format(log_path=result.log_path)

        self.query_one("#summary-label", Static).update(summary)

    def _update_progress(self, event: BuildProgress) -> None:
        self._set_stage(event.stage, event.progress)

    def _set_stage(self, stage: str, progress: str = "") -> None:
        self._stage = stage
        self.query_one("#stage-label", Static).update(stage)
        self.query_one("#stage-progress", Static).update(progress)
