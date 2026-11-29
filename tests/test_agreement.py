"""The agreement step of sign-up (docs/accounts.md, The agreement step): the question's wording with a terms
page, with only an age and with neither; the answer n; clients that declared they cannot answer, and clients
that never answer; the record kept with the account, in a database from before it and deleted with the
account; the settings; the admin menus' choice list; the web form's checkbox; telnet's question; and the
WebSocket bridge, which carries the question and the answer to the page.

    python3 -m unittest discover -s tests -p "test_agreement.py"
"""
import asyncio
import os
import sqlite3
import sys
import tempfile
import time
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from adapters import sitefiles, web as W  # noqa: E402
from adapters.common import agreement_of  # noqa: E402
from parlord import admin as PA, agreement, auth, core as pcore  # noqa: E402
from parlord.core import Server, Session  # noqa: E402
from parlord.store import Store  # noqa: E402
from test_admin import FakeWriter  # noqa: E402
from test_auth import first_sign_in, frontend, inf, mail_password, public, say, server  # noqa: E402
from test_site import check  # noqa: E402

TERMS_HASH = "0123456789ab"
ADDRESS = "https://games.example.org/terms.htm"
LABEL = "Type_yes_to_agree"
BOTH_LINES = ["You must be 13 or older and agree", "to the terms and privacy statement.",
              "You can read them at:", ADDRESS]
TERMS_LINES = ["You must agree to the terms and", "privacy statement.", "You can read them at:", ADDRESS]
AGE_LINES = ["You must be 16 or older."]
LABEL_SHOW = "Type_yes_to_agree,_or_show"
TERMS_HTML = ("<title>Terms and privacy</title>\n<h2>What we keep</h2>\n<p>%s</p>\n<ul><li>The name you chose."
              "</li><li>The time you agreed.</li></ul>\n" % " ".join("Sentence %d of the example terms." % i
                                                                      for i in range(40)))


async def declare_terms(srv, hash=TERMS_HASH):
    """The web extension's TRM, and the web address that gives the page its address."""
    ext = Session(FakeWriter(("127.0.0.1", 1)))
    ext.frontend = "web"
    assert (await srv.dispatch(ext, "TRM %s" % hash if hash else "TRM")) == ["OK"]
    srv.set_setting("web.public_url", "https://games.example.org/")
    return ext


