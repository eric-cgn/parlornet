"""What a reader gets of a table's events: parlord/events.py on its own, with no server.

plan() decides the items of a reply, shown_after() decides what wakes a waiting EVENTS, and parse_kinds,
parse_flags and parse_read read the options and the read word. The flows of section 3 of
docs/design/table-events.md are replayed at the end: each one must give the items the note shows.

    cd tests && python3 -m unittest -q test_events_plan
"""
import os
import random
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from parlord import events  # noqa: E402
from parlord.events import Range, Shown, plan, shown_after  # noqa: E402


def ev(seq, *fields):
    """One stored event: its number and its fields joined by TAB, as the table keeps it."""
    return seq, "\t".join(fields)


def numbered(*kinds, start=1):
    """Events from number start on, each given as a kind or as a tuple of fields."""
    out = []
    for i, k in enumerate(kinds, start):
        out.append(ev(i, *((k,) if isinstance(k, str) else k)))
    return out


def show(items):
    """The items as short words, the way the note writes them: 3..9 is a range, 12 a single number, 21 BOARD*
    is a BOARD that carries its lines, and 11 BOARD is a bare marker."""
    out = []
    for it in items:
        if isinstance(it, Range):
            out.append("%d" % it.first if it.first == it.last else "%d..%d" % (it.first, it.last))
        else:
            out.append("%d %s%s" % (it.seq, it.kind, "*" if it.body else ""))
    return out


def covered(items):
    """Every number the items cover, in order."""
    out = []
    for it in items:
        out.extend(range(it.first, it.last + 1) if isinstance(it, Range) else [it.seq])
    return out


class Numbering(unittest.TestCase):
    def test_items_cover_n_plus_one_to_last_once(self):
        ev_ = numbered("RULES", ("JOIN", "0", "ann"), "START", ("NEXT", "0"), "BOARD", ("CHAT", "0", "hi"), "BOARD")
        for n in range(0, 8):
            for kinds in (None, frozenset(), frozenset({"BOARD"}), frozenset({"CHAT"}), frozenset({"BOARD", "CHAT"})):
                items = plan(ev_, 7, n, kinds)
                self.assertEqual(covered(items), list(range(n + 1, 8)), (n, kinds, items))

    def test_random_tables_are_covered_without_a_gap(self):
        rnd = random.Random(20261130)
        pool = ["BOARD", "BOARD", "CHAT", "NEXT", "SOW", "TURN", "JOIN", "RULES"]
        for _ in range(400):
            count = rnd.randint(1, 40)
            ev_ = [ev(i, rnd.choice(pool), "0") for i in range(1, count + 1)]
            held = ev_[rnd.randint(0, count - 1):]         # a table that no longer holds its oldest events
            n = rnd.randint(0, count)
            kinds = rnd.choice([None, None, frozenset(), frozenset({"BOARD"}), frozenset({"CHAT", "SOW"}),
                                frozenset({"BOARD", "CHAT", "TURN", "RULES"})])
            window = rnd.choice([None, None, 0, 1, 2, 5, 100])
            speakers = {s: rnd.choice(["ann", "bob"]) for s, _ in ev_}
            ignored = rnd.choice([(), ("bob",)])
            quiet_set = {s for s, _ in ev_ if rnd.random() < 0.3}
            items = plan(held, count, n, kinds, window, ignored, speakers, lambda s: s in quiet_set)
            self.assertEqual(covered(items), list(range(n + 1, count + 1)), (n, kinds, window, items))
            for a, b in zip(items, items[1:]):
                self.assertFalse(isinstance(a, Range) and isinstance(b, Range), items)
            self.assertTrue(all(it.first <= it.last for it in items if isinstance(it, Range)))
            bodies = [it for it in items if isinstance(it, Shown) and it.body and it.kind == events.BOARD]
            boards = [it for it in items if isinstance(it, Shown) and it.kind == events.BOARD]
            self.assertLessEqual(len(bodies), 1)
            if boards:
                self.assertEqual(bodies, [boards[-1]])

    def test_n_equal_to_last_has_no_items(self):
        ev_ = numbered("RULES", "BOARD")
        self.assertEqual(plan(ev_, 2, 2), [])
        self.assertEqual(plan(ev_, 2, 2, frozenset({"BOARD"}), 3), [])
        self.assertEqual(plan([], 0, 0), [])

    def test_n_after_last_has_no_items(self):
        self.assertEqual(plan(numbered("BOARD"), 1, 5), [])

    def test_an_event_after_last_is_not_counted(self):
        ev_ = numbered("RULES", "BOARD", "BOARD")
        self.assertEqual(show(plan(ev_, 2, 0)), ["1 RULES*", "2 BOARD*"])

    def test_events_the_table_no_longer_holds_are_one_range(self):
        held = [ev(10, "CHAT", "0", "a"), ev(11, "BOARD")]
        self.assertEqual(show(plan(held, 11, 0)), ["1..9", "10 CHAT", "11 BOARD*"])
        self.assertEqual(show(plan(held, 11, 4)), ["5..9", "10 CHAT", "11 BOARD*"])

    def test_events_the_table_no_longer_holds_join_a_range_after_them(self):
        held = [ev(10, "NEXT", "0"), ev(11, "BOARD")]
        self.assertEqual(show(plan(held, 11, 0, frozenset({"BOARD"}))), ["1..10", "11 BOARD*"])

    def test_a_table_that_holds_nothing_is_one_range(self):
        self.assertEqual(show(plan([], 6, 2)), ["3..6"])

    def test_the_items_are_in_order_and_hold_the_stored_text(self):
        ev_ = numbered(("CHAT", "0", "a"), ("CHAT", "1", "b"))
        items = plan(ev_, 2, 0)
        self.assertEqual([i.text for i in items], ["CHAT\t0\ta", "CHAT\t1\tb"])
        self.assertEqual([i.seq for i in items], [1, 2])


