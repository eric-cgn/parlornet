"""A client of the public port for tests: requests are their fields, replies are lines.

    c = await Client.connect(port)
    out = await c.req("SIGNIN", "ann")              # the reply's lines, the last one final
    out = await c.req("MOVE", "1", "@6/BOARD", "d3")

Every field is joined with TAB, as the wire does, so a test never builds a line with spaces. A reply ends at
the first line that starts with OK, ERROR, ASK or MORE as a whole field.
"""
import asyncio

FINALS = ("OK", "ERROR", "ASK", "MORE")


def is_final(line):
    return line.split("\t", 1)[0] in FINALS


class Client:
    def __init__(self, r, w):
        self.r, self.w = r, w
        self.greeting = ""

    @classmethod
    async def connect(cls, port, host="127.0.0.1"):
        r, w = await asyncio.open_connection(host, port)
        w.write(b"PARLORNET/1\r\n")       # the opening first (CR LF), then the greeting
        c = cls(r, w)
        c.greeting = await c.line()
        if not c.greeting.startswith("PARLORNET/1\t"):
            w.close()
            raise AssertionError("connected to the wrong service on port %d: %r" % (port, c.greeting))
        return c

    async def line(self, timeout=5):
        return (await asyncio.wait_for(self.r.readline(), timeout)).decode().rstrip("\r\n")

    def send(self, *fields):
        self.w.write(("\t".join(str(f) for f in fields) + "\r\n").encode())

    async def read_reply(self, timeout=5):
        out = []
        while True:
            l = await self.line(timeout)
            out.append(l)
            if is_final(l):
                return out

    async def req(self, *fields, timeout=5):
        self.send(*fields)
        return await self.read_reply(timeout)

    async def signin(self, name):
        """SIGNIN, and REGISTER when the name is new (sign-in none)."""
        out = await self.req("SIGNIN", name)
        if out[-1].startswith("ERROR\tNOPLAYER"):
            out = await self.req("REGISTER", name)
        return out

    def close(self):
        self.w.close()
