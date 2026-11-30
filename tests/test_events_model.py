"""The event model on real tables, in this process (docs/design/table-events.md, sections 2 and 3).

The tests drive the core through tests/rig.py: a Mancala (Kalah) table that follows the flows of section 3, a
Checkers table for staged turns, tables that end in each way, a Naval Combat table for the boards a seat does
not see, and tables that are marked integrity=false or are private.
"""
import asyncio
import time
import unittest

from rig import Rig

FINALS = ("OK", "ERROR", "ASK", "MORE")


def split(line):
    return line.split("\t")


def is_final(line):
    return split(line)[0] in FINALS


def parse(lines):
    """The lines of a reply -> (items, final). An item is ("range", first, last) or
    ("event", seq, kind, fields, body), with the fields after the kind and the body lines of the event that
    carries them. The reply's last line is final."""
    items, i = [], 0
    while not is_final(lines[i]):
        f = split(lines[i])
        assert f[0] == "EVENT" and len(f) >= 4, lines[i]
        if f[3] == "-":
            first, _, last = f[2].partition("..")
            items.append(("range", int(first), int(last or first)))
            i += 1
            continue
        kind, rest = f[3], f[4:]
        count = 0
        if kind in ("BOARD", "RULES") and rest:
            count = int(rest[0])
        elif kind == "TURN":
            count = int(rest[-1])
        body = lines[i + 1:i + 1 + count]
        assert len(body) == count and not any(is_final(b) or split(b)[0] == "EVENT" for b in body), lines
        items.append(("event", int(f[2]), kind, rest, body))
        i += 1 + count
    assert i == len(lines) - 1, lines
    return items, lines[i]


def check_covers(test, items, n, last):
    """The items cover n + 1 to last exactly once, in order."""
    at = n + 1
    for it in items:
        first, end = (it[1], it[2]) if it[0] == "range" else (it[1], it[1])
        test.assertEqual(first, at, items)
        test.assertGreaterEqual(end, first, items)
        at = end + 1
    test.assertEqual(at, last + 1, items)


def kinds_of(items):
    return [(it[1], it[2]) for it in items if it[0] == "event"]


def hold(p):
    """Give a connection a reader that never gets a line, so a request with wait= can wait in this process."""
    async def never():
        await asyncio.Event().wait()
    p.sess.read = never


def legal_moves(body):
    return [split(l)[1:] for l in body if split(l)[0] == "M"]


class Table:
    """The setup helpers of one test class: a rig and a few players."""

    async def start(self, *names):
        self.r = await Rig().start()
        self.addAsyncCleanup(self.r.stop)
        self.p = {n: await self.r.player(n) for n in names}
        return self.p

    async def new(self, owner, game, rules, *opts):
        out = await self.p[owner].req("NEW", game, rules, *opts)
        self.assertEqual(split(out[-1])[0], "OK", out)
        return split(out[-1])[1]

    async def seats(self, tid, *names):
        for n in names:
            await self.p[n].ok("JOIN", tid)
        return self.r.srv.tables[tid]


