"""The services list (docs/protocol.md, Protocols): server extensions declare their service (SERVICE) on the
extension channel, and the core lists what is connected (SERVICES) with its own PARLORNET/1, the docs site's
address (the reserved key DOCS), the terms page (TERMS) and the sign-up question (AGREE). The web pages show no
list of protocols or ports: /protocols.htm has moved to the docs site's protocols reference.

    python3 -m unittest discover -s tests -p "test_protocols_list.py"
"""
import asyncio
import os
import re
import sys
import time
import unittest

from test_core import ROOT, adapter_args, free_port, make_keys
import procs
from test_adapters import Stack, spawn
from test_frontends import ExtClient, Refused
from wireclient import Client

sys.path.insert(0, ROOT)
from adapters import declare  # noqa: E402
from adapters.common import CoreClient  # noqa: E402
from parlord import DOCS_URL, frontends, sitetext  # noqa: E402
from parlord.core import NATIVE_PROTOCOL, Server  # noqa: E402
from speed import slow  # noqa: E402

TERMS_PAGE = "<title>Terms and privacy</title>\n<h1>Terms</h1><p>Be kind to the other players.</p>\n"


def T(*fields):
    """A line of these fields, joined as the wire joins them."""
    return "\t".join(str(f) for f in fields)


def code(out):
    """ERROR and its code, from the first line of a reply."""
    return out[0].split("\t")[:2]


