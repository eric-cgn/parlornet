"""Analytics (docs/analytics.md): the event stream and its stack of providers.

What is tested, rule by rule: an event's shape (parlord/analytics.py); every provider called for every event,
a provider that raises and one that blocks leaving the others and the caller alone, and queue drops counted
(adapters/providers.py); the built-in provider's retention sweep and its digest; custom providers loaded from a
directory, a broken file among them; the intake over HTTP with and without the key and with malformed input
(adapters/analytics.py); the core's ANALYTICS requests, its queue and its settings; each kind of event arriving; and
the traffic section of the daily summary. The core and the extension channel run in the test's own event loop.

    python3 -m unittest discover -s tests -p "test_analytics.py"
"""
import asyncio
import json
import os
import queue
import shutil
import sys
import tempfile
import threading
import time
import unittest
from types import SimpleNamespace
from unittest import mock

from test_alerts import Base
from test_auth import frontend, public, server
from test_core import ROOT, make_keys
from test_signup_limits import admin

sys.path.insert(0, ROOT)
from adapters import analytics as EXT, common, providers as P, report, web  # noqa: E402
from adapters.common import CoreClient  # noqa: E402
from parlord import alerts as AL, allowance, analytics as A, frontends, wire  # noqa: E402
from parlord.core import Server, Session  # noqa: E402
from speed import pending  # noqa: E402

KEYS = make_keys("analytics", "web", "telnet")


def wait_for(test, check, secs=5.0, what="the condition"):
    """Wait (without blocking the loop's threads) until check() is true."""
    end = time.time() + secs
    while not check():
        if time.time() > end:
            test.fail("timed out waiting for %s" % what)
        time.sleep(0.005)


async def until(test, check, secs=5.0, what="the condition"):
    end = time.time() + secs
    while not check():
        if time.time() > end:
            test.fail("timed out waiting for %s" % what)
        await asyncio.sleep(0.01)


def T(*fields):
    """A line of these fields, joined with TAB as the wire does."""
    return "\t".join(str(f) for f in fields)


async def req(srv, sess, *fields):
    """One request, as its fields -> the lines of the reply."""
    return await srv.dispatch(sess, wire.join(*fields))


async def hello(srv, sess, name):
    """Sign in as name, or sign up when the name is new (sign-in none) -> the final line."""
    out = await req(srv, sess, "SIGNIN", name)
    if out[-1].startswith("ERROR\tNOPLAYER"):
        out = await req(srv, sess, "REGISTER", name)
    return out[-1]


def event(name="web.page", **kw):
    return P.Event(name, kw.pop("time", time.time()), kw.pop("actor", None), kw.pop("addr", None), kw)


class Recorder(P.Provider):
    name = "recorder"

    def __init__(self):
        self.got = []
        self.ticks = 0
        self.closed = False

    def handle(self, event):
        self.got.append(event)

    def tick(self):
        self.ticks += 1

    def close(self):
        self.closed = True


class Raiser(P.Provider):
    name = "raiser"

    def handle(self, event):
        raise RuntimeError("this provider always fails")

    def tick(self):
        raise RuntimeError("and its tick too")


class Blocker(P.Provider):
    name = "blocker"

    def __init__(self):
        self.entered, self.release = threading.Event(), threading.Event()

    def handle(self, event):
        self.entered.set()
        self.release.wait(30)


# ---- an event --------------------------------------------------------------------------------------------------

class Shape(unittest.TestCase):
    def test_a_good_event_and_its_defaults(self):
        now = 1800000000.0
        e = A.clean_event({"name": "web.page", "actor": "ann", "addr": "::ffff:203.0.113.7",
                           "props": {"path": "/", "status": 200, "ratio": 0.5, "crawler": "", "x": None, "ok": True}}, now)
        self.assertEqual(e, {"name": "web.page", "time": now, "actor": "ann", "addr": "203.0.113.7",
                             "props": {"path": "/", "status": 200, "ratio": 0.5, "crawler": "", "ok": True}})
        e = A.clean_event({"name": "a"}, now)
        self.assertEqual((e["actor"], e["addr"], e["props"]), (None, None, {}))
        self.assertEqual(A.clean_event({"name": "x.y_z.q", "addr": "2001:db8::1"}, now)["addr"], "2001:db8::1")

    def test_what_is_refused(self):
        now = 1800000000.0
        for bad in ("text", ["a"], {}, {"name": "Web.Page"}, {"name": "web page"}, {"name": "web."}, {"name": "1a"},
                    {"name": "a" * 41}, {"name": "a.b.c.d.e"}, {"name": "a", "extra": 1},
                    {"name": "a", "time": "yesterday"}, {"name": "a", "time": True}, {"name": "a", "time": 1.0},
                    {"name": "a", "time": now + 2 * 86400}, {"name": "a", "time": float("nan")},
                    {"name": "a", "actor": 5}, {"name": "a", "addr": "not an address"}, {"name": "a", "addr": "1.2.3"},
                    {"name": "a", "props": []}, {"name": "a", "props": {"k%d" % i: 1 for i in range(A.PROPS_MOST + 1)}},
                    {"name": "a", "props": {"Bad": 1}}, {"name": "a", "props": {"k": [1]}},
                    {"name": "a", "props": {"k": {"a": 1}}}, {"name": "a", "props": {"k": 2 ** 60}},
                    {"name": "a", "props": {"k": float("inf")}}, {"name": "a", "props": {"a" * 21: 1}}):
            with self.assertRaises(ValueError, msg=repr(bad)):
                A.clean_event(bad, now)

    def test_text_is_printable_ascii_and_short(self):
        e = A.clean_event({"name": "a", "actor": "x" * 60, "props": {"t": "café\x00 " + "y" * 200}})
        self.assertEqual(len(e["actor"]), A.ACTOR_MOST)
        self.assertEqual(len(e["props"]["t"]), A.TEXT_MOST)
        self.assertTrue(e["props"]["t"].startswith("caf??"))

    def test_the_events_list_is_what_the_docs_name(self):
        with open(os.path.join(ROOT, "docs", "analytics.md"), encoding="utf-8") as f:
            text = f.read()
        for name, (who, props, what) in A.EVENTS.items():
            self.assertRegex(name, A.NAME_RE)
            self.assertIn("`%s`" % name, text)
            for prop in [p.strip() for p in props.split(",") if p.strip()]:
                self.assertIn("`%s`" % prop, text, (name, prop))
        for key in A.SETTINGS + ("PARLOR_CUSTOM_DIR", "ANALYTICS"):
            self.assertIn("`%s`" % key, text)


# ---- the stack of providers --------------------------------------------------------------------------------------

class Stacking(unittest.TestCase):
    def stack(self, *providers, **kw):
        logs = []
        s = P.Stack(list(providers), log=logs.append, **kw)
        s.start()
        self.addCleanup(s.stop)
        s.logs = logs
        return s

    def test_every_provider_is_called_for_every_event_in_order(self):
        rs = [Recorder(), Recorder(), Recorder()]
        s = self.stack(*rs)
        self.assertEqual([r.name for r in s.runners], ["recorder"] * 3)
        for i in range(200):
            s.emit(event("a.b", n=i))
        wait_for(self, lambda: all(len(r.got) == 200 for r in rs), what="three providers to get 200 events")
        for r in rs:
            self.assertEqual([e.props["n"] for e in r.got], list(range(200)))
        self.assertEqual([st["handled"] for st in s.status()], [200] * 3)
        self.assertEqual(s.emitted, 200)

    def test_what_a_provider_does_with_an_event_is_its_own_business(self):
        class Ignores(P.Provider):
            def handle(self, event):
                pass

        class Counts(P.Provider):
            n = 0

            def handle(self, event):
                self.n += 1
        c, r = Counts(), Recorder()
        s = self.stack(Ignores(), c, r)
        for _ in range(20):
            s.emit(event())
        wait_for(self, lambda: len(r.got) == 20 and c.n == 20)
        self.assertEqual([st["name"] for st in s.status()], ["Ignores", "Counts", "recorder"])

    def test_a_provider_that_raises_leaves_the_others_and_the_caller_alone(self):
        good = Recorder()
        s = self.stack(Raiser(), good)
        for i in range(50):
            s.emit(event(n=i))                  # never raises
        wait_for(self, lambda: len(good.got) == 50)
        wait_for(self, lambda: s.status()[0]["errors"] >= 50)
        bad = s.status()[0]
        self.assertEqual(bad["handled"], 0)
        self.assertGreaterEqual(bad["errors"], 50)
        self.assertIn("RuntimeError", bad["last_error"])
        self.assertEqual(s.status()[1]["errors"], 0)
        self.assertEqual(len([l for l in s.logs if "raiser failed" in l]), 1)       # logged, but not for each event

    def test_a_provider_that_blocks_leaves_the_others_and_the_caller_alone(self):
        blocker, good = Blocker(), Recorder()
        s = P.Stack([blocker, good], log=lambda text: None)
        s.runners[0].queue = queue.Queue(5)       # the blocker's queue is small, the other's is not
        s.start()
        self.addCleanup(s.stop)
        s.emit(event(n=-1))
        self.assertTrue(blocker.entered.wait(5))
        t = time.time()
        for i in range(99):
            s.emit(event(n=i))                  # the blocker's queue holds 5, and the rest are dropped
        self.assertLess(time.time() - t, 1.0, "emit waited for a provider")
        wait_for(self, lambda: len(good.got) == 100, what="the good provider to get every event")
        stuck, ok = s.status()
        self.assertEqual((stuck["handled"], stuck["queued"], stuck["dropped"]), (0, 5, 94))
        self.assertEqual((ok["handled"], ok["dropped"]), (100, 0))
        blocker.release.set()

    def test_queue_drops_are_counted(self):
        blocker = Blocker()
        s = self.stack(blocker, size=3)
        s.emit(event())
        self.assertTrue(blocker.entered.wait(5))
        for _ in range(10):
            s.emit(event())
        self.assertEqual(s.status()[0]["dropped"], 7)
        self.assertEqual(s.status()[0]["queued"], 3)
        blocker.release.set()
        wait_for(self, lambda: s.status()[0]["handled"] == 4, what="the queue to empty")
        self.assertEqual(s.status()[0]["dropped"], 7)

    def test_a_provider_cannot_change_what_the_others_get(self):
        class Meddler(P.Provider):
            def handle(self, event):
                event.props["path"] = "/changed"

        good = Recorder()
        s = self.stack(Meddler(), good)
        s.emit(event(path="/"))
        wait_for(self, lambda: good.got)
        wait_for(self, lambda: s.status()[0]["errors"] == 1)
        self.assertEqual(good.got[0].props["path"], "/")
        copy = good.got[0].as_dict()
        copy["props"]["path"] = "/mine"
        self.assertEqual(good.got[0].props["path"], "/")

    def test_tick_comes_without_events_and_close_when_it_stops(self):
        r = Recorder()
        s = P.Stack([r], tick_secs=0.02)
        s.start()
        wait_for(self, lambda: r.ticks >= 3, what="ticks")
        s.stop()
        self.assertTrue(r.closed)

    def test_a_provider_named_by_its_class_when_it_has_no_name(self):
        class Plain(P.Provider):
            pass
        self.assertEqual(P.provider_name(Plain()), "Plain")
        Plain.name = "x" * 90 + "\x07"
        self.assertEqual(len(P.provider_name(Plain())), P.NAME_MOST)


