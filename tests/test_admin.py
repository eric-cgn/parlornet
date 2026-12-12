"""The admin interface (parlord/admin.py) and the admin adapter's blue-screen
menus (adapters/admin.py): python3 -m unittest discover -s tests"""
import asyncio
import contextlib
import io
import json
import os
import re
import subprocess
import sys
import time
import unittest

import procs
from test_core import ROOT, free_port, make_keys
from wireclient import Client as CoreClient
from test_adapters import Client

sys.path.insert(0, ROOT)
from adapters import admin as A  # noqa: E402
from adapters import catalog  # noqa: E402
from parlord import admin as PA  # noqa: E402
from parlord import auth, wire  # noqa: E402
from parlord.core import Server, Session  # noqa: E402
from speed import slow  # noqa: E402


class FakeWriter:
    def __init__(self, peer):
        self.peer, self.data, self.closed = peer, b"", False

    def get_extra_info(self, key):
        return self.peer if key == "peername" else None

    def write(self, b):
        self.data += b

    async def drain(self):
        pass

    def close(self):
        self.closed = True


class Base(unittest.IsolatedAsyncioTestCase):
    method = "password"

    async def asyncSetUp(self):
        self.srv = Server(os.path.join(ROOT, "plugins"), "test", ":memory:", self.method)
        await self.srv.load_plugins()
        self.adm = PA.Admin(self.srv)
        self.conn = PA.AdminConn()

    async def asyncTearDown(self):
        for p in self.srv.plugins.values():
            p.stop()
            if p.proc:
                await p.proc.wait()

    async def req(self, op, conn=None, **kw):
        kw["op"] = op
        return await self.adm.dispatch(conn or self.conn, kw)

    async def admin(self):
        """Sign in with the setup password and set the permanent one."""
        r = await self.req("login", password=self.adm.setup)
        self.assertEqual(r, {"ok": True, "setup": True})
        self.assertTrue((await self.req("set_password", password="correct horse"))["ok"])

    @staticmethod
    def send(srv, sess, *fields):
        """One request of a connection, written as its fields -> the lines of the reply."""
        return srv.dispatch(sess, wire.join(*fields))

    async def player_with(self, srv, name, password):
        sess = Session(FakeWriter(("127.0.0.1", 1)))
        r = await self.send(srv, sess, "SIGNIN", name)
        if r[-1].startswith("ASK\tpassword"):
            r = await self.send(srv, sess, "ANSWER", "password", password)
        self.assertTrue(r[-1].startswith("OK"), r)
        srv.sessions.add(sess)
        return sess

    def unlock(self):
        for adm in (self.adm, getattr(self, "adm2", None)):  # as if the wait were over (the count stays)
            if adm is not None:
                adm.fails = {k: (f, m, 0.0) for k, (f, m, _) in adm.fails.items()}

    async def player(self, name):
        """A connection signed in as name (with the password name-Pass-word, chosen at the first sign-in)."""
        sess = Session(FakeWriter(("127.0.0.1", 1)))
        pw = name + "-Pass-word"
        r = await self.send(self.srv, sess, "SIGNIN", name)
        if r[-1].startswith("ERROR\tNOPLAYER"):               # sign up
            r = await self.send(self.srv, sess, "REGISTER", name)
        if r[-1].startswith(wire.join("ASK", "password", "Choose a password")):
            await self.send(self.srv, sess, "ANSWER", "password", pw)
            r = await self.send(self.srv, sess, "ANSWER", "confirm", pw)
        elif r[-1].startswith("ASK\tpassword"):
            r = await self.send(self.srv, sess, "ANSWER", "password", pw)
        self.assertTrue(r[-1].startswith("OK"), r)
        self.srv.sessions.add(sess)
        return sess


