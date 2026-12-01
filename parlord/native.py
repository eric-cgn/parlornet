"""Lines on the public native port (6501), docs/protocol.md, Connecting.

The client speaks first. Its first line is the protocol's name and version,
PARLORNET/1, in any case, and the byte or two after the 1 set the connection's
line ending, which the server then uses for every line it sends and expects on
every line it reads:

    CR, then LF within 250 ms           CR LF
    CR, then nothing within 250 ms      CR
    LF, then CR within 250 ms           LF CR
    LF, then nothing within 250 ms      LF

(250 ms: ENDING_SECS, core.Limits.ending_secs.) Up to 10 bytes of anything may come before
PARLORNET/1 and are ignored. When the bytes cannot become the opening, the
start fails with BadOpening: ERROR VERSION for PARLORNET/ with another version,
ERROR PROTOCOL for anything else (more than 10 bytes before it, or a byte after
the 1 that is not CR or LF), and so does an opening that has not come within
20 seconds (OPENING_SECS); opening_error() makes the line, with where the
protocol is documented, and the connection is closed. After the start a line ends only with the
connection's ending; a CR or LF used any other way ends a line that is refused
(ERROR NEWLINE) and not run. The extension channel does not use this: it keeps
CR LF lines and the server's greeting first. The GameMaster extension's
tunnel (adapters/gamemaster.py) starts the same way.

A dial-in gateway listed in the setting dialin.gateways may put a PROXY protocol version 2 header before the
opening (docs/protocol.md, Dial-in gateways). Lines.proxy() reads it when the first bytes are its signature
and returns it as a Proxy. From any other address, and when it is not well formed, it is BadOpening(*WRONG).
It comes within the same 20 seconds as the opening. The dial-in extension (adapters/dialin.py) reads a
gateway's calls with the same Lines: proxy() for the header, then opening_within() for its window. The first
CR or LF in the window decides, and the line before it goes native when it is the opening by the rules start()
uses.

A client may ask for paged replies with PAGE bytes (docs/protocol.md, Paged replies). page() splits a reply's
lines into the part sent now and the rest, which waits for the client's MORE. Only the public port pages. The
extension channel refuses PAGE.
"""
import asyncio
import ipaddress

CR, LF = 13, 10
NAMES = {b"\r\n": "CR LF", b"\r": "CR", b"\n": "LF", b"\n\r": "LF CR"}
NAME = b"PARLORNET/"      # the opening is NAME and VERSION, then the line ending
VERSION = b"1"
JUNK = 10                 # bytes of anything allowed before the opening
WRONG = ("PROTOCOL", "wrong protocol")
WRONG_VERSION = ("VERSION", "wrong version")
OPENING_SECS = 20.0       # from connecting to the opening
ENDING_SECS = 0.25        # after the first CR (LF), for the LF (CR) of a two-byte ending
PAGE = "docs/protocol.html"     # the protocol's reference on the docs site (site.docs_url)
MAXLINE = 127                 # characters in a line, without its ending (wire.MAXLINE)
# Paged replies (PAGE): any number of bytes from 1 to the largest 16-bit number is valid, and 0 turns paging off.
# A part holds at least one whole line, so a client that names a very small page still makes progress.
PAG_MAX = 65535
MORE = "MORE"             # the line that ends a part with more to come, and the request for the next part
FINALS = ("OK", "ERROR", "ASK", "MORE")


def is_final(line):
    """Whether a line ends a part of a reply: it starts with OK, ERROR, ASK or MORE as a whole field. No data
    line starts with one of them."""
    return line.split("\t", 1)[0] in FINALS


