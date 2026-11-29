"""Stand-ins for ParlorNet Play's files, for the tests of the Play extension: a page with the meta tags the
extension fills in, and small files of each kind the release has, so the tests need neither the release nor the
network. use() makes them once and points PARLOR_PLAY_FILES at them, for the extensions the tests start."""
import atexit
import json
import os
import shutil
import tempfile

# the files of a release of eric-cgn/parlornet-opengl, which adapters/play.json pins
FILES = ("index.html", "play.js", "play.wasm", "play.css", "sw.js", "manifest.webmanifest", "icon.svg",
         "icon-180.png", "icon-192.png", "icon-512.png")
PAGE = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="pn-classic" content="">
<meta name="pn-push" content="">
<title>ParlorNet Play</title>
<link rel="icon" href="icon.svg" type="image/svg+xml">
<link rel="apple-touch-icon" href="icon-180.png">
<link rel="manifest" href="manifest.webmanifest">
<link rel="stylesheet" href="play.css">
</head>
<body>
<canvas id="pn" tabindex="0"></canvas>
<p id="pn-nogl" class="pn-msg" hidden>Needs WebGL. <a class="pn-plain" href="/welcome.htm">Use the plain web pages</a></p>
<noscript><p class="pn-msg">Needs JavaScript and WebGL. <a class="pn-plain" href="/welcome.htm">Use the plain web pages</a></p></noscript>
<script src="play.js"></script>
</body>
</html>
"""
_folder = None


def use():
    """The folder of stand-ins, made once, and PARLOR_PLAY_FILES set to it."""
    global _folder
    if _folder is None:
        _folder = tempfile.mkdtemp(prefix="pnplay")
        atexit.register(shutil.rmtree, _folder, True)
        for name in FILES:
            if name == "index.html":
                data = PAGE.encode()
            elif name == "manifest.webmanifest":
                data = json.dumps({"name": "ParlorNet Play", "display": "standalone", "scope": "./",
                                   "start_url": "./"}).encode()
            elif name == "play.wasm":
                data = b"\0asm\1\0\0\0"
            else:
                data = ("/* %s */\n" % name).encode()
            with open(os.path.join(_folder, name), "wb") as f:
                f.write(data)
    os.environ["PARLOR_PLAY_FILES"] = _folder
    return _folder
