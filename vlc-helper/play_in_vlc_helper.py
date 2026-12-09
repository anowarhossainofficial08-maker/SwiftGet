#!/usr/bin/env python3
"""Play in VLC helper: lets the Firefox add-on start VLC directly (no file in Downloads).

One program, two jobs:
  * Installer - run it with no arguments (Windows: double-click PlayInVLC-Helper.exe) or with
    --install. It copies itself to a per-user folder and tells Firefox where it is.
    --uninstall removes it again. No administrator rights are needed.
  * Native-messaging host - Firefox starts it (passing the manifest path and the add-on id)
    and sends JSON messages on stdin, each prefixed by its length (4 bytes, native order).

Messages (only from the add-on id below; Firefox enforces this):
    {"action": "ping"} -> {"ok": true, "version": "...", "vlc": "<path or null>"}
    {"action": "open", "main": "play.m3u", "files": [{"name": "...", "text": "..."}]}
        The add-on already built the playlist(s). They are written to a fresh folder of the
        helper's own and VLC is started with the main one. Nothing else is accepted:
        plain file names, .m3u/.m3u8 only, limited sizes.

Optional settings file next to the installed helper: play_in_vlc_config.json
    {"vlc_path": "D:\\\\Apps\\\\VLC\\\\vlc.exe"}

Only the Python standard library is used.
"""

import json
import os
import re
import shutil
import stat
import struct
import subprocess
import sys
import time
import uuid

VERSION = "1.1.0"
HOST_NAME = "play_in_vlc"
EXTENSION_ID = "play-in-vlc@swiftget"
IS_WINDOWS = sys.platform.startswith("win")
IS_MAC = sys.platform == "darwin"
FROZEN = getattr(sys, "frozen", False)  # the Windows .exe (PyInstaller)
REG_KEY = "Software\\Mozilla\\NativeMessagingHosts\\" + HOST_NAME

NAME_RE = re.compile(r"^[\w.\-()]{1,100}\.m3u8?$")
MAX_FILES = 20
MAX_TEXT = 5 * 1024 * 1024
KEEP_SECONDS = 24 * 3600  # old playlist folders are removed after a day


# ------------------------------------------------------------------ places
def install_dir():
    if IS_WINDOWS:
        base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~\\AppData\\Local")
        return os.path.join(base, "PlayInVLC")
    if IS_MAC:
        return os.path.expanduser("~/Library/Application Support/PlayInVLC")
    base = os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share")
    return os.path.join(base, "play-in-vlc")


def here():
    return os.path.dirname(os.path.abspath(sys.executable if FROZEN else __file__))


def config_file():
    return os.path.join(here(), "play_in_vlc_config.json")


def playlists_dir():
    return os.path.join(install_dir(), "playlists")


def manifest_dirs():
    """Folders where Firefox (and close relatives) look for the manifest on Linux/macOS."""
    if IS_MAC:
        return [os.path.expanduser("~/Library/Application Support/Mozilla/NativeMessagingHosts")]
    dirs = [os.path.expanduser("~/.mozilla/native-messaging-hosts")]
    for other in ("~/.librewolf", "~/.waterfox", "~/.floorp"):
        if os.path.isdir(os.path.expanduser(other)):
            dirs.append(os.path.expanduser(other + "/native-messaging-hosts"))
    return dirs


# ------------------------------------------------------------------ native messaging
def read_message(stream):
    raw = stream.read(4)
    if len(raw) < 4:
        return None
    (length,) = struct.unpack("=I", raw)
    if length > 64 * 1024 * 1024:
        raise ValueError("message too large")
    data = stream.read(length)
    if len(data) < length:
        return None
    return json.loads(data.decode("utf-8"))


def write_message(stream, obj):
    data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
    stream.write(struct.pack("=I", len(data)))
    stream.write(data)
    stream.flush()


