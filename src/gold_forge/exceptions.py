"""Domain exception hierarchy."""

from pathlib import Path

__all__ = [
    "BlueprintDiscoveryError",
    "BlueprintValidationError",
    "BuildError",
    "GoldForgeError",
    "TuiEnvironmentError",
]


class GoldForgeError(Exception):
    """Base exception for all domain errors."""


class BlueprintDiscoveryError(GoldForgeError):
    """Raised when the blueprints directory cannot be accessed or traversed."""


class BlueprintValidationError(GoldForgeError):
    """Raised when a blueprint manifest is missing or invalid."""


class BuildError(GoldForgeError):
    """Build failure with an optional diagnostic log.

    The log_path attribute is None if the build failed before opening the log.
    A path can point to an incomplete log if writing or closing it failed.
    """

    def __init__(self, message: str, *, log_path: Path | None = None) -> None:
        super().__init__(message)
        self.log_path = log_path


class TuiEnvironmentError(GoldForgeError):
    """Raised when the terminal environment cannot host the interactive TUI."""
