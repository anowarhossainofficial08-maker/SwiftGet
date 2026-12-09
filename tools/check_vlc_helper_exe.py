"""Check the built PlayInVLC-Helper.exe on Windows (used by GitHub Actions).

    python tools/check_vlc_helper_exe.py dist/PlayInVLC-Helper.exe

Does what a user and Firefox would do: install it (as a double-click would, but quietly),
start the installed copy the way Firefox does and talk to it, let it "start VLC" (a stand-in
that records what it was given), then uninstall.
"""

import json
import os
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


def talk(program, manifest_path, *messages):
    data = b""
    for m in messages:
        body = json.dumps(m).encode()
        data += struct.pack("=I", len(body)) + body
    res = subprocess.run([program, manifest_path, EXT_ID], input=data, capture_output=True, timeout=120)
    out, replies = res.stdout, []
    while len(out) >= 4:
        (n,) = struct.unpack("=I", out[:4])
        replies.append(json.loads(out[4:4 + n]))
        out = out[4 + n:]
    print("replies:", replies)
    return replies


def main(exe):
    exe = os.path.abspath(exe)
    run(exe, "--install", "--quiet")
    manifest_path = winreg.QueryValue(winreg.HKEY_CURRENT_USER, REG_KEY)
    with open(manifest_path, encoding="utf-8") as f:
        manifest = json.load(f)
    program = manifest["path"]
    folder = os.path.dirname(program)
    assert manifest["allowed_extensions"] == [EXT_ID], manifest
    assert program.lower().endswith("playinvlc-helper.exe") and os.path.isfile(program), program

    # A stand-in for VLC that writes down the file it was asked to play.
    record = os.path.join(folder, "vlc-args.txt")
    fake = os.path.join(folder, "fake-vlc.bat")
    with open(fake, "w", newline="\r\n") as f:
        f.write(f'@echo off\n> "{record}" echo %~1\n')
    with open(os.path.join(folder, "play_in_vlc_config.json"), "w", encoding="utf-8") as f:
        json.dump({"vlc_path": fake}, f)

    ping, = talk(program, manifest_path, {"action": "ping"})
    assert ping["ok"] and ping["vlc"] == fake, ping

    m3u = "#EXTM3U\r\n#EXTINF:-1,Test\r\nstream.m3u8\r\n"
    hls = "#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=1\nhttps://cdn.example/v.m3u8\n"
    opened, refused = talk(program, manifest_path,
                           {"action": "open", "main": "play.m3u",
                            "files": [{"name": "stream.m3u8", "text": hls}, {"name": "play.m3u", "text": m3u}]},
                           {"action": "open", "main": "x.m3u", "files": [{"name": "..\\x.m3u", "text": m3u}]})
    assert opened["ok"] and opened["direct"], opened
    assert not refused["ok"], refused
    for _ in range(50):
        if os.path.isfile(record):
            break
        time.sleep(0.2)
    played = open(record, encoding="utf-8", errors="replace").read().strip()
    print("VLC stand-in was given:", played)
    assert played.endswith("play.m3u") and os.path.isfile(played), played
    with open(played, encoding="utf-8", newline="") as f:
        assert f.read() == m3u

    run(exe, "--uninstall", "--quiet")
    try:
        winreg.QueryValue(winreg.HKEY_CURRENT_USER, REG_KEY)
        sys.exit("registry key still there after uninstall")
    except OSError:
        pass
    print("PlayInVLC-Helper.exe: all checks passed")


if __name__ == "__main__":
    main(sys.argv[1])
