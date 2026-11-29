"""The two privacy options a player turns on for themselves (docs/accounts.md, Privacy options): invites.known,
which turns down invitations from players the player has never shared a table with, and stats.hidden, which
keeps the player's statistics from other players. PRV reads and changes them, /privacy and the web's profile
settings page use PRV. Both are off until the player turns them on, and with both off nothing changes."""
import os
import re
import shutil
import sys
import tempfile
import unittest
from unittest import mock

from test_adapters import Browser, Stack
from test_adapters import query_of  # noqa: E402
from test_core import ROOT
from test_invites import FakeWriter
from test_scores import Helpers
from test_site import check

sys.path.insert(0, ROOT)
from parlord import store as store_module  # noqa: E402
from parlord.commands import wrap  # noqa: E402
from parlord.core import MAXLINE, PRIVACY_OPTIONS, Limits, Session  # noqa: E402
from parlord.store import Store  # noqa: E402

OFF = ["PRV invites.known off", "PRV stats.hidden off", "OK"]
USAGE = wrap(["Type /privacy to see them, /privacy invites known or anyone, or /privacy stats hidden or shown."],
             MAXLINE - 6)      # CMD wraps its lines


def inf(out):
    """The INF lines of a CMD reply."""
    return [l[4:] for l in out if l.startswith("INF")]


class Base(Helpers):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.saved_wait = Limits.ignore_decline_secs
        Limits.ignore_decline_secs = (0, 0)         # a turned-down invitation is declined at the next sweep

    async def asyncTearDown(self):
        Limits.ignore_decline_secs = self.saved_wait
        await super().asyncTearDown()

    async def private_table(self, owner, seats=3, game="dotsandboxes"):
        """A private open table that owner sits at -> its id."""
        tid = (await self.req(owner, "NEW %s standard players=%d vis=private" % (game, seats)))[-1].split()[1]
        self.assertEqual((await self.req(owner, "JON %s" % tid))[-1][:2], "OK")
        return tid

    async def open_table(self, owner, seats=3):
        """A public open table that owner sits at -> its id."""
        tid = (await self.req(owner, "NEW dotsandboxes standard players=%d" % seats))[-1].split()[1]
        self.assertEqual((await self.req(owner, "JON %s" % tid))[-1][:2], "OK")
        return tid

    def invite_events(self, tid):
        return [text for _, text in self.srv.tables[tid].events if "INVITE" in text]

    async def turn_on(self, who, option):
        self.assertEqual(await self.req(who, "PRV SET %s on" % option), ["OK"])


class Request(Base):
    async def test_every_option_is_off_until_the_player_turns_it_on(self):
        ann = await self.player("ann")
        self.assertEqual(PRIVACY_OPTIONS, ("invites.known", "stats.hidden"))
        self.assertEqual(await self.req(ann, "PRV"), OFF)

    async def test_set_turns_one_on_and_off_for_this_player_only(self):
        ann, bob = await self.player("ann"), await self.player("bob")
        self.assertEqual(await self.req(ann, "PRV SET invites.known on"), ["OK"])
        self.assertEqual(await self.req(ann, "PRV"), ["PRV invites.known on", "PRV stats.hidden off", "OK"])
        self.assertEqual(await self.req(bob, "PRV"), OFF)
        self.assertEqual(await self.req(ann, "prv set STATS.HIDDEN ON"), ["OK"], "words in any case")
        self.assertEqual(await self.req(ann, "PRV"), ["PRV invites.known on", "PRV stats.hidden on", "OK"])
        await self.req(ann, "PRV SET invites.known off")
        self.assertEqual(await self.req(ann, "PRV"), ["PRV invites.known off", "PRV stats.hidden on", "OK"])

    async def test_what_it_refuses(self):
        ann = await self.player("ann")
        self.assertEqual((await self.req(ann, "PRV SET invites.known"))[0][:10], "ERR SYNTAX")
        self.assertEqual((await self.req(ann, "PRV SET invites.known on now"))[0][:10], "ERR SYNTAX")
        self.assertEqual((await self.req(ann, "PRV bob"))[0][:10], "ERR SYNTAX", "no way to read another player's")
        self.assertEqual((await self.req(ann, "PRV SET stats.shown on"))[0][:11], "ERR BADKEY ")
        self.assertEqual((await self.req(ann, "PRV SET stats.hidden yes"))[0][:12], "ERR BADVALUE")
        self.assertEqual(await self.req(ann, "PRV"), OFF)
        self.assertEqual((await self.srv.dispatch(Session(FakeWriter()), "PRV"))[0][:9], "ERR NOHEL")

    async def test_the_choices_survive_a_restart(self):
        d = tempfile.mkdtemp(prefix="pnprivacy")
        self.addCleanup(shutil.rmtree, d, True)
        path = os.path.join(d, "parlor.db")
        srv = await self.server(path)
        ann = await self.player("ann", srv=srv)
        await self.req(ann, "PRV SET stats.hidden on", srv)
        await self.req(ann, "PRV SET invites.known on", srv)
        srv.store.db.close()
        srv2 = await self.server(path)
        ann2 = await self.player("ann", srv=srv2)
        self.assertEqual(await self.req(ann2, "PRV", srv2), ["PRV invites.known on", "PRV stats.hidden on", "OK"])


