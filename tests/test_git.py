"""Git tag discovery, version precedence and interrupted lookups."""

import asyncio
import os
import shutil
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, create_autospec

import pytest

from gold_forge import _process, git
from gold_forge.exceptions import GoldForgeError


@pytest.mark.parametrize(
    "path",
    [
        "D:/dev/user@work/project",
        r"C:\src\demo@home",
        "D:repo#2",
        "/opt/repo#2",
        "./a@b?c",
        "user@work",
    ],
)
def test_display_repository_preserves_local_paths(path: str) -> None:
    assert git.display_repository(path) == path


@pytest.mark.parametrize(
    ("remote", "display"),
    [
        ("git@example.org:group/repo@v2.git", "example.org:group/repo@v2.git"),
        ("example.org:repo?token=x", "example.org:repo"),
        ("git@[::1]:repo?next=https://example.org", "[::1]:repo"),
        ("ssh://git@example.org:2222/a@b?token=x", "ssh://example.org:2222/a@b"),
        ("https://user:pw@example.org/repo#data", "https://example.org/repo"),
        (" https://user:pw@example.org/repo", "https://example.org/repo"),
    ],
)
def test_display_repository_hides_only_remote_credentials(remote: str, display: str) -> None:
    assert git.display_repository(remote) == display


@pytest.fixture
def isolated_git(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    if shutil.which("git") is None:
        pytest.skip("git executable is required")
    monkeypatch.chdir(tmp_path)
    for name in tuple(os.environ):
        if name.startswith("GIT_") or name.lower() in {"http_proxy", "https_proxy", "all_proxy"}:
            monkeypatch.delenv(name)
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path.parent))


@pytest.fixture
def remote(monkeypatch: pytest.MonkeyPatch) -> AsyncMock:
    monkeypatch.setenv("GIT_ALLOW_PROTOCOL", "file:https:ssh")
    monkeypatch.delenv("GIT_SSH_COMMAND", raising=False)
    monkeypatch.delenv("GIT_SSH", raising=False)
    monkeypatch.setattr(_process, "os", SimpleNamespace(name=os.name, killpg=Mock()))
    process = Mock(spec=asyncio.subprocess.Process, pid=1234, returncode=0)
    process.communicate.return_value = (b"", None)
    start = create_autospec(asyncio.create_subprocess_exec, return_value=process)
    monkeypatch.setattr(_process, "create_subprocess_exec", start)
    if os.name == "nt":
        monkeypatch.setattr(_process, "_windows_job", lambda _: None)
    mock: AsyncMock = start.mock
    return mock


@pytest.mark.parametrize("failure_type", [PermissionError, ValueError])
async def test_submodule_inspection_wraps_git_launch_failure(
    remote: AsyncMock, tmp_path: Path, failure_type: type[Exception]
) -> None:
    failure = failure_type("private details")
    remote.side_effect = failure

    with pytest.raises(GoldForgeError, match="Git") as error:
        await git.checkout_submodules(tmp_path, {"sdk": "https://example.org/sdk"}, {})

    assert error.value.__cause__ is failure
    assert "private" not in str(error.value)


async def test_submodule_fetch_notifies_an_empty_collection(
    remote: AsyncMock, tmp_path: Path
) -> None:
    class Fetches(list[str]):
        def __call__(self, path: str) -> None:
            self.append(path)

    fetches = Fetches()
    remote.return_value.communicate.side_effect = [
        (b"160000 commit", None),
        (b"", None),
    ]
    with pytest.raises(GoldForgeError):
        await git.checkout_submodules(tmp_path, {"sdk": "https://example.org/sdk"}, {}, fetches)
    assert fetches == ["sdk"]


async def test_submodule_observer_error_propagates_unchanged(
    remote: AsyncMock, tmp_path: Path
) -> None:
    remote.return_value.communicate.return_value = (b"160000 commit", None)
    failure = PermissionError("observer failed")

    def fail(_path: str) -> None:
        raise failure

    with pytest.raises(PermissionError) as error:
        await git.checkout_submodules(tmp_path, {"sdk": "https://example.org/sdk"}, {}, fail)

    assert error.value is failure


