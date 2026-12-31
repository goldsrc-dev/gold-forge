"""Build a configured blueprint in an isolated Docker container."""

import asyncio
import re
import shlex
import shutil
from collections.abc import AsyncGenerator, Awaitable, Callable, Coroutine, Iterable
from contextlib import asynccontextmanager, suppress
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Self, TextIO
from uuid import uuid4

from filelock import AsyncFileLock, Timeout

from . import git
from ._process import open_process
from .blueprint import Artifact, Blueprint, BuildSpec, PatchSpec, is_patch_applicable
from .exceptions import BuildError
from .i18n import gettext, ngettext, retranslate

__all__ = [
    "BuildProgress",
    "BuildResult",
    "PreparedSources",
    "build",
    "compatible_patches",
    "prepare_patches",
    "require_build_settings",
]

_IMAGE = "hun1er/oracle-7-cxx-build-env-gnu"
_PREPARE = """
cd /workspace
git config --global --add safe.directory /workspace
find . -type f -name '*.sh' -exec chmod +x {} +
"""
_CMAKE = """
cmake -S . -B build "$@"
cmake --build build --parallel "$(nproc)"
"""
_AMBUILD = """
mkdir build
cd build
python3 ../configure.py "$@"
ambuild
"""
_BUILD_SYSTEMS = {
    "cmake": ("CMake", _CMAKE),
    "ambuild": ("AMBuild", _AMBUILD),
    "make": ("Make", 'make -j"$(nproc)" "$@"'),
}
_PERCENT = re.compile(r"^\[\s*(\d+%)\]")
_SOURCE_TIMEOUT = 300
_BUILD_TIMEOUT = 3600
_CONTAINER_REMOVAL_TIMEOUT = 15
_LOCK_TIMEOUT = 15


@dataclass(frozen=True, slots=True)
class BuildProgress:
    """Current build stage and optional detail, such as a ref, count, or percentage."""

    stage: str
    progress: str = ""


@dataclass(frozen=True, slots=True)
class BuildResult:
    """Paths to the project's current artifacts and this run's log.

    A later build can replace the contents of artifacts_dir.
    """

    artifacts_dir: Path
    log_path: Path


@dataclass(frozen=True, slots=True)
class PreparedSources:
    """Clean checkout owned by prepare_patches, reusable until its context exits.

    Patches retain their manifest order and default selection, including
    compatible patches that start unchecked.
    """

    patches: tuple[PatchSpec, ...]
    _blueprint: Blueprint = field(repr=False)
    _source: Path = field(repr=False)

    def copy_to(self, workspace: Path, requested: Blueprint) -> tuple[Path, ...]:
        """Copy the checkout into an empty workspace and return selected patch paths.

        Raise BuildError before copying if the project or build settings differ,
        a patch file is unknown, or its applies_to rule has changed. The request
        may omit patches or change which ones are enabled.

        Returned paths point to compatible, enabled patches in the original
        manifest order and remain valid only inside the preparation context.
        """
        if self._blueprint.project != requested.project or self._blueprint.build != requested.build:
            raise BuildError(gettext("Prepared sources belong to a different build"))
        rules = {patch.file: patch.applies_to for patch in self._blueprint.patches}
        for patch in requested.patches:
            if rules.get(patch.file) != patch.applies_to:
                raise BuildError(
                    gettext("Prepared sources do not match patch: {file}").format(file=patch.file)
                )
        enabled = {patch.file for patch in requested.patches if patch.enabled}
        selected = frozenset(patch for patch in self.patches if patch.file in enabled)
        paths = self._blueprint.with_selected_patches(selected).patch_paths()
        shutil.copytree(self._source, workspace, symlinks=True, dirs_exist_ok=True)
        return paths


async def _wait_for_io[T](operation: Coroutine[object, object, T]) -> T:
    """Delay cancellation until the worker has released its files."""
    task = asyncio.create_task(operation)
    cancelled = None
    while not task.done():
        try:
            await asyncio.wait({task})
        except asyncio.CancelledError as exc:
            cancelled = exc
    if cancelled is None:
        return task.result()
    try:
        task.result()
    except Exception as exc:
        raise cancelled from exc
    raise cancelled


