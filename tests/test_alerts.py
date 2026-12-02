"""Admin alerts (docs/alerts.md, parlord/alerts.py): who gets them and the settings (the admin menus, the
settings file, the environment), every event, the mail at once with its hour for each problem and its daily cap,
the daily summary and its sections, the test alert and the admin socket's two requests. The mail goes to a
recorder in place of the mailer, and the clock is the test's own.

    python3 -m unittest discover -s tests -p "test_alerts.py"
"""
import asyncio
import json
import os
import re
import sys
import tempfile
import time
import unittest
from unittest import mock

from test_allowance import NOV_30, GATEWAY, header
from test_core import ROOT
from wireclient import Client

import test_plugins

sys.path.insert(0, ROOT)
from parlord import admin as PA, alerts as AL, allowance, auth, core, wire  # noqa: E402
from parlord.core import Server, Session  # noqa: E402

HOUR = 3600
TERMS_PAGE = "<title>Terms and privacy</title>\n<p>The terms.</p>\n"
ASK_PASSWORD = wire.join("ASK", "password", "Password from the email", "secret")


def server(signin, signup=None, db=":memory:"):
    srv = Server(os.path.join(ROOT, "plugins"), "test", db, signin, None, signup)
    srv.settings["email.transport"] = "log"
    return srv


def public_conn(source=None):
    return Session(None, source=source)


async def say(srv, conn, *fields):
    """The final line of the reply to a request."""
    return (await srv.dispatch(conn, wire.join(*fields)))[-1]


def mail_password(srv):
    """The temporary password in the last mail."""
    return re.search(r"Password:\s+(\S+)", srv.auth.mailer.last["body"]).group(1)


async def reach_password(srv, name, addr, source=None):
    """REGISTER name, then the address: (connection, the reply's lines)."""
    s = public_conn(source)
    out = await srv.dispatch(s, wire.join("REGISTER", name))
    if not out[-1].startswith("ASK\temail"):
        return s, out
    return s, await srv.dispatch(s, wire.join("ANSWER", "email", addr))


async def email_signup(srv, name, addr):
    """REGISTER name and an address: the pending account and its mailed temporary password. Returns (connection,
    password)."""
    s, out = await reach_password(srv, name, addr)
    assert out[-1] == ASK_PASSWORD, out
    return s, mail_password(srv)


async def first_sign_in(srv, s, pw, new="Fresh-start9"):
    """At the question for the password: the temporary one, then a password of the player's own."""
    await say(srv, s, "ANSWER", "password", pw)
    await say(srv, s, "ANSWER", "password", new)
    return await say(srv, s, "ANSWER", "confirm", new)


def admin(srv):
    adm, conn = PA.Admin(srv), PA.AdminConn()
    conn.state = "admin"
    return adm, conn


def shift_log(srv, secs=61):
    srv.store.db.execute("UPDATE email_log SET at = at - ?", (secs,))   # past the minute between mails


class Clock:
    def __init__(self, at):
        self.at = at

    def __call__(self):
        return self.at


class Base(unittest.IsolatedAsyncioTestCase):
    """A server whose alerts go to ops@example.org, on a clock of its own that starts now (the mail log keeps
    real times). self.mail lists what went out as (to, subject, body): the alerts and the sign-up mail."""

    ALERTS_TO = "ops@example.org"

    def make(self, *args):
        self.srv = server(*(args or ("password", "email")))
        self.srv.default_terms = TERMS_PAGE      # a terms page is set up, so the summary has no Setup section
        self.srv.accounts.terms = lambda: (False, "", "", None)     # and sign-up does not ask about it (tests/test_agreement.py)
        self.clock = Clock(time.time())
        self.al = self.srv.alerts
        self.al.clock = self.clock
        if self.ALERTS_TO:
            self.srv.settings["alerts.to"] = self.ALERTS_TO
        return self.srv

    async def asyncSetUp(self):
        self.mail, self.mail_ok = [], True
        patch = mock.patch.object(auth.Mailer, "send", autospec=True, side_effect=self.send)
        patch.start()
        self.addCleanup(patch.stop)
        self.make()

    def send(self, mailer, to, subject, body):
        self.mail.append((to, subject, body))
        mailer.error, mailer.permanent = ("" if self.mail_ok else "the relay is down"), False
        mailer.last = {"to": to, "subject": subject, "body": body}
        return self.mail_ok

    def alert_mail(self):
        return [m for m in self.mail if m[1].startswith("ParlorNet: ")]

    async def flush(self, secs=0):
        """The server's sweep, after secs more seconds: sends what it is time to send."""
        self.clock.at += secs
        await self.al.sweep()
        if self.al.task is not None:
            await self.al.task
            self.al.task = None

    def now_names(self):
        return [name for _, name, _, _, _, _ in self.al.queue]

    def day_names(self):
        return [name for _, name, _ in self.al.day["events"]]


