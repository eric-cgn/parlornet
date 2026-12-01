"""The fast set's end-to-end smoke test (tests/speed.py): the core with password sign-in, as a process. A
player signs up and signs in over the native protocol, opens a Reversi table on the 4 by 4 board and plays
to the end, against a second player (Smoke) and against the bot (SmokeBot). The slow tests play every game
through every extension."""
import os
import socket
import subprocess
import time
import unittest

import procs
from test_core import ROOT, free_port, make_keys, stack_args

WAIT = 30
PASSWORD = "Smoke-test-9"


class Conn:
    """A native-protocol connection."""

    def __init__(self, port):
        self.s = socket.create_connection(("127.0.0.1", port), timeout=WAIT)
        self.s.sendall(b"PARLORNET/1\r\n")       # the opening first, then the greeting
        self.f = self.s.makefile("rb")
        self.greeting = self.f.readline().decode("latin-1").rstrip("\r\n")

    def req(self, *fields):
        self.s.sendall("\t".join(str(f) for f in fields).encode() + b"\r\n")
        out = []
        while True:
            l = self.f.readline().decode("latin-1").rstrip("\r\n")
            if not l:
                raise EOFError("connection closed after %r" % (fields,))
            out.append(l)
            if l.split("\t")[0] in ("OK", "ERROR", "ASK", "MORE"):
                return out

    def close(self):
        for x in (self.f, self.s):
            try:
                x.close()
            except OSError:
                pass


def until(pred, what, timeout=WAIT, step=0.05):
    end = time.time() + timeout
    while True:
        r = pred()
        if r:
            return r
        if time.time() > end:
            raise AssertionError("timed out waiting for %s" % what)
        time.sleep(step)


def board(lines):
    """The body of the newest BOARD in a reply, or None."""
    body = None
    for i, l in enumerate(lines):
        f = l.split("\t")
        if f[0] == "EVENT" and len(f) == 5 and f[3] == "BOARD":
            body = lines[i + 1:i + 1 + int(f[4])]
    return body


def ended(lines):
    return [l for l in lines if l.startswith("EVENT\t") and l.split("\t")[3] == "END"]


def sign_up(core, name):
    """A new player on the password core: SIGNIN is refused, REGISTER asks for a password and its
    confirmation. Then the same player signs in again with the password. -> the signed-in connection."""
    a = Conn(core)
    assert a.greeting.startswith("PARLORNET/1\t"), a.greeting
    assert "AUTH=password" in a.greeting.split("\t"), a.greeting
    assert a.req("SIGNIN", name)[-1].startswith("ERROR\tNOPLAYER")
    assert a.req("REGISTER", name)[-1] == "ASK\tpassword\tChoose a password\tsecret\tcred\tnew"
    assert a.req("ANSWER", "password", PASSWORD)[-1] == "ASK\tconfirm\tType it again\tsecret\tcred\tnew"
    assert a.req("ANSWER", "confirm", PASSWORD)[-1] == "OK\t-"
    a.close()
    c = Conn(core)                                  # signs in again with the password chosen
    assert c.req("SIGNIN", name)[-1] == "ASK\tpassword\tPassword\tsecret\tcred"
    assert c.req("ANSWER", "password", PASSWORD)[-1] == "OK\t-"
    return c


class Stack(unittest.TestCase):
    bot = False

    @classmethod
    def setUpClass(cls):
        cls.core, cls.fe = free_port(), free_port()
        cls.keys = make_keys("bot")
        cls.procs = procs.owned(cls)
        cls.spawn(*stack_args(cls.core, cls.fe, cls.keys), "--auth", "password")
        if cls.bot:
            cls.spawn("bot", "--core", "127.0.0.1:%d" % cls.fe, "--key", os.path.join(cls.keys, "bot.key"),
                      "--think", "0,0", "--pace", "0", "--poll", "0.2")

    @classmethod
    def spawn(cls, *args):
        p = procs.spawn(*args, stderr=subprocess.STDOUT)    # after its first line: listening, or signed in
        cls.procs.append(p)
        return p

    @classmethod
    def tearDownClass(cls):
        procs.stop_all(cls.procs)


class Smoke(Stack):
    def test_sign_up_sign_in_and_a_game_with_a_second_player(self):
        a, b = sign_up(self.core, "smoky"), sign_up(self.core, "sparky")
        try:
            final = a.req("NEW", "reversi", "standard", "size=4", "turn=1h")[-1]
            self.assertTrue(final.startswith("OK\t"), final)
            tid = final.split("\t")[1]
            self.assertEqual(a.req("JOIN", tid, "0")[-1], "OK\t0")
            self.assertEqual(b.req("JOIN", tid)[-1], "OK\t1")
            for _ in range(40):                         # a 4 by 4 board has 12 moves at most
                done = False
                for c in (a, b):
                    out = c.req("EVENTS", tid, "0", "kinds=BOARD,END", "flags=M")
                    if ended(out):
                        done = True
                        break
                    moves = [l.split("\t")[1:] for l in (board(out) or []) if l.split("\t")[0] == "M"]
                    if moves:
                        self.assertEqual(c.req("MOVE", tid, *moves[0])[-1].split("\t")[0], "OK")
                        break
                if done:
                    break
            end = ended(a.req("EVENTS", tid, "0", "kinds=END"))
            self.assertRegex(" ".join(end[0].split("\t")[3:]), r"^END (win [01] \d+-\d+|draw \d+-\d+)")
        finally:
            a.close()
            b.close()


class SmokeBot(Stack):
    """The same against the bot, which waits for the stage that moves it to the new protocol."""
    bot = True

    def test_a_game_against_the_bot(self):
        c = sign_up(self.core, "smoky")
        try:
            final = c.req("NEW", "reversi", "standard", "size=4", "turn=1h")[-1]
            self.assertTrue(final.startswith("OK\t"), final)
            tid = final.split("\t")[1]
            self.assertEqual(c.req("JOIN", tid, "0")[-1], "OK\t0")
            self.assertEqual(c.req("INVITE", tid, "bot")[-1], "OK")
            until(lambda: any(l.startswith("TABLE\t%s\t" % tid) and "\tplaying\tsmoky,bot\t" in l.lower()
                              for l in c.req("LIST")), "the bot to sit down")

            def my_turn_or_over():
                out = c.req("EVENTS", tid, "0", "kinds=BOARD,END", "flags=M")
                moves = [l.split("\t")[1:] for l in (board(out) or []) if l.split("\t")[0] == "M"]
                return moves or ended(out)

            for _ in range(40):                         # a 4 by 4 board has 12 moves at most
                got = until(my_turn_or_over, "a move or the end")
                if isinstance(got[0], str):
                    break
                r = c.req("MOVE", tid, *got[0])
                self.assertEqual(r[-1].split("\t")[0], "OK", r)
            end = until(lambda: ended(c.req("EVENTS", tid, "0", "kinds=END")), "the end")
            self.assertRegex(" ".join(end[0].split("\t")[3:]), r"^END (win [01] \d+-\d+|draw \d+-\d+)")
        finally:
            c.close()


if __name__ == "__main__":
    unittest.main()
