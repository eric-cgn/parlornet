"""The evidence export (docs/accounts.md, Saving evidence).

One admin action copies a report, or every report about one player, together with the events and chat lines of
the table each report names and the connection records the server holds for the accounts involved, into a file
in a private folder on the server host. The operator runs it before a suspension or a deletion, which remove
some of what it holds.

The file is one JSON object. Its "manifest" says what it is, when it was made and what it leaves out. The
folder is the setting export.dir, or exports beside the database. It is made with mode 0700 and each file with
mode 0600, and no server extension serves it. The server never deletes an export.
"""
import json
import os
import time

EXPORT_KEY = "export.dir"
EVENTS_MOST = 5000          # the most events of one table that an export holds
TAB = "\t"
LEFT_OUT = ["passwords, temporary passwords, session ids and the secrets of sign-in keys",
            "email addresses",
            "the stored game states of the tables",
            "the analytics extension's own database, which keeps client addresses in a file of its own"]


class ExportError(Exception):
    """The export could not be made; the text says why."""


def data_dir(srv):
    """The folder of the server's database, or None for a database in memory."""
    path = srv.store.path
    return None if path == ":memory:" else os.path.dirname(os.path.abspath(path))


def folder(srv):
    """The private folder of the exports: the setting export.dir, else exports in the data folder."""
    chosen = (srv.settings.get(EXPORT_KEY) or "").strip()
    if chosen:
        if not os.path.isabs(chosen):
            raise ExportError("the setting %s is not a full path" % EXPORT_KEY)
        return os.path.normpath(chosen)
    base = data_dir(srv)
    if base is None:
        raise ExportError("this parlor has no data folder. Set %s." % EXPORT_KEY)
    return os.path.join(base, "exports")


def utc(at):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(at)) if at else ""


def event_records(srv, tid):
    """The events of a table as the server holds them, oldest first. A report keeps its own copy of a table's
    events, which outlives the table, so the copy is read first and the table's own events replace it."""
    merged = {}
    for copy in (True, False):
        for seq, text, at, who in srv.store.event_rows(tid, EVENTS_MOST, copy=copy):
            merged[seq] = (seq, text, at, who)
    return [merged[k] for k in sorted(merged)][-EVENTS_MOST:]


def table_record(srv, tid, game=""):
    """One table: what it is now, if it still exists, its events and its chat lines."""
    t = srv.tables.get(tid)
    rec = {"id": tid, "game": ("%s/%d" % (t.type, t.ver)) if t else game, "still_on_the_server": t is not None}
    if t is not None:
        rec.update({"status": t.status, "seats": list(t.seats), "owner": t.owner, "created": utc(t.created)})
    events, chat = [], []
    for seq, text, at, who in event_records(srv, tid):
        fields = text.split(TAB)
        events.append({"seq": seq, "time": utc(at), "who": who, "event": fields})
        if fields[0] == "CHAT":
            chat.append({"seq": seq, "time": utc(at), "who": who, "seat": fields[1] if len(fields) > 1 else "",
                         "text": fields[2] if len(fields) > 2 else ""})
    rec["events"], rec["chat"] = events, chat
    return rec


def report_record(r):
    return {"id": r["id"], "time": utc(r["at"]), "reporter": r["reporter"], "client_address": r["source"],
            "reported": r["reported"], "table": r["table_id"], "game": r["game"], "reason": r["reason"],
            "status": r["status"], "marked_as_possibly_illegal": bool(r.get("illegal")),
            "chat_kept_with_the_report": [l for l in r["evidence"].split("\n") if l]}


