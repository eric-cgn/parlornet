"""TIME (docs/protocol.md): the seconds connected and the server's UTC time, for clients with
no clock. Before and after signing in, on the public port and the extension channel; the format; the seconds
never run backward; it is not activity (WHO's idle=); no database; and the chat command /time.

    python3 -m unittest discover -s tests -p "test_tim.py"
"""
import asyncio
import calendar
import os
import re
import sys
import time
import unittest
from unittest import mock

from test_core import ROOT, make_keys
from test_adapters import Client, TelnetBase
from wireclient import Client as WireClient

sys.path.insert(0, ROOT)
from adapters import chatcmd as CC  # noqa: E402
from parlord import core, frontends  # noqa: E402
from parlord.core import MAXLINE, Server  # noqa: E402
from speed import slow, pending  # noqa: E402
from virtual_time import VirtualTime, clock_of  # noqa: E402

TIM_RE = re.compile(r"^TIME\t(\d+)\t(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ)\tleft=unl\tcall=unl\tmonth=unl\Z")    # no time limit here


class Ext(WireClient):
    """A connection of the extension channel: TLS with the extension's key, no opening, the greeting first."""

    @classmethod
    async def connect(cls, port, key_file):
        ident, _, key = frontends.read_key(key_file)
        r, w = await asyncio.open_connection("127.0.0.1", port, ssl=frontends.client_context(ident, key),
                                             server_hostname="parlord", limit=4096)
        c = cls(r, w)
        c.greeting = await c.line()
        return c


class Plumbing:
    """A core with a public port and an extension channel, and the connections that a test opens to them."""

    async def asyncSetUp(self):
        self.keys = make_keys("web")
        self.srv = Server(os.path.join(ROOT, "plugins"), "test", ":memory:", "none")
        self.srv.keyring = frontends.Keyring(self.keys)
        self.fe = await asyncio.start_server(self.srv.handle_frontend, "127.0.0.1", 0)
        self.pub = await asyncio.start_server(self.srv.handle, "127.0.0.1", 0)
        self.held = []

    async def asyncTearDown(self):
        for c in self.held:
            c.close()
        self.fe.close()
        self.pub.close()

    async def public(self):
        c = await WireClient.connect(self.pub.sockets[0].getsockname()[1])
        self.held.append(c)
        return c

    async def ext(self):
        c = await Ext.connect(self.fe.sockets[0].getsockname()[1], os.path.join(self.keys, "web.key"))
        self.held.append(c)
        return c

    def newest(self):
        """The core's Session of the connection opened last."""
        return max(self.srv.sessions, key=lambda s: s.opened)

    async def tim(self, c):
        """TIME on c -> (secs, the server's time as seconds since the epoch), checking the reply's shape."""
        out = await c.req("TIME")
        self.assertEqual(out[-1], "OK")
        data = out[:-1]
        self.assertEqual(len(data), 1, data)
        m = TIM_RE.match(data[0])
        self.assertIsNotNone(m, data[0])
        self.assertLessEqual(len(data[0]), MAXLINE)
        return int(m.group(1)), calendar.timegm(time.strptime(m.group(2), "%Y-%m-%dT%H:%M:%SZ"))


