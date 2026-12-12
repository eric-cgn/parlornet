"""Shared pieces for server-side adapters: a client of the native protocol
over the frontend channel (docs/security-design.md), the sign-in helper for
line-based game-network adapters, and the gate that counts an adapter's
connections before and after sign-in."""
import asyncio
import os
import re
import socket
import ssl
import time

from parlord.accounts import as_ip, trusted_proxy
from parlord.agreement import from_token, text as agreement_text
from parlord.auth import NEWPASS_TEXT
from parlord.commands import MOTD_BOTTOM, MOTD_TOP, SCORES_NOTE, framed_motd, score_text  # noqa: F401
from parlord.frontends import client_context, read_key
from parlord.wire import text_in
from parlord.replies import (SCORE_FIELDS, err_code, err_text, is_ok, ok_fields, parse_client,  # noqa: F401
                             parse_clients, parse_hidden, parse_players, parse_privacy, parse_profile, parse_score, parse_top,
                             pending_invites)

from . import report  # noqa: E402


class CoreError(Exception):
    """A refusal or a failure; code is the core's ERROR code (NOPLAYER, NAMEINUSE, ...) when it sent one."""

    def __init__(self, text="", code=None):
        super().__init__(text)
        self.code = code


class Refused(ValueError):
    """What a player typed or filled in makes no move: the reason, in the player's own words, to show them
    (a Grid Words word started on a played square)."""


BAD_CHARS = re.compile(r"[\x00-\x1f\x7f]")


CLAIM_LEN = 40      # IDENTIFY PROGRAM and IDENTIFY MACHINE (docs/protocol.md, Clients and machines)


def claim_text(text, most=CLAIM_LEN):
    """A client program's or a machine's name as IDENTIFY sends it: printable ASCII only, runs of spaces made
    one, trimmed, at most most characters (the core cleans it the same way)."""
    text = " ".join("".join(c if " " <= c <= "~" else " " for c in str(text or "")).split())
    return text[:most].rstrip()


def typed_text(text):
    """What a person typed or filled in, ready to be a field of a request: each TAB turned into four spaces. A TAB
    in a field would be another field (docs/protocol.md, Writing a line), so whoever takes text from a person
    does this before it builds a request."""
    return text.replace("\t", "    ")


def clean(value):
    """True if a value may go into a request line: no CR, LF or other control
    character (a line break inside would be a second request to the core)."""
    return not BAD_CHARS.search(value)


MAX_LINE = 127      # the longest request line in characters, TABs included and the ending not (docs/protocol.md, Framing)


def check_line(fields):
    """The fields of a request, if they make a line of at most MAX_LINE characters; else a CoreError with the code
    TOOLONG, before anything is sent (the core would answer ERROR TOOLONG and close the connection)."""
    if len("\t".join(str(f) for f in fields)) > MAX_LINE:
        raise CoreError("a request is at most %d characters" % MAX_LINE, "TOOLONG")
    return fields
FINALS = ("OK", "ERROR", "ASK", "MORE")     # a reply ends at the first line that starts with one of these fields


def split_line(line):
    """A line the core sent -> its fields (cut at TAB; the empty ones at the end are dropped)."""
    f = line.split("\t")
    while len(f) > 1 and f[-1] == "":
        f.pop()
    return f


def core_error(final):
    """The ERROR line of a reply, or any other final line that is not OK -> CoreError (its code, its text)."""
    f = split_line(final)
    if f[0] == "ERROR":
        return CoreError(f[2] if len(f) > 2 else "", f[1] if len(f) > 1 else "")
    return CoreError(final.replace("\t", " "))


def parse_games(lines):
    """GAME lines -> [{key: type/ver, rules, name, min, max, flags}] (min and max are None if absent)."""
    out = []
    for l in lines:
        f = split_line(l)
        if f[0] == "GAME" and len(f) >= 4:
            lo, hi = (int(f[4]), int(f[5])) if len(f) >= 6 and f[4].isdigit() and f[5].isdigit() else (None, None)
            out.append({"key": f[1], "rules": f[2], "name": f[3], "min": lo, "max": hi,
                        "flags": f[6].split(",") if len(f) > 6 and f[6] else []})
    return out


def parse_tables(lines):
    """TABLE lines -> list of dicts ("vis" is "public" or "private"). "clients": {seat: what its player plays
    with} from the CLIENT lines after a TABLE line (LIST clients), {} without them. "bots": the seats held by
    bots (bot=)."""
    out = []
    for l in lines:
        f = split_line(l)
        if f[0] == "CLIENT" and out and len(f) >= 3 and f[1].isdigit() and f[2].strip():
            out[-1]["clients"][int(f[1])] = f[2].strip()
        if f[0] == "TABLE" and len(f) >= 7:
            filled, seats = f[4].split("/")
            seated = f[6].split(",")
            turn = next((int(x[5:]) for x in f[7:] if x.startswith("turn=") and x[5:].isdigit()), 0)
            vis = next((x[4:] for x in f[7:] if x.startswith("vis=")), "public")
            held = next((x[4:] for x in f[7:] if x.startswith("bot=")), "")
            out.append({"id": f[1], "key": f[2], "rules": f[3], "filled": int(filled),
                        "seats": int(seats), "status": f[5], "seated": seated,
                        "names": [n for n in seated if n != "-"],
                        "seat_of": {n: i for i, n in enumerate(seated) if n != "-"}, "turn": turn, "vis": vis,
                        "clients": {}, "bots": {int(x) for x in held.split(",") if x.isdigit()}})
    return out


def parse_invites(lines):
    """INVITATION lines -> list of dicts; "seat" is -1 when no seat is held."""
    out = []
    for l in lines:
        f = split_line(l)
        if f[0] == "INVITATION" and len(f) >= 6:
            seat = next((int(x[5:]) for x in f[6:] if x.startswith("seat=") and x[5:].isdigit()), -1)
            out.append({"id": f[1], "key": f[2], "rules": f[3], "from": f[4], "status": f[5], "seat": seat})
    return out


# The telnet extension's movement-key setting, kept with PREFS (CoreClient.load_pref and save_pref):
#     keys = await core.load_pref(MOVE_KEYS_PREF, MOVE_KEYS, MOVE_KEYS[0])    # at sign-in
#     await core.save_pref(MOVE_KEYS_PREF, keys)                              # when the player changes it
MOVE_KEYS_PREF = "movekeys"
MOVE_KEYS = ("arrows", "ijkl", "esdf", "wasd", "hjkl")

# Whether telnet has offered the tutorial (adapters/telnet_tutorial.py) at a sign-in, kept with PREFS so the
# question comes once. It is "new" until it has been asked, and then the answer, "yes" or "no".
TUTORIAL_PREF = "tutorial"
TUTORIAL_STATES = ("new", "yes", "no")

