"""The analytics providers (docs/analytics.md): what the analytics extension runs for every event.

A provider is a subclass of Provider. The stack gives every provider every event, and what a provider does
with an event is its own business: it may record it, ignore it, forward it, batch it or count it. The stack
guarantees two things. Each provider gets its chance at each event, and a provider that fails or is slow
cannot affect the others or the caller. So each provider has a queue and a thread of its own. Stack.emit()
puts the event in each provider's queue without waiting. A full queue drops the event for that provider and
counts the drop.

BuiltIn is the provider that ships with ParlorNet: it writes the events to a SQLite database, keeps them for
analytics.keep_days and answers for the daily summary's traffic section. load_custom() loads the operator's
own providers from a directory.

A custom provider is a file in that directory:

    from adapters.providers import Provider

    class MyProvider(Provider):
        name = "mine"
        def handle(self, event):
            ...
"""
import importlib.util
import json
import os
import queue
import sqlite3
import sys
import threading
import time
from types import MappingProxyType

QUEUE_SIZE = 5000           # events waiting for one provider (as many as the core queues); more are dropped
                            # for it and counted
TICK_SECS = 1.0             # a provider's tick() comes about this often
LOAD_SECS = 10.0            # a custom file that takes longer than this to load is skipped
LOG_SECS = 60.0             # a provider's errors are logged at most this often
NAME_MOST = 40


class Event:
    """One event, as every provider gets it. It cannot be changed: a provider that wants to change it
    copies it with as_dict(), so it cannot change what the others get.

    name       what happened, in lower case words joined by dots: "web.page", "signin.fail"
    time       when, in seconds since 1970 (a float)
    actor      a player's name, or None
    addr       the network address it came from (an IP address as text), or None
    props      a read-only mapping of properties: text, whole numbers, numbers and True or False
    """
    __slots__ = ("name", "time", "actor", "addr", "props")

    def __init__(self, name, time, actor=None, addr=None, props=None):
        self.name, self.time, self.actor, self.addr = name, time, actor, addr
        self.props = MappingProxyType(dict(props or {}))

    def as_dict(self):
        return {"name": self.name, "time": self.time, "actor": self.actor, "addr": self.addr,
                "props": dict(self.props)}

    @classmethod
    def from_dict(cls, d):
        return cls(d["name"], d["time"], d.get("actor"), d.get("addr"), d.get("props"))

    def __repr__(self):
        return "Event(%r, %r, %r)" % (self.name, self.actor, self.addr)


class Provider:
    """The base class of a provider. Override handle(). The class is built with no arguments, once, when the
    extension starts. handle(), tick() and close() all run on the provider's own thread, one at a time.

    name    what the admin menus call this provider (by default, the class's name)
    """
    name = ""

    def handle(self, event):
        """Called for every event, in the order they came. Do what you like with it. An exception is counted
        and logged, and the next event comes as usual. A call that takes long makes this provider's queue
        fill up, and then its events are dropped and counted. No other provider is affected."""

    def tick(self):
        """Called about once a second, also when no event has come. A provider that batches flushes here."""

    def close(self):
        """Called once when the extension stops."""


def provider_name(p):
    raw = p.name if isinstance(getattr(p, "name", ""), str) and p.name else type(p).__name__
    return "".join(c if " " <= c <= "~" else "?" for c in raw)[:NAME_MOST]