class Tim(Plumbing, unittest.IsolatedAsyncioTestCase):
    async def test_public_port_before_and_after_signing_in(self):
        c = await self.public()
        self.newest().opened -= 100                 # the connection opened 100 seconds ago
        secs, now = await self.tim(c)               # before signing in: nothing yet
        self.assertEqual(secs, 0)
        self.assertLessEqual(abs(now - time.time()), 2)     # UTC: the same instant as the epoch clock
        self.assertEqual((await c.signin("ann"))[-1], "OK\t-")
        secs, _ = await self.tim(c)                 # signed in just now
        self.assertLessEqual(secs, 2)
        self.newest().signed_in -= 100              # the sign-in was 100 seconds ago
        after, _ = await self.tim(c)
        self.assertGreaterEqual(after, 100)
        self.assertLess(after, 110)
        self.assertEqual((await c.req("SIGNOUT"))[-1], "OK\t1")
        secs, _ = await self.tim(c)                 # signing out ends the time signed in
        self.assertEqual(secs, 0)

    async def test_extension_channel_counts_from_the_session(self):
        x = await self.ext()
        self.newest().opened -= 40
        secs, _ = await self.tim(x)                 # before signing in: nothing yet
        self.assertEqual(secs, 0)
        final = (await x.signin("ann"))[-1]
        sid = final.split("\t")[1]
        secs, _ = await self.tim(x)                 # signed in: since the sign-in, just now
        self.assertLessEqual(secs, 2)
        self.newest().signin.since -= 300           # the sign-in was 300 seconds ago
        y = await self.ext()                        # a new connection resumes it (as the web does for each page)
        self.assertEqual(await y.req("SESSION", sid), ["OK\tann"])
        secs, _ = await self.tim(y)
        self.assertGreaterEqual(secs, 300)
        self.assertLess(secs, 310)
        self.assertEqual((await y.req("SIGNOUT"))[-1], "OK\t1")
        secs, _ = await self.tim(y)                 # signed out: nothing again
        self.assertEqual(secs, 0)

    async def test_secs_never_run_backward(self):
        c = await self.public()
        await c.signin("bob")
        x = await self.ext()
        await x.signin("ann")
        last = {c: -1, x: -1}
        for _ in range(3):
            for conn in (c, x):
                secs, _ = await self.tim(conn)
                self.assertGreaterEqual(secs, last[conn])
                last[conn] = secs
            await asyncio.sleep(0.6)
        self.assertGreaterEqual(last[c], 1)         # 1.2 seconds have passed
        self.assertGreaterEqual(last[x], 1)

    async def test_not_activity_and_no_database(self):
        c = await self.public()
        await c.signin("ann")
        p = self.srv.accounts.players["ann"]
        p.active -= 500                             # ann did something 500 seconds ago
        before = p.active
        seen = []
        self.srv.store.db.conn.set_trace_callback(seen.append)
        try:
            for _ in range(5):
                await self.tim(c)
        finally:
            self.srv.store.db.conn.set_trace_callback(None)
        self.assertEqual(seen, [])                  # no statement reached the database
        self.assertEqual(p.active, before)
        data = await c.req("WHO")
        idle = int(re.search(r"PLAYER\tann\tidle=(\d+)", "\n".join(data)).group(1))
        self.assertGreaterEqual(idle, 500)
        await c.req("ACTIVITY")                     # ACTIVITY does count
        data = await c.req("WHO")
        self.assertIn("PLAYER\tann\tidle=0", data)


class SignInLimit(VirtualTime, Plumbing, unittest.IsolatedAsyncioTestCase):
    """The limit on a connection that has not signed in. The loop's clock and the core's own are the same virtual
    clock, so the test does not depend on how fast the machine runs it."""

    async def test_nobody_sits_at_the_sign_in(self):
        """A public-port connection that hasn't signed in within Limits.signin_secs of connecting, or of
        signing out, is closed, whatever it sends. Signed in, it stays."""
        from parlord.core import Limits
        idle = "ERROR\tIDLE\tclosing: sign in within 5 minutes of connecting"
        self.assertEqual(asyncio.get_running_loop().time(), 1000.0)         # the loop is a VirtualLoop
        with mock.patch.object(Limits, "signin_secs", 1.0), clock_of(core, asyncio.get_running_loop()):
            c = await self.public()
            await self.tim(c)                       # talking doesn't keep it open
            await asyncio.sleep(1.3)
            self.assertEqual(await c.line(), idle)
            d = await self.public()
            self.assertEqual((await d.signin("ann"))[-1], "OK\t-")
            await asyncio.sleep(1.3)
            self.assertEqual((await d.req("TIME"))[-1], "OK")     # signed in: it stays
            self.assertEqual((await d.req("SIGNOUT"))[-1], "OK\t1")
            await asyncio.sleep(1.3)                # signed out: the limit starts again
            self.assertEqual(await d.line(), idle)

    async def test_a_stalled_loop_does_not_close_a_connection_early(self):
        """The wait before the first request is measured on the same clock as the limit, so a stall of the
        machine, which the loop's clock does not see, closes nothing."""
        from parlord.core import Limits
        with mock.patch.object(Limits, "signin_secs", 1.0), clock_of(core, asyncio.get_running_loop()):
            c = await self.public()
            time.sleep(1.5)                         # a real stall of 1.5 seconds
            self.assertEqual((await self.tim(c))[0], 0)
            self.assertEqual((await self.tim(c))[0], 0)     # and the connection is still open


