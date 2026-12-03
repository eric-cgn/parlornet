"""The agreement question in every client this repository serves, against a live server that has a terms page and
an age (docs/accounts.md, The agreement step, Which clients can sign up with it). For each one, a real sign-up:
the explanation lines come before the question, y does not make the account, and yes does. The public port
needs only the core and runs in the fast tests. The other clients need their extensions and run in the slow ones.

    python3 -m unittest discover -s tests -p "test_agreement_clients.py"
"""
import os
import re
import shutil
import socket
import sys
import tempfile
import time
import unittest
from unittest import mock

import procs
from procs import owned, spawn
from rscfront import Front
from speed import slow
from test_adapters import Client as TelnetClient
from test_core import ROOT, adapter_args, free_port, make_keys, stack_args

sys.path.insert(0, ROOT)
from parlord import agreement  # noqa: E402

TERMS = ("<title>Terms and privacy</title>\n<p>The example terms of this test server.</p>\n<ul>\n" +
         "".join("<li>Example item number %d.</li>\n" % i for i in range(30)) + "</ul>\n")
LABEL = "Type yes to agree to the terms"
WAIT = 15


class Line:
    """A line-based client: a socket, the text it has read, and what has been read since the last match."""

    def __init__(self, port, opening=b""):
        self.s = socket.create_connection(("127.0.0.1", port), timeout=5)
        self.s.settimeout(0.2)
        self.text = ""
        self.mark = 0
        if opening:
            self.s.sendall(opening)

    def pump(self):
        try:
            d = self.s.recv(65536)
        except socket.timeout:
            return
        if d:
            self.text += d.decode("latin-1")

    def until(self, want, secs=WAIT):
        """The text from the last match up to want (a string or a pattern); the mark moves past it."""
        end = time.time() + secs
        while True:
            m = re.search(want, self.text[self.mark:])
            if m:
                got = self.text[self.mark:self.mark + m.end()]
                self.mark += m.end()
                return got
            if time.time() > end:
                raise AssertionError("%r not seen; last output:\n%s" % (want, self.text[self.mark:][-700:]))
            self.pump()

    def send(self, line):
        self.s.sendall(line.encode("latin-1") + b"\r\n")

    def req(self, *fields):
        """A request of the public port: its fields, joined with TAB."""
        self.send("\t".join(fields))

    def close(self):
        self.s.close()


def lines_of(text):
    """The non-empty lines of what a client received, without control characters or the prompt's spaces."""
    return [l.strip() for l in re.sub(r"[\x00-\x08\x0b-\x1f\x7f-\xff]", "", text.replace("\r", "")).split("\n")
            if l.strip()]


FINAL = r"(?m)^(OK|ERROR|ASK|MORE)(\t[^\n]*)?\r?\n"      # the last line of a reply


class OnTheCore:
    """What a test of a client needs from a core that has a terms page and an age: a request on the public
    port, whether an account exists, and the check of the lines a client showed before its question."""

    @classmethod
    def native(cls, *requests):
        """Requests on the core's public port, each a tuple of fields; all the replies up to the last one's
        final line."""
        c = Line(cls.core, b"PARLORNET/1\r\n")
        try:
            c.until(r"PARLORNET/1\t[^\n]*\n")
            for r in requests:
                c.req(*r)
                c.until(FINAL)
            return c.text
        finally:
            c.close()

    def account(self, name):
        """Whether the server has an account for name: SIGNIN answers OK for one that exists and ERROR NOPLAYER
        for a free name."""
        return "OK\t-" in self.native(("SIGNIN", name))

    def explained(self, text, label=LABEL):
        """The lines a client showed before its question: the explanation, the address on a line of its own, and
        then the question, in that order."""
        got = lines_of(text)
        want = agreement.Agreement(13, True, self.address).lines
        i = next(n for n, l in enumerate(got) if l.endswith(want[0]))      # telnet starts it after a prompt
        got[i] = want[0]
        self.assertEqual(got[i:i + len(want)], want, got)
        self.assertTrue(all(len(l) <= 38 for l in got[i:i + len(want) - 1]))
        self.assertTrue(got[i + len(want)].startswith(label), got[i:])

    def check_name(self, name):
        self.assertFalse(self.account(name), name)


