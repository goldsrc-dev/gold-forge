"""Public contracts for project manifests and blueprint discovery."""

import sys
import tomllib
from collections.abc import MutableMapping
from dataclasses import replace
from pathlib import Path
from typing import cast
from unittest.mock import patch

import pytest

from gold_forge.blueprint import (
    Artifact,
    Blueprint,
    BuildSpec,
    PatchSpec,
    ProjectSpec,
    discover_blueprints,
    is_patch_applicable,
    load_blueprint,
    load_blueprint_from_bytes,
)
from gold_forge.exceptions import BlueprintDiscoveryError, BlueprintValidationError

pytestmark = pytest.mark.small

_DEEP_ARRAY = "[" * sys.getrecursionlimit() + "]" * sys.getrecursionlimit()

_BUILD_AND_PATCHES = b"""
[build]
build_system = " cmake "
cmake_args = [" -DWARNINGS=ON ", "-DBUILD_TESTS=OFF"]
default_cflags = " -O2 -g "
default_cxxflags = " -O3 -Wall "

[build.artifacts]
"out/bin/tool" = "tool"
"out/lib/helper.so" = { path = "plugins/renamed.so", optional = true }

[[patches]]
file = "update-c++.patch"
title = "Update C++ support"
author = " Ada "
version = " 1.2 "
date = " 2026-12-20 "
enabled = false

[[patches]]
file = "add-logging.patch"
description = "Log startup errors"
applies_to = ["main", "v2.*"]
"""