class Contiguity(unittest.TestCase):
    def test_adjacent_placeholders_are_one_range(self):
        ev_ = numbered("NEXT", "NEXT", "NEXT", "CHAT", "NEXT", "NEXT")
        self.assertEqual(show(plan(ev_, 6, 0, frozenset({"CHAT"}))), ["1..3", "4 CHAT", "5..6"])

    def test_a_single_number_is_not_written_as_a_range(self):
        ev_ = numbered("NEXT", "CHAT", "NEXT", "CHAT")
        items = plan(ev_, 4, 0, frozenset({"CHAT"}))
        self.assertEqual(show(items), ["1", "2 CHAT", "3", "4 CHAT"])
        self.assertEqual(items[0], Range(1, 1))

    def test_kinds_none_means_a_single_range_for_nothing_asked(self):
        self.assertEqual(show(plan(numbered("NEXT", "NEXT"), 2, 0, frozenset())), ["1..2"])

    def test_a_range_follows_n(self):
        ev_ = numbered("NEXT", "NEXT", "NEXT", "BOARD")
        self.assertEqual(show(plan(ev_, 4, 2)), ["3 NEXT", "4 BOARD*"])
        self.assertEqual(show(plan(ev_, 4, 2, frozenset({"BOARD"}))), ["3", "4 BOARD*"])


