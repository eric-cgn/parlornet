"""A player's data request (parlord/datarequest.py, docs/accounts.md, Data requests): one admin action that mails a
player everything the server holds about their account, to the address on the account, with the mail facility's
caps and mail log. The mail goes through the test sink (the mailer's transport "test", which keeps the last mail in
memory and sends nothing). Everything runs in this process, in a folder that the test makes and removes."""
import contextlib
import email
import io
import json
import os
import shutil
import stat
import sys
import tempfile
import time
import types
import unittest
from email import policy

from rig import ROOT, Rig
from test_events_model import split
from test_review_fixes import FakeRelay, make_certs

sys.path.insert(0, ROOT)
from adapters import admin as A  # noqa: E402
from parlord import admin as PA  # noqa: E402
from parlord import auth, datarequest  # noqa: E402

ADDR, BCC = "bob@example.org", "operator@example.net"


class Setup(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.r = await Rig(db=os.path.join(self.dir.name, "parlord.db")).start()
        self.addAsyncCleanup(self.r.stop)
        self.srv = self.r.srv
        self.srv.settings["email.transport"] = "test"           # the sink: nothing is sent
        self.mailer = self.srv.auth.mail.mailer
        self.adm = PA.Admin(self.srv)
        self.conn = PA.AdminConn()
        self.conn.state, self.conn.source = "admin", "198.51.100.20"
        self.p = {n: await self.r.player(n) for n in ("ann", "bob", "cy")}
        self.bob = self.srv.player("bob")
        self.bob.email, self.bob.verified = ADDR, True
        self.srv.player("ann").email = "ann@example.org"
        self.srv.player("ann").verified = True
        self.sent = []
        real = self.mailer.send

        def send(*a, **kw):
            self.sent.append((a, kw))
            return real(*a, **kw)
        self.mailer.send = send

    async def req(self, **kw):
        kw.setdefault("name", "bob")
        return await self.adm.dispatch(self.conn, dict(kw, op="data_request"))

    def rows(self, sql, *args):
        return self.srv.store.db.execute(sql, args).fetchall()

    async def table(self, seats=("ann", "bob"), players=None):
        out = await self.p[seats[0]].req("NEW", "dotsandboxes", "standard", "players=%d" % (players or len(seats)))
        tid = split(out[-1])[1]
        for n in seats:
            await self.p[n].ok("JOIN", tid)
        return tid

    async def fill(self):
        """Something of every kind in the records of bob, and things of other people that must stay out."""
        st = self.srv.store
        now = time.time()
        tid = await self.table()
        await self.p["bob"].ok("CHAT", tid, "good game everyone")
        await self.p["ann"].ok("CHAT", tid, "ann says a private thing")
        st.add_scores("7", "reversi/1", [("bob", 4, "win")], now - 100)
        st.bump_stat("bob", "game", "reversi/1", now - 90)
        st.bump_stat("bob", "prog", "SomeProgram 1.0", now - 90)
        st.bump_stat("bob", "mach", "Mac Plus", now - 90)
        st.add_turn({"table_id": "7", "seq": 3, "at": now - 95, "gtype": "reversi/1", "vis": "public", "seat": 0,
                     "name": "bob", "client": "SomeProgram 1.0", "machine": "Mac Plus", "say": "played d3"}, 5000)
        st.set_profile_machine("bob", "Power Mac 6500")
        st.set_choice("bob", "stats.hidden", True)
        st.pref_set("native", "bob", "colors", "blue")
        st.pref_set("play", "bob", "notify", "turn,join TOKEN123")
        st.met_add("bob", "ann", now - 50)
        st.add_ignore("bob", "cy", now - 40)
        st.email_sent(ADDR, "bob", False, "recovery", "203.0.113.77")
        st.add_key("bob", "hash-of-a-key-9876", "web", "Firefox", now - 30)
        self.srv.accounts.trust("bob", "198.51.100.8")
        await self.p["ann"].ok("REPORT", tid, "bob", "ann says bob cheats")
        await self.p["cy"].ok("WATCH", tid)
        await self.p["cy"].ok("REPORT", tid, "bob", "cy says bob is rude")
        await self.p["bob"].ok("REPORT", tid, "ann", "bob says ann stalls")
        self.bob.cred, self.bob.temp = "scrypt$salt$the-scrambled-password", "until$the-temp-hash"
        return tid


class Content(Setup):
    async def test_the_data_holds_every_kind_of_record(self):
        tid = await self.fill()
        d = datarequest.collect(self.srv, self.bob)
        self.assertEqual(d["account"]["name"], "bob")
        self.assertEqual(d["account"]["email_address"], ADDR)
        self.assertTrue(d["account"]["created"] and d["account"]["last_used"])
        self.assertEqual(d["profile_and_settings"]["preferred_machine"], "Power Mac 6500")
        self.assertIn({"extension": "native", "key": "colors", "value": "blue"},
                      d["profile_and_settings"]["kept_by_extensions"])
        self.assertIn({"extension": "play", "key": "notify", "value": "turn,join"},
                      d["profile_and_settings"]["kept_by_extensions"])          # the kinds, not the token
        self.assertIn({"option": "stats.hidden", "on": True}, d["privacy_options"])
        self.assertIn({"option": "invites.known", "on": False}, d["privacy_options"])
        self.assertEqual((d["scores"]["points"], d["scores"]["wins"], d["scores"]["games"]), (4, 1, 1))
        self.assertEqual([s["name"] for s in d["statistics"]["machines"]], ["Mac Plus"])
        self.assertEqual([s["name"] for s in d["statistics"]["programs"]], ["SomeProgram 1.0"])
        self.assertEqual([(g["table"], g["result"], g["points"]) for g in d["game_results"]], [("7", "win", 4)])
        self.assertEqual([g["counted_on_leaderboard"] for g in d["game_results"]], [True])
        self.assertEqual([t["table"] for t in d["tables_now"]], [tid])
        self.assertEqual(d["tables_now"][0]["seats"], ["ann", "bob"])
        self.assertEqual([t["said"] for t in d["turns_kept"]], ["played d3"])
        self.assertEqual([c["text"] for c in d["chat_lines_at_tables_now"]], ["good game everyone"])
        self.assertEqual([m["name"] for m in d["players_met"]], ["ann"])
        self.assertEqual([m["name"] for m in d["ignore_list"]], ["cy"])
        self.assertEqual([(r["player_reported"], r["reason"]) for r in d["reports_you_filed"]],
                         [("ann", "bob says ann stalls")])
        self.assertEqual(d["reports_about_you"]["count"], 2)
        self.assertEqual([m["kind"] for m in d["mail_the_server_sent"]], ["recovery"])
        c = d["connections"]
        self.assertEqual([k["label"] for k in c["sign_in_keys"]], ["Firefox"])
        self.assertEqual([a["address"] for a in c["client_addresses_you_signed_in_from_lately"]], ["198.51.100.8"])
        self.assertTrue(d["about"]["made"])
        self.assertTrue(d["not_included"])

    async def test_an_agreement_is_recorded(self):
        self.bob.agreed_at, self.bob.agreed_hash = 1_700_000_000.0, "abc123"
        d = datarequest.collect(self.srv, self.bob)
        self.assertEqual(d["account"]["agreed_to_the_terms"], "2023-11-14T22:13:20Z")
        self.assertEqual(d["account"]["terms_text_hash"], "abc123")

    async def test_invitations_to_and_from_the_player_are_listed(self):
        tid = await self.table(("ann", "cy"), players=3)
        await self.p["ann"].ok("INVITE", tid, "bob")
        d = datarequest.collect(self.srv, self.bob)
        self.assertEqual([(i["direction"], i["player"], i["table"]) for i in d["invitations_waiting"]],
                         [("to you", "ann", tid)])

    async def test_nothing_of_other_people_or_of_secrets_is_in_it(self):
        await self.fill()
        d = datarequest.collect(self.srv, self.bob)
        everything = json.dumps(d) + datarequest.text(d)
        for left_out in ("ann@example.org",                      # another player's address
                         "203.0.113.77",                         # the client address that asked for a mail
                         "scrypt$salt$the-scrambled-password", "the-temp-hash",
                         "hash-of-a-key-9876", "TOKEN123",       # the secrets of a key and a subscription
                         "ann says bob cheats", "cy says bob is rude",   # the reports about the player
                         "ann says a private thing"):            # what another player said
            self.assertNotIn(left_out, everything)
        self.assertEqual(d["reports_about_you"]["count"], 2)
        self.assertIn("Count: 2", datarequest.text(d))

    async def test_a_section_with_nothing_in_it_says_so(self):
        t = datarequest.text(datarequest.collect(self.srv, self.srv.player("cy")))
        self.assertIn("\nStatistics\n\n  None.\n", t)
        self.assertIn("\nIgnore list\n\n  None.\n", t)

    async def test_the_text_is_plain_sections(self):
        await self.fill()
        t = datarequest.text(datarequest.collect(self.srv, self.bob))
        for title in ("Account", "Profile and settings", "Privacy options", "Scores", "Statistics", "Game results",
                      "Players met", "Ignore list", "Reports you filed", "Reports about you", "Invitations waiting",
                      "Mail the server sent", "Connections", "Not included"):
            self.assertIn("\n" + title + "\n", "\n" + t)
        self.assertIn("Email address: " + ADDR, t)
        self.assertIn("Count: 2", t)
        self.assertNotIn("{", t)                                 # no JSON in the text
        self.assertTrue(t.isascii())


class Sending(Setup):
    async def test_the_preview_sends_nothing_and_shows_the_destination(self):
        r = await self.req(bcc=BCC)
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["preview"]["to"], ADDR)
        self.assertEqual(r["preview"]["bcc"], BCC)
        self.assertEqual(r["preview"]["mode"], "body")
        self.assertGreater(r["preview"]["size"], 100)
        self.assertEqual(self.sent, [])
        self.assertEqual(self.rows("SELECT * FROM email_log"), [])

    async def test_the_mail_goes_to_the_address_on_the_account_in_the_body(self):
        await self.fill()
        r = await self.req(confirm=True)
        self.assertEqual(r, {"ok": True, "where": "mail", "mode": "body", "bcc": False})
        ((args, kw),) = self.sent
        self.assertEqual(args[0], ADDR)
        self.assertEqual(args[1], datarequest.SUBJECT)
        self.assertIn("holds about your account bob", args[2])
        self.assertIn("Email address: " + ADDR, args[2])
        self.assertIn("good game everyone", args[2])
        self.assertTrue(args[2].rstrip().endswith("If you did not ask for this, contact the operator of the parlor."))
        self.assertEqual(kw, {"bcc": None, "attachment": None})
        self.assertNotIn("bcc", self.mailer.last)

    async def test_an_address_in_the_request_is_not_the_destination(self):
        r = await self.req(confirm=True, to="stranger@example.net", email="stranger@example.net", address="x@y.z")
        self.assertTrue(r["ok"])
        self.assertEqual(self.mailer.last["to"], ADDR)
        self.assertEqual(self.sent[0][0][0], ADDR)

    async def test_the_extra_address_gets_a_blind_copy_and_is_kept_nowhere(self):
        r = await self.req(confirm=True, bcc="  " + BCC + " ")
        self.assertEqual((r["ok"], r["bcc"]), (True, True))
        self.assertEqual(self.mailer.last["to"], ADDR)
        self.assertEqual(self.mailer.last["bcc"], BCC)
        self.assertNotIn(BCC, self.mailer.last["body"])                  # the mail does not name it
        # the mail record is the one line for the account's address
        (log,) = self.rows("SELECT addr, name, kind, source FROM email_log")
        self.assertEqual(log, (self.srv.store.addr_hash(ADDR), "bob", "datarequest", "198.51.100.20"))
        self.assertEqual(self.srv.store.email_count(0, addr=BCC)[0], 0)
        dump = "\n".join(self.srv.store.db.conn.iterdump())              # nothing in the database holds it
        self.assertNotIn(BCC, dump)
        self.assertNotIn(self.srv.store.addr_hash(BCC), dump)
        self.assertNotIn(BCC, json.dumps(self.srv.settings))

    async def test_the_mail_log_line_has_the_hash_the_name_the_time_the_kind_and_the_asking_address(self):
        before = time.time()
        await self.req(confirm=True)
        st = self.srv.store
        self.assertEqual(st.email_count(before - 1, addr=ADDR, name="bob", kind="datarequest", source="198.51.100.20")[0], 1)
        (at,) = self.rows("SELECT at FROM email_log")[0]
        self.assertGreaterEqual(at, before)
        # it uses none of the sign-up or recovery budgets, and does not hold up the address's own mail
        self.assertEqual(st.email_count(0, kind=("signup", "recovery", "recovery-own"))[0], 0)
        conn = types.SimpleNamespace(source=None, mails=0)
        self.assertIsNone(self.srv.auth.mail.caps(conn, "bob", ADDR, "signup"))

    async def test_the_log_says_a_request_was_made_and_holds_no_content(self):
        await self.fill()
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            await self.req(confirm=True, bcc=BCC)
        self.assertEqual(err.getvalue(), "admin: a data request was made for the account bob; the mail was sent\n")
        self.assertNotIn("example", err.getvalue())
        self.assertNotIn("cheats", err.getvalue())

    async def test_a_long_record_goes_as_one_attached_json_file(self):
        st = self.srv.store
        for i in range(300):
            st.add_turn({"table_id": "9", "seq": i, "at": time.time() - 1000 + i, "gtype": "reversi/1", "vis": "public",
                         "seat": 0, "name": "bob", "client": "SomeProgram", "machine": "Mac", "say": "played a move %d" % i},
                        5000)
        pv = (await self.req())["preview"]
        self.assertEqual(pv["mode"], "attachment")
        r = await self.req(confirm=True)
        self.assertEqual((r["ok"], r["mode"]), (True, "attachment"))
        (args, kw), = self.sent
        name, text = kw["attachment"]
        self.assertRegex(name, r"^parlornet-data-bob-\d{4}-\d\d-\d\d\.json$")
        data = json.loads(text)
        self.assertEqual(len(data["turns_kept"]), 300)
        self.assertEqual(data["account"]["email_address"], ADDR)
        self.assertIn(name, args[2])                                     # the body says where the data is
        self.assertLess(len(args[2]), 1000)                              # and holds none of it
        self.assertNotIn("played a move 5", args[2])

    async def test_a_short_record_stays_in_the_body_with_no_attachment(self):
        await self.req(confirm=True)
        self.assertNotIn("attachment", self.mailer.last)

    async def test_the_message_as_the_relay_gets_it(self):
        msg = auth.Mailer.message(ADDR, "s", "body text", bcc=BCC, attachment=("data.json", '{"a": 1}\n'),
                                  sender="noreply@example.org")
        self.assertEqual((msg["To"], msg["Bcc"], msg["From"]), (ADDR, BCC, "noreply@example.org"))
        parsed = email.message_from_bytes(msg.as_bytes(), policy=policy.default)
        (att,) = list(parsed.iter_attachments())
        self.assertEqual((att.get_filename(), att.get_content_type()), ("data.json", "application/json"))
        self.assertEqual(json.loads(att.get_content()), {"a": 1})
        self.assertEqual(parsed.get_body().get_content().strip(), "body text")
        plain = auth.Mailer.message(ADDR, "s", "b", attachment=("data.txt", "text"))
        self.assertEqual(plain.get_payload()[1].get_content_type(), "text/plain")
        self.assertIsNone(auth.Mailer.message(ADDR, "s", "b")["Bcc"])


