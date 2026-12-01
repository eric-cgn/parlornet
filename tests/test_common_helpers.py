"""The shared helpers that the line-based game-network extensions use (adapters/common.py): sign_in_lines and the
chat checks. They run against the core in this process (tests/rig.py), through a CoreClient whose requests go
straight to the core's dispatch."""
import os
import sys
import unittest

from rig import Rig, RigConn, Writer, never

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from parlord import core, wire  # noqa: E402
from adapters.common import CoreClient, CoreError, check_say, chat_field, say_at_table, sign_in_lines  # noqa: E402


class Conn(CoreClient):
    """A CoreClient on a fresh session of the core in this process: nobody signed in yet."""

    def __init__(self, rig):
        super().__init__(None, None)
        self.rig = rig
        self.sess = core.Session(Writer(), frontend="ios")
        self.sess.reader = None
        self.sess.read = never
        self.auth = rig.srv.auth.signin.name
        self.signup = rig.srv.auth.signup.name

    async def req(self, *fields):
        out = await self.rig.srv.dispatch(self.sess, wire.join(*fields))
        return out[:-1], out[-1]


class Typed:
    """The prompt of a client: the answers a person types, in order, and the questions it was asked."""

    def __init__(self, *answers):
        self.answers, self.asked, self.shown = list(answers), [], []

    async def prompt(self, label, secret):
        self.asked.append((label, secret))
        return self.answers.pop(0) if self.answers else ""

    async def show(self, lines):
        self.shown += lines