# Which side a Backgammon player's home board is drawn on (points 1-6 at the bottom right, or the mirror image
# with them at the bottom left), kept with PREFS by the telnet and web extensions (Play shares the web's).
# Only the drawing changes: the moves and point numbers stay the same. A missing value is "right".
BG_HOME_PREF = "bghome"
BG_HOMES = ("right", "left")


# ---- the gate: an adapter's connections, before and after sign-in -----------------------

ACT_EVERY = float(os.environ.get("PARLOR_ACT_EVERY", "30"))     # a player's typing is reported to the core
                                                                # (ACT) at most this often (tests set less)
LOGIN_SECS = 120.0          # to send the first (login) line after connecting
LOGIN_TOTAL_SECS = 300.0    # to finish signing in after connecting, as the core allows on the public port
PENDING_MAX = 20            # connections that have not signed in yet, per adapter (at least; see Gate)
PENDING_PER_ADDR = 4        # ... from one client address (IPv6: one /48)


def peer_addr(writer):
    peer = writer.get_extra_info("peername") if writer is not None else None
    return peer[0] if peer else ""


KEEPALIVE = (60, 30, 4)     # TCP keepalive on a player's connection: idle seconds, seconds between probes, probes


def keepalive(writer, idle=KEEPALIVE[0], interval=KEEPALIVE[1], count=KEEPALIVE[2]):
    """TCP keepalive on an accepted connection, where the platform has it: the kernel probes a peer that has
    been silent for idle seconds (the peer's own TCP answers; nothing reaches the program on either side), so a
    dead peer is found and a NAT on the way sees traffic. Every long-lived player connection calls this when
    it is accepted. -> True if it was set."""
    sock = writer.get_extra_info("socket") if writer is not None else None
    if sock is None:
        return False
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
        idle_opt = getattr(socket, "TCP_KEEPIDLE", None) or getattr(socket, "TCP_KEEPALIVE", None)   # macOS: the latter
        for opt, value in ((idle_opt, idle), (getattr(socket, "TCP_KEEPINTVL", None), interval),
                           (getattr(socket, "TCP_KEEPCNT", None), count)):
            if opt is not None:
                sock.setsockopt(socket.IPPROTO_TCP, opt, value)
        return True
    except OSError:
        return False


def forwarded_client(peer, headers, proxies):
    """(the client's address, the scheme it came over or None) for a request from peer. From one of the
    trusted proxies: the last address of X-Forwarded-For that is not a proxy (a malformed entry stops the
    walk at the one after it), and X-Forwarded-Proto; from anywhere else, the peer and None."""
    ip = as_ip(peer)
    if not trusted_proxy(ip, proxies):
        return peer, None
    addr = str(ip)
    for x in reversed(headers.get("x-forwarded-for", "").split(",")):
        hop = as_ip(x)
        if hop is None:
            break
        addr = str(hop)
        if not trusted_proxy(hop, proxies):
            break
    proto = headers.get("x-forwarded-proto", "").split(",")[-1].strip().lower()
    return addr, proto if proto in ("http", "https") else None


def addr_key(addr):
    """The key for per-address limits: as the core's (IPv6 by its /48, an
    IPv4-mapped address as IPv4), or the text itself if it is not an address."""
    from parlord.accounts import source_key
    return source_key(addr) or addr or "?"


class Gate:
    """Counts an adapter's connections: those still signing in (at most
    pending_max, which grows with max_signed, and per_addr from one address,
    IPv6 by its /48) and those signed in (at most max_signed). A newcomer over
    its address's limit closes that address's least active pending
    connection. When all pending places are taken, the newest arrival at an
    address holding more than the newcomer's would is closed; if no address
    does (every one holds one, say), the newcomer waits outside. So neither a
    few addresses holding many connections nor many holding one each can
    close a player who is already signing in.
    An adapter opens its connection to the core only for a client that has
    sent a login line, so idle connects cost the core nothing, and what the
    adapter can hold open there is bounded by these counts."""

    def __init__(self, max_signed, pending_max=None, per_addr=PENDING_PER_ADDR):
        self.max_signed, self.per_addr = max_signed, per_addr
        self.pending_max = pending_max or max(PENDING_MAX, max_signed)
        self.signed = 0
        self.pending = {}           # address key -> [Ticket, ...] still signing in
        self.notice = b"\r\nParlorNet is full. Please try again in a few minutes.\r\n"     # to a connection closed for a newcomer

    def admit(self, addr, writer=None):
        """A ticket for a new connection, or None: the signed-in places are
        full, or the pending ones are and no address holds more than the
        newcomer's would (then the newcomer, the newest arrival, waits outside,
        and nobody already waiting is closed for it)."""
        if self.signed >= self.max_signed:
            report.event("limit.hit", addr=addr, limit="full", **report.here())
            return None
        key = addr_key(addr)
        mine = len(self.pending.get(key, ()))
        if mine >= self.per_addr:
            report.event("limit.hit", addr=addr, limit="per_address", **report.here())
            self.close(min(self.pending[key], key=lambda t: t.last))       # its own least active
        elif sum(len(v) for v in self.pending.values()) >= self.pending_max:
            most = max(len(v) for v in self.pending.values())
            if most <= mine + 1:
                report.event("limit.hit", addr=addr, limit="full", **report.here())
                return None
            # the newest arrival among the addresses holding the most
            self.close(max((t for v in self.pending.values() if len(v) == most for t in v), key=lambda t: t.born))
        t = Ticket(self, key, writer)
        self.pending.setdefault(key, []).append(t)
        report.event("conn.open", addr=addr, **report.here())
        return t

    def close(self, t):
        t._unpend()
        t.state = "gone"
        if t.writer is not None:
            try:
                if self.notice:
                    t.writer.write(self.notice)
                t.writer.transport.abort()
            except Exception:
                pass


class Ticket:
    def __init__(self, gate, addr, writer=None):
        self.gate, self.addr, self.writer, self.state = gate, addr, writer, "pending"
        self.born = self.last = time.monotonic()

    def touch(self):
        """The client sent something during its login (it is not idle)."""
        self.last = time.monotonic()

    def _unpend(self):
        q = self.gate.pending.get(self.addr, [])
        if self in q:
            q.remove(self)
        if not q:
            self.gate.pending.pop(self.addr, None)

    def sign_in(self):
        """The connection signed in: True if there is room for it among the signed-in ones."""
        if self.state != "pending":
            return self.state == "signed"
        if self.gate.signed >= self.gate.max_signed:
            return False
        self._unpend()
        self.gate.signed += 1
        self.state = "signed"
        return True

    def release(self):
        if self.state == "pending":
            self._unpend()
        elif self.state == "signed":
            self.gate.signed -= 1
        self.state = "gone"


CAPS_LETTERS = {"text": "t", "secret": "s", "yn": "y", "info": "i", "more": "m"}


class NeedAuth(CoreError):
    """The server asks for a value during sign-in, sign-up or a reset (INFO lines
    to show first, then ASK field label [secret] [yn] [cred] [new])."""

    def __init__(self, field, label, secret, info=(), yn=False, cred=False, new=False, text=()):
        super().__init__("needs %s" % label)
        self.field, self.label, self.secret = field, label, secret
        self.info, self.yn, self.cred, self.new = list(info), yn, cred, new
        self.text = list(text)      # a long text to read first (TEXT lines), sent only to a connection that pages


