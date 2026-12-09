#!/usr/bin/env python3
"""Native-messaging helper for the "Play in VLC" Firefox add-on.

Firefox starts this program and sends it JSON messages on stdin (each one prefixed by its
length as a 4-byte native-endian integer); answers go back the same way on stdout.

Messages:
    {"action": "ping"}
        -> {"ok": true, "vlc": "<path or null>", "ytdlp": "<path or null>", "version": "..."}
    {"action": "play", "url": "...", "fallbacks": ["..."], "referrer": "...", "userAgent": "...",
     "title": "...", "resolve": true, "maxHeight": 1080}
        -> {"ok": true, "method": "yt-dlp" | "direct" | "fallback", "title": "..."}
        or {"ok": false, "error": "..."}

Optional settings file (next to this script): play_in_vlc_config.json
    {"vlc_path": "C:\\\\Program Files\\\\VideoLAN\\\\VLC\\\\vlc.exe",
     "ytdlp_path": "...", "vlc_args": ["--fullscreen"]}

Only the Python standard library is used. yt-dlp is optional: without it, direct video
links and detected streams still play, and VLC tries web pages (e.g. YouTube) on its own.
"""

import json
import os
import shutil
import struct
import subprocess
import sys

VERSION = "1.0.0"
HERE = os.path.dirname(os.path.abspath(__file__))
CONFIG_FILE = os.path.join(HERE, "play_in_vlc_config.json")
IS_WINDOWS = sys.platform.startswith("win")
IS_MAC = sys.platform == "darwin"

ALLOWED_SCHEMES = ("http://", "https://", "rtmp://", "rtmps://", "rtsp://", "mms://", "mmsh://", "ftp://")
MEDIA_EXTENSIONS = {
    "m3u8", "mpd", "mp4", "m4v", "webm", "mkv", "mov", "avi", "flv", "ogv", "wmv", "3gp", "ts",
    "mp3", "m4a", "aac", "ogg", "oga", "opus", "flac", "wav", "wma", "m3u", "pls",
}


# ------------------------------------------------------------------ native messaging
def read_message(stream):
    raw = stream.read(4)
    if len(raw) < 4:
        return None
    (length,) = struct.unpack("=I", raw)
    data = stream.read(length)
    if len(data) < length:
        return None
    return json.loads(data.decode("utf-8"))


def write_message(stream, obj):
    data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
    stream.write(struct.pack("=I", len(data)))
    stream.write(data)
    stream.flush()


# ------------------------------------------------------------------ settings & lookup
def load_config():
    try:
        with open(CONFIG_FILE, encoding="utf-8") as f:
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
    for root, key, view in (
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\VideoLAN\VLC", winreg.KEY_WOW64_64KEY),
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\VideoLAN\VLC", winreg.KEY_WOW64_32KEY),
        (winreg.HKEY_CURRENT_USER, r"SOFTWARE\VideoLAN\VLC", 0),
    ):
        try:
            with winreg.OpenKey(root, key, 0, winreg.KEY_READ | view) as k:
                value, _ = winreg.QueryValueEx(k, "")
                if _existing(value):
                    return value
                install_dir, _ = winreg.QueryValueEx(k, "InstallDir")
                found = _existing(os.path.join(install_dir, "vlc.exe"))
                if found:
                    return found
        except OSError:
            continue
    return None


def find_vlc(cfg=None):
    """Command (list) that starts VLC, or None."""
    cfg = cfg if cfg is not None else load_config()
    custom = cfg.get("vlc_path")
    if custom:
        return [custom] if os.path.isfile(custom) else None
    if IS_WINDOWS:
        found = _windows_registry_vlc()
        if found:
            return [found]
        for base in (os.environ.get("ProgramFiles"), os.environ.get("ProgramFiles(x86)"),
                     os.environ.get("ProgramW6432"), os.environ.get("LOCALAPPDATA")):
            if base:
                found = _existing(os.path.join(base, "VideoLAN", "VLC", "vlc.exe"))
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


def _swiftget_tools_dir():
    """SwiftGet (same repository) keeps yt-dlp and deno here; reuse them when present."""
    if IS_WINDOWS:
        base = os.environ.get("APPDATA") or os.path.expanduser("~")
    elif IS_MAC:
        base = os.path.expanduser("~/Library/Application Support")
    else:
        base = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
    return os.path.join(base, "SwiftGet", "tools")


