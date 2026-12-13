"""What a client says it is (IDENTIFY), the turns recorded with it (TURN events, FEED), players' profiles (PROFILE),
and the rule that a private table's programs and machines are seen only by its players (docs/protocol.md)."""
import os
import sys
import unittest
from unittest import mock

from rig import ROOT
from test_join_clients import RigCase, tab

sys.path.insert(0, ROOT)
from parlord.core import Limits, MAXLINE, clean_claim  # noqa: E402

APPLE = ("ParlorNet for the Apple IIe 1.1", "Apple IIe (enhanced)")
OUTLAND = ("Outland Gateway", "Macintosh")
STAMP = r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ"


def codes(lines):
    return lines[-1].split("\t")[:2]


def turns(lines):
    """The TURN events of a reply with the lines after each: [(the EVENT line's fields, [lines])], and nothing
    for the placeholders."""
    out = []
    i = 0
    while i < len(lines):
        f = lines[i].split("\t")
        if f[0] == "EVENT" and len(f) > 4 and f[3] == "TURN":
            n = int(f[7])
            out.append((f, lines[i + 1:i + 1 + n]))
            i += n
        i += 1
    return out


class Claims(RigCase):
    async def test_identify_before_and_after_sign_in(self):
        sess = await self.player("ann")
        fresh = self.anonymous()
        self.assertEqual(await fresh.req("IDENTIFY", "PROGRAM", APPLE[0]), ["OK"])
        self.assertEqual(await fresh.req("IDENTIFY", "MACHINE", APPLE[1]), ["OK"])
        both = [tab("IDENTIFY", "PROGRAM", APPLE[0]), tab("IDENTIFY", "MACHINE", APPLE[1]), "OK"]
        self.assertEqual(await fresh.req("IDENTIFY"), both)
        self.assertEqual((await fresh.req("SIGNIN", "bea"))[-1].split("\t")[:2], ["ERROR", "NOPLAYER"])
        await fresh.ok("REGISTER", "bea")
        self.assertEqual(await fresh.req("IDENTIFY"), both)
        self.assertEqual(await sess.req("IDENTIFY"), ["OK"], "optional: nothing said, nothing listed")
        self.assertEqual(await sess.req("IDENTIFY", "MACHINE", "Macintosh SE/30"), ["OK"])
        self.assertEqual(await sess.req("IDENTIFY", "MACHINE"), ["OK"], "nothing after the word forgets it")
        self.assertEqual(await sess.req("IDENTIFY"), ["OK"])
        self.assertEqual(codes(await sess.req("IDENTIFY", "ROM", "x")), ["ERROR", "SYNTAX"])

    async def test_cleaning_and_limits(self):
        self.assertEqual(clean_claim("  Mac\tPlus \x07 "), "Mac Plus")
        self.assertEqual(clean_claim("caf\u00e9 au lait"), "caf au lait")
        self.assertEqual(clean_claim("x" * 50), "x" * Limits.claim_len)
        self.assertEqual(clean_claim(("a " * 30)), ("a " * 20).strip())
        self.assertEqual(clean_claim("\x01\x02"), "")
        sess = await self.player("ann")
        await sess.req("IDENTIFY", "PROGRAM", "Z" * 70)
        await sess.req("IDENTIFY", "MACHINE", "  Power   Macintosh  ")
        self.assertEqual(await sess.req("IDENTIFY"),
                         [tab("IDENTIFY", "PROGRAM", "Z" * 40), tab("IDENTIFY", "MACHINE", "Power Macintosh"), "OK"])
        await sess.req("IDENTIFY", "PROGRAM", "   ")
        self.assertEqual(await sess.req("IDENTIFY"), [tab("IDENTIFY", "MACHINE", "Power Macintosh"), "OK"])