class Runner:
    """One provider with its queue and its thread."""
    STOP = object()

    def __init__(self, provider, size=QUEUE_SIZE, tick_secs=TICK_SECS, log=None, clock=time.monotonic):
        self.provider, self.name = provider, provider_name(provider)
        self.queue = queue.Queue(size)
        self.tick_secs, self.clock = tick_secs, clock
        self.log = log or (lambda text: print(text, file=sys.stderr, flush=True))
        self.handled = self.errors = self.dropped = 0
        self.last_error = ""
        self.logged_at = None
        self.thread = threading.Thread(target=self.run, name="provider-" + self.name, daemon=True)

    def start(self):
        self.thread.start()

    def offer(self, event):
        """Never waits."""
        try:
            self.queue.put_nowait(event)
        except queue.Full:
            self.dropped += 1

    def failed(self, e):
        self.errors += 1
        self.last_error = "%s: %s" % (type(e).__name__, str(e)[:80].replace("\n", " "))
        now = self.clock()
        if self.logged_at is None or now - self.logged_at >= LOG_SECS:
            self.logged_at = now
            self.log("analytics: provider %s failed (%d so far): %s" % (self.name, self.errors, self.last_error))

    def run(self):
        ticked = self.clock()
        while True:
            try:
                item = self.queue.get(timeout=self.tick_secs)
            except queue.Empty:
                item = None
            if item is self.STOP:
                break
            if item is not None:
                try:
                    self.provider.handle(item)
                    self.handled += 1
                except Exception as e:
                    self.failed(e)
            if item is None or self.clock() - ticked >= self.tick_secs:
                ticked = self.clock()
                try:
                    self.provider.tick()
                except Exception as e:
                    self.failed(e)
        try:
            self.provider.close()
        except Exception as e:
            self.failed(e)

    def stop(self, wait=2.0):
        try:
            self.queue.put_nowait(self.STOP)
        except queue.Full:
            pass
        self.thread.join(wait)

    def status(self):
        return {"name": self.name, "handled": self.handled, "errors": self.errors, "dropped": self.dropped,
                "queued": self.queue.qsize(), "last_error": self.last_error}


class Stack:
    """Every provider for every event, in the order given, and no provider in the way of another."""

    def __init__(self, providers, size=QUEUE_SIZE, tick_secs=TICK_SECS, log=None):
        self.runners = [Runner(p, size, tick_secs, log) for p in providers]
        self.emitted = 0

    def start(self):
        for r in self.runners:
            r.start()

    def emit(self, event):
        """Give an event to every provider. Never waits and never raises, whatever the providers do."""
        self.emitted += 1
        for r in self.runners:
            r.offer(event)

    def stop(self):
        for r in self.runners:
            r.stop()

    def status(self):
        return [r.status() for r in self.runners]


# ---- the built-in provider ---------------------------------------------------------------------------------