class Boards(unittest.TestCase):
    def test_a_run_of_boards_is_only_its_last(self):
        ev_ = numbered("BOARD", "BOARD", "BOARD")
        self.assertEqual(show(plan(ev_, 3, 0)), ["1..2", "3 BOARD*"])

    def test_a_board_before_another_shown_kind_is_a_bare_marker(self):
        ev_ = numbered("BOARD", ("CHAT", "0", "x"), "BOARD")
        self.assertEqual(show(plan(ev_, 3, 0)), ["1 BOARD", "2 CHAT", "3 BOARD*"])

    def test_events_that_are_not_shown_do_not_separate_boards(self):
        ev_ = numbered("BOARD", "NEXT", "TURN", "BOARD")
        self.assertEqual(show(plan(ev_, 4, 0, frozenset({"BOARD"}))), ["1..3", "4 BOARD*"])

    def test_a_shown_kind_between_keeps_both_boards(self):
        ev_ = numbered("BOARD", "NEXT", "BOARD")
        self.assertEqual(show(plan(ev_, 3, 0)), ["1 BOARD", "2 NEXT", "3 BOARD*"])

    def test_only_the_newest_board_has_a_body(self):
        ev_ = numbered("BOARD", ("CHAT", "0", "x"), "BOARD", ("CHAT", "0", "y"), "BOARD")
        items = plan(ev_, 5, 0)
        self.assertEqual([i.body for i in items if i.kind == "BOARD"], [False, False, True])

    def test_the_newest_board_has_the_body_when_chat_follows_it(self):
        ev_ = numbered("BOARD", ("CHAT", "0", "x"))
        self.assertEqual(show(plan(ev_, 2, 0)), ["1 BOARD*", "2 CHAT"])

    def test_a_board_run_after_n_is_its_last(self):
        ev_ = numbered("BOARD", "BOARD")
        self.assertEqual(show(plan(ev_, 2, 1)), ["2 BOARD*"])

    def test_rules_and_turn_have_bodies(self):
        ev_ = numbered("RULES", ("TURN", "0", "ann", "stamp", "0"), "BOARD")
        self.assertEqual(show(plan(ev_, 3, 0)), ["1 RULES*", "2 TURN*", "3 BOARD*"])

    def test_a_quiet_board_is_a_placeholder(self):
        ev_ = numbered("BOARD", ("CHAT", "0", "x"), "BOARD")
        quiet = lambda s: s == 3          # noqa: E731
        self.assertEqual(show(plan(ev_, 3, 0, quiet=quiet)), ["1 BOARD*", "2 CHAT", "3"])

    def test_a_quiet_board_between_boards_does_not_separate_them(self):
        ev_ = numbered("BOARD", "BOARD", "BOARD")
        quiet = lambda s: s == 2          # noqa: E731
        self.assertEqual(show(plan(ev_, 3, 0, quiet=quiet)), ["1..2", "3 BOARD*"])

    def test_the_newest_board_that_is_not_quiet_carries_the_body(self):
        ev_ = numbered("BOARD", "NEXT", "BOARD")
        quiet = lambda s: s == 3          # noqa: E731
        self.assertEqual(show(plan(ev_, 3, 0, quiet=quiet)), ["1 BOARD*", "2 NEXT", "3"])

    def test_every_board_quiet_leaves_one_range(self):
        ev_ = numbered("BOARD", "BOARD")
        self.assertEqual(show(plan(ev_, 2, 0, quiet=lambda s: True)), ["1..2"])

    def test_quiet_does_not_touch_other_kinds(self):
        ev_ = numbered(("CHAT", "0", "x"), "BOARD")
        self.assertEqual(show(plan(ev_, 2, 0, quiet=lambda s: True)), ["1 CHAT", "2"])


class Window(unittest.TestCase):
    CHATS = [("CHAT", "0", "line %d" % i) for i in range(1, 11)]

    def test_the_latest_events_are_kept(self):
        ev_ = numbered(*self.CHATS)
        self.assertEqual(show(plan(ev_, 10, 0, window=3)), ["1..7", "8 CHAT", "9 CHAT", "10 CHAT"])

    def test_the_window_counts_after_merging(self):
        ev_ = numbered("BOARD", "BOARD", "BOARD", ("CHAT", "0", "a"), "BOARD", "BOARD", ("CHAT", "0", "b"))
        # after merging the events are 3 BOARD, 4 CHAT, 6 BOARD and 7 CHAT
        self.assertEqual(show(plan(ev_, 7, 0, window=3)), ["1..3", "4 CHAT", "5", "6 BOARD*", "7 CHAT"])
        self.assertEqual(show(plan(ev_, 7, 0, window=4)), ["1..2", "3 BOARD", "4 CHAT", "5", "6 BOARD*", "7 CHAT"])

    def test_the_window_larger_than_what_exists_changes_nothing(self):
        ev_ = numbered(*self.CHATS)
        self.assertEqual(plan(ev_, 10, 0, window=100), plan(ev_, 10, 0))
        self.assertEqual(plan(ev_, 10, 0, window=10), plan(ev_, 10, 0))

    def test_the_window_of_zero_keeps_one_event(self):
        ev_ = numbered(*self.CHATS)
        self.assertEqual(show(plan(ev_, 10, 0, window=0)), ["1..9", "10 CHAT"])

    def test_the_first_rules_is_always_kept(self):
        ev_ = numbered("RULES", *self.CHATS)
        self.assertEqual(show(plan(ev_, 11, 0, window=2)), ["1 RULES*", "2..9", "10 CHAT", "11 CHAT"])

    def test_the_newest_board_is_always_kept(self):
        ev_ = numbered("BOARD", *self.CHATS)
        self.assertEqual(show(plan(ev_, 11, 0, window=2)), ["1 BOARD*", "2..9", "10 CHAT", "11 CHAT"])

    def test_rules_and_the_newest_board_are_kept_together(self):
        ev_ = numbered("RULES", "BOARD", *self.CHATS)
        self.assertEqual(show(plan(ev_, 12, 0, window=1)), ["1 RULES*", "2 BOARD*", "3..11", "12 CHAT"])

    def test_the_first_rules_not_a_later_one(self):
        ev_ = numbered("RULES", *self.CHATS, "RULES")
        items = plan(ev_, 12, 0, window=1)
        self.assertEqual(show(items), ["1 RULES*", "2..11", "12 RULES*"])

    def test_the_window_does_not_apply_below_the_shown_count(self):
        ev_ = numbered("RULES", ("CHAT", "0", "a"), "BOARD")
        self.assertEqual(show(plan(ev_, 3, 0, window=3)), ["1 RULES*", "2 CHAT", "3 BOARD*"])

    def test_a_window_keeps_the_numbers_it_drops_in_ranges(self):
        ev_ = numbered(*self.CHATS)
        items = plan(ev_, 10, 4, window=2)
        self.assertEqual(show(items), ["5..8", "9 CHAT", "10 CHAT"])
        self.assertEqual(covered(items), list(range(5, 11)))


