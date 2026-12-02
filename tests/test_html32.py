"""The markup rules (tests/html32.py, docs/site.md, Markup beyond HTML 3.2): the list of what the pages add to
HTML 3.2 is short and fixed, and the checker that holds every page to the rules finds each way of breaking them.

    python3 -m unittest discover -s tests -p "test_html32.py"
"""
import os
import unittest

from html32 import ALLOWED, EXTENSIONS, HTML32, problems
from test_core import ROOT

PAGE = ('<!DOCTYPE HTML PUBLIC "-//W3C//DTD HTML 3.2 Final//EN">\n<html lang="en">\n<head><title>t</title></head>\n'
        '<body>%s</body>\n</html>\n')


def check(body):
    return problems(PAGE % body)


class Allowlist(unittest.TestCase):
    def test_the_additions_are_this_list_and_no_more(self):
        """Each addition to HTML 3.2 is an element or attribute an old browser skips. A new one is a decision:
        it changes this list, and docs/site.md, in the same change."""
        self.assertEqual(EXTENSIONS, {
            "html": {"lang"}, "label": {"for"}, "input": {"id", "title", "autocomplete"}, "select": {"id", "title"},
            "textarea": {"id", "title"}, "th": {"scope"}, "table": {"summary"}})

    def test_nothing_from_html_4_or_5_or_aria(self):
        for tag in ("div", "span", "main", "nav", "header", "footer", "section", "article", "aside", "fieldset",
                    "legend", "button", "thead", "tbody", "caption", "abbr", "video", "svg"):
            self.assertNotIn(tag, ALLOWED)
        for tag, attrs in ALLOWED.items():
            for name in attrs:
                self.assertFalse(name.startswith(("aria-", "data-", "on")), (tag, name))
                self.assertNotIn(name, ("role", "class", "style", "tabindex", "accesskey", "headers"), (tag, name))

    def test_the_additions_are_not_in_html_32(self):
        for tag, attrs in EXTENSIONS.items():
            self.assertFalse(attrs & HTML32.get(tag, set()), tag)

    def test_the_site_docs_name_each_addition(self):
        with open(os.path.join(ROOT, "docs", "site.md"), encoding="utf-8") as f:
            text = f.read()
        self.assertIn("Markup beyond HTML 3.2", text)
        for words in ('`lang="en"`', "`<label for>`", "`id`", "`title`", "`scope`", "`summary`", "`autocomplete`"):
            self.assertIn(words, text)


class Rules(unittest.TestCase):
    def test_a_page_that_keeps_them(self):
        self.assertEqual(check(
            '<form><label for="a">Name</label> <input name="n" id="a" title="Your name"> '
            '<select name="s" id="b" title="Pick one"><option>x</select><label for="b">Pick</label>'
            '<input type="hidden" name="h" value="1"><input type="submit" value="Go"></form>'
            '<table summary="Things."><tr><th scope="col">A</th></tr><tr><td>1</td></tr></table>'
            '<img src="x.gif" alt=""><map name="m"><area href="/x" alt="a1"></map>'), [])

    def test_the_language(self):
        self.assertEqual(problems("<html><body></body></html>"), ['<html> without lang="en"'])
        self.assertEqual(problems('<html lang="fr"><body></body></html>'), ['<html> without lang="en"'])

    def test_a_field_needs_an_id_a_title_and_one_label(self):
        self.assertEqual(check('<input name="n">'), ["<input n> without id", "<input n> without title"])
        self.assertEqual(check('<input name="n" id="a" title="t">'), ["id a has 0 labels"])
        self.assertEqual(check('<input name="n" id="a" title="t"><label for="a">x</label><label for="a">y</label>'),
                         ["id a has 2 labels"])
        self.assertEqual(check('<label for="z">x</label>'), ["label for z names no field"])
        self.assertEqual(check('<select name="s" title="t"></select>'), ["<select s> without id"])
        self.assertEqual(check('<textarea name="t" id="a"></textarea><label for="a">x</label>'),
                         ["<textarea t> without title"])
        self.assertEqual(check('<input name="a" id="x" title="t"><input name="b" id="x" title="t">'
                               '<label for="x">x</label>'), ["<input b> repeats id x"])

    def test_buttons_and_hidden_fields_need_none(self):
        self.assertEqual(check('<input type="hidden" name="h"><input type="submit" value="Go">'
                               '<input type="button" value="B"><input type="reset">'), [])

    def test_a_checkbox_and_a_radio_are_fields(self):
        self.assertEqual(check('<input type="checkbox" name="c">'),
                         ["<input c> without id", "<input c> without title"])
        self.assertEqual(check('<input type="radio" name="r" id="r1" title="t">'), ["id r1 has 0 labels"])

    def test_header_cells_have_a_scope_and_their_table_a_summary(self):
        self.assertEqual(check('<table summary="s"><tr><th>A</th></tr></table>'), ["<th> without scope"])
        self.assertEqual(check('<table><tr><th scope="col">A</th></tr></table>'),
                         ["a table with header cells and no summary"])
        self.assertEqual(check('<table><tr><td>layout</td></tr></table>'), [])         # a layout table needs neither
        self.assertEqual(check('<table summary="s"><tr><th scope="row">A</th><td>'
                               '<table><tr><td>inner layout</td></tr></table></td></tr></table>'), [])
        self.assertEqual(check('<table><tr><td><table summary="s"><tr><th scope="col">A</th></tr></table>'
                               '</td></tr></table>'), [])

    def test_autocomplete_has_four_values_each_on_its_own_kind_of_box(self):
        box = '<input name="n" id="a" title="t"%s><label for="a">x</label>'
        pw = '<input type="password" name="n" id="a" title="t"%s><label for="a">x</label>'
        self.assertEqual(check(box % ' autocomplete="username"'), [])
        self.assertEqual(check(box % ' autocomplete="email"'), [])
        self.assertEqual(check(pw % ' autocomplete="current-password"'), [])
        self.assertEqual(check(pw % ' autocomplete="new-password"'), [])
        for bad in ("name", "off", "on", "one-time-code", "given-name", "username "):
            self.assertEqual(check(box % (' autocomplete="%s"' % bad)),
                             ["<input n> has autocomplete=%s" % bad], bad)
            self.assertEqual(check(pw % (' autocomplete="%s"' % bad)),
                             ["<input n> has autocomplete=%s" % bad], bad)
        # a value on the wrong kind of box
        self.assertEqual(check(box % ' autocomplete="new-password"'), ["<input n> has autocomplete=new-password"])
        self.assertEqual(check(pw % ' autocomplete="username"'), ["<input n> has autocomplete=username"])
        self.assertEqual(check(pw % ' autocomplete="email"'), ["<input n> has autocomplete=email"])
        self.assertEqual(check('<input type="checkbox" name="n" id="a" title="t" autocomplete="username">'
                               '<label for="a">x</label>'), ["<input n> has autocomplete=username"])
        # any other element
        self.assertEqual(check('<select name="s" id="a" title="t" autocomplete="username"></select>'
                               '<label for="a">x</label>'), ["<select s> has autocomplete=username"])
        self.assertEqual(check('<textarea name="s" id="a" title="t" autocomplete="username"></textarea>'
                               '<label for="a">x</label>'), ["<textarea s> has autocomplete=username"])

    def test_pictures_and_areas_have_alt(self):
        self.assertEqual(check('<img src="x.gif">'), ["<img x.gif> without alt"])
        self.assertEqual(check('<map name="m"><area href="/x"></map>'), ["<area /x> without alt"])


if __name__ == "__main__":
    unittest.main()
