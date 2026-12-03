"""ParlorNet Play's server extension (adapters/playserver.py, docs/modern-client.md): the client's static files
at /play/, PARLORNET/1 over a WebSocket at /play/ws (adapters/wsbridge.py, docs/protocol.md, WebSocket) and its
own session cookie, on its own port; behind a TLS proxy (play.public_url, play.proxies); and the web
extension with and without it (/play answers 301, links the Play port, or says Play is not here). Stacks of
processes (core, play, web), and a small WebSocket client written here."""
import base64
import http.client
import json
import os
import re
import shutil
import socket
import sys
import tempfile
import time
import unittest

import play_files
import procs
from test_core import adapter_args, free_port, make_keys, stack_args
from test_adapters import MailCapture, Native, Stack, plain, spawn

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from adapters import playserver as P, wsbridge  # noqa: E402
from speed import pending  # noqa: E402

play_files.use()        # the Play extensions these tests start serve stand-ins for the release's files

HOST = "parlornet.org:6513"
PUBLIC = "https://play.example/play/"


class WS:
    """A WebSocket client: the handshake, masked frames out, frames in."""

    def __init__(self, port, origin="http://" + HOST, cookie=None, headers=None, path="/play/ws", host=HOST):
        self.s = socket.create_connection(("127.0.0.1", port), timeout=10)
        self.key = base64.b64encode(os.urandom(16)).decode()
        h = {"Host": host, "Upgrade": "websocket", "Connection": "Upgrade", "Sec-WebSocket-Key": self.key,
             "Sec-WebSocket-Version": "13", "Sec-WebSocket-Protocol": "parlornet1"}
        if origin:
            h["Origin"] = origin
        if cookie:
            h["Cookie"] = cookie
        h.update(headers or {})
        h = {k: v for k, v in h.items() if v is not None}
        self.s.sendall(("GET %s HTTP/1.1\r\n" % path + "".join("%s: %s\r\n" % kv for kv in h.items()) + "\r\n")
                       .encode())
        self.buf = b""
        head = self._until(b"\r\n\r\n").decode("latin-1")
        self.status = int(head.split()[1])
        self.head = head
        self.lines = []

    def _until(self, mark):
        while mark not in self.buf:
            got = self.s.recv(4096)
            if not got:
                raise EOFError(self.buf)
            self.buf += got
        i = self.buf.index(mark) + len(mark)
        out, self.buf = self.buf[:i], self.buf[i:]
        return out

    def _exact(self, n):
        while len(self.buf) < n:
            got = self.s.recv(4096)
            if not got:
                raise EOFError(self.buf)
            self.buf += got
        out, self.buf = self.buf[:n], self.buf[n:]
        return out

    def send_frame(self, opcode, payload, fin=True, mask=True, length=None):
        n = len(payload) if length is None else length
        b0 = (0x80 if fin else 0) | opcode
        if n < 126:
            head = bytes([b0, (0x80 if mask else 0) | n])
        else:
            head = bytes([b0, (0x80 if mask else 0) | 126]) + n.to_bytes(2, "big")
        if mask:
            m = os.urandom(4)
            head += m
            payload = bytes(c ^ m[i & 3] for i, c in enumerate(payload))
        self.s.sendall(head + payload)

    def send(self, *fields):
        """One request line: the fields joined by TAB."""
        self.send_frame(1, "\t".join(str(f) for f in fields).encode())

    def frame(self):
        b0, b1 = self._exact(2)
        n = b1 & 0x7F
        if n == 126:
            n = int.from_bytes(self._exact(2), "big")
        self.assert_unmasked = not b1 & 0x80
        return b0 & 0x0F, self._exact(n)

    def recv(self):
        """The next text line; pings answered; a close frame is returned as ('CLOSE', code)."""
        while True:
            op, data = self.frame()
            if op == 1:
                return data.decode()
            if op == 9:
                self.send_frame(10, data)
            elif op == 8:
                return ("CLOSE", int.from_bytes(data[:2], "big") if len(data) >= 2 else None)

    def req(self, *fields):
        """Send a request; the lines of its reply, through the final OK, ERROR, ASK or MORE."""
        self.send(*fields)
        out = []
        while True:
            l = self.recv()
            if isinstance(l, tuple):
                out.append(l)
                return out
            out.append(l)
            if l.split("\t")[0] in ("OK", "ERROR", "ASK", "MORE"):
                return out

    def close(self):
        try:
            self.s.close()
        except OSError:
            pass


def kill_all(running):
    procs.stop_all(running)


class PlayStack(unittest.TestCase):
    """The core and the Play extension, with play_args; no web extension (Play works without it)."""
    play_args = ()
    core_extra = ()
    origin = "http://" + HOST

    @classmethod
    def setUpClass(cls):
        cls.core, cls.fe, cls.play_port = free_port(), free_port(), free_port()
        cls.keys = make_keys("play")
        cls.procs = procs.owned(cls)
        cls.output = []         # every line the processes print, for the tests that check what is logged
        out = dict(out=cls.output, err=cls.output)
        cls.procs.append(spawn(*stack_args(cls.core, cls.fe, cls.keys), "--auth", "password", *cls.core_extra,
                               **out))
        cls.procs.append(spawn(*adapter_args("adapters.playserver", cls.play_port, cls.fe, cls.keys, "play"),
                               *cls.play_args, **out))

    @classmethod
    def tearDownClass(cls):
        kill_all(cls.procs)

    def ws(self, **kw):
        kw.setdefault("origin", self.origin)
        w = WS(self.play_port, **kw)
        self.addCleanup(w.close)
        return w

    def http(self, method, path, body=None, headers=None):
        c = http.client.HTTPConnection("127.0.0.1", self.play_port, timeout=5)
        h = {"Host": HOST}
        if body is not None:
            h["Content-Type"] = "application/x-www-form-urlencoded"
        h.update(headers or {})
        c.request(method, path, body=body, headers=h)
        r = c.getresponse()
        data = r.read()
        c.close()
        return r, data

    def signed_in(self, name, password, first=(), **kw):
        """A WebSocket signed in as name (the account made if there is none); first: requests (each a tuple of
        fields) sent, each answered OK, between the greeting and the sign-in, as the page sends IDENTIFY."""
        w = self.ws(**kw)
        self.assertEqual(w.status, 101)
        self.assertTrue(w.recv().startswith("PARLORNET/1\t"))
        for fields in first:
            self.assertEqual(w.req(*fields), ["OK"], fields)
        r = w.req("SIGNIN", name)
        if r[-1].startswith("ERROR\tNOPLAYER"):
            r = w.req("REGISTER", name)
            self.assertTrue(r[-1].startswith("ASK\tpassword"), r)
            r = w.req("ANSWER", "password", password)
            self.assertTrue(r[-1].startswith("ASK\tconfirm"), r)
            r = w.req("ANSWER", "confirm", password)
        else:
            self.assertTrue(r[-1].startswith("ASK\tpassword"), r)
            r = w.req("ANSWER", "password", password)
        self.assertEqual(r[-1], "OK\t-")
        hnd = [l for l in r if l.startswith("HANDLE\t")]
        self.assertEqual(len(hnd), 1)
        return w, hnd[0].split("\t")[1]


