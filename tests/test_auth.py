"""Sign-in and sign-up (docs/accounts.md, docs/security-design.md), driven
through the core's request dispatch: the shipped pairs none+none,
password+password and password+email; the password rule; a sign-up's mailed
temporary password, the first sign-in that asks for a password of the
player's own, a pending account's expiry; a forgotten password; lockouts with
reasons; sessions issued only on the frontend channel. No test prints a
password or a mail's body."""
import os
import re
import sys
import time
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from parlord import auth, core as pcore, wire  # noqa: E402
from parlord.core import Server, Session  # noqa: E402

TEMP_FORM = r"[a-z2-9]{4}-[a-z2-9]{4}-[a-z2-9]{4}"     # assertions on passwords never show them when they fail


def T(*fields):
    """A line of these fields, joined with TAB as the wire does."""
    return "\t".join(fields)


def inf(*texts):
    """The INFO lines the core sends for these lines of text (wrapped as it wraps them)."""
    return [T("INFO", l) for l in pcore.wrap(list(texts), pcore.TEXTLINE - len("INFO\t"))]


RULE = inf(auth.PW_RULE)
SID = r"^OK\t[A-Za-z0-9_-]{22}$"


def server(signin, signup=None, db=":memory:"):
    srv = Server(os.path.join(ROOT, "plugins"), "test", db, signin, None, signup)
    srv.settings["email.transport"] = "log"
    return srv


def public():
    return Session(None)


def frontend(name="web"):
    return Session(None, frontend=name, fingerprint="f")


async def req(srv, conn, *fields):
    """One request, as its fields -> the lines of the reply."""
    return await srv.dispatch(conn, wire.join(*fields))


async def say(srv, conn, *fields):
    """The final line of the reply."""
    return (await req(srv, conn, *fields))[-1]


def mail_password(srv):
    """The temporary password in the last mail (sign-up or a forgotten password)."""
    return re.search(r"Password:\s+(\S+)", srv.auth.mailer.last["body"]).group(1)


async def email_signup(srv, name, addr, conn=None):
    """REGISTER name and an address: the pending account and its mailed temporary password. Returns (conn,
    password); the dialog is at the question for the password from the mail."""
    s = conn or public()
    out = await req(srv, s, "REGISTER", name)
    assert out[-1] == T("ASK", "email", "Email address"), out
    out = await req(srv, s, "ANSWER", "email", addr)
    assert out[-1] == T("ASK", "password", "Password from the email", "secret"), out
    return s, mail_password(srv)


async def first_sign_in(srv, s, pw, new="Fresh-start9"):
    """At a question for the password: the temporary one, then a password of the player's own. Returns
    the last line."""
    r = await say(srv, s, "ANSWER", "password", pw)
    assert r == T("ASK", "password", "New password", "secret", "new"), r
    r = await say(srv, s, "ANSWER", "password", new)
    assert r == T("ASK", "confirm", "Type it again", "secret", "new"), r
    return await say(srv, s, "ANSWER", "confirm", new)


