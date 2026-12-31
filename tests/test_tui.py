"""Interactive build wizard and command-line entry point."""

import asyncio
from collections.abc import AsyncGenerator, Callable, Iterable
from contextlib import asynccontextmanager
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING, NamedTuple
from unittest.mock import AsyncMock, Mock, create_autospec

import pytest
from textual.geometry import Region
from textual.widgets import (
    Button,
    Input,
    LoadingIndicator,
    OptionList,
    RadioButton,
    RadioSet,
    RichLog,
    Select,
    SelectionList,
    Static,
)

from gold_forge import build, cli, git
from gold_forge.blueprint import Blueprint, PatchSpec, is_patch_applicable, load_blueprint
from gold_forge.build import BuildProgress, BuildResult, PreparedSources
from gold_forge.exceptions import (
    BlueprintValidationError,
    BuildError,
    GoldForgeError,
    TuiEnvironmentError,
)
from gold_forge.i18n import gettext
from gold_forge.preferences import Preferences
from gold_forge.tui import GoldForgeApp, run_tui
from gold_forge.tui.build_progress import BuildProgressScreen
from gold_forge.tui.patch_select import PatchSelectScreen
from gold_forge.tui.project_select import ProjectSelectScreen
from gold_forge.tui.version_select import VersionSelectScreen

if TYPE_CHECKING:
    from textual.pilot import Pilot
    from textual.widget import Widget

pytestmark = pytest.mark.tui


@pytest.fixture
def builder(monkeypatch: pytest.MonkeyPatch) -> AsyncMock:
    @asynccontextmanager
    async def prepare(
        blueprint: Blueprint, on_progress: Callable[[BuildProgress], None]
    ) -> AsyncGenerator[PreparedSources]:
        patches = tuple(
            p for p in blueprint.patches if is_patch_applicable(p, blueprint.project.source_ref)
        )
        yield PreparedSources(patches, blueprint, Path("checkout"))

    monkeypatch.setattr("gold_forge.tui.patch_select.prepare_patches", prepare)
    run = create_autospec(build.build, return_value=BuildResult(Path("dist"), Path("build.log")))
    monkeypatch.setattr("gold_forge.tui.build_progress.build", run)
    mock: AsyncMock = run.mock
    return mock


@pytest.fixture
def tags(monkeypatch: pytest.MonkeyPatch) -> AsyncMock:
    lookup = create_autospec(git.list_tags, return_value=["v1.10", "v1.9"])
    monkeypatch.setattr(git, "list_tags", lookup)
    mock: AsyncMock = lookup.mock
    return mock


@pytest.fixture
def projects() -> tuple[Blueprint, Blueprint]:
    def project(name: str, title: str, ref: str, minimum: str | None = None) -> Blueprint:
        return Blueprint.from_mapping(
            {
                "project": {
                    "name": name,
                    "title": title,
                    "source_url": f"https://example.org/{name}.git",
                    "source_ref": ref,
                    "min_tag": minimum,
                },
                "build": {"build_system": "cmake", "artifacts": {"out": "result"}},
            }
        )

    return project("demo", "[Alpha]", "main"), project("addon", "[Beta]", "stable", "1.9")


@pytest.fixture
def app(projects: tuple[Blueprint, Blueprint], tags: AsyncMock) -> GoldForgeApp:
    return GoldForgeApp(reversed(projects))


def _built_blueprint(builder: AsyncMock) -> Blueprint:
    builder.assert_awaited_once()
    (blueprint,) = builder.await_args_list[0].args
    assert isinstance(blueprint, Blueprint)
    return blueprint


async def _open_version_picker(pilot: Pilot[None]) -> None:
    await pilot.click("#next-btn")
    async with asyncio.timeout(5):
        while (
            not isinstance(pilot.app.screen, VersionSelectScreen)
            or not pilot.app.screen.is_mounted
            or not pilot.app.screen.can_view_entire(pilot.app.screen.query_one("#next-btn"))
        ):
            await pilot.pause()


async def _wait_for_screen_work(
    pilot: Pilot[None], screen_type: type[PatchSelectScreen | BuildProgressScreen]
) -> None:
    """Wait for mount before taking a snapshot of the workers started by the screen."""
    async with asyncio.timeout(5):
        while not isinstance(pilot.app.screen, screen_type) or not pilot.app.screen.is_mounted:
            await pilot.pause()
        await pilot.app.workers.wait_for_complete()
        await pilot.pause()


async def _confirm_patches(pilot: Pilot[None]) -> None:
    """Confirm the prepared patches and wait for the build result."""
    await _wait_for_screen_work(pilot, PatchSelectScreen)
    await pilot.click("#next-btn")
    await _wait_for_screen_work(pilot, BuildProgressScreen)


async def _wait_for_tag_update(pilot: Pilot[None]) -> None:
    """Wait for both the Git worker and the resulting Textual layout pass."""
    async with asyncio.timeout(5):
        await pilot.app.workers.wait_for_complete()
        await pilot.pause()


@pytest.mark.usefixtures("builder")
async def test_header_keeps_step_and_literal_project_visible(
    projects: tuple[Blueprint, Blueprint],
) -> None:
    name = "[red]A&B[/red] <x> $1"
    blueprint = projects[0]
    app = GoldForgeApp([replace(blueprint, project=replace(blueprint.project, title=name))])
    async with app.run_test(size=(100, 26)) as pilot:
        for step in (2, 3, 4):
            await pilot.click("#next-btn")
            if step == 3:
                await _wait_for_screen_work(pilot, PatchSelectScreen)
            else:
                await pilot.pause()
            title = app.screen.query_one("#header HeaderTitle", Static)
            line = title.render_line(0).text.strip()
            assert line.split()[:2] == ["Step", str(step)]
            assert line.endswith(name)

            await pilot.resize_terminal(32, 26)
            await pilot.pause()
            line = title.render_line(0).text.strip()
            assert line.startswith(str(step)) and "[red]A" in line
            assert line.endswith("…")
            await pilot.resize_terminal(100, 26)
            await pilot.pause()
            assert title.render_line(0).text.strip().endswith(name)
        assert not app.screen.query("#build-project")


async def test_project_layout_keeps_navigation_visible(app: GoldForgeApp) -> None:
    async with app.run_test(size=(32, 26)):
        for selector in ("#quit-btn", "#next-btn"):
            assert app.screen.can_view_entire(app.screen.query_one(selector, Button))


def _visible_picker_rows(frame: Widget) -> list[str]:
    """Render the same horizontal crop as the viewport for the two test choices."""
    viewport = frame.scrollable_content_region
    rows: list[Widget] = list(frame.query(RadioButton)) or [frame.query_one(SelectionList)]
    visible = []
    for row in rows:
        crop = Region(viewport.x - row.region.x, 0, viewport.width, min(2, row.size.height))
        toggles = row.render_lines(Region(0, 0, 3, crop.height))
        for toggle, strip in zip(toggles, row.render_lines(crop), strict=True):
            assert strip.crop(0, 3).text == toggle.text
            visible.append(strip.text)
    return visible


