"""A restart keeps every event, every stored board and the numbers, and a table that goes keeps its turn records
(docs/design/table-events.md, sections 2.10, 2.12 and 3.10).

The restart tests run `parlord` with a database file on a real port, stop it and start it again on the same
file. The retention tests run the core in this process and call its sweep.
"""
import os
import signal
import sqlite3
import tempfile
import unittest
from unittest import mock

import procs
from procs import free_port
from rig import Rig, core
from test_events_model import check_covers, kinds_of, parse, split
from wireclient import Client


class Restart(unittest.IsolatedAsyncioTestCase):
    def start(self):
        self.port = free_port()
        self.proc = procs.spawn("parlord", "--port", self.port, "--db", self.db, "--rate", "1000", "--burst", "1000",
                                "--turn-min", "1", "--sweep", "0.5", "--frontend-port", "0", "--auth", "none",
                                stderr=None)
        self.addCleanup(procs.stop, self.proc)

    def stop(self):
        procs.stop(self.proc, signal.SIGTERM)

    async def asyncSetUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.db = os.path.join(self.dir.name, "parlord.db")
        self.start()
        self.clients = []

    async def client(self, name):
        c = await Client.connect(self.port)
        self.clients.append(c)
        self.addCleanup(c.close)
        out = await c.signin(name)
        self.assertEqual(out[-1].split("\t")[0], "OK", out)
        return c

    def drop_clients(self):
        for c in self.clients:
            c.close()
        self.clients = []

    async def kalah(self):
        """The table of the design note at event 21, with the turn time of an hour."""
        a, b = await self.client("ann"), await self.client("bob")
        self.assertEqual(await a.req("NEW", "mancala", "kalah", "turn=1h"), ["OK\t1"])
        await a.req("JOIN", "1")
        await b.req("JOIN", "1")
        for c, move in ((a, "3"), (b, None), (a, "6"), (b, "2")):
            out = await (c.req("CHAT", "1", "nice") if move is None else c.req("MOVE", "1", move))
            self.assertEqual(out, ["OK"], out)
        return a, b

    async def test_every_event_and_number_come_back(self):
        a, b = await self.kalah()
        before = {who: await c.req("EVENTS", "1", "0", "flags=M") for who, c in (("ann", a), ("bob", b))}
        self.assertEqual(before["ann"][-1], "OK\t21")
        self.drop_clients()
        self.stop()
        self.start()
        a, b = await self.client("ann"), await self.client("bob")
        for who, c in (("ann", a), ("bob", b)):
            after = await c.req("EVENTS", "1", "0", "flags=M")
            self.assertEqual(len(after), len(before[who]))
            same = [(x, y) for x, y in zip(before[who], after) if x != y]
            self.assertTrue(all(x.startswith("CLK\t") and y.startswith("CLK\t") for x, y in same), same)
        # the numbers go on where they were
        items, final = parse(await b.req("MOVE", "1", "@21/BOARD,SOW", "5"))
        self.assertEqual(kinds_of(items), [(22, "SOW"), (25, "BOARD")])
        self.assertEqual(final, "OK\t25")

    async def test_a_client_that_holds_n_asks_again_and_gets_ok_n(self):
        a, b = await self.kalah()
        await b.req("MOVE", "1", "5")
        self.assertEqual(await a.req("EVENTS", "1", "25", "kinds=BOARD,CHAT", "flags=M"), ["OK\t25"])
        self.drop_clients()
        self.stop()
        self.start()
        a = await self.client("ann")
        self.assertEqual(await a.req("EVENTS", "1", "25", "kinds=BOARD,CHAT", "flags=M"), ["OK\t25"])
        self.assertEqual(split((await a.req("EVENTS", "1", "26"))[0])[:2], ["ERROR", "RANGE"])

    async def test_a_reply_that_was_lost_reads_the_move_as_events(self):
        a, b = await self.kalah()
        await b.req("MOVE", "1", "@21/BOARD,SOW,CHAT/M", "5")      # the core played it and the reply is gone
        self.drop_clients()
        self.stop()
        self.start()
        b = await self.client("bob")
        items, final = parse(await b.req("EVENTS", "1", "21", "kinds=BOARD,SOW,CHAT", "flags=M"))
        self.assertEqual(kinds_of(items), [(22, "SOW"), (25, "BOARD")])
        self.assertEqual(items[1][:3], ("range", 23, 24))
        self.assertEqual(final, "OK\t25")
        self.assertTrue(items[2][4])
        check_covers(self, items, 21, 25)

    async def test_the_clock_after_a_restart_is_the_remainder_of_the_stored_deadline(self):
        a, b = await self.kalah()
        items, _ = parse(await a.req("EVENTS", "1", "20", "kinds=BOARD"))
        before = next(split(l) for l in items[-1][4] if l.startswith("CLK\t"))
        self.assertEqual(before[3], "3600")
        self.drop_clients()
        self.stop()
        self.start()
        a = await self.client("ann")
        items, _ = parse(await a.req("EVENTS", "1", "20", "kinds=BOARD"))
        after = next(split(l) for l in items[-1][4] if l.startswith("CLK\t"))
        self.assertEqual((after[1], after[3]), (before[1], "3600"))
        self.assertLessEqual(int(after[2]), int(before[2]))            # time went on: the deadline did not start over
        self.assertGreater(int(after[2]), int(before[2]) - 60)

    async def test_the_quiet_seat_of_a_board_survives(self):
        a, b = await self.client("ann"), await self.client("bob")
        self.assertEqual(await a.req("NEW", "navalcombat", "classic"), ["OK\t1"])
        await a.req("JOIN", "1")
        await b.req("JOIN", "1")
        items, _ = parse(await a.req("MOVE", "1", "@6/BOARD", "a1-e1"))
        self.assertEqual(kinds_of(items), [(7, "BOARD")])
        self.assertEqual(await b.req("EVENTS", "1", "6", "kinds=BOARD"), ["EVENT\t1\t7\t-", "OK\t7"])
        self.drop_clients()
        self.stop()
        self.start()
        a, b = await self.client("ann"), await self.client("bob")
        self.assertEqual(await b.req("EVENTS", "1", "6", "kinds=BOARD"), ["EVENT\t1\t7\t-", "OK\t7"])
        items, _ = parse(await a.req("EVENTS", "1", "6", "kinds=BOARD"))
        self.assertEqual(kinds_of(items), [(7, "BOARD")])
        self.assertTrue(items[0][4])
        # the next placement after the restart is compared with the one before it
        items, _ = parse(await a.req("MOVE", "1", "@7/BOARD", "a2-d2"))
        self.assertEqual(kinds_of(items), [(8, "BOARD")])
        self.assertEqual(await b.req("EVENTS", "1", "7", "kinds=BOARD"), ["EVENT\t1\t8\t-", "OK\t8"])

    async def test_the_boards_table_has_one_row_for_each_board_event(self):
        a, b = await self.kalah()
        await b.req("MOVE", "1", "5")
        await b.req("RESIGN", "1")
        await a.req("NEW", "checkers", "american")
        await a.req("JOIN", "2")
        await b.req("JOIN", "2")
        await a.req("MOVE", "2", "11-15")
        await a.req("UNDO", "2")
        self.drop_clients()
        self.stop()
        db = sqlite3.connect(self.db)
        self.addCleanup(db.close)
        for tid in ("1", "2"):
            events = db.execute("SELECT seq, text FROM events WHERE table_id=? ORDER BY seq", (tid,)).fetchall()
            self.assertEqual([s for s, _ in events], list(range(1, len(events) + 1)))      # no number is skipped
            boards = [r[0] for r in db.execute("SELECT seq FROM boards WHERE table_id=? ORDER BY seq", (tid,))]
            self.assertEqual(boards, [s for s, text in events if text == "BOARD"])
            self.assertTrue(boards)
            self.assertEqual(db.execute("SELECT seq FROM tables WHERE id=?", (tid,)).fetchone()[0], len(events))
        text = dict(db.execute("SELECT seq, text FROM events WHERE table_id='1'"))
        self.assertEqual(text[1], "RULES")        # a bare word: the body is in the table's rule_lines
        self.assertEqual(text[10], "TURN")
        self.assertEqual(db.execute("SELECT COUNT(*) FROM turns WHERE table_id='1'").fetchone()[0], 4)
        self.assertEqual(db.execute("SELECT rule_lines FROM tables WHERE id='1'").fetchone()[0], '["BRD\\t6"]')

    async def test_a_resigned_table_still_has_its_final_board_after_a_restart(self):
        a, b = await self.kalah()
        await b.req("RESIGN", "1")
        self.drop_clients()
        self.stop()
        self.start()
        a = await self.client("ann")
        items, final = parse(await a.req("EVENTS", "1", "21", "kinds=END,BOARD"))
        self.assertEqual(kinds_of(items), [(22, "END"), (23, "BOARD")])
        self.assertEqual(items[0][3], ["resign", "1"])
        self.assertIn("S\tGame over: bob resigned", items[-1][4])
        self.assertEqual(final, "OK\t23")


