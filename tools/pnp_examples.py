#!/usr/bin/env python3
"""The sample sessions of docs/pnp.md, recorded from a real server.

    python3 tools/pnp_examples.py            write every sample block into docs/pnp.md
    python3 tools/pnp_examples.py NAME ...   only those blocks
    python3 tools/pnp_examples.py --list     the scenario names

Each sample block in docs/pnp.md is a fenced block whose first line is ```pnp NAME. For each NAME
this file has a scenario: how to start the server (a fresh parlord with a fixed random seed, an
in-memory database and the options below) and a script that plays the session. The script talks to
the server over the native protocol, and every line sent and received is written into the block:

    A> PARLORNET/1                                    connection A's opening, the first thing it sends
    A< PARLORNET/1^Iparlornet^IAUTH=none^ISIGNUP=none   a line from the server to connection A
    A> SIGNIN^Iann                                    a line from connection A to the server
    # text                                            a note, not part of the session

The fields of a line are separated by a TAB on the wire. The docs site is ASCII only, so a block writes each
TAB as the two characters ^I. This script writes ^I for every TAB it sends or receives, and the replay in
tests/test_pnp_doc.py reads ^I back as a TAB. A line holds at most 127 characters, each ^I counting as one.

Values that differ from run to run are written as placeholders, and a placeholder stands for one word of a
field: <secs> (seconds left on a turn clock), <sid> (a session id), <key> (a sign-in key), <mailed> (the
temporary password in the latest mail), <n> (a wait in seconds), <when> (the time of a turn), <date> (a
day) and <port> (a port number). tests/test_pnp_doc.py replays every block against a fresh server started
the same way and fails if a server line differs from the block.

The server process seeds Python's random generator before it starts and draws the tables' seeds from
it (serve_seeded below), so the seeds, and with them the dice, tiles and random fleets, are the same
on every run.
"""
import asyncio
import os
import re
import socket
import subprocess
import sys
import tempfile
import threading
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DOC = os.path.join(ROOT, "docs", "pnp.md")
TAB = "\t"
NOTATION = "^I"      # how a block writes a TAB
TERMINATORS = ("OK", "ERROR", "ASK", "MORE")     # the first field of the line that ends a reply, or a part of it
MAXLINE = 127
OPENING = "PARLORNET/1"         # what a public-port connection sends first
PLACEHOLDER_RE = re.compile(r"<([a-z][a-z0-9]*)>")


def written(line):
    """A line as a block shows it: each TAB as ^I."""
    return line.replace(TAB, NOTATION)


def unwritten(text):
    """A line of a block as it goes on the wire: each ^I a TAB."""
    return text.replace(NOTATION, TAB)


def line_length(text):
    """The length of a line of a block as the protocol counts it: each ^I is one character."""
    return len(unwritten(text))
FENCE_RE = re.compile(r"^```pnp ([a-z0-9-]+)\s*$")


# ---- the server ---------------------------------------------------------------------------------

def serve_seeded(seed, argv):
    """Run parlord in this process with its table seeds drawn from Python's random generator, seeded. A
    real server draws them from the system's secure generator (parlord.core.table_seed)."""
    import random
    import runpy
    random.seed(seed)
    sys.path.insert(0, ROOT)
    from parlord import core
    core.table_seed = lambda: random.getrandbits(32)
    sys.argv = ["parlord"] + argv
    runpy.run_module("parlord", run_name="__main__", alter_sys=True)


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


class Server:
    """A local parlord for one scenario: an in-memory database, the scenario's options and seed.
    Its output is collected, and with the test mail transport the mails it would send are kept in a file
of its own (mails.jsonl), from which the scripts take the temporary passwords; nothing prints them."""

    def __init__(self, scn):
        self.scn = scn
        self.dir = tempfile.TemporaryDirectory(prefix="pnp")
        self.port = free_port()
        args = ["--port", str(self.port), "--frontend-port", "0", "--rate", "1000", "--burst", "1000"]
        args += scn.get("args", [])
        if scn.get("motd"):
            path = os.path.join(self.dir.name, "motd.txt")
            with open(path, "w") as f:
                f.write(scn["motd"])
            args += ["--motd", path]
        if scn.get("mail"):
            path = os.path.join(self.dir.name, "settings.conf")
            self.mail_file = os.path.join(self.dir.name, "mails.jsonl")
            with open(path, "w") as f:                  # keep each mail in a file instead of sending it
                f.write("email.transport=test\nemail.test_file=%s\n" % self.mail_file)
            args += ["--settings-file", path]
        self.keys = None
        if scn.get("ext"):
            sys.path.insert(0, ROOT)
            from parlord import frontends
            self.keys = os.path.join(self.dir.name, "keys")
            os.mkdir(self.keys)
            frontends.write_key(self.keys, "example", "frontend")
            self.ext_port = free_port()
            args = [a for a in args if a not in ("--frontend-port", "0")]
            args += ["--frontend-port", str(self.ext_port), "--keys", self.keys]
        env = dict(os.environ, PYTHONHASHSEED="0")
        env.pop("GRIDWORDS_WORDS", None)             # the word list the server ships
        self.proc = subprocess.Popen(
            [sys.executable, "-c", "import sys; sys.path.insert(0, %r); import pnp_examples; "
             "pnp_examples.serve_seeded(%d, sys.argv[1:])" % (os.path.join(ROOT, "tools"), scn.get("seed", 1))]
            + args, cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=env)
        self.banner = self.proc.stdout.readline().decode()
        if not self.banner.startswith("parlord:"):
            self.stop()
            raise RuntimeError("parlord did not start: %r" % self.banner)
        self.out, self.lock = [], threading.Lock()
        self.reader = threading.Thread(target=self._read, daemon=True)
        self.reader.start()

    def _read(self):
        for raw in self.proc.stdout:
            with self.lock:
                self.out.append(raw.decode("utf-8", "replace").rstrip("\n"))

    def mails(self):
        """The mails sent so far (dicts: to, subject, body), oldest first."""
        import json
        try:
            with open(self.mail_file, encoding="utf-8") as f:
                return [json.loads(l) for l in f if l.strip()]
        except (OSError, AttributeError):
            return []

    def stop(self):
        self.proc.kill()
        self.proc.wait()
        self.proc.stdout.close()
        self.dir.cleanup()


class Mailed:
    """<mailed>: the temporary password in the latest mail (a sign-up's, or a forgotten password's)."""

    def __init__(self, srv):
        self.srv = srv

    async def value(self):
        for _ in range(100):
            mails = self.srv.mails()
            if mails:
                break
            await asyncio.sleep(0.05)
        else:
            raise RuntimeError("no mail with a password")
        m = re.search(r"Password:\s+(\S+)", mails[-1]["body"] or "")
        if m:
            return m.group(1)
        raise RuntimeError("the latest mail has no password")


class Conn:
    """One connection: the public port, or the extension channel (TLS 1.3 with a pre-shared key)."""

    def __init__(self, r, w):
        self.r, self.w = r, w

    @classmethod
    async def open(cls, srv, ext=False):
        if ext:
            from parlord.frontends import client_context, read_key
            ident, _, key = read_key(os.path.join(srv.keys, "example.key"))
            r, w = await asyncio.open_connection("127.0.0.1", srv.ext_port, ssl=client_context(ident, key),
                                                 server_hostname="parlord")
        else:
            r, w = await asyncio.open_connection("127.0.0.1", srv.port)
        return cls(r, w)

    async def opening(self):
        """The public port's start: the client's opening, PARLORNET/1 and its line ending (CR LF here)."""
        self.w.write(OPENING.encode("ascii") + b"\r\n")
        await self.w.drain()

    async def line(self):
        raw = await asyncio.wait_for(self.r.readline(), 10)
        if not raw:
            raise ConnectionError("the server closed the connection")
        return raw.decode("ascii", "replace").rstrip("\r\n")

    async def send(self, *fields):
        self.w.write((TAB.join(fields) + "\r\n").encode("ascii"))
        await self.w.drain()

    async def reply(self):
        """The lines of one reply, up to and including its final line (the first field is OK, ERROR, ASK or MORE)."""
        out = []
        while True:
            l = await self.line()
            out.append(l)
            if l.split(TAB, 1)[0] in TERMINATORS:
                return out

    async def req(self, *fields):
        await self.send(*fields)
        return await self.reply()

    def close(self):
        self.w.close()


