"""Player safety (docs/chat-commands.md, docs/accounts.md Handling reports, docs/protocol.md Reports and
Ignoring): /report and REPORT, /ignore and IGNORE, muting, the report mail and its caps, the admin menus' Reports
screen, and the report form. Everything runs in one process, with the mail going to a recorder.

    python3 -m unittest discover -s tests -p "test_safety.py"
"""
import asyncio
import os
import sys
import tempfile
import time
import unittest
from unittest import mock

from rig import ROOT, Writer
from test_join_clients import RigCase, tab
from test_core import make_keys

sys.path.insert(0, ROOT)
from parlord import admin as PA, alerts as AL, auth  # noqa: E402
from parlord.core import Limits, Session  # noqa: E402
from speed import pending  # noqa: E402


def inf(reply):
    return [l[5:] for l in reply if l.startswith("INFO\t")]


class Base(RigCase):
    async def asyncSetUp(self):
        self.saved = (Limits.ignore_decline_secs,)
        Limits.ignore_decline_secs = (0, 0)
        self.rigs = []
        self.rig = await self.start()
        self.srv = self.rig.srv
        self.srv.settings["email.transport"] = "log"
        self.mail = []

        def send(mailer, to, subject, body):
            self.mail.append((to, subject, body))
            mailer.error, mailer.permanent = "", False
            return True
        patch = mock.patch.object(auth.Mailer, "send", autospec=True, side_effect=send)
        patch.start()
        self.addCleanup(patch.stop)

    async def asyncTearDown(self):
        Limits.ignore_decline_secs, = self.saved
        await super().asyncTearDown()

    async def says(self, p, line):
        """COMMAND, in the lobby or at the table the line starts with -> the INFO lines as one text."""
        head, _, rest = line.partition(" ")
        out = await p.req("COMMAND", *([head, rest] if head.isdigit() else [line]))
        self.assertEqual(out[-1], "OK", out)
        return " ".join(inf(out))

    async def events(self, p, tid, n=0):
        """The events p gets of a table after n, as [seq, kind and fields joined by TAB] (placeholders left out)."""
        out = await p.ok("EVENTS", tid, str(n))
        return [[l.split("\t")[2], "\t".join(l.split("\t")[3:])] for l in out
                if l.startswith("EVENT\t") and l.split("\t")[3] not in ("-", "RULES", "BOARD")]

    async def game(self, a, b):
        tid = await self.table(a, "reversi", "standard")
        self.assertEqual(await a.req("JOIN", tid, "0"), ["OK\t0"])
        self.assertEqual(await b.req("JOIN", tid, "1"), ["OK\t1"])
        return tid

    def reports(self):
        return self.srv.store.reports(100)