def _tool(name):
    exe = name + (".exe" if IS_WINDOWS else "")
    for folder in (HERE, _swiftget_tools_dir()):
        found = _existing(os.path.join(folder, exe))
        if found:
            return found
    return shutil.which(name)


def find_ytdlp(cfg=None):
    """Command (list) that runs yt-dlp, or None."""
    cfg = cfg if cfg is not None else load_config()
    custom = cfg.get("ytdlp_path")
    if custom:
        return [custom] if os.path.isfile(custom) else None
    found = _tool("yt-dlp")
    if found:
        return [found]
    try:
        import importlib.util
        if importlib.util.find_spec("yt_dlp"):
            return [sys.executable, "-m", "yt_dlp"]
    except (ImportError, ValueError):
        pass
    return None


# ------------------------------------------------------------------ helpers
def is_allowed_url(url):
    return isinstance(url, str) and url.lower().startswith(ALLOWED_SCHEMES) and not any(c in url for c in "\r\n\0")


def looks_direct(url):
    """True for addresses that are already a media file or stream manifest."""
    path = url.split("#", 1)[0].split("?", 1)[0]
    last = path.rsplit("/", 1)[-1]
    return "." in last and last.rsplit(".", 1)[-1].lower() in MEDIA_EXTENSIONS


def clean(text, limit=500):
    text = "" if text is None else str(text)
    return " ".join(text.replace("\0", " ").split())[:limit]


def format_selector(max_height):
    try:
        h = int(max_height or 0)
    except (TypeError, ValueError):
        h = 0
    if h > 0:
        return f"bv*[height<={h}]+ba/b[height<={h}]/bv*+ba/b"
    return "bv*+ba/b"


def parse_ytdlp_info(info):
    """Turn yt-dlp's JSON into {"video": url, "audio": url|None, "headers": {}, "title": str}."""
    if info.get("_type") == "playlist" and info.get("entries"):
        info = next((e for e in info["entries"] if e), info)
    formats = info.get("requested_formats")
    if formats:
        video = next((f for f in formats if f.get("vcodec") not in (None, "none")), formats[0])
        audio = next((f for f in formats if f is not video and f.get("acodec") not in (None, "none")), None)
        main, extra = video, audio
    else:
        main, extra = info, None
    url = main.get("url") or (main.get("manifest_url") if main.get("protocol", "").startswith("m3u8") else None)
    if not url:
        raise ValueError("yt-dlp did not return a playable address")
    headers = main.get("http_headers") or info.get("http_headers") or {}
    return {
        "video": url,
        "audio": extra.get("url") if extra else None,
        "headers": headers,
        "title": info.get("title") or "",
    }


def resolve_with_ytdlp(ytdlp, url, max_height, timeout=90):
    cmd = list(ytdlp) + ["-j", "--no-playlist", "--no-warnings", "--no-colors", "-f", format_selector(max_height)]
    deno = _tool("deno")
    if deno:
        cmd += ["--js-runtimes", f"deno:{deno}"]
    cmd += ["--", url]
    env = dict(os.environ, PYTHONIOENCODING="utf-8")
    kwargs = {"creationflags": 0x08000000} if IS_WINDOWS else {}  # CREATE_NO_WINDOW
    proc = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, timeout=timeout, env=env, **kwargs)
    if proc.returncode != 0:
        err = proc.stderr.decode("utf-8", "replace").strip().splitlines()
        raise RuntimeError(err[-1] if err else "yt-dlp failed")
    line = proc.stdout.decode("utf-8", "replace").strip().splitlines()
    if not line:
        raise RuntimeError("yt-dlp returned nothing")
    return parse_ytdlp_info(json.loads(line[0]))


def build_command(vlc, url, title="", referrer="", user_agent="", audio=None, extra_args=None):
    """VLC command line. Options after the address (":name=value") apply only to that item."""
    cmd = list(vlc) + list(extra_args or []) + [url]
    if title:
        cmd.append(":meta-title=" + clean(title, 200))
    if referrer and is_allowed_url(referrer):
        cmd.append(":http-referrer=" + referrer)
    if user_agent:
        cmd.append(":http-user-agent=" + clean(user_agent))
    if audio:
        cmd.append(":input-slave=" + audio)
    return cmd


