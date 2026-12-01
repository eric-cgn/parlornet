"""Record whole games with the views of the old ParlorNet server.

This script must be run against a checkout of commit 2094c09, the last commit
before the protocol change. It takes the path of that checkout as its
argument and puts it first on sys.path, so the old parlord.core, the old
plugins and the old bot strategies are the ones that run. It never writes into
that checkout.

The old core runs in this process. Each seat gets a fake connection, and so
does one watcher. Every request goes through Server.dispatch(sess, line), and
each connection signs in with HELO because the core runs with auth "none".
The script replaces parlord.core.table_seed with a function that returns one
fixed number, so the dice, deals and shuffles repeat. It also freezes
time.time, so the CLK line shows the whole turn time whatever the speed of the
run.

The moves come from the old bot. Games whose view lists the moves of the
player to move (Reversi, Mancala, Checkers, Backgammon, Dots and Boxes and the
shooting part of Naval Combat) play random_turn with a random.Random(rng_seed).
The other games (Five in a Row, Grid Words, Cannon Fire, Rummy Tile and the
placing part of Naval Combat) play the bot's smart function. That function
does not use random numbers, so the first game of such a file is played by
smart alone. In the later games one turn in five plays random_turn, which
gives other games. Each step of a staged turn is one entry. Grid Words
searches under a time limit, so a second run may play other games than the
first one. In the later games of Checkers, Backgammon and Rummy Tile, a step
of a turn is taken back at once (MOV <table> !undo, or reset for Rummy Tile)
in 8 steps out of 100, so that the views after a take-back are recorded too.

After the start and after every accepted MOV, the script asks for
VUE <table> TM on the connection of each seat and on the watcher's. It keeps
each reply without its first line (V type/ver seq) and without the final OK.
The bot's END and UND go in as MOV <table> !end and MOV <table> !undo. The
script also asks for VUE <table> T on each connection and stops if the reply
with M differs from it by anything but the M lines at its end.

Every ruleset of every game is recorded with its fewest seats and, when the
game allows more, with its most seats. Each file holds three whole games of at
most 400 entries, and a game that is longer is dropped for the next seed.

Run it from the root of the new repository:

    python3 tools/record_old_views.py /path/to/checkout-of-2094c09

The files go to tests/fixtures/vue_2094c09, or to the directory given with
--out. The options --only, --games and --max-plies narrow the run. The
fixtures are committed, and this script does not run in CI.
"""
import argparse
import asyncio
import gzip
import json
import os
import random
import sys
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
COMMIT = "2094c09"
TABLE_SEED = 7240210030153027331        # what table_seed returns in every recorded game
NOW = 1795000000.0                      # what time.time returns while recording (2026-11-18)
MAX_PLIES = 400
GAMES_PER_FILE = 3
MIX = 0.2                               # the share of random turns in the later games of a smart game
NAMES = ["amy", "bo", "cy", "di", "ed", "flo", "gus", "hal"]
WATCHER = "wat"

# Games with a move list play random_turn; the others play smart.
RANDOM_GAMES = {"reversi", "mancala", "checkers", "backgammon", "dotsandboxes", "navalcombat"}
# In the later games of these games, a step of a turn is sometimes taken back right away with this move.
RETRACT = {"checkers": "!undo", "backgammon": "!undo", "rummytile": "reset"}
RETRACT_SHARE = 0.08
GAMES = ["reversi", "fiveinarow", "mancala", "checkers", "backgammon", "dotsandboxes", "cannonfire",
         "gridwords", "rummytile", "navalcombat"]


class Skip(Exception):
    """This game cannot be used (too long, or it got stuck); the next rng seed is tried."""


class Unsupported(Exception):
    """The ruleset does not allow this number of seats."""


class Writer:
    def write(self, data):
        pass

    async def drain(self):
        pass

    def close(self):
        pass


class Conn:
    """What bot.play.NetTable needs: req(text) -> (data lines, final line). Every accepted MOV is
    recorded."""

    def __init__(self, rec, sess, seat):
        self.rec, self.sess, self.seat = rec, sess, seat

    async def req(self, text):
        lines = await self.rec.srv.dispatch(self.sess, text)
        data, final = lines[:-1], lines[-1]
        f = text.split()
        if f[0] == "MOV" and final.startswith("OK"):
            await self.rec.record(self.seat, f[2:])
        return data, final


