"""Horizontal viewport for the wizard's single-line choices."""

from collections.abc import Callable
from typing import override

from textual.containers import HorizontalScroll
from textual.content import Content
from textual.geometry import Region
from textual.strip import Strip

__all__ = ["PickerFrame", "render_choice_lines"]

# Both Textual toggles occupy three cells followed by a space.
_TOGGLE_WIDTH = 4


def render_choice_lines(render: Callable[[Region], list[Strip]], crop: Region) -> list[Strip]:
    """Keep the native toggle and its click metadata when cropping scrolled labels."""
    if not crop.x:
        return render(crop)
    lines = render(Region(0, crop.y, crop.right, crop.height))
    return [
        Strip.join((line.crop(0, _TOGGLE_WIDTH), line.crop(crop.x + _TOGGLE_WIDTH)))
        for line in lines
    ]


class PickerFrame(HorizontalScroll, can_focus=False):
    """Keep the frame fixed while the list handles focus and vertical navigation."""

    _label_end = 0

    def reveal(self, title: str) -> None:
        """Show the highlighted label's end, returning to the start for short rows."""
        self._label_end = _TOGGLE_WIDTH + Content.from_text(title, markup=False).cell_length
        self.call_after_refresh(self._scroll_to_label)

    @override
    def action_page_left(self) -> None:
        self.scroll_relative(x=-self._page_width())

    @override
    def action_page_right(self) -> None:
        self.scroll_relative(x=self._page_width())

    def on_descendant_focus(self) -> None:
        self.call_after_refresh(self._scroll_to_label)

    def on_resize(self) -> None:
        self._scroll_to_label()

    def _page_width(self) -> int:
        # Overlap one cell so a wide glyph split at the edge appears on the next page.
        return max(1, self.scrollable_content_region.width - _TOGGLE_WIDTH - 1)

    def _scroll_to_label(self) -> None:
        self.scroll_to(
            x=max(0, self._label_end - self.scrollable_content_region.width),
            animate=False,
            immediate=True,
        )
