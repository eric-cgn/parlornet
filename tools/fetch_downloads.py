"""Fetch the docs site's downloads from the GitHub Releases that docsite/downloads.json pins, or from the
repository's source at the pinned tag for a file the manifest gives a path, and check each one's SHA-256, into
build/downloads/ (git-ignored), where tools/build_docs.py finds them. The docs workflow runs it before it builds
the site.

    python3 tools/fetch_downloads.py              # into build/downloads (or PARLOR_DOWNLOADS)
    python3 tools/fetch_downloads.py --out DIR

A file already there with the pinned SHA-256 is kept. A file that cannot be fetched (most often a release that has
not been published yet) or whose SHA-256 differs is named with its repository, tag and address, nothing is written
for it, and the tool exits with status 1. A request that fails for a reason that may pass (any server error, an
unusual status code, a refused or reset connection, a timeout, a body cut short) is tried again after 1, 2, 4 and
8 seconds, five attempts in all. A client error such as 404 is final at once, and a file with the wrong SHA-256 is
never kept and never fetched a second time.
"""
import argparse
import hashlib
import http.client
import os
import sys
import time
import urllib.error
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from docsite import downloads  # noqa: E402

TIMEOUT = 60
ATTEMPTS = 5            # tries for one file
FIRST_WAIT = 1.0        # seconds before the second try; each wait after it is twice the one before


def may_pass(code):
    """Whether a reply with this HTTP status may come out differently a moment later: the 5xx replies, the codes
    no standard has, and "request timeout", "too early" and "too many requests". The other client errors are
    final."""
    return code in (408, 425, 429) or not 400 <= code < 500


def download(url, opener, sleep):
    """The bytes at url, trying up to ATTEMPTS times with waits of 1, 2, 4 and 8 seconds. Returns (data, None, 0),
    or (None, why, code) when the last try failed or the reply said it would never work (code is the HTTP status,
    or 0 for another failure)."""
    wait = FIRST_WAIT
    for attempt in range(1, ATTEMPTS + 1):
        try:
            with opener(url, timeout=TIMEOUT) as r:
                return r.read(), None, 0
        except urllib.error.HTTPError as err:
            err.close()
            why, code = "HTTP %d" % err.code, err.code
            if not may_pass(code):
                return None, why, code
        except (urllib.error.URLError, http.client.HTTPException, OSError) as err:
            why, code = str(err) or type(err).__name__, 0
        if attempt == ATTEMPTS:
            return None, "%s, after %d attempts" % (why, ATTEMPTS), code
        sleep(wait)
        wait *= 2


def fetch(entries, out, opener=urllib.request.urlopen, sleep=time.sleep):
    """Fetch each entry into out. Returns the list of problems (empty when every file is there and checked)."""
    os.makedirs(out, exist_ok=True)
    problems = []
    for e in entries:
        path = os.path.join(out, e["file"])
        if os.path.isfile(path):
            with open(path, "rb") as f:
                if hashlib.sha256(f.read()).hexdigest() == e["sha256"]:
                    continue
        url = downloads.source_url(e)
        data, why, code = download(url, opener, sleep)
        if data is None:
            if code == 404 and "path" in e:
                problems.append("%s: not found (HTTP 404). The tag %s of %s has no file %s: push that tag to "
                                "github.com/%s before the docs site is built" % (url, e["tag"], e["repo"], e["path"],
                                                                                e["repo"]))
            elif code == 404:
                problems.append("%s: not found (HTTP 404). The release %s of %s is not published, or it has no "
                                "file %s: publish that release (push the tag %s to github.com/%s and let its "
                                "release workflow finish) before the docs site is built"
                                % (url, e["tag"], e["repo"], e["file"], e["tag"], e["repo"]))
            else:
                problems.append("%s: %s fetching %s" % (url, why, downloads.describe(e)))
            continue
        got = hashlib.sha256(data).hexdigest()
        if got != e["sha256"]:
            problems.append("%s: SHA-256 %s, but docsite/downloads.json pins %s for %s; not written"
                            % (url, got, e["sha256"], downloads.describe(e)))
            continue
        tmp = path + ".part"
        with open(tmp, "wb") as f:
            f.write(data)
        os.replace(tmp, path)
    return problems


def main(argv=None):
    ap = argparse.ArgumentParser(prog="fetch_downloads", description="Fetch the docs site's pinned downloads")
    ap.add_argument("--out", default=downloads.folder(), help="the folder to write (default: build/downloads)")
    ap.add_argument("--manifest", default=downloads.manifest_path(), help="the manifest (docsite/downloads.json)")
    a = ap.parse_args(argv)
    entries = downloads.entries(a.manifest)
    problems = fetch(entries, a.out)
    for p in problems:
        print("fetch_downloads: " + p, file=sys.stderr)
    if problems:
        print("fetch_downloads: %d of %d files missing; the docs site is not built without them"
              % (len(problems), len(entries)), file=sys.stderr)
        return 1
    print("fetch_downloads: %d files in %s, each with its pinned SHA-256" % (len(entries), a.out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
