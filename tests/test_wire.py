"""The line rules of parlord/wire.py and of Server.dispatch, in both directions (docs/design/table-events.md,
Writing a line).

Part 1 runs requests through the core in this process (tests/rig.py): the cut into fields, the options, the
characters a request may hold, the names of the requests, and the requests that need a sign-in.
Part 2 starts parlord and talks to both listeners: the line limit, the case of a verb, and external text (the
message of the day, the preset phrases) that holds TABs.
Part 3 sends external text that holds TABs through the places that take text in: a chat line, IDENTIFY, a
report, the preferred machine, and the elements of the lines of a game plugin.
Part 4 checks that no line the core sends holds a TAB inside a field.

    cd tests && python3 -m unittest -q test_wire
"""
import asyncio
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

import procs
from procs import free_port
from rig import Rig, Writer
from wireclient import Client

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from parlord import core, frontends, wire  # noqa: E402

TAB = "\t"


def fields(line):
    return line.split(TAB)


def code(out):
    """The error code of a reply that ends in ERROR, else the first field of its last line."""
    f = fields(out[-1])
    return f[1] if f[0] == "ERROR" and len(f) > 1 else f[0]


async def raw(player, line):
    """A request line as it is, with no fields built for it."""
    return await player.rig.srv.dispatch(player.sess, line)


def signed_out(rig):
    """A connection that has not signed in."""
    sess = core.Session(Writer())
    sess.reader = None
    return sess


# ---- part 1: the cut into fields -----------------------------------------------------------------------

