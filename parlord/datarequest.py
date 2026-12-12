"""A player's data request (docs/accounts.md, Data requests).

One admin action gives the player everything the server holds about their account, by mail to the address on the
account. collect() reads it into one dict, which is also the JSON of the attachment, text() writes it as plain
text for the body of the mail, and the rest of this module chooses between the two and sends or saves it.

What it leaves out: the other players' email addresses and client addresses, which are theirs; the scrambled
password, the temporary password, session ids and the secrets of sign-in keys; the text of the reports about the
player, of which only the number is given, since giving it out would harm how the operator handles abuse; and
the chat lines that other players said, even in a report the player filed.
"""
import asyncio
import json
import time

from . import auth, core, evidence
from .core import NOTICE_PREF

BODY_MAX = 20000            # the most characters of plain text that go into the body of the mail
FILE_MAX = 8 * 1024 * 1024  # the most bytes of the attached file; a larger request is written to the private folder
SUBJECT = "ParlorNet: the data this server holds about your account"
NOT_INCLUDED = [
    "The other players' email addresses and client addresses, and what other players said at tables.",
    "Your password, as the server keeps it only scrambled, and the secrets of your sign-in keys.",
    "The text of reports about your account. The number of them is given, because sharing the text could "
    "harm how the operator handles abuse.",
    "The client addresses that other people asked for mail from, in the mail log.",
    "What the analytics extension keeps in a file of its own: network addresses of connections, sign-ins and "
    "web requests, and your name as the actor of events, for a few days.",
    "The notification subscriptions that the Play extension keeps in a file of its own.",
]


def utc(at):
    return evidence.utc(at)


def collect(srv, p, now=None):
    """Everything the server holds about the account p, as a dict of JSON-ready values."""
    now = now or time.time()
    st, key = srv.store, p.name.lower()
    points, wins, draws, losses, resigns, games = st.score(key)
    notify = lambda ns, k, v: v.split()[0] if k == NOTICE_PREF and v.split() else v        # noqa: E731
    options = []
    for option in srv.privacy_options():
        options.append({"option": option, "on": st.choice(key, option, srv.privacy_default(option))})
    tables = []
    for t in srv.tables.values():
        if t.seat_of(p.name) >= 0:
            tables.append({"table": t.id, "game": "%s/%d" % (t.type, t.ver), "status": t.status,
                           "seats": [s or "" for s in t.seats], "created": utc(t.created)})
    reports_filed = [{"id": r["id"], "time": utc(r["at"]), "player_reported": r["reported"], "table": r["table_id"],
                      "game": r["game"], "reason": r["reason"]} for r in st.reports_by(p.name)]
    reports_about = len(st.reports_about(p.name, 1000000))
    stats = {}
    for kind, value, n, last in st.stats_of(key):
        stats.setdefault({"game": "games_played", "prog": "programs", "mach": "machines"}.get(kind, kind), []).append(
            {"name": value, "count": n, "last": utc(last)})
    invites = []
    for tid, invited, inviter, seat, at in st.invites_involving(key):
        to_you = invited.lower() == key
        invites.append({"direction": "to you" if to_you else "from you", "table": tid,
                        "player": inviter if to_you else invited, "seat": seat if seat >= 0 else "any",
                        "time": utc(at)})
    data = {
        "about": {"server": srv.name, "account": p.name, "made": utc(now),
                  "note": "Times are UTC. This is everything the server holds about your account, apart from "
                          "what is listed under not_included."},
        "account": {"name": p.name, "email_address": p.email or "", "address_verified": bool(p.verified),
                    "created": utc(p.created), "last_used": utc(p.last_seen),
                    "agreed_to_the_terms": utc(p.agreed_at), "terms_text_hash": p.agreed_hash or ""},
        "profile_and_settings": {
            "preferred_machine": st.profile_machine(key),
            "kept_by_extensions": [{"extension": "native" if ns == core.NATIVE_NS else ns, "key": k,
                                    "value": notify(ns, k, v)} for ns, k, v in st.prefs_of(key)]},
        "privacy_options": options,
        "scores": {"points": points, "wins": wins, "draws": draws, "losses": losses, "resignations": resigns,
                   "games": games, "last_game": utc(st.score_last(key))},
        "statistics": stats,
        "game_results": [{"table": tid, "game": game, "result": why, "points": pts, "time": utc(at),
                          "counted_on_leaderboard": bool(counted)}
                         for tid, game, pts, why, at, counted in st.scored_of(key)],
        "tables_now": tables,
        "turns_kept": [{"table": r["table_id"], "game": r["gtype"], "time": utc(r["at"]), "seat": r["seat"],
                        "program": r["client"], "machine": r["machine"], "said": r["say"]} for r in st.turns_of(p.name)],
        "chat_lines_at_tables_now": [{"table": tid, "time": utc(at), "text": text} for tid, at, text in st.chat_by(p.name)],
        "players_met": [{"name": srv.players[o].name if o in srv.players else o, "when": utc(at)}
                        for o, at in st.met_of(key)],
        "ignore_list": [{"name": srv.players[o].name if o in srv.players else o, "since": utc(at)}
                        for o, at in st.ignores_of(key)],
        "reports_you_filed": reports_filed,
        "reports_about_you": {"count": reports_about,
                              "note": "The text of these reports is not included. Sharing it could harm how the "
                                      "operator handles abuse."},
        "invitations_waiting": invites,
        "mail_the_server_sent": [{"time": utc(at), "kind": kind} for at, kind, _source, _inviter in st.mail_log_of(key)],
        "connections": {
            "sessions": [{"extension": fe, "method": method, "created": utc(c), "last_used": utc(u)}
                         for fe, method, c, u in st.sessions_of(key)],
            "sign_in_keys": [{"number": n, "extension": fe, "label": label, "created": utc(c), "last_used": utc(u)}
                             for n, _h, fe, label, c, u in st.keys_of(key)],
            "client_addresses_you_signed_in_from_lately": [{"address": a, "last_sign_in": utc(at)}
                                                            for a, at in st.trusted_of(key)],
            "dial_in_minutes": [{"month": m, "class": c, "seconds": int(secs)} for m, c, secs in st.allowance_of(key)]},
        "not_included": NOT_INCLUDED,
    }
    return data