class Play(PlayStack):
    """Play on its own port, reached directly (no public URL, no proxy) and with no web extension."""

    # ---- the handshake -----------------------------------------------------------------------------
    def test_handshake(self):
        w = self.ws()
        self.assertEqual(w.status, 101)
        self.assertIn("Sec-WebSocket-Accept: %s" % wsbridge.accept_key(w.key), w.head)
        self.assertIn("Sec-WebSocket-Protocol: parlornet1", w.head)
        g = w.recv()
        self.assertRegex(g, r"^PARLORNET/1\t\S+\tAUTH=password\tSIGNUP=password")
        self.assertTrue(w.assert_unmasked)
        self.assertEqual(self.ws(origin="https://" + HOST).status, 101)     # a TLS proxy that keeps the Host

    def test_handshake_refusals(self):
        self.assertEqual(self.ws(origin="http://evil.example").status, 403)
        self.assertEqual(self.ws(origin=None).status, 403)
        self.assertEqual(self.ws(origin="http://" + HOST + ".evil.example").status, 403)
        self.assertEqual(self.ws(origin="http://parlornet.org:6500").status, 403)     # another port
        self.assertEqual(self.ws(headers={"Sec-WebSocket-Version": "8"}).status, 426)
        self.assertEqual(self.ws(headers={"Sec-WebSocket-Key": "short"}).status, 400)
        self.assertEqual(self.ws(headers={"Connection": "keep-alive"}).status, 400)
        self.assertEqual(self.ws(path="/lobby.htm").status, 404)
        # X-Forwarded-Proto from an address that is not a trusted proxy is not believed
        self.assertEqual(self.ws(headers={"X-Forwarded-Proto": "https"}).status, 101)

    def test_accept_key(self):
        # the example in RFC 6455, 1.3
        self.assertEqual(wsbridge.accept_key("dGhlIHNhbXBsZSBub25jZQ=="), "s3pPLMBiTxaQ9kYGzzhZRbK+xOo=")

    # ---- framing and limits ----------------------------------------------------------------------------
    def opened(self):
        w = self.ws()
        w.recv()
        return w

    def test_unmasked_frame_closes(self):
        w = self.opened()
        w.send_frame(1, b"GAMES", mask=False)
        self.assertEqual(w.recv(), ("CLOSE", 1002))

    def test_binary_closes(self):
        w = self.opened()
        w.send_frame(2, b"GAMES")
        self.assertEqual(w.recv(), ("CLOSE", 1003))

    def test_oversized_frame_closes(self):
        w = self.opened()
        w.send_frame(1, b"x" * 300)
        self.assertEqual(w.recv(), ("CLOSE", 1009))

    def test_a_line_of_127_characters_is_taken(self):
        w = self.opened()
        w.send("CHAT", "1", "x" * 120)           # 127 characters with the TABs
        self.assertEqual(w.recv(), "ERROR\tNOHELO\tsign in first")

    def test_a_line_of_128_characters_is_too_long(self):
        w = self.opened()
        w.send("CHAT", "1", "x" * 121)           # 128 characters with the TABs
        self.assertEqual(w.recv(), "ERROR\tTOOLONG\tlines are 127 characters at most")
        self.assertEqual(w.recv(), ("CLOSE", 1009))

    def test_not_ascii(self):
        w = self.opened()
        w.send_frame(1, "GET\tmotd é".encode())
        self.assertEqual(w.recv(), ("CLOSE", 1007))
        w = self.opened()
        w.send_frame(1, b"\xff\xfe")
        self.assertEqual(w.recv(), ("CLOSE", 1007))

    def test_fragments_and_ping(self):
        w = self.opened()
        w.send_frame(9, b"hi")
        op, data = w.frame()
        self.assertEqual((op, data), (10, b"hi"))
        w.send_frame(1, b"GAM", fin=False)
        w.send_frame(9, b"x")               # a control frame between fragments
        w.send_frame(0, b"ES")
        self.assertEqual(w.frame(), (10, b"x"))
        lines = []
        while not lines or not lines[-1].startswith("OK"):
            lines.append(w.recv())
        self.assertTrue(any(l.startswith("GAME\treversi/1") for l in lines))

    def test_close_is_answered(self):
        w = self.opened()
        w.send_frame(8, (1000).to_bytes(2, "big"))
        self.assertEqual(w.recv(), ("CLOSE", 1000))

    def test_extension_requests_refused(self):
        w = self.opened()
        for line in (("SOURCE", "10.0.0.1"), ("SERVICE", "X", "1", "x"), ("NOTICES",), ("NOTICES", "0", "5"),
                     ("SESSION", "AAAAAAAAAAAAAAAAAAAAAA"), ("TABLEDATA", "LIST", "1"), ("INTEGRITY", "1", "false", "x"),
                     ("ANALYTICS", "0")):
            self.assertTrue(w.req(*line)[-1].startswith("ERROR\tNOTFRONTEND"), line)
        self.assertEqual(w.req("SESSION")[-1], "ERROR\tNOSESSION\tno session to resume")
        self.assertTrue(w.req("GET", "motd")[-1].startswith("OK"))      # the connection goes on

    # ---- sign-up, sign-in, a game, the session (no web extension running) -------------------------------
    @staticmethod
    def board_of(lines):
        """The lines of the newest BOARD of a reply, as lists of fields, or None."""
        from adapters.common import parse_events
        got = [e for e in parse_events(lines[:-1]) if e.kind == "BOARD" and e.body is not None]
        return got[-1].body if got else None

    def test_sign_in_and_play(self):
        w, h = self.signed_in("wsann", "wsann-Pass-word")       # a new account: REGISTER through the bridge
        tid = w.req("NEW", "reversi", "standard", "turn=1h")[-1].split("\t")[1]
        self.assertEqual(w.req("JOIN", tid)[-1], "OK\t0")
        n = Native(self.core, "wsbob", "wsbob-Pass-word")
        self.addCleanup(n.close)
        self.assertEqual(n.req("JOIN", tid)[-1], "OK\t1")
        v = w.req("EVENTS", tid, 0, "kinds=RULES,BOARD", "flags=M")
        self.assertEqual(v[-1].split("\t")[0], "OK")
        moves = [l[1] for l in self.board_of(v) if l[0] == "M"]
        self.assertTrue(moves)
        r = w.req("MOVE", tid, "@%s/*/M" % v[-1].split("\t")[1], moves[0])      # with a read word: the events come back
        self.assertEqual(r[-1].split("\t")[0], "OK")
        self.assertTrue(any(l.startswith("EVENT\t%s\t" % tid) and "\tPUT\t0\t%s\t" % moves[0] in l for l in r), r)
        bm = [l[1] for l in n.board(tid) if l[0] == "M"]
        self.assertEqual(n.req("MOVE", tid, bm[0])[-1], "OK")
        r = w.req("EVENTS", tid, r[-1].split("\t")[1])
        self.assertTrue(any("\tPUT\t1\t%s\t" % bm[0] in l for l in r), r)
        self.assertEqual(w.req("CHAT", tid, "good luck")[-1], "OK")
        # PREFS on the modern client is the Play extension's own namespace
        self.assertTrue(w.req("PREFS", "SET", "gwcolors", "daylight")[-1].startswith("OK"))
        self.assertIn("PREF\tgwcolors\tdaylight", w.req("PREFS", "GET", "gwcolors"))
        self.assertNotIn("PREF\tgwcolors\tdaylight", n.req("PREFS", "GET", "gwcolors"))
        # signing in again (SIGNIN) on a new WebSocket
        w2, _ = self.signed_in("wsann", "wsann-Pass-word")
        self.assertTrue(w2.req("LIST")[-1].startswith("OK"))

    def test_client_turns_and_profiles(self):
        """What the page sends and reads for the turns and profiles, through the bridge: IDENTIFY before signing
        in, the TURN events and FEED with the program and machine it named, and PROFILE and PROFILE SET."""
        prog, mach = "ParlorNet Play in Firefox 132", "macOS"
        w, _ = self.signed_in("wsturn", "wsturn-Pass-word", first=(("IDENTIFY", "PROGRAM", prog),
                                                                   ("IDENTIFY", "MACHINE", mach)))
        self.assertEqual(w.req("IDENTIFY"), ["IDENTIFY\tPROGRAM\t" + prog, "IDENTIFY\tMACHINE\t" + mach, "OK"])
        tid = w.req("NEW", "reversi", "standard", "turn=1h")[-1].split("\t")[1]
        self.assertEqual(w.req("JOIN", tid)[-1], "OK\t0")
        n = Native(self.core, "wsturnb", "wsturnb-Pass-word")
        self.addCleanup(n.close)
        self.assertEqual(n.req("JOIN", tid)[-1], "OK\t1")
        v = w.req("EVENTS", tid, 0, "kinds=BOARD", "flags=M")
        move = next(l[1] for l in self.board_of(v) if l[0] == "M")
        self.assertEqual(w.req("MOVE", tid, move)[-1], "OK")
        r = w.req("EVENTS", tid, 0, "kinds=TURN")
        self.assertTrue(r[-1].startswith("OK\t"))
        turn = next(l for l in r if "\tTURN\t" in l)
        self.assertRegex(turn, r"^EVENT\t%s\t\d+\tTURN\t0\twsturn\t\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ\t\d\Z" % tid)
        self.assertIn("PROG\t" + prog, r)
        self.assertIn("MACH\t" + mach, r)
        seq = int(r[-1].split("\t")[1])
        self.assertEqual(w.req("EVENTS", tid, seq, "kinds=TURN"), ["OK\t%d" % seq])      # nothing after the last one
        feed = w.req("FEED", 30)
        self.assertTrue(feed[-1].startswith("OK"))
        self.assertIn(turn, feed)
        # the profile: a preferred machine of one's own, read by anyone; an unknown name
        self.assertEqual(w.req("PROFILE", "SET", "machine", "Macintosh SE/30"), ["OK"])
        self.assertIn("PROFILE\tPREFERRED\tMacintosh SE/30", n.req("PROFILE", "wsturn"))
        mine = w.req("PROFILE")
        self.assertEqual(mine[0], "PROFILE\tNAME\twsturn")
        self.assertIn("PROFILE\tPROGRAM\t1\t" + prog, mine)
        self.assertIn("PROFILE\tMACHINE\t1\t" + mach, mine)
        self.assertEqual(w.req("PROFILE", "SET", "machine"), ["OK"])
        self.assertNotIn("PROFILE\tPREFERRED", " ".join(w.req("PROFILE", "wsturn")))
        self.assertTrue(w.req("PROFILE", "nobodyhere")[-1].startswith("ERROR\tNOPLAYER"))

    def test_session_handoff_and_resume(self):
        w, h = self.signed_in("wscy", "wscy-Pass-word")
        # the handle sets the Play extension's own session cookie, once
        r, _ = self.http("POST", "/play/session", "h=" + h, {"Origin": "http://" + HOST})
        self.assertEqual(r.status, 200)
        cookie = r.getheader("Set-Cookie")
        self.assertRegex(cookie, r"^pnplay=[A-Za-z0-9_-]{22}; Path=/play/; HttpOnly; SameSite=Strict\Z")  # no Secure
        sid = re.match(r"pnplay=([A-Za-z0-9_-]{22});", cookie).group(1)
        r, _ = self.http("POST", "/play/session", "h=" + h)
        self.assertEqual(r.status, 403)
        # a new WebSocket with the cookie resumes with SESSION alone; the session id is never sent to it
        w2 = self.ws(cookie="pnplay=" + sid)
        w2.recv()
        self.assertEqual(w2.req("SESSION")[-1], "OK\twscy")
        self.assertTrue(w2.req("LIST")[-1].startswith("OK"))
        # the web extension's cookie means nothing here
        w4 = self.ws(cookie="pn=" + sid)
        w4.recv()
        self.assertEqual(w4.req("SESSION")[-1], "ERROR\tNOSESSION\tno session to resume")
        # signing out ends it; out=1 clears the cookie
        self.assertTrue(w2.req("SIGNOUT")[-1].startswith("OK"))
        w3 = self.ws(cookie="pnplay=" + sid)
        w3.recv()
        self.assertTrue(w3.req("SESSION")[-1].startswith("ERROR\tNOSESSION"))
        r, _ = self.http("POST", "/play/session", "out=1")
        self.assertIn("pnplay=; Path=/play/", r.getheader("Set-Cookie"))
        self.assertIn("Max-Age=0", r.getheader("Set-Cookie"))

    def test_session_refuses_another_origin(self):
        w, h = self.signed_in("wsev", "wsev-Pass-word")
        r, _ = self.http("POST", "/play/session", "h=" + h, {"Origin": "http://evil.example"})
        self.assertEqual(r.status, 403)
        self.assertIsNone(r.getheader("Set-Cookie"))
        self.assertEqual(self.http("GET", "/play/session")[0].status, 405)

    def test_no_session_id_reaches_the_browser(self):
        w, h = self.signed_in("wsdi", "wsdi-Pass-word")
        self.assertFalse(re.search(r"\b[A-Za-z0-9_-]{22}\b", " ".join(w.req("WHO"))))

    # ---- the static files ------------------------------------------------------------------------------
    def test_static_files(self):
        for path in ("/play", "/"):
            r, _ = self.http("GET", path)
            self.assertEqual((r.status, r.getheader("Location")), (302, "/play/"))
        r, body = self.http("GET", "/play/")
        body = body.decode()
        self.assertEqual(r.status, 200)
        csp = r.getheader("Content-Security-Policy")
        self.assertIn("default-src 'self'", csp)
        self.assertIn("frame-ancestors 'none'", csp)
        self.assertEqual(r.getheader("X-Content-Type-Options"), "nosniff")
        self.assertIsNone(r.getheader("Strict-Transport-Security"))         # never HSTS
        self.assertIn("<canvas", body)
        self.assertIn('<meta name="pn-classic" content="">', body)    # no web extension: no classic pages
        self.assertNotIn("pn-terms", body)                            # and no terms page to name
        for src in re.findall(r'(?:src|href)="([^"]+)"', body):
            if src == "/welcome.htm":                                   # the link to the plain web pages, hidden by the script without them
                continue
            self.assertFalse(src.startswith(("http:", "https:", "//")), src)    # nothing from elsewhere
            r, _ = self.http("GET", "/play/" + src if not src.startswith("/") else src)
            self.assertEqual(r.status, 200, src)
            self.assertIn("default-src 'self'", r.getheader("Content-Security-Policy"))
        r, data = self.http("GET", "/play/palette.json")
        self.assertEqual(json.loads(data)["default"], "slate")
        r, data = self.http("HEAD", "/play/play.js")
        self.assertEqual((r.status, data), (200, b""))
        r, data = self.http("GET", "/play/play.wasm")
        self.assertEqual((r.status, r.getheader("Content-Type"), data[:4]), (200, "application/wasm", b"\0asm"))
        self.assertIn("script-src 'self' 'wasm-unsafe-eval';", r.getheader("Content-Security-Policy"))
        self.assertEqual(self.http("GET", "/play/../playserver.py")[0].status, 404)
        self.assertEqual(self.http("GET", "/play/nothing.js")[0].status, 404)
        self.assertEqual(self.http("GET", "/welcome.htm")[0].status, 404)       # the 1997 pages are not here
        self.assertEqual(self.http("GET", "/play/ws")[0].status, 426)
        # no public https address: no push notifications, and the page has no key
        self.assertIn('<meta name="pn-push" content="">', body)
        r, data = self.http("POST", "/play/push", "op=kinds&kinds=turn", {"Origin": "http://" + HOST})
        self.assertEqual((r.status, json.loads(data)["error"]), (503, "Notifications are not offered on this server."))

    def test_page_parts(self):
        """The release's parts for the Home Screen and notifications: the manifest, the service worker and the
        icons, each served as its kind."""
        manifest = json.loads(self.http("GET", "/play/manifest.webmanifest")[1])
        self.assertEqual((manifest["display"], manifest["scope"]), ("standalone", "./"))
        for name, kind in (("manifest.webmanifest", "application/manifest+json"), ("sw.js", "text/javascript; charset=utf-8"),
                           ("icon.svg", "image/svg+xml"), ("icon-192.png", "image/png"), ("play.css", "text/css; charset=utf-8")):
            r, _ = self.http("GET", "/play/" + name)
            self.assertEqual((r.status, r.getheader("Content-Type")), (200, kind), name)

    def test_declares_its_protocol(self):
        n = Native(self.core, "wsprl", "wsprl-Pass-word")
        self.addCleanup(n.close)
        deadline = time.time() + 15
        while True:
            rows = [l for l in n.req("SERVICES") if l.startswith("SERVICE\tHTTPS\t")]
            if rows or time.time() > deadline:
                break
            time.sleep(0.3)
        self.assertEqual([r.split("\t")[1:4] for r in rows], [["HTTPS", str(self.play_port), "ParlorNet Play"]])


