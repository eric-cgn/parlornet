"""Stay signed in (docs/accounts.md, Staying signed in; docs/protocol.md, KEY; docs/security-design.md, the
decision record): a sign-in key for a computer, asked for right after the password (KEY NEW) and given once;
signing in with it (SIGNIN name key=K) and with the password when it is refused (ERROR NOKEY); expiry after
keys.idle_secs unused, with a fake clock; forgetting one, all, and the one of this session; signing out, a
password change and the operator's reset forgetting them; wrong keys counting toward the lockout and the budgets;
the comparison in constant time; keys and passwords never in a log, a reply or a stored record; the web's Stay
signed in checkbox and its cookie, the profile's list, and Play's cookie. No test prints a key."""
import inspect
import os
import re
import signal
import sqlite3
import sys
import tempfile
import time
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from parlord import accounts as A, auth  # noqa: E402
from parlord.core import Session  # noqa: E402

from test_auth import (SID, T, email_signup, first_sign_in, frontend, mail_password, public, req, say,  # noqa: E402
                       server)
from speed import pending  # noqa: E402

PW, NEW_PW = "Swordfish 1997", "Swordfish 1998"
KEY = r"^OK\t[A-Za-z0-9_-]{22}$"
SIGNED_OUT = T("ERROR", "SIGNEDOUT", "your session has ended. Sign in again.")
NOKEY = T("ERROR", "NOKEY", auth.NOKEY_TEXT)


async def account(srv, name, conn=None):
    """A new account under sign-up password, signed in on conn (the public port unless given)."""
    c = conn or public()
    assert (await say(srv, c, "REGISTER", name)).startswith("ASK\tpassword")
    assert (await say(srv, c, "ANSWER", "password", PW)).startswith("ASK\tconfirm")
    assert (await say(srv, c, "ANSWER", "confirm", PW)).startswith("OK")
    return c


async def password_in(srv, name, conn=None):
    """A sign-in with the password on conn: SIGNIN, then the answer. -> the connection."""
    c = conn or public()
    r = await say(srv, c, "SIGNIN", name)
    assert r.startswith("ASK\tpassword"), r
    r = await say(srv, c, "ANSWER", "password", PW)
    assert r.startswith("OK"), r
    return c


async def key_for(srv, conn, label=""):
    r = await say(srv, conn, "KEY", "NEW", *([label] if label else []))
    assert re.match(KEY, r), r[:12]
    return r.split("\t")[1]


async def key_in(srv, name, key, conn=None):
    """The last line of a sign-in with a key, SIGNIN name key=K, and the connection."""
    c = conn or public()
    return await say(srv, c, "SIGNIN", name, "key=" + key), c


async def key_list(srv, conn):
    return await req(srv, conn, "KEY", "LIST")


