"""The operator's site directory (deploy/README.md, A site of your own): placeholders (parlord/sitetext.py), the
files the web extension reads (adapters/sitefiles.py), the welcome page's fragment and the extra pages on a
live server, the message of the day's placeholders, and deploy/start.py's handling of the directory. Also the
texts that name the server's host: the web's fallback host, and where the FIBS and Outland extensions send
players.

    python3 -m unittest discover -s tests -p "test_site_dir.py"
"""
import asyncio
import os
import re
import shutil
import socket
import sys
import tempfile
import time
import unittest
from unittest import mock

from test_adapters import Browser, Client, Stack, plain
from test_site import check

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from adapters import sitefiles, telnet as T, web as W  # noqa: E402
from adapters.common import Where  # noqa: E402
from parlord import PROJECT_URL, agreement, sitetext  # noqa: E402
from speed import pending  # noqa: E402


def read(*parts):
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as f:
        return f.read()


def write(path, text, mode="w"):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, mode) as f:
        f.write(text)


class Placeholders(unittest.TestCase):
    def setUp(self):
        sitetext._logged.clear()
        self.log = []

    def test_values(self):
        v = sitetext.values("games.example.org", [("HTTP", 6500), ("TELNET", 6502), ("PARLORNET/1", 6501)],
                            docs="http://docs.example.org/", contribute="https://example.org/src")
        self.assertEqual(v, {"name": "games.example.org", "host": "games.example.org",
                             "web": "http://games.example.org:6500/", "docs": "http://docs.example.org/",
                             "contribute": "https://example.org/src", "port:HTTP": "6500", "port:TELNET": "6502",
                             "port:PARLORNET/1": "6501"})
        v = sitetext.values("My Parlor", [("HTTP", 6500), ("HTTPS", 6513)], web="https://play.example.org/",
                            play="https://play.example.org/play/")
        self.assertEqual((v["name"], v["host"], v["web"], v["play"]),
                         ("My Parlor", "play.example.org", "https://play.example.org/", "https://play.example.org/play/"))
        v = sitetext.values("example.org", [("HTTP", 80), ("HTTPS", 6513)])
        self.assertEqual((v["web"], v["play"]), ("http://example.org/", "http://example.org:6513/play/"))
        v = sitetext.values("example.org", [], docs="", contribute="bad url")
        self.assertNotIn("web", v)          # no web extension running: no address
        self.assertNotIn("docs", v)         # cleared
        self.assertNotIn("contribute", v)   # never put in as it is

    def test_expand(self):
        v = sitetext.values("example.org", [("TELNET", 6502)], contribute="https://example.org/?a=1&b=2")
        out = sitetext.expand("{name} {port:TELNET} {port:telnet} {{literal}} }} {contribute}", v, "x",
                              log=self.log.append)
        self.assertEqual(out, "example.org 6502 6502 {literal} } https://example.org/?a=1&b=2")
        self.assertEqual(sitetext.expand("<a href=\"{contribute}\">", v, "x", W.esc),
                         '<a href="https://example.org/?a=1&amp;b=2">')
        self.assertEqual(self.log, [])
        for _ in range(2):          # an unknown placeholder, and one with no value: as written, logged once
            out = sitetext.expand("{nosuch} {play} {port:FIBS} { not one } {}", v, "welcome.htm",
                                  log=self.log.append)
            self.assertEqual(out, "{nosuch} {play} {port:FIBS} { not one } {}")
        self.assertEqual(self.log, [
            "site: welcome.htm has {nosuch}, which is not a placeholder, so it is shown as written",
            "site: welcome.htm has {play}, which has no value now, so it is shown as written",
            "site: welcome.htm has {port:FIBS}, which has no value now, so it is shown as written"])

    def test_expand_lines(self):
        v = sitetext.values("example.org", [("TELNET", 6502)])
        lines = ["Welcome to {name}.", "Play: {play}", "Telnet port {port:TELNET}.", "{{x}} {nosuch}", "{contribute}"]
        self.assertEqual(sitetext.expand_lines(lines, v, "motd", log=self.log.append),
                         ["Welcome to example.org.", "Telnet port 6502.", "{x} {nosuch}"])
        self.assertEqual(len(self.log), 1)


