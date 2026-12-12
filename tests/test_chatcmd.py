"""The shared chat commands (adapters/chatcmd.py): parsing, help, and the default commands against a scripted
core."""
import asyncio
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from adapters import chatcmd as CC  # noqa: E402
from parlord import replies  # noqa: E402


def T(*fields):
    """A line of the core: its fields joined by TAB."""
    return "\t".join(fields)


class Core:
    """A scripted core: {request fields: (data, final)}, and the requests seen, each as a tuple of fields. An
    answer is for the first key that the request starts with. A list of answers is used one after the other."""

    def __init__(self, answers):
        self.answers, self.seen = answers, []

    async def req(self, *fields):
        self.seen.append(fields)
        for prefix, got in self.answers.items():
            if fields[:len(prefix)] == prefix:
                return got.pop(0) if isinstance(got, list) else got
        return [], T("ERROR", "UNKNOWN", "there is no such request")


def run(coro):
    return asyncio.run(coro)


def console(core, commands=CC.NAMES, **kw):
    said = []
    c = CC.Console(said.extend, core.req, "ann", commands, **kw)
    return c, said


def table(tid, game, fill, status, names, *more):
    return T("TABLE", tid, game, "standard", fill, status, names, "turn=600", *more)


INVITE_DAN = T("INVITATION", "4", "reversi/1", "standard", "dan", "open", "seat=1")
TABLES = [table("3", "reversi/1", "2/2", "playing", "ann,dan"),
          table("5", "reversi/1", "1/2", "open", "bob,-"),
          table("6", "reversi/1", "1/2", "open", "ann,-"),
          table("7", "reversi/1", "1/2", "open", "cy,-", "vis=private"),
          table("8", "checkers/1", "1/2", "open", "eve,-")]
OK = "OK"


class Parse(unittest.TestCase):
    def test_slash_words_and_chat(self):
        self.assertEqual(CC.parse("/list"), CC.Command("list", [], "/list"))
        self.assertEqual(CC.parse("  /RESUME 12 ").name, "resume")
        self.assertEqual(CC.parse("/resume 12").args, ["12"])
        self.assertIsNone(CC.parse("list my games please"))        # chat in a chat box
        self.assertIsNone(CC.parse(""))
        self.assertEqual(CC.parse("/dance"), CC.Command("unknown", ["dance"], "/dance"))

    def test_quiet_aliases(self):
        for word in ("/bye", "/logout", "/exit"):
            self.assertEqual(CC.parse(word).name, "quit")
        self.assertEqual(CC.parse("/?").name, "help")
        self.assertIsNone(CC.parse("bye"))                          # words without the slash are chat
        self.assertEqual(CC.parse("/play bot"), CC.Command("unknown", ["play"], "/play bot"))


class Help(unittest.TestCase):
    def test_one_line_each_in_a_fixed_order_and_short(self):
        lines = CC.help_lines(["help", "list", "who"])
        self.assertEqual(lines, ["/list: your games and open tables", "/who [NAME]: players online, or one",
                                 "/help: these commands"])
        for line in CC.help_lines(CC.NAMES):
            self.assertLessEqual(len(line), 42, line)
        self.assertNotIn("/play", " ".join(CC.help_lines(CC.NAMES)))
        self.assertIn("/invite NAME: invite a player (bot too)", CC.help_lines(CC.NAMES))

    def test_compact_help_wraps(self):
        lines = CC.help_lines(CC.NAMES, ["A note."], compact=True, width=40)
        self.assertTrue(lines[0].startswith("Commands: /list, /resume [table],"))
        self.assertEqual(lines[-1], "A note.")
        self.assertTrue(all(len(l) <= 40 for l in lines), lines)

    def test_commands_line(self):
        self.assertEqual(CC.commands_line(["help", "open", "list"]), "Commands: /list, /open, /help.")