class Kinds(unittest.TestCase):
    EV = numbered("RULES", ("JOIN", "0", "ann"), "START", "BOARD", ("CHAT", "0", "x"), "BOARD")

    def test_none_is_every_kind(self):
        self.assertEqual(show(plan(self.EV, 6, 0, None)),
                         ["1 RULES*", "2 JOIN", "3 START", "4 BOARD", "5 CHAT", "6 BOARD*"])

    def test_the_empty_set_is_no_kind(self):
        self.assertEqual(show(plan(self.EV, 6, 0, frozenset())), ["1..6"])

    def test_a_set_is_those_kinds(self):
        self.assertEqual(show(plan(self.EV, 6, 0, frozenset({"JOIN", "START"}))), ["1", "2 JOIN", "3 START", "4..6"])

    def test_an_unknown_kind_matches_nothing(self):
        self.assertEqual(show(plan(self.EV, 6, 0, frozenset({"SOW"}))), ["1..6"])
        self.assertEqual(show(plan(self.EV, 6, 0, events.parse_kinds("SOW"))), ["1..6"])

    def test_a_kind_is_matched_as_a_whole_word(self):
        ev_ = numbered("BOARDS", ("CHATTER", "x"))
        self.assertEqual(show(plan(ev_, 2, 0, frozenset({"BOARD", "CHAT"}))), ["1..2"])

    def test_a_kind_alone_on_a_line(self):
        ev_ = [ev(1, "START"), ev(2, "BOARD")]
        self.assertEqual(show(plan(ev_, 2, 0, frozenset({"START"}))), ["1 START", "2"])