class Declarations(unittest.IsolatedAsyncioTestCase):
    """The core's side, in process: an extension channel and the public port."""

    async def asyncSetUp(self):
        self.keys = make_keys("ios", "web")
        self.srv = Server(os.path.join(ROOT, "plugins"), "test", ":memory:", "none")
        self.srv.keyring = frontends.Keyring(self.keys)
        self.fe = await asyncio.start_server(self.srv.handle_frontend, "127.0.0.1", 0)
        self.pub = await asyncio.start_server(self.srv.handle, "127.0.0.1", 0)
        self.srv.public_port = self.pub.sockets[0].getsockname()[1]
        self.held = []

    async def asyncTearDown(self):
        for c in self.held:
            c.close()
        self.fe.close()
        self.pub.close()

    async def ext(self, name="ios"):
        c = await ExtClient.connect(self.fe.sockets[0].getsockname()[1], os.path.join(self.keys, name + ".key"))
        self.held.append(c)
        return c

    async def public(self, *requests):
        """Requests on the public port, each a tuple of fields -> every reply line."""
        c = await Client.connect(self.srv.public_port)
        out = []
        for fields in requests:
            out += await c.req(*fields)
        c.close()
        return out

    async def services(self):
        out = await (await self.ext("web")).req("SERVICES")
        self.assertEqual(out[-1], "OK")
        return out[:-1]

    async def declare(self, c, key, port, name, desc=None):
        out = await c.req(*(["SERVICE", key, port, name] + ([desc] if desc else [])))
        self.assertEqual(out, ["OK"], out)

    @staticmethod
    def own(port):
        return T("SERVICE", "PARLORNET/1", port, "ParlorNet protocol (PARLORNET/1)", NATIVE_PROTOCOL[2])

    async def test_declare_list_and_leave(self):
        port = self.srv.public_port
        self.assertEqual(await self.services(), [T("SERVICE", "DOCS", 0, DOCS_URL), self.own(port)])
        ios = await self.ext("ios")
        await self.declare(ios, "IOS", 6503, "Internet Othello Server (IOS)")
        web = await self.ext("web")
        await self.declare(web, "HTTP", 6500, "HTTP and HTML 3.2")
        got = await self.services()
        rows = [l.split("\t") for l in got if l.split("\t")[1] not in ("DOCS", "TERMS", "AGREE")]
        ports = [int(r[2]) for r in rows]
        self.assertEqual(ports, sorted(ports))                   # by port
        self.assertEqual({r[1] for r in rows}, {"HTTP", "PARLORNET/1", "IOS"})
        self.assertEqual(len(rows[0]), 4)                        # no description given: none listed
        # the same list on the public port, before signing in
        self.assertEqual((await self.public(("SERVICES",)))[:-1], got)
        # declared again: the port and name change
        await self.declare(ios, "IOS", 6603, "IOS again")
        self.assertIn(T("SERVICE", "IOS", 6603, "IOS again"), await self.services())
        # the connection that declared it closes: it is gone
        ios.close()
        for _ in range(50):
            if not any("\tIOS\t" in l for l in await self.services()):
                break
            await asyncio.sleep(0.05)
        self.assertFalse([l for l in await self.services() if "\tIOS\t" in l])
        # two connections of the same key and port: listed once
        a, b = await self.ext("web"), await self.ext("web")
        await self.declare(a, "TELNET", 6502, "Telnet")
        await self.declare(b, "TELNET", 6502, "Telnet")
        got = await self.services()
        self.assertEqual([l for l in got if l.startswith("SERVICE\tTELNET")], [T("SERVICE", "TELNET", 6502, "Telnet")])

    async def test_a_description_comes_with_the_line_or_in_a_request_of_its_own(self):
        ios = await self.ext("ios")
        await self.declare(ios, "IOS", 6503, "IOS", "Reversi for old clients")        # fits the line
        self.assertIn(T("SERVICE", "IOS", 6503, "IOS", "Reversi for old clients"), await self.services())
        # a name and a description that fit one line of 127 characters come in one request
        name, desc = "Internet Othello Server (IOS)", "Reversi for clients of the Internet Othello Server"
        await self.declare(ios, "IOS", 6503, name, desc)
        self.assertIn(T("SERVICE", "IOS", 6503, name, desc), await self.services())
        # the longest name and description with a key of 11 characters do not fit one line (130 characters):
        # the description goes in a request of its own
        name, desc = "n" * 48, "d" * 56
        await self.declare(ios, "NETSPROCKET", 6504, name)
        self.assertEqual(await ios.req("SERVICE", "NETSPROCKET", "", "", desc), ["OK"])
        got = await self.services()
        self.assertIn(T("SERVICE", "NETSPROCKET", 6504, name), got)       # kept, but the line is too long for both
        self.assertEqual([d for k, p, n, d in self.srv.protocol_list() if k == "NETSPROCKET"], [desc])
        # declared again: the port and name change, the description stays
        await self.declare(ios, "NETSPROCKET", 6604, "NetBoxes again")
        self.assertEqual([d for k, p, n, d in self.srv.protocol_list() if k == "NETSPROCKET"], [desc])
        self.assertIn(T("SERVICE", "NETSPROCKET", 6604, "NetBoxes again", desc), await self.services())

    async def test_refusals(self):
        c = await self.ext()
        for fields in (("SERVICE",), ("SERVICE", "IOS"), ("SERVICE", "IOS", "6503"),
                       ("SERVICE", "ios", "6503", "lower case"), ("SERVICE", "IOS", "0", "zero"),
                       ("SERVICE", "IOS", "70000", "too big"), ("SERVICE", "IOS", "x", "name"),
                       ("SERVICE", "1OS", "6503", "digit first"), ("SERVICE", "ABCDEFGHIJKLM", "1", "thirteen"),
                       ("SERVICE", "IOS", "6503", "n" * 49), ("SERVICE", "DOCS", "1", "reserved"), ("SERVICE", "TERMS", "1", "reserved"),
                       ("SERVICE", "AGREE", "1", "reserved")):
            self.assertEqual(code(await c.req(*fields)), ["ERROR", "SYNTAX"], fields)
        self.assertEqual(code(await c.req("SERVICE", "NOPE", "", "", "text")), ["ERROR", "NOPROTO"])
        self.assertEqual(await c.req("SERVICE", "IOS", "6503", "x"), ["OK"])
        self.assertEqual(code(await c.req("SERVICE", "IOS", "", "", "d" * 57)), ["ERROR", "SYNTAX"])
        c = await self.ext("web")
        for k in ("A", "B", "C", "D"):
            self.assertEqual(await c.req("SERVICE", k, "1", "x"), ["OK"])
        self.assertEqual(code(await c.req("SERVICE", "E", "1", "x")), ["ERROR", "LIMIT"])
        self.assertEqual(await c.req("SERVICE", "A", "2", "again"), ["OK"])        # replacing one is not a new one
        out = await self.public(("SERVICE", "IOS", "6503", "x"))
        self.assertEqual(code(out), ["ERROR", "NOTFRONTEND"], out)

    async def test_docs_url_setting(self):
        """site.docs_url: the setting, cleared with "" (no DOCS line), always ending with /, and never an address
        that is not one."""
        self.srv.set_setting("site.docs_url", "https://docs.example.org/parlor")
        self.assertEqual((await self.services())[0], T("SERVICE", "DOCS", 0, "https://docs.example.org/parlor/"))
        self.srv.set_setting("site.docs_url", "")
        self.assertFalse([l for l in await self.services() if l.startswith("SERVICE\tDOCS")])
        for bad in ("not an address", "ftp:/x", "https://" + "x" * 110):
            self.srv.set_setting("site.docs_url", bad)
            self.assertFalse([l for l in await self.services() if l.startswith("SERVICE\tDOCS")], bad)
        self.srv.set_setting("site.docs_url", None)
        self.assertEqual((await self.services())[0], T("SERVICE", "DOCS", 0, DOCS_URL))

    async def test_terms_page(self):
        """The core reads the terms and privacy page itself (--terms), so it needs no word from the web
        extension. SERVICES has a TERMS line with the page's address in the web site's while the core has the
        page and the web site has an address, and terms_page_missing() is False while the core has the page."""
        self.assertTrue(self.srv.terms_page_missing())
        self.assertFalse([l for l in await self.services() if l.startswith("SERVICE\tTERMS")])
        self.srv.default_terms = TERMS_PAGE
        self.assertFalse(self.srv.terms_page_missing())
        web = await self.ext("web")
        await self.declare(web, "HTTP", 6500, "HTTP and HTML 3.2")
        self.assertIn(T("SERVICE", "TERMS", 0, "http://test:6500/terms.htm"), await self.services())
        self.assertIn(T("SERVICE", "TERMS", 0, "http://test:6500/terms.htm"),
                      await self.public(("SERVICES",)))                                  # before signing in
        self.srv.set_setting("web.public_url", "https://games.example.org")
        self.assertIn(T("SERVICE", "TERMS", 0, "https://games.example.org/terms.htm"), await self.services())
        self.srv.set_setting("web.public_url", "https://games.example.org/")
        self.assertIn(T("SERVICE", "TERMS", 0, "https://games.example.org/terms.htm"), await self.services())
        self.assertEqual(len([l for l in await self.services() if l.startswith("SERVICE\tTERMS")]), 1)
        # TRM is not a request any more
        self.assertEqual(code(await web.req("TRM")), ["ERROR", "UNKNOWN"])
        self.assertEqual(code(await self.public(("TRM",))), ["ERROR", "UNKNOWN"])
        # the web extension going away changes nothing: the core has the page
        web.close()
        await asyncio.sleep(0.2)
        self.assertFalse(self.srv.terms_page_missing())
        self.assertIn(T("SERVICE", "TERMS", 0, "https://games.example.org/terms.htm"), await self.services())
        self.srv.default_terms = ""
        self.assertTrue(self.srv.terms_page_missing())
        self.assertFalse([l for l in await self.services() if l.startswith("SERVICE\tTERMS")])

    async def test_the_core_hashes_the_terms_page_itself(self):
        title, body = sitetext.split_title(TERMS_PAGE)
        self.srv.default_terms = TERMS_PAGE
        exists, url, hashed, lines = self.srv.terms_info()
        self.assertTrue(exists)
        self.assertEqual(hashed, sitetext.terms_hash(title, body))
        self.assertRegex(hashed, r"^[0-9a-f]{12}\Z")
        self.assertEqual(await (await self.ext("web")).req("GET", "terms"),
                         [T("TEXT", l) if l else "TEXT" for l in lines()] + ["OK"])
        self.srv.default_terms = TERMS_PAGE.replace("kind", "fair")
        self.assertNotEqual(self.srv.terms_info()[2], hashed)