class Defaults(unittest.TestCase):
    def test_chat_passes_and_unknown_and_missing_commands_are_answered(self):
        c, said = console(Core({}), ["help"])
        self.assertFalse(run(c.handle("hello all")))
        self.assertTrue(run(c.handle("/dance")))
        self.assertTrue(run(c.handle("/who")))
        self.assertTrue(run(c.handle("/resume")))
        self.assertEqual(said, ["No such command: /dance. Type /help for the commands.", CC.NOT_HERE,
                                CC.NOT_HERE])

    def test_a_name_is_needed(self):
        c, said = console(Core({}))
        run(c.handle("/invite"))
        run(c.handle("/accept bad*name"))
        self.assertEqual(said, ["Type /invite NAME.", "Type /accept NAME."])

    def test_handlers_replace_defaults_and_add_quiet_extras(self):
        got = []

        async def mine(cmd):
            got.append(cmd)
        c, said = console(Core({}), ["help", "list"], handlers={"list": mine, "invite": mine})
        run(c.handle("/list"))
        run(c.handle("/invite dan"))
        self.assertEqual([g.name for g in got], ["list", "invite"])
        run(c.handle("/help"))
        self.assertEqual(said, ["/list: your games and open tables", "/help: these commands"])

    def test_say_may_be_a_coroutine_and_lines_wrap(self):
        said = []

        async def say(lines):
            said.extend(lines)
        core = Core({("WHO",): ([T("PLAYER", "dan", "idle=3"), T("PLAYER", "bot1", "idle=0", "bot"),
                                 T("PLAYER", "bot2", "idle=0", "bot"), T("PLAYER", "averyveryverylongname", "idle=9"),
                                 T("TAG", "1")], OK)})
        c = CC.Console(say, core.req, lambda: "ann", ["who"], width=24)
        run(c.handle("/who"))
        self.assertEqual(said, ["Online: dan,", "averyveryverylongname,", "bot1."])

    def test_motd_and_terms(self):
        core = Core({("GET", "motd"): ([T("TEXT", "Hello."), "TEXT", T("TEXT", "Bye.")], OK),
                     ("GET", "terms"): ([T("TEXT", "Be kind.")], OK)})
        c, said = console(core)
        run(c.handle("/motd"))
        self.assertEqual(said[1:4], ["Hello.", "", "Bye."])
        self.assertEqual(core.seen, [("GET", "motd")])
        said.clear()
        run(c.handle("/terms"))
        self.assertEqual(said[1], "Be kind.")
        c, said = console(Core({("GET", "motd"): ([], OK)}))
        run(c.handle("/motd"))
        self.assertEqual(said, ["There is no message of the day."])

    def test_list(self):
        board = [T("EVENT", "3", "1..4", "-"), T("EVENT", "3", "5", "BOARD", "3"), T("W", "1"),
                 T("CLK", "1", "300", "600"), T("S", "dan to move")]
        core = Core({("LIST",): (TABLES, OK), ("EVENTS", "3"): (board, T("OK", "5"))})
        c, said = console(core, kinds=["reversi/1"], label="Reversi")
        run(c.handle("/list"))
        self.assertEqual(core.seen, [("LIST", "game=reversi/1", "clients"), ("EVENTS", "3", "0", "kinds=BOARD")])
        self.assertEqual(said, ["Your Reversi games in progress:", "Table 3 with dan: dan's move, 5m left.",
                                "Your table 6 is open.", "Open tables:",
                                "Table 5: bob is waiting for a player. Type /join 5 to sit down."])

    def test_open_and_close(self):
        seated = []

        async def on_seat(*a):
            seated.append(a)
        core = Core({("NEW",): ([], T("OK", "9")), ("JOIN",): ([], T("OK", "0")), ("LIST",): (TABLES, OK),
                     ("LEAVE",): ([], OK)})
        c, said = console(core, kinds=["reversi/1"], new="standard turn=600", seated=on_seat)
        run(c.handle("/open"))
        self.assertEqual(core.seen[:2], [("NEW", "reversi/1", "standard", "turn=600"), ("JOIN", "9", "0")])
        self.assertEqual(seated, [("9", 0, None, "open")])
        run(c.handle("/close"))
        self.assertIn(("LEAVE", "6"), core.seen)
        self.assertEqual(said[-1], "Your table 6 is closed.")

    def test_invite_makes_a_private_table(self):
        core = Core({("INVITATIONS",): ([], OK), ("LIST",): (TABLES, OK), ("NEW",): ([], T("OK", "9")),
                     ("JOIN",): ([], T("OK", "0")), ("INVITE",): ([], OK)})
        c, said = console(core, kinds=["reversi/1"])
        run(c.handle("/invite bot"))
        self.assertEqual(core.seen[2:], [("NEW", "reversi/1", "standard", "vis=private"), ("JOIN", "9", "0"),
                                         ("INVITE", "9", "bot", "1")])
        self.assertEqual(said, ["You invited the bot to table 9. It will accept in a few seconds."])
        run(c.handle("/invite ann"))
        self.assertEqual(said[-1], "You cannot invite yourself.")

    def test_invite_joins_a_waiting_player_or_takes_their_invitation(self):
        core = Core({("INVITATIONS",): ([], OK), ("LIST",): (TABLES, OK), ("JOIN", "5"): ([], T("OK", "1"))})
        c, said = console(core, kinds=["reversi/1"])
        run(c.handle("/invite bob"))
        self.assertEqual(core.seen[-1], ("JOIN", "5"))
        self.assertEqual(said, ["You sat down at bob's table 5."])
        core = Core({("INVITATIONS",): ([INVITE_DAN], OK), ("JOIN", "4"): ([], T("OK", "1"))})
        c, said = console(core, kinds=["reversi/1"])
        run(c.handle("/invite dan"))
        self.assertEqual(said, ["You sat down at table 4 with dan."])

    def test_accept_and_decline(self):
        ivl = ([INVITE_DAN, T("INVITATION", "8", "checkers/1", "standard", "eve", "open", "seat=1")], OK)
        core = Core({("INVITATIONS",): ivl, ("JOIN", "4"): ([], T("OK", "1")), ("UNINVITE",): ([], OK)})
        c, said = console(core, kinds=["reversi/1"])
        run(c.handle("/accept eve"))                # another game's invitation: not taken here
        self.assertEqual(said[-1], "You have no invitation from eve here.")
        run(c.handle("/decline eve"))               # but it can be refused from here
        self.assertEqual(core.seen[-1], ("UNINVITE", "8", "ann"))
        self.assertEqual(said[-1], "You declined eve's invitation.")
        run(c.handle("/accept DAN"))
        self.assertEqual(core.seen[-2:], [("JOIN", "4"), ("LIST", "table=4", "clients")])
        self.assertEqual(said[-1], "You sat down at table 4 with dan.")


