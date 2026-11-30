"""Paged replies (docs/protocol.md, Paged replies): PAGE bytes and MORE on the public port. A part is whole lines
within the budget, each counted with its line ending, and the MORE line counts too. MORE brings the next part,
and the last one ends with the reply's own final line. Any page size from 1 is valid, and a part holds at least
one line. Any other request drops the rest, and MORE with nothing waiting is ERROR STATE. Nothing is paged
without PAGE. A list that is cut by rows ends its part with MORE n, which MORE continues too. The reply to a
request that changes something may be cut anywhere: the client reads the events again with EVENTS from its own
number. ERROR IDLE and ERROR LIMIT close a connection while a reply waits, and the time allowance's notices count
toward the page. The extension channel refuses PAGE.

    python3 -m unittest discover -s tests -p "test_paging.py"
"""
import asyncio
import calendar
import os
import sys
import unittest
from unittest import mock

from rig import ROOT, Rig
from test_allowance import Clock, header
from test_auth import mail_password
from test_join_clients import RigCase, tab

sys.path.insert(0, ROOT)
from parlord import core, native  # noqa: E402
from parlord.core import Limits, Server  # noqa: E402

SMALL = 120                     # a page of a few lines
NOV_29 = calendar.timegm((2026, 11, 29, 12, 0, 0))     # a fixed time for the time allowance
NOTHING_WAITS = tab("ERROR", "STATE", "no reply is waiting for MORE")


def nbytes(lines, eol=b"\r\n"):
    """The bytes a reply's lines take on the wire."""
    return sum(len(l) + len(eol) for l in lines)


def cut_by_bytes(lines):
    """Whether a part ends with the MORE of a cut by size (a list cut by rows ends with MORE n)."""
    return lines[-1] == native.MORE


class Pub:
    """One public-port connection that reads raw lines, so a part's bytes can be counted."""

    def __init__(self, r, w, eol):
        self.r, self.w, self.eol = r, w, eol

    async def raw(self):
        """The next line as the server sent it, its ending included."""
        if self.eol == b"\r":
            got = await asyncio.wait_for(self.r.readuntil(b"\r"), 10)
        else:
            got = await asyncio.wait_for(self.r.readuntil(self.eol), 10)
        self.assertEnds(got)
        return got

    def assertEnds(self, got):
        if not got.endswith(self.eol) or (self.eol == b"\n" and got.endswith(b"\r\n")):
            raise AssertionError("line %r does not end with %r" % (got, self.eol))

    async def part(self):
        """Lines up to the next final line (OK, ERROR, ASK or MORE): (the lines as text, the bytes they took)."""
        out, size = [], 0
        while True:
            got = await self.raw()
            size += len(got)
            text = got[:-len(self.eol)].decode()
            out.append(text)
            if native.is_final(text):
                return out, size

    async def send(self, *fields):
        self.w.write("\t".join(fields).encode() + self.eol)
        await self.w.drain()

    async def req(self, *fields):
        """One request: the first part of its reply, as text."""
        await self.send(*fields)
        return (await self.part())[0]

    async def whole(self, *fields):
        """A request and MORE until its reply ends in OK, ERROR or ASK: ([the parts], [the bytes of each])."""
        await self.send(*fields)
        parts, sizes = [], []
        while True:
            lines, size = await self.part()
            parts.append(lines)
            sizes.append(size)
            if not lines[-1].startswith(native.MORE):
                return parts, sizes
            await self.send(native.MORE)

    async def lines(self, *fields):
        """The lines of a whole reply, with the MORE lines of cuts by size left out."""
        return Base.joined((await self.whole(*fields))[0])