class Fields(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.rig = await Rig().start()
        self.addAsyncCleanup(self.rig.stop)
        self.ann = await self.rig.player("ann")
        self.bob = await self.rig.player("bob")
        self.tid = (await self.ann.req("NEW", "reversi", "standard"))[0].split(TAB)[1]
        await self.ann.ok("JOIN", self.tid)

    async def test_a_stray_tab_in_a_field_makes_an_extra_field(self):
        for line in ("CHAT\t%s\thello\tthere" % self.tid, "JOIN\t%s\t0\t1" % self.tid, "GET\tmotd\textra",
                     "LEAVE\t%s\tx" % self.tid, "WATCH\t%s\t\tx" % self.tid, "TIME\tx"):
            out = await raw(self.ann, line)
            self.assertEqual(code(out), "SYNTAX", line)
            self.assertEqual(len(out), 1, out)

    async def test_too_many_fields_is_syntax_for_a_request_with_options(self):
        for line in ("EVENTS\t%s\t0\tkinds=BOARD\tflags=M\twait=1\textra" % self.tid, "WHO\tmore", "INVITATIONS\tx",
                     "TOP\t5\t6"):
            self.assertEqual(code(await raw(self.ann, line)), "SYNTAX", line)

    async def test_a_field_that_is_not_an_option_after_the_options_is_syntax(self):
        self.assertEqual(code(await raw(self.ann, "EVENTS\t%s\t0\tfoo" % self.tid)), "SYNTAX")
        self.assertEqual(code(await raw(self.ann, "SIGNIN\tann\tx")), "SYNTAX")

    async def test_too_few_fields_is_syntax(self):
        for line in ("CHAT\t%s" % self.tid, "CHAT", "JOIN", "EVENTS\t%s" % self.tid, "NEW\treversi", "RULES\treversi",
                     "MOVE\t%s" % self.tid, "INVITE\t%s" % self.tid, "GET", "WATCH", "REPORTTEXT", "IGNORE", "PREFS"):
            self.assertEqual(code(await raw(self.ann, line)), "SYNTAX", line)

    async def test_a_trailing_empty_field_equals_none(self):
        pairs = [("GAMES\t", "GAMES"), ("GET\tmotd\t", "GET\tmotd"), ("GET\tmotd\t\t\t", "GET\tmotd"),
                 ("EVENTS\t%s\t0\t" % self.tid, "EVENTS\t%s\t0" % self.tid), ("TOP\t", "TOP"),
                 ("CHAT\t%s\t" % self.tid, "CHAT\t%s" % self.tid), ("SERVICES\t", "SERVICES"),
                 ("PROFILE\t", "PROFILE"), ("NEW\treversi\tstandard\t", "NEW\treversi\tstandard")]
        for with_tail, without in pairs:
            a = await raw(self.ann, with_tail)
            if without.startswith("NEW"):
                self.assertEqual(code(a), "OK")
                continue
            self.assertEqual(a, await raw(self.ann, without), with_tail)

    async def test_an_empty_field_in_the_middle_means_not_given(self):
        # REPORT table name text: an empty name is no player, whatever the text says
        out = await raw(self.ann, "REPORT\t-\t\tsomething wrong")
        self.assertEqual(code(out), "OK", out)
        row = self.rig.srv.store.reports(1)[0]
        self.assertEqual((row["reported"], row["reason"]), ("", "something wrong"))
        # an empty table is not given: the request has no table
        self.assertEqual(code(await raw(self.ann, "REPORT\t\tbob\tx")), "SYNTAX")
        self.assertEqual(code(await raw(self.ann, "CHAT\t\thello")), "SYNTAX")
        self.assertEqual(code(await raw(self.ann, "JOIN\t")), "SYNTAX")
        # a name that is given and a text that is empty
        out = await raw(self.ann, "REPORT\t%s\tbob\t" % self.tid)
        self.assertEqual(code(out), "OK", out)
        self.assertEqual(self.rig.srv.store.reports(1)[0]["reported"], "bob")

    async def test_command_with_an_empty_table(self):
        with_none = await raw(self.ann, "COMMAND\t/help")
        with_empty = await raw(self.ann, "COMMAND\t\t/help")
        self.assertEqual(code(with_none), "OK", with_none)
        self.assertEqual(with_empty, with_none)
        self.assertEqual(await raw(self.ann, "COMMAND\t\t\t/help"), with_none)

    async def test_an_unknown_option_is_badopt_and_never_echoes_its_value(self):
        for line in ("LIST\tbogus=SECRETVALUE", "EVENTS\t%s\t0\tbogus=SECRETVALUE" % self.tid,
                     "WHO\tbogus=SECRETVALUE", "SIGNIN\tzed\tbogus=SECRETVALUE", "REGISTER\tzed\tbogus=SECRETVALUE",
                     "TOP\tgame=reversi\tbogus=SECRETVALUE"):
            if line.startswith(("SIGNIN", "REGISTER")):
                out = await self.rig.srv.dispatch(signed_out(self.rig), line)
            else:
                out = await raw(self.ann, line)
            self.assertEqual(code(out), "BADOPT", line)
            self.assertIn("bogus", out[-1])
            self.assertNotIn("SECRETVALUE", "\n".join(out))

    async def test_a_known_name_without_equals_is_not_an_option(self):
        out = await raw(self.ann, "EVENTS\t%s\t0\tkinds" % self.tid)
        self.assertEqual(code(out), "SYNTAX")

    async def test_a_repeated_option_is_syntax(self):
        for line in ("LIST\ttable=1\ttable=2", "WHO\tcount=1\tcount=1", "EVENTS\t%s\t0\twait=1\twait=2" % self.tid):
            self.assertEqual(code(await raw(self.ann, line)), "SYNTAX", line)
        out = await self.rig.srv.dispatch(signed_out(self.rig), "SIGNIN\tzed\tcaps=t\tcaps=s")
        self.assertEqual(code(out), "SYNTAX")

    async def test_option_values_split_at_the_first_equals_only(self):
        # vis=private=x is the value "private=x", which is not a visibility, not the value "private"
        self.assertEqual(code(await raw(self.ann, "NEW\treversi\tstandard\tvis=private=x")), "BADOPT")
        self.assertEqual(code(await raw(self.ann, "NEW\treversi\tstandard\tvis=private")), "OK")
        self.assertEqual(code(await raw(self.ann, "NEW\treversi\tstandard\tvis=")), "BADOPT")
        self.assertEqual(wire.read_fields(wire.Spec(1, 1, ("kinds",)), ["x", "kinds=a=b c"]),
                         (["x"], {"kinds": "a=b c"}))
        self.assertEqual(wire.read_fields(wire.Spec(0, 0, ("prefix",)), ["prefix==="]), ([], {"prefix": "=="}))

    async def test_an_option_name_is_lower_case_letters_and_digits(self):
        pos, opts = wire.read_fields(wire.Spec(0, 0, ("rows",), words=("all",)), ["all", "rows=5"])
        self.assertEqual((pos, opts), (["all"], {"rows": "5"}))
        with self.assertRaises(wire.Refused) as r:
            wire.read_fields(wire.Spec(1, 1, ("rows",)), ["x", "Rows=5"])
        self.assertEqual(code(r.exception.lines), "SYNTAX")

    async def test_the_words_of_list_stand_anywhere(self):
        a = await raw(self.ann, "LIST\topen\tmine\tgame=reversi")
        b = await raw(self.ann, "LIST\tgame=reversi\tmine\topen")
        self.assertEqual([l for l in a if not l.startswith("TAG")], [l for l in b if not l.startswith("TAG")])
        self.assertEqual(code(a), "OK")
        self.assertEqual(fields(a[0])[:2], ["TABLE", self.tid])

    async def test_a_byte_that_is_not_printable_ascii_is_syntax(self):
        for bad in ("\x00", "\x01", "\x07", "\x1b", "\x1f", "\x7f", "\x80", "\xe9", "’", "\r", "\n", "\x0b"):
            for line in ("GAMES" + bad, bad + "GAMES", "GET\tmot" + bad + "d", "CHAT\t%s\ta%sb" % (self.tid, bad)):
                out = await raw(self.ann, line)
                self.assertEqual(code(out), "SYNTAX", repr(line))
                self.assertEqual(len(out), 1)

    async def test_the_printable_range_and_tab_are_all_a_request_may_hold(self):
        for c in (" ", "!", "~", "{", "@"):
            out = await raw(self.ann, "PREFS\tSET\tk\tv%sw" % c)
            self.assertEqual(code(out), "OK", repr(c))

    async def test_verbs_are_case_insensitive(self):
        want = await raw(self.ann, "GAMES")
        for verb in ("games", "Games", "gAmEs"):
            self.assertEqual(await raw(self.ann, verb), want)
        self.assertEqual(await raw(self.ann, "get\tmotd"), await raw(self.ann, "GET\tmotd"))
        self.assertEqual(await raw(self.ann, "events\t%s\t0" % self.tid), await raw(self.ann, "EVENTS\t%s\t0" % self.tid))

    async def test_an_unknown_request_is_unknown(self):
        for line in ("FROB", "frob\tx", "", "\tGAMES", "G4MES", "GAME", "GAMESX", "-", "OK", "ERROR", "EVENT\t1\t1\t-",
                     "SIGN\tann", "NOTE\t1", "PARLORNET/1"):
            out = await raw(self.ann, line)
            self.assertEqual(code(out), "UNKNOWN", line)
            self.assertEqual(len(out), 1)

    async def test_requests_that_no_longer_exist_are_unknown(self):
        for verb in ("HELO", "USER", "REG", "AUT", "CAN", "DIA", "SRC", "CLI", "OUT", "PWD", "VUE", "SIN", "WAT", "TRN",
                     "CNT", "NOTE", "GAM", "LST", "TAB", "MOV", "JON", "SEE", "INV", "UNV", "IVL", "CHT", "PFL", "PRV",
                     "REPORTS", "RPT", "RPM", "SES", "INF", "TXT"):
            self.assertEqual(code(await raw(self.ann, verb + "\t1")), "UNKNOWN", verb)
            self.assertEqual(code(await raw(self.ann, verb)), "UNKNOWN", verb)


class SignInFirst(unittest.IsolatedAsyncioTestCase):
    NEEDS = ("NEW", "JOIN", "LEAVE", "WATCH", "INVITE", "UNINVITE", "MOVE", "CHECK", "UNDO", "END", "RESIGN", "CHAT",
             "COMMAND", "ACTIVITY", "IGNORE", "LIST", "INVITATIONS", "WHO", "EVENTS", "PROFILE", "PREFS", "FEED", "KEY",
             "SIGNOUT", "PASSWORD")
    ALLOWED = ("GAMES", "SERVICES", "TIME", "GET\tmotd", "TOP", "CHATMODE", "STOP", "IDENTIFY", "RULES\treversi\tstandard")

    async def asyncSetUp(self):
        self.rig = await Rig().start()
        self.addAsyncCleanup(self.rig.stop)

    async def test_a_request_before_sign_in_is_nohelo(self):
        sess = signed_out(self.rig)
        for verb in self.NEEDS:
            for line in (verb, verb + "\t1", verb + "\t1\t2\t3\t4\t5"):
                out = await self.rig.srv.dispatch(sess, line)
                self.assertEqual(out, [wire.err("NOHELO", "sign in first")], line)

    async def test_nohelo_comes_before_the_fields_are_read(self):
        out = await self.rig.srv.dispatch(signed_out(self.rig), "CHAT\tx\ty\tz\tw")
        self.assertEqual(code(out), "NOHELO")

    async def test_the_requests_allowed_before_sign_in(self):
        sess = signed_out(self.rig)
        for line in self.ALLOWED:
            out = await self.rig.srv.dispatch(sess, line)
            self.assertNotEqual(code(out), "NOHELO", line)
            self.assertEqual(code(out), "OK", (line, out))

    async def test_a_line_that_is_no_request_is_unknown_even_before_sign_in(self):
        self.assertEqual(code(await self.rig.srv.dispatch(signed_out(self.rig), "HELO\tann")), "UNKNOWN")
        self.assertEqual(code(await self.rig.srv.dispatch(signed_out(self.rig), "\x01")), "SYNTAX")

    async def test_the_sign_in_requests_themselves(self):
        sess = signed_out(self.rig)
        out = await self.rig.srv.dispatch(sess, "SIGNIN\tnobody")
        self.assertEqual(code(out), "NOPLAYER")
        out = await self.rig.srv.dispatch(sess, "REGISTER\tnobody")
        self.assertEqual(code(out), "OK")
        out = await self.rig.srv.dispatch(sess, "LIST")
        self.assertEqual(code(out), "OK")


class PasswordWithEquals(unittest.IsolatedAsyncioTestCase):
    """A password may hold = and spaces: its option is split at the first = only."""
    PASSWORD = "Pa=ss word=1"

    async def test_signin_password_value_is_everything_after_the_first_equals(self):
        rig = await Rig(auth="password").start()
        self.addAsyncCleanup(rig.stop)
        sess = signed_out(rig)
        d = lambda s, *f: rig.srv.dispatch(s, TAB.join(f))      # noqa: E731
        self.assertEqual(code(await d(sess, "REGISTER", "ann")), "ASK")
        self.assertEqual(code(await d(sess, "ANSWER", "password", self.PASSWORD)), "ASK")
        self.assertEqual(code(await d(sess, "ANSWER", "confirm", self.PASSWORD)), "OK")
        again = signed_out(rig)
        self.assertEqual(code(await d(again, "SIGNIN", "ann", "password=" + self.PASSWORD)), "OK")
        wrong = signed_out(rig)
        out = await d(wrong, "SIGNIN", "ann", "password=Pa")
        self.assertNotEqual(code(out), "OK")
        wrong = signed_out(rig)
        out = await d(wrong, "SIGNIN", "ann", "password=ss word=1")
        self.assertNotEqual(code(out), "OK")


# ---- part 2: both listeners ----------------------------------------------------------------------------

class Ext:
    """A client of the extension channel: TLS 1.3 with the extension's key, lines end with CR LF."""

    def __init__(self, r, w):
        self.r, self.w = r, w
        self.greeting = ""

    @classmethod
    async def connect(cls, port, key_file):
        ident, _, key = frontends.read_key(key_file)
        r, w = await asyncio.open_connection("127.0.0.1", port, ssl=frontends.client_context(ident, key),
                                             server_hostname="parlord", limit=4096)
        c = cls(r, w)
        c.greeting = await c.line()
        return c

    async def line(self, timeout=5):
        return (await asyncio.wait_for(self.r.readline(), timeout)).decode("ascii").rstrip("\r\n")

    def send(self, *fs):
        self.w.write((TAB.join(str(f) for f in fs) + "\r\n").encode())

    async def req(self, *fs, timeout=5):
        self.send(*fs)
        out = []
        while True:
            line = await self.line(timeout)
            out.append(line)
            if fields(line)[0] in ("OK", "ERROR", "ASK", "MORE"):
                return out

    def close(self):
        self.w.close()


class Listeners(unittest.IsolatedAsyncioTestCase):
    """One parlord for the class, with a message of the day and a phrase file that hold TABs."""

    @classmethod
    def setUpClass(cls):
        cls.dir = tempfile.mkdtemp(prefix="pnwire")
        cls.addClassCleanup(shutil.rmtree, cls.dir, True)
        cls.keys = os.path.join(cls.dir, "keys")
        os.mkdir(cls.keys)
        frontends.write_key(cls.keys, "web", "frontend")
        paths = {}
        for name, text in (("motd", "Welcome\tto the\ttest\n\tindented\nplain\n"),
                           ("phrases", "Hello\tfriend\nGood\t\tluck\nplain\n"), ("settings", "chat.mode=preset\n")):
            paths[name] = os.path.join(cls.dir, name + ".txt")
            with open(paths[name], "w") as f:
                f.write(text)
        cls.port, cls.ext = free_port(), free_port()
        cls.proc = procs.spawn("parlord", "--port", cls.port, "--frontend-port", cls.ext, "--keys", cls.keys,
                               "--auth", "none", "--motd", paths["motd"], "--phrases", paths["phrases"],
                               "--settings-file", paths["settings"], "--rate", "1000", "--burst", "1000",
                               stderr=subprocess.DEVNULL)
        cls.addClassCleanup(procs.stop, cls.proc)

    async def connections(self):
        """The two listeners: a client of the public port and one of the extension channel."""
        pub = await Client.connect(self.port)
        ext = await Ext.connect(self.ext, os.path.join(self.keys, "web.key"))
        self.addCleanup(pub.close)
        self.addCleanup(ext.close)
        return pub, ext

    async def test_the_message_of_the_day_has_no_tab_in_its_lines(self):
        for c in await self.connections():
            out = await c.req("GET", "motd")
            self.assertEqual(out, ["TEXT\tWelcome    to the    test", "TEXT\t    indented", "TEXT\tplain", "OK"])
            for line in out[:-1]:
                self.assertEqual(len(fields(line)), 2)

    async def test_the_preset_phrases_have_no_tab_in_their_lines(self):
        for c in await self.connections():
            out = await c.req("CHATMODE")
            self.assertEqual(out, ["CHATMODE\tMODE\tpreset", "CHATMODE\t1\tHello    friend",
                                   "CHATMODE\t2\tGood        luck", "CHATMODE\t3\tplain", "OK\t3"])
            for line in out[1:-1]:
                self.assertEqual(len(fields(line)), 3)

    async def test_a_phrase_with_tabs_can_be_said_by_its_number(self):
        pub, _ = await self.connections()
        await pub.signin("tabby")
        out = await pub.req("NEW", "reversi", "standard")
        tid = fields(out[0])[1]
        self.assertEqual(code(await pub.req("JOIN", tid)), "OK")
        self.assertEqual(code(await pub.req("CHAT", tid, "1")), "OK")
        out = await pub.req("EVENTS", tid, "0", "kinds=CHAT")
        said = [l for l in out if fields(l)[3:4] == ["CHAT"]]
        self.assertEqual(said, ["EVENT\t%s\t%s\tCHAT\t0\tHello    friend" % (tid, fields(said[0])[2])])
        self.assertEqual(len(fields(said[0])), 6)

    async def test_a_line_of_127_characters_is_read(self):
        pub, ext = await self.connections()
        for c in (pub, ext):
            self.assertEqual(await c.req("A" * 127), ["ERROR\tUNKNOWN\tthere is no such request"])
            self.assertEqual(code(await c.req("GAMES")), "OK")        # the connection goes on

    async def test_a_line_longer_than_127_characters_is_too_long_and_closes_the_connection(self):
        for length in (128, 129, 200, 5000, 100000):
            for c in await self.connections():
                c.send("X" * length)
                try:
                    self.assertEqual(await c.line(), "ERROR\tTOOLONG\tlines are 127 characters at most", length)
                    self.assertEqual(await asyncio.wait_for(c.r.read(), 5), b"", length)
                except ConnectionResetError:
                    # The core closed with most of the line unread, and some systems then reset the connection
                    # before the client has read the reply. A long enough line can do that.
                    self.assertGreaterEqual(length, 5000)

    async def test_a_long_request_with_fields_is_too_long(self):
        for c in await self.connections():
            out = await c.req("CHAT", "1", "x" * 121)       # 128 characters with the TABs
            self.assertEqual(out, ["ERROR\tTOOLONG\tlines are 127 characters at most"])

    async def test_verbs_are_case_insensitive_on_both_listeners(self):
        for c in await self.connections():
            want = await c.req("GAMES")
            self.assertEqual(await c.req("games"), want)
            self.assertEqual(await c.req("Games"), want)

    async def test_an_unknown_request_and_a_removed_one(self):
        for c in await self.connections():
            self.assertEqual(await c.req("FROB"), ["ERROR\tUNKNOWN\tthere is no such request"])
            self.assertEqual(code(await c.req("HELO", "ann")), "UNKNOWN")

    async def test_a_request_before_sign_in_is_nohelo_on_both_listeners(self):
        for c in await self.connections():
            self.assertEqual(await c.req("LIST"), ["ERROR\tNOHELO\tsign in first"])
            self.assertEqual(await c.req("NEW", "reversi", "standard"), ["ERROR\tNOHELO\tsign in first"])

    async def test_a_byte_that_is_not_printable_ascii_is_syntax_on_both_listeners(self):
        pub, ext = await self.connections()
        for c in (pub, ext):
            for bad in (b"\x01", b"\x7f", b"\x80", b"\xc3\xa9", b"\xff"):
                c.w.write(b"GAMES" + bad + b"\r\n")
                out = await c.read_reply() if c is pub else [await c.line()]
                self.assertEqual(code(out), "SYNTAX", bad)
            self.assertEqual(code(await c.req("TIME")), "OK")       # the connection goes on

    async def test_a_tab_is_a_separator_on_both_listeners(self):
        pub, ext = await self.connections()
        for c in (pub, ext):
            self.assertEqual(code(await c.req("GET", "motd", "x")), "SYNTAX")
            self.assertEqual(code(await c.req("GET")), "SYNTAX")
            self.assertEqual(code(await c.req("GET", "motd", "")), "OK")
            self.assertEqual(code(await c.req("GET", "", "motd")), "SYNTAX")

    async def test_unknown_option_and_repeated_option_on_both_listeners(self):
        pub, ext = await self.connections()
        for c in (pub, ext):
            out = await c.req("SIGNIN", "zed", "bogus=SECRETVALUE")
            self.assertEqual(code(out), "BADOPT")
            self.assertNotIn("SECRETVALUE", "".join(out))
            self.assertEqual(code(await c.req("SIGNIN", "zed", "caps=t", "caps=t")), "SYNTAX")


# ---- part 3: external text that holds TABs --------------------------------------------------------------

class TextIn(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.rig = await Rig().start()
        self.addAsyncCleanup(self.rig.stop)
        self.ann = await self.rig.player("ann")
        self.bob = await self.rig.player("bob")
        self.web = await self.rig.player("webann", frontend="web")
        self.tid = (await self.ann.req("NEW", "reversi", "standard"))[0].split(TAB)[1]
        await self.ann.ok("JOIN", self.tid)

    async def test_a_tab_in_typed_text_is_an_extra_field(self):
        self.assertEqual(code(await raw(self.ann, "CHAT\t%s\ta\tb" % self.tid)), "SYNTAX")
        self.assertEqual(code(await raw(self.ann, "IDENTIFY\tPROGRAM\ta\tb")), "SYNTAX")
        self.assertEqual(code(await raw(self.ann, "PROFILE\tSET\tmachine\ta\tb")), "SYNTAX")
        self.assertEqual(code(await raw(self.ann, "REPORT\t-\t\ta\tb")), "SYNTAX")
        self.assertEqual(code(await raw(self.ann, "REPORTTEXT\ta\tb")), "SYNTAX")
        self.assertEqual(code(await raw(self.ann, "PREFS\tSET\tk\ta\tb")), "SYNTAX")

    async def test_chat_text_with_a_tab_that_reaches_the_core_has_four_spaces(self):
        """A client that does not convert what a person types passes the text to the core by another route than
        a request line, as a server extension does. The core converts the TAB before it cleans the text."""
        for who in (self.ann, self.web):
            if who is self.web:
                await self.web.ok("WATCH", self.tid)
            out = await self.rig.srv.cmd_chat(who.sess, [self.tid, "hello\tthere"], {})
            self.assertEqual(out, [wire.ok()])
        out = await self.ann.ok("EVENTS", self.tid, "0", "kinds=CHAT")
        chats = [l for l in out if fields(l)[3:4] == ["CHAT"]]
        self.assertEqual(len(chats), 2)
        for line in chats:
            self.assertEqual(len(fields(line)), 6, line)
            self.assertEqual(fields(line)[5], "hello    there")

    async def test_chat_check_of_the_extension_converts_a_tab(self):
        out = await self.rig.srv.cmd_chat(self.web.sess, ["-", "hello\tthere"], {})
        self.assertEqual(out, [wire.join("OK", "hello    there")])
        self.assertEqual(len(fields(out[0])), 2)

    async def test_identify_text_with_a_tab(self):
        out = await self.rig.srv.cmd_identify(self.ann.sess, ["PROGRAM", "Term\t1.0"], {})
        self.assertEqual(out, [wire.ok()])
        self.assertEqual(self.ann.sess.prog, "Term 1.0")
        out = await self.rig.srv.cmd_identify(self.ann.sess, ["MACHINE", "\tMac\t\tPlus\t"], {})
        self.assertEqual(self.ann.sess.mach, "Mac Plus")
        out = await self.ann.ok("IDENTIFY")
        self.assertEqual(out, ["IDENTIFY\tPROGRAM\tTerm 1.0", "IDENTIFY\tMACHINE\tMac Plus"])

    async def test_the_preferred_machine_with_a_tab(self):
        await self.rig.srv.cmd_profile(self.ann.sess, ["SET", "machine", "Mac\tPlus"], {})
        out = await self.ann.ok("PROFILE")
        self.assertIn("PROFILE\tPREFERRED\tMac Plus", out)
        for line in out:
            self.assertNotIn("\t\t", line)

    async def test_a_report_reason_with_a_tab(self):
        out = await self.rig.srv.cmd_report(self.ann.sess, [self.tid, "", "rude\tand\tloud"], {})
        self.assertEqual(out, [wire.ok()])
        reason = self.rig.srv.store.reports(1)[0]["reason"]
        self.assertNotIn(TAB, reason)
        self.assertEqual(reason, "rude    and    loud")
        await self.rig.srv.cmd_reporttext(self.ann.sess, ["more\ttext"], {})
        await self.rig.srv.cmd_report(self.ann.sess, [self.tid, "", "again"], {})
        self.assertEqual(self.rig.srv.store.reports(1)[0]["reason"], "again more    text")

    async def test_a_preference_value_with_a_tab_cannot_be_sent_and_text_in_is_the_fallback(self):
        out = await self.rig.srv.cmd_prefs(self.ann.sess, ["SET", "k", "a\tb"], {})
        self.assertEqual(out, [wire.ok()])
        self.assertEqual(await self.ann.ok("PREFS", "LIST"), ["PREF\tk\ta    b"])

    def test_text_in_and_printable_field(self):
        self.assertEqual(wire.text_in("a\tb"), "a    b")
        self.assertEqual(wire.text_in("\t\t"), " " * 8)
        self.assertEqual(wire.text_in(5), "5")
        self.assertEqual(wire.printable_field("a\tb\x01cé"), "a    b c ")
        self.assertEqual(wire.join("a\tb", "c"), "a    b\tc")
        self.assertEqual(wire.ok("a\tb", ""), "OK\ta    b")
        self.assertEqual(wire.err("X", "a\tb"), "ERROR\tX\ta    b")
        self.assertEqual(len(wire.err("X", "y" * 200)), wire.MAXLINE)
        self.assertEqual(wire.fit_last(["EVENT", "1", "2", "CHAT", "0", "z" * 200]), "EVENT\t1\t2\tCHAT\t0\t" + "z" * 110)
        self.assertEqual(wire.fit_last(["a\tb"]), "a    b")


TAB_GAME = '''
INFO = {"type": "tabgame", "ver": 1, "name": "Tab\\tGame", "rules": ["standard"], "min": 2, "max": 2, "flags": [],
        "options": [], "geometry": True, "say": True}


def op_info(req):
    return INFO


def op_geometry(req):
    return {"geometry": [["BRD", "a\\tb", "3"]]}


def op_new(req):
    return {"state": {"turn": 0, "n": 0}, "events": [["NEXT", "0"]]}


def op_view(req):
    st, seat = req["state"], req.get("seat", -1)
    return {"wire": [["V", "x\\ty", str(st["n"])], ["W", str(st["turn"])]], "geometry": [],
            "status": "Your\\tmove" if seat == st["turn"] else "Wait\\tfor it"}


def op_moves(req):
    st = req["state"]
    return {"moves": [["m\\t1"], ["m2"]] if req.get("seat") == st["turn"] else []}


def op_apply(req):
    st, seat, move = req["state"], req["seat"], req.get("move") or []
    if move == ["bad"]:
        return {"error": "bad\\tmove"}
    if req.get("check"):
        return {"info": "fine\\tmove"}
    n = st["n"] + 1
    out = {"state": {"turn": 1 - seat, "n": n}, "events": [["SAID", str(seat), "a\\tb"], ["NEXT", str(1 - seat)]]}
    if n >= 2:
        out["end"] = ["win", "0", "won\\tit"]
    return out


def op_say(req):
    return {"say": "played\\tit"}


OPS = {"info": op_info, "geometry": op_geometry, "new": op_new, "view": op_view, "moves": op_moves,
       "apply": op_apply, "say": op_say}
'''


class PluginText(unittest.IsolatedAsyncioTestCase):
    """A plugin whose every line has a TAB inside an element: the core converts each element, then joins."""

    async def asyncSetUp(self):
        self.dir = tempfile.mkdtemp(prefix="pnplug")
        self.addCleanup(shutil.rmtree, self.dir, True)
        os.mkdir(os.path.join(self.dir, "tabgame"))
        with open(os.path.join(self.dir, "tabgame", "plugin.py"), "w") as f:
            f.write(TAB_GAME)
        self.rig = await Rig(plugin_dir=self.dir).start()
        self.addAsyncCleanup(self.rig.stop)
        self.ann = await self.rig.player("ann")
        self.bob = await self.rig.player("bob")
        self.tid = (await self.ann.req("NEW", "tabgame", "standard"))[0].split(TAB)[1]
        await self.ann.ok("JOIN", self.tid)
        await self.bob.ok("JOIN", self.tid)

    async def test_the_name_of_the_game(self):
        self.assertEqual(await self.ann.ok("GAMES"), ["GAME\ttabgame/1\tstandard\tTab    Game\t2\t2"])

    async def test_the_static_data(self):
        self.assertEqual(await self.ann.ok("RULES", "tabgame", "standard"), ["RULE\tBRD\ta    b\t3"])

    async def test_the_events_and_the_bodies(self):
        out = await self.ann.req("MOVE", self.tid, "m2")
        self.assertEqual(out, [wire.ok()])
        out = await self.ann.ok("EVENTS", self.tid, "0", "flags=M")
        self.assertIn("BRD\ta    b\t3", out)
        self.assertIn("EVENT\t%s\t7\tSAID\t0\ta    b" % self.tid, out)
        lines = [l for l in out if not l.startswith("EVENT")]
        self.assertIn("V\tx    y\t1", lines)
        self.assertIn("S\tWait    for it", lines)
        self.assertIn("MOVE\tplayed it", out)
        mine = await self.bob.ok("EVENTS", self.tid, "0", "flags=M")
        self.assertIn("M\tm    1", mine)
        self.assertIn("M\tm2", mine)
        self.assertIn("S\tYour    move", mine)
        self.assertEqual([len(fields(l)) for l in mine if fields(l)[0] == "M"], [2, 2])

    async def test_a_check_and_an_error(self):
        await self.ann.ok("MOVE", self.tid, "m2")
        out = await self.bob.req("CHECK", self.tid, "m2")
        self.assertEqual(out, ["OK\tfine    move"])
        out = await self.bob.req("MOVE", self.tid, "bad")
        self.assertEqual(out, ["ERROR\tILLEGAL\tbad    move"])

    async def test_the_end_of_the_game(self):
        await self.ann.ok("MOVE", self.tid, "m2")
        await self.bob.ok("MOVE", self.tid, "m2")
        out = await self.ann.ok("EVENTS", self.tid, "0", "kinds=END")
        ends = [l for l in out if fields(l)[3:4] == ["END"]]
        self.assertEqual(len(ends), 1)
        self.assertEqual(fields(ends[0])[4:], ["win", "0", "won    it"])

    async def test_no_line_of_the_plugin_has_a_surprise_field(self):
        await self.ann.ok("MOVE", self.tid, "m2")
        out = await self.ann.ok("EVENTS", self.tid, "0")
        self.assertEqual([len(fields(l)) for l in out if fields(l)[0] == "V"], [3])
        self.assertEqual([len(fields(l)) for l in out if fields(l)[0] == "S"], [2])
        self.assertEqual([len(fields(l)) for l in out if fields(l)[0] == "BRD"], [3])


# ---- part 4: no line the core sends holds a TAB inside a field -------------------------------------------

# The fields each message type has, as (fewest, most), by its first field. A line that is cut into more or
# fewer fields than its type has holds a TAB inside a field, or lost one.
SHAPE = {
    "OK": (1, 3), "ERROR": (2, 3), "ASK": (4, 6), "INFO": (2, 2), "MORE": (1, 2), "TEXT": (1, 2),
    "GAME": (6, 7), "RULE": (2, 8), "SERVICE": (4, 5), "TIME": (6, 6), "TAG": (2, 2), "PLAYER": (3, 4),
    "TABLE": (2, 12), "INVITATION": (5, 8), "RANK": (4, 8), "KEY": (6, 6), "PREF": (3, 3), "IGNORE": (2, 2),
    "CHATMODE": (3, 3), "PROFILE": (3, 9), "IDENTIFY": (3, 3), "NOTICE": (2, 12), "DIALOG": (2, 3),
    "EVENT": (4, 40), "TABLEDATA": (3, 3),
}
BODY = ("RULES", "BOARD", "TURN")


def check_shapes(test, lines):
    """Every head line of a reply has the fields its type has. The body lines after an event are the game's own,
    counted by the event."""
    skip = 0
    for line in lines:
        if skip:
            skip -= 1
            continue
        f = fields(line)
        test.assertIn(f[0], SHAPE, line)
        lo, hi = SHAPE[f[0]]
        test.assertTrue(lo <= len(f) <= hi, (line, len(f)))
        test.assertTrue(all(" " <= c <= "~" or c == TAB for c in line), line)
        test.assertLessEqual(len(line), wire.MAXLINE, line)
        if f[0] == "EVENT" and len(f) >= 5 and f[3] in BODY and f[4].isdigit() and f[3] != "TURN":
            skip = int(f[4])
        elif f[0] == "EVENT" and len(f) == 8 and f[3] == "TURN":
            skip = int(f[7])


class NoTabInAField(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.rig = await Rig().start()
        self.addAsyncCleanup(self.rig.stop)
        self.ann = await self.rig.player("ann")
        self.bob = await self.rig.player("bob")
        self.cy = await self.rig.player("cy")
        tid = (await self.ann.req("NEW", "reversi", "standard"))[0].split(TAB)[1]
        self.tid = tid
        await self.ann.ok("JOIN", tid)
        await self.bob.ok("JOIN", tid)
        await self.cy.ok("WATCH", tid)
        await self.ann.ok("MOVE", tid, "d3")
        await self.ann.ok("CHAT", tid, "hello there")
        await self.cy.ok("CHAT", tid, "from the watcher")
        await self.ann.ok("PROFILE", "SET", "machine", "A Mac")
        await self.ann.ok("PREFS", "SET", "color", "blue")
        await self.ann.ok("IDENTIFY", "PROGRAM", "Test 1.0")
        await self.ann.ok("IGNORE", "ADD", "cy")

    SAMPLE = (
        ("GAMES",), ("SERVICES",), ("TIME",), ("GET", "motd"), ("GET", "terms"), ("CHATMODE",), ("TOP",), ("WHO",),
        ("LIST",), ("LIST", "open"), ("LIST", "mine", "fields=id,game"), ("INVITATIONS",), ("PROFILE",),
        ("PROFILE", "bob"), ("PREFS", "LIST"), ("PREFS", "GET", "color"), ("IGNORE", "LIST"), ("KEY", "LIST"),
        ("FEED",), ("IDENTIFY",), ("RULES", "reversi", "standard"), ("EVENTS", "TID", "0"),
        ("EVENTS", "TID", "0", "flags=MC"), ("EVENTS", "TID", "3", "kinds=BOARD,CHAT"), ("EVENTS", "TID", "0", "kinds=-"),
        ("MOVE", "TID", "d3"), ("MOVE", "TID", "zz"), ("CHECK", "TID", "c5"), ("EVENTS", "TID", "99"),
        ("NEW", "chess", "standard"), ("JOIN", "99"), ("FROB",), ("LIST", "bogus=1"),
    )

    async def test_every_line_has_the_fields_of_its_type(self):
        for who in (self.ann, self.bob, self.cy):
            for req in self.SAMPLE:
                req = tuple(self.tid if f == "TID" else f for f in req)
                out = await who.req(*req)
                self.assertTrue(out, req)
                check_shapes(self, out)

    async def test_the_same_on_the_extension_channel(self):
        web = await self.rig.player("webcy", frontend="web")
        for req in self.SAMPLE + (("LIST", "all"), ("NOTICES",), ("TABLEDATA", "LIST", "TID")):
            req = tuple(self.tid if f == "TID" else f for f in req)
            out = await web.req(*req)
            check_shapes(self, out)

    async def test_text_with_tabs_made_by_the_server_never_breaks_a_line(self):
        for text in ("a\tb", "\t", "a\t\tb\t"):
            self.assertEqual(len(fields(wire.join("TEXT", text))), 2)
            self.assertEqual(len(fields(wire.err("X", text))), 3)
            self.assertEqual(len(fields(wire.ok(text))), 2)
            self.assertEqual(len(fields(wire.fit_last(["EVENT", "1", "2", "CHAT", "0", text]))), 6)


class WireOnTheSocket(unittest.IsolatedAsyncioTestCase):
    """The same count for the lines that come over the public port."""

    @classmethod
    def setUpClass(cls):
        cls.port = free_port()
        cls.proc = procs.spawn("parlord", "--port", cls.port, "--auth", "none", "--frontend-port", 0,
                               "--rate", "1000", "--burst", "1000", stderr=subprocess.DEVNULL)
        cls.addClassCleanup(procs.stop, cls.proc)

    async def test_the_lines_of_a_session(self):
        a, b = await Client.connect(self.port), await Client.connect(self.port)
        self.addCleanup(a.close)
        self.addCleanup(b.close)
        await a.signin("ann")
        await b.signin("bob")
        tid = fields((await a.req("NEW", "mancala", "kalah"))[0])[1]
        await a.req("JOIN", tid)
        await b.req("JOIN", tid)
        await a.req("CHAT", tid, "hi")
        for c in (a, b):
            for req in (("GAMES",), ("WHO",), ("LIST",), ("PROFILE",), ("EVENTS", tid, "0", "flags=MC"),
                        ("EVENTS", tid, "0"), ("TIME",), ("FEED",), ("RULES", "mancala", "kalah")):
                out = await c.req(*req)
                check_shapes(self, out)


if __name__ == "__main__":
    unittest.main()
