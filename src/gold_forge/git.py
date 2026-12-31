"""Prepare isolated Git commands, check out submodules and discover versions."""

import asyncio
import os
import re
from collections.abc import Callable, Iterator, Mapping
from pathlib import Path, PurePosixPath
from typing import Final, NamedTuple
from urllib.parse import urlsplit

from ._process import open_process
from .exceptions import GoldForgeError
from .i18n import gettext

__all__ = [
    "checkout_submodule",
    "checkout_submodules",
    "command_environment",
    "display_repository",
    "list_tags",
]

_NONINTERACTIVE_SSH: Final = "ssh -o BatchMode=yes -o ConnectTimeout=5"
_PROTOCOLS: Final = ("file", "git", "http", "https", "ssh")
_REPOSITORY_ENV: Final = (
    # GIT_CONFIG can make git config read a different policy from other Git commands
    "GIT_CONFIG",
    "GIT_DIR",
    "GIT_GRAFT_FILE",
    "GIT_SHALLOW_FILE",
    "GIT_WORK_TREE",
    "GIT_INDEX_FILE",
    "GIT_COMMON_DIR",
    "GIT_OBJECT_DIRECTORY",
    "GIT_ALTERNATE_OBJECT_DIRECTORIES",
    # These modes conflict with --literal-pathspecs even for ordinary filenames
    "GIT_GLOB_PATHSPECS",
    "GIT_ICASE_PATHSPECS",
    "GIT_NOGLOB_PATHSPECS",
)
_TAGS_TIMEOUT: Final = 5.0
_VERSION_PATTERN: Final = re.compile(
    r"^v?(?P<core>[0-9]+(?:\.[0-9]+)*(?:p[0-9]+)?)"
    r"(?:-(?P<pre>[0-9a-z-]+(?:\.[0-9a-z-]+)*))?"
    r"(?:\+[0-9a-z-]+(?:\.[0-9a-z-]+)*)?$",
    re.IGNORECASE | re.ASCII,
)


def display_repository(source_url: str) -> str:
    """Strip user information, queries and fragments from URLs and SCP-style addresses.

    Preserve local paths, including drive-relative paths. Return "<repository>"
    if the URL parser rejects the address.
    """
    address = source_url.partition("?")[0].partition("#")[0]
    if "://" not in address:
        # D:repo could also name a remote host with a single-letter name
        if re.match(r"[a-zA-Z]:", source_url):
            return source_url
        scp = re.fullmatch(r"(?:[^/:@\\]+@)?((?:\[[^]]+\]|[^/:@\\]+):.*)", address)
        return scp[1] if scp else source_url
    try:
        url = urlsplit(source_url)
    except ValueError:
        return "<repository>"
    host = url.netloc.rpartition("@")[2]
    return url._replace(netloc=host, query="", fragment="").geturl()


async def _run_git(*args: str, env: dict[str, str]) -> tuple[int | None, bytes]:
    """Keep raw Git diagnostics, which can include credentials, out of user messages."""
    try:
        async with open_process("git", *args, env=env) as process:
            stdout, _ = await process.communicate()
            return process.returncode, stdout
    except FileNotFoundError as exc:
        raise GoldForgeError(gettext("Git is not installed or not available in PATH.")) from exc
    except (OSError, ValueError) as exc:
        raise GoldForgeError(gettext("Could not run Git.")) from exc


def _config_entries(output: bytes) -> Iterator[tuple[bytes, bytes]]:
    """Read git config --null --get-regexp without losing duplicate keys or multiline values."""
    for entry in output.split(b"\0"):
        if entry:
            key, _, value = entry.partition(b"\n")
            yield key, value


def _configured_protocols(output: bytes, *, from_user: bool) -> str:
    """Apply per-transport policy before the Git fallback and built-in defaults."""
    try:
        policies = {key.decode(): value.decode().lower() for key, value in _config_entries(output)}
    except UnicodeDecodeError as exc:
        raise GoldForgeError(gettext("Could not read Git configuration.")) from exc
    allowed = []
    for name in _PROTOCOLS:
        default = "user" if name == "file" else "always"
        policy = policies.get(f"protocol.{name}.allow", policies.get("protocol.allow", default))
        if policy == "always" or (policy == "user" and from_user):
            allowed.append(name)
    return ":".join(allowed)


