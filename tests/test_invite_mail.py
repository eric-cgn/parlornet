"""Mail for table invitations (docs/accounts.md, Invitation mail): the server setting that is off unless an
operator turns it on, the player's own option that is on until the player turns it off, every condition for
a mail, each cap, the share of the day's budget that invitation mail may use, the fixed text, the sweep that
sends it, the deletion of the option with the account, /privacy and the web's profile settings page.

    python3 -m unittest discover -s tests -p "test_invite_mail.py"
"""
import os
import shutil
import sys
import tempfile
import time
import types
import unittest
from unittest import mock

from test_adapters import Browser, Stack
from rig import ROOT, Rig
from test_join_clients import RigCase, tab
from test_site import check

sys.path.insert(0, ROOT)
from parlord import admin as PA, auth, invitemail  # noqa: E402
from parlord.core import Limits, Server  # noqa: E402
from speed import pending  # noqa: E402

SERVER = "games.example.org"
WEB = "https://games.example.org/"
SUBJECT = "ParlorNet: ann invited you to play Dots and Boxes"
WITH_WEB = (
    "ann invited you to a game of Dots and Boxes on the ParlorNet server games.example.org.\n"
    "\n"
    "To answer the invitation, sign in at https://games.example.org/. It stays open for up to an hour.\n"
    "\n"
    "To stop these mails, open the profile settings page at https://games.example.org/profile.htm and clear "
    "the box about email, or type /privacy mail off at a console.\n")
NO_WEB = (
    "ann invited you to a game of Dots and Boxes on the ParlorNet server games.example.org.\n"
    "\n"
    "To answer the invitation, sign in to the server. It stays open for up to an hour.\n"
    "\n"
    "To stop these mails, type /privacy mail off at a console, or clear the box about email on the profile "
    "settings page of the server's web site.\n")
OPTIONS = ("invites.known", "stats.hidden", "appear.offline", "mail.invites")
BASE_OPTIONS = [tab("PROFILE", "invites.known", "off"), tab("PROFILE", "stats.hidden", "off"),
                tab("PROFILE", "appear.offline", "off")]


def inf(out):
    return [l.split("\t", 1)[1] for l in out if l.startswith("INFO\t")]


def options(lines):
    """The lines of a profile that show the privacy options."""
    return [l for l in lines if l.split("\t")[1] in OPTIONS]


def invitations(lines):
    return [l for l in lines if l.startswith("INVITATION\t")]


class Base(RigCase):
    """The core in-process (sign-in none), with invitation mail on and the mailer replaced by a recorder.
    self.mail lists what the mailer was asked to send, as (to, subject, body)."""

    mail_on = True

    async def asyncSetUp(self):
        self.mail, self.mail_ok = [], True
        self.rigs = []
        patch = mock.patch.object(auth.Mailer, "send", autospec=True, side_effect=self.send)
        patch.start()
        self.addCleanup(patch.stop)
        env = mock.patch.dict(os.environ)
        env.start()
        self.addCleanup(env.stop)
        for key in list(os.environ):
            if key.startswith("PARLOR_"):
                del os.environ[key]
        self.rig = await self.start()
        self.srv = self.rig.srv
        if self.mail_on:
            self.srv.settings["invites.mail"] = "on"
        self.saved_wait = Limits.ignore_decline_secs
        Limits.ignore_decline_secs = (0, 0)

    async def asyncTearDown(self):
        Limits.ignore_decline_secs = self.saved_wait
        await super().asyncTearDown()

    async def start(self, db=None):
        """A core in this process that calls itself SERVER, with its state loaded."""
        rig = Rig(db=db or self.db)
        rig.srv = Server(os.path.join(ROOT, "plugins"), SERVER, db or self.db, "none")
        await rig.start()
        self.rigs.append(rig)
        return rig

    def send(self, mailer, to, subject, body):
        self.mail.append((to, subject, body))
        mailer.error, mailer.permanent = ("" if self.mail_ok else "the relay is down"), False
        return self.mail_ok

    async def player(self, name, email="", rig=None):
        """A signed-in player. email: the address on the account ("" for none)."""
        p = await super().player(name, rig=rig)
        (rig or self.rig).srv.players[name.lower()].email = email or ""
        return p

    async def away(self, p):
        """The player signs out: they are offline."""
        await p.ok("SIGNOUT")

    async def table(self, owner, seats=3):
        """A private open table that owner sits at -> its id."""
        tid = await super().table(owner, "dotsandboxes", "standard", "players=%d" % seats, "vis=private")
        await owner.ok("JOIN", tid)
        return tid

    async def invite(self, owner, tid, who):
        out = await owner.req("INVITE", tid, who)
        self.assertIn(out[-1], ("OK", "OK\toffline"), out)
        return out[-1].replace("\t", " ")

    def invite_log(self, **kw):
        return self.srv.store.email_count(0, kind="invite", **kw)[0]

    def age_the_log(self, secs):
        """Everything in the mail log happened this much earlier."""
        self.srv.store.db.execute("UPDATE email_log SET at = at - ?", (secs,))

    async def sent_after_sweep(self):
        await self.srv.sweep()
        return list(self.mail)