class Settings(Base):
    async def test_defaults_send_nothing_without_an_address(self):
        self.make()
        del self.srv.settings["alerts.to"]
        self.assertEqual(self.al.recipients(), [])
        self.assertEqual((self.al.hour(), self.al.cap()), (8, 24))
        self.assertEqual(self.al.now_list(), set(AL.NOW_DEFAULT))
        self.assertEqual(self.al.daily_list(), set(AL.DAILY_DEFAULT))
        self.al.event("signin.wrong", "Wrong passwords came.", key="x")
        await self.flush()
        self.assertEqual(self.mail, [])
        self.assertEqual(await self.al.test(), "no address is set in alerts.to")

    async def test_every_event_is_in_a_list_and_in_the_docs(self):
        self.assertEqual(set(AL.NOW_DEFAULT) | set(AL.DAILY_DEFAULT), set(AL.EVENTS))
        self.assertEqual(set(AL.NOW_DEFAULT) & set(AL.DAILY_DEFAULT), set())
        with open(os.path.join(ROOT, "docs", "alerts.md"), encoding="utf-8") as f:
            text = f.read()
        for name in AL.EVENTS:
            self.assertIn("`%s`" % name, text)
        for key in AL.SETTINGS:
            self.assertIn("`%s`" % key, text)

    async def test_the_admin_store_then_the_settings_file_then_the_environment(self):
        self.make()
        del self.srv.settings["alerts.to"]
        env = {"PARLOR_ALERTS_TO": "env@example.org", "PARLOR_ALERTS_DAILY_HOUR": "5",
               "PARLOR_ALERTS_MAX_PER_DAY": "7", "PARLOR_ALERTS_NOW": "mail.failed",
               "PARLOR_ALERTS_DAILY": "call.ended"}
        with mock.patch.dict(os.environ, env):
            self.assertEqual(self.al.recipients(), ["env@example.org"])
            self.assertEqual((self.al.hour(), self.al.cap()), (5, 7))
            self.assertEqual((self.al.now_list(), self.al.daily_list()), ({"mail.failed"}, {"call.ended"}))
            self.srv.settings["alerts.to"] = "file@example.org"              # the settings file: in the settings
            self.assertEqual(self.al.recipients(), ["file@example.org"])
            adm, conn = admin(self.srv)                                      # the admin menus: set over it
            self.assertTrue(adm.op_set(conn, {"key": "alerts.to", "value": "menu@example.org"})["ok"])
            self.assertEqual(self.al.recipients(), ["menu@example.org"])
            self.assertEqual(self.srv.store.settings()["alerts.to"], "menu@example.org")
            self.assertTrue(adm.op_set(conn, {"key": "alerts.to", "value": ""})["ok"])      # cleared: the next one
            self.assertEqual(self.al.recipients(), ["env@example.org"])
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("PARLOR_ALERTS_TO", None)
            self.assertEqual(self.al.recipients(), [])

    async def test_the_admin_menus_check_what_they_are_given(self):
        adm, conn = admin(self.srv)
        ok = lambda k, v: adm.op_set(conn, {"key": k, "value": v})          # noqa: E731
        self.assertTrue(ok("alerts.to", "a@example.org, B@example.org")["ok"])
        self.assertEqual(self.al.recipients(), ["a@example.org", "b@example.org"])
        for bad in ("nobody", "a@example.org, nobody", ",".join("p%d@example.org" % i for i in range(6))):
            self.assertFalse(ok("alerts.to", bad)["ok"], bad)
        self.assertTrue(ok("alerts.now", "mail.failed, call.pool")["ok"])
        self.assertEqual(self.al.now_list(), {"mail.failed", "call.pool"})
        self.assertEqual(self.srv.settings["alerts.now"], "call.pool,mail.failed")
        self.assertTrue(ok("alerts.daily", "none")["ok"])
        self.assertEqual(self.al.daily_list(), set())
        self.assertIn("is not an event", ok("alerts.now", "call.pool,nope")["error"])
        self.assertTrue(ok("alerts.now", "")["ok"])                         # cleared: the default list again
        self.assertEqual(self.al.now_list(), set(AL.NOW_DEFAULT))
        self.assertTrue(ok("alerts.daily_hour", "23")["ok"])
        self.assertEqual(self.al.hour(), 23)
        self.assertTrue(ok("alerts.daily_hour", "0")["ok"])
        self.assertEqual(self.al.hour(), 0)
        for key, bad in (("alerts.daily_hour", "24"), ("alerts.daily_hour", "x"), ("alerts.max_per_day", "0"),
                         ("alerts.max_per_day", "201"), ("alerts.max_per_day", "many")):
            self.assertFalse(ok(key, bad)["ok"], (key, bad))
        self.assertTrue(ok("alerts.max_per_day", "200")["ok"])
        self.assertEqual(self.al.cap(), 200)

    async def test_a_value_that_is_not_valid_falls_back_to_the_default(self):
        self.srv.settings.update({"alerts.daily_hour": "99", "alerts.max_per_day": "-1", "alerts.now": "nope"})
        self.assertEqual((self.al.hour(), self.al.cap()), (8, 24))
        self.assertEqual(self.al.now_list(), set())             # only names that are events count

    async def test_the_two_requests_of_the_admin_socket(self):
        adm, conn = admin(self.srv)
        r = adm.op_alerts(conn, {})
        a = r["alerts"]
        self.assertEqual((a["to"], a["daily_hour"], a["max_per_day"], a["sent_day"]), (["ops@example.org"], 8, 24, 0))
        self.assertEqual(set(a["events"]), set(AL.EVENTS))
        self.assertEqual(set(a["now"]), set(AL.NOW_DEFAULT))
        r = await adm.op_test_alert(conn, {})
        self.assertEqual((r["ok"], r["to"]), (True, ["ops@example.org"]))
        self.assertEqual(self.alert_mail()[0][:2], ("ops@example.org", "ParlorNet: test alert"))
        self.assertEqual(adm.op_alerts(conn, {})["alerts"]["sent_day"], 1)
        del self.srv.settings["alerts.to"]
        r = await adm.op_test_alert(conn, {})
        self.assertEqual((r["ok"], r["error"]), (False, "not sent: no address is set in alerts.to"))


