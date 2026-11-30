import re, sys
p = 'test_adapters.py'
s = open(p).read()

def rep(old, new):
    global s
    if old not in s:
        print("MISSING:", old[:100]); sys.exit(1)
    s = s.replace(old, new, 1)

rep('''class Native:''','''def row(*fields):
    """A line of the core's reply: these fields joined by TAB."""
    return "\\t".join(str(f) for f in fields)


def fields_of(line):
    """A view line written with spaces, as the fields of one of the core's lines: the S line keeps its text whole."""
    tag, _, rest = line.partition(" ")
    return [tag, rest] if tag == "S" else line.split(" ")


class Native:''')
rep('''        r = self.req("HELO %s" % name)[-1]
        if r.startswith("ASK password"):
            r = self.req("AUT password %s" % password)[-1]
        if r.startswith("ASK confirm"):
            r = self.req("AUT confirm %s" % password)[-1]
        assert r == "OK -", r

    def req(self, text):
        self.s.sendall(text.encode() + b"\\r\\n")
        out = []
        while True:
            l = self.f.readline().decode().rstrip("\\r\\n")
            out.append(l)
            if l.startswith(("OK", "ERR", "ASK")):
                return out''','''        r = self.req("SIGNIN", name)[-1]
        if r.startswith("ERROR\\tNOPLAYER"):
            r = self.req("REGISTER", name)[-1]
        if r.startswith("ASK\\tpassword"):
            r = self.req("ANSWER", "password", password)[-1]
        if r.startswith("ASK\\tconfirm"):
            r = self.req("ANSWER", "confirm", password)[-1]
        assert r == "OK\\t-", r

    def req(self, *fields):
        """One request, its fields joined by TAB -> the lines of the reply, the last one final."""
        self.s.sendall("\\t".join(str(f) for f in fields).encode() + b"\\r\\n")
        out = []
        while True:
            l = self.f.readline().decode().rstrip("\\r\\n")
            out.append(l)
            if l.split("\\t")[0] in ("OK", "ERROR", "ASK", "MORE"):
                return out''')
rep('''        s = statuses(["GAM reversi/1 standard Reversi 2 2", "GAM gridwords/1 standard Grid_Words 2 4 nomoves",
                      "GAM go/1 standard Go 2 2"])''','''        s = statuses([row("GAME", "reversi/1", "standard", "Reversi", 2, 2),
                      row("GAME", "gridwords/1", "standard", "Grid Words", 2, 4, "nomoves"),
                      row("GAME", "go/1", "standard", "Go", 2, 2)])''')
rep('''        page = plain(W.games_html(parse_games(["GAM gridwords/1 standard Grid_Words 2 4 nomoves"])))''','''        page = plain(W.games_html(parse_games([row("GAME", "gridwords/1", "standard", "Grid Words", 2, 4, "nomoves")])))''')

# fake_cmd and FakeCore
i = s.index('async def fake_cmd(req, text, me, tabs, gam, typed=None):')
j = s.index('LONG = "abcdefghijkl"')
s = s[:i] + '''async def fake_cmd(req, fields, me, tabs, gam, typed=None):
    """COMMAND [table] [YES] /line as the core answers it, for the fakes that stand in for the core. fields are the
    fields after COMMAND. The shared commands (parlord/commands.py) run with the fake's own requests (req, which
    takes the fields of a request), as the player me, and the reply is INFO lines, with DIALOG first for a dialog.
    tabs are TABLE lines and gam GAME lines. typed(words), when given, stands in for the game's plugin reading a
    typed move (docs/plugins.md, typed); without it a typed move is no command here."""
    from parlord import commands
    line, head = fields[-1], list(fields[:-1])
    sure = head[-1:] == ["YES"]
    words = head[:-1] if sure else head
    at = None
    if words:
        from adapters.common import parse_tables
        t = next(t for t in parse_tables(tabs) if t["id"] == words[0])
        at = commands.At(t["id"], t["key"], t["rules"], t["status"], t["seat_of"].get(me, -1), False)
    games = [(f[1], f[3], f[2]) for f in (g.split("\\t") for g in gam)]
    con = commands.CoreConsole(req, me, games, at, sure, typed, width=74)
    await con.handle(line)
    out = [row("DIALOG", con.dialog[0], *([con.dialog[1]] if con.dialog[1] else []))] if con.dialog else []
    return out + [row("INFO", l) if l else "INFO" for l in con.lines], "OK"


class FakeCore:
    """Stands in for the core behind the telnet screens: GAMES, LIST, EVENTS (the newest board is view_lines, each
    a list of fields), COMMAND through fake_cmd, a move with a read word that makes no event, and OK for the
    rest. The requests are kept in reqs, each as its fields joined by a space, without the read word."""
    auth = "password"
    me = "abcdefghijkl"         # LONG, the player the tests sign in
    GAMES = [row("GAME", "reversi/1", "standard", "Reversi", 2, 2)]
    SEQ = 10                    # the number of the newest event the fake has

    def __init__(self, tabs, lines=None):
        self.tabs, self.reqs = tabs, []
        self.view_lines = lines if lines is not None else [["CLK", "1", "3599", "86400"]]

    def events(self, fields):
        tid, n = fields[1], int(fields[2])
        if n >= self.SEQ:
            return [], "OK\\t%d" % n
        if "kinds=-" in fields:
            return [row("EVENT", tid, "%d..%d" % (n + 1, self.SEQ), "-")], "OK\\t%d" % self.SEQ
        board = [row(*l) for l in self.view_lines]
        return ([row("EVENT", tid, "%d..%d" % (n + 1, self.SEQ - 1), "-")] if n + 1 < self.SEQ else []) + [
            row("EVENT", tid, self.SEQ, "BOARD", len(board))] + board, "OK\\t%d" % self.SEQ

    async def req(self, *fields):
        fields = [str(f) for f in fields]
        self.reqs.append(" ".join(f for f in fields if not f.startswith("@")))
        verb = fields[0]
        if verb == "GAMES":
            return list(self.GAMES), "OK"
        if verb == "LIST":
            return self.tabs, "OK"
        if verb == "EVENTS":
            return self.events(fields)
        if verb in ("MOVE", "UNDO", "END", "RESIGN") and len(fields) > 2 and fields[2].startswith("@"):
            return [], "OK\\t%d" % int(fields[2][1:].split("/")[0])
        if verb == "COMMAND":
            return await fake_cmd(self.req, fields[1:], self.me, self.tabs, self.GAMES)
        return [], "OK"

    async def pwd(self):
        from adapters.common import NeedAuth
        raise NeedAuth("current", "Current password", True, ["Type your password first."])

    async def answer(self, field, value):
        return "sid"


''' + s[j:]

