"""The blocked-words list for player names (docs/accounts.md, Blocked words, parlord/inputcheck.py): the folding,
the exceptions, the list's file, off by default, the one fixed sentence on every way to sign up, the count in the
daily summary, and that the refused text is not logged.

The core's own requests run in this process (the public port's and the extension channel's both go through
Server.dispatch). The web, telnet and the public port's socket run against a live parlord.

    python3 -m unittest discover -s tests -p "test_blocked_words.py"
"""
import asyncio
import contextlib
import io
import os
import re
import shutil
import sys
import tempfile
import unittest

from test_adapters import Browser, Client as TelnetClient, Stack
from test_alerts import Base as AlertsBase
from test_auth import T, frontend, public, req, say, server
from test_core import ROOT
from wireclient import Client

sys.path.insert(0, ROOT)
from adapters import common  # noqa: E402
from parlord import auth, inputcheck  # noqa: E402
from parlord.inputcheck import REFUSAL, BlockedWords  # noqa: E402

REFUSED = T("ERROR", "REFUSED", REFUSAL)
# Harmless stand-ins for a real list: "zork" and "plugh" are the words, and the rest is built around them.
LIST = """# a list for the tests
zork
  Plugh
+zorkmid
+zorkville

x y z
"""


def listed(text=LIST):
    return BlockedWords.parse(text)


def with_list(srv, text=LIST):
    srv.inputs.add(listed(text))
    return srv


class Folding(unittest.TestCase):
    def test_case_accents_and_separators(self):
        self.assertEqual(inputcheck.fold("ZoRk"), "zork")
        self.assertEqual(inputcheck.fold("Zörk"), "zork")
        self.assertEqual(inputcheck.fold("Zòrḱ"), "zork")
        self.assertEqual(inputcheck.fold("z-o_r.k"), "zork")
        self.assertEqual(inputcheck.fold("ｚｏｒｋ"), "zork")          # full-width letters fold by NFKD
        self.assertEqual(inputcheck.fold("z o r k"), "zork")
        self.assertEqual(inputcheck.fold(""), "")
        self.assertEqual(inputcheck.fold(None), "")

    def test_look_alikes(self):
        self.assertEqual(inputcheck.fold("z0rk"), "zork")
        self.assertEqual(inputcheck.fold("Z0RK"), "zork")
        self.assertEqual(inputcheck.fold("2ork"), "zork")
        self.assertEqual(inputcheck.fold("p1ugh"), inputcheck.fold("plugh"))      # 1 is an i and an l alike
        self.assertEqual(inputcheck.fold("pIugh"), inputcheck.fold("plugh"))
        self.assertEqual(inputcheck.fold("p!ugh"), inputcheck.fold("p1ugh"))
        self.assertEqual(inputcheck.fold("@$$"), "ass")
        self.assertEqual(inputcheck.fold("5h17"), "shit")
        self.assertEqual(inputcheck.fold("b8"), "bb")
        self.assertEqual(inputcheck.fold("e3"), "ee")
        self.assertEqual(inputcheck.fold("a4"), "aa")
        self.assertEqual(inputcheck.fold("t7+"), "ttt")

    def test_every_digit_and_sign_in_the_table_is_documented(self):
        with open(os.path.join(ROOT, "docs", "accounts.md"), encoding="utf-8") as f:
            doc = f.read()
        for char, letter in inputcheck.LOOK_ALIKES.items():
            row = re.search(r"^\| `%s` \| (.*) \|$" % letter, doc, re.M)
            self.assertIsNotNone(row, letter)
            self.assertIn("`%s`" % char, row.group(1), char)


