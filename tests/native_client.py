"""A blocking client of the public port for the tests of the extensions, which play next to a player of an
extension and look at the core's own view.

    n = Native(core_port, "dan", password)          # signs in; the password is not needed under sign-in none
    out = n.req("MOVE", tid, "@0/BOARD", "3")       # the reply's lines, the last one final
    pw = password_for(core_port, "dan")             # makes the account with a password, as the web would

A request is its fields, joined with TAB as the wire does. A reply ends at the first line whose first field is
OK, ERROR, ASK or MORE.
"""
import socket

FINALS = ("OK", "ERROR", "ASK", "MORE")


class Native:
    def __init__(self, port, name=None, password=None):
        self.s = socket.create_connection(("127.0.0.1", port), timeout=10)
        self.s.sendall(b"PARLORNET/1\r\n")       # the opening first, then the greeting
        self.f = self.s.makefile("rb")
        self.greeting = self.f.readline().decode().rstrip("\r\n")
        if name is not None:
            self.signin(name, password)

    def signin(self, name, password=None):
        fields = ["SIGNIN", name] + (["password=" + password] if password else [])
        r = self.req(*fields)[-1]
        if r.startswith("ERROR\tNOPLAYER"):         # sign-in none: a new name signs up
            r = self.req("REGISTER", name)[-1]
        assert r.startswith("OK"), r

    def req(self, *fields):
        self.s.sendall(("\t".join(str(f) for f in fields) + "\r\n").encode())
        out = []
        while True:
            l = self.f.readline().decode().rstrip("\r\n")
            out.append(l)
            if l.split("\t", 1)[0] in FINALS:
                return out

    def close(self):
        self.s.close()


def password_for(port, name):
    """A new account with a password over the public port, as the web would make it. Returns the password."""
    n = Native(port)
    pw = name + "-Pass-word"
    r = n.req("REGISTER", name)
    assert r[-1].startswith("ASK\tpassword"), r
    r = n.req("ANSWER", "password", pw)
    assert r[-1].startswith("ASK\tconfirm"), r
    assert n.req("ANSWER", "confirm", pw)[-1] == "OK\t-"
    n.close()
    return pw