class CoreClient:
    """One connection to parlord's frontend channel speaking protocol.md: TLS
    1.3 with this frontend's pre-shared key (key_file, from --key or
    PARLOR_FRONTEND_KEY). An adapter is just a client of the core, as
    architecture.md says. After sign-in it holds the session id (sid) the
    core issued; it never keeps a credential. It signs in with the name alone
    and answers only what the core asks (docs/accounts.md).

    A request is its fields, and the core's lines are TAB separated:
    req("MOVE", "3", "d3") -> (the lines before the final one, the final line). A reply ends at the first
    line whose first field is OK, ERROR, ASK or MORE. split_line() cuts a line into its fields."""

    key_file = os.environ.get("PARLOR_FRONTEND_KEY")

    def __init__(self, reader, writer):
        self.r, self.w = reader, writer
        self.greeting = ""
        self.sid = None          # the session handle: never shown to a player, never logged
        self.name = None
        self.auth, self.label, self.signup = "password", "Password", "password"   # from the greeting
        self.chat = "open"       # chat.mode, from the greeting's CHAT=: open, preset or off
        self.input_at = self.act_at = 0.0     # the player's last input; the last ACTIVITY sent for it
        self.act_ok = True                     # False on a core without ACTIVITY
        self.line_lock = asyncio.Lock()        # one request on the wire at a time: see _req()

    @classmethod
    async def connect(cls, host, port, key_file=None):
        path = key_file or cls.key_file
        if not path:
            raise CoreError("this frontend has no key for the core (--key or PARLOR_FRONTEND_KEY)")
        try:
            ident, _, key = read_key(path)
        except (OSError, ValueError) as e:
            raise CoreError("cannot read the frontend key %s: %s" % (path, e))
        try:
            r, w = await asyncio.wait_for(asyncio.open_connection(
                host, port, ssl=client_context(ident, key), server_hostname="parlord", limit=4096), 10)
        except ConnectionRefusedError:
            raise
        except (ssl.SSLError, ConnectionError, asyncio.IncompleteReadError) as e:
            raise CoreError("the core refused this frontend's key (%s)" % (getattr(e, "reason", None)
                                                                         or type(e).__name__))
        so = w.get_extra_info("ssl_object")
        if so is None or so.version() != "TLSv1.3" or not so.session_reused:
            w.close()
            raise CoreError("the frontend channel is not TLS 1.3 with this frontend's key")
        c = cls(r, w)
        c.greeting = await c.readline()
        for f in split_line(c.greeting)[2:]:
            k, _, v = f.partition("=")
            if k == "CHAT":
                c.chat = v
            elif k == "AUTH":
                c.auth = v
                c.label = {"none": "", "password": "Password"}.get(v, v)
            elif k == "SIGNUP":
                c.signup = v
            elif k == "LABEL":
                c.label = v
        return c

    async def readline(self):
        line = await asyncio.wait_for(self.r.readline(), 35)
        if not line:
            raise CoreError("the game server closed the connection")
        return line.decode("ascii", "replace").rstrip("\r\n")

    def user_input(self):
        """The player typed or clicked something (the adapter calls this for every command): the next
        request reports it to the core first (ACTIVITY, at most every ACT_EVERY seconds), so a player who only
        uses this frontend's own commands (a chat, who) still counts as online. What the adapter does on
        its own (its polls) never calls this."""
        self.input_at = time.monotonic()

    async def req(self, *fields):
        """Send one request, its fields joined with TAB; returns (data_lines, final_line). A field with a
        control character in it (TAB, CR or LF from a form field or a login packet, which would make another
        field or a second request) is refused here, for every adapter. Input the player made since the last
        ACTIVITY is reported first (user_input)."""
        if (self.act_ok and self.sid and self.input_at > self.act_at and fields != ("ACTIVITY",)
                and time.monotonic() - self.act_at >= ACT_EVERY):
            self.act_at = time.monotonic()
            _, final = await self._req("ACTIVITY")
            if split_line(final)[:2] == ["ERROR", "UNKNOWN"]:
                self.act_ok = False
        return await self._req(*fields)

    async def batch(self, fields, body):
        """Send a request whose last field gives the length of a body that follows its line (ANALYTICS,
        docs/protocol.md, Analytics): fields are the fields before the length, which is added here, in bytes.
        -> (data_lines, final_line) as req() does."""
        return await self._req(*fields, len(body), body=body)

    async def _req(self, *fields, body=b""):
        """One request and its whole reply. A session's commands and its poller share this connection, and a
        second request that started before the first one's reply had come would read the same stream (the stream
        reader allows one reader at a time and ends the session), so a request waits here for the one before it."""
        fields = [str(f) for f in fields]
        if not all(clean(f) for f in fields):
            raise CoreError("that has characters that cannot be used")
        line = "\t".join(check_line(fields))
        async with self.line_lock:
            self.w.write((line + "\r\n").encode("ascii", "replace") + body)
            await self.w.drain()
            out = []
            while True:
                line = await self.readline()
                if line.split("\t", 1)[0] in FINALS:
                    return out, line
                out.append(line)

    def _signed(self, name, final, data=()):
        f = split_line(final)
        if f[0] == "ASK":
            info = [(split_line(l) + [""])[1] for l in data if l.split("\t", 1)[0] == "INFO"]
            text = [(split_line(l) + [""])[1] for l in data if l.split("\t", 1)[0] == "TEXT"]
            raise NeedAuth(f[1], f[2] if len(f) > 2 else f[1], "secret" in f[3:], info,
                           "yn" in f[3:], "cred" in f[3:], "new" in f[3:], text)
        if f[0] != "OK":
            raise core_error(final)
        if len(f) < 2 and self.sid:         # the end of a flow while signed in (a password change)
            return self.sid
        if len(f) < 2:
            raise CoreError("the core sent no session")
        self.name = name
        self.sid = f[1]
        return self.sid

    @staticmethod
    def _caps(kinds):
        """The caps= option for the step kinds this client can show (text, secret, yn, info, more); none for no choice."""
        letters = "".join(CAPS_LETTERS[k] for k in sorted(kinds or ()) if k in CAPS_LETTERS)
        return ["caps=" + letters] if letters else []

    async def signin(self, name, caps=None, key=None, password=None):
        """SIGNIN: sign in with the name alone (a frontend never sends a credential the core has not asked
        for); returns the session id. A name with no account is refused (CoreError, code NOPLAYER): sign up
        with register(). caps: the step kinds this client can show; the core refuses a step outside them
        (CoreError, code CANNOT). key and password are a credential the caller has in hand already (a stored
        sign-in key, a password a client sent in its login packet). Raises NeedAuth when the server asks for
        a value: answer with answer()."""
        self.name = name
        fields = ["SIGNIN", name] + self._caps(caps)
        if key:
            fields.append("key=" + key)
        if password:
            fields.append("password=" + password)
        data, final = await self.req(*fields)
        return self._signed(name, final, data)

    async def register(self, name, caps=None):
        """REGISTER: sign up only, the server's sign-up steps for a new name (NeedAuth for each); a taken name
        is refused (CoreError, code NAMEINUSE), a reserved word too (RESERVED)."""
        self.name = name
        data, final = await self.req("REGISTER", name, *self._caps(caps))
        return self._signed(name, final, data)

    async def resume(self, sid):
        """SESSION: resume a session this frontend was issued; returns the player's name."""
        data, final = await self.req("SESSION", sid)
        f = split_line(final)
        if f[0] != "OK" or len(f) < 2:
            raise core_error(final)
        self.name, self.sid = f[1], sid
        return self.name

    async def out(self, everywhere=False):
        """SIGNOUT (this session) or SIGNOUT all."""
        data, final = await self.req(*(("SIGNOUT", "all") if everywhere else ("SIGNOUT",)))
        self.sid = None
        return split_line(final)[0] == "OK"

    async def finish(self):
        """End this connection's session (if any) and close: for frontends that
        hold one connection per player (telnet, IOS, FIBS, Outland)."""
        if self.sid:
            try:
                await asyncio.wait_for(self.out(), 5)
            except (CoreError, OSError, asyncio.TimeoutError):
                pass
        self.close()

    async def source(self, addr):
        """SOURCE: the client's address, for the core's per-address limits on
        sign-up and mail (sent once, before SIGNIN; ignored if not an address)."""
        if addr:
            await self.req("SOURCE", addr)

    async def claim(self, prog, mach=""):
        """IDENTIFY: tell the core which client program (and version) and which machine the player this
        connection serves is using, so their turns are recorded with them (docs/protocol.md, Clients and
        machines). Each is cleaned here as the core cleans it (claim_text); an empty one is not sent. Never
        raises for a refusal: play goes on without it."""
        for field, text in (("PROGRAM", claim_text(prog)), ("MACHINE", claim_text(mach))):
            if text:
                try:
                    await self.req("IDENTIFY", field, text)
                except CoreError:
                    pass

    async def motd(self):
        """The message of the day as a list of lines ([] if none)."""
        return await self.text("motd")

    async def text(self, name):
        """A named text of the server, motd or terms (GET name), as a list of lines ([] if it has none)."""
        data, final = await self.req("GET", name)
        if split_line(final)[0] != "OK":
            return []
        return [(l.split("\t", 1) + [""])[1] for l in data if l.split("\t", 1)[0] == "TEXT"]

    async def answer(self, field, value):
        """ANSWER: the value the server asked for (NeedAuth); returns the session id when the flow is done."""
        data, final = await self.req(*(("ANSWER", field, value) if value != "" else ("ANSWER", field)))
        return self._signed(self.name, final, data)

    async def pwd(self):
        """Start a password change (sign-in password): raises NeedAuth for each
        step (answer with answer()); returns when it is done."""
        data, final = await self.req("PASSWORD")
        return self._signed(self.name, final, data)

    # ---- staying signed in (KEY; docs/protocol.md, Staying signed in) ----------------------------------
    # A sign-in key is a credential: an adapter keeps it only where its client stores it (a cookie of its
    # own), never shows it on a page, in a URL or in a log, and forgets it when the player signs out.

    async def key_new(self, label=""):
        """KEY NEW: a sign-in key for this computer, right after signing in with the password. The key, or
        None when the core gives none (the reason does not matter: the player just signs in next time)."""
        label = claim_text(label, 32)
        data, final = await self.req(*(("KEY", "NEW", label) if label else ("KEY", "NEW")))
        f = split_line(final)
        return f[1] if f[0] == "OK" and len(f) == 2 else None

    async def key_signin(self, name, key):
        """Sign in with a sign-in key (SIGNIN name key=key), which answers the password question. Returns the
        session id. It raises CoreError when the key is refused (code NOKEY, so forget it) or anything else
        stops it."""
        return await self.signin(name, key=key)

    async def keys(self):
        """KEY LIST: [{"n", "made", "used", "here", "label"}] of the signed-in player's sign-in keys."""
        data, final = await self.req("KEY", "LIST")
        if split_line(final)[0] != "OK":
            raise core_error(final)
        rows = [split_line(l) for l in data]
        return [{"n": int(f[1]), "made": f[2], "used": f[3], "here": f[4] == "here", "label": f[5] if len(f) > 5 else ""}
                for f in rows if f[0] == "KEY" and len(f) >= 5 and f[1].isdigit()]

    async def key_del(self, which=None):
        """KEY DELETE [n|all]: forget this session's key, a listed one or every one. True if the core did."""
        data, final = await self.req(*(("KEY", "DELETE") if which is None else ("KEY", "DELETE", which)))
        return split_line(final)[0] == "OK"

    # ---- a little data per player for this server extension (PREFS; docs/protocol.md) -------------
    # The core keeps it under this extension's key name for the player signed in on this connection,
    # and only that. Keys are 1 to 12 of A-Z a-z 0-9 _ - (case-insensitive), values 1 to 56 printable
    # ASCII characters; at most 16 keys and 1024 bytes per player. Never a secret: no credential, code
    # or session id goes in here (docs/security-design.md).

    async def prefs(self):
        """Every key this extension keeps for the signed-in player: {key: value}. CoreError if refused."""
        data, final = await self.req("PREFS", "LIST")
        if split_line(final)[0] != "OK":
            raise core_error(final)
        rows = [split_line(l) for l in data]
        return {f[1]: f[2] for f in rows if f[0] == "PREF" and len(f) == 3}

    async def pref_get(self, key):
        """One key's value, or None if it is not set. CoreError if refused."""
        data, final = await self.req("PREFS", "GET", key)
        if split_line(final)[0] != "OK":
            raise core_error(final)
        got = [split_line(l) for l in data if l.split("\t", 1)[0] == "PREF"]
        return got[0][2] if got and len(got[0]) == 3 else None

    async def pref_set(self, key, value):
        """Keep a value (CoreError with code BADKEY, BADVALUE or LIMIT if refused)."""
        data, final = await self.req("PREFS", "SET", key, value)
        if split_line(final)[0] != "OK":
            raise core_error(final)

    async def pref_del(self, key):
        data, final = await self.req("PREFS", "DELETE", key)
        if split_line(final)[0] != "OK":
            raise core_error(final)

    async def load_pref(self, key, choices, default):
        """For a setting read at sign-in: the kept value if it is one of choices (compared in lower
        case), else default. Never raises for a refusal, so a sign-in never fails over a preference."""
        try:
            value = await self.pref_get(key)
        except CoreError:
            return default
        value = (value or "").lower()
        return value if value in [c.lower() for c in choices] else default

    async def save_pref(self, key, value):
        """For a setting saved when the player changes it: True if kept, False if refused (the
        setting still applies for this connection). A lost connection is CoreError (False) as well;
        OSError and timeouts still raise."""
        try:
            await self.pref_set(key, value)
            return True
        except CoreError:
            return False

    def close(self):
        try:
            self.w.close()
        except Exception:
            pass


