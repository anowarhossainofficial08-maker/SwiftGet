#!/usr/bin/env python3
"""Install (or remove) the "Play in VLC" helper for Firefox, for the current user only.

    python install.py              install / update
    python install.py --uninstall  remove

What it does:
  1. copies play_in_vlc_host.py to a per-user folder and writes a small launcher next to it
  2. writes the native-messaging manifest play_in_vlc.json that tells Firefox where the helper is
  3. registers that manifest (Windows: registry key under HKCU; Linux/macOS: Mozilla's folder)
No administrator rights are needed.
"""

import json
import os
import shutil
import stat
import sys

HOST_NAME = "play_in_vlc"
EXTENSION_ID = "play-in-vlc@swiftget"
HERE = os.path.dirname(os.path.abspath(__file__))
HOST_SCRIPT = "play_in_vlc_host.py"
IS_WINDOWS = sys.platform.startswith("win")
IS_MAC = sys.platform == "darwin"
REG_KEY = "Software\\Mozilla\\NativeMessagingHosts\\" + HOST_NAME


def install_dir():
    if IS_WINDOWS:
        base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~\\AppData\\Local")
        return os.path.join(base, "PlayInVLC")
    if IS_MAC:
        return os.path.expanduser("~/Library/Application Support/PlayInVLC")
    base = os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share")
    return os.path.join(base, "play-in-vlc")


def manifest_dirs():
    """Folders where Firefox (and close relatives) look for the manifest on Linux/macOS."""
    if IS_MAC:
        return [os.path.expanduser("~/Library/Application Support/Mozilla/NativeMessagingHosts")]
    dirs = [os.path.expanduser("~/.mozilla/native-messaging-hosts")]
    for other in ("~/.librewolf", "~/.waterfox", "~/.floorp"):
        if os.path.isdir(os.path.expanduser(other)):
            dirs.append(os.path.expanduser(other + "/native-messaging-hosts"))
    return dirs


def python_exe():
    exe = sys.executable
    if IS_WINDOWS and exe.lower().endswith("pythonw.exe"):
        console = exe[:-len("pythonw.exe")] + "python.exe"
        if os.path.isfile(console):
            exe = console
    return exe


def write_launcher(folder):
    script = os.path.join(folder, HOST_SCRIPT)
    if IS_WINDOWS:
        path = os.path.join(folder, "play_in_vlc_host.bat")
        with open(path, "w", encoding="utf-8", newline="\r\n") as f:
            f.write("@echo off\n")
            f.write(f'"{python_exe()}" -u "{script}" %*\n')
    else:
        path = os.path.join(folder, "play_in_vlc_host.sh")
        with open(path, "w", encoding="utf-8", newline="\n") as f:
            f.write("#!/bin/sh\n")
            f.write(f'exec "{python_exe()}" -u "{script}" "$@"\n')
        os.chmod(path, os.stat(path).st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return path


def manifest(launcher):
    return {
        "name": HOST_NAME,
        "description": "Starts VLC media player for the Play in VLC add-on",
        "path": launcher,
        "type": "stdio",
        "allowed_extensions": [EXTENSION_ID],
    }


def install():
    folder = install_dir()
    os.makedirs(folder, exist_ok=True)
    shutil.copy2(os.path.join(HERE, HOST_SCRIPT), os.path.join(folder, HOST_SCRIPT))
    launcher = write_launcher(folder)
    data = json.dumps(manifest(launcher), indent=2)

    if IS_WINDOWS:
        import winreg
        path = os.path.join(folder, HOST_NAME + ".json")
        with open(path, "w", encoding="utf-8") as f:
            f.write(data)
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, REG_KEY) as key:
            winreg.SetValueEx(key, "", 0, winreg.REG_SZ, path)
        places = [path, "HKEY_CURRENT_USER\\" + REG_KEY]
    else:
        places = []
        for d in manifest_dirs():
            os.makedirs(d, exist_ok=True)
            path = os.path.join(d, HOST_NAME + ".json")
            with open(path, "w", encoding="utf-8") as f:
                f.write(data)
            places.append(path)

    sys.path.insert(0, folder)
    import play_in_vlc_host as host  # the copy we just installed
    vlc, ytdlp = host.find_vlc(), host.find_ytdlp()
    print("Play in VLC helper installed.")
    print("  helper:   " + launcher)
    for p in places:
        print("  manifest: " + p)
    print("  VLC:      " + (" ".join(vlc) if vlc else "NOT FOUND - install VLC from https://www.videolan.org"))
    print("  yt-dlp:   " + (" ".join(ytdlp) if ytdlp else
                            "not found (optional, for YouTube etc.: pip install yt-dlp)"))
    print("Restart Firefox, then open the Play in VLC add-on popup to check.")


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
        shutil.rmtree(folder, ignore_errors=True)
        removed.append(folder)
    print("Removed:" if removed else "Nothing to remove.")
    for p in removed:
        print("  " + p)


if __name__ == "__main__":
    if "--uninstall" in sys.argv[1:]:
        uninstall()
    else:
        install()
