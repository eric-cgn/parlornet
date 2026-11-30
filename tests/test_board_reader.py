"""The shared board reader of adapters/common.py (Event, parse_events, BoardReader, parse_turns).

The first half feeds the reader replies that are written out here, including replies with a lost line. The second
half reads real tables of the core in this process (tests/rig.py), which is what an extension does with a
CoreClient.
"""
import os
import sys
import unittest

from rig import Rig, RigConn

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from adapters.common import (BoardReader, CoreError, Event, LostLine, check_covers, describe_integrity_event,  # noqa: E402
                             describe_invite_event, events_final, parse_events, parse_turns, uninvite_of)


def tab(*fields):
    return "\t".join(str(f) for f in fields)


def lines(*items):
    """Each item is a line, given as its fields in a tuple or as one string with ^ for TAB."""
    return [i.replace("^", "\t") if isinstance(i, str) else tab(*i) for i in items]


class Parse(unittest.TestCase):
    def test_an_event_with_its_fields(self):
        got = parse_events(lines("EVENT^5^7^PUT^1^d3^flip^e3"))
        self.assertEqual(len(got), 1)
        e = got[0]
        self.assertEqual((e.table, e.seq, e.last, e.kind, e.fields, e.body), ("5", 7, 7, "PUT", ["1", "d3", "flip", "e3"], None))
        self.assertEqual(e.words, ["PUT", "1", "d3", "flip", "e3"])
        self.assertFalse(e.placeholder)

    def test_a_chat_line_is_one_field_with_its_spaces(self):
        e = parse_events(lines(("EVENT", 5, 7, "CHAT", 1, "good game, = fun")))[0]
        self.assertEqual(e.fields, ["1", "good game, = fun"])

    def test_placeholders_and_ranges(self):
        got = parse_events(lines("EVENT^5^3^-", "EVENT^5^4..9^-"))
        self.assertEqual([(e.seq, e.last, e.kind, e.placeholder) for e in got], [(3, 3, "-", True), (4, 9, "-", True)])

    def test_a_body_belongs_to_the_event_before_it(self):
        got = parse_events(lines("EVENT^5^1^RULES^2", "BRD^8^8", "VAL^1^2", "EVENT^5^2..5^-",
                                 "EVENT^5^6^BOARD^3", "B^1^2", "W^0", "S^Your move"))
        self.assertEqual([e.kind for e in got], ["RULES", "-", "BOARD"])
        self.assertEqual(got[0].body, [["BRD", "8", "8"], ["VAL", "1", "2"]])
        self.assertEqual(got[0].fields, [])
        self.assertEqual(got[2].body, [["B", "1", "2"], ["W", "0"], ["S", "Your move"]])

    def test_a_board_without_a_count_is_a_marker(self):
        e = parse_events(lines("EVENT^5^6^BOARD"))[0]
        self.assertEqual((e.kind, e.body), ("BOARD", None))

    def test_a_turn_has_its_seat_name_and_stamp(self):
        e = parse_events(lines("EVENT^5^24^TURN^1^bob^2026-11-30T14:21:05Z^2", "MOVE^sowed pit 5", "PROG^Mac"))[0]
        self.assertEqual(e.fields, ["1", "bob", "2026-11-30T14:21:05Z"])
        self.assertEqual(e.body, [["MOVE", "sowed pit 5"], ["PROG", "Mac"]])

    def test_a_body_with_a_blank_line(self):
        e = parse_events(lines("EVENT^5^6^BOARD^2", "S", "M^1"))[0]
        self.assertEqual(e.body, [["S"], ["M", "1"]])

    def test_a_short_body_is_a_lost_line(self):
        with self.assertRaises(LostLine):
            parse_events(lines("EVENT^5^6^BOARD^3", "S^x"))

    def test_a_line_that_is_not_an_event_is_a_lost_line(self):
        with self.assertRaises(LostLine):
            parse_events(lines("EVENT^5^6^BOARD^1", "S^x", "S^y"))
        with self.assertRaises(LostLine):
            parse_events(lines("EVENT^5^x^PUT"))

    def test_the_final_line(self):
        self.assertEqual(events_final("OK\t21"), ("", 21))
        self.assertEqual(events_final("OK\tmore\t22"), ("more", 22))
        self.assertEqual(events_final("OK\tdone\t23"), ("done", 23))
        self.assertEqual(events_final("OK"), ("", None))
        self.assertEqual(events_final("OK\tdone"), ("done", None))
        with self.assertRaises(CoreError) as c:
            events_final("ERROR\tRANGE\tn is after the last event")
        self.assertEqual(c.exception.code, "RANGE")

    def test_coverage(self):
        check_covers(parse_events(lines("EVENT^5^4^JOIN^0^ann", "EVENT^5^5..8^-", "EVENT^5^9^PUT^1")), 3, 9)
        check_covers([], 9, 9)
        for bad in (lines("EVENT^5^5^JOIN^0^ann"),                       # starts late
                    lines("EVENT^5^4^JOIN^0^ann", "EVENT^5^6^-"),        # a gap
                    lines("EVENT^5^4..5^-", "EVENT^5^5^PUT^1")):         # overlaps
            with self.assertRaises(LostLine):
                check_covers(parse_events(bad), 3, 6)
        with self.assertRaises(LostLine):
            check_covers([], 3, 5)

    def test_event_words_feed_the_describing_helpers(self):
        self.assertEqual(describe_invite_event(["UNINVITE", "-", "bo", "declined"]), "bo declined the invitation")
        self.assertEqual(describe_invite_event(["UNINVITE", "-", "bo", "expired"]), "bo's invitation expired")
        self.assertEqual(describe_invite_event(["UNINVITE", "1", "bo"]), "bo is no longer invited")
        self.assertEqual(describe_invite_event(["INVITE", "1", "bo"]), "bo is invited")
        self.assertIsNone(describe_invite_event(["JOIN", "1", "bo"]))
        self.assertEqual(uninvite_of(["UNINVITE", "1", "bo", "left"]), ("bo", "left"))
        self.assertEqual(uninvite_of(["UNINVITE", "1", "bo"]), ("bo", ""))
        self.assertIsNone(uninvite_of(["JOIN", "1", "bo"]))
        self.assertEqual(describe_integrity_event(["INTEGRITY", "false", "racks are kept by the server"]),
                         "Integrity: racks are kept by the server.")
        self.assertIsNone(describe_integrity_event(["JOIN", "1", "bo"]))

    def test_turns_of_a_feed(self):
        got = parse_turns(lines(
            "EVENT^12^87^TURN^1^gus^2026-11-30T14:30:51Z^1", "MOVE^played g5",
            "EVENT^5^24^TURN^0^bob^2026-11-30T14:04:30Z^3", "MOVE^sowed pit 5", "PROG^ParlorNet 2.0 C64",
            "MACH^Commodore 64", "EVENT^5^30^-"))
        self.assertEqual(got, [
            {"table": "12", "seq": 87, "at": "2026-11-30T14:30:51Z", "seat": 1, "name": "gus", "move": "played g5",
             "prog": "", "mach": ""},
            {"table": "5", "seq": 24, "at": "2026-11-30T14:04:30Z", "seat": 0, "name": "bob", "move": "sowed pit 5",
             "prog": "ParlorNet 2.0 C64", "mach": "Commodore 64"}])


