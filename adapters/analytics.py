"""The analytics extension (docs/analytics.md): the stack of providers, in a process of its own.

Anything can report an analytics event. The core and the other server extensions send theirs to the core over
the extension channel (ANALYTICS, docs/protocol.md, Analytics), and this extension takes them from the core every
second (ANALYTICS GET) and gives each to every provider (adapters/providers.py): the built-in provider, which keeps
them in a SQLite database, and the operator's own, loaded from a directory (--custom, PARLOR_CUSTOM_DIR, by
default /custom). Because it is a server extension with its own key and user, a slow provider, a network outage
or a bug in custom code cannot stall a game. The core never loads the custom directory.

It also reports its status to the core every few seconds (ANALYTICS STAT): the providers, their counts of events,
drops and errors, and every few minutes the digest of the built-in provider's database for the daily summary.
It listens for events posted over HTTP when the operator gives an address (--intake, analytics.intake) and a
key (the environment's PARLOR_ANALYTICS_INTAKE_KEY, from analytics.intake_key).

    python3 -m adapters.analytics --core 127.0.0.1:6590 --key /data/frontends/analytics.key --data /data/analytics

The intake: POST /events with the header X-Analytics-Key and a JSON body {"events": [event, ...]}, up to 200
events. An event is {"name": "web.page", "time": 1764400000.5, "actor": null, "addr": "203.0.113.7", "props":
{"path": "/"}}; only the name is required.
"""
import argparse
import asyncio
import hmac
import json
import os
import signal
import ssl
import time
from collections import deque

from parlord import analytics as A

from . import providers
from .common import CoreClient, CoreError, core_error, split_line

POLL_SECS = 1.0         # between the requests for events
GET_MOST = 200          # events in one request (the core gives 200 at most)
STAT_SECS = 10.0        # between status reports
DIGEST_SECS = 240.0     # between digests of the built-in database, while the core wants them
RETRY_SECS = 5.0        # before connecting to the core again
HTTP_BODY = 262144      # the most bytes of an intake post
HTTP_CONNS = 32         # intake connections at once
HTTP_RATE = (60, 60)    # posts one address may make: this many in this many seconds
HTTP_FAILS = (10, 60)   # wrong keys one address may send: this many in this many seconds, then it waits
PROBLEMS_MOST, PROVIDERS_MOST = 10, 20


def sane(text, most=160):
    return "".join(c if " " <= c <= "~" else "?" for c in str(text))[:most]


