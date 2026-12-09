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
    {"action": "site", "url": "https://www.youtube.com/watch?v=...", "title": "..."}
        For YouTube and other sites whose video address is hidden or scrambled: yt-dlp
        (https://github.com/yt-dlp/yt-dlp) works out the real video and audio addresses and
        VLC is started with them. yt-dlp and, for YouTube, the Deno JavaScript runtime are
        downloaded from their official GitHub releases into the helper's folder the first
        time they are needed, and yt-dlp is kept up to date (sites change often).

Optional settings file next to the installed helper: play_in_vlc_config.json
    {"vlc_path": "D:\\\\Apps\\\\VLC\\\\vlc.exe",
     "ytdlp_path": "C:\\\\Tools\\\\yt-dlp.exe",     (or a list, e.g. ["python3", "-m", "yt_dlp"])
     "js_runtime": "node:C:\\\\Program Files\\\\nodejs\\\\node.exe"}

Only the Python standard library is used.
"""

import hashlib
import json
import os
import platform
import re
import shutil
import stat
import struct
import subprocess
import sys
import tempfile
import time
import urllib.request
import uuid
import zipfile

VERSION = "1.2.0"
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
FEATURES = ["open", "site"]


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
    custom = _custom_cmd(cfg.get("vlc_path"))
    if custom:
        return custom if os.path.isfile(custom[0]) else None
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
              "close_fds": True, "env": child_env()}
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


# ------------------------------------------------------------------ sites (yt-dlp)
# YouTube and many other sites do not show a plain video address: it is split into a video
# and an audio stream and scrambled by the page's JavaScript. yt-dlp knows how to read them.
DOWNLOADS = {
    "ytdlp": "https://github.com/yt-dlp/yt-dlp/releases/latest/download/",
    "deno": "https://github.com/denoland/deno/releases/latest/download/",
}
MAX_TOOL_BYTES = 300 * 1024 * 1024
RESOLVE_TIMEOUT = 180
UPDATE_EVERY = 3 * 24 * 3600
URL_RE = re.compile(r"^(https?|rtmps?|rtsp|mms)://[^\s\x00-\x1f\x7f]+$", re.I)
JS_HOSTS = re.compile(r"(^|\.)(youtube\.com|youtu\.be|youtube-nocookie\.com)$", re.I)
# Best quality VLC handles smoothly: up to 1080p, plain video + audio files (not AV1, which
# is heavy to decode); otherwise whatever single stream is best.
FORMAT = ("bv*[height<=?1080][vcodec!^=av01][protocol^=http][protocol!*=dash]"
          "+ba[protocol^=http][protocol!*=dash]/b[height<=?1080]/bv*+ba/b")


class SiteError(Exception):
    """yt-dlp could not turn the page into something VLC can play (message for the user)."""


def tools_dir():
    return os.path.join(install_dir(), "tools")


def _arm():
    return platform.machine().lower() in ("arm64", "aarch64")


def ytdlp_asset():
    if IS_WINDOWS:
        return "yt-dlp.exe"
    if IS_MAC:
        return "yt-dlp_macos"
    return "yt-dlp_linux_aarch64" if _arm() else "yt-dlp_linux"


def deno_asset():
    if IS_WINDOWS:
        return "deno-x86_64-pc-windows-msvc.zip"
    arch = "aarch64" if _arm() else "x86_64"
    return f"deno-{arch}-apple-darwin.zip" if IS_MAC else f"deno-{arch}-unknown-linux-gnu.zip"


def exe_name(name):
    return name + ".exe" if IS_WINDOWS else name


def child_env():
    """Environment for programs we start: without the .exe's own PyInstaller settings."""
    env = {k: v for k, v in os.environ.items() if not k.startswith(("_MEI", "_PYI"))}
    if FROZEN:
        env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
        for key in ("LD_LIBRARY_PATH", "DYLD_LIBRARY_PATH"):
            if key + "_ORIG" in env:
                env[key] = env.pop(key + "_ORIG")
            else:
                env.pop(key, None)
    return env


def run_tool(cmd, timeout):
    flags = 0x08000000 if IS_WINDOWS else 0  # CREATE_NO_WINDOW: no black console box
    return subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, timeout=timeout,
                          env=child_env(), creationflags=flags)


def http_get(url, dest=None, limit=MAX_TOOL_BYTES):
    req = urllib.request.Request(url, headers={"User-Agent": "PlayInVLC-Helper/" + VERSION})
    with urllib.request.urlopen(req, timeout=60) as res:
        if dest is None:
            return res.read(1024 * 1024)
        total = 0
        with open(dest, "wb") as out:
            while True:
                chunk = res.read(256 * 1024)
                if not chunk:
                    break
                total += len(chunk)
                if total > limit:
                    raise OSError("download too large")
                out.write(chunk)
        return total