class Wording(unittest.TestCase):
    """The table in parlord/agreement.py, and the setting that picks the age."""

    def test_three_templates(self):
        both = agreement.Agreement(13, True, ADDRESS)
        self.assertEqual(both.lines, BOTH_LINES)
        self.assertEqual(both.label, "Type yes to agree")
        self.assertEqual(both.box, "I am 13 or older and agree")
        terms = agreement.Agreement(0, True, ADDRESS)
        self.assertEqual(terms.lines, TERMS_LINES)
        self.assertEqual((terms.label, terms.box), ("Type yes to agree", "I agree"))
        age = agreement.Agreement(16, False)
        self.assertEqual((age.lines, age.label, age.box), (AGE_LINES, "Type yes to agree", "I am 16 or older"))

    def test_a_terms_page_without_an_address(self):
        """No address: the line that leads to it goes too."""
        ag = agreement.Agreement(18, True, "")
        self.assertEqual(ag.lines, ["You must be 18 or older and agree", "to the terms and privacy statement."])

    def test_every_line_fits_a_40_column_screen_and_the_protocol(self):
        """With an address of 31 characters, no line is over 38 characters or over the protocol's 80 bytes
        with its INF prefix, and the address is on a line of its own."""
        address = "https://games.example.org/t.htm"
        self.assertEqual(len(address), 31)
        asked = [agreement.Agreement(age, terms, address) for age in (0, 13, 16, 18) for terms in (True, False)
                 if age or terms]
        self.assertEqual(len(asked), 7)
        for ag in asked:
            for line in ag.lines:
                self.assertLessEqual(len(line), 38, line)
                self.assertLessEqual(len("INF " + line) + 2, pcore.MAXLINE, line)
            if ag.terms:
                self.assertEqual(ag.lines[-1], address)
            self.assertTrue(all(address not in l for l in ag.lines[:-1]), ag.lines)
        for kind, t in agreement.TEXTS["en"].items():
            if isinstance(t, dict):
                for line in t["lines"] + [t.get("where", "")]:
                    self.assertLessEqual(len(line.format(age=18)), 38, (kind, line))
                    self.assertNotIn("{at}", line)

    def test_the_explanation_says_what_the_player_agrees_to(self):
        self.assertEqual(" ".join(agreement.Agreement(13, True, ADDRESS).lines[:2]),
                         "You must be 13 or older and agree to the terms and privacy statement.")
        self.assertEqual(" ".join(agreement.Agreement(0, True, ADDRESS).lines[:2]),
                         "You must agree to the terms and privacy statement.")

    def test_one_table_by_language(self):
        """Every sentence is in TEXTS, so another language is one more entry."""
        self.assertEqual(agreement.LANGUAGE, "en")
        for key in ("label", "label_show"):          # with the colon and space after it, the label fits 40 columns
            self.assertLessEqual(len(agreement.TEXTS["en"][key]) + 2, 40, key)
        keys = set(agreement.TEXTS["en"])
        self.assertEqual(keys, {"age_terms", "terms", "age", "label", "label_show", "declined", "unanswered", "cannot",
                                "unchecked"})

    def test_only_the_fixed_ages(self):
        for good in ("", "0", "13", "16", "18", " 13 "):
            with mock.patch.dict(os.environ, {}, clear=False):
                self.assertIn(agreement.min_age({"signup.min_age": good}), agreement.AGES)
        self.assertEqual(agreement.min_age({"signup.min_age": "16"}), 16)
        agreement._warned.clear()
        for bad in ("12", "14", "21", "-13", "thirteen", "13.5"):
            with mock.patch("sys.stderr") as err:
                self.assertEqual(agreement.min_age({"signup.min_age": bad}), 0, bad)
            self.assertIn("signup.min_age", "".join(c.args[0] for c in err.write.call_args_list), bad)

    def test_the_environment_gives_the_default(self):
        with mock.patch.dict(os.environ, {"PARLOR_SIGNUP_MIN_AGE": "18"}):
            self.assertEqual(agreement.min_age({}), 18)
            self.assertEqual(agreement.min_age({"signup.min_age": "13"}), 13)    # the menus and the file first
            self.assertEqual(agreement.min_age({"signup.min_age": "0"}), 0)
        agreement._warned.clear()
        with mock.patch.dict(os.environ, {"PARLOR_SIGNUP_MIN_AGE": "17"}), mock.patch("sys.stderr"):
            self.assertEqual(agreement.min_age({}), 0)

    def test_the_greeting_line_for_clients(self):
        self.assertEqual(agreement.Agreement(13, True).token(), "13,terms")
        self.assertEqual(agreement.Agreement(0, True).token(), "terms")
        self.assertEqual(agreement.Agreement(18, False).token(), "18")
        for t in ("13,terms", "terms", "18"):
            self.assertEqual(agreement.from_token(t).token(), t)
        self.assertIsNone(agreement.from_token(""))
        self.assertIsNone(agreement.from_token("13x"))
        self.assertEqual(agreement_of(["DOC x", "AGR 16,terms", "OK"]).age, 16)
        self.assertIsNone(agreement_of(["DOC x"]))


