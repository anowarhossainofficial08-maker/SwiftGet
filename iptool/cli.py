"""Command line:  python -m iptool 8.8.8.8 [more ...]  (no arguments opens the window)."""

import argparse
import json
import os
import sys

from . import APP_NAME, VERSION
from .core import DEFAULT_TIMEOUT, TargetError, format_value, lookup, my_public_ip
from .mac import (MacError, analyze_mac, arp_table, describe_neighbours, looks_like_mac, random_mac,
                  search_vendor, update_db, vendor_db)


class Colors:
    def __init__(self, enabled):
        if enabled and sys.platform.startswith("win"):
            os.system("")  # turns on ANSI colours in the Windows console
        on = enabled
        self.title = "\033[1;36m" if on else ""
        self.label = "\033[2m" if on else ""
        self.bad = "\033[1;31m" if on else ""
        self.good = "\033[32m" if on else ""
        self.bold = "\033[1m" if on else ""
        self.reset = "\033[0m" if on else ""


def _value_color(c, label, text):
    low = text.lower()
    if label in ("Risk signals",) and low != "none found":
        return c.bad
    if low.startswith("listed") or (label.startswith(("Proxy", "Hosting")) and low == "yes"):
        return c.bad
    if low in ("clean",) or low.startswith("clean on"):
        return c.good
    if low.startswith("error"):
        return c.label
    return ""


def render_text(report, color=False):
    c = Colors(color)
    lines = []
    width = max((len(k) for sec in report.sections.values() for k in sec), default=10) + 2
    for title, values in report.sections.items():
        lines.append("")
        lines.append(f"{c.title}== {title} {'=' * max(3, 60 - len(title))}{c.reset}")
        for label, value in values.items():
            text = format_value(value)
            col = _value_color(c, label, text)
            pad = " " * (width - len(label))
            body = text.replace("\n", "\n" + " " * (width + 2))
            lines.append(f"  {c.label}{label}{c.reset}{pad}{col}{body}{c.reset if col else ''}")
    return "\n".join(lines).lstrip("\n")


