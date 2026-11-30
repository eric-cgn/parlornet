"""The dial-in extension takes modem calls from dial-in gateways, for ParlorNet's own clients and terminals.

A dial-in gateway answers calls from modems and carries each call here as a TCP connection, on port 6521
(docs/protocol.md, Dial-in gateways). It may start the connection with a PROXY protocol header, version 2,
that says what the call is. The extension reads the header with the core's own code (parlord/native.py) and
believes it only from the addresses in the setting dialin.gateways. The core holds that setting, so the
extension asks the core as soon as a header has come, with SOURCE address kind=dialin gateway=G on its
connection to the core. The core answers OK token when G is listed and ERROR GATEWAY when it is not. A header
from any other address, or one that is not well formed, goes to the core's public port at once as a native
call would (below), and the core refuses it with ERROR PROTOCOL and closes the line, as it does on the native
port.

Then the extension waits. For WINDOW_SECS (15 seconds) from the connection it sends nothing and echoes
nothing. The window is long enough for a caller who sets up the line by hand. A ParlorNet client sends
PARLORNET/1 and its line ending as soon as the modems connect. The first CR or LF decides where the call goes.
When the line before it is PARLORNET/1, with at most 10 bytes of anything before it as on the native port, the
call goes to the native protocol at once. Any other line goes to telnet at once, and so does an empty one, so
a caller who presses Enter sees the title page right away. When no CR or LF comes within the window, the call
goes to telnet when the window ends. Once the call has gone one way, it never goes back. The bytes of the line
that decided are dropped, and so are the bytes of a window that ran out. They are line noise while the modems
settle, or keys typed before anything was shown. Every byte after the line that decided reaches telnet.

For a call to the native protocol, the extension connects to the core's public port and writes a PROXY header
of its own. The header names the caller's address as its source, carries the call's text, adds the seconds of
the window to the seconds the call had been up, and holds the token of the check as the TLV 0xE5. Then it
passes on every byte the caller sent and relays both ways until either side closes. The core takes the header
because of the token, which works once, and reads the opening as it would if the gateway had connected to the
public port itself, so a call is in the dial-in class with its limits. The core sees the extension's address on
that connection, and the operator lists the gateways only.

For a call to telnet, the extension tells the core what the call is (SOURCE address kind=dialin gateway=G
up=secs, then SOURCE lines with the call's text) on the connection it then gives the telnet extension's session
(adapters/telnet.py), so that connection is in the dial-in class. The session runs on the caller's line in
plain mode. A modem line speaks no telnet, so none
of the session's telnet commands go out (PlainWriter) and nobody asks for a terminal type. Every byte the
caller sends is a key, with its 8th bit cleared for a terminal set to 7 bits and parity. The extension echoes
what the caller types, as a terminal program on a modem expects. Like telnet with a terminal that names no
type, it draws for 80 columns and starts with the title page. The plain menu's header shows the time left,
from TIME, as on telnet.

On a telnet call the extension asks the core for TIME every WATCH_SECS, between the session's own requests. On
the extension channel the notices at 5 minutes and at 1 minute come with TIME's reply, and the extension shows
them on the caller's screen. When the core ends the call with ERROR LIMIT, the extension shows why and hangs up.

The extension logs nothing about a call. The PROXY header's caller ID and the number dialed go to the core,
which keeps them in memory only.

    python3 -m adapters.dialin --core 127.0.0.1:6590 --key dialin.key --port 6521 --native 127.0.0.1:6501
"""
import argparse
import asyncio
import ipaddress
import struct
import sys

from parlord import native

from . import telnet as T
from .common import CoreClient, CoreError, clean, keepalive, peer_addr, split_line

