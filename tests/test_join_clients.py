"""What each player plays with, told when they sit down (docs/protocol.md, Clients and machines): the CLIENT event
right after JOIN and when a seat's program changes, the C flag of EVENTS, LIST's clients word, the join notice's
NOTICEDETAIL line, the rule that a private table's are seen only by its players and its creator, and the seats'
programs kept across a restart."""
import asyncio
import os
import shutil
import sys
import tempfile
import unittest

from rig import ROOT, Player, Rig, Writer

sys.path.insert(0, ROOT)
from parlord.core import MAXLINE, Limits, Session, client_say  # noqa: E402

GM = ("GameMaster 1.0.0 + ParlorNet 0.5", "Macintosh Plus")
APPLE = ("ParlorNet for the Apple IIe 1.1", "Apple IIe (enhanced)")


def tab(*fields):
    return "\t".join(str(f) for f in fields)


def event_lines(lines):
    """The EVENT lines of a reply (not the lines after them)."""
    return [l for l in lines if l.startswith("EVENT\t")]


def kinds(lines, kind):
    """The events of one kind in a reply, as their kind and fields joined by TAB."""
    out = []
    for l in event_lines(lines):
        f = l.split("\t")
        if len(f) > 3 and f[3] == kind:
            out.append("\t".join(f[3:]))
    return out


def board_lines(lines):
    """The lines of the newest BOARD in a reply (the lines after its EVENT line), or None when there is none."""
    body = None
    for i, l in enumerate(lines):
        f = l.split("\t")
        if f[0] == "EVENT" and len(f) == 5 and f[3] == "BOARD":
            body = lines[i + 1:i + 1 + int(f[4])]
    return body


async def never():
    """What a rig connection reads when a request waits: no other line ever comes."""
    await asyncio.Event().wait()


class RigCase(unittest.IsolatedAsyncioTestCase):
    """The core in this process (tests/rig.py), and the helpers the tests of this module and test_scores and
    test_turn_records share."""
    db = ":memory:"

    async def asyncSetUp(self):
        self.rigs = []
        self.rig = await self.start()
        self.srv = self.rig.srv

    async def start(self, db=None):
        rig = await Rig(db=db or self.db).start()
        self.rigs.append(rig)
        return rig

    async def asyncTearDown(self):
        for rig in self.rigs:
            await rig.stop()

    async def player(self, name, frontend=None, rig=None, bot=False):
        """A signed-in connection of a player, on the public port or on an extension's channel (frontend: its key
        name)."""
        rig = rig or self.rig
        p = await rig.player(name, frontend=frontend)
        p.sess.read = never
        if bot:
            rig.srv.players[name.lower()].bot = True        # as parlord/bots.py flags the bot's accounts
        return p

    def anonymous(self, rig=None, frontend=None):
        """A connection that has not signed in."""
        sess = Session(Writer(), frontend=frontend)
        sess.reader = None
        sess.read = never
        return Player(rig or self.rig, sess, None)

    async def table(self, p, *fields):
        """NEW as player p -> the new table's id."""
        out = await p.req("NEW", *fields)
        self.assertEqual(out[-1].split("\t")[0], "OK", out)
        return out[-1].split("\t")[1]

    async def board(self, p, tid, flags="M"):
        """The lines of the newest BOARD that p gets of a table, or None."""
        out = await p.ok("EVENTS", tid, "0", "kinds=BOARD", "flags=" + flags) if flags else \
            await p.ok("EVENTS", tid, "0", "kinds=BOARD")
        return board_lines(out)

    async def moves(self, p, tid):
        """The legal moves p has at a table, each a list of tokens."""
        return [l.split("\t")[1:] for l in await self.board(p, tid) if l.startswith("M\t")]