class EventsOfAccounts(Base):
    async def test_a_new_sign_up_is_confirmed_by_its_first_sign_in(self):
        s, pw = await email_signup(self.srv, "ann", "ann@example.org")
        self.assertEqual((self.day_names(), self.al.day["signups"]), ([], []))     # pending: not yet a player
        await first_sign_in(self.srv, s, pw)
        self.assertEqual(self.day_names(), ["signup.confirmed"])        # by default it waits for the summary
        self.assertEqual(self.now_names(), [])
        self.assertEqual(self.al.day["signups"], ["ann"])
        self.assertEqual(self.al.day["events"][0][2], "A new player, ann, signed up with ann@example.org.")
        self.assertNotIn(pw, json.dumps(self.al.day))
        await self.flush()
        self.assertEqual(self.alert_mail(), [])
        self.srv.settings["alerts.now"] = "signup.confirmed"
        s, pw = await email_signup(self.srv, "bea", "bea@example.org")
        await first_sign_in(self.srv, s, pw)
        await self.flush()
        (to, subject, body), = self.alert_mail()
        self.assertEqual((to, subject), ("ops@example.org", "ParlorNet: bea signed up"))
        self.assertIn("A new player, bea, signed up with bea@example.org.", body)
        self.assertNotIn(pw, body)

    async def test_a_sign_up_without_mail_counts_at_once(self):
        auth.create(self.srv.accounts, "cy", cred="x")
        self.assertEqual((self.day_names(), self.al.day["signups"]), (["signup.confirmed"], ["cy"]))
        self.assertEqual(self.al.day["events"][0][2], "A new player, cy, signed up.")

    async def test_sign_ups_at_a_limit(self):
        self.srv.settings["signup.max_pending"] = "1"
        await reach_password(self.srv, "ann", "ann@example.org")
        shift_log(self.srv)
        out = await say(self.srv, public_conn(), "REGISTER", "bob")
        self.assertIn("Too many sign-ups in progress", out)
        self.assertEqual(self.now_names(), ["signup.limit"])
        _, name, key, subject, sentence, _ = self.al.queue[0]
        self.assertEqual((name, key), ("signup.limit", "pending"))
        self.assertEqual(subject, "sign-ups refused, 1 sign-up is waiting to be confirmed")
        self.assertEqual(sentence, "Sign-ups were refused, because 1 sign-up is waiting to be confirmed and "
                         "signup.max_pending is 1.")

    async def test_the_address_cooldown(self):
        await reach_password(self.srv, "ann", "same@example.org", "203.0.113.1")
        shift_log(self.srv)
        await reach_password(self.srv, "bea", "same@example.org", "203.0.113.2")
        self.assertEqual(self.now_names(), ["signup.limit"])
        self.assertIn("same@example.org", self.al.queue[0][4])
        self.assertIn("signup.address_cooldown", self.al.queue[0][4])

    async def test_the_mail_caps(self):
        for key, setting in (("hour", "per_minute"), ("day", "per_day"), ("new", "new_per_day")):
            self.make()
            self.srv.settings["email.limit." + setting] = "1"
            await reach_password(self.srv, "ann", "ann@example.org", "203.0.113.1")
            out = await reach_password(self.srv, "bea", "bea@example.org", "203.0.113.2")
            self.assertEqual(out[1][-1][:10], "ERROR\tBUSY", out)
            self.assertEqual(self.now_names(), ["signup.limit"], setting)
            self.assertIn("email.limit.%s is 1" % setting, self.al.queue[0][4])

    async def test_the_sign_ups_of_one_address(self):
        s = public_conn("203.0.113.9")
        for i in range(auth.SIGNUPS_PER_SOURCE[0] + 1):
            await self.srv.dispatch(s, wire.join("REGISTER", "n%d" % i))
            s = public_conn("203.0.113.9")
        self.assertEqual(self.now_names(), ["signup.limit"])
        self.assertIn("203.0.113.9", self.al.queue[0][4])

    async def test_wrong_passwords_from_one_address_and_from_the_server(self):
        now = time.time()
        self.srv.accounts.misses["203.0.113.5"] = [now] * auth.SOURCE_MISSES[0]
        self.assertEqual(self.srv.accounts.miss_budget("203.0.113.5", "ann")[1], "LOCKED")
        self.assertEqual(self.now_names(), ["signin.wrong"])
        self.assertIn("203.0.113.5", self.al.queue[0][4])
        self.assertEqual(self.al.queue[0][3], "too many wrong passwords from 203.0.113.5")
        self.srv.accounts.global_misses[:] = [now] * auth.GLOBAL_MISSES[0]
        self.assertEqual(self.srv.accounts.miss_budget("203.0.113.6", "ann")[1], "BUSY")
        self.assertEqual(self.al.queue[1][3], "too many wrong passwords on the server")

    async def test_wrong_admin_passwords(self):
        adm, _ = admin(self.srv)
        for _ in range(3):
            await adm.dispatch(PA.AdminConn(), {"op": "login", "password": "guess"})
        self.assertEqual(self.now_names(), ["signin.wrong"])
        self.assertIn("Wrong admin passwords", self.al.queue[0][4])
        self.assertNotIn("guess", self.al.queue[0][4])

    async def test_a_locked_name(self):
        auth.create(self.srv.accounts, "ann", cred=auth.hash_password("Right-one-1"))
        told = []
        for i in range(5):
            self.srv.accounts.player("ann").locked_until = 0.0              # the wait is over
            s = public_conn("203.0.113.7")
            await say(self.srv, s, "SIGNIN", "ann")
            await say(self.srv, s, "ANSWER", "password", "Wrong-word-%d" % i)
            told.append(list(self.now_names()))
        self.assertEqual(self.srv.accounts.player("ann").fails, 5)
        self.assertEqual(told, [[], [], [], [], ["signin.locked"]])      # the waits of a minute are not told
        self.assertEqual(self.al.queue[0][3], "ann is locked for 15 minutes after wrong passwords")
        self.assertEqual(self.al.queue[0][4], "The player ann is locked for 15 minutes after 5 wrong passwords "
                         "from 203.0.113.7.")
        self.assertNotIn("Wrong-word", json.dumps(self.al.queue))

    async def test_an_address_on_the_blocked_list(self):
        with tempfile.NamedTemporaryFile("w", encoding="ascii", suffix=".txt", delete=False) as f:
            f.write("# bounces\nbad@example.org\nworse@example.org\n")
        path = f.name
        self.addCleanup(os.remove, path)
        self.srv.settings["email.blocked_file"] = path
        self.srv.auth.mail.read_blocked_file()
        self.assertEqual(self.now_names(), ["mail.blocked"])
        self.assertEqual(self.al.queue[0][3], "2 addresses added to the blocked list")
        self.assertIn("bad@example.org, worse@example.org", self.al.queue[0][4])

    async def test_an_address_the_mail_server_refuses(self):
        def refuse(mailer, to, subject, body):
            mailer.error, mailer.permanent = "the mail server refused the address (550)", True
            return False
        with mock.patch.object(auth.Mailer, "send", refuse):
            out = await reach_password(self.srv, "ann", "gone@example.org")
        self.assertEqual(out[1][-1][:12], "ERROR\tNOMAIL")
        self.assertEqual(self.now_names(), ["mail.blocked"])
        self.assertEqual(self.al.queue[0][3], "mail to gone@example.org was refused")

    async def test_mail_that_could_not_be_sent(self):
        self.mail_ok = False
        out = await reach_password(self.srv, "ann", "ann@example.org")
        self.assertEqual(out[1][-1][:12], "ERROR\tNOMAIL")
        self.assertEqual(self.day_names(), ["mail.failed"])
        self.assertIn("could not be sent: the relay is down", self.al.day["events"][0][2])


