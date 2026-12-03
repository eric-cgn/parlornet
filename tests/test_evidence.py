"""The evidence export (parlord/evidence.py, docs/accounts.md, Saving evidence): one admin action that copies
reports, the events and chat lines of their tables and the connection records of the accounts involved into a
private folder. Everything runs in this process, in a folder of its own that the test makes and removes."""
import json
import os
import stat
import sys
import tempfile
import time
import unittest

from rig import ROOT, Rig
from test_events_model import split

sys.path.insert(0, ROOT)
from adapters import admin as A  # noqa: E402
from parlord import admin as PA  # noqa: E402
from parlord import evidence  # noqa: E402


class Setup(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.r = await Rig(db=os.path.join(self.dir.name, "parlord.db")).start()
        self.addAsyncCleanup(self.r.stop)
        self.srv = self.r.srv
        self.adm = PA.Admin(self.srv)
        self.conn = PA.AdminConn()
        self.conn.state = "admin"
        self.p = {n: await self.r.player(n) for n in ("ann", "bob", "cy")}
        out = await self.p["ann"].req("NEW", "mancala", "kalah")
        self.tid = split(out[-1])[1]
        await self.p["ann"].ok("JOIN", self.tid)
        await self.p["bob"].ok("JOIN", self.tid)
        await self.p["ann"].ok("MOVE", self.tid, "3")
        await self.p["bob"].ok("CHAT", self.tid, "rude words here")
        await self.p["ann"].ok("REPORT", self.tid, "bob", "he was rude")
        self.folder = os.path.join(self.dir.name, "exports")

    async def req(self, op, **kw):
        return await self.adm.dispatch(self.conn, dict(kw, op=op))

    def bundle(self, r):
        with open(os.path.join(r["folder"], r["file"]), encoding="utf-8") as f:
            return json.load(f)

    def day(self):
        return time.strftime("%Y-%m-%d", time.gmtime())


class Export(Setup):
    async def test_a_report_is_saved_with_its_table_and_the_accounts(self):
        r = await self.req("export", report=1)
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["folder"], self.folder)
        self.assertEqual(r["file"], "%s-report-1.json" % self.day())
        b = self.bundle(r)
        self.assertEqual(b["manifest"]["about"], "report 1")
        self.assertEqual(b["manifest"]["server"], self.srv.name)
        self.assertEqual(b["manifest"]["contents"], {"reports": 1, "tables": 1, "chat_lines": 1, "accounts": 2})
        self.assertTrue(b["manifest"]["left_out"])
        (rep,) = b["reports"]
        self.assertEqual((rep["reporter"], rep["reported"], rep["reason"], rep["table"]),
                         ("ann", "bob", "he was rude", self.tid))
        self.assertTrue(any("rude words here" in l for l in rep["chat_kept_with_the_report"]))
        (t,) = b["tables"]
        self.assertEqual((t["id"], t["game"], t["still_on_the_server"]), (self.tid, "mancala/1", True))
        self.assertEqual(t["seats"], ["ann", "bob"])
        self.assertEqual([c["text"] for c in t["chat"]], ["rude words here"])
        self.assertEqual(t["chat"][0]["who"], "bob")
        self.assertIn(["JOIN", "1", "bob"], [e["event"] for e in t["events"]])
        self.assertEqual(sorted(a["name"] for a in b["accounts"]), ["ann", "bob"])

    async def test_the_export_shows_whether_a_report_was_marked_as_possibly_illegal(self):
        await self.p["ann"].ok("REPORT", self.tid, "bob", "fakes", "illegal")
        marks = {}
        for n in (1, 2):
            (rep,) = self.bundle(await self.req("export", report=n))["reports"]
            marks[rep["reason"]] = rep["marked_as_possibly_illegal"]
        self.assertEqual(marks, {"he was rude": False, "fakes": True})

    async def test_a_player_is_saved_with_every_report_about_them(self):
        await self.p["cy"].ok("WATCH", self.tid)
        await self.p["cy"].ok("REPORT", self.tid, "bob", "again")
        await self.p["bob"].ok("REPORT", self.tid, "ann", "not about bob")
        r = await self.req("export", name="BOB")
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["file"], "%s-account-bob.json" % self.day())
        b = self.bundle(r)
        self.assertEqual(b["manifest"]["about"], "the account bob")
        self.assertEqual([x["reason"] for x in b["reports"]], ["he was rude", "again"])
        self.assertEqual(len(b["tables"]), 1)                                   # both reports name one table
        self.assertEqual(sorted(a["name"] for a in b["accounts"]), ["ann", "bob", "cy"])

    async def test_an_account_with_no_report_still_gets_its_tables_and_records(self):
        r = await self.req("export", name="ann")
        b = self.bundle(r)
        self.assertEqual(b["reports"], [])
        self.assertEqual([t["id"] for t in b["tables"]], [self.tid])            # the table where ann sits
        self.assertEqual([a["name"] for a in b["accounts"]], ["ann"])

    async def test_a_second_export_on_one_day_gets_its_own_file(self):
        first = await self.req("export", report=1)
        second = await self.req("export", report=1)
        self.assertEqual(second["file"], first["file"][:-5] + "-2.json")
        self.assertEqual(sorted(os.listdir(self.folder)), sorted([first["file"], second["file"]]))

    async def test_the_folder_and_the_files_are_private(self):
        r = await self.req("export", report=1)
        self.assertEqual(stat.S_IMODE(os.stat(self.folder).st_mode), 0o700)
        self.assertEqual(stat.S_IMODE(os.stat(os.path.join(self.folder, r["file"])).st_mode), 0o600)
        os.chmod(self.folder, 0o755)                        # a folder that was made open is closed again
        await self.req("export", report=1)
        self.assertEqual(stat.S_IMODE(os.stat(self.folder).st_mode), 0o700)

    async def test_the_default_folder_is_beside_the_database_and_a_setting_moves_it(self):
        self.assertEqual(evidence.folder(self.srv), self.folder)
        other = os.path.join(self.dir.name, "elsewhere", "evidence")
        self.assertTrue((await self.req("set", key="export.dir", value=other))["ok"])
        r = await self.req("export", report=1)
        self.assertEqual(r["folder"], other)
        self.assertTrue(os.path.isfile(os.path.join(other, r["file"])))
        self.assertEqual((await self.req("get"))["effective"]["export.dir"], other)
        self.assertTrue((await self.req("set", key="export.dir", value=""))["ok"])
        self.assertEqual(evidence.folder(self.srv), self.folder)
        for bad in ("relative/path", "/data/../etc", "/tmp/café"):
            self.assertFalse((await self.req("set", key="export.dir", value=bad))["ok"], bad)

    async def test_a_database_in_memory_needs_the_setting(self):
        self.srv.store.path = ":memory:"
        r = await self.req("export", report=1)
        self.assertFalse(r["ok"])
        self.assertIn("export.dir", r["error"])

    async def test_the_file_holds_no_address_password_or_secret(self):
        bob = self.srv.player("bob")
        bob.email, bob.cred, bob.temp = "bob@example.org", "scrypt$secret-hash", "until$temp-hash"
        self.srv.accounts.trust("bob", "198.51.100.7")
        n = self.srv.store.add_key("bob", "keyhash-0123", "web", "Firefox", time.time())
        self.assertTrue(n)
        r = await self.req("export", name="bob")
        with open(os.path.join(r["folder"], r["file"]), encoding="utf-8") as f:
            text = f.read()
        for secret in ("bob@example.org", "scrypt$secret-hash", "until$temp-hash", "keyhash-0123"):
            self.assertNotIn(secret, text)
        b = json.loads(text)
        (acc,) = [a for a in b["accounts"] if a["name"] == "bob"]
        self.assertTrue(acc["has_an_address"])
        self.assertEqual([k["label"] for k in acc["sign_in_keys"]], ["Firefox"])
        self.assertEqual([a["address"] for a in acc["recent_client_addresses"]], ["198.51.100.7"])

    async def test_the_connection_records_come_from_the_store(self):
        self.srv.store.email_sent("bob@example.org", "bob", False, "deleted", "203.0.113.9")
        self.srv.store.add_allowance(time.strftime("%Y-%m"), "dialin", "bob", 125)
        r = await self.req("export", name="bob")
        (acc,) = [a for a in self.bundle(r)["accounts"] if a["name"] == "bob"]
        self.assertEqual([(m["kind"], m["asked_from"]) for m in acc["mail_log"]], [("deleted", "203.0.113.9")])
        self.assertEqual([c["seconds"] for c in acc["call_time"]], [125])
        self.assertTrue(acc["account_exists"])

    async def test_the_events_stay_in_the_export_when_the_table_is_gone(self):
        await self.srv.end_table(self.tid)                  # a running game ends and stays listed
        await self.srv.end_table(self.tid)                  # a finished table is removed
        self.assertNotIn(self.tid, self.srv.tables)
        r = await self.req("export", report=1)
        (t,) = self.bundle(r)["tables"]
        self.assertFalse(t["still_on_the_server"])
        self.assertEqual(t["game"], "mancala/1")
        self.assertEqual([c["text"] for c in t["chat"]], ["rude words here"])      # from the report's own copy

    async def test_an_account_that_is_gone_can_still_be_saved_by_its_reports(self):
        await self.srv.delete_player(self.srv.player("bob"))
        self.assertFalse((await self.req("export", name="nobody"))["ok"])
        r = await self.req("export", name="bob")
        self.assertTrue(r["ok"], r)
        b = self.bundle(r)
        self.assertEqual(len(b["reports"]), 1)
        (acc,) = [a for a in b["accounts"] if a["name"].lower() == "bob"]
        self.assertFalse(acc["account_exists"])

    async def test_requests_that_make_no_sense_are_refused(self):
        for kw in ({}, {"report": 1, "name": "ann"}, {"report": "1"}, {"report": True}, {"name": 5},
                   {"report": 99}, {"name": "nobody"}):
            r = await self.req("export", **kw)
            self.assertFalse(r["ok"], kw)
        self.assertFalse(os.path.exists(self.folder))

    async def test_a_folder_that_cannot_be_written_is_said(self):
        blocker = os.path.join(self.dir.name, "file")
        open(blocker, "w").close()
        await self.req("set", key="export.dir", value=os.path.join(blocker, "inside"))
        r = await self.req("export", report=1)
        self.assertFalse(r["ok"])
        self.assertIn("cannot be written", r["error"])

    async def test_it_is_for_admins_only(self):
        r = await self.adm.dispatch(PA.AdminConn(), {"op": "export", "report": 1})
        self.assertEqual(r, {"ok": False, "error": "sign in first"})

    async def test_the_log_line_holds_no_content(self):
        import contextlib
        import io
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            await self.req("export", report=1)
        self.assertEqual(err.getvalue(), "admin: an admin saved the evidence for report 1 to the export folder as "
                                         "%s-report-1.json\n" % self.day())