class Reports(Base):
    async def test_a_report_with_a_name_names_the_player_and_keeps_the_chat(self):
        ann, bob = await self.player("ann"), await self.player("bob")
        tid = await self.game(ann, bob)
        await bob.ok("CHAT", tid, "you are slow")
        await ann.ok("CHAT", tid, "stop that")
        self.assertEqual(await ann.req("REPORT", tid, "Bob", "he was rude"), ["OK"])
        (r,) = self.reports()
        self.assertEqual((r["reporter"], r["reported"], r["table_id"], r["game"], r["reason"], r["status"]),
                         ("ann", "bob", tid, "reversi/1", "he was rude", "new"))
        self.assertAlmostEqual(r["at"], time.time(), delta=5)
        lines = r["evidence"].split("\n")
        self.assertEqual(len(lines), 2)
        self.assertTrue(lines[0].endswith(" bob: you are slow"), lines)
        self.assertTrue(lines[1].endswith(" ann: stop that"), lines)

    async def test_the_fourth_field_marks_a_report_as_possibly_illegal(self):
        ann, bob = await self.player("ann"), await self.player("bob")
        tid = await self.game(ann, bob)
        self.assertEqual(await ann.req("REPORT", tid, "bob", "worse", "illegal"), ["OK"])
        self.assertEqual(await ann.req("REPORT", "-", "", "", "illegal"), ["OK"])
        self.assertEqual(await ann.req("REPORT", tid, "bob", "plain", ""), ["OK"])
        self.assertEqual(await ann.req("REPORT", tid, "bob", "plainer"), ["OK"])
        marks = {r["reason"]: r["illegal"] for r in self.reports()}
        self.assertEqual(marks, {"worse": 1, "": 1, "plain": 0, "plainer": 0})
        self.assertEqual((await ann.req("REPORT", tid, "bob", "x", "maybe"))[0][:12], "ERROR\tSYNTAX")
        self.assertEqual(len(self.reports()), 4)

    async def test_a_visitors_report_can_carry_the_mark_and_the_text_lines_keep_their_place(self):
        sess = Session(Writer(), frontend="web", fingerprint="f")
        sess.source = "203.0.113.9"
        self.assertEqual(await self.srv.dispatch(sess, "REPORTTEXT\tfirst line"), ["OK"])
        self.assertEqual(await self.srv.dispatch(sess, "REPORT\t-\t\t\tillegal"), ["OK"])
        (r,) = self.reports()
        self.assertEqual((r["reason"], r["illegal"], r["source"]), ("first line", 1, "203.0.113.9"))

    async def test_the_slash_command_sends_a_report_at_the_table(self):
        ann, bob = await self.player("ann"), await self.player("bob")
        tid = await self.game(ann, bob)
        await bob.ok("CHAT", tid, "you are slow")
        self.assertEqual(await self.says(ann, "/report Bob he was rude"), "Your report was sent.")
        (r,) = self.reports()
        self.assertEqual((r["reporter"], r["reported"], r["table_id"], r["reason"]), ("ann", "bob", tid, "he was rude"))

    async def test_a_name_that_matches_no_player_is_part_of_the_reason(self):
        ann, bob = await self.player("ann"), await self.player("bob")
        await self.game(ann, bob)
        await self.says(ann, "/report nobody here swore a lot")
        await self.says(ann, "/report bob, you know")        # a comma after the name is fine
        first, second = reversed(self.reports())
        self.assertEqual((first["reported"], first["reason"]), ("", "nobody here swore a lot"))
        self.assertEqual((second["reported"], second["reason"]), ("bob", "you know"))

    async def test_a_report_with_no_text_is_accepted(self):
        ann, bob = await self.player("ann"), await self.player("bob")
        await self.game(ann, bob)
        self.assertEqual(await ann.req("REPORT", "-"), ["OK"])
        self.assertEqual(await ann.req("REPORT", "-", "bob"), ["OK"])
        a, b = reversed(self.reports())
        self.assertEqual((a["reported"], a["reason"]), ("", ""))
        self.assertEqual((b["reported"], b["reason"]), ("bob", ""))

    async def test_your_own_name_is_no_name_to_report(self):
        ann, bob = await self.player("ann"), await self.player("bob")
        await self.game(ann, bob)
        await ann.ok("REPORT", "-", "ann", "was tired")
        self.assertEqual(self.reports()[0]["reported"], "")

    async def test_away_from_a_table_it_uses_the_most_recent_table(self):
        ann, bob = await self.player("ann"), await self.player("bob")
        old = await self.game(ann, bob)
        await bob.ok("CHAT", old, "hello")
        new = await self.table(ann, "reversi", "standard")
        await ann.ok("JOIN", new, "0")
        await ann.ok("CHAT", new, "waiting")
        self.srv.tables[old].touched -= 100         # the open table is the busier one
        await ann.ok("REPORT", "-", "bob", "rude")  # sent from the lobby
        self.assertEqual(self.reports()[0]["table_id"], new)
        await ann.ok("LEAVE", new)                  # the open table is gone: back to the game
        await ann.ok("REPORT", "-", "bob", "again")
        r = self.reports()[0]
        self.assertEqual((r["table_id"], r["game"]), (old, "reversi/1"))
        self.assertIn("bob: hello", r["evidence"])
        carl = await self.player("carl")            # nobody has sat anywhere: no table, no chat
        await carl.ok("REPORT", "-", "ann", "spam")
        r = self.reports()[0]
        self.assertEqual((r["reporter"], r["table_id"], r["game"], r["evidence"]), ("carl", "", "", ""))

    async def test_only_the_last_thirty_chat_lines_are_kept(self):
        ann, bob = await self.player("ann"), await self.player("bob")
        tid = await self.game(ann, bob)
        for i in range(45):
            await (ann if i % 2 else bob).ok("CHAT", tid, "line %d" % i)
        await ann.ok("REPORT", "-")
        lines = self.reports()[0]["evidence"].split("\n")
        self.assertEqual(len(lines), 30)
        self.assertTrue(lines[0].endswith("line 15") and lines[-1].endswith("line 44"))

    async def test_a_report_is_invisible_to_everyone_else(self):
        ann, bob, cy = await self.player("ann"), await self.player("bob"), await self.player("cy")
        tid = await self.game(ann, bob)
        await cy.ok("WATCH", tid)
        before = {n: (await self.events(s, tid), await self.board(s, tid, "MC"), self.srv.tables[tid].seq)
                  for n, s in (("bob", bob), ("cy", cy))}
        seq = self.srv.tables[tid].seq
        feed = await cy.req("FEED")
        notices = list(self.srv.notices)
        reply = await ann.req("REPORT", tid, "bob", "swearing")
        self.assertEqual(reply, ["OK"])
        self.assertEqual(self.srv.tables[tid].seq, seq)                 # no table event
        for n, s in (("bob", bob), ("cy", cy)):
            self.assertEqual(await self.events(s, tid), before[n][0])
            self.assertEqual(await self.board(s, tid, "MC"), before[n][1])
        self.assertEqual(await cy.req("FEED"), feed)                     # no turn log entry
        self.assertEqual(self.srv.notices, notices)                      # no notice
        self.assertEqual([l for l in await bob.ok("INVITATIONS") if l.startswith("INVITATION")], [])
        self.assertFalse(any("report" in str(t.events).lower() for t in self.srv.tables.values()))

    async def test_each_player_may_send_ten_an_hour(self):
        ann, bob = await self.player("ann"), await self.player("bob")
        await self.game(ann, bob)
        for _ in range(10):
            self.assertEqual(await ann.req("REPORT", "-", "", "spam"), ["OK"])
        self.assertEqual(await ann.req("REPORT", "-", "", "spam"),
                         [tab("ERROR", "LIMIT", "you sent 10 reports in the last hour. Try again later.")])
        self.assertEqual(len(self.reports()), 10)
        self.assertEqual(await bob.req("REPORT", "-"), ["OK"])                          # per player
        for r in self.reports():
            self.srv.store.db.execute("UPDATE reports SET at=? WHERE id=?", (time.time() - 7200, r["id"]))
        self.assertEqual(await ann.req("REPORT", "-", "", "ok now"), ["OK"])

    async def test_the_slash_command_says_why_a_report_was_not_sent(self):
        ann = await self.player("ann")
        for _ in range(10):
            await ann.ok("REPORT", "-", "", "spam")
        said = await self.says(ann, "/report spam")
        self.assertEqual(said, "Your report was not sent. You sent 10 reports in the last hour. Try again later.")

    async def test_a_long_reason_goes_in_more_lines(self):
        ann, bob = await self.player("ann"), await self.player("bob")
        await self.game(ann, bob)
        text = " ".join("word%d" % i for i in range(40))
        for i in range(0, 200, 60):
            self.assertEqual(await ann.req("REPORTTEXT", text[i:i + 60]), ["OK"])
        self.assertEqual(await ann.req("REPORT", "-", "bob", text[:50]), ["OK"])
        r = self.reports()[0]
        self.assertTrue(r["reason"].startswith(text[:50]) and text[:60].split()[0] in r["reason"])
        self.assertGreater(len(r["reason"]), 200)
        self.assertEqual((await ann.req("REPORT"))[0][:12], "ERROR\tSYNTAX")
        carl = await self.player("carl")
        self.assertEqual(await carl.req("REPORT", "99", "", "x"), [tab("ERROR", "NOTABLE", "there is no such table")])

    async def test_a_player_who_is_not_signed_in_cannot_report(self):
        out = await self.anonymous().req("REPORT", "-", "", "hello")
        self.assertTrue(out[0].startswith("ERROR\tNOHELO"), out)

    async def test_reports_past_keep_days_are_swept(self):
        ann = await self.player("ann")
        await ann.ok("REPORT", "-", "", "one")
        self.srv.store.db.execute("UPDATE reports SET at=?", (time.time() - 100 * 86400,))
        await ann.ok("REPORT", "-", "", "two")
        await self.srv.sweep()
        self.assertEqual([r["reason"] for r in self.reports()], ["two"])
        self.srv.set_setting("reports.keep_days", "1")
        self.srv.reports_swept = 0.0
        self.srv.store.db.execute("UPDATE reports SET at=?", (time.time() - 2 * 86400,))
        await self.srv.sweep()
        self.assertEqual(self.reports(), [])
        self.assertEqual(self.srv.limit("reports.keep_days"), 1)
        self.srv.set_setting("reports.keep_days", None)
        self.assertEqual(self.srv.limit("reports.keep_days"), 90)