class Base(RigCase):
    """The core in this process, listening on the public port."""
    signin = "none"

    async def asyncSetUp(self):
        for name, value in (("rate_burst", 10000), ("rate_per_sec", 10000.0)):
            p = mock.patch.object(Limits, name, value)
            p.start()
            self.addCleanup(p.stop)
        self.rigs = []
        self.rig = await self.make_rig()
        self.srv = self.rig.srv
        self.srv.settings["dialin.gateways"] = "127.0.0.1"
        self.pub = await asyncio.start_server(self.srv.handle, "127.0.0.1", 0)
        self.held = []

    async def make_rig(self):
        return await self.start()

    async def asyncTearDown(self):
        for c in self.held:
            c.w.close()
        self.pub.close()
        await asyncio.sleep(0.1)        # the connections end and save their players before the database closes
        await super().asyncTearDown()

    async def connect(self, eol=b"\r\n", first=b"", name=None):
        r, w = await asyncio.open_connection("127.0.0.1", self.pub.sockets[0].getsockname()[1])
        w.write(first + b"PARLORNET/1" + eol)
        c = Pub(r, w, eol)
        self.held.append(c)
        c.greeting = (await c.raw())[:-len(eol)].decode()
        if name:
            await self.signin(c, name)
        return c

    async def signin(self, c, name):
        out = await c.req("SIGNIN", name)
        if out[-1].startswith("ERROR\tNOPLAYER"):
            out = await c.req("REGISTER", name)
        self.assertEqual(out, [tab("OK", "-")])

    def check_parts(self, parts, sizes, most, eol=b"\r\n"):
        """Every part but the last ends with MORE, and every part fits (a part of one line and its MORE always
        passes). A part cut by size is as full as whole lines make it."""
        for i, (lines, size) in enumerate(zip(parts, sizes)):
            if len(lines) > 2:              # a part takes one line at the least, whatever the page size
                self.assertLessEqual(size, most, lines)
            self.assertEqual(size, nbytes(lines, eol))
            if i < len(parts) - 1:
                self.assertTrue(lines[-1].startswith(native.MORE), lines)
                if cut_by_bytes(lines):
                    nxt = parts[i + 1][0]
                    self.assertGreater(size + len(nxt) + len(eol), most, "the next line would have fit")
        self.assertFalse(parts[-1][-1].startswith(native.MORE))
        self.assertTrue(parts[-1][-1].startswith(("OK", "ERROR", "ASK")), parts[-1])

    @staticmethod
    def joined(parts):
        return [l for p in parts for l in (p[:-1] if cut_by_bytes(p) else p)]

    @staticmethod
    def numbers(lines):
        """The event numbers a reply covers, in order: a range counts every number in it."""
        out = []
        for l in lines:
            f = l.split("\t")
            if f[0] == "EVENT":
                lo, _, hi = f[2].partition("..")
                out += list(range(int(lo), int(hi or lo) + 1))
        return out


class Splitting(unittest.TestCase):
    """native.page on its own."""

    def test_whole_lines_within_the_budget(self):
        lines = ["X" * 98] * 10 + ["OK"]                    # 100 bytes a line with CR LF
        now, rest = native.page(lines, 600, b"\r\n")
        self.assertEqual(now, ["X" * 98] * 5 + ["MORE"])    # 500, and MORE's 6 make 506; a sixth would be 606
        self.assertEqual(rest, ["X" * 98] * 5 + ["OK"])
        now, rest = native.page(rest, 600, b"\r\n")         # 504 bytes left: the last part
        self.assertEqual((now, rest), (["X" * 98] * 5 + ["OK"], None))

    def test_the_more_line_counts(self):
        lines = ["X" * 98] * 6 + ["OK"]                     # 604 bytes
        self.assertEqual(native.page(lines, 604, b"\r\n"), (lines, None))      # fits exactly: sent whole
        now, rest = native.page(lines, 603, b"\r\n")
        self.assertEqual(now[-1], "MORE")
        self.assertEqual(len(now), 6)                       # 5 lines and MORE: 6 lines and MORE would be 606
        now, rest = native.page(lines, 605, b"\r\n")
        self.assertEqual(len(now), 7)
        self.assertEqual(rest, None)

    def test_the_line_ending_counts(self):
        lines = ["X" * 99] * 6 + ["OK"]                     # 100 bytes a line with LF, 101 with CR LF
        self.assertIsNone(native.page(lines, 605, b"\n")[1])
        self.assertEqual(len(native.page(lines, 605, b"\r\n")[0]), 6)

    def test_no_paging(self):
        lines = ["X" * 78] * 100 + ["OK"]
        self.assertEqual(native.page(lines, 0, b"\r\n"), (lines, None))

    def test_any_size_from_one_is_valid_and_a_part_takes_at_least_a_line(self):
        lines = ["A" * 40, "B" * 40, "OK"]
        self.assertEqual(native.page(lines, 1, b"\r\n"), (["A" * 40, "MORE"], ["B" * 40, "OK"]))
        self.assertEqual(native.page(["B" * 40, "OK"], 1, b"\r\n"), (["B" * 40, "MORE"], ["OK"]))
        self.assertEqual(native.page(["OK"], 1, b"\r\n"), (["OK"], None), "a final line on its own is never cut")
        self.assertEqual(native.page(["ERROR\tNOTABLE\tno such table"], 1, b"\r\n"),
                         (["ERROR\tNOTABLE\tno such table"], None))

    def test_a_list_cut_by_rows_ends_its_part_at_its_own_more_line(self):
        lines = ["TABLE\ta", "TABLE\tb", "TAG\t1", "MORE\t5", "TABLE\tc", "OK"]
        now, rest = native.page(lines, 0, b"\r\n")
        self.assertEqual(now, lines[:4])
        self.assertEqual(rest, lines[4:])
        now, rest = native.page(lines, 20, b"\r\n")         # the part is cut by size as well
        self.assertEqual(now[-1], "MORE")
        self.assertEqual(now + rest[:0], now)
        joined = [l for l in now[:-1]] + rest
        self.assertEqual(joined, lines)


