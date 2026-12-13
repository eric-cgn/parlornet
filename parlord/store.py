"""SQLite storage for parlord: players, sessions, tables (with game state), events, one stored state for
every board update, invitations, each table's data, the turns played (who, with which client program, on
which machine), the players' profiles and their scores, and the sign-in keys of the computers where players
stay signed in. Passwords (temporary ones too) are stored as scrypt hashes, session ids and sign-in keys as
SHA-256 hashes, and the mail tables' addresses as keyed hashes (docs/security-design.md, data at rest).

The schema is made once, in an empty database file. Nothing reads an older format, with two exceptions. A
reports table made before reports had the "illegal" flag gets that column when the database is opened. A
scored table made before it had the "ranked" flag gets that column, and the totals in scores are counted
again without the games of private tables (Store.count_ranked).

Write-through: every change is saved when it happens, and the server loads
everything back on start, so a restart loses nothing."""
import hashlib
import hmac
import json
import os
import secrets
import sqlite3
import threading
import time
from contextlib import contextmanager

from . import bots
from .events import UNKNOWN, unname_event

MET_MAX = 200       # players met, kept for each account (met_add): past it, the one met longest ago is forgotten

SCHEMA = """
CREATE TABLE players (
    key TEXT PRIMARY KEY, name TEXT NOT NULL, cred TEXT NOT NULL DEFAULT '', temp TEXT NOT NULL DEFAULT '',
    pending REAL NOT NULL DEFAULT 0, created REAL NOT NULL, last_seen REAL NOT NULL, email TEXT,
    verified INTEGER NOT NULL DEFAULT 0, suspended INTEGER NOT NULL DEFAULT 0, fails INTEGER NOT NULL DEFAULT 0,
    locked_until REAL NOT NULL DEFAULT 0, missed_at REAL NOT NULL DEFAULT 0,
    agreed_at REAL NOT NULL DEFAULT 0, agreed_hash TEXT NOT NULL DEFAULT '', muted INTEGER NOT NULL DEFAULT 0);
CREATE TABLE tables (
    id TEXT PRIMARY KEY, gtype TEXT NOT NULL, rules TEXT NOT NULL, options TEXT NOT NULL,
    seed INTEGER NOT NULL, seats TEXT NOT NULL, status TEXT NOT NULL, state TEXT,
    seq INTEGER NOT NULL, turn_secs INTEGER NOT NULL, turn_seat INTEGER NOT NULL,
    deadline REAL NOT NULL, created REAL NOT NULL, touched REAL NOT NULL,
    vis TEXT NOT NULL DEFAULT 'public', owner TEXT NOT NULL DEFAULT '', gone TEXT NOT NULL DEFAULT '[]',
    clients TEXT NOT NULL DEFAULT '{}', rule_lines TEXT NOT NULL DEFAULT '[]');
CREATE TABLE invites (
    table_id TEXT NOT NULL, key TEXT NOT NULL, name TEXT NOT NULL, inviter TEXT NOT NULL,
    seat INTEGER NOT NULL, at REAL NOT NULL, PRIMARY KEY (table_id, key));
CREATE TABLE events (
    table_id TEXT NOT NULL, seq INTEGER NOT NULL, text TEXT NOT NULL, at REAL NOT NULL,
    who TEXT NOT NULL DEFAULT '', client TEXT NOT NULL DEFAULT '', machine TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (table_id, seq));
CREATE TABLE boards (
    table_id TEXT NOT NULL, seq INTEGER NOT NULL, state TEXT NOT NULL, quiet TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (table_id, seq)) WITHOUT ROWID;
CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE sessions (
    hash TEXT PRIMARY KEY, player TEXT NOT NULL, frontend TEXT NOT NULL, method TEXT NOT NULL,
    created REAL NOT NULL, used REAL NOT NULL, fp TEXT NOT NULL DEFAULT '', devkey INTEGER NOT NULL DEFAULT 0);
CREATE TABLE signin_keys (player TEXT NOT NULL, n INTEGER NOT NULL, hash TEXT NOT NULL UNIQUE,
    frontend TEXT NOT NULL DEFAULT '', label TEXT NOT NULL DEFAULT '', created REAL NOT NULL, used REAL NOT NULL,
    PRIMARY KEY (player, n));
CREATE TABLE email_log (addr TEXT NOT NULL, name TEXT NOT NULL, at REAL NOT NULL, new INTEGER NOT NULL,
    kind TEXT NOT NULL DEFAULT 'signup', source TEXT NOT NULL DEFAULT '', inviter TEXT NOT NULL DEFAULT '');
CREATE TABLE email_blocked (addr TEXT PRIMARY KEY, why TEXT NOT NULL, at REAL NOT NULL);
CREATE TABLE trusted (key TEXT NOT NULL, source TEXT NOT NULL, at REAL NOT NULL,
    PRIMARY KEY (key, source));
CREATE TABLE prefs (ns TEXT NOT NULL, player TEXT NOT NULL, key TEXT NOT NULL, value TEXT NOT NULL,
    PRIMARY KEY (ns, player, key));
CREATE TABLE signup_cooldown (h TEXT PRIMARY KEY, until REAL NOT NULL);
CREATE TABLE tdata (table_id TEXT NOT NULL, key TEXT NOT NULL, value TEXT NOT NULL,
    PRIMARY KEY (table_id, key));
CREATE TABLE turns (table_id TEXT NOT NULL, seq INTEGER NOT NULL, at REAL NOT NULL, gtype TEXT NOT NULL,
    vis TEXT NOT NULL, seat INTEGER NOT NULL, name TEXT NOT NULL, client TEXT NOT NULL DEFAULT '',
    machine TEXT NOT NULL DEFAULT '', say TEXT NOT NULL DEFAULT '', PRIMARY KEY (table_id, seq));
CREATE INDEX turns_at ON turns (at);
CREATE TABLE profiles (player TEXT PRIMARY KEY, machine TEXT NOT NULL DEFAULT '');
CREATE TABLE playstats (player TEXT NOT NULL, kind TEXT NOT NULL, value TEXT NOT NULL,
    n INTEGER NOT NULL, last REAL NOT NULL, PRIMARY KEY (player, kind, value));
CREATE TABLE scores (player TEXT PRIMARY KEY, points INTEGER NOT NULL DEFAULT 0,
    wins INTEGER NOT NULL DEFAULT 0, draws INTEGER NOT NULL DEFAULT 0, losses INTEGER NOT NULL DEFAULT 0,
    resigns INTEGER NOT NULL DEFAULT 0, games INTEGER NOT NULL DEFAULT 0, last REAL NOT NULL DEFAULT 0);
CREATE TABLE scored (table_id TEXT NOT NULL, player TEXT NOT NULL, gtype TEXT NOT NULL,
    points INTEGER NOT NULL, reason TEXT NOT NULL, at REAL NOT NULL, ranked INTEGER NOT NULL DEFAULT 1,
    PRIMARY KEY (table_id, player));
CREATE INDEX scored_at ON scored (at);
CREATE TABLE choices (player TEXT NOT NULL, key TEXT NOT NULL, value TEXT NOT NULL,
    PRIMARY KEY (player, key));
CREATE TABLE met (player TEXT NOT NULL, other TEXT NOT NULL, at REAL NOT NULL,
    PRIMARY KEY (player, other));
CREATE INDEX met_other ON met (other);
CREATE TABLE allowance (month TEXT NOT NULL, class TEXT NOT NULL, player TEXT NOT NULL,
    secs REAL NOT NULL, PRIMARY KEY (month, class, player));
CREATE TABLE ignores (player TEXT NOT NULL, target TEXT NOT NULL, at REAL NOT NULL,
    PRIMARY KEY (player, target));
CREATE INDEX ignores_target ON ignores (target);
CREATE TABLE reports (
    id INTEGER PRIMARY KEY AUTOINCREMENT, at REAL NOT NULL, reporter TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT '', reported TEXT NOT NULL DEFAULT '', table_id TEXT NOT NULL DEFAULT '',
    game TEXT NOT NULL DEFAULT '', reason TEXT NOT NULL DEFAULT '', evidence TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'new', illegal INTEGER NOT NULL DEFAULT 0);
CREATE INDEX reports_at ON reports (at);
CREATE TABLE report_boards (
    table_id TEXT NOT NULL, seq INTEGER NOT NULL, state TEXT NOT NULL, quiet TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (table_id, seq)) WITHOUT ROWID;
CREATE TABLE report_events (
    table_id TEXT NOT NULL, seq INTEGER NOT NULL, text TEXT NOT NULL, at REAL NOT NULL,
    who TEXT NOT NULL DEFAULT '', client TEXT NOT NULL DEFAULT '', machine TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (table_id, seq));
"""


