"""Telnet's lobby offers a way out and private tables. The lobby's keys line and help say how to sign out, and every
screen of the lobby leads to it: the plain lobby takes the words quit, bye, logout, exit and logoff at its prompt
and at every question it asks, and the full screen has the Q key and the same words after a slash. The new-table
questions end with who can sit down, public or private, and a private table (NEW ... vis=private) is listed only
to the players invited to it (docs/protocol.md, Invitations and private tables)."""
import asyncio
import os
import re
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from adapters import telnet as T  # noqa: E402
from test_adapters import FakeCore, FakeIO, LONG, LineIO, TABS, TelnetBase, Client, row  # noqa: E402

GAMES = [row("GAME", "reversi/1", "standard", "Reversi", 2, 2), row("GAME", "backgammon/1", "standard", "Backgammon", 2, 2)]
MINE = row("TABLE", 7, "reversi/1", "standard", "1/2", "open", "%s,-" % LONG, "turn=86400", "vis=private")
THEIRS = row("TABLE", 8, "reversi/1", "standard", "1/2", "open", "walt,-", "turn=86400", "vis=private")
PUBLIC = row("TABLE", 9, "reversi/1", "standard", "1/2", "open", "wanda,-", "turn=86400")


class Core(FakeCore):
    """The fake core, with the invitations given and the invite answers told to say NOPLAYER."""
    GAMES = GAMES

    def __init__(self, tabs, invites=(), no_player=False):
        FakeCore.__init__(self, tabs)
        self.invites, self.no_player = list(invites), no_player

    async def req(self, *fields):
        if fields[0] == "INVITATIONS":
            return list(self.invites), "OK"
        if fields[0] == "NEW":
            self.reqs.append(" ".join(str(f) for f in fields))
            return [], "OK\t7"
        if fields[0] == "INVITE" and self.no_player:
            self.reqs.append(" ".join(str(f) for f in fields))
            return [], "ERROR\tNOPLAYER\tthere is no such player"
        return await FakeCore.req(self, *fields)


def ansi_menu(keys=(), tabs=TABS, **kw):
    io = FakeIO("pc", list(keys))
    s = T.Session(io, Core(tabs, **kw), "pc", LONG)
    m = T.AnsiMenu(s)
    asyncio.run(m.load())
    return m


def plain_menu(lines=(), tabs=TABS, **kw):
    io = LineIO("plain", list(lines))
    io.out = []
    io.write = io.out.append
    io.flush = lambda: _done()
    s = T.Session(io, Core(tabs, **kw), "plain", LONG)
    asyncio.run(s.load())
    return T.PlainMenu(s)


async def _done():
    return None


def shown(m):
    return "\n".join("\n".join(s) for s in m.io.screens)


def written(m):
    return "".join(m.io.out)


def signed_out(m):
    return "COMMAND YES /quit" in m.s.core.reqs