class Trio(Base):
    """ann invites bob, who is offline and has an address."""

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.ann = await self.player("ann")
        self.bob = await self.player("bob", "bob@example.org")
        await self.away(self.bob)
        self.tid = await self.table(self.ann)


class Setting(Base):
    mail_on = False

    async def test_the_server_does_not_mail_unless_the_operator_turns_it_on(self):
        self.assertFalse(self.srv.invites_mail_on())
        ann, bob = await self.player("ann"), await self.player("bob", "bob@example.org")
        await self.away(bob)
        tid = await self.table(ann)
        self.assertEqual(await self.invite(ann, tid, "bob"), "OK offline")
        self.assertEqual(await self.sent_after_sweep(), [])
        self.assertEqual(self.invite_log(), 0)

    async def test_the_setting_comes_from_the_settings_then_the_environment(self):
        os.environ["PARLOR_INVITES_MAIL"] = "on"
        self.assertTrue(self.srv.invites_mail_on(), "the environment")
        self.srv.settings["invites.mail"] = "off"
        self.assertFalse(self.srv.invites_mail_on(), "the settings win over the environment")
        self.srv.settings["invites.mail"] = "on"
        os.environ["PARLOR_INVITES_MAIL"] = "off"
        self.assertTrue(self.srv.invites_mail_on())
        self.assertEqual(invitemail.env_name("invites.mail_per_day"), "PARLOR_INVITES_MAIL_PER_DAY")

    async def test_the_caps_have_their_defaults_and_their_settings(self):
        self.assertEqual((invitemail.per_day(self.srv.settings), invitemail.total_per_day(self.srv.settings)), (3, 30))
        self.assertEqual(auth.EMAIL_LIMITS["total_per_day"][0], 100)
        self.srv.settings["invites.mail_per_day"] = "5"
        os.environ["PARLOR_INVITES_MAIL_TOTAL_PER_DAY"] = "12"
        self.assertEqual((invitemail.per_day(self.srv.settings), invitemail.total_per_day(self.srv.settings)), (5, 12))
        for bad in ("0", "x", "-1", "21"):
            self.srv.settings["invites.mail_per_day"] = bad
            self.assertEqual(invitemail.per_day(self.srv.settings), 3, bad)

    async def test_the_admin_menus_check_the_settings(self):
        checks = PA.SETTINGS
        self.assertEqual(checks["invites.mail"]("on"), "on")
        self.assertEqual(checks["invites.mail"](" Off "), "off")
        with self.assertRaises(ValueError):
            checks["invites.mail"]("maybe")
        self.assertEqual(checks["invites.mail_per_day"]("0"), "", "0 clears it: the default")
        self.assertEqual(checks["invites.mail_per_day"]("7"), "7")
        with self.assertRaises(ValueError):
            checks["invites.mail_per_day"]("21")
        with self.assertRaises(ValueError):
            checks["invites.mail_total_per_day"]("1001")
        self.assertEqual(checks["invites.mail_total_per_day"]("1000"), "1000")

    async def test_the_option_is_not_offered_while_the_server_does_not_mail(self):
        ann = await self.player("ann")
        self.assertEqual(options(await ann.ok("PROFILE")), BASE_OPTIONS)
        self.assertEqual((await ann.req("PROFILE", "SET", "mail.invites", "off"))[0][:12], "ERROR\tBADKEY")


