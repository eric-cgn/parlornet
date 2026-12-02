"""The Play extension: ParlorNet Play, the modern client for today's browsers and phones
(docs/modern-client.md), on its own port, 6513, apart from the web extension's HTML 3.2 pages on 6500.
Either runs without the other.

It answers under /play/ only:

- the client's files, as they are: a release of eric-cgn/parlornet-opengl, which adapters/play.json pins with
  each file's SHA-256 and tools/fetch_play.py fetches into a folder (--files, PARLOR_PLAY_FILES, by default
  build/play); then /play/palette.json (the Grid Words presets, adapters/palette.py) and
  /play/rummytile-colours.json (the Rummy Tile presets, adapters/rtpalette.py). Each comes with a
  Content-Security-Policy that allows only this site's own files, its WebSocket and the program's
  WebAssembly;
- /play/ws, PARLORNET/1 over a WebSocket (adapters/wsbridge.py; docs/protocol.md, WebSocket);
- index.html names the classic pages (the web extension's) by their full address, since they are another site
  now. That is the web site's own address when --web-url gives one, and otherwise http://<this host>:<the
  port the web extension declared>/. While the web extension does not run (it is not in the core's SERVICES),
  the page has none and hides its links to them;
- while the site has a terms and privacy page, index.html also has the meta tag pn-terms, with that page's
  address (the core's SERVICES names it in a TERMS line), for the sign-in and Settings screens to link to;
- POST /play/push, the page's requests about push notifications (adapters/playpush.py,
  docs/play-notifications.md): this browser's subscription on or off, and which notices the player wants;
  index.html carries the extension's VAPID public key in its meta tag pn-push while push is on;
- POST /play/session, which trades the one-time handle a sign-in over the WebSocket gave (HANDLE) for this
  extension's own session cookie, pnplay (Path=/play/, HttpOnly, SameSite=Strict), so a reload resumes with
  SESSION alone. The handle KEY NEW gave (Stay signed in) sets the key cookie, pnplaykey, the same way but kept
  90 days, and a session made while that cookie is there sets it again, so its 90 days start over. out=1 clears both. The web extension's cookies (pn, pnkey) are never read or set here.

It speaks plain HTTP and is meant to sit behind a reverse proxy that terminates TLS (deploy/README.md):

- --public-url (the setting play.public_url, PARLOR_PLAY_URL) is the address players open, such as
  https://games.example.org/play/. The WebSocket's Origin must then be that URL's origin, the cookie is Secure
  when it is https, and the port declared to the core is that URL's port. Without it, the Origin must name
  the host and port of the Host header, as a page loaded straight from this port does.
- --web-url (the setting web.public_url, PARLOR_WEB_URL, the same one the web extension reads) is the web
  site's own address, such as https://games.example.org/. With it, every address that this extension gives
  a player for the plain web pages, the terms page included, is that address plus the page, with no port.
  Without it, they are the host name and the port that the web extension declared to the core.
- --proxies (play.proxies, PARLOR_PLAY_PROXIES) lists the proxies' addresses or networks. For a request from
  one of them, the client is the last address in X-Forwarded-For that is not a proxy (SOURCE to the core, and
  the per-address limits), and X-Forwarded-Proto says whether the browser came over https. From any other
  address those headers are ignored and the peer is the client.

It never sends Strict-Transport-Security: that would hold for every port of the name, and the 1997 pages
on the same name are plain HTTP for browsers that know nothing else.

Push notifications need the public https URL, a contact (--push-contact, the setting play.push_contact,
PARLOR_PLAY_PUSH_CONTACT: the operator's mailto: or https: address, which push services may use) and a data
directory (--data, PARLOR_PLAY_DATA) for the subscriptions and the VAPID key; without any of them they are off.

    python3 -m adapters.playserver --core 127.0.0.1:6590 --key /data/frontends/play.key --port 6513 \\
        --host 0.0.0.0 --public-url https://games.example.org/play/ --web-url https://games.example.org/ \\
        --proxies 172.30.4.1 --data /data/play \\
        --push-contact mailto:operator@example.org --files /app/play
"""
import argparse
import asyncio
import hashlib
import html
import json
import os
import re
import sys
import time
from urllib.parse import parse_qs, urlsplit