class ReportMail(Base):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.clock = [time.time()]
        self.al = self.srv.alerts
        self.al.clock = lambda: self.clock[0]
        self.srv.settings["alerts.to"] = "ops@example.org"
        self.ann, self.bob = await self.player("ann"), await self.player("bob")
        self.tid = await self.game(self.ann, self.bob)

    async def flush(self):
        await self.al.sweep()
        if self.al.task is not None:
            await self.al.task
            self.al.task = None

    def report_mail(self):
        return [m for m in self.mail if m[1].startswith("[ParlorNet report]")]

    async def test_each_report_is_mailed_at_once_with_the_evidence(self):
        await self.bob.ok("CHAT", self.tid, "you play badly")
        await self.ann.ok("REPORT", self.tid, "bob", "he swore at me")
        await self.flush()
        (to, subject, body), = self.report_mail()
        self.assertEqual(to, "ops@example.org")
        self.assertEqual(subject, "[ParlorNet report] from ann about bob at table %s (Reversi)" % self.tid)
        self.assertIn("ann reported bob at table %s (Reversi)" % self.tid, body)
        self.assertIn("Reason: he swore at me", body)
        self.assertIn("bob: you play badly", body)
        self.assertIn("choose Reports, then report %d" % self.reports()[0]["id"], body)
        self.assertIn("mute or suspend bob", body)
        self.assertIn("was not told", body)

    async def test_a_report_marked_as_possibly_illegal_says_so_in_its_mail(self):
        await self.ann.ok("REPORT", self.tid, "bob", "he sells fakes", "illegal")
        await self.ann.ok("REPORT", self.tid, "bob", "he swore")
        await self.flush()
        marked, plain = sorted(self.report_mail(), key=lambda m: "illegal" not in m[1])
        self.assertTrue(marked[1].endswith("(Reversi) (may be illegal)"), marked[1])
        self.assertIn("The reporter marked this report as something that may be illegal.", marked[2])
        self.assertNotIn("illegal", plain[1])
        self.assertNotIn("illegal", plain[2])

    async def test_there_is_no_hold_of_an_hour_and_each_report_has_its_own_mail(self):
        for text in ("one", "two", "three"):
            await self.ann.ok("REPORT", self.tid, "bob", text)
        await self.flush()
        self.assertEqual(len(self.report_mail()), 3)
        await self.ann.ok("REPORT", self.tid, "bob", "four")      # the same problem, a moment later
        await self.flush()
        self.assertEqual(len(self.report_mail()), 4)

    async def test_reports_have_a_cap_of_their_own(self):
        self.srv.settings["alerts.max_reports_per_day"] = "2"
        self.srv.settings["alerts.max_per_day"] = "1"      # the other alerts' cap is of no concern to reports
        for text in ("one", "two", "three"):
            await self.ann.ok("REPORT", self.tid, "bob", text)
        await self.flush()
        self.assertEqual(len(self.report_mail()), 2)
        self.assertEqual(self.al.reports_sent_today(), 2)
        self.assertEqual(self.al.sent_today(), 0)
        self.assertEqual(len(self.reports()), 3)           # the third is kept, and the summary lists it
        self.assertTrue(any("three" not in s and "reported bob" in s for _, _, s in self.al.day["held"]))
        self.assertEqual(self.al.report_cap(), 2)
        self.srv.settings["alerts.max_reports_per_day"] = ""
        self.assertEqual(self.al.report_cap(), 50)
        self.assertEqual(self.al.status()["max_reports_per_day"], 50)

    async def test_the_other_alerts_are_not_counted_against_the_report_cap(self):
        self.srv.settings["alerts.max_reports_per_day"] = "1"
        self.al.event("signin.wrong", "Wrong passwords came.", key="x")
        await self.flush()
        await self.ann.ok("REPORT", self.tid, "bob", "one")
        await self.flush()
        self.assertEqual(len(self.report_mail()), 1)
        self.assertEqual(len(self.alert_other()), 1)

    def alert_other(self):
        return [m for m in self.mail if not m[1].startswith("[ParlorNet report]")]

    async def test_the_event_can_be_moved_or_left_out(self):
        self.srv.settings["alerts.now"] = "none"
        self.srv.settings["alerts.daily"] = "abuse.report"
        await self.ann.ok("REPORT", self.tid, "bob", "one")
        await self.flush()
        self.assertEqual(self.report_mail(), [])
        self.assertEqual(self.al.day["events"][-1][1], "abuse.report")
        self.srv.settings["alerts.daily"] = "none"
        await self.ann.ok("REPORT", self.tid, "bob", "two")
        await self.flush()
        self.assertEqual(len([e for e in self.al.day["events"] if e[1] == "abuse.report"]), 1)

    async def test_the_setting_is_checked(self):
        self.assertEqual(AL.check_report_cap("30"), "30")
        self.assertEqual(AL.check_report_cap(""), "")
        for bad in ("0", "1001", "x"):
            with self.assertRaises(ValueError):
                AL.check_report_cap(bad)

    async def test_the_subject_starts_with_a_tag_a_mail_filter_can_use(self):
        await self.ann.ok("REPORT", self.tid, "bob", "one")
        await self.flush()
        (_, subject, _), = self.report_mail()
        self.assertTrue(subject.startswith("[ParlorNet report] "), subject)
        self.assertEqual(AL.REPORT_TAG, "[ParlorNet report]")

    async def test_the_daily_summary_has_an_open_reports_section_only_when_there_are_some(self):
        self.assertEqual(AL.open_reports_section(self.al, self.al.day, self.clock[0]), [])
        self.assertNotIn("Open reports", self.al.summary(self.clock[0])[1])
        for text in ("one", "two"):
            await self.ann.ok("REPORT", self.tid, "bob", text)
        first = self.reports()[-1]["id"]
        self.srv.store.db.execute("UPDATE reports SET at=? WHERE id=?", (time.time() - 3 * 86400, first))
        self.assertEqual(AL.open_reports_section(self.al, self.al.day, time.time()),
                         ["2 reports are still open in the admin menus' Reports screen. The oldest came in "
                          "72 hours ago."])
        self.assertIn(("Open reports", AL.open_reports_section), AL.SECTIONS)
        body = self.al.summary(self.clock[0])[1]
        self.assertIn("Open reports\n\n2 reports are still open", body)
        self.srv.store.set_report_status(first, "dismissed")
        self.assertTrue(AL.open_reports_section(self.al, self.al.day, time.time())[0].startswith("1 report is "))
        self.srv.store.set_report_status(self.reports()[0]["id"], "acted")
        self.assertEqual(AL.open_reports_section(self.al, self.al.day, time.time()), [])

    async def test_a_report_with_no_table_and_no_name_has_a_mail_that_says_so(self):
        carl = await self.player("carl")
        await carl.ok("REPORT", "-", "", "the lobby is noisy")
        await self.flush()
        (_, subject, body), = self.report_mail()
        self.assertEqual(subject, "[ParlorNet report] from carl about no one by name away from any table")
        self.assertIn("No table was known, so no chat was kept.", body)


