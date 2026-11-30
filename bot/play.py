"""Playing one table: the view as the bot reads it, the table it plays on
(the server's, through the protocol; or a plugin in this process, for tests
and for trying a strategy), and the loop that plays it to the end.

A game's strategy (bot/games/) sees a View and a Table and plays one whole
turn: the steps of a staged turn and their END as well. The loop asks for the
view again after every turn, so a strategy keeps nothing between turns."""
import asyncio
import random
import time
import traceback

from . import games

WAITING = "Waiting for players"            # the status of a table that has not started
WAKE_OPEN = "BOARD,JOIN,LEAVE,START"        # what ends the wait at a table that has not started


def fields_of(line):
    """A line as a list of fields: a string is cut at TAB, a list is taken as it is."""
    return line.split("\t") if isinstance(line, str) else [str(f) for f in line]


def words(final):
    """A final line of the core as one string of words: 'OK done', 'ERROR ILLEGAL not a legal move'."""
    return " ".join(fields_of(final))


class View:
    """The lines of a BOARD event (each a list of fields, or a line cut at TAB): tags -> field lists, the move
    list, the status. type is the game (type/ver) and geometry the lines of the table's static data (the body
    of its RULES event), which a BOARD does not repeat: a strategy finds them by their tags as well, when the
    BOARD has no line of the tag. seq is the number of the event the view came with."""

    def __init__(self, lines, type="", geometry=(), seq=0):
        self.lines = [fields_of(l) for l in lines]
        self.geometry = [fields_of(l) for l in geometry]
        self.tags = {}
        self.moves = []
        self.status = ""
        self.seq = seq
        self.type = type
        for f in self.lines:
            if not f:
                continue
            t = f[0]
            if t == "M":
                self.moves.append(" ".join(f[1:]))
            elif t == "S":
                self.status = f[1] if len(f) > 1 else ""
            else:
                self.tags.setdefault(t, []).append(f[1:])
        own = set(self.tags)
        for f in self.geometry:
            if f and f[0] not in own:
                self.tags.setdefault(f[0], []).append(f[1:])

    def one(self, tag, default=None):
        rows = self.tags.get(tag)
        return rows[0] if rows else default

    def all(self, tag):
        return self.tags.get(tag, [])

    @property
    def turn(self):
        """The seat whose turn it is (W), -1 once over, None before the game starts."""
        w = self.one("W")
        if not w:
            return None
        return int(w[0]) if w[0].lstrip("-").isdigit() else -1

    @property
    def over(self):
        return self.status.startswith("Game over")

    @property
    def waiting(self):
        return self.status.startswith(WAITING)

    def key(self):
        """What the position is, without what changes by itself (the clock, the status words)."""
        return tuple(tuple(f) for f in self.lines if f and f[0] not in ("CLK", "S"))


def won(end, seat):
    """1 for a win of seat in an END result (a list of fields, or its words in one string), 0.5 for a draw,
    0 for anything else."""
    f = end.split() if isinstance(end, str) else list(end or [])
    if f[:1] == ["win"] and len(f) > 1 and f[1].isdigit():
        return 1.0 if int(f[1]) == seat else 0.0
    return 0.5 if f[:1] == ["draw"] else 0.0


# ---- the tables a strategy plays on ---------------------------------------------------------------