class Helpers(unittest.TestCase):
    def test_schedule(self):
        self.assertEqual((auth.lock_secs(1), auth.lock_secs(2)), (0, 0))      # two tries before any wait
        self.assertEqual(auth.lock_secs(3), 60)
        self.assertEqual(auth.lock_secs(5), 900)
        self.assertTrue(auth.lock_secs(4) > 60 and auth.lock_secs(6) > 900)
        self.assertEqual(auth.lock_secs(20), 4 * 3600)       # at most 4 hours

    def test_password_hashing(self):
        h = auth.hash_password("correct horse")
        self.assertTrue(h.startswith("scrypt$16384$8$1$"))
        self.assertNotIn("correct", h)
        self.assertTrue(auth.check_password("correct horse", h))
        self.assertFalse(auth.check_password("correct horsf", h))
        self.assertFalse(auth.check_password("correct horse", ""))
        self.assertNotEqual(h, auth.hash_password("correct horse"))       # salted

    def test_the_password_rule(self):
        """8 to 28 characters from at least three of the four kinds, said plainly when refused."""
        self.assertEqual(auth.PW_MAX, 28)
        for good in ("Abcdefg1", "abcdefg1!", "ABCDEFG1!", "Abc defgh", "with Inner spaces!", "x" * 24 + "A1!z"):
            self.assertIsNone(auth.password_problem(good), good)
        refusals = {"Abc1!": "That password is too short. ",
                    "abcdefgh": "That password uses only one of the four kinds. ",
                    "abcdefgh12": "That password uses only two of the four kinds. ",
                    "ABCDEFGH!!": "That password uses only two of the four kinds. ",
                    "12345678": "That password uses only one of the four kinds. ",
                    "x" * 25 + "A1!z": "That password is too long. ",
                    "x" * 63 + "A1!": "That password is too long. "}
        for bad, start in refusals.items():
            self.assertEqual(auth.password_problem(bad), start + auth.PW_RULE, bad)
        self.assertEqual(auth.password_problem("café-Au-lait1"),
                         "A password is plain ASCII: letters, digits, symbols and spaces.")
        self.assertEqual(auth.password_problem(" Leading space1"), "A password cannot start or end with a space.")
        self.assertIn("three of these four kinds: lowercase letters, capital letters, digits and symbols",
                      auth.PW_RULE)
        self.assertIn("at most 28", auth.PW_RULE)

    def test_temporary_passwords(self):
        pw = auth.temp_password()
        self.assertTrue(re.fullmatch(TEMP_FORM, pw), "not three groups of four")
        self.assertFalse(set(pw) & set("01ilo"))                          # nothing to mistake for another
        stored = auth.temp_cred(pw, now=1000)
        self.assertTrue(pw.replace("-", "") not in stored, "the password is stored")
        self.assertTrue(stored.startswith("%d$scrypt$" % (1000 + auth.TEMP_SECS)))
        self.assertTrue(auth.check_temp(pw, stored, now=1000))
        self.assertTrue(auth.check_temp(pw.upper().replace("-", " "), stored, now=1000))   # as typed on any keyboard
        self.assertTrue(auth.check_temp(pw, stored, now=1000 + auth.TEMP_SECS))
        self.assertFalse(auth.check_temp(pw, stored, now=1001 + auth.TEMP_SECS))           # a day, then no more
        self.assertFalse(auth.check_temp("abcd-efgh-jkmn", stored, now=1000))
        self.assertFalse(auth.check_temp(pw, "", now=1000))

    def test_combinations(self):
        for pair in (("none", "none"), ("password", "password"), ("password", "email")):
            self.assertIsNone(auth.combo_problem(*pair), pair)
        for pair in (("password", "none"), ("none", "password"), ("none", "email"), ("token", "password"),
                     ("password", "token")):
            self.assertIsNotNone(auth.combo_problem(*pair), pair)
        self.assertEqual(sorted(auth.SIGNIN), ["none", "password"])
        self.assertEqual(sorted(auth.SIGNUP), ["email", "none", "password"])
        srv = server("password", "none")                 # a pair that cannot work falls back, with a warning
        self.assertEqual(srv.auth.greeting(), ["AUTH=password", "SIGNUP=password"])


class NoneNone(unittest.IsolatedAsyncioTestCase):
    async def test_name_alone_through_a_session(self):
        srv = server("none")
        self.assertEqual(srv.auth.greeting(), ["AUTH=none", "SIGNUP=none"])
        out = await req(srv, public(), "SIGNIN", "ann")                      # a new name: sign up with REGISTER
        self.assertEqual(out[-1].split("\t")[:2], ["ERROR", "NOPLAYER"])
        self.assertEqual(await say(srv, public(), "REGISTER", "ann"), T("OK", "-"))
        self.assertEqual(await say(srv, public(), "SIGNIN", "ann"), T("OK", "-"))
        self.assertEqual(await say(srv, public(), "SIGNIN", "ann", "password=whatever"), T("OK", "-"))   # ignored
        self.assertEqual(await say(srv, public(), "SIGNIN", "ann", "key=whatever"), T("OK", "-"))        # ignored
        r = await say(srv, frontend(), "SIGNIN", "ann")                      # a session, as for any method
        self.assertRegex(r, SID)
        c = frontend()
        self.assertEqual(await say(srv, c, "SESSION", r.split("\t")[1]), T("OK", "ann"))
        self.assertEqual(await say(srv, c, "PASSWORD"),
                         T("ERROR", "NOAUTH", "this parlor's sign-in has no password to change"))
        self.assertEqual(await say(srv, c, "TOK", "abcd"), T("ERROR", "UNKNOWN", "there is no such request"))
        self.assertEqual(await say(srv, c, "SIGNOUT"), T("OK", "1"))
        self.assertEqual(await say(srv, frontend(), "SESSION", r.split("\t")[1]),
                         T("ERROR", "NOSESSION", "there is no such session. Sign in again."))