async def _allowed_protocols(env: dict[str, str]) -> str:
    """Restrict manifest transports without overriding Git's protocol policy."""
    if "GIT_ALLOW_PROTOCOL" in env:
        allowed = env["GIT_ALLOW_PROTOCOL"].split(":")
        return ":".join(name for name in _PROTOCOLS if name in allowed)

    # Setting GIT_ALLOW_PROTOCOL masks protocol.*.allow, including explicit denials
    status, output = await _run_git(
        "config",
        "--null",
        "--get-regexp",
        rf"^protocol\.(({'|'.join(_PROTOCOLS)})\.)?allow$",
        env=env,
    )
    # git config --get-regexp exits with 1 when no keys match
    if status not in (0, 1):
        raise GoldForgeError(gettext("Could not read Git configuration."))
    from_user = env.get("GIT_PROTOCOL_FROM_USER", "1").lower() in {"1", "on", "yes", "true"}
    return _configured_protocols(output, from_user=from_user)


async def command_environment() -> dict[str, str]:
    """Return a copy of the environment for Git commands with terminal prompts disabled.

    Remove inherited repository and pathspec overrides, but keep explicit SSH
    commands. Limit supported transports to those allowed by GIT_ALLOW_PROTOCOL
    or, when unset, by Git configuration and defaults. Raise GoldForgeError
    if the transport policy cannot be read.
    """
    env = {
        **os.environ,
        "GIT_ASKPASS": "",
        "GIT_TERMINAL_PROMPT": "0",
        "GCM_INTERACTIVE": "never",
    }
    for key in _REPOSITORY_ENV:
        env.pop(key, None)
    if "GIT_SSH_COMMAND" not in env and "GIT_SSH" not in env:
        env["GIT_SSH_COMMAND"] = _NONINTERACTIVE_SSH
    env["GIT_ALLOW_PROTOCOL"] = await _allowed_protocols(env)
    return env


async def checkout_submodule(source: Path, path: str, url: str, env: dict[str, str]) -> None:
    """Initialize a submodule and check out its pinned commit using the blueprint URL.

    Supply the path relative to the owning repository (source) and the environment
    from command_environment(). In HEAD's .gitmodules, the path must also be
    the module name. Raise GoldForgeError if the mapping is missing, ambiguous
    or mismatched, or if Git fails.
    """
    status, configured = await _run_git(
        "-C",
        str(source),
        "config",
        "--blob",
        "HEAD:.gitmodules",
        "--null",
        "--get-regexp",
        r"^submodule\..*\.path$",
        env=env,
    )
    # Git looks up URL overrides by name, so a path alias could select the upstream URL
    expected_key = f"submodule.{path}.path".encode()
    expected_path = path.encode()
    matches = [
        (key, value)
        for key, value in _config_entries(configured)
        if key == expected_key or value == expected_path
    ]
    if status != 0 or matches != [(expected_key, expected_path)]:
        raise GoldForgeError(
            gettext("The submodule name must match its path {path}").format(path=path)
        )
    status, _ = await _run_git(
        "-C",
        str(source),
        "--literal-pathspecs",
        "-c",
        "core.autocrlf=false",
        "-c",
        "core.longpaths=true",
        # --config-env permits '=' in the module name
        f"--config-env=submodule.{path}.url=GOLD_FORGE_SUBMODULE_URL",
        "submodule",
        "update",
        "--init",
        "--checkout",
        "--",
        path,
        env={**env, "GOLD_FORGE_SUBMODULE_URL": url},
    )
    if status != 0:
        raise GoldForgeError(gettext("Cannot check out submodule {path}").format(path=path))


