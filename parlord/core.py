"""parlord: the ParlorNet table host.

Implements docs/protocol.md (client protocol) and docs/plugins.md (game
plugins). It knows no game rules: tables run game plugins, which are
subprocesses speaking JSON lines. Every line is fields separated by TAB
(parlord/wire.py). A reply is any number of data lines ending with exactly
one OK, ERROR, ASK or MORE line.
"""
import asyncio
import html
import json
import os
import re
import secrets
import sys
import time
import zlib

from . import (DOCS_URL, PROJECT_URL, alerts, allowance, analytics, bots, commands, events, frontends, inputcheck,
               invitemail, native, phrases, sitetext, wire)
from .wire import TAB, err, ok
from . import auth as auth_module
from .accounts import CAN_KINDS, KEY_LABEL_LEN, STEP_KINDS, Accounts, Player, as_ip, source_key  # noqa: F401  (Player: for code that imports it from here)
from .store import MET_MAX, Store

VERSION = 1
MAXLINE = wire.MAXLINE            # 127 characters in a line, the line ending not counted
TEXTLINE = wire.TEXTLINE          # the width the core wraps text to, so that a line of it shows on an 80-column screen
NAME_RE = re.compile(r"^[A-Za-z0-9_-]{1,12}\Z")
WORD_RE = re.compile(r"^[A-Za-z0-9_-]{1,22}\Z")      # a session id, and a sign-in key
SRC_RE = re.compile(r"^[0-9A-Fa-f:.]{2,45}\Z")       # an IPv4 or IPv6 address (SOURCE)
PREF_KEY_RE = re.compile(r"^[A-Za-z0-9_-]+\Z")   # and at most Limits.pref_key_len
NATIVE_NS = ":native"     # the public port's namespace for PREFS: never an extension's key name (no colon there)
PREF_SHARED = {"play": "web"}  # extensions whose PREFS data is kept under another's name (pref_ns)
# The server extensions that keep a player's name on their own disk, and so are told when an account is deleted
# (docs/protocol.md, Deleted accounts). The analytics extension is told in the reply to ANALYTICS GET. These are
# told in the reply to NOTICES: the key names, with the most names the core holds for each until it asks.
NOTICE_FORGET = ("play",)
FORGET_MOST = 100
SIGNIN_VERBS = ("SIGNIN", "REGISTER", "ANSWER", "SESSION", "SOURCE", "BYE", "STOP", "MORE", "GET", "GAMES",  # before signing in
                "RULES", "SERVICE", "SERVICES", "NOTICES", "IDENTIFY", "TOP", "TIME", "PAGE", "REPORT", "REPORTTEXT",
                "CHATMODE", "ANALYTICS")
# The dial-in extension (adapters/dialin.py): the key name of the one server extension that may say what a call
# is with SOURCE kind=dialin (docs/protocol.md, Dial-in gateways), and the call's text fields that SOURCE takes.
DIALIN_EXTENSION = "dialin"
DIAL_TEXT = ("caller", "dialed", "modulation", "rate")
DIAL_TOKEN_SECS = 60          # how long the token of a dial-in check works
DIAL_TOKENS_MAX = 64          # tokens waiting to be used, at most
# What a client says it is (IDENTIFY; docs/protocol.md, Clients and machines): the program and the machine. The
# names of IDENTIFY's two kinds and of the lines of a TURN record, and the words of the profile (PROFILE).
CLAIM_FIELDS = ("PROGRAM", "MACHINE")
# Notices for players who are not at the table (NOTICES; docs/protocol.md, Notices): the kinds, and the PREFS key in
# an extension's namespace where a player lists the kinds they want from it, with the extension's token.
NOTICE_KINDS = ("turn", "end", "join")
NOTICE_PREF = "notify"
NOTICE_TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]{1,8}\Z")
# A protocol's key (SERVICE): an upper-case letter, then upper-case letters, digits, / and -, at most 12 (HTTP,
# TELNET, PARLORNET/1, IOS, FIBS, OUTLAND). docs/protocol.md, Services; docs/design/protocol-declarations.md.
PROTO_KEY_RE = re.compile(r"^[A-Z][A-Z0-9/-]{0,11}\Z")
PROTO_NAME_LEN = 48       # SERVICE key port name: the name, printable ASCII
PROTO_DESC_LEN = 56       # SERVICE key port name description: the one-line description
PROTO_PER_CONN = 4        # protocols one connection may declare
CAPS_LETTERS = {"t": "text", "s": "secret", "y": "yn", "i": "info", "m": "more"}   # the letters of caps=
SERVICE_DOCS, SERVICE_TERMS, SERVICE_AGREE = "DOCS", "TERMS", "AGREE"   # the keys of the lines SERVICES adds
TERMS_PATH = "terms.htm"  # the terms and privacy page's place on the web site
NATIVE_PROTOCOL = ("PARLORNET/%d" % VERSION, "ParlorNet protocol (PARLORNET/%d)" % VERSION,
                   "ParlorNet's own protocol, for programs written for it")
# Why an invitation ended, the last word of its UNINVITE event (docs/protocol.md, Invitations).
UNINVITE_WHY = ("declined", "withdrawn", "expired", "started", "left")
# The privacy options a player turns on for themselves (PROFILE SET; docs/accounts.md, Privacy options): the name of
# each, in the order PROFILE lists them, and what turning it on does. Off for every player until they turn it on.
PRIVACY_OPTIONS = ("invites.known", "stats.hidden", "appear.offline")
APPEAR_OFFLINE = "appear.offline"     # other players do not see the player as online (docs/accounts.md, Who is online)
# The option for mail about invitations (invitemail.OPTION) is offered too, but only while the server mails
# invitations (invites.mail). Unlike the others it is on until the player turns it off, and PROFILE lists it last.
# The requests that are the player's own activity (docs/accounts.md, Who is online): what a player does.
# Looking (LIST, INVITATIONS, WHO, EVENTS, WATCH, GAMES, RULES, GET, TIME, PREFS GET and LIST) is what frontends also
# do on their own, every few seconds, so it never counts. A frontend reports the commands a player types that
# need no other request with ACTIVITY. Signing in counts as well.
ACTIVE_VERBS = frozenset(("ACTIVITY", "COMMAND", "NEW", "JOIN", "LEAVE", "INVITE", "UNINVITE", "RESIGN", "MOVE",
                          "CHECK", "UNDO", "END", "CHAT", "PASSWORD"))


class Limits:
    max_conns = 120          # public port
    # The extension channel has its own caps, so a flood on the public port cannot shut it out, and
    # each server extension has its own share, so a flood through one (its public port) cannot shut
    # out the others. Every shipped adapter caps its own connections well under the share (each
    # opens a core connection only for a client that has sent a login line, and counts those).
    max_frontend_conns = 1200     # all server extensions together (a file-descriptor bound)
    max_conns_per_frontend = 250  # one server extension (one key name)
    handshakes_per_source = 8     # connections still in the TLS handshake from one address (no name known yet)
    max_handshakes = 64           # ... in all; over either, the oldest of the busiest address is dropped
    # The defaults of the settings in SETTING_LIMITS (Server.limit). A table in memory is at most about 100 KB
    # (its last event_keep events, the game's state and data), so 400 tables, finished ones kept for a
    # day among them, stay near 40 MB.
    online_max = 200         # players signed in at once, bots not counted (ERROR BUSY at sign-in)
    tables_max = 400         # tables on the server, finished ones included (ERROR FULL)
    active_max = 20          # games a player is playing at once (ERROR LIMIT on sitting down)
    waiting_per_type = 2     # open tables of one game type a player waits at (ERROR LIMIT on sitting down)
    open_hours = 24          # an open table with nothing happening at it goes after this long
    turn_max_days = 5        # the longest time per turn a table may set (turn=)
    list_max = 20            # LIST lists at most this many tables at a time besides the asker's own (then MORE n)
    idle_secs = 900          # silent connection
    signin_secs = 300        # a public-port connection not signed in: from connecting or from signing out
    done_keep_secs = 24 * 3600    # finished tables stay listed this long
    turn_default = 24 * 3600      # per-turn time limit unless the creator sets one
    turn_min = 60
    turn_max = 5 * 24 * 3600      # the admin's default time per turn at most (the tables': turn_max_days)
    sweep_secs = 10
    rate_per_sec = 10.0
    rate_burst = 30
    event_keep = 500
    invites_per_free_seat = 2    # open invitations per table: twice its free seats
    invite_secs = 3600       # an invitation not taken up or renewed in this time expires
    presence_idle = 1800     # a player with no activity this long is not online (setting presence.idle)
    plugin_idle_secs = 600   # a plugin process stops after this long without a call (setting plugins.idle)
    # The public port's start (docs/protocol.md, Connecting): the client's PARLORNET/1 first, whose line
    # ending sets the connection's.
    first_line_secs = native.OPENING_SECS     # from connecting to the client's opening; then ERROR PROTOCOL
    ending_secs = native.ENDING_SECS          # after the first CR (LF), for the LF (CR) of a two-byte ending
    # What each server extension (and the public port) may keep for a player (PREFS; docs/protocol.md).
    # The longest request, PREFS SET key value, is 79 characters and fits the line.
    pref_keys = 16           # keys per extension per player
    pref_key_len = 12        # a key: 1 to 12 of A-Z a-z 0-9 _ -
    pref_value_len = 56      # a value: 1 to 56 printable ASCII characters
    pref_bytes = 1024        # keys and values together, per extension per player
    # A table's data (TABLEDATA; docs/protocol.md).
    tdata_keys = 16          # keys a table's data holds, besides the core's own (INTEGRITY_KEY)
    tdata_key_len = 8        # a key: 1 to 8 of a-z 0-9 _ -
    tdata_value_len = 56     # a value: 1 to 56 printable ASCII characters
    integrity_why_len = 49   # why a table is marked integrity=false
    notices_keep = 1000      # notices kept for NOTICES (in memory only)
    notice_wait = 30         # the longest NOTICES waits for one
    # Clients and machines (IDENTIFY), the turns played (TURN events, FEED) and profiles (PROFILE); docs/protocol.md.
    claim_len = 40           # IDENTIFY text, PROFILE SET machine text: printable ASCII, cleaned and cut
    say_len = 60             # a turn in words (the plugin's say), so "MOVE text" fits the line
    feed_default = 10        # FEED without a number
    feed_max = 30            # FEED n: at most this many
    turns_keep = 5000        # turns kept in the database (the counts of the profiles are kept apart)
    profile_top = 8          # PROFILE lists at most this many game types, programs and machines each
    # What each seated player plays with, said when they sit down (the CLIENT event, the C flag, LIST clients).
    client_say_len = 60      # "with PROG on a MACH"; in an event, as much as "EVENT table seq CLIENT seat " leaves
    wait_max = 30            # the longest a request with wait= waits
    list_records = 8         # list queries a session keeps a tag for (docs/design/slow-lines.md)
    list_poll_secs = 2.0     # how often a waiting list request looks at the lobby again
    # Player safety (REPORT, IGNORE; docs/protocol.md, Reports and Ignoring).
    ignore_max = 200         # players one player may ignore (setting ignore.max)
    report_keep_days = 90    # how long a report is kept (setting reports.keep_days)
    reports_per_hour = 10    # reports one player may send in an hour
    reports_per_source_hour = 5     # reports from one address, for the report form's senders who are not signed in
    reports_visitors_per_day = 100  # reports from the form in a day, from visitors who are not signed in, in all
    report_chat_lines = 30   # the lines of the table's chat a report keeps as evidence
    report_text_len = 600    # the most characters of a reason, REPORTTEXT lines included
    report_more_lines = 10   # REPORTTEXT lines waiting for the next REPORT
    ignore_decline_secs = (4, 24)    # an invitation turned down for the player (ignored, or not from a known player) is declined after this long, by chance
    chat_len = 56            # a chat line (CHAT): printable ASCII, cut to this many characters
    # Scores and the leaderboard (TOP, PROFILE; docs/protocol.md, Scores).
    top_default = 10         # TOP without a number
    top_max = 50             # TOP n: at most this many
    # The players each player has shared a table with (invites.known; docs/accounts.md, Privacy options).
    met_max = MET_MAX        # names kept for each account: past it, the one met longest ago is forgotten


# The settings that are a whole number from 1 (docs/accounts.md, Admin panel): setting -> (the attribute of
# Limits that is its default, the highest value the admin menus take). Unset, empty, 0 or not a number: the default.
SETTING_LIMITS = {
    "players.online_max": ("online_max", 5000),
    "games.tables_max": ("tables_max", 5000),
    "games.active_max": ("active_max", 999),
    "games.waiting_per_type": ("waiting_per_type", 99),
    "games.open_hours": ("open_hours", 720),
    "games.turn_max_days": ("turn_max_days", 30),
    "lists.max": ("list_max", 200),
    "ignore.max": ("ignore_max", 5000),
    "reports.keep_days": ("report_keep_days", 3650),
}

# The points a seated player gets when a game ends (docs/protocol.md, Scores): setting -> its default. Each is
# a whole number from 0 to SCORE_MOST; unset, empty or not a number: the default. A timeout scores as a
# resignation. scores.show (on or off, default on) says whether the leaderboard and the scores are shown.
SCORE_SETTINGS = {"scores.win": 4, "scores.draw": 2, "scores.loss": 1, "scores.resign": 0}
SCORE_MOST = 99
SCORE_REASONS = ("win", "draw", "loss", "resign", "timeout")


TDATA_KEY_RE = re.compile(r"^[a-z0-9_-]+\Z")
# A table marked integrity=false (INTEGRITY; docs/protocol.md, Tables marked integrity=false): the server has given
# out something it normally keeps, such as the bag and every rack. The core keeps "false why" under this key of
# the table's data. It is longer than a key TABLEDATA SET takes, so no server extension can set or forget it
# there, and it does not count against the extensions' keys.
INTEGRITY_KEY = "integrity"


def printable(text):
    return all(" " <= c <= "~" for c in text)


def clean_claim(text, most=None):
    """What a client says about itself (IDENTIFY), or a player's preferred machine (PROFILE): external text,
    so each TAB first becomes four spaces, then printable ASCII only, runs of spaces made one, trimmed, and
    cut to most characters (Limits.claim_len). "" when nothing is left."""
    text = " ".join("".join(c if " " <= c <= "~" else " " for c in wire.text_in(text or "")).split())
    return text[:most or Limits.claim_len].rstrip()


# A program and a machine in words, as the frontends say them with a turn (adapters/common.py with_program and
# on_machine, which keep the same lists): programs whose names read with "the" before them, and machine names
# that are systems rather than machines and take no article.
THE_PROGRAMS = ("Outland Gateway", "ParlorNet bot")
SYSTEMS = ("macos", "mac os", "windows", "linux", "android", "chromeos", "ios", "ipados", "unix", "sunos", "os/2",
           "beos", "freebsd", "openbsd", "netbsd")


def client_say(prog, mach, most=None):
    """What a player plays with, in words without their name, for the CLIENT event: "with GameMaster 1.0.0 +
    ParlorNet 0.5 on a Macintosh Plus", "with Netscape Navigator 3.0", "on an Apple IIe (enhanced)"; "" when the
    connection named neither. At most most characters (Limits.client_say_len): the program is kept whole and
    the machine cut at a word, or left out when not even its first word fits."""
    most = most or Limits.client_say_len
    p = "with %s%s" % ("the " if prog.startswith(THE_PROGRAMS) else "", prog) if prog else ""
    m = ""
    if mach:
        m = "on " + mach if mach.lower().startswith(SYSTEMS) else \
            "on %s %s" % ("an" if mach[:1].lower() in "aeiou" else "a", mach)
    text = " ".join(x for x in (p, m) if x)
    if len(text) <= most:
        return text
    if len(p) > most:
        return p[:most].rstrip()
    words, keep = m.split(), ""
    for i, w in enumerate(words):
        nxt = (keep + " " + w).strip()
        if len(" ".join(x for x in (p, nxt) if x)) > most:
            break
        keep = nxt
    if p and len(keep.split()) < (3 if keep.split()[1:2] in (["a"], ["an"]) else 2):
        return p
    return " ".join(x for x in (p, keep) if x) or p


def and_names(items):
    items = list(items) or ["no game"]
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1]


def utc_stamp(at):
    """A time as a TURN event sends it: 2026-11-23T14:05:09Z."""
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(at))


def parse_duration(text):
    """'90', '90s', '5m', '2h', '1d' -> seconds, or None."""
    m = re.match(r"^(\d{1,6})([smhd]?)\Z", text.lower())
    if not m:
        return None
    return int(m.group(1)) * {"": 1, "s": 1, "m": 60, "h": 3600, "d": 86400}[m.group(2)]


MOTD_WIDTH = wire.TEXTLINE - len("TEXT\t")      # 73: "TEXT text" shows on an 80-column screen
TEXT_NAMES = ("motd", "terms")               # the named texts (GET): lines of at most MOTD_WIDTH characters
TEXT_FILE_BYTES = 32 * 1024                  # a site text file is read as the web site reads its files: no more


def wrap(lines, width=76):
    """Lines of text cut at spaces to at most width characters (for INF and
    MOTD); a word longer than a line is cut where the line ends. A line that
    fits is kept as it is, spaces and all (an ASCII layout in the MOTD)."""
    out = []
    for para in lines:
        if len(para.rstrip()) <= width:
            out.append(para.rstrip())
            continue
        cur = ""
        for w in para.split():
            while len(w) > width:
                if cur:
                    out.append(cur)
                    cur = ""
                out.append(w[:width])
                w = w[width:]
            if cur and len(cur) + 1 + len(w) > width:
                out.append(cur)
                cur = w
            else:
                cur = (cur + " " + w).strip()
        out.append(cur[:width])
    return out


class Slow(Exception):
    """A command (COMMAND) ran out of the connection's requests: its requests count against the rate limit."""


class PluginError(Exception):
    pass


HOST = os.path.join(os.path.dirname(os.path.abspath(__file__)), "pluginhost.py")


class PluginProcess:
    """A plugin process: a game's own, or the plugin host (parlord/pluginhost.py)
    serving every Python plugin. Started on its first call, stopped by the
    sweep once idle (Server.stop_idle_plugins). Calls are stateless, so it can
    serve every table and be restarted at will: a call that fails or takes
    longer than its timeout kills it, and the call is tried once more in a new
    one."""

    def __init__(self, argv):
        self.argv = argv
        self.proc = None
        self.lock = asyncio.Lock()
        self.used = time.monotonic()
        self.spawns = 0
        self.on_fail = None         # called with (this process, whether the call failed for good) on a failure

    @property
    def running(self):
        return self.proc is not None and self.proc.returncode is None

    async def _spawn(self):
        self.proc = await asyncio.create_subprocess_exec(
            *self.argv,
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL)
        self.spawns += 1

    async def call(self, req, timeout=5.0):
        async with self.lock:
            try:
                for attempt in (0, 1):
                    try:
                        if not self.running:
                            await self._spawn()
                        self.proc.stdin.write((json.dumps(req, separators=(",", ":")) + "\n").encode())
                        await self.proc.stdin.drain()
                        line = await asyncio.wait_for(self.proc.stdout.readline(), timeout)
                        if not line:
                            raise PluginError("plugin exited")
                        return json.loads(line)
                    except (PluginError, asyncio.TimeoutError, OSError, ValueError):    # OSError: also a failed start
                        if self.running:
                            self.proc.kill()
                        self.proc = None
                        if self.on_fail is not None:
                            self.on_fail(self, bool(attempt))
                        if attempt:
                            raise PluginError("plugin failed")
            finally:
                self.used = time.monotonic()

    def idle_for(self):
        return time.monotonic() - self.used

    async def close(self):
        """Stop it (it starts again on the next call)."""
        async with self.lock:
            proc, self.proc = self.proc, None
            if proc is not None and proc.returncode is None:
                proc.kill()
                await proc.wait()

    def stop(self):
        if self.running:
            self.proc.kill()


class Plugin:
    """One game type: its info, read once at start-up (listing the games needs
    no process), and the process that answers its calls: the plugin host
    shared by the Python plugins (game: its name there), or a process of its
    own."""

    def __init__(self, path, process=None, game=None):
        self.path = path
        self.game = game
        self.process = process or PluginProcess([sys.executable, path] if path.endswith(".py") else [path])
        self.info = None

    @property
    def proc(self):
        return self.process.proc

    async def call(self, req, timeout=5.0):
        if self.game is not None:
            req = dict(req, game=self.game)
        return await self.process.call(req, timeout)

    def stop(self):
        self.process.stop()


SEED_BITS = 63    # a table's seed: too wide to find by trying every value, and fits SQLite's INTEGER


def table_seed():
    """A new table's seed, from the operating system's secure generator. Every die, deal and shuffle of
    the table comes from it (docs/plugins.md), and it never leaves the core, so a player cannot learn it
    by trying every seed against the dice or tiles they have seen (docs/design/trust.md)."""
    return secrets.randbits(SEED_BITS)


def valid_info(info):
    return (isinstance(info, dict) and "error" not in info and isinstance(info.get("type"), str)
            and isinstance(info.get("ver"), int) and isinstance(info.get("rules"), list)
            and isinstance(info.get("min"), int) and isinstance(info.get("max"), int))


class Table:
    def __init__(self, tid, plugin, rules, options, seats, seed):
        self.id = tid
        self.plugin = plugin
        self.type = plugin.info["type"]
        self.ver = plugin.info["ver"]
        self.rules = rules
        self.options = options
        self.seed = seed
        self.seats = [None] * seats
        self.watchers = set()
        self.status = "open"     # open | playing | done
        self.state = None
        self.seq = 0
        self.events = []         # [(number, text)]: the last event_keep events, text being the kind and its fields joined by TAB
        self.cond = asyncio.Condition()
        self.created = self.touched = time.time()
        self.turn_secs = Limits.turn_default
        self.turn_seat = -1
        self.deadline = 0.0
        self.vis = "public"      # public | private (seats for invited players only)
        self.invites = {}        # player key -> {"name", "from", "seat" (-1: any), "at"}
        self.owner = ""          # the player who created it (may always sit at their private table)
        self.gone = set()        # seats that left a running game while the others play on (GONE events)
        self.data = {}           # a little data kept with the table: key -> value (TABLEDATA)
        self.steps = (-1, [])    # (seat, events) of a staged turn not yet ended, for its turn record (TURN)
        self.clients = {}        # seat -> (program, machine) its player said they play with (IDENTIFY; CLIENT events)
        self.speakers = {}       # event number -> the lower-case name of whoever said a CHAT line, for ignoring
        self.rule_lines = []     # the lines of the RULES event: the ruleset's static data, made when the table was
        self.quiet = {}          # BOARD event number -> the seats (-1: a watcher) for whom it changed nothing
        self.base = None         # {seat: (the game's lines, the status)} of the newest board, for the next comparison
        self.cache = {}          # (seat, open) -> (the game's lines, the status) of the state the table holds now
        self.started_at = None   # when the game began, and how many turns have been played since (analytics only;
        self.turn_count = 0      # kept in memory, so a table that was running at a restart counts from there)

    def seat_of(self, name):
        return self.seats.index(name) if name in self.seats else -1

    @property
    def no_integrity(self):
        """Why this table is marked integrity=false (INTEGRITY), or None for a table that is not."""
        v = self.data.get(INTEGRITY_KEY, "")
        return v.split(" ", 1)[1] if v.startswith("false ") else None

    def held(self, but=None):
        """Seats reserved for invited players (other than `but`, a player key)."""
        return {i["seat"] for k, i in self.invites.items() if i["seat"] >= 0 and k != but}

    def visible_to(self, name):
        """Public, or private and this player created it, is seated or is invited."""
        return (self.vis == "public" or self.seat_of(name) >= 0 or name.lower() in self.invites
                or name.lower() == self.owner.lower())

    def add_event(self, text):
        self.seq += 1
        self.events.append((self.seq, text))
        del self.events[:-Limits.event_keep]
        self.touched = time.time()