class Turns(RigCase):
    async def seated(self, a, b, vis="public", watcher=None):
        """A table of a and b, started. watcher: another player, who watches before the game starts (at a private
        table, the invitations end with it)."""
        tid = await self.table(a, "reversi", "standard", "vis=" + vis)
        await a.ok("JOIN", tid)
        if vis == "private":
            await a.ok("INVITE", tid, b.name)
            if watcher:
                await a.ok("INVITE", tid, watcher.name)
        if watcher:
            await watcher.ok("WATCH", tid)
        await b.ok("JOIN", tid)
        return tid

    async def test_each_turn_with_its_program_and_machine(self):
        ann, bob = await self.player("ann"), await self.player("bob")
        await ann.ok("IDENTIFY", "PROGRAM", APPLE[0])
        await ann.ok("IDENTIFY", "MACHINE", APPLE[1])
        tid = await self.seated(ann, bob)
        await ann.ok("MOVE", tid, "d3")
        await bob.ok("MOVE", tid, "c3")
        out = await bob.req("EVENTS", tid, "0", "kinds=TURN")
        t = turns(out)
        self.assertEqual(len(t), 2)
        self.assertRegex(tab(*t[0][0]), r"^EVENT\t%s\t\d+\tTURN\t0\tann\t%s\t3$" % (tid, STAMP))
        self.assertEqual(t[0][1], [tab("MOVE", "played d3, turning 1"), tab("PROG", APPLE[0]), tab("MACH", APPLE[1])])
        self.assertRegex(tab(*t[1][0]), r"^EVENT\t%s\t\d+\tTURN\t1\tbob\t%s\t1$" % (tid, STAMP))
        self.assertEqual(t[1][1], [tab("MOVE", "played c3, turning 1")], "bob said nothing: no PROG or MACH")
        self.assertEqual(out[-1], tab("OK", self.srv.tables[tid].seq))
        first = int(t[0][0][2])
        self.assertEqual(len(turns(await ann.ok("EVENTS", tid, str(first), "kinds=TURN"))), 1, "after an event number")
        # every event a move made is stored with the player, the program and the machine
        rows = self.srv.store.db.execute("SELECT text, who, client, machine FROM events WHERE table_id=? AND who!=''"
                                         " ORDER BY seq", (tid,)).fetchall()
        self.assertEqual(rows[0], (tab("PUT", 0, "d3", "FLP", "d4"), "ann") + APPLE)
        self.assertEqual(rows[-1][1:], ("bob", "", ""))
        for l in out:
            self.assertLessEqual(len(l), MAXLINE)

    async def test_a_staged_turn_is_one_record(self):
        ann, bob = await self.player("ann"), await self.player("bob")
        await ann.ok("IDENTIFY", "PROGRAM", "MacFIBS 3")
        await bob.ok("IDENTIFY", "PROGRAM", "MacFIBS 3")
        tid = await self.table(ann, "backgammon", "standard")
        await ann.ok("JOIN", tid)
        await bob.ok("JOIN", tid)
        t = self.srv.tables[tid]
        for _ in range(3):
            s = ann if t.state["turn"] == 0 else bob
            while True:
                r = await s.req("MOVE", tid, *(await self.moves(s, tid))[0])
                if r[-1] != "OK\tmore":
                    break
            if r[-1] == "OK\tdone":
                await s.ok("END", tid)
        got = turns(await ann.ok("EVENTS", tid, "0", "kinds=TURN"))
        self.assertEqual(len(got), 3)
        moves = [lines[0] for _, lines in got]
        self.assertTrue(all(l.startswith("MOVE\t") for l in moves), moves)
        self.assertRegex(moves[1], r"^MOVE\trolled \d-\d, moved \S+/\S+")

    async def test_private_tables_keep_their_clients_to_their_players(self):
        ann, bob, cy = await self.player("ann"), await self.player("bob"), await self.player("cy")
        for s in (ann, bob):
            await s.ok("IDENTIFY", "PROGRAM", OUTLAND[0])
            await s.ok("IDENTIFY", "MACHINE", OUTLAND[1])
        dan = await self.player("dan")
        tid = await self.seated(ann, bob, "private", watcher=dan)
        await ann.ok("MOVE", tid, "d3")
        mine = await bob.ok("EVENTS", tid, "0", "kinds=TURN")
        self.assertIn(tab("PROG", OUTLAND[0]), mine, "the players at the table see them")
        self.assertEqual(await cy.req("EVENTS", tid, "0", "kinds=TURN"), [tab("ERROR", "NOTAT", "sit or watch first")])
        self.assertEqual(await cy.req("FEED", "30"), ["OK\t0"], "never in the public feed")
        self.assertEqual(await ann.req("FEED"), ["OK\t0"], "not even for its own players")
        # an invited player may watch the table, and see who played what, but not with what
        seen = await dan.ok("EVENTS", tid, "0", "kinds=TURN")
        self.assertEqual(len(turns(seen)), 1)
        self.assertFalse([l for l in seen if l.startswith(("PROG\t", "MACH\t"))])
        # nor counted on a profile (the game is not over: no points either)
        self.assertEqual(await cy.req("PROFILE", "ann"), [tab("PROFILE", "NAME", "ann"),
                                                          tab("PROFILE", "SCORE", 0, 0, 0, 0, 0, "-"), "OK"])
        # once the table is gone, its turns are still the players' alone
        await self.srv.end_table(tid)
        await self.srv.end_table(tid)
        self.assertNotIn(tid, self.srv.tables)
        self.assertIn(tab("MACH", "Macintosh"), await ann.ok("EVENTS", tid, "0", "kinds=TURN"))
        self.assertEqual(await cy.req("EVENTS", tid, "0", "kinds=TURN"),
                         [tab("ERROR", "PRIVATE", "this table is by invitation only")])
        self.assertEqual(codes(await cy.req("EVENTS", "999", "0", "kinds=TURN")), ["ERROR", "NOTABLE"])

    async def test_feed_newest_first_and_its_limits(self):
        ann, bob = await self.player("ann"), await self.player("bob")
        await bob.ok("IDENTIFY", "PROGRAM", "Netscape Navigator 3.0")
        await bob.ok("IDENTIFY", "MACHINE", "Macintosh")
        tid = await self.seated(ann, bob)
        await ann.ok("MOVE", tid, "d3")
        await bob.ok("MOVE", tid, "c3")
        feed = await ann.req("FEED")
        self.assertEqual(feed[-1], "OK\t2")
        got = turns(feed)
        self.assertRegex(tab(*got[0][0]), r"^EVENT\t%s\t\d+\tTURN\t1\tbob\t%s\t3$" % (tid, STAMP))
        self.assertEqual(got[0][1], [tab("MOVE", "played c3, turning 1"), tab("PROG", "Netscape Navigator 3.0"),
                                     tab("MACH", "Macintosh")])
        self.assertEqual(got[1][0][5], "ann")
        self.assertEqual((await ann.req("FEED", "1"))[-1], "OK\t1")
        self.assertEqual((await ann.req("FEED", "0"))[-1], "OK\t1", "at least one")
        mine = await bob.req("FEED", "5", "ann")
        self.assertEqual(mine[-1], "OK\t1", "one player's turns")
        self.assertEqual(turns(mine)[0][0][5], "ann")
        self.assertEqual(await bob.req("FEED", "5", "nobody"), ["OK\t0"])
        self.assertEqual(codes(await ann.req("FEED", "5", "a.b")), ["ERROR", "SYNTAX"])
        self.assertEqual(codes(await ann.req("FEED", "x")), ["ERROR", "SYNTAX"])
        self.assertEqual(codes(await self.anonymous().req("FEED")), ["ERROR", "NOHELO"])

    async def test_no_move_words_for_a_hidden_move(self):
        """A ship placed is not a turn: nothing public happened, so nothing is recorded."""
        ann, bob = await self.player("ann"), await self.player("bob")
        tid = await self.table(ann, "navalcombat", "classic")
        await ann.ok("JOIN", tid)
        await bob.ok("JOIN", tid)
        await ann.ok("MOVE", tid, "random")
        self.assertEqual(turns(await bob.ok("EVENTS", tid, "0", "kinds=TURN")), [])
        await ann.ok("MOVE", tid, "ready")
        self.assertIn(tab("MOVE", "readied the fleet"), await bob.ok("EVENTS", tid, "0", "kinds=TURN"))

    async def test_kept_only_up_to_the_limit(self):
        with mock.patch.object(Limits, "turns_keep", 1):
            ann, bob = await self.player("ann"), await self.player("bob")
            tid = await self.seated(ann, bob)
            await ann.ok("MOVE", tid, "d3")
            await bob.ok("MOVE", tid, "c3")
            self.assertEqual((await ann.req("FEED"))[-1], "OK\t1")
            got = await ann.ok("EVENTS", tid, "0", "kinds=TURN")
            self.assertEqual(len(turns(got)), 1)
            self.assertEqual(got[0].split("\t")[3], "-", "the turn that is no longer kept is a range")

    async def test_a_table_that_is_gone_gives_its_kept_turns_and_the_gaps(self):
        ann, bob = await self.player("ann"), await self.player("bob")
        tid = await self.seated(ann, bob)
        await ann.ok("MOVE", tid, "d3")
        await bob.ok("MOVE", tid, "c3")
        kept = turns(await ann.ok("EVENTS", tid, "0", "kinds=TURN"))
        seq = int(kept[-1][0][2])       # the newest turn kept: the table's own newest number is not kept
        await self.srv.end_table(tid)
        await self.srv.end_table(tid)
        out = await bob.req("EVENTS", tid, "0", "kinds=TURN")
        self.assertEqual(out[-1], tab("OK", seq))
        self.assertEqual(turns(out), kept)
        ranges = [l.split("\t") for l in out if l.startswith("EVENT\t") and l.split("\t")[-1] == "-"]
        self.assertEqual([r[2] for r in ranges][0].split("..")[0], "1", "a placeholder for the numbers before the turn")
        self.assertEqual(await bob.req("EVENTS", tid, str(seq)), [tab("OK", seq)], "nothing after the newest")
        self.assertEqual(codes(await bob.req("EVENTS", tid, str(seq + 1))), ["ERROR", "RANGE"])