class Kalah(Table, unittest.IsolatedAsyncioTestCase):
    """The table of section 3: ann in seat 0, bob in seat 1 and cy watching, at event 21."""

    async def asyncSetUp(self):
        await self.start("ann", "bob", "cy")
        self.tid = await self.new("ann", "mancala", "kalah")
        self.t = await self.seats(self.tid, "ann", "bob")
        await self.p["cy"].ok("WATCH", self.tid)
        await self.p["ann"].ok("MOVE", self.tid, "3")
        await self.p["bob"].ok("CHAT", self.tid, "nice")
        await self.p["ann"].ok("MOVE", self.tid, "6")
        await self.p["bob"].ok("MOVE", self.tid, "2")
        self.assertEqual(self.t.seq, 21)

    def read(self, who, n, *opts):
        return self.p[who].req("EVENTS", self.tid, str(n), *opts)

    # ---- the first events ------------------------------------------------------------------------------
    async def test_the_first_event_is_rules_with_its_body(self):
        rules = await self.p["ann"].ok("RULES", "mancala", "kalah")
        items, final = parse(await self.read("ann", 0, "kinds=RULES"))
        self.assertEqual(kinds_of(items), [(1, "RULES")])
        self.assertEqual(items[0][3], [str(len(rules))])
        self.assertEqual(items[0][4], [l.split("\t", 1)[1] for l in rules])    # the lines of RULE, without the name
        check_covers(self, items, 0, 21)
        self.assertEqual(final, "OK\t21")

    async def test_a_table_is_read_only_by_those_at_it(self):
        dee = await self.r.player("dee")
        self.assertEqual((await dee.req("EVENTS", self.tid, "0"))[0].split("\t")[:2], ["ERROR", "NOTAT"])

    async def test_no_board_before_the_game_starts(self):
        tid = await self.new("ann", "mancala", "kalah")
        await self.p["ann"].ok("JOIN", tid)
        items, final = parse(await self.p["ann"].req("EVENTS", tid, "0", "kinds=BOARD,START"))
        self.assertEqual(items, [("range", 1, 2)])
        self.assertEqual(final, "OK\t2")
        await self.p["bob"].ok("JOIN", tid)
        items, final = parse(await self.p["ann"].req("EVENTS", tid, "2", "kinds=START,BOARD"))
        self.assertEqual([(s, k) for s, k in kinds_of(items)], [(4, "START"), (6, "BOARD")])
        self.assertEqual(items[0], ("range", 3, 3))
        self.assertEqual(items[2], ("range", 5, 5))
        self.assertTrue(items[-1][4])        # the first BOARD carries its lines
        self.assertEqual(final, "OK\t6")

    # ---- section 3.1: entering a game ------------------------------------------------------------------
    async def test_entering_a_game(self):
        items, final = parse(await self.read("bob", 0, "kinds=BOARD,CHAT", "flags=ML4"))
        self.assertEqual(final, "OK\t21")
        self.assertEqual([it[:3] for it in items if it[0] == "range"], [("range", 1, 10), ("range", 13, 20)])
        self.assertEqual(kinds_of(items), [(11, "BOARD"), (12, "CHAT"), (21, "BOARD")])
        self.assertEqual(items[1], ("event", 11, "BOARD", [], []))               # a marker: the chat comes after it
        self.assertEqual(items[2][3:], (["1", "nice"], []))
        board = items[4]
        self.assertEqual(board[1], 21)
        self.assertEqual(board[3], [str(len(board[4]))])
        self.assertTrue(any(split(l)[0] == "CLK" for l in board[4]))
        self.assertEqual(split(board[4][-1])[0], "M")                            # bob's legal moves close the body
        self.assertTrue(legal_moves(board[4]))
        check_covers(self, items, 0, 21)

    async def test_a_client_that_asks_for_the_rules_gets_them_as_the_first_event(self):
        items, final = parse(await self.read("bob", 0, "kinds=RULES,BOARD"))
        self.assertEqual(kinds_of(items), [(1, "RULES"), (21, "BOARD")])
        self.assertEqual(items[1], ("range", 2, 20))
        self.assertEqual(final, "OK\t21")

    async def test_the_window_keeps_the_rules_and_the_newest_board(self):
        items, final = parse(await self.read("bob", 0, "kinds=RULES,BOARD,CHAT", "flags=L2"))
        self.assertEqual(kinds_of(items), [(1, "RULES"), (12, "CHAT"), (21, "BOARD")])
        self.assertEqual([it[:3] for it in items if it[0] == "range"], [("range", 2, 11), ("range", 13, 20)])
        check_covers(self, items, 0, 21)
        items, _ = parse(await self.read("bob", 0, "kinds=BOARD,CHAT", "flags=L1"))
        self.assertEqual(kinds_of(items), [(21, "BOARD")])
        self.assertEqual(items[0], ("range", 1, 20))

    # ---- section 3.2 and 3.3: following with wait ------------------------------------------------------
    async def test_following_with_wait_gets_the_events_after_n(self):
        hold(self.p["ann"])
        items, final = parse(await self.read("ann", 16, "kinds=BOARD,SOW,CHAT", "wait=20"))      # the events are there
        self.assertEqual(kinds_of(items), [(17, "SOW"), (21, "BOARD")])
        self.assertEqual(items[1][:3], ("range", 18, 20))
        self.assertEqual(final, "OK\t21")

    async def test_a_wait_answers_when_the_move_is_played(self):
        hold(self.p["ann"])
        wait = asyncio.ensure_future(self.read("ann", 21, "kinds=BOARD,SOW,CHAT", "wait=20"))
        await asyncio.sleep(0.2)
        self.assertFalse(wait.done())
        started = time.monotonic()
        await self.p["bob"].ok("MOVE", self.tid, "5")
        items, final = parse(await asyncio.wait_for(wait, 5))
        self.assertLess(time.monotonic() - started, 2)
        self.assertEqual(kinds_of(items), [(22, "SOW"), (25, "BOARD")])
        self.assertEqual(items[1][:3], ("range", 23, 24))
        self.assertEqual(final, "OK\t25")

    async def test_a_wait_that_runs_out_answers_ok_n(self):
        hold(self.p["ann"])
        started = time.monotonic()
        out = await self.read("ann", 21, "kinds=BOARD,CHAT", "wait=1")
        self.assertEqual(out, ["OK\t21"])
        self.assertGreaterEqual(time.monotonic() - started, 0.9)

    async def test_a_wait_does_not_wake_for_a_kind_it_did_not_ask_for(self):
        hold(self.p["ann"])
        wait = asyncio.ensure_future(self.read("ann", 21, "kinds=CHAT", "wait=20"))
        await asyncio.sleep(0.2)
        await self.p["bob"].ok("MOVE", self.tid, "5")           # events and a BOARD, no chat
        await asyncio.sleep(0.3)
        self.assertFalse(wait.done())
        await self.p["bob"].ok("CHAT", self.tid, "ok")
        items, final = parse(await asyncio.wait_for(wait, 5))
        self.assertEqual(kinds_of(items), [(26, "CHAT")])
        self.assertEqual(items[0], ("range", 22, 25))
        self.assertEqual(final, "OK\t26")

    # ---- section 3.4: the player's own move ------------------------------------------------------------
    async def test_the_players_own_move_with_a_read_word(self):
        out = await self.p["bob"].req("MOVE", self.tid, "@21/BOARD,SOW,CHAT/M", "5")
        items, final = parse(out)
        self.assertEqual(final, "OK\t25")
        self.assertEqual(kinds_of(items), [(22, "SOW"), (25, "BOARD")])
        self.assertEqual(items[1][:3], ("range", 23, 24))
        body = items[2][4]
        self.assertFalse(legal_moves(body), "bob moved, so it is ann's turn and bob has no moves")
        self.assertIn("W\t0", body)
        items, _ = parse(await self.read("ann", 21, "kinds=BOARD", "flags=M"))
        self.assertTrue(legal_moves(items[-1][4]), "ann has the move")
        check_covers(self, items, 21, 25)

    async def test_a_move_without_a_read_word_is_a_plain_ok(self):
        self.assertEqual(await self.p["bob"].req("MOVE", self.tid, "5"), ["OK"])

    async def test_a_refused_move_gives_error_illegal_and_changes_nothing(self):
        before = (self.t.seq, list(self.t.events))
        out = await self.p["bob"].req("MOVE", self.tid, "@21/BOARD,SOW,CHAT/M", "9")
        self.assertEqual(len(out), 1)
        self.assertEqual(split(out[0])[:2], ["ERROR", "ILLEGAL"])
        out = await self.p["bob"].req("MOVE", self.tid, "@21", "0")        # an empty pit
        self.assertEqual(len(out), 1)
        self.assertEqual(split(out[0])[:2], ["ERROR", "ILLEGAL"])
        self.assertEqual((self.t.seq, list(self.t.events)), before)
        items, final = parse(await self.read("bob", 21))
        self.assertEqual((items, final), ([], "OK\t21"))

    async def test_a_read_word_past_the_newest_event_is_error_range(self):
        out = await self.p["bob"].req("MOVE", self.tid, "@99/BOARD", "5")
        self.assertEqual(split(out[0])[:2], ["ERROR", "RANGE"])
        self.assertEqual(self.t.seq, 21)

    async def test_an_n_past_the_newest_event_is_error_range(self):
        for n in (22, 999):
            out = await self.read("ann", n)
            self.assertEqual(len(out), 1)
            self.assertEqual(split(out[0])[:2], ["ERROR", "RANGE"])

    async def test_asking_again_with_the_same_n_gets_the_same_lines(self):
        for opts in (("kinds=BOARD,CHAT", "flags=M"), (), ("kinds=-",), ("kinds=CHAT",), ("flags=ML3",)):
            for who in ("ann", "bob", "cy"):
                self.assertEqual(await self.read(who, 12, *opts), await self.read(who, 12, *opts), (who, opts))

    async def test_a_lost_reply_is_read_as_events(self):
        await self.p["bob"].ok("MOVE", self.tid, "@21/BOARD,SOW,CHAT/M", "5")      # the reply is lost: n is still 21
        items, final = parse(await self.read("bob", 21, "kinds=BOARD,SOW,CHAT", "flags=M"))
        self.assertEqual(kinds_of(items), [(22, "SOW"), (25, "BOARD")])
        self.assertEqual(final, "OK\t25")

    async def test_a_move_that_the_board_follows_has_a_board_after_its_turn_record(self):
        await self.p["bob"].ok("MOVE", self.tid, "5")
        seqs = [(s, e.split("\t")[0]) for s, e in self.t.events if s > 21]
        self.assertEqual(seqs, [(22, "SOW"), (23, "NEXT"), (24, "TURN"), (25, "BOARD")])

    async def test_a_watcher_gets_no_legal_moves(self):
        items, _ = parse(await self.read("cy", 0, "kinds=BOARD", "flags=M"))
        board = items[-1]
        self.assertEqual(board[1], 21)
        self.assertFalse(legal_moves(board[4]))
        self.assertTrue(any(split(l)[0] == "S" for l in board[4]))

    # ---- kinds and OK seq ------------------------------------------------------------------------------
    async def test_kinds_dash_is_one_range(self):
        self.assertEqual(await self.read("ann", 0, "kinds=-"), ["EVENT\t%s\t1..21\t-" % self.tid, "OK\t21"])
        self.assertEqual(await self.read("ann", 17, "kinds=-"), ["EVENT\t%s\t18..21\t-" % self.tid, "OK\t21"])
        self.assertEqual(await self.read("ann", 21, "kinds=-"), ["OK\t21"])

    async def test_ok_seq_is_the_newest_number_whatever_the_kinds(self):
        for opts in ((), ("kinds=CHAT",), ("kinds=NOSUCH",), ("kinds=-",), ("kinds=*",), ("kinds=BOARD", "flags=M")):
            items, final = parse(await self.read("ann", 5, *opts))
            self.assertEqual(final, "OK\t21", opts)
            check_covers(self, items, 5, 21)
        self.assertEqual(await self.read("ann", 21, "kinds=CHAT"), ["OK\t21"])

    async def test_an_unknown_kind_matches_nothing(self):
        self.assertEqual(await self.read("ann", 0, "kinds=NOSUCH"), ["EVENT\t%s\t1..21\t-" % self.tid, "OK\t21"])

    async def test_a_run_of_boards_is_one_body_at_its_end(self):
        items, _ = parse(await self.read("ann", 5, "kinds=BOARD"))
        self.assertEqual(items[0][:3], ("range", 6, 20))
        self.assertEqual(kinds_of(items), [(21, "BOARD")])
        self.assertTrue(items[1][4])
        items, _ = parse(await self.read("ann", 5, "kinds=BOARD,CHAT"))
        self.assertEqual(kinds_of(items), [(11, "BOARD"), (12, "CHAT"), (21, "BOARD")])      # board 11 stays a marker
        self.assertFalse(items[1][4])
        self.assertTrue(items[-1][4])

    async def test_a_client_that_holds_the_newest_board_gets_no_body_again(self):
        self.assertEqual(await self.read("ann", 21, "kinds=BOARD", "flags=M"), ["OK\t21"])

    # ---- the INTEGRITY event and the CLIENT text -------------------------------------------------------
    async def test_the_integrity_event_is_followed_by_a_board_while_a_game_runs(self):
        ext = await self.r.player("ann", frontend="web")
        await ext.ok("INTEGRITY", self.tid, "false", "a program receives the racks")
        self.assertEqual([e.split("\t")[0] for s, e in self.t.events if s > 21], ["INTEGRITY", "BOARD"])
        items, _ = parse(await self.read("bob", 21))
        self.assertEqual(kinds_of(items), [(22, "INTEGRITY"), (23, "BOARD")])
        self.assertEqual(items[0][3], ["false", "a program receives the racks"])
        self.assertIn("INTEGRITY\tfalse\ta program receives the racks", items[-1][4])
        await ext.ok("INTEGRITY", self.tid, "false", "another reason")         # marked already: nothing new
        self.assertEqual(self.t.seq, 23)

    async def test_the_integrity_event_before_the_game_has_no_board(self):
        tid = await self.new("ann", "mancala", "kalah")
        await self.p["ann"].ok("JOIN", tid)
        ext = await self.r.player("ann", frontend="web")
        await ext.ok("INTEGRITY", tid, "false", "a program receives the racks")
        t = self.r.srv.tables[tid]
        self.assertEqual([e.split("\t")[0] for s, e in t.events], ["RULES", "JOIN", "INTEGRITY"])
        await self.p["bob"].ok("JOIN", tid)
        self.assertEqual([e.split("\t")[0] for s, e in t.events][-3:], ["START", "NEXT", "BOARD"])

    async def test_client_text_is_cut_for_a_reader_who_may_not_see_it(self):
        ann, bob, cy = self.p["ann"], self.p["bob"], self.p["cy"]
        await ann.ok("IDENTIFY", "PROGRAM", "Prog 1")
        tid = await self.new("ann", "mancala", "kalah", "vis=private")
        await ann.ok("JOIN", tid)
        await ann.ok("INVITE", tid, "bob")
        await ann.ok("INVITE", tid, "cy")
        await cy.ok("WATCH", tid)
        await bob.ok("JOIN", tid)
        mine = await ann.req("EVENTS", tid, "0", "kinds=CLIENT")
        self.assertIn("EVENT\t%s\t3\tCLIENT\t0\twith Prog 1" % tid, mine)
        theirs = await cy.req("EVENTS", tid, "0", "kinds=CLIENT")
        self.assertIn("EVENT\t%s\t3\tCLIENT\t0" % tid, theirs)
        self.assertFalse(any("Prog 1" in l for l in theirs), theirs)
        items, _ = parse(await cy.req("EVENTS", tid, "0", "kinds=BOARD", "flags=C"))
        self.assertFalse(any(split(l)[0] == "CLIENT" for l in items[-1][4]))
        items, _ = parse(await ann.req("EVENTS", tid, "0", "kinds=BOARD", "flags=C"))
        self.assertTrue(any(split(l)[0] == "CLIENT" for l in items[-1][4]))


