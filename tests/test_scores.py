"""Scores and the leaderboard (docs/protocol.md, Scores): the points each ending gives (a win, a loss, a draw,
a resignation, a timeout; games of three or more with a winner, the others, players who left and a shared
win), bots left out, the point settings and scores.show, the reset that keeps the games' record, TOP and
PROFILE's SCORE line, and the frontends: the web's leaderboard page, telnet's scores command and the chat
commands /top and /score."""
import os
import re
import sys
import tempfile
import time
import unittest

from test_adapters import Browser, Stack
from test_adapters import query_of  # noqa: E402
from rig import ROOT
import test_profiles_web as TPW
from test_join_clients import RigCase, tab

sys.path.insert(0, ROOT)
from parlord import admin as core_admin  # noqa: E402
from parlord.core import MAXLINE  # noqa: E402
from speed import pending  # noqa: E402


def codes(lines):
    return lines[-1].split("\t")[:2]


class Helpers(RigCase):
    async def table(self, game, *players, opts=""):
        """A running table of game with these players seated in order -> the Table."""
        first = players[0]
        n = len(players)
        rules = self.srv.plugins["%s/1" % game].info["rules"][0]
        tid = await RigCase.table(self, first, game, *(opts or ("%s players=%d" % (rules, n))).split())
        for p in players:
            await p.ok("JOIN", tid)
        t = self.srv.tables[tid]
        self.assertEqual(t.status, "playing")
        return t

    def score(self, name):
        return self.srv.store.score(name)

    def scored(self, tid):
        return dict((p, (pts, why)) for p, pts, why in self.srv.store.db.execute(
            "SELECT player, points, reason FROM scored WHERE table_id=?", (tid,)).fetchall())

    async def move(self, p, t, kind, *tokens):
        """A move that carries the events of one kind it made -> the lines of the reply, each EVENT line with its
        fields after the number joined by TAB."""
        out = await p.ok("MOVE", t.id, "@%d/%s" % (t.seq, kind), *tokens)
        return [l.split("\t", 3)[3] for l in out if l.startswith("EVENT\t") and l.split("\t")[3] != "-"]

    async def profile(self, p, name=None):
        """A player's profile without the lines for the privacy options."""
        options = set(self.srv.privacy_options())
        out = await p.ok("PROFILE", *([name] if name else []))
        return [l for l in out if l.split("\t")[1] not in options]