class Question(unittest.IsolatedAsyncioTestCase):
    """The step in each sign-up method: the words, y and n, and what is made."""

    def clean_env(self):
        env = mock.patch.dict(os.environ)
        env.start()
        os.environ.pop("PARLOR_SIGNUP_MIN_AGE", None)
        self.addCleanup(env.stop)

    async def asyncSetUp(self):
        self.clean_env()

    async def test_neither_a_terms_page_nor_an_age_asks_nothing(self):
        """A server without site data behaves exactly as before."""
        for signin, signup, first in (("none", None, "OK -"), ("password", "password", "ASK password Choose_a_password"
                                                                                 " secret cred new")):
            srv = server(signin, signup)
            self.assertIsNone(srv.accounts.agreement())
            self.assertFalse([l for l in await srv.dispatch(public(), "PRL") if l.startswith("AGR")])
            self.assertEqual(await say(srv, public(), "REG zed"), first)
        self.assertEqual(server("none").players.get("zed"), None)

    async def test_with_a_terms_page_and_an_age(self):
        srv = server("none")
        srv.set_setting("signup.min_age", "13")
        await declare_terms(srv)
        c = public()
        out = await srv.dispatch(c, "REG ann")
        self.assertEqual(out, inf(*BOTH_LINES) + ["ASK agree " + LABEL])
        self.assertTrue(all(len(l) + 2 <= 80 for l in out), out)
        self.assertNotIn("ann", srv.players)                    # nothing is made until the answer
        self.assertRegex(await say(srv, c, "AUT agree yes"), r"^OK -$")
        self.assertIn("ann", srv.players)

    async def test_with_only_a_terms_page(self):
        srv = server("none")
        await declare_terms(srv)
        out = await srv.dispatch(public(), "REG ann")
        self.assertEqual(out, inf(*TERMS_LINES) + ["ASK agree " + LABEL])
        self.assertTrue(all(len(l) + 2 <= 80 for l in out), out)

    async def test_with_only_an_age(self):
        srv = server("none")
        srv.set_setting("signup.min_age", "16")
        out = await srv.dispatch(public(), "REG ann")
        self.assertEqual(out, inf(*AGE_LINES) + ["ASK agree " + LABEL])

    async def test_the_answer_no_ends_sign_up_and_makes_nothing(self):
        for signup, steps in (("none", []), ("password", ["AUT password Abcdefg1", "AUT confirm Abcdefg1"]),
                              ("email", ["AUT email nia@example.org"])):
            srv = server("none" if signup == "none" else "password", signup)
            srv.set_setting("signup.min_age", "16")
            c = public()
            r = await say(srv, c, "REG nia")
            for step in steps:
                r = await say(srv, c, step)
            self.assertEqual(r, "ASK agree " + LABEL, signup)
            for word in ("n", "no", "N", " No ", ""):
                c2 = public()
                r2 = await say(srv, c2, "REG nia")
                for step in steps:
                    r2 = await say(srv, c2, step)
                self.assertEqual(await say(srv, c2, ("AUT agree %s" % word).rstrip()),
                                 "ERR CANCELLED No account was made. An account needs the answer yes.")
                self.assertIsNone(c2.pending)
            self.assertNotIn("nia", srv.players, signup)
            self.assertEqual(srv.store.load_players(), [])

    async def test_only_the_word_yes_agrees(self):
        """y is not yes: it is asked again, and it never makes an account, not even for a client that sends it
        over and over. The word yes agrees in any case, with spaces around it."""
        srv = server("none")
        srv.set_setting("signup.min_age", "13")
        for word in ("y", "Y", "ye", "yes please", "ok", "true", "1"):
            c = public()
            await say(srv, c, "REG ann")
            self.assertEqual(await say(srv, c, "AUT agree " + word), "ASK agree " + LABEL, word)
            self.assertNotIn("ann", srv.players, word)
        c = public()
        await say(srv, c, "REG ann")
        self.assertEqual(await say(srv, c, "AUT agree  YeS "), "OK -")
        self.assertIn("ann", srv.players)

    async def test_a_client_that_never_answers_makes_nothing(self):
        """No CAN declaration, and anything but yes, no, n or nothing is not an answer: after three tries, or at
        once for the wrong question, the sign-up ends and no account is made. The explanation comes again with
        each asking."""
        srv = server("none")
        srv.set_setting("signup.min_age", "16")
        c = public()
        await say(srv, c, "REG ann")
        for word in ("maybe", "y"):
            out = await srv.dispatch(c, "AUT agree " + word)
            self.assertEqual(out, inf(*AGE_LINES) + ["ASK agree " + LABEL])
        self.assertEqual(await say(srv, c, "AUT agree hmm"),
                         "ERR AGREE No account was made. The question needs the answer yes.")
        self.assertIsNone(c.pending)
        d = public()
        await say(srv, d, "REG bea")
        self.assertEqual(await say(srv, d, "AUT password Abcdefg1"), "ERR STATE not what was asked")
        self.assertEqual(srv.players, {})
        e = public()                                     # the connection simply stops: nothing was made either
        await say(srv, e, "REG cy")
        self.assertNotIn("cy", srv.players)

    async def test_a_client_that_cannot_answer_gets_err_agree(self):
        """CAN without text or without info: ERR AGREE, as ERR NEWPASS for a new password, and nothing is made.
        With text and info, the question is asked (it needs no yn)."""
        text = "ERR AGREE To create an account, sign up on the web or by telnet first."
        srv = server("none")
        srv.set_setting("signup.min_age", "13")
        for kinds in ("secret", "secret,info", "secret,text", "yn", "secret,text,yn", "text"):
            c = frontend("outland")
            await say(srv, c, "CAN " + kinds)
            self.assertEqual(await say(srv, c, "REG kay"), text, kinds)
            self.assertIsNone(c.pending)
        ok = frontend("fibs")
        await say(srv, ok, "CAN text,secret,info")
        self.assertEqual(await say(srv, ok, "REG kay"), "ASK agree " + LABEL)
        self.assertEqual(srv.players, {})
        pw = server("password", "password")             # a client that answers only its password field
        pw.set_setting("signup.min_age", "13")
        c = frontend("outland")
        await say(pw, c, "CAN secret")
        self.assertEqual(await say(pw, c, "REG lou"), "ASK password Choose_a_password secret cred new")
        await say(pw, c, "AUT password Abcdefg1")
        self.assertEqual(await say(pw, c, "AUT confirm Abcdefg1"), text)
        self.assertEqual(pw.players, {})                        # no account, not even a pending one

    async def test_the_password_and_email_methods(self):
        srv = server("password", "password")
        srv.set_setting("signup.min_age", "13")
        c = public()
        await say(srv, c, "REG pat")
        await say(srv, c, "AUT password Abcdefg1")
        self.assertEqual(await say(srv, c, "AUT confirm Abcdefg1"), "ASK agree " + LABEL)
        self.assertNotIn("pat", srv.players)
        self.assertRegex(await say(srv, c, "AUT agree yes"), "^OK -$")
        self.assertTrue(auth.check_password("Abcdefg1", srv.players["pat"].cred))
        em = server("password", "email")
        em.set_setting("signup.min_age", "13")
        c = public()
        self.assertEqual(await say(em, c, "REG eve"), "ASK email Email_address")
        out = await em.dispatch(c, "AUT email eve@example.org")
        self.assertEqual(out[-1], "ASK agree " + LABEL)
        self.assertNotIn("eve", em.players)                    # not even a pending account, and no mail sent
        self.assertFalse(hasattr(em.auth.mailer, "last"))
        out = await em.dispatch(c, "AUT agree yes")
        self.assertEqual(out[-1], "ASK password Password_from_the_email secret")
        self.assertTrue(em.players["eve"].pending)
        self.assertEqual(await first_sign_in(em, c, mail_password(em)), "OK -")

    async def test_the_email_signup_with_the_confirm_question(self):
        """HELO for a free name asks Sign up as ...? first; the agreement comes after the address."""
        srv = server("password", "email")
        await declare_terms(srv)
        c = public()
        self.assertEqual((await srv.dispatch(c, "HELO fay"))[-1], "ASK confirm Sign_up_as_fay?_(y/n) yn")
        self.assertEqual(await say(srv, c, "AUT confirm y"), "ASK email Email_address")
        self.assertEqual(await say(srv, c, "AUT email fay@example.org"), "ASK agree " + LABEL)
        self.assertEqual(await say(srv, c, "AUT agree n"),
                         "ERR CANCELLED No account was made. An account needs the answer yes.")
        self.assertNotIn("fay", srv.players)

    async def test_the_question_turns_off_with_the_page_and_the_age(self):
        srv = server("none")
        ext = await declare_terms(srv)
        self.assertIsNotNone(srv.accounts.agreement())
        ext.writer = None
        srv.terms.discard(ext)
        self.assertIsNone(srv.accounts.agreement())
        srv.set_setting("signup.min_age", "13")
        self.assertEqual(srv.accounts.agreement().token(), "13")
        srv.set_setting("signup.min_age", "0")
        self.assertIsNone(srv.accounts.agreement())

    async def test_prl_says_what_sign_up_asks(self):
        srv = server("none")
        await declare_terms(srv)
        srv.set_setting("signup.min_age", "16")
        out = await srv.dispatch(public(), "PRL")
        self.assertIn("AGR 16,terms", out)
        self.assertIn("TRM https://games.example.org/terms.htm", out)

    async def test_an_existing_account_signs_in_unaffected(self):
        """Players made before the step are never asked again, and a sign-in asks nothing about it."""
        srv = server("password", "password")
        c = public()
        await say(srv, c, "REG old")
        await say(srv, c, "AUT password Abcdefg1")
        self.assertRegex(await say(srv, c, "AUT confirm Abcdefg1"), "^OK -$")
        self.assertEqual(srv.players["old"].agreed_at, 0.0)
        srv.set_setting("signup.min_age", "18")
        await declare_terms(srv)
        t = public()
        self.assertEqual(await say(srv, t, "USER old"), "ASK password Password secret cred")
        self.assertRegex(await say(srv, t, "AUT password Abcdefg1"), "^OK -$")
        u = public()
        self.assertEqual(await say(srv, u, "HELO old"), "ASK password Password secret cred")
        self.assertRegex(await say(srv, u, "AUT password Abcdefg1"), "^OK -$")
        self.assertEqual(srv.players["old"].agreed_at, 0.0)