@pytest.mark.usefixtures("builder")
async def test_picker_scrolls_to_highlight_and_preserves_details(
    projects: tuple[Blueprint, Blueprint],
) -> None:
    first, second = projects
    title = "Z" + "Ж界😀e\u0301" * 20 + "END"
    patches = (
        PatchSpec("a.patch", "A", "", True, ("*",)),
        PatchSpec("b.patch", title, "", False, ("*",)),
    )
    app = GoldForgeApp(
        [
            replace(first, patches=patches),
            replace(second, project=replace(second.project, title=title)),
        ]
    )
    async with app.run_test(size=(80, 22)) as pilot:
        for step in (1, 3):
            if step == 3:
                await _open_version_picker(pilot)
                await pilot.click("#next-btn")
                await _wait_for_screen_work(pilot, PatchSelectScreen)
            screen = app.screen
            frame = screen.query_one("#picker-frame")
            details = screen.query_one("#details-panel")
            for width, height in ((80, 22), (32, 20)):
                await pilot.resize_terminal(width, height)
                await pilot.pause()
                assert frame.show_horizontal_scrollbar and frame.max_scroll_x > 0
                assert screen.can_view_entire(frame) and screen.can_view_entire(details)
                assert not frame.region.overlaps(details.region)
                assert frame.scrollable_content_region.height >= len(patches)
                assert details.scrollable_content_region.area > 0
                assert screen.can_view_entire(screen.query_one("#action-bar"))
                await pilot.press("down")
                async with asyncio.timeout(5):
                    while "END" not in _visible_picker_rows(frame)[1]:
                        await pilot.pause()
                assert frame.scroll_x > 0
                if width == 80:
                    end = frame.scroll_x
                    await pilot.press("ctrl+pageup")
                    async with asyncio.timeout(5):
                        while frame.scroll_x >= end:
                            await pilot.pause()
                        await pilot.wait_for_scheduled_animations()
                    assert frame.scroll_x < end
                    assert "END" not in _visible_picker_rows(frame)[1]
                    await pilot.press("tab", "shift+tab")
                    async with asyncio.timeout(5):
                        while frame.scroll_x != end or "END" not in _visible_picker_rows(frame)[1]:
                            await pilot.pause()
                await pilot.press("up")
                async with asyncio.timeout(5):
                    while frame.scroll_x != 0 or "END" in _visible_picker_rows(frame)[1]:
                        await pilot.pause()


@pytest.mark.usefixtures("builder")
async def test_picker_fits_terminal_cells_after_patch_load(
    projects: tuple[Blueprint, Blueprint],
) -> None:
    blueprint = projects[0]
    widths = []
    for title in ("A", "界" * 12, "e\u0301" * 24):
        app = GoldForgeApp(
            [
                replace(
                    blueprint,
                    project=replace(blueprint.project, title=title),
                    patches=(PatchSpec("a.patch", title, "", True, ("*",)),),
                )
            ]
        )
        async with app.run_test(size=(100, 30)) as pilot:
            frame = app.screen.query_one("#picker-frame")
            project_width = frame.region.width
            await _open_version_picker(pilot)
            await pilot.click("#next-btn")
            await _wait_for_screen_work(pilot, PatchSelectScreen)
            frame = app.screen.query_one("#picker-frame")
            assert not frame.max_scroll_x
            assert title in app.screen.query_one(SelectionList).render_line(0).text
            widths.append((project_width, frame.region.width))
    short, wide, combining = widths
    assert wide == combining
    assert short[0] < wide[0] and short[1] < wide[1]


async def test_keyboard_wraps_to_last_project_and_confirms_preview(
    app: GoldForgeApp, projects: tuple[Blueprint, Blueprint], builder: AsyncMock
) -> None:
    expected = projects[1]
    async with app.run_test(size=(32, 26)) as pilot:
        await pilot.press("up")
        repo = str(app.screen.query_one("#details-repo", Static).content)
        assert expected.project.name in repo
        await pilot.press("tab", "enter")
        await pilot.pause()
        assert isinstance(app.screen, VersionSelectScreen)
        await pilot.click("#next-btn")
        await _confirm_patches(pilot)

    assert _built_blueprint(builder) == expected


@pytest.fixture
def terminal(monkeypatch: pytest.MonkeyPatch) -> Mock:
    streams = Mock(stdin=Mock(isatty=lambda: True), stdout=Mock(isatty=lambda: True))
    monkeypatch.setattr("gold_forge.tui.app.sys", streams)
    return streams


@pytest.fixture
def wizard_run(monkeypatch: pytest.MonkeyPatch) -> Mock:
    run = create_autospec(GoldForgeApp.run)
    monkeypatch.setattr(GoldForgeApp, "run", run)
    mock: Mock = run.mock
    return mock


@pytest.mark.parametrize("stream", ["stdin", "stdout"])
def test_run_tui_rejects_missing_stream(terminal: Mock, wizard_run: Mock, stream: str) -> None:
    setattr(terminal, stream, None)

    with pytest.raises(TuiEnvironmentError):
        run_tui([])

    wizard_run.assert_not_called()


@pytest.mark.parametrize(
    ("stream", "error"),
    [
        pytest.param("stdin", None, id="piped-input"),
        pytest.param("stdout", None, id="redirected-output"),
        pytest.param("stdin", OSError, id="failed-isatty"),
        pytest.param("stdout", ValueError, id="closed-stream"),
    ],
)
def test_run_tui_rejects_unavailable_terminal(
    terminal: Mock, wizard_run: Mock, stream: str, error: type[Exception] | None
) -> None:
    getattr(terminal, stream).isatty = Mock(return_value=False, side_effect=error)

    with pytest.raises(TuiEnvironmentError):
        run_tui([])

    wizard_run.assert_not_called()


def test_run_tui_runs_until_quit(
    terminal: Mock, wizard_run: Mock, projects: tuple[Blueprint, Blueprint]
) -> None:
    run_tui(projects)
    wizard_run.assert_called_once()


def test_cli_reports_wizard_failure(
    terminal: Mock,
    wizard_run: Mock,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    projects: tuple[Blueprint, Blueprint],
) -> None:
    monkeypatch.setattr(cli, "discover_blueprints", lambda _: {p.project.name: p for p in projects})
    monkeypatch.setattr(GoldForgeApp, "return_code", 1)

    assert cli.main([]) == 1
    wizard_run.assert_called_once()
    assert capsys.readouterr().err


def test_wizard_rejects_projects_sharing_output_directory(
    projects: tuple[Blueprint, Blueprint],
) -> None:
    first, second = projects
    duplicate = replace(second, project=replace(second.project, name="DEMO"))
    with pytest.raises(BlueprintValidationError, match="Duplicate"):
        GoldForgeApp(iter((first, duplicate)))


async def test_default_confirms_copy_of_first_project_in_title_order(
    app: GoldForgeApp, projects: tuple[Blueprint, Blueprint], tags: AsyncMock, builder: AsyncMock
) -> None:
    expected = projects[0]
    assert app.blueprints == projects
    async with app.run_test() as pilot:
        await _open_version_picker(pilot)
        assert isinstance(app.screen, VersionSelectScreen)
        default = app.screen.query_one("#radio-latest", RadioButton)
        assert default.value
        assert expected.project.source_ref in str(default.label)
        await pilot.click("#next-btn")
        await _confirm_patches(pilot)

    configured = _built_blueprint(builder)
    assert configured == expected
    assert configured is not expected
    tags.assert_not_awaited()


async def test_double_next_opens_one_version_picker(app: GoldForgeApp) -> None:
    async with app.run_test() as pilot:
        await pilot.click("#next-btn", times=2)
        await pilot.pause()
        assert isinstance(app.screen, VersionSelectScreen)

        await pilot.click("#back-btn")
        await pilot.pause()
        assert isinstance(app.screen, ProjectSelectScreen)