class Requests(Base):
    def newest(self):
        return max(self.srv.sessions, key=lambda s: s.opened)

    async def test_page_and_its_bounds(self):
        c = await self.connect()                            # before signing in
        for bad in (("PAGE", "65536"), ("PAGE", "1000000"), ("PAGE", "x"), ("PAGE", "-600"), ("PAGE", "1.5")):
            self.assertEqual(await c.req(*bad), [tab("ERROR", "SYNTAX", "PAGE 0, or PAGE bytes from 1 to 65535")], bad)
        for bad in (("PAGE",), ("PAGE", "600", "700")):
            self.assertEqual((await c.req(*bad))[0][:12], "ERROR\tSYNTAX", bad)
        for good in ("1", "2", str(native.PAG_MAX), "0", "00600"):
            self.assertEqual(await c.req("PAGE", good), ["OK"], good)
        self.assertEqual(await c.req("page", "0"), ["OK"])
        self.assertEqual(await c.req("PAGE", "00600"), ["OK"])
        self.assertEqual(self.newest().pag, 600)

    async def test_a_small_page_is_valid(self):
        """Any page size from 1 is valid, and every part takes at least a line."""
        c = await self.connect()
        whole = await c.lines("GAMES")
        self.assertGreater(len(whole), 3)
        for most in (1, 5, 40):
            self.assertEqual(await c.req("PAGE", str(most)), ["OK"])
            parts, sizes = await c.whole("GAMES")
            self.assertGreater(len(parts), 3)
            for lines in parts[:-1]:
                self.assertEqual(len(lines), 2, lines)        # a line and MORE
            self.assertEqual(self.joined(parts), whole)
            await c.req("PAGE", "0")

    async def test_no_paging_without_page(self):
        c = await self.connect()
        games = await c.req("GAMES")
        self.assertGreater(nbytes(games), SMALL)
        self.assertNotIn("MORE", games)
        self.assertEqual(games[-1], "OK")
        await c.req("PAGE", str(SMALL))
        self.assertEqual(await c.req("PAGE", "0"), ["OK"])      # off again
        self.assertEqual(await c.req("GAMES"), games)

    async def test_parts_continue_to_the_final_line(self):
        for eol in (b"\r\n", b"\n", b"\r", b"\n\r"):
            c = await self.connect(eol)
            whole = await c.req("GAMES")
            self.assertEqual(await c.req("PAGE", str(SMALL)), ["OK"])
            parts, sizes = await c.whole("GAMES")
            self.assertGreater(len(parts), 1)
            self.check_parts(parts, sizes, SMALL, eol)
            self.assertEqual(self.joined(parts), whole)

    async def test_help_pages(self):
        """COMMAND /help only shows: its INFO lines may be cut like any other reply."""
        c = await self.connect(name="ann")
        whole = await c.req("COMMAND", "/help")
        self.assertGreater(nbytes(whole), SMALL)
        await c.req("PAGE", str(SMALL))
        parts, sizes = await c.whole("COMMAND", "/help")
        self.check_parts(parts, sizes, SMALL)
        self.assertEqual(self.joined(parts), whole)

    async def test_another_request_drops_the_rest(self):
        c = await self.connect(name="ann")
        await c.req("PAGE", str(SMALL))
        first = await c.req("GAMES")
        self.assertEqual(first[-1], "MORE")
        time = await c.req("TIME")                          # answered as usual
        self.assertTrue(time[0].startswith("TIME\t") and time[-1] == "OK", time)
        self.assertEqual(await c.req("MORE"), [NOTHING_WAITS])
        self.assertEqual((await c.req("GAMES"))[-1], "MORE")
        self.assertEqual(await c.req("PAGE", "600"), ["OK"])    # PAGE is another request too
        self.assertEqual(await c.req("MORE"), [NOTHING_WAITS])

    async def test_stop_drops_the_rest(self):
        c = await self.connect(name="ann")
        await c.req("PAGE", str(SMALL))
        self.assertEqual((await c.req("GAMES"))[-1], "MORE")
        self.assertEqual(await c.req("STOP"), ["OK"])
        self.assertEqual(await c.req("MORE"), [NOTHING_WAITS])

    async def test_more_with_nothing_waiting(self):
        c = await self.connect()
        self.assertEqual(await c.req("MORE"), [NOTHING_WAITS])      # before signing in
        await self.signin(c, "ann")
        self.assertEqual(await c.req("MORE"), [NOTHING_WAITS])      # no PAGE
        await c.req("PAGE", str(SMALL))
        self.assertEqual(await c.req("MORE"), [NOTHING_WAITS])
        self.assertEqual(await c.req("GET", "motd"), ["OK"])        # a reply that fits leaves nothing
        self.assertEqual(await c.req("MORE"), [NOTHING_WAITS])

    async def test_a_refused_line_leaves_the_rest(self):
        """ERROR RATE and ERROR NEWLINE refuse a line before it is run: the rest still waits."""
        c = await self.connect(name="ann")
        await c.req("PAGE", str(SMALL))
        self.assertEqual((await c.req("GAMES"))[-1], "MORE")
        c.w.write(b"LIST\n")                                # the wrong ending
        self.assertEqual((await c.part())[0], [tab("ERROR", "NEWLINE", "lines end with CR LF here")])
        self.newest().tokens = 0
        with mock.patch.object(Limits, "rate_per_sec", 0.0):
            self.assertEqual(await c.req("LIST"), [tab("ERROR", "RATE", "slow down")])
        self.newest().tokens = 10
        self.assertEqual((await c.whole("MORE"))[0][-1][-1], "OK")

    async def test_a_long_list_of_tables(self):
        """LIST clients with 25 tables besides the asker's: 20 of them, a CLIENT line for each seated player,
        TAG, MORE 5 and then the rest, across parts."""
        self.srv.set_setting("games.waiting_per_type", "99")
        for name in ("bob", "cy", "dee"):
            p = await self.player(name)
            await p.ok("IDENTIFY", "PROGRAM", "ParlorNet 1.0")
            await p.ok("IDENTIFY", "MACHINE", "Apple IIe Enhanced 128K")
            for _ in range(9 if name != "dee" else 7):
                tid = await self.table(p, "reversi", "standard")
                await p.ok("JOIN", tid)
        c = await self.connect(name="ann")
        parts, _ = await c.whole("LIST", "clients")
        whole = self.joined(parts)
        self.assertEqual(sum(1 for l in whole if l.startswith("TABLE\t")), 25)
        self.assertEqual(sum(1 for l in whole if l.startswith("CLIENT\t")), 25)
        first = parts[0]
        self.assertEqual(first[-1], tab("MORE", 5))                 # the list is cut by rows: 20 of 25
        self.assertEqual(sum(1 for l in first if l.startswith("TABLE\t")), 20)
        self.assertEqual(whole[-1], "OK")
        await c.req("PAGE", str(SMALL))
        parts, sizes = await c.whole("LIST", "clients")
        self.assertGreaterEqual(len(parts), 4)
        self.check_parts(parts, sizes, SMALL)
        self.assertEqual([l for l in self.joined(parts) if not l.startswith("TAG\t")],
                         [l for l in whole if not l.startswith("TAG\t")])
        for p in parts:                                     # a TABLE line and its CLIENT line may be in two parts
            self.assertTrue(all(l.split("\t")[0] in ("TABLE", "CLIENT", "TAG", "MORE") for l in p[:-1]) or
                            p is parts[-1])

    async def test_a_long_board_with_its_moves(self):
        """Dots and Boxes, majority, at the start: every line of the board is a move, over 3 KB of board."""
        ann = await self.connect(name="ann")
        bob = await self.player("bob")
        out = await ann.req("NEW", "dotsandboxes", "majority")
        tid = out[0].split("\t")[1]
        await ann.req("JOIN", tid, "0")
        await bob.ok("JOIN", tid, "1")
        whole = await ann.lines("EVENTS", tid, "0", "kinds=BOARD", "flags=M")
        self.assertGreater(nbytes(whole), 3000)
        self.assertGreater(sum(1 for l in whole if l.startswith("M\t")), 100)
        for most in (1, SMALL, 1000, 1024):
            await ann.req("PAGE", str(most))
            parts, sizes = await ann.whole("EVENTS", tid, "0", "kinds=BOARD", "flags=M")
            self.assertGreater(len(parts), 3)
            if most >= SMALL:
                self.check_parts(parts, sizes, most)
            self.assertEqual(self.steady(self.joined(parts)), self.steady(whole))
            await ann.req("PAGE", "0")

    @staticmethod
    def steady(lines):
        """The lines without the seconds on the clock, which count down while the replies are read."""
        return ["CLK" if l.startswith("CLK\t") else l for l in lines]

    async def test_the_extension_channel_refuses_page(self):
        ext = await self.player("ann", frontend="web")
        self.assertEqual(await ext.req("PAGE", "600"), [tab("ERROR", "NOTPUBLIC", "PAGE is only for the public port")])
        self.assertEqual(await ext.req("MORE"), [NOTHING_WAITS])
        out = await ext.ok("GAMES")
        self.assertNotIn("MORE", out)