class EventsOfCalls(Base):
    """Dial-in calls through the public port, as tests/test_allowance.py makes them."""

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.make("none")
        self.srv.settings["dialin.gateways"] = GATEWAY
        self.cc = Clock(NOV_30 - 86400)
        self.srv.allowance.clock = self.cc
        self.al.clock = self.cc
        self.srv.settings["alerts.now"] = "none"
        self.srv.settings["alerts.daily"] = ",".join(AL.EVENTS)
        self.pub = await asyncio.start_server(self.srv.handle, "127.0.0.1", 0)
        self.held = []

    async def asyncTearDown(self):
        for c in self.held:
            c.w.close()
        self.pub.close()

    async def connect(self, first=b""):
        r, w = await asyncio.open_connection("127.0.0.1", self.pub.sockets[0].getsockname()[1])
        w.write(first + b"PARLORNET/1\r\n")
        c = Client(r, w)
        self.held.append(c)
        c.greeting = await c.line()
        return c

    async def ended(self, c):
        c.w.close()
        for _ in range(250):
            if not any(s.cls == allowance.DIALIN for s in self.srv.sessions):
                return
            await asyncio.sleep(0.02)
        self.fail("the call did not end")

    def sentences(self, name):
        return [s for _, n, s in self.al.day["events"] if n == name]

    async def test_a_call_starts_and_ends(self):
        c = await self.connect(header(prior=60))
        await c.signin("ann")
        self.cc.at += 5 * 60
        await self.ended(c)
        self.assertEqual(self.sentences("call.started"), ["A call from 5551 (V.34) came in."])
        (ended,) = self.sentences("call.ended")
        self.assertEqual(ended, "A call from 5551 (V.34) ended after 6 minutes with ann signed in.")
        self.assertEqual(self.al.day["calls"], [1, 360.0])

    async def test_a_call_with_nobody_signed_in(self):
        c = await self.connect(header())
        self.cc.at += 20
        await self.ended(c)
        self.assertEqual(self.sentences("call.ended"),
                         ["A call from 5551 (V.34) ended after less than a minute with nobody signed in."])

    async def test_a_call_with_no_caller_id_or_rate(self):
        sess = Session(None, source="192.0.2.7")
        sess.cls, sess.call = allowance.DIALIN, {"modulation": "V.90", "rate": "49333"}
        self.assertEqual(self.srv.call_words(sess), "a call from 192.0.2.7 (V.90, 49333 bps)")
        sess.call, sess.source = {}, None
        self.assertEqual(self.srv.call_words(sess), "a call with no caller ID")

    async def test_the_pool_is_used_up_when_a_call_comes(self):
        self.srv.allowance.add(allowance.DIALIN, "bob", self.cc.at - 3 * HOUR, self.cc.at - 30 * 60)
        c = await self.connect(header())
        self.assertTrue((await c.line()).startswith("ERROR\tLIMIT"))
        await self.ended(c)
        self.assertEqual(self.sentences("call.refused"),
                         ["A call from 5551 (V.34) was refused, because the dial-in pool's 150 minutes for this "
                          "month are used up."])

    async def test_a_players_month_is_used_up(self):
        self.srv.allowance.add(allowance.DIALIN, "ann", self.cc.at - 2 * HOUR, self.cc.at - HOUR)
        c = await self.connect(header())
        with mock.patch.object(allowance, "GRACE_SECS", 0.3):
            await c.signin("ann")
            self.assertTrue((await c.line()).startswith("ERROR\tLIMIT"))
        await self.ended(c)
        self.assertEqual(self.sentences("call.refused"),
                         ["A call from 5551 (V.34) was refused, because ann has used up the 60 dial-in minutes of "
                          "this month."])

    async def test_the_pool_reaches_its_marks(self):
        self.srv.settings["dialin.pool_month_mins"] = "100"
        self.srv.settings["alerts.now"] = "call.pool"
        al = self.srv.allowance
        al.add(allowance.DIALIN, "", self.cc.at - 2 * HOUR, self.cc.at - 2 * HOUR + 49 * 60)
        self.al.check_pools()
        self.assertEqual(self.now_names(), [])                          # 49 of 100 minutes
        al.add(allowance.DIALIN, "", self.cc.at - HOUR, self.cc.at - HOUR + 60)
        self.al.check_pools()
        self.assertEqual(self.now_names(), ["call.pool"])               # 50
        self.assertEqual(self.al.queue[0][3], "dial-in pool at 50% (50 of 100 minutes)")
        self.al.check_pools()
        self.assertEqual(len(self.al.queue), 1)                         # once for a mark
        al.add(allowance.DIALIN, "", self.cc.at - 50 * 60, self.cc.at - 50 * 60 + 35 * 60)
        self.al.check_pools()
        self.assertEqual(self.al.queue[1][3], "dial-in pool at 80% (85 of 100 minutes)")
        self.assertIn("80% of its minutes", self.al.queue[1][4])
        al.add(allowance.DIALIN, "", self.cc.at - 10 * 60, self.cc.at + 10 * 60)
        self.al.check_pools()
        self.assertEqual(self.al.queue[2][3], "dial-in pool at 100% (100 of 100 minutes)")
        self.assertIn("refused until the month ends", " ".join(self.al.queue[2][5]))
        self.cc.at += 40 * 86400                                        # a new month: the marks start again
        self.al.check_pools()
        self.assertEqual(len(self.al.queue), 3)

    async def test_the_pool_check_is_part_of_the_sweep(self):
        self.srv.settings["dialin.pool_month_mins"] = "10"
        self.srv.settings["alerts.now"] = "call.pool"
        self.srv.allowance.add(allowance.DIALIN, "", self.cc.at - 3600, self.cc.at - 3600 + 480)
        await self.flush()
        (to, subject, body), = self.alert_mail()
        self.assertEqual(subject, "ParlorNet: dial-in pool at 80% (8 of 10 minutes)")
        self.assertIn("At 100%, every new call is refused", body)