class LongLines(unittest.IsolatedAsyncioTestCase):
    async def test_a_request_over_127_characters_is_not_sent(self):
        req = FakeReq()
        r = BoardReader("5", kinds="JOIN,CLIENT,START,STEP,JUMP,UNDO,NEXT,DRAW,REJECT,CHAT,UNINVITE,END,MOVE,TURN,"
                                   "UNDONE,PASS,RESIGN,ABORT,TIMEOUT,SETUP")
        with self.assertRaises(CoreError) as c:
            await r.read(req)
        self.assertEqual(c.exception.code, "TOOLONG")
        with self.assertRaises(CoreError):
            await r.move(req, "d3")
        self.assertEqual(req.sent, [])


class Typed(unittest.TestCase):
    def test_a_tab_a_person_typed_is_four_spaces(self):
        from adapters.common import typed_text
        self.assertEqual(typed_text("a\tb"), "a    b")
        self.assertEqual(typed_text("no tab"), "no tab")


class FakeReq:
    """A req() that answers from a script: each reply is (lines, final). It records the requests as field lists."""

    def __init__(self, *replies):
        self.replies, self.sent = list(replies), []

    async def __call__(self, *fields):
        self.sent.append([str(f) for f in fields])
        data, final = self.replies.pop(0)
        return lines(*data), lines(final)[0]