def std_streams():
    """Binary stdin/stdout. The windowed .exe may have no sys.stdin, so use the OS handles."""
    if sys.stdin is not None and sys.stdout is not None:
        return sys.stdin.buffer, sys.stdout.buffer
    if IS_WINDOWS:
        try:
            import ctypes
            import msvcrt
            kernel32 = ctypes.windll.kernel32
            kernel32.GetStdHandle.restype = ctypes.c_void_p
            h_in, h_out = kernel32.GetStdHandle(-10), kernel32.GetStdHandle(-11)
            if h_in and h_out and h_in != ctypes.c_void_p(-1).value:
                fd_in = msvcrt.open_osfhandle(h_in, os.O_RDONLY | os.O_BINARY)
                fd_out = msvcrt.open_osfhandle(h_out, os.O_WRONLY | os.O_BINARY)
                return os.fdopen(fd_in, "rb", 0), os.fdopen(fd_out, "wb", 0)
        except (OSError, AttributeError, ImportError):
            pass
    raise OSError("no standard input/output")


def say(text):
    """Print, also from the windowed .exe (used with --quiet, e.g. in automated checks)."""
    data = (text + "\n").encode("utf-8", "replace")
    if sys.stdout is not None:
        sys.stdout.buffer.write(data)
        sys.stdout.flush()
        return
    try:
        std_streams()[1].write(data)
    except OSError:
        pass


# ------------------------------------------------------------------ finding VLC
def load_config():
    try:
        with open(config_file(), encoding="utf-8") as f:
            cfg = json.load(f)
        return cfg if isinstance(cfg, dict) else {}
    except (OSError, ValueError):
        return {}


def _existing(path):
    return path if path and os.path.isfile(path) else None


def _windows_registry_vlc():
    try:
        import winreg
    except ImportError:
        return None
    for root, view in ((winreg.HKEY_LOCAL_MACHINE, winreg.KEY_WOW64_64KEY),
                       (winreg.HKEY_LOCAL_MACHINE, winreg.KEY_WOW64_32KEY),
                       (winreg.HKEY_CURRENT_USER, 0)):
        try:
            with winreg.OpenKey(root, r"SOFTWARE\VideoLAN\VLC", 0, winreg.KEY_READ | view) as k:
                try:
                    value, _ = winreg.QueryValueEx(k, "")
                    if _existing(value):
                        return value
                except OSError:
                    pass
                install, _ = winreg.QueryValueEx(k, "InstallDir")
                found = _existing(os.path.join(install, "vlc.exe"))
                if found:
                    return found
        except OSError:
            continue
    return None


def find_vlc(cfg=None):
    """Command (list) that starts VLC, or None."""
    cfg = load_config() if cfg is None else cfg
    custom = cfg.get("vlc_path")
    if custom:
        return [custom] if os.path.isfile(custom) else None
    if IS_WINDOWS:
        found = _windows_registry_vlc()
        if found:
            return [found]
        for base in (os.environ.get("ProgramFiles"), os.environ.get("ProgramFiles(x86)"),
                     os.environ.get("ProgramW6432"), os.environ.get("LOCALAPPDATA")):
            found = base and _existing(os.path.join(base, "VideoLAN", "VLC", "vlc.exe"))
            if found:
                return [found]
    if IS_MAC:
        for path in ("/Applications/VLC.app/Contents/MacOS/VLC",
                     os.path.expanduser("~/Applications/VLC.app/Contents/MacOS/VLC")):
            if _existing(path):
                return [path]
    found = shutil.which("vlc")
    if found:
        return [found]
    if not IS_WINDOWS and not IS_MAC:
        for path in ("/usr/bin/vlc", "/usr/local/bin/vlc", "/snap/bin/vlc"):
            if _existing(path):
                return [path]
        flatpak = shutil.which("flatpak")
        if flatpak:
            try:
                res = subprocess.run([flatpak, "info", "org.videolan.VLC"], capture_output=True, timeout=10)
                if res.returncode == 0:
                    return [flatpak, "run", "org.videolan.VLC"]
            except (OSError, subprocess.SubprocessError):
                pass
    return None