class PublicClient(Table, unittest.IsolatedAsyncioTestCase):
    async def test_client_text_at_a_public_table_is_for_everyone(self):
        await self.start("ann", "cy")
        await self.p["ann"].ok("IDENTIFY", "PROGRAM", "Prog 1")
        tid = await self.new("ann", "mancala", "kalah")
        await self.p["ann"].ok("JOIN", tid)
        await self.p["cy"].ok("WATCH", tid)
        out = await self.p["cy"].req("EVENTS", tid, "0", "kinds=CLIENT")
        self.assertIn("EVENT\t%s\t3\tCLIENT\t0\twith Prog 1" % tid, out)


class StagedTurns(Table, unittest.IsolatedAsyncioTestCase):
    """Checkers: every step, an undo and the end of the turn each make a BOARD."""

    async def asyncSetUp(self):
        await self.start("ann", "bob")
        self.tid = await self.new("ann", "checkers", "american")
        self.t = await self.seats(self.tid, "ann", "bob")

    def kinds_since(self, n):
        return [e.split("\t")[0] for s, e in self.t.events if s > n]

    async def test_every_step_makes_a_board_including_undo(self):
        ann = self.p["ann"]
        n = self.t.seq
        items, final = parse(await ann.req("MOVE", self.tid, "@%d/STEP,BOARD" % n, "11-15"))
        self.assertEqual(final, "OK\tdone\t%d" % (n + 2))
        self.assertEqual(kinds_of(items), [(n + 1, "STEP"), (n + 2, "BOARD")])
        self.assertTrue(items[1][4])
        n = self.t.seq
        items, final = parse(await ann.req("UNDO", self.tid, "@%d/UNDO,BOARD" % n))
        self.assertEqual(final, "OK\tmore\t%d" % (n + 2))
        self.assertEqual(kinds_of(items), [(n + 1, "UNDO"), (n + 2, "BOARD")])
        n = self.t.seq
        items, final = parse(await ann.req("MOVE", self.tid, "@%d/BOARD" % n, "11-15"))
        self.assertEqual(final, "OK\tdone\t%d" % (n + 2))
        self.assertEqual(self.kinds_since(0)[-6:], ["STEP", "BOARD", "UNDO", "BOARD", "STEP", "BOARD"])

    async def test_ending_the_turn_makes_a_board_after_the_turn_record(self):
        ann = self.p["ann"]
        await ann.ok("MOVE", self.tid, "11-15")
        n = self.t.seq
        items, final = parse(await ann.req("END", self.tid, "@%d/NEXT,TURN,BOARD" % n))
        self.assertEqual(final, "OK\t%d" % (n + 3))
        self.assertEqual(kinds_of(items), [(n + 1, "NEXT"), (n + 2, "TURN"), (n + 3, "BOARD")])
        self.assertEqual(self.kinds_since(n), ["NEXT", "TURN", "BOARD"])
        turn = items[1]
        self.assertEqual(turn[3][:2], ["0", "ann"])
        self.assertEqual(turn[4][0].split("\t")[0], "MOVE")

    async def test_a_staged_step_needs_the_board_before_the_next_step(self):
        ann = self.p["ann"]
        for step in range(3):
            before = self.t.seq
            lines = await ann.req("EVENTS", self.tid, "0", "kinds=BOARD", "flags=M")
            items, _ = parse(lines)
            moves = legal_moves(items[-1][4])
            self.assertTrue(moves)
            await ann.ok("MOVE", self.tid, *moves[0])
            self.assertEqual(self.t.events[-1][1], "BOARD")
            self.assertEqual(self.t.seq, before + 2)
            await ann.ok("END", self.tid)
            self.assertEqual(self.t.events[-1][1], "BOARD")
            bob_lines = await self.p["bob"].req("EVENTS", self.tid, "0", "kinds=BOARD", "flags=M")
            bob_moves = legal_moves(parse(bob_lines)[0][-1][4])
            self.assertTrue(bob_moves)
            await self.p["bob"].ok("MOVE", self.tid, *bob_moves[0])
            await self.p["bob"].ok("END", self.tid)
        self.assertEqual(self.t.events[-1][1], "BOARD")


