"""The name of a deleted account in saved text (docs/accounts.md, Names in saved text).

While an account exists, its name is in every saved text. When the account is deleted, the name becomes
"unknown" in the seat lists, events, chat lines, invitations, mail log, the alerts' daily records, the
analytics events and the notices, so a player who takes the name later is not taken for the old one. The reports
keep the name. Everything runs in this process."""
import os
import sqlite3
import sys
import tempfile
import time
import unittest

from rig import ROOT, Rig
from test_events_model import split

sys.path.insert(0, ROOT)
from adapters import admin as A  # noqa: E402
from parlord import admin as PA  # noqa: E402
from parlord import analytics, events, wire  # noqa: E402
from parlord.store import Store  # noqa: E402


class Names(unittest.TestCase):
    """The text rules on their own."""

    def test_a_name_is_whole_only_between_characters_that_are_not_name_characters(self):
        t = events.unname_text
        self.assertEqual(t("hi bob, thanks bob. bob's move", "bob"), "hi unknown, thanks unknown. unknown's move")
        self.assertEqual(t("bobby and bob-2 and bob_x and abob and 2bob", "bob"), "bobby and bob-2 and bob_x and abob and 2bob")
        self.assertEqual(t("(bob)", "bob"), "(unknown)")
        self.assertEqual(t("bob", "bob"), "unknown")

    def test_the_case_is_the_one_the_name_was_stored_with(self):
        self.assertEqual(events.unname_text("Bob bob BOB", "bob"), "Bob unknown BOB")
        self.assertEqual(events.unname_text("Bob bob BOB", "Bob"), "unknown bob BOB")

    def test_a_name_with_special_characters_is_matched_as_written(self):
        self.assertEqual(events.unname_text("a-b and a_b and aXb", "a-b"), "unknown and a_b and aXb")
        self.assertEqual(events.unname_text("x.y", "x.y"), "unknown")       # a dot is a dot, not any character

    def test_events_change_only_in_the_field_that_holds_a_name(self):
        n = events.unname_event
        self.assertEqual(n("JOIN\t0\tbob", "bob"), "JOIN\t0\tunknown")
        self.assertEqual(n("JOIN\t0\tBOB", "bob"), "JOIN\t0\tunknown")          # one account, whatever the case
        self.assertEqual(n("INVITE\t1\tbob", "bob"), "INVITE\t1\tunknown")
        self.assertEqual(n("UNINVITE\t-\tbob\twithdrawn", "bob"), "UNINVITE\t-\tunknown\twithdrawn")
        self.assertEqual(n("CHAT\t1\tthanks bob", "bob"), "CHAT\t1\tthanks unknown")
        self.assertEqual(n("CHAT\t1\tbobby", "bob"), "CHAT\t1\tbobby")
        self.assertEqual(n("JOIN\t0\tbobby", "bob"), "JOIN\t0\tbobby")
        # a legacy name that is a number never changes a seat number or a kind
        self.assertEqual(n("CHAT\t1\t1 1 1", "1"), "CHAT\t1\tunknown unknown unknown")
        self.assertEqual(n("JOIN\t1\t1", "1"), "JOIN\t1\tunknown")
        self.assertEqual(n("LEAVE\t1", "1"), "LEAVE\t1")
        self.assertEqual(n("END\tresign\t1", "1"), "END\tresign\t1")
        self.assertEqual(n("CHAT", "bob"), "CHAT")


