"""The privacy options a player turns on for themselves (docs/accounts.md, Privacy options): invites.known,
which turns down invitations from players the player has never shared a table with, stats.hidden, which
keeps the player's statistics from other players, and appear.offline, which is tested in test_appear_offline.py.
PROFILE shows them and PROFILE SET changes them, and /privacy and the web's profile settings page use that.
All are off until the player turns them on, and with all off nothing changes.

The core's own requests run in process (tests/rig.py). The chat commands (Commands, and the commands in
StatsHidden and InvitesKnown) go through parlord/commands.py, and WebSettings needs the web extension."""
import os
import re
import shutil
import sys
import tempfile
import unittest
from unittest import mock

from rig import Rig, Writer
from test_adapters import Browser, Stack
from test_adapters import query_of  # noqa: E402
from test_core import ROOT
from test_site import check

sys.path.insert(0, ROOT)
from parlord import store as store_module, wire  # noqa: E402
from parlord.commands import wrap  # noqa: E402
from parlord.core import PRIVACY_OPTIONS, TEXTLINE, Limits, Session  # noqa: E402
from parlord.store import Store  # noqa: E402
from speed import pending  # noqa: E402


def T(*fields):
    """A line of these fields, joined as the wire joins them."""
    return "\t".join(fields)


def on_off(invites, stats, appear="off"):
    """The three PROFILE lines of the options, as a player sees them in their own profile."""
    return [T("PROFILE", "invites.known", invites), T("PROFILE", "stats.hidden", stats),
            T("PROFILE", "appear.offline", appear)]


OFF = on_off("off", "off")
USAGE = wrap(["Type /privacy to see them, /privacy invites known or anyone, /privacy stats hidden or shown, or "
              "/privacy appear offline or online."], TEXTLINE - 6)      # COMMAND wraps its lines


def inf(out):
    """The INFO lines of a COMMAND reply."""
    return [l[5:] for l in out if l.startswith("INFO")]


def code(out):
    """The first two fields of a reply's first line: ERROR and its code."""
    return out[0].split("\t")[:2]


def of_kind(out, kind):
    return [l for l in out if l.split("\t")[0] == kind]