def _advertise(remote: AsyncMock, *names: str) -> None:
    output = "".join(f"{index:040x}\trefs/tags/{name}\n" for index, name in enumerate(names, 1))
    remote.return_value.communicate.return_value = (output.encode(), None)


@pytest.mark.parametrize(
    ("names", "expected"),
    [
        pytest.param(
            ["1.9.0", "nightly", "v1.8.0", "v1.10.0"],
            ["v1.10.0", "1.9.0", "v1.8.0", "nightly"],
            id="versions-before-other-names",
        ),
        pytest.param(
            ["v2-rc.2", "v2-rc.10", "v2+build.5", "v2"],
            ["v2+build.5", "v2", "v2-rc.10", "v2-rc.2"],
            id="release-before-prerelease",
        ),
        pytest.param(
            ["V1.010.0", "v1.9.0", "v1.09.0", "V2.0.0-RC.2"],
            ["V2.0.0-RC.2", "V1.010.0", "v1.9.0", "v1.09.0"],
            id="stable-ties-with-leading-zeros",
        ),
        pytest.param(
            ["Nightly-2", "nightly-02", "nightly-10"],
            ["nightly-10", "Nightly-2", "nightly-02"],
            id="case-insensitive-natural-order",
        ),
    ],
)
async def test_list_tags_orders_without_rewriting_names(
    remote: AsyncMock, names: list[str], expected: list[str]
) -> None:
    _advertise(remote, *names)

    assert await git.list_tags("repo") == expected


@pytest.mark.parametrize(
    ("names", "minimum", "expected"),
    [
        pytest.param(
            ["1.9.0", "nightly", "v1.8.0", "v1.10.0"],
            "v1.9.0",
            ["v1.10.0", "1.9.0"],
            id="inclusive-with-optional-prefix",
        ),
        pytest.param(["v1.9", "v1.10"], "1.10.0", ["v1.10"], id="equal-to-highest"),
        pytest.param(["v1.9", "v1.10"], "2.0", [], id="above-highest"),
        pytest.param(
            ["1.21p38_beta1", "v1.21p38", "v1.21p99", "v1.21p119"],
            "v1.21p99",
            ["v1.21p119", "v1.21p99"],
            id="numeric-patch-level",
        ),
        pytest.param(
            ["v2.0.0-rc.10", "v2.0.0+build.5", "v2.0.0"],
            "2.0.0",
            ["v2.0.0+build.5", "v2.0.0"],
            id="ignore-build-metadata",
        ),
        pytest.param(
            ["1.0.0-RC", "1.0.0-rc", "1.0.0"],
            "1.0.0-rc",
            ["1.0.0", "1.0.0-rc"],
            id="case-sensitive-prerelease",
        ),
        pytest.param(
            ["1.2.3.9", "v1.2.3.10.0", "1.2.3.11"],
            "1.2.3.10",
            ["1.2.3.11", "v1.2.3.10.0"],
            id="four-part-version-with-trailing-zero",
        ),
    ],
)
async def test_list_tags_includes_the_minimum(
    remote: AsyncMock, names: list[str], minimum: str, expected: list[str]
) -> None:
    _advertise(remote, *names)

    assert await git.list_tags("repo", minimum) == expected


@pytest.mark.parametrize("prefix", ["v", "v1-rc."])
async def test_large_numeric_components_preserve_order(remote: AsyncMock, prefix: str) -> None:
    large = prefix + "9" * 5000
    _advertise(remote, prefix + "10", large)

    assert await git.list_tags("repo", prefix + "11") == [large]