class Problems(Base):
    async def test_the_server_started(self):
        seen = []
        with mock.patch.object(AL.Alerts, "event", lambda al, name, *a, **k: seen.append(name)):
            task = asyncio.ensure_future(core.serve("127.0.0.1", 0, os.path.join(ROOT, "plugins"), "test"))
            for _ in range(200):
                if seen:
                    break
                await asyncio.sleep(0.05)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
        self.assertEqual(seen, ["server.started"])

    async def test_an_extension_comes_back(self):
        self.srv.settings["alerts.now"] = "extension.restarted"
        web = Session(None, frontend="web", fingerprint="f")
        first = Session(None, frontend="web", fingerprint="f")
        self.assertEqual((await self.srv.dispatch(web, wire.join("SERVICE", "WEB", 6500, "Web")))[-1], "OK")
        self.assertEqual((await self.srv.dispatch(first, wire.join("SERVICE", "WEB", 6500, "Web")))[-1], "OK")  # a second connection
        self.srv.drop_protocols(web)
        self.assertEqual(self.now_names(), [])                          # the other still declares it
        self.srv.drop_protocols(first)
        self.assertEqual(self.now_names(), [])                          # gone, not back yet
        self.clock.at += 12 * 60
        again = Session(None, frontend="web", fingerprint="f")
        await self.srv.dispatch(again, wire.join("SERVICE", "WEB", 6500, "Web"))
        self.assertEqual(self.now_names(), ["extension.restarted"])
        self.assertEqual(self.al.queue[0][3], "the server extension web started again")
        self.assertEqual(self.al.queue[0][4], "The server extension web came back after 12 minutes.")

    async def test_an_extension_that_declares_first_is_no_restart(self):
        self.srv.settings["alerts.now"] = "extension.restarted"
        await self.srv.dispatch(Session(None, frontend="play", fingerprint="f"),
                                wire.join("SERVICE", "PLAY", 6513, "Play"))
        self.assertEqual(self.now_names(), [])


class PluginFailed(test_plugins.PluginDir):
    async def test_a_plugin_host_that_hangs(self):
        srv = self.srv
        srv.settings["alerts.now"] = "plugin.failed"
        p = srv.plugins
        await p["alpha/1"].call(test_plugins.NEW)
        with self.assertRaises(test_plugins.PluginError):
            await p["hangs/1"].call(dict(test_plugins.NEW, options={"x": "1"}), timeout=0.4)
        names = [(n, k, s) for _, n, k, _, s, _ in srv.alerts.queue]
        self.assertEqual([n for n, _, _ in names], ["plugin.failed", "plugin.failed"])
        self.assertTrue(names[0][2].startswith("The plugin host, which runs "))
        self.assertIn("a new one took the call", names[0][2])
        self.assertIn("the call failed again in a new one", names[1][2])
        self.assertIn("alpha", names[0][2])