class Profiles(RigCase):
    async def own(self, p):
        """A player's own profile without the lines for the privacy options."""
        options = set(self.srv.privacy_options())
        return [l for l in await p.ok("PROFILE") if l.split("\t")[1] not in options]

    async def test_profile_over_the_protocol(self):
        ann, bob = await self.player("ann"), await self.player("bob")
        score = tab("PROFILE", "SCORE", 0, 0, 0, 0, 0, "-")
        self.assertEqual(await self.own(ann), [tab("PROFILE", "NAME", "ann"), score])
        self.assertEqual(await ann.req("PROFILE", "SET", "machine", "  Macintosh SE/30 "), ["OK"])
        self.assertEqual(await bob.req("PROFILE", "ANN"), [tab("PROFILE", "NAME", "ann"),
                                                          tab("PROFILE", "PREFERRED", "Macintosh SE/30"), score, "OK"])
        self.assertEqual(await ann.req("PROFILE", "SET", "machine", "m" * 60), ["OK"])
        self.assertEqual((await self.own(ann))[1], tab("PROFILE", "PREFERRED", "m" * 40))
        self.assertEqual(await ann.req("PROFILE", "SET", "machine", " "), ["OK"])
        self.assertEqual(await self.own(ann), [tab("PROFILE", "NAME", "ann"), score])
        self.assertEqual(await ann.req("PROFILE", "nobody"), [tab("ERROR", "NOPLAYER", "there is no player by that name")])
        self.assertEqual(codes(await ann.req("PROFILE", "SET", "mood", "happy")), ["ERROR", "BADKEY"])
        self.assertEqual(codes(await ann.req("PROFILE", "a", "b")), ["ERROR", "SYNTAX"])
        # what was played at public tables is counted
        for s, (prog, mach) in ((ann, OUTLAND), (bob, APPLE)):
            await s.ok("IDENTIFY", "PROGRAM", prog)
            await s.ok("IDENTIFY", "MACHINE", mach)
        tid = await self.table(ann, "reversi", "standard", "size=4")
        await ann.ok("JOIN", tid)
        await bob.ok("JOIN", tid)
        await ann.ok("MOVE", tid, "b1")
        await bob.ok("RESIGN", tid)
        self.assertEqual(await bob.req("PROFILE", "ann"),
                         [tab("PROFILE", "NAME", "ann"), tab("PROFILE", "SCORE", 4, 1, 0, 0, 0, 1),
                          tab("PROFILE", "GAME", "reversi/1", 1), tab("PROFILE", "PROGRAM", 1, OUTLAND[0]),
                          tab("PROFILE", "MACHINE", 1, OUTLAND[1]), "OK"])
        self.assertEqual(await ann.req("PROFILE", "bob"),
                         [tab("PROFILE", "NAME", "bob"), tab("PROFILE", "SCORE", 0, 0, 0, 0, 1, 2),
                          tab("PROFILE", "GAME", "reversi/1", 1), "OK"], "bob resigned before he played a turn")

    async def test_deleting_an_account_deletes_its_profile_and_turns(self):
        ann, bob = await self.player("ann"), await self.player("bob")
        await ann.ok("PROFILE", "SET", "machine", "Macintosh Plus")
        await ann.ok("IDENTIFY", "PROGRAM", "Eclipse")
        tid = await self.table(ann, "reversi", "standard")
        await ann.ok("JOIN", tid)
        await bob.ok("JOIN", tid)
        await ann.ok("MOVE", tid, "d3")
        await self.srv.delete_player(self.srv.players["ann"])
        db = self.srv.store.db
        self.assertEqual(db.execute("SELECT COUNT(*) FROM turns").fetchone()[0], 0)
        self.assertEqual(db.execute("SELECT COUNT(*) FROM profiles").fetchone()[0], 0)
        self.assertEqual(db.execute("SELECT COUNT(*) FROM playstats WHERE player='ann'").fetchone()[0], 0)
        self.assertEqual(db.execute("SELECT COUNT(*) FROM events WHERE client!=''").fetchone()[0], 0)