class InvitesKnown(Base):
    async def test_off_a_stranger_can_invite(self):
        ann, bob = await self.player("ann"), await self.player("bob")
        tid = await self.private_table(ann)
        self.assertEqual(await self.req(ann, "INV %s bob" % tid), ["OK"])
        self.assertEqual((await self.req(bob, "IVL"))[0].split()[:2], ["IVT", tid])
        self.assertEqual(self.invite_events(tid), ["INVITE - bob"])

    async def test_on_a_stranger_is_declined_and_it_looks_to_the_inviter_like_a_decline(self):
        ann, bob, cy = await self.player("ann"), await self.player("bob"), await self.player("cy")
        tid = await self.private_table(ann)
        self.assertEqual(await self.req(ann, "INV %s cy" % tid), ["OK"])        # cy says no for themselves
        self.assertEqual(await self.req(cy, "UNV %s cy" % tid), ["OK"])
        normal = self.invite_events(tid)
        self.assertEqual(normal, ["INVITE - cy", "UNINVITE - cy declined"])
        await self.turn_on(bob, "invites.known")
        self.assertEqual(await self.req(ann, "INV %s bob" % tid), ["OK"], "the inviter's reply is the usual one")
        self.assertEqual(self.invite_events(tid)[2:], ["INVITE - bob"], "it comes like any invitation")
        await self.srv.sweep()
        self.assertEqual([e.replace("bob", "cy") for e in self.invite_events(tid)[2:]], normal)
        seen = [l.split(" ", 3)[3] for l in await self.req(ann, "SIN %s 0" % tid) if "INVITE" in l]
        self.assertEqual(seen[-2:], ["INVITE - bob", "UNINVITE - bob declined"], "what the inviter reads")

    async def test_a_seat_held_for_them_is_asked_for_and_given_back_like_a_decline(self):
        ann, bob = await self.player("ann"), await self.player("bob")
        await self.turn_on(bob, "invites.known")
        tid = await self.private_table(ann)
        self.assertEqual(await self.req(ann, "INV %s bob 2" % tid), ["OK"])
        self.assertEqual(self.invite_events(tid), ["INVITE 2 bob"])
        await self.srv.sweep()
        self.assertEqual(self.invite_events(tid), ["INVITE 2 bob", "UNINVITE 2 bob declined"])
        self.assertEqual(self.srv.tables[tid].held(), set())

    async def test_the_invited_player_sees_nothing_of_it(self):
        ann, bob = await self.player("ann"), await self.player("bob")
        await self.turn_on(bob, "invites.known")
        tid = await self.private_table(ann)
        notices = self.srv.notice_seq
        self.assertEqual(await self.req(ann, "INV %s bob" % tid), ["OK"])
        for when in ("before it is declined", "after"):
            self.assertEqual(await self.req(bob, "IVL"), ["OK"], when)
            self.assertFalse(any(l.startswith("TAB") for l in await self.req(bob, "LST")), when)
            self.assertEqual((await self.req(bob, "SEE %s" % tid))[0][:11], "ERR PRIVATE", when)
            self.assertEqual((await self.req(bob, "JON %s" % tid))[0][:11], "ERR PRIVATE", when)
            if when == "after":
                break
            self.assertIn("bob", self.srv.tables[tid].invites, "it is kept until the sweep declines it")
            await self.srv.sweep()
        self.assertEqual(self.srv.tables[tid].invites, {})
        self.assertEqual(self.srv.store.load_invites(tid), {})
        self.assertEqual(self.srv.notice_seq, notices)

    async def test_the_reply_does_not_tell_whether_the_player_has_it_on(self):
        ann, bob, cy = await self.player("ann"), await self.player("bob"), await self.player("cy")
        await self.turn_on(bob, "invites.known")
        tid = await self.private_table(ann, seats=4)
        self.assertEqual(await self.req(ann, "INV %s bob" % tid), await self.req(ann, "INV %s cy" % tid))
        await self.req(bob, "OUT")
        await self.req(cy, "OUT")
        self.assertEqual(await self.req(ann, "INV %s bob" % tid), ["OK offline"])
        self.assertEqual(await self.req(ann, "INV %s cy" % tid), ["OK offline"])

    async def test_the_usual_checks_come_first(self):
        ann, bob = await self.player("ann"), await self.player("bob")
        await self.turn_on(bob, "invites.known")
        tid = await self.private_table(ann)
        self.assertEqual((await self.req(ann, "INV %s nobody" % tid))[0][:12], "ERR NOPLAYER")
        self.assertEqual((await self.req(ann, "INV %s bob 7" % tid))[0][:10], "ERR SYNTAX")
        self.assertEqual((await self.req(ann, "INV %s ann" % tid))[0][:9], "ERR STATE")

    async def test_players_who_sat_at_one_table_can_invite_each_other_afterward(self):
        ann, bob = await self.player("ann"), await self.player("bob")
        await self.turn_on(bob, "invites.known")
        await self.turn_on(ann, "invites.known")
        first = await self.open_table(ann)
        await self.req(bob, "JON %s" % first)
        await self.req(bob, "LVE %s" % first)           # they stood up again: they still shared that table
        self.assertTrue(self.srv.store.has_met("ann", "bob") and self.srv.store.has_met("bob", "ann"))
        tid = await self.private_table(ann)
        self.assertEqual(await self.req(ann, "INV %s bob" % tid), ["OK"])
        self.assertEqual(self.invite_events(tid), ["INVITE - bob"])
        self.assertEqual((await self.req(bob, "IVL"))[0].split()[:2], ["IVT", tid])
        tid2 = await self.private_table(bob)
        await self.req(bob, "INV %s ann" % tid2)
        self.assertEqual((await self.req(ann, "IVL"))[0].split()[:2], ["IVT", tid2])

    async def test_known_means_seated_together_not_just_on_the_same_server(self):
        ann, bob, cy = await self.player("ann"), await self.player("bob"), await self.player("cy")
        await self.turn_on(cy, "invites.known")
        t1 = await self.open_table(ann)
        await self.req(bob, "JON %s" % t1)
        self.assertFalse(self.srv.store.has_met("cy", "ann") or self.srv.store.has_met("cy", "bob"))
        t2 = await self.private_table(bob)
        await self.req(bob, "INV %s cy" % t2)
        await self.srv.sweep()
        self.assertEqual(self.srv.tables[t2].invites, {}, "bob never sat with cy")
        t3 = await self.open_table(cy)
        await self.req(ann, "JON %s" % t3)              # ann sits down at cy's table
        self.assertTrue(self.srv.store.has_met("cy", "ann") and self.srv.store.has_met("ann", "cy"))
        t4 = await self.private_table(ann, seats=2, game="reversi")      # ann waits at two tables already
        await self.req(ann, "INV %s cy" % t4)
        self.assertIn("cy", self.srv.tables[t4].invites, "ann sat with cy")
        self.assertFalse(self.srv.store.has_met("cy", "bob"), "a table of others is no meeting")

    async def test_a_table_of_three_makes_everyone_known_to_everyone(self):
        ann, bob, cy = await self.player("ann"), await self.player("bob"), await self.player("cy")
        await self.game(ann, bob, cy)
        for a, b in (("ann", "bob"), ("ann", "cy"), ("bob", "cy")):
            self.assertTrue(self.srv.store.has_met(a, b) and self.srv.store.has_met(b, a), (a, b))
        self.assertFalse(self.srv.store.has_met("ann", "ann"))

    async def test_the_bot_and_its_open_tables_count_like_players(self):
        ann, bo = await self.player("ann"), await self.player("bo", bot=True)
        await self.turn_on(ann, "invites.known")
        tid = await self.open_table(bo, seats=2)        # the bot's open table
        self.assertFalse(self.srv.store.has_met("ann", "bo"))
        await self.req(ann, "JON %s" % tid)             # a player takes the other seat
        self.assertTrue(self.srv.store.has_met("ann", "bo") and self.srv.store.has_met("bo", "ann"))
        t2 = await self.private_table(bo)
        await self.req(bo, "INV %s ann" % t2)
        self.assertIn("ann", self.srv.tables[t2].invites, "the bot can invite someone it sat with")

    async def test_an_ignored_stranger_and_a_stranger_are_declined_the_same_way(self):
        ann, bob, cy = await self.player("ann"), await self.player("bob"), await self.player("cy")
        await self.turn_on(bob, "invites.known")
        await self.req(bob, "IGN ADD ann")
        self.assertEqual(self.srv.invite_refusal(self.srv.players["bob"], "ann"), "ignored")
        self.assertEqual(self.srv.invite_refusal(self.srv.players["bob"], "cy"), "known")
        tid = await self.open_table(ann, seats=4)
        await self.req(cy, "JON %s" % tid)
        await self.req(ann, "INV %s bob" % tid)
        await self.req(cy, "INV %s bob" % tid)
        await self.srv.sweep()
        self.assertEqual(self.invite_events(tid), ["INVITE - bob", "INVITE - bob", "UNINVITE - bob declined"])
        self.assertEqual(await self.req(bob, "IVL"), ["OK"])

    async def test_turning_it_off_again_lets_invitations_in(self):
        ann, bob = await self.player("ann"), await self.player("bob")
        tid = await self.private_table(ann)
        await self.turn_on(bob, "invites.known")
        await self.req(ann, "INV %s bob" % tid)
        self.assertEqual(await self.req(bob, "IVL"), ["OK"])
        await self.req(bob, "PRV SET invites.known off")
        await self.req(ann, "INV %s bob" % tid)
        self.assertEqual(len(await self.req(bob, "IVL")), 2)

    async def test_sitting_at_open_tables_is_not_limited(self):
        ann, bob = await self.player("ann"), await self.player("bob")
        await self.turn_on(bob, "invites.known")
        tid = await self.open_table(ann, seats=2)
        self.assertEqual((await self.req(bob, "JON %s" % tid))[-1], "OK 1")

    async def test_the_chat_command_to_invite_goes_through_the_same_check(self):
        ann, bob = await self.player("ann"), await self.player("bob")
        await self.turn_on(bob, "invites.known")
        self.assertEqual((await self.req(ann, "CMD /invite bob reversi"))[-1], "OK")
        self.assertEqual(await self.req(bob, "IVL"), ["OK"])


