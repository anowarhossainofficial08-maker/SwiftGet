import io
import json
import os
import struct
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

HELPER_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "vlc-helper")
sys.path.insert(0, HELPER_DIR)

import play_in_vlc_helper as helper  # noqa: E402

M3U = "#EXTM3U\r\n#EXTINF:-1,Movie\r\nstream.m3u8\r\n"
HLS = "#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=1\nhttps://cdn.example/v.m3u8\n"


def frame(obj):
    data = json.dumps(obj).encode()
    return struct.pack("=I", len(data)) + data


class Messaging(unittest.TestCase):
    def test_round_trip(self):
        buf = io.BytesIO()
        helper.write_message(buf, {"action": "ping", "t": "বাংলা"})
        buf.seek(0)
        self.assertEqual(helper.read_message(buf), {"action": "ping", "t": "বাংলা"})
        self.assertIsNone(helper.read_message(buf))

    def test_started_by_firefox_answers_ping(self):
        proc = subprocess.run(
            [sys.executable, os.path.join(HELPER_DIR, "play_in_vlc_helper.py"), "/x/play_in_vlc.json",
             helper.EXTENSION_ID],
            input=frame({"action": "ping"}) + frame({"action": "nope"}), capture_output=True, timeout=30)
        out = proc.stdout
        replies = []
        while out:
            (n,) = struct.unpack("=I", out[:4])
            replies.append(json.loads(out[4:4 + n]))
            out = out[4 + n:]
        self.assertTrue(replies[0]["ok"])
        self.assertEqual(replies[0]["version"], helper.VERSION)
        self.assertFalse(replies[1]["ok"])


