"""Chat modes (docs/chat-commands.md, Chat modes): chat.mode open, preset and off, the phrase list and its file,
CHATMODE and CHAT -, the greeting's CHAT field, /phrases and /say N, and every free-text channel of the core and of
the server extensions, each asked in every mode. The extensions run in this process, with a core connection that
goes straight to a Server, so no ports are needed.

    python3 -m unittest discover -s tests -p "test_chat_modes.py"
"""
import asyncio
import os
import re
import sys
import tempfile
import unittest
from types import SimpleNamespace as NS
from unittest import mock

from rig import ROOT
from test_join_clients import RigCase, board_lines, tab

sys.path.insert(0, ROOT)
from parlord import bots, phrases  # noqa: E402
from parlord.core import Limits  # noqa: E402
from speed import pending  # noqa: E402

PRESET_ANSWER = "Chat here uses set phrases. Type /phrases to see them."
OFF_ANSWER = "Chat is turned off on this server."
MUTED_ANSWER = "Your chat is turned off."


class Base(RigCase):
    def mode(self, mode):
        self.srv.set_setting("chat.mode", mode)

    async def game(self, a, b):
        tid = await self.table(a, "reversi", "standard")
        await a.ok("JOIN", tid, "0")
        await b.ok("JOIN", tid, "1")
        return tid

    async def said(self, p, tid, since=0):
        """The chat events at a table after number since that p gets, as their kind and fields joined by TAB."""
        out = await p.ok("EVENTS", tid, str(since), "kinds=CHAT")
        return ["\t".join(l.split("\t")[3:]) for l in out if l.startswith("EVENT\t") and l.split("\t")[3] == "CHAT"]

    async def cmd(self, p, line):
        """COMMAND, with a table when the line starts with its number -> the INFO lines of its reply."""
        head, _, rest = line.partition(" ")
        fields = [head, rest] if head.isdigit() else [line]
        out = await p.req("COMMAND", *fields)
        self.assertEqual(out[-1], "OK", out)
        for l in out:
            self.assertLessEqual(len(l), 78, l)
        return [l[5:] for l in out if l.startswith("INFO\t")]


class PhraseFile(unittest.TestCase):
    def write(self, text, binary=False):
        d = tempfile.mkdtemp()
        self.addCleanup(lambda: [os.remove(os.path.join(d, f)) for f in os.listdir(d)] and os.rmdir(d))
        p = os.path.join(d, "phrases.txt")
        with open(p, "wb" if binary else "w") as f:
            f.write(text)
        return p

    def test_the_default_list_is_the_twenty_in_order(self):
        self.assertEqual(len(phrases.DEFAULT), 20)
        self.assertEqual(phrases.DEFAULT[:5], ("Hello!", "Good luck!", "Have fun!", "Thanks for the game!",
                                               "Your turn."))
        self.assertEqual(phrases.DEFAULT[-3:], ("Sure!", "Thank you!", "You're welcome."))
        self.assertTrue(all(len(p) <= phrases.PHRASE_LEN for p in phrases.DEFAULT))
        self.assertEqual(phrases.load(None), phrases.DEFAULT)

    def test_a_file_replaces_the_list(self):
        logged = []
        got = phrases.load(self.write("Salut!\n\n  Bonne chance !  \nA bientot.\n"), logged.append)
        self.assertEqual(got, ("Salut!", "Bonne chance !", "A bientot."))
        self.assertEqual(logged, [])
        most = "\n".join("p%d" % i for i in range(40))
        self.assertEqual(len(phrases.load(self.write(most), logged.append)), 40)
        self.assertEqual(len(phrases.load(self.write("x" * 56), logged.append)[0]), 56)
        self.assertEqual(logged, [])

    def test_a_bad_file_is_reported_and_the_default_is_used(self):
        cases = {"more than 40": "\n".join("p%d" % i for i in range(41)), "too long": "ok\n" + "x" * 57,
                 "empty": "\n\n  \n", "control": "ok\nbad\x07line", "non-ascii": "café"}
        for name, text in cases.items():
            logged = []
            try:
                path = self.write(text)
            except UnicodeEncodeError:
                path = self.write(text.encode("utf-8"), binary=True)
            self.assertEqual(phrases.load(path, logged.append), phrases.DEFAULT, name)
            self.assertEqual(len(logged), 1, name)
            self.assertIn("default phrases are used", logged[0])
            self.assertIn(path, logged[0])
        logged = []
        self.assertEqual(phrases.load("/nonexistent/phrases.txt", logged.append), phrases.DEFAULT)
        self.assertIn("cannot be read", logged[0])
        self.assertEqual(phrases.load(self.write("café".encode("utf-8"), True), logged.append), phrases.DEFAULT)

    def test_pick(self):
        p = phrases.DEFAULT
        self.assertEqual(phrases.pick(p, "3"), "Have fun!")
        self.assertEqual(phrases.pick(p, " 20 "), "You're welcome.")
        self.assertEqual(phrases.pick(p, "03"), "Have fun!")
        for bad in ("0", "21", "-1", "3.5", "٣", "99999999999999999999"):
            self.assertIsNone(phrases.pick(p, bad), bad)
        self.assertEqual(phrases.pick(p, "good LUCK!"), "Good luck!")
        self.assertEqual(phrases.pick(p, "YOUR TURN."), "Your turn.")
        self.assertIsNone(phrases.pick(p, "good luck"))
        self.assertIsNone(phrases.pick(p, "Good luck! Really"))

    def test_the_listing_packs_numbered_phrases_into_lines(self):
        for width in (30, 74, 80):
            lines = phrases.listing(phrases.DEFAULT, width)
            self.assertTrue(all(len(l) <= width for l in lines), (width, lines))
            self.assertEqual(re.findall(r"(\d+) ", " ".join(lines))[:3], ["1", "2", "3"])
            self.assertEqual(len(re.findall(r"(?:^|  )(\d+) ", "  ".join(lines))), 20)
        self.assertLessEqual(len(phrases.listing(phrases.DEFAULT, 74)), 9)