async def checkout_submodules(
    source: Path,
    submodules: Mapping[str, str],
    env: dict[str, str],
    on_fetch: Callable[[str], None] | None = None,
) -> None:
    """Check out declared submodules at their pinned commits, parents first.

    Map source-relative POSIX paths to blueprint URLs and pass the environment
    from command_environment(). Skip paths that are not submodules in the
    owning revision and all their descendants.

    Call on_fetch with the source-relative path before each checkout attempt.
    Callback exceptions propagate unchanged. Git failures raise GoldForgeError.
    Earlier checkouts remain in place on failure.
    """
    checked_out = {PurePosixPath()}
    for name in sorted(submodules):
        path = PurePosixPath(name)
        owner = next((p for p in path.parents if p.as_posix() in submodules), PurePosixPath())
        if owner not in checked_out:
            continue
        repo = source / owner
        relative = path.relative_to(owner).as_posix()
        status, entry = await _run_git(
            "-C", str(repo), "--literal-pathspecs", "ls-tree", "HEAD", "--", relative, env=env
        )
        if status != 0:
            raise GoldForgeError(gettext("Cannot inspect submodule {name}").format(name=name))
        if not entry.startswith(b"160000 "):
            continue
        if on_fetch is not None:
            on_fetch(name)
        await checkout_submodule(repo, relative, submodules[name], env)
        checked_out.add(path)


class _TagOrder(NamedTuple):
    is_version: bool
    components: tuple[tuple[int, str], ...]
    is_release: bool
    prerelease: tuple[tuple[bool, int, str], ...] = ()


def _number_key(part: str) -> tuple[int, str]:
    """Compare arbitrary-length decimal components without converting them to int."""
    digits = part.lstrip("0")
    return len(digits), digits


def _version_key(tag: str) -> _TagOrder:
    """Rank versions above other names and releases above prereleases of the same version."""
    match = _VERSION_PATTERN.fullmatch(tag)
    if match is None:
        natural = tuple(
            _number_key(part) if part.isascii() and part.isdecimal() else (-1, part)
            for part in re.findall(r"[0-9]+|[^0-9]+", tag.casefold())
        )
        return _TagOrder(False, natural, False)

    core = [_number_key(part) for part in re.split("[.pP]", match["core"])]
    while len(core) > 1 and core[-1] == (0, ""):
        core.pop()
    pre = match["pre"]
    prerelease = (
        tuple(
            (False, *_number_key(part)) if part.isdecimal() else (True, 0, part)
            for part in pre.split(".")
        )
        if pre
        else ()
    )
    return _TagOrder(True, tuple(core), not pre, prerelease)


async def _read_tag_refs(source_url: str) -> bytes:
    """Share one deadline across policy lookup and remote discovery."""
    try:
        async with asyncio.timeout(_TAGS_TIMEOUT):
            env = await command_environment()
            status, output = await _run_git(
                "ls-remote", "--tags", "--refs", "--", source_url, env=env
            )
    except TimeoutError as exc:
        raise GoldForgeError(
            gettext("Git tag lookup timed out after {seconds:g} seconds.").format(
                seconds=_TAGS_TIMEOUT
            )
        ) from exc
    if status != 0:
        raise GoldForgeError(gettext("Could not retrieve tags from the repository."))
    return output


async def list_tags(source_url: str, min_tag: str | None = None) -> list[str]:
    """List UTF-8 Git tags in descending version order, including the minimum.

    Git runs without terminal prompts and respects transport restrictions.
    Numeric versions accept any number of components, leading zeros and a v or V prefix.
    A final patch level such as p99 counts as another numeric component.
    Trailing zero components and build metadata do not affect precedence.
    Prerelease identifiers are case-sensitive and sort below the release.
    Other names follow versions in case-insensitive natural order. Invalid
    UTF-8 names are skipped because they cannot be returned losslessly.

    Args:
        source_url: HTTP(S), SSH or Git URL, or local repository path.
        min_tag: Inclusive lower bound in the same ordering. An empty string
            disables filtering. The bound need not exist in the repository.

    Returns:
        Matching names, highest version first. Ties preserve Git output order.

    Raises:
        GoldForgeError: Git failed or policy lookup and tag discovery together
            exceeded five seconds. Process cleanup can take additional time.
    """
    stdout = await _read_tag_refs(source_url)
    minimum = _version_key(min_tag) if min_tag else None
    tags: list[tuple[_TagOrder, str]] = []
    for line in stdout.split(b"\n"):
        raw_tag = line.partition(b"\trefs/tags/")[2]
        if not raw_tag:
            continue
        try:
            tag = raw_tag.decode()
        except UnicodeDecodeError:
            continue
        order = _version_key(tag)
        if minimum is None or order >= minimum:
            tags.append((order, tag))
    tags.sort(key=lambda entry: entry[0], reverse=True)
    return [tag for _, tag in tags]