def page(lines, most, eol):
    """A reply's lines (str, the final line last) -> (the lines to send now, the rest or None). A reply may hold
    a MORE n line between its parts (a list cut by rows): the first part ends at the first line that is OK, ERROR,
    ASK or MORE, and the lines after it wait. most: the bytes a part may hold (PAGE), 0 for no limit. Each line
    counts with its ending eol. A part that fits is sent whole. Otherwise it is as many whole lines as fit with
    the MORE line after them, which counts too, and the rest waits for the client's MORE, when page() is given it
    again."""
    size = lambda l: len(l) + len(eol)      # noqa: E731  (the server's lines are ASCII: one byte a character)
    end = next((i for i, l in enumerate(lines) if is_final(l)), len(lines) - 1)
    part, later = list(lines[:end + 1]), list(lines[end + 1:])
    if most and len(part) > 1 and sum(map(size, part)) > most:
        room, used, n = most - size(MORE), 0, 0
        while n < len(part) - 1 and used + size(part[n]) <= room:
            used += size(part[n])
            n += 1
        n = max(n, 1)       # a part always takes a line
        if n >= len(part):  # the final line alone: nothing is left to wait for
            return part, later or None
        return part[:n] + [MORE], part[n:] + later
    return part, later or None


def opening_error(code, text, docs_url=""):
    """The ERROR line for a start that failed, ending CR LF (no ending is set yet): ERROR, the code and the text,
    with "; see" the protocol's page on the docs site added to the text when docs_url (site.docs_url, ending /)
    is given and the line still fits the line limit."""
    line = "ERROR\t%s\t%s" % (code, text)
    see = "; see " + docs_url + PAGE
    if docs_url and len(line) + len(see) <= MAXLINE:
        line += see
    return line.encode("ascii", "replace") + b"\r\n"


class BadOpening(Exception):
    """The client's first bytes cannot become the opening: code and text of the ERROR line."""

    def __init__(self, code, text):
        super().__init__(code, text)
        self.code, self.text = code, text


class TooLong(Exception):
    """A line longer than the protocol allows."""


# The PROXY protocol, version 2 (the HAProxy project's proxy-protocol.txt): a 12-byte signature, a byte with the
# version (2) and the command (LOCAL 0, PROXY 1), a byte with the address family and transport, the length of
# the rest (16 bits, big-endian), the addresses, and then TLVs (type, 16-bit length, value).
PROXY_SIG = b"\r\n\r\n\x00\r\nQUIT\n"
PROXY_MOST = 512            # the longest header taken (the length after the first 16 bytes); a call's TLVs are short
PROXY_ADDRS = {0x00: 0, 0x11: 12, 0x21: 36, 0x31: 216}      # unspecified, TCP over IPv4, over IPv6, a Unix stream
# The TLVs a dial-in gateway sends, by type: what the call is. TLV_PRIOR is 32 bits, big-endian: the seconds the
# call had been up before the gateway connected. Other types are allowed and passed over.
TLV_CALL = {0xE0: "caller", 0xE1: "dialed", 0xE2: "modulation", 0xE3: "rate"}
TLV_PRIOR = 0xE4
TLV_TOKEN = 0xE5            # the token of a dial-in check (SOURCE kind=dialin), from the dial-in extension
TLV_TEXT = 64               # the most of a call's text TLV that is kept


class Proxy:
    """A PROXY v2 header: local (the gateway's own connection, a health check say, rather than a call it
    carries), src (the source address it names, or None for an unspecified or Unix one), call ({name: text}
    from TLV_CALL, printable ASCII) and prior (TLV_PRIOR's seconds, 0 when it is not there). raw is the whole
    header as it came, which Lines.proxy() sets. The dial-in extension passes it on to the core."""

    def __init__(self, local, src, call, prior, token=""):
        self.local, self.src, self.call, self.prior, self.token = local, src, call, prior, token
        self.raw = b""


