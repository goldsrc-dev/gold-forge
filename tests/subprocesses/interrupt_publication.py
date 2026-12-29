"""Interrupt a real publication at a chosen filesystem operation."""

import asyncio
import os
import shutil
import sys
from pathlib import Path
from unittest.mock import patch

from gold_forge import build as builder
from gold_forge.blueprint import Blueprint


async def _command(*args: str, **_kwargs: object) -> None:
    if args[:2] == ("docker", "cp") and ":/workspace/" in args[2]:
        await asyncio.to_thread(Path(args[3]).write_bytes, b"new")


def _interrupt_removal(path: Path) -> None:
    (path / "old").unlink()
    os._exit(42)


def main(mode: str) -> None:
    target = Path.cwd() / "dist/demo"
    rename = Path.rename

    def interrupt(path: Path, destination: Path) -> Path:
        result = rename(path, destination)
        if path == target:
            if mode == "before":
                os._exit(42)
            if mode == "pause":
                print("locked", flush=True)
                input()
        if destination == target and mode == "after":
            os._exit(42)
        return result

    blueprint = Blueprint.from_mapping(
        {
            "project": {"name": "demo", "source_url": "repo", "source_ref": "main"},
            "build": {"build_system": "cmake", "artifacts": {"a": "result"}},
        }
    )
    with (
        patch.object(Path, "rename", interrupt),
        patch.object(builder, "_run", _command),
        patch.object(builder, "shutil", wraps=shutil) as files,
    ):
        if mode == "cleanup":
            files.rmtree.side_effect = _interrupt_removal
        asyncio.run(builder.build(blueprint))


if __name__ == "__main__":
    main(sys.argv[1])