class Modes(Base):
    async def test_open_is_the_default_and_takes_any_line(self):
        self.assertEqual(self.srv.chat_mode(), "open")
        ann, bob = await self.player("ann"), await self.player("bob")
        tid = await self.game(ann, bob)
        self.assertEqual(await ann.req("CHAT", tid, "anything at all, 3 or 03"), ["OK"])
        self.assertEqual(await ann.req("CHAT", tid, "3"), ["OK"])
        self.assertEqual(await self.said(bob, tid), [tab("CHAT", 0, "anything at all, 3 or 03"), tab("CHAT", 0, 3)])

    async def test_open_cuts_a_line_to_56_characters(self):
        ann, bob = await self.player("ann"), await self.player("bob")
        tid = await self.game(ann, bob)
        self.assertEqual(Limits.chat_len, 56)
        self.assertEqual(await ann.req("CHAT", tid, "x" * 70), ["OK"])
        self.assertEqual(await self.said(bob, tid), [tab("CHAT", 0, "x" * 56)])
        self.assertEqual(await ann.req("CHAT", "-", "y" * 70), [tab("OK", "y" * 56)])

    async def test_preset_lets_through_a_number_or_a_phrase_and_the_event_carries_the_phrase(self):
        self.mode("preset")
        ann, bob = await self.player("ann"), await self.player("bob")
        tid = await self.game(ann, bob)
        self.assertEqual(await ann.req("CHAT", tid, "3"), ["OK"])
        self.assertEqual(await bob.req("CHAT", tid, "thanks for the GAME!"), ["OK"])
        self.assertEqual(await ann.req("CHAT", tid, "You're welcome."), ["OK"])
        self.assertEqual(await self.said(ann, tid), [tab("CHAT", 0, "Have fun!"), tab("CHAT", 1, "Thanks for the game!"),
                                                     tab("CHAT", 0, "You're welcome.")])

    async def test_preset_answers_any_other_line_privately(self):
        self.mode("preset")
        ann, bob = await self.player("ann"), await self.player("bob")
        tid = await self.game(ann, bob)
        seq = self.srv.tables[tid].seq
        for line in ("hello there", "0", "21", "good luck", "Hello! Hello!", "[to bob] Hello!"):
            self.assertEqual(await ann.req("CHAT", tid, line), [tab("ERROR", "PRESET", PRESET_ANSWER)], line)
        self.assertEqual(self.srv.tables[tid].seq, seq)
        self.assertEqual(await self.said(bob, tid), [])

    async def test_off_refuses_every_line(self):
        self.mode("off")
        ann, bob = await self.player("ann"), await self.player("bob")
        tid = await self.game(ann, bob)
        seq = self.srv.tables[tid].seq
        for line in ("hello", "3", "Hello!"):
            self.assertEqual(await ann.req("CHAT", tid, line), [tab("ERROR", "CHATOFF", OFF_ANSWER)])
        self.assertEqual(self.srv.tables[tid].seq, seq)
        report = await ann.req("REPORT", tid, "bob", "something free")
        self.assertEqual(report, ["OK"])                                              # a report is free text

    async def test_the_bots_lines_are_not_held_to_the_mode(self):
        self.mode("preset")
        ann, bot = await self.player("ann"), await self.player("bo", bot=True)
        self.assertTrue(bots.is_bot(self.srv.players["bo"]))
        tid = await self.table(ann, "reversi", "standard")
        await ann.ok("JOIN", tid, "0")
        await bot.ok("JOIN", tid, "1")
        self.assertEqual(await bot.req("CHAT", tid, "Good game, ann. Well fought."), ["OK"])

    async def test_a_muted_player_is_refused_in_open_and_preset_and_off_says_chat_is_off(self):
        ann, bob = await self.player("ann"), await self.player("bob")
        tid = await self.game(ann, bob)
        self.srv.mute_player("bob")
        self.assertEqual(await bob.req("CHAT", tid, "hi"), [tab("ERROR", "MUTED", MUTED_ANSWER)])
        self.mode("preset")
        self.assertEqual(await bob.req("CHAT", tid, "1"), [tab("ERROR", "MUTED", MUTED_ANSWER)])
        self.mode("off")
        self.assertEqual(await bob.req("CHAT", tid, "1"), [tab("ERROR", "CHATOFF", OFF_ANSWER)])

    async def test_the_mode_comes_from_the_setting_the_file_or_the_environment(self):
        self.assertEqual(self.srv.chat_mode(), "open")
        with mock.patch.dict(os.environ, {"PARLOR_CHAT_MODE": "preset"}):
            self.assertEqual(self.srv.chat_mode(), "preset")
            self.srv.settings["chat.mode"] = "off"                    # the settings file, or the admin menus
            self.assertEqual(self.srv.chat_mode(), "off")
            self.srv.settings["chat.mode"] = "nonsense"
            self.assertEqual(self.srv.chat_mode(), "open")
        del self.srv.settings["chat.mode"]
        self.assertEqual(self.srv.chat_mode(), "open")
        with mock.patch.dict(os.environ, {"PARLOR_CHAT_MODE": "PRESET"}):
            self.assertEqual(self.srv.chat_mode(), "preset")

    async def test_the_admin_menus_set_it_and_check_it(self):
        from parlord import admin as PA
        adm, conn = PA.Admin(self.srv), PA.AdminConn()
        await adm.dispatch(conn, {"op": "login", "password": adm.setup})
        await adm.dispatch(conn, {"op": "set_password", "password": "correct horse"})
        for mode in ("preset", "off", "open"):
            self.assertEqual(await adm.dispatch(conn, {"op": "set", "key": "chat.mode", "value": mode}),
                             {"ok": True})
            self.assertEqual(self.srv.chat_mode(), mode)
            self.assertEqual((await adm.dispatch(conn, {"op": "get"}))["effective"]["chat.mode"], mode)
        self.assertFalse((await adm.dispatch(conn, {"op": "set", "key": "chat.mode", "value": "loud"}))["ok"])
        await adm.dispatch(conn, {"op": "set", "key": "chat.mode", "value": ""})
        self.assertNotIn("chat.mode", self.srv.settings)

    async def test_the_greeting_names_the_mode(self):
        name = self.srv.name
        self.assertEqual(self.srv.greeting(), tab("PARLORNET/1", name, "AUTH=none", "SIGNUP=none", "CHAT=open"))
        self.mode("preset")
        self.assertEqual(self.srv.greeting(), tab("PARLORNET/1", name, "AUTH=none", "SIGNUP=none", "CHAT=preset"))
        self.srv.accounts.label = "x"
        self.srv.set_setting("auth.label", "Your secret word")
        self.mode("off")
        g = self.srv.greeting()
        self.assertRegex(g, r"^PARLORNET/1\t%s\tAUTH=none\tSIGNUP=none\tCHAT=off(\tLABEL=[^\t]+)?$" % name)
        self.assertLessEqual(len(g), 78)

    async def test_chatmode_lists_the_phrases_for_a_picker_and_works_before_signing_in(self):
        anon = self.anonymous()
        self.assertEqual(await anon.req("CHATMODE"), [tab("CHATMODE", "MODE", "open"), tab("OK", 0)])
        self.mode("off")
        self.assertEqual(await anon.req("CHATMODE"), [tab("CHATMODE", "MODE", "off"), tab("OK", 0)])
        self.mode("preset")
        out = await anon.req("CHATMODE")
        self.assertEqual(out[0], tab("CHATMODE", "MODE", "preset"))
        self.assertEqual(out[1], tab("CHATMODE", 1, "Hello!"))
        self.assertEqual(out[-2:], [tab("CHATMODE", 20, "You're welcome."), tab("OK", 20)])
        self.assertTrue(all(len(l) <= 78 for l in out))
        self.srv.phrases = ("One", "Two")
        self.assertEqual(await anon.req("CHATMODE"), [tab("CHATMODE", "MODE", "preset"), tab("CHATMODE", 1, "One"),
                                                      tab("CHATMODE", 2, "Two"), tab("OK", 2)])

    async def test_chat_with_a_dash_is_the_check_for_a_channel_an_extension_carries(self):
        ann = await self.player("ann")
        self.assertEqual(await ann.req("CHAT", "-", "hello there"), [tab("OK", "hello there")])
        self.assertEqual((await ann.req("CHAT", "-"))[0][:12], "ERROR\tSYNTAX")
        self.mode("preset")
        self.assertEqual(await ann.req("CHAT", "-", "11"), [tab("OK", "Nice move!")])
        self.assertEqual(await ann.req("CHAT", "-", "rematch?"), [tab("OK", "Rematch?")])
        self.assertEqual(await ann.req("CHAT", "-", "hello there"), [tab("ERROR", "PRESET", PRESET_ANSWER)])
        self.mode("off")
        self.assertEqual(await ann.req("CHAT", "-", "11"), [tab("ERROR", "CHATOFF", OFF_ANSWER)])
        self.mode("open")
        self.srv.mute_player("ann")
        self.assertEqual(await ann.req("CHAT", "-", "hi"), [tab("ERROR", "MUTED", MUTED_ANSWER)])
        self.assertTrue((await self.anonymous().req("CHAT", "-", "hi"))[0].startswith("ERROR\tNOHELO"))

    async def test_a_phrase_list_from_the_site_directory(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "phrases.txt")
            with open(path, "w") as f:
                f.write("Ahoy!\nFair winds.\n")
            self.srv.phrases = phrases.load(path)
        self.mode("preset")
        ann = await self.player("ann")
        self.assertEqual(await ann.req("CHAT", "-", "2"), [tab("OK", "Fair winds.")])
        self.assertEqual(await ann.req("CHAT", "-", "3"), [tab("ERROR", "PRESET", PRESET_ANSWER)])


