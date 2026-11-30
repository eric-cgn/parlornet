"""The bot plays every game to its end through the new protocol: two bot players sit at one table of the
core that runs in this process (tests/rig.py), and each reads the table with EVENTS and plays with MOVE,
CHECK, END and CHAT as the bot does on a server.

    cd tests && python3 -m unittest -q test_bot_games
"""
import asyncio
import os
import random
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from rig import ROOT, Rig, RigConn  # noqa: E402

sys.path.insert(0, ROOT)
from bot import play  # noqa: E402
from bot.games import gridwords  # noqa: E402
from parlord import core  # noqa: E402

LIMIT = 150         # seconds a game may take at most


class WholeGames(unittest.TestCase):
    def setUp(self):
        self.cap, self.table_seed = gridwords.TIME_CAP, core.table_seed
        gridwords.TIME_CAP = 0.2

    def tearDown(self):
        gridwords.TIME_CAP, core.table_seed = self.cap, self.table_seed

    async def whole_game(self, game, rules, options=(), style="smart", seed=1):
        """Two bots at a table play to the end -> (the END events as fields, why each of them stopped, their tables)."""
        core.table_seed = lambda: seed
        rig = await Rig().start()
        try:
            a, b = await rig.player("ann"), await rig.player("bob")
            made = (await a.req("NEW", game, rules, *options))[-1].split("\t")
            self.assertEqual(made[0], "OK", made)
            tid = made[1]
            await a.ok("JOIN", tid)
            await b.ok("JOIN", tid)
            tables = [play.NetTable(RigConn(p), tid, seat, 0, random.Random(seed * 10 + seat), wait_secs=5)
                      for seat, p in enumerate((a, b))]
            why = await asyncio.wait_for(asyncio.gather(*(play.run(t, (0, 0), style, log=self.fail) for t in tables)),
                                         LIMIT)
            ends = [l.split("\t") for l in await a.ok("EVENTS", tid, 0, "kinds=END") if l.split("\t")[3:4] == ["END"]]
            return ends, why, tables
        finally:
            await rig.stop()

    def check(self, game, rules, **kw):
        ends, why, tables = asyncio.run(self.whole_game(game, rules, **kw))
        self.assertEqual(why, ["over", "over"], game)
        self.assertEqual(len(ends), 1, (game, ends))
        self.assertIn(ends[0][4], ("win", "draw"), (game, ends))
        for t in tables:
            self.assertGreater(t.n, 1, game)
            self.assertIsNotNone(t.board, game)
            self.assertTrue(t.board.over, game)
            self.assertEqual(t.board.type, game + "/1", game)

    def test_reversi(self):
        self.check("reversi", "standard")

    def test_fiveinarow(self):
        self.check("fiveinarow", "freestyle")

    def test_mancala(self):
        self.check("mancala", "kalah")

    def test_checkers(self):
        self.check("checkers", "american")

    def test_backgammon(self):
        self.check("backgammon", "standard")

    def test_dotsandboxes(self):
        self.check("dotsandboxes", "standard", options=("players=2",))

    def test_cannonfire(self):
        self.check("cannonfire", "classic", options=("players=2",))

    def test_gridwords(self):
        self.check("gridwords", "standard", options=("players=2",))

    def test_rummytile(self):
        self.check("rummytile", "standard", options=("players=2",))

    def test_navalcombat(self):
        self.check("navalcombat", "classic")


if __name__ == "__main__":
    unittest.main()
