"""The bot player (docs/bot.md): its accounts in the core (nobody signs in as a bot; the bot's key signs in as
nothing else), its strategies against a random player (by the plugins in this process: fast and seeded), and
the bot itself as a process against a real server: a whole game of every game, several bots at one table,
invitations from the native protocol, the web and telnet, leaving, the turn clock, and its memory.

    cd tests && python3 -m unittest -q test_bot
"""
import asyncio
import os
import random
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from urllib.parse import urlencode

import procs
from rig import Writer
from test_adapters import Browser, Client
from test_core import ROOT, adapter_args, free_port, make_keys, stack_args
from wireclient import Client as Wire

sys.path.insert(0, ROOT)
from adapters import botflag  # noqa: E402
from adapters.common import parse_tables  # noqa: E402
from bot import games, play, service  # noqa: E402
from bot.games import gridwords  # noqa: E402
from parlord import bots, wire  # noqa: E402
from parlord.core import Server, Session  # noqa: E402
from speed import slow  # noqa: E402

GAMES = [("reversi", "standard"), ("backgammon", "standard"), ("checkers", "american"), ("fiveinarow", "freestyle"),
         ("dotsandboxes", "standard"), ("mancala", "kalah"), ("navalcombat", "classic"), ("gridwords", "standard"),
         ("cannonfire", "classic"), ("rummytile", "standard")]

# The most resident memory the bot may hold when test_memory looks, after the games of the earlier tests in the class
# (ten at once, Grid Words among them). The bot holds 29-36 MB in python:3.13-slim on Linux (docs/bot.md). On a Mac,
# ps counts more shared pages, and the bot sits steady at 43-45 MB. The limit is 50 so that a Mac is not at the edge,
# and it still catches a leak of a few MB.
MEMORY_MB = 50


# ---- the accounts ------------------------------------------------------------------------------

def server(method, signup=None, db=":memory:"):
    srv = Server(os.path.join(ROOT, "plugins"), "test", db, method, None, signup)
    srv.settings["email.transport"] = "log"
    return srv


def public():
    return Session(Writer())


def frontend(name="web"):
    return Session(Writer(), frontend=name, fingerprint="f")


async def say(srv, conn, *fields):
    """The final line of the reply to a request, as its fields joined with a space."""
    return " ".join((await srv.dispatch(conn, wire.join(*fields)))[-1].split("\t"))


