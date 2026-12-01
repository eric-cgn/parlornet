"""PAGE, MORE and STOP, and the tag, the wait, the rows and the fields of the lists, on a real port
(docs/design/slow-lines.md).

Every test starts a `parlord` of its own, so the lobby holds only what the test made.
"""
import asyncio
import re
import time
import unittest

import procs
from procs import free_port
from test_events_model import kinds_of, parse, split
from wireclient import Client


def is_more(line):
    return split(line)[0] == "MORE"


class Wire(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.port = free_port()
        self.proc = procs.spawn("parlord", "--port", self.port, "--rate", "1000", "--burst", "1000", "--auth", "none",
                                "--frontend-port", "0", stderr=None)
        self.addCleanup(procs.stop, self.proc)

    async def client(self, name):
        c = await Client.connect(self.port)
        self.addCleanup(c.close)
        out = await c.signin(name)
        self.assertEqual(split(out[-1])[0], "OK", out)
        return c

    async def parts(self, c, *request, limit=500):
        """The request, then MORE until the reply's own final line -> the parts, each a list of lines."""
        parts = [await c.req(*request)]
        while is_more(parts[-1][-1]):
            self.assertLess(len(parts), limit)
            parts.append(await c.req("MORE"))
        return parts

    async def kalah(self, a, b):
        """A Kalah table with a in seat 0 and b in seat 1 -> its number."""
        out = await a.req("NEW", "mancala", "kalah")
        tid = split(out[-1])[1]
        await a.req("JOIN", tid)
        await b.req("JOIN", tid)
        return tid


class Paging(Wire):
    async def test_any_page_size_from_1_is_valid(self):
        c = await self.client("ann")
        for n in ("1", "2", "77", "512", "65535", "0"):
            self.assertEqual(await c.req("PAGE", n), ["OK"], n)
        for bad in ("65536", "-1", "x", "1.5", "007x"):
            out = await c.req("PAGE", bad)
            self.assertEqual(split(out[-1])[:2], ["ERROR", "SYNTAX"], bad)

    async def test_a_reply_cut_into_parts_ends_each_part_with_more(self):
        c = await self.client("ann")
        whole = (await c.req("GAMES"))
        self.assertGreater(len(whole), 6)
        self.assertEqual(await c.req("PAGE", "100"), ["OK"])
        parts = await self.parts(c, "GAMES")
        self.assertGreater(len(parts), 1)
        for part in parts[:-1]:
            self.assertEqual(part[-1], "MORE")
            self.assertFalse(any(is_more(l) for l in part[:-1]))
            self.assertLessEqual(sum(len(l) + 2 for l in part), 100)
        self.assertEqual(parts[-1][-1], "OK")
        joined = [l for part in parts for l in part if l != "MORE"]
        self.assertEqual(joined, whole)

    async def test_a_part_holds_at_least_one_whole_line(self):
        c = await self.client("ann")
        whole = await c.req("GAMES")
        for size in ("1", "10"):
            self.assertEqual(await c.req("PAGE", size), ["OK"])
            parts = await self.parts(c, "GAMES")
            for part in parts[:-1]:
                self.assertEqual(len(part), 2, part)          # one whole line and MORE
                self.assertTrue(part[0].startswith("GAME\t"))
            self.assertEqual(parts[-1], ["OK"])
            self.assertEqual([l for part in parts for l in part if l != "MORE"], whole)

    async def test_a_reply_of_one_line_has_no_more_after_it(self):
        c = await self.client("ann")
        self.assertEqual(await c.req("PAGE", "1"), ["OK"])
        self.assertEqual(await c.req("STOP"), ["OK"])
        out = await c.req("TIME")
        self.assertEqual([split(out[0])[0], out[1]], ["TIME", "MORE"])
        self.assertEqual(await c.req("MORE"), ["OK"])      # the final line comes alone, with nothing after it
        self.assertEqual(split((await c.req("MORE"))[0])[:2], ["ERROR", "STATE"])

    async def test_more_with_nothing_waiting_is_error_state(self):
        c = await self.client("ann")
        out = await c.req("MORE")
        self.assertEqual(split(out[0])[:2], ["ERROR", "STATE"])
        self.assertEqual(len(out), 1)
        await c.req("GAMES")                          # a reply that came whole
        self.assertEqual(split((await c.req("MORE"))[0])[:2], ["ERROR", "STATE"])
        await c.req("PAGE", "100")
        parts = await self.parts(c, "GAMES")          # a reply read to its end
        self.assertGreater(len(parts), 1)
        self.assertEqual(split((await c.req("MORE"))[0])[:2], ["ERROR", "STATE"])

    async def test_any_other_request_drops_the_rest(self):
        c = await self.client("ann")
        await c.req("PAGE", "100")
        first = await c.req("GAMES")
        self.assertEqual(first[-1], "MORE")
        out = await c.req("TIME")                     # answered as usual, in its own parts
        self.assertEqual(split(out[0])[0], "TIME")
        while is_more(out[-1]):
            out = await c.req("MORE")
        self.assertEqual(split((await c.req("MORE"))[0])[:2], ["ERROR", "STATE"])

    async def test_a_body_may_continue_on_the_next_part(self):
        a, b = await self.client("ann"), await self.client("bob")
        tid = await self.kalah(a, b)
        whole = await a.req("EVENTS", tid, "0", "kinds=BOARD", "flags=M")
        board = next(i for i, l in enumerate(whole) if split(l)[3:4] == ["BOARD"])
        count = int(split(whole[board])[4])
        self.assertGreater(count, 6)
        await a.req("PAGE", "90")
        parts = await self.parts(a, "EVENTS", tid, "0", "kinds=BOARD", "flags=M")
        joined = [l for part in parts for l in part if l != "MORE"]
        self.assertEqual(joined, whole)
        # some part ends inside the body of the BOARD
        data = [l for l in whole if not is_more(l)]
        at = next(i for i, l in enumerate(data) if split(l)[3:4] == ["BOARD"])
        ends, total = [], 0
        for part in parts[:-1]:
            total += len(part) - 1
            ends.append(total)
        self.assertTrue(any(at < e < at + count for e in ends), (at, count, ends))
        items, final = parse(joined)
        self.assertEqual(kinds_of(items)[-1][1], "BOARD")
        self.assertEqual(final, whole[-1])

    async def test_a_move_reply_is_cut_like_any_other_and_the_move_stands(self):
        a, b = await self.client("ann"), await self.client("bob")
        tid = await self.kalah(a, b)
        await a.req("PAGE", "60")
        first = await a.req("MOVE", tid, "@6/BOARD,SOW/M", "3")
        self.assertEqual(first[-1], "MORE")
        await a.req("PAGE", "0")
        out = await a.req("EVENTS", tid, "6", "kinds=SOW")         # reads what happened and drops the rest
        self.assertTrue(any(split(l)[3:4] == ["SOW"] for l in out), out)
        self.assertEqual(split((await a.req("MORE"))[0])[:2], ["ERROR", "STATE"])


class Stopping(Wire):
    async def test_stop_with_nothing_outstanding_is_ok(self):
        c = await self.client("ann")
        self.assertEqual(await c.req("STOP"), ["OK"])
        self.assertEqual(await c.req("STOP"), ["OK"])
        c.send("STOP")
        c.send("STOP")
        self.assertEqual(await c.read_reply(), ["OK"])
        self.assertEqual(await c.read_reply(), ["OK"])

    async def test_stop_drops_a_cut_reply(self):
        c = await self.client("ann")
        await c.req("PAGE", "100")
        self.assertEqual((await c.req("GAMES"))[-1], "MORE")
        self.assertEqual(await c.req("STOP"), ["OK"])
        self.assertEqual(split((await c.req("MORE"))[0])[:2], ["ERROR", "STATE"])

    async def test_a_waiting_events_answers_at_once_when_another_line_comes(self):
        a, b = await self.client("ann"), await self.client("bob")
        tid = await self.kalah(a, b)
        started = time.monotonic()
        b.send("EVENTS", tid, "6", "kinds=CHAT", "wait=30")
        await asyncio.sleep(0.5)
        b.send("TIME")
        self.assertEqual(await b.read_reply(), ["OK\t6"])
        out = await b.read_reply()
        self.assertEqual(split(out[0])[0], "TIME")
        self.assertEqual(out[-1], "OK")
        self.assertLess(time.monotonic() - started, 5)

    async def test_a_waiting_events_answers_at_once_to_stop(self):
        a, b = await self.client("ann"), await self.client("bob")
        tid = await self.kalah(a, b)
        started = time.monotonic()
        b.send("EVENTS", tid, "6", "kinds=CHAT", "wait=30")
        await asyncio.sleep(0.5)
        b.send("STOP")
        self.assertEqual(await b.read_reply(), ["OK\t6"])         # the wait, as if its time had run out
        self.assertEqual(await b.read_reply(), ["OK"])            # then STOP's own reply
        self.assertLess(time.monotonic() - started, 5)
        self.assertEqual(split((await b.req("MORE"))[0])[:2], ["ERROR", "STATE"])

    async def test_a_wait_does_not_wait_when_an_event_is_already_there(self):
        a, b = await self.client("ann"), await self.client("bob")
        tid = await self.kalah(a, b)
        started = time.monotonic()
        items, final = parse(await b.req("EVENTS", tid, "5", "kinds=BOARD", "wait=30"))
        self.assertEqual(kinds_of(items), [(6, "BOARD")])
        self.assertLess(time.monotonic() - started, 3)

    async def test_a_request_that_changes_something_is_never_cancelled(self):
        a, b = await self.client("ann"), await self.client("bob")
        tid = await self.kalah(a, b)
        a.send("MOVE", tid, "3")
        a.send("STOP")
        self.assertEqual(await a.read_reply(), ["OK"])            # the move, first
        self.assertEqual(await a.read_reply(), ["OK"])            # then STOP
        items, final = parse(await b.req("EVENTS", tid, "6", "kinds=SOW"))
        self.assertEqual([k for _, k in kinds_of(items)], ["SOW"])

    async def test_a_move_sent_during_a_wait_ends_the_wait_and_is_played(self):
        a, b = await self.client("ann"), await self.client("bob")
        tid = await self.kalah(a, b)
        a.send("EVENTS", tid, "6", "kinds=CHAT", "wait=30")
        await asyncio.sleep(0.5)
        a.send("MOVE", tid, "@6/SOW", "3")
        self.assertEqual(await a.read_reply(), ["OK\t6"])         # the wait ends as if its time had run out
        items, final = parse(await a.read_reply())               # then the move, answered with its events
        self.assertEqual([k for _, k in kinds_of(items)], ["SOW"])
        self.assertEqual(split(final)[0], "OK")


class Lists(Wire):
    async def open_tables(self, who, n):
        for _ in range(n):
            out = await who.req("NEW", "mancala", "kalah")
            self.assertEqual(split(out[-1])[0], "OK", out)

    @staticmethod
    def tables(lines):
        return [l for l in lines if split(l)[0] == "TABLE"]

    @staticmethod
    def tag_of(lines):
        return next(int(split(l)[1]) for l in lines if split(l)[0] == "TAG")

    async def test_tag_gives_ok_equals_until_the_list_changes(self):
        a, b = await self.client("ann"), await self.client("bob")
        await self.open_tables(b, 2)
        first = await a.req("LIST", "open")
        self.assertEqual(len(self.tables(first)), 2)
        self.assertEqual(first[-2:], ["TAG\t1", "OK"])
        self.assertEqual(await a.req("LIST", "open", "tag=1"), ["OK\t="])
        self.assertEqual(await a.req("LIST", "open", "tag=1"), ["OK\t="])
        await self.open_tables(b, 1)
        out = await a.req("LIST", "open", "tag=1")
        self.assertEqual(len(self.tables(out)), 3)
        self.assertEqual(out[-2:], ["TAG\t2", "OK"])
        self.assertEqual(await a.req("LIST", "open", "tag=2"), ["OK\t="])

    async def test_a_tag_that_is_not_the_counter_gets_the_list_again(self):
        a, b = await self.client("ann"), await self.client("bob")
        await self.open_tables(b, 1)
        self.assertEqual((await a.req("LIST", "open"))[-2], "TAG\t1")
        out = await a.req("LIST", "open", "tag=77")           # a lost reply, or a reconnect
        self.assertEqual(len(self.tables(out)), 1)
        self.assertEqual(out[-2], "TAG\t2")

    async def test_the_tag_follows_the_filter(self):
        a, b = await self.client("ann"), await self.client("bob")
        out = await a.req("LIST", "open", "game=reversi")
        self.assertEqual(out, ["TAG\t1", "OK"])
        await self.open_tables(b, 2)                          # tables of another game
        self.assertEqual(await a.req("LIST", "open", "game=reversi", "tag=1"), ["OK\t="])
        out = await a.req("LIST", "open", "tag=0")
        self.assertEqual(len(self.tables(out)), 2)

    async def test_a_new_connection_has_no_record(self):
        a, b = await self.client("ann"), await self.client("bob")
        await self.open_tables(b, 1)
        self.assertEqual((await a.req("LIST", "open"))[-2], "TAG\t1")
        a2 = await Client.connect(self.port)
        self.addCleanup(a2.close)
        await a2.signin("ann")
        out = await a2.req("LIST", "open", "tag=1")           # the first query of this connection
        self.assertEqual(len(self.tables(out)), 1)
        self.assertEqual(out[-2], "TAG\t1")

    async def test_fields_choose_the_columns(self):
        a, b = await self.client("ann"), await self.client("bob")
        await self.open_tables(b, 2)
        out = await a.req("LIST", "open", "fields=id,game,fill,names")
        self.assertEqual(self.tables(out), ["TABLE\t2\tmancala/1\t0/2\t-,-", "TABLE\t1\tmancala/1\t0/2\t-,-"])
        out = await a.req("LIST", "open", "fields=names,id")
        self.assertEqual(self.tables(out)[0], "TABLE\t-,-\t2")
        out = await a.req("LIST", "open", "fields=id,vis,bot,integrity,turn")      # keyed fields that do not apply go
        self.assertEqual(self.tables(out)[0], "TABLE\t2\tturn=86400")
        out = await a.req("LIST", "open", "fields=id,bogus")
        self.assertEqual(split(out[0])[:2], ["ERROR", "SYNTAX"])
        out = await a.req("LIST", "open", "fields=")
        self.assertEqual(split(out[0])[:2], ["ERROR", "SYNTAX"])

    async def test_rows_cut_the_list_into_parts(self):
        a, b = await self.client("ann"), await self.client("bob")
        await self.open_tables(b, 5)
        out = await a.req("LIST", "open", "rows=2", "fields=id")
        self.assertEqual(out, ["TABLE\t5", "TABLE\t4", "TAG\t1", "MORE\t3"])
        out = await a.req("MORE")
        self.assertEqual(out, ["TABLE\t3", "TABLE\t2", "MORE\t1"])
        out = await a.req("MORE")
        self.assertEqual(out, ["TABLE\t1", "OK"])
        self.assertEqual(split((await a.req("MORE"))[0])[:2], ["ERROR", "STATE"])
        # the list, whole
        out = await a.req("LIST", "open", "fields=id", "rows=5")
        self.assertEqual(out, ["TABLE\t5", "TABLE\t4", "TABLE\t3", "TABLE\t2", "TABLE\t1", "TAG\t2", "OK"])
        for bad in ("0", "21", "x"):
            self.assertEqual(split((await a.req("LIST", "open", "rows=" + bad))[0])[:2], ["ERROR", "SYNTAX"], bad)

    async def test_rows_and_page_work_together(self):
        a, b = await self.client("ann"), await self.client("bob")
        await self.open_tables(b, 5)
        await a.req("PAGE", "60")
        parts = await self.parts(a, "LIST", "open", "rows=4", "fields=id,game")
        got = [l for part in parts for l in part if split(l)[0] == "TABLE"]
        self.assertEqual(got, ["TABLE\t%d\tmancala/1" % n for n in (5, 4, 3, 2, 1)])
        self.assertEqual(parts[-1][-1], "OK")

    async def test_wait_without_a_tag_is_error_syntax(self):
        a = await self.client("ann")
        for req in (("LIST", "open", "wait=5"), ("INVITATIONS", "wait=5"), ("WHO", "wait=5")):
            out = await a.req(*req)
            self.assertEqual(split(out[0])[:2], ["ERROR", "SYNTAX"], req)
        for opt in ("wait=0", "wait=31", "tag=65536", "tag=x"):
            out = await a.req("LIST", "open", "tag=1", opt)
            self.assertEqual(split(out[0])[:2], ["ERROR", "SYNTAX"], opt)

    async def test_wait_ends_on_a_change_of_the_lobby(self):
        a, b = await self.client("ann"), await self.client("bob")
        tag = self.tag_of(await a.req("LIST", "open"))
        started = time.monotonic()
        a.send("LIST", "open", "tag=%d" % tag, "wait=30")
        await asyncio.sleep(0.4)
        await self.open_tables(b, 1)
        out = await a.read_reply(timeout=10)
        self.assertEqual(len(self.tables(out)), 1)
        self.assertEqual(out[-2:], ["TAG\t%d" % (tag + 1), "OK"])
        self.assertLess(time.monotonic() - started, 8)

    async def test_wait_that_runs_out_is_ok_equals(self):
        a = await self.client("ann")
        tag = self.tag_of(await a.req("LIST", "open"))
        started = time.monotonic()
        out = await a.req("LIST", "open", "tag=%d" % tag, "wait=1")
        self.assertEqual(out, ["OK\t="])
        self.assertGreaterEqual(time.monotonic() - started, 0.9)

    async def test_wait_ends_at_once_for_another_line_and_for_stop(self):
        a = await self.client("ann")
        tag = self.tag_of(await a.req("LIST", "open"))
        for follow, reply in (("TIME", None), ("STOP", ["OK"])):
            started = time.monotonic()
            a.send("LIST", "open", "tag=%d" % tag, "wait=30")
            await asyncio.sleep(0.4)
            a.send(follow)
            self.assertEqual(await a.read_reply(), ["OK\t="])
            second = await a.read_reply()
            self.assertEqual(second[-1], "OK")
            if reply:
                self.assertEqual(second, reply)
            self.assertLess(time.monotonic() - started, 4)

    async def test_who_prefix_and_count(self):
        names = ("ann", "anna", "bob")
        cs = [await self.client(n) for n in names]
        out = await cs[0].req("WHO")
        self.assertEqual(sorted(split(l)[1] for l in out if split(l)[0] == "PLAYER"), list(names))
        self.assertTrue(all(re.match(r"^PLAYER\t\w+\tidle=\d+$", l) for l in out if split(l)[0] == "PLAYER"), out)
        out = await cs[0].req("WHO", "prefix=an")
        self.assertEqual(sorted(split(l)[1] for l in out if split(l)[0] == "PLAYER"), ["ann", "anna"])
        out = await cs[0].req("WHO", "prefix=AN")
        self.assertEqual(sorted(split(l)[1] for l in out if split(l)[0] == "PLAYER"), ["ann", "anna"])
        self.assertEqual(await cs[0].req("WHO", "count=1"), ["OK\t3"])
        self.assertEqual(await cs[0].req("WHO", "count=1", "prefix=an"), ["OK\t2"])
        self.assertEqual(await cs[0].req("WHO", "count=1", "prefix=zz"), ["OK\t0"])
        self.assertEqual(await cs[0].req("WHO", "prefix=zz"), ["TAG\t1", "OK"])

    async def test_who_tag_leaves_the_idle_seconds_out(self):
        a = await self.client("ann")
        b = await self.client("bob")
        first = await a.req("WHO")
        self.assertEqual(first[-2:], ["TAG\t1", "OK"])
        await asyncio.sleep(1.5)                              # bob's idle time is now a second or more
        self.assertEqual(await a.req("WHO", "tag=1"), ["OK\t="])
        await self.client("cy")
        out = await a.req("WHO", "tag=1")
        self.assertEqual(sorted(split(l)[1] for l in out if split(l)[0] == "PLAYER"), ["ann", "bob", "cy"])
        self.assertEqual(out[-2:], ["TAG\t2", "OK"])

    async def test_who_rows_and_wait(self):
        cs = [await self.client(n) for n in ("ann", "bob", "cy")]
        out = await cs[0].req("WHO", "rows=2")
        self.assertEqual(len([l for l in out if split(l)[0] == "PLAYER"]), 2)
        self.assertEqual(out[-2:], ["TAG\t1", "MORE\t1"])
        rest = await cs[0].req("MORE")
        self.assertEqual(len(rest), 2)
        self.assertEqual(split(rest[0])[0], "PLAYER")
        self.assertEqual(rest[1], "OK")
        cs[0].send("WHO", "tag=1", "wait=30", "rows=2")
        await asyncio.sleep(0.4)
        await self.client("dee")
        out = await cs[0].read_reply(timeout=10)
        self.assertEqual(out[-2:], ["TAG\t2", "MORE\t2"])

    async def test_invitations(self):
        a, b = await self.client("ann"), await self.client("bob")
        self.assertEqual(await a.req("INVITATIONS"), ["TAG\t1", "OK"])
        tid = split((await b.req("NEW", "mancala", "kalah"))[-1])[1]
        await b.req("JOIN", tid)
        self.assertEqual(await b.req("INVITE", tid, "ann"), ["OK"])
        out = await a.req("INVITATIONS", "tag=1")
        self.assertEqual(out, ["INVITATION\t%s\tmancala/1\tkalah\tbob\topen" % tid, "TAG\t2", "OK"])
        self.assertEqual(await a.req("INVITATIONS", "tag=2"), ["OK\t="])
        a.send("INVITATIONS", "tag=2", "wait=30")
        await asyncio.sleep(0.4)
        tid2 = split((await b.req("NEW", "mancala", "kalah"))[-1])[1]
        await b.req("JOIN", tid2)
        await b.req("INVITE", tid2, "ann", "1")
        out = await a.read_reply(timeout=10)
        self.assertEqual(len([l for l in out if split(l)[0] == "INVITATION"]), 2)
        self.assertIn("INVITATION\t%s\tmancala/1\tkalah\tbob\topen\tseat=1" % tid2, out)
        self.assertEqual(out[-2:], ["TAG\t3", "OK"])
        out = await a.req("INVITATIONS", "rows=1")
        self.assertEqual([split(l)[0] for l in out], ["INVITATION", "TAG", "MORE"])
        self.assertEqual(out[-1], "MORE\t1")
        rest = await a.req("MORE")
        self.assertEqual([split(l)[0] for l in rest], ["INVITATION", "OK"])


if __name__ == "__main__":
    unittest.main()