class ExtensionSide(unittest.IsolatedAsyncioTestCase):
    """The extensions' side of the declarations (adapters/declare.py)."""

    async def asyncSetUp(self):
        self.keys = make_keys("ios", "web")
        self.srv = Server(os.path.join(ROOT, "plugins"), "test", ":memory:", "none")
        self.srv.keyring = frontends.Keyring(self.keys)
        self.fe = await asyncio.start_server(self.srv.handle_frontend, "127.0.0.1", 0)
        self.pub = await asyncio.start_server(self.srv.handle, "127.0.0.1", 0)
        self.srv.public_port = self.pub.sockets[0].getsockname()[1]
        self.held = []

    async def asyncTearDown(self):
        for c in self.held:
            c.close()
        self.fe.close()
        self.pub.close()

    async def ext(self, name="ios"):
        c = await CoreClient.connect("127.0.0.1", self.fe.sockets[0].getsockname()[1],
                                     os.path.join(self.keys, name + ".key"))
        self.held.append(c)
        return c

    async def services(self):
        data, final = await (await self.ext("web")).req("SERVICES")
        self.assertEqual(final, "OK")
        return data

    async def test_keep_declared(self):
        """The extension's side (adapters/declare.py): it declares, and the core lists it while it runs."""
        task = asyncio.ensure_future(declare.keep_declared(
            "127.0.0.1", self.fe.sockets[0].getsockname()[1], [("FIBS", 6505, "FIBS", "Backgammon")],
            os.path.join(self.keys, "ios.key"), every=0.2, retry=0.1))
        try:
            for _ in range(100):
                if T("SERVICE", "FIBS", 6505, "FIBS", "Backgammon") in await self.services():
                    break
                await asyncio.sleep(0.05)
            self.assertIn(T("SERVICE", "FIBS", 6505, "FIBS", "Backgammon"), await self.services())
            await asyncio.sleep(0.5)                                   # declared again: still one
            self.assertEqual(len([l for l in await self.services() if l.startswith("SERVICE\tFIBS\t")]), 1)
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        for _ in range(50):
            if not any("FIBS" in l for l in await self.services()):
                break
            await asyncio.sleep(0.05)
        self.assertFalse([l for l in await self.services() if "FIBS" in l])

    def test_the_requests(self):
        self.assertEqual(declare.requests([("IOS", 6503, "N", "")]), [["SERVICE", "IOS", "6503", "N"]])
        self.assertEqual(declare.requests([("IOS", 6503, "N", "What it does")]),
                         [["SERVICE", "IOS", "6503", "N", "What it does"]])

    def test_a_description_that_does_not_fit_goes_in_a_request_of_its_own(self):
        name, desc = "n" * 48, "d" * 56
        self.assertEqual(declare.requests([("NETSPROCKET", 6503, name, desc)]),
                         [["SERVICE", "NETSPROCKET", "6503", name], ["SERVICE", "NETSPROCKET", "", "", desc]])
        self.assertEqual(declare.requests([("IOS", 6503, name, desc)]), [["SERVICE", "IOS", "6503", name, desc]])
        for fields in declare.requests([("IOS", 6503, "n" * 20, "d" * 40)]):
            self.assertLessEqual(len("\t".join(fields)), 127)

    async def test_a_long_declaration_reaches_the_core_whole(self):
        name, desc = "n" * 48, "d" * 56
        task = asyncio.ensure_future(declare.keep_declared(
            "127.0.0.1", self.fe.sockets[0].getsockname()[1], [("NETSPROCKET", 6506, name, desc)],
            os.path.join(self.keys, "ios.key"), every=5, retry=0.1))
        try:
            for _ in range(100):
                if any(l.startswith("SERVICE\tNETSPROCKET\t") for l in await self.services()):
                    break
                await asyncio.sleep(0.05)
            await asyncio.sleep(0.2)
            data = await self.services()
            self.assertIn(T("SERVICE", "NETSPROCKET", 6506, name), data)          # too long for the description to follow
            self.assertEqual({k: d for k, _, _, d in self.srv.protocol_list()}["NETSPROCKET"], desc)    # kept by the core
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)


