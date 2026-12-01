"""A key or a password is never logged, never in a reply that is not meant to hold it, and never stored as it
was typed (docs/design/table-events.md, signing in with one request).

The flows sign in with a password, with a key, with a key the core refuses, and with a wrong password, and send
requests that the core refuses. After each run nothing the core printed, no reply and no row of its database
holds the text of a key or a password. The one reply that gives a new key to its owner, the answer to KEY NEW,
is the only place the key may be seen.

    cd tests && python3 -m unittest -q test_secrets
"""
import asyncio
import contextlib
import io
import os
import shutil
import sqlite3
import sys
import tempfile
import unittest
from unittest import mock

import procs
from procs import free_port
from rig import Rig, Writer
from wireclient import Client

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from parlord import core  # noqa: E402

TAB = "\t"
PASSWORD = "Pw=7 secret-Word!"          # holds an = and a space, as a password may
WRONG_PASSWORD = "Wrong-Pass-99?"
BAD_KEYS = ("abcdefghijklmnopqrstuv", "ZZZZZZZZZZZZZZZZZZZZZZ")      # the right form, and no key of anyone
TOO_LONG = "x" * 40
UNKNOWN_OPTION_VALUE = "UnknownOptionValue77"
BAD_FORM_KEY = "ab!cdef"


def code(out):
    f = out[-1].split(TAB)
    return f[1] if f[0] == "ERROR" and len(f) > 1 else f[0]


def dump(path):
    """Every table of the SQLite file as one text: each row, each value, blobs as text and as hex."""
    parts = []
    db = sqlite3.connect(path)
    try:
        for (name,) in db.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall():
            parts.append("table %s" % name)
            for row in db.execute('SELECT * FROM "%s"' % name):
                for v in row:
                    parts.append(v.decode("latin-1") + " " + v.hex() if isinstance(v, bytes) else str(v))
    finally:
        db.close()
    return "\n".join(parts)


def whole_files(path):
    """The bytes of the database file and of the files beside it (a journal or a write-ahead log), as latin-1 text."""
    out = []
    for suffix in ("", "-wal", "-journal", "-shm"):
        if os.path.exists(path + suffix):
            with open(path + suffix, "rb") as f:
                out.append(f.read().decode("latin-1"))
    return "\n".join(out)


class Conn:
    """One connection that takes requests as their fields, over the core in this process."""

    def __init__(self, rig, frontend=None):
        self.rig = rig
        self.sess = core.Session(Writer(), frontend=frontend)
        self.sess.reader = None
        self.replies = []

    async def req(self, *fields):
        out = await self.rig.srv.dispatch(self.sess, TAB.join(fields))
        self.replies.append(out)
        return out


class SocketConn:
    """One connection to a parlord that runs in another process."""

    def __init__(self, client):
        self.client = client

    @classmethod
    async def open(cls, port):
        return cls(await Client.connect(port))

    async def req(self, *fields):
        return await self.client.req(*fields)

    def close(self):
        self.client.close()