class ShowTerms(unittest.IsolatedAsyncioTestCase):
    """The answer show: the terms page's text, as TXT lines that page, only for a connection that sent PAG."""

    async def asyncSetUp(self):
        env = mock.patch.dict(os.environ)
        env.start()
        os.environ.pop("PARLOR_SIGNUP_MIN_AGE", None)
        self.addCleanup(env.stop)
        self.srv = server("none")
        self.srv.default_terms = TERMS_HTML
        await declare_terms(self.srv)
        self.text = self.srv.text_lines("terms")

    def conn(self, pages):
        c = public()
        c.pag = 4096 if pages else 0
        return c

    async def test_the_label_offers_show_only_to_a_connection_that_pages(self):
        self.assertEqual(await say(self.srv, self.conn(False), "REG ann"), "ASK agree " + LABEL)
        self.assertEqual(await say(self.srv, self.conn(True), "REG bea"), "ASK agree " + LABEL_SHOW)

    async def test_a_server_extension_declares_more_with_can(self):
        """A server extension cannot send PAG, so CAN more makes the offer. Without more, never."""
        ext = frontend("telnet")
        self.assertEqual(await say(self.srv, ext, "CAN text,secret,yn,info,more"), "OK info,more,secret,text,yn")
        self.assertEqual(await say(self.srv, ext, "REG ann"), "ASK agree " + LABEL_SHOW)
        out = await self.srv.dispatch(ext, "AUT agree show")
        self.assertEqual([l[4:] for l in out if l.startswith("TXT")], self.text)
        self.assertTrue((await say(self.srv, frontend("telnet"), "PAG 600")).startswith("ERR NOTPUBLIC"))
        plain = frontend("telnet")
        await say(self.srv, plain, "CAN text,secret,yn,info")
        self.assertEqual(await say(self.srv, plain, "REG bea"), "ASK agree " + LABEL)
        self.assertEqual(await say(self.srv, frontend("web"), "REG cy"), "ASK agree " + LABEL)       # no CAN at all
        only = frontend("telnet")
        self.assertEqual(await say(self.srv, only, "CAN more"), "OK more")
        self.assertTrue((await say(self.srv, only, "REG dee")).startswith("ERR AGREE"))
        self.assertTrue((await say(self.srv, frontend("telnet"), "CAN text,bogus")).startswith("ERR SYNTAX"))

    async def test_no_text_no_offer(self):
        """A server with a terms page but no text for the core to send does not offer show."""
        self.srv.default_terms = ""
        self.assertEqual(await say(self.srv, self.conn(True), "REG ann"), "ASK agree " + LABEL)

    async def test_show_sends_the_text_as_txt_lines_then_the_question(self):
        c = self.conn(True)
        await say(self.srv, c, "REG ann")
        for word in ("show", "VIEW", " Show "):
            out = await self.srv.dispatch(c, "AUT agree " + word)
            txt = [l for l in out if l.startswith("TXT")]
            self.assertEqual([l[4:] for l in txt], self.text, word)
            self.assertEqual(out[len(txt):], inf(*TERMS_LINES) + ["ASK agree " + LABEL_SHOW])
            self.assertEqual(len(out), len(txt) + len(TERMS_LINES) + 1)
            self.assertTrue(all(len(l) <= 77 for l in out), word)
        self.assertGreater(len(self.text), 24)
        self.assertNotIn("ann", self.srv.players)
        self.assertEqual(c.pending.get("tries", 0), 0)              # show is not a wrong answer
        self.assertEqual(await say(self.srv, c, "AUT agree yes"), "OK -")
        self.assertIn("ann", self.srv.players)

    async def test_no_long_text_is_ever_an_inf_line(self):
        c = self.conn(True)
        await say(self.srv, c, "REG ann")
        out = await self.srv.dispatch(c, "AUT agree show")
        self.assertTrue(all(len(l) <= 4 + 38 for l in out if l.startswith("INF")), out)
        self.assertLessEqual(len([l for l in out if l.startswith("INF")]), 5)

    async def test_the_sixth_show_has_no_text_and_counts_as_a_wrong_answer(self):
        c = self.conn(True)
        await say(self.srv, c, "REG ann")
        for _ in range(5):
            out = await self.srv.dispatch(c, "AUT agree show")
            self.assertTrue(any(l.startswith("TXT") for l in out))
        out = await self.srv.dispatch(c, "AUT agree show")
        self.assertFalse(any(l.startswith("TXT") for l in out), out)
        self.assertEqual(out[-1], "ASK agree " + LABEL_SHOW)
        self.assertEqual(c.pending["tries"], 1)
        await say(self.srv, c, "AUT agree show")
        self.assertEqual(await say(self.srv, c, "AUT agree show"),
                         "ERR AGREE No account was made. The question needs the answer yes.")
        self.assertNotIn("ann", self.srv.players)

    async def test_show_from_a_connection_that_does_not_page(self):
        """No TXT lines: the question again with its explanation, which has the page's address, and the answer
        is not a wrong one."""
        c = self.conn(False)
        await say(self.srv, c, "REG ann")
        out = await self.srv.dispatch(c, "AUT agree show")
        self.assertEqual(out, inf(*TERMS_LINES) + ["ASK agree " + LABEL])
        self.assertEqual(c.pending.get("tries", 0), 0)
        self.assertEqual(await say(self.srv, c, "AUT agree yes"), "OK -")

    async def test_show_when_the_server_has_no_text_and_no_address(self):
        """With nothing to read it is only a wrong answer."""
        srv = server("none")
        srv.set_setting("signup.min_age", "13")
        c = self.conn(True)
        await say(srv, c, "REG ann")
        self.assertEqual(await say(srv, c, "AUT agree show"), "ASK agree " + LABEL)
        self.assertEqual(c.pending["tries"], 1)


