"""Entry point of the console program (Windows needs a separate one to have a console)."""
import sys
from dvdreamcast.cli import main

sys.exit(main(sys.argv[1:] or ["--help"]))
