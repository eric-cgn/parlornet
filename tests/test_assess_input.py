"""The hook assess_user_input (docs/accounts.md, Judging input with your own code, parlord/inputcheck.py): the
built-in default check, a replaced function, the time limit and the failures that let a text through, the file
that names a replacement, and the two places where the core calls it (sign-up and PROFILE SET machine).

    python3 -m unittest discover -s tests -p "test_assess_input.py"
"""
import os
import shutil
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

from test_auth import T, public, say, server
from test_core import ROOT
from test_join_clients import RigCase

sys.path.insert(0, ROOT)
from parlord import inputcheck  # noqa: E402
from parlord.core import Limits  # noqa: E402

REFUSED = T("ERROR", "REFUSED", inputcheck.REFUSAL)


class Replaced(unittest.TestCase):
    """Each test puts the built-in function back."""

    def setUp(self):
        self.addCleanup(setattr, inputcheck, "assess_user_input", inputcheck.BUILT_IN)
        self.addCleanup(setattr, inputcheck, "failures", inputcheck.failures)
        inputcheck.failures = inputcheck.FailureReports()
        self.told = []
        inputcheck.failures.notify = lambda why, count: self.told.append((why, count))
        self.lines = []

    def use(self, fn):
        inputcheck.assess_user_input = fn

    def ask(self, kind="machine", text="Apple IIe"):
        return inputcheck.assess(kind, text, self.lines.append)


class TheDefault(unittest.TestCase):
    def test_a_machine_is_at_most_40_printable_ascii_characters(self):
        for text in ("Apple IIe", "a", "x" * 40, "Mac Plus, System 6", "~ and space"):
            self.assertTrue(inputcheck.default_assess_user_input("machine", text), text)
        for text in ("x" * 41, "caf\u00e9", "tab\there", "line\nbreak", "bell\x07", "\u30de\u30c3\u30af"):
            self.assertFalse(inputcheck.default_assess_user_input("machine", text), repr(text))

    def test_the_limit_is_the_stored_limit(self):
        self.assertEqual(inputcheck.MACHINE_MOST, Limits.claim_len)

    def test_other_types_are_accepted(self):
        for kind in ("name", "motd", "anything"):
            self.assertTrue(inputcheck.default_assess_user_input(kind, "x" * 500), kind)

    def test_the_built_in_hook_is_the_default_check(self):
        self.assertTrue(inputcheck.assess_user_input("machine", "Apple IIe"))
        self.assertFalse(inputcheck.assess_user_input("machine", "x" * 41))

    def test_check_uses_it_without_any_provider(self):
        inputs = inputcheck.Inputs()
        self.assertTrue(inputs.check("machine", "Apple IIe"))
        self.assertFalse(inputs.check("machine", "x" * 41))
        self.assertTrue(inputs.check("name", "ann"))