class NamedTexts(unittest.IsolatedAsyncioTestCase):
    """TXT name, the one facility behind MOTD and /terms, and the converter's use of the terms page."""

    async def asyncSetUp(self):
        self.srv = server("none")
        self.srv.default_terms = TERMS_HTML

    async def test_txt_terms_and_motd(self):
        out = await self.srv.dispatch(public(), "TXT terms")
        self.assertEqual(out[-1], "OK")
        lines = [l[4:] for l in out[:-1]]
        self.assertEqual(lines, self.srv.text_lines("terms"))
        self.assertEqual(lines[:2], ["Terms and privacy", ""])
        self.assertIn("What we keep", lines)
        self.assertIn("- The name you chose.", lines)
        self.assertTrue(all(len(l) <= 73 for l in lines))
        self.srv.set_setting("server.motd", "Hello.\n\nBye.")
        self.assertEqual(await self.srv.dispatch(public(), "TXT motd"), ["TXT Hello.", "TXT", "TXT Bye.", "OK"])
        self.assertEqual(await self.srv.dispatch(public(), "MOTD"), ["MOTD Hello.", "MOTD", "MOTD Bye.", "OK"])

    async def test_no_text_is_only_ok_and_a_wrong_name_is_a_syntax_error(self):
        self.srv.default_terms = ""
        self.assertEqual(await self.srv.dispatch(public(), "TXT terms"), ["OK"])
        for line in ("TXT", "TXT nothing", "TXT motd terms"):
            self.assertTrue((await self.srv.dispatch(public(), line))[0].startswith("ERR SYNTAX"), line)

    async def test_the_message_of_the_day_has_no_line_cap(self):
        self.srv.set_setting("server.motd", "\n".join("Line %d" % i for i in range(60)))
        out = await self.srv.dispatch(public(), "MOTD")
        self.assertEqual(len(out), 61)
        self.assertEqual(out[-2], "MOTD Line 59")

    async def test_a_terms_page_without_its_title_has_no_text(self):
        self.srv.default_terms = "<p>No title.</p>"
        self.assertEqual(self.srv.text_lines("terms"), [])

    async def test_the_placeholders_are_filled_in_as_the_web_page_fills_them(self):
        self.srv.default_terms = "<title>Terms of {name}</title>\n<p>{name} keeps <b>{{braces}}</b> & {nosuch}.</p>"
        lines = self.srv.text_lines("terms")
        self.assertEqual(lines[0], "Terms of %s" % self.srv.name)
        self.assertEqual(lines[2], "%s keeps {braces} & {nosuch}." % self.srv.name)

    async def test_the_slash_command(self):
        from parlord import commands
        self.assertIn("terms", commands.CORE_COMMANDS)
        self.assertIn("terms", commands.NAMES)
        c = Session(FakeWriter(("127.0.0.1", 1)))
        c.player = None
        sess = public()
        await self.srv.dispatch(sess, "HELO zed")
        out = await self.srv.dispatch(sess, "CMD /terms")
        self.assertEqual(out[-1], "OK")
        self.assertEqual(out[0], "INF " + commands.TERMS_TOP)
        self.assertIn("INF " + commands.TERMS_BOTTOM, out)