class PlayEmail(MailCapture, PlayStack):
    """Sign-up under sign-in password and sign-up email, as the client sends it over the WebSocket: REG, the
    address, the mailed temporary password, then a password of the player's own (its ASK carries new, so the
    browser offers to make one), and the session handle; later a plain sign-in."""

    @classmethod
    def setUpClass(cls):
        cls.core_extra = ("--signup", "email", "--settings-file", cls.mail_settings())
        super().setUpClass()

    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        cls.tmp.cleanup()

    def opened(self):
        w = self.ws()
        self.assertEqual(w.status, 101)
        self.assertTrue(w.recv().startswith("PARLORNET/1\t"))
        return w

    def test_sign_up_by_email(self):
        w = self.opened()
        self.assertEqual(w.req("REGISTER", "wsem")[-1], "ASK\temail\tEmail address")
        r = w.req("ANSWER", "email", "wsem@example.org")
        self.assertIn("INFO\tWe emailed a password for wsem to wsem@example.org.", r)
        self.assertEqual(r[-1], "ASK\tpassword\tPassword from the email\tsecret")
        temp = self.mailed_password("wsem@example.org")
        r = w.req("ANSWER", "password", temp)
        self.assertIn("INFO\tThat was a temporary password. Choose a password of your own now.", r)
        self.assertEqual(r[-1], "ASK\tpassword\tNew password\tsecret\tnew")
        self.assertEqual(w.req("ANSWER", "password", "Wsem own 1")[-1], "ASK\tconfirm\tType it again\tsecret\tnew")
        r = w.req("ANSWER", "confirm", "Wsem own 1")
        self.assertEqual(r[-1], "OK\t-")
        self.assertEqual(len([l for l in r if l.startswith("HANDLE\t")]), 1)
        v = self.opened()
        self.assertEqual(v.req("SIGNIN", "wsem")[-1], "ASK\tpassword\tPassword\tsecret\tcred")
        self.assertEqual(v.req("ANSWER", "password", "Wsem own 1")[-1], "OK\t-")