BOARD1 = ("EVENT^5^1..5^-", "EVENT^5^6^BOARD^2", "B^1^2", "S^Your move")


class Reader(unittest.IsolatedAsyncioTestCase):
    async def test_the_first_read_takes_the_rules_and_the_board(self):
        req = FakeReq((("EVENT^5^1^RULES^1", "BRD^6", "EVENT^5^2..5^-", "EVENT^5^6^BOARD^2", "B^4^4", "S^Your move"), "OK^6"))
        r = BoardReader("5", kinds="RULES,BOARD", flags="M")
        self.assertFalse(r.started)
        got = await r.read(req)
        self.assertEqual(req.sent, [["EVENTS", "5", "0", "kinds=RULES,BOARD", "flags=M"]])
        self.assertEqual([e.kind for e in got], ["RULES", "-", "BOARD"])
        self.assertEqual((r.n, r.rules_seq, r.board_seq), (6, 1, 6))
        self.assertEqual(r.rules, [["BRD", "6"]])
        self.assertEqual(r.board, [["B", "4", "4"], ["S", "Your move"]])
        self.assertEqual(r.lines, [["BRD", "6"], ["B", "4", "4"], ["S", "Your move"]])
        self.assertTrue(r.started)

    async def test_a_read_asks_from_its_own_n_and_keeps_the_board_when_none_comes(self):
        req = FakeReq((BOARD1, "OK^6"), ((), "OK^6"))
        r = BoardReader("5", kinds="BOARD", flags="")
        await r.read(req)
        got = await r.read(req)
        self.assertEqual(got, [])
        self.assertEqual(req.sent, [["EVENTS", "5", "0", "kinds=BOARD"], ["EVENTS", "5", "6", "kinds=BOARD"]])
        self.assertEqual(r.board[0], ["B", "1", "2"])
        self.assertEqual(r.n, 6)

    async def test_wait_is_an_option(self):
        req = FakeReq(((), "OK^0"))
        await BoardReader("5").read(req, wait=20)
        self.assertEqual(req.sent, [["EVENTS", "5", "0", "kinds=*", "flags=M", "wait=20"]])

    async def test_kinds_and_flags_stay_for_the_next_read(self):
        req = FakeReq(((), "OK^0"), ((), "OK^0"))
        r = BoardReader("5")
        await r.read(req, kinds="BOARD,CHAT", flags="MC")
        await r.read(req)
        self.assertEqual(req.sent[1], ["EVENTS", "5", "0", "kinds=BOARD,CHAT", "flags=MC"])

    async def test_a_bare_board_marker_does_not_replace_the_board(self):
        req = FakeReq((BOARD1, "OK^6"),
                      ((("EVENT", 5, 7, "PUT", 1, "d3"), ("EVENT", 5, 8, "BOARD")), "OK^8"))
        r = BoardReader("5")
        await r.read(req)
        got = await r.read(req)
        self.assertEqual([e.kind for e in got], ["PUT", "BOARD"])
        self.assertEqual(r.board_seq, 6)
        self.assertEqual(r.n, 8)

    async def test_a_lost_line_is_asked_for_again_from_the_same_n(self):
        req = FakeReq((("EVENT^5^1^JOIN^0^ann", "EVENT^5^3^JOIN^1^bob"), "OK^3"),       # number 2 is lost
                      (("EVENT^5^1^JOIN^0^ann", "EVENT^5^2^JOIN^1^bob", "EVENT^5^3^START"), "OK^3"))
        r = BoardReader("5")
        got = await r.read(req)
        self.assertEqual([e.seq for e in got], [1, 2, 3])
        self.assertEqual(req.sent[0], req.sent[1])
        self.assertEqual(r.n, 3)

    async def test_a_cut_body_changes_nothing_until_it_is_whole(self):
        req = FakeReq((("EVENT^5^1..5^-", "EVENT^5^6^BOARD^2", "B^1^2"), "OK^6"), (BOARD1, "OK^6"))
        r = BoardReader("5")
        await r.read(req)
        self.assertEqual((len(req.sent), r.n, r.board[0]), (2, 6, ["B", "1", "2"]))

    async def test_a_reply_that_stays_broken_is_a_lost_line(self):
        bad = ((("EVENT^5^1^JOIN^0^ann"),), "OK^3")
        req = FakeReq(bad, bad, bad)
        r = BoardReader("5")
        with self.assertRaises(LostLine) as c:
            await r.read(req)
        self.assertEqual(c.exception.code, "LOST")
        self.assertEqual((r.n, r.board), (0, None))
        self.assertEqual(len(req.sent), 3)

    async def test_a_reply_with_no_final_number_is_broken(self):
        req = FakeReq(((), "OK"), ((), "OK^0"))
        await BoardReader("5").read(req)
        self.assertEqual(len(req.sent), 2)

    async def test_a_refusal_is_a_core_error(self):
        req = FakeReq(((), "ERROR^NOTAT^sit or watch first"))
        with self.assertRaises(CoreError) as c:
            await BoardReader("5").read(req)
        self.assertEqual(c.exception.code, "NOTAT")
        self.assertEqual(len(req.sent), 1)

    async def test_range_starts_the_reader_over_once(self):
        req = FakeReq((BOARD1, "OK^6"), ((), "ERROR^RANGE^n is after the last event"),
                      (("EVENT^5^1^RULES^1", "BRD^6", "EVENT^5^2^JOIN^0^ann"), "OK^2"))
        r = BoardReader("5")
        await r.read(req)
        r.n = 9
        got = await r.read(req)
        self.assertEqual([e.kind for e in got], ["RULES", "JOIN"])
        self.assertEqual((r.n, r.board, r.rules), (2, None, [["BRD", "6"]]))
        self.assertEqual(req.sent[2][2], "0")

    async def test_a_move_has_a_read_word_and_returns_the_word_and_the_events(self):
        req = FakeReq((BOARD1, "OK^6"),
                      ((("EVENT", 5, 7, "PUT", 0, "d3"), ("EVENT", 5, 8, "BOARD", 2), ("B", 2, 2), ("S", "Wait")), "OK^done^8"))
        r = BoardReader("5", kinds="BOARD,PUT", flags="M")
        await r.read(req)
        word, got = await r.move(req, "d3", 4)
        self.assertEqual(req.sent[1], ["MOVE", "5", "@6/BOARD,PUT/M", "d3", "4"])
        self.assertEqual(word, "done")
        self.assertEqual([e.words for e in got], [["PUT", "0", "d3"], ["BOARD"]])
        self.assertEqual((r.n, r.board), (8, [["B", "2", "2"], ["S", "Wait"]]))

    async def test_undo_end_and_resign_use_the_same_read_word(self):
        req = FakeReq(((), "OK^more^0"), ((), "OK^0"), ((), "OK^0"))
        r = BoardReader("5", kinds="*", flags="")
        self.assertEqual((await r.move(req, verb="UNDO"))[0], "more")
        await r.move(req, verb="END")
        await r.move(req, verb="RESIGN")
        self.assertEqual([s[:3] for s in req.sent], [["UNDO", "5", "@0/*/"], ["END", "5", "@0/*/"], ["RESIGN", "5", "@0/*/"]])

    async def test_a_refused_move_leaves_the_reader_alone(self):
        req = FakeReq((BOARD1, "OK^6"), ((), "ERROR^ILLEGAL^not a legal move"))
        r = BoardReader("5")
        await r.read(req)
        with self.assertRaises(CoreError) as c:
            await r.move(req, "z9")
        self.assertEqual((c.exception.code, r.n, r.board_seq), ("ILLEGAL", 6, 6))

    async def test_a_move_reply_that_lost_a_line_is_not_sent_again(self):
        req = FakeReq(((("EVENT", 5, 8, "PUT", 0, "d3"),), "OK^8"))
        r = BoardReader("5", n=6)
        with self.assertRaises(LostLine):
            await r.move(req, "d3")
        self.assertEqual((len(req.sent), r.n), (1, 6))

    async def test_reload_reads_again_from_zero_and_keeps_the_kinds(self):
        req = FakeReq((BOARD1, "OK^6"), ((("EVENT", 5, 1, "RULES", 1), ("BRD", 6), ("EVENT", 5, "2..5", "-"), ("EVENT", 5, 6, "BOARD", 1), ("B", 3, 3)), "OK^6"))
        r = BoardReader("5", kinds="CHAT", flags="")
        await r.read(req)
        await r.reload(req, flags="MC")
        self.assertEqual(req.sent[1], ["EVENTS", "5", "0", "kinds=RULES,BOARD", "flags=MC"])
        self.assertEqual((r.kinds, r.flags, r.board_flags, r.board), ("CHAT", "MC", "MC", [["B", "3", "3"]]))

    async def test_snapshot(self):
        req = FakeReq(((("EVENT", 5, 1, "RULES", 1), ("BRD", 6), ("EVENT", 5, "2..5", "-"), ("EVENT", 5, 6, "BOARD", 1), ("B", 3, 3)), "OK^6"))
        r = await BoardReader.snapshot(req, 5, flags="MC")
        self.assertEqual(req.sent, [["EVENTS", "5", "0", "kinds=RULES,BOARD", "flags=MC"]])
        self.assertEqual(r.lines, [["BRD", "6"], ["B", "3", "3"]])


