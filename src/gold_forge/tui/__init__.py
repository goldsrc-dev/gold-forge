"""Configure and run project builds in the terminal.

Use run_tui for a blocking prompt that checks the terminal first.
Instantiate GoldForgeApp to run the wizard directly with Textual.
"""

from .app import GoldForgeApp, run_tui

__all__ = [
    "GoldForgeApp",
    "run_tui",
]