class PlayAgree(PlayStack):
    """The agreement question through the WebSocket bridge (docs/modern-client.md): the page's sign-up gets
    ASK agree after the password steps, answers yes or no, and SERVICES, which the page may send before signing in,
    says that sign-up asks it."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        path = os.path.join(cls.tmp.name, "settings.conf")
        with open(path, "w") as f:
            f.write("signup.min_age=13\n")
        cls.core_extra = ("--settings-file", path)
        super().setUpClass()

    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        cls.tmp.cleanup()

    def opened(self):
        w = self.ws()
        self.assertEqual(w.status, 101)
        self.assertTrue(w.recv().startswith("PARLORNET/1\t"))
        return w

    def at_the_question(self, w, name):
        self.assertTrue(w.req("REGISTER", name)[-1].startswith("ASK\tpassword"))
        self.assertTrue(w.req("ANSWER", "password", "Wsag own 1")[-1].startswith("ASK\tconfirm"))
        r = w.req("ANSWER", "confirm", "Wsag own 1")
        self.assertEqual(r[-2:], ["INFO\tYou must be 13 or older.", "ASK\tagree\tType yes to agree to the terms"])

    def test_services_before_signing_in(self):
        self.assertIn("SERVICE\tAGREE\t0\t13", self.opened().req("SERVICES"))

    def test_y_is_not_yes(self):
        w = self.opened()
        self.at_the_question(w, "wsagx")
        self.assertEqual(w.req("ANSWER", "agree", "y")[-1], "ASK\tagree\tType yes to agree to the terms")
        self.assertTrue(self.opened().req("SIGNIN", "wsagx")[-1].startswith("ERROR\tNOPLAYER"))

    def test_yes_makes_the_account(self):
        w = self.opened()
        self.at_the_question(w, "wsagy")
        r = w.req("ANSWER", "agree", "yes")
        self.assertEqual(r[-1], "OK\t-")
        self.assertEqual(len([l for l in r if l.startswith("HANDLE\t")]), 1)
        v = self.opened()
        self.assertEqual(v.req("SIGNIN", "wsagy")[-1], "ASK\tpassword\tPassword\tsecret\tcred")

    def test_no_ends_sign_up(self):
        w = self.opened()
        self.at_the_question(w, "wsagn")
        self.assertEqual(w.req("ANSWER", "agree", "n")[-1],
                         "ERROR\tCANCELLED\tNo account was made. An account needs the answer yes.")
        self.assertTrue(self.opened().req("SIGNIN", "wsagn")[-1].startswith("ERROR\tNOPLAYER"))


class BehindProxy(PlayStack):
    """Play behind a TLS proxy: play.public_url is https, and 127.0.0.1 (where the tests connect from) is a
    trusted proxy."""
    play_args = ("--public-url", PUBLIC, "--proxies", "127.0.0.1,10.99.0.0/16")
    origin = "https://play.example"

    def test_origin_is_the_public_urls(self):
        self.assertEqual(self.ws().status, 101)
        self.assertEqual(self.ws(host="127.0.0.1:%d" % self.play_port).status, 101)    # whatever Host it passes
        self.assertEqual(self.ws(origin="http://play.example").status, 403)
        self.assertEqual(self.ws(origin="https://play.example:8443").status, 403)
        self.assertEqual(self.ws(origin="http://" + HOST).status, 403)                 # the port itself

    def test_secure_cookie_and_redirect(self):
        w, h = self.signed_in("wspx", "wspx-Pass-word")
        r, _ = self.http("POST", "/play/session", "h=" + h, {"Origin": "https://play.example"})
        self.assertEqual(r.status, 200)
        self.assertRegex(r.getheader("Set-Cookie"), r"^pnplay=[A-Za-z0-9_-]{22}; Path=/play/; HttpOnly; "
                                                    r"SameSite=Strict; Secure\Z")
        r, _ = self.http("GET", "/play")
        self.assertEqual(r.getheader("Location"), PUBLIC)
        r, _ = self.http("GET", "/play/")
        self.assertIsNone(r.getheader("Strict-Transport-Security"))

    def test_forwarded_for_from_a_trusted_proxy(self):
        """Each browser's address comes from X-Forwarded-For: four still signing in from one address are its
        limit (a fifth closes the first), and other addresses behind the same proxy are not counted with it."""
        def opened(addr):
            w = self.ws(headers={"X-Forwarded-For": "%s, 10.99.0.5" % addr, "X-Forwarded-Proto": "https"})
            self.assertTrue(w.recv().startswith("PARLORNET/1\t"))
            return w
        others = [opened("192.0.2.%d" % i) for i in range(1, 6)]
        same = [opened("198.51.100.7") for _ in range(4)]
        for w in others + same:
            self.assertTrue(w.req("GET", "motd")[-1].startswith("OK"))
        opened("198.51.100.7")
        with self.assertRaises((EOFError, ConnectionError, socket.timeout)):
            same[0].req("GET", "motd")
        for w in others + same[1:]:
            self.assertTrue(w.req("GET", "motd")[-1].startswith("OK"))


class Untrusted(PlayStack):
    """A proxy list without 127.0.0.1: X-Forwarded-For from here is ignored, so every WebSocket counts against
    127.0.0.1."""
    play_args = ("--proxies", "10.99.0.1")

    def test_forwarded_for_is_ignored(self):
        ws = []
        for i in range(5):
            w = self.ws(headers={"X-Forwarded-For": "192.0.2.%d" % i})
            w.recv()
            ws.append(w)
        with self.assertRaises((EOFError, ConnectionError, socket.timeout)):
            ws[0].req("GET", "motd")


class Client(unittest.TestCase):
    """The pure parts: the client behind proxies, the public URL, the proxy list."""

    def play(self, proxies, url=""):
        return P.Play("127.0.0.1", 1, key_file="unused", url=url, proxies=P.proxy_list(proxies))

    def test_client_address(self):
        p = self.play("10.0.0.1, 10.1.0.0/16, ::1")
        xff = {"x-forwarded-for": "203.0.113.9, 198.51.100.2, 10.1.2.3", "x-forwarded-proto": "https"}
        self.assertEqual(p.client("10.0.0.1", xff), ("198.51.100.2", "https"))     # the last that is no proxy
        self.assertEqual(p.client("::ffff:10.0.0.1", xff), ("198.51.100.2", "https"))
        self.assertEqual(p.client("::1", {"x-forwarded-for": "2001:db8::1"}), ("2001:db8::1", None))
        self.assertEqual(p.client("10.0.0.2", xff), ("10.0.0.2", None))           # not a proxy: ignored
        self.assertEqual(p.client("10.0.0.1", {}), ("10.0.0.1", None))
        self.assertEqual(p.client("10.0.0.1", {"x-forwarded-for": "198.51.100.2, junk"}), ("10.0.0.1", None))
        self.assertEqual(p.client("10.0.0.1", {"x-forwarded-for": "junk, 198.51.100.2"}), ("198.51.100.2", None))
        self.assertEqual(p.client("10.0.0.1", {"x-forwarded-proto": "gopher"}), ("10.0.0.1", None))
        self.assertEqual(self.play("").client("10.0.0.1", xff), ("10.0.0.1", None))

    def test_public_url(self):
        self.assertEqual(P.public_url("https://parlornet.org/play/"),
                         ("https://parlornet.org/play/", "https://parlornet.org"))
        self.assertEqual(P.public_url("https://Parlornet.org:443"), ("https://parlornet.org/play/",
                                                                     "https://parlornet.org"))
        self.assertEqual(P.public_url("http://10.0.0.5:8080/play"), ("http://10.0.0.5:8080/play/",
                                                                     "http://10.0.0.5:8080"))
        self.assertEqual(P.public_url(""), ("", ""))
        for bad in ("ftp://x/play/", "https://x/other/", "https://u@x/play/", "https://x/play/?a=1", "x/play/"):
            with self.assertRaises(ValueError, msg=bad):
                P.public_url(bad)
        self.assertEqual(P.url_port("https://parlornet.org/play/"), 443)
        self.assertEqual(P.url_port("http://h:8080/play/"), 8080)
        with self.assertRaises(ValueError):
            P.proxy_list("10.0.0.1, nonsense")

    def test_args(self):
        a = P.parse_args(["--public-url", "https://parlornet.org/play/", "--proxies", "172.30.4.1"])
        self.assertEqual((a.port, a.public_port, a.url), (6513, 443, "https://parlornet.org/play/"))
        import contextlib
        import io
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            a = P.parse_args(["--public-url", "not a url", "--proxies", "nonsense"])     # left out, in the log
        self.assertIn("not used", err.getvalue())
        self.assertEqual((a.url, a.proxy_nets, a.public_port), ("", [], None))

    def test_web_url(self):
        self.assertEqual(P.web_url("https://games.example.org/"), "https://games.example.org/")
        self.assertEqual(P.web_url(" https://games.example.org "), "https://games.example.org/")
        self.assertEqual(P.web_url("http://10.0.0.5:8080/parlor"), "http://10.0.0.5:8080/parlor/")
        self.assertEqual(P.web_url(""), "")
        for bad in ("ftp://x/", "games.example.org", "https://x/?a=1", "https://x/#top", "https://x/ a", "https://x/\"a"):
            with self.assertRaises(ValueError, msg=bad):
                P.web_url(bad)
        a = P.parse_args(["--web-url", "https://games.example.org/"])
        self.assertEqual(a.web, "https://games.example.org/")

    def test_web_url_args_left_out_when_bad(self):
        import contextlib
        import io
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            a = P.parse_args(["--web-url", "not a url"])
        self.assertIn("web.public_url", err.getvalue())
        self.assertEqual(a.web, "")

    def classic_index(self, web, url="", host="parlornet.org:6513"):
        """index.html as Play serves it with the web extension running at port 6500 (as PRL said), for a request
        with this Host."""
        import asyncio
        p = P.Play("127.0.0.1", 1, key_file="unused", url=url, web=web)
        p.web_port, p.prl_when = 6500, time.time()           # PRL is not asked
        page = open(os.path.join(play_files.use(), "index.html"), "rb").read()
        return asyncio.run(p.index({"headers": {"host": host}}, page)).decode()

    def test_plain_pages_at_the_web_url(self):
        """With the web address set, the meta tag and every link to the plain pages (the paragraph for browsers
        without WebGL and the one for browsers without JavaScript) are that address plus the page, and no port
        is in the page, whatever the Play address or the Host is."""
        for url, host in (("", "parlornet.org:6513"), ("https://games.example.org/play/", "play.example:6513")):
            body = self.classic_index("https://games.example.org/", url, host)
            self.assertIn('<meta name="pn-classic" content="https://games.example.org/">', body)
            self.assertEqual(body.count('href="https://games.example.org/welcome.htm"'), 2)    # no-WebGL, no-script
            self.assertNotIn('href="/welcome.htm"', body)
            self.assertNotIn("6500", body)
            self.assertNotIn("6513", body)
        body = self.classic_index("http://10.0.0.5:8080/parlor")                   # a path in the address stays
        self.assertIn('<meta name="pn-classic" content="http://10.0.0.5:8080/parlor/">', body)
        self.assertIn('href="http://10.0.0.5:8080/parlor/welcome.htm"', body)

    def test_terms_page_at_the_web_url(self):
        """The terms page's link is the web address plus terms.htm, whatever address the core's TERMS line gave;
        without the web address it is the core's."""
        import asyncio
        page = open(os.path.join(play_files.use(), "index.html"), "rb").read()
        for web, want in (("https://games.example.org/", "https://games.example.org/terms.htm"),
                          ("", "http://parlornet:6500/terms.htm")):
            p = P.Play("127.0.0.1", 1, key_file="unused", web=web)
            p.web_port, p.prl_when, p.terms_url = 6500, time.time(), "http://parlornet:6500/terms.htm"
            body = asyncio.run(p.index({"headers": {"host": "parlornet.org:6513"}}, page)).decode()
            self.assertIn('<meta name="pn-terms" content="%s">' % want, body)

    def test_plain_pages_without_the_web_url(self):
        """Without it, the address is the host and the port the web extension declared, as before."""
        body = self.classic_index("")
        self.assertIn('<meta name="pn-classic" content="http://parlornet.org:6500/">', body)
        self.assertEqual(body.count('href="http://parlornet.org:6500/welcome.htm"'), 2)
        body = self.classic_index("", "https://games.example.org/play/", "play.example:6513")
        self.assertIn('<meta name="pn-classic" content="http://games.example.org:6500/">', body)    # the Play URL's host

    def test_no_plain_pages_while_the_web_extension_is_off(self):
        import asyncio
        p = P.Play("127.0.0.1", 1, key_file="unused", web="https://games.example.org/")
        p.prl_when = time.time()                             # no web port: the web extension does not run
        page = open(os.path.join(play_files.use(), "index.html"), "rb").read()
        body = asyncio.run(p.index({"headers": {"host": "parlornet.org:6513"}}, page)).decode()
        self.assertIn('<meta name="pn-classic" content="">', body)
        self.assertIn('href="/welcome.htm"', body)

    def test_protocol_fits(self):
        from parlord import core
        key, name, desc = P.PROTOCOL
        self.assertRegex(key, core.PROTO_KEY_RE)
        self.assertLessEqual(len(name), core.PROTO_NAME_LEN)
        self.assertLessEqual(len(desc), core.PROTO_DESC_LEN)