async def test_only_valid_utf8_tag_records_are_returned(remote: AsyncMock) -> None:
    remote.return_value.communicate.return_value = (
        b"not-a-ref\n\nbb\trefs/heads/main\ncc\trefs/tags/bad\xff\n"
        b"dd\trefs/tags/a\xe2\x80\xa8b\nee\trefs/tags/v1.0.0\n",
        None,
    )

    assert await git.list_tags("repo") == ["v1.0.0", "a\u2028b"]


@pytest.mark.parametrize(("allowed", "expected"), [("https:ext", "https"), ("ext", "")])
async def test_list_tags_never_expands_allowed_transports(
    remote: AsyncMock, monkeypatch: pytest.MonkeyPatch, allowed: str, expected: str
) -> None:
    monkeypatch.setenv("GIT_ALLOW_PROTOCOL", allowed)

    await git.list_tags("https://example.org/demo.git")

    assert remote.call_args.kwargs["env"]["GIT_ALLOW_PROTOCOL"] == expected


async def test_repository_is_an_operand_even_if_it_looks_like_an_option(remote: AsyncMock) -> None:
    source_url = "--upload-pack=other"

    await git.list_tags(source_url)

    args = remote.call_args.args
    assert "--refs" in args
    assert "--tags" in args
    assert args[-2:] == ("--", source_url)


