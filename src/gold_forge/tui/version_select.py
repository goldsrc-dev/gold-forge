"""Choose the Git ref for a project without modifying its manifest."""

from typing import ClassVar, Literal, override

from textual import on, work
from textual.app import ComposeResult
from textual.binding import Binding, BindingType
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.content import Content
from textual.message import Message
from textual.widgets import Button, Footer, Input, RadioButton, RadioSet, Select, Static

from gold_forge import git
from gold_forge.blueprint import ProjectSpec, SourceKind
from gold_forge.exceptions import GoldForgeError
from gold_forge.i18n import gettext, retranslate

from .header import WizardHeader
from .wizard import WizardScreen

__all__ = ["VersionSelectScreen", "VersionSelected"]

type _TagState = Literal["idle", "loading", "loaded", "failed"]


class VersionSelected(Message):
    """Request the next step while keeping the version picker on the stack."""

    __slots__ = ("kind", "ref")

    def __init__(self, ref: str, *, kind: SourceKind = "default") -> None:
        super().__init__()
        self.ref: str = ref
        self.kind: SourceKind = kind


class VersionSelectScreen(WizardScreen):
    """Post VersionSelected when the user confirms a nonempty Git ref.

    Back dismisses this screen. Quit exits the application. Selecting Release
    tag starts a lookup on demand. A failed lookup can be retried. Switching
    modes preserves the selected tag until the screen closes.
    Custom refs must pass ProjectSpec validation. The wizard does not check
    whether a branch or commit exists in the repository.
    """

    TITLE: ClassVar[str | None] = gettext("Select Source Version")
    SUB_TITLE: ClassVar[str | None] = ""
    CSS_PATH = "version_select.tcss"
    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("escape", "back", gettext("Back")),
        Binding("q", "app.quit", gettext("Quit")),
    ]

    def __init__(self, project: ProjectSpec) -> None:
        super().__init__()
        self.sub_title = project.title
        self._project = project
        self._tag_status: str | Exception = ""
        self._tag_state: _TagState = "idle"
        self._tag_mode = RadioButton(gettext("Release tag"), id="radio-tag")
        self._commit_mode = RadioButton(gettext("Commit or branch"), id="radio-commit")
        self._tags = Select[str | None](
            [(gettext("Select a tag"), "")],
            prompt=gettext("Select a tag"),
            allow_blank=False,
            id="tags-select",
            disabled=True,
        )
        self._ref = Input(
            placeholder=gettext("Enter a commit hash or branch name…"),
            id="commit-input",
        )
        self._ref_frame = Vertical(self._ref, id="commit-frame", disabled=True)

    @override
    def compose(self) -> ComposeResult:
        yield WizardHeader(2)
        with Vertical(id="main-container"):
            with VerticalScroll(id="version-picker"):
                with RadioSet(id="version-radioset"):
                    yield RadioButton(
                        "",
                        id="radio-latest",
                        value=True,
                    )
                    yield self._tag_mode
                    yield self._commit_mode
                yield Static("", id="tag-status", markup=False)
                yield Button(gettext("Retry"), id="retry-btn")
                yield self._tags
                yield self._ref_frame
            with Horizontal(id="action-bar"):
                yield Button(gettext("Quit"), id="quit-btn", action="app.quit")
                yield Button(gettext("< Back"), id="back-btn")
                yield Button(gettext("Next >"), id="next-btn", variant="primary")
        yield Footer()

    def on_mount(self) -> None:
        self.query_one(RadioSet).focus()

    @override
    def retranslate(self) -> None:
        super().retranslate()
        self.query_one("#radio-latest", RadioButton).label = Content.from_text(
            gettext("Default revision ({source_ref})").format(source_ref=self._project.source_ref),
            markup=False,
        )
        self._tag_mode.label = gettext("Release tag")
        self._commit_mode.label = gettext("Commit or branch")
        self._ref.placeholder = gettext("Enter a commit hash or branch name…")
        self.query_one("#retry-btn", Button).label = gettext("Retry")
        self._tags.prompt = gettext("Select a tag")
        if self._tag_state == "loading":
            self._set_tag_prompt(gettext("Loading tags..."), None)
        elif not self._tags.value or self._tags.value is Select.NULL:
            self._set_tag_prompt(gettext("Select a tag"))
        self._render_tag_status()
        self._sync_controls()

    @on(Button.Pressed, "#back-btn")
    def action_back(self) -> None:
        self.dismiss(None)

    @on(Button.Pressed, "#next-btn")
    @on(Input.Submitted)
    def _confirm(self) -> None:
        kind, ref = self._selection()
        if ref:
            self.post_message(VersionSelected(ref, kind=kind))

    @on(RadioSet.Changed)
    @on(Select.Changed)
    @on(Input.Changed)
    def _selection_changed(self, event: RadioSet.Changed | Select.Changed | Input.Changed) -> None:
        if self._tag_mode.value and self._tag_state == "idle":
            self._request_tags()
            return
        self._sync_controls()
        if isinstance(event, RadioSet.Changed) and self._commit_mode.value:
            self._ref.focus(scroll_visible=False)
            self._ref_frame.scroll_visible(animate=False, immediate=True)

    @on(Button.Pressed, "#retry-btn")
    def _request_tags(self) -> None:
        self._set_tag_prompt(gettext("Loading tags..."), None)
        self._set_tag_status("loading", "")
        self._load_tags()

    def _selection(self) -> tuple[SourceKind, str]:
        if self._commit_mode.value:
            value = self._ref.value
            return "custom", value.strip() if ProjectSpec.is_valid_ref(value) else ""
        if self._tag_mode.value:
            tag = self._tags.value
            return "tag", tag if isinstance(tag, str) else ""
        return self._project.source_kind, self._project.source_ref

    def _set_tag_prompt(self, text: str, value: str | None = "") -> None:
        previous = self._tags.value
        self._tags.set_options([(Content.from_text(text, markup=False), value)])
        if previous == value:
            # A translated prompt has the same value, so Select skips its label update.
            self._tags.mutate_reactive(type(self._tags).value)

    def _set_tag_status(self, state: _TagState, text: str | Exception) -> None:
        self._tag_state = state
        self._tag_status = text
        self._render_tag_status()
        self._sync_controls()

    def _render_tag_status(self) -> None:
        minimum = self._project.min_tag
        self._tags.border_title = (
            Content.from_text(
                gettext("Release tag (minimum {minimum}):").format(minimum=minimum), markup=False
            )
            if minimum and self._tag_state == "loaded" and not self._tag_status
            else gettext("Release tag:")
        )
        text = retranslate(self._tag_status)
        status = self.query_one("#tag-status", Static)
        status.update(text)
        status.display = bool(text)

    def _sync_controls(self) -> None:
        _, ref = self._selection()
        modes = self.query_one(RadioSet)
        if modes.pressed_button is not None:
            modes.border_title = modes.pressed_button.label
        subtitle = ref if self._tag_mode.value else ""
        if self._commit_mode.value:
            subtitle = self._ref.value.strip()
        modes.border_subtitle = Content.from_text(subtitle, markup=False)
        self._ref_frame.border_title = (
            gettext("Invalid branch or commit")
            if self._commit_mode.value and self._ref.value.strip() and not ref
            else gettext("Commit or branch:")
        )
        self._tags.disabled = not self._tag_mode.value or not ref
        self._ref_frame.disabled = not self._commit_mode.value
        self.query_one("#retry-btn").display = self._tag_mode.value and self._tag_state == "failed"
        self.query_one("#next-btn", Button).disabled = not ref

    @work
    async def _load_tags(self) -> None:
        minimum = self._project.min_tag
        try:
            tags = await git.list_tags(self._project.source_url, minimum)
        except GoldForgeError as exc:
            self._set_tag_prompt(gettext("Select a tag"))
            self._set_tag_status("failed", exc)
            return

        tags = [tag for tag in tags if ProjectSpec.is_valid_tag(tag)]
        if tags:
            self._tags.set_options((Content.from_text(tag, markup=False), tag) for tag in tags)
            text = ""
        else:
            self._set_tag_prompt(gettext("Select a tag"))
            text = (
                gettext("No matching tags at or above {minimum}.").format(minimum=minimum)
                if minimum
                else gettext("No tags found.")
            )
        self._set_tag_status("loaded", text)