class Recorder:
    def __init__(self, srv, tid, sessions, watcher, seats):
        self.srv, self.tid, self.sessions, self.watcher, self.seats = srv, tid, sessions, watcher, seats
        self.plies = []

    async def view(self, sess, flags):
        lines = await self.srv.dispatch(sess, "VUE %s %s" % (self.tid, flags))
        if not (lines[0].startswith("V ") and lines[-1] == "OK"):
            raise RuntimeError("unexpected VUE reply: %r" % (lines[:2] + lines[-1:]))
        return lines[1:-1]

    async def record(self, seat, move):
        views = {}
        for s, sess in [(i, self.sessions[i]) for i in range(self.seats)] + [(-1, self.watcher)]:
            tm = await self.view(sess, "TM")
            t = await self.view(sess, "T")
            rest = tm[len(t):]
            if tm[:len(t)] != t or any(not l.startswith("M ") for l in rest):
                raise RuntimeError("VUE TM is not VUE T plus M lines at the end (seat %d)" % s)
            views[str(s)] = tm
        self.plies.append({"seat": seat, "move": move, "status": self.srv.tables[self.tid].status,
                           "views": views})


async def play_one(srv, mod, key, rules, n, rng_seed, sessions, watcher, secs, mix, retract):
    """One whole game on a new table. Returns its record. mix: for a game that plays smart, the share of
    turns that play random_turn instead."""
    first = sessions[0]
    r = await srv.dispatch(first, "NEW %s %s players=%d" % (key, rules, n))
    if r[0].startswith("ERR BADOPT"):
        raise Unsupported(r[0])
    if not r[0].startswith("OK "):
        raise RuntimeError("NEW failed: %r" % r)
    tid = r[0].split()[1]
    for i in range(n):
        r = await srv.dispatch(sessions[i], "JON " + tid)
        if r != ["OK %d" % i]:
            raise RuntimeError("JON failed: %r" % r)
    r = await srv.dispatch(watcher, "SEE " + tid)
    if r != ["OK"]:
        raise RuntimeError("SEE failed: %r" % r)
    table = srv.tables[tid]
    if table.status != "playing":
        raise RuntimeError("the game did not start")
    rec = Recorder(srv, tid, sessions, watcher, n)
    await rec.record(None, None)
    from bot.play import NetTable
    rng = random.Random(rng_seed)

    name = key.split("/")[0]
    taken_back = RETRACT.get(name)

    class Table(NetTable):
        async def move(self, text):
            final = await super().move(text)
            if (taken_back and retract and final.startswith("OK") and text not in ("!end", "!undo", "reset")
                    and rng.random() < retract):
                final = await super().move(taken_back)
            return final

        async def end(self):
            return await self.move("!end")

        async def undo(self):
            return await self.move("!undo")

    tables = [Table(Conn(rec, sessions[i], i), tid, i, pace=0, rng=rng) for i in range(n)]
    style = "random" if name in RANDOM_GAMES else "smart"
    failures = 0
    while table.status == "playing":
        acted = False
        for seat in range(n):
            v = await tables[seat].view()
            if v is None or v.over or not mod.my_turn(v, seat) or mod.dropped(v, seat):
                continue
            before = len(rec.plies)
            if style == "random" or (mix and rng.random() < mix):
                await mod.random_turn(tables[seat], v)
            elif name == "gridwords":
                await mod.smart(tables[seat], v, secs)
            else:
                await mod.smart(tables[seat], v)
            if len(rec.plies) == before:
                v = await tables[seat].view()
                await mod.random_turn(tables[seat], v)
            if len(rec.plies) == before:
                failures += 1
                if failures > 3:
                    raise Skip("stuck at ply %d" % before)
            else:
                failures = 0
            acted = True
            break
        if not acted:
            raise Skip("nobody can act")
        if len(rec.plies) > MAX_PLIES:
            raise Skip("longer than %d plies" % MAX_PLIES)
    last = rec.plies[-1]
    for s, lines in last["views"].items():
        if not any(l.startswith("S Game over") for l in lines):
            raise RuntimeError("the last view of seat %s does not say Game over" % s)
    return {"rng_seed": rng_seed, "mix": mix if style == "smart" else None,
            "retract": retract if taken_back else None, "plies": rec.plies}


async def start_server(plugin_dir):
    from parlord.core import Server
    srv = Server(plugin_dir, "test", ":memory:", "none")
    await srv.load_plugins()
    return srv


async def stop_server(srv):
    for p in srv.plugins.values():
        await p.process.close()