class Cap(Base):
    async def test_a_player_keeps_at_most_the_cap_and_forgets_the_one_met_longest_ago(self):
        self.assertEqual(Limits.met_max, 200)
        s = Store()
        with mock.patch.object(store_module, "MET_MAX", 3):
            for i, other in enumerate(("b", "c", "d", "e", "f")):
                s.met_add("a", other, 100.0 + i)
            self.assertEqual({r[0] for r in s.db.execute("SELECT other FROM met WHERE player='a'")}, {"d", "e", "f"})
            self.assertTrue(s.has_met("d", "a"), "the others keep a")
            self.assertFalse(s.has_met("a", "b"))
            s.met_add("a", "d", 200.0)                  # meeting again renews it
            s.met_add("a", "g", 201.0)
            self.assertEqual({r[0] for r in s.db.execute("SELECT other FROM met WHERE player='a'")}, {"d", "f", "g"})

    async def test_the_cap_is_in_the_docs(self):
        text = open(os.path.join(ROOT, "docs", "accounts.md")).read()
        self.assertIn("%d players" % store_module.MET_MAX, text)


class Deletion(Base):
    async def test_deleting_an_account_deletes_what_it_chose_and_whom_it_met(self):
        ann, bob = await self.player("ann"), await self.player("bob")
        await self.turn_on(ann, "invites.known")
        await self.turn_on(ann, "stats.hidden")
        tid = await self.open_table(ann, seats=2)
        await self.req(bob, "JON %s" % tid)
        db = self.srv.store.db
        self.assertEqual(db.execute("SELECT COUNT(*) FROM met").fetchone()[0], 2)
        await self.srv.delete_player(self.srv.players["ann"])
        self.assertEqual(db.execute("SELECT COUNT(*) FROM met").fetchone()[0], 0, "bob forgot ann too")
        self.assertEqual(db.execute("SELECT COUNT(*) FROM choices").fetchone()[0], 0)

    async def test_a_new_account_with_the_old_name_is_a_stranger_and_starts_with_both_off(self):
        ann, bob = await self.player("ann"), await self.player("bob")
        await self.turn_on(bob, "invites.known")
        await self.turn_on(bob, "stats.hidden")
        tid = await self.open_table(ann, seats=2)
        await self.req(bob, "JON %s" % tid)
        await self.srv.delete_player(self.srv.players["bob"])
        bob2 = await self.player("bob")
        self.assertEqual(await self.req(bob2, "PRV"), OFF)
        self.assertFalse(self.srv.store.has_met("ann", "bob"))
        self.assertFalse(self.srv.store.has_met("bob", "ann"))
        await self.turn_on(bob2, "invites.known")
        t2 = await self.private_table(ann)
        await self.req(ann, "INV %s bob" % t2)
        await self.srv.sweep()
        self.assertEqual(self.srv.tables[t2].invites, {}, "the new bob never sat with ann")