class Scoring(Helpers):
    async def test_a_win_and_a_loss(self):
        ann, bob = await self.player("ann"), await self.player("bob")
        t = await self.table("fiveinarow", ann, bob)
        for a, b in (("e5", "a9"), ("e4", "b9"), ("e3", "c9"), ("e2", "d9")):
            await ann.ok("MOVE", t.id, a)
            await bob.ok("MOVE", t.id, b)
        self.assertEqual(await self.move(ann, t, "END", "e6"), [tab("END", "win", 0, "e2-e6")])
        self.assertEqual(self.score("ann"), (4, 1, 0, 0, 0, 1))
        self.assertEqual(self.score("bob"), (1, 0, 0, 1, 0, 1))
        self.assertEqual(self.scored(t.id), {"ann": (4, "win"), "bob": (1, "loss")})

    async def test_a_draw(self):
        ann, bob = await self.player("ann"), await self.player("bob")
        t = await self.table("checkers", ann, bob)
        self.assertEqual(await ann.req("MOVE", t.id, "draw"), ["OK"])
        self.assertEqual(await self.move(bob, t, "END", "accept"), [tab("END", "draw", "agreed")])
        self.assertEqual(self.score("ann"), (2, 0, 1, 0, 0, 1))
        self.assertEqual(self.score("bob"), (2, 0, 1, 0, 0, 1))

    async def test_a_resignation(self):
        ann, bob = await self.player("ann"), await self.player("bob")
        t = await self.table("reversi", ann, bob)
        await bob.ok("RESIGN", t.id)
        self.assertEqual(self.score("bob"), (0, 0, 0, 0, 1, 1))
        self.assertEqual(self.score("ann"), (4, 1, 0, 0, 0, 1))
        self.assertEqual(self.scored(t.id), {"ann": (4, "win"), "bob": (0, "resign")})

    async def test_a_timeout_scores_as_a_resignation(self):
        ann, bob = await self.player("ann"), await self.player("bob")
        t = await self.table("reversi", ann, bob)
        t.deadline = time.time() - 1
        await self.srv.sweep()
        self.assertEqual(t.status, "done")
        self.assertEqual(self.scored(t.id), {"ann": (0, "timeout"), "bob": (4, "win")})
        self.assertEqual(self.score("ann"), (0, 0, 0, 0, 1, 1))

    async def test_three_players_winner_others_and_one_who_left(self):
        """A seat that resigned while the others played on gets 0; at the end the winner 4, the others 1."""
        ann, bob, cy = await self.player("ann"), await self.player("bob"), await self.player("cy")
        t = await self.table("dotsandboxes", ann, bob, cy)
        n = t.seq
        out = await cy.ok("RESIGN", t.id, "@%d/GONE" % n)
        self.assertIn(tab("EVENT", t.id, n + 1, "GONE", 2, "resign"), out)
        self.assertEqual(self.score("cy"), (0, 0, 0, 0, 0, 0), "nothing until the game ends")
        self.srv.event(t, ["END", "win", "1", "3-5-1"])
        self.assertEqual(self.scored(t.id), {"ann": (1, "loss"), "bob": (4, "win"), "cy": (0, "resign")})

    async def test_three_players_one_times_out_then_one_resigns(self):
        ann, bob, cy = await self.player("ann"), await self.player("bob"), await self.player("cy")
        t = await self.table("dotsandboxes", ann, bob, cy)
        t.deadline = time.time() - 1
        await self.srv.sweep()                       # ann's turn runs out: she leaves, the others play on
        self.assertEqual(t.status, "playing")
        self.assertEqual(t.gone, {0})
        await cy.ok("RESIGN", t.id)                  # two left: this ends the game
        self.assertEqual(t.status, "done")
        self.assertEqual(self.scored(t.id), {"ann": (0, "timeout"), "bob": (4, "win"), "cy": (0, "resign")})

    async def test_a_shared_win(self):
        """A tie for first: those tied draw (2 each), the rest of those still playing lose (1), whatever way the
        result lists the scores."""
        names = ["ann", "bob", "cy", "dee"]
        for end, share in (("draw 4-4-1-0", ("ann", "bob")), ("draw 10/-2/10/3", ("ann", "cy")),
                           ("draw 12 -4 12 -20", ("ann", "cy"))):
            with self.subTest(end=end):
                ps = [await self.player(n) for n in names]
                t = await self.table("gridwords", *ps, opts="standard players=4")
                self.srv.event(t, ["END"] + end.split())
                self.assertEqual(self.scored(t.id), {n: (2, "draw") if n in share else (1, "loss") for n in names})

    async def test_a_shared_win_the_plugin_names(self):
        """Cannon Fire: the last tanks destroyed each other. The plugin names them (tied), whatever the points."""
        ann, bob, cy = await self.player("ann"), await self.player("bob"), await self.player("cy")
        t = await self.table("cannonfire", ann, bob, cy)
        self.srv.event(t, ["END", "draw", "90-10-20"], tied=[1, 2])
        self.assertEqual(self.scored(t.id), {"ann": (1, "loss"), "bob": (2, "draw"), "cy": (2, "draw")})

    def test_cannon_fire_names_the_tanks_that_share_a_draw(self):
        from test_cannonfire import aim_at, fire, flat
        st = flat(xs=(10, 12))
        st["tanks"] = [[10, 10], [12, 10]]
        r = fire(st, 0, *aim_at(st, 0, 12))
        self.assertEqual(r["end"][0], "draw")
        self.assertEqual(r["tied"], [0, 1])

    async def test_an_abandoned_game_scores_nothing(self):
        ann, bob = await self.player("ann"), await self.player("bob")
        t = await self.table("reversi", ann, bob)
        await self.srv.end_table(t.id)
        self.assertEqual(self.scored(t.id), {})
        self.assertEqual(self.score("ann"), (0,) * 6)

    async def test_the_bot_is_not_scored_and_not_listed(self):
        ann, robo = await self.player("ann"), await self.player("robo", bot=True)
        t = await self.table("reversi", ann, robo)
        await ann.ok("RESIGN", t.id)
        self.assertEqual(self.scored(t.id), {"ann": (0, "resign")}, "the game against the bot counts")
        # a bot's row (from before it was flagged, say) is never listed either
        self.srv.store.add_scores("x1", "reversi/1", [("robo", 4, "win")])
        top = await ann.req("TOP")
        self.assertEqual(top, [tab("RANK", 1, "ann", 0, 0, 0, 0, 1), "OK\t1"])
        self.assertNotIn("SCORE", " ".join(l.split("\t")[1] for l in await ann.ok("PROFILE", "robo")))

    async def test_a_game_counts_once(self):
        ann, bob = await self.player("ann"), await self.player("bob")
        t = await self.table("reversi", ann, bob)
        await bob.ok("RESIGN", t.id)
        self.srv.score_game(t, ["resign", "1"])
        self.assertEqual(self.score("ann"), (4, 1, 0, 0, 0, 1))

    async def test_settings_change_the_points(self):
        for k, v in (("scores.win", "3"), ("scores.loss", "0"), ("scores.draw", "1"), ("scores.resign", "2")):
            self.srv.set_setting(k, v)
        ann, bob, cy = await self.player("ann"), await self.player("bob"), await self.player("cy")
        t = await self.table("dotsandboxes", ann, bob, cy)
        await cy.ok("RESIGN", t.id)
        self.srv.event(t, ["END", "win", "0", "5-3-1"])
        self.assertEqual(self.scored(t.id), {"ann": (3, "win"), "bob": (0, "loss"), "cy": (2, "resign")})
        t = await self.table("checkers", ann, bob)
        await ann.ok("MOVE", t.id, "draw")
        await bob.ok("MOVE", t.id, "accept")
        self.assertEqual(self.scored(t.id), {"ann": (1, "draw"), "bob": (1, "draw")})
        # a value out of range or not a number is the default; empty is the default
        self.srv.set_setting("scores.win", "1000")
        self.assertEqual(self.srv.points("win"), 4)
        self.srv.set_setting("scores.win", None)
        self.assertEqual(self.srv.points("win"), 4)
        self.assertEqual(self.srv.points("timeout"), 2, "a timeout scores as a resignation")

    async def test_the_admin_settings_and_the_reset(self):
        a = core_admin.Admin(self.srv)
        conn = core_admin.AdminConn()
        conn.state = "admin"
        self.assertEqual(a.op_set(conn, {"key": "scores.win", "value": "5"}), {"ok": True})
        self.assertEqual(a.op_set(conn, {"key": "scores.resign", "value": "0"}), {"ok": True})
        self.assertEqual(self.srv.settings["scores.resign"], "0", "0 is a value here, not the default")
        self.assertFalse(a.op_set(conn, {"key": "scores.win", "value": "100"})["ok"])
        self.assertFalse(a.op_set(conn, {"key": "scores.win", "value": "x"})["ok"])
        self.assertEqual(a.op_set(conn, {"key": "scores.win", "value": ""}), {"ok": True})
        self.assertNotIn("scores.win", self.srv.settings)
        self.assertFalse(a.op_set(conn, {"key": "scores.show", "value": "maybe"})["ok"])
        self.assertEqual(a.op_set(conn, {"key": "scores.show", "value": "off"}), {"ok": True})
        g = a.op_get(conn, {})
        self.assertEqual(g["effective"]["scores.show"], "off")
        self.assertEqual(g["effective"]["scores.win"], "4")
        self.assertEqual(g["effective"]["scores.resign"], "0")
        a.op_set(conn, {"key": "scores.show", "value": "on"})
        ann, bob = await self.player("ann"), await self.player("bob")
        t = await self.table("reversi", ann, bob)
        await bob.ok("RESIGN", t.id)
        self.assertEqual(a.op_reset_scores(conn, {}), {"ok": True, "players": 2})
        self.assertEqual(self.score("ann"), (0,) * 6)
        self.assertEqual(await ann.req("TOP"), ["OK\t0"])
        self.assertEqual(await ann.req("TOP", "game=reversi"), ["OK\t0"], "the per-game board starts over too")
        # the history stays: the table, its events, its turns and the record of its points
        self.assertEqual(self.scored(t.id), {"ann": (4, "win"), "bob": (0, "resign")})
        self.assertIn(t.id, self.srv.tables)
        self.assertTrue(self.srv.store.load_events(t.id, 500))
        t2 = await self.table("reversi", ann, bob)
        await ann.ok("RESIGN", t2.id)
        self.assertEqual(await ann.req("TOP"), [tab("RANK", 1, "bob", 4, 1, 0, 0, 0), tab("RANK", 2, "ann", 0, 0, 0, 0, 1),
                                                "OK\t2"])

    async def test_top_and_profile(self):
        ann, bob, cy = await self.player("ann"), await self.player("bob"), await self.player("cy")
        for loser, game in ((bob, "reversi"), (cy, "reversi"), (cy, "mancala")):
            t = await self.table(game, ann, loser)
            await loser.ok("RESIGN", t.id)
        t = await self.table("checkers", bob, cy)
        await bob.ok("MOVE", t.id, "draw")
        await cy.ok("MOVE", t.id, "accept")
        self.assertEqual(await bob.req("TOP"), [tab("RANK", 1, "ann", 12, 3, 0, 0, 0), tab("RANK", 2, "bob", 2, 0, 1, 0, 1),
                                                tab("RANK", 2, "cy", 2, 0, 1, 0, 2), "OK\t3"])
        self.assertEqual(await bob.req("TOP", "1"), [tab("RANK", 1, "ann", 12, 3, 0, 0, 0), "OK\t3"])
        self.assertEqual(await bob.req("TOP", "2", "game=reversi"),
                         [tab("RANK", 1, "ann", 8, 2, 0, 0, 0), tab("RANK", 2, "bob", 0, 0, 0, 0, 1), "OK\t3"])
        self.assertEqual(await bob.req("TOP", "game=checkers/1"),
                         [tab("RANK", 1, "bob", 2, 0, 1, 0, 0), tab("RANK", 1, "cy", 2, 0, 1, 0, 0), "OK\t2"])
        self.assertEqual(await bob.req("TOP", "game=chess"), [tab("ERROR", "NOGAME", "this server does not host that game")])
        for bad in (("TOP", "x"), ("TOP", "1", "2"), ("TOP", "game=a", "game=b")):
            self.assertEqual(codes(await bob.req(*bad)), ["ERROR", "SYNTAX"], bad)
        self.assertEqual(len(await bob.req("TOP", "500")), 4, "at most top_max, here all 3")
        self.assertEqual((await bob.req("PROFILE", "ann"))[1], tab("PROFILE", "SCORE", 12, 3, 0, 0, 0, 1))
        self.assertEqual((await bob.req("PROFILE", "cy"))[1], tab("PROFILE", "SCORE", 2, 0, 1, 0, 2, 2))
        dee = await self.player("dee")
        self.assertEqual(await self.profile(dee), [tab("PROFILE", "NAME", "dee"), tab("PROFILE", "SCORE", 0, 0, 0, 0, 0, "-")])
        # TOP before signing in
        self.assertEqual(await self.anonymous().req("TOP", "1"), [tab("RANK", 1, "ann", 12, 3, 0, 0, 0), "OK\t3"])

    async def test_lines_fit(self):
        names = ["abcdefghijkl", "mnopqrstuvwx"]
        a, b = [await self.player(n) for n in names]
        self.srv.store.add_scores("x", "reversi/1", [(n, 10 ** 9, "win") for n in names])
        for line in (await a.req("TOP", "50")) + (await a.req("PROFILE", names[1])):
            self.assertLessEqual(len(line), MAXLINE, line)

    async def test_scores_show_off(self):
        ann, bob = await self.player("ann"), await self.player("bob")
        t = await self.table("reversi", ann, bob)
        self.srv.set_setting("scores.show", "off")
        await bob.ok("RESIGN", t.id)
        self.assertEqual(self.score("ann")[0], 4, "games are still scored")
        self.assertEqual(await ann.req("TOP"), [tab("ERROR", "NOSCORES", "this parlor shows no scores")])
        self.assertEqual(await self.profile(ann, "ann"), [tab("PROFILE", "NAME", "ann"),
                                                          tab("PROFILE", "GAME", "reversi/1", 1)])
        self.srv.set_setting("scores.show", "on")
        self.assertEqual((await ann.req("TOP"))[0], tab("RANK", 1, "ann", 4, 1, 0, 0, 0))

    async def test_deleting_an_account_deletes_its_score(self):
        ann, bob = await self.player("ann"), await self.player("bob")
        t = await self.table("reversi", ann, bob)
        await bob.ok("RESIGN", t.id)
        await self.srv.delete_player(self.srv.players["bob"])
        self.assertEqual(await ann.req("TOP"), [tab("RANK", 1, "ann", 4, 1, 0, 0, 0), "OK\t1"])
        self.assertEqual(self.scored(t.id), {"ann": (4, "win")})


