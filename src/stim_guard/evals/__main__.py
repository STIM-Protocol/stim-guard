"""CLI entrypoint for `python -m stim_guard.evals`."""

import sys

from .stewardship_bench import main

if __name__ == "__main__":
    sys.exit(main())