class PasswordPassword(unittest.IsolatedAsyncioTestCase):
    async def test_sign_up_sign_in_lockout_change_reset(self):
        srv = server("password")
        self.assertEqual(srv.auth.greeting(), ["AUTH=password", "SIGNUP=password"])
        s = public()
        out = await req(srv, s, "SIGNIN", "bo")                               # no account: sign-in only signs in
        self.assertEqual(out[-1].split("\t")[:2], ["ERROR", "NOPLAYER"])
        ask = T("ASK", "password", "Choose a password", "secret", "cred", "new")
        out = await req(srv, s, "REGISTER", "bo")
        self.assertEqual(out, inf("New account bo: choose a password.") + RULE + [ask])
        self.assertEqual(await req(srv, s, "ANSWER", "password", "short"),
                         inf("That password is too short. " + auth.PW_RULE) + [ask])
        self.assertEqual((await req(srv, s, "ANSWER", "password", "only lowercase"))[:-1],
                         inf("That password uses only two of the four kinds. " + auth.PW_RULE))
        self.assertEqual((await req(srv, s, "ANSWER", "password", "Bo secret 1" + "x" * 30))[:-1],
                         inf("That password is too long. " + auth.PW_RULE))
        await say(srv, s, "ANSWER", "password", "Bo secret 1")                  # spaces are kept
        self.assertEqual(await req(srv, s, "ANSWER", "confirm", "Bo secret 2"),
                         inf("The two did not match. " + auth.PW_RULE) + [ask])
        await say(srv, s, "ANSWER", "password", "Bo secret 1")
        self.assertEqual(await say(srv, s, "ANSWER", "confirm", "Bo secret 1"), T("OK", "-"))
        row = srv.store.db.execute("SELECT cred, temp, pending FROM players WHERE key='bo'").fetchone()
        self.assertTrue(row[0].startswith("scrypt$") and "secret" not in row[0])
        self.assertEqual(row[1:], ("", 0))
        # sign in: the name, then the password when asked, or at once with password=
        self.assertEqual(await say(srv, public(), "SIGNIN", "bo", "password=Bo secret 1"), T("OK", "-"))
        f = frontend()
        self.assertEqual(await say(srv, f, "SIGNIN", "bo"), T("ASK", "password", "Password", "secret", "cred"))
        self.assertRegex(await say(srv, f, "ANSWER", "password", "Bo secret 1"), SID)
        # two wrong passwords are only refused; the third locks the name a minute, and even the right one waits
        for _ in range(2):
            c = public()
            await say(srv, c, "SIGNIN", "bo")
            self.assertEqual(await say(srv, c, "ANSWER", "password", "nope nope"),
                             T("ERROR", "WRONG", "Wrong password. Try again."))
        c = public()
        await say(srv, c, "SIGNIN", "bo")
        self.assertRegex(await say(srv, c, "ANSWER", "password", "nope nope"),
                         r"^ERROR\tLOCKED\twait=60 Wrong password. Try again in 60 seconds.$")
        self.assertTrue((await say(srv, public(), "SIGNIN", "bo")).startswith("ERROR\tLOCKED\twait="))
        self.assertTrue((await say(srv, public(), "SIGNIN", "bo", "password=Bo secret 1")).startswith(
            "ERROR\tLOCKED\twait="))
        srv.players["bo"].locked_until = 0
        # change: current, new, again; other sessions end, this one stays
        other = frontend()
        await say(srv, other, "SIGNIN", "bo")
        await say(srv, other, "ANSWER", "password", "Bo secret 1")
        self.assertEqual(await say(srv, f, "PASSWORD"), T("ASK", "current", "Current password", "secret"))
        self.assertEqual(await say(srv, f, "ANSWER", "current", "Bo secret 1"),
                         T("ASK", "password", "New password", "secret", "new"))
        self.assertTrue((await say(srv, f, "ANSWER", "password", "weakweak")).startswith(
            T("ASK", "password", "New password")))
        self.assertEqual(await say(srv, f, "ANSWER", "password", "New secret 9"),
                         T("ASK", "confirm", "Type it again", "secret", "new"))
        self.assertEqual(await say(srv, f, "ANSWER", "confirm", "New secret 9"), "OK")
        self.assertEqual(await say(srv, f, "LIST"), "OK")
        self.assertEqual(await say(srv, other, "LIST"), T("ERROR", "SIGNEDOUT", "your session has ended. Sign in again."))
        c = public()
        await say(srv, c, "SIGNIN", "bo")
        self.assertEqual(await say(srv, c, "ANSWER", "password", "New secret 9"), T("OK", "-"))
        # the operator's reset: a temporary password; the old one stops working, then a new one is chosen
        good, text, code = await srv.accounts.reset("bo")
        self.assertTrue(good)
        self.assertTrue(code in text, "the text gives the password")
        self.assertTrue(re.fullmatch(TEMP_FORM, code), "not a temporary password")
        self.assertEqual(await say(srv, f, "LIST"), T("ERROR", "SIGNEDOUT", "your session has ended. Sign in again."))
        c = public()
        await say(srv, c, "SIGNIN", "bo")
        self.assertTrue((await say(srv, c, "ANSWER", "password", "New secret 9")).startswith("ERROR\tWRONG"))
        srv.players["bo"].locked_until = 0
        c = public()
        await say(srv, c, "SIGNIN", "bo")
        self.assertEqual(await req(srv, c, "ANSWER", "password", code),
                         inf("That was a temporary password. Choose a password of your own now.") + RULE +
                         [T("ASK", "password", "New password", "secret", "new")])
        await say(srv, c, "ANSWER", "password", "Third secret")
        self.assertEqual(await say(srv, c, "ANSWER", "confirm", "Third secret"), T("OK", "-"))
        c = public()
        await say(srv, c, "SIGNIN", "bo")
        self.assertTrue((await say(srv, c, "ANSWER", "password", code)).startswith("ERROR\tWRONG"))   # used up