# ------------------------------------------------------------------ playing
def launch(cmd):
    """Start VLC so it keeps running after this helper exits (and never touches our stdout)."""
    kwargs = {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL,
              "close_fds": True}
    if IS_WINDOWS:
        detached, new_group, breakaway = 0x00000008, 0x00000200, 0x01000000
        # Firefox runs native hosts in a job that is closed with them; break away from it.
        try:
            subprocess.Popen(cmd, creationflags=detached | new_group | breakaway, **kwargs)
        except OSError:
            subprocess.Popen(cmd, creationflags=detached | new_group, **kwargs)
        return
    subprocess.Popen(cmd, start_new_session=True, **kwargs)


def clean_old(folder, now=None):
    now = now or time.time()
    try:
        entries = os.listdir(folder)
    except OSError:
        return
    for name in entries:
        path = os.path.join(folder, name)
        try:
            if os.path.isdir(path) and now - os.path.getmtime(path) > KEEP_SECONDS:
                shutil.rmtree(path, ignore_errors=True)
        except OSError:
            pass


def check_files(msg):
    files = msg.get("files")
    main = msg.get("main")
    if not isinstance(files, list) or not 1 <= len(files) <= MAX_FILES:
        raise ValueError("bad file list")
    names = set()
    for f in files:
        name, text = (f or {}).get("name"), (f or {}).get("text")
        if not isinstance(name, str) or not NAME_RE.match(name) or name.startswith("."):
            raise ValueError("bad file name")
        if not isinstance(text, str) or len(text) > MAX_TEXT or not text.lstrip("\ufeff").startswith("#EXTM3U"):
            raise ValueError("bad playlist")
        if name.lower() in names:
            raise ValueError("duplicate file name")
        names.add(name.lower())
    if not isinstance(main, str) or main.lower() not in names:
        raise ValueError("main file missing")
    return files, main


def open_playlists(msg, runner=launch, cfg=None):
    files, main = check_files(msg)
    vlc = find_vlc(cfg)
    if not vlc:
        return {"ok": False, "noVlc": True,
                "error": "VLC was not found. Install it from videolan.org (or set vlc_path in "
                         + config_file() + ")."}
    root = playlists_dir()
    os.makedirs(root, exist_ok=True)
    clean_old(root)
    folder = os.path.join(root, time.strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:8])
    os.makedirs(folder)
    for f in files:
        with open(os.path.join(folder, f["name"]), "w", encoding="utf-8", newline="") as out:
            out.write(f["text"])
    runner(list(vlc) + [os.path.join(folder, main)])
    return {"ok": True, "direct": True}


def handle(msg, runner=launch):
    if not isinstance(msg, dict):
        return {"ok": False, "error": "bad message"}
    action = msg.get("action")
    if action == "ping":
        vlc = find_vlc()
        return {"ok": True, "version": VERSION, "vlc": " ".join(vlc) if vlc else None}
    if action == "open":
        try:
            return open_playlists(msg, runner)
        except ValueError as e:
            return {"ok": False, "error": "Refused: " + str(e)}
        except OSError as e:
            return {"ok": False, "error": "Could not start VLC: " + str(e)}
    return {"ok": False, "error": "unknown action"}


def serve():
    stdin, stdout = std_streams()
    while True:
        try:
            msg = read_message(stdin)
        except ValueError:
            write_message(stdout, {"ok": False, "error": "bad message"})
            return
        if msg is None:
            return
        try:
            reply = handle(msg)
        except Exception as e:  # never leave Firefox without an answer
            reply = {"ok": False, "error": str(e)[:300]}
        write_message(stdout, reply)


