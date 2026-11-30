"""The body of every BOARD equals what the old VUE gave (docs/design/table-events.md, section 7, stage 1).

tests/fixtures/vue_2094c09 holds whole games played on the last commit before the protocol change, with the
lines of `VUE table TM` for every seat and a watcher after every step. This test plays the same moves on the new
core, with the same table seed and the clock held still, and checks that the body of the newest BOARD that each
reader gets is the same lines, with the TAB of the new form where the old form had a space. Where a game
hides something (Grid Words, Rummy Tile Classic, Naval Combat), the same check shows that each seat gets the
lines it got before and no other seat's hidden lines."""
import glob
import gzip
import json
import os
import sys
import unittest
from unittest import mock

import rig as rig_module
from rig import Rig, board_body
from speed import slow  # noqa: F401  (the fixtures are small: nothing here is slow)

HERE = os.path.dirname(os.path.abspath(__file__))
FIXTURES = sorted(glob.glob(os.path.join(HERE, "fixtures", "vue_2094c09", "*.json.gz")))
core = rig_module.core


class OldViews(unittest.IsolatedAsyncioTestCase):
    async def play(self, fx, game):
        names = fx["names"]
        r = await Rig().start()
        self.addCleanup(lambda: None)
        seats = [await r.player(n) for n in names]
        watcher = await r.player(fx["watcher"])
        out = await seats[0].req("NEW", fx["game"], fx["rules"], "players=%d" % fx["players"])
        tid = out[0].split("\t")[1]
        for p in seats:
            await p.ok("JOIN", tid)
        await watcher.ok("WATCH", tid)
        readers = {str(i): p for i, p in enumerate(seats)}
        readers["-1"] = watcher
        for step, entry in enumerate(game["plies"]):
            if entry["move"] is not None:
                out = await seats[entry["seat"]].req("MOVE", tid, *entry["move"])
                self.assertEqual(out[-1].split("\t")[0], "OK", (step, entry["move"], out))
            for key, want in entry["views"].items():
                lines = await readers[key].req("EVENTS", tid, "0", "kinds=BOARD", "flags=M")
                self.assertEqual(lines[-1].split("\t")[0], "OK")
                body = board_body(lines)
                self.assertIsNotNone(body, (step, key, lines))
                self.assertEqual([l.replace("\t", " ") for l in body], want, (fx["game"], fx["rules"], step, key))
            status = r.srv.tables[tid].status
            self.assertEqual(status, entry["status"], step)
        await r.stop()

    async def test_every_game_matches_the_old_views(self):
        self.assertTrue(FIXTURES, "no fixtures")
        for path in FIXTURES:
            with gzip.open(path, "rt") as f:
                fx = json.load(f)
            for game in fx["games"]:
                with self.subTest(file=os.path.basename(path), rng=game.get("rng_seed")):
                    with mock.patch.object(core, "table_seed", return_value=fx["table_seed"]), \
                            mock.patch("time.time", return_value=fx["now"]):
                        await self.play(fx, game)


if __name__ == "__main__":
    unittest.main()