class Closes(Base):
    """The lines the server sends by itself: ERROR IDLE and ERROR LIMIT while a reply waits, and the time
    allowance's notices, which go in front of the next part and count toward it."""

    async def test_error_idle_while_a_reply_waits(self):
        with mock.patch.object(Limits, "idle_secs", 0.5):
            c = await self.connect(name="ann")
            await c.req("PAGE", str(SMALL))
            self.assertEqual((await c.req("GAMES"))[-1], "MORE")
            line = tab("ERROR", "IDLE", "closing")
            self.assertEqual(await c.part(), ([line], len(line) + 2))
            self.assertEqual(await c.r.read(), b"")

    async def test_notices_count_toward_the_part(self):
        self.clock = Clock(NOV_29)
        self.srv.allowance.clock = self.clock
        self.srv.settings["dialin.call_mins"] = "10"
        c = await self.connect(first=header(), name="ann")
        await c.req("PAGE", str(SMALL))
        whole = await c.req("GAMES")                        # PAGE's own reply fit, so this is the first part
        self.assertEqual(whole[-1], "MORE")
        while (await c.whole("MORE"))[0][-1][-1] != "OK":
            pass
        self.clock.at += 5 * 60 + 1
        await c.send("GAMES")
        lines, size = await c.part()
        self.assertEqual(lines[0], tab("INFO", "This call ends in 5 minutes."))      # in front, on the first part
        self.assertEqual(lines[-1], "MORE")
        self.assertLessEqual(size, SMALL)
        self.assertGreater(size + 80, SMALL)                # full: the notice took room from the reply
        self.clock.at += 4 * 60 - 1
        await c.send("MORE")                                # the next notice comes in front of the next part
        lines, size = await c.part()
        self.assertEqual(lines[0], tab("INFO", "This call ends in 1 minute."))
        self.assertLessEqual(size, SMALL)
        self.clock.at += 61                                 # the time runs out while the rest waits
        text = tab("ERROR", "LIMIT", "closing: this call has had its 10 minutes")
        self.assertEqual(await c.part(), ([text], len(text) + 2))
        self.assertEqual(await c.r.read(), b"")