PORT = 6521
WINDOW_SECS = 15.0      # from the connection: nothing is sent or echoed until the first CR or LF decides
WATCH_SECS = 2.0        # a telnet call's TIM, for the time allowance's notices and its end
MAX_CALLS = 60          # calls at once
MAXLINE = 80            # the protocol's longest line, its ending included
LINE_CHARS = MAXLINE - 2    # ... and its characters
NATIVE_PORT = 6501      # the core's public port
FIELDS = ("caller", "dialed", "modulation", "rate")     # the call's text that SOURCE passes on (native.TLV_CALL)
NO_CORE = b"The game server isn't answering. Try again soon.\r\n"
BUSY = b"Every line is busy. Try again soon.\r\n"
GONE = "The game server has closed the connection. Try again soon."
LINE_GONE = (EOFError, ConnectionError, asyncio.TimeoutError, CoreError, OSError)


def log(text):
    print("dialin: %s" % text, file=sys.stderr, flush=True)


def limit_words(final):
    """ERROR LIMIT's line -> the sentence a caller is shown: "This call has had its 75 minutes." """
    reason = " ".join(split_line(final)[2:]).strip()
    if reason.startswith("closing:"):
        reason = reason[len("closing:"):].strip()
    reason = reason or "the time allowed has run out"
    return reason[:1].upper() + reason[1:].rstrip(".") + "."


class CallIO(T.TelnetIO):
    """Telnet's keys and screens on a modem line, which speaks no telnet: what the session writes goes out
    without telnet commands (PlainWriter), and every byte that comes in is a key, its 8th bit cleared. The
    server echoes what is typed (server_echo), since a terminal program on a modem leaves that to the far
    end."""

    def __init__(self, reader, writer):
        super().__init__(reader, T.PlainWriter(writer))
        self.server_echo = True

    def _feed(self, data):
        for b in data:
            self._byte(b & 0x7F)


class CallCore(CoreClient):
    """A call's connection to the core. Its requests go one at a time, so the watch can ask TIM between the
    telnet session's own. on_notes(lines) gets the INFO lines of every TIME reply, which on the extension
    channel are the time allowance's notices. on_end(final) is called once the core ends the call, with
    ERROR LIMIT's line, or with None when the connection is lost."""

    def __init__(self, reader, writer):
        super().__init__(reader, writer)
        self.lock = asyncio.Lock()
        self.on_notes = self.on_end = None
        self.closed = False

    async def _req(self, *fields, body=b""):
        if not all(clean(str(f)) for f in fields):
            return await super()._req(*fields)      # refused before anything is sent
        async with self.lock:
            try:
                data, final = await super()._req(*fields, body=body)
            except LINE_GONE:
                if not self.closed and self.on_end is not None:
                    self.on_end(None)
                raise
        if fields == ("TIME",) and self.on_notes is not None:
            notes = [(split_line(l) + [""])[1] for l in data if split_line(l)[0] == "INFO"]
            if notes:
                self.on_notes(notes)
        if split_line(final)[:2] == ["ERROR", "LIMIT"] and self.on_end is not None:
            self.on_end(final)
        return data, final

    def close(self):
        self.closed = True
        super().close()


async def pump(src, dst):
    """Copy what comes from src to dst until src ends or either side fails."""
    try:
        while True:
            data = await src.read(4096)
            if not data:
                return
            dst.write(data)
            await dst.drain()
    except (ConnectionError, OSError):
        pass