rep('''TABS = ["TAB 3 reversi/1 standard 2/2 playing %s,%s turn=300" % (LONG, LONG[::-1]),
        "TAB 5 reversi/1 standard 1/2 open %s,- turn=86400" % LONG] + [
        "TAB %d reversi/1 standard 2/2 playing wanda%d,%s turn=2592000" % (10 + i, i, LONG) for i in range(12)] + [
        "TAB 40 reversi/1 standard 1/2 open walt,- turn=60"]''','''TABS = [row("TABLE", 3, "reversi/1", "standard", "2/2", "playing", "%s,%s" % (LONG, LONG[::-1]), "turn=300"),
        row("TABLE", 5, "reversi/1", "standard", "1/2", "open", "%s,-" % LONG, "turn=86400")] + [
        row("TABLE", 10 + i, "reversi/1", "standard", "2/2", "playing", "wanda%d,%s" % (i, LONG), "turn=2592000")
        for i in range(12)] + [row("TABLE", 40, "reversi/1", "standard", "1/2", "open", "walt,-", "turn=60")]''')
rep('''    lines = ["V reversi/1 40", "BRD %d %d" % (n, n)]
    if rows_filled:
        lines += rows + ["C 30 29", "W %d" % (-1 if over else turn), "S x"]
        if not over:
            lines += ["CLK %d 45 300" % turn] + ["M %s%d" % (chr(97 + i), i + 1) for i in range(n)]
    return T.parse_reversi_view(lines)''','''    lines = ["BRD %d %d" % (n, n)]
    if rows_filled:
        lines += rows + ["C 30 29", "W %d" % (-1 if over else turn), "S x"]
        if not over:
            lines += ["CLK %d 45 300" % turn] + ["M %s%d" % (chr(97 + i), i + 1) for i in range(n)]
    return T.parse_reversi_view([fields_of(l) for l in lines])''')
rep('''BG_TABS = ["TAB 3 backgammon/1 standard 2/2 playing %s,%s turn=300" % (LONG, LONG[::-1])]''','''BG_TABS = [row("TABLE", 3, "backgammon/1", "standard", "2/2", "playing", "%s,%s" % (LONG, LONG[::-1]), "turn=300")]''')
rep('''    """VUE lines for backgammon/1: the opening position, or (crowded) tall
    stacks, checkers on the bar and borne off."""
    if waiting:
        return ["V backgammon/1 2", "BRD 24", "S Waiting for players"]''','''    """The view lines of backgammon/1, each a list of fields: the opening position, or (crowded) tall
    stacks, checkers on the bar and borne off."""
    if waiting:
        return [fields_of(l) for l in ["BRD 24", "S Waiting for players"]]''')