class FullScreenWayOut(unittest.TestCase):
    """The full-screen lobby: Q, and the words after a slash, ask to sign out, and every box leads back to it."""

    def test_the_keys_line_offers_it(self):
        for moves in ("arrows", "ijkl", "esdf", "wasd", "hjkl"):
            io = FakeIO("pc", [])
            s = T.Session(io, Core(TABS), "pc", LONG, moves)
            m = T.AnsiMenu(s)
            asyncio.run(m.load())
            bar = m.screen()[0].lines()[23]
            self.assertIn("Q sign out", bar, moves)

    def test_q_asks_and_yes_signs_out(self):
        m = ansi_menu(["y"])
        self.assertEqual(asyncio.run(m.on_key("q")), "quit")
        self.assertIn("Sign out?", shown(m))
        self.assertIn("Your games go on without you.", shown(m))
        self.assertTrue(signed_out(m))

    def test_q_with_a_capital_and_a_click(self):
        m = ansi_menu(["y"])
        self.assertEqual(asyncio.run(m.on_key("Q")), "quit")
        m = ansi_menu(["y"])
        x, y = next((r.index("Q sign out"), n) for n, r in enumerate(m.screen()[0].lines()) if "Q sign out" in r)
        asyncio.run(m.show(full=True))
        self.assertEqual(asyncio.run(m.on_key(("CLICK", x, y))), "quit")
        self.assertTrue(signed_out(m))

    def test_no_and_esc_stay(self):
        for answer in ("n", "ESC"):
            m = ansi_menu([answer])
            self.assertIsNone(asyncio.run(m.on_key("q")))
            self.assertFalse(signed_out(m), answer)

    def test_the_words_after_a_slash(self):
        for word in ("quit", "q", "bye", "logout", "exit", "logoff", "QUIT"):
            m = ansi_menu(["y"])
            self.assertEqual(asyncio.run(m.command("/" + word)), "quit", word)
            self.assertTrue(signed_out(m), word)
            m = ansi_menu(["y"])
            self.assertEqual(asyncio.run(m.command(word)), "quit", word)

    def test_a_name_after_the_word_is_no_sign_out(self):
        m = ansi_menu(["x"])
        asyncio.run(m.command("/who exit"))
        self.assertFalse(signed_out(m))
        self.assertNotIn("Sign out?", shown(m))

    def test_the_command_line_runs_it(self):
        m = ansi_menu(["/", "b", "y", "e", "ENTER", "y"])
        out = []

        async def go():
            while m.io.keys:
                out.append(await m.on_key(await m.io.readkey()))
        asyncio.run(go())
        self.assertIn("quit", out)
        self.assertTrue(signed_out(m))

    def test_every_box_goes_back_to_the_lobby_where_q_signs_out(self):
        """Help, the new-table questions, the player's name, a list box and the sign-out question itself: each
        is closed with Esc (or any key, for a box that only shows words), and Q then signs out."""
        keys = (["?", "ESC"]                                    # help, page 1
                + ["?", " ", "ESC"]                             # help, page 2
                + ["n", "ESC"]                                  # the game picker
                + ["n", "ENTER", "ESC"]                         # the time per turn
                + ["n", "ENTER", "ENTER", "ESC"]                # who can sit down
                + ["n", "ENTER", "ENTER", "ENTER", "ESC"]       # whom to play
                + ["n", "ENTER", "ENTER", "ENTER", "DOWN", "DOWN", "ENTER", "ESC"]     # the player's name
                + ["/"] + list("who") + ["ENTER", "x"]          # a list box
                + ["/"] + list("password") + ["ENTER", "ESC"]   # the password box
                + ["q", "n"]                                    # signing out, and saying no
                + ["q", "y"])
        m = ansi_menu(keys)
        asyncio.run(m.run())                                    # it returns when the player signs out
        text = shown(m)
        for want in ("Lobby help", "Which game do you want to play?", "How long is each turn?",
                     "Who can sit down at this table?", "Whom do you want to play?", "Sign out?"):
            self.assertIn(want, text)
        self.assertEqual([r for r in m.s.core.reqs if r.startswith("NEW")], [], "nothing was opened")
        self.assertEqual(m.s.core.reqs.count("COMMAND YES /quit"), 1)

    def test_the_help_says_how(self):
        m = ansi_menu(["ESC"])
        asyncio.run(m.help())
        text = shown(m)
        self.assertIn("Q signs you out, after asking first.", text)
        self.assertIn("Lobby help, page 1 of 2", text)

    def test_help_loses_no_line(self):
        """Each page fits its box with the movement letters' two lines too, so no line is cut off."""
        for page in T.LOBBY_HELP:
            self.assertLessEqual(len(page) + 2, T.HELP_ROWS)
            for line in page:
                self.assertLessEqual(len(line), 70, line)
        text = "\n".join("\n".join(page) for page in T.LOBBY_HELP)
        for want in ("Q signs you out", "/quit does what Q does. /bye, /logout and /exit do the same."):
            self.assertIn(want, text)
        m = ansi_menu([" ", "ESC"])
        asyncio.run(m.help())
        self.assertIn("/exit do the same.", shown(m))