def parse_proxy(data):
    """The bytes after the 12-byte signature: version and command, family, length, addresses and TLVs, all of
    them -> Proxy. BadOpening(*WRONG) when they are not exactly one well-formed header."""
    if len(data) < 4 or data[0] >> 4 != 2 or data[0] & 15 not in (0, 1) or data[1] not in PROXY_ADDRS:
        raise BadOpening(*WRONG)
    size = int.from_bytes(data[2:4], "big")
    body = data[4:]
    need = PROXY_ADDRS[data[1]]
    if len(body) != size or size < need:
        raise BadOpening(*WRONG)
    src = None
    if data[1] == 0x11:
        src = str(ipaddress.IPv4Address(body[:4]))
    elif data[1] == 0x21:
        src = str(ipaddress.IPv6Address(body[:16]))
    call, prior, token, i = {}, 0, "", need
    while i < size:
        if i + 3 > size:
            raise BadOpening(*WRONG)
        kind, n = body[i], int.from_bytes(body[i + 1:i + 3], "big")
        value = body[i + 3:i + 3 + n]
        if len(value) != n:
            raise BadOpening(*WRONG)
        if kind == TLV_PRIOR:
            if n != 4:
                raise BadOpening(*WRONG)
            prior = int.from_bytes(value, "big")
        elif kind == TLV_TOKEN:
            token = "".join(chr(b) for b in value[:32] if 32 <= b < 127)
        elif kind in TLV_CALL:
            call[TLV_CALL[kind]] = "".join(chr(b) for b in value[:TLV_TEXT] if 32 <= b < 127)
        i += 3 + n
    return Proxy(data[0] & 15 == 0, src, call, prior, token)