class PrivateTables(Helpers):
    """The games of private tables are recorded for their players but are on no board and in no total."""

    async def private_table(self, game, host, guest):
        """A running private table of game: host makes it and invites guest -> the Table."""
        rules = self.srv.plugins["%s/1" % game].info["rules"][0]
        tid = await RigCase.table(self, host, game, rules, "players=2", "vis=private")
        await host.ok("JOIN", tid)
        await host.ok("INVITE", tid, guest.sess.player.name)
        await guest.ok("JOIN", tid)
        t = self.srv.tables[tid]
        self.assertEqual((t.vis, t.status), ("private", "playing"))
        return t

    def kept(self, name):
        return [(tid, why, ranked) for tid, _, _, why, _, ranked in self.srv.store.scored_of(name)]

    async def test_an_invited_private_game_changes_no_board_and_no_total(self):
        ann, bob = await self.player("ann"), await self.player("bob")
        t = await self.private_table("reversi", ann, bob)
        await bob.ok("RESIGN", t.id)
        self.assertEqual(self.score("ann"), (0,) * 6)
        self.assertEqual(self.score("bob"), (0,) * 6)
        self.assertEqual(await bob.req("TOP"), ["OK\t0"])
        self.assertEqual(await bob.req("TOP", "game=reversi"), ["OK\t0"])
        self.assertEqual(await self.anonymous().req("TOP"), ["OK\t0"])
        self.assertEqual(await self.profile(bob, "ann"), [tab("PROFILE", "NAME", "ann"),
                                                          tab("PROFILE", "SCORE", 0, 0, 0, 0, 0, "-")])
        self.assertEqual(self.kept("ann"), [(t.id, "win", 0)], "the players' own record still has the game")
        self.assertEqual(self.kept("bob"), [(t.id, "resign", 0)])

    async def test_a_private_draw_and_a_private_timeout_change_nothing(self):
        ann, bob = await self.player("ann"), await self.player("bob")
        t = await self.private_table("checkers", ann, bob)
        await ann.ok("MOVE", t.id, "draw")
        await bob.ok("MOVE", t.id, "accept")
        self.assertEqual(await ann.req("TOP"), ["OK\t0"])
        t = await self.private_table("reversi", ann, bob)
        self.srv.event(t, ["END", "timeout", "1"])
        self.assertEqual(await ann.req("TOP"), ["OK\t0"])
        self.assertEqual(self.score("ann"), (0,) * 6)

    async def test_a_public_game_counts_as_before(self):
        ann, bob = await self.player("ann"), await self.player("bob")
        t = await self.table("reversi", ann, bob)
        await bob.ok("RESIGN", t.id)
        self.assertEqual(await bob.req("TOP"), [tab("RANK", 1, "ann", 4, 1, 0, 0, 0), tab("RANK", 2, "bob", 0, 0, 0, 0, 1),
                                                "OK\t2"])
        self.assertEqual(self.kept("ann"), [(t.id, "win", 1)])

    async def test_the_same_two_players_at_a_public_and_a_private_table(self):
        ann, bob = await self.player("ann"), await self.player("bob")
        public = await self.table("reversi", ann, bob)
        await bob.ok("RESIGN", public.id)                       # ann wins in public
        private = await self.private_table("reversi", ann, bob)
        await ann.ok("RESIGN", private.id)                      # bob wins in private
        self.assertEqual(self.score("ann"), (4, 1, 0, 0, 0, 1))
        self.assertEqual(self.score("bob"), (0, 0, 0, 0, 1, 1))
        self.assertEqual(await ann.req("TOP"), [tab("RANK", 1, "ann", 4, 1, 0, 0, 0), tab("RANK", 2, "bob", 0, 0, 0, 0, 1),
                                                "OK\t2"])
        self.assertEqual(await ann.req("TOP", "game=reversi"), await ann.req("TOP"))
        self.assertEqual(self.kept("bob"), [(public.id, "resign", 1), (private.id, "win", 0)])
        self.assertEqual((await ann.req("PROFILE", "bob"))[1], tab("PROFILE", "SCORE", 0, 0, 0, 0, 1, 2))

    async def test_a_private_game_does_not_lift_a_rank(self):
        ann, bob, cy = await self.player("ann"), await self.player("bob"), await self.player("cy")
        t = await self.table("reversi", ann, cy)
        await cy.ok("RESIGN", t.id)
        for _ in range(3):
            t = await self.private_table("reversi", bob, cy)
            await cy.ok("RESIGN", t.id)
        self.assertEqual(await ann.req("TOP"), [tab("RANK", 1, "ann", 4, 1, 0, 0, 0), tab("RANK", 2, "cy", 0, 0, 0, 0, 1),
                                                "OK\t2"])
        self.assertEqual((await ann.req("PROFILE", "bob"))[1], tab("PROFILE", "SCORE", 0, 0, 0, 0, 0, "-"))

    async def test_a_private_game_against_the_bot_still_counts(self):
        ann, robo = await self.player("ann"), await self.player("robo", bot=True)
        t = await self.private_table("reversi", ann, robo)
        await ann.ok("RESIGN", t.id)
        self.assertEqual(self.score("ann"), (0, 0, 0, 0, 1, 1))
        self.assertEqual(self.kept("ann"), [(t.id, "resign", 1)])


