"""The blocking client of the public port that the tests of the extensions use (tests/native_client.py)."""
import unittest

import procs
from native_client import Native, password_for
from test_core import free_port, make_keys, stack_args
from speed import slow


@slow
class Client(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.core, cls.fe = free_port(), free_port()
        cls.procs = procs.owned(cls)
        cls.procs.append(procs.spawn(*stack_args(cls.core, cls.fe, make_keys("bot")), "--auth", "password"))

    @classmethod
    def tearDownClass(cls):
        procs.stop_all(cls.procs)

    def test_an_account_with_a_password_signs_in_with_it(self):
        pw = password_for(self.core, "ann")
        n = Native(self.core, "ann", pw)
        self.addCleanup(n.close)
        self.assertEqual(n.req("NEW", "reversi", "standard")[-1].split("\t")[0], "OK")

    def test_a_wrong_password_is_refused(self):
        password_for(self.core, "bob")
        with self.assertRaises(AssertionError):
            Native(self.core, "bob", "Wrong-Pass-word")


if __name__ == "__main__":
    unittest.main()
