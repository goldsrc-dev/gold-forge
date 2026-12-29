"""Own the lifetime of a non-interactive command and its child processes."""

import asyncio
import os
import signal
import sys
from asyncio import create_subprocess_exec
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager, suppress
from pathlib import Path

__all__ = ["open_process"]


async def _terminate_process_tree(process: asyncio.subprocess.Process) -> None:
    """Try to stop the process tree without masking the original interruption."""
    if sys.platform == "win32":
        with suppress(OSError):
            killer = await create_subprocess_exec(
                "taskkill",
                "/F",
                "/T",
                "/PID",
                str(process.pid),
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
            )
            try:
                async with asyncio.timeout(1):
                    await killer.wait()
            except OSError:
                killer.kill()
                async with asyncio.timeout(1):
                    await killer.wait()
    else:
        with suppress(OSError):
            os.killpg(process.pid, signal.SIGKILL)
    with suppress(OSError):
        process.kill()
    with suppress(OSError):
        async with asyncio.timeout(1):
            await process.communicate()


@asynccontextmanager
async def open_process(
    *args: str,
    env: dict[str, str] | None = None,
    cwd: Path | None = None,
    stdin: int = asyncio.subprocess.DEVNULL,
    merge_stderr: bool = False,
) -> AsyncGenerator[asyncio.subprocess.Process]:
    """Stop the command tree on failure or cancellation. Use PIPE for communicate(input)."""
    spawn = asyncio.create_task(
        create_subprocess_exec(
            *args,
            stdin=stdin,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT if merge_stderr else asyncio.subprocess.DEVNULL,
            env=env,
            cwd=cwd,
            start_new_session=True,
        )
    )
    try:
        process = await asyncio.shield(spawn)
    except asyncio.CancelledError:
        with suppress(OSError):
            await _terminate_process_tree(await spawn)
        raise
    try:
        yield process
    finally:
        if process.returncode is None:
            await _terminate_process_tree(process)
