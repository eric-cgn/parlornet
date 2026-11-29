"""Mail for table invitations (docs/accounts.md, Invitation mail).

A player can get an email when someone invites them to a table. The server setting invites.mail turns the
feature on for the server, and it is off unless an operator turns it on. The player's own option, mail.invites,
is on for every account until the player turns it off. This module holds the names, the defaults and the
settings. The mail itself is MailOut.invite in parlord/auth.py, and the core decides when to send it
(Server.mail_invites in parlord/core.py).

Settings come from the admin store or the settings file, else from the environment (PARLOR_INVITES_MAIL and so
on, the key in capitals with _ for the dot), else the default here.
"""
import os

MAIL, PER_DAY, TOTAL_PER_DAY = "invites.mail", "invites.mail_per_day", "invites.mail_total_per_day"
SETTINGS = (MAIL, PER_DAY, TOTAL_PER_DAY)
KIND = "invite"                 # the kind of these mails in the mail log (email_log)
OPTION = "mail.invites"         # the player's option (PRV)
OPTION_DEFAULT = True           # what an account has until its player chooses: the one place this is decided
PER_DAY_DEFAULT, PER_DAY_MOST = 3, 20           # mails a day to one player, from every inviter together
TOTAL_DEFAULT, TOTAL_MOST = 30, 1000            # mails a day from the whole server
PER_INVITER_SECS = 24 * 3600    # at most one mail to a player about the same inviter in this long
BUDGET_SHARE = 0.6              # invitation mail stops once all mail of the day reaches this share of the budget
OFF_WORDS = ("", "off", "0", "no", "false")


def env_name(key):
    """The environment's name for a setting: invites.mail_per_day -> PARLOR_INVITES_MAIL_PER_DAY."""
    return "PARLOR_" + key.upper().replace(".", "_")


def setting(settings, key):
    """A setting's text: the admin store or the settings file (settings), else the environment, else ""."""
    v = settings.get(key)
    if v is None:
        v = os.environ.get(env_name(key), "")
    return (v or "").strip()


def enabled(settings):
    """Whether this server mails invitations. Off unless invites.mail is on."""
    return setting(settings, MAIL).lower() not in OFF_WORDS


def _count(settings, key, default, most):
    v = setting(settings, key)
    return int(v) if v.isdigit() and 1 <= int(v) <= most else default


def per_day(settings):
    """invites.mail_per_day: the most invitation mails a day to one player, from every inviter together."""
    return _count(settings, PER_DAY, PER_DAY_DEFAULT, PER_DAY_MOST)


def total_per_day(settings):
    """invites.mail_total_per_day: the most invitation mails a day from the whole server."""
    return _count(settings, TOTAL_PER_DAY, TOTAL_DEFAULT, TOTAL_MOST)


def check_mail(v):
    v = v.strip().lower()
    if v not in ("", "on", "off"):
        raise ValueError("on or off")
    return v


def _check_count(most, default):
    def check(v):
        v = v.strip()
        if v in ("", "0"):
            return ""
        if not v.isdigit() or not 1 <= int(v) <= most:
            raise ValueError("a whole number from 1 to %d (0 or empty: the default, %d)" % (most, default))
        return str(int(v))
    return check


CHECKS = {MAIL: check_mail, PER_DAY: _check_count(PER_DAY_MOST, PER_DAY_DEFAULT),
          TOTAL_PER_DAY: _check_count(TOTAL_MOST, TOTAL_DEFAULT)}
