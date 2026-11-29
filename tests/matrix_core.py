"""parlord for tests/test_matrix.py: the same server, with the per-address sign-up limit lifted (every test
player connects from 127.0.0.1, and the matrix signs up more names than the limit allows from one address).
Run as python -m tests.matrix_core with parlord's arguments.

When the environment names PARLORNET_TEST_TABLE_SEED, every table this core makes gets that seed, so its
deals, dice and shuffles are the same in every run. A real core draws each table's seed from the system's
secure generator (parlord.core.table_seed), and a test that needs a rack with a word in it must not depend
on that draw."""
import os
import runpy

from parlord import auth, core

auth.SIGNUPS_PER_SOURCE = (100000, 600)
if os.environ.get("PARLORNET_TEST_TABLE_SEED"):
    _seed = int(os.environ["PARLORNET_TEST_TABLE_SEED"])
    core.table_seed = lambda: _seed
runpy.run_module("parlord", run_name="__main__", alter_sys=True)