class Link:
    """The connection to the core: events in, status out."""

    def __init__(self, host, port, key_file, stack, builtin, problems=(), intake=None, clock=time.time):
        self.host, self.port, self.key_file = host, port, key_file
        self.stack, self.builtin, self.problems, self.intake, self.clock = stack, builtin, list(problems), intake, clock
        self.core_dropped = 0       # events the core dropped from a full queue, as it told us
        self.taken = 0              # events taken from the core
        self.cleared_at = 0.0
        self.since = clock() - 86400    # the start of the period the summary covers, which the core tells
        self.digest, self.digest_at = None, 0.0
        self.stat_at = 0.0
        self.want = False           # the core wants the digest now: the daily summary is due soon

    async def run(self):
        while True:
            core = None
            try:
                core = await CoreClient.connect(self.host, self.port, self.key_file)
                await self.talk(core)
            except (OSError, CoreError, ssl.SSLError, asyncio.TimeoutError, asyncio.IncompleteReadError):
                pass
            finally:
                if core is not None:
                    core.close()
            await asyncio.sleep(RETRY_SECS)

    async def talk(self, core):
        while True:
            got = await self.poll(core)
            if self.clock() - self.stat_at >= STAT_SECS:
                await self.report(core)
            if got < GET_MOST:
                await asyncio.sleep(POLL_SECS)

    async def poll(self, core):
        """One ANALYTICS GET: the events go to the stack. -> how many came."""
        data, final = await core.req("ANALYTICS", "GET", GET_MOST)
        parts = split_line(final)
        if parts[:2] == ["ERROR", "RATE"]:
            return 0            # the core asked for a pause: the next poll is a second away
        if parts[0] == "ERROR":
            raise core_error(final)
        for line in data:
            fields = split_line(line)
            if fields == ["ANALYTICS", "CLEAR"]:
                await self.clear()
            elif fields[:2] == ["ANALYTICS", "FORGET"] and len(fields) == 3:
                await self.forget(fields[2])
            elif fields[0] == "ANALYTICS" and len(fields) == 2:
                try:
                    self.stack.emit(providers.Event.from_dict(json.loads(fields[1])))
                    self.taken += 1
                except (ValueError, KeyError, TypeError):
                    pass
        try:
            self.core_dropped += int(parts[2])
            return int(parts[1])
        except (IndexError, ValueError):
            return 0

    async def clear(self):
        if self.builtin is not None:
            n = await asyncio.to_thread(self.builtin.clear)
            self.cleared_at = self.clock()
            print("analytics: the operator cleared the built-in database (%d events)" % n, flush=True)

    async def forget(self, name):
        """The core deleted an account: its name is "unknown" in the built-in database from now on."""
        if self.builtin is not None:
            n = await asyncio.to_thread(self.builtin.forget, name)
            print("analytics: a deleted account's name was replaced in %d events" % n, flush=True)

    def status(self):
        """What ANALYTICS STAT sends: JSON-ready."""
        provs = self.stack.status()[:PROVIDERS_MOST]
        for p in provs:
            p["name"], p["last_error"] = sane(p["name"], 40), sane(p["last_error"], 120)
        st = {"time": self.clock(), "providers": provs, "taken": self.taken, "core_dropped": self.core_dropped,
              "problems": [[sane(f, 60), sane(w, 120)] for f, w in self.problems[:PROBLEMS_MOST]],
              "intake": self.intake.stats() if self.intake else {"on": False},
              "cleared_at": self.cleared_at}
        return st

    async def report(self, core):
        """ANALYTICS STAT: the status, with the built-in provider's digest of the period the core asked for."""
        now = self.clock()
        if self.builtin is not None and self.want and (self.digest is None or now - self.digest_at >= DIGEST_SECS
                                                       or abs(self.digest["since"] - self.since) > 60):
            self.digest = await asyncio.to_thread(self.builtin.digest, self.since, now)
            self.digest_at = now
        st = self.status()
        if self.builtin is not None:
            n, oldest = await asyncio.to_thread(self.builtin.count)
            st["built_in"] = {"events": n, "oldest": oldest, "keep_days": self.builtin.keep_days}
            st["digest"] = self.digest
        body = json.dumps(st, separators=(",", ":")).encode("ascii")
        if len(body) > A.STATUS_BYTES:
            st.pop("digest", None)
            body = json.dumps(st, separators=(",", ":")).encode("ascii")
        _, final = await core.batch(["ANALYTICS", "STAT"], body)
        self.stat_at = now
        parts = split_line(final)
        if parts[0] == "OK" and len(parts) > 1 and parts[1].isdigit():
            self.since = float(parts[1])
            self.want = parts[2:3] == ["1"]


# ---- the intake: events posted over HTTP -----------------------------------------------------------------------

REASONS = {200: "OK", 400: "Bad Request", 401: "Unauthorized", 404: "Not Found", 405: "Method Not Allowed",
           411: "Length Required", 413: "Payload Too Large", 429: "Too Many Requests", 431: "Request Header Fields Too Large",
           503: "Service Unavailable"}