from parlord.accounts import proxy_list, trusted_proxy

from .common import CoreClient, CoreError, addr_key, forwarded_client, keepalive, parse_services, peer_addr, terms_of
from . import declare
from . import palette as PAL
from . import playpush
from . import rtpalette as RTPAL
from . import wsbridge

# The protocol this extension serves, declared to the core (adapters/declare.py): key, name, description.
PROTOCOL = ("HTTPS", "ParlorNet Play", "The modern client for today's browsers and phones")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DIR = os.environ.get("PARLOR_PLAY_FILES") or os.path.join(ROOT, "build", "play")    # --files
FILE_RE = re.compile(r"^/play/([a-z0-9][a-z0-9-]{0,40}\.(?:html|js|css|svg|png|ico|webmanifest|wasm))\Z")
TYPES = {"html": "text/html; charset=utf-8", "js": "text/javascript; charset=utf-8",
         "css": "text/css; charset=utf-8", "svg": "image/svg+xml", "png": "image/png", "ico": "image/x-icon",
         "webmanifest": "application/manifest+json", "wasm": "application/wasm"}
# The pages of /play/ load nothing from anywhere else: their own scripts, styles and images, the program's
# WebAssembly (which script-src allows to be compiled with 'wasm-unsafe-eval') and the WebSocket.
HEADERS = ("Content-Security-Policy: default-src 'self'; script-src 'self' 'wasm-unsafe-eval'; style-src 'self'; "
           "img-src 'self' data: blob:; connect-src 'self' ws: wss:; frame-ancestors 'none'; "
           "base-uri 'none'; form-action 'none'\r\nX-Content-Type-Options: nosniff\r\n"
           "Referrer-Policy: no-referrer\r\n")
COOKIE = "pnplay"
KEY_COOKIE = "pnplaykey"    # Stay signed in: name.key, the core's sign-in key for this browser
KEY_COOKIE_SECS = 90 * 86400     # as long as the core keeps a key unused (keys.idle_secs); each sign-in with it starts them again
KEY_COOKIE_RE = re.compile(r"^([A-Za-z0-9_-]{1,12})\.([A-Za-z0-9_-]{22})\Z")
COOKIE_PATH = "/play/"
SID_RE = re.compile(r"^[A-Za-z0-9_-]{22}\Z")
HOST_RE = re.compile(r"^(?:[a-z0-9](?:[a-z0-9-]{0,62})(?:\.[a-z0-9-]{1,63})*\.?|\[[0-9a-f:.]{2,45}\])(?::\d{1,5})?\Z")
MAX_REQUESTS = 80           # requests in progress (an open WebSocket is not one: the bridge counts those)
REQUESTS_PER_ADDR = 20      # ... from one client address
HEAD_SECS = 10              # to send a request's head
MAX_HEAD = 8192
MAX_BODY = 512
MAX_PUSH_BODY = 2048        # POST /play/push: a push service's address and the browser's keys
GOOD_SECS = 86400           # how long a session id that resumed is remembered (session.max_secs)
SES_FAIL_LIMIT = (10, 600)  # failed resumes per client address in that many seconds, then no more tries
PRL_SECS = 30               # the core's list of services (SERVICES), for the web extension's port, is asked again
WEB_KEY = "HTTP"            # the web extension's protocol key (web.PROTOCOL)
CLASSIC_META = '<meta name="pn-classic" content="">'      # in index.html: the classic pages' address goes here
PUSH_META = '<meta name="pn-push" content="">'            # ... and the VAPID public key, while push is on
TERMS_META = '<meta name="pn-terms" content="%s">'       # added after CLASSIC_META while the site has a terms page
TERMS_PAGE = "terms.htm"                                 # the terms page's place on the web site (parlord.core.TERMS_PATH)
CLASSIC_LINKS = ("welcome.htm",)                         # index.html's links to them (href="/welcome.htm")
REASONS = {101: "Switching Protocols", 200: "OK", 302: "Found", 400: "Bad Request", 403: "Forbidden",
           404: "Not Found", 405: "Method Not Allowed", 426: "Upgrade Required", 503: "Service Unavailable"}
_cache = {}