def _error_message(exc: BaseException) -> str:
    """A callback can raise an exception whose string conversion also fails."""
    try:
        message = retranslate(exc) if isinstance(exc, Exception) else str(exc)
        return message or type(exc).__name__
    except Exception:  # noqa: BLE001  # Keep the original exception as the cause.
        return type(exc).__name__


class _BuildLog:
    """Keep callbacks on the event loop and serialize disk writes in input order."""

    def __init__(
        self,
        project: str,
        on_progress: Callable[[BuildProgress], None] | None,
        on_log: Callable[[str], None] | None,
    ) -> None:
        self._directory = Path.cwd() / ".goldforge" / "logs" / project
        self._on_progress = on_progress
        self._on_log = on_log
        self._pending: list[str] = []
        self._file: TextIO | None = None

    @asynccontextmanager
    async def recording(self) -> AsyncGenerator[Self]:
        """Own the log through publication, including diagnostics after closure."""
        opened = False
        try:
            await _wait_for_io(asyncio.to_thread(self._open))
            opened = True
            yield self
            await self.close()
        except asyncio.CancelledError:
            self.note(gettext("Build cancelled"))
            raise
        except Exception as exc:
            self.note(gettext("Build failed: {error}").format(error=_error_message(exc)))
            raise
        finally:
            # A final log write must not change the build outcome
            with suppress(OSError, asyncio.CancelledError):
                if self._file is not None:
                    await self.close()
                elif opened:
                    await self.flush()

    async def close(self) -> None:
        """Finish the primary log before the directory swap."""
        if self._file is not None:
            await _wait_for_io(asyncio.to_thread(self._close, self._file))

    async def write(self, lines: Iterable[str]) -> None:
        """Finish each chunk before reading more output, bounding slow-disk backlog."""
        for line in lines:
            self._pending.append(line)
            if self._on_log is not None:
                self._on_log(line)
        await self.flush()

    def progress(self, stage: str, progress: str = "") -> None:
        self._pending.append(f"{stage} {progress}".rstrip())
        if self._on_progress is not None:
            self._on_progress(BuildProgress(stage, progress))

    def note(self, message: str) -> None:
        self._pending.append(message)

    async def flush(self) -> None:
        if self._pending:
            await _wait_for_io(asyncio.to_thread(self._flush))

    def _open(self) -> None:
        self._directory.mkdir(parents=True, exist_ok=True)
        timestamp = datetime.now(UTC).strftime("%Y-%m-%d_%H-%M-%S")
        number = 1
        while True:
            suffix = "" if number == 1 else f"_{number}"
            path = self._directory / f"{timestamp}{suffix}.log"
            try:
                self._file = path.open(
                    "x", encoding="utf-8", errors="backslashreplace", buffering=1
                )
            except FileExistsError:
                number += 1
                continue
            self.path = path
            return

    def _flush(self) -> None:
        lines, self._pending = self._pending, []
        text = "\n".join(lines) + "\n"
        if self._file is not None:
            self._file.write(text)
            return
        with self.path.open("a", encoding="utf-8", errors="backslashreplace") as stream:
            stream.write(text)

    def _close(self, stream: TextIO) -> None:
        try:
            if self._pending:
                self._flush()
        except BaseException:
            with suppress(OSError):
                stream.close()
            raise
        else:
            stream.close()
        finally:
            self._file = None


@asynccontextmanager
async def _timeout(operation: str, seconds: int) -> AsyncGenerator[None]:
    """Report an expired deadline as BuildError and preserve unrelated TimeoutErrors."""
    deadline = asyncio.timeout(seconds)
    try:
        async with deadline:
            yield
    except TimeoutError as exc:
        if not deadline.expired():
            raise
        raise BuildError(
            ngettext(
                "{operation} timed out after {seconds} second",
                "{operation} timed out after {seconds} seconds",
                seconds,
            ).format(operation=operation, seconds=seconds)
        ) from exc


