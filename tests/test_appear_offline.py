"""The profile option appear.offline (docs/accounts.md, Who is online and Privacy options): a player who turns it
on is signed in and can do everything, and other players see them as offline. They are left out of WHO and of
what the server extensions work out from it (the lists of who is online and the notices of arrivals and
departures), and an invitation to them behaves as it does for a player who is offline. The tables they sit at
show them as any table does. The server's own count of who is on (the admin screens, the analytics sample, the
database the deployer's quiet check reads) still counts them.

The core's own requests run in process (tests/rig.py). The extensions' part is tested on their lists (the FIBS
and DOoM hubs, the telnet line, the lobby page) and with the web extension on a real stack."""
import os
import re
import shutil
import sqlite3
import tempfile
import time
import types
import unittest

from rig import Rig, Writer
from test_adapters import Browser, Stack
from test_core import ROOT

from parlord import replies  # noqa: E402
from parlord.admin import Admin  # noqa: E402
from parlord.commands import wrap  # noqa: E402
from parlord.core import APPEAR_OFFLINE, PRIVACY_OPTIONS, TEXTLINE, Limits, Session  # noqa: E402
from adapters import botflag, doom, fibs, telnet, web  # noqa: E402

OPTION = "appear.offline"
# The query of /usr/local/sbin/parlornet-quiet (parlornet-infra, host/deploy/quiet.sh) that counts the players the
# database saw in the last 15 minutes, leaving out the bots. The deployer waits while it is not 0.
QUIET_QUERY = ("select count(*) from players where last_seen > strftime('%s', 'now') - 900 "
               "and 'bot:' || name not in (select key from meta)")


def who_names(lines):
    """The names in a WHO reply, in its order."""
    return [f[1] for f in (l.split("\t") for l in lines) if f[0] == "PLAYER"]


def last(lines):
    return lines[-1].split("\t")