class AReplacement(Replaced):
    def test_it_gets_the_type_and_the_text_and_decides(self):
        seen = []

        def hook(kind, text):
            seen.append((kind, text))
            return "bad" not in text
        self.use(hook)
        self.assertTrue(self.ask("name", "ann"))
        self.assertFalse(self.ask("machine", "a bad one"))
        self.assertEqual(seen, [("name", "ann"), ("machine", "a bad one")])
        self.assertEqual(self.lines, [])

    def test_only_false_refuses(self):
        for result in (True, None, 1, "no", 0.0):
            self.use(lambda kind, text, r=result: r)
            self.assertTrue(self.ask(), result)
        self.use(lambda kind, text: False)
        self.assertFalse(self.ask())

    def test_a_replacement_can_start_with_the_default_check(self):
        def hook(kind, text):
            return inputcheck.default_assess_user_input(kind, text) and "zork" not in text
        self.use(hook)
        self.assertFalse(self.ask("machine", "x" * 41))
        self.assertFalse(self.ask("machine", "a zork"))
        self.assertTrue(self.ask("machine", "Apple IIe"))

    def test_an_exception_refuses_the_text_and_is_logged_each_time_without_the_text(self):
        def hook(kind, text):
            raise ValueError("secret " + text)
        self.use(hook)
        self.assertFalse(self.ask("machine", "my-secret-text"))
        self.assertFalse(self.ask("machine", "my-secret-text"))
        self.assertEqual(len(self.lines), 2)
        for line in self.lines:
            self.assertIn("failed (error), so the text is refused", line)
            self.assertNotIn("secret", line)
        self.assertEqual(self.told, [("error", 1)])

    def test_a_slow_function_is_waited_for_only_so_long_and_its_text_is_refused(self):
        release = threading.Event()
        self.addCleanup(release.set)
        self.use(lambda kind, text: release.wait(10) or True)
        with mock.patch.object(inputcheck, "ASSESS_SECS", 0.2):
            start = time.monotonic()
            self.assertFalse(self.ask())
            self.assertLess(time.monotonic() - start, 2)
        self.assertEqual(len(self.lines), 1)
        self.assertIn("failed (timeout)", self.lines[0])
        self.assertNotIn("Apple", self.lines[0])
        self.assertEqual(self.told, [("timeout", 1)])

    def test_when_every_place_is_taken_the_text_is_refused_at_once(self):
        release = threading.Event()
        self.addCleanup(release.set)
        self.use(lambda kind, text: release.wait(10) or True)
        with mock.patch.object(inputcheck, "ASSESS_SECS", 0.05):
            for _ in range(inputcheck.ASSESS_BUSY):
                self.assertFalse(self.ask())
            self.lines.clear()
            start = time.monotonic()
            self.assertFalse(self.ask())
            self.assertLess(time.monotonic() - start, 0.04)
        self.assertIn("failed (busy)", self.lines[-1])
        self.assertIn(("busy", 1), self.told)

    def test_a_function_reports_its_own_failure_and_the_operator_is_told_once_an_hour_with_a_count(self):
        clock = [1000.0]
        inputcheck.failures = inputcheck.FailureReports(lambda: clock[0])
        inputcheck.failures.notify = lambda why, count: self.told.append((why, count))

        def hook(kind, text):
            inputcheck.assess_failed("Rate limit!")
            return False
        self.use(hook)
        for _ in range(5):
            self.assertFalse(self.ask())
        self.assertEqual(self.told, [("rate limit", 1)])            # the first at once, the rest counted
        inputcheck.failures.flush()
        self.assertEqual(self.told, [("rate limit", 1)])
        clock[0] += 3599
        inputcheck.failures.flush()
        self.assertEqual(len(self.told), 1)
        clock[0] += 2
        inputcheck.failures.flush()                                 # an hour after the telling, with the count since
        self.assertEqual(self.told, [("rate limit", 1), ("rate limit", 4)])
        clock[0] += 7200
        inputcheck.failures.flush()
        self.assertEqual(len(self.told), 2)                         # nothing new, nothing told
        self.assertFalse(self.ask())
        self.assertEqual(self.told[-1], ("rate limit", 1))

    def test_each_reason_has_its_own_hour(self):
        for why in ("timeout", "http error", "bad answer", "timeout", "http error"):
            inputcheck.assess_failed(why)
        self.assertEqual(self.told, [("timeout", 1), ("http error", 1), ("bad answer", 1)])

    def test_the_reasons_are_kept_few_and_short(self):
        for i in range(30):
            inputcheck.assess_failed("reason %d" % i)
        self.assertEqual(len(inputcheck.failures.counts), 21)       # 20 reasons and "other"
        inputcheck.assess_failed("x" * 100)
        self.assertTrue(all(len(w) <= 24 for w in inputcheck.failures.counts))

    def test_a_broken_notify_does_not_break_the_check(self):
        def broken(why, count):
            raise RuntimeError("no")
        inputcheck.failures.notify = broken
        self.use(lambda kind, text: 1 / 0)
        self.assertFalse(self.ask())

    def test_a_place_is_free_again_when_the_function_returns(self):
        self.use(lambda kind, text: True)
        for _ in range(inputcheck.ASSESS_BUSY * 3):
            self.assertTrue(self.ask())
        self.assertEqual(self.lines, [])

    def test_a_refusal_is_counted_by_kind_and_so_is_a_failure(self):
        counted = []
        inputs = inputcheck.Inputs(counted.append)
        self.use(lambda kind, text: kind != "machine")
        self.assertTrue(inputs.check("name", "ann"))
        self.assertFalse(inputs.check("machine", "Apple IIe"))
        self.assertEqual(counted, ["machine"])
        self.use(lambda kind, text: 1 / 0)
        self.assertFalse(inputs.check("name", "ann"))
        self.assertEqual(counted, ["machine", "name"])

    def test_the_providers_ask_first(self):
        asked = []
        self.use(lambda kind, text: asked.append(text) or True)

        class No:
            def refuses(self, kind, text):
                return True
        inputs = inputcheck.Inputs()
        inputs.add(No())
        self.assertFalse(inputs.check("name", "ann"))
        self.assertEqual(asked, [])