class Files(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="pnsite")
        self.addCleanup(shutil.rmtree, self.d, True)
        self.log = []

    def load(self):
        return sitefiles.load(self.d, W.builtin_pages(), self.log.append)

    def test_nothing(self):
        site = sitefiles.load("", W.builtin_pages(), self.log.append)
        self.assertEqual((site.welcome, site.pages, self.log), ("", {}, []))
        site = sitefiles.load(os.path.join(self.d, "missing"), W.builtin_pages(), self.log.append)
        self.assertEqual(site.pages, {})
        self.assertIn("is not a directory", self.log[0])

    def test_welcome_and_pages(self):
        write(os.path.join(self.d, "welcome.htm"), "<p>Café {name}</p>\r\n")
        write(os.path.join(self.d, "pages", "dial-in.htm"), "<title>Dial-in access</title>\n<p>Call us.</p>\n")
        write(os.path.join(self.d, "pages", "lobby.htm"), "<title>Mine</title>\n")
        write(os.path.join(self.d, "pages", "Big_Name.htm"), "<title>Bad</title>\n")
        write(os.path.join(self.d, "pages", "notes.txt"), "not a page")
        write(os.path.join(self.d, "pages", "untitled.htm"), "<p>No title.</p>\n")
        write(os.path.join(self.d, "pages", "huge.htm"), "<title>Huge</title>\n" + "x" * 40000)
        write(os.path.join(self.d, "pages", "latin.htm"), b"<title>Caf\xe9</title>\n", "wb")
        write(os.path.join(self.d, "pages", ".hidden.htm"), "<title>Hidden</title>\n")
        site = self.load()
        self.assertEqual(site.welcome, "<p>Caf&#233; {name}</p>\n")
        self.assertEqual(site.pages, {"/dial-in.htm": ("Dial-in access", "<p>Call us.</p>\n")})
        said = "\n".join(self.log)
        self.assertIn("site: pages/lobby.htm would take the place of the site's own page /lobby.htm, so it is not "
                      "served", said)
        self.assertIn("site: pages/Big_Name.htm is not named <name>.htm", said)
        self.assertIn("site: pages/notes.txt is not named <name>.htm", said)
        self.assertIn("site: pages/untitled.htm does not start with its title", said)
        self.assertIn("site: pages/huge.htm is larger than 32 KB", said)
        self.assertIn("site: pages/latin.htm is not UTF-8 text", said)
        self.assertNotIn("hidden", said)
        self.assertEqual(self.log[-1], "site: %s has welcome.htm, /dial-in.htm" % self.d)

    def test_terms_page(self):
        """pages/terms.htm is the site's terms page: read like any page, kept apart from the others, and not
        counted among the extra pages. A terms page without its title is left out, as any page is."""
        write(os.path.join(self.d, "pages", "terms.htm"), "<title>Terms and privacy</title>\n<p>We keep {name}.</p>\n")
        write(os.path.join(self.d, "pages", "dial-in.htm"), "<title>Dial-in</title>\n<p>Call.</p>\n")
        site = self.load()
        self.assertEqual(site.terms, ("Terms and privacy", "<p>We keep {name}.</p>\n"))
        self.assertEqual(list(site.pages), ["/dial-in.htm"])
        self.assertEqual(self.log, ["site: %s has /dial-in.htm, /terms.htm" % self.d])
        self.log.clear()
        write(os.path.join(self.d, "pages", "terms.htm"), "<p>No title.</p>\n")
        site = self.load()
        self.assertIsNone(site.terms)
        self.assertIn("site: pages/terms.htm does not start with its title", "\n".join(self.log))
        self.assertIsNone(sitefiles.load("", W.builtin_pages(), self.log.append).terms)

    def test_no_page_takes_a_built_in_address(self):
        for path in ("/welcome.htm", "/index.htm", "/login.htm", "/signup.htm", "/lobby.htm", "/table.htm",
                     "/move.htm", "/out.htm", "/leaderboard.htm", "/credits.htm", "/player.htm", "/profile.htm",
                     "/activity.htm", "/colours.htm", "/bghome.htm", "/games.htm", "/frontends.htm",
                     "/telnet.htm", "/terms.htm"):
            self.assertIn(path, W.builtin_pages())