class Accounts(unittest.TestCase):
    """parlord/bots.py, through the core's request dispatch."""

    def server(self, *args, **kw):
        srv = server(*args, **kw)
        self.addCleanup(srv.store.db.close)
        return srv

    def test_nobody_signs_in_as_a_bot(self):
        for method, signup in (("none", None), ("password", None), ("password", "email")):
            srv = self.server(method, signup)
            asyncio.run(say(srv, frontend("bot"), "SIGNIN", "bot"))      # the account exists, flagged
            for conn in (public(), frontend("web"), frontend("telnet")):
                for fields in (("SIGNIN", "bot"), ("REGISTER", "bot"), ("SIGNIN", "Bot1"), ("SIGNIN", "BOT3"),
                               ("REGISTER", "bot2"), ("SIGNIN", "bot", "password=12345678")):
                    r = asyncio.run(say(srv, conn, *fields))
                    self.assertTrue(r.startswith("ERROR RESERVED"), (method, fields, r))
            self.assertTrue(bots.is_bot(srv.players["bot"]))
            self.assertIsNone(srv.players.get("bot1"))              # nothing made by a refused sign-in

    def test_the_bot_key_signs_in_with_the_name_alone_and_only_as_a_bot(self):
        for method, signup in (("none", None), ("password", None), ("password", "email")):
            srv = self.server(method, signup)
            conn = frontend("bot")
            r = asyncio.run(say(srv, conn, "SIGNIN", "bot1"))
            self.assertRegex(r, r"^OK [A-Za-z0-9_-]{22}$", method)   # a session, no question asked
            self.assertTrue(bots.is_bot(srv.players["bot1"]))
            self.assertEqual(srv.players["bot1"].cred, "")           # no credential is kept for it
            for name in ("alice", "new", "bots", "bot4"):
                r = asyncio.run(say(srv, frontend("bot"), "SIGNIN", name))
                self.assertTrue(r.startswith("ERROR RESERVED"), (method, name, r))
            self.assertNotIn("alice", srv.players)

    def test_a_suspended_bot_stays_out(self):
        srv = self.server("none")
        asyncio.run(say(srv, frontend("bot"), "SIGNIN", "bot"))
        srv.suspend_player("bot")
        self.assertTrue(asyncio.run(say(srv, frontend("bot"), "SIGNIN", "bot")).startswith("ERROR SUSPENDED"))

    def test_a_person_who_had_the_name_keeps_it(self):
        srv = self.server("none")
        srv.accounts.player("bot2", create=True)        # an account from before the names were reserved
        self.assertTrue(asyncio.run(say(srv, public(), "SIGNIN", "bot2")).startswith("OK"))
        self.assertTrue(asyncio.run(say(srv, frontend("bot"), "SIGNIN", "bot2")).startswith("ERROR RESERVED"))
        self.assertFalse(bots.is_bot(srv.players["bot2"]))

    def test_the_flag_is_kept(self):
        d = tempfile.mkdtemp(prefix="pnbot")
        try:
            db = os.path.join(d, "p.db")
            srv = self.server("none", db=db)
            asyncio.run(say(srv, frontend("bot"), "SIGNIN", "bot3"))
            srv2 = self.server("none", db=db)
            srv2.load_state()
            self.assertTrue(bots.is_bot(srv2.players["bot3"]))
            self.assertTrue(asyncio.run(say(srv2, public(), "SIGNIN", "bot3")).startswith("ERROR RESERVED"))
        finally:
            shutil.rmtree(d, True)

    def test_frontend_helpers(self):
        lines = [wire.join("TABLE", "4", "rummytile/1", "standard", "3/4", "open", "amy,bot,-,bot1", "turn=60",
                           "bot=1,3"),
                 wire.join("TABLE", "5", "reversi/1", "standard", "1/2", "open", "bob,-", "turn=60"), "OK"]
        self.assertEqual(botflag.bot_seats(lines), {"4": {1, 3}, "5": set()})
        self.assertEqual(botflag.bot_names(lines), {"4": {"bot", "bot1"}, "5": set()})
        self.assertEqual(botflag.next_name(["amy", "Bot", "bot1"]), "bot2")
        self.assertEqual(botflag.label("bot1", {"bot1"}), "bot1 (bot)")
        self.assertEqual(botflag.label("amy", {"bot1"}), "amy")


# ---- the strategies against a random player, in this process ------------------------------------

async def local_game(game, rules, n, seed, styles):
    """A game run by its plugin with a strategy per seat ("smart" or "random") -> the END result (a list)."""
    g = play.LocalGame(game, rules, n, seed)
    tables = [g.table(s, random.Random(seed * 10 + s)) for s in range(n)]
    module = games.get(g.key)
    for _ in range(4000):
        if g.result:
            return g.result
        moved = False
        for s, t in enumerate(tables):
            v = await t.view()
            if g.result:
                return g.result
            if module.my_turn(v, s):
                key = v.key()
                await play.take_turn(module, t, v, styles[s])
                if (await t.view()).key() == key and not g.result:
                    raise AssertionError("%s: seat %d (%s) did nothing: %s" % (game, s, styles[s], v.lines))
                moved = True
        if not moved:
            raise AssertionError("%s: nobody can move" % game)
    raise AssertionError("%s: no end after 4000 rounds" % game)


