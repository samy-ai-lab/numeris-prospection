"""« python -m worker » : lance le PC de nuit en mode veille."""
import sys

from worker.run_nightly import main

if __name__ == "__main__":
    raise SystemExit(main(["--veille", *sys.argv[1:]]))