class Wording(unittest.TestCase):
    def test_game_over_in_words(self):
        """A finished table's status says how the game ended in words, not as the game's result code."""
        events = [["JOIN", "0", "ann"], ["JOIN", "1", "bob"], ["START"], ["PUT", "0", "d3", "4", "4"],
                  ["END", "win", "1", "25-39"]]
        self.assertEqual(W.end_words(events, ["ann", "bob"], "reversi/1"), "Game over: bob wins 25-39")
        self.assertEqual(W.end_words([["START"], ["END", "draw", "32-32"]], ["ann", "bob"], "reversi/1"),
                         "Game over: a draw, 32-32")
        self.assertEqual(W.end_words([["START"], ["END", "resign", "0"]], ["ann", "bob"], "reversi/1"),
                         "Game over: ann resigned")
        self.assertIsNone(W.end_words(["START"], ["ann", "bob"], "reversi/1"))

    def test_login_lines_break_at_spaces(self):
        """Before the login, a long line is cut at spaces to the terminal's width less one."""
        class IO:
            size = None

            def __init__(self):
                self.out = ""

            def write(self, text):
                self.out += text
        io = IO()
        T.say(io, "A new account. %s" % T.NEW_NAME_RULE)
        lines = io.out.rstrip("\n").split("\n")
        self.assertGreater(len(lines), 1)
        self.assertTrue(all(len(l) <= 79 for l in lines), lines)
        self.assertEqual(" ".join(lines), "A new account. %s" % T.NEW_NAME_RULE)
        io = IO()
        io.size = (40, 24)
        T.say(io, "A new account. %s" % T.NEW_NAME_RULE)
        self.assertTrue(all(len(l) <= 39 for l in io.out.rstrip("\n").split("\n")))

    def test_where_to_play(self):
        self.assertEqual(Where.words("games.example.org", {"HTTP": 6500, "TELNET": 6502}),
                         "on the web (http://games.example.org:6500/) or by telnet (games.example.org port 6502)")
        self.assertEqual(Where.words("games.example.org", {"HTTP": 80, "TELNET": 23}, new=True),
                         "on the web (http://games.example.org/, New account) or by telnet (games.example.org "
                         "port 23, log in as new)")
        self.assertEqual(Where.words("games.example.org", {}), "on the web or by telnet")
        self.assertEqual(Where().text, "on the web or by telnet")

    def test_the_host_for_a_browser_that_sends_none(self):
        """Mosaic sends no Host header: the site's own name stands in, from its configuration."""
        req = {"headers": {}}
        with mock.patch.object(W, "HOSTS", []), mock.patch.object(W, "PUBLIC_URL", [""]), \
                mock.patch.object(W.S, "LABEL", ["games.example.org"]):
            self.assertEqual(W.host_of(req), "games.example.org")
            W.PUBLIC_URL[0] = "https://play.example.org/"
            self.assertEqual(W.host_of(req), "play.example.org")
            W.HOSTS[:] = ["www.example.org:6500"]
            self.assertEqual(W.host_of(req), "www.example.org")
            self.assertEqual(W.host_of({"headers": {"host": "other.example:6500"}}), "www.example.org")
        self.assertNotIn('"parlornet.org"', read("adapters", "web.py"))


class TermsLinks(unittest.TestCase):
    """The footer's link and the new-account form's agreement box show only while the site has a terms page."""

    def render(self, terms):
        site = sitefiles.Site(terms=("Terms and privacy", "<p>Text.</p>\n") if terms else None)
        ag = agreement.Agreement(0, True) if terms else None
        with mock.patch.object(W, "SITE", [site]), mock.patch.object(W.S, "TERMS", [bool(terms)]), \
                mock.patch.object(W, "AGREE", [ag]):
            return W.S.footer(), W.signup_form()

    def test_without_a_terms_page(self):
        foot, form = self.render(False)
        self.assertNotIn("terms", foot.lower())
        self.assertNotIn("terms", form.lower())
        self.assertNotIn("agree", form)

    def test_with_a_terms_page(self):
        foot, form = self.render(True)
        self.assertIn('<a href="/terms.htm">Terms and privacy</a> | <a href="/report.htm">Report a problem</a> | '
                      'ParlorNet is free software.', foot)
        self.assertIn('<input type="checkbox" name="agree" value="yes" id="up-agree" title="Agree to make the account"> '
                      '<label for="up-agree">I agree to the terms</label>', form)
        self.assertIn('Read the <a href="/terms.htm">terms and privacy statement</a> first.', form)
        self.assertNotIn("By creating an account", form)
        self.assertEqual(check("<body>%s</body>" % form).problems, [])
        self.assertEqual(check("<body>%s</body>" % foot).problems, [])

    def test_the_footer_link_costs(self):
        """The link adds a fixed number of bytes to every page of the site (docs/site.md, Rules the pages keep)."""
        with_, without = self.render(True)[0], self.render(False)[0]
        self.assertEqual(len(with_) - len(without), 45)