# ---- the catalog and deploy/start.py ----------------------------------------------------------------------

class Catalog(unittest.TestCase):
    def test_play_is_an_extension_like_the_others(self):
        from adapters import catalog
        self.assertIn(("play", "adapters.playserver", 6513), [a[:3] for a in catalog.ADAPTERS])
        self.assertIn("play", catalog.default_enabled())
        self.assertEqual(catalog.parse("play"), ["play"])
        self.assertEqual(catalog.parse("play,web"), ["web", "play"])
        self.assertNotIn("play", catalog.PUBLISHED)
        with open(os.path.join(ROOT, "Dockerfile")) as f:
            docker = f.read()
        self.assertIn("play:10055", docker)
        self.assertRegex(docker, r"EXPOSE [0-9 ]* 6513\b")
        for script in ("install.sh", "install-split.sh"):
            with open(os.path.join(ROOT, "deploy", script)) as f:
                text = f.read()
            self.assertIn("6513", text, script)
            self.assertIn("PARLOR_PLAY_URL", text, script)
            self.assertIn("PARLOR_PLAY_PROXIES", text, script)
            self.assertIn("PARLOR_WEB_URL", text, script)
            self.assertNotIn("Strict-Transport", text, script)

    def test_install_publishes_play_on_loopback_unless_asked(self):
        import subprocess
        from test_remote_extensions import install_args, published
        self.assertIn("127.0.0.1:6513:6513", published(install_args()[0]))
        self.assertIn("6513:6513", published(install_args(PARLOR_PLAY_OPEN="1")[0]))
        with open(os.path.join(ROOT, "deploy", "install.sh")) as f:
            text = f.read()
        start = text.index("$(for v in")
        loop = text[start:text.index("done)", start) + 5]
        env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "PARLOR_PLAY_URL": "https://games.example.org/play/",
               "PARLOR_PLAY_PROXIES": "172.30.4.1"}
        out = subprocess.run(["sh", "-eu", "-c", "echo " + loop], env=env, capture_output=True, text=True).stdout
        self.assertEqual(out.split(), ["-e", "PARLOR_PLAY_URL=https://games.example.org/play/",
                                       "-e", "PARLOR_PLAY_PROXIES=172.30.4.1"])