@slow
class Strategies(unittest.TestCase):
    """Each game's strategy beats a random player most of the time (seeded, both seats)."""

    def setUp(self):
        self.cap = gridwords.TIME_CAP
        gridwords.TIME_CAP = 0.3

    def tearDown(self):
        gridwords.TIME_CAP = self.cap

    def test_beats_random(self):
        for game, rules in GAMES + [("mancala", "oware"), ("navalcombat", "batnav")]:
            k = 2 if game == "gridwords" else 4
            score = 0.0
            for seed in range(k):
                me = seed % 2
                styles = ["smart", "random"] if me == 0 else ["random", "smart"]
                score += play.won(asyncio.run(local_game(game, rules, 2, 100 + seed, styles)), me)
            self.assertGreaterEqual(score, k - 1, "%s %s: the bot scored %.1f of %d" % (game, rules, score, k))

    def test_bots_against_bots(self):
        """Three bots and a random player, and every seat a bot: the games end."""
        for game, rules in (("rummytile", "standard"), ("cannonfire", "classic"), ("dotsandboxes", "standard"),
                            ("gridwords", "standard")):
            end = asyncio.run(local_game(game, rules, 4, 7, ["random", "smart", "smart", "smart"]))
            self.assertIn(end[0], ("win", "draw"), game)
        for game, rules in GAMES:
            self.assertIn(asyncio.run(local_game(game, rules, 2, 3, ["smart", "smart"]))[0], ("win", "draw"), game)


# ---- the bot as a process, against a server --------------------------------------------------------

class Native:
    """A player on the public port (sign-in none), as the connection a bot table (play.NetTable) takes:
    req(*fields) -> (the lines before the final one, the final line)."""

    def __init__(self, client):
        self.c = client

    @classmethod
    async def connect(cls, port, name):
        c = await Wire.connect(port)
        out = await c.signin(name)
        assert out[-1].split("\t")[0] == "OK", out
        return cls(c)

    async def req(self, *fields, timeout=40):
        out = await self.c.req(*fields, timeout=timeout)
        return out[:-1], out[-1]

    def close(self):
        self.c.close()


def final_fields(final):
    return final.split("\t")


async def until(pred, what, timeout=20, step=0.1):
    end = time.time() + timeout
    while True:
        r = await pred()
        if r:
            return r
        if time.time() > end:
            raise AssertionError("timed out waiting for %s" % what)
        await asyncio.sleep(step)


async def table_of(c, tid):
    data, _ = await c.req("LIST", "table=%s" % tid)
    return next((t for t in parse_tables(data) if t["id"] == tid), None)


async def events(c, tid, kinds=None):
    """The events of a table the core still holds, each as its fields (EVENT, table, number, kind, ...)."""
    data, _ = await c.req(*(["EVENTS", tid, 0] + (["kinds=" + kinds] if kinds else [])))
    return [l.split("\t") for l in data if l.startswith("EVENT\t")]


async def board_lines(c, tid):
    """The lines of the newest BOARD a seat gets."""
    data, _ = await c.req("EVENTS", tid, 0, "kinds=BOARD")
    return [l.split("\t") for l in data if not l.startswith("EVENT\t")]


def start_bot(cls, core_port, extra=()):
    """The bot (python -m bot) against a core, with no pause before its turns."""
    cls.out = []
    cls.bot = procs.spawn("bot", "--core", "127.0.0.1:%d" % core_port, "--key", os.path.join(cls.keys, "bot.key"),
                          "--think", "0,0", "--pace", "0", "--poll", "0.3", "--gridwords-secs", "0.3", *extra,
                          stderr=subprocess.STDOUT, out=cls.out)
    cls.procs.append(cls.bot)


class BotServer:
    """What the tests of the bot as a process share."""

    def bot_said(self):
        """What the bot logged: nothing but sign-in news is expected (a refused move or a failure is a fault)."""
        return [l for l in self.out if l.strip() and not l.startswith("bot: signed in")]

    def run_async(self, coro, timeout=180):
        return asyncio.run(asyncio.wait_for(coro, timeout))

    async def playing(self, c, tid):
        t = await table_of(c, tid)
        return t if t and t["status"] == "playing" else None

    async def said(self, c, tid, text):
        return any(e[5:] == [text] for e in await events(c, tid, "CHAT"))

    async def seated(self, c, tid, name):
        t = await table_of(c, tid)
        return t and name in t["names"]

    async def gone(self, c, tid):
        return await table_of(c, tid) is None