# ---- the built-in provider ---------------------------------------------------------------------------------------

class BuiltIn(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="pnanalytics")
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.path = os.path.join(self.dir, "analytics.db")
        self.now = [1800000000.0]

    def make(self, keep=7):
        b = P.BuiltIn(self.path, keep, clock=lambda: self.now[0])
        self.addCleanup(lambda: b.con and b.close())
        return b

    def test_it_writes_what_it_gets(self):
        b = self.make()
        b.handle(event("web.page", time=self.now[0], addr="203.0.113.7", actor=None, path="/", status=200))
        b.handle(event("signin.ok", time=self.now[0] + 1, actor="ann", method="password"))
        got = b.events()
        self.assertEqual([e.name for e in got], ["web.page", "signin.ok"])
        self.assertEqual((got[0].addr, dict(got[0].props)), ("203.0.113.7", {"path": "/", "status": 200}))
        self.assertEqual(got[1].actor, "ann")
        b.close()
        self.assertEqual(len(self.make().events()), 2)          # on disk

    def test_it_keeps_events_for_keep_days_and_the_sweep_deletes_the_rest(self):
        b = self.make(keep=7)
        day = 86400
        for age in (9, 8, 6.5, 1, 0):
            b.handle(event(time=self.now[0] - age * day, age=age))
        self.assertEqual(b.sweep(), 2)                          # the 8 and 9 day old ones
        self.assertEqual(sorted(e.props["age"] for e in b.events()), [0, 1, 6.5])
        self.now[0] += 2 * day                                  # two days on: the 6.5 and the 1 day old ones go
        self.assertEqual(b.sweep(), 1)
        self.assertEqual(sorted(e.props["age"] for e in b.events()), [0, 1])
        b.keep_days = 3
        self.now[0] += 0.5 * day                                # the events are 2.5 and 3.5 days old now
        self.assertEqual(b.sweep(), 1)
        self.assertEqual([e.props["age"] for e in b.events()], [0])

    def test_the_sweep_runs_when_it_opens_and_every_hour_from_tick(self):
        b = self.make(keep=2)
        b.handle(event(time=self.now[0] - 3 * 86400, old=1))
        b.handle(event(time=self.now[0], old=0))
        b.close()
        b = self.make(keep=1)                                   # opening it sweeps, and keeps what is a day old or less
        self.assertEqual([e.props["old"] for e in b.events()], [0])
        b.handle(event(time=self.now[0] - 0.99 * 86400, old=2))
        self.now[0] += 1800                                     # the new one is now over a day old
        b.tick()                                                # but it is not an hour since the last sweep
        self.assertEqual(len(b.events()), 2)
        self.now[0] += 1900
        b.tick()
        self.assertEqual([e.props["old"] for e in b.events()], [0])

    def test_rows_are_written_in_batches(self):
        b = self.make()
        for i in range(b.BATCH - 1):
            b.handle(event(n=i))
        self.assertEqual(b.con.execute("SELECT COUNT(*) FROM events").fetchone()[0], 0)
        b.handle(event(n=0))
        self.assertEqual(b.con.execute("SELECT COUNT(*) FROM events").fetchone()[0], b.BATCH)
        b.handle(event(n=1))
        self.now[0] += b.FLUSH_SECS
        b.tick()
        self.assertEqual(b.con.execute("SELECT COUNT(*) FROM events").fetchone()[0], b.BATCH + 1)

    def test_clear_and_count(self):
        b = self.make()
        for i in range(5):
            b.handle(event(time=self.now[0] - i))
        self.assertEqual(b.count(), (5, self.now[0] - 4))
        self.assertEqual(b.clear(), 5)
        self.assertEqual(b.count(), (0, None))

    def test_the_digest(self):
        b = self.make()
        t = self.now[0]
        add = lambda name, at=t, **kw: b.handle(event(name, time=at, **kw))        # noqa: E731
        for _ in range(3):
            add("conn.open", addr="198.51.100.1", ext="telnet", port=6502)
        add("conn.open", addr="198.51.100.2", ext="native", port=6501)
        add("conn.open", addr="198.51.100.2", port=6513)
        for i in range(8):
            add("web.page", addr="203.0.113.%d" % (i % 4), path="/" if i < 5 else "/lobby.htm", status=200,
                crawler="Googlebot" if i < 2 else "")
        add("conn.failed", addr="192.0.2.9", ext="native", port=6501, reason="protocol")
        add("conn.failed", addr="192.0.2.9", ext="native", port=6501, reason="timeout")
        add("conn.failed", addr="192.0.2.9", ext="native", port=6501, reason="protocol")
        add("limit.hit", addr="192.0.2.9", limit="signup")
        add("table.started", game="reversi")                    # no address
        add("web.page", at=t - 5000, addr="203.0.113.99", path="/old", status=200, crawler="")    # outside the period
        d = b.digest(t - 100, t + 100)
        self.assertEqual(d["events"], 18)
        self.assertEqual(d["connections"], [["telnet (6502)", 3], ["native (6501)", 1], ["port 6513", 1]])
        self.assertEqual(d["web"], {"requests": 8, "crawler": 2, "paths": [["/", 5], ["/lobby.htm", 3]]})
        self.assertEqual(d["addresses"]["distinct"], 7)
        self.assertEqual(d["addresses"]["busiest"][0], ["192.0.2.9", 4])
        self.assertEqual(d["failed"], {"count": 3, "reasons": [["protocol", 2], ["timeout", 1]]})
        self.assertEqual(d["refused"], {"count": 1, "limits": [["signup", 1]]})
        self.assertEqual((d["since"], d["until"]), (t - 100, t + 100))
        json.dumps(d)
        empty = b.digest(t + 1000, t + 2000)
        self.assertEqual((empty["events"], empty["connections"], empty["web"]["requests"]), (0, [], 0))


    def test_the_play_digest(self):
        b = self.make()
        t, day = self.now[0], 86400
        add = lambda name, at=t, actor=None, **kw: b.handle(event(name, time=at, actor=actor, **kw))      # noqa: E731
        for vs in (True, True, False, False):
            add("table.started", game="reversi", players=2, vs_bot=vs, public=True)
        add("table.started", game="checkers", players=2, vs_bot=False, public=False)
        for i in range(10):
            add("turn.played", actor="ann" if i % 2 else "ben", game="reversi", players=2, bot=False)
        for i in range(6):
            add("turn.played", actor="robo", game="reversi", players=2, bot=True)
        for i in range(3):
            add("turn.played", actor="cy", game="checkers", players=2, bot=False)
        for outcome, turns in (("won", 30), ("draw", 40), ("resigned", 20), ("abandoned", 5)):
            add("game.finished", game="reversi", players=2, turns=turns, outcome=outcome, vs_bot=False, minutes=3)
        add("signin.ok", actor="ann", method="password", new=False)
        add("signin.ok", actor="dee", method="password", new=True)
        add("signin.ok", actor="robo", method="bot", new=True)                  # a bot is not a player
        add("signin.ok", actor="eve", at=t - 3 * day, method="password", new=False)      # active in the week only
        add("turn.played", at=t - 8 * day, actor="old", game="reversi", players=2, bot=False)    # beyond the week
        for why in ("taken", "taken", "limit"):
            add("signup.refused", addr="203.0.113.5", why=why)
        for at, n, web, tel in ((t + 10, 3, 2, 1), (t + 310, 7, 4, 3), (t + 610, 5, 5, 0)):
            add("presence", at=at, players=n, tables=1, ext_web=web, ext_telnet=tel)
        add("presence", at=t - 3 * day, players=99, tables=0, ext_web=99)       # before the period
        d = b.digest(t - 100, t + 1000)["play"]
        self.assertEqual(d["games"], [
            {"g": "reversi", "started": 4, "vs_bot": 2, "people": 10, "bots": 6, "finished": 3, "turns": 90,
             "abandoned": 1},
            {"g": "checkers", "started": 1, "vs_bot": 0, "people": 3, "bots": 0, "finished": 0, "turns": 0,
             "abandoned": 0}])
        p = d["players"]
        self.assertEqual((p["active"], p["new"], p["refused"]), (4, 1, [["taken", 2], ["limit", 1]]))        # ann, ben, cy and dee
        self.assertEqual(p["peak"], {"players": 7, "at": t + 310})
        self.assertEqual(p["ways"], [["web", 11], ["telnet", 4]])
        self.assertEqual(p["days"], 7)
        week = b.digest(t - 100, t + 1000)["play"]["players"]["week"]
        self.assertEqual(week, 5)           # ann, ben, cy, dee and eve; not "old", not the bot
        self.assertNotIn("robo", json.dumps(d))
        for key in ("ann", "ben", "cy", "dee", "eve", "203.0.113"):
            self.assertNotIn('"%s' % key, json.dumps(d))

    def test_the_week_is_as_far_back_as_events_are_kept(self):
        b = self.make(keep=3)
        b.handle(event("signin.ok", time=self.now[0], actor="ann", method="none", new=False))
        self.assertEqual(b.digest(self.now[0] - 10, self.now[0] + 10)["play"]["players"]["days"], 3)


# ---- the operator's own providers ---------------------------------------------------------------------------------

GOOD = '''
from adapters.providers import Provider, BuiltIn

class Mine(Provider):
    name = "mine"
    def handle(self, event):
        pass

class NotAProvider:
    pass
'''