@slow
class LiveList(Stack):
    """The running stack: the web and telnet extensions declare themselves and the core lists them (SERVICES) on its
    public port; a stopped extension leaves the list. The web pages show none of it."""

    def prl(self):
        """SERVICES on the core's public port, before signing in: (docs url, {key: (port, name, what)})."""
        import socket
        from adapters.common import parse_services
        s = socket.create_connection(("127.0.0.1", self.core), timeout=5)
        try:
            s.sendall(b"PARLORNET/1\r\nSERVICES\r\n")
            f = s.makefile("rb")
            f.readline()                    # the greeting
            lines = []
            while True:
                l = f.readline().decode("ascii").rstrip("\r\n")
                if l.split("\t")[0] in ("OK", "ERROR") or not l:
                    break
                lines.append(l)
        finally:
            s.close()
        got = parse_services(lines)
        return got["docs"], {k: (port, name, what) for k, port, name, what in got["list"]}

    def protocols_page(self, want, absent=()):
        """The core's list once every key in want shows (and none in absent): (docs url, rows)."""
        deadline = time.time() + 20
        while True:
            url, rows = self.prl()
            if set(want) <= set(rows) and not set(absent) & set(rows) or time.time() > deadline:
                return url, rows
            time.sleep(0.3)

    def test_the_live_list(self):
        from adapters import telnet, web
        url, rows = self.protocols_page(("HTTP", "TELNET", "PARLORNET/1"))
        self.assertEqual(url, DOCS_URL)
        self.assertEqual(rows["HTTP"][:2], (self.web_port, web.PROTOCOL[1]))       # a description only if it fits
        self.assertEqual(rows["TELNET"][:2], (self.tel_port, telnet.PROTOCOL[1]))
        self.assertEqual(rows["PARLORNET/1"][0], self.core)
        for key in ("IOS", "FIBS", "OUTLAND"):            # not connected: not listed
            self.assertNotIn(key, rows)
        ports = [r[0] for r in rows.values()]
        self.assertEqual(ports, sorted(ports))
        # the web pages list none of it: the old Protocols page is the docs site's reference now
        st, loc, _, _ = self.get("/protocols.htm")
        self.assertEqual((st, loc), (301, DOCS_URL + "protocols.html"))
        welcome = re.sub(r"<[^>]+>", "", self.get("/welcome.htm")[3])
        for key, (port, _, _) in rows.items():
            self.assertNotIn(str(port), welcome, key)

    def test_an_extension_that_stops_leaves_the_list(self):
        port = free_port()
        keys = make_keys("ios")
        for f in os.listdir(keys):              # enroll it with the stack's core
            os.replace(os.path.join(keys, f), os.path.join(self.keys, f))
        ios = spawn(*adapter_args("adapters.ios", port, self.fe, self.keys, "ios"), "--public-port", "7503")
        try:
            _, rows = self.protocols_page(("IOS",))
            self.assertEqual(rows["IOS"][0], 7503)            # the port players connect to
        finally:
            procs.stop(ios)
        _, rows = self.protocols_page((), ("IOS",))
        self.assertNotIn("IOS", rows)


