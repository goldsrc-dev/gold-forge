"""Keep the wizard step and confirmed project visible between the icon and clock."""

from typing import override

from textual.content import Content
from textual.widgets import Header, Static

from gold_forge.i18n import gettext

__all__ = ["WizardHeader"]


class WizardHeader(Header):
    """Show the screen title as the action and its subtitle as literal project text."""

    def __init__(self, step: int) -> None:
        super().__init__(show_clock=True, id="header", icon="☰")
        self._step = step

    @override
    def format_title(self) -> Content:
        step = gettext("Step {step} of 4: {title}").format(step=self._step, title=self.screen_title)
        project = self.screen_sub_title
        if not project:
            return Content(step)

        full = Content(f"{step} • {project}")
        if full.cell_length <= self.query_one("HeaderTitle").size.width:
            return full
        return Content(f"{self._step}/4 • {project}")

    def on_resize(self) -> None:
        # Header watches title changes, but resizing can also change which text fits.
        self.query_one("HeaderTitle", Static).update(self.format_title())