class Passwords(Base):
    async def test_no_key_no_admin_socket(self):
        """Without a keyring (and without an admin-role key in the TLS
        handshake) the admin socket answers nothing at all, loopback or not."""
        for peer in (("203.0.113.5", 4000), ("127.0.0.1", 4000), None):
            w = FakeWriter(peer)
            w.transport = type("T", (), {"abort": lambda self: None})()
            r = asyncio.StreamReader()
            r.feed_data(b'{"op": "hello"}\n')
            r.feed_eof()
            await self.adm.handle(r, w)
            self.assertEqual(w.data, b"")

    async def test_first_launch_and_lockouts(self):
        self.assertRegex(self.adm.setup, r"^[a-z2-9]{4}-[a-z2-9]{4}-[a-z2-9]{4}$")
        self.assertIn(self.adm.setup, PA.banner(self.adm.setup))
        self.assertIn("telnet <host> 6510", PA.banner(self.adm.setup))
        self.assertFalse((await self.req("get"))["ok"])                    # not signed in
        for n in (1, 2):                                                    # two tries before any wait
            r = await self.req("login", password="guess")
            self.assertEqual((r["ok"], r["wait"]), (False, 0))
        r = await self.req("login", password="guess")
        self.assertEqual((r["ok"], r["wait"]), (False, 60))
        r = await self.req("login", password=self.adm.setup)              # right, but locked
        self.assertFalse(r["ok"])
        self.assertIn("Too many wrong passwords", r["error"])
        self.unlock()
        r = await self.req("login", password="guess again")
        self.assertEqual(r["wait"], auth.lock_secs(4))
        self.unlock()
        self.assertEqual(await self.req("login", password=self.adm.setup.upper()), {"ok": True, "setup": True})
        self.assertEqual(self.adm.fails, {})                                # a right one clears the count
        r = await self.req("get")
        self.assertEqual(r["error"], "set the permanent admin password first")
        self.assertFalse((await self.req("set_password", password="short"))["ok"])
        self.assertTrue((await self.req("set_password", password="correct horse"))["ok"])
        self.assertTrue((await self.req("get"))["ok"])
        stored = self.srv.store.get("admin:pw")
        self.assertTrue(stored.startswith("scrypt$") and "correct horse" not in stored)
        # after a restart: no setup password, the permanent one works, the old setup one does not
        adm2 = self.adm2 = PA.Admin(self.srv)
        self.assertIsNone(adm2.setup)
        self.assertTrue(adm2.configured())
        c = PA.AdminConn()
        self.assertFalse((await adm2.dispatch(c, {"op": "login", "password": self.adm.setup}))["ok"])
        self.unlock()
        self.assertTrue((await adm2.dispatch(c, {"op": "login", "password": "correct horse"}))["ok"])
        # wrong passwords follow the player schedule, for the address they come from only
        far = {"op": "login", "source": "203.0.113.9"}
        for n in (1, 2, 3, 4, 5):
            self.unlock()
            r = await adm2.dispatch(PA.AdminConn(), dict(far, password="nope"))
            self.assertEqual(r["wait"], auth.lock_secs(n))
        r = await adm2.dispatch(PA.AdminConn(), dict(far, password="correct horse"))
        self.assertFalse(r["ok"])
        self.assertGreater(r["wait"], 800)
        r = await adm2.dispatch(PA.AdminConn(), {"op": "login", "password": "correct horse", "source": "127.0.0.1"})
        self.assertTrue(r["ok"])                       # the operator, from elsewhere, is not kept out
        # the maintenance command clears it, and the next start makes a new setup password
        db = os.path.join(os.environ.get("TMPDIR", "/tmp"), "parlord-admin-test-%d.db" % os.getpid())
        try:
            from parlord.store import Store
            st = Store(db)
            st.set("admin:pw", PA.hash_password("x" * 8))
            st.db.close()
            subprocess.run([sys.executable, "-m", "parlord.admin", "--db", db, "--reset-password"], cwd=ROOT,
                           check=True, capture_output=True)
            self.assertIsNone(Store(db).get("admin:pw"))
        finally:
            for suffix in ("", "-wal", "-shm"):
                if os.path.exists(db + suffix):
                    os.remove(db + suffix)

    def test_hash(self):
        h = PA.hash_password("secret pw")
        self.assertTrue(PA.check_password("secret pw", h))
        self.assertFalse(PA.check_password("secret pX", h))
        self.assertNotEqual(h, PA.hash_password("secret pw"))       # salted
        self.assertFalse(PA.check_password("x", "garbage"))