async def confirm_signup(name, prompt, show=None):
    """The question an email sign-up asks of a name with no account, because the name may be a typing mistake and
    the answer to the next question is an address that gets a mail: "Sign up as tia? (y/n)". Asked again for any
    other answer. -> None for yes, else the reason to show."""
    if show is not None:
        await show(["%s is not signed up on this server." % name])
    while True:
        said = (await prompt("Sign up as %s? (y/n)" % name, False)).strip().lower()
        if said in ("y", "yes"):
            return None
        if said in ("n", "no"):
            return "Not signed up"
        if not said:
            return "No answer came to: Sign up as %s? (y/n). Log in again and type it at the prompt." % name


async def sign_in_lines(core, name, password, prompt=None, show=None, mode="any", unknown=None):
    """Sign-in, sign-up and reset for line-based game-network adapters (IOS,
    FIBS, Outland), in the client's own window before the player joins the
    lobby. The core drives the steps (docs/accounts.md):
      info  -> show(lines)             lines to display
      ask   -> prompt(label, secret)   a line typed back ("" if none came)
      yn    -> prompt("label", False)  y or n
    The name alone goes to the core, with the step kinds this client can show (caps=). What the client already
    supplied (its password field) answers only the first question flagged cred (the account's password, or a
    password chosen at sign-up), with ANSWER. If no such question comes (method none, an email sign-up) it is
    dropped, never sent, logged or kept: this helper never puts it in SIGNIN as password=.
    Without prompt (a client that cannot be asked anything after its login
    packet) the frontend declares only "secret", the core refuses any other
    step cleanly, and the password answers every credential question (so it
    also confirms itself at a password sign-up). A new password asked after a
    temporary one (ASK ... new, not cred) needs a prompt: without one the
    reason is NEWPASS_TEXT, to sign in on the web or by telnet first. Returns
    None when signed in, else the reason to show (without the wait= prefix).
    mode: "any" (SIGNIN, and REGISTER when the name has no account: the convention of IOS clients, which under
    an email sign-up asks "Sign up as tia? (y/n)" first), "signin"
    (SIGNIN only: such a name is refused with the text unknown, or the server's; under sign-in none, where a
    name is the whole sign-in and nothing can be lost to a typing mistake, it is "any"), "signup" (REGISTER)."""
    kinds = {"secret"}
    if prompt is not None:
        kinds |= {"text", "yn"}
    if show is not None:
        kinds.add("info")
    if mode == "signin" and core.auth == "none":
        mode = "any"
    try:
        try:
            if mode == "signup":
                await core.register(name, kinds)
            else:
                try:
                    await core.signin(name, kinds)
                except NeedAuth:
                    raise
                except CoreError as e:
                    if e.code != "NOPLAYER" or mode != "any":
                        raise
                    if prompt is not None and core.signup == "email":
                        refused = await confirm_signup(name, prompt, show)
                        if refused:
                            return refused
                    await core.register(name, kinds)
        except NeedAuth:
            raise
        return None
    except NeedAuth as first:
        ask = first
    except CoreError as e:
        if e.code == "NOPLAYER" and unknown:
            return unknown
        return no_wait(str(e))
    while True:
        if ask.info and show is not None:
            await show(ask.info)
        answer = None
        if ask.cred and password:
            answer = password
            if prompt is not None:
                password = None     # with prompts, the field answers the first credential question only
        elif prompt is not None:
            answer = (await prompt(ask.label, ask.secret)).strip()
        if not answer:
            if prompt is None and ask.cred:
                label = ask.label.lower()
                return "%s needs its %s%s." % (name, label, "" if label == "password" else " as the password")
            if prompt is None and ask.new:
                return NEWPASS_TEXT
            if prompt is None:
                return ("This client cannot answer the next question (%s); sign up or sign in on the web or "
                        "by telnet." % ask.label)
            return "No answer came to: %s. Log in again and type it at the prompt." % ask.label
        answer = text_in(answer)
        if len(answer) > 64:
            return "That is not a valid answer to %s." % ask.label.lower()
        try:
            await core.answer(ask.field, answer)
            return None
        except NeedAuth as again:
            ask = again
        except CoreError as e:
            return no_wait(str(e))