# ---- recording a scenario -------------------------------------------------------------------------

CLK_RE = re.compile(r"^CLK\t(\d+)\t\d+\t(\d+)$")


def read_word(n, kinds=None, flags=""):
    """The read word of MOVE, UNDO, END and RESIGN: @n, @n/kinds or @n/kinds/flags."""
    if kinds is None and not flags:
        return "@%d" % n
    return "@%d/%s" % (n, kinds or "*") + ("/" + flags if flags else "")


class Recorder:
    """Plays a script against a server and keeps the transcript. say() sends one request on a connection
    (opening it first: its greeting is the first line) and returns the reply. The recorder also keeps, for
    each connection and table, the number n of the last event that connection has read, as a client does:
    read() and act() send it and take the next one from the OK line."""

    def __init__(self, srv, scn):
        self.srv, self.scn = srv, scn
        self.conns, self.lines, self.vars, self.n = {}, [], {}, {}
        self.codes = Mailed(srv)

    def note(self, text):
        self.lines.append("# " + text)

    def masked(self, line, masks):
        m = CLK_RE.match(line)
        if m:
            line = TAB.join(("CLK", m.group(1), "<secs>", m.group(2)))
        for name, value in self.vars.items():
            if value and value in line:
                line = re.sub(r"(?<![A-Za-z0-9_-])%s(?![A-Za-z0-9_-])" % re.escape(value), "<%s>" % name, line)
        for pat, rep in masks:
            line = re.sub(pat, rep, line)
        return written(line)

    async def conn(self, c):
        """Open connection c: on the public port the client's opening (CR LF here) comes first and the
        greeting answers it; the extension channel greets at once."""
        if c not in self.conns:
            ext = c in self.scn.get("ext", ())
            self.conns[c] = await Conn.open(self.srv, ext=ext)
            if not ext:
                await self.conns[c].opening()
                self.lines.append("%s> %s" % (c, OPENING))
            self.lines.append("%s< %s" % (c, self.masked(await self.conns[c].line(), ())))
        return self.conns[c]

    async def send(self, c, *fields, note=None):
        """Send one request without waiting for its reply (collect() reads it). A field may be a placeholder
        such as <key>."""
        conn = await self.conn(c)
        if note:
            self.note(note)
        real = []
        for f in fields:
            for name in PLACEHOLDER_RE.findall(f):
                value = await self.codes.value() if name == "mailed" else self.vars[name]
                if name == "mailed":
                    self.vars["mailed"] = value
                f = f.replace("<%s>" % name, value, 1)
            real.append(f)
        self.lines.append("%s> %s" % (c, NOTATION.join(fields)))
        await conn.send(*real)

    async def collect(self, c, masks=(), bind=None):
        """The reply to the oldest request sent on connection c and not answered yet. bind: a placeholder name
        for the last field of the final reply line (a session id or a key)."""
        reply = await self.conns[c].reply()
        if bind:
            self.vars[bind] = reply[-1].split(TAB)[-1]
        self.lines += ["%s< %s" % (c, self.masked(l, masks)) for l in reply]
        return reply

    async def say(self, c, *fields, note=None, masks=(), bind=None):
        """One request and its reply, the fields as given."""
        await self.send(c, *fields, note=note)
        return await self.collect(c, masks, bind)

    def keep(self, c, table, reply):
        """The next n of a connection at a table, from the OK line of a reply that carried events."""
        final = reply[-1].split(TAB)
        if final[0] == "OK" and len(final) > 1 and final[-1].isdigit():
            self.n[(c, str(table))] = int(final[-1])

    async def read(self, c, table, kinds=None, flags=None, wait=None, **kw):
        """EVENTS table n [kinds=] [flags=] [wait=], with the n this connection holds (0 at first)."""
        fields = ["EVENTS", str(table), str(self.n.get((c, str(table)), 0))]
        for name, value in (("kinds", kinds), ("flags", flags), ("wait", wait)):
            if value is not None:
                fields.append("%s=%s" % (name, value))
        reply = await self.say(c, *fields, **kw)
        self.keep(c, table, reply)
        return reply

    async def act(self, c, verb, table, *tokens, kinds=None, flags="", read=True, **kw):
        """MOVE, UNDO, END or RESIGN with a read word: the reply carries the events after n. read=False sends
        the request without one, and its reply is the plain OK."""
        fields = [verb, str(table)]
        if read:
            fields.append(read_word(self.n.get((c, str(table)), 0), kinds, flags))
        reply = await self.say(c, *fields, *tokens, **kw)
        if read:
            self.keep(c, table, reply)
        return reply

    async def spy(self, name):
        """An unrecorded connection signed in as name (sign-in none), to look at a table while planning a
        move. It changes nothing a recorded connection sees."""
        conn = await Conn.open(self.srv)
        await conn.opening()
        await conn.line()
        await conn.req("SIGNIN", name)
        return conn


async def record(name):
    scn = SCENARIOS[name]
    srv = Server(scn)
    rec = Recorder(srv, scn)
    try:
        await scn["script"](rec)
    except Exception:
        print("\n".join(rec.lines), file=sys.stderr)        # how far the script got
        raise
    finally:
        for c in rec.conns.values():
            c.close()
        srv.stop()
    return rec.lines


# ---- replaying a block (tests/test_pnp_doc.py) ------------------------------------------------------

def pattern(expected):
    """A line of a block -> a regex for the line on the wire: each placeholder matches one word."""
    parts = PLACEHOLDER_RE.split(unwritten(expected))
    out = ""
    for i, p in enumerate(parts):
        out += "(?P<%s_%d>[^\\t ]+)" % (p, i) if i % 2 else re.escape(p)
    return re.compile(out + r"\Z")


async def replay(name, lines):
    """Replay a block's client lines against a fresh server; returns a list of differences (empty if
    every server line matches). A server line is read when the block reaches it: the replies of every
    request the connection sent and has not seen answered, as one run."""
    scn = SCENARIOS[name]
    srv = Server(scn)
    conns, vars_, codes, pending = {}, {}, Mailed(srv), {}
    problems = []

    def check(c, expected, got):
        for exp, real in zip(expected, got):
            m = pattern(exp).match(real)
            if not m:
                problems.append("%s: %s< expected %r, got %r" % (name, c, exp, written(real)))
                continue
            for key, value in m.groupdict().items():
                vars_[key.rsplit("_", 1)[0]] = value
        if len(expected) != len(got):
            problems.append("%s: %s expected %d lines, got %d: %r" % (name, c, len(expected), len(got),
                                                                     [written(g) for g in got]))
    body = [l for l in lines if l.strip() and not l.startswith("#")]
    ext = scn.get("ext", ())
    try:
        i = 0
        while i < len(body) and not problems:
            c, d, text = body[i][0], body[i][1], body[i][3:]
            if d == ">" and c not in conns and c not in ext:
                if text != OPENING:
                    problems.append("%s: connection %s must start with %s" % (name, c, OPENING))
                    break
                conns[c] = await Conn.open(srv)
                await conns[c].opening()
                pending[c] = ["line"]       # the greeting answers the opening
                i += 1
                continue
            if d == ">":
                real = []
                for f in text.split(NOTATION):
                    for ph in PLACEHOLDER_RE.findall(f):
                        value = await codes.value() if ph == "mailed" else vars_.get(ph)
                        if value is None:
                            problems.append("%s: no value for <%s>" % (name, ph))
                            break
                        f = f.replace("<%s>" % ph, value, 1)
                    real.append(f)
                if problems:
                    break
                if c not in conns:
                    problems.append("%s: connection %s sends before its greeting" % (name, c))
                    break
                await conns[c].send(*real)
                pending[c].append("reply")
                i += 1
                continue
            if c not in conns:      # a connection that speaks first: the extension channel's greeting
                conns[c] = await Conn.open(srv, ext=c in ext)
                pending[c] = ["line"]
            j = i
            while j < len(body) and body[j].startswith(c + "<"):
                j += 1
            expected = [l[3:] for l in body[i:j]]
            got = []
            for kind in pending[c]:
                got += [await conns[c].line()] if kind == "line" else await conns[c].reply()
            pending[c] = []
            check(c, expected, got)
            i = j
    finally:
        for conn in conns.values():
            conn.close()
        srv.stop()
    return problems


