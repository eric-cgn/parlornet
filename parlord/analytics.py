"""Analytics events (docs/analytics.md): what the core knows about analytics, which is little on purpose.

Anything can report an event: the core, the server extensions and, over HTTP, an operator's own tools. An
event has a name, a time, an actor (a player name or none), a network address (or none) and a few properties.
The core never runs a provider and never loads custom code. It keeps a short queue of events in memory, and the
analytics extension (adapters/analytics.py) takes them from it over the extension channel (ANALYTICS, docs/protocol.md)
and gives them to its providers. A full queue drops events and counts the drops, so a caller never waits.

This module holds what the core and the extensions share. clean_event() checks one event, Hub is the core's
queue with the last status and traffic digest of the extension, and CHECKS are the settings' checks for the
admin menus.

Settings come from the admin store or the settings file, else from the environment (PARLOR_ANALYTICS_ENABLED
and so on, allowance.env_name), else the defaults here.
"""
import ipaddress
import json
import math
import re
import threading
import time
from collections import deque

from .allowance import setting
from .events import UNKNOWN

ENABLED, KEEP, INTAKE, INTAKE_KEY = "analytics.enabled", "analytics.keep_days", "analytics.intake", "analytics.intake_key"
SETTINGS = (ENABLED, KEEP, INTAKE, INTAKE_KEY)
KEEP_DEFAULT, KEEP_MOST = 7, 90
ANALYTICS_EXTENSION = "analytics"   # the server extension that takes the events (its key's name)

NAME_RE = re.compile(r"^[a-z][a-z0-9_]*(\.[a-z0-9_]+){0,3}\Z")
KEY_RE = re.compile(r"^[a-z][a-z0-9_]{0,19}\Z")
NAME_MOST, ACTOR_MOST, TEXT_MOST, PROPS_MOST = 40, 32, 100, 24
FIELDS = ("name", "time", "actor", "addr", "props")
EARLIEST = 946684800.0              # 2000-01-01: no event is older
AHEAD_SECS = 86400                  # or more than a day ahead of the clock
BATCH_EVENTS = 200                  # at most this many events in one ANALYTICS batch or one HTTP post
BATCH_BYTES = 65536                 # and at most this many bytes
STATUS_BYTES = 16384                # the extension's status report
FORGET_MOST = 100                   # deleted names the core holds for the extension to forget
QUEUE_MOST = 5000                   # events the core holds for the extension; more are dropped and counted
PRESENCE_SECS = 300                 # the core samples who is here this often
STALE_SECS = 60                     # an extension that has not reported for this long is not running
DIGEST_STALE_SECS = 900             # a traffic digest older than this is not used for the summary
DIGEST_LEAD_SECS = 900              # the extension builds its digest from this long before the summary is due
OFF_WORDS = ("off", "0", "no", "false")


# The events reported from the start: name -> (who reports it, its properties, what it is), for the docs
# (docs/analytics.md) and the tests that keep the docs true. Never a password, key, session id or chat text.
EVENTS = {
    "signin.ok": ("core", "method, new", "a player signed in, or signed up and in; new is true for a new account"),
    "signin.fail": ("core", "method, exists, why", "a sign-in failed: wrong, locked, nokey, noplayer or suspended"),
    "conn.open": ("core, extensions", "ext, port", "a connection opened on the native port or on an extension's port"),
    "conn.failed": ("core", "ext, port, reason", "a connection failed its opening: protocol, version or timeout"),
    "limit.hit": ("core, extensions", "limit, ext, port", "a request was refused by a per-address limit"),
    "web.page": ("web", "path, status, crawler, ext, port", "a web page or file was served"),
    "input.check_failed": ("core", "reason, count", "the operator's check of names and machine lines failed; count says how many texts were refused"),
    "report.filed": ("core", "game, named", "a player or a visitor filed a report; named says whether it names a player"),
    "table.started": ("core", "game, players, vs_bot, public", "a table started: all its seats are taken"),
    "turn.played": ("core", "game, players, bot", "a turn was played, by a person or by a bot"),
    "game.finished": ("core", "game, players, turns, outcome, minutes, vs_bot", "a game ended"),
    "presence": ("core", "players, tables, ext_NAME", "who is here, sampled every 5 minutes"),
    "signup.refused": ("core", "why", "a sign-up was refused"),
    "call.started": ("core", "", "a dial-in call came in"),
    "call.ended": ("core", "minutes", "a dial-in call ended, after this many minutes"),
}


def text_of(value, most):
    """Printable ASCII only (anything else becomes ?), trimmed, at most most characters."""
    return "".join(c if " " <= c <= "~" else "?" for c in str(value)).strip()[:most]


def addr_of(value):
    """An IP address as text (an IPv4-mapped IPv6 address as IPv4), or None when value is none or is not one."""
    try:
        ip = ipaddress.ip_address(str(value).strip())
    except ValueError:
        return None
    return str(ip.ipv4_mapped if ip.version == 6 and ip.ipv4_mapped else ip)


