"""Runs the whole test suite on several cores.

    python3 tests/run_tests.py                 # every test module, one worker per CPU
    python3 tests/run_tests.py -j 4            # four workers (or PARLOR_TEST_JOBS=4)
    PARLOR_TESTS=fast python3 tests/run_tests.py     # the fast tests only, as CI runs them
    python3 tests/run_tests.py test_core test_bot    # just these modules
    python3 tests/run_tests.py --plan          # print the shards and stop

It finds the test modules the way "python3 -m unittest discover -s tests" does (every tests/test*.py) and runs
the same tests. The modules are split into shards, one per worker, by how long each takes, and each shard runs
in a Python process of its own. The seconds are in tests/module_weights.json, one set for the whole suite and
one for PARLOR_TESTS=fast. A module with no entry counts as the average of the others.

What the workers share. Nothing on disk: every test that needs a folder or a file makes its own with tempfile,
the servers get ":memory:" or a database in that folder, and no test writes into the repository. Nothing in
the environment: the tests that set a variable do it in their own process and put it back. The ports are the
one shared thing. procs.free_port() picks a free port below the kernel's range for ports it gives out, and two
workers could pick the same one between the check and the server's start, so each worker draws from its own
slice of the range (the worker's number reaches procs.py in PARLOR_TEST_SHARD). Ports that a test asks the
kernel for (port 0) lie in the kernel's range and cannot meet those. The check for processes left behind
(test_zz_leftovers.py) only sees the processes of its own worker, so it runs at the end of every shard, and it
counts once in the totals.

The output of every shard is printed as it comes, each line starting with the shard's number. A module that
passes prints one line with its tests, skips and seconds. A module that fails prints unittest's report at
once. At the end the run prints one line per shard and the totals, and exits with 1 when a shard failed.

    python3 tests/run_tests.py --update-weights      # run everything and write the measured seconds to the file

A single test or module runs the usual way, for example
    python3 -m unittest discover -s tests -p test_core.py
or, from the tests folder, python3 -m unittest test_core.Persistence.
"""
import argparse
import glob
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
WEIGHTS = os.path.join(HERE, "module_weights.json")
LAST = "test_zz_leftovers"      # the check for processes left behind: it runs last, in every shard


PENDING = os.path.join(HERE, "pending_stages.json")


def pending():
    """{module: the stage of the protocol cutover that moves it}: test modules that need a server extension or a
    client that has not moved to the new protocol yet (docs/design/table-events.md, section 7). The runner leaves
    them out and says so. The stage that moves a module removes its line."""
    try:
        with open(PENDING) as f:
            return json.load(f)
    except OSError:
        return {}


def modules():
    """The test modules, as unittest discover finds them in tests/ (files named test*.py), in name order, without
    the pending ones."""
    skip = pending()
    return sorted(m for m in (os.path.splitext(os.path.basename(p))[0] for p in glob.glob(os.path.join(HERE, "test*.py")))
                  if m not in skip)


def mode():
    """The key of the seconds in the weights file: "fast" when PARLOR_TESTS=fast, else "all"."""
    return "fast" if os.environ.get("PARLOR_TESTS", "").strip().lower() == "fast" else "all"


def read_weights():
    try:
        with open(WEIGHTS) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def load_weights():
    return {k: float(v) for k, v in read_weights().get(mode(), {}).items()}


def plan(names, jobs, weights):
    """Split names into at most jobs shards of about the same total weight: the heaviest module goes to the
    lightest shard, until none is left. -> [(seconds, [module, ...]), ...], the longest shard first."""
    known = [weights[n] for n in names if n in weights]
    guess = sum(known) / len(known) if known else 1.0
    shards = [[0.0, []] for _ in range(max(1, min(jobs, len(names))))]
    for n in sorted(names, key=lambda n: (-weights.get(n, guess), n)):
        s = min(shards, key=lambda s: (s[0], len(s[1])))
        s[0] += weights.get(n, guess)
        s[1].append(n)
    shards = [(w, sorted(ms)) for w, ms in shards if ms]
    return sorted(shards, key=lambda s: -s[0])