AGREE_TEXT = agreement_text("cannot")      # ERROR AGREE's text: the client cannot answer the agreement question


def parse_services(lines):
    """The reply to SERVICES -> {"docs": the docs site's address, "terms": the terms page's address, "agree": the
    agreement question's token (13,terms), "list": [(key, port, name, description)]}. Each of the first three is
    "" when the core has not said it. The core lists the reserved keys DOCS, TERMS and AGREE with the port 0,
    and every other service in its own order."""
    out = {"docs": "", "terms": "", "agree": "", "list": []}
    for l in lines:
        f = split_line(l)
        if f[0] != "SERVICE" or len(f) < 4:
            continue
        if f[1] in ("DOCS", "TERMS", "AGREE"):
            out[f[1].lower()] = f[3]
        elif f[2].isdigit():
            out["list"].append((f[1], int(f[2]), f[3], f[4] if len(f) > 4 else ""))
    return out


def agreement_of(service_lines):
    """SERVICES' lines -> the agreement question (its AGREE line, such as 13,terms) as an Agreement, or None."""
    return from_token(parse_services(service_lines)["agree"])


def terms_of(service_lines):
    """SERVICES' lines -> the address of the site's terms and privacy page (its TERMS line), or ""."""
    return parse_services(service_lines)["terms"]


class Where:
    """Where else a player can sign up, sign in or play, in words, for an extension's messages: the web site and
    telnet, at the server's name and at the ports their extensions declared to the core (SERVICES), such as "on the
    web (http://games.example.org:6500/) or by telnet (games.example.org port 6502)". update() reads them on a
    connection the extension has open, at most once a minute. A way the core does not list is left out, and
    with neither the text is "on the web or by telnet"."""
    PLAIN = "on the web or by telnet"

    def __init__(self):
        self.text, self.new_text, self.at = self.PLAIN, self.PLAIN, 0.0

    @staticmethod
    def words(name, ports, new=False):
        """The text for the server's name and its ports {key: port}; new: with how to make an account on each."""
        web, tel = ports.get("HTTP"), ports.get("TELNET")
        ways = []
        if web:
            ways.append("on the web (http://%s%s/%s)" % (name, "" if web == 80 else ":%d" % web,
                                                         ", New account" if new else ""))
        if tel:
            ways.append("by telnet (%s port %d%s)" % (name, tel, ", log in as new" if new else ""))
        return " or ".join(ways) or Where.PLAIN

    async def update(self, core):
        if time.monotonic() - self.at < 60 and self.at:
            return
        self.at = time.monotonic()
        try:
            data, final = await core.req("SERVICES")
        except (OSError, asyncio.TimeoutError, CoreError):
            return
        if split_line(final)[0] != "OK":
            return
        ports = {}
        for key, port, _, _ in parse_services(data)["list"]:
            ports.setdefault(key, port)
        name = (split_line(core.greeting) + ["", ""])[1] or "localhost"
        self.text, self.new_text = self.words(name, ports), self.words(name, ports, True)