class EmailSignUp(unittest.IsolatedAsyncioTestCase):
    async def test_a_password_by_mail_then_one_of_your_own(self):
        srv = server("password", "email")
        self.assertEqual(srv.auth.greeting(), ["AUTH=password", "SIGNUP=email"])
        s = public()
        self.assertEqual((await say(srv, s, "SIGNIN", "eli")).split("\t")[:2], ["ERROR", "NOPLAYER"])
        self.assertEqual(await req(srv, s, "REGISTER", "eli"),
                         inf("New account: eli.", "We email you a password to sign in with. Then you choose your own.") +
                         [T("ASK", "email", "Email address")])
        self.assertEqual(await req(srv, s, "ANSWER", "email", "Eli@Example.org"),
                         inf("We emailed a password for eli to eli@example.org.",
                             "It works for 24 hours. Type it here, or sign in with it later.",
                             "The email may take a while.",
                             "You can ask again after 7 days.") +
                         [T("ASK", "password", "Password from the email", "secret")])
        # the mail: the name, the password, where to sign in, and that it expires
        mail = srv.auth.mailer.last
        self.assertEqual((mail["to"], mail["subject"]), ("eli@example.org", "Your ParlorNet password"))
        pw = mail_password(srv)
        self.assertTrue(re.fullmatch(TEMP_FORM, pw), "not a temporary password")
        body = mail["body"]
        for want in ("Name:      eli", "It works for 24 hours.", auth.SIGNUP_LAST,
                     "The first time you sign in with it, you choose a password of your own.",
                     "Sign in as eli where you signed up."):                   # no web or telnet declared here
            self.assertTrue(want in body, want)
        self.assertTrue(auth.SIGNUP_LAST.startswith("Nothing is kept until you sign in with this password."))
        self.assertTrue(auth.SIGNUP_LAST.endswith("If you did not sign up for an account, you can ignore this "
                                                  "message and it will expire shortly."))
        # the pending account: the name is held, only a hash of the password is kept
        p = srv.players["eli"]
        self.assertGreater(p.pending, time.time() + auth.PENDING_SECS - 60)
        self.assertEqual((p.cred, p.email, p.verified), ("", "eli@example.org", False))
        row = srv.store.db.execute("SELECT temp FROM players WHERE key='eli'").fetchone()[0]
        self.assertTrue(row.startswith(str(int(p.pending))[:5]) and pw.replace("-", "") not in row, "stored as is")
        self.assertEqual(await say(srv, public(), "REGISTER", "eli"),
                         T("ERROR", "NAMEINUSE", "the name eli is taken. Choose another."))
        # the first sign-in with it confirms the account and asks at once for a password of the player's own
        self.assertEqual(await req(srv, s, "ANSWER", "password", pw.upper()),
                         inf("That was a temporary password. Choose a password of your own now.") + RULE +
                         [T("ASK", "password", "New password", "secret", "new")])
        self.assertEqual((p.pending, p.verified), (0, True))
        self.assertEqual(await say(srv, s, "LIST"), T("ERROR", "NOHELO", "sign in first"))      # not signed in yet
        self.assertEqual((await req(srv, s, "ANSWER", "password", pw))[:-1],
                         inf("Choose a password of your own, not the one we emailed. " + auth.PW_RULE))
        self.assertEqual((await req(srv, s, "ANSWER", "password", "elielieli"))[:-1],
                         inf("That password uses only one of the four kinds. " + auth.PW_RULE))
        self.assertEqual(await say(srv, s, "ANSWER", "password", "Eli's own 1"),
                         T("ASK", "confirm", "Type it again", "secret", "new"))
        self.assertEqual(await say(srv, s, "ANSWER", "confirm", "Eli's own 1"), T("OK", "-"))
        self.assertEqual((await say(srv, s, "LIST")), "OK")
        self.assertEqual((p.temp, p.pending), ("", 0))
        self.assertTrue(auth.check_password("Eli's own 1", p.cred))
        c = public()
        self.assertEqual(await req(srv, c, "SIGNIN", "eli"),
                         inf("Forgot your password? Answer reset and we email you a new one.") +
                         [T("ASK", "password", "Password", "secret", "cred")])
        self.assertEqual(await say(srv, c, "ANSWER", "password", "Eli's own 1"), T("OK", "-"))
        c = public()
        await say(srv, c, "SIGNIN", "eli")
        self.assertTrue((await say(srv, c, "ANSWER", "password", pw)).startswith("ERROR\tWRONG"))   # used up

    async def test_the_mail_names_the_web_address_without_a_port(self):
        """With web.public_url the sign-up and the forgotten-password mail name that address, never the web
        extension's port. Telnet still has its port, and without the setting the host-and-port form stays."""
        srv = server("password", "email")
        srv.protocols[object()] = {"HTTP": [6500, "HTTP", ""], "TELNET": [6502, "Telnet", ""]}
        srv.settings["web.public_url"] = "https://games.example.org/"
        await email_signup(srv, "gus", "gus@example.org")
        body = srv.auth.mailer.last["body"]
        self.assertIn("Sign in as gus on the web at https://games.example.org/ or by telnet to test port 6502.", body)
        self.assertNotIn("6500", body)
        srv.settings["web.public_url"] = ""
        await email_signup(srv, "hal", "hal@example.org")
        self.assertIn("Sign in as hal on the web at http://test:6500/ or", srv.auth.mailer.last["body"])

    async def test_signing_in_later_and_the_mail_names_where(self):
        srv = server("password", "email")
        srv.protocols[object()] = {"HTTP": [6500, "HTTP", ""], "TELNET": [6502, "Telnet", ""]}
        s, pw = await email_signup(srv, "fia", "fia@example.org")
        self.assertTrue("Sign in as fia on the web at http://test:6500/ or by telnet to test port 6502."
                        in srv.auth.mailer.last["body"], "where to sign in")
        s.closing = True                                     # the dialog ends; the account waits
        f = frontend()
        self.assertEqual(await req(srv, f, "SIGNIN", "fia"),
                         inf("Type the password we emailed you.") + [T("ASK", "password", "Password", "secret", "cred")])
        self.assertEqual(await say(srv, f, "ANSWER", "password", "not-the-one"),
                         T("ERROR", "WRONG", "Wrong password. Try again."))
        srv.players["fia"].locked_until = 0
        f = frontend()
        await say(srv, f, "SIGNIN", "fia")
        r = await say(srv, f, "ANSWER", "password", "reset")         # no reset before it is confirmed: a wrong one
        self.assertEqual(r, T("ERROR", "WRONG", "Wrong password. Try again."))
        f = frontend()
        await say(srv, f, "SIGNIN", "fia")
        r = await say(srv, f, "ANSWER", "password", "not-it-either")         # the third wrong answer locks it
        self.assertTrue(r.startswith("ERROR\tLOCKED\twait=60 ") and "Wrong password" in r, r)
        f = frontend()
        await say(srv, f, "SIGNIN", "fia")
        self.assertRegex(await first_sign_in(srv, f, pw), SID)    # a temporary password works while locked

    async def test_a_pending_account_expires_after_a_day(self):
        srv = server("password", "email")
        s, pw = await email_signup(srv, "gus", "gus@example.org")
        now = time.time()
        self.assertEqual(srv.accounts.expire(now + auth.PENDING_SECS - 60), [])
        self.assertIsNotNone(srv.players.get("gus"))
        self.assertEqual(srv.accounts.signups.status()["pending"], 1)
        srv.accounts.sweep(now + auth.PENDING_SECS + 1)                          # the core's sweep, a day on
        self.assertIsNone(srv.players.get("gus"))
        self.assertIsNone(srv.store.db.execute("SELECT key FROM players WHERE key='gus'").fetchone())
        self.assertEqual(await say(srv, public(), "SIGNIN", "gus"), T("ERROR", "NOPLAYER", "no account named gus here"))
        self.assertEqual(await say(srv, public(), "REGISTER", "gus"), T("ASK", "email", "Email address"))   # the name is free
        # a confirmed account is never expired, even if no password was chosen yet
        s, pw = await email_signup(srv, "hal", "hal@example.org")
        self.assertEqual(await say(srv, s, "ANSWER", "password", pw), T("ASK", "password", "New password", "secret", "new"))
        srv.accounts.sweep(now + 2 * auth.PENDING_SECS)
        self.assertIsNotNone(srv.players.get("hal"))
        self.assertEqual(srv.players["hal"].temp, "")                           # its temporary password ended

    async def test_forgotten_password(self):
        srv = server("password", "email")
        s, pw = await email_signup(srv, "ida", "ida@example.org")
        self.assertEqual(await first_sign_in(srv, s, pw, "Ida's first 1"), T("OK", "-"))
        srv.store.db.execute("UPDATE email_log SET at = at - 120")
        s = public()
        await say(srv, s, "SIGNIN", "ida")
        self.assertEqual(await req(srv, s, "ANSWER", "password", "reset"),
                         inf("We emailed a new password to the address on file.",
                             "It works for 24 hours. Your old password works until you use it.",
                             "Type the new one here, or sign in with it later.") +
                         [T("ASK", "password", "Password", "secret")])
        mail = srv.auth.mailer.last
        self.assertEqual((mail["to"], mail["subject"]), ("ida@example.org", "Your new ParlorNet password"))
        self.assertTrue("Until then your old password keeps working." in mail["body"], "the old one works")
        new = mail_password(srv)
        self.assertTrue(new != pw, "a new password")
        # the old password still works until the new one is used
        self.assertEqual(await say(srv, s, "ANSWER", "password", "Ida's first 1"), T("OK", "-"))
        c = public()
        await say(srv, c, "SIGNIN", "ida")
        self.assertEqual(await first_sign_in(srv, c, new, "Ida's second 2"), T("OK", "-"))
        self.assertEqual(srv.store.email_count(0, name="ida", kind="recovery-own")[0], 1)    # the owner's, then
        c = public()
        await say(srv, c, "SIGNIN", "ida")
        self.assertTrue((await say(srv, c, "ANSWER", "password", "Ida's first 1")).startswith("ERROR\tWRONG"))
        # the limits: two recovery mails for a name from one client address a day
        srv.players["ida"].locked_until = 0
        srv.store.db.execute("UPDATE email_log SET at = at - 120")
        c = public()
        await say(srv, c, "SIGNIN", "ida")
        self.assertEqual(await say(srv, c, "ANSWER", "password", "reset"), T("ASK", "password", "Password", "secret"))
        srv.store.db.execute("UPDATE email_log SET at = at - 120")
        c = public()
        await say(srv, c, "SIGNIN", "ida")
        self.assertTrue((await say(srv, c, "ANSWER", "password", "reset")).startswith(
            "ERROR\tBUSY\twait=86400 You asked for this name's recovery twice today"))
        # the mail log keeps a keyed hash of the address, never the address
        rows = srv.store.db.execute("SELECT addr FROM email_log").fetchall()
        self.assertTrue(rows and all("@" not in r[0] and len(r[0]) == 64 for r in rows))

    async def test_email_rules_and_caps(self):
        srv = server("password", "email")
        s, pw = await email_signup(srv, "dee", "dee@example.org")
        await first_sign_in(srv, s, pw)
        srv.store.db.execute("UPDATE email_log SET at = at - 120")
        s = public()
        await say(srv, s, "REGISTER", "eve")
        self.assertEqual(await say(srv, s, "ANSWER", "email", "not-an-address"), T("ASK", "email", "Email address"))
        # an address in use: the same answer as a free one, and nothing signs in to that account. dee's own
        # sign-up was that address's one sign-up email for the cooldown, so nothing goes now
        last = srv.auth.mailer.last
        self.assertEqual(await say(srv, s, "ANSWER", "email", "dee@example.org"),
                         T("ASK", "password", "Password from the email", "secret"))
        self.assertIs(srv.auth.mailer.last, last)
        self.assertEqual(srv.players["eve"].email, None)
        self.assertTrue(srv.players["eve"].pending and srv.players["eve"].temp)    # the same shape as any
        self.assertEqual(srv.accounts.signups.clear("dee@example.org"), 1)    # the operator clears it:
        srv.store.db.execute("UPDATE email_log SET at = at - 120")
        s = public()
        await say(srv, s, "REGISTER", "eve2")
        self.assertEqual(await say(srv, s, "ANSWER", "email", "dee@example.org"),
                         T("ASK", "password", "Password from the email", "secret"))
        self.assertEqual(srv.auth.mailer.last["to"], "dee@example.org")      # its owner gets a notice
        self.assertTrue("It already has a\nname there: dee" in srv.auth.mailer.last["body"], "the notice")
        self.assertTrue("Password:" not in srv.auth.mailer.last["body"], "a notice holds no password")
        self.assertEqual(srv.accounts.player_by_email("dee@example.org").name, "dee")
        srv.store.db.execute("UPDATE email_log SET at = at - 120")
        for i in range(3):
            s = public()
            await say(srv, s, "REGISTER", "fay%d" % i)
            r = await say(srv, s, "ANSWER", "email", "same@example.org")
        self.assertTrue(r.startswith("ERROR\tBUSY\twait="), r)               # a minute between mails
        srv.store.db.execute("UPDATE email_log SET at = at - 120")
        for i in range(2):
            s = public()
            await say(srv, s, "REGISTER", "gil%d" % i)
            await say(srv, s, "ANSWER", "email", "same@example.org")
            srv.store.db.execute("UPDATE email_log SET at = at - 61")
        s = public()
        await say(srv, s, "REGISTER", "fay9")
        self.assertEqual(await say(srv, s, "ANSWER", "email", "same@example.org"),
                         T("ERROR", "BUSY", "wait=3600 Too many emails to this address. Try again in an hour."))
        self.assertIsNone(srv.players.get("fay9"))                           # refused: nothing was made
        srv.store.block_email("bounced@example.org", "test")
        s = public()
        await say(srv, s, "REGISTER", "hal")
        self.assertEqual(await say(srv, s, "ANSWER", "email", "bounced@example.org"),
                         T("ERROR", "NOMAIL", "mail to that address cannot be delivered"))

    async def test_clients_that_cannot_prompt(self):
        """caps=: a client that can only answer a secret question (its password field) is refused a sign-up
        cleanly, and a pending account's sign-in with a plain pointer to the web or telnet, where the new
        password can be chosen; once chosen, it signs in there like any client."""
        srv = server("password", "email")
        s, pw = await email_signup(srv, "ola", "ola@example.org")
        for caps in ("s", "si"):
            c = frontend("outland")
            if caps == "s":
                self.assertEqual(await say(srv, c, "REGISTER", "newbie", "caps=" + caps),
                                 T("ERROR", "CANNOT", "this client cannot show the next step. Use the web or telnet."))
            # the note is optional
            self.assertEqual(await say(srv, c, "SIGNIN", "ola", "caps=" + caps),
                             T("ASK", "password", "Password", "secret", "cred"))
            r = await req(srv, c, "ANSWER", "password", pw)
            if caps == "s":
                self.assertEqual(r, [T("ERROR", "NEWPASS", "Sign in on the web or by telnet first to choose your password.")])
            else:                   # it can show lines: the step is sent, and the adapter cannot answer it
                self.assertEqual(r[-1], T("ASK", "password", "New password", "secret", "new"))
            self.assertIsNone(c.pending if caps == "s" else None)
        self.assertEqual(srv.players["ola"].pending, 0)                         # confirmed all the same
        t = public()
        await say(srv, t, "SIGNIN", "ola")
        self.assertEqual(await first_sign_in(srv, t, pw, "Ola's own 1"), T("OK", "-"))
        c = frontend("outland")
        await say(srv, c, "SIGNIN", "ola", "caps=s")
        self.assertRegex(await say(srv, c, "ANSWER", "password", "Ola's own 1"), SID)
        self.assertTrue((await say(srv, frontend(), "SIGNIN", "ola", "caps=zz")).startswith("ERROR\tSYNTAX"))
        out = await req(srv, public(), "SIGNIN", "ola")                           # every line fits 127 characters
        self.assertTrue(all(len(l) <= 127 for l in out), out)

    async def test_at_most_so_many_pending(self):
        srv = server("password", "email")
        srv.settings["signup.max_pending"] = "2"
        for i, name in enumerate(("pa", "pb")):
            srv.store.db.execute("UPDATE email_log SET at = at - 120")
            await email_signup(srv, name, "%s@example.org" % name, Session(None))
        r = await say(srv, public(), "REGISTER", "pc")
        self.assertTrue(r.startswith("ERROR\tBUSY\twait=8640") and "Too many sign-ups in progress" in r, r)
        srv.accounts.expire(time.time() + auth.PENDING_SECS + 1)
        self.assertEqual(await say(srv, public(), "REGISTER", "pc"), T("ASK", "email", "Email address"))


