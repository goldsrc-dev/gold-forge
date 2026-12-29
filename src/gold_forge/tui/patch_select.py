"""Choose patches for the selected source version."""

from contextlib import AsyncExitStack, suppress
from typing import ClassVar, override

from textual import on, work
from textual.app import ComposeResult
from textual.binding import Binding, BindingType
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.content import Content
from textual.events import Click
from textual.geometry import Region
from textual.message import Message
from textual.strip import Strip
from textual.widgets import Button, Footer, LoadingIndicator, SelectionList, Static
from textual.worker import Worker, WorkerCancelled

from gold_forge.blueprint import Blueprint, PatchSpec
from gold_forge.build import BuildProgress, PreparedSources, prepare_patches
from gold_forge.exceptions import GoldForgeError
from gold_forge.i18n import current_language, gettext, retranslate

from .header import WizardHeader
from .picker import PickerFrame, render_choice_lines
from .wizard import WizardScreen

__all__ = ["PatchSelectScreen", "PatchesSelected"]


class PatchesSelected(Message):
    """Request the next step with the checked patches, including an empty set."""

    __slots__ = ("patches",)

    def __init__(self, patches: frozenset[PatchSpec]) -> None:
        super().__init__()
        self.patches: frozenset[PatchSpec] = patches


class _PatchList(SelectionList[PatchSpec]):
    @override
    def render_lines(self, crop: Region) -> list[Strip]:
        return render_choice_lines(super().render_lines, crop)

    def on_click(self, event: Click) -> None:
        # The checkbox stays pinned to the viewport as the list scrolls beneath it.
        viewport = self.screen.query_one(PickerFrame).scrollable_content_region
        if event.screen_x - viewport.x < 3:
            return
        event.prevent_default()
        index = event.style.meta.get("option")
        if index is not None:
            self.highlighted = index


class PatchSelectScreen(WizardScreen):
    """Own the clean checkout across build attempts until this screen closes."""

    TITLE: ClassVar[str | None] = gettext("Select Patches")
    SUB_TITLE: ClassVar[str | None] = ""
    CSS_PATH = "patch_select.tcss"
    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("escape", "back", gettext("Back")),
        Binding("q", "app.quit", gettext("Quit")),
    ]

    def __init__(self, blueprint: Blueprint) -> None:
        super().__init__()
        self.sub_title = blueprint.project.title
        self._blueprint = blueprint
        self._workspace = AsyncExitStack()
        self._loader: Worker[None] | None = None
        self.sources: PreparedSources | None = None
        self._choices = _PatchList(id="patch-list")
        self._indicator = LoadingIndicator()
        self._progress: BuildProgress | None = None
        self._error: Exception | None = None
        self._status = Static("", id="patch-status", markup=False)
        self._next = Button(gettext("Next >"), id="next-btn", variant="primary", disabled=True)

    @override
    def compose(self) -> ComposeResult:
        yield WizardHeader(3)
        with Vertical(id="main-container"):
            with Vertical(id="empty-state", classes="-preparing") as panel:
                panel.border_title = gettext("Preparing sources")
                yield self._indicator
                yield self._status
            with Horizontal(id="picker-split"):
                yield PickerFrame(self._choices, id="picker-frame")
                with VerticalScroll(id="details-panel"):
                    yield Static("", id="details-meta", markup=False)
                    yield Static("", id="details-description", markup=False)
            with Horizontal(id="action-bar"):
                yield Button(gettext("Quit"), id="quit-btn", action="app.quit")
                yield Button(gettext("< Back"), id="back-btn")
                yield self._next
        yield Footer()

    def on_mount(self) -> None:
        self.query_one("#picker-split").display = False
        self._loader = self._load_patches()

    @override
    def retranslate(self) -> None:
        super().retranslate()
        self.query_one(PickerFrame).border_title = gettext("Patches")
        self.query_one("#details-panel").border_title = gettext("Details")
        panel = self.query_one("#empty-state")
        panel.border_title = (
            gettext("Preparing sources") if panel.has_class("-preparing") else gettext("Patches")
        )
        self._render_status()
        for index in range(self._choices.option_count):
            patch = self._choices.get_option_at_index(index).value
            title, _ = patch.localized(current_language())
            prompt = Content.from_text(title, markup=False)
            self._choices.replace_option_prompt_at_index(index, prompt)
        self._choices.refresh(layout=True)
        if self._choices.highlighted is not None:
            self._show_patch(self._choices.get_option_at_index(self._choices.highlighted).value)

    async def on_unmount(self) -> None:
        await self.stop_preparation()
        await self._workspace.aclose()

    async def stop_preparation(self) -> None:
        """Wait for pending Git commands and their cleanup before leaving the picker."""
        if self._loader is None:
            return
        if self._loader.is_running and not self._loader.is_cancelled:
            self._loader.cancel()
        with suppress(WorkerCancelled):
            await self._loader.wait()

    @on(Button.Pressed, "#back-btn")
    def action_back(self) -> None:
        self.dismiss()

    @on(Button.Pressed, "#next-btn")
    def _confirm(self) -> None:
        if not self._next.disabled:
            self.post_message(PatchesSelected(frozenset(self._choices.selected)))

    @on(SelectionList.SelectionHighlighted)
    def _preview(self, event: SelectionList.SelectionHighlighted[PatchSpec]) -> None:
        self._show_patch(event.selection.value)

    def _show_patch(self, patch: PatchSpec) -> None:
        title, description = patch.localized(current_language())
        self.query_one(PickerFrame).reveal(title)
        metadata: list[str] = []
        if patch.author:
            metadata.append(gettext("Author: {author}").format(author=patch.author))
        if patch.version:
            metadata.append(gettext("Version: {version}").format(version=patch.version))
        if patch.date:
            metadata.append(gettext("Date: {date}").format(date=patch.date))
        self.query_one("#details-meta", Static).update("\n".join(metadata))
        self.query_one("#details-description", Static).update(description)
        self.query_one("#details-panel", VerticalScroll).scroll_home(animate=False)

    def _render_status(self) -> None:
        if self._error:
            text = gettext("Cannot check patches: {error}").format(error=retranslate(self._error))
        elif not self._next.disabled:
            # Preparation can finish without a checkout when no ref pattern matches
            text = gettext("No compatible patches for {source_ref}.").format(
                source_ref=self._blueprint.project.source_ref
            )
        elif self._progress:
            text = f"{retranslate(self._progress.stage)} {self._progress.progress}".rstrip()
        else:
            text = gettext("Preparing sources…")
        self._status.update(text)

    @work
    async def _load_patches(self) -> None:
        def progress(event: BuildProgress) -> None:
            self._progress = event
            self._render_status()

        panel = self.query_one("#empty-state")
        try:
            self.sources = await self._workspace.enter_async_context(
                prepare_patches(self._blueprint, progress)
            )
        except (GoldForgeError, OSError) as exc:
            self._error = exc
            self._render_status()
            return
        finally:
            panel.border_title = gettext("Patches")
            panel.remove_class("-preparing")
            self._indicator.remove()

        self._next.disabled = False
        if self.sources and self.sources.patches:
            self._choices.add_options(
                (Content.from_text(p.localized(current_language())[0], markup=False), p, p.enabled)
                for p in self.sources.patches
            )
            panel.display = False
            self.query_one("#picker-split").display = True
            self._choices.highlighted = 0
            self._choices.focus()
        else:
            self._render_status()
            self._next.focus()
