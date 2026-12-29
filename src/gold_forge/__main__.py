"""Execute the command-line interface via `python -m gold_forge`."""

import sys

from .cli import main

if __name__ == "__main__":
    sys.exit(main())