def proxy_header(src, call, prior, token):
    """A PROXY protocol header, version 2, for a call that the core takes at the public port: the caller's address
    (src) as its source, the call's text (call, a dict with caller, dialed, modulation and rate), the seconds the
    call had been up (prior) and the token of the core's check, as the TLVs of docs/protocol.md, Dial-in
    gateways."""
    ip = ipaddress.ip_address(src)
    family = 0x11 if ip.version == 4 else 0x21
    zero = bytes(ip.max_prefixlen // 8)
    body = ip.packed + zero + struct.pack(">HH", 0, 0)      # the call's source and a destination that nobody reads
    codes = {name: code for code, name in native.TLV_CALL.items()}
    for field in FIELDS:
        value = call.get(field, "").encode("ascii", "replace")[:native.TLV_TEXT]
        if value:
            body += bytes([codes[field]]) + struct.pack(">H", len(value)) + value
    body += bytes([native.TLV_PRIOR]) + struct.pack(">HI", 4, max(0, min(prior, 0xFFFFFFFF)))
    body += bytes([native.TLV_TOKEN]) + struct.pack(">H", len(token)) + token.encode("ascii")
    return native.PROXY_SIG + bytes([0x21, family]) + struct.pack(">H", len(body)) + body


class Call:
    """One connection from a gateway, from the first byte to the hang-up."""

    def __init__(self, args, reader, writer, window=WINDOW_SECS):
        self.args, self.r, self.w, self.window = args, reader, writer, window
        self.peer = peer_addr(writer)
        self.core = None
        self.io = None
        self.ended = False

    async def run(self):
        loop = asyncio.get_running_loop()
        began = loop.time()
        until = began + self.window
        lines = native.Lines(self.r, MAXLINE)
        head = None
        try:
            head = await lines.proxy(self.window, True)
        except asyncio.TimeoutError:
            pass                # the start of the signature and no more: line noise, not a header
        except native.BadOpening:
            return await self.relay(None, lines, "", 0)     # not well formed: the core refuses it as on 6501
        token = ""
        if head is not None:
            if not await self.connect():
                return
            token = await self.check(head)
            if token is None:
                return await self.relay(None, lines, "", 0, raw=head.raw)  # not from a listed gateway: refused the same way
        came = await lines.opening_within(max(0.0, until - loop.time()))
        if came is None:
            return              # the caller hung up
        if came:
            await self.relay(head, lines, token, loop.time() - began)
        else:
            await self.telnet(head, lines, loop.time() - began)

    async def connect(self):
        if self.core is None:
            try:
                self.core = await CallCore.connect(self.args.core_host, self.args.core_port)
            except (OSError, asyncio.TimeoutError, CoreError) as e:
                log("the core is not answering (%s)" % (e or type(e).__name__))
                self.w.write(NO_CORE)
                return False
        return True

    def address(self, head):
        """The address the core's per-address limits count for this call: the caller's when the header names one,
        else the gateway's."""
        return head.src if head is not None and head.src else self.peer

    async def check(self, head):
        """SOURCE address kind=dialin gateway=G: whether the address this connection came from is a listed gateway.
        -> the core's token for a header to the public port, or None when it is not listed."""
        _, final = await self.core.req("SOURCE", self.address(head), "kind=dialin", "gateway=" + self.peer)
        f = split_line(final)
        return f[1] if f[0] == "OK" and len(f) > 1 else None

    async def relay(self, head, lines, token, secs, raw=b""):
        """The call goes to the core's public port, which the extension reaches with a header of its own, and the
        extension relays it. head: the gateway's header (None for no header, or for one that is refused);
        raw: a header that the core is to refuse, passed as it came."""
        if self.core is not None:
            self.core.close()           # the check is done, and the token is in the core's hands
            self.core = None
        call = head is not None and not head.local
        mine = proxy_header(self.address(head), head.call, head.prior + int(secs), token) if call else raw
        try:
            r, w = await asyncio.wait_for(asyncio.open_connection(self.args.native_host, self.args.native_port), 10)
        except (OSError, asyncio.TimeoutError) as e:
            log("the core's public port is not answering (%s)" % (e or type(e).__name__))
            self.w.write(NO_CORE)
            return
        w.write(mine + bytes(lines.buf))
        up = asyncio.ensure_future(pump(self.r, w))
        down = asyncio.ensure_future(pump(r, self.w))
        try:
            await asyncio.wait((up, down), return_when=asyncio.FIRST_COMPLETED)
        finally:
            for t in (up, down):
                t.cancel()
            await asyncio.gather(up, down, return_exceptions=True)
            w.close()

    async def telnet(self, head, lines, secs):
        """The telnet session on the caller's line, with the call said to the core first."""
        if not await self.connect():
            return
        call = head is not None and not head.local
        core = self.core
        self.io = CallIO(self.r, self.w)
        if lines.buf:
            # the ending of the line that decided comes first: the LF of its CR LF is part of the same Enter
            self.io.cr = (lines.buf[0] & 0x7F) == native.CR
            self.io._feed(bytes(lines.buf[1:]))
        core.on_notes, core.on_end = self.show, self.end
        if call:
            # the call has been up since before the gateway connected, and for the window since
            address = self.address(head)
            up = min(head.prior + int(secs), 999999999)
            _, final = await core.req("SOURCE", address, "kind=dialin", "gateway=" + self.peer, "up=%d" % up)
            if final != "OK":
                log("the core did not take a call (%s)" % final.replace("\t", " ")[:40])
                self.w.write(NO_CORE)
                return
            for field in FIELDS:
                if head.call.get(field) and not self.ended:
                    prefix = "\t".join(("SOURCE", address, field + "="))
                    await core.req("SOURCE", address, field + "=" + head.call[field][:max(1, LINE_CHARS - len(prefix))])
            if not self.ended:
                await core._req("TIME")      # a pool used up already ends the call here
            if self.ended:
                return
        else:
            await core.source(self.peer)
        watch = asyncio.ensure_future(self.watch()) if call else None
        try:
            await T.main_session(self.io, self.args, telnet=False, core=core)
        except LINE_GONE:
            pass
        finally:
            if watch is not None:
                watch.cancel()
                await asyncio.gather(watch, return_exceptions=True)

    async def watch(self):
        """TIME every WATCH_SECS while the session runs, for the notices and the end of the call."""
        try:
            while not self.ended:
                await asyncio.sleep(WATCH_SECS)
                await self.core._req("TIME")
        except LINE_GONE:
            pass

    def show(self, notes):
        """The time allowance's notices, each on a line of its own."""
        if not self.ended:
            self.io.write("".join("\n%s\n" % n for n in notes))

    def end(self, final):
        """The core ended the call: why, then the hang-up. The session sees its line close and ends."""
        if self.ended:
            return
        self.ended = True
        self.io.write("\n\n%s\n" % (limit_words(final) if final else GONE))
        self.w.close()

    def close(self):
        if self.core is not None:
            self.core.close()
        try:
            self.w.close()
        except Exception:
            pass


def handler(args):
    """The connection handler for the dial-in port: one Call for each connection, MAX_CALLS at once."""
    calls = [0]

    async def handle(reader, writer):
        if calls[0] >= MAX_CALLS:
            writer.write(BUSY)
            writer.close()
            return
        calls[0] += 1
        keepalive(writer)
        call = Call(args, reader, writer, args.window)
        try:
            await call.run()
        except LINE_GONE:
            pass
        except Exception:
            T.log_error("dial-in call")
        finally:
            calls[0] -= 1
            call.close()
    return handle


async def serve(args):
    server = await asyncio.start_server(handler(args), args.host, args.port)
    print("dialin adapter on %s:%d -> core %s:%d" % (args.host, args.port, args.core_host, args.core_port),
          flush=True)
    async with server:
        await server.serve_forever()


def parse_args(argv=None):
    ap = argparse.ArgumentParser(prog="adapters.dialin")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=PORT)
    ap.add_argument("--core", default="127.0.0.1:6590", help="the core's frontend channel")
    ap.add_argument("--key", default=None, help="this frontend's key file (python -m parlord.frontends)")
    ap.add_argument("--native", default=None,
                    help="the core's public port, where native calls go (the core's host and 6501 by default)")
    ap.add_argument("--window", type=float, default=WINDOW_SECS, help=argparse.SUPPRESS)      # tests
    a = ap.parse_args(argv)
    if a.key:
        CoreClient.key_file = a.key
    a.core_host, _, p = a.core.rpartition(":")
    a.core_port = int(p)
    a.native_host, _, p = (a.native or "%s:%d" % (a.core_host, NATIVE_PORT)).rpartition(":")
    a.native_port = int(p)
    return a


if __name__ == "__main__":
    from adapters import dialin as _dialin     # the importable module, as telnet does
    try:
        asyncio.run(_dialin.serve(_dialin.parse_args()))
    except KeyboardInterrupt:
        pass
