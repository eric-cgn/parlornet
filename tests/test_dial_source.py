"""The core's side of dial-in calls (docs/design/table-events.md, Dial-in calls; docs/protocol.md, Dial-in
gateways): SOURCE with kind=dialin from the dial-in extension, and the PROXY header on the public port.

A call that goes to telnet comes over the extension channel. The extension says what the call is with
`SOURCE address kind=dialin gateway=G up=N`, and the core puts the connection in the dial-in class and meters
it. Only the extension whose key is named dialin may say it, and G must be listed in dialin.gateways. The same
line without up= is a check that answers a token. A call that goes native reaches the public port with a PROXY
header. The core takes the header from a listed gateway, and from any other address only when the header
carries the token of a check, as TLV 0xE5, once and within 60 seconds, for the address the check named.

The dial-in extension itself (adapters/dialin.py) is tested in test_dialin.py.
"""
import asyncio
import calendar
import os
import struct
import sys
import unittest
from unittest import mock

from rig import Rig
from test_core import ROOT, make_keys

sys.path.insert(0, ROOT)
from parlord import allowance as A  # noqa: E402
from parlord import core, frontends, native  # noqa: E402

NOV_30 = calendar.timegm((2026, 11, 30, 23, 50, 0))     # ten minutes before December, UTC
GATEWAY = "127.0.0.1"
CALLER = "192.0.2.7"
KEYS = make_keys("dialin", "web")


def proxy_header(src=CALLER, token=None, prior=None, size=None):
    """A PROXY v2 header for a call from src: its caller ID, and the token as TLV 0xE5 and the seconds the call
    had been up as TLV 0xE4 when they are given. size: a length field other than the true one."""
    addrs = bytes(int(x) for x in src.split(".")) + bytes([192, 0, 2, 1]) + struct.pack(">HH", 40000, 6501)
    body = addrs + b"\xe0\x00\x045551"
    if token is not None:
        body += bytes([native.TLV_TOKEN]) + struct.pack(">H", len(token)) + token.encode()
    if prior is not None:
        body += bytes([native.TLV_PRIOR]) + struct.pack(">HI", 4, prior)
    return native.PROXY_SIG + bytes([0x21, 0x11]) + struct.pack(">H", len(body) if size is None else size) + body


class Clock:
    def __init__(self, at):
        self.at = at

    def __call__(self):
        return self.at


class Mono:
    """Stands in for the time module in parlord.core, with a monotonic clock that a test moves."""

    def __init__(self):
        self.now = 1000.0

    def monotonic(self):
        return self.now

    def __getattr__(self, name):
        import time
        return getattr(time, name)


class Channel:
    """A server extension on the extension channel: TLS with its key, then lines."""

    def __init__(self, r, w):
        self.r, self.w = r, w
        self.greeting = ""

    @classmethod
    async def connect(cls, port, name):
        ident, _, key = frontends.read_key(os.path.join(KEYS, name + ".key"))
        r, w = await asyncio.open_connection("127.0.0.1", port, ssl=frontends.client_context(ident, key),
                                             server_hostname="parlord")
        c = cls(r, w)
        c.greeting = await c.line()
        return c

    async def line(self):
        return (await asyncio.wait_for(self.r.readline(), 5)).decode().rstrip("\r\n")

    async def req(self, *fields):
        self.w.write(("\t".join(fields) + "\r\n").encode())
        out = []
        while True:
            out.append(await self.line())
            if out[-1].split("\t")[0] in ("OK", "ERROR", "ASK", "MORE"):
                return out

    def close(self):
        self.w.close()


class Call:
    """The caller's end of a call on the public port."""

    def __init__(self, r, w):
        self.r, self.w = r, w

    async def line(self, secs=5):
        return (await asyncio.wait_for(self.r.readline(), secs)).decode().rstrip("\r\n")

    async def req(self, *fields):
        self.w.write(("\t".join(fields) + "\r\n").encode())
        out = []
        while True:
            out.append(await self.line())
            if out[-1].split("\t")[0] in ("OK", "ERROR", "ASK", "MORE"):
                return out


