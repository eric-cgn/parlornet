"""The agreement step of sign-up (docs/accounts.md, The agreement step): the question's wording with a terms
page, with only an age and with neither; the answer n; clients that declared they cannot answer, and clients
that never answer; the record kept with the account and deleted with the
account; the settings; the admin menus' choice list; the web form's checkbox; telnet's question; and the
WebSocket bridge, which carries the question and the answer to the page.

    python3 -m unittest discover -s tests -p "test_agreement.py"
"""
import os
import sys
import tempfile
import time
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from adapters import sitefiles, web as W  # noqa: E402
from adapters.common import agreement_of  # noqa: E402
from parlord import admin as PA, agreement, auth, core as pcore, sitetext  # noqa: E402
from parlord.core import Session  # noqa: E402
from parlord.store import Store  # noqa: E402
from test_auth import T, first_sign_in, frontend, inf, mail_password, public, req, say, server  # noqa: E402
from test_site import check  # noqa: E402

ADDRESS = "https://games.example.org/terms.htm"
LABEL = "Type yes to agree"
BOTH_LINES = ["You must be 13 or older and agree", "to the terms and privacy statement.",
              "You can read them at:", ADDRESS]
TERMS_LINES = ["You must agree to the terms and", "privacy statement.", "You can read them at:", ADDRESS]
AGE_LINES = ["You must be 16 or older."]
LABEL_SHOW = "Type yes to agree, or show"
TERMS_HTML = ("<title>Terms and privacy</title>\n<h2>What we keep</h2>\n<p>%s</p>\n<ul><li>The name you chose."
              "</li><li>The time you agreed.</li></ul>\n" % " ".join("Sentence %d of the example terms." % i
                                                                      for i in range(40)))
TERMS_HASH = sitetext.terms_hash(*sitetext.split_title(TERMS_HTML))


def ask(label=LABEL):
    """The line of the agreement question."""
    return T("ASK", "agree", label)


