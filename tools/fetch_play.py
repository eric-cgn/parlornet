"""Fetch ParlorNet Play's files from the GitHub Release that adapters/play.json pins, and check each one's SHA-256,
into a folder the Play extension serves at /play/ (adapters/playserver.py, --files). The Dockerfile runs it while
it builds the image, and anyone running the parlor from its source runs it once.

    python3 tools/fetch_play.py                   # into build/play (or PARLOR_PLAY_FILES)
    python3 tools/fetch_play.py --out DIR

A file already there with the pinned SHA-256 is kept. A request that fails for a reason that may pass (any server
error, an unusual status code, a refused or reset connection, a timeout, a body cut short) is tried again after 1,
2, 4 and 8 seconds, five attempts in all. A reply that says the file is not there (404 and the other client errors)
is not tried again. A file that cannot be fetched, or whose SHA-256 differs from the one pinned, is named with the
release and its address, nothing is written for it, and the tool exits with status 1. A file with the wrong SHA-256
is never kept and never fetched a second time. The tool uses the standard library only, so it runs in a bare Python
image.
"""
import argparse
import hashlib
import http.client
import json
import os
import sys
import time
import urllib.error
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TIMEOUT = 60
ATTEMPTS = 5            # tries for one file
FIRST_WAIT = 1.0        # seconds before the second try; each wait after it is twice the one before


def manifest_path():
    return os.path.join(ROOT, "adapters", "play.json")


def load(path):
    """The manifest: {repo, tag, files: [{file, sha256}]}, checked for its shape."""
    with open(path, encoding="utf-8") as f:
        m = json.load(f)
    if not isinstance(m.get("repo"), str) or not isinstance(m.get("tag"), str) or not m.get("files"):
        raise ValueError("%s needs a repo, a tag and files" % path)
    for e in m["files"]:
        if not isinstance(e.get("file"), str) or "/" in e["file"] or len(e.get("sha256", "")) != 64:
            raise ValueError("%s: each file needs a plain name and a SHA-256" % path)
    return m


def url_of(m, name):
    return "https://github.com/%s/releases/download/%s/%s" % (m["repo"], m["tag"], name)


def may_pass(code):
    """Whether a reply with this HTTP status may come out differently a moment later. The client errors say the
    request is wrong or the file is not there (404), so they are final, except for "request timeout", "too early"
    and "too many requests". Everything else is tried again: the 5xx replies and the codes no standard has."""
    return code in (408, 425, 429) or not 400 <= code < 500


def download(url, opener, sleep):
    """The bytes at url, trying up to ATTEMPTS times with waits of 1, 2, 4 and 8 seconds. Returns (data, None), or
    (None, why) when the last try failed or the first reply said it would never work."""
    wait = FIRST_WAIT
    for attempt in range(1, ATTEMPTS + 1):
        try:
            with opener(url, timeout=TIMEOUT) as r:
                return r.read(), None
        except urllib.error.HTTPError as err:
            err.close()
            why = "HTTP %d" % err.code
            if not may_pass(err.code):
                return None, why
        except (urllib.error.URLError, http.client.HTTPException, OSError) as err:
            why = str(err) or type(err).__name__
        if attempt == ATTEMPTS:
            return None, "%s, after %d attempts" % (why, ATTEMPTS)
        sleep(wait)
        wait *= 2


def fetch(m, out, opener=urllib.request.urlopen, sleep=time.sleep):
    """Fetch each file into out. Returns the list of problems (empty when every file is there and checked)."""
    os.makedirs(out, exist_ok=True)
    problems = []
    for e in m["files"]:
        path = os.path.join(out, e["file"])
        if os.path.isfile(path):
            with open(path, "rb") as f:
                if hashlib.sha256(f.read()).hexdigest() == e["sha256"]:
                    continue
        url = url_of(m, e["file"])
        data, why = download(url, opener, sleep)
        if data is None:
            if why == "HTTP 404":
                why += (". The release %s of %s may not be published, or it has no file %s"
                        % (m["tag"], m["repo"], e["file"]))
            problems.append("%s: %s" % (url, why))
            continue
        got = hashlib.sha256(data).hexdigest()
        if got != e["sha256"]:
            problems.append("%s: SHA-256 %s, but adapters/play.json pins %s; not written" % (url, got, e["sha256"]))
            continue
        tmp = path + ".part"
        with open(tmp, "wb") as f:
            f.write(data)
        os.replace(tmp, path)
    return problems


def main(argv=None):
    ap = argparse.ArgumentParser(prog="fetch_play", description="Fetch ParlorNet Play's pinned files")
    ap.add_argument("--out", default=os.environ.get("PARLOR_PLAY_FILES") or os.path.join(ROOT, "build", "play"),
                    help="the folder to write (default: build/play)")
    ap.add_argument("--manifest", default=manifest_path(), help="the manifest (adapters/play.json)")
    a = ap.parse_args(argv)
    m = load(a.manifest)
    problems = fetch(m, a.out)
    for p in problems:
        print("fetch_play: " + p, file=sys.stderr)
    if problems:
        print("fetch_play: %d of %d files missing" % (len(problems), len(m["files"])), file=sys.stderr)
        return 1
    print("fetch_play: %d files of %s %s in %s" % (len(m["files"]), m["repo"], m["tag"], a.out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