async def _finish_io[T](
    journal: _BuildLog, stage: str, operation: Callable[[], Coroutine[object, object, T]]
) -> T:
    """Finish the operation even if reporting progress fails."""

    async def run() -> T:
        try:
            journal.progress(stage)
        finally:
            result = await operation()
        return result

    try:
        return await _wait_for_io(run())
    except asyncio.CancelledError as exc:
        if exc.__cause__ is not None:
            journal.note(
                gettext("{stage} failed: {error}").format(
                    stage=stage, error=_error_message(exc.__cause__)
                )
            )
        raise


@asynccontextmanager
async def _cleanup(
    journal: _BuildLog, stage: str, release: Callable[[], Coroutine[object, object, None]]
) -> AsyncGenerator[None]:
    """Report a secondary cleanup failure without replacing the original exception."""

    failed = True
    try:
        yield
        failed = False
    finally:
        try:
            await _finish_io(journal, retranslate(stage), release)
        except Exception as exc:
            if not failed:
                raise
            journal.note(
                gettext("{stage} failed: {error}").format(stage=stage, error=_error_message(exc))
            )


async def _run(
    *args: str,
    log: Callable[[Iterable[str]], Awaitable[None]] | None = None,
    env: dict[str, str] | None = None,
    cwd: Path | None = None,
) -> None:
    async with open_process(*args, env=env, cwd=cwd, merge_stderr=True) as process:
        stream = process.stdout
        if stream is None:
            raise BuildError(gettext("Cannot read command output because the pipe is missing"))
        pending = b""
        while chunk := await stream.read(65536):
            if log is None:
                continue
            lines = re.split(rb"[\r\n]+", pending + chunk)
            pending = lines.pop()
            if len(pending) >= 65536:
                lines.append(pending)
                pending = b""
            await log(line.decode(errors="replace") for line in lines if line)
        if pending and log is not None:
            await log((pending.decode(errors="replace"),))
        if status := await process.wait():
            raise BuildError(
                gettext("{command} {action} failed with exit code {status}").format(
                    command=args[0], action=args[1], status=status
                )
            )


async def _fetch_dependencies(
    spec: BuildSpec, source: Path, env: dict[str, str], journal: _BuildLog
) -> None:
    await git.checkout_submodules(
        source,
        spec.submodules,
        env,
        lambda path: journal.progress(gettext("Fetching {path}").format(path=path)),
    )
    if not (spec.repositories or spec.downloads):
        return
    deps = source / "deps"
    try:
        deps.mkdir()
    except FileExistsError as exc:
        raise BuildError(
            gettext(
                "The source tree already contains 'deps'. The deps/ path is reserved "
                "for [build.repositories] and [build.downloads]."
            )
        ) from exc
    for name, url in spec.repositories.items():
        journal.progress(gettext("Fetching {name}").format(name=name))
        await _run(
            "git",
            "clone",
            "--depth=1",
            "-c",
            "core.autocrlf=false",
            "--",
            url,
            name,
            cwd=deps,
            env=env,
        )
    for name, url in spec.downloads.items():
        journal.progress(gettext("Fetching {name}").format(name=name))
        await _run(
            "curl",
            "-q",
            "-gfsS",
            "--location",
            "--proto-redir",
            "=https",
            "-o",
            name,
            "--",
            url,
            cwd=deps,
            log=journal.write,
        )


async def _fetch_sources(
    blueprint: Blueprint,
    source: Path,
    journal: _BuildLog,
) -> None:
    project = blueprint.project
    journal.progress(gettext("Fetching sources"))
    await journal.flush()
    env = await git.command_environment()

    # Git may rewrite the remote URL in diagnostics before origin is removed
    await _run(
        "git",
        "clone",
        "--no-local",
        "--no-checkout",
        "-c",
        "core.autocrlf=false",
        "-c",
        "core.logAllRefUpdates=false",
        "--",
        project.source_url,
        str(source),
        env=env,
    )
    journal.progress(gettext("Checking out sources"), project.source_ref)
    ref = project.source_ref
    checkout = ("--detach", f"refs/tags/{ref}") if project.source_kind == "tag" else (ref,)
    await _run("git", "checkout", *checkout, "--", cwd=source, env=env)
    await _run("git", "remote", "remove", "origin", cwd=source, env=env)
    spec = blueprint.build
    if spec:
        await _fetch_dependencies(spec, source, env, journal)