class Run:
    """The sign-ins of one run. open() gives a new connection, and every reply goes in replies, except the one
    that gave out the new key."""

    def __init__(self, test, open_):
        self.test, self.open, self.replies = test, open_, []
        self.key = None

    async def req(self, conn, *fields):
        out = await conn.req(*fields)
        self.replies.append((fields[0], out))
        return out

    async def everything(self):
        t = self.test
        a = await self.open()
        out = await self.req(a, "REGISTER", "ann")
        t.assertEqual(code(out), "ASK")
        t.assertEqual(code(await self.req(a, "ANSWER", "password", PASSWORD)), "ASK")
        t.assertEqual(code(await self.req(a, "ANSWER", "confirm", PASSWORD)), "OK")
        new_key = await a.req("KEY", "NEW", "lab")          # the one reply that holds a key
        t.assertEqual(code(new_key), "OK")
        self.key = new_key[-1].split(TAB)[1]
        t.assertRegex(self.key, r"^[A-Za-z0-9_-]{22}$")
        t.assertEqual(code(await self.req(a, "KEY", "LIST")), "OK")
        for line in (await self.req(a, "KEY", "LIST")):
            t.assertNotIn(self.key, line)

        out = await self.req(await self.open(), "SIGNIN", "ann", "password=" + PASSWORD)
        t.assertEqual(code(out), "OK")
        out = await self.req(await self.open(), "SIGNIN", "ann", "key=" + self.key)
        t.assertEqual(code(out), "OK")
        # A wrong answer counts against the name: two are free, so each run of them ends with a good sign-in.
        out = await self.req(await self.open(), "SIGNIN", "ann", "key=" + BAD_KEYS[0])
        t.assertEqual(code(out), "NOKEY")
        out = await self.req(await self.open(), "SIGNIN", "ann", "key=" + BAD_KEYS[1], "password=" + PASSWORD)
        t.assertEqual(code(out), "OK")                      # the refused key, then the password
        out = await self.req(await self.open(), "SIGNIN", "ann", "key=" + self.key, "password=" + WRONG_PASSWORD)
        t.assertEqual(code(out), "OK")                      # the key is enough
        out = await self.req(await self.open(), "SIGNIN", "ann", "password=" + WRONG_PASSWORD)
        t.assertEqual(code(out), "WRONG")
        out = await self.req(await self.open(), "SIGNIN", "ann", "password=" + TOO_LONG)
        t.assertEqual(code(out), "SYNTAX")
        out = await self.req(await self.open(), "SIGNIN", "ann", "key=" + BAD_FORM_KEY)
        t.assertEqual(code(out), "SYNTAX")
        out = await self.req(await self.open(), "SIGNIN", "ann", "key=" + self.key, "bogus=" + UNKNOWN_OPTION_VALUE)
        t.assertEqual(code(out), "BADOPT")
        out = await self.req(await self.open(), "SIGNIN", "ann", "password=" + PASSWORD, "password=" + WRONG_PASSWORD)
        t.assertEqual(code(out), "SYNTAX")                  # an option that comes twice
        out = await self.req(await self.open(), "REGISTER", "zed", "password=" + WRONG_PASSWORD)
        t.assertEqual(code(out), "BADOPT")                  # a new account takes no password in its request
        out = await self.req(await self.open(), "REGISTER", "zed", "key=" + BAD_KEYS[1])
        t.assertEqual(code(out), "BADOPT")
        b = await self.open()
        t.assertEqual(code(await self.req(b, "SIGNIN", "ann")), "ASK")
        t.assertEqual(code(await self.req(b, "ANSWER", "password", WRONG_PASSWORD)), "WRONG")
        t.assertEqual(code(await self.req(await self.open(), "SIGNIN", "ann", "password=" + PASSWORD)), "OK")
        c = await self.open()
        t.assertEqual(code(await self.req(c, "SIGNIN", "ann")), "ASK")
        t.assertEqual(code(await self.req(c, "ANSWER", "password", TOO_LONG)), "WRONG")
        t.assertEqual(code(await self.req(await self.open(), "SIGNIN", "ann", "password=" + PASSWORD)), "OK")
        d = await self.open()
        t.assertEqual(code(await self.req(d, "SIGNIN", "ann", "password=" + PASSWORD)), "OK")
        t.assertEqual(code(await self.req(d, "KEY", "DELETE", "all")), "OK")
        out = await self.req(await self.open(), "SIGNIN", "ann", "key=" + self.key)
        t.assertEqual(code(out), "NOKEY")                   # the key is gone

    @property
    def secrets(self):
        return {"password": PASSWORD, "wrong password": WRONG_PASSWORD, "long password": TOO_LONG,
                "key": self.key, "refused key": BAD_KEYS[0], "other refused key": BAD_KEYS[1],
                "key of a bad form": BAD_FORM_KEY, "value of an unknown option": UNKNOWN_OPTION_VALUE,
                "password part": "secret-Word", "password start": "Pw=7"}

    def check_replies(self):
        text = "\n".join(l for _, out in self.replies for l in out)
        for what, secret in self.secrets.items():
            self.test.assertNotIn(secret, text, "a reply holds the " + what)

    def check_text(self, where, text):
        for what, secret in self.secrets.items():
            self.test.assertNotIn(secret, text, "%s holds the %s" % (where, what))