@slow
class WithAServer(BotServer, unittest.TestCase):
    """A core (sign-in none) and the bot (python -m bot) with no pause before its turns."""

    @classmethod
    def setUpClass(cls):
        cls.core, cls.fe = free_port(), free_port()
        cls.keys = make_keys("bot")
        cls.procs = procs.owned(cls)
        cls.procs.append(procs.spawn("tests.matrix_core", *stack_args(cls.core, cls.fe, cls.keys)[1:],
                                     "--auth", "none", "--turn-min", "1", "--sweep", "0.3"))
        start_bot(cls, cls.fe)

    @classmethod
    def tearDownClass(cls):
        procs.stop_all(cls.procs)

    async def vs_bots(self, name, game, rules, players=2, bots_=("bot",), extra="turn=1h"):
        """A person opens a table, sits, invites the bots and plays at random to the end. -> (table id, events,
        the BOT line of a BOARD, LIST's bot= seats seen)."""
        c = await Native.connect(self.core, name)
        try:
            _, final = await c.req("NEW", game, rules, "players=%d" % players, extra)
            self.assertEqual(final_fields(final)[0], "OK", final)
            tid = final_fields(final)[1]
            self.assertEqual((await c.req("JOIN", tid))[1], "OK\t0")
            for b in bots_:
                self.assertEqual((await c.req("INVITE", tid, b))[1], "OK")
            t = await until(lambda: self.playing(c, tid), "%s: the bots to sit down" % game)
            self.assertEqual(sorted(n.lower() for n in t["names"][1:]), sorted(bots_))
            data, _ = await c.req("LIST")
            flags = botflag.bot_seats(data)[tid]
            bot_line = next((l for l in await board_lines(c, tid) if l[0] == "BOT"), None)
            await until(lambda: self.said(c, tid, service.GREETING), "%s: the bot's greeting" % game)
            why = await play.run(play.NetTable(c, tid, 0, 0, random.Random(5), wait_secs=5), (0, 0), "random",
                                 log=self.fail)
            self.assertEqual(why, "over", game)
            if len(bots_) == 1:     # its last words (a table of several bots: each says them)
                await until(lambda: self.said(c, tid, service.FAREWELL), "%s: the bot's last words" % game)
            return tid, await events(c, tid), bot_line, flags
        finally:
            c.close()

    def test_a_whole_game_of_every_game(self):
        started = time.time()

        async def all_games():
            return await asyncio.gather(*(self.vs_bots("p%d" % i, g, r) for i, (g, r) in enumerate(GAMES)))
        results = self.run_async(all_games())
        for (game, _), (tid, evts, bot_line, flags) in zip(GAMES, results):
            self.assertEqual(bot_line, ["BOT", "1"], game)        # the core flags the bot's seat in BOARD and LIST
            self.assertEqual(flags, {1}, game)
            ends = [e for e in evts if e[3] == "END"]
            self.assertEqual(len(ends), 1, game)
            self.assertIn(ends[0][4], ("win", "draw"), game)
            chat = [e[5] for e in evts if e[3] == "CHAT" and e[4] == "1"]
            self.assertEqual(chat[-1], service.FAREWELL, game)
        self.assertLess(time.time() - started, 120)
        self.assertEqual(self.bot_said(), [])

    def test_several_bots_at_one_table(self):
        async def both():
            return await asyncio.gather(
                self.vs_bots("rummy4", "rummytile", "standard", 4, ("bot", "bot1", "bot2")),
                self.vs_bots("cannon4", "cannonfire", "classic", 4, ("bot", "bot1", "bot2")))
        for tid, evts, bot_line, flags in self.run_async(both()):
            self.assertEqual(bot_line, ["BOT", "1", "2", "3"])
            self.assertEqual(flags, {1, 2, 3})
            self.assertTrue(any(e[3] == "END" for e in evts))
        self.assertEqual(self.bot_said(), [])

    def test_joins_only_when_invited_and_leaves_with_the_people(self):
        async def go():
            c = await Native.connect(self.core, "loner")
            try:
                tid = final_fields((await c.req("NEW", "dotsandboxes", "standard", "players=3"))[1])[1]
                await c.req("JOIN", tid)
                await asyncio.sleep(1.5)                    # several looks for invitations: nobody comes
                self.assertEqual((await table_of(c, tid))["names"], ["loner"])
                await c.req("INVITE", tid, "bot")
                await until(lambda: self.seated(c, tid, "bot"), "the bot to sit down")
                await c.req("LEAVE", tid)                   # the person stands up: the bot follows
                await until(lambda: self.gone(c, tid), "the table to go")
            finally:
                c.close()
        self.run_async(go())

    def test_the_clock_ends_it_and_the_bot_leaves(self):
        async def go():
            c = await Native.connect(self.core, "sleepy")
            try:
                tid = final_fields((await c.req("NEW", "reversi", "standard", "turn=2"))[1])[1]
                await c.req("JOIN", tid)
                await c.req("INVITE", tid, "bot")
                await until(lambda: self.playing(c, tid), "the game to start")
                # seat 0 never moves: its clock runs out, the game ends, the bot says goodbye and goes
                await until(lambda: self.said(c, tid, service.FAREWELL), "the bot's last words", 15)
                self.assertTrue(any(e[3:6] == ["END", "timeout", "0"] for e in await events(c, tid)))
            finally:
                c.close()
        self.run_async(go())

    def test_a_declined_invitation_over_the_limit(self):
        class Fake:
            def __init__(self):
                self.lines = []

            async def req(self, *fields):
                self.lines.append(list(fields))
                return [], "OK"
        b = service.Bot("127.0.0.1", 1, "k", cap=0, log=lambda text: None)
        f = Fake()
        asyncio.run(b.accept("bot", f, "7"))
        self.assertEqual(f.lines, [["UNINVITE", "7", "bot"]])

    def resident_mb(self):
        out = subprocess.run(["ps", "-o", "rss=", "-p", str(self.bot.pid)], capture_output=True, text=True).stdout
        return int(out.split()[0]) / 1024

    def test_memory(self):
        """The bot's resident memory after Grid Words (the word list loaded) and a few games."""
        self.run_async(self.vs_bots("memo", "gridwords", "standard"))
        looks = []
        for _ in range(5):                  # the bot may still be finishing the game's last turn: the middle look counts
            looks.append(self.resident_mb())
            time.sleep(0.2)
        rss = sorted(looks)[len(looks) // 2]
        self.assertLess(rss, MEMORY_MB, "the bot holds %.1f MB (looks: %s)" % (rss, " ".join("%.1f" % m for m in looks)))


# The tests below need the web and telnet extensions, which still speak the old protocol (stage 3).

@slow
class WithTheWebAndTelnet(BotServer, unittest.TestCase):
    """A core (sign-in none), the web and telnet extensions, and the bot."""

    @classmethod
    def setUpClass(cls):
        cls.core, cls.fe, cls.web_port, cls.tel_port = free_port(), free_port(), free_port(), free_port()
        cls.keys = make_keys("web", "telnet", "bot")
        args = stack_args(cls.core, cls.fe, cls.keys)[1:] + ["--auth", "none", "--turn-min", "1", "--sweep", "0.3"]
        cls.procs = procs.owned(cls)
        cls.procs.append(procs.spawn("tests.matrix_core", *args))
        cls.procs.append(procs.spawn(*adapter_args("adapters.web", cls.web_port, cls.fe, cls.keys, "web")))
        cls.procs.append(procs.spawn(*adapter_args("adapters.telnet", cls.tel_port, cls.fe, cls.keys, "telnet")))
        start_bot(cls, cls.fe)

    @classmethod
    def tearDownClass(cls):
        procs.stop_all(cls.procs)

    def test_invited_from_the_web(self):
        b = Browser(self.web_port)
        st, _, _, body = b.login("webby")
        self.assertIn("Play the bot", body)
        form = next(f for f in body.split('<form action="/new.htm"')[1:] if 'name="g" value="reversi/1"' in f)
        q = dict(re.findall(r'<input type="hidden" name="([^"]+)" value="([^"]*)">', form))
        q.update(turn="1d", vis="public", bot="1")
        st, loc, _, body = b.get("/new.htm?" + urlencode(q))
        self.assertEqual(st, 302, body[-400:])

        async def check():
            c = await Native.connect(self.core, "webwatch")
            try:
                data, _ = await c.req("LIST")
                tid = next(t["id"] for t in parse_tables(data) if "webby" in t["names"])
                t = await until(lambda: self.playing(c, tid), "the bot to sit down")
                self.assertEqual(t["names"], ["webby", "bot"])
            finally:
                c.close()
        self.run_async(check())
        st, _, _, body = b.get("/lobby.htm")
        self.assertIn(">webby</a>, <a href=\"/player.htm?who=bot\">bot</a> (bot)", body)
        # a table without the bot: the table page offers it, and its link invites it
        form = next(f for f in body.split('<form action="/new.htm"')[1:] if 'name="g" value="dotsandboxes/1"' in f)
        q = dict(re.findall(r'<input type="hidden" name="([^"]+)" value="([^"]*)">', form))
        q.update(turn="1d", vis="public", np="3")
        st, loc, _, body = b.get("/new.htm?" + urlencode(q))
        st, loc, _, body = b.go(loc)
        link = re.search(r'<a href="([^"]+)">Invite the bot</a>', body)
        self.assertIsNotNone(link, body[-1500:])
        self.assertRegex(link.group(1).replace("&amp;", "&"), r"who=bot(&|$)")
        st, loc, _, body = b.go(link.group(1).replace("&amp;", "&"))
        self.assertEqual(st, 302, body[-400:])
        tid = re.search(r"t=(\d+)", loc).group(1)

        async def seated():
            c = await Native.connect(self.core, "webwatch")
            try:
                await until(lambda: self.seated(c, tid, "bot"), "the bot to sit down")
            finally:
                c.close()
        self.run_async(seated())
        st, loc, _, body = b.go(loc)
        self.assertRegex(body.replace("&amp;", "&"), r'who=bot1(&|")')     # the next seat: the next bot name

    def test_invited_from_telnet(self):
        c = Client(self.tel_port, enc="latin-1", display="4")
        try:
            c.until("Login")
            c.send("new\r\n")
            c.until("Name you want")
            c.send("telly\r\n")
            c.until("Press Enter")
            c.send("\r\n")
            c.until("Your tables")
            c.send("invite bot reversi\r\n")               # a private table with the bot in the other seat

            async def check(game, names):
                o = await Native.connect(self.core, "telwatch")
                try:
                    async def found():
                        data, _ = await o.req("LIST")
                        return next((t for t in parse_tables(data) if "telly" in t["names"] and t["key"] == game
                                     and t["names"] == names), None)
                    await until(found, "%s for %s" % (names, game))
                finally:
                    o.close()
            c.until("Reversi, table")
            c.until("bot sat down")                          # a private table: telly sees the bot sit down
            c.send("/leave\r\n")
            c.until("Your tables")
            c.send("open dotsandboxes\r\n")
            c.until("Waiting for a second player")
            c.send("/invite bot\r\n")                       # at the table: invite one
            c.until("You invited the bot to table")
            self.run_async(check("dotsandboxes/1", ["telly", "bot"]))
        finally:
            c.close()

    def test_the_waiting_box_offers_it(self):
        c = Client(self.tel_port, display="1")
        try:
            c.until("Login")
            c.send("new\r\n")
            c.until("Name you want")
            c.send("fully\r\n")
            c.until("Press Enter")
            c.send("\r\n")
            c.until("Would you like a short tutorial", screen=True)
            c.send("n")
            c.until("Your tables", screen=True)
            c.send("/open mancala kalah 5m\r")
            c.until("Type /invite bot to play the bot.", screen=True)
            for ch in "/invite bot\r":
                c.send(ch)
            c.until("You invited the bot to table", screen=True)
        finally:
            c.close()


if __name__ == "__main__":
    unittest.main()