class TurnsAcrossRestart(RigCase):
    def setUp(self):
        import shutil
        import tempfile
        self.dir = tempfile.mkdtemp(prefix="pnturns")
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.db = os.path.join(self.dir, "parlor.db")

    async def test_turns_and_profiles_survive(self):
        ann, bob = await self.player("ann"), await self.player("bob")
        await ann.ok("IDENTIFY", "PROGRAM", OUTLAND[0])
        await ann.ok("PROFILE", "SET", "machine", "Macintosh LC")
        tid = await self.table(ann, "reversi", "standard")
        await ann.ok("JOIN", tid)
        await bob.ok("JOIN", tid)
        await ann.ok("MOVE", tid, "d3")
        rig2 = await self.start(self.db)
        ann2 = await self.player("ann", rig=rig2)
        await ann2.ok("WATCH", tid)
        self.assertIn(tab("PROG", OUTLAND[0]), await ann2.ok("EVENTS", tid, "0", "kinds=TURN"))
        self.assertIn(tab("PROFILE", "PREFERRED", "Macintosh LC"), await ann2.ok("PROFILE"))


class SayOps(unittest.TestCase):
    """Each game's plugin says a turn in words from its public events (the say request, docs/plugins.md)."""

    def plugin(self, game):
        import importlib.util
        spec = importlib.util.spec_from_file_location("say_" + game, os.path.join(ROOT, "plugins", game, "plugin.py"))
        m = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(m)
        self.assertTrue(m.OPS["info"]({}).get("say"))
        return lambda seat, *evs: m.OPS["say"]({"seat": seat, "events": [e.split(" ") for e in evs]})["say"]

    def test_every_game(self):
        self.assertEqual(self.plugin("gridwords")(0, "PLAY 0 8 8 H FRAULEIN 65", "DRAW 0 7", "NEXT 1"),
                         "played FRAULEIN for 65")
        self.assertEqual(self.plugin("gridwords")(1, "EXCH 1 3"), "exchanged 3 tiles")
        self.assertEqual(self.plugin("reversi")(0, "PUT 0 d3 FLP d4", "NEXT 1"), "played d3, turning 1")
        self.assertEqual(self.plugin("backgammon")(0, "ROLL 0 6 3", "STEP 0 13 7", "STEP 0 8 5 HIT", "UNDO 0 8 5",
                                                   "STEP 0 7 4", "NEXT 1", "ROLL 1 2 2"),
                         "rolled 6-3, moved 13/7 7/4")
        self.assertEqual(self.plugin("checkers")(0, "JUMP 0 15 22 18", "JUMP 0 22 29 25", "CROWN 0 29"),
                         "jumped 15x22x29, crowned")
        self.assertEqual(self.plugin("fiveinarow")(1, "PUT 1 h8"), "played h8")
        self.assertEqual(self.plugin("mancala")(0, "SOW 0 3 4 x", "CAP 0 5"), "sowed pit 3, capturing 5")
        self.assertEqual(self.plugin("dotsandboxes")(0, "LINE 0 a1-b1 BOX a1 b1"), "drew a1-b1 and took 2 boxes")
        self.assertEqual(self.plugin("navalcombat")(1, "SHOT 1 b4 sunk 3 b2 b3 b4"), "fired at b4: sank a 3-square ship")
        self.assertEqual(self.plugin("cannonfire")(2, "FIRE 2 45 60", "TRJ 1 2", "DMG 0 40"),
                         "fired at angle 45, power 60")
        self.assertEqual(self.plugin("rummytile")(0, "PUT 0 R5,R6,R7 n", "MELD 0 30", "DONE 0 3"),
                         "made the first meld, 30 points")
        self.assertEqual(self.plugin("rummytile")(0, "DRAW 0 40"), "drew a tile")
        self.assertEqual(self.plugin("reversi")(1, "PUT 0 d3 FLP d4"), "", "another seat's events say nothing")


if __name__ == "__main__":
    unittest.main()
