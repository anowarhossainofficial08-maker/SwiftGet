"""python -m iptool  [IP | domain | CIDR ...]"""

import sys

from .cli import main

if __name__ == "__main__":
    sys.exit(main())
