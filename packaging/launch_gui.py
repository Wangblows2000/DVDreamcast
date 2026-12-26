"""Entry of the packaged program: the window; with arguments, the command line."""
import io, os, sys

# A windowed Windows program has no console streams; anything printing to them would crash it.
for _n in ("stdin", "stdout", "stderr"):
    if getattr(sys, _n) is None:
        setattr(sys, _n, io.TextIOWrapper(open(os.devnull, "r+b"), encoding="utf-8"))

from dvdreamcast.__main__ import main

sys.exit(main())