def blocks(text):
    """{name: [lines]} of every ```pnp block in a document."""
    out, cur, name = {}, None, None
    for line in text.split("\n"):
        if cur is None:
            m = FENCE_RE.match(line)
            if m:
                name, cur = m.group(1), []
        elif line.startswith("```"):
            out[name] = cur
            cur = None
        else:
            cur.append(line)
    return out


def write_blocks(text, recorded):
    """The document with the named blocks' contents replaced."""
    out, skip = [], False
    for line in text.split("\n"):
        if skip:
            if line.startswith("```"):
                out.append(line)
                skip = False
            continue
        out.append(line)
        m = FENCE_RE.match(line)
        if m and m.group(1) in recorded:
            out += recorded[m.group(1)]
            skip = True
    return "\n".join(out)


# ---- the scenarios ----------------------------------------------------------------------------------

SCENARIOS = {}


def scenario(name, **kw):
    def deco(fn):
        SCENARIOS[name] = dict(kw, script=fn)
        return fn
    return deco


NONE = ["--auth", "none"]
PASSWORD = "swordfish 1997"         # made up for the examples
NEW_PASSWORD = "two swordfish 1998"
LOCK_MASK = [(r"wait=\d+ (.*) in \d+ seconds\.", r"wait=<n> \1 in <n> seconds.")]


def game_plugin(game):
    """A game plugin's module (plugins/<game>/plugin.py), loaded under its own name."""
    import importlib.util
    name = "pnp_plugin_" + game
    if name not in sys.modules:
        spec = importlib.util.spec_from_file_location(name, os.path.join(ROOT, "plugins", game, "plugin.py"))
        sys.modules[name] = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(sys.modules[name])
    return sys.modules[name]


async def board(spy, tid):
    """The newest BOARD's body lines (each a list of fields) with the legal moves, as a spy connection sees it."""
    out = await spy.req("EVENTS", str(tid), "0", "kinds=BOARD", "flags=M")
    return [l.split(TAB) for l in out[:-1] if not l.startswith("EVENT" + TAB)]


async def moves(spy, tid):
    """The legal moves (the fields after M of each M line) a spy connection sees."""
    return [l[1:] for l in await board(spy, tid) if l[0] == "M"]


async def two_players(r, game, opts=(), a="ann", b="bob", note=None):
    """Sign up a and b, make a table, sit both down: the game starts."""
    await r.say("A", "REGISTER", a)
    await r.say("B", "REGISTER", b)
    await r.say("A", "NEW", game, *opts, note=note)
    await r.say("A", "JOIN", "1")
    await r.say("B", "JOIN", "1", note="The second player sits down: the game starts.")


@scenario("greeting", args=NONE, motd="Welcome to this parlor.\nFinished tables are kept for a day.")
async def _greeting(r):
    await r.conn("A")
    await r.say("A", "GET", "motd", note="Allowed before signing in: GET, GAMES and a few more.")
    await r.say("A", "GAMES")
    await r.say("A", "LIST", note="Anything else needs a sign-in first.")
    await r.say("A", "SIGNIN", "ann", note="Sign-in none: the name alone. A name with no account is refused.")
    await r.say("A", "REGISTER", "ann", note="Sign-up none: a free name is made and signed in.")
    await r.say("A", "SIGNIN", "ann")
    await r.say("A", "LIST")


@scenario("signup-password", args=["--auth", "password"])
async def _signup_password(r):
    await r.say("A", "REGISTER", "bo", note="A free name under sign-up password: choose a password.")
    await r.say("A", "ANSWER", "password", "short", note="Too short: the question comes again, with the reason.")
    await r.say("A", "ANSWER", "password", PASSWORD)
    await r.say("A", "ANSWER", "confirm", "swordfish 1996", note="The two do not match: start the choice again.")
    await r.say("A", "ANSWER", "password", PASSWORD)
    await r.say("A", "ANSWER", "confirm", PASSWORD)
    await r.say("A", "PASSWORD", note="Change the password: the current one, a new one, the new one again.")
    await r.say("A", "ANSWER", "current", PASSWORD)
    await r.say("A", "ANSWER", "password", NEW_PASSWORD)
    await r.say("A", "ANSWER", "confirm", NEW_PASSWORD)
    await r.say("B", "SIGNIN", "bo", note="Signing in on another connection.")
    await r.say("B", "ANSWER", "password", NEW_PASSWORD)
    await r.say("C", "SIGNIN", "bo", note="Wrong passwords: two are only refused, the third locks the name for a minute.")
    await r.say("C", "ANSWER", "password", PASSWORD)
    await r.say("C", "SIGNIN", "bo")
    await r.say("C", "ANSWER", "password", PASSWORD)
    await r.say("C", "SIGNIN", "bo")
    await r.say("C", "ANSWER", "password", PASSWORD)
    await r.say("C", "SIGNIN", "bo", note="While it is locked (no address on file), nothing is checked.", masks=LOCK_MASK)
    await r.say("A", "SIGNOUT", note="Sign out; the connection can sign in again.")
    await r.say("D", "REGISTER", "cy", "caps=ti", note="A client that cannot hide what is typed says so with caps=.")


@scenario("signin-signup", args=["--auth", "password"])
async def _signin_signup(r):
    await r.say("A", "SIGNIN", "bo", note="Sign in only: a name with no account is refused; nothing is made.")
    await r.say("A", "REGISTER", "bo", note="Sign up only: the sign-up method's steps for a new name.")
    await r.say("A", "ANSWER", "password", PASSWORD)
    await r.say("A", "ANSWER", "confirm", PASSWORD)
    await r.say("B", "REGISTER", "bo", note="A taken name is refused; REGISTER never signs in.")
    await r.say("B", "SIGNIN", "bo", note="Signing in.")
    await r.say("B", "ANSWER", "password", PASSWORD)
    await r.say("C", "REGISTER", "guest", note="Words some frontends take at their login prompt are reserved.")


@scenario("signin-one-request", args=["--auth", "password"])
async def _signin_one_request(r):
    await r.say("A", "REGISTER", "bo", note="bo makes an account.")
    await r.say("A", "ANSWER", "password", PASSWORD)
    await r.say("A", "ANSWER", "confirm", PASSWORD)
    await r.say("A", "KEY", "NEW", "Apple IIe", bind="key", note="A key for the program to keep in place of the "
                "password.")
    await r.say("B", "SIGNIN", "bo", "key=<key>", note="A saved key signs in with one request: nothing is asked.")
    await r.say("C", "SIGNIN", "bo", "password=" + PASSWORD, note="So does the password, for a program that took it "
                "at its own login screen.")
    await r.say("D", "SIGNIN", "bo", "key=nosuchkey", "password=" + PASSWORD,
                note="With both, the password is tried when the key is refused.")
    await r.say("E", "SIGNIN", "bo", "password=" + NEW_PASSWORD, note="A wrong password is refused as at the "
                "question. The sign-in is over, and it starts again with a new SIGNIN.")
    await r.say("E", "SIGNIN", "bo")
    await r.say("E", "ANSWER", "password", PASSWORD)
    await r.say("F", "SIGNIN", "bo", "key=nosuchkey", note="A key the server does not take is refused. Nothing "
                "is asked, and the refusal counts as a wrong answer.")
    await r.say("G", "SIGNIN", "bo", "colour=red", note="An option the request does not know is refused. The "
                "refusal never repeats a value.")


