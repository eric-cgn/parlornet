"""The length of a password: 8 to 28 characters, enforced by the server at sign-up, in a password change and in
the password= option of SIGNIN. Everything runs in this process with sign-in by password.
"""
import unittest

from rig import Rig, Writer, core, wire
from parlord import auth


def pw(n):
    """A password of n characters that has lowercase letters, capitals and digits."""
    return ("Ab1" + "x" * n)[:n]


class Passwords(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.r = await Rig(auth="password").start()
        self.addAsyncCleanup(self.r.stop)

    def session(self):
        sess = core.Session(Writer())
        sess.reader = None
        return sess

    async def req(self, sess, *fields):
        return await self.r.srv.dispatch(sess, wire.join(*fields))

    @staticmethod
    def said(out):
        """The INFO lines of a reply as one text."""
        return " ".join(l.split("\t", 1)[1] for l in out if l.startswith("INFO\t"))

    def asks(self, out):
        return [l.split("\t") for l in out if l.split("\t")[0] == "ASK"]

    async def register(self, name, password):
        """Sign up with the password -> the session, signed in."""
        sess = self.session()
        out = await self.req(sess, "REGISTER", name)
        self.assertEqual(self.asks(out)[0][1:2], ["password"], out)
        out = await self.req(sess, "ANSWER", "password", password)
        self.assertEqual(self.asks(out)[0][1:2], ["confirm"], out)
        out = await self.req(sess, "ANSWER", "confirm", password)
        self.assertEqual(out, ["OK\t-"], out)
        return sess

    # ---- the rule --------------------------------------------------------------------------------------
    def test_the_limits_are_8_and_28(self):
        self.assertEqual((auth.PW_MIN, auth.PW_MAX), (8, 28))
        self.assertIn("at least 8 characters (at most 28)", auth.PW_RULE)
        self.assertIsNone(auth.password_problem(pw(8)))
        self.assertIsNone(auth.password_problem(pw(28)))
        self.assertIn("too short", auth.password_problem(pw(7)))
        self.assertIn("too long", auth.password_problem(pw(29)))

    # ---- sign-up ---------------------------------------------------------------------------------------
    async def test_sign_up_refuses_a_password_of_31_characters_and_says_why(self):
        sess = self.session()
        await self.req(sess, "REGISTER", "ann")
        out = await self.req(sess, "ANSWER", "password", pw(31))
        text = self.said(out)
        self.assertIn("too long", text)
        self.assertIn("at most 28", text)
        self.assertEqual(self.asks(out)[0][1:3], ["password", "Choose a password"])      # asked again
        self.assertTrue(all(len(l) <= 127 for l in out), out)

    async def test_sign_up_refuses_29_and_7_characters_and_takes_28_and_8(self):
        sess = self.session()
        await self.req(sess, "REGISTER", "ann")
        for bad, word in ((pw(29), "too long"), (pw(7), "too short"), (pw(1), "too short")):
            out = await self.req(sess, "ANSWER", "password", bad)
            self.assertIn(word, " ".join(out), len(bad))
            self.assertEqual(self.asks(out)[0][1], "password")
        out = await self.req(sess, "ANSWER", "password", pw(28))
        self.assertEqual(self.asks(out)[0][1], "confirm")
        self.assertEqual(await self.req(sess, "ANSWER", "confirm", pw(28)), ["OK\t-"])
        sess = self.session()
        await self.req(sess, "REGISTER", "bob")
        await self.req(sess, "ANSWER", "password", pw(8))
        self.assertEqual(await self.req(sess, "ANSWER", "confirm", pw(8)), ["OK\t-"])

    async def test_a_password_longer_than_an_answer_is_still_refused(self):
        sess = self.session()
        await self.req(sess, "REGISTER", "ann")
        out = await self.req(sess, "ANSWER", "password", pw(70))        # an answer is cut to 64 characters first
        self.assertIn("too long", " ".join(out))

    async def test_a_password_that_the_confirmation_does_not_match_is_asked_again(self):
        sess = self.session()
        await self.req(sess, "REGISTER", "ann")
        await self.req(sess, "ANSWER", "password", pw(20))
        out = await self.req(sess, "ANSWER", "confirm", pw(21))
        self.assertIn("did not match", " ".join(out))
        self.assertEqual(self.asks(out)[0][1], "password")

    async def test_register_takes_no_password_option(self):
        sess = self.session()
        out = await self.req(sess, "REGISTER", "ann", "password=" + pw(10))
        self.assertEqual(out[0].split("\t")[:2], ["ERROR", "BADOPT"])

    # ---- the password= option of SIGNIN ----------------------------------------------------------------
    async def test_signin_refuses_a_password_option_of_31_characters_with_a_clear_message(self):
        await self.register("ann", pw(20))
        sess = self.session()
        out = await self.req(sess, "SIGNIN", "ann", "password=" + pw(31))
        self.assertEqual(out, ["ERROR\tSYNTAX\ta password is at most 28 characters"])
        out = await self.req(sess, "SIGNIN", "ann", "password=" + pw(29))
        self.assertEqual(out[0].split("\t")[:2], ["ERROR", "SYNTAX"])

    async def test_signin_takes_a_password_option_up_to_28_characters(self):
        await self.register("ann", pw(28))
        await self.register("bob", pw(8))
        sess = self.session()
        self.assertEqual(await self.req(sess, "SIGNIN", "ann", "password=" + pw(28)), ["OK\t-"])
        sess = self.session()
        self.assertEqual(await self.req(sess, "SIGNIN", "bob", "password=" + pw(8)), ["OK\t-"])

    async def test_signin_with_a_wrong_password_of_a_good_length_is_not_a_syntax_error(self):
        await self.register("ann", pw(20))
        sess = self.session()
        out = await self.req(sess, "SIGNIN", "ann", "password=" + pw(28))
        self.assertEqual(out[-1].split("\t")[:2], ["ERROR", "WRONG"])
        sess = self.session()
        out = await self.req(sess, "SIGNIN", "ann", "password=" + pw(3))
        self.assertEqual(out[-1].split("\t")[:2], ["ERROR", "WRONG"])

    async def test_signin_with_an_empty_password_option_is_refused(self):
        sess = self.session()
        out = await self.req(sess, "SIGNIN", "ann", "password=")
        self.assertEqual(out[0].split("\t")[:2], ["ERROR", "SYNTAX"])

    async def test_a_password_answer_of_the_asked_sign_in_is_not_cut_by_the_rule_of_the_option(self):
        await self.register("ann", pw(25))
        sess = self.session()
        out = await self.req(sess, "SIGNIN", "ann")
        self.assertEqual(self.asks(out)[0][1], "password")
        self.assertEqual(await self.req(sess, "ANSWER", "password", pw(25)), ["OK\t-"])

    # ---- changing the password -------------------------------------------------------------------------
    async def change(self, sess, current):
        out = await self.req(sess, "PASSWORD")
        self.assertEqual(self.asks(out)[0][1], "current", out)
        out = await self.req(sess, "ANSWER", "current", current)
        self.assertEqual(self.asks(out)[0][1:3], ["password", "New password"], out)

    async def test_a_password_change_refuses_31_characters_and_7(self):
        sess = await self.register("ann", pw(20))
        await self.change(sess, pw(20))
        out = await self.req(sess, "ANSWER", "password", pw(31))
        self.assertIn("too long", self.said(out))
        self.assertIn("at most 28", self.said(out))
        self.assertEqual(self.asks(out)[0][1:3], ["password", "New password"])
        out = await self.req(sess, "ANSWER", "password", pw(7))
        self.assertIn("too short", " ".join(out))
        self.assertEqual(self.asks(out)[0][1], "password")

    async def test_a_password_change_takes_28_characters_and_the_new_one_signs_in(self):
        sess = await self.register("ann", pw(20))
        await self.change(sess, pw(20))
        out = await self.req(sess, "ANSWER", "password", pw(28))
        self.assertEqual(self.asks(out)[0][1], "confirm")
        out = await self.req(sess, "ANSWER", "confirm", pw(28))
        self.assertEqual(out[-1].split("\t")[0], "OK", out)
        other = self.session()
        self.assertEqual(await self.req(other, "SIGNIN", "ann", "password=" + pw(28)), ["OK\t-"])
        other = self.session()
        out = await self.req(other, "SIGNIN", "ann", "password=" + pw(20))
        self.assertEqual(out[-1].split("\t")[:2], ["ERROR", "WRONG"])

    async def test_a_password_change_takes_8_characters(self):
        sess = await self.register("ann", pw(20))
        await self.change(sess, pw(20))
        await self.req(sess, "ANSWER", "password", pw(8))
        out = await self.req(sess, "ANSWER", "confirm", pw(8))
        self.assertEqual(out[-1].split("\t")[0], "OK", out)

    async def test_the_current_password_is_not_held_to_the_new_length(self):
        sess = await self.register("ann", pw(28))
        await self.change(sess, pw(28))                      # a 28 character current password is right


if __name__ == "__main__":
    unittest.main()