async def test_list_tags_disables_interactive_prompts(
    remote: AsyncMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("GIT_ASKPASS", "interactive-helper")

    await git.list_tags("ssh://example.org/demo.git")

    options = remote.call_args.kwargs
    assert options["stdin"] is asyncio.subprocess.DEVNULL
    assert options["stderr"] is asyncio.subprocess.DEVNULL
    env = options["env"]
    assert env["GIT_TERMINAL_PROMPT"] == "0"
    assert env["GIT_ASKPASS"] == ""
    assert env["GCM_INTERACTIVE"] == "never"
    ssh = env["GIT_SSH_COMMAND"].split()
    assert "BatchMode=yes" in ssh
    assert "ConnectTimeout=5" in ssh


async def test_repository_overrides_removed_before_configuration_and_lookup(
    remote: AsyncMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("GIT_ALLOW_PROTOCOL")
    variables = {
        "GIT_DIR",
        "GIT_COMMON_DIR",
        "GIT_WORK_TREE",
        "GIT_INDEX_FILE",
        "GIT_OBJECT_DIRECTORY",
        "GIT_ALTERNATE_OBJECT_DIRECTORIES",
        "GIT_GRAFT_FILE",
        "GIT_SHALLOW_FILE",
        "GIT_GLOB_PATHSPECS",
        "GIT_NOGLOB_PATHSPECS",
        "GIT_ICASE_PATHSPECS",
    }
    for name in variables:
        monkeypatch.setenv(name, "parent-repo")

    assert await git.list_tags("repo") == []
    assert [call.args[1] for call in remote.await_args_list] == ["config", "ls-remote"]
    for call in remote.await_args_list:
        assert not variables.intersection(call.kwargs["env"].keys())
    assert all(os.environ[name] == "parent-repo" for name in variables)


async def test_config_failure_stops_lookup_without_leaking_output(
    remote: AsyncMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("GIT_ALLOW_PROTOCOL")
    remote.return_value.returncode = 3
    remote.return_value.communicate.return_value = (b"private-value", b"private-error")
    with pytest.raises(GoldForgeError, match="Git configuration") as error:
        await git.list_tags("repo")
    assert "private" not in str(error.value)
    remote.assert_awaited_once()


async def test_config_without_protocol_keys_is_valid(
    remote: AsyncMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("GIT_ALLOW_PROTOCOL")
    remote.return_value.returncode = 1
    env = await git.command_environment()
    assert "https" in env["GIT_ALLOW_PROTOCOL"].split(":")


async def test_invalid_config_output_is_a_safe_domain_error(
    remote: AsyncMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("GIT_ALLOW_PROTOCOL")
    remote.return_value.communicate.return_value = (b"private-\xff", None)
    with pytest.raises(GoldForgeError, match="Git configuration") as error:
        await git.command_environment()
    assert "private" not in str(error.value)


@pytest.mark.parametrize("variable", ["GIT_SSH_COMMAND", "GIT_SSH"])
async def test_list_tags_keeps_configured_ssh_command(
    remote: AsyncMock, monkeypatch: pytest.MonkeyPatch, variable: str
) -> None:
    monkeypatch.setenv(variable, "custom-ssh")

    await git.list_tags("ssh://example.org/demo.git")

    env = remote.call_args.kwargs["env"]
    assert env[variable] == "custom-ssh"
    if variable == "GIT_SSH":
        assert "GIT_SSH_COMMAND" not in env


async def test_list_tags_distinguishes_git_failure_from_no_tags(remote: AsyncMock) -> None:
    remote.return_value.returncode = 1
    remote.return_value.communicate.return_value = (b"private-output", b"private-error")

    with pytest.raises(GoldForgeError, match="retrieve tags") as error:
        await git.list_tags("https://user:private-password@example.org/demo.git")
    assert "private" not in str(error.value)


async def test_list_tags_reports_missing_git(remote: AsyncMock) -> None:
    remote.side_effect = FileNotFoundError

    with pytest.raises(GoldForgeError, match=r"Git.*PATH") as error:
        await git.list_tags("https://example.org/demo.git")

    assert isinstance(error.value.__cause__, FileNotFoundError)


@pytest.mark.parametrize("spawn_fails", [False, True])
async def test_cancel_while_starting_git(remote: AsyncMock, spawn_fails: bool) -> None:
    started = asyncio.Event()
    release = asyncio.Event()
    process: Mock = remote.return_value
    process.returncode = None

    async def start(*args: str, **kwargs: object) -> asyncio.subprocess.Process:
        if args[0] == "taskkill":
            return Mock(spec=asyncio.subprocess.Process)
        started.set()
        await release.wait()
        if spawn_fails:
            raise FileNotFoundError("git")
        return process

    remote.side_effect = start
    async with asyncio.timeout(5), asyncio.TaskGroup() as group:
        lookup = group.create_task(git.list_tags("repo"))
        await started.wait()
        lookup.cancel()
        await asyncio.sleep(0)
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await lookup
    if spawn_fails:
        process.kill.assert_not_called()
    else:
        process.kill.assert_called_once_with()
        process.communicate.assert_awaited_once()


async def test_cancelling_lookup_stops_git_and_propagates_cancellation(remote: AsyncMock) -> None:
    process = remote.return_value
    process.returncode = None
    started = asyncio.Event()
    stopped = asyncio.Event()

    async def communicate() -> tuple[bytes, None]:
        started.set()
        await stopped.wait()
        process.returncode = 1
        return b"", None

    process.communicate.side_effect = communicate
    process.kill.side_effect = stopped.set
    if os.name == "nt":
        remote.side_effect = [process, Mock(spec=asyncio.subprocess.Process)]

    async with asyncio.timeout(5), asyncio.TaskGroup() as group:
        lookup = group.create_task(git.list_tags("repo"))
        await started.wait()
        lookup.cancel()
        with pytest.raises(asyncio.CancelledError):
            await lookup

    assert process.returncode is not None


@pytest.mark.skipif(os.name != "nt", reason="Windows process tree cleanup")
async def test_hung_taskkill_does_not_block_cancellation(remote: AsyncMock) -> None:
    process = remote.return_value
    process.returncode = None
    process.communicate.side_effect = [asyncio.CancelledError, (b"", None)]
    killer = Mock(spec=asyncio.subprocess.Process)
    stopped = asyncio.Event()

    async def wait_for_exit() -> int:
        await stopped.wait()
        killer.returncode = 1
        return 1

    killer.returncode = None
    killer.wait.side_effect = wait_for_exit
    killer.kill.side_effect = stopped.set
    remote.side_effect = [process, killer]

    async with asyncio.timeout(3):
        with pytest.raises(asyncio.CancelledError):
            await git.list_tags("repo")

    assert killer.returncode is not None
    process.kill.assert_called_once_with()


@pytest.mark.skipif(os.name != "nt", reason="Windows process tree cleanup")
async def test_taskkill_failure_still_reaps_git(remote: AsyncMock) -> None:
    process = remote.return_value
    process.returncode = None

    async def communicate() -> tuple[bytes, None]:
        if not process.kill.called:
            raise TimeoutError
        process.returncode = 1
        return b"", None

    process.communicate.side_effect = communicate
    killer = Mock(spec=asyncio.subprocess.Process)
    killer.wait.side_effect = OSError
    remote.side_effect = [process, killer]

    with pytest.raises(GoldForgeError) as error:
        await git.list_tags("repo")

    assert isinstance(error.value.__cause__, TimeoutError)
    assert process.returncode is not None


@pytest.fixture
async def repository(isolated_git: None, tmp_path: Path) -> str:
    init = await asyncio.create_subprocess_exec("git", "init", "--quiet", "--bare", tmp_path)
    try:
        async with asyncio.timeout(5):
            exit_code = await init.wait()
        assert exit_code == 0
    finally:
        if init.returncode is None:
            init.kill()
            await init.wait()
    return str(tmp_path)


def _set_file_policy(monkeypatch: pytest.MonkeyPatch, policy: str, from_user: str) -> None:
    monkeypatch.setenv("GIT_CONFIG_COUNT", "1")
    monkeypatch.setenv("GIT_CONFIG_KEY_0", "protocol.file.allow")
    monkeypatch.setenv("GIT_CONFIG_VALUE_0", policy)
    monkeypatch.setenv("GIT_PROTOCOL_FROM_USER", from_user)


@pytest.mark.parametrize(("policy", "from_user"), [("always", "0"), ("user", "1")])
async def test_permitted_empty_repository_returns_no_tags(
    repository: str, monkeypatch: pytest.MonkeyPatch, policy: str, from_user: str
) -> None:
    _set_file_policy(monkeypatch, policy, from_user)

    assert await git.list_tags(repository) == []


async def test_config_file_override_cannot_hide_global_transport_policy(
    repository: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    policy = Path(repository) / "global.config"
    policy.write_text('[protocol "file"]\nallow = never\n')
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(policy))
    monkeypatch.setenv("GIT_CONFIG", os.devnull)

    with pytest.raises(GoldForgeError, match="retrieve tags"):
        await git.list_tags(repository)


@pytest.mark.parametrize(("policy", "from_user"), [("never", "1"), ("user", "0")])
async def test_denied_transport_rejects_an_accessible_repository(
    repository: str, monkeypatch: pytest.MonkeyPatch, policy: str, from_user: str
) -> None:
    assert await git.list_tags(repository) == []
    _set_file_policy(monkeypatch, policy, from_user)

    with pytest.raises(GoldForgeError) as error:
        await git.list_tags(repository)

    assert not isinstance(error.value.__cause__, (TimeoutError, FileNotFoundError))


@pytest.mark.usefixtures("isolated_git")
async def test_timeout_closes_the_connection_of_a_hung_git_helper(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    deadline = asyncio.timeout(None)
    timeout = Mock(return_value=deadline)
    monkeypatch.setattr(git, "asyncio", SimpleNamespace(timeout=timeout))
    closed = asyncio.Event()

    async def serve(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        # Expire the real deadline as soon as Git connects
        deadline.reschedule(0)
        try:
            await reader.read()
        except ConnectionResetError:
            pass
        finally:
            writer.close()
        closed.set()

    server = await asyncio.start_server(serve, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    async with server, asyncio.timeout(12):
        try:
            with pytest.raises(GoldForgeError) as error:
                await git.list_tags(f"http://127.0.0.1:{port}/repo.git")

            timeout.assert_called_once_with(5)
            assert isinstance(error.value.__cause__, TimeoutError)
            assert "Git tag lookup timed out after 5 seconds" in str(error.value)
            await closed.wait()
        finally:
            server.abort_clients()