class Ignoring(Base):
    def chat(self, events):
        return [e[1] for e in events if e[1].startswith("CHAT")]

    async def test_chat_from_an_ignored_player_is_a_placeholder_for_the_one_who_ignores(self):
        ann, bob, cy = await self.player("ann"), await self.player("bob"), await self.player("cy")
        tid = await self.game(ann, bob)
        await cy.ok("WATCH", tid)
        self.assertEqual(await ann.req("IGNORE", "ADD", "Bob"), ["OK\tbob"])
        seq = self.srv.tables[tid].seq
        await bob.ok("CHAT", tid, "hello")
        await cy.ok("CHAT", tid, "hi from cy")
        await bob.ok("CHAT", tid, "again")
        await ann.ok("CHAT", tid, "my own")
        self.assertEqual(self.chat(await self.events(ann, tid)), [tab("CHAT", "-", "hi from cy"), tab("CHAT", 0, "my own")])
        theirs = self.chat(await self.events(cy, tid))
        self.assertEqual(theirs, [tab("CHAT", 1, "hello"), tab("CHAT", "-", "hi from cy"), tab("CHAT", 1, "again"),
                                  tab("CHAT", 0, "my own")])
        self.assertEqual(self.chat(await self.events(bob, tid)), theirs)        # bob sees all of it, as before
        # in the reply the ignored lines are placeholders, each in its own place, and no number is skipped
        self.assertEqual(await ann.ok("EVENTS", tid, str(seq)),
                         [tab("EVENT", tid, seq + 1, "-"), tab("EVENT", tid, seq + 2, "CHAT", "-", "hi from cy"),
                          tab("EVENT", tid, seq + 3, "-"), tab("EVENT", tid, seq + 4, "CHAT", 0, "my own")])

    async def test_event_numbers_stay_so_a_polling_client_misses_nothing(self):
        ann, bob = await self.player("ann"), await self.player("bob")
        tid = await self.game(ann, bob)
        await ann.ok("IGNORE", "ADD", "bob")
        seq = self.srv.tables[tid].seq
        await bob.ok("CHAT", tid, "one")
        await bob.ok("CHAT", tid, "two")
        out = await ann.req("EVENTS", tid, str(seq))
        self.assertEqual(out, [tab("EVENT", tid, "%d..%d" % (seq + 1, seq + 2), "-"), tab("OK", seq + 2)])
        await ann.ok("CHAT", tid, "mine")
        out = await ann.req("EVENTS", tid, str(seq))       # a client that kept an older number
        self.assertEqual(out, [tab("EVENT", tid, "%d..%d" % (seq + 1, seq + 2), "-"),
                               tab("EVENT", tid, seq + 3, "CHAT", 0, "mine"), tab("OK", seq + 3)])
        out = await ann.req("EVENTS", tid, str(seq + 3))
        self.assertEqual(out, [tab("OK", seq + 3)])
        await ann.ok("IGNORE", "DELETE", "bob")            # not ignored any more: the lines show again
        out = await ann.req("EVENTS", tid, str(seq))
        self.assertEqual([l.split("\t", 3)[3] for l in out[:-1]],
                         [tab("CHAT", 1, "one"), tab("CHAT", 1, "two"), tab("CHAT", 0, "mine")])

    async def test_a_waiting_read_keeps_waiting_through_lines_it_leaves_out(self):
        ann, bob, cy = await self.player("ann"), await self.player("bob"), await self.player("cy")
        tid = await self.game(ann, bob)
        await cy.ok("WATCH", tid)
        await cy.ok("IGNORE", "ADD", "bob")
        seq = self.srv.tables[tid].seq
        wait = asyncio.ensure_future(cy.req("EVENTS", tid, str(seq), "wait=5"))
        await asyncio.sleep(0.05)
        await bob.ok("CHAT", tid, "ignored")
        await asyncio.sleep(0.2)
        self.assertFalse(wait.done())                             # no news for cy: still waiting
        await ann.ok("CHAT", tid, "news")
        out = await asyncio.wait_for(wait, 2)
        self.assertEqual(out, [tab("EVENT", tid, seq + 1, "-"), tab("EVENT", tid, seq + 2, "CHAT", 0, "news"),
                               tab("OK", seq + 2)])

    async def test_the_reply_to_a_move_leaves_them_out_too(self):
        ann, bob = await self.player("ann"), await self.player("bob")
        tid = await self.game(ann, bob)
        await bob.ok("IGNORE", "ADD", "ann")
        n = self.srv.tables[tid].seq
        await ann.ok("CHAT", tid, "chatter")
        out = await bob.ok("RESIGN", tid, "@%d" % n)
        self.assertFalse(any("CHATTER" in l.upper() for l in out), out)
        self.assertEqual(out[0], tab("EVENT", tid, n + 1, "-"))
        self.assertTrue(any("\tEND\tresign" in l for l in out), out)

    async def test_several_clients_read_with_their_own_numbers_and_agree_on_what_they_saw(self):
        names = ["ann", "bob", "cy", "di"]
        s = {n: await self.player(n) for n in names}
        tid = await self.table(s["ann"], "dotsandboxes", "standard", "players=4")
        for i, n in enumerate(names):
            await s[n].ok("JOIN", tid)
        await s["ann"].ok("IGNORE", "ADD", "bob")
        await s["cy"].ok("IGNORE", "ADD", "ann")
        await s["cy"].ok("IGNORE", "ADD", "di")
        cursor = {n: 0 for n in names}
        seen = {n: [] for n in names}
        for round_ in range(3):
            for n in names:
                await s[n].ok("CHAT", tid, "%s says %d" % (n, round_))
            for n in names:
                out = await s[n].req("EVENTS", tid, str(cursor[n]), "kinds=CHAT")
                for l in out[:-1]:
                    p = l.split("\t")
                    if p[3] == "CHAT":
                        seen[n].append(p[5])
                cursor[n] = int(out[-1].split("\t")[1])
        self.assertEqual(len(seen["bob"]), 12)
        self.assertEqual(len(seen["ann"]), 9)
        self.assertNotIn("bob says 0", seen["ann"])
        self.assertEqual(len(seen["cy"]), 6)
        self.assertEqual(len(seen["di"]), 12)

    async def test_an_ignored_invitation_is_declined_as_any_decline_is(self):
        ann, bob, cy = await self.player("ann"), await self.player("bob"), await self.player("cy")
        await ann.ok("IGNORE", "ADD", "bob")
        tid = await self.table(bob, "reversi", "standard")
        await bob.ok("JOIN", tid, "0")
        self.assertEqual(await bob.req("INVITE", tid, "ann"), ["OK"])        # the reply is the usual one
        tid2 = await self.table(cy, "reversi", "standard")
        await cy.ok("JOIN", tid2, "0")
        self.assertEqual(await cy.req("INVITE", tid2, "ann"), ["OK"])
        got = [l for l in await ann.ok("INVITATIONS") if l.startswith("INVITATION")]
        self.assertEqual(len(got), 1)
        self.assertEqual(got[0].split("\t")[1:6], [tid2, "reversi/1", "standard", "cy", "open"])
        await self.srv.sweep()
        mine = [e[1] for e in await self.events(bob, tid)]
        self.assertEqual(mine[-2:], [tab("INVITE", "-", "ann"), tab("UNINVITE", "-", "ann", "declined")])
        self.assertEqual(self.srv.tables[tid].invites, {})
        self.assertIn("ann", self.srv.tables[tid2].invites)                    # cy's still waits
        # a decline of ann's own makes the same event
        await ann.ok("UNINVITE", tid2, "ann")
        same = [e[1] for e in await self.events(cy, tid2)]
        self.assertEqual(same[-2:], [tab("INVITE", "-", "ann"), tab("UNINVITE", "-", "ann", "declined")])
        self.assertEqual([l for l in await bob.ok("INVITATIONS") if l.startswith("INVITATION")], [])

    async def test_an_invitation_waits_while_the_one_who_ignores_is_away(self):
        ann, bob = await self.player("ann"), await self.player("bob")
        await ann.ok("IGNORE", "ADD", "bob")
        self.srv.players["ann"].active = 0.0
        tid = await self.table(bob, "reversi", "standard")
        await bob.ok("JOIN", tid, "0")
        await bob.ok("INVITE", tid, "ann")
        await self.srv.sweep()
        self.assertIn("ann", self.srv.tables[tid].invites)
        self.assertEqual([l for l in await ann.ok("INVITATIONS") if l.startswith("INVITATION")], [])   # hidden meanwhile
        self.srv.tables[tid].invites["ann"]["at"] -= 7200
        await self.srv.sweep()
        self.assertEqual([e[1] for e in await self.events(bob, tid)][-1], tab("UNINVITE", "-", "ann", "expired"))

    async def test_the_ignored_player_sees_nothing_different(self):
        ann, bob = await self.player("ann"), await self.player("bob")
        await ann.ok("IGNORE", "ADD", "bob")
        self.assertEqual([l for l in await bob.ok("WHO") if l.startswith("PLAYER")],
                         [tab("PLAYER", "ann", "idle=0"), tab("PLAYER", "bob", "idle=0")])
        self.assertEqual((await bob.req("PROFILE", "ann"))[0], tab("PROFILE", "NAME", "ann"))
        said = await self.says(ann, "/ignored")
        self.assertEqual(said, "You ignore 1 player: bob.")
        out = await bob.req("COMMAND", "/who ann")
        self.assertNotIn("ignor", " ".join(out).lower())

    async def test_the_requests(self):
        ann, bob = await self.player("ann"), await self.player("bob")
        self.assertEqual(await ann.req("IGNORE", "LIST"), ["OK\t0"])
        self.assertEqual(await ann.req("IGNORE", "ADD", "bob"), ["OK\tbob"])
        self.assertEqual(await ann.req("IGNORE", "ADD", "bob"), [tab("ERROR", "STATE", "already on your list")])
        self.assertEqual(await ann.req("IGNORE", "ADD", "ann"), [tab("ERROR", "SELF", "you cannot ignore yourself")])
        self.assertEqual(await ann.req("IGNORE", "ADD", "zed"), [tab("ERROR", "NOPLAYER", "there is no player by that name")])
        self.assertEqual(await ann.req("IGNORE", "LIST"), [tab("IGNORE", "bob"), "OK\t1"])
        self.assertEqual(await ann.req("IGNORE", "DELETE", "zed"), [tab("ERROR", "NOIGNORE", "that player is not on your list")])
        self.assertEqual(await ann.req("IGNORE", "DELETE", "bob"), ["OK"])
        self.assertEqual(await ann.req("IGNORE", "LIST"), ["OK\t0"])
        self.assertEqual((await ann.req("IGNORE"))[0][:12], "ERROR\tSYNTAX")
        self.assertEqual((await ann.req("IGNORE", "ADD"))[0][:12], "ERROR\tSYNTAX")

    async def test_the_commands(self):
        ann, bob = await self.player("ann"), await self.player("bob")
        self.assertEqual(await self.says(ann, "/ignored"), "You ignore nobody.")
        self.assertEqual(await self.says(ann, "/ignore bob"), "You ignore bob now. Their chat and their "
                         "invitations no longer reach you, and they are not told.")
        self.assertEqual(await self.says(ann, "/ignore bob"), "You ignore bob already.")
        self.assertEqual(await self.says(ann, "/ignore ann"), "You cannot ignore yourself.")
        self.assertEqual(await self.says(ann, "/ignore zed"), "There is no player called zed here.")
        self.assertEqual(await self.says(ann, "/ignore"), "Type /ignore NAME.")
        self.assertEqual(await self.says(ann, "/ignored"), "You ignore 1 player: bob.")
        self.assertEqual(await self.says(ann, "/unignore zed"), "You do not ignore zed.")
        self.assertEqual(await self.says(ann, "/unignore bob"), "You do not ignore bob any more.")
        self.assertEqual(await self.says(ann, "/ignored"), "You ignore nobody.")

    async def test_the_limit_refuses_and_tells_the_operator_once_an_hour(self):
        self.srv.settings["alerts.to"] = "ops@example.org"
        al = self.srv.alerts
        now = [time.time()]
        al.clock = lambda: now[0]
        ann = await self.player("ann")
        for n in ("bob", "cy", "di"):
            await self.player(n)
        self.srv.set_setting("ignore.max", "2")
        self.assertEqual(self.srv.limit("ignore.max"), 2)
        await ann.ok("IGNORE", "ADD", "bob")
        await ann.ok("IGNORE", "ADD", "cy")
        self.assertEqual(await ann.req("IGNORE", "ADD", "di"),
                         [tab("ERROR", "LIMIT", "your ignore list is full (2). Remove someone with /unignore NAME.")])
        self.assertEqual(await ann.req("IGNORE", "LIST"), [tab("IGNORE", "bob"), tab("IGNORE", "cy"), "OK\t2"])
        await al.sweep()
        if al.task:
            await al.task
            al.task = None
        mails = [m for m in self.mail if "limit of ignored" in m[1]]
        self.assertEqual(len(mails), 1)
        self.assertEqual(mails[0][1], "ParlorNet: ann hit the limit of ignored players")
        self.assertIn("ann tried to ignore more than 2 players", mails[0][2])
        self.assertEqual(self.srv.players["ann"].muted or self.srv.players["ann"].suspended, False)  # no penalty
        await ann.req("IGNORE", "ADD", "di")                     # again within the hour: held, not mailed
        now[0] += 60
        await al.sweep()
        if al.task:
            await al.task
            al.task = None
        self.assertEqual(len([m for m in self.mail if "limit of ignored" in m[1]]), 1)
        self.assertTrue(any("ann" in s for _, _, s in al.day["held"]))
        await ann.ok("IGNORE", "DELETE", "bob")                  # removing makes room
        self.assertEqual(await ann.req("IGNORE", "ADD", "di"), [tab("OK", "di")])
        self.srv.set_setting("ignore.max", None)
        self.assertEqual(self.srv.limit("ignore.max"), 200)

    async def test_the_limit_in_the_command_says_so_in_words(self):
        ann = await self.player("ann")
        for n in ("bob", "cy", "di"):
            await self.player(n)
        self.srv.set_setting("ignore.max", "2")
        await self.says(ann, "/ignore bob")
        await self.says(ann, "/ignore cy")
        self.assertEqual(await self.says(ann, "/ignore di"),
                         "Your ignore list is full (2). Remove someone with /unignore NAME.")

    async def test_the_list_is_kept_with_the_account_and_goes_with_it(self):
        with tempfile.TemporaryDirectory() as d:
            db = os.path.join(d, "p.db")
            rig = await self.start(db)
            srv = rig.srv
            ann, bob = await self.player("ann", rig=rig), await self.player("bob", rig=rig)
            await ann.ok("IGNORE", "ADD", "bob")
            rig2 = await self.start(db)
            srv2 = rig2.srv
            self.assertEqual(srv2.players["ann"].ignored, {"bob"})
            await srv2.delete_player(srv2.players["bob"])
            self.assertEqual(srv2.players["ann"].ignored, set())
            self.assertEqual(srv2.store.load_ignores(), [])
            await self.player("bob", rig=rig2)          # the name is free: nothing carries over
            self.assertEqual(srv2.players["ann"].ignored, set())
            await srv2.delete_player(srv2.players["ann"])