class OlderScoredTable(unittest.TestCase):
    """A scored table made before it had the ranked flag gets the column, and the games of tables that were
    private leave the totals when the database is opened."""

    def old_database(self, path, since=None):
        import sqlite3
        from parlord import store as store_module
        db = sqlite3.connect(path)
        db.executescript(store_module.SCHEMA.replace(" ranked INTEGER NOT NULL DEFAULT 1,", ""))
        for tid, vis in (("1", "public"), ("2", "private"), ("3", "public"), ("4", "private"), ("5", "private")):
            db.execute("INSERT INTO turns (table_id, seq, at, gtype, vis, seat, name) VALUES (?, 1, 1, 'reversi/1', ?, 0, "
                       "?)", (tid, vis, "bot" if tid == "5" else "ann"))
        db.execute("INSERT INTO tables (id, gtype, rules, options, seed, seats, status, seq, turn_secs, turn_seat,"
                   " deadline, created, touched, vis) VALUES ('6', 'reversi/1', 'standard', '{}', 1, '[]', 'done', 1,"
                   " 60, 0, 0, 0, 0, 'private')")
        games = (("1", "ann", 4, "win", 10), ("1", "bob", 1, "loss", 10), ("2", "ann", 4, "win", 20),
                 ("2", "bob", 1, "loss", 20), ("3", "bob", 0, "resign", 30), ("3", "ann", 4, "win", 30),
                 ("4", "bob", 4, "win", 40), ("5", "bob", 0, "resign", 50), ("6", "bob", 4, "win", 60),
                 ("7", "bob", 2, "draw", 70))
        for tid, who, pts, why, at in games:
            db.execute("INSERT INTO scored (table_id, player, gtype, points, reason, at) VALUES (?,?,'reversi/1',?,?,?)",
                       (tid, who, pts, why, at))
        for who, row in (("ann", (12, 3, 0, 0, 0, 3)), ("bob", (7, 1, 1, 1, 2, 6))):
            db.execute("INSERT INTO scores (player, points, wins, draws, losses, resigns, games, last) VALUES "
                       "(?,?,?,?,?,?,?,0)", (who,) + row)
        if since:
            db.execute("INSERT INTO meta (key, value) VALUES ('scores:since', ?)", (repr(since),))
        db.commit()
        db.close()

    def test_old_private_games_leave_the_totals(self):
        import os
        import tempfile
        from parlord import store as store_module
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "old.db")
            self.old_database(path)
            for _ in range(2):          # opening it twice changes nothing more
                st = store_module.Store(path)
                self.assertEqual(st.score("ann"), (8, 2, 0, 0, 0, 2))
                self.assertEqual(st.score("bob"), (3, 0, 1, 1, 2, 4))
                self.assertEqual([r[0] for r in st.scoreboard()], ["ann", "bob"])
                self.assertEqual(st.scoreboard("reversi/1")[0][:3], ("ann", 8, 2))
                ranked = dict(((t, p), r) for t, p, r in st.db.execute("SELECT table_id, player, ranked FROM scored"))
                self.assertEqual({t for (t, _), r in ranked.items() if not r}, {"2", "4", "6"},
                                 "private by the table or by its turns, but not the game the bot took a turn in")
                st.db.close()

    def test_the_games_before_a_reset_stay_out(self):
        import os
        import tempfile
        from parlord import store as store_module
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "old.db")
            self.old_database(path, since=25)
            st = store_module.Store(path)
            self.assertEqual(st.score("ann"), (4, 1, 0, 0, 0, 1))
            self.assertEqual(st.score("bob"), (2, 0, 1, 0, 2, 3))
            st.db.close()


