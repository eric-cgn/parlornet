"""The agreement step of sign-up (docs/accounts.md, The agreement step).

During sign-up, after the other questions and before the account is made, the server asks one text
question, and the only answer that agrees is the word yes. It asks when the site has a terms and privacy page, or when signup.min_age is 13, 16 or 18. The
wording is fixed. It is the one table below, keyed by language, and the operator picks only the age. The
table is the only place these words are written, so another language is one more entry in TEXTS and a
change of LANGUAGE.
"""
import os
import sys

AGES = (0, 13, 16, 18)          # signup.min_age: 0 asks nothing about age
KEY = "signup.min_age"
ENV = "PARLOR_SIGNUP_MIN_AGE"
LANGUAGE = "en"

# Each template has the lines shown before the question, the web form's box words and, for the two that
# name the terms page, the line that leads to its address. Every line is at most 38 characters, so it fits
# a 40-column screen, and the address goes on a line of its own, last, after "where". A template is at most
# four lines, so the five that RSCARDS shows on its sign-in screen are enough. {age} is the number. The
# question's label is the same for all three. A connection that asked for pages (PAGE) and a server that has
# the terms page's text get the label that offers the answer show.
TEXTS = {
    "en": {
        "age_terms": {"lines": ["You must be {age} or older and agree",
                                "to the terms and privacy statement."],
                      "where": "You can read them at:",
                      "box": "I am {age} or older and agree to the terms"},
        "terms": {"lines": ["You must agree to the terms and",
                            "privacy statement."],
                  "where": "You can read them at:",
                  "box": "I agree to the terms"},
        "age": {"lines": ["You must be {age} or older."],
                "box": "I am {age} or older"},
        "label": "Type yes to agree to the terms",
        "label_show": "Type yes to agree to the terms or show",
        "declined": "No account was made. An account needs the answer yes.",
        "unanswered": "No account was made. The question needs the answer yes.",
        "cannot": "To create an account, sign up on the web or by telnet first.",
        "unchecked": "Check the box to create an account.",
    },
}
_warned = set()


def text(key, lang=None):
    return TEXTS[lang or LANGUAGE][key]


def min_age(settings):
    """The setting signup.min_age (the admin menus, the settings file, then PARLOR_SIGNUP_MIN_AGE) as 0, 13,
    16 or 18. Any other value is ignored, with a line in the log, and 0 holds."""
    v = settings.get(KEY)
    if v is None:
        v = os.environ.get(ENV, "")
    v = (v or "").strip()
    if v in ("", "0"):
        return 0
    if v.isdigit() and int(v) in AGES:
        return int(v)
    if v not in _warned:
        _warned.add(v)
        print("agreement: %s is %r, which is not one of %s; no age is asked for"
              % (KEY, v, ", ".join(str(a) for a in AGES)), file=sys.stderr, flush=True)
    return 0


class Agreement:
    """What the question is, for a server with an age, a terms page or both. address: the terms page's address
    ("" when the server has none to give). hash: a short hash of the page's text (what the player agreed to)."""

    def __init__(self, age=0, terms=False, address="", hash="", lang=None, text=None):
        self.age, self.terms, self.address, self.hash = age, terms, address, hash
        self.lang = lang
        self.text = text        # a function that gives the terms page's lines, or None when the core has none

    @property
    def kind(self):
        return "age_terms" if self.age and self.terms else "terms" if self.terms else "age"

    def fill(self, template):
        return template.format(age=self.age)

    @property
    def lines(self):
        """The lines shown before the question. With a terms page and an address, the last line is the
        address alone."""
        t = text(self.kind, self.lang)
        out = [self.fill(l) for l in t["lines"]]
        if self.address and "where" in t:
            out += [t["where"], self.address]
        return out

    @property
    def can_show(self):
        """True when the player may answer show: the server has a terms page and the text of it to send."""
        return self.terms and self.text is not None

    def shown(self):
        """The terms page as lines (at most 73 characters each), for the answer show."""
        return self.text() if self.can_show else []

    def label_for(self, pages=False):
        """The question's label. With pages (the connection reads a long text a page at a time: it sent PAGE
        with a size, or declared more with CAN) and the terms page's text to send, it offers the answer show."""
        return text("label_show" if pages and self.can_show else "label", self.lang)

    @property
    def label(self):
        return self.label_for()

    @property
    def box(self):
        """The words beside the web form's checkbox, which has no lines before it."""
        return self.fill(text(self.kind, self.lang)["box"])

    def token(self):
        """The greeting's AGREE=...: the age and the word terms, joined by a comma (AGREE=13,terms)."""
        return ",".join(([str(self.age)] if self.age else []) + (["terms"] if self.terms else []))


def from_token(value):
    """AGREE=13,terms -> Agreement, or None."""
    parts = [x for x in (value or "").split(",") if x]
    age = next((int(x) for x in parts if x.isdigit() and int(x) in AGES and int(x)), 0)
    terms = "terms" in parts
    return Agreement(age, terms) if age or terms else None


def get(settings, terms=(False, "", "")):
    """The Agreement for these settings and this terms page (has a page, its address, its hash, and a function
    that gives its text as lines or None), or None when the server asks nothing."""
    age = min_age(settings)
    has, address, h, text = (tuple(terms) + (None,))[:4]
    return Agreement(age, has, address, h, text=text) if age or has else None