class Issuing(unittest.IsolatedAsyncioTestCase):
    async def test_a_key_right_after_the_password_signs_in_next_time(self):
        srv = server("password", "password")
        a = await account(srv, "bo")
        self.assertEqual(await say(srv, a, "IDENTIFY", "MACHINE", "Apple IIe"), "OK")
        key = await key_for(srv, a)
        self.assertEqual(len(key), 22)
        self.assertEqual(await say(srv, a, "KEY", "NEW"),
                         T("ERROR", "STATE", "a key is given right after signing in with your password"))     # once
        self.assertTrue((await key_list(srv, a))[0].endswith("\there\tApple IIe"))     # the machine's name
        rows = srv.store.db.execute("SELECT * FROM signin_keys").fetchall()
        self.assertEqual(len(rows), 1)
        self.assertNotIn(key, repr(rows))                                      # only its SHA-256 is kept
        self.assertEqual(rows[0][2], A.sid_hash(key))
        r, b = await key_in(srv, "BO", key)
        self.assertEqual(r, T("OK", "-"))                                      # nothing else is asked
        self.assertEqual(await say(srv, b, "LIST"), "OK")
        self.assertEqual(await say(srv, b, "KEY", "NEW"),
                         T("ERROR", "STATE", "a key is given right after signing in with your password"))
        self.assertEqual(await key_list(srv, b), [(await key_list(srv, a))[0], T("OK", "1")])

    async def test_a_label_and_the_lines(self):
        srv = server("password", "password")
        a = await account(srv, "cy")
        await key_for(srv, a, "Commodore  64 with a very long name past it")
        line = (await key_list(srv, a))[0]
        self.assertRegex(line, r"^KEY\t\d+\t\d{4}-\d\d-\d\d\t\d{4}-\d\d-\d\d\there\tCommodore 64 with a very long na$")
        self.assertLessEqual(len(line), 127)
        b = await account(srv, "dee")
        await key_for(srv, b)
        self.assertTrue((await key_list(srv, b))[0].endswith("\there\tunnamed"))

    async def test_only_after_a_password_on_this_connection(self):
        srv = server("password", "password")
        w = await account(srv, "eve", frontend())
        self.assertEqual(await key_list(srv, w), [T("OK", "0")])
        # a resumed session (SESSION) is no sign-in with the password: it gets no key
        c = frontend()
        await say(srv, c, "SIGNIN", "eve")
        r = await say(srv, c, "ANSWER", "password", PW)
        self.assertRegex(r, SID)
        sess = frontend()
        self.assertEqual(await say(srv, sess, "SESSION", r.split("\t")[1]), T("OK", "eve"))
        self.assertTrue((await say(srv, sess, "KEY", "NEW")).startswith("ERROR\tSTATE"))
        self.assertRegex(await say(srv, c, "KEY", "NEW"), KEY)
        # under sign-in none there is nothing to keep, and a bot gets none
        none = server("none")
        n = public()
        self.assertEqual(await say(none, n, "REGISTER", "fay"), T("OK", "-"))
        self.assertTrue((await say(none, n, "KEY", "NEW")).startswith("ERROR\tNOAUTH"))
        self.assertTrue((await say(srv, public(), "KEY", "LIST")).startswith("ERROR\tNOHELO"))

    async def test_at_most_so_many(self):
        srv = server("password", "password")
        await account(srv, "gus")
        for _ in range(A.KEYS_MAX):
            c = await password_in(srv, "gus")
            await key_for(srv, c)
        c = await password_in(srv, "gus")
        self.assertTrue((await say(srv, c, "KEY", "NEW")).startswith("ERROR\tLIMIT"))

    async def test_a_key_works_only_where_it_was_given(self):
        srv = server("password", "password")
        w = await account(srv, "hal", frontend("web"))
        key = await key_for(srv, w)
        self.assertTrue((await key_in(srv, "hal", key, public()))[0].startswith("ERROR\tNOKEY"))
        self.assertTrue((await key_in(srv, "hal", key, frontend("play")))[0].startswith("ERROR\tNOKEY"))
        self.assertRegex((await key_in(srv, "hal", key, frontend("web")))[0], SID)


class Refusal(unittest.IsolatedAsyncioTestCase):
    async def test_a_refused_key_falls_back_to_the_password(self):
        srv = server("password", "password")
        a = await account(srv, "ida")
        key = await key_for(srv, a)
        self.assertEqual(await say(srv, a, "SIGNOUT"), T("OK", "1"))             # signing out forgets it
        self.assertEqual(srv.store.keys_of("ida"), [])
        r, c = await key_in(srv, "ida", key)
        self.assertEqual(r, NOKEY)
        self.assertEqual(await say(srv, c, "ANSWER", "password", PW), T("ERROR", "STATE", "nothing was asked"))
        self.assertEqual(await say(srv, c, "SIGNIN", "ida"), T("ASK", "password", "Password", "secret", "cred"))
        self.assertEqual(await say(srv, c, "ANSWER", "password", PW), T("OK", "-"))
        for bad in ("short", "x" * 22, key[:-1] + ("A" if key[-1] != "A" else "B")):
            r, _ = await key_in(srv, "ida", bad)
            self.assertTrue(r.startswith(("ERROR\tNOKEY", "ERROR\tLOCKED", "ERROR\tSYNTAX")), r)

    async def test_a_key_and_the_password_in_one_request(self):
        """The server tries the key first and uses the password only when the key is refused."""
        srv = server("password", "password")
        a = await account(srv, "ivo")
        key = await key_for(srv, a)
        c = public()                                         # the key is refused: the password signs in
        self.assertEqual(await say(srv, c, "SIGNIN", "ivo", "key=" + "A" * 22, "password=" + PW), T("OK", "-"))
        self.assertRegex(await say(srv, c, "KEY", "NEW"), KEY)       # a sign-in with the password may ask for a key
        c = public()                                         # the key is good: the password is not looked at
        self.assertEqual(await say(srv, c, "SIGNIN", "ivo", "key=" + key, "password=" + "x" * 8), T("OK", "-"))
        self.assertTrue((await say(srv, c, "KEY", "NEW")).startswith("ERROR\tSTATE"))
        c = public()                                         # both refused: the wrong password is what is said
        self.assertEqual(await say(srv, c, "SIGNIN", "ivo", "key=" + "B" * 22, "password=" + "Wrong-pass-1"),
                         T("ERROR", "WRONG", "Wrong password. Try again."))

    async def test_after_an_email_sign_up(self):
        """A pending account has no key to sign in with. The first sign-in, once the player chose a password
        of their own, may ask for one."""
        srv = server("password", "email")
        srv.settings["email.transport"] = "test"
        s, pw = await email_signup(srv, "jo", "jo@example.org")
        t = public()
        self.assertTrue((await say(srv, t, "SIGNIN", "jo", "key=" + "A" * 22)).startswith("ERROR\tNOKEY"))
        self.assertEqual(await say(srv, t, "SIGNIN", "jo"), T("ASK", "password", "Password", "secret", "cred"))
        self.assertEqual(await first_sign_in(srv, t, pw), T("OK", "-"))
        self.assertRegex(await say(srv, t, "KEY", "NEW"), KEY)