class Option(Base):
    async def test_it_is_on_until_the_player_turns_it_off(self):
        ann = await self.player("ann")
        self.assertEqual(options(await ann.ok("PROFILE")), BASE_OPTIONS + [tab("PROFILE", "mail.invites", "on")])
        self.assertEqual(await ann.req("PROFILE", "SET", "mail.invites", "off"), ["OK"])
        self.assertEqual(options(await ann.ok("PROFILE")), BASE_OPTIONS + [tab("PROFILE", "mail.invites", "off")])
        self.assertEqual(self.srv.store.db.execute("SELECT key, value FROM choices").fetchall(),
                         [("mail.invites", "off")])
        self.assertEqual(await ann.req("profile", "set", "MAIL.INVITES", "on"), ["OK"])
        self.assertEqual(options(await ann.ok("PROFILE")), BASE_OPTIONS + [tab("PROFILE", "mail.invites", "on")])
        self.assertEqual(self.srv.store.db.execute("SELECT COUNT(*) FROM choices").fetchone()[0], 0,
                         "the default is not kept")

    async def test_it_is_each_players_own_and_the_default_is_written_once(self):
        ann, bob = await self.player("ann"), await self.player("bob")
        await ann.ok("PROFILE", "SET", "mail.invites", "off")
        self.assertIn(tab("PROFILE", "mail.invites", "on"), await bob.ok("PROFILE"))
        self.assertTrue(invitemail.OPTION_DEFAULT)
        with mock.patch.object(invitemail, "OPTION_DEFAULT", False):
            self.assertIn(tab("PROFILE", "mail.invites", "off"), await bob.ok("PROFILE"))

    async def test_the_choice_survives_a_restart(self):
        d = tempfile.mkdtemp(prefix="pninvmail")
        self.addCleanup(shutil.rmtree, d, True)
        path = os.path.join(d, "parlor.db")
        rig = await self.start(path)
        rig.srv.settings["invites.mail"] = "on"
        ann = await self.player("ann", rig=rig)
        await ann.ok("PROFILE", "SET", "mail.invites", "off")
        rig2 = await self.start(path)
        rig2.srv.settings["invites.mail"] = "on"
        ann2 = await self.player("ann", rig=rig2)
        self.assertIn(tab("PROFILE", "mail.invites", "off"), await ann2.ok("PROFILE"))

    async def test_deleting_the_account_deletes_the_option(self):
        ann, bob = await self.player("ann"), await self.player("bob")
        await bob.ok("PROFILE", "SET", "mail.invites", "off")
        self.assertEqual(self.srv.store.db.execute("SELECT COUNT(*) FROM choices").fetchone()[0], 1)
        await self.srv.delete_player(self.srv.players["bob"])
        self.assertEqual(self.srv.store.db.execute("SELECT COUNT(*) FROM choices").fetchone()[0], 0)
        bob2 = await self.player("bob")
        self.assertIn(tab("PROFILE", "mail.invites", "on"), await bob2.ok("PROFILE"), "a new account starts with the default")

    async def test_a_player_who_turned_it_off_gets_no_mail(self):
        ann, bob = await self.player("ann"), await self.player("bob", "bob@example.org")
        await bob.ok("PROFILE", "SET", "mail.invites", "off")
        await self.away(bob)
        tid = await self.table(ann)
        await self.invite(ann, tid, "bob")
        self.assertEqual(await self.sent_after_sweep(), [])
        await (await self.player("bob", "bob@example.org")).ok("PROFILE", "SET", "mail.invites", "on")


