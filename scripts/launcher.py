"""Build the Gold Forge console executable with Nuitka."""

# nuitka-project: --mode=standalone
# nuitka-project: --output-dir=build
# nuitka-project: --output-filename=gold-forge
# nuitka-project-if: {OS} == "Windows":
#    nuitka-project: --msvc=latest
#    nuitka-project: --windows-icon-from-ico={MAIN_DIRECTORY}/logo.ico
# nuitka-project: --include-package-data=gold_forge
# nuitka-project: --include-package=textual
# nuitka-project: --include-package-data=textual
# nuitka-project: --include-distribution-metadata=textual

from gold_forge.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
