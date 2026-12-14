"""Entry point for make test-affected."""

import os
import sys

from affected.command import run

if __name__ == "__main__":
    sys.exit(run(os.environ.get("BASE_REF", ""), cli=True))