@pytest.mark.parametrize("back", ["button", "escape"])
async def test_back_preserves_the_highlighted_project(
    app: GoldForgeApp, projects: tuple[Blueprint, Blueprint], back: str, builder: AsyncMock
) -> None:
    async with app.run_test() as pilot:
        await pilot.press("down")
        title = app.screen.query_one("#header HeaderTitle", Static)
        assert " • " not in title.render_line(0).text
        await _open_version_picker(pilot)
        assert isinstance(app.screen, VersionSelectScreen)
        if back == "button":
            await pilot.click("#back-btn")
        else:
            await pilot.press("escape")

        assert isinstance(app.screen, ProjectSelectScreen)
        assert title.render_line(0).text.strip().endswith(projects[1].project.title)
        assert projects[1].project.name in str(
            app.screen.query_one("#details-repo", Static).content
        )
        if back == "escape":
            return
        await _open_version_picker(pilot)
        await pilot.click("#next-btn")
        await _confirm_patches(pilot)

    assert _built_blueprint(builder) == projects[1]


async def test_changing_project_after_back_clears_confirmed_title(app: GoldForgeApp) -> None:
    async with app.run_test() as pilot:
        await _open_version_picker(pilot)
        await pilot.press("escape")
        await pilot.press("down")
        # The radio selection changes before the screen handles RadioSet.Changed.
        async with asyncio.timeout(5):
            while app.screen.sub_title:
                await pilot.pause()
        title = app.screen.query_one("#header HeaderTitle", Static)
        assert " • " not in title.render_line(0).text
        await _open_version_picker(pilot)
        title = app.screen.query_one("#header HeaderTitle", Static)
        assert title.render_line(0).text.strip().endswith(f" • {app.blueprints[1].project.title}")


async def test_empty_project_list_only_offers_quit() -> None:
    app = GoldForgeApp(())

    async with app.run_test() as pilot:
        assert app.screen.query_one("#next-btn", Button).disabled
        assert app.screen.query_one("#quit-btn", Button).has_focus
        await pilot.press("enter")
        assert not app.is_running

    assert app.return_value is None


@pytest.mark.parametrize(
    ("screen", "action"),
    [
        (ProjectSelectScreen, "button"),
        (ProjectSelectScreen, "q"),
        (ProjectSelectScreen, "escape"),
        (VersionSelectScreen, "button"),
        (VersionSelectScreen, "q"),
        (PatchSelectScreen, "button"),
        (PatchSelectScreen, "q"),
    ],
)
async def test_quit_discards_selection(
    app: GoldForgeApp,
    screen: type[ProjectSelectScreen | VersionSelectScreen | PatchSelectScreen],
    action: str,
) -> None:
    async with app.run_test() as pilot:
        if screen is not ProjectSelectScreen:
            await _open_version_picker(pilot)
        if screen is PatchSelectScreen:
            await pilot.click("#next-btn")
            await pilot.pause()
        assert isinstance(app.screen, screen)

        if action == "button":
            await pilot.click("#quit-btn")
        else:
            await pilot.press(action)

        assert not app.is_running
    assert app.return_value is None


def _border_title(widget: Widget) -> str:
    return widget.render_lines(widget.region.reset_offset)[0].text


def _border_subtitle(widget: Widget) -> str:
    return widget.render_lines(widget.region.reset_offset)[-1].text


async def _wait_for_focus_scroll(pilot: Pilot[None], target: Widget) -> None:
    """Wait for focus scrolling to start before waiting for the click target to settle."""
    async with asyncio.timeout(5):
        while not pilot.app.screen.can_view_entire(target):
            await pilot.pause()
        await pilot.wait_for_scheduled_animations()


async def test_keyboard_reaches_only_the_active_field(app: GoldForgeApp, tags: AsyncMock) -> None:
    tags.return_value = ["release]" + "x" * 100]
    async with app.run_test(size=(48, 20)) as pilot:
        await _open_version_picker(pilot)
        modes = app.screen.query_one(RadioSet)
        assert "Default revision (main)" in _border_title(modes)
        choices = app.screen.query_one(Select)
        field = app.screen.query_one(Input)
        assert choices.disabled and field.is_disabled

        await pilot.press("down", "enter")
        await _wait_for_tag_update(pilot)
        await pilot.press("tab")
        await _wait_for_focus_scroll(pilot, choices)
        assert choices.has_focus and not choices.disabled
        assert app.screen.can_view_entire(choices)
        assert "Release tag:" in _border_title(choices)
        assert "release]" in _border_subtitle(modes)
        assert choices.value == tags.return_value[0]
        assert field.is_disabled

        await pilot.press("shift+tab", "down", "enter")
        assert choices.disabled
        assert field.has_focus and not field.is_disabled
        assert app.screen.can_view_entire(field)
        frame = app.screen.query_one("#commit-frame")
        assert app.screen.can_view_entire(frame)
        assert field.region in frame.region
        assert "Commit or branch:" in _border_title(frame)
        assert "Commit or branch" in _border_title(modes)
        assert "release]" not in _border_subtitle(modes)
        assert app.screen.query_one("#next-btn", Button).disabled

        await pilot.press("f")
        assert "f" in _border_subtitle(modes)
        assert not app.screen.query_one("#next-btn", Button).disabled


async def test_invalid_custom_ref_blocks_next_and_enter(app: GoldForgeApp) -> None:
    async with app.run_test() as pilot:
        await _open_version_picker(pilot)
        await pilot.click("#radio-commit")
        field = app.screen.query_one(Input)
        field.value = "[bold]topic[/bold]"
        await pilot.pause()
        modes = app.screen.query_one(RadioSet)
        assert field.value in _border_subtitle(modes)
        assert "Invalid branch or commit" in _border_title(app.screen.query_one("#commit-frame"))
        assert app.screen.query_one("#next-btn", Button).disabled
        field.value = " --help "
        await pilot.pause()
        assert app.screen.query_one("#next-btn", Button).disabled
        await pilot.press("enter")
        assert isinstance(app.screen, VersionSelectScreen)
        field.value = "release/1"
        await pilot.press("enter")
        await pilot.pause()
        assert isinstance(app.screen, PatchSelectScreen)


async def test_custom_ref_requires_text_and_leaves_the_manifest_unchanged(
    app: GoldForgeApp, projects: tuple[Blueprint, Blueprint], tags: AsyncMock, builder: AsyncMock
) -> None:
    async with app.run_test(size=(42, 20)) as pilot:
        await _open_version_picker(pilot)
        await pilot.click("#radio-commit")
        await pilot.pause()
        field = app.screen.query_one("#commit-input", Input)
        assert field.has_focus
        assert app.screen.can_view_partial(field)
        await pilot.press("space", "enter")
        assert app.screen.query_one("#next-btn", Button).disabled

        await pilot.press("q", "a", "/", "1", "space", "enter")
        await _confirm_patches(pilot)

    assert _built_blueprint(builder).project.source_ref == "qa/1"
    assert _built_blueprint(builder).project.source_kind == "custom"
    assert projects[0].project.source_ref == "main"
    tags.assert_not_awaited()