class Session:
    """One connection. Who it is signed in as is the accounts component's
    business (conn.signin); the core reads it with accounts.current()."""

    def __init__(self, writer, frontend=None, fingerprint=None, source=None, eol=b"\r\n"):
        self.writer = writer
        self.eol = eol                    # the line ending it sends: the client's own on the public port
        self.frontend = frontend          # the frontend's key name on the frontend channel
        self.fingerprint = fingerprint    # of the key it used (a rotated key closes the connection)
        self.source = source              # the client's address (public port; SOURCE on the frontend channel)
        self.player = None
        self.signin = None
        self.pending = None
        self.ses_fails = 0
        self.key_ok = False               # it may ask for a sign-in key now (KEY NEW): right after a password
        self.mails = 0
        self.report_more = []             # the lines of REPORTTEXT that wait for the next REPORT
        self.can = STEP_KINDS             # the sign-in step kinds this client can show (caps=)
        self.prog = ""                    # what the client says it is (IDENTIFY PROGRAM), cleaned; "" if it did not say
        self.mach = ""                    # ... and the machine it runs on (IDENTIFY MACHINE)
        self.tokens = Limits.rate_burst
        self.stamp = time.time()
        self.opened = time.monotonic()    # when the connection opened
        self.signed_in = None             # when it signed in (TIME counts from here)
        self.signed_out = self.opened     # when it was last not signed in (the sign-in limit counts from here)
        self.closing = False
        self.reader = None                # its stream, for a request that carries a body (ANALYTICS)
        self.read = None                  # the coroutine function that reads the next line (serve_conn)
        self.next = None                  # the read in progress: a line that comes during a wait ends the wait
        # Paged replies (PAGE; docs/protocol.md, Paged replies), on the public port only: the most bytes a part may
        # hold (0: no paging), and the rest of a reply that waits for the client's MORE (None: nothing waits).
        self.pag = 0
        self.rest = None
        # The time allowance (parlord/allowance.py): the connection's class, its meter (None: not metered),
        # what its gateway said of the call, the notices it has had (seconds left), the end of the grace a
        # player whose month is used up has (monotonic), and the notices waiting for its next reply.
        self.cls = allowance.DEFAULT
        self.meter = None
        self.call = {}
        self.told = set()
        self.grace = None
        self.notes = []
        # For the admin alerts (docs/alerts.md), for a call: when it came up (wall clock), whether call.started
        # was told, who signed in on it, whether it had time left at some point, and which limit closed it.
        self.call_at = None
        self.call_noted = False
        self.call_player = None
        self.had_time = False
        self.ran_out = None

    def allow(self):
        now = time.time()
        self.tokens = min(Limits.rate_burst, self.tokens + (now - self.stamp) * Limits.rate_per_sec)
        self.stamp = now
        if self.tokens < 1:
            return False
        self.tokens -= 1
        return True