class TheFile(Replaced):
    def setUp(self):
        super().setUp()
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, True)

    def write(self, text, name="_assess.py"):
        path = os.path.join(self.dir, name)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        return path

    def test_a_file_replaces_the_function(self):
        path = self.write("def assess_user_input(field_type, input_value):\n    return input_value != 'no'\n")
        self.assertTrue(inputcheck.load_assessor(path, self.lines.append))
        self.assertFalse(inputcheck.assess("machine", "no"))
        self.assertTrue(inputcheck.assess("machine", "yes"))
        self.assertIn("replaced", self.lines[0])

    def test_no_path_changes_nothing(self):
        self.assertFalse(inputcheck.load_assessor(None, self.lines.append))
        self.assertFalse(inputcheck.load_assessor("", self.lines.append))
        self.assertIs(inputcheck.assess_user_input, inputcheck.BUILT_IN)
        self.assertEqual(self.lines, [])

    def test_a_file_that_does_not_work_leaves_the_default_and_is_named_in_the_log(self):
        cases = (self.write("def other():\n    pass\n", "none.py"), self.write("def (:\n", "syntax.py"),
                 self.write("assess_user_input = 5\n", "notfn.py"), self.write("raise RuntimeError('x')\n", "boom.py"),
                 os.path.join(self.dir, "missing.py"))
        for path in cases:
            self.lines.clear()
            self.assertFalse(inputcheck.load_assessor(path, self.lines.append), path)
            self.assertIs(inputcheck.assess_user_input, inputcheck.BUILT_IN)
            self.assertEqual(len(self.lines), 1)
            self.assertIn(path, self.lines[0])
            self.assertIn("only the default check runs", self.lines[0])