def launch(cmd):
    """Start VLC so it keeps running after this helper exits (and never touches our stdout)."""
    kwargs = {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL,
              "close_fds": True}
    if IS_WINDOWS:
        detached, new_group, breakaway = 0x00000008, 0x00000200, 0x01000000
        # Firefox runs native hosts in a job that is closed with them; break away from it.
        try:
            subprocess.Popen(cmd, creationflags=detached | new_group | breakaway, **kwargs)
            return
        except OSError:
            subprocess.Popen(cmd, creationflags=detached | new_group, **kwargs)
            return
    subprocess.Popen(cmd, start_new_session=True, **kwargs)


# ------------------------------------------------------------------ actions
def handle(msg, runner=launch):
    if not isinstance(msg, dict):
        return {"ok": False, "error": "Bad message"}
    action = msg.get("action")
    cfg = load_config()
    if action == "ping":
        vlc = find_vlc(cfg)
        ytdlp = find_ytdlp(cfg)
        return {"ok": True, "version": VERSION, "vlc": " ".join(vlc) if vlc else None,
                "ytdlp": " ".join(ytdlp) if ytdlp else None, "configFile": CONFIG_FILE}
    if action != "play":
        return {"ok": False, "error": f"Unknown action: {action}"}

    url = msg.get("url") or ""
    if not is_allowed_url(url):
        return {"ok": False, "error": "This address cannot be played in VLC: " + clean(url, 120)}
    vlc = find_vlc(cfg)
    if not vlc:
        return {"ok": False, "error": "VLC was not found. Install it from videolan.org, or set vlc_path in "
                                      + CONFIG_FILE}
    fallbacks = [u for u in (msg.get("fallbacks") or []) if is_allowed_url(u)]
    referrer = msg.get("referrer") or ""
    user_agent = msg.get("userAgent") or ""
    title = clean(msg.get("title"), 200)
    extra = [str(a) for a in cfg.get("vlc_args", []) if isinstance(a, (str, int, float))]
    warning = None

    if msg.get("resolve") and not looks_direct(url):
        ytdlp = find_ytdlp(cfg)
        if ytdlp:
            try:
                media = resolve_with_ytdlp(ytdlp, url, msg.get("maxHeight"))
                headers = {k.lower(): v for k, v in media["headers"].items()}
                runner(build_command(vlc, media["video"], title=media["title"] or title,
                                     referrer=headers.get("referer") or url,
                                     user_agent=headers.get("user-agent") or user_agent,
                                     audio=media["audio"], extra_args=extra))
                return {"ok": True, "method": "yt-dlp", "title": media["title"] or title}
            except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as e:
                warning = "yt-dlp could not read this page (" + clean(e, 160) + ")"
        else:
            warning = "yt-dlp is not installed, so VLC was given the page address directly"

    if fallbacks and not looks_direct(url):
        runner(build_command(vlc, fallbacks[0], title=title, referrer=referrer or url,
                             user_agent=user_agent, extra_args=extra))
        return {"ok": True, "method": "fallback", "title": title, "url": fallbacks[0]}

    try:
        runner(build_command(vlc, url, title=title, referrer=referrer, user_agent=user_agent, extra_args=extra))
    except OSError as e:
        return {"ok": False, "error": "Could not start VLC: " + clean(e, 160)}
    res = {"ok": True, "method": "direct", "title": title}
    if warning and not looks_direct(url):
        res["warning"] = warning
    return res


def main():
    stdin, stdout = sys.stdin.buffer, sys.stdout.buffer
    while True:
        try:
            msg = read_message(stdin)
        except ValueError:
            write_message(stdout, {"ok": False, "error": "Bad message"})
            continue
        if msg is None:
            return
        try:
            reply = handle(msg)
        except Exception as e:  # never leave Firefox without an answer
            reply = {"ok": False, "error": clean(e, 300)}
        write_message(stdout, reply)


if __name__ == "__main__":
    main()
