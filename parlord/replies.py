"""How to read the core's replies (docs/protocol.md). Every line is fields separated by TAB, and each function here
takes the data lines of one reply, or one line, and cuts them at TAB. The shared commands (parlord/commands.py)
and the server extensions (adapters/) read the replies with them. The functions take nothing of a connection.

Lines that are not rows of the list are skipped. A list reply has TAG and MORE lines, and a table's CLIENT lines
come after its TABLE line."""
import re

TAB = "\t"
LIST_CONTROL = ("TAG", "MORE")     # the lines of a list reply that are not rows


def fields(line):
    """A line cut at TAB."""
    return line.split(TAB)


def is_ok(final):
    """Whether a final line is OK."""
    return final.split(TAB, 1)[0] == "OK"


def ok_fields(final):
    """The fields after OK in a final line."""
    return final.split(TAB)[1:]


def err_code(final):
    """'ERROR CODE text' -> 'CODE', or '' when the line is not an ERROR with a code."""
    f = final.split(TAB)
    return f[1] if f[0] == "ERROR" and len(f) > 1 else ""


def err_text(final):
    """'ERROR CODE text' -> 'text', or the code when there is no text."""
    f = final.split(TAB)
    return f[2] if len(f) > 2 else (f[1] if len(f) > 1 else "error")


def rows(lines, name):
    """The fields of each line that starts with name, in order."""
    return [f for f in (l.split(TAB) for l in lines) if f[0] == name]


def parse_text(lines):
    """The TEXT lines of GET -> the lines of text. A TEXT line with nothing after it is a blank line."""
    return [f[1] if len(f) > 1 else "" for f in rows(lines, "TEXT")]