async def test_tags_load_once_on_demand_and_keep_the_selected_tag(
    app: GoldForgeApp, projects: tuple[Blueprint, Blueprint], tags: AsyncMock, builder: AsyncMock
) -> None:
    project = projects[1].project
    tags.return_value = ["--help", "v1.10\u00a0", "v1.10", "v1.9"]
    async with app.run_test() as pilot:
        await pilot.press("down")
        await _open_version_picker(pilot)
        await _wait_for_tag_update(pilot)
        tags.assert_not_awaited()

        await pilot.press("down", "enter")
        await _wait_for_tag_update(pilot)
        choices = app.screen.query_one(Select)
        assert choices.value == "v1.10"
        modes = app.screen.query_one(RadioSet)
        assert "Release tag" in _border_title(modes)
        assert "v1.10" in _border_subtitle(modes)
        assert "minimum 1.9" in _border_title(choices)
        assert not choices.disabled
        current = choices.query_one("SelectCurrent")
        assert app.screen.can_view_entire(current.query_one("#label"))
        assert await pilot.click(current)
        overlay = choices.query_one("SelectOverlay")
        assert overlay.display and app.screen.can_view_partial(overlay)
        assert not overlay.region.overlaps(current.region)
        await pilot.press("down", "enter")
        assert choices.value == "v1.9"
        assert "v1.9" in _border_subtitle(modes)
        await pilot.click("#radio-latest")
        assert "Default revision (stable)" in _border_title(modes)
        assert choices.disabled
        assert app.screen.query_one("#commit-input", Input).is_disabled
        assert not app.screen.query_one("#next-btn", Button).disabled
        await pilot.click("#radio-tag")
        assert not choices.disabled
        assert choices.value == "v1.9"
        await pilot.click("#next-btn")
        await pilot.pause()
        await pilot.click("#back-btn")
        await pilot.pause()
        assert app.screen.query_one(Select).value == "v1.9"
        await pilot.click("#next-btn")
        await _confirm_patches(pilot)

    tags.assert_awaited_once_with(project.source_url, project.min_tag)
    assert _built_blueprint(builder).project.source_ref == "v1.9"
    assert _built_blueprint(builder).project.source_kind == "tag"


@pytest.mark.parametrize("with_minimum", [False, True])
async def test_empty_tags_only_block_release_selection(
    app: GoldForgeApp, tags: AsyncMock, with_minimum: bool
) -> None:
    tags.return_value = []

    async with app.run_test() as pilot:
        if with_minimum:
            await pilot.press("down")
        await _open_version_picker(pilot)
        await pilot.click("#radio-tag")
        await _wait_for_tag_update(pilot)

        assert app.screen.query_one("#tags-select", Select).disabled
        assert app.screen.query_one("#next-btn", Button).disabled
        assert not app.screen.can_view_partial(app.screen.query_one("#retry-btn"))
        status = str(app.screen.query_one("#tag-status", Static).content)
        assert status.strip()
        assert ("1.9" in status) == with_minimum
        await pilot.click("#radio-latest")
        assert not app.screen.query_one("#next-btn", Button).disabled


async def test_copy_feedback_is_temporary(app: GoldForgeApp) -> None:
    async with app.run_test() as pilot:
        button = app.screen.query_one("#copy-repo-btn", Button)
        original = str(button.label)
        assert await pilot.click(button)
        feedback = str(button.label)
        assert feedback.strip() and feedback != original
        assert any(feedback in button.render_line(y).text for y in range(button.size.height))
        async with asyncio.timeout(5):
            while str(button.label) != original:
                await pilot.pause()


async def test_no_matching_patches_finishes_without_checkout(app: GoldForgeApp) -> None:
    async with app.run_test() as pilot:
        await _open_version_picker(pilot)
        await pilot.click("#next-btn")
        await _wait_for_screen_work(pilot, PatchSelectScreen)

        status = app.screen.query_one("#patch-status", Static)
        assert app.screen.can_view_partial(status)
        assert "main" in str(status.content)
        assert not app.screen.query_one("#next-btn", Button).disabled