class ReportLink(unittest.TestCase):
    """The footer links the report form unless web.report_link is off (docs/site.md, The footer)."""

    def test_the_footer_links_the_form_by_default_and_not_when_it_is_off(self):
        self.assertTrue(W.S.REPORT[0])
        self.assertIn('<a href="/report.htm">Report a problem</a> | ParlorNet is free software.', W.S.footer())
        with mock.patch.object(W.S, "REPORT", [False]):
            self.assertNotIn("report", W.S.footer().lower())

    def test_the_setting_reads_on_or_off_and_nothing_else(self):
        with mock.patch.object(W.S, "REPORT", [True]):
            W.parse_args(["--report-link", "off"])
            self.assertFalse(W.S.REPORT[0])
            W.parse_args(["--report-link", "ON"])
            self.assertTrue(W.S.REPORT[0])
            with self.assertRaises(ValueError):
                W.parse_args(["--report-link", "maybe"])

    def test_the_environment_and_the_start_script_carry_it(self):
        with mock.patch.dict(os.environ, {"PARLOR_WEB_REPORT_LINK": "off"}), mock.patch.object(W.S, "REPORT", [True]):
            W.parse_args([])
            self.assertFalse(W.S.REPORT[0])
        for name in ("compose.yaml", "install.sh", "install-extensions.sh", "env.example"):
            self.assertIn("PARLOR_WEB_REPORT_LINK", read("deploy", name), name)


class StartScript(unittest.TestCase):
    """deploy/start.py: the site directory's motd.txt comes before PARLOR_MOTD_FILE, the web gets --site when
    the directory is there, and --contribute-url as the core has it."""

    def started(self, env):
        import importlib.util
        d = tempfile.mkdtemp(prefix="pndata")
        self.addCleanup(shutil.rmtree, d, True)
        env = dict(env, PARLOR_DB=os.path.join(d, "parlord.db"), PARLOR_SETTINGS=os.path.join(d, "none.conf"),
                   PARLOR_ADAPTERS="web")
        with mock.patch.dict(os.environ, env):
            spec = importlib.util.spec_from_file_location("pnstart_site_%d" % id(env),
                                                          os.path.join(ROOT, "deploy", "start.py"))
            st = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(st)
        started = []
        with mock.patch.dict(os.environ, env), mock.patch.object(st, "capabilities", lambda *a: 0), \
                mock.patch.object(st, "start", lambda name, args: started.append((name, args))), \
                mock.patch.object(st.time, "sleep", mock.Mock(side_effect=KeyboardInterrupt)), \
                mock.patch("builtins.print"), mock.patch.object(st.signal, "signal"), \
                mock.patch.object(st.sys, "argv", ["start.py"]):
            with self.assertRaises(KeyboardInterrupt):
                st.main()
        return dict(started)

    def test_site_directory(self):
        site = tempfile.mkdtemp(prefix="pnsite")
        self.addCleanup(shutil.rmtree, site, True)
        got = self.started({"PARLOR_SITE": site, "PARLOR_MOTD_FILE": "/app/deploy/motd.txt"})
        self.assertEqual(got["web"][got["web"].index("--site") + 1], site)
        self.assertEqual(got["web"][got["web"].index("--contribute-url") + 1], PROJECT_URL)
        self.assertEqual(got["parlord"][got["parlord"].index("--motd") + 1], "/app/deploy/motd.txt")
        write(os.path.join(site, "motd.txt"), "Hello from {name}.\n")
        got = self.started({"PARLOR_SITE": site, "PARLOR_MOTD_FILE": "/app/deploy/motd.txt",
                            "PARLOR_CONTRIBUTE_URL": ""})
        self.assertEqual(got["parlord"][got["parlord"].index("--motd") + 1], os.path.join(site, "motd.txt"))
        self.assertEqual(got["web"][got["web"].index("--contribute-url") + 1], "")     # cleared
        got = self.started({"PARLOR_SITE": os.path.join(site, "missing"), "PARLOR_MOTD_FILE": "/m.txt"})
        self.assertNotIn("--site", got["web"])
        self.assertEqual(got["parlord"][got["parlord"].index("--motd") + 1], "/m.txt")

    def test_the_report_link_setting_reaches_the_web(self):
        got = self.started({"PARLOR_WEB_REPORT_LINK": "off"})
        self.assertEqual(got["web"][got["web"].index("--report-link") + 1], "off")
        self.assertNotIn("--report-link", self.started({})["web"])

    def test_install_scripts_mount_it_read_only(self):
        for name in ("install.sh", "install-extensions.sh", "install-split.sh"):
            text = read("deploy", name)
            self.assertIn('SITE="-v $PARLOR_SITE_DIR:/run/parlornet/site:ro"', text, name)
        self.assertNotIn("parlornet.org", read("deploy", "install-split.sh"))