class Say(unittest.TestCase):
    def test_words(self):
        self.assertEqual(client_say(*GM), "with GameMaster 1.0.0 + ParlorNet 0.5 on a Macintosh Plus")
        self.assertEqual(client_say("Netscape Navigator 3.0", ""), "with Netscape Navigator 3.0")
        self.assertEqual(client_say("", "Apple IIe (enhanced)"), "on an Apple IIe (enhanced)")
        self.assertEqual(client_say("Firefox 128", "macOS"), "with Firefox 128 on macOS")
        self.assertEqual(client_say("Outland Gateway", "Macintosh"), "with the Outland Gateway on a Macintosh")
        self.assertEqual(client_say("", ""), "")

    def test_short(self):
        """At most Limits.client_say_len: the program whole, the machine cut at a word or left out."""
        long_prog, long_mach = "P" * 40, "Macintosh Quadra 840AV with a DayStar card"[:40]
        self.assertEqual(client_say(long_prog, long_mach), "with %s on a Macintosh" % long_prog)
        self.assertEqual(client_say(long_prog, "Y" * 40), "with " + long_prog)
        text = client_say("BobGrid 2.3", "Sun SPARCstation 20 with two CPUs and a big disk card")
        self.assertLessEqual(len(text), Limits.client_say_len)
        self.assertEqual(text, "with BobGrid 2.3 on a Sun SPARCstation 20 with two CPUs and")
        self.assertEqual(client_say("GameMaster 1.0.0 + ParlorNet 0.5 abcd", "Macintosh", most=50),
                         "with GameMaster 1.0.0 + ParlorNet 0.5 abcd", "not even 'on a Macintosh' fits")
        self.assertEqual(client_say("GameMaster 1.0.0 + ParlorNet 0.5", "Macintosh Plus", most=55),
                         "with GameMaster 1.0.0 + ParlorNet 0.5 on a Macintosh")