class TimeSignedIn(unittest.IsolatedAsyncioTestCase):
    async def test_a_key_starts_the_time_signed_in_and_signing_out_ends_it(self):
        """A sign-in with a key starts the time signed in (TIME) and ends the sign-in limit's wait, exactly as
        the password does. SIGNOUT forgets the key and ends the time signed in."""
        srv = server("password", "password")
        a = await account(srv, "max")
        key = await key_for(srv, a)
        c = public()
        self.assertIsNone(c.signed_in)
        before = time.monotonic()
        r, c = await key_in(srv, "max", key, c)
        self.assertEqual(r, T("OK", "-"))
        self.assertIsNotNone(c.signed_in)
        self.assertGreaterEqual(c.signed_in, before)
        c.signed_in -= 100                                  # the sign-in was 100 seconds ago
        self.assertRegex((await req(srv, c, "TIME"))[0], r"^TIME\t10[01]\t")
        self.assertEqual(await say(srv, c, "SIGNOUT"), T("OK", "1"))
        self.assertIsNone(c.signed_in)
        self.assertGreaterEqual(c.signed_out, before)       # the sign-in limit counts from here again
        self.assertEqual(srv.store.keys_of("max"), [])
        self.assertTrue((await key_in(srv, "max", key))[0].startswith("ERROR\tNOKEY"))


class Expiry(unittest.IsolatedAsyncioTestCase):
    async def test_unused_for_ninety_days(self):
        srv = server("password", "password")
        a = await account(srv, "kim")
        key = await key_for(srv, a)
        self.assertEqual(srv.accounts.key_idle(), 90 * 86400)
        start = time.time()
        with mock.patch("time.time", return_value=start + 89 * 86400):
            self.assertEqual((await key_in(srv, "kim", key))[0], T("OK", "-"))      # used: its 90 days start again
        with mock.patch("time.time", return_value=start + 178 * 86400):
            self.assertEqual((await key_in(srv, "kim", key))[0], T("OK", "-"))
        with mock.patch("time.time", return_value=start + 268 * 86400 + 60):
            self.assertTrue((await key_in(srv, "kim", key))[0].startswith("ERROR\tNOKEY"))
        self.assertEqual(srv.store.keys_of("kim"), [])                          # forgotten on the way

    async def test_the_setting_and_the_sweep(self):
        srv = server("password", "password")
        srv.settings["keys.idle_secs"] = "3600"
        a = await account(srv, "lee")
        await key_for(srv, a)
        self.assertEqual(len(srv.store.keys_of("lee")), 1)
        srv.accounts.sweep(time.time() + 1800)
        self.assertEqual(len(srv.store.keys_of("lee")), 1)
        srv.accounts.trust_swept = 0
        srv.accounts.sweep(time.time() + 3700)
        self.assertEqual(srv.store.keys_of("lee"), [])


