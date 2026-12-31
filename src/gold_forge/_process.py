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

_CREATE_SUSPENDED = 0x00000004


if sys.platform == "win32":
    from ctypes import WinDLL, WinError, c_void_p, get_last_error

    _kernel = WinDLL("kernel32", use_last_error=True)
    _kernel.CreateJobObjectW.restype = c_void_p
    _resume = WinDLL("ntdll").NtResumeProcess

    def _windows_job(process: asyncio.subprocess.Process) -> int:
        """Assign the suspended command before it can start any descendants."""
        # CPython closes the primary thread handle. Resume through the original
        # process handle instead of looking up a thread by PID.
        transport = getattr(process, "_transport", None)
        child = transport.get_extra_info("subprocess") if transport else None
        handle = getattr(child, "_handle", None)
        if handle is None:
            raise OSError("Missing Windows subprocess handle")
        job: int | None = _kernel.CreateJobObjectW(None, None)
        if not job:
            raise WinError(get_last_error())
        try:
            if not _kernel.AssignProcessToJobObject(c_void_p(job), c_void_p(handle)):
                raise WinError(get_last_error())
            if (status := _resume(c_void_p(handle))) < 0:
                raise OSError(f"NtResumeProcess failed with NTSTATUS {status:#x}")
        except BaseException:
            _kernel.CloseHandle(c_void_p(job))
            raise
        return job


async def _terminate_process_tree(
    process: asyncio.subprocess.Process, job: int | None = None
) -> None:
    """Try to stop the process tree without masking the original interruption."""
    if sys.platform != "win32":
        with suppress(OSError):
            os.killpg(process.pid, signal.SIGKILL)
    elif not job or not _kernel.TerminateJobObject(c_void_p(job), 1):
        if process.returncode is not None:
            return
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
    """Stop the command tree on interruption, including after the leader exits.

    On Windows, job assignment must succeed before the command starts.
    Setup failures raise OSError without running the command.
    Use PIPE for communicate(input).
    """
    spawn = asyncio.create_task(
        create_subprocess_exec(
            *args,
            stdin=stdin,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT if merge_stderr else asyncio.subprocess.DEVNULL,
            env=env,
            cwd=cwd,
            creationflags=_CREATE_SUSPENDED if sys.platform == "win32" else 0,
            start_new_session=True,
        )
    )
    try:
        process = await asyncio.shield(spawn)
    except asyncio.CancelledError:
        with suppress(OSError):
            await _terminate_process_tree(await spawn)
        raise
    job = None
    interrupted = True
    try:
        if sys.platform == "win32":
            job = _windows_job(process)
        yield process
        interrupted = False
    finally:
        try:
            if process.returncode is None or (
                interrupted and process.stdout is not None and not process.stdout.at_eof()
            ):
                await _terminate_process_tree(process, job)
        finally:
            if sys.platform == "win32" and job:
                _kernel.CloseHandle(c_void_p(job))