class InProcess(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.dir = tempfile.mkdtemp(prefix="pnsecret")
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.db = os.path.join(self.dir, "parlor.db")

    async def test_nothing_is_logged_replied_or_stored(self):
        rig = await Rig(auth="password", db=self.db).start()

        async def open_():
            return Conn(rig)
        run = Run(self, open_)
        err = io.StringIO()
        with contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()) as out:
            await run.everything()
        await rig.stop()
        run.check_replies()
        run.check_text("the core's error output", err.getvalue())
        run.check_text("the core's output", out.getvalue())
        run.check_text("the database (every table)", dump(self.db))
        run.check_text("the database file", whole_files(self.db))

    async def test_the_session_id_of_an_extension_is_not_stored_as_it_was_given(self):
        rig = await Rig(auth="password", db=self.db).start()
        conn = Conn(rig)
        await conn.req("REGISTER", "ann")
        await conn.req("ANSWER", "password", PASSWORD)
        await conn.req("ANSWER", "confirm", PASSWORD)
        ext = Conn(rig, frontend="web")
        out = await ext.req("SIGNIN", "ann", "password=" + PASSWORD)
        self.assertEqual(code(out), "OK")
        sid = out[-1].split(TAB)[1]
        self.assertRegex(sid, r"^[A-Za-z0-9_-]{22}$")
        await rig.stop()
        self.assertNotIn(sid, dump(self.db))
        self.assertNotIn(sid, whole_files(self.db))
        self.assertNotIn(PASSWORD, whole_files(self.db))

    async def test_a_password_is_stored_only_as_a_hash(self):
        rig = await Rig(auth="password", db=self.db).start()
        conn = Conn(rig)
        await conn.req("REGISTER", "ann")
        await conn.req("ANSWER", "password", PASSWORD)
        await conn.req("ANSWER", "confirm", PASSWORD)
        await rig.stop()
        db = sqlite3.connect(self.db)
        try:
            row = db.execute("SELECT * FROM players WHERE name='ann'").fetchone()
        finally:
            db.close()
        stored = [v for v in row if isinstance(v, str) and v.startswith("scrypt$")]
        self.assertEqual(len(stored), 1, row)
        self.assertNotIn("secret-Word", "".join(str(v) for v in row))