class Forgetting(unittest.IsolatedAsyncioTestCase):
    async def computers(self, srv, name, n):
        """n computers (public-port connections) signed in with the password, each with a key."""
        out = []
        for _ in range(n):
            c = await password_in(srv, name)
            out.append((c, await key_for(srv, c)))
        return out

    async def test_one_all_and_this_one(self):
        srv = server("password", "password")
        await account(srv, "max")
        (a, ka), (b, kb), (c, kc) = await self.computers(srv, "max", 3)
        r, used_b = await key_in(srv, "max", kb)                    # someone signed in with b's key
        self.assertEqual(r, T("OK", "-"))
        nums = [int(l.split("\t")[1]) for l in (await key_list(srv, a))[:-1]]
        self.assertEqual(len(nums), 3)
        self.assertEqual(await say(srv, a, "KEY", "DELETE", nums[1]), T("OK", "1"))    # forget b from a's profile
        self.assertEqual(await say(srv, used_b, "LIST"), SIGNED_OUT)
        self.assertEqual(await say(srv, b, "LIST"), SIGNED_OUT)
        self.assertTrue((await key_in(srv, "max", kb))[0].startswith("ERROR\tNOKEY"))
        self.assertTrue((await say(srv, a, "KEY", "DELETE", nums[1])).startswith("ERROR\tNOKEY"))
        self.assertEqual(await say(srv, a, "KEY", "DELETE", "x"),
                         T("ERROR", "SYNTAX", "KEY DELETE, KEY DELETE n or KEY DELETE all"))
        # KEY DELETE alone: this computer's key, and the connection stays signed in (the setting turned off)
        self.assertEqual(await say(srv, c, "KEY", "DELETE"), T("OK", "1"))
        self.assertEqual(await say(srv, c, "LIST"), "OK")
        self.assertTrue((await say(srv, c, "KEY", "DELETE")).startswith("ERROR\tNOKEY"))
        self.assertEqual(await key_list(srv, a), [(await key_list(srv, a))[0], T("OK", "1")])
        # all of them: the computers they were given to are signed out, this connection is not
        self.assertEqual(await say(srv, c, "KEY", "DELETE", "all"), T("OK", "1"))
        self.assertEqual(await say(srv, a, "LIST"), SIGNED_OUT)
        self.assertEqual(await key_list(srv, c), [T("OK", "0")])
        self.assertTrue((await key_in(srv, "max", ka))[0].startswith("ERROR\tNOKEY"))

    async def test_signing_out_and_signing_out_everywhere(self):
        srv = server("password", "password")
        await account(srv, "ned")
        (a, ka), (b, kb) = await self.computers(srv, "ned", 2)
        r, a2 = await key_in(srv, "ned", ka)
        self.assertEqual(await say(srv, a2, "SIGNOUT"), T("OK", "1"))         # the key it signed in with is forgotten
        self.assertTrue((await key_in(srv, "ned", ka))[0].startswith("ERROR\tNOKEY"))
        self.assertEqual(len(srv.store.keys_of("ned")), 1)
        self.assertEqual(await say(srv, b, "SIGNOUT", "all"), T("OK", "3"))     # every key
        self.assertEqual(srv.store.keys_of("ned"), [])
        # a web session keeps its key across a core restart, and signing out still forgets it
        with tempfile.TemporaryDirectory() as d:
            db = os.path.join(d, "p.db")
            one = server("password", "password", db)
            await account(one, "olu", frontend())
            c = frontend()
            await say(one, c, "SIGNIN", "olu")
            sid = (await say(one, c, "ANSWER", "password", PW)).split("\t")[1]
            await key_for(one, c)
            two = server("password", "password", db)
            two.load_state()
            again = frontend()
            self.assertEqual(await say(two, again, "SESSION", sid), T("OK", "olu"))
            self.assertEqual((await key_list(two, again))[0].split("\t")[4], "here")
            self.assertEqual(await say(two, again, "SIGNOUT"), T("OK", "1"))
            self.assertEqual(two.store.keys_of("olu"), [])
            for s in (one, two):
                s.store.db.close()

    async def test_a_password_change_forgets_them_all(self):
        srv = server("password", "password")
        a = await account(srv, "pat")
        (b, kb), (c, kc) = await self.computers(srv, "pat", 2)
        r, used = await key_in(srv, "pat", kb)
        self.assertEqual(await say(srv, c, "PASSWORD"), T("ASK", "current", "Current password", "secret"))
        await say(srv, c, "ANSWER", "current", PW)
        await say(srv, c, "ANSWER", "password", NEW_PW)
        self.assertEqual(await say(srv, c, "ANSWER", "confirm", NEW_PW), "OK")
        self.assertEqual(srv.store.keys_of("pat"), [])
        self.assertEqual(await say(srv, used, "LIST"), SIGNED_OUT)
        for k in (kb, kc):
            self.assertTrue((await key_in(srv, "pat", k))[0].startswith("ERROR\tNOKEY"))
        self.assertRegex(await say(srv, c, "KEY", "NEW"), KEY)          # the new password was just typed here

    async def test_a_recovery_and_the_operator_reset_forget_them_all(self):
        srv = server("password", "email")
        srv.settings["email.transport"] = "test"
        s, pw = await email_signup(srv, "quin", "quin@example.org")
        self.assertEqual(await first_sign_in(srv, s, pw), T("OK", "-"))
        k1 = await key_for(srv, s)
        c = public()
        await say(srv, c, "SIGNIN", "quin")
        await say(srv, c, "ANSWER", "password", "reset")                      # a forgotten password, by mail
        self.assertEqual(await first_sign_in(srv, c, mail_password(srv), "Another-pass9"), T("OK", "-"))
        self.assertTrue((await key_in(srv, "quin", k1))[0].startswith("ERROR\tNOKEY"))
        k2 = await key_for(srv, c)
        ok, _, _ = await srv.accounts.reset("quin")
        self.assertTrue(ok)
        self.assertEqual(srv.store.keys_of("quin"), [])
        self.assertTrue((await key_in(srv, "quin", k2))[0].startswith("ERROR\tNOKEY"))

    async def test_deleting_the_account_deletes_its_keys(self):
        srv = server("password", "password")
        await key_for(srv, await account(srv, "rae"))
        self.assertTrue(srv.accounts.delete("rae"))
        self.assertEqual(srv.store.db.execute("SELECT COUNT(*) FROM signin_keys").fetchone()[0], 0)