def _link_path(link: Path, target: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    try:
        link.symlink_to(target, target_is_directory=target.is_dir())
    except OSError as exc:
        if getattr(exc, "winerror", None) != 1314:
            raise
        # Windows can deny symlink creation. Simulate only path resolution.
        target.copy(link)
        resolve = Path.resolve

        def resolve_link(path: Path, strict: bool = False) -> Path:
            return target if path == link else resolve(path, strict=strict)

        monkeypatch.setattr(Path, "resolve", resolve_link)


def _manifest(name: str = "demo") -> bytes:
    return f"""\
[project]
name = "{name}"
source_url = "https://example.org/demo.git"
source_ref = "main"
""".encode()


@pytest.fixture
def project() -> dict[str, str]:
    return {"name": "demo", "source_url": "https://example.org/demo.git", "source_ref": "main"}


def _write_manifest(directory: Path, content: bytes) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    manifest = directory / "manifest.toml"
    manifest.write_bytes(content)
    return manifest


def test_project_description_lookup_with_and_without_patches(tmp_path: Path) -> None:
    _write_manifest(tmp_path, _manifest() + b'description = "Default"\n' + _BUILD_AND_PATCHES)
    locales = tmp_path / "locales"
    locales.mkdir()
    (locales / "zh.toml").write_text('project.description = "Base"')
    (locales / "zh-Hant.toml").write_text(
        'project.description = " Traditional "\npatches."add-logging.patch".title = "Log"'
    )
    blueprint = load_blueprint(tmp_path)
    project = blueprint.project
    assert project.localized_description("ZH-Hant-TW") == "Traditional"
    assert project.localized_description("zh-CN") == "Base"
    assert project.localized_description("en") == project.description == "Default"
    assert blueprint.patches[1].localized("zh-Hant")[0] == "Log"


def test_patch_locale_lookup_survives_snapshot_and_selection(tmp_path: Path) -> None:
    _write_manifest(tmp_path, _manifest() + _BUILD_AND_PATCHES)
    locales = tmp_path / "locales"
    locales.mkdir()
    for tag, text in {
        "zh": 'title = "Base"',
        "zh-Hant": 'description = " Traditional "',
        "zh-Hant-TW": 'title = "Taiwan"',
        "zh-yue": 'title = "Cantonese"',
    }.items():
        (locales / f"{tag}.toml").write_text(f'[patches."add-logging.patch"]\n{text}')
    blueprint = load_blueprint(tmp_path)
    first, patch = blueprint.patches
    assert patch.localized("ZH-hant-tw-u-ca-gregory") == ("Taiwan", "Traditional")
    assert patch.localized("zh-Hant-HK") == ("Base", "Traditional")
    assert patch.localized("zh") == ("Base", patch.description)
    assert patch.localized("zh-yue-HK") == ("Cantonese", patch.description)
    assert patch.localized("fr") == (patch.title, patch.description)
    assert first.localized("zh") == (first.title, first.description)

    (tmp_path / "patches").mkdir()
    for spec in blueprint.patches:
        (tmp_path / "patches" / spec.file).touch()
    snapshot = tmp_path / "snapshot"
    snapshot.mkdir()
    prepared = blueprint.snapshot_patches(snapshot)
    selected = prepared.with_selected_patches(frozenset({patch}))
    assert selected.patches[0].localized("zh-Hant-TW") == ("Taiwan", "Traditional")


@pytest.mark.parametrize(
    ("content", "key"),
    [
        ("[project]", "project"),
        ('project.title = "New"', "title"),
        ('project.description = "  "', "project.description"),
        (r'project.description = "Text\n"', "project.description"),
        ("project.description = 42", "description"),
        ("", "patches"),
        ("[patches]", "patches"),
        ('patches."add-logging.patch" = 42', "add-logging.patch"),
        ('[patches."missing.patch"]\ntitle = "Text"', "missing.patch"),
        ('[patches."add-logging.patch"]', "add-logging.patch"),
        ('patches."add-logging.patch".name = "Text"', "name"),
        ('patches."add-logging.patch".author = "Other"', "author"),
        ('patches."add-logging.patch".title = 123', "title"),
        ('patches."add-logging.patch".title = "  "', "title"),
        ('patches."add-logging.patch".description = ""', "description"),
        (r'patches."add-logging.patch".title = "A\u009b"', "title"),
        (r'patches."add-logging.patch".description = "B\n"', "description"),
        ("[broken", ""),
        pytest.param("patches = " + _DEEP_ARRAY, "", id="excessive-nesting"),
    ],
)
def test_invalid_translation_catalog(tmp_path: Path, content: str, key: str) -> None:
    _write_manifest(tmp_path, _manifest() + _BUILD_AND_PATCHES)
    path = tmp_path / "locales" / "ru.toml"
    path.parent.mkdir()
    path.write_text(content)
    with pytest.raises(BlueprintValidationError) as exc:
        load_blueprint(tmp_path)
    assert path.name in str(exc.value)
    assert key in str(exc.value)


@pytest.mark.parametrize("tag", ["pt_BR", "en--GB", "en-u", "en-123456789", "pt-BRA", "en-yue"])
def test_invalid_patch_language(tmp_path: Path, tag: str) -> None:
    _write_manifest(tmp_path, _manifest() + _BUILD_AND_PATCHES)
    path = tmp_path / "locales" / f"{tag}.toml"
    path.parent.mkdir()
    path.write_text('patches."add-logging.patch".title = "Log"')
    with pytest.raises(BlueprintValidationError) as exc:
        load_blueprint(tmp_path)
    assert path.name in str(exc.value)


@pytest.mark.parametrize("link_directory", [True, False], ids=["locales", "catalog"])
def test_translation_links_cannot_escape_blueprint(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, link_directory: bool
) -> None:
    directory = tmp_path / "demo"
    _write_manifest(directory, _manifest())
    external = tmp_path / "external"
    external.mkdir()
    catalog = external / "ru.toml"
    catalog.write_text('[project]\ndescription = "Outside"', encoding="utf-8")
    link = directory / "locales"
    target = external if link_directory else catalog
    if not link_directory:
        link.mkdir()
        link /= catalog.name
    _link_path(link, target, monkeypatch)

    with pytest.raises(BlueprintValidationError, match="locales"):
        load_blueprint(directory)


def test_duplicate_patch_language(tmp_path: Path) -> None:
    _write_manifest(tmp_path, _manifest() + _BUILD_AND_PATCHES)
    path = tmp_path / "locales" / "pt-BR.toml"
    path.parent.mkdir()
    path.write_text('patches."add-logging.patch".title = "Log"')
    duplicate = path.with_name("pt-br.toml")
    # Windows normally exposes only one spelling of the filename.
    with (
        patch.object(Path, "iterdir", return_value=iter([path, duplicate])),
        pytest.raises(BlueprintValidationError) as exc,
    ):
        load_blueprint(tmp_path)
    assert path.name in str(exc.value)
    assert duplicate.name in str(exc.value)


def test_loaders_agree_on_a_complete_manifest(tmp_path: Path) -> None:
    content = _manifest() + b'title = "Demo Tool"\n' + _BUILD_AND_PATCHES
    _write_manifest(tmp_path, content)
    mapping = tomllib.loads(content.decode())

    from_mapping = Blueprint.from_mapping(mapping)
    from_bytes = load_blueprint_from_bytes(content)
    from_file = load_blueprint(tmp_path)

    assert from_file == from_bytes == from_mapping
    assert from_file.project.title == "Demo Tool"
    assert from_file.build == BuildSpec(
        build_system="cmake",
        cmake_args=("-DWARNINGS=ON", "-DBUILD_TESTS=OFF"),
        default_cflags="-O2 -g",
        default_cxxflags="-O3 -Wall",
        artifacts={
            "out/bin/tool": "tool",
            "out/lib/helper.so": Artifact("plugins/renamed.so", optional=True),
        },
    )
    assert from_file.patches == (
        PatchSpec(
            file="update-c++.patch",
            title="Update C++ support",
            author="Ada",
            version="1.2",
            date="2026-12-20",
            description="",
            enabled=False,
            applies_to=("*",),
        ),
        PatchSpec(
            file="add-logging.patch",
            title="add-logging.patch",
            description="Log startup errors",
            enabled=True,
            applies_to=("main", "v2.*"),
        ),
    )


@pytest.mark.parametrize(
    ("ref", "defaults"),
    [("main", ["add-logging.patch"]), ("v2.1", ["add-logging.patch"]), ("v1.0", [])],
)
def test_patch_selection_respects_ref_and_manifest_order(
    tmp_path: Path, ref: str, defaults: list[str]
) -> None:
    _write_manifest(tmp_path, _manifest() + _BUILD_AND_PATCHES)
    patches = tmp_path / "patches"
    patches.mkdir()
    (patches / "update-c++.patch").touch()
    (patches / "add-logging.patch").touch()
    blueprint = load_blueprint(tmp_path)
    version = replace(blueprint, project=replace(blueprint.project, source_ref=ref))

    assert [path.name for path in version.patch_paths()] == defaults

    selected = version.with_selected_patches(frozenset(blueprint.patches))
    assert [path.name for path in selected.patch_paths()] == ["update-c++.patch", *defaults]


def test_selected_patches_override_defaults_in_manifest_order() -> None:
    blueprint = load_blueprint_from_bytes(_manifest() + _BUILD_AND_PATCHES)
    first, last = blueprint.patches

    selected = blueprint.with_selected_patches(frozenset((last, first)))

    assert selected == replace(blueprint, patches=(replace(first, enabled=True), last))
    assert blueprint.with_selected_patches(frozenset()).patches == ()
    assert not first.enabled


def test_empty_catalog(tmp_path: Path) -> None:
    assert discover_blueprints(tmp_path) == {}


def test_discovery_indexes_only_direct_children_by_project_name(tmp_path: Path) -> None:
    _write_manifest(tmp_path, b"invalid")
    _write_manifest(tmp_path / "nested" / "child", b"invalid")
    _write_manifest(tmp_path / "engine", _manifest("DemoTool"))
    _write_manifest(tmp_path / "tools", _manifest("addon"))

    found = discover_blueprints(tmp_path)

    assert {key: value.project.name for key, value in found.items()} == {
        "DemoTool": "DemoTool",
        "addon": "addon",
    }


@pytest.mark.parametrize("name", ["demo", "Demo"])
def test_discovery_rejects_duplicate_names_and_identifies_both_directories(
    tmp_path: Path, name: str
) -> None:
    first = tmp_path / "first"
    second = tmp_path / "second"
    _write_manifest(first, _manifest())
    _write_manifest(second, _manifest(name))

    with pytest.raises(BlueprintValidationError) as error:
        discover_blueprints(tmp_path)

    message = str(error.value)
    assert "duplicate" in message.casefold()
    assert "demo" in message
    assert str(first) in message
    assert str(second) in message


@pytest.mark.parametrize("filename", ["fix.patch", " FIX.patch "])
def test_patch_filename_is_unique_across_declarations(
    project: dict[str, str], filename: str
) -> None:
    patch = {"file": "fix.patch"}
    other = {"file": filename, "enabled": False, "applies_to": ["v*"]}
    with pytest.raises(BlueprintValidationError, match=r"demo.toml.*[Dd]uplicate.*patch"):
        Blueprint.from_mapping(
            {"project": project, "patches": [patch, other]}, source_name="demo.toml"
        )

    bp = Blueprint.from_mapping({"project": project, "patches": [patch]})
    with pytest.raises(ValueError, match="Duplicate"):
        replace(bp, patches=bp.patches * 2)


def test_discovery_reports_the_path_of_an_invalid_manifest(tmp_path: Path) -> None:
    manifest = _write_manifest(tmp_path / "broken", b"[project")

    with pytest.raises(BlueprintValidationError) as error:
        discover_blueprints(tmp_path)

    assert str(manifest) in str(error.value)


@pytest.mark.parametrize("link_kind", ["directory", "manifest"])
def test_discovery_skips_links_outside_root(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, link_kind: str
) -> None:
    root = tmp_path / "blueprints"
    _write_manifest(root / "local", _manifest())
    external = tmp_path / "blueprints-backup"
    manifest = _write_manifest(external, b"invalid")
    link = root / "link"
    if link_kind == "manifest":
        link.mkdir()
        link /= "manifest.toml"
        external = manifest

    _link_path(link, external, monkeypatch)

    found = discover_blueprints(root)

    assert set(found) == {"demo"}


def test_discovery_reports_missing_root(tmp_path: Path) -> None:
    root = tmp_path / "missing"

    with pytest.raises(BlueprintDiscoveryError) as error:
        discover_blueprints(root)

    assert str(root) in str(error.value)
    assert isinstance(error.value.__cause__, FileNotFoundError)


def test_load_reports_missing_manifest(tmp_path: Path) -> None:
    with pytest.raises(BlueprintValidationError) as error:
        load_blueprint(tmp_path)

    assert str(tmp_path / "manifest.toml") in str(error.value)
    assert isinstance(error.value.__cause__, FileNotFoundError)


def test_project_only_manifest_preserves_source_and_fills_defaults() -> None:
    blueprint = load_blueprint_from_bytes(_manifest())

    assert blueprint.project == ProjectSpec(
        name="demo",
        title="demo",
        source_url="https://example.org/demo.git",
        source_ref="main",
        min_tag=None,
        description="",
    )
    assert blueprint.build is None
    assert blueprint.patches == ()


def test_project_metadata_is_trimmed(project: dict[str, str]) -> None:
    project.update(
        name=" demo-1_x ",
        title=" Demo ",
        source_url=" https://example.org/repo.git ",
        source_ref=" stable ",
        min_tag=" v1 ",
        description=" Example ",
    )

    spec = Blueprint.from_mapping({"project": project}).project

    assert spec.name == "demo-1_x"
    assert spec.title == "Demo"
    assert spec.source_url == "https://example.org/repo.git"
    assert spec.source_ref == "stable"
    assert spec.min_tag == "v1"
    assert spec.description == "Example"


def test_blank_optional_metadata_uses_defaults(project: dict[str, str]) -> None:
    project.update(title="  ", min_tag="  ", description="  ")

    spec = Blueprint.from_mapping({"project": project}).project

    assert spec.title == "demo"
    assert spec.min_tag is None
    assert spec.description == ""


@pytest.mark.parametrize(
    "ref",
    ["--help", " -b ", "  ", "x\n", "bad ref", "a..b", "foo//bar", ".a", "x.lock", "HEAD~1"],
)
def test_invalid_ref_is_rejected_on_construction_and_replace(
    project: dict[str, str], ref: str
) -> None:
    with pytest.raises(BlueprintValidationError, match="source_ref"):
        Blueprint.from_mapping({"project": {**project, "source_ref": ref}})
    spec = Blueprint.from_mapping({"project": project}).project
    with pytest.raises(ValueError, match="source_ref"):
        replace(spec, source_ref=ref)


@pytest.mark.parametrize("tag", ["v1\u00a0", "\u00a0v1"])
def test_selected_tag_cannot_change_during_normalization(project: dict[str, str], tag: str) -> None:
    spec = Blueprint.from_mapping({"project": project}).project

    with pytest.raises(ValueError, match="source_ref"):
        replace(spec, source_ref=tag, source_kind="tag")

    assert replace(spec, source_ref=tag, source_kind="custom").source_ref == "v1"


def test_project_invariants_apply_to_direct_construction(project: dict[str, str]) -> None:
    with pytest.raises(ValueError, match="name"):
        ProjectSpec("../demo", "", "repo", "main", None, "")
    spec = Blueprint.from_mapping({"project": project}).project
    with pytest.raises(ValueError, match="source_url"):
        replace(spec, source_url=" ")
    assert replace(spec, source_ref=" qa/1 ").source_ref == "qa/1"


def test_direct_specs_use_the_same_defaults_and_normalization_as_manifests() -> None:
    project = ProjectSpec(" demo ", " ", " repo ", " main ", "  ", " text ")
    assert project == ProjectSpec("demo", "demo", "repo", "main", None, "text")
    build = BuildSpec("cmake", (), " -O2 ", " -g ", {"a": "b"})
    assert (build.default_cflags, build.default_cxxflags) == ("-O2", "-g")


def test_patch_invariants_survive_replace() -> None:
    patch = PatchSpec(" fix.patch ", " ", " Fix ", True, (" main ",))
    assert patch == PatchSpec("fix.patch", "fix.patch", "Fix", True, ("main",))
    with pytest.raises(ValueError, match="file"):
        replace(patch, file="../fix.patch")
    with pytest.raises(ValueError, match="applies_to"):
        replace(patch, applies_to=())


def test_mapping_binds_patch_directory_at_load_time(
    project: dict[str, str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    file = tmp_path / "demo/patches/fix.patch"
    file.parent.mkdir(parents=True)
    file.touch()
    blueprint = Blueprint.from_mapping(
        {"project": project, "patches": [{"file": file.name}]}, directory=Path("demo")
    )
    monkeypatch.chdir(file.parent)
    with patch.object(Path, "resolve", side_effect=PermissionError):
        selected = blueprint.with_selected_patches(frozenset(blueprint.patches))
    assert selected.patch_paths() == (file,)


def test_directory_resolution_failure_identifies_manifest(
    project: dict[str, str], tmp_path: Path
) -> None:
    with (
        patch.object(Path, "resolve", side_effect=PermissionError("denied")),
        pytest.raises(BlueprintValidationError, match=r"demo\.toml") as error,
    ):
        Blueprint.from_mapping({"project": project}, directory=tmp_path, source_name="demo.toml")
    assert isinstance(error.value.__cause__, PermissionError)


def test_build_spec_keeps_a_read_only_snapshot_of_artifacts() -> None:
    artifacts = {"build/demo.so": "demo.so"}

    build = BuildSpec(
        build_system="cmake",
        cmake_args=(),
        default_cflags="",
        default_cxxflags="",
        artifacts=artifacts,
    )
    artifacts.clear()

    assert build.artifacts == {"build/demo.so": "demo.so"}
    attempted_write = cast("MutableMapping[str, str]", build.artifacts)
    with pytest.raises(TypeError):
        attempted_write["new"] = "out"


def test_build_normalizes_artifacts_and_fills_defaults(project: dict[str, str]) -> None:
    artifacts = {r" build\demo.so ": " bin/demo.so "}
    build = {"build_system": "cmake", "artifacts": artifacts}

    blueprint = Blueprint.from_mapping({"project": project, "build": build})
    artifacts.clear()

    assert blueprint.build is not None
    assert blueprint.build.artifacts == {"build/demo.so": "bin/demo.so"}
    assert blueprint.build.cmake_args == ()
    assert blueprint.build.default_cflags == blueprint.build.default_cxxflags == ""


def test_patch_defaults_and_ref_patterns_are_independent_of_input(project: dict[str, str]) -> None:
    patterns = [" main ", "v1.*"]
    patch = {"file": " fix.patch ", "applies_to": patterns}

    (spec,) = Blueprint.from_mapping({"project": project, "patches": [patch]}).patches
    patterns.clear()

    assert spec.file == "fix.patch"
    assert spec.title == "fix.patch"
    assert spec.description == ""
    assert spec.enabled is True
    assert spec.applies_to == ("main", "v1.*")


@pytest.mark.parametrize(
    "alias",
    [
        pytest.param(r"a\b", id="windows-separator"),
        pytest.param("a//b", id="repeated-separator"),
        pytest.param("a/./b", id="internal-dot"),
        pytest.param("./a/b", id="leading-dot"),
        pytest.param("a/b/", id="trailing-slash"),
    ],
)
def test_equivalent_artifact_sources_are_duplicates(project: dict[str, str], alias: str) -> None:
    build = {"build_system": "cmake", "artifacts": {"a/b": "one", alias: "two"}}

    with pytest.raises(BlueprintValidationError) as error:
        Blueprint.from_mapping({"project": project, "build": build})

    message = str(error.value)
    assert "duplicate" in message.casefold()
    assert "a/b" in message


def test_normalization_preserves_directory_contents_sources(project: dict[str, str]) -> None:
    artifacts = {
        "base//share/./data/.": "share//data",
        r"extra\share\data\.": "extra/data",
    }
    build = {"build_system": "ambuild", "artifacts": artifacts}

    blueprint = Blueprint.from_mapping({"project": project, "build": build})

    assert blueprint.build is not None
    assert blueprint.build.artifacts == {
        "base/share/data/.": "share/data",
        "extra/share/data/.": "extra/data",
    }


@pytest.mark.parametrize(
    ("first", "second"),
    [
        ("bin/a", r"bin\a"),
        ("bin", "bin/a"),
        ("bin/a", "bin"),
        ("bin/./a", "bin/a"),
        ("bin/A", "BIN/a"),
        ("BIN", "bin/a"),
        ("straße", "STRASSE"),
    ],
)
def test_conflicting_artifact_destinations_fail_before_build(
    project: dict[str, str], first: str, second: str
) -> None:
    artifacts = {"a": first, "b": second}
    build = {"build_system": "cmake", "artifacts": artifacts}
    with pytest.raises(BlueprintValidationError, match="artifact destination"):
        Blueprint.from_mapping({"project": project, "build": build})
    with pytest.raises(ValueError, match="artifact destination"):
        BuildSpec("cmake", (), "", "", artifacts)


def test_build_invariants_survive_replace() -> None:
    spec = BuildSpec(" cmake ", (" -DFOO=1 ",), "", "", {"src": "bin", "other": "binary/a"})
    assert spec.build_system == "cmake"
    assert spec.cmake_args == ("-DFOO=1",)
    with pytest.raises(ValueError, match="artifacts"):
        replace(spec, artifacts={})
    with pytest.raises(ValueError, match="destination"):
        replace(spec, artifacts={"src": "../file"})
    with pytest.raises(ValueError, match="Conflicting artifact destinations"):
        replace(spec, artifacts={"package/.": ".", "extra": "bin/extra"})
    with pytest.raises(ValueError, match="build_system"):
        replace(spec, build_system=" ")


@pytest.mark.parametrize(
    "path",
    [
        pytest.param("", id="empty"),
        pytest.param("  ", id="blank"),
        pytest.param(".", id="root"),
        pytest.param("../file", id="parent"),
        pytest.param(r"a\..\file", id="windows-parent"),
        pytest.param("/file", id="absolute"),
        pytest.param("C:file", id="drive-relative"),
        pytest.param(r"\\server\share\file", id="unc"),
        pytest.param("a\nb", id="newline"),
        pytest.param("a\0b", id="nul"),
    ],
)
@pytest.mark.parametrize("side", ["source", "destination"])
def test_artifact_paths_must_stay_under_their_roots(
    project: dict[str, str], path: str, side: str
) -> None:
    artifacts = {path: "out"} if side == "source" else {"in": path}
    build = {"build_system": "cmake", "artifacts": artifacts}

    with pytest.raises(BlueprintValidationError) as error:
        Blueprint.from_mapping({"project": project, "build": build}, source_name="demo.toml")

    message = str(error.value)
    assert "demo.toml" in message
    assert f"artifact {side}" in message


@pytest.mark.parametrize(
    ("field", "value"),
    [
        pytest.param("name", " ", id="blank-name"),
        pytest.param("name", "bad/name", id="invalid-name"),
        pytest.param("name", "demo\n", id="newline-name"),
        pytest.param("title", "demo\n", id="newline-title"),
        pytest.param("description", "demo\n", id="newline-description"),
        pytest.param("min_tag", "demo\n", id="newline-min_tag"),
        pytest.param("name", 1, id="non-string-name"),
        pytest.param("source_url", " ", id="blank-url"),
        pytest.param("source_url", "repo\0name", id="nul-url"),
        pytest.param("source_ref", " ", id="blank-ref"),
        pytest.param("source_ref", "main\nother", id="multiline-ref"),
        pytest.param("source_ref", "main\r", id="trailing-cr"),
        pytest.param("source_ref", "\tmain", id="leading-tab"),
        pytest.param("source_ref", "a\0b", id="nul-ref"),
        pytest.param("source_ref", "main\x1b[0m", id="escape-ref"),
        pytest.param("source_ref", "main\x7f", id="delete-ref"),
        pytest.param("source_ref", "main\x9b0m", id="c1-ref"),
        pytest.param("source_ref", "a\u2028b", id="line-separator"),
        pytest.param("source_ref", "a\u2029b", id="paragraph-separator"),
        pytest.param("typo", 1, id="unknown-project-field"),
    ],
)
def test_invalid_project_identifies_field_and_manifest(
    project: dict[str, str], field: str, value: object
) -> None:
    data = {"project": {**project, field: value}}

    with pytest.raises(BlueprintValidationError, match=r"demo\.toml") as error:
        Blueprint.from_mapping(data, source_name="demo.toml")

    assert field in str(error.value)


@pytest.mark.parametrize(
    ("settings", "field"),
    [
        pytest.param(
            {"artifacts": {"a": "b"}, "cmake_args": ["x\n"]}, "cmake_args", id="newline-arg"
        ),
        pytest.param(
            {"artifacts": {"a": "b"}, "default_cflags": "\x1b"}, "default_cflags", id="escape-flags"
        ),
        pytest.param({}, "artifacts", id="missing-artifacts"),
        pytest.param({"artifacts": {}}, "artifacts", id="empty-artifacts"),
        pytest.param(
            {"artifacts": {"a": {"path": "../out", "optional": True}}},
            "artifact destination",
            id="optional-outside-root",
        ),
        pytest.param(
            {"artifacts": {"a": "out", "b": {"path": "OUT", "optional": True}}},
            "Duplicate artifact destination",
            id="optional-conflict",
        ),
        pytest.param(
            {"artifacts": {"a": {"path": "out", "optional": "false"}}},
            "optional",
            id="non-boolean-optional",
        ),
        pytest.param(
            {"artifacts": {"a": "b"}, "build_system": " "}, "build_system", id="blank-system"
        ),
        pytest.param(
            {"artifacts": {"a": "b"}, "cmake_args": [" "]}, "cmake_args", id="blank-argument"
        ),
        pytest.param(
            {"artifacts": {"a": "b"}, "commands": ["true"]}, "commands", id="removed-commands"
        ),
        pytest.param({"artifacts": {"a": "b"}, "pre_build": [" "]}, "pre_build", id="blank-pre"),
        pytest.param(
            {"artifacts": {"a": "b"}, "post_build": ["x\n"]}, "post_build", id="newline-post"
        ),
        pytest.param(
            {"artifacts": {"a": "b"}, "configure_args": [""]},
            "configure_args",
            id="empty-configure",
        ),
        pytest.param(
            {"artifacts": {"a": "b"}, "submodules": {"../x": "https://example.org/x"}},
            "submodules",
            id="outside-submodule",
        ),
        pytest.param(
            {"artifacts": {"a": "b"}, "repositories": {"../x": "https://example.org/x"}},
            "repositories",
            id="outside-dependency",
        ),
        pytest.param(
            {"artifacts": {"a": "b"}, "downloads": {"x": "file:///tmp/file"}},
            "downloads",
            id="local-download",
        ),
        pytest.param(
            {
                "artifacts": {"a": "b"},
                "repositories": {"sdk": "https://example.org/sdk.git"},
                "downloads": {"sdk": "https://example.org/sdk.tar"},
            },
            "repositories",
            id="duplicate-dependency",
        ),
        pytest.param({"artifacts": {"a": "b"}, "typo": 1}, "typo", id="unknown-build-field"),
    ],
)
def test_invalid_build_identifies_field_and_manifest(
    project: dict[str, str], settings: dict[str, object], field: str
) -> None:
    build = {"build_system": "cmake", **settings}

    with pytest.raises(BlueprintValidationError, match=r"demo\.toml") as error:
        Blueprint.from_mapping({"project": project, "build": build}, source_name="demo.toml")

    assert field in str(error.value)


def test_dependency_url_preserves_explicit_port(project: dict[str, str]) -> None:
    url = "https://[::1]:65535/sdk%20archive"
    build = {"build_system": "cmake", "artifacts": {"a": "b"}, "downloads": {"sdk": url}}

    blueprint = Blueprint.from_mapping({"project": project, "build": build})

    assert blueprint.build is not None
    assert blueprint.build.downloads == {"sdk": url}


@pytest.mark.parametrize(
    "host",
    [
        "example.org:bad",
        "example.org:65536",
        "bad host",
        "[bad",
        r"example.org\bad",
        "%ZZ",
        "exa|mple.org",
        "bad<host>",
    ],
)
def test_invalid_dependency_url_identifies_section(project: dict[str, str], host: str) -> None:
    build = {
        "build_system": "cmake",
        "artifacts": {"a": "b"},
        "downloads": {"sdk": f"https://{host}/sdk"},
    }
    with pytest.raises(BlueprintValidationError, match=r"build\.downloads"):
        Blueprint.from_mapping({"project": project, "build": build})


@pytest.mark.parametrize(
    ("first", "second"),
    [("repositories", "repositories"), ("downloads", "downloads"), ("repositories", "downloads")],
)
def test_dependency_names_share_a_case_insensitive_directory(
    project: dict[str, str], first: str, second: str
) -> None:
    inputs: dict[str, dict[str, str]] = {first: {"SDK": "https://example.org/a"}}
    inputs.setdefault(second, {})["sdk"] = "https://example.org/b"
    build = {"build_system": "make", "artifacts": {"a": "b"}, **inputs}

    with pytest.raises(BlueprintValidationError, match="sdk"):
        Blueprint.from_mapping({"project": project, "build": build})


@pytest.mark.parametrize(
    ("patches", "detail"),
    [
        pytest.param({"fix.patch": {"enabled": False}}, "patches", id="table-instead-of-array"),
        pytest.param([{"file": "x\n.patch"}], "file", id="control-file"),
        pytest.param([{"file": "x.patch", "title": "x\x1b"}], "title", id="control-title"),
        pytest.param([{"file": "x.patch", "author": "x\n"}], "author", id="control-author"),
        pytest.param([{"file": "x.patch", "version": 2}], "version", id="numeric-version"),
        pytest.param([{"file": "x.patch", "date": "x\x1b"}], "date", id="control-date"),
        pytest.param(
            [{"file": "x.patch", "description": "x\x1b"}], "description", id="control-description"
        ),
        pytest.param(
            [{"file": "x.patch", "applies_to": ["*\n"]}], "applies_to", id="control-applies_to"
        ),
        pytest.param([{"file": "../fix.patch"}], "file", id="parent"),
        pytest.param([{"file": r"dir\fix.patch"}], "file", id="windows-subdirectory"),
        pytest.param([{"file": "./fix.patch"}], "file", id="relative-path"),
        pytest.param([{"file": "fix.patch/"}], "file", id="trailing-slash"),
        pytest.param([{"file": " "}], "file", id="blank-filename"),
        pytest.param([{"file": "fix.txt"}], "file", id="wrong-suffix"),
        pytest.param([{"file": "fix.patch", "enabled": "false"}], "enabled", id="string-boolean"),
        pytest.param([{"file": "fix.patch", "applies_to": []}], "applies_to", id="no-patterns"),
        pytest.param([{"file": "fix.patch", "applies_to": [" "]}], "applies_to", id="blank-ref"),
        pytest.param([{"file": "fix.patch", "typo": 1}], "typo", id="unknown-patch-field"),
    ],
)
def test_invalid_patches_identify_field_and_manifest(
    project: dict[str, str], patches: object, detail: str
) -> None:
    with pytest.raises(BlueprintValidationError, match=r"demo\.toml") as error:
        Blueprint.from_mapping({"project": project, "patches": patches}, source_name="demo.toml")

    assert detail in str(error.value)


@pytest.mark.parametrize(
    "content",
    [
        pytest.param(b"[project", id="malformed-header"),
        pytest.param(b"\xff", id="invalid-utf8"),
        pytest.param(b"", id="missing-project"),
        pytest.param(b"patches = " + _DEEP_ARRAY.encode(), id="excessive-nesting"),
        pytest.param(
            b"project.name = " + b"1" * (sys.get_int_max_str_digits() + 1),
            id="oversized-integer",
        ),
    ],
)
def test_invalid_manifest_bytes_identify_the_source(content: bytes) -> None:
    with pytest.raises(BlueprintValidationError, match=r"broken\.toml"):
        load_blueprint_from_bytes(content, source_name="broken.toml")


@pytest.mark.parametrize(
    ("pattern", "ref", "expected"),
    [
        ("*", "", False),
        ("*", "  ", False),
        ("*", "main", True),
        ("v[1]", " v[1] ", True),
        ("qa/*", "QA/1", False),
        ("qa/?", "qa/1", True),
    ],
)
def test_patch_applicability(pattern: str, ref: str, expected: bool) -> None:
    patch = PatchSpec("a.patch", "A", "", False, (pattern,))
    assert is_patch_applicable(patch, ref) is expected