class Conditions(Trio):
    async def test_a_real_invitation_to_an_offline_player_is_mailed_at_the_next_sweep(self):
        self.assertEqual(await self.invite(self.ann, self.tid, "bob"), "OK offline")
        self.assertEqual(self.mail, [], "nothing goes inside INV")
        sent = await self.sent_after_sweep()
        self.assertEqual(sent, [("bob@example.org", SUBJECT, NO_WEB)])
        await self.srv.sweep()
        self.assertEqual(len(self.mail), 1, "one mail for one invitation")
        self.assertEqual(self.invite_log(), 1)
        self.assertEqual(self.invite_log(inviter="ann"), 1)

    async def test_the_sweep_is_the_only_time_it_goes(self):
        await self.invite(self.ann, self.tid, "bob")
        await self.ann.ok("INVITATIONS")
        await self.ann.ok("LIST")
        self.assertEqual(self.mail, [])
        await self.srv.sweep()
        self.assertEqual(len(self.mail), 1)

    async def test_a_withdrawn_invitation_sends_nothing(self):
        await self.invite(self.ann, self.tid, "bob")
        self.assertEqual(await self.ann.req("UNINVITE", self.tid, "bob"), ["OK"])
        self.assertEqual(await self.sent_after_sweep(), [])
        self.assertEqual(self.invite_log(), 0)

    async def test_an_invitation_the_inviter_walked_away_from_sends_nothing(self):
        await self.invite(self.ann, self.tid, "bob")
        await self.ann.ok("LEAVE", self.tid)
        self.assertEqual(await self.sent_after_sweep(), [])

    async def test_a_declined_invitation_sends_nothing(self):
        bob = await self.player("bob", "bob@example.org")
        await self.invite(self.ann, self.tid, "bob")
        self.assertEqual(await bob.req("UNINVITE", self.tid, "bob"), ["OK"])
        await self.away(bob)
        self.assertEqual(await self.sent_after_sweep(), [])

    async def test_an_invitation_turned_down_for_the_player_sends_nothing(self):
        cy = await self.player("cy", "cy@example.org")
        di = await self.player("di", "di@example.org")
        await cy.ok("IGNORE", "ADD", "ann")                     # ignored
        await di.ok("PROFILE", "SET", "invites.known", "on")    # a stranger to di
        await self.away(cy)
        await self.away(di)
        await self.invite(self.ann, self.tid, "cy")
        await self.invite(self.ann, self.tid, "di")
        self.assertEqual(self.srv.invite_refusal(self.srv.players["cy"], "ann"), "ignored")
        self.assertEqual(self.srv.invite_refusal(self.srv.players["di"], "ann"), "known")
        self.assertEqual(await self.sent_after_sweep(), [])
        t = self.srv.tables[self.tid]
        self.assertEqual([self.srv.invite_shown(t, k) for k in ("cy", "di")], [None, None], "they never see them")

    async def test_an_invitation_from_a_player_the_operator_muted_sends_nothing(self):
        self.srv.players["ann"].muted = True
        await self.invite(self.ann, self.tid, "bob")
        self.assertEqual(await self.sent_after_sweep(), [])

    async def test_a_player_who_is_signed_in_sends_nothing(self):
        bob = await self.player("bob", "bob@example.org")
        await self.invite(self.ann, self.tid, "bob")
        self.assertTrue(self.srv.online(self.srv.players["bob"]))
        self.assertEqual(await self.sent_after_sweep(), [])
        self.assertEqual(len(invitations(await bob.ok("INVITATIONS"))), 1, "they see it live")

    async def test_a_player_signed_in_but_idle_is_mailed(self):
        bob = await self.player("bob", "bob@example.org")
        self.srv.players["bob"].active -= self.srv.presence_idle() + 5
        self.assertFalse(self.srv.online(self.srv.players["bob"]))
        await self.invite(self.ann, self.tid, "bob")
        self.assertEqual(len(await self.sent_after_sweep()), 1)
        self.assertEqual(len(invitations(await bob.ok("INVITATIONS"))), 1)

    async def test_a_player_with_no_address_sends_nothing(self):
        cy = await self.player("cy")
        await self.away(cy)
        await self.invite(self.ann, self.tid, "cy")
        self.assertEqual(await self.sent_after_sweep(), [])

    async def test_a_bot_sends_nothing(self):
        bot = await self.player("robo", "bot@example.org")
        await self.away(bot)
        self.srv.players["robo"].bot = True
        await self.invite(self.ann, self.tid, "robo")
        self.assertEqual(await self.sent_after_sweep(), [])

    async def test_a_pending_or_suspended_account_sends_nothing(self):
        cy, di = await self.player("cy", "cy@example.org"), await self.player("di", "di@example.org")
        await self.away(cy)
        await self.away(di)
        self.srv.players["cy"].pending = time.time() + 3600
        self.srv.players["di"].suspended = True
        await self.invite(self.ann, self.tid, "cy")
        await self.invite(self.ann, self.tid, "di")
        self.assertEqual(await self.sent_after_sweep(), [])

    async def test_an_address_on_the_blocked_list_gets_no_mail(self):
        self.srv.store.block_email("bob@example.org", "refused by the mail server")
        await self.invite(self.ann, self.tid, "bob")
        self.assertEqual(await self.sent_after_sweep(), [])
        self.assertEqual(self.invite_log(), 0)

    async def test_no_mail_goes_while_the_operator_has_paused_sending(self):
        self.srv.settings["email.paused"] = "1"
        await self.invite(self.ann, self.tid, "bob")
        self.assertEqual(await self.sent_after_sweep(), [])

    async def test_a_renewal_is_looked_at_again_and_the_inviter_cap_holds_it(self):
        await self.invite(self.ann, self.tid, "bob")
        await self.srv.sweep()
        await self.invite(self.ann, self.tid, "bob")                # renewed: a new invitation
        await self.srv.sweep()
        self.assertEqual(len(self.mail), 1)

    async def test_invitations_from_before_a_restart_are_not_mailed(self):
        d = tempfile.mkdtemp(prefix="pninvmail")
        self.addCleanup(shutil.rmtree, d, True)
        path = os.path.join(d, "parlor.db")
        rig = await self.start(path)
        rig.srv.settings["invites.mail"] = "on"
        ann = await self.player("ann", rig=rig)
        await self.player("bob", "bob@example.org", rig=rig)
        tid = await RigCase.table(self, ann, "dotsandboxes", "standard", "players=3", "vis=private")
        await ann.ok("JOIN", tid)
        await ann.ok("INVITE", tid, "bob")
        rig2 = await self.start(path)
        srv2 = rig2.srv
        srv2.settings["invites.mail"] = "on"
        self.assertIn("bob", srv2.tables[tid].invites)
        srv2.players["bob"].email = "bob@example.org"
        await srv2.sweep()
        self.assertEqual(self.mail, [])

    async def test_an_invitation_made_while_the_server_did_not_mail_is_not_mailed_later(self):
        self.srv.settings["invites.mail"] = "off"
        await self.invite(self.ann, self.tid, "bob")
        await self.srv.sweep()
        self.srv.settings["invites.mail"] = "on"
        await self.srv.sweep()
        self.assertEqual(self.mail, [])

    async def test_a_failed_send_is_logged_without_a_name_or_address_and_the_sweep_goes_on(self):
        self.mail_ok = False
        await self.invite(self.ann, self.tid, "bob")
        with mock.patch("sys.stderr") as err:
            await self.srv.sweep()
        printed = "".join(c.args[0] for c in err.write.call_args_list)
        self.assertIn("invitation mail", printed)
        self.assertNotIn("bob", printed)
        self.assertNotIn("example.org", printed)
        self.assertEqual(self.invite_log(), 1, "the try counts, so a broken relay is not hammered")

    async def test_the_mail_logs_the_address_only_as_a_hash(self):
        await self.invite(self.ann, self.tid, "bob")
        await self.srv.sweep()
        rows = self.srv.store.db.execute("SELECT addr, name, kind, inviter, source FROM email_log").fetchall()
        self.assertEqual(len(rows), 1)
        addr, name, kind, inviter, source = rows[0]
        self.assertNotIn("bob@example.org", addr)
        self.assertEqual((name, kind, inviter, source), ("bob", "invite", "ann", ""))