@asynccontextmanager
async def _workspace(journal: _BuildLog) -> AsyncGenerator[Path]:
    root = Path.cwd() / ".goldforge" / "tmp"
    await asyncio.to_thread(root.mkdir, parents=True, exist_ok=True)
    directory = TemporaryDirectory(dir=root)
    source = Path(directory.name)

    async with _cleanup(
        journal, gettext("Cleaning up workspace"), lambda: asyncio.to_thread(directory.cleanup)
    ):
        yield source


async def _compatible_paths(
    source: Path, paths: tuple[Path, ...], optional: frozenset[Path] = frozenset()
) -> tuple[Path, ...]:
    """Check in manifest order. Optional patches never become prerequisites."""
    env = await git.command_environment()

    async def matches(name: str, diff: bytes) -> bool:
        async with open_process(
            "git",
            "apply",
            "--check",
            cwd=source,
            env=env,
            merge_stderr=True,
            stdin=asyncio.subprocess.PIPE,
        ) as process:
            output, _ = await process.communicate(diff)
            if process.returncode not in (0, 1):
                detail = output.decode(errors="replace").strip()
                raise BuildError(
                    gettext("git apply --check failed for {name}: {detail}").format(
                        name=name, detail=detail
                    )
                )
            return process.returncode == 0

    compatible = []
    defaults: list[bytes] = []
    for path in paths:
        diff = await _wait_for_io(asyncio.to_thread(path.read_bytes))
        applies = await matches(path.name, diff)
        if not applies and defaults:
            # Git checks separate arguments independently, even for dependent changes
            applies = await matches(path.name, b"\n".join([*defaults, diff]))
        if applies:
            compatible.append(path)
            if path not in optional:
                defaults.append(diff)
    return tuple(compatible)


async def compatible_patches(blueprint: Blueprint, source: Path) -> tuple[PatchSpec, ...]:
    """Return compatible patches in manifest order without changing the checkout.

    The source directory must contain the selected revision and its dependencies.
    Check each candidate independently, then retry mismatches with earlier
    compatible defaults. This does not guarantee arbitrary combinations apply.
    A failed Git command or malformed diff raises BuildError. Missing or unsafe
    patch files raise BlueprintValidationError.
    """
    candidates = tuple(
        p for p in blueprint.patches if is_patch_applicable(p, blueprint.project.source_ref)
    )
    selected = blueprint.with_selected_patches(frozenset(candidates))
    paths = await asyncio.to_thread(selected.patch_paths)
    files = tuple(zip(candidates, paths, strict=True))
    optional = frozenset(path for patch, path in files if not patch.enabled)
    compatible = await _compatible_paths(source, paths, optional)
    return tuple(patch for patch, path in files if path in compatible)


@asynccontextmanager
async def prepare_patches(
    blueprint: Blueprint, on_progress: Callable[[BuildProgress], None] | None = None
) -> AsyncGenerator[PreparedSources | None]:
    """Fetch the revision and dependencies once for patch selection and retries.

    Yield None without fetching when no ref pattern matches. Otherwise pass the
    yielded sources to build inside this context. Each attempt uses the same
    checked patch copies. Exiting removes the checkout and those copies.

    Fetching sources and checking patches share a five-minute timeout. The
    timeout ends before yielding, so it does not limit patch selection or retries.
    Preparation errors propagate after cleanup. Progress runs on the event loop.
    """
    if not any(is_patch_applicable(p, blueprint.project.source_ref) for p in blueprint.patches):
        yield None
        return
    async with (
        _BuildLog(blueprint.project.name, on_progress, None).recording() as journal,
        _workspace(journal) as workspace,
    ):
        source = workspace / "source"
        async with _timeout(gettext("Preparing sources"), _SOURCE_TIMEOUT):
            await _fetch_sources(blueprint, source, journal)
            snapshot = await _finish_io(
                journal,
                gettext("Checking patches"),
                lambda: asyncio.to_thread(blueprint.snapshot_patches, workspace),
            )
            patches = await compatible_patches(snapshot, source)
        await journal.flush()
        yield PreparedSources(patches, snapshot, source)