class ExistingAccounts(unittest.TestCase):
    """A database from before the players met were kept."""

    def setUp(self):
        d = tempfile.mkdtemp(prefix="pnprivacy")
        self.addCleanup(shutil.rmtree, d, True)
        self.path = os.path.join(d, "parlor.db")

    def older(self, s):
        """s as it was before the met and choices tables."""
        s.db.execute("DROP TABLE met")
        s.db.execute("DROP TABLE choices")
        s.db.close()

    def test_they_start_with_the_players_the_table_records_show_and_with_every_option_off(self):
        s = Store(self.path)
        s.add_scores("5", "reversi/1", [("ann", 4, "win"), ("bob", 1, "loss")], at=100.0)
        s.add_scores("6", "gridwords/1", [("ann", 4, "win"), ("cy", 1, "loss"), ("di", 1, "loss")], at=200.0)
        s.db.execute("INSERT INTO tables (id, gtype, rules, options, seed, seats, status, seq, turn_secs, turn_seat,"
                     " deadline, created, touched) VALUES ('7', 'reversi/1', 'standard', '{}', 1, "
                     "'[\"eve\", \"bot\"]', 'open', 0, 3600, -1, 0, 1.0, 300.0)")
        self.older(s)
        s = Store(self.path)
        for a, b in (("ann", "bob"), ("bob", "ann"), ("ann", "cy"), ("cy", "di"), ("di", "ann"), ("eve", "bot"),
                     ("bot", "eve")):
            self.assertTrue(s.has_met(a, b), (a, b))
        for a, b in (("bob", "cy"), ("eve", "ann"), ("ann", "ann")):
            self.assertFalse(s.has_met(a, b), (a, b))
        self.assertEqual(s.choosers("invites.known") | s.choosers("stats.hidden"), set())
        s.db.close()

    def test_it_is_worked_out_once(self):
        s = Store(self.path)
        s.add_scores("5", "reversi/1", [("ann", 4, "win"), ("bob", 1, "loss")], at=100.0)
        s.db.execute("DELETE FROM met")
        s.db.close()
        s = Store(self.path)                    # the met table exists: nothing is worked out again
        self.assertFalse(s.has_met("ann", "bob"))
        s.db.close()

    def test_a_new_database_starts_with_nothing(self):
        s = Store(self.path)
        self.assertEqual(s.db.execute("SELECT COUNT(*) FROM met").fetchone()[0], 0)
        s.db.close()

    def test_what_is_worked_out_is_kept_to_the_cap(self):
        s = Store(self.path)
        for i in range(store_module.MET_MAX + 5):
            s.add_scores("t%d" % i, "reversi/1", [("ann", 4, "win"), ("p%03d" % i, 1, "loss")], at=100.0 + i)
        self.older(s)
        s = Store(self.path)
        self.assertEqual(s.db.execute("SELECT COUNT(*) FROM met WHERE player='ann'").fetchone()[0],
                         store_module.MET_MAX)
        self.assertFalse(s.has_met("ann", "p000"), "the oldest went")
        self.assertTrue(s.has_met("ann", "p%03d" % (store_module.MET_MAX + 4)))
        s.db.close()