class Chat(unittest.TestCase):
    EV = numbered(("CHAT", "0", "hi"), ("CHAT", "1", "gg"), ("CHAT", "0", "bye"))
    SPEAKERS = {1: "ann", 2: "cy", 3: "ann"}

    def test_ignored_chat_is_a_placeholder(self):
        items = plan(self.EV, 3, 0, ignored=("cy",), speakers=self.SPEAKERS)
        self.assertEqual(show(items), ["1 CHAT", "2", "3 CHAT"])

    def test_ignored_chat_in_a_row_is_one_range(self):
        speakers = {1: "cy", 2: "cy", 3: "ann"}
        self.assertEqual(show(plan(self.EV, 3, 0, ignored=("cy",), speakers=speakers)), ["1..2", "3 CHAT"])

    def test_nobody_ignored_shows_all(self):
        self.assertEqual(show(plan(self.EV, 3, 0, speakers=self.SPEAKERS)), ["1 CHAT", "2 CHAT", "3 CHAT"])

    def test_a_speaker_not_known_is_shown(self):
        self.assertEqual(show(plan(self.EV, 3, 0, ignored=("cy",), speakers={})), ["1 CHAT", "2 CHAT", "3 CHAT"])

    def test_ignoring_one_speaker_does_not_hide_another_kind(self):
        ev_ = numbered(("CHAT", "0", "x"), ("NEXT", "0"))
        self.assertEqual(show(plan(ev_, 2, 0, ignored=("cy",), speakers={1: "cy", 2: "cy"})), ["1", "2 NEXT"])

    def test_ignored_chat_does_not_separate_boards(self):
        ev_ = numbered("BOARD", ("CHAT", "0", "x"), "BOARD")
        items = plan(ev_, 3, 0, ignored=("cy",), speakers={2: "cy"})
        self.assertEqual(show(items), ["1..2", "3 BOARD*"])

    def test_shown_after_does_not_wake_for_ignored_chat(self):
        self.assertFalse(shown_after(self.EV, 0, frozenset({"CHAT"}), ("cy", "ann"), self.SPEAKERS))
        self.assertTrue(shown_after(self.EV, 0, frozenset({"CHAT"}), ("cy",), self.SPEAKERS))
        self.assertTrue(shown_after(self.EV, 1, frozenset({"CHAT"}), ("cy",), self.SPEAKERS))
        self.assertFalse(shown_after(self.EV, 2, frozenset({"CHAT"}), ("ann",), self.SPEAKERS))

    def test_shown_after_ignores_events_up_to_n(self):
        self.assertFalse(shown_after(self.EV, 3))
        self.assertTrue(shown_after(self.EV, 2))

    def test_shown_after_asks_for_the_kinds(self):
        ev_ = numbered("NEXT", "TURN")
        self.assertFalse(shown_after(ev_, 0, frozenset({"CHAT"})))
        self.assertFalse(shown_after(ev_, 0, frozenset()))
        self.assertTrue(shown_after(ev_, 0, frozenset({"TURN"})))
        self.assertTrue(shown_after(ev_, 0, None))

    def test_shown_after_does_not_wake_for_a_quiet_board(self):
        ev_ = numbered("BOARD")
        self.assertFalse(shown_after(ev_, 0, frozenset({"BOARD"}), quiet=lambda s: True))
        self.assertTrue(shown_after(ev_, 0, frozenset({"BOARD"}), quiet=lambda s: False))
        self.assertTrue(shown_after(ev_, 0, frozenset({"BOARD"})))

    def test_shown_after_does_not_wake_for_a_board_not_asked(self):
        self.assertFalse(shown_after(numbered("BOARD"), 0, frozenset({"CHAT"})))


class Parsing(unittest.TestCase):
    def test_kinds(self):
        self.assertIsNone(events.parse_kinds(None))
        self.assertIsNone(events.parse_kinds(""))
        self.assertIsNone(events.parse_kinds("*"))
        self.assertEqual(events.parse_kinds("-"), frozenset())
        self.assertEqual(events.parse_kinds("BOARD"), frozenset({"BOARD"}))
        self.assertEqual(events.parse_kinds("BOARD,CHAT,PUT"), frozenset({"BOARD", "CHAT", "PUT"}))
        self.assertEqual(events.parse_kinds("BOARD,BOARD"), frozenset({"BOARD"}))
        self.assertEqual(events.parse_kinds("SOMETHINGNEW"), frozenset({"SOMETHINGNEW"}))

    def test_kinds_that_are_no_list(self):
        for text in ("BOARD,", ",BOARD", "A,,B", "BO ARD", "BOARD;CHAT", "*,BOARD", "-,BOARD", "TOOLONGAKIND1", "A\tB",
                     "BOARD/CHAT", "="):
            self.assertIs(events.parse_kinds(text), False, text)

    def test_flags(self):
        self.assertEqual(events.parse_flags(None), (set(), None))
        self.assertEqual(events.parse_flags(""), (set(), None))
        self.assertEqual(events.parse_flags("M"), ({"M"}, None))
        self.assertEqual(events.parse_flags("MCO"), ({"M", "C", "O"}, None))
        self.assertEqual(events.parse_flags("L20"), (set(), 20))
        self.assertEqual(events.parse_flags("ML20"), ({"M"}, 20))
        self.assertEqual(events.parse_flags("L20M"), ({"M"}, 20))
        self.assertEqual(events.parse_flags("ML3C"), ({"M", "C"}, 3))
        self.assertEqual(events.parse_flags("L0"), (set(), 0))
        self.assertEqual(events.parse_flags("L99999"), (set(), 99999))

    def test_flags_that_are_not_flags(self):
        for text in ("X", "m", "MX", "L", "LL3", "L3L4", "L100000", "L-1", "ML3X", "M L3", "T", "G", "L3.5"):
            self.assertIsNone(events.parse_flags(text), text)

    def test_read_word(self):
        self.assertEqual(events.parse_read("@21"), (21, None, (set(), None)))
        self.assertEqual(events.parse_read("@0"), (0, None, (set(), None)))
        self.assertEqual(events.parse_read("@21/BOARD,CHAT"), (21, frozenset({"BOARD", "CHAT"}), (set(), None)))
        self.assertEqual(events.parse_read("@21/*/ML20"), (21, None, ({"M"}, 20)))
        self.assertEqual(events.parse_read("@21/BOARD,SOW,CHAT/M"), (21, frozenset({"BOARD", "SOW", "CHAT"}), ({"M"}, None)))
        self.assertEqual(events.parse_read("@5/-"), (5, frozenset(), (set(), None)))
        self.assertEqual(events.parse_read("@5//M"), (5, None, ({"M"}, None)))
        self.assertEqual(events.parse_read("@5/"), (5, None, (set(), None)))
        self.assertEqual(events.parse_read("@123456789"), (123456789, None, (set(), None)))

    def test_words_that_are_not_a_read_word(self):
        for word in ("21", "@", "@x", "@-1", "@1234567890", "@21/BOARD/M/extra", "@21/BO ARD", "@21/BOARD,/M", "@21/*/X",
                     "@21/*/L", "d3", "", "5@21", "@21\n", "@ 21"):
            self.assertIsNone(events.parse_read(word), repr(word))