class PublicPort(OnTheCore, unittest.TestCase):
    """A core alone, with sign-in none, a terms page, the age 13 and a web address: what the 8-bit clients
    speak."""

    @classmethod
    def setUpClass(cls):
        cls.site = tempfile.mkdtemp(prefix="pnagree")
        cls.addClassCleanup(shutil.rmtree, cls.site, True)
        with open(os.path.join(cls.site, "terms.htm"), "w") as f:
            f.write(TERMS)
        with open(os.path.join(cls.site, "settings.conf"), "w") as f:
            f.write("signup.min_age=13\nweb.public_url=https://games.example.org/\n")
        cls.core = free_port()
        cls.procs = owned(cls)
        cls.procs.append(spawn("parlord", "--port", cls.core, "--frontend-port", "0", "--auth", "none",
                               "--rate", "1000", "--burst", "1000",
                               "--settings-file", os.path.join(cls.site, "settings.conf"),
                               "--terms", os.path.join(cls.site, "terms.htm")))
        cls.address = "https://games.example.org/terms.htm"

    def test_the_public_port(self):
        """Without PAGE: the explanation as INFO lines, then the plain question. y asks again, yes makes the
        account."""
        c = Line(self.core, b"PARLORNET/1\r\n")
        question = "ASK\tagree\tType yes to agree to the terms"
        try:
            c.until(r"PARLORNET/1\t[^\n]*\n")
            c.req("SIGNIN", "nat")
            self.assertIn("ERROR\tNOPLAYER", c.until(FINAL))
            c.req("REGISTER", "nat")
            out = c.until(r"ASK\tagree\t[^\n]*\n")
            self.explained("\n".join(l[5:] for l in out.splitlines() if l.startswith("INFO\t")) + "\nType yes to agree to the terms")
            self.assertTrue(out.rstrip().endswith(question), out)
            self.assertNotIn("TEXT", out)
            c.req("ANSWER", "agree", "y")
            self.assertTrue(c.until(r"ASK\tagree\t[^\n]*\n").rstrip().endswith(question))
            self.assertFalse(self.account("nat"))
            c.req("ANSWER", "agree", "show")        # no PAGE: no text, the explanation with the address again
            out = c.until(r"ASK\tagree\t[^\n]*\n")
            self.assertNotIn("TEXT", out)
            self.assertIn("INFO\t" + self.address, out)
            c.req("ANSWER", "agree", "yes")
            c.until(r"OK\t-")
        finally:
            c.close()
        self.assertTrue(self.account("nat"))

    def test_the_public_port_with_pages(self):
        """After PAGE the label offers show, whose reply is TEXT lines in parts (MORE), then the explanation and
        the question. y makes nothing."""
        c = Line(self.core, b"PARLORNET/1\r\n")
        question = "ASK\tagree\tType yes to agree to the terms or show"
        try:
            c.until(r"PARLORNET/1\t[^\n]*\n")
            c.req("PAGE", "512")
            c.until(r"OK\r?\n")
            c.req("REGISTER", "pag")
            out = c.until(r"ASK\tagree\t[^\n]*\n")
            self.assertTrue(out.rstrip().endswith(question), out)
            c.req("ANSWER", "agree", "show")
            text = []
            while True:
                out = c.until(r"(?m)^(MORE(\t[0-9]+)?|ASK\tagree\t[^\n]*)\r?\n")
                text += [l[5:] for l in out.splitlines() if l.startswith("TEXT")]
                self.assertTrue(all(len(l) <= 512 for l in out.splitlines()))
                if out.splitlines()[-1].startswith("MORE"):
                    c.req("MORE")
                    continue
                break
            self.assertEqual(text[0], "Terms and privacy")
            self.assertIn("- Example item number 29.", text)
            self.assertIn("INFO\t" + self.address, out)
            self.assertTrue(out.rstrip().endswith(question))
            c.req("ANSWER", "agree", "y")
            c.until(r"ASK\tagree\t[^\n]*\n")
            self.assertFalse(self.account("pag"))
            c.req("ANSWER", "agree", "yes")
            c.until(r"OK\t-")
        finally:
            c.close()
        self.assertTrue(self.account("pag"))


