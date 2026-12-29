"""Check manifest patches against upstream Git refs."""

import asyncio
import os
import re
from dataclasses import replace
from pathlib import Path

import pytest

from gold_forge._process import open_process
from gold_forge.blueprint import Blueprint, PatchSpec, discover_blueprints, is_patch_applicable
from gold_forge.build import compatible_patches
from gold_forge.exceptions import GoldForgeError
from gold_forge.git import checkout_submodules, command_environment, list_tags

pytestmark = pytest.mark.patch

_GIT_TIMEOUT = 120
_DIRECTORY = os.getenv("GOLD_FORGE_PATCH_ROOT")
_ROOT = Path(_DIRECTORY).resolve() if _DIRECTORY else None

# Pytest collects this module even when -m excludes live checks. Report catalog
# failures in the catalog test so unrelated selections can still run.
_CATALOG_ERROR: GoldForgeError | None = None
try:
    _CATALOG = discover_blueprints(_ROOT) if _ROOT else {}
except GoldForgeError as exc:
    _CATALOG = {}
    _CATALOG_ERROR = exc


async def _check_patches(
    blueprint: Blueprint, tmp_path: Path, subtests: pytest.Subtests
) -> set[Path]:
    """Check even disabled patches since users can select them explicitly."""
    project = blueprint.project
    tags = await list_tags(project.source_url, project.min_tag)
    tags = [tag for tag in tags if project.is_valid_tag(tag)]
    candidates = dict.fromkeys([project.source_ref, *tags])
    matches: dict[str, list[PatchSpec]] = {}
    for patch in blueprint.patches:
        refs = [ref for ref in candidates if is_patch_applicable(patch, ref)]
        if not refs:
            with subtests.test(project=project.name, patch=patch.file):
                pytest.fail(f"No source_ref or tag matches applies_to={patch.applies_to}")
        for ref in refs:
            matches.setdefault(ref, []).append(patch)
    if not matches:
        return set()

    async with asyncio.timeout(_GIT_TIMEOUT):
        env = await command_environment()

    async def git(*args: str) -> bytes:
        remote = args[0] in {"fetch", "ls-remote"}
        async with (
            asyncio.timeout(_GIT_TIMEOUT),
            open_process(
                "git",
                "-c",
                "core.autocrlf=false",
                "-c",
                "core.longpaths=true",
                *args,
                cwd=tmp_path,
                env=env,
                merge_stderr=not remote,
            ) as proc,
        ):
            output, _ = await proc.communicate()
        if remote and proc.returncode:
            raise RuntimeError(f"git {args[0]} failed for patch test refs")
        assert proc.returncode == 0, output.decode(errors="replace")
        return output

    await git("init", "--quiet")
    source = project.source_ref
    targets = {f"refs/tags/{tag}": tag for tag in tags if tag in matches}
    refspecs = [f"{target}:{target}" for target in targets]
    source_tag = f"refs/tags/{source}"
    source_target = "refs/test/source"
    if source in matches:
        # A same-named tag can exist below min_tag
        branch = f"refs/heads/{source}"
        heads = await git("ls-remote", "--heads", "--", project.source_url, branch)
        if heads or source_tag not in targets:
            remote_ref = branch if heads else source
            refspecs.append(f"{remote_ref}:{source_target}")
            targets[source_target] = source
    try:
        await git("fetch", "--depth=1", "--no-tags", "--", project.source_url, *refspecs)
    except RuntimeError:
        if source_target not in targets or not re.fullmatch(r"[0-9a-fA-F]{4,64}", source):
            raise
        # Short hashes and servers refusing direct commit fetches require local history
        await git("fetch", "--tags", "--", project.source_url, "refs/heads/*:refs/remotes/origin/*")
        targets[source] = targets.pop(source_target)

    if source_tag in targets and source_target in targets:
        commits = await git("rev-parse", f"{source_tag}^{{commit}}", source_target)
        tag_commit, branch_commit = commits.splitlines()
        if tag_commit == branch_commit:
            del targets[source_target]

    checked: set[Path] = set()
    for target, ref in targets.items():
        await git("checkout", "--detach", target, "--")
        if blueprint.build and blueprint.build.submodules:
            async with asyncio.timeout(_GIT_TIMEOUT):
                await checkout_submodules(tmp_path, blueprint.build.submodules, env)
        version = blueprint
        if ref != source:
            version = replace(
                blueprint, project=replace(project, source_ref=ref, source_kind="tag")
            )
        with subtests.test(project=project.name, ref=ref, target=target):
            async with asyncio.timeout(_GIT_TIMEOUT):
                compatible = await compatible_patches(version, tmp_path)
            for patch in matches[ref]:
                if patch.applies_to != ("*",):
                    assert patch in compatible, f"{patch.file} does not apply to {ref}"
            selected = version.with_selected_patches(frozenset(compatible))
            checked.update(await asyncio.to_thread(selected.patch_paths))
        if blueprint.build and blueprint.build.submodules:
            # Checkout leaves removed submodules on disk where Git can still match patches
            await git("submodule", "deinit", "--all")
    return checked


def _declared_paths(blueprint: Blueprint) -> tuple[Path, ...]:
    """Include optional patches and patches restricted to other refs."""
    patches = tuple(replace(p, enabled=True, applies_to=("*",)) for p in blueprint.patches)
    return replace(blueprint, patches=patches).patch_paths()


def test_catalog_has_no_unlisted_patches() -> None:
    if _ROOT is None:
        pytest.skip("Set GOLD_FORGE_PATCH_ROOT to check upstream patches")
    if _CATALOG_ERROR is not None:
        raise _CATALOG_ERROR
    declared = {path for bp in _CATALOG.values() for path in _declared_paths(bp)}
    unlisted = set(_ROOT.rglob("*.patch")) - declared
    assert not unlisted, f"Patch files missing from manifests: {unlisted}"


@pytest.mark.parametrize(
    "blueprint",
    [pytest.param(bp, id=name) for name, bp in sorted(_CATALOG.items()) if bp.patches],
)
async def test_patches_have_compatible_upstream_versions(
    blueprint: Blueprint, tmp_path: Path, subtests: pytest.Subtests
) -> None:
    checked = await _check_patches(blueprint, tmp_path, subtests)
    unchecked = set(await asyncio.to_thread(_declared_paths, blueprint)) - checked
    assert not unchecked, f"Patch files without a successful git apply --check: {unchecked}"
