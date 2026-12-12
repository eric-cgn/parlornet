"""Admin alerts (docs/alerts.md): mail to the operator when something needs a look, and a daily summary.

Alerts go to the addresses in the setting alerts.to, and there are none while it is empty. Each event has a
name (EVENTS). The setting alerts.now lists the events that are mailed at once, and alerts.daily the ones
that wait for the daily summary. An event in neither list is not reported, and one in both is mailed at once.
The summary goes out at alerts.daily_hour (UTC) and covers the time since the last one. Its counts (sign-ups,
players seen, tables and games, dial-in calls, the pool) are always there, whatever the lists say.

The summary is a list of sections (SECTIONS). Each is a small function that gets the day and gives the lines
of its section, so a new kind of count is one more function and one more entry in the list.

A problem mailed at once is mailed at most once an hour (HOLD_SECS). The problem is the event and its key,
such as signin.wrong for one address. When it comes again within the hour it is held, and the next alert mail
or the daily summary carries it, whichever goes first. Alert mail has its own daily cap, alerts.max_per_day,
counted in email_log under the kind "alert". Mail at once stops one short of the cap, so the summary always
has a place, and what the cap holds back goes into the summary.

A report from a player (the event abuse.report, docs/accounts.md, Handling reports) is different. Each report is
mailed at once as a mail of its own, with no hold of an hour, since the operator may want to act on it at once.
Report mail has its own daily cap, alerts.max_reports_per_day, counted in email_log under the kind "report", so
reports never use up the cap of the other alerts and the other alerts never use up the reports'. A report the cap
holds back is still kept, in the reports table and in the admin menus' Reports screen, and the summary lists it
under "Alerts held back".

Events come from the event loop and from the worker threads that sign players in, so every change is made
under a lock. Mail goes out from the sweep (Alerts.sweep), never from where the event happened. The day's
counts are kept in memory and saved to the store every SAVE_SECS and with each summary, so a restart loses at
most a few minutes of them.

Settings come from the admin store or the settings file, else from the environment (PARLOR_ALERTS_TO and so
on, allowance.env_name), else the defaults here.
"""
import asyncio
import calendar
import json
import sys
import threading
import time

from . import auth, bots
from .events import UNKNOWN, unname_text
from .allowance import CLASSES, DIALIN, WORDS, month_of, setting

# The events: name -> (group, what it is, for the docs and the admin menus).
EVENTS = {
    "signup.confirmed": ("accounts", "a new player signed up (the first sign-in with the mailed password)"),
    "signup.limit": ("accounts", "sign-ups hit a limit: pending sign-ups, the mail caps or a cooldown"),
    "signin.wrong": ("accounts", "many wrong passwords from one address, or wrong admin passwords"),
    "signin.locked": ("accounts", "a player's name is locked for 15 minutes or more"),
    "mail.blocked": ("accounts", "an address went on the blocked list: a bounce or a complaint"),
    "call.started": ("calls", "a dial-in call came in"),
    "call.ended": ("calls", "a dial-in call ended, with its minutes"),
    "call.pool": ("calls", "the monthly pool reached 50%, 80% or 100%"),
    "call.refused": ("calls", "a call was refused: the pool or the player's month is used up"),
    "server.started": ("problems", "the server started"),
    "extension.restarted": ("problems", "a server extension started again while the server ran"),
    "plugin.failed": ("problems", "a game plugin or the plugin host failed and was started again"),
    "mail.failed": ("problems", "mail could not be sent"),
    "abuse.report": ("safety", "a player sent a report (/report or the report form), mailed one by one"),
    "ignore.limit": ("safety", "a player tried to ignore more players than ignore.max allows"),
    "input.check_failed": ("problems", "the operator's check of names and machine lines failed, so texts were refused"),
}
NOW_DEFAULT = ("signup.limit", "signin.wrong", "signin.locked", "mail.blocked", "call.pool", "call.refused",
               "extension.restarted", "plugin.failed", "abuse.report", "ignore.limit", "input.check_failed")