@scenario("signup-email-password", args=["--auth", "password", "--signup", "email"], mail=True)
async def _signup_email_password(r):
    await r.say("A", "REGISTER", "una", note="A free name under sign-up email: give an address.")
    await r.say("A", "ANSWER", "email", "una@example.org")
    await r.say("A", "ANSWER", "password", "<mailed>", note="The temporary password from the mail. It confirms the "
                "account, and a password of the player's own comes next.")
    await r.say("A", "ANSWER", "password", "<mailed>", note="Not the temporary one again.")
    await r.say("A", "ANSWER", "password", PASSWORD)
    await r.say("A", "ANSWER", "confirm", PASSWORD)
    await r.say("B", "SIGNIN", "una", note="Signing in another time.")
    await r.say("B", "ANSWER", "password", "reset", note="A forgotten password: a temporary one goes to the "
                "address on file.")
    await r.say("B", "ANSWER", "password", "<mailed>")
    await r.say("B", "ANSWER", "password", NEW_PASSWORD)
    await r.say("B", "ANSWER", "confirm", NEW_PASSWORD)


DATE_MASK = [(r"\b\d{4}-\d{2}-\d{2}\b", "<date>")]


@scenario("stay-signed-in", args=["--auth", "password"])
async def _stay_signed_in(r):
    await r.say("A", "REGISTER", "bo", note="bo makes an account on his Apple IIe, with Stay signed in on.")
    await r.say("A", "ANSWER", "password", PASSWORD)
    await r.say("A", "ANSWER", "confirm", PASSWORD)
    await r.say("A", "IDENTIFY", "MACHINE", "Apple IIe", note="The program names the machine; the key is labeled "
                "with it.")
    await r.say("A", "KEY", "NEW", bind="key", note="Right after the password, the key for this computer. The "
                "program keeps it, never the password.")
    await r.say("A", "KEY", "LIST", masks=DATE_MASK, note="The computers where bo stays signed in.")
    await r.say("B", "SIGNIN", "bo", "key=<key>", note="Another day: the key signs in with one request, and "
                "nothing is asked.")
    await r.say("B", "SIGNOUT", note="Signing out forgets the key, on the server and in the program.")
    await r.say("C", "SIGNIN", "bo", "key=<key>", note="A key the server no longer has is refused, and counts as "
                "a wrong answer.")
    await r.say("C", "SIGNIN", "bo", note="The program forgets it and asks for the password.")
    await r.say("C", "ANSWER", "password", PASSWORD)
    await r.say("C", "KEY", "NEW", "Apple IIe", bind="key", note="Stay signed in is still on, so this sign-in gets "
                "a new key. A label may come with the request.")
    await r.say("C", "KEY", "LIST", masks=DATE_MASK)
    await r.say("C", "KEY", "DELETE", "all", note="Forget every key: no computer stays signed in as bo.")
    await r.say("C", "KEY", "LIST")


@scenario("sessions", args=NONE, ext=("X", "Y", "Z"))
async def _sessions(r):
    r.note("X, Y and Z are server extension connections (the extension channel, TLS 1.3 with a key);")
    r.note("the server greets them at once. A is a connection to the public port, which starts with PARLORNET/1.")
    await r.say("X", "SOURCE", "192.0.2.7", note="A server extension names the client it serves.")
    await r.say("X", "REGISTER", "ann", bind="sid", note="The session id comes back on the OK line.")
    await r.say("Y", "SESSION", "<sid>", note="Another connection of the same server extension resumes it.")
    await r.say("Y", "LIST")
    await r.say("A", "SESSION", "<sid>", note="The public port has no sessions to resume.")
    await r.say("Y", "SIGNOUT", note="Ending the session signs out every connection that holds it.")
    await r.say("X", "LIST")
    await r.say("Z", "SESSION", "<sid>")


@scenario("tables", args=NONE)
async def _tables(r):
    await r.say("A", "REGISTER", "amy")
    await r.say("B", "REGISTER", "bo")
    await r.say("C", "REGISTER", "cy")
    await r.say("D", "REGISTER", "dan", note="dan signs up and out again: he has an account but is not online.")
    await r.say("D", "SIGNOUT")
    await r.say("A", "WHO", note="Who is online: the seconds since each one's last activity.",
                masks=[(r"idle=\d+", "idle=<secs>")])
    await r.say("A", "NEW", "reversi", "standard", "size=6", "turn=1h", "vis=private",
                note="A private table: a game option (size), the time per turn, the visibility.")
    await r.say("A", "JOIN", "1", note="Making a table does not seat its creator.")
    await r.say("A", "INVITE", "1", "bo", "1", note="Invite bo and hold seat 1 for him.")
    await r.say("A", "INVITE", "1", "cy", note="Invite cy, with no seat held.")
    await r.say("B", "INVITATIONS")
    await r.say("B", "LIST")
    await r.say("C", "INVITATIONS", note="An invitation with no seat held has no seat field.")
    await r.say("C", "JOIN", "1", note="The only free seat is held for bo.")
    await r.say("C", "WATCH", "1", note="An invited player may watch.")
    await r.say("C", "UNINVITE", "1", "cy", note="cy declines the invitation.")
    await r.say("C", "LIST", note="The private table is gone from cy's list.")
    await r.say("A", "INVITE", "1", "dan", note="With cy's invitation gone there is room for another. An invitation "
                "to a player who is not online stays open for them.")
    await r.say("B", "JOIN", "1", note="bo sits in the seat held for him; the game starts.")
    await r.say("A", "EVENTS", "1", "0", "kinds=-", note="kinds=- asks for no event, only for the newest number.")
    await r.read("A", 1, kinds="JOIN,INVITE,UNINVITE,START,NEXT", note="Every event of the table from the start, "
                 "for the kinds that name who is here.")
    await r.say("B", "CHAT", "1", "good luck")
    await r.read("A", 1, kinds="CHAT", note="Then only what came after.")
    await r.say("A", "LEAVE", "1", note="Leaving a running game does not resign it: amy keeps her seat.")
    await r.say("A", "LIST")


@scenario("appear-offline", args=NONE)
async def _appear_offline(r):
    await r.say("A", "REGISTER", "amy")
    await r.say("B", "REGISTER", "bo")
    idle = [(r"idle=\d+", "idle=<secs>")]
    await r.say("B", "WHO", note="Both are online.", masks=idle)
    await r.say("A", "PROFILE", "SET", "appear.offline", "on", note="amy chooses to appear offline.")
    await r.say("B", "WHO", note="bo no longer sees amy.", masks=idle)
    await r.say("A", "WHO", note="amy sees herself, and her own row ends in hidden.", masks=idle)
    await r.say("B", "WHO", "count=1", note="The counts leave her out too.")
    await r.say("B", "NEW", "reversi", "standard", "vis=private")
    await r.say("B", "JOIN", "1")
    await r.say("B", "INVITE", "1", "amy", note="An invitation to her gets the answer for a player who is offline.")
    await r.say("A", "INVITATIONS", note="She still gets it, and she can play on.")
    await r.say("A", "PROFILE", "SET", "appear.offline", "off", note="She is shown as online again.")
    await r.say("B", "WHO", masks=idle)


@scenario("paging", args=NONE, motd="Welcome to this parlor.\nFinished tables are kept for a day.")
async def _paging(r):
    await r.say("A", "REGISTER", "ann")
    await r.say("A", "PAGE", "512", note="Parts of at most 512 bytes, each line counted with its CR LF.")
    await r.say("A", "GAMES", note="The list of games is longer than a part: whole lines, then MORE.")
    await r.say("A", "MORE", note="MORE brings the next part. The last part ends with the reply's own final line.")
    await r.say("A", "GAMES")
    await r.say("A", "LIST", note="Any other request drops the rest of the list and is answered as usual.")
    await r.say("A", "MORE", note="Nothing is waiting for MORE now.")
    await r.say("A", "PAGE", "1", note="Any size from 1 is valid. A part always holds at least one line.")
    await r.say("A", "GET", "motd")
    await r.say("A", "MORE")
    await r.say("A", "MORE")
    await r.say("A", "PAGE", "70000", note="The largest size is 65535.")
    await r.say("A", "PAGE", "0", note="PAGE 0 turns paging off.")


