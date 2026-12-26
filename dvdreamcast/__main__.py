"""`python -m dvdreamcast`: no arguments opens the window, anything else is the command line."""
import sys


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if argv:
        from dvdreamcast.cli import main as cli
        return cli(argv)
    try:
        from dvdreamcast.gui.app import main as gui
    except ImportError as e:
        print(f"The window cannot be opened ({e}).\nInstall PySide6, or use the command line: dvdreamcast --help",
              file=sys.stderr)
        return 1
    return gui()


if __name__ == "__main__":
    sys.exit(main())