class ChatCommands(Helpers):
    """/top and /score (adapters/chatcmd.py) against the core in-process. The commands run on parlord/commands.py,
    which asks the core through the console's req hook."""

    def console(self, p):
        from adapters import chatcmd
        said = []

        async def req(*fields):
            out = await p.req(*fields)
            return out[:-1], out[-1]
        return chatcmd.Console(said.extend, req, p.name, chatcmd.NAMES), said

    async def test_top_and_score(self):
        from adapters.common import SCORES_NOTE
        ann, bob = await self.player("ann"), await self.player("bob")
        c, said = self.console(bob)
        await c.handle("/top")
        self.assertEqual(said, ["There are no scores.", SCORES_NOTE])
        t = await self.table("reversi", ann, bob)
        await bob.ok("RESIGN", t.id)
        del said[:]
        await c.handle("/top")
        self.assertEqual(said, ["Top: 1 ann 4, 2 bob 0.", SCORES_NOTE])
        del said[:]
        await c.handle("/score")
        await c.handle("/score ann")
        await c.handle("/score nobody")
        await c.handle("/score a.b")
        self.assertEqual(said, ["bob: 0 points: 0 wins, 0 draws, 0 losses, 1 resigned, number 2.",
                                "ann: 4 points: 1 win, 0 draws, 0 losses, 0 resigned, number 1.",
                                "No player called nobody.", "Type /score or /score NAME."])
        from adapters import chatcmd
        self.assertEqual(chatcmd.help_lines(["top", "score"]),
                         ["/top: the leaderboard", "/score [NAME]: your score, or NAME's"])
        self.srv.set_setting("scores.show", "off")
        del said[:]
        await c.handle("/top")
        await c.handle("/score")
        self.assertEqual(said, ["This parlor shows no scores.", "This parlor shows no scores."])

    def test_every_console_offers_them(self):
        from adapters import awale, batnav, netluff, nsp_netboxes, outland
        for m in (awale, batnav, netluff, nsp_netboxes, outland):
            self.assertTrue({"top", "score"} <= set(m.COMMANDS), m.__name__)


