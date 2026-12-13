"""The telnet and web extensions against a real core, in one run each: sign in, make a table, play a move, read
the board, chat, report and sign out. The core and both extensions run as processes of their own, as in
production, and each script talks to an extension the way a person would."""
import re
import unittest

from speed import slow
from test_adapters import Client, Stack, TelnetBase, query_of
from test_adapters import Browser  # noqa: F401


@slow
class WebRun(Stack):
    def test_sign_in_table_move_board_report_sign_out(self):
        ann, bob = self.browser(), self.browser()
        st, _, _, body = ann.login("walda", "walda-Pass-word")
        self.assertIn("You are <b>walda</b>", body)
        bob.login("waldo", "waldo-Pass-word")
        st, loc, _, _ = ann.act("/new.htm?g=reversi%2F1&turn=1h")
        self.assertEqual(st, 302)
        tid = query_of(loc)["t"][0]
        self.assertEqual(bob.act("/join.htm?t=%s" % tid)[0], 302)
        # the board: walda has the move, and the page offers the legal squares as links
        page = ann.get("/table.htm?t=%s" % tid)[3]
        self.assertIn("Your move", page)
        move = re.search(r'href="(/move\.htm\?[^"]+)"', page)
        self.assertTrue(move)
        self.assertNotIn("/move.htm", bob.get("/table.htm?t=%s" % tid)[3])
        st, loc, _, _ = ann.get(move.group(1).replace("&amp;", "&"))
        self.assertEqual(st, 302)
        page = bob.get("/table.htm?t=%s" % tid)[3]
        self.assertIn("Your move", page)                      # the move reached the other player's board
        self.assertRegex(page, r"walda plays [a-h][0-9]+ \(flips")   # and the log says what it was
        self.assertEqual(ann.get("/seq.htm?t=%s" % tid)[3] != "0", True)
        # the report form, signed in
        form = ann.get("/report.htm")[3]
        x = re.search(r'name="x" value="([^"]+)"', form).group(1)
        st, _, _, sent = ann.post("/report.htm", {"x": x, "who": "waldo", "where": "table %s" % tid,
                                                  "what": "Played too fast.\ttwice"})
        self.assertEqual(st, 200)
        self.assertIn("Your report was sent.", sent)
        # a visitor's report, with no account
        form = self.browser().get("/report.htm")[3]
        self.assertIn("Report", form)
        st, _, _, sent = self.browser().post("/report.htm", {"who": "waldo", "what": "Rude chat."})
        self.assertIn("Your report was sent.", sent)
        # sign out
        ann.get("/lobby.htm")
        st, _, _, out = ann.act("/out.htm")
        self.assertIn("Signed out", out)
        self.assertIn("Sign", ann.get("/lobby.htm")[3])


@slow
class TelnetRun(TelnetBase):
    def test_sign_in_table_move_board_chat_report_sign_out(self):
        a, b = Client(self.tel_port), Client(self.tel_port)
        self.login(a, "tilda", "4")
        a.send("open\r\n")
        a.until("Which game?")
        a.send("reversi\r\n")
        a.until("How long is each turn?")
        a.send("5m\r\n")
        a.until("Who can sit down?")
        a.send("\r\n")                                 # anyone
        a.until("Waiting for a second player")
        self.login(b, "tilbo", "4")
        b.send("join 1\r\n")
        b.until("Reversi, table 1, with tilda")
        out = a.until("Your turn. Type a square such as", timeout=8)           # the board, read from the core
        self.assertIn("a  b  c  d  e  f  g  h", out)
        a.send("/d3\r\n")
        a.until("tilda plays d3")
        b.until("tilda plays d3", timeout=8)                                   # the other player's board follows
        b.send("/say hello there\r\n")
        a.until("<tilbo> hello there", timeout=8)
        a.send("/report tilbo Rude chat.\r\n")                                 # the report goes to the core
        a.until("> ")
        a.send("/quit\r\n")
        a.until("Sign out?")
        a.send("y\r\n")
        a.until("Goodbye.")
        a.close()
        c = Client(self.tel_port)                                              # signed out: the name signs in again
        self.login(c, "tilda", "4", new=False)
        c.close()
        b.close()


if __name__ == "__main__":
    unittest.main()