class Requests(Base):
    async def test_settings_take_effect(self):
        await self.admin()
        srv = self.srv
        # sign-in method, live
        r = await self.req("set", key="auth.signin", value="none")
        self.assertTrue(r["ok"])
        self.assertEqual(r["note"], "Sign-up is now none, which sign-in none needs.")
        self.assertEqual(srv.auth.name, "none+none")
        self.assertEqual(srv.auth.greeting(), ["AUTH=none", "SIGNUP=none"])
        self.assertFalse((await self.req("set", key="auth.signin", value="ldap"))["ok"])
        r = await self.req("set", key="auth.signup", value="email")
        self.assertFalse(r["ok"])
        self.assertIn("cannot work", r["error"])
        g = await self.req("get")
        self.assertEqual((g["effective"]["auth.signin"], g["effective"]["auth.signup"]), ("none", "none"))
        # name and message of the day
        self.assertFalse((await self.req("set", key="server.name", value="two words"))["ok"])
        self.assertTrue((await self.req("set", key="server.name", value="club.parlor"))["ok"])
        self.assertEqual(srv.name, "club.parlor")
        motd = "Welcome to the club.\n\nTables close at midnight."
        self.assertTrue((await self.req("set", key="server.motd", value=motd))["ok"])
        sess = await self.player("ann")
        out = await self.send(srv, sess, "GET", "motd")
        self.assertEqual(out, ["TEXT\tWelcome to the club.", "TEXT", "TEXT\tTables close at midnight.", "OK"])
        self.assertFalse((await self.req("set", key="server.motd", value="x" * (32 * 1024 + 1)))["ok"])
        self.assertTrue((await self.req("set", key="server.motd", value="\n".join("x" * 60)))["ok"])   # no line cap
        # games offered
        gam = await self.send(srv, sess, "GAMES")
        self.assertTrue(any(l.startswith("GAME\treversi/1\tstandard") for l in gam))
        self.assertTrue((await self.req("set", key="games.off", value="reversi/1:standard"))["ok"])
        gam = await self.send(srv, sess, "GAMES")
        self.assertFalse(any(l.startswith("GAME\treversi") for l in gam))
        self.assertTrue(any(l.startswith("GAME\tbackgammon/1\tstandard") for l in gam))
        self.assertEqual((await self.send(srv, sess, "NEW", "reversi", "standard"))[0][:12], "ERROR\tNOGAME")
        self.assertTrue((await self.send(srv, sess, "NEW", "backgammon", "standard"))[0].startswith("OK"))
        self.assertTrue((await self.req("set", key="games.off", value=""))["ok"])
        # default time per turn
        self.assertTrue((await self.req("set", key="server.turn_default", value="15m"))["ok"])
        tid = (await self.send(srv, sess, "NEW", "reversi", "standard"))[0].split("\t")[1]
        self.assertEqual(srv.tables[tid].turn_secs, 900)
        self.assertFalse((await self.req("set", key="server.turn_default", value="5s"))["ok"])
        # get shows them, never the SMTP password
        self.assertTrue((await self.req("set", key="email.smtp_password", value="hunter2"))["ok"])
        self.assertFalse((await self.req("set", key="email.from", value="not an address"))["ok"])
        self.assertTrue((await self.req("set", key="email.from", value="Club <noreply@club.example>"))["ok"])
        self.assertFalse((await self.req("set", key="email.limit.per_day", value="500"))["ok"])
        self.assertTrue((await self.req("set", key="email.limit.per_day", value="100"))["ok"])
        self.assertFalse((await self.req("set", key="admin:pw", value="x"))["ok"])
        g = await self.req("get")
        self.assertEqual(g["settings"]["email.smtp_password"], "set")
        self.assertNotIn("hunter2", json.dumps(g))
        self.assertEqual(g["effective"]["server.turn_default"], "900")
        self.assertEqual(g["limits"]["per_day"][0], 100)
        self.assertEqual(sorted(x["key"] for x in g["games"]), sorted(srv.plugins))     # every game installed
        self.assertTrue({"backgammon/1", "reversi/1"} <= set(srv.plugins))
        # stored: a new Server on the same database keeps them
        self.assertEqual(srv.store.settings()["server.name"], "club.parlor")

    async def test_accounts_and_tables(self):
        await self.admin()
        srv = self.srv
        ann, bob = await self.player("ann"), await self.player("bob")
        r = await self.req("accounts")
        self.assertEqual([a["name"] for a in r["accounts"]], ["ann", "bob"])
        self.assertTrue(r["accounts"][0]["online"])
        self.assertEqual([a["name"] for a in (await self.req("accounts", q="BO"))["accounts"]], ["bob"])
        # suspend signs the player out and refuses sign-in
        self.assertTrue((await self.req("suspend", name="bob"))["ok"])
        self.assertTrue(bob.closing and bob.writer.closed)
        r = await self.send(srv, Session(None), "SIGNIN", "bob")
        self.assertEqual(r, ["ERROR\tSUSPENDED\tthis name is suspended"])
        self.assertTrue((await self.req("unsuspend", name="bob"))["ok"])
        self.assertFalse(srv.player("bob").suspended)
        self.assertFalse((await self.req("suspend", name="nobody"))["ok"])
        # reset under password: a temporary password for the operator; every session of ann ends
        srv.player("ann").fails, srv.player("ann").locked_until = 3, time.time() + 900
        r = await self.req("reset", name="ann")
        self.assertTrue(r["ok"])
        self.assertTrue(r["code"] in r["text"], "the text gives the temporary password")
        self.assertEqual(srv.player("ann").locked_until, 0)
        self.assertTrue(ann.closing)
        ann = Session(FakeWriter(("127.0.0.1", 1)))
        await self.send(srv, ann, "SIGNIN", "ann")
        self.assertEqual((await self.send(srv, ann, "ANSWER", "password", "ann-Pass-word"))[-1],
                         "ERROR\tWRONG\tWrong password. Try again.")
        srv.player("ann").locked_until = 0
        await self.send(srv, ann, "SIGNIN", "ann")
        self.assertTrue((await self.send(srv, ann, "ANSWER", "password", r["code"]))[-1].startswith(
            wire.join("ASK", "password", "New password")))
        await self.send(srv, ann, "ANSWER", "password", "Ann-new-word")
        self.assertEqual((await self.send(srv, ann, "ANSWER", "confirm", "Ann-new-word"))[-1], "OK\t-")
        srv.sessions.add(ann)
        # tables: a running game ends as abandoned; an open table goes
        tid = (await self.send(srv, ann, "NEW", "reversi", "standard"))[0].split("\t")[1]
        bob2 = await self.player("bob")
        await self.send(srv, ann, "JOIN", tid)
        await self.send(srv, bob2, "JOIN", tid)
        open_tid = (await self.send(srv, bob2, "NEW", "reversi", "standard"))[0].split("\t")[1]
        t = await self.req("tables")
        self.assertEqual([(x["id"], x["status"]) for x in t["tables"]], [(tid, "playing"), (open_tid, "open")])
        self.assertEqual(t["tables"][0]["seats"], ["ann", "bob"])
        self.assertTrue((await self.req("end_table", id=tid))["ok"])
        self.assertEqual(srv.tables[tid].status, "done")
        self.assertEqual([e[1] for e in srv.tables[tid].events[-2:]], ["END\tabandoned", "BOARD"])
        self.assertTrue((await self.req("end_table", id=open_tid))["ok"])
        self.assertNotIn(open_tid, srv.tables)
        self.assertFalse((await self.req("end_table", id="999"))["ok"])
        # delete: gone, and a connection closing later does not bring it back
        self.assertTrue((await self.req("delete", name="bob"))["ok"])
        self.assertIsNone(srv.player("bob"))
        srv.save_player(bob2.player)
        self.assertNotIn("bob", [r[0] for r in srv.store.load_players()])
        # status
        s = await self.req("status")
        self.assertEqual((s["players"], s["tables"]["done"], s["auth"]), (1, 1, "password+password"))
        self.assertIn("reversi/1:standard", s["games"])
        self.assertIn("uptime", s)

    async def test_terms_page_notice(self):
        """The Server and Status screens' data say whether the site lacks a terms and privacy page, until the
        core has one (--terms)."""
        await self.admin()
        self.assertTrue(self.srv.terms_page_missing())
        self.assertTrue((await self.req("get"))["terms_missing"])
        self.assertTrue((await self.req("status"))["terms_missing"])
        self.srv.default_terms = "<title>Terms and privacy</title>\n<p>The terms.</p>\n"
        self.assertFalse(self.srv.terms_page_missing())
        self.assertFalse((await self.req("get"))["terms_missing"])
        self.assertFalse((await self.req("status"))["terms_missing"])

    async def test_with_invitations_and_games_table(self):
        """The admin work together with invitations, private tables and GAMES before sign-in."""
        await self.admin()
        srv = self.srv
        ann = await self.player("ann")
        await self.player("bob")
        # GAMES before sign-in follows games.off too
        anon = Session(FakeWriter(("127.0.0.1", 2)))
        self.assertTrue((await self.req("set", key="games.off", value="backgammon/1"))["ok"])
        gam = await self.send(srv, anon, "GAMES")          # not signed in
        self.assertFalse(any(l.startswith("GAME\tbackgammon") for l in gam))
        self.assertTrue(any(l.startswith("GAME\treversi/1\tstandard") for l in gam))
        self.assertTrue((await self.req("set", key="games.off", value=""))["ok"])
        # a private table with an invitation and a held seat; the admin list shows both
        tid = (await self.send(srv, ann, "NEW", "reversi", "standard", "vis=private"))[0].split("\t")[1]
        await self.send(srv, ann, "JOIN", tid, "0")
        self.assertEqual(await self.send(srv, ann, "INVITE", tid, "bob", "1"), ["OK"])
        t = next(x for x in (await self.req("tables"))["tables"] if x["id"] == tid)
        self.assertEqual((t["vis"], t["owner"], t["invited"]), ("private", "ann", ["bob"]))
        # deleting the invited player withdraws the invitation and frees the seat
        self.assertTrue((await self.req("delete", name="bob"))["ok"])
        self.assertEqual(srv.tables[tid].invites, {})
        self.assertEqual(srv.tables[tid].events[-1][1], "UNINVITE\t1\tunknown\twithdrawn")   # not bob's name
        self.assertEqual(srv.store.load_invites(tid), {})


