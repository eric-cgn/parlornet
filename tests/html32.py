"""The markup the site's pages may use, in one place: HTML 3.2, the few additions below it, and the rules the
pages keep for screen readers and keyboards (docs/site.md, Rules the pages keep).

tests/test_site.py (the game server's pages), tests/test_docs_site.py and the other page tests check every page
against ALLOWED and with problems(). A page that needs a tag or an attribute outside both lists fails until
the list says why it is harmless: every addition is a word an old browser skips, so it still shows the content.
"""
from html.parser import HTMLParser

# HTML 3.2's elements and attributes, plus BGCOLOR on TR, TD and TH (and on TABLE, which only a game's own board
# markup uses) and FONT FACE and COLOR, which the site's look depends on. The old browsers know all of these.
COMMON_CELL = {"bgcolor", "align", "valign", "width", "height", "colspan", "rowspan", "nowrap"}
HTML32 = {
    "html": set(), "head": set(), "title": set(), "meta": {"http-equiv", "content"},
    "script": {"language"},
    "body": {"bgcolor", "text", "link", "vlink", "alink"},
    "h1": {"align"}, "h2": {"align"}, "h3": {"align"}, "h4": {"align"}, "h5": {"align"}, "h6": {"align"},
    "p": {"align"}, "br": {"clear"}, "hr": {"size", "width", "noshade", "align"}, "center": set(),
    "pre": {"width"}, "dl": {"compact"}, "dt": set(), "dd": set(), "ul": {"type", "compact"},
    "ol": {"type", "start", "compact"}, "li": {"type", "value"},
    "a": {"href", "name"}, "img": {"src", "alt", "width", "height", "border", "align", "ismap", "usemap",
                                   "hspace", "vspace"},
    "map": {"name"}, "area": {"shape", "coords", "href", "alt", "nohref"},
    "table": {"width", "border", "cellpadding", "cellspacing", "align", "bgcolor"},
    "tr": {"bgcolor", "align", "valign"}, "td": COMMON_CELL, "th": COMMON_CELL,
    "font": {"size", "color", "face"},
    "b": set(), "i": set(), "u": set(), "tt": set(), "em": set(), "strong": set(), "code": set(),
    "small": set(), "big": set(), "sub": set(), "sup": set(),
    "form": {"action", "method"}, "input": {"type", "name", "value", "size", "maxlength", "checked"},
    "select": {"name", "size"}, "option": {"value", "selected"}, "textarea": {"name", "rows", "cols"},
}

# What the site adds to HTML 3.2, each an element or attribute that an old browser skips without a change to
# what it shows. Nothing else is allowed: no ARIA attributes, no HTML 5 elements.
EXTENSIONS = {
    "html": {"lang"},                                   # the page's language, for a screen reader's voice
    "label": {"for"},                                   # the name of a form field: an unknown tag, its text shows
    "input": {"id", "title", "autocomplete"},           # the field LABEL's FOR points at, its description, and
                                                        # (AUTOCOMPLETE_VALUES) what a browser may fill in
    "select": {"id", "title"},
    "textarea": {"id", "title"},
    "th": {"scope"},                                 # which cells a header cell heads
    "table": {"summary"},                               # what a table of data holds
}
# The only values AUTOCOMPLETE may have, each on one kind of field: a text box takes username or email, a password
# box current-password or new-password. A later HTML version has the attribute; an old browser ignores it.
AUTOCOMPLETE_VALUES = {"username": "text", "email": "text", "current-password": "password", "new-password": "password"}
ALLOWED = {tag: HTML32.get(tag, set()) | EXTENSIONS.get(tag, set()) for tag in {*HTML32, *EXTENSIONS}}

FIELDS = ("input", "select", "textarea")
NOT_FIELDS = ("hidden", "submit", "button", "reset", "image")    # inputs that need no label: their value is the name


class Reader(HTMLParser):
    """Reads a page for problems(): the markup rules for screen readers and keyboards."""

    def __init__(self):
        super().__init__(convert_charrefs=False)
        self.out, self.ids, self.labels, self.tables, self.html = [], {}, [], [], None

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if self.html is None:
            self.html = (tag, a)
        if tag == "table":
            self.tables.append([False, "summary" in a])
        elif tag == "th":
            if a.get("scope") not in ("col", "row", "colgroup", "rowgroup"):
                self.out.append("<th> without scope")
            if self.tables:
                self.tables[-1][0] = True
        elif tag in ("img", "area") and "alt" not in a:
            self.out.append("<%s %s> without alt" % (tag, a.get("src") or a.get("href")))
        elif tag == "label":
            self.labels.append(a.get("for"))
        if "autocomplete" in a:
            kind = AUTOCOMPLETE_VALUES.get(a["autocomplete"])
            if tag != "input" or kind is None or a.get("type", "text").lower() != kind:
                self.out.append("<%s %s> has autocomplete=%s" % (tag, a.get("name"), a["autocomplete"]))
        if tag in FIELDS and not (tag == "input" and a.get("type", "text").lower() in NOT_FIELDS):
            what = "<%s %s>" % (tag, a.get("name"))
            if not a.get("id"):
                self.out.append(what + " without id")
            else:
                if a["id"] in self.ids:
                    self.out.append(what + " repeats id " + a["id"])
                self.ids[a["id"]] = a
            if not a.get("title"):
                self.out.append(what + " without title")

    def handle_endtag(self, tag):
        if tag == "table" and self.tables:
            has_th, has_summary = self.tables.pop()
            if has_th and not has_summary:
                self.out.append("a table with header cells and no summary")


def problems(page):
    """What is wrong with a page, for a screen reader or a keyboard: it has a language, every form field has an
    ID, a TITLE and one LABEL whose FOR is that ID, every header cell has a SCOPE, every table with header cells has
    a SUMMARY, and every picture and map area has an ALT, and AUTOCOMPLETE appears only as username or email on a text box or as
    current-password or new-password on a password box. -> a list of sentences, empty for a page that keeps
    the rules."""
    r = Reader()
    r.feed(page)
    r.close()
    out = r.out
    if not r.html or r.html[0] != "html" or r.html[1].get("lang") != "en":
        out.append('<html> without lang="en"')
    for field_id in r.ids:
        if r.labels.count(field_id) != 1:
            out.append("id %s has %d labels" % (field_id, r.labels.count(field_id)))
    for target in r.labels:
        if target not in r.ids:
            out.append("label for %s names no field" % target)
    return out