class Resign(unittest.TestCase):
    def core(self):
        return Core({("LIST",): (TABLES, OK), ("RESIGN",): ([], OK)})

    def test_a_second_resign_confirms_the_current_game(self):
        core = self.core()
        c, said = console(core, kinds=["reversi/1"], current=lambda: "3")
        run(c.handle("/resign"))
        self.assertEqual(said, ["Resign table 3? Type /resign again to confirm."])
        self.assertNotIn(("RESIGN", "3"), core.seen)
        run(c.handle("/resign"))
        self.assertEqual(core.seen[-1], ("RESIGN", "3"))
        self.assertEqual(said[-1], "You resigned table 3.")
        run(c.handle("/resign"))                     # asks again: a confirmation is used once
        self.assertEqual(said[-1], "Resign table 3? Type /resign again to confirm.")

    def test_the_ask_lapses_and_yes_resigns_at_once(self):
        core = self.core()
        c, said = console(core, kinds=["reversi/1"])
        run(c.handle("/resign"))
        self.assertEqual(said[-1], "Type /resign TABLE (its number in /list).")
        run(c.handle("/resign 3"))
        c.resign_ask = ("3", c.resign_ask[1] - CC.RESIGN_SECS - 1)       # more than RESIGN_SECS ago
        run(c.handle("/resign 3"))
        self.assertEqual(said[-1], "Resign table 3? Type /resign again to confirm.")
        self.assertNotIn(("RESIGN", "3"), core.seen)
        run(c.handle("/resign #3 yes"))
        self.assertEqual(core.seen[-1], ("RESIGN", "3"))

    def test_only_a_running_game_of_mine_of_this_kind(self):
        core = self.core()
        for tid in ("5", "6", "8", "99"):            # someone else's, open, another kind, none
            c, said = console(core, kinds=["reversi/1"])
            run(c.handle("/resign %s yes" % tid))
            self.assertEqual(said, ["Table %s is not a running game of yours." % tid])
        self.assertFalse([r for r in core.seen if r[0] == "RESIGN"])
        c, said = console(Core({("LIST",): (TABLES, OK),
                                ("RESIGN",): ([], T("ERROR", "NOGAME", "the game is not running"))}),
                          kinds=["reversi/1"])
        run(c.handle("/resign 3 yes"))
        self.assertTrue(said[-1].startswith("Can't resign table 3:"), said)


class Join(unittest.TestCase):
    def test_by_number_or_by_name_without_an_invitation(self):
        seated = []

        async def on_seat(*a):
            seated.append(a)
        core = Core({("INVITATIONS",): ([], OK), ("LIST",): (TABLES, OK), ("JOIN", "5"): ([], T("OK", "1"))})
        c, said = console(core, kinds=["reversi/1"], seated=on_seat)
        run(c.handle("/join 5"))
        self.assertEqual(core.seen[-1], ("JOIN", "5"))
        self.assertEqual(said, ["You sat down at table 5 with bob."])
        self.assertEqual(seated, [("5", 1, "bob", "join")])
        run(c.handle("/join BOB"))
        self.assertEqual(said[-1], "You sat down at table 5 with bob.")

    def test_tables_that_are_not_open_to_me(self):
        core = Core({("INVITATIONS",): ([], OK), ("LIST",): (TABLES, OK)})
        c, said = console(core, kinds=["reversi/1"])
        for arg in ("3", "6", "7", "8", "99"):        # playing, mine, private, another game's, none
            run(c.handle("/join %s" % arg))
        run(c.handle("/join cy"))
        run(c.handle("/join"))
        self.assertFalse([r for r in core.seen if r[0] == "JOIN"])
        self.assertEqual(said[0], "Table 3 has no open seat for you. /list shows the open tables.")
        self.assertEqual(said[-2], "cy is not waiting at an open table. /list shows the open tables.")
        self.assertEqual(said[-1], "Type /join and a table or a name.")

    def test_join_and_accept_are_the_same_for_an_inviter(self):
        ivl = ([INVITE_DAN], OK)
        for word in ("join", "accept"):
            core = Core({("INVITATIONS",): ivl, ("LIST",): (TABLES, OK), ("JOIN", "4"): ([], T("OK", "1"))})
            c, said = console(core, kinds=["reversi/1"])
            run(c.handle("/%s dan" % word))
            self.assertEqual((core.seen[-2:], said), ([("JOIN", "4"), ("LIST", "table=4", "clients")],
                                                      ["You sat down at table 4 with dan."]), word)

    def test_list_without_join_says_to_invite(self):
        tables = CC.parse_tables(TABLES)
        self.assertIn("Table 5: bob is waiting for a player. Invite bob to play there.", CC.open_lines(tables, "ann", False))