class Custom(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="pncustom")
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.logs = []

    def write(self, name, text):
        with open(os.path.join(self.dir, name), "w") as f:
            f.write(text)

    def load(self, **kw):
        return P.load_custom(self.dir, self.logs.append, **kw)

    def test_a_file_with_a_provider_is_loaded_and_what_it_imports_is_not(self):
        self.write("good.py", GOOD)
        found, problems = self.load()
        self.assertEqual([P.provider_name(p) for p in found], ["mine"])
        self.assertEqual(problems, [])
        self.assertTrue(any("mine loaded from good.py" in l for l in self.logs))

    def test_a_broken_file_is_logged_and_skipped_and_the_others_load(self):
        self.write("a_syntax.py", "def (:\n")
        self.write("b_import.py", "import no_such_module_at_all\n")
        self.write("c_raises.py", "raise ValueError('at import')\n")
        self.write("d_exits.py", "import sys\nsys.exit(3)\n")
        self.write("e_none.py", "x = 1\n")
        self.write("f_init.py", "from adapters.providers import Provider\n"
                                "class Bad(Provider):\n    def __init__(self):\n        raise OSError('no file')\n")
        self.write("g_good.py", GOOD)
        self.write("h_second.py", GOOD.replace("Mine", "Second").replace('"mine"', '"second"'))
        found, problems = self.load()
        self.assertEqual([P.provider_name(p) for p in found], ["mine", "second"])
        self.assertEqual([f for f, _ in problems], ["a_syntax.py", "b_import.py", "c_raises.py", "d_exits.py",
                                                    "e_none.py", "f_init.py"])
        why = dict(problems)
        self.assertIn("SyntaxError", why["a_syntax.py"])
        self.assertIn("ModuleNotFoundError", why["b_import.py"])
        self.assertIn("ValueError: at import", why["c_raises.py"])
        self.assertIn("SystemExit", why["d_exits.py"])
        self.assertIn("no subclass of Provider", why["e_none.py"])
        self.assertIn("OSError: no file", why["f_init.py"])
        for f, _ in problems:
            self.assertTrue(any(f in l and "skipped" in l for l in self.logs), f)

    def test_files_that_are_not_providers_files_are_left_alone(self):
        self.write("_private.py", GOOD)
        self.write(".hidden.py", GOOD)
        self.write("notes.txt", GOOD)
        os.mkdir(os.path.join(self.dir, "sub.py"))
        self.assertEqual(self.load(), ([], []))
        self.assertEqual(P.load_custom(os.path.join(self.dir, "missing"), self.logs.append), ([], []))

    def test_a_file_that_takes_too_long_is_skipped(self):
        self.write("a_slow.py", "import time\ntime.sleep(5)\n")
        self.write("b_good.py", GOOD)
        t = time.time()
        found, problems = self.load(wait=0.2)
        self.assertLess(time.time() - t, 2)
        self.assertEqual([P.provider_name(p) for p in found], ["mine"])
        self.assertIn("took longer", problems[0][1])

    def test_the_example_provider_appends_json_lines(self):
        example = os.path.join(ROOT, "deploy", "custom-example", "example_org.py")
        shutil.copy(example, self.dir)
        data = os.path.join(self.dir, "data")
        os.mkdir(data)
        with mock.patch.dict(os.environ, {"PARLOR_ANALYTICS_DATA": data}):
            found, problems = self.load()
        self.assertEqual(problems, [])
        self.assertEqual([P.provider_name(p) for p in found], ["example.org"])
        s = P.Stack(found)
        s.start()
        s.emit(event("web.page", actor="ann", addr="203.0.113.7", path="/"))
        s.emit(event("signin.ok", method="none"))
        s.stop()
        with open(os.path.join(data, "example.org.jsonl")) as f:
            lines = [json.loads(l) for l in f]
        self.assertEqual([l["name"] for l in lines], ["web.page", "signin.ok"])
        self.assertEqual((lines[0]["site"], lines[0]["addr"], lines[0]["props"]), ("example.org", "203.0.113.7",
                                                                                   {"path": "/"}))

    def test_the_extension_builds_its_stack_from_the_built_in_one_and_the_custom_ones(self):
        self.write("good.py", GOOD)
        self.write("broken.py", "raise RuntimeError\n")
        data = os.path.join(self.dir, "data")
        stack, builtin, problems = EXT.build(data, self.dir, 3, self.logs.append)
        self.addCleanup(builtin.close)
        self.assertEqual([r.name for r in stack.runners], ["built-in", "mine"])
        self.assertEqual((builtin.keep_days, [f for f, _ in problems]), (3, ["broken.py"]))
        self.assertTrue(os.path.exists(os.path.join(data, "analytics.db")))
        self.assertEqual(os.environ["PARLOR_ANALYTICS_DATA"], data)


# ---- the intake over HTTP ----------------------------------------------------------------------------------------

KEY = "a-shared-key-of-sixteen-or-more"


def post(body, key=KEY, path="/events", method="POST", length=True, extra=""):
    if not isinstance(body, bytes):
        body = json.dumps(body).encode()
    head = "%s %s HTTP/1.1\r\nHost: intake.example.org\r\n" % (method, path)
    if key is not None:
        head += "X-Analytics-Key: %s\r\n" % key
    if length:
        head += "Content-Length: %d\r\n" % len(body)
    return (head + extra + "\r\n").encode() + body