class Start(unittest.TestCase):
    """deploy/start.py starts play like any extension, with play.public_url and play.proxies from the settings
    file (else the environment), and gives the web the public URL."""

    def started(self, env, conf=None):
        import importlib.util
        import shutil
        import tempfile
        from unittest import mock
        d = tempfile.mkdtemp(prefix="pndata")
        self.addCleanup(shutil.rmtree, d, True)
        settings = os.path.join(d, "settings.conf")
        if conf:
            with open(settings, "w") as f:
                f.write(conf)
        env = dict(env, PARLOR_DB=os.path.join(d, "parlord.db"), PARLOR_SETTINGS=settings)
        with mock.patch.dict(os.environ, env):
            spec = importlib.util.spec_from_file_location("pnstart_play_%d" % id(env),
                                                          os.path.join(ROOT, "deploy", "start.py"))
            st = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(st)
        started = []
        with mock.patch.dict(os.environ, env), mock.patch.object(st, "capabilities", lambda *a: 0), \
                mock.patch.object(st, "start", lambda name, args: started.append((name, args))), \
                mock.patch.object(st.time, "sleep", mock.Mock(side_effect=KeyboardInterrupt)), \
                mock.patch("builtins.print"), mock.patch.object(st.signal, "signal"), \
                mock.patch.object(st.sys, "argv", ["start.py"]):
            with self.assertRaises(KeyboardInterrupt):
                st.main()
        return dict(started)

    def test_settings_file(self):
        got = self.started({"PARLOR_ADAPTERS": "web,play", "PARLOR_PLAY_URL": "https://env.example/play/"},
                           "play.public_url=https://games.example.org/play/\nplay.proxies=172.30.4.1\n")
        self.assertEqual(got["play"][:3], ["adapters.playserver", "--host", "0.0.0.0"])
        self.assertEqual(got["play"][got["play"].index("--port") + 1], "6513")
        self.assertTrue(got["play"][got["play"].index("--key") + 1].endswith("play.key"))
        self.assertEqual(got["play"][-4:], ["--public-url", "https://games.example.org/play/",
                                            "--proxies", "172.30.4.1"])
        self.assertTrue(got["play"][got["play"].index("--data") + 1].endswith(os.sep + "play"))
        self.assertNotIn("--push-contact", got["play"])
        alone = self.started({"PARLOR_ADAPTERS": "play"}, "play.push_contact=mailto:ops@example.org\n")["play"]
        self.assertEqual(alone[alone.index("--push-contact") + 1], "mailto:ops@example.org")
        self.assertEqual(got["web"][got["web"].index("--play-url") + 1], "https://games.example.org/play/")

    def test_web_url_reaches_play(self):
        """web.public_url (the settings file, else PARLOR_WEB_URL) goes to Play as --web-url as well as to the web."""
        got = self.started({"PARLOR_ADAPTERS": "web,play", "PARLOR_WEB_URL": "https://env.example/"},
                           "web.public_url=https://games.example.org/\n")
        for name in ("web", "play"):
            self.assertEqual(got[name][got[name].index("--web-url" if name == "play" else "--public-url") + 1],
                             "https://games.example.org/")
        got = self.started({"PARLOR_ADAPTERS": "web,play", "PARLOR_WEB_URL": "https://env.example/"})
        self.assertEqual(got["play"][got["play"].index("--web-url") + 1], "https://env.example/")
        got = self.started({"PARLOR_ADAPTERS": "play"})
        self.assertNotIn("--web-url", got["play"])

    def test_environment_and_each_alone(self):
        got = self.started({"PARLOR_ADAPTERS": "play", "PARLOR_PLAY_URL": "https://env.example/play/",
                            "PARLOR_PLAY_PROXIES": "10.0.0.1"})
        self.assertEqual(sorted(got), ["parlord", "play"])            # no web: play alone
        self.assertEqual(got["play"][-4:], ["--public-url", "https://env.example/play/", "--proxies", "10.0.0.1"])
        got = self.started({"PARLOR_ADAPTERS": "web", "PARLOR_PLAY_URL": "", "PARLOR_PLAY_PROXIES": ""})
        self.assertEqual(sorted(got), ["parlord", "web"])             # no play: the web alone
        self.assertNotIn("--play-url", got["web"])


# ---- the web extension with and without Play ---------------------------------------------------------------

class WebOnly(Stack):
    """The 1997 pages with Play disabled: no link to it anywhere, and /play says it is not here."""

    def test_no_play(self):
        _, _, _, body = self.get("/welcome.htm")
        self.assertNotIn("ParlorNet Play", body)
        self.assertNotIn("/play/", body)
        for path in ("/play", "/play/", "/play/play.js"):
            st, loc, _, body = self.get(path)
            self.assertEqual((st, loc), (404, None), path)
            self.assertIn("ParlorNet Play is not offered on this server.", body)
        w = WS(self.web_port, origin="http://parlornet.org:6500", host="parlornet.org:6500")   # no WebSocket here
        self.addCleanup(w.close)
        self.assertEqual(w.status, 404)