def require_build_settings(blueprint: Blueprint) -> BuildSpec:
    """Return the build settings or raise BuildError if absent or unsupported."""
    spec = blueprint.build
    if spec is None:
        raise BuildError(gettext("No build settings for this project"))
    if spec.build_system not in _BUILD_SYSTEMS:
        raise BuildError(
            gettext("Unsupported build system: {build_system}").format(
                build_system=spec.build_system
            )
        )
    return spec


class _Publication:
    """Serialize recovery and the directory switch, never the slow deletion."""

    def __init__(self, target: Path, journal: _BuildLog) -> None:
        self._target = target
        self._previous = target.with_name(f".{target.name}.previous")
        self._journal = journal
        path = Path.cwd() / ".goldforge" / "locks" / f"{target.name}.lock"
        self._lock = AsyncFileLock(
            path, timeout=_LOCK_TIMEOUT, run_in_executor=False, fallback_to_soft=False
        )

    async def recover(self) -> None:
        """Restore an interrupted publication before fetching sources."""
        async with self._ready():
            pass

    async def publish(self, output: Path) -> None:
        """Recheck under lock even if another build ran while we compiled."""
        await self._journal.close()
        async with self._ready():
            discarded = self._replace(output)

        if discarded is not None:
            # Cancellation cannot undo the directory swap once the new build is live
            try:
                await self._discard(discarded)
            except asyncio.CancelledError:
                pass
            except Exception as exc:  # noqa: BLE001  # Observer failures cannot undo publication
                self._journal.note(
                    gettext("Warning: cleanup failed after publishing the build: {error}").format(
                        error=_error_message(exc)
                    )
                )

    @asynccontextmanager
    async def _ready(self) -> AsyncGenerator[None]:
        """Yield with the lock held and the backup name available."""
        try:
            while True:
                async with self._lock:
                    stale = self._restore()
                    if stale is None:
                        yield
                        return
                await self._discard(stale)
        except Timeout as exc:
            raise BuildError(
                gettext("Timed out waiting for publication lock for {project}").format(
                    project=self._target.name
                )
            ) from exc
        except OSError as exc:
            template = (
                gettext(
                    "Cannot publish build to {target}: {error}. "
                    "Check permissions and close any open files in the build directory."
                )
                if isinstance(exc, PermissionError)
                else gettext("Cannot publish build to {target}: {error}")
            )
            message = template.format(target=self._target, error=exc)
            raise BuildError(message) from exc

    def _restore(self) -> Path | None:
        for path in (self._target, self._previous):
            if path.is_symlink() or path.is_junction():
                raise BuildError(
                    gettext("Cannot replace linked directory: {path}").format(path=path)
                )
            if path.exists() and not path.is_dir():
                raise BuildError(gettext("Expected a directory: {path}").format(path=path))

        if not self._previous.exists():
            return None
        try:
            if self._target.exists():
                return self._detach()
            self._previous.rename(self._target)
        except OSError as exc:
            raise BuildError(
                gettext("Cannot recover {target} from {backup}: {error}").format(
                    target=self._target, backup=self._previous, error=exc
                )
            ) from exc
        self._journal.note(
            gettext("Restored previous build to {target}").format(target=self._target)
        )
        return None

    def _replace(self, output: Path) -> Path | None:
        """Switch without suspension and preserve the original error if rollback fails."""
        if not self._target.exists():
            output.rename(self._target)
            return None
        self._target.rename(self._previous)
        try:
            output.rename(self._target)
        except OSError:
            try:
                self._previous.rename(self._target)
            except OSError as exc:
                self._journal.note(
                    gettext("Rollback failed, backup retained at {backup}: {error}").format(
                        backup=self._previous, error=exc
                    )
                )
            raise
        try:
            return self._detach()
        except OSError as exc:
            self._journal.note(
                gettext("Warning: could not move the previous build at {backup}: {error}").format(
                    backup=self._previous, error=exc
                )
            )
            return None

    def _detach(self) -> Path:
        # A partially deleted backup must never be eligible for recovery
        return self._previous.rename(self._previous.with_name(f".discard-{uuid4().hex}"))

    async def _discard(self, path: Path) -> None:
        async def remove() -> None:
            try:
                await asyncio.to_thread(shutil.rmtree, path)
            except OSError as exc:
                self._journal.note(
                    gettext("Warning: could not remove previous build {path}: {error}").format(
                        path=path, error=exc
                    )
                )

        await _finish_io(self._journal, gettext("Removing previous build"), remove)