@scenario("errors", args=NONE)
async def _errors(r):
    await r.say("A", "FROB", note="A name the server does not have.")
    await r.say("A", "EVENTS", "1", "0", note="Most requests need a sign-in first.")
    await r.say("A", "REGISTER", "ann")
    await r.say("A", "EVENTS", "9", "0", note="No such table.")
    await r.say("A", "NEW", "chess", "standard")
    await r.say("A", "NEW", "reversi", "fancy")
    await r.say("A", "NEW", "reversi", "standard", "size=7", note="An option the game refuses: its reason.")
    await r.say("A", "NEW", "reversi", "standard", "turn=10s")
    await r.say("A", "NEW", "reversi", note="Too few fields.")
    await r.say("A", "NEW", "reversi", "standard", "size=6", "size=8", note="An option twice.")
    await r.say("A", "LIST", "colour=red", "open", note="An option the request does not know.")
    await r.say("A", "LIST", "rows=0", note="A value out of its range.")
    await r.say("A", "NEW", "reversi", "standard")
    await r.say("A", "EVENTS", "1", "0", note="ann has made a table but is not at it.")
    await r.say("A", "MOVE", "1", "d3")
    await r.say("A", "JOIN", "1")
    await r.say("A", "EVENTS", "1", "99", note="A number after the table's newest event.")
    await r.say("A", "EVENTS", "1", "x", note="n is a number.")
    await r.say("A", "EVENTS", "1", "0", "kinds=a b")
    await r.say("A", "MOVE", "1", "d3", note="Only one player is seated: the game has not started.")
    await r.say("A", "RESIGN", "1")
    await r.say("A", "UNDO", "1")
    await r.say("A", "CHAT", "1")
    await r.say("A", "JOIN", "1")
    await r.say("A", "INVITE", "1", "nobody")
    await r.say("A", "PASSWORD")


@scenario("prefs", args=NONE)
async def _prefs(r):
    await r.say("A", "REGISTER", "ann")
    await r.say("A", "PREFS", "SET", "board", "dark", note="Keep a value for ann: a key, then the value.")
    await r.say("A", "PREFS", "SET", "hello", "Good game, all")
    await r.say("A", "PREFS", "GET", "board")
    await r.say("A", "PREFS", "GET", "sound", note="A key that is not set: OK alone.")
    await r.say("A", "PREFS", "LIST")
    await r.say("A", "PREFS", "DELETE", "hello")
    await r.say("A", "PREFS", "SET", "a.b", "x", note="Keys are letters, digits, - and _.")
    await r.say("A", "PREFS", "SET", "note", "x" * 57, note="Values are at most 56 characters.")
    await r.say("B", "REGISTER", "bob", note="Each player has their own.")
    await r.say("B", "PREFS", "LIST")