class Muting(Base):
    async def test_a_muted_player_plays_on_but_cannot_chat(self):
        ann, bob = await self.player("ann"), await self.player("bob")
        tid = await self.game(ann, bob)
        self.assertTrue(self.srv.mute_player("bob"))
        before = self.srv.tables[tid].seq
        self.assertEqual(await bob.req("CHAT", tid, "hello"), [tab("ERROR", "MUTED", "Your chat is turned off.")])
        self.assertEqual(self.srv.tables[tid].seq, before)                      # nobody sees anything
        self.assertEqual([e for e in await self.events(ann, tid) if e[1].startswith("CHAT")], [])
        out = await ann.req("MOVE", tid, "d3")                                   # play goes on
        self.assertEqual(out[-1][:2], "OK")
        out = await bob.req("MOVE", tid, "c3")
        self.assertEqual(out[-1][:2], "OK")
        self.assertEqual(await bob.req("CHAT", tid, "hello"), [tab("ERROR", "MUTED", "Your chat is turned off.")])
        self.assertTrue(self.srv.mute_player("bob", False))
        self.assertEqual(await bob.req("CHAT", tid, "hello"), ["OK"])

    async def test_the_slash_command_says_the_chat_is_off(self):
        ann, bob = await self.player("ann"), await self.player("bob")
        tid = await self.game(ann, bob)
        self.srv.mute_player("bob")
        self.assertEqual(await self.says(bob, "%s /say hello" % tid),
                         "Your line was not said at table %s. Your chat is turned off." % tid)

    async def test_the_flag_is_kept(self):
        with tempfile.TemporaryDirectory() as d:
            db = os.path.join(d, "m.db")
            rig = await self.start(db)
            await self.player("bob", rig=rig)
            rig.srv.mute_player("bob")
            again = await self.start(db)
            self.assertTrue(again.srv.players["bob"].muted)