TELNET_LOGIN = ((b"new", "Name you want"), (b"tess", "Choose a password"), (b"tess-Pass-word", "again"),
                (b"tess-Pass-word", "Press Enter"), (b"", "or /help for the commands."))


class WebAndTelnet(Stack):
    """The leaderboard page, the score on a profile, the links to it, and telnet's scores command."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.ann, cls.bob = Browser(cls.web_port), Browser(cls.web_port)
        cls.ann.login("ann", "ann-Pass-word")
        cls.bob.login("bob", "bob-Pass-word")
        tid = query_of(cls.ann.act("/new.htm?g=reversi%2F1&turn=1h")[1])["t"][0]
        cls.bob.act("/join.htm?t=%s" % tid)
        cls.bob.act("/resign.htm?t=%s&sure=1" % tid)

    def test_the_leaderboard_page(self):
        from adapters.common import SCORES_NOTE
        from test_site import check
        st, _, _, page = self.get("/leaderboard.htm")          # no sign-in needed
        self.assertEqual(st, 200)
        self.assertEqual(check(page).problems, [])
        self.assertIn('<!DOCTYPE HTML PUBLIC "-//W3C//DTD HTML 3.2 Final//EN">', page)
        text = re.sub(r"<[^>]+>", "", page)
        self.assertIn(SCORES_NOTE, text)
        self.assertRegex(page, r'<a href="/player.htm\?who=ann">ann</a>.*?>4<')
        self.assertIn("http-equiv=\"refresh\"", page)
        st, _, _, page = self.get("/leaderboard.htm?g=reversi%2F1")
        self.assertEqual(st, 200)
        self.assertIn("Leaderboard: Reversi", page)
        self.assertIn(SCORES_NOTE, re.sub(r"<[^>]+>", "", page))
        self.assertEqual(self.get("/leaderboard.htm?g=chess%2F1")[0], 404)

    def test_the_refresh_can_be_turned_off(self):
        """The board reloads itself every minute. A link at the top turns that off (refresh=0) and back on, and
        the choice follows the links between the boards."""
        meta = r'<meta http-equiv="refresh" content="(\d+);URL=([^"]*)"'
        page = self.get("/leaderboard.htm")[3]                  # the default: every minute, and the link to stop
        self.assertEqual(re.search(meta, page).groups(), ("60", "/leaderboard.htm"))
        self.assertIn('<a href="/leaderboard.htm?refresh=0">Stop refreshing this page</a>', page)
        self.assertNotIn("Refresh this page every minute", page)
        self.assertLess(page.index("Stop refreshing"), page.index("Every finished game"))
        off = self.get("/leaderboard.htm?refresh=0")[3]         # off: no meta refresh, and the link to turn it on
        self.assertNotIn("http-equiv", off)
        self.assertIn('<a href="/leaderboard.htm">Refresh this page every minute</a>', off)
        self.assertNotIn("Stop refreshing", off)
        self.assertIn('<a href="/leaderboard.htm?refresh=0">Refresh</a>', off)       # the page's own Refresh link
        one = self.get("/leaderboard.htm?g=reversi%2F1&refresh=0")[3]       # one game's board, off
        self.assertNotIn("http-equiv", one)
        self.assertIn('<a href="/leaderboard.htm?g=reversi%2F1">Refresh this page every minute</a>', one)
        self.assertIn('<a href="/leaderboard.htm?refresh=0">All games</a>', one)
        self.assertIn('<a href="/leaderboard.htm?refresh=0">Leaderboard</a>', one)       # the breadcrumb
        self.assertIn('<a href="/leaderboard.htm?g=reversi%2F1;refresh=0">Refresh</a>', one)
        on = self.get("/leaderboard.htm?g=reversi%2F1")[3]      # on: nothing is carried
        self.assertIn('<a href="/leaderboard.htm?g=reversi%2F1;refresh=0">Stop refreshing this page</a>', on)
        self.assertNotIn("refresh=", on.replace("refresh=0", "").replace("http-equiv=\"refresh\"", ""))
        some = self.get("/leaderboard.htm?refresh=5")[3]        # a number of seconds: the reload and the links keep it
        self.assertEqual(re.search(meta, some).groups(), ("5", "/leaderboard.htm?refresh=5"))
        self.assertIn('<a href="/leaderboard.htm?g=reversi%2F1;refresh=5">Reversi</a>', some)
        self.assertIn("Stop refreshing this page", some)
        for bad in ("", "-5", "2.5", "abc", "5s", "%2B5", "%C2%B2", "%205"):      # not whole digits: the default
            page = self.get("/leaderboard.htm?refresh=" + bad)[3]
            self.assertEqual(re.search(meta, page).groups(), ("60", "/leaderboard.htm"), bad)
            self.assertNotIn("refresh=", page.replace("refresh=0", "").replace("http-equiv=\"refresh\"", ""), bad)
        for big in ("86401", "99999999999", "9" * 5000):        # a very large number is held to a day
            page = self.get("/leaderboard.htm?refresh=" + big)[3]
            self.assertEqual(re.search(meta, page).group(1), "86400", big[:12])
        self.assertEqual(re.search(meta, self.get("/leaderboard.htm?refresh=1")[3]).group(1), "1")
        self.assertEqual(re.search(meta, self.get("/leaderboard.htm?refresh=00")[3]), None)       # still 0

    def test_refresh_field(self):
        from adapters.web import refresh_field
        self.assertEqual([refresh_field(v) for v in ("0", "1", "60", "86400", "86401", "9" * 30)],
                         [0, 1, 60, 86400, 86400, 86400])
        self.assertEqual([refresh_field(v) for v in (None, "", "-1", "1.5", "x", "1 ", "\u0663")], [None] * 7)

    def test_links_and_the_profile(self):
        self.assertIn('href="/leaderboard.htm"', self.bob.get("/lobby.htm")[3])
        self.assertIn('href="/leaderboard.htm"', self.get("/welcome.htm")[3])    # the Games section, for everyone
        page = self.bob.get("/player.htm?who=ann")[3]
        self.assertIn("Score: <b>4 points: 1 win, 0 draws, 0 losses, 0 resigned</b>, number 1 on the leaderboard",
                      page)
        self.assertIn('href="/leaderboard.htm"', page)

    def test_telnet_scores(self):
        from adapters.common import SCORES_NOTE
        s = telnet_session(self)
        s.sendall(b"top\r\n")                          # the shared /top and /score, run on the server
        out = self.until(s, "parties.")
        s.sendall(b"score ann\r\n")
        prof = self.until(s, "number 1")
        s.close()
        self.assertIn("Leaderboard:", out)
        self.assertIn("Top: 1 ann 4, 2 bob 0.", out)
        self.assertIn(" ".join(SCORES_NOTE.split()[:6]), " ".join(out.split()))
        self.assertIn("4 points: 1 win", prof)

    until = TPW.TelnetProfiles.until


def telnet_session(test):
    s = TPW.TelnetProfiles.connect(test, "VT100")
    test.until(s, "Login")
    for send, want in TELNET_LOGIN:
        s.sendall(send + b"\r\n")
        test.assertIn(want, test.until(s, want))
    return s


class ScoresOff(Stack):
    """scores.show off (here from the settings file): no leaderboard page, link, command or score."""

    @classmethod
    def setUpClass(cls):
        cls.settings = tempfile.NamedTemporaryFile("w", suffix=".conf", delete=False)
        cls.settings.write("scores.show=off\n")
        cls.settings.close()
        cls.core_extra = ("--settings-file", cls.settings.name)
        super().setUpClass()
        cls.ann = Browser(cls.web_port)
        cls.ann.login("ann", "ann-Pass-word")

    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        os.remove(cls.settings.name)

    def test_nothing_shows(self):
        self.assertEqual(self.get("/leaderboard.htm")[0], 404)
        self.assertNotIn("/leaderboard.htm", self.ann.get("/lobby.htm")[3])
        self.assertNotIn("/leaderboard.htm", self.get("/welcome.htm")[3])
        self.assertNotIn("Score:", self.ann.get("/player.htm")[3])
        s = telnet_session(self)
        s.sendall(b"top\r\n")
        out = self.until(s, "scores.")
        s.close()
        self.assertIn("This parlor shows no scores.", out)

    until = TPW.TelnetProfiles.until


if __name__ == "__main__":
    unittest.main()