def account_record(srv, name):
    """What the server holds about the connections of one account, by its name, whether or not the account
    still exists."""
    key = name.lower()
    p = srv.players.get(key)
    rec = {"name": p.name if p else name, "account_exists": p is not None}
    if p is not None:
        rec.update({"created": utc(p.created), "last_seen": utc(p.last_seen), "suspended": bool(p.suspended),
                    "muted": bool(p.muted), "has_an_address": bool(p.email), "address_verified": bool(p.verified),
                    "agreed_to_the_terms": utc(p.agreed_at)})
    st = srv.store
    rec["sessions"] = [{"extension": fe, "method": method, "created": utc(c), "last_used": utc(u)}
                       for fe, method, c, u in st.sessions_of(key)]
    rec["sign_in_keys"] = [{"number": n, "extension": fe, "label": label, "created": utc(c), "last_used": utc(u)}
                           for n, _h, fe, label, c, u in st.keys_of(key)]
    rec["recent_client_addresses"] = [{"address": a, "last_sign_in": utc(at)} for a, at in st.trusted_of(key)]
    rec["mail_log"] = [{"time": utc(at), "kind": kind, "asked_from": source, "inviter": inviter}
                       for at, kind, source, inviter in st.mail_log_of(key)]
    rec["call_time"] = [{"month": month, "class": cls, "seconds": int(secs)} for month, cls, secs in st.allowance_of(key)]
    return rec


def build(srv, report=None, name=None, now=None):
    """The bundle (a dict) for one report (its number), or for every report about one account (its name) and
    the tables where the account sits now. Raises ExportError when there is no such report or account."""
    now = now or time.time()
    st = srv.store
    if report is not None:
        r = st.report(report)
        if r is None:
            raise ExportError("there is no such report")
        reports, label, about = [r], "report-%d" % r["id"], "report %d" % r["id"]
        names = [r["reporter"], r["reported"]]
        tables = [(r["table_id"], r["game"])] if r["table_id"] else []
    else:
        p = srv.player(name or "")
        reports = st.reports_about(name or "")
        if p is None and not reports:
            raise ExportError("there is no such player")
        shown = p.name if p else name
        label, about = "account-%s" % shown.lower(), "the account %s" % shown
        names = [shown] + [r["reporter"] for r in reports]
        tables = [(r["table_id"], r["game"]) for r in reports if r["table_id"]]
        if p is not None:
            tables += [(t.id, "%s/%d" % (t.type, t.ver)) for t in srv.tables.values() if t.seat_of(p.name) >= 0]
    seen, table_list = set(), []
    for tid, game in tables:
        if tid not in seen:
            seen.add(tid)
            table_list.append((tid, game))
    seen, who = set(), []
    for n in names:
        if n and n.lower() not in seen:
            seen.add(n.lower())
            who.append(n)
    bundle = {"reports": [report_record(r) for r in reports],
              "tables": [table_record(srv, tid, game) for tid, game in table_list],
              "accounts": [account_record(srv, n) for n in who]}
    bundle["manifest"] = {
        "made": utc(now), "server": srv.name, "about": about,
        "contents": {"reports": len(bundle["reports"]), "tables": len(bundle["tables"]),
                     "chat_lines": sum(len(t["chat"]) for t in bundle["tables"]),
                     "accounts": len(bundle["accounts"])},
        "left_out": LEFT_OUT,
        "note": "Times are UTC. A report keeps the last chat lines of its table and a copy of the table's events, "
                "so these are here even after the table is gone."}
    return label, {"manifest": bundle.pop("manifest"), **bundle}


def write(srv, label, bundle, now=None):
    """Write the bundle to a new file in the private folder, named with the date and the label. The folder gets
    mode 0700 and the file mode 0600. Returns (the folder, the file's name)."""
    now = now or time.time()
    where = folder(srv)
    try:
        os.makedirs(where, mode=0o700, exist_ok=True)
        os.chmod(where, 0o700)
        stem = "%s-%s" % (time.strftime("%Y-%m-%d", time.gmtime(now)), label)
        for n in range(1, 1000):
            fname = "%s%s.json" % (stem, "" if n == 1 else "-%d" % n)
            try:
                fd = os.open(os.path.join(where, fname), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            except FileExistsError:
                continue
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(bundle, f, indent=2, ensure_ascii=False)
                f.write("\n")
            return where, fname
    except OSError as e:
        raise ExportError("the folder %s cannot be written: %s" % (where, e.strerror or type(e).__name__))
    raise ExportError("the folder %s holds too many exports of one day for %s" % (where, label))


def export(srv, report=None, name=None, now=None):
    """Make the export of one report or one account -> {"folder", "file", "counts"}. ExportError says why not."""
    now = now or time.time()
    label, bundle = build(srv, report, name, now)
    where, fname = write(srv, label, bundle, now)
    return {"folder": where, "file": fname, "counts": bundle["manifest"]["contents"]}
