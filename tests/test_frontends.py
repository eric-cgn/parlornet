"""The frontend channel (docs/security-design.md): TLS 1.3 with a pre-shared
key per frontend; SESSION only there; enroll, rotate and revoke."""
import asyncio
import os
import ssl
import subprocess
import sys
import time
import unittest

import procs
from test_core import ROOT, Client, free_port, make_keys

sys.path.insert(0, ROOT)
from parlord import frontends  # noqa: E402


class Refused(Exception):
    """The core did not take the key, or the client has no usable key."""


class ExtClient(Client):
    """A server extension's connection to the core: TLS 1.3 with the extension's key, then the same lines as
    the public port (tests/wireclient.py). The tests of the extension channel use it, so they need no
    extension. sid is the session id that the last sign-in gave."""

    sid = None

    @classmethod
    async def connect(cls, port, key_path, host="127.0.0.1"):
        try:
            ident, _, key = frontends.read_key(key_path)
        except (OSError, ValueError) as e:
            raise Refused("cannot read the key %s: %s" % (key_path, e))
        try:
            r, w = await asyncio.wait_for(asyncio.open_connection(
                host, port, ssl=frontends.client_context(ident, key), server_hostname="parlord"), 10)
        except (ssl.SSLError, ConnectionError, asyncio.IncompleteReadError) as e:
            raise Refused("the core refused the key (%s)" % (getattr(e, "reason", None) or type(e).__name__))
        so = w.get_extra_info("ssl_object")
        if so is None or so.version() != "TLSv1.3" or not so.session_reused:
            w.close()
            raise Refused("the channel is not TLS 1.3 with the key")
        c = cls(r, w)
        c.greeting = await c.line()
        return c

    async def line(self, timeout=5):
        raw = await asyncio.wait_for(self.r.readline(), timeout)
        if not raw:
            raise EOFError("the core closed the connection")
        return raw.decode().rstrip("\r\n")

    async def signin(self, name):
        """SIGNIN, and REGISTER for a new name (sign-in none) -> the reply's lines. The session id is in sid."""
        out = await super().signin(name)
        f = out[-1].split("\t")
        self.sid = f[1] if f[0] == "OK" and len(f) > 1 else None
        return out

    async def resume(self, sid):
        """SESSION -> the player's name. Raises Refused when the core says no."""
        out = await self.req("SESSION", sid)
        f = out[-1].split("\t")
        if f[0] != "OK" or len(f) < 2:
            raise Refused(out[-1])
        self.sid = sid
        return f[1]

    async def prefs(self):
        """PREFS LIST -> {key: value}. Raises Refused when the core says no."""
        out = await self.req("PREFS", "LIST")
        if out[-1] != "OK":
            raise Refused(out[-1])
        return dict(l.split("\t")[1:3] for l in out[:-1] if l.startswith("PREF\t"))

    async def pref_get(self, key):
        out = await self.req("PREFS", "GET", key)
        if out[-1] != "OK":
            raise Refused(out[-1])
        got = [l.split("\t") for l in out[:-1] if l.startswith("PREF\t")]
        return got[0][2] if got else None

    async def pref_set(self, key, value):
        out = await self.req("PREFS", "SET", key, value)
        if out[-1] != "OK":
            raise Refused(out[-1])

    async def pref_del(self, key):
        out = await self.req("PREFS", "DELETE", key)
        if out[-1] != "OK":
            raise Refused(out[-1])