class Backgammon(Table, unittest.IsolatedAsyncioTestCase):
    async def test_a_board_after_every_step_and_undo(self):
        await self.start("ann", "bob")
        tid = await self.new("ann", "backgammon", "standard")
        t = await self.seats(tid, "ann", "bob")
        mover = self.p["ann" if t.turn_seat == 0 else "bob"]
        items, _ = parse(await mover.req("EVENTS", tid, "0", "kinds=BOARD", "flags=M"))
        moves = legal_moves(items[-1][4])
        self.assertTrue(moves)
        n = t.seq
        out = await mover.req("MOVE", tid, "@%d/BOARD" % n, *moves[0])
        items, final = parse(out)
        self.assertEqual(split(final)[0], "OK")
        self.assertIn(split(final)[1], ("more", "done"))
        self.assertEqual(split(final)[-1], str(t.seq))
        self.assertEqual(kinds_of(items)[-1], (t.seq, "BOARD"))
        self.assertEqual(t.events[-1][1], "BOARD")
        n = t.seq
        items, final = parse(await mover.req("UNDO", tid, "@%d/BOARD" % n))
        self.assertEqual(kinds_of(items), [(n + 2, "BOARD")])
        self.assertEqual(items[0][:3], ("range", n + 1, n + 1))
        self.assertEqual(final, "OK\tmore\t%d" % (n + 2))


