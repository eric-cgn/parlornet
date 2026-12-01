"""A plugin may not make an event of the kind RULES, BOARD or TURN, or of a kind that is not letters and digits
(docs/plugins.md). The core takes such a reply as a plugin error and uses nothing of it."""
import os
import shutil
import tempfile
import unittest

from rig import Rig, core

PLUGIN = '''
import json, sys
INFO = {"type": "odd", "ver": 1, "name": "Odd", "rules": ["standard"], "min": 2, "max": 2, "flags": []}

def op_info(req):
    return INFO

def op_new(req):
    return {"state": {"n": 0}, "events": [%(events)s]}

def op_view(req):
    return {"wire": [["X"]], "status": "ok"}

OPS = {"info": op_info, "new": op_new, "view": op_view}

def main():
    for line in sys.stdin:
        req = json.loads(line)
        try:
            reply = OPS[req["op"]](req)
        except Exception as e:
            reply = {"error": "plugin: %%s" %% e}
        sys.stdout.write(json.dumps(reply) + "\\n")
        sys.stdout.flush()

if __name__ == "__main__":
    main()
'''


class ReservedKinds(unittest.IsolatedAsyncioTestCase):
    async def start_with(self, events):
        d = tempfile.mkdtemp(prefix="pnodd")
        self.addCleanup(shutil.rmtree, d, True)
        os.mkdir(os.path.join(d, "odd"))
        with open(os.path.join(d, "odd", "plugin.py"), "w") as f:
            f.write(PLUGIN % {"events": events})
        rig = await Rig(plugin_dir=d).start()
        self.addCleanup(rig.stop)
        ann, bob = await rig.player("ann"), await rig.player("bob")
        tid = (await ann.req("NEW", "odd", "standard"))[-1].split("\t")[1]
        await ann.ok("JOIN", tid)
        return rig, tid, bob

    async def test_a_fine_event_is_used(self):
        rig, tid, bob = await self.start_with('["NEXT", "0"]')
        out = await bob.req("JOIN", tid)
        self.assertEqual(out[-1].split("\t")[0], "OK", out)
        self.assertEqual(rig.srv.tables[tid].status, "playing")

    async def test_the_reserved_kinds_and_odd_kinds_are_refused(self):
        for events in ('["BOARD"]', '["RULES", "1"]', '["TURN", "0"]', '["a b", "1"]', '[[]]', '["MO-VE"]'):
            with self.subTest(events=events):
                rig, tid, bob = await self.start_with(events)
                with self.assertRaises(core.PluginError):
                    await bob.req("JOIN", tid)
                self.assertNotEqual(rig.srv.tables[tid].status, "playing")


if __name__ == "__main__":
    unittest.main()