def play_file(path):
    """A file of the modern client for a path under /play/ -> (bytes, content type), or None."""
    if path in ("/play/", "/play/index.html"):
        path = "/play/index.html"
    m = FILE_RE.match(path)
    if not m:
        return None
    full = os.path.join(DIR, m.group(1))
    try:
        st = os.stat(full)
    except OSError:
        return None
    hit = _cache.get(full)
    if not hit or hit[0] != st.st_mtime_ns:
        with open(full, "rb") as f:
            hit = _cache[full] = (st.st_mtime_ns, f.read())
    return hit[1], TYPES[m.group(1).rsplit(".", 1)[1]]


def respond(status, body=b"", ctype="text/plain; charset=utf-8", extra=""):
    if isinstance(body, str):
        body = body.encode("ascii", "replace")
    head = ("HTTP/1.1 %d %s\r\nServer: parlornet-play\r\nContent-Type: %s\r\nContent-Length: %d\r\n"
            "Connection: close\r\n%s\r\n" % (status, REASONS.get(status, "OK"), ctype, len(body), extra))
    return head.encode("ascii") + body


def public_url(text):
    """play.public_url -> (the URL, its origin), or ("", "") when it is empty. It must be http or https on
    a host name or address, at /play/ (the client's own paths start there); a bare origin gets /play/.
    ValueError otherwise."""
    text = (text or "").strip()
    if not text:
        return "", ""
    u = urlsplit(text)
    host = (u.netloc or "").lower()
    if (u.scheme not in ("http", "https") or "@" in host or not HOST_RE.match(host) or u.query or u.fragment
            or u.path not in ("", "/", "/play", "/play/")):
        raise ValueError("play.public_url is an address like https://games.example.org/play/")
    default = {"http": 80, "https": 443}[u.scheme]
    if host.endswith(":%d" % default):
        host = host[:-len(":%d" % default)]
    origin = "%s://%s" % (u.scheme, host)
    return origin + "/play/", origin


def web_url(text):
    """web.public_url -> the web site's address with a closing slash, or "" when it is empty. It is an http or
    https address on a host name or address, with an optional path and no query or fragment. ValueError
    otherwise."""
    text = (text or "").strip()
    if not text:
        return ""
    u = urlsplit(text)
    if (not re.match(r"^https?://[A-Za-z0-9.:\[\]-]+(/[^\s<>\"]*)?\Z", text) or u.query or u.fragment
            or "?" in text or "#" in text):
        raise ValueError("web.public_url is an address like https://games.example.org/")
    return text if text.endswith("/") else text + "/"


def url_port(url):
    """The port of a public URL (its scheme's own when it names none)."""
    u = urlsplit(url)
    return u.port or (443 if u.scheme == "https" else 80)


def parse_head(raw):
    """A request's head -> (method, target, version, headers), or None if it is not well formed. A header
    sent twice is joined with commas (X-Forwarded-For)."""
    lines = raw.decode("latin-1")[:-4].split("\r\n")
    parts = lines[0].split()
    if len(parts) != 3 or any(c in l for l in lines for c in "\r\n\0"):
        return None
    headers = {}
    for l in lines[1:]:
        k, sep, v = l.partition(":")
        if not sep:
            return None
        k, v = k.strip().lower(), v.strip()
        headers[k] = headers[k] + ", " + v if k in headers else v
    return parts[0], parts[1], parts[2], headers