class BuiltIn(Provider):
    """Writes every event to a SQLite database and keeps it for keep_days days. It is for abuse monitoring, so
    it keeps addresses, and it is where the daily summary's traffic section comes from. Rows are written in
    batches, from tick() and when 200 are waiting."""
    name = "built-in"
    BATCH = 200
    FLUSH_SECS = 2.0
    SWEEP_SECS = 3600.0

    def __init__(self, path, keep_days=7, clock=time.time):
        self.path, self.keep_days, self.clock = path, keep_days, clock
        self.lock = threading.RLock()
        self.rows = []
        self.flushed_at = self.swept_at = 0.0
        self.con = sqlite3.connect(path, check_same_thread=False, timeout=10)
        with self.lock:
            self.con.execute("PRAGMA journal_mode=WAL")
            self.con.execute("CREATE TABLE IF NOT EXISTS events (id INTEGER PRIMARY KEY, time REAL NOT NULL, "
                             "name TEXT NOT NULL, actor TEXT, addr TEXT, props TEXT NOT NULL)")
            self.con.execute("CREATE INDEX IF NOT EXISTS events_time ON events (time)")
            self.con.execute("CREATE INDEX IF NOT EXISTS events_name ON events (name, time)")
            self.con.commit()
        self.sweep()

    def handle(self, event):
        with self.lock:
            self.rows.append((event.time, event.name, event.actor, event.addr,
                              json.dumps(dict(event.props), separators=(",", ":"))))
            if len(self.rows) >= self.BATCH:
                self.flush()

    def tick(self):
        now = self.clock()
        with self.lock:
            if self.rows and now - self.flushed_at >= self.FLUSH_SECS:
                self.flush()
            if now - self.swept_at >= self.SWEEP_SECS:
                self.sweep(now)

    def flush(self):
        with self.lock:
            rows, self.rows = self.rows, []
            self.flushed_at = self.clock()
            if rows:
                self.con.executemany("INSERT INTO events (time, name, actor, addr, props) VALUES (?, ?, ?, ?, ?)", rows)
                self.con.commit()

    def sweep(self, now=None):
        """Delete the events older than keep_days. -> how many."""
        now = self.clock() if now is None else now
        with self.lock:
            self.flush()
            self.swept_at = now
            n = self.con.execute("DELETE FROM events WHERE time < ?", (now - self.keep_days * 86400,)).rowcount
            self.con.commit()
            return n

    def clear(self):
        """Delete every event. -> how many."""
        with self.lock:
            self.rows = []
            n = self.con.execute("DELETE FROM events").rowcount
            self.con.commit()
            self.con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            return n

    def forget(self, name):
        """An account was deleted: its name is the actor "unknown" in every event kept (whatever the case it was
        written in). -> how many events changed."""
        with self.lock:
            self.flush()
            n = self.con.execute("UPDATE events SET actor = 'unknown' WHERE lower(actor) = ?", (name.lower(),)).rowcount
            self.con.commit()
            return n

    def close(self):
        with self.lock:
            self.flush()
            self.con.close()

    def count(self):
        """(events kept, the time of the oldest or None)."""
        with self.lock:
            self.flush()
            n, oldest = self.con.execute("SELECT COUNT(*), MIN(time) FROM events").fetchone()
            return n, oldest

    def events(self, since=0.0, name=None):
        """The kept events from since on, as Event objects, oldest first (for tests and tools)."""
        with self.lock:
            self.flush()
            sql, args = "SELECT time, name, actor, addr, props FROM events WHERE time >= ?", [since]
            if name:
                sql, args = sql + " AND name = ?", args + [name]
            return [Event(n, t, a, ad, json.loads(p)) for t, n, a, ad, p in
                    self.con.execute(sql + " ORDER BY time, id", args).fetchall()]

    def digest(self, since, until):
        """What the daily summary's traffic section reports for the events from since to until: connections
        per port or extension, web requests with the share from crawlers and the top paths, the distinct
        addresses and the busiest, connections that failed at the start and requests the limits refused."""
        with self.lock:
            self.flush()
            span = (since, until)

            def rows(sql, *args):
                return self.con.execute(sql, span + args).fetchall()

            def one(sql, *args):
                return rows(sql, *args)[0]
            where = " WHERE time >= ? AND time <= ?"
            conns = [[connection_label(e, p), n] for e, p, n in rows(
                "SELECT json_extract(props, '$.ext'), json_extract(props, '$.port'), COUNT(*) FROM events" + where +
                " AND name = 'conn.open' GROUP BY 1, 2 ORDER BY 3 DESC LIMIT 12")]
            conns.sort(key=lambda c: (-c[1], c[0]))
            web, crawlers = one("SELECT COUNT(*), COALESCE(SUM(COALESCE(json_extract(props, '$.crawler'), '') != ''), 0) "
                                "FROM events" + where + " AND name = 'web.page'")
            paths = [[p or "?", n] for p, n in rows(
                "SELECT json_extract(props, '$.path'), COUNT(*) FROM events" + where +
                " AND name = 'web.page' GROUP BY 1 ORDER BY 2 DESC, 1 LIMIT 5")]
            distinct = one("SELECT COUNT(DISTINCT addr) FROM events" + where + " AND addr IS NOT NULL")[0]
            busiest = [[a, n] for a, n in rows(
                "SELECT addr, COUNT(*) FROM events" + where + " AND addr IS NOT NULL GROUP BY 1 "
                "ORDER BY 2 DESC, 1 LIMIT 5")]
            failed = one("SELECT COUNT(*) FROM events" + where + " AND name = 'conn.failed'")[0]
            why = [[w or "?", n] for w, n in rows(
                "SELECT json_extract(props, '$.reason'), COUNT(*) FROM events" + where +
                " AND name = 'conn.failed' GROUP BY 1 ORDER BY 2 DESC, 1 LIMIT 4")]
            refused = one("SELECT COUNT(*) FROM events" + where + " AND name = 'limit.hit'")[0]
            limits = [[w or "?", n] for w, n in rows(
                "SELECT json_extract(props, '$.limit'), COUNT(*) FROM events" + where +
                " AND name = 'limit.hit' GROUP BY 1 ORDER BY 2 DESC, 1 LIMIT 4")]
            total = one("SELECT COUNT(*) FROM events" + where)[0]
            play = self.play_digest(rows, where, until)
        return {"since": since, "until": until, "events": total, "connections": conns,
                "web": {"requests": web, "crawler": int(crawlers), "paths": paths},
                "addresses": {"distinct": distinct, "busiest": busiest},
                "failed": {"count": failed, "reasons": why}, "refused": {"count": refused, "limits": limits},
                "play": play}

    PEOPLE = ("((name = 'signin.ok' AND COALESCE(json_extract(props, '$.method'), '') != 'bot') OR "
              "(name = 'turn.played' AND COALESCE(json_extract(props, '$.bot'), 0) = 0))")

    def play_digest(self, rows, where, until):
        """The play part of the digest, counts only: for each game the tables started (and how many had a bot
        at them), the turns by people and by bots, the games finished (not abandoned) and their turns, and the games
        abandoned; then the distinct players active in the period and in the last 7 days (or as far back as events are
        kept), the new accounts, the sign-ups refused by reason, the busiest sample of players online, and how
        the players online were spread over the ways in. No name is in it."""
        games = {}

        def game(g):
            return games.setdefault(g or "?", {"started": 0, "vs_bot": 0, "people": 0, "bots": 0, "finished": 0,
                                               "turns": 0, "abandoned": 0})
        for g, n, bot in rows("SELECT json_extract(props, '$.game'), COUNT(*), COALESCE(SUM(COALESCE("
                              "json_extract(props, '$.vs_bot'), 0)), 0) FROM events" + where +
                              " AND name = 'table.started' GROUP BY 1"):
            game(g)["started"], game(g)["vs_bot"] = n, int(bot)
        for g, bot, n in rows("SELECT json_extract(props, '$.game'), COALESCE(json_extract(props, '$.bot'), 0), "
                              "COUNT(*) FROM events" + where + " AND name = 'turn.played' GROUP BY 1, 2"):
            game(g)["bots" if bot else "people"] += n
        for g, out, n, turns in rows("SELECT json_extract(props, '$.game'), json_extract(props, '$.outcome'), "
                                     "COUNT(*), COALESCE(SUM(COALESCE(json_extract(props, '$.turns'), 0)), 0) "
                                     "FROM events" + where + " AND name = 'game.finished' GROUP BY 1, 2"):
            if out == "abandoned":
                game(g)["abandoned"] += n
            else:
                game(g)["finished"] += n
                game(g)["turns"] += int(turns)
        listed = sorted(games.items(), key=lambda kv: (-(kv[1]["started"] + kv[1]["people"] + kv[1]["bots"]), kv[0]))
        days = max(1, min(7, int(self.keep_days)))
        active = rows("SELECT COUNT(DISTINCT actor) FROM events" + where + " AND actor IS NOT NULL AND " + self.PEOPLE)[0][0]
        week = self.con.execute("SELECT COUNT(DISTINCT actor) FROM events WHERE time >= ? AND time <= ? AND "
                                "actor IS NOT NULL AND " + self.PEOPLE, (until - days * 86400, until)).fetchone()[0]
        new = rows("SELECT COUNT(*) FROM events" + where + " AND name = 'signin.ok' AND COALESCE(json_extract("
                   "props, '$.new'), 0) = 1 AND COALESCE(json_extract(props, '$.method'), '') != 'bot'")[0][0]
        refused = [[w or "?", n] for w, n in rows(
            "SELECT json_extract(props, '$.why'), COUNT(*) FROM events" + where +
            " AND name = 'signup.refused' GROUP BY 1 ORDER BY 2 DESC, 1")]
        peak, spread = None, {}
        for at, props in rows("SELECT time, props FROM events" + where + " AND name = 'presence' ORDER BY time"):
            p = json.loads(props)
            if peak is None or p.get("players", 0) > peak[0]:
                peak = (p.get("players", 0), at)
            for k, v in p.items():
                if k.startswith("ext_") and isinstance(v, int):
                    spread[k[4:]] = spread.get(k[4:], 0) + v
        return {"games": [dict(g=g, **v) for g, v in listed[:12]],
                "players": {"active": active, "week": week, "days": days, "new": new, "refused": refused,
                            "peak": {"players": peak[0], "at": peak[1]} if peak and peak[0] else None,
                            "ways": sorted(([k, v] for k, v in spread.items()), key=lambda kv: (-kv[1], kv[0]))[:8]}}