@asynccontextmanager
async def _build_sources(
    blueprint: Blueprint, sources: PreparedSources | None, journal: _BuildLog
) -> AsyncGenerator[Path]:
    async with _workspace(journal) as workspace:
        source = workspace
        async with _timeout(gettext("Preparing sources"), _SOURCE_TIMEOUT):
            if sources is not None:
                patches = await _finish_io(
                    journal,
                    gettext("Copying prepared sources"),
                    lambda: asyncio.to_thread(sources.copy_to, workspace, blueprint),
                )
            else:
                configured = blueprint
                if blueprint.patches:
                    source = workspace / "source"
                    enabled = frozenset(p for p in blueprint.patches if p.enabled)
                    selected = blueprint.with_selected_patches(enabled)
                    configured = await _finish_io(
                        journal,
                        gettext("Copying patches"),
                        lambda: asyncio.to_thread(selected.snapshot_patches, workspace),
                    )
                patches = await asyncio.to_thread(configured.patch_paths)
                await _fetch_sources(blueprint, source, journal)
                if patches:
                    journal.progress(gettext("Checking patches"))
                    patches = await _compatible_paths(source, patches)
            env = await git.command_environment() if patches else None
            for i, path in enumerate(patches, 1):
                journal.progress(gettext("Applying patches"), f"{i}/{len(patches)}")
                await journal.write((gettext("Applying {patch}").format(patch=path.name),))
                await _run(
                    "git",
                    "apply",
                    "--",
                    str(path),
                    cwd=source,
                    env=env,
                    log=journal.write,
                )
        yield source


@asynccontextmanager
async def _build_container(
    spec: BuildSpec, source: Path, project: str, journal: _BuildLog
) -> AsyncGenerator[tuple[str, set[str]]]:
    """Yield the stopped container and missing optional sources until collection ends."""
    name = f"goldforge-{project}-{uuid4().hex}"

    async def remove() -> None:
        async with _timeout(gettext("Removing container"), _CONTAINER_REMOVAL_TIMEOUT):
            await _run("docker", "rm", "--force", name, log=journal.write)

    journal.progress(gettext("Preparing container"))
    # Detect missing optional artifacts before exit so copy failures remain fatal
    markers = {
        f"{name}:{src}": src
        for src, artifact in spec.artifacts.items()
        if isinstance(artifact, Artifact) and artifact.optional
    }
    checks = []
    for marker, src in markers.items():
        path = shlex.quote(f"/workspace/{src}")
        checks.append(f"[[ -e {path} || -L {path} ]] || printf '\\n%s\\n' {shlex.quote(marker)}")

    missing: set[str] = set()

    def compiler_lines(lines: Iterable[str]) -> Iterable[str]:
        for line in lines:
            if line in markers:
                missing.add(markers[line])
                continue
            if match := _PERCENT.match(line):
                journal.progress(gettext("Compiling"), match[1])
            yield line

    script = "\n".join(
        (
            _PREPARE,
            *spec.pre_build,
            "cd /workspace",
            _BUILD_SYSTEMS[spec.build_system][1],
            "cd /workspace",
            *spec.post_build,
            *checks,
        )
    )
    async with (
        _cleanup(journal, gettext("Removing Docker container"), remove),
        _timeout(gettext("Docker build"), _BUILD_TIMEOUT),
    ):
        await _run(
            "docker",
            "create",
            "--name",
            name,
            "--network",
            "none",
            "-e",
            f"CFLAGS={spec.default_cflags}",
            "-e",
            f"CXXFLAGS={spec.default_cxxflags}",
            _IMAGE,
            "bash",
            "-ec",
            script,
            spec.build_system,
            *(spec.cmake_args if spec.build_system == "cmake" else ()),
            *spec.configure_args,
            log=journal.write,
        )
        await _run("docker", "cp", str(source), f"{name}:/workspace", log=journal.write)
        journal.progress(
            gettext("Configuring {system}").format(system=_BUILD_SYSTEMS[spec.build_system][0])
        )
        await journal.flush()
        await _run(
            "docker",
            "start",
            "--attach",
            name,
            log=lambda lines: journal.write(compiler_lines(lines)),
        )
        yield name, missing


