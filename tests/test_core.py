"""Plugin and core tests: python3 -m unittest discover -s tests"""
import os
import signal
import sys
import time
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "plugins", "reversi"))
import plugin as rv  # noqa: E402
import procs  # noqa: E402
from procs import free_port  # noqa: E402,F401  (the tests import it from here)
from speed import slow  # noqa: E402
from wireclient import Client  # noqa: E402,F401  (other tests import it from here)


def new(n=8):
    return rv.op_new({"players": 2, "options": {"size": str(n)}})["state"]


class ReversiRules(unittest.TestCase):
    def test_opening_moves(self):
        m = rv.op_moves({"state": new(), "seat": 0})["moves"]
        self.assertEqual(sorted(m), [["c4"], ["d3"], ["e6"], ["f5"]])
        self.assertEqual(rv.op_moves({"state": new(), "seat": 1})["moves"], [])

    def test_first_move_flips(self):
        r = rv.op_apply({"state": new(), "seat": 0, "move": ["d3"]})
        self.assertEqual(r["events"][0], ["PUT", "0", "d3", "FLP", "d4"])
        self.assertEqual(r["events"][1], ["NEXT", "1"])
        self.assertEqual(rv.counts(r["state"]), (4, 1))

    def test_rejects(self):
        st = new()
        self.assertIn("error", rv.op_apply({"state": st, "seat": 1, "move": ["d3"]}))
        self.assertIn("error", rv.op_apply({"state": st, "seat": 0, "move": ["a1"]}))
        self.assertIn("error", rv.op_apply({"state": st, "seat": 0, "move": ["z9"]}))
        self.assertIn("error", rv.op_apply({"state": st, "seat": 0, "move": ["d3", "d4"]}))

    def test_sizes(self):
        self.assertIn("error", rv.op_new({"players": 2, "options": {"size": "7"}}))
        self.assertEqual(rv.counts(new(4)), (2, 2))

    def test_full_random_games_terminate(self):
        import random
        for seed in range(30):
            rnd = random.Random(seed)
            st, seat, plies = new(), 0, 0
            while not st["over"]:
                mv = rv.op_moves({"state": st, "seat": st["turn"]})["moves"]
                r = rv.op_apply({"state": st, "seat": st["turn"], "move": rnd.choice(mv)})
                st = r["state"]
                plies += 1
                self.assertLess(plies, 70)
            self.assertIn("end", r)


class PluginShape(unittest.TestCase):
    """What the core reads from the plugin: lists of strings, no TAB, a NEXT event, a pure view."""

    def lines(self, lines):
        for line in lines:
            self.assertIsInstance(line, list)
            for f in line:
                self.assertIsInstance(f, str)
                self.assertNotIn("\t", f)

    def events(self, events):
        self.lines(events)
        for e in events:
            self.assertTrue(e[0].isascii() and e[0].isalnum(), e)
            self.assertNotIn(e[0], ("RULES", "BOARD", "TURN"))

    def views(self, st):
        for seat in (0, 1, -1):
            v = rv.op_view({"state": st, "seat": seat})
            self.lines(v["wire"])
            self.lines(v["geometry"])
            self.assertEqual(v, rv.op_view({"state": st, "seat": seat}))

    def test_games_are_lists_of_strings(self):
        import random
        for seed in range(5):
            rnd = random.Random(seed)
            r = rv.op_new({"players": 2, "options": {}, "seed": seed})
            self.events(r["events"])
            self.assertEqual(r["events"], [["NEXT", "0"]])
            st = r["state"]
            self.views(st)
            while not st["over"]:
                mv = rv.op_moves({"state": st, "seat": st["turn"]})["moves"]
                self.lines(mv)
                r = rv.op_apply({"state": st, "seat": st["turn"], "move": rnd.choice(mv)})
                self.events(r["events"])
                st = r["state"]
                self.views(st)
                if st["over"]:
                    self.assertIsInstance(r["end"], list)
                    self.assertTrue(all(isinstance(f, str) for f in r["end"]))
                else:
                    self.assertIn("NEXT", [e[0] for e in r["events"]])
            self.assertEqual(rv.op_view({"state": st, "seat": 0})["wire"][-1], ["W", "-1"])


