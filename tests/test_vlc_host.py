import io
import json
import os
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

HOST_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "vlc-extension", "native-host")
sys.path.insert(0, HOST_DIR)

import play_in_vlc_host as host  # noqa: E402

VLC = ["/opt/vlc/vlc"]


class Messaging(unittest.TestCase):
    def test_round_trip(self):
        buf = io.BytesIO()
        host.write_message(buf, {"action": "ping", "text": "বাংলা"})
        buf.seek(0)
        self.assertEqual(host.read_message(buf), {"action": "ping", "text": "বাংলা"})
        self.assertIsNone(host.read_message(buf))  # end of input

    def test_process_answers_ping(self):
        payload = json.dumps({"action": "ping"}).encode()
        data = struct.pack("=I", len(payload)) + payload
        proc = subprocess.run([sys.executable, os.path.join(HOST_DIR, "play_in_vlc_host.py")],
                              input=data, capture_output=True, timeout=30)
        (length,) = struct.unpack("=I", proc.stdout[:4])
        reply = json.loads(proc.stdout[4:4 + length])
        self.assertTrue(reply["ok"])
        self.assertIn("vlc", reply)


class Helpers(unittest.TestCase):
    def test_looks_direct(self):
        self.assertTrue(host.looks_direct("https://cdn.example.com/a/movie.MP4?token=1"))
        self.assertTrue(host.looks_direct("https://x.example/live/index.m3u8"))
        self.assertFalse(host.looks_direct("https://www.youtube.com/watch?v=abc"))
        self.assertFalse(host.looks_direct("https://example.com/video/123"))

    def test_allowed_urls(self):
        self.assertTrue(host.is_allowed_url("https://example.com/v.mp4"))
        for bad in ("file:///etc/passwd", "--extraintf=http", ":sout=#file", "javascript:x", None,
                    "https://a.example/\n--x"):
            self.assertFalse(host.is_allowed_url(bad), bad)

    def test_format_selector(self):
        self.assertEqual(host.format_selector(0), "bv*+ba/b")
        self.assertIn("height<=720", host.format_selector("720"))

    def test_command_line(self):
        cmd = host.build_command(VLC, "https://x.example/v.m3u8", title="My  clip\n",
                                 referrer="https://x.example/page", user_agent="UA/1",
                                 audio="https://x.example/a.m4a", extra_args=["--fullscreen"])
        self.assertEqual(cmd[:3], VLC + ["--fullscreen", "https://x.example/v.m3u8"])
        self.assertIn(":meta-title=My clip", cmd)
        self.assertIn(":http-referrer=https://x.example/page", cmd)
        self.assertIn(":http-user-agent=UA/1", cmd)
        self.assertIn(":input-slave=https://x.example/a.m4a", cmd)


class YtdlpParsing(unittest.TestCase):
    def test_separate_video_and_audio(self):
        info = {"title": "Clip", "requested_formats": [
            {"url": "https://v.example/video", "vcodec": "avc1", "acodec": "none",
             "http_headers": {"User-Agent": "UA", "Referer": "https://site.example/"}},
            {"url": "https://v.example/audio", "vcodec": "none", "acodec": "mp4a"},
        ]}
        media = host.parse_ytdlp_info(info)
        self.assertEqual(media["video"], "https://v.example/video")
        self.assertEqual(media["audio"], "https://v.example/audio")
        self.assertEqual(media["headers"]["User-Agent"], "UA")
        self.assertEqual(media["title"], "Clip")

    def test_single_file(self):
        media = host.parse_ytdlp_info({"title": "T", "url": "https://v.example/x.mp4"})
        self.assertEqual(media["video"], "https://v.example/x.mp4")
        self.assertIsNone(media["audio"])

    def test_no_url(self):
        with self.assertRaises(ValueError):
            host.parse_ytdlp_info({"title": "T"})


class PlayAction(unittest.TestCase):
    def setUp(self):
        self.started = []
        patches = [mock.patch.object(host, "find_vlc", return_value=VLC),
                   mock.patch.object(host, "load_config", return_value={})]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def run_play(self, **msg):
        return host.handle(dict({"action": "play"}, **msg), runner=self.started.append)

    def test_direct_file_skips_ytdlp(self):
        with mock.patch.object(host, "resolve_with_ytdlp") as resolve:
            res = self.run_play(url="https://cdn.example/v.mp4", resolve=True, title="V")
        resolve.assert_not_called()
        self.assertEqual(res["method"], "direct")
        self.assertEqual(self.started[0][1], "https://cdn.example/v.mp4")

    def test_page_resolved_with_ytdlp(self):
        media = {"video": "https://g.example/v", "audio": "https://g.example/a",
                 "headers": {"User-Agent": "UA2"}, "title": "From yt-dlp"}
        with mock.patch.object(host, "find_ytdlp", return_value=["yt-dlp"]), \
                mock.patch.object(host, "resolve_with_ytdlp", return_value=media):
            res = self.run_play(url="https://www.youtube.com/watch?v=abc", resolve=True, maxHeight=720)
        self.assertEqual(res["method"], "yt-dlp")
        cmd = self.started[0]
        self.assertEqual(cmd[1], "https://g.example/v")
        self.assertIn(":input-slave=https://g.example/a", cmd)
        self.assertIn(":http-user-agent=UA2", cmd)
        self.assertIn(":http-referrer=https://www.youtube.com/watch?v=abc", cmd)

    def test_ytdlp_failure_uses_detected_stream(self):
        with mock.patch.object(host, "find_ytdlp", return_value=["yt-dlp"]), \
                mock.patch.object(host, "resolve_with_ytdlp", side_effect=RuntimeError("Unsupported URL")):
            res = self.run_play(url="https://site.example/watch/1", resolve=True,
                                fallbacks=["https://cdn.example/master.m3u8", "file:///bad"])
        self.assertEqual(res["method"], "fallback")
        self.assertEqual(self.started[0][1], "https://cdn.example/master.m3u8")
        self.assertIn(":http-referrer=https://site.example/watch/1", self.started[0])

    def test_without_ytdlp_page_goes_to_vlc_with_warning(self):
        with mock.patch.object(host, "find_ytdlp", return_value=None):
            res = self.run_play(url="https://www.youtube.com/watch?v=abc", resolve=True)
        self.assertTrue(res["ok"])
        self.assertIn("yt-dlp", res["warning"])
        self.assertEqual(self.started[0][1], "https://www.youtube.com/watch?v=abc")

    def test_refuses_local_files_and_options(self):
        for url in ("file:///etc/passwd", "--extraintf=http"):
            res = self.run_play(url=url)
            self.assertFalse(res["ok"])
        self.assertEqual(self.started, [])

    def test_vlc_missing(self):
        with mock.patch.object(host, "find_vlc", return_value=None):
            res = self.run_play(url="https://cdn.example/v.mp4")
        self.assertFalse(res["ok"])
        self.assertIn("VLC was not found", res["error"])


class Config(unittest.TestCase):
    def test_custom_vlc_path(self):
        with tempfile.TemporaryDirectory() as d:
            exe = os.path.join(d, "vlc")
            open(exe, "w").close()
            self.assertEqual(host.find_vlc({"vlc_path": exe}), [exe])
            self.assertIsNone(host.find_vlc({"vlc_path": os.path.join(d, "missing")}))


if __name__ == "__main__":
    unittest.main()