class Record(unittest.IsolatedAsyncioTestCase):
    """The time and the hash of the terms page kept with the account."""

    async def test_the_record_is_kept_shown_and_deleted(self):
        with tempfile.TemporaryDirectory() as d:
            db = os.path.join(d, "p.db")
            srv = server("none", db=db)
            await declare_terms(srv)
            srv.set_setting("signup.min_age", "13")
            before = time.time()
            c = public()
            await say(srv, c, "REG rae")
            await say(srv, c, "AUT agree yes")
            p = srv.players["rae"]
            self.assertTrue(before <= p.agreed_at <= time.time())
            self.assertEqual(p.agreed_hash, TERMS_HASH)
            row = srv.store.db.execute("SELECT agreed_at, agreed_hash FROM players WHERE key='rae'").fetchone()
            self.assertEqual((row[0], row[1]), (p.agreed_at, TERMS_HASH))
            srv.store.db.conn.commit()
            again = Store(db)                                    # kept across a restart
            self.assertEqual([(r[0], r[-1]) for r in again.load_players()], [("rae", TERMS_HASH)])
            adm = PA.Admin(srv)
            info = adm.op_accounts(None, {})["accounts"][0]
            self.assertEqual((info["agreed_at"], info["agreed_hash"]), (int(p.agreed_at), TERMS_HASH))
            await srv.delete_player(p)
            self.assertIsNone(srv.store.db.execute("SELECT 1 FROM players WHERE key='rae'").fetchone())
            self.assertEqual(Store(db).load_players(), [])

    async def test_an_age_alone_records_the_time_and_no_hash(self):
        srv = server("none")
        srv.set_setting("signup.min_age", "16")
        c = public()
        await say(srv, c, "REG sue")
        await say(srv, c, "AUT agree yes")
        self.assertTrue(srv.players["sue"].agreed_at > 0)
        self.assertEqual(srv.players["sue"].agreed_hash, "")

    async def test_the_email_account_keeps_it_while_pending(self):
        srv = server("password", "email")
        await declare_terms(srv)
        c = public()
        await say(srv, c, "REG eli")
        await say(srv, c, "AUT email eli@example.org")
        await say(srv, c, "AUT agree yes")
        p = srv.players["eli"]
        self.assertTrue(p.pending and p.agreed_at > 0 and p.agreed_hash == TERMS_HASH)

    async def test_no_question_no_record(self):
        srv = server("none")
        await say(srv, public(), "REG sam")
        self.assertEqual((srv.players["sam"].agreed_at, srv.players["sam"].agreed_hash), (0.0, ""))

    def test_a_database_from_before_gains_the_columns(self):
        """The players table of an earlier version has no agreed_at and agreed_hash: they are added, and what
        the database held is kept."""
        with tempfile.TemporaryDirectory() as d:
            db = os.path.join(d, "old.db")
            con = sqlite3.connect(db)
            con.executescript(
                "CREATE TABLE players (key TEXT PRIMARY KEY, name TEXT NOT NULL, cred TEXT NOT NULL DEFAULT '', "
                "temp TEXT NOT NULL DEFAULT '', pending REAL NOT NULL DEFAULT 0, created REAL NOT NULL, "
                "last_seen REAL NOT NULL, email TEXT, verified INTEGER NOT NULL DEFAULT 0, "
                "suspended INTEGER NOT NULL DEFAULT 0, fails INTEGER NOT NULL DEFAULT 0, "
                "locked_until REAL NOT NULL DEFAULT 0, missed_at REAL NOT NULL DEFAULT 0);"
                "INSERT INTO players (key, name, cred, created, last_seen) VALUES ('ola', 'Ola', 'x', 5, 6);")
            con.commit()
            con.close()
            st = Store(db)
            cols = [r[1] for r in st.db.execute("PRAGMA table_info(players)").fetchall()]
            self.assertIn("agreed_at", cols)
            self.assertIn("agreed_hash", cols)
            row = st.load_players()[0]
            self.assertEqual((row[0], row[1], row[-2], row[-1]), ("Ola", "x", 0, ""))
            Store(db)                                            # a second start adds nothing more
            self.assertFalse(hasattr(st, "set_aside"))