class AtTheCore(RigCase):
    """The core calls the hook for sign-up names and for PROFILE SET machine."""

    def setUp(self):
        super().setUp()
        self.addCleanup(setattr, inputcheck, "assess_user_input", inputcheck.BUILT_IN)
        self.addCleanup(setattr, inputcheck, "failures", inputcheck.failures)
        inputcheck.failures = inputcheck.FailureReports()
        self.calls = []

        def hook(kind, text):
            self.calls.append((kind, text))
            return "zork" not in text
        inputcheck.assess_user_input = hook

    async def test_sign_up_asks_about_the_name_and_refuses_one_it_does_not_accept(self):
        for signin, signup in (("none", None), ("password", "email")):
            srv = server(signin, signup)
            self.calls.clear()
            self.assertEqual(await say(srv, public(), "REGISTER", "xzorkx"), REFUSED)
            self.assertIsNone(srv.accounts.player("xzorkx"))
            self.assertIn(("name", "xzorkx"), self.calls)

    async def test_a_name_the_hook_accepts_signs_up(self):
        srv = server("none")
        self.assertEqual(await say(srv, public(), "REGISTER", "ann"), T("OK", "-"))
        self.assertIsNotNone(srv.accounts.player("ann"))

    async def test_a_name_that_breaks_the_rules_never_reaches_the_hook(self):
        srv = server("none")
        self.assertEqual((await say(srv, public(), "REGISTER", "1234")).split("\t")[:2], ["ERROR", "NAMERULE"])
        self.assertEqual((await say(srv, public(), "REGISTER", "admin")).split("\t")[:2], ["ERROR", "RESERVED"])
        self.assertEqual(self.calls, [])

    async def test_profile_set_machine_asks_the_hook_and_keeps_an_accepted_line(self):
        rig = await self.start()
        ann = await rig.player("ann")
        self.calls.clear()
        self.assertEqual(await ann.req("PROFILE", "SET", "machine", "Apple IIe"), ["OK"])
        self.assertEqual(rig.srv.store.profile_machine("ann"), "Apple IIe")
        self.assertEqual(self.calls, [("machine", "Apple IIe")])

    async def test_profile_set_machine_refuses_with_the_one_sentence_and_keeps_the_old_line(self):
        rig = await self.start()
        ann = await rig.player("ann")
        await ann.ok("PROFILE", "SET", "machine", "Apple IIe")
        self.assertEqual(await ann.req("PROFILE", "SET", "machine", "a zork box"), [REFUSED])
        self.assertEqual(rig.srv.store.profile_machine("ann"), "Apple IIe")

    async def test_a_long_line_is_cut_at_40_as_before_and_the_hook_sees_the_cut_text(self):
        rig = await self.start()
        ann = await rig.player("ann")
        self.calls.clear()
        self.assertEqual(await ann.req("PROFILE", "SET", "machine", "m" * 60), ["OK"])
        self.assertEqual(rig.srv.store.profile_machine("ann"), "m" * 40)
        self.assertEqual(self.calls, [("machine", "m" * 40)])

    async def test_the_built_in_hook_accepts_what_the_core_keeps(self):
        inputcheck.assess_user_input = inputcheck.BUILT_IN
        rig = await self.start()
        ann = await rig.player("ann")
        self.assertEqual(await ann.req("PROFILE", "SET", "machine", "x" * 60), ["OK"])
        self.assertEqual(rig.srv.store.profile_machine("ann"), "x" * 40)

    async def test_the_text_is_cleaned_before_the_hook_sees_it_and_is_what_is_kept(self):
        rig = await self.start()
        ann = await rig.player("ann")
        self.calls.clear()
        await ann.ok("PROFILE", "SET", "machine", "  Mac   Plus  SE ")
        self.assertEqual(self.calls, [("machine", "Mac Plus SE")])
        self.assertEqual(rig.srv.store.profile_machine("ann"), "Mac Plus SE")

    async def test_clearing_the_line_asks_nobody(self):
        rig = await self.start()
        ann = await rig.player("ann")
        await ann.ok("PROFILE", "SET", "machine", "Apple IIe")
        self.calls.clear()
        self.assertEqual(await ann.req("PROFILE", "SET", "machine"), ["OK"])
        self.assertEqual(await ann.req("PROFILE", "SET", "machine", "   "), ["OK"])
        self.assertEqual(rig.srv.store.profile_machine("ann"), "")
        self.assertEqual(self.calls, [])

    async def test_a_failing_hook_refuses_with_the_one_sentence_and_the_operator_is_told(self):
        rig = await self.start()
        ann = await rig.player("ann")
        inputcheck.assess_user_input = lambda kind, text: 1 / 0
        now = []
        rig.srv.alerts.event = lambda *a, **k: now.append((a, k))
        events = []
        rig.srv.analytics.report = lambda name, **props: events.append((name, props))
        self.assertEqual(await ann.req("PROFILE", "SET", "machine", "Apple IIe"), [REFUSED])
        self.assertEqual(await ann.req("PROFILE", "SET", "machine", "Mac Plus"), [REFUSED])
        self.assertEqual(rig.srv.store.profile_machine("ann"), "")
        self.assertEqual(events, [("input.check_failed", {"reason": "error", "count": 1})])
        self.assertEqual(len(now), 1)
        name, sentence, subject, key = now[0][0]
        self.assertEqual((name, key), ("input.check_failed", "error"))
        self.assertIn("1 input was refused", sentence)
        for text in (sentence, subject):
            self.assertNotIn("Apple", text)
            self.assertNotIn("Mac Plus", text)
        self.assertEqual(await say(rig.srv, public(), "REGISTER", "bob"), REFUSED)

    async def test_the_count_is_told_by_the_sweep_after_an_hour(self):
        rig = await self.start()
        ann = await rig.player("ann")
        clock = [5000.0]
        inputcheck.failures = inputcheck.FailureReports(lambda: clock[0])
        inputcheck.failures.notify = rig.srv.input_check_failed
        inputcheck.assess_user_input = lambda kind, text: 1 / 0
        events = []
        rig.srv.analytics.report = lambda name, **props: events.append((name, props))
        for _ in range(4):
            await ann.req("PROFILE", "SET", "machine", "Apple IIe")
        clock[0] += 3601
        await rig.srv.sweep()
        self.assertEqual([e[1]["count"] for e in events if e[0] == "input.check_failed"], [1, 3])

    async def test_a_slow_hook_does_not_stop_the_other_players(self):
        release = threading.Event()
        self.addCleanup(release.set)
        rig = await self.start()
        ann, bob = await rig.player("ann"), await rig.player("bob")
        inputcheck.assess_user_input = lambda kind, text: release.wait(10) and False
        import asyncio
        with mock.patch.object(inputcheck, "ASSESS_SECS", 0.6):
            slow = asyncio.ensure_future(ann.req("PROFILE", "SET", "machine", "Apple IIe"))
            await asyncio.sleep(0.1)
            start = time.monotonic()
            self.assertEqual((await bob.req("PROFILE"))[-1], "OK")
            self.assertLess(time.monotonic() - start, 0.3)
            self.assertEqual(await slow, [REFUSED])        # no answer in time, so the line is refused

    async def test_a_report_never_goes_through_the_hook(self):
        rig = await self.start()
        ann, _ = await rig.player("ann"), await rig.player("bob")
        inputcheck.assess_user_input = lambda kind, text: self.calls.append((kind, text)) or False     # refuses all
        self.calls.clear()
        self.assertEqual(await ann.req("REPORTTEXT", "and more of the reason"), ["OK"])
        self.assertEqual(await ann.req("REPORT", "-", "", "a reason with zork in it", "illegal"), ["OK"])
        self.assertEqual(await ann.req("REPORT", "-", "bob", "caf zork", ""), ["OK"])
        self.assertEqual(self.calls, [])
        self.assertEqual(len(rig.srv.store.reports(10)), 2)

    async def test_the_refusal_is_in_the_daily_counts_by_kind(self):
        rig = await self.start()
        ann = await rig.player("ann")
        await ann.req("PROFILE", "SET", "machine", "a zork box")
        self.assertEqual(rig.srv.alerts.day["refused"], {"machine": 1})


if __name__ == "__main__":
    unittest.main()