class AdminReports(Base):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.adm = PA.Admin(self.srv)
        self.conn = PA.AdminConn()
        r = await self.adm.dispatch(self.conn, {"op": "login", "password": self.adm.setup})
        self.assertEqual(r, {"ok": True, "setup": True})
        await self.adm.dispatch(self.conn, {"op": "set_password", "password": "correct horse"})

    async def op(self, op, **kw):
        kw["op"] = op
        return await self.adm.dispatch(self.conn, kw)

    async def test_the_reports_screen_lists_evidence_and_the_actions_work(self):
        ann, bob = await self.player("ann"), await self.player("bob")
        tid = await self.game(ann, bob)
        await bob.ok("CHAT", tid, "hello there")
        await ann.ok("REPORT", tid, "bob", "rude")
        await ann.ok("REPORT", "-", "", "nobody named")
        r = await self.op("reports")
        self.assertTrue(r["ok"])
        self.assertEqual(r["keep_days"], 90)
        newest, first = r["reports"]
        self.assertEqual((first["reporter"], first["reported"], first["table"], first["game_name"], first["reason"],
                          first["status"]), ("ann", "bob", tid, "Reversi", "rude", "new"))
        self.assertTrue(first["evidence"][0].endswith("bob: hello there"))
        self.assertEqual(first["reported_state"], {"exists": True, "muted": False, "suspended": False})
        self.assertEqual(newest["reported"], "")
        # mute
        self.assertEqual(await self.op("mute", name="bob"), {"ok": True})
        self.assertTrue(self.srv.players["bob"].muted)
        self.assertEqual((await self.op("accounts", q="bob"))["accounts"][0]["muted"], True)
        self.assertTrue((await self.op("reports"))["reports"][1]["reported_state"]["muted"])
        self.assertEqual(await self.op("unmute", name="bob"), {"ok": True})
        self.assertFalse(self.srv.players["bob"].muted)
        # suspend, with the existing suspend
        self.assertEqual(await self.op("suspend", name="bob"), {"ok": True})
        self.assertTrue(self.srv.players["bob"].suspended)
        self.assertEqual(await self.op("report_status", id=first["id"], status="acted"), {"ok": True})
        self.assertEqual((await self.op("reports", status="acted"))["reports"][0]["id"], first["id"])
        self.assertEqual(len((await self.op("reports", status="new"))["reports"]), 1)
        # dismiss and delete
        self.assertEqual(await self.op("report_status", id=newest["id"], status="dismissed"), {"ok": True})
        self.assertEqual((await self.op("reports", status="dismissed"))["reports"][0]["id"], newest["id"])
        self.assertEqual(await self.op("delete_report", id=first["id"]), {"ok": True})
        self.assertEqual([x["id"] for x in (await self.op("reports"))["reports"]], [newest["id"]])
        self.assertEqual(await self.op("delete_report", id=first["id"]), {"ok": False, "error": "there is no such report"})
        self.assertEqual(await self.op("report_status", id=newest["id"], status="x"),
                         {"ok": False, "error": "no such status"})
        self.assertEqual(await self.op("mute", name="zed"), {"ok": False, "error": "there is no such player"})

    async def test_marked_reports_come_first_while_they_are_new_and_show_the_mark(self):
        ann, bob = await self.player("ann"), await self.player("bob")
        await self.game(ann, bob)
        await ann.ok("REPORT", "-", "", "one")
        await ann.ok("REPORT", "-", "", "two", "illegal")
        await ann.ok("REPORT", "-", "", "three")
        r = (await self.op("reports"))["reports"]
        self.assertEqual([(x["reason"], x["illegal"]) for x in r], [("two", True), ("three", False), ("one", False)])
        two = r[0]["id"]
        await self.op("report_status", id=two, status="dismissed")
        r = (await self.op("reports"))["reports"]
        self.assertEqual([x["reason"] for x in r], ["three", "two", "one"])
        self.assertTrue(r[1]["illegal"])

    async def test_the_settings_are_in_the_admin_menus(self):
        for key, good, bad in (("ignore.max", "50", "9999"), ("reports.keep_days", "30", "5000"),
                               ("alerts.max_reports_per_day", "10", "0")):
            self.assertEqual(await self.op("set", key=key, value=good), {"ok": True})
            self.assertFalse((await self.op("set", key=key, value=bad))["ok"], key)
        self.assertEqual(self.srv.limit("ignore.max"), 50)
        self.assertEqual((await self.op("get"))["effective"]["reports.keep_days"], "30")


