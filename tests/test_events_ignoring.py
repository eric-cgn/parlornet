"""Ignoring and the event model (docs/design/table-events.md, sections 2.7 and 3.7).

A reader who ignores a speaker gets a placeholder where that speaker's chat line stood. The numbers never
skip, a waiting EVENTS does not wake for the line, and the other readers see the chat.
"""
import asyncio
import unittest

from test_events_model import Table, check_covers, hold, kinds_of, parse, split


class Ignoring(Table, unittest.IsolatedAsyncioTestCase):
    """A Kalah table at event 25 (ann in seat 0, bob in seat 1, cy watching). ann ignores cy."""

    async def asyncSetUp(self):
        await self.start("ann", "bob", "cy")
        self.tid = await self.new("ann", "mancala", "kalah")
        self.t = await self.seats(self.tid, "ann", "bob")
        await self.p["cy"].ok("WATCH", self.tid)
        await self.p["ann"].ok("MOVE", self.tid, "3")
        await self.p["bob"].ok("CHAT", self.tid, "nice")
        await self.p["ann"].ok("MOVE", self.tid, "6")
        await self.p["bob"].ok("MOVE", self.tid, "2")
        await self.p["bob"].ok("MOVE", self.tid, "5")
        self.assertEqual(self.t.seq, 25)
        self.assertEqual(await self.p["ann"].req("IGNORE", "ADD", "cy"), ["OK\tcy"])

    def read(self, who, n, *opts):
        return self.p[who].req("EVENTS", self.tid, str(n), *opts)

    async def test_an_ignored_line_is_a_placeholder_in_its_place(self):
        await self.p["cy"].ok("CHAT", self.tid, "gg")
        await self.p["bob"].ok("CHAT", self.tid, "hi")
        self.assertEqual(await self.read("ann", 25, "kinds=BOARD,CHAT"),
                         ["EVENT\t%s\t26\t-" % self.tid, "EVENT\t%s\t27\tCHAT\t1\thi" % self.tid, "OK\t27"])

    async def test_the_other_readers_see_the_chat(self):
        await self.p["cy"].ok("CHAT", self.tid, "gg")
        await self.p["bob"].ok("CHAT", self.tid, "hi")
        for who in ("bob", "cy"):
            self.assertEqual(await self.read(who, 25, "kinds=CHAT"),
                             ["EVENT\t%s\t26\tCHAT\t-\tgg" % self.tid, "EVENT\t%s\t27\tCHAT\t1\thi" % self.tid,
                              "OK\t27"], who)

    async def test_the_numbers_never_skip(self):
        for text in ("one", "two", "three"):
            await self.p["cy"].ok("CHAT", self.tid, text)
        await self.p["bob"].ok("CHAT", self.tid, "four")
        await self.p["cy"].ok("CHAT", self.tid, "five")
        for opts in ((), ("kinds=CHAT",), ("kinds=BOARD,CHAT", "flags=ML2"), ("kinds=*",)):
            for n in (0, 12, 24, 25, 27):
                items, final = parse(await self.read("ann", n, *opts))
                self.assertEqual(final, "OK\t30")
                check_covers(self, items, n, 30)
        # the run of ignored lines is one range, and the chat after it stays
        items, _ = parse(await self.read("ann", 25, "kinds=CHAT"))
        self.assertEqual([it[:3] for it in items if it[0] == "range"], [("range", 26, 28), ("range", 30, 30)])
        self.assertEqual(kinds_of(items), [(29, "CHAT")])

    async def test_kinds_chat_for_an_ignoring_reader_gets_the_placeholder_where_the_ignored_line_stood(self):
        await self.p["bob"].ok("CHAT", self.tid, "hello")
        await self.p["cy"].ok("CHAT", self.tid, "gg")
        self.assertEqual(await self.read("ann", 12, "kinds=CHAT"),
                         ["EVENT\t%s\t13..25\t-" % self.tid, "EVENT\t%s\t26\tCHAT\t1\thello" % self.tid,
                          "EVENT\t%s\t27\t-" % self.tid, "OK\t27"])
        # read from the start: the old chat of bob and the placeholder for cy
        items, _ = parse(await self.read("ann", 0, "kinds=CHAT"))
        self.assertEqual(kinds_of(items), [(12, "CHAT"), (26, "CHAT")])
        self.assertEqual(items[-1], ("range", 27, 27))

    async def test_a_waiting_request_does_not_wake_for_an_ignored_line(self):
        hold(self.p["ann"])
        wait = asyncio.ensure_future(self.read("ann", 25, "kinds=BOARD,CHAT", "wait=20"))
        await asyncio.sleep(0.2)
        await self.p["cy"].ok("CHAT", self.tid, "gg")
        await asyncio.sleep(0.4)
        self.assertFalse(wait.done())
        await self.p["cy"].ok("CHAT", self.tid, "gg again")
        await asyncio.sleep(0.2)
        self.assertFalse(wait.done())
        await self.p["bob"].ok("CHAT", self.tid, "hi")
        items, final = parse(await asyncio.wait_for(wait, 5))
        self.assertEqual(final, "OK\t28")
        self.assertEqual(items[0][:3], ("range", 26, 27))
        self.assertEqual(kinds_of(items), [(28, "CHAT")])

    async def test_a_waiting_request_that_runs_out_after_ignored_lines_still_accounts_for_them(self):
        hold(self.p["ann"])
        wait = asyncio.ensure_future(self.read("ann", 25, "kinds=CHAT", "wait=1"))
        await asyncio.sleep(0.2)
        await self.p["cy"].ok("CHAT", self.tid, "gg")
        items, final = parse(await asyncio.wait_for(wait, 5))
        self.assertEqual((items, final), ([("range", 26, 26)], "OK\t26"))

    async def test_a_waiting_request_of_a_reader_who_ignores_nobody_wakes(self):
        hold(self.p["bob"])
        wait = asyncio.ensure_future(self.read("bob", 25, "kinds=CHAT", "wait=20"))
        await asyncio.sleep(0.2)
        await self.p["cy"].ok("CHAT", self.tid, "gg")
        items, final = parse(await asyncio.wait_for(wait, 5))
        self.assertEqual(kinds_of(items), [(26, "CHAT")])

    async def test_a_move_reply_has_the_placeholder_too(self):
        await self.p["cy"].ok("CHAT", self.tid, "gg")
        await self.p["bob"].ok("CHAT", self.tid, "hi")
        items, final = parse(await self.p["ann"].req("MOVE", self.tid, "@25/CHAT", "1"))
        self.assertEqual(final, "OK\t%d" % self.t.seq)
        self.assertEqual(kinds_of(items), [(27, "CHAT")])
        self.assertEqual(items[0][:3], ("range", 26, 26))
        check_covers(self, items, 25, self.t.seq)

    async def test_the_ignored_player_is_told_nothing(self):
        before = self.t.seq
        await self.p["cy"].ok("CHAT", self.tid, "gg")
        self.assertEqual(self.t.seq, before + 1)
        out = await self.read("cy", before, "kinds=CHAT")
        self.assertEqual(out, ["EVENT\t%s\t%d\tCHAT\t-\tgg" % (self.tid, before + 1), "OK\t%d" % (before + 1)])
        self.assertEqual([e.split("\t")[0] for s, e in self.t.events[-1:]], ["CHAT"])
        self.assertEqual(await self.p["cy"].req("IGNORE", "LIST"), ["OK\t0"])

    async def test_ignoring_changes_nothing_for_other_kinds(self):
        await self.p["cy"].ok("CHAT", self.tid, "gg")
        mine = await self.read("ann", 0, "kinds=BOARD,RULES")
        theirs = await self.read("cy", 0, "kinds=BOARD,RULES")
        self.assertEqual(parse(mine)[0][:1], parse(theirs)[0][:1])
        self.assertEqual(kinds_of(parse(mine)[0]), kinds_of(parse(theirs)[0]))
        self.assertEqual(mine[-1], "OK\t26")

    async def test_an_ignore_list_is_the_readers_own(self):
        await self.p["cy"].ok("IGNORE", "ADD", "bob")
        await self.p["bob"].ok("CHAT", self.tid, "hi")
        await self.p["cy"].ok("CHAT", self.tid, "yo")
        self.assertEqual(await self.read("cy", 25, "kinds=CHAT"),
                         ["EVENT\t%s\t26\t-" % self.tid, "EVENT\t%s\t27\tCHAT\t-\tyo" % self.tid, "OK\t27"])
        self.assertEqual(await self.read("bob", 25, "kinds=CHAT"),
                         ["EVENT\t%s\t26\tCHAT\t1\thi" % self.tid, "EVENT\t%s\t27\tCHAT\t-\tyo" % self.tid, "OK\t27"])


if __name__ == "__main__":
    unittest.main()