class Base(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.rig = await Rig().start()
        self.addAsyncCleanup(self.rig.stop)
        self.srv = self.rig.srv
        self.srv.keyring = frontends.Keyring(KEYS)
        self.srv.settings["dialin.gateways"] = GATEWAY
        self.clock = Clock(NOV_30 - 86400)
        self.srv.allowance.clock = self.clock
        self.fe = await asyncio.start_server(self.srv.handle_frontend, "127.0.0.1", 0)
        self.pub = await asyncio.start_server(self.srv.handle, "127.0.0.1", 0)
        self.open = []
        self.addAsyncCleanup(self.close_all)

    async def close_all(self):
        for c in self.open:
            c.w.close()
        self.fe.close()
        self.pub.close()
        await asyncio.sleep(0.05)

    async def channel(self, name):
        c = await Channel.connect(self.fe.sockets[0].getsockname()[1], name)
        self.open.append(c)
        return c

    async def raw(self, data):
        """A connection to the public port that sends data first."""
        r, w = await asyncio.open_connection("127.0.0.1", self.pub.sockets[0].getsockname()[1])
        c = Call(r, w)
        self.open.append(c)
        w.write(data)
        return c

    def newest(self):
        return max(self.srv.sessions, key=lambda s: s.opened)

    @staticmethod
    def code(lines):
        return lines[-1].split("\t")[:2]


class SourceKind(Base):
    async def test_a_call_is_put_in_the_dialin_class_and_metered(self):
        x = await self.channel("dialin")
        self.assertEqual(await x.req("SOURCE", "10.9.9.9", "kind=dialin", "gateway=" + GATEWAY, "up=5"), ["OK"])
        s = next(s for s in self.srv.sessions if s.frontend == "dialin")
        self.assertEqual((s.cls, s.source), (A.DIALIN, "10.9.9.9"))
        self.assertIsNotNone(s.meter)
        self.assertEqual(self.srv.allowance.left(s.meter), (75 * 60 - 5, "call"))      # up 5 seconds already
        self.assertEqual(await x.req("SOURCE", "2001:db8:4006:812::200e", "caller=ANN SMITH", "dialed=5550199"), ["OK"])
        self.assertEqual(s.call, {"caller": "ANN SMITH", "dialed": "5550199"})
        self.assertEqual(s.source, "10.9.9.9")                      # the address came with the first line
        x.close()

    async def test_the_address_may_be_the_gateway(self):
        x = await self.channel("dialin")
        self.assertEqual(await x.req("SOURCE", GATEWAY, "kind=dialin", "up=0"), ["OK"])       # no gateway=: the address
        s = next(s for s in self.srv.sessions if s.frontend == "dialin")
        self.assertEqual((s.cls, s.source), (A.DIALIN, GATEWAY))
        x.close()

    async def test_the_source_of_an_ipv6_call_is_its_48(self):
        x = await self.channel("dialin")
        self.assertEqual(await x.req("SOURCE", "2001:db8:4006:812::200e", "kind=dialin", "gateway=" + GATEWAY,
                                     "up=0"), ["OK"])
        s = next(s for s in self.srv.sessions if s.frontend == "dialin")
        self.assertEqual(s.source, "2001:db8:4006::/48")
        x.close()

    async def test_only_the_dialin_extension_may_say_it(self):
        web = await self.channel("web")
        for fields in (("kind=dialin", "gateway=" + GATEWAY, "up=5"), ("kind=dialin", "gateway=" + GATEWAY),
                       ("caller=5551",)):
            self.assertEqual(self.code(await web.req("SOURCE", "127.0.0.1", *fields)), ["ERROR", "NOTFRONTEND"], fields)
        self.assertEqual(await web.req("SOURCE", "198.51.100.4"), ["OK"])      # the plain form is for every extension
        s = next(s for s in self.srv.sessions if s.frontend == "web")
        self.assertEqual((s.cls, s.source, s.meter), (A.DEFAULT, "198.51.100.4", None))
        web.close()
        # the public port has no SOURCE at all
        c = await self.raw(b"PARLORNET/1\r\n")
        await c.line()
        self.assertEqual(self.code(await c.req("SOURCE", "198.51.100.4", "kind=dialin", "gateway=" + GATEWAY,
                                               "up=5")), ["ERROR", "NOTFRONTEND"])
        self.assertEqual(self.newest().cls, A.DEFAULT)

    async def test_a_gateway_that_is_not_listed(self):
        x = await self.channel("dialin")
        self.assertEqual(await x.req("SOURCE", "10.9.9.9", "kind=dialin", "gateway=10.9.9.9", "up=5"),
                         ["ERROR\tGATEWAY\tnot a dial-in gateway"])
        self.assertEqual(await x.req("SOURCE", CALLER, "kind=dialin", "gateway=10.9.9.9"),
                         ["ERROR\tGATEWAY\tnot a dial-in gateway"])
        self.assertEqual(self.code(await x.req("SOURCE", "10.9.9.9", "kind=dialin", "up=5")), ["ERROR", "GATEWAY"])
        self.srv.settings["dialin.gateways"] = ""                    # none listed: the feature is off
        self.assertEqual(self.code(await x.req("SOURCE", CALLER, "kind=dialin", "gateway=" + GATEWAY, "up=5")),
                         ["ERROR", "GATEWAY"])
        s = next(s for s in self.srv.sessions if s.frontend == "dialin")
        self.assertEqual((s.cls, s.meter), (A.DEFAULT, None))
        x.close()

    async def test_the_check_answers_a_token(self):
        x = await self.channel("dialin")
        out = await x.req("SOURCE", CALLER, "kind=dialin", "gateway=" + GATEWAY)
        self.assertEqual(len(out), 1)
        ok, token = out[0].split("\t")
        self.assertEqual(ok, "OK")
        self.assertRegex(token, r"^[0-9a-f]{16}$")
        s = next(s for s in self.srv.sessions if s.frontend == "dialin")
        self.assertEqual((s.cls, s.meter), (A.DEFAULT, None))        # a check puts nothing in the class
        self.assertEqual(await x.req("SOURCE", CALLER, "kind=dialin", "gateway=" + GATEWAY, "up=0"), ["OK"])
        x.close()

    async def test_state_errors(self):
        x = await self.channel("dialin")
        self.assertEqual(self.code(await x.req("SOURCE", CALLER, "caller=5551")), ["ERROR", "STATE"])    # kind first
        self.assertEqual(self.code(await x.req("SOURCE", CALLER, "kind=telegraph", "gateway=" + GATEWAY)),
                         ["ERROR", "SYNTAX"])
        self.assertEqual(self.code(await x.req("SOURCE", CALLER, "kind=dialin", "gateway=" + GATEWAY, "up=x")),
                         ["ERROR", "SYNTAX"])
        self.assertEqual(await x.req("SOURCE", CALLER, "kind=dialin", "gateway=" + GATEWAY, "up=5"), ["OK"])
        self.assertEqual(self.code(await x.req("SOURCE", CALLER, "kind=dialin", "gateway=" + GATEWAY, "up=5")),
                         ["ERROR", "STATE"])                                # the connection carries a call already
        out = await x.req("SIGNIN", "ann")
        if out[-1].startswith("ERROR\tNOPLAYER"):
            out = await x.req("REGISTER", "ann")
        self.assertEqual(out[-1].split("\t")[0], "OK")
        self.assertEqual(self.code(await x.req("SOURCE", CALLER, "kind=dialin", "gateway=" + GATEWAY, "up=5")),
                         ["ERROR", "STATE"])                                # SOURCE comes before the sign-in
        x.close()


class ProxyHeader(Base):
    async def sign_in_from(self, c, name="ann"):
        out = await c.req("SIGNIN", name)
        if out[-1].startswith("ERROR\tNOPLAYER"):
            out = await c.req("REGISTER", name)
        self.assertEqual(out[-1].split("\t")[0], "OK", out)

    async def test_a_listed_gateway_is_taken_as_before(self):
        c = await self.raw(proxy_header(prior=60) + b"PARLORNET/1\r\n")
        self.assertTrue((await c.line()).startswith("PARLORNET/1\t"))
        s = self.newest()
        self.assertEqual((s.cls, s.source, s.call["caller"]), (A.DIALIN, CALLER, "5551"))
        out = await c.req("TIME")
        left = int(out[0].split("left=")[1].split("\t")[0])
        self.assertLessEqual(75 * 60 - left, 62)                    # the gateway's minute counts
        await self.sign_in_from(c)

    async def test_a_header_from_another_address_is_refused(self):
        for gateways in ("10.0.0.1", ""):                           # another address; none, the feature off
            self.srv.settings["dialin.gateways"] = gateways
            c = await self.raw(proxy_header() + b"PARLORNET/1\r\n")
            first = await c.line()
            self.assertEqual(first.split("\t")[:2], ["ERROR", "PROTOCOL"], first)
            self.assertEqual(await c.r.read(), b"")                  # and closed
            self.assertFalse(any(s.cls == A.DIALIN for s in self.srv.sessions))
        self.srv.settings["dialin.gateways"] = GATEWAY
        c = await self.raw(proxy_header(size=3))                    # a gateway's malformed header
        self.assertEqual((await c.line()).split("\t")[:2], ["ERROR", "PROTOCOL"])

    async def check(self, address=CALLER, gateway="10.0.0.1"):
        """A token from a check, as the dial-in extension makes it: the gateway that carried the call is a
        listed one, and the extension that passes the call on connects from another address."""
        self.srv.settings["dialin.gateways"] = gateway
        x = await self.channel("dialin")
        out = await x.req("SOURCE", address, "kind=dialin", "gateway=" + gateway)
        x.close()
        self.assertEqual(out[0].split("\t")[0], "OK", out)
        return out[0].split("\t")[1]

    async def test_a_token_lets_a_header_from_another_address_in_once(self):
        token = await self.check()
        c = await self.raw(proxy_header(token=token, prior=30) + b"PARLORNET/1\r\n")
        self.assertTrue((await c.line()).startswith("PARLORNET/1\t"))
        s = self.newest()
        self.assertEqual((s.cls, s.source, s.call["caller"]), (A.DIALIN, CALLER, "5551"))
        self.assertEqual(self.srv.allowance.left(s.meter), (75 * 60 - 30, "call"))
        await self.sign_in_from(c)
        again = await self.raw(proxy_header(token=token) + b"PARLORNET/1\r\n")      # a token works once
        self.assertEqual((await again.line()).split("\t")[:2], ["ERROR", "PROTOCOL"])

    async def test_a_token_is_for_the_address_the_check_named(self):
        token = await self.check("192.0.2.7")
        c = await self.raw(proxy_header(src="192.0.2.99", token=token) + b"PARLORNET/1\r\n")
        self.assertEqual((await c.line()).split("\t")[:2], ["ERROR", "PROTOCOL"])
        self.assertFalse(any(s.cls == A.DIALIN for s in self.srv.sessions))
        c = await self.raw(proxy_header(token=token) + b"PARLORNET/1\r\n")           # a wrong try spends it
        self.assertEqual((await c.line()).split("\t")[:2], ["ERROR", "PROTOCOL"])

    async def test_a_token_that_was_never_made_is_no_token(self):
        await self.check()
        for token in ("0123456789abcdef", ""):
            c = await self.raw(proxy_header(token=token) + b"PARLORNET/1\r\n")
            self.assertEqual((await c.line()).split("\t")[:2], ["ERROR", "PROTOCOL"], token)

    async def test_a_token_works_for_60_seconds(self):
        self.assertEqual(core.DIAL_TOKEN_SECS, 60)
        mono = Mono()
        with mock.patch.object(core, "time", mono):
            fresh, old = await self.check(), await self.check()
            mono.now += 59
            c = await self.raw(proxy_header(token=fresh) + b"PARLORNET/1\r\n")
            self.assertTrue((await c.line()).startswith("PARLORNET/1\t"))      # 59 seconds after it was made
            mono.now += 2
            c = await self.raw(proxy_header(token=old) + b"PARLORNET/1\r\n")
            self.assertEqual((await c.line()).split("\t")[:2], ["ERROR", "PROTOCOL"])    # 61 seconds: too late

    async def test_a_token_from_a_listed_gateway_changes_nothing(self):
        token = await self.check(gateway=GATEWAY)
        c = await self.raw(proxy_header(token=token) + b"PARLORNET/1\r\n")
        self.assertTrue((await c.line()).startswith("PARLORNET/1\t"))
        self.assertEqual(self.newest().cls, A.DIALIN)

    async def test_no_header_is_the_default_class(self):
        c = await self.raw(b"PARLORNET/1\r\n")
        await c.line()
        self.assertEqual((self.newest().cls, self.newest().meter), (A.DEFAULT, None))


if __name__ == "__main__":
    unittest.main()