class Caps(Base):
    async def players(self, *names):
        """Offline players with addresses -> {name: session}."""
        out = {}
        for n in names:
            out[n] = await self.player(n, "%s@example.org" % n)
        for s in out.values():
            await self.away(s)
        return out

    async def test_a_player_gets_one_mail_about_each_inviter_in_a_day(self):
        ann = await self.player("ann")
        await self.players("bob")
        t1, t2 = await self.table(ann), await self.table(ann)
        await self.invite(ann, t1, "bob")
        await self.srv.sweep()
        await self.invite(ann, t2, "bob")
        await self.srv.sweep()
        self.assertEqual(len(self.mail), 1)
        self.age_the_log(86400 + 5)
        await self.invite(ann, t1, "bob")
        await self.srv.sweep()
        self.assertEqual(len(self.mail), 2, "a day later it may go again")

    async def test_a_player_gets_at_most_the_daily_number_from_every_inviter_together(self):
        names = ("ann", "cy", "di", "ed")
        senders = {n: await self.player(n) for n in names}
        await self.players("bob")
        for n in names:
            await self.invite(senders[n], await self.table(senders[n]), "bob")
            await self.srv.sweep()
        self.assertEqual(len(self.mail), 3, "invites.mail_per_day is 3 by default")
        self.assertEqual(sorted(m[1].split()[1] for m in self.mail), ["ann", "cy", "di"])
        bob = await self.player("bob", "bob@example.org")
        self.assertEqual(len(invitations(await bob.ok("INVITATIONS"))), 4, "the fourth invitation still works: only the mail did not go")

    async def test_the_daily_number_is_a_setting(self):
        self.srv.settings["invites.mail_per_day"] = "1"
        ann, cy = await self.player("ann"), await self.player("cy")
        await self.players("bob")
        await self.invite(ann, await self.table(ann), "bob")
        await self.invite(cy, await self.table(cy), "bob")
        await self.srv.sweep()
        self.assertEqual(len(self.mail), 1)

    async def test_the_server_sends_at_most_the_total_for_the_day(self):
        self.srv.settings["invites.mail_total_per_day"] = "2"
        ann = await self.player("ann")
        await self.players("bob", "cy", "di")
        tid = await self.table(ann, seats=4)
        for n in ("bob", "cy", "di"):
            await self.invite(ann, tid, n)
        await self.srv.sweep()
        self.assertEqual(sorted(m[0] for m in self.mail), ["bob@example.org", "cy@example.org"])
        self.assertEqual(len(self.srv.tables[tid].invites), 3, "all three invitations stand")
        self.age_the_log(86400 + 5)
        ed = await self.player("ed")
        await self.players("fay")
        await self.invite(ed, await self.table(ed), "fay")
        await self.srv.sweep()
        self.assertEqual(len(self.mail), 3, "the next day it goes on")

    async def test_the_total_has_its_default(self):
        ann = await self.player("ann")
        names = ["p%d" % i for i in range(32)]
        with mock.patch.object(auth, "SIGNUPS_PER_SOURCE", (1000, 600)):      # one address signs up 33 players
            await self.players(*names)
        for i in range(0, 32, 3):
            tid = await self.table(ann, seats=4)
            for n in names[i:i + 3]:
                await self.invite(ann, tid, n)
            await self.srv.sweep()
            await ann.ok("LEAVE", tid)
        self.assertEqual(len(self.mail), 30)

    async def test_the_clear_budgets_time_starts_the_server_wide_counts_over(self):
        self.srv.settings["invites.mail_total_per_day"] = "1"
        ann = await self.player("ann")
        await self.players("bob", "cy")
        tid = await self.table(ann)
        await self.invite(ann, tid, "bob")
        await self.srv.sweep()
        self.age_the_log(100)
        self.srv.settings["budgets.cleared"] = "%d" % (time.time() - 50)
        await self.invite(ann, tid, "cy")
        await self.srv.sweep()
        self.assertEqual(len(self.mail), 2)

    async def test_invitation_mail_stops_first_when_the_days_mail_runs_low(self):
        """The relay allows 10 mails a day here, so invitation mail may use up to 6 of them (60%)."""
        self.srv.settings["email.limit.total_per_day"] = "10"
        st = self.srv.store
        for i in range(5):
            st.email_sent("x%d@example.org" % i, "x%d" % i, True, "signup")
        ann, cy = await self.player("ann"), await self.player("cy")
        await self.players("bob", "dee")
        await self.invite(ann, await self.table(ann), "bob")
        await self.srv.sweep()
        self.assertEqual(len(self.mail), 1, "five mails so far: the sixth may go, and it is an invitation mail")
        await self.invite(cy, await self.table(cy), "dee")
        await self.srv.sweep()
        self.assertEqual(len(self.mail), 1, "six mails of the day: invitation mail stops")
        self.assertEqual(self.invite_log(), 1)

    async def test_alerts_and_reports_count_toward_the_same_budget(self):
        self.srv.settings["email.limit.total_per_day"] = "5"            # invitation mail may use 3
        st = self.srv.store
        for kind in ("alert", "report", "recovery"):
            st.email_sent("ops@example.org", "-x-", False, kind)
        ann = await self.player("ann")
        await self.players("bob")
        await self.invite(ann, await self.table(ann), "bob")
        await self.srv.sweep()
        self.assertEqual(self.mail, [])

    async def test_sign_up_mail_is_not_held_up_by_invitation_mail(self):
        """The address and server-wide counts of sign-up mail leave invitation mail out."""
        names = ("ann", "cy", "di")
        senders = {n: await self.player(n) for n in names}
        await self.players("bob")
        for n in names:
            await self.invite(senders[n], await self.table(senders[n]), "bob")
            await self.srv.sweep()
        self.assertEqual(self.invite_log(), 3, "bob's three a day are used")
        conn = types.SimpleNamespace(source=None, mails=0)
        mail = self.srv.auth.mail
        self.assertIsNone(mail.caps(conn, "bob", "bob@example.org"), "bob's own sign-up mail is not held up")
        self.assertIsNone(mail.caps(conn, "bob", "bob@example.org", "recovery"))
        self.assertEqual(self.srv.store.email_count(time.time() - 86400, addr="bob@example.org", skip=("invite",))[0], 0)

    async def test_the_sign_up_caps_do_not_count_invitation_mail_in_their_kinds(self):
        st = self.srv.store
        st.email_sent("bob@example.org", "bob", False, "invite", inviter="ann")
        self.assertEqual(st.email_count(0, kind="signup")[0], 0)
        self.assertEqual(st.email_count(0, kind=("signup", "recovery", "admin"), name="bob")[0], 0)
        self.assertEqual(st.email_count(0, new=True)[0], 0)
        self.assertEqual(st.email_count(0, source="ann")[0], 0, "the inviter is not a client address")

    async def test_a_cap_leaves_the_invitation_itself_alone(self):
        self.srv.settings["invites.mail_total_per_day"] = "1"
        ann = await self.player("ann")
        await self.players("bob", "cy")
        tid = await self.table(ann)
        await self.invite(ann, tid, "bob")
        await self.invite(ann, tid, "cy")
        await self.srv.sweep()
        self.assertEqual(len(self.mail), 1)
        cy = await self.player("cy", "cy@example.org")
        self.assertEqual(invitations(await cy.ok("INVITATIONS"))[0].split("\t")[:2], ["INVITATION", tid])
        self.assertEqual((await cy.req("JOIN", tid))[-1][:2], "OK")


