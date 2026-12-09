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