class Refusals(Setup):
    async def test_an_account_without_an_address_or_with_an_unverified_one(self):
        for email_, verified in (("", False), (ADDR, False)):
            self.bob.email, self.bob.verified = email_, verified
            for kw in ({}, {"confirm": True}):
                r = await self.req(**kw)
                self.assertEqual((r["ok"], r.get("no_address")), (False, True))
        self.assertEqual(self.sent, [])
        self.assertEqual(self.rows("SELECT * FROM email_log"), [])

    async def test_the_data_can_be_written_to_the_private_folder_instead(self):
        await self.fill()
        self.bob.email, self.bob.verified = "", False
        r = await self.req(file=True)
        self.assertTrue(r["ok"], r)
        folder = os.path.join(self.dir.name, "exports")
        self.assertEqual((r["where"], r["folder"], r["file"]), ("file", folder, "%s-data-bob.json" % time.strftime("%Y-%m-%d", time.gmtime())))
        path = os.path.join(folder, r["file"])
        self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(os.stat(folder).st_mode), 0o700)
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        self.assertEqual(data["account"]["name"], "bob")
        self.assertEqual(data["reports_about_you"]["count"], 2)
        self.assertNotIn("cheats", json.dumps(data))
        self.assertEqual(self.sent, [])

    async def test_the_caps(self):
        for _ in range(2):
            self.assertTrue((await self.req(confirm=True))["ok"])
        r = await self.req(confirm=True)
        self.assertEqual((r["ok"], r["error"]), (False, "not sent: this address had its data request mails for the day"))
        self.assertEqual(len(self.sent), 2)
        self.assertEqual(self.srv.store.email_count(0, kind="datarequest")[0], 2)

    async def test_the_server_wide_cap(self):
        st = self.srv.store
        for i in range(auth.DATAREQUEST_PER_DAY):
            st.email_sent("x%d@example.org" % i, "x", False, "datarequest")
        r = await self.req(confirm=True)
        self.assertEqual(r["error"], "not sent: the server's data request mail for the day is used up")

    async def test_paused_and_blocked(self):
        self.srv.set_setting("email.paused", "1")
        self.assertEqual((await self.req(confirm=True))["error"], "not sent: email is paused")
        self.srv.set_setting("email.paused", None)
        self.srv.store.block_email(ADDR, "bounced")
        self.assertEqual((await self.req(confirm=True))["error"], "not sent: the address is on the blocked list")
        self.srv.store.db.execute("DELETE FROM email_blocked")
        self.srv.store.block_email(BCC, "bounced")
        self.assertEqual((await self.req(confirm=True, bcc=BCC))["error"],
                         "not sent: the extra address is on the blocked list")
        self.assertEqual(self.sent, [])
        self.assertEqual(self.rows("SELECT * FROM email_log"), [])

    async def test_a_bad_extra_address_is_refused_before_anything_happens(self):
        for bad in ("not an address", "a@b", "x" * 130 + "@example.org", 5, ["a@example.org"]):
            r = await self.req(bcc=bad, confirm=True)
            self.assertFalse(r["ok"], bad)
        self.assertEqual(self.sent, [])

    async def test_a_failed_send_says_why_and_logs_it(self):
        def fail(*a, **kw):
            self.mailer.error = "the relay is down"
            return False
        self.mailer.send = fail
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            r = await self.req(confirm=True)
        self.assertEqual((r["ok"], r["error"]), (False, "not sent: the relay is down"))
        self.assertEqual(err.getvalue(), "admin: a data request was made for the account bob; the mail could not be sent\n")

    async def test_no_such_player_and_not_signed_in(self):
        self.assertEqual((await self.req(name="nobody"))["error"], "there is no such player")
        r = await self.adm.dispatch(PA.AdminConn(), {"op": "data_request", "name": "bob", "confirm": True})
        self.assertEqual(r["error"], "sign in first")
        self.assertEqual(self.sent, [])