class Seen(Base):
    """What other players see of an account that is suspended, and of one that was deleted
    (docs/accounts.md, What other players see of a suspended or a deleted account)."""

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.ann, self.bob = await self.player("ann"), await self.player("bob")
        self.tid = await self.game(self.ann, self.bob)
        await self.ann.ok("PROFILE", "SET", "machine", "Mac Plus, System 6")
        await self.ann.ok("CHAT", self.tid, "hello from ann")

    async def profile(self, name="ann"):
        return [l.split("\t")[1:] for l in await self.bob.ok("PROFILE", name)]

    async def test_the_machine_line_shows_until_the_account_is_suspended_and_after_it_is_lifted(self):
        self.assertIn(["PREFERRED", "Mac Plus, System 6"], await self.profile())
        self.srv.suspend_player("ann")
        shown = await self.profile()
        self.assertIn(["NAME", "ann"], shown)
        self.assertNotIn("PREFERRED", [f[0] for f in shown])
        self.assertIn("SCORE", [f[0] for f in shown])         # what the server counted stays
        self.srv.suspend_player("ann", False)
        self.assertIn(["PREFERRED", "Mac Plus, System 6"], await self.profile())

    async def test_a_suspended_account_keeps_its_name_in_the_saved_chat_and_the_seats(self):
        self.srv.suspend_player("ann")
        self.assertIn("ann", self.srv.tables[self.tid].seats)
        text = "\n".join(await self.bob.ok("EVENTS", self.tid, "0"))
        self.assertIn("hello from ann", text)
        self.assertIn("JOIN\t0\tann", text)

    async def test_a_deleted_account_has_no_profile_and_its_name_is_unknown(self):
        await self.srv.delete_player(self.srv.players["ann"])
        self.assertEqual((await self.bob.req("PROFILE", "ann"))[0][:14], "ERROR\tNOPLAYER")
        self.assertEqual(self.srv.store.profile_machine("ann"), "")
        self.assertEqual(self.srv.store.db.execute("SELECT COUNT(*) FROM profiles").fetchone()[0], 0)
        self.assertNotIn("ann", self.srv.tables[self.tid].seats)
        self.assertIn("unknown", self.srv.tables[self.tid].seats)
        text = "\n".join(await self.bob.ok("EVENTS", self.tid, "0"))
        self.assertIn("JOIN\t0\tunknown", text)
        self.assertNotIn("JOIN\t0\tann", text)


class ReportForm(Base):
    """/report.htm (adapters/web.py): the page's words, and a form sent signed in and not."""

    class Core:
        """The web extension's connection to the core, run in this process: requests go through dispatch."""

        def __init__(self, srv, sess):
            self.srv, self.sess = srv, sess

        async def req(self, *fields):
            out = await self.srv.dispatch(self.sess, "\t".join(str(f) for f in fields))
            return out[:-1], out[-1]

        async def resume(self, sid):
            return self.sess.player.name

        def close(self):
            pass

    async def post(self, form, who=None, address="203.0.113.7", sid=None, token=None):
        from adapters import web
        w = web.Web("127.0.0.1", 0, os.path.join(make_keys("web"), "web.key"))
        sess = who.sess if who else Session(Writer(), frontend="web", fingerprint="f")
        if who is None:
            sess.source = address
        else:
            sess.frontend, sess.source = "web", address

        async def connect(req=None):
            return self.Core(self.srv, sess)
        w.connect = connect
        headers = {"cookie": "%s=%s" % (web.COOKIE, sid)} if sid else {}
        q = dict((k, [v]) for k, v in form.items())
        if sid:
            q["x"] = [token if token is not None else w.csrf(sid)]
        req = {"method": "POST" if form else "GET", "query": {}, "form": q, "src": address, "peer": address,
               "headers": headers, "path": "/report.htm"}
        out = await w.report_form(req)
        return out.decode("ascii", "replace")

    async def test_the_page_says_to_report_at_the_table_first(self):
        page = await self.post({})
        self.assertIn("200 OK", page.splitlines()[0])
        top = page.split("<form")[0]
        self.assertIn("Reports are easier if you type /report at the table.", top)
        self.assertIn("ParlorNet then sees what was said at that table", top)
        for name in ("who", "where", "when", "what"):
            self.assertIn('name="%s"' % name, page)
        self.assertIn("You are not signed in.", page)
        from test_site import check
        self.assertEqual(check(page.split("\r\n\r\n", 1)[1]).problems, [])
        self.assertLessEqual(len(page), 6 * 1024)
        self.assertNotIn("<script", page.lower())
        self.assertNotIn("<style", page.lower())

    async def test_a_visitors_report_keeps_the_address(self):
        ann = await self.player("ann")
        out = await self.post({"who": "ann", "where": "Reversi, table 4", "when": "just now",
                               "what": "She kept swearing in the chat."})
        self.assertIn("Your report was sent.", out)
        (r,) = self.reports()
        self.assertEqual((r["reporter"], r["source"], r["reported"], r["table_id"], r["evidence"]),
                         ("", "203.0.113.7", "ann", "", ""))
        self.assertEqual(r["reason"], "Game and table: Reversi, table 4. When: just now. "
                         "What happened: She kept swearing in the chat.")
        self.assertEqual(self.srv.players["ann"].name, ann.sess.player.name)

    async def test_the_checkbox_marks_the_report_and_stays_checked_when_the_form_comes_back(self):
        page = await self.post({})
        self.assertIn('<input type="checkbox" name="illegal" value="yes" id="rp-illegal" title="This may be illegal">',
                      page)
        self.assertIn('<label for="rp-illegal">This may be illegal</label>', page)
        self.assertNotIn(" checked", page)
        out = await self.post({"what": "Selling fakes.", "illegal": "yes"})
        self.assertIn("Your report was sent.", out)
        (r,) = self.reports()
        self.assertEqual(r["illegal"], 1)
        out = await self.post({"what": "No box."})
        self.assertIn("Your report was sent.", out)
        self.assertEqual([x["illegal"] for x in self.reports()], [1, 0])
        for i in range(3):      # five an hour from one address: the limit comes back with the box still checked
            await self.post({"what": "more %d" % i})
        out = await self.post({"what": "again", "illegal": "yes"})
        self.assertIn("This address sent 5 reports", out)
        self.assertIn('value="yes" checked id="rp-illegal"', out)

    async def test_a_signed_in_report_can_carry_the_mark_too(self):
        ann, bob = await self.player("ann"), await self.player("bob")
        tid = await self.game(ann, bob)
        out = await self.post({"who": "bob", "where": "table %s" % tid, "what": "Rude.", "illegal": "yes"},
                              who=ann, sid="A" * 22)
        self.assertIn("Your report was sent.", out)
        (r,) = self.reports()
        self.assertEqual((r["reporter"], r["reported"], r["table_id"], r["illegal"]), ("ann", "bob", tid, 1))

    async def test_a_visitor_may_send_five_an_hour_from_one_address(self):
        for i in range(5):
            self.assertIn("Your report was sent.", await self.post({"what": "spam %d" % i}))
        out = await self.post({"what": "one more"})
        self.assertIn("This address sent 5 reports in the last hour", out)
        self.assertNotIn("Your report was sent.", out)
        self.assertIn("one more", out)                  # what was typed is still in the form
        self.assertIn("Your report was sent.", await self.post({"what": "other"}, address="203.0.113.8"))

    async def test_an_empty_form_is_not_sent(self):
        out = await self.post({"who": "", "what": ""})
        self.assertIn("Please write what happened", out)
        self.assertEqual(self.reports(), [])

    async def test_a_signed_in_players_report_goes_by_their_name_with_the_tables_chat(self):
        ann, bob = await self.player("ann"), await self.player("bob")
        tid = await self.game(ann, bob)
        await bob.ok("CHAT", tid, "hello")
        sid = "A" * 22
        out = await self.post({"who": "bob", "where": "Reversi, table %s" % tid, "what": "He was rude."},
                              who=ann, sid=sid)
        self.assertIn("Your report was sent.", out)
        (r,) = self.reports()
        self.assertEqual((r["reporter"], r["source"], r["reported"], r["table_id"]), ("ann", "", "bob", tid))
        self.assertIn("bob: hello", r["evidence"])
        self.assertIn("What happened: He was rude.", r["reason"])
        # a table number that is not hers falls back to her most recent table
        carl = await self.player("carl")
        out = await self.post({"what": "Wrong table", "where": "table 99"}, who=carl, sid=sid)
        self.assertIn("Your report was sent.", out)
        self.assertEqual(self.reports()[0]["reporter"], "carl")
        # the form checks the action token for a signed-in player
        out = await self.post({"what": "forged"}, who=ann, sid=sid, token="bad")
        self.assertIn("out of date", out)
        self.assertEqual(len(self.reports()), 2)

    async def test_it_is_a_page_of_the_site_that_no_operator_page_can_take(self):
        from adapters import web
        self.assertIn("/report.htm", web.builtin_pages())

    async def test_wrapping_for_the_requests(self):
        from adapters.web import wrap_report
        for line in wrap_report("word " * 100 + "x" * 200):
            self.assertLessEqual(len(line), 70)
        self.assertEqual(wrap_report("a b  c"), ["a b c"])