class Retention(unittest.IsolatedAsyncioTestCase):
    """A table goes 24 hours after its game ended. Its events, boards and RULES go, and its turn records stay."""

    async def asyncSetUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.db = os.path.join(self.dir.name, "parlord.db")
        self.r = await Rig(db=self.db).start()
        self.addAsyncCleanup(self.r.stop)
        self.p = {n: await self.r.player(n) for n in ("ann", "bob", "cy")}

    async def played(self, *opts):
        out = await self.p["ann"].req("NEW", "mancala", "kalah", *opts)
        tid = out[-1].split("\t")[1]
        await self.p["ann"].ok("JOIN", tid)
        if "vis=private" in opts:
            await self.p["ann"].ok("INVITE", tid, "bob")
        await self.p["bob"].ok("JOIN", tid)
        await self.p["ann"].ok("MOVE", tid, "3")
        await self.p["bob"].ok("CHAT", tid, "nice")
        for who, move in (("ann", "6"), ("bob", "2"), ("bob", "5")):
            await self.p[who].ok("MOVE", tid, move)
        await self.p["bob"].ok("RESIGN", tid)
        return tid

    async def sweep(self):
        with mock.patch.object(core.Limits, "done_keep_secs", -1):
            await self.r.srv.sweep()

    def rows(self, sql, *args):
        return self.r.srv.store.db.execute(sql, args).fetchall()

    async def test_the_table_goes_with_its_events_boards_and_rules_and_its_turns_stay(self):
        tid = await self.played()
        self.assertTrue(self.rows("SELECT 1 FROM boards WHERE table_id=?", tid))
        self.assertEqual(self.rows("SELECT COUNT(*) FROM turns WHERE table_id=?", tid), [(4,)])
        self.assertNotEqual(self.rows("SELECT rule_lines FROM tables WHERE id=?", tid), [])
        await self.sweep()
        self.assertNotIn(tid, self.r.srv.tables)
        for sql in ("SELECT 1 FROM events WHERE table_id=?", "SELECT 1 FROM boards WHERE table_id=?",
                    "SELECT 1 FROM tables WHERE id=?", "SELECT 1 FROM tdata WHERE table_id=?"):
            self.assertEqual(self.rows(sql, tid), [], sql)
        self.assertEqual(self.rows("SELECT COUNT(*) FROM turns WHERE table_id=?", tid), [(4,)])

    async def test_a_table_that_is_not_over_stays(self):
        out = await self.p["ann"].req("NEW", "mancala", "kalah")
        tid = out[-1].split("\t")[1]
        await self.p["ann"].ok("JOIN", tid)
        await self.p["bob"].ok("JOIN", tid)
        await self.sweep()
        self.assertIn(tid, self.r.srv.tables)

    async def test_the_turns_of_a_table_that_is_gone_answer_events_with_kinds_turn(self):
        tid = await self.played()
        await self.sweep()
        out = await self.p["cy"].req("EVENTS", tid, "0", "kinds=TURN")
        items, final = parse(out)
        self.assertEqual(final, "OK\t24")                    # the number of the newest turn kept
        self.assertEqual(kinds_of(items), [(10, "TURN"), (15, "TURN"), (20, "TURN"), (24, "TURN")])
        self.assertEqual([it[:3] for it in items if it[0] == "range"],
                         [("range", 1, 9), ("range", 11, 14), ("range", 16, 19), ("range", 21, 23)])
        self.assertEqual([it[3][:2] for it in items if it[0] == "event"],
                         [["0", "ann"], ["0", "ann"], ["1", "bob"], ["1", "bob"]])
        self.assertTrue(all(it[4] and split(it[4][0])[0] == "MOVE" for it in items if it[0] == "event"), out)
        check_covers(self, items, 0, 24)
        # from the middle
        items, final = parse(await self.p["cy"].req("EVENTS", tid, "15", "kinds=TURN"))
        self.assertEqual(kinds_of(items), [(20, "TURN"), (24, "TURN")])
        self.assertEqual(items[0][:3], ("range", 16, 19))
        self.assertEqual(final, "OK\t24")
        # a client that has the newest one
        self.assertEqual(await self.p["cy"].req("EVENTS", tid, "24", "kinds=TURN"), ["OK\t24"])
        out = await self.p["cy"].req("EVENTS", tid, "25", "kinds=TURN")
        self.assertEqual(split(out[0])[:2], ["ERROR", "RANGE"])

    async def test_other_kinds_of_a_table_that_is_gone_are_one_range(self):
        tid = await self.played()
        await self.sweep()
        self.assertEqual(await self.p["ann"].req("EVENTS", tid, "0", "kinds=BOARD,CHAT"),
                         ["EVENT\t%s\t1..24\t-" % tid, "OK\t24"])

    async def test_a_table_with_no_turns_that_is_gone_is_no_such_table(self):
        out = await self.p["ann"].req("NEW", "mancala", "kalah")
        tid = out[-1].split("\t")[1]
        await self.r.srv.end_table(tid)
        self.assertEqual(split((await self.p["ann"].req("EVENTS", tid, "0"))[0])[:2], ["ERROR", "NOTABLE"])
        self.assertEqual(split((await self.p["ann"].req("EVENTS", "999", "0"))[0])[:2], ["ERROR", "NOTABLE"])

    async def test_a_stranger_at_a_private_table_that_is_gone_gets_error_private(self):
        tid = await self.played("vis=private")
        await self.sweep()
        out = await self.p["cy"].req("EVENTS", tid, "0", "kinds=TURN")
        self.assertEqual(split(out[0])[:2], ["ERROR", "PRIVATE"])
        self.assertEqual(len(out), 1)
        items, final = parse(await self.p["bob"].req("EVENTS", tid, "0", "kinds=TURN"))
        self.assertEqual(len(kinds_of(items)), 4)
        self.assertEqual(final, "OK\t%d" % kinds_of(items)[-1][0])       # the invitation made one more event

    async def test_the_program_and_machine_of_a_turn_go_only_to_those_who_may_see_them(self):
        await self.p["ann"].ok("IDENTIFY", "PROGRAM", "Prog 1")
        await self.p["ann"].ok("IDENTIFY", "MACHINE", "Mac 1")
        tid = await self.played()
        await self.sweep()
        out = await self.p["cy"].req("EVENTS", tid, "0", "kinds=TURN")        # public: everyone may
        self.assertIn("PROG\tProg 1", out)
        self.assertIn("MACH\tMac 1", out)


if __name__ == "__main__":
    unittest.main()
