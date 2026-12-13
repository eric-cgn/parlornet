"""How a line is cut into fields (docs/protocol.md, Writing a line).

Every line is fields separated by one TAB, in both directions. A field never holds a TAB. This module holds
the rules that apply to every line: the characters a request may have, the cut into fields, the options of
the form name=value, the conversion of external text, and the builders of the replies.
"""
import re

TAB = "\t"
MAXLINE = 127                   # characters in a line, TABs included and the line ending not, so that a 128-byte buffer holds a line and its zero
TEXTLINE = 78                   # the width the core wraps text to, so that a line of it shows on an 80-column screen
OPTION_NAME_RE = re.compile(r"^[a-z0-9]+\Z")
ANY_OPTION_RE = re.compile(r"^[A-Za-z0-9]+\Z")
TAB_AS_SPACES = " " * 4


class Refused(Exception):
    """A request line the core cannot run: the reply (a list of lines) says why."""

    def __init__(self, lines):
        super().__init__(lines[0] if lines else "")
        self.lines = lines


def text_in(text):
    """External text as it is first taken in: each TAB becomes four spaces. Text that did not start as a
    protocol field has to pass through here before anything else is done to it (docs/protocol.md, rule 7)."""
    return str(text).replace(TAB, TAB_AS_SPACES)


def printable_field(text):
    """A text taken in from outside, as one field: its TABs made spaces, and every other character that is
    not printable ASCII made a space."""
    return "".join(c if " " <= c <= "~" else " " for c in text_in(text))


def join(*fields):
    """The line that holds these fields. Nothing in a field may be a TAB, so a TAB that slipped in becomes
    four spaces here as well. Empty fields at the end are left out: a trailing empty field is no field."""
    out = [text_in(f) for f in fields]
    while len(out) > 1 and out[-1] == "":
        out.pop()
    return TAB.join(out)


def cut(text, most=MAXLINE):
    """A line cut to at most most characters."""
    return text[:most]


def ok(*fields):
    """The OK line, with any fields after it. Empty fields are left out."""
    return join("OK", *[f for f in fields if str(f) != ""])


def err(code, text=""):
    """The ERROR line: ERROR, the code and the text as one field, cut to the line limit."""
    return cut(join("ERROR", code, text) if text else join("ERROR", code))


def fit_last(fields, most=MAXLINE):
    """fields (the last one is free text) as a line of at most most characters: the last field is cut."""
    head = join(*fields[:-1]) + TAB if len(fields) > 1 else ""
    return head + text_in(fields[-1])[:max(0, most - len(head))]


# ---- the lines of a request ---------------------------------------------------------------------------

class Spec:
    """What a request takes: lo to hi fields after its name (hi None: as many as come), the names of its
    options, and the bare words it allows beside them (words). free: any option name is allowed (NEW)."""

    def __init__(self, lo=0, hi=0, opts=(), words=(), free=False, ext=False):
        self.lo, self.hi, self.opts, self.words, self.free, self.ext = lo, hi, tuple(opts), tuple(words), free, ext


def request_chars_ok(line):
    """A request holds only printable ASCII and TABs."""
    return all(c == TAB or " " <= c <= "~" for c in line)


def split_request(line):
    """A request line (no line ending) -> (the name in upper case, the fields after it). The fields keep their
    empty ones in the middle, and the empty ones at the end are dropped (a trailing empty field is the same as
    no field). Raises Refused for a line that holds bytes a request may not hold."""
    if not request_chars_ok(line):
        raise Refused([err("SYNTAX", "a request is printable ASCII, with TAB between its fields")])
    fields = line.split(TAB)
    while fields and fields[-1] == "":
        fields.pop()
    if not fields or not fields[0]:
        raise Refused([err("UNKNOWN", "there is no such request")])
    return fields[0].upper(), fields[1:]


def read_fields(spec, fields):
    """The fields after a request's name -> (positional fields, {option: value}), by its spec. The positional
    fields come first, up to the spec's most. After them every field is an option, name=value, split at the
    first = only. Once the fields the request must have are there, a name=value field of a request that has
    options is an option, even when another positional field could still come (TOP game=reversi). A request with
    words takes its bare fields as positional ones wherever they stand and reads every name=value field as an
    option. ERROR SYNTAX for too few or too many fields and for an option
    given twice, ERROR BADOPT for an option the request does not know (its value is never echoed)."""
    pos, opts = [], {}
    pattern = ANY_OPTION_RE if spec.free else OPTION_NAME_RE
    for f in fields:
        name, eq, value = f.partition("=")
        form = bool(eq) and pattern.match(name) is not None
        if spec.words:
            if not form:
                pos.append(f)
                continue
        elif (spec.hi is None or len(pos) < spec.hi) and not (form and (spec.opts or spec.free) and len(pos) >= spec.lo):
            pos.append(f)       # a name=value field where an optional field could be is an option of a request that has options
            continue
        elif not (spec.opts or spec.free) or not form:
            raise Refused([err("SYNTAX", "too many fields")])
        if not spec.free and name not in spec.opts:
            raise Refused([err("BADOPT", "the option %s is not known here" % name)])
        if name in opts:
            raise Refused([err("SYNTAX", "the option %s comes twice" % name)])
        opts[name] = value
    if len(pos) < spec.lo:
        raise Refused([err("SYNTAX", "too few fields")])
    return pos, opts


def no_empty(fields):
    """The fields that are not empty."""
    return [f for f in fields if f != ""]


def number(text, lo=0, hi=None):
    """text as a whole number from lo to hi, or None. A number is plain digits."""
    if not text or not text.isdigit() or not text.isascii() or len(text) > 9:
        return None
    n = int(text)
    return n if n >= lo and (hi is None or n <= hi) else None