class Events(RigCase):
    async def said(self, p, prog, mach=""):
        await p.ok("IDENTIFY", "PROGRAM", prog)
        if mach:
            await p.ok("IDENTIFY", "MACHINE", mach)

    async def test_long_event_fits(self):
        ann = await self.player("ann")
        await self.said(ann, "Z" * 40, "Y" * 40)
        tid = await self.table(ann, "reversi", "standard")
        t = self.srv.tables[tid]
        t.id, t.seq = "99999", 999990        # a long table number and event number
        self.srv.tables["99999"] = t
        await ann.ok("JOIN", "99999")
        line = (await ann.ok("EVENTS", "99999", "999990"))[1]
        self.assertTrue(line.startswith(tab("EVENT", "99999", 999992, "CLIENT", 0, "with ZZZ")), line)
        self.assertLessEqual(len(line), MAXLINE)

    async def test_join_then_client(self):
        ann, bob = await self.player("ann"), await self.player("bob")
        await self.said(ann, *GM)
        tid = await self.table(ann, "reversi", "standard")
        await ann.ok("JOIN", tid)
        await bob.ok("WATCH", tid)
        out = event_lines(await bob.ok("EVENTS", tid, "0"))
        self.assertEqual(out[1:3], [tab("EVENT", tid, 2, "JOIN", 0, "ann"),
                                    tab("EVENT", tid, 3, "CLIENT", 0, "with GameMaster 1.0.0 + ParlorNet 0.5 on a "
                                                                      "Macintosh Plus")])
        await bob.ok("LEAVE", tid)
        await bob.ok("JOIN", tid)     # bob said nothing: nothing said for him
        out = await ann.ok("EVENTS", tid, "3")
        self.assertEqual(kinds(out, "JOIN"), [tab("JOIN", 1, "bob")])
        self.assertEqual(kinds(out, "CLIENT"), [])
        self.assertEqual(event_lines(out)[1], tab("EVENT", tid, 5, "START"), "START follows, with no CLIENT for bob")
        for l in out:
            self.assertLessEqual(len(l), MAXLINE)

    async def test_change_is_told_once(self):
        ann, bob = await self.player("ann"), await self.player("bob")
        await self.said(ann, *APPLE)
        tid = await self.table(ann, "reversi", "standard")
        await ann.ok("JOIN", tid)
        await bob.ok("JOIN", tid)
        ann2 = await self.player("ann")          # ann again, from another program
        await self.said(ann2, *GM)
        seq = self.srv.tables[tid].seq
        await ann2.ok("MOVE", tid, "d3")
        out = event_lines(await bob.ok("EVENTS", tid, str(seq)))
        self.assertEqual(out[0], tab("EVENT", tid, seq + 1, "CLIENT", 0, client_say(*GM)), "before the move")
        await bob.ok("MOVE", tid, "c3")
        seq = self.srv.tables[tid].seq
        await ann2.ok("CHAT", tid, "hello")
        await ann.ok("CHAT", tid, "again")     # this connection said Apple: told again
        out = await bob.ok("EVENTS", tid, str(seq))
        self.assertEqual(kinds(out, "CLIENT"), [tab("CLIENT", 0, client_say(*APPLE))])
        quiet = await self.player("ann")          # a connection that said nothing changes nothing
        seq = self.srv.tables[tid].seq
        await quiet.ok("MOVE", tid, *(await self.moves(quiet, tid))[0])
        self.assertEqual(kinds(await bob.ok("EVENTS", tid, str(seq)), "CLIENT"), [])
        # the turn records are as before: the move's own events only
        self.assertFalse(any("CLIENT" in l for l in await bob.ok("EVENTS", tid, "0", "kinds=TURN")))

    async def test_bots_say_nothing(self):
        ann = await self.player("ann")
        bot = await self.player("robo", bot=True)
        await self.said(bot, "ParlorNet bot")
        tid = await self.table(ann, "reversi", "standard")
        await ann.ok("JOIN", tid)
        await bot.ok("JOIN", tid)
        self.assertEqual(kinds(await ann.ok("EVENTS", tid, "0"), "CLIENT"), [])

    async def test_board_and_list(self):
        ann, bob, cy = await self.player("ann"), await self.player("bob"), await self.player("cy")
        await self.said(ann, *GM)
        await self.said(bob, "", "Amiga 500")
        tid = await self.table(ann, "reversi", "standard")
        await ann.ok("JOIN", tid)
        await cy.ok("WATCH", tid)
        lst = await cy.ok("LIST", "clients")
        i = lst.index(next(l for l in lst if l.startswith("TABLE\t%s\t" % tid)))
        self.assertEqual(lst[i + 1], tab("CLIENT", 0, client_say(*GM)))
        await bob.ok("JOIN", tid)
        view = await self.board(cy, tid, "C")
        self.assertEqual([l for l in view if l.startswith("CLIENT\t")],
                         [tab("CLIENT", 0, client_say(*GM)), tab("CLIENT", 1, "on an Amiga 500")])
        self.assertFalse([l for l in await self.board(cy, tid, "") if l.startswith("CLIENT\t")], "only with C")
        lst = await cy.ok("LIST", "clients")
        i = lst.index(next(l for l in lst if l.startswith("TABLE\t%s\t" % tid)))
        self.assertEqual(lst[i + 1:i + 3], [tab("CLIENT", 0, client_say(*GM)), tab("CLIENT", 1, "on an Amiga 500")])
        self.assertFalse(any(l.startswith("CLIENT\t") for l in await cy.ok("LIST")), "only with clients")
        self.assertEqual((await cy.req("LIST", "clients", "clients"))[-1].split("\t")[:2], ["ERROR", "SYNTAX"])

    async def test_private_table(self):
        """Seen by the players seated there and the creator; an invited player who watches sees the seat only."""
        ann, bob, cy = await self.player("ann"), await self.player("bob"), await self.player("cy")
        await self.said(bob, *APPLE)
        tid = await self.table(ann, "gridwords", "standard", "players=3", "vis=private")
        await ann.ok("JOIN", tid)
        await ann.ok("INVITE", tid, "bob")
        await bob.ok("JOIN", tid)
        await bob.ok("INVITE", tid, "cy")
        await ann.ok("LEAVE", tid)      # ann, the creator, is not seated now
        await ann.ok("WATCH", tid)
        await cy.ok("WATCH", tid)
        told = tab("CLIENT", 1, client_say(*APPLE))
        self.assertIn(told, kinds(await ann.ok("EVENTS", tid, "0"), "CLIENT"))
        out = await cy.ok("EVENTS", tid, "0")
        self.assertEqual(kinds(out, "CLIENT"), ["CLIENT\t1"], "the invited watcher: the seat, not the program")
        self.assertFalse(any("Apple" in l for l in out))
        lst = await cy.ok("LIST", "clients")
        self.assertTrue(any(l.startswith("TABLE\t%s\t" % tid) for l in lst))
        self.assertFalse(any(l.startswith("CLIENT\t") for l in lst))
        lst = await ann.ok("LIST", "clients")
        self.assertIn(told, lst)
        await cy.ok("JOIN", tid)       # seated now: cy sees it
        self.assertIn(told, kinds(await cy.ok("EVENTS", tid, "0"), "CLIENT"))

    async def test_board_of_a_private_table(self):
        """The C flag gives the programs to the players seated at a private table and to nobody else."""
        ann, bob, cy = await self.player("ann"), await self.player("bob"), await self.player("cy")
        await self.said(ann, *GM)
        tid = await self.table(ann, "reversi", "standard", "vis=private")
        await ann.ok("JOIN", tid)
        await ann.ok("INVITE", tid, "bob")
        await ann.ok("INVITE", tid, "cy")
        await cy.ok("WATCH", tid)         # the invitations end when the game starts
        await bob.ok("JOIN", tid)
        told = tab("CLIENT", 0, client_say(*GM))
        self.assertIn(told, await self.board(ann, tid, "C"))
        self.assertIn(told, await self.board(bob, tid, "C"))
        self.assertNotIn("CLIENT", " ".join(await self.board(cy, tid, "C")))

    async def test_join_notice(self):
        ann, bob = await self.player("ann", frontend="play"), await self.player("bob")
        await ann.ok("PREFS", "SET", "notify", "join Tok12345")
        await self.said(bob, *GM)
        tid = await self.table(ann, "reversi", "standard")
        await ann.ok("JOIN", tid)
        n = int((await ann.req("NOTICES"))[-1].split("\t")[1])
        await bob.ok("JOIN", tid)
        out = await ann.ok("NOTICES", str(n))
        self.assertEqual(out[0], tab("NOTICE", n + 1, "join", tid, "ann", "Tok12345", "bob", "reversi/1"))
        self.assertEqual(out[1], tab("NOTICEDETAIL", "CLIENT", client_say(*GM)))