class Commands(Base):
    async def test_phrases_in_each_mode(self):
        ann = await self.player("ann")
        self.assertEqual(await self.cmd(ann, "/phrases"),
                         ["Chat here is free: type what you want to say. There are no set phrases."])
        self.mode("off")
        self.assertEqual(await self.cmd(ann, "/phrases"), [OFF_ANSWER])
        self.mode("preset")
        lines = await self.cmd(ann, "/phrases")
        self.assertEqual(lines[0], "Chat here uses set phrases. Type a number to say one, as 3 or /say 3.")
        self.assertLessEqual(len(lines), 10)
        listed = " ".join(lines[1:])
        for n, p in enumerate(phrases.DEFAULT, 1):
            self.assertIn("%d %s" % (n, p), listed)

    async def test_say_n_and_a_bare_number_say_the_phrase(self):
        self.mode("preset")
        ann, bob = await self.player("ann"), await self.player("bob")
        tid = await self.game(ann, bob)
        self.assertEqual(await self.cmd(ann, "%s /say 4" % tid), [])
        self.assertEqual(await bob.req("CHAT", tid, "13"), ["OK"])
        self.assertEqual(await self.said(ann, tid), [tab("CHAT", 0, "Thanks for the game!"), tab("CHAT", 1, "Good game!")])
        self.assertEqual(" ".join(await self.cmd(ann, "%s /say what is this" % tid)),
                         "Your line was not said at table %s. %s" % (tid, PRESET_ANSWER))
        self.mode("off")
        self.assertEqual(" ".join(await self.cmd(ann, "%s /say 4" % tid)),
                         "Your line was not said at table %s. %s" % (tid, OFF_ANSWER))

    async def test_a_bare_number_is_never_a_move(self):
        """Moves go by MOV or a slash line. A bare number the core is given as chat is chat."""
        self.mode("preset")
        ann, bob = await self.player("ann"), await self.player("bob")
        tid = await self.game(ann, bob)
        before = await self.board(ann, tid)
        await ann.ok("CHAT", tid, "3")
        out = await ann.req("COMMAND", tid, "3")
        self.assertEqual(out[0][:5], "ERROR")             # COMMAND takes lines that start with a slash only
        self.assertEqual(await self.board(ann, tid), before)

    async def test_phrases_is_offered_by_every_console_and_help_lists_it(self):
        from parlord import commands
        self.assertIn("phrases", commands.NAMES)
        self.assertIn("phrases", commands.CORE_COMMANDS)
        ann = await self.player("ann")
        self.assertIn("/phrases: the phrases you can say", await self.cmd(ann, "/help"))
        for line in commands.help_lines(["phrases"]):
            self.assertLessEqual(len(line), 42)
        from adapters import awale, batnav, icds, netluff, networdz, nsp_netboxes, outland
        for module in (awale, batnav, netluff, networdz, nsp_netboxes, outland):
            self.assertIn("phrases", module.COMMANDS, module.__name__)
        self.assertLessEqual(len(outland.COMMANDS_LINE), outland.NOTICE_LEN)
        for name in ("icds", "rscgames", "worthy"):
            with open(os.path.join(ROOT, "adapters", name + ".py"), encoding="utf-8") as f:
                self.assertIn('"phrases"', f.read(), name)
        self.assertIsNotNone(icds)

    async def test_a_console_sends_chatmode_and_wraps_to_its_width(self):
        from parlord import commands
        sent, said = [], []

        async def req(*fields):
            sent.append(fields)
            return ([tab("CHATMODE", "MODE", "preset")] + [tab("CHATMODE", n, p) for n, p in enumerate(phrases.DEFAULT, 1)],
                    tab("OK", 20))
        con = commands.Console(said.extend, req, "ann", ["phrases"], width=40)
        await con.handle("/phrases")
        self.assertEqual(sent, [("CHATMODE",)])
        self.assertTrue(all(len(l) <= 40 for l in said), said)
        self.assertGreater(len(said), 8)