async def sign_in(srv, n):
    """A connection for each of n seats and one for the watcher, all signed in."""
    from parlord.core import Session
    out = []
    for name in NAMES[:n] + [WATCHER]:
        sess = Session(Writer())
        if await srv.dispatch(sess, "HELO " + name) != ["OK -"]:
            raise RuntimeError("HELO failed")
        out.append(sess)
    return out[:-1], out[-1]


async def record_set(plugin_dir, game, rules, n, out_dir, games, secs):
    """The games of one ruleset with n seats, on a server of their own, written to one file."""
    from parlord import core
    from bot import games as bot_games
    srv = await start_server(plugin_dir)
    try:
        key = next(k for k, p in srv.plugins.items() if os.path.basename(os.path.dirname(p.path)) == game)
        mod = bot_games.get(key)
        sessions, watcher = await sign_in(srv, n)
        out, seed = [], 0
        while len(out) < games:
            seed += 1
            if seed > 40:
                raise RuntimeError("no usable games for %s %s %d" % (key, rules, n))
            try:
                with mock.patch.object(core, "table_seed", return_value=TABLE_SEED), \
                        mock.patch("time.time", return_value=NOW):
                    mix = MIX if out else 0.0
                    out.append(await play_one(srv, mod, key, rules, n, seed, sessions, watcher, secs, mix, RETRACT_SHARE if out else 0.0))
            except Unsupported as e:
                print("  no %s %s with %d seats: %s" % (key, rules, n, e), flush=True)
                return
            except Skip as e:
                print("  skipped %s %s %d seed %d: %s" % (key, rules, n, seed, e), flush=True)
                await stop_server(srv)          # the skipped table still runs: start over on a new server
                srv = await start_server(plugin_dir)
                sessions, watcher = await sign_in(srv, n)
        doc = {"commit": COMMIT, "game": key, "rules": rules, "players": n, "options": {},
               "table_seed": TABLE_SEED, "now": NOW, "names": NAMES[:n], "watcher": WATCHER, "games": out}
        path = os.path.join(out_dir, "%s-%s-%d.json.gz" % (key.split("/")[0], rules, n))
        data = json.dumps(doc, separators=(",", ":")).encode()
        with open(path, "wb") as raw, gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=0) as z:
            z.write(data)
        print("%s: %s, %d games, entries %s, %d bytes" % (
            os.path.basename(path), key, len(out), [len(g["plies"]) for g in out], os.path.getsize(path)), flush=True)
    finally:
        await stop_server(srv)


async def record_file(plugin_dir, game, out_dir, games, secs, max_plies):
    """Every ruleset of one game, with its fewest and its most seats."""
    global MAX_PLIES
    MAX_PLIES = max_plies
    srv = await start_server(plugin_dir)
    info = next(p.info for k, p in srv.plugins.items() if os.path.basename(os.path.dirname(p.path)) == game)
    await stop_server(srv)
    for rules in info["rules"]:
        for n in sorted({info["min"], info["max"]}):
            await record_set(plugin_dir, game, rules, n, out_dir, games, secs)


def main():
    ap = argparse.ArgumentParser(description="Record the views of whole games from the old ParlorNet server.")
    ap.add_argument("checkout", help="a checkout of commit %s of parlornet" % COMMIT)
    ap.add_argument("--out", default=os.path.join(os.path.dirname(HERE), "tests", "fixtures", "vue_2094c09"))
    ap.add_argument("--only", action="append", help="record only this game (a plugin directory name)")
    ap.add_argument("--games", type=int, default=GAMES_PER_FILE, help="whole games in each file")
    ap.add_argument("--max-plies", type=int, default=MAX_PLIES)
    ap.add_argument("--gridwords-secs", type=float, default=0.3, help="the bot's search time for a Grid Words turn")
    a = ap.parse_args()
    checkout = os.path.abspath(a.checkout)
    sys.dont_write_bytecode = True
    os.environ["PYTHONDONTWRITEBYTECODE"] = "1"
    sys.path.insert(0, checkout)
    import subprocess
    head = subprocess.run(["git", "-C", checkout, "rev-parse", "--short=7", "HEAD"], capture_output=True, text=True)
    if head.stdout.strip() != COMMIT:
        sys.exit("%s is at %r, not at %s" % (checkout, head.stdout.strip(), COMMIT))
    os.makedirs(a.out, exist_ok=True)
    plugin_dir = os.path.join(checkout, "plugins")
    for game in a.only or GAMES:
        print(game, flush=True)
        asyncio.run(record_file(plugin_dir, game, a.out, a.games, a.gridwords_secs, a.max_plies))


if __name__ == "__main__":
    main()
