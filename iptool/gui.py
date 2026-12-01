"""IPLens window (tkinter). Start with:  python -m iptool   or   python ip_tool.py"""

import queue
import threading
import tkinter as tk
import webbrowser
from tkinter import filedialog, messagebox, ttk

from . import APP_NAME
from .core import TargetError, format_value, lookup, my_public_ip

try:
    import sv_ttk  # optional Windows 11 look (same theme SwiftGet uses)
except ImportError:
    sv_ttk = None

BAD_WORDS = ("listed (", "proxy / vpn", "blacklisted", "cve")


def _is_url(text):
    return text.startswith(("http://", "https://"))


class IPLensApp:
    def __init__(self, root, initial=None):
        self.root = root
        self.report = None
        self.busy = False
        self.history = []
        self.events = queue.Queue()

        root.title(f"{APP_NAME} - IP address lookup")
        root.geometry("900x680")
        root.minsize(620, 420)
        if sv_ttk is not None:
            sv_ttk.set_theme("light")

        self._build()
        root.after(100, self._poll)
        if initial:
            self.query.set(initial)
            root.after(200, self.start_lookup)
        else:
            self.entry.focus_set()

    # ---- layout --------------------------------------------------------------------------
    def _build(self):
        root = self.root
        top = ttk.Frame(root, padding=(12, 12, 12, 6))
        top.pack(fill="x")
        ttk.Label(top, text="IP / domain:").pack(side="left")
        self.query = tk.StringVar()
        self.entry = ttk.Combobox(top, textvariable=self.query, values=self.history)
        self.entry.pack(side="left", fill="x", expand=True, padx=8)
        self.entry.bind("<Return>", lambda e: self.start_lookup())
        self.entry.bind("<<ComboboxSelected>>", lambda e: self.start_lookup())
        self.go_btn = ttk.Button(top, text="Lookup", command=self.start_lookup)
        self.go_btn.pack(side="left")
        if sv_ttk is not None:
            self.go_btn.configure(style="Accent.TButton")
        self.me_btn = ttk.Button(top, text="My IP", command=self.lookup_me)
        self.me_btn.pack(side="left", padx=(6, 0))

        opts = ttk.Frame(root, padding=(12, 0, 12, 6))
        opts.pack(fill="x")
        self.do_blacklist = tk.BooleanVar(value=True)
        self.online = tk.BooleanVar(value=True)
        ttk.Checkbutton(opts, text="Blacklist check", variable=self.do_blacklist).pack(side="left")
        ttk.Checkbutton(opts, text="Online lookups", variable=self.online).pack(side="left", padx=12)
        ttk.Label(opts, text="Examples: 8.8.8.8 · 2606:4700::1111 · google.com · 192.168.0.0/24",
                  foreground="#888").pack(side="left", padx=8)
        if sv_ttk is not None:
            ttk.Button(opts, text="☾", width=3, command=self.toggle_theme).pack(side="right")

        mid = ttk.Frame(root, padding=(12, 0, 12, 0))
        mid.pack(fill="both", expand=True)
        self.tree = ttk.Treeview(mid, columns=("value",), selectmode="browse")
        self.tree.heading("#0", text="Field", anchor="w")
        self.tree.heading("value", text="Value", anchor="w")
        self.tree.column("#0", width=250, stretch=False)
        self.tree.column("value", width=600, stretch=True)
        sb = ttk.Scrollbar(mid, orient="vertical", command=self.tree.yview)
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

        self.menu = tk.Menu(root, tearoff=False)
        self.menu.add_command(label="Copy value", command=self.copy_selected)
        self.menu.add_command(label="Copy field + value", command=lambda: self.copy_selected(True))
        self.menu.add_command(label="Open link", command=self.open_selected)

        bottom = ttk.Frame(root, padding=12)
        bottom.pack(fill="x")
        self.status = tk.StringVar(value="Type an IP address or domain and press Enter.")
        ttk.Label(bottom, textvariable=self.status).pack(side="left", fill="x", expand=True)
        self.progress = ttk.Progressbar(bottom, mode="indeterminate", length=120)
        self._buttons = []
        for text, cmd in (("Save…", self.save), ("Copy JSON", self.copy_json),
                          ("Copy all", self.copy_all), ("Open map", self.open_map)):
            btn = ttk.Button(bottom, text=text, command=cmd)
            btn.pack(side="right", padx=(6, 0))
            self._buttons.append(btn)

    def toggle_theme(self):
        if sv_ttk is not None:
            sv_ttk.set_theme("dark" if sv_ttk.get_theme() == "light" else "light")

    # ---- lookups (run in a worker thread, results come back through a queue) --------------
    def _set_busy(self, busy, text=None):
        self.busy = busy
        state = "disabled" if busy else "normal"
        self.go_btn.configure(state=state)
        self.me_btn.configure(state=state)
        if busy:
            self.progress.pack(side="left", padx=8, before=self._buttons[0])
            self.progress.start(12)
        else:
            self.progress.stop()
            self.progress.pack_forget()
        if text:
            self.status.set(text)

    def start_lookup(self, text=None):
        if self.busy:
            return
        text = (text or self.query.get()).strip()
        if not text:
            self.status.set("Please type an IP address or a domain first.")
            return
        if text in self.history:
            self.history.remove(text)
        self.history.insert(0, text)
        del self.history[20:]
        self.entry.configure(values=self.history)
        self._set_busy(True, f"Looking up {text} …")
        online, dnsbl = self.online.get(), self.do_blacklist.get()

        def work():
            try:
                rep = lookup(text, online=online, dnsbl=dnsbl,
                             progress=lambda m: self.events.put(("status", m)))
                self.events.put(("done", rep))
            except TargetError as e:
                self.events.put(("error", str(e)))
            except Exception as e:  # noqa: BLE001 - show anything unexpected instead of hanging
                self.events.put(("error", f"Unexpected error: {e}"))

        threading.Thread(target=work, daemon=True).start()

    def lookup_me(self):
        if self.busy:
            return
        self._set_busy(True, "Finding your public IP …")

        def work():
            try:
                self.events.put(("me", my_public_ip()))
            except RuntimeError as e:
                self.events.put(("error", str(e)))

        threading.Thread(target=work, daemon=True).start()

    def _poll(self):
        try:
            while True:
                kind, value = self.events.get_nowait()
                if kind == "status":
                    self.status.set(f"… {value}")
                elif kind == "me":
                    self._set_busy(False)
                    self.query.set(value)
                    self.start_lookup(value)
                elif kind == "error":
                    self._set_busy(False, value)
                    messagebox.showerror(APP_NAME, value, parent=self.root)
                elif kind == "done":
                    self._set_busy(False)
                    self.show(value)
        except queue.Empty:
            pass
        self.root.after(100, self._poll)

    # ---- results -------------------------------------------------------------------------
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
        failed = [n for n, v in report.sources.items() if v != "ok"]
        msg = f"Done: {report.ip}"
        if failed:
            msg += f"   (not answered: {', '.join(failed)})"
        self.status.set(msg)

    def _selected(self):
        sel = self.tree.selection()
        if not sel:
            return None, None
        item = self.tree.item(sel[0])
        vals = item.get("values") or ("",)
        return item.get("text"), str(vals[0])

    def _on_double(self, event):
        label, value = self._selected()
        if value and _is_url(value):
            webbrowser.open(value)
        elif value:
            self.copy_selected()

    def _on_right(self, event):
        row = self.tree.identify_row(event.y)
        if row:
            self.tree.selection_set(row)
            self.menu.tk_popup(event.x_root, event.y_root)

    def _clip(self, text):
        self.root.clipboard_clear()
        self.root.clipboard_append(text)

    def copy_selected(self, with_label=False):
        label, value = self._selected()
        if value:
            self._clip(f"{label}: {value}" if with_label else value)
            self.status.set(f"Copied: {value[:80]}")

    def open_selected(self):
        _, value = self._selected()
        if value and _is_url(value):
            webbrowser.open(value)

    def _text(self):
        from .cli import render_text
        return render_text(self.report)

    def copy_all(self):
        if self.report:
            self._clip(self._text())
            self.status.set("Copied all details as text.")

    def copy_json(self):
        if self.report:
            self._clip(self.report.to_json())
            self.status.set("Copied all details as JSON.")

    def open_map(self):
        if self.report and self.report.map_url:
            webbrowser.open(self.report.map_url)
        else:
            self.status.set("No location for this address.")

    def save(self):
        if not self.report:
            return
        name = str(self.report.ip).replace(":", "-")
        path = filedialog.asksaveasfilename(
            parent=self.root, initialfile=f"ip-{name}.txt", defaultextension=".txt",
            filetypes=[("Text", "*.txt"), ("JSON", "*.json")])
        if not path:
            return
        data = self.report.to_json() if path.lower().endswith(".json") else self._text()
        with open(path, "w", encoding="utf-8") as f:
            f.write(data + "\n")
        self.status.set(f"Saved {path}")


def run(initial=None):
    root = tk.Tk()
    IPLensApp(root, initial)
    root.mainloop()
    return 0


if __name__ == "__main__":
    run()