# ------------------------------------------------------------------ install / uninstall
def manifest(path):
    return {
        "name": HOST_NAME,
        "description": "Starts VLC media player for the Play in VLC add-on",
        "path": path,
        "type": "stdio",
        "allowed_extensions": [EXTENSION_ID],
    }


def install():
    folder = install_dir()
    os.makedirs(folder, exist_ok=True)
    if FROZEN:
        program = os.path.join(folder, "PlayInVLC-Helper.exe")
        if os.path.abspath(sys.executable).lower() != os.path.abspath(program).lower():
            shutil.copy2(sys.executable, program)
    else:
        script = os.path.join(folder, "play_in_vlc_helper.py")
        if os.path.abspath(__file__) != os.path.abspath(script):
            shutil.copy2(os.path.abspath(__file__), script)
        if IS_WINDOWS:
            program = os.path.join(folder, "play_in_vlc_helper.bat")
            with open(program, "w", encoding="utf-8", newline="\r\n") as f:
                f.write(f'@echo off\n"{sys.executable}" -u "{script}" %*\n')
        else:
            program = os.path.join(folder, "play_in_vlc_helper.sh")
            with open(program, "w", encoding="utf-8", newline="\n") as f:
                f.write(f'#!/bin/sh\nexec "{sys.executable}" -u "{script}" "$@"\n')
            os.chmod(program, os.stat(program).st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    data = json.dumps(manifest(program), indent=2)
    places = []
    if IS_WINDOWS:
        import winreg
        path = os.path.join(folder, HOST_NAME + ".json")
        with open(path, "w", encoding="utf-8") as f:
            f.write(data)
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, REG_KEY) as key:
            winreg.SetValueEx(key, "", 0, winreg.REG_SZ, path)
        places += [path, "HKEY_CURRENT_USER\\" + REG_KEY]
    else:
        for d in manifest_dirs():
            os.makedirs(d, exist_ok=True)
            path = os.path.join(d, HOST_NAME + ".json")
            with open(path, "w", encoding="utf-8") as f:
                f.write(data)
            places.append(path)
    vlc = find_vlc({})
    lines = ["Play in VLC helper is installed.", "",
             "Restart Firefox. After that, Play in VLC opens videos in VLC directly."]
    if not vlc:
        lines += ["", "VLC was not found on this computer. Install it from https://www.videolan.org"]
    return "\n".join(lines), [program] + places


def uninstall():
    removed = []
    if IS_WINDOWS:
        import winreg
        try:
            winreg.DeleteKey(winreg.HKEY_CURRENT_USER, REG_KEY)
            removed.append("HKEY_CURRENT_USER\\" + REG_KEY)
        except OSError:
            pass
    else:
        for d in manifest_dirs():
            path = os.path.join(d, HOST_NAME + ".json")
            if os.path.isfile(path):
                os.remove(path)
                removed.append(path)
    folder = install_dir()
    if os.path.isdir(folder):
        # A running .exe cannot delete itself on Windows; everything else goes.
        shutil.rmtree(folder, ignore_errors=True)
        removed.append(folder)
    return "Play in VLC helper was removed." if removed else "Nothing to remove.", removed


def show(text, error=False):
    if FROZEN and IS_WINDOWS:
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, text, "Play in VLC", 0x10 if error else 0x40)
    else:
        say(text)


def main(argv):
    args = argv[1:]
    # Firefox passes the manifest path and the add-on id.
    if EXTENSION_ID in args or any(a.lower().endswith(".json") for a in args):
        serve()
        return 0
    quiet = "--quiet" in args
    try:
        if "--uninstall" in args:
            text, places = uninstall()
        elif "--install" in args or (not args and FROZEN) or args == ["--quiet"]:
            text, places = install()
        else:
            say(__doc__)
            return 0
    except Exception as e:
        if not quiet:
            show("Play in VLC helper: " + str(e), error=True)
        else:
            say("error: " + str(e))
        return 1
    if quiet:
        say("\n".join(places))
    else:
        show(text)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
