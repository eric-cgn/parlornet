"""docs/pnp.md, the protocol guide: every sample session in it is replayed against a fresh server and
must match line for line. tools/pnp_examples.py wrote them. A block writes each TAB as ^I, and the replay
reads it back as a TAB. A placeholder such as <secs> matches any one word. Run tools/pnp_examples.py to record
the samples again after a change to the server or a game."""
import asyncio
import os
import re
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
sys.path.insert(0, ROOT)
import pnp_examples as P  # noqa: E402


def doc_blocks():
    with open(P.DOC, encoding="utf-8") as f:
        return P.blocks(f.read())


class Samples(unittest.TestCase):
    def test_every_block_has_a_scenario_and_every_scenario_a_block(self):
        blocks = doc_blocks()
        self.assertEqual(sorted(blocks), sorted(P.SCENARIOS))
        for name, lines in blocks.items():
            self.assertTrue(lines, "%s: empty; run tools/pnp_examples.py" % name)
            for l in lines:
                if not l.startswith("#"):
                    self.assertRegex(l, r"^[A-Z][<>] ", name)
                    self.assertLessEqual(P.line_length(l[3:]), P.MAXLINE, l)     # 80 bytes with CR LF, a TAB is one
                    self.assertNotIn("\t", l, "a block writes a TAB as ^I")
                    self.assertFalse(l.endswith(P.NOTATION), "a trailing empty field is no field: " + l)

    def test_samples_replay(self):
        from parlord import frontends
        for name, lines in doc_blocks().items():
            if P.SCENARIOS[name].get("ext") and not frontends.supported():
                continue                                        # the extension channel needs Python 3.13
            with self.subTest(sample=name):
                problems = asyncio.run(P.replay(name, lines))
                self.assertEqual(problems, [])

    def test_replay_notices_a_changed_line(self):
        lines = doc_blocks()["errors"]
        changed = [l.replace("no such table", "no table") for l in lines]
        problems = asyncio.run(P.replay("errors", changed))
        self.assertEqual(len(problems), 1)
        self.assertIn("no such table", problems[0])

    def test_no_real_credentials(self):
        """Only the made-up passwords and example.org addresses appear in the samples."""
        text = "\n".join(l for lines in doc_blocks().values() for l in lines)
        allowed = ("short", "reset", "<mailed>", "y", "n", "swordfish 1996", P.PASSWORD, P.NEW_PASSWORD)
        for l in text.split("\n"):
            fields = P.unwritten(l[3:] if l[1:2] in "<>" else l).split("\t")
            if fields[0] == "ANSWER" and len(fields) > 2 and fields[1] in ("password", "confirm", "current"):
                self.assertIn(fields[2], allowed, l)
            for f in fields:
                if f.startswith("password="):
                    self.assertIn(f[len("password="):], allowed, l)
            for f in fields:
                if re.search(r"\w@\w", f):         # an address (a read word such as @6 starts its field)
                    self.assertRegex(f, r"@example\.org", l)

    def test_passwords_fit_the_rule(self):
        """The made-up passwords that sign in are 8 to 28 characters."""
        for pw in (P.PASSWORD, P.NEW_PASSWORD):
            self.assertTrue(8 <= len(pw) <= 28, pw)

    def test_the_tab_notation_round_trips(self):
        self.assertEqual(P.unwritten("MOVE^I1^Id3"), "MOVE\t1\td3")
        self.assertEqual(P.written("MOVE\t1\td3"), "MOVE^I1^Id3")
        self.assertEqual(P.line_length("MOVE^I1^Id3"), len("MOVE 1 d3"))


class Served(unittest.TestCase):
    def test_the_docs_site_has_the_guide(self):
        from docsite import build
        self.assertIn("/docs/pnp.html", build.doc_files())
        self.assertIn('href="docs/pnp.html"', build.relativize("docs.html", build.docs_index(build.doc_files())))
        from adapters.mdhtml import to_html
        with open(P.DOC, encoding="utf-8") as f:
            html = to_html(f.read())
        self.assertIn("<pre>", html)
        self.assertNotIn("&#x", html)
        self.assertIn('<a name="part-2-the-games">', html)

    def test_linked_from_readme_and_protocol(self):
        for doc in ("README.md", os.path.join("docs", "protocol.md")):
            with open(os.path.join(ROOT, doc), encoding="utf-8") as f:
                self.assertTrue("pnp.md" in f.read(), doc)


if __name__ == "__main__":
    unittest.main()
