"""What a reader gets of a table's events (docs/design/table-events.md, the model).

plan() is the one place that decides it. It takes the events a table holds and what one reader asked for, and
returns the items of the reply in order: events the reader gets, and ranges for the numbers it does not get.
Together the items cover every number from n + 1 to the table's newest, each once. The core makes the lines
from the items, and adds the bodies that need the game's plugin. plan() holds no table, no connection and
no clock, so it is tested on its own.
"""
import re

TAB = "\t"
BOARD, RULES, TURN, CHAT = "BOARD", "RULES", "TURN", "CHAT"
RESERVED_KINDS = (BOARD, RULES, TURN)       # no plugin may use these as the kind of an event it makes
FLAG_LETTERS = "MCO"
KIND_RE = re.compile(r"^[A-Za-z0-9]{1,12}\Z")

# What stands for the name of a deleted account in the text that tables, events, chat lines and the daily records
# keep (docs/accounts.md, Names in saved text). The word is reserved, so nobody can sign up under it.
UNKNOWN = "unknown"
NAME_CHARS = "A-Za-z0-9_-"          # the characters of a name: a name is whole only between two others


def name_pattern(name):
    """The pattern for a whole name in free text: exactly the name's own letters and cases, and no name
    character right before or after it (so bob matches in "thanks bob." and "bob's", not in "bobby" or "bob-2")."""
    return re.compile(r"(?<![%s])%s(?![%s])" % (NAME_CHARS, re.escape(name), NAME_CHARS))


def unname_text(text, name):
    """The text with every whole occurrence of the name replaced by UNKNOWN."""
    return name_pattern(name).sub(UNKNOWN, text) if name and name in text else text


def unname_event(text, name):
    """A stored event with the name of a deleted account replaced. JOIN, INVITE and UNINVITE hold a name as their
    third field, which is replaced when it is the name (in any case, for names are one account whatever their
    case). A CHAT line holds free text as its third field, where only whole occurrences of the name, with its
    own cases, are replaced. The other fields and the other events are never touched, so a seat number or a
    kind that looks like the name stays."""
    f = text.split(TAB)
    if len(f) < 3:
        return text
    if f[0] in ("JOIN", "INVITE", "UNINVITE"):
        if f[2].lower() == name.lower():
            f[2] = UNKNOWN
    elif f[0] == CHAT:
        f[2:] = [unname_text(x, name) for x in f[2:]]
    return TAB.join(f)


class Range:
    """The numbers first to last, none of which the reader gets."""

    def __init__(self, first, last):
        self.first, self.last = first, last

    def __eq__(self, other):
        return isinstance(other, Range) and (self.first, self.last) == (other.first, other.last)

    def __repr__(self):
        return "Range(%d, %d)" % (self.first, self.last)


class Shown:
    """One event the reader gets. text is the stored text (the kind and its fields, joined by TAB). body is
    True for the event that carries lines after its own: the newest BOARD of the reply, a RULES and a TURN."""

    def __init__(self, seq, kind, text, body=False):
        self.seq, self.kind, self.text, self.body = seq, kind, text, body

    def __eq__(self, other):
        return isinstance(other, Shown) and (self.seq, self.kind, self.body) == (other.seq, other.kind, other.body)

    def __repr__(self):
        return "Shown(%d, %s%s)" % (self.seq, self.kind, ", body" if self.body else "")


def parse_kinds(text):
    """The value of kinds=, or the kinds part of a read word -> None for every kind (no value, or *), the empty
    set for none (-), else the set of kinds. None again when the text is not a list of kinds."""
    if text in (None, "", "*"):
        return None
    if text == "-":
        return frozenset()
    kinds = text.split(",")
    return frozenset(kinds) if all(KIND_RE.match(k) for k in kinds) else False


def parse_flags(text):
    """The value of flags=, or the flags part of a read word -> (set of letters, the number after L or None),
    or None when it is not flags. Letters are M, C and O. L is followed by the most events wanted one by one."""
    if text in (None, ""):
        return set(), None
    m = re.match(r"^([MCO]*)(?:L([0-9]{1,5}))?([MCO]*)\Z", text)
    if m is None:
        return None
    return set(m.group(1) + m.group(3)), int(m.group(2)) if m.group(2) else None


def parse_read(word):
    """A read word, @n, @n/kinds or @n/kinds/flags -> (n, kinds, (letters, window)), or None when the word is
    not one. The kinds come out as parse_kinds gives them (False for a list that is no list of kinds)."""
    m = re.match(r"^@([0-9]{1,9})(?:/([^/]*)(?:/([^/]*))?)?\Z", word)
    if m is None:
        return None
    kinds = parse_kinds(m.group(2))
    flags = parse_flags(m.group(3))
    if kinds is False or flags is None:
        return None
    return int(m.group(1)), kinds, flags


def plan(events, last, n, kinds=None, window=None, ignored=(), speakers=None, quiet=None):
    """The items of a reply for the events after n, up to last (the table's newest number).

    events: [(seq, text)], oldest first, the ones the table holds. kinds: None for every kind, else the set
    asked for. window: the most events the reader wants one by one, or None. ignored: the lower-case names the
    reader ignores, and speakers: {seq: lower-case name} of who said each chat line. quiet(seq): True for a
    BOARD that changed nothing the reader would see.

    The events the reader does not get are the ones of a kind it did not ask for, chat from a speaker it
    ignores, a BOARD that changed nothing for it, and everything older than the events the table holds. A
    run of BOARD events with no other shown event between them is only its last one. Only the newest BOARD
    carries its lines. The window keeps the latest events that remain, and always the first RULES and the
    newest BOARD. Every other number falls into a Range, so the items cover n + 1 to last without a gap."""
    if n >= last:
        return []
    speakers = speakers or {}
    shown = []
    for seq, text in events:
        if seq <= n or seq > last:
            continue
        kind = text.split(TAB, 1)[0]
        if kinds is not None and kind not in kinds:
            continue
        if kind == CHAT and speakers.get(seq) in ignored:
            continue
        if kind == BOARD and quiet is not None and quiet(seq):
            continue
        shown.append((seq, kind, text))
    keep = [e for i, e in enumerate(shown) if not (e[1] == BOARD and i + 1 < len(shown) and shown[i + 1][1] == BOARD)]
    if window is not None and len(keep) > max(window, 1):
        newest = next((e for e in reversed(keep) if e[1] == BOARD), None)
        rules = next((e for e in keep if e[1] == RULES), None)
        tail = keep[-max(window, 1):]
        for must in (rules, newest):
            if must is not None and must not in tail:
                tail.append(must)
        keep = sorted(tail, key=lambda e: e[0])
    newest_board = next((e[0] for e in reversed(keep) if e[1] == BOARD), None)
    items, at = [], n + 1
    for seq, kind, text in keep:
        if seq > at:
            items.append(Range(at, seq - 1))
        items.append(Shown(seq, kind, text, body=kind in (RULES, TURN) or seq == newest_board))
        at = seq + 1
    if at <= last:
        items.append(Range(at, last))
    return items


def shown_after(events, n, kinds=None, ignored=(), speakers=None, quiet=None):
    """Whether any event after n is one the reader gets as more than a placeholder: what a waiting request waits
    for. A BOARD counts only when the reader asked for it and it is not quiet for the reader."""
    speakers = speakers or {}
    for seq, text in events:
        if seq <= n:
            continue
        kind = text.split(TAB, 1)[0]
        if kinds is not None and kind not in kinds:
            continue
        if kind == CHAT and speakers.get(seq) in ignored:
            continue
        if kind == BOARD and quiet is not None and quiet(seq):
            continue
        return True
    return False