class InternalError(unittest.IsolatedAsyncioTestCase):
    """serve_conn answers a request that raises with ERROR INTERNAL and prints the request's name and the type
    of the exception, and nothing else: an exception's text may hold the line that was sent."""

    async def serve(self, lines, patch, frontend=None):
        rig = await Rig(auth="password").start()
        self.addAsyncCleanup(rig.stop)
        reader = asyncio.StreamReader()
        for line in lines:
            reader.feed_data(line.encode("ascii") + b"\r\n")
        reader.feed_eof()
        writer = Writer()
        sess = core.Session(writer, frontend=frontend)
        err = io.StringIO()
        with contextlib.redirect_stderr(err), patch(rig):
            await asyncio.wait_for(rig.srv.serve_conn(reader, writer, sess), 10)
        return err.getvalue(), writer.data.decode("ascii").split("\r\n")

    async def test_a_request_with_a_password_that_raises(self):
        line = TAB.join(("SIGNIN", "ann", "password=" + PASSWORD))
        boom = lambda rig: mock.patch.object(  # noqa: E731
            rig.srv.accounts, "begin", side_effect=ValueError("the line was " + line.replace(TAB, " ")))
        err, sent = await self.serve([line], boom)
        self.assertEqual(err, "internal error on SIGN: ValueError\n")
        self.assertIn("ERROR\tINTERNAL", sent)
        for secret in (PASSWORD, "secret-Word", "ann"):
            self.assertNotIn(secret, err)
            self.assertNotIn(secret, "".join(sent))

    async def test_a_request_with_a_key_that_raises(self):
        line = TAB.join(("SIGNIN", "ann", "key=" + BAD_KEYS[0]))
        boom = lambda rig: mock.patch.object(  # noqa: E731
            rig.srv.accounts, "begin", side_effect=KeyError(BAD_KEYS[0]))
        err, sent = await self.serve([line], boom)
        self.assertEqual(err, "internal error on SIGN: KeyError\n")
        self.assertNotIn(BAD_KEYS[0], err + "".join(sent))

    async def test_the_answer_to_a_password_question_that_raises(self):
        lines = [TAB.join(("SIGNIN", "ann")), TAB.join(("ANSWER", "password", PASSWORD))]

        def boom(rig):
            return mock.patch.object(rig.srv.accounts, "answer", side_effect=RuntimeError(PASSWORD))
        err, sent = await self.serve(["REGISTER\tann", lines[1]], boom)
        self.assertEqual(err, "internal error on ANSW: RuntimeError\n")
        self.assertNotIn(PASSWORD, err + "".join(sent))

    async def test_any_request_that_raises_names_the_request_and_the_exception_type_only(self):
        def boom(rig):
            return mock.patch.object(rig.srv, "dispatch", side_effect=ZeroDivisionError("SECRET " + PASSWORD))
        for verb in ("SIGNIN", "REGISTER", "ANSWER", "KEY", "PASSWORD", "MOVE", "CHAT", "EVENTS", "FROB", "get"):
            err, sent = await self.serve([TAB.join((verb, "ann", "password=" + PASSWORD))], boom)
            self.assertEqual(err, "internal error on %s: ZeroDivisionError\n" % verb.upper()[:4], verb)
            self.assertIn("ERROR\tINTERNAL", sent)
            self.assertNotIn("SECRET", err + "".join(sent))

    async def test_the_same_on_the_extension_channel(self):
        def boom(rig):
            return mock.patch.object(rig.srv.accounts, "begin", side_effect=OSError(PASSWORD))
        err, sent = await self.serve([TAB.join(("SIGNIN", "ann", "password=" + PASSWORD))], boom, frontend="web")
        self.assertEqual(err, "internal error on SIGN: OSError\n")
        self.assertNotIn(PASSWORD, err + "".join(sent))

    async def test_the_connection_goes_on_after_an_internal_error(self):
        calls = []

        def boom(rig):
            real = rig.srv.accounts.begin

            async def begin(*a, **k):
                calls.append(1)
                if len(calls) == 1:
                    raise ValueError("x")
                return await real(*a, **k)
            return mock.patch.object(rig.srv.accounts, "begin", begin)
        err, sent = await self.serve(["SIGNIN\tann", "REGISTER\tann"], boom)
        self.assertEqual(err, "internal error on SIGN: ValueError\n")
        self.assertIn("ERROR\tINTERNAL", sent)
        self.assertTrue(any(l.startswith("ASK\t") for l in sent), sent)


class RealProcess(unittest.IsolatedAsyncioTestCase):
    """The same run against parlord as a process: what it prints, what it sends and what it keeps on disk."""

    async def asyncSetUp(self):
        self.dir = tempfile.mkdtemp(prefix="pnsecret")
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.db = os.path.join(self.dir, "parlor.db")

    async def test_nothing_is_logged_replied_or_stored(self):
        port = free_port()
        out, err = [], []
        proc = procs.spawn("parlord", "--port", port, "--db", self.db, "--auth", "password", "--frontend-port", 0,
                           "--rate", "1000", "--burst", "1000", out=out, err=err)
        try:
            conns = []

            async def open_():
                c = await SocketConn.open(port)
                conns.append(c)
                return c
            run = Run(self, open_)
            await run.everything()
            for c in conns:
                c.close()
            await asyncio.sleep(0.3)
        finally:
            procs.stop(proc)
        run.check_replies()
        run.check_text("the core's error output", "\n".join(err))
        run.check_text("the core's output", "\n".join(out) + proc.first)
        run.check_text("the database (every table)", dump(self.db))
        run.check_text("the database file", whole_files(self.db))


if __name__ == "__main__":
    unittest.main()
