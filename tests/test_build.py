"""Build a local project without contacting a remote repository."""

import asyncio
import os
import shutil
import sys
import threading
from collections.abc import AsyncGenerator, Coroutine
from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import UTC, datetime
from itertools import pairwise
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TYPE_CHECKING, cast
from unittest.mock import AsyncMock, MagicMock, create_autospec
from uuid import uuid4

import pytest
import pytest_asyncio
from filelock import AsyncFileLock
from textual.widgets import Button, LoadingIndicator, Select, SelectionList, Static

from gold_forge import _process, git
from gold_forge import build as builder
from gold_forge.blueprint import Artifact, Blueprint, load_blueprint
from gold_forge.build import BuildProgress, build
from gold_forge.exceptions import BuildError, GoldForgeError
from gold_forge.i18n import gettext, retranslate, set_language
from gold_forge.tui import GoldForgeApp
from gold_forge.tui.build_progress import BuildProgressScreen
from gold_forge.tui.patch_select import PatchSelectScreen
from gold_forge.tui.version_select import VersionSelectScreen

if TYPE_CHECKING:
    from textual.pilot import Pilot


async def _command(*args: str) -> str:
    proc = await asyncio.create_subprocess_exec(
        *args, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT
    )
    output, _ = await proc.communicate()
    assert proc.returncode == 0, output.decode(errors="replace")
    return output.decode().strip()


