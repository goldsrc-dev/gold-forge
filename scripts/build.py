"""Build a Windows executable locally or a Linux executable with Docker."""

import argparse
import subprocess
import sys
from pathlib import Path


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("target", choices=("windows", "linux"))
    parser.add_argument("mode", choices=("standalone", "onefile"), nargs="?", default="standalone")
    args = parser.parse_args()
    output_dir = f"build/{args.target}/{args.mode}"

    if args.target == "linux":
        command = [
            "docker",
            "build",
            "--platform=linux/amd64",
            "--file=docker/nuitka.Dockerfile",
            f"--target={args.mode}",
            f"--output={output_dir}",
            ".",
        ]
    else:
        if sys.platform != "win32":
            parser.error("Windows builds require a Windows host")
        command = [
            "uv",
            "run",
            "--locked",
            "--no-dev",
            "--group",
            "build",
            "python",
            "-m",
            "nuitka",
            f"--mode={args.mode}",
            f"--output-dir={output_dir}",
            "scripts/launcher.py",
        ]

    root = Path(__file__).resolve().parents[1]
    try:
        return subprocess.run(command, cwd=root).returncode  # noqa: S603 - fixed choices
    except FileNotFoundError:
        parser.error(f"{command[0]} is required on PATH")


if __name__ == "__main__":
    raise SystemExit(main())