class Server:
    def __init__(self, plugin_dir, name="parlornet", db=":memory:", auth="password", auth_label=None, signup=None):
        self.default_name = name
        self.plugin_dir = plugin_dir
        self.plugins = {}
        self.tables = {}
        self.sessions = set()
        self.store = Store(db)
        self.next_id = int(self.store.get("next_id", "1"))
        self.conns = 0
        self.frontend_conns = set()
        self.frontend_count = {}          # server extension name -> its connections
        self.handshakes = frontends.Handshakes(Limits.handshakes_per_source, Limits.max_handshakes)
        self.admin_conns = 0
        self.started = time.time()
        self.settings = self.store.settings()
        self.name = self.settings.get("server.name") or name
        self.accounts = Accounts(self.store, self.settings, self.name, auth, auth_label, signup)
        self.accounts.places = self.signin_places      # where sign-in mail says to sign in
        self.accounts.terms = self.terms_info          # the terms page, for the agreement step
        self.players = self.accounts.players
        self.default_motd = ""
        self.default_terms = ""           # the terms page's HTML (--terms), the text of GET terms
        self.keyring = None
        self.public_port = None           # the public port (PARLORNET/1 in SERVICES), once serve() listens on it
        self.protocols = {}               # extension connection -> {key: [port, name, description]} (SERVICE)
        self.dial_tokens = {}             # token -> (source address, expiry) from a dial-in check (SOURCE)
        self.lobby_rev = 0                # goes up on any change a list may show (docs/design/slow-lines.md)
        self.notices = []                 # [(seq, kind, table, name, who, type/ver, client)] for NOTICES, oldest first
        self.notice_seq = 0
        self.notice_cond = asyncio.Condition()
        self.notice_forget = {k: [] for k in NOTICE_FORGET}   # key name -> names of deleted accounts it is to forget
        self.allowance = allowance.Allowance(self.settings, self.store)
        self.allowance_month = None       # the month the allowance last forgot old months in
        self.phrases = phrases.DEFAULT    # the preset phrases (chat.mode preset); the site's phrases.txt replaces them
        self.presence_at = 0.0            # when analytics last got a presence sample
        self.reports_swept = 0.0          # when the reports past reports.keep_days were last forgotten
        self.alerts = alerts.Alerts(self)       # the admin alerts and the daily summary (docs/alerts.md)
        self.accounts.alerts = self.alerts
        self.inputs = inputcheck.Inputs(lambda kind: self.alerts.refused(kind))   # the check of chosen text (docs/accounts.md)
        self.accounts.inputs = self.inputs
        inputcheck.failures.notify = self.input_check_failed
        self.analytics = analytics.Hub(self)    # the events for the analytics extension (docs/analytics.md)
        self.accounts.analytics = self.analytics

    # ---- settings and sign-in -----------------------------------------------
    # Every setting the admin panel changes (parlord/admin.py) takes effect at
    # once; the command line only gives the defaults.
    @property
    def auth(self):
        return self.accounts.method
    def use_auth(self):
        self.accounts.use_method()

    def set_setting(self, key, value):
        if value is None:
            self.settings.pop(key, None)
        else:
            self.settings[key] = value
        self.store.set_setting(key, value)
        if key.startswith("auth."):
            self.use_auth()
        if key == "server.name":
            self.name = value or self.default_name
            self.accounts.server_name = self.name

    def motd(self):
        """The message of the day as the operator wrote it (the admin menus edit this)."""
        return self.settings.get("server.motd", self.default_motd)

    def contribute_url(self):
        """site.contribute_url (the admin menus or the settings file), else PARLOR_CONTRIBUTE_URL, else the
        project's home (PROJECT_URL). Set to nothing ("") in any of those, it is cleared: "" here."""
        if "site.contribute_url" in self.settings:
            return (self.settings["site.contribute_url"] or "").strip()
        return os.environ.get("PARLOR_CONTRIBUTE_URL", PROJECT_URL).strip()

    def signin_places(self):
        """Where a player can sign in and choose a password, for sign-in mail: the web and telnet as the
        server extensions declared them (PRO), e.g. ["on the web at https://games.example.org/", "by telnet to
        games.example.org port 6502"]; [] when neither is up. The web address is web.public_url when that is
        set (the {web} placeholder), and otherwise the server's name and the web extension's port."""
        out = []
        for key, port, _, _ in self.protocol_list():
            if key == "HTTP":
                web = self.site_values().get("web") or "http://%s%s/" % (self.name, "" if port == 80 else ":%d" % port)
                out.append("on the web at " + web)
            elif key == "TELNET":
                out.append("by telnet to %s port %d" % (self.name, port))
        return out

    def docs_url(self):
        """site.docs_url, the documentation site, found as contribute_url is: the setting, else PARLOR_DOCS_URL,
        else DOCS_URL; "" when cleared, or when it is not a usable address (no spaces, printable ASCII, a
        scheme, and short enough for its SERVICES line). It always ends with /."""
        if "site.docs_url" in self.settings:
            url = (self.settings["site.docs_url"] or "").strip()
        else:
            url = os.environ.get("PARLOR_DOCS_URL", DOCS_URL).strip()
        if not url or "://" not in url or not all(" " < c <= "~" for c in url):
            return ""
        url = url if url.endswith("/") else url + "/"
        return url if len("SERVICE\tDOCS\t0\t" + url) <= MAXLINE else ""

    def site_values(self):
        """The placeholders' values for the operator's texts (parlord/sitetext.py): the server's name, the
        ports the extensions declared, web.public_url and play.public_url (the settings, else PARLOR_WEB_URL and
        PARLOR_PLAY_URL), the docs site and the contribute address."""
        def url(key, var):
            return self.settings.get(key) or os.environ.get(var, "")
        return sitetext.values(self.name, [(k, port) for k, port, _, _ in self.protocol_list()],
                               url("web.public_url", "PARLOR_WEB_URL"), url("play.public_url", "PARLOR_PLAY_URL"),
                               self.docs_url(), self.contribute_url())

    def text_source(self, name):
        """What the operator wrote for a named text, and what to call it in the log: the lines of the message of
        the day, or for terms the page's title and its HTML body ([] when the page is missing or has no title).
        text_lines turns it into the lines players read."""
        if name == "motd":
            return self.motd().split("\n"), "the message of the day"
        title, body = sitetext.split_title(self.default_terms)
        return ([title, body] if title else []), "the terms page"

    def text_lines(self, name):
        """A named text (TEXT_NAMES) as every frontend shows it, lines of at most MOTD_WIDTH characters, and
        as many lines as the text has: a client that asks for pages (PAGE) gets a long one in pages. motd: its
        placeholders filled in (sitetext), every line that holds one with no value left out, such as
        {contribute} once the operator cleared it, then cut at spaces, without trailing blank lines. terms: the
        page's title as the first line, then its body as plain text (sitetext.html_to_text) with its
        placeholders filled in as the web page fills them. [] when there is no such text."""
        lines, where = self.text_source(name)
        if name == "motd":
            out = wrap(sitetext.expand_lines(lines, self.site_values(), where), MOTD_WIDTH)
        elif lines:
            values = self.site_values()
            title = sitetext.expand(lines[0], values, where)
            body = sitetext.expand(lines[1], values, where, escape=html.escape)
            out = [sitetext.ascii_text(title), ""] + sitetext.html_to_text(body, MOTD_WIDTH)
        else:
            out = []
        while out and not out[-1]:
            out.pop()
        return out

    def motd_lines(self):
        """The message of the day as every frontend shows it (text_lines)."""
        return self.text_lines("motd")

    def turn_default(self):
        """server.turn_default, at most games.turn_max_days."""
        try:
            secs = int(self.settings.get("server.turn_default", Limits.turn_default))
        except ValueError:
            secs = Limits.turn_default
        return min(secs, self.limit("games.turn_max_days") * 86400)

    def offered(self):
        """{type/ver:rules} of the games this server offers: every installed
        ruleset except those the admin turned off (setting games.off)."""
        off = set(x for x in self.settings.get("games.off", "").split(",") if x)
        return set("%s:%s" % (k, r) for k, p in self.plugins.items() for r in p.info["rules"]
                   if k not in off and "%s:%s" % (k, r) not in off)

    def new_signups_held(self):
        return self.accounts.new_signups_held()

    def kick(self, name):
        """Close every connection signed in as name at once (its sessions have
        already been ended by the accounts component)."""
        for sess in list(self.sessions):
            if sess.player is not None and sess.player.name.lower() == name.lower():
                sess.closing = True
                try:
                    sess.writer.close()
                except Exception:
                    pass

    # ---- account actions for the admin: all through the accounts component ----------
    def suspend_player(self, name, on=True):
        if not self.accounts.suspend(name, on):
            return False
        if on:
            self.kick(name)
        return True

    def chat_mode(self):
        """chat.mode (the admin menus, the settings file or PARLOR_CHAT_MODE): open, the default, preset or off
        (parlord/phrases.py). Anything else is open."""
        mode = allowance.setting(self.settings, "chat.mode").lower()
        return mode if mode in phrases.MODES else phrases.DEFAULT_MODE

    def chat_check(self, player, text, most=Limits.chat_len):
        """The one check every free-text channel at a table or on a server extension asks (CHAT, and CHAT - for an
        extension's own chat): may this player say this now? -> (the text to show, None), or (None, the ERROR
        line). The text is external text, so each TAB becomes four spaces first, then it is cleaned to printable
        ASCII and cut to most characters. In off mode nothing goes through (ERROR CHATOFF), and a muted player's
        line is refused in every mode (ERROR MUTED); in preset mode the text must be a phrase or its number, and
        what goes through is the phrase (ERROR PRESET otherwise). The bots' own lines are exempt from the mode,
        since the server writes them."""
        text = "".join(c for c in wire.text_in(text or "") if " " <= c <= "~").strip()
        if bots.is_bot(player):
            return text[:most], None
        mode = self.chat_mode()
        if mode == "off":
            return None, err("CHATOFF", phrases.CHAT_OFF)
        if player.muted:
            return None, err("MUTED", phrases.MUTED)
        if mode == "preset":
            say = phrases.pick(self.phrases, text)
            if say is None:
                return None, err("PRESET", phrases.ONLY_PHRASES)
            text = say
        return text[:most], None

    def mute_player(self, name, on=True):
        """Turn a player's chat off (CHAT is refused: "Your chat is turned off."), or on again. The player stays
        signed in and plays on."""
        return self.accounts.mute(name, on)

    async def reset_player(self, name):
        """See Accounts.reset; the player's connections are closed."""
        r = await self.accounts.reset(name)
        if r[0]:
            self.kick(name)
        return r

    async def delete_player(self, p, notify=False):
        """Remove an account: its sessions end, it is signed out, and nothing
        of it passes to whoever takes the name next: its open invitations are
        withdrawn, its running games end (END abandoned), its seats at open
        tables are given up, it no longer owns any table, and private tables
        it played at that are over are removed.

        The name stays out of the saved text, too. In the database the deletion and the replacement of the
        name by "unknown" are one transaction (Store.delete_player). Then every table in memory gets the
        same replacement (unname_table) before anything is saved again, and so do the alerts' daily records,
        the analytics events and the notices (docs/accounts.md, Names in saved text). The reports keep the
        name, for they are the operator's record of what was done.

        notify: after the removal, mail the account's address (the one it had; the removal
        deletes it) that the account was deleted (MailOut.deleted). A failed mail leaves the
        deletion standing. Returns ("none", "") when no mail was asked for or the account had
        no address, ("sent", "") when it went, or ("failed", why)."""
        addr = (p.email or "") if notify else ""
        terms = self.terms_url()
        key = p.name.lower()
        held = {t.id: ([i for i, s in enumerate(t.seats) if s and s.lower() == key], t.owner.lower() == key)
                for t in self.tables.values()}              # what the account held, before its name goes
        self.accounts.delete(p.name)
        self.allowance.forget_player(p.name)
        self.kick(p.name)
        for t in list(self.tables.values()):
            self.unname_table(t, p.name)
        self.unname_records(p.name)
        for t in list(self.tables.values()):
            seats, owned = held.get(t.id, ([], False))
            if key not in t.invites and not seats and not owned and p.name not in t.watchers:
                continue
            async with t.cond:
                if key in t.invites:
                    self.drop_invite(t, key, "withdrawn")
                t.watchers.discard(p.name)
                if owned:
                    t.owner = ""
                self.forget_clients(t, seats)
                if seats and t.status == "playing":
                    await self.abandon(t)
                if seats and t.status == "open":
                    for i in seats:
                        t.seats[i] = None
                        t.clients.pop(i, None)
                        self.event(t, ["LEAVE", i])
                    self.drop_invites_from(t, events.UNKNOWN)
                gone = (t.status == "open" and not any(t.seats)) or (seats and t.status == "done" and t.vis == "private")
                if gone:
                    del self.tables[t.id]
                    self.store.delete_table(t.id)
                else:
                    self.save(t)
                t.cond.notify_all()
        if not addr:
            return "none", ""
        why = await asyncio.to_thread(self.auth.mail.deleted, p.name, addr, terms)
        return ("failed", why) if why else ("sent", "")

    def unname_table(self, t, name):
        """The name of a deleted account is replaced by "unknown" in a table held in memory, as the database has
        it (Store.unname): the seat list, the events and the speakers of the chat lines, and the invitations the
        account made. Whole names only (events.unname_event). The owner field is cleared by delete_player, and
        the invitations to the account go with it there."""
        key = name.lower()
        for i, s in enumerate(t.seats):
            if s and s.lower() == key:
                t.seats[i] = events.UNKNOWN
        for k, (seq, text) in enumerate(t.events):
            new = events.unname_event(text, name)
            if new != text:
                t.events[k] = (seq, new)
        for seq, who in list(t.speakers.items()):
            if who == key:
                t.speakers[seq] = events.UNKNOWN
        for inv in t.invites.values():
            if inv["from"].lower() == key:
                inv["from"] = events.UNKNOWN
            if inv["name"].lower() == key:
                inv["name"] = events.UNKNOWN

    def unname_records(self, name):
        """The name of a deleted account in the records that are not tables: the notices that wait for the
        extensions (those for the account go, and who started the others is "unknown"), the alerts' daily
        records and the analytics events."""
        key = name.lower()
        self.notices[:] = [(seq, kind, tid, n, events.UNKNOWN if who.lower() == key else who, typ, say)
                           for seq, kind, tid, n, who, typ, say in self.notices if n.lower() != key]
        for names in self.notice_forget.values():       # the extensions that keep the name on disk are told
            if key not in (n.lower() for n in names):
                names[:] = (names + [name])[-FORGET_MOST:]
        try:
            asyncio.get_running_loop().create_task(self._notices_ready())
        except RuntimeError:                            # no loop (a test calling this directly): nobody is waiting
            pass
        self.alerts.forget(name)
        self.analytics.forget(name)

    async def abandon(self, t):
        """The game at a table ends because a player's account went or the operator ended it: END abandoned, and a
        BOARD that says the game is over. Call with t.cond held."""
        before = t.state
        self.event(t, ["END", "abandoned"])
        await self.make_board(t, before)

    async def end_table(self, tid):
        """The operator ends a table: a running game ends (END abandoned) and
        stays listed as finished; an open or finished table is removed."""
        t = self.tables.get(tid)
        if t is None:
            return False
        async with t.cond:
            if t.status == "playing":
                await self.abandon(t)
                self.save(t)
            else:
                del self.tables[tid]
                self.store.delete_table(tid)
            t.cond.notify_all()
        return True

    def player(self, name):
        return self.accounts.player(name)

    async def load_plugins(self):
        """Find the plugins and read each one's info, once (docs/plugins.md).
        A plugin.py is served by the plugin host, shared by all of them, unless
        its info asks for a process of its own ("process": "own") or the host
        cannot serve it; an executable named plugin (any language) always runs
        in its own process. The processes are stopped again here: each starts
        on its first real call."""
        found = []
        for d in sorted(os.listdir(self.plugin_dir)):
            py, exe = os.path.join(self.plugin_dir, d, "plugin.py"), os.path.join(self.plugin_dir, d, "plugin")
            if os.path.isfile(py):
                found.append((d, py))
            elif os.path.isfile(exe) and os.access(exe, os.X_OK):
                found.append((d, exe))
        host = PluginProcess([sys.executable, HOST] + [path for _, path in found if path.endswith(".py")])
        for name, path in found:
            p = info = None
            if path.endswith(".py"):
                try:
                    info = await host.call({"op": "info", "game": name})
                except PluginError:
                    info = None
                if valid_info(info) and info.get("process") != "own":
                    p = Plugin(path, host, name)
            if p is None:
                p = Plugin(path)
                try:
                    info = await p.call({"op": "info"})
                except PluginError:
                    info = None
                await p.process.close()
            if not valid_info(info):
                print("parlord: plugin %s gave no usable info; not offered" % name, file=sys.stderr, flush=True)
                continue
            p.info = info
            for note in info.get("log") or []:      # what the plugin wants the operator to read, such as a
                if isinstance(note, str):           # file of its own that it left out, and why
                    print("parlord: plugin %s: %s" % (name, note[:300]), file=sys.stderr, flush=True)
            self.plugins["%s/%d" % (info["type"], info["ver"])] = p
        await host.close()
        for p in self.plugins.values():
            p.process.on_fail = self.plugin_failed

    def plugin_failed(self, process, for_good):
        """A plugin process failed a call or took too long, and was stopped: the admin alert plugin.failed."""
        games = sorted({p.info["name"] for p in self.plugins.values() if p.process is process})
        what = ("The plugin host, which runs %s," % and_names(games) if process.argv[1:2] == [HOST] else
                "The game plugin of %s" % and_names(games))
        self.alerts.event("plugin.failed", "%s failed a call and was stopped%s." % (
            what, ", and the call failed again in a new one" if for_good else ", and a new one took the call"),
            "a game plugin failed", process.argv[1] if len(process.argv) > 1 else "")

    def plugin_idle_secs(self):
        try:
            return float(self.settings.get("plugins.idle", Limits.plugin_idle_secs))
        except ValueError:
            return Limits.plugin_idle_secs

    async def stop_idle_plugins(self):
        """Stop each plugin process that has had no call for plugins.idle
        seconds and serves no game being played; the next call starts it again."""
        limit = self.plugin_idle_secs()
        playing = {id(t.plugin.process) for t in self.tables.values() if t.status == "playing"}
        for proc in {id(p.process): p.process for p in self.plugins.values()}.values():
            if proc.running and id(proc) not in playing and not proc.lock.locked() and proc.idle_for() > limit:
                await proc.close()

    def load_state(self):
        """Players, sessions and tables from the database (after load_plugins)."""
        self.accounts.load()
        for d in self.store.load_tables():
            plugin = self.plugins.get(d["gtype"])
            if plugin is None:
                continue
            t = Table(d["id"], plugin, d["rules"], d["options"], len(d["seats"]), d["seed"])
            t.seats, t.status, t.state, t.seq = d["seats"], d["status"], d["state"], d["seq"]
            t.turn_secs, t.turn_seat, t.deadline = d["turn_secs"], d["turn_seat"], d["deadline"]
            t.created, t.touched = d["created"], d["touched"]
            t.vis, t.owner, t.gone = d["vis"], d["owner"], set(d["gone"])
            t.rule_lines = d["rule_lines"]
            t.invites = self.store.load_invites(t.id)
            for inv in t.invites.values():
                inv["looked"] = True        # not mailed again after a restart (mail_invites)
            t.events = self.store.load_events(t.id, Limits.event_keep)
            t.speakers = self.store.load_speakers(t.id, Limits.event_keep)
            first = t.events[0][0] if t.events else 1
            t.quiet = {seq: {int(x) for x in q} for seq, q in self.store.board_quiet(t.id, first).items()}
            t.data = self.store.load_tdata(t.id)
            t.clients = {int(k): tuple(v) for k, v in d["clients"].items()
                         if int(k) < len(t.seats) and t.seats[int(k)]}
            self.tables[t.id] = t

    # ---- persistence helpers -------------------------------------------
    def save_player(self, p):
        self.accounts.save_player(p)

    def save(self, t):
        self.store.save_table(t)
        self.lobby_rev += 1

    def drop_invite(self, t, key, why):
        """End an invitation, with an UNINVITE event that says why (UNINVITE_WHY)."""
        inv = t.invites.pop(key)
        self.store.delete_invite(t.id, key)
        self.event(t, ["UNINVITE", inv["seat"] if inv["seat"] >= 0 else "-", inv["name"], why])

    def drop_invites_from(self, t, name):
        """A player stood up from an open table: the invitations they made there end ("left")."""
        for k in [k for k, i in t.invites.items() if i["from"].lower() == name.lower()]:
            self.drop_invite(t, k, "left")

    def expire_invites(self, t, now):
        """Invitations older than Limits.invite_secs end ("expired"); True if any did."""
        old = [k for k, i in t.invites.items() if now - i["at"] > Limits.invite_secs]
        for k in old:
            self.drop_invite(t, k, "expired")
        return bool(old)

    def invite_refusal(self, invitee, inviter):
        """Why an invitation to this player (an account) from this one (a name) is turned down for them, or None
        when they get it. This is the one place that decides, for every reason: "ignored", when the invited
        player ignores the inviter (IGN), and "known", when they chose to hear only from the players they have
        shared a table with (invites.known) and have never shared one with the inviter. Everything that treats
        such an invitation as not there asks it: INVITATIONS, LIST, JOIN and decline_refused."""
        if invitee is None:
            return None
        if inviter.lower() in invitee.ignored:
            return "ignored"
        if self.store.choice(invitee.name, "invites.known") and not self.store.has_met(invitee.name, inviter):
            return "known"
        return None

    def invite_shown(self, t, key):
        """The invitation at table t for the player with this key, or None when there is none or it is turned
        down for them (invite_refusal), so that they never see it."""
        inv = t.invites.get(key)
        return inv if inv and self.invite_refusal(self.players.get(key), inv["from"]) is None else None

    def sees(self, t, name):
        """Table.visible_to, except that an invitation turned down for the player makes nothing visible."""
        key = name.lower()
        if t.vis == "public" or t.seat_of(name) >= 0 or key == t.owner.lower():
            return True
        return self.invite_shown(t, key) is not None

    async def decline_refused(self, t, now):
        """An invitation turned down for the invited player (invite_refusal) is declined a few seconds after it
        comes (by chance, Limits.ignore_decline_secs), as a decline of the invited player's own, so the one who
        invited sees nothing else. It waits while the invited player is offline, and expires as any
        invitation does. A player who appears offline (appear.offline) is offline here too, so the decline does
        not tell the inviter that they are signed in."""
        low, high = Limits.ignore_decline_secs
        due = []
        for key, inv in t.invites.items():
            p = self.players.get(key)
            if p is None or self.invite_refusal(p, inv["from"]) is None:
                continue
            wait = low + zlib.crc32(("%s %s" % (t.id, key)).encode()) % (high - low + 1)
            if now - inv["at"] >= wait and self.shown_online(p, now):
                due.append(key)
        if not due:
            return
        async with t.cond:
            for key in due:
                if key in t.invites:
                    self.drop_invite(t, key, "declined")
            self.save(t)
            t.cond.notify_all()

    def invites_mail_on(self):
        """Whether this server mails invitations (invites.mail; docs/accounts.md, Invitation mail)."""
        return invitemail.enabled(self.settings)

    def invite_mail_wanted(self, p):
        """Whether this player gets mail about invitations: the server mails them (invites.mail) and the player
        has not turned mail.invites off."""
        return self.invites_mail_on() and self.privacy_choice(p.name, invitemail.OPTION)

    def privacy_options(self):
        """The options PRV lists and sets: the privacy options, and the mail option while the server mails
        invitations."""
        return PRIVACY_OPTIONS + ((invitemail.OPTION,) if self.invites_mail_on() else ())

    def invite_mail_due(self, t, key, inv, now):
        """The player the invitation's mail goes to, or None when none goes. This is the one place that says
        so: the invitation is real and stored (the invited player is not turned away by invite_refusal, and the
        inviter is not muted), the invited player has an address on the account and has not turned the mail
        off, is not a bot, and is neither signed in nor active now, so that they would see the invitation
        live."""
        p, inviter = self.players.get(key), self.players.get(inv["from"].lower())
        if p is None or bots.is_bot(p) or not p.email or p.pending or p.suspended or not self.invite_mail_wanted(p):
            return None
        if inviter is None or inviter.muted or self.invite_refusal(p, inv["from"]) is not None:
            return None
        return None if self.online(p, now) else p

    async def mail_invites(self, now):
        """Mail the players who were invited to a table since the last sweep (docs/accounts.md, Invitation
        mail). It runs in the sweep, never in INV, so the request stays fast, and each invitation is looked at
        once, at the first sweep after it was made: one that was withdrawn, declined or ended by then sends
        nothing, and neither does one to a player who is online, and a renewal (INV again) is a new invitation.
        Invitations from before a restart, and from while the server did not mail, are not looked at. A cap
        (MailOut.invite_caps) only stops the mail."""
        on = self.invites_mail_on()
        due = []
        for t in self.tables.values():
            if t.status != "open":
                continue
            for key, inv in t.invites.items():
                if inv.get("looked"):
                    continue
                inv["looked"] = True
                p = self.invite_mail_due(t, key, inv, now) if on else None
                if p is not None:
                    due.append((t, key, inv, p))
        for t, key, inv, p in due:
            if t.invites.get(key) is not inv or t.status != "open":      # ended while the mails before it went
                continue
            web = self.site_values().get("web", "")
            why = await asyncio.to_thread(self.auth.mail.invite, p.name, p.email, inv["from"],
                                          t.plugin.info["name"], web)
            if why:
                print("invitation mail: none sent to a player, because %s" % why, file=sys.stderr, flush=True)

    def set_data(self, t, key, value):
        """Keep (value None: forget) one key of a table's data."""
        if value is None:
            t.data.pop(key, None)
        else:
            t.data[key] = value
        self.store.set_tdata(t.id, key, value)

    @staticmethod
    def plugin_events(r):
        """The events a plugin's reply holds, each a list of strings. A plugin may not use RULES, BOARD or TURN as
        the kind of an event, and a kind is letters and digits (docs/plugins.md): anything else is a plugin
        error, and nothing of the reply is used."""
        out = []
        for ev in r.get("events") or []:
            fields = [str(x) for x in ([ev] if isinstance(ev, str) else ev)]
            if not fields or not events.KIND_RE.match(fields[0]) or fields[0] in events.RESERVED_KINDS:
                raise PluginError("plugin event")
            out.append(fields)
        if "end" in r and not isinstance(r["end"], list):
            raise PluginError("plugin end")
        return out

    def event(self, t, fields, by=None, tied=None):
        """Add an event to a table, track whose turn it is, and store both. fields: the kind and its fields, a
        list (each element is external text for the line, so a TAB in it becomes four spaces), or the kind alone
        as a string. by: (who, program, machine) for an event a player's move made (IDENTIFY), kept with it.
        Every way a game ends comes here as its END event, so this is where its scores are counted
        (score_game); tied: the seats sharing a draw, when the game's plugin names them."""
        f = [fields] if isinstance(fields, str) else [str(x) for x in fields]
        text = wire.join(*f)
        f = text.split(TAB)
        t.add_event(text)
        self.store.add_event(t.id, t.seq, text, by)
        self.notice(t, f)
        kind = f[0]
        if kind == "END" and f[1:2] != ["abandoned"] and t.vis == "public":
            for name in {s for s in t.seats if s}:     # a game played to its end, for each player's profile
                self.store.bump_stat(name, "game", "%s/%d" % (t.type, t.ver))
        if kind == "END" and f[1:2] != ["abandoned"]:
            self.score_game(t, f[1:], tied)
            self.alerts.game("%s/%d" % (t.type, t.ver), 1)
        if kind == "END":
            self.game_ended(t, f[1:])
        if kind == "NEXT":
            t.turn_seat = int(f[1])
            t.deadline = time.time() + t.turn_secs
        elif kind == "GONE":
            t.gone.add(int(f[1]))
        elif kind == "END":
            t.status = "done"
            t.turn_seat = -1
            t.deadline = 0.0

    def presence(self):
        """One analytics sample of who is here: players signed in now (bots not counted), tables in play, and how many
        players are signed in through each way in (ext_NAME, "native" for the public port). A player signed in
        through two ways counts in each. Counts only."""
        total, ways = 0, {}
        for key, p in list(self.players.items()):
            if bots.is_bot(p) or not self.signed_in(p):
                continue
            total += 1
            for way in {r.frontend or "native" for r in self.accounts.by_player.get(key, ())} or {"native"}:
                way = "ext_" + "".join(c if c.isalnum() else "_" for c in way.lower())[:16]
                ways[way] = ways.get(way, 0) + 1
        playing = sum(1 for t in self.tables.values() if t.status == "playing")
        self.analytics.report("presence", players=total, tables=playing, **dict(sorted(ways.items())[:analytics.PROPS_MOST - 2]))

    def has_bot(self, t):
        """True when a bot sits at the table."""
        return any(s and bots.is_bot(self.players.get(s.lower())) for s in t.seats)

    OUTCOMES = {"win": "won", "draw": "draw", "resign": "resigned", "timeout": "resigned"}

    def game_ended(self, t, end):
        """The analytics event for a game that ended (END end): game.finished, with how it came out (won, draw,
        resigned, which includes running out of time, or abandoned), the turns played, the minutes it lasted and
        whether a bot sat at the table. No name is in it."""
        minutes = round((time.time() - t.started_at) / 60) if t.started_at else None
        self.analytics.report("game.finished", game=t.type, players=len(t.seats), turns=t.turn_count,
                              outcome="abandoned" if end == ["abandoned"] else self.OUTCOMES.get(end[0] if end else "", "won"),
                              minutes=minutes, vs_bot=self.has_bot(t))

    def clients_visible(self, sess, t):
        """May this connection see what a table's players play with (CLIENT events, the C flag, LIST clients)? At a
        public table everyone may; at a private one its players and its creator (docs/protocol.md, Clients and
        machines)."""
        if t.vis == "public":
            return True
        me = sess.player.name.lower()
        return me == t.owner.lower() or any(s and s.lower() == me for s in t.seats)

    def seat_client(self, t, seat, sess):
        """The player in seat, playing on (a move, a chat line), plays with what this connection said (IDENTIFY): when
        that is new for the seat, keep it and tell the table with the event CLIENT seat text (client_say). A
        connection that said nothing leaves the seat's as it was; bots say nothing. True if an event was made.
        Sitting down (cmd_jon) sets the seat's afresh."""
        claim = (sess.prog, sess.mach)
        if bots.is_bot(sess.player) or not any(claim) or t.clients.get(seat) == claim:
            return False
        t.clients[seat] = claim
        self.client_event(t, seat)
        return True

    def client_event(self, t, seat):
        """The event CLIENT seat text: what the seat's player plays with, as much as fits the EVENT line."""
        room = MAXLINE - len(wire.join("EVENT", t.id, t.seq + 1, "CLIENT", seat, ""))
        self.event(t, ["CLIENT", seat, client_say(*t.clients[seat], most=min(room, Limits.client_say_len))])

    def forget_clients(self, t, seats):
        """An account is deleted: what it played with at these seats goes, from the table and from its CLIENT
        events, which keep only the seat."""
        for i in seats:
            t.clients.pop(i, None)
            self.store.forget_client_events(t.id, i)
        heads = tuple("CLIENT\t%d\t" % i for i in seats)
        for k, (seq, text) in enumerate(t.events):
            if heads and text.startswith(heads):
                t.events[k] = (seq, TAB.join(text.split(TAB)[:2]))

    def client_lines(self, t):
        """CLIENT seat text for each seat whose player said what they play with (the C flag, LIST clients)."""
        return [wire.join("CLIENT", i, client_say(*t.clients[i])) for i in sorted(t.clients)
                if i < len(t.seats) and t.seats[i] and any(t.clients[i])]

    def notice(self, t, f):
        """The notices an event gives (NOTICES), before it changes the table's turn: turn, for the seat whose turn
        it is now (who: the seat that had the turn); end, for every seat (who: the seat the result names, or
        another player); join, for the others seated at an open table when a person sits down (who: the one
        who sat down). Bots get none and cause no join."""
        names, out = t.seats, []
        bot = set(bots.seats(self.players, names))

        def other(i, pick=None):
            if pick is not None and pick != i and 0 <= pick < len(names) and names[pick]:
                return names[pick]
            return next((n for j, n in enumerate(names) if n and j != i), "-")
        if f[0] == "NEXT" and len(f) > 1 and f[1].isdigit():
            seat, prev = int(f[1]), t.turn_seat
            if seat < len(names) and names[seat] and seat not in bot:
                out.append(("turn", names[seat], names[prev] if 0 <= prev < len(names) and prev != seat
                            and names[prev] else "-"))
        elif f[0] == "END":
            pick = int(f[2]) if len(f) > 2 and f[2].isdigit() else None
            out += [("end", n, other(i, pick)) for i, n in enumerate(names) if n and i not in bot]
        elif f[0] == "JOIN" and len(f) > 2 and t.status == "open" and not bots.is_name(f[2]):
            out += [("join", n, f[2]) for i, n in enumerate(names) if n and n != f[2] and i not in bot]
        # what the one who sat down plays with (CLIENT): the notice goes to players seated there, who may see it
        say = client_say(*t.clients[int(f[1])]) if f[0] == "JOIN" and f[1].isdigit() and int(f[1]) in t.clients \
            else ""
        for kind, name, who in out:
            self.notice_seq += 1
            self.notices.append((self.notice_seq, kind, t.id, name, who, "%s/%d" % (t.type, t.ver),
                                 say if kind == "join" else ""))
        if out:
            del self.notices[:-Limits.notices_keep]
            try:
                asyncio.get_running_loop().create_task(self._notices_ready())
            except RuntimeError:        # no loop (a test calling event() directly): nobody can be waiting
                pass

    async def _notices_ready(self):
        async with self.notice_cond:
            self.notice_cond.notify_all()

    # ---- scores (TOP, PROFILE SCORE; docs/protocol.md, Scores) --------------------------------------------------
    def points(self, reason):
        """The points for a result (SCORE_REASONS): the setting scores.win, .draw, .loss or .resign (a timeout
        scores as a resignation), a whole number from 0 to SCORE_MOST; unset or anything else: its default."""
        key = "scores.resign" if reason == "timeout" else "scores." + reason
        v = str(self.settings.get(key) or "").strip()
        return int(v) if v.isdigit() and int(v) <= SCORE_MOST else SCORE_SETTINGS[key]

    def scores_shown(self):
        """scores.show: the leaderboard (TOP) and the scores on profiles (PROFILE SCORE) are shown; on by default."""
        return str(self.settings.get("scores.show") or "on").strip().lower() not in ("off", "0", "no")

    @staticmethod
    def score_list(words, n):
        """The per-seat scores at the end of a result ("6-6-2-2", "10/-2/10", "12 -3 -9"), or None."""
        text = " ".join(words)
        parts = text.split("/") if "/" in text else words if len(words) == n else text.split("-")
        try:
            nums = [int(x) for x in parts]
        except ValueError:
            return None
        return nums if len(nums) == n else None

    @staticmethod
    def game_results(t, end, tied=None):
        """How a game that ended with END end came out for each seat: {seat: reason}, the reasons of
        SCORE_REASONS. A seat that left a game flagged drop earlier (GONE) has the reason it left with. For
        the seats still playing: after END resign or END timeout, that seat has it and the others win; after
        END win, that seat wins and the others lose; after END draw, the seats that share the draw have it and
        the others lose. The seats sharing a draw are the ones the plugin named (tied), else the seats still
        playing with the top score the result lists, else every seat still playing. {} when the end says
        nothing the core can read."""
        n = len(t.seats)
        left = {}
        for _, e in t.events:
            f = e.split(TAB)
            if f[0] == "GONE" and len(f) > 2 and f[1].isdigit():
                left[int(f[1])] = "timeout" if f[2] == "timeout" else "resign"
        out = {i: left.get(i, "resign") for i in t.gone if 0 <= i < n and t.seats[i]}
        live = [i for i in range(n) if i not in t.gone and t.seats[i]]
        kind = end[0] if end else ""
        seat = int(end[1]) if len(end) > 1 and end[1].isdigit() and int(end[1]) < n else None
        if kind in ("resign", "timeout") and seat is not None:
            out.update({i: kind if i == seat else "win" for i in live})
        elif kind == "win" and seat is not None:
            out.update({i: "win" if i == seat else "loss" for i in live})
        elif kind == "draw":
            share = [i for i in (tied or []) if isinstance(i, int) and i in live]
            if not share and len(live) > 2:
                nums = Server.score_list(end[1:], n)
                if nums:
                    top = max(nums[i] for i in live)
                    share = [i for i in live if nums[i] == top]
            share = share or live
            out.update({i: "draw" if i in share else "loss" for i in live})
        else:
            return {}
        return out

    def score_game(self, t, end, tied=None):
        """A game ended (END end): each seated player's points for it, counted at once (Store.add_scores).
        Bots are not scored; a player in two seats counts once, by the first. The game of a private table is
        recorded for its players but is on no board and in no total, unless a bot sits at the table."""
        rows, seen = [], set()
        for seat, reason in sorted(self.game_results(t, end, tied).items()):
            name = t.seats[seat]
            if name.lower() in seen or bots.is_bot(self.players.get(name.lower())):
                continue
            seen.add(name.lower())
            rows.append((name, self.points(reason), reason))
        if rows:
            self.store.add_scores(t.id, "%s/%d" % (t.type, t.ver), rows, ranked=t.vis == "public" or self.has_bot(t))

    def leaderboard(self, gtype=None, private=False):
        """[(rank, name, points, wins, draws, losses, resigns, games)] of the players with a score (bots, names
        with no account and players who chose stats.hidden left out), the most points first; players with as
        many points share a rank. private: the players who chose stats.hidden stay in, which is how a player
        who hid theirs finds their own rank; it is never what others are shown."""
        hidden = set() if private else self.store.choosers("stats.hidden")
        out, rank, last = [], 0, None
        for i, row in enumerate(r for r in self.store.scoreboard(gtype) if self.players.get(r[0])
                                and not bots.is_bot(self.players.get(r[0])) and r[0] not in hidden):
            if row[1] != last:
                rank, last = i + 1, row[1]
            out.append((rank, self.players[row[0]].name) + tuple(row[1:]))
        return out

    # ---- housekeeping -------------------------------------------------
    def input_check_failed(self, why, count):
        """The hook assess_user_input (parlord/inputcheck.py) failed and so refused texts: why is its reason and
        count how many since the last time this was told. It goes to the operator as an alert and to analytics.
        The failures object holds this back to once an hour for each reason."""
        self.alerts.event("input.check_failed", "The check of names and machine lines failed (%s), so %s %s refused "
                          "since the last alert." % (why, count, "input was" if count == 1 else "inputs were"),
                          "the check of names and machine lines failed (%s)" % why, why)
        self.analytics.report("input.check_failed", reason=why, count=count)

    async def sweep_forever(self):
        while True:
            await asyncio.sleep(Limits.sweep_secs)
            await self.sweep()

    async def sweep(self):
        now = time.time()
        self.accounts.sweep()
        if now - self.presence_at >= analytics.PRESENCE_SECS:
            self.presence_at = now
            self.presence()
        if now - self.reports_swept >= 3600:
            self.reports_swept = now
            self.store.forget_reports(now - self.limit("reports.keep_days") * 86400)
        inputcheck.failures.flush()
        self.allowance.charge_all()
        if allowance.month_of(now) != self.allowance_month:
            self.allowance.forget_old(now)
            self.allowance_month = allowance.month_of(now)
        if self.keyring is not None:            # rotated or removed frontend keys: close their connections
            self.keyring.load()
            for sess in list(self.frontend_conns):
                if self.keyring.fingerprint(sess.frontend) != sess.fingerprint:
                    sess.closing = True
                    try:
                        sess.writer.transport.abort()
                    except Exception:
                        pass
            if self.keyring.stamp is not None:      # the directory was read (not a passing error)
                self.end_stale_sessions()
        for tid, t in list(self.tables.items()):
            if t.status == "open" and t.invites:
                await self.decline_refused(t, now)
            idle = now - t.touched
            if t.status == "open" and idle > self.limit("games.open_hours") * 3600:
                del self.tables[tid]
                self.store.delete_table(tid)
            elif t.status == "done" and idle > Limits.done_keep_secs:
                del self.tables[tid]
                self.store.delete_table(tid)
            elif t.status == "open" and t.invites and now - min(i["at"] for i in t.invites.values()) > Limits.invite_secs:
                async with t.cond:
                    if t.status == "open" and self.expire_invites(t, now):
                        self.save(t)
                        t.cond.notify_all()
            elif t.status == "playing" and t.deadline and now > t.deadline:
                async with t.cond:
                    if t.status == "playing" and now > t.deadline:
                        await self.leave_game(t, t.turn_seat, "timeout")
                        self.save(t)
                        t.cond.notify_all()
        await self.stop_idle_plugins()
        await self.mail_invites(now)
        await self.alerts.sweep()

    async def leave_game(self, t, seat, why):
        """A seat resigns or runs out of time (why). With more than two seats still playing and a plugin
        flagged "drop", the plugin drops that seat and the others play on (GONE seat why); otherwise, or
        if the plugin refuses, the game ends for everyone: END resign|timeout seat. A BOARD follows, whose
        lines say what happened. Call with t.cond held."""
        before = t.state
        if "drop" in (t.plugin.info.get("flags") or []) and len(t.seats) - len(t.gone) > 2:
            r = await t.plugin.call({"op": "drop", "rules": t.rules, "state": t.state, "seat": seat, "why": why})
            if "error" not in r and "state" in r:
                dropped = self.plugin_events(r)
                t.state = r["state"]
                for ev in dropped:
                    self.event(t, ev)
                t.gone.add(seat)
                if "end" in r:
                    self.event(t, ["END"] + list(r["end"]), tied=r.get("tied"))
                await self.make_board(t, before)
                return
        self.event(t, ["END", why, seat])
        await self.make_board(t, before)

    def end_stale_sessions(self):
        """Sessions issued under a key that has since been rotated or removed
        end (a captured session id dies with the key it was issued under)."""
        names = {rec.frontend for rec in self.accounts.sessions.values() if rec.frontend}
        for name in names:
            fp = self.keyring.fingerprint(name)
            if fp is None and os.path.exists(os.path.join(self.keyring.dir, name + ".key")):
                continue        # there but unreadable or malformed (a hand edit): not a removal
            n = self.accounts.end_frontend(name, fp)
            if n:
                print("parlord: %d session%s of server extension %s ended (its key changed)"
                      % (n, "" if n == 1 else "s", name), file=sys.stderr, flush=True)

    # ---- connections --------------------------------------------------
    async def handle_frontend(self, reader, writer):
        """The frontend channel: TLS 1.3 with the frontend's pre-shared key
        first; then each server extension within its own share."""
        if len(self.frontend_conns) + len(self.handshakes) >= Limits.max_frontend_conns:
            writer.transport.abort()
            return
        self.handshakes.per_source, self.handshakes.total = Limits.handshakes_per_source, Limits.max_handshakes
        src = self.handshakes.enter(writer)
        try:
            who = await frontends.accept(reader, writer, self.keyring, "frontend")
        finally:
            self.handshakes.leave(src, writer)
        if who is None:
            return
        name = who[0]
        if self.frontend_count.get(name, 0) >= Limits.max_conns_per_frontend:
            writer.transport.abort()
            return
        sess = Session(writer, *who)
        self.frontend_conns.add(sess)
        self.frontend_count[name] = self.frontend_count.get(name, 0) + 1
        try:
            await self.serve_conn(reader, writer, sess)
        finally:
            self.frontend_conns.discard(sess)
            self.frontend_count[name] -= 1
            if not self.frontend_count[name]:
                del self.frontend_count[name]

    async def handle(self, reader, writer):
        """The public port: plain text for 8-bit clients. The client sends PARLORNET/1 first, whose line
        ending sets the connection's (parlord/native.py); then the greeting."""
        peer = writer.get_extra_info("peername")
        await self.serve_public(reader, writer, peer[0] if peer else None)

    async def serve_public(self, reader, writer, addr):
        """A connection of the public port from addr. The PROXY header that a dial-in gateway may send first is
        read, then the opening. A header is taken from a gateway listed in dialin.gateways, and from the
        dial-in extension when it carries the token of a check the extension made on its own connection (SOURCE
        kind=dialin), so a program that merely runs on a listed address cannot claim the dial-in class."""
        if self.conns >= Limits.max_conns:
            writer.write(b"ERROR\tBUSY\tthe parlor is full\r\n")
            writer.close()
            return
        self.conns += 1
        try:
            lines = native.Lines(reader, MAXLINE)
            loop = asyncio.get_running_loop()
            until = loop.time() + Limits.first_line_secs
            head = None
            port = self.public_port or 6501
            try:
                # a dial-in gateway's PROXY header first, then the opening, in the same 20 seconds
                gateway = self.allowance.trusted(as_ip(addr) if addr else None)
                head = await lines.proxy(Limits.first_line_secs, gateway, self.redeem_dial_token)
                eol = await lines.start(until - loop.time(), Limits.ending_secs)
            except asyncio.TimeoutError:
                eol = None
                writer.write(native.opening_error(*native.WRONG, self.docs_url()))
                self.analytics.report("conn.failed", addr=addr, ext="native", port=port, reason="timeout")
            except native.BadOpening as e:
                eol = None
                writer.write(native.opening_error(e.code, e.text, self.docs_url()))
                self.analytics.report("conn.failed", addr=addr, ext="native", port=port, reason=e.code.lower())
            if eol is None:
                writer.close()
                return
            call = head if head is not None and not head.local else None      # a call the gateway carries
            source = call.src if call and call.src else addr
            self.analytics.report("conn.open", addr=source, ext="native", port=port)
            sess = Session(writer, source=source_key(source), eol=eol)
            if call:
                sess.cls, sess.call = allowance.DIALIN, call.call
                sess.call_at = self.alerts.clock() - max(0, min(int(call.prior), allowance.PRIOR_MOST))
            sess.meter = self.allowance.open(sess.cls, call.prior if call else 0)
            await self.serve_conn(reader, writer, sess, lines)
        except (ConnectionError, OSError):
            pass
        finally:
            self.conns -= 1

    def dial_token(self, address):
        """A token for one PROXY header from the dial-in extension, for a call whose per-address limits count
        address. It works once, within DIAL_TOKEN_SECS, and only the extension's authenticated connection gets it."""
        now = time.monotonic()
        for k in [k for k, (_, until) in self.dial_tokens.items() if until < now]:
            del self.dial_tokens[k]
        while len(self.dial_tokens) >= DIAL_TOKENS_MAX:
            del self.dial_tokens[next(iter(self.dial_tokens))]
        token = secrets.token_hex(8)
        self.dial_tokens[token] = (source_key(address), now + DIAL_TOKEN_SECS)
        return token

    def redeem_dial_token(self, head):
        """Whether a PROXY header from an address that is not a listed gateway carries a token that a dial-in
        check made, and names the address the check named. A token works once."""
        rec = self.dial_tokens.pop(getattr(head, "token", "") or "", None)
        return (rec is not None and rec[1] >= time.monotonic()
                and (head.src is None or source_key(head.src) == rec[0]))

    # ---- one connection: the lines it sends, one request at a time -----------------------------------------
    def start_read(self, sess):
        """Begin reading the connection's next line, if no read is in progress. A line that comes while a
        request waits ends the wait (wait_for_change), and then it is the next request."""
        if sess.next is None:
            sess.next = asyncio.ensure_future(sess.read())
        return sess.next

    async def serve_conn(self, reader, writer, sess, lines=None):
        """lines: the public port's reader (native.Lines); the extension channel reads CR LF lines."""
        self.sessions.add(sess)
        sess.reader = reader
        if lines is not None:
            async def read():
                return await lines.line(1e6)
        else:
            async def read():
                return await reader.readline()
        sess.read = read
        try:
            await self.send(sess, [self.greeting()])
            while not sess.closing:
                if sess.meter is not None:
                    end = self.time_check(sess)
                    if end:
                        await self.send(sess, [end])
                        break
                timed = None            # the time allowance's next check, when it comes before the idle limits
                wait = Limits.idle_secs
                if lines is not None and not sess.player:     # nobody sits at the sign-in for long
                    wait = min(wait, max(0.0, sess.signed_out + Limits.signin_secs - time.monotonic()))
                due = self.time_due(sess) if sess.meter is not None else None
                if due is not None and due < wait:
                    wait = timed = due
                task = self.start_read(sess)
                await asyncio.wait({task}, timeout=wait)
                if not task.done():
                    if timed is not None:
                        continue
                    if lines is not None and not sess.player:
                        await self.send(sess, [err("IDLE", "closing: sign in within 5 minutes of connecting")])
                    else:
                        await self.send(sess, [err("IDLE", "closing")])
                    break
                sess.next = None
                try:
                    got = task.result()
                except (ValueError, asyncio.LimitOverrunError, native.TooLong):
                    await self.send(sess, [err("TOOLONG", "lines are %d characters at most" % MAXLINE)])
                    break
                if lines is not None:
                    raw, good = got if got is not None else (b"", True)     # b"": the end of input
                else:
                    raw, good = got, True
                if not raw and (lines is None or got is None):
                    break
                if sess.meter is not None:      # the time may have run out while the line was on its way
                    end = self.time_check(sess)
                    if end:
                        await self.send(sess, [end])
                        break
                if len(raw.rstrip(b"\r\n")) > MAXLINE:
                    await self.send(sess, [err("TOOLONG", "lines are %d characters at most" % MAXLINE)])
                    break
                line = raw.decode("ascii", "replace").rstrip("\r\n")
                if not line.strip(" ") and good:
                    continue
                if not sess.allow():
                    await self.send(sess, [err("RATE", "slow down")])
                    continue
                if not good:
                    await self.send(sess, [err("NEWLINE", "lines end with %s here" % native.NAMES[sess.eol])])
                    continue
                verb = line.split(TAB, 1)[0].strip().upper()
                if verb != native.MORE:
                    sess.rest = None        # any other request drops what was left of a cut reply
                try:
                    out = await self.dispatch(sess, line)
                except PluginError:
                    out = [err("PLUGIN", "game failed, try again")]
                except Exception as e:  # never let one request take the server down
                    # the name of the request only: a sign-in line carries a credential
                    print("internal error on %s: %s" % (verb[:4], type(e).__name__), file=sys.stderr)
                    out = [err("INTERNAL", "")]
                if sess.meter is not None:
                    self.time_signed(sess)
                # The time allowance's notices go in front of the next reply. On the extension channel they wait
                # for the next TIME, so that a server extension knows them from the lines of other replies.
                notes = sess.notes if lines is not None or verb == "TIME" else []
                await self.reply(sess, [wire.join("INFO", n) for n in notes] + list(out))
                if notes:
                    sess.notes = []
        except (ConnectionError, OSError):
            pass
        finally:
            if sess.next is not None:
                sess.next.cancel()
            if sess.meter is not None:
                self.allowance.close(sess.meter)
            if sess.cls == allowance.DIALIN:
                self.call_ended(sess)
            self.sessions.discard(sess)
            self.drop_protocols(sess)       # its protocols are listed while it is connected
            if sess.player:
                sess.player.conns -= 1
                sess.player.last_seen = time.time()
                self.save_player(sess.player)
            self.accounts.connection_closed(sess)
            try:
                writer.close()
            except Exception:
                pass

    async def wait_for_change(self, sess, cond, ready, secs):
        """Wait until ready() is true (it is looked at with cond held), the connection sends another line, or
        secs have passed, and give up the wait at once when the client closes. Another line ends the wait as a
        timeout does: the request that waited answers with what it has, and the line is the next request
        (docs/design/slow-lines.md, Cancelling a request)."""
        async def changed():
            async with cond:
                await cond.wait_for(ready)
        waiter = asyncio.ensure_future(changed())
        try:
            await asyncio.wait({waiter, self.start_read(sess)}, timeout=secs, return_when=asyncio.FIRST_COMPLETED)
        finally:
            if not waiter.done():
                waiter.cancel()
                try:
                    await waiter
                except (asyncio.CancelledError, Exception):
                    pass

    async def sleep_for_change(self, sess, secs):
        """Sleep up to secs, or until the connection sends another line."""
        await asyncio.wait({self.start_read(sess)}, timeout=secs, return_when=asyncio.FIRST_COMPLETED)

    def interrupted(self, sess):
        """Whether the client has sent another line while a request waited."""
        return sess.next is not None and sess.next.done()

    # ---- the time allowance (parlord/allowance.py; docs/protocol.md, Time allowance) -------------------------
    def time_left(self, sess):
        """(seconds left, which limit) for a connection, or (None, None) when it has no limit."""
        return self.allowance.left(sess.meter) if sess.meter is not None else (None, None)

    def time_check(self, sess):
        """A metered connection's time, looked at before each request and whenever time_due says: the notices
        it has come to wait in sess.notes for its next reply. -> the ERROR LIMIT line when the connection is to
        close now (its time is up, or the grace of a player whose month was used up has ended), else None."""
        left, which = self.time_left(sess)
        if sess.grace is not None:
            if time.monotonic() < sess.grace:
                return None
            self.call_refused(sess, "user")
            return err("LIMIT", self.allowance.reason(sess.meter, "user"))
        if left is None:
            return None
        if left <= 0:
            if which == "pool" and not sess.had_time:
                self.call_refused(sess, "pool")
            sess.ran_out = which
            return err("LIMIT", self.allowance.reason(sess.meter, which))
        sess.had_time = True
        sess.told = {t for t in sess.told if left <= t + 30}     # a limit that grew again (a new month) warns again
        due = [t for t in allowance.NOTICE_SECS if left <= t and t not in sess.told]
        if due:
            sess.told.update(due)
            sess.notes = [self.allowance.notice(sess.meter, which, left)]
        return None

    def time_due(self, sess):
        """Seconds until a metered connection's time should be looked at again: its next notice, its end or the
        end of its grace, and at most allowance.CHECK_SECS (other connections draw on the pool too)."""
        if sess.grace is not None:
            return max(0.0, sess.grace - time.monotonic())
        left, which = self.time_left(sess)
        if left is None:
            return allowance.CHECK_SECS
        mark = max([t for t in allowance.NOTICE_SECS if t < left and t not in sess.told] + [0])
        return min(allowance.CHECK_SECS, max(0.05, (left - mark) / self.allowance.rate(sess.meter, which)))

    def time_signed(self, sess):
        """After each request on a metered connection: a sign-in or a sign-out moves its charge to the player or
        off them. A player whose month is used up is told so with the reply and has GRACE_SECS left."""
        who = sess.player.name.lower() if sess.player else None
        if who == sess.meter.who:
            return
        self.allowance.sign(sess.meter, who)
        sess.grace = None
        if who is None:
            return
        left, which = self.time_left(sess)
        if left is not None and left <= 0 and which == "user":
            sess.grace = time.monotonic() + allowance.GRACE_SECS
            sess.notes = self.allowance.used_up(sess.meter)

    # ---- dial-in calls for the admin alerts (docs/alerts.md) ---------------------------------------------------
    @staticmethod
    def call_words(sess):
        """A call in words: "a call from 5551234 (V.34, 26400 bps)", "a call with no caller ID"."""
        one = allowance.WORDS[sess.cls][0]
        c = sess.call or {}
        rate = c.get("rate", "")
        how = [x for x in (c.get("modulation", ""), rate + " bps" if rate.isdigit() else rate) if x]
        who = " from %s" % c["caller"] if c.get("caller") else " with no caller ID"
        if not c.get("caller") and sess.source:
            who = " from %s" % sess.source
        return "a %s%s%s" % (one, who, " (%s)" % ", ".join(how) if how else "")

    def call_started(self, sess):
        if sess.call_noted:
            return
        sess.call_noted = True
        words = self.call_words(sess)
        self.alerts.event("call.started", "%s came in." % (words[:1].upper() + words[1:]),
                          "%s came in" % words, "")
        self.analytics.report("call.started", addr=sess.source)

    def call_ended(self, sess):
        """A call ends: its minutes, and who was signed in on it."""
        self.call_started(sess)
        secs = max(0.0, self.alerts.clock() - (sess.call_at if sess.call_at is not None else self.alerts.clock()))
        self.alerts.call(secs)
        self.analytics.report("call.ended", actor=sess.call_player, addr=sess.source,
                              minutes=round(secs / 60.0, 1))
        mins = "less than a minute" if secs < 30 else "%d minute%s" % (round(secs / 60.0),
                                                                       "" if round(secs / 60.0) == 1 else "s")
        who = " with %s signed in" % sess.call_player if sess.call_player else " with nobody signed in"
        why = {"call": ", because the call's own limit ran out", "user": ", because the player's month ran out",
               "pool": ", because the pool ran out"}.get(sess.ran_out, "")
        words = self.call_words(sess)
        self.alerts.event("call.ended", "%s ended after %s%s%s." % (words[:1].upper() + words[1:], mins, who, why),
                          "%s ended after %s" % (words, mins), "")

    def call_refused(self, sess, which):
        """A call is refused: the pool, or the player's month, was used up when it came or signed in."""
        _, kind = allowance.WORDS[sess.cls]
        call, user, pool = (n // 60 if n else 0 for n in self.allowance.limits(sess.cls))
        words = self.call_words(sess)
        if which == "pool":
            why = "the %spool's %d minutes for this month are used up" % (kind, pool)
            subject, key = "%s refused, the %spool is used up" % (allowance.WORDS[sess.cls][0], kind), "pool"
        else:
            name = sess.call_player or (sess.player.name if sess.player else "the player")
            why = "%s has used up the %d %sminutes of this month" % (name, user, kind)
            subject = "%s refused, %s has used up the month's %sminutes" % (allowance.WORDS[sess.cls][0], name, kind)
            key = "user " + name.lower()
        sess.ran_out = which
        self.alerts.event("call.refused", "%s was refused, because %s." % (words[:1].upper() + words[1:], why),
                          subject, key)

    def greeting(self):
        """PARLORNET/1, the server's name, AUTH=... SIGNUP=... CHAT=open|preset|off and LABEL=..., as fields of one
        line within the protocol's line limit: a long label is shortened or left out first, and CHAT is left out
        only when even it does not fit (the name is at most 32)."""
        fields = ["PARLORNET/%d" % VERSION, self.name] + self.auth.greeting()
        label = ""
        if fields[-1].startswith("LABEL="):
            label = fields.pop()[len("LABEL="):]
        chat = "CHAT=%s" % self.chat_mode()
        if len(TAB.join(fields + [chat])) <= MAXLINE:      # a field is never cut: it is there whole or left out
            fields.append(chat)
        room = MAXLINE - len(TAB.join(fields)) - len("\tLABEL=")
        if label and room >= 4:
            fields.append("LABEL=" + wire.text_in(label)[:room])
        return TAB.join(fields)[:MAXLINE]

    async def send(self, sess, lines):
        data = b"".join(l.encode("ascii", "replace") + sess.eol for l in lines)
        sess.writer.write(data)
        await sess.writer.drain()

    async def reply(self, sess, lines):
        """Send the reply to a request: whole, or its first part when the reply has a boundary in it (a list cut
        by rows) or does not fit the page the connection asked for (PAGE). The rest waits in sess.rest for the
        client's MORE (native.page)."""
        now, sess.rest = native.page(lines, sess.pag, sess.eol)
        await self.send(sess, now)

    # ---- request dispatch ---------------------------------------------
    # What each request takes (parlord/wire.py): the fields after its name, its options and its words.
    SPECS = {
        "SIGNIN": wire.Spec(1, 1, ("caps", "key", "password")), "REGISTER": wire.Spec(1, 1, ("caps",)),
        "ANSWER": wire.Spec(1, 2), "SESSION": wire.Spec(1, 1),
        "SOURCE": wire.Spec(1, 1, ("kind", "gateway", "caller", "dialed", "modulation", "rate", "up")),
        "IDENTIFY": wire.Spec(0, 2), "SIGNOUT": wire.Spec(0, 1), "PASSWORD": wire.Spec(), "KEY": wire.Spec(1, 2),
        "BYE": wire.Spec(), "STOP": wire.Spec(), "MORE": wire.Spec(), "GET": wire.Spec(1, 1), "GAMES": wire.Spec(),
        "RULES": wire.Spec(2, 2), "SERVICES": wire.Spec(), "TIME": wire.Spec(), "TOP": wire.Spec(0, 1, ("game",)),
        "LIST": wire.Spec(words=("open", "playing", "mine", "clients", "all"),
                          opts=("game", "player", "table", "tag", "wait", "rows", "fields")),
        "INVITATIONS": wire.Spec(0, 0, ("tag", "wait", "rows")),
        "WHO": wire.Spec(0, 0, ("prefix", "rows", "count", "tag", "wait")),
        "EVENTS": wire.Spec(2, 2, ("kinds", "flags", "wait")), "PROFILE": wire.Spec(0, 3), "PREFS": wire.Spec(1, 3),
        "FEED": wire.Spec(0, 2), "NEW": wire.Spec(2, 2, free=True), "JOIN": wire.Spec(1, 2), "LEAVE": wire.Spec(1, 1),
        "WATCH": wire.Spec(1, 1), "INVITE": wire.Spec(2, 3), "UNINVITE": wire.Spec(2, 2),
        "MOVE": wire.Spec(2, None), "CHECK": wire.Spec(2, None), "UNDO": wire.Spec(1, 2), "END": wire.Spec(1, 2),
        "RESIGN": wire.Spec(1, 2), "CHAT": wire.Spec(2, 2), "CHATMODE": wire.Spec(), "COMMAND": wire.Spec(1, 3),
        "ACTIVITY": wire.Spec(), "REPORT": wire.Spec(1, 4), "REPORTTEXT": wire.Spec(1, 1), "IGNORE": wire.Spec(1, 2),
        "PAGE": wire.Spec(1, 1), "SERVICE": wire.Spec(3, 4), "NOTICES": wire.Spec(0, 2), "TABLEDATA": wire.Spec(2, 4),
        "INTEGRITY": wire.Spec(3, 3), "ANALYTICS": wire.Spec(1, 2),
    }

    async def dispatch(self, sess, line):
        """Run one request line (without its line ending) -> the lines of the reply, the last one final."""
        try:
            verb, fields = wire.split_request(line)
        except wire.Refused as e:
            return e.lines
        fn = getattr(self, "cmd_" + verb.lower(), None) if verb.isalpha() else None
        spec = self.SPECS.get(verb)
        if sess.cls == allowance.DIALIN and not sess.call_noted and verb != "SOURCE":
            self.call_started(sess)
        if fn is None or spec is None:
            return [err("UNKNOWN", "there is no such request")]
        ended, player = self.accounts.current(sess)       # every request asks the accounts component
        if player is not sess.player:
            if sess.player:
                sess.player.conns -= 1
            sess.player = player
            sess.signed_in = time.monotonic() if player else None
            if not player:
                sess.signed_out = time.monotonic()
            if player:
                player.conns += 1
        if ended:
            return [err("SIGNEDOUT", "your session has ended. Sign in again.")]
        if verb not in SIGNIN_VERBS and sess.player is None:
            return [err("NOHELO", "sign in first")]
        try:
            pos, opts = wire.read_fields(spec, fields)
        except wire.Refused as e:
            return e.lines
        out = await fn(sess, pos, opts)
        if sess.player is not None and (verb in ACTIVE_VERBS or (verb in ("PROFILE", "PREFS") and pos[:1] and
                                                                  pos[0].upper() in ("SET", "DELETE"))):
            sess.player.active = time.time()
        return out

    def table_for(self, pos):
        if not pos or not pos[0]:
            return None, [err("SYNTAX", "give a table id")]
        t = self.tables.get(pos[0])
        if t is None:
            return None, [err("NOTABLE", "there is no such table")]
        return t, None

    @staticmethod
    def caps_of(opts):
        """The step kinds the caps= option names, as CAN_KINDS words, or None when it names a letter that is not one."""
        text = opts.get("caps")
        if text is None:
            return None, False
        kinds = {CAPS_LETTERS.get(c) for c in text.lower()}
        if not text or len(text) > 5 or None in kinds:
            return None, True
        return frozenset(kinds), False

    async def cmd_signin(self, sess, pos, opts, mode="signin"):
        """SIGNIN name [caps=kinds] [key=key] [password=text]: sign in (an unknown name is ERROR NOPLAYER). A key
        answers the password question at once, and the password does, when the sign-in asks for one. Both together:
        the key first, the password when the key is refused. A key or a password is never logged, never stored
        in a record and never in a reply. Under sign-in none they are ignored."""
        if sess.player:
            return [err("STATE", "you are already signed in")]
        name = pos[0]
        if not NAME_RE.match(name):
            return [err("SYNTAX", "a name is letters, digits, - and _ up to 12")]
        kinds, bad = self.caps_of(opts)
        if bad:
            return [err("SYNTAX", "caps is some of t, s, y, i and m")]
        key, password = opts.get("key"), opts.get("password")
        if key is not None and not WORD_RE.match(key):
            return [err("SYNTAX", "a key is 1 to 22 letters, digits, - and _")]
        if password is not None and not 0 < len(password) <= auth_module.PW_MAX:
            return [err("SYNTAX", "a password is at most %d characters" % auth_module.PW_MAX)]
        if mode == "signup" and (key is not None or password is not None):
            return [err("BADOPT", "REGISTER takes caps only")]
        if kinds is not None:
            sess.can = kinds
        full = self.server_full(name)
        if full:
            return [full]
        if mode == "signin" and self.auth.signin.name == "none":
            key = password = None
        r = await self.accounts.begin(sess, name, mode)
        if mode == "signin" and r[0] == "ask":
            if key is not None and r[1] == "password":
                r2 = await self.accounts.answer(sess, "key", key)
                if r2[0] == "err" and r2[1] == "NOKEY" and password is not None:
                    r = await self.accounts.begin(sess, name, mode)      # the key is refused: the password next
                else:
                    r = r2
            if password is not None and r[0] == "ask" and (r[4] if len(r) > 4 else {}).get("cred"):
                r = await self.accounts.answer(sess, r[1], password)
        return self.signed(sess, r)

    async def cmd_register(self, sess, pos, opts):
        """REGISTER name [caps=kinds]: sign up (a taken name is ERROR NAMEINUSE)."""
        return await self.cmd_signin(sess, pos, opts, "signup")

    async def cmd_source(self, sess, pos, opts):
        """SOURCE address [kind=...] [gateway=...] [caller=...] [dialed=...] [modulation=...] [rate=...] [up=...]
        (extension channel only, before signing in; docs/protocol.md, Dial-in gateways).
            SOURCE addr                       the address of the client this connection serves, for the per-address
                                              limits on sign-up and mail. The public port uses the connection's own
            SOURCE addr kind=dialin gateway=g up=secs
                                              this connection carries a call from the gateway at g, up for secs
                                              seconds: the dial-in class, metered. Only the dial-in extension may say
                                              it, and g must be in dialin.gateways (ERROR GATEWAY)
            SOURCE addr kind=dialin gateway=g the check alone: OK token when g is a listed gateway. The token goes in
                                              the TLV 0xE5 of the PROXY header of a call the extension passes to the
                                              public port, and works once
            SOURCE addr caller=... dialed=... the call's details, after the call is set up"""
        if not sess.frontend:
            return [err("NOTFRONTEND", "SOURCE is only for server extensions")]
        if sess.player or sess.pending:
            return [err("STATE", "SOURCE comes before SIGNIN")]
        address = pos[0]
        if not SRC_RE.match(address) or source_key(address) is None:
            return [err("SYNTAX", "SOURCE address")]
        kind, details = opts.get("kind"), {k: opts[k] for k in DIAL_TEXT if k in opts}
        up, gateway = opts.get("up"), opts.get("gateway")
        if kind is None and gateway is None and up is None and not details:
            sess.source = source_key(address)
            return [ok()]
        if sess.frontend != DIALIN_EXTENSION:
            return [err("NOTFRONTEND", "this form of SOURCE is only for the dial-in extension")]
        if kind not in (None, "dialin"):
            return [err("SYNTAX", "kind is dialin")]
        if kind is None:
            if sess.cls != allowance.DIALIN:
                return [err("STATE", "the call's kind comes first")]
            for k, v in details.items():
                sess.call[k] = "".join(c for c in wire.text_in(v) if " " <= c <= "~")[:native.TLV_TEXT]
            return [ok()]
        gw = as_ip(gateway or address)
        if gw is None or (gateway is not None and not SRC_RE.match(gateway)):
            return [err("SYNTAX", "gateway is an address")]
        if not self.allowance.trusted(gw):
            return [err("GATEWAY", "not a dial-in gateway")]
        if up is None:
            return [ok(self.dial_token(address))]
        if not up.isdigit() or len(up) > 9:
            return [err("SYNTAX", "up is a number of seconds")]
        if sess.cls != allowance.DEFAULT or sess.meter is not None:
            return [err("STATE", "this connection carries a call already")]
        sess.cls, sess.call = allowance.DIALIN, {}
        sess.source = source_key(address)
        sess.call_at = self.alerts.clock() - min(int(up), allowance.PRIOR_MOST)
        sess.meter = self.allowance.open(allowance.DIALIN, int(up))
        for k, v in details.items():
            sess.call[k] = "".join(c for c in wire.text_in(v) if " " <= c <= "~")[:native.TLV_TEXT]
        return [ok()]

    async def cmd_session(self, sess, pos, opts):
        """Resume a session (extension channel only)."""
        if sess.player:
            return [err("STATE", "you are already signed in")]
        return self.signed(sess, self.accounts.resume(sess, pos[0]), active=False)    # resuming is not activity

    async def cmd_signout(self, sess, pos, opts):
        """End this session, or with 'all' every session of the player."""
        if pos and pos[0].lower() != "all":
            return [err("SYNTAX", "SIGNOUT [all]")]
        r = self.accounts.sign_out(sess, everywhere=bool(pos))
        if sess.player:
            sess.player.conns -= 1
            sess.player = None
        sess.signed_in, sess.signed_out = None, time.monotonic()    # signing out ends the time signed in
        return [err(r[1], r[2])] if r[0] == "err" else [ok(*r[2])]

    async def cmd_get(self, sess, pos, opts):
        """GET name: a named text, motd or terms (text_lines), as TEXT lines (TEXT alone for a blank one, so no
        line is over MOTD_WIDTH characters of text), then OK; just OK when the server has no such text. A long
        text is cut like any long reply (PAGE, MORE). Allowed before signing in."""
        if pos[0].lower() not in TEXT_NAMES:
            return [err("SYNTAX", "GET %s" % "|".join(TEXT_NAMES))]
        return [wire.join("TEXT", l) if l else "TEXT" for l in self.text_lines(pos[0].lower())] + [ok()]

    async def cmd_time(self, sess, pos, opts):
        """TIME: how long the player has been signed in and the server's time, for a client with no clock of
        its own: TIME secs now left= call= month=, then OK. No database, and not activity (dispatch, ACTIVE_VERBS)."""
        now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        parts = self.allowance.parts(sess.meter) if sess.meter is not None else {}
        left = min(parts.values()) if parts else None
        say = lambda secs: "unl" if secs is None else str(secs)      # noqa: E731
        return [wire.join("TIME", self.connected_secs(sess), now, "left=" + say(left), "call=" + say(parts.get("call")),
                          "month=" + say(parts.get("user"))), ok()]

    @staticmethod
    def connected_secs(sess):
        """TIME's secs, whole seconds: how long the player has been signed in, and 0 before signing in. On
        the public port that counts from this connection's sign-in. On the extension channel a server
        extension may serve one player over many connections (the web opens one for every page and resumes
        the session with SESSION), so it counts from the session's start, the sign-in on that server extension."""
        if not sess.player:
            return 0
        rec = sess.signin
        if sess.frontend and rec is not None and rec.hash is not None:
            start = rec.since
        else:
            start = sess.signed_in or time.monotonic()
        return max(0, int(time.monotonic() - start))

    # ---- services: what each connected server extension serves (SERVICE, SERVICES) ------------------
    # docs/protocol.md, Services; docs/design/protocol-declarations.md
    @staticmethod
    def _printable(text, most):
        return 0 < len(text) <= most and all(" " <= c <= "~" for c in text)

    async def anl_body(self, sess, n, most):
        """The n bytes that follow an ANALYTICS request line: the bytes, or the ERROR line when they are too many or
        do not come (the connection then closes, since the stream is out of step)."""
        if n > most:
            sess.closing = True
            return [err("TOOLONG", "at most %d bytes" % most)]
        try:
            return await asyncio.wait_for(sess.reader.readexactly(n), 10) if n else b""
        except (asyncio.TimeoutError, asyncio.IncompleteReadError):
            sess.closing = True
            return [err("SYNTAX", "the %d bytes did not come" % n)]

    async def cmd_analytics(self, sess, pos, opts):
        """ANALYTICS (extension channel only; docs/protocol.md, Analytics): analytics events.
            ANALYTICS bytes        the bytes after the line are events, one JSON object per line: a batch from
                                   any server extension. OK accepted refused. The core queues what it accepts.
            ANALYTICS GET [most]   (the analytics extension only) the queued events, at most most (100), each as
                                   ANALYTICS json, ANALYTICS CLEAR when the operator asked for the database to be
                                   cleared, and ANALYTICS FORGET name for each account deleted since the last
                                   request (the extension replaces the name by "unknown" as the actor of the
                                   events it keeps); then OK count dropped
            ANALYTICS STAT bytes   (the analytics extension only) the extension's status as a JSON object in
                                   the bytes after the line. OK since want: the start of the period the next daily
                                   summary covers, for the digest the status may carry, and 1 when the digest
                                   is wanted now because the summary is due soon"""
        if not sess.frontend:
            return [err("NOTFRONTEND", "ANALYTICS is only for server extensions")]
        sub = pos[0].upper()
        if len(pos) == 1 and re.match(r"^[0-9]{1,6}\Z", sub):
            body = await self.anl_body(sess, int(sub), analytics.BATCH_BYTES)
            if isinstance(body, list):
                return body
            return [ok(*self.analytics.ingest(body.decode("ascii", "replace").split("\n")))]
        if sub in ("GET", "STAT") and sess.frontend != analytics.ANALYTICS_EXTENSION:
            return [err("NOTFRONTEND", "ANALYTICS %s is only for the analytics extension" % sub)]
        if sub == "GET" and len(pos) <= 2 and (len(pos) == 1 or pos[1].isdigit()):
            most = max(1, min(int(pos[1]) if len(pos) > 1 else 100, analytics.BATCH_EVENTS))
            events, dropped = self.analytics.take(most)
            out = [wire.join("ANALYTICS", json.dumps(e, separators=(",", ":"))) for e in events]
            if self.analytics.take_clear():
                out.append(wire.join("ANALYTICS", "CLEAR"))
            out += [wire.join("ANALYTICS", "FORGET", name) for name in self.analytics.take_forget()]
            return out + [ok(len(events), dropped)]
        if sub == "STAT" and len(pos) == 2 and re.match(r"^[0-9]{1,6}\Z", pos[1]):
            body = await self.anl_body(sess, int(pos[1]), analytics.STATUS_BYTES)
            if isinstance(body, list):
                return body
            try:
                status = json.loads(body.decode("ascii", "replace"))
                if not isinstance(status, dict):
                    raise ValueError
            except (ValueError, RecursionError):
                return [err("SYNTAX", "the status is a JSON object")]
            self.analytics.keep_status(status)
            return [ok(self.analytics.digest_since(), int(self.analytics.digest_wanted()))]
        return [err("SYNTAX", "ANALYTICS bytes, ANALYTICS GET [most] or ANALYTICS STAT bytes")]

    async def cmd_service(self, sess, pos, opts):
        """SERVICE key port name [description] (extension channel only): this connection serves the protocol key
        on the public port port, under name. SERVICES lists it for as long as the connection is open. Declaring a
        key again replaces its port and name and keeps its description. A description that does not fit the line
        with the name goes in a request of its own, SERVICE key, an empty port, an empty name and the description,
        which changes nothing else."""
        if not sess.frontend:
            return [err("NOTFRONTEND", "SERVICE is only for server extensions")]
        key, port, name = pos[0], pos[1], pos[2]
        desc = pos[3] if len(pos) > 3 else None
        if not PROTO_KEY_RE.match(key) or key in (SERVICE_DOCS, SERVICE_TERMS, SERVICE_AGREE):
            return [err("SYNTAX", "a key is an upper-case letter and up to 11 upper-case letters, digits, / and -")]
        first = not self.declaring(sess.frontend)
        mine = self.protocols.setdefault(sess, {})
        have = mine.get(key)
        if (not port or not name) and have is None:
            return [err("NOPROTO", "declare the service with its port and name first")]
        if port and (not re.match(r"^[0-9]{1,5}\Z", port) or not 0 < int(port) < 65536):
            return [err("SYNTAX", "a port is 1 to 65535")]
        if name and not self._printable(name, PROTO_NAME_LEN):
            return [err("SYNTAX", "a name is 1 to %d printable characters" % PROTO_NAME_LEN)]
        if desc is not None and desc != "" and not self._printable(wire.text_in(desc), PROTO_DESC_LEN):
            return [err("SYNTAX", "a description is 1 to %d printable characters" % PROTO_DESC_LEN)]
        if have is None and len(mine) >= PROTO_PER_CONN:
            return [err("LIMIT", "at most %d services a connection" % PROTO_PER_CONN)]
        old = have or [0, "", ""]
        mine[key] = [int(port) if port else old[0], name or old[1], (wire.text_in(desc) if desc else old[2])]
        if first:
            self.alerts.extension(sess.frontend, True)
        return [ok()]

    def drop_protocols(self, sess):
        """A connection closed: what it declared is not listed any more."""
        if self.protocols.pop(sess, None) is not None and not self.declaring(sess.frontend):
            self.alerts.extension(sess.frontend, False)

    def declaring(self, name):
        """Whether a connection of the server extension name has declared a service and is still open."""
        return any(s.frontend == name for s in self.protocols)

    def protocol_list(self):
        """[(key, port, name, description)]: the core's own PARLORNET/1 on the public port, and every service a
        connected server extension declared, by port and then key, each key and port once (two connections
        declaring the same one: the first, or the first with a description)."""
        out = {}
        if self.public_port:
            out[(NATIVE_PROTOCOL[0], self.public_port)] = NATIVE_PROTOCOL[1:]
        for decl in list(self.protocols.values()):
            for key, (port, name, desc) in decl.items():
                if (key, port) not in out or (desc and not out[(key, port)][1]):
                    out[(key, port)] = (name, desc)
        return [(k, p, n, d) for (k, p), (n, d) in sorted(out.items(), key=lambda kv: (kv[0][1], kv[0][0]))]

    def terms_info(self):
        """The terms page for the agreement step (parlord/agreement.py): (it exists, its address, a short hash of
        its text, and a function that gives the page's text as lines when the core has it, else None). The core
        reads the page itself (--terms), so it knows the page, hashes it and builds the address."""
        title, body = sitetext.split_title(self.default_terms)
        if not title:
            return (False, "", "", None)
        return (True, self.terms_url(), sitetext.terms_hash(title, body), lambda: self.text_lines("terms"))

    def terms_page_missing(self):
        """True when the core has no terms and privacy page. The admin menus say so, and so can a summary for the
        operator."""
        return not sitetext.split_title(self.default_terms)[0]

    def terms_url(self):
        """The terms and privacy page's address, in the web site's address (the {web} placeholder), or "" when
        the core has no page or the web site has no address."""
        web = self.site_values().get("web", "") if not self.terms_page_missing() else ""
        url = web.rstrip("/") + "/" + TERMS_PATH if web else ""
        return url if len("SERVICE\tTERMS\t0\t" + url) <= MAXLINE else ""

    async def cmd_services(self, sess, pos, opts):
        """What this server speaks and serves now, as SERVICE key port name [description] lines, then OK. The
        reserved keys come first: DOCS (the documentation site, unless the operator cleared it), TERMS (the terms
        and privacy page, while the server has one) and AGREE (while sign-up asks the agreement question). Each
        has the port 0, and the address or the question as its name. A description is left out when the line
        would not fit. Allowed before signing in."""
        out = []
        url = self.docs_url()
        if url:
            out.append(wire.join("SERVICE", SERVICE_DOCS, 0, url))
        if self.terms_url():
            out.append(wire.join("SERVICE", SERVICE_TERMS, 0, self.terms_url()))
        ag = self.accounts.agreement()
        if ag:
            out.append(wire.join("SERVICE", SERVICE_AGREE, 0, ag.token()))
        for key, port, name, desc in self.protocol_list():
            line = wire.join("SERVICE", key, port, name)
            if desc and len(line) + 1 + len(desc) <= MAXLINE:
                line += TAB + desc
            out.append(line)
        return out + [ok()]

    async def cmd_answer(self, sess, pos, opts):
        """The answer to an ASK: sign-in, sign-up, or a password change. The value is one field as typed (a
        password may hold spaces)."""
        field = pos[0].lower()
        if field == "key":
            return [err("SYNTAX", "a key is given with SIGNIN key=")]
        if len(pos) == 1:
            if field != "agree":
                return [err("SYNTAX", "ANSWER field value")]
            return self.signed(sess, await self.accounts.answer(sess, "agree", ""))     # an empty answer
        return self.signed(sess, await self.accounts.answer(sess, field, pos[1][:64]))

    async def cmd_password(self, sess, pos, opts):
        """Change the password (sign-in password): the server asks for the current
        one, a new one and the new one again."""
        return self.signed(sess, self.accounts.change(sess))

    def signed_in(self, p):
        """Signed in now: a live connection on any frontend, or a session that has not ended (a web session)."""
        return p.conns > 0 or bool(self.accounts.by_player.get(p.name.lower()))

    def server_full(self, name):
        """ERROR BUSY when players.online_max players are signed in and name is not one of them; else None.
        Bots neither count nor are refused."""
        if bots.is_name(name):
            return None
        p = self.players.get(name.lower())
        if p is not None and self.signed_in(p):
            return None
        most = self.limit("players.online_max")
        n = sum(1 for q in self.players.values() if not bots.is_bot(q) and self.signed_in(q))
        if n < most:
            return None
        return err("BUSY", "wait=60 the parlor is full (%d players). Try again later." % most)

    def signed(self, sess, r, active=True):
        if r[0] == "ask":
            field, label, secret = r[1:4]
            extra = r[4] if len(r) > 4 else {}
            out = [wire.join("TEXT", l) if l else "TEXT" for l in extra.get("text", [])]    # a long text: a paging client's
            out += [wire.join("INFO", l) if l else "INFO"
                    for l in wrap(extra.get("info", []) + extra.get("note", []), wire.TEXTLINE - len("INFO\t"))]
            flags = [f for f, on in (("secret", secret), ("yn", extra.get("yn")), ("cred", extra.get("cred")),
                                     ("new", extra.get("new"))) if on]
            return out + [wire.join("ASK", field, label, *flags)[:MAXLINE]]
        if r[0] == "err":
            return [err(r[1], r[2])]
        if r[0] == "done":
            return [ok()]
        sess.player = r[1]
        sess.signed_in = time.monotonic()
        sess.player.conns += 1
        self.alerts.seen(sess.player)
        if sess.cls == allowance.DIALIN and not bots.is_bot(sess.player):
            sess.call_player = sess.player.name
        if active:
            sess.player.active = time.time()    # signing in is activity
        return [ok(*r[2])]

    # ---- staying signed in: sign-in keys (KEY; docs/protocol.md, Staying signed in) ------------------
    async def cmd_key(self, sess, pos, opts):
        """KEY NEW [label]: a sign-in key for this computer, right after signing in with the password: OK key.
        KEY LIST: the player's keys, KEY n made used here|- label lines, then OK count. KEY DELETE: forget this
        session's key; KEY DELETE n: a listed one; KEY DELETE all: every one. OK count. The key is a credential:
        it is on the OK line once and nowhere else, and it is never logged."""
        sub = pos[0].upper()
        if sub == "NEW" and len(pos) <= 2:
            label = clean_claim(pos[1] if len(pos) > 1 else "", KEY_LABEL_LEN)
            r = self.accounts.key_issue(sess, label or sess.mach or sess.prog or "unnamed")
            return [err(r[1], r[2])] if r[0] == "err" else [ok(r[1])]
        if sub == "LIST" and len(pos) == 1:
            rows = self.accounts.key_list(sess)
            day = lambda at: time.strftime("%Y-%m-%d", time.gmtime(at))     # noqa: E731
            return [wire.join("KEY", n, day(made), day(used), "here" if here else "-", label)
                    for n, made, used, here, label in rows] + [ok(len(rows))]
        if sub == "DELETE" and len(pos) <= 2:
            which = pos[1].lower() if len(pos) > 1 else None
            if which is not None and which != "all":
                if not re.match(r"^[0-9]{1,9}\Z", which):
                    return [err("SYNTAX", "KEY DELETE, KEY DELETE n or KEY DELETE all")]
                which = int(which)
            r = self.accounts.key_forget(sess, which)
            return [err(r[1], r[2])] if r[0] == "err" else [ok(r[1])]
        return [err("SYNTAX", "KEY NEW [label], KEY LIST, KEY DELETE, KEY DELETE n or KEY DELETE all")]

    # ---- cut replies (PAGE, MORE; docs/protocol.md, Paged replies) ----------------------------------------
    async def cmd_page(self, sess, pos, opts):
        """PAGE bytes (the public port only): the most bytes a part of any reply may hold on this connection, each
        line counted with its line ending. Any number from 1 to 65535 is valid, and PAGE 0 turns paging off. A
        part holds at least one whole line."""
        if sess.frontend:
            return [err("NOTPUBLIC", "PAGE is only for the public port")]
        n = int(pos[0]) if re.match(r"^[0-9]{1,5}\Z", pos[0]) else -1
        if not 0 <= n <= native.PAG_MAX:
            return [err("SYNTAX", "PAGE 0, or PAGE bytes from 1 to %d" % native.PAG_MAX)]
        sess.pag = n
        return [ok()]

    async def cmd_more(self, sess, pos, opts):
        """MORE: the next part of the reply that waits (serve_conn keeps it for MORE alone), or ERROR STATE when
        nothing waits."""
        rest, sess.rest = sess.rest, None
        return rest if rest else [err("STATE", "no reply is waiting for MORE")]

    async def cmd_stop(self, sess, pos, opts):
        """STOP: cancel a wait or a long reply that is outstanding. By the time this request runs, the wait it ended
        has answered, so the reply is OK, and it is OK also when nothing is outstanding."""
        sess.rest = None
        return [ok()]

    async def cmd_bye(self, sess, pos, opts):
        sess.closing = True
        return [ok()]

    async def cmd_games(self, sess, pos, opts):
        out = []
        offered = self.offered()
        for key, p in self.plugins.items():
            i = p.info
            for rules in i["rules"]:
                if "%s:%s" % (key, rules) not in offered:
                    continue
                out.append(wire.join("GAME", key, rules, wire.text_in(i["name"]), i["min"], i["max"],
                                     *[",".join(i["flags"])] if i.get("flags") else []))
        return out + [ok()]

    async def cmd_rules(self, sess, pos, opts):
        """RULES type rules: the static data of a ruleset without a table, as RULE lines, the lines that the first
        event of a table at that ruleset has (docs/protocol.md). Nothing but OK for a game that has none."""
        key = pos[0] if "/" in pos[0] else pos[0] + "/1"
        plugin = self.plugins.get(key)
        offered = self.offered()
        if plugin is None or not any(o.startswith(key + ":") for o in offered):
            return [err("NOGAME", "this parlor does not host that game")]
        if "%s:%s" % (key, pos[1]) not in offered:
            return [err("NORULES", "unknown ruleset")]
        lines = await self.static_data(plugin, pos[1], plugin.info["min"], {})
        return [wire.join("RULE", *l.split(TAB)) for l in lines] + [ok()]

    async def static_data(self, plugin, rules, players, options):
        """A ruleset's static data as lines (TAB joined): the plugin's geometry request when its info says it has
        one, else the geometry lines its view gives for a new game of the ruleset. [] when there are none or
        the plugin gives an error."""
        if plugin.info.get("geometry"):
            r = await plugin.call({"op": "geometry", "rules": rules, "players": players, "options": options})
            lines = r.get("geometry") if isinstance(r, dict) and "error" not in r else None
        else:
            n = await plugin.call({"op": "new", "rules": rules, "players": players, "options": options, "seed": 0})
            if not isinstance(n, dict) or "error" in n:
                return []
            r = await plugin.call({"op": "view", "rules": rules, "state": n["state"], "seat": -1})
            lines = r.get("geometry") if isinstance(r, dict) and "error" not in r else None
        return [self.field_line(l) for l in lines] if isinstance(lines, list) else []

    @staticmethod
    def field_line(fields):
        """A plugin's line, a list of strings, as a TAB-joined line. Each element is external text, so a TAB in it
        becomes four spaces, and anything that is not a string is taken as its text."""
        if isinstance(fields, str):
            fields = [fields]
        return wire.join(*[wire.printable_field(x) for x in fields])

    # ---- lists: LIST, INVITATIONS, WHO (docs/design/slow-lines.md) --------------------------------------------
    TABLE_COLUMNS = ("id", "game", "rules", "fill", "status", "names", "turn", "vis", "bot", "integrity")

    def table_columns(self, t):
        """The columns of a TABLE line by name. A keyed column that does not apply is None."""
        b = bots.seats(self.players, t.seats)
        return {"id": t.id, "game": "%s/%d" % (t.type, t.ver), "rules": t.rules,
                "fill": "%d/%d" % (sum(1 for s in t.seats if s), len(t.seats)), "status": t.status,
                "names": ",".join(s or "-" for s in t.seats), "turn": "turn=%d" % t.turn_secs,
                "vis": "vis=private" if t.vis == "private" else None,
                "bot": "bot=" + ",".join(map(str, b)) if b else None,
                "integrity": "integrity=false" if t.no_integrity is not None else None}

    def tab_line(self, t, fields=None):
        cols = self.table_columns(t)
        return wire.join("TABLE", *[cols[f] for f in (fields or self.TABLE_COLUMNS) if cols[f] is not None])

    def list_records(self, sess):
        """The record of each list query this session made (an ordered dict, the oldest first). On the extension
        channel they belong to the session, so a page that opens a new connection for each request finds them."""
        if sess.signin is not None:
            return sess.signin.list_records
        if not hasattr(sess, "list_records"):
            sess.list_records = {}
        return sess.list_records

    @staticmethod
    def chunk(rows, tag, first, size):
        """Rows (each a list of lines) as one reply of parts: the first holds first rows and the line TAG, the
        next ones size rows each, and each part but the last ends with MORE n, n being the rows left."""
        out, i, cut = [], 0, first
        while True:
            for group in rows[i:i + cut]:
                out += group
            if i == 0 and tag is not None:
                out.append(wire.join("TAG", tag))
            i += cut
            if i < len(rows):
                out.append(wire.join("MORE", len(rows) - i))
                cut = size
            else:
                return out + [ok()]

    async def tagged(self, sess, opts, key, make, first, size, hashed=None):
        """The reply of a list request. make() -> the rows, each a list of lines. A request with tag=n answers
        OK = when the list is the one the client holds, and with wait=secs it holds the request until the list
        changes, the time is up or the client sends another line. The reply ends with TAG n, the number to send
        next time. hashed(rows) gives what the comparison covers, which leaves out what changes with the clock.
        first may be a function of the rows (the size of the first part)."""
        tag = wire.number(opts["tag"], 0, 65535) if "tag" in opts else None
        wait = wire.number(opts["wait"], 1, Limits.wait_max) if "wait" in opts else None
        if ("tag" in opts and tag is None) or ("wait" in opts and wait is None):
            return [err("SYNTAX", "tag is 0 to 65535 and wait is 1 to %d" % Limits.wait_max)]
        if wait and tag is None:
            return [err("SYNTAX", "wait needs a tag")]
        records = self.list_records(sess)
        until = time.monotonic() + (wait or 0)
        while True:
            rows = make()
            digest = zlib.crc32(repr((hashed or (lambda r: r))(rows)).encode())
            rec = records.pop(key, None)
            if rec is not None and rec[1] == digest and tag == rec[0]:
                records[key] = rec
                left = until - time.monotonic()
                if wait and left > 0 and not self.interrupted(sess):
                    await self.sleep_for_change(sess, min(Limits.list_poll_secs, left))
                    continue
                return [ok("=")]
            counter = 1 if rec is None else (rec[0] + 1) % 65536
            records[key] = (counter, digest)
            while len(records) > Limits.list_records:
                del records[next(iter(records))]
            return self.chunk(rows, counter, first(rows) if callable(first) else first, size)

    LIST_SYNTAX = "LIST [open|playing] [mine] [clients] [game=type] [player=name] [table=id] [tag= wait= rows= fields=]"

    async def cmd_list(self, sess, pos, opts):
        """The tables open or playing that the asker may see (docs/protocol.md, LIST), filtered by the words and
        options given: open or playing, mine (seated, invited or the creator), game=type[/ver], player=name (seated
        there; a private table only if the asker is seated too), table=id. First the asker's own tables and
        invitations, all of them; then the others, open ones newest first, then games being played newest
        first. The first part holds the asker's own and lists.max of the others (rows=n: n rows), and MORE n
        asks for the next part. all (the extension channel only) lists every one of the others at once.
        fields=a,b,c chooses the columns of a TABLE line."""
        me = sess.player.name
        key = me.lower()
        status = None
        mine = every = clients = False
        for a in pos:
            low = a.lower()
            if low in ("open", "playing") and status is None:
                status = low
            elif low == "mine":
                mine = True
            elif low == "clients" and not clients:
                clients = True
            elif low == "all":
                if sess.frontend is None:
                    return [err("NOTFRONTEND", "LIST all is only for server extensions")]
                every = True
            else:
                return [err("SYNTAX", self.LIST_SYNTAX)]
        game = opts["game"].lower() if opts.get("game") else None
        who = opts["player"].lower() if "player" in opts else None
        tid = opts.get("table")
        if (who is not None and not NAME_RE.match(who)) or (tid is not None and not tid.isdigit()) \
                or ("game" in opts and not game):
            return [err("SYNTAX", self.LIST_SYNTAX)]
        fields = None
        if "fields" in opts:
            fields = opts["fields"].split(",")
            if not fields or any(f not in self.TABLE_COLUMNS for f in fields):
                return [err("SYNTAX", "fields are some of %s" % ",".join(self.TABLE_COLUMNS))]
        rows_n = wire.number(opts["rows"], 1, self.limit("lists.max")) if "rows" in opts else None
        if "rows" in opts and rows_n is None:
            return [err("SYNTAX", "rows is 1 to %d" % self.limit("lists.max"))]
        own_count = [0]

        def make():
            own, others = [], []
            for t in self.tables.values():
                if t.status == "done" or not self.sees(t, me) or (tid is not None and t.id != tid):
                    continue
                if (status and t.status != status) or (game and game not in (t.type, "%s/%d" % (t.type, t.ver))):
                    continue
                seated = any(s and s.lower() == key for s in t.seats)
                if who is not None and (not any(s and s.lower() == who for s in t.seats)
                                        or (t.vis == "private" and not seated)):
                    continue
                is_mine = seated or self.invite_shown(t, key) is not None or t.owner.lower() == key
                if mine and not is_mine:
                    continue
                (own if is_mine else others).append(t)
            own.sort(key=lambda t: int(t.id))
            others.sort(key=lambda t: (t.status != "open", -int(t.id)))
            own_count[0] = len(own)
            rows = []
            for t in own + others:
                group = [self.tab_line(t, fields)]
                if clients and self.clients_visible(sess, t):   # what each seated player plays with
                    group += self.client_lines(t)
                rows.append(group)
            return rows
        most = self.limit("lists.max")
        if every:
            first = size = 1 << 30
        elif rows_n:
            first = size = rows_n
        else:
            first, size = (lambda rows: own_count[0] + most), most
        qkey = ("LIST", status, mine, clients, game, who, tid, opts.get("fields"), every)
        return await self.tagged(sess, opts, qkey, make, first, size)

    async def cmd_invitations(self, sess, pos, opts):
        """This player's invitations, as INVITATION lines (tag=, wait= and rows= as for LIST)."""
        key = sess.player.name.lower()
        rows_n = wire.number(opts["rows"], 1, self.limit("lists.max")) if "rows" in opts else None
        if "rows" in opts and rows_n is None:
            return [err("SYNTAX", "rows is 1 to %d" % self.limit("lists.max"))]

        def make():
            out = []
            for t in sorted(self.tables.values(), key=lambda t: (len(t.id), t.id)):
                inv = self.invite_shown(t, key)
                if inv and t.status == "open":
                    out.append([wire.join("INVITATION", t.id, "%s/%d" % (t.type, t.ver), t.rules, inv["from"], t.status,
                                          *(["seat=%d" % inv["seat"]] if inv["seat"] >= 0 else []))])
            return out
        size = rows_n or self.limit("lists.max")
        return await self.tagged(sess, opts, ("INVITATIONS",), make, size, size)

    def presence_idle(self):
        """presence.idle: seconds without activity after which a player is no longer online."""
        try:
            return max(1.0, float(self.settings.get("presence.idle", Limits.presence_idle)))
        except ValueError:
            return float(Limits.presence_idle)

    def online(self, p, now=None):
        """Online: signed in (a live connection on any frontend, or a web session not ended) and active in
        the last presence.idle seconds (ACTIVE_VERBS, signing in). A bot is online while it is connected."""
        if p is None or getattr(p, "suspended", False):
            return False
        if bots.is_bot(p):
            return p.conns > 0
        if p.conns <= 0 and not self.accounts.by_player.get(p.name.lower()):
            return False
        return (now or time.time()) - getattr(p, "active", 0.0) <= self.presence_idle()

    def shown_online(self, p, now=None, hidden=None):
        """Online as other players see it: online(), and the player has not chosen appear.offline. This is the
        test for anything a player is shown or told about another player. online() is for the server's own
        use (the admin screens, the counts for operations, the mail for invitations), and it counts a player
        who appears offline like any other. hidden: the keys of the players who chose appear.offline, when the
        caller has them already (store.choosers)."""
        if not self.online(p, now):
            return False
        if bots.is_bot(p):
            return True
        return p.name.lower() not in (self.store.choosers(APPEAR_OFFLINE) if hidden is None else hidden)

    async def cmd_activity(self, sess, pos, opts):
        """The player did something here that needs no other request (a frontend's own command, such as
        a chat between two of its players): it counts as activity (dispatch). OK."""
        return [ok()]

    async def cmd_who(self, sess, pos, opts):
        """The players online now (shown_online()): PLAYER name idle=secs [bot], the most recently active first and
        then by name, at most players.online_max and the bots. idle is the seconds since the player's last activity
        (0 for a bot). A player who chose appear.offline is left out, except for that player's own request,
        where their row ends in the word hidden. prefix=an lists the players whose names start with an. count=1
        gives only OK n. tag=, wait= and rows= as for LIST; the comparison leaves out the idle seconds."""
        prefix = opts.get("prefix", "").lower()
        rows_n = wire.number(opts["rows"], 1, self.limit("lists.max")) if "rows" in opts else None
        if "rows" in opts and rows_n is None:
            return [err("SYNTAX", "rows is 1 to %d" % self.limit("lists.max"))]
        me = sess.player.name.lower() if sess.player else ""

        def make():
            now = time.time()
            hidden = self.store.choosers(APPEAR_OFFLINE)
            got = []
            for p in self.players.values():
                if self.online(p, now) and p.name.lower().startswith(prefix):
                    b = bots.is_bot(p)
                    h = not b and p.name.lower() in hidden
                    if h and p.name.lower() != me:
                        continue
                    got.append((0 if b else max(0, int(now - getattr(p, "active", now))), p.name.lower(), p.name, b, h))
            got.sort()
            got = got[:self.limit("players.online_max") + len(bots.NAMES)]
            return [[wire.join("PLAYER", n, "idle=%d" % idle, *(["bot"] if b else []), *(["hidden"] if h else []))]
                    for idle, _, n, b, h in got]
        if "count" in opts:
            return [ok(len(make()))]
        size = rows_n or self.limit("lists.max")
        return await self.tagged(sess, opts, ("WHO", prefix), make, size, size,
                                 hashed=lambda rows: [g[0].split(TAB)[1:2] + g[0].split(TAB)[3:] for g in rows])

    # ---- tables: NEW, JOIN, LEAVE, INVITE, UNINVITE ------------------------------------------------------
    def limit(self, key):
        """A setting of SETTING_LIMITS (the admin menus or the settings file): a whole number from 1; unset,
        empty, 0 or not a number: its default in Limits."""
        try:
            n = int(str(self.settings.get(key) or "0").strip())
        except ValueError:
            n = 0
        return n if n >= 1 else getattr(Limits, SETTING_LIMITS[key][0])

    async def cmd_new(self, sess, pos, opts):
        key = pos[0] if "/" in pos[0] else pos[0] + "/1"
        plugin = self.plugins.get(key)
        offered = self.offered()
        if plugin is None or not any(o.startswith(key + ":") for o in offered):
            return [err("NOGAME", "this parlor does not host that game")]
        if pos[1] not in plugin.info["rules"] or "%s:%s" % (key, pos[1]) not in offered:
            return [err("NORULES", "unknown ruleset")]
        if len(self.tables) >= self.limit("games.tables_max"):
            return [err("FULL", "there are too many tables. Try again later.")]
        if len(opts) > 6:
            return [err("SYNTAX", "at most 6 options")]
        game_opts = {}
        turn = self.turn_default()
        vis = "public"
        seats = plugin.info["min"]
        for k, v in opts.items():
            if not (k and v and len(k) <= 12 and len(v) <= 12):
                return [err("BADOPT", "options are name=value, up to 12 characters each")]
            if k == "turn":
                turn = parse_duration(v)
                most = self.limit("games.turn_max_days")
                if turn is None or not Limits.turn_min <= turn <= most * 86400:
                    return [err("BADOPT", "turn is a time per turn, 1m to %dd (like 5m, 1h, 1d)" % most)]
                continue
            if k == "players":
                if not v.isdigit() or not plugin.info["min"] <= int(v) <= plugin.info["max"]:
                    return [err("BADOPT", "players is %d to %d for this game"
                                % (plugin.info["min"], plugin.info["max"]))]
                seats = int(v)
                continue
            if k == "vis":
                vis = v.lower()
                if vis not in ("public", "private"):
                    return [err("BADOPT", "vis is public or private")]
                continue
            game_opts[k] = v
        e = self.seat_limit(sess.player, plugin, starts=seats <= 1)     # the creator sits down next (JOIN)
        if e:
            return [e]
        probe = await plugin.call({"op": "new", "rules": pos[1], "players": seats, "options": game_opts, "seed": 0})
        if "error" in probe:
            return [err("BADOPT", probe["error"])]
        rule_lines = await self.static_data(plugin, pos[1], seats, game_opts)     # the table id comes after the last await, so two requests never get one id
        t = Table(str(self.next_id), plugin, pos[1], game_opts, seats, table_seed())
        t.turn_secs = turn
        t.vis = vis
        t.owner = sess.player.name
        t.rule_lines = rule_lines
        self.next_id += 1
        self.store.set("next_id", self.next_id)
        self.tables[t.id] = t
        self.event(t, "RULES")
        self.save(t)
        return [ok(t.id)]

    def seat_limit(self, p, plugin, starts):
        """The ERROR LIMIT line if player p may not sit down at a table of plugin's game now, else None. Refused
        while p is playing games.active_max games (tables playing where p holds a seat they have not left), or,
        when sitting down leaves p waiting (the game does not start at once), while p is seated at
        games.waiting_per_type open tables of that game type. A game that starts never counts against p at
        that moment: tables p waits at may all fill and start, so p can play more than games.active_max,
        by at most the tables they were waiting at. Bots are exempt."""
        if bots.is_bot(p):
            return None
        key, game = p.name.lower(), (plugin.info["type"], plugin.info["ver"])
        playing = waiting = 0
        for t in self.tables.values():
            mine = [i for i, s in enumerate(t.seats) if s and s.lower() == key]
            if not mine:
                continue
            if t.status == "playing" and any(i not in t.gone for i in mine):
                playing += 1
            elif t.status == "open" and (t.type, t.ver) == game:
                waiting += 1
        most = self.limit("games.active_max")
        if playing >= most:
            games = "%d game%s" % (playing, "" if playing == 1 else "s")
            return err("LIMIT", ("you are playing %s, the most allowed here. Finish one first." % games)
                       if playing == most else
                       "you are playing %s, over the %d allowed. Finish one first." % (games, most))
        if not starts and waiting >= self.limit("games.waiting_per_type"):
            room = MAXLINE - len("ERROR\tLIMIT\t")
            tables = "%d %%s table%s" % (waiting, "" if waiting == 1 else "s")
            for name in (plugin.info["name"], plugin.info["type"]):      # the game's name, if it fits
                for text in ("you are already waiting at %s. Start or leave one.",
                             "you are waiting at %s. Start or leave one."):
                    if len(text % (tables % name)) <= room:
                        return err("LIMIT", text % (tables % name))
            return err("LIMIT", "you are waiting at %d tables of this game" % waiting)
        return None

    async def cmd_join(self, sess, pos, opts):
        t, e = self.table_for(pos)
        if e:
            return e
        async with t.cond:
            if t.status != "open":
                return [err("CLOSED", "that table is not open")]
            name = sess.player.name
            key = name.lower()
            if t.seat_of(name) >= 0:
                return [err("STATE", "you are already seated")]
            inv = self.invite_shown(t, key)
            if t.vis == "private" and inv is None and key != t.owner.lower():
                return [err("PRIVATE", "this table is by invitation only")]
            held = t.held(but=key)
            if len(pos) > 1 and pos[1] != "":
                if not pos[1].isdigit() or int(pos[1]) >= len(t.seats):
                    return [err("SYNTAX", "JOIN table [seat]")]
                seat = int(pos[1])
                if t.seats[seat] is not None:
                    return [err("TAKEN", "that seat is taken")]
                if seat in held:
                    return [err("TAKEN", "that seat is held for an invited player")]
            elif inv and inv["seat"] >= 0 and t.seats[inv["seat"]] is None:
                seat = inv["seat"]
            else:
                free = [i for i, s_ in enumerate(t.seats) if s_ is None and i not in held]
                if not free:
                    return [err("TAKEN", "the free seats are held for invited players")]
                seat = free[0]
            starts = None not in [s_ if i != seat else name for i, s_ in enumerate(t.seats)]
            e = self.seat_limit(sess.player, t.plugin, starts)
            if e:
                return [e]
            if starts:
                r = await t.plugin.call({"op": "new", "rules": t.rules, "players": len(t.seats), "options": t.options,
                                         "seed": t.seed})
                if "error" in r:
                    return [err("BADOPT", r["error"])]
                start_events = self.plugin_events(r)
            else:
                r = None
            for other in t.seats:               # now each of them has shared a table with the other (invites.known)
                if other and other.lower() != key:
                    self.store.met_add(name, other)
            t.seats[seat] = name
            if key in t.invites:                # used up (or one turned down for them, which they never saw)
                del t.invites[key]
                self.store.delete_invite(t.id, key)
            t.clients.pop(seat, None)
            if not bots.is_bot(sess.player) and (sess.prog or sess.mach):
                t.clients[seat] = (sess.prog, sess.mach)     # for the join notice (NOTICES)
            self.event(t, ["JOIN", seat, name])
            if seat in t.clients:               # right after JOIN: what they play with
                self.client_event(t, seat)
            if r is not None:
                for k in list(t.invites):       # the game starts: invitations end
                    self.drop_invite(t, k, "started")
                t.state = r["state"]
                t.status = "playing"
                t.started_at, t.turn_count = time.time(), 0
                self.alerts.game("%s/%d" % (t.type, t.ver), 0)
                self.analytics.report("table.started", game=t.type, players=len(t.seats), vs_bot=self.has_bot(t),
                                      public=t.vis == "public")
                self.event(t, "START")
                for ev in start_events:
                    self.event(t, ev)
                await self.make_board(t, None)
            self.save(t)
            t.cond.notify_all()
        return [ok(seat)]

    async def cmd_leave(self, sess, pos, opts):
        """Stand up from an open table, or stop watching. A running game is not
        affected: the player stays seated and can come back (RESIGN resigns)."""
        t, e = self.table_for(pos)
        if e:
            return e
        async with t.cond:
            name = sess.player.name
            seat = t.seat_of(name)
            if seat < 0:
                t.watchers.discard(name)
                return [ok()]
            if t.status == "open":
                t.seats[seat] = None
                t.clients.pop(seat, None)
                self.event(t, ["LEAVE", seat])
                self.drop_invites_from(t, name)
                if not any(t.seats):
                    del self.tables[t.id]
                    self.store.delete_table(t.id)
                    self.lobby_rev += 1
                else:
                    self.save(t)
                t.cond.notify_all()
        return [ok()]

    async def cmd_invite(self, sess, pos, opts):
        """Invite a player to an open table, optionally to a seat held for them."""
        t, e = self.table_for(pos)
        if e:
            return e
        if not NAME_RE.match(pos[1]) or (len(pos) > 2 and not pos[2].isdigit()):
            return [err("SYNTAX", "INVITE table name [seat]")]
        async with t.cond:
            me = sess.player.name
            if t.seat_of(me) < 0:
                return [err("NOTSEATED", "only a player seated at the table can invite")]
            if t.status != "open":
                return [err("CLOSED", "that table is not open")]
            p = self.players.get(pos[1].lower())
            if p is None:
                return [err("NOPLAYER", "there is no player by that name")]
            key = p.name.lower()
            if t.seat_of(p.name) >= 0:
                return [err("STATE", "you are already seated")]
            seat = -1
            if len(pos) > 2:
                seat = int(pos[2])
                if seat >= len(t.seats):
                    return [err("SYNTAX", "INVITE table name [seat]")]
                if t.seats[seat] is not None:
                    return [err("TAKEN", "that seat is taken")]
                if seat in t.held(but=key):
                    return [err("TAKEN", "that seat is held for another invited player")]
            most = Limits.invites_per_free_seat * sum(1 for x in t.seats if x is None)
            if key not in t.invites and len(t.invites) >= most:
                return [err("LIMIT", "this table has %d invitations out, twice its free seats" % len(t.invites))]
            t.invites[key] = {"name": p.name, "from": me, "seat": seat, "at": time.time()}
            self.store.save_invite(t.id, key, t.invites[key])
            self.event(t, ["INVITE", seat if seat >= 0 else "-", p.name])
            self.save(t)
            t.cond.notify_all()
        # it waits for them (INVITATIONS), up to its expiry; a player who appears offline is offline to the inviter
        return [ok("offline")] if not self.shown_online(p) else [ok()]

    async def cmd_uninvite(self, sess, pos, opts):
        """Withdraw an invitation (a seated player), or decline one (the invited player)."""
        t, e = self.table_for(pos)
        if e:
            return e
        if not NAME_RE.match(pos[1]):
            return [err("SYNTAX", "UNINVITE table name")]
        async with t.cond:
            me = sess.player.name
            key = pos[1].lower()
            if t.seat_of(me) < 0 and key != me.lower():
                return [err("NOTSEATED", "only a player seated at the table can withdraw an invitation")]
            if key not in t.invites:
                return [err("NOINVITE", "there is no such invitation")]
            self.drop_invite(t, key, "declined" if key == me.lower() else "withdrawn")
            self.save(t)
            t.cond.notify_all()
        return [ok()]

    async def cmd_watch(self, sess, pos, opts):
        t, e = self.table_for(pos)
        if e:
            return e
        name = sess.player.name
        if not self.sees(t, name) and name not in t.watchers:
            return [err("PRIVATE", "this table is by invitation only")]
        if len(t.watchers) >= 20:
            return [err("FULL", "too many watchers")]
        t.watchers.add(sess.player.name)
        return [ok()]

    @staticmethod
    def end_words(t):
        """How a game the server ended came to an end, in words, from its END event."""
        end = next((e.split(TAB)[1:] for _, e in reversed(t.events) if e.startswith("END" + TAB)), [])
        who = t.seats[int(end[1])] if len(end) > 1 and end[1].isdigit() and int(end[1]) < len(t.seats) else None
        if end[:1] == ["resign"] and who:
            return "%s resigned" % who
        if end[:1] == ["timeout"] and who:
            return "%s ran out of time" % who
        return "the game was ended"

    def _seat_for_view(self, sess, t):
        seat = t.seat_of(sess.player.name)
        if seat < 0 and sess.player.name not in t.watchers:
            return None
        return seat

    # ---- boards: the state at every board update, and what each reader sees of it --------------------------
    async def view_of(self, t, seat, open_=False):
        """The plugin's view of the state the table holds now for a seat (-1: a watcher) -> ([the game's lines, TAB
        joined], the status text). The lines of a game the server ended say it is over. Kept until the state
        changes."""
        hit = t.cache.get((seat, open_))
        if hit is not None:
            return hit
        call = {"op": "view", "rules": t.rules, "state": t.state, "seat": seat}
        if open_:
            call["open"] = True     # every rack and the bag, for the extension whose program receives them
        r = await t.plugin.call(call)
        lines = [self.field_line(l) for l in r.get("wire", [])]
        status = wire.printable_field(r.get("status", ""))
        if t.status == "done" and "Game over" not in status:
            # The server ended the game (a resignation, a clock run out, the operator): the game's own
            # state never heard of it, so the view says it is over instead of whose move it was.
            lines = ["W\t-1" if l.split(TAB)[0] == "W" else l for l in lines]
            status = "Game over: " + self.end_words(t)
        t.cache[(seat, open_)] = (lines, status)
        return lines, status

    async def make_board(self, t, before):
        """The game's state changed (or the server ended the game): store the state, work out which seats see
        nothing new, and add the BOARD event. before: the state before the change, for the comparison when the
        table has no earlier board in memory (after a restart). Call with t.cond held."""
        t.cache.clear()
        seats = [-1] + list(range(len(t.seats)))
        base = {}
        for seat in seats:
            lines, status = await self.view_of(t, seat)
            base[seat] = (tuple(lines), status, tuple(bots.seats(self.players, t.seats)), t.no_integrity,
                          t.turn_seat if t.status == "playing" else -1)
        prev = t.base
        if prev is None and before is not None and before is not t.state:
            prev = {}
            saved, t.state, status = t.state, before, t.status
            try:
                t.status = "playing"
                for seat in seats:
                    t.cache.clear()
                    lines, st = await self.view_of(t, seat)
                    prev[seat] = (tuple(lines), st, base[seat][2], base[seat][3], t.turn_seat)
            finally:
                t.state, t.status = saved, status
                t.cache.clear()
                for seat in seats:
                    await self.view_of(t, seat)
        quiet = {s for s in seats if prev is not None and prev.get(s) == base[s]}
        t.base = base
        self.event(t, "BOARD")
        t.quiet[t.seq] = quiet
        for k in [k for k in t.quiet if k <= t.seq - Limits.event_keep]:
            del t.quiet[k]
        self.store.add_board(t.id, t.seq, t.state, ",".join(str(s) for s in sorted(quiet)))

    async def board_body(self, sess, t, seat, flags):
        """The lines of a BOARD event for a reader, in the order of docs/design/table-events.md: the game's lines,
        BOT, CLK, S, then M (the legal moves, with the flag M), CLIENT (flag C) and INTEGRITY."""
        open_ = bool("O" in flags and sess.frontend and seat >= 0 and t.no_integrity is not None)
        lines, status = await self.view_of(t, seat, open_)
        out = list(lines)
        b = bots.seats(self.players, t.seats)
        if b:                       # the seats held by bots (parlord/bots.py)
            out.append(wire.join("BOT", *b))
        if t.status == "playing" and t.turn_seat >= 0:
            out.append(wire.join("CLK", t.turn_seat, max(0, int(t.deadline - time.time())), t.turn_secs))
        out.append(wire.join("S", status))
        if "M" in flags and seat >= 0 and t.status == "playing":
            m = await t.plugin.call({"op": "moves", "rules": t.rules, "state": t.state, "seat": seat})
            for mv in m.get("moves", []):
                out.append(self.field_line(["M"] + ([mv] if isinstance(mv, str) else list(mv))))
        if "C" in flags and self.clients_visible(sess, t):     # what each player plays with
            out += self.client_lines(t)
        if t.no_integrity is not None:      # INTEGRITY: the table is marked integrity=false, and why
            out.append(wire.join("INTEGRITY", "false", t.no_integrity))
        return out

    def turn_body(self, row, claims):
        """The lines after a TURN event: MOVE (the turn in words), and with claims PROG and MACH, each only when
        there is something to say."""
        out = []
        if row["say"]:
            out.append(wire.join("MOVE", row["say"]))
        if claims and row["client"]:
            out.append(wire.join("PROG", row["client"]))
        if claims and row["machine"]:
            out.append(wire.join("MACH", row["machine"]))
        return out

    @staticmethod
    def turn_head(row, count):
        return wire.join("EVENT", row["table_id"], row["seq"], "TURN", row["seat"], row["name"], utc_stamp(row["at"]), count)

    async def event_lines(self, sess, t, n, kinds, flags, window):
        """The lines of the reply to a read of table t after event n: the items events.plan decides, with the
        bodies of the events that carry lines. Call with t.cond held."""
        seat = t.seat_of(sess.player.name)
        hide = not self.clients_visible(sess, t)
        open_ = bool("O" in flags and sess.frontend and seat >= 0 and t.no_integrity is not None)
        quiet = None if open_ else (lambda seq: seat in t.quiet.get(seq, ()))
        items = events.plan(t.events, t.seq, n, kinds, window, sess.player.ignored, t.speakers, quiet)
        claims = self.claims_visible(sess, t.vis, t.seats)
        rows = {r["seq"]: r for r in self.store.table_turns(t.id, n, Limits.turns_keep)} \
            if any(i.kind == events.TURN for i in items if isinstance(i, events.Shown)) else {}
        out = []
        for it in items:
            if isinstance(it, events.Range):
                out.append(wire.join("EVENT", t.id, it.first if it.first == it.last else "%d..%d" % (it.first, it.last),
                                     "-"))
                continue
            f = it.text.split(TAB)
            if it.kind == events.BOARD:
                if it.body:
                    body = await self.board_body(sess, t, seat, flags)
                    out += [wire.join("EVENT", t.id, it.seq, "BOARD", len(body))] + body
                else:
                    out.append(wire.join("EVENT", t.id, it.seq, "BOARD"))
            elif it.kind == events.RULES:
                out += [wire.join("EVENT", t.id, it.seq, "RULES", len(t.rule_lines))] + list(t.rule_lines)
            elif it.kind == events.TURN:
                row = rows.get(it.seq)
                if row is None:     # a turn of no record: nothing to say about it
                    out.append(wire.join("EVENT", t.id, it.seq, "-"))
                    continue
                body = self.turn_body(row, claims)
                out += [self.turn_head(row, len(body))] + body
            elif it.kind == "CLIENT" and hide:
                out.append(wire.join("EVENT", t.id, it.seq, "CLIENT", *f[1:2]))
            else:
                out.append(wire.fit_last(["EVENT", t.id, str(it.seq)] + f) if it.kind in ("CHAT", "INTEGRITY") else
                           wire.join("EVENT", t.id, it.seq, *f))
        return out

    def read_options(self, opts):
        """The kinds, the flags and the wait of a read, or the ERROR line when one is not valid."""
        kinds = events.parse_kinds(opts.get("kinds"))
        flags = events.parse_flags(opts.get("flags"))
        wait = wire.number(opts["wait"], 1, Limits.wait_max) if "wait" in opts else None
        if kinds is False or flags is None or ("wait" in opts and wait is None):
            return None, [err("SYNTAX", "kinds is kinds, flags is M, C, O, Ln; wait is 1 to %d" % Limits.wait_max)]
        return (kinds, flags, wait), None

    async def cmd_events(self, sess, pos, opts):
        """EVENTS table n [kinds=list] [flags=letters] [wait=secs]: the events after number n, one line each (EVENT
        table number kind fields), with the lines after the ones that carry them, and a range for the numbers
        the reader does not get, so that the lines cover n + 1 to the table's newest number once. The reply ends
        with OK number, the number to ask from next. With wait the request waits for an event the reader gets as
        more than a range, or until the time is up or the client sends another line."""
        parsed, e = self.read_options(opts)
        if e:
            return e
        kinds, (flags, window), wait = parsed
        n = wire.number(pos[1])
        if n is None:
            return [err("SYNTAX", "EVENTS table n")]
        t = self.tables.get(pos[0])
        if t is None:
            return await self.events_gone(sess, pos[0], n, kinds)
        if self._seat_for_view(sess, t) is None:
            return [err("NOTAT", "sit or watch first")]
        if n > t.seq:
            return [err("RANGE", "n is after the last event")]
        seat = t.seat_of(sess.player.name)
        open_ = bool("O" in flags and sess.frontend and seat >= 0 and t.no_integrity is not None)
        quiet = None if open_ else (lambda seq: seat in t.quiet.get(seq, ()))
        if wait:
            ignored = sess.player.ignored
            await self.wait_for_change(sess, t.cond, lambda: t.seq > n and events.shown_after(
                t.events, n, kinds, ignored, t.speakers, quiet), wait)
        async with t.cond:
            if n > t.seq:
                return [err("RANGE", "n is after the last event")]
            lines = await self.event_lines(sess, t, n, kinds, flags, window)
            return lines + [ok(t.seq)]

    async def events_gone(self, sess, tid, n, kinds):
        """EVENTS for a table that is gone: only its turn records are kept, so the reply holds the TURN events and
        a range for every gap, and OK with the number of the newest turn kept."""
        rows = self.store.table_turns(tid, 0, Limits.turns_keep)
        if not rows:
            return [err("NOTABLE", "there is no such table")]
        vis = "public" if all(r["vis"] == "public" for r in rows) else "private"
        if not self.claims_visible(sess, vis, [r["name"] for r in rows]):
            return [err("PRIVATE", "this table is by invitation only")]
        last = rows[-1]["seq"]
        if n > last:
            return [err("RANGE", "n is after the last event")]
        out, at = [], n + 1
        if kinds is None or events.TURN in kinds:
            for r in rows:
                if r["seq"] <= n:
                    continue
                if r["seq"] > at:
                    out.append(wire.join("EVENT", tid, at if r["seq"] - 1 == at else "%d..%d" % (at, r["seq"] - 1), "-"))
                body = self.turn_body(r, True)
                out += [self.turn_head(r, len(body))] + body
                at = r["seq"] + 1
        if at <= last:
            out.append(wire.join("EVENT", tid, at if at == last else "%d..%d" % (at, last), "-"))
        return out + [ok(last)] if n < last else [ok(last)]

    # ---- moves -----------------------------------------------------------------------------------------------
    def read_word(self, t, pos):
        """A move's read word (the field after the table that starts with @) -> ((n, kinds, (flags, window)) or
        None when there is none, the fields after it, the ERROR line or None)."""
        if len(pos) > 1 and pos[1].startswith("@"):
            r = events.parse_read(pos[1])
            if r is None:
                return None, pos[2:], [err("SYNTAX", "the read word is @n, @n/kinds or @n/kinds/flags")]
            if r[0] > t.seq:
                return None, pos[2:], [err("RANGE", "n is after the last event")]
            return r, pos[2:], None
        return None, pos[1:], None

    async def done_reply(self, sess, t, read, *words):
        """The reply of a request that changed a table: OK words, or with a read word the events after its n and
        OK words seq. Call with t.cond held."""
        if read is None:
            return [ok(*words)]
        n, kinds, (flags, window) = read
        return await self.event_lines(sess, t, n, kinds, flags, window) + [ok(*words, t.seq)]

    async def cmd_move(self, sess, pos, opts):
        return await self._move(sess, pos, check=False)

    async def cmd_check(self, sess, pos, opts):
        return await self._move(sess, pos, check=True)

    async def _move(self, sess, pos, check):
        t, e = self.table_for(pos)
        if e:
            return e
        read, tokens, e = self.read_word(t, pos)
        if e:
            return e
        if not tokens or any(x == "" for x in tokens):
            return [err("SYNTAX", "MOVE table [@read] move")]
        async with t.cond:
            seat = t.seat_of(sess.player.name)
            if seat < 0:
                return [err("NOTSEATED", "you are not playing at this table")]
            if t.status != "playing":
                return [err("NOGAME", "the game is not running")]
            if seat in t.gone:
                return [err("STATE", "you have left this game")]
            if any(a.startswith("!") for a in tokens) and not (len(tokens) == 1 and tokens[0] in ("!undo", "!end")):
                return [err("SYNTAX", "that is not a valid move")]
            if check and read is not None:
                return [err("SYNTAX", "CHECK takes no read word")]
            r = await t.plugin.call({"op": "apply", "rules": t.rules, "state": t.state, "seat": seat,
                                     "move": tokens, "check": check})
            if "error" in r:
                return [err("ILLEGAL", wire.printable_field(r["error"]))]
            if check:
                return [ok(wire.printable_field(r.get("info", "")))]
            made = self.plugin_events(r)
            before = t.state
            t.state = r["state"]
            self.seat_client(t, seat, sess)     # playing on with another program or machine: the table hears
            by = (sess.player.name, sess.prog, sess.mach)
            for ev in made:
                self.event(t, ev, by)
            done = not r.get("staged")
            if "end" in r:
                end = ["END"] + list(r["end"])
                self.event(t, end, by, tied=r.get("tied"))
                made.append(end)
                done = True
            await self.turn_made(t, seat, sess, made, done)
            await self.make_board(t, before)
            self.save(t)
            t.cond.notify_all()
            return await self.done_reply(sess, t, read, r.get("staged") or "")

    # ---- the turns played: who, with which program, on which machine (TURN events, FEED) ---------------------
    async def turn_made(self, t, seat, sess, evs_made, done):
        """A move was played: its events join the seat's turn; when the turn is over (done: the move was not
        a step of a staged turn still going on), the turn is recorded as a TURN event with the next number
        (Store.add_turn keeps its record), with the player's program and machine as the connection said them
        (IDENTIFY) and the turn in words from the game's plugin (say), and counted for the player's profile at a
        public table. A turn that made no event (a ship placed before the game) is not recorded: there is nothing
        public to say about it."""
        prev_seat, steps = t.steps
        evs = (steps if prev_seat == seat else []) + list(evs_made)
        if not done:
            t.steps = (seat, evs)
            return
        t.steps = (-1, [])
        if not evs:
            return
        name = sess.player.name
        say = await self.say(t, seat, evs)
        self.event(t, "TURN")
        row = {"table_id": t.id, "seq": t.seq, "at": time.time(), "gtype": "%s/%d" % (t.type, t.ver), "vis": t.vis,
               "seat": seat, "name": name, "client": sess.prog, "machine": sess.mach, "say": say}
        self.store.add_turn(row, Limits.turns_keep)
        t.turn_count += 1
        self.analytics.report("turn.played", actor=name, game=t.type, players=len(t.seats),
                              bot=bots.is_bot(sess.player))
        if t.vis == "public":
            self.store.bump_stat(name, "prog", sess.prog, row["at"])
            self.store.bump_stat(name, "mach", sess.mach, row["at"])

    async def say(self, t, seat, evs):
        """A turn in a few words, without the player's name ("played FRAULEIN for 65"), from the game's plugin
        when its info says it can ("say": true; docs/plugins.md), worked out from the turn's public events
        only; "" otherwise. Never the move's own words: they may carry what is hidden (a ship placed)."""
        if not t.plugin.info.get("say"):
            return ""
        try:
            r = await t.plugin.call({"op": "say", "rules": t.rules, "seat": seat,
                                     "events": [e.split(TAB) if isinstance(e, str) else e for e in evs]})
        except PluginError:
            return ""
        text = r.get("say") if isinstance(r, dict) else None
        return clean_claim(text, Limits.say_len) if isinstance(text, str) else ""

    def claims_visible(self, sess, vis, players):
        """May this connection see the programs and machines of a table's turns? At a public table everyone
        may; at a private one only the players at it (players: the names seated there, or who played turns
        there once the table is gone)."""
        if vis == "public":
            return True
        me = sess.player.name.lower()
        return any(p and p.lower() == me for p in players)

    async def cmd_feed(self, sess, pos, opts):
        """FEED [n [name]]: the latest n turns at public tables (Limits.feed_default; at most Limits.feed_max),
        newest first, as the EVENT lines of kind TURN with their lines, then OK count; with a name, only that
        player's. A private table's turns are never in it, and neither are the turns of a player who chose
        stats.hidden, except for that player's own FEED."""
        if (pos and pos[0] != "" and not pos[0].isdigit()) or (len(pos) > 1 and not NAME_RE.match(pos[1])):
            return [err("SYNTAX", "FEED [n [name]]")]
        n = min(Limits.feed_max, max(1, int(pos[0]))) if pos and pos[0] else Limits.feed_default
        rows = self.store.recent_turns(n, pos[1] if len(pos) > 1 else None, sess.player.name)
        out = []
        for r in rows:
            body = self.turn_body(r, True)
            out += [self.turn_head(r, len(body))] + body
        return out + [ok(len(rows))]

    async def cmd_resign(self, sess, pos, opts):
        t, e = self.table_for(pos)
        if e:
            return e
        read, extra, e = self.read_word(t, pos)
        if e or extra:
            return e or [err("SYNTAX", "RESIGN table [@read]")]
        async with t.cond:
            seat = t.seat_of(sess.player.name)
            if seat < 0:
                return [err("NOTSEATED", "you are not playing at this table")]
            if t.status != "playing":
                return [err("NOGAME", "the game is not running")]
            if seat in t.gone:
                return [err("STATE", "you have already left this game")]
            await self.leave_game(t, seat, "resign")
            self.save(t)
            t.cond.notify_all()
            return await self.done_reply(sess, t, read)

    async def cmd_undo(self, sess, pos, opts):
        return await self._staged(sess, pos, "!undo")

    async def cmd_end(self, sess, pos, opts):
        return await self._staged(sess, pos, "!end")

    async def _staged(self, sess, pos, token):
        t, e = self.table_for(pos)
        if e:
            return e
        if "staged" not in (t.plugin.info.get("flags") or []):
            return [err("NOSTAGE", "this game has no staged turns")]
        read, extra, e = self.read_word(t, pos)
        if e or extra:
            return e or [err("SYNTAX", "%s table [@read]" % token[1:].upper())]
        return await self._move(sess, [pos[0]] + pos[1:2] * (read is not None) + [token], check=False)

    async def cmd_chat(self, sess, pos, opts):
        """CHAT table text: say something at a table. CHAT - text asks whether the player may say this in a chat
        that a server extension carries itself: the reply is OK text, or the ERROR that says why not, and nothing
        is said or kept."""
        text = pos[1].strip()
        if not "".join(c for c in wire.text_in(text) if " " <= c <= "~").strip():
            return [err("SYNTAX", "CHAT table text")]
        if pos[0] == "-":
            text, refused = self.chat_check(sess.player, text)
            return [refused] if refused else [ok(text)]
        t, e = self.table_for(pos)
        if e:
            return e
        seat = self._seat_for_view(sess, t)
        if seat is None:
            return [err("NOTAT", "sit or watch first")]
        text, refused = self.chat_check(sess.player, text)
        if refused:
            return [refused]
        async with t.cond:
            if seat >= 0 and t.status != "done" and self.seat_client(t, seat, sess):
                self.save(t)
            self.event(t, ["CHAT", seat if seat >= 0 else "-", text], by=(sess.player.name, "", ""))
            t.speakers[t.seq] = sess.player.name.lower()
            while len(t.speakers) > Limits.event_keep:
                del t.speakers[next(iter(t.speakers))]
            t.cond.notify_all()
        return [ok()]

    # ---- player safety: reports, ignoring (docs/protocol.md, Reports and Ignoring) --------------------------
    def recent_table(self, name):
        """The table the player sat at or watched that was busy most recently, or None."""
        mine = [t for t in self.tables.values() if t.seat_of(name) >= 0 or name in t.watchers]
        return max(mine, key=lambda t: t.touched) if mine else None

    def chat_evidence(self, t):
        """The last Limits.report_chat_lines chat lines of a table, with the time and who said each, as text."""
        out = []
        for at, who, seat, text in self.store.chat_lines(t.id, Limits.report_chat_lines):
            if not who:     # a line the table kept without its speaker: the name at that seat now
                who = t.seats[int(seat)] if seat.isdigit() and int(seat) < len(t.seats) and t.seats[int(seat)] \
                    else "a watcher"
            out.append("%s %s: %s" % (time.strftime("%m-%d %H:%M:%S", time.gmtime(at)), who, text))
        return "\n".join(out)

    async def cmd_reporttext(self, sess, pos, opts):
        """REPORTTEXT text: a line more for the reason of the next REPORT on this connection, which adds the lines
        after its own text. At most Limits.report_more_lines wait."""
        if sess.player is None and not (sess.frontend and sess.source):
            return [err("NOHELO", "sign in first")]
        text = "".join(c for c in wire.text_in(pos[0]) if " " <= c <= "~").strip()
        if not text:
            return [err("SYNTAX", "REPORTTEXT text")]
        if len(sess.report_more) >= Limits.report_more_lines:
            return [err("LIMIT", "send the report now. It takes %d lines at most." % Limits.report_more_lines)]
        sess.report_more.append(text)
        return [ok()]

    async def cmd_report(self, sess, pos, opts):
        """REPORT table [name] [text] [illegal]: report a player, or something else, to the operator. Nobody at
        the table is told, and nothing about it is an event. table is a table the player sits at or watches, or -
        for the table the player was at most recently (none is fine). name is the player reported, or empty. text
        is the reason, and may be empty. illegal is the word illegal when the reporter marks the report as
        something that may be illegal (the operator's reports list shows those first), and empty or left out
        otherwise. The server keeps the last Limits.report_chat_lines chat lines of the table as evidence, with
        who said each, copies the table's stored states and events for the operator (reports of one table share
        the copy), and mails the operator at once (docs/alerts.md). A server extension may send it before signing
        in, after SOURCE, for a person who is not signed in (the report form): the address is kept, no table is
        looked at, and the table must be -. OK, or ERROR LIMIT when the player (or the address) has sent too many
        in the last hour."""
        me = sess.player
        if me is None and not (sess.frontend and sess.source):
            return [err("NOHELO", "sign in first")]
        now = time.time()
        if me is not None:
            if self.store.report_count(now - 3600, reporter=me.name) >= Limits.reports_per_hour:
                return [err("LIMIT", "you sent %d reports in the last hour. Try again later." % Limits.reports_per_hour)]
        elif self.store.report_count(now - 3600, source=sess.source) >= Limits.reports_per_source_hour:
            return [err("LIMIT", "this address sent %d reports in the last hour. Try again later."
                        % Limits.reports_per_source_hour)]
        elif self.store.report_count(now - 86400, reporter="") >= Limits.reports_visitors_per_day:
            return [err("LIMIT", "the form has had many reports today. Try again tomorrow.")]
        illegal = pos[3].strip().lower() if len(pos) > 3 else ""
        if illegal not in ("", "illegal"):
            return [err("SYNTAX", "REPORT table [name] [text] [illegal]")]
        t = None
        if pos[0] != "-":
            if me is None:
                return [err("SYNTAX", "REPORT - [name] [text] [illegal]")]
            t, e = self.table_for(pos)
            if e:
                return e
            if self._seat_for_view(sess, t) is None:
                return [err("NOTAT", "sit or watch first")]
        elif me is not None:
            t = self.recent_table(me.name)
        name = pos[1].strip() if len(pos) > 1 else ""
        reported = ""
        if name:
            named = self.players.get(name.lower())
            if named is None or getattr(named, "pending", 0):
                return [err("NOPLAYER", "there is no player by that name")]
            if named is not me:
                reported = named.name
        text = "".join(c for c in wire.text_in(pos[2] if len(pos) > 2 else "") if " " <= c <= "~").strip()
        text = " ".join([text] + sess.report_more).strip()[:Limits.report_text_len]
        sess.report_more = []
        game = "%s/%d" % (t.type, t.ver) if t else ""
        self.keep_report(now, me.name if me else "", sess.source if me is None else "", reported,
                         t.id if t else "", game, text, self.chat_evidence(t) if t else "", bool(illegal))
        # the event holds neither the reason nor the chat, and not whom the report names
        self.analytics.report("report.filed", actor=me.name if me else None, addr=sess.source,
                              game=t.type if t else None, named=bool(reported))
        return [ok()]

    def keep_report(self, now, reporter, source, reported, tid, game, reason, evidence, illegal=False):
        """Store a report (a row of the reports table, kept for reports.keep_days) with a copy of the table's stored
        states and events, and tell the operator."""
        rid = self.store.add_report(now, reporter, source or "", reported, tid, game, reason, evidence, illegal)
        if tid:
            self.store.copy_for_report(tid)
        plugin = self.plugins.get(game)
        self.alerts.report(self.store.report(rid), plugin.info["name"] if plugin else game)
        return rid

    async def cmd_ignore(self, sess, pos, opts):
        """IGNORE ADD name, IGNORE DELETE name, IGNORE LIST: the players this player ignores. While a name is
        ignored, its chat lines are placeholders in this player's events (the numbers stay as they are), and its
        invitations to this player are turned down a few seconds after they come, as a decline of the player's
        own. The ignored player is told nothing. IGNORE ADD is refused past ignore.max (ERROR LIMIT; the alert
        ignore.limit tells the operator). IGNORE LIST gives IGNORE name for each, by name, then OK n."""
        me = sess.player
        verb = pos[0].upper()
        if verb == "LIST" and len(pos) == 1:
            names = sorted((self.players[k].name if k in self.players else k for k in me.ignored), key=str.lower)
            return [wire.join("IGNORE", n) for n in names] + [ok(len(names))]
        if verb not in ("ADD", "DELETE") or len(pos) != 2 or not NAME_RE.match(pos[1]):
            return [err("SYNTAX", "IGNORE ADD name, IGNORE DELETE name or IGNORE LIST")]
        key = pos[1].lower()
        if verb == "DELETE":
            if key not in me.ignored:
                return [err("NOIGNORE", "that player is not on your list")]
            me.ignored.discard(key)
            self.store.delete_ignore(me.name, key)
            return [ok()]
        target = self.players.get(key)
        if target is None or getattr(target, "pending", 0):
            return [err("NOPLAYER", "there is no player by that name")]
        if target is me:
            return [err("SELF", "you cannot ignore yourself")]
        if key in me.ignored:
            return [err("STATE", "already on your list")]
        if len(me.ignored) >= self.limit("ignore.max"):
            most = self.limit("ignore.max")
            self.alerts.event("ignore.limit", "The player %s tried to ignore more than %d players, which is the "
                              "limit (ignore.max)." % (me.name, most),
                              "%s hit the limit of ignored players" % me.name, me.name.lower(),
                              ["Nothing was changed for them. Their list is full, so /ignore is refused until "
                               "they remove someone with /unignore NAME."])
            return [err("LIMIT", "your ignore list is full (%d). Remove someone with /unignore NAME." % most)]
        me.ignored.add(key)
        self.store.add_ignore(me.name, key)
        return [ok(target.name)]

    async def cmd_chatmode(self, sess, pos, opts):
        """CHATMODE: what the server lets players say (chat.mode): CHATMODE MODE open|preset|off, then in preset
        mode CHATMODE n text for each phrase, numbered from 1, then OK n with the number of phrases (0 in the other
        modes). For a client that offers a picker. Allowed before signing in."""
        mode = self.chat_mode()
        out = [wire.join("CHATMODE", "MODE", mode)]
        if mode == "preset":
            out += [wire.join("CHATMODE", n, wire.text_in(p)) for n, p in enumerate(self.phrases, 1)]
        return out + [ok(len(self.phrases) if mode == "preset" else 0)]

    # ---- commands: a slash line run for any frontend (COMMAND; docs/protocol.md, Commands) -----------------
    async def cmd_command(self, sess, pos, opts):
        """COMMAND [table] [YES] /line: run a slash command line as the player typed it, at the table named or in
        the lobby, with the shared commands (parlord/commands.py). The last field is the line. The fields before
        it are the table, which may be empty, and YES. The reply is INFO lines to show, then OK. A command that
        asks first answers DIALOG kind [table] with the dialog's words as the INFO lines, and the dialog's Yes
        sends the confirmed form, COMMAND [table] YES /kind. The command's own requests go through dispatch on this
        connection, so each one is checked and counted as if the player had sent it."""
        line, head = pos[-1], pos[:-1]
        sure = bool(head) and head[-1].upper() == commands.CONFIRM
        if sure:
            head = head[:-1]
        head = [h for h in head if h != ""]
        if not line.startswith("/") or len(head) > 1:
            return [err("SYNTAX", "COMMAND [table] [YES] /command")]
        t = at = None
        if head:
            t, e = self.table_for(head)
            if e:
                return e
            name = sess.player.name
            seat = t.seat_of(name)
            if seat < 0 and name not in t.watchers:
                return [err("NOTAT", "sit or watch first")]
            at = commands.At(t.id, "%s/%d" % (t.type, t.ver), t.rules, t.status, seat, seat in t.gone)

        async def req(*fields):
            if not sess.allow():
                raise Slow()
            out = await self.dispatch(sess, wire.join(*fields))
            return out[:-1], out[-1]

        async def typed(words):
            """The game's own reading of a typed move (the plugin's typed request, docs/plugins.md)."""
            if not t.plugin.info.get("typed"):
                return {}
            r = await t.plugin.call({"op": "typed", "rules": t.rules, "state": t.state, "seat": at.seat,
                                     "words": words})
            if not isinstance(r, dict) or str(r.get("error", "")).startswith("plugin:"):
                return {}
            return r

        offered = self.offered()
        games = [(key, p.info["name"], r) for key, p in self.plugins.items()     # in GAMES' order, first ruleset
                 for r in [next((r for r in p.info["rules"] if "%s:%s" % (key, r) in offered), None)] if r]
        con = commands.CoreConsole(req, sess.player.name, games, at, sure, typed, width=wire.TEXTLINE - len("INFO\t"))
        pag = sess.pag
        sess.pag = 0            # the command reads whole replies: only its own reply is cut
        try:
            await con.handle(line)
        except Slow:
            return [err("RATE", "slow down")]
        finally:
            sess.pag = pag
        out = []
        if con.dialog:
            kind, tid = con.dialog
            out.append(wire.join("DIALOG", kind, *([tid] if tid else [])))
        return out + [wire.join("INFO", l) if l else "INFO" for l in wrap(con.lines, wire.TEXTLINE - len("INFO\t"))] + [ok()]

    # ---- identity: IDENTIFY, PROFILE, TOP -----------------------------------------------------------------------
    async def cmd_identify(self, sess, pos, opts):
        """IDENTIFY: what this connection said it is, IDENTIFY PROGRAM text and IDENTIFY MACHINE text, then OK.
        IDENTIFY PROGRAM text: the client program and its version; IDENTIFY MACHINE text: the machine. Each is
        external text, cleaned (clean_claim); nothing after the word forgets it. Allowed before signing in. Only a
        label for the turns this connection plays (TURN events, FEED, PROFILE): it is never believed about
        anything else (docs/design/trust.md)."""
        if not pos:
            return [wire.join("IDENTIFY", f, v) for f, v in (("PROGRAM", sess.prog), ("MACHINE", sess.mach)) if v] + [ok()]
        field = pos[0].upper()
        if field not in CLAIM_FIELDS:
            return [err("SYNTAX", "IDENTIFY, IDENTIFY PROGRAM text or IDENTIFY MACHINE text")]
        value = clean_claim(pos[1] if len(pos) > 1 else "")
        if field == "PROGRAM":
            sess.prog = value
        else:
            sess.mach = value
        return [ok()]

    async def cmd_profile(self, sess, pos, opts):
        """PROFILE [name]: a player's profile (yourself without a name), one PROFILE field value line each: NAME,
        PREFERRED (the preferred machine, if they gave one), GAME type/ver n (games played to their end at public
        tables, by type), PROGRAM n text and MACHINE n text (the programs and machines they played turns with at
        public tables, by turns), SCORE, the most first, at most Limits.profile_top of each; then OK. Your own profile
        also lists the privacy options, as PROFILE option on|off. A player who chose stats.hidden has only NAME,
        PREFERRED and HIDDEN for everyone else. A suspended player's profile has no PREFERRED line. PROFILE SET key value changes one of your own fields: machine (the
        preferred machine, cleaned as IDENTIFY's, and ERROR REFUSED when the input check (parlord/inputcheck.py) does not
        accept the cleaned text; PROFILE SET machine with no value forgets it) and the privacy options on or off."""
        if pos[:1] and pos[0].upper() == "SET" and (len(pos) == 3 or (len(pos) == 2 and pos[1].lower() == "machine")):
            key, value = pos[1].lower(), pos[2] if len(pos) == 3 else ""     # an empty value is no field at all
            if key == "machine":
                text = clean_claim(value)           # the text as it is kept and shown, which is what the check judges
                if text and not await asyncio.to_thread(self.inputs.check, "machine", text):
                    return [err(inputcheck.CODE, inputcheck.REFUSAL)]
                self.store.set_profile_machine(sess.player.name, text)
                return [ok()]
            options = self.privacy_options()
            if key not in options:
                return [err("BADKEY", "the fields are machine and %s" % ", ".join(options))]
            if value.lower() not in ("on", "off"):
                return [err("BADVALUE", "a value is on or off")]
            self.store.set_choice(sess.player.name, key, value.lower() == "on", self.privacy_default(key))
            return [ok()]
        if len(pos) > 1 or (pos and not NAME_RE.match(pos[0])):
            return [err("SYNTAX", "PROFILE [name] or PROFILE SET key value")]
        p = self.players.get(pos[0].lower()) if pos else sess.player
        if p is None or getattr(p, "pending", 0):
            return [err("NOPLAYER", "there is no player by that name")]
        out = [wire.join("PROFILE", "NAME", p.name)]
        pref = "" if getattr(p, "suspended", False) else self.store.profile_machine(p.name)
        if pref:
            out.append(wire.join("PROFILE", "PREFERRED", pref))
        hidden = self.store.choice(p.name, "stats.hidden")
        mine = p is sess.player
        if mine:
            out += [wire.join("PROFILE", k, "on" if self.privacy_choice(p.name, k) else "off")
                    for k in self.privacy_options()]
        if hidden:
            out.append("PROFILE\tHIDDEN")        # the statistics below are shown to this player alone
            if not mine:
                return out + [ok()]
        if self.scores_shown() and not bots.is_bot(p):
            pts, wins, draws, losses, resigns, games = self.store.score(p.name)
            rank = next((r[0] for r in self.leaderboard(private=hidden) if r[1] == p.name), None) if games else None
            out.append(wire.join("PROFILE", "SCORE", pts, wins, draws, losses, resigns, rank or "-"))
        top = Limits.profile_top
        out += [wire.join("PROFILE", "GAME", v, n) for v, n in self.store.stats(p.name, "game", top)]
        out += [wire.join("PROFILE", "PROGRAM", n, v) for v, n in self.store.stats(p.name, "prog", top)]
        out += [wire.join("PROFILE", "MACHINE", n, v) for v, n in self.store.stats(p.name, "mach", top)]
        return [l[:MAXLINE] for l in out] + [ok()]

    # ---- the leaderboard (TOP) -------------------------------------------------------------------------
    async def cmd_top(self, sess, pos, opts):
        """TOP [n] [game=type]: the leaderboard, RANK rank name points wins draws losses resigns for the first
        n players (Limits.top_default, at most Limits.top_max), by every game or one; then OK count, the
        players with a score. Bots are never listed. Allowed before signing in; ERROR NOSCORES when the setting
        scores.show is off."""
        if not self.scores_shown():
            return [err("NOSCORES", "this parlor shows no scores")]
        most = None
        if pos and pos[0] != "":
            if not pos[0].isdigit():
                return [err("SYNTAX", "TOP [n] [game=type]")]
            most = int(pos[0])
        most = Limits.top_default if most is None else max(1, min(most, Limits.top_max))
        gtype = None
        if "game" in opts:
            game = opts["game"].lower()
            gtype = next((k for k, p in self.plugins.items() if game in (k, p.info["type"])), None)
            if gtype is None:
                return [err("NOGAME", "this parlor does not host that game")]
        board = self.leaderboard(gtype)
        return [wire.join("RANK", *r[:7]) for r in board[:most]] + [ok(len(board))]

    # ---- a little data kept with a table (TABLEDATA): server extensions ------------------------------
    def may_see(self, sess, t):
        name = sess.player.name
        return self.sees(t, name) or name in t.watchers

    @staticmethod
    def tdata_key(key):
        key = (key or "").lower()
        if not TDATA_KEY_RE.match(key) or len(key) > Limits.tdata_key_len:
            return None, [err("BADKEY", "a key is 1 to %d of a-z 0-9 _ -" % Limits.tdata_key_len)]
        return key, None

    async def cmd_tabledata(self, sess, pos, opts):
        """TABLEDATA LIST table: the table's data, TABLEDATA key value each, by key, then OK. TABLEDATA SET table key
        value: keep a value with the table. TABLEDATA DELETE table key: forget a key. Extension channel only."""
        if not sess.frontend:
            return [err("NOTFRONTEND", "TABLEDATA is only for server extensions")]
        sub = pos[0].upper()
        need = {"LIST": 2, "SET": 4, "DELETE": 3}.get(sub)
        if need is None or len(pos) != need:
            return [err("SYNTAX", "TABLEDATA LIST table, TABLEDATA SET table key value or TABLEDATA DELETE table key")]
        t, e = self.table_for(pos[1:])
        if e:
            return e
        if not self.may_see(sess, t):
            return [err("PRIVATE", "this table is by invitation only")]
        if sub == "LIST":
            return [wire.join("TABLEDATA", *kv) for kv in sorted(t.data.items())] + [ok()]
        key, e = self.tdata_key(pos[2])
        if e:
            return e
        if sub == "DELETE":
            if key in t.data:
                self.set_data(t, key, None)
            return [ok()]
        value = wire.text_in(pos[3]).strip()
        if not value or len(value) > Limits.tdata_value_len or not printable(value):
            return [err("BADVALUE", "a value is 1 to %d printable ASCII characters" % Limits.tdata_value_len)]
        if key not in t.data and sum(1 for k in t.data if k != INTEGRITY_KEY) >= Limits.tdata_keys:
            return [err("LIMIT", "at most %d keys a table; TABLEDATA DELETE one first" % Limits.tdata_keys)]
        self.set_data(t, key, value)
        return [ok()]

    # ---- a table marked integrity=false (INTEGRITY) ------------------------------------------------------------
    async def disclose(self, t, why):
        """Mark a table integrity=false: the server gives out something it normally keeps (every rack, the bag),
        and why says what. One way: the mark stays for the rest of the game and the game goes on as before. The
        first reason is kept; marking again changes nothing. The core shows the mark (LIST, the body of a BOARD)
        and tells the table with the event INTEGRITY false why, and a BOARD follows while a game runs. The caller
        saves the table, and holds t.cond."""
        if t.no_integrity is not None:
            return False
        self.set_data(t, INTEGRITY_KEY, "false " + why)
        self.event(t, ["INTEGRITY", "false", why])
        if t.state is not None and t.status == "playing":
            await self.make_board(t, t.state)
        return True

    async def cmd_integrity(self, sess, pos, opts):
        """INTEGRITY table false text (extension channel only): the extension's program receives what the server
        normally keeps at this table (Networdz is sent every rack and the bag), so the table is marked
        integrity=false, with text saying what (docs/protocol.md, Tables marked integrity=false). Only a player
        seated there or its creator may, before the game is over. One way: OK when the table is marked already,
        which keeps its first reason."""
        if not sess.frontend:
            return [err("NOTFRONTEND", "INTEGRITY is only for server extensions")]
        t, e = self.table_for(pos)
        if e:
            return e
        why = "".join(c for c in wire.text_in(pos[2]) if " " <= c <= "~").strip()
        if pos[1].lower() != "false" or not why:
            return [err("SYNTAX", "INTEGRITY table false text")]
        if len(why) > Limits.integrity_why_len:
            return [err("BADVALUE", "the text is 1 to %d printable ASCII characters" % Limits.integrity_why_len)]
        async with t.cond:
            name = sess.player.name
            if t.seat_of(name) < 0 and name.lower() != t.owner.lower():
                return [err("NOTSEATED", "only the table's creator or a player seated there can mark it")]
            if t.status == "done":
                return [err("STATE", "the game is over")]
            if await self.disclose(t, why):
                self.save(t)
                t.cond.notify_all()
        return [ok()]

    # ---- notices for players away from the table (NOTICES) ----------------------------------------
    async def cmd_notices(self, sess, pos, opts):
        """NOTICES: the current notice number. NOTICES n [secs]: the notices after n (waiting up to secs, at most
        Limits.notice_wait, while there are none, or until the client sends another line) for the players who
        listed their kind under the PREFS key notify in this connection's namespace: NOTICE seq kind table name
        token who type/ver, then OK seq. An extension in NOTICE_FORGET (the Play extension) also gets a line
        NOTICES FORGET name for each account deleted since it last asked, before the notices, and a wait ends
        when there is one. Extension channel only; a number past the last (the core restarted) counts from 0."""
        if not sess.frontend:
            return [err("NOTFRONTEND", "NOTICES is only for server extensions")]
        if not pos:
            return [ok(self.notice_seq)]
        n = wire.number(pos[0])
        secs = wire.number(pos[1], 0, Limits.notice_wait) if len(pos) > 1 else 0
        if n is None or secs is None:
            return [err("SYNTAX", "NOTICES [n [secs]]")]
        if n > self.notice_seq:
            n = 0
        told = self.notice_forget.get(sess.frontend, [])        # the names this extension is to forget (one list)
        if secs and self.notice_seq <= n and not told:
            await self.wait_for_change(sess, self.notice_cond, lambda: self.notice_seq > n or bool(told), secs)
        ns, wants = self.pref_ns(sess), {}
        out = [wire.join("NOTICES", "FORGET", name) for name in told]
        told.clear()
        for seq, kind, tid, name, who, typ, say in self.notices:
            if seq <= n:
                continue
            key = name.lower()
            if key not in wants:
                words = (self.store.pref_get(ns, key, NOTICE_PREF) or "").split()
                wants[key] = (set(words[0].split(",")) if words else set(),
                              words[1] if len(words) > 1 and NOTICE_TOKEN_RE.match(words[1]) else "-")
            kinds, token = wants[key]
            text = wire.join("NOTICE", seq, kind, tid, name, token, who, typ)
            if kind in kinds and len(text) <= MAXLINE:
                out.append(text)
                if say:             # what the one who sat down plays with, for the line before
                    out.append(wire.join("NOTICEDETAIL", "CLIENT", say))
        return out + [ok(self.notice_seq)]

    # ---- privacy options: PROFILE SET --------------------------------------------------------------------------
    @staticmethod
    def privacy_default(key):
        """What an option is for a player who never chose: off, except mail.invites."""
        return invitemail.OPTION_DEFAULT if key == invitemail.OPTION else False

    def privacy_choice(self, who, key):
        return self.store.choice(who, key, self.privacy_default(key))

    # ---- a little data per extension and player (PREFS) ------------------------------------
    @staticmethod
    def pref_ns(sess):
        """The namespace a connection's PREFS requests use: the server extension's key name, the one its
        TLS handshake proved (never a word of the request), or NATIVE_NS on the public port. The two web
        frontends, the 1997 pages (web) and ParlorNet Play (play), share one namespace (PREF_SHARED), so a
        player's choices there, such as the Grid Words colors, follow them from one to the other."""
        ns = sess.frontend or NATIVE_NS
        return PREF_SHARED.get(ns, ns)

    async def cmd_prefs(self, sess, pos, opts):
        """PREFS GET key | SET key value | DELETE key | LIST: the signed-in player's data in this connection's
        namespace (pref_ns), as PREF key value lines. There is no way to name another player or another namespace."""
        sub = pos[0].upper()
        ns, who = self.pref_ns(sess), sess.player.name.lower()
        if sub == "LIST" and len(pos) == 1:
            return [wire.join("PREF", *kv) for kv in self.store.prefs(ns, who)] + [ok()]
        if sub not in ("GET", "SET", "DELETE") or len(pos) < 2 or (sub != "SET" and len(pos) > 2) \
                or (sub == "SET" and len(pos) < 3):
            return [err("SYNTAX", "PREFS GET key, PREFS SET key value, PREFS DELETE key or PREFS LIST")]
        key = pos[1].lower()
        if not PREF_KEY_RE.match(key) or len(key) > Limits.pref_key_len:
            return [err("BADKEY", "a key is 1 to %d of A-Z a-z 0-9 _ -" % Limits.pref_key_len)]
        if sub == "GET":
            value = self.store.pref_get(ns, who, key)
            return ([wire.join("PREF", key, value)] if value is not None else []) + [ok()]
        if sub == "DELETE":
            self.store.pref_del(ns, who, key)
            return [ok()]
        value = wire.text_in(pos[2])
        if not value or len(value) > Limits.pref_value_len or not all(" " <= c <= "~" for c in value):
            return [err("BADVALUE", "a value is 1 to %d printable ASCII characters" % Limits.pref_value_len)]
        have = dict(self.store.prefs(ns, who))
        have[key] = value
        if len(have) > Limits.pref_keys:
            return [err("LIMIT", "at most %d keys; PREFS DELETE one first" % Limits.pref_keys)]
        if sum(len(k) + len(v) for k, v in have.items()) > Limits.pref_bytes:
            return [err("LIMIT", "at most %d bytes of keys and values" % Limits.pref_bytes)]
        self.store.pref_set(ns, who, key, value)
        return [ok()]


async def serve(host, port, plugin_dir, name, db=":memory:", auth="password", auth_label=None, admin_port=None,
                motd="", extra_settings=None, admin_telnet=None, frontend_host="127.0.0.1", frontend_port=None,
                keys=None, signup=None, admin_host="127.0.0.1", phrases_file=None, terms="", blocked_words_file=None,
                assess_file=None):
    """frontend_port: the frontend channel (TLS 1.3, a pre-shared key per frontend
    from the keys directory); admin_port: the admin socket (parlord/admin.py), on
    127.0.0.1, also TLS 1.3 but only for keys with the admin role; admin_telnet:
    the admin adapter's port, named in the first-launch banner."""
    from .admin import ADMIN_TELNET_PORT, Admin
    srv = Server(plugin_dir, name, db, auth, auth_label, signup)
    srv.default_motd = motd
    srv.default_terms = terms
    srv.phrases = phrases.load(phrases_file)
    blocked = inputcheck.load(blocked_words_file)
    if blocked:
        srv.inputs.add(blocked)
    inputcheck.load_assessor(assess_file)       # a deployment's own assess_user_input, if the setting names a file
    for k, v in (extra_settings or {}).items():
        srv.settings.setdefault(k, v)       # from a settings file (secrets): not written to the database
    srv.name = srv.accounts.server_name = srv.settings.get("server.name") or name
    srv.use_auth()
    await srv.load_plugins()
    srv.load_state()
    srv.alerts.event("server.started", "The server started.", "the server started", "")
    servers = [await asyncio.start_server(srv.handle, host, port, limit=1024)]
    srv.public_port = servers[0].sockets[0].getsockname()[1]
    where = "%s:%d" % (host, port)
    if keys and (frontend_port or admin_port):
        srv.keyring = frontends.Keyring(keys)
    if frontend_port and srv.keyring:
        servers.append(await asyncio.start_server(srv.handle_frontend, frontend_host, frontend_port, limit=1024))
        where += ", extensions on %s:%d (TLS 1.3, %d enrolled)" % (frontend_host, frontend_port,
                                                                  len(srv.keyring.load()))
    admin = admin_server = None
    if admin_port and srv.keyring:
        admin = Admin(srv, admin_telnet or ADMIN_TELNET_PORT)
        admin_server = await asyncio.start_server(admin.handle, admin_host, admin_port, limit=65536)
        servers.append(admin_server)
        where += ", admin on %s:%d (TLS 1.3, admin keys)" % (admin_host, admin_port)
    sweeper = asyncio.create_task(srv.sweep_forever())
    print("parlord: %s on %s, games: %s" % (srv.name, where, ", ".join(srv.plugins) or "none"), flush=True)
    if admin:
        admin.print_banner()
    try:
        await asyncio.gather(*(s.serve_forever() for s in servers))
    finally:
        sweeper.cancel()
        if admin_server:
            admin_server.close()
        for p in srv.plugins.values():
            p.stop()
