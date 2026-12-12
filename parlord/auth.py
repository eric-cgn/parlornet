"""Sign-in and sign-up (docs/accounts.md, docs/security-design.md).

Two pluggable registries, run as one server-driven dialog:
  sign-in methods (SIGNIN), checked at every sign-in: none, password;
  sign-up methods (SIGNUP), which make the account and what the sign-in
  method needs: none, password, email.
The operator picks one of each; COMBOS lists the pairs that work. Recovery
(a forgotten password) is part of the sign-in method: a temporary password
by mail where sign-up left an address on file, else an operator action.

Sign-up email makes a pending account and mails it a temporary password. The
first sign-in with it confirms the account and asks for a password of the
player's own before anything else; a pending account nobody signs into within
PENDING_SECS is deleted by the accounts component's sweep.

A method only checks a credential or sets one up; sessions, suspension and
everything after a successful check belong to parlord/accounts.py. begin()
answers SIGNIN (sign in only) and REGISTER (sign up only), answer() answers
ANSWER, and each step is one of a few generic
kinds that any frontend able to show a line and read one back can handle:
    ("ok", player, None[, {"revoke": True} or {"key": n}])
                                        done; revoke: a credential was replaced,
                                        the player's other sessions end and
                                        its sign-in keys go; key: signed in
                                        with sign-in key n (SIGNIN key=)
    ("ask", field, label, secret[, extra])
                                        the server wants a value; extra may hold
                                        "info" (lines the player needs first),
                                        "note" (lines that help), "yn" (yes/no),
                                        "cred" (it asks for the account's
                                        credential, the only question a client's
                                        password field may answer) and "new"
                                        (a new password is being chosen)
    ("err", code, text)                 refused (text may start with wait=N)
Labels are shown to players; spaces are written as _ on the wire.
"""
import hashlib
import json
import os
import hmac
import re
import secrets
import smtplib
import ssl
import sys
import threading
import time
from email.message import EmailMessage

from . import agreement, inputcheck, invitemail
from .events import UNKNOWN

YES, NO = ("y", "yes"), ("n", "no")


def ask(field, label, secret=False, info=None, yn=False, note=None, cred=False, new=False, agree=False, text=()):
    """An ask step: info lines the player needs before it (a frontend that
    cannot show them is refused the step), note lines that help but are not
    needed (shown where the frontend can), whether it is yes/no, and whether a
    new password is being chosen (new)."""
    extra = {}
    if info:
        extra["info"] = list(info)
    if note:
        extra["note"] = list(note)
    if yn:
        extra["yn"] = True
    if cred:
        extra["cred"] = True     # asks for the account's credential: a client's password field may answer
    if new:
        extra["new"] = True      # a new password: never the one a client keeps, which may not answer it
    if text:
        extra["text"] = list(text)   # a long text for a client that pages: TEXT lines, never INFO
    if agree:
        extra["agree"] = True    # the agreement question: a client that cannot show it is refused (ERROR AGREE)
    return ("ask", field, label, secret, extra)


EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+-]{1,64}@[A-Za-z0-9.-]{1,190}\.[A-Za-z]{2,24}\Z")

# Email sending caps (docs/accounts.md): setting email.limit.<key> -> (default,
# the most the admin panel allows, what it counts).
EMAIL_LIMITS = {
    "per_address_hour": (3, 20, "to one address in an hour"),
    "per_address_day": (6, 50, "to one address in a day"),
    "per_name_hour": (2, 20, "for one name in an hour"),
    "per_name_day": (4, 50, "for one name in a day"),
    "per_connection": (2, 10, "on one connection"),
    "per_source_hour": (4, 50, "asked from one client address in an hour"),
    "per_source_day": (10, 200, "asked from one client address in a day"),
    "per_minute": (3, 10, "sign-up, server-wide in a minute"),
    "per_hour": (20, 200, "sign-up, server-wide in an hour"),
    "per_day": (60, 200, "sign-up, server-wide in a day"),
    "new_per_day": (30, 200, "to new addresses in a day"),
    "recovery_per_minute": (3, 10, "recovery asked by strangers, server-wide in a minute"),
    "recovery_per_hour": (20, 200, "recovery asked by strangers, server-wide in an hour"),
    "recovery_per_day": (60, 200, "recovery asked by strangers, server-wide in a day"),
    "own_recovery_per_hour": (20, 200, "owners' own recovery, server-wide in an hour"),
    "own_recovery_per_day": (60, 200, "owners' own recovery, server-wide in a day"),
    "total_per_day": (100, 10000, "all mail, server-wide in a day: what your relay allows (invitation mail uses "
                                  "only part of it)"),
}
# Sign-up limits (docs/accounts.md, Sign-up limits): setting -> (default, least, most, what it is).
SIGNUP_LIMITS = {
    "signup.address_cooldown": (7 * 86400, 3600, 365 * 86400,
                                "after a sign-up email, none to that address again for this long (seconds)"),
    "signup.max_pending": (60, 1, 1000, "email sign-ups not yet signed into, at once"),
}
SOURCE_BOUNCES = 2          # addresses a client address had mailed that bounced in a day: no more sign-ups from it
SIGNUPS_PER_SOURCE = (20, 600)  # sign-ups a client address may start in that many seconds
# Wrong answers (docs/security-design.md, Lockouts and rate limits): besides each name's own
# lockout, a budget per client address and one for the whole server. Both count wrong answers
# for names the address is not trusted for (it has not signed in as that name lately); a
# trusted address is never held up by them, only by the name's own lockout.
SOURCE_MISSES = (12, 86400)     # wrong answers one client address may make in that many seconds
GLOBAL_MISSES = (48, 86400)     # wrong answers from untrusted addresses, the whole server
TRUST_SECS = 30 * 86400         # a successful sign-in from an address trusts it for that name this long
CHECKS_PER_SOURCE = (30, 60)    # password checks (scrypt) one client address may ask for in that many seconds
RECOVERY_PER_REQUESTER = 2      # recovery mails for one name asked from one client address in a day
# Words some frontends take at their login prompt instead of a name: telnet's "new" starts a sign-up, and
# so does FIBS's "guest". And names that would pass for the server or its staff in a chat: ParlorNet (the
# name Networdz shows the parlor's lines under), the server's own name, the usual titles, and unknown, which
# stands for the name of a deleted account in saved text (docs/accounts.md, Names in saved text). Nobody can
# sign up as one of them, through any frontend or the protocol.
RESERVED_NAMES = frozenset(("new", "guest", "parlornet", "admin", "administrator", "sysop", "system", "server",
                            "operator", "moderator", "staff", "root", "unknown"))
# A new account's name (docs/accounts.md): at least one letter, so no name reads as a table number (/join 12),
# and a - or _ only between two letters or digits. Names from before the rule keep working; sign-in takes any
# name of NAME_RE.
NEW_NAME_RE = re.compile(r"^(?=.{1,12}\Z)(?=.*[A-Za-z])[A-Za-z0-9](?:[-_]?[A-Za-z0-9])*\Z")
NEW_NAME_RULE = ("Names are up to 12 letters, digits, - and _, with at least one letter, "
                 "and - and _ only between letters or digits.")


def reserved(name, server_name=None):
    n = (name or "").lower()
    return n in RESERVED_NAMES or bool(server_name and n == server_name.lower())


def reserved_refusal(name):
    return ("err", "RESERVED", "%s is a reserved word here. Choose another name." % name.lower())


def new_name_refusal(name, server_name=None):
    """None when name may be a new account's, else the refusal: a reserved word, or outside the rule."""
    if reserved(name, server_name):
        return reserved_refusal(name)
    if not NEW_NAME_RE.match(name or ""):
        return ("err", "NAMERULE", "names need a letter, and - and _ go only between letters or digits")
    return None


def input_refusal(acc, kind, text):
    """None when the input check (parlord/inputcheck.py) accepts text for a field of this kind, else the refusal.
    Every refusal is the same sentence, and it names no word."""
    if acc.inputs.check(kind, text):
        return None
    return ("err", inputcheck.CODE, inputcheck.REFUSAL)


def transport(settings):
    """'smtp' or 'log' (print mails to the log): as set, else smtp once a relay is named."""
    return settings.get("email.transport") or ("smtp" if settings.get("email.smtp_host") else "log")


LOCK_MAX = 4 * 3600         # the longest wait after wrong answers
LOCK_ALERT_SECS = 900       # a lockout this long is the admin alert signin.locked (docs/alerts.md)
FREE_TRIES = 2              # wrong answers a name may make before the first wait
DECAY_SECS = 8 * 3600       # each such quiet stretch since the last wrong answer halves the count


