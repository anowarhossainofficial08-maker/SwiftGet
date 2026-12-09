"""Package the "Play in VLC" Firefox add-on and its helper.

    python tools/build_vlc_firefox.py [output-folder]

Writes (default folder: dist/):
    PlayInVLC-firefox.xpi   the add-on (zip with manifest.json at the root)
    PlayInVLC-helper.zip    the native helper + installers (needed once per computer)
"""

import os
import sys
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(ROOT, "vlc-extension")
HELPER = os.path.join(SRC, "native-host")


def _zip_folder(out, folder, prefix="", skip_dirs=()):
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for current, dirs, files in os.walk(folder):
            dirs[:] = sorted(d for d in dirs if d not in skip_dirs and d != "__pycache__")
            for name in sorted(files):
                if name.endswith(".pyc"):
                    continue
                path = os.path.join(current, name)
                rel = os.path.relpath(path, folder).replace(os.sep, "/")
                info = zipfile.ZipInfo.from_file(path, prefix + rel)
                info.compress_type = zipfile.ZIP_DEFLATED
                with open(path, "rb") as f:
                    z.writestr(info, f.read())
    return out


def build(out_dir):
    os.makedirs(out_dir, exist_ok=True)
    xpi = _zip_folder(os.path.join(out_dir, "PlayInVLC-firefox.xpi"), SRC, skip_dirs=("native-host",))
    helper = _zip_folder(os.path.join(out_dir, "PlayInVLC-helper.zip"), HELPER, prefix="PlayInVLC-helper/")
    return xpi, helper


if __name__ == "__main__":
    target = sys.argv[1] if len(sys.argv) > 1 else os.path.join(ROOT, "dist")
    for path in build(target):
        print(path)