class Rows:
    """A statement's rows, read while the connection was ours."""

    def __init__(self, rows):
        self.rows = rows

    def fetchall(self):
        return self.rows

    def fetchone(self):
        return self.rows[0] if self.rows else None

    def __iter__(self):
        return iter(self.rows)


class Inside:
    """The statements of one transaction (OneAtATime.transaction), which already holds the lock."""

    def __init__(self, conn):
        self.conn = conn

    def execute(self, *args):
        return Rows(self.conn.execute(*args).fetchall())


class OneAtATime:
    """The connection, one statement at a time: sign-ins run in worker threads next to the event loop,
    and sqlite3 refuses two threads in one connection at once (InterfaceError). Each statement's rows are
    read before the next statement may start."""

    def __init__(self, db):
        self.conn, self.lock = db, threading.Lock()

    def execute(self, *args):
        with self.lock:
            return Rows(self.conn.execute(*args).fetchall())

    def executescript(self, script):
        with self.lock:
            self.conn.executescript(script)

    @contextmanager
    def transaction(self):
        """One transaction: every statement made through the object it gives is kept together, or none is. No
        other statement of any thread runs until it ends, and an exception undoes all of it."""
        with self.lock:
            self.conn.execute("BEGIN IMMEDIATE")
            try:
                yield Inside(self.conn)
            except BaseException:
                self.conn.execute("ROLLBACK")
                raise
            self.conn.execute("COMMIT")

    def close(self):
        with self.lock:
            self.conn.close()