def _isolate_git(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in tuple(os.environ):
        if key.startswith("GIT_"):
            monkeypatch.delenv(key)
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("GIT_ALLOW_PROTOCOL", "file")


@pytest.fixture
def manifest(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Blueprint:
    monkeypatch.chdir(tmp_path)
    _isolate_git(monkeypatch)
    repo = tmp_path / "source"
    directory = tmp_path / "different-name"
    patches = directory / "patches"
    patches.mkdir(parents=True)
    for old, new in (("one", "two"), ("two", "three")):
        (patches / f"{old}.patch").write_text(
            f"--- a/value\n+++ b/value\n@@ -1 +1 @@\n-{old}\n+{new}\n", newline="\n"
        )
    (directory / "manifest.toml").write_text(
        f"""[project]
name = "demo"
source_url = "{repo.as_uri()}"
source_ref = "v1"
[build]
build_system = "cmake"
[build.artifacts]
"build/result" = "bin/result"
[[patches]]
file = "one.patch"
[[patches]]
file = "two.patch"
[[patches]]
file = "missing.patch"
applies_to = ["main"]
""",
        encoding="utf-8",
    )
    return load_blueprint(directory)


@pytest_asyncio.fixture(scope="session", loop_scope="session")
async def source_template(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Create the history once per worker. Tests mutate only their private copies."""
    if not shutil.which("git"):
        pytest.skip("Git executable required")
    repo = tmp_path_factory.mktemp("source")
    with pytest.MonkeyPatch.context() as monkeypatch:
        _isolate_git(monkeypatch)
        await _command("git", "init", "-b", "main", str(repo))
        (repo / "CMakeLists.txt").write_text(
            "cmake_minimum_required(VERSION 3.15)\nproject(sample NONE)\n"
            'message(STATUS "Building sample")\n'
            "if(WAIT)\n  execute_process(COMMAND cmake -E sleep 60)\nendif()\n"
            "configure_file(value result COPYONLY)\n",
            encoding="utf-8",
        )
        (repo / "configure.py").write_text(
            "import sys\nfrom ambuild2 import run\n"
            "assert sys.argv.pop() == '--label=two words'\n"
            "run.PrepareBuild(sourcePath=sys.path[0]).Configure()\n",
            encoding="utf-8",
        )
        (repo / "AMBuildScript").write_text(
            "builder.AddCopy('value', 'result')\n", encoding="utf-8"
        )
        value = repo / "value"
        value.write_bytes(b"one\n")
        await _command("git", "-C", str(repo), "add", ".")
        commit = (
            "git",
            "-C",
            str(repo),
            "-c",
            "user.name=Test",
            "-c",
            "user.email=test@example.org",
        )
        await _command(*commit, "commit", "-m", "release")
        await _command("git", "-C", str(repo), "tag", "v1")
        await _command("git", "-C", str(repo), "branch", "release")
        value.write_bytes(b"newer\n")
        await _command(*commit, "commit", "-am", "newer")
    return repo


@pytest.fixture
def project(manifest: Blueprint, tmp_path: Path, source_template: Path) -> Blueprint:
    shutil.copytree(source_template, tmp_path / "source")
    return manifest


@pytest_asyncio.fixture(scope="session", loop_scope="session")
async def docker() -> None:
    try:
        await _command(
            "docker", "image", "inspect", "--format", "{{.Id}}", "hun1er/oracle-7-cxx-build-env-gnu"
        )
    except OSError, AssertionError:
        pytest.skip("Local Docker build image required")


@pytest.mark.parametrize("duplicate_path", [False, True])
async def test_submodule_cannot_fall_back_to_an_undeclared_url(
    project: Blueprint, tmp_path: Path, duplicate_path: bool
) -> None:
    repo = tmp_path / "source"
    checkout = tmp_path / "checkout"
    await _command(
        "git", "-C", str(repo), "submodule", "add", "--name", "alias", repo.as_uri(), "lib"
    )
    if duplicate_path:
        modules = repo / ".gitmodules"
        modules.write_text('[submodule "lib"]\npath = lib\n' + modules.read_text())
        await _command("git", "-C", str(repo), "add", ".gitmodules")
    await _command(
        "git",
        "-C",
        str(repo),
        "-c",
        "user.name=Test",
        "-c",
        "user.email=test@example.org",
        "commit",
        "-m",
        "Add aliased submodule",
    )
    await _command("git", "clone", str(repo), str(checkout))
    env = await git.command_environment()

    with pytest.raises(GoldForgeError, match="lib"):
        await git.checkout_submodules(checkout, {"lib": "https://example.org/lib"}, env)
    assert not (checkout / "lib/value").exists()


async def test_pinned_submodule_overrides_skip_policy(project: Blueprint, tmp_path: Path) -> None:
    repo = tmp_path / "source"
    checkout = tmp_path / "checkout"
    command = ("git", "-C", str(repo))
    await _command(*command, "submodule", "add", repo.as_uri(), "lib")
    await _command(
        *command, "-c", "user.name=Test", "-c", "user.email=test@example.org", "commit", "-m", "lib"
    )
    await _command("git", "clone", str(repo), str(checkout))
    await _command("git", "-C", str(checkout), "config", "submodule.lib.update", "none")

    await git.checkout_submodules(checkout, {"lib": repo.as_uri()}, await git.command_environment())

    assert (checkout / "lib/value").read_bytes() == (repo / "value").read_bytes()


async def test_submodule_url_override_preserves_equals_in_path(
    project: Blueprint, tmp_path: Path, source_template: Path
) -> None:
    repo = tmp_path / "source"
    command = ("git", "-C", str(repo))
    path = "lib=core"
    head = await _command(*command, "rev-parse", "HEAD")
    await _command(*command, "update-index", "--add", "--cacheinfo", "160000", head, path)
    (repo / ".gitmodules").write_text(f'[submodule "{path}"]\npath = {path}\nurl = ./missing\n')
    await _command(*command, "add", ".gitmodules")
    await _command(
        *command, "-c", "user.name=Test", "-c", "user.email=test@example.org", "commit", "-m", path
    )

    env = await git.command_environment()
    await git.checkout_submodules(repo, {path: source_template.as_uri()}, env)

    assert (repo / path / "value").read_bytes() == (source_template / "value").read_bytes()


@pytest.mark.docker
async def test_build_packages_nested_submodule(
    project: Blueprint, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, docker: None
) -> None:
    repo = tmp_path / "source"
    library = tmp_path / "library"
    leaf = tmp_path / "leaf"
    await _command("git", "clone", str(repo), str(leaf))
    await _command("git", "clone", str(repo), str(library))
    for parent, child, path in ((library, leaf, "third/leaf"), (repo, library, "ext/lib")):
        command = ("git", "-C", str(parent))
        await _command(*command, "submodule", "add", child.as_uri(), path)
        await _command(
            *command,
            "-c",
            "user.name=Test",
            "-c",
            "user.email=test@example.org",
            "commit",
            "-m",
            path,
        )

    monkeypatch.setenv("GIT_CONFIG_COUNT", "1")
    monkeypatch.setenv("GIT_CONFIG_KEY_0", f"url.{tmp_path.as_uri()}/.insteadOf")
    monkeypatch.setenv("GIT_CONFIG_VALUE_0", "https://example.org/")
    assert project.build
    spec = replace(
        project.build,
        submodules={
            "legacy": "https://example.org/legacy",
            "legacy/third/leaf": "https://example.org/obsolete",
            "ext/lib/third/leaf": "https://example.org/leaf",
            "ext/lib": "https://example.org/library",
        },
        post_build=("mkdir package", "cp ext/lib/third/leaf/value package/"),
        artifacts={"package": "output"},
    )
    main = replace(project.project, source_ref="main")
    progress: list[BuildProgress] = []
    result = await build(
        replace(project, project=main, build=spec, patches=()), on_progress=progress.append
    )
    assert [event.stage for event in progress if event.stage.startswith("Fetching ")] == [
        "Fetching sources",
        "Fetching ext/lib",
        "Fetching ext/lib/third/leaf",
    ]
    assert (result.artifacts_dir / "output/value").read_bytes() == b"newer\n"


@pytest.mark.docker
async def test_prepared_build_uses_only_compatible_defaults(
    project: Blueprint, docker: None
) -> None:
    first, dependent, excluded = project.patches
    configured = replace(project, patches=(dependent, first, excluded))
    async with builder.prepare_patches(configured) as sources:
        assert sources is not None
        assert sources.patches == (first,)
        result = await build(configured, sources=sources)
    assert (result.artifacts_dir / "bin/result").read_bytes() == b"two\n"


@pytest.mark.parametrize("change", ["project", "build", "file", "applies_to"])
async def test_prepared_build_rejects_mismatched_selection(
    project: Blueprint, change: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    first = project.patches[0]
    assert project.build is not None
    requested = {
        "project": replace(project, project=replace(project.project, source_ref="main")),
        "build": replace(project, build=replace(project.build, configure_args=("-DTEST=1",))),
        "file": replace(project, patches=(replace(first, file="other.patch"),)),
        "applies_to": replace(project, patches=(replace(first, applies_to=("main",)),)),
    }[change]
    docker = create_autospec(builder._build_in_docker)
    monkeypatch.setattr(builder, "_build_in_docker", docker)

    async with builder.prepare_patches(project) as sources:
        assert sources is not None
        with pytest.raises(BuildError, match="Prepared sources"):
            await build(requested, sources=sources)
    docker.assert_not_called()


@pytest.mark.docker
async def test_prepared_build_reuses_checked_patch_after_edit_and_removal(
    project: Blueprint, docker: None
) -> None:
    first, second, excluded = project.patches
    configured = replace(project, patches=(replace(first, enabled=False), second, excluded))
    requested = replace(project, patches=(replace(first, title="Selected"),))
    path = project.patch_paths()[0]
    async with builder.prepare_patches(configured) as sources:
        assert sources is not None
        path.write_bytes(path.read_bytes().replace(b"+two", b"+changed"))
        result = await build(requested, sources=sources)
        assert (result.artifacts_dir / "bin/result").read_bytes() == b"two\n"

        path.unlink()
        retry = await build(requested, sources=sources)
        assert (retry.artifacts_dir / "bin/result").read_bytes() == b"two\n"


async def _cancel_during_io(
    operation: Coroutine[object, object, object],
    started: asyncio.Event,
    release: threading.Event,
    finished: threading.Event,
) -> None:
    async def observe() -> None:
        try:
            await operation
        except asyncio.CancelledError:
            assert finished.is_set(), "Cancellation escaped before the worker finished"
            raise

    async with asyncio.timeout(10), asyncio.TaskGroup() as tasks:
        task = tasks.create_task(observe())
        try:
            await started.wait()
            for _ in range(2):
                assert task.cancel()
                # Deliver each cancellation while the worker still holds its resource.
                await asyncio.sleep(0)
                assert not task.done()
        finally:
            release.set()
        with pytest.raises(asyncio.CancelledError):
            await task


async def test_cancel_waits_for_prepared_copy_before_workspace_cleanup(
    isolated_build: Blueprint, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    loop = asyncio.get_running_loop()
    started = asyncio.Event()
    release = threading.Event()
    finished = threading.Event()
    sources = builder.PreparedSources((), isolated_build, tmp_path / "checkout")

    def copy(_source: Path, target: Path, **_kwargs: object) -> None:
        loop.call_soon_threadsafe(started.set)
        assert release.wait(5)
        (target / "copied").touch()
        finished.set()

    monkeypatch.setattr(builder, "shutil", MagicMock(copytree=copy))
    await _cancel_during_io(build(isolated_build, sources=sources), started, release, finished)
    assert not list((tmp_path / ".goldforge/tmp").iterdir())


async def test_cancel_waits_for_patch_read_before_workspace_cleanup(
    project: Blueprint, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    loop = asyncio.get_running_loop()
    started = asyncio.Event()
    release = threading.Event()
    closed = threading.Event()
    read_bytes = Path.read_bytes

    def read(path: Path) -> bytes:
        if path.name != "one.patch" or path.parent.name != "patches":
            return read_bytes(path)
        with path.open("rb") as stream:
            loop.call_soon_threadsafe(started.set)
            assert release.wait(5)
            data = stream.read()
        closed.set()
        return data

    async def prepare() -> None:
        async with builder.prepare_patches(project):
            pytest.fail("Preparation was cancelled")

    monkeypatch.setattr(Path, "read_bytes", read)
    await _cancel_during_io(prepare(), started, release, closed)
    assert not list((tmp_path / ".goldforge/tmp").iterdir())


async def test_corrupt_patch_is_not_treated_as_incompatible(project: Blueprint) -> None:
    _, second = await asyncio.to_thread(project.patch_paths)
    await asyncio.to_thread(second.write_bytes, b"not a patch\n")
    with pytest.raises(BuildError, match=r"two\.patch"):
        async with builder.prepare_patches(project):
            pytest.fail("Invalid patch accepted")


async def _open_patch_picker(pilot: Pilot[None]) -> None:
    await pilot.click("#next-btn")
    while (
        not isinstance(pilot.app.screen, PatchSelectScreen)
        or not pilot.app.screen.is_mounted
        or pilot.app.screen.query(LoadingIndicator)
    ):
        await pilot.pause()


@pytest.mark.tui
async def test_patch_picker_checks_optional_patches_and_discards_checkout(
    project: Blueprint, tmp_path: Path
) -> None:
    first, second, excluded = project.patches
    optional = replace(first, enabled=False)
    app = GoldForgeApp([replace(project, patches=(second, optional, excluded))])
    async with asyncio.timeout(15), app.run_test() as pilot:
        await pilot.click("#next-btn")
        await pilot.pause()
        await _open_patch_picker(pilot)
        assert not app.screen.query_one("#next-btn", Button).disabled
        choices = app.screen.query_one(SelectionList)
        assert choices.option_count == 1
        assert choices.get_option_at_index(0).value == optional
        assert not choices.selected
        await pilot.click("#back-btn")
        while not isinstance(app.screen, VersionSelectScreen) or any(
            (tmp_path / ".goldforge/tmp").iterdir()
        ):
            await pilot.pause()


@pytest.mark.tui
async def test_quitting_patch_picker_waits_for_source_cleanup(
    manifest: Blueprint, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    started = asyncio.Event()
    stopping = asyncio.Event()
    release = asyncio.Event()
    stopped = asyncio.Event()

    async def environment() -> dict[str, str]:
        started.set()
        try:
            await asyncio.Event().wait()
            raise AssertionError("Expected cancellation")
        finally:
            stopping.set()
            await release.wait()
            stopped.set()

    monkeypatch.setattr(
        git,
        "command_environment",
        create_autospec(git.command_environment, side_effect=environment),
    )
    app = GoldForgeApp([manifest])
    async with asyncio.timeout(10), app.run_test() as pilot:
        await pilot.click("#next-btn")
        await pilot.pause()
        await pilot.click("#next-btn")
        await started.wait()
        assert app.screen.query_one("#next-btn", Button).disabled
        try:
            await app.action_quit()
            await stopping.wait()
            assert app.is_running
        finally:
            release.set()
        await stopped.wait()
    assert not list((tmp_path / ".goldforge/tmp").iterdir())


@pytest.mark.tui
async def test_patch_picker_blocks_build_on_checkout_failure(project: Blueprint) -> None:
    app = GoldForgeApp([replace(project, project=replace(project.project, source_ref="absent"))])
    async with asyncio.timeout(15), app.run_test() as pilot:
        await pilot.click("#next-btn")
        await pilot.pause()
        await _open_patch_picker(pilot)
        assert app.screen.query_one("#next-btn", Button).disabled
        status = app.screen.query_one("#patch-status", Static)
        assert app.screen.can_view_partial(status)
        assert "git checkout" in str(status.content)


async def _build_from_picker(pilot: Pilot[None]) -> str:
    await pilot.click("#next-btn")
    while not isinstance(pilot.app.screen, BuildProgressScreen) or not pilot.app.screen.is_mounted:
        await pilot.pause()
    summary = pilot.app.screen.query_one("#summary-label", Static)
    while not str(summary.content).strip():
        await pilot.pause()
    return str(summary.content)


@pytest.mark.docker
@pytest.mark.tui
async def test_release_tag_beats_same_named_branch_in_wizard(
    project: Blueprint, tmp_path: Path, docker: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    # v1 points to "one" while the default branch now points to "newer"
    await _command("git", "-C", str(tmp_path / "source"), "branch", "-m", "v1")
    patches = tuple(replace(p, applies_to=("v1",)) for p in project.patches[:2])
    app = GoldForgeApp([replace(project, patches=patches)])
    async with asyncio.timeout(35), app.run_test() as pilot:
        await pilot.click("#next-btn")
        await pilot.pause()
        await pilot.click("#radio-tag")
        while app.screen.query_one(Select).value != "v1":
            await pilot.pause()
        await _open_patch_picker(pilot)
        while not app.screen.query_one(SelectionList).has_focus:
            await pilot.pause()
        # Neither build attempt can reach the original repository
        (tmp_path / "source").rename(tmp_path / "offline")
        with monkeypatch.context() as offline:
            offline.setenv("DOCKER_CONTEXT", f"missing-{uuid4().hex}")
            assert "docker create" in await _build_from_picker(pilot)
        await pilot.click("#back-btn")
        while not isinstance(app.screen, PatchSelectScreen):
            await pilot.pause()
        await _build_from_picker(pilot)
        assert (tmp_path / "dist/demo/bin/result").read_bytes() == b"three\n"
    assert not list((tmp_path / ".goldforge/tmp").iterdir())


async def test_deleted_tag_never_falls_back_to_branch(project: Blueprint) -> None:
    tag = replace(project.project, source_ref="release", source_kind="tag")
    with pytest.raises(BuildError, match="checkout"):
        await build(replace(project, project=tag))


@pytest.mark.docker
@pytest.mark.parametrize("selected", [True, False])
async def test_build_uses_tag_and_ordered_patches(
    project: Blueprint, docker: None, selected: bool
) -> None:
    progress: list[BuildProgress] = []
    lines: list[str] = []
    if not selected:
        project = project.with_selected_patches(frozenset())
    result = await build(project, on_progress=progress.append, on_log=lines.append)

    assert (result.artifacts_dir / "bin/result").read_bytes() == (
        b"three\n" if selected else b"one\n"
    )
    assert "-- Building sample" in lines
    assert "-- Building sample" in result.log_path.read_text(encoding="utf-8")
    assert progress[-3:] == [
        BuildProgress("Collecting artifacts", "1/1"),
        BuildProgress("Removing Docker container"),
        BuildProgress("Cleaning up workspace"),
    ]


class _BuildPath(Path):
    """Limit filesystem fault injection to the builder's own paths."""


class _BuildDirectory(TemporaryDirectory[str]):
    """Leave pytest and other temporary directories unaffected by cleanup faults."""


@pytest.fixture
def isolated_build(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Blueprint:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(builder, "Path", _BuildPath)
    monkeypatch.setattr(builder, "TemporaryDirectory", _BuildDirectory)
    monkeypatch.setenv("GIT_ALLOW_PROTOCOL", "file")

    async def command(*args: str, **kwargs: object) -> None:
        await asyncio.sleep(0)
        if args[:2] == ("docker", "cp") and ":/workspace/" in args[2]:
            await asyncio.to_thread(Path(args[3]).touch)

    monkeypatch.setattr(builder, "_run", create_autospec(builder._run, side_effect=command))
    return Blueprint.from_mapping(
        {
            "project": {"name": "demo", "source_url": "repo", "source_ref": "main"},
            "build": {"build_system": "cmake", "artifacts": {"build/result": "result"}},
        }
    )


async def test_cleanup_uses_current_language(isolated_build: Blueprint) -> None:
    stages = []

    def switch(event: BuildProgress) -> None:
        stages.append(event.stage)
        if event.stage == "Collecting artifacts":
            set_language("ru")

    try:
        await build(isolated_build, on_progress=switch)
        assert "Удаление контейнера Docker" in stages
    finally:
        set_language("en")


async def test_nested_failure_can_be_retranslated(isolated_build: Blueprint) -> None:
    def fail(event: BuildProgress) -> None:
        if event.stage == "Fetching sources":
            raise GoldForgeError(gettext("Could not run Git."))

    with pytest.raises(BuildError) as error:
        await build(isolated_build, on_progress=fail)
    nested = gettext("Cannot collect artifact {src}: {error}").format(src="foo", error=error.value)
    try:
        set_language("ru")
        assert "Не удалось запустить Git." in retranslate(nested)  # noqa: RUF001
    finally:
        set_language("en")


@pytest.mark.parametrize(
    ("error_type", "message", "logged"),
    [
        (RuntimeError, "progress failed", "progress failed"),
        (TimeoutError, "progress failed", "progress failed"),
        (ValueError, "bad path \udcff", r"bad path \udcff"),
    ],
)
async def test_callback_failure_retains_cause_and_log(
    isolated_build: Blueprint, error_type: type[Exception], message: str, logged: str
) -> None:
    failure = error_type(message)

    def fail(event: BuildProgress) -> None:
        if event.stage == "Fetching sources":
            raise failure

    with pytest.raises(BuildError, match=message) as error:
        await build(isolated_build, on_progress=fail)
    assert error.value.__cause__ is failure
    assert error.value.log_path is not None
    assert logged in error.value.log_path.read_text(encoding="utf-8")


async def test_log_callback_failure_preserves_previous_build(
    project: Blueprint, tmp_path: Path
) -> None:
    previous = tmp_path / "dist/demo/bin/result"
    previous.parent.mkdir(parents=True)
    previous.write_bytes(b"previous")
    failure = RuntimeError("log callback failed")

    def fail(_line: str) -> None:
        raise failure

    with pytest.raises(BuildError, match="log callback failed") as error:
        await build(project, on_log=fail)

    assert error.value.__cause__ is failure
    assert previous.read_bytes() == b"previous"


async def test_replace_complete_build(isolated_build: Blueprint, tmp_path: Path) -> None:
    first = await build(isolated_build)
    target = tmp_path / "dist/demo"
    assert first.artifacts_dir == target
    (target / "obsolete").touch()

    second = await build(isolated_build)

    assert second.artifacts_dir == target
    assert list(target.iterdir()) == [target / "result"]
    assert list(target.parent.iterdir()) == [target]


async def test_builds_in_the_same_second_keep_both_logs(
    isolated_build: Blueprint, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    clock = MagicMock()
    clock.now.return_value = datetime(2026, 12, 20, 17, 35, 21, tzinfo=UTC)
    monkeypatch.setattr(builder, "datetime", clock)

    first = await build(isolated_build)
    first.log_path.write_bytes(b"previous log")
    second = await build(isolated_build)

    assert first.log_path != second.log_path
    assert first.log_path.read_bytes() == b"previous log"
    for path in (first.log_path, second.log_path):
        assert path.parent == tmp_path / ".goldforge/logs/demo"
        assert path.suffix == ".log"
        assert path.is_file()


@asynccontextmanager
async def _publisher(mode: str) -> AsyncGenerator[asyncio.subprocess.Process]:
    child = await asyncio.create_subprocess_exec(
        sys.executable,
        str(Path(__file__).parent / "subprocesses" / "interrupt_publication.py"),
        mode,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
    )
    try:
        async with asyncio.timeout(15):
            yield child
    finally:
        if child.returncode is None:
            child.kill()
            await child.wait()


@pytest.mark.parametrize("mode", ["before", "after", "cleanup"])
async def test_crash_recovery_before_git(
    isolated_build: Blueprint, tmp_path: Path, mode: str
) -> None:
    target = tmp_path / "dist/demo"
    target.mkdir(parents=True)
    (target / "old").touch()
    async with _publisher(mode) as child:
        assert await child.wait() == 42
    assert (tmp_path / "dist/.demo.previous").exists() == (mode != "cleanup")

    def fail_fetch(event: BuildProgress) -> None:
        if event.stage == "Fetching sources":
            raise BuildError("offline")

    for _ in range(2):
        with pytest.raises(BuildError, match="offline"):
            await build(isolated_build, on_progress=fail_fetch)
        assert not (tmp_path / "dist/.demo.previous").exists()
        if mode == "before":
            assert (target / "old").is_file()
        else:
            assert (target / "result").read_bytes() == b"new"


async def test_process_cannot_recover_an_active_publication(
    isolated_build: Blueprint, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "dist/demo"
    target.mkdir(parents=True)
    (target / "old").touch()
    acquiring = asyncio.Event()
    acquire = AsyncFileLock.acquire

    async def acquire_lock(lock: AsyncFileLock) -> object:
        acquiring.set()
        return await acquire(lock)

    monkeypatch.setattr(AsyncFileLock, "acquire", acquire_lock)
    fetching = asyncio.Event()

    def observe(event: BuildProgress) -> None:
        if event.stage == "Fetching sources":
            fetching.set()

    async with _publisher("pause") as child, asyncio.TaskGroup() as tasks:
        assert child.stdout is not None and child.stdin is not None
        assert (await child.stdout.readline()).strip() == b"locked"
        task = tasks.create_task(build(isolated_build, on_progress=observe))
        await acquiring.wait()
        other = replace(isolated_build.project, name="other")
        await build(replace(isolated_build, project=other))
        assert not fetching.is_set()
        assert not target.exists()
        child.stdin.write(b"\n")
        assert await child.wait() == 0
        result = await task
        assert fetching.is_set()
        assert (result.artifacts_dir / "result").read_bytes() == b""


async def test_publication_lock_timeout_preserves_build(
    isolated_build: Blueprint, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    first = await build(isolated_build)
    (first.artifacts_dir / "old").touch()
    monkeypatch.setattr(builder, "_LOCK_TIMEOUT", 0)
    async with AsyncFileLock(tmp_path / ".goldforge/locks/demo.lock"):
        with pytest.raises(BuildError, match=r"Timed out.*demo") as error:
            await build(isolated_build)
    assert error.value.log_path is not None
    assert "Timed out" in error.value.log_path.read_text(encoding="utf-8")
    assert (first.artifacts_dir / "old").is_file()


async def test_failed_recovery_preserves_backup(
    isolated_build: Blueprint, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    backup = tmp_path / "dist/.demo.previous"
    backup.mkdir(parents=True)
    (backup / "old").touch()
    monkeypatch.setattr(_BuildPath, "rename", MagicMock(side_effect=PermissionError("locked")))
    with pytest.raises(BuildError, match="Cannot recover"):
        await build(isolated_build)
    assert (backup / "old").exists()
    assert not (tmp_path / "dist/demo").exists()


async def test_publish_rechecks_backup_created_during_build(isolated_build: Blueprint) -> None:
    first = await build(isolated_build)
    backup = first.artifacts_dir.with_name(".demo.previous")

    def interrupt_other_publication(event: BuildProgress) -> None:
        if event.stage == "Fetching sources":
            first.artifacts_dir.rename(backup)

    result = await build(isolated_build, on_progress=interrupt_other_publication)
    assert (result.artifacts_dir / "result").is_file()
    assert list(result.artifacts_dir.parent.iterdir()) == [result.artifacts_dir]
    assert "Restored previous build" in result.log_path.read_text(encoding="utf-8")


async def test_local_workspace(isolated_build: Blueprint, tmp_path: Path) -> None:
    root = tmp_path / ".goldforge/tmp"
    sources: list[Path] = []

    def observe(event: BuildProgress) -> None:
        if event.stage == "Fetching sources":
            sources.extend(root.glob("*"))

    await build(isolated_build, on_progress=observe)
    assert len(sources) == 1
    assert not list(root.iterdir())


async def test_publish_preserves_unexpected_file(isolated_build: Blueprint, tmp_path: Path) -> None:
    target = tmp_path / "dist/demo"
    target.parent.mkdir()
    target.write_bytes(b"existing")
    with pytest.raises(BuildError, match="directory"):
        await build(isolated_build)
    assert target.read_bytes() == b"existing"


async def test_publication_failure_restores_previous_build(
    isolated_build: Blueprint, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "dist/demo"
    target.mkdir(parents=True)
    (target / "previous").touch()
    rename = Path.rename
    failed = False

    def fail_once(source: Path, destination: Path) -> Path:
        nonlocal failed
        if destination == target and not failed:
            failed = True
            raise PermissionError("publication failed")
        return rename(source, destination)

    monkeypatch.setattr(_BuildPath, "rename", fail_once)
    with pytest.raises(BuildError, match="publication failed") as error:
        await build(isolated_build)
    assert error.value.log_path is not None
    assert "publication failed" in error.value.log_path.read_text(encoding="utf-8")
    try:
        set_language("ru")
        assert "Проверьте права доступа" in retranslate(error.value)
    finally:
        set_language("en")
    assert list(target.iterdir()) == [target / "previous"]
    assert list(target.parent.iterdir()) == [target]


async def test_failed_rollback_keeps_backup_for_next_run(
    isolated_build: Blueprint, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "dist/demo"
    backup = target.with_name(".demo.previous")
    target.mkdir(parents=True)
    (target / "old").touch()
    rename = Path.rename

    def fail_install(source: Path, destination: Path) -> Path:
        if destination == target:
            raise PermissionError("rollback locked" if source == backup else "install failed")
        return rename(source, destination)

    with monkeypatch.context() as patch:
        patch.setattr(_BuildPath, "rename", fail_install)
        with pytest.raises(BuildError, match="install failed") as error:
            await build(isolated_build)
    assert error.value.log_path is not None
    log = error.value.log_path.read_text(encoding="utf-8")
    assert "rollback locked" in log and "install failed" in log
    assert (backup / "old").is_file()

    def check_recovery(event: BuildProgress) -> None:
        if event.stage == "Fetching sources":
            assert (target / "old").is_file()
            raise BuildError("offline")

    with pytest.raises(BuildError, match="offline"):
        await build(isolated_build, on_progress=check_recovery)
    assert not backup.exists()


@pytest.mark.parametrize("cancel", [False, True])
@pytest.mark.parametrize("parent", [".goldforge/tmp", "dist"])
async def test_cleanup_failure_preserves_original_outcome(
    isolated_build: Blueprint,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    cancel: bool,
    parent: str,
) -> None:
    cleanup = TemporaryDirectory.cleanup

    def fail_cleanup(directory: TemporaryDirectory[str]) -> None:
        cleanup(directory)
        if Path(directory.name).parent == tmp_path / parent:
            raise PermissionError("directory locked \udcff")

    def interrupt(event: BuildProgress) -> None:
        if event.stage == "Fetching sources":
            if cancel:
                raise asyncio.CancelledError
            raise BuildError("checkout failed")

    monkeypatch.setattr(_BuildDirectory, "cleanup", fail_cleanup)
    with pytest.raises(asyncio.CancelledError if cancel else BuildError) as error:
        await build(isolated_build, on_progress=interrupt)
    if not cancel:
        assert str(error.value) == "checkout failed"
    path = await asyncio.to_thread(lambda: next(tmp_path.rglob("*.log")))
    log = path.read_text(encoding="utf-8")
    assert r"directory locked \udcff" in log
    assert ("Build cancelled" if cancel else "Build failed: checkout failed") in log


class _UnprintableError(Exception):
    def __str__(self) -> str:
        raise ValueError("format failed")


@pytest.mark.parametrize(
    ("failure", "diagnostic"),
    [(RuntimeError, "observer unavailable"), (_UnprintableError, "_UnprintableError")],
)
async def test_cleanup_observer_does_not_mask_build_failure(
    isolated_build: Blueprint, tmp_path: Path, failure: type[Exception], diagnostic: str
) -> None:
    def observe(event: BuildProgress) -> None:
        if event.stage == "Fetching sources":
            raise BuildError("checkout failed")
        if event.stage == "Cleaning up workspace":
            raise failure("observer unavailable")

    with pytest.raises(BuildError, match="checkout failed") as error:
        await build(isolated_build, on_progress=observe)
    assert error.value.log_path is not None
    assert diagnostic in error.value.log_path.read_text(encoding="utf-8")
    assert not list((tmp_path / ".goldforge/tmp").iterdir())


async def test_backup_cleanup_failure_is_a_warning(
    isolated_build: Blueprint, monkeypatch: pytest.MonkeyPatch
) -> None:
    await build(isolated_build)

    def fail_backup(path: Path, **_kwargs: object) -> None:
        raise PermissionError("backup locked")

    monkeypatch.setattr(builder, "shutil", MagicMock(rmtree=fail_backup))
    result = await build(isolated_build)
    assert (result.artifacts_dir / "result").is_file()
    assert "backup locked" in result.log_path.read_text(encoding="utf-8")


@pytest.mark.parametrize(
    ("failure", "diagnostic"),
    [
        (OSError, "observer unavailable"),
        (RuntimeError, "observer unavailable"),
        (_UnprintableError, "_UnprintableError"),
    ],
)
async def test_progress_failure_after_publication_keeps_success(
    isolated_build: Blueprint, failure: type[Exception], diagnostic: str
) -> None:
    first = await build(isolated_build)
    (first.artifacts_dir / "old").touch()

    def observe(event: BuildProgress) -> None:
        if event.stage == "Removing previous build":
            raise failure("observer unavailable")

    result = await build(isolated_build, on_progress=observe)
    assert list(result.artifacts_dir.iterdir()) == [result.artifacts_dir / "result"]
    assert list(result.artifacts_dir.parent.iterdir()) == [result.artifacts_dir]
    assert diagnostic in result.log_path.read_text(encoding="utf-8")


async def test_stop_after_publication_keeps_success(
    isolated_build: Blueprint, monkeypatch: pytest.MonkeyPatch
) -> None:
    first = await build(isolated_build)
    (first.artifacts_dir / "old").touch()
    loop = asyncio.get_running_loop()
    started = asyncio.Event()
    release = threading.Event()
    progress: list[BuildProgress] = []

    def stop_at_fetch(event: BuildProgress) -> None:
        if event.stage == "Fetching sources":
            raise BuildError("next build started")

    def remove(path: Path) -> None:
        loop.call_soon_threadsafe(started.set)
        assert release.wait(5)
        shutil.rmtree(path)

    monkeypatch.setattr(builder, "shutil", MagicMock(rmtree=remove))
    async with asyncio.timeout(10):
        task = asyncio.create_task(build(isolated_build, on_progress=progress.append))
        try:
            await started.wait()
            assert progress[-1] == BuildProgress("Removing previous build")
            async with asyncio.timeout(2):
                with pytest.raises(BuildError, match="next build started"):
                    await build(isolated_build, on_progress=stop_at_fetch)
            task.cancel()
            await asyncio.sleep(0)
            assert not task.done()
        finally:
            release.set()
        result = await task
    assert list(result.artifacts_dir.iterdir()) == [result.artifacts_dir / "result"]
    assert list(result.artifacts_dir.parent.iterdir()) == [result.artifacts_dir]


@pytest.mark.parametrize(
    ("constant", "operation"),
    [
        ("_SOURCE_TIMEOUT", "Preparing sources"),
        ("_BUILD_TIMEOUT", "Docker build"),
        ("_CONTAINER_REMOVAL_TIMEOUT", "Removing container"),
    ],
)
async def test_timeout_names_operation(
    isolated_build: Blueprint, monkeypatch: pytest.MonkeyPatch, constant: str, operation: str
) -> None:
    monkeypatch.setattr(builder, constant, 0)
    with pytest.raises(BuildError, match=f"{operation} timed out"):
        await build(isolated_build)


@pytest.mark.parametrize("name", ["demo", ".demo.previous"])
async def test_publish_rejects_linked_directory(
    isolated_build: Blueprint, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    target = tmp_path / "dist" / name
    target.parent.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    try:
        target.symlink_to(outside, target_is_directory=True)
    except OSError:
        target.mkdir()
        monkeypatch.setattr(_BuildPath, "is_junction", lambda path: path == target)
    with pytest.raises(BuildError, match="linked directory"):
        await build(isolated_build)
    assert not list(outside.iterdir())
    assert not list(target.iterdir())


@pytest.mark.parametrize("cleanup_fails", [False, True])
async def test_cancel_during_workspace_cleanup_waits_before_publication(
    isolated_build: Blueprint, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, cleanup_fails: bool
) -> None:
    target = tmp_path / "dist/demo"
    target.mkdir(parents=True)
    (target / "previous").touch()
    started = asyncio.Event()
    release = threading.Event()
    finished = threading.Event()
    loop = asyncio.get_running_loop()
    cleanup = TemporaryDirectory.cleanup

    def delayed(directory: TemporaryDirectory[str]) -> None:
        if Path(directory.name).parent != tmp_path / ".goldforge/tmp":
            cleanup(directory)
            return
        loop.call_soon_threadsafe(started.set)
        assert release.wait(5)
        cleanup(directory)
        finished.set()
        if cleanup_fails:
            raise PermissionError("workspace locked")

    monkeypatch.setattr(_BuildDirectory, "cleanup", delayed)
    await _cancel_during_io(build(isolated_build), started, release, finished)
    assert list(target.iterdir()) == [target / "previous"]
    log_path = await asyncio.to_thread(lambda: next(tmp_path.rglob("*.log")))
    log = log_path.read_text(encoding="utf-8")
    assert "Build cancelled" in log
    if cleanup_fails:
        assert "workspace locked" in log


@pytest.mark.parametrize("stage", ["open", "Fetching sources", "Cleaning up workspace"])
async def test_cancel_waits_for_log_io_before_closing(
    isolated_build: Blueprint, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stage: str
) -> None:
    loop = asyncio.get_running_loop()
    started = asyncio.Event()
    release = threading.Event()
    finished = threading.Event()
    stream = MagicMock()
    messages: list[str] = []

    def block() -> None:
        loop.call_soon_threadsafe(started.set)
        assert release.wait(5)
        stream.close.assert_not_called()
        finished.set()

    def open_log(*_args: object, **_kwargs: object) -> MagicMock:
        if stage == "open":
            block()
        return stream

    def write(text: str) -> None:
        messages.append(text)
        if stage in text:
            block()

    stream.write.side_effect = write
    stream.__enter__.return_value.write.side_effect = messages.append
    monkeypatch.setattr(_BuildPath, "open", open_log)
    await _cancel_during_io(build(isolated_build), started, release, finished)
    stream.close.assert_called_once()
    assert "".join(messages).splitlines().count("Build cancelled") == 1
    assert not (tmp_path / "dist/demo").exists()


@pytest.mark.parametrize("operation", ["write", "close"])
async def test_log_failure_is_a_build_error_before_publication(
    isolated_build: Blueprint, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, operation: str
) -> None:
    journal = MagicMock(closed=False)
    getattr(journal, operation).side_effect = OSError("disk full")
    monkeypatch.setattr(_BuildPath, "open", MagicMock(return_value=journal))
    with pytest.raises(BuildError, match="disk full"):
        await build(isolated_build)
    assert not (tmp_path / "dist/demo").exists()


async def test_final_log_write_failure_survives_close_failure(
    isolated_build: Blueprint, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    failure = OSError("disk full")

    def write(text: str) -> None:
        if "Cleaning up workspace" in text:
            raise failure

    stream = MagicMock()
    stream.write.side_effect = write
    stream.close.side_effect = OSError("close failed")
    monkeypatch.setattr(_BuildPath, "open", MagicMock(return_value=stream))
    with pytest.raises(BuildError) as error:
        await build(isolated_build)
    assert error.value.__cause__ is failure
    stream.close.assert_called_once()
    assert not (tmp_path / "dist/demo").exists()


async def test_log_closes_when_callback_error_cannot_be_formatted(
    isolated_build: Blueprint, monkeypatch: pytest.MonkeyPatch
) -> None:
    failure = _UnprintableError()
    stream = MagicMock()
    monkeypatch.setattr(_BuildPath, "open", MagicMock(return_value=stream))

    def fail(event: BuildProgress) -> None:
        if event.stage == "Fetching sources":
            raise failure

    with pytest.raises(BuildError) as error:
        await build(isolated_build, on_progress=fail)
    stream.close.assert_called_once()
    assert error.value.__cause__ is failure
    assert "_UnprintableError" in str(error.value)
    assert any("_UnprintableError" in call.args[0] for call in stream.write.call_args_list)


async def test_log_failure_preserves_original_error(
    isolated_build: Blueprint, monkeypatch: pytest.MonkeyPatch
) -> None:
    journal = MagicMock(closed=False)
    journal.write.side_effect = OSError("disk full")
    journal.close.side_effect = OSError("close failed")
    monkeypatch.setattr(_BuildPath, "open", MagicMock(return_value=journal))
    monkeypatch.setattr(
        Blueprint, "patch_paths", MagicMock(side_effect=BuildError("missing patch"))
    )
    with pytest.raises(BuildError, match="missing patch"):
        await build(isolated_build)


@pytest.mark.docker
async def test_nondefault_branch(project: Blueprint, docker: None) -> None:
    release = replace(project, project=replace(project.project, source_ref="release"))
    result = await build(release)
    assert (result.artifacts_dir / "bin/result").read_bytes() == b"three\n"


async def test_clone_failure_keeps_credentials_out_of_logs(
    manifest: Blueprint, monkeypatch: pytest.MonkeyPatch
) -> None:
    url = "https://user:private-password@example.org/demo.git"
    configured = replace(manifest, project=replace(manifest.project, source_url=url))
    process = MagicMock(spec=asyncio.subprocess.Process, returncode=128)
    process.stdout = asyncio.StreamReader()
    process.stdout.feed_data(b"fatal: unable to access https://private-password@example.org/\n")
    process.stdout.feed_eof()
    process.wait = AsyncMock(return_value=128)
    monkeypatch.setattr(_process, "create_subprocess_exec", AsyncMock(return_value=process))
    if os.name == "nt":
        monkeypatch.setattr(_process, "_windows_job", lambda _: None)
    lines: list[str] = []
    with pytest.raises(BuildError, match="clone") as error:
        await build(configured, on_log=lines.append)
    assert error.value.log_path is not None
    assert "private-password" not in error.value.log_path.read_text(encoding="utf-8")
    assert "private-password" not in str(error.value)
    assert all("private-password" not in line for line in lines)


async def test_missing_build_settings_is_rejected(manifest: Blueprint) -> None:
    with pytest.raises(BuildError, match="build"):
        await build(replace(manifest, build=None))


async def test_unknown_source_ref_is_rejected(project: Blueprint) -> None:
    with pytest.raises(BuildError, match="checkout") as error:
        await build(replace(project, project=replace(project.project, source_ref="unknown")))
    assert error.value.log_path is not None
    assert error.value.log_path.is_file()


async def test_missing_patch_fails_before_checkout(manifest: Blueprint) -> None:
    with pytest.raises(BuildError, match=r"missing\.patch"):
        await build(replace(manifest, project=replace(manifest.project, source_ref="main")))


async def test_rejects_patch_outside_blueprint(
    manifest: Blueprint, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    patch = tmp_path / "different-name" / "patches" / "one.patch"
    outside = tmp_path / "outside.patch"
    patch.rename(outside)
    try:
        patch.symlink_to(outside)
    except OSError as exc:
        if getattr(exc, "winerror", None) != 1314:
            raise
        resolve = Path.resolve

        def resolve_link(path: Path, strict: bool = False) -> Path:
            return outside if path == patch else resolve(path, strict=strict)

        monkeypatch.setattr(Path, "resolve", resolve_link)
    with pytest.raises(BuildError, match="unsafe patch"):
        await build(manifest)


@pytest.mark.docker
async def test_make_build_passes_arguments_to_the_selected_target(
    project: Blueprint, docker: None
) -> None:
    assert project.build is not None
    spec = replace(
        project.build,
        build_system="make",
        pre_build=(
            "mkdir build",
            """echo 'default: ; false' > Makefile""",
            """echo 'package: ; echo "$(LABEL)" > build/result' >> Makefile""",
        ),
        configure_args=("LABEL=two words", "package"),
    )
    result = await build(replace(project, build=spec))
    assert (result.artifacts_dir / "bin/result").read_bytes() == b"two words\n"


@pytest.mark.docker
@pytest.mark.parametrize("system", ["cmake", "ambuild"])
async def test_build_hooks_run_in_workspace(project: Blueprint, docker: None, system: str) -> None:
    post_build = ['test "$PWD" = /workspace', "cp build/result final"]
    if system == "cmake":
        post_build.append("grep -Fx 'LABEL:UNINITIALIZED=two words' build/CMakeCache.txt")
    sample = Blueprint.from_mapping(
        {
            "project": {
                "name": "sample",
                "source_url": project.project.source_url,
                "source_ref": "v1",
            },
            "build": {
                "build_system": system,
                "pre_build": ["test ! -e deps", "echo prepared > value", "cd /tmp"],
                "configure_args": [
                    "--label=two words" if system == "ambuild" else "-DLABEL=two words"
                ],
                "post_build": post_build,
                "artifacts": {"final": "result"},
            },
        }
    )
    progress: list[BuildProgress] = []
    result = await build(sample, on_progress=progress.append)
    assert (
        BuildProgress("Configuring AMBuild" if system == "ambuild" else "Configuring CMake")
        in progress
    )
    assert (result.artifacts_dir / "result").read_bytes() == b"prepared\n"


@pytest.mark.docker
@pytest.mark.parametrize("hook", ["pre_build", "post_build"])
async def test_failed_hook_does_not_publish(project: Blueprint, docker: None, hook: str) -> None:
    assert project.build is not None
    steps = ("false", "echo unexpected")
    if hook == "pre_build":
        broken = replace(project.build, pre_build=steps)
    else:
        broken = replace(project.build, post_build=steps)
    with pytest.raises(BuildError, match="docker start"):
        await build(replace(project, build=broken))
    assert not await asyncio.to_thread(Path("dist/demo").exists)


@pytest.fixture
async def project_with_deps(project: Blueprint, tmp_path: Path) -> Blueprint:
    repo = tmp_path / "source"
    (repo / "deps").mkdir()
    (repo / "deps/owned").touch()
    git_cmd = ("git", "-C", str(repo))
    await _command(*git_cmd, "add", "deps")
    commit = (*git_cmd, "-c", "user.name=Test", "-c", "user.email=test@example.org")
    await _command(*commit, "commit", "-m", "deps")
    main = replace(project.project, source_ref="main")
    return replace(project, project=main, patches=project.patches[:1])


async def test_build_rejects_source_deps_for_repositories(project_with_deps: Blueprint) -> None:
    assert project_with_deps.build is not None
    spec = replace(project_with_deps.build, repositories={"sdk": "https://example.org/sdk.git"})

    with pytest.raises(BuildError, match=r"deps/.*reserved.*repositories"):
        await build(replace(project_with_deps, build=spec))


async def test_patch_preparation_rejects_source_deps_for_downloads(
    project_with_deps: Blueprint,
) -> None:
    assert project_with_deps.build is not None
    spec = replace(project_with_deps.build, downloads={"sdk.tar": "https://example.org/sdk.tar"})

    with pytest.raises(BuildError, match=r"deps/.*reserved.*downloads"):
        async with builder.prepare_patches(replace(project_with_deps, build=spec)):
            pytest.fail("Accepted a reserved deps directory")


async def test_dependencies_are_fetched_into_deps(isolated_build: Blueprint) -> None:
    sdk = "https://example.org/sdk.git"
    archive = "https://example.org/data.tar"
    assert isolated_build.build is not None
    spec = replace(isolated_build.build, repositories={"sdk": sdk}, downloads={"data.tar": archive})
    progress: list[BuildProgress] = []

    await build(replace(isolated_build, build=spec), on_progress=progress.append)

    assert BuildProgress("Fetching sdk") in progress
    assert BuildProgress("Fetching data.tar") in progress
    run = cast("AsyncMock", builder._run)
    clone = next(call for call in run.await_args_list if sdk in call.args)
    download = next(call for call in run.await_args_list if archive in call.args)
    assert clone.args[:2] == ("git", "clone")
    assert (sdk, "sdk") in pairwise(clone.args)
    assert clone.kwargs["cwd"].name == "deps"
    assert download.args[:2] == ("curl", "-q")
    assert "--location" in download.args
    assert ("--proto-redir", "=https") in pairwise(download.args)
    assert ("-o", "data.tar") in pairwise(download.args)
    assert ("--", archive) in pairwise(download.args)
    assert download.kwargs["cwd"] == clone.kwargs["cwd"]


async def test_failed_dependency_stops_before_docker(project: Blueprint, tmp_path: Path) -> None:
    # The project fixture allows only local Git transport.
    assert project.build is not None
    spec = replace(project.build, repositories={"sdk": "https://example.org/sdk.git"})
    progress: list[BuildProgress] = []

    with pytest.raises(BuildError, match="git clone"):
        await build(replace(project, build=spec), on_progress=progress.append)

    assert BuildProgress("Fetching sdk") in progress
    assert BuildProgress("Preparing container") not in progress
    assert not (tmp_path / "dist/demo").exists()


async def test_unsupported_build_system_fails_before_checkout(isolated_build: Blueprint) -> None:
    assert isolated_build.build is not None
    unsupported = replace(isolated_build.build, build_system="unknown")
    with pytest.raises(BuildError, match="Unsupported build system: unknown"):
        await build(replace(isolated_build, build=unsupported))


@pytest.mark.docker
@pytest.mark.parametrize("remove", [False, True], ids=["edit", "remove"])
async def test_direct_build_applies_checked_bytes(
    project: Blueprint, docker: None, remove: bool
) -> None:
    first, _, missing = project.patches
    disabled = replace(missing, enabled=False, applies_to=("*",))
    configured = replace(project, patches=(first, disabled))
    path = configured.patch_paths()[0]

    def change_original(event: BuildProgress) -> None:
        if event.stage == "Applying patches":
            if remove:
                path.unlink()
            else:
                path.write_bytes(path.read_bytes().replace(b"+two", b"+changed"))

    result = await build(configured, on_progress=change_original)

    assert (result.artifacts_dir / "bin/result").read_bytes() == b"two\n"


@pytest.mark.docker
async def test_direct_build_skips_incompatible_patches(project: Blueprint, docker: None) -> None:
    first, dependent, excluded = project.patches
    result = await build(replace(project, patches=(dependent, first, excluded)))

    assert (result.artifacts_dir / "bin/result").read_bytes() == b"two\n"


async def test_direct_build_rejects_corrupt_patch(project: Blueprint) -> None:
    _, second = await asyncio.to_thread(project.patch_paths)
    await asyncio.to_thread(second.write_bytes, b"not a patch\n")
    with pytest.raises(BuildError, match=r"two\.patch"):
        await build(project)


async def test_patch_conflict_stops_before_docker(project: Blueprint) -> None:
    _, second = await asyncio.to_thread(project.patch_paths)
    await asyncio.to_thread(
        second.write_bytes, b"--- a/value\n+++ b/value\n@@ -1 +1 @@\n-one\n+three\n"
    )
    with pytest.raises(BuildError, match="apply"):
        await build(project)


@pytest.mark.docker
async def test_failed_configuration_does_not_publish(project: Blueprint, docker: None) -> None:
    assert project.build is not None
    broken = replace(project.build, cmake_args=("--invalid-option",))
    with pytest.raises(BuildError, match="docker start") as error:
        await build(replace(project, build=broken))
    assert error.value.log_path is not None
    assert "invalid-option" in error.value.log_path.read_text(encoding="utf-8")
    assert not await asyncio.to_thread(Path("dist/demo").exists)


async def test_cleanup_does_not_mask_create_failure(
    isolated_build: Blueprint, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def command(*args: str, **_kwargs: object) -> None:
        if args[:2] == ("docker", "create"):
            raise BuildError("create failed")
        if args[:2] == ("docker", "rm"):
            raise BuildError("removal failed")

    monkeypatch.setattr(builder, "_run", command)
    with pytest.raises(BuildError, match="create failed") as error:
        await build(isolated_build)
    assert error.value.log_path is not None
    assert "removal failed" in error.value.log_path.read_text(encoding="utf-8")


async def test_compiler_log_preserves_diagnostics_and_progress_in_order(
    manifest: Blueprint, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert manifest.build is not None
    spec = replace(manifest.build, artifacts={"extra": Artifact("extra", optional=True)})
    loop = asyncio.get_running_loop()
    lines: list[str] = []

    def observe(line: str) -> None:
        assert asyncio.get_running_loop() is loop
        lines.append(line)

    @asynccontextmanager
    async def command(*args: str, **_kwargs: object) -> AsyncGenerator[MagicMock]:
        process = MagicMock()
        process.wait = AsyncMock(return_value=0)
        chunks = []
        if args[:2] == ("docker", "start"):
            chunks = [f"{args[-1]}:extra diagnostic\n[ 50%] first\nsec".encode(), b"ond\nlast"]
        if args[:2] == ("docker", "cp") and ":/workspace/" in args[2]:
            await asyncio.to_thread(Path(args[3]).touch)
        process.stdout.read = AsyncMock(side_effect=[*chunks, b""])
        yield process

    monkeypatch.setattr(builder, "open_process", command)
    result = await build(replace(manifest, build=spec, patches=()), on_log=observe)
    assert lines[0].endswith(":extra diagnostic")
    assert lines[1:] == ["[ 50%] first", "second", "last"]
    log = result.log_path.read_text(encoding="utf-8")
    assert f"{lines[0]}\nCompiling 50%\n[ 50%] first\nsecond\nlast\n" in log
    assert (result.artifacts_dir / "extra").is_file()


@pytest.mark.docker
async def test_optional_artifacts_follow_build_output(project: Blueprint, docker: None) -> None:
    assert project.build is not None
    spec = replace(
        project.build,
        artifacts={
            **project.build.artifacts,
            "build/extra file": Artifact("extra", optional=True),
            "build/extra": Artifact("missing", optional=True),
        },
    )
    with_extra = replace(spec, post_build=("cp build/result 'build/extra file'",))
    first = await build(replace(project, build=with_extra))
    assert (first.artifacts_dir / "extra").read_bytes() == b"three\n"
    assert not (first.artifacts_dir / "missing").exists()

    second = await build(replace(project, build=spec))
    assert not (second.artifacts_dir / "extra").exists()
    assert (second.artifacts_dir / "bin/result").read_bytes() == b"three\n"


@pytest.mark.docker
async def test_publish_directory_contents_at_root(project: Blueprint, docker: None) -> None:
    assert project.build is not None
    spec = replace(
        project.build,
        post_build=("mkdir -p package/bin", "cp build/result package/bin/", "touch package/config"),
        artifacts={"package/.": "."},
    )
    result = await build(replace(project, build=spec))
    assert (result.artifacts_dir / "bin/result").read_bytes() == b"three\n"
    assert (result.artifacts_dir / "config").is_file()


@pytest.mark.docker
async def test_missing_artifact_preserves_previous_build(
    project: Blueprint, docker: None, tmp_path: Path
) -> None:
    assert project.build is not None
    previous = tmp_path / "dist/demo"
    previous.mkdir(parents=True)
    (previous / "old").write_bytes(b"previous")
    broken = replace(project.build, artifacts={"build/result": "new", "build/absent": "bin/result"})
    with pytest.raises(BuildError, match="absent"):
        await build(replace(project, build=broken))
    assert (previous / "old").read_bytes() == b"previous"
    assert not (previous / "new").exists()


@pytest.mark.docker
async def test_cancel_stops_container(project: Blueprint, docker: None) -> None:
    assert project.build is not None
    waiting = replace(project.build, cmake_args=("-DWAIT=ON",))
    name = f"cancel-{uuid4().hex}"
    project = replace(project, project=replace(project.project, name=name), build=waiting)
    started = asyncio.Event()

    def log(line: str) -> None:
        if "Building sample" in line:
            started.set()

    async with asyncio.timeout(30), asyncio.TaskGroup() as tasks:
        task = tasks.create_task(build(project, on_log=log))
        await started.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    assert not await _command("docker", "ps", "-aq", "--filter", f"name=goldforge-{name}-")