class NetTable:
    """A table on a server, through one connection signed in as the player (a CoreClient, or anything with
    req(*fields) -> (data lines, final line)). pace: the least time between two requests, to stay within the
    core's rate limit (10 a second). key: the game (type/ver), which the table's LIST line tells when it is
    not given.

    The table's events are read with EVENTS from n, the number of the last event this object has read. A read
    brings the newest BOARD with its lines, and the first one the RULES event too, so the view is the one
    of the newest BOARD read so far."""

    def __init__(self, conn, tid, seat, pace=0.12, rng=None, wait_secs=30, key=None):
        self.conn, self.tid, self.seat, self.pace = conn, tid, seat, pace
        self.rng = rng or random.Random()
        self.wait_secs = wait_secs
        self.key = key
        self.last = 0.0
        self.requests = 0
        self.n = 0              # the number of the last event read
        self.geometry = []      # the lines of the RULES event
        self.board = None       # the View of the newest BOARD read
        self.gone = False       # the table is no longer there

    async def req(self, *fields):
        if self.pace:
            gap = self.last + self.pace - time.monotonic()
            if gap > 0:
                await asyncio.sleep(gap)
            self.last = time.monotonic()
        self.requests += 1
        return await self.conn.req(*fields)

    async def find_key(self):
        data, final = await self.req("LIST", "table=%s" % self.tid)
        for line in data:
            f = fields_of(line)
            if f[0] == "TABLE" and len(f) > 2 and f[1] == self.tid:
                self.key = f[2]

    def absorb(self, data, final):
        """Take in the reply to EVENTS: the lines of the RULES and BOARD events, and the number to ask from next."""
        f = fields_of(final)
        if f[0] != "OK":
            if f[:2] == ["ERROR", "RANGE"]:
                self.n = 0          # the table has fewer events than the bot thought: read it again from the start
            return False
        i = 0
        while i < len(data):
            h = fields_of(data[i])
            i += 1
            if h[0] != "EVENT" or len(h) < 4:
                continue
            kind = h[3]
            if kind in ("BOARD", "RULES", "TURN") and len(h) > 4 and h[-1].isdigit():
                body = data[i:i + int(h[-1])]
                i += int(h[-1])
                if kind == "BOARD":
                    self.board = View(body, self.key or "", self.geometry, int(h[2]) if h[2].isdigit() else 0)
                elif kind == "RULES":
                    self.geometry = [fields_of(l) for l in body]
        if len(f) > 1 and f[1].isdigit():
            self.n = int(f[1])
        if self.board is not None:
            self.board.seq = self.n
        return True

    async def read(self, kinds, wait=None):
        """EVENTS from the bot's own n -> (the lines, whether the core answered OK)."""
        fields = ["EVENTS", self.tid, self.n, "kinds=" + kinds, "flags=M"]
        if wait:
            fields.append("wait=%d" % wait)
        data, final = await self.req(*fields)
        return data, self.absorb(data, final)

    async def view(self):
        """The view of the newest BOARD, or None when the core does not show this table to the bot."""
        if self.gone:
            return None
        if self.key is None:
            await self.find_key()
        data, ok = await self.read("RULES,BOARD")
        if not ok:
            return None
        if self.board is None:      # no BOARD yet: the game has not started
            return View([["S", WAITING]], self.key or "", self.geometry, self.n)
        return self.board

    async def move(self, text):
        return words((await self.req("MOVE", self.tid, *text.split()))[1])

    async def check(self, text):
        return words((await self.req("CHECK", self.tid, *text.split()))[1])

    async def end(self):
        return words((await self.req("END", self.tid))[1])

    async def undo(self):
        return words((await self.req("UNDO", self.tid))[1])

    async def wait(self, seq, secs=None, kinds="BOARD"):
        """Until a new BOARD comes (or one of the other kinds), at most secs. seq is the number the caller
        saw; the read goes on from the bot's own n. -> the EVENT lines."""
        secs = secs or self.wait_secs
        before, began = self.n, time.monotonic()
        data, ok = await self.read(kinds, wait=secs)
        if ok and self.n == before and not data and time.monotonic() - began < secs / 2:
            self.gone = True        # a table that is there holds the request until something happens
        return data

    async def chat(self, text):
        return words((await self.req("CHAT", self.tid, text))[1])

    async def leave(self):
        return words((await self.req("LEAVE", self.tid))[1])

    async def bots_only(self):
        """True when everyone seated at this (open) table is a bot: the people have left."""
        data, final = await self.req("LIST", "table=%s" % self.tid)
        for line in data:
            f = fields_of(line)
            if len(f) >= 7 and f[0] == "TABLE" and f[1] == self.tid:
                names = f[6].split(",")
                bots = next((x[4:].split(",") for x in f[7:] if x.startswith("bot=")), [])
                return all(n == "-" or str(i) in bots for i, n in enumerate(names))
        return False