def parse_tim(lines):
    """TIME's line -> (seconds signed in, the server's time "2026-11-24T21:05:33Z", seconds left, the call's
    seconds left, the player's month's seconds left), each of the last three None for no limit; or None when
    there is no well-formed TIME line."""
    for f in rows(lines, "TIME"):
        if len(f) == 6 and f[1].isdigit() and re.match(r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ\Z", f[2]):
            got = [re.match(r"^%s=(\d+|unl)\Z" % k, v) for k, v in zip(("left", "call", "month"), f[3:])]
            if all(got):
                return (int(f[1]), f[2]) + tuple(None if m.group(1) == "unl" else int(m.group(1)) for m in got)
    return None


def parse_privacy(lines):
    """The privacy options in the lines of PROFILE (your own profile has one line, PROFILE option on|off, for
    each) -> {option: True when it is on}, such as {"invites.known": False, "stats.hidden": True}."""
    return {f[1]: f[2] == "on" for f in rows(lines, "PROFILE")
            if len(f) == 3 and f[2] in ("on", "off") and f[1] not in PROFILE_FIELDS}


def parse_games(lines):
    """GAME lines -> [{key: type/ver, rules, name, min, max}] (min and max are None if absent). The name is
    the game's name as it is, with its spaces."""
    out = []
    for f in rows(lines, "GAME"):
        if len(f) >= 4:
            lo, hi = (int(f[4]), int(f[5])) if len(f) >= 6 and f[4].isdigit() and f[5].isdigit() else (None, None)
            out.append({"key": f[1], "rules": f[2], "name": f[3], "min": lo, "max": hi})
    return out


def parse_tables(lines):
    """TABLE lines -> list of dicts ("vis" is "public" or "private"). "clients": {seat: what its player plays
    with} from the CLIENT lines after a TABLE line (LIST clients), {} without them. "bots": the seats held by
    bots (bot=). The lines hold every column of TABLE, in the core's order."""
    out = []
    for f in (l.split(TAB) for l in lines):
        if f[0] == "CLIENT" and out:
            c = parse_client(TAB.join(f))
            if c:
                out[-1]["clients"][c[0]] = c[1]
        if f[0] == "TABLE" and len(f) >= 7:
            filled, _, seats = f[4].partition("/")
            seated = f[6].split(",")
            turn = next((int(x[5:]) for x in f[7:] if x.startswith("turn=") and x[5:].isdigit()), 0)
            vis = next((x[4:] for x in f[7:] if x.startswith("vis=")), "public")
            held = next((x[4:] for x in f[7:] if x.startswith("bot=")), "")
            out.append({"id": f[1], "key": f[2], "rules": f[3], "filled": int(filled),
                        "seats": int(seats), "status": f[5], "seated": seated,
                        "names": [n for n in seated if n != "-"],
                        "seat_of": {n: i for i, n in enumerate(seated) if n != "-"}, "turn": turn, "vis": vis,
                        "clients": {}, "bots": {int(x) for x in held.split(",") if x.isdigit()}})
    return out


def bot_waits(t):
    """Whether a parsed table is one of the bot's open tables (docs/bot.md, Open tables): an open public
    table where at least one player sits and every one of them is a bot."""
    return (t["status"] == "open" and t["vis"] == "public" and t["filled"] > 0
            and len(t.get("bots") or ()) == t["filled"])


def parse_invites(lines):
    """INVITATION lines (the reply to INVITATIONS) -> list of dicts; "seat" is -1 when no seat is held."""
    out = []
    for f in rows(lines, "INVITATION"):
        if len(f) >= 6:
            seat = next((int(x[5:]) for x in f[6:] if x.startswith("seat=") and x[5:].isdigit()), -1)
            out.append({"id": f[1], "key": f[2], "rules": f[3], "from": f[4], "status": f[5], "seat": seat})
    return out


def parse_players(lines):
    """PLAYER lines (the reply to WHO) -> [(name, is a bot)], in the core's order. The row that ends in hidden is
    the asker's own, while they appear offline (appear.offline). It is left out here, so a list that
    several players share never shows it. parse_hidden finds it."""
    return [(f[1], "bot" in f[2:]) for f in rows(lines, "PLAYER") if len(f) >= 2 and "hidden" not in f[2:]]


def parse_hidden(lines):
    """PLAYER lines -> the asker's own name when WHO listed them as hidden (they appear offline to everyone else),
    else None."""
    return next((f[1] for f in rows(lines, "PLAYER") if len(f) >= 2 and "hidden" in f[2:]), None)


def parse_idle(lines):
    """PLAYER lines -> {lower-case name: seconds without activity}."""
    out = {}
    for f in rows(lines, "PLAYER"):
        idle = next((x[5:] for x in f[2:] if x.startswith("idle=") and x[5:].isdigit()), "0")
        if len(f) >= 2:
            out[f[1].lower()] = int(idle)
    return out


# The words after PROFILE that name a field of a profile. Any other word after PROFILE is a privacy option.
PROFILE_FIELDS = ("NAME", "PREFERRED", "GAME", "PROGRAM", "MACHINE", "SCORE", "HIDDEN")


def parse_profile(lines):
    """PROFILE lines (the reply to PROFILE name) -> {"name", "pref", "games": [(type/ver, n)], "progs": [(text,
    n)], "machs": [(text, n)], "score", "hidden"}: score is parse_score's dict, or None when the server sent no
    score; hidden is True when the player chose to hide their statistics (PROFILE HIDDEN), which only they see
    in full. The privacy options of your own profile are in parse_privacy."""
    out = {"name": "", "pref": "", "games": [], "progs": [], "machs": [], "score": None, "hidden": False}
    for f in rows(lines, "PROFILE"):
        word = f[1] if len(f) > 1 else ""
        if word == "HIDDEN":
            out["hidden"] = True
        elif word == "NAME" and len(f) > 2:
            out["name"] = f[2]
        elif word == "PREFERRED" and len(f) > 2:
            out["pref"] = f[2]
        elif word == "GAME" and len(f) == 4 and f[3].isdigit():
            out["games"].append((f[2], int(f[3])))
        elif word in ("PROGRAM", "MACHINE") and len(f) == 4 and f[2].isdigit():
            out["progs" if word == "PROGRAM" else "machs"].append((f[3], int(f[2])))
        elif word == "SCORE":
            out["score"] = parse_score(f[2:])
    return out


SCORE_FIELDS = ("points", "wins", "draws", "losses", "resigns")


def parse_score(words):
    """points wins draws losses resigns [rank] -> {"points", "wins", "draws", "losses", "resigns", "rank"
    (None when unranked)}, or None. The rank is a number, or - for none."""
    if len(words) < 5 or not all(w.isdigit() for w in words[:5]):
        return None
    out = dict(zip(SCORE_FIELDS, (int(w) for w in words[:5])))
    out["rank"] = int(words[5]) if len(words) > 5 and words[5].isdigit() else None
    return out


def parse_top(lines):
    """RANK lines (the reply to TOP) -> [{"rank", "name", "points", "wins", "draws", "losses", "resigns"}]."""
    out = []
    for f in rows(lines, "RANK"):
        if len(f) == 8 and f[1].isdigit():
            row = parse_score(f[3:])
            if row:
                row.update(rank=int(f[1]), name=f[2])
                out.append(row)
    return out


def parse_client(text):
    """The line 'CLIENT seat text' (the event's own fields, or a line of a BOARD body or of LIST clients, joined
    by TAB) -> (seat, text), the text being what the seat's player plays with in words ("with GameMaster 1.0.0
    on a Macintosh Plus"); None for any other line, and for a CLIENT with nothing to say (a private table's, for
    someone who may not see it)."""
    p = text.split(TAB, 2)
    if len(p) == 3 and p[0] == "CLIENT" and p[1].isdigit() and p[2].strip():
        return int(p[1]), p[2].strip()
    return None


def parse_clients(lines):
    """The CLIENT lines of a BOARD body (flag C) -> {seat: text}."""
    return dict(c for c in (parse_client(l) for l in lines) if c)


def event_texts(lines):
    """The lines of EVENTS -> the text of each event the reader got, in order: its kind and fields, joined by
    TAB ("INVITE", "-", "bob"). The placeholders (EVENT table 3..9 -) and the body lines are left out."""
    out = []
    for f in rows(lines, "EVENT"):
        if len(f) >= 4 and f[3] != "-":
            out.append(TAB.join(f[3:]))
    return out


def newest_board(lines):
    """The lines of EVENTS -> the body of the newest BOARD that has one, the lines that follow its 'EVENT table
    seq BOARD n' line; None when there is none."""
    body = None
    i = 0
    while i < len(lines):
        f = lines[i].split(TAB)
        n = int(f[4]) if len(f) == 5 and f[0] == "EVENT" and f[3] == "BOARD" and f[4].isdigit() else None
        if n is not None:
            body = lines[i + 1:i + 1 + n]
            i += n
        i += 1
    return body


def parse_clock(body):
    """The body of a BOARD -> (the seat whose turn it is, the seconds left on its clock), or (-1, None) when no
    clock runs (the CLK line is not there)."""
    for f in rows(body, "CLK"):
        if len(f) >= 3 and f[1].isdigit() and f[2].isdigit():
            return int(f[1]), int(f[2])
    return -1, None


def pending_invites(events):
    """The events INVITE, UNINVITE and JOIN of a table, in order, each as its fields joined by TAB ("INVITE",
    seat or -, name, and for UNINVITE the reason after it) -> the names invited and not yet seated or
    withdrawn. event_texts makes the list from the lines of EVENTS."""
    out = []
    for text in events:
        p = text.split(TAB)
        if len(p) >= 3 and p[0] == "INVITE" and p[2] not in out:
            out.append(p[2])
        elif len(p) >= 3 and p[0] in ("UNINVITE", "JOIN") and p[2] in out:
            out.remove(p[2])
    return out