class WebAndPlay(unittest.TestCase):
    """The web extension beside a running Play extension: linked at its port, or at play.public_url (and
    then /play answers 301 there)."""

    @classmethod
    def setUpClass(cls):
        cls.core, cls.fe = free_port(), free_port()
        cls.web_port, cls.web2_port, cls.play_port = free_port(), free_port(), free_port()
        cls.keys = make_keys("web", "play")
        cls.procs = procs.owned(cls)
        cls.site = tempfile.mkdtemp(prefix="pnsite")        # the core and the second web extension have a terms page
        os.makedirs(os.path.join(cls.site, "pages"))
        with open(os.path.join(cls.site, "pages", "terms.htm"), "w") as f:
            f.write("<title>Terms and privacy</title>\n<p>This server keeps sign-up emails.</p>\n")
        cls.procs.append(spawn(*stack_args(cls.core, cls.fe, cls.keys), "--auth", "password",
                               "--terms", os.path.join(cls.site, "pages", "terms.htm")))
        cls.procs.append(spawn(*adapter_args("adapters.playserver", cls.play_port, cls.fe, cls.keys, "play")))
        cls.procs.append(spawn(*adapter_args("adapters.web", cls.web_port, cls.fe, cls.keys, "web")))
        cls.procs.append(spawn(*adapter_args("adapters.web", cls.web2_port, cls.fe, cls.keys, "web"),
                               "--play-url", PUBLIC, "--site", cls.site))

    @classmethod
    def tearDownClass(cls):
        kill_all(cls.procs)
        shutil.rmtree(cls.site, True)

    def get(self, port, path):
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        c.request("GET", path, headers={"Host": "parlornet.org:6500"})
        r = c.getresponse()
        return r.status, r.getheader("Location"), r.read().decode("latin-1")

    def welcome_link(self, port):
        """The welcome page's link to Play, once the Play extension has declared itself (or None)."""
        deadline = time.time() + 20
        while True:
            m = re.search(r'<a href="([^"]+)"><b>ParlorNet Play</b></a>', plain(self.get(port, "/welcome.htm")[2]))
            if m or time.time() > deadline:
                return m and m.group(1)
            time.sleep(0.5)

    def test_linked_at_its_port(self):
        want = "http://parlornet.org:%d/play/" % self.play_port
        self.assertEqual(self.welcome_link(self.web_port), want)
        for path in ("/play", "/play/"):
            st, loc, body = self.get(self.web_port, path)
            self.assertEqual((st, loc), (200, None))
            self.assertIn('<a href="%s">' % want, body)

    def test_play_names_the_classic_pages(self):
        """Play's page names the classic pages by their full address: the Host's name, the web's port. Two web
        extensions run here; the core lists protocols by port, and Play takes the first HTTP one, the lower
        port of the two."""
        base = "http://parlornet.org:%d/" % min(self.web_port, self.web2_port)
        deadline = time.time() + 40
        while True:
            c = http.client.HTTPConnection("127.0.0.1", self.play_port, timeout=5)
            c.request("GET", "/play/", headers={"Host": "parlornet.org:6513"})
            body = c.getresponse().read().decode()
            if base in body or time.time() > deadline:
                break
            time.sleep(1)
        self.assertIn('<meta name="pn-classic" content="%s">' % base, body)
        self.assertIn('href="%swelcome.htm"' % base, body)              # the link to the plain web pages
        self.assertNotIn("protocols.htm", body)                         # no list of protocols on either site

    def test_play_names_the_terms_page(self):
        """While a web extension serves the site's terms page, Play's index.html has the meta tag pn-terms with
        its address (the core's SERVICES names it); Play's own page and the client's files stay as they are."""
        deadline = time.time() + 40
        while True:
            c = http.client.HTTPConnection("127.0.0.1", self.play_port, timeout=5)
            c.request("GET", "/play/", headers={"Host": "parlornet.org:6513"})
            body = c.getresponse().read().decode()
            if "pn-terms" in body or time.time() > deadline:
                break
            time.sleep(1)
        m = re.search(r'<meta name="pn-terms" content="(http://parlornet:(\d+)/terms\.htm)">', body)
        self.assertTrue(m, body[:600])
        self.assertIn(int(m.group(2)), (self.web_port, self.web2_port))
        self.assertIn('<meta name="pn-classic" content="http://parlornet.org:', body)    # the classic pages too

    def test_redirect_to_the_public_url(self):
        for path in ("/play", "/play/", "/play/ws"):
            st, loc, _ = self.get(self.web2_port, path)
            self.assertEqual((st, loc), (301, PUBLIC), path)
        self.assertEqual(self.welcome_link(self.web2_port), PUBLIC)



class PlainPagesAtTheWebUrl(unittest.TestCase):
    """The core, a web extension with a terms page and a Play extension that has the web site's address
    (--web-url) and its own (--public-url), both behind a proxy. The core has no web.public_url, so its TRM line
    names the web extension's port. Nothing Play sends a browser shows a port: not its page, its meta tags and
    links, its headers, its files or its errors."""

    @classmethod
    def setUpClass(cls):
        cls.core, cls.fe, cls.web_port, cls.play_port = free_port(), free_port(), free_port(), free_port()
        cls.keys = make_keys("web", "play")
        cls.procs = procs.owned(cls)
        cls.site = tempfile.mkdtemp(prefix="pnsite")
        os.makedirs(os.path.join(cls.site, "pages"))
        with open(os.path.join(cls.site, "pages", "terms.htm"), "w") as f:
            f.write("<title>Terms and privacy</title>\n<p>This server keeps sign-up emails.</p>\n")
        cls.procs.append(spawn(*stack_args(cls.core, cls.fe, cls.keys), "--auth", "password",
                               "--terms", os.path.join(cls.site, "pages", "terms.htm")))
        cls.procs.append(spawn(*adapter_args("adapters.web", cls.web_port, cls.fe, cls.keys, "web"),
                               "--public-url", "https://games.example.org/", "--site", cls.site))
        cls.procs.append(spawn(*adapter_args("adapters.playserver", cls.play_port, cls.fe, cls.keys, "play"),
                               "--public-url", "https://games.example.org/play/",
                               "--web-url", "https://games.example.org/"))

    @classmethod
    def tearDownClass(cls):
        kill_all(cls.procs)
        shutil.rmtree(cls.site, True)

    def get(self, path, method="GET"):
        """A request as the proxy passes it (the Host without a port) -> the whole reply, head and body."""
        s = socket.create_connection(("127.0.0.1", self.play_port), timeout=5)
        try:
            s.sendall(("%s %s HTTP/1.1\r\nHost: games.example.org\r\nConnection: close\r\n\r\n"
                       % (method, path)).encode())
            data = b""
            while True:
                chunk = s.recv(65536)
                if not chunk:
                    return data.decode("latin-1")
                data += chunk
        finally:
            s.close()

    def index(self):
        want = '<meta name="pn-terms" content="https://games.example.org/terms.htm">'
        deadline = time.time() + 40
        while True:
            body = self.get("/play/")
            if want in body or time.time() > deadline:
                return body
            time.sleep(1)

    def test_index(self):
        body = self.index()
        self.assertIn('<meta name="pn-classic" content="https://games.example.org/">', body)
        self.assertIn('<meta name="pn-terms" content="https://games.example.org/terms.htm">', body)
        self.assertEqual(body.count('href="https://games.example.org/welcome.htm"'), 2)    # no-WebGL and no-script
        self.assertNotIn(str(self.web_port), body)
        self.assertNotIn(":65", body)

    def test_nothing_Play_sends_shows_a_port(self):
        self.index()                    # the web extension has declared itself
        shown = []
        for path in ("/", "/play", "/play/", "/play/index.html", "/play/play.js", "/play/play.css", "/play/sw.js",
                     "/play/manifest.webmanifest", "/play/icon.svg", "/play/palette.json", "/play/nothing.js",
                     "/play/ws", "/play/session", "/play/push", "/welcome.htm", "/play/../playserver.py"):
            for method in ("GET", "HEAD"):
                reply = self.get(path, method)
                shown.append((path, reply))
                self.assertTrue(reply.startswith("HTTP/1.1 "), (path, reply[:80]))
                for ports in (self.web_port, self.play_port, 6500, 6513):
                    self.assertNotRegex(reply, r"(?::|port ?)%d\b" % ports, (path, ports))
                self.assertNotRegex(reply, r"https?://[^/\s\"'<>]*:\d+", path)      # no address names any port
        self.assertEqual(self.get("/").split("\r\n")[0], "HTTP/1.1 302 Found")
        self.assertIn("Location: https://games.example.org/play/\r\n", dict(shown)["/"])