DAILY_DEFAULT = ("signup.confirmed", "call.started", "call.ended", "server.started", "mail.failed")
TO, NOW, DAILY, HOUR, CAP = "alerts.to", "alerts.now", "alerts.daily", "alerts.daily_hour", "alerts.max_per_day"
REPORT_CAP = "alerts.max_reports_per_day"
SETTINGS = (TO, NOW, DAILY, HOUR, CAP, REPORT_CAP)
HOUR_DEFAULT = 8            # the daily summary at 08:00 UTC
CAP_DEFAULT, CAP_MOST = 24, 200
REPORT_CAP_DEFAULT, REPORT_CAP_MOST = 50, 1000
TO_MOST = 5                 # addresses in alerts.to
HOLD_SECS = 3600            # a problem is mailed at most this often
SAVE_SECS = 300             # the day's counts are saved this often
KIND = "alert"              # their kind in email_log
REPORT_KIND = "report"      # the report mails' kind in email_log
REPORT_TAG = "[ParlorNet report]"      # the start of a report mail's subject, so a mail filter can pick them out
POOL_MARKS = (50, 80, 100)  # the pool's alerts, in percent of the month's minutes
LINES_MOST = 30             # the most events of one group the summary lists
def names(text, default):
    """An event list setting -> the set of its names: the default when it is not set, none for "none"."""
    text = (text or "").strip().lower()
    if not text:
        return set(default)
    if text == "none":
        return set()
    return {x.strip() for x in text.split(",") if x.strip() in EVENTS}


def check_names(v):
    """alerts.now and alerts.daily, as the admin menus check them: event names separated by commas, or none."""
    v = v.strip().lower()
    if v in ("", "none"):
        return v
    items = [x.strip() for x in v.split(",") if x.strip()]
    bad = [x for x in items if x not in EVENTS]
    if bad:
        raise ValueError("%s is not an event; the events are %s" % (bad[0], ", ".join(EVENTS)))
    return ",".join(sorted(set(items), key=list(EVENTS).index))


def check_to(v):
    """alerts.to: one address or up to TO_MOST of them, separated by commas. Empty clears it."""
    items = [x.strip().lower() for x in v.split(",") if x.strip()]
    if len(items) > TO_MOST or any(not auth.EMAIL_RE.match(x) for x in items):
        raise ValueError("up to %d addresses like ops@example.org, separated by commas" % TO_MOST)
    return ",".join(items)


def check_hour(v):
    v = v.strip()
    if v and (not v.isdigit() or int(v) > 23):
        raise ValueError("an hour from 0 to 23 (UTC)")
    return str(int(v)) if v else ""


def check_cap(v):
    v = v.strip()
    if v and (not v.isdigit() or not 1 <= int(v) <= CAP_MOST):
        raise ValueError("a whole number from 1 to %d" % CAP_MOST)
    return str(int(v)) if v else ""


def check_report_cap(v):
    v = v.strip()
    if v and (not v.isdigit() or not 1 <= int(v) <= REPORT_CAP_MOST):
        raise ValueError("a whole number from 1 to %d" % REPORT_CAP_MOST)
    return str(int(v)) if v else ""


CHECKS = {TO: check_to, NOW: check_names, DAILY: check_names, HOUR: check_hour, CAP: check_cap,
          REPORT_CAP: check_report_cap}


def number(text, default, least, most):
    return int(text) if text.isdigit() and least <= int(text) <= most else default


def clock_text(at):
    return time.strftime("%H:%M UTC", time.gmtime(at))


def date_text(at):
    t = time.gmtime(at)
    return "%d %s %d" % (t.tm_mday, time.strftime("%B", t), t.tm_year)


def plural(n, one, many=None):
    return "%s %s" % ("{:,}".format(n), one if n == 1 else (many or one + "s"))


def and_list(items):
    items = list(items)
    if len(items) < 2:
        return "".join(items)
    return ", ".join(items[:-1]) + " and " + items[-1]