def make_keys(*names, role="frontend"):
    """A temporary frontend key directory with a key for each name."""
    import atexit
    import shutil
    import tempfile
    sys.path.insert(0, ROOT)
    from parlord import frontends
    d = tempfile.mkdtemp(prefix="pnkeys")
    atexit.register(shutil.rmtree, d, True)
    for n in names:
        frontends.write_key(d, n, role)
    return d


def stack_args(core, fe, keys):
    """parlord's arguments for a core with a frontend channel."""
    return ["parlord", "--port", str(core), "--frontend-port", str(fe), "--keys", keys,
            "--rate", "1000", "--burst", "1000"]


def adapter_args(module, port, fe, keys, name):
    return [module, "--port", str(port), "--core", "127.0.0.1:%d" % fe, "--key", os.path.join(keys, name + ".key")]


def board(lines):
    """The body of the newest BOARD of a reply, or None when the reply has none."""
    body = None
    for i, l in enumerate(lines):
        f = l.split("\t")
        if f[0] == "EVENT" and len(f) == 5 and f[3] == "BOARD":
            body = lines[i + 1:i + 1 + int(f[4])]
    return body


def events(lines):
    """The events of a reply as [seq, kind, fields...] (placeholders and body lines left out)."""
    out = []
    for l in lines:
        f = l.split("\t")
        if f[0] == "EVENT" and len(f) >= 4 and f[3] != "-":
            out.append(f[2:])
    return out


def kinds(lines):
    """The kind and fields of each event of a reply, joined with a space for a short comparison."""
    return [" ".join(e[1:]) for e in events(lines)]


async def moves_of(client, table, since=0):
    """The moves a seated client may play now, from the newest BOARD of its view."""
    out = await client.req("EVENTS", table, since, "kinds=BOARD", "flags=M")
    return [l.split("\t")[1:] for l in (board(out) or []) if l.split("\t")[0] == "M"]