class Deleted(RigCase):
    async def test_deleting_an_account_forgets_its_programs(self):
        ann, bob = await self.player("ann"), await self.player("bob")
        await ann.ok("IDENTIFY", "PROGRAM", GM[0])
        tid = await self.table(ann, "reversi", "standard")
        await ann.ok("JOIN", tid)
        await bob.ok("JOIN", tid)
        await self.srv.delete_player(self.srv.players["ann"])
        out = await bob.ok("EVENTS", tid, "0")
        self.assertIn(tab("EVENT", tid, 3, "CLIENT", 0), out)
        self.assertFalse(any(GM[0] in l for l in out))
        self.assertFalse(any(l.startswith("CLIENT\t") for l in await self.board(bob, tid, "C")))
        rows = self.srv.store.db.execute("SELECT text FROM events WHERE table_id=?", (tid,)).fetchall()
        self.assertFalse(any(GM[0] in r[0] for r in rows))


class Restart(RigCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.db = os.path.join(self.dir, "p.db")

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    async def test_kept(self):
        ann, bob = await self.player("ann"), await self.player("bob")
        await ann.ok("IDENTIFY", "PROGRAM", GM[0])
        tid = await self.table(ann, "reversi", "standard")
        await ann.ok("JOIN", tid)
        rig2 = await self.start(self.db)
        cy = await self.player("cy", rig=rig2)
        await cy.ok("WATCH", tid)
        self.assertIn(tab("CLIENT", 0, "with " + GM[0]), await cy.ok("LIST", "clients"))
        await (await self.player("bob", rig=rig2)).ok("JOIN", tid)       # the game starts
        self.assertIn(tab("CLIENT", 0, "with " + GM[0]), await self.board(cy, tid, "C"))


if __name__ == "__main__":
    unittest.main()