class Consoles(unittest.IsolatedAsyncioTestCase):
    """The shared commands in a chat console of a server extension: what each sends, and which consoles offer
    them."""

    def console(self, answers, current=None):
        from parlord import commands
        self.said, self.sent = [], []

        async def req(*fields):
            self.sent.append(fields)
            return answers(fields)
        return commands.Console(self.said.extend, req, "ann", ["report", "ignore", "unignore", "ignored"],
                                current=current)

    async def test_report_sends_report_with_the_table_or_a_dash(self):
        con = self.console(lambda t: ([], "OK"), current=lambda: "12")
        await con.handle("/report bob rude")
        self.assertEqual(self.sent, [("PROFILE", "bob"), ("REPORT", "12", "bob", "rude")])     # PROFILE knows bob
        self.assertEqual(self.said, ["Your report was sent."])
        con = self.console(lambda t: ([], "OK"))
        await con.handle("/report")
        self.assertEqual(self.sent, [("REPORT", "-")])

    async def test_a_long_report_goes_in_more_lines_that_fit_a_request(self):
        con = self.console(lambda t: ([], "OK"), current=lambda: "7")
        await con.handle("/report bob " + "x" * 30 + " " + " ".join("word%02d" % i for i in range(30)))
        for fields in self.sent:
            self.assertLessEqual(len("\t".join(fields)), 127, fields)
        self.assertEqual(self.sent[0], ("PROFILE", "bob"))
        self.assertEqual(self.sent[-1][:3], ("REPORT", "7", "bob"))
        self.assertTrue(all(f[0] == "REPORTTEXT" for f in self.sent[1:-1]))
        self.assertGreater(len(self.sent), 2)

    async def test_a_refusal_is_said_in_plain_words(self):
        con = self.console(lambda t: ([], tab("ERROR", "LIMIT", "you sent 10 reports in the last hour. Try again later.")))
        await con.handle("/report bob")
        self.assertEqual(self.said, ["Your report was not sent. You sent 10 reports in the last hour. Try again "
                                     "later."])

    async def test_ignore_commands_send_ignore(self):
        con = self.console(lambda t: ([tab("IGNORE", "bob"), tab("IGNORE", "cy")], tab("OK", 2))
                           if t == ("IGNORE", "LIST") else ([], tab("OK", "bob")))
        await con.handle("/ignore bob")
        await con.handle("/unignore bob")
        await con.handle("/ignored")
        self.assertEqual(self.sent, [("IGNORE", "ADD", "bob"), ("IGNORE", "DELETE", "bob"), ("IGNORE", "LIST")])
        self.assertEqual(self.said[-1], "You ignore 2 players: bob and cy.")

    def test_every_console_that_passes_the_shared_commands_offers_them(self):
        from adapters import awale, batnav, icds, netluff, networdz, nsp_netboxes, outland, rscgames, worthy
        for module in (awale, batnav, netluff, networdz, nsp_netboxes, outland):
            for name in ("report", "ignore", "unignore") + (("ignored",) if module is not outland else ()):
                self.assertIn(name, module.COMMANDS, module.__name__)
        for module in (icds, rscgames, worthy):
            with open(module.__file__, encoding="utf-8") as f:
                text = f.read()
            self.assertIn('"report", "ignore", "unignore", "ignored"', text.replace("\n", " ").replace("  ", " "),
                          module.__name__)


class Docs(unittest.TestCase):
    def test_the_docs_say_report_and_ignore_are_invisible_and_name_the_settings(self):
        def read(name):
            with open(os.path.join(ROOT, "docs", name), encoding="utf-8") as f:
                return f.read()
        chat = read("chat-commands.md")
        for word in ("/report", "/ignore", "/unignore", "/ignored", "invisible"):
            self.assertIn(word, chat)
        proto = read("protocol.md")
        for word in ("`REPORT", "`REPORTTEXT", "`IGNORE", "ERROR MUTED"):
            self.assertIn(word, proto)
        acc = read("accounts.md")
        for word in ("Handling reports", "reports.keep_days", "ignore.max", "Mute"):
            self.assertIn(word, acc)
        self.assertIn("alerts.max_reports_per_day", read("alerts.md"))
        with open(os.path.join(ROOT, "deploy", "README.md"), encoding="utf-8") as f:
            deploy = f.read()
        for word in ("reports.keep_days", "ignore.max", "alerts.max_reports_per_day"):
            self.assertIn(word, deploy)
        for cmd in ("report", "ignore", "unignore", "ignored"):
            from parlord import commands
            self.assertIn(cmd, commands.NAMES)


if __name__ == "__main__":
    unittest.main()