class Game(Base):
    async def played(self):
        """ann beat bob at one table and cy beat bob at another, each after a turn at a public table. ann plays
        with a program and a machine and has a preferred machine."""
        ann, bob, cy = await self.player("ann"), await self.player("bob"), await self.player("cy")
        await self.req(ann, "PFL SET PREF Macintosh SE/30")
        await self.req(ann, "CLI PROG Eclipse 1.0")
        await self.req(ann, "CLI MACH Macintosh SE/30")
        t = await self.table("reversi", ann, bob)
        await self.req(ann, "MOV %s d3" % t.id)
        await self.req(bob, "RES %s" % t.id)
        t2 = await self.table("reversi", cy, bob)
        await self.req(cy, "MOV %s d3" % t2.id)
        await self.req(bob, "RES %s" % t2.id)
        return ann, bob, cy, t


class StatsHidden(Game):
    async def test_off_everyone_is_shown_as_before(self):
        ann, bob, cy, t = await self.played()
        self.assertEqual(await self.req(bob, "TOP"), ["TOP 1 ann 4 1 0 0 0", "TOP 1 cy 4 1 0 0 0",
                                                      "TOP 3 bob 0 0 0 0 2", "OK 3"])
        out = await self.req(bob, "PFL ann")
        self.assertEqual(out[:3], ["PFL NAME ann", "PFL PREF Macintosh SE/30", "PFL SCORE 4 1 0 0 0 1"])
        self.assertNotIn("PFL HIDDEN", out)
        self.assertEqual(len([l for l in await self.req(bob, "FEED 10") if l.startswith("TRN")]), 2)

    async def test_the_leaderboard_leaves_them_out(self):
        ann, bob, cy, t = await self.played()
        await self.turn_on(ann, "stats.hidden")
        shown = ["TOP 1 cy 4 1 0 0 0", "TOP 2 bob 0 0 0 0 2", "OK 2"]
        self.assertEqual(await self.req(bob, "TOP"), shown, "ranks close up and the count is of those shown")
        self.assertEqual(await self.req(Session(FakeWriter()), "TOP"), shown, "the same before signing in")
        self.assertEqual(await self.req(bob, "TOP 10 game=reversi"), shown)
        self.assertEqual(await self.req(ann, "TOP"), shown, "the board is the public one for them too")
        self.assertEqual(self.score("ann"), (4, 1, 0, 0, 0, 1), "the score is still kept")

    async def test_a_profile_shows_only_the_name_and_the_machine(self):
        ann, bob, cy, t = await self.played()
        await self.turn_on(ann, "stats.hidden")
        self.assertEqual(await self.req(bob, "PFL ann"), ["PFL NAME ann", "PFL PREF Macintosh SE/30", "PFL HIDDEN", "OK"])
        await self.req(ann, "PFL SET PREF")
        self.assertEqual(await self.req(bob, "PFL ann"), ["PFL NAME ann", "PFL HIDDEN", "OK"])
        self.assertIn("PFL SCORE 4 1 0 0 0 1", await self.req(bob, "PFL cy"), "other players are not touched")

    async def test_they_see_all_of_their_own(self):
        ann, bob, cy, t = await self.played()
        await self.turn_on(ann, "stats.hidden")
        out = await self.req(ann, "PFL")
        self.assertEqual(out[:4], ["PFL NAME ann", "PFL PREF Macintosh SE/30", "PFL HIDDEN", "PFL SCORE 4 1 0 0 0 1"])
        self.assertIn("PFL GAME reversi/1 1", out)
        self.assertIn("PFL PROG 1 Eclipse 1.0", out)
        self.assertEqual(await self.req(ann, "PFL ann"), out)

    async def test_other_players_ranks_are_the_ranks_on_the_board_they_are_shown(self):
        ann, bob, cy, t = await self.played()
        t2 = await self.table("reversi", ann, cy)
        await self.req(cy, "RES %s" % t2.id)            # ann has 8 points now, cy 4, bob 0
        self.assertIn("PFL SCORE 4 1 0 0 1 2", await self.req(bob, "PFL cy"))
        await self.turn_on(ann, "stats.hidden")
        self.assertEqual(await self.req(bob, "TOP"), ["TOP 1 cy 4 1 0 0 1", "TOP 2 bob 0 0 0 0 2", "OK 2"])
        self.assertIn("PFL SCORE 4 1 0 0 1 1", await self.req(bob, "PFL cy"), "cy is first of those shown")
        self.assertIn("PFL SCORE 0 0 0 0 2 2", await self.req(cy, "PFL bob"))
        self.assertIn("PFL SCORE 8 2 0 0 0 1", await self.req(ann, "PFL"), "ann's own rank, as it would be")

    async def test_the_activity_feed_leaves_their_turns_out(self):
        ann, bob, cy, t = await self.played()
        await self.turn_on(ann, "stats.hidden")
        feed = await self.req(bob, "FEED 10")
        self.assertEqual([l.split()[5] for l in feed if l.startswith("TRN")], ["cy"], "ann's turn is not in it")
        self.assertFalse(any("ann" in l for l in feed))
        self.assertEqual(await self.req(bob, "FEED 10 ann"), ["OK 0"])
        self.assertEqual(len([l for l in await self.req(ann, "FEED 10 ann") if l.startswith("TRN")]), 1,
                         "their own feed shows their turns")
        self.assertEqual(len([l for l in await self.req(ann, "FEED 10") if l.startswith("TRN")]), 2)
        await self.req(ann, "PRV SET stats.hidden off")
        self.assertEqual(len([l for l in await self.req(bob, "FEED 10") if l.startswith("TRN")]), 2)

    async def test_the_table_and_its_moves_stay_visible_to_those_who_play_or_watch(self):
        ann, bob, cy, t = await self.played()
        await self.turn_on(ann, "stats.hidden")
        t3 = await self.table("reversi", ann, cy)
        await self.req(ann, "MOV %s d3" % t3.id)
        tab = [l for l in await self.req(bob, "LST") if l.startswith("TAB %s " % t3.id)]
        self.assertEqual(len(tab), 1)
        self.assertIn("ann", tab[0])
        self.assertTrue(any(l.startswith("C ") for l in await self.req(cy, "VUE %s" % t3.id)),
                        "the game's own counts stay in its view")
        trn = await self.req(bob, "TRN %s" % t3.id)
        self.assertEqual(trn[0].split()[5], "ann", "the table's own record of moves stays")
        self.assertIn("TRX MOVE played d3, turning 1", trn)
        self.assertTrue(any("JOIN 0 ann" in l for l in await self.req(cy, "SIN %s 0" % t3.id)))
        self.assertIn("ann", [l.split()[1] for l in await self.req(bob, "WHO") if l.startswith("PLR")])

    async def test_counting_goes_on_so_turning_it_off_shows_it_all(self):
        ann, bob, cy, t = await self.played()
        await self.turn_on(ann, "stats.hidden")
        t2 = await self.table("reversi", ann, cy)
        await self.req(ann, "MOV %s d3" % t2.id)
        await self.req(cy, "RES %s" % t2.id)
        await self.req(ann, "PRV SET stats.hidden off")
        out = await self.req(bob, "PFL ann")
        self.assertIn("PFL SCORE 8 2 0 0 0 1", out)
        self.assertIn("PFL GAME reversi/1 2", out)

    async def test_what_the_chat_commands_say(self):
        ann, bob, cy, t = await self.played()
        await self.turn_on(ann, "stats.hidden")
        self.assertEqual(inf(await self.req(bob, "CMD /score ann")), ["ann does not show their score."])
        self.assertEqual(inf(await self.req(bob, "CMD /top"))[0], "Top: 1 cy 4, 2 bob 0.")
        self.assertEqual(inf(await self.req(ann, "CMD /score")), ["ann: 4 points: 1 win, 0 draws, 0 losses, "
                                                                  "0 resigned, number 1."])
        self.assertTrue(inf(await self.req(bob, "CMD /who ann"))[0].startswith("ann: online, plays on Macintosh SE/30."))


