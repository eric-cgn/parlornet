"""A server extension's way to report analytics events (docs/analytics.md).

    from . import report
    report.event("web.page", addr=client, path="/lobby.htm", status=200, crawler="")

event() puts the event in a short list in memory and returns at once. Every few seconds a task sends what is
waiting to the core as one batch, ANALYTICS (docs/protocol.md, Analytics), over a connection of its own to the core.
The list is bounded. When it is full, the event is dropped and counted, so a core that is slow or gone never
makes a player or a page wait. Nothing happens until start() has run, which declare.start() does for every
extension that declares a protocol, so event() is safe to call anywhere.

Never put a password, a key, a session id, chat text or other player data in an event.
"""
import asyncio
import json
import ssl
import sys
import time
from collections import deque

from parlord import analytics

EVERY = 5.0             # seconds between batches
MAX_WAITING = 1000      # events waiting for the next batch; more are dropped
PER_BATCH = 100         # events in one batch, and the bytes of one batch are at most analytics.BATCH_BYTES // 2
RETRY = 10.0            # seconds before connecting to the core again

_reporter = None
_tasks = set()


def extension_name():
    """The catalog name of the extension this process runs ("telnet"), from its module, or ""."""
    try:
        from . import catalog
        module = sys.modules["__main__"].__spec__.name
        return next((n for n, m, _, _ in catalog.ADAPTERS if m == module), "")
    except (AttributeError, KeyError):
        return ""


class Reporter:
    def __init__(self, host, port, key_file=None, ext="", public_port=None, every=EVERY, clock=time.time):
        self.host, self.port, self.key_file = host, port, key_file
        self.ext, self.public_port, self.every, self.clock = ext, public_port, every, clock
        self.waiting = deque()
        self.dropped = self.sent = self.lost = 0
        self.core = None
        self.off = False        # the core does not know ANALYTICS

    def here(self):
        """The properties that say which extension an event is about."""
        out = {"ext": self.ext or None}
        if self.public_port:
            out["port"] = self.public_port
        return out

    def event(self, name, actor=None, addr=None, **props):
        """Never raises, never waits."""
        if self.off:
            return
        if len(self.waiting) >= MAX_WAITING:
            self.dropped += 1
            return
        self.waiting.append({"name": name, "time": round(self.clock(), 3), "actor": actor,
                             "addr": analytics.addr_of(addr) if addr else None, "props": props})

    def take(self):
        """The next batch as bytes (one JSON event per line), or b"". Events that cannot be sent as events
        are dropped and counted."""
        out, size = [], 0
        while self.waiting and len(out) < PER_BATCH:
            try:
                line = json.dumps(self.waiting[0], separators=(",", ":")).encode("ascii") + b"\n"
            except (TypeError, ValueError):
                self.waiting.popleft()
                self.lost += 1
                continue
            if size + len(line) > analytics.BATCH_BYTES // 2 and out:
                break
            self.waiting.popleft()
            out.append(line)
            size += len(line)
        return b"".join(out)

    async def flush(self):
        """Send the waiting events as batches. A failure drops that batch and counts it."""
        from .common import CoreClient, CoreError, split_line      # common.py reports events too, so it imports this module
        while self.waiting and not self.off:
            body = self.take()
            if not body:
                continue
            n = body.count(b"\n")
            try:
                if self.core is None:
                    self.core = await CoreClient.connect(self.host, self.port, self.key_file)
                _, final = await self.core.batch(["ANALYTICS"], body)
                if split_line(final)[:2] == ["ERROR", "UNKNOWN"]:
                    self.off = True         # a core from before analytics
                elif split_line(final)[0] == "ERROR":
                    self.lost += n
                else:
                    self.sent += n
            except (OSError, CoreError, ssl.SSLError, asyncio.TimeoutError, asyncio.IncompleteReadError):
                self.lost += n
                self.hang_up()
                return

    def hang_up(self):
        if self.core is not None:
            self.core.close()
            self.core = None

    async def run(self):
        while True:
            await asyncio.sleep(self.every)
            try:
                await self.flush()
            except Exception as e:      # the reporting never ends the extension
                print("report: %s" % type(e).__name__, file=sys.stderr, flush=True)
                self.hang_up()
            if self.core is None and self.waiting:
                await asyncio.sleep(RETRY)


def event(name, actor=None, addr=None, **props):
    """Report an event, if reporting has started. Never raises, never waits."""
    if _reporter is not None:
        try:
            _reporter.event(name, actor, addr, **props)
        except Exception:
            pass


def here():
    """The properties {ext, port} of this extension for an event about its own connections."""
    return _reporter.here() if _reporter is not None else {}


def start(args, key_file=None, ext=None):
    """Start reporting for this extension: args has core_host, core_port, port and public_port (declare.start's).
    Returns the task."""
    global _reporter
    r = _reporter = Reporter(args.core_host, args.core_port, key_file,
                             extension_name() if ext is None else ext,
                             getattr(args, "public_port", None) or getattr(args, "port", None))
    t = asyncio.ensure_future(r.run())
    _tasks.add(t)
    t.add_done_callback(_tasks.discard)
    return t