class Text(Base):
    async def test_the_text_without_a_web_address(self):
        subject, body = self.srv.auth.mail.invite_text("ann", "Dots and Boxes")
        self.assertEqual((subject, body), (SUBJECT, NO_WEB))

    async def test_the_text_with_a_web_address_has_no_port(self):
        subject, body = self.srv.auth.mail.invite_text("ann", "Dots and Boxes", WEB)
        self.assertEqual((subject, body), (SUBJECT, WITH_WEB))
        self.assertNotIn(":65", body)
        _, body = self.srv.auth.mail.invite_text("ann", "Dots and Boxes", "https://games.example.org")
        self.assertEqual(body, WITH_WEB, "an address with no closing slash reads the same")

    async def test_a_configured_web_address_goes_into_the_mail_as_it_is(self):
        self.srv.settings["web.public_url"] = WEB
        ann, bob = await self.player("ann"), await self.player("bob", "bob@example.org")
        await self.away(bob)
        await self.invite(ann, await self.table(ann), "bob")
        await self.srv.sweep()
        self.assertEqual(self.mail, [("bob@example.org", SUBJECT, WITH_WEB)])

    async def test_the_web_address_the_server_speaks_at_the_time_is_used_without_a_configured_one(self):
        subject, body = self.srv.auth.mail.invite_text("ann", "Reversi", "http://games.example.org:6500/")
        self.assertIn("sign in at http://games.example.org:6500/.", body)
        self.assertIn("http://games.example.org:6500/profile.htm", body)

    async def test_nothing_the_inviter_wrote_is_in_it(self):
        ann, bob = await self.player("ann"), await self.player("bob", "bob@example.org")
        await self.away(bob)
        tid = await self.table(ann)
        await ann.ok("CHAT", tid, "buy-cheap-watches-at-evil.example")
        await ann.ok("CHAT", tid, "click-here-for-prizes")
        await self.invite(ann, tid, "bob")
        await self.srv.sweep()
        (to, subject, body), = self.mail
        for words in ("watches", "evil.example", "prizes", "password", "Password", "key"):
            self.assertNotIn(words, subject + body)
        self.assertEqual(body, NO_WEB)

    async def test_the_fixed_text_names_the_server_the_way_other_mails_do(self):
        self.srv.accounts.server_name = "Example Parlor"
        _, body = self.srv.auth.mail.invite_text("ann", "Reversi")
        self.assertIn("on the ParlorNet server Example Parlor.", body)


