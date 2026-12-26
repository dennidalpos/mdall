import multiprocessing
import os
import sys

if __name__ == "__main__":
    # A windowed program has no console: give the libraries somewhere to write.
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w", encoding="utf-8")  # noqa: SIM115
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w", encoding="utf-8")  # noqa: SIM115
    multiprocessing.freeze_support()

    from mdall.gui.app import main

    main()