class Lines:
    def __init__(self, reader, maxline=MAXLINE):
        self.r = reader
        self.maxline = maxline
        self.buf = bytearray()
        self.eol = None

    async def _more(self, timeout):
        """Read what has come into buf; False at end of input. TimeoutError past timeout."""
        if timeout is not None and timeout <= 0:
            raise asyncio.TimeoutError
        data = await asyncio.wait_for(self.r.read(1024), timeout)
        if not data:
            return False
        self.buf += data
        return True

    def _opening(self):
        """Where the line ending starts in buf, once the opening up to it has come (None while more is
        needed). Raises BadOpening when the bytes so far cannot become the opening."""
        buf = bytes(self.buf).upper()
        for p in range(min(JUNK, len(buf)) + 1):
            head = buf[p:p + len(NAME)]
            if not NAME.startswith(head):
                continue
            if len(head) < len(NAME):
                return None                         # it can still become the opening
            i = j = p + len(NAME)
            while j < len(buf) and buf[j] in b"0123456789":
                j += 1
            if not VERSION.startswith(buf[i:j]):
                raise BadOpening(*WRONG_VERSION)
            if j == len(buf):
                return None
            if buf[i:j] == VERSION and buf[j] in (CR, LF):
                return j
            raise BadOpening(*WRONG)
        raise BadOpening(*WRONG)                    # more than JUNK bytes, and none of them start it

    async def proxy(self, secs, trusted, redeem=None):
        """A PROXY v2 header at the very start, read whole within secs -> Proxy; None when the first bytes are
        not its signature (they stay for the opening, and a client that closes while they could still become
        it gets None too). trusted: the connection comes from a listed gateway. redeem(proxy): for a connection
        that does not, whether the header carries the token of a dial-in check (Server.redeem_dial_token).
        BadOpening(*WRONG) for the signature from an address that is not trusted and has no token, and for a
        header that is too long, cut short or not well formed; TimeoutError when it has not all come in time."""
        loop = asyncio.get_running_loop()
        deadline = loop.time() + secs
        while True:
            n = min(len(self.buf), len(PROXY_SIG))
            if self.buf[:n] != PROXY_SIG[:n]:
                return None
            if n == len(PROXY_SIG) and not trusted and redeem is None:
                raise BadOpening(*WRONG)
            if len(self.buf) >= len(PROXY_SIG) + 4:
                size = int.from_bytes(self.buf[14:16], "big")
                if size > PROXY_MOST:
                    raise BadOpening(*WRONG)
                if len(self.buf) >= 16 + size:
                    break
            if not await self._more(deadline - loop.time()):
                if n == len(PROXY_SIG):
                    raise BadOpening(*WRONG)
                return None
        size = 16 + int.from_bytes(self.buf[14:16], "big")
        raw = bytes(self.buf[:size])
        del self.buf[:size]
        p = parse_proxy(raw[12:])
        if not trusted and not (redeem is not None and redeem(p)):
            raise BadOpening(*WRONG)
        p.raw = raw
        return p

    async def opening_within(self, secs):
        """The dial-in extension's window: wait up to secs for the first CR or LF, which decides. When the line
        before it is the opening, PARLORNET/1 by the rules start() uses with at most JUNK bytes of anything
        before it, -> True, and the bytes stay in buf for start(). When it is any other line, an empty one
        included, -> False, and the line is taken out of buf with its ending left first in buf. When secs
        run out first -> False with buf empty. When the client closes first -> None. A CR or LF with its 8th
        bit set, from a terminal set to 7 bits and parity, ends a line too. Until a CR or LF comes, bytes that
        can never become the opening are dropped as they come."""
        loop = asyncio.get_running_loop()
        deadline = loop.time() + secs
        hopeless = False
        while True:
            end = next((k for k, b in enumerate(self.buf) if (b & 0x7F) in (CR, LF)), -1)     # parity too
            if end >= 0:
                try:
                    if not hopeless and self._opening() == end:
                        return True
                except BadOpening:
                    pass
                del self.buf[:end]
                return False
            if not hopeless:
                try:
                    self._opening()
                except BadOpening:
                    hopeless = True
            if hopeless:
                self.buf.clear()
            try:
                if not await self._more(deadline - loop.time()):
                    return None
            except asyncio.TimeoutError:
                self.buf.clear()
                return False

    async def start(self, secs, pair_secs):
        """Wait up to secs for the client's opening (PARLORNET/1 and the first byte of its ending) and
        set the ending from it (and the byte after it, within pair_secs). Returns the ending, or None
        if the client closed first. Raises TimeoutError when the opening did not come in time and
        BadOpening when the bytes cannot become it. Bytes after the ending are the next line."""
        loop = asyncio.get_running_loop()
        deadline = loop.time() + secs
        while True:
            at = self._opening()
            if at is not None:
                break
            if not await self._more(deadline - loop.time()):
                return None
        first = self.buf[at]
        del self.buf[:at + 1]
        second = LF if first == CR else CR
        if not self.buf:
            try:
                await self._more(pair_secs)
            except asyncio.TimeoutError:
                pass
        if self.buf[:1] == bytes([second]):
            del self.buf[0]
            self.eol = bytes([first, second])
        else:
            self.eol = bytes([first])
        return self.eol

    async def line(self, timeout):
        """The next line as (bytes, good): good is False when it ended with a CR or LF that is not the
        connection's ending (the line is refused, not run). None at end of input (a last line without
        its ending is returned as a good line, as a stream reader's readline would). TimeoutError when
        no whole line came within timeout; TooLong when the line passes the length limit."""
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        eol = self.eol
        while True:
            i = next((k for k, b in enumerate(self.buf) if b in (CR, LF)), -1)
            if i > self.maxline or (i < 0 and len(self.buf) > self.maxline):
                raise TooLong
            if i >= 0:
                if self.buf[i] != eol[0]:
                    good, used = False, 1           # the other byte: not this connection's ending
                elif len(eol) == 1:
                    good, used = True, 1
                elif i + 1 < len(self.buf):
                    good = self.buf[i + 1] == eol[1]
                    used = 2 if good else 1
                else:
                    good = None                     # the first byte of a two-byte ending: wait for the second
                if good is not None:
                    text = bytes(self.buf[:i])
                    del self.buf[:i + used]
                    return text, good
            if not await self._more(deadline - loop.time()):
                if self.buf:
                    text = bytes(self.buf)
                    self.buf.clear()
                    return text, not any(b in (CR, LF) for b in text)
                return None