def span_text(secs):
    secs = int(secs)
    if secs < 120:
        return plural(max(secs, 1), "second")
    if secs < 7200:
        return plural(secs // 60, "minute")
    return plural(secs // 3600, "hour")


def at_time(sentence, at):
    """A sentence with its time first: "At 14:02 UTC, the server started." The sentences of events start with
    a common word, never a name, so the first letter can go to lower case."""
    return "At %s, %s%s" % (clock_text(at), sentence[:1].lower(), sentence[1:])


def new_day(start):
    return {"start": start, "signups": [], "seen": [], "games": {}, "calls": [0, 0.0], "events": [], "held": [],
            "sent": 0, "refused": {}}


class Off:
    """No alerts: what the accounts component holds until the core gives it its Alerts. Every call does
    nothing."""

    def __getattr__(self, name):
        return lambda *a, **k: None


class Alerts:
    """The alerts of one server (parlord/core.py): srv gives the settings, the store, the server's name, the
    plugins (for the games' names) and the allowance (for the pool). clock: the wall clock (tests give theirs)."""

    def __init__(self, srv, clock=time.time):
        self.srv, self.clock = srv, clock
        self.lock = threading.Lock()
        self.queue = []             # events to mail at once: (at, name, key, subject, sentence, more)
        self.reports = []           # reports to mail at once, each as a mail of its own: (at, subject, body, sentence)
        self.last = {}              # "name key" -> when that problem was last mailed
        self.ext = {}               # server extension -> when its last declaring connection closed, or None
        self.pools = {}             # "class month" -> the highest POOL_MARKS reported
        self.sending = False
        self.task = None            # the mail being sent
        self.saved = 0.0
        self.started = clock()
        self.mailer = auth.Mailer(srv.settings)
        self.day = new_day(self.started)
        self.load()

    # ---- settings ----------------------------------------------------------------------------------------
    @property
    def settings(self):
        return self.srv.settings

    def recipients(self):
        return [x for x in setting(self.settings, TO).lower().replace(" ", "").split(",") if auth.EMAIL_RE.match(x)]

    def now_list(self):
        return names(setting(self.settings, NOW), NOW_DEFAULT)

    def daily_list(self):
        return names(setting(self.settings, DAILY), DAILY_DEFAULT)

    def hour(self):
        return number(setting(self.settings, HOUR), HOUR_DEFAULT, 0, 23)

    def cap(self):
        return number(setting(self.settings, CAP), CAP_DEFAULT, 1, CAP_MOST)

    def report_cap(self):
        return number(setting(self.settings, REPORT_CAP), REPORT_CAP_DEFAULT, 1, REPORT_CAP_MOST)

    def reports_sent_today(self, now=None):
        """Report mails in the last 24 hours (email_log, kind "report")."""
        now = self.clock() if now is None else now
        return self.srv.store.email_count(now - 86400, kind=REPORT_KIND)[0]

    def sent_today(self, now=None):
        """Alert mails in the last 24 hours (email_log, kind "alert")."""
        now = self.clock() if now is None else now
        return self.srv.store.email_count(now - 86400, kind=KIND)[0]

    def next_summary(self, after=None):
        """When the daily summary after the time `after` (by default the day's start) goes out."""
        after = self.day["start"] if after is None else after
        t = time.gmtime(after)
        at = calendar.timegm((t.tm_year, t.tm_mon, t.tm_mday, self.hour(), 0, 0))
        return at if at > after else at + 86400

    def status(self):
        """For the admin menus."""
        return {"to": self.recipients(), "now": sorted(self.now_list(), key=list(EVENTS).index),
                "daily": sorted(self.daily_list(), key=list(EVENTS).index), "daily_hour": self.hour(),
                "max_per_day": self.cap(), "sent_day": self.sent_today(), "next_summary": int(self.next_summary()),
                "max_reports_per_day": self.report_cap(), "reports_sent_day": self.reports_sent_today(),
                "events": {k: v[1] for k, v in EVENTS.items()}, "held": len(self.day["held"])}

    # ---- what happened -----------------------------------------------------------------------------------
    def event(self, name, sentence, subject=None, key="", more=()):
        """An event: sentence says what happened (one sentence that starts with a common word, never a name);
        subject is the mail's subject after "ParlorNet: " (by default the sentence); key tells one problem
        of the event from another (an address, a name); more: sentences for the mail at once."""
        at = self.clock()
        subject = subject or sentence.rstrip(".")
        with self.lock:
            if name in self.now_list():
                self.queue.append((at, name, key, subject, sentence, list(more)))
                del self.queue[:-200]
            elif name in self.daily_list():
                self.day["events"].append([at, name, sentence])
                del self.day["events"][:-500]

    def report(self, row, game_name=""):
        """A report was made (a row of the reports table, with the game's name for the mail). Mailed at once as a
        mail of its own when abuse.report is in alerts.now; listed in the summary when it is in alerts.daily."""
        at = self.clock()
        sentence = self.report_sentence(row, game_name)
        with self.lock:
            if "abuse.report" in self.now_list():
                subject, body = self.report_mail(row, game_name, at)
                self.reports.append((at, subject, body, sentence))
                del self.reports[:-200]
            elif "abuse.report" in self.daily_list():
                self.day["events"].append([at, "abuse.report", sentence])
                del self.day["events"][:-500]

    @staticmethod
    def report_where(row, game_name):
        if not row["table_id"]:
            return "away from any table"
        return "at table %s%s" % (row["table_id"], " (%s)" % game_name if game_name else "")

    @classmethod
    def report_sentence(cls, row, game_name):
        who = row["reporter"] or ("someone at the address %s" % row["source"] if row["source"] else "someone")
        return "%s reported %s %s (report %d)%s." % (
            who, row["reported"] or "no player by name", cls.report_where(row, game_name), row["id"],
            ", marked as possibly illegal" if row.get("illegal") else "")

    def report_mail(self, row, game_name, now):
        """The subject and the text of the mail for one report."""
        who = row["reporter"] or ("someone at the address %s" % row["source"] if row["source"] else "someone")
        about = row["reported"] or "no one by name"
        where = self.report_where(row, game_name)
        subject = "%s from %s about %s %s%s" % (REPORT_TAG, row["reporter"] or "a visitor", about, where,
                                                 " (may be illegal)" if row.get("illegal") else "")
        lines = ["This report comes from the ParlorNet server %s at %s on %s." % (self.srv.name, clock_text(now),
                                                                                  date_text(now)), "",
                 "%s reported %s %s at %s on %s." % (who, about, where, clock_text(row["at"]), date_text(row["at"])),
                 "Reason: %s" % (row["reason"] or "none was given")]
        if row.get("illegal"):
            lines += ["The reporter marked this report as something that may be illegal."]
        lines += [""]
        chat = [l for l in row["evidence"].split("\n") if l]
        if chat:
            lines += ["The last %s at that table, oldest first and in UTC:" % plural(len(chat), "chat line")]
            lines += ["  " + l for l in chat] + [""]
        elif row["table_id"]:
            lines += ["There was no chat at that table.", ""]
        else:
            lines += ["No table was known, so no chat was kept.", ""]
        lines += ["To act on it, sign in to the admin menus and choose Reports, then report %d. There you can mute "
                  "or suspend %s, dismiss the report or delete it." % (row["id"], row["reported"] or "a player"),
                  "", "The reported player was not told, and nobody at the table saw the report.",
                  "You get these mails because your address is in the setting alerts.to. Each report is mailed at "
                  "once, with a daily cap of its own, alerts.max_reports_per_day."]
        return subject, "\n".join(lines) + "\n"

    def extension(self, name, up):
        """A server extension's connection that declares its protocols (PRO) opened (up) or the last of them
        closed. An extension that comes back after it was gone is the event extension.restarted."""
        now = self.clock()
        with self.lock:
            gone = self.ext.get(name)
            self.ext[name] = None if up else now
        if up and gone:
            self.event("extension.restarted", "The server extension %s came back after %s." % (
                name, span_text(now - gone)), "the server extension %s started again" % name, name)

    def signup(self, name):
        with self.lock:
            if len(self.day["signups"]) < 1000:
                self.day["signups"].append(name)

    def seen(self, p):
        if bots.is_bot(p):
            return
        with self.lock:
            s = self.day["seen"]
            if p.name not in s and len(s) < 10000:
                s.append(p.name)

    def forget(self, name):
        """An account was deleted: its name becomes "unknown" in the day's records that are still waiting, the
        players who signed up or signed in, the sentences of the events held for the summary or for mail, and the
        keys that tell one problem from another. Whole names only, as everywhere (events.unname_text). Reports are
        left as they are, for the summary lists them as the reports do (Handling reports in docs/accounts.md)."""
        key = name.lower()
        with self.lock:
            for group in ("signups", "seen"):
                self.day[group] = [UNKNOWN if n.lower() == key else n for n in self.day[group]]
            for group in ("events", "held"):
                self.day[group] = [[at, kind, sentence if kind == "abuse.report" else unname_text(sentence, name)]
                                   for at, kind, sentence in self.day[group]]
            self.queue = [(at, kind, UNKNOWN if k.lower() == key else k, unname_text(subject, name),
                           unname_text(sentence, name), [unname_text(m, name) for m in more])
                          for at, kind, k, subject, sentence, more in self.queue]
            self.last = {(k[:-len(key)] + UNKNOWN) if k.lower().endswith(" " + key) else k: v
                         for k, v in self.last.items()}
        self.save()

    def game(self, gtype, which):
        """A table of gtype started (which 0) or its game finished (1)."""
        with self.lock:
            g = self.day["games"].setdefault(gtype, [0, 0])
            g[which] += 1

    def refused(self, kind):
        """The input check (parlord/inputcheck.py) refused a text of this kind. The day counts it by kind, never
        with the text."""
        with self.lock:
            counts = self.day["refused"]
            if kind in counts or len(counts) < 20:
                counts[kind] = counts.get(kind, 0) + 1

    def call(self, secs):
        with self.lock:
            self.day["calls"][0] += 1
            self.day["calls"][1] += secs

    # ---- the pool ----------------------------------------------------------------------------------------
    def check_pools(self, now=None):
        """The monthly pool of each class with one: an alert at each of POOL_MARKS, once a month."""
        al = self.srv.allowance
        now = self.clock() if now is None else now
        for cls in CLASSES:
            pool = al.limits(cls)[2]
            if not pool:
                continue
            used = al.pool_used(cls, now)
            pct = 100.0 * used / pool
            mark = max([m for m in POOL_MARKS if pct >= m] or [0])
            key = "%s %s" % (cls, month_of(now))
            if mark <= self.pools.get(key, 0):
                continue
            self.pools[key] = mark
            for k in [k for k in self.pools if not k.endswith(month_of(now))]:
                del self.pools[k]
            what = "%spool" % (WORDS[cls][1] or "time ")
            minutes = "%d of %d minutes" % (min(used, pool) // 60, pool // 60)
            more = ("At 100%, every new call is refused until the month ends." if mark < 100 else
                    "Every new call is refused until the month ends or the pool's setting grows.")
            self.event("call.pool", "The %s has used %d%% of its minutes this month (%s)." % (what, mark, minutes),
                       "%s at %d%% (%s)" % (what, mark, minutes), key, [more])

    # ---- the sweep: mail ----------------------------------------------------------------------------------
    async def sweep(self):
        """From the server's sweep: the pools, the mail at once, the daily summary, and saving the day."""
        now = self.clock()
        try:
            self.check_pools(now)
            if not self.sending:
                mails = self.take_reports(now)
                if mails:
                    self.sending = True
                    self.task = asyncio.ensure_future(self.deliver_reports(mails))
            if not self.sending:
                mail = self.take(now)
                if mail is None and now >= self.next_summary():
                    mail = self.summary(now)
                if mail is not None:
                    self.sending = True
                    self.task = asyncio.ensure_future(self.deliver(*mail))
            if now - self.saved >= SAVE_SECS:
                self.save(now)
        except Exception as e:      # never let the alerts take the sweep down
            print("alerts: the sweep failed: %s" % type(e).__name__, file=sys.stderr, flush=True)

    def take_reports(self, now):
        """The report mails to send now: all that wait, as (subject, body), as many as the daily cap of report
        mail leaves room for. The rest are put in the held list for the summary. [] when none is to go."""
        with self.lock:
            queue, self.reports = self.reports, []
            if not queue:
                return []
            room = max(0, self.report_cap() - self.reports_sent_today(now)) if self.recipients() else 0
            send, held = queue[:room], queue[room:]
            if self.recipients():
                for at, _, _, sentence in held:
                    self.day["held"].append([at, "abuse.report", sentence])
                del self.day["held"][:-500]
            for at, _, _, sentence in send:
                self.day["events"].append([at, "abuse.report", sentence])
            del self.day["events"][:-500]
            return [(subject, body) for _, subject, body, _ in send]

    def take(self, now):
        """The mail at once, as (subject, body, summary): the queued problems not mailed within the hour, with
        what was held. A problem mailed within the hour, or held back by the cap, goes to the held list.
        None when nothing is to go."""
        with self.lock:
            queue, self.queue = self.queue, []
            to_send = []
            for item in queue:
                at, name, key, subject, sentence, more = item
                k = "%s %s" % (name, key)
                if now - self.last.get(k, 0) < HOLD_SECS or any("%s %s" % (x[1], x[2]) == k for x in to_send):
                    self.day["held"].append([at, name, sentence])
                else:
                    to_send.append(item)
            del self.day["held"][:-500]
            if not to_send:
                return None
            if not self.recipients() or self.sent_today(now) >= self.cap() - 1:
                if self.recipients():
                    for at, name, _, _, sentence, _ in to_send:
                        self.day["held"].append([at, name, sentence])
                return None
            for at, name, key, _, sentence, _ in to_send:
                self.last["%s %s" % (name, key)] = now
                self.day["events"].append([at, name, sentence])        # the summary lists what was mailed too
            del self.day["events"][:-500]
            self.last = {k: t for k, t in self.last.items() if now - t < HOLD_SECS}
            held, self.day["held"] = self.day["held"], []
            self.day["sent"] += 1
        first = to_send[0][3]
        subject = first if len(to_send) == 1 else "%s, and %s" % (first, plural(len(to_send) - 1, "more alert"))
        body = ["This alert comes from the ParlorNet server %s at %s on %s." % (self.srv.name, clock_text(now),
                                                                                date_text(now)), ""]
        for _, _, _, _, sentence, more in to_send:
            body += [sentence] + list(more) + [""]
        if held:
            body += ["These came again since the last alert:"] + [at_time(s, at) for at, _, s in held] + [""]
        body += [self.footer()]
        return "ParlorNet: " + subject, "\n".join(body) + "\n", False

    @staticmethod
    def footer():
        return ("You get these alerts because your address is in the setting alerts.to. The Alerts screen of "
                "the admin menus says which alerts come at once and which wait for the daily summary.")

    async def deliver(self, subject, body, summary):
        """Send one alert mail to alerts.to. Returns None when it went, else why not."""
        try:
            to = self.recipients()
            if not to:
                return "no address is set in alerts.to"
            if self.sent_today() >= self.cap():
                print("alerts: a mail was not sent, because alerts.max_per_day is reached", file=sys.stderr,
                      flush=True)
                return "the daily cap of alerts (alerts.max_per_day) is reached"
            self.srv.store.email_sent(",".join(to), "-alert-", False, KIND)
            mailer = self.mailer = auth.Mailer(self.settings)
            if not await asyncio.to_thread(mailer.send, ", ".join(to), subject, body):
                why = mailer.error or "unknown error"
                self.event("mail.failed", "An alert mail could not be sent: %s." % why, "mail could not be sent",
                           "alert")
                return why
            return None
        finally:
            self.sending = False

    async def deliver_reports(self, mails):
        """Send each report mail to alerts.to, one after the other, as many as the daily cap of report mail
        allows (the count is of mail sent, kept in email_log)."""
        try:
            for subject, body in mails:
                to = self.recipients()
                if not to or self.reports_sent_today() >= self.report_cap():
                    return
                self.srv.store.email_sent(",".join(to), "-report-", False, REPORT_KIND)
                mailer = self.mailer = auth.Mailer(self.settings)
                if not await asyncio.to_thread(mailer.send, ", ".join(to), subject, body):
                    self.event("mail.failed", "A report mail could not be sent: %s." % (
                        mailer.error or "unknown error"), "mail could not be sent", "report")
        finally:
            self.sending = False

    async def test(self):
        """The admin menus' test alert, sent now: None when it went, else why not."""
        if not self.recipients():
            return "no address is set in alerts.to"
        if self.sent_today() >= max(1, self.cap() - 1):
            return "the daily cap of alerts (alerts.max_per_day) is reached"
        if self.sending:
            return "an alert is being sent. Try again in a moment."
        now = self.clock()
        body = ("This test alert comes from the ParlorNet server %s at %s on %s. The alert settings work.\n\n%s\n"
                % (self.srv.name, clock_text(now), date_text(now), self.footer()))
        self.sending = True
        return await self.deliver("ParlorNet: test alert", body, False)

    # ---- the daily summary ---------------------------------------------------------------------------------
    def summary(self, now):
        """The daily summary as (subject, body, True), and a new day begins."""
        with self.lock:
            day, self.day = self.day, new_day(now)
        self.save(now)
        if not self.recipients():
            return None
        end = self.next_summary(day["start"])
        end = end if end <= now else now
        title = "the 24 hours to %s on %s" % (clock_text(end), date_text(end))
        body = self.summary_lines(day, now)
        subject = "ParlorNet: daily summary, %s" % date_text(end)
        if not body:
            return (subject + ", a quiet day",
                    "Nothing happened on the ParlorNet server %s in %s. Nobody signed up or signed in, no game "
                    "was played and no call came in.\n" % (self.srv.name, title), True)
        head = ["Here is the daily summary of the ParlorNet server %s for %s." % (self.srv.name, title), ""]
        return subject, "\n".join(head + body + [self.footer()]) + "\n", True

    def summary_lines(self, day, now):
        """The lines of the summary: each section of SECTIONS that has something to say, with its title. []
        for a day when nothing happened."""
        out = []
        for title, fn in SECTIONS:
            lines = fn(self, day, now)
            if lines:
                out.extend([title, ""] + lines + [""])
        return out

    @staticmethod
    def day_events(day, group):
        """The sentences of the day's events of one group, each with its time, at most LINES_MOST of them."""
        out = [at_time(sentence, at) for at, name, sentence in day["events"]
               if EVENTS.get(name, ("problems",))[0] == group]
        return out if len(out) <= LINES_MOST else out[:LINES_MOST] + ["...and %d more." % (len(out) - LINES_MOST)]


    # ---- saving --------------------------------------------------------------------------------------------
    def save(self, now=None):
        self.saved = self.clock() if now is None else now
        with self.lock:
            state = json.dumps({"day": self.day, "last": self.last, "pools": self.pools},
                               separators=(",", ":"))
        self.srv.store.set("alerts:state", state)

    def load(self):
        try:
            state = json.loads(self.srv.store.get("alerts:state") or "{}")
        except ValueError:
            state = {}
        day = state.get("day")
        if isinstance(day, dict) and isinstance(day.get("start"), (int, float)):
            base = new_day(day["start"])
            base.update({k: v for k, v in day.items() if k in base and isinstance(v, type(base[k]))})
            self.day = base
        for k in ("last", "pools"):
            if isinstance(state.get(k), dict):
                setattr(self, k, state[k])


# The sections of the daily summary, in order: (title, function). The function gets the Alerts, the day (new_day)
# and the time, and gives the lines of its section, or none when it has nothing to say.
def players_section(al, day, now):
    su, seen = day["signups"], day["seen"]
    out = []
    if su:
        out.append("%s signed up: %s." % (plural(len(su), "new player"),
                                          and_list(su[:20]) + (" and others" if len(su) > 20 else "")))
    if seen:
        out.append("%s signed in." % plural(len(seen), "player"))
    return out + al.day_events(day, "accounts")


def refused_section(al, day, now):
    counts = sorted(day["refused"].items())
    if not counts:
        return []
    n = sum(c for _, c in counts)
    return ["%s %s refused by the input check (%s)." % (plural(n, "input"), "was" if n == 1 else "were",
                                                        and_list("%s %d" % (kind, c) for kind, c in counts))]


def games_section(al, day, now):
    out = []
    for gtype in sorted(day["games"]):
        started, done = day["games"][gtype]
        p = al.srv.plugins.get(gtype)
        out.append("%s had %s started and %s finished." % (p.info["name"] if p else gtype,
                                                          plural(started, "table"), plural(done, "game")))
    return out


def calls_section(al, day, now):
    out = []
    n, secs = day["calls"]
    if n:
        out.append("%s came in, for %s in all." % (plural(n, "call"), plural(int(round(secs / 60.0)), "minute")))
    events = al.day_events(day, "calls")
    pool = al.srv.allowance.limits(DIALIN)[2]
    if pool and (n or events):
        used = al.srv.allowance.pool_used(DIALIN, now)
        out.append("The dial-in pool has used %d of its %d minutes this month." % (min(used, pool) // 60,
                                                                                    pool // 60))
    return out + events


def traffic_section(al, day, now):
    """From the analytics (docs/analytics.md): what the built-in provider recorded for the period, as the
    analytics extension digests it. Nothing while analytics is off, the extension is not running or there is
    nothing to report."""
    d = al.srv.analytics.digest(now)
    if not d or not d["events"] or abs(d["since"] - day["start"]) > 3600:
        return []
    out = []
    conns = d["connections"]
    if conns:
        out.append("Connections opened: %s." % and_list("%s on %s" % ("{:,}".format(n), label) for label, n in conns))
    web = d["web"]
    if web["requests"]:
        share = round(100.0 * web["crawler"] / web["requests"])
        out.append("%s %s served, %d%% of them to known crawlers. The most asked for %s %s." % (
            plural(web["requests"], "web request"), "was" if web["requests"] == 1 else "were", share,
            "was" if len(web["paths"]) == 1 else "were",
            and_list("%s (%s)" % (path, "{:,}".format(n)) for path, n in web["paths"])))
    addrs = d["addresses"]
    if addrs["distinct"]:
        out.append("%s %s seen. The busiest %s %s." % (
            plural(addrs["distinct"], "address", "addresses"), "was" if addrs["distinct"] == 1 else "were",
            "was" if len(addrs["busiest"]) == 1 else "were",
            and_list("%s (%s events)" % (a, "{:,}".format(n)) for a, n in addrs["busiest"])))
    if d["failed"]["count"]:
        out.append("%s failed at the start (%s)." % (plural(d["failed"]["count"], "connection"),
                                                      and_list("%s %d" % (w, n) for w, n in d["failed"]["reasons"])))
    if d["refused"]["count"]:
        out.append("%s %s refused by the per-address limits (%s)." % (
            plural(d["refused"]["count"], "request"), "was" if d["refused"]["count"] == 1 else "were",
            and_list("%s %d" % (w, n) for w, n in d["refused"]["limits"])))
    return out


def game_name(al, gtype):
    p = next((p for p in al.srv.plugins.values() if p.info.get("type") == gtype), None)
    return p.info["name"] if p else gtype


def play_section(al, day, now):
    """From the analytics too (docs/analytics.md): for each game the tables started, the turns by people and by
    bots, the games finished, their average turns and the share of tables that had a bot at them; then the
    players: distinct players active today and in the last days, new accounts, sign-ups refused by reason, the
    peak of players online and how the players online were spread over the ways in. Counts only, never a name or
    an address."""
    d = al.srv.analytics.digest(now)
    if not d or abs(d["since"] - day["start"]) > 3600 or not d.get("play"):
        return []
    out, play = [], d["play"]
    for g in play["games"]:
        parts = ["%s started%s" % (plural(g["started"], "table"),
                                   " (%d%% against a bot)" % round(100.0 * g["vs_bot"] / g["started"]) if g["started"] else ""),
                 "%s by people" % plural(g["people"], "turn"), "%s by bots" % plural(g["bots"], "turn"),
                 "%s finished%s" % (plural(g["finished"], "game"), " (%.1f turns on average)" % (
                     float(g["turns"]) / g["finished"]) if g["finished"] else "")]
        if g["abandoned"]:
            parts.append("%s abandoned" % plural(g["abandoned"], "game"))
        out.append("%s: %s." % (game_name(al, g["g"]), and_list(parts)))
    p = play["players"]
    if p["active"] or p["week"]:
        out.append("%s %s active since the last summary, and %s in the last %s." % (
            plural(p["active"], "distinct player"), "was" if p["active"] == 1 else "were", "{:,}".format(p["week"]),
            plural(p["days"], "day")))
    if p["new"]:
        out.append("%s %s made." % (plural(p["new"], "new account"), "was" if p["new"] == 1 else "were"))
    if p["refused"]:
        n = sum(n for _, n in p["refused"])
        out.append("%s %s refused (%s)." % (plural(n, "sign-up"), "was" if n == 1 else "were",
                                            and_list("%s %d" % (w, n) for w, n in p["refused"])))
    if p["peak"]:
        out.append("The most players online at once was %d, at %s." % (p["peak"]["players"],
                                                                       time.strftime("%H:00 UTC", time.gmtime(p["peak"]["at"]))))
    total = sum(n for _, n in p["ways"])
    if total:
        out.append("Players online were spread over the ways in as %s." % and_list(
            "%s %d%%" % (w, round(100.0 * n / total)) for w, n in p["ways"]))
    return out


def problems_section(al, day, now):
    out = al.day_events(day, "problems")
    if day["sent"]:
        out.append("%s went out at once." % plural(day["sent"], "alert mail"))
    return out


def safety_section(al, day, now):
    return al.day_events(day, "safety")


def open_reports_section(al, day, now):
    n, oldest = al.srv.store.open_reports()
    if not n:
        return []
    return ["%s %s still open in the admin menus' Reports screen. The oldest came in %s ago."
            % (plural(n, "report"), "is" if n == 1 else "are", span_text(max(0, now - oldest)))]


def held_section(al, day, now):
    if not day["held"]:
        return []
    return (["These came again within the hour of an alert about the same thing, or came while the daily cap of "
             "alert mail was reached:"] + [at_time(s, at) for at, _, s in day["held"]])


def setup_section(al, day, now):
    if not al.srv.terms_page_missing():
        return []
    return ["No terms or privacy page is set up. This server keeps sign-up emails, the addresses of recent "
            "connections and, for dial-in, call details. Add pages/terms.htm to your site directory."]


SECTIONS = [("Players and sign-ins", players_section), ("Refused input", refused_section), ("Games", games_section), ("Dial-in calls", calls_section),
            ("Reports and ignoring", safety_section), ("Open reports", open_reports_section),
            ("Traffic", traffic_section), ("Play and players", play_section), ("Problems", problems_section), ("Alerts held back", held_section),
            ("Setup", setup_section)]
