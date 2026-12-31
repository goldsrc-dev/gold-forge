"""Cancellation with a descendant holding the command's output pipe."""

import asyncio
import ctypes
import sys
from contextlib import suppress
from pathlib import Path
from typing import Any

import pytest

from gold_forge import _process
from gold_forge._process import open_process


@pytest.mark.skipif(sys.platform != "win32", reason="Windows job assignment")
async def test_cancel_during_spawn_prevents_command_start(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    spawned = asyncio.Event()
    release = asyncio.Event()
    marker = tmp_path / "started"

    async def delayed_spawn(*args: str, **kwargs: Any) -> asyncio.subprocess.Process:
        process = await asyncio.create_subprocess_exec(*args, **kwargs)
        with suppress(TimeoutError):
            await asyncio.wait_for(process.wait(), 1)
        spawned.set()
        await release.wait()
        return process

    async def run() -> None:
        command = "from pathlib import Path; Path('started').touch()"
        async with open_process(sys.executable, "-c", command, cwd=tmp_path) as process:
            await process.wait()

    monkeypatch.setattr(_process, "create_subprocess_exec", delayed_spawn)
    async with asyncio.timeout(10), asyncio.TaskGroup() as group:
        task = group.create_task(run())
        await spawned.wait()
        task.cancel()
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await task
    assert not marker.exists()


@pytest.mark.skipif(sys.platform != "win32", reason="Windows job assignment")
async def test_job_assignment_failure_keeps_command_suspended(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def deny_assignment(*_: object) -> int:
        if sys.platform == "win32":
            ctypes.set_last_error(5)
        return 0

    monkeypatch.setattr("gold_forge._process._kernel.AssignProcessToJobObject", deny_assignment)
    command = "from pathlib import Path; Path('started').touch()"
    async with asyncio.timeout(10):
        with pytest.raises(PermissionError):
            async with open_process(sys.executable, "-c", command, cwd=tmp_path):
                pytest.fail("Unmanaged command")
    assert not (tmp_path / "started").exists()


async def test_cancel_after_parent_exit_stops_descendant(tmp_path: Path) -> None:
    child = "import time, pathlib; time.sleep(2); pathlib.Path('survived').touch()"
    parent = f"import subprocess, sys; subprocess.Popen([sys.executable, '-c', {child!r}])"
    async with asyncio.timeout(10):
        output = None
        with pytest.raises(asyncio.CancelledError):
            async with open_process(sys.executable, "-c", parent, cwd=tmp_path) as process:
                output = process.stdout
                # wait() can block until all writers close the inherited pipe.
                while process.returncode is None:  # noqa: ASYNC110
                    await asyncio.sleep(0.01)
                assert process.returncode == 0
                raise asyncio.CancelledError

        assert output is not None
        await output.read()
        assert not (tmp_path / "survived").exists()
