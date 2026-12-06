"""The command request, COMMAND [table] [YES] /line (docs/protocol.md, Commands): the shared commands
(parlord/commands.py) run by the core for any frontend, in the lobby, at a waiting table and in a game; typed
moves through the game's own reading of them; the confirmation dialogs; refusals; the line limit and the
rate limit. The first classes run the core in this process (tests/rig.py). The last class runs the core and
the bot as processes, and /invite bot seats the bot."""
import os
import re
import sys
import time
import unittest

import procs
from test_core import ROOT, free_port, make_keys, stack_args
from test_smoke import Conn, until

sys.path.insert(0, ROOT)
from parlord import commands, core, replies, wire  # noqa: E402
from parlord.core import MAXLINE  # noqa: E402
from rig import Rig, Writer  # noqa: E402

SHOWN = re.compile(r"^(INFO(\t.*)?|DIALOG\t[a-z]+(\t\d+)?|OK)\Z")


def info(reply):
    """The INFO lines of a reply, as text to show."""
    return [l.split("\t", 1)[1] if "\t" in l else "" for l in reply if l.split("\t", 1)[0] == "INFO"]


def dialog(kind, tid=None):
    return wire.join("DIALOG", kind, *([tid] if tid else []))


class Base(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.rig = await Rig().start()
        self.srv = self.rig.srv

    async def asyncTearDown(self):
        await self.rig.stop()

    async def player(self, name):
        return await self.rig.player(name)

    async def cmd(self, p, line, at=None, yes=False):
        """COMMAND [table] [YES] line -> the reply, which must end with OK and fit the protocol's lines."""
        out = await p.req("COMMAND", *([at] if at else []), *(["YES"] if yes else []), line)
        self.assertEqual(out[-1], "OK", out)
        for l in out:
            self.assertLessEqual(len(l), MAXLINE, l)
            self.assertRegex(l, SHOWN, l)
        return out

    async def says(self, p, line, at=None, yes=False):
        """COMMAND line -> the text it shows, as one string."""
        return " ".join(info(await self.cmd(p, line, at, yes)))

    async def events(self, p, tid, n=0):
        """The events after n that p gets, each as its kind and fields joined by TAB."""
        return replies.event_texts(await p.ok("EVENTS", tid, str(n)))

    async def game(self, a, b, game="reversi standard"):
        """A game a and b play, a in seat 0: the table's id."""
        out = await a.req("NEW", *game.split())
        self.assertEqual(out[-1].split("\t")[0], "OK", out)
        tid = out[-1].split("\t")[1]
        self.assertEqual((await a.req("JOIN", tid, "0"))[-1], "OK\t0")
        self.assertEqual((await b.req("JOIN", tid, "1"))[-1], "OK\t1")
        self.assertEqual(self.srv.tables[tid].status, "playing")
        return tid


class Request(Base):
    async def test_the_form_and_its_errors(self):
        s = core.Session(Writer())
        self.assertTrue((await self.srv.dispatch(s, wire.join("COMMAND", "/who")))[-1].startswith("ERROR\tNOHELO"))
        ann, bob = await self.player("ann"), await self.player("bob")
        syntax = ["ERROR\tSYNTAX\tCOMMAND [table] [YES] /command"]
        self.assertEqual(await ann.req("COMMAND", "who"), syntax)
        self.assertEqual(await ann.req("COMMAND", "1", "2", "/who"), syntax)
        self.assertTrue((await ann.req("COMMAND"))[-1].startswith("ERROR\tSYNTAX"))
        self.assertEqual(await ann.req("COMMAND", "9", "/who"), ["ERROR\tNOTABLE\tno such table"])
        tid = (await bob.req("NEW", "reversi", "standard"))[-1].split("\t")[1]
        await bob.ok("JOIN", tid)
        self.assertEqual(await ann.req("COMMAND", tid, "/who"), ["ERROR\tNOTAT\tsit or watch first"])
        await ann.ok("WATCH", tid)
        self.assertEqual(info(await self.cmd(ann, "/who", at=tid)), ["Online: ann, bob."])
        self.assertEqual(info(await self.cmd(ann, "/WHO")), ["Online: ann, bob."])     # as typed, in any case

    async def test_it_counts_as_activity(self):
        ann = await self.player("ann")
        ann.sess.player.active = 0
        await self.cmd(ann, "/time")
        self.assertGreater(ann.sess.player.active, 0)

    async def test_each_request_it_sends_counts_against_the_rate_limit(self):
        ann, bob = await self.player("ann"), await self.player("bob")
        for i in range(2):
            await self.game(ann, bob)
        ann.sess.tokens, ann.sess.stamp = 2.5, time.time()    # /list sends LIST, then EVENTS for each game
        self.assertEqual(await ann.req("COMMAND", "/list"), ["ERROR\tRATE\tslow down"])
        ann.sess.tokens, ann.sess.stamp = 30, time.time()
        self.assertIn("Your games in progress:", await self.says(ann, "/list"))
        self.assertLess(ann.sess.tokens, 28)

    async def test_long_text_is_wrapped_to_the_line(self):
        ann = await self.player("ann")
        lines = info(await self.cmd(ann, "/open"))       # the games there are: longer than a line
        self.assertGreater(len(lines), 1)
        self.assertTrue(all(len(l) <= MAXLINE - 5 for l in lines))
        self.assertEqual(lines[0], "Type /open and a game, such as /open backgammon. The games are")

    async def test_a_command_reads_a_list_the_core_cut(self):
        ann = await self.player("ann")
        self.srv.settings["lists.max"] = "2"
        others = [await self.player("p%d" % i) for i in range(5)]
        for o in others:
            await self.says(o, "/open reversi")
        tables = self.srv.tables
        self.assertEqual(len(tables), 5)
        cut = await ann.req("LIST", "open")
        self.assertIn("MORE", [l.split("\t")[0] for l in cut])          # the core cuts the list after 2 rows
        said = await self.says(ann, "/list")
        self.assertEqual(len(re.findall(r"Table \d+: p\d waits", said)), 5)


class Lobby(Base):
    async def test_help_and_the_commands_that_only_look(self):
        ann = await self.player("ann")
        help_ = info(await self.cmd(ann, "/help"))
        self.assertEqual(help_[0], "/list: your games and open tables")
        for name in commands.CORE_COMMANDS:
            self.assertTrue(any(l.startswith("/%s" % name) for l in help_), name)
        for name in ("resume", "signin", "accept", "decline", "note"):
            self.assertFalse(any(l.startswith("/%s" % name) for l in help_), name)
        self.assertEqual(await self.says(ann, "/who"), "Online: ann.")
        self.assertEqual(await self.says(ann, "/score bob"), "No player called bob.")
        self.assertRegex(await self.says(ann, "/time"), r"^(Signed in \d+:\d\d\. )?Server time \d\d:\d\d UTC\.$")
        self.assertEqual(await self.says(ann, "/list"),
                         "You have no games in progress. No open tables are waiting for a player.")
        self.assertEqual(await self.says(ann, "/dance"), "No such command: /dance. Type /help for the commands.")
        self.assertEqual(await self.says(ann, "/resume"), commands.NOT_HERE)
        self.assertEqual(await self.says(ann, "/say hello"), "You can say a line only at a table.")
        self.assertEqual(await self.says(ann, "/note"), "No such command: /note. Type /help for the commands.")
        self.assertEqual(await self.says(ann, "/d3"), "No such command: /d3. Type /help for the commands.")

    async def test_motd_terms_score_and_privacy_read_the_core(self):
        ann = await self.player("ann")
        self.assertEqual(await self.says(ann, "/motd"), "There is no message of the day.")
        self.srv.settings["server.motd"] = "Welcome.\nBe kind."
        said = info(await self.cmd(ann, "/motd"))
        self.assertEqual(said[0], commands.MOTD_TOP)
        self.assertIn("Welcome.", said)
        self.assertEqual(said[-1], commands.MOTD_BOTTOM)
        self.assertEqual(await self.says(ann, "/score"), "ann: 0 points: 0 wins, 0 draws, 0 losses, 0 resigned.")
        self.assertEqual(await self.says(ann, "/top"), "No scores yet. " + commands.SCORES_NOTE)
        said = info(await self.cmd(ann, "/privacy"))
        self.assertEqual(said[0], "Invitations: anyone can invite you.")
        said = await self.says(ann, "/privacy invites known")
        self.assertEqual(said, "Invitations: only players you have shared a table with can invite you. "
                         "Statistics: other players can see your score, counts and rank. "
                         "Presence: other players see you as online while you are signed in.")
        self.assertTrue(self.srv.store.choice("ann", "invites.known"))
        self.assertEqual(await self.says(ann, "/ignored"), "You ignore nobody.")
        await self.player("bob")
        self.assertTrue((await self.says(ann, "/ignore bob")).startswith("You ignore bob now."))
        self.assertEqual(await self.says(ann, "/ignored"), "You ignore 1 player: bob.")
        self.assertEqual(await self.says(ann, "/unignore bob"), "You do not ignore bob any more.")

    async def test_open_needs_a_game_in_the_lobby_and_join_takes_a_seat(self):
        ann, bob = await self.player("ann"), await self.player("bob")
        self.assertIn("The games are", await self.says(ann, "/open"))
        self.assertEqual(await self.says(ann, "/open chess"), "There is no game called chess here. The games are "
                         "backgammon, cannonfire, checkers, dotsandboxes, fiveinarow, gridwords, mancala, navalcombat, "
                         "reversi and rummytile.")
        self.assertEqual(await self.says(ann, "/open Grid_Words"), "Your table 1 is open: anyone can join it. "
                         "/close closes it.")
        t = self.srv.tables["1"]
        self.assertEqual((t.type, t.rules, t.seats[0]), ("gridwords", "standard", "ann"))
        self.assertIn("Table 1: ann waits for a player. Type /join 1 to sit down.", await self.says(bob, "/list"))
        self.assertEqual(await self.says(bob, "/join ann"), "You sat down at table 1 with ann.")
        self.assertEqual(t.status, "playing")

    async def test_the_tables_of_a_player_name_each_game_with_its_own_name(self):
        ann, bob = await self.player("ann"), await self.player("bob")
        await self.says(ann, "/open Grid_Words")
        self.assertEqual(await self.says(bob, "/tables ann"), "Table 1, Grid Words: ann waits. /join 1")
        said = await self.says(bob, "/who ann")
        self.assertRegex(said, r"^ann: online\. Table 1, Grid Words: ann waits\. /join 1$")

    async def test_invitations_are_answered_in_their_dialog(self):
        ann, bob = await self.player("ann"), await self.player("bob")
        await self.says(ann, "/invite bob reversi")
        self.assertEqual([l.split("\t")[4] for l in await bob.ok("INVITATIONS") if l.startswith("INVITATION")], ["ann"])
        for line in ("/accept ann", "/decline ann"):
            self.assertEqual(await self.says(bob, line), commands.IN_DIALOG)
        self.assertEqual(len(replies.parse_invites(await bob.ok("INVITATIONS"))), 1)   # untouched

    async def test_invite_in_the_lobby_needs_a_game_unless_the_player_waits(self):
        ann, bob = await self.player("ann"), await self.player("bob")
        self.assertIn("To invite bob, name a game too, such as /invite bob backgammon.",
                      await self.says(ann, "/invite bob"))
        self.assertEqual(self.srv.tables, {})
        await self.says(bob, "/open checkers")
        self.assertEqual(await self.says(ann, "/invite bob"), "You sat down at bob's table 1.")

    async def test_a_game_that_has_invited_you_is_joined_by_name(self):
        ann, bob = await self.player("ann"), await self.player("bob")
        self.assertEqual(await self.says(ann, "/invite bob reversi"), "You invited bob to table 1.")
        self.assertEqual(await self.says(bob, "/join ann"), "You sat down at table 1 with ann.")
        self.assertEqual(self.srv.tables["1"].status, "playing")

    async def test_quit_asks_first_and_then_signs_out(self):
        ann = await self.player("ann")
        out = await self.cmd(ann, "/quit")
        self.assertEqual(out, [dialog("quit"), "INFO\tSign out? Your games go on without you.", "OK"])
        self.assertIsNotNone(ann.sess.player)
        self.assertEqual(await self.cmd(ann, "/bye"), out)
        self.assertEqual(info(await self.cmd(ann, "/quit", yes=True)),
                         ["You are signed out. Your games go on without you."])
        self.assertIsNone(ann.sess.player)
        self.assertTrue((await ann.req("COMMAND", "/who"))[-1].startswith("ERROR\tNOHELO"))


class WaitingTable(Base):
    async def table(self, ann):
        await self.says(ann, "/open reversi")
        return "1"

    async def test_invite_and_uninvite_there(self):
        ann, bob = await self.player("ann"), await self.player("bob")
        tid = await self.table(ann)
        self.assertEqual(await self.says(ann, "/invite bob", at=tid), "You invited bob to table 1.")
        self.assertEqual([l.split("\t")[1] for l in await bob.ok("INVITATIONS") if l.startswith("INVITATION")], [tid])
        self.assertEqual(await self.says(ann, "/invite ann", at=tid), "You cannot invite yourself.")
        self.assertEqual(await self.says(ann, "/invite nobody", at=tid), "There is no player called nobody here.")
        self.assertEqual(await self.says(ann, "/uninvite bob", at=tid), "You withdrew bob's invitation.")
        self.assertEqual(await self.says(ann, "/uninvite bob", at=tid), "bob is not invited to table 1.")
        self.assertEqual(len(self.srv.tables), 1)       # no other table was made

    async def test_invite_bot_invites_the_bot_there(self):
        bot = await self.rig.player("bot", frontend="bot")
        ann = await self.player("ann")
        tid = await self.table(ann)
        self.assertEqual(await self.says(ann, "/invite bot", at=tid),
                         "You invited the bot to table 1. It will sit down in a few seconds.")
        self.assertIn("bot", self.srv.tables[tid].invites)
        self.assertEqual(await self.says(ann, "/invite bot", at=tid), "Every free seat at table 1 is held for someone "
                         "invited.")
        self.assertIn(wire.join("INVITE", "-", "bot"), await self.events(ann, tid))
        self.assertIsNotNone(bot)

    async def test_invite_bot_on_a_parlor_without_the_bot(self):
        ann = await self.player("ann")
        await self.table(ann)
        self.assertEqual(await self.says(ann, "/invite bot", at="1"), "The bot does not play on this parlor.")

    async def test_close_and_typed_moves_before_the_start(self):
        ann, bob = await self.player("ann"), await self.player("bob")
        tid = await self.table(ann)
        self.assertEqual(await self.says(ann, "/d3", at=tid), "The game at table 1 has not started yet.")
        await bob.ok("WATCH", tid)
        self.assertEqual(await self.says(bob, "/close", at=tid), "Table 1 can be closed only while you wait there alone.")
        self.assertEqual(await self.says(ann, "/close", at=tid), "Your table 1 is closed.")
        self.assertNotIn(tid, self.srv.tables)

    async def test_the_command_makes_only_the_events_of_its_requests(self):
        ann, bob = await self.player("ann"), await self.player("bob")
        tid = await self.table(ann)
        first = await self.events(ann, tid)
        self.assertEqual([e.split("\t")[0] for e in first], ["RULES", "JOIN"])
        await self.says(ann, "/invite bob", at=tid)
        self.assertEqual(await self.events(ann, tid, len(first)), [wire.join("INVITE", "-", "bob")])


class InAGame(Base):
    async def test_a_typed_move_is_played_and_its_events_come_after(self):
        ann, bob = await self.player("ann"), await self.player("bob")
        tid = await self.game(ann, bob)
        seq = (await ann.ok("EVENTS", tid, "0")) and self.srv.tables[tid].seq
        self.assertEqual(await self.cmd(ann, "/d3", at=tid), ["OK"])
        evts = await self.events(ann, tid, seq)
        self.assertEqual(evts[0], wire.join("PUT", "0", "d3", "FLP", "d4"))
        self.assertEqual(await self.says(ann, "/f5", at=tid), "It's not your turn.")
        self.assertEqual(await self.says(bob, "/a1", at=tid), "You can't play a1. That square flips nothing.")
        self.assertEqual(await self.says(bob, "/dance", at=tid), "No such command: /dance. Type /help for the "
                         "commands.")

    async def test_the_list_shows_the_clock_of_the_newest_board(self):
        ann, bob = await self.player("ann"), await self.player("bob")
        tid = await self.game(ann, bob)
        self.assertRegex(await self.says(ann, "/list"), r"^Your games in progress: Table %s with bob: your move, "
                         r"23h 5\d+m left\. No open tables" % tid)
        await self.cmd(ann, "/d3", at=tid)
        self.assertRegex(await self.says(ann, "/list"), r"Table %s with bob: bob's move, 23h" % tid)
        self.assertRegex(await self.says(bob, "/list"), r"Table %s with ann: your move, 23h" % tid)

    async def test_say_at_the_table_by_a_player_and_a_watcher(self):
        ann, bob, cy = await self.player("ann"), await self.player("bob"), await self.player("cy")
        tid = await self.game(ann, bob)
        await cy.ok("WATCH", tid)
        self.assertEqual(await self.cmd(ann, "/say good luck", at=tid), ["OK"])
        self.assertEqual(await self.cmd(cy, "/say  hello all ", at=tid), ["OK"])
        self.assertEqual(await self.says(ann, "/say", at=tid), "Type /say and what you want to say.")
        evts = await self.events(bob, tid)
        self.assertIn(wire.join("CHAT", "0", "good luck"), evts)
        self.assertIn(wire.join("CHAT", "-", "hello all"), evts)
        self.assertEqual(await self.says(cy, "/d3", at=tid), "No such command: /d3. Type /help for the commands.")

    async def test_resign_asks_first_and_the_confirmed_form_resigns(self):
        ann, bob = await self.player("ann"), await self.player("bob")
        tid = await self.game(ann, bob)
        ask = await self.cmd(ann, "/resign", at=tid)
        self.assertEqual(ask, [dialog("resign", tid),
                               "INFO\tResign this game? bob wins. Leaving the table never resigns.", "OK"])
        self.assertEqual(await self.cmd(ann, "/resign", at=tid), ask)            # asking twice confirms nothing
        self.assertEqual(await self.cmd(ann, "/resign yes", at=tid), ask)        # nor does a typed yes
        self.assertEqual(await self.cmd(ann, "/resign %s yes" % tid), ask)
        self.assertEqual(self.srv.tables[tid].status, "playing")
        self.assertEqual(info(await self.cmd(ann, "/resign", at=tid, yes=True)), ["You resigned table %s." % tid])
        self.assertEqual(self.srv.tables[tid].status, "done")
        self.assertTrue(any(e.startswith(wire.join("END", "resign", "0")) for e in await self.events(bob, tid)))
        self.assertEqual(await self.says(ann, "/d3", at=tid), "The game at table %s is over." % tid)

    async def test_resign_from_the_lobby_names_the_table(self):
        ann, bob = await self.player("ann"), await self.player("bob")
        tid = await self.game(ann, bob)
        self.assertEqual((await self.cmd(bob, "/resign %s" % tid))[0], dialog("resign", tid))
        self.assertEqual(await self.says(bob, "/resign"), "Type /resign TABLE (its number in /list).")

    async def test_resign_with_more_players_says_the_others_play_on(self):
        a, b, c = await self.player("ann"), await self.player("bob"), await self.player("cy")
        tid = (await a.req("NEW", "dotsandboxes", "standard", "players=3"))[-1].split("\t")[1]
        for i, s in enumerate((a, b, c)):
            await s.ok("JOIN", tid, str(i))
        self.assertEqual(info(await self.cmd(b, "/resign", at=tid)),
                         ["Resign this game? The others play on. Leaving the table never resigns."])

    async def test_pass_asks_first(self):
        ann, bob = await self.player("ann"), await self.player("bob")
        tid = await self.game(ann, bob, "gridwords standard")
        self.assertEqual(await self.cmd(ann, "/pass", at=tid),
                         [dialog("pass", tid), "INFO\tPass your turn? You play nothing this turn.", "OK"])
        self.assertFalse(any(e.startswith("PASS") for e in await self.events(ann, tid)))
        self.assertEqual(await self.cmd(ann, "/pass", at=tid, yes=True), ["OK"])
        self.assertTrue(any(e.startswith(wire.join("PASS", "0")) for e in await self.events(ann, tid)))

    async def test_offers_are_answered_in_their_dialog(self):
        ann, bob = await self.player("ann"), await self.player("bob")
        tid = await self.game(ann, bob, "checkers american")
        self.assertEqual(await self.cmd(ann, "/draw", at=tid), ["OK"])          # making an offer is a command
        self.assertEqual(await self.says(bob, "/accept", at=tid), commands.IN_DIALOG)
        self.assertIn("dialog", await self.says(bob, "/reject", at=tid))
        self.assertFalse(any(e.startswith("END") for e in await self.events(ann, tid)))

    async def test_staged_steps_and_their_refusals(self):
        ann, bob = await self.player("ann"), await self.player("bob")
        tid = await self.game(ann, bob, "checkers american")
        mover = ann if self.srv.tables[tid].turn_seat == 0 else bob
        moves = [l.split("\t")[1] for l in await mover.ok("EVENTS", tid, "0", "flags=M") if l.startswith("M\t")]
        self.assertEqual(await self.cmd(mover, "/%s" % moves[0], at=tid), ["OK"])
        self.assertEqual(await self.cmd(mover, "/undo", at=tid), ["OK"])
        self.assertEqual(await self.cmd(mover, "/%s" % moves[0], at=tid), ["OK"])
        self.assertEqual(await self.cmd(mover, "/end", at=tid), ["OK"])
        self.assertNotEqual(self.srv.tables[tid].turn_seat, 0 if mover is ann else 1)


class Shared(unittest.TestCase):
    def test_chatcmd_is_the_shared_implementation(self):
        from adapters import chatcmd
        self.assertIs(chatcmd.Console, commands.Console)
        self.assertIs(chatcmd.parse, commands.parse)
        self.assertIs(chatcmd.COMMANDS, commands.COMMANDS)
        self.assertTrue(issubclass(commands.CoreConsole, commands.Console))

    def test_the_dialogs_fit_and_say_what_design_md_says(self):
        with open(os.path.join(ROOT, "docs", "design.md")) as f:
            design = f.read()
        for kind, words in commands.DIALOGS.items():
            text = words % "ann wins." if "%s" in words else words
            self.assertIn(text, design.replace('"', ""), kind)


class WithTheBot(unittest.TestCase):
    """The core and the bot as processes: /invite bot at a waiting table seats the bot."""

    @classmethod
    def setUpClass(cls):
        import subprocess
        cls.core, cls.fe = free_port(), free_port()
        cls.keys = make_keys("bot")
        cls.procs = procs.owned(cls)
        for args in (stack_args(cls.core, cls.fe, cls.keys) + ["--auth", "none"],
                     ["bot", "--core", "127.0.0.1:%d" % cls.fe, "--key", os.path.join(cls.keys, "bot.key"),
                      "--think", "0,0", "--pace", "0", "--poll", "0.2"]):
            cls.procs.append(procs.spawn(*args, stderr=subprocess.STDOUT))

    @classmethod
    def tearDownClass(cls):
        procs.stop_all(cls.procs)

    def test_invite_bot_seats_the_bot(self):
        c = Conn(self.core)
        try:
            self.assertEqual(c.req("SIGNIN", "amy")[-1].split("\t")[:2], ["ERROR", "NOPLAYER"])
            self.assertEqual(c.req("REGISTER", "amy")[-1], "OK\t-")
            until(lambda: any(l.startswith("PLAYER\tbot\t") for l in c.req("WHO")), "the bot to sign in")
            opened = c.req("COMMAND", "/open reversi")         # (the bot's open tables have the first numbers)
            self.assertRegex(opened[0], r"^INFO\tYour table \d+ is open: anyone can join it\. /close closes it\.$")
            tid = opened[0].split()[3]
            self.assertEqual(c.req("COMMAND", tid, "/invite bot"),
                             ["INFO\tYou invited the bot to table %s. It will sit down in a few seconds." % tid, "OK"])
            until(lambda: any(l.startswith("TABLE\t%s\t" % tid) and "playing" in l and "amy" in l and "bot" in l
                              for l in c.req("LIST")), "the bot to sit down")
            self.assertEqual(c.req("COMMAND", tid, "/d3"), ["OK"])
            self.assertTrue(any(l.startswith("EVENT\t%s\t" % tid) and l.endswith("\tPUT\t0\td3\tFLP\td4")
                                for l in c.req("EVENTS", tid, "0")))
        finally:
            c.close()


if __name__ == "__main__":
    unittest.main()