# ---- the flows of docs/design/table-events.md, section 3 ------------------------------------------------

TABLE5 = [
    ("RULES",), ("JOIN", "0", "ann"), ("JOIN", "1", "bob"), ("START",), ("NEXT", "0"), ("BOARD",),
    ("SOW", "0", "3", "4", "4", "4", "0", "5", "5", "5", "1", "4", "4", "4", "4", "4", "4", "0"),
    ("AGAIN", "0"), ("NEXT", "0"), ("TURN", "0", "ann"), ("BOARD",),
    ("CHAT", "1", "nice"),
    ("SOW", "0", "6", "5", "4", "4", "0", "5", "5", "0", "2", "5", "5", "5", "5", "4", "4", "0"),
    ("NEXT", "1"), ("TURN", "0", "ann"), ("BOARD",),
    ("SOW", "1", "2", "5", "4", "4", "0", "5", "5", "0", "2", "5", "0", "6", "6", "5", "5", "1"),
    ("AGAIN", "1"), ("NEXT", "1"), ("TURN", "1", "bob"), ("BOARD",),
    ("SOW", "1", "5", "5", "5", "5", "1", "5", "5", "0", "2", "5", "0", "6", "6", "0", "6", "2"),
    ("NEXT", "0"), ("TURN", "1", "bob"), ("BOARD",),
]
MANCALA = numbered(*TABLE5)