class Intaking(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.rec = Recorder()
        self.stack = P.Stack([self.rec])
        self.stack.start()
        self.addCleanup(self.stack.stop)
        self.clock = [1800000000.0]
        self.intake = EXT.Intake(self.stack, KEY, clock=lambda: self.clock[0])
        self.server = await asyncio.start_server(self.intake.handle, "127.0.0.1", 0, limit=8192)
        self.port = self.server.sockets[0].getsockname()[1]
        self.addCleanup(self.server.close)

    async def send(self, raw):
        """-> (status, JSON body)."""
        r, w = await asyncio.open_connection("127.0.0.1", self.port)
        w.write(raw)
        data = await asyncio.wait_for(r.read(), 5)
        w.close()
        head, _, body = data.partition(b"\r\n\r\n")
        self.assertTrue(head.startswith(b"HTTP/1.1 "), data)
        return int(head.split()[1]), json.loads(body)

    def event(self, **kw):
        return dict({"name": "host.request", "time": self.clock[0], "addr": "203.0.113.5",
                     "props": {"path": "/index.html", "status": 200}}, **kw)

    async def test_a_batch_with_the_key_reaches_every_provider(self):
        status, body = await self.send(post({"events": [self.event(), self.event(name="host.deploy", addr=None,
                                                                                 actor=None, props={})]}))
        self.assertEqual((status, body), (200, {"ok": True, "accepted": 2}))
        await until(self, lambda: len(self.rec.got) == 2)
        self.assertEqual([e.name for e in self.rec.got], ["host.request", "host.deploy"])
        self.assertEqual((self.rec.got[0].addr, dict(self.rec.got[0].props)), ("203.0.113.5",
                                                                               {"path": "/index.html", "status": 200}))
        self.assertEqual(self.intake.stats(), {"on": True, "accepted": 2, "refused": 0})

    async def test_a_minimal_event_needs_only_a_name(self):
        status, body = await self.send(post({"events": [{"name": "host.up"}]}))
        self.assertEqual(status, 200)
        await until(self, lambda: self.rec.got)
        self.assertEqual(self.rec.got[0].time, self.clock[0])

    async def test_without_the_key_or_with_a_wrong_one_nothing_is_taken(self):
        for key in (None, "", "wrong-key-of-sixteen-or-more", KEY + "x", KEY[:-1]):
            status, body = await self.send(post({"events": [self.event()]}, key=key))
            self.assertEqual(status, 401, key)
            self.assertFalse(body["ok"])
        await asyncio.sleep(0.1)
        self.assertEqual(self.rec.got, [])
        self.assertEqual(self.intake.accepted, 0)

    async def test_malformed_input_is_refused_with_the_reason(self):
        cases = [(b"not json", "the body is not JSON"), (b"\xff\xfe", "the body is not JSON"),
                 (b"[1]", 'the body is {"events": [...]}'), (b'{"events": 5}', 'the body is {"events": [...]}'),
                 (b'{"events": [], "more": 1}', 'the body is {"events": [...]}'),
                 (b'{"events": []}', "1 to 200 events"),
                 (json.dumps({"events": [self.event()] * 201}).encode(), "1 to 200 events"),
                 (json.dumps({"events": [self.event(), {"name": "Bad Name"}]}).encode(), "events[1]: name is"),
                 (json.dumps({"events": [self.event(addr="999.1.1.1")]}).encode(), "events[0]: addr is"),
                 (json.dumps({"events": [self.event(props={"k": [1]})]}).encode(), "events[0]: k is"),
                 (json.dumps({"events": [self.event(nope=1)]}).encode(), "events[0]: nope is not a field"),
                 (json.dumps({"events": ["text"]}).encode(), "events[0]: an event is a JSON object")]
        for body, why in cases:
            status, doc = await self.send(post(body))
            self.assertEqual(status, 400, body[:40])
            self.assertIn(why, doc["error"], body[:40])
        await asyncio.sleep(0.1)
        self.assertEqual(self.rec.got, [])                  # a batch with one bad event takes none of them
        self.assertEqual(self.intake.refused, len(cases))

    async def test_wrong_requests(self):
        self.assertEqual((await self.send(post({}, method="GET")))[0], 405)
        self.assertEqual((await self.send(post({}, method="PUT")))[0], 405)
        self.assertEqual((await self.send(post({}, path="/")))[0], 404)
        self.assertEqual((await self.send(post({"events": [self.event()]}, path="/events?x=1")))[0], 200)
        self.assertEqual((await self.send(post(b"{}", length=False)))[0], 411)
        self.assertEqual((await self.send(post(b"{}", extra="Content-Length: 2\r\nTransfer-Encoding: chunked\r\n",
                                               length=False)))[0], 400)
        self.assertEqual((await self.send(post(b"", length=False,
                                               extra="Content-Length: %d\r\n" % (EXT.HTTP_BODY + 1))))[0], 413)
        self.assertEqual((await self.send(b"hello\r\n\r\n"))[0], 400)
        self.assertEqual((await self.send(b"GET / HTTP/1.1\r\nX-Long: " + b"a" * 9000 + b"\r\n\r\n"))[0], 431)

    async def test_an_address_that_posts_too_often_waits(self):
        for _ in range(EXT.HTTP_RATE[0]):
            self.assertEqual((await self.send(post({"events": [self.event()]})))[0], 200)
        status, body = await self.send(post({"events": [self.event()]}))
        self.assertEqual(status, 429)
        self.assertIn("too many posts", body["error"])
        self.clock[0] += EXT.HTTP_RATE[1]
        self.assertEqual((await self.send(post({"events": [self.event()]})))[0], 200)

    async def test_an_address_that_sends_wrong_keys_too_often_is_shut_out_even_with_the_right_one(self):
        for _ in range(EXT.HTTP_FAILS[0]):
            self.assertEqual((await self.send(post({}, key="no")))[0], 401)
        status, body = await self.send(post({"events": [self.event()]}))
        self.assertEqual(status, 429)
        self.assertIn("wrong keys", body["error"])
        self.clock[0] += EXT.HTTP_FAILS[1]
        self.assertEqual((await self.send(post({"events": [self.event()]})))[0], 200)

    async def test_a_slow_provider_does_not_hold_the_intake(self):
        blocker = Blocker()
        self.addCleanup(blocker.release.set)
        stack = P.Stack([blocker, self.rec], size=2)
        stack.start()
        self.addCleanup(stack.stop)
        self.intake.stack = stack
        t = time.time()
        status, _ = await self.send(post({"events": [self.event()] * 50}))
        self.assertEqual(status, 200)
        self.assertLess(time.time() - t, 1.0)
        await until(self, lambda: len(self.rec.got) >= 2)

    async def test_the_extension_has_no_intake_without_a_key(self):
        args = SimpleNamespace(data=os.path.join(tempfile.mkdtemp(prefix="pnintake"), "d"), custom="/nonexistent",
                               keep_days=7, intake="127.0.0.1:0", core_host="127.0.0.1", core_port=1, key=None)
        self.addCleanup(shutil.rmtree, os.path.dirname(args.data), True)
        out = []
        with mock.patch("builtins.print", lambda *a, **k: out.append(" ".join(map(str, a)))), \
                mock.patch.dict(os.environ, {"PARLOR_ANALYTICS_INTAKE_KEY": ""}):
            task = asyncio.ensure_future(EXT.serve(args))
            await until(self, lambda: any("extension:" in l for l in out))
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
        self.assertTrue(any("analytics.intake_key is not" in l for l in out), out)
        self.assertTrue(any("intake off" in l for l in out), out)


# ---- the core's ANALYTICS requests and queue ----------------------------------------------------------------------------

def body(*events):
    return ("\n".join(json.dumps(e) for e in events) + "\n").encode()


def reader(data, eof=True):
    r = asyncio.StreamReader()
    r.feed_data(data)
    if eof:
        r.feed_eof()
    return r


class Requests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.srv = server("none", "none")

    def ext(self, name="web", data=b""):
        s = frontend(name)
        s.reader = reader(data)
        return s

    async def anl(self, sess, *fields):
        return await req(self.srv, sess, "ANALYTICS", *fields)

    async def test_a_batch_from_any_extension_is_queued(self):
        data = body({"name": "web.page", "addr": "203.0.113.1", "props": {"path": "/"}}, {"name": "Bad"},
                    {"name": "conn.open", "props": {"ext": "telnet", "port": 6502}})
        s = self.ext("web", data)
        self.assertEqual(await self.anl(s, len(data)), ["OK\t2\t1"])
        events, dropped = self.srv.analytics.take(10)
        self.assertEqual([e["name"] for e in events], ["web.page", "conn.open"])
        self.assertEqual(events[0]["props"], {"path": "/"})
        self.assertEqual((dropped, self.srv.analytics.rejected, self.srv.analytics.accepted), (0, 1, 2))
        self.assertEqual(self.srv.analytics.take(10), ([], 0))

    async def test_only_extensions_may_report(self):
        s = public()
        s.reader = reader(b"")
        self.assertIn("NOTFRONTEND", (await self.anl(s, "0"))[0])
        self.assertIn("NOTFRONTEND", (await self.anl(s, "GET"))[0])

    async def test_only_the_analytics_extension_may_take_and_say_its_status(self):
        for fields in (("GET",), ("GET", "5"), ("STAT", "2")):
            r = await self.anl(self.ext("web", b"{}"), *fields)
            self.assertIn("NOTFRONTEND", r[0], fields)
        self.assertIn("SYNTAX", (await self.anl(self.ext("analytics")))[0])
        self.assertIn("SYNTAX", (await self.anl(self.ext("analytics"), "GET", "x"))[0])
        self.assertIn("SYNTAX", (await self.anl(self.ext("web"), "one"))[0])

    async def test_get_gives_events_oldest_first_and_the_drops_once(self):
        for i in range(5):
            self.srv.analytics.report("web.page", path="/%d" % i)
        with mock.patch.object(A, "QUEUE_MOST", 5):
            self.srv.analytics.report("web.page", path="/dropped")
            self.srv.analytics.report("web.page", path="/dropped")
        r = await self.anl(self.ext("analytics"), "GET", "3")
        self.assertEqual(r[-1], "OK\t3\t2")
        self.assertEqual([json.loads(l.split("\t", 1)[1])["props"]["path"] for l in r[:-1]], ["/0", "/1", "/2"])
        self.assertTrue(all(l.startswith("ANALYTICS\t{") for l in r[:-1]))
        r = await self.anl(self.ext("analytics"), "GET")
        self.assertEqual(r[-1], "OK\t2\t0")
        self.assertEqual(self.srv.analytics.dropped, 2)

    async def test_a_full_queue_drops_events_and_counts_them_and_nobody_waits(self):
        with mock.patch.object(A, "QUEUE_MOST", 10):
            t = time.time()
            for i in range(1000):
                self.srv.analytics.report("web.page", path="/")
            self.assertLess(time.time() - t, 1.0)
            ok, bad = self.srv.analytics.ingest([json.dumps({"name": "a.b"})] * 5)
        self.assertEqual((len(self.srv.analytics.queue), self.srv.analytics.dropped), (10, 995))
        self.assertEqual((ok, bad), (5, 0))             # accepted for the queue, which then dropped them

    async def test_status_is_kept_and_the_period_is_told(self):
        s = self.ext("analytics", b'{"providers": [{"name": "built-in", "handled": 5, "errors": 1, "dropped": 2}]}')
        self.srv.alerts.day["start"] = 1800000000.7
        self.assertEqual(await self.anl(s, "STAT", len(s.reader._buffer)), ["OK\t1800000000\t0"])      # not wanted yet
        info = self.srv.analytics.info()
        self.assertTrue(info["running"])
        self.assertEqual((info["dropped"], info["errors"], [p["name"] for p in info["providers"]]),
                         (2, 1, ["built-in"]))
        self.assertIn("SYNTAX", (await self.anl(self.ext("analytics", b"[1]"), "STAT", "3"))[0])
        self.assertIn("SYNTAX", (await self.anl(self.ext("analytics", b"{x"), "STAT", "2"))[0])

    async def test_the_digest_is_wanted_only_when_the_summary_is_near(self):
        self.srv.alerts.day["start"] = 1800000000.0
        self.srv.settings["alerts.daily_hour"] = "8"
        due = self.srv.alerts.next_summary()
        for now, want in ((due - A.DIGEST_LEAD_SECS - 60, 0), (due - A.DIGEST_LEAD_SECS + 60, 1), (due + 3600, 1)):
            self.srv.analytics.clock = lambda now=now: now
            s = self.ext("analytics", b"{}")
            self.assertEqual((await self.anl(s, "STAT", "2"))[0].split("\t")[2], str(want), now - due)

    async def test_a_status_that_has_not_been_renewed_means_the_extension_is_not_running(self):
        clock = [1000.0]
        self.srv.analytics.clock = lambda: clock[0]
        self.srv.analytics.keep_status({"providers": []})
        self.assertTrue(self.srv.analytics.info()["running"])
        clock[0] += A.STALE_SECS + 1
        self.assertFalse(self.srv.analytics.info()["running"])
        self.assertEqual(self.srv.analytics.info()["providers"], [])

    async def test_too_much_or_too_little_closes_the_connection(self):
        s = self.ext("web", b"x" * 10)
        self.assertIn("TOOLONG", (await self.anl(s, A.BATCH_BYTES + 1))[0])
        self.assertTrue(s.closing)
        s = self.ext("web", b"x" * 10)
        self.assertIn("SYNTAX", (await self.anl(s, "50"))[0])
        self.assertTrue(s.closing)
        s = self.ext("analytics", b"x")
        self.assertIn("TOOLONG", (await self.anl(s, "STAT", A.STATUS_BYTES + 1))[0])

    async def test_the_clear_is_told_once(self):
        self.srv.analytics.ask_clear()
        r = await self.anl(self.ext("analytics"), "GET")
        self.assertEqual(r, ["ANALYTICS\tCLEAR", "OK\t0\t0"])
        self.assertEqual(await self.anl(self.ext("analytics"), "GET"), ["OK\t0\t0"])

    async def test_off_means_nothing_is_kept(self):
        self.srv.settings["analytics.enabled"] = "off"
        self.srv.analytics.report("web.page")
        data = body({"name": "web.page"})
        self.assertEqual(await self.anl(self.ext("web", data), len(data)), ["OK\t0\t0"])
        self.assertEqual(self.srv.analytics.take(10), ([], 0))
        self.srv.analytics.keep_status({"digest": {"until": time.time(), "since": 0, "events": 5}})
        self.assertIsNone(self.srv.analytics.digest())

    async def test_the_core_never_raises_when_reporting(self):
        self.srv.analytics.report("Bad Name")
        self.srv.analytics.report("a.b", addr="junk", obj=object())
        self.assertEqual(self.srv.analytics.rejected, 2)
        self.srv.analytics.report("a.b", addr="junk2")           # an address that is not one is left out
        self.srv.analytics.report("a.b", addr=None)
        self.assertEqual([e["addr"] for e in self.srv.analytics.take(5)[0]], [None, None])


class Settings(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.srv = server("none", "none")
        self.adm, self.conn = admin(self.srv)

    async def test_defaults(self):
        for k in A.SETTINGS:
            os.environ.pop(allowance_env(k), None)
        self.assertTrue(A.is_enabled(self.srv.settings))
        self.assertEqual(A.keep_days(self.srv.settings), 7)
        info = self.srv.analytics.info()
        self.assertEqual((info["enabled"], info["keep_days"], info["intake"], info["running"]), (True, 7, "", False))

    async def test_the_admin_store_then_the_settings_file_then_the_environment(self):
        env = {"PARLOR_ANALYTICS_KEEP_DAYS": "30", "PARLOR_ANALYTICS_ENABLED": "off", "PARLOR_ANALYTICS_INTAKE": "0.0.0.0:6522"}
        with mock.patch.dict(os.environ, env):
            self.assertEqual((A.keep_days(self.srv.settings), A.is_enabled(self.srv.settings)), (30, False))
            self.assertEqual(self.srv.analytics.info()["intake"], "0.0.0.0:6522")
            self.srv.settings["analytics.keep_days"] = "14"          # the settings file
            self.assertEqual(A.keep_days(self.srv.settings), 14)
            self.assertTrue(self.adm.op_set(self.conn, {"key": "analytics.keep_days", "value": "21"})["ok"])
            self.assertTrue(self.adm.op_set(self.conn, {"key": "analytics.enabled", "value": "on"})["ok"])
            self.assertEqual((A.keep_days(self.srv.settings), A.is_enabled(self.srv.settings)), (21, True))
            self.assertEqual(self.srv.store.settings()["analytics.keep_days"], "21")
            self.assertTrue(self.adm.op_set(self.conn, {"key": "analytics.keep_days", "value": ""})["ok"])
            self.assertEqual(A.keep_days(self.srv.settings), 30)      # cleared: the environment's again

    async def test_the_admin_menus_check_what_they_are_given(self):
        ok = lambda k, v: self.adm.op_set(self.conn, {"key": k, "value": v})["ok"]       # noqa: E731
        for v in ("1", "7", "90", " 45 "):
            self.assertTrue(ok("analytics.keep_days", v), v)
        for v in ("0", "91", "-1", "x", "7.5", "999"):
            self.assertFalse(ok("analytics.keep_days", v), v)
        for v in ("on", "off", "OFF"):
            self.assertTrue(ok("analytics.enabled", v), v)
        for v in ("yes", "1", "maybe"):
            self.assertFalse(ok("analytics.enabled", v), v)
        for v in ("0.0.0.0:6522", "127.0.0.1:80", "[::1]:6522", ""):
            self.assertTrue(ok("analytics.intake", v), v)
        for v in ("6522", ":6522", "example.org:6522", "0.0.0.0:0", "0.0.0.0:99999", "0.0.0.0:x"):
            self.assertFalse(ok("analytics.intake", v), v)
        self.assertTrue(ok("analytics.intake_key", KEY))
        for v in ("short", "has a space in it, sixteen+", "x" * 129):
            self.assertFalse(ok("analytics.intake_key", v), v)

    async def test_the_intake_key_never_leaves_the_core(self):
        self.srv.settings["analytics.intake_key"] = KEY
        self.srv.settings["analytics.intake"] = "0.0.0.0:6522"
        got = self.adm.op_get(self.conn, {})
        self.assertEqual(got["settings"]["analytics.intake_key"], "set")
        info = self.adm.op_analytics(self.conn, {})["analytics"]
        self.assertTrue(info["intake_key"])
        self.assertNotIn(KEY, json.dumps(info))
        self.assertNotIn(KEY, json.dumps(got))

    async def test_clear_database_is_an_admin_request(self):
        self.assertEqual(self.adm.op_analytics_clear(self.conn, {}), {"ok": True})
        self.assertTrue(self.srv.analytics.take_clear())
        self.assertFalse(self.srv.analytics.take_clear())


def allowance_env(key):
    return allowance.env_name(key)


# ---- each kind of event arriving ----------------------------------------------------------------------------------

class Kinds(unittest.IsolatedAsyncioTestCase):
    """The events the core reports from the start, read off its queue."""

    def taken(self, srv):
        return srv.analytics.take(1000)[0]

    def named(self, events, name):
        return [e for e in events if e["name"] == name]

    async def test_sign_in_and_its_failures(self):
        srv = server("password", "password")
        srv.accounts.terms = lambda: (False, "", "")
        conn = public()
        conn.source = "203.0.113.9"
        r = await req(srv, conn, "SIGNIN", "nobody")
        self.assertIn("NOPLAYER", r[0])
        # make the account through the accounts component and sign in with it
        p = srv.accounts.player("ann", create=True)
        from parlord import auth
        p.cred = auth.hash_password("Correct-horse-1")
        srv.accounts.save_player(p)
        conn2 = public()
        conn2.source = "203.0.113.9"
        r = await req(srv, conn2, "SIGNIN", "ann")
        self.assertTrue(r[0].startswith("ASK\tpassword"), r)
        r = await req(srv, conn2, "ANSWER", "password", "wrong-password-9")
        self.assertIn("WRONG", r[0])
        r = await req(srv, conn2, "SIGNIN", "ann")
        r = await req(srv, conn2, "ANSWER", "password", "Correct-horse-1")
        self.assertTrue(r[0].startswith("OK"), r)
        events = self.taken(srv)
        fails = self.named(events, "signin.fail")
        self.assertEqual([(e["actor"], e["addr"], e["props"]) for e in fails],
                         [("nobody", "203.0.113.9", {"method": "password", "exists": False, "why": "noplayer"}),
                          ("ann", "203.0.113.9", {"method": "password", "exists": True, "why": "wrong"})])
        oks = self.named(events, "signin.ok")
        self.assertEqual([(e["actor"], e["addr"], e["props"]) for e in oks],
                         [("ann", "203.0.113.9", {"method": "password", "new": False})])
        dump = json.dumps(events)
        for secret in ("Correct-horse-1", "wrong-password-9"):
            self.assertNotIn(secret, dump)

    async def test_a_new_account_is_a_sign_in_of_a_new_player(self):
        srv = server("none", "none")
        await hello(srv, public(), "ann")
        tried, signed = self.taken(srv)       # SIGNIN finds no account, then REGISTER makes it and signs in
        self.assertEqual((tried["name"], tried["actor"], tried["props"]),
                         ("signin.fail", "ann", {"method": "none", "exists": False, "why": "noplayer"}))
        self.assertEqual((signed["name"], signed["actor"], signed["props"]),
                         ("signin.ok", "ann", {"method": "none", "new": True}))

    async def test_limits_per_address(self):
        srv = server("password", "password")
        c = public()
        c.source = "203.0.113.4"
        self.assertIsNone(srv.accounts.rate(c, "check", (2, 60)))
        self.assertIsNone(srv.accounts.rate(c, "check", (2, 60)))
        self.assertEqual(srv.accounts.rate(c, "check", (2, 60))[1], "BUSY")
        for _ in range(40):
            srv.accounts.note_miss("203.0.113.5", "ann")
        self.assertEqual(srv.accounts.miss_budget("203.0.113.5", "ann")[1], "LOCKED")
        refused = self.named(self.taken(srv), "limit.hit")
        self.assertEqual([(e["addr"], e["props"]["limit"]) for e in refused],
                         [("203.0.113.4", "check"), ("203.0.113.5", "wrong_answers")])

    async def test_sign_ups_from_one_address_are_limited(self):
        from parlord import auth
        srv = server("password", "password")
        conn = public()
        conn.source = "203.0.113.6"
        for _ in range(auth.SIGNUPS_PER_SOURCE[0]):
            self.assertTrue(srv.auth.signup_allowed("203.0.113.6"))
        r = srv.auth.start_signup(conn, "newname", None)
        self.assertEqual(r[1], "BUSY")
        e = self.named(self.taken(srv), "limit.hit")[0]
        self.assertEqual((e["addr"], e["props"]), ("203.0.113.6", {"limit": "signup"}))

    async def test_connections_on_the_public_port(self):
        srv = server("none", "none")
        srv.public_port = 6501
        listener = await asyncio.start_server(srv.handle, "127.0.0.1", 0)
        self.addCleanup(listener.close)
        port = listener.sockets[0].getsockname()[1]
        r, w = await asyncio.open_connection("127.0.0.1", port)
        w.write(b"PARLORNET/1\r\n")
        self.assertTrue((await asyncio.wait_for(r.readline(), 5)).startswith(b"PARLORNET/1\t"))
        r2, w2 = await asyncio.open_connection("127.0.0.1", port)
        w2.write(b"GET / HTTP/1.0\r\n\r\n")
        self.assertIn(b"ERROR\tPROTOCOL", await asyncio.wait_for(r2.readline(), 5))
        await asyncio.sleep(0.05)
        events = self.taken(srv)
        self.assertEqual([(e["addr"], e["props"]) for e in self.named(events, "conn.open")],
                         [("127.0.0.1", {"ext": "native", "port": 6501})])
        self.assertEqual([(e["addr"], e["props"]) for e in self.named(events, "conn.failed")],
                         [("127.0.0.1", {"ext": "native", "port": 6501, "reason": "protocol"})])
        w.close()
        w2.close()

    async def test_a_connection_that_never_opens_fails_by_timeout(self):
        srv = server("none", "none")
        srv.public_port = 6501
        listener = await asyncio.start_server(srv.handle, "127.0.0.1", 0)
        self.addCleanup(listener.close)
        r, w = await asyncio.open_connection("127.0.0.1", listener.sockets[0].getsockname()[1])
        with mock.patch.object(Server, "docs_url", lambda self: ""):
            from parlord import core
            with mock.patch.object(core.Limits, "first_line_secs", 0.1):
                r3, w3 = await asyncio.open_connection("127.0.0.1", listener.sockets[0].getsockname()[1])
                await asyncio.wait_for(r3.read(), 5)
        await asyncio.sleep(0.05)
        reasons = [e["props"]["reason"] for e in self.named(self.taken(srv), "conn.failed")]
        self.assertIn("timeout", reasons)
        w.close()
        w3.close()

    async def test_a_table_started_and_a_game_finished(self):
        srv = server("none", "none")
        await srv.load_plugins()
        self.addCleanup(lambda: [p.stop() for p in srv.plugins.values()])
        a, b = public(), public()
        await hello(srv, a, "ann")
        await hello(srv, b, "ben")
        self.taken(srv)
        self.assertEqual(await req(srv, a, "NEW", "reversi", "standard"), ["OK\t1"])
        await req(srv, a, "JOIN", "1", "0")
        self.assertEqual(self.named(self.taken(srv), "table.started"), [])      # one seat taken: not yet
        await req(srv, b, "JOIN", "1")
        self.assertTrue((await req(srv, a, "MOVE", "1", "d3"))[-1].startswith("OK"))
        self.assertTrue((await req(srv, b, "MOVE", "1", "c3"))[-1].startswith("OK"))
        await req(srv, a, "RESIGN", "1")
        events = self.taken(srv)
        self.assertEqual([(e["name"], e["actor"], e["props"]) for e in events if e["name"] in A.EVENTS],
                         [("table.started", None, {"game": "reversi", "players": 2, "vs_bot": False, "public": True}),
                          ("turn.played", "ann", {"game": "reversi", "players": 2, "bot": False}),
                          ("turn.played", "ben", {"game": "reversi", "players": 2, "bot": False}),
                          ("game.finished", None, {"game": "reversi", "players": 2, "turns": 2, "outcome": "resigned",
                                                   "minutes": 0, "vs_bot": False})])

    async def test_turns_and_games_against_a_bot_are_told_from_the_rest(self):
        srv = server("none", "none")
        await srv.load_plugins()
        self.addCleanup(lambda: [p.stop() for p in srv.plugins.values()])
        a, b = public(), public()
        await hello(srv, a, "ann")
        await hello(srv, b, "bea")
        srv.players["bea"].bot = True
        self.taken(srv)
        await req(srv, a, "NEW", "reversi", "standard")
        await req(srv, a, "JOIN", "1", "0")
        await req(srv, b, "JOIN", "1")
        await req(srv, a, "MOVE", "1", "d3")
        await req(srv, b, "MOVE", "1", "c3")
        await req(srv, a, "RESIGN", "1")
        events = self.taken(srv)
        self.assertEqual([(e["name"], e["actor"], e["props"]) for e in events],
                         [("table.started", None, {"game": "reversi", "players": 2, "vs_bot": True, "public": True}),
                          ("turn.played", "ann", {"game": "reversi", "players": 2, "bot": False}),
                          ("turn.played", "bea", {"game": "reversi", "players": 2, "bot": True}),
                          ("game.finished", None, {"game": "reversi", "players": 2, "turns": 2, "outcome": "resigned",
                                                   "minutes": 0, "vs_bot": True})])

    async def test_a_private_table_is_not_public(self):
        srv = server("none", "none")
        await srv.load_plugins()
        self.addCleanup(lambda: [p.stop() for p in srv.plugins.values()])
        a, b = public(), public()
        await hello(srv, a, "ann")
        await hello(srv, b, "ben")
        self.taken(srv)
        await req(srv, a, "NEW", "reversi", "standard", "vis=private")
        await req(srv, a, "JOIN", "1", "0")
        await req(srv, a, "INVITE", "1", "ben")
        await req(srv, b, "JOIN", "1")
        e = self.named(self.taken(srv), "table.started")[0]
        self.assertEqual(e["props"], {"game": "reversi", "players": 2, "vs_bot": False, "public": False})

    async def test_how_a_game_ended(self):
        srv = server("none", "none")
        await srv.load_plugins()
        self.addCleanup(lambda: [p.stop() for p in srv.plugins.values()])
        a, b = public(), public()
        await hello(srv, a, "ann")
        await hello(srv, b, "ben")
        await req(srv, a, "NEW", "reversi", "standard")
        await req(srv, a, "JOIN", "1", "0")
        await req(srv, b, "JOIN", "1")
        t = srv.tables["1"]
        self.taken(srv)
        t.started_at, t.turn_count = time.time() - 125, 41
        for end, outcome in ((["win", "0", "40-24"], "won"), (["draw", "32-32"], "draw"), (["resign", "1"], "resigned"),
                             (["timeout", "0"], "resigned"), (["abandoned"], "abandoned")):
            srv.game_ended(t, end)
            e = self.taken(srv)[0]
            self.assertEqual(e["props"], {"game": "reversi", "players": 2, "turns": 41, "outcome": outcome,
                                          "minutes": 2, "vs_bot": False}, end)
        t.started_at = None                       # a game that was running at a restart: no length
        srv.game_ended(t, ["win", "1"])
        self.assertNotIn("minutes", self.taken(srv)[0]["props"])

    async def test_a_game_the_operator_ends_is_abandoned(self):
        srv = server("none", "none")
        await srv.load_plugins()
        self.addCleanup(lambda: [p.stop() for p in srv.plugins.values()])
        a, b = public(), public()
        await hello(srv, a, "ann")
        await hello(srv, b, "ben")
        await req(srv, a, "NEW", "reversi", "standard")
        await req(srv, a, "JOIN", "1", "0")
        await req(srv, b, "JOIN", "1")
        self.taken(srv)
        await srv.end_table("1")
        e = self.named(self.taken(srv), "game.finished")[0]
        self.assertEqual((e["props"]["outcome"], e["props"]["turns"]), ("abandoned", 0))

    async def test_presence_is_a_count_every_five_minutes(self):
        srv = server("none", "none")
        await hello(srv, public(), "ann")
        await hello(srv, frontend("web"), "bob")
        await hello(srv, frontend("telnet"), "cy")
        await hello(srv, public(), "dan")
        srv.players["dan"].bot = True
        self.taken(srv)
        await srv.sweep()
        e = self.named(self.taken(srv), "presence")[0]
        self.assertEqual((e["actor"], e["addr"]), (None, None))
        self.assertEqual(e["props"], {"players": 3, "tables": 0, "ext_native": 1, "ext_telnet": 1, "ext_web": 1})
        await srv.sweep()                                          # not again within five minutes
        self.assertEqual(self.named(self.taken(srv), "presence"), [])
        srv.presence_at -= A.PRESENCE_SECS
        await srv.sweep()
        self.assertEqual(len(self.named(self.taken(srv), "presence")), 1)
        self.assertNotIn("ann", json.dumps(e))

    async def test_sign_ups_that_are_refused_and_why(self):
        srv = server("none", "none")
        await hello(srv, public(), "ann")
        self.taken(srv)

        async def refused(sess, line, answer=None):
            await req(srv, sess, *line)
            if answer:
                await req(srv, sess, *answer)
            return [(e["addr"], e["props"]) for e in self.named(self.taken(srv), "signup.refused")]
        c = public()
        c.source = "203.0.113.8"
        self.assertEqual(await refused(c, ("REGISTER", "ann")), [("203.0.113.8", {"why": "taken"})])
        srv.settings["signup.min_age"] = "13"
        c = public()
        c.source = "203.0.113.9"
        self.assertEqual(await refused(c, ("REGISTER", "bob"), ("ANSWER", "agree", "no")), [("203.0.113.9", {"why": "age"})])
        srv.accounts.terms = lambda: (True, "terms.htm", "abcd1234")
        c = public()
        c.source = "203.0.113.10"
        self.assertEqual(await refused(c, ("REGISTER", "cy"), ("ANSWER", "agree", "no")), [("203.0.113.10", {"why": "terms"})])
        self.assertEqual(await refused(public(), ("REGISTER", "dee"), ("ANSWER", "agree", "maybe")), [])      # asked again: not refused yet
        srv.settings["signup.min_age"] = "0"
        srv.accounts.terms = lambda: (False, "", "")
        from parlord import auth
        c = public()
        c.source = "203.0.113.11"
        for i in range(auth.SIGNUPS_PER_SOURCE[0]):
            await req(srv, c, "REGISTER", "n%d" % i)
            c = public()
            c.source = "203.0.113.11"
        self.taken(srv)
        got = await refused(c, ("REGISTER", "one_too_many"))
        self.assertEqual(got, [("203.0.113.11", {"why": "limit"})])
        self.assertEqual(await refused(public(), ("SIGNIN", "nobody")), [])     # a sign-in is no sign-up

    async def test_a_report_filed_holds_neither_the_reason_nor_the_name_it_gives(self):
        srv = server("none", "none")
        ann, bob = public(), public()
        ann.source = "203.0.113.3"
        await hello(srv, ann, "ann")
        await hello(srv, bob, "bob")
        self.taken(srv)
        self.assertEqual(await req(srv, ann, "REPORT", "-", "bob", "a private reason"), ["OK"])
        visitor = frontend("web")
        visitor.source = "203.0.113.4"
        self.assertEqual(await req(srv, visitor, "REPORT", "-", "", "nothing to say"), ["OK"])
        events = self.taken(srv)
        self.assertEqual([(e["name"], e["actor"], e["addr"], e["props"]) for e in events],
                         [("report.filed", "ann", "203.0.113.3", {"named": True}),
                          ("report.filed", None, "203.0.113.4", {"named": False})])
        self.assertNotIn("private reason", json.dumps(events))
        self.assertNotIn("bob", json.dumps(events))

    async def test_a_call_starts_and_ends(self):
        srv = server("none", "none")
        sess = Session(None, source="192.0.2.7")
        sess.cls, sess.call = allowance.DIALIN, {"caller": "5551234", "modulation": "V.34"}
        sess.call_at = srv.alerts.clock() - 125
        sess.call_player = "ann"
        srv.call_ended(sess)
        events = self.taken(srv)
        self.assertEqual([(e["name"], e["actor"], e["addr"]) for e in events],
                         [("call.started", None, "192.0.2.7"), ("call.ended", "ann", "192.0.2.7")])
        self.assertEqual(events[1]["props"], {"minutes": 2.1})
        self.assertNotIn("5551234", json.dumps(events))             # the caller ID is not an event's business

    async def test_the_gate_reports_connections_and_refusals(self):
        seen = []
        with mock.patch.object(report, "event", lambda name, actor=None, addr=None, **kw: seen.append((name, addr, kw))), \
                mock.patch.object(report, "here", lambda: {"ext": "ios", "port": 6503}):
            g = common.Gate(max_signed=2, per_addr=2)
            g.admit("203.0.113.1")
            t2 = g.admit("203.0.113.1")
            t3 = g.admit("203.0.113.1")                             # a third from one address closes its oldest
            t2.sign_in()
            t3.sign_in()
            self.assertIsNone(g.admit("203.0.113.2"))               # the signed-in places are full
        here = {"ext": "ios", "port": 6503}
        self.assertEqual(seen, [("conn.open", "203.0.113.1", here), ("conn.open", "203.0.113.1", here),
                                ("limit.hit", "203.0.113.1", dict(here, limit="per_address")),
                                ("conn.open", "203.0.113.1", here),
                                ("limit.hit", "203.0.113.2", dict(here, limit="full"))])


class WebPages(unittest.IsolatedAsyncioTestCase):
    def test_the_crawlers(self):
        for ua, name in (("Mozilla/5.0 (compatible; Googlebot/2.1; +http://www.google.com/bot.html)", "Googlebot"),
                         ("Mozilla/5.0 (compatible; bingbot/2.0)", "bingbot"),
                         ("Mozilla/5.0 AppleWebKit/537.36 (KHTML, like Gecko); compatible; GPTBot/1.2", "GPTBot"),
                         ("Mozilla/5.0 (compatible; ClaudeBot/1.0)", "ClaudeBot"),
                         ("Mozilla/5.0 (compatible; PerplexityBot/1.0)", "PerplexityBot"),
                         ("CCBot/2.0 (https://commoncrawl.org/faq/)", "CCBot"),
                         ("Mozilla/5.0 (Windows NT 10.0) Chrome/120 Safari/537.36", ""),
                         ("Mozilla/3.0 (Macintosh; I; PPC)", ""), ("", ""), (None, "")):
            self.assertEqual(web.crawler_of(ua), name, ua)

    async def test_a_page_served_is_reported_with_its_path_status_and_crawler(self):
        w = web.Web("127.0.0.1", 1, os.path.join(KEYS, "web.key"))

        class Out:
            def get_extra_info(self, what):
                return ("203.0.113.8", 5555)

        async def route(req):
            return web.respond(404 if req["path"] == "/nothing.htm" else 200, "<p>x</p>")
        w.route = route
        seen = []
        with mock.patch.object(report, "event", lambda name, actor=None, addr=None, **kw: seen.append((name, addr, kw))), \
                mock.patch.object(report, "here", lambda: {"ext": "web", "port": 6500}):
            for target, ua in (("/lobby.htm?s=SECRETSESSION&x=1", "Googlebot/2.1"), ("/nothing.htm", "Mozilla/5.0")):
                raw = ("GET %s HTTP/1.1\r\nHost: games.example.org\r\nUser-Agent: %s\r\n\r\n" % (target, ua)).encode()
                await w.one_request(raw, None, Out(), None, 0)
        self.assertEqual(seen, [
            ("web.page", "203.0.113.8", {"path": "/lobby.htm", "status": 200, "crawler": "Googlebot", "ext": "web",
                                         "port": 6500}),
            ("web.page", "203.0.113.8", {"path": "/nothing.htm", "status": 404, "crawler": "", "ext": "web",
                                         "port": 6500})])
        self.assertNotIn("SECRETSESSION", json.dumps(seen))


# ---- an extension reporting to the core, and the stack taking it back ------------------------------------------------

@pending("4")
class Channel(unittest.IsolatedAsyncioTestCase):
    """A real core and extension channel (TLS 1.3 with the extension's key), the reporter of an extension, and the
    analytics extension's link with a built-in provider in a temporary directory."""

    async def asyncSetUp(self):
        self.srv = Server(os.path.join(ROOT, "plugins"), "test", ":memory:", "none")
        self.srv.keyring = frontends.Keyring(KEYS)
        self.fe = await asyncio.start_server(self.srv.handle_frontend, "127.0.0.1", 0)
        self.port = self.fe.sockets[0].getsockname()[1]
        self.addCleanup(self.fe.close)
        self.dir = tempfile.mkdtemp(prefix="pnchannel")
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.rec = Recorder()
        self.builtin = P.BuiltIn(os.path.join(self.dir, "analytics.db"), 7)
        self.addCleanup(lambda: self.builtin.con and self.builtin.close())
        self.stack = P.Stack([self.builtin, self.rec], tick_secs=0.05)
        self.stack.start()
        self.addCleanup(self.stack.stop)
        self.link = EXT.Link("127.0.0.1", self.port, os.path.join(KEYS, "analytics.key"), self.stack, self.builtin,
                             [("broken.py", "ValueError: x")])
        patches = [mock.patch.object(EXT, "POLL_SECS", 0.05), mock.patch.object(EXT, "STAT_SECS", 0.1)]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def reporter(self, name, **kw):
        return report.Reporter("127.0.0.1", self.port, os.path.join(KEYS, name + ".key"), ext=name, **kw)

    async def test_extensions_report_in_batches_and_every_provider_gets_each_event(self):
        web_r, tel_r = self.reporter("web", public_port=6500), self.reporter("telnet", public_port=6502)
        for i in range(3):
            web_r.event("web.page", addr="203.0.113.%d" % i, path="/", status=200, crawler="", **web_r.here())
        tel_r.event("conn.open", addr="198.51.100.1", **tel_r.here())
        tel_r.event("limit.hit", addr="198.51.100.1", limit="per_address", **tel_r.here())
        await web_r.flush()
        await tel_r.flush()
        self.assertEqual((web_r.sent, tel_r.sent), (3, 2))
        self.srv.analytics.report("table.started", game="reversi", players=2)
        task = asyncio.ensure_future(self.link.run())
        self.addCleanup(task.cancel)
        await until(self, lambda: len(self.rec.got) == 6, what="six events to reach the providers")
        names = sorted(e.name for e in self.rec.got)
        self.assertEqual(names, ["conn.open", "limit.hit", "table.started", "web.page", "web.page", "web.page"])
        conn = [e for e in self.rec.got if e.name == "conn.open"][0]
        self.assertEqual(dict(conn.props), {"ext": "telnet", "port": 6502})
        await until(self, lambda: len(self.builtin.events()) == 6, what="the built-in provider to keep them")
        web_r.hang_up()
        tel_r.hang_up()

    async def test_the_status_and_the_digest_reach_the_core_and_the_summary(self):
        r = self.reporter("web", public_port=6500)
        for i in range(4):
            r.event("web.page", addr="203.0.113.%d" % (i % 2), path="/lobby.htm", status=200,
                    crawler="Googlebot" if i == 0 else "", ext="web", port=6500)
        r.event("conn.failed", addr="192.0.2.50", ext="native", port=6501, reason="protocol")
        await r.flush()
        r.hang_up()
        self.srv.alerts.day["start"] = time.time() - 600
        patch = mock.patch.object(A, "DIGEST_LEAD_SECS", 10 ** 9)          # the summary is due
        patch.start()
        self.addCleanup(patch.stop)
        task = asyncio.ensure_future(self.link.run())
        self.addCleanup(task.cancel)
        start = self.srv.alerts.day["start"]
        await until(self, lambda: (self.srv.analytics.digest() or {}).get("events") == 5 and
                    abs(self.srv.analytics.digest()["since"] - start) < 5, what="the digest for the summary's period")
        info = self.srv.analytics.info()
        self.assertTrue(info["running"])
        self.assertEqual([p["name"] for p in info["providers"]], ["built-in", "recorder"])
        self.assertEqual(info["problems"], [["broken.py", "ValueError: x"]])
        self.assertEqual(info["built_in"]["events"], 5)
        self.assertFalse(info["intake_on"])
        lines = AL.traffic_section(self.srv.alerts, self.srv.alerts.day, time.time())
        self.assertIn("4 web requests were served, 25% of them to known crawlers. The most asked for was /lobby.htm (4).",
                      lines)
        self.assertIn("1 connection failed at the start (protocol 1).", lines)

    async def test_the_operator_clears_the_built_in_database(self):
        r = self.reporter("web")
        for _ in range(3):
            r.event("web.page", path="/")
        await r.flush()
        r.hang_up()
        task = asyncio.ensure_future(self.link.run())
        self.addCleanup(task.cancel)
        await until(self, lambda: len(self.builtin.events()) == 3)
        adm, conn = admin(self.srv)
        self.assertEqual(adm.op_analytics_clear(conn, {}), {"ok": True})
        await until(self, lambda: self.builtin.events() == [], what="the database to be cleared")
        await until(self, lambda: self.link.cleared_at > 0, what="the link to note the clear")

    async def test_a_busy_server_of_ten_games_loses_nothing(self):
        """Ten games with a turn every half second for a minute is 1200 turns, and a burst of 3000 more at once
        (bots playing each other) is under the queues' bounds: nothing is dropped, every provider gets every event."""
        hub = self.srv.analytics
        for i in range(4200):
            hub.report("turn.played", actor="ann" if i % 2 else "ben", game="reversi", players=2, bot=i % 3 == 0)
        self.assertEqual((len(hub.queue), hub.dropped), (4200, 0))
        task = asyncio.ensure_future(self.link.run())
        self.addCleanup(task.cancel)
        await until(self, lambda: len(self.rec.got) == 4200, secs=20, what="every turn to reach the providers")
        await until(self, lambda: len(self.builtin.events()) == 4200, secs=20, what="every turn to be kept")
        self.assertEqual((hub.dropped, [p["dropped"] for p in self.stack.status()]), (0, [0, 0]))

    async def test_a_core_that_is_slow_or_gone_never_makes_the_reporter_raise_or_wait(self):
        r = report.Reporter("127.0.0.1", 1, os.path.join(KEYS, "web.key"))           # nothing listens on port 1
        t = time.time()
        for i in range(report.MAX_WAITING + 50):
            r.event("web.page", path="/")
        self.assertLess(time.time() - t, 1.0)
        self.assertEqual((len(r.waiting), r.dropped), (report.MAX_WAITING, 50))
        await r.flush()                                         # the batch is lost, and counted
        self.assertGreater(r.lost, 0)
        self.assertIsNone(r.core)

    async def test_a_core_from_before_analytics_turns_the_reporter_off(self):
        r = self.reporter("web")
        r.event("web.page", path="/")
        with mock.patch.object(CoreClient, "batch", mock.AsyncMock(return_value=([], "ERR UNKNOWN no such request"))):
            await r.flush()
        self.assertTrue(r.off)
        r.event("web.page", path="/")
        self.assertEqual(len(r.waiting), 0)
        r.hang_up()

    def test_nothing_happens_until_reporting_has_started(self):
        with mock.patch.object(report, "_reporter", None):
            report.event("web.page", path="/")
            self.assertEqual(report.here(), {})

    async def test_what_cannot_be_sent_as_an_event_is_dropped_and_counted(self):
        r = self.reporter("web")
        r.event("web.page", odd=object())
        r.event("web.page", path="/")
        body = r.take()
        self.assertEqual(body.count(b"\n"), 1)
        self.assertEqual(r.lost, 1)
        r.hang_up()


# ---- the daily summary --------------------------------------------------------------------------------------------

def digest(**kw):
    d = {"since": 0.0, "until": 0.0, "events": 30,
         "connections": [["native (6501)", 120], ["telnet (6502)", 40], ["ios (6503)", 7]],
         "web": {"requests": 1234, "crawler": 617, "paths": [["/", 500], ["/welcome.htm", 300], ["/lobby.htm", 100]]},
         "addresses": {"distinct": 87, "busiest": [["203.0.113.7", 900], ["198.51.100.2", 300]]},
         "failed": {"count": 42, "reasons": [["protocol", 40], ["timeout", 2]]},
         "refused": {"count": 15, "limits": [["signup", 10], ["check", 5]]}}
    d.update(kw)
    return d


class Summary(Base):
    def give(self, d=None, at=None):
        start = self.al.day["start"]
        d = digest() if d is None else d
        d = dict(d, since=start, until=self.clock.at if at is None else at)
        self.srv.analytics.clock = self.clock
        self.srv.analytics.keep_status({"digest": d})

    async def test_the_section_is_one_function_and_one_entry(self):
        self.assertIn(("Traffic", AL.traffic_section), AL.SECTIONS)

    async def test_what_the_traffic_section_reports(self):
        self.give()
        body = self.al.summary(self.clock.at)[1]
        lines = body.splitlines()
        self.assertIn("Traffic", lines)
        for text in ("Connections opened: 120 on native (6501), 40 on telnet (6502) and 7 on ios (6503).",
                     "1,234 web requests were served, 50% of them to known crawlers. The most asked for were "
                     "/ (500), /welcome.htm (300) and /lobby.htm (100).",
                     "87 addresses were seen. The busiest were 203.0.113.7 (900 events) and 198.51.100.2 (300 events).",
                     "42 connections failed at the start (protocol 40 and timeout 2).",
                     "15 requests were refused by the per-address limits (signup 10 and check 5)."):
            self.assertIn(text, lines)
        self.assertLess(lines.index("Dial-in calls") if "Dial-in calls" in lines else 0, lines.index("Traffic"))

    async def test_a_day_with_one_of_each_reads_in_the_singular(self):
        self.give(digest(connections=[["telnet (6502)", 1]], web={"requests": 1, "crawler": 0, "paths": [["/", 1]]},
                         addresses={"distinct": 1, "busiest": [["203.0.113.7", 1]]},
                         failed={"count": 1, "reasons": [["timeout", 1]]},
                         refused={"count": 1, "limits": [["signup", 1]]}))
        lines = self.al.summary(self.clock.at)[1].splitlines()
        for text in ("Connections opened: 1 on telnet (6502).",
                     "1 web request was served, 0% of them to known crawlers. The most asked for was / (1).",
                     "1 address was seen. The busiest was 203.0.113.7 (1 events).",
                     "1 connection failed at the start (timeout 1).",
                     "1 request was refused by the per-address limits (signup 1)."):
            self.assertIn(text, lines)

    async def test_a_part_with_nothing_in_it_is_left_out(self):
        self.give(digest(connections=[], web={"requests": 0, "crawler": 0, "paths": []},
                         addresses={"distinct": 0, "busiest": []}, failed={"count": 0, "reasons": []},
                         refused={"count": 0, "limits": []}, events=3))
        self.assertNotIn("Traffic", self.al.summary(self.clock.at)[1])

    async def test_it_is_left_out_when_analytics_is_off(self):
        self.give()
        self.srv.settings["analytics.enabled"] = "off"
        self.assertNotIn("Traffic", self.al.summary(self.clock.at)[1])

    async def test_it_is_left_out_without_a_digest_or_with_nothing_in_it(self):
        self.assertNotIn("Traffic", self.al.summary_lines(self.al.day, self.clock.at))
        self.give(digest(events=0))
        self.assertEqual(AL.traffic_section(self.al, self.al.day, self.clock.at), [])

    async def test_a_stale_digest_or_one_for_another_period_is_not_used(self):
        self.give(at=self.clock.at - A.DIGEST_STALE_SECS - 5)
        self.assertEqual(AL.traffic_section(self.al, self.al.day, self.clock.at), [])
        self.give()
        self.srv.analytics.status["digest"]["since"] -= 7200
        self.assertEqual(AL.traffic_section(self.al, self.al.day, self.clock.at), [])

    PLAY = {"games": [{"g": "reversi", "started": 8, "vs_bot": 2, "people": 340, "bots": 120, "finished": 10, "turns": 345,
                       "abandoned": 1},
                      {"g": "checkers", "started": 1, "vs_bot": 0, "people": 3, "bots": 0, "finished": 0, "turns": 0,
                       "abandoned": 0}],
            "players": {"active": 12, "week": 40, "days": 7, "new": 3, "refused": [["taken", 3], ["limit", 2]],
                        "peak": {"players": 18, "at": 1800000000 - 8 * 3600 + 14 * 3600}, "ways": [["web", 55], ["telnet", 30],
                                                                                         ["native", 15]]}}

    def games(self):
        for g, name in (("reversi", "Reversi"), ("checkers", "Checkers")):
            self.srv.plugins[g + "/1"] = mock.Mock(info={"name": name, "type": g})

    async def test_what_the_play_section_reports_and_it_holds_no_name_or_address(self):
        self.games()
        self.give(digest(play=self.PLAY))
        body = self.al.summary(self.clock.at)[1]
        lines = body.splitlines()
        self.assertIn("Play and players", lines)
        for text in ("Reversi: 8 tables started (25% against a bot), 340 turns by people, 120 turns by bots, 10 "
                     "games finished (34.5 turns on average) and 1 game abandoned.",
                     "Checkers: 1 table started (0% against a bot), 3 turns by people, 0 turns by bots and 0 games "
                     "finished.",
                     "12 distinct players were active since the last summary, and 40 in the last 7 days.",
                     "3 new accounts were made.", "5 sign-ups were refused (taken 3 and limit 2).",
                     "The most players online at once was 18, at 14:00 UTC.",
                     "Players online were spread over the ways in as web 55%, telnet 30% and native 15%."):
            self.assertIn(text, lines)
        play_text = "\n".join(AL.play_section(self.al, self.al.day, self.clock.at))
        self.assertNotRegex(play_text, r"\d+\.\d+\.\d+\.\d+")

    async def test_the_play_section_is_left_out_without_play_or_when_analytics_is_off(self):
        self.give(digest())                                  # no play part
        self.assertEqual(AL.play_section(self.al, self.al.day, self.clock.at), [])
        self.give(digest(play=self.PLAY))
        self.assertTrue(AL.play_section(self.al, self.al.day, self.clock.at))
        self.srv.settings["analytics.enabled"] = "off"
        self.assertEqual(AL.play_section(self.al, self.al.day, self.clock.at), [])
        self.assertNotIn("Play and players", self.al.summary(self.clock.at)[1])

    async def test_singular_play_lines(self):
        play = {"games": [{"g": "reversi", "started": 1, "vs_bot": 1, "people": 1, "bots": 1, "finished": 1, "turns": 1,
                           "abandoned": 0}],
                "players": {"active": 1, "week": 1, "days": 1, "new": 1, "refused": [["age", 1]],
                            "peak": None, "ways": []}}
        self.games()
        self.give(digest(play=play))
        lines = AL.play_section(self.al, self.al.day, self.clock.at)
        self.assertEqual(lines[0], "Reversi: 1 table started (100% against a bot), 1 turn by people, 1 turn by bots and "
                                   "1 game finished (1.0 turns on average).")
        self.assertEqual(lines[1:], ["1 distinct player was active since the last summary, and 1 in the last 1 day.",
                                     "1 new account was made.", "1 sign-up was refused (age 1)."])

    async def test_a_day_with_only_traffic_is_not_a_quiet_day(self):
        self.give()
        subject, body, _ = self.al.summary(self.clock.at)
        self.assertFalse(subject.endswith("a quiet day"))
        self.assertIn("Traffic", body)


# ---- the container's start script ------------------------------------------------------------------------------------

class Start(unittest.TestCase):
    """deploy/start.py starts the extension with its settings, and leaves it out when analytics is off."""

    def started(self, env, conf=None, stored=None):
        import importlib.util
        import sqlite3
        d = tempfile.mkdtemp(prefix="pnstartanalytics")
        self.addCleanup(shutil.rmtree, d, True)
        settings = os.path.join(d, "settings.conf")
        if conf:
            with open(settings, "w") as f:
                f.write(conf)
        db = os.path.join(d, "parlord.db")
        if stored:
            con = sqlite3.connect(db)
            con.execute("CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT)")
            for k, v in stored.items():
                con.execute("INSERT INTO meta VALUES (?, ?)", ("set:" + k, v))
            con.commit()
            con.close()
        env = dict(env, PARLOR_DB=db, PARLOR_SETTINGS=settings, PARLOR_ADAPTERS=env.get("PARLOR_ADAPTERS", "analytics"))
        clean = {k: "" for k in os.environ if k.startswith(("PARLOR_ANALYTICS", "PARLOR_CUSTOM"))}
        with mock.patch.dict(os.environ, dict(clean, **env)):
            spec = importlib.util.spec_from_file_location("pnstart_analytics_%d" % id(env),
                                                          os.path.join(ROOT, "deploy", "start.py"))
            st = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(st)
            started = []
            with mock.patch.object(st, "capabilities", lambda *a: 0), \
                    mock.patch.object(st, "start", lambda name, args, env=None: started.append((name, args, env))), \
                    mock.patch.object(st.time, "sleep", mock.Mock(side_effect=KeyboardInterrupt)), \
                    mock.patch("builtins.print") as out, mock.patch.object(st.signal, "signal"), \
                    mock.patch.object(st.sys, "argv", ["start.py"]):
                with self.assertRaises(KeyboardInterrupt):
                    st.main()
        self.dir = d
        self.printed = " ".join(" ".join(map(str, c.args)) for c in out.call_args_list)
        return {n: (a, e) for n, a, e in started}

    def test_the_defaults(self):
        got = self.started({})
        args, env = got["analytics"]
        self.assertEqual(args[0], "adapters.analytics")
        self.assertEqual(args[args.index("--keep-days") + 1], "7")
        self.assertTrue(args[args.index("--data") + 1].endswith(os.sep + "analytics"))
        self.assertTrue(args[args.index("--key") + 1].endswith("analytics.key"))
        self.assertEqual(args[args.index("--core") + 1], "127.0.0.1:6590")
        for flag in ("--intake", "--custom"):
            self.assertNotIn(flag, args)
        self.assertIsNone(env)
        self.assertTrue(os.path.isdir(os.path.join(self.dir, "analytics")))
        self.assertTrue(os.path.exists(os.path.join(self.dir, "frontends", "analytics.key")))

    def test_the_settings_file_the_admin_store_and_the_environment(self):
        key = "a-shared-key-of-sixteen-or-more"
        got = self.started({"PARLOR_ANALYTICS_KEEP_DAYS": "9", "PARLOR_ANALYTICS_INTAKE": "127.0.0.1:1111"},
                           "analytics.keep_days=30\nanalytics.intake=0.0.0.0:6522\nanalytics.intake_key=%s\n" % key)
        args, env = got["analytics"]
        self.assertEqual(args[args.index("--keep-days") + 1], "30")             # the settings file, over the environment
        self.assertEqual(args[args.index("--intake") + 1], "0.0.0.0:6522")
        self.assertEqual(env, {"PARLOR_ANALYTICS_INTAKE_KEY": key})              # the key: in the environment, not the arguments
        self.assertNotIn(key, " ".join(args))
        got = self.started({}, "analytics.keep_days=30\n", {"analytics.keep_days": "45"})
        self.assertEqual(got["analytics"][0][got["analytics"][0].index("--keep-days") + 1], "45")    # the admin menus first
        got = self.started({"PARLOR_ANALYTICS_KEEP_DAYS": "12"})
        self.assertEqual(got["analytics"][0][got["analytics"][0].index("--keep-days") + 1], "12")
        got = self.started({"PARLOR_ANALYTICS_KEEP_DAYS": "400"})
        self.assertEqual(got["analytics"][0][got["analytics"][0].index("--keep-days") + 1], "7")       # out of range: the default

    def test_an_intake_without_a_key_stays_off(self):
        got = self.started({}, "analytics.intake=0.0.0.0:6522\n")
        self.assertNotIn("--intake", got["analytics"][0])
        self.assertIsNone(got["analytics"][1])
        self.assertIn("analytics.intake_key is not; the intake stays off", self.printed)

    def test_the_custom_directory(self):
        got = self.started({"PARLOR_CUSTOM_DIR": "/providers"})
        args = got["analytics"][0]
        self.assertEqual(args[args.index("--custom") + 1], "/providers")

    def test_off_leaves_the_extension_out(self):
        for how in (({"PARLOR_ANALYTICS_ENABLED": "off"}, None, None), ({}, "analytics.enabled=off\n", None),
                    ({}, None, {"analytics.enabled": "off"}), ({"PARLOR_ANALYTICS_ENABLED": "on"}, "analytics.enabled=off\n", None)):
            got = self.started(*how)
            self.assertNotIn("analytics", got, how)
        self.assertIn("analytics", self.started({"PARLOR_ANALYTICS_ENABLED": "off"}, "analytics.enabled=on\n"))

    def test_the_other_extensions_are_started_as_before(self):
        got = self.started({"PARLOR_ADAPTERS": "web,analytics"})
        self.assertEqual(sorted(got), ["analytics", "parlord", "web"])
        self.assertNotIn("--host", got["analytics"][0])


class Catalog(unittest.TestCase):
    def test_analytics_is_an_extension_of_the_catalog(self):
        from adapters import catalog
        self.assertIn(("analytics", "adapters.analytics", 6522), [a[:3] for a in catalog.ADAPTERS])
        self.assertIn("analytics", catalog.default_enabled())
        self.assertEqual(catalog.parse("analytics,web"), ["web", "analytics"])
        self.assertNotIn("analytics", catalog.PUBLISHED)

    def test_the_image_has_its_user(self):
        with open(os.path.join(ROOT, "Dockerfile")) as f:
            self.assertIn("analytics:10064", f.read())


if __name__ == "__main__":
    unittest.main()