if __name__ == "__main__":
    unittest.main()


class ReadingServices(unittest.TestCase):
    """adapters/common.py reads the reply to SERVICES."""

    LINES = [T("SERVICE", "DOCS", 0, "http://docs.example.org/"), T("SERVICE", "TERMS", 0, "http://games.example.org/terms.htm"),
             T("SERVICE", "AGREE", 0, "13,terms"), T("SERVICE", "HTTP", 6500, "HTTP and HTML 3.2", "HTML 3.2 pages"),
             T("SERVICE", "IOS", 6503, "Internet Othello Server (IOS)")]

    def test_the_reserved_lines_and_the_services(self):
        from adapters.common import parse_services
        got = parse_services(self.LINES)
        self.assertEqual((got["docs"], got["terms"], got["agree"]),
                         ("http://docs.example.org/", "http://games.example.org/terms.htm", "13,terms"))
        self.assertEqual(got["list"], [("HTTP", 6500, "HTTP and HTML 3.2", "HTML 3.2 pages"),
                                       ("IOS", 6503, "Internet Othello Server (IOS)", "")])

    def test_what_is_missing_is_empty(self):
        from adapters.common import agreement_of, parse_services, terms_of
        got = parse_services([T("SERVICE", "IOS", 6503, "N")])
        self.assertEqual((got["docs"], got["terms"], got["agree"]), ("", "", ""))
        self.assertEqual(terms_of([]), "")
        self.assertIsNone(agreement_of([]))
        self.assertEqual(terms_of(self.LINES), "http://games.example.org/terms.htm")
        self.assertEqual(agreement_of(self.LINES).age, 13)

    def test_where_words_from_the_ports(self):
        from adapters.common import Where
        self.assertEqual(Where.words("games.example.org", {"HTTP": 6500, "TELNET": 6502}),
                         "on the web (http://games.example.org:6500/) or by telnet (games.example.org port 6502)")
        self.assertEqual(Where.words("games.example.org", {}), Where.PLAIN)

    def test_more_tables_reads_the_final_line(self):
        from adapters.common import more_tables
        self.assertEqual(more_tables("MORE\t7"), 7)
        self.assertEqual(more_tables("OK"), 0)
        self.assertEqual(more_tables("MORE"), 0)


class DeclaredLengths(unittest.TestCase):
    def test_every_extension_declaration_fits_the_core(self):
        """Each server extension's PROTOCOL (key, name, description) fits the core's SERVICE limits, so the
        core never refuses a declaration."""
        import importlib
        from adapters import catalog
        from parlord import core
        for name, module, _, _ in catalog.ADAPTERS:
            proto = getattr(importlib.import_module(module), "PROTOCOL", None)
            if proto is None:
                continue
            self.assertLessEqual(len(proto[2]), core.PROTO_DESC_LEN, name)