class TelnetText(unittest.TestCase):
    """The telnet text for the operator's end and for invitations."""

    def test_the_operator_end_and_invitations(self):
        from adapters.telnet import describe_event
        self.assertEqual(describe_event(["END", "abandoned"], ["ann", "bob"]), "The operator ended this game")
        self.assertEqual(describe_event(["INVITE", "1", "bob"], ["ann", "-"]), "bob is invited")
        self.assertEqual(describe_event(["UNINVITE", "-", "bob"], ["ann", "-"]), "bob is no longer invited")
        self.assertEqual(describe_event(["UNINVITE", "-", "bob", "declined"], ["ann", "-"]), "bob declined the invitation")

    async def test_email_controls(self):
        await self.admin()
        srv = self.srv
        r = await self.req("test_email", to="op@example.org")
        self.assertEqual(r, {"ok": True, "transport": "log"})
        self.assertEqual((await self.req("email"))["email"]["minute"], 1)
        self.assertFalse((await self.req("test_email", to="not-an-address"))["ok"])
        self.assertTrue((await self.req("pause_email"))["ok"])
        self.assertTrue((await self.req("email"))["email"]["paused"])
        self.assertTrue((await self.req("set", key="auth.signup", value="email"))["ok"])
        self.assertEqual(srv.auth.name, "password+email")
        s = Session(None)
        self.assertEqual((await self.send(srv, s, "SIGNIN", "cat"))[-1][:12], "ERROR\tNOPLAY")
        self.assertEqual((await self.send(srv, s, "REGISTER", "cat"))[-1][:9], "ASK\temail")
        r = await self.send(srv, s, "ANSWER", "email", "cat@example.org")
        self.assertEqual(r[0][:12], "ERROR\tPAUSED")
        self.assertTrue((await self.req("resume_email"))["ok"])
        self.assertFalse((await self.req("email"))["email"]["paused"])
        # bounces hold new addresses; resuming lets them through again
        for i in range(4):          # addresses parlord mailed (another sender's bounces do not count)
            srv.store.email_sent("x%d@example.org" % i, "x%d" % i, True)
            srv.store.block_email("x%d@example.org" % i, "bounced")
        srv.store.db.execute("UPDATE email_log SET at = at - 3601")     # mailed an hour ago (out of the minute's cap)
        self.assertTrue(srv.new_signups_held())
        self.assertTrue((await self.req("email"))["email"]["new_held"])
        await self.req("resume_email")
        self.assertFalse(srv.new_signups_held())
        # a sign-up: a pending account the accounts list shows with the time it has left
        s = Session(None)
        await self.send(srv, s, "REGISTER", "dan")
        r = await self.send(srv, s, "ANSWER", "email", "dan@example.org")
        self.assertEqual(r[-1], wire.join("ASK", "password", "Password from the email", "secret"))
        a = (await self.req("accounts", q="dan"))["accounts"][0]
        self.assertTrue(86000 < a["pending"] <= 86400, a["pending"])
        self.assertEqual((a["email"], a["verified"]), ("dan@example.org", False))
        temp = re.search(r"Password:\s+(\S+)", srv.auth.mailer.last["body"]).group(1)
        await self.send(srv, s, "ANSWER", "password", temp)
        await self.send(srv, s, "ANSWER", "password", "Dan-own-word")
        r = await self.send(srv, s, "ANSWER", "confirm", "Dan-own-word")
        self.assertTrue(r[-1].startswith("OK"), r)
        a = (await self.req("accounts", q="dan"))["accounts"][0]
        self.assertEqual((a["pending"], a["verified"]), (0, True))
        f = Session(None, frontend="web")                                  # a session elsewhere
        f.pending = None
        await self.send(srv, f, "SIGNIN", "dan")
        r = await self.send(srv, f, "ANSWER", "password", "Dan-own-word")
        self.assertTrue(r[-1].startswith("OK"), r)
        # reset: a temporary password for the operator to give; the old one stops working
        r = await self.req("reset", name="dan")
        self.assertTrue(r["ok"], r)
        self.assertTrue(r["code"] in r["text"], "the text gives the temporary password")
        self.assertEqual(await self.send(srv, f, "LIST"), ["ERROR\tSIGNEDOUT\tyour session has ended. Sign in again."])
        self.assertEqual(srv.store.db.execute("SELECT COUNT(*) FROM sessions").fetchone()[0], 0)
        g = Session(None)
        await self.send(srv, g, "SIGNIN", "dan")
        self.assertTrue((await self.send(srv, g, "ANSWER", "password", "Dan-own-word"))[-1].startswith("ERROR\tWRONG"))


