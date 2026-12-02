"""The input check (docs/accounts.md, Blocked words): one function that every text a player chooses goes through.

    inputs.check(kind, text)      True when the text is accepted, False when a provider refuses it

kind says what the text is for. Today the only kind is "name", a player's name, which the account component
checks when a name is chosen. A provider is any object with a method refuses(kind, text) that returns True to
refuse. A provider answers only for the kinds it knows and says False for the rest. A later provider for
another field is one more object passed to add(), and the places that call check() stay as they are.

The built-in provider is BlockedWords, the operator's list in the site directory's blocked-words.txt. It is
off until the file holds at least one word.

Every refusal has the same answer for the player, REFUSAL, and says nothing about the provider or the word
that matched. The count of refusals by kind goes to the daily summary (docs/alerts.md) through on_refused,
without the text. The refused text is never logged here.
"""
import sys
import unicodedata

REFUSAL = "The input was not accepted by the server."
CODE = "REFUSED"                # the ERROR code that carries REFUSAL

FILE_BYTES = 512 * 1024        # a list file is read up to this size
WORDS_MOST = 20000             # and up to this many entries
SHORTEST = 3                   # an entry shorter than this after folding is left out, as it would match too much

# The look-alikes. Each character on the right stands for the characters on the left, so a name and a word are
# both folded the same way before they are compared, and any member of a group matches any other. The group
# of i and l is the one with two letters. The 1 and the ! look like both, so all three become i.
LOOK_ALIKES = {
    "0": "o", "1": "i", "l": "i", "!": "i", "2": "z", "3": "e", "4": "a", "@": "a", "5": "s",
    "$": "s", "6": "g", "7": "t", "+": "t", "8": "b", "9": "g",
}
_TABLE = {ord(k): v for k, v in LOOK_ALIKES.items()}


def fold(text):
    """The text as the check compares it. Letters with accents lose them (NFKD, then the combining marks go),
    capitals become small letters, the look-alike digits and signs become their letters (LOOK_ALIKES), and
    every character that is neither a letter nor a digit goes, so a - or _ between letters joins them."""
    text = unicodedata.normalize("NFKD", text or "")
    text = "".join(c for c in text if not unicodedata.combining(c)).lower().translate(_TABLE)
    return "".join(c for c in text if c.isalnum())


class BlockedWords:
    """The list: words that a name may not contain once folded, and exceptions that take a name or a piece of
    one out of the check first. words and allowed are sets of folded text."""

    def __init__(self, words=(), allowed=()):
        self.words = {w for w in map(fold, words) if len(w) >= SHORTEST}
        self.allowed = sorted({a for a in map(fold, allowed) if a}, key=len, reverse=True)

    def __bool__(self):
        return bool(self.words)

    def refuses(self, kind, text):
        if kind != "name" or not self.words:
            return False
        folded = fold(text)
        for a in self.allowed:                      # an allowed piece is cut out, and nothing matches across the cut
            folded = folded.replace(a, " ")
        return any(w in folded for w in self.words)

    @classmethod
    def parse(cls, text, log=lambda line: None):
        """The list in a file's text. One word or phrase a line. A line that starts with # is a comment, a blank
        line is skipped, and a line that starts with + is an exception. log gets a line about each entry left
        out, by its number and never its text."""
        words, allowed = [], []
        for n, line in enumerate(text.splitlines(), 1):
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            exception = line.startswith("+")
            entry = line[1:] if exception else line
            if not fold(entry):
                log("line %d has nothing to compare, so it is left out" % n)
            elif not exception and len(fold(entry)) < SHORTEST:
                log("line %d is shorter than %d characters once folded, so it is left out" % (n, SHORTEST))
            elif len(words) + len(allowed) >= WORDS_MOST:
                log("line %d is past the %d entries that are read, so it and the rest are left out" % (n, WORDS_MOST))
                break
            else:
                (allowed if exception else words).append(entry)
        return cls(words, allowed)


def load(path, log=lambda text: print(text, file=sys.stderr, flush=True)):
    """The blocked-words file at path as a BlockedWords, which is empty (so nothing is refused) when there is no
    path or no readable file. A file that cannot be read, or is larger than FILE_BYTES, is reported with log."""
    if not path:
        return BlockedWords()
    try:
        with open(path, "rb") as f:
            data = f.read(FILE_BYTES + 1)
        if len(data) > FILE_BYTES:
            log("blocked words: %s is larger than %d KB, so no word is blocked" % (path, FILE_BYTES // 1024))
            return BlockedWords()
        text = data.decode("utf-8").replace("\r\n", "\n")
    except (OSError, UnicodeDecodeError) as e:
        log("blocked words: %s cannot be read as UTF-8 text (%s), so no word is blocked" % (path, type(e).__name__))
        return BlockedWords()
    found = BlockedWords.parse(text, lambda line: log("blocked words: %s: %s" % (path, line)))
    log("blocked words: %d words and %d exceptions read" % (len(found.words), len(found.allowed)))
    return found


class Inputs:
    """The providers and the one check. on_refused(kind) is told of each refusal, with the kind and nothing
    else."""

    def __init__(self, on_refused=None):
        self.providers = []
        self.on_refused = on_refused

    def add(self, provider):
        self.providers.append(provider)

    def check(self, kind, text):
        """True when text may be used for a field of this kind, False when a provider refuses it."""
        for p in self.providers:
            if p.refuses(kind, text):
                if self.on_refused:
                    self.on_refused(kind)
                return False
        return True