class SharedPrefs(unittest.TestCase):
    def test_play_and_web_share_one_namespace(self):
        """Play's PRF data is kept under the web's name, so the Grid Words colors follow a player between
        the 1997 pages and Play; every other extension keeps its own."""
        from parlord import core

        class S:
            def __init__(self, f):
                self.frontend = f
        self.assertEqual(core.Server.pref_ns(S("play")), "web")
        self.assertEqual(core.Server.pref_ns(S("web")), "web")
        self.assertEqual(core.Server.pref_ns(S("telnet")), "telnet")
        self.assertEqual(core.Server.pref_ns(S(None)), core.NATIVE_NS)


# ---- Rummy Tile Classic's colors in Play (docs/design/rummytile-colours.md) -----------------------------------
class RummyTileServed(PlayStack):
    """The Play extension serves the Rummy Tile presets with the page's own policy, and keeps a player's colors
    with PRF."""

    def test_colours(self):
        from adapters import rtpalette
        r, data = self.http("GET", "/play/rummytile-colours.json")
        self.assertEqual(r.status, 200)
        self.assertIn("default-src 'self'", r.getheader("Content-Security-Policy"))
        self.assertEqual(json.loads(data), json.loads(rtpalette.client_json()))
        w, _ = self.signed_in("wsrt", "wsrt-Pass-word")
        self.assertTrue(w.req("PREFS", "SET", "rtcolors", "cvd")[-1].startswith("OK"))
        self.assertIn("PREF\trtcolors\tcvd", w.req("PREFS", "GET", "rtcolors"))


class Release(unittest.TestCase):
    """adapters/play.json pins a release of ParlorNet Play, and tools/fetch_play.py fetches its files and checks
    them."""

    def setUp(self):
        sys.path.insert(0, os.path.join(ROOT, "tools"))
        import fetch_play
        self.F = fetch_play

    def test_the_pins(self):
        m = self.F.load(self.F.manifest_path())
        self.assertEqual(m["repo"], "eric-cgn/parlornet-opengl")
        self.assertRegex(m["tag"], r"^v\d+\.\d+\.\d+$")
        self.assertEqual(sorted(e["file"] for e in m["files"]), sorted(play_files.FILES))
        for e in m["files"]:
            self.assertRegex(e["sha256"], r"^[0-9a-f]{64}$")
            self.assertTrue(P.FILE_RE.match("/play/" + e["file"]), e["file"])     # the extension serves each

    def test_fetch_checks_each_file(self):
        import hashlib
        import io
        import tempfile
        good, bad = b"the program", b"something else"
        m = {"repo": "eric-cgn/parlornet-opengl", "tag": "v9.9.9",
             "files": [{"file": "play.wasm", "sha256": hashlib.sha256(good).hexdigest()},
                       {"file": "play.js", "sha256": hashlib.sha256(good).hexdigest()}]}
        asked = []

        def opener(url, timeout):
            asked.append(url)
            return io.BytesIO(good if url.endswith("play.wasm") else bad)
        with tempfile.TemporaryDirectory() as d:
            problems = self.F.fetch(m, d, opener)
            self.assertEqual(asked, ["https://github.com/eric-cgn/parlornet-opengl/releases/download/v9.9.9/play.wasm",
                                     "https://github.com/eric-cgn/parlornet-opengl/releases/download/v9.9.9/play.js"])
            self.assertEqual(len(problems), 1)
            self.assertIn("play.js", problems[0])
            self.assertEqual(sorted(os.listdir(d)), ["play.wasm"])     # the one that differs is not written
            asked.clear()
            self.F.fetch(m, d, opener)
            self.assertNotIn("play.wasm", " ".join(asked))              # a file already there and checked is kept


class FetchRetries(unittest.TestCase):
    """tools/fetch_play.py against a server on this machine that fails as GitHub's release downloads sometimes do."""

    BODY = b"the program"

    def setUp(self):
        import hashlib
        import http.server
        import threading
        import urllib.request
        sys.path.insert(0, os.path.join(ROOT, "tools"))
        import fetch_play
        self.F = fetch_play
        self.m = {"repo": "eric-cgn/parlornet-opengl", "tag": "v9.9.9",
                  "files": [{"file": "play.wasm", "sha256": hashlib.sha256(self.BODY).hexdigest()}]}
        self.script = []            # what the next requests get: a status, "reset", "cut" or "ok" (the last repeats)
        self.asked = []
        self.waits = []
        test = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                test.asked.append(self.path)
                how = test.script.pop(0) if len(test.script) > 1 else test.script[0]
                if how == "reset":
                    self.close_connection = True
                    return                          # hang up with no reply
                if how in ("ok", "other", "cut"):
                    body = b"something else" if how == "other" else test.BODY
                    self.send_response(200)
                    self.send_header("Content-Length", str(len(body) + (10 if how == "cut" else 0)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                self.send_response(how)
                self.send_header("Content-Length", "0")
                self.end_headers()

            def log_message(self, *args):
                pass

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, args=(0.02,), daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        base = "http://127.0.0.1:%d/" % self.server.server_address[1]
        self.opener = lambda url, timeout: urllib.request.urlopen(base + url.rsplit("/", 1)[1], timeout=timeout)
        self.out = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.out, True)

    def fetch(self):
        return self.F.fetch(self.m, self.out, self.opener, self.waits.append)

    def test_a_server_that_fails_twice_then_answers(self):
        self.script = [618, "reset", "ok"]
        self.assertEqual(self.fetch(), [])
        self.assertEqual(len(self.asked), 3)
        self.assertEqual(self.waits, [1, 2])
        with open(os.path.join(self.out, "play.wasm"), "rb") as f:
            self.assertEqual(f.read(), self.BODY)

    def test_a_body_cut_short_is_fetched_again(self):
        self.script = [503, "cut", "ok"]
        self.assertEqual(self.fetch(), [])
        self.assertEqual(len(self.asked), 3)
        self.assertEqual(self.waits, [1, 2])

    def test_a_server_that_always_fails(self):
        self.script = [502]
        problems = self.fetch()
        self.assertEqual(len(problems), 1)
        self.assertIn("play.wasm", problems[0])
        self.assertIn("HTTP 502, after 5 attempts", problems[0])
        self.assertEqual(len(self.asked), 5)
        self.assertEqual(self.waits, [1, 2, 4, 8])
        self.assertEqual(os.listdir(self.out), [])

    def test_a_connection_that_is_always_reset(self):
        self.script = ["reset"]
        problems = self.fetch()
        self.assertEqual(len(problems), 1)
        self.assertIn("after 5 attempts", problems[0])
        self.assertEqual(len(self.asked), 5)
        self.assertEqual(os.listdir(self.out), [])

    def test_a_file_that_is_not_there_is_asked_for_once(self):
        self.script = [404]
        problems = self.fetch()
        self.assertEqual(len(problems), 1)
        self.assertIn("HTTP 404", problems[0])
        self.assertEqual(len(self.asked), 1)
        self.assertEqual(self.waits, [])

    def test_a_wrong_file_is_never_kept_or_fetched_again(self):
        self.script = [500, "other"]
        problems = self.fetch()
        self.assertEqual(len(problems), 1)
        self.assertIn("SHA-256", problems[0])
        self.assertEqual(len(self.asked), 2)
        self.assertEqual(os.listdir(self.out), [])


if __name__ == "__main__":
    unittest.main()
