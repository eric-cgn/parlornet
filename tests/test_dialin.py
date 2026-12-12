"""The dial-in extension (adapters/dialin.py; docs/protocol.md, Dial-in gateways): its window of 15 seconds,
in which the first CR or LF decides, a call that goes to the native protocol and one that goes to telnet, a
PROXY header from an address that is not a gateway, and the time allowance of a call either way.

The core, its extension channel, its public port and the extension run in the test's own event loop. The core
takes the extension's connection to the public port as one from an address that is not a listed gateway, so the
PROXY header that the extension writes has to carry the token of its check to be believed. Dialin runs the same tests
with a window of 3 seconds and is a slow test. Quick runs them with a window of 1 second, and runs in the fast
suite. No test waits out the 15 seconds the extension has as built, since five of them would wait that long
each. The window reaches the extension through its --window setting (the Namespace in asyncSetUp), and
Built checks that the default is still 15 seconds.

The tests run in a loop with a virtual clock (virtual_time.py), so a window and a wait inside it come in the same
order on every machine, and a stall of the machine cannot move a byte across the end of a window.

    python3 -m unittest discover -s tests -p "test_dialin.py"
"""
import asyncio
import os
import sys
import unittest
from types import SimpleNamespace
from unittest import mock

from speed import slow
from test_allowance import GATEWAY, NOV_30, Clock, header
from test_core import ROOT, make_keys
from virtual_time import VirtualTime

sys.path.insert(0, ROOT)
from adapters import dialin  # noqa: E402
from adapters.common import CoreClient, CoreError  # noqa: E402
from parlord import allowance as A  # noqa: E402
from parlord import frontends, native  # noqa: E402
from parlord.core import Server  # noqa: E402

PUBLIC = "10.9.9.9"         # the address that the core sees on the extension's connection to the public port

KEYS = make_keys("dialin", "web")


class Line:
    """The caller's end of a call: what the gateway relays."""

    def __init__(self, r, w):
        self.r, self.w = r, w
        self.got = b""

    def send(self, data):
        self.w.write(data)

    async def until(self, text, secs=10):
        """Read until text has come -> everything read so far."""
        text = text.encode() if isinstance(text, str) else text
        while text not in self.got:
            data = await asyncio.wait_for(self.r.read(4096), secs)
            if not data:
                raise AssertionError("closed before %r came: %r" % (text, self.got[-300:]))
            self.got += data
        return self.got

    async def quiet(self, secs):
        """Nothing comes for secs."""
        try:
            data = await asyncio.wait_for(self.r.read(4096), secs)
        except asyncio.TimeoutError:
            return
        raise AssertionError("%r came within %.1f seconds" % (data, secs))

    async def closed(self, secs=10):
        while True:
            data = await asyncio.wait_for(self.r.read(4096), secs)
            if not data:
                return self.got
            self.got += data