class PlainWayOut(unittest.TestCase):
    """The plain lobby: the words work at its prompt and at every question, and the lobby says so."""

    def run_lines(self, lines, **kw):
        m = plain_menu(lines, **kw)
        try:
            asyncio.run(m.run())                                # it returns when the player signs out
        except EOFError:                                        # or the lines run out
            pass
        return m

    def test_the_lobby_says_how(self):
        m = plain_menu(["quit", "y"])
        asyncio.run(m.run())
        self.assertIn("Type quit to sign out.", written(m))
        for line in written(m).split("\n"):
            self.assertLessEqual(len(line), 79, line)

    def test_each_word_at_the_prompt(self):
        for word in ("quit", "q", "bye", "logout", "exit", "logoff", "/quit", "/bye", "QUIT"):
            m = self.run_lines([word, "y"])
            self.assertIn("Sign out? Your games go on without you. Type Y for yes, or N for no.", written(m), word)
            self.assertTrue(signed_out(m), word)

    def test_no_goes_on(self):
        m = self.run_lines(["quit", "n", "bye", "y"])
        self.assertEqual(m.s.core.reqs.count("COMMAND YES /quit"), 1)
        self.assertEqual(written(m).count("Sign out?"), 2)

    def test_at_each_question_of_a_new_table(self):
        for lines in (["open", "quit", "y"],                                # which game
                      ["open", "", "bye", "y"],                             # the time per turn
                      ["open", "", "", "logout", "y"],                      # who can sit down
                      ["/machine", "exit", "y"]):                           # the machine
            m = self.run_lines(lines)
            self.assertTrue(signed_out(m), lines)
            self.assertEqual([r for r in m.s.core.reqs if r.startswith("NEW")], [], lines)

    def test_at_the_question_whom_to_play(self):
        m = plain_menu(["quit"])
        with self.assertRaises(T.SignOutAsked):
            asyncio.run(m.new(["reversi", "1d", "public"], whom=None))

    def test_at_an_invitation(self):
        inv = [row("INVITATION", 12, "reversi/1", "standard", "ann", "waiting")]
        m = self.run_lines(["quit", "y"], invites=inv)
        self.assertIn("ann invites you to play Reversi at table 12.", written(m))
        self.assertTrue(signed_out(m))

    def test_q_is_a_word_only_at_the_prompt(self):
        m = plain_menu(["open", "q", "quit", "y"])
        asyncio.run(m.run())
        self.assertIn("There is no game called q here.", written(m))
        self.assertTrue(signed_out(m))

    def test_the_sign_out_question_takes_only_yes_and_no(self):
        m = self.run_lines(["quit", "quit", "y"])
        self.assertEqual(written(m).count("Sign out?"), 1)
        self.assertIn("No such command", written(m), "the second quit was the lobby's own line again")
        self.assertEqual(m.s.core.reqs.count("COMMAND YES /quit"), 0)

    def test_help_says_how(self):
        text = "\n".join(T.PLAIN_LOBBY_HELP)
        self.assertIn("/quit signs you out, after asking first. /bye, /logout and /exit do the", text)
        for line in T.PLAIN_LOBBY_HELP:
            self.assertLessEqual(len(line) + 1, 79, line)