class TheList(unittest.TestCase):
    def test_a_list_refuses_a_name_that_contains_a_word(self):
        words = listed()
        for name in ("zork", "ZORK", "Zork", "z0rk", "xx-zork", "zork-9", "z_o_r_k", "z-0-r-k", "mrzork", "P1ugh",
                     "plugh", "pIugh", "pl-ugh", "ab-z0r-k"):
            self.assertTrue(words.refuses("name", name), name)

    def test_a_name_without_a_word_passes(self):
        words = listed()
        for name in ("ann", "bob", "zor", "plug", "z-o-r-x", "amy-lee", "1in1e6", "r2_d2", "a"):
            self.assertFalse(words.refuses("name", name), name)

    def test_a_word_inside_a_longer_name_is_a_hit_by_design(self):
        self.assertTrue(listed().refuses("name", "Zorkstone"))

    def test_an_exception_takes_its_piece_out_first(self):
        words = listed()
        self.assertFalse(words.refuses("name", "zorkmid"))
        self.assertFalse(words.refuses("name", "Zork-Mid"))
        self.assertFalse(words.refuses("name", "ann-zorkville"))
        self.assertFalse(words.refuses("name", "Z0RKV1LLE"))
        self.assertTrue(words.refuses("name", "zorkmidzork"))          # another hit beside the exception
        self.assertTrue(words.refuses("name", "zorkzorkmid"))
        self.assertTrue(words.refuses("name", "zorkmid-zorkville-zork"))

    def test_nothing_matches_across_the_cut_of_an_exception(self):
        words = BlockedWords(["abcd"], ["xx"])
        self.assertTrue(words.refuses("name", "abcd"))
        self.assertFalse(words.refuses("name", "abxxcd"))

    def test_other_kinds_are_not_checked(self):
        self.assertFalse(listed().refuses("motd", "zork"))

    def test_the_file_format(self):
        logged = []
        words = BlockedWords.parse(LIST + "ab\n+\n--\n", logged.append)
        self.assertEqual(words.words, {"zork", "piugh", "xyz"})        # the l of plugh is folded to an i, and spaces go
        self.assertEqual(words.allowed, ["zorkviiie", "zorkmid"])      # the longest first
        self.assertEqual(len(logged), 3)
        self.assertTrue(all(re.match(r"line \d+ ", l) for l in logged))

    def test_a_short_entry_is_left_out_so_it_cannot_match_everything(self):
        self.assertFalse(BlockedWords.parse("ab\ns\n"))
        self.assertTrue(BlockedWords.parse("abc\n"))

    def test_empty_and_comment_only_files_block_nothing(self):
        for text in ("", "\n\n", "# a comment\n# another\n", "+zork\n"):
            words = BlockedWords.parse(text)
            self.assertFalse(words, text)
            self.assertFalse(words.refuses("name", "zork"), text)

    def test_a_file_on_disk(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        path = os.path.join(d, "blocked-words.txt")
        logged = []
        with open(path, "wb") as f:
            f.write(LIST.replace("\n", "\r\n").encode("utf-8"))
        words = inputcheck.load(path, logged.append)
        self.assertEqual(len(words.words), 3)
        self.assertTrue(words.refuses("name", "zork"))
        self.assertEqual(logged, ["blocked words: 3 words and 2 exceptions read"])
        self.assertFalse(inputcheck.load(None))
        for bad in (b"\xff\xfe zork", b"z" * (inputcheck.FILE_BYTES + 1)):
            logged = []
            with open(path, "wb") as f:
                f.write(bad)
            self.assertFalse(inputcheck.load(path, logged.append))
            self.assertEqual(len(logged), 1)
            self.assertIn("no word is blocked", logged[0])
        logged = []
        self.assertFalse(inputcheck.load(os.path.join(d, "none.txt"), logged.append))
        self.assertIn("no word is blocked", logged[0])

    def test_the_sample_file_blocks_nothing(self):
        path = os.path.join(ROOT, "deploy", "blocked-words.example.txt")
        with open(path, encoding="utf-8") as f:
            text = f.read()
        self.assertFalse(BlockedWords.parse(text), "the sample holds no word")
        self.assertTrue(all(l.startswith("#") or not l.strip() for l in text.splitlines()), "only comments")

    def test_the_checker_asks_each_provider_and_counts(self):
        counted = []
        inputs = inputcheck.Inputs(counted.append)
        self.assertTrue(inputs.check("name", "zork"))                    # no provider, nothing refused
        inputs.add(listed())

        class Motd:
            def refuses(self, kind, text):
                return kind == "motd" and "x" in text
        inputs.add(Motd())
        self.assertFalse(inputs.check("name", "zork"))
        self.assertTrue(inputs.check("name", "ann"))
        self.assertFalse(inputs.check("motd", "x"))
        self.assertEqual(counted, ["name", "motd"])


class AtTheCore(unittest.IsolatedAsyncioTestCase):
    """The public port and the extension channel run the same requests, so each is asked with every sign-in and
    sign-up pair."""

    PAIRS = (("none", None), ("password", None), ("password", "email"))

    async def test_a_listed_name_is_refused_with_one_sentence_by_every_pair_and_door(self):
        for signin, signup in self.PAIRS:
            for door in (public, frontend):
                srv = with_list(server(signin, signup))
                for name in ("zork", "Z0rk", "a-z-o-r-k", "xplughx"):
                    conn = door()
                    self.assertEqual(await say(srv, conn, "REGISTER", name), REFUSED, (signin, signup, name))
                    self.assertIsNone(srv.accounts.player(name))
                    self.assertIsNone(conn.pending)

    async def test_the_same_names_are_fine_when_no_list_is_set(self):
        for signin, signup in self.PAIRS:
            srv = server(signin, signup)
            self.assertFalse((await say(srv, public(), "REGISTER", "zork")).startswith("ERROR"))
        srv = server("none")
        srv.inputs.add(BlockedWords())                                  # an empty list too
        self.assertEqual(await say(srv, public(), "REGISTER", "zork"), T("OK", "-"))

    async def test_an_exception_lets_the_name_sign_up(self):
        srv = with_list(server("none"))
        self.assertEqual(await say(srv, public(), "REGISTER", "zorkmid"), T("OK", "-"))
        self.assertIsNotNone(srv.accounts.player("zorkmid"))

    async def test_a_name_with_an_account_from_before_still_signs_in(self):
        srv = server("none")
        self.assertEqual(await say(srv, public(), "REGISTER", "zork"), T("OK", "-"))
        with_list(srv)
        self.assertEqual(await say(srv, public(), "SIGNIN", "zork"), T("OK", "-"))

    async def test_the_charset_and_the_other_name_rules_keep_their_own_errors(self):
        srv = with_list(server("none"))
        self.assertEqual(await say(srv, public(), "REGISTER", "zork!"),
                         T("ERROR", "SYNTAX", "a name is letters, digits, - and _ up to 12"))
        self.assertEqual(await say(srv, public(), "REGISTER", "abcdefghijklm"),
                         T("ERROR", "SYNTAX", "a name is letters, digits, - and _ up to 12"))
        self.assertEqual((await say(srv, public(), "REGISTER", "1234")).split("\t")[:2], ["ERROR", "NAMERULE"])
        self.assertEqual((await say(srv, public(), "REGISTER", "admin")).split("\t")[:2], ["ERROR", "RESERVED"])

    async def test_a_taken_name_is_told_as_always(self):
        srv = server("none")
        await say(srv, public(), "REGISTER", "zork")
        with_list(srv)
        self.assertEqual((await say(srv, public(), "REGISTER", "zork")).split("\t")[:2], ["ERROR", "NAMEINUSE"])

    async def test_the_last_check_when_the_account_is_made(self):
        srv = with_list(server("password"))
        refusal = auth.create(srv.accounts, "zork")
        self.assertEqual(refusal[:3], ("err", "REFUSED", REFUSAL))
        self.assertIsNone(srv.accounts.player("zork"))
        self.assertEqual(auth.create(srv.accounts, "ann")[0], "ok")

    async def test_the_refusal_names_no_word_and_logs_nothing(self):
        srv = with_list(server("password", "email"))
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            lines = await req(srv, public(), "REGISTER", "xx-zork-xx")
        self.assertEqual(lines, [REFUSED])
        self.assertEqual(out.getvalue() + err.getvalue(), "")

    async def test_trying_names_counts_against_the_address_like_other_sign_ups(self):
        srv = with_list(server("none"))
        n = auth.SIGNUPS_PER_SOURCE[0]
        conn = frontend()
        await say(srv, conn, "SOURCE", "203.0.113.9")
        for i in range(n):
            self.assertEqual(await say(srv, conn, "REGISTER", "zork%d" % i), REFUSED, i)
        out = await say(srv, conn, "REGISTER", "zork-again")
        self.assertEqual(out.split("\t")[:2], ["ERROR", "BUSY"])
        other = frontend()
        await say(srv, other, "SOURCE", "203.0.113.10")                  # another address is not held
        self.assertEqual(await say(srv, other, "REGISTER", "zork"), REFUSED)

    async def test_a_name_is_checked_before_an_address_is_asked_for(self):
        srv = with_list(server("password", "email"))
        out = await say(srv, public(), "REGISTER", "zork")
        self.assertEqual(out, REFUSED)                                   # not ASK email
        self.assertIsNone(getattr(srv.auth.mailer, "last", None))


class TheDailySummary(AlertsBase):
    async def test_refusals_are_counted_by_kind_without_the_text(self):
        srv = self.make("none")
        with_list(srv)
        for name in ("zork", "xzorkx", "plugh"):
            self.assertEqual(await say(srv, public_conn(), "REGISTER", name), REFUSED)
        self.assertEqual(await say(srv, public_conn(), "REGISTER", "ann"), T("OK", "-"))
        self.assertEqual(self.al.day["refused"], {"name": 3})
        body = self.al.summary(self.clock.at)[1]
        self.assertIn("Refused input\n\n3 inputs were refused by the input check (name 3).", body)
        for text in ("zork", "plugh"):
            self.assertNotIn(text, body.lower())
        self.assertEqual(self.al.day["refused"], {})                      # a new day begins

    async def test_one_refusal_and_a_day_without_any(self):
        srv = self.make("none")
        with_list(srv)
        self.assertNotIn("Refused input", self.al.summary(self.clock.at)[1] if self.al.day["signups"] else "x")
        await say(srv, public_conn(), "REGISTER", "zork")
        self.assertIn("1 input was refused by the input check (name 1).", self.al.summary(self.clock.at)[1])

    async def test_the_count_survives_a_restart(self):
        srv = self.make("none")
        with_list(srv)
        await say(srv, public_conn(), "REGISTER", "zork")
        self.al.save()
        again = AlertsBase.make(self, "none")
        again.store = srv.store
        reloaded = type(self.al)(again)
        self.assertEqual(reloaded.day["refused"], {"name": 1})

    async def test_no_alert_mail_is_made_by_a_refusal(self):
        srv = self.make("none")
        with_list(srv)
        await say(srv, public_conn(), "REGISTER", "zork")
        await self.flush(30)
        self.assertEqual(self.alert_mail(), [])


def public_conn():
    return public()


class TheFrontEnds(unittest.TestCase):
    """What a player reads, on the ways in that set a name and run the core's sign-up."""

    def test_the_line_programs_show_the_sentence_alone(self):
        """IOS, FIBS, Outland, Checkers (ICDS) and the NSP hosts all show what sign_in_lines returns."""
        class Core:
            auth = "password"
            signup = "password"

            async def register(self, name, kinds):
                raise common.CoreError(REFUSAL, inputcheck.CODE)

            async def signin(self, name, kinds):
                raise common.CoreError("no account named zork here", "NOPLAYER")

        for mode in ("signup", "any"):
            shown = asyncio.run(common.sign_in_lines(Core(), "zork", "pw", None, None, mode))
            self.assertEqual(shown, REFUSAL, mode)


class Ways(Stack):
    """A live core with the list, the web extension and telnet."""
    auth = "password"

    @classmethod
    def setUpClass(cls):
        cls.dir = tempfile.mkdtemp(prefix="pnwords")
        cls.words = os.path.join(cls.dir, "blocked-words.txt")
        with open(cls.words, "w", encoding="utf-8") as f:
            f.write(LIST)
        cls.core_extra = ("--blocked-words", cls.words)
        super().setUpClass()

    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(cls.dir, True)

    def test_the_web_sign_up_says_the_sentence_and_does_not_put_the_text_back(self):
        b = Browser(self.web_port)
        st, _, _, page = b.post("/signup.htm", {"n": "x-zork-x", "agree": "yes"})
        self.assertEqual(st, 200)
        self.assertIn(REFUSAL, page)
        self.assertNotIn("x-zork-x", page)
        self.assertNotIn("name=\"lid\"", page)
        self.assertNotIn("pn", b.jar)
        for word in ("blocked", "list", "word"):
            self.assertNotIn(word, re.sub(r"<[^>]*>", " ", page).lower().replace("password", ""), word)
        st, _, _, page = b.post("/signup.htm", {"n": "zork!", "agree": "yes"})      # the charset rule is its own
        self.assertNotIn(REFUSAL, page)
        st, _, _, page = b.post("/signup.htm", {"n": "zorkmid", "agree": "yes"})    # an exception goes on
        self.assertNotIn(REFUSAL, page)
        self.assertIn("choose a password", page)

    def test_telnet_says_the_sentence_alone(self):
        c = TelnetClient(self.tel_port)
        try:
            c.display = "4"
            c.until("Login")
            c.send("new\r\n")
            c.until("Name you want")
            c.send("Z-0-r-k\r\n")
            c.until(REFUSAL)
            shown = c.raw.decode("latin-1").split("Name you want", 1)[1]
            self.assertNotIn("Can't sign up", shown)
            self.assertNotIn("Z-0-r-k", shown)
            c.until("Login")                                                 # asked again, nothing was made
        finally:
            c.close()

    def test_the_public_port_says_the_sentence(self):
        async def go():
            c = await Client.connect(self.core)
            try:
                return (await c.req("REGISTER", "plugh"), await c.req("REGISTER", "zorkmid"),
                        await c.req("REGISTER", "zork!"))
            finally:
                c.close()
        blocked, allowed, bad = asyncio.run(go())
        self.assertEqual(blocked, [REFUSED])
        self.assertTrue(allowed[-1].startswith("ASK\tpassword"), allowed)
        self.assertEqual(bad, [T("ERROR", "SYNTAX", "a name is letters, digits, - and _ up to 12")])

    def test_the_log_holds_no_refused_name(self):
        b = Browser(self.web_port)
        b.post("/signup.htm", {"n": "zork-log", "agree": "yes"})
        c = TelnetClient(self.tel_port)
        try:
            c.display = "4"
            c.until("Login")
            c.send("new\r\n")
            c.until("Name you want")
            c.send("plugh-log\r\n")
            c.until(REFUSAL)
        finally:
            c.close()
        asyncio.run(asyncio.sleep(0.3))
        log = "\n".join(str(l) for l in self.output)
        self.assertNotIn("zork-log", log)
        self.assertNotIn("plugh-log", log)


if __name__ == "__main__":
    unittest.main()
