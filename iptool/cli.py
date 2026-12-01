"""Command line:  python -m iptool 8.8.8.8 [more ...]  (no arguments opens the window)."""

import argparse
import os
import sys

from . import APP_NAME, VERSION
from .core import DEFAULT_TIMEOUT, TargetError, format_value, lookup, my_public_ip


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
        epilog="Examples:  iptool 8.8.8.8   iptool google.com   iptool 192.168.1.10/24   iptool --me",
    )
    p.add_argument("targets", nargs="*", help="IP address, CIDR (1.2.3.0/24), domain or URL")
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
        report = lookup(target, online=not args.offline, dnsbl=not args.no_blacklist, timeout=args.timeout)
    except TargetError as e:
        print(f"error: {e}", file=sys.stderr)
        return None
    if not args.json:
        color = not args.no_color and out.isatty() and "NO_COLOR" not in os.environ
        print(render_text(report, color=color), file=out)
        print(file=out)
    return report


def main(argv=None):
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
    if hasattr(out, "reconfigure"):
        try:
            out.reconfigure(encoding="utf-8", errors="replace")
        except (ValueError, OSError):
            pass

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
        import json
        data = [r.to_dict() for r in reports]
        print(json.dumps(data[0] if len(data) == 1 else data, indent=2, ensure_ascii=False, default=str))
    return 1 if failed and not reports else 0