class Intake:
    """POST /events with the header X-Analytics-Key. Refuses anything that is not a well-formed batch, a wrong key,
    and an address that posts too often or sends wrong keys too often."""

    def __init__(self, stack, key, clock=time.time, rate=HTTP_RATE, fails=HTTP_FAILS):
        self.stack, self.key, self.clock, self.rate, self.fail_limit = stack, key.encode("utf-8"), clock, rate, fails
        self.posts, self.fails = {}, {}
        self.open = 0
        self.accepted = self.refused = 0

    def stats(self):
        return {"on": True, "accepted": self.accepted, "refused": self.refused}

    @staticmethod
    def count(table, addr, secs, now, add=False):
        """The times within secs that addr is in table; adds now when add is set."""
        if len(table) > 10000:
            for k in [k for k, v in table.items() if not v or now - v[-1] > 3600]:
                del table[k]
        q = table.setdefault(addr, deque())
        while q and now - q[0] >= secs:
            q.popleft()
        if add:
            q.append(now)
        return len(q)

    def check(self, addr, method, path, headers):
        """The refusal as (status, error) or None, for a request's head."""
        now = self.clock()
        if self.count(self.fails, addr, self.fail_limit[1], now) >= self.fail_limit[0]:
            return 429, "too many wrong keys from this address. Try again later."
        if path != "/events":
            return 404, "the intake is at /events"
        if method != "POST":
            return 405, "events are posted with POST"
        if not hmac.compare_digest(headers.get("x-analytics-key", "").encode("utf-8", "replace"), self.key):
            self.count(self.fails, addr, self.fail_limit[1], now, add=True)
            return 401, "the X-Analytics-Key header is missing or wrong"
        if self.count(self.posts, addr, self.rate[1], now) >= self.rate[0]:
            return 429, "too many posts from this address. Try again in a minute."
        self.count(self.posts, addr, self.rate[1], now, add=True)
        return None

    def parse(self, body):
        """A post's body -> the events (dicts, cleaned), or ValueError saying what is wrong."""
        try:
            doc = json.loads(body.decode("utf-8"))
        except (ValueError, RecursionError):
            raise ValueError("the body is not JSON")
        if not isinstance(doc, dict) or set(doc) != {"events"} or not isinstance(doc["events"], list):
            raise ValueError('the body is {"events": [...]}')
        if not 1 <= len(doc["events"]) <= A.BATCH_EVENTS:
            raise ValueError("a post holds 1 to %d events" % A.BATCH_EVENTS)
        now, out = self.clock(), []
        for i, raw in enumerate(doc["events"]):
            try:
                out.append(A.clean_event(raw, now))
            except ValueError as e:
                raise ValueError("events[%d]: %s" % (i, e))
        return out

    async def respond(self, writer, status, doc):
        body = json.dumps(doc).encode("ascii")
        extra = "Retry-After: 60\r\n" if status == 429 else ""
        writer.write(("HTTP/1.1 %d %s\r\nContent-Type: application/json\r\nContent-Length: %d\r\n%s"
                      "Connection: close\r\n\r\n" % (status, REASONS.get(status, "Error"), len(body), extra)
                      ).encode("ascii") + body)
        await writer.drain()

    async def handle(self, reader, writer):
        if self.open >= HTTP_CONNS:
            writer.transport.abort()
            return
        self.open += 1
        try:
            peer = writer.get_extra_info("peername")
            addr = peer[0] if peer else "?"
            await self.serve(reader, writer, addr)
        except (ConnectionError, OSError, asyncio.TimeoutError, asyncio.IncompleteReadError):
            pass
        finally:
            self.open -= 1
            try:
                writer.close()
            except Exception:
                pass

    async def serve(self, reader, writer, addr):
        try:
            raw = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 10)
        except asyncio.LimitOverrunError:
            self.refused += 1
            return await self.respond(writer, 431, {"ok": False, "error": "the request head is too long"})
        lines = raw.decode("latin-1")[:-4].split("\r\n")
        parts = lines[0].split()
        headers = {}
        for line in lines[1:]:
            k, _, v = line.partition(":")
            if v:
                headers[k.strip().lower()] = v.strip()
        if len(parts) != 3 or not parts[2].startswith("HTTP/1."):
            self.refused += 1
            return await self.respond(writer, 400, {"ok": False, "error": "that is not an HTTP request"})
        why = self.check(addr, parts[0], parts[1].split("?")[0], headers)
        if why:
            self.refused += 1
            return await self.respond(writer, why[0], {"ok": False, "error": why[1]})
        if "transfer-encoding" in headers:
            self.refused += 1
            return await self.respond(writer, 400, {"ok": False, "error": "send a Content-Length, not chunks"})
        length = headers.get("content-length", "")
        if not length.isdigit():
            self.refused += 1
            return await self.respond(writer, 411, {"ok": False, "error": "a Content-Length is needed"})
        if int(length) > HTTP_BODY:
            self.refused += 1
            return await self.respond(writer, 413, {"ok": False, "error": "a post is at most %d bytes" % HTTP_BODY})
        body = await asyncio.wait_for(reader.readexactly(int(length)), 10)
        try:
            events = self.parse(body)
        except ValueError as e:
            self.refused += 1
            return await self.respond(writer, 400, {"ok": False, "error": str(e)})
        for e in events:
            self.stack.emit(providers.Event.from_dict(e))
        self.accepted += len(events)
        await self.respond(writer, 200, {"ok": True, "accepted": len(events)})