class Lockout(unittest.IsolatedAsyncioTestCase):
    async def test_wrong_keys_count_like_wrong_passwords(self):
        srv = server("password", "password")
        a = await account(srv, "sam")
        key = await key_for(srv, a)
        stranger = Session(None, source="198.51.100.7")
        self.assertEqual((await key_in(srv, "sam", "A" * 22, stranger))[0], NOKEY)
        self.assertEqual((await key_in(srv, "sam", "B" * 22, stranger))[0], NOKEY)
        r = (await key_in(srv, "sam", "C" * 22, stranger))[0]
        self.assertEqual(r, T("ERROR", "NOKEY", "wait=60 %s in 60 seconds" % auth.NOKEY_TEXT))       # the third locks
        p = srv.players["sam"]
        self.assertEqual(p.fails, 3)
        self.assertEqual(len(srv.accounts.misses["198.51.100.7"]), 3)       # the address's budget counts them
        self.assertEqual(len(srv.accounts.global_misses), 3)                 # and the server's
        # while locked: a wrong key is refused with the wait and not counted again, the password unchecked
        r = (await key_in(srv, "sam", "D" * 22, stranger))[0]
        self.assertTrue(r.startswith("ERROR\tNOKEY\twait="), r)
        self.assertEqual(p.fails, 3)
        c = public()
        await say(srv, c, "SIGNIN", "sam")
        self.assertTrue((await say(srv, c, "ANSWER", "password", PW)).startswith("ERROR\tLOCKED"))
        # the right key still signs in, as a temporary password would, and clears the count
        self.assertEqual((await key_in(srv, "sam", key))[0], T("OK", "-"))
        self.assertEqual((p.fails, p.locked_until), (0, 0.0))

    async def test_wrong_passwords_and_wrong_keys_share_the_count(self):
        srv = server("password", "password")
        await account(srv, "tia")
        c = public()
        await say(srv, c, "SIGNIN", "tia")
        self.assertEqual(await say(srv, c, "ANSWER", "password", "nope"), T("ERROR", "WRONG", "Wrong password. Try again."))
        self.assertEqual((await key_in(srv, "tia", "A" * 22))[0], NOKEY)
        await say(srv, c, "SIGNIN", "tia")
        self.assertEqual(await say(srv, c, "ANSWER", "password", "nope"),
                         T("ERROR", "LOCKED", "wait=60 Wrong password. Try again in 60 seconds."))

    async def test_a_wrong_password_in_the_request_counts_too(self):
        srv = server("password", "password")
        await account(srv, "tom")
        r = await say(srv, public(), "SIGNIN", "tom", "password=" + "Wrong-pass-1")
        self.assertEqual(r, T("ERROR", "WRONG", "Wrong password. Try again."))
        self.assertEqual(srv.players["tom"].fails, 1)

    async def test_a_spent_address_budget_holds_wrong_keys(self):
        srv = server("password", "password")
        await account(srv, "uma")
        src = "203.0.113.9"
        srv.accounts.misses[src] = [time.time()] * auth.SOURCE_MISSES[0]
        r = (await key_in(srv, "uma", "A" * 22, Session(None, source=src)))[0]
        self.assertTrue(r.startswith("ERROR\tNOKEY\twait="), r)
        self.assertEqual(srv.players["uma"].fails, 0)