async def _build_in_docker(
    spec: BuildSpec,
    source: Path,
    output: Path,
    project: str,
    journal: _BuildLog,
) -> None:
    async with _build_container(spec, source, project, journal) as (name, missing):
        for i, (src, artifact) in enumerate(spec.artifacts.items(), 1):
            journal.progress(gettext("Collecting artifacts"), f"{i}/{len(spec.artifacts)}")
            if src in missing:
                message = gettext("Optional artifact {src} not found. Skipping it.").format(src=src)
                await journal.write((message,))
                continue
            dest = artifact if isinstance(artifact, str) else artifact.path
            target = output / dest
            if not target.resolve().is_relative_to(output) or (dest != "." and target.exists()):
                raise BuildError(
                    gettext("Invalid or duplicate artifact destination: {dest}").format(dest=dest)
                )
            target.parent.mkdir(parents=True, exist_ok=True)
            try:
                await _run(
                    "docker", "cp", f"{name}:/workspace/{src}", str(target), log=journal.write
                )
            except BuildError as exc:
                raise BuildError(
                    gettext("Cannot collect artifact {src}: {error}").format(src=src, error=exc)
                ) from exc
            if target.is_symlink() or not target.exists():
                raise BuildError(gettext("Missing or unsafe artifact: {src}").format(src=src))


async def build(
    blueprint: Blueprint,
    *,
    sources: PreparedSources | None = None,
    on_progress: Callable[[BuildProgress], None] | None = None,
    on_log: Callable[[str], None] | None = None,
) -> BuildResult:
    """Build the selected revision in Docker and return the artifact and log paths.

    Apply enabled, compatible patches in manifest order. Pass sources from an
    open prepare_patches context to reuse the checkout and checked patch files
    across attempts. Each attempt uses a fresh copy and can change the patch
    selection subject to the constraints in PreparedSources.copy_to.
    Without prepared sources, the build takes a snapshot of enabled patches
    before fetching the revision, then checks and applies those copies.

    Each attempt has five minutes for source preparation, including patch
    application. The Docker build and artifact collection share a one-hour
    timeout. Container removal and each publication lock acquisition have
    separate 15-second timeouts.

    Both callbacks run on the event loop. The build calls on_log before writing
    each batch to disk. Before publication, a callback exception can abort the
    build. A TimeoutError raised by a callback keeps its own diagnostic.

    Recover interrupted publication before building. Under the same project lock,
    replace dist/<project> only after workspace cleanup and log closure.
    Cancellation before the swap preserves the previous build. Once the swap
    succeeds, cancellation or errors while removing the old build leave the
    new build in place and the call still returns successfully.

    On failure, raise BuildError with log_path set if a log was opened.
    Cleanup errors do not replace the original failure.
    """
    project = blueprint.project
    spec = require_build_settings(blueprint)
    dist = Path.cwd() / "dist" / project.name
    log_path = None
    try:
        dist.parent.mkdir(parents=True, exist_ok=True)
        async with _BuildLog(project.name, on_progress, on_log).recording() as journal:
            log_path = journal.path
            publication = _Publication(dist, journal)
            await publication.recover()
            staging = TemporaryDirectory(dir=dist.parent, prefix=".build-")
            output = Path(staging.name)
            try:
                async with _build_sources(blueprint, sources, journal) as source:
                    await _build_in_docker(spec, source, output, project.name, journal)
                await publication.publish(output)
            except BaseException:
                try:
                    await _wait_for_io(asyncio.to_thread(staging.cleanup))
                except OSError as exc:
                    journal.note(
                        gettext("{stage} failed: {error}").format(
                            stage=gettext("Cleaning up workspace"), error=exc
                        )
                    )
                raise
            # Release the finalizer without a cancellation point after publication
            staging.cleanup()
    except BuildError as exc:
        exc.log_path = log_path
        raise
    except Exception as exc:
        raise BuildError(_error_message(exc), log_path=log_path) from exc
    return BuildResult(dist, journal.path)
