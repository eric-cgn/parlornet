"""The input check (docs/accounts.md, Blocked words): one function that every text a player chooses goes through.

    inputs.check(kind, text)      True when the text is accepted, False when a provider refuses it

kind says what the text is for. The kinds are "name", a player's name, which the account component checks when a
name is chosen, and "machine", the machine a player says they play on (PROFILE SET machine). A provider is any
object with a method refuses(kind, text) that returns True to refuse. A provider answers only for the kinds it
knows and says False for the rest. A later provider for another field is one more object passed to add(), and
the places that call check() stay as they are.

The built-in provider is BlockedWords, the operator's list in the site directory's blocked-words.txt. It is
off until the file holds at least one word.

After the providers, check() calls assess_user_input(field_type, input_value), the hook that a deployment may
replace (docs/accounts.md, Judging input with your own code). The hook is optional. The one built in does only the
default check, default_assess_user_input. A hook that fails refuses the text, as a hook that says no does. The
failures are told to the operator through failures (FailureReports), at most once an hour for each reason.

Every refusal has the same answer for the player, REFUSAL, and says nothing about the provider or the word
that matched. The count of refusals by kind goes to the daily summary (docs/alerts.md) through on_refused,
without the text. The refused text is never logged here.
"""
import importlib.util
import sys
import threading
import time
import unicodedata
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeout

REFUSAL = "The system did not accept that input."
CODE = "REFUSED"                # the ERROR code that carries REFUSAL

FILE_BYTES = 512 * 1024        # a list file is read up to this size
WORDS_MOST = 20000             # and up to this many entries
SHORTEST = 3                   # an entry shorter than this after folding is left out, as it would match too much

MACHINE_MOST = 40              # the most characters of a "machine" text: the same number as Limits.claim_len in core.py
ASSESS_SECS = 5                # the longest check() waits for assess_user_input before it accepts the text
ASSESS_BUSY = 4                # the most calls to a replaced assess_user_input that run at once
FAIL_HOLD = 3600               # a failure of one reason is told to the operator at most this often, in seconds


def default_assess_user_input(field_type, input_value):
    """The check that every server makes. True when input_value is acceptable for a field of this type, False
    when it is not. For "machine" the value is at most MACHINE_MOST printable ASCII characters. Every other type
    is accepted, because the rules of the other fields are checked where they are chosen."""
    if field_type == "machine":
        return len(input_value) <= MACHINE_MOST and all(" " <= c <= "~" for c in input_value)
    return True


def assess_user_input(field_type, input_value):
    """The hook. A deployment replaces this name, either by assigning a function to inputcheck.assess_user_input
    or by naming a file with the setting PARLOR_ASSESS_FILE (load_assessor). The function takes the type of the
    field ("name" or "machine") and the text, and returns False to refuse the text. Any other result accepts it. An
    exception or a call that takes longer than ASSESS_SECS refuses it, as a failure (assess). A replacement should
    call default_assess_user_input first, and call assess_failed when it could not judge a text and returns False.
    The function runs on a worker thread, never on the event loop, so it may wait for a network answer, and it
    should give up well before ASSESS_SECS."""
    return default_assess_user_input(field_type, input_value)


BUILT_IN = assess_user_input
_slots = threading.BoundedSemaphore(ASSESS_BUSY)
_pool = ThreadPoolExecutor(ASSESS_BUSY, thread_name_prefix="assess")


class FailureReports:
    """What the operator is told about a hook that failed. failed(why) counts one refused text for the reason
    why, a few words such as "timeout". The first failure of a reason is told at once, with the count 1. Later ones
    are counted, and the count is told once FAIL_HOLD seconds after the last telling, by the next failure or by
    flush(), which the core's sweep calls. notify(why, count) is the core's, which mails the operator and reports
    an analytics event. Neither the text nor anything about the player is ever in it."""

    def __init__(self, clock=time.time):
        self.clock = clock
        self.notify = None
        self.lock = threading.Lock()
        self.counts = {}            # reason -> failures not yet told
        self.told = {}              # reason -> when it was last told

    def failed(self, why):
        why = " ".join("".join(c if c.isalnum() else " " for c in str(why).lower()).split())[:24] or "error"
        with self.lock:
            if why not in self.counts and len(self.counts) >= 20:
                why = "other"
            self.counts[why] = self.counts.get(why, 0) + 1
        self.flush(why)

    def flush(self, only=None):
        now = self.clock()
        due = []
        with self.lock:
            for why, n in list(self.counts.items()):
                if (only is None or why == only) and n and now - self.told.get(why, -FAIL_HOLD) >= FAIL_HOLD:
                    due.append((why, n))
                    self.counts[why], self.told[why] = 0, now
        for why, n in due:
            if self.notify:
                try:
                    self.notify(why, n)
                except Exception as e:
                    print("input check: telling the operator of a failure did not work (%s)" % type(e).__name__,
                          file=sys.stderr, flush=True)


failures = FailureReports()


def assess_failed(why):
    """For a hook to call when it could not judge a text and so refuses it: why is a few words, such as "timeout",
    "rate limit", "http error" or "bad answer". The failure is counted and told to the operator (FailureReports).
    The hook logs its own line, with no text in it."""
    failures.failed(why)


def assess(field_type, input_value, log=lambda text: print(text, file=sys.stderr, flush=True)):
    """False when the text is refused, else True. A replaced hook runs in a pool of its own and is waited for at
    most ASSESS_SECS. A hook that raises, runs too long or finds all ASSESS_BUSY places taken could not judge the
    text, so the text is refused, one line goes to the log with no text in it and the failure is counted
    (assess_failed). Call it from a worker thread or with asyncio.to_thread, because it can wait."""
    hook = assess_user_input
    if hook is BUILT_IN:
        return default_assess_user_input(field_type, input_value) is not False

    def failed(why):
        log("input check: assess_user_input failed (%s), so the text is refused" % why)
        assess_failed(why)
        return False
    if not _slots.acquire(blocking=False):
        return failed("busy")
    try:
        future = _pool.submit(hook, field_type, input_value)
    except BaseException:
        _slots.release()
        raise
    future.add_done_callback(lambda f: _slots.release())
    try:
        return future.result(ASSESS_SECS) is not False
    except FutureTimeout:
        return failed("timeout")
    except Exception:
        return failed("error")


def load_assessor(path, log=lambda text: print(text, file=sys.stderr, flush=True)):
    """Replace assess_user_input with the function of that name in the Python file at path. Nothing changes when
    there is no path, and a file that cannot be loaded or has no such function is named in the log and leaves the
    built-in hook in place. True when the hook was replaced."""
    global assess_user_input
    if not path:
        return False
    try:
        spec = importlib.util.spec_from_file_location("parlord_assess_file", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        hook = getattr(module, "assess_user_input")
        if not callable(hook):
            raise TypeError("assess_user_input is not a function")
    except Exception as e:
        log("input check: %s was not loaded as assess_user_input (%s), so only the default check runs" % (path, type(e).__name__))
        return False
    assess_user_input = hook
    log("input check: assess_user_input is replaced by the one in %s" % path)
    return True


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
        """True when text may be used for a field of this kind, False when a provider or assess_user_input refuses
        it. It can wait for a replaced assess_user_input, so call it from a worker thread (assess)."""
        if any(p.refuses(kind, text) for p in self.providers) or not assess(kind, text):
            if self.on_refused:
                self.on_refused(kind)
            return False
        return True