class Lines(unittest.TestCase):
    def test_game_lines(self):
        self.assertEqual(CC.game_lines([], "Backgammon"), ["You have no Backgammon games in progress."])
        self.assertEqual(CC.game_lines([], "", entering=True), [])
        self.assertEqual(CC.game_lines([("3", 0, "dan", 0, 90000)], ""),
                         ["Your games in progress:", "Table 3 with dan: your move, 1d 1h left."])
        self.assertEqual(CC.game_lines([("3", 0, "dan and eve", 2, None, "eve")], "Grid Words")[1],
                         "Table 3 with dan and eve: eve's move.")



GM = "with GameMaster 1.0.0 + ParlorNet 0.5 on a Macintosh Plus"
CLIENT_TABLES = [table("4", "reversi/1", "1/2", "open", "dan,-"), T("CLIENT", "0", GM),
                 table("5", "reversi/1", "1/2", "open", "bob,-"), T("CLIENT", "0", "on an Amiga 500"),
                 table("9", "reversi/1", "1/2", "open", "eve,-")]
GAMES = ([T("GAME", "reversi/1", "standard", "Reversi", "2", "2")], OK)


class Clients(unittest.TestCase):
    """What each player plays with (LIST clients, the CLIENT event; docs/protocol.md, Clients and machines)."""

    def test_join_says(self):
        lines = [T("EVENT", "5", "1", "JOIN", "0", "ann"), T("EVENT", "5", "2", "CLIENT", "0", GM),
                 T("EVENT", "5", "3", "JOIN", "1", "bob"), T("EVENT", "5", "4", "START"),
                 T("EVENT", "5", "5", "CLIENT", "1", "with Telnet on a VT100"), T("EVENT", "5", "6", "JOIN", "2", "cy"),
                 T("EVENT", "5", "7", "CLIENT", "2")]
        self.assertEqual(CC.join_says(lines), {0: GM}, "a CLIENT after a later event, or bare, is not a join's")
        self.assertEqual(CC.join_says([T("JOIN", "1", "bob"), T("CLIENT", "1", "on an Amiga 500")]),
                         {1: "on an Amiga 500"})
        self.assertEqual(CC.client_of(["1", "with X"]), (1, "with X"))
        self.assertIsNone(CC.client_of(["1"]), "a bare CLIENT says nothing")

    def test_join_says_reads_the_events_of_the_board_reader(self):
        from adapters.common import parse_events
        events = parse_events([T("EVENT", "5", "1", "JOIN", "0", "ann"), T("EVENT", "5", "2", "CLIENT", "0", GM),
                               T("EVENT", "5", "3", "JOIN", "1", "bob"), T("EVENT", "5", "4", "START")])
        self.assertEqual(CC.join_says(events), {0: GM})

    def test_list_and_tables(self):
        core = Core({("LIST",): (CLIENT_TABLES, OK), ("GAMES",): GAMES})
        c, said = console(core, kinds=["reversi/1"], label="Reversi")
        run(c.handle("/list"))
        self.assertEqual(core.seen[0], ("LIST", "game=reversi/1", "clients"))
        self.assertIn("Table 4: dan (%s) is waiting for a player. Type /join 4 to sit down." % GM, said)
        self.assertIn("Table 9: eve is waiting for a player. Type /join 9 to sit down.", said, "nothing known")
        said.clear()
        run(c.handle("/tables bob"))
        self.assertEqual(core.seen[-2], ("LIST", "player=bob", "clients"))
        self.assertIn("Table 5, Reversi: bob (on an Amiga 500) is waiting. /join 5", said)

    def test_sitting_down_says_what_the_others_play_with(self):
        core = Core({("INVITATIONS",): ([], OK), ("LIST",): (CLIENT_TABLES, OK), ("JOIN",): ([], T("OK", "1"))})
        c, said = console(core, kinds=["reversi/1"])
        run(c.handle("/join 4"))
        self.assertEqual(said[-1], "You sat down at table 4 with dan, who plays %s." % GM)
        run(c.handle("/join 9"))
        self.assertEqual(said[-1], "You sat down at table 9 with eve.")
        run(c.handle("/invite bob"))
        self.assertEqual(said[-1], "You sat down at bob's table 5. bob plays on an Amiga 500.")
        core = Core({("INVITATIONS",): ([INVITE_DAN], OK), ("LIST", "table=4", "clients"): (CLIENT_TABLES[:2], OK),
                     ("JOIN", "4"): ([], T("OK", "1"))})
        c, said = console(core, kinds=["reversi/1"])
        run(c.handle("/accept dan"))
        self.assertEqual(said, ["You sat down at table 4 with dan, who plays %s." % GM])

    def test_narrow_console_wraps(self):
        core = Core({("INVITATIONS",): ([], OK), ("LIST",): (CLIENT_TABLES, OK), ("JOIN",): ([], T("OK", "1"))})
        said = []
        c = CC.Console(said.extend, core.req, "ann", CC.NAMES, kinds=["reversi/1"], width=30)
        run(c.handle("/join 4"))
        self.assertTrue(all(len(l) <= 30 for l in said), said)
        self.assertIn("Macintosh Plus.", " ".join(said))