class Setup(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.db = os.path.join(self.dir.name, "parlord.db")
        self.r = await Rig(db=self.db).start()
        self.addAsyncCleanup(self.r.stop)
        self.srv = self.r.srv
        self.p = {n: await self.r.player(n) for n in ("ann", "bob", "cy", "dee")}

    def rows(self, sql, *args):
        return self.srv.store.db.execute(sql, args).fetchall()

    async def table(self, seats=("ann", "bob", "cy"), *opts):
        out = await self.p[seats[0]].req("NEW", "dotsandboxes", "standard", "players=%d" % max(2, len(seats)), *opts)
        tid = split(out[-1])[1]
        for n in seats:
            await self.p[n].ok("JOIN", tid)
        return tid

    async def say(self, who, tid, text):
        await self.p[who].ok("CHAT", tid, text)

    def chat(self, tid):
        return [text.split("\t", 2)[2] for _, text in self.srv.tables[tid].events if text.startswith("CHAT\t")]

    def stored_chat(self, tid):
        return [r[0].split("\t", 2)[2] for r in self.rows("SELECT text FROM events WHERE table_id=? AND text LIKE 'CHAT%' "
                                                         "ORDER BY seq", tid)]

    async def delete(self, name):
        return await self.srv.delete_player(self.srv.player(name))


class Tables(Setup):
    async def test_a_table_with_several_players_names_the_deleted_one_unknown(self):
        tid = await self.table()
        await self.say("ann", tid, "hi bob, good luck")
        await self.say("bob", tid, "thanks ann, I am bob")
        await self.say("cy", tid, "bobby is slow, bob. Bob and BOB stay")
        t = self.srv.tables[tid]
        self.assertEqual(t.seats, ["ann", "bob", "cy"])
        await self.delete("bob")
        self.assertEqual(t.status, "done")                                     # the game ended (abandoned)
        self.assertEqual(t.seats, ["ann", "unknown", "cy"])
        self.assertEqual(self.chat(tid), ["hi unknown, good luck", "thanks ann, I am unknown",
                                          "bobby is slow, unknown. Bob and BOB stay"])
        self.assertIn("JOIN\t1\tunknown", [text for _, text in t.events])
        self.assertNotIn("bob", [text for _, text in t.events if text.startswith("JOIN")])
        # the database has the same
        self.assertEqual(self.stored_chat(tid), self.chat(tid))
        (seats, owner), = self.rows("SELECT seats, owner FROM tables WHERE id=?", tid)
        self.assertEqual(seats, '["ann", "unknown", "cy"]')
        self.assertEqual(self.rows("SELECT text FROM events WHERE table_id=? AND text LIKE 'JOIN%' ORDER BY seq", tid),
                         [("JOIN\t0\tann",), ("JOIN\t1\tunknown",), ("JOIN\t2\tcy",)])
        self.assertEqual(self.rows("SELECT who FROM events WHERE table_id=? AND who != '' ORDER BY seq", tid),
                         [("ann",), ("unknown",), ("cy",)])
        # the other players' names are untouched, in memory and in the database
        for n in ("ann", "cy"):
            self.assertTrue(any(n in text for _, text in t.events))

    async def test_only_the_stored_name_matches_and_only_a_whole_name(self):
        tid = await self.table(seats=("ann", "cy"))
        for text in ("ann is here", "Ann is here", "annie", "ann-2", "ann_x", "hello ann", "ann's turn", "(ann)"):
            await self.say("cy", tid, text)
        await self.delete("ann")
        self.assertEqual(self.chat(tid), ["unknown is here", "Ann is here", "annie", "ann-2", "ann_x", "hello unknown",
                                          "unknown's turn", "(unknown)"])
        self.assertEqual(self.stored_chat(tid), self.chat(tid))

    async def test_a_name_in_another_players_chat_line_changes_in_a_table_the_player_never_sat_at(self):
        tid = await self.table(seats=("cy", "dee"))
        await self.say("cy", tid, "bob was rude to me")
        await self.delete("bob")
        self.assertEqual(self.chat(tid), ["unknown was rude to me"])
        self.assertEqual(self.stored_chat(tid), ["unknown was rude to me"])

    async def test_a_table_that_is_over_keeps_its_history_with_the_name_unknown(self):
        tid = await self.table(seats=("ann", "bob"))
        await self.p["ann"].ok("RESIGN", tid)
        t = self.srv.tables[tid]
        self.assertEqual(t.status, "done")
        await self.delete("ann")
        self.assertEqual(t.seats, ["unknown", "bob"])
        self.assertIn("unknown", [r[0] for r in self.rows("SELECT json_each.value FROM tables, json_each(tables.seats)")])
        self.assertNotIn("ann", self.rows("SELECT seats FROM tables")[0][0])

    async def test_a_player_who_takes_the_name_later_is_not_the_old_one(self):
        tid = await self.table(seats=("ann", "bob"))
        await self.say("bob", tid, "gg")
        await self.delete("bob")
        new = await self.r.player("bob")
        self.assertEqual(self.srv.tables[tid].seat_of("bob"), -1)
        out = await new.req("RESIGN", tid)
        self.assertEqual(out[-1].split("\t")[:2], ["ERROR", "NOTSEATED"])
        self.assertEqual(new.sess.player.name, "bob")

    async def test_the_name_unknown_cannot_be_taken(self):
        sess = type(self.p["ann"].sess)(type(self.p["ann"].sess.writer)())
        out = await self.srv.dispatch(sess, wire.join("SIGNIN", "unknown"))
        out = await self.srv.dispatch(sess, wire.join("REGISTER", "unknown")) if out[-1].startswith("ERROR\tNOPLAYER") else out
        self.assertTrue(out[-1].startswith("ERROR"), out)

    async def test_the_events_that_the_delete_makes_carry_no_name(self):
        tid = await self.table(seats=("ann", "bob"))
        await self.delete("bob")
        texts = [text for _, text in self.srv.tables[tid].events]
        self.assertEqual([t for t in texts if t.startswith("END")], ["END\tabandoned"])
        self.assertFalse(any("bob" in t for t in texts))
        self.assertFalse(any("bob" in r[0] for r in self.rows("SELECT text FROM events")))


class Invitations(Setup):
    async def test_invitations_made_by_or_to_the_account_lose_its_name(self):
        out = await self.p["bob"].req("NEW", "dotsandboxes", "standard", "vis=private")
        tid = split(out[-1])[1]
        await self.p["bob"].ok("JOIN", tid)
        await self.p["bob"].ok("INVITE", tid, "cy")
        await self.p["bob"].ok("INVITE", tid, "dee")
        self.assertIn("bob", [i["from"] for i in self.srv.tables[tid].invites.values()])
        await self.delete("bob")
        self.assertNotIn(tid, self.srv.tables)                              # a private table with nobody left goes
        self.assertEqual(self.rows("SELECT * FROM invites"), [])

    async def test_an_invitation_to_the_account_is_withdrawn_without_its_name(self):
        tid = await self.table(seats=("ann",))
        await self.p["ann"].ok("INVITE", tid, "bob")
        await self.delete("bob")
        t = self.srv.tables[tid]
        self.assertEqual(t.invites, {})
        self.assertEqual([text for _, text in t.events if text.startswith("UNINVITE")], ["UNINVITE\t-\tunknown\twithdrawn"])
        self.assertEqual(self.rows("SELECT * FROM invites"), [])
        self.assertFalse(any("bob" in r[0] for r in self.rows("SELECT text FROM events")))

    async def test_a_remaining_invitation_from_the_account_names_unknown(self):
        tid = await self.table(seats=("ann", "bob"))
        t = self.srv.tables[tid]
        inv = {"name": "dee", "from": "bob", "seat": -1, "at": time.time()}
        t.invites["dee"] = inv
        self.srv.store.save_invite(tid, "dee", inv)
        await self.delete("bob")                                           # the game ends; the invitation stays
        self.assertEqual(t.invites["dee"]["from"], "unknown")
        self.assertEqual(self.rows("SELECT inviter FROM invites WHERE table_id=?", tid), [("unknown",)])


class Records(Setup):
    async def test_the_mail_log_keeps_no_name_of_the_account(self):
        st = self.srv.store
        st.email_sent("bob@example.org", "bob", False, "signup")
        st.email_sent("cy@example.org", "cy", False, "invite", inviter="bob")
        st.email_sent("dee@example.org", "dee", False, "invite", inviter="ann")
        await self.delete("bob")
        self.assertEqual(self.rows("SELECT name, kind, inviter FROM email_log ORDER BY rowid"),
                         [("unknown", "signup", ""), ("cy", "invite", "unknown"), ("dee", "invite", "ann")])

    async def test_the_deleted_mail_is_logged_without_the_name(self):
        self.srv.player("bob").email = "bob@example.org"
        sent = []
        self.srv.auth.mailer.send = lambda to, subject, body: sent.append((to, subject, body)) or True
        await self.srv.delete_player(self.srv.player("bob"), notify=True)
        self.assertEqual(len(sent), 1)
        self.assertIn("The account bob on the ParlorNet server", sent[0][2])         # the mail names the account
        self.assertEqual(self.rows("SELECT name, kind FROM email_log"), [("unknown", "deleted")])

    async def test_the_alerts_daily_records_name_unknown(self):
        al = self.srv.alerts
        al.day["events"], al.day["held"], al.queue, al.last = [], [], [], {}
        al.signup("bob")
        al.signup("ann")
        al.seen(self.srv.player("bob"))
        al.day["events"].append([1.0, "signin.locked", "The player bob is locked for an hour. Bobby too."])
        al.day["events"].append([2.0, "abuse.report", "ann reported bob at table 1 (report 3)."])
        al.day["held"].append([3.0, "signin.locked", "The player bob is locked again."])
        al.queue.append((4.0, "signin.locked", "bob", "the player bob is locked", "The player bob is locked.", ["bob again"]))
        al.last["signin.locked bob"] = 5.0
        al.last["signin.locked ann"] = 6.0
        await self.delete("bob")
        self.assertEqual(al.day["signups"], ["ann", "unknown", "cy", "dee", "unknown", "ann"])     # the four signed up, then two more
        self.assertNotIn("bob", al.day["seen"])
        self.assertIn("unknown", al.day["seen"])
        self.assertEqual(al.day["events"][0][2], "The player unknown is locked for an hour. Bobby too.")
        self.assertEqual(al.day["events"][1][2], "ann reported bob at table 1 (report 3).")        # a report keeps it
        self.assertEqual(al.day["held"][0][2], "The player unknown is locked again.")
        self.assertEqual(al.queue, [(4.0, "signin.locked", "unknown", "the player unknown is locked",
                                     "The player unknown is locked.", ["unknown again"])])
        self.assertEqual(al.last, {"signin.locked unknown": 5.0, "signin.locked ann": 6.0})
        saved = self.srv.store.get("alerts:state")                          # what a restart would load
        for text in ("player bob", "locked bob", "bob again"):
            self.assertNotIn(text, saved)
        self.assertIn("ann reported bob", saved)                            # the report's line keeps it

    async def test_queued_analytics_events_and_the_extension_forget_the_name(self):
        hub = self.srv.analytics
        hub.report("turn.played", actor="bob", game="mancala")
        hub.report("turn.played", actor="ann", game="mancala")
        await self.delete("bob")
        self.assertEqual([e["actor"] for e in hub.queue if e["name"] == "turn.played"], ["unknown", "ann"])
        self.assertEqual(hub.take_forget(), ["bob"])
        self.assertEqual(hub.take_forget(), [])

    async def test_the_analytics_extension_is_told_by_analytics_get(self):
        ext = await self.r.player("zz", frontend=analytics.ANALYTICS_EXTENSION)
        await self.delete("bob")
        out = await ext.req("ANALYTICS", "GET", "10")
        self.assertIn("ANALYTICS\tFORGET\tbob", out)
        self.assertEqual(out[-1].split("\t")[0], "OK")
        out = await ext.req("ANALYTICS", "GET", "10")
        self.assertNotIn("ANALYTICS\tFORGET\tbob", out)

    async def test_the_built_in_provider_replaces_the_actor(self):
        from adapters.providers import BuiltIn, Event
        path = os.path.join(self.dir.name, "analytics.db")
        b = BuiltIn(path)
        now = time.time()
        for actor in ("bob", "Bob", "ann", None):
            b.handle(Event("turn.played", now, actor, None, {}))
        self.assertEqual(b.forget("bob"), 2)
        self.assertEqual(sorted((e.actor or "") for e in b.events()), ["", "ann", "unknown", "unknown"])
        b.close()

    async def test_the_notices_that_wait_lose_the_name(self):
        tid = await self.table(seats=("ann",))
        await self.p["bob"].ok("JOIN", tid)                                 # ann gets a join notice about bob
        self.assertTrue(any(n[4] == "bob" for n in self.srv.notices))
        await self.delete("bob")
        self.assertFalse(any(n[4] == "bob" or n[3] == "bob" for n in self.srv.notices))
        self.assertTrue(any(n[4] == "unknown" for n in self.srv.notices))


class Reports(Setup):
    async def test_the_reports_keep_the_name(self):
        tid = await self.table(seats=("ann", "bob"))
        await self.say("bob", tid, "you are all bob")
        await self.p["ann"].ok("REPORT", tid, "bob", "bob swore at me")
        before = (self.rows("SELECT reporter, reported, reason, evidence FROM reports"),
                  self.rows("SELECT table_id, seq, text, who FROM report_events ORDER BY seq"))
        self.assertIn("bob", before[0][0][3])
        await self.delete("bob")
        after = (self.rows("SELECT reporter, reported, reason, evidence FROM reports"),
                 self.rows("SELECT table_id, seq, text, who FROM report_events ORDER BY seq"))
        self.assertEqual(after, before)                                     # nothing of a report changes
        self.assertEqual(after[0][0][1:3], ("bob", "bob swore at me"))
        self.assertIn("JOIN\t1\tbob", [r[2] for r in after[1]])
        # while the table's own events changed
        self.assertIn("JOIN\t1\tunknown", [r[0] for r in self.rows("SELECT text FROM events WHERE table_id=?", tid)])

    async def test_a_report_the_deleted_account_made_keeps_its_name_too(self):
        tid = await self.table(seats=("ann", "bob"))
        await self.p["bob"].ok("REPORT", tid, "ann", "ann cheats")
        await self.delete("bob")
        self.assertEqual(self.rows("SELECT reporter, reported FROM reports"), [("bob", "ann")])

    async def test_the_count_of_reports_that_name_an_account(self):
        tid = await self.table(seats=("ann", "bob"))
        await self.p["ann"].ok("REPORT", tid, "bob", "one")
        await self.p["bob"].ok("REPORT", tid, "ann", "two")
        self.assertEqual(self.srv.store.reports_naming("bob"), 2)
        self.assertEqual(self.srv.store.reports_naming("cy"), 0)


class Menu(Setup):
    """The Accounts screen's Delete: the evidence first, and what it says about the reports."""

    def ui(self, answers):
        outer = self
        outer.asked, outer.questions, outer.shown, outer.answers = [], [], [], list(answers)
        adm = PA.Admin(self.srv)
        conn = PA.AdminConn()
        conn.state = "admin"

        class Core:
            async def req(self, op, **kw):
                outer.asked.append((op, kw))
                return await adm.dispatch(conn, dict(kw, op=op))

        class UI:
            backtitle = ""

            async def menu(self, title, text, items, sel=0):
                return "Delete"

            async def yesno(self, title, text, default_yes=False):
                outer.questions.append(text)
                return outer.answers.pop(0)

            async def msgbox(self, title, text, *a, **kw):
                outer.shown.append(text)
                return 0
        return A.Admin(UI(), Core()), adm, conn

    async def test_the_evidence_is_saved_first_and_the_screen_says_the_reports_keep_the_name(self):
        tid = await self.table(seats=("ann", "bob"))
        await self.say("bob", tid, "rude words")
        await self.p["ann"].ok("REPORT", tid, "bob", "he was rude")
        await self.p["cy"].ok("WATCH", tid)
        await self.p["cy"].ok("REPORT", tid, "bob", "again")
        menu, adm, conn = self.ui([True, True])                       # sure, and save the evidence first
        self.srv.settings["export.dir"] = os.path.join(self.dir.name, "exports")
        accounts = (await adm.dispatch(conn, {"op": "accounts", "q": "bob"}))["accounts"]
        self.assertEqual(accounts[0]["reports"], 2)
        await menu.account(accounts[0])
        self.assertEqual([op for op, _ in self.asked], ["get", "export", "delete"])
        self.assertEqual(self.questions[0],
                         "Delete the account bob? This cannot be undone, and the name becomes free. Saved tables, "
                         "events and chat lines show the name as unknown afterwards. 2 reports name bob and keep "
                         "the name for up to 90 days.")
        self.assertEqual(self.shown[-1], "bob is deleted. The name is unknown in saved tables, events and chat "
                                         "lines. 2 reports name bob and keep the name for up to 90 days.")
        self.assertIsNone(self.srv.player("bob"))
        # the copy was made before the name went: it still has the name, as the reports do
        folder = os.path.join(self.dir.name, "exports")
        (name,) = os.listdir(folder)
        with open(os.path.join(folder, name), encoding="utf-8") as f:
            text = f.read()
        self.assertIn("rude words", text)
        self.assertIn('"who": "bob"', text)
        self.assertEqual(self.rows("SELECT who FROM events WHERE text LIKE 'CHAT%'"), [("unknown",)])

    async def test_one_report_is_said_in_the_singular(self):
        self.assertEqual(A.reports_kept("bob", 1, "90"), "1 report names bob and keeps the name for up to 90 days.")
        self.assertEqual(A.reports_kept("bob", 3, "30"), "3 reports name bob and keep the name for up to 30 days.")
        self.assertEqual(A.reports_kept("bob", 0, "90"), "No report names bob.")

    async def test_the_delete_request_says_how_many_reports_keep_the_name(self):
        tid = await self.table(seats=("ann", "bob"))
        await self.p["ann"].ok("REPORT", tid, "bob", "one")
        adm = PA.Admin(self.srv)
        conn = PA.AdminConn()
        conn.state = "admin"
        r = await adm.dispatch(conn, {"op": "delete", "name": "bob"})
        self.assertEqual((r["ok"], r["reports_kept"], r["keep_days"]), (True, 1, 90))


class Transaction(unittest.TestCase):
    def test_a_failure_leaves_the_account_and_every_text_as_they_were(self):
        with tempfile.TemporaryDirectory() as d:
            st = Store(os.path.join(d, "x.db"))
            now = time.time()
            st.db.execute("INSERT INTO players (key, name, created, last_seen) VALUES ('bob', 'bob', ?, ?)", (now, now))
            st.db.execute("INSERT INTO events (table_id, seq, text, at, who) VALUES ('1', 1, 'CHAT\t0\thi bob', ?, 'bob')", (now,))
            st.db.execute("INSERT INTO scores (player, points) VALUES ('bob', 4)")

            def broken(tx, name):
                tx.execute("UPDATE events SET who='half'")          # a change made before the failure
                raise sqlite3.OperationalError("disk full")
            st.unname = broken
            with self.assertRaises(sqlite3.OperationalError):
                st.delete_player("bob")
            self.assertEqual(st.db.execute("SELECT key FROM players").fetchall(), [("bob",)])
            self.assertEqual(st.db.execute("SELECT points FROM scores").fetchall(), [(4,)])
            self.assertEqual(st.db.execute("SELECT text, who FROM events").fetchall(), [("CHAT\t0\thi bob", "bob")])
            del st.unname                                            # the store works again afterwards
            st.delete_player("bob")
            self.assertEqual(st.db.execute("SELECT key FROM players").fetchall(), [])
            self.assertEqual(st.db.execute("SELECT text, who FROM events").fetchall(), [("CHAT\t0\thi unknown", "unknown")])


class Pending(Setup):
    async def test_an_account_nobody_signed_into_does_no_text_work(self):
        calls = []
        real = self.srv.store.unname
        self.srv.store.unname = lambda tx, name: calls.append(name) or real(tx, name)
        p = self.srv.accounts.player("quiet", create=True)
        p.pending = time.time() - 1
        self.assertEqual(self.srv.accounts.expire(), ["quiet"])
        self.assertEqual(calls, [])
        await self.delete("ann")
        self.assertEqual(calls, ["ann"])


if __name__ == "__main__":
    unittest.main()