def declare_terms(srv):
    """The core's own copy of the terms page, and the web address that gives the page its address."""
    srv.default_terms = TERMS_HTML
    srv.set_setting("web.public_url", "https://games.example.org/")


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
        """With an address of 31 characters, no line is over 38 characters or over the protocol's 78
        characters with its INFO prefix, and the address is on a line of its own."""
        address = "https://games.example.org/t.htm"
        self.assertEqual(len(address), 31)
        asked = [agreement.Agreement(age, terms, address) for age in (0, 13, 16, 18) for terms in (True, False)
                 if age or terms]
        self.assertEqual(len(asked), 7)
        for ag in asked:
            for line in ag.lines:
                self.assertLessEqual(len(line), 38, line)
                self.assertLessEqual(len(T("INFO", line)), pcore.MAXLINE, line)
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
        for signin, signup, first in (("none", None, T("OK", "-")),
                                      ("password", "password", T("ASK", "password", "Choose a password", "secret",
                                                                 "cred", "new"))):
            srv = server(signin, signup)
            self.assertIsNone(srv.accounts.agreement())
            self.assertFalse([l for l in await req(srv, public(), "SERVICES") if l.startswith("SERVICE\tAGREE")])
            self.assertEqual(await say(srv, public(), "REGISTER", "zed"), first)
        self.assertEqual(server("none").players.get("zed"), None)

    async def test_with_a_terms_page_and_an_age(self):
        srv = server("none")
        srv.set_setting("signup.min_age", "13")
        declare_terms(srv)
        c = public()
        out = await req(srv, c, "REGISTER", "ann")
        self.assertEqual(out, inf(*BOTH_LINES) + [ask()])
        self.assertTrue(all(len(l) <= pcore.MAXLINE for l in out), out)
        self.assertNotIn("ann", srv.players)                    # nothing is made until the answer
        self.assertRegex(await say(srv, c, "ANSWER", "agree", "yes"), r"^OK\t-$")
        self.assertIn("ann", srv.players)

    async def test_with_only_a_terms_page(self):
        srv = server("none")
        declare_terms(srv)
        out = await req(srv, public(), "REGISTER", "ann")
        self.assertEqual(out, inf(*TERMS_LINES) + [ask()])
        self.assertTrue(all(len(l) <= pcore.MAXLINE for l in out), out)

    async def test_with_only_an_age(self):
        srv = server("none")
        srv.set_setting("signup.min_age", "16")
        out = await req(srv, public(), "REGISTER", "ann")
        self.assertEqual(out, inf(*AGE_LINES) + [ask()])

    async def test_the_answer_no_ends_sign_up_and_makes_nothing(self):
        for signup, steps in (("none", []),
                              ("password", [("ANSWER", "password", "Abcdefg1"), ("ANSWER", "confirm", "Abcdefg1")]),
                              ("email", [("ANSWER", "email", "nia@example.org")])):
            srv = server("none" if signup == "none" else "password", signup)
            srv.set_setting("signup.min_age", "16")
            c = public()
            r = await say(srv, c, "REGISTER", "nia")
            for step in steps:
                r = await say(srv, c, *step)
            self.assertEqual(r, ask(), signup)
            for word in ("n", "no", "N", " No ", ""):
                c2 = public()
                r2 = await say(srv, c2, "REGISTER", "nia")
                for step in steps:
                    r2 = await say(srv, c2, *step)
                self.assertEqual(await say(srv, c2, "ANSWER", "agree", *([word] if word else [])),
                                 T("ERROR", "CANCELLED", "No account was made. An account needs the answer yes."))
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
            await say(srv, c, "REGISTER", "ann")
            self.assertEqual(await say(srv, c, "ANSWER", "agree", word), ask(), word)
            self.assertNotIn("ann", srv.players, word)
        c = public()
        await say(srv, c, "REGISTER", "ann")
        self.assertEqual(await say(srv, c, "ANSWER", "agree", " YeS "), T("OK", "-"))
        self.assertIn("ann", srv.players)

    async def test_a_client_that_never_answers_makes_nothing(self):
        """Anything but yes, no, n or nothing is not an answer: after three tries, or at once for the wrong
        question, the sign-up ends and no account is made. The explanation comes again with each asking."""
        srv = server("none")
        srv.set_setting("signup.min_age", "16")
        c = public()
        await say(srv, c, "REGISTER", "ann")
        for word in ("maybe", "y"):
            out = await req(srv, c, "ANSWER", "agree", word)
            self.assertEqual(out, inf(*AGE_LINES) + [ask()])
        self.assertEqual(await say(srv, c, "ANSWER", "agree", "hmm"),
                         T("ERROR", "AGREE", "No account was made. The question needs the answer yes."))
        self.assertIsNone(c.pending)
        d = public()
        await say(srv, d, "REGISTER", "bea")
        self.assertEqual(await say(srv, d, "ANSWER", "password", "Abcdefg1"), T("ERROR", "STATE", "not what was asked"))
        self.assertEqual(srv.players, {})
        e = public()                                     # the connection simply stops: nothing was made either
        await say(srv, e, "REGISTER", "cy")
        self.assertNotIn("cy", srv.players)

    async def test_a_client_that_cannot_answer_gets_error_agree(self):
        """A caps= without text or without info: ERROR AGREE, as ERROR NEWPASS for a new password, and nothing
        is made. With text and info, the question is asked (it needs no yn)."""
        text = T("ERROR", "AGREE", "To create an account, sign up on the web or by telnet first.")
        srv = server("none")
        srv.set_setting("signup.min_age", "13")
        for caps in ("s", "si", "st", "y", "sty", "t"):
            c = frontend("outland")
            self.assertEqual(await say(srv, c, "REGISTER", "kay", "caps=" + caps), text, caps)
            self.assertIsNone(c.pending)
        ok = frontend("fibs")
        self.assertEqual(await say(srv, ok, "REGISTER", "kay", "caps=tsi"), ask())
        self.assertEqual(srv.players, {})
        pw = server("password", "password")             # a client that answers only its password field
        pw.set_setting("signup.min_age", "13")
        c = frontend("outland")
        self.assertEqual(await say(pw, c, "REGISTER", "lou", "caps=s"),
                         T("ASK", "password", "Choose a password", "secret", "cred", "new"))
        await say(pw, c, "ANSWER", "password", "Abcdefg1")
        self.assertEqual(await say(pw, c, "ANSWER", "confirm", "Abcdefg1"), text)
        self.assertEqual(pw.players, {})                        # no account, not even a pending one

    async def test_the_password_and_email_methods(self):
        srv = server("password", "password")
        srv.set_setting("signup.min_age", "13")
        c = public()
        await say(srv, c, "REGISTER", "pat")
        await say(srv, c, "ANSWER", "password", "Abcdefg1")
        self.assertEqual(await say(srv, c, "ANSWER", "confirm", "Abcdefg1"), ask())
        self.assertNotIn("pat", srv.players)
        self.assertRegex(await say(srv, c, "ANSWER", "agree", "yes"), "^OK\t-$")
        self.assertTrue(auth.check_password("Abcdefg1", srv.players["pat"].cred))
        em = server("password", "email")
        em.set_setting("signup.min_age", "13")
        c = public()
        self.assertEqual(await say(em, c, "REGISTER", "eve"), T("ASK", "email", "Email address"))
        out = await req(em, c, "ANSWER", "email", "eve@example.org")
        self.assertEqual(out[-1], ask())
        self.assertNotIn("eve", em.players)                    # not even a pending account, and no mail sent
        self.assertFalse(hasattr(em.auth.mailer, "last"))
        out = await req(em, c, "ANSWER", "agree", "yes")
        self.assertEqual(out[-1], T("ASK", "password", "Password from the email", "secret"))
        self.assertTrue(em.players["eve"].pending)
        self.assertEqual(await first_sign_in(em, c, mail_password(em)), T("OK", "-"))

    async def test_the_email_signup_asks_the_address_then_the_agreement(self):
        """REGISTER goes straight to the address, and the agreement comes after it."""
        srv = server("password", "email")
        declare_terms(srv)
        c = public()
        self.assertEqual((await req(srv, c, "REGISTER", "fay"))[-1], T("ASK", "email", "Email address"))
        self.assertEqual(await say(srv, c, "ANSWER", "email", "fay@example.org"), ask())
        self.assertEqual(await say(srv, c, "ANSWER", "agree", "n"),
                         T("ERROR", "CANCELLED", "No account was made. An account needs the answer yes."))
        self.assertNotIn("fay", srv.players)

    async def test_the_question_turns_off_with_the_page_and_the_age(self):
        srv = server("none")
        declare_terms(srv)
        self.assertIsNotNone(srv.accounts.agreement())
        srv.default_terms = ""
        self.assertIsNone(srv.accounts.agreement())
        srv.set_setting("signup.min_age", "13")
        self.assertEqual(srv.accounts.agreement().token(), "13")
        srv.set_setting("signup.min_age", "0")
        self.assertIsNone(srv.accounts.agreement())

    async def test_services_says_what_sign_up_asks(self):
        srv = server("none")
        declare_terms(srv)
        srv.set_setting("signup.min_age", "16")
        out = await req(srv, public(), "SERVICES")
        self.assertIn(T("SERVICE", "AGREE", "0", "16,terms"), out)
        self.assertIn(T("SERVICE", "TERMS", "0", "https://games.example.org/terms.htm"), out)
        self.assertEqual(out[-1], "OK")

    async def test_an_existing_account_signs_in_unaffected(self):
        """Players made before the step are never asked again, and a sign-in asks nothing about it."""
        srv = server("password", "password")
        c = public()
        await say(srv, c, "REGISTER", "old")
        await say(srv, c, "ANSWER", "password", "Abcdefg1")
        self.assertRegex(await say(srv, c, "ANSWER", "confirm", "Abcdefg1"), "^OK\t-$")
        self.assertEqual(srv.players["old"].agreed_at, 0.0)
        srv.set_setting("signup.min_age", "18")
        declare_terms(srv)
        t = public()
        self.assertEqual(await say(srv, t, "SIGNIN", "old"), T("ASK", "password", "Password", "secret", "cred"))
        self.assertRegex(await say(srv, t, "ANSWER", "password", "Abcdefg1"), "^OK\t-$")
        u = public()
        self.assertRegex(await say(srv, u, "SIGNIN", "old", "password=Abcdefg1"), "^OK\t-$")
        self.assertEqual(srv.players["old"].agreed_at, 0.0)