class NewTableQuestion(unittest.TestCase):
    """The new-table questions end with who can sit down. Anyone is the default, as on the web page."""

    def new(self, mode, args, keys, whom="anyone", **kw):
        io = (LineIO if mode == "plain" else FakeIO)(mode, list(keys))
        io.out = []
        if mode == "plain":
            io.write = io.out.append
            io.flush = lambda: _done()
        core = Core(TABS, **kw)
        s = T.Session(io, core, mode, LONG)
        menu = (T.PlainMenu if mode == "plain" else T.AnsiMenu)(s)
        asyncio.run(s.load())
        try:
            asyncio.run(menu.new(args, whom=whom))
        except EOFError:
            pass
        return core.reqs, ("".join(io.out) if mode == "plain" else "\n".join("\n".join(x) for x in io.screens))

    def made(self, reqs):
        return [r for r in reqs if r.startswith("NEW ")]

    def test_the_full_screen_question_and_its_default(self):
        reqs, text = self.new("pc", ["reversi"], ["ENTER", "ENTER"])
        self.assertIn("Who can sit down at this table?", text)
        self.assertIn("Anyone  (default)", text)
        self.assertIn("Players you invite", text)
        self.assertEqual(self.made(reqs), ["NEW reversi/1 standard turn=1d"])

    def test_the_full_screen_private_choice(self):
        reqs, _ = self.new("pc", ["reversi"], ["ENTER", "DOWN", "ENTER"])
        self.assertEqual(self.made(reqs), ["NEW reversi/1 standard turn=1d vis=private"])
        self.assertFalse([r for r in reqs if r.startswith("INVITE")], "nobody is invited yet")
        reqs, _ = self.new("pc", ["reversi"], ["ENTER", "2", "ENTER"])       # the number picks too
        self.assertEqual(self.made(reqs), ["NEW reversi/1 standard turn=1d vis=private"])

    def test_esc_cancels(self):
        reqs, _ = self.new("pc", ["reversi"], ["ENTER", "ESC"])
        self.assertEqual(self.made(reqs), [])

    def test_the_plain_question(self):
        reqs, text = self.new("plain", ["reversi"], ["", ""])
        self.assertIn("Who can sit down? Type 1 or 2 [1]: ", text)
        self.assertIn("1  Anyone can sit down at the table.", text)
        self.assertIn("2  Players you invite can sit down. The table is private.", text)
        self.assertEqual(self.made(reqs), ["NEW reversi/1 standard turn=1d"])
        for answer in ("2", "private", "Private"):
            reqs, _ = self.new("plain", ["reversi"], ["", answer])
            self.assertEqual(self.made(reqs), ["NEW reversi/1 standard turn=1d vis=private"], answer)
        for answer in ("1", "anyone", "public"):
            reqs, _ = self.new("plain", ["reversi"], ["", answer])
            self.assertEqual(self.made(reqs), ["NEW reversi/1 standard turn=1d"], answer)
        reqs, text = self.new("plain", ["reversi"], ["", "3"])
        self.assertEqual(self.made(reqs), [])
        self.assertIn("Type 1 or 2.", text)

    def test_typed_words_answer_it(self):
        reqs, text = self.new("pc", ["reversi", "1h", "private"], [])
        self.assertEqual(self.made(reqs), ["NEW reversi/1 standard turn=1h vis=private"])
        self.assertNotIn("Who can sit down", text)
        reqs, _ = self.new("pc", ["reversi", "1h", "public"], [])
        self.assertEqual(self.made(reqs), ["NEW reversi/1 standard turn=1h"])

    def test_a_private_table_for_the_bot_or_a_player(self):
        reqs, text = self.new("pc", ["reversi"], ["ENTER", "DOWN", "ENTER", "ENTER"], whom=None)
        self.assertIn("Reversi against the bot", text)
        self.assertIn("Reversi, and invite someone later", text)
        self.assertEqual(self.made(reqs), ["NEW reversi/1 standard turn=1d vis=private"])
        self.assertIn("INVITE 7 bot", reqs)
        reqs, _ = self.new("pc", ["reversi"], ["ENTER", "DOWN", "ENTER", "DOWN", "DOWN", "ENTER"] + list("dan") + ["ENTER"],
                           whom=None)
        self.assertEqual(self.made(reqs), ["NEW reversi/1 standard turn=1d vis=private"])
        self.assertIn("INVITE 7 dan", reqs)
        reqs, text = self.new("plain", ["reversi"], ["", "2", ""], whom=None)
        self.assertIn("or Enter to invite someone later: ", text)
        self.assertFalse([r for r in reqs if r.startswith("INVITE")])
        reqs, text = self.new("plain", ["reversi"], ["", "1", ""], whom=None)
        self.assertIn("or Enter to play anyone: ", text)

    def test_a_public_table_still_asks_whom_as_before(self):
        reqs, text = self.new("pc", ["reversi"], ["ENTER", "ENTER", "ENTER"], whom=None)
        self.assertIn("Reversi with anyone who joins", text)
        self.assertNotIn("invite someone later", text)

    def test_a_name_with_no_player(self):
        reqs, _ = self.new("plain", ["reversi"], ["", "2", "dan"], whom=None, no_player=True)
        self.assertIn("INVITE 7 dan", reqs)

    def test_the_no_player_words(self):
        io = LineIO("plain", ["", "2", "dan"])
        io.out = []
        io.write = io.out.append
        io.flush = lambda: _done()
        s = T.Session(io, Core(TABS, no_player=True), "plain", LONG)
        menu = T.PlainMenu(s)
        asyncio.run(s.load())
        try:
            asyncio.run(menu.new(["reversi"], whom=None))
        except EOFError:
            pass
        self.assertIn("There is no player called dan, so table 7 is ready for you to invite someone.", "".join(io.out))