def build_parser():
    p = argparse.ArgumentParser(
        prog="iptool",
        description=f"{APP_NAME} {VERSION} - complete details about any IP address or domain.",
        epilog="Examples:  iptool 8.8.8.8   iptool google.com   iptool 192.168.1.10/24   iptool --me\n"
               "           iptool B8:27:EB:12:34:56   iptool mac --help  (MAC address tools)",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p.add_argument("targets", nargs="*", help="IP address, CIDR (1.2.3.0/24), domain, URL or MAC address")
    p.add_argument("--me", action="store_true", help="look up your own public IP")
    p.add_argument("-j", "--json", action="store_true", help="print JSON instead of text")
    p.add_argument("--offline", action="store_true", help="only the offline analysis, no Internet")
    p.add_argument("--no-blacklist", action="store_true", help="skip the DNS blacklist checks")
    p.add_argument("-t", "--timeout", type=float, default=DEFAULT_TIMEOUT, help="seconds per service")
    p.add_argument("--no-color", action="store_true", help="plain text output")
    p.add_argument("--gui", action="store_true", help="open the window")
    p.add_argument("-i", "--interactive", action="store_true", help="keep asking for addresses")
    p.add_argument("--version", action="version", version=f"{APP_NAME} {VERSION}")
    return p


def _one(target, args, out):
    try:
        if looks_like_mac(target):
            report = analyze_mac(target, online=not args.offline, timeout=args.timeout)
        else:
            report = lookup(target, online=not args.offline, dnsbl=not args.no_blacklist, timeout=args.timeout)
    except (TargetError, MacError) as e:
        print(f"error: {e}", file=sys.stderr)
        return None
    if not args.json:
        color = not args.no_color and out.isatty() and "NO_COLOR" not in os.environ
        print(render_text(report, color=color), file=out)
        print(file=out)
    return report


def _utf8(out):
    if hasattr(out, "reconfigure"):
        try:
            out.reconfigure(encoding="utf-8", errors="replace")
        except (ValueError, OSError):
            pass


def _table(rows, headers, out):
    widths = [max(len(str(x)) for x in col) for col in zip(headers, *rows)]
    line = "  ".join("{:<%d}" % w for w in widths)
    print(line.format(*headers), file=out)
    print(line.format(*("-" * w for w in widths)), file=out)
    for r in rows:
        print(line.format(*(str(x) for x in r)), file=out)


def mac_main(argv):
    p = argparse.ArgumentParser(
        prog="iptool mac",
        description="MAC address analyzer: vendor, type, formats, special addresses, IPv6 EUI-64.",
        epilog="Examples:  iptool mac 3C:22:FB:12:34:56   iptool mac apple   iptool mac --arp\n"
               "           iptool mac --random 5   iptool mac --update-db",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p.add_argument("items", nargs="*", help="MAC address (any format), OUI prefix, or a company name to search")
    p.add_argument("--arp", action="store_true", help="list devices in this computer's ARP table (your LAN)")
    p.add_argument("--random", type=int, nargs="?", const=1, metavar="N", help="generate N random MACs")
    p.add_argument("--prefix", help="with --random: keep this vendor prefix (e.g. 00:1A:2B)")
    p.add_argument("--update-db", action="store_true", help="download the newest IEEE vendor list")
    p.add_argument("-j", "--json", action="store_true", help="print JSON")
    p.add_argument("--offline", action="store_true", help="never use the online vendor API")
    p.add_argument("-t", "--timeout", type=float, default=DEFAULT_TIMEOUT)
    p.add_argument("--no-color", action="store_true")
    args = p.parse_args(argv)
    out = sys.stdout
    _utf8(out)
    color = not args.no_color and out.isatty() and "NO_COLOR" not in os.environ
    status = 0

    if args.update_db:
        try:
            print(update_db(progress=lambda m: print(m, file=sys.stderr)), file=out)
        except RuntimeError as e:
            print(f"error: {e}", file=sys.stderr)
            status = 1
    if args.random:
        try:
            for _ in range(max(1, args.random)):
                print(random_mac(args.prefix).fmt(), file=out)
        except MacError as e:
            print(f"error: {e}", file=sys.stderr)
            return 1
    if args.arp:
        try:
            rows = describe_neighbours(arp_table())
        except RuntimeError as e:
            print(f"error: {e}", file=sys.stderr)
            return 1
        if args.json:
            print(json.dumps([dict(zip(("ip", "mac", "vendor", "interface"), r)) for r in rows], indent=2,
                             ensure_ascii=False), file=out)
        elif rows:
            _table(rows, ("IP address", "MAC address", "Vendor / kind", "Interface"), out)
        else:
            print("The ARP table is empty (no devices seen yet).", file=out)

    reports = []
    for item in args.items:
        try:
            reports.append(analyze_mac(item, online=not args.offline, timeout=args.timeout))
        except MacError as e:
            found = search_vendor(item) if not looks_like_mac(item) else []
            if not found:
                print(f"error: {e}" if looks_like_mac(item) or any(c in item for c in ":-.") else
                      f"error: no MAC address and no company named \"{item}\"", file=sys.stderr)
                status = 1
                continue
            if args.json:
                print(json.dumps([dict(zip(("prefix", "organization", "country"), r)) for r in found],
                                 indent=2, ensure_ascii=False), file=out)
            else:
                print(f"{len(found)} prefix(es) registered to \"{item}\""
                      + (" (first 500)" if len(found) >= 500 else "") + ":", file=out)
                _table(found, ("Prefix", "Organization", "Country"), out)
    for r in reports:
        if not args.json:
            print(render_text(r, color=color), file=out)
            print(file=out)
    if args.json and reports:
        data = [r.to_dict() for r in reports]
        print(json.dumps(data[0] if len(data) == 1 else data, indent=2, ensure_ascii=False, default=str), file=out)
    if not (args.items or args.arp or args.random or args.update_db):
        db = vendor_db()
        p.print_help()
        print(f"\nVendor database: {len(db):,} entries, {db.date} ({db.path})" if db else "\nNo vendor database.")
    return status


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0].lower() == "mac" and sys.stdout is not None:
        return mac_main(argv[1:])
    args = build_parser().parse_args(argv)
    no_console = sys.stdout is None  # windowed .exe: nowhere to print, always open the window
    if no_console or args.gui or (not args.targets and not args.me and not args.interactive):
        try:
            from .gui import run as run_gui
        except ImportError:  # no tkinter: fall back to asking in the console
            args.interactive = True
        else:
            return run_gui(args.targets[0] if args.targets else None)

    targets = list(args.targets)
    if args.me:
        try:
            targets.insert(0, my_public_ip(args.timeout))
        except RuntimeError as e:
            print(f"error: {e}", file=sys.stderr)
            return 1

    out = sys.stdout
    _utf8(out)

    reports, failed = [], 0
    for t in targets:
        r = _one(t, args, out)
        failed += r is None
        if r is not None:
            reports.append(r)

    if args.interactive:
        print(f"{APP_NAME} {VERSION} - type an IP address or domain (empty line or 'q' to quit)")
        while True:
            try:
                t = input("IP> ").strip()
            except (EOFError, KeyboardInterrupt):
                print()
                break
            if t.lower() in ("", "q", "quit", "exit"):
                break
            if t.lower() in ("me", "my", "myip"):
                try:
                    t = my_public_ip(args.timeout)
                except RuntimeError as e:
                    print(f"error: {e}", file=sys.stderr)
                    continue
            r = _one(t, args, out)
            if r is not None:
                reports.append(r)

    if args.json:
        data = [r.to_dict() for r in reports]
        print(json.dumps(data[0] if len(data) == 1 else data, indent=2, ensure_ascii=False, default=str))
    return 1 if failed and not reports else 0