class ShowTerms(unittest.IsolatedAsyncioTestCase):
    """The answer show: the terms page's text, as TEXT lines that page, only for a connection that sent PAGE or
    that says it can read a long text a page at a time (caps= with m)."""

    async def asyncSetUp(self):
        env = mock.patch.dict(os.environ)
        env.start()
        os.environ.pop("PARLOR_SIGNUP_MIN_AGE", None)
        self.addCleanup(env.stop)
        self.srv = server("none")
        declare_terms(self.srv)
        self.text = self.srv.text_lines("terms")

    def conn(self, pages):
        c = public()
        c.pag = 4096 if pages else 0
        return c

    async def test_the_label_offers_show_only_to_a_connection_that_pages(self):
        self.assertEqual(await say(self.srv, self.conn(False), "REGISTER", "ann"), ask())
        self.assertEqual(await say(self.srv, self.conn(True), "REGISTER", "bea"), ask(LABEL_SHOW))

    async def test_a_server_extension_declares_more_with_caps(self):
        """A server extension cannot send PAGE, so caps= with m makes the offer. Without m, never."""
        ext = frontend("telnet")
        self.assertEqual(await say(self.srv, ext, "REGISTER", "ann", "caps=tsyim"), ask(LABEL_SHOW))
        out = await req(self.srv, ext, "ANSWER", "agree", "show")
        self.assertEqual([l[5:] for l in out if l.startswith("TEXT")], self.text)
        self.assertTrue((await say(self.srv, frontend("telnet"), "PAGE", "600")).startswith("ERROR\tNOTPUBLIC"))
        plain = frontend("telnet")
        self.assertEqual(await say(self.srv, plain, "REGISTER", "bea", "caps=tsyi"), ask())
        self.assertEqual(await say(self.srv, frontend("web"), "REGISTER", "cy"), ask())       # no caps= at all
        only = frontend("telnet")
        self.assertTrue((await say(self.srv, only, "REGISTER", "dee", "caps=m")).startswith("ERROR\tAGREE"))
        self.assertTrue((await say(self.srv, frontend("telnet"), "REGISTER", "dee", "caps=tb")).startswith("ERROR\tSYNTAX"))

    async def test_no_text_no_offer(self):
        """A server with a terms page but no text for the core to send does not offer show."""
        self.srv.default_terms = ""
        self.srv.set_setting("signup.min_age", "13")
        self.assertEqual(await say(self.srv, self.conn(True), "REGISTER", "ann"), ask())

    async def test_show_sends_the_text_as_text_lines_then_the_question(self):
        c = self.conn(True)
        await say(self.srv, c, "REGISTER", "ann")
        for word in ("show", "VIEW", " Show "):
            out = await req(self.srv, c, "ANSWER", "agree", word)
            txt = [l for l in out if l.startswith("TEXT")]
            self.assertEqual([l[5:] for l in txt], self.text, word)
            self.assertEqual(out[len(txt):], inf(*TERMS_LINES) + [ask(LABEL_SHOW)])
            self.assertEqual(len(out), len(txt) + len(TERMS_LINES) + 1)
            self.assertTrue(all(len(l) <= pcore.MAXLINE for l in out), word)
        self.assertGreater(len(self.text), 24)
        self.assertNotIn("ann", self.srv.players)
        self.assertEqual(c.pending.get("tries", 0), 0)              # show is not a wrong answer
        self.assertEqual(await say(self.srv, c, "ANSWER", "agree", "yes"), T("OK", "-"))
        self.assertIn("ann", self.srv.players)

    async def test_no_long_text_is_ever_an_info_line(self):
        c = self.conn(True)
        await say(self.srv, c, "REGISTER", "ann")
        out = await req(self.srv, c, "ANSWER", "agree", "show")
        self.assertTrue(all(len(l) <= len("INFO\t") + 38 for l in out if l.startswith("INFO")), out)
        self.assertLessEqual(len([l for l in out if l.startswith("INFO")]), 5)

    async def test_the_sixth_show_has_no_text_and_counts_as_a_wrong_answer(self):
        c = self.conn(True)
        await say(self.srv, c, "REGISTER", "ann")
        for _ in range(5):
            out = await req(self.srv, c, "ANSWER", "agree", "show")
            self.assertTrue(any(l.startswith("TEXT") for l in out))
        out = await req(self.srv, c, "ANSWER", "agree", "show")
        self.assertFalse(any(l.startswith("TEXT") for l in out), out)
        self.assertEqual(out[-1], ask(LABEL_SHOW))
        self.assertEqual(c.pending["tries"], 1)
        await say(self.srv, c, "ANSWER", "agree", "show")
        self.assertEqual(await say(self.srv, c, "ANSWER", "agree", "show"),
                         T("ERROR", "AGREE", "No account was made. The question needs the answer yes."))
        self.assertNotIn("ann", self.srv.players)

    async def test_show_from_a_connection_that_does_not_page(self):
        """No TEXT lines: the question again with its explanation, which has the page's address, and the answer
        is not a wrong one."""
        c = self.conn(False)
        await say(self.srv, c, "REGISTER", "ann")
        out = await req(self.srv, c, "ANSWER", "agree", "show")
        self.assertEqual(out, inf(*TERMS_LINES) + [ask()])
        self.assertEqual(c.pending.get("tries", 0), 0)
        self.assertEqual(await say(self.srv, c, "ANSWER", "agree", "yes"), T("OK", "-"))

    async def test_show_when_the_server_has_no_text_and_no_address(self):
        """With nothing to read it is only a wrong answer."""
        srv = server("none")
        srv.set_setting("signup.min_age", "13")
        c = self.conn(True)
        await say(srv, c, "REGISTER", "ann")
        self.assertEqual(await say(srv, c, "ANSWER", "agree", "show"), ask())
        self.assertEqual(c.pending["tries"], 1)


