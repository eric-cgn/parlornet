"""A session and its poller share one connection to the core. A request that starts before the reply to the
one before it has come makes the second reader fail ("readuntil() called while another coroutine is already
waiting") and ends the session. These tests run a player's command at the same moment as another request, over
a real stream to a small stand-in for the core that answers slowly, so a request that is not held back fails the
way it did for a player."""
import asyncio
import os
import sys
import unittest
from types import SimpleNamespace

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from adapters import awale, batnav, chatcmd, fibs, netluff, networdz, worthy  # noqa: E402
from adapters.common import CoreClient  # noqa: E402

DELAY = 0.05


class StandInCore:
    """Reads a request line, waits, and answers it: a TEXT line and OK for GET, OK for the rest."""

    def __init__(self):
        self.server = None
        self.asked = []

    async def start(self):
        self.server = await asyncio.start_server(self.serve, "127.0.0.1", 0)
        return self.server.sockets[0].getsockname()[1]

    async def serve(self, r, w):
        try:
            while True:
                line = await r.readline()
                if not line:
                    return
                self.asked.append(line.decode().strip())
                await asyncio.sleep(DELAY)
                if line.startswith(b"GET\t"):
                    w.write(b"TEXT\tHello\r\n")
                w.write(b"OK\r\n")
                await w.drain()
        except ConnectionError:
            pass
        finally:
            w.close()

    async def stop(self):
        self.server.close()
        await self.server.wait_closed()


class Writer:
    def get_extra_info(self, name, default=None):
        return default

    def is_closing(self):
        return True

    def write(self, data):
        pass

    async def drain(self):
        pass

    def close(self):
        pass


class Overlap(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.stand = StandInCore()
        port = await self.stand.start()
        r, w = await asyncio.open_connection("127.0.0.1", port, limit=4096)
        self.core = CoreClient(r, w)
        self.addAsyncCleanup(self.stand.stop)
        self.addAsyncCleanup(self.close_core)

    async def close_core(self):
        self.core.close()

    async def overlap(self, command, poller):
        """The command and the poller's request start together. Neither may fail, and the core must see both."""
        await asyncio.gather(command, poller)

    async def test_requests_on_one_connection_go_one_after_the_other(self):
        results = await asyncio.gather(self.core.req("GET", "motd"), self.core.req("INVITATIONS"),
                                       self.core.req("SERVICES"), self.core.motd())
        self.assertEqual([r[1] for r in results[:3]], ["OK"] * 3)
        self.assertEqual(results[3], ["Hello"])
        self.assertEqual(self.stand.asked, ["GET\tmotd", "INVITATIONS", "SERVICES", "GET\tmotd"])

    async def test_batnav_motd_and_the_poller(self):
        said = []
        s = batnav.Session(SimpleNamespace(), None, Writer())
        s.core = self.core

        async def say(lines):
            said.append(lines)
        s.say = say
        rec = batnav.Record(batnav.BNMSG, 0, 0, 0, batnav.text_msg("/motd"))
        await self.overlap(s.typed(rec), s.req("INVITATIONS"))
        self.assertTrue(said)
        self.assertIn("GET\tmotd", self.stand.asked)

    async def test_batnav_terms_and_the_poller(self):
        s = batnav.Session(SimpleNamespace(), None, Writer())
        s.core = self.core
        s.say = lambda lines: asyncio.sleep(0)
        rec = batnav.Record(batnav.BNMSG, 0, 0, 0, batnav.text_msg("/terms"))
        await self.overlap(s.typed(rec), s.req("INVITATIONS"))
        self.assertIn("GET\tterms", self.stand.asked)

    async def test_awale_motd_and_the_poller(self):
        said = []
        s = awale.Session(SimpleNamespace(), None, Writer())
        s.core = self.core

        async def say(lines):
            said.append(lines)
        s.say = say
        await self.overlap(s.before_signin(chatcmd.parse("/motd")), s.req("INVITATIONS"))
        self.assertTrue(said)
        self.assertIn("GET\tmotd", self.stand.asked)

    async def test_awale_terms_and_the_poller(self):
        s = awale.Session(SimpleNamespace(), None, Writer())
        s.core = self.core
        s.say = lambda lines: asyncio.sleep(0)
        await self.overlap(s.before_signin(chatcmd.parse("/terms")), s.req("INVITATIONS"))
        self.assertIn("GET\tterms", self.stand.asked)

    async def test_fibs_motd_and_the_poller(self):
        said = []
        s = fibs.Session(SimpleNamespace(), SimpleNamespace(w=Writer()), ("127.0.0.1", 1))
        s.core = self.core

        async def send(lines, prompt=True):
            said.append(lines)
        s.send = send
        await self.overlap(s.cmd_motd([], "motd"), s.core_req("INVITATIONS"))
        self.assertTrue(said)
        self.assertIn("GET\tmotd", self.stand.asked)

    async def chat_motd_and_the_poller(self, session, line="/motd"):
        said = []
        s = session
        s.core = self.core

        async def say(lines):
            said.append(lines)
        s.say = say
        await self.overlap(s.chat(line), s.req("INVITATIONS"))
        self.assertTrue(said)
        self.assertIn("GET\tmotd", self.stand.asked)

    async def test_networdz_motd_and_the_poller(self):
        await self.chat_motd_and_the_poller(networdz.Guest(SimpleNamespace(), None, Writer(), None))

    async def test_netluff_motd_and_the_poller(self):
        session = netluff.Session(SimpleNamespace(), None, Writer())
        session.nick = "mac"
        await self.chat_motd_and_the_poller(session, "mac: /motd")

    async def test_worthy_motd_and_the_poller(self):
        await self.chat_motd_and_the_poller(worthy.Session(SimpleNamespace(), None, Writer()))


if __name__ == "__main__":
    unittest.main()