class EndedGames(Table, unittest.IsolatedAsyncioTestCase):
    """END is followed by a BOARD whose lines say that the game is over, whoever ended it."""

    async def start_checkers(self):
        await self.start("ann", "bob")
        self.tid = await self.new("ann", "checkers", "american")
        self.t = await self.seats(self.tid, "ann", "bob")

    def over(self, board):
        status = next(split(l)[1] for l in board if split(l)[0] == "S")
        self.assertTrue(status.startswith("Game over"), status)
        self.assertIn("W\t-1", board)
        self.assertFalse(any(split(l)[0] in ("M", "CLK") for l in board), board)
        return status

    async def last_two(self, who="bob", flags="M"):
        items, final = parse(await self.p[who].req("EVENTS", self.tid, str(self.t.seq - 3), "kinds=END,BOARD",
                                                   "flags=" + flags))
        self.assertEqual(final, "OK\t%d" % self.t.seq)
        events = [it for it in items if it[0] == "event"]
        self.assertEqual([(e[1], e[2]) for e in events[-2:]], [(self.t.seq - 1, "END"), (self.t.seq, "BOARD")])
        return events[-2], events[-1]

    async def test_resign(self):
        await self.start_checkers()
        await self.p["ann"].ok("RESIGN", self.tid)
        end, board = await self.last_two()
        self.assertEqual(end[3][:2], ["resign", "0"])
        self.assertEqual(self.over(board[4]), "Game over: ann resigned")
        self.assertEqual(self.t.status, "done")

    async def test_resign_with_a_read_word(self):
        await self.start_checkers()
        n = self.t.seq
        items, final = parse(await self.p["bob"].req("RESIGN", self.tid, "@%d/END,BOARD" % n))
        self.assertEqual(kinds_of(items), [(n + 1, "END"), (n + 2, "BOARD")])
        self.assertEqual(final, "OK\t%d" % (n + 2))
        self.over(items[-1][4])

    async def test_a_clock_that_ran_out(self):
        await self.start_checkers()
        async with self.t.cond:
            await self.r.srv.leave_game(self.t, self.t.turn_seat, "timeout")
        end, board = await self.last_two()
        self.assertEqual(end[3][0], "timeout")
        self.assertEqual(self.over(board[4]), "Game over: ann ran out of time")

    async def test_the_operator_ends_the_table(self):
        await self.start_checkers()
        self.assertTrue(await self.r.srv.end_table(self.tid))
        end, board = await self.last_two()
        self.assertEqual(end[3], ["abandoned"])
        self.assertEqual(self.over(board[4]), "Game over: the game was ended")
        self.assertIn(self.tid, self.r.srv.tables)          # it stays listed as finished

    async def test_a_game_the_plugin_ended(self):
        await self.start("ann", "bob")
        self.tid = await self.new("ann", "fiveinarow", "standard")
        self.t = await self.seats(self.tid, "ann", "bob")
        for who, mv in (("ann", "h8"), ("bob", "a1"), ("ann", "h9"), ("bob", "a2"), ("ann", "h10"), ("bob", "a3"),
                        ("ann", "h11"), ("bob", "a4"), ("ann", "h12")):
            await self.p[who].ok("MOVE", self.tid, mv)
        kinds = [e.split("\t")[0] for s, e in self.t.events]
        at = kinds.index("END")
        self.assertEqual(kinds[at + 1:], ["TURN", "BOARD"])       # the turn that ended it is recorded, then the BOARD
        items, final = parse(await self.p["bob"].req("EVENTS", self.tid, str(at), "kinds=END,BOARD"))
        self.assertEqual(kinds_of(items), [(at + 1, "END"), (at + 3, "BOARD")])
        self.assertTrue(split(next(l for l in items[-1][4] if split(l)[0] == "S"))[1].startswith("Game over"))

    async def test_a_game_that_ended_has_no_waiting_board_for_the_loser_to_miss(self):
        await self.start_checkers()
        hold(self.p["bob"])
        wait = asyncio.ensure_future(self.p["bob"].req("EVENTS", self.tid, str(self.t.seq), "kinds=BOARD", "wait=20"))
        await asyncio.sleep(0.2)
        await self.p["ann"].ok("RESIGN", self.tid)
        items, final = parse(await asyncio.wait_for(wait, 5))
        self.assertEqual(kinds_of(items), [(self.t.seq, "BOARD")])
        self.assertTrue(items[-1][4])