class NamedTexts(unittest.IsolatedAsyncioTestCase):
    """GET name, the one facility behind the message of the day and /terms, which the core reads from its own
    copy of the terms page."""

    async def asyncSetUp(self):
        self.srv = server("none")
        self.srv.default_terms = TERMS_HTML

    async def test_get_terms_and_motd(self):
        out = await req(self.srv, public(), "GET", "terms")
        self.assertEqual(out[-1], "OK")
        lines = [l[5:] for l in out[:-1]]
        self.assertEqual(lines, self.srv.text_lines("terms"))
        self.assertEqual(lines[:2], ["Terms and privacy", ""])
        self.assertIn("What we keep", lines)
        self.assertIn("- The name you chose.", lines)
        self.assertTrue(all(len(l) <= 73 for l in lines))
        self.srv.set_setting("server.motd", "Hello.\n\nBye.")
        self.assertEqual(await req(self.srv, public(), "GET", "motd"),
                         [T("TEXT", "Hello."), "TEXT", T("TEXT", "Bye."), "OK"])

    async def test_no_text_is_only_ok_and_a_wrong_name_is_a_syntax_error(self):
        self.srv.default_terms = ""
        self.assertEqual(await req(self.srv, public(), "GET", "terms"), ["OK"])
        for fields in (("GET",), ("GET", "nothing"), ("GET", "motd", "terms")):
            self.assertTrue((await req(self.srv, public(), *fields))[0].startswith("ERROR\tSYNTAX"), fields)

    async def test_a_text_with_a_tab_has_none_on_the_wire(self):
        self.srv.set_setting("server.motd", "a\tb")
        out = await req(self.srv, public(), "GET", "motd")
        self.assertEqual(out, [T("TEXT", "a    b"), "OK"])

    async def test_the_message_of_the_day_has_no_line_cap(self):
        self.srv.set_setting("server.motd", "\n".join("Line %d" % i for i in range(60)))
        out = await req(self.srv, public(), "GET", "motd")
        self.assertEqual(len(out), 61)
        self.assertEqual(out[-2], T("TEXT", "Line 59"))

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
        sess = public()
        await say(self.srv, sess, "REGISTER", "zed")
        await say(self.srv, sess, "ANSWER", "agree", "yes")
        out = await req(self.srv, sess, "COMMAND", "/terms")
        self.assertEqual(out[-1], "OK")
        self.assertEqual(out[0], T("INFO", commands.TERMS_TOP))
        self.assertIn(T("INFO", commands.TERMS_BOTTOM), out)