class Menus(Setup):
    """Suspend and Delete offer the export first and say what they did."""

    def ui(self, answers, pick):
        outer = self
        outer.asked, outer.questions, outer.shown, outer.answers = [], [], [], list(answers)

        class Core:
            async def req(self, op, **kw):
                outer.asked.append((op, kw))
                return await outer.adm.dispatch(outer.conn, dict(kw, op=op))

        class UI:
            backtitle = ""

            async def menu(self, title, text, items, sel=0):
                return pick

            async def yesno(self, title, text, default_yes=False):
                outer.questions.append((title, text, default_yes))
                return outer.answers.pop(0)

            async def msgbox(self, title, text, *a, **kw):
                outer.shown.append(text)
                return 0

        return A.Admin(UI(), Core())

    async def account(self, name):
        return next(a for a in (await self.req("accounts"))["accounts"] if a["name"] == name)

    async def test_suspend_offers_the_export_first_and_says_where_it_went(self):
        menu = self.ui([True], "Suspend")
        await menu.account(await self.account("bob"))
        self.assertEqual([op for op, _ in self.asked], ["get", "export", "suspend"])
        title, text, default_yes = self.questions[0]
        self.assertEqual((title, default_yes), ("Save evidence", True))
        self.assertTrue(text.startswith("Before suspending bob, save a copy of the reports about bob"))
        self.assertRegex(self.shown[0], r"^Saved as \d{4}-\d\d-\d\d-account-bob\.json in .*exports on the server host\. "
                                        r"It holds 1 report, 1 table, 1 chat line and 2 accounts\.$")
        self.assertTrue(self.srv.player("bob").suspended)
        self.assertEqual(len(os.listdir(self.folder)), 1)

    async def test_saying_no_suspends_without_saving(self):
        menu = self.ui([False], "Suspend")
        await menu.account(await self.account("bob"))
        self.assertEqual([op for op, _ in self.asked], ["get", "suspend"])
        self.assertTrue(self.srv.player("bob").suspended)
        self.assertFalse(os.path.exists(self.folder))

    async def test_unsuspend_offers_nothing(self):
        self.srv.player("bob").suspended = True
        menu = self.ui([], "Unsuspend")
        await menu.account(await self.account("bob"))
        self.assertEqual(self.questions, [])
        self.assertFalse(self.srv.player("bob").suspended)

    async def test_delete_offers_the_export_after_the_confirmation(self):
        menu = self.ui([True, True], "Delete")             # sure, save it first (bob has no address: no mail question)
        await menu.account(await self.account("bob"))
        self.assertEqual([op for op, _ in self.asked], ["get", "export", "delete"])
        self.assertEqual([q[0] for q in self.questions], ["Delete", "Save evidence"])
        self.assertIsNone(self.srv.player("bob"))
        self.assertEqual(len(os.listdir(self.folder)), 1)

    async def test_a_failed_export_asks_before_going_on(self):
        await self.req("set", key="export.dir", value=os.path.join(self.dir.name, "file", "inside"))
        open(os.path.join(self.dir.name, "file"), "w").close()
        menu = self.ui([True, False], "Suspend")           # save it; the save fails; do not go on
        await menu.account(await self.account("bob"))
        self.assertEqual(self.questions[1][1], "The copy was not saved. Go on with suspending bob anyway?")
        self.assertFalse(self.srv.player("bob").suspended)
        menu = self.ui([True, True], "Suspend")            # go on anyway
        await menu.account(await self.account("bob"))
        self.assertTrue(self.srv.player("bob").suspended)

    async def test_the_reports_screen_offers_it_for_suspend_and_for_deleting_the_report(self):
        reports = (await self.req("reports"))["reports"]
        menu = self.ui([True], "Suspend")
        calls = iter(["Suspend"])
        menu.ui.menu = self.pick_after_actions(calls)
        await menu.report(reports[0])
        self.assertIn("export", [op for op, _ in self.asked])
        self.assertEqual(self.asked[0], ("export", {"report": 1}))
        self.assertTrue(self.srv.player("bob").suspended)
        self.assertEqual(len(os.listdir(self.folder)), 1)
        menu = self.ui([True, True], "Delete")
        menu.ui.menu = self.pick_after_actions(iter(["Delete"]))
        await menu.report(reports[0])
        self.assertEqual([op for op, _ in self.asked], ["export", "delete_report"])
        self.assertEqual(self.srv.store.reports(10), [])
        self.assertEqual(len(os.listdir(self.folder)), 2)

    @staticmethod
    def pick_after_actions(calls):
        async def menu(title, text, items, sel=0):
            return next(calls)
        return menu


if __name__ == "__main__":
    unittest.main()
