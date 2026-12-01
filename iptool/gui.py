"""IPLens window (tkinter): one tab per tool. Start with:  python ip_tool.py

Adding a tool later = write a ttk.Frame subclass with a `title` and add it to TOOLS.
"""

import ipaddress
import json
import queue
import threading
import tkinter as tk
import webbrowser
from tkinter import filedialog, messagebox, ttk

from . import APP_NAME, VERSION
from .core import TargetError, format_value, lookup, my_public_ip
from .mac import (MacError, analyze_mac, arp_table, describe_neighbours, looks_like_mac, random_mac,
                  search_vendor, update_db, vendor_db)

try:
    import sv_ttk  # optional Windows 11 look (same theme SwiftGet uses)
except ImportError:
    sv_ttk = None

BAD_WORDS = ("listed (", "proxy / vpn", "blacklisted", "cve")


def _is_url(text):
    return text.startswith(("http://", "https://"))


class SimpleReport:
    """Table-like results (ARP list, vendor search) in the same shape as the lookup reports."""

    def __init__(self, label, title, rows, data):
        self.label = label
        self.sections = {title: rows}
        self.sources = {}
        self.map_url = None
        self._data = data

    def to_json(self, indent=2):
        return json.dumps(self._data, indent=indent, ensure_ascii=False, default=str)


# --------------------------------------------------------------------------------------
# Shared widgets
# --------------------------------------------------------------------------------------
class ResultView(ttk.Frame):
    """Sections -> tree rows, with copy / open-link on double-click and a right-click menu."""

    def __init__(self, master, app):
        super().__init__(master)
        self.app = app
        self.report = None
        self.tree = ttk.Treeview(self, columns=("value",), selectmode="browse")
        self.tree.heading("#0", text="Field", anchor="w")
        self.tree.heading("value", text="Value", anchor="w")
        self.tree.column("#0", width=250, stretch=False)
        self.tree.column("value", width=600, stretch=True)
        sb = ttk.Scrollbar(self, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=sb.set)
        self.tree.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        self.tree.tag_configure("section", font=("Segoe UI", 10, "bold"))
        self.tree.tag_configure("bad", foreground="#c42b1c")
        self.tree.tag_configure("good", foreground="#0f7b0f")
        self.tree.tag_configure("link", foreground="#0067c0")
        self.tree.bind("<Double-1>", self._on_double)
        self.tree.bind("<Button-3>", self._on_right)
        self.tree.bind("<Control-c>", lambda e: self.copy_selected())

        self.menu = tk.Menu(self, tearoff=False)
        self.menu.add_command(label="Copy value", command=self.copy_selected)
        self.menu.add_command(label="Copy field + value", command=lambda: self.copy_selected(True))
        self.menu.add_command(label="Open link", command=self.open_selected)
        self.menu.add_command(label="Analyze this IP / MAC", command=self.analyze_selected)

    def show(self, report):
        self.report = report
        self.tree.delete(*self.tree.get_children())
        for title, values in report.sections.items():
            parent = self.tree.insert("", "end", text=title, open=True, tags=("section",))
            for label, value in values.items():
                text = format_value(value)
                low = text.lower()
                tags = ()
                if _is_url(text):
                    tags = ("link",)
                elif (label == "Risk signals" and low != "none found") or any(w in low for w in BAD_WORDS) \
                        or (label.startswith(("Proxy", "Hosting")) and low == "yes"):
                    tags = ("bad",)
                elif low == "clean" or low.startswith("clean on") or low == "none found":
                    tags = ("good",)
                self.tree.insert(parent, "end", text=label, values=(text.replace("\n", " "),), tags=tags)

    def selected(self):
        sel = self.tree.selection()
        if not sel:
            return None, None
        item = self.tree.item(sel[0])
        vals = item.get("values") or ("",)
        return str(item.get("text")), str(vals[0])

    def _on_double(self, event):
        _label, value = self.selected()
        if value and _is_url(value):
            webbrowser.open(value)
        elif value:
            self.copy_selected()

    def _on_right(self, event):
        row = self.tree.identify_row(event.y)
        if row:
            self.tree.selection_set(row)
            self.menu.tk_popup(event.x_root, event.y_root)

    def copy_selected(self, with_label=False):
        label, value = self.selected()
        if value:
            self.app.clip(f"{label}: {value}" if with_label else value)
            self.app.status.set(f"Copied: {value[:80]}")

    def open_selected(self):
        _, value = self.selected()
        if value and _is_url(value):
            webbrowser.open(value)

    def analyze_selected(self):
        """Look up an IP or MAC found in the selected row (e.g. from the ARP list)."""
        label, value = self.selected()
        words = [label or ""] + (value or "").split()
        for text in words:
            if looks_like_mac(text):
                self.app.open_mac(text)
                return
        for text in words:
            try:
                ipaddress.ip_address(text)
            except ValueError:
                continue
            self.app.open_ip(text)
            return
        self.app.status.set("No IP or MAC address in this row.")