class PrivateTablesInTheLists(unittest.TestCase):
    """What the lobby says about a private table of yours, and one you are invited to."""

    def test_the_full_screen_lobby(self):
        m = ansi_menu([], tabs=[MINE, THEIRS, PUBLIC])
        text = "\n".join(m.screen()[0].lines())
        self.assertIn("private, waiting", text)
        self.assertIn("private, open", text)
        mine = next(i for i, it in enumerate(m.items) if it[0] == "table" and it[1]["id"] == "7")
        m.sel = mine
        self.assertEqual(m.describe(), "Table 7 is private. Press Enter to go back to it and invite a player.")
        self.assertLessEqual(len(m.describe()), 78)

    def test_the_plain_lobby(self):
        m = plain_menu([], tabs=[MINE, THEIRS, PUBLIC])
        asyncio.run(m.relist())
        text = written(m)
        self.assertIn("private, waiting", text)
        self.assertRegex(text, r"  8  Reversi +walt +1 day a turn +/join 8 \(private\)")
        self.assertRegex(text, r"  9  Reversi +wanda +1 day a turn +/join 9\n")

    def test_the_waiting_sentence(self):
        from adapters.games.reversi import PlainScreen

        class Sess:
            core, io, name = None, None, "ann"
        g = PlainScreen.__new__(PlainScreen)
        T.GameBase.__init__(g, Sess(), "7", "reversi/1", 0)
        g.names = ["ann", "-"]
        self.assertEqual(g.waiting_sentence(), "Waiting for a second player. Type /invite bot to play the bot.")
        g.private = True
        self.assertEqual(g.waiting_sentence(), "Waiting for a second player. Type /invite and a name to invite a player.")
        self.assertLessEqual(len(g.waiting_sentence()), 78)
        self.assertEqual(g.plain_waiting(), ["", g.waiting_sentence(), "You can invite the bot too. Type /invite bot.",
                                             "Type /leave to go back to the lobby. The table stays open."])
        g.me = -1
        self.assertEqual(g.waiting_sentence(), "Waiting for a second player.")