def lock_secs(fails):
    """Wait after the nth wrong answer: none after the first two, 1 minute after
    the third, 15 minutes after the fifth, growing by the same factor (sqrt 15)
    each time; at most 4 hours."""
    if fails <= FREE_TRIES:
        return 0
    return int(min(LOCK_MAX, 60 * 15 ** ((fails - FREE_TRIES - 1) / 2.0)))


def decay(fails, missed_at, now=None):
    """(fails, missed_at) after halving the count once for every DECAY_SECS
    without a wrong answer, so a name's count does not stay high for ever."""
    now = now or time.time()
    if fails <= 0 or not missed_at or now - missed_at < DECAY_SECS:
        return fails, missed_at
    n = int((now - missed_at) // DECAY_SECS)
    return fails >> min(n, 31), missed_at + n * DECAY_SECS


def wait_text(secs):
    if secs < 90:
        return "%d second%s" % (secs, "" if secs == 1 else "s")
    if secs < 5400:
        return "%d minutes" % round(secs / 60.0)
    return "%.1f hours" % (secs / 3600.0)


def period_text(secs):
    """A setting's length for people: '7 days', '1 hour', '90 minutes'."""
    for unit, n in (("day", 86400), ("hour", 3600), ("minute", 60)):
        if secs >= n and secs % n == 0:
            return "%d %s%s" % (secs // n, unit, "" if secs == n else "s")
    return wait_text(secs)


def past_time(value, now):
    """A stored time (seconds, as text) if it is a number in the past, else 0.0:
    a time from the future, or not a number, is ignored."""
    try:
        t = float(value or 0)
    except ValueError:
        return 0.0
    return t if 0.0 <= t <= now else 0.0


def tls_context(settings):
    """The TLS context for the relay: the system's CA certificates, the chain
    and the host name checked (the relay host is the TLS server name);
    email.smtp_ca_file adds a CA of the operator's own (a private relay)."""
    ctx = ssl.create_default_context()
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    extra = settings.get("email.smtp_ca_file")
    if extra:
        ctx.load_verify_locations(cafile=extra)
    return ctx


class Mailer:
    """Sends sign-in mail. 'smtp' sends it; 'log' (the default) sends nothing and
    logs only the address and subject, never the body (it holds a password);
    'test', for the test suite only, logs no more than 'log' does and keeps the
    mail in self.last and, as a JSON line, in the file email.test_file names
    (for tests that run the server in a process of its own).

    SMTP is always encrypted and the relay's certificate is always verified
    (tls_context): STARTTLS on any port but 465, implicit TLS (SMTPS) on 465
    or with email.smtp_tls=tls. A relay that offers no STARTTLS, or whose
    certificate does not verify for its host name, gets nothing: no
    credentials and no mail."""

    def __init__(self, settings):
        self.s = settings

    @staticmethod
    def message(to, subject, body, bcc=None, attachment=None, sender=""):
        """The mail as a message. bcc: one more address, which gets the mail without being named in it. attachment:
        (file name, text), one plain text file, which is JSON when its name ends in .json."""
        msg = EmailMessage()
        msg["From"] = sender
        msg["To"] = to
        if bcc:
            msg["Bcc"] = bcc
        msg["Subject"] = subject
        msg.set_content(body)
        if attachment:
            name, text = attachment
            msg.add_attachment(text.encode("utf-8"), maintype="application" if name.endswith(".json") else "text",
                               subtype="json" if name.endswith(".json") else "plain", filename=name)
        return msg

    def send(self, to, subject, body, bcc=None, attachment=None):
        kind = transport(self.s)
        self.error = ""
        self.last = {"to": to, "subject": subject, "body": body}
        if bcc:
            self.last["bcc"] = bcc
        if attachment:
            self.last["attachment"] = list(attachment)
        if kind in ("log", "test"):
            print("mail to %s: %s%s%s" % (to, subject, " (with a bcc)" if bcc else "",
                                          " (with an attachment)" if attachment else ""), flush=True)
            if kind == "test" and self.s.get("email.test_file"):
                with open(self.s["email.test_file"], "a", encoding="utf-8") as f:
                    f.write(json.dumps(self.last) + "\n")
            return True
        host = self.s.get("email.smtp_host", "")
        port = int(self.s.get("email.smtp_port", "587"))
        msg = self.message(to, subject, body, bcc, attachment, self.s.get("email.from", ""))
        self.permanent = False
        try:
            ctx = tls_context(self.s)
            if port == 465 or self.s.get("email.smtp_tls") == "tls":
                smtp = smtplib.SMTP_SSL(host, port, timeout=15, context=ctx)
            else:
                smtp = smtplib.SMTP(host, port, timeout=15)
            with smtp:
                if not isinstance(smtp, smtplib.SMTP_SSL):
                    smtp.starttls(context=ctx)     # refuses (SMTPNotSupportedError) if the relay offers none
                smtp.login(self.s.get("email.smtp_user", ""), self.s.get("email.smtp_password", ""))
                smtp.send_message(msg)
            return True
        except smtplib.SMTPRecipientsRefused as e:
            codes = [c for c, _ in e.recipients.values()]
            self.permanent = any(500 <= c < 600 for c in codes)
            self.error = "the mail server refused the address (%s)" % ", ".join(str(c) for c in codes)
            print("mail to %s refused: %r" % (to, codes), file=sys.stderr, flush=True)
            return False
        except (OSError, smtplib.SMTPException) as e:
            self.error = str(e) or e.__class__.__name__
            print("mail to %s failed: %r" % (to, e), file=sys.stderr, flush=True)
            return False


# ---- passwords ---------------------------------------------------------------------

PW_MIN, PW_MAX = 8, 28
SCRYPT_N, SCRYPT_R, SCRYPT_P = 2 ** 14, 8, 1
PW_RULE = ("A password needs at least 8 characters (at most 28) and at least three of these four kinds: "
           "lowercase letters, capital letters, digits and symbols.")
HASH_SLOTS = threading.BoundedSemaphore(2)              # scrypt runs at most this many at once
TEMP_ALPHABET = "abcdefghjkmnpqrstuvwxyz23456789"       # temporary passwords: no 0/o, 1/l/i
TEMP_SECS = 86400           # a temporary password (sign-up, forgotten password, the operator's reset) works this long
PENDING_SECS = 86400        # a pending account nobody signs into within this long is deleted
TEMP_TEXT = "%d hours" % (TEMP_SECS // 3600)
NEWPASS_TEXT = "Sign in on the web or by telnet first to choose your password."
NOKEY_TEXT = "This computer was signed out. Sign in again"


def same(a, b):
    """Constant-time equality of two strings of any characters (a non-ASCII
    answer is just a wrong one)."""
    return hmac.compare_digest(str(a).encode("utf-8", "replace"), str(b).encode("utf-8", "replace"))


def hash_password(pw):
    """scrypt with a 16-byte salt; the parameters are stored with the hash."""
    salt = secrets.token_bytes(16)
    with HASH_SLOTS:
        h = hashlib.scrypt(pw.encode("utf-8"), salt=salt, n=SCRYPT_N, r=SCRYPT_R, p=SCRYPT_P, dklen=32,
                           maxmem=64 * 1024 * 1024)
    return "scrypt$%d$%d$%d$%s$%s" % (SCRYPT_N, SCRYPT_R, SCRYPT_P, salt.hex(), h.hex())


def check_password(pw, stored):
    """True if pw matches a stored scrypt hash (constant-time comparison)."""
    try:
        kind, n, r, p, salt, want = (stored or "").split("$")
        if kind != "scrypt" or int(n) > 2 ** 20:
            return False
        with HASH_SLOTS:
            h = hashlib.scrypt(pw.encode("utf-8", "replace"), salt=bytes.fromhex(salt), n=int(n), r=int(r),
                               p=int(p), dklen=len(want) // 2, maxmem=256 * 1024 * 1024)
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(h.hex(), want)


def kinds_of(pw):
    """How many of the four kinds a password uses: lowercase, capitals, digits, symbols (anything else)."""
    return sum((any("a" <= c <= "z" for c in pw), any("A" <= c <= "Z" for c in pw),
                any("0" <= c <= "9" for c in pw), any(not c.isalnum() for c in pw)))


def password_problem(pw):
    """Why a chosen password cannot be used, in plain words, or None."""
    if len(pw) < PW_MIN:
        return "That password is too short. " + PW_RULE
    if len(pw) > PW_MAX:
        return "That password is too long. " + PW_RULE
    if any(not " " <= c <= "~" for c in pw):
        return "A password is plain ASCII: letters, digits, symbols and spaces."
    if pw != pw.strip():
        return "A password cannot start or end with a space."
    n = kinds_of(pw)
    if n < 3:
        return "That password uses only %s of the four kinds. %s" % ("one" if n < 2 else "two", PW_RULE)
    return None


def temp_password():
    """A temporary password: three groups of four from TEMP_ALPHABET (about 59 bits), lower case and
    without look-alike characters, so it is easy to read from a mail and type on any keyboard."""
    return "-".join("".join(secrets.choice(TEMP_ALPHABET) for _ in range(4)) for _ in range(3))


def temp_key(value):
    """What of a typed temporary password is checked: lower case, without spaces and dashes."""
    return re.sub(r"[\s-]", "", (value or "").lower())


def temp_cred(pw, now=None):
    """The stored form of a temporary password: when it stops working, then its scrypt hash."""
    return "%d$%s" % (int((now or time.time()) + TEMP_SECS), hash_password(temp_key(pw)))


def temp_live(temp, now=None):
    """True if a stored temporary password has not reached its time."""
    until = (temp or "").split("$", 1)[0]
    return until.isdigit() and (now or time.time()) <= int(until)


def check_temp(value, temp, now=None):
    """True if value is the stored temporary password and it still works."""
    if not temp_live(temp, now):
        return False
    return check_password(temp_key(value), temp.split("$", 1)[1])


def password_lines(name, pw):
    return ["    Name:      %s" % name, "    Password:  %s" % pw]


# ---- shared pieces ---------------------------------------------------------------

class Part:
    """A sign-in or sign-up method. acc: the Accounts component; mail: MailOut."""
    name = "?"
    label = ""

    def __init__(self, acc, mail, label=None):
        self.acc, self.mail = acc, mail
        if label:
            self.label = label

    def locked(self, p):
        """("err", "LOCKED", text) while the player is locked out, else None."""
        left = int(p.locked_until - time.time()) if p else 0
        if left > 0:
            return ("err", "LOCKED", "wait=%d Too many wrong answers for %s. Try again in %s."
                    % (left, p.name, wait_text(left)))
        return None

    def budget(self, conn, p):
        """Before a credential is checked: None, or the refusal when the client
        address has used up its wrong answers, or the server its untrusted ones
        (a trusted address, one that signed in as this name lately, is exempt)."""
        return self.acc.miss_budget(getattr(conn, "source", None), p.name)

    def count_miss(self, p, conn=None):
        """Count a wrong answer: the name's count decays first, then the lockout
        grows; the client address's and the server's budgets count it too.
        Returns the wait."""
        self.acc.note_miss(getattr(conn, "source", None), p.name)
        now = time.time()
        p.fails, p.missed_at = decay(p.fails, getattr(p, "missed_at", 0), now)
        p.fails += 1
        p.missed_at = now
        secs = lock_secs(p.fails)
        p.locked_until = now + secs
        self.acc.save_player(p)
        if secs >= LOCK_ALERT_SECS:
            self.acc.alerts.event("signin.locked", "The player %s is locked for %s after %d wrong passwords%s." % (
                p.name, wait_text(secs), p.fails, " from %s" % conn.source if getattr(conn, "source", None) else ""),
                "%s is locked for %s after wrong passwords" % (p.name, wait_text(secs)), p.name.lower())
        return secs

    def missed(self, p, what, conn=None):
        secs = self.count_miss(p, conn)
        if not secs:            # one of the first tries: no wait yet
            return ("err", "WRONG", "Wrong %s. Try again." % what)
        return ("err", "LOCKED", "wait=%d Wrong %s. Try again in %s." % (secs, what, wait_text(secs)))

    def passed(self, p):
        if p.fails or p.locked_until:
            p.fails, p.locked_until, p.missed_at = 0, 0.0, 0.0
            self.acc.save_player(p)


def choose_password(pend, field, value, first_label="New password", info=None, cred=True, avoid=None):
    """The choose-and-confirm steps, shared by sign-up, the first sign-in with a temporary password and
    a change. pend holds step "new" or "again". Returns an ask step, or ("chosen", hash). cred: the steps
    may be answered by a client's password field (a sign-up only). avoid: (key, mac) of a temporary
    password the new one may not be. Between the two answers only a keyed HMAC of the first is held (a
    random key per dialog, never stored); the slow scrypt hash is made once, after the two match, so a
    mismatch costs nothing."""
    if pend["step"] == "new" and field == "password":
        if avoid and hmac.compare_digest(
                hmac.new(avoid[0], temp_key(value).encode("utf-8", "replace"), hashlib.sha256).digest(), avoid[1]):
            problem = "Choose a password of your own, not the one we emailed. " + PW_RULE
        else:
            problem = password_problem(value)
        if problem:
            return ask("password", first_label, True, info=[problem], cred=cred, new=True)
        key = secrets.token_bytes(32)
        pend.update(step="again", hkey=key, mac=hmac.new(key, value.encode("utf-8"), hashlib.sha256).digest())
        return ask("confirm", "Type it again", True, cred=cred, new=True)
    if pend["step"] == "again" and field == "confirm":
        key, mac = pend.pop("hkey", None), pend.pop("mac", None)
        if key and hmac.compare_digest(hmac.new(key, value.encode("utf-8", "replace"), hashlib.sha256).digest(), mac):
            return ("chosen", hash_password(value))
        pend.update(step="new")
        return ask("password", first_label, True, info=["The two did not match. " + PW_RULE], cred=cred, new=True)
    return ("err", "STATE", "not what was asked")


DELETED_KIND = "deleted"        # the kind in email_log of the notice that an admin deleted an account
DELETED_SUBJECT = "ParlorNet: your account was deleted"
DATAREQUEST_KIND = "datarequest"    # the kind in email_log of the mail that gives a player the data held about them
DATAREQUEST_PER_ADDRESS_DAY = 2     # data request mails to one address in a day
DATAREQUEST_PER_DAY = 20            # data request mails from the whole server in a day
SIGNUP_LAST = ("Nothing is kept until you sign in with this password. If you did not sign up for an account, "
               "you can ignore this message and it will expire shortly.")


class MailOut:
    """Mail for sign-up and recovery, within the caps of docs/accounts.md. The
    message carries nothing the requester typed but the address it goes to and
    the name (letters, digits, - and _, at most 12)."""

    def __init__(self, acc):
        self.acc = acc
        self.mailer = Mailer(acc.settings)
        self.blocked_seen = None

    def read_blocked_file(self):
        """Addresses never to mail again, one per line, from the file named by the
        setting email.blocked_file (read when it changes). The public release only
        reads the file; whatever fills it (a mail provider's bounce and complaint
        list, say) is the operator's own, separate service."""
        path = self.acc.settings.get("email.blocked_file")
        if not path:
            return
        try:
            stamp = os.stat(path).st_mtime_ns
            if stamp == self.blocked_seen:
                return
            added = []
            with open(path, encoding="ascii", errors="replace") as f:
                for line in f:
                    addr = line.strip().lower()
                    if addr and not addr.startswith("#") and EMAIL_RE.match(addr) \
                            and not self.acc.store.email_blocked(addr):
                        self.acc.store.block_email(addr, "listed in the blocked file")
                        added.append(addr)
            self.blocked_seen = stamp
            if added:
                shown = ", ".join(added[:5]) + (" and %d more" % (len(added) - 5) if len(added) > 5 else "")
                self.acc.alerts.event("mail.blocked", "The blocked file added %s to the blocked list: %s." % (
                    "an address" if len(added) == 1 else "%d addresses" % len(added), shown),
                    "%s added to the blocked list" % ("an address" if len(added) == 1 else "%d addresses" % len(added)),
                    "file")
        except OSError:
            pass

    @property
    def issuer(self):
        return self.acc.server_name or "ParlorNet"

    def where(self, name):
        """Where to sign in, as a sentence: the web and telnet addresses the server speaks now."""
        places = self.acc.places() if callable(getattr(self.acc, "places", None)) else []
        if not places:
            return "Sign in as %s where you signed up." % name
        return "Sign in as %s %s." % (name, " or ".join(places))

    def lim(self, key, default=None):
        return int(self.acc.settings.get("email.limit." + key, EMAIL_LIMITS[key][0] if default is None
                                         else default))

    def caps(self, conn, name, addr, kind="signup"):
        """None if a mail may go out now, else the refusal. kind is "signup"
        (any mail during a sign-up, including the notice to an address that
        already has a name) or "recovery" (to the address on file of an
        existing account): each has its own server-wide budget, so a flood of
        sign-ups cannot use up recovery. A sign-up mail passes the same checks
        whether or not its address is in use, so the answer never tells."""
        st, now, L = self.acc.store, time.time(), self.lim
        source = getattr(conn, "source", None)
        self.read_blocked_file()
        if self.acc.settings.get("email.paused") == "1":
            return ("err", "PAUSED", "email sign-up is paused here. Try again later.")
        if st.email_blocked(addr):
            return ("err", "NOMAIL", "mail to that address cannot be delivered")
        if getattr(conn, "mails", 0) >= L("per_connection"):
            return ("err", "BUSY", "wait=0 too many emails on this connection. Reconnect to try again.")
        if source:
            refusal = None
            if st.email_count(now - 3600, source=source)[0] >= L("per_source_hour"):
                refusal = ("err", "BUSY", "wait=3600 Too many emails asked from your address. Try again in an hour.")
            elif st.email_count(now - 86400, source=source)[0] >= L("per_source_day"):
                refusal = ("err", "BUSY", "wait=86400 Too many emails asked from your address today")
            elif kind == "signup" and st.blocked_for_source(source, now - 86400) >= SOURCE_BOUNCES:
                refusal = ("err", "BUSY", "wait=86400 Mail asked from your address bounced. Try again tomorrow.")
            if refusal:
                return refusal
        if kind == "recovery":
            # Recovery is counted against the asking client address first: at most
            # RECOVERY_PER_REQUESTER for one name from one address a day. An address the
            # name has signed in from lately (its owner's) has its own allowance and is not
            # held up by what strangers asked for that name or address ("recovery-own" mail).
            if not getattr(conn, "operator", False) and st.email_count(
                    now - 86400, name=name, source=source or "", kind=("recovery", "recovery-own"))[0] \
                    >= RECOVERY_PER_REQUESTER:
                return ("err", "BUSY", "wait=86400 You asked for this name's recovery twice today. Try again tomorrow.")
            if getattr(conn, "operator", False) or self.acc.is_trusted(name, source):
                if now - st.email_count(now - 3600, addr=addr, kind="recovery-own")[1] < 60:
                    return ("err", "BUSY", "wait=60 An email just went to this address. Try again in a minute.")
                return self.server_recovery_caps(st, now, L, own=True)
        # Recovery to an address on file counts only recovery mail to it, so sign-ups naming that
        # address (each sends its owner a notice) cannot use up its owner's recovery.
        # Invitation mail is left out of what counts to an address here, so that it cannot hold up the
        # address's own sign-up or recovery mail (it has caps of its own, invite_caps).
        ak = "recovery" if kind == "recovery" else None
        skip = None if ak else (invitemail.KIND, DATAREQUEST_KIND)
        n, last = st.email_count(now - 3600, addr=addr, kind=ak, skip=skip)
        if now - last < 60:
            return ("err", "BUSY", "wait=%d An email just went to this address. Try again in a minute."
                    % (60 - (now - last) + 1))
        if n >= L("per_address_hour"):
            return ("err", "BUSY", "wait=3600 Too many emails to this address. Try again in an hour.")
        if st.email_count(now - 86400, addr=addr, kind=ak, skip=skip)[0] >= L("per_address_day"):
            return ("err", "BUSY", "wait=86400 Too many emails to this address today. Try again tomorrow.")
        shared = ("signup", "recovery", "admin")        # not the owners' own recovery mail
        # (recovery: no hourly cap per name; each asking address has its own two a day, so one
        # address cannot use up the name's hour, and it takes two to use up its day)
        if (kind != "recovery" and st.email_count(now - 3600, name=name, kind=shared)[0] >= L("per_name_hour")) or \
                st.email_count(now - 86400, name=name, kind=shared)[0] >= L("per_name_day"):
            return ("err", "BUSY", "wait=3600 Too many emails for this name. Try again later.")
        if kind == "recovery":
            return self.server_recovery_caps(st, now, L)
        alert = self.acc.alerts.event
        for key, secs, word in (("per_minute", 60, "minute"), ("per_hour", 3600, "hour")):
            n = st.email_count(self.since(now, secs), kind="signup")[0]
            if n >= L(key):
                alert("signup.limit", "Sign-up mail was refused, because %d went out in the last %s and "
                      "email.limit.%s is %d." % (n, word, key, L(key)),
                      "sign-up mail is full for this %s (%d sent)" % (word, n), word)
                return ("err", "BUSY", "wait=300 Sign-up is busy just now. Try again in a few minutes.")
        n = st.email_count(self.since(now, 86400), kind="signup")[0]
        if n >= L("per_day"):
            alert("signup.limit", "Sign-up mail was refused, because %d went out today and email.limit.per_day "
                  "is %d." % (n, L("per_day")), "sign-up mail is full for today (%d sent)" % n, "day")
            return ("err", "BUSY", "wait=86400 Email sign-up is full for today. Try again tomorrow.")
        n = st.email_count(now - 86400, new=True)[0]
        if n >= L("new_per_day"):
            alert("signup.limit", "Sign-up mail was refused, because %d went to new addresses today and "
                  "email.limit.new_per_day is %d." % (n, L("new_per_day")),
                  "sign-up mail to new addresses is full for today (%d sent)" % n, "new")
            return ("err", "BUSY", "wait=86400 New sign-ups are full for today. Try again tomorrow.")
        if self.acc.new_signups_held():
            alert("signup.limit", "New sign-up mail is held, because mail asked for from more than 3 client "
                  "addresses bounced in a day. Resume it in the admin menus, under Sign-in, Sending.",
                  "new sign-up mail is held after bounces", "held")
            return ("err", "PAUSED", "new email sign-ups are paused. Try again later.")
        return None

    def since(self, now, secs):
        """The start of a server-wide window: its length back, or when the
        operator last cleared the budgets (admin menus), whichever is later.
        A clear time that is not in the past (a hand-edited settings file) is
        ignored: it would otherwise switch the server-wide mail limits off."""
        return max(now - secs, past_time(self.acc.settings.get("budgets.cleared"), now))

    def server_recovery_caps(self, st, now, L, own=False):
        """The server's recovery budgets: one for strangers' requests (kind
        "recovery"), one for owners' own (kind "recovery-own": asked from an
        address the name signed in from, or finished by signing in with the
        mailed password), so strangers' resets never use up the owners'."""
        if own:
            if st.email_count(self.since(now, 3600), kind="recovery-own")[0] >= L("own_recovery_per_hour"):
                return ("err", "BUSY", "wait=300 Email is busy just now. Try again in a few minutes.")
            if st.email_count(self.since(now, 86400), kind="recovery-own")[0] >= L("own_recovery_per_day"):
                return ("err", "BUSY", "wait=86400 Email is full for today. Try again tomorrow.")
            return None
        if st.email_count(self.since(now, 60), kind="recovery")[0] >= L("recovery_per_minute") or \
                st.email_count(self.since(now, 3600), kind="recovery")[0] >= L("recovery_per_hour"):
            return ("err", "BUSY", "wait=300 Email is busy just now. Try again in a few minutes.")
        if st.email_count(self.since(now, 86400), kind="recovery")[0] >= L("recovery_per_day"):
            return ("err", "BUSY", "wait=86400 Email is full for today. Try again tomorrow.")
        return None

    SEND_SECS_MAX = 15.0

    def send(self, conn, name, addr, subject, body, kind="signup", hold=False):
        """None if sent, else the refusal. hold: a sign-up mail the address cooldown holds back. It passes
        the same caps and is counted as if sent, and takes about as long as sending has lately, but nothing
        goes out, so the requester cannot tell it from a mail that went."""
        refused = self.caps(conn, name, addr, kind)
        if refused:
            return refused
        source = getattr(conn, "source", None)
        if kind == "recovery" and (getattr(conn, "operator", False) or self.acc.is_trusted(name, source)):
            kind = "recovery-own"
        self.acc.store.email_sent(addr, name, kind == "signup", kind, source or "")
        conn.mails = getattr(conn, "mails", 0) + 1
        if hold:
            time.sleep(getattr(self, "send_secs", 0.0))
            return None
        began = time.monotonic()
        sent = self.mailer.send(addr, subject, body)
        if kind == "signup":            # how long a send takes, for held mail to take as long
            took = min(self.SEND_SECS_MAX, time.monotonic() - began)
            self.send_secs = 0.8 * getattr(self, "send_secs", took) + 0.2 * took
        if sent:
            return None
        if getattr(self.mailer, "permanent", False):
            self.acc.store.block_email(addr, "refused by the mail server")
            self.acc.alerts.event("mail.blocked", "Mail to %s went on the blocked list, because the mail server "
                                  "refused that address." % addr, "mail to %s was refused" % addr, addr)
            return ("err", "NOMAIL", "mail to that address cannot be delivered")
        self.acc.alerts.event("mail.failed", "A %s mail to %s could not be sent: %s." % (
            "sign-up" if kind == "signup" else "recovery", addr, self.mailer.error or "unknown error"),
            "mail could not be sent", kind)
        return ("err", "NOMAIL", "the email could not be sent. Try again later.")

    def welcome(self, conn, name, addr, pw):
        """A sign-up's mail: the name, its temporary password, where to sign in, and that it expires.
        None if sent, else the refusal."""
        body = ("Here is the password for your new ParlorNet account on %s.\n\n%s\n\n"
                "%s It works for %s. The first time you sign in with it, you choose a password of "
                "your own.\n\n%s\n" % (self.issuer, "\n".join(password_lines(name, pw)), self.where(name),
                                       TEMP_TEXT, SIGNUP_LAST))
        return self.send(conn, name, addr, "Your ParlorNet password", body)

    def forgot(self, conn, p, pw):
        """A forgotten password's mail to the address on file: a temporary password. None, or the refusal."""
        body = ("Someone asked for a new password for %s on %s, perhaps you.\n\n%s\n\n"
                "%s It works for %s. When you sign in with it, you choose a new password. Until then "
                "your old password keeps working.\n\nIf you did not ask for this, ignore this message. "
                "Nothing changes.\n" % (p.name, self.issuer, "\n".join(password_lines(p.name, pw)),
                                        self.where(p.name), TEMP_TEXT))
        return self.send(conn, p.name, p.email, "Your new ParlorNet password", body, kind="recovery")

    def deleted(self, name, addr, terms_url=""):
        """The notice that an admin deleted an account, to the address the account had. It is one fixed
        text (deleted_text): neither an operator nor an admin writes it. It is counted in the mail log
        under its own kind (DELETED_KIND), so it uses none of the sign-up or recovery budgets, and it
        goes out at once, for the admin chose it. Returns None if it was sent, else why not."""
        if self.acc.store.email_blocked(addr):
            return "mail to that address cannot be delivered"
        self.acc.store.email_sent(addr, UNKNOWN, False, DELETED_KIND)       # the account is gone: no name in the log
        subject, body = self.deleted_text(name, terms_url)
        if self.mailer.send(addr, subject, body):
            return None
        why = self.mailer.error or "unknown error"
        if getattr(self.mailer, "permanent", False):
            self.acc.store.block_email(addr, "refused by the mail server")
        self.acc.alerts.event("mail.failed", "A mail about a deleted account could not be sent: %s." % why,
                              "mail could not be sent", DELETED_KIND)
        return why

    def deleted_text(self, name, terms_url=""):
        """(subject, body) of the deleted-account notice. The body holds only the account's name, the
        server's name and the terms page's address: no password, key or other private data."""
        lines = ["The account %s on the ParlorNet server %s was deleted. Its profile, scores and game record "
                 "were deleted as well." % (name, self.issuer), "",
                 "If you did not expect this, contact the operator of the server."]
        if terms_url:
            lines.append("The terms and privacy page of the server is at %s." % terms_url)
        return DELETED_SUBJECT, "\n".join(lines) + "\n"

    def datarequest_caps(self, addr, bcc=None):
        """None if a data request mail to this address may go out now, else why not, as a short phrase. It has caps
        of its own and uses none of the sign-up or recovery budgets: two a day to one address, DATAREQUEST_PER_DAY
        from the server, and the day's total of mail (email.limit.total_per_day). Nothing goes out while sending
        is paused or when the address, or the extra address, is on the blocked list."""
        st, now = self.acc.store, time.time()
        self.read_blocked_file()
        if self.acc.settings.get("email.paused") == "1":
            return "email is paused"
        if st.email_blocked(addr):
            return "the address is on the blocked list"
        if bcc and st.email_blocked(bcc):
            return "the extra address is on the blocked list"
        if st.email_count(now - 86400, addr=addr, kind=DATAREQUEST_KIND)[0] >= DATAREQUEST_PER_ADDRESS_DAY:
            return "this address had its data request mails for the day"
        since = self.since(now, 86400)
        if st.email_count(since, kind=DATAREQUEST_KIND)[0] >= DATAREQUEST_PER_DAY:
            return "the server's data request mail for the day is used up"
        if st.email_count(since)[0] >= self.lim("total_per_day"):
            return "the server's mail for the day is used up"
        return None

    def datarequest(self, name, addr, subject, body, attachment=None, bcc=None, source=""):
        """The mail that gives a player the data the server holds about them (parlord/datarequest.py), to the
        address on their account and, when the admin gave one, with a copy to one more address that is named
        nowhere in the mail. The caps are datarequest_caps. It is counted in the mail log under its own kind,
        datarequest, with the player's name and the address that asked for it (source). The extra address is
        not logged or kept. Returns None if it was sent, else why not."""
        why = self.datarequest_caps(addr, bcc)
        if why:
            return why
        self.acc.store.email_sent(addr, name, False, DATAREQUEST_KIND, source or "")
        if self.mailer.send(addr, subject, body, bcc=bcc, attachment=attachment):
            return None
        why = self.mailer.error or "unknown error"
        if getattr(self.mailer, "permanent", False):
            self.acc.store.block_email(addr, "refused by the mail server")
        self.acc.alerts.event("mail.failed", "A data request mail could not be sent: %s." % why,
                              "mail could not be sent", DATAREQUEST_KIND)
        return why

    def invite_caps(self, name, addr, inviter):
        """None if an invitation mail to this player (name, at addr) about this inviter may go out now, else why
        not, as a short phrase. The caps are in docs/accounts.md, Invitation mail. A cap only stops the mail, and
        the invitation itself works. Every one of them is counted in the mail log (kind invite), so a restart
        does not reset them, and invitation mail is the first to stop when the day's mail runs low."""
        st, now = self.acc.store, time.time()
        S = self.acc.settings
        self.read_blocked_file()
        if S.get("email.paused") == "1":
            return "email is paused"
        if st.email_blocked(addr):
            return "the address is on the blocked list"
        day = now - 86400
        if st.email_count(day, addr=addr, kind=invitemail.KIND)[0] >= invitemail.per_day(S):
            return "this player had their mails for the day"
        if st.email_count(now - invitemail.PER_INVITER_SECS, addr=addr, kind=invitemail.KIND,
                          inviter=inviter)[0] >= 1:
            return "this player had a mail about this inviter in the last day"
        since = self.since(now, 86400)
        if st.email_count(since, kind=invitemail.KIND)[0] >= invitemail.total_per_day(S):
            return "the server's invitation mail for the day is used up"
        if st.email_count(since)[0] >= int(self.lim("total_per_day") * invitemail.BUDGET_SHARE):
            return "the day's mail is running low, and sign-up and password mail come first"
        return None

    def invite(self, name, addr, inviter, game, web=""):
        """The mail that tells a player someone invited them to a table, to the address on their account. It is
        one fixed text (invite_text), and the caps are invite_caps. Counted in the mail log under its own kind,
        invite, with the inviter's name. Returns None if it was sent, else why not."""
        why = self.invite_caps(name, addr, inviter)
        if why:
            return why
        self.acc.store.email_sent(addr, name, False, invitemail.KIND, inviter=inviter)
        subject, body = self.invite_text(inviter, game, web)
        if self.mailer.send(addr, subject, body):
            return None
        why = self.mailer.error or "unknown error"
        if getattr(self.mailer, "permanent", False):
            self.acc.store.block_email(addr, "refused by the mail server")
        self.acc.alerts.event("mail.failed", "An invitation mail could not be sent: %s." % why,
                              "mail could not be sent", invitemail.KIND)
        return why

    def invite_text(self, inviter, game, web=""):
        """(subject, body) of the invitation mail. Nobody can add words to it: it holds the inviter's name (letters,
        digits, - and _, at most 12), the game's name, the server's name and its web address, and nothing from the
        table, such as chat or a note. It has no password or key. web: the web address of the server ("" when it
        has none), where the player signs in and finds their profile settings."""
        lines = ["%s invited you to a game of %s on the ParlorNet server %s." % (inviter, game, self.issuer), ""]
        if web:
            web = web if web.endswith("/") else web + "/"
            lines += ["To answer the invitation, sign in at %s. It stays open for up to an hour." % web, "",
                      "To stop these mails, open the profile settings page at %sprofile.htm and clear the "
                      "box about email, or type /privacy mail off at a console." % web]
        else:
            lines += ["To answer the invitation, sign in to the server. It stays open for up to an hour.", "",
                      "To stop these mails, type /privacy mail off at a console, or clear the box about email "
                      "on the profile settings page of the server's web site."]
        return "ParlorNet: %s invited you to play %s" % (inviter, game), "\n".join(lines) + "\n"

    def held(self, conn, name, addr):
        """A sign-up whose address had its one sign-up email within the cooldown: no mail, but the same
        caps, count and time as one (send, hold). None, or the refusal any sign-up mail would get."""
        return self.send(conn, name, addr, None, None, hold=True)

    def notice(self, conn, name, addr, owner):
        """A sign-up gave an address that already has a name: tell its owner
        (the sign-up dialog goes on exactly as for a free address, so it
        never tells who owns what). It is that address's one sign-up email
        for the cooldown, like any other. None if sent, else the refusal."""
        return self.send(conn, name, addr, "Your ParlorNet address",
                         "Someone asked to sign up a new name on %s with this address. It already has a\n"
                         "name there: %s. To play, sign in as %s. If you forgot your password, answer\n"
                         "reset when the server asks for it, and we email you a new one.\n\n"
                         "If you did not ask for this, ignore this message.\n"
                         % (self.issuer, owner.name, owner.name))


# ---- sign-in methods: checked at every sign-in ----------------------------------------

class NoneSignIn(Part):
    """The name alone (a LAN, a festival): asks nothing."""
    name = "none"
    needs = None

    def begin(self, conn, p):
        return ("ok", p, None)

    def answer(self, conn, field, value):
        return ("err", "STATE", "nothing was asked")


RESET_SENT = ["We emailed a new password to the address on file.",
              "It works for 24 hours. Your old password works until you use it.",
              "Type the new one here, or sign in with it later."]
CHANGE_NOW = ["That was a temporary password. Choose a password of your own now."]


class PasswordSignIn(Part):
    """A password the player chose, stored as an scrypt hash, or a temporary
    password (p.temp: until when, then its scrypt hash) from a sign-up mail, a
    forgotten password's mail or the operator's reset. A right temporary
    password confirms a pending account and asks at once for a password of the
    player's own; only then is the player signed in. Forgotten: with an
    address on file, answer reset for a temporary password by mail (this goes
    ahead while the name is locked: it has its own limits, and a temporary
    password is checked while locked); the old password keeps working until
    the temporary one is used. Without an address, the operator's reset gives
    one."""
    name = "password"
    label = "Password"
    needs = "password"

    @staticmethod
    def recoverable(p):
        return bool(p.email) and not p.pending

    def begin(self, conn, p):
        lock = self.locked(p)
        if lock and not self.recoverable(p) and not temp_live(p.temp) and not self.acc.has_keys(p):
            return lock
        conn.pending = {"flow": "signin", "name": p.name, "step": "password"}
        if lock:
            left = int(p.locked_until - time.time())
            note = ["Too many wrong answers for %s. Sign-in is on hold for %s." % (p.name, wait_text(left))]
            if self.recoverable(p):
                note.append("Answer reset to get a new password by email now.")
        elif p.pending:
            note = ["Type the password we emailed you."]
        else:
            note = ["Forgot your password? Answer reset and we email you a new one."] if self.recoverable(p) else None
        return ask("password", self.label, True, cred=True, note=note)

    def change_begin(self, conn, p):
        conn.pending = {"flow": "change", "name": p.name, "step": "current"}
        return ask("current", "Current password", True)

    def answer(self, conn, field, value):
        pend = conn.pending
        p = self.acc.player(pend["name"])
        if p is None:
            conn.pending = None
            return ("err", "STATE", "there is no such player")
        step = pend["step"]
        if step == "password" and field == "key" and pend.get("flow") == "signin":
            return self.key_answer(conn, p, value)
        if step in ("password", "current") and field == step:
            if step == "password" and value.strip().lower() == "reset" and self.recoverable(p):
                pw = temp_password()
                refused = self.mail.forgot(conn, p, pw)
                if refused:
                    conn.pending = None
                    return refused
                p.temp = temp_cred(pw)
                self.acc.save_player(p)
                return ask("password", self.label, True, info=RESET_SENT)
            refused = self.acc.rate(conn, "check", CHECKS_PER_SOURCE)
            if refused:
                conn.pending = None
                return refused
            # A temporary password (about 59 bits, mailed or given by the operator) works while the name is
            # locked and while the wrong-answer budgets are spent, so recovery by mail always goes ahead.
            if step == "password" and check_temp(value, p.temp):
                return self.change_now(pend, p, value)
            lock = self.locked(p) or (self.budget(conn, p) if step == "password" else None)
            if lock:
                conn.pending = None
                return lock
            if check_password(value, p.cred):
                self.passed(p)
                if step == "current":
                    pend.update(step="new")
                    return ask("password", "New password", True, info=[PW_RULE], new=True)
                conn.pending = None
                return ("ok", p, None)
            conn.pending = None
            return self.missed(p, "password", conn)
        if step in ("new", "again"):
            r = choose_password(pend, field, value, cred=False, avoid=pend.get("avoid"))
            if r[0] != "chosen":
                if r[0] == "err":
                    conn.pending = None
                return r
            conn.pending = None
            p.cred, p.temp, p.pending = r[1], "", 0.0
            p.fails, p.locked_until, p.missed_at = 0, 0.0, 0.0
            self.acc.save_player(p)
            return ("ok", p, None, {"revoke": True})    # a new password: other sessions end
        conn.pending = None
        return ("err", "STATE", "not what was asked")

    def key_answer(self, conn, p, value):
        """AUT key: a sign-in key (docs/accounts.md, Staying signed in) answers the password question. A right
        key signs in like the password, also while the name is locked or the wrong-answer budgets are spent,
        as a temporary password does (128 random bits are not guessed). A wrong one, an expired one or a
        forgotten one is refused with ERROR NOKEY, so the computer forgets it and asks for the password. It
        counts toward the name's lockout and the budgets like a wrong password, unless the name is locked or
        the budgets are spent already, when it is refused with the wait and not counted again."""
        conn.pending = None
        refused = self.acc.rate(conn, "check", CHECKS_PER_SOURCE)
        if refused:
            return refused
        n = self.acc.key_check(p, value, conn)
        if n:
            self.passed(p)
            return ("ok", p, None, {"key": n})
        lock = self.locked(p) or self.budget(conn, p)
        if lock:
            return ("err", "NOKEY", lock[2])
        secs = self.count_miss(p, conn)
        if not secs:
            return ("err", "NOKEY", NOKEY_TEXT)
        return ("err", "NOKEY", "wait=%d %s in %s" % (secs, NOKEY_TEXT, wait_text(secs)))

    def change_now(self, pend, p, value):
        """A right temporary password: the account is confirmed (a pending one keeps its name from now on)
        and the player chooses a password of their own before signing in."""
        if p.pending:
            p.pending, p.verified = 0.0, True
            other = self.acc.player_by_email(p.email)
            if other is not None and other is not p:
                p.email = None              # an address belongs to one account: the one confirmed first
            signed_up(self.acc, p)
        else:
            self.acc.store.recovery_done(p.name)    # the owner's: off the strangers' budget, onto the owners'
        p.fails, p.locked_until, p.missed_at = 0, 0.0, 0.0
        self.acc.save_player(p)
        key = secrets.token_bytes(32)
        pend.update(step="new", avoid=(key, hmac.new(key, temp_key(value).encode("utf-8", "replace"),
                                                     hashlib.sha256).digest()))
        return ask("password", "New password", True, info=CHANGE_NOW + [PW_RULE], new=True)

    def operator_reset(self, p):
        """A temporary password for the operator to give the player: the old password stops working, the
        temporary one works within TEMP_SECS, and then a new password is chosen. (text, password)."""
        pw = temp_password()
        p.cred, p.temp = "", temp_cred(pw)
        return ("Temporary password for %s: %s. They sign in with it within 24 hours and choose a new "
                "password." % (p.name, pw), pw)


# ---- sign-up methods: make the account and what the sign-in method needs ------------------

AGREE_TRIES = 3             # answers that are neither yes, show nor no before the sign-up ends
AGREE_SHOWS = 5             # times a player may answer show (or view) to read the terms, for one question
AGREE_SHOW = ("show", "view")


def reads_long(conn):
    """True for a connection that reads a long text a page at a time: it sent PAGE with a size (the public
    port), or declared the letter m in caps= (a server extension, which PAGE is refused for)."""
    return bool(getattr(conn, "pag", 0)) or "more" in getattr(conn, "can", ())


def agree_ask(acc, conn, pend, text=()):
    """The agreement question, a text ask step with its lines before it, or None when the server asks nothing
    (no terms page and no signup.min_age). The dialog's step becomes "agree". The explanation comes with every
    asking, so it is always the last thing shown before the question. The label offers the answer show to a
    connection that asked for pages (PAGE). text: the terms page's lines, sent ahead of the explanation as a
    long text (TEXT lines, which page) and never as INFO lines."""
    ag = acc.agreement()
    if ag is None:
        return None
    pend["step"] = "agree"
    return ask("agree", ag.label_for(reads_long(conn)), info=ag.lines, agree=True, text=text)


def agree_answer(acc, conn, pend, field, value):
    """The answer to the agreement question: ("yes", (time, hash of the terms)) to go on and make the account,
    an ask step when the answer was something else, or the refusal. Only the word yes goes on (any case, any
    spaces around it). no, n or nothing ends the sign-up and makes nothing, and so does the third answer that
    is none of these. show or view asks the question again after the terms page's text, when the connection
    asked for pages and the server has the text, up to AGREE_SHOWS times and without counting as a wrong
    answer. From a connection that does not page, show asks the question again with the explanation, which
    has the page's address. A show past the limit, or with no text and no address to give, counts as a wrong
    answer."""
    if field != "agree":
        conn.pending = None
        return ("err", "STATE", "not what was asked")
    v = value.strip().lower()
    if v == "yes":
        ag = acc.agreement()
        return ("yes", (time.time(), ag.hash if ag else ""))
    if v in ("", "n", "no"):
        conn.pending = None
        return ("err", "CANCELLED", agreement.text("declined"))
    ag = acc.agreement()
    if v in AGREE_SHOW and ag is not None and (ag.can_show or ag.address):
        pend["shows"] = pend.get("shows", 0) + 1
        if pend["shows"] <= AGREE_SHOWS:
            paging = reads_long(conn) and ag.can_show
            return agree_ask(acc, conn, pend, ag.shown() if paging else ()) or ("err", "STATE", "not what was asked")
    pend["tries"] = pend.get("tries", 0) + 1
    if pend["tries"] >= AGREE_TRIES:
        conn.pending = None
        return ("err", "AGREE", agreement.text("unanswered"))
    return agree_ask(acc, conn, pend) or ("err", "STATE", "not what was asked")


class NoneSignUp(Part):
    """Claim a free name: nothing is asked (with sign-in none)."""
    name = "none"

    def begin(self, conn, name):
        conn.pending = {"flow": "signup", "name": name}
        return agree_ask(self.acc, conn, conn.pending) or self.made(conn, name)

    def made(self, conn, name, agreed=None):
        conn.pending = None
        return create(self.acc, name, agreed=agreed)

    def answer(self, conn, field, value):
        pend = conn.pending
        if pend.get("step") != "agree":
            return ("err", "STATE", "nothing was asked")
        r = agree_answer(self.acc, conn, pend, field, value)
        return self.made(conn, pend["name"], r[1]) if r[0] == "yes" else r


class PasswordSignUp(Part):
    """Choose a password and confirm it (with sign-in password)."""
    name = "password"

    def begin(self, conn, name):
        conn.pending = {"flow": "signup", "name": name, "step": "new"}
        first = "New account %s: choose a password." % name
        return ask("password", "Choose a password", True, cred=True, note=[first, PW_RULE], new=True)

    def answer(self, conn, field, value):
        pend = conn.pending
        if pend["step"] == "agree":
            r = agree_answer(self.acc, conn, pend, field, value)
            if r[0] != "yes":
                return r
            conn.pending = None
            return create(self.acc, pend["name"], cred=pend["cred"], agreed=r[1])
        r = choose_password(pend, field, value, "Choose a password")
        if r[0] != "chosen":
            if r[0] == "err":
                conn.pending = None
            return r
        pend["cred"] = r[1]
        asked = agree_ask(self.acc, conn, pend)
        if asked:
            return asked
        conn.pending = None
        return create(self.acc, pend["name"], cred=r[1])


def create(acc, name, cred="", email=None, temp="", pending=0.0, agreed=None):
    """The new account, unless the name was taken while its sign-up ran, is a reserved word or breaks the rule.
    pending: a sign-up email's account, kept until then unless someone signs in with its temporary password
    (temp). agreed: (time, hash of the terms page) when the player answered the agreement question."""
    refusal = new_name_refusal(name, getattr(acc, "server_name", None))
    if refusal:
        return refusal
    if acc.player(name):
        return ("err", "NAMEINUSE", "that name was just taken")
    refusal = input_refusal(acc, "name", name)
    if refusal:
        return refusal
    p = acc.player(name, create=True)
    p.cred, p.temp, p.email, p.pending = cred, temp, email, pending
    if agreed:
        p.agreed_at, p.agreed_hash = agreed
    acc.save_player(p)
    if not pending:
        signed_up(acc, p)
    return ("ok", p, None)


def signed_up(acc, p):
    """A new account is confirmed: made by a sign-up without mail, or signed into with its mailed password.
    The daily summary counts it, and it is the admin alert signup.confirmed."""
    acc.alerts.signup(p.name)
    acc.alerts.event("signup.confirmed", "A new player, %s, signed up%s." % (
        p.name, " with %s" % p.email if p.email else ""), "%s signed up" % p.name, p.name.lower())


class Signups:
    """The sign-up limits of docs/accounts.md, held by the accounts component:
    how many pending accounts there may be at once, and the address cooldown
    (in the database, by addr_hash only; the address itself is never stored
    for it)."""

    def __init__(self, acc):
        self.acc = acc
        self.lock = threading.Lock()

    def setting(self, key):
        default, least, most, _ = SIGNUP_LIMITS[key]
        try:
            v = int(self.acc.settings.get(key, default))
        except (TypeError, ValueError):
            v = default
        return max(least, min(most, v))

    @property
    def cooldown(self):
        return self.setting("signup.address_cooldown")

    def again_lines(self):
        """Shown after every sign-up mail step, whether a mail went or not."""
        return ["The email may take a while.",
                "You can ask again after %s." % period_text(self.cooldown)]

    def count(self, now=None):
        return self.acc.pending_count(now)

    def full(self, now=None):
        """The refusal while signup.max_pending accounts are pending, else None."""
        now = now or time.time()
        waiting = [p.pending for p in list(self.acc.players.values()) if p.pending > now]
        if len(waiting) < self.setting("signup.max_pending"):
            return None
        left = int(min(waiting) - now) + 1
        waits = "%d sign-up%s waiting" % (len(waiting), " is" if len(waiting) == 1 else "s are")
        self.acc.alerts.event("signup.limit", "Sign-ups were refused, because %s to be confirmed and "
                              "signup.max_pending is %d." % (waits, self.setting("signup.max_pending")),
                              "sign-ups refused, %s to be confirmed" % waits, "pending")
        return ("err", "BUSY", "wait=%d Too many sign-ups in progress. Try again in %s." % (left, wait_text(left)))

    def first_mail(self, h, now=None):
        """True if no sign-up email went to this address within the cooldown; the cooldown starts now
        (unhold() if the mail then does not go). False: hold the mail back."""
        now = now or time.time()
        st = self.acc.store
        with self.lock:
            if st.cooldown_until(h) > now:
                return False
            st.set_cooldown(h, now + self.cooldown)
            return True

    def unhold(self, h):
        with self.lock:
            self.acc.store.clear_cooldown(h)

    def clear(self, addr=None):
        """For the operator: one address's cooldown (the address is hashed for the lookup and never kept)
        or every one. Returns how many were running."""
        st = self.acc.store
        with self.lock:
            return st.clear_cooldown(None if addr is None else st.addr_hash(addr))

    def status(self, now=None):
        now = now or time.time()
        return {"pending": self.count(now), "max_pending": self.setting("signup.max_pending"),
                "pending_ttl": PENDING_SECS, "address_cooldown": self.cooldown,
                "cooldowns": self.acc.store.cooldowns(now)}


class EmailSignUp(Part):
    """Sign up with an address: a pending account is made and its temporary
    password mailed; the dialog then asks for that password, which signs in
    like any later sign-in with it (PasswordSignIn). One sign-up email per
    address in the cooldown, at most signup.max_pending pending accounts at
    once, each for PENDING_SECS (Signups)."""
    name = "email"

    def __init__(self, acc, mail, signin):
        super().__init__(acc, mail)
        self.signin = signin

    def begin(self, conn, name):
        """REGISTER goes straight to the address."""
        conn.pending = {"flow": "signup", "name": name, "step": "email"}
        return self.address_question(["New account: %s." % name])

    @staticmethod
    def address_question(first=()):
        info = ["We email you a password to sign in with. Then you choose your own."]
        return ask("email", "Email address", info=list(first) + info)

    def answer(self, conn, field, value):
        pend = conn.pending
        value = value.strip()
        step = pend["step"]
        if step == "email" and field == "email":
            addr = value.lower()
            if not EMAIL_RE.match(addr):
                return ask("email", "Email address", info=["That is not an email address."])
            name = pend["name"]
            if self.acc.player(name):
                conn.pending = None
                return ("err", "NAMEINUSE", "that name was just taken")
            pend["addr"] = addr
            asked = agree_ask(self.acc, conn, pend)
            if asked:
                return asked
            return self.send_mail(conn, name, addr)
        if step == "agree":
            r = agree_answer(self.acc, conn, pend, field, value)
            if r[0] != "yes":
                return r
            if self.acc.player(pend["name"]):
                conn.pending = None
                return ("err", "NAMEINUSE", "that name was just taken")
            return self.send_mail(conn, pend["name"], pend["addr"], r[1])
        conn.pending = None
        return ("err", "STATE", "not what was asked")

    def send_mail(self, conn, name, addr, agreed=None):
        """The address is given (and the agreement, if the server asks one): the mail and the pending
        account, then the question for the mailed password."""
        refused = self.mail_step(conn, name, addr, agreed)
        if refused:
            conn.pending = None
            return refused
        conn.pending = {"flow": "signin", "name": name, "step": "password"}
        return ask("password", "Password from the email", True,
                   info=["We emailed a password for %s to %s." % (name, addr),
                         "It works for %s. Type it here, or sign in with it later." % TEMP_TEXT]
                   + self.acc.signups.again_lines())

    def mail_step(self, conn, name, addr, agreed=None):
        """The address step's mail and the pending account, within the sign-up limits: None, or the
        refusal. Every path answers alike, makes a pending account the same way and does the same hashing
        work, so the requester learns neither whether the address has a name (finding 5) nor whether a
        mail went:
          - an address mailed for a sign-up within the cooldown: no mail (held);
          - an address that already has a name: its one sign-up email is a notice to its owner;
          - else the temporary password, the only one that signs in to the account.
        Held mail passes the same caps, is counted and takes as long as a mail (MailOut.send). The other
        two make the account with the hash of a temporary password nobody was sent, so nothing signs in
        to it and it is deleted when its time ends."""
        sig = self.acc.signups
        full = sig.full()
        if full:
            return full
        h = self.acc.store.addr_hash(addr)
        first = sig.first_mail(h)
        owner = self.acc.player_by_email(addr) if first else None
        pw = temp_password()
        temp = temp_cred(pw)
        if not first:
            refused = self.mail.held(conn, name, addr)
            if not refused:
                self.acc.alerts.event("signup.limit", "A sign-up mail to %s was held back, because that address "
                                      "had one within %s (signup.address_cooldown)." % (addr, period_text(sig.cooldown)),
                                      "a sign-up mail was held by the address cooldown", "cooldown")
        elif owner is not None:
            refused = self.mail.notice(conn, name, addr, owner)
        else:
            refused = self.mail.welcome(conn, name, addr, pw)
        if refused:
            if first:
                sig.unhold(h)                   # nothing went: the address may have its email later
            return refused
        mailed = first and owner is None
        r = create(self.acc, name, temp=temp, email=addr if mailed else None, pending=time.time() + PENDING_SECS,
                   agreed=agreed)
        return None if r[0] == "ok" else r


# ---- the two registries and what goes together --------------------------------------------

SIGNIN = {"none": NoneSignIn, "password": PasswordSignIn}
SIGNUP = {"none": NoneSignUp, "password": PasswordSignUp, "email": EmailSignUp}
COMBOS = {("none", "none"), ("password", "password"), ("password", "email")}
DEFAULT_SIGNUP = {"none": "none", "password": "password"}


def combo_problem(signin, signup):
    """Why a sign-in and sign-up pair cannot work together, or None."""
    if signin not in SIGNIN:
        return "sign-in is one of: %s" % ", ".join(SIGNIN)
    if signup not in SIGNUP:
        return "sign-up is one of: %s" % ", ".join(SIGNUP)
    if (signin, signup) in COMBOS:
        return None
    return {
        "none": "with sign-in none anyone is anyone; sign-up is none too",
        "password": "sign-in password needs a sign-up that sets one: password or email",
    }[signin]


class Auth:
    """The operator's sign-in method and sign-up method, as one dialog."""

    def __init__(self, acc, signin, signup, label=None):
        self.acc = acc
        self.starts = {}            # client address -> times it started a sign-up (SIGNUPS_PER_SOURCE)
        self.starts_lock = threading.Lock()
        self.mail = MailOut(acc)
        self.signin = SIGNIN[signin](acc, self.mail, label)
        self.signup = EmailSignUp(acc, self.mail, self.signin) if signup == "email" else SIGNUP[signup](acc, self.mail)
        self.name = "%s+%s" % (signin, signup)      # sessions belong to this pair
        self.label = self.signin.label
        self.mailer = self.mail.mailer

    def greeting(self):
        """The greeting's fields AUTH=signin and SIGNUP=signup, and LABEL=text when the operator set its own."""
        g = ["AUTH=%s" % self.signin.name, "SIGNUP=%s" % self.signup.name]
        if self.label and self.label != type(self.signin).label:
            g.append("LABEL=%s" % self.label)
        return g

    def begin(self, conn, name, mode="signin"):
        """mode "signin" (SIGNIN): sign in a name that has an account; an unknown name is refused (ERROR NOPLAYER)
        and counts against the client address as a sign-up does. mode "signup" (REGISTER): sign up only, a taken
        name is refused (ERROR NAMEINUSE)."""
        p = self.acc.player(name)
        if mode == "signup":
            return self.start_signup(conn, name, p)
        if p is not None and p.suspended:
            return ("err", "SUSPENDED", "this name is suspended")
        if p is not None:
            return self.signin.begin(conn, p)
        busy = self.acc.rate(conn, "unknown", SIGNUPS_PER_SOURCE)
        if busy:
            return busy
        return ("err", "NOPLAYER", "no account named %s here" % name)

    def start_signup(self, conn, name, p):
        """The sign-up method for a free name that is not a reserved word and fits the rule for new names."""
        refusal = new_name_refusal(name, getattr(self.acc, "server_name", None))
        if refusal:
            return refusal
        if p is not None:
            return ("err", "NAMEINUSE", "the name %s is taken. Choose another." % name)
        if not self.signup_allowed(getattr(conn, "source", None)):
            self.acc.analytics.report("limit.hit", addr=getattr(conn, "source", None), limit="signup")
            self.acc.alerts.event("signup.limit", "Sign-ups from %s were refused, because that address already "
                                  "started %d in %d minutes." % (conn.source, SIGNUPS_PER_SOURCE[0], SIGNUPS_PER_SOURCE[1] // 60),
                                  "too many sign-ups from %s" % conn.source, "source " + conn.source)
            return ("err", "BUSY", "wait=600 Too many sign-ups from your address. Try again later.")
        refusal = input_refusal(self.acc, "name", name)      # after the count above, so trying names is limited
        if refusal:
            return refusal
        if self.signup.name == "email":
            full = self.acc.signups.full()
            if full:
                return full
        return self.signup.begin(conn, name)

    def signup_allowed(self, source, now=None):
        """At most SIGNUPS_PER_SOURCE sign-ups started from one client address
        (where it is known: the public port, and server extensions that pass
        it with SRC) in a sliding window, kept in memory."""
        if not source:
            return True
        n, secs = SIGNUPS_PER_SOURCE
        now = now or time.time()
        with self.starts_lock:
            if len(self.starts) > 10000:
                for k in [k for k, v in self.starts.items() if not v or now - v[-1] > secs]:
                    del self.starts[k]
            q = [t for t in self.starts.get(source, ()) if now - t < secs]
            if len(q) >= n:
                self.starts[source] = q
                return False
            q.append(now)
            self.starts[source] = q
            return True

    def answer(self, conn, field, value):
        pend = getattr(conn, "pending", None)
        if not pend:
            return ("err", "STATE", "nothing was asked")
        return (self.signup if pend.get("flow") == "signup" else self.signin).answer(conn, field, value)

    def change_begin(self, conn, p):
        if not hasattr(self.signin, "change_begin"):
            return ("err", "NOAUTH", "this server's sign-in has no password to change")
        return self.signin.change_begin(conn, p)