# ---- a worker: one shard, in its own process ---------------------------------------------------------------

def worker(names, result_path):
    """Run the modules in names, one after the other, and write what happened to result_path as JSON."""
    sys.path.insert(0, HERE)
    sys.path.insert(0, ROOT)
    os.chdir(ROOT)
    loader = unittest.TestLoader()
    out = {}
    for name in names:
        suite = loader.loadTestsFromName(name)
        report = _Report()
        began = time.monotonic()
        result = unittest.TextTestRunner(stream=report, verbosity=1).run(suite)
        secs = time.monotonic() - began
        bad = len(result.failures) + len(result.errors) + len(result.unexpectedSuccesses)
        out[name] = {"run": result.testsRun, "skipped": len(result.skipped), "failed": bad, "seconds": round(secs, 2)}
        line = "%-28s %4d tests %4d skipped %7.1f s" % (name, result.testsRun, len(result.skipped), secs)
        if bad:
            print("%s  FAILED (%d)\n%s" % (line, bad, report.text()), flush=True)
        else:
            print(line + "  ok", flush=True)
    with open(result_path, "w") as f:
        json.dump(out, f)
    return 1 if any(m["failed"] for m in out.values()) else 0


class _Report:
    """The stream for unittest's own report of one module: kept, and shown only when the module fails."""

    def __init__(self):
        self.parts = []

    def write(self, s):
        self.parts.append(s)

    def flush(self):
        pass

    def text(self):
        return "".join(self.parts).rstrip("\n")


# ---- the runner ---------------------------------------------------------------------------------------------

def stream(proc, label, lock):
    for raw in iter(proc.stdout.readline, b""):
        line = raw.decode("utf-8", "replace").rstrip("\r\n")
        with lock:
            print("[%s] %s" % (label, line), flush=True)


