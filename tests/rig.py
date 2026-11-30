"""An in-process server for tests that drive the core's requests without a socket.

    rig = Rig()
    await rig.start()
    ann = await rig.player("ann")
    out = await ann.req("NEW", "reversi", "standard")        # the reply's lines, the last one final

A request is its fields. Every field is joined with TAB, as the wire does. A Player keeps the session of one
connection signed in under sign-in none. Rig.time can hold the clock still, and Rig.seed sets the seed of
every table made (core.table_seed).
"""
import asyncio
import collections
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from parlord import core, wire  # noqa: E402


CORE_KINDS = ("RULES", "BOARD", "TURN")      # the events the core adds to a game's own


def tabs(lines):
    """The lines of a reply as lists of fields."""
    return [l.split("\t") for l in lines]


def last(lines):
    """The fields of the final line of a reply."""
    return lines[-1].split("\t")


def body_of(lines, kind):
    """The body of the newest event of this kind in a reply (a BOARD, a RULES), or None when the reply has no
    such event with lines."""
    body = None
    for i, l in enumerate(lines):
        f = l.split("\t")
        if f[0] == "EVENT" and len(f) == 5 and f[3] == kind:
            body = lines[i + 1:i + 1 + int(f[4])]
    return body


def board_body(lines):
    """The lines of the newest BOARD in a reply, or None when the reply has no BOARD with lines."""
    return body_of(lines, "BOARD")


Event = collections.namedtuple("Event", "seq fields body")


def events(lines, drop=CORE_KINDS):
    """The events a reply names, in order, as Event(seq, fields, body). The fields start with the kind. The body is
    the lines after a RULES, BOARD or TURN event and an empty list for the rest. Placeholders are left out, and so
    are the kinds in drop (the events the core adds, unless drop says otherwise)."""
    out = []
    i = 0
    while i < len(lines):
        f = lines[i].split("\t")
        i += 1
        if f[0] != "EVENT" or f[3] == "-":
            continue
        n = 0
        if f[3] in ("RULES", "BOARD") and len(f) == 5:
            n = int(f[4])
        elif f[3] == "TURN":
            n = int(f[7])
        body, i = lines[i:i + n], i + n
        if f[3] not in drop:
            out.append(Event(int(f[2]), f[3:], body))
    return out


def texts(lines, drop=CORE_KINDS):
    """The events of a reply as their fields joined with a space (for readable comparisons)."""
    return [" ".join(e.fields) for e in events(lines, drop)]


async def never():
    """What a Session reads from: no line ever comes, so a request that waits (EVENTS with wait) runs to its end."""
    await asyncio.Event().wait()


class Writer:
    """What a Session writes to: the bytes it was sent are kept, and nothing is closed."""

    def __init__(self):
        self.data = b""
        self.closed = False

    def write(self, data):
        self.data += data

    async def drain(self):
        pass

    def close(self):
        self.closed = True

    def get_extra_info(self, name):
        return None


class Player:
    def __init__(self, rig, sess, name):
        self.rig, self.sess, self.name = rig, sess, name

    async def req(self, *fields):
        """One request -> the lines of its reply, the final line last."""
        return await self.rig.srv.dispatch(self.sess, wire.join(*fields))

    async def seq(self, tid):
        """The number of the newest event of a table."""
        out = await self.req("EVENTS", tid, "0", "kinds=-")
        assert out[-1].startswith("OK\t"), out
        return int(last(out)[1])

    async def board(self, tid, flags=""):
        """The body of the newest BOARD as lists of fields, as this player gets it (flags as the EVENTS request:
        M for the legal moves, C for the clients)."""
        args = ["EVENTS", tid, "0", "kinds=BOARD"] + (["flags=" + flags] if flags else [])
        body = board_body(await self.ok(*args))
        assert body is not None, "no BOARD at table " + tid
        return tabs(body)

    async def rules(self, tid):
        """The body of the table's RULES event as lists of fields."""
        body = body_of(await self.ok("EVENTS", tid, "0", "kinds=RULES"), "RULES")
        assert body is not None, "no RULES at table " + tid
        return tabs(body)

    async def play(self, tid, *tokens, verb="MOVE"):
        """MOVE (or UNDO, END, RESIGN with verb) with a read word from the newest event: the reply is the events
        the request made, the final line last."""
        n = await self.seq(tid)
        return await self.req(verb, tid, "@%d" % n, *tokens)

    async def ok(self, *fields):
        """Like req, but the final line must be OK. -> the lines before it."""
        out = await self.req(*fields)
        assert out[-1].split("\t")[0] == "OK", (fields, out)
        return out[:-1]


class RigConn:
    """A Player as the connection the bot's table (bot/play.py NetTable) asks for: req(*fields) gives the
    lines before the final one and the final line."""

    def __init__(self, player):
        self.player = player

    async def req(self, *fields):
        out = await self.player.req(*fields)
        return out[:-1], out[-1]


class Rig:
    def __init__(self, auth="none", db=":memory:", plugin_dir=None):
        self.srv = core.Server(plugin_dir or os.path.join(ROOT, "plugins"), db=db, auth=auth)
        self.players = {}

    async def start(self):
        await self.srv.load_plugins()
        self.srv.load_state()
        return self

    async def player(self, name, frontend=None, **opts):
        """A signed-in connection for name. frontend: the key name of a server extension, for the requests that
        are only for extensions."""
        sess = core.Session(Writer(), frontend=frontend)
        sess.reader = None
        sess.read = never
        out = await self.srv.dispatch(sess, wire.join("SIGNIN", name))
        if out[-1].startswith("ERROR\tNOPLAYER"):
            out = await self.srv.dispatch(sess, wire.join("REGISTER", name))
        assert out[-1].split("\t")[0] == "OK", out
        p = Player(self, sess, name)
        self.players[name] = p
        return p

    async def stop(self):
        for p in self.players.values():
            if p.sess.next is not None:
                p.sess.next.cancel()
        for p in self.srv.plugins.values():
            await p.process.close()
        self.srv.store.db.close()


def board_body(lines):
    """The lines of the newest BOARD in a reply, or None when the reply has no BOARD with lines."""
    body = None
    for i, l in enumerate(lines):
        f = l.split("\t")
        if f[0] == "EVENT" and len(f) == 5 and f[3] == "BOARD":
            body = lines[i + 1:i + 1 + int(f[4])]
    return body