class Store:
    def __init__(self, path=":memory:"):
        self.path = path
        # sign-in work (mail, hashing) runs in worker threads; statements are short and taken one at a time
        self.db = OneAtATime(sqlite3.connect(path, isolation_level=None, check_same_thread=False))
        if path != ":memory:":
            self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA synchronous=NORMAL")
        self.db.execute("PRAGMA secure_delete=ON")     # a deleted row (a pending account's address) is overwritten
        if not self.db.execute("SELECT 1 FROM sqlite_master WHERE name='players'").fetchall():
            self.db.executescript(SCHEMA)
        elif "illegal" not in [r[1] for r in self.db.execute("PRAGMA table_info(reports)").fetchall()]:
            self.db.execute("ALTER TABLE reports ADD COLUMN illegal INTEGER NOT NULL DEFAULT 0")
        if "ranked" not in [r[1] for r in self.db.execute("PRAGMA table_info(scored)").fetchall()]:
            self.db.execute("ALTER TABLE scored ADD COLUMN ranked INTEGER NOT NULL DEFAULT 1")
            self.unrank_private()

    # ---- players --------------------------------------------------------
    def save_player(self, p):
        self.db.execute("INSERT INTO players (key, name, cred, temp, pending, created, last_seen, email, verified,"
                        " suspended, fails, locked_until, missed_at, agreed_at, agreed_hash, muted)"
                        " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
                        "ON CONFLICT(key) DO UPDATE SET cred=excluded.cred, temp=excluded.temp, "
                        "pending=excluded.pending, last_seen=excluded.last_seen, email=excluded.email, "
                        "verified=excluded.verified, suspended=excluded.suspended, fails=excluded.fails, "
                        "locked_until=excluded.locked_until, missed_at=excluded.missed_at, "
                        "agreed_at=excluded.agreed_at, agreed_hash=excluded.agreed_hash, muted=excluded.muted",
                        (p.name.lower(), p.name, p.cred, p.temp or "", p.pending or 0.0, p.created, p.last_seen,
                         p.email, int(p.verified), int(p.suspended), p.fails, p.locked_until, p.missed_at,
                         p.agreed_at or 0.0, p.agreed_hash or "", int(p.muted)))

    def delete_player(self, name, unname=True):
        """Everything the server keeps for an account goes, and its name in the text that others' records hold
        is replaced by "unknown" (see unname), all in one transaction: a failure leaves the account as it was."""
        key = name.lower()
        with self.db.transaction() as tx:
            tx.execute("DELETE FROM players WHERE key=?", (key,))
            tx.execute("DELETE FROM sessions WHERE player=?", (key,))
            tx.execute("DELETE FROM signin_keys WHERE player=?", (key,))
            tx.execute("DELETE FROM prefs WHERE player=?", (key,))
            tx.execute("DELETE FROM profiles WHERE player=?", (key,))
            tx.execute("DELETE FROM playstats WHERE player=?", (key,))
            tx.execute("DELETE FROM scores WHERE player=?", (key,))
            tx.execute("DELETE FROM scored WHERE player=?", (key,))
            tx.execute("DELETE FROM turns WHERE lower(name)=?", (key,))
            tx.execute("UPDATE events SET client='', machine='' WHERE lower(who)=?", (key,))
            tx.execute("DELETE FROM allowance WHERE player=?", (key,))
            tx.execute("DELETE FROM ignores WHERE player=? OR target=?", (key, key))
            tx.execute("DELETE FROM choices WHERE player=?", (key,))
            tx.execute("DELETE FROM met WHERE player=? OR other=?", (key, key))
            tx.execute("DELETE FROM trusted WHERE key=?", (key,))
            if unname:
                self.unname(tx, name)

    def unname(self, tx, name):
        """Replace the name of a deleted account by "unknown" in the saved text of other records, so that a player
        who takes the name later is not taken for the old one (docs/accounts.md, Names in saved text). tx: the
        transaction of delete_player.

        What changes. In a table's events: the name in a JOIN, INVITE or UNINVITE, and a whole occurrence of the
        name in a chat line (events.unname_event), and who said a chat line. In a table: its seat list. The
        invitations the account made, and the ones made to it, which go. The mail log's name and inviter.

        What does not change. The reports and the copies of tables that reports keep (reports, report_events,
        report_boards): they are for handling abuse, and the account's own deletion does not end them (they go
        after reports.keep_days). The turns and scores of the account were deleted above. The tables' stored game
        states and the tables' data hold no names."""
        key = name.lower()
        for tid, seq, text, who in tx.execute(
                "SELECT table_id, seq, text, who FROM events WHERE instr(lower(text), ?) > 0 OR lower(who) = ?",
                (key, key)).fetchall():
            new_text, new_who = unname_event(text, name), UNKNOWN if who.lower() == key else who
            if (new_text, new_who) != (text, who):
                tx.execute("UPDATE events SET text=?, who=? WHERE table_id=? AND seq=?", (new_text, new_who, tid, seq))
        for tid, seats, owner in tx.execute("SELECT id, seats, owner FROM tables").fetchall():
            names = json.loads(seats)
            new = [UNKNOWN if s and s.lower() == key else s for s in names]
            if new != names or owner.lower() == key:
                tx.execute("UPDATE tables SET seats=?, owner=? WHERE id=?",
                           (json.dumps(new), "" if owner.lower() == key else owner, tid))
        tx.execute("DELETE FROM invites WHERE key=?", (key,))
        tx.execute("UPDATE invites SET inviter=? WHERE lower(inviter)=?", (UNKNOWN, key))
        tx.execute("UPDATE email_log SET name=? WHERE name=?", (UNKNOWN, key))
        tx.execute("UPDATE email_log SET inviter=? WHERE inviter=?", (UNKNOWN, key))

    # ---- what the server holds about connections and tables, read for the evidence export (parlord/evidence.py) -----
    def reports_about(self, name, most=200):
        """The reports that name a player (as lower case or as typed), oldest first, as dicts of REPORT_COLS."""
        rows = self.db.execute("SELECT %s FROM reports WHERE lower(reported)=? ORDER BY id LIMIT ?"
                               % ", ".join(self.REPORT_COLS), (name.lower(), most)).fetchall()
        return [dict(zip(self.REPORT_COLS, r)) for r in rows]

    def event_rows(self, tid, most, copy=False):
        """[(seq, text, at, who)] of a table's stored events, oldest first, the latest most of them. copy: the
        events a report kept for the table (report_events) instead of the table's own."""
        rows = self.db.execute("SELECT seq, text, at, who FROM %s WHERE table_id=? ORDER BY seq DESC LIMIT ?"
                               % ("report_events" if copy else "events"), (tid, most)).fetchall()
        return list(reversed(rows))

    def sessions_of(self, key):
        """[(frontend, method, created, used)] of a player's sessions (never the hash of an id)."""
        return self.db.execute("SELECT frontend, method, created, used FROM sessions WHERE player=? ORDER BY created",
                               (key,)).fetchall()

    def trusted_of(self, key):
        """[(client address, when)] of the addresses a player signed in from lately."""
        return self.db.execute("SELECT source, at FROM trusted WHERE key=? ORDER BY at", (key,)).fetchall()

    def mail_log_of(self, name):
        """[(when, kind, asking address, inviter)] of the mails in the log about a name (never the address)."""
        return self.db.execute("SELECT at, kind, source, inviter FROM email_log WHERE name=? ORDER BY at",
                               (name.lower(),)).fetchall()

    def allowance_of(self, player):
        """[(month, class, seconds)] of the call time charged to a player."""
        return self.db.execute("SELECT month, class, secs FROM allowance WHERE player=? ORDER BY month, class",
                               (player,)).fetchall()

    # ---- what the server holds about one player, read for a data request (parlord/datarequest.py) ---------------
    def scored_of(self, key):
        """[(table, game, points, result, when, counted)] of the games that gave a player points, oldest first.
        counted is false for a game of a private table, which is on no board."""
        return self.db.execute("SELECT table_id, gtype, points, reason, at, ranked FROM scored WHERE player=? ORDER BY at, table_id",
                               (key,)).fetchall()

    def turns_of(self, name):
        """The turns a player played that the server still keeps, oldest first, as dicts of TURN_COLS."""
        return self._turn_rows(self.db.execute("SELECT %s FROM turns WHERE lower(name)=? ORDER BY at, rowid"
                                               % ", ".join(self.TURN_COLS), (name.lower(),)).fetchall())

    def score_last(self, key):
        """When a player's latest game was scored, as a time, or 0."""
        r = self.db.execute("SELECT last FROM scores WHERE player=?", (key,)).fetchone()
        return r[0] if r else 0.0

    def stats_of(self, key):
        """[(kind, value, n, last)] of every count kept for a player (game, prog, mach)."""
        return self.db.execute("SELECT kind, value, n, last FROM playstats WHERE player=? ORDER BY kind, n DESC, value",
                               (key,)).fetchall()

    def prefs_of(self, key):
        """[(namespace, key, value)] of everything server extensions keep for a player."""
        return self.db.execute("SELECT ns, key, value FROM prefs WHERE player=? ORDER BY ns, key", (key,)).fetchall()

    def choices_of(self, key):
        """{option: "on" or "off"} of the options a player chose (the ones that differ from the default)."""
        return dict(self.db.execute("SELECT key, value FROM choices WHERE player=?", (key,)).fetchall())

    def met_of(self, key):
        """[(name as a key, when)] of the players a player has shared a table with."""
        return self.db.execute("SELECT other, at FROM met WHERE player=? ORDER BY at, other", (key,)).fetchall()

    def ignores_of(self, key):
        """[(name as a key, when)] of the players a player ignores."""
        return self.db.execute("SELECT target, at FROM ignores WHERE player=? ORDER BY at, target", (key,)).fetchall()

    def reports_by(self, name, most=1000):
        """The reports a player filed, oldest first, as dicts of REPORT_COLS."""
        rows = self.db.execute("SELECT %s FROM reports WHERE lower(reporter)=? ORDER BY id LIMIT ?"
                               % ", ".join(self.REPORT_COLS), (name.lower(), most)).fetchall()
        return [dict(zip(self.REPORT_COLS, r)) for r in rows]

    def invites_involving(self, key):
        """[(table, invited name, inviter, seat, when)] of the waiting invitations made to or by a player."""
        return self.db.execute("SELECT table_id, name, inviter, seat, at FROM invites WHERE key=? OR lower(inviter)=?"
                               " ORDER BY at", (key, key)).fetchall()

    def chat_by(self, name, most=5000):
        """[(table, when, text)] of the chat lines a player said at tables that still exist, oldest first."""
        rows = self.db.execute("SELECT table_id, at, text FROM events WHERE lower(who)=? AND text LIKE 'CHAT%' "
                               "ORDER BY at, seq LIMIT ?", (name.lower(), most)).fetchall()
        return [(tid, at, (text.split("\t", 2) + ["", "", ""])[2]) for tid, at, text in rows]

    # ---- ignores (docs/chat-commands.md, /ignore): the names a player does not want to hear from -------------
    def add_ignore(self, player, target, at=None):
        self.db.execute("INSERT OR IGNORE INTO ignores (player, target, at) VALUES (?,?,?)",
                        (player.lower(), target.lower(), at or time.time()))

    def delete_ignore(self, player, target):
        self.db.execute("DELETE FROM ignores WHERE player=? AND target=?", (player.lower(), target.lower()))

    def load_ignores(self):
        """[(player, target)] of every ignore, as lower-case keys."""
        return self.db.execute("SELECT player, target FROM ignores ORDER BY at, rowid").fetchall()

    # ---- reports (docs/accounts.md, Handling reports): kept for reports.keep_days ---------------------------
    REPORT_COLS = ("id", "at", "reporter", "source", "reported", "table_id", "game", "reason", "evidence", "status",
                   "illegal")

    def add_report(self, at, reporter, source, reported, table_id, game, reason, evidence, illegal=False):
        """One report, with its status "new" -> its id. evidence: the chat lines, as text. illegal: the reporter
        marked it as something that may be illegal."""
        self.db.execute("INSERT INTO reports (at, reporter, source, reported, table_id, game, reason, evidence, illegal)"
                        " VALUES (?,?,?,?,?,?,?,?,?)",
                        (at, reporter, source, reported, table_id, game, reason, evidence, int(bool(illegal))))
        return self.db.execute("SELECT MAX(id) FROM reports").fetchone()[0]

    def reports(self, most=50, status=None):
        """The latest reports as dicts of REPORT_COLS (status: only those with it). The new reports marked as
        possibly illegal come first, then the rest, newest first."""
        q = "SELECT %s FROM reports" % ", ".join(self.REPORT_COLS)
        a = []
        if status:
            q += " WHERE status=?"
            a.append(status)
        rows = self.db.execute(q + " ORDER BY (illegal = 1 AND status = 'new') DESC, id DESC LIMIT ?",
                               a + [most]).fetchall()
        return [dict(zip(self.REPORT_COLS, r)) for r in rows]

    def reports_naming(self, name):
        """How many reports name a player, as the one who reported or the one reported."""
        key = name.lower()
        return self.db.execute("SELECT COUNT(*) FROM reports WHERE lower(reporter)=? OR lower(reported)=?",
                               (key, key)).fetchone()[0]

    def report(self, rid):
        r = self.db.execute("SELECT %s FROM reports WHERE id=?" % ", ".join(self.REPORT_COLS), (rid,)).fetchone()
        return dict(zip(self.REPORT_COLS, r)) if r else None

    def set_report_status(self, rid, status):
        self.db.execute("UPDATE reports SET status=? WHERE id=?", (status, rid))

    def delete_report(self, rid):
        self.db.execute("DELETE FROM reports WHERE id=?", (rid,))
        self.forget_report_copies()

    def copy_for_report(self, tid):
        """Copy a table's stored states and events into the report records (report_boards, report_events), the
        part that an earlier report of the same table has not copied yet. Reports of one table share the copy.
        Table numbers are never used again, so the table's number is the copy's key."""
        for table, report in (("boards", "report_boards"), ("events", "report_events")):
            cols = "table_id, seq, state, quiet" if table == "boards" else "table_id, seq, text, at, who, client, machine"
            have = self.db.execute("SELECT COALESCE(MAX(seq), 0) FROM %s WHERE table_id=?" % report, (tid,)).fetchone()[0]
            self.db.execute("INSERT OR REPLACE INTO %s (%s) SELECT %s FROM %s WHERE table_id=? AND seq>?"
                            % (report, cols, cols, table), (tid, have))

    def report_copy(self, tid):
        """(the events, the boards) a report kept for a table: ([(seq, text)], [(seq, state as JSON text, quiet)])."""
        events = self.db.execute("SELECT seq, text FROM report_events WHERE table_id=? ORDER BY seq", (tid,)).fetchall()
        boards = self.db.execute("SELECT seq, state, quiet FROM report_boards WHERE table_id=? ORDER BY seq",
                                 (tid,)).fetchall()
        return events, boards

    def forget_report_copies(self):
        """The copies of tables that no report names any more go."""
        self.db.execute("DELETE FROM report_boards WHERE table_id NOT IN (SELECT table_id FROM reports)")
        self.db.execute("DELETE FROM report_events WHERE table_id NOT IN (SELECT table_id FROM reports)")

    def report_count(self, since, reporter=None, source=None):
        """Reports made since a time, by one reporter (a name, lower case) or from one address."""
        q, a = "SELECT COUNT(*) FROM reports WHERE at >= ?", [since]
        if reporter is not None:
            q += " AND lower(reporter)=?"
            a.append(reporter.lower())
        if source is not None:
            q += " AND source=?"
            a.append(source)
        return self.db.execute(q, a).fetchone()[0]

    def open_reports(self):
        """(how many reports are still new, when the oldest came in)."""
        n, oldest = self.db.execute("SELECT COUNT(*), MIN(at) FROM reports WHERE status='new'").fetchone()
        return n, oldest or 0.0

    def forget_reports(self, before):
        """The reports older than a time go, with the table copies that no report names any more. Returns how
        many reports went."""
        n = self.db.execute("SELECT COUNT(*) FROM reports WHERE at < ?", (before,)).fetchone()[0]
        if n:
            self.db.execute("DELETE FROM reports WHERE at < ?", (before,))
            self.forget_report_copies()
        return n

    # ---- a player's own choices (PRV): options kept per player, only when they differ from the default -----
    def choice(self, player, key, default=False):
        """True when the option is on for the player: what they chose, else default (what an account has
        until its player chooses)."""
        r = self.db.execute("SELECT value FROM choices WHERE player=? AND key=?", (player.lower(), key)).fetchone()
        return default if r is None else r[0] == "on"

    def set_choice(self, player, key, on, default=False):
        """Keep the player's choice. A choice that is the default is not kept, so an account that never chose
        and one that chose the default are the same."""
        if on == default:
            self.db.execute("DELETE FROM choices WHERE player=? AND key=?", (player.lower(), key))
        else:
            self.db.execute("INSERT OR REPLACE INTO choices (player, key, value) VALUES (?,?,?)",
                            (player.lower(), key, "on" if on else "off"))

    def choosers(self, key):
        """The players (as keys) who turned the option on."""
        return {r[0] for r in self.db.execute("SELECT player FROM choices WHERE key=? AND value='on'", (key,))}

    # ---- the players each player has shared a table with (invites.known) ---------------------------------------
    def met_add(self, a, b, at=None):
        """Two players were seated at one table: each now knows the other. A player keeps at most MET_MAX
        names; past it, the one they met longest ago is forgotten."""
        at = at or time.time()
        for x, y in ((a.lower(), b.lower()), (b.lower(), a.lower())):
            if x == y:
                continue
            self.db.execute("INSERT INTO met (player, other, at) VALUES (?,?,?) "
                            "ON CONFLICT(player, other) DO UPDATE SET at=excluded.at", (x, y, at))
            self.trim_met(x)

    def trim_met(self, player):
        n = self.db.execute("SELECT COUNT(*) FROM met WHERE player=?", (player,)).fetchone()[0]
        if n > MET_MAX:
            self.db.execute("DELETE FROM met WHERE player=? AND other IN (SELECT other FROM met WHERE player=? "
                            "ORDER BY at, other LIMIT ?)", (player, player, n - MET_MAX))

    def has_met(self, a, b):
        return bool(self.db.execute("SELECT 1 FROM met WHERE player=? AND other=?",
                                    (a.lower(), b.lower())).fetchall())

    # ---- profiles (PROFILE): what the player entered, and the facts counted from their play ----------
    def profile_machine(self, player):
        r = self.db.execute("SELECT machine FROM profiles WHERE player=?", (player.lower(),)).fetchone()
        return r[0] if r else ""

    def set_profile_machine(self, player, machine):
        if machine:
            self.db.execute("INSERT OR REPLACE INTO profiles (player, machine) VALUES (?,?)", (player.lower(), machine))
        else:
            self.db.execute("DELETE FROM profiles WHERE player=?", (player.lower(),))

    def bump_stat(self, player, kind, value, at=None):
        """Count one more of something a player did on a public table: kind "game" (a game of type value
        played to its end), "prog" (a turn with the client program value) or "mach" (a turn on the machine)."""
        if not value:
            return
        self.db.execute("INSERT INTO playstats (player, kind, value, n, last) VALUES (?,?,?,1,?) "
                        "ON CONFLICT(player, kind, value) DO UPDATE SET n=n+1, last=excluded.last",
                        (player.lower(), kind, value, at or time.time()))

    def stats(self, player, kind, most):
        """[(value, n)] of one kind for a player, the most first (then the latest), at most most."""
        return self.db.execute("SELECT value, n FROM playstats WHERE player=? AND kind=? ORDER BY n DESC, last DESC"
                               " LIMIT ?", (player.lower(), kind, most)).fetchall()

    # ---- scores (TOP, PROFILE SCORE): the totals since the last reset, and each game's points per player -------
    # A reset empties the totals (scores) and starts the per-game counts afresh (meta scores:since); the record
    # of each game's points (scored) stays, as the tables, events and turns do. A game of a private table is
    # recorded in scored with ranked 0 and is left out of the totals, so no public standing shows it.
    SCORE_COLS = ("points", "wins", "draws", "losses", "resigns", "games")
    REASON_COL = {"win": "wins", "draw": "draws", "loss": "losses", "resign": "resigns", "timeout": "resigns"}

    def add_scores(self, tid, gtype, rows, at=None, ranked=True):
        """A game ended: rows [(player, points, reason)], reason win, draw, loss, resign or timeout. A game
        counts once for each player (a second call for the same table and player changes nothing). With ranked
        false the rows are only recorded, and the totals and the boards do not change."""
        at = at or time.time()
        for player, points, reason in rows:
            key = player.lower()
            if self.db.execute("SELECT 1 FROM scored WHERE table_id=? AND player=?", (tid, key)).fetchone():
                continue
            self.db.execute("INSERT INTO scored (table_id, player, gtype, points, reason, at, ranked)"
                            " VALUES (?,?,?,?,?,?,?)", (tid, key, gtype, points, reason, at, int(bool(ranked))))
            if not ranked:
                continue
            col = self.REASON_COL[reason]
            self.db.execute("INSERT INTO scores (player, points, %s, games, last) VALUES (?,?,1,1,?) "
                            "ON CONFLICT(player) DO UPDATE SET points=points+excluded.points, %s=%s+1, "
                            "games=games+1, last=excluded.last" % (col, col, col), (key, points, at))

    def unrank_private(self):
        """For a database made before scored had its ranked flag: the games of tables that are private, as the
        tables still held and the turns still kept say, are marked ranked 0, except those where a bot took a
        turn (a game against the bot counts at any table). The totals are then counted again. The visibility of
        a table is not kept once the table is gone and its turns are forgotten, so such a game stays ranked."""
        names = ",".join("'%s'" % n for n in bots.NAMES)
        self.db.execute(
            "UPDATE scored SET ranked=0 WHERE (table_id IN (SELECT id FROM tables WHERE vis='private')"
            " OR table_id IN (SELECT table_id FROM turns WHERE vis='private'))"
            " AND table_id NOT IN (SELECT table_id FROM turns WHERE lower(name) IN (%s))" % names)
        self.count_ranked()

    def count_ranked(self):
        """The totals in scores counted again from scored: the ranked games since the last reset."""
        since = float(self.get("scores:since", "0") or 0)
        self.db.execute("DELETE FROM scores")
        self.db.execute(
            "INSERT INTO scores (player, points, wins, draws, losses, resigns, games, last)"
            " SELECT player, SUM(points), SUM(reason = 'win'), SUM(reason = 'draw'), SUM(reason = 'loss'),"
            " SUM(reason IN ('resign', 'timeout')), COUNT(*), MAX(at) FROM scored WHERE ranked=1 AND at >= ?"
            " GROUP BY player", (since,))

    def score(self, player):
        """(points, wins, draws, losses, resigns, games) of a player since the last reset; zeros for none."""
        r = self.db.execute("SELECT %s FROM scores WHERE player=?" % ", ".join(self.SCORE_COLS),
                            (player.lower(),)).fetchone()
        return tuple(r) if r else (0,) * len(self.SCORE_COLS)

    def scoreboard(self, gtype=None):
        """[(player, points, wins, draws, losses, resigns, games)] of every player with a game since the last
        reset, the most points first (then the most wins, the fewest games, the name); with gtype, the points
        earned in that game alone."""
        order = " ORDER BY 2 DESC, 3 DESC, 7 ASC, 1 ASC"
        if gtype is None:
            return self.db.execute("SELECT player, %s FROM scores WHERE games > 0" % ", ".join(self.SCORE_COLS)
                                   + order).fetchall()
        since = float(self.get("scores:since", "0") or 0)
        return self.db.execute(
            "SELECT player, SUM(points), SUM(reason = 'win'), SUM(reason = 'draw'), SUM(reason = 'loss'),"
            " SUM(reason IN ('resign', 'timeout')), COUNT(*) FROM scored WHERE gtype=? AND at >= ? AND ranked=1"
            " GROUP BY player" + order, (gtype, since)).fetchall()

    def reset_scores(self, at=None):
        """Everyone's score back to nothing; the record of the games stays. Returns how many players had one."""
        n = self.db.execute("SELECT COUNT(*) FROM scores").fetchone()[0]
        self.db.execute("DELETE FROM scores")
        self.set("scores:since", repr(at or time.time()))
        return n

    # ---- the turns played (TURN events, FEED): one row per turn, kept when its table goes ------------
    TURN_COLS = ("table_id", "seq", "at", "gtype", "vis", "seat", "name", "client", "machine", "say")

    def add_turn(self, row, keep):
        """row: a dict of TURN_COLS. Past keep rows, the oldest are forgotten (the counts in playstats stay)."""
        self.db.execute("INSERT OR REPLACE INTO turns (%s) VALUES (%s)" % (", ".join(self.TURN_COLS),
                                                                         ",".join("?" * len(self.TURN_COLS))),
                        tuple(row[c] for c in self.TURN_COLS))
        n = self.db.execute("SELECT COUNT(*) FROM turns").fetchone()[0]
        if n > keep:
            self.db.execute("DELETE FROM turns WHERE rowid IN (SELECT rowid FROM turns ORDER BY at, rowid LIMIT ?)",
                            (n - keep,))

    def _turn_rows(self, rows):
        return [dict(zip(self.TURN_COLS, r)) for r in rows]

    def table_turns(self, tid, after, most):
        """The turns of one table after event number after, oldest first: the latest most of them. A row's
        seq is the number of its TURN event."""
        rows = self.db.execute("SELECT %s FROM turns WHERE table_id=? AND seq>? ORDER BY seq DESC LIMIT ?"
                               % ", ".join(self.TURN_COLS), (tid, after, most)).fetchall()
        return list(reversed(self._turn_rows(rows)))

    def recent_turns(self, most, name=None, viewer=None):
        """The latest turns at public tables, newest first (one player's only, with name). The turns of players
        who chose stats.hidden are left out, except for the viewer's own."""
        q, a = "SELECT %s FROM turns WHERE vis='public'" % ", ".join(self.TURN_COLS), []
        q += (" AND (lower(name) NOT IN (SELECT player FROM choices WHERE key='stats.hidden' AND value='on')"
              " OR lower(name)=?)")
        a.append((viewer or "").lower())
        if name:
            q += " AND lower(name)=?"
            a.append(name.lower())
        return self._turn_rows(self.db.execute(q + " ORDER BY at DESC, rowid DESC LIMIT ?", a + [most]).fetchall())

    # ---- what server extensions keep for a player (PREFS; the core checks the limits) ----
    def prefs(self, ns, player):
        """[(key, value)] of one namespace and player, by key."""
        return self.db.execute("SELECT key, value FROM prefs WHERE ns=? AND player=? ORDER BY key",
                               (ns, player)).fetchall()

    def pref_get(self, ns, player, key):
        r = self.db.execute("SELECT value FROM prefs WHERE ns=? AND player=? AND key=?", (ns, player, key)).fetchone()
        return r[0] if r else None

    def pref_set(self, ns, player, key, value):
        self.db.execute("INSERT OR REPLACE INTO prefs (ns, player, key, value) VALUES (?,?,?,?)",
                        (ns, player, key, value))

    def pref_del(self, ns, player, key):
        self.db.execute("DELETE FROM prefs WHERE ns=? AND player=? AND key=?", (ns, player, key))

    def pref_usage(self, player):
        """{namespace: (keys, bytes)} for one player: counts only, never the values (the admin menus)."""
        rows = self.db.execute("SELECT ns, COUNT(*), SUM(LENGTH(key) + LENGTH(value)) FROM prefs WHERE player=?"
                               " GROUP BY ns ORDER BY ns", (player,)).fetchall()
        return {ns: (n, b or 0) for ns, n, b in rows}

    def load_players(self):
        return self.db.execute("SELECT name, cred, created, last_seen, email, verified, suspended, temp, fails,"
                               " locked_until, pending, missed_at, muted, agreed_at, agreed_hash FROM players").fetchall()

    # ---- sessions (only hashes of the ids) -------------------------------
    def save_session(self, rec):
        self.db.execute("INSERT OR REPLACE INTO sessions (hash, player, frontend, method, created, used, fp, devkey)"
                        " VALUES (?,?,?,?,?,?,?,?)", (rec.hash, rec.key, rec.frontend, rec.method, rec.created,
                                                      rec.used, rec.fp or "", rec.devkey or 0))

    def set_session_devkey(self, h, n):
        self.db.execute("UPDATE sessions SET devkey=? WHERE hash=?", (n or 0, h))

    def touch_session(self, h, used):
        self.db.execute("UPDATE sessions SET used=? WHERE hash=?", (used, h))

    def delete_session(self, h):
        self.db.execute("DELETE FROM sessions WHERE hash=?", (h,))

    def delete_sessions_of(self, key, keep=None):
        self.db.execute("DELETE FROM sessions WHERE player=? AND hash IS NOT ?", (key, keep))

    def load_sessions(self):
        return self.db.execute("SELECT hash, player, frontend, method, created, used, fp, devkey FROM sessions"
                               ).fetchall()

    # ---- sign-in keys: the computers where a player stays signed in (only hashes of the keys) ------
    def add_key(self, player, h, frontend, label, at):
        """A new key for player; returns its number. Numbers count up across the server and are never used
        again (meta keys:next), so a number a session still holds never names a later key."""
        n = max(int(self.get("keys:next", "1") or 1),
                (self.db.execute("SELECT MAX(n) FROM signin_keys").fetchone()[0] or 0) + 1)
        self.set("keys:next", n + 1)
        self.db.execute("INSERT INTO signin_keys (player, n, hash, frontend, label, created, used) VALUES (?,?,?,?,?,?,?)",
                        (player, n, h, frontend or "", label or "", at, at))
        return n

    def keys_of(self, player):
        """[(n, hash, frontend, label, created, used)] of one player, by number."""
        return self.db.execute("SELECT n, hash, frontend, label, created, used FROM signin_keys WHERE player=?"
                               " ORDER BY n", (player,)).fetchall()

    def touch_key(self, player, n, at):
        self.db.execute("UPDATE signin_keys SET used=? WHERE player=? AND n=?", (at, player, n))

    def delete_key(self, player, n):
        """Forget one key; returns 1 if it was there, else 0."""
        had = self.db.execute("SELECT COUNT(*) FROM signin_keys WHERE player=? AND n=?", (player, n)).fetchone()[0]
        self.db.execute("DELETE FROM signin_keys WHERE player=? AND n=?", (player, n))
        return had

    def delete_keys(self, player):
        """Forget every key of a player; returns how many there were."""
        had = self.db.execute("SELECT COUNT(*) FROM signin_keys WHERE player=?", (player,)).fetchone()[0]
        self.db.execute("DELETE FROM signin_keys WHERE player=?", (player,))
        return had

    def forget_unused_keys(self, before):
        """Forget the keys last used before then (expired); returns how many."""
        had = self.db.execute("SELECT COUNT(*) FROM signin_keys WHERE used < ?", (before,)).fetchone()[0]
        self.db.execute("DELETE FROM signin_keys WHERE used < ?", (before,))
        return had

    # ---- the time allowance (parlord/allowance.py): seconds by month, class and player ("" for the pool) ------
    def allowance_used(self, month, cls):
        """[(player, seconds)] charged in a month to a class's players and its pool ("")."""
        return self.db.execute("SELECT player, secs FROM allowance WHERE month=? AND class=?", (month, cls)).fetchall()

    def add_allowance(self, month, cls, player, secs):
        self.db.execute("INSERT INTO allowance (month, class, player, secs) VALUES (?,?,?,?)"
                        " ON CONFLICT (month, class, player) DO UPDATE SET secs = secs + excluded.secs",
                        (month, cls, player, secs))

    def forget_allowance_before(self, month):
        self.db.execute("DELETE FROM allowance WHERE month < ?", (month,))

    def settings(self):
        rows = self.db.execute("SELECT key, value FROM meta WHERE key LIKE 'set:%'").fetchall()
        return {k[4:]: v for k, v in rows}

    def set_setting(self, key, value):
        if value is None:
            self.db.execute("DELETE FROM meta WHERE key=?", ("set:" + key,))
        else:
            self.set("set:" + key, value)

    # ---- tables ---------------------------------------------------------
    def save_table(self, t):
        self.db.execute(
            "INSERT OR REPLACE INTO tables (id, gtype, rules, options, seed, seats, status, state, seq,"
            " turn_secs, turn_seat, deadline, created, touched, vis, owner, gone, clients, rule_lines)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (t.id, "%s/%d" % (t.type, t.ver), t.rules, json.dumps(t.options), t.seed, json.dumps(t.seats),
             t.status, json.dumps(t.state) if t.state is not None else None, t.seq, t.turn_secs,
             t.turn_seat, t.deadline, t.created, t.touched, t.vis, t.owner, json.dumps(sorted(t.gone)),
             json.dumps({str(k): list(v) for k, v in sorted(t.clients.items())}), json.dumps(t.rule_lines)))

    def delete_table(self, tid):
        """The table, its events, its stored states and its data go. The turns played stay (the profiles and
        the feed are built from them) and so do the copies that reports made."""
        self.db.execute("DELETE FROM tables WHERE id=?", (tid,))
        self.db.execute("DELETE FROM events WHERE table_id=?", (tid,))
        self.db.execute("DELETE FROM boards WHERE table_id=?", (tid,))
        self.db.execute("DELETE FROM invites WHERE table_id=?", (tid,))
        self.db.execute("DELETE FROM tdata WHERE table_id=?", (tid,))

    def load_tables(self):
        cols = ("id", "gtype", "rules", "options", "seed", "seats", "status", "state", "seq", "turn_secs",
                "turn_seat", "deadline", "created", "touched", "vis", "owner", "gone", "clients", "rule_lines")
        rows = self.db.execute("SELECT %s FROM tables" % ", ".join(cols)).fetchall()
        out = []
        for r in rows:
            d = dict(zip(cols, r))
            d["options"] = json.loads(d["options"])
            d["seats"] = json.loads(d["seats"])
            d["state"] = json.loads(d["state"]) if d["state"] else None
            d["gone"] = json.loads(d["gone"])
            d["clients"] = json.loads(d["clients"])
            d["rule_lines"] = json.loads(d["rule_lines"])
            out.append(d)
        return out

    # ---- the state of every board update (docs/design/table-events.md, storage) ----------------------------
    def add_board(self, tid, seq, state, quiet):
        """The game's whole state after the board update that is event seq, and the seats (as text, a number
        for each, - for a watcher) for which that board changed nothing."""
        self.db.execute("INSERT OR REPLACE INTO boards (table_id, seq, state, quiet) VALUES (?,?,?,?)",
                        (tid, seq, json.dumps(state, separators=(",", ":")), quiet))

    def board_quiet(self, tid, first):
        """{seq: set of quiet seats as text} of a table's boards from event number first on."""
        rows = self.db.execute("SELECT seq, quiet FROM boards WHERE table_id=? AND seq>=?", (tid, first)).fetchall()
        return {seq: set(q.split(",")) - {""} for seq, q in rows}

    def boards_of(self, tid):
        """[(seq, state as JSON text, quiet)] of a table, oldest first."""
        return self.db.execute("SELECT seq, state, quiet FROM boards WHERE table_id=? ORDER BY seq", (tid,)).fetchall()

    # ---- invitations ----------------------------------------------------
    def save_invite(self, tid, key, inv):
        self.db.execute("INSERT OR REPLACE INTO invites (table_id, key, name, inviter, seat, at) VALUES (?,?,?,?,?,?)",
                        (tid, key, inv["name"], inv["from"], inv["seat"], inv["at"]))

    def delete_invite(self, tid, key):
        self.db.execute("DELETE FROM invites WHERE table_id=? AND key=?", (tid, key))

    def load_invites(self, tid):
        """{player key: {"name", "from", "seat", "at"}} for one table."""
        rows = self.db.execute("SELECT key, name, inviter, seat, at FROM invites WHERE table_id=?", (tid,)).fetchall()
        return {k: {"name": n, "from": f, "seat": s, "at": a} for k, n, f, s, a in rows}

    # ---- a table's data (TABLEDATA; the core checks the limits) ----------------------------------------
    def set_tdata(self, tid, key, value):
        if value is None:
            self.db.execute("DELETE FROM tdata WHERE table_id=? AND key=?", (tid, key))
        else:
            self.db.execute("INSERT OR REPLACE INTO tdata (table_id, key, value) VALUES (?,?,?)", (tid, key, value))

    def load_tdata(self, tid):
        """{key: value} of one table."""
        return dict(self.db.execute("SELECT key, value FROM tdata WHERE table_id=?", (tid,)).fetchall())

    # ---- events ---------------------------------------------------------
    def add_event(self, tid, seq, text, by=None):
        """by: (who, client, machine) for an event a player's move made."""
        who, client, machine = by or ("", "", "")
        self.db.execute("INSERT OR REPLACE INTO events (table_id, seq, text, at, who, client, machine)"
                        " VALUES (?,?,?,?,?,?,?)", (tid, seq, text, time.time(), who, client, machine))

    def forget_client_events(self, tid, seat):
        """A table's CLIENT events for a seat keep only the seat (CLIENT seat): an account was deleted."""
        self.db.execute("UPDATE events SET text=? WHERE table_id=? AND text LIKE ?",
                        ("CLIENT\t%d" % seat, tid, "CLIENT\t%d\t%%" % seat))

    def chat_lines(self, tid, most):
        """The latest most chat lines of a table, oldest first: [(at, who, seat, text)]. who is the name of the
        player who said it, "" when the table's events did not keep it."""
        rows = self.db.execute("SELECT at, who, text FROM events WHERE table_id=? AND text LIKE ? "
                               "ORDER BY seq DESC LIMIT ?", (tid, "CHAT\t%", most)).fetchall()
        out = []
        for at, who, text in reversed(rows):
            p = text.split("\t", 2)
            out.append((at, who, p[1] if len(p) > 1 else "-", p[2] if len(p) > 2 else ""))
        return out

    def load_speakers(self, tid, keep):
        """{event number: lower-case name} of the chat lines among a table's last keep events."""
        rows = self.db.execute("SELECT seq, lower(who) FROM events WHERE table_id=? AND text LIKE ? "
                               "AND who != '' ORDER BY seq DESC LIMIT ?", (tid, "CHAT\t%", keep)).fetchall()
        return dict(reversed(rows))

    def load_events(self, tid, keep):
        rows = self.db.execute("SELECT seq, text FROM events WHERE table_id=? ORDER BY seq DESC LIMIT ?",
                               (tid, keep)).fetchall()
        return list(reversed(rows))

    # ---- email bookkeeping (docs/accounts.md, email sending limits) ---------------
    # The mail tables keep an address only as addr_hash(address), so the database holds no list of
    # addresses that never became accounts (docs/security-design.md, Data at rest).
    def addr_hash(self, addr):
        """An email address (lower case, no surrounding spaces) as HMAC-SHA256 under a random key of this
        database's own (meta addr:key), in hex."""
        key = getattr(self, "_addr_key", None)
        if key is None:
            k = self.get("addr:key")
            if not k:
                k = secrets.token_hex(32)
                self.db.execute("INSERT OR IGNORE INTO meta (key, value) VALUES ('addr:key', ?)", (k,))
                k = self.get("addr:key")
            key = self._addr_key = bytes.fromhex(k)
        return hmac.new(key, (addr or "").strip().lower().encode("utf-8", "replace"), hashlib.sha256).hexdigest()

    def email_count(self, since, addr=None, name=None, new=None, kind=None, source=None, inviter=None, skip=None):
        """How many mails (and the time of the latest) the log holds from since on, of the kind, to the address,
        about the name, asked from the client address source, about the inviter's invitation, and leaving out
        the kinds in skip."""
        q, a = "SELECT COUNT(*), MAX(at) FROM email_log WHERE at >= ?", [since]
        if skip:
            q += " AND kind NOT IN (%s)" % ",".join("?" * len(skip))
            a.extend(skip)
        if inviter is not None:
            q += " AND inviter=?"
            a.append(inviter.lower())
        if isinstance(kind, (tuple, list)):
            q += " AND kind IN (%s)" % ",".join("?" * len(kind))
            a.extend(kind)
        elif kind is not None:
            q += " AND kind=?"
            a.append(kind)
        if source is not None:
            q += " AND source=?"
            a.append(source)
        if addr is not None:
            q += " AND addr=?"
            a.append(self.addr_hash(addr))
        if name is not None:
            q += " AND name=?"
            a.append(name.lower())
        if new is not None:
            q += " AND new=?"
            a.append(int(new))
        n, last = self.db.execute(q, a).fetchone()
        return n, last or 0

    def email_sent(self, addr, name, new, kind="signup", source="", inviter=""):
        self.db.execute("INSERT INTO email_log (addr, name, at, new, kind, source, inviter) VALUES (?,?,?,?,?,?,?)",
                        (self.addr_hash(addr), name.lower(), time.time(), int(new), kind, source or "",
                         inviter.lower()))
        self.db.execute("DELETE FROM email_log WHERE at < ?", (time.time() - 3 * 86400,))

    def recovery_done(self, name):
        """The latest recovery mail for name was used (its temporary password
        signed in): it was its owner's (kind recovery-own from now on)."""
        self.db.execute("UPDATE email_log SET kind='recovery-own' WHERE rowid = (SELECT rowid FROM email_log"
                        " WHERE name=? AND kind='recovery' ORDER BY at DESC LIMIT 1)", (name.lower(),))

    def email_blocked(self, addr):
        return self.db.execute("SELECT why FROM email_blocked WHERE addr=?", (self.addr_hash(addr),)).fetchone()

    def block_email(self, addr, why):
        self.db.execute("INSERT OR REPLACE INTO email_blocked (addr, why, at) VALUES (?,?,?)",
                        (self.addr_hash(addr), why, time.time()))

    def blocked_since(self, since):
        return self.db.execute("SELECT COUNT(*) FROM email_blocked WHERE at >= ?", (since,)).fetchone()[0]

    def blocked_origins_since(self, since):
        """Addresses blocked since then that parlord itself mailed in the day
        before (a provider's list holds other senders' addresses too), counted
        by who asked for the mail: the source address of the latest mail
        logged to it, or the address itself when no source is known. One
        requester with many undeliverable addresses counts once (docs/accounts.md)."""
        return self.db.execute(
            "SELECT COUNT(DISTINCT COALESCE((SELECT l.source FROM email_log l WHERE l.addr=b.addr AND l.source != ''"
            " ORDER BY l.at DESC LIMIT 1), 'addr:' || b.addr)) FROM email_blocked b WHERE b.at >= ?"
            " AND EXISTS (SELECT 1 FROM email_log m WHERE m.addr=b.addr AND m.at >= ?)",
            (since, since - 86400)).fetchone()[0]

    # ---- the sign-up address cooldown (docs/accounts.md): addr_hash -> until when --------
    def cooldown_until(self, h):
        r = self.db.execute("SELECT until FROM signup_cooldown WHERE h=?", (h,)).fetchone()
        return r[0] if r else 0.0

    def set_cooldown(self, h, until):
        self.db.execute("INSERT OR REPLACE INTO signup_cooldown (h, until) VALUES (?,?)", (h, until))

    def clear_cooldown(self, h=None):
        """One address's cooldown (h), or every one; returns how many were running."""
        now = time.time()
        if h is None:
            n = self.cooldowns(now)
            self.db.execute("DELETE FROM signup_cooldown")
            return n
        n = 1 if self.cooldown_until(h) > now else 0
        self.db.execute("DELETE FROM signup_cooldown WHERE h=?", (h,))
        return n

    def cooldowns(self, now):
        """How many addresses are in their cooldown; the ones past it are forgotten."""
        self.db.execute("DELETE FROM signup_cooldown WHERE until <= ?", (now,))
        return self.db.execute("SELECT COUNT(*) FROM signup_cooldown").fetchone()[0]

    # ---- trusted addresses: a player signed in from there lately ---------------
    def trust(self, key, source, at):
        self.db.execute("INSERT OR REPLACE INTO trusted (key, source, at) VALUES (?,?,?)", (key, source, at))

    def trusted_at(self, key, source):
        r = self.db.execute("SELECT at FROM trusted WHERE key=? AND source=?", (key, source)).fetchone()
        return r[0] if r else 0.0

    def forget_trust(self, before, key=None):
        if key is None:
            self.db.execute("DELETE FROM trusted WHERE at < ?", (before,))
        else:
            self.db.execute("DELETE FROM trusted WHERE key=?", (key,))

    def blocked_for_source(self, source, since):
        """How many addresses a source asked mail for were blocked since then."""
        return self.db.execute(
            "SELECT COUNT(DISTINCT b.addr) FROM email_blocked b JOIN email_log l ON l.addr=b.addr"
            " WHERE b.at >= ? AND l.source=?", (since, source)).fetchone()[0]

    # ---- meta -----------------------------------------------------------
    def get(self, key, default=None):
        r = self.db.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        return r[0] if r else default

    def set(self, key, value):
        self.db.execute("INSERT OR REPLACE INTO meta (key, value) VALUES (?,?)", (key, str(value)))
