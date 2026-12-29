"""Refresh shared wizard controls without remounting the screen."""

from dataclasses import replace
from typing import override

from textual.binding import ActiveBinding
from textual.screen import Screen
from textual.widgets import Button

from gold_forge.i18n import gettext, retranslate

__all__ = ["WizardScreen"]


class WizardScreen(Screen[None]):
    """Keep class-level titles and bindings in sync with the active catalog."""

    @property
    @override
    def active_bindings(self) -> dict[str, ActiveBinding]:
        bindings = super().active_bindings
        for key, active in bindings.items():
            binding = active.binding
            text = retranslate(binding.description)
            if text != binding.description:
                bindings[key] = active._replace(binding=replace(binding, description=text))
        return bindings

    def on_mount(self) -> None:
        self.retranslate()

    def retranslate(self) -> None:
        """Refresh labels without changing the selected data or starting workers."""
        self.title = retranslate(self.TITLE or "")
        self.query_one("#quit-btn", Button).label = gettext("Quit")
        for button in self.query("#back-btn").results(Button):
            button.label = gettext("< Back")
        for button in self.query("#next-btn").results(Button):
            button.label = gettext("Next >")
        self.refresh_bindings()