CHAT_WORDS = frozenset(("tell", "tellx", "say", "shout", "whisper", "kibitz", "message", "wall"))


def loggable(line, verb):
    """What of a line a signed-in player typed goes in the log: a command as
    typed, but only the verb of a chat command (tell, say, ...: what players
    say to each other is not logged), and nothing of a line that is not a
    command (it may be a password typed at the wrong moment). verb: the
    command the adapter took the line for, or None."""
    if not line.split():
        return "(empty line)"
    if verb is None:
        return "(not a command; not logged)"
    if verb in CHAT_WORDS:
        return "%s (text not logged)" % verb
    return repr(line[:80])


def no_wait(text):
    """'wait=60 Wrong code; ...' -> 'Wrong code; ...' (the wait is for programs)."""
    text = re.sub(r"^wait=\d+ ", "", text)
    return text[:1].upper() + text[1:]


def more_tables(final):
    """The n of the final line MORE n of LIST (the tables the list left out), or 0 for any other final line."""
    f = split_line(final)
    return int(f[1]) if f[0] == "MORE" and len(f) == 2 and f[1].isdigit() else 0


def group_games(games):
    """parse_games' list (one entry per game and ruleset) -> one entry per game, in the order first seen:
    the first ruleset's entry with "rulesets", every ruleset in GAMES' order (the first is the default)."""
    out = {}
    for g in games:
        if g["key"] in out:
            out[g["key"]]["rulesets"].append(g["rules"])
        else:
            out[g["key"]] = dict(g, rulesets=[g["rules"]])
    return list(out.values())


def describe_integrity_event(words):
    """INTEGRITY false why, the event of a table marked integrity=false (docs/protocol.md), as the list of words
    Event.words gives -> "Integrity: why." (None for other events)."""
    if len(words) == 3 and words[0] == "INTEGRITY" and words[1] == "false":
        return "Integrity: %s." % words[2].rstrip(".")
    return None


UNINVITE_TEXT = {"declined": "%s declined the invitation", "withdrawn": "%s's invitation was withdrawn",
                 "expired": "%s's invitation expired", "started": "%s's invitation ended because the game started",
                 "left": "%s's invitation ended because the player who sent it left"}


def describe_invite_event(words):
    """INVITE seat name and UNINVITE seat name why, as the list of words Event.words gives -> human text (None
    for other events). The last word of UNINVITE says why the invitation ended (declined, withdrawn, expired,
    started, left)."""
    if len(words) >= 3 and words[0] == "INVITE":
        return "%s is invited" % words[2]
    if len(words) >= 3 and words[0] == "UNINVITE":
        return UNINVITE_TEXT.get(words[3] if len(words) > 3 else "", "%s is no longer invited") % words[2]
    return None


def uninvite_of(words):
    """An UNINVITE event's words -> (name, why), why "" when none came; None for other events."""
    if len(words) >= 3 and words[0] == "UNINVITE":
        return words[2], words[3] if len(words) > 3 else ""
    return None


# ---- the events of a table and the board (EVENTS, MOVE; docs/protocol.md, Events) ---------------------------------

class LostLine(CoreError):
    """A reply to EVENTS or MOVE that has a break in its numbers, or a body with fewer lines than its event
    announced. A line was lost. BoardReader.read() asks again from the same n, so the caller sees this only when
    the reply broke again on every try."""

    def __init__(self, text="a line of the reply was lost"):
        super().__init__(text, "LOST")


class Event:
    """One event of a table, or a placeholder for events the reader does not get.

    seq: the event's number, or the first number of a placeholder. last: the last number of a placeholder (the
    same as seq for an event). kind: the first field of the event's text (JOIN, CHAT, BOARD, PUT ...), or "-"
    for a placeholder. fields: the fields after the kind, as strings. For a BOARD and a RULES they are none
    (the count of body lines is not kept) and for a TURN they are seat, name and time stamp.
    body: the body lines as lists of fields, or None when the event has no body (a BOARD that is only a marker
    is one of these).
    table: the table's id, as the EVENT line gave it (the lines of FEED come from many tables)."""
    __slots__ = ("seq", "last", "kind", "fields", "body", "table")

    def __init__(self, seq, kind, fields=(), body=None, last=None, table=""):
        self.seq, self.kind, self.fields, self.body, self.table = seq, kind, list(fields), body, table
        self.last = seq if last is None else last

    @property
    def words(self):
        """The kind and the fields in one list, the shape that a game's describe_event reads: ["PUT", "0", "d3"]."""
        return [self.kind] + self.fields

    @property
    def placeholder(self):
        return self.kind == "-"

    def __repr__(self):
        if self.placeholder:
            return "Event(%d..%d -)" % (self.seq, self.last)
        return "Event(%d %s%s)" % (self.seq, "\t".join(self.words), "" if self.body is None else " +%d" % len(self.body))


BODY_KINDS = ("BOARD", "RULES", "TURN")     # the event kinds whose last field counts the body lines that follow


def parse_events(lines):
    """The EVENT lines of a reply, with the body lines after them (the final line is not among them) -> [Event].
    A line that is not an EVENT line, a placeholder that is not a number or a range, and a body that is cut
    short raise LostLine. A body is as many lines as the event line names, taken as lists of fields."""
    out, i = [], 0
    while i < len(lines):
        f = split_line(lines[i])
        i += 1
        if f[0] != "EVENT" or len(f) < 4:
            raise LostLine("a reply to EVENTS holds a line that is not an event: %r" % lines[i - 1][:40])
        first, _, last = f[2].partition("..")
        if not first.isdigit() or (last and not last.isdigit()):
            raise LostLine("an event has no number: %r" % lines[i - 1][:40])
        seq = int(first)
        if f[3] == "-":
            out.append(Event(seq, "-", last=int(last or first), table=f[1]))
            continue
        kind, rest = f[3], f[4:]
        count = None
        if kind in BODY_KINDS and rest and rest[-1].isdigit():
            count, rest = int(rest[-1]), rest[:-1]
        if count is None and kind == "TURN":
            raise LostLine("a TURN event has no count of lines")
        body = None
        if count is not None:
            body = [split_line(l) for l in lines[i:i + count]]
            if len(body) < count:
                raise LostLine("an event has fewer body lines than it announced")
            i += count
        out.append(Event(seq, kind, rest, body, table=f[1]))
    return out


