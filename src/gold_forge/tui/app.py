"""Run the interactive build wizard."""

import sys
from collections.abc import Iterable
from dataclasses import replace
from functools import partial
from typing import Any, override

from textual import on, work
from textual.app import App, SystemCommand
from textual.screen import Screen
from textual.theme import Theme

from gold_forge.blueprint import Blueprint, index_blueprints
from gold_forge.exceptions import TuiEnvironmentError
from gold_forge.i18n import gettext, set_language
from gold_forge.preferences import Preferences

from .build_progress import BuildProgressScreen, FinishRequested
from .patch_select import PatchesSelected, PatchSelectScreen
from .project_select import BlueprintSelected, ProjectSelectScreen
from .version_select import VersionSelected, VersionSelectScreen
from .wizard import WizardScreen

__all__ = [
    "GoldForgeApp",
    "run_tui",
]


class GoldForgeApp(App[None]):
    """Configure and run builds until the user quits.

    Args:
        blueprints: Projects to offer. The app consumes the iterable once
            during construction, so later changes to the input have no effect.
    """

    TITLE: str | None = "GoldForge"
    CSS_PATH = "app.tcss"

    def __init__(self, blueprints: Iterable[Blueprint]) -> None:
        super().__init__()
        self._preferences = Preferences.load()
        set_language(self._preferences.language)
        self.sub_title = gettext("GoldSrc Project Builder")
        if self._preferences.theme not in self.available_themes:
            self._preferences.theme = "flexoki"
        self.theme = self._preferences.theme
        self.HORIZONTAL_BREAKPOINTS = [(0, "-narrow"), (60, "-wide")]
        self._selected_blueprint: Blueprint | None = None
        self._blueprints: tuple[Blueprint, ...] = tuple(
            sorted(
                index_blueprints(blueprints).values(),
                key=lambda bp: (bp.project.title.casefold(), bp.project.name.casefold()),
            )
        )

    def on_mount(self) -> None:
        self.theme_changed_signal.subscribe(self, self._theme_changed)
        self.push_screen(ProjectSelectScreen(self._blueprints))

    @property
    def blueprints(self) -> tuple[Blueprint, ...]:
        """Return the immutable snapshot of blueprints in display order.

        Projects sort by title, then by project ID, both ignoring case.
        """
        return self._blueprints

    @override
    def get_system_commands(self, screen: Screen[Any]) -> Iterable[SystemCommand]:
        yield from super().get_system_commands(screen)
        yield SystemCommand(gettext("Language"), gettext("Change language"), self._choose_language)

    @override
    async def action_quit(self) -> None:
        for screen in reversed(self.screen_stack):
            if isinstance(screen, BuildProgressScreen | PatchSelectScreen):
                self._quit_after_cleanup(screen)
                return
        self.exit()

    @on(BlueprintSelected)
    def _on_project_selected(self, event: BlueprintSelected) -> None:
        if not isinstance(self.screen, ProjectSelectScreen):
            return

        self._selected_blueprint = event.blueprint
        self.push_screen(VersionSelectScreen(event.blueprint.project))

    @on(VersionSelected)
    def _on_version_selected(self, event: VersionSelected) -> None:
        blueprint = self._selected_blueprint
        if not isinstance(self.screen, VersionSelectScreen) or blueprint is None:
            return

        project = replace(blueprint.project, source_ref=event.ref, source_kind=event.kind)
        self._selected_blueprint = replace(blueprint, project=project)
        self.push_screen(PatchSelectScreen(self._selected_blueprint))

    @on(PatchesSelected)
    def _on_patches_selected(self, event: PatchesSelected) -> None:
        blueprint = self._selected_blueprint
        if not isinstance(self.screen, PatchSelectScreen) or blueprint is None:
            return

        configured = blueprint.with_selected_patches(event.patches)
        self.push_screen(BuildProgressScreen(configured, self.screen.sources))

    @on(FinishRequested)
    def _on_finish_requested(self) -> None:
        if not isinstance(self.screen, BuildProgressScreen):
            return
        self._selected_blueprint = None
        while len(self.screen_stack) > 1 and not isinstance(self.screen, ProjectSelectScreen):
            self.pop_screen()

    def _theme_changed(self, theme: Theme) -> None:
        if theme.name != self._preferences.theme:
            self._preferences.theme = theme.name
            self._save_preferences()

    def _choose_language(self) -> None:
        tags: dict[str, str] = {}
        for blueprint in self._blueprints:
            tags.update((t.language.lower(), t.language) for t in blueprint.project.translations)
            tags.update(
                (t.language.lower(), t.language)
                for patch in blueprint.patches
                for t in patch.translations
            )
        languages = {"en": "English", "ru": "Русский"}
        for tag in sorted(tags.keys() - languages.keys()):
            languages[tags[tag]] = tags[tag]
        self.search_commands(
            [(label, partial(self._change_language, tag)) for tag, label in languages.items()],
            placeholder=gettext("Search for languages…"),
        )

    def _change_language(self, language: str) -> None:
        set_language(language)
        self._preferences.language = language
        self.sub_title = gettext("GoldSrc Project Builder")
        for screen in self.screen_stack:
            if isinstance(screen, WizardScreen):
                screen.retranslate()
        self._save_preferences()

    def _save_preferences(self) -> None:
        try:
            self._preferences.save()
        except OSError:
            self.notify(gettext("Could not save preferences."), severity="warning")

    @work
    async def _quit_after_cleanup(self, screen: BuildProgressScreen | PatchSelectScreen) -> None:
        if isinstance(screen, BuildProgressScreen):
            await screen.stop_build()
        else:
            await screen.stop_preparation()
        self.exit()


def _is_tty(stream: object) -> bool:
    """Treat missing streams and failed terminal checks as non-interactive."""
    isatty = getattr(stream, "isatty", None)
    if not callable(isatty):
        return False
    try:
        return bool(isatty())
    except OSError, ValueError:
        return False


def run_tui(blueprints: Iterable[Blueprint]) -> None:
    """Show each build result in the wizard and block until the user quits.

    Raises:
        TuiEnvironmentError: If a terminal is unavailable or Textual reports failure.
    """
    if not (_is_tty(sys.stdin) and _is_tty(sys.stdout)):
        raise TuiEnvironmentError(
            gettext(
                "Run GoldForge in an interactive terminal with stdin and stdout connected to a TTY."
            )
        )
    app = GoldForgeApp(blueprints)
    app.run()
    # Textual can report a fatal error without raising it from run().
    if app.return_code:
        raise TuiEnvironmentError(gettext("The build wizard exited with an error."))