# --------------------------------------------------------------------------------------
# Tools (one tab each)
# --------------------------------------------------------------------------------------
class ToolTab(ttk.Frame):
    title = "Tool"
    label = "Input:"
    button = "Go"
    examples = ""

    def __init__(self, master, app):
        super().__init__(master, padding=(0, 8, 0, 0))
        self.app = app
        self.history = []
        top = ttk.Frame(self)
        top.pack(fill="x")
        ttk.Label(top, text=self.label).pack(side="left")
        self.query = tk.StringVar()
        self.entry = ttk.Combobox(top, textvariable=self.query, values=self.history)
        self.entry.pack(side="left", fill="x", expand=True, padx=8)
        self.entry.bind("<Return>", lambda e: self.start())
        self.entry.bind("<<ComboboxSelected>>", lambda e: self.start())
        go = ttk.Button(top, text=self.button, command=self.start)
        go.pack(side="left")
        if sv_ttk is not None:
            go.configure(style="Accent.TButton")
        self.top = top
        self.opts = ttk.Frame(self, padding=(0, 6))
        self.opts.pack(fill="x")
        self.build_options()
        if self.examples:
            ttk.Label(self, text=self.examples, foreground="#888").pack(anchor="w", pady=(0, 6))
        self.view = ResultView(self, app)
        self.view.pack(fill="both", expand=True)

    def build_options(self):
        pass

    def focus(self):
        self.entry.focus_set()

    def remember(self, text):
        self.query.set(text)
        if text in self.history:
            self.history.remove(text)
        self.history.insert(0, text)
        del self.history[20:]
        self.entry.configure(values=self.history)

    def start(self, text=None):
        raise NotImplementedError


class IPTab(ToolTab):
    title = "  IP Lookup  "
    label = "IP / domain:"
    button = "Lookup"
    examples = "Examples: 8.8.8.8 · 2606:4700::1111 · google.com · 192.168.0.0/24 · https://example.com/page"

    def build_options(self):
        ttk.Button(self.top, text="My IP", command=self.lookup_me).pack(side="left", padx=(6, 0))
        self.do_blacklist = tk.BooleanVar(value=True)
        self.online = tk.BooleanVar(value=True)
        ttk.Checkbutton(self.opts, text="Blacklist check", variable=self.do_blacklist).pack(side="left")
        ttk.Checkbutton(self.opts, text="Online lookups", variable=self.online).pack(side="left", padx=12)

    def start(self, text=None):
        text = (text or self.query.get()).strip()
        if not text:
            self.app.status.set("Please type an IP address or a domain first.")
            return
        if looks_like_mac(text):                     # a MAC typed here: hand it to the MAC tool
            self.app.open_mac(text)
            return
        self.remember(text)
        online, dnsbl = self.online.get(), self.do_blacklist.get()
        self.app.run(f"Looking up {text} …",
                     lambda say: lookup(text, online=online, dnsbl=dnsbl, progress=say), self.done)

    def lookup_me(self):
        self.app.run("Finding your public IP …", lambda say: my_public_ip(), self.start)

    def done(self, report):
        self.view.show(report)
        failed = [n for n, v in report.sources.items() if v != "ok"]
        msg = f"Done: {report.ip}"
        if failed:
            msg += f"   (not answered: {', '.join(failed)})"
        self.app.status.set(msg)