class Commands(Base):
    async def test_privacy_shows_and_changes_the_mail_option(self):
        ann = await self.player("ann")
        out = inf(await ann.ok("COMMAND", "/privacy"))
        self.assertEqual(out[3], "Email: you get an email when someone invites you to a table.")
        self.assertIn("/privacy mail on or off", " ".join(out))
        out = inf(await ann.ok("COMMAND", "/privacy mail off"))
        self.assertEqual(out[3], "Email: you get no email when someone invites you to a table.")
        self.assertIn(tab("PROFILE", "mail.invites", "off"), await ann.ok("PROFILE"))
        out = inf(await ann.ok("COMMAND", "/privacy mail on"))
        self.assertEqual(out[3], "Email: you get an email when someone invites you to a table.")
        self.assertIn(tab("PROFILE", "mail.invites", "on"), await ann.ok("PROFILE"))

    async def test_a_word_it_does_not_know_changes_nothing(self):
        ann = await self.player("ann")
        for line in ("/privacy mail", "/privacy mail maybe", "/privacy mail known"):
            self.assertIn("/privacy mail on or off", " ".join(inf(await ann.ok("COMMAND", line))), line)
        self.assertIn(tab("PROFILE", "mail.invites", "on"), await ann.ok("PROFILE"))

    async def test_the_mail_option_is_not_there_while_the_server_does_not_mail(self):
        self.srv.settings["invites.mail"] = "off"
        ann = await self.player("ann")
        out = inf(await ann.ok("COMMAND", "/privacy"))
        self.assertEqual([l for l in out if l.startswith(("Invitations", "Statistics"))], out[:2])
        self.assertNotIn("Email", " ".join(out))
        self.assertNotIn("mail", " ".join(inf(await ann.ok("COMMAND", "/privacy mail off"))))
        self.assertEqual(options(await ann.ok("PROFILE")), BASE_OPTIONS)

    async def test_it_is_in_the_docs(self):
        for name, words in (("accounts.md", ("Invitation mail", "invites.mail", "invites.mail_per_day",
                                             "invites.mail_total_per_day", "email.limit.total_per_day",
                                             "PARLOR_INVITES_MAIL", "mail.invites", "ParlorNet: NAME invited you",
                                             "What this server records", "`invite`")),
                            ("protocol.md", ("mail.invites",)), ("chat-commands.md", ("/privacy mail off",)),
                            ("modern-client.md", ("mail.invites", "Email me when someone invites me to a table")),
                            ("site.md", ("Email me when someone invites me to a table",)),
                            ("alerts.md", ("Invitation mail",))):
            text = open(os.path.join(ROOT, "docs", name)).read()
            for w in words:
                self.assertIn(w, text, "%s: %s" % (name, w))