# ---- the process ----------------------------------------------------------------------------------------------

def build(data, custom, keep_days, log=None):
    """The providers of this process: the built-in one, then the operator's -> (stack, built-in, problems)."""
    os.makedirs(data, mode=0o700, exist_ok=True)
    os.environ["PARLOR_ANALYTICS_DATA"] = data      # where a custom provider may write (docs/analytics.md)
    builtin = providers.BuiltIn(os.path.join(data, "analytics.db"), keep_days)
    extra, problems = providers.load_custom(custom, log)
    return providers.Stack([builtin] + extra, log=log), builtin, problems


async def serve(args):
    stack, builtin, problems = build(args.data, args.custom, args.keep_days)
    stack.start()
    key = os.environ.get("PARLOR_ANALYTICS_INTAKE_KEY", "")
    intake, server = None, None
    if args.intake and not key:
        print("analytics: analytics.intake is set but analytics.intake_key is not, so the intake is off", flush=True)
    elif args.intake:
        host, _, port = args.intake.rpartition(":")
        intake = Intake(stack, key)
        server = await asyncio.start_server(intake.handle, host.strip("[]"), int(port), limit=8192)
    link = Link(args.core_host, args.core_port, args.key, stack, builtin, problems, intake)
    task = asyncio.ensure_future(link.run())
    names = ", ".join(r.name for r in stack.runners)
    print("analytics extension: providers %s; intake %s; core %s:%d" % (
        names, args.intake if intake else "off", args.core_host, args.core_port), flush=True)
    stop = asyncio.Event()
    try:
        asyncio.get_running_loop().add_signal_handler(signal.SIGTERM, stop.set)
    except (NotImplementedError, RuntimeError):
        pass
    try:
        await stop.wait()
    finally:
        task.cancel()
        if server:
            server.close()
        await asyncio.to_thread(stack.stop)


def parse_args(argv=None):
    ap = argparse.ArgumentParser(prog="adapters.analytics")
    ap.add_argument("--core", default="127.0.0.1:6590", help="the core's frontend channel")
    ap.add_argument("--key", default=None, help="this extension's key file (python -m parlord.frontends)")
    ap.add_argument("--data", default=os.environ.get("PARLOR_ANALYTICS_DATA", "/data/analytics"),
                    help="the directory of the built-in provider's database")
    ap.add_argument("--custom", default=os.environ.get("PARLOR_CUSTOM_DIR", "/custom"),
                    help="the directory of the operator's own providers (PARLOR_CUSTOM_DIR)")
    ap.add_argument("--keep-days", type=int, default=int(os.environ.get("PARLOR_ANALYTICS_KEEP_DAYS") or A.KEEP_DEFAULT),
                    help="analytics.keep_days: how many days the built-in provider keeps events (1 to 90)")
    ap.add_argument("--intake", default=os.environ.get("PARLOR_ANALYTICS_INTAKE", ""),
                    help="analytics.intake: host:port to listen on for events posted over HTTP (default: off)")
    a_ = ap.parse_args(argv)
    if a_.key:
        CoreClient.key_file = a_.key
    if not 1 <= a_.keep_days <= A.KEEP_MOST:
        ap.error("--keep-days is from 1 to %d" % A.KEEP_MOST)
    if a_.intake:
        A.check_intake(a_.intake)
    a_.core_host, _, p = a_.core.rpartition(":")
    a_.core_port = int(p)
    return a_


if __name__ == "__main__":
    from adapters import analytics as _analytics    # run the importable module
    try:
        asyncio.run(_analytics.serve(_analytics.parse_args()))
    except KeyboardInterrupt:
        pass
