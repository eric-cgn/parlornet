"""No reader gets what belongs to another seat: Grid Words racks, Rummy Tile Classic racks and Naval Combat fleets.

Each test plays a whole game in this process (tests/rig.py), with random legal moves and a fixed table seed. After
every step it asks every reader, each seat and two watchers, for the table's events in three ways: from 0 with
the flags that ask for the most (MCO), from the number that reader had last, and the whole table with every
kind. It looks at every line of every reply. A line may not hold a string of a rack, or the cells of a fleet,
that belongs to a seat other than the reader, taken from the state the server stores (Server.tables[id].state)
and from every state it stored before (the boards table). The lines of the stored states may not be in any reply.

What the rules make public stays out of the check: the letters left on racks at the end of a Grid Words game
(the ADJ events), the sunk ships of Naval Combat, and the other fleet that the salvo ruleset gives to a seated
player (OF lines). A table marked integrity=false gives the racks to an extension's seated player that asks
with flag O. The last test checks that the check sees that reply as a leak."""
import importlib.util
import json
import os
import random
import shutil
import tempfile
import unittest
from collections import Counter
from unittest import mock

import rig as rig_module
from rig import Rig, board_body

core = rig_module.core
ROOT = rig_module.ROOT


def plugin(name):
    spec = importlib.util.spec_from_file_location("hidden_%s_plugin" % name, os.path.join(ROOT, "plugins", name, "plugin.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


GW = plugin("gridwords")
RT = plugin("rummytile")
NC = plugin("navalcombat")

# The words a Grid Words game in these tests may play.
WORDS = """
at to in it on no an as is or of be he we me my by go so do up us am ax ox
cat hat rat bat sat mat eat tea ate art tar net ten ton not sit set sea see toe one nor oar ore
rip tip pit pin tin air ire era ear are red den end and add odd dog god nod don top pot opt hot hit
the she her his its our use sun run urn nut tub but bit bet bed bad lad lid old lot log leg gel eel
elf fly try cry icy axe ice ace age ago ape awe dew due dye fee fig fit fix fox fun gap gas hen hip
hog ink jam jar jet job joy key kit lap law lay map men mix mud nap new now oak oil out owl pan pea
pen pet pie pig pod rib rod rot row rub rug saw sew sip sky sob sow tag tan tap tax tie toy van vet
hello word words grid tile tiles rate tear star rats arts note tone stone notes ones nest sent tens
rain train tired diet edit tide ride dire rode doer road toad dote quiz jazz
"""


def fields(line):
    return line.split("\t")


def last_n(lines):
    """The number that ends a reply of EVENTS or of a move with a read word."""
    return int(fields(lines[-1])[-1])


class Reader:
    """A connection at the table: its seat (-1 for a watcher), and the number of the newest event it has been told."""

    def __init__(self, player, seat):
        self.p, self.seat, self.n = player, seat, 0

    @property
    def name(self):
        return "%s (seat %d)" % (self.p.name, self.seat) if self.seat >= 0 else "%s (watching)" % self.p.name


class Gate(unittest.IsolatedAsyncioTestCase):
    """A game in this process, and the check after every step. A subclass says what is hidden (problems)."""
    game = None             # the plugin's name
    rules = "standard"

    async def asyncSetUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        self.words = os.path.join(self.tmp, "words.txt")
        with open(self.words, "w") as f:
            f.write("\n".join(WORDS.split()) + "\n")
        old = os.environ.get(GW.WORDS_ENV)
        os.environ[GW.WORDS_ENV] = self.words
        self.addCleanup(lambda: os.environ.pop(GW.WORDS_ENV) if old is None else os.environ.update({GW.WORDS_ENV: old}))
        self.rig = await Rig().start()
        self.addAsyncCleanup(self.rig.stop)
        self.stored = 0                 # the boards rows read so far
        self.hidden = {}                # seat -> every string that was ever the seat's alone, in any stored state
        self.first = self.newest = None # the text of the oldest and of the newest stored state
        self.checked = 0

    def table(self):
        return self.rig.srv.tables[self.tid]

    async def start(self, seed, names, rules=None, extension=(), options=(), watchers=("wat", "extwat")):
        """A table with the seats filled by names (the names in extension are connections of a server extension), and
        a watcher that is a plain connection and one that is an extension's."""
        patch = mock.patch.object(core, "table_seed", return_value=seed)
        patch.start()
        self.addCleanup(patch.stop)
        self.rnd = random.Random(seed)
        self.readers = []
        for name in names:
            p = await self.rig.player(name, frontend="web" if name in extension else None)
            self.readers.append(Reader(p, len(self.readers)))
        out = await self.readers[0].p.req("NEW", self.game, rules or self.rules, *options, "turn=1h")
        self.assertEqual(fields(out[0])[0], "OK", out)
        self.tid = fields(out[0])[1]
        for rd in self.readers:
            await rd.p.ok("JOIN", self.tid)
        self.assertEqual(self.table().status, "playing")
        self.watchers = []
        for name in watchers:
            p = await self.rig.player(name, frontend="web" if name.startswith("ext") else None)
            await p.ok("WATCH", self.tid)
            self.watchers.append(Reader(p, -1))
        self.everyone = self.readers + self.watchers

    # ---- the check after a step ------------------------------------------------------------------------
    def learn(self):
        """Read the states the server stored since last time: every state it has held."""
        rows = self.rig.srv.store.boards_of(self.tid)
        self.assertTrue(rows)
        for seq, text, quiet in rows[self.stored:]:
            state = json.loads(text)
            self.first = self.first or text
            self.newest = text
            self.keys = set(state)
            for seat, strings in self.collect(state).items():
                self.hidden.setdefault(seat, set()).update(strings)
        self.stored = len(rows)
        self.assertEqual(json.loads(self.newest), self.table().state)

    def check(self, rd, lines, what):
        """Look at the lines of one reply to rd."""
        self.assertEqual(fields(lines[-1])[0], "OK", (rd.name, what, lines[-1]))
        self.checked += len(lines)
        blob = "\n".join(lines)
        for text in (self.first, self.newest):
            self.assertNotIn(text, blob, (rd.name, what, "a stored state"))
        for key in self.keys:
            self.assertNotIn('"%s":' % key, blob, (rd.name, what, "a key of a stored state"))
        found = self.problems(rd.seat, lines, self.table().state)
        self.assertEqual(found, [], (rd.name, what, found[:3]))

    def others(self, seat):
        """The strings of every seat but this one, that are not also strings of this seat: seat -> set."""
        mine = self.hidden.get(seat, set())
        return {s: strings - mine for s, strings in self.hidden.items() if s != seat}

    def leaked(self, seat, lines, forms=lambda x: (x,), skip=lambda f: False):
        """The strings of other seats found in the lines (the lines skip() takes are left out): [text]."""
        kept = [l for l in lines if not skip(fields(l))]
        blob = "\n".join(kept)
        out = []
        for s, strings in self.others(seat).items():
            for x in strings:
                for form in forms(x):
                    if form in blob:
                        line = next((l for l in kept if form in l), "")
                        out.append("seat %d's %r in: %s" % (s, x, line))
        return out

    async def sweep(self, label=""):
        """Ask every reader, three ways, and check what came."""
        self.learn()
        for rd in self.everyone:
            first = await rd.p.req("EVENTS", self.tid, "0", "flags=MCO")
            self.check(rd, first, "EVENTS 0 flags=MCO " + label)
            more = await rd.p.req("EVENTS", self.tid, str(rd.n), "flags=M")
            self.check(rd, more, "EVENTS %d flags=M %s" % (rd.n, label))
            rd.n = last_n(more)
            whole = await rd.p.req("EVENTS", self.tid, "0", "kinds=*")
            self.check(rd, whole, "EVENTS 0 kinds=* " + label)

    async def move(self, rd, *tokens):
        """A move by a seat, read the way a client does it (with the read word), and checked as a reply to that seat."""
        out = await rd.p.req("MOVE", self.tid, "@%d/*/M" % rd.n, *tokens)
        self.assertEqual(fields(out[-1])[0], "OK", (rd.name, tokens, out))
        self.learn()
        self.check(rd, out, "MOVE %s" % " ".join(tokens))
        rd.n = last_n(out)
        await self.sweep("after MOVE %s" % " ".join(tokens))
        return out

    async def body(self, rd):
        """The newest BOARD of what the reader gets (the lines of the game's view)."""
        return board_body(await rd.p.req("EVENTS", self.tid, "0", "kinds=BOARD", "flags=M"))

    def problems(self, seat, lines, state):
        raise NotImplementedError

    def collect(self, state):
        """seat -> the strings of the state that belong to that seat alone."""
        raise NotImplementedError


# ---- Grid Words ---------------------------------------------------------------------------------

def gw_candidates(cells, rack, words):
    """Plays a seat may try: words from the list that use only the rack's letters (no blank) and the tiles on the board,
    over a played tile or, on an empty board, over the center square. cells: the 225 characters of the board."""
    size = GW.SIZE
    empty = all(c == "." for c in cells)
    found = []
    for w in words:
        for d in "HV":
            dx, dy = (1, 0) if d == "H" else (0, 1)
            for y in range(1, size + 1 - dy * (len(w) - 1)):
                for x in range(1, size + 1 - dx * (len(w) - 1)):
                    left, over, center, ok = list(rack), False, False, True
                    for i, ch in enumerate(w):
                        cx, cy = x + dx * i, y + dy * i
                        c = cells[(cy - 1) * size + cx - 1]
                        if c == ".":
                            if ch in left:
                                left.remove(ch)
                            else:
                                ok = False
                                break
                        elif c.upper() == ch:
                            over = True
                        else:
                            ok = False
                            break
                        center = center or (cx, cy) == (8, 8)
                    if ok and len(left) < len(rack) and (over if not empty else center):
                        found.append(("PLAY", str(x), str(y), d, w))
    return found


class GridWords(Gate):
    game = "gridwords"

    def collect(self, state):
        return {i: {r} for i, r in enumerate(state["racks"]) if len(r) >= 5}

    def problems(self, seat, lines, state):
        out = []
        racks = [l for l in lines if fields(l)[0] == "R"]
        if seat < 0 and racks:
            out.append("a watcher gets a rack line")
        if len(racks) > 1:
            out.append("more than one rack line")
        for l in racks:
            if fields(l)[1:] != [state["racks"][seat] or "-"]:
                out.append("a rack line that is not the seat's rack: " + l)
        for l in lines:
            f = fields(l)
            if f[0] in ("RK", "BO"):
                out.append("an open line: " + l)
            if f[0] == "BAG" and not (len(f) == 2 and f[1].isdigit()):
                out.append("the bag is more than a count: " + l)
            if f[0] == "K" and not (len(f) == 3 and f[2].isdigit()):
                out.append("a rack count is more than a count: " + l)
        # the letters left on the racks at the end are public (ADJ)
        out += self.leaked(seat, lines, lambda x: (x, "".join(sorted(x))), lambda f: f[0] == "EVENT" and f[3:4] == ["ADJ"])
        return out

    def dictionary(self):
        return [w.upper() for w in WORDS.split()]

    async def play_turn(self):
        """One move by the seat to move: a word the core takes, or an exchange or a pass. -> False when the game is over."""
        st = self.table().state
        if st["over"]:
            return False
        rd = self.readers[st["turn"]]
        view = {"tiles": {}, "rack": ""}
        for l in await self.body(rd):
            f = fields(l)
            if f[0] == "X":
                for i in range(1, len(f) - 2, 3):
                    view["tiles"][(int(f[i]), int(f[i + 1]))] = f[i + 2]
            elif f[0] == "R":
                view["rack"] = f[1] if f[1] != "-" else ""
        cells = ["."] * (GW.SIZE * GW.SIZE)
        for (x, y), c in view["tiles"].items():
            cells[(y - 1) * GW.SIZE + x - 1] = c
        plays = gw_candidates(cells, view["rack"], self.dictionary())
        self.rnd.shuffle(plays)
        if self.rnd.random() < 0.12 and len(st["bag"]) >= 7:
            letters = [c for c in view["rack"] if c != "_"]
            if letters:
                self.rnd.shuffle(letters)
                await self.move(rd, "EXCH", "".join(letters[:self.rnd.randint(1, 3)]))
                return True
        for play in plays[:25]:
            out = await rd.p.req("CHECK", self.tid, *play)
            if fields(out[0])[0] == "OK":
                await self.move(rd, *play)
                return True
        await self.move(rd, "PASS")
        return True

    async def whole_game(self, seed, names, extension=()):
        await self.start(seed, names, extension=extension, options=("players=%d" % len(names),))
        await self.sweep("at the start")
        steps = 0
        while steps < 150 and await self.play_turn():
            steps += 1
        self.assertGreater(steps, 20)
        await self.sweep("at the end")
        return steps

    async def test_three_seats_one_of_them_an_extension(self):
        await self.whole_game(2026, ("ann", "bob", "cy"), extension=("cy",))

    async def test_two_seats_to_the_end(self):
        await self.whole_game(7, ("di", "ed"))
        st = self.table().state
        self.assertTrue(st["over"])
        out = await self.watchers[0].p.ok("EVENTS", self.tid, "0", "kinds=ADJ,END")
        self.assertTrue([l for l in out if fields(l)[3:4] == ["ADJ"]])


    async def test_the_check_sees_a_leak(self):
        """The check is not empty: another seat's reply is a leak, and so is the reply that a table marked
        integrity=false gives an extension's seated player (every rack, RK lines)."""
        await self.start(2026, ("ann", "bob", "cy"), extension=("cy",), options=("players=3",))
        await self.sweep("at the start")
        mover = self.readers[self.table().state["turn"]]
        for rd in self.readers:
            if rd is not mover:
                lines = await rd.p.ok("EVENTS", self.tid, "0", "kinds=BOARD")
                self.assertEqual(self.problems(rd.seat, lines + ["OK"], self.table().state), [])
                self.assertNotEqual(self.problems(mover.seat, lines + ["OK"], self.table().state), [])
        ext = self.readers[2]
        await ext.p.ok("INTEGRITY", self.tid, "false", "the program is given every rack")
        self.learn()
        lines = await ext.p.req("EVENTS", self.tid, "0", "kinds=BOARD", "flags=MO")
        self.assertTrue([l for l in lines if fields(l)[0] == "RK"], lines)
        self.assertNotEqual(self.problems(ext.seat, lines, self.table().state), [])
        for rd in (self.readers[0], self.readers[1], self.watchers[0], self.watchers[1]):
            lines = await rd.p.req("EVENTS", self.tid, "0", "kinds=BOARD", "flags=MO")
            self.assertEqual(self.problems(rd.seat, lines, self.table().state), [], rd.name)
            self.assertFalse([l for l in lines if fields(l)[0] in ("RK", "BO")])


# ---- Rummy Tile Classic ---------------------------------------------------------------------------

def melds_in(rack):
    """Disjoint runs and groups (no jokers) in a rack, greedily: runs first."""
    have = Counter(t for t in rack if t != "J")
    out = []
    for c in RT.COLOURS:
        run = []
        for n in range(1, 15):
            if n <= 13 and have[c + str(n)]:
                run.append(c + str(n))
                continue
            if len(run) >= 3:
                out.append(run)
                for t in run:
                    have[t] -= 1
            run = []
    for n in range(1, 14):
        cols = [c + str(n) for c in RT.COLOURS if have[c + str(n)]]
        if len(cols) >= 3:
            out.append(cols)
            for t in cols:
                have[t] -= 1
    return out


def rummy_plan(rack, table, melded):
    """The steps a simple player makes: its runs and groups as new sets (once they reach 30 for a first meld), then, after
    the first meld, single tiles laid onto sets where they fit."""
    rack, table = list(rack), [list(s) for s in table]
    melds = melds_in(rack)
    if not melded and sum(RT.value(m) for m in melds) < RT.MELD:
        return []
    steps = []
    for m in melds:
        steps.append("".join(m) + "-n")
        table.append(RT.tidy(m))
        for t in m:
            rack.remove(t)
    if melded:
        changed = True
        while changed and rack:
            changed = False
            for t in list(rack):
                for k, s in enumerate(table):
                    if len(s) < 13 and RT.kind(s + [t]) != "x":
                        steps.append("%s-%d" % (t, k + 1))
                        table[k] = RT.tidy(s + [t])
                        rack.remove(t)
                        changed = True
                        break
    return steps


class RummyTile(Gate):
    game = "rummytile"

    def collect(self, state):
        return {i: {"\t".join(r), " ".join(r), "".join(r)} for i, r in enumerate(state["racks"]) if len(r) >= 8}

    def problems(self, seat, lines, state):
        out = []
        held = [t for l in lines if fields(l)[0] == "H" for t in fields(l)[1:]]
        if seat < 0 and held:
            out.append("a watcher gets a rack line")
        if seat >= 0 and held and Counter(held) != Counter(state["racks"][seat]):
            out.append("the rack lines are not the seat's rack: %s" % held)
        for l in lines:
            f = fields(l)
            if f[0] == "P" and not (len(f) == 2 and f[1].isdigit()):
                out.append("the pool is more than a count: " + l)
            if f[0] == "C" and not all(x.isdigit() for x in f[1:]):
                out.append("the rack counts are more than counts: " + l)
        out += self.leaked(seat, lines)
        return out

    async def play_turn(self):
        """The whole turn of the seat to move, a step at a time. -> False when the game is over."""
        st = self.table().state
        if st["over"]:
            return False
        rd = self.readers[st["turn"]]
        body = await self.body(rd)
        rack, table, melded = [], [], False
        for l in body:
            f = fields(l)
            if f[0] == "H":
                rack += f[1:]
            elif f[0] == "ST":
                table.append(f[3:])
            elif f[0] == "I":
                melded = f[1 + rd.seat] == "1"
        if self.rnd.random() < 0.15 and rack:        # a tile put down alone, then taken back or left to END
            await self.move(rd, "%s-n" % self.rnd.choice(rack))
            if self.rnd.random() < 0.5:
                await self.move(rd, "!undo")
                body = await self.body(rd)
                rack, table = [], []
                for l in body:
                    f = fields(l)
                    if f[0] == "H":
                        rack += f[1:]
                    elif f[0] == "ST":
                        table.append(f[3:])
        for step in rummy_plan(rack, table, melded) if self.rnd.random() > 0.15 else []:
            await self.move(rd, step)
        await self.move(rd, "!end")
        return True

    async def test_three_seats_one_of_them_an_extension(self):
        await self.start(31, ("ann", "bob", "cy"), extension=("bob",), options=("players=3",))
        await self.sweep("at the start")
        turns = 0
        while turns < 200 and await self.play_turn():
            turns += 1
        self.assertGreater(turns, 20)
        await self.sweep("at the end")
        self.assertTrue(self.table().state["over"], "the game did not end in %d turns" % turns)


# ---- Naval Combat -----------------------------------------------------------------------------------

class NavalCombat(Gate):
    game = "navalcombat"

    def tokens(self, state, seat):
        return [NC.ship_token(s) for s in state["ships"][seat]]

    def collect(self, state):
        return {s: set(self.tokens(state, s)) for s in (0, 1)}

    def problems(self, seat, lines, state):
        out = []
        sunk = {NC.ship_token(sh) for s in (0, 1) for sh in state["ships"][s] if NC.is_sunk(state, s, sh)}
        both_ready = all(state["ready"])
        own = [fields(l)[2] for l in lines if fields(l)[0] == "Y"]
        if seat < 0 and own:
            out.append("a watcher gets Y lines")
        if seat >= 0 and own and sorted(own) != sorted(self.tokens(state, seat)):
            out.append("the Y lines are not the seat's fleet: %s" % own)
        theirs = [fields(l)[2] for l in lines if fields(l)[0] == "OF"]
        want = self.tokens(state, 1 - seat) if seat >= 0 and state["rules"] == "salvo" and both_ready else []
        if sorted(theirs) != sorted(want) and any(fields(l)[0] == "B" for l in lines):
            out.append("the OF lines are %s, not %s" % (theirs, want))
        for l in lines:
            f = fields(l)
            if f[0] == "K" and f[3] not in sunk:
                out.append("a ship that is not sunk: " + l)
            if f[0] == "B":
                side, y = int(f[1]), int(f[2]) - 1
                for x, c in enumerate(f[3]):
                    if c == "s":
                        mine = any((x, y) in NC.ship_cells(sh) for sh in state["ships"][side])
                        if seat != side or not mine:
                            out.append("a ship square of seat %d in: %s" % (side, l))
                    elif c == "#":
                        done = any((x, y) in NC.ship_cells(sh) and NC.is_sunk(state, side, sh)
                                   for sh in state["ships"][side])
                        if not done:
                            out.append("a square of a ship that is not sunk in: " + l)
                    elif c != "." and state["shots"][side][y * 10 + x] != c:
                        out.append("a shot that was not fired in: " + l)
        for s, tokens in self.others(seat).items():
            for tok in tokens - sunk:
                for l in lines:
                    f = fields(l)
                    if f[0] in ("Y", "OF", "M") or tok not in l:
                        continue
                    out.append("seat %d's ship %s in: %s" % (s, tok, l))
        return out

    async def place(self):
        """Each fleet is placed at random, with an undo or a clear now and then, and made ready."""
        order = [0, 1]
        self.rnd.shuffle(order)
        for seat in order:
            plan = self.rnd.choice((["random", "ready"], ["random", "undo", "random", "ready"],
                                    ["random", "clear", "random", "ready"]))
            for word in plan:
                await self.move(self.readers[seat], word)

    async def shoot(self):
        """One shot by the seat to move, any square its move list has. -> False when the game is over."""
        st = self.table().state
        if st["phase"] == "over":
            return False
        rd = self.readers[st["turn"]]
        squares = [fields(l)[1] for l in await self.body(rd) if fields(l)[0] == "M"]
        self.assertTrue(squares)
        await self.move(rd, self.rnd.choice(squares))
        return True

    async def whole_game(self, seed, rules):
        await self.start(seed, ("ann", "bob"), rules=rules, extension=("bob",))
        await self.sweep("at the start")
        await self.place()
        shots = 0
        while shots < 400 and await self.shoot():
            shots += 1
        self.assertEqual(self.table().state["phase"], "over")
        await self.sweep("at the end")
        return shots

    async def test_classic(self):
        await self.whole_game(5, "classic")

    async def test_batnav(self):
        await self.whole_game(9, "batnav")

    async def test_salvo_gives_the_other_fleet_to_a_seated_player_only(self):
        await self.whole_game(3, "salvo")
        for rd in self.everyone:
            lines = await rd.p.ok("EVENTS", self.tid, "0", "kinds=BOARD")
            self.assertEqual(bool([l for l in lines if fields(l)[0] == "OF"]), rd.seat >= 0, rd.name)

    async def test_the_check_sees_a_leak(self):
        """The check is not empty: a seat's reply is a leak when it is taken for the other seat's."""
        await self.start(5, ("ann", "bob"), rules="classic")
        await self.place()
        a, b = self.readers
        lines = await b.p.ok("EVENTS", self.tid, "0", "kinds=BOARD")
        self.assertEqual(self.problems(1, lines + ["OK"], self.table().state), [])
        self.assertNotEqual(self.problems(0, lines + ["OK"], self.table().state), [])
        self.assertNotEqual(self.problems(-1, lines + ["OK"], self.table().state), [])


if __name__ == "__main__":
    unittest.main()