WHEN = [(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", "<when>")]     # a turn's time (TURN, FEED)


@scenario("clients", args=NONE)
async def _clients(r):
    await r.conn("A")
    await r.say("A", "IDENTIFY", "PROGRAM", "ParlorNet for the Apple IIe 1.1",
                note="Before signing in (or after): the program and its version, then the machine.")
    await r.say("A", "IDENTIFY", "MACHINE", "Apple IIe (enhanced)")
    await r.say("A", "IDENTIFY")
    await r.say("A", "REGISTER", "ann")
    await r.say("B", "REGISTER", "bob", note="bob's program says nothing about itself.")
    await r.say("A", "NEW", "reversi", "standard", "size=4")
    await r.say("A", "JOIN", "1")
    await r.say("B", "WATCH", "1", note="bob watches: the table was told what ann plays with, right after her JOIN.")
    await r.read("B", 1, kinds="JOIN,CLIENT")
    await r.say("B", "LIST", "clients", note="The same lines after each table's TABLE line, for a lobby list.")
    await r.say("B", "JOIN", "1", note="bob's connection named nothing: no CLIENT follows his JOIN.")
    await r.read("A", 1, kinds="-", note="ann learns the newest number. Both players read from it.")
    await r.read("B", 1, kinds="-")
    await r.say("B", "EVENTS", "1", "0", "kinds=BOARD", "flags=C", note="The board with C: what each seated "
                "player plays with.")
    await r.act("A", "MOVE", 1, "d3", kinds="PUT")
    await r.act("B", "MOVE", 1, "c3", kinds="PUT")
    await r.say("B", "EVENTS", "1", "0", "kinds=TURN", note="The table's turns: who, when, the turn in words, and "
                "with what.", masks=WHEN)
    await r.say("A", "EVENTS", "1", "10", "kinds=TURN", note="Only the turns after event 10.", masks=WHEN)
    await r.say("B", "FEED", "5", note="The latest turns at public tables, newest first.", masks=WHEN)
    await r.say("A", "PROFILE", "SET", "machine", "Macintosh SE/30", note="ann names the machine she likes best.")
    await r.say("B", "PROFILE", "ann", note="Anyone signed in reads her profile.")
    await r.say("B", "PROFILE", "nobody")


@scenario("scores", args=NONE)
async def _scores(r):
    await r.say("A", "REGISTER", "ann")
    await r.say("B", "REGISTER", "bob")
    await r.say("A", "NEW", "reversi", "standard")
    await r.say("A", "JOIN", "1")
    await r.say("B", "JOIN", "1")
    await r.say("B", "RESIGN", "1", note="bob resigns: ann scores a win (4 points), bob a resignation (0).")
    await r.say("A", "NEW", "checkers", "american")
    await r.say("A", "JOIN", "2")
    await r.say("B", "JOIN", "2")
    await r.say("A", "MOVE", "2", "draw", note="A draw by agreement: 2 points each.")
    await r.say("B", "MOVE", "2", "accept")
    await r.say("B", "TOP", note="The leaderboard: rank, name, points, wins, draws, losses, resigns.")
    await r.say("B", "TOP", "1", "game=reversi", note="One game's points only.")
    await r.say("A", "PROFILE", "bob", note="A profile carries the score and the rank.")
    await r.conn("C")
    await r.say("C", "TOP", "1", note="No sign-in is needed to read the leaderboard.")


async def kalah_table(r, watcher=None):
    """ann and bob at a Mancala (Kalah) table 1, and a watcher when one is named."""
    await r.say("A", "REGISTER", "ann")
    await r.say("B", "REGISTER", "bob")
    if watcher:
        await r.say("C", "REGISTER", watcher)
    await r.say("A", "NEW", "mancala", "kalah")
    await r.say("A", "JOIN", "1")
    await r.say("B", "JOIN", "1")
    if watcher:
        await r.say("C", "WATCH", "1")


@scenario("events", args=NONE)
async def _events(r):
    await kalah_table(r)
    await r.read("A", 1, kinds="RULES,BOARD", flags="M", note="ann enters the game. She asks for the table's "
                 "static data, the board and her legal moves. Her n was 0.")
    await r.act("A", "MOVE", 1, "3", kinds="SOW,BOARD", flags="M", note="ann plays pit 3. The read word @6 says "
                "she holds the events up to 6. The last seed falls in her store, so she moves again.")
    await r.say("B", "CHAT", "1", "nice")
    await r.act("A", "MOVE", 1, "6", kinds="SOW,BOARD,CHAT", flags="M", note="Her next move brings bob's chat line.")
    await r.read("B", 1, kinds="BOARD,CHAT", flags="ML3", note="bob joins in late. He asks for the board and "
                 "the chat, and for at most three events one by one (flag L3).")
    await r.act("A", "MOVE", 1, "1", kinds="SOW,BOARD,CHAT", flags="M", note="It is bob's turn, so ann's move is "
                "refused. The reply holds the error and no events.")
    await r.act("B", "MOVE", 1, "2", kinds="SOW,BOARD,CHAT", flags="M", note="bob plays pit 2.")
    await r.say("B", "EVENTS", "1", "16", "kinds=SOW,CHAT", note="bob asks again from the same n. A reply that "
                "was lost costs nothing: the same events come again.")
    await r.say("B", "EVENTS", "1", "16", "kinds=SOW,CHAT")


@scenario("events-follow", args=NONE)
async def _events_follow(r):
    await kalah_table(r, "cy")
    for c in "ABC":
        await r.read(c, 1, kinds="-", note="Each program learns the newest number first." if c == "A" else None)
    await r.send("B", "EVENTS", "1", "6", "kinds=BOARD,SOW,CHAT", "flags=M", "wait=20",
                 note="bob is waiting for ann's move. Nothing has happened since event 6.")
    await r.act("A", "MOVE", 1, "3", kinds="-", note="ann plays. She wants no events back: kinds=-.")
    r.keep("B", 1, await r.collect("B"))
    await r.say("C", "IGNORE", "ADD", "ann", note="cy ignores ann.")
    await r.send("C", "EVENTS", "1", "6", "kinds=CHAT", "wait=30", note="cy is waiting for chat.")
    await r.say("A", "CHAT", "1", "hello cy")
    await r.send("C", "STOP", note="ann's line is ignored, so cy keeps waiting. cy stops it.")
    await r.collect("C")
    await r.collect("C")


@scenario("lists", args=NONE)
async def _lists(r):
    for c, name in (("A", "amy"), ("B", "bo"), ("C", "cy")):
        await r.say(c, "REGISTER", name)
    await r.say("A", "NEW", "reversi", "standard")
    await r.say("B", "NEW", "mancala", "kalah")
    await r.say("C", "NEW", "gridwords", "standard", "players=4")
    await r.say("C", "LIST", "open", note="Every list ends with a TAG line: the number to send next time.")
    await r.say("C", "LIST", "open", "tag=1", note="Nothing has changed since: the whole answer is OK =.")
    await r.say("A", "NEW", "checkers", "american")
    await r.say("C", "LIST", "open", "tag=1", note="A table has opened, so the list comes again with a new tag.")
    await r.send("C", "LIST", "open", "tag=2", "wait=20", note="With wait, the server holds the request until "
                 "the list changes.")
    await r.say("B", "NEW", "fiveinarow", "standard")
    await r.collect("C")
    await r.say("C", "LIST", "open", "rows=2", "fields=id,game,fill", note="A small screen asks for two rows and "
                "three columns. MORE says how many rows are left.")
    await r.say("C", "MORE", note="MORE brings the next rows.")
    await r.say("C", "WHO", "count=1", note="How many players are online.")
    await r.say("C", "WHO", "prefix=b", note="The players whose names start with b.",
                masks=[(r"idle=\d+", "idle=<secs>")])
    await r.say("C", "INVITATIONS", "tag=1")


@scenario("rules-services", args=NONE)
async def _rules_services(r):
    await r.say("A", "RULES", "reversi", "standard", note="A ruleset's static data without a table: the lines "
                "that the first event of a table has.")
    await r.say("A", "RULES", "mancala", "oware")
    await r.say("A", "RULES", "reversi", "fancy")
    await r.say("A", "SERVICES", note="The services this server offers. The key DOCS has the port 0.",
                masks=[(r"^SERVICE\tPARLORNET/1\t\d+", "SERVICE\tPARLORNET/1\t<port>")])
    await r.say("A", "TIME", note="The server's clock for a client with none.", masks=[(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", "<when>"),
                                                                      (r"^TIME\t\d+", "TIME\t<secs>")])


@scenario("sample", args=NONE)
async def _sample(r):
    await r.conn("A")
    await r.say("A", "REGISTER", "ann", note="ann signs up and in (this server's sign-in is none).")
    await r.say("A", "GAMES", note="What this server hosts.")
    await r.say("A", "NEW", "reversi", "standard", "turn=1h", note="A Reversi table with an hour per turn.")
    await r.say("A", "JOIN", "1")
    await r.say("B", "REGISTER", "bob", note="bob, on another connection, finds the table and sits down.")
    await r.say("B", "LIST")
    await r.say("B", "JOIN", "1")
    await r.read("A", 1, kinds="RULES,BOARD", flags="M", note="ann reads the table: the static data, the board "
                 "as she sees it, and her legal moves.")
    await r.say("A", "CHECK", "1", "c4", note="Check a move without playing it.")
    await r.act("A", "MOVE", 1, "c4", kinds="PUT,NEXT", note="Play it. The reply carries the events since her n, "
                "so she has the new n at once.")
    await r.act("A", "MOVE", 1, "f5", kinds="PUT,NEXT", note="Not ann's turn now.")
    await r.read("B", 1, kinds="PUT,NEXT,CHAT", note="bob asks what happened since he last looked. He "
                 "had not looked yet, so his n is 0.")
    await r.act("B", "MOVE", 1, "c3", kinds="PUT,NEXT,CHAT")
    await r.read("A", 1, kinds="PUT,NEXT,CHAT")
    await r.say("A", "CHAT", "1", "well played")
    await r.act("B", "RESIGN", 1, kinds="PUT,NEXT,CHAT,END", note="bob resigns: the game ends.")
    await r.read("A", 1, kinds="END,BOARD", note="ann reads the end, and the board that follows it.")
    await r.say("A", "BYE")


# ---- part 2: the games ----

def ended(reply):
    """Whether a reply carries the event END."""
    return any(l.startswith("EVENT" + TAB) and l.split(TAB)[3:4] == ["END"] for l in reply)


async def first_reads(r, flags="M", kinds="RULES,BOARD"):
    """ann reads the table from the start: the static data, the board and her moves. bob only learns the newest number."""
    await r.read("A", 1, kinds=kinds, flags=flags, note="ann reads the table: the static data, the board and her "
                 "legal moves.")
    await r.read("B", 1, kinds="-", note="bob only learns the newest number.")


@scenario("reversi", args=NONE, seed=11)
async def _reversi(r):
    await two_players(r, "reversi", ("standard", "size=4"), note="A 4 by 4 board, for a short game.")
    await first_reads(r)
    spies = {"A": await r.spy("ann"), "B": await r.spy("bob")}
    while True:
        for c in ("A", "B"):
            m = await moves(spies[c], 1)
            if m:
                reply = await r.act(c, "MOVE", 1, *m[0], kinds="PUT,PASS,NEXT,END")
                break
        else:
            break
        if ended(reply):
            break
    await r.read("A" if c == "B" else "B", 1, kinds="PUT,END,BOARD", note="The other player reads the end, and the "
                 "board that follows it.")


@scenario("backgammon", args=NONE, seed=3)
async def _backgammon(r):
    await two_players(r, "backgammon", ("standard", "cube=0"), note="No doubling cube: each turn starts with a roll.")
    spies = {"A": await r.spy("ann"), "B": await r.spy("bob")}
    first = None
    for c in ("A", "B"):
        if await moves(spies[c], 1):
            first = c
    other = "B" if first == "A" else "A"
    await r.read(first, 1, kinds="RULES,OPEN,ROLL,BOARD", flags="M", note="The opening roll: one die each. The "
                 "higher die starts and plays both.")
    await r.read(other, 1, kinds="-")
    undone = False
    for c in (first, other):
        while True:
            m = await moves(spies[c], 1)
            if not m:
                break
            reply = await r.act(c, "MOVE", 1, *m[-1], kinds="STEP,UNDO,NEXT")
            if not undone:
                undone = True
                await r.act(c, "UNDO", 1, kinds="STEP,UNDO,NEXT", note="Take the step back, and play it again.")
                reply = await r.act(c, "MOVE", 1, *m[-1], kinds="STEP,UNDO,NEXT")
            if reply[-1].split(TAB)[:2] == ["OK", "done"]:
                break
        await r.act(c, "END", 1, kinds="STEP,NEXT,ROLL")
    await r.read(first, 1, kinds="BOARD")
    await r.act(first, "MOVE", 1, "resign-single", kinds="OFFER,ACCEPT,END", note="Offer to resign a single game.")
    await r.act(other, "MOVE", 1, "accept", kinds="OFFER,ACCEPT,END")


GW_RACK_RE = re.compile(r"^R\t(\S+)$")


def gridwords_words():
    gw = game_plugin("gridwords")
    return gw, gw.load_words()


def formable(word, rack):
    rack = list(rack)
    for ch in word:
        if ch in rack:
            rack.remove(ch)
        else:
            return False
    return True


def rack_of(lines):
    return next(GW_RACK_RE.match(l).group(1) for l in lines if GW_RACK_RE.match(l))


GW_KINDS = "PLAY,DRAW,EXCH,PASS,NEXT,ADJ,END"


@scenario("gridwords", args=NONE, seed=5)
async def _gridwords(r):
    gw, words = gridwords_words()
    await two_players(r, "gridwords", ("standard",))
    view = await r.read("A", 1, kinds="RULES,BOARD", note="The RULES body is the static geometry. A program keeps it.")
    await r.read("B", 1, kinds="-")
    rack = rack_of(view)
    cands = sorted((w for w in words if 4 <= len(w) <= 5 and formable(w, rack)), key=lambda w: (-len(w), w))
    first = cands[0]
    await r.say("A", "CHECK", "1", "PLAY", "8", "8", "H", first[::-1], note="Check a play: these letters are not a "
                "word.")
    await r.say("A", "CHECK", "1", "PLAY", "8", "8", "H", first, note="This one is: the points and the words.")
    await r.act("A", "MOVE", 1, "PLAY", "8", "8", "H", first, kinds=GW_KINDS)
    spy = await r.spy("bob")
    rack_b = rack_of(["\t".join(l) for l in await board(spy, 1)])
    play = None
    for i, letter in enumerate(first):
        x = 8 + i
        for w in sorted(words, key=lambda w: (abs(len(w) - 4), w)):
            if not 3 <= len(w) <= 5 or letter not in w:
                continue
            k = w.index(letter)
            if 8 - k < 1 or 8 - k + len(w) - 1 > 15:
                continue
            if not formable(w[:k] + w[k + 1:], rack_b):
                continue
            mv = ["PLAY", str(x), str(8 - k), "V", w]
            if (await spy.req("CHECK", "1", *mv))[-1].startswith("OK"):
                play = mv
                break
        if play:
            break
    view = await r.read("B", 1, kinds="BOARD", note="bob reads the board as he sees it: his own rack, and the "
                        "number of tiles on ann's.")
    await r.say("B", "CHECK", "1", *play)
    await r.act("B", "MOVE", 1, *play, kinds=GW_KINDS)
    view = await r.read("A", 1, kinds="BOARD")
    rack = rack_of(view)
    await r.act("A", "MOVE", 1, "EXCH", rack[:2], kinds=GW_KINDS, note="Two passes or exchanges by each player "
                "end the game.")
    await r.act("B", "MOVE", 1, "PASS", kinds=GW_KINDS)
    await r.act("A", "MOVE", 1, "PASS", kinds=GW_KINDS)
    await r.act("B", "MOVE", 1, "PASS", kinds=GW_KINDS)
    await r.read("A", 1, kinds="END,BOARD")


CF_KINDS = "MOVE,FIRE,HIT,DMG,FALL,DIE,NEXT,END"


@scenario("cannonfire", args=NONE, seed=1)
async def _cannonfire(r):
    cf = game_plugin("cannonfire")
    await two_players(r, "cannonfire", ("classic", "seed=2026"),
                      note="seed=2026: the landscape and wind of the type spec's recorded game.")
    await r.read("A", 1, kinds="RULES,BOARD", note="The RULES body has the arena's size. The board has the terrain, "
                 "the tanks and the wind.")
    await r.read("B", 1, kinds="-")
    st = cf.new_state(2, 2026)

    def best_shot(st, seat):
        """The shot that leaves the other tank the fewest hit points (then the least harm to itself)."""
        best = None
        for a in range(5, 176):
            for p in range(20, 101):
                st2, ev, end = cf.shoot(st, seat, a, p)
                key = (st2["tanks"][1 - seat][1], -st2["tanks"][seat][1], abs(a - 90), p)
                if best is None or key < best[0]:
                    best = (key, a, p)
        return best[1], best[2]

    await r.say("A", "CHECK", "1", "MOVE", "L", "7", note="CHECK previews a move: where the tank would end up, and "
                "the path it would use of the budget, in tenths of a column (7.2 columns in a 72-column arena).")
    await r.act("A", "MOVE", 1, "MOVE", "L", "7", kinds=CF_KINDS, note="Up the slope: 4 columns for 5.2 columns of "
                "path. No NEXT: ann still has the turn and fires next.")
    st = cf.drive(st, 0, -1, 7)[0]
    await r.act("A", "MOVE", 1, "MOVE", "R", "2", kinds=CF_KINDS, note="One move a turn.")
    a, p = best_shot(st, 0)
    await r.say("A", "CHECK", "1", "FIRE", str(a), str(p), note="CHECK checks the shot's numbers only.")
    await r.act("A", "MOVE", 1, "FIRE", str(a), str(p), kinds=CF_KINDS, note="A direct hit takes 20, the most a "
                "shot does (less with distance, none from 10 away). The crater drops bob's tank 6; it falls with "
                "the ground, unharmed.")
    st = cf.shoot(st, 0, a, p)[0]
    await r.act("B", "MOVE", 1, "MOVE", "R", "7", kinds=CF_KINDS, note="The other tank sees the events it missed "
                "first. Its move climbs out of the crater: 5 columns for 6.2 columns of path.")
    st = cf.drive(st, 1, 1, 7)[0]
    a, p = best_shot(st, 1)
    await r.act("B", "MOVE", 1, "FIRE", str(a), str(p), kinds=CF_KINDS)
    st = cf.shoot(st, 1, a, p)[0]
    a, p = best_shot(st, 0)
    await r.act("A", "MOVE", 1, "FIRE", str(a), str(p), kinds=CF_KINDS, note="ann fires without moving. She has "
                "3 moves left.")
    await r.read("B", 1, kinds="BOARD", note="Five direct hits destroy a tank, so a game runs to ten shots or more.")


@scenario("dotsandboxes", args=NONE)
async def _dotsandboxes(r):
    for c, n in (("A", "ann"), ("B", "bob"), ("C", "cy")):
        await r.say(c, "REGISTER", n)
    await r.say("A", "NEW", "dotsandboxes", "standard", "players=3", "size=3")
    for c in "ABC":
        await r.say(c, "JOIN", "1")
    await r.read("A", 1, kinds="RULES,BOARD")
    await r.read("B", 1, kinds="-")
    await r.read("C", 1, kinds="-")
    k = "LINE,GONE,END"
    await r.act("A", "MOVE", 1, "a1-b1", kinds=k)
    await r.act("B", "MOVE", 1, "a1-a2", kinds=k)
    await r.act("C", "MOVE", 1, "b2b1", kinds=k, note="Either dot first, the dash left out: the event names the "
                "line.")
    await r.say("A", "CHECK", "1", "a2-b2", note="How many boxes would this line close?")
    await r.act("A", "MOVE", 1, "a2-b2", kinds=k, note="It closes box a1: ann moves again.")
    await r.act("A", "MOVE", 1, "c3-d3", kinds=k)
    await r.read("B", 1, kinds="BOARD")
    await r.act("C", "RESIGN", 1, kinds=k, note="With three playing, cy leaves and the others play on.")
    await r.act("B", "MOVE", 1, "a4-b4", kinds=k)
    await r.act("A", "MOVE", 1, "c1-c2", kinds=k)
    await r.act("B", "RESIGN", 1, kinds=k, note="With two left, a resignation ends the game.")
    await r.read("C", 1, kinds="GONE,END,BOARD")


@scenario("fiveinarow", args=NONE)
async def _fiveinarow(r):
    await two_players(r, "fiveinarow", ("freestyle", "size=9"))
    await first_reads(r, flags="", kinds="RULES,BOARD")
    for a, b in (("e5", "a9"), ("e4", "b9"), ("e3", "c9"), ("e2", "d9")):
        await r.act("A", "MOVE", 1, a, kinds="PUT,NEXT,END")
        await r.act("B", "MOVE", 1, b, kinds="PUT,NEXT,END")
    await r.read("A", 1, kinds="BOARD")
    await r.say("A", "CHECK", "1", "f5")
    await r.say("A", "CHECK", "1", "e6", note="CHECK says whether a move wins.")
    await r.act("A", "MOVE", 1, "e6", kinds="PUT,NEXT,END")
    await r.read("B", 1, kinds="END,BOARD")


@scenario("mancala", args=NONE)
async def _mancala(r):
    await two_players(r, "mancala", ("kalah",))
    await first_reads(r)
    await r.act("A", "MOVE", 1, "3", kinds="SOW,CAP,AGAIN,NEXT,END", note="The last seed lands in ann's store: she "
                "moves again.")
    spies = {"A": await r.spy("ann"), "B": await r.spy("bob")}
    for _ in range(20):
        m = await moves(spies["A"], 1)
        c = "A" if m else "B"
        m = m or await moves(spies["B"], 1)
        caps = [p for p in m if (await spies[c].req("CHECK", "1", *p))[-1] != "OK\tcaptures 0"]
        if caps:
            await r.say(c, "CHECK", "1", *caps[0], note="CHECK tells how many seeds a move would capture.")
            await r.act(c, "MOVE", 1, *caps[0], kinds="SOW,CAP,AGAIN,NEXT,END")
            break
        await r.act(c, "MOVE", 1, *m[-1], kinds="SOW,CAP,AGAIN,NEXT,END")
    await r.read("B", 1, kinds="BOARD")
    await r.act("B", "RESIGN", 1, kinds="END")


CK_KINDS = "STEP,JUMP,CROWN,UNDO,DRAW,ACCEPT,REJECT,NEXT,END"


@scenario("checkers", args=NONE)
async def _checkers(r):
    await two_players(r, "checkers", ("american",))
    await first_reads(r)
    await r.act("A", "MOVE", 1, "11-15", kinds=CK_KINDS, flags="M", note="One step. The turn is complete, so the "
                "reply is OK done.")
    await r.act("A", "UNDO", 1, kinds=CK_KINDS)
    await r.act("A", "MOVE", 1, "11-15", kinds=CK_KINDS)
    await r.act("A", "END", 1, kinds=CK_KINDS)
    await r.act("B", "MOVE", 1, "22-18", kinds=CK_KINDS)
    await r.act("B", "END", 1, kinds=CK_KINDS)
    await r.read("A", 1, kinds="BOARD", flags="M", note="A capture is compulsory.")
    await r.act("A", "MOVE", 1, "15x22", kinds=CK_KINDS)
    await r.act("A", "END", 1, kinds=CK_KINDS)
    await r.act("B", "MOVE", 1, "26x17", kinds=CK_KINDS)
    await r.act("B", "END", 1, kinds=CK_KINDS)
    await r.act("A", "MOVE", 1, "draw", kinds=CK_KINDS, note="Offer a draw.")
    await r.act("B", "MOVE", 1, "accept", kinds=CK_KINDS)


@scenario("navalcombat", args=NONE, seed=4)
async def _navalcombat(r):
    await two_players(r, "navalcombat", ("classic",))
    await first_reads(r, flags="M", kinds="RULES")
    await r.act("A", "MOVE", 1, "a1-a4", kinds="READY", note="Ships are placed largest first. This one has five "
                "squares.")
    await r.act("A", "MOVE", 1, "a1-e1", kinds="READY")
    await r.act("A", "MOVE", 1, "random", kinds="READY", note="The server places the rest.")
    await r.say("A", "EVENTS", "1", "0", "kinds=BOARD", note="Placing a ship makes no event of the game's own, "
                "only a new board. Her own fleet is in her board.")
    await r.act("A", "MOVE", 1, "ready", kinds="READY,NEXT")
    await r.act("B", "MOVE", 1, "random", kinds="READY,NEXT")
    await r.act("B", "MOVE", 1, "ready", kinds="READY,NEXT")
    spy_a, spy_b = await r.spy("ann"), await r.spy("bob")
    view_b = await board(spy_b, 1)
    two = next(l[2] for l in view_b if l[0] == "Y" and l[1] == "2")
    nc = game_plugin("navalcombat")
    targets = [nc.sq_name(*c) for c in nc.ship_cells(nc.parse_place(two))]
    mine = {nc.sq_name(*c) for l in await board(spy_a, 1) if l[0] == "Y"
            for c in nc.ship_cells(nc.parse_place(l[2]))}
    misses = [s for s in ("j10", "j9", "i10") if s not in mine]
    sk = "SHOT,NEXT,END"
    await r.say("A", "CHECK", "1", targets[0], note="CHECK never tells hit or miss.")
    await r.act("A", "MOVE", 1, targets[0], kinds=sk)
    await r.act("B", "MOVE", 1, misses[0], kinds=sk)
    await r.act("A", "MOVE", 1, targets[1], kinds=sk)
    await r.read("B", 1, kinds="BOARD", note="bob's board: his own fleet, and of ann's only the shots.")
    await r.act("B", "RESIGN", 1, kinds="END")


RUMMY_SEED = 2


def rummy_meld(rack):
    """Two or more sets from a rack, worth 30 or more: (tokens, points), or None."""
    rt = game_plugin("rummytile")
    import itertools
    tiles = [t for t in rack if t != "J"]
    sets = []
    for c in "RBKY":
        nums = sorted({int(t[1:]) for t in tiles if t[0] == c})
        for i in range(len(nums)):
            for j in range(i + 2, len(nums)):
                run = nums[i:j + 1]
                if run[-1] - run[0] == len(run) - 1:
                    sets.append([c + str(n) for n in run])
    for n in range(1, 14):
        cols = sorted({t[0] for t in tiles if int(t[1:]) == n}, key="RBKY".index)
        for k in (3, 4):
            for combo in itertools.combinations(cols, k):
                sets.append([c + str(n) for c in combo])
    best = None
    for k in (1, 2):
        for combo in itertools.combinations(sets, k):
            used = [t for s in combo for t in s]
            if any(used.count(t) > rack.count(t) for t in used):
                continue
            pts = sum(rt.value(s) for s in combo)
            if pts >= 30 and (best is None or (k, -pts) < (len(best[0]), -best[1])):
                best = (["".join(s) + "-n" for s in combo], pts)
    return best


@scenario("rummytile", args=NONE, seed=RUMMY_SEED)
async def _rummytile(r):
    await two_players(r, "rummytile", ("standard",))
    view = await r.read("A", 1, kinds="RULES,BOARD", note="ann reads the table. Her rack is the H line of her "
                        "board.")
    await r.read("B", 1, kinds="-")
    rack = [t for l in view if l.startswith("H\t") for t in l.split("\t")[1:]]
    toks, _ = rummy_meld(rack)
    rk = "PUT,MOVE,BACK,MERGE,SPLIT,DEL,SET,MELD,DONE,UNDONE,DRAW,PASS,NEXT,END"
    for t in toks:
        await r.act("A", "MOVE", 1, t, kinds="PUT,SET,MELD,NEXT")
    await r.say("A", "CHECK", "1", "!end", note="What END would do now.")
    await r.act("A", "END", 1, kinds="MELD,DONE,NEXT")
    view = await r.read("B", 1, kinds="BOARD")
    tile = next(t for l in view if l.startswith("H\t") for t in l.split("\t")[1:])
    await r.act("B", "MOVE", 1, "%s-n" % tile, kinds="PUT,SET,NEXT", note="One tile is not a set. Before a first "
                "meld the table's sets cannot be touched.")
    await r.say("B", "CHECK", "1", "!end")
    await r.act("B", "UNDO", 1, kinds="PUT,SET,UNDO,NEXT")
    await r.act("B", "END", 1, kinds="DRAW,PASS,NEXT", note="Nothing played: END draws a tile.")
    await r.act("A", "RESIGN", 1, kinds="END")
def main(argv):
    if "--list" in argv:
        print("\n".join(SCENARIOS))
        return
    if argv and argv[0] == "--print":
        for n in argv[1:] or SCENARIOS:
            print("```pnp %s\n%s\n```" % (n, "\n".join(asyncio.run(record(n)))))
        return
    names = argv or list(SCENARIOS)
    with open(DOC) as f:
        text = f.read()
    present = blocks(text)
    recorded = {}
    for n in names:
        if n not in SCENARIOS:
            sys.exit("no scenario %s" % n)
        if n not in present:
            print("docs/pnp.md has no block for %s" % n, file=sys.stderr)
            continue
        recorded[n] = asyncio.run(record(n))
        long = [l for l in recorded[n] if not l.startswith("#") and line_length(l[3:]) > MAXLINE]
        if long:
            sys.exit("%s: a line over 127 characters: %r" % (n, long[0]))
        print("%s: %d lines" % (n, len(recorded[n])))
    with open(DOC, "w") as f:
        f.write(write_blocks(text, recorded))


if __name__ == "__main__":
    main(sys.argv[1:])