class RealTable(unittest.IsolatedAsyncioTestCase):
    """The reader against the core: a Reversi table with ann and bob."""

    async def asyncSetUp(self):
        self.rig = await Rig().start()
        self.addAsyncCleanup(self.rig.stop)
        self.ann, self.bob = await self.rig.player("ann"), await self.rig.player("bob")
        out = await self.ann.req("NEW", "reversi", "standard")
        self.tid = out[-1].split("\t")[1]
        await self.ann.ok("JOIN", self.tid)
        await self.bob.ok("JOIN", self.tid)

    async def test_the_whole_table_from_event_0(self):
        r = BoardReader(self.tid, kinds="*", flags="M")
        got = await r.read(RigConn(self.ann).req)
        kinds = [e.kind for e in got]
        self.assertEqual(kinds[0], "RULES")
        self.assertIn("START", kinds)
        self.assertIn("JOIN", kinds)
        self.assertEqual(r.n, (await self.ann.seq(self.tid)))
        self.assertTrue(r.started)
        tags = [l[0] for l in r.lines]
        self.assertIn("BRD", tags)               # the static data comes from RULES
        self.assertIn("R", tags)                 # the rows from the BOARD
        self.assertIn("M", tags)                 # ann moves first: the flag M gave her moves
        self.assertEqual([l for l in r.board if l[0] == "S"][0][1], "Your move")
        for l in r.lines:
            self.assertIsInstance(l, list)
            self.assertFalse(any("\t" in f for f in l))

    async def test_a_move_by_the_reader_and_the_answer_of_the_other_player(self):
        a, b = BoardReader(self.tid), BoardReader(self.tid)
        ra, rb = RigConn(self.ann).req, RigConn(self.bob).req
        await a.read(ra)
        await b.read(rb)
        moves = [l[1] for l in a.board if l[0] == "M"]
        word, got = await a.move(ra, moves[0])
        self.assertEqual(word, "")
        self.assertIn("PUT", [e.kind for e in got])
        self.assertEqual(a.n, (await self.ann.seq(self.tid)))
        self.assertEqual([l[1] for l in a.board if l[0] == "S"], ["Waiting for the other player"])
        # bob reads what ann did from his own n, and gets his moves
        got = await b.read(rb, wait=5)
        self.assertEqual(b.n, a.n)
        self.assertIn("PUT", [e.kind for e in got])
        self.assertEqual([l[1] for l in b.board if l[0] == "S"], ["Your move"])
        self.assertTrue([l for l in b.board if l[0] == "M"])

    async def test_a_refused_move(self):
        a = BoardReader(self.tid)
        ra = RigConn(self.ann).req
        await a.read(ra)
        n = a.n
        with self.assertRaises(CoreError) as c:
            await a.move(ra, "a1")
        self.assertEqual((c.exception.code, a.n), ("ILLEGAL", n))

    async def test_a_reader_that_asks_for_less(self):
        a = BoardReader(self.tid, kinds="CHAT", flags="")
        ra = RigConn(self.ann).req
        got = await a.read(ra)
        self.assertEqual([e.kind for e in got], ["-"])      # the whole table is one range
        self.assertEqual((got[0].seq, got[0].last), (1, a.n))
        self.assertFalse(a.started)
        await self.bob.ok("CHAT", self.tid, "hello there")
        got = await a.read(ra)
        self.assertEqual([e.words for e in got], [["CHAT", "1", "hello there"]])

    async def test_a_reader_that_stands_behind_the_table_catches_up(self):
        a = BoardReader(self.tid)
        ra = RigConn(self.ann).req
        await a.read(ra)
        for i in range(2):
            moves = [l[1] for l in (await BoardReader.snapshot(RigConn(self.bob if i else self.ann).req, self.tid)).board
                     if l[0] == "M"]
            who = self.bob if i else self.ann
            await who.ok("MOVE", self.tid, moves[0])
        got = await a.read(ra)
        self.assertEqual([e.kind for e in got if e.kind == "PUT"], ["PUT", "PUT"])
        self.assertEqual(a.n, (await self.ann.seq(self.tid)))

    async def test_a_snapshot_after_a_reload_with_other_flags(self):
        a = BoardReader(self.tid, flags="")
        ra = RigConn(self.ann).req
        await a.read(ra)
        self.assertFalse([l for l in a.board if l[0] == "M"])
        await a.reload(ra, flags="M")
        self.assertTrue([l for l in a.board if l[0] == "M"])
        self.assertEqual(a.board_flags, "M")

    async def test_the_turns_of_a_table(self):
        moves = [l[1] for l in (await BoardReader.snapshot(RigConn(self.ann).req, self.tid)).board if l[0] == "M"]
        await self.ann.ok("MOVE", self.tid, moves[0])
        data, final = await RigConn(self.ann).req("EVENTS", self.tid, "0", "kinds=TURN")
        turns = parse_turns(data)
        self.assertEqual([(t["table"], t["seat"], t["name"]) for t in turns], [(self.tid, 0, "ann")])
        data, final = await RigConn(self.ann).req("FEED", "5")
        self.assertEqual([t["name"] for t in parse_turns(data)], ["ann"])


if __name__ == "__main__":
    unittest.main()