class Hours(Base):
    """Problems are mailed at once, once an hour for each, and what comes again waits."""

    def problem(self, key="a", name="signin.wrong"):
        self.al.event(name, "Wrong passwords from %s reached its limit." % key, "wrong passwords from %s" % key, key)

    async def test_the_same_problem_is_mailed_once_an_hour(self):
        self.problem()
        await self.flush()
        self.assertEqual([m[1] for m in self.alert_mail()], ["ParlorNet: wrong passwords from a"])
        self.problem()
        await self.flush(60)
        self.problem()
        await self.flush(60)
        self.assertEqual(len(self.alert_mail()), 1)                     # twice more: held
        self.assertEqual(len(self.al.day["held"]), 2)
        self.problem("b")                                               # another problem goes at once
        await self.flush(60)
        self.assertEqual(len(self.alert_mail()), 2)
        body = self.alert_mail()[1][2]
        self.assertIn("These came again since the last alert:", body)   # and carries what was held
        self.assertEqual(body.count("wrong passwords from a reached its limit."), 2)
        self.assertEqual(self.al.day["held"], [])
        self.problem()
        await self.flush(HOUR)                                          # an hour after the last one for a
        self.assertEqual(len(self.alert_mail()), 3)

    async def test_the_hour_counts_from_the_mail(self):
        self.problem()
        await self.flush()
        self.problem()
        await self.flush(HOUR - 5)
        self.assertEqual(len(self.alert_mail()), 1)
        await self.flush(10)
        self.problem()
        await self.flush(1)
        self.assertEqual(len(self.alert_mail()), 2)

    async def test_problems_that_come_together_make_one_mail(self):
        self.problem("a")
        self.problem("b")
        self.problem("c")
        self.problem("a")                                               # the same problem twice in one go
        await self.flush()
        (to, subject, body), = self.alert_mail()
        self.assertEqual(subject, "ParlorNet: wrong passwords from a, and 2 more alerts")
        for k in "abc":
            self.assertIn("Wrong passwords from %s reached its limit." % k, body)
        self.assertIn("These came again since the last alert:", body)
        self.assertEqual(body.count("wrong passwords from a reached its limit."), 1)     # the second one

    async def test_the_events_of_both_lists_go_at_once_and_one_in_neither_not_at_all(self):
        self.srv.settings["alerts.now"] = "signin.wrong"
        self.srv.settings["alerts.daily"] = "signin.wrong,signup.limit"
        self.problem()
        self.al.event("signup.limit", "Sign-ups were refused.", key="p")
        self.al.event("call.started", "A call came in.")
        self.assertEqual((self.now_names(), self.day_names()), (["signin.wrong"], ["signup.limit"]))

    async def test_an_event_moves_between_the_lists_without_a_code_change(self):
        self.srv.settings["alerts.now"] = "none"
        self.problem()
        await self.flush()
        self.assertEqual(self.alert_mail(), [])
        self.assertEqual(self.day_names(), [])                          # not in daily either: not reported
        self.srv.settings["alerts.daily"] = "signin.wrong"
        self.problem()
        self.assertEqual(self.day_names(), ["signin.wrong"])
        self.srv.settings["alerts.now"] = "signin.wrong"
        self.problem()
        await self.flush()
        self.assertEqual(len(self.alert_mail()), 1)


class Cap(Base):
    """alerts.max_per_day: counted in email_log as their own kind, and one short of it for the mail at once."""

    def problem(self, key):
        self.al.event("signin.wrong", "Wrong passwords from %s." % key, "wrong passwords from %s" % key, key)

    async def test_the_cap_holds_back_the_mail_at_once_and_leaves_a_place_for_the_summary(self):
        self.srv.settings["alerts.max_per_day"] = "3"
        for k in "abcd":
            self.problem(k)
            await self.flush(1)
        self.assertEqual(len(self.alert_mail()), 2)                     # one short of 3
        held = [s for _, _, s in self.al.day["held"]]
        self.assertEqual(held, ["Wrong passwords from c.", "Wrong passwords from d."])
        self.assertEqual(self.srv.store.email_count(time.time() - 86400, kind="alert")[0], 2)
        await self.flush(self.al.next_summary() - self.clock.at + 1)    # the summary still goes
        mail = self.alert_mail()
        self.assertEqual(len(mail), 3)
        self.assertIn("daily summary", mail[2][1])
        self.assertIn("wrong passwords from c.", mail[2][2])
        self.assertIn("Alerts held back", mail[2][2])
        self.assertEqual(self.srv.store.email_count(time.time() - 86400, kind="alert")[0], 3)
        self.problem("e")                                               # the cap is full: not even a test goes
        await self.flush(1)
        self.assertEqual(len(self.alert_mail()), 3)
        self.assertIn("alerts.max_per_day", await self.al.test())

    async def test_the_cap_counts_the_last_24_hours(self):
        self.srv.settings["alerts.max_per_day"] = "2"
        self.problem("a")
        await self.flush()
        self.problem("b")
        await self.flush(1)
        self.assertEqual(len(self.alert_mail()), 1)
        self.srv.store.db.execute("UPDATE email_log SET at = at - 86500")       # a day later
        self.clock.at += 86500
        self.problem("c")
        await self.flush(1)
        self.assertEqual(len(self.alert_mail()), 2)

    async def test_alerts_never_use_up_the_mail_for_sign_ups(self):
        self.srv.settings["alerts.max_per_day"] = "200"
        for i in range(30):
            self.problem("p%d" % i)
            await self.flush(1)
        n = len(self.alert_mail())
        self.assertGreater(n, 25)
        st = self.srv.store
        self.assertEqual(st.email_count(time.time() - 86400, kind="signup")[0], 0)
        for i in range(3):          # the sign-up caps (three a minute, server-wide) are all there
            out = await reach_password(self.srv, "u%d" % i, "u%d@example.org" % i, "203.0.113.%d" % (10 + i))
            self.assertEqual(out[1][-1], ASK_PASSWORD)
        self.assertEqual(st.email_count(time.time() - 86400, kind="signup")[0], 3)

    async def test_alert_mail_is_logged_with_no_address_or_name_of_a_player(self):
        self.problem("a")
        await self.flush()
        row = self.srv.store.db.execute("SELECT kind, name, source FROM email_log WHERE kind='alert'").fetchone()
        self.assertEqual(tuple(row), ("alert", "-alert-", ""))
        self.assertNotIn("ops@example.org", json.dumps(self.srv.store.db.execute("SELECT * FROM email_log").fetchall()))