def connection_label(ext, port):
    """"telnet (6502)", "native (6501)", "port 6513" or "?" for what conn.open said."""
    if ext and port:
        return "%s (%s)" % (ext, port)
    return str(ext) if ext else ("port %s" % port if port else "?")


# ---- the operator's own providers ---------------------------------------------------------------------------

def _load_file(path, found, problems):
    name = os.path.basename(path)
    try:
        mod = "parlornet_custom_" + name[:-3].replace(".", "_")
        spec = importlib.util.spec_from_file_location(mod, path)
        module = importlib.util.module_from_spec(spec)
        sys.modules[mod] = module       # for code that looks its own module up (dataclasses do)
        try:
            spec.loader.exec_module(module)
        except BaseException:
            sys.modules.pop(mod, None)
            raise
        classes = [c for c in vars(module).values() if isinstance(c, type) and issubclass(c, Provider)
                   and c is not Provider and c.__module__ == module.__name__]
        for cls in classes:
            found.append((name, cls()))
        if not classes:
            problems.append((name, "defines no subclass of Provider"))
    except BaseException as e:      # a bad file: SyntaxError, ImportError, SystemExit, anything
        problems.append((name, "%s: %s" % (type(e).__name__, str(e)[:100].replace("\n", " "))))


def load_custom(directory, log=None, wait=LOAD_SECS):
    """Every *.py file of the directory (in name order, not those that start with _ or .) that defines a subclass of
    Provider -> ([providers], [(file, what went wrong)]). A file that fails to load, or takes longer than wait
    seconds, is logged and skipped, and the others load. A missing directory has none."""
    log = log or (lambda text: print(text, file=sys.stderr, flush=True))
    providers, problems = [], []
    try:
        names = sorted(n for n in os.listdir(directory)
                       if n.endswith(".py") and not n.startswith(("_", ".")) and os.path.isfile(os.path.join(directory, n)))
    except OSError:
        return providers, problems
    for name in names:
        found, bad = [], []
        t = threading.Thread(target=_load_file, args=(os.path.join(directory, name), found, bad), daemon=True)
        t.start()
        t.join(wait)
        if t.is_alive():
            bad.append((name, "took longer than %d seconds to load" % wait))
            found = []
        for n, why in bad:
            log("analytics: custom provider file %s was skipped: %s" % (n, why))
        problems.extend(bad)
        for n, p in found:
            log("analytics: custom provider %s loaded from %s" % (provider_name(p), n))
            providers.append(p)
    return providers, problems