class Base(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.rigs = []
        self.rig = await self.server()
        self.srv = self.rig.srv

    async def asyncTearDown(self):
        for r in self.rigs:
            await r.stop()

    async def server(self, db=":memory:"):
        r = await Rig(db=db).start()
        self.rigs.append(r)
        return r

    async def player(self, name, rig=None):
        return await (rig or self.rig).player(name)

    async def hide(self, p):
        self.assertEqual(await p.req("PROFILE", "SET", OPTION, "on"), ["OK"])

    async def show(self, p):
        self.assertEqual(await p.req("PROFILE", "SET", OPTION, "off"), ["OK"])


class Option(Base):
    async def test_it_is_a_profile_option_that_is_off_until_the_player_turns_it_on(self):
        ann = await self.player("ann")
        self.assertIn(OPTION, PRIVACY_OPTIONS)
        self.assertIn("PROFILE\t%s\toff" % OPTION, await ann.req("PROFILE"))
        await self.hide(ann)
        self.assertIn("PROFILE\t%s\ton" % OPTION, await ann.req("PROFILE"))
        self.assertEqual(await ann.req("profile", "set", "APPEAR.OFFLINE", "Off"), ["OK"], "words in any case")
        self.assertIn("PROFILE\t%s\toff" % OPTION, await ann.req("PROFILE"))
        self.assertEqual(last(await ann.req("PROFILE", "SET", OPTION, "maybe"))[:2], ["ERROR", "BADVALUE"])

    async def test_nobody_else_can_read_it(self):
        ann, bob = await self.player("ann"), await self.player("bob")
        await self.hide(ann)
        self.assertNotIn(OPTION, " ".join(await bob.req("PROFILE", "ann")))
        self.assertIn("PROFILE\t%s\toff" % OPTION, await bob.req("PROFILE"), "bob's own profile says off")

    async def test_it_survives_signing_out_and_a_restart(self):
        d = tempfile.mkdtemp(prefix="pnoffline")
        self.addCleanup(shutil.rmtree, d, True)
        path = os.path.join(d, "parlor.db")
        rig = await self.server(path)
        ann = await self.player("ann", rig)
        await self.hide(ann)
        await ann.req("SIGNOUT")
        ann = await self.player("ann", rig)
        self.assertIn("PROFILE\t%s\ton" % OPTION, await ann.req("PROFILE"), "after signing out and in")
        bob = await self.player("bob", rig)
        self.assertEqual(who_names(await bob.req("WHO")), ["bob"])
        rig.srv.store.db.close()
        rig2 = await self.server(path)
        ann2, bob2 = await self.player("ann", rig2), await self.player("bob", rig2)
        self.assertIn("PROFILE\t%s\ton" % OPTION, await ann2.req("PROFILE"), "after a restart")
        self.assertEqual(who_names(await bob2.req("WHO")), ["bob"])

    async def test_a_deleted_account_loses_it(self):
        ann = await self.player("ann")
        await self.hide(ann)
        self.assertIn("ann", self.srv.store.choosers(APPEAR_OFFLINE))
        self.srv.accounts.delete("ann")
        self.assertNotIn("ann", self.srv.store.choosers(APPEAR_OFFLINE))
        ann = await self.player("ann")
        self.assertIn("PROFILE\t%s\toff" % OPTION, await ann.req("PROFILE"), "a new account starts as everyone does")

    async def test_a_suspended_account_follows_the_usual_rules(self):
        ann, bob = await self.player("ann"), await self.player("bob")
        await self.hide(ann)
        self.srv.accounts.suspend("ann")
        self.assertNotIn("ann", who_names(await bob.req("WHO")))
        self.assertIn("ann", self.srv.store.choosers(APPEAR_OFFLINE), "the choice is kept for when they return")


class Who(Base):
    async def test_a_hidden_player_is_in_no_list_or_count_other_players_get(self):
        ann, bob, cy = await self.player("ann"), await self.player("bob"), await self.player("cy")
        self.assertEqual(sorted(who_names(await bob.req("WHO"))), ["ann", "bob", "cy"])
        await self.hide(ann)
        for p in (bob, cy):
            out = await p.req("WHO")
            self.assertEqual(sorted(who_names(out)), ["bob", "cy"])
            self.assertNotIn("ann", " ".join(out))
            self.assertEqual(await p.req("WHO", "count=1"), ["OK\t2"])
            self.assertEqual(who_names(await p.req("WHO", "prefix=an")), [])
        self.assertEqual(await bob.req("WHO", "prefix=an", "count=1"), ["OK\t0"])

    async def test_they_see_themselves_marked(self):
        ann, bob = await self.player("ann"), await self.player("bob")
        await self.hide(ann)
        out = await ann.req("WHO")
        rows = [l.split("\t") for l in out if l.startswith("PLAYER")]
        self.assertEqual(sorted(r[1] for r in rows), ["ann", "bob"])
        self.assertEqual([r[1] for r in rows if "hidden" in r], ["ann"], "only their own row says hidden")
        self.assertEqual(await ann.req("WHO", "count=1"), ["OK\t2"])
        self.assertEqual(who_names(await ann.req("WHO", "prefix=an")), ["ann"])
        self.assertNotIn("hidden", " ".join(await bob.req("WHO")), "bob is not told who hides")

    async def test_the_shared_parsers_leave_the_hidden_row_out_of_lists_that_players_share(self):
        ann, bob = await self.player("ann"), await self.player("bob")
        await self.hide(ann)
        mine = await ann.req("WHO")
        self.assertEqual(replies.parse_players(mine), [("bob", False)])
        self.assertEqual(replies.parse_hidden(mine), "ann")
        self.assertIsNone(replies.parse_hidden(await bob.req("WHO")))

    async def test_turning_it_off_puts_them_back(self):
        ann, bob = await self.player("ann"), await self.player("bob")
        await self.hide(ann)
        self.assertEqual(who_names(await bob.req("WHO")), ["bob"])
        await self.show(ann)
        self.assertEqual(sorted(who_names(await bob.req("WHO"))), ["ann", "bob"])
        self.assertNotIn("hidden", " ".join(await ann.req("WHO")))

    async def test_turning_it_on_counts_as_activity_so_turning_it_off_brings_back_an_idle_player(self):
        ann, bob = await self.player("ann"), await self.player("bob")
        await self.hide(ann)
        self.srv.players["ann"].active -= 2 * 3600       # idle for two hours: offline for everyone
        self.assertEqual(who_names(await ann.req("WHO")), ["bob"])
        await self.show(ann)
        self.assertEqual(sorted(who_names(await bob.req("WHO"))), ["ann", "bob"])

    async def test_the_bot_is_not_affected(self):
        bo, bob = await self.player("bo"), await self.player("bob")
        self.srv.players["bo"].bot = True
        self.assertIn("bo", who_names(await bob.req("WHO")))

    async def test_who_in_the_chat_commands(self):
        ann, bob = await self.player("ann"), await self.player("bob")
        await self.hide(ann)
        say = lambda out: [l[5:] for l in out if l.startswith("INFO")]      # noqa: E731
        self.assertEqual(say(await bob.req("COMMAND", "/who")), ["Online: bob."])
        self.assertTrue(say(await bob.req("COMMAND", "/who ann"))[0].startswith("ann: not online"))
        self.assertEqual(say(await ann.req("COMMAND", "/who")), ["Online: bob, ann (other players see you as offline)."])
        self.assertTrue(say(await ann.req("COMMAND", "/who ann"))[0].startswith(
            "ann: online, and other players see you as offline"))


class Invitations(Base):
    async def table(self, owner, seats=3):
        out = await owner.req("NEW", "dotsandboxes", "standard", "players=%d" % seats, "vis=private")
        tid = out[-1].split("\t")[1]
        self.assertEqual((await owner.req("JOIN", tid))[-1][:2], "OK")
        return tid

    async def test_an_invitation_to_a_hidden_player_gets_the_reply_an_offline_player_gets(self):
        ann, bob, cy = await self.player("ann"), await self.player("bob"), await self.player("cy")
        tid = await self.table(ann, 4)
        self.assertEqual(await ann.req("INVITE", tid, "bob"), ["OK"], "online")
        await self.hide(bob)
        self.assertEqual(await ann.req("INVITE", tid, "bob"), ["OK\toffline"], "hidden")
        await cy.req("SIGNOUT")
        self.assertEqual(await ann.req("INVITE", tid, "cy"), ["OK\toffline"], "signed out")

    async def test_the_hidden_player_still_gets_the_invitation(self):
        ann, bob = await self.player("ann"), await self.player("bob")
        await self.hide(bob)
        tid = await self.table(ann)
        await ann.req("INVITE", tid, "bob")
        got = [l for l in await bob.req("INVITATIONS") if l.startswith("INVITATION")]
        self.assertEqual([l.split("\t")[1] for l in got], [tid])

    async def test_a_hidden_player_who_sits_at_a_table_is_seen_there(self):
        ann, bob = await self.player("ann"), await self.player("bob")
        await self.hide(bob)
        out = await ann.req("NEW", "reversi", "standard")
        tid = out[-1].split("\t")[1]
        await ann.req("JOIN", tid)
        self.assertEqual((await bob.req("JOIN", tid))[-1][:2], "OK")
        rows = [l.split("\t") for l in await ann.req("LIST") if l.startswith("TABLE")]
        self.assertIn("bob", ",".join(",".join(r) for r in rows), "a seated player is part of the table")

    async def test_a_declined_invitation_does_not_give_away_that_they_are_signed_in(self):
        """invites.known turns an invitation down after a few seconds, but only while the player is online. For
        a player who appears offline it waits, as it does for one who is offline."""
        saved = Limits.ignore_decline_secs
        Limits.ignore_decline_secs = (0, 0)
        self.addCleanup(setattr, Limits, "ignore_decline_secs", saved)
        ann, bob = await self.player("ann"), await self.player("bob")
        await bob.req("PROFILE", "SET", "invites.known", "on")
        await self.hide(bob)
        tid = await self.table(ann)
        await ann.req("INVITE", tid, "bob")
        await self.srv.sweep()
        self.assertIn("bob", self.srv.tables[tid].invites, "no decline while they appear offline")
        await self.show(bob)
        await self.srv.sweep()
        self.assertNotIn("bob", self.srv.tables[tid].invites, "declined once they are seen online")


class WhatTheyCanDo(Base):
    async def test_they_can_start_join_chat_and_play(self):
        ann, bob = await self.player("ann"), await self.player("bob")
        await self.hide(ann)
        out = await ann.req("NEW", "reversi", "standard")
        self.assertEqual(last(out)[0], "OK", out)
        tid = last(out)[1]
        self.assertEqual((await ann.req("JOIN", tid))[-1][:2], "OK")
        self.assertEqual((await bob.req("JOIN", tid))[-1][:2], "OK")
        self.assertEqual(self.srv.tables[tid].status, "playing")
        self.assertEqual(await ann.req("CHAT", tid, "hello"), ["OK"])
        self.assertEqual(last(await ann.play(tid, "d3"))[0], "OK")
        board = await ann.board(tid)
        self.assertTrue(board)
        self.assertEqual(last(await bob.play(tid, "c3"))[0], "OK")
        for request in (("LIST", "mine"), ("GAMES",), ("TOP",), ("INVITATIONS",), ("PROFILE",)):
            self.assertEqual(last(await ann.req(*request))[0], "OK", request)
        self.assertEqual(sorted(who_names(await ann.req("WHO"))), ["ann", "bob"], "they see themselves")

    async def test_other_players_still_see_them_in_their_profile_and_at_their_tables(self):
        ann, bob = await self.player("ann"), await self.player("bob")
        await self.hide(ann)
        self.assertIn("PROFILE\tNAME\tann", await bob.req("PROFILE", "ann"), "a profile is not presence")

    async def test_they_still_sign_in_and_are_signed_in_for_the_server(self):
        ann = await self.player("ann")
        await self.hide(ann)
        p = self.srv.players["ann"]
        self.assertTrue(self.srv.online(p), "the server counts them as online")
        self.assertFalse(self.srv.shown_online(p), "other players do not")
        self.assertTrue(self.srv.signed_in(p))


class Operations(Base):
    """Anything that decides whether anyone is on for the server's own work counts a hidden player."""

    async def test_the_deployers_quiet_check_counts_them(self):
        d = tempfile.mkdtemp(prefix="pnquiet")
        self.addCleanup(shutil.rmtree, d, True)
        path = os.path.join(d, "parlord.db")
        rig = await self.server(path)

        def seen():
            db = sqlite3.connect("file:%s?mode=ro" % path, uri=True)
            try:
                return db.execute(QUIET_QUERY).fetchone()[0]
            finally:
                db.close()
        self.assertEqual(seen(), 0, "nobody has signed in")
        ann = await self.player("ann", rig)
        await self.hide(ann)
        self.assertEqual(seen(), 1, "ann appears offline and still keeps a restart waiting")
        await ann.req("SIGNOUT")
        self.assertEqual(seen(), 1, "and for the 15 minutes after, as for any player")
        rig.srv.store.db.execute("update players set last_seen = last_seen - 1000")
        self.assertEqual(seen(), 0)

    async def test_the_server_counts_them_as_online_for_operations(self):
        ann, bob = await self.player("ann"), await self.player("bob")
        await self.hide(ann)
        admin = Admin(self.srv)
        status = admin.op_status(None, {})
        self.assertEqual(status["online"], 2)
        self.assertEqual(status["hidden"], 1)
        rows = {a["name"]: a for a in admin.op_accounts(None, {})["accounts"]}
        self.assertTrue(rows["ann"]["online"])
        self.assertTrue(rows["ann"]["hidden"], "the admin screens mark them")
        self.assertTrue(rows["bob"]["online"])
        self.assertFalse(rows["bob"]["hidden"])

    async def test_the_analytics_sample_counts_them(self):
        ann, bob = await self.player("ann"), await self.player("bob")
        await self.hide(ann)
        seen = []
        self.srv.analytics.report = lambda name, **props: seen.append((name, props))
        self.srv.presence()
        self.assertEqual(seen[0][0], "presence")
        self.assertEqual(seen[0][1]["players"], 2)

    async def test_the_limit_on_players_signed_in_counts_them(self):
        ann = await self.player("ann")
        await self.hide(ann)
        self.srv.settings["players.online_max"] = "1"
        out = await self.srv.dispatch(Session(Writer()), "SIGNIN\tbob")
        self.assertEqual(out[-1].split("\t")[:2], ["ERROR", "BUSY"], "ann fills the one place")

    async def test_the_mail_about_an_invitation_goes_by_the_servers_own_view_of_who_is_on(self):
        """A hidden player who is signed in would see the invitation live, so no mail goes. Once they sign out,
        the mail goes, as for any player."""
        self.srv.settings["invites.mail"] = "on"
        ann, bob = await self.player("ann"), await self.player("bob")
        self.srv.players["bob"].email = "bob@example.org"
        await self.hide(bob)
        out = await ann.req("NEW", "reversi", "standard", "vis=private")
        tid = last(out)[1]
        await ann.req("JOIN", tid)
        await ann.req("INVITE", tid, "bob")
        t, inv = self.srv.tables[tid], self.srv.tables[tid].invites["bob"]
        self.assertIsNone(self.srv.invite_mail_due(t, "bob", inv, time.time()))
        await bob.req("SIGNOUT")
        self.assertIsNotNone(self.srv.invite_mail_due(t, "bob", inv, time.time()))


class Extensions(unittest.IsolatedAsyncioTestCase):
    """What the server extensions build from WHO."""

    async def asyncSetUp(self):
        self.rig = await Rig().start()
        self.ann, self.bob = await self.rig.player("ann"), await self.rig.player("bob")

    async def asyncTearDown(self):
        await self.rig.stop()

    def via(self, player):
        async def core_req(*fields):
            out = await player.req(*fields)
            return out[:-1], out[-1]
        return types.SimpleNamespace(core_req=core_req, hidden=False)

    async def test_the_fibs_notices_follow_who(self):
        """Another player gets "logs in" when the player appears again, and nothing while they are hidden."""
        notes = []
        hub = fibs.Hub()
        hub.sessions = {"bob": types.SimpleNamespace(name="bob", presence=lambda new, gone: new + gone and
                                                     notes.append((new, gone)))}
        await hub.who(self.via(self.bob))
        hub.sync_presence(silent=True)
        await self.ann.req("PROFILE", "SET", OPTION, "on")
        await hub.who(self.via(self.bob))
        hub.sync_presence()
        self.assertEqual(notes, [([], ["ann"])], "ann leaves, as a player who signs out does")
        notes.clear()
        await hub.who(self.via(self.ann))       # a poll through the hidden player's own connection
        hub.sync_presence()
        self.assertEqual(notes, [], "their own row never reaches the list the others share")
        self.assertNotIn("ann", hub.everyone())
        await self.ann.req("PROFILE", "SET", OPTION, "off")
        await hub.who(self.via(self.bob))
        hub.sync_presence()
        self.assertEqual(notes, [(["ann"], [])], "the normal arrival notice, once")
        await hub.who(self.via(self.bob))
        hub.sync_presence()
        self.assertEqual(len(notes), 1)

    async def test_doom_lists_and_the_room(self):
        hub = doom.Hub()
        ann = types.SimpleNamespace(name="ann", here=None, hidden=False)
        bob = types.SimpleNamespace(name="bob", here=None, hidden=False)
        hub.sessions = {"ann": ann, "bob": bob}
        await self.ann.req("PROFILE", "SET", OPTION, "on")
        via = self.via(self.ann)
        await hub.who(via)
        self.assertTrue(via.hidden, "the poll through ann's own connection tells the session")
        ann.hidden = True
        self.assertNotIn("ann", hub.everyone())
        self.assertEqual(hub.near(bob, listing=True), [], "the room's list leaves ann out")
        self.assertEqual(hub.near(bob), [ann], "what they say still reaches the room")
        ann.here = bob.here = "7"
        self.assertEqual(hub.near(bob, listing=True), [ann], "at a board they are a player at the table")

    async def test_the_telnet_line_and_the_lobby(self):
        await self.ann.req("PROFILE", "SET", OPTION, "on")

        async def req(player):
            async def run(*fields):
                out = await player.req(*fields)
                return out[:-1], out[-1]
            return types.SimpleNamespace(req=run)
        bob_says = await telnet.Session.who_text(types.SimpleNamespace(core=await req(self.bob)))
        self.assertEqual(bob_says, "bob is online now.")
        ann_says = await telnet.Session.who_text(types.SimpleNamespace(core=await req(self.ann)))
        self.assertEqual(ann_says, "bob and ann (hidden) are online now.")
        data = await self.ann.req("WHO")
        page = web.lobby_page("ann", lambda p, **q: p, [], [], online=replies.parse_players(data),
                              hidden=replies.parse_hidden(data))
        text = page if isinstance(page, str) else page[-1].decode("latin-1") if isinstance(page, tuple) else str(page)
        self.assertIn("ann", text)
        self.assertIn("hidden: other players see you as offline", text)


class WebPages(Stack):
    """The web extension on a real stack: the profile settings page and the lobby's Online now line."""

    def test_the_setting_the_lobby_and_turning_it_off(self):
        ann, bob = Browser(self.web_port), Browser(self.web_port)
        ann.login("ann", "ann-Pass-word")
        bob.login("bob", "bob-Pass-word")
        self.assertIn(">ann</a>", bob.get("/lobby.htm")[3].split("Online now:")[1].split("</p>")[0])
        keep = ann.keep()
        page = ann.get("/profile.htm?" + keep)[3]
        self.assertRegex(page, r'<input type="checkbox" name="ao" value="1"')
        self.assertIn("Appear offline", page)
        self.assertNotRegex(page, r'name="ao" value="1" checked')
        self.assertIn("Saved.", ann.get("/profile.htm?save=1&m=&ao=1&" + keep)[3])
        self.assertRegex(ann.get("/profile.htm?" + keep)[3], r'name="ao" value="1" checked')
        theirs = bob.get("/lobby.htm")[3]
        self.assertNotIn(">ann</a>", theirs, "bob no longer sees ann online")
        self.assertNotIn("Appear offline", theirs)
        own = ann.get("/lobby.htm")[3]
        self.assertIn("hidden: other players see you as offline", own)
        self.assertIn(">ann</a> (hidden", own)
        self.assertIn("Saved.", ann.get("/profile.htm?save=1&m=&" + keep)[3], "the box left clear turns it off")
        self.assertIn(">ann</a>", bob.get("/lobby.htm")[3].split("Online now:")[1].split("</p>")[0])


class Docs(unittest.TestCase):
    def read(self, name):
        with open(os.path.join(ROOT, "docs", name)) as f:
            return f.read()

    def test_the_docs_name_the_option(self):
        for name in ("accounts.md", "pnp.md", "protocol.md", "modern-client.md"):
            self.assertIn(OPTION, self.read(name), name)
        self.assertIn("/privacy appear offline", self.read("chat-commands.md"))

    def test_the_usage_line_fits_a_console(self):
        from parlord.commands import PRIVACY_USAGES
        line = "Type /privacy to see them, " + ", ".join(PRIVACY_USAGES.values())
        self.assertTrue(all(len(l) <= TEXTLINE - 6 for l in wrap([line], TEXTLINE - 6)))


if __name__ == "__main__":
    unittest.main()