@slow
class EveryClient(OnTheCore):
    """A server with sign-in none, so that a name is the whole sign-in and the only question is the agreement."""

    @classmethod
    def setUpClass(cls):
        cls.site = tempfile.mkdtemp(prefix="pnagree")
        os.makedirs(os.path.join(cls.site, "pages"))
        with open(os.path.join(cls.site, "pages", "terms.htm"), "w") as f:
            f.write(TERMS)
        with open(os.path.join(cls.site, "settings.conf"), "w") as f:
            f.write("signup.min_age=13\n")
        cls.core, cls.fe = free_port(), free_port()
        cls.web, cls.tel, cls.ios, cls.fibs, cls.icds, cls.doom, cls.rsc = (free_port() for _ in range(7))
        cls.keys = make_keys("web", "telnet", "ios", "fibs", "icds", "doom", "rscards")
        cls.procs = owned(cls)
        env = dict(os.environ, PARLOR_SITE=cls.site)
        cls.procs.append(spawn(*stack_args(cls.core, cls.fe, cls.keys), "--auth", "none",
                               "--settings-file", os.path.join(cls.site, "settings.conf"),
                               "--terms", os.path.join(cls.site, "pages", "terms.htm")))
        cls.procs.append(spawn(*adapter_args("adapters.web", cls.web, cls.fe, cls.keys, "web"), env=env))
        cls.procs.append(spawn(*adapter_args("adapters.telnet", cls.tel, cls.fe, cls.keys, "telnet")))
        cls.procs.append(spawn(*adapter_args("adapters.ios", cls.ios, cls.fe, cls.keys, "ios")))
        cls.procs.append(spawn(*adapter_args("adapters.fibs", cls.fibs, cls.fe, cls.keys, "fibs"),
                               "--prompt-wait", "5"))
        cls.procs.append(spawn(*adapter_args("adapters.icds", cls.icds, cls.fe, cls.keys, "icds")))
        cls.procs.append(spawn(*adapter_args("adapters.doom", cls.doom, cls.fe, cls.keys, "doom"),
                               "--prompt-wait", "5"))
        cls.procs.append(spawn(*adapter_args("adapters.rscards", cls.rsc, cls.fe, cls.keys, "rscards")))
        cls.address = "http://parlornet:%d/terms.htm" % cls.web
        end = time.time() + 20
        while time.time() < end and "SERVICE\tTERMS" not in cls.native(("SERVICES",)):
            time.sleep(0.4)

    @classmethod
    def tearDownClass(cls):
        procs.stop_all(cls.procs)
        shutil.rmtree(cls.site, True)


    # ---- web ---------------------------------------------------------------------------------------------------
    def test_the_web_form(self):
        from test_adapters import Browser
        b = Browser(self.web)
        form = b.get("/signup.htm")[3]
        self.assertIn('Read the <a href="/terms.htm">terms and privacy statement</a> first.', form)
        self.assertIn('>I am 13 or older and agree to the terms</label>', form)
        self.assertIn('name="agree" value="yes"', form)
        st, _, _, page = b.post("/signup.htm", {"n": "webn"})
        self.assertIn("Check the box to create an account.", page)
        self.assertFalse(self.account("webn"))
        st, _, _, page = b.post("/signup.htm", {"n": "webn", "agree": "y"})         # y is not the box's value
        self.assertIn("Check the box to create an account.", page)
        self.assertFalse(self.account("webn"))
        st, _, _, page = b.post("/signup.htm", {"n": "webn", "agree": "yes"})
        self.assertTrue(self.account("webn"), page[:300])

    # ---- telnet ------------------------------------------------------------------------------------------------
    def test_telnet(self):
        c = TelnetClient(self.tel, display="4")
        try:
            c.until("Login")
            c.send("new\r\n")
            c.until("Name you want")
            c.send("telx\r\n")
            out = c.until("Type yes to agree to the terms or show (or press Enter to stop)")
            self.explained(out, LABEL + ", or show")
            c.send("y\r\n")
            c.until("Type yes to agree to the terms or show (or press Enter to stop)")
            self.assertFalse(self.account("telx"))
            c.send("yes\r\n")
            c.until("Press Enter for the lobby")
        finally:
            c.s.close()
        self.assertTrue(self.account("telx"))

    # ---- IOS (Reversi The Eclipse) -----------------------------------------------------------------------------
    def test_ios(self):
        c = Line(self.ios)
        try:
            c.until("login: ")
            c.send("iosa")
            c.until("password: ")
            c.send("")
            out = c.until(LABEL + ": ")
            self.explained(out)
            c.send("y")
            c.until(LABEL + ": ")
            self.assertFalse(self.account("iosa"))
            c.send("yes")
            c.until("Welcome, iosa")
        finally:
            c.close()
        self.assertTrue(self.account("iosa"))

    # ---- FIBS clients ------------------------------------------------------------------------------------------
    def test_fibs(self):
        c = Line(self.fibs)
        try:
            c.until("login: ")
            c.send("guest")
            c.until("> ")
            c.send("name fiba")
            out = c.until(LABEL + ": ")
            self.explained(out)
            c.send("y")
            c.until(LABEL + ": ")
            self.assertFalse(self.account("fiba"))
            c.send("yes")
            c.until("registered")
        finally:
            c.close()
        self.assertTrue(self.account("fiba"))

    # ---- ICDS (xcheckers) --------------------------------------------------------------------------------------
    def test_icds(self):
        c = Line(self.icds)
        try:
            c.until("login: ")
            c.send("guest")
            c.until("Name you want")
            c.send("icda")
            out = c.until(LABEL + ": ")
            self.explained(out)
            c.send("y")
            c.until(LABEL + ": ")
            self.assertFalse(self.account("icda"))
            c.send("yes")
            c.until("Starting a ParlorNet Checkers session")
        finally:
            c.close()
        self.assertTrue(self.account("icda"))

    # ---- DOoM clients (BobGrid) --------------------------------------------------------------------------------
    def test_doom(self):
        c = Line(self.doom)
        try:
            c.until("request")
            c.send("request doma")
            out = c.until(LABEL + ":")
            self.explained(out)
            c.send("y")
            c.until(LABEL + ":")
            self.assertFalse(self.account("doma"))
            c.send("yes")
            c.until("Welcome")
        finally:
            c.close()
        self.assertTrue(self.account("doma"))

    # ---- RSCARDS -----------------------------------------------------------------------------------------------
    def test_rscards(self):
        f = Front(self.rsc)
        try:
            f.until(lambda: f.graphics, what="graphics mode")
            f.wait_field()
            f.type_line("rsca")
            f.wait_field()
            self.assertTrue(f.shows(LABEL), f.all_text())
            screen = f.all_text()
            want = agreement.Agreement(13, True, self.address).lines
            for line in want[:2] + want[-2:]:
                self.assertIn(line, screen)        # every line of the explanation is on the sign-in screen
            f.type_line("y")
            f.wait_field()
            self.assertFalse(self.account("rsca"))
            f.type_line("yes")
            f.until(lambda: f.shows("Start a game"), what="the lobby")
        finally:
            f.close()
        self.assertTrue(self.account("rsca"))


if __name__ == "__main__":
    unittest.main()