class Menus(unittest.IsolatedAsyncioTestCase):
    """The admin menus: signup.min_age is a fixed choice, 0, 13, 16 or 18."""

    async def test_the_setting_takes_only_the_fixed_ages(self):
        srv = server("none")
        adm = PA.Admin(srv)
        conn = PA.AdminConn()
        conn.state = "admin"
        for good in ("0", "13", "16", "18"):
            r = await adm.dispatch(conn, {"op": "set", "key": "signup.min_age", "value": good})
            self.assertTrue(r["ok"], good)
            self.assertEqual(srv.settings["signup.min_age"], good)
        for bad in ("12", "21", "", "x", "13 ", "-1"):
            r = await adm.dispatch(conn, {"op": "set", "key": "signup.min_age", "value": bad})
            self.assertFalse(r["ok"], bad)
            self.assertEqual(srv.settings["signup.min_age"], "18")
        self.assertEqual((await adm.dispatch(conn, {"op": "get"}))["effective"]["signup.min_age"], "18")

    def test_the_menu_lists_the_choices(self):
        from adapters import admin as A
        self.assertEqual([t for t, _ in A.AGE_CHOICES], ["0", "13", "16", "18"])
        self.assertEqual(A.agreement_text("13", True),
                         "asks new players to confirm being 13 or older and agreeing to the terms and privacy page")
        self.assertEqual(A.agreement_text("0", False), "no question at sign-up")
        self.assertEqual(A.agreement_text("16", False), "asks new players to confirm being 16 or older")