async def test_project_preview_shows_and_copies_repository_without_credentials(
    projects: tuple[Blueprint, Blueprint],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    url = "https://user:private-password@example.org/demo.git?token=private-token#private"
    first, second = projects
    first = replace(first, project=replace(first.project, source_url=url))
    app = GoldForgeApp([first, replace(second, build=None)])
    async with app.run_test() as pilot:
        assert "private" not in str(app.screen.query_one("#details-meta", Static).content)
        repo = app.screen.query_one("#details-repo", Static)
        assert "https://example.org/demo.git" in str(repo.content)
        assert "user" not in str(repo.content)
        assert "private" not in str(repo.content)
        copy = app.screen.query_one("#copy-repo-btn", Button)
        initial_label = copy.label
        # Keep the confirmation visible until the project changes
        monkeypatch.setattr(app.screen, "set_timer", Mock())
        await pilot.click("#copy-repo-btn")
        assert copy.label != initial_label
        assert app.clipboard == "https://example.org/demo.git"
        assert app.blueprints[0].project.source_url == url

        await pilot.press("shift+tab", "shift+tab", "down")
        assert copy.label == initial_label
        await pilot.press("tab", "tab", "enter")
        assert app.screen.query_one("#next-btn", Button).disabled
        assert "https://example.org/addon.git" in str(repo.content)
        assert "demo.git" not in str(repo.content)
        assert app.clipboard == "https://example.org/addon.git"


async def test_narrow_action_bar_keeps_russian_labels_on_one_line(
    projects: tuple[Blueprint, Blueprint],
) -> None:
    Preferences(language="ru").save()
    app = GoldForgeApp(projects)
    async with app.run_test(size=(32, 18)) as pilot:
        await _open_version_picker(pilot)
        for selector in ("#quit-btn", "#back-btn", "#next-btn"):
            button = app.screen.query_one(selector, Button)
            assert app.screen.can_view_entire(button)
            lines = button.render_lines(button.region.reset_offset)
            assert any(str(button.label) in line.text for line in lines), button.label


async def test_failed_lookup_can_be_retried_on_narrow_screen(
    app: GoldForgeApp, tags: AsyncMock, builder: AsyncMock
) -> None:
    message = "Git tag lookup timed out after 5 seconds."
    tags.side_effect = [GoldForgeError(message), ["v2.0"]]

    async with app.run_test(size=(42, 20)) as pilot:
        await _open_version_picker(pilot)
        await pilot.click("#radio-tag")
        await _wait_for_tag_update(pilot)

        status = app.screen.query_one("#tag-status", Static)
        assert message in str(status.content)
        assert app.screen.query_one("#next-btn", Button).disabled
        retry = app.screen.query_one("#retry-btn", Button)
        assert await pilot.click(retry)
        await _wait_for_tag_update(pilot)
        tag_select = app.screen.query_one("#tags-select", Select)
        assert tag_select.value == "v2.0"
        assert not tag_select.disabled
        assert tag_select.query_one(OptionList).option_count == 1
        await pilot.click("#next-btn")
        await _confirm_patches(pilot)

    assert _built_blueprint(builder).project.source_ref == "v2.0"


async def test_late_tags_do_not_override_custom_ref(
    app: GoldForgeApp, tags: AsyncMock, builder: AsyncMock
) -> None:
    started = asyncio.Event()
    ready = asyncio.Event()

    async def lookup(source_url: str, min_tag: str | None) -> list[str]:
        started.set()
        await ready.wait()
        return ["v2.0"]

    tags.side_effect = lookup
    async with app.run_test() as pilot:
        await _open_version_picker(pilot)
        await pilot.click("#radio-tag")
        async with asyncio.timeout(6):
            await started.wait()
        await pilot.click("#radio-commit")
        await pilot.press("x")
        ready.set()
        await _wait_for_tag_update(pilot)

        choices = app.screen.query_one(Select)
        assert choices.value == "v2.0"
        assert choices.disabled
        assert app.screen.query_one(Input).has_focus
        await pilot.press("enter")
        await _confirm_patches(pilot)

    assert _built_blueprint(builder).project.source_ref == "x"


async def test_late_failure_only_offers_retry_in_tag_mode(
    app: GoldForgeApp, tags: AsyncMock
) -> None:
    ready = asyncio.Event()

    async def offline(source_url: str, min_tag: str | None) -> list[str]:
        await ready.wait()
        raise GoldForgeError("offline")

    tags.side_effect = offline
    async with asyncio.timeout(6), app.run_test() as pilot:
        await _open_version_picker(pilot)
        await pilot.click("#radio-tag")
        choices = app.screen.query_one("#tags-select", Select)
        loading = str(app.screen.query_one("#tag-status", Static).content)
        assert choices.disabled
        assert str(choices.query_one("#label", Static).content) == "Loading tags..."
        assert not loading
        await pilot.click("#radio-latest")
        ready.set()
        await _wait_for_tag_update(pilot)
        retry = app.screen.query_one("#retry-btn", Button)
        next_button = app.screen.query_one("#next-btn", Button)
        assert not app.screen.can_view_partial(retry) and not next_button.disabled

        await pilot.click("#radio-tag")
        assert app.screen.can_view_partial(retry) and next_button.disabled
        assert str(choices.query_one("#label", Static).content) == "Select a tag"
        tags.assert_awaited_once()
        tags.side_effect = None
        tags.return_value = ["--invalid"]
        await pilot.click("#retry-btn")
        await _wait_for_tag_update(pilot)
        assert not app.screen.can_view_partial(retry) and next_button.disabled
        assert choices.disabled
        assert str(choices.query_one("#label", Static).content) == "Select a tag"
        status = str(app.screen.query_one("#tag-status", Static).content)
        assert status.strip() and status != loading and "offline" not in status


async def test_back_cancels_pending_tag_lookup(app: GoldForgeApp, tags: AsyncMock) -> None:
    started = asyncio.Event()
    cancelled = asyncio.Event()

    async def wait_for_tags(source_url: str, min_tag: str | None) -> None:
        started.set()
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            cancelled.set()
            raise

    tags.side_effect = wait_for_tags
    async with asyncio.timeout(5), app.run_test() as pilot:
        await _open_version_picker(pilot)
        await pilot.click("#radio-tag")
        await started.wait()
        assert app.screen.query_one("#next-btn", Button).disabled

        await pilot.press("escape")
        await cancelled.wait()

        assert isinstance(app.screen, ProjectSelectScreen)


def test_cli_runs_wizard_with_discovered_projects(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    directory = tmp_path / "beta"
    directory.mkdir()
    (directory / "manifest.toml").write_text(
        '[project]\nname = "beta"\ntitle = "[beta]"\n'
        'source_url = "https://example.org/beta.git"\nsource_ref = "main"\n',
        encoding="utf-8",
    )

    def select(projects: Iterable[Blueprint]) -> None:
        (blueprint,) = projects
        assert blueprint.project.name == "beta"

    monkeypatch.setattr(cli, "run_tui", select)

    result = cli.main(["--blueprints-dir", str(tmp_path)])

    assert result == 0
    assert capsys.readouterr().out == ""


@pytest.mark.parametrize("outcome", ["patches", "empty", "error"])
async def test_patch_preparation_progress(
    app: GoldForgeApp, monkeypatch: pytest.MonkeyPatch, outcome: str
) -> None:
    fetching = asyncio.Event()
    checkout = asyncio.Event()
    checked_out = asyncio.Event()
    finish = asyncio.Event()
    patch = PatchSpec("a.patch", "Long patch " * 8, "", True, ("*",))

    @asynccontextmanager
    async def prepare(
        blueprint: Blueprint, on_progress: Callable[[BuildProgress], None]
    ) -> AsyncGenerator[PreparedSources]:
        on_progress(BuildProgress("Fetching sources"))
        fetching.set()
        await checkout.wait()
        on_progress(BuildProgress("Checking out sources", blueprint.project.source_ref))
        checked_out.set()
        await finish.wait()
        if outcome == "error":
            raise BuildError("offline")
        yield PreparedSources((patch,) if outcome == "patches" else (), blueprint, Path("checkout"))

    monkeypatch.setattr("gold_forge.tui.patch_select.prepare_patches", prepare)
    async with asyncio.timeout(10), app.run_test(size=(32, 26)) as pilot:
        await _open_version_picker(pilot)
        await pilot.click("#next-btn")
        await fetching.wait()
        await pilot.pause()
        screen = app.screen
        assert isinstance(screen, PatchSelectScreen)
        panel = screen.query_one("#empty-state")
        assert "Preparing sources" in _border_title(panel)
        status = screen.query_one("#patch-status", Static)
        next_button = screen.query_one("#next-btn", Button)
        indicator = screen.query_one(LoadingIndicator)
        assert screen.can_view_partial(indicator)
        assert screen.can_view_partial(status)
        assert not screen.can_view_partial(screen.query_one(SelectionList))
        assert "Fetching sources" in str(status.content)
        assert next_button.disabled

        checkout.set()
        await checked_out.wait()
        await pilot.press("tab")
        assert isinstance(app.focused, Button)
        assert screen.can_view_partial(indicator)
        assert "Checking out sources" in str(status.content)
        assert "main" in str(status.content)
        assert next_button.disabled

        finish.set()
        await app.workers.wait_for_complete()
        while indicator.is_on_screen:
            await pilot.pause()
        if outcome != "patches":
            assert "Patches" in _border_title(panel)
        assert next_button.disabled == (outcome == "error")
        if outcome == "patches":
            choices = screen.query_one(SelectionList)
            frame = screen.query_one("#picker-frame")
            while not choices.has_focus or frame.scroll_x == 0:
                await pilot.pause()
            assert screen.can_view_partial(choices)
            assert choices.selected == [patch]
            assert frame.show_horizontal_scrollbar
        elif outcome == "empty":
            assert screen.can_view_partial(status) and "main" in str(status.content)
            assert "Checking out sources" not in str(status.content)
            while not next_button.has_focus:
                await pilot.pause()
        else:
            assert screen.can_view_partial(status) and "offline" in str(status.content)


@pytest.mark.parametrize("key", ["escape", "q"])
async def test_leave_during_patch_preparation(
    app: GoldForgeApp, monkeypatch: pytest.MonkeyPatch, key: str
) -> None:
    started = asyncio.Event()
    cancelling = asyncio.Event()
    release = asyncio.Event()
    cleaned = asyncio.Event()

    @asynccontextmanager
    async def prepare(
        blueprint: Blueprint, on_progress: Callable[[BuildProgress], None]
    ) -> AsyncGenerator[None]:
        on_progress(BuildProgress("Checking out sources", blueprint.project.source_ref))
        try:
            started.set()
            await asyncio.Event().wait()
            yield None
        except asyncio.CancelledError:
            cancelling.set()
            await release.wait()
            cleaned.set()
            raise

    monkeypatch.setattr("gold_forge.tui.patch_select.prepare_patches", prepare)
    async with asyncio.timeout(10), app.run_test() as pilot:
        await _open_version_picker(pilot)
        await pilot.click("#next-btn")
        await started.wait()
        await pilot.pause()
        # Escape waits for the screen to unmount, which in turn waits for cleanup.
        async with asyncio.TaskGroup() as tasks:
            try:
                indicator = app.screen.query_one(LoadingIndicator)
                (loader,) = app.workers
                assert loader.is_running and app.screen.can_view_partial(indicator)
                tasks.create_task(pilot.press(key))
                await cancelling.wait()
                assert app.is_running and not cleaned.is_set()
            finally:
                release.set()
        await cleaned.wait()
        await pilot.pause()
        assert loader.is_cancelled and loader.is_finished
        if key == "escape":
            assert isinstance(app.screen, VersionSelectScreen)
        else:
            assert not app.is_running
        assert not indicator.is_attached
    assert not indicator.is_running
    assert not list(app.workers)


@pytest.mark.usefixtures("builder")
async def test_patch_label_previews_and_only_checkbox_toggles(
    projects: tuple[Blueprint, Blueprint],
) -> None:
    first = PatchSpec("a.patch", "First", "Enabled", True, ("*",))
    second = PatchSpec("b.patch", "Long title " * 10, "Optional", False, ("*",), author="Ada")
    app = GoldForgeApp([replace(projects[0], patches=(first, second))])
    async with app.run_test(size=(80, 22)) as pilot:
        await _open_version_picker(pilot)
        await pilot.click("#next-btn")
        await _wait_for_screen_work(pilot, PatchSelectScreen)
        choices = app.screen.query_one(SelectionList)
        meta = app.screen.query_one("#details-meta", Static)
        description = app.screen.query_one("#details-description", Static)
        frame = app.screen.query_one("#picker-frame")
        x, y = frame.scrollable_content_region.offset

        await pilot.click(offset=(x + 5, y + 1))
        await pilot.pause()
        assert second.author in str(meta.content)
        assert second.file not in str(meta.content)
        assert str(description.content) == second.description
        assert choices.selected == [first]
        assert frame.scroll_x > 0

        await pilot.click(offset=(x + 1, y + 1))
        assert choices.selected == [first, second]
        await pilot.click(offset=(x + 5, y + 1))
        assert choices.selected == [first, second]
        await pilot.click(offset=(x + 3, y + 1))
        assert choices.selected == [first, second]
        await pilot.click(offset=(x + 2, y + 1))
        assert choices.selected == [first]


async def test_patch_selection_uses_ref_defaults_and_manifest_order(
    projects: tuple[Blueprint, Blueprint], builder: AsyncMock
) -> None:
    first = PatchSpec("a.patch", "[First]", "Optional", False, ("qa/*",))
    hidden = PatchSpec("b.patch", "Hidden", "", True, ("main",))
    last = PatchSpec("c.patch", "Last", "[Default]", True, ("*",))
    blueprint = replace(projects[0], patches=(first, hidden, last))
    app = GoldForgeApp([blueprint])
    async with app.run_test(size=(32, 26)) as pilot:
        await _open_version_picker(pilot)
        await pilot.click("#radio-commit")
        await pilot.press("q", "a", "/", "1", "enter")
        await _wait_for_screen_work(pilot, PatchSelectScreen)
        choices = app.screen.query_one(SelectionList)
        assert "Patches" in _border_title(app.screen.query_one("#picker-frame"))
        assert "Details" in _border_title(app.screen.query_one("#details-panel"))
        assert choices.option_count == 2
        assert choices.selected == [last]
        description = app.screen.query_one("#details-description", Static)
        assert "Optional" in str(description.content)
        await pilot.press("space")
        async with asyncio.timeout(5):
            while first not in choices.selected:
                await pilot.pause()
        assert set(choices.selected) == {first, last}
        await pilot.press("down")
        async with asyncio.timeout(5):
            while "[Default]" not in str(description.content):
                await pilot.pause()
        await _confirm_patches(pilot)

    assert _built_blueprint(builder) == replace(
        blueprint,
        project=replace(blueprint.project, source_ref="qa/1", source_kind="custom"),
        patches=(replace(first, enabled=True), last),
    )
    assert not blueprint.patches[0].enabled


async def test_back_keeps_ref_and_empty_patch_selection_is_final(
    projects: tuple[Blueprint, Blueprint], builder: AsyncMock
) -> None:
    patch = PatchSpec("a.patch", "A", "", True, ("main",))
    app = GoldForgeApp([replace(projects[0], patches=(patch,))])
    async with app.run_test() as pilot:
        await _open_version_picker(pilot)
        await pilot.click("#radio-commit")
        await pilot.press(*"custom", "enter")
        await _wait_for_screen_work(pilot, PatchSelectScreen)
        assert app.screen.can_view_partial(app.screen.query_one("#patch-status"))
        await pilot.press("escape")
        assert app.screen.query_one(Input).value == "custom"
        await pilot.press("shift+tab")
        modes = app.screen.query_one(RadioSet)
        await _wait_for_focus_scroll(pilot, modes)
        assert modes.has_focus
        assert app.screen.can_view_entire(app.screen.query_one("#radio-latest"))
        assert await pilot.click("#radio-latest")
        await pilot.click("#next-btn")
        await _wait_for_screen_work(pilot, PatchSelectScreen)
        assert app.screen.query_one(SelectionList).selected == [patch]
        await pilot.press("space")
        await _confirm_patches(pilot)

    configured = _built_blueprint(builder)
    assert configured.project.source_ref == "main"
    assert configured.project.source_kind == "default"
    assert configured.patches == ()


async def _start_build(pilot: Pilot[None]) -> None:
    await _open_version_picker(pilot)
    await pilot.click("#next-btn")
    await _confirm_patches(pilot)


@pytest.mark.parametrize("system", [None, "unknown"])
async def test_unavailable_project_explains_reason_before_version_selection(
    projects: tuple[Blueprint, Blueprint], system: str | None
) -> None:
    first, second = projects
    assert first.build is not None
    settings = replace(first.build, build_system=system) if system else None
    app = GoldForgeApp([replace(first, build=settings), second])
    async with app.run_test() as pilot:
        assert app.screen.query_one("#next-btn", Button).disabled
        reason = "Unsupported build system: unknown" if system else "No build settings"
        assert reason in str(app.screen.query_one("#details-meta", Static).content)
        await pilot.press("tab", "enter")
        assert isinstance(app.screen, ProjectSelectScreen)
        await pilot.press("shift+tab", "down")
        assert not app.screen.query_one("#next-btn", Button).disabled
        assert reason not in str(app.screen.query_one("#details-meta", Static).content)
        await _open_version_picker(pilot)
        assert isinstance(app.screen, VersionSelectScreen)


@pytest.mark.parametrize("width", [32, 80])
async def test_finish_allows_another_build(
    app: GoldForgeApp, builder: AsyncMock, width: int
) -> None:
    async with app.run_test(size=(width, 20)) as pilot:
        await _start_build(pilot)
        builder.assert_awaited_once()
        log = app.screen.query_one(RichLog)
        assert "Build log" in _border_title(log)
        status = app.screen.query_one("#build-status")
        assert "Status" in _border_title(status)
        assert log.scrollable_content_region.height > 0
        assert app.screen.can_view_entire(status)
        assert str(app.screen.query_one("#stage-label", Static).content).strip()
        summary = str(app.screen.query_one("#summary-label", Static).content)
        assert "dist" in summary and "build.log" in summary
        assert not app.screen.can_view_partial(app.screen.query_one("#stop-btn"))
        finish = app.screen.query_one("#finish-btn", Button)
        assert app.screen.can_view_entire(finish)
        assert await pilot.click(finish)
        await pilot.pause()
        assert isinstance(app.screen, ProjectSelectScreen)
        if width == 80:
            return
        await pilot.press("down")
        await _start_build(pilot)
        assert builder.await_count == 2
        assert builder.await_args_list[-1].args[0].project.name == "addon"


async def test_progress_failure_keeps_wizard_running(
    app: GoldForgeApp, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)

    async def build_with_failing_observer(
        blueprint: Blueprint,
        *,
        sources: PreparedSources | None,
        on_progress: Callable[[BuildProgress], None],
        on_log: Callable[[str], None],
    ) -> BuildResult:
        def fail(event: BuildProgress) -> None:
            on_progress(event)
            raise RuntimeError("observer failed")

        return await build.build(blueprint, sources=sources, on_progress=fail, on_log=on_log)

    monkeypatch.setattr("gold_forge.tui.build_progress.build", build_with_failing_observer)
    async with app.run_test() as pilot:
        await _start_build(pilot)
        summary = str(app.screen.query_one("#summary-label", Static).content)
        assert app.is_running
        assert "observer failed" in summary and ".log" in summary


async def test_build_error_keeps_log_and_allows_retry(
    app: GoldForgeApp, builder: AsyncMock
) -> None:
    builder.side_effect = BuildError("[red]link error", log_path=Path("failed.log"))
    async with app.run_test(size=(32, 18)) as pilot:
        await _start_build(pilot)
        summary = str(app.screen.query_one("#summary-label", Static).content)
        assert "[red]link error" in summary and "failed.log" in summary
        failure = str(app.screen.query_one("#stage-label", Static).content)
        assert app.screen.query_one(RichLog).scrollable_content_region.height > 0
        assert app.screen.can_view_entire(app.screen.query_one("#build-status"))
        assert app.screen.can_view_entire(app.screen.query_one("#finish-btn"))
        await pilot.click("#back-btn")
        await pilot.pause()
        assert isinstance(app.screen, PatchSelectScreen)
        builder.side_effect = None
        await _confirm_patches(pilot)
        assert builder.await_count == 2
        assert str(app.screen.query_one("#stage-label", Static).content) != failure


class _BlockedBuild(NamedTuple):
    app: GoldForgeApp
    pilot: Pilot[None]
    patch: PatchSpec
    stopping: asyncio.Event
    release: asyncio.Event
    cleaned: asyncio.Event


@asynccontextmanager
async def _blocked_build(
    projects: tuple[Blueprint, Blueprint], builder: AsyncMock
) -> AsyncGenerator[_BlockedBuild]:
    patch = PatchSpec("a.patch", "A", "", False, ("*",))
    app = GoldForgeApp([replace(projects[0], patches=(patch,))])
    started = asyncio.Event()
    stopping = asyncio.Event()
    cleaned = asyncio.Event()
    release = asyncio.Event()

    async def running(
        blueprint: Blueprint,
        *,
        sources: PreparedSources | None,
        on_progress: Callable[[BuildProgress], None],
        on_log: Callable[[str], None],
    ) -> None:
        on_log("[bold]compile")
        on_progress(BuildProgress(gettext("Compiling"), "42%"))
        try:
            started.set()
            await asyncio.Event().wait()
        finally:
            stopping.set()
            await release.wait()
            cleaned.set()

    builder.side_effect = running
    async with app.run_test() as pilot:
        await _open_version_picker(pilot)
        await pilot.click("#next-btn")
        await _wait_for_screen_work(pilot, PatchSelectScreen)
        await pilot.press("space")
        await pilot.click("#next-btn")
        async with asyncio.timeout(10):
            try:
                await started.wait()
                await pilot.pause()
                assert isinstance(app.screen, BuildProgressScreen)
                yield _BlockedBuild(app, pilot, patch, stopping, release, cleaned)
            finally:
                release.set()
                if stopping.is_set():
                    await cleaned.wait()


async def test_build_status_and_log_remain_visible_on_resize(
    projects: tuple[Blueprint, Blueprint], builder: AsyncMock
) -> None:
    async with _blocked_build(projects, builder) as blocked:
        screen = blocked.app.screen
        log = screen.query_one(RichLog)
        assert "Compiling" in str(screen.query_one("#stage-label", Static).content)
        assert "42%" in str(screen.query_one("#stage-progress", Static).content)
        assert "[bold]compile" in log.lines[0].text
        stage = screen.query_one("#stage-label")
        for size in ((120, 32), (80, 22), (32, 18)):
            await blocked.pilot.resize_terminal(*size)
            await blocked.pilot.pause()
            assert screen.can_view_entire(stage)
            assert log.scrollable_content_region.area > 0
            assert not log.region.overlaps(stage.region)
            assert screen.can_view_entire(screen.query_one("#stop-btn"))
        await blocked.pilot.press("escape")
        await blocked.stopping.wait()


async def _wait_for_cleanup(blocked: _BlockedBuild) -> None:
    await blocked.stopping.wait()
    assert blocked.app.is_running
    assert blocked.app.screen.query_one("#stop-btn", Button).disabled
    # A repeated stop request is ignored while cleanup is pending.
    await blocked.pilot.press("escape")


async def _finish_cleanup(blocked: _BlockedBuild) -> None:
    blocked.release.set()
    await blocked.cleaned.wait()


async def _wait_for_patch_selection(blocked: _BlockedBuild) -> None:
    # The enclosing _blocked_build timeout covers cleanup and the screen transition.
    while not isinstance(blocked.app.screen, PatchSelectScreen):
        await blocked.pilot.pause()
    assert blocked.app.screen.query_one(SelectionList).selected == [blocked.patch]


@pytest.mark.parametrize("action", ["stop", "escape"])
async def test_stop_controls_wait_for_cleanup_and_keep_patch_selection(
    projects: tuple[Blueprint, Blueprint], builder: AsyncMock, action: str
) -> None:
    async with _blocked_build(projects, builder) as blocked:
        if action == "stop":
            await blocked.pilot.click("#stop-btn")
        else:
            await blocked.pilot.press(action)
        await _wait_for_cleanup(blocked)
        await _finish_cleanup(blocked)
        await _wait_for_patch_selection(blocked)


async def _wait_for_exit(blocked: _BlockedBuild) -> None:
    # Cleanup finishes before Textual processes the exit request.
    while blocked.app.is_running:
        await blocked.pilot.pause()


@pytest.mark.parametrize("action", ["quit", "q", "ctrl+q"])
async def test_quit_controls_wait_for_cleanup_before_exiting(
    projects: tuple[Blueprint, Blueprint], builder: AsyncMock, action: str
) -> None:
    async with _blocked_build(projects, builder) as blocked:
        if action == "quit":
            await blocked.pilot.click("#quit-btn")
        else:
            await blocked.pilot.press(action)
        await _wait_for_cleanup(blocked)
        await _finish_cleanup(blocked)

        await _wait_for_exit(blocked)


async def test_command_palette_stays_open_while_cleanup_waits(
    projects: tuple[Blueprint, Blueprint], builder: AsyncMock
) -> None:
    async with _blocked_build(projects, builder) as blocked:
        await blocked.pilot.press("escape")
        await _wait_for_cleanup(blocked)
        await blocked.pilot.press("ctrl+p")
        await blocked.pilot.pause()
        palette = blocked.app.screen
        assert not isinstance(palette, BuildProgressScreen)
        await _finish_cleanup(blocked)
        await blocked.pilot.pause()
        assert blocked.app.screen is palette
        await blocked.pilot.press("escape")
        await blocked.pilot.pause()
        await _wait_for_patch_selection(blocked)


async def test_quit_after_stop_waits_for_cleanup_before_exiting(
    projects: tuple[Blueprint, Blueprint], builder: AsyncMock
) -> None:
    async with _blocked_build(projects, builder) as blocked:
        await blocked.pilot.press("escape")
        await _wait_for_cleanup(blocked)
        await blocked.pilot.press("ctrl+q")
        assert blocked.app.is_running
        await _finish_cleanup(blocked)

        await _wait_for_exit(blocked)


async def _command(pilot: Pilot[None], query: str) -> None:
    await pilot.press("ctrl+p", *query)
    await pilot.pause()
    await pilot.press("enter")
    await pilot.pause()


async def _choose_language(pilot: Pilot[None], name: str) -> None:
    await _command(pilot, "language" if name == "русский" else "язык")
    await pilot.press(*name)
    await pilot.pause()
    await pilot.press("enter")
    await pilot.pause()


async def test_project_only_language_updates_selected_description(
    tmp_path: Path, projects: tuple[Blueprint, Blueprint]
) -> None:
    (tmp_path / "manifest.toml").write_text("""
[project]
name = "second"
title = "Zulu"
description = "Original"
source_url = "https://example.org/second.git"
source_ref = "main"
""")
    locales = tmp_path / "locales"
    locales.mkdir()
    (locales / "pt-BR.toml").write_text('project.description = "[red]Texto[/red]"')
    app = GoldForgeApp([projects[0], load_blueprint(tmp_path)])
    async with app.run_test() as pilot:
        await pilot.press("down", "space")
        description = app.screen.query_one("#details-description", Static)
        assert str(description.content) == "Original"
        await _command(pilot, "language")
        await pilot.press(*"br", "enter")
        await pilot.pause()
        assert "[red]Texto[/red]" in description.render_line(0).text
        await _choose_language(pilot, "русский")
        assert str(description.content) == "Original"


@pytest.mark.usefixtures("builder", "tags")
async def test_patch_language_switch_preserves_selection(tmp_path: Path) -> None:
    (tmp_path / "manifest.toml").write_text("""
[project]
name = "demo"
source_url = "https://example.org/demo.git"
source_ref = "main"
[build]
build_system = "cmake"
artifacts = { out = "result" }
[[patches]]
file = "a.patch"
[[patches]]
file = "b.patch"
title = "Original"
description = "Default"
author = "[dev]"
version = "2.3"
date = "2026-12-21"
""")
    locales = tmp_path / "locales"
    locales.mkdir()
    (locales / "pt.toml").write_text('patches."b.patch".description = "[red]Texto[/red]"')
    (locales / "pt-BR.toml").write_text('patches."b.patch".title = "[b]Brasil[/b]"')
    (locales / "ru.toml").write_text('patches."a.patch".title = "A"')
    blueprint = load_blueprint(tmp_path)
    app = GoldForgeApp([blueprint])
    async with app.run_test() as pilot:
        await _open_version_picker(pilot)
        await pilot.click("#next-btn")
        await _wait_for_screen_work(pilot, PatchSelectScreen)
        screen = app.screen
        choices = screen.query_one(SelectionList)
        description = screen.query_one("#details-description", Static)
        meta = screen.query_one("#details-meta", Static)
        assert not str(meta.content)
        await pilot.press("down", "space")
        values = ("[dev]", "2.3", "2026-12-21")
        assert "b.patch" not in str(meta.content)
        assert all(value in str(meta.content) for value in values)
        assert screen.can_view_entire(meta)
        assert choices.selected == [blueprint.patches[0]]
        await _command(pilot, "language")
        assert app.screen.query_one(OptionList).option_count == 4
        await pilot.press(*"br", "enter")
        await pilot.pause()
        assert app.screen is screen
        assert "[b]Brasil[/b]" in choices.render_line(1).text
        assert "[red]Texto[/red]" in description.render_line(0).text
        assert all(value in str(meta.content) for value in values)
        assert choices.highlighted == 1
        assert choices.selected == [blueprint.patches[0]]
        assert app.focused is choices
        assert Preferences.load().language == "pt-BR"
        await _choose_language(pilot, "русский")
        assert "Original" in choices.render_line(1).text
        assert "Default" in description.render_line(0).text
        assert all(value in str(meta.content) for value in values)
        assert "Автор" in str(meta.content)
        assert choices.highlighted == 1


async def test_language_menu_and_cancel(app: GoldForgeApp) -> None:
    async with app.run_test() as pilot:
        screen = app.screen
        commands = [command.title for command in app.get_system_commands(screen)]
        assert [title for title in commands if title.startswith("Language")] == ["Language"]
        await _command(pilot, "language")
        assert app.screen is not screen
        choices = app.screen.query_one(OptionList)
        assert choices.option_count == 2
        await pilot.press("escape")
        assert app.screen is screen
        assert Preferences.load().language is None
        app.theme = "textual-light"
        await pilot.pause()
        assert Preferences.load().theme == "textual-light"
        assert Preferences.load().language is None


async def test_language_and_theme_survive_restart(app: GoldForgeApp) -> None:
    async with app.run_test() as pilot:
        await _open_version_picker(pilot)
        await pilot.click("#radio-commit")
        await pilot.press(*"topic")
        screen = app.screen
        await _choose_language(pilot, "русский")
        assert app.screen is screen
        assert screen.title == "Выбор версии исходного кода"
        assert screen.query_one(Input).value == "topic"
        assert app.focused is screen.query_one(Input)
        assert "Выберите тег" in str(screen.query_one("#tags-select #label", Static).content)
        await pilot.press("escape")
        assert app.screen.title == "Выбор проекта"
        assert app.screen.active_bindings["q"].binding.description == "Выход"
        await _command(pilot, "theme")
        await pilot.press(*"textual-light")
        await pilot.pause()
        await pilot.press("enter")
        await pilot.pause()

    restarted = GoldForgeApp([])
    async with restarted.run_test() as pilot:
        assert restarted.theme == "textual-light"
        assert restarted.screen.title == "Выбор проекта"
        await _choose_language(pilot, "english")
        assert restarted.screen.title == "Select Project"
        assert (
            str(restarted.screen.query_one("#empty-state", Static).content) == "No projects found."
        )
        assert Preferences.load().language == "en"


async def test_retranslate_running_build(
    projects: tuple[Blueprint, Blueprint], builder: AsyncMock
) -> None:
    async with _blocked_build(projects, builder) as blocked:
        screen = blocked.app.screen
        await _choose_language(blocked.pilot, "русский")
        assert blocked.app.screen is screen
        assert screen.title == "Ход сборки"
        assert str(screen.query_one("#stage-label", Static).content) == "Компиляция"
        assert str(screen.query_one("#stage-progress", Static).content) == "42%"
        assert "[bold]compile" in screen.query_one(RichLog).lines[0].text
        assert not blocked.stopping.is_set()
        await blocked.pilot.press("escape")
        await blocked.stopping.wait()
        await _finish_cleanup(blocked)
        await _wait_for_patch_selection(blocked)
        assert blocked.app.screen.title == "Выбор патчей"
        assert blocked.app.screen.query_one(SelectionList).selected == [blocked.patch]
        await _choose_language(blocked.pilot, "english")
        assert blocked.app.screen.title == "Select Patches"