class Base(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.rigs = []
        self.rig = await self.server()
        self.srv = self.rig.srv
        self.saved_wait = Limits.ignore_decline_secs
        Limits.ignore_decline_secs = (0, 0)         # a turned-down invitation is declined at the next sweep

    async def asyncTearDown(self):
        Limits.ignore_decline_secs = self.saved_wait
        for r in self.rigs:
            await r.stop()

    async def server(self, db=":memory:"):
        r = await Rig(db=db).start()
        self.rigs.append(r)
        return r

    async def player(self, name, srv=None, bot=False):
        """A player signed in on the public port of the core (or of the Rig srv)."""
        rig = srv or self.rig
        p = await rig.player(name)
        if bot:
            rig.srv.players[name.lower()].bot = True        # as parlord/bots.py flags the bot's accounts
        return p

    async def req(self, p, *fields):
        return await p.req(*fields)

    async def options(self, p):
        """The privacy options in p's own profile."""
        return [l for l in await p.req("PROFILE") if l.split("\t")[1:2] and l.split("\t")[1] in PRIVACY_OPTIONS]

    async def table(self, game, *players, opts=None):
        """A running table of game with these players seated in order -> the Table."""
        n = len(players)
        rules = self.srv.plugins["%s/1" % game].info["rules"][0]
        out = await players[0].req("NEW", game, rules, *(opts or ["players=%d" % n]))
        self.assertEqual(out[-1].split("\t")[0], "OK", out)
        tid = out[-1].split("\t")[1]
        for p in players:
            self.assertEqual((await p.req("JOIN", tid))[-1].split("\t")[0], "OK")
        t = self.srv.tables[tid]
        self.assertEqual(t.status, "playing")
        return t

    async def game(self, *players):
        """A running table of three, which makes everyone known to everyone."""
        return await self.table("dotsandboxes", *players)

    def score(self, name):
        return self.srv.store.score(name)

    async def private_table(self, owner, seats=3, game="dotsandboxes"):
        """A private open table that owner sits at -> its id."""
        out = await owner.req("NEW", game, "standard", "players=%d" % seats, "vis=private")
        tid = out[-1].split("\t")[1]
        self.assertEqual((await owner.req("JOIN", tid))[-1][:2], "OK")
        return tid

    async def open_table(self, owner, seats=3):
        """A public open table that owner sits at -> its id."""
        out = await owner.req("NEW", "dotsandboxes", "standard", "players=%d" % seats)
        tid = out[-1].split("\t")[1]
        self.assertEqual((await owner.req("JOIN", tid))[-1][:2], "OK")
        return tid

    def invite_events(self, tid):
        return [text for _, text in self.srv.tables[tid].events if text.split("\t")[0] in ("INVITE", "UNINVITE")]

    async def invitations(self, p):
        return of_kind(await p.req("INVITATIONS"), "INVITATION")

    async def turn_on(self, who, option):
        self.assertEqual(await who.req("PROFILE", "SET", option, "on"), ["OK"])


class Request(Base):
    async def test_every_option_is_off_until_the_player_turns_it_on(self):
        ann = await self.player("ann")
        self.assertEqual(PRIVACY_OPTIONS, ("invites.known", "stats.hidden", "appear.offline"))
        self.assertEqual(await self.options(ann), OFF)

    async def test_set_turns_one_on_and_off_for_this_player_only(self):
        ann, bob = await self.player("ann"), await self.player("bob")
        self.assertEqual(await ann.req("PROFILE", "SET", "invites.known", "on"), ["OK"])
        self.assertEqual(await self.options(ann), on_off("on", "off"))
        self.assertEqual(await self.options(bob), OFF)
        self.assertEqual(await ann.req("profile", "set", "STATS.HIDDEN", "ON"), ["OK"], "words in any case")
        self.assertEqual(await self.options(ann), on_off("on", "on"))
        await ann.req("PROFILE", "SET", "invites.known", "off")
        self.assertEqual(await self.options(ann), on_off("off", "on"))

    async def test_what_it_refuses(self):
        ann, bob = await self.player("ann"), await self.player("bob")
        self.assertEqual(code(await ann.req("PROFILE", "SET", "invites.known")), ["ERROR", "SYNTAX"])
        self.assertEqual(code(await ann.req("PROFILE", "SET", "invites.known", "on", "now")), ["ERROR", "SYNTAX"])
        self.assertEqual(await self.options(bob), OFF)
        self.assertEqual([l for l in await ann.req("PROFILE", "bob") if l.split("\t")[1:2] and
                          l.split("\t")[1] in PRIVACY_OPTIONS], [], "no way to read another player's")
        self.assertEqual(code(await ann.req("PROFILE", "SET", "stats.shown", "on")), ["ERROR", "BADKEY"])
        self.assertEqual(code(await ann.req("PROFILE", "SET", "stats.hidden", "yes")), ["ERROR", "BADVALUE"])
        self.assertEqual(await self.options(ann), OFF)
        self.assertEqual(code(await self.srv.dispatch(Session(Writer()), wire.join("PROFILE"))), ["ERROR", "NOHELO"])

    async def test_the_choices_survive_a_restart(self):
        d = tempfile.mkdtemp(prefix="pnprivacy")
        self.addCleanup(shutil.rmtree, d, True)
        path = os.path.join(d, "parlor.db")
        rig = await self.server(path)
        ann = await self.player("ann", srv=rig)
        await ann.req("PROFILE", "SET", "stats.hidden", "on")
        await ann.req("PROFILE", "SET", "invites.known", "on")
        rig.srv.store.db.close()
        rig2 = await self.server(path)
        ann2 = await self.player("ann", srv=rig2)
        self.assertEqual(await self.options(ann2), on_off("on", "on"))


class InvitesKnown(Base):
    async def test_off_a_stranger_can_invite(self):
        ann, bob = await self.player("ann"), await self.player("bob")
        tid = await self.private_table(ann)
        self.assertEqual(await ann.req("INVITE", tid, "bob"), ["OK"])
        self.assertEqual((await self.invitations(bob))[0].split("\t")[:2], ["INVITATION", tid])
        self.assertEqual(self.invite_events(tid), [T("INVITE", "-", "bob")])

    async def test_on_a_stranger_is_declined_and_it_looks_to_the_inviter_like_a_decline(self):
        ann, bob, cy = await self.player("ann"), await self.player("bob"), await self.player("cy")
        tid = await self.private_table(ann)
        self.assertEqual(await ann.req("INVITE", tid, "cy"), ["OK"])        # cy says no for themselves
        self.assertEqual(await cy.req("UNINVITE", tid, "cy"), ["OK"])
        normal = self.invite_events(tid)
        self.assertEqual(normal, [T("INVITE", "-", "cy"), T("UNINVITE", "-", "cy", "declined")])
        await self.turn_on(bob, "invites.known")
        self.assertEqual(await ann.req("INVITE", tid, "bob"), ["OK"], "the inviter's reply is the usual one")
        self.assertEqual(self.invite_events(tid)[2:], [T("INVITE", "-", "bob")], "it comes like any invitation")
        await self.srv.sweep()
        self.assertEqual([e.replace("bob", "cy") for e in self.invite_events(tid)[2:]], normal)
        seen = [T(*l.split("\t")[3:]) for l in await ann.req("EVENTS", tid, "0", "kinds=INVITE,UNINVITE")
                if "INVITE" in l.split("\t")[3:4][0:1] or l.split("\t")[3:4] == ["UNINVITE"]]
        self.assertEqual(seen[-2:], [T("INVITE", "-", "bob"), T("UNINVITE", "-", "bob", "declined")],
                         "what the inviter reads")

    async def test_a_seat_held_for_them_is_asked_for_and_given_back_like_a_decline(self):
        ann, bob = await self.player("ann"), await self.player("bob")
        await self.turn_on(bob, "invites.known")
        tid = await self.private_table(ann)
        self.assertEqual(await ann.req("INVITE", tid, "bob", "2"), ["OK"])
        self.assertEqual(self.invite_events(tid), [T("INVITE", "2", "bob")])
        await self.srv.sweep()
        self.assertEqual(self.invite_events(tid), [T("INVITE", "2", "bob"), T("UNINVITE", "2", "bob", "declined")])
        self.assertEqual(self.srv.tables[tid].held(), set())

    async def test_the_invited_player_sees_nothing_of_it(self):
        ann, bob = await self.player("ann"), await self.player("bob")
        await self.turn_on(bob, "invites.known")
        tid = await self.private_table(ann)
        notices = self.srv.notice_seq
        self.assertEqual(await ann.req("INVITE", tid, "bob"), ["OK"])
        for when in ("before it is declined", "after"):
            self.assertEqual(await self.invitations(bob), [], when)
            self.assertEqual(of_kind(await bob.req("LIST"), "TABLE"), [], when)
            self.assertEqual(code(await bob.req("WATCH", tid)), ["ERROR", "PRIVATE"], when)
            self.assertEqual(code(await bob.req("JOIN", tid)), ["ERROR", "PRIVATE"], when)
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
        self.assertEqual(await ann.req("INVITE", tid, "bob"), await ann.req("INVITE", tid, "cy"))
        await bob.req("SIGNOUT")
        await cy.req("SIGNOUT")
        self.assertEqual(await ann.req("INVITE", tid, "bob"), ["OK\toffline"])
        self.assertEqual(await ann.req("INVITE", tid, "cy"), ["OK\toffline"])

    async def test_the_usual_checks_come_first(self):
        ann, bob = await self.player("ann"), await self.player("bob")
        await self.turn_on(bob, "invites.known")
        tid = await self.private_table(ann)
        self.assertEqual(code(await ann.req("INVITE", tid, "nobody")), ["ERROR", "NOPLAYER"])
        self.assertEqual(code(await ann.req("INVITE", tid, "bob", "7")), ["ERROR", "SYNTAX"])
        self.assertEqual(code(await ann.req("INVITE", tid, "ann")), ["ERROR", "STATE"])

    async def test_players_who_sat_at_one_table_can_invite_each_other_afterward(self):
        ann, bob = await self.player("ann"), await self.player("bob")
        await self.turn_on(bob, "invites.known")
        await self.turn_on(ann, "invites.known")
        first = await self.open_table(ann)
        await bob.req("JOIN", first)
        await bob.req("LEAVE", first)           # they stood up again: they still shared that table
        self.assertTrue(self.srv.store.has_met("ann", "bob") and self.srv.store.has_met("bob", "ann"))
        tid = await self.private_table(ann)
        self.assertEqual(await ann.req("INVITE", tid, "bob"), ["OK"])
        self.assertEqual(self.invite_events(tid), [T("INVITE", "-", "bob")])
        self.assertEqual((await self.invitations(bob))[0].split("\t")[:2], ["INVITATION", tid])
        tid2 = await self.private_table(bob)
        await bob.req("INVITE", tid2, "ann")
        self.assertEqual((await self.invitations(ann))[0].split("\t")[:2], ["INVITATION", tid2])

    async def test_known_means_seated_together_not_just_on_the_same_server(self):
        ann, bob, cy = await self.player("ann"), await self.player("bob"), await self.player("cy")
        await self.turn_on(cy, "invites.known")
        t1 = await self.open_table(ann)
        await bob.req("JOIN", t1)
        self.assertFalse(self.srv.store.has_met("cy", "ann") or self.srv.store.has_met("cy", "bob"))
        t2 = await self.private_table(bob)
        await bob.req("INVITE", t2, "cy")
        await self.srv.sweep()
        self.assertEqual(self.srv.tables[t2].invites, {}, "bob never sat with cy")
        t3 = await self.open_table(cy)
        await ann.req("JOIN", t3)               # ann sits down at cy's table
        self.assertTrue(self.srv.store.has_met("cy", "ann") and self.srv.store.has_met("ann", "cy"))
        t4 = await self.private_table(ann, seats=2, game="reversi")      # ann waits at two tables already
        await ann.req("INVITE", t4, "cy")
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
        await ann.req("JOIN", tid)                      # a player takes the other seat
        self.assertTrue(self.srv.store.has_met("ann", "bo") and self.srv.store.has_met("bo", "ann"))
        t2 = await self.private_table(bo)
        await bo.req("INVITE", t2, "ann")
        self.assertIn("ann", self.srv.tables[t2].invites, "the bot can invite someone it sat with")

    async def test_an_ignored_stranger_and_a_stranger_are_declined_the_same_way(self):
        ann, bob, cy = await self.player("ann"), await self.player("bob"), await self.player("cy")
        await self.turn_on(bob, "invites.known")
        await bob.req("IGNORE", "ADD", "ann")
        self.assertEqual(self.srv.invite_refusal(self.srv.players["bob"], "ann"), "ignored")
        self.assertEqual(self.srv.invite_refusal(self.srv.players["bob"], "cy"), "known")
        tid = await self.open_table(ann, seats=4)
        await cy.req("JOIN", tid)
        await ann.req("INVITE", tid, "bob")
        await cy.req("INVITE", tid, "bob")
        await self.srv.sweep()
        self.assertEqual(self.invite_events(tid), [T("INVITE", "-", "bob"), T("INVITE", "-", "bob"),
                                                   T("UNINVITE", "-", "bob", "declined")])
        self.assertEqual(await self.invitations(bob), [])

    async def test_turning_it_off_again_lets_invitations_in(self):
        ann, bob = await self.player("ann"), await self.player("bob")
        tid = await self.private_table(ann)
        await self.turn_on(bob, "invites.known")
        await ann.req("INVITE", tid, "bob")
        self.assertEqual(await self.invitations(bob), [])
        await bob.req("PROFILE", "SET", "invites.known", "off")
        await ann.req("INVITE", tid, "bob")
        self.assertEqual(len(await self.invitations(bob)), 1)

    async def test_sitting_at_open_tables_is_not_limited(self):
        ann, bob = await self.player("ann"), await self.player("bob")
        await self.turn_on(bob, "invites.known")
        tid = await self.open_table(ann, seats=2)
        self.assertEqual((await bob.req("JOIN", tid))[-1], "OK\t1")

    async def test_the_chat_command_to_invite_goes_through_the_same_check(self):
        ann, bob = await self.player("ann"), await self.player("bob")
        await self.turn_on(bob, "invites.known")
        self.assertEqual((await ann.req("COMMAND", "/invite bob reversi"))[-1], "OK")
        self.assertTrue(any(T("INVITE", "1", "bob") in [e for _, e in t.events] for t in self.srv.tables.values()),
                        "the command did invite bob")
        self.assertEqual(await self.invitations(bob), [])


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
        await bob.req("JOIN", tid)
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
        await bob.req("JOIN", tid)
        await self.srv.delete_player(self.srv.players["bob"])
        bob2 = await self.player("bob")
        self.assertEqual(await self.options(bob2), OFF)
        self.assertFalse(self.srv.store.has_met("ann", "bob"))
        self.assertFalse(self.srv.store.has_met("bob", "ann"))
        await self.turn_on(bob2, "invites.known")
        t2 = await self.private_table(ann)
        await ann.req("INVITE", t2, "bob")
        await self.srv.sweep()
        self.assertEqual(self.srv.tables[t2].invites, {}, "the new bob never sat with ann")


class NewDatabase(unittest.TestCase):
    """The tables of the players met and of their choices start empty. A database has only the one format."""

    def test_a_new_database_starts_with_nothing(self):
        d = tempfile.mkdtemp(prefix="pnprivacy")
        self.addCleanup(shutil.rmtree, d, True)
        s = Store(os.path.join(d, "parlor.db"))
        self.assertEqual(s.db.execute("SELECT COUNT(*) FROM met").fetchone()[0], 0)
        self.assertEqual(s.choosers("invites.known") | s.choosers("stats.hidden"), set())
        s.db.close()


class Game(Base):
    async def played(self):
        """ann beat bob at one table and cy beat bob at another, each after a turn at a public table. ann plays
        with a program and a machine and has a preferred machine."""
        ann, bob, cy = await self.player("ann"), await self.player("bob"), await self.player("cy")
        await ann.req("PROFILE", "SET", "machine", "Macintosh SE/30")
        await ann.req("IDENTIFY", "PROGRAM", "Eclipse 1.0")
        await ann.req("IDENTIFY", "MACHINE", "Macintosh SE/30")
        t = await self.table("reversi", ann, bob)
        await ann.req("MOVE", t.id, "d3")
        await bob.req("RESIGN", t.id)
        t2 = await self.table("reversi", cy, bob)
        await cy.req("MOVE", t2.id, "d3")
        await bob.req("RESIGN", t2.id)
        return ann, bob, cy, t


class StatsHidden(Game):
    async def test_off_everyone_is_shown_as_before(self):
        ann, bob, cy, t = await self.played()
        self.assertEqual(await bob.req("TOP"), [T("RANK", "1", "ann", "4", "1", "0", "0", "0"),
                                                T("RANK", "1", "cy", "4", "1", "0", "0", "0"),
                                                T("RANK", "3", "bob", "0", "0", "0", "0", "2"), "OK\t3"])
        out = await bob.req("PROFILE", "ann")
        self.assertEqual(out[:3], [T("PROFILE", "NAME", "ann"), T("PROFILE", "PREFERRED", "Macintosh SE/30"),
                                   T("PROFILE", "SCORE", "4", "1", "0", "0", "0", "1")])
        self.assertNotIn("PROFILE\tHIDDEN", out)
        self.assertEqual(len(of_kind(await bob.req("FEED", "10"), "EVENT")), 2)

    async def test_the_leaderboard_leaves_them_out(self):
        ann, bob, cy, t = await self.played()
        await self.turn_on(ann, "stats.hidden")
        shown = [T("RANK", "1", "cy", "4", "1", "0", "0", "0"), T("RANK", "2", "bob", "0", "0", "0", "0", "2"),
                 "OK\t2"]
        self.assertEqual(await bob.req("TOP"), shown, "ranks close up and the count is of those shown")
        before = self.srv.dispatch(Session(Writer()), wire.join("TOP"))
        self.assertEqual(await before, shown, "the same before signing in")
        self.assertEqual(await bob.req("TOP", "10", "game=reversi"), shown)
        self.assertEqual(await ann.req("TOP"), shown, "the board is the public one for them too")
        self.assertEqual(self.score("ann"), (4, 1, 0, 0, 0, 1), "the score is still kept")

    async def test_a_profile_shows_only_the_name_and_the_machine(self):
        ann, bob, cy, t = await self.played()
        await self.turn_on(ann, "stats.hidden")
        self.assertEqual(await bob.req("PROFILE", "ann"), [T("PROFILE", "NAME", "ann"),
                                                           T("PROFILE", "PREFERRED", "Macintosh SE/30"),
                                                           "PROFILE\tHIDDEN", "OK"])
        await ann.req("PROFILE", "SET", "machine")
        self.assertEqual(await bob.req("PROFILE", "ann"), [T("PROFILE", "NAME", "ann"), "PROFILE\tHIDDEN", "OK"])
        self.assertIn(T("PROFILE", "SCORE", "4", "1", "0", "0", "0", "1"), await bob.req("PROFILE", "cy"),
                      "other players are not touched")

    async def test_they_see_all_of_their_own(self):
        ann, bob, cy, t = await self.played()
        await self.turn_on(ann, "stats.hidden")
        out = await ann.req("PROFILE")
        self.assertEqual(out[:7], [T("PROFILE", "NAME", "ann"), T("PROFILE", "PREFERRED", "Macintosh SE/30")] +
                         on_off("off", "on") + ["PROFILE\tHIDDEN", T("PROFILE", "SCORE", "4", "1", "0", "0", "0", "1")])
        self.assertIn(T("PROFILE", "GAME", "reversi/1", "1"), out)
        self.assertIn(T("PROFILE", "PROGRAM", "1", "Eclipse 1.0"), out)
        self.assertEqual(await ann.req("PROFILE", "ann"), out)

    async def test_other_players_ranks_are_the_ranks_on_the_board_they_are_shown(self):
        ann, bob, cy, t = await self.played()
        t2 = await self.table("reversi", ann, cy)
        await cy.req("RESIGN", t2.id)            # ann has 8 points now, cy 4, bob 0
        self.assertIn(T("PROFILE", "SCORE", "4", "1", "0", "0", "1", "2"), await bob.req("PROFILE", "cy"))
        await self.turn_on(ann, "stats.hidden")
        self.assertEqual(await bob.req("TOP"), [T("RANK", "1", "cy", "4", "1", "0", "0", "1"),
                                                T("RANK", "2", "bob", "0", "0", "0", "0", "2"), "OK\t2"])
        self.assertIn(T("PROFILE", "SCORE", "4", "1", "0", "0", "1", "1"), await bob.req("PROFILE", "cy"),
                      "cy is first of those shown")
        self.assertIn(T("PROFILE", "SCORE", "0", "0", "0", "0", "2", "2"), await cy.req("PROFILE", "bob"))
        self.assertIn(T("PROFILE", "SCORE", "8", "2", "0", "0", "0", "1"), await ann.req("PROFILE"),
                      "ann's own rank, as it would be")

    async def test_the_activity_feed_leaves_their_turns_out(self):
        ann, bob, cy, t = await self.played()
        await self.turn_on(ann, "stats.hidden")
        feed = await bob.req("FEED", "10")
        self.assertEqual([l.split("\t")[5] for l in of_kind(feed, "EVENT")], ["cy"], "ann's turn is not in it")
        self.assertFalse(any("ann" in l for l in feed))
        self.assertEqual(await bob.req("FEED", "10", "ann"), ["OK\t0"])
        self.assertEqual(len(of_kind(await ann.req("FEED", "10", "ann"), "EVENT")), 1,
                         "their own feed shows their turns")
        self.assertEqual(len(of_kind(await ann.req("FEED", "10"), "EVENT")), 2)
        await ann.req("PROFILE", "SET", "stats.hidden", "off")
        self.assertEqual(len(of_kind(await bob.req("FEED", "10"), "EVENT")), 2)

    async def test_the_table_and_its_moves_stay_visible_to_those_who_play_or_watch(self):
        ann, bob, cy, t = await self.played()
        await self.turn_on(ann, "stats.hidden")
        t3 = await self.table("reversi", ann, cy)
        await ann.req("MOVE", t3.id, "d3")
        tab = [l for l in await bob.req("LIST") if l.startswith("TABLE\t%s\t" % t3.id)]
        self.assertEqual(len(tab), 1)
        self.assertIn("ann", tab[0])
        self.assertTrue(any(l.startswith("C\t") for l in await cy.req("EVENTS", t3.id, "0", "kinds=BOARD")),
                        "the game's own counts stay in its view")
        self.assertEqual(await bob.req("WATCH", t3.id), ["OK"])
        turns = await bob.req("EVENTS", t3.id, "0", "kinds=TURN")
        turn = [l for l in turns if l.split("\t")[3:4] == ["TURN"]]
        self.assertEqual(turn[0].split("\t")[5], "ann", "the table's own record of moves stays")
        self.assertIn(T("MOVE", "played d3, turning 1"), turns)
        self.assertTrue(any(l.split("\t")[3:6] == ["JOIN", "0", "ann"] for l in await cy.req("EVENTS", t3.id, "0")))
        self.assertIn("ann", [l.split("\t")[1] for l in of_kind(await bob.req("WHO"), "PLAYER")])

    async def test_counting_goes_on_so_turning_it_off_shows_it_all(self):
        ann, bob, cy, t = await self.played()
        await self.turn_on(ann, "stats.hidden")
        t2 = await self.table("reversi", ann, cy)
        await ann.req("MOVE", t2.id, "d3")
        await cy.req("RESIGN", t2.id)
        await ann.req("PROFILE", "SET", "stats.hidden", "off")
        out = await bob.req("PROFILE", "ann")
        self.assertIn(T("PROFILE", "SCORE", "8", "2", "0", "0", "0", "1"), out)
        self.assertIn(T("PROFILE", "GAME", "reversi/1", "2"), out)

    async def test_what_the_chat_commands_say(self):
        ann, bob, cy, t = await self.played()
        await self.turn_on(ann, "stats.hidden")
        self.assertEqual(inf(await bob.req("COMMAND", "/score ann")), ["ann does not show their score."])
        self.assertEqual(inf(await bob.req("COMMAND", "/top"))[0], "Top: 1 cy 4, 2 bob 0.")
        self.assertEqual(inf(await ann.req("COMMAND", "/score")), ["ann: 4 points: 1 win, 0 draws, 0 losses, "
                                                                   "0 resigned, number 1."])
        self.assertTrue(inf(await bob.req("COMMAND", "/who ann"))[0].startswith(
            "ann: online, plays on Macintosh SE/30."))


class Commands(Base):
    async def test_privacy_shows_and_changes_the_options(self):
        ann = await self.player("ann")
        self.assertEqual(inf(await ann.req("COMMAND", "/privacy")), [
            "Invitations: anyone can invite you.",
            "Statistics: other players can see your score, counts and rank.",
            "Presence: other players see you as online while you are signed in."] + USAGE)
        self.assertEqual(inf(await ann.req("COMMAND", "/privacy invites known")), [
            "Invitations: only players you have shared a table with can invite you.",
            "Statistics: other players can see your score, counts and rank.",
            "Presence: other players see you as online while you are signed in."])
        self.assertEqual(inf(await ann.req("COMMAND", "/privacy stats hidden")), [
            "Invitations: only players you have shared a table with can invite you.",
            "Statistics: no other player can see your score, counts or rank.",
            "Presence: other players see you as online while you are signed in."])
        self.assertEqual(await self.options(ann), on_off("on", "on"))
        await ann.req("COMMAND", "/privacy invites anyone")
        await ann.req("COMMAND", "/privacy stats shown")
        self.assertEqual(await self.options(ann), OFF)

    async def test_a_word_it_does_not_know_changes_nothing(self):
        ann = await self.player("ann")
        for line in ("/privacy invites sometimes", "/privacy invites", "/privacy stats known", "/privacy hide"):
            self.assertEqual(inf(await ann.req("COMMAND", line)), USAGE, line)
        self.assertEqual(await self.options(ann), OFF)

    async def test_it_is_in_the_help_and_the_docs(self):
        ann = await self.player("ann")
        self.assertIn("/privacy: your privacy options", inf(await ann.req("COMMAND", "/help")))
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