class Live(TelnetBase):
    """A real core and telnet extension: leaving, and a private table that two other players look for."""
    auth = "password"

    def test_leaving_the_lobby(self):
        a = Client(self.tel_port)
        self.login(a, "lena", "4")
        a.until("Type quit to sign out.")
        a.send("bye\r\n")
        a.until("Sign out? Your games go on without you.")
        a.send("y\r\n")
        a.until("Goodbye.")
        for _ in range(20):
            a.pump()
        self.assertTrue(a.closed, "the connection is closed")
        b = Client(self.tel_port)
        self.login(b, "leo", "4")
        b.send("open\r\n")
        b.until("Which game?")
        b.send("exit\r\n")
        b.until("Sign out?")
        b.send("n\r\n")
        b.send("open\r\n")
        b.until("Which game?")
        b.send("\r\n")
        b.until("How long is each turn?")
        b.send("logout\r\n")
        b.until("Sign out?")
        b.send("y\r\n")
        b.until("Goodbye.")
        c = Client(self.tel_port)
        self.login(c, "lars", "1")
        c.until("Q sign out", screen=True)
        c.send("n")
        c.until("Which game do you want to play?", screen=True)
        c.send("\x1b")
        c.until("Q sign out", screen=True)
        c.send("q")
        c.until("Sign out?", screen=True)
        c.send("y")
        c.until("Goodbye.")
        self.assertEqual(c.vt.errors, [])
        for x in (a, b, c):
            x.close()

    def test_a_private_table(self):
        ann, bo, cy = Client(self.tel_port), Client(self.tel_port), Client(self.tel_port)
        self.login(ann, "pat", "4")
        self.login(bo, "pia", "4")
        self.login(cy, "pam", "4")
        ann.send("open\r\n")
        ann.until("Which game?")
        ann.send("reversi\r\n")
        ann.until("How long is each turn?")
        ann.send("1h\r\n")
        ann.until("Who can sit down?")
        ann.send("2\r\n")
        out = ann.until("Type /invite and a name to invite a player.")
        t = re.search(r"Reversi, table (\d+)\.", out).group(1)
        # the others look: the lobby lists no table, and the table cannot be joined or watched
        bo.send("\r\n")
        out = bo.until("> ")
        self.assertIn("Other tables:\r\n  (none)", out)
        bo.send("join %s\r\n" % t)
        bo.until("Table %s has no open seat for you." % t)
        bo.send("watch %s\r\n" % t)
        bo.until("No such table.")
        cy.send("/list\r\n")
        out = cy.until("> ")
        self.assertNotIn("Reversi", out)
        # pat invites pia: the invitation is a question, and the table shows in her lobby as private
        ann.send("/invite pia\r\n")
        ann.until("You invited pia to table %s." % t)
        bo.send("\r\n")
        out = bo.until("Type Y to accept")
        self.assertIn("/join %s (private)" % t, out)
        self.assertIn("pat invites you to play Reversi at table %s." % t, out)
        cy.send("\r\n")
        out = cy.until("> ")
        self.assertNotIn("Reversi", out)
        bo.send("y\r\n")
        bo.until("Reversi, table %s, with pat" % t)
        ann.until("pia sat down")
        cy.send("join %s\r\n" % t)
        cy.until("Table %s has no open seat for you." % t)
        for x in (ann, bo, cy):
            x.close()

    def test_a_private_table_on_the_full_screen(self):
        ann, bo = Client(self.tel_port), Client(self.tel_port)
        self.login(ann, "ron", "1")
        ann.send("n")
        ann.until("Which game do you want to play?", screen=True)
        ann.send("\r")
        ann.until("How long is each turn?", screen=True)
        ann.send("\r")
        ann.until("Who can sit down at this table?", screen=True)
        ann.send("\x1b[B\r")                                    # Players you invite
        ann.until("Whom do you want to play?", screen=True)
        ann.send("\x1b[B\r")                                    # invite someone later
        scr = ann.until("Type /invite and a name to invite a player.", screen=True)
        t = re.search(r"Reversi, table (\d+)", scr).group(1)
        self.login(bo, "rex", "1")
        bo.until("No other player has a table.", screen=True)
        ann.send("/invite rex\r")
        ann.until("You invited rex to table %s." % t, screen=True)
        ann.send("\x1b")
        ann.until("private, waiting", screen=True)
        bo.until("ron invites you to play Reversi at table %s." % t, screen=True, timeout=12)
        bo.send("\r")
        bo.until("Accept", screen=True)
        bo.send("y")
        bo.until("Reversi, table %s, with ron" % t, screen=True)
        self.assertEqual(ann.vt.errors + bo.vt.errors, [])
        for x in (ann, bo):
            x.close()


if __name__ == "__main__":
    unittest.main()