class MacTab(ToolTab):
    title = "  MAC Analyzer  "
    label = "MAC / company:"
    button = "Analyze"
    examples = "Examples: 3C:22:FB:12:34:56 · 3c-22-fb-12-34-56 · 3c22.fb12.3456 · B8:27:EB · Raspberry Pi"

    def build_options(self):
        self.online = tk.BooleanVar(value=True)
        ttk.Checkbutton(self.opts, text="Online vendor lookup", variable=self.online).pack(side="left")
        ttk.Button(self.opts, text="My network (ARP)", command=self.show_arp).pack(side="left", padx=(12, 0))
        ttk.Button(self.opts, text="Random MAC", command=self.random).pack(side="left", padx=(6, 0))
        ttk.Button(self.opts, text="Update vendor database", command=self.update).pack(side="left", padx=(6, 0))
        self.db_label = ttk.Label(self.opts, foreground="#888")
        self.db_label.pack(side="left", padx=10)
        self._show_db()

    def _show_db(self):
        db = vendor_db()
        self.db_label.configure(text=f"Database: {len(db):,} vendors ({db.date})" if db else "No vendor database")

    def start(self, text=None):
        text = (text or self.query.get()).strip()
        if not text:
            self.app.status.set("Type a MAC address, or a company name to list its prefixes.")
            return
        self.remember(text)
        online = self.online.get()

        def work(say):
            try:
                return analyze_mac(text, online=online)
            except MacError:
                if looks_like_mac(text) or any(c in text for c in ":-."):
                    raise
                found = search_vendor(text)
                if not found:
                    raise MacError(f"\"{text}\" is not a MAC address, and no company with that name "
                                   "is in the vendor database.") from None
                more = " (first 500)" if len(found) >= 500 else ""
                return SimpleReport(f"{len(found)} prefixes", f"Prefixes registered to \"{text}\"{more}",
                                    {p: f"{n} ({c})" if c else n for p, n, c in found},
                                    [dict(zip(("prefix", "organization", "country"), r)) for r in found])

        self.app.run(f"Analyzing {text} …", work, self.done)

    def done(self, report):
        self.view.show(report)
        self.app.status.set(f"Done: {report.label}")

    def show_arp(self):
        def work(say):
            rows = describe_neighbours(arp_table())
            return SimpleReport(
                f"{len(rows)} devices", f"Network devices ({len(rows)})",
                {ip: f"{mac}   {what}" + (f"   [{dev}]" if dev else "") for ip, mac, what, dev in rows}
                or {"(empty)": "No devices seen yet - open a website or ping your router, then try again"},
                [dict(zip(("ip", "mac", "vendor", "interface"), r)) for r in rows])

        self.app.run("Reading the ARP table …", work, self._arp_done)

    def _arp_done(self, report):
        self.view.show(report)
        self.app.status.set(f"{report.label} found. Right-click a row ▸ Analyze this IP / MAC.")

    def random(self):
        mac = random_mac().fmt()
        self.app.clip(mac)
        self.start(mac)
        self.app.status.set(f"Random MAC {mac} copied (locally administered unicast).")

    def update(self):
        if not messagebox.askyesno(APP_NAME, "Download the newest vendor list from IEEE (about 10 MB)?",
                                   parent=self):
            return
        self.app.run("Updating the vendor database …", lambda say: update_db(progress=say), self._updated)

    def _updated(self, summary):
        self._show_db()
        self.app.status.set(summary)
        messagebox.showinfo(APP_NAME, summary, parent=self)


TOOLS = [IPTab, MacTab]