class TimeCommand(unittest.TestCase):
    """/time in the shared chat commands (adapters/chatcmd.py)."""

    def said(self, reply):
        said = []

        async def req(*fields):
            self.assertEqual(fields, ("TIME",))
            return reply
        c = CC.Console(said.extend, req, "ann", CC.NAMES)
        asyncio.run(c.handle("/time"))
        return said

    def test_time(self):
        self.assertEqual(self.said((["TIME\t754\t2026-11-24T21:05:33Z\tleft=unl\tcall=unl\tmonth=unl"], "OK")),
                         ["Signed in 12:34. Server time 21:05 UTC."])
        self.assertEqual(self.said((["TIME\t3725\t2026-11-24T09:00:00Z\tleft=unl\tcall=unl\tmonth=unl"], "OK")),      # two lines on 40 columns
                         ["Signed in 1:02:05.", "Server time 09:00 UTC."])
        self.assertEqual(self.said((["TIME\t5\t2026-11-24T00:00:00Z\tleft=unl\tcall=unl\tmonth=unl"], "OK")),
                         ["Signed in 0:05. Server time 00:00 UTC."])
        self.assertEqual(self.said((["TIME\t0\t2026-11-24T00:00:00Z\tleft=unl\tcall=unl\tmonth=unl"], "OK")),        # not signed in yet
                         ["Server time 00:00 UTC."])
        self.assertEqual(self.said(([], "ERROR\tBUSY\tTry again in a moment.")), ["Try again in a moment."])    # an error says its text
        self.assertEqual(self.said(([], "OK")), ["The server's time is not known."])

    def test_time_left(self):
        """A connection with time limits: the call's and the player's month, each in whole minutes, and the
        parlor's month when it is the shortest."""
        self.assertEqual(self.said((["TIME\t754\t2026-11-24T21:05:33Z\tleft=2400\tcall=3800\tmonth=2400"], "OK")),
                         ["Signed in 12:34. Server time 21:05 UTC.", "This call has 63 minutes left.",
                          "You have 40 minutes left this month."])
        self.assertEqual(self.said((["TIME\t754\t2026-11-24T21:05:33Z\tleft=600\tcall=3800\tmonth=2400"], "OK")),
                         ["Signed in 12:34. Server time 21:05 UTC.", "This call has 63 minutes left.",
                          "You have 40 minutes left this month.", "The parlor's month has 10 minutes left."])
        self.assertEqual(self.said((["TIME\t754\t2026-11-24T21:05:33Z\tleft=59\tcall=119\tmonth=59"], "OK")),
                         ["Signed in 12:34. Server time 21:05 UTC.", "This call has 1 minute left.",
                          "You have less than a minute left this", "month."])
        self.assertEqual(self.said((["TIME\t0\t2026-11-24T21:05:33Z\tleft=3800\tcall=3800\tmonth=unl"], "OK")),
                         ["Server time 21:05 UTC.", "This call has 63 minutes left."])     # not signed in yet

    def test_help_and_fits_a_40_column_screen(self):
        self.assertIn("/time: time signed in, server time", CC.help_lines(CC.NAMES))
        for secs in (0, 3599, 3600, 86399, 999999):
            for line in CC.time_text(["TIME\t%d\t2026-11-24T23:59:59Z\tleft=%d\tcall=%d\tmonth=%d" % ((secs,) + (44640 * 60,) * 3)], "OK"):
                self.assertLessEqual(len(line), 40, line)
        self.assertEqual(CC.time_text(["TIME\t3725\t2026-11-24T09:00:00Z\tleft=unl\tcall=unl\tmonth=unl"], "OK", width=80),
                         ["Signed in 1:02:05. Server time 09:00 UTC."])

    def test_against_the_core(self):
        async def go():
            srv = Server(os.path.join(ROOT, "plugins"), "test", ":memory:", "none")
            pub = await asyncio.start_server(srv.handle, "127.0.0.1", 0)
            r, w = await asyncio.open_connection("127.0.0.1", pub.sockets[0].getsockname()[1])
            w.write(b"PARLORNET/1\r\n")
            await r.readline()
            c = WireClient(r, w)
            await c.signin("ann")
            max(srv.sessions, key=lambda s: s.opened).signed_in -= 754

            async def req(*fields):
                out = await c.req(*fields)
                return out[:-1], out[-1]
            said = []
            await CC.Console(said.extend, req, "ann", ["time"]).handle("/time")
            c.close()
            pub.close()
            return said
        said = asyncio.run(go())
        self.assertTrue(re.match(r"^Signed in 12:3[45]\. Server time \d\d:\d\d UTC\.\Z", said[0]), said)


@slow
class TelnetTime(TelnetBase):
    """The telnet lobby's /time, in plain text and on the full screen."""
    auth = "none"

    def test_time_in_the_menu(self):
        a = Client(self.tel_port)
        self.login(a, "tess", "4")                  # plain text
        time.sleep(1.2)                             # signed in a second ago: TIME says 1 or more
        a.send("time\r\n")
        out = a.until("UTC.")
        self.assertTrue(re.search(r"Signed in \d+:\d\d\. Server time \d\d:\d\d UTC\.", out), out)
        a.send("help\r\n")
        self.assertIn("/time the time signed in", a.until("/quit "))
        a.close()
        b = Client(self.tel_port)
        self.login(b, "tom", "1")                    # full screen
        b.send("/time\r")
        b.until("Server time", screen=True)
        b.close()


if __name__ == "__main__":
    unittest.main()