class LocalGame:
    """A game run by its plugin in this process, the way the core runs it (tests, and trying a strategy
    against another without a server). table(seat) is a seat's Table."""

    def __init__(self, game, rules, players, seed, options=None):
        from .rules import plugin
        self.m = plugin(game)
        info = self.m.op_info({})
        self.key = "%s/%d" % (info["type"], info["ver"])
        self.rules = rules
        r = self.m.op_new({"rules": rules, "players": players, "options": options or {}, "seed": seed})
        if "error" in r:
            raise ValueError(r["error"])
        self.state, self.events, self.result = r["state"], list(r.get("events", [])), r.get("end")
        self.players = players

    def table(self, seat, rng=None):
        return LocalTable(self, seat, rng)

    def apply(self, seat, toks, check):
        r = self.m.op_apply({"rules": self.rules, "state": self.state, "seat": seat, "move": toks, "check": check})
        if "error" in r:
            return "ERROR ILLEGAL %s" % r["error"]
        if check:
            return ("OK %s" % r.get("info", "")).rstrip()
        self.state = r["state"]
        self.events += r.get("events", [])
        if "end" in r:
            self.result = r["end"]
        return ("OK %s" % (r.get("staged") or "")).rstrip()


class LocalTable:
    def __init__(self, game, seat, rng=None):
        self.g, self.seat, self.tid = game, seat, "local"
        self.rng = rng or random.Random(seat)
        self.requests = 0

    async def view(self):
        g = self.g
        r = g.m.op_view({"rules": g.rules, "state": g.state, "seat": self.seat})
        lines = [fields_of(l) for l in r.get("wire", [])]
        status = r.get("status", "")
        if g.result and "Game over" not in status:
            status = "Game over: " + " ".join(g.result)
        lines.append(["S", status])
        if not g.result:
            mv = g.m.op_moves({"rules": g.rules, "state": g.state, "seat": self.seat})
            lines += [["M"] + fields_of(x) if isinstance(x, list) else ["M", x] for x in mv.get("moves", [])]
        return View(lines, g.key, r.get("geometry", []), len(g.events))

    async def move(self, text):
        self.requests += 1
        if self.g.result:
            return "ERROR NOGAME the game is not running"
        return self.g.apply(self.seat, text.split(), False)

    async def check(self, text):
        self.requests += 1
        return self.g.apply(self.seat, text.split(), True)

    async def end(self):
        return await self.move("!end")

    async def undo(self):
        return await self.move("!undo")

    async def wait(self, seq, secs=None, kinds=None):
        return []

    async def chat(self, text):
        return "OK"

    async def leave(self):
        return "OK"

    async def bots_only(self):
        return False


# ---- the loop -------------------------------------------------------------------------------------

async def take_turn(module, table, v, style):
    """One turn with the strategy, or the random one (style "random")."""
    if style == "random":
        await module.random_turn(table, v)
    else:
        await module.smart(table, v)


async def run(table, think=(0.5, 2.0), style="smart", log=print):
    """Play the table to its end. Returns why it stopped: "over" (the game ended), "gone" (the table went
    away), "left" (the people left an open table, so the bot stood up), "dropped" (this seat left a game
    the others play on). think: the pause before each turn, (least, most) seconds."""
    last, stuck, mine = None, 0, False
    module = None
    while True:
        v = await table.view()
        if v is None:
            return "gone"
        if v.over:
            return "over"
        if v.waiting or v.turn is None:
            if await table.bots_only():
                await table.leave()
                return "left"
            await table.wait(v.seq, kinds=WAKE_OPEN)
            continue
        module = module or games.get(v.type)
        if module is None:
            log("bot: no strategy for %s; leaving table %s" % (v.type, table.tid))
            return "gone"
        if module.dropped(v, table.seat):
            return "dropped"
        if not module.my_turn(v, table.seat):
            mine = False
            await table.wait(v.seq)
            continue
        key = v.key()
        stuck = stuck + 1 if key == last else 0
        last = key
        if stuck >= 6:                  # nothing it tries is taken: let the clock decide, without spinning
            await table.wait(v.seq, 10)
            stuck = 3
            continue
        if not mine and think and think[1] > 0:
            await asyncio.sleep(table.rng.uniform(*think))
        mine = True
        try:
            await take_turn(module, table, v, "random" if stuck >= 2 else style)
        except (OSError, asyncio.TimeoutError, ConnectionError):
            raise
        except Exception:
            log("bot: %s at table %s failed:\n%s" % (v.type, table.tid, traceback.format_exc(limit=4)))