# --------------------------------------------------------------------------------------
# Main window
# --------------------------------------------------------------------------------------
class App:
    def __init__(self, root, initial=None):
        self.root = root
        self.busy = False
        self.events = queue.Queue()
        root.title(f"{APP_NAME} {VERSION} - network toolkit")
        root.geometry("960x700")
        root.minsize(680, 440)
        if sv_ttk is not None:
            sv_ttk.set_theme("light")

        self.notebook = ttk.Notebook(root)
        self.notebook.pack(fill="both", expand=True, padx=12, pady=(12, 0))
        self.tabs = [cls(self.notebook, self) for cls in TOOLS]
        for tab in self.tabs:
            self.notebook.add(tab, text=tab.title)
        self.ip_tab, self.mac_tab = self.tabs[0], self.tabs[1]
        self.notebook.bind("<<NotebookTabChanged>>", lambda e: self.current().focus())

        bottom = ttk.Frame(root, padding=12)
        bottom.pack(fill="x")
        self.status = tk.StringVar(value="Type an IP address, domain or MAC address and press Enter.")
        ttk.Label(bottom, textvariable=self.status).pack(side="left", fill="x", expand=True)
        self.progress = ttk.Progressbar(bottom, mode="indeterminate", length=120)
        self._buttons = []
        for text, cmd in (("Save…", self.save), ("Copy JSON", self.copy_json),
                          ("Copy all", self.copy_all), ("Open map", self.open_map)):
            btn = ttk.Button(bottom, text=text, command=cmd)
            btn.pack(side="right", padx=(6, 0))
            self._buttons.append(btn)
        if sv_ttk is not None:
            ttk.Button(bottom, text="☾", width=3, command=self.toggle_theme).pack(side="right", padx=(6, 0))

        root.after(100, self._poll)
        if initial:
            root.after(200, lambda: self.open_mac(initial) if looks_like_mac(initial) else self.open_ip(initial))
        else:
            self.ip_tab.focus()

    # ---- helpers used by the tools ---------------------------------------------------------
    def current(self):
        return self.tabs[self.notebook.index(self.notebook.select())]

    def open_ip(self, text):
        self.notebook.select(self.ip_tab)
        self.ip_tab.start(text)

    def open_mac(self, text):
        self.notebook.select(self.mac_tab)
        self.mac_tab.start(text)

    def clip(self, text):
        self.root.clipboard_clear()
        self.root.clipboard_append(text)

    def toggle_theme(self):
        if sv_ttk is not None:
            sv_ttk.set_theme("dark" if sv_ttk.get_theme() == "light" else "light")

    def run(self, busy_text, work, on_done):
        """Run work(progress) in a thread; on_done(result) runs back in the UI thread."""
        if self.busy:
            return
        self._set_busy(True, busy_text)

        def thread():
            try:
                result = work(lambda m: self.events.put(("status", m, None)))
                self.events.put(("done", result, on_done))
            except (TargetError, MacError, RuntimeError) as e:
                self.events.put(("error", str(e), None))
            except Exception as e:  # noqa: BLE001 - show anything unexpected instead of hanging
                self.events.put(("error", f"Unexpected error: {e}", None))

        threading.Thread(target=thread, daemon=True).start()

    def _set_busy(self, busy, text=None):
        self.busy = busy
        if busy:
            self.progress.pack(side="left", padx=8, before=self._buttons[0])
            self.progress.start(12)
        else:
            self.progress.stop()
            self.progress.pack_forget()
        if text:
            self.status.set(text)

    def _poll(self):
        try:
            while True:
                kind, value, callback = self.events.get_nowait()
                if kind == "status":
                    self.status.set(f"… {value}")
                elif kind == "error":
                    self._set_busy(False, value)
                    messagebox.showerror(APP_NAME, value, parent=self.root)
                elif kind == "done":
                    self._set_busy(False)
                    callback(value)
        except queue.Empty:
            pass
        self.root.after(100, self._poll)

    # ---- bottom buttons act on the current tab -------------------------------------------
    def _report(self):
        return self.current().view.report

    def _text(self, report):
        from .cli import render_text
        return render_text(report)

    def copy_all(self):
        rep = self._report()
        if rep:
            self.clip(self._text(rep))
            self.status.set("Copied all details as text.")

    def copy_json(self):
        rep = self._report()
        if rep:
            self.clip(rep.to_json())
            self.status.set("Copied all details as JSON.")

    def open_map(self):
        rep = self._report()
        if rep and rep.map_url:
            webbrowser.open(rep.map_url)
        else:
            self.status.set("No location for this result.")

    def save(self):
        rep = self._report()
        if not rep:
            return
        name = "".join(c if c.isalnum() else "-" for c in str(getattr(rep, "ip", None) or rep.label))
        path = filedialog.asksaveasfilename(
            parent=self.root, initialfile=f"{name}.txt", defaultextension=".txt",
            filetypes=[("Text", "*.txt"), ("JSON", "*.json")])
        if not path:
            return
        data = rep.to_json() if path.lower().endswith(".json") else self._text(rep)
        with open(path, "w", encoding="utf-8") as f:
            f.write(data + "\n")
        self.status.set(f"Saved {path}")


def run(initial=None):
    root = tk.Tk()
    App(root, initial)
    root.mainloop()
    return 0


if __name__ == "__main__":
    run()
