"""Package the "Play in VLC" Firefox add-on.

    python tools/build_vlc_firefox.py [output-folder]

Writes PlayInVLC-firefox.xpi (default folder: dist/). This one file is what gets uploaded
to addons.mozilla.org; users only need that add-on and VLC.
"""

import os
import sys
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(ROOT, "vlc-extension")


def _zip_folder(out, folder):
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for current, dirs, files in os.walk(folder):
            dirs[:] = sorted(d for d in dirs if d != "__pycache__")
            for name in sorted(files):
                if name.endswith(".pyc"):
                    continue
                path = os.path.join(current, name)
                rel = os.path.relpath(path, folder).replace(os.sep, "/")
                info = zipfile.ZipInfo.from_file(path, rel)
                info.compress_type = zipfile.ZIP_DEFLATED
                with open(path, "rb") as f:
                    z.writestr(info, f.read())
    return out


def build(out_dir):
    os.makedirs(out_dir, exist_ok=True)
    return _zip_folder(os.path.join(out_dir, "PlayInVLC-firefox.xpi"), SRC)


if __name__ == "__main__":
    target = sys.argv[1] if len(sys.argv) > 1 else os.path.join(ROOT, "dist")
    print(build(target))