class Sessions(unittest.IsolatedAsyncioTestCase):
    async def signed_in(self, srv, name, conn=None):
        conn = conn or frontend()
        r = await say(srv, conn, "SIGNIN", name)
        if r.startswith("ERROR\tNOPLAYER"):
            r = await say(srv, conn, "REGISTER", name)
        self.assertRegex(r, SID)
        return conn, r.split("\t")[1]

    async def test_resume_only_on_the_frontend_channel_and_within_expiry(self):
        srv = server("none")
        _, sid = await self.signed_in(srv, "sam")
        self.assertEqual(await say(srv, public(), "SESSION", sid),
                         T("ERROR", "NOTFRONTEND", "SESSION is only for server extensions"))
        self.assertEqual(await say(srv, frontend(), "SESSION", sid), T("OK", "sam"))
        self.assertTrue((await say(srv, frontend("telnet"), "SESSION", sid)).startswith("ERROR\tNOSESSION"))
        rows = srv.store.db.execute("SELECT * FROM sessions").fetchall()
        self.assertEqual(len(rows), 1)
        self.assertNotIn(sid, repr(rows))                   # only the hash is stored
        srv.settings["session.idle_secs"] = "5"
        next(iter(srv.accounts.sessions.values())).used -= 6
        self.assertTrue((await say(srv, frontend(), "SESSION", sid)).startswith("ERROR\tNOSESSION"))
        self.assertEqual(srv.store.db.execute("SELECT COUNT(*) FROM sessions").fetchone()[0], 0)
        srv.settings["session.max_secs"] = "60"
        _, sid = await self.signed_in(srv, "sam")
        c = frontend()
        self.assertEqual(await say(srv, c, "SESSION", sid), T("OK", "sam"))
        self.assertEqual(await say(srv, c, "LIST"), "OK")
        next(iter(srv.accounts.sessions.values())).created -= 61
        self.assertEqual(await say(srv, c, "LIST"), T("ERROR", "SIGNEDOUT", "your session has ended. Sign in again."))
        self.assertEqual(await say(srv, c, "LIST"), T("ERROR", "NOHELO", "sign in first"))
        self.assertTrue((await say(srv, frontend(), "SESSION", sid)).startswith("ERROR\tNOSESSION"))

    async def test_a_session_runs_out_after_the_idle_limit_on_the_accounts_clock(self):
        """A session that is used again within session.idle_secs lives on, and one that is left alone for longer
        ends. The accounts' clock is a fake one, so no wait is needed and no stall of the machine can matter."""
        from unittest import mock
        from parlord import accounts
        now = [1_800_000_000.0]
        clock = mock.Mock(wraps=time, time=lambda: now[0])
        with mock.patch.object(accounts, "time", clock):
            srv = server("none")
            srv.settings["session.idle_secs"] = "2"
            _, sid = await self.signed_in(srv, "ezra")
            for _ in range(3):
                now[0] += 1.9                           # each use is inside the limit, and the limit restarts
                self.assertEqual(await say(srv, frontend(), "SESSION", sid), T("OK", "ezra"))
            now[0] += 2.1                               # left alone for longer than the limit
            self.assertTrue((await say(srv, frontend(), "SESSION", sid)).startswith("ERROR\tNOSESSION"))

    async def test_signout_and_signout_all(self):
        srv = server("none")
        a, sid_a = await self.signed_in(srv, "una")
        b, sid_b = await self.signed_in(srv, "una")
        p = public()
        self.assertEqual(await say(srv, p, "SIGNIN", "una"), T("OK", "-"))
        other, sid_o = await self.signed_in(srv, "vic")
        self.assertEqual(await say(srv, a, "SIGNOUT"), T("OK", "1"))
        self.assertEqual(await say(srv, a, "LIST"), T("ERROR", "NOHELO", "sign in first"))
        self.assertTrue((await say(srv, frontend(), "SESSION", sid_a)).startswith("ERROR\tNOSESSION"))
        self.assertEqual(await say(srv, frontend(), "SESSION", sid_b), T("OK", "una"))
        self.assertEqual(await say(srv, b, "SIGNOUT", "all"), T("OK", "2"))
        self.assertEqual(await say(srv, p, "LIST"), T("ERROR", "SIGNEDOUT", "your session has ended. Sign in again."))
        self.assertTrue((await say(srv, frontend(), "SESSION", sid_b)).startswith("ERROR\tNOSESSION"))
        self.assertEqual(await say(srv, frontend(), "SESSION", sid_o), T("OK", "vic"))
        self.assertEqual(await say(srv, public(), "SIGNOUT"), T("ERROR", "NOHELO", "sign in first"))
        self.assertEqual(await say(srv, other, "SIGNOUT", "everything"), T("ERROR", "SYNTAX", "SIGNOUT [all]"))

    async def test_suspend_delete_and_method_change_end_sessions(self):
        srv = server("none")
        live, sid = await self.signed_in(srv, "wes")
        self.assertTrue(srv.accounts.suspend("wes"))
        self.assertEqual(await say(srv, live, "LIST"), T("ERROR", "SIGNEDOUT", "your session has ended. Sign in again."))
        self.assertTrue((await say(srv, frontend(), "SESSION", sid)).startswith("ERROR\tNOSESSION"))
        self.assertEqual(await say(srv, frontend(), "SIGNIN", "wes"), T("ERROR", "SUSPENDED", "this name is suspended"))
        srv.accounts.suspend("wes", False)
        live, sid = await self.signed_in(srv, "wes")
        self.assertTrue(srv.accounts.delete("wes"))
        self.assertEqual(await say(srv, live, "LIST"), T("ERROR", "SIGNEDOUT", "your session has ended. Sign in again."))
        self.assertTrue((await say(srv, frontend(), "SESSION", sid)).startswith("ERROR\tNOSESSION"))
        live, sid = await self.signed_in(srv, "xan")
        srv.set_setting("auth.signin", "password")       # sessions made under none do not carry over
        self.assertEqual(srv.auth.name, "password+password")
        self.assertEqual(await say(srv, live, "LIST"), T("ERROR", "SIGNEDOUT", "your session has ended. Sign in again."))
        self.assertTrue((await say(srv, frontend(), "SESSION", sid)).startswith("ERROR\tNOSESSION"))

    async def test_failed_resumes_are_refused_after_three(self):
        srv = server("none")
        _, sid = await self.signed_in(srv, "yul")
        c = frontend()
        for bad in ("x", "A" * 22, "B" * 22):
            self.assertTrue((await say(srv, c, "SESSION", bad)).startswith("ERROR\tNOSESSION"))
        self.assertEqual(await say(srv, c, "SESSION", sid), T("ERROR", "RATE", "too many failed SESSION on this connection"))
        self.assertEqual(await say(srv, frontend(), "SESSION", sid), T("OK", "yul"))

    async def test_sessions_survive_a_restart(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            db = os.path.join(d, "p.db")
            srv = server("none", None, db)
            _, sid = await self.signed_in(srv, "zed")
            srv2 = server("none", None, db)
            srv2.load_state()
            self.assertEqual(await say(srv2, frontend(), "SESSION", sid), T("OK", "zed"))


if __name__ == "__main__":
    unittest.main()