class Calls(VirtualTime):
    """The tests, for a window of WINDOW seconds: a native opening EARLY and LATE in it, keys typed at TYPING."""

    async def asyncSetUp(self):
        self.srv = Server(os.path.join(ROOT, "plugins"), "test", ":memory:", "none")
        self.srv.keyring = frontends.Keyring(KEYS)
        self.addCleanup(self.srv.store.db.close)
        self.srv.settings["dialin.gateways"] = GATEWAY
        self.clock = Clock(NOV_30 - 86400)
        self.srv.allowance.clock = self.clock
        self.fe = await asyncio.start_server(self.srv.handle_frontend, "127.0.0.1", 0)
        core_port = self.fe.sockets[0].getsockname()[1]
        self.public_seen = []
        self.pub = await asyncio.start_server(self.public, "127.0.0.1", 0)
        patch = mock.patch.object(dialin.CallCore, "key_file", os.path.join(KEYS, "dialin.key"))
        patch.start()
        self.addCleanup(patch.stop)
        self.args = SimpleNamespace(core_host="127.0.0.1", core_port=core_port, window=self.WINDOW,
                                    native_host="127.0.0.1", native_port=self.pub.sockets[0].getsockname()[1])
        self.ext = await asyncio.start_server(dialin.handler(self.args), "127.0.0.1", 0)
        self.lines = []

    async def public(self, reader, writer):
        """The core's public port, for a peer at PUBLIC, which is not a listed gateway."""
        await self.srv.serve_public(reader, writer, PUBLIC)

    async def asyncTearDown(self):
        for c in self.lines:
            c.w.close()
        self.ext.close()
        self.fe.close()
        self.pub.close()
        await asyncio.sleep(0.05)

    async def until_true(self, pred, what, secs=5):
        """Waits for something the core does after the call has ended (it charges the time when it sees the
        connection close), instead of sleeping and hoping it is done."""
        end = asyncio.get_running_loop().time() + secs
        while not pred():
            self.assertLess(asyncio.get_running_loop().time(), end, "timed out waiting for %s" % what)
            await asyncio.sleep(0.02)

    async def call(self, first=b""):
        r, w = await asyncio.open_connection("127.0.0.1", self.ext.sockets[0].getsockname()[1])
        c = Line(r, w)
        self.lines.append(c)
        if first:
            c.send(first)
        return c

    def newest(self):
        return max(self.srv.sessions, key=lambda s: s.opened)

    async def account(self, name):
        """An account for name, made over the extension channel (sign-in none: REGISTER makes it)."""
        x = await CoreClient.connect("127.0.0.1", self.fe.sockets[0].getsockname()[1],
                                     os.path.join(KEYS, "web.key"))
        await x.register(name)
        await x.finish()

    async def native(self, at):
        c = await self.call(header(prior=60))
        await c.quiet(at)                                       # nothing is sent while the window is open
        c.send(b"PARLORNET/1\r\n")
        got = await c.until(b"\r\n", secs=1.0)                  # the greeting, at once
        self.assertTrue(got.startswith(b"PARLORNET/1\ttest\tAUTH=none"), got)
        s = self.newest()
        self.assertEqual((s.frontend, s.cls, s.source, s.call["caller"]), (None, A.DIALIN, "192.0.2.7", "5551"))
        self.assertEqual(s.eol, b"\r\n")
        c.send(b"TIME\r\n")
        got = await c.until(b"OK\r\n")
        left = int(got.split(b"left=")[1].split(b"\t")[0])
        self.assertLessEqual(75 * 60 - left, 62 + int(at))      # the gateway's minute and the window count
        c.send(b"SESSION\tWq1aT0x7f3VbQ0x5hY2LmA\r\n")
        self.assertIn(b"ERROR\tNOTFRONTEND", await c.until(b"ERROR\tNOTFRONTEND"))      # the public port's rules
        c.send(b"REGISTER\tann\r\n")
        self.assertIn(b"OK\t-\r\n", await c.until(b"OK\t-\r\n"))  # and its sign-up reply

    async def test_native_early(self):
        await self.native(self.EARLY)

    async def test_native_late(self):
        await self.native(self.LATE)

    async def test_native_at_once(self):
        """An 8-bit client sends its opening the moment the modems connect, in the same packet as the header,
        and its first request after the greeting. Stray bytes before it are allowed, as on 6501."""
        c = await self.call(header() + b"\x00~+PARLORNET/1\r")
        got = await c.until(b"\r", secs=1.0)
        self.assertTrue(got.startswith(b"PARLORNET/1\ttest\t"), got)
        await asyncio.sleep(0.3)                                # past the 250 ms for a second byte
        self.assertEqual(self.newest().eol, b"\r")
        c.send(b"TIME\r")
        self.assertIn(b"\rTIME\t0\t", await c.until(b"OK\r"))

    async def ending(self, opening, eol):
        """The opening sent after the header, in a packet of its own: the greeting comes within a second, ending
        with the connection's line ending, as it does on 6501. A bare CR or LF waits the 250 ms for a second
        byte, and no longer."""
        c = await self.call(header())
        await asyncio.sleep(0.05)
        began = asyncio.get_running_loop().time()
        c.send(opening)
        got = await c.until(eol, secs=1.0)
        self.assertLess(asyncio.get_running_loop().time() - began, 1.0)
        self.assertTrue(got.startswith(b"PARLORNET/1\ttest\t"), got)
        self.assertTrue(got.endswith(eol), got)
        self.assertEqual(self.newest().eol, eol)

    async def test_bare_cr(self):
        await self.ending(b"PARLORNET/1\r", b"\r")

    async def test_cr_lf(self):
        await self.ending(b"PARLORNET/1\r\n", b"\r\n")

    async def test_bare_lf(self):
        await self.ending(b"PARLORNET/1\n", b"\n")

    async def telnet_signin(self, c, name="ann"):
        """Through the title page and the login: the session's lobby."""
        await c.until("Press Enter", secs=self.WINDOW + 2)
        c.send(b"\r")
        await c.until("Login (your name")
        c.send(name.encode() + b"\r")
        await c.until("Press Enter for the lobby")
        c.send(b"\r")
        await c.until("> ")

    async def test_silence_goes_to_telnet(self):
        await self.account("ann")
        c = await self.call(header())
        await c.quiet(self.WINDOW - 0.3)
        got = await c.until("Press Enter", secs=2)
        self.assertNotIn(b"\xff", got)                          # no telnet commands
        self.assertNotIn(b"Press Enter to choose a terminal type", got)
        self.assertIn(b"########", got)                         # the title page, 80 columns
        self.assertLessEqual(max(len(l) for l in got.split(b"\r\n")), 80)
        await self.telnet_signin(c)
        self.assertIn(b"ann\r\n", c.got)                        # what the caller typed, echoed
        s = next(s for s in self.srv.sessions if s.player and s.player.name == "ann")
        self.assertEqual((s.frontend, s.cls, s.source, s.call), ("dialin", A.DIALIN, "192.0.2.7",
                                                                  {"caller": "5551", "modulation": "V.34"}))
        self.assertRegex(c.got, rb" onl (59|60)m rem\r\n")    # the plain menu's header: ann's month, from TIME
        c.send(b"quit\r")
        await c.until("Type Y for yes")
        c.send(b"y\r")
        self.assertIn(b"Goodbye.", await c.closed())

    async def test_enter_goes_to_telnet(self):
        """Enter is an empty first line: telnet at once, with the title page. The LF of a CR LF is part of the
        same Enter, even in a packet of its own, so the title page waits for the next one."""
        c = await self.call(header())
        await asyncio.sleep(self.TYPING)
        c.send(b"\r")
        got = await c.until("Press Enter", secs=1.0)
        self.assertIn(b"########", got)
        c.send(b"\n")
        await asyncio.sleep(0.3)
        self.assertNotIn(b"Login (your name", c.got)
        c.send(b"\r")
        await c.until("Login (your name")
        p = await self.call(header() + b"\x8d")                 # Enter from a terminal set to 7 bits and parity
        await p.until("Press Enter", secs=1.0)

    async def test_typing_goes_to_telnet(self):
        """A word typed and Enter are not the opening: telnet at once, and the line typed is dropped. Then
        nothing switches it back."""
        c = await self.call(header())
        await asyncio.sleep(self.TYPING)
        c.send(b"hello\r")
        await c.until("Press Enter", secs=1.0)
        self.assertNotIn(b"hello", c.got)                       # neither echoed nor taken as the Enter
        c.send(b"PARLORNET/1\r\n")                              # too late: these are keys now
        await c.until("Login (your name")
        self.assertIn(b"PARLORNET/1", c.got.split(b"Press Enter")[-1])      # echoed as typed
        self.assertNotIn(b"AUTH=", c.got)
        d = await self.call(header() + b"hi\r\r")               # after the line that decided, the keys count
        await d.until("Login (your name", secs=2.0)
        self.assertNotIn(b"hi", d.got)

    async def test_no_header_native(self):
        """A connection without a header, the gateway's or anyone's: the default class either way. The core sees
        the extension's address."""
        c = await self.call(b"PARLORNET/1\r\n")
        await c.until(b"\r\n", secs=1.0)
        self.assertEqual((self.newest().cls, self.newest().meter, self.newest().source), (A.DEFAULT, None, PUBLIC))

    async def test_no_header_telnet(self):
        t = await self.call()
        await t.until("Press Enter", secs=self.WINDOW + 2)
        x = next(s for s in self.srv.sessions if s.frontend == "dialin")
        self.assertEqual((x.cls, x.meter, x.source), (A.DEFAULT, None, GATEWAY))

    async def test_stray_bytes(self):
        """Line noise early in the window does not decide anything: the opening after it still goes native, with
        at most 10 bytes before it. With more than 10 the line is not the opening, and its CR takes the call to
        telnet at once. A CR in the noise is the first line ending, so it decides too."""
        c = await self.call(header())
        await asyncio.sleep(self.EARLY)
        c.send(b"\x00\x7f+")
        await asyncio.sleep(self.TYPING)
        c.send(b"PARLORNET/1\r\n")
        self.assertTrue((await c.until(b"\r\n", secs=1.0)).startswith(b"PARLORNET/1\ttest\t"))
        d = await self.call(header() + b"12345678901PARLORNET/1\r\n")
        await d.until("Press Enter", secs=1.0)
        self.assertNotIn(b"PARLORNET/1\ttest", d.got)
        e = await self.call(header() + b"\x00\rPARLORNET/1\r")
        await e.until("Press Enter", secs=1.0)
        self.assertNotIn(b"PARLORNET/1\ttest", e.got)

    async def test_a_header_from_another_address(self):
        for gateways in ("10.0.0.1", ""):                       # another address; none, the feature off
            self.srv.settings["dialin.gateways"] = gateways
            c = await self.call(header() + b"PARLORNET/1\r\n")
            got = await c.closed(secs=1.0)                      # at once, not when the window ends
            self.assertTrue(got.startswith(b"ERROR\tPROTOCOL\twrong protocol"), got)
            self.assertEqual(got.count(b"\r\n"), 1)
            self.assertFalse(any(s.cls == A.DIALIN for s in self.srv.sessions))
        self.srv.settings["dialin.gateways"] = GATEWAY
        c = await self.call(header(size=3))                     # a gateway's malformed header
        self.assertTrue((await c.closed(secs=1.0)).startswith(b"ERROR\tPROTOCOL"))

    # ---- a call to the native protocol, end to end ---------------------------------------------------------
    async def public_call(self, data):
        """A connection straight to the core's public port, as the extension makes one, that sends data first."""
        r, w = await asyncio.open_connection("127.0.0.1", self.pub.sockets[0].getsockname()[1])
        c = Line(r, w)
        self.lines.append(c)
        c.send(data)
        return c

    async def token(self, caller="192.0.2.7"):
        """A token from a check, as the extension asks for it on its own connection to the core."""
        x = await CoreClient.connect("127.0.0.1", self.fe.sockets[0].getsockname()[1], os.path.join(KEYS, "dialin.key"))
        try:
            _, final = await x.req("SOURCE", caller, "kind=dialin", "gateway=" + GATEWAY)
        finally:
            x.close()
        self.assertEqual(final.split("\t")[0], "OK", final)
        return final.split("\t")[1]

    async def test_the_extension_writes_a_header_of_its_own(self):
        """What the core gets: the caller as the source, the call's text, the seconds that the call and the window
        had been up, a token that the core made, then the opening."""
        seen = []

        async def tap(reader, writer):
            data = b""
            while b"PARLORNET/1\r\n" not in data:
                data += await asyncio.wait_for(reader.read(4096), 5)
            seen.append(data)
            writer.close()
        fake = await asyncio.start_server(tap, "127.0.0.1", 0)
        self.addCleanup(fake.close)
        self.args.native_port = fake.sockets[0].getsockname()[1]
        c = await self.call(header(prior=60))
        await c.quiet(self.EARLY + 0.1)
        c.send(b"PARLORNET/1\r\n")
        await self.until_true(lambda: seen, "the extension's connection to the public port")
        data = seen[0]
        self.assertEqual(data[:12], native.PROXY_SIG)
        size = 16 + int.from_bytes(data[14:16], "big")
        head = native.parse_proxy(data[12:size])
        self.assertEqual((head.local, head.src, head.call), (False, "192.0.2.7", {"caller": "5551", "modulation": "V.34"}))
        self.assertRegex(head.token, r"^[0-9a-f]{16}$")
        self.assertGreaterEqual(head.prior, 60 + int(self.EARLY))       # the gateway's minute and the window
        self.assertLessEqual(head.prior, 62 + int(self.EARLY) + 1)
        self.assertEqual(data[size:], b"PARLORNET/1\r\n")

    async def test_a_wrong_token_and_a_used_token_are_refused(self):
        def header_for(token):
            return dialin.proxy_header("192.0.2.7", {"caller": "5551"}, 0, token)
        wrong = await self.public_call(header_for("0123456789abcdef") + b"PARLORNET/1\r\n")
        self.assertTrue((await wrong.closed(secs=2.0)).startswith(b"ERROR\tPROTOCOL"))
        token = await self.token()
        first = await self.public_call(header_for(token) + b"PARLORNET/1\r\n")
        self.assertTrue((await first.until(b"\r\n", secs=2.0)).startswith(b"PARLORNET/1\ttest\t"))
        self.assertEqual((self.newest().cls, self.newest().source), (A.DIALIN, "192.0.2.7"))
        second = await self.public_call(header_for(token) + b"PARLORNET/1\r\n")        # a token works once
        self.assertTrue((await second.closed(secs=2.0)).startswith(b"ERROR\tPROTOCOL"))
        other = await self.public_call(header_for(await self.token("192.0.2.9")) + b"PARLORNET/1\r\n")
        self.assertTrue((await other.closed(secs=2.0)).startswith(b"ERROR\tPROTOCOL"))   # for another caller

    async def test_a_call_the_extension_passes_on_is_a_call_in_the_dialin_class(self):
        """The whole way: gateway, extension, check, header, core. The caller signs up and plays on the public
        port's rules, and its address is the caller's, not the extension's."""
        c = await self.call(header() + b"PARLORNET/1\r\n")
        await c.until(b"\r\n", secs=2.0)
        s = self.newest()
        self.assertEqual((s.cls, s.source, s.frontend), (A.DIALIN, "192.0.2.7", None))
        c.send(b"SIGNIN\tzed\r\n")
        self.assertIn(b"ERROR\tNOPLAYER", await c.until(b"ERROR\tNOPLAYER"))
        c.send(b"REGISTER\tzed\r\n")
        await c.until(b"OK\t-\r\n")
        self.assertEqual(s.player.name, "zed")

    async def test_native_time_allowance(self):
        self.srv.settings["dialin.call_mins"] = "10"
        patch = mock.patch.object(A, "CHECK_SECS", 0.2)         # the core looks at a call's time this often
        patch.start()
        self.addCleanup(patch.stop)
        c = await self.call(header() + b"PARLORNET/1\r\n")
        await c.until(b"\r\n", secs=1.0)
        c.send(b"REGISTER\tann\r\n")
        await c.until(b"OK\t-\r\n")
        self.clock.at += 5 * 60 + 1
        c.send(b"LIST\r\n")
        self.assertIn(b"INFO\tThis call ends in 5 minutes.\r\n", await c.until(b"OK\r\n"))
        self.clock.at += 5 * 60
        got = await c.closed()                                  # without a request
        self.assertTrue(got.endswith(b"ERROR\tLIMIT\tclosing: this call has had its 10 minutes\r\n"), got[-80:])
        await self.until_true(lambda: self.srv.allowance.used_secs("2026-11", A.DIALIN, "ann") >= 10 * 60,
                              "the call's time to be charged")

    async def test_telnet_time_allowance(self):
        """A telnet call has the dial-in limits: the notices show on the screen by themselves, and ERROR LIMIT
        ends the call with its reason."""
        await self.account("ann")
        self.srv.settings["dialin.call_mins"] = "10"
        with mock.patch.object(dialin, "WATCH_SECS", 0.2):
            c = await self.call(header())
            await self.telnet_signin(c)
            s = next(s for s in self.srv.sessions if s.player and s.player.name == "ann")
            self.assertEqual(s.cls, A.DIALIN)
            self.clock.at += 5 * 60 + 1
            await c.until("This call ends in 5 minutes.")
            self.clock.at += 4 * 60
            await c.until("This call ends in 1 minute.")
            self.clock.at += 60
            got = await c.closed()
        self.assertIn(b"This call has had its 10 minutes.", got)
        await self.until_true(lambda: self.srv.allowance.meters == set(), "the call's meter to close")
        self.assertGreaterEqual(self.srv.allowance.used_secs("2026-11", A.DIALIN, "ann"), 9 * 60)

    async def test_telnet_pool_used_up(self):
        self.srv.allowance.add(A.DIALIN, "bob", self.clock.at - 3 * 3600, self.clock.at - 30 * 60)
        c = await self.call(header())
        got = await c.closed(secs=self.WINDOW + 2)
        self.assertIn(b"The parlor has used its 150 dial-in minutes this month.", got)
        self.assertNotIn(b"Login", got)


@slow
class Dialin(Calls, unittest.IsolatedAsyncioTestCase):
    """The same with a window of 3 seconds."""

    WINDOW = 3.0
    EARLY, LATE, TYPING = 0.1, 2.8, 0.5


class Quick(Calls, unittest.IsolatedAsyncioTestCase):
    """The same with a window of 1 second, for the fast suite."""

    WINDOW = 1.0
    EARLY, LATE, TYPING = 0.05, 0.85, 0.2


if __name__ == "__main__":
    unittest.main()


class Built(unittest.TestCase):
    """The window the extension has as built, which no test waits out."""

    def test_the_window_is_15_seconds_by_default(self):
        import inspect
        self.assertEqual(dialin.WINDOW_SECS, 15.0)
        self.assertEqual(inspect.signature(dialin.Call.__init__).parameters["window"].default, 15.0)