class Flows(unittest.TestCase):
    def test_the_table_is_the_one_of_the_note(self):
        self.assertEqual(len(MANCALA), 25)
        kinds = {s: t.split("\t")[0] for s, t in MANCALA}
        self.assertEqual([s for s, k in kinds.items() if k == "BOARD"], [6, 11, 16, 21, 25])
        self.assertEqual([s for s, k in kinds.items() if k == "CHAT"], [12])
        self.assertEqual(kinds[7], "SOW")
        self.assertEqual(kinds[22], "SOW")

    def upto(self, last):
        return [e for e in MANCALA if e[0] <= last]

    def test_3_1_entering_a_game(self):
        kinds, flags = events.parse_kinds("BOARD,CHAT"), events.parse_flags("ML4")
        self.assertEqual(flags, ({"M"}, 4))
        items = plan(self.upto(21), 21, 0, kinds, flags[1])
        self.assertEqual(show(items), ["1..10", "11 BOARD", "12 CHAT", "13..20", "21 BOARD*"])

    def test_3_1_the_program_without_the_static_data_asks_for_it(self):
        items = plan(self.upto(21), 21, 0, events.parse_kinds("RULES,BOARD"))
        self.assertEqual(show(items), ["1 RULES*", "2..20", "21 BOARD*"])

    def test_3_2_following_along(self):
        items = plan(self.upto(21), 21, 16, events.parse_kinds("BOARD,SOW,CHAT"))
        self.assertEqual(show(items), ["17 SOW", "18..20", "21 BOARD*"])

    def test_3_3_waiting_with_events(self):
        kinds = events.parse_kinds("BOARD,CHAT")
        self.assertEqual(plan(self.upto(21), 21, 21, kinds), [])
        self.assertFalse(shown_after(self.upto(21), 21, kinds))
        more = self.upto(21) + [ev(22, "CHAT", "1", "take your time")]
        self.assertTrue(shown_after(more, 21, kinds))
        self.assertEqual(show(plan(more, 22, 21, kinds)), ["22 CHAT"])

    def test_3_4_the_players_own_move(self):
        read = events.parse_read("@21/BOARD,SOW,CHAT/M")
        n, kinds, (letters, window) = read
        self.assertEqual((n, letters, window), (21, {"M"}, None))
        self.assertEqual(show(plan(MANCALA, 25, n, kinds, window)), ["22 SOW", "23..24", "25 BOARD*"])

    def test_3_5_rejoining_after_a_long_absence(self):
        # Table 6 is at event 152. Its last chat is event 149, and boards stand between 22 and 152.
        table = []
        for seq in range(22, 153):
            if seq == 149:
                table.append(ev(seq, "CHAT", "1", "are you there?"))
            elif seq in (30, 60, 100, 147, 148, 152):
                table.append(ev(seq, "BOARD"))
            else:
                table.append(ev(seq, "NEXT", "0"))
        kinds, (_, window) = events.parse_kinds("BOARD,CHAT"), events.parse_flags("ML3")
        self.assertEqual(show(plan(table, 152, 21, kinds, window)),
                         ["22..147", "148 BOARD", "149 CHAT", "150..151", "152 BOARD*"])
        # A client that asked for BOARD alone gets one range, and the board.
        self.assertEqual(show(plan(table, 152, 21, events.parse_kinds("BOARD"), window)), ["22..151", "152 BOARD*"])

    def test_3_6_a_spectator(self):
        items = plan(self.upto(21), 21, 0, events.parse_kinds("RULES,BOARD,CHAT"))
        self.assertEqual(show(items), ["1 RULES*", "2..10", "11 BOARD", "12 CHAT", "13..20", "21 BOARD*"])

    def test_3_7_a_table_with_an_ignored_speaker(self):
        kinds = events.parse_kinds("BOARD,CHAT")
        table = MANCALA + [ev(26, "CHAT", "-1", "gg"), ev(27, "CHAT", "1", "hi")]
        speakers = {12: "bob", 26: "cy", 27: "bob"}
        ignored = ("cy",)
        self.assertEqual(show(plan(table, 27, 25, kinds, None, ignored, speakers)), ["26", "27 CHAT"])
        self.assertTrue(shown_after(table, 25, kinds, ignored, speakers))

    def test_3_7_only_the_ignored_speaker_has_spoken(self):
        kinds = events.parse_kinds("BOARD,CHAT")
        table = MANCALA + [ev(26, "CHAT", "-1", "gg")]
        speakers = {26: "cy"}
        self.assertFalse(shown_after(table, 25, kinds, ("cy",), speakers))
        self.assertEqual(show(plan(table, 26, 25, kinds, None, ("cy",), speakers)), ["26"])

    def test_3_7_the_second_line_of_the_ignored_speaker(self):
        kinds = events.parse_kinds("BOARD,CHAT")
        table = MANCALA + [ev(26, "CHAT", "-1", "gg"), ev(27, "CHAT", "1", "hi"), ev(28, "CHAT", "-1", "again")]
        speakers = {26: "cy", 27: "bob", 28: "cy"}
        self.assertEqual(show(plan(table, 28, 27, kinds, None, ("cy",), speakers)), ["28"])
        self.assertFalse(shown_after(table, 27, kinds, ("cy",), speakers))

    def test_3_7_a_client_that_asks_only_for_chat(self):
        self.assertEqual(show(plan(MANCALA, 25, 21, events.parse_kinds("CHAT"))), ["22..25"])


if __name__ == "__main__":
    unittest.main()