class Moves(Base):
    """A request that changes something answers with the events after the client's number when it has a read word,
    cut anywhere like any reply. The client reads on with MORE, and with EVENTS from its own number when it
    wants more than the reply gave. No event is lost or repeated."""

    async def chat(self, others, tid, n):
        for i in range(n):
            s = others[i % len(others)]
            self.assertEqual(await s.req("CHAT", tid, "%02d %s" % (i, "c" * 50)), ["OK"])

    def kinds(self, lines):
        return [l.split("\t")[3] for l in lines if l.startswith("EVENT\t") and l.split("\t")[3] != "-"]

    async def test_a_shot_at_a_table_of_eight(self):
        """Cannon Fire for eight, a shot that damages three tanks, with chat from the others before it."""
        ann = await self.connect(name="ann")
        others = [await self.player("p%d" % i) for i in range(1, 8)]
        out = await ann.req("NEW", "cannonfire", "classic", "players=8", "w=64", "seed=30")
        tid = out[0].split("\t")[1]
        self.assertEqual(await ann.req("JOIN", tid), [tab("OK", 0)])
        for s in others:
            self.assertEqual((await s.req("JOIN", tid))[-1][:2], "OK")
        start = self.srv.tables[tid].seq
        await self.chat(others, tid, 6)
        n = self.srv.tables[tid].seq
        await ann.req("PAGE", str(SMALL))
        parts, sizes = await ann.whole("MOVE", tid, "@%d" % n, "FIRE", "94", "100")
        self.assertGreater(len(parts), 1)                   # a reply to a move is cut like any other
        self.check_parts(parts, sizes, SMALL)
        got = self.joined(parts)
        t = self.srv.tables[tid]
        self.assertEqual(got[-1], tab("OK", t.seq))
        self.assertEqual(self.numbers(got), list(range(n + 1, t.seq + 1)))     # every number once, in order
        self.assertTrue(any(" DMG " in l.replace("\t", " ") for l in got))
        self.assertTrue(any("FIRE\t0\t94\t100" in l for l in got))
        # what the client reads again with EVENTS from its own number is the same
        again = await ann.lines("EVENTS", tid, str(n))
        self.assertEqual(again, got)
        self.assertEqual(await ann.lines("EVENTS", tid, str(t.seq)), [tab("OK", t.seq)])     # nothing twice
        self.assertGreater(start, 0)

    async def test_chat_piles_up_before_a_move(self):
        ann = await self.connect(name="ann")
        bob, cy = await self.player("bob"), await self.player("cy")
        out = await ann.req("NEW", "reversi", "standard")
        tid = out[0].split("\t")[1]
        await ann.req("JOIN", tid, "0")
        await bob.ok("JOIN", tid, "1")
        await cy.ok("WATCH", tid)
        t = self.srv.tables[tid]
        await ann.req("PAGE", str(SMALL))
        for request in (("MOVE", "d3"), ("RESIGN",)):
            n = t.seq
            await self.chat([bob, cy], tid, 20)             # about 1,500 bytes of chat ann has not read
            parts, sizes = await ann.whole(request[0], tid, "@%d" % n, *request[1:])
            self.check_parts(parts, sizes, SMALL)
            got = self.joined(parts)
            self.assertEqual(self.numbers(got), list(range(n + 1, t.seq + 1)), request)
            self.assertIn("CHAT", self.kinds(got))
            if request[0] == "MOVE":
                self.assertIn("PUT", self.kinds(got))
                bob_move = (await self.moves(bob, tid))[0]
                await bob.ok("MOVE", tid, *bob_move)
        self.assertTrue(any(e.startswith(tab("END", "resign", 0)) for _, e in t.events))

    async def test_staged_turns(self):
        """UNDO and END in Backgammon answer with the events too. The table's seed is fixed, so its dice give
        ann a turn of more than one step to take back."""
        ann = await self.connect(name="ann")
        bob = await self.player("bob")
        with mock.patch.object(core, "table_seed", lambda: 2):
            out = await ann.req("NEW", "backgammon", "standard")
        tid = out[0].split("\t")[1]
        await ann.req("JOIN", tid, "0")
        await bob.ok("JOIN", tid, "1")
        t = self.srv.tables[tid]
        while t.turn_seat != 0:                             # bob's turn first: he plays it
            mv = (await self.moves(bob, tid))[0]
            if (await bob.req("MOVE", tid, *mv))[-1] == tab("OK", "done"):
                await bob.ok("END", tid)
        await ann.req("PAGE", str(SMALL))
        moves = [l.split("\t")[1:] for l in await ann.lines("EVENTS", tid, "0", "kinds=BOARD", "flags=M")
                 if l.startswith("M\t")]
        if moves == [["roll"]]:
            await ann.whole("MOVE", tid, "roll")
            moves = [l.split("\t")[1:] for l in await ann.lines("EVENTS", tid, "0", "kinds=BOARD", "flags=M")
                     if l.startswith("M\t")]
        parts, _ = await ann.whole("MOVE", tid, *moves[0])
        self.assertEqual(parts[-1][-1][:2], "OK")
        steps = [("UNDO", [], "UNDO"), ("MOVE", moves[0], "STEP")]
        for verb, tokens, kind in steps:
            mark = t.seq
            await self.chat([bob], tid, 12)
            n = t.seq
            parts, sizes = await ann.whole(verb, tid, "@%d" % n, *tokens)
            self.check_parts(parts, sizes, SMALL)
            got = self.joined(parts)
            self.assertTrue(got[-1].startswith("OK"), got[-1])
            self.assertEqual(self.numbers(got), list(range(n + 1, t.seq + 1)), verb)
            self.assertIn(kind, self.kinds(got))
            self.assertGreater(mark, 0)
            if verb == "MOVE" and got[-1] == tab("OK", "more", t.seq):
                nxt = [l.split("\t")[1:] for l in await ann.lines("EVENTS", tid, "0", "kinds=BOARD", "flags=M")
                       if l.startswith("M\t")][0]
                steps.append(("MOVE", nxt, "STEP"))
            elif verb == "MOVE" and got[-1] == tab("OK", "done", t.seq):
                steps.append(("END", [], "NEXT"))

    async def test_without_a_read_word_the_reply_is_plain_and_the_events_come_with_events(self):
        ann = await self.connect(name="ann")
        bob = await self.player("bob")
        out = await ann.req("NEW", "reversi", "standard")
        tid = out[0].split("\t")[1]
        await ann.req("JOIN", tid, "0")
        await bob.ok("JOIN", tid, "1")
        n = self.srv.tables[tid].seq
        await self.chat([bob], tid, 20)
        await ann.req("PAGE", str(SMALL))
        self.assertEqual(await ann.req("MOVE", tid, "d3"), ["OK"])
        t = self.srv.tables[tid]
        parts, sizes = await ann.whole("EVENTS", tid, str(n))
        self.check_parts(parts, sizes, SMALL)
        got = self.joined(parts)
        self.assertEqual(self.numbers(got), list(range(n + 1, t.seq + 1)))
        self.assertEqual(got[-1], tab("OK", t.seq))

    async def test_no_paging_carries_every_event(self):
        ann = await self.connect(name="ann")
        bob = await self.player("bob")
        out = await ann.req("NEW", "reversi", "standard")
        tid = out[0].split("\t")[1]
        await ann.req("JOIN", tid, "0")
        await bob.ok("JOIN", tid, "1")
        n = self.srv.tables[tid].seq
        await self.chat([bob], tid, 20)
        reply = await ann.req("MOVE", tid, "@%d" % n, "d3")
        self.assertGreater(nbytes(reply), SMALL)
        t = self.srv.tables[tid]
        self.assertEqual(reply[-1], tab("OK", t.seq))
        self.assertEqual(self.numbers(reply), list(range(n + 1, t.seq + 1)))
        self.assertNotIn("MORE", reply)
        self.assertEqual(await ann.req("EVENTS", tid, str(t.seq)), [tab("OK", t.seq)])

    async def test_a_typed_move_in_command(self):
        """COMMAND reads whole replies inside: a typed move's events still come with EVENTS, none lost."""
        ann = await self.connect(name="ann")
        bob = await self.player("bob")
        out = await ann.req("NEW", "reversi", "standard")
        tid = out[0].split("\t")[1]
        await ann.req("JOIN", tid, "0")
        await bob.ok("JOIN", tid, "1")
        n = self.srv.tables[tid].seq
        await self.chat([bob], tid, 20)
        await ann.req("PAGE", str(SMALL))
        self.assertEqual(await ann.req("COMMAND", tid, "/d3"), ["OK"])
        got = await ann.lines("EVENTS", tid, str(n))
        self.assertEqual(self.numbers(got), list(range(n + 1, self.srv.tables[tid].seq + 1)))