class ConstantTime(unittest.TestCase):
    def test_by_inspection(self):
        """The key is compared by its SHA-256 with hmac.compare_digest, against every key of the player and
        with no early return, and the channel the same way. Nothing compares a key or its hash with ==."""
        src = inspect.getsource(A.Accounts.key_check)
        self.assertIn("hmac.compare_digest(kh.encode", src)
        self.assertIn("hmac.compare_digest(kfe.encode", src)
        loop = src[src.index("for n, kh"):src.index("if found:")]
        self.assertNotIn("return", loop)
        self.assertNotIn("break", loop)
        self.assertNotRegex(src, r"(kh|h|value)\s*==")
        self.assertIn("sid_hash(", src)


SECRETS_PW = "Hidden-Pass 4711"           # the password the logging tests sign in with


def dump(db):
    """Everything in a SQLite connection or file as one string: every table's rows, and the schema."""
    return "\n".join(getattr(db, "conn", db).iterdump())


class NeverLogged(unittest.IsolatedAsyncioTestCase):
    """A key or a password in a SIGNIN request is never logged, never in a reply and never in a stored record
    (docs/design/table-events.md, Signing in with one request)."""

    async def test_the_core_logs_no_key(self):
        out, err = StringIO(), StringIO()
        replies = []
        with redirect_stdout(out), redirect_stderr(err):
            srv = server("password", "password")
            a = await account(srv, "vic")
            key = await key_for(srv, a)
            for fields in (("SIGNIN", "vic", "key=" + key), ("SIGNIN", "vic", "key=" + key[::-1]),
                           ("SIGNIN", "vic", "key=" + key[::-1], "password=" + PW),
                           ("SIGNIN", "vic", "key=" + key[::-1], "password=" + NEW_PW),
                           ("SIGNIN", "vic", "password=" + NEW_PW), ("SIGNIN", "vic", "password=" + "x" * 40),
                           ("SIGNIN", "vic", "key=" + "x" * 40, "bogus=" + key),
                           ("REGISTER", "vic", "password=" + NEW_PW)):
                replies += await req(srv, public(), *fields)
            replies += await req(srv, a, "KEY", "NEW", key)          # a key typed where a label goes is refused here
            replies += await req(srv, a, "KEY", "DELETE", key)
            replies += await req(srv, a, "SIGNOUT")
        text = out.getvalue() + err.getvalue()
        everything = text + "\n".join(replies) + dump(srv.store.db)
        for secret in (key, key[::-1], NEW_PW, "x" * 40):
            self.assertNotIn(secret, everything)
        self.assertNotIn(PW, everything)

    async def test_a_password_in_the_request_is_not_kept(self):
        """The password of SIGNIN password=P is checked and dropped: the log, the replies and the database
        hold the hash only."""
        out, err = StringIO(), StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            srv = server("password", "password")
            replies = await req(srv, public(), "REGISTER", "wyn")
            await account(srv, "wyn2")
            for fields in (("SIGNIN", "wyn2", "password=" + PW), ("SIGNIN", "wyn2", "password=" + SECRETS_PW)):
                replies += await req(srv, public(), *fields)
        everything = out.getvalue() + err.getvalue() + "\n".join(replies) + dump(srv.store.db)
        self.assertNotIn(SECRETS_PW, everything)
        self.assertNotIn(PW, everything)

    async def test_the_started_core_logs_neither(self):
        """parlord as a process: its output, every reply and a dump of its database file hold neither the key
        nor the password of a sign-in."""
        from procs import free_port, spawn
        from wireclient import Client
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        db = os.path.join(d.name, "parlord.db")
        port, logged = free_port(), []
        core = spawn("parlord", "--port", port, "--db", db, "--frontend-port", 0, "--rate", "1000", "--burst", "1000",
                     "--auth", "password", "--signup", "password", err=logged)
        self.addCleanup(procs.stop, core)
        replies = []

        async def ask(c, *fields):
            out = await c.req(*fields)
            replies.extend(out)
            return out
        a = await Client.connect(port)
        await ask(a, "REGISTER", "ona")
        await ask(a, "ANSWER", "password", PW)
        await ask(a, "ANSWER", "confirm", PW)
        key = (await a.req("KEY", "NEW"))[0].split("\t")[1]          # the one reply that holds the key
        for fields in (("SIGNIN", "ona", "key=" + key), ("SIGNIN", "ona", "key=" + key[::-1], "password=" + PW),
                       ("SIGNIN", "ona", "password=" + SECRETS_PW), ("SIGNIN", "ona", "password=" + PW),
                       ("SIGNIN", "ona", "key=" + "y" * 22, "password=" + SECRETS_PW)):
            c = await Client.connect(port)
            await ask(c, *fields)
            c.close()
        a.close()
        procs.stop(core, signal.SIGTERM)             # the database is written whole
        con = sqlite3.connect(db)
        stored = dump(con)
        con.close()
        files = b"".join(open(f, "rb").read() for f in (db, db + "-wal") if os.path.exists(f))
        everything = "\n".join(logged) + "\n".join(replies) + stored
        for secret in (key, key[::-1], PW, SECRETS_PW, "y" * 22):
            self.assertNotIn(secret, everything)
            self.assertNotIn(secret.encode(), files)


