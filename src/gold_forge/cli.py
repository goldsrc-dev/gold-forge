"""Command-line interface and application entry point."""

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

from .blueprint import discover_blueprints
from .exceptions import GoldForgeError
from .i18n import gettext, set_language
from .preferences import Preferences
from .tui import run_tui

__all__ = ["main"]


def _build_cli_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="gold-forge",
        description=gettext("Automated build system for GoldSrc projects."),
    )
    parser.add_argument(
        "-b",
        "--blueprints-dir",
        type=Path,
        default=Path("blueprints"),
        help=gettext("Directory containing project blueprints (default: %(default)s)."),
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Discover the available projects and run the interactive build wizard.

    Args:
        argv: Command-line arguments. Defaults to sys.argv[1:].

    Returns:
        Process exit code: 0 on success, 1 on operational error.

    Raises:
        SystemExit: If command-line argument parsing fails or help is requested.
    """
    set_language(Preferences.load().language)
    parser = _build_cli_parser()
    args = parser.parse_args(args=argv)
    blueprints_dir: Path = args.blueprints_dir

    try:
        blueprints = discover_blueprints(blueprints_dir)
        run_tui(blueprints.values())
    except GoldForgeError as err:
        print(gettext("Error: {error}").format(error=err), file=sys.stderr)
        return 1

    return 0