class Menu(Setup):
    """The Accounts screen's Data request: both addresses on the screen, and a question before anything is sent."""

    def ui(self, answers, inputs):
        outer = self
        outer.asked, outer.questions, outer.shown, outer.answers, outer.inputs = [], [], [], list(answers), list(inputs)

        class Core:
            async def req(self, op, **kw):
                outer.asked.append((op, kw))
                return await outer.adm.dispatch(outer.conn, dict(kw, op=op))

        class UI:
            backtitle = ""

            async def menu(self, title, text, items, sel=0):
                return "Data request"

            async def yesno(self, title, text, default_yes=False):
                outer.questions.append((title, text, default_yes))
                return outer.answers.pop(0)

            async def inputbox(self, title, text, init="", hidden=False, maxlen=64, buttons=("OK", "Cancel")):
                outer.questions.append((title, text, init))
                return outer.inputs.pop(0)

            async def msgbox(self, title, text, *a, **kw):
                outer.shown.append(text)
                return 0
        return A.Admin(UI(), Core())

    async def account(self, name="bob"):
        return next(a for a in (await self.adm.dispatch(self.conn, {"op": "accounts"}))["accounts"] if a["name"] == name)

    async def test_it_shows_the_destination_and_the_extra_address_and_asks(self):
        await self.fill()
        menu = self.ui([True], [BCC])
        await menu.account(await self.account())
        ops = [op for op, _ in self.asked]
        self.assertEqual(ops, ["get", "data_request", "data_request", "data_request"])
        self.assertIn(ADDR, self.questions[0][1])                         # where it goes, asked for before the extra address
        confirm = self.questions[1][1]
        self.assertTrue(confirm.startswith("Mail the data held about bob to %s and a blind copy to %s, in the mail, " %
                                           (ADDR, BCC)), confirm)
        self.assertIn("2 reports about the account exist. Their text is not in it", confirm)
        self.assertEqual(self.asked[-1][1], {"name": "bob", "bcc": BCC, "confirm": True})
        self.assertEqual(self.shown[-1], "The data was sent to %s and a blind copy to the extra address." % ADDR)
        self.assertEqual(self.mailer.last["bcc"], BCC)

    async def test_without_an_extra_address(self):
        menu = self.ui([True], [""])
        await menu.account(await self.account())
        self.assertIn("No report about the account exists.", self.questions[1][1])
        self.assertEqual(self.shown[-1], "The data was sent to %s." % ADDR)
        self.assertNotIn("bcc", self.mailer.last)

    async def test_saying_no_sends_nothing(self):
        menu = self.ui([False], [BCC])
        await menu.account(await self.account())
        self.assertEqual(self.sent, [])
        self.assertEqual(self.rows("SELECT * FROM email_log"), [])
        menu = self.ui([], [None])                                       # Cancel at the extra address
        await menu.account(await self.account())
        self.assertEqual(self.sent, [])

    async def test_an_account_with_no_verified_address_offers_the_file(self):
        self.bob.email, self.bob.verified = "", False
        menu = self.ui([True], [])
        await menu.account(await self.account())
        self.assertIn("has no verified email address", self.questions[0][1])
        self.assertEqual(self.asked[-1], ("data_request", {"name": "bob", "file": True}))
        self.assertRegex(self.shown[-1], r"^Written as \d{4}-\d\d-\d\d-data-bob\.json in .*exports on the server host\.$")
        self.assertEqual(len(os.listdir(os.path.join(self.dir.name, "exports"))), 1)
        menu = self.ui([False], [])
        await menu.account(await self.account())
        self.assertEqual(len(os.listdir(os.path.join(self.dir.name, "exports"))), 1)

    async def test_a_refusal_is_shown(self):
        self.srv.set_setting("email.paused", "1")
        menu = self.ui([True], [""])
        await menu.account(await self.account())
        self.assertEqual(self.shown[-1], "not sent: email is paused")