class NavalPlacement(Table, unittest.IsolatedAsyncioTestCase):
    """While the fleets are placed, a ship placed makes no event but a BOARD, and the opponent's view does not
    change, so the opponent gets a placeholder for it."""

    async def asyncSetUp(self):
        await self.start("ann", "bob")
        self.tid = await self.new("ann", "navalcombat", "classic")
        self.t = await self.seats(self.tid, "ann", "bob")
        self.assertEqual(self.t.seq, 6)

    async def test_the_placing_player_gets_the_board_and_the_opponent_a_placeholder(self):
        items, final = parse(await self.p["ann"].req("MOVE", self.tid, "@6/BOARD", "a1-e1"))
        self.assertEqual(final, "OK\t7")
        self.assertEqual(kinds_of(items), [(7, "BOARD")])
        self.assertTrue(any(l.startswith("B\t0\t1\tsssss") for l in items[0][4]), items[0][4])
        self.assertNotIn("TURN", [e.split("\t")[0] for s, e in self.t.events])
        self.assertIn(1, self.t.quiet[7])
        self.assertNotIn(0, self.t.quiet[7])
        self.assertEqual(await self.p["bob"].req("EVENTS", self.tid, "6", "kinds=BOARD"), ["EVENT\t%s\t7\t-" % self.tid, "OK\t7"])
        # a read of everything: the opponent's newest board with lines is the one before the placement
        items, _ = parse(await self.p["bob"].req("EVENTS", self.tid, "0", "kinds=BOARD"))
        self.assertEqual(kinds_of(items), [(6, "BOARD")])
        self.assertEqual(items[-1], ("range", 7, 7))

    async def test_a_waiting_events_of_the_opponent_does_not_wake(self):
        hold(self.p["bob"])
        wait = asyncio.ensure_future(self.p["bob"].req("EVENTS", self.tid, "6", "kinds=BOARD,CHAT", "wait=20"))
        await asyncio.sleep(0.2)
        await self.p["ann"].ok("MOVE", self.tid, "a1-e1")
        await asyncio.sleep(0.4)
        self.assertFalse(wait.done())
        await self.p["ann"].ok("CHAT", self.tid, "hello")
        items, final = parse(await asyncio.wait_for(wait, 5))
        self.assertEqual(kinds_of(items), [(8, "CHAT")])
        self.assertEqual(items[0], ("range", 7, 7))
        self.assertEqual(final, "OK\t8")

    async def test_the_integrity_flag_gets_every_board(self):
        ext = await self.r.player("bob", frontend="web")
        await ext.ok("INTEGRITY", self.tid, "false", "a program receives every fleet")
        n = self.t.seq
        await self.p["ann"].ok("MOVE", self.tid, "a1-e1")
        quiet = await self.p["bob"].req("EVENTS", self.tid, str(n), "kinds=BOARD", "flags=O")      # not the extension
        self.assertEqual(quiet, ["EVENT\t%s\t%d\t-" % (self.tid, n + 1), "OK\t%d" % (n + 1)])
        items, final = parse(await ext.req("EVENTS", self.tid, str(n), "kinds=BOARD", "flags=O"))
        self.assertEqual(kinds_of(items), [(n + 1, "BOARD")])
        self.assertTrue(items[0][4])
        self.assertEqual(final, "OK\t%d" % (n + 1))

    async def test_a_waiting_extension_with_the_integrity_flag_wakes_for_every_board(self):
        ext = await self.r.player("bob", frontend="web")
        await ext.ok("INTEGRITY", self.tid, "false", "a program receives every fleet")
        hold(ext)
        n = self.t.seq
        wait = asyncio.ensure_future(ext.req("EVENTS", self.tid, str(n), "kinds=BOARD", "flags=O", "wait=20"))
        await asyncio.sleep(0.2)
        await self.p["ann"].ok("MOVE", self.tid, "a1-e1")
        items, final = parse(await asyncio.wait_for(wait, 5))
        self.assertEqual(kinds_of(items), [(n + 1, "BOARD")])


if __name__ == "__main__":
    unittest.main()