class TermsHash(unittest.TestCase):
    def test_a_short_hash_of_the_text(self):
        h = sitefiles.terms_hash(("Terms", "<p>One.</p>\n"))
        self.assertRegex(h, r"^[0-9a-f]{12}\Z")
        self.assertEqual(h, sitefiles.terms_hash(("Terms", "<p>One.</p>\n")))
        self.assertNotEqual(h, sitefiles.terms_hash(("Terms", "<p>Two.</p>\n")))

    async def _trm(self, text):
        srv = server("none")
        ext = Session(FakeWriter(("127.0.0.1", 1)))
        ext.frontend = "web"
        return await srv.dispatch(ext, text)

    def test_trm_takes_an_optional_hash(self):
        self.assertEqual(asyncio.run(self._trm("TRM")), ["OK"])
        self.assertEqual(asyncio.run(self._trm("TRM 0123456789ab")), ["OK"])
        self.assertTrue(asyncio.run(self._trm("TRM nothex!!")) [0].startswith("ERR SYNTAX"))
        self.assertTrue(asyncio.run(self._trm("TRM 0123456789ab extra"))[0].startswith("ERR SYNTAX"))


class WebForm(unittest.TestCase):
    """The new-account form's checkbox, with the same words as the question."""

    def form(self, ag, terms):
        site = sitefiles.Site(terms=("Terms and privacy", "<p>Text.</p>\n") if terms else None)
        with mock.patch.object(W, "SITE", [site]), mock.patch.object(W, "AGREE", [ag]):
            return W.signup_form()

    def test_no_question_no_box(self):
        form = self.form(None, False)
        self.assertNotIn("checkbox", form)
        self.assertNotIn("agree", form)

    def test_the_box_with_a_terms_page_and_an_age(self):
        form = self.form(agreement.Agreement(13, True), True)
        self.assertIn('<input type="checkbox" name="agree" value="yes" id="up-agree" title="Agree to make the account">'
                      ' <label for="up-agree">I am 13 or older and agree</label>', form)
        self.assertIn('Read the <a href="/terms.htm">terms and privacy statement</a> first.', form)
        self.assertNotIn("By creating an account", form)
        self.assertEqual(check("<body>%s</body>" % form).problems, [])

    def test_the_box_for_a_terms_page_alone_and_an_age_alone(self):
        self.assertIn('<a href="/terms.htm">terms and privacy statement</a>', self.form(agreement.Agreement(0, True), True))
        form = self.form(agreement.Agreement(18, False), False)
        self.assertIn('title="Agree to make the account"> <label for="up-agree">I am 18 or older</label></font></p>',
                      form)
        self.assertNotIn("<a ", form.split("checkbox")[1])

    def test_the_message_without_the_box(self):
        self.assertEqual(agreement.text("unchecked"), "Check the box to create an account.")


class Deploy(unittest.TestCase):
    """signup.min_age reaches the container: install.sh, compose.yaml, start.py and env.example name it."""

    def read(self, *path):
        with open(os.path.join(ROOT, *path), encoding="utf-8") as f:
            return f.read()

    def test_every_deploy_file_names_the_setting(self):
        for name in ("install.sh", "compose.yaml", "start.py", "env.example"):
            self.assertIn("PARLOR_SIGNUP_MIN_AGE", self.read("deploy", name), name)

    def test_install_passes_it_through_when_set(self):
        import subprocess
        text = self.read("deploy", "install.sh")
        start = text.index("$(for v in")
        line = text[start:text.index("done)", start) + 5]
        env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "PARLOR_SIGNUP_MIN_AGE": "16"}
        out = subprocess.run(["sh", "-eu", "-c", "echo " + line], env=env, capture_output=True, text=True).stdout
        self.assertEqual(out.split(), ["-e", "PARLOR_SIGNUP_MIN_AGE=16"])

    def test_compose_lists_it_with_the_other_settings(self):
        text = self.read("deploy", "compose.yaml")
        block = text[text.index("    environment:\n"):text.index("    volumes:\n")]
        self.assertIn("      - PARLOR_SIGNUP_MIN_AGE\n", block)