class Lists(unittest.TestCase):
    """A command reads the whole list it asks for."""

    def test_more_is_asked_for_until_the_list_ends(self):
        core = Core({("LIST",): [([TABLES[1], T("TAG", "4"), T("MORE", "1")], T("MORE", "1")), ([TABLES[4]], OK)],
                     ("MORE",): ([TABLES[4]], OK)})
        data, final = run(CC.read_list(core.req, "LIST", "clients"))
        self.assertEqual((data, final), ([TABLES[1], TABLES[4]], OK))
        self.assertEqual(core.seen, [("LIST", "clients"), ("MORE",)])

    def test_a_reply_that_came_whole_has_its_control_lines_taken_out(self):
        core = Core({("LIST",): ([TABLES[1], T("TAG", "4"), T("MORE", "1"), TABLES[4]], OK)})
        data, final = run(CC.read_list(core.req, "LIST"))
        self.assertEqual((data, final), ([TABLES[1], TABLES[4]], OK))
        self.assertEqual(core.seen, [("LIST",)])

    def test_a_command_reads_every_part(self):
        core = Core({("LIST",): ([TABLES[1], T("TAG", "2"), T("MORE", "1")], T("MORE", "1")),
                     ("MORE",): ([TABLES[4]], OK), ("GAMES",): GAMES})
        c, said = console(core, kinds=["reversi/1", "checkers/1"])
        run(c.handle("/tables bob"))
        self.assertEqual([r[0] for r in core.seen], ["LIST", "MORE", "GAMES"])
        self.assertEqual(len([l for l in said if l.startswith("Table")]), 2)