class Summary(Base):
    def full_day(self):
        al = self.al
        self.srv.settings["alerts.now"] = "mail.blocked"
        self.srv.settings["alerts.daily"] = "signup.confirmed,call.ended,mail.failed,extension.restarted"
        self.srv.plugins["reversi/1"] = mock.Mock(info={"name": "Reversi"})
        al.signup("ann")
        al.signup("bea")
        al.seen(self.srv.accounts.player("ann", create=True))
        al.seen(self.srv.accounts.player("bea", create=True))
        al.seen(self.srv.accounts.player("ann"))                        # twice: once
        al.game("reversi/1", 0)
        al.game("reversi/1", 0)
        al.game("reversi/1", 1)
        al.game("nosuchgame/1", 0)
        al.call(600.0)
        al.call(125.0)
        self.srv.settings["dialin.pool_month_mins"] = "300"
        self.srv.allowance.add(allowance.DIALIN, "", self.clock.at - 3600, self.clock.at - 3600 + 12 * 60)
        al.event("signup.confirmed", "A new player, ann, signed up with ann@example.org.")
        al.event("call.ended", "A call from 5551 (V.34) ended after 10 minutes with ann signed in.")
        al.event("extension.restarted", "The server extension web came back after 3 minutes.", key="web")
        al.event("mail.failed", "A sign-up mail to ann@example.org could not be sent: the relay is down.")

    async def test_the_daily_summary(self):
        self.full_day()
        mail = self.srv.alerts.summary(self.clock.at)
        subject, body, summary = mail
        self.assertTrue(summary)
        self.assertRegex(subject, r"^ParlorNet: daily summary, \d+ \w+ \d{4}$")
        lines = body.splitlines()
        self.assertEqual(lines[0], "Here is the daily summary of the ParlorNet server test for the 24 hours to "
                         "%s on %s." % (AL.clock_text(self.clock.at), AL.date_text(self.clock.at)))
        for text in ("Players", "2 new players signed up: ann and bea.", "2 players signed in.",
                     "a new player, ann, signed up with ann@example.org.",
                     "Games", "Reversi had 2 tables started and 1 game finished.",
                     "nosuchgame/1 had 1 table started and 0 games finished.",
                     "Dial-in calls", "2 calls came in, for 12 minutes in all.",
                     "The dial-in pool has used 12 of its 300 minutes this month.",
                     "ended after 10 minutes with ann signed in.",
                     "Problems", "the server extension web came back after 3 minutes.",
                     "could not be sent: the relay is down."):
            self.assertIn(text, body)
        self.assertNotIn("Alerts held back", body)
        self.assertIn("alerts.to", lines[-1])
        self.assertEqual(self.al.day["signups"], [])                    # a new day began
        self.assertEqual(self.al.day["events"], [])
        self.assertEqual(self.al.day["start"], self.clock.at)

    async def test_what_the_counts_leave_out(self):
        self.srv.alerts.signup("ann")
        body = self.al.summary(self.clock.at)[1]
        self.assertIn("1 new player signed up: ann.", body)
        for title in ("Games", "Dial-in calls", "Problems", "Alerts held back"):
            self.assertNotIn(title, body)

    async def test_the_counts_are_there_whatever_the_lists_say(self):
        self.srv.settings["alerts.daily"] = "none"
        self.srv.settings["alerts.now"] = "none"
        self.full_day()
        self.srv.settings["alerts.daily"] = "none"
        body = self.al.summary(self.clock.at)[1]
        self.assertIn("2 new players signed up", body)
        self.assertIn("2 calls came in", body)

    async def test_a_quiet_day_sends_a_short_mail(self):
        subject, body, _ = self.al.summary(self.clock.at)
        self.assertTrue(subject.endswith(", a quiet day"))
        self.assertIn("Nothing happened on the ParlorNet server test", body)

    async def test_held_alerts_and_the_mail_at_once_are_in_the_summary(self):
        self.al.event("signin.wrong", "Wrong passwords from a.", key="a")
        await self.flush()
        self.al.event("signin.wrong", "Wrong passwords from a again.", key="a")
        await self.flush(60)
        body = self.al.summary(self.clock.at)[1]
        self.assertIn("wrong passwords from a.", body)                  # mailed at once, and listed
        self.assertIn("1 alert mail went out at once.", body)
        self.assertIn("Alerts held back", body)
        self.assertIn("wrong passwords from a again.", body)

    async def test_the_summary_waits_for_its_hour_and_covers_the_time_since_the_last(self):
        self.srv.settings["alerts.daily_hour"] = "6"
        self.al.day["start"] = self.clock.at = float(__import__("calendar").timegm((2026, 11, 29, 7, 30, 0)))
        self.assertEqual(time.strftime("%Y-%m-%d %H:%M", time.gmtime(self.al.next_summary())), "2026-11-30 06:00")
        self.al.signup("ann")
        await self.flush(22 * HOUR)                                     # 05:30 the next day: not yet
        self.assertEqual(self.alert_mail(), [])
        await self.flush(31 * 60)                                       # 06:01
        (to, subject, body), = self.alert_mail()
        self.assertEqual(subject, "ParlorNet: daily summary, 30 November 2026")
        self.assertIn("1 new player signed up: ann.", body)
        self.assertIn("the 24 hours to 06:00 UTC on 30 November 2026", body)
        await self.flush(60)
        self.assertEqual(len(self.alert_mail()), 1)                     # one a day
        await self.flush(24 * HOUR)
        self.assertEqual(len(self.alert_mail()), 2)
        self.assertTrue(self.alert_mail()[1][1].endswith(", a quiet day"))

    async def test_a_server_that_was_down_at_the_hour_sends_it_when_it_is_back(self):
        self.al.signup("ann")
        self.al.save(self.clock.at)
        later = AL.Alerts(self.srv, self.clock)                         # a restart keeps the day
        self.assertEqual(later.day["signups"], ["ann"])
        self.assertEqual(later.day["start"], self.al.day["start"])
        self.srv.alerts = later
        later.clock = self.clock
        self.clock.at += 3 * 86400
        await later.sweep()
        await later.task
        self.assertEqual(len(self.alert_mail()), 1)

    async def test_no_address_no_summary_and_a_new_day(self):
        del self.srv.settings["alerts.to"]
        self.al.signup("ann")
        self.assertIsNone(self.al.summary(self.clock.at))
        self.assertEqual(self.al.day["signups"], [])

    async def test_the_sections_are_a_list_of_functions(self):
        def traffic(al, day, now):
            return ["The public port had 3 connections."]

        def nothing(al, day, now):
            return []
        with mock.patch.object(AL, "SECTIONS", AL.SECTIONS + [("Traffic", traffic), ("Empty", nothing)]):
            body = self.al.summary(self.clock.at)[1]
        self.assertIn("Traffic\n\nThe public port had 3 connections.\n", body)
        self.assertNotIn("Empty", body)
        self.assertEqual([t for t, _ in AL.SECTIONS], ["Players and sign-ins", "Refused input", "Games", "Dial-in calls",
                                                       "Reports and ignoring", "Open reports", "Traffic", "Play and players",
                                                       "Problems",
                                                       "Alerts held back", "Setup"])

    async def test_setup_is_in_the_summary_only_while_the_terms_page_is_missing(self):
        self.al.signup("ann")
        body = self.al.summary(self.clock.at)[1]
        self.assertNotIn("Setup", body)
        self.al.signup("bea")
        self.srv.default_terms = ""
        body = self.al.summary(self.clock.at)[1]
        self.assertIn("Setup\n\nNo terms or privacy page is set up. This server keeps sign-up emails, the addresses "
                      "of recent connections and, for dial-in, call details. Add pages/terms.htm to your site "
                      "directory.\n", body)

    async def test_a_long_list_is_cut(self):
        for i in range(40):
            self.al.event("signup.confirmed", "A new player, p%d, signed up." % i, key=str(i))
        body = self.al.summary(self.clock.at)[1]
        self.assertIn("and 10 more", body)


