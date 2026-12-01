"""Entry point for `python ip_tool.py ...` and for building IPLens.exe with PyInstaller."""

import sys

from iptool.cli import main

if __name__ == "__main__":
    sys.exit(main())