class DeleteNotice(Base):
    """Deleting an account and, when the admin chose it, telling its address (docs/accounts.md, Admin panel)."""

    async def with_address(self, name="bob", addr="bob@example.org"):
        await self.admin()
        await self.player(name)
        self.srv.player(name).email = addr
        self.sent = []
        mailer = self.srv.auth.mailer
        real = mailer.send

        def send(to, subject, body):
            self.sent.append((to, subject, body))
            return real(to, subject, body)
        mailer.send = send
        return mailer

    async def delete(self, **kw):
        """The delete request and what the server wrote to its log."""
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            r = await self.req("delete", name="bob", **kw)
        return r, err.getvalue()

    async def test_no_flag_sends_nothing(self):
        await self.with_address()
        await self.player("cat")
        self.srv.player("cat").email = "cat@example.org"
        r, log = await self.delete()                                   # no notify: off
        self.assertEqual((r["ok"], r["mail"]), (True, "none"))
        self.assertEqual(log, "admin: an admin deleted the account bob; no email was sent\n")
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            r = await self.req("delete", name="cat", notify=False)
        self.assertEqual((r["ok"], r["mail"]), (True, "none"))
        self.assertEqual(self.sent, [])
        self.assertEqual(self.srv.store.email_count(0, kind="deleted")[0], 0)

    async def test_yes_sends_one_mail_with_the_fixed_text(self):
        await self.with_address()
        r, log = await self.delete(notify=True)
        self.assertEqual((r["ok"], r["mail"]), (True, "sent"))
        self.assertNotIn("mail_error", r)
        self.assertIsNone(self.srv.player("bob"))
        self.assertEqual(self.sent, [(
            "bob@example.org", "ParlorNet: your account was deleted",
            "The account bob on the ParlorNet server test was deleted. Its profile, scores and game record "
            "were deleted as well.\n\nIf you did not expect this, contact the operator of the parlor.\n")])
        # its own kind: the sign-up and recovery budgets stay as they were
        st = self.srv.store
        self.assertEqual(st.email_count(0, kind="deleted")[0], 1)
        self.assertEqual(st.email_count(0, kind=("signup", "recovery", "recovery-own"))[0], 0)
        self.assertEqual(st.email_count(0, addr="bob@example.org", kind="deleted")[0], 1)

    async def test_the_mail_gives_the_terms_page_when_there_is_one(self):
        await self.with_address()
        self.srv.settings["web.public_url"] = "https://games.example.org"
        self.srv.default_terms = "<title>Terms and privacy</title>\n<p>The terms.</p>\n"
        await self.delete(notify=True)
        body = self.sent[0][2]
        self.assertIn("The terms and privacy page of the parlor is at https://games.example.org/terms.htm.", body)
        for word in ("password", "key", "secret"):
            self.assertNotIn(word, body.lower())

    async def test_the_log_says_so_and_never_gives_the_address(self):
        await self.with_address()
        r, log = await self.delete(notify=True)
        self.assertEqual(log, "admin: an admin deleted the account bob; an email was sent\n")
        self.assertNotIn("example.org", log)

    async def test_an_account_without_an_address_gets_no_mail(self):
        await self.with_address(addr="")
        r, log = await self.delete(notify=True)
        self.assertEqual((r["ok"], r["mail"]), (True, "none"))
        self.assertEqual(self.sent, [])
        self.assertIn("the account has no address", log)

    async def test_a_failed_mail_leaves_the_account_deleted(self):
        mailer = await self.with_address()

        def fail(to, subject, body):
            mailer.error = "the relay is down"
            return False
        mailer.send = fail
        r, log = await self.delete(notify=True)
        self.assertEqual((r["ok"], r["mail"], r["mail_error"]), (True, "failed", "the relay is down"))
        self.assertIsNone(self.srv.player("bob"))
        self.assertNotIn("bob", [x[0] for x in self.srv.store.load_players()])
        self.assertEqual(log, "admin: an admin deleted the account bob; an email was asked for but could not be "
                              "sent\n")

    async def test_a_blocked_address_is_not_mailed(self):
        await self.with_address()
        self.srv.store.block_email("bob@example.org", "bounced")
        r, _ = await self.delete(notify=True)
        self.assertEqual((r["ok"], r["mail"]), (True, "failed"))
        self.assertEqual(self.sent, [])
        self.assertIsNone(self.srv.player("bob"))

    async def test_notify_must_be_true_or_false(self):
        await self.with_address()
        r, _ = await self.delete(notify="yes")
        self.assertFalse(r["ok"])
        self.assertIsNotNone(self.srv.player("bob"))
        self.assertEqual(self.sent, [])

    async def test_the_menu_asks_only_when_there_is_an_address(self):
        """After the confirmation the Accounts screen asks "Email NAME to say the account was deleted?", with No
        as the default, only for an account with an address; its answer is the request's notify."""
        await self.with_address()
        await self.player("dot")                          # no address
        outer = self

        class Core:
            async def req(self, op, **kw):
                outer.asked.append((op, kw))
                return await outer.adm.dispatch(outer.conn, dict(kw, op=op))

        class UI:
            backtitle = ""

            async def menu(self, title, text, items, sel=0):
                return "Delete"

            async def yesno(self, title, text, default_yes=False):
                outer.questions.append((text, default_yes))
                return outer.answers.pop(0)

            async def msgbox(self, title, text, *a):
                outer.shown.append(text)
                return 0

        async def run(name, answers):
            self.asked, self.questions, self.shown, self.answers = [], [], [], answers
            await A.Admin(UI(), Core()).account(next(a for a in (await self.req("accounts"))["accounts"]
                                                     if a["name"] == name))
        await run("dot", [True, False])                    # the confirmation, then no copy of the evidence
        self.assertEqual(len(self.questions), 2)
        self.assertTrue(self.questions[1][0].startswith("Before deleting dot, save a copy of the reports about dot"))
        self.assertTrue(self.questions[1][1])               # the copy is offered with Yes as the answer to start
        self.assertEqual(self.asked[-1], ("delete", {"name": "dot", "notify": False}))
        self.assertEqual(self.asked[0][0], "get")
        self.assertEqual(self.shown[-1], "dot is deleted. The name is unknown in saved tables, events and chat lines. "
                         "No report names dot.")
        await run("bob", [True, False, False])             # confirm, no copy of the evidence, then No
        self.assertEqual(self.questions[2], ("Email bob to say the account was deleted?", False))
        self.assertEqual(self.asked[-1], ("delete", {"name": "bob", "notify": False}))
        self.assertEqual(self.sent, [])
        await self.player("bob")
        self.srv.player("bob").email = "bob@example.org"
        await run("bob", [True, False, True])              # confirm, no copy, then Yes
        self.assertEqual(self.asked[-1], ("delete", {"name": "bob", "notify": True}))
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(self.shown[-1], "bob is deleted. The name is unknown in saved tables, events and chat lines. "
                         "The email was sent. No report names bob.")
        mailer = self.srv.auth.mailer
        await self.player("bob")
        self.srv.player("bob").email = "bob@example.org"

        def fail(to, subject, body):
            mailer.error = "the relay is down"
            return False
        mailer.send = fail
        await run("bob", [True, False, True])
        self.assertEqual(self.shown[-1], "bob is deleted, but the email could not be sent: the relay is down. The name is "
                         "unknown in saved tables, events and chat lines. No report names bob.")
        await self.player("bob")
        await run("bob", [False])                          # not confirmed: no second question, no request
        self.assertEqual(len(self.questions), 1)
        self.assertNotIn("delete", [op for op, _ in self.asked])
        self.assertIsNotNone(self.srv.player("bob"))