def events_final(final):
    """The final line of a reply to EVENTS, or to MOVE, UNDO, END and RESIGN with a read word -> (the word
    "more" or "done" when there is one else "", the number to ask from next, or None when the line has none).
    An ERROR or any line that is not OK is a CoreError."""
    f = split_line(final)
    if f[0] != "OK":
        raise core_error(final)
    rest = f[1:]
    seq = int(rest.pop()) if rest and rest[-1].isdigit() else None
    return (rest[0] if rest else ""), seq


def check_covers(events, n, seq):
    """The events cover the numbers n + 1 to seq once each, in order (a reply to EVENTS and to a move with a
    read word). A break raises LostLine."""
    at = n + 1
    for e in events:
        if e.seq != at or e.last < e.seq:
            raise LostLine("the numbers of the reply break at %d" % at)
        at = e.last + 1
    if at != seq + 1:
        raise LostLine("the reply ends at %d and not at %d" % (at - 1, seq))


class BoardReader:
    """Reads one table for one player over one connection, and keeps what the player has read: its own
    number n, the table's static data (the body of the RULES event) and the newest board (the body of the
    newest BOARD event). The server keeps no place for a connection. A reader asks from its own n and so
    gets the same events again when a reply was lost.

        r = BoardReader(tid)                         # n = 0, every kind, the flag M
        events = await r.read(core.req)              # the events after n; the newest BOARD fills r.board
        events = await r.read(core.req, wait=20)     # the same, held until an event comes or 20 seconds pass
        word, events = await r.move(core.req, "d3")  # MOVE with a read word; word is "", "more" or "done"
        r.lines                                      # RULES and BOARD lines, as the games' parse_view reads them

    req is a coroutine function req(*fields) -> (data lines, final line), such as CoreClient.req. The reader sends
    TAB separated fields, so a table id and a move are passed as they are. read() and move() return the Events
    of the reply, in order, placeholders included (an Event with kind "-"), and update n, rules and board
    only when the reply is whole.

    kinds: the event kinds to ask for ("*" for all, "-" for none), a string as the core takes it
    ("BOARD,CHAT"). flags: the letters of the core's flags (M, C, O and L), such as "MC". Both can be given to
    one call and are kept as the reader's own for the next. A board read with other flags has to be read
    again, so call reload() when the flags change. board_flags is what the newest board was read with."""
    TRIES = 3       # a reply with a lost line is asked for again this many times in all

    def __init__(self, tid, n=0, kinds="*", flags="M"):
        self.tid, self.n, self.kinds, self.flags = str(tid), n, kinds, flags
        self.rules = None           # the lines of the RULES event, each a list of fields (None until read)
        self.board = None           # the lines of the newest BOARD read (None: no board yet, the game has not begun)
        self.rules_seq = self.board_seq = 0
        self.board_flags = ""

    @property
    def lines(self):
        """The lines a game's parse_view reads: the static data, then the board, each a list of fields. They
        are the static data of the table followed by its newest board."""
        return list(self.rules or []) + list(self.board or [])

    @property
    def started(self):
        return self.board is not None

    def reset(self):
        """Forget everything read: the next read starts from event 0."""
        self.n, self.rules, self.board, self.rules_seq, self.board_seq, self.board_flags = 0, None, None, 0, 0, ""

    def take(self, events, seq, flags=None):
        """Take in the events of a whole reply and the number to ask from next. The newest BOARD with a body
        becomes the board, and a RULES with a body the static data."""
        for e in events:
            if e.body is None:
                continue
            if e.kind == "BOARD":
                self.board, self.board_seq = e.body, e.seq
                self.board_flags = self.flags if flags is None else flags
            elif e.kind == "RULES":
                self.rules, self.rules_seq = e.body, e.seq
        self.n = seq

    def _ask(self, kinds, flags):
        if kinds is not None:
            self.kinds = kinds
        if flags is not None:
            self.flags = flags
        return self.kinds, self.flags

    async def read(self, req, wait=0, kinds=None, flags=None):
        """EVENTS from the reader's n -> [Event]. wait: seconds (1 to 30) to hold the request until an event
        comes. A reply with a lost line is asked for again from the same n. An ERROR RANGE (the table has fewer
        events than the reader thought) starts the reader over from event 0, once. Other errors are a
        CoreError, with the core's code."""
        kinds, flags = self._ask(kinds, flags)
        last = None
        for _ in range(self.TRIES):
            fields = ["EVENTS", self.tid, self.n, "kinds=" + kinds]
            if flags:
                fields.append("flags=" + flags)
            if wait:
                fields.append("wait=%d" % wait)
            data, final = await req(*check_line(fields))
            try:
                _, seq = events_final(final)
            except CoreError as e:
                if e.code == "RANGE" and self.n:
                    self.reset()
                    continue
                raise
            try:
                if seq is None:
                    raise LostLine("the reply has no number to ask from next")
                got = parse_events(data)
                check_covers(got, self.n, seq)
            except LostLine as e:
                last = e
                continue
            self.take(got, seq, flags)
            return got
        raise last or LostLine()

    async def reload(self, req, kinds="RULES,BOARD", flags=None):
        """Read the table again from event 0, for a board read with other flags. The kinds are what that read
        asks for, and the reader's own kinds stay as they were. -> the Events of the read."""
        keep = self.kinds
        self.reset()
        try:
            return await self.read(req, kinds=kinds, flags=flags)
        finally:
            self.kinds = keep

    async def move(self, req, *tokens, verb="MOVE", kinds=None, flags=None):
        """MOVE table @n/kinds/flags token ... (verb "UNDO", "END" or "RESIGN" for the others, which take no
        tokens) -> (word, [Event]). word is what the core said after OK: "" for a move that is a whole turn,
        "more" when the turn goes on, "done" when it is complete and END is next. A refusal is a CoreError, with
        its code (ILLEGAL and the others), and the reader has not moved. A reply that lost a line is a LostLine,
        and the move is not sent again: call read() to see what happened."""
        kinds, flags = self._ask(kinds, flags)
        fields = [verb, self.tid, "@%d/%s/%s" % (self.n, kinds, flags)] + [str(t) for t in tokens]
        data, final = await req(*check_line(fields))
        word, seq = events_final(final)
        if seq is None:
            raise LostLine("the reply has no number to ask from next")
        got = parse_events(data)
        check_covers(got, self.n, seq)
        self.take(got, seq, flags)
        return word, got

    @classmethod
    async def snapshot(cls, req, tid, flags="M"):
        """A reader that has just read the table's static data and its newest board, in one request
        (EVENTS table 0 kinds=RULES,BOARD): for a screen that needs the board once and keeps no place."""
        r = cls(tid, kinds="RULES,BOARD", flags=flags)
        await r.read(req)
        return r