class TestAlert(Base):
    async def test_a_test_alert(self):
        self.assertIsNone(await self.al.test())
        (to, subject, body), = self.alert_mail()
        self.assertEqual((to, subject), ("ops@example.org", "ParlorNet: test alert"))
        self.assertIn("This test alert comes from the ParlorNet server test", body)
        self.assertEqual(self.al.sent_today(), 1)
        self.assertFalse(self.al.sending)

    async def test_a_test_alert_goes_to_each_address(self):
        self.srv.settings["alerts.to"] = "a@example.org, b@example.org"
        await self.al.test()
        self.assertEqual(self.alert_mail()[0][0], "a@example.org, b@example.org")

    async def test_a_test_alert_that_fails_says_why(self):
        self.mail_ok = False
        self.assertEqual(await self.al.test(), "the relay is down")
        self.assertFalse(self.al.sending)
        self.assertEqual(self.day_names(), ["mail.failed"])


class Mailing(Base):
    async def test_the_mail_says_its_server_and_time_and_holds_no_secret(self):
        s, pw = await email_signup(self.srv, "ann", "ann@example.org")
        await first_sign_in(self.srv, s, pw)
        self.srv.settings["email.smtp_password"] = "very-secret-relay-word"
        self.srv.settings["alerts.now"] = "signup.confirmed,mail.failed"
        self.al.event("signup.confirmed", "A new player, bea, signed up.", "bea signed up", "bea")
        await self.flush()
        (to, subject, body), = self.alert_mail()
        self.assertTrue(body.startswith("This alert comes from the ParlorNet server test at "), body)
        for secret in (pw, "very-secret-relay-word", "Fresh-start9"):
            self.assertNotIn(secret, body)
        self.assertEqual(body.count("\n\n\n"), 0)
        self.assertLessEqual(max(len(l) for l in body.splitlines()), 200)

    async def test_a_failed_alert_is_a_problem_for_the_summary(self):
        self.mail_ok = False
        self.al.event("signin.wrong", "Wrong passwords from a.", "wrong passwords from a", "a")
        await self.flush()
        self.assertEqual(self.day_names(), ["signin.wrong", "mail.failed"])     # what was mailed is listed too
        self.assertIn("An alert mail could not be sent: the relay is down.", self.al.day["events"][1][2])
        self.assertFalse(self.al.sending)

    async def test_the_events_and_the_state_survive_a_restart(self):
        self.al.event("call.started", "A call came in.")
        self.al.signup("ann")
        self.al.last["signin.wrong a"] = self.clock.at
        self.al.save()
        later = AL.Alerts(self.srv, self.clock)
        self.assertEqual(later.day["signups"], ["ann"])
        self.assertEqual(later.day["events"], self.al.day["events"])
        self.assertEqual(later.last, self.al.last)


if __name__ == "__main__":
    unittest.main()