class WebSettings(Stack):
    """The web's profile settings page, on a server that mails invitations."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        settings = os.path.join(cls.tmp.name, "settings")
        with open(settings, "w") as f:
            f.write("invites.mail=on\n")
        cls.core_extra = ("--settings-file", settings)
        super().setUpClass()
        cls.cy = Browser(cls.web_port)
        cls.cy.login("cy", "cy-Pass-word")

    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        cls.tmp.cleanup()

    def test_the_checkbox_is_there_and_checked_until_the_player_clears_it(self):
        st, _, _, page = self.cy.act("/profile.htm")
        self.assertEqual(st, 200)
        self.assertEqual(check(page).problems, [])
        self.assertIn('<input type="checkbox" name="mi" value="1" checked id="mi" title="Email me when someone '
                      'invites me to a table">', page)
        self.assertIn('<label for="mi">', page)
        text = " ".join(page.replace("<", " <").split())
        self.assertIn("Email me when someone invites me to a table", text)
        self.assertIn("holds nothing they typed", text)
        self.assertNotIn('name="ik" value="1" checked', page, "the privacy options are still off")

    def test_saving_without_the_box_turns_it_off_and_with_it_turns_it_on(self):
        self.assertIn("Saved.", self.cy.act("/profile.htm?save=1&m=")[3])
        self.assertNotIn('name="mi" value="1" checked', self.cy.act("/profile.htm")[3])
        self.assertIn("Saved.", self.cy.act("/profile.htm?save=1&m=&mi=1")[3])
        self.assertIn('name="mi" value="1" checked', self.cy.act("/profile.htm")[3])


if __name__ == "__main__":
    unittest.main()