SITE_MOTD = "Welcome to {name}.\nTelnet to {host} port {port:TELNET}.\nPlay at {play}\n"
SITE_WELCOME = ('<p>Telnet to <tt>{host}</tt> port {port:TELNET}, or browse <a href="{web}">{web}</a>. '
                '{{Braces}} stay. {nosuch} and {play} show as written.</p>\n')
SITE_TERMS = ("<title>Terms and privacy</title>\n<p>{name} keeps sign-up emails and the addresses of recent "
              "connections.</p>\n<h2>The example list</h2>\n<ul>\n" +
              "".join("<li>Example item number %d, kept for the test.</li>\n" % i for i in range(30)) + "</ul>\n")
SITE_PAGE = "<title>Dial-in access</title>\n<p>{name} answers modem calls. Telnet port {port:TELNET}.</p>\n"


class Live(Stack):
    """A server with a site directory: its message of the day, the welcome page's fragment and an extra page."""

    @classmethod
    def setUpClass(cls):
        cls.site = tempfile.mkdtemp(prefix="pnsite")
        write(os.path.join(cls.site, "motd.txt"), SITE_MOTD)
        write(os.path.join(cls.site, "welcome.htm"), SITE_WELCOME)
        write(os.path.join(cls.site, "pages", "dial-in.htm"), SITE_PAGE)
        write(os.path.join(cls.site, "pages", "login.htm"), "<title>Mine</title>\n<p>Not served.</p>\n")
        write(os.path.join(cls.site, "pages", "terms.htm"), SITE_TERMS)
        cls.core_extra = ("--motd", os.path.join(cls.site, "motd.txt"),
                          "--terms", os.path.join(cls.site, "pages", "terms.htm"))
        with mock.patch.dict(os.environ, {"PARLOR_SITE": cls.site}):
            super().setUpClass()

    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(cls.site, True)

    def until(self, fetch, want, secs=12):
        """fetch() again until want is in it (the extensions declare their ports a moment after they start)."""
        end = time.time() + secs
        while True:
            got = fetch()
            if want in got or time.time() > end:
                return got
            time.sleep(0.5)

    def motd(self):
        s = socket.create_connection(("127.0.0.1", self.core), timeout=5)
        try:
            s.sendall(b"PARLORNET/1\r\n")
            f = s.makefile("rb")
            f.readline()
            s.sendall(b"GET\tmotd\r\n")
            out = []
            while True:
                l = f.readline().decode().rstrip("\r\n")
                if l.split("\t")[0] in ("OK", "ERROR"):
                    return out
                out.append(l[5:])
        finally:
            s.close()

    def test_message_of_the_day(self):
        lines = self.until(lambda: "\n".join(self.motd()), "port %d" % self.tel_port).split("\n")
        self.assertEqual(lines, ["Welcome to parlornet.", "Telnet to parlornet port %d." % self.tel_port])

    def test_welcome_fragment(self):
        page = self.until(lambda: self.get("/welcome.htm")[3], "port %d" % self.tel_port)
        self.assertEqual(check(page).problems, [])
        body = plain(page)
        want = ('<p>Telnet to <tt>parlornet</tt> port %d, or browse <a href="http://parlornet:%d/">'
                'http://parlornet:%d/</a>. {Braces} stay. {nosuch} and {play} show as written.</p>'
                % (self.tel_port, self.web_port, self.web_port))
        self.assertIn(want, body)
        self.assertLess(body.index("</pre>"), body.index(want))                  # after the message of the day
        self.assertLess(body.index(want), body.index('<a name="signin">'))       # in the Welcome section
        self.get("/welcome.htm")
        said = [l for l in self.output if "{nosuch}" in l]
        self.assertEqual(said, ["site: welcome.htm has {nosuch}, which is not a placeholder, so it is shown as "
                                "written"])                                       # once

    def test_extra_page(self):
        st, _, ct, page = self.get("/dial-in.htm")
        self.assertEqual((st, ct), (200, "text/html"))
        self.assertEqual(check(page).problems, [])
        body = plain(page)
        self.assertIn("<title>ParlorNet: Dial-in access</title>", body)
        self.assertIn('</table>\n<p><a href="/welcome.htm">Welcome</a> &gt; Dial-in access</p>\n'
                      '<h1>Dial-in access</h1>\n<p>parlornet answers modem calls.', body)
        page = self.until(lambda: self.get("/dial-in.htm")[3], "port %d" % self.tel_port)
        self.assertIn("Telnet port %d." % self.tel_port, page)
        self.assertNotIn("Not served", self.get("/login.htm")[3])               # the site's own sign-in page
        self.assertTrue([l for l in self.output if "pages/login.htm would take the place" in l])
        self.assertEqual(self.get("/nosuch.htm")[0], 200)                       # anything else: sign in
        self.assertNotIn("Dial-in access", self.get("/nosuch.htm")[3])

    def terms_url(self):
        want = "http://parlornet:%d/terms.htm" % self.web_port
        return want, self.until(lambda: "\n".join(prl_lines(self.core)), "SERVICE\tTERMS")

    def test_terms_page(self):
        """/terms.htm is served in the site's frame with its title, the footer of every page links it, the
        new-account pages say an account means agreeing to it, and the core lists its address (SERVICES' TERMS line)."""
        st, _, ct, page = self.get("/terms.htm")
        self.assertEqual((st, ct), (200, "text/html"))
        self.assertEqual(check(page).problems, [])
        self.assertIn("<title>ParlorNet: Terms and privacy</title>", page)
        self.assertIn('<a href="/welcome.htm">Welcome</a> &gt; Terms and privacy</p>\n<h1>Terms and privacy</h1>\n'
                      "<p>parlornet keeps sign-up emails", plain(page))
        foot = ('<a href="/terms.htm">Terms and privacy</a> | <a href="/report.htm">Report a problem</a> | '
                'ParlorNet is free software.')
        for path in ("/terms.htm", "/welcome.htm", "/login.htm", "/signup.htm", "/dial-in.htm"):
            self.assertIn(foot, self.get(path)[3][-700:], path)
        line = ('<input type="checkbox" name="agree" value="yes" id="up-agree" title="Agree to make the account"> '
                '<label for="up-agree">I agree to the terms</label>')
        for path in ("/welcome.htm", "/signup.htm"):
            self.assertIn(line, self.get(path)[3], path)
        self.assertNotIn("agree to the", self.get("/login.htm")[3])
        want, got = self.terms_url()
        self.assertIn("SERVICE\tTERMS\t0\t" + want, got)

    def test_web_sign_up_needs_the_box(self):
        """The new-account form has the box with the question's words, and an account is made only with it
        checked: without it the page says so, and nothing is made. A checked box answers the question."""
        want, got = self.terms_url()
        self.assertIn("SERVICE\tAGREE\t0\tterms", got)
        b = Browser(self.web_port)
        form = b.get("/signup.htm")[3]
        self.assertIn('<input type="checkbox" name="agree" value="yes" id="up-agree" title="Agree to make the account"> '
                      '<label for="up-agree">I agree to the terms</label>', form)
        self.assertIn('Read the <a href="/terms.htm">terms and privacy statement</a> first.', form)
        st, _, _, page = b.post("/signup.htm", {"n": "webno"})
        self.assertEqual(st, 200)
        self.assertIn("Check the box to create an account.", page)
        self.assertIn('name="agree"', page)
        st, loc, _, page = b.post("/login.htm", {"n": "webno"})       # nothing was made
        self.assertIn("There is no account named webno", page)
        st, loc, _, page = b.signup("webyes", "Abcdefg1")
        self.assertEqual(st, 200)
        self.assertIn("Lobby", page)

    def telnet_to_the_question(self, name):
        """A telnet sign-up as far as the agreement question: the client, and the lines shown before it."""
        c = Client(self.tel_port, display="4")
        c.until("Login")
        c.send("new\r\n")
        c.until("Name you want")
        c.send("%s\r\n" % name)
        c.until("Choose a password")
        c.send("Abcdefg1\r\n")
        c.until("Type it again")
        c.send("Abcdefg1\r\n")
        c.until("Type yes to agree to the terms or show (or press Enter to stop)")
        return c

    def test_telnet_sign_up_asks_the_question(self):
        """Telnet's sign-up shows the explanation with the page's address, then asks Type yes to agree, after the
        password steps and before the account is made. no makes nothing, y is not yes, and yes makes the account."""
        want, got = self.terms_url()
        self.assertIn("SERVICE\tTERMS\t0\t" + want, got)       # the core knows it before the first telnet visitor asks
        self.assertIn("SERVICE\tAGREE\t0\tterms", got)
        c = Client(self.tel_port, display="4")
        try:
            c.until("Login")
            c.send("new\r\n")
            c.until("Name you want")
            c.send("telno\r\n")
            c.until("Choose a password")
            c.send("Abcdefg1\r\n")
            c.until("Type it again")
            c.send("Abcdefg1\r\n")
            c.until("Type yes to agree to the terms or show (or press Enter to stop)")
            said = [l.strip() for l in c.raw.decode("latin-1").splitlines()]
            c.send("no\r\n")
            c.until("No account was made")
        finally:
            c.s.close()
        i = next(n for n, l in enumerate(said) if l.endswith("You must agree to the terms and"))
        said[i] = "You must agree to the terms and"
        self.assertEqual(said[i:i + 4], ["You must agree to the terms and", "privacy statement.", "You can read them at:", want])
        self.assertTrue(all(len(l) <= 38 for l in said[i:i + 3]))
        self.assertTrue(said[i + 4].startswith("Type yes to agree to the terms"))    # the explanation is right before the question
        c = self.telnet_to_the_question("telyes")
        try:
            c.send("y\r\n")                                           # y is not yes: asked again, nothing made
            c.until("Type yes to agree to the terms or show (or press Enter to stop)")
            c.send("yes\r\n")
            c.until("Press Enter for the lobby")
        finally:
            c.s.close()
        d = Client(self.tel_port, display="4")
        try:
            d.until("Login")
            d.send("telyes\r\n")
            d.until("Password")
        finally:
            d.s.close()

    def test_telnet_show_pages_the_terms(self):
        """show sends the terms page's text, which telnet shows a screen at a time with -- more --, and then asks
        the question again. q stops the reading."""
        want, got = self.terms_url()
        c = self.telnet_to_the_question("telshow")
        try:
            c.send("show\r\n")
            c.until("Terms and privacy")
            c.until("-- more -- (Enter for more, q to stop)")
            screen = [l for l in c.raw.decode("latin-1").splitlines()
                      if "Example item" in l or "-- more --" in l]
            self.assertLessEqual(len(screen), 23)
            c.send("\r\n")
            c.until("Example item number 29")
            c.until("Type yes to agree to the terms or show (or press Enter to stop)")
            c.send("show\r\n")
            c.until("-- more --")
            c.send("q\r\n")                                           # stops the reading, and the question follows
            c.until("You can read them at:")
            c.until("Type yes to agree to the terms or show (or press Enter to stop)")
            c.send("yes\r\n")
            c.until("Press Enter for the lobby")
            c.send("\r\n")
            c.send("/terms\r\n")                                       # the shared command pages the same text
            c.until("Terms and Privacy")
            c.until("-- more -- (Enter for more, q to stop)")
            c.send("q\r\n")
        finally:
            c.s.close()