class SignInNone(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.rig = await Rig(auth="none").start()

    async def asyncTearDown(self):
        await self.rig.stop()

    async def test_a_name_alone_signs_in_and_a_new_name_signs_up(self):
        for mode in ("any", "signin"):
            c = Conn(self.rig)
            self.assertIsNone(await sign_in_lines(c, "ann" + mode[:2], "ignored", mode=mode))
            self.assertEqual(c.name, "ann" + mode[:2])
            self.assertTrue(c.sid)

    async def test_a_second_connection_of_a_known_name_signs_in(self):
        self.assertIsNone(await sign_in_lines(Conn(self.rig), "bo", None))
        self.assertIsNone(await sign_in_lines(Conn(self.rig), "bo", None, mode="signin"))

    async def test_signup_mode_refuses_a_taken_name(self):
        await self.rig.player("cy")
        why = await sign_in_lines(Conn(self.rig), "cy", None, mode="signup")
        self.assertIn("cy", why)


class SignInPassword(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.rig = await Rig(auth="password").start()

    async def asyncTearDown(self):
        await self.rig.stop()

    async def make(self, name, pw="Correct Horse 42"):
        """An account with this password, made as a person does at the prompt."""
        t = Typed(pw, pw)
        self.assertIsNone(await sign_in_lines(Conn(self.rig), name, None, t.prompt, t.show, "any"))
        return pw

    async def test_a_sign_up_asks_for_the_password_twice_at_the_prompt(self):
        t = Typed("Correct Horse 42", "Correct Horse 42")
        c = Conn(self.rig)
        self.assertIsNone(await sign_in_lines(c, "ann", None, t.prompt, t.show, "any"))
        self.assertEqual(len(t.asked), 2)
        self.assertTrue(all(secret for _, secret in t.asked))
        self.assertEqual(c.name, "ann")

    async def test_the_password_field_answers_the_credential_question_and_asks_nothing(self):
        pw = await self.make("bo")
        t = Typed()
        c = Conn(self.rig)
        sent = []
        req = c.req

        async def recording(*fields):
            sent.append(fields)
            return await req(*fields)
        c.req = recording
        self.assertIsNone(await sign_in_lines(c, "bo", pw, t.prompt, t.show, "signin"))
        self.assertEqual(t.asked, [])
        self.assertEqual([f[0] for f in sent], ["SIGNIN", "ANSWER"])
        self.assertFalse(any(pw in f for f in sent[0]), "the password was in SIGNIN")

    async def test_a_wrong_password_is_the_cores_reason_without_the_wait(self):
        await self.make("cy")
        why = await sign_in_lines(Conn(self.rig), "cy", "Wrong Horse 42", None, None, "signin")
        self.assertTrue(why and not why.startswith("wait="), why)

    async def test_a_password_longer_than_the_most_is_refused(self):
        await self.make("di")
        why = await sign_in_lines(Conn(self.rig), "di", "x" * 40, None, None, "signin")
        self.assertTrue(why, why)

    async def test_an_unknown_name_in_signin_mode_gives_the_text_unknown(self):
        why = await sign_in_lines(Conn(self.rig), "ed", "Correct Horse 42", None, None, "signin", unknown="No ed here.")
        self.assertEqual(why, "No ed here.")

    async def test_a_client_that_cannot_prompt_signs_up_with_its_password_field(self):
        c = Conn(self.rig)
        self.assertIsNone(await sign_in_lines(c, "flo", "Correct Horse 42", None, None, "any"))
        self.assertIn("flo", self.rig.srv.players)
        again = await sign_in_lines(Conn(self.rig), "flo", "Correct Horse 42", None, None, "signin")
        self.assertIsNone(again)

    async def test_a_client_that_cannot_prompt_is_told_when_there_is_no_password(self):
        why = await sign_in_lines(Conn(self.rig), "hal", None, None, None, "any")
        self.assertIn("password", why)
        self.assertNotIn("hal", self.rig.srv.players)

    async def test_with_prompts_the_field_answers_the_first_credential_question_only(self):
        pw = await self.make("gus")
        t = Typed()
        c = Conn(self.rig)
        self.assertIsNone(await sign_in_lines(c, "gus", pw, t.prompt, t.show, "any"))
        self.assertEqual((t.asked, c.name), ([], "gus"))


class SignUpByEmail(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.rig = Rig(auth="password")
        self.rig.srv = core.Server(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "plugins"),
                                   db=":memory:", auth="password", signup="email")
        self.rig.srv.settings["email.transport"] = "log"
        await self.rig.start()

    async def asyncTearDown(self):
        await self.rig.stop()

    async def test_a_free_name_is_confirmed_before_the_address_is_asked(self):
        t = Typed("y", "")
        why = await sign_in_lines(Conn(self.rig), "eve", None, t.prompt, t.show, "any")
        self.assertEqual([label for label, _ in t.asked], ["Sign up as eve? (y/n)", "Email address"])
        self.assertEqual(t.shown[0], "eve is not signed up on this server.")
        self.assertTrue(why.startswith("No answer came to: Email address"), why)

    async def test_no_makes_no_account_and_asks_nothing_more(self):
        t = Typed("n")
        why = await sign_in_lines(Conn(self.rig), "eve", None, t.prompt, t.show, "any")
        self.assertEqual((why, len(t.asked)), ("Not signed up", 1))
        self.assertNotIn("eve", self.rig.srv.players)

    async def test_another_answer_is_asked_again(self):
        t = Typed("maybe", "no")
        why = await sign_in_lines(Conn(self.rig), "eve", None, t.prompt, t.show, "any")
        self.assertEqual((why, len(t.asked)), ("Not signed up", 2))

    async def test_a_client_that_cannot_prompt_goes_straight_to_the_sign_up(self):
        why = await sign_in_lines(Conn(self.rig), "eve", None, None, None, "any")
        self.assertTrue(why and not why.startswith("Sign up"), why)


class LineLength(unittest.IsolatedAsyncioTestCase):
    def test_the_one_guard_takes_127_characters_and_refuses_128(self):
        from adapters.common import MAX_LINE, check_line
        self.assertEqual(MAX_LINE, 127)
        fields = ["EVENTS", "12", "kinds=" + "A" * 111]
        self.assertIs(check_line(fields), fields)
        with self.assertRaises(CoreError) as e:
            check_line(["EVENTS", "12", "kinds=" + "A" * 112])
        self.assertEqual(e.exception.code, "TOOLONG")

    async def test_a_request_of_more_than_127_characters_is_not_sent(self):
        w = Writer()
        c = CoreClient(None, w)
        with self.assertRaises(CoreError) as e:
            await c._req("EVENTS", "12", "34", "kinds=" + "A" * 109)       # 128 characters
        self.assertEqual(e.exception.code, "TOOLONG")
        self.assertEqual(w.data, b"")

    async def test_a_request_of_exactly_127_characters_is_sent(self):
        w = Writer()
        c = CoreClient(None, w)
        fields = ["EVENTS", "12", "kinds=" + "A" * 111]
        self.assertEqual(len("\t".join(fields)), 127)

        async def line():
            return "OK"
        c.readline = line
        await c._req(*fields)
        self.assertEqual(w.data, ("\t".join(fields) + "\r\n").encode())


class Chat(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.rig = await Rig().start()
        self.ann = await self.rig.player("ann")
        self.bob = await self.rig.player("bob")
        out = await self.ann.req("NEW", "reversi", "standard")
        self.tid = out[-1].split("\t")[1]
        await self.ann.ok("JOIN", self.tid, "0")
        await self.bob.ok("JOIN", self.tid, "1")

    async def asyncTearDown(self):
        await self.rig.stop()

    def test_chat_field_turns_a_tab_into_four_spaces_and_drops_other_controls(self):
        self.assertEqual(chat_field("a\tb\r\nc\x00 "), "a    bc")
        self.assertEqual(chat_field("x" * 100, 70), "x" * 70)

    async def test_check_say_gives_the_text_to_show(self):
        self.assertEqual(await check_say(RigConn(self.ann).req, "hello there"), ("hello there", ""))

    async def test_a_tab_is_four_spaces_in_what_is_said(self):
        text, why = await say_at_table(RigConn(self.ann).req, self.tid, "a\tb")
        self.assertEqual((text, why), ("a    b", ""))
        out = await self.bob.ok("EVENTS", self.tid, "0", "kinds=CHAT")
        self.assertIn("CHAT\t0\ta    b", "\n".join(out))

    async def test_nothing_to_say_is_not_sent(self):
        self.assertEqual(await check_say(RigConn(self.ann).req, " \t "), ("", "There is nothing to say."))

    async def test_a_chat_that_is_off_is_a_sentence_for_the_player(self):
        self.rig.srv.settings["chat.mode"] = "off"
        text, why = await say_at_table(RigConn(self.ann).req, self.tid, "hi")
        self.assertEqual(text, "")
        self.assertTrue(why.startswith("Chat is turned off"), why)

    async def test_a_phrase_number_says_the_phrase(self):
        self.rig.srv.settings["chat.mode"] = "preset"
        text, why = await say_at_table(RigConn(self.ann).req, self.tid, "1")
        self.assertEqual((text, why), ("Hello!", ""))
        text, why = await say_at_table(RigConn(self.ann).req, self.tid, "my own words")
        self.assertTrue(why.startswith("Chat here uses set phrases"), why)


if __name__ == "__main__":
    unittest.main()