class Channel(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.keys = make_keys("web", "telnet")
        frontends.write_key(self.keys, "boss", "admin")
        self.port, self.fe = free_port(), free_port()
        self.proc = procs.spawn("parlord", "--port", self.port, "--frontend-port", self.fe, "--keys", self.keys,
                                "--auth", "none", "--sweep", "0.3", "--rate", "1000", "--burst", "1000",
                                stderr=subprocess.DEVNULL)
        self.addCleanup(procs.stop, self.proc)
        self.banner = self.proc.first

    def key(self, name):
        return os.path.join(self.keys, name + ".key")

    async def fe_client(self, name="web"):
        return await ExtClient.connect(self.fe, self.key(name))

    async def test_tls13_with_the_key_and_nothing_else(self):
        self.assertIn("extensions on 127.0.0.1:%d (TLS 1.3, 3 enrolled)" % self.fe, self.banner)
        c = await self.fe_client()
        so = c.w.get_extra_info("ssl_object")
        self.assertEqual(so.version(), "TLSv1.3")
        self.assertTrue(so.session_reused)                     # the PSK was used
        self.assertTrue(c.greeting.startswith("PARLORNET/1\t"))
        c.close()
        # a wrong key, an unknown name, an admin key on the frontend listener: no handshake
        wrong = os.path.join(self.keys, "wrong")
        os.makedirs(wrong)
        frontends.write_key(wrong, "web", "frontend")
        frontends.write_key(wrong, "stranger", "frontend")
        for path in (os.path.join(wrong, "web.key"), os.path.join(wrong, "stranger.key"), self.key("boss")):
            with self.assertRaises(Refused):
                await ExtClient.connect(self.fe, path)
        # plain text gets nothing at all
        r, w = await asyncio.open_connection("127.0.0.1", self.fe)
        w.write(b"SIGNIN\teve\r\nSESSION\tAAAAAAAAAAAAAAAAAAAAAA\r\n")
        await w.drain()
        self.assertEqual(await asyncio.wait_for(r.read(100), 12), b"")
        w.close()
        # TLS without the key (a certificate-less client offering no PSK) is refused too
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        ctx.check_hostname, ctx.verify_mode = False, ssl.CERT_NONE
        with self.assertRaises((ssl.SSLError, ConnectionError)):
            await asyncio.wait_for(asyncio.open_connection("127.0.0.1", self.fe, ssl=ctx), 5)
        # no frontend key: the client refuses to connect at all
        with self.assertRaises(Refused):
            await ExtClient.connect(self.fe, os.path.join(self.keys, "nonexistent.key"))

    async def test_ses_only_on_the_channel(self):
        c = await self.fe_client()
        await c.signin("ann")
        sid = c.sid
        self.assertRegex(sid, r"^[A-Za-z0-9_-]{22}$")
        c.close()
        p = await Client.connect(self.port)                    # the public port never resumes
        self.assertEqual((await p.req("SESSION", sid))[0].split("\t")[:2], ["ERROR", "NOTFRONTEND"])
        self.assertEqual(await p.signin("ann"), ["OK\t-"])      # and never shows a session id
        d = await self.fe_client()
        self.assertEqual(await d.resume(sid), "ann")
        self.assertEqual((await d.req("LIST"))[-1], "OK")
        d.close()
        t = await self.fe_client("telnet")                     # another frontend's session: no
        with self.assertRaises(Refused):
            await t.resume(sid)
        t.close()

    async def test_rotate_and_remove_close_connections(self):
        c = await self.fe_client("telnet")
        await c.signin("bea")
        self.assertEqual(frontends.main(["--keys", self.keys, "rotate", "telnet"]), 0)
        with self.assertRaises((Refused, OSError, EOFError, asyncio.TimeoutError)):
            for _ in range(20):
                await c.req("LIST")
                await asyncio.sleep(0.2)
        d = await self.fe_client("telnet")                     # the new key works
        d.close()
        e = await self.fe_client("web")
        self.assertEqual(frontends.main(["--keys", self.keys, "remove", "web"]), 0)
        with self.assertRaises((Refused, OSError, EOFError, asyncio.TimeoutError)):
            for _ in range(20):
                await e.req("LIST")
                await asyncio.sleep(0.2)
        with self.assertRaises(Refused):
            await ExtClient.connect(self.fe, os.path.join(self.keys, "telnet.key.gone"))


class KeyFiles(unittest.TestCase):
    def test_enrol(self):
        d = make_keys()
        path = frontends.write_key(d, "web", "frontend")
        self.assertEqual(os.stat(path).st_mode & 0o777, 0o600)
        name, role, key = frontends.read_key(path)
        self.assertEqual((name, role, len(key)), ("web", "frontend", 32))
        with self.assertRaises(FileExistsError):              # never overwritten by accident
            frontends.write_key(d, "web", "frontend")
        frontends.write_key(d, "web", "frontend", replace=True)
        self.assertNotEqual(frontends.read_key(path)[2], key)
        for bad in ("Web", "a b", "", "x" * 40, "../x"):
            with self.assertRaises(ValueError):
                frontends.write_key(d, bad, "frontend")
        with open(path) as f:
            self.assertNotIn("\n\n", f.read())
        out = subprocess.run([sys.executable, "-m", "parlord.frontends", "--keys", d, "add", "web", "ios"],
                             cwd=ROOT, capture_output=True, text=True).stdout
        self.assertIn("web: already enrolled", out)
        self.assertIn("ios: enrolled as frontend", out)
        self.assertNotIn(open(os.path.join(d, "ios.key")).read().split()[-1], out)   # the key is never printed
        self.assertEqual(sorted(frontends.Keyring(d).load()), ["ios", "web"])
        time.sleep(0.01)


if __name__ == "__main__":
    unittest.main()