class Link:
    """A server extension's connection to the core, run in this process: its requests go straight to a Server
    as the player's own."""

    def __init__(self, srv, sess):
        self.srv, self.sess = srv, getattr(sess, "sess", sess)
        self.chat = srv.chat_mode()
        self.sid = None
        self.auth = "none"

    async def req(self, *fields):
        out = await self.srv.dispatch(self.sess, "\t".join(str(f) for f in fields))
        return out[:-1], out[-1]

    def user_input(self):
        pass


def bare(cls, srv, sess, **attrs):
    """A server extension's session, made without its connection: just what the channel under test uses."""
    s = object.__new__(cls)
    sess = getattr(sess, "sess", sess)
    s.core, s.core_lock = Link(srv, sess), asyncio.Lock()
    try:
        s.name = sess.player.name
    except AttributeError:      # a session whose name is worked out from what it holds
        pass
    for k, v in attrs.items():
        setattr(s, k, v)
    return s


class Channels(Base):
    """Each free-text channel, asked in every mode. A channel sends a free line and then the number 3. In open
    mode both go through as they are, in preset mode the number goes through as phrase 3 ("Have fun!") and the
    free line is refused with the private answer, and in off mode both are refused. What reaches the other
    player is what the core approved."""

    async def pair(self):
        ann, bob = await self.player("ann"), await self.player("bob")
        return ann, bob, await self.game(ann, bob)

    async def table_said(self, who, tid, since):
        """The chat texts at a table after event number since, as a player at it gets them."""
        return [l.split("\t")[5] for l in await who.ok("EVENTS", tid, str(since), "kinds=CHAT")
                if l.startswith("EVENT\t") and l.split("\t")[3] == "CHAT"]

    @staticmethod
    def refusals(lines):
        return [l for l in lines if PRESET_ANSWER in l or OFF_ANSWER in l or MUTED_ANSWER in l]

    async def check(self, label, speak, got, told, free="free line"):
        """speak(text): says a line through the channel. got(): the lines the other side got (awaited), told():
        everything the sender was shown."""
        for mode in ("open", "preset", "off"):
            self.mode(mode)
            base = len(await got())
            mark = len(told())
            await speak(free)
            await speak("3")
            heard = (await got())[base:]
            refused = self.refusals(told()[mark:])
            if mode == "open":
                self.assertEqual((heard, refused), ([free, "3"], []), (label, mode))
            elif mode == "preset":
                self.assertEqual(heard, ["Have fun!"], (label, mode))
                self.assertEqual([PRESET_ANSWER in r for r in refused], [True], (label, mode))
            else:
                self.assertEqual(heard, [], (label, mode))
                self.assertEqual([OFF_ANSWER in r for r in refused], [True, True], (label, mode))

    async def table_channel(self, label, make):
        """make(ann_session, tid) -> (speak, told) for a sender at a table with bob; the other side is bob's
        view of the table's chat."""
        ann, bob, tid = await self.pair()
        speak, told = make(ann, tid)

        async def got():
            return await self.table_said(bob, tid, 0)
        await self.check(label, speak, got, told)

    # ---- the core's own requests ---------------------------------------------------------------------------
    async def test_chat_and_say_command(self):
        ann, bob, tid = await self.pair()
        heard = []

        async def speak(text):
            out = await ann.req("CHAT", tid, text)
            heard.extend([out[0]] if out[0] != "OK" else [])
        await self.check("CHAT", speak, lambda: self.table_said(bob, tid, 0), lambda: [e.split("\t", 2)[2] for e in heard])

    async def test_say_command(self):
        ann, bob, tid = await self.pair()
        shown = []

        async def say(text):
            lines = [l[5:] for l in await ann.req("COMMAND", tid, "/say " + text) if l.startswith("INFO\t")]
            shown.extend([" ".join(lines)] if lines else [])
        await self.check("/say", say, lambda: self.table_said(bob, tid, 0), lambda: shown)

    # ---- the extensions' own channels ----------------------------------------------------------------------
    @pending("4")
    async def test_fibs_say_kibitz_and_tell_at_a_table(self):
        from adapters import fibs

        def build(kind):
            def make(ann, tid):
                mine = []
                tr = NS(tid=tid, started=True, names=["ann", "bob"], seat=0, own_cht=0)
                s = bare(fibs.Session, self.srv, ann, mode="client", table=tid, watching=None, tracks={tid: tr},
                         toggles={}, hub=NS(sessions={}))
                s.send = lambda lines: asyncio.sleep(0, mine.extend(lines))
                call = {"say": lambda t: s.cmd_say(t.split(), t), "kibitz": lambda t: s.cmd_kibitz(t.split(), t),
                        "tell": lambda t: s.cmd_tell(["bob"] + t.split(), "tell bob " + t)}[kind]
                return call, lambda: mine
            return make
        for kind in ("say", "kibitz", "tell"):
            await self.table_channel("fibs " + kind, build(kind))

    @pending("4")
    async def test_fibs_shout_whisper_and_tell_to_a_connected_player(self):
        from adapters import fibs
        for kind in ("shout", "whisper", "tell"):
            ann, bob = await self.player("ann"), await self.player("bob")
            heard, mine = [], []
            other = NS(hear=lambda how, who, text: heard.append(text), toggles={"silent": False}, watching="9",
                       name="bob")
            s = bare(fibs.Session, self.srv, ann, mode="client", table="9", watching=None, tracks={},
                     toggles={}, hub=NS(sessions={"bob": other}))
            s.send = lambda lines: asyncio.sleep(0, mine.extend(lines))
            call = {"shout": lambda t: s.cmd_shout(t.split(), t), "whisper": lambda t: s.cmd_whisper(t.split(), t),
                    "tell": lambda t: s.cmd_tell(["bob"] + t.split(), "tell bob " + t)}[kind]
            await self.check("fibs " + kind, call, lambda: asyncio.sleep(0, heard), lambda: mine)
            await ann.ok("SIGNOUT")
            await bob.ok("SIGNOUT")

    @pending("4")
    async def test_doom_say_at_a_table_say_in_the_room_page_and_emote(self):
        from adapters import doom
        ann, bob, tid = await self.pair()
        mine, near, paged = [], [], []
        target = NS(post=lambda lines: paged.extend(lines), beep=lambda: "", name="bob")
        make = lambda here: bare(doom.Session, self.srv, ann, here=here, seat=0, own_cht=0, send=lambda lines: asyncio.sleep(0, mine.extend(lines)),  # noqa: E731
                                 hub=NS(near=lambda me: [NS(post=lambda lines: near.extend(lines))],
                                        sessions={"bob": target}))
        at_table = make(tid)
        await self.check("doom say at a table", lambda t: at_table.say(t), lambda: self.table_said(bob, tid, 0),
                         lambda: mine)
        room = make(None)
        quoted = lambda lines: asyncio.sleep(0, [re.search(r'"(.*)"$', l).group(1) for l in lines])  # noqa: E731
        await self.check("doom say in the room", lambda t: room.say(t), lambda: quoted(near), lambda: mine)
        await self.check("doom page", lambda t: room.page("bob", t), lambda: quoted(paged), lambda: mine)
        await self.check("doom emote", lambda t: room.emote(t),
                         lambda: asyncio.sleep(0, [l[len("ann "):] for l in near]), lambda: mine)

    @pending("4")
    async def test_doom_a_to_tag_is_only_for_free_chat(self):
        from adapters import doom
        ann, bob, tid = await self.pair()
        mine = []
        s = bare(doom.Session, self.srv, ann, here=tid, seat=0, own_cht=0,
                 send=lambda lines: asyncio.sleep(0, mine.extend(lines)), hub=NS(near=lambda me: [], sessions={}))
        await s.say("hello", to="bob")
        self.mode("preset")
        s.core.chat = "preset"
        await s.say("3", to="bob")
        self.assertEqual(await self.table_said(bob, tid, 0), ["[to bob] hello", "Have fun!"])

    @pending("4")
    async def test_ios_tell_to_a_connected_player_and_to_the_table(self):
        from adapters import ios
        ann, bob, tid = await self.pair()
        mine, got = [], []
        target = NS(post=lambda lines: got.extend(lines))
        tr = NS(tid=tid, names=["ann", "bob"])
        s = bare(ios.Session, self.srv, ann, table=tid, tracks={tid: tr}, hub=NS(sessions={"carl": target}),
                 send=lambda lines: asyncio.sleep(0, mine.extend(lines)))
        await self.check("ios tell", lambda t: s.tell("carl", t), lambda: asyncio.sleep(0, [g.split(": ", 1)[1] for g in got]),
                         lambda: mine)
        await self.check("ios say", lambda t: s.say(t), lambda: self.table_said(bob, tid, 0), lambda: mine)

    @pending("4")
    async def test_icds_tell_to_a_connected_player_and_say_at_the_game(self):
        from adapters import icds
        ann, bob, tid = await self.pair()
        mine, got = [], []
        target = NS(notify=lambda lines: got.extend([lines] if isinstance(lines, str) else lines), name="carl")
        tr = NS(tid=tid, names=["ann", "bob"], started=True, seat=0)
        s = bare(icds.Session, self.srv, ann, table=tid, tracks={tid: tr},
                 hub=NS(sessions={"carl": target}, number=lambda t: 1))
        s.reply = lambda lines: mine.extend([lines] if isinstance(lines, str) else lines)
        await self.check("icds tell", lambda t: s.tell("carl", t),
                         lambda: asyncio.sleep(0, [g.split("tells you: ", 1)[1] for g in got]), lambda: mine)
        await self.check("icds say", lambda t: s.say(t), lambda: self.table_said(bob, tid, 0), lambda: mine)

    # ---- the extensions that send chat to the table with CHT -----------------------------------------------
    @pending("4")
    async def test_awale_group_chat(self):
        from adapters import awale
        ann, bob, tid = await self.pair()
        mine = []
        s = bare(awale.Session, self.srv, ann, tid=tid, started=True, last_typed=0, closing=False,
                 console=NS(handle=lambda text: asyncio.sleep(0, False)))
        s.say = lambda lines: asyncio.sleep(0, mine.extend([lines] if isinstance(lines, str) else lines))
        await self.check("awale", lambda t: s.typed([0, t]), lambda: self.table_said(bob, tid, 0), lambda: mine)

    @pending("4")
    async def test_batnav_message_window(self):
        from adapters import batnav
        ann, bob, tid = await self.pair()
        mine = []
        s = bare(batnav.Session, self.srv, ann, tid=tid, last_typed=0, sid=1,
                 console=NS(handle=lambda text: asyncio.sleep(0, False)))
        s.say = lambda lines: asyncio.sleep(0, mine.extend([lines] if isinstance(lines, str) else lines))
        await self.check("batnav", lambda t: s.typed(NS(text=lambda: t, tip2=0)), lambda: self.table_said(bob, tid, 0),
                         lambda: mine)

    @pending("4")
    async def test_networdz_chat_window(self):
        from adapters import networdz
        ann, bob, tid = await self.pair()
        mine = []
        s = bare(networdz.Guest, self.srv, ann, tid=tid, last_typed=0, sid=1,
                 console=NS(handle=lambda text: asyncio.sleep(0, False)))
        s.say = lambda lines: asyncio.sleep(0, mine.extend([lines] if isinstance(lines, str) else lines))
        await self.check("networdz", lambda t: s.chat(t), lambda: self.table_said(bob, tid, 0), lambda: mine)

    @pending("4")
    async def test_netluff_chat_box_and_an_emote_is_free_text_too(self):
        from adapters import netluff
        ann, bob, tid = await self.pair()
        mine = []
        s = bare(netluff.Session, self.srv, ann, tid=tid, last_typed=0, sid=1, nick="ann",
                 console=NS(handle=lambda text: asyncio.sleep(0, False)))
        s.say = lambda lines: asyncio.sleep(0, mine.extend([lines] if isinstance(lines, str) else lines))
        await self.check("netluff", lambda t: s.chat("ann: " + t), lambda: self.table_said(bob, tid, 0), lambda: mine)
        self.mode("preset")
        mark = len(mine)
        await s.chat("ann nods")                                 # /me: "* nods" is no phrase
        self.assertEqual([PRESET_ANSWER in r for r in self.refusals(mine[mark:])], [True])

    @pending("4")
    async def test_worthy_talk_window(self):
        from adapters import worthy
        ann, bob, tid = await self.pair()
        mine = []
        s = bare(worthy.Session, self.srv, ann, last_typed=0, sid=1, game=NS(tid=tid),
                 console=NS(handle=lambda text: asyncio.sleep(0, False)))
        s.say = lambda lines: asyncio.sleep(0, mine.extend([lines] if isinstance(lines, str) else lines))
        await self.check("worthy", lambda t: s.chat(t), lambda: self.table_said(bob, tid, 0), lambda: mine)

    @pending("4")
    async def test_outland_backgammon_lobby_chat_and_game_chat(self):
        from adapters import outland as O
        ann, bob, tid = await self.pair()
        told, lobby = [], []
        noop = lambda: asyncio.sleep(0)  # noqa: E731
        s = bare(O.Session, self.srv, ann, pid=5, poll_game=noop, _chat=NS(handle=lambda t: asyncio.sleep(0, False)),
                 game=NS(tid=tid, state="playing"), hub=NS(broadcast=lambda rec, skip=None: lobby.append(
                     O.read_pstr(rec, 2))))
        s.pvt = told.append

        def lobby_record(text):
            r = O.record(O.C_LOBBYCHAT)
            r[2:2 + 254] = O.pstr(text, 253).ljust(254, b"\0")
            return r
        await self.check("outland lobby chat", lambda t: s.on_lobby_chat(lobby_record(t)),
                         lambda: asyncio.sleep(0, lobby), lambda: told)

        def chat_record(text):
            r = O.record(O.C_CHAT)
            r[2:2 + 254] = O.pstr(text, 253).ljust(254, b"\0")
            return r
        await self.check("outland game chat", lambda t: s.on_chat(chat_record(t)),
                         lambda: self.table_said(bob, tid, 0), lambda: told)

    @pending("4")
    async def test_outland_reversi_public_talk_and_game_talk(self):
        from adapters import outland as O
        ann, bob, tid = await self.pair()
        told, talk = [], []
        noop = lambda: asyncio.sleep(0)  # noqa: E731
        member = NS(ids={"ann": 3}, send=lambda data: talk.append(data))
        gateway = bare(O.Session, self.srv, ann)
        s = O.ReversiService(gateway, NS(members=lambda: [member]), 0)
        s.poll_game, s._chat, s.server_id, s.send = noop, NS(handle=lambda t: asyncio.sleep(0, False)), 1, told.append
        s.game = NS(tid=tid, state="playing", started=True)
        s.notice = told.append

        def command(kind, text):
            body = O.rv_cstr(text, 240) if hasattr(O, "rv_cstr") else text.encode("mac_roman") + b"\0"
            return bytes([kind, len(body)]) + body

        def sent(data):
            return data.split(b"\x00")[0][3:].decode("mac_roman")

        async def talked():
            return [sent(d) for d in talk]
        refused = lambda: [self.decoded(t) for t in told]  # noqa: E731
        await self.check("outland reversi talk", lambda t: s.on_talk(command(O.RV_C_TALK, t)), talked, refused)
        await self.check("outland reversi game talk", lambda t: s.on_game_talk(command(O.RV_C_GAMETALK, t)),
                         lambda: self.table_said(bob, tid, 0), refused)

    @staticmethod
    def decoded(item):
        """A line the server's player showed: text, or a record's bytes."""
        if isinstance(item, str):
            return item
        return bytes(item).split(b"\x00")[-2 if bytes(item).endswith(b"\x00") else -1].decode("mac_roman", "replace")

    async def test_telnet_chat_screen(self):
        from adapters import telnet
        ann, bob, tid = await self.pair()
        g = object.__new__(telnet.GameBase)
        g.core, g.tid = Link(self.srv, ann), tid
        told = []

        async def speak(text):
            err = await g.chat(text)
            told.extend([err] if err else [])
        await self.check("telnet chat", speak, lambda: self.table_said(bob, tid, 0), lambda: told)

    @pending("4")
    async def test_rscards_bottom_line(self):
        from adapters import rscgames
        ann, bob, tid = await self.pair()
        told = []
        link = Link(self.srv, ann)
        g = object.__new__(rscgames.GameScreen)
        g.s = NS(req=link.req, say=told.append, name="ann")
        g.console, g.me, g.tid, g.over = NS(handle=lambda t: asyncio.sleep(0, False)), 0, tid, False
        g.playing, g.poll = lambda: False, lambda: asyncio.sleep(0)
        await self.check("rscards", lambda t: g.typed(t), lambda: self.table_said(bob, tid, 0), lambda: told)

    @pending("4")
    async def test_the_netboxes_chat_box(self):
        from adapters import nsp_netboxes
        ann, bob, tid = await self.pair()
        mine = []
        s = bare(nsp_netboxes.Session, self.srv, ann, tid=tid, last_typed=0, sid=1,
                 console=NS(handle=lambda text: asyncio.sleep(0, False)))
        s.say = lambda lines: asyncio.sleep(0, mine.extend([lines] if isinstance(lines, str) else lines))
        await self.check("netboxes", lambda t: s.typed(t), lambda: self.table_said(bob, tid, 0), lambda: mine)


if __name__ == "__main__":
    unittest.main()