class Play:
    def __init__(self, core_host, core_port, key_file=None, url="", proxies=(), data_dir="", push_contact="",
                 push_hosts=(), web=""):
        self.core_host, self.core_port = core_host, core_port
        self.key_file = key_file or CoreClient.key_file
        self.url, self.origin = public_url(url)
        self.proxies = list(proxies)
        self.web = web_url(web)     # the web site's own address (web.public_url), "" when it has none
        self.active = 0
        self.active_by = {}         # client address -> requests in progress
        self.ses_fails = {}         # client address -> [times of failed resumes]
        self.good = {}              # SHA-256 of a session id that resumed here -> when it last did
        self.bridge = wsbridge.Bridge(self)
        self.web_port, self.prl_when = None, 0.0     # the web extension's port, from SERVICES; when it was asked
        self.terms_url = ""         # the terms and privacy page's address, from SERVICES ("" without one)
        self.push = playpush.Push(self, data_dir, push_contact, push_hosts)

    # ---- what the bridge asks of its server -------------------------------------------------------
    async def connect(self, req=None):
        """A connection to the core; with a request, the core is told the client's address (SRC)."""
        core = await CoreClient.connect(self.core_host, self.core_port, self.key_file)
        if req is not None:
            await core.source(req.get("peer"))
        return core

    def resume_allowed(self, addr, sid=None):
        """Failed resumes are counted per client address; past the limit no more are tried for a while,
        except for a session id that has resumed here before (so junk from one address behind a shared NAT
        does not sign out the others there)."""
        n, secs = SES_FAIL_LIMIT
        now = time.time()
        q = [t for t in self.ses_fails.get(addr, []) if now - t < secs]
        if q:
            self.ses_fails[addr] = q
        else:
            self.ses_fails.pop(addr, None)
        if len(q) < n:
            return True
        seen = self.good.get(hashlib.sha256(sid.encode("ascii", "replace")).hexdigest()) if sid else None
        return seen is not None and now - seen < GOOD_SECS

    def note_resumed(self, sid):
        """A session id that resumed (or was just issued) here: it may resume even past its address's limit."""
        if sid:
            now = time.time()
            if len(self.good) > 20000:
                self.good = {k: t for k, t in self.good.items() if now - t < GOOD_SECS}
            self.good[hashlib.sha256(sid.encode("ascii", "replace")).hexdigest()] = now

    def note_failed_resume(self, addr, sid):
        self.ses_fails.setdefault(addr, []).append(time.time())
        if sid:
            self.good.pop(hashlib.sha256(sid.encode("ascii", "replace")).hexdigest(), None)

    # ---- the client behind a proxy, the origin, the cookie ------------------------------------------
    def trusted(self, ip):
        return trusted_proxy(ip, self.proxies)

    def client(self, peer, headers):
        """(the client's address, the scheme it came over or None): common.forwarded_client with
        play.proxies."""
        return forwarded_client(peer, headers, self.proxies)

    def origin_ok(self, origin, host, proto=None):
        """The public URL's origin when there is one; else the host and port of the Host header (and the
        scheme a trusted proxy names, if it names one)."""
        if self.origin:
            return origin == self.origin
        m = re.match(r"^(https?)://([^/]+)\Z", origin)
        return bool(m and len(host) <= 260 and HOST_RE.match(host) and m.group(2) == host
                    and (proto is None or m.group(1) == proto))

    def secure(self, req):
        """Whether the cookie is Secure: the public URL is https, or (without one) a trusted proxy says the
        browser came over https."""
        return self.url.startswith("https:") if self.url else req["proto"] == "https"

    def cookie(self, req, sid):
        attrs = "; Path=%s; HttpOnly; SameSite=Strict%s" % (COOKIE_PATH, "; Secure" if self.secure(req) else "")
        if sid:
            return "Set-Cookie: %s=%s%s\r\n" % (COOKIE, sid, attrs)
        return "Set-Cookie: %s=%s; Max-Age=0\r\n" % (COOKIE, attrs)

    def key_cookie(self, req, value):
        """Stay signed in: name.key in a cookie of its own, kept 90 days, for /play/ only (None: cleared)."""
        attrs = "; Path=%s; HttpOnly; SameSite=Strict%s" % (COOKIE_PATH, "; Secure" if self.secure(req) else "")
        if value:
            return "Set-Cookie: %s=%s; Max-Age=%d%s\r\n" % (KEY_COOKIE, value, KEY_COOKIE_SECS, attrs)
        return "Set-Cookie: %s=%s; Max-Age=0\r\n" % (KEY_COOKIE, attrs)

    @staticmethod
    def cookie_key(headers):
        """(name, key) from the Stay signed in cookie, or None."""
        for part in headers.get("cookie", "").split(";"):
            k, _, v = part.strip().partition("=")
            m = KEY_COOKIE_RE.match(v) if k == KEY_COOKIE else None
            if m:
                return m.group(1), m.group(2)
        return None

    @staticmethod
    def cookie_sid(headers):
        for part in headers.get("cookie", "").split(";"):
            k, _, v = part.strip().partition("=")
            if k == COOKIE and SID_RE.match(v):
                return v
        return None

    # ---- the classic pages ----------------------------------------------------------------------------
    async def classic(self, req):
        """The classic pages' address while the web extension runs, else "". It is the web site's own address
        (web.public_url) when that is set. Otherwise it is http://host:port/, with the Play URL's host or the
        Host header's name and the port the web extension declared."""
        if time.time() - self.prl_when > PRL_SECS:
            self.prl_when = time.time()
            try:
                core = await self.connect()
                try:
                    data, final = await core.req("SERVICES")
                finally:
                    core.close()
                if final.startswith("OK"):
                    self.web_port = next((port for key, port, _, _ in parse_services(data)["list"] if key == WEB_KEY),
                                         None)
                    self.terms_url = terms_of(data)
            except (OSError, asyncio.TimeoutError, CoreError):
                pass
        if self.web_port and self.web:
            return self.web
        host = urlsplit(self.url).netloc if self.url else req["headers"].get("host", "").strip().lower()
        if not self.web_port or len(host) > 260 or not HOST_RE.match(host):
            return ""
        name = host if host.endswith("]") else host.rsplit(":", 1)[0] if ":" in host else host
        return "http://%s:%d/" % (name, self.web_port)

    async def index(self, req, data):
        """index.html with the classic pages' address in its meta tag and its links, and the push key."""
        base = await self.classic(req)
        terms = self.web + TERMS_PAGE if self.web and self.terms_url else self.terms_url     # no port with --web-url
        text = data.decode("utf-8").replace(CLASSIC_META, '<meta name="pn-classic" content="%s">' % html.escape(base)
                                            + (("\n" + TERMS_META % html.escape(terms)) if terms else ""))
        text = text.replace(PUSH_META, '<meta name="pn-push" content="%s">' % self.push.public)
        if base:
            for page in CLASSIC_LINKS:
                text = text.replace('href="/%s"' % page, 'href="%s%s"' % (html.escape(base), page))
        return text.encode("utf-8")

    # ---- requests ----------------------------------------------------------------------------------
    async def route(self, req):
        path = req["path"]
        if path in ("/", "/play"):
            return respond(302, "/play/", extra="Location: %s\r\n" % (self.url or "/play/"))
        if path == "/play/palette.json":
            return respond(200, PAL.client_json(), "application/json", extra="Cache-Control: no-cache\r\n" + HEADERS)
        if path == "/play/rummytile-colours.json":
            return respond(200, RTPAL.client_json(), "application/json", extra="Cache-Control: no-cache\r\n" + HEADERS)
        if path == "/play/session":
            return self.session(req)
        if path == "/play/push":
            return await self.push_request(req)
        if path == wsbridge.WS_PATH:
            return respond(426, "This is a WebSocket.", extra="Upgrade: websocket\r\n")
        if req["method"] not in ("GET", "HEAD"):
            return respond(405, "GET only", extra="Allow: GET, HEAD\r\n")
        got = play_file(path)
        if got:
            body = await self.index(req, got[0]) if path in ("/play/", "/play/index.html") else got[0]
            return respond(200, body, got[1], extra="Cache-Control: no-cache\r\n" + HEADERS)
        return respond(404, "Not found.", extra=HEADERS)

    def session(self, req):
        """POST /play/session: h= (the one-time handle the WebSocket gave after a sign-in) sets this
        extension's session cookie, so the client resumes after a reload (SESSION alone, wsbridge.py). The handle
        KEY NEW gave sets the Stay signed in cookie instead. out=1 clears both: signing out forgets the key.
        A request whose Origin is not this site's is refused. Text answers: ok, or no."""
        if req["method"] != "POST":
            return respond(405, "POST only", extra="Allow: POST\r\n")
        origin = req["headers"].get("origin", "").strip().lower()
        if origin and not self.origin_ok(origin, req["headers"].get("host", "").strip().lower(), req["proto"]):
            return respond(403, "no", extra="Cache-Control: no-store\r\n")
        form = req["form"]
        if (form.get("out") or [""])[0] == "1":
            return respond(200, "ok", extra=self.cookie(req, None) + self.key_cookie(req, None) +
                           "Cache-Control: no-store\r\n")
        got = self.bridge.take((form.get("h") or [""])[0])
        if not got:
            return respond(403, "no", extra="Cache-Control: no-store\r\n")
        kind, sid = got
        if kind == "key":
            return respond(200, "ok", extra=self.key_cookie(req, sid) + "Cache-Control: no-store\r\n")
        self.note_resumed(sid)
        kept = self.cookie_key(req["headers"])     # a sign-in with the key made this session: its 90 days start again
        again = self.key_cookie(req, "%s.%s" % kept) if kept else ""
        return respond(200, "ok", extra=self.cookie(req, sid) + again + "Cache-Control: no-store\r\n")

    async def push_request(self, req):
        """POST /play/push (playpush.Push.request), from this site's pages only: a JSON answer."""
        if req["method"] != "POST":
            return respond(405, "POST only", extra="Allow: POST\r\n")
        origin = req["headers"].get("origin", "").strip().lower()
        if not origin or not self.origin_ok(origin, req["headers"].get("host", "").strip().lower(), req["proto"]):
            return respond(403, '{"error": "no"}', "application/json", extra="Cache-Control: no-store\r\n")
        try:
            status, answer = await self.push.request(req, req["form"])
        except (OSError, asyncio.TimeoutError, CoreError):
            status, answer = 503, {"error": "The game server isn't answering."}
        return respond(status, json.dumps(answer), "application/json", extra="Cache-Control: no-store\r\n")

    async def handle(self, reader, writer):
        if self.active >= MAX_REQUESTS:
            writer.write(respond(503, "Busy, try again."))
            writer.close()
            return
        self.active += 1
        mine = []           # the client address this request counts against, once it is known
        held = [True]

        def claim(addr):
            if self.active_by.get(addr, 0) >= REQUESTS_PER_ADDR:
                return False
            self.active_by[addr] = self.active_by.get(addr, 0) + 1
            mine.append(addr)
            return True

        def release():
            if held[0]:
                held[0] = False
                self.active -= 1
                for addr in mine:
                    self.active_by[addr] -= 1
                    if not self.active_by[addr]:
                        del self.active_by[addr]
        try:
            await self.serve_request(reader, writer, claim, release)
        finally:
            release()

    async def serve_request(self, reader, writer, claim, release):
        """One request, or a WebSocket handshake and the WebSocket after it."""
        try:
            try:
                raw = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), HEAD_SECS)
            except (asyncio.TimeoutError, asyncio.IncompleteReadError, asyncio.LimitOverrunError,
                    ConnectionError):
                return
            head = parse_head(raw)
            if head is None:
                writer.write(respond(400, "That request is not well formed."))
                return
            method, target, version, headers = head
            client, proto = self.client(peer_addr(writer) or "?", headers)
            src = addr_key(client)
            if not claim(src):
                writer.write(respond(503, "Busy, try again."))
                return
            req = {"method": method, "path": urlsplit(target).path or "/", "headers": headers, "form": {},
                   "peer": client, "src": src, "proto": proto, "sid": self.cookie_sid(headers),
                   "key": self.cookie_key(headers)}
            if wsbridge.is_upgrade(headers):
                try:
                    out = wsbridge.handshake(method, version, req["path"], headers,
                                             lambda origin, host: self.origin_ok(origin, host, proto))
                except wsbridge.Refuse as e:
                    writer.write(respond(e.status, e.text, extra=e.extra))
                    return
                writer.write(out)
                await writer.drain()
                release()           # an open WebSocket is not a request in progress: the bridge counts it
                keepalive(writer)
                await self.bridge.serve(reader, writer, req)
                return
            if method == "POST":
                try:
                    n = int(headers.get("content-length", "0"))
                except ValueError:
                    n = -1
                if not 0 <= n <= (MAX_PUSH_BODY if req["path"] == "/play/push" else MAX_BODY):
                    writer.write(respond(400, "That request is too long."))
                    return
                body = await asyncio.wait_for(reader.readexactly(n), HEAD_SECS) if n else b""
                req["form"] = parse_qs(body.decode("latin-1"), max_num_fields=6)
            elif method not in ("GET", "HEAD"):
                writer.write(respond(405, "GET or POST only.", extra="Allow: GET, HEAD, POST\r\n"))
                return
            out = await self.route(req)
            if method == "HEAD":
                out = out[:out.index(b"\r\n\r\n") + 4]
            writer.write(out)
            await writer.drain()
        except Exception as e:      # the type and place only: a request may hold a session id or a credential
            tb = e.__traceback__
            while tb.tb_next:
                tb = tb.tb_next
            print("play error: %s at line %d" % (type(e).__name__, tb.tb_lineno), file=sys.stderr, flush=True)
        finally:
            try:
                writer.close()
            except Exception:
                pass


