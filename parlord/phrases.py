"""The chat modes and the phrase list (docs/chat-commands.md, Chat modes).

The setting chat.mode says what players may say. In open mode, the default, a chat line is anything of up to
56 printable ASCII characters. In preset mode only the phrases on a numbered list go through: a line that is
only a number N says phrase N, and a line that matches a phrase, in any case, says that phrase. In off mode no
chat line goes through at all. The operator can replace the default list with the file phrases.txt in the
site directory, one phrase per line.

Every free-text channel asks the core's one check (Server.chat_check), so no mode can be left out."""
import os
import sys

from . import wire

MODES = ("open", "preset", "off")
DEFAULT_MODE = "open"
MAX_PHRASES = 40
PHRASE_LEN = 56             # the longest chat line, as CHAT keeps it

DEFAULT = ("Hello!", "Good luck!", "Have fun!", "Thanks for the game!", "Your turn.", "Take your time.",
           "One moment, please.", "Are you still there?", "I have to go now.", "Rematch?", "Nice move!",
           "Well played!", "Good game!", "Oops!", "Yes.", "No.", "Maybe.", "Sure!", "Thank you!", "You're welcome.")

ONLY_PHRASES = "Chat here uses set phrases. Type /phrases to see them."
CHAT_OFF = "Chat is turned off on this server."
MUTED = "Your chat is turned off."


def load(path, log=lambda text: print(text, file=sys.stderr, flush=True)):
    """The phrases in a file, one a line (blank lines are skipped), as a tuple; the default list when there is
    no path. Each TAB in the file becomes four spaces before the lines are read. A file that cannot be read, or
    that has more than MAX_PHRASES phrases, a phrase longer than PHRASE_LEN characters, a character that is not
    printable ASCII, or no phrase at all, is reported with log and leaves the default list."""
    if not path:
        return DEFAULT
    try:
        with open(path, encoding="ascii") as f:
            lines = [wire.text_in(l.rstrip("\r\n")).strip() for l in f]
    except (OSError, UnicodeDecodeError) as e:
        log("phrases: %s cannot be read as plain ASCII text (%s), so the default phrases are used"
            % (path, type(e).__name__))
        return DEFAULT
    found = [l for l in lines if l]
    problem = None
    if not found:
        problem = "it has no phrase"
    elif len(found) > MAX_PHRASES:
        problem = "it has %d phrases, and the most is %d" % (len(found), MAX_PHRASES)
    else:
        for n, l in enumerate(found, 1):
            if len(l) > PHRASE_LEN:
                problem = "phrase %d is %d characters long, and the most is %d" % (n, len(l), PHRASE_LEN)
                break
            if any(not " " <= c <= "~" for c in l):
                problem = "phrase %d has a character that is not printable ASCII" % n
                break
    if problem:
        log("phrases: %s is not used, because %s, so the default phrases are used" % (path, problem))
        return DEFAULT
    return tuple(found)


def pick(phrases, text):
    """A chat line -> the phrase it says in preset mode, or None. A line that is only a number N is phrase N
    (from 1), and a line that equals a phrase in any case is that phrase."""
    text = text.strip()
    if text.isdigit() and text.isascii():
        n = int(text)
        return phrases[n - 1] if 1 <= n <= len(phrases) else None
    low = text.lower()
    return next((p for p in phrases if p.lower() == low), None)


def listing(phrases, width):
    """The phrases as lines at most width characters wide, numbered and packed several to a line:
    "1 Hello!  2 Good luck!  3 Have fun!"."""
    out, line = [], ""
    for n, p in enumerate(phrases, 1):
        item = "%d %s" % (n, p)
        if line and len(line) + 2 + len(item) > width:
            out.append(line)
            line = ""
        line = line + "  " + item if line else item
    return out + ([line] if line else [])
