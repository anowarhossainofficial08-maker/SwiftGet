"""Check the built PlayInVLC-Helper.exe on Windows (used by GitHub Actions).

    python tools/check_vlc_helper_exe.py dist/PlayInVLC-Helper.exe

Does what a user and Firefox would do: install it (as a double-click would, but quietly),
start the installed copy the way Firefox does and talk to it, let it "start VLC" (a stand-in
that records what it was given), then uninstall.

The "site" part is real: the helper downloads yt-dlp (and Deno) from their GitHub releases
and reads a small local page with yt-dlp. A real YouTube video is tried too, but only warned
about when it fails: YouTube often refuses data-centre computers such as GitHub's.
"""

import http.server
import json
import os
import threading
import struct
import subprocess
import sys
import time
import winreg

EXT_ID = "play-in-vlc@swiftget"
REG_KEY = "Software\\Mozilla\\NativeMessagingHosts\\play_in_vlc"


def run(exe, *args):
    res = subprocess.run([exe, *args], capture_output=True, timeout=120)
    print(f"$ {os.path.basename(exe)} {' '.join(args)} -> {res.returncode}\n{res.stdout.decode(errors='replace')}")
    if res.returncode != 0:
        sys.exit(f"failed: {res.stderr.decode(errors='replace')}")
    return res.stdout.decode(errors="replace")


def talk(program, manifest_path, *messages, env=None):
    data = b""
    for m in messages:
        body = json.dumps(m).encode()
        data += struct.pack("=I", len(body)) + body
    res = subprocess.run([program, manifest_path, EXT_ID], input=data, capture_output=True, timeout=600, env=env)
    out, replies = res.stdout, []
    while len(out) >= 4:
        (n,) = struct.unpack("=I", out[:4])
        replies.append(json.loads(out[4:4 + n]))
        out = out[4 + n:]
    print("replies:", replies)
    return replies


def main(exe):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    exe = os.path.abspath(exe)
    run(exe, "--install", "--quiet")
    manifest_path = winreg.QueryValue(winreg.HKEY_CURRENT_USER, REG_KEY)
    with open(manifest_path, encoding="utf-8") as f:
        manifest = json.load(f)
    program = manifest["path"]
    folder = os.path.dirname(program)
    assert manifest["allowed_extensions"] == [EXT_ID], manifest
    assert program.lower().endswith("playinvlc-helper.exe") and os.path.isfile(program), program

    # A stand-in for VLC that writes down what it was asked to play.
    record = os.path.join(folder, "vlc-args.json")
    fake = os.path.join(folder, "fake_vlc.py")
    with open(fake, "w", encoding="utf-8") as f:
        f.write(f"import json, sys\njson.dump(sys.argv[1:], open({record!r}, 'w'))\n")
    with open(os.path.join(folder, "play_in_vlc_config.json"), "w", encoding="utf-8") as f:
        json.dump({"vlc_path": [sys.executable, fake]}, f)

    def played():
        for _ in range(100):
            if os.path.isfile(record):
                time.sleep(0.3)
                with open(record, encoding="utf-8") as f:
                    args = json.load(f)
                os.remove(record)
                print("VLC stand-in was given:", args)
                return args
            time.sleep(0.2)
        sys.exit("VLC was not started")

    ping, = talk(program, manifest_path, {"action": "ping"})
    assert ping["ok"] and ping["vlc"] == f"{sys.executable} {fake}", ping
    assert "site" in ping["features"], ping

    m3u = "#EXTM3U\r\n#EXTINF:-1,Test\r\nstream.m3u8\r\n"
    hls = "#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=1\nhttps://cdn.example/v.m3u8\n"
    opened, refused = talk(program, manifest_path,
                           {"action": "open", "main": "play.m3u",
                            "files": [{"name": "stream.m3u8", "text": hls}, {"name": "play.m3u", "text": m3u}]},
                           {"action": "open", "main": "x.m3u", "files": [{"name": "..\\x.m3u", "text": m3u}]})
    assert opened["ok"] and opened["direct"], opened
    assert not refused["ok"], refused
    (playlist,) = played()
    assert playlist.endswith("play.m3u") and os.path.isfile(playlist), playlist
    with open(playlist, encoding="utf-8", newline="") as f:
        assert f.read() == m3u

    check_sites(program, manifest_path, folder, played)

    run(exe, "--uninstall", "--quiet")
    try:
        winreg.QueryValue(winreg.HKEY_CURRENT_USER, REG_KEY)
        sys.exit("registry key still there after uninstall")
    except OSError:
        pass
    print("PlayInVLC-Helper.exe: all checks passed")


def check_sites(program, manifest_path, folder, played):
    # A small web page with a video on it, served from this computer.
    web = os.path.join(folder, "web")
    os.makedirs(web, exist_ok=True)
    with open(os.path.join(web, "page.html"), "w", encoding="utf-8") as f:
        f.write("<html><head><title>Local clip</title></head><body>"
                '<video controls src="clip.mp4"></video></body></html>')
    with open(os.path.join(web, "clip.mp4"), "wb") as f:
        f.write(b"\0" * 1000)

    class Quiet(http.server.SimpleHTTPRequestHandler):
        def __init__(self, *a, **k):
            super().__init__(*a, directory=web, **k)

        def log_message(self, *a):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Quiet)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}/"

    started = time.time()
    (res,) = talk(program, manifest_path, {"action": "site", "url": base + "page.html"})
    print(f"site (first time, with download): {time.time() - started:.0f} s")
    assert res["ok"] and res["direct"], res
    args = played()
    assert args[0] == base + "clip.mp4", args
    assert any(a.startswith(":meta-title=Local clip") for a in args), args
    tools = os.path.join(folder, "tools")
    assert os.path.isfile(os.path.join(tools, "yt-dlp.exe")), os.listdir(tools)

    (bad,) = talk(program, manifest_path, {"action": "site", "url": "file:///C:/Windows/win.ini"})
    assert not bad["ok"], bad
    server.shutdown()

    # YouTube: Deno must arrive (Node.js is hidden, as on most home computers); the video
    # itself may be refused to GitHub's computers.
    path = os.pathsep.join(p for p in os.environ.get("PATH", "").split(os.pathsep)
                           if p and not os.path.isfile(os.path.join(p, "node.exe")))
    no_node = dict(os.environ, PATH=path)
    started = time.time()
    (yt,) = talk(program, manifest_path, {"action": "site", "url": "https://www.youtube.com/watch?v=jNQXAC9IVRw"},
                 env=no_node)
    print(f"YouTube: {time.time() - started:.0f} s")
    assert os.path.isfile(os.path.join(tools, "deno.exe")), (yt, os.listdir(tools))
    if yt["ok"]:
        args = played()
        assert args[0].startswith("https://") and "googlevideo.com" in args[0], args
        print("YouTube played: video", "+ separate audio" if any(a.startswith(":input-slave=") for a in args) else "")
    else:
        print("::warning::YouTube was not readable from this GitHub computer: " + yt.get("error", ""))
    (ping,) = talk(program, manifest_path, {"action": "ping"}, env=no_node)
    assert ping["tools"] == {"ytdlp": True, "js": True}, ping


if __name__ == "__main__":
    main(sys.argv[1])