async def serve(args):
    p = Play(args.core_host, args.core_port, args.key, args.url, args.proxy_nets, args.data, args.push_contact,
             playpush.host_list(args.push_hosts), args.web)
    server = await asyncio.start_server(p.handle, args.host, args.port, limit=MAX_HEAD)
    declare.start(args, PROTOCOL, p.key_file)
    print("play adapter on %s:%d -> core %s:%d%s" % (args.host, args.port, args.core_host, args.core_port,
                                                       ", public at %s" % p.url if p.url else ""), flush=True)
    p.push.start()
    async with server:
        await server.serve_forever()


def parse_args(argv=None):
    ap = argparse.ArgumentParser(prog="adapters.playserver")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=6513)
    ap.add_argument("--core", default="127.0.0.1:6590", help="the core's frontend channel")
    ap.add_argument("--key", default=None, help="this extension's key file (python -m parlord.frontends)")
    declare.add_args(ap)
    ap.add_argument("--public-url", default=os.environ.get("PARLOR_PLAY_URL", ""),
                    help="play.public_url: the address players open, behind a TLS proxy "
                         "(https://games.example.org/play/); its port is the one declared to the core")
    ap.add_argument("--web-url", default=os.environ.get("PARLOR_WEB_URL", ""),
                    help="web.public_url: the web site's own address (https://games.example.org/), which the "
                         "links to the plain web pages use instead of the host and the web extension's port")
    ap.add_argument("--proxies", default=os.environ.get("PARLOR_PLAY_PROXIES", ""),
                    help="play.proxies: comma-separated addresses or networks of the reverse proxies whose "
                         "X-Forwarded-For and X-Forwarded-Proto are believed")
    ap.add_argument("--files", default=DIR,
                    help="the folder of ParlorNet Play's files, as tools/fetch_play.py fetches them (PARLOR_PLAY_FILES)")
    ap.add_argument("--data", default=os.environ.get("PARLOR_PLAY_DATA", ""),
                    help="this extension's own directory: push subscriptions and the VAPID key")
    ap.add_argument("--push-contact", default=os.environ.get("PARLOR_PLAY_PUSH_CONTACT", ""),
                    help="play.push_contact: the operator's mailto: or https: address, given to push services "
                         "(VAPID sub); push notifications are off without it")
    ap.add_argument("--push-hosts", default="",
                    help="push services to send to besides the browsers' own: comma-separated host[:port] "
                         "(a loopback address may be plain http, for a local push service)")
    a_ = ap.parse_args(argv)
    if a_.key:
        CoreClient.key_file = a_.key
    # A setting that does not parse is left out, said in the log: the extension still runs (one that stopped
    # would stop the container, deploy/start.py) as if it were unset: no public URL, or no trusted proxy.
    a_.url, a_.web, a_.proxy_nets = "", "", []
    try:
        a_.url = public_url(a_.public_url)[0]
    except ValueError as e:
        print("play: %s; not used" % e, file=sys.stderr, flush=True)
    try:
        a_.web = web_url(a_.web_url)
    except ValueError as e:
        print("play: %s; not used" % e, file=sys.stderr, flush=True)
    try:
        a_.proxy_nets = proxy_list(a_.proxies, "play.proxies")
    except ValueError as e:
        print("play: %s; no proxy is trusted" % e, file=sys.stderr, flush=True)
    if a_.url and not a_.public_port:
        a_.public_port = url_port(a_.url)
    a_.core_host, _, p = a_.core.rpartition(":")
    a_.core_port = int(p)
    return a_


if __name__ == "__main__":
    from adapters import playserver as _play
    try:
        _args = _play.parse_args()
        _play.DIR = _args.files
        asyncio.run(_play.serve(_args))
    except KeyboardInterrupt:
        pass