def clean_event(raw, now=None):
    """One event as a dict from what a reporter sent (a dict from JSON) -> {"name", "time", "actor", "addr",
    "props"}, or ValueError saying what is wrong. The name is lower case words joined by dots, the time seconds
    since 1970 (the clock's by default), the actor a player's name or None, the address an IP address or
    None, and the properties at most PROPS_MOST of text, whole numbers, numbers and true or false, with names
    of lower case letters, digits and _. A property whose value is None is left out. Text is printable ASCII,
    and anything else is a mistake."""
    now = time.time() if now is None else now
    if not isinstance(raw, dict):
        raise ValueError("an event is a JSON object")
    extra = sorted(set(raw) - set(FIELDS))
    if extra:
        raise ValueError("%s is not a field of an event; the fields are %s" % (text_of(extra[0], 30), ", ".join(FIELDS)))
    name = raw.get("name")
    if not isinstance(name, str) or len(name) > NAME_MOST or not NAME_RE.match(name):
        raise ValueError("name is lower case words joined by dots, such as web.page, at most %d characters" % NAME_MOST)
    at = raw.get("time", now)
    if isinstance(at, bool) or not isinstance(at, (int, float)) or not math.isfinite(at):
        raise ValueError("time is seconds since 1970")
    if not EARLIEST <= at <= now + AHEAD_SECS:
        raise ValueError("time is out of range")
    actor = raw.get("actor")
    if actor is not None:
        if not isinstance(actor, str):
            raise ValueError("actor is a name or null")
        actor = text_of(actor, ACTOR_MOST) or None
    addr = raw.get("addr")
    if addr is not None:
        addr = addr_of(addr)
        if addr is None:
            raise ValueError("addr is an IP address or null")
    props = {} if raw.get("props") is None else raw["props"]
    if not isinstance(props, dict) or len(props) > PROPS_MOST:
        raise ValueError("props is an object of at most %d properties" % PROPS_MOST)
    out = {}
    for key, value in props.items():
        if not isinstance(key, str) or not KEY_RE.match(key):
            raise ValueError("a property's name is lower case letters, digits and _, at most 20 characters")
        if value is None:
            continue
        if isinstance(value, bool):
            out[key] = value
        elif isinstance(value, int):
            if abs(value) > 2 ** 53:
                raise ValueError("%s is too large a number" % key)
            out[key] = value
        elif isinstance(value, float):
            if not math.isfinite(value):
                raise ValueError("%s is not a number" % key)
            out[key] = value
        elif isinstance(value, str):
            out[key] = text_of(value, TEXT_MOST)
        else:
            raise ValueError("%s is text, a number or true or false" % key)
    return {"name": name, "time": float(at), "actor": actor, "addr": addr, "props": out}


def check_enabled(v):
    v = v.strip().lower()
    if v not in ("", "on", "off"):
        raise ValueError("on or off")
    return v


def check_keep(v):
    v = v.strip()
    if v and (not v.isdigit() or not 1 <= int(v) <= KEEP_MOST):
        raise ValueError("a whole number of days from 1 to %d" % KEEP_MOST)
    return str(int(v)) if v else ""


def check_intake(v):
    """analytics.intake: where the intake listens, host:port, such as 0.0.0.0:6522 (the address inside the
    container). Empty turns the intake off."""
    v = v.strip()
    if not v:
        return v
    host, _, port = v.rpartition(":")
    try:
        ok = bool(host) and port.isdigit() and 1 <= int(port) <= 65535
        if ok:
            ipaddress.ip_address(host.strip("[]"))
    except ValueError:
        ok = False
    if not ok:
        raise ValueError("an address and port such as 0.0.0.0:6522 or 127.0.0.1:6522")
    return v


def check_key(v):
    v = v.strip()
    if v and (not 16 <= len(v) <= 128 or any(not "!" <= c <= "~" for c in v)):
        raise ValueError("16 to 128 printable characters with no spaces")
    return v


CHECKS = {ENABLED: check_enabled, KEEP: check_keep, INTAKE: check_intake, INTAKE_KEY: check_key}


def keep_days(settings):
    v = setting(settings, KEEP)
    return int(v) if v.isdigit() and 1 <= int(v) <= KEEP_MOST else KEEP_DEFAULT


def is_enabled(settings):
    return setting(settings, ENABLED).lower() not in OFF_WORDS