def run(names, jobs, weights, update):
    shards = plan([n for n in names if n != LAST], jobs, weights)
    if LAST in names:
        shards = [(w, ms + [LAST]) for w, ms in shards]
    total = len(shards)
    width = len(str(total))
    lock = threading.Lock()
    began = time.monotonic()
    work = tempfile.mkdtemp(prefix="parlor-shards-")
    running = []
    for i, (expect, ms) in enumerate(shards, 1):
        label = "%*d/%d" % (width, i, total)
        path = os.path.join(work, "shard%d.json" % i)
        env = dict(os.environ, PARLOR_TEST_SHARD="%d/%d" % (i - 1, total), PYTHONUNBUFFERED="1")
        p = subprocess.Popen([sys.executable, os.path.abspath(__file__), "--worker", path] + ms, cwd=ROOT, env=env,
                             stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        t = threading.Thread(target=stream, args=(p, label, lock), daemon=True)
        t.start()
        running.append({"n": i, "label": label, "p": p, "t": t, "path": path, "modules": ms, "expect": expect,
                        "began": time.monotonic(), "secs": None})
    print("%d shards, %d modules; planned %s s" % (total, len(names), ", ".join("%.0f" % s for s, _ in shards)),
          flush=True)
    try:
        pending = list(running)
        while pending:
            for s in list(pending):
                if s["p"].poll() is not None:
                    s["secs"] = time.monotonic() - s["began"]
                    s["t"].join()
                    pending.remove(s)
                    with lock:
                        print("[%s] shard finished in %.1f s (exit %s)" % (s["label"], s["secs"], s["p"].returncode),
                              flush=True)
            time.sleep(0.2)
    except KeyboardInterrupt:
        for s in running:
            if s["p"].poll() is None:
                s["p"].send_signal(2)
        for s in running:
            s["p"].wait()
        return 130
    wall = time.monotonic() - began

    modules_done, failed_shards = {}, []
    print("\nShards", flush=True)
    for s in running:
        try:
            with open(s["path"]) as f:
                got = json.load(f)
        except (OSError, ValueError):
            got = None
        if got is None or s["p"].returncode != 0:
            failed_shards.append(s["n"])
        tests = sum(m["run"] for m in (got or {}).values())
        skipped = sum(m["skipped"] for m in (got or {}).values())
        print("  shard %*d: %7.1f s (planned %5.0f) %5d tests %4d skipped  %s  %s" % (
            width, s["n"], s["secs"], s["expect"], tests, skipped,
            "ok" if s["n"] not in failed_shards else "FAILED" + ("" if got else " (no result)"),
            " ".join(m.replace("test_", "") for m in s["modules"] if m != LAST)), flush=True)
        for name, m in (got or {}).items():
            modules_done[name] = m                  # the leftovers check is in every shard and counts once
    run_n = sum(m["run"] for m in modules_done.values())
    skip_n = sum(m["skipped"] for m in modules_done.values())
    missing = sorted(set(names) - set(modules_done))
    ok = not failed_shards and not missing and not any(m["failed"] for m in modules_done.values())
    busy = sum(s["secs"] for s in running)
    print("\nRan %d tests in %.1f s on %d workers (shards busy %.0f s, so %.1fx; longest %.1f s, shortest %.1f s)" % (
        run_n, wall, total, busy, busy / wall if wall else 0, max(s["secs"] for s in running),
        min(s["secs"] for s in running)))
    print("skipped=%d" % skip_n)
    if missing:
        print("No result from: %s" % " ".join(missing))
    bad = sorted(n for n, m in modules_done.items() if m["failed"])
    if bad:
        print("Failed: %s" % " ".join(bad))
    print("OK" if ok else "FAILED (shards: %s)" % (", ".join(map(str, failed_shards)) or "none; see the modules above"),
          flush=True)
    if update:
        write_weights({n: m["seconds"] for n, m in modules_done.items()})
        print("wrote %s" % os.path.relpath(WEIGHTS, ROOT))
    return 0 if ok else 1


def write_weights(seconds):
    """Store the seconds of this run (for the fast or the whole suite) and keep the other set as it is."""
    weights = read_weights()
    weights[mode()] = {n: round(s, 1) for n, s in sorted(seconds.items())}
    with open(WEIGHTS, "w") as f:
        f.write("{\n")
        for j, (kind, per) in enumerate(sorted(weights.items())):
            f.write('  "%s": {\n' % kind)
            f.write(",\n".join('    "%s": %s' % item for item in sorted(per.items())))
            f.write("\n  }%s\n" % ("," if j < len(weights) - 1 else ""))
        f.write("}\n")


def main(argv=None):
    ap = argparse.ArgumentParser(description="Run the tests on several cores.")
    ap.add_argument("modules", nargs="*", help="test modules to run (default: all of tests/test*.py)")
    ap.add_argument("-j", "--jobs", type=int, help="workers (default: PARLOR_TEST_JOBS, else the CPU count)")
    ap.add_argument("--plan", action="store_true", help="print the shards and stop")
    ap.add_argument("--update-weights", action="store_true", help="write the measured seconds to module_weights.json")
    ap.add_argument("--worker", metavar="RESULT", help=argparse.SUPPRESS)
    args = ap.parse_args(argv)
    if args.worker:
        return worker(args.modules, args.worker)
    jobs = args.jobs or int(os.environ.get("PARLOR_TEST_JOBS") or 0) or os.cpu_count() or 1
    names = modules()
    left_out = pending()
    if left_out and not args.modules:
        print("pending until the stage that moves them (tests/pending_stages.json): %s"
              % ", ".join("%s (%s)" % kv for kv in sorted(left_out.items())), flush=True)
    if args.modules:
        names = [n.replace(".py", "").replace("tests/", "") for n in args.modules]
        unknown = [n for n in names if n not in modules() and n not in left_out]
        if unknown:
            ap.error("no such test module: %s" % " ".join(unknown))
    weights = load_weights()
    if args.plan:
        for i, (w, ms) in enumerate(plan([n for n in names if n != LAST], jobs, weights), 1):
            print("shard %d: %5.0f s  %s" % (i, w, " ".join(ms)))
        return 0
    return run(names, max(1, jobs), weights, args.update_weights)


if __name__ == "__main__":
    sys.exit(main())
