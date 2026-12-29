"""Check a GitX preferences file without executing its checks."""

from __future__ import annotations

import argparse
import json
import re
import subprocess
from pathlib import Path


def unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Remove duplicate JSON keys")
    return result


def valid_branch(name: str) -> bool:
    return (
        not name.startswith("-")
        and not re.search(r"[\s\x00\ud800-\udfff]|@\{", name)
        and subprocess.run(
            ["git", "check-ref-format", "--branch", name],
            check=False,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=10,
        ).returncode
        == 0
    )


def validate(data: object) -> None:
    if not isinstance(data, dict):
        raise TypeError("Expected a JSON object")
    for field, value in data.items():
        if field == "draftPR":
            if not isinstance(value, bool):
                raise ValueError("draftPR requires true or false")
            continue
        if field == "prBase":
            if not isinstance(value, str) or not valid_branch(value):
                raise ValueError("prBase requires a literal Git branch name")
            continue
        if field not in ("branchPrefix", "checks", "commitScopes"):
            raise ValueError("Unknown field. Use only keys in gitx.schema.json")
        if field == "branchPrefix" and isinstance(value, str):
            value = [value]
        if (
            not isinstance(value, list)
            or not value
            or not all(isinstance(s, str) and s.strip() for s in value)
            or len(set(value)) != len(value)
        ):
            raise ValueError(f"{field} requires unique nonblank strings in a nonempty array")
        for s in value:
            if re.search(r"[\ud800-\udfff]", s):
                raise ValueError(f"{field} contains an unpaired Unicode surrogate")
            if field == "checks" and re.search(r"[\r\n\x00]", s):
                raise ValueError("Use single-line checks without NUL")
            if field == "commitScopes" and not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._/-]*", s):
                raise ValueError("Invalid commitScopes entry. Check the schema pattern")
            if field == "branchPrefix" and not (
                s.endswith("/") and valid_branch(s + "gitx-ws-example")
            ):
                raise ValueError("Use a valid branchPrefix ending in /")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file", type=Path)
    args = parser.parse_args()
    try:
        if args.file.is_symlink() or not args.file.is_file():
            raise ValueError("Supply a regular file without symlinks")
        validate(json.loads(args.file.read_text(encoding="utf-8"), object_pairs_hook=unique_object))
    except UnicodeError:
        parser.error("Use UTF-8 JSON with valid Unicode strings")
    except RecursionError:
        parser.error("Reduce JSON nesting to the flat preferences object")
    except OSError as error:
        parser.error(f"Check access to the preferences file and Git executable ({error.strerror})")
    except subprocess.TimeoutExpired:
        parser.error("Git branch validation timed out. Check local Git availability")
    except (TypeError, ValueError) as error:
        parser.error(str(error))
    print("Valid GitX preferences")


if __name__ == "__main__":
    main()