class Integration(unittest.IsolatedAsyncioTestCase):
    extra = ["--rate", "1000", "--burst", "1000", "--auth", "none"]      # sign-in is tested in test_auth

    async def asyncSetUp(self):
        self.port = free_port()
        self.proc = procs.spawn("parlord", "--port", self.port, *self.extra, stderr=None)
        self.addCleanup(procs.stop, self.proc)

    async def test_game_to_the_end(self):
        a = await Client.connect(self.port)
        b = await Client.connect(self.port)
        self.assertTrue(a.greeting.startswith("PARLORNET/1\t"))
        self.assertEqual((await a.req("EVENTS", "1", "0"))[0].split("\t")[:2], ["ERROR", "NOHELO"])  # before signing in
        self.assertIn("\t".join(("GAME", "reversi/1", "standard", "Reversi", "2", "2")), await a.req("GAMES"))
        ra = (await a.req("SIGNIN", "alice"))
        self.assertEqual(ra[0].split("\t")[:2], ["ERROR", "NOPLAYER"])         # sign-in none: a new name signs up
        self.assertEqual(await a.req("REGISTER", "alice"), ["OK\t-"])
        self.assertEqual(await b.signin("bob"), ["OK\t-"])
        self.assertEqual((await a.req("SIGNIN", "alice"))[0].split("\t")[:2], ["ERROR", "STATE"])
        c = await Client.connect(self.port)
        self.assertEqual(await c.req("SIGNIN", "alice"), ["OK\t-"])      # public port: no session id
        self.assertEqual(await a.req("NEW", "reversi", "standard"), ["OK\t1"])
        self.assertEqual((await a.req("JOIN", "1", "7"))[0].split("\t")[:2], ["ERROR", "SYNTAX"])
        self.assertEqual(await a.req("JOIN", "1", "0"), ["OK\t0"])
        lst = await b.req("LIST")
        self.assertIn("\t".join(("TABLE", "1", "reversi/1", "standard", "1/2", "open", "alice,-", "turn=86400")), lst)
        self.assertEqual(await b.req("JOIN", "1"), ["OK\t1"])
        out = await a.req("EVENTS", "1", "0", "flags=M")
        self.assertEqual(kinds(out), ["RULES 1", "JOIN 0 alice", "JOIN 1 bob", "START", "NEXT 0", "BOARD 16"])
        body = board(out)
        self.assertIn("R\t4\t...10...", body)
        self.assertIn("M\td3", body)
        self.assertIn("S\tYour move", body)
        self.assertEqual((await b.req("MOVE", "1", "d3"))[0].split("\t")[:2], ["ERROR", "ILLEGAL"])  # not bob's turn
        ended = False
        for _ in range(80):
            played = False
            for cl in (a, b):
                mv = await moves_of(cl, "1")
                if not mv:
                    continue
                r = await cl.req("MOVE", "1", *mv[0])
                self.assertEqual(r[-1].split("\t")[0], "OK", r)
                played = True
                for l in await cl.req("EVENTS", "1", "0", "kinds=END"):
                    f = l.split("\t")
                    if f[0] == "EVENT" and f[3] == "END":
                        self.assertRegex(" ".join(f[4:]), r"^(win [01] \d+-\d+|draw \d+-\d+)")
                        ended = True
                break
            if ended or not played:
                break
        self.assertTrue(ended)
        end = await a.req("EVENTS", "1", "0", "kinds=END")
        self.assertTrue(any(f[1] == "END" for f in events(end)))
        self.assertEqual((await b.req("MOVE", "1", "d3"))[0].split("\t")[:2], ["ERROR", "NOGAME"])

    async def test_limits_and_errors(self):
        a = await Client.connect(self.port)
        await a.signin("zed")
        self.assertEqual((await a.req("FROB"))[0].split("\t")[:2], ["ERROR", "UNKNOWN"])
        self.assertEqual((await a.req("EVENTS", "99", "0"))[0].split("\t")[:2], ["ERROR", "NOTABLE"])
        self.assertEqual((await (await Client.connect(self.port)).req("SESSION", "A" * 22))[0].split("\t")[:2],
                         ["ERROR", "NOTFRONTEND"])
        self.assertEqual((await a.req("NEW", "chess", "standard"))[0].split("\t")[:2], ["ERROR", "NOGAME"])
        self.assertEqual((await a.req("NEW", "reversi", "standard", "size=7"))[0].split("\t")[:2], ["ERROR", "BADOPT"])
        self.assertEqual((await a.req("NEW", "reversi", "standard", "players=3"))[0].split("\t")[:2],
                         ["ERROR", "BADOPT"])                                       # reversi is 2 to 2
        a.w.write(b"X" * 200 + b"\r\n")
        self.assertEqual((await a.line()).split("\t")[:2], ["ERROR", "TOOLONG"])

    async def test_private_tables_and_invitations(self):
        a, b, c = [await Client.connect(self.port) for _ in range(3)]
        for cl, name in ((a, "amy"), (b, "bo"), (c, "cy")):
            await cl.signin(name)

        async def code(cl, *fields):
            return (await cl.req(*fields))[0].split("\t")[:2]
        self.assertEqual(await code(a, "NEW", "reversi", "standard", "vis=secret"), ["ERROR", "BADOPT"])
        self.assertEqual(await a.req("NEW", "reversi", "standard", "vis=private"), ["OK\t1"])
        self.assertEqual(await code(a, "INVITE", "1", "bo"), ["ERROR", "NOTSEATED"])     # invite from a seat
        self.assertEqual(await a.req("JOIN", "1"), ["OK\t0"])
        # outsiders do not see a private table, cannot sit or watch
        self.assertEqual([l.split("\t")[0] for l in await b.req("LIST")], ["TAG", "OK"])
        self.assertEqual(await code(b, "JOIN", "1"), ["ERROR", "PRIVATE"])
        self.assertEqual(await code(b, "WATCH", "1"), ["ERROR", "PRIVATE"])
        lst = await a.req("LIST")
        self.assertEqual(lst[0], "\t".join(("TABLE", "1", "reversi/1", "standard", "1/2", "open", "amy,-", "turn=86400",
                                            "vis=private")))
        self.assertEqual([l.split("\t")[0] for l in await b.req("INVITATIONS")], ["TAG", "OK"])
        # errors
        self.assertEqual(await code(a, "INVITE", "1"), ["ERROR", "SYNTAX"])
        self.assertEqual(await code(a, "INVITE", "1", "bo", "2"), ["ERROR", "SYNTAX"])
        self.assertEqual(await code(a, "INVITE", "1", "nobody"), ["ERROR", "NOPLAYER"])
        self.assertEqual(await code(a, "INVITE", "1", "amy"), ["ERROR", "STATE"])
        self.assertEqual(await code(a, "INVITE", "1", "bo", "0"), ["ERROR", "TAKEN"])
        self.assertEqual(await code(a, "INVITE", "9", "bo"), ["ERROR", "NOTABLE"])
        self.assertEqual(await code(a, "UNINVITE", "1", "cy"), ["ERROR", "NOINVITE"])
        # invite, see it, withdraw, invite again
        self.assertEqual(await a.req("INVITE", "1", "BO"), ["OK"])
        inv = "\t".join(("INVITATION", "1", "reversi/1", "standard", "amy", "open"))
        self.assertEqual([l for l in await b.req("INVITATIONS") if l.startswith("INVITATION")], [inv])
        self.assertEqual((await b.req("LIST"))[0], "\t".join(("TABLE", "1", "reversi/1", "standard", "1/2", "open",
                                                              "amy,-", "turn=86400", "vis=private")))
        self.assertEqual([l.split("\t")[0] for l in await c.req("LIST")], ["TAG", "OK"])
        self.assertEqual(await code(c, "UNINVITE", "1", "bo"), ["ERROR", "NOTSEATED"])   # only seated players withdraw
        self.assertEqual(await a.req("UNINVITE", "1", "bo"), ["OK"])
        self.assertEqual([l.split("\t")[0] for l in await b.req("INVITATIONS")], ["TAG", "OK"])
        self.assertEqual(await code(b, "JOIN", "1"), ["ERROR", "PRIVATE"])
        self.assertEqual(await a.req("INVITE", "1", "bo", "1"), ["OK"])
        self.assertEqual(await a.req("INVITE", "1", "cy"), ["OK"])
        self.assertEqual([l for l in await b.req("INVITATIONS") if l.startswith("INVITATION")], [inv + "\tseat=1"])
        self.assertEqual(await code(c, "JOIN", "1"), ["ERROR", "TAKEN"])            # the only free seat is held for bo
        self.assertEqual(await c.req("UNINVITE", "1", "cy"), ["OK"])                 # cy declines
        self.assertEqual([l.split("\t")[0] for l in await c.req("LIST")], ["TAG", "OK"])
        self.assertEqual(kinds(await a.req("EVENTS", "1", "0")),
                         ["RULES 1", "JOIN 0 amy", "INVITE - bo", "UNINVITE - bo withdrawn", "INVITE 1 bo",
                          "INVITE - cy", "UNINVITE - cy declined"])
        self.assertEqual(await b.req("JOIN", "1"), ["OK\t1"])                        # used up
        self.assertEqual([l.split("\t")[0] for l in await b.req("INVITATIONS")], ["TAG", "OK"])
        self.assertEqual(await code(a, "INVITE", "1", "cy"), ["ERROR", "CLOSED"])    # the game has started

    async def test_public_table_held_seats(self):
        a, b, c = [await Client.connect(self.port) for _ in range(3)]
        for cl, name in ((a, "ida"), (b, "jo"), (c, "kim")):
            await cl.signin(name)

        async def code(cl, *fields):
            return (await cl.req(*fields))[0].split("\t")[:2]
        await a.req("NEW", "reversi", "standard")
        self.assertEqual(await a.req("JOIN", "1", "1"), ["OK\t1"])
        self.assertEqual(await a.req("INVITE", "1", "jo", "0"), ["OK"])
        lst = await c.req("LIST")
        self.assertEqual(lst[0], "\t".join(("TABLE", "1", "reversi/1", "standard", "1/2", "open", "-,ida",
                                            "turn=86400")))                      # public: no vis field
        self.assertEqual(await c.req("WATCH", "1"), ["OK"])
        self.assertEqual(await code(c, "JOIN", "1"), ["ERROR", "TAKEN"])
        self.assertEqual(await code(c, "JOIN", "1", "0"), ["ERROR", "TAKEN"])
        self.assertEqual(await a.req("INVITE", "1", "kim"), ["OK"])                 # no seat held for kim
        self.assertEqual(await code(c, "JOIN", "1"), ["ERROR", "TAKEN"])            # still only seat 0, held for jo
        self.assertEqual(await b.req("JOIN", "1"), ["OK\t0"])                        # jo gets the held seat
        got = kinds(await a.req("EVENTS", "1", "0"))
        self.assertEqual(got[:6], ["RULES 1", "JOIN 1 ida", "INVITE 0 jo", "INVITE - kim", "JOIN 0 jo",
                                   "UNINVITE - kim started"])
        self.assertEqual(got[6], "START")
        self.assertEqual([l.split("\t")[0] for l in await c.req("INVITATIONS")], ["TAG", "OK"])