class OpenAction(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.started = []
        for p in (mock.patch.object(helper, "install_dir", return_value=self.tmp.name),
                  mock.patch.object(helper, "find_vlc", return_value=["/opt/vlc"])):
            p.start()
            self.addCleanup(p.stop)

    def open(self, **msg):
        return helper.handle(dict({"action": "open"}, **msg), runner=self.started.append)

    def test_writes_files_and_starts_vlc(self):
        res = self.open(main="play.m3u", files=[{"name": "stream.m3u8", "text": HLS},
                                                {"name": "play.m3u", "text": M3U}])
        self.assertTrue(res["ok"], res)
        cmd = self.started[0]
        self.assertEqual(cmd[0], "/opt/vlc")
        self.assertTrue(cmd[1].endswith(os.sep + "play.m3u"))
        folder = os.path.dirname(cmd[1])
        self.assertTrue(folder.startswith(os.path.join(self.tmp.name, "playlists")))
        with open(os.path.join(folder, "stream.m3u8"), encoding="utf-8", newline="") as f:
            self.assertEqual(f.read(), HLS)
        with open(cmd[1], encoding="utf-8", newline="") as f:
            self.assertEqual(f.read(), M3U)  # \r\n kept

    def test_refuses_unsafe_input(self):
        bad = [
            dict(main="a.m3u", files=[{"name": "../a.m3u", "text": M3U}]),
            dict(main="a.m3u", files=[{"name": "a.m3u", "text": "not a playlist"}]),
            dict(main="a.exe", files=[{"name": "a.exe", "text": M3U}]),
            dict(main="b.m3u", files=[{"name": "a.m3u", "text": M3U}]),
            dict(main="a.m3u", files=[{"name": "a.m3u", "text": M3U}, {"name": "A.M3U", "text": M3U}]),
            dict(main="a.m3u", files=[{"name": ".a.m3u", "text": M3U}]),
            dict(main="a.m3u", files=[{"name": "c:\\a.m3u", "text": M3U}]),
            dict(main="a.m3u", files=[]),
            dict(main="a.m3u", files="a.m3u"),
        ]
        for msg in bad:
            res = self.open(**msg)
            self.assertFalse(res["ok"], msg)
        self.assertEqual(self.started, [])

    def test_vlc_missing(self):
        with mock.patch.object(helper, "find_vlc", return_value=None):
            res = self.open(main="play.m3u", files=[{"name": "play.m3u", "text": M3U}])
        self.assertFalse(res["ok"])
        self.assertTrue(res["noVlc"])

    def test_old_folders_are_removed(self):
        root = os.path.join(self.tmp.name, "playlists")
        old = os.path.join(root, "old")
        os.makedirs(old)
        past = time.time() - 2 * helper.KEEP_SECONDS
        os.utime(old, (past, past))
        self.open(main="play.m3u", files=[{"name": "play.m3u", "text": M3U}])
        self.assertFalse(os.path.exists(old))


# What yt-dlp -J prints (only the parts the helper reads).
YT_INFO = {
    "title": "Cat\nvideo",
    "requested_formats": [
        {"url": "https://rr1.googlevideo.com/videoplayback?itag=137&sparams=a,b", "vcodec": "avc1",
         "http_headers": {"User-Agent": "Mozilla/5.0 Test", "Referer": "https://www.youtube.com/"}},
        {"url": "https://rr1.googlevideo.com/videoplayback?itag=140#frag", "vcodec": "none"},
    ],
}

FAKE_YTDLP = r'''
import json, os, sys
args = sys.argv[1:]
with open(os.environ["FAKE_LOG"], "a") as f:
    f.write(json.dumps(args) + "\n")
if "-U" in args:
    sys.exit(0)
url = args[-1]
if "broken" in url:
    sys.stderr.write("WARNING: something\nERROR: [generic] Unsupported URL: " + url + "\n")
    sys.exit(1)
print(os.environ["FAKE_INFO"])
'''


class SiteAction(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.started = []
        self.log = os.path.join(self.tmp.name, "calls.log")
        fake = os.path.join(self.tmp.name, "fake_ytdlp.py")
        with open(fake, "w") as f:
            f.write(FAKE_YTDLP)
        self.cfg = {"ytdlp_path": [sys.executable, fake], "js_runtime": "node:/opt/node"}
        env = {"FAKE_LOG": self.log, "FAKE_INFO": json.dumps(YT_INFO)}
        for p in (mock.patch.object(helper, "install_dir", return_value=self.tmp.name),
                  mock.patch.object(helper, "find_vlc", return_value=["/opt/vlc"]),
                  mock.patch.object(helper, "load_config", return_value=self.cfg),
                  mock.patch.dict(os.environ, env)):
            p.start()
            self.addCleanup(p.stop)

    def calls(self):
        with open(self.log) as f:
            return [json.loads(line) for line in f]

    def site(self, url, **extra):
        return helper.handle(dict({"action": "site", "url": url}, **extra), runner=self.started.append)

    def test_youtube_video_and_audio(self):
        res = self.site("https://www.youtube.com/watch?v=abc")
        self.assertTrue(res["ok"], res)
        self.assertTrue(res["direct"])
        self.assertEqual(self.started, [[
            "/opt/vlc", "https://rr1.googlevideo.com/videoplayback?itag=137&sparams=a,b",
            ":input-slave=https://rr1.googlevideo.com/videoplayback?itag=140",
            ":http-user-agent=Mozilla/5.0 Test", ":http-referrer=https://www.youtube.com/",
            ":meta-title=Cat video"]])
        (args,) = self.calls()
        self.assertEqual(args[-2:], ["--", "https://www.youtube.com/watch?v=abc"])
        self.assertIn("--no-playlist", args)
        self.assertEqual(args[args.index("--js-runtimes") + 1], "node:/opt/node")

    def test_other_sites_need_no_javascript_runtime(self):
        self.assertTrue(self.site("https://vimeo.com/123")["ok"])
        self.assertNotIn("--js-runtimes", self.calls()[0])

    def test_error_from_ytdlp(self):
        res = self.site("https://example.com/broken")
        self.assertFalse(res["ok"])
        self.assertEqual(res["error"], "[generic] Unsupported URL: https://example.com/broken")
        self.assertEqual(self.started, [])
        self.assertEqual(len(self.calls()), 1)  # a yt-dlp the user installed is not updated by us

    def test_our_ytdlp_updates_itself_and_tries_again(self):
        fake = self.cfg["ytdlp_path"]
        with mock.patch.object(helper, "find_ytdlp", return_value=(fake, True)):
            res = self.site("https://example.com/broken")
            self.assertFalse(res["ok"])
            self.assertEqual([c[-1] for c in self.calls()], ["https://example.com/broken", "-U",
                                                             "https://example.com/broken"])
            # a working play with an old copy starts an update in the background
            os.utime(os.path.join(self.tmp.name, "tools", "yt-dlp.checked"), (0, 0))
            with mock.patch.object(helper, "update_ytdlp") as update:
                self.assertTrue(self.site("https://vimeo.com/1")["ok"])
            update.assert_called_once_with(fake, wait=False)

    def test_refuses_bad_addresses(self):
        for url in ("file:///etc/passwd", "-U", "javascript:alert(1)", "https://a b", None, "x" * 5000):
            self.assertFalse(self.site(url)["ok"], url)
        self.assertEqual(self.started, [])

    def test_vlc_missing(self):
        with mock.patch.object(helper, "find_vlc", return_value=None):
            res = self.site("https://www.youtube.com/watch?v=abc")
        self.assertTrue(res["noVlc"])

    def test_ping_reports_features(self):
        res = helper.handle({"action": "ping"})
        self.assertIn("site", res["features"])
        self.assertEqual(res["tools"], {"ytdlp": True, "js": True})


class VlcItems(unittest.TestCase):
    def test_single_stream_and_playlists(self):
        main, opts = helper.vlc_items({"_type": "playlist", "entries": [
            None, {"url": "https://cdn.example/v.m3u8", "title": "One"}]})
        self.assertEqual((main, opts), ("https://cdn.example/v.m3u8", [":meta-title=One"]))

    def test_same_address_twice_needs_no_extra_audio(self):
        main, opts = helper.vlc_items({"requested_formats": [
            {"url": "https://cdn.example/x.mpd", "vcodec": "avc1"},
            {"url": "https://cdn.example/x.mpd", "vcodec": "none"}]})
        self.assertEqual((main, opts), ("https://cdn.example/x.mpd", []))

    def test_unplayable_answers(self):
        for info in ({"url": "file:///c:/x.mp4"}, {"url": "--extraintf=http"}, {},
                     {"_type": "playlist", "entries": []}, {"url": "https://a\nb"}):
            with self.assertRaises(helper.SiteError):
                helper.vlc_items(info)
        _, opts = helper.vlc_items({"url": "https://ok.example/v.mp4",
                                    "http_headers": {"Referer": "javascript:x"}})
        self.assertEqual(opts, [])


class ToolDownloads(unittest.TestCase):
    """yt-dlp and Deno come from their releases, checked against the published checksums."""

    def setUp(self):
        import hashlib
        import http.server
        import threading
        import zipfile
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        web = os.path.join(self.tmp.name, "web")
        os.makedirs(os.path.join(web, "ytdlp"))
        os.makedirs(os.path.join(web, "deno"))
        ytdlp = b"#!/bin/sh\necho yt-dlp\n"
        with open(os.path.join(web, "ytdlp", helper.ytdlp_asset()), "wb") as f:
            f.write(ytdlp)
        with open(os.path.join(web, "ytdlp", "SHA2-256SUMS"), "w") as f:
            f.write(f"{'0' * 64}  yt-dlp.tar.gz\n{hashlib.sha256(ytdlp).hexdigest()}  {helper.ytdlp_asset()}\n")
        zpath = os.path.join(web, "deno", helper.deno_asset())
        with zipfile.ZipFile(zpath, "w") as z:
            z.writestr(helper.exe_name("deno"), b"deno-binary")
        with open(zpath, "rb") as f:
            digest = hashlib.sha256(f.read()).hexdigest()
        with open(zpath + ".sha256sum", "w") as f:
            f.write(f"Algorithm : SHA256\nHash      : {digest.upper()}\n")

        class Quiet(http.server.SimpleHTTPRequestHandler):
            def __init__(self, *a, **k):
                super().__init__(*a, directory=web, **k)

            def log_message(self, *a):
                pass

        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Quiet)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        base = f"http://127.0.0.1:{server.server_address[1]}/"
        self.web = web
        for p in (mock.patch.object(helper, "install_dir", return_value=self.tmp.name),
                  mock.patch.dict(helper.DOWNLOADS, {"ytdlp": base + "ytdlp/", "deno": base + "deno/"}),
                  mock.patch.dict(os.environ, {"no_proxy": "127.0.0.1", "NO_PROXY": "127.0.0.1"})):
            p.start()
            self.addCleanup(p.stop)

    def test_downloads_and_checks(self):
        path = helper.download_tool("ytdlp")
        self.assertEqual(path, os.path.join(self.tmp.name, "tools", helper.exe_name("yt-dlp")))
        with open(path, "rb") as f:
            self.assertEqual(f.read(), b"#!/bin/sh\necho yt-dlp\n")
        self.assertFalse(helper.needs_update())
        self.assertEqual(helper.find_ytdlp({}), ([path], True))
        deno = helper.download_tool("deno")
        with open(deno, "rb") as f:
            self.assertEqual(f.read(), b"deno-binary")
        self.assertEqual(helper.find_js({}), "deno:" + deno)
        self.assertEqual(sorted(os.listdir(os.path.dirname(path))),
                         sorted([helper.exe_name("yt-dlp"), helper.exe_name("deno"), "yt-dlp.checked"]))

    def test_wrong_checksum_is_refused(self):
        with open(os.path.join(self.web, "ytdlp", helper.ytdlp_asset()), "ab") as f:
            f.write(b"tampered")
        with self.assertRaises(OSError):
            helper.download_tool("ytdlp")
        self.assertEqual(os.listdir(os.path.join(self.tmp.name, "tools")), [])


@unittest.skipIf(sys.platform.startswith("win") or sys.platform == "darwin", "Linux install layout")
class InstallLinux(unittest.TestCase):
    def test_install_and_uninstall(self):
        with tempfile.TemporaryDirectory() as home:
            env = dict(os.environ, HOME=home, XDG_DATA_HOME="")
            script = os.path.join(HELPER_DIR, "play_in_vlc_helper.py")
            res = subprocess.run([sys.executable, script, "--install", "--quiet"], env=env,
                                 capture_output=True, text=True, timeout=30)
            self.assertEqual(res.returncode, 0, res.stderr)
            man_path = os.path.join(home, ".mozilla", "native-messaging-hosts", "play_in_vlc.json")
            with open(man_path, encoding="utf-8") as f:
                man = json.load(f)
            self.assertEqual(man["allowed_extensions"], [helper.EXTENSION_ID])
            # Firefox would start this launcher with the manifest path and the add-on id
            proc = subprocess.run([man["path"], man_path, helper.EXTENSION_ID], input=frame({"action": "ping"}),
                                  capture_output=True, env=env, timeout=30)
            self.assertTrue(json.loads(proc.stdout[4:])["ok"])
            res = subprocess.run([sys.executable, script, "--uninstall", "--quiet"], env=env,
                                 capture_output=True, text=True, timeout=30)
            self.assertEqual(res.returncode, 0)
            self.assertFalse(os.path.exists(man_path))
            self.assertFalse(os.path.exists(os.path.join(home, ".local", "share", "play-in-vlc")))


if __name__ == "__main__":
    unittest.main()