@unittest.skipUnless(shutil.which("openssl"), "needs the openssl command to make test certificates")
class Relay(unittest.TestCase):
    """What a relay receives: the extra address as a recipient but not in the headers, and the attached file."""

    @classmethod
    def setUpClass(cls):
        cls.dir = tempfile.mkdtemp(prefix="pndata")
        cls.certs = make_certs(cls.dir)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.dir, True)

    def test_the_relay_gets_two_recipients_and_one_header_with_one(self):
        relay = FakeRelay(self.certs["srv.pem"], self.certs["srv.key"])
        try:
            m = auth.Mailer({"email.transport": "smtp", "email.smtp_host": "localhost", "email.smtp_port": str(relay.port),
                             "email.smtp_user": "u", "email.smtp_password": "p", "email.from": "noreply@example.org",
                             "email.smtp_ca_file": self.certs["ca.pem"]})
            self.assertTrue(m.send(ADDR, "subject", "body", bcc=BCC, attachment=("data.json", '{"x": 1}\n')), m.error)
            self.assertEqual(sorted(relay.rcpts), sorted([ADDR, BCC]))
            (raw,) = relay.mails
            self.assertIn("To: " + ADDR, raw)
            self.assertNotIn(BCC, raw)                                   # the header is not in what was sent
            self.assertIn('filename="data.json"', raw)
            self.assertIn("application/json", raw)
        finally:
            relay.close()


if __name__ == "__main__":
    unittest.main()