# ---- the web and Play, as processes --------------------------------------------------------------------------

import procs  # noqa: E402
from test_adapters import Stack  # noqa: E402
from test_play import PlayStack  # noqa: E402


def stop_and_read(case):
    """Stop the stack's processes and return everything they printed."""
    procs.stop_all(case.procs)
    return "\n".join(case.output)


def post_raw(port, path, form, ua=None):
    """A POST, and every Set-Cookie of its answer: (status, Location, [Set-Cookie values])."""
    import http.client
    from urllib.parse import urlencode
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    headers = {"Host": "parlornet.org:6500", "Content-Type": "application/x-www-form-urlencoded"}
    if ua:
        headers["User-Agent"] = ua
    c.request("POST", path, body=urlencode(form), headers=headers)
    r = c.getresponse()
    r.read()
    c.close()
    return r.status, r.getheader("Location"), [v for k, v in r.getheaders() if k.lower() == "set-cookie"]


def key_rows(body):
    """The profile's Stay signed in rows: [(this browser, the forget link)]."""
    out = []
    for row in body.split("<tr")[1:]:
        row = row.split("</tr>")[0]
        m = re.search(r'href="(/forget\.htm\?[^"]+)"', row)
        if m:
            out.append(("(this browser)" in row, m.group(1).replace("&amp;", "&")))
    return out


class Web(Stack):
    ua = "Mozilla/3.0 (Macintosh; I; PPC)"

    def test_stay_signed_in_on_the_web(self):
        b = self.browser()
        b.ua = self.ua
        b.login("wen", "Wen-pass-1")                        # the account
        b.get(b.link(r"/out\.htm\?(?!.*all=1)"))
        st, _, _, body = b.get("/login.htm")
        self.assertIn('<input type="checkbox" name="stay" value="1" id="in-stay" title="Stay signed in on this '
                      'computer"> <label for="in-stay">Stay signed in</label>', body)
        self.assertIn('name="stay"', self.browser().get("/welcome.htm")[3])        # the welcome page's form too
        # signing in with the box checked: the key in a long-lived cookie of its own
        st, loc, cookies = post_raw(self.web_port, "/login.htm", {"n": "wen", "k": "Wen-pass-1", "stay": "1"},
                                    self.ua)
        self.assertEqual(st, 302)
        key_cookie = [v for v in cookies if v.startswith("pnkey=")][0]
        self.assertRegex(key_cookie, r"^pnkey=wen\.[A-Za-z0-9_-]{22}; Path=/; Max-Age=7776000; HttpOnly; "
                                     r"SameSite=Lax$")       # no Secure: this page came by http
        value = key_cookie.split(";")[0].split("=", 1)[1]
        key = value.split(".")[1]
        self.assertNotIn(key, loc)
        b.jar = {"pnkey": value}                            # a browser that kept only the key cookie
        # a visit with no session signs in with the key, and asks nothing
        st, loc, _, _ = b.get("/lobby.htm")
        self.assertEqual(st, 302)
        self.assertIn("pn", b.jar)
        st, _, _, body = b.go(loc)
        self.assertIn("You are <b>wen</b>", body)
        self.assertEqual(b.get("/login.htm")[0], 302)              # nothing to sign in to: the lobby
        # the profile lists the computer, marked as this browser, with a link to forget it
        st, _, _, body = b.get("/player.htm")
        self.assertIn("Stay signed in", body)
        self.assertIn("Netscape Navigator 3.0 <b>(this browser)</b>", body)
        self.assertIn("Forget them all", body)
        # a second browser stays signed in too; forgetting it from here signs it out there
        b2 = self.browser()
        b2.post("/login.htm", {"n": "wen", "k": "Wen-pass-1", "stay": "1"})
        self.assertIn("pnkey", b2.jar)
        rows = key_rows(b.get("/player.htm")[3])
        self.assertEqual(sorted(here for here, _ in rows), [False, True])
        theirs = [link for here, link in rows if not here][0]
        st, loc, _, _ = b.get(theirs)
        self.assertIn("note=forgot", loc)
        self.assertIn("pnkey", b.jar)                                   # not this browser's
        self.assertIn("That computer will sign in with the password next time.", b.go(loc)[3])
        self.assertEqual(len(key_rows(b.body)), 1)
        st, _, _, body = b2.get("/lobby.htm")
        self.assertIn("This computer was signed out. Sign in again", body)
        self.assertNotIn("pnkey", b2.jar)                                # a refused key's cookie is cleared
        # forgetting this browser's own key clears its cookie
        b4 = self.browser()
        b4.post("/login.htm", {"n": "wen", "k": "Wen-pass-1", "stay": "1"})
        b4.get("/lobby.htm")
        mine = [link for here, link in key_rows(b4.get("/player.htm")[3]) if here][0]
        b4.get(mine)
        self.assertNotIn("pnkey", b4.jar)
        self.assertIn("You are <b>wen</b>", b4.get("/lobby.htm")[3])     # and leaves it signed in
        # signing out forgets the key here and on the server
        b.get("/lobby.htm")
        st, _, _, body = b.get(b.link(r"/out\.htm\?(?!.*all=1)"))
        self.assertIn("Signed out.", body)
        self.assertNotIn("pnkey", b.jar)
        b.jar["pnkey"] = value
        st, _, _, body = b.get("/lobby.htm")
        self.assertIn("This computer was signed out", body)
        self.assertNotIn("pnkey", b.jar)
        # without the box, no key
        b3 = self.browser()
        b3.login("wen", "Wen-pass-1")
        self.assertNotIn("pnkey", b3.jar)
        # over https (a trusted proxy would say so) the cookie is Secure
        from adapters.web import set_key_cookie
        self.assertIn("; Secure", set_key_cookie({"proto": "https"}, "wen", key))
        self.assertNotIn("Secure", set_key_cookie({"proto": "http"}, "wen", key))
        for x in (b, b2, b3, b4):
            for u in x.urls:
                self.assertNotIn(key, u)
            for page_ in x.pages:
                self.assertNotIn(key, page_)
        logs = stop_and_read(self)
        self.assertNotIn(key, logs)


