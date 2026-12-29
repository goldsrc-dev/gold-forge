"""Select a project blueprint and preview its details."""

from collections.abc import Sequence
from typing import ClassVar, override

from textual import on
from textual.app import ComposeResult
from textual.binding import Binding, BindingType
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.content import Content
from textual.geometry import Region
from textual.message import Message
from textual.strip import Strip
from textual.timer import Timer
from textual.widgets import Button, Footer, RadioButton, RadioSet, Static

from gold_forge.blueprint import Blueprint, ProjectSpec
from gold_forge.build import require_build_settings
from gold_forge.exceptions import BuildError
from gold_forge.git import display_repository
from gold_forge.i18n import current_language, gettext

from .header import WizardHeader
from .picker import PickerFrame, render_choice_lines
from .wizard import WizardScreen

__all__ = ["BlueprintSelected", "ProjectSelectScreen"]


class BlueprintSelected(Message):
    """Request the next step while keeping the project picker on the stack."""

    __slots__ = ("blueprint",)

    def __init__(self, blueprint: Blueprint) -> None:
        super().__init__()
        self.blueprint: Blueprint = blueprint


class _BlueprintButton(RadioButton):
    """A radio option that identifies its blueprint independently of the display title.

    Renders its label as literal text so brackets in project titles are not parsed as markup.
    """

    def __init__(self, blueprint: Blueprint, *, pressed: bool = False) -> None:
        project = blueprint.project
        label = project.title
        super().__init__(Content.from_text(label, markup=False), value=pressed)
        self.blueprint: Blueprint = blueprint

    @override
    def render_lines(self, crop: Region) -> list[Strip]:
        return render_choice_lines(super().render_lines, crop)


class _BlueprintList(RadioSet):
    """Select each blueprint as the keyboard cursor reaches it.

    RadioSet normally moves the cursor without changing the selection.
    Selecting on each move keeps the preview and Next in sync with the highlight.
    """

    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("down,right", "select_next", gettext("Next option"), show=False),
        Binding("up,left", "select_previous", gettext("Previous option"), show=False),
    ]

    def action_select_next(self) -> None:
        """Move to the next option, wrapping at the end, and select it."""
        self.action_next_button()
        self.action_toggle_button()

    def action_select_previous(self) -> None:
        """Move to the previous option, wrapping at the start, and select it."""
        self.action_previous_button()
        self.action_toggle_button()


class _BlueprintDetails(VerticalScroll):
    """Confirm a project with Enter while reading its preview."""

    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("enter", "screen.confirm", gettext("Select"), show=False),
    ]