class Reading(unittest.TestCase):
    """The parsers of parlord/replies.py on the lines of the new protocol."""

    def test_a_table_line_with_bots_privacy_and_clients(self):
        rows = [table("12", "reversi/1", "2/2", "playing", "ann,bot", "vis=private", "bot=1", "integrity=false"),
                T("CLIENT", "0", GM), T("TAG", "3"), T("MORE", "4"), table("13", "reversi/1", "1/3", "open", "bot,-,-",
                                                                           "bot=0")]
        a, b = replies.parse_tables(rows)
        self.assertEqual((a["id"], a["key"], a["rules"], a["filled"], a["seats"], a["status"]),
                         ("12", "reversi/1", "standard", 2, 2, "playing"))
        self.assertEqual((a["seated"], a["names"], a["seat_of"], a["turn"]), (["ann", "bot"], ["ann", "bot"],
                                                                              {"ann": 0, "bot": 1}, 600))
        self.assertEqual((a["vis"], a["bots"], a["clients"]), ("private", {1}, {0: GM}))
        self.assertEqual((b["vis"], b["bots"], b["names"], b["clients"]), ("public", {0}, ["bot"], {}))
        self.assertTrue(replies.bot_waits(b))
        self.assertFalse(replies.bot_waits(a))

    def test_a_game_name_with_a_space_is_one_field(self):
        got = replies.parse_games([T("GAME", "gridwords/1", "standard", "Grid Words", "2", "4", "staged"),
                                   T("GAME", "mancala/1", "kalah", "Mancala", "2", "2")])
        self.assertEqual(got[0], {"key": "gridwords/1", "rules": "standard", "name": "Grid Words", "min": 2,
                                  "max": 4})
        self.assertEqual(got[1]["name"], "Mancala")

    def test_players_with_a_bot_and_idle_seconds(self):
        lines = [T("PLAYER", "ann", "idle=2"), T("PLAYER", "bot1", "idle=0", "bot"), T("PLAYER", "Cy Dee", "idle=75"),
                 T("TAG", "9")]
        self.assertEqual(replies.parse_players(lines), [("ann", False), ("bot1", True), ("Cy Dee", False)])
        self.assertEqual(replies.parse_idle(lines), {"ann": 2, "bot1": 0, "cy dee": 75})

    def test_an_invitation_with_a_seat_and_without(self):
        lines = [T("INVITATION", "4", "reversi/1", "standard", "dan", "open", "seat=1"),
                 T("INVITATION", "6", "reversi/1", "standard", "eve", "open", "")]
        a, b = replies.parse_invites(lines)
        self.assertEqual((a["id"], a["key"], a["from"], a["status"], a["seat"]), ("4", "reversi/1", "dan", "open", 1))
        self.assertEqual((b["from"], b["seat"]), ("eve", -1))

    def test_a_profile_with_a_hidden_field_and_the_privacy_options(self):
        lines = [T("PROFILE", "NAME", "ann"), T("PROFILE", "PREFERRED", "a Macintosh Plus"),
                 T("PROFILE", "invites.known", "off"), T("PROFILE", "stats.hidden", "on"), T("PROFILE", "HIDDEN"),
                 T("PROFILE", "SCORE", "12", "3", "1", "2", "1", "4"), T("PROFILE", "GAME", "reversi/1", "5"),
                 T("PROFILE", "PROGRAM", "3", "GameMaster 1.0.0"), T("PROFILE", "MACHINE", "2", "Macintosh Plus")]
        prof = replies.parse_profile(lines)
        self.assertEqual((prof["name"], prof["pref"], prof["hidden"]), ("ann", "a Macintosh Plus", True))
        self.assertEqual((prof["games"], prof["progs"], prof["machs"]), ([("reversi/1", 5)],
                                                                         [("GameMaster 1.0.0", 3)],
                                                                         [("Macintosh Plus", 2)]))
        self.assertEqual(prof["score"], {"points": 12, "wins": 3, "draws": 1, "losses": 2, "resigns": 1, "rank": 4})
        self.assertEqual(replies.parse_privacy(lines), {"invites.known": False, "stats.hidden": True})
        other = replies.parse_profile([T("PROFILE", "NAME", "bob"), T("PROFILE", "HIDDEN")])
        self.assertEqual((other["hidden"], other["score"]), (True, None))
        unranked = replies.parse_profile([T("PROFILE", "SCORE", "0", "0", "0", "0", "0", "-")])
        self.assertIsNone(unranked["score"]["rank"])

    def test_top_time_and_text(self):
        top = replies.parse_top([T("RANK", "1", "ann", "30", "9", "1", "2", "0"), T("RANK", "2", "bob", "20", "6", "2",
                                                                                  "3", "1")])
        self.assertEqual([(r["rank"], r["name"], r["points"], r["resigns"]) for r in top],
                         [(1, "ann", 30, 0), (2, "bob", 20, 1)])
        tim = T("TIME", "754", "2026-11-30T21:05:33Z", "left=unl", "call=3780", "month=unl")
        self.assertEqual(replies.parse_tim([tim]), (754, "2026-11-30T21:05:33Z", None, 3780, None))
        self.assertIsNone(replies.parse_tim(["TIME 754 2026-11-30T21:05:33Z left=unl call=unl month=unl"]))
        self.assertEqual(replies.parse_text([T("TEXT", "a b"), "TEXT", T("TEXT", "c")]), ["a b", "", "c"])

    def test_final_lines(self):
        self.assertTrue(replies.is_ok(T("OK", "5")))
        self.assertFalse(replies.is_ok(T("ERROR", "OK")))
        self.assertEqual(replies.err_code(T("ERROR", "NOPLAYER", "there is no player by that name")), "NOPLAYER")
        self.assertEqual(replies.err_text(T("ERROR", "NOPLAYER", "there is no player by that name")), "there is no player by that name")
        self.assertEqual(replies.ok_fields(T("OK", "offline")), ["offline"])

    def test_client_lines(self):
        self.assertEqual(replies.parse_client(T("CLIENT", "1", GM)), (1, GM))
        self.assertIsNone(replies.parse_client(T("CLIENT", "1")))
        self.assertEqual(replies.parse_clients([T("S", "x"), T("CLIENT", "0", "a"), T("CLIENT", "1", "b c")]),
                         {0: "a", 1: "b c"})

    def test_pending_invitations_from_events(self):
        lines = [T("EVENT", "5", "1..2", "-"), T("EVENT", "5", "3", "INVITE", "-", "bob"),
                 T("EVENT", "5", "4", "INVITE", "1", "cy"), T("EVENT", "5", "5", "INVITE", "-", "dee"),
                 T("EVENT", "5", "6", "UNINVITE", "-", "bob", "withdrawn"), T("EVENT", "5", "7", "JOIN", "1", "cy")]
        texts = replies.event_texts(lines)
        self.assertEqual(texts[0], T("INVITE", "-", "bob"))
        self.assertEqual(len(texts), 5)
        self.assertEqual(replies.pending_invites(texts), ["dee"])

    def test_the_newest_board_and_its_clock(self):
        lines = [T("EVENT", "5", "2", "BOARD"), T("EVENT", "5", "9", "NEXT", "1"),
                 T("EVENT", "5", "10", "BOARD", "3"), T("W", "0"), T("CLK", "1", "88", "600"), T("S", "go"),
                 T("EVENT", "5", "11", "CHAT", "0", "hi")]
        body = replies.newest_board(lines)
        self.assertEqual(body, [T("W", "0"), T("CLK", "1", "88", "600"), T("S", "go")])
        self.assertEqual(replies.parse_clock(body), (1, 88))
        self.assertEqual(replies.parse_clock([T("W", "-1")]), (-1, None))
        self.assertIsNone(replies.newest_board([T("EVENT", "5", "1..4", "-")]))