EXAMPLE_TERMS = """<title>Terms and privacy</title>
<h2>Who we are</h2>
<p>These example terms belong to <b>an example server</b> at <tt>games.example.org</tt>. They are only text for a
test, and they say nothing a real server would need to say.</p>
<h2>What we keep</h2>
<ul>
<li>Your <b>name</b>, and when you last signed in.</li>
<li>The address of your connection, <a href="https://games.example.org/log.htm">for a short time</a>.</li>
<li>An email address, <i>only</i> if you sign up by mail.</li>
</ul>
<h2>Questions</h2>
<p>Write to <a href="mailto:ops@example.org">ops@example.org</a> or see <a href="https://example.org/terms">https://example.org/terms</a>.<br>
Thank you &amp; welcome to \u201cthe parlor\u201d, caf\u00e9 included.</p>
"""


class HtmlToText(unittest.TestCase):
    """parlord/sitetext.py: the terms page's HTML as plain text lines (TXT terms, /terms, the answer show)."""

    def test_the_example_page(self):
        title, body = sitetext.split_title(EXAMPLE_TERMS)
        self.assertEqual(title, "Terms and privacy")
        lines = sitetext.html_to_text(body)
        self.assertEqual(lines, [
            "Who we are",
            "",
            "These example terms belong to an example server at games.example.org.",
            "They are only text for a test, and they say nothing a real server would",
            "need to say.",
            "",
            "What we keep",
            "",
            "- Your name, and when you last signed in.",
            "- The address of your connection, for a short time",
            "  (https://games.example.org/log.htm).",
            "- An email address, only if you sign up by mail.",
            "",
            "Questions",
            "",
            "Write to ops@example.org or see https://example.org/terms.",
            'Thank you & welcome to "the parlor", cafe included.',
        ])
        self.assertTrue(all(len(l) <= 73 for l in lines))
        self.assertEqual(len(lines), 17)            # with its title and a blank line after it, 19 lines

    def test_each_part(self):
        self.assertEqual(sitetext.html_to_text("<h1>A</h1><p>b</p>"), ["A", "", "b"])
        self.assertEqual(sitetext.html_to_text("<ul><li>one<li>two</ul>"), ["- one", "- two"])
        self.assertEqual(sitetext.html_to_text("<ol><li>one</li></ol><p>x</p>"), ["- one", "", "x"])
        self.assertEqual(sitetext.html_to_text('<p><a href="http://a.example/">a link</a>.</p>'),
                         ["a link (http://a.example/)."])
        self.assertEqual(sitetext.html_to_text('<p><a href="#top">up</a> <b>bold</b> <tt>mono</tt></p>'),
                         ["up bold mono"])
        self.assertEqual(sitetext.html_to_text("<script>x()</script><style>p{}</style><p>kept</p>"), ["kept"])
        self.assertEqual(sitetext.html_to_text("<p>a<br>b</p>"), ["a", "b"])
        self.assertEqual(sitetext.html_to_text("   "), [])

    def test_wrapping_and_a_long_word(self):
        lines = sitetext.html_to_text("<p>%s</p><p>%s</p>" % ("word " * 40, "x" * 100), 30)
        self.assertTrue(all(len(l) <= 30 for l in lines), lines)
        self.assertEqual("".join(lines[-4:]).count("x"), 100)

    def test_the_title_line(self):
        self.assertEqual(sitetext.split_title("<title>T</title>\n<p>x</p>"), ("T", "<p>x</p>"))
        self.assertEqual(sitetext.split_title("<p>x</p>"), (None, "<p>x</p>"))
        self.assertEqual(sitetext.split_title("<title> </title>\n<p>x</p>")[0], None)