class ProjectSelectScreen(WizardScreen):
    """Project picker that preserves the supplied order and preselects the first entry.

    Next and Enter select only projects with supported build settings.
    Quit exits the application. With no blueprints, Next is disabled and Quit receives focus.
    """

    TITLE: ClassVar[str | None] = gettext("Select Project")
    SUB_TITLE: ClassVar[str | None] = ""
    CSS_PATH = "project_select.tcss"
    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("q", "app.quit", gettext("Quit")),
        Binding("escape", "app.quit", gettext("Quit"), show=False),
    ]

    def __init__(
        self,
        blueprints: Sequence[Blueprint],
        *,
        name: str | None = None,
        id: str | None = None,  # noqa: A002 -- Matches Textual Screen API keyword argument
        classes: str | None = None,
    ) -> None:
        super().__init__(name=name, id=id, classes=classes)
        self._blueprints: tuple[Blueprint, ...] = tuple(blueprints)
        self._selected: Blueprint | None = None
        self._displayed_repo = ""
        self._copy_timer: Timer | None = None

    @override
    def compose(self) -> ComposeResult:
        selected = self._blueprints[0] if self._blueprints else None
        yield WizardHeader(1)
        with Vertical(id="main-container"):
            if selected is None:
                yield Static(gettext("No projects found."), id="empty-state", markup=False)
            else:
                with Horizontal(id="picker-split"):
                    blueprint_list = _BlueprintList(
                        *(_BlueprintButton(bp, pressed=bp == selected) for bp in self._blueprints),
                        id="blueprint-list",
                    )
                    frame = PickerFrame(blueprint_list, id="picker-frame")
                    frame.border_title = gettext("Projects")
                    yield frame
                    with _BlueprintDetails(id="details-panel"):
                        yield Static("", id="details-meta", markup=False)
                        with Horizontal(id="repo-row"):
                            yield Static("", id="details-repo", markup=False)
                            yield Button(
                                Content.from_text(gettext("[Copy]"), markup=False),
                                id="copy-repo-btn",
                                compact=True,
                                tooltip=gettext("Copy repository URL"),
                            )
                        yield Static("", id="details-description", markup=False)
            with Horizontal(id="action-bar"):
                yield Button(gettext("Quit"), id="quit-btn", action="app.quit", variant="default")
                yield Button(
                    gettext("Next >"),
                    id="next-btn",
                    variant="primary",
                    disabled=True,
                )
        yield Footer()

    @override
    def retranslate(self) -> None:
        super().retranslate()
        if not self._blueprints:
            self.query_one("#empty-state", Static).update(gettext("No projects found."))
            return
        self.query_one(PickerFrame).border_title = gettext("Projects")
        copy = self.query_one("#copy-repo-btn", Button)
        copy.tooltip = gettext("Copy repository URL")
        label = gettext("[Copied]") if self._copy_timer else gettext("[Copy]")
        copy.label = Content.from_text(label, markup=False)
        pressed = self.query_one(_BlueprintList).pressed_button
        self._render_project(
            pressed.blueprint if isinstance(pressed, _BlueprintButton) else self._blueprints[0]
        )

    def on_screen_resume(self) -> None:
        if not self._blueprints:
            self.query_one("#quit-btn", Button).focus()
        else:
            self.query_one("#blueprint-list", _BlueprintList).focus()

    @on(Button.Pressed, "#next-btn")
    def action_confirm(self) -> None:
        if self._selected is not None:
            self.sub_title = self._selected.project.title
            self.post_message(BlueprintSelected(self._selected))

    @on(RadioSet.Changed, "#blueprint-list")
    def _handle_blueprint_changed(self, event: RadioSet.Changed) -> None:
        if isinstance(event.pressed, _BlueprintButton):
            self.sub_title = ""
            self._show_project(event.pressed.blueprint)

    @on(Button.Pressed, "#copy-repo-btn")
    def _copy_repo_url(self, event: Button.Pressed) -> None:
        self.app.copy_to_clipboard(self._displayed_repo)
        if self._copy_timer is not None:
            self._copy_timer.stop()
        event.button.label = Content.from_text(gettext("[Copied]"), markup=False)
        self._copy_timer = self.set_timer(1, self._reset_copy_label)

    def _reset_copy_label(self) -> None:
        self.query_one("#copy-repo-btn", Button).label = Content.from_text(
            gettext("[Copy]"), markup=False
        )
        self._copy_timer = None

    @staticmethod
    def _format_meta(project: ProjectSpec) -> str:
        if project.min_tag is None:
            return ""
        return gettext("Minimum tag: {min_tag}").format(min_tag=project.min_tag)

    def _show_project(self, blueprint: Blueprint) -> None:
        if self._copy_timer is not None:
            self._copy_timer.stop()
            self._reset_copy_label()
        self.query_one(PickerFrame).reveal(blueprint.project.title)
        self._render_project(blueprint)
        self.query_one(_BlueprintDetails).scroll_home(animate=False)

    def _render_project(self, blueprint: Blueprint) -> None:
        project = blueprint.project
        meta = self._format_meta(project)
        try:
            require_build_settings(blueprint)
        except BuildError as exc:
            self._selected = None
            meta = f"{exc}\n\n{meta}"
        else:
            self._selected = blueprint

        self.query_one("#next-btn", Button).disabled = self._selected is None
        self.query_one("#details-panel").border_title = Content.from_text(
            gettext("Details"), markup=False
        )
        self.query_one("#details-meta", Static).update(meta)
        self._displayed_repo = display_repository(project.source_url)
        self.query_one("#details-repo", Static).update(
            gettext("Repository: {repo}").format(repo=self._displayed_repo)
        )
        self.query_one("#details-description", Static).update(
            project.localized_description(current_language())
            or gettext("(No description provided)")
        )
