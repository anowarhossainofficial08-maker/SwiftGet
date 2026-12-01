"""Build iptool/data/oui.tsv.gz (the offline MAC vendor database bundled with IPLens).

    python tools/build_oui_db.py --download          # fresh lists from standards-oui.ieee.org
    python tools/build_oui_db.py oui.txt iab.txt ...  # from IEEE registry text files you have

The input is the IEEE registry text layout (oui.txt / mam.txt / oui36.txt / iab.txt).
"""

import argparse
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from iptool import mac  # noqa: E402


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("files", nargs="*", help="IEEE registry .txt files")
    p.add_argument("--download", action="store_true", help="download the lists from IEEE")
    p.add_argument("--source", default="IEEE registry", help="text stored in the header")
    p.add_argument("--date", help="date stored in the header (default: today)")
    p.add_argument("-o", "--output", default=mac.BUNDLED_DB)
    args = p.parse_args()

    rows = []
    if args.download:
        for kind, urls in mac.IEEE_SOURCES:
            for url in urls:
                try:
                    part = mac.parse_ieee_txt(mac.http_text(url))
                except RuntimeError as e:
                    print(f"{kind}: {url}: {e}", file=sys.stderr)
                    continue
                print(f"{kind}: {len(part):,} entries from {url}")
                rows.extend(part)
                break
    for path in args.files:
        with open(path, encoding="utf-8", errors="replace") as f:
            part = mac.parse_ieee_txt(f.read())
        print(f"{path}: {len(part):,} entries")
        rows.extend(part)
    if not rows:
        p.error("nothing to write - give files or --download")
    count = mac.write_db(rows, args.output, source=args.source, date=args.date)
    print(f"wrote {count:,} entries to {args.output} ({os.path.getsize(args.output):,} bytes)")


if __name__ == "__main__":
    main()