def turns_of(events):
    """The TURN events among events (Event objects) -> [{"table", "seq", "at" (the time as sent,
    2026-11-23T14:05:09Z), "seat", "name", "move", "prog", "mach"}], in the order given. A body line of a word
    this code does not know is skipped."""
    out = []
    for e in events:
        if e.kind != "TURN" or len(e.fields) < 3 or not e.fields[0].isdigit():
            continue
        turn = {"table": e.table, "seq": e.seq, "at": e.fields[2], "seat": int(e.fields[0]), "name": e.fields[1],
                "move": "", "prog": "", "mach": ""}
        for f in e.body or ():
            if len(f) >= 2 and f[0] in ("MOVE", "PROG", "MACH"):
                turn[f[0].lower()] = f[1].strip()
        out.append(turn)
    return out


def parse_turns(lines):
    """The reply to FEED, or to EVENTS with kinds=TURN (the lines before its final line) -> turns_of's list, in
    the core's order. Placeholders are not turns."""
    return turns_of(parse_events(lines))


# ---- the program and the machine in words (TRX, CLIENT; docs/protocol.md, Clients and machines) ------------

# Programs whose names read with "the" before them ("with the Outland Gateway"), and machine names that
# are systems rather than machines, which take no article ("on macOS", but "on a Macintosh").
THE_PROGRAMS = ("Outland Gateway", "ParlorNet bot")
SYSTEMS = ("macos", "mac os", "windows", "linux", "android", "chromeos", "ios", "ipados", "unix", "sunos", "os/2",
           "beos", "freebsd", "openbsd", "netbsd")


def with_program(prog):
    """'with the Outland Gateway', 'with Netscape Navigator 3.0'; "" for no program."""
    if not prog:
        return ""
    return "with %s%s" % ("the " if prog.startswith(THE_PROGRAMS) else "", prog)


def on_machine(mach):
    """'on a Macintosh', 'on an Apple IIe (enhanced)', 'on macOS'; "" for no machine."""
    if not mach:
        return ""
    if mach.lower().startswith(SYSTEMS):
        return "on " + mach
    return "on %s %s" % ("an" if mach[:1].lower() in "aeiou" else "a", mach)


def turn_sentence(turn, game_name=""):
    """A turn from parse_turns as a sentence, without markup: 'eric played FRAULEIN for 65 in Grid Words with
    BobGrid 2.3 on a Sun SPARCstation.' A turn the game says nothing about is 'played a turn'. Without a game
    name the sentence has no 'in Grid Words', since the turn records do not name the game."""
    words = [turn["name"], turn["move"] or "played a turn", "in" if game_name else "", game_name,
             with_program(turn["prog"]), on_machine(turn["mach"])]
    return " ".join(w for w in words if w) + "."


MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


def turn_time(at):
    """A turn's time as a TURN event sends it (2026-11-23T14:05:09Z) -> 'Nov 23, 14:05 UTC'; as it came if it is not
    in that form."""
    m = re.match(r"^(\d{4})-(\d\d)-(\d\d)T(\d\d):(\d\d)", at or "")
    if not m or not 1 <= int(m.group(2)) <= 12:
        return at or ""
    return "%s %d, %s:%s UTC" % (MONTHS[int(m.group(2)) - 1], int(m.group(3)), m.group(4), m.group(5))


# ---- what each player plays with (CLIENT; docs/protocol.md, Clients and machines) -----------------------

def fit(text, width):
    """text cut at a word to at most width characters (cut inside a word only when one word is too long)."""
    if len(text) <= width:
        return text
    cut = text[:width + 1].rsplit(" ", 1)[0] if " " in text[:width + 1] else text[:width]
    return cut[:width].rstrip()


CUT_ENDS = ("with", "the", "on", "a", "an", "+", "-", "and", "&", "/")


def client_sentence(name, say, verb="sat down", width=0):
    """A join told with the program: 'ann sat down with GameMaster 1.0.0 on a Macintosh Plus.'; without one
    (say ""), 'ann sat down.' With width, the words of say are cut so the sentence fits."""
    head = "%s %s" % (name, verb)
    if not say:
        return head + "."
    if width and len(head) + len(say) + 2 > width:
        words = fit(say, width - len(head) - 2).split()
        while words and words[-1].lower() in CUT_ENDS:     # no "with GameMaster 1.0.0 +." or "... on a."
            words.pop()
        if len(words) < 2:              # not even "with X": leave it out
            return head + "."
        say = " ".join(words)
    return "%s %s." % (head, say)


def client_change_sentence(name, say, width=0):
    """A seat's program changed mid-game: 'ann now plays with RSCARDS 5.02 on an IBM PC.'"""
    return client_sentence(name, say, "now plays", width)


# The view parsers and event texts of each game live with the rest of its frontend code in adapters/games/
# (docs/games-howto.md). These names stay for the server extensions that speak one game's protocol (IOS,
# FIBS, Outland); they import the game's module only when first called.

def parse_reversi_view(lines):
    """The lines of a reversi/1 table (BoardReader.lines) -> dict (adapters/games/reversi.py)."""
    from .games.reversi import parse_view
    return parse_view(lines)


def parse_backgammon_view(lines):
    """The lines of a backgammon/1 table (BoardReader.lines) -> dict (adapters/games/backgammon.py)."""
    from .games.backgammon import parse_view
    return parse_view(lines)


def describe_bg_event(words, names):
    """A backgammon event's words (Event.words) -> human text, None if not a backgammon event
    (adapters/games/backgammon.py)."""
    from .games.backgammon import describe_event
    return describe_event(words, names)


# ---- free text: every channel asks the core's one check (docs/chat-commands.md, Chat modes) -------------------

def chat_reason(final):
    """The reply to a refused chat request (ERROR CODE text) as a sentence for the player: "Chat here uses set
    phrases. Type /phrases to see them."."""
    text = err_text(final).strip()
    return text[:1].upper() + text[1:] + ("" if text.endswith((".", "!", "?")) else ".")


def chat_field(text, most=70):
    """What a person typed, or an old program sent, as the one text field of a chat request: each TAB made four
    spaces, any other control character dropped, the ends trimmed, at most most characters (the core cuts a line
    to its own length)."""
    return "".join(c for c in text_in(text) if c >= " " and c != "\x7f").strip()[:most]


async def check_say(req, text):
    """May the player say text in a channel this extension carries itself (a lobby chat, a private tell)? Asks
    the core (CHAT -), which applies chat.mode and muting as it does to a table's chat. req(*fields) is the
    extension's request to the core on the player's connection -> (data, final). Returns (the text to show, ""),
    which is the phrase when the player typed its number, or ("", why not, as a sentence)."""
    text = chat_field(text)
    if not text:
        return "", "There is nothing to say."
    _, final = await req("CHAT", "-", text)
    f = split_line(final)
    if f[0] == "OK":
        return (f[1] if len(f) > 1 else ""), ""
    return "", chat_reason(final)


async def say_at_table(req, tid, text):
    """A line said at a table with CHAT, after the same check: -> (the text said, ""), or ("", why not). The
    text is what the table gets, so an echo shows the phrase when the player typed a number."""
    shown, why = await check_say(req, text)
    if why:
        return "", why
    _, final = await req("CHAT", tid, shown)
    return (shown, "") if split_line(final)[0] == "OK" else ("", chat_reason(final))
