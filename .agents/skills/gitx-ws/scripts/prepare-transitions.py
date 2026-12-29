"""Prepare and verify index patches in a new private directory outside the worktree."""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import tempfile
from pathlib import Path


def git(*args: str, index: Path | None = None) -> bytes:
    env = os.environ.copy()
    if index:
        env["GIT_INDEX_FILE"] = str(index)
    result = subprocess.run(
        ["git", *args],
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        check=False,
        timeout=120,
    )
    if result.returncode:
        raise ValueError(
            f"git {args[0]} failed ({result.returncode}). Check trees, repository access and patch compatibility"
        )
    return result.stdout.rstrip(b"\r\n")


def prepare(trees: tuple[str, str, str], directory: Path) -> None:
    root = Path(os.fsdecode(git("rev-parse", "--show-toplevel"))).resolve()
    if root != Path.cwd().resolve() or root == directory or root in directory.parents:
        raise ValueError("Run from the worktree root and choose a new directory outside it")
    algorithm = git("rev-parse", "--show-object-format")
    lengths = {b"sha1": 40, b"sha256": 64}
    if algorithm not in lengths:
        raise ValueError("Expected a SHA-1 or SHA-256 repository")
    for tree in trees:
        if (
            len(tree) != lengths[algorithm]
            or not re.fullmatch(r"[0-9a-f]+", tree)
            or git("cat-file", "-t", tree) != b"tree"
        ):
            raise ValueError("Supply full tree IDs from git write-tree")
    directory.mkdir(mode=0o700)
    with tempfile.TemporaryDirectory(dir=directory) as scratch:
        index = Path(scratch) / "index"
        original, candidate, restored = trees
        git("read-tree", original, index=index)
        for name, before, after in (
            ("candidate", original, candidate),
            ("restore", candidate, restored),
        ):
            patch = directory / (name + ".patch")
            git(
                "diff",
                "--binary",
                "--full-index",
                "--no-ext-diff",
                "--no-textconv",
                "--no-renames",
                "--ignore-submodules=none",
                "--no-color",
                "--src-prefix=a/",
                "--dst-prefix=b/",
                "--output=" + str(patch),
                before,
                after,
                "--",
                index=index,
            )
            if patch.stat().st_size:
                git("apply", "--cached", "--whitespace=nowarn", str(patch), index=index)
            if git("write-tree", index=index) != after.encode():
                raise ValueError(f"{name} patch produced the wrong tree. Rebuild the candidate")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "trees",
        nargs=3,
        metavar="TREE",
        help="original, candidate and restored tree IDs in order",
    )
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    try:
        original, candidate, restored = args.trees
        if args.directory.is_symlink():
            parser.error("Choose a new directory without a symbolic link")
        prepare((original, candidate, restored), args.directory.resolve())
    except subprocess.TimeoutExpired:
        parser.error(
            "Git exceeded 120 seconds. Discard incomplete patches and retry in a new directory"
        )
    except FileExistsError:
        parser.error("Choose a new output directory. Preserve existing patches")
    except (ValueError, OSError) as error:
        parser.error(f"{error}. Discard any incomplete patches and retry in a new directory")
    print("Verified candidate.patch and restore.patch. Real index unchanged.")


if __name__ == "__main__":
    main()