class Commands(unittest.TestCase):
    """The commands that send a request of their own, written as the fields."""

    def test_who_name_asks_for_the_profile_and_the_idle_time(self):
        core = Core({("PROFILE", "bob"): ([T("PROFILE", "NAME", "Bob"), T("PROFILE", "PREFERRED", "a Mac Plus")], OK),
                     ("WHO",): ([T("PLAYER", "Bob", "idle=725")], OK), ("LIST",): ([], OK)})
        c, said = console(core)
        run(c.handle("/who bob"))
        self.assertEqual(core.seen[:2], [("PROFILE", "bob"), ("WHO", "prefix=Bob")])
        self.assertEqual(said, ["Bob: idle 12m, plays on a Mac Plus.", "Bob sits at no table."])
        core = Core({("PROFILE", "zed"): ([], T("ERROR", "NOPLAYER", "there is no player by that name"))})
        c, said = console(core)
        run(c.handle("/who zed"))
        self.assertEqual(said, ["No player called zed."])

    def test_top_and_score(self):
        rank = [T("RANK", "1", "ann", "30", "9", "1", "2", "0"), T("RANK", "2", "bob", "20", "6", "2", "3", "1")]
        core = Core({("TOP",): (rank, T("OK", "2")),
                     ("PROFILE", "bob"): ([T("PROFILE", "NAME", "bob"),
                                           T("PROFILE", "SCORE", "20", "6", "2", "3", "1", "2")], OK)})
        c, said = console(core)
        run(c.handle("/top"))
        self.assertEqual(core.seen[0], ("TOP", "5"))
        self.assertEqual(said[0], "Top: 1 ann 30, 2 bob 20.")
        run(c.handle("/score bob"))
        self.assertEqual(said[-1], "bob: 20 points: 6 wins, 2 draws, 3 losses, 1 resigned, number 2.")
        c, said = console(Core({("TOP",): ([], T("ERROR", "NOSCORES", "this parlor shows no scores"))}))
        run(c.handle("/top"))
        self.assertEqual(said, [CC.NO_SCORES])
        hidden = Core({("PROFILE",): ([T("PROFILE", "NAME", "dan"), T("PROFILE", "HIDDEN")], OK)})
        c, said = console(hidden)
        run(c.handle("/score dan"))
        self.assertEqual(said, ["dan does not show their score."])

    def test_privacy_reads_and_sets_the_options_with_profile(self):
        before = [T("PROFILE", "NAME", "ann"), T("PROFILE", "invites.known", "off"),
                  T("PROFILE", "stats.hidden", "off")]
        after = [T("PROFILE", "NAME", "ann"), T("PROFILE", "invites.known", "off"),
                 T("PROFILE", "stats.hidden", "on")]
        core = Core({("PROFILE", "SET"): ([], OK), ("PROFILE",): [(before, OK), (before, OK), (after, OK), (after, OK)]})
        c, said = console(core)
        run(c.handle("/privacy"))
        self.assertEqual(said[:2], ["Anyone can invite you.",
                                    "Other players can see your score, counts and rank."])
        self.assertEqual(said[2], "Type /privacy to see them, /privacy invites known or anyone, or /privacy stats "
                         "hidden or shown.")
        said.clear()
        run(c.handle("/privacy stats hidden"))
        self.assertEqual(core.seen[1:], [("PROFILE",), ("PROFILE", "SET", "stats.hidden", "on"), ("PROFILE",)])
        self.assertEqual(said, ["Anyone can invite you.",
                                "No other player can see your score, counts or rank."])
        said.clear()
        run(c.handle("/privacy mail on"))             # the server offers no mail option
        self.assertTrue(said[0].startswith("Type /privacy to see them"))

    def test_say_uses_chat_and_cuts_the_line(self):
        core = Core({("CHAT",): ([], OK)})
        c, said = console(core, current=lambda: "12")
        run(c.handle("/say good luck"))
        self.assertEqual(core.seen, [("CHAT", "12", "good luck")])
        run(c.handle("/say " + "word " * 30))
        sent = "\t".join(core.seen[-1])
        self.assertLessEqual(len(sent), 127)
        self.assertTrue(sent.startswith("CHAT\t12\tword word"))
        c, said = console(Core({("CHAT",): ([], T("ERROR", "CHATOFF", "chat is off here"))}), current=lambda: "12")
        run(c.handle("/say hi"))
        self.assertEqual(said, ["Your line was not said at table 12. Chat is off here."])

    def test_phrases_read_chatmode(self):
        core = Core({("CHATMODE",): ([T("CHATMODE", "MODE", "preset"), T("CHATMODE", "1", "Good game"),
                                      T("CHATMODE", "2", "Well played")], T("OK", "2"))})
        c, said = console(core)
        run(c.handle("/phrases"))
        self.assertEqual(core.seen, [("CHATMODE",)])
        self.assertIn("Good game", " ".join(said))
        c, said = console(Core({("CHATMODE",): ([T("CHATMODE", "MODE", "open")], T("OK", "0"))}))
        run(c.handle("/phrases"))
        self.assertTrue(said[0].startswith("Chat here is free"))

    def test_report_names_a_player_and_sends_the_long_rest_first(self):
        core = Core({("PROFILE", "dan"): ([T("PROFILE", "NAME", "dan")], OK),
                     ("PROFILE", "the"): ([], T("ERROR", "NOPLAYER", "there is no player by that name")),
                     ("REPORT",): ([], OK), ("REPORTTEXT",): ([], OK)})
        c, said = console(core, current=lambda: "7")
        run(c.handle("/report dan, rude"))
        self.assertEqual(core.seen[-1], ("REPORT", "7", "dan", "rude"))
        self.assertEqual(said[-1], "Your report was sent.")
        run(c.handle("/report the board is broken"))
        self.assertEqual(core.seen[-1], ("REPORT", "7", "", "the board is broken"))
        run(c.handle("/report dan"))
        self.assertEqual(core.seen[-1], ("REPORT", "7", "dan"))
        core = Core({("REPORT",): ([], OK)})
        c, said = console(core)
        run(c.handle("/report"))
        self.assertEqual(core.seen, [("REPORT", "-")])
        core = Core({("PROFILE",): ([], T("ERROR", "NOPLAYER", "there is no player by that name")),
                     ("REPORT",): ([], OK), ("REPORTTEXT",): ([], OK)})
        c, said = console(core, current=lambda: "7")
        run(c.handle("/report " + " ".join(["words"] * 30)))
        kinds = [r[0] for r in core.seen if r[0] != "PROFILE"]
        self.assertEqual(kinds[-1], "REPORT")
        self.assertEqual(set(kinds[:-1]), {"REPORTTEXT"})
        self.assertTrue(all(len("\t".join(r)) <= 127 for r in core.seen), core.seen)
        sent = " ".join([core.seen[-1][-1]] + [r[1] for r in core.seen if r[0] == "REPORTTEXT"])
        self.assertEqual(len(sent.split()), 30)

    def test_ignore_commands(self):
        core = Core({("IGNORE", "ADD", "dan"): ([], T("OK", "Dan")), ("IGNORE", "ADD", "ann"):
                     ([], T("ERROR", "SELF", "you cannot ignore yourself")),
                     ("IGNORE", "DELETE"): ([], T("ERROR", "NOIGNORE", "that player is not on your list")),
                     ("IGNORE", "LIST"): ([T("IGNORE", "Dan"), T("IGNORE", "eve")], T("OK", "2"))})
        c, said = console(core)
        run(c.handle("/ignore dan"))
        self.assertTrue(said[-1].startswith("You ignore Dan now."))
        run(c.handle("/ignore ann"))
        self.assertEqual(said[-1], "You cannot ignore yourself.")
        run(c.handle("/unignore dan"))
        self.assertEqual(said[-1], "You do not ignore dan.")
        run(c.handle("/ignored"))
        self.assertEqual(said[-1], "You ignore 2 players: Dan and eve.")

    def test_uninvite_and_resign_use_their_own_names(self):
        core = Core({("UNINVITE",): ([], OK)})
        c, said = console(core, current=lambda: "7")
        run(c.handle("/uninvite bob"))
        self.assertEqual(core.seen, [("UNINVITE", "7", "bob")])
        self.assertEqual(said, ["You withdrew bob's invitation."])

    def test_there_is_no_note_command(self):
        self.assertNotIn("note", CC.NAMES)
        self.assertEqual(CC.parse("/note hi"), CC.Command("unknown", ["note"], "/note hi"))
        self.assertFalse(hasattr(CC, "note_lines"))
        self.assertNotIn("/note", " ".join(CC.help_lines(CC.NAMES)))

    def test_time_reads_the_time_line(self):
        tim = T("TIME", "754", "2026-11-30T21:05:33Z", "left=unl", "call=3780", "month=unl")
        c, said = console(Core({("TIME",): ([tim], OK)}))
        run(c.handle("/time"))
        self.assertEqual(said, ["Signed in 12:34. The time is 21:05 UTC.", "This call has 63 minutes left."])


if __name__ == "__main__":
    unittest.main()