class Commands(Base):
    async def test_privacy_shows_and_changes_the_options(self):
        ann = await self.player("ann")
        self.assertEqual(inf(await self.req(ann, "CMD /privacy")), [
            "Invitations: anyone can invite you.",
            "Statistics: other players can see your score, counts and rank."] + USAGE)
        self.assertEqual(inf(await self.req(ann, "CMD /privacy invites known")), [
            "Invitations: only players you have shared a table with can invite you.",
            "Statistics: other players can see your score, counts and rank."])
        self.assertEqual(inf(await self.req(ann, "CMD /privacy stats hidden")), [
            "Invitations: only players you have shared a table with can invite you.",
            "Statistics: no other player can see your score, counts or rank."])
        self.assertEqual(await self.req(ann, "PRV"), ["PRV invites.known on", "PRV stats.hidden on", "OK"])
        await self.req(ann, "CMD /privacy invites anyone")
        await self.req(ann, "CMD /privacy stats shown")
        self.assertEqual(await self.req(ann, "PRV"), OFF)

    async def test_a_word_it_does_not_know_changes_nothing(self):
        ann = await self.player("ann")
        for line in ("/privacy invites sometimes", "/privacy invites", "/privacy stats known", "/privacy hide"):
            self.assertEqual(inf(await self.req(ann, "CMD " + line)), USAGE, line)
        self.assertEqual(await self.req(ann, "PRV"), OFF)

    async def test_it_is_in_the_help_and_the_docs(self):
        ann = await self.player("ann")
        self.assertIn("/privacy: your privacy options",
                      inf(await self.req(ann, "CMD /help")))
        text = open(os.path.join(ROOT, "docs", "chat-commands.md")).read()
        self.assertIn("| `/privacy", text)


