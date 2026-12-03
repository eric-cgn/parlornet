"""Reports and the copy of a table that they keep (docs/design/table-events.md, section 2.10, Reports).

REPORT copies the table's stored states and events into report_boards and report_events, which reports of one
table share. forget_reports deletes the copy with the last report that names the table. Everything runs in
this process.
"""
import time
import unittest
from unittest import mock

from rig import Rig, Writer, core
from test_events_model import split

Session = core.Session


class Reports(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.r = await Rig().start()
        self.addAsyncCleanup(self.r.stop)
        self.srv = self.r.srv
        self.p = {n: await self.r.player(n) for n in ("ann", "bob", "cy")}
        out = await self.p["ann"].req("NEW", "mancala", "kalah")
        self.tid = split(out[-1])[1]
        await self.p["ann"].ok("JOIN", self.tid)
        await self.p["bob"].ok("JOIN", self.tid)
        await self.p["ann"].ok("MOVE", self.tid, "3")
        await self.p["bob"].ok("CHAT", self.tid, "nice")
        self.t = self.srv.tables[self.tid]

    def rows(self, sql, *args):
        return self.srv.store.db.execute(sql, args).fetchall()

    def copy(self, tid=None):
        tid = tid or self.tid
        return (self.rows("SELECT seq FROM report_events WHERE table_id=? ORDER BY seq", tid),
                self.rows("SELECT seq FROM report_boards WHERE table_id=? ORDER BY seq", tid))

    def age(self, rid, secs):
        """Make a report secs old."""
        self.srv.store.db.execute("UPDATE reports SET at = at - ? WHERE id=?", (secs, rid))

    # ---- what a report keeps ---------------------------------------------------------------------------
    async def test_a_report_keeps_the_text_and_the_tables_states_and_events(self):
        before = self.t.seq
        self.assertEqual(await self.p["ann"].req("REPORT", self.tid, "bob", "he was rude"), ["OK"])
        (r,) = self.srv.store.reports(10)
        self.assertEqual((r["reporter"], r["reported"], r["table_id"], r["game"], r["reason"], r["status"]),
                         ("ann", "bob", self.tid, "mancala/1", "he was rude", "new"))
        self.assertIn("bob: nice", r["evidence"])
        events, boards = self.copy()
        self.assertEqual([s for (s,) in events], list(range(1, self.t.seq + 1)))
        board_seqs = [s for s, e in self.t.events if e == "BOARD"]
        self.assertEqual([s for (s,) in boards], board_seqs)
        self.assertEqual(self.rows("SELECT state FROM report_boards ORDER BY seq"),
                         self.rows("SELECT state FROM boards ORDER BY seq"))
        self.assertEqual(self.rows("SELECT seq, text FROM report_events ORDER BY seq"),
                         self.rows("SELECT seq, text FROM events ORDER BY seq"))
        self.assertEqual(self.t.seq, before)        # nobody at the table is told: no event

    async def test_a_second_report_of_the_table_adds_only_what_is_new(self):
        await self.p["ann"].ok("REPORT", self.tid, "bob", "one")
        events, boards = self.copy()
        first = (len(events), len(boards))
        # a mark in the copy shows which rows a later report copies again
        self.srv.store.db.execute("UPDATE report_events SET text='MARK' WHERE seq=2")
        self.srv.store.db.execute("UPDATE report_boards SET quiet='MARK' WHERE seq=6")
        await self.p["ann"].ok("MOVE", self.tid, "6")
        await self.p["bob"].ok("CHAT", self.tid, "again")
        await self.p["cy"].ok("WATCH", self.tid)
        await self.p["cy"].ok("REPORT", self.tid, "bob", "two")
        events, boards = self.copy()
        self.assertEqual([s for (s,) in events], list(range(1, self.t.seq + 1)))
        self.assertGreater(len(events), first[0])
        self.assertGreater(len(boards), first[1])
        self.assertEqual(len(boards), sum(1 for _, e in self.t.events if e == "BOARD"))
        self.assertEqual(self.rows("SELECT text FROM report_events WHERE seq=2"), [("MARK",)])
        self.assertEqual(self.rows("SELECT quiet FROM report_boards WHERE seq=6"), [("MARK",)])
        self.assertEqual(self.rows("SELECT COUNT(*) FROM reports"), [(2,)])

    async def test_a_report_of_another_table_has_its_own_copy(self):
        await self.p["ann"].ok("REPORT", self.tid, "bob", "one")
        out = await self.p["cy"].req("NEW", "checkers", "american")
        other = split(out[-1])[1]
        await self.p["cy"].ok("JOIN", other)
        await self.p["bob"].ok("JOIN", other)
        await self.p["cy"].ok("REPORT", other, "bob", "two")
        first, second = self.copy(self.tid), self.copy(other)
        self.assertEqual(len(first[0]), self.t.seq)
        self.assertEqual(len(second[0]), self.srv.tables[other].seq)
        self.assertEqual(self.rows("SELECT COUNT(*) FROM report_events"), [(len(first[0]) + len(second[0]),)])

    async def test_the_copy_stays_when_the_table_goes(self):
        await self.p["ann"].ok("REPORT", self.tid, "bob", "one")
        await self.p["bob"].ok("RESIGN", self.tid)
        events = self.copy()
        with mock.patch.object(core.Limits, "done_keep_secs", -1):
            await self.srv.sweep()
        self.assertNotIn(self.tid, self.srv.tables)
        self.assertEqual(self.rows("SELECT COUNT(*) FROM events WHERE table_id=?", self.tid), [(0,)])
        self.assertEqual(self.copy(), events)

    # ---- forgetting reports ----------------------------------------------------------------------------
    async def test_forget_reports_deletes_the_copy_with_the_last_report_that_names_the_table(self):
        await self.p["ann"].ok("REPORT", self.tid, "bob", "one")
        await self.p["cy"].ok("WATCH", self.tid)
        await self.p["cy"].ok("REPORT", self.tid, "bob", "two")
        out = await self.p["ann"].req("NEW", "mancala", "kalah")
        other = split(out[-1])[1]
        await self.p["ann"].ok("JOIN", other)
        await self.p["ann"].ok("REPORT", other, "", "three")
        first, second, third = (r["id"] for r in reversed(self.srv.store.reports(10)))
        self.age(first, 100 * 86400)
        self.age(third, 100 * 86400)
        self.assertEqual(self.srv.store.forget_reports(time.time() - 90 * 86400), 2)
        self.assertEqual([r["id"] for r in self.srv.store.reports(10)], [second])
        self.assertTrue(self.copy(self.tid)[0], "another report still names the table")
        self.assertEqual(self.copy(other), ([], []), "the last report that named it is gone")
        self.age(second, 100 * 86400)
        self.assertEqual(self.srv.store.forget_reports(time.time() - 90 * 86400), 1)
        self.assertEqual(self.copy(self.tid), ([], []))
        self.assertEqual(self.rows("SELECT COUNT(*) FROM report_events"), [(0,)])
        self.assertEqual(self.rows("SELECT COUNT(*) FROM report_boards"), [(0,)])

    async def test_deleting_a_report_forgets_the_copy_when_it_was_the_last(self):
        await self.p["ann"].ok("REPORT", self.tid, "bob", "one")
        (r,) = self.srv.store.reports(10)
        self.srv.store.delete_report(r["id"])
        self.assertEqual(self.copy(), ([], []))

    async def test_reports_keep_days_is_90_and_the_sweep_forgets_the_older_ones(self):
        self.assertEqual(self.srv.limit("reports.keep_days"), 90)
        await self.p["ann"].ok("REPORT", self.tid, "bob", "old")
        await self.p["ann"].ok("REPORT", self.tid, "bob", "newer")
        old, newer = (r["id"] for r in reversed(self.srv.store.reports(10)))
        self.age(old, 91 * 86400)
        self.age(newer, 89 * 86400)
        await self.srv.sweep()
        self.assertEqual([r["id"] for r in self.srv.store.reports(10)], [newer])
        self.assertTrue(self.copy()[0])
        self.srv.set_setting("reports.keep_days", "1")
        self.assertEqual(self.srv.limit("reports.keep_days"), 1)
        self.srv.reports_swept = 0.0
        await self.srv.sweep()
        self.assertEqual(self.srv.store.reports(10), [])
        self.assertEqual(self.copy(), ([], []))

    # ---- the text, the name and the table --------------------------------------------------------------
    async def test_reporttext_lines_join_the_next_report(self):
        ann = self.p["ann"]
        self.assertEqual(await ann.req("REPORTTEXT", "he said things"), ["OK"])
        self.assertEqual(await ann.req("REPORTTEXT", "and more things"), ["OK"])
        await ann.ok("REPORT", self.tid, "bob", "rude")
        await ann.ok("REPORT", self.tid, "bob", "short")
        newest, older = self.srv.store.reports(10)
        self.assertEqual(older["reason"], "rude he said things and more things")
        self.assertEqual(newest["reason"], "short")           # the lines went with the first report

    async def test_reporttext_alone_or_with_no_text_is_refused(self):
        out = await self.p["ann"].req("REPORTTEXT", "   ")
        self.assertEqual(split(out[0])[:2], ["ERROR", "SYNTAX"])
        out = await self.p["ann"].req("REPORTTEXT")
        self.assertEqual(split(out[0])[:2], ["ERROR", "SYNTAX"])

    async def test_only_a_few_reporttext_lines_wait(self):
        ann = self.p["ann"]
        for i in range(core.Limits.report_more_lines):
            await ann.ok("REPORTTEXT", "line %d" % i)
        out = await ann.req("REPORTTEXT", "one too many")
        self.assertEqual(split(out[0])[:2], ["ERROR", "LIMIT"])
        await ann.ok("REPORT", self.tid, "bob", "")
        self.assertEqual(await ann.req("REPORTTEXT", "again"), ["OK"])

    async def test_the_reason_is_cut_to_its_limit(self):
        for _ in range(9):
            await self.p["ann"].ok("REPORTTEXT", "y" * 70)
        await self.p["ann"].ok("REPORT", self.tid, "bob", "x" * 70)
        reason = self.srv.store.reports(10)[0]["reason"]
        self.assertEqual(len(reason), core.Limits.report_text_len)
        self.assertTrue(reason.startswith("x" * 70 + " yyy"))

    async def test_a_name_that_is_no_player_is_error_noplayer(self):
        out = await self.p["ann"].req("REPORT", self.tid, "nobodyhere", "rude")
        self.assertEqual(split(out[0])[:2], ["ERROR", "NOPLAYER"])
        self.assertEqual(self.srv.store.reports(10), [])
        self.assertEqual(self.copy(), ([], []))

    async def test_no_name_and_your_own_name_report_no_player(self):
        await self.p["ann"].ok("REPORT", self.tid, "", "something is off")
        await self.p["ann"].ok("REPORT", self.tid, "ann", "myself")
        await self.p["ann"].ok("REPORT", self.tid)
        reports = self.srv.store.reports(10)
        self.assertEqual([r["reported"] for r in reports], ["", "", ""])
        self.assertEqual(sorted(r["reason"] for r in reports), ["", "myself", "something is off"])

    async def test_a_player_who_is_not_at_the_table_may_not_report_it(self):
        out = await self.p["cy"].req("REPORT", self.tid, "bob", "rude")
        self.assertEqual(split(out[0])[:2], ["ERROR", "NOTAT"])
        out = await self.p["cy"].req("REPORT", "999", "bob", "rude")
        self.assertEqual(split(out[0])[:2], ["ERROR", "NOTABLE"])
        self.assertEqual(self.srv.store.reports(10), [])

    async def test_a_dash_names_the_table_the_player_was_at_most_recently(self):
        await self.p["ann"].ok("REPORT", "-", "bob", "rude")
        self.assertEqual(self.srv.store.reports(10)[0]["table_id"], self.tid)
        await self.p["cy"].ok("REPORT", "-", "bob", "rude")          # at no table: none is fine
        self.assertEqual(self.srv.store.reports(10)[0]["table_id"], "")
        self.assertEqual(self.rows("SELECT COUNT(DISTINCT table_id) FROM report_events"), [(1,)])

    # ---- limits ----------------------------------------------------------------------------------------
    async def test_a_player_may_send_ten_reports_an_hour(self):
        ann = self.p["ann"]
        self.assertEqual(core.Limits.reports_per_hour, 10)
        for i in range(10):
            await ann.ok("REPORT", self.tid, "bob", "n%d" % i)
        out = await ann.req("REPORT", self.tid, "bob", "one more")
        self.assertEqual(split(out[0])[:2], ["ERROR", "LIMIT"])
        self.assertEqual(len(out), 1)
        self.assertEqual(len(self.srv.store.reports(50)), 10)
        await self.p["bob"].ok("REPORT", self.tid, "ann", "another player is fine")
        for r in self.srv.store.reports(50):
            self.age(r["id"], 2 * 3600)
        await ann.ok("REPORT", self.tid, "bob", "an hour later")

    async def visitor(self, address):
        sess = Session(Writer(), frontend="web")
        sess.reader = None
        self.assertEqual(await self.srv.dispatch(sess, "SOURCE\t" + address), ["OK"])
        return sess

    async def test_a_visitor_from_the_report_form_has_limits_by_address(self):
        v = await self.visitor("192.0.2.7")
        for i in range(core.Limits.reports_per_source_hour):
            self.assertEqual(await self.srv.dispatch(v, "REPORT\t-\t\tspam %d" % i), ["OK"])
        out = await self.srv.dispatch(v, "REPORT\t-\t\tspam")
        self.assertEqual(split(out[0])[:2], ["ERROR", "LIMIT"])
        other = await self.visitor("192.0.2.8")
        self.assertEqual(await self.srv.dispatch(other, "REPORT\t-\t\tspam"), ["OK"])
        out = await self.srv.dispatch(other, "REPORT\t%s\t\tspam" % self.tid)        # a visitor names no table
        self.assertEqual(split(out[0])[:2], ["ERROR", "SYNTAX"])
        self.assertEqual({r["table_id"] for r in self.srv.store.reports(50)}, {""})

    async def test_the_form_takes_a_few_reports_a_day_from_visitors(self):
        with mock.patch.object(core.Limits, "reports_visitors_per_day", 3):
            for i in range(3):
                v = await self.visitor("192.0.2.%d" % (10 + i))
                self.assertEqual(await self.srv.dispatch(v, "REPORT\t-\t\tspam"), ["OK"])
            v = await self.visitor("192.0.2.99")
            out = await self.srv.dispatch(v, "REPORT\t-\t\tspam")
            self.assertEqual(split(out[0])[:2], ["ERROR", "LIMIT"])

    async def test_a_session_that_is_not_signed_in_may_not_report(self):
        sess = Session(Writer())
        sess.reader = None
        out = await self.srv.dispatch(sess, "REPORT\t%s" % self.tid)
        self.assertEqual(split(out[0])[:2], ["ERROR", "NOHELO"])


class OlderDatabase(unittest.TestCase):
    """A reports table made before the illegal flag gets the column when the database is opened."""

    def test_the_column_is_added_and_old_rows_are_not_marked(self):
        import os
        import sqlite3
        import tempfile
        from parlord import store as store_module
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "old.db")
            db = sqlite3.connect(path)
            db.executescript(store_module.SCHEMA.replace(", illegal INTEGER NOT NULL DEFAULT 0", ""))
            db.execute("INSERT INTO reports (at, reason) VALUES (1, 'old')")
            db.commit()
            self.assertNotIn("illegal", [r[1] for r in db.execute("PRAGMA table_info(reports)")])
            db.close()
            for _ in range(2):          # opening it twice changes nothing more
                st = store_module.Store(path)
                (old,) = st.reports()
                self.assertEqual((old["reason"], old["illegal"]), ("old", 0))
                rid = st.add_report(2, "ann", "", "", "", "", "new one", "", True)
                self.assertEqual(st.report(rid)["illegal"], 1)
                st.delete_report(rid)
                st.db.close()


if __name__ == "__main__":
    unittest.main()