class Catalog(unittest.TestCase):
    def test_catalog(self):
        self.assertEqual(catalog.parse("admin, WEB,bogus"), ["web", "admin"])
        self.assertIn("telnet", catalog.default_enabled())
        self.assertNotIn("nosuch", catalog.default_enabled())
        self.assertEqual(dict((n, p) for n, _, p, _ in catalog.ADAPTERS)["admin"], 6510)


class Widgets(unittest.TestCase):
    def test_keys(self):
        io = A.AdminIO(None, None)
        io._feed(b"\tx\x1b[Z\x1b[3~\x1b[A\r\n")
        self.assertEqual(io.keys, ["TAB", "x", "BTAB", "DEL", "UP", "ENTER"])


@slow
class LiveTUI(unittest.TestCase):
    """parlord with its admin socket and the admin adapter as processes,
    driven over a raw socket with key bytes."""

    def setUp(self):
        self.core, self.adm, self.tui = free_port(), free_port(), free_port()
        self.keys = make_keys("admin", role="admin")
        running = procs.owned(self)
        self.p = procs.spawn("parlord", "--port", self.core, "--admin-port", self.adm, "--admin-telnet", self.tui,
                             "--keys", self.keys, "--frontend-port", "0", stderr=subprocess.DEVNULL,
                             drain_output=False)
        running.append(self.p)
        out = self.p.first.encode()
        while out.count(b"=" * 72) < 2:
            line = self.p.stdout.readline()
            self.assertTrue(line, out)
            out += line
        procs.drain(self.p)
        self.banner = out.decode()
        self.setup = re.search(r"setup password:\s+(\S+)", self.banner).group(1)
        self.a = procs.spawn("adapters.admin", "--port", self.tui, "--core-admin", "127.0.0.1:%d" % self.adm,
                             "--key", os.path.join(self.keys, "admin.key"), stderr=subprocess.DEVNULL)
        running.append(self.a)

    def greeting(self):
        async def get():
            c = await CoreClient.connect(self.core)
            c.w.close()
            return c.greeting.split("\t")
        return asyncio.run(get())

    def test_admin_socket_needs_an_admin_key(self):
        from parlord import frontends
        frontends.write_key(self.keys, "web", "frontend")

        async def go():
            c = await A.AdminCore.connect("127.0.0.1", self.adm, os.path.join(self.keys, "admin.key"))
            self.assertEqual(c.w.get_extra_info("ssl_object").version(), "TLSv1.3")
            r = await c.req("hello")
            c.close()
            self.assertTrue(r["ok"])
            with self.assertRaises(A.CoreGone):          # a frontend key is not an admin key
                await A.AdminCore.connect("127.0.0.1", self.adm, os.path.join(self.keys, "web.key"))
            r, w = await asyncio.open_connection("127.0.0.1", self.adm)     # plain text: nothing
            w.write(b'{"op": "hello"}\n')
            await w.drain()
            self.assertEqual(await asyncio.wait_for(r.read(100), 12), b"")
            w.close()
        asyncio.run(go())

    def sign_in_by_keys(self, c):
        c.until("Choice [")
        c.send("\r\n")
        c.until("one-time setup password", screen=True)
        c.send(self.setup + "\r")
        c.until("Choose the permanent admin password", screen=True)
        c.send("tablesforall\r")
        c.until("Type it again", screen=True)
        c.send("tablesforall\r")
        c.until("The admin password is set", screen=True)
        c.send("\r")
        return c.until("Main menu", screen=True)

    def test_the_alerts_screen(self):
        c = Client(self.tui)
        try:
            self.assertIn("Alerts", self.sign_in_by_keys(c))
            c.send("\x1b[B" * 8 + "\r")                         # Alerts
            screen = c.until("send a test alert now", screen=True)
            self.assertIn("(nobody, so no alerts go out)", screen)
            self.assertIn("11 of 16 events are mailed when they happen", screen)
            self.assertIn("5 of 16 events wait for the summary", screen)
            self.assertIn("24 mails a day, 0 sent in the last 24 hours", screen)
            c.send("\x1b[B" * 6 + "\r")                        # Test alert: nobody to send to
            c.until("Set the addresses in Send to first.", screen=True)
            c.send("\r")
            c.send("\x1b[A" * 6 + "\r")                        # Send to
            c.until("The addresses that get the alerts", screen=True)
            c.send("ops@example.org\r")
            c.until("ops@example.org", screen=True)
            c.send("\x1b[B\r")                                 # At once: a checklist of the events
            c.until("signup.limit", screen=True)
            c.send("\x1b")
            c.send("\x1b[B" * 2 + "\r")                        # Summary hour
            c.until("The hour of the day, in UTC", screen=True)
            c.send("\x7f\x7f" + "25\r")
            c.until("an hour from 0 to 23", screen=True)         # refused with the reason
            c.send("\r")
            c.send("\x1b[B" * 3 + "\r")                        # Test alert: the log transport, to the log
            c.until("to the container log", screen=True)
            c.send("\r")
            self.assertEqual(c.vt.errors, [])
        finally:
            c.close()

    def test_the_analytics_screen(self):
        c = Client(self.tui)
        try:
            self.assertIn("Analytics", self.sign_in_by_keys(c))
            c.send("\x1b[B" * 10 + "\r")                        # Analytics
            screen = c.until("clear the built-in database now", screen=True)
            self.assertIn("on", screen)
            self.assertIn("7 days", screen)
            self.assertIn("Extension: no report from the analytics", screen)
            self.assertIn("0 dropped, 0 errors, 0 refused", screen)
            c.send("\x1b[B" * 1 + "\r")                        # Keep
            c.until("How many days the built-in provider keeps events", screen=True)
            c.send("\x7f\x7f" + "99\r")
            c.until("a whole number of days from 1 to 90", screen=True)        # refused with the reason
            c.send("\r")
            c.send("\x1b[B" * 5 + "\r")                        # Clear: asks first
            c.until("Delete every event the built-in provider has kept?", screen=True)
            c.send("\x1b")
            self.assertEqual(c.vt.errors, [])
        finally:
            c.close()

    def test_setup_by_keys(self):
        self.assertIn("ParlorNet is not set up yet", self.banner)
        self.assertIn("telnet <host> %d" % self.tui, self.banner)
        c = Client(self.tui)
        try:
            c.until("Choice [")
            c.send("\r\n")                                  # pc: CP437, the default
            c.until("one-time setup password", screen=True)
            c.send("wrong-pass-word\r")
            c.until("Wrong password. Try again.", screen=True)    # the first: no wait yet
            c.send("\r")
        finally:
            c.close()
        # the sign-in is now locked for a minute: start again with a fresh core (its database is in memory)
        self.tearDown()
        self.setUp()
        c = Client(self.tui)
        try:
            c.until("Choice [")
            c.send("\r\n")
            c.until("one-time setup password", screen=True)
            c.send(self.setup + "\r")
            c.until("Choose the permanent admin password", screen=True)
            c.send("tablesforall\r")
            c.until("Type it again", screen=True)
            c.send("tablesforall\r")
            c.until("The admin password is set", screen=True)
            c.send("\r")
            screen = c.until("Main menu", screen=True)
            for item in ("Server", "Sign-in", "Games", "Adapters", "Accounts", "Tables", "Status", "Exit"):
                self.assertIn(item, screen)
            self.assertIn("┌", screen)
            self.assertIn("<Select>", screen)
            c.send("\r")                                    # Server
            screen = c.until("Turn time", screen=True)
            self.assertIn("No terms or privacy page is set up. This server keeps", screen)
            c.send("\r")                                    # Name
            c.until("Server name", screen=True)
            c.send("\x7f" * 12 + "festival.lan\r")
            c.until("festival.lan", screen=True)
            self.assertEqual(self.greeting()[:4], ["PARLORNET/1", "festival.lan", "AUTH=password", "SIGNUP=password"])
            c.send("\x1b[B\r")                              # Message
            c.until("Message of the day", screen=True)
            c.send("Welcome to the festival.\rTables by the stage.\t\r")
            c.gone("Message of the day")
            c.send("\x1b")                                  # back to the main menu
            c.until("Main menu", screen=True)
            c.send("\x1b[B\r")                              # Sign-in
            c.until("How players prove", screen=True)
            c.send("\r")                                    # Method
            c.until("Sign-in method", screen=True)
            c.send("\x1b[A\r")                              # password -> none
            c.until("Sign-up is now none, which sign-in none needs.", screen=True)
            c.send("\r")
            c.until("Sign-in        none", screen=True)
            self.assertIn("AUTH=none", self.greeting())
            c.send("\x1b")
            c.until("Main menu", screen=True)
            c.send("\x1b[B\r")                              # Games: what is offered, and the limits
            screen = c.until("20 games a player plays at once", screen=True)
            self.assertIn("2 open tables a player is waiting at, per game", screen)
            self.assertIn("400 tables on the server", screen)
            c.send("\x1b[B\r")                              # Active games
            c.until("The most games one player may be playing at once", screen=True)
            c.send("\x7f" * 4 + "25\r")
            c.until("25 games a player plays at once", screen=True)
            c.send("\x1b")
            c.until("Main menu", screen=True)
            c.send("\x1b[F\r")                              # Exit
            c.until("Signed out")
            self.assertEqual(c.vt.errors, [])
        finally:
            c.close()

        async def motd():
            cl = await CoreClient.connect(self.core)
            r = await cl.req("GET", "motd")
            cl.w.close()
            return r
        self.assertEqual(asyncio.run(motd()), ["TEXT\tWelcome to the festival.", "TEXT\tTables by the stage.", "OK"])
        # the permanent password from now on, in the ASCII character set
        c = Client(self.tui, "ascii")
        try:
            c.until("Choice [")
            c.send("3\r\n")
            c.until("Admin password for festival.lan", screen=True)
            c.send("tablesforall\r")
            screen = c.until("Main menu", screen=True)
            self.assertIn("+----", screen)
            self.assertNotIn("┌", screen)
            c.send("\x1b[F" + "\x1b[A" * 5 + "\r")        # Status
            screen = c.until("Up for", screen=True)
            self.assertIn("festival.lan (sign-in: none, sign-up: none)", screen)
            self.assertIn("Notice        No terms or privacy page is set up. This server", screen)   # no web: no page
            self.assertIn("call details.", screen)
            c.send("\x1b[B\x1b[B\x1b[B")                     # the lines past the box scroll into view
            screen = c.until("0 addresses in cooldown (one email in 7 days)", screen=True)
            self.assertIn("Sign-ups      0 of 60 pending (each deleted after 24 hours)", screen)
            c.send("s")                                     # Sign-ups: clear address cooldowns
            c.until("Clearing lets", screen=True)
            c.send("\x1b[B\r")                              # All addresses: asked first
            c.until("Clear the sign-up cooldown of every address (0 now)?", screen=True)
            c.send("y")
            c.until("Cleared 0 addresses.", screen=True)
            c.send("\r")
            c.until("Up for", screen=True)
            c.send("s")
            c.until("Clearing lets", screen=True)
            c.send("\r")                                    # One address: typed, hashed, not kept
            c.until("is not stored", screen=True)
            c.send("someone@example.org\r")
            c.until("That address was not in its cooldown.", screen=True)
        finally:
            c.close()


if __name__ == "__main__":
    unittest.main()