class SignInParts(Base):
    """Sign-in, sign-up and a password change under sign-in password, sign-up email, with a page of a few bytes:
    every reply that ends in an ASK is read on with MORE until the ASK."""

    async def make_rig(self):
        rig = Rig()
        rig.srv = Server(os.path.join(ROOT, "plugins"), "test", ":memory:", "password", None, "email")
        rig.srv.settings["email.transport"] = "log"
        await rig.start()
        self.rigs.append(rig)
        return rig

    async def step(self, c, *fields):
        """A request read through every part -> the reply's lines with its cuts left out. The same request on
        a connection without PAGE would give these lines."""
        parts, sizes = await c.whole(*fields)
        self.check_parts(parts, sizes, 40 if len(parts) > 1 else 10 ** 6)
        return self.joined(parts)

    async def test_sign_up_and_sign_in(self):
        name, addr = "abcdefghijkl", "a" * 41 + "@" + "b" * 10 + ".example.org"
        c = await self.connect()
        self.assertEqual(await c.req("PAGE", "40"), ["OK"])
        out = await self.step(c, "SIGNIN", name)
        self.assertEqual(out[-1].split("\t")[:2], ["ERROR", "NOPLAYER"])
        out = await self.step(c, "REGISTER", name)
        self.assertGreater(len(out), 1)
        self.assertEqual(out[-1].split("\t")[:2], ["ASK", "email"])
        self.assertEqual(await c.req("MORE"), [NOTHING_WAITS])         # the ASK is the end: nothing waits
        out = await self.step(c, "ANSWER", "email", addr)
        self.assertEqual(out[-1].split("\t")[:2], ["ASK", "password"])
        pw = mail_password(self.srv)
        out = await self.step(c, "ANSWER", "password", pw)
        self.assertEqual(out[-1].split("\t")[:2], ["ASK", "password"])
        self.assertTrue(out[-1].endswith("new"))
        out = await self.step(c, "ANSWER", "password", "short")        # refused, with the rule
        self.assertEqual(out[-1].split("\t")[:2], ["ASK", "password"])
        self.assertGreater(len(out), 1)
        await self.step(c, "ANSWER", "password", "Fresh-start9")
        out = await self.step(c, "ANSWER", "confirm", "Fresh-start9")
        self.assertEqual(out, [tab("OK", "-")])
        # the same replies on a connection with no page are the same lines
        d = await self.connect()
        out = await d.lines("SIGNIN", name)
        self.assertEqual(out[-1].split("\t")[:2], ["ASK", "password"])

    async def test_a_lockout_and_a_forgotten_password(self):
        name = "mnopqrstuvwx"
        c = await self.connect()
        await c.req("PAGE", "40")
        await self.step(c, "REGISTER", name)
        await self.step(c, "ANSWER", "email", "mn@example.org")
        pw = mail_password(self.srv)
        await self.step(c, "ANSWER", "password", pw)
        await self.step(c, "ANSWER", "password", "Fresh-start9")
        await self.step(c, "ANSWER", "confirm", "Fresh-start9")
        await self.step(c, "SIGNOUT", "all")
        t = await self.connect()
        await t.req("PAGE", "40")
        for _ in range(4):                                  # wrong answers, then the lockout's words
            await self.step(t, "SIGNIN", name)
            out = await self.step(t, "ANSWER", "password", "Wrong-guess1")
            self.assertEqual(out[-1].split("\t")[0], "ERROR")
        out = await self.step(t, "SIGNIN", name)
        self.assertEqual(out[-1].split("\t")[:2], ["ASK", "password"])
        out = await self.step(t, "ANSWER", "password", "reset")         # a forgotten password: mailed
        self.assertEqual(out[-1].split("\t")[:2], ["ASK", "password"])


if __name__ == "__main__":
    unittest.main()