class Hub:
    """The core's end of the event stream. report() is for the core's own events and never raises or waits.
    ingest() takes what an extension reported (ANALYTICS n), take() gives the analytics extension what is queued
    (ANALYTICS GET), and keep_status() holds its last report (ANALYTICS STAT), which the admin menus and the daily
    summary read.
    Everything may be called from the event loop and from worker threads."""

    def __init__(self, srv, clock=time.time):
        self.srv, self.clock = srv, clock
        self.lock = threading.Lock()
        self.queue = deque()
        self.accepted = 0           # events queued
        self.dropped = 0            # events dropped because the queue was full
        self.rejected = 0           # events refused for being malformed
        self.dropped_unsent = 0     # drops the extension was not told of yet
        self.taken_at = 0.0         # when the extension last took events
        self.status, self.status_at = None, 0.0
        self.clear_wanted = False   # the operator asked for the built-in database to be cleared
        self.forget_wanted = []     # names of deleted accounts the extension is to replace by "unknown"

    def enabled(self):
        return is_enabled(self.srv.settings)

    def report(self, name, actor=None, addr=None, **props):
        """An event from the core itself. Never raises."""
        try:
            if self.enabled():
                self.add(clean_event({"name": name, "actor": actor, "addr": addr_of(addr) if addr else None,
                                      "props": props}, self.clock()))
        except Exception:
            with self.lock:
                self.rejected += 1

    def add(self, event):
        with self.lock:
            if len(self.queue) >= QUEUE_MOST:
                self.dropped += 1
                self.dropped_unsent += 1
                return
            self.queue.append(event)
            self.accepted += 1

    def ingest(self, lines):
        """The lines of an ANALYTICS batch, each a JSON event -> (queued, refused). The analytics being off, they
        are read and dropped without a count."""
        if not self.enabled():
            return 0, 0
        ok = bad = 0
        now = self.clock()
        for line in lines:
            line = line.strip()
            if not line:
                continue
            try:
                self.add(clean_event(json.loads(line), now))
                ok += 1
            except (ValueError, RecursionError):
                bad += 1
        if bad:
            with self.lock:
                self.rejected += bad
        return ok, bad

    def take(self, most):
        """Up to most queued events, oldest first, and the drops the extension has not been told of."""
        with self.lock:
            self.taken_at = self.clock()
            out = [self.queue.popleft() for _ in range(min(most, len(self.queue)))]
            dropped, self.dropped_unsent = self.dropped_unsent, 0
            return out, dropped

    def keep_status(self, status):
        with self.lock:
            self.status, self.status_at = status, self.clock()

    def ask_clear(self):
        """The operator wants the built-in database cleared: the extension is told at its next ANALYTICS GET."""
        with self.lock:
            self.clear_wanted = True

    def forget(self, name):
        """An account was deleted: its name becomes "unknown" as the actor of the events still queued, and the
        extension is told, at its next ANALYTICS GET, to do the same in the built-in database."""
        key = name.lower()
        with self.lock:
            for e in self.queue:
                if (e.get("actor") or "").lower() == key:
                    e["actor"] = UNKNOWN
            self.forget_wanted = (self.forget_wanted + [name])[-FORGET_MOST:]

    def take_forget(self):
        """The names the extension has not been told to forget yet, once."""
        with self.lock:
            names, self.forget_wanted = self.forget_wanted, []
            return names

    def take_clear(self):
        """True once for each clear the operator asked for."""
        with self.lock:
            asked, self.clear_wanted = self.clear_wanted, False
            return asked

    def running(self):
        return self.status is not None and self.clock() - self.status_at < STALE_SECS

    def digest_since(self):
        """The start of the period the summary will cover, which the extension builds its digest for."""
        return int(self.srv.alerts.day["start"])

    def digest_wanted(self):
        """Whether the extension should build its digest now: the summary is due within DIGEST_LEAD_SECS, or late.
        The digest takes a little work, so it is not built the rest of the day."""
        return self.clock() >= self.srv.alerts.next_summary() - DIGEST_LEAD_SECS

    def digest(self, now=None):
        """The extension's last traffic digest when it is fresh, else None."""
        now = self.clock() if now is None else now
        s = self.status
        d = s.get("digest") if s else None
        if not self.enabled() or not d or now - d.get("until", 0) > DIGEST_STALE_SECS:
            return None
        return d

    def info(self):
        """For the admin menus."""
        s = self.status if self.running() else None
        with self.lock:
            queued, dropped, rejected = len(self.queue), self.dropped, self.rejected
        provs = (s or {}).get("providers", [])
        return {"enabled": self.enabled(), "keep_days": keep_days(self.srv.settings),
                "intake": setting(self.srv.settings, INTAKE), "running": s is not None,
                "age": int(self.clock() - self.status_at) if self.status else None,
                "providers": provs, "problems": (s or {}).get("problems", []),
                "queued": queued, "dropped_core": dropped, "refused": rejected,
                "dropped": dropped + sum(p.get("dropped", 0) for p in provs),
                "errors": sum(p.get("errors", 0) for p in provs),
                "intake_on": bool(((s or {}).get("intake") or {}).get("on")),
                "built_in": (s or {}).get("built_in"), "clear_wanted": self.clear_wanted}