rep('''    lines = ["V backgammon/1 40", "BRD 24", "P 1 " + p1,''','''    lines = ["BRD 24", "P 1 " + p1,''')
rep('''    return lines + ["M " + m for m in moves]''','''    return [fields_of(l) for l in lines + ["M " + m for m in moves]]''')
rep('''class BgFakeCore(FakeCore):
    """Both games; VUE answers with the lines given; requests are kept."""

    def __init__(self, tabs, lines):
        super().__init__(tabs)
        self.lines, self.reqs = lines, []

    async def req(self, text):
        self.reqs.append(text)
        verb = text.split()[0]
        if verb == "GAM":
            return ["GAM reversi/1 standard Reversi 2 2", "GAM backgammon/1 standard Backgammon 2 2"], "OK"
        if verb == "VUE":
            return self.lines, "OK"
        return await super().req(text)''','''class BgFakeCore(FakeCore):
    """Both games; the newest board is the lines given; requests are kept."""
    GAMES = [row("GAME", "reversi/1", "standard", "Reversi", 2, 2),
             row("GAME", "backgammon/1", "standard", "Backgammon", 2, 2)]''')
rep('''        core = BgFakeCore(tabs, lines)''','''        core = BgFakeCore(tabs, lines)''')
rep('''        tabs = ["TAB 3 backgammon/1 standard 2/2 playing %s,%s turn=300" % tuple(names)]''','''        tabs = [row("TABLE", 3, "backgammon/1", "standard", "2/2", "playing", ",".join(names), "turn=300")]''')
rep('''                        mv = [r for r in core.reqs if r.startswith("MOV")]
                        self.assertEqual(mv[0], "MOV 3 %s" % ("24-21" if me == 0 else "1-4"), what)
                        self.assertIn("CMD 3 /13-8", core.reqs, what)   # typed: it runs on the server''','''                        mv = [r for r in core.reqs if r.startswith("MOVE")]
                        self.assertEqual(mv[0], "MOVE 3 %s" % ("24-21" if me == 0 else "1-4"), what)
                        self.assertIn("COMMAND 3 /13-8", core.reqs, what)   # typed: it runs on the server''')
rep('''                        self.assertIn("MOV 3 roll", core.reqs, what)
                        self.assertIn("MOV 3 double", core.reqs, what)''','''                        self.assertIn("MOVE 3 roll", core.reqs, what)
                        self.assertIn("MOVE 3 double", core.reqs, what)''')
rep('''                        self.assertIn("MOV 3 take", core.reqs, what)''','''                        self.assertIn("MOVE 3 take", core.reqs, what)''')
rep('''                        self.assertNotIn("MOV 3 drop", core.reqs, what)  # N said no''','''                        self.assertNotIn("MOVE 3 drop", core.reqs, what)  # N said no''')
rep('''core.reqs if r.split()[0] in ("MOV", "UND", "END")], what)''','''core.reqs if r.split()[0] in ("MOVE", "UNDO", "END")], what)''')
rep('''        self.assertIn("MOV 3 13-8", core.reqs)''','''        self.assertIn("MOVE 3 13-8", core.reqs)''')
rep('''        self.assertFalse([r for r in core.reqs if r.startswith("MOV")])''','''        self.assertFalse([r for r in core.reqs if r.startswith("MOVE")])''')
rep('''            req = "CMD 3 /" + line''','''            req = "COMMAND 3 /" + line''')
rep('''    GAM = ["GAM reversi/1 standard Reversi 2 2", "GAM mancala/1 kalah Mancala 2 2",
           "GAM mancala/1 oware Mancala 2 2", "GAM rummytile/1 standard Rummy_Tile_Classic 2 4 staged,nomoves"]''','''    GAM = [row("GAME", "reversi/1", "standard", "Reversi", 2, 2), row("GAME", "mancala/1", "kalah", "Mancala", 2, 2),
           row("GAME", "mancala/1", "oware", "Mancala", 2, 2),
           row("GAME", "rummytile/1", "standard", "Rummy Tile Classic", 2, 4, "staged,nomoves")]''')
rep('''            async def req(self, text):
                self.reqs.append(text)
                if text == "GAM":
                    return test.GAM, "OK"
                if text.startswith("NEW "):
                    return [], "OK 7"
                return [], "OK"''','''            async def req(self, *fields):
                self.reqs.append(" ".join(str(f) for f in fields))
                if fields[0] == "GAMES":
                    return test.GAM, "OK"
                if fields[0] == "NEW":
                    return [], "OK\\t7"
                return [], "OK"''')
s = s.replace('''return [r for r in core.reqs if r.startswith("NEW ")], ''','''return [r for r in core.reqs if r.startswith("NEW ")], ''')
rep('''        self.assertIn("INV 7 bot", self.reqs)''','''        self.assertIn("INVITE 7 bot", self.reqs)''')
rep('''        self.assertIn("INV 7 dan", self.reqs)''','''        self.assertIn("INVITE 7 dan", self.reqs)''')
rep('''        self.assertFalse([r for r in self.reqs if r.startswith("INV")])''','''        self.assertFalse([r for r in self.reqs if r.startswith("INVITE")])''')
open(p, 'w').write(s)
print('ok')