class PlayKeys(PlayStack):
    def test_stay_signed_in_on_play(self):
        w, h = self.signed_in("plo", "Plo-pass-word", first=(("IDENTIFY", "PROGRAM", "Firefox 132"), ("IDENTIFY", "MACHINE", "Linux")))
        r = w.req("KEY", "NEW")
        self.assertEqual(r[-1], "OK\t-")                                # the key never reaches the page
        hnd = [l.split("\t")[1] for l in r if l.startswith("HANDLE\t")]
        self.assertEqual(len(hnd), 1)
        resp, _ = self.http("POST", "/play/session", "h=" + hnd[0], {"Origin": self.origin})
        cookie = resp.getheader("Set-Cookie")
        self.assertRegex(cookie, r"^pnplaykey=plo\.[A-Za-z0-9_-]{22}; Max-Age=7776000; Path=/play/; HttpOnly; "
                                 r"SameSite=Strict\Z")
        value = re.match(r"pnplaykey=([^;]+);", cookie).group(1)
        key = value.split(".")[1]
        self.assertTrue(w.req("KEY", "LIST")[0].endswith("\there\tLinux"))
        # a new WebSocket with only the key cookie: SESSION alone signs in with it, and gives a session handle
        w2 = self.ws(cookie="pnplaykey=" + value)
        w2.recv()
        r = w2.req("SESSION")
        self.assertEqual(r[-1], "OK\tplo")
        self.assertEqual(len([l for l in r if l.startswith("HANDLE\t")]), 1)
        self.assertTrue(w2.req("LIST")[-1].startswith("OK"))
        self.assertFalse(re.search(r"\b%s\b" % re.escape(key), " ".join(r)))
        # signing out forgets it on the server; the page clears both cookies (out=1)
        self.assertTrue(w2.req("SIGNOUT")[-1].startswith("OK"))
        w3 = self.ws(cookie="pnplaykey=" + value)
        w3.recv()
        self.assertTrue(w3.req("SESSION")[-1].startswith("ERROR\tNOKEY"))
        resp, _ = self.http("POST", "/play/session", "out=1")
        cleared = [v for k, v in resp.getheaders() if k.lower() == "set-cookie"]
        self.assertTrue(any(v.startswith("pnplaykey=;") and "Max-Age=0" in v for v in cleared), cleared)
        self.assertTrue(any(v.startswith("pnplay=;") for v in cleared), cleared)
        logs = stop_and_read(self)
        self.assertNotIn(key, logs)


if __name__ == "__main__":
    unittest.main()
