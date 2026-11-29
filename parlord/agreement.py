"""The agreement step of sign-up (docs/accounts.md, The agreement step).

During sign-up, after the other questions and before the account is made, the server asks one yes or no
question. It asks when the site has a terms and privacy page, or when signup.min_age is 13, 16 or 18. The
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

# Each template has the lines shown before the question (one fact to a line, so a line fits the protocol's
# 80 bytes with an address of up to 74 characters) and the question's label. {age} is the number, and {at}
# is " at " and the address of the terms page, or nothing when the server has no address for it.
TEXTS = {
    "en": {
        "age_terms": {"lines": ["To create an account you must be {age} or older",
                                "and agree to the terms and privacy statement{at}"],
                      "label": "I am {age} or older and agree"},
        "terms": {"lines": ["To create an account you must agree to the terms and privacy statement{at}"],
                  "label": "I agree"},
        "age": {"lines": ["To create an account you must be {age} or older"],
                "label": "I am {age} or older"},
        "declined": "No account was made. An account needs the answer yes.",
        "unanswered": "No account was made. The question needs the answer y or n.",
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

    def __init__(self, age=0, terms=False, address="", hash="", lang=None):
        self.age, self.terms, self.address, self.hash = age, terms, address, hash
        self.lang = lang

    @property
    def kind(self):
        return "age_terms" if self.age and self.terms else "terms" if self.terms else "age"

    def fill(self, template):
        return template.format(age=self.age, at=" at " + self.address if self.address else "")

    @property
    def lines(self):
        return [self.fill(l) for l in text(self.kind, self.lang)["lines"]]

    @property
    def label(self):
        return self.fill(text(self.kind, self.lang)["label"])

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
    """The Agreement for these settings and this terms page (has a page, its address, its hash), or None when
    the server asks nothing."""
    age = min_age(settings)
    has, address, h = terms
    return Agreement(age, has, address, h) if age or has else None