def label(k):
    return k.replace("_", " ").capitalize()


def line(item):
    """One list item as one line: the fields as "name value", the text of a chat line or a reason last."""
    last = [k for k in ("text", "reason", "said") if k in item]
    keys = [k for k in item if k not in last] + last
    return ", ".join("%s %s" % (k.replace("_", " "), item[k] if item[k] != "" else "-") for k in keys)


def lines_of(value):
    """The lines of a section's value: a dict as "Label: value" lines, a list as one line for each item."""
    out = []
    if isinstance(value, dict):
        for k, v in value.items():
            if isinstance(v, list) and v and isinstance(v[0], dict):
                out += ["%s:" % label(k)] + ["  " + line(i) for i in v]
            elif isinstance(v, list) and not v:
                out.append("%s: none." % label(k))
            elif isinstance(v, list):
                out.append("%s: %s" % (label(k), ", ".join(str(x) for x in v)))
            elif isinstance(v, dict):
                out += ["%s:" % label(k)] + ["  " + l for l in lines_of(v)]
            else:
                out.append("%s: %s" % (label(k), v if v not in ("", None) else "-"))
    elif isinstance(value, list):
        if not value:
            return ["None."]
        out += [line(i) if isinstance(i, dict) else str(i) for i in value]
    return out


def text(data):
    """The data as plain text, one titled section after another."""
    out = []
    for k, v in data.items():
        if k == "about":
            continue
        out += ["", label(k), ""] + ["  " + l for l in lines_of(v) or ["None."]]
    return "\n".join(out).strip("\n") + "\n"


def mail_text(srv, p, data):
    """(subject, body, attachment) of the mail: the data in the body as plain text when it is short enough
    (BODY_MAX characters), else a short body and one attached file, the data as JSON."""
    head = ("This is the data that the ParlorNet server %s holds about your account %s, as you asked the operator "
            "of the server. Times are UTC.\n\n" % (srv.name, p.name))
    foot = "\nIf you did not ask for this, contact the operator of the parlor.\n"
    body = text(data)
    if len(body) <= BODY_MAX:
        return SUBJECT, head + body + foot, None
    name = "parlornet-data-%s-%s.json" % (p.name.lower(), time.strftime("%Y-%m-%d", time.gmtime()))
    note = ("The data is long, so it is in the attached file %s. The file is plain text in JSON format, which "
            "any text editor opens.\n" % name)
    return SUBJECT, head + note + foot, (name, json.dumps(data, indent=2, ensure_ascii=False) + "\n")


def bcc_problem(addr):
    """Why an extra address cannot be used, or None."""
    if len(addr) > 120 or any(not " " < c <= "~" for c in addr) or not auth.EMAIL_RE.match(addr):
        return "that is not an email address"
    return None


def preview(srv, p, bcc=None):
    """What a data request for the account would do, without doing it: where the mail goes, the extra address,
    how the data goes (in the body or as an attached file) and how big it is."""
    data = collect(srv, p)
    subject, body, attach = mail_text(srv, p, data)
    return {"to": p.email or "", "verified": bool(p.verified), "bcc": bcc or "",
            "mode": "attachment" if attach else "body", "size": len((attach[1] if attach else body).encode("utf-8")),
            "reports_about": data["reports_about_you"]["count"]}


async def send(srv, p, bcc=None, source=""):
    """Mail the data to the address on the account, with a copy to bcc when given -> (None, how) when it went, else
    (why not, ""). The address is the one on the account and never one that the admin typed. The data is read on
    the event loop, and the mail goes out in a worker thread."""
    if not p.email or not p.verified:
        return "the account has no verified address", ""
    subject, body, attach = mail_text(srv, p, collect(srv, p))
    if attach and len(attach[1].encode("utf-8")) > FILE_MAX:
        return "the data is too large to mail; write it to the private folder instead", ""
    why = await asyncio.to_thread(srv.auth.mail.datarequest, p.name, p.email, subject, body, attach, bcc or None, source)
    return why, "attachment" if attach else "body"


def write(srv, p, now=None):
    """Write the data to a file in the private folder of the evidence exports (evidence.folder) -> {"folder",
    "file"}. evidence.ExportError says why not."""
    now = now or time.time()
    data = collect(srv, p, now)
    where, fname = evidence.write(srv, "data-%s" % p.name.lower(), data, now)
    return {"folder": where, "file": fname}