class Record(unittest.IsolatedAsyncioTestCase):
    """The time and the hash of the terms page kept with the account."""

    async def test_the_record_is_kept_shown_and_deleted(self):
        with tempfile.TemporaryDirectory() as d:
            db = os.path.join(d, "p.db")
            srv = server("none", db=db)
            declare_terms(srv)
            srv.set_setting("signup.min_age", "13")
            before = time.time()
            c = public()
            await say(srv, c, "REGISTER", "rae")
            await say(srv, c, "ANSWER", "agree", "yes")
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
        await say(srv, c, "REGISTER", "sue")
        await say(srv, c, "ANSWER", "agree", "yes")
        self.assertTrue(srv.players["sue"].agreed_at > 0)
        self.assertEqual(srv.players["sue"].agreed_hash, "")

    async def test_the_email_account_keeps_it_while_pending(self):
        srv = server("password", "email")
        declare_terms(srv)
        c = public()
        await say(srv, c, "REGISTER", "eli")
        await say(srv, c, "ANSWER", "email", "eli@example.org")
        await say(srv, c, "ANSWER", "agree", "yes")
        p = srv.players["eli"]
        self.assertTrue(p.pending and p.agreed_at > 0 and p.agreed_hash == TERMS_HASH)

    async def test_no_question_no_record(self):
        srv = server("none")
        await say(srv, public(), "REGISTER", "sam")
        self.assertEqual((srv.players["sam"].agreed_at, srv.players["sam"].agreed_hash), (0.0, ""))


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
    """The core hashes its own copy of the terms page (parlord.sitetext.terms_hash)."""

    def test_a_short_hash_of_the_text(self):
        h = sitetext.terms_hash("Terms", "<p>One.</p>\n")
        self.assertRegex(h, r"^[0-9a-f]{12}\Z")
        self.assertEqual(h, sitetext.terms_hash("Terms", "<p>One.</p>\n"))
        self.assertNotEqual(h, sitetext.terms_hash("Terms", "<p>Two.</p>\n"))
        self.assertNotEqual(h, sitetext.terms_hash("Other", "<p>One.</p>\n"))

    def test_the_web_extension_hashes_the_same_way(self):
        self.assertEqual(sitefiles.terms_hash(("Terms", "<p>One.</p>\n")), sitetext.terms_hash("Terms", "<p>One.</p>\n"))

    def test_the_core_hashes_the_page_it_reads_itself(self):
        srv = server("none")
        srv.default_terms = TERMS_HTML
        self.assertEqual(srv.terms_info()[2], TERMS_HASH)
        srv.default_terms = "<title>Terms and privacy</title>\n<p>Changed.</p>\n"
        self.assertNotEqual(srv.terms_info()[2], TERMS_HASH)
        srv.default_terms = ""
        self.assertEqual(srv.terms_info(), (False, "", "", None))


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