def expected_sha256(sums, name):
    """The checksum for `name` from a checksum file (a "hash  name" list, or a file for one asset)."""
    text = sums.decode("utf-8", "replace")
    hashes = []
    for line in text.splitlines():
        found = re.findall(r"\b[0-9a-fA-F]{64}\b", line)
        if found and name in line:
            return found[0].lower()
        hashes += found
    return hashes[0].lower() if len(hashes) == 1 else None


def sha256_of(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def download_tool(kind):
    """Fetch yt-dlp or Deno from its official release (checksum checked) into tools_dir()."""
    folder = tools_dir()
    os.makedirs(folder, exist_ok=True)
    if kind == "ytdlp":
        asset, sums_name, target = ytdlp_asset(), "SHA2-256SUMS", exe_name("yt-dlp")
    else:
        asset, target = deno_asset(), exe_name("deno")
        sums_name = asset + ".sha256sum"
    base = DOWNLOADS[kind]
    want = expected_sha256(http_get(base + sums_name), asset)
    if not want:
        raise OSError(f"no checksum for {asset}")
    fd, tmp = tempfile.mkstemp(dir=folder, suffix=".part")
    os.close(fd)
    try:
        http_get(base + asset, tmp)
        if sha256_of(tmp) != want:
            raise OSError(f"{asset} did not match its checksum")
        if asset.endswith(".zip"):
            with zipfile.ZipFile(tmp) as z:
                member = next((n for n in z.namelist() if os.path.basename(n) == target), None)
                if not member:
                    raise OSError(f"{target} is not in {asset}")
                fd, unpacked = tempfile.mkstemp(dir=folder, suffix=".part")
                with os.fdopen(fd, "wb") as out, z.open(member) as src:
                    shutil.copyfileobj(src, out)
            os.remove(tmp)
            tmp = unpacked
        if not IS_WINDOWS:
            os.chmod(tmp, 0o755)
        final = os.path.join(folder, target)
        os.replace(tmp, final)
        if kind == "ytdlp":
            mark_updated()
        return final
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


def _custom_cmd(value):
    if isinstance(value, str) and value:
        return [value]
    if isinstance(value, list) and value and all(isinstance(v, str) and v for v in value):
        return list(value)
    return None


def find_ytdlp(cfg):
    """(command, managed): managed means it lives in our tools folder and we keep it updated."""
    custom = _custom_cmd(cfg.get("ytdlp_path"))
    if custom:
        return custom, False
    ours = os.path.join(tools_dir(), exe_name("yt-dlp"))
    if os.path.isfile(ours):
        return [ours], True
    found = shutil.which("yt-dlp")
    if found:
        return [found], False
    return None, False


def _node_ok(path):
    try:
        out = run_tool([path, "--version"], 15).stdout.decode("ascii", "replace")
        return int(re.match(r"v?(\d+)", out.strip()).group(1)) >= 22
    except (OSError, subprocess.SubprocessError, AttributeError, ValueError):
        return False


def find_js(cfg):
    """The --js-runtimes value yt-dlp needs for YouTube, or None."""
    custom = cfg.get("js_runtime")
    if isinstance(custom, str) and custom:
        return custom
    ours = os.path.join(tools_dir(), exe_name("deno"))
    if os.path.isfile(ours):
        return "deno:" + ours
    found = shutil.which("deno")
    if found:
        return "deno:" + found
    found = shutil.which("node")
    if found and _node_ok(found):
        return "node:" + found
    return None


def tools_status(cfg=None):
    cfg = load_config() if cfg is None else cfg
    return {"ytdlp": find_ytdlp(cfg)[0] is not None, "js": find_js(cfg) is not None}


def _stamp():
    return os.path.join(tools_dir(), "yt-dlp.checked")


def mark_updated():
    try:
        os.makedirs(tools_dir(), exist_ok=True)
        with open(_stamp(), "w") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S"))
    except OSError:
        pass


def needs_update(now=None):
    try:
        return (now or time.time()) - os.path.getmtime(_stamp()) > UPDATE_EVERY
    except OSError:
        return True


def update_ytdlp(cmd, wait):
    """yt-dlp updates itself in place (it checks the release's signed checksums)."""
    mark_updated()
    if wait:
        try:
            run_tool(cmd + ["-U"], 300)
        except (OSError, subprocess.SubprocessError):
            pass
        return
    flags = 0x08000000 | 0x00000008 | 0x00000200 if IS_WINDOWS else 0
    try:
        subprocess.Popen(cmd + ["-U"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, close_fds=True, env=child_env(),
                         creationflags=flags, start_new_session=not IS_WINDOWS)
    except OSError:
        pass


def last_error(stderr):
    lines = [l.strip() for l in stderr.decode("utf-8", "replace").splitlines() if l.strip()]
    errors = [l for l in lines if l.startswith("ERROR")] or lines[-1:]
    text = errors[-1] if errors else "yt-dlp could not read this page"
    return re.sub(r"^ERROR:\s*", "", text)[:400]


def resolve(ytdlp, url, js):
    cmd = list(ytdlp) + ["--ignore-config", "--no-playlist", "--playlist-items", "1", "--no-warnings", "--no-progress",
                         "--encoding", "utf-8", "-J", "-f", FORMAT]
    if js:
        cmd += ["--no-js-runtimes", "--js-runtimes", js]
    res = run_tool(cmd + ["--", url], RESOLVE_TIMEOUT)
    if res.returncode != 0 or not res.stdout.strip():
        raise SiteError(last_error(res.stderr))
    try:
        return json.loads(res.stdout.decode("utf-8"))
    except ValueError:
        raise SiteError("yt-dlp gave an unreadable answer")


def _clean(text, limit=300):
    return re.sub(r"[\x00-\x1f\x7f]+", " ", str(text)).strip()[:limit]


def _good_url(url):
    if not isinstance(url, str) or not URL_RE.match(url) or len(url) > 16000:
        return None
    return url.split("#", 1)[0]  # VLC separates extra inputs with '#'


def vlc_items(info):
    """yt-dlp's answer -> (address for VLC, [VLC options for it])."""
    if info.get("_type") in ("playlist", "multi_video"):
        entries = [e for e in info.get("entries") or [] if isinstance(e, dict)]
        if not entries:
            raise SiteError("no video on this page")
        info = entries[0]
    formats = [f for f in info.get("requested_formats") or [] if isinstance(f, dict)]
    video, audio = info, None
    if len(formats) >= 2:
        audio = next((f for f in formats if f.get("vcodec") == "none"), formats[-1])
        video = next((f for f in formats if f is not audio), formats[0])
    main = _good_url(video.get("url"))
    if not main:
        raise SiteError("yt-dlp found no address VLC can open")
    options = []
    if audio:
        extra = _good_url(audio.get("url"))
        if extra and extra != main:
            options.append(":input-slave=" + extra)
    headers = video.get("http_headers") or info.get("http_headers") or {}
    if isinstance(headers, dict):
        if headers.get("User-Agent"):
            options.append(":http-user-agent=" + _clean(headers["User-Agent"]))
        if headers.get("Referer") and _good_url(headers["Referer"]):
            options.append(":http-referrer=" + _clean(headers["Referer"], 2000))
    if info.get("title"):
        options.append(":meta-title=" + _clean(info["title"]))
    return main, options


def play_site(msg, runner=launch, cfg=None):
    cfg = load_config() if cfg is None else cfg
    url = msg.get("url")
    if not isinstance(url, str) or len(url) > 4096 or not re.match(r"^https?://[^\s]+$", url, re.I):
        raise ValueError("bad address")
    vlc = find_vlc(cfg)
    if not vlc:
        return {"ok": False, "noVlc": True,
                "error": "VLC was not found. Install it from videolan.org (or set vlc_path in "
                         + config_file() + ")."}
    ytdlp, managed = find_ytdlp(cfg)
    if not ytdlp:
        ytdlp, managed = [download_tool("ytdlp")], True
    js = None
    host = re.match(r"^https?://([^/:?#]+)", url, re.I).group(1)
    if JS_HOSTS.search(host):
        js = find_js(cfg) or "deno:" + download_tool("deno")
    try:
        info = resolve(ytdlp, url, js)
    except (SiteError, subprocess.TimeoutExpired):
        if not managed:
            raise
        update_ytdlp(ytdlp, wait=True)  # the site may have changed: try once more, up to date
        info = resolve(ytdlp, url, js)
    main, options = vlc_items(info)
    runner(list(vlc) + [main] + options)
    if managed and needs_update():
        update_ytdlp(ytdlp, wait=False)
    return {"ok": True, "direct": True, "title": _clean(info.get("title") or "", 200)}


def handle(msg, runner=launch):
    if not isinstance(msg, dict):
        return {"ok": False, "error": "bad message"}
    action = msg.get("action")
    if action == "ping":
        vlc = find_vlc()
        return {"ok": True, "version": VERSION, "vlc": " ".join(vlc) if vlc else None,
                "features": FEATURES, "tools": tools_status()}
    if action == "open":
        try:
            return open_playlists(msg, runner)
        except ValueError as e:
            return {"ok": False, "error": "Refused: " + str(e)}
        except OSError as e:
            return {"ok": False, "error": "Could not start VLC: " + str(e)}
    if action == "site":
        try:
            return play_site(msg, runner)
        except ValueError as e:
            return {"ok": False, "error": "Refused: " + str(e)}
        except SiteError as e:
            return {"ok": False, "error": str(e)}
        except subprocess.TimeoutExpired:
            return {"ok": False, "error": "yt-dlp took too long to read this page"}
        except OSError as e:
            return {"ok": False, "error": "Could not get the video tools: " + str(e)}
    return {"ok": False, "error": "unknown action"}


def serve():
    if FROZEN and IS_WINDOWS:
        # The .exe points Windows' DLL search at its own unpacked files; programs we start
        # (VLC, yt-dlp) must not inherit that.
        try:
            import ctypes
            ctypes.windll.kernel32.SetDllDirectoryW(None)
        except (OSError, AttributeError):
            pass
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
