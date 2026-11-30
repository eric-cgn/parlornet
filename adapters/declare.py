"""A server extension tells the core which protocol it serves (docs/protocol.md, Services;
docs/design/protocol-declarations.md).

Each extension that players connect to has a PROTOCOL: (key, name, one-line description), such as
("IOS", "Internet Othello Server (IOS)", "Reversi for clients of the Internet Othello Server"). At start it
calls start(args, PROTOCOL): one connection to the core is kept open for the declaration, which sends

    SERVICE key port name description

and sends it again every EVERY seconds, which also keeps the connection from going idle. When the name and the
description do not fit one line of 78 characters, the declaration is two requests: SERVICE key port name, and
then SERVICE key with an empty port and an empty name and the description. The core lists the service
(SERVICES) while that connection is open, so a stopped extension drops off the list.

The core reads the terms page itself (docs/protocol.md, Terms page), so an extension that serves the page says
nothing about it here.

Starting the declaration starts the extension's analytics reporting too (adapters/report.py).

port is the port players connect to: --public-port when the extension listens on another one (a container
port published under another number, as Outland's 4000 is published as 6506), else --port.
"""
import asyncio
import ssl

from . import report
from .common import CoreClient, CoreError

EVERY = 300         # seconds between declarations: well under the core's idle limit (Limits.idle_secs, 900)
RETRY = 10          # seconds before connecting again after the core went away
_tasks = set()      # the running declarations (a task nobody holds may be collected)


def add_args(ap):
    ap.add_argument("--public-port", type=int, default=None,
                    help="the port players connect to, when it is not --port (a published container port); "
                         "declared to the core")


LINE_MAX = 78       # the longest request line, without its line ending


def requests(protocols):
    """The requests that declare services: [(key, port, name, description)] -> a list of requests, each a list of
    fields. A service whose line does not fit 78 characters with its description is declared without it, and
    the description follows in a request of its own."""
    out = []
    for key, port, name, desc in protocols:
        whole = ["SERVICE", key, str(port), name] + ([desc] if desc else [])
        if len("\t".join(whole)) <= LINE_MAX:
            out.append(whole)
        else:
            out += [whole[:4], ["SERVICE", key, "", "", desc]]
    return out


async def keep_declared(host, port, protocols, key_file=None, every=EVERY, retry=RETRY):
    """Declare services to the core at host:port and keep them declared, until canceled."""
    while True:
        core = None
        try:
            core = await CoreClient.connect(host, port, key_file)
            while True:
                for fields in requests(protocols):
                    await core.req(*fields)
                try:
                    got = await asyncio.wait_for(core.r.readline(), every)
                except asyncio.TimeoutError:
                    continue
                if not got:
                    break           # the core closed the connection
        except (OSError, CoreError, ssl.SSLError, asyncio.TimeoutError, asyncio.IncompleteReadError):
            pass
        finally:
            if core is not None:
                core.close()
        await asyncio.sleep(retry)


def start(args, protocol, key_file=None):
    """Start declaring protocol (key, name, description) for an extension with these arguments (--port,
    --public-port, --core). It also starts the extension's reporting of analytics events (adapters/report.py).
    Returns the task."""
    report.start(args, key_file)
    key, name, desc = protocol
    port = getattr(args, "public_port", None) or args.port
    t = asyncio.ensure_future(keep_declared(args.core_host, args.core_port, [(key, port, name, desc)], key_file))
    _tasks.add(t)
    t.add_done_callback(_tasks.discard)
    return t