class Persistence(unittest.IsolatedAsyncioTestCase):
    def start(self):
        self.port = free_port()
        self.proc = procs.spawn("parlord", "--port", self.port, "--db", self.db, "--rate", "1000", "--burst", "1000",
                                "--turn-min", "1", "--sweep", "0.5", "--frontend-port", "0", "--auth", "none",
                                stderr=None)
        self.addCleanup(procs.stop, self.proc)

    def stop(self):
        procs.stop(self.proc, signal.SIGTERM)

    async def asyncSetUp(self):
        import tempfile
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.db = os.path.join(self.dir.name, "parlord.db")
        self.start()

    async def test_leave_keeps_game_restart_keeps_everything(self):
        a, b = await Client.connect(self.port), await Client.connect(self.port)
        await a.signin("ann")
        await b.signin("ben")
        await a.req("NEW", "reversi", "standard", "turn=1h")
        await a.req("JOIN", "1")
        await b.req("JOIN", "1")
        await a.req("MOVE", "1", "d3")
        self.assertEqual(await b.req("LEAVE", "1"), ["OK"])      # leaving does not resign
        lst = await a.req("LIST")
        self.assertIn("playing\tann,ben\tturn=3600", lst[0])
        self.stop()
        self.start()                                            # restart: all comes back from SQLite
        a, b = await Client.connect(self.port), await Client.connect(self.port)
        self.assertEqual(await a.req("SIGNIN", "ann"), ["OK\t-"])
        self.assertEqual(await b.req("SIGNIN", "ben"), ["OK\t-"])
        out = await b.req("EVENTS", "1", "0", "flags=MC")
        v = board(out)
        self.assertIn("R\t3\t...0....", v)
        self.assertTrue(any(l.startswith("CLK\t1\t") and l.endswith("\t3600") for l in v), v)
        self.assertIn("M\tc3", v)
        self.assertTrue(any(e[1] == "PUT" and e[2:5] == ["0", "d3", "FLP"] for e in events(out)), out)
        r = await b.req("MOVE", "1", "c3")
        self.assertEqual(r[-1], "OK", r)
        self.assertEqual(await a.req("NEW", "reversi", "standard"), ["OK\t2"])   # ids continue
        r = await b.req("RESIGN", "1", "@0/END")
        self.assertTrue(any(l.split("\t")[3:5] == ["END", "resign"] for l in r if l.startswith("EVENT")), r)
        self.assertEqual((await b.req("RESIGN", "1"))[0].split("\t")[:2], ["ERROR", "NOGAME"])

    async def test_invitations_survive_restart(self):
        a, b, c = [await Client.connect(self.port) for _ in range(3)]
        for cl, name in ((a, "lou"), (b, "mae"), (c, "ned")):
            await cl.signin(name)
        await a.req("NEW", "reversi", "standard", "vis=private")
        await a.req("JOIN", "1")
        await a.req("INVITE", "1", "mae", "1")
        await a.req("NEW", "reversi", "standard")
        await a.req("JOIN", "2", "1")
        await a.req("INVITE", "2", "ned", "0")
        self.stop()
        self.start()
        a, b, c = [await Client.connect(self.port) for _ in range(3)]
        for cl, name in ((a, "lou"), (b, "mae"), (c, "ned")):
            self.assertEqual(await cl.req("SIGNIN", name), ["OK\t-"])

        async def invs(cl):
            return [l for l in await cl.req("INVITATIONS") if l.startswith("INVITATION")]
        self.assertEqual(await invs(b), ["\t".join(("INVITATION", "1", "reversi/1", "standard", "lou", "open", "seat=1"))])
        self.assertEqual(await invs(c), ["\t".join(("INVITATION", "2", "reversi/1", "standard", "lou", "open", "seat=0"))])
        self.assertEqual([l[:7] for l in await c.req("LIST")], ["TABLE\t2", "TAG\t1", "OK"])   # private table 1 still hidden
        self.assertEqual((await c.req("JOIN", "1"))[0].split("\t")[:2], ["ERROR", "PRIVATE"])
        self.assertEqual((await b.req("JOIN", "2"))[0].split("\t")[:2], ["ERROR", "TAKEN"])  # seat 0 is still held for ned
        self.assertEqual(await b.req("JOIN", "1"), ["OK\t1"])
        self.assertEqual(await c.req("JOIN", "2"), ["OK\t0"])
        self.assertEqual(await invs(b), [])
        self.stop()
        self.start()
        c = await Client.connect(self.port)
        await c.req("SIGNIN", "ned")
        self.assertEqual(await invs(c), [])                   # used up, also after a restart

    @slow
    async def test_turn_timer_forfeits(self):
        a, b = await Client.connect(self.port), await Client.connect(self.port)
        await a.signin("cat")
        await b.signin("dan")
        self.assertEqual((await a.req("NEW", "reversi", "standard", "turn=soon"))[0].split("\t")[:2], ["ERROR", "BADOPT"])
        await a.req("NEW", "reversi", "standard", "turn=2s")
        await a.req("JOIN", "1")
        await b.req("JOIN", "1")
        r = await a.req("EVENTS", "1", "0", "wait=1")
        r = await a.req("EVENTS", "1", r[-1].split("\t")[1], "wait=6")
        self.assertTrue(any("END\ttimeout\t0" in l for l in r), r)

    async def events(self, c, tid, since=0, secs=0):
        """The events of a table after since (waiting up to secs for something new) -> (list, seq)."""
        r = await c.req("EVENTS", tid, since, *(["wait=%d" % secs] if secs else []))
        return kinds(r), int(r[-1].split("\t")[1])

    async def three_seats(self, names, turn):
        cs = [await Client.connect(self.port) for _ in names]
        for c, n in zip(cs, names):
            await c.signin(n)
        self.assertEqual(await cs[0].req("NEW", "rummytile", "standard", "players=3", "turn=%s" % turn), ["OK\t1"])
        for i, c in enumerate(cs):
            self.assertEqual(await c.req("JOIN", "1"), ["OK\t%d" % i])
        return cs

    async def test_one_of_three_resigns_and_the_others_play_on(self):
        """A seat leaving a game of three (flag drop): GONE, the table keeps running; with two seats left,
        a resignation ends the table as before. Who has left survives a restart."""
        a, b, c = await self.three_seats(["ova", "pim", "quin"], "1h")
        r = await b.req("RESIGN", "1")
        self.assertEqual(r[-1], "OK")
        evs, seq = await self.events(a, 1)
        self.assertIn("GONE 1 resign", evs)
        self.assertFalse(any(e.startswith("END") for e in evs), evs)
        self.assertIn("\tplaying\tova,pim,quin\t", (await a.req("LIST"))[0])
        self.assertEqual((await b.req("RESIGN", "1"))[0].split("\t")[:2], ["ERROR", "STATE"])     # already gone
        self.assertEqual((await b.req("MOVE", "1", "reset"))[0].split("\t")[:2], ["ERROR", "STATE"])
        self.assertEqual((await a.req("END", "1"))[-1], "OK")             # ova draws; the turn skips pim
        evs, seq = await self.events(a, 1, seq)
        self.assertIn("NEXT 2", evs)
        self.stop()
        self.start()                                                   # the gone seat is kept
        c = await Client.connect(self.port)
        await c.req("SIGNIN", "quin")
        r = await c.req("RESIGN", "1", "@0/END")
        self.assertTrue(any(l.endswith("\tEND\tresign\t2") for l in r), r)
        self.assertEqual((await c.req("RESIGN", "1"))[0].split("\t")[:2], ["ERROR", "NOGAME"])

    @slow
    async def test_one_of_three_times_out_and_the_others_play_on(self):
        a, b, c = await self.three_seats(["rae", "sol", "tam"], "2s")
        evs, seq = await self.events(a, 1)
        got = list(evs)
        while not any(e.startswith("GONE") for e in got):
            evs, seq = await self.events(a, 1, seq, 6)
            self.assertTrue(evs, got)
            got += evs
        self.assertIn("GONE 0 timeout", got)
        self.assertIn("NEXT 1", got[got.index("GONE 0 timeout"):])
        self.assertFalse(any(e.startswith("END") for e in got), got)
        while not any(e.startswith("END") for e in got):               # two left: a timeout ends the table
            evs, seq = await self.events(a, 1, seq, 6)
            self.assertTrue(evs, got)
            got += evs
        self.assertIn("END timeout 1", got)

    async def test_two_seats_resign_ends_the_table(self):
        a, b = await Client.connect(self.port), await Client.connect(self.port)
        await a.signin("uma")
        await b.signin("vic")
        await a.req("NEW", "rummytile", "standard")
        await a.req("JOIN", "1")
        await b.req("JOIN", "1")
        r = await b.req("RESIGN", "1", "@0")
        self.assertTrue(any(l.endswith("\tEND\tresign\t1") for l in r), r)
        self.assertFalse(any("\tGONE\t" in l for l in r), r)


class OkLine(unittest.TestCase):
    def test_ok_has_no_trailing_space(self):
        from parlord.core import ok
        self.assertEqual(ok(), "OK")
        self.assertEqual(ok(""), "OK")               # MOVE with no staged state, CHECK with no info
        self.assertEqual(ok("more"), "OK\tmore")
        self.assertEqual(ok(0), "OK\t0")


class RateLimit(Integration):
    extra = ["--rate", "5", "--burst", "10"]

    async def test_rate(self):
        a = await Client.connect(self.port)
        await a.signin("fast")
        seen = [(await a.req("GAMES"))[-1] for _ in range(30)]
        self.assertTrue(any(x.startswith("ERROR\tRATE") for x in seen))

    test_game_to_the_end = None
    test_limits_and_errors = None
    test_private_tables_and_invitations = None
    test_public_table_held_seats = None


if __name__ == "__main__":
    unittest.main()
