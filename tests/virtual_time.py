"""An event loop whose clock stands still until nothing can happen.

A test that waits for a timer (a window of one second, a limit of a few seconds) normally depends on the
machine: when the loop is stalled for about the length of the wait, the timers and the traffic come in a different
order than the test expects. In this loop the clock moves only when every task is waiting, no socket has bytes to
read or a place to write, and no work is running in a thread. It then jumps to the next timer. The order of the
events is the same on every machine, and a wait of a minute takes no time.

The core, the extensions and the test's own connections run in this one loop, so no byte comes from outside it.
Work that goes to a thread (asyncio.to_thread, run_in_executor) holds the clock where it is until it is done. A
test that starts a program of its own cannot use this loop, because the program's replies would arrive after the
clock had jumped.

    class Mine(VirtualTime, unittest.IsolatedAsyncioTestCase):
        ...

The code under test must read the clock through the loop (loop.time(), asyncio.sleep, wait_for). Code that calls
time.monotonic() directly needs the patch that clock_of() makes.
"""
import asyncio
import selectors
import time
from unittest import mock

SETTLE = 0.002          # real seconds to let bytes that a write has just sent show up on the other socket


class _Selector:
    """The loop's selector, which jumps the clock instead of sleeping when nothing else can happen."""

    def __init__(self, real, loop):
        self._real, self._loop = real, loop

    def __getattr__(self, name):
        return getattr(self._real, name)

    def select(self, timeout=None):
        events = self._real.select(0)
        if events or timeout == 0:
            return events
        if self._loop.threads:
            # a thread is working: its result comes in real time, and the clock waits for it
            return self._real.select(0.01 if timeout is None else min(timeout, 0.01))
        events = self._real.select(SETTLE)
        if events or timeout is None:
            return events or self._real.select(None)
        self._loop.now += timeout
        return []


class VirtualLoop(asyncio.SelectorEventLoop):
    def __init__(self):
        super().__init__(selectors.DefaultSelector())
        self.now = 1000.0
        self.threads = 0
        self._selector = _Selector(self._selector, self)

    def time(self):
        return self.now

    def run_in_executor(self, executor, func, *args):
        future = super().run_in_executor(executor, func, *args)
        self.threads += 1
        future.add_done_callback(self._thread_done)
        return future

    def _thread_done(self, future):
        self.threads -= 1

    async def subprocess_exec(self, *args, **kwargs):
        raise RuntimeError("a program started in a VirtualLoop would answer after the clock had jumped")

    subprocess_shell = subprocess_exec


class VirtualTime:
    """A mixin for unittest.IsolatedAsyncioTestCase: its tests run in a VirtualLoop."""

    loop_factory = VirtualLoop

    def _setupAsyncioRunner(self):
        self._asyncioRunner = asyncio.Runner(debug=True, loop_factory=VirtualLoop)


class _Time:
    """The time module, with monotonic() on the loop's clock."""

    def __init__(self, loop):
        self._loop = loop

    def monotonic(self):
        return self._loop.time()

    def __getattr__(self, name):
        return getattr(time, name)


def clock_of(module, loop):
    """A patch that makes the module's time.monotonic() read the loop's clock, for the time of a with block."""
    return mock.patch.object(module, "time", _Time(loop))