class WebSettings(Stack):
    """The web's profile settings page, the profile page of a player who hides their statistics, and an
    invitation to a player who accepts only known players."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.ann, cls.bob, cls.cy = (Browser(cls.web_port), Browser(cls.web_port), Browser(cls.web_port))
        cls.ann.login("ann", "ann-Pass-word")
        cls.bob.login("bob", "bob-Pass-word")
        cls.cy.login("cy", "cy-Pass-word")
        st, loc, _, _ = cls.ann.act("/new.htm?g=reversi%2F1&turn=1h")
        cls.tid = query_of(loc)["t"][0]
        cls.bob.act("/join.htm?t=%s" % cls.tid)
        cls.ann.act("/move.htm?t=%s&mv=d3" % cls.tid)
        cls.ann.act("/profile.htm?save=1&m=Macintosh+SE%2F30")

    def test_the_settings_page_has_two_checkboxes_off_by_default(self):
        st, _, _, page = self.cy.act("/profile.htm")
        self.assertEqual(st, 200)
        self.assertEqual(check(page).problems, [])
        self.assertNotIn('name="mi"', page, "no email box while the server does not mail invitations")
        for field in ("ik", "sh"):
            self.assertRegex(page, r'<input type="checkbox" name="%s" value="1" id="%s" title="[^"]+">' % (field, field))
            self.assertIn('<label for="%s">' % field, page, "each field has its label, id and title")
        text = re.sub(r"<[^>]+>", "", page)
        self.assertIn("Accept invitations only from players I have shared a table with", text)
        self.assertIn("Never show my statistics to other players", text)
        self.assertIn("you still see you and your moves there", text)

    def test_saving_turns_them_on_and_leaving_them_unchecked_turns_them_off(self):
        self.assertIn("Saved.", self.cy.act("/profile.htm?save=1&m=&ik=1&sh=1")[3])
        page = self.cy.act("/profile.htm")[3]
        self.assertIn('name="ik" value="1" checked id="ik"', page)
        self.assertIn('name="sh" value="1" checked id="sh"', page)
        self.assertIn("Saved.", self.cy.act("/profile.htm?save=1&m=")[3])
        self.assertNotIn("checked", self.cy.act("/profile.htm")[3])

    def test_a_profile_that_hides_statistics_shows_only_the_name_and_machine(self):
        before = re.sub(r"<[^>]+>", "", self.bob.get("/player.htm?who=ann")[3])
        for shown in ("Macintosh SE/30", "Score:", "Latest turns", "ann played d3"):
            self.assertIn(shown, before)
        try:
            self.ann.act("/profile.htm?save=1&m=Macintosh+SE%2F30&sh=1")
            page = self.bob.get("/player.htm?who=ann")[3]
            self.assertEqual(check(page).problems, [])
            text = re.sub(r"<[^>]+>", "", page)
            self.assertIn("Preferred machine: Macintosh SE/30", text)
            for gone in ("Games", "Latest turns", "Played with", "Score:", "ann played", "leaderboard"):
                self.assertNotIn(gone, text)
            self.assertIn("ann does not show their statistics to other players.", text)
            own = re.sub(r"<[^>]+>", "", self.ann.get("/player.htm")[3])
            self.assertIn("Latest turns", own, "their own page shows it all")
            self.assertIn("You chose not to show your statistics", own)
            self.assertNotIn("ann played", re.sub(r"<[^>]+>", "", self.bob.get("/activity.htm")[3]))
        finally:
            self.ann.act("/profile.htm?save=1&m=Macintosh+SE%2F30")
        self.assertIn("ann played d3", re.sub(r"<[^>]+>", "", self.bob.get("/activity.htm")[3]))

    def test_an_invitation_to_a_player_who_accepts_only_known_players_never_shows(self):
        self.cy.act("/profile.htm?save=1&m=&ik=1")
        try:
            st, loc, _, _ = self.bob.act("/new.htm?g=reversi%2F1&turn=1h&vis=private")
            tid = query_of(loc)["t"][0]
            st, loc, _, _ = self.bob.act("/invite.htm?t=%s&who=cy&r=0" % tid)
            self.assertEqual(st, 302, "the inviter gets the usual answer")
            self.assertNotIn("Invitations for you", self.cy.get("/lobby.htm")[3])
        finally:
            self.cy.act("/profile.htm?save=1&m=")
        st, loc, _, _ = self.bob.act("/new.htm?g=reversi%2F1&turn=1h&vis=private")
        tid = query_of(loc)["t"][0]
        self.bob.act("/invite.htm?t=%s&who=cy&r=0" % tid)
        self.assertIn("Invitations for you", self.cy.get("/lobby.htm")[3])


if __name__ == "__main__":
    unittest.main()