class MorePrompt(unittest.TestCase):
    """The -- more -- helper that telnet and the dial-in lines page a long text with."""

    class IO:
        def __init__(self, answers, size=None):
            self.out, self.answers, self.size = [], list(answers), size

        def write(self, text):
            self.out.append(text)

        async def flush(self):
            pass

        async def readline(self):
            self.out.append("\n")          # the player's Enter ends the prompt's line
            return self.answers.pop(0)

    def run_more(self, lines, answers, size=None):
        io = self.IO(answers, size)
        done = asyncio.run(T.more(io, lines))
        return done, "".join(io.out).split("\n")

    def test_a_screen_at_a_time(self):
        lines = ["line %d" % i for i in range(60)]
        done, out = self.run_more(lines, ["", " ", ""])
        self.assertTrue(done)
        prompts = [i for i, l in enumerate(out) if l.startswith("-- more --")]
        self.assertEqual(prompts, [23, 47])         # 23 lines, then the prompt makes 24
        self.assertEqual([l for l in out if l.startswith("line")], lines)

    def test_q_stops(self):
        done, out = self.run_more(["line %d" % i for i in range(60)], ["q"])
        self.assertFalse(done)
        self.assertEqual(len([l for l in out if l.startswith("line")]), 23)

    def test_the_terminals_own_height_and_a_short_text(self):
        done, out = self.run_more(["x"] * 30, ["", ""], size=(80, 12))
        self.assertEqual([i for i, l in enumerate(out) if l.startswith("-- more --")], [11, 23])
        done, out = self.run_more(["x"] * 23, [])
        self.assertTrue(done)
        self.assertFalse([l for l in out if "more" in l])

    def test_pages_of_a_help_box(self):
        self.assertEqual([len(p) for p in T.text_pages(["x"] * 40)], [17, 17, 6])


def prl_lines(core_port):
    """SERVICES on the core's public port, before signing in."""
    s = socket.create_connection(("127.0.0.1", core_port), timeout=5)
    try:
        s.sendall(b"PARLORNET/1\r\nSERVICES\r\n")
        f = s.makefile("rb")
        f.readline()
        out = []
        while True:
            l = f.readline().decode().rstrip("\r\n")
            if l.split("\t")[0] in ("OK", "ERROR") or not l:
                return out
            out.append(l)
    finally:
        s.close()


if __name__ == "__main__":
    unittest.main()
